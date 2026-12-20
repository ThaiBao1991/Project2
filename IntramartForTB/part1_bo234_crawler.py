"""Sequential, resumable Intramart Part 1 (Bộ 2.3.4 điểm) crawler (`DOCServlet?action=5040`).

Zero hardcoded secrets. Supports 100% offline `--mode check` and `--mode reconcile`,
plus sequential online `--mode scan-pages`, `--mode crawl`, and `--mode resume`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

import openpyxl
import requests
from bs4 import BeautifulSoup

from intramart_common import (
    SHARED_FILES_DIRNAME,
    DiskSpaceInfo,
    build_canonical_vault_relpath,
    build_intramart_session,
    configure_utf8_stdio,
    enable_http10_compat,
    ensure_safe_target_path,
    estimate_download_bytes,
    fold_vietnamese_text,
    get_catalog_db_path,
    is_session_expired_response,
    load_config,
    normalize_link_key,
    report_system_disk_space,
    safe_record_folder_name,
    sanitize_filename,
)
from part1_bo234_exporter import (
    _build_search_text_folded,
    _connect_db,
    _resolve_under_root,
    _serialize_extra_json,
    _sha256_file,
    atomic_write_text,
    ensure_part1_workspace,
    export_part1_outputs,
    extract_cross_link_tokens,
    init_catalog_db,
    make_attachment_uid,
    make_canonical_uid,
    make_record_uid,
    mark_missing_records_inactive,
    upsert_bom_items,
    upsert_canonical_file,
    upsert_equipment_items,
    upsert_part1_records,
)

# ---------------------------------------------------------------------------
# Constants & Endpoints
# ---------------------------------------------------------------------------

SUBSYSTEM_CODE = "part1_bo234"

PART1_BASE_URL = "http://vdm-intramart/imart/DOCServlet?action=5040"
PART1_SEARCH_URL = "http://vdm-intramart/imart/DOCServlet?action=5040&isSearch=1"
PART1_EXCEL_URL = "http://vdm-intramart/imart/DOCServlet?action=5050"
PART1_RELOAD_URL = "http://vdm-intramart/imart/DOCServlet?action=5040&isSearch=null"
PART1_BOM_MENU_URL = "http://vdm-intramart/imart/DOCServlet?action=17"
PART1_BOM_SEARCH_URL = "http://vdm-intramart/imart/DOCServlet?action=5245&isSearch=1"
PART1_EQUIP_MENU_URL = "http://vdm-intramart/imart/DOCServlet?action=26"
PART1_EQUIP_SEARCH_URL = "http://vdm-intramart/imart/DOCServlet?action=5246&isSearch=1"
LEGACY_POPUP_PATTERN = "UploadServlet?action=5041"

MIN_DELAY_SECONDS = 0.2
DEFAULT_DELAY_SECONDS = 0.2
SURVEY_BASELINE_RECORD_COUNT = 2686

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DISK_INSUFFICIENT = 2
EXIT_SESSION_EXPIRED = 3

VALID_UPDATE_FILE_MODES: Tuple[str, ...] = ("new_only", "selective", "force_all", "check_changed")

logger = logging.getLogger("part1_bo234_crawler")

FORM_VM_FIELDS: Tuple[str, ...] = (
    "cboLanguage",
    "edtSrSetCode",
    "edtSrProductStandardCode",
    "edtSrQualityStandardCode",
    "edtSrInspectionStandardCode",
    "edtSrCoverDrawingCode",
    "edtSrMotorDrawingCode",
    "edtSrPartDrawing",
    "edtSrPackageDrawingCode",
    "edtSrPilotProcessStandard",
    "edtSrOperationExceptionCode",
    "cboSrSetType",
    "edtSrLine",
    "edtSrProcessExceptionCode",
    "edtSrCPLineCode",
    "cboSrIsNoExcutePlan",
    "edtRTRCode",
    "edtProductType",
    "edtCustomer",
    "edtPartNumber",
    "edtComi",
    "edtCopperWire",
    "edtDiameter",
    "edtNumberOfTurns",
    "edtD_V",
    "edtWiringDiagram",
    "edtPageNumber",
)

_PERCENT_TOKEN_RE = re.compile(r"(%[0-9A-Fa-f]{2})")
_PAGER_ROW_COUNT_RE = re.compile(
    r"\(\s*([\d,\.]+)\s*(?:dòng|dong|rows?|items?|records?|kết quả|ket qua)\s*\)",
    re.IGNORECASE,
)
_PAGE_RATIO_RE = re.compile(r"(?:trang|page)\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)
_CODE_LIKE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-_./]{2,}$", re.IGNORECASE)

_SECRET_STATE_KEYS = frozenset(
    {"cookie", "cookies", "jsessionid", "password", "passwd", "secret", "token", "auth"}
)

_STRONG_INTRAMART_LOGIN_MARKERS: Tuple[str, ...] = (
    "j_security_check",
    "default.portal",
    "im_user_id",
    "session has expired",
    "session timeout",
)

_INTRAMART_ATTACHMENT_LOGIN_MARKERS: Tuple[str, ...] = tuple(_STRONG_INTRAMART_LOGIN_MARKERS) + (
    "session has timed out",
    "the login session has timed out",
    "login session has timed out",
)

_BOM_RAW_BACKTICK_RE = re.compile(
    r"\b(?:let|var|const)\s+raw\s*=\s*`([\s\S]*?)`\s*;?"
)
_BOM_RAW_BRACKET_RE = re.compile(
    r"\b(?:let|var|const)\s+raw\s*=\s*(\[[\s\S]*?\])\s*(?:,\s*[A-Za-z_$][A-Za-z0-9_$]*\s*=|;|</script>|$)",
    re.IGNORECASE,
)
_BOM_KEY_ANCHOR_RE = re.compile(
    r"(?<![A-Za-z0-9_])([\"']?)(Model|Passcode|PartNo|PasscodeDescription|CompCode|CompCodeDescription|CustomerCode|CustomerName|PmCode|Id|Quantity|STT)\1\s*[:=]\s*"
)
_EQUIP_KEY_ANCHOR_RE = re.compile(
    r"(?<![A-Za-z0-9_])([\"']?)(Id|ProcessCode|ProcessName|DeviceName|DeviceCode|Note|Quantity|STT)\1\s*[:=]\s*"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_now_compact() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _clean_text(text: Any) -> str:
    if text is None:
        return ""
    return " ".join(str(text).split())


def _connect_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA journal_mode = DELETE;")
    return conn


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _resolve_under_root(storage_root: Path, relpath: str) -> Optional[Path]:
    if not relpath or not str(relpath).strip():
        return None
    rel_text = str(relpath).strip()
    if os.path.isabs(rel_text) or (len(rel_text) >= 2 and rel_text[1] == ":"):
        return None
    root_resolved = storage_root.resolve()
    candidate = (root_resolved / rel_text).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None
    return candidate


def _atomic_hardlink_or_copy(src_path: Path, target_path: Path) -> str:
    """Atomically materialize src_path at target_path via NTFS os.link with shutil.copy2 fallback."""
    src = Path(src_path).resolve()
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if src == target.resolve():
        return "existing"

    part_path = Path(f"{target}.part")
    if part_path.exists():
        try:
            part_path.unlink()
        except OSError:
            pass

    method = "hardlink"
    try:
        try:
            os.link(src, part_path)
        except OSError:
            method = "copy"
            shutil.copy2(src, part_path)
        os.replace(part_path, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise
    return method


def _normalize_update_file_mode(
    update_file_mode: Optional[str],
    incremental: Optional[bool] = None,
    force_redownload_all: bool = False,
) -> Tuple[str, bool]:
    """Resolve effective (update_file_mode, incremental) honoring --force-redownload-all and mode aliases."""
    if force_redownload_all or incremental is False:
        return "force_all", False
    raw = (update_file_mode or "new_only").strip().lower()
    if raw not in VALID_UPDATE_FILE_MODES:
        raise ValueError(
            f"Invalid update_file_mode {update_file_mode!r}; expected one of {VALID_UPDATE_FILE_MODES}"
        )
    if raw == "force_all":
        return "force_all", False
    return raw, (True if incremental is None else bool(incremental))


def _load_redownload_uid_set(
    redownload_uids: Optional[Union[str, Sequence[str]]] = None,
    redownload_uids_file: Optional[Union[str, Path]] = None,
) -> set[str]:
    """Parse comma/newline/JSON collections of canonical_uid / att_uid strings into a set."""
    uids: set[str] = set()
    if redownload_uids:
        items: List[str]
        if isinstance(redownload_uids, str):
            items = re.split(r"[\s,;]+", redownload_uids)
        else:
            items = []
            for entry in redownload_uids:
                if entry is None:
                    continue
                items.extend(re.split(r"[\s,;]+", str(entry)))
        for tok in items:
            clean = tok.strip().strip('"').strip("'")
            if clean:
                uids.add(clean)

    if redownload_uids_file:
        fp = Path(redownload_uids_file)
        if not fp.is_file():
            raise FileNotFoundError(f"redownload_uids_file does not exist: {fp}")
        raw_txt = fp.read_text(encoding="utf-8", errors="replace").strip()
        if raw_txt:
            parsed_json = False
            if raw_txt.startswith("[") or raw_txt.startswith("{"):
                try:
                    loaded = json.loads(raw_txt)
                    if isinstance(loaded, dict):
                        loaded = loaded.get("uids") or loaded.get("canonical_uids") or []
                    if isinstance(loaded, list):
                        for elem in loaded:
                            clean = str(elem or "").strip()
                            if clean:
                                uids.add(clean)
                        parsed_json = True
                except ValueError:
                    pass
            if not parsed_json:
                for line in raw_txt.splitlines():
                    line_clean = line.strip()
                    if not line_clean or line_clean.startswith("#"):
                        continue
                    for tok in re.split(r"[\s,;]+", line_clean):
                        clean = tok.strip().strip('"').strip("'")
                        if clean:
                            uids.add(clean)
    return uids


def _seed_ever_downloaded_urls(db_path: Path) -> set[str]:
    """Return all source/primary URLs marked ever_downloaded=1 (even if PDFs were moved off disk)."""
    urls: set[str] = set()
    with contextlib.closing(_connect_db(db_path)) as conn:
        for row in conn.execute(
            "SELECT primary_url FROM canonical_files WHERE ever_downloaded = 1 AND primary_url != ''"
        ).fetchall():
            u = (row["primary_url"] or "").strip()
            if u:
                urls.add(u)
                enc = encode_attachment_url(u)
                if enc:
                    urls.add(enc)
        for row in conn.execute(
            "SELECT source_url FROM attachments WHERE (ever_downloaded = 1 OR download_status = 'ok') AND source_url != ''"
        ).fetchall():
            u = (row["source_url"] or "").strip()
            if u:
                urls.add(u)
                enc = encode_attachment_url(u)
                if enc:
                    urls.add(enc)
    return urls


def _shared_tmp_dir(storage_root: Path) -> Path:
    d = Path(storage_root) / SHARED_FILES_DIRNAME / "_tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _seed_canonical_vault_indexes(
    db_path: Path,
    storage_root: Path,
) -> Tuple[
    Dict[str, Dict[str, Any]],
    Dict[Tuple[str, int], Tuple[str, str]],
    set[str],
]:
    """Seed Tier 1 (`url_to_canon`), Tier 2 (`sha_size_to_canon`), and `used_relpaths` across all parts."""
    url_to_canon: Dict[str, Dict[str, Any]] = {}
    sha_size_to_canon: Dict[Tuple[str, int], Tuple[str, str]] = {}
    used_relpaths: set[str] = set()
    root_resolved = storage_root.resolve()

    with contextlib.closing(_connect_db(db_path)) as conn:
        canon_rows = conn.execute(
            """
            SELECT canonical_uid, canonical_relpath, sha256, size_bytes, etag, last_modified, primary_url
            FROM canonical_files
            WHERE canonical_relpath != ''
            """
        ).fetchall()
        att_rows = conn.execute(
            """
            SELECT source_url, local_relpath, file_size, sha256, remote_etag, remote_last_modified, canonical_uid
            FROM attachments
            WHERE download_status = 'ok' AND local_relpath != ''
            ORDER BY CASE WHEN canonical_uid != '' THEN 0 ELSE 1 END,
                     CASE WHEN local_relpath LIKE 'shared_files/%' THEN 0 ELSE 1 END,
                     downloaded_at DESC, att_uid ASC
            """
        ).fetchall()

    for row in canon_rows:
        rel_raw = (row["canonical_relpath"] or "").strip()
        resolved = _resolve_under_root(storage_root, rel_raw) if rel_raw else None
        if resolved is None or not resolved.is_file():
            continue
        rel_posix = resolved.relative_to(root_resolved).as_posix()
        used_relpaths.add(rel_posix)
        used_relpaths.add(rel_raw.replace("\\", "/"))
        cuid = (row["canonical_uid"] or "").strip()
        sha_low = (row["sha256"] or "").strip().lower()
        size_int = int(row["size_bytes"] or 0)
        etag_v = (row["etag"] or "").strip()
        lm_v = (row["last_modified"] or "").strip()
        if cuid and sha_low:
            sha_size_to_canon[(sha_low, size_int)] = (cuid, rel_posix)
        prim_u = (row["primary_url"] or "").strip()
        if prim_u:
            entry = {
                "canonical_uid": cuid,
                "canonical_relpath": rel_posix,
                "size_bytes": size_int,
                "sha256": sha_low,
                "etag": etag_v,
                "last_modified": lm_v,
            }
            url_to_canon.setdefault(prim_u, entry)
            enc = encode_attachment_url(prim_u)
            if enc:
                url_to_canon.setdefault(enc, entry)

    for row in att_rows:
        rel_raw = (row["local_relpath"] or "").strip()
        resolved = _resolve_under_root(storage_root, rel_raw) if rel_raw else None
        if resolved is None or not resolved.is_file():
            continue
        rel_posix = resolved.relative_to(root_resolved).as_posix()
        if rel_posix.startswith(f"{SHARED_FILES_DIRNAME}/"):
            used_relpaths.add(rel_posix)
        cuid = (row["canonical_uid"] or "").strip()
        sha_low = (row["sha256"] or "").strip().lower()
        size_int = int(row["file_size"] or 0)
        etag_v = (row["remote_etag"] or "").strip()
        lm_v = (row["remote_last_modified"] or "").strip()
        if cuid and sha_low and (sha_low, size_int) not in sha_size_to_canon:
            sha_size_to_canon[(sha_low, size_int)] = (cuid, rel_posix)
        src_u = (row["source_url"] or "").strip()
        if src_u:
            entry = {
                "canonical_uid": cuid,
                "canonical_relpath": rel_posix,
                "size_bytes": size_int,
                "sha256": sha_low,
                "etag": etag_v,
                "last_modified": lm_v,
            }
            url_to_canon.setdefault(src_u, entry)
            enc = encode_attachment_url(src_u)
            if enc:
                url_to_canon.setdefault(enc, entry)

    return url_to_canon, sha_size_to_canon, used_relpaths


def _commit_tmp_to_canonical_vault(
    db_path: Path,
    storage_root: Path,
    tmp_part_path: Path,
    *,
    source_url: str,
    original_filename: str,
    subsystem_code: str,
    category_hint: str,
    sha256_hex: str,
    size_bytes: int,
    etag: str,
    last_modified: str,
    sha_size_to_canon: Dict[Tuple[str, int], Tuple[str, str]],
    used_relpaths: set[str],
    reuse_relpath: str = "",
) -> Tuple[str, str]:
    """Commit downloaded temp `.part` file into `shared_files/` via Tier 2 `(sha256, size_bytes)` dedup."""
    sha_low = (sha256_hex or "").strip().lower()
    size_int = max(0, int(size_bytes))
    cuid = make_canonical_uid(sha_low, size_int, fallback_url=source_url)
    ext_low = Path(original_filename).suffix.lower()

    existing_hit = sha_size_to_canon.get((sha_low, size_int))
    if existing_hit is None and sha_low:
        with contextlib.closing(_connect_db(db_path)) as conn:
            crow = conn.execute(
                "SELECT canonical_uid, canonical_relpath FROM canonical_files WHERE sha256 = ? AND size_bytes = ?",
                (sha_low, size_int),
            ).fetchone()
        if crow is not None:
            existing_hit = (crow["canonical_uid"], crow["canonical_relpath"])

    if existing_hit is not None:
        ex_cuid, ex_rel = existing_hit
        ex_abs = _resolve_under_root(storage_root, ex_rel) if ex_rel else None
        if ex_abs is not None and ex_abs.is_file():
            if tmp_part_path.exists():
                try:
                    tmp_part_path.unlink()
                except OSError:
                    pass
            rel_posix = ex_abs.relative_to(storage_root.resolve()).as_posix()
            used_relpaths.add(rel_posix)
            sha_size_to_canon[(sha_low, size_int)] = (ex_cuid, rel_posix)
            with contextlib.closing(_connect_db(db_path)) as conn:
                with conn:
                    upsert_canonical_file(
                        conn,
                        canonical_uid=ex_cuid,
                        canonical_relpath=rel_posix,
                        sha256=sha_low,
                        size_bytes=size_int,
                        etag=etag,
                        last_modified=last_modified,
                        primary_url=source_url,
                        mime_or_ext=ex_abs.suffix.lower() or ext_low,
                    )
            return ex_cuid, rel_posix

    root_resolved = storage_root.resolve()
    target_rel = ""
    is_in_place_reuse = False
    if reuse_relpath and reuse_relpath.startswith(f"{SHARED_FILES_DIRNAME}/"):
        with contextlib.closing(_connect_db(db_path)) as conn:
            other_refs = conn.execute(
                """
                SELECT COUNT(*) FROM attachments
                WHERE LOWER(local_relpath) = LOWER(?) AND source_url != ? AND download_status = 'ok'
                """,
                (reuse_relpath, source_url),
            ).fetchone()[0]
        if int(other_refs or 0) == 0:
            target_rel = reuse_relpath
            is_in_place_reuse = True

    if not target_rel:
        target_rel = build_canonical_vault_relpath(
            storage_root,
            source_url=source_url,
            original_filename=original_filename,
            subsystem_code=subsystem_code,
            category_hint=category_hint,
            sha256=sha_low,
            existing_relpaths=used_relpaths,
        )

    target_abs = _resolve_under_root(storage_root, target_rel)
    if target_abs is None:
        raise ValueError(f"Unsafe canonical target relpath: {target_rel!r}")

    if not is_in_place_reuse:
        while target_abs.is_file():
            existing_size = target_abs.stat().st_size
            existing_sha = _sha256_file(target_abs)
            if sha_low and existing_sha == sha_low and existing_size == size_int:
                if tmp_part_path.exists():
                    try:
                        tmp_part_path.unlink()
                    except OSError:
                        pass
                rel_posix = target_abs.relative_to(root_resolved).as_posix()
                used_relpaths.add(rel_posix)
                sha_size_to_canon[(sha_low, size_int)] = (cuid, rel_posix)
                with contextlib.closing(_connect_db(db_path)) as conn:
                    with conn:
                        conn.execute(
                            "DELETE FROM canonical_files WHERE LOWER(canonical_relpath) = LOWER(?) AND canonical_uid != ?",
                            (rel_posix, cuid),
                        )
                        upsert_canonical_file(
                            conn,
                            canonical_uid=cuid,
                            canonical_relpath=rel_posix,
                            sha256=sha_low,
                            size_bytes=size_int,
                            etag=etag,
                            last_modified=last_modified,
                            primary_url=source_url,
                            mime_or_ext=target_abs.suffix.lower() or ext_low,
                        )
                return cuid, rel_posix

            used_relpaths.add(target_rel.replace("\\", "/"))
            used_relpaths.add(target_abs.relative_to(root_resolved).as_posix())
            target_rel = build_canonical_vault_relpath(
                storage_root,
                source_url=source_url,
                original_filename=original_filename,
                subsystem_code=subsystem_code,
                category_hint=category_hint,
                sha256=sha_low,
                existing_relpaths=used_relpaths,
            )
            target_abs = _resolve_under_root(storage_root, target_rel)
            if target_abs is None:
                raise ValueError(f"Unsafe canonical target relpath: {target_rel!r}")

    target_abs.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp_part_path, target_abs)
    rel_posix = target_abs.relative_to(root_resolved).as_posix()
    used_relpaths.add(rel_posix)
    sha_size_to_canon[(sha_low, size_int)] = (cuid, rel_posix)

    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            conn.execute(
                "DELETE FROM canonical_files WHERE LOWER(canonical_relpath) = LOWER(?) AND canonical_uid != ?",
                (rel_posix, cuid),
            )
            upsert_canonical_file(
                conn,
                canonical_uid=cuid,
                canonical_relpath=rel_posix,
                sha256=sha_low,
                size_bytes=size_int,
                etag=etag,
                last_modified=last_modified,
                primary_url=source_url,
                mime_or_ext=target_abs.suffix.lower() or ext_low,
            )
    return cuid, rel_posix


# ---------------------------------------------------------------------------
# Search Form Payload & URL Encoding
# ---------------------------------------------------------------------------


def build_search_payload(
    page_number: int = 1,
    cbo_language: str = "en",
    **overrides: Any,
) -> Dict[str, str]:
    """Build the exact 27-field `<form name='formVM'>` POST payload.

    Completeness rule: defaults `cboSrIsNoExcutePlan=''` (`--` ALL) instead of UI default `'0'` (`Có`).
    """
    if int(page_number) < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number!r}")

    payload: Dict[str, str] = {field_name: "" for field_name in FORM_VM_FIELDS}
    payload["cboLanguage"] = str(cbo_language or "en")
    payload["cboSrIsNoExcutePlan"] = ""
    payload["edtPageNumber"] = str(int(page_number))

    for key, value in overrides.items():
        if key not in FORM_VM_FIELDS:
            raise ValueError(f"Unknown formVM field override: {key!r}")
        payload[key] = "" if value is None else str(value)

    if not payload["edtPageNumber"].strip():
        payload["edtPageNumber"] = str(int(page_number))

    return payload


def _encode_component_preserving_escapes(text: str, safe: str) -> str:
    if not text:
        return ""
    segments = _PERCENT_TOKEN_RE.split(text)
    out: List[str] = []
    for seg in segments:
        if not seg:
            continue
        if _PERCENT_TOKEN_RE.fullmatch(seg):
            out.append(seg)
        else:
            out.append(quote(seg, safe=safe))
    return "".join(out)


_STATIC_DOC_QMARK_EXT_RE = re.compile(
    r"\.(?:pdf|xlsx?|xlsm|xlsb|docx?|pptx?|csv|txt|zip|rar|7z|jpg|jpeg|png|gif|tif|tiff|bmp|msg|lnk)$",
    re.IGNORECASE,
)
_RESULT_NUM_TAIL_RE = re.compile(r"(?:[\s\}\]\);,]+|^)\bresultNum\s*=\s*\d+.*$", re.IGNORECASE)


def encode_attachment_url(url: str) -> str:
    """Safely percent-encode spaces/Unicode in URL path/query without double-encoding `%xx`."""
    raw = (url or "").strip()
    if not raw:
        return ""
    # Static file-server paths on 192.168.40.23 occasionally embed literal '?' inside filenames
    # (e.g. `...T44?48&T52&53.pdf`) where urlsplit() would otherwise chop off the `.pdf` tail.
    if "?" in raw:
        base_part, after_q = raw.split("?", 1)
        after_no_frag = after_q.split("#", 1)[0]
        lower_base = base_part.lower()
        is_static_share = (
            "://192.168.40.23/" in lower_base
            or "/tlctsx/" in lower_base
            or "/vdm-wts07/" in lower_base
        )
        if is_static_share and "=" not in after_no_frag and _STATIC_DOC_QMARK_EXT_RE.search(after_no_frag):
            if "#" in after_q:
                q_body, frag_body = after_q.split("#", 1)
                raw = f"{base_part}%3F{q_body.replace('?', '%3F')}#{frag_body}"
            else:
                raw = f"{base_part}%3F{after_q.replace('?', '%3F')}"
    parts = urlsplit(raw)
    encoded_path = _encode_component_preserving_escapes(
        parts.path, safe="/:@!$&'()*+,;=-._~"
    )
    encoded_query = _encode_component_preserving_escapes(
        parts.query, safe="=&+/?:@!$'*(),;-._~"
    )
    encoded_fragment = _encode_component_preserving_escapes(
        parts.fragment, safe="/:@!$&'()*+,;=-._~"
    )
    return urlunsplit((parts.scheme, parts.netloc, encoded_path, encoded_query, encoded_fragment))


# ---------------------------------------------------------------------------
# HTML Parsing (`DOCServlet?action=5040`)
# ---------------------------------------------------------------------------


def _map_category_to_target_hint(category_name: str) -> str:
    folded = fold_vietnamese_text(category_name)
    if not folded:
        return ""
    if "ban chi thi thay doi" in folded or ("thay doi" in folded and "cp" in folded):
        return "part2_cpline"
    if "ban ve" in folded or "drawing" in folded:
        return "part3_banve"
    if "chi thi ngoai le" in folded or "thao tac dac biet" in folded or "ttdbtt" in folded:
        return "part4_ngoaile"
    if "tccd" in folded or "plot" in folded or "quy cach san pham" in folded or "dieu kien" in folded:
        return "part5_dieukien"
    if "fvdm" in folded or "fmab" in folded or "hinh mau" in folded:
        return "part6_fvdm_fmab"
    if "chi dao thao tac" in folded:
        return "part7_chidaothaotac"
    if "tieu chuan chat luong" in folded or "phieu kiem tra" in folded or "thuyet minh kiem tra" in folded:
        return "part8_thuyetminhkt"
    if "cp-line" in folded or "cp line" in folded or "cpline" in folded or "fmea" in folded:
        return "part9_cpfmea"
    if "ppap" in folded:
        return "part10_ppap"
    if "lai lich" in folded:
        return "part1_bo234"
    return ""


def _parse_int_clean(text: str) -> Optional[int]:
    digits = re.sub(r"[^\d]", "", str(text or ""))
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _extract_tbl_item_category(tbl: Any) -> str:
    caption = tbl.find("caption")
    if caption:
        cap_txt = _clean_text(caption.get_text(" ", strip=True))
        if cap_txt:
            return cap_txt

    for attr in ("data-category", "data-title", "title"):
        attr_val = _clean_text(tbl.get(attr))
        if attr_val:
            return attr_val

    first_tr = tbl.find("tr")
    if first_tr is not None:
        ths = first_tr.find_all("th", recursive=False)
        if ths:
            txt = _clean_text(" ".join(th.get_text(" ", strip=True) for th in ths))
            if txt:
                return txt
        tds = first_tr.find_all("td", recursive=False)
        if tds and tds[0].get("colspan"):
            txt = _clean_text(tds[0].get_text(" ", strip=True))
            if txt:
                return txt

    # Real Intramart layout: 3-column <tr><th>Category</th>...</tr> immediately followed by <tr><td><table class="tblItem">
    outer_td = tbl.find_parent("td")
    if outer_td is not None:
        outer_tr = outer_td.find_parent("tr")
        if outer_tr is not None:
            prev_tr = outer_tr.find_previous_sibling("tr")
            if prev_tr is not None:
                outer_cells = outer_tr.find_all(["td", "th"], recursive=False)
                if outer_td in outer_cells:
                    col_idx = outer_cells.index(outer_td)
                    hdr_cells = prev_tr.find_all(["th", "td"], recursive=False)
                    if 0 <= col_idx < len(hdr_cells):
                        hdr_cell = hdr_cells[col_idx]
                        if (hdr_cell.name == "th" or prev_tr.find("th", recursive=False)) and not hdr_cell.find("table"):
                            txt = _clean_text(hdr_cell.get_text(" ", strip=True))
                            if txt:
                                return txt

    if first_tr is not None:
        tds = first_tr.find_all("td", recursive=False)
        if len(tds) == 1 and not first_tr.find("a"):
            txt = _clean_text(tds[0].get_text(" ", strip=True))
            if txt:
                return txt

    # Check immediate preceding sibling heading/title element inside wrapper
    prev = tbl.find_previous_sibling(["div", "span", "p", "h2", "h3", "h4", "b", "strong", "label"])
    if prev is not None and not prev.find("table"):
        txt = _clean_text(prev.get_text(" ", strip=True))
        if txt and len(txt) <= 120:
            return txt

    return ""


def _extract_info_items(detail_tr: Any) -> List[Tuple[str, str]]:
    specs: List[Tuple[str, str]] = []
    container = detail_tr.select_one(".info-container") or detail_tr
    items = container.select(".info-item")
    for item in items:
        spans = item.find_all(["span", "b", "strong", "label"], recursive=False)
        if len(spans) >= 2:
            label = _clean_text(spans[0].get_text(" ", strip=True)).rstrip(":").strip()
            value = _clean_text(" ".join(s.get_text(" ", strip=True) for s in spans[1:]))
            if label or value:
                specs.append((label or "info", value))
            continue

        raw_txt = _clean_text(item.get_text(" ", strip=True))
        if ":" in raw_txt:
            lbl, val = raw_txt.split(":", 1)
            specs.append((_clean_text(lbl), _clean_text(val)))
        elif raw_txt:
            specs.append(("info", raw_txt))
    return specs


def _derive_original_filename(abs_url: str, title: str, index: int) -> str:
    url_tail = unquote(urlsplit(abs_url).path.rstrip("/").rsplit("/", 1)[-1]).strip()
    url_ext = Path(url_tail).suffix if url_tail else ""
    title_clean = _clean_text(title)
    title_ext = Path(title_clean).suffix if title_clean else ""

    if url_tail and url_ext:
        return url_tail
    if title_clean:
        if title_ext:
            return title_clean
        return f"{title_clean}{url_ext}" if url_ext else title_clean
    if url_tail:
        return url_tail
    return f"attachment_{index}"


def parse_search_page(html_text: str) -> Dict[str, Any]:
    """Parse a `DOCServlet?action=5040` search result page into structured Part 1 records."""
    if not html_text or not str(html_text).strip():
        return {
            "records": [],
            "current_page": 1,
            "total_pages": 0,
            "expected_count": None,
        }

    soup = BeautifulSoup(html_text, "lxml")

    if LEGACY_POPUP_PATTERN.lower() in html_text.lower():
        logger.warning(
            "Encountered legacy popup pattern %s in search page HTML; check attachment links.",
            LEGACY_POPUP_PATTERN,
        )

    # Pagination: current_page, total_pages, expected_count
    current_page = 1
    page_input = soup.find("input", attrs={"name": "edtPageNumber"}) or soup.find(id="edtPageNumber")
    if page_input is not None:
        parsed_curr = _parse_int_clean(page_input.get("value", ""))
        if parsed_curr and parsed_curr >= 1:
            current_page = parsed_curr
    else:
        curr_span = soup.select_one("#spanCurrentPage")
        if curr_span is not None:
            parsed_curr = _parse_int_clean(curr_span.get_text(" ", strip=True))
            if parsed_curr and parsed_curr >= 1:
                current_page = parsed_curr

    total_pages: Optional[int] = None
    span_total_page = soup.select_one("#spanTotalPage")
    if span_total_page is not None:
        total_pages = _parse_int_clean(span_total_page.get_text(" ", strip=True))

    page_text_all = _clean_text(soup.get_text(" ", strip=True))
    if total_pages is None:
        m_ratio = _PAGE_RATIO_RE.search(page_text_all)
        if m_ratio:
            current_page = int(m_ratio.group(1))
            total_pages = int(m_ratio.group(2))

    expected_count: Optional[int] = None
    for sel in ("#spanTotalRow", "#spanTotalRecord", "#spanTotalCount"):
        el = soup.select_one(sel)
        if el is not None:
            expected_count = _parse_int_clean(el.get_text(" ", strip=True))
            if expected_count is not None:
                break
    if expected_count is None:
        m_rows = _PAGER_ROW_COUNT_RE.search(page_text_all)
        if m_rows:
            expected_count = _parse_int_clean(m_rows.group(1))

    # Locate #tblList and pair <tr name="list_item"> with following <tr name="item" class="item-row">
    tbl_list = soup.find(id="tblList") or soup
    summary_rows = tbl_list.find_all("tr", attrs={"name": "list_item"})

    records: List[Dict[str, Any]] = []
    for summary_tr in summary_rows:
        inner_table = summary_tr.find("table")
        if inner_table is not None:
            inner_tr = inner_table.find("tr")
            tds = inner_tr.find_all("td", recursive=False) if inner_tr else inner_table.find_all("td")
        else:
            tds = summary_tr.find_all("td", recursive=False)

        def _td(idx: int) -> str:
            if idx < len(tds):
                return _clean_text(tds[idx].get_text(" ", strip=True))
            return ""

        stt = _td(0)
        item_code = ""
        if len(tds) > 1:
            toggle_font = tds[1].select_one(".toggle-text font") or tds[1].select_one(".toggle-text") or tds[1].find("font")
            item_code = _clean_text(toggle_font.get_text(" ", strip=True)) if toggle_font else _td(1)

        product_type = _td(2)
        pkg_pallet = _td(3)
        pkg_carton = _td(4)
        set_type = _td(5)
        department = _td(6)
        status = _td(7)
        customer = _td(8)

        # Check action column for legacy popup pattern
        if len(tds) > 9:
            action_html = str(tds[9])
            if LEGACY_POPUP_PATTERN.lower() in action_html.lower():
                logger.warning(
                    "Legacy popup pattern %s found in action cell for item_code=%r",
                    LEGACY_POPUP_PATTERN,
                    item_code,
                )

        # Find immediately following <tr name="item" class="item-row">
        detail_tr = summary_tr.find_next_sibling("tr")
        if detail_tr is not None:
            tr_name = (detail_tr.get("name") or "").strip().lower()
            tr_classes = [c.lower() for c in (detail_tr.get("class") or [])]
            if tr_name != "item" and "item-row" not in tr_classes:
                detail_tr = None

        spec_pairs: List[Tuple[str, str]] = []
        specs_dict: Dict[str, str] = {}
        categories_data: List[Dict[str, Any]] = []
        attachments: List[Dict[str, Any]] = []
        cross_links: List[Dict[str, str]] = []
        legacy_popups: List[str] = []
        doc_no = ""
        manage_no = ""

        if detail_tr is not None:
            spec_pairs = _extract_info_items(detail_tr)
            for lbl, val in spec_pairs:
                if lbl not in specs_dict:
                    specs_dict[lbl] = val
                elif val and val not in specs_dict[lbl]:
                    specs_dict[lbl] = f"{specs_dict[lbl]}; {val}"
                folded_lbl = fold_vietnamese_text(lbl)
                if "rotor" in folded_lbl and val and not manage_no:
                    manage_no = val
                elif ("so quan ly" in folded_lbl or "manage" in folded_lbl) and val:
                    manage_no = val

            for tbl_item in detail_tr.select(".tblItem"):
                category_name = _extract_tbl_item_category(tbl_item)
                target_hint = _map_category_to_target_hint(category_name)
                cat_entries: List[Dict[str, Any]] = []

                for row_tr in tbl_item.find_all("tr"):
                    if row_tr.find("th", recursive=False):
                        continue
                    row_tds = row_tr.find_all("td", recursive=False)
                    if not row_tds:
                        continue
                    if len(row_tds) == 1 and row_tds[0].get("colspan"):
                        continue

                    doc_label = _clean_text(row_tds[0].get_text(" ", strip=True))
                    link_cell = row_tds[1] if len(row_tds) > 1 else row_tds[0]
                    anchors = link_cell.find_all("a")
                    if not anchors and len(row_tds) > 1:
                        anchors = row_tr.find_all("a")

                    if not anchors:
                        # Text-only reference row without anchor
                        val_txt = _clean_text(link_cell.get_text(" ", strip=True)) or doc_label
                        if val_txt:
                            cat_entries.append(
                                {
                                    "doc_label": doc_label,
                                    "title": val_txt,
                                    "source_url": "",
                                    "target_hint": target_hint,
                                }
                            )
                        continue

                    for a_tag in anchors:
                        raw_href = (a_tag.get("href") or "").strip()
                        onclick_val = (a_tag.get("onclick") or "").strip()
                        if (
                            LEGACY_POPUP_PATTERN.lower() in raw_href.lower()
                            or LEGACY_POPUP_PATTERN.lower() in onclick_val.lower()
                        ):
                            logger.warning(
                                "Encountered legacy popup link %s for item_code=%r category=%r",
                                LEGACY_POPUP_PATTERN,
                                item_code,
                                category_name,
                            )
                            legacy_popups.append(raw_href or onclick_val)

                        link_title = _clean_text(a_tag.get("title"))
                        link_text = _clean_text(a_tag.get_text(" ", strip=True))
                        title_val = link_title or link_text or doc_label

                        if not raw_href or raw_href.startswith("#") or raw_href.lower().startswith("javascript:"):
                            continue

                        abs_url = urljoin(PART1_BASE_URL, raw_href)
                        encoded_url = encode_attachment_url(abs_url)
                        orig_filename = _derive_original_filename(
                            abs_url, title_val, len(attachments)
                        )

                        att_entry = {
                            "original_filename": orig_filename,
                            "source_url": encoded_url,
                            "doc_label": doc_label,
                            "category": category_name,
                            "title": title_val,
                            "target_hint": target_hint,
                            "download_status": "pending",
                        }
                        attachments.append(att_entry)
                        cat_entries.append(
                            {
                                "doc_label": doc_label,
                                "title": title_val,
                                "source_url": encoded_url,
                                "original_filename": orig_filename,
                                "target_hint": target_hint,
                            }
                        )

                        # Candidate cross-link key from link_text / doc_label / filename stem
                        stem_text = Path(link_text).stem if link_text else ""
                        for cand_raw in (stem_text, link_title, doc_label):
                            cand_clean = _clean_text(cand_raw)
                            if not cand_clean:
                                continue
                            # Avoid adding pure Vietnamese descriptive labels as link keys
                            if _CODE_LIKE_RE.match(cand_clean) or any(ch.isdigit() for ch in cand_clean):
                                norm_cand = normalize_link_key(cand_clean)
                                if norm_cand:
                                    cross_links.append(
                                        {
                                            "link_type": "doc_ref",
                                            "link_key_raw": cand_clean,
                                            "target_hint": target_hint,
                                        }
                                    )
                                    if not doc_no and (
                                        "lai lich" in fold_vietnamese_text(category_name)
                                        or "quy cach" in fold_vietnamese_text(category_name)
                                        or "tieu chuan" in fold_vietnamese_text(category_name)
                                    ):
                                        doc_no = cand_clean
                                    break

                if category_name or cat_entries:
                    categories_data.append(
                        {
                            "category": category_name,
                            "target_hint": target_hint,
                            "items": cat_entries,
                        }
                    )

        if not doc_no and attachments:
            first_att = attachments[0]
            first_stem = Path(first_att.get("original_filename") or "").stem
            if first_stem:
                doc_no = first_stem

        spec_summary = " | ".join(
            f"{lbl}: {val}" for lbl, val in spec_pairs if val
        )
        if not spec_summary:
            summary_parts = [
                f"{k}: {v}"
                for k, v in (
                    ("Loại SP", product_type),
                    ("Bộ", set_type),
                    ("Pallet", pkg_pallet),
                    ("Carton", pkg_carton),
                    ("Khách hàng", customer),
                )
                if v
            ]
            spec_summary = " | ".join(summary_parts)

        title_parts = [p for p in (item_code, product_type, customer) if p]
        rec_title = " - ".join(title_parts) if title_parts else (doc_no or f"STT {stt}")

        extra: Dict[str, Any] = {
            "stt": stt,
            "page_number": current_page,
            "product_type": product_type,
            "pkg_pallet": pkg_pallet,
            "pkg_carton": pkg_carton,
            "set_type": set_type,
            "customer": customer,
            "specs": specs_dict,
            "categories": categories_data,
        }
        if legacy_popups:
            extra["legacy_popups"] = legacy_popups

        rec_dict: Dict[str, Any] = {
            "subsystem_code": SUBSYSTEM_CODE,
            "source_url": PART1_SEARCH_URL,
            "item_code": item_code,
            "manage_no": manage_no,
            "doc_no": doc_no,
            "title": rec_title,
            "spec_summary": spec_summary,
            "department": department,
            "status": status,
            "issue_date": "",
            "extra": extra,
            "cross_links": cross_links,
            "attachments": attachments,
        }
        uid_parts = (
            SUBSYSTEM_CODE,
            doc_no,
            manage_no,
            item_code,
            PART1_SEARCH_URL,
            rec_title,
            set_type,
            department,
            status,
            pkg_pallet,
            pkg_carton,
            spec_summary,
        )
        rec_dict["record_uid"] = hashlib.sha1("\x1f".join(uid_parts).encode("utf-8")).hexdigest()
        records.append(rec_dict)

    if total_pages is None:
        total_pages = 1 if records else 0

    return {
        "records": records,
        "current_page": current_page,
        "total_pages": total_pages,
        "expected_count": expected_count,
    }


# ---------------------------------------------------------------------------
# BOM & Equipment HTML/JS Parsing (`action=5245`, `action=5246`)
# ---------------------------------------------------------------------------


def _extract_raw_js_block(html_text: str) -> str:
    m_bt = _BOM_RAW_BACKTICK_RE.search(html_text)
    if m_bt:
        return m_bt.group(1)
    m_br = _BOM_RAW_BRACKET_RE.search(html_text)
    if m_br:
        return m_br.group(1)
    return ""


def _clean_js_anchored_value(segment: str) -> str:
    s = segment.strip()
    if s.startswith(('"', "'")):
        q = s[0]
        idx = 1
        escaped = False
        while idx < len(s):
            ch = s[idx]
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == q:
                tail = s[idx + 1 :].strip()
                if not tail or all(c in "},]{; \t\r\n" for c in tail):
                    inner = s[1:idx]
                    inner = (
                        inner.replace(f"\\{q}", q)
                        .replace("\\\\", "\\")
                        .replace("\\n", " ")
                        .replace("\\r", " ")
                        .replace("\\t", " ")
                    )
                    return _clean_text(inner)
                break
            idx += 1

    # Unquoted or fallback cleanup: strip trailing `resultNum=...` and object/array separators without eating '.'
    s = _RESULT_NUM_TAIL_RE.sub("", s)
    while s and s[-1] in ("}", "]", "{", ",", ";", " ", "\t", "\r", "\n"):
        s = s[:-1]
    s = s.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        q = s[0]
        s = s[1:-1].replace(f"\\{q}", q)
    return _clean_text(_RESULT_NUM_TAIL_RE.sub("", s))


def _parse_key_anchored_objects(raw_body: str, key_re: re.Pattern[str]) -> List[Dict[str, str]]:
    text = (raw_body or "").strip()
    if not text:
        return []

    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                out: List[Dict[str, str]] = []
                for entry in loaded:
                    if isinstance(entry, dict):
                        out.append({str(k): _clean_text(v) for k, v in entry.items()})
                if out:
                    return out
        except (json.JSONDecodeError, ValueError):
            pass

    matches = list(key_re.finditer(text))
    if not matches:
        return []

    records: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    for i, m in enumerate(matches):
        key_name = m.group(2)
        end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        val_clean = _clean_js_anchored_value(text[m.end() : end_pos])
        if current and (key_name in current or (key_name == "Model" and "Model" in current)):
            records.append(current)
            current = {}
        current[key_name] = val_clean
    if current:
        records.append(current)
    return records


def _map_bom_dict(raw_obj: Dict[str, Any]) -> Dict[str, str]:
    def _pick(*keys: str) -> str:
        for k in keys:
            val = raw_obj.get(k)
            if val is not None and str(val).strip() != "":
                return _clean_text(val)
        return ""

    return {
        "model": _pick("model", "Model"),
        "mtr_code": _pick("mtr_code", "Passcode"),
        "part_no": _pick("part_no", "PartNo"),
        "mtr_desc": _pick("mtr_desc", "PasscodeDescription"),
        "comp_code": _pick("comp_code", "CompCode"),
        "comp_name": _pick("comp_name", "CompCodeDescription"),
        "customer_code": _pick("customer_code", "CustomerCode"),
        "customer_name": _pick("customer_name", "CustomerName"),
        "pm_level": _pick("pm_level", "PmCode"),
    }


def parse_bom_page(html_text: str) -> List[Dict[str, Any]]:
    """Parse `DOCServlet?action=5245` BOM HTML (`let raw` JS array or `#list_table` fallback)."""
    if not html_text or not str(html_text).strip():
        return []

    raw_body = _extract_raw_js_block(html_text)
    if raw_body:
        parsed_objs = _parse_key_anchored_objects(raw_body, _BOM_KEY_ANCHOR_RE)
        if parsed_objs:
            mapped = [_map_bom_dict(obj) for obj in parsed_objs]
            return [m for m in mapped if any(m.values())]

    soup = BeautifulSoup(html_text, "lxml")
    table = soup.find(id="list_table") or soup.select_one("table.list_table")
    if table is None:
        return []

    rows = table.find_all("tr")
    if not rows:
        return []

    header_map: Dict[int, str] = {}
    start_row = 0
    first_ths = rows[0].find_all("th", recursive=False)
    if first_ths:
        start_row = 1
        for idx, th in enumerate(first_ths):
            lbl = fold_vietnamese_text(th.get_text(" ", strip=True))
            if "model" in lbl:
                header_map[idx] = "model"
            elif "passcode" in lbl or "mtr" in lbl:
                header_map[idx] = "mtr_desc" if ("desc" in lbl or "ten" in lbl) else "mtr_code"
            elif "part" in lbl:
                header_map[idx] = "part_no"
            elif "comp" in lbl or "linh kien" in lbl:
                header_map[idx] = "comp_name" if ("desc" in lbl or "ten" in lbl or "name" in lbl) else "comp_code"
            elif "customer" in lbl or "khach hang" in lbl:
                header_map[idx] = "customer_code" if ("code" in lbl or "ma" in lbl) else "customer_name"
            elif "pm" in lbl:
                header_map[idx] = "pm_level"

    items: List[Dict[str, Any]] = []
    for tr in rows[start_row:]:
        if tr.find("th", recursive=False):
            continue
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        cells = [_clean_text(td.get_text(" ", strip=True)) for td in tds]
        if header_map:
            rec: Dict[str, str] = {
                "model": "",
                "mtr_code": "",
                "part_no": "",
                "mtr_desc": "",
                "comp_code": "",
                "comp_name": "",
                "customer_code": "",
                "customer_name": "",
                "pm_level": "",
            }
            for idx, field_key in header_map.items():
                if idx < len(cells):
                    rec[field_key] = cells[idx]
        elif len(cells) >= 10:
            rec = {
                "model": cells[1],
                "mtr_code": cells[2],
                "part_no": cells[3],
                "mtr_desc": cells[4],
                "comp_code": cells[5],
                "comp_name": cells[6],
                "customer_code": cells[7],
                "customer_name": cells[8],
                "pm_level": cells[9],
            }
        elif len(cells) >= 6:
            rec = {
                "model": "",
                "mtr_code": cells[1],
                "part_no": "",
                "mtr_desc": "",
                "comp_code": cells[2],
                "comp_name": cells[3],
                "customer_code": "",
                "customer_name": cells[4],
                "pm_level": cells[5],
            }
        else:
            continue

        if any(rec.values()):
            items.append(rec)
    return items


def parse_equipment_page(html_text: str) -> Dict[str, Any]:
    """Parse `DOCServlet?action=5246` equipment search result page."""
    if not html_text or not str(html_text).strip():
        return {
            "items": [],
            "current_page": 1,
            "total_pages": 0,
            "expected_count": None,
        }

    soup = BeautifulSoup(html_text, "lxml")

    current_page = 1
    page_input = soup.find("input", attrs={"name": "edtPageNumber"}) or soup.find(id="edtPageNumber")
    if page_input is not None:
        parsed_curr = _parse_int_clean(page_input.get("value", ""))
        if parsed_curr and parsed_curr >= 1:
            current_page = parsed_curr
    else:
        curr_span = soup.select_one("#spanCurrentPage")
        if curr_span is not None:
            parsed_curr = _parse_int_clean(curr_span.get_text(" ", strip=True))
            if parsed_curr and parsed_curr >= 1:
                current_page = parsed_curr

    total_pages: Optional[int] = None
    span_total_page = soup.select_one("#spanTotalPage")
    if span_total_page is not None:
        total_pages = _parse_int_clean(span_total_page.get_text(" ", strip=True))

    page_text_all = _clean_text(soup.get_text(" ", strip=True))
    if total_pages is None:
        m_ratio = _PAGE_RATIO_RE.search(page_text_all)
        if m_ratio:
            current_page = int(m_ratio.group(1))
            total_pages = int(m_ratio.group(2))

    expected_count: Optional[int] = None
    for sel in ("#spanTotalRow", "#spanTotalRecord", "#spanTotalCount"):
        el = soup.select_one(sel)
        if el is not None:
            expected_count = _parse_int_clean(el.get_text(" ", strip=True))
            if expected_count is not None:
                break
    if expected_count is None:
        m_rows = _PAGER_ROW_COUNT_RE.search(page_text_all)
        if m_rows:
            expected_count = _parse_int_clean(m_rows.group(1))

    # Optional `let raw` JS array carrying Quantity and fields
    qty_by_id: Dict[str, str] = {}
    qty_by_pair: Dict[Tuple[str, str], str] = {}
    raw_items_list: List[Dict[str, str]] = []
    raw_body = _extract_raw_js_block(html_text)
    if raw_body:
        raw_items_list = _parse_key_anchored_objects(raw_body, _EQUIP_KEY_ANCHOR_RE)
        for obj in raw_items_list:
            q_val = _clean_text(obj.get("Quantity") or obj.get("quantity") or "")
            id_val = _clean_text(obj.get("Id") or obj.get("id") or "")
            pc_val = _clean_text(obj.get("ProcessCode") or "")
            dc_val = _clean_text(obj.get("DeviceCode") or "")
            if id_val and q_val:
                qty_by_id[id_val] = q_val
            if (pc_val or dc_val) and q_val:
                qty_by_pair[(pc_val, dc_val)] = q_val

    table = soup.find(id="list_table") or soup.select_one("table.list_table")
    items: List[Dict[str, Any]] = []
    if table is not None:
        rows = table.find_all("tr")
        for row_idx, tr in enumerate(rows):
            if tr.find("th", recursive=False):
                continue
            tds = tr.find_all("td", recursive=False)
            if not tds:
                continue
            cells = [_clean_text(td.get_text(" ", strip=True)) for td in tds]
            first_cell_f = fold_vietnamese_text(cells[0]) if cells else ""
            second_cell_f = fold_vietnamese_text(cells[1]) if len(cells) > 1 else ""
            if first_cell_f in ("stt", "no", "no.") or second_cell_f in (
                "ma cong doan",
                "process code",
                "processcode",
                "chung loai",
            ):
                continue
            btn = tr.select_one("a.btnEdit") or tr.select_one(".btnEdit")

            def _clean_eq_val(v: Any) -> str:
                txt = _clean_text(v)
                return _clean_text(_RESULT_NUM_TAIL_RE.sub("", txt))

            equip_id = _clean_eq_val(btn.get("data-id")) if btn is not None else ""
            process_code = _clean_eq_val(btn.get("data-processcode")) if btn is not None else ""
            process_name = _clean_eq_val(btn.get("data-processname")) if btn is not None else ""
            device_name = _clean_eq_val(btn.get("data-devicename")) if btn is not None else ""
            device_code = _clean_eq_val(btn.get("data-devicecode")) if btn is not None else ""
            note = _clean_eq_val(btn.get("data-note")) if btn is not None else ""
            quantity = _clean_eq_val(btn.get("data-quantity")) if btn is not None else ""

            if not process_code and len(cells) > 1:
                process_code = _clean_eq_val(cells[1])
            if not process_name and len(cells) > 2:
                process_name = _clean_eq_val(cells[2])
            if not device_name and len(cells) > 3:
                device_name = _clean_eq_val(cells[3])
            if not device_code and len(cells) > 4:
                device_code = _clean_eq_val(cells[4])
            if not quantity and len(cells) >= 7:
                # Common layout: STT | ProcessCode | ProcessName | DeviceName | DeviceCode | Quantity | Note | Edit
                c5 = _clean_eq_val(cells[5])
                quantity = c5 if (c5.isdigit() or len(cells) >= 8) else ""
            if not note:
                if len(cells) >= 8:
                    note = _clean_eq_val(cells[6])
                elif len(cells) >= 7 and quantity:
                    note = _clean_eq_val(cells[6])
                elif len(cells) >= 6 and not quantity:
                    note = _clean_eq_val(cells[5])

            if not quantity:
                if equip_id and equip_id in qty_by_id:
                    quantity = _clean_eq_val(qty_by_id[equip_id])
                elif (process_code, device_code) in qty_by_pair:
                    quantity = _clean_eq_val(qty_by_pair[(process_code, device_code)])
                elif row_idx < len(raw_items_list):
                    quantity = _clean_eq_val(raw_items_list[row_idx].get("Quantity") or "")

            if fold_vietnamese_text(process_code) in ("ma cong doan", "process code", "processcode") and fold_vietnamese_text(device_code) in ("ma thiet bi", "device code", "devicecode"):
                continue

            if any((equip_id, process_code, process_name, device_name, device_code)):
                items.append(
                    {
                        "equip_id": equip_id,
                        "process_code": process_code,
                        "process_name": process_name,
                        "device_name": device_name,
                        "device_code": device_code,
                        "note": note,
                        "quantity": quantity,
                    }
                )
    elif raw_items_list:
        for obj in raw_items_list:
            pc_v = _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("ProcessCode") or "")))
            dc_v = _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("DeviceCode") or "")))
            if fold_vietnamese_text(pc_v) in ("ma cong doan", "process code", "processcode"):
                continue
            if pc_v or dc_v:
                items.append(
                    {
                        "equip_id": _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("Id") or obj.get("id") or ""))),
                        "process_code": pc_v,
                        "process_name": _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("ProcessName") or ""))),
                        "device_name": _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("DeviceName") or ""))),
                        "device_code": dc_v,
                        "note": _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("Note") or obj.get("note") or ""))),
                        "quantity": _clean_text(_RESULT_NUM_TAIL_RE.sub("", _clean_text(obj.get("Quantity") or obj.get("quantity") or ""))),
                    }
                )

    if total_pages is None:
        total_pages = 1 if items else 0

    return {
        "items": items,
        "current_page": current_page,
        "total_pages": total_pages,
        "expected_count": expected_count,
    }


# ---------------------------------------------------------------------------
# CrawlState Persistence (Secret-Free, Atomic)
# ---------------------------------------------------------------------------


@dataclass
class CrawlState:
    run_id: str
    subsystem_code: str = SUBSYSTEM_CODE
    started_at: str = ""
    updated_at: str = ""
    status: str = "initialized"
    expected_count: Optional[int] = None
    estimated_bytes: int = 0
    current_page: int = 0
    total_pages: Optional[int] = None
    completed_scopes: List[str] = field(default_factory=list)
    completed_record_uids: List[str] = field(default_factory=list)
    pending_items: List[Dict[str, Any]] = field(default_factory=list)
    url_cache: Dict[str, str] = field(default_factory=dict)
    bom_completed: bool = False
    equip_current_page: int = 0
    equip_total_pages: Optional[int] = None
    last_error: str = ""


def _sanitize_state_dict(raw: Dict[str, Any]) -> Dict[str, Any]:
    cleaned: Dict[str, Any] = {}
    for k, v in raw.items():
        if str(k).lower() in _SECRET_STATE_KEYS:
            continue
        cleaned[k] = v
    return cleaned


def _backup_corrupt_state_file(path: Path) -> None:
    try:
        if path.exists() and path.stat().st_size > 0:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
            backup_path = path.with_name(f"{path.name}.corrupt.{stamp}")
            os.replace(path, backup_path)
    except OSError:
        pass


def load_crawl_state(state_path: Path) -> Optional[CrawlState]:
    """Load CrawlState from UTF-8 JSON; backs up corrupt files and returns None cleanly."""
    path = Path(state_path)
    if not path.exists():
        return None
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.warning("Failed to read crawl state %s: %s", path, exc)
        return None

    if not raw_text.strip():
        logger.warning("Empty crawl state file at %s; ignoring.", path)
        return None

    try:
        raw = json.loads(raw_text)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("Corrupt JSON in crawl state %s (%s); backing up and resetting.", path, exc)
        _backup_corrupt_state_file(path)
        return None

    if not isinstance(raw, dict):
        logger.warning(
            "Invalid crawl_state.json root type %s at %s; backing up and resetting.",
            type(raw).__name__,
            path,
        )
        _backup_corrupt_state_file(path)
        return None

    data = _sanitize_state_dict(raw)
    try:
        return CrawlState(
            run_id=str(data.get("run_id") or f"run_{_utc_now_compact()}"),
            subsystem_code=str(data.get("subsystem_code") or SUBSYSTEM_CODE),
            started_at=str(data.get("started_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
            status=str(data.get("status") or "initialized"),
            expected_count=(
                int(data["expected_count"])
                if data.get("expected_count") is not None and str(data.get("expected_count")).strip() != ""
                else None
            ),
            estimated_bytes=int(data.get("estimated_bytes") or 0),
            current_page=int(data.get("current_page") or 0),
            total_pages=(
                int(data["total_pages"])
                if data.get("total_pages") is not None and str(data.get("total_pages")).strip() != ""
                else None
            ),
            completed_scopes=[str(x) for x in (data.get("completed_scopes") or [])],
            completed_record_uids=[str(x) for x in (data.get("completed_record_uids") or [])],
            pending_items=[
                _sanitize_state_dict(item)
                for item in (data.get("pending_items") or [])
                if isinstance(item, dict)
            ],
            url_cache={
                str(k): str(v)
                for k, v in (data.get("url_cache") or {}).items()
                if str(k).strip() and str(v).strip()
            },
            bom_completed=bool(data.get("bom_completed", False)),
            equip_current_page=int(data.get("equip_current_page") or 0),
            equip_total_pages=(
                int(data["equip_total_pages"])
                if data.get("equip_total_pages") is not None and str(data.get("equip_total_pages")).strip() != ""
                else None
            ),
            last_error=str(data.get("last_error") or ""),
        )
    except (TypeError, ValueError) as exc:
        logger.warning("Malformed fields in crawl state %s (%s); backing up and resetting.", path, exc)
        _backup_corrupt_state_file(path)
        return None


def save_crawl_state(state: CrawlState, state_path: Path) -> Path:
    """Atomically write secret-free CrawlState to UTF-8 JSON via `.part` + `os.replace`."""
    path = Path(state_path)
    state.updated_at = _utc_now_iso()
    payload = _sanitize_state_dict(asdict(state))
    atomic_write_text(
        path,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
    )
    return path


# ---------------------------------------------------------------------------
# Excel Row Counter (`DOCServlet?action=5050`)
# ---------------------------------------------------------------------------


def count_excel_export_rows(xlsx_path: Path) -> int:
    """Count data rows inside official `B234_SearchList.xlsx` (`action=5050`)."""
    wb = openpyxl.load_workbook(str(xlsx_path), read_only=True, data_only=True)
    try:
        ws = wb.active
        if hasattr(ws, "reset_dimensions"):
            ws.reset_dimensions()
        non_empty_rows: List[Tuple[Any, ...]] = []
        for row in ws.iter_rows(values_only=True):
            if any(cell is not None and str(cell).strip() != "" for cell in row):
                non_empty_rows.append(row)
        if not non_empty_rows:
            return 0

        # Detect header row: prioritize exact 'stt' match before 'ma'/'item'/'code'
        header_idx = 0
        matched = False
        for idx, row in enumerate(non_empty_rows[:5]):
            if any(fold_vietnamese_text(str(c or "")) == "stt" for c in row[:4]):
                header_idx = idx
                matched = True
                break
        if not matched:
            for idx, row in enumerate(non_empty_rows[:5]):
                first_cells = " ".join(fold_vietnamese_text(str(c or "")) for c in row[:4])
                if re.search(r"\b(?:ma|item|code)\b", first_cells):
                    header_idx = idx
                    break
        return max(0, len(non_empty_rows) - (header_idx + 1))
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Part1Crawler
# ---------------------------------------------------------------------------


class Part1Crawler:
    """Strictly sequential, resumable crawler for Intramart Part 1 (Bộ 2.3.4 điểm)."""

    def __init__(
        self,
        storage_dir: Optional[Union[str, Path]] = None,
        delay: float = DEFAULT_DELAY_SECONDS,
        session: Optional[requests.Session] = None,
        file_session: Optional[requests.Session] = None,
        min_free_gb: float = 2.0,
        incremental: bool = True,
        allow_zero_delay_for_test: bool = False,
        update_file_mode: str = "new_only",
        redownload_uids: Optional[Sequence[str]] = None,
    ) -> None:
        cfg = load_config()
        resolved_dir = Path(storage_dir) if storage_dir is not None else Path(cfg.storage_dir)
        self.storage_dir = resolved_dir
        self.allow_zero_delay_for_test = bool(allow_zero_delay_for_test)
        raw_delay = float(delay)
        if self.allow_zero_delay_for_test:
            self.delay = max(0.0, raw_delay)
        else:
            self.delay = max(raw_delay, MIN_DELAY_SECONDS)

        self.session = session
        self.file_session = file_session
        self.min_free_gb = float(min_free_gb)
        eff_mode, eff_inc = _normalize_update_file_mode(
            update_file_mode, incremental=bool(incremental)
        )
        self.incremental = eff_inc
        self.update_file_mode = eff_mode
        self.redownload_uids: List[str] = sorted(_load_redownload_uid_set(redownload_uids))
        self.max_workers = 1
        self._request_count = 0

    def _throttle(self) -> None:
        if self._request_count > 0 and self.delay > 0:
            time.sleep(self.delay)
        self._request_count += 1

    def _get_file_session(self) -> requests.Session:
        """Return a cookie-free session for `192.168.40.23` (or test-mocked session)."""
        if self.file_session is not None:
            return self.file_session

        # Preserve mocked/subclassed sessions in offline unit tests when file_session wasn't explicitly set
        if self.session is not None:
            is_custom_type = type(self.session) is not requests.Session
            has_mock_get = hasattr(getattr(self.session, "get", None), "assert_called")
            http_adapter = getattr(self.session, "adapters", {}).get("http://")
            has_custom_adapter = (
                http_adapter is not None and type(http_adapter) is not requests.adapters.HTTPAdapter
            )
            if is_custom_type or has_mock_get or has_custom_adapter:
                return self.session

        enable_http10_compat()
        sess = requests.Session()
        sess.trust_env = False
        sess.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0"
                ),
                "Accept": "*/*",
            }
        )
        self.file_session = sess
        return sess

    def _state_path(self, ws: Dict[str, Path]) -> Path:
        return ws["logs"] / "crawl_state.json"

    def preflight(
        self,
        expected_count: Optional[int] = None,
        estimated_bytes: Optional[int] = None,
        avg_bytes_per_record: int = 512 * 1024,
    ) -> Dict[str, Any]:
        """Verify multi-drive disk space, estimate volume, and initialize workspace + SQLite."""
        if estimated_bytes is not None:
            est_bytes = max(0, int(estimated_bytes))
        else:
            count_val = int(expected_count) if expected_count is not None else 0
            est_bytes = estimate_download_bytes(count_val, avg_bytes_per_record=avg_bytes_per_record)

        drives = report_system_disk_space(
            self.storage_dir,
            estimated_bytes=est_bytes,
            min_free_gb=self.min_free_gb,
        )
        storage_disk = next(iter(drives.values()))
        ws = ensure_part1_workspace(self.storage_dir)
        db_path = init_catalog_db(ws["root"])

        return {
            "storage_disk": storage_disk,
            "drives": drives,
            "estimated_bytes": est_bytes,
            "sufficient": storage_disk.sufficient,
            "workspace": {k: str(v) for k, v in ws.items()},
            "db_path": str(db_path),
        }

    def _check_response_session_expired(
        self,
        resp: requests.Response,
        expected_markers: Tuple[str, ...] = (),
        allow_binary: bool = False,
    ) -> bool:
        status = int(getattr(resp, "status_code", 0) or 0)
        if status in (401, 403):
            return True

        history = getattr(resp, "history", None) or []
        for prev in history:
            prev_status = int(getattr(prev, "status_code", 0) or 0)
            prev_headers = dict(getattr(prev, "headers", {}) or {})
            if is_session_expired_response(prev_status, "", headers=prev_headers):
                return True

        content = getattr(resp, "content", b"") or b""
        if allow_binary and content.startswith(b"PK\x03\x04"):
            return False

        headers = dict(getattr(resp, "headers", {}) or {})
        body_text = getattr(resp, "text", "") or ""
        return is_session_expired_response(
            status, body_text, headers=headers, expected_markers=expected_markers
        )

    def _probe_session_expired(self, url: str = PART1_BASE_URL) -> bool:
        """Probe Part 1 landing URL after 0-byte / empty HTTP 200 responses to verify session state."""
        target = (url or "").strip() or PART1_BASE_URL
        if self.session is None:
            return False
        try:
            self._throttle()
            probe_resp = self.session.get(
                target,
                timeout=20,
                allow_redirects=False,
            )
        except requests.RequestException:
            return False

        try:
            if self._check_response_session_expired(
                probe_resp,
                expected_markers=(
                    "tbllist",
                    "formvm",
                    "edtpagenumber",
                    "list_item",
                    "spantotalpage",
                ),
            ):
                return True
            sc = int(getattr(probe_resp, "status_code", 0) or 0)
            hdrs = dict(getattr(probe_resp, "headers", {}) or {})
            ct = str(hdrs.get("Content-Type") or hdrs.get("content-type") or "").lower()
            if sc == 200 and ("html" in ct or not ct):
                body_lower = (getattr(probe_resp, "text", "") or "").lower()
                if any(m in body_lower for m in _INTRAMART_ATTACHMENT_LOGIN_MARKERS):
                    return True
            return False
        finally:
            if hasattr(probe_resp, "close"):
                try:
                    probe_resp.close()
                except Exception:
                    pass

    def _seed_url_cache_from_db(self, db_path: Path, storage_root: Path) -> Dict[str, str]:
        cache: Dict[str, str] = {}
        with contextlib.closing(_connect_db(db_path)) as conn:
            rows = conn.execute(
                """
                SELECT source_url, local_relpath
                FROM attachments
                WHERE subsystem_code = ? AND download_status = 'ok' AND local_relpath != ''
                """,
                (SUBSYSTEM_CODE,),
            ).fetchall()
        for row in rows:
            src_url = (row["source_url"] or "").strip()
            rel_path = (row["local_relpath"] or "").strip()
            if not src_url or not rel_path:
                continue
            resolved = _resolve_under_root(storage_root, rel_path)
            if resolved is not None and resolved.is_file():
                rel_posix = resolved.relative_to(storage_root.resolve()).as_posix()
                cache[src_url] = rel_posix
                enc = encode_attachment_url(src_url)
                if enc:
                    cache[enc] = rel_posix
        return cache

    def _load_attachments_from_db(
        self,
        db_path: Path,
        storage_root: Path,
        include_existing_ok: bool = False,
    ) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        with contextlib.closing(_connect_db(db_path)) as conn:
            rows = conn.execute(
                """
                SELECT a.*, r.item_code, r.manage_no, r.doc_no, r.doc_status
                FROM attachments a
                JOIN catalog_records r ON r.record_uid = a.record_uid
                WHERE a.subsystem_code = ?
                ORDER BY CASE
                    WHEN a.download_status = 'pending' THEN 0
                    WHEN a.download_status = 'failed' THEN 1
                    ELSE 2
                END, a.record_uid, a.att_uid
                """,
                (SUBSYSTEM_CODE,),
            ).fetchall()

        row_keys = rows[0].keys() if rows else ()
        has_etag = "remote_etag" in row_keys
        has_lm = "remote_last_modified" in row_keys
        has_sha = "sha256" in row_keys
        has_canon = "canonical_uid" in row_keys
        has_ever = "ever_downloaded" in row_keys
        has_doc_status = "doc_status" in row_keys

        for row in rows:
            status = (row["download_status"] or "").strip()
            local_rel = (row["local_relpath"] or "").strip()
            resolved = _resolve_under_root(storage_root, local_rel) if local_rel else None
            exists_ok = bool(resolved is not None and resolved.is_file())
            if not include_existing_ok and status == "ok" and exists_ok:
                continue
            canon_val = (row["canonical_uid"] or "") if has_canon else ""
            ever_val = int(row["ever_downloaded"] or 0) if has_ever else 0
            if not ever_val and (status == "ok" or canon_val):
                ever_val = 1
            items.append(
                {
                    "att_uid": row["att_uid"],
                    "record_uid": row["record_uid"],
                    "item_code": row["item_code"] or "",
                    "manage_no": row["manage_no"] or "",
                    "doc_no": row["doc_no"] or "",
                    "doc_status": (row["doc_status"] or "") if has_doc_status else "",
                    "original_filename": row["original_filename"] or "",
                    "source_url": row["source_url"] or "",
                    "local_relpath": local_rel,
                    "file_size": row["file_size"],
                    "sha256": (row["sha256"] or "") if has_sha else "",
                    "canonical_uid": canon_val,
                    "ever_downloaded": ever_val,
                    "remote_etag": (row["remote_etag"] or "") if has_etag else "",
                    "remote_last_modified": (row["remote_last_modified"] or "") if has_lm else "",
                    "download_status": status or "pending",
                    "exists_on_disk": exists_ok,
                }
            )
        return items

    def _load_pending_attachments_from_db(
        self, db_path: Path, storage_root: Path
    ) -> List[Dict[str, Any]]:
        return self._load_attachments_from_db(
            db_path, storage_root, include_existing_ok=False
        )

    def _record_crawl_run(self, db_path: Path, run_meta: Dict[str, Any]) -> None:
        with contextlib.closing(_connect_db(db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO crawl_runs (
                        run_id, subsystem_code, started_at, finished_at, expected_count,
                        estimated_bytes, fetched_records, downloaded_files, failed_files,
                        status, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        subsystem_code = excluded.subsystem_code,
                        started_at = excluded.started_at,
                        finished_at = excluded.finished_at,
                        expected_count = excluded.expected_count,
                        estimated_bytes = excluded.estimated_bytes,
                        fetched_records = excluded.fetched_records,
                        downloaded_files = excluded.downloaded_files,
                        failed_files = excluded.failed_files,
                        status = excluded.status,
                        notes = excluded.notes
                    """,
                    (
                        run_meta["run_id"],
                        SUBSYSTEM_CODE,
                        run_meta["started_at"],
                        run_meta.get("finished_at"),
                        run_meta.get("expected_count"),
                        int(run_meta.get("estimated_bytes") or 0),
                        int(run_meta.get("fetched_records") or 0),
                        int(run_meta.get("downloaded_files") or 0),
                        int(run_meta.get("failed_files") or 0),
                        run_meta["status"],
                        run_meta.get("notes") or "",
                    ),
                )

    def _get_db_counts(self, db_path: Path, storage_root: Path) -> Dict[str, int]:
        with contextlib.closing(_connect_db(db_path)) as conn:
            rec_count = conn.execute(
                "SELECT COUNT(*) FROM catalog_records WHERE subsystem_code = ?",
                (SUBSYSTEM_CODE,),
            ).fetchone()[0]
            att_rows = conn.execute(
                "SELECT local_relpath, download_status FROM attachments WHERE subsystem_code = ?",
                (SUBSYSTEM_CODE,),
            ).fetchall()
            bom_count = conn.execute(
                "SELECT COUNT(*) FROM bom_items WHERE subsystem_code = ?",
                (SUBSYSTEM_CODE,),
            ).fetchone()[0]
            equip_count = conn.execute(
                "SELECT COUNT(*) FROM equipment_items WHERE subsystem_code = ?",
                (SUBSYSTEM_CODE,),
            ).fetchone()[0]

        ok_on_disk = 0
        failed = 0
        pending = 0
        missing_on_disk = 0
        for row in att_rows:
            st = (row["download_status"] or "").strip()
            rel = (row["local_relpath"] or "").strip()
            resolved = _resolve_under_root(storage_root, rel) if rel else None
            exists = bool(resolved is not None and resolved.is_file())
            if st == "ok":
                if exists:
                    ok_on_disk += 1
                else:
                    missing_on_disk += 1
            elif st == "pending":
                pending += 1
            else:
                failed += 1
        return {
            "fetched_records": int(rec_count),
            "downloaded_files": ok_on_disk,
            "failed_files": failed,
            "pending_files": pending,
            "missing_on_disk": missing_on_disk,
            "total_attachments": len(att_rows),
            "bom_count": int(bom_count),
            "equipment_count": int(equip_count),
        }

    def _update_attachment_status(
        self,
        db_path: Path,
        att_uid: str,
        download_status: str,
        local_relpath: str = "",
        file_ext: str = "",
        file_size: Optional[int] = None,
        sha256: str = "",
        http_status: Optional[int] = None,
        error_message: str = "",
        downloaded_at: str = "",
        remote_etag: Optional[str] = None,
        remote_last_modified: Optional[str] = None,
        canonical_uid: Optional[str] = None,
    ) -> None:
        with contextlib.closing(_connect_db(db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE attachments
                    SET local_relpath = COALESCE(NULLIF(?, ''), local_relpath),
                        file_ext = COALESCE(NULLIF(?, ''), file_ext),
                        file_size = COALESCE(?, file_size),
                        sha256 = COALESCE(NULLIF(?, ''), sha256),
                        remote_etag = CASE WHEN ? IS NOT NULL THEN ? ELSE remote_etag END,
                        remote_last_modified = CASE WHEN ? IS NOT NULL THEN ? ELSE remote_last_modified END,
                        canonical_uid = CASE WHEN ? IS NOT NULL THEN ? ELSE canonical_uid END,
                        ever_downloaded = CASE WHEN ? = 'ok' THEN 1 ELSE ever_downloaded END,
                        download_status = ?,
                        http_status = ?,
                        error_message = ?,
                        downloaded_at = COALESCE(NULLIF(?, ''), downloaded_at)
                    WHERE att_uid = ?
                    """,
                    (
                        local_relpath,
                        file_ext,
                        file_size,
                        sha256,
                        remote_etag,
                        remote_etag or "",
                        remote_last_modified,
                        remote_last_modified or "",
                        canonical_uid,
                        canonical_uid or "",
                        download_status,
                        download_status,
                        http_status,
                        error_message,
                        downloaded_at,
                        att_uid,
                    ),
                )

    def _choose_attachment_target(
        self,
        db_path: Path,
        storage_root: Path,
        record_uid: str,
        att_uid: str,
        item_code: str,
        manage_no: str,
        doc_no: str,
        original_filename: str,
    ) -> Path:
        safe_rec_key = safe_record_folder_name(
            record_uid,
            item_code=item_code,
            manage_no=manage_no,
            doc_no=doc_no,
        )
        rec_files_rel_dir = Path("01_Bo_2_3_4_Diem") / "files" / safe_rec_key
        target_path = ensure_safe_target_path(
            storage_root, rec_files_rel_dir, original_filename or f"attachment_{att_uid[:8]}"
        )
        candidate_rel = target_path.resolve().relative_to(storage_root.resolve()).as_posix()

        with contextlib.closing(_connect_db(db_path)) as conn:
            rows = conn.execute(
                "SELECT att_uid, local_relpath FROM attachments WHERE record_uid = ?",
                (record_uid,),
            ).fetchall()
        path_owner = {
            (r["local_relpath"] or "").strip(): r["att_uid"]
            for r in rows
            if (r["local_relpath"] or "").strip()
        }
        owner = path_owner.get(candidate_rel)
        if owner is not None and owner != att_uid:
            p_safe = Path(target_path.name)
            stem_part = p_safe.stem
            max_stem = max(1, 75 - 2 - len(att_uid[:8]) - len(p_safe.suffix))
            if len(stem_part) > max_stem:
                stem_part = stem_part[:max_stem].rstrip(" ._") or "f"
            disambig_name = f"{stem_part}__{att_uid[:8]}{p_safe.suffix}"
            target_path = ensure_safe_target_path(storage_root, rec_files_rel_dir, disambig_name)
        return target_path

    def _estimate_bytes_via_head(
        self,
        unique_urls: Sequence[str],
        head_sample: int,
        fallback_expected_count: int,
    ) -> Tuple[int, Dict[str, Any]]:
        if not unique_urls:
            return estimate_download_bytes(fallback_expected_count), {
                "head_checked": 0,
                "head_with_length": 0,
                "unique_urls": 0,
            }

        if head_sample <= 0 or len(unique_urls) <= head_sample:
            sample_urls = list(unique_urls)
        else:
            step = len(unique_urls) / float(head_sample)
            sample_urls = [unique_urls[int(i * step)] for i in range(head_sample)]

        file_sess = self._get_file_session()
        lengths: List[int] = []
        checked = 0
        for url in sample_urls:
            checked += 1
            try:
                self._throttle()
                resp = file_sess.head(url, allow_redirects=True, timeout=30)
                cl_raw = (resp.headers or {}).get("Content-Length") or (resp.headers or {}).get("content-length")
                if cl_raw is not None and str(cl_raw).strip().isdigit():
                    lengths.append(int(str(cl_raw).strip()))
            except requests.RequestException as exc:
                logger.warning("HEAD request failed for %s: %s", url, exc)

        if lengths:
            avg_size = sum(lengths) / float(len(lengths))
            est_total = int(avg_size * len(unique_urls) * 1.15)
        else:
            est_total = estimate_download_bytes(
                max(fallback_expected_count, len(unique_urls))
            )

        return est_total, {
            "head_checked": checked,
            "head_with_length": len(lengths),
            "unique_urls": len(unique_urls),
        }

    def _scan_pages_phase(
        self,
        ws: Dict[str, Path],
        state: CrawlState,
        start_page: int = 1,
        max_pages: Optional[int] = None,
        max_records: Optional[int] = None,
        head_sample: int = 50,
        preserve_ok_status: bool = True,
    ) -> Tuple[int, Optional[str]]:
        """Sequentially fetch Excel count, scan search pages, and estimate attachment bytes.

        Returns `(exit_code, error_note)`.
        """
        if self.session is None:
            raise ValueError("Intramart session is required for scanning search pages.")

        db_path = ws["db_path"]
        state_path = self._state_path(ws)

        excel_expected: Optional[int] = state.expected_count
        if start_page <= 1 and excel_expected is None:
            try:
                self._throttle()
                excel_resp = self.session.post(
                    PART1_EXCEL_URL,
                    data=build_search_payload(page_number=1),
                    timeout=60,
                    allow_redirects=False,
                )
                if self._check_response_session_expired(excel_resp, allow_binary=True):
                    state.status = "paused_session_expired"
                    state.last_error = "Session expired while fetching B234_SearchList.xlsx (action=5050)."
                    save_crawl_state(state, state_path)
                    counts = self._get_db_counts(db_path, ws["root"])
                    self._record_crawl_run(
                        db_path,
                        {
                            "run_id": state.run_id,
                            "started_at": state.started_at,
                            "finished_at": _utc_now_iso(),
                            "expected_count": state.expected_count,
                            "estimated_bytes": state.estimated_bytes,
                            **counts,
                            "status": "paused_session_expired",
                            "notes": state.last_error,
                        },
                    )
                    return EXIT_SESSION_EXPIRED, state.last_error

                content = getattr(excel_resp, "content", b"") or b""
                if int(getattr(excel_resp, "status_code", 0) or 0) == 200 and content.startswith(b"PK\x03\x04"):
                    excel_target = ws["exports"] / "B234_SearchList.xlsx"
                    part_path = Path(f"{excel_target}.part")
                    try:
                        with part_path.open("wb") as fh:
                            fh.write(content)
                        os.replace(part_path, excel_target)
                    except Exception:
                        if part_path.exists():
                            part_path.unlink()
                        raise
                    try:
                        excel_expected = count_excel_export_rows(excel_target)
                        if excel_expected is not None and excel_expected > 0:
                            state.expected_count = excel_expected
                    except Exception as exc:
                        logger.warning(
                            "Failed to count rows in action=5050 Excel %s (%s); falling back to pager count.",
                            excel_target,
                            exc,
                        )
                else:
                    logger.warning(
                        "action=5050 did not return XLSX (status=%s); falling back to pager count.",
                        getattr(excel_resp, "status_code", None),
                    )
            except requests.RequestException as exc:
                logger.warning("Failed to fetch action=5050 Excel export: %s", exc)

        page_num = max(1, int(start_page))
        pages_fetched_this_run = 0
        total_records_fetched = len(state.completed_record_uids)
        seen_scan_uids: List[str] = []
        aborted_early = False

        existing_ok_att: Dict[str, sqlite3.Row] = {}
        existing_ok_by_url: Dict[str, sqlite3.Row] = {}
        canon_by_url: Dict[str, sqlite3.Row] = {}
        if preserve_ok_status:
            with contextlib.closing(_connect_db(db_path)) as conn:
                ok_rows = conn.execute(
                    """
                    SELECT att_uid, source_url, local_relpath, file_size, sha256,
                           remote_etag, remote_last_modified, canonical_uid,
                           ever_downloaded, download_status, http_status, downloaded_at
                    FROM attachments
                    WHERE subsystem_code = ?
                      AND (download_status = 'ok' OR ever_downloaded = 1)
                    ORDER BY CASE WHEN download_status = 'ok' THEN 0 ELSE 1 END,
                             downloaded_at DESC, att_uid ASC
                    """,
                    (SUBSYSTEM_CODE,),
                ).fetchall()
                cf_rows = conn.execute(
                    """
                    SELECT canonical_uid, canonical_relpath, sha256, size_bytes, etag,
                           last_modified, primary_url, ever_downloaded, updated_at
                    FROM canonical_files
                    WHERE ever_downloaded = 1 AND primary_url != ''
                    """
                ).fetchall()
            for row in ok_rows:
                existing_ok_att[row["att_uid"]] = row
                u_norm = encode_attachment_url((row["source_url"] or "").strip())
                if u_norm:
                    existing_ok_by_url.setdefault(u_norm, row)
            for cf in cf_rows:
                p_u = encode_attachment_url((cf["primary_url"] or "").strip())
                if p_u:
                    canon_by_url.setdefault(p_u, cf)

        while True:
            if max_pages is not None and pages_fetched_this_run >= max_pages:
                aborted_early = True
                break
            if state.total_pages is not None and state.total_pages > 0 and page_num > state.total_pages:
                break
            if max_records is not None and total_records_fetched >= max_records:
                aborted_early = True
                break

            html_text = ""
            has_search_markers = False
            for attempt in range(4):
                try:
                    self._throttle()
                    resp = self.session.post(
                        PART1_SEARCH_URL,
                        data=build_search_payload(page_number=page_num),
                        timeout=60,
                        allow_redirects=False,
                    )
                except requests.RequestException as exc:
                    state.last_error = f"Search page {page_num} request failed: {exc}"
                    save_crawl_state(state, state_path)
                    return EXIT_ERROR, state.last_error

                try:
                    if self._check_response_session_expired(
                        resp, expected_markers=("tblList", "formVM", "list_item")
                    ):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired on search page {page_num}."
                        save_crawl_state(state, state_path)
                        counts = self._get_db_counts(db_path, ws["root"])
                        self._record_crawl_run(
                            db_path,
                            {
                                "run_id": state.run_id,
                                "started_at": state.started_at,
                                "finished_at": _utc_now_iso(),
                                "expected_count": state.expected_count,
                                "estimated_bytes": state.estimated_bytes,
                                **counts,
                                "status": "paused_session_expired",
                                "notes": state.last_error,
                            },
                        )
                        return EXIT_SESSION_EXPIRED, state.last_error

                    status_code = int(getattr(resp, "status_code", 0) or 0)
                    if status_code != 200:
                        state.last_error = f"Unexpected HTTP {status_code} on search page {page_num}."
                        save_crawl_state(state, state_path)
                        return EXIT_ERROR, state.last_error

                    html_text = getattr(resp, "text", "") or ""
                finally:
                    if hasattr(resp, "close"):
                        try:
                            resp.close()
                        except Exception:
                            pass

                stripped_html = html_text.strip()
                lower_html = stripped_html.lower()
                has_search_markers = any(
                    m in lower_html
                    for m in ("<table", "<tr", "formvm", "doctable", "tbllist", "tblitem", "list_item", "tong so")
                )
                if stripped_html and (len(stripped_html) >= 200 or has_search_markers):
                    break
                if attempt < 3:
                    retry_sleep = max(self.delay, 0.5)
                    logger.warning(
                        "Transient short/empty HTTP 200 (len=%d, markers=%s) on Part 1 search page %d; retrying (%d/3) after %.2fs.",
                        len(stripped_html),
                        has_search_markers,
                        page_num,
                        attempt + 1,
                        retry_sleep,
                    )
                    time.sleep(retry_sleep)

            if not html_text.strip() or (len(html_text.strip()) < 200 and not has_search_markers):
                aborted_early = True
                if self._probe_session_expired(PART1_BASE_URL):
                    state.status = "paused_session_expired"
                    state.last_error = (
                        f"Session expired (0-byte/empty HTTP 200 + expired landing probe) on Part 1 page {page_num}."
                    )
                    save_crawl_state(state, state_path)
                    counts = self._get_db_counts(db_path, ws["root"])
                    self._record_crawl_run(
                        db_path,
                        {
                            "run_id": state.run_id,
                            "started_at": state.started_at,
                            "finished_at": _utc_now_iso(),
                            "expected_count": state.expected_count,
                            "estimated_bytes": state.estimated_bytes,
                            **counts,
                            "status": "paused_session_expired",
                            "notes": state.last_error,
                        },
                    )
                    return EXIT_SESSION_EXPIRED, state.last_error
                state.status = "partial_scan"
                state.last_error = (
                    f"Empty/markerless HTTP 200 response (len={len(html_text.strip())}) on Part 1 search page {page_num} after 3 retries."
                )
                save_crawl_state(state, state_path)
                return EXIT_ERROR, state.last_error
            raw_page_path = ws["raw_pages"] / f"page_{page_num:04d}.html"
            atomic_write_text(raw_page_path, html_text)
            raw_page_rel = raw_page_path.resolve().relative_to(ws["root"].resolve()).as_posix()

            parsed = parse_search_page(html_text)
            if parsed["total_pages"] is not None:
                state.total_pages = int(parsed["total_pages"])
            if (state.expected_count is None or state.expected_count <= 0) and parsed["expected_count"]:
                state.expected_count = int(parsed["expected_count"])

            page_records = parsed["records"]
            for rec in page_records:
                rec["raw_page_relpath"] = raw_page_rel

            if page_records:
                if preserve_ok_status:
                    for rec in page_records:
                        rec_uid = rec["record_uid"]
                        for a_idx, att in enumerate(rec.get("attachments") or []):
                            att_url_norm = encode_attachment_url((att.get("source_url") or "").strip())
                            a_uid = make_attachment_uid(
                                rec_uid,
                                source_url=att.get("source_url") or "",
                                original_filename=att.get("original_filename") or "",
                                index=a_idx,
                                att_uid=att.get("att_uid") or "",
                            )
                            prev_row = existing_ok_att.get(a_uid) or (
                                existing_ok_by_url.get(att_url_norm) if att_url_norm else None
                            )
                            if prev_row is not None:
                                att["download_status"] = "ok" if prev_row["download_status"] == "ok" else "ok"
                                att["ever_downloaded"] = 1
                                att["local_relpath"] = prev_row["local_relpath"] or ""
                                att["file_size"] = prev_row["file_size"]
                                att["sha256"] = prev_row["sha256"] or ""
                                att["remote_etag"] = prev_row["remote_etag"] or ""
                                att["remote_last_modified"] = prev_row["remote_last_modified"] or ""
                                att["canonical_uid"] = prev_row["canonical_uid"] or ""
                                att["http_status"] = prev_row["http_status"]
                                att["downloaded_at"] = prev_row["downloaded_at"] or ""
                            elif att_url_norm and att_url_norm in canon_by_url:
                                cf_row = canon_by_url[att_url_norm]
                                att["download_status"] = "ok"
                                att["ever_downloaded"] = 1
                                att["local_relpath"] = cf_row["canonical_relpath"] or ""
                                att["file_size"] = cf_row["size_bytes"]
                                att["sha256"] = cf_row["sha256"] or ""
                                att["remote_etag"] = cf_row["etag"] or ""
                                att["remote_last_modified"] = cf_row["last_modified"] or ""
                                att["canonical_uid"] = cf_row["canonical_uid"] or ""
                                att["http_status"] = 200
                                att["downloaded_at"] = cf_row["updated_at"] or ""

                upsert_part1_records(ws["root"], page_records)
                for rec in page_records:
                    uid = rec["record_uid"]
                    seen_scan_uids.append(uid)
                    if uid not in state.completed_record_uids:
                        state.completed_record_uids.append(uid)
                total_records_fetched = len(state.completed_record_uids)

            state.current_page = page_num
            pages_fetched_this_run += 1
            save_crawl_state(state, state_path)

            if not page_records and (state.total_pages is None or page_num >= state.total_pages):
                break
            if state.total_pages is not None and page_num >= state.total_pages:
                break
            page_num += 1

        has_limit_cap = (max_pages is not None or max_records is not None)
        if (
            not aborted_early
            and not has_limit_cap
            and start_page <= 1
            and len(seen_scan_uids) > 0
        ):
            inactivated = mark_missing_records_inactive(
                ws["root"],
                SUBSYSTEM_CODE,
                seen_scan_uids,
                inactive_label="Không còn sử dụng",
            )
            if inactivated:
                logger.info("Marked %d missing Part 1 records as 'Không còn sử dụng'.", inactivated)

        # Gather pending attachments & unique URLs from SQLite
        pending_items = self._load_pending_attachments_from_db(db_path, ws["root"])
        unique_urls: List[str] = []
        seen_urls: set[str] = set()
        for item in pending_items:
            if int(item.get("ever_downloaded") or 0) == 1:
                continue
            u = encode_attachment_url(item.get("source_url") or "")
            if u and u not in seen_urls:
                seen_urls.add(u)
                unique_urls.append(u)

        counts = self._get_db_counts(db_path, ws["root"])
        if state.expected_count is None or state.expected_count <= 0:
            state.expected_count = counts["fetched_records"]

        est_bytes, head_stats = self._estimate_bytes_via_head(
            unique_urls,
            head_sample=head_sample,
            fallback_expected_count=state.expected_count or counts["fetched_records"],
        )
        scan_complete = (
            state.total_pages is not None
            and state.current_page >= state.total_pages
            and max_records is None
        ) or (max_pages is None and max_records is None)

        state.estimated_bytes = est_bytes
        state.pending_items = pending_items
        if scan_complete:
            state.status = "scanned"
            if "scan_pages" not in state.completed_scopes:
                state.completed_scopes.append("scan_pages")
        else:
            state.status = "partial_scan"
        save_crawl_state(state, state_path)

        self._record_crawl_run(
            db_path,
            {
                "run_id": state.run_id,
                "started_at": state.started_at,
                "finished_at": _utc_now_iso(),
                "expected_count": state.expected_count,
                "estimated_bytes": state.estimated_bytes,
                "fetched_records": counts["fetched_records"],
                "downloaded_files": counts["downloaded_files"],
                "failed_files": counts["failed_files"],
                "status": state.status,
                "notes": (
                    f"pages_scanned={state.current_page}/{state.total_pages}; "
                    f"unique_urls={head_stats['unique_urls']}; "
                    f"head_checked={head_stats['head_checked']}"
                ),
            },
        )
        return EXIT_OK, None

    def _check_url_head(
        self,
        url: str,
        dl_sess: requests.Session,
        is_intramart_host: bool,
        head_cache: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        cached = head_cache.get(url)
        if cached is not None:
            return cached

        info: Dict[str, Any] = {
            "status_code": None,
            "content_length": None,
            "etag": "",
            "last_modified": "",
            "session_expired": False,
            "error": False,
        }
        try:
            self._throttle()
            resp = dl_sess.head(url, allow_redirects=True, timeout=30)
            try:
                sc = int(getattr(resp, "status_code", 0) or 0)
                hdrs = dict(getattr(resp, "headers", {}) or {})
                info["status_code"] = sc
                if sc in (401, 403) and is_intramart_host:
                    info["session_expired"] = True
                elif sc == 200:
                    lowered_hdrs = {str(k).lower(): str(v).strip() for k, v in hdrs.items() if v is not None}
                    cl_raw = lowered_hdrs.get("content-length", "")
                    if cl_raw.isdigit():
                        info["content_length"] = int(cl_raw)
                    info["etag"] = lowered_hdrs.get("etag", "")
                    info["last_modified"] = lowered_hdrs.get("last-modified", "")
            finally:
                if hasattr(resp, "close"):
                    try:
                        resp.close()
                    except Exception:
                        pass
        except requests.RequestException as exc:
            logger.warning("HEAD freshness check failed for %s: %s", url, exc)
            info["error"] = True

        head_cache[url] = info
        return info

    def _download_pending_attachments(
        self,
        ws: Dict[str, Path],
        state: CrawlState,
        limit: Optional[int] = None,
        incremental: bool = True,
        include_existing_ok: bool = True,
        update_file_mode: str = "new_only",
        redownload_uids: Optional[Sequence[str]] = None,
    ) -> Tuple[int, int, int, int, Optional[str]]:
        """Sequentially download/refresh attachments into `shared_files/` Single-Copy Canonical Vault.

        Returns `(exit_code, downloaded_count, failed_count, skipped_unchanged, error_note)`.
        """
        db_path = ws["db_path"]
        storage_root = ws["root"].resolve()
        state_path = self._state_path(ws)

        effective_mode, effective_inc = _normalize_update_file_mode(
            update_file_mode, incremental=incremental
        )
        selected_uids = _load_redownload_uid_set(redownload_uids)
        ever_dl_urls = _seed_ever_downloaded_urls(db_path) if effective_inc else set()

        seeded_url_to_canon, seeded_sha_to_canon, used_relpaths = _seed_canonical_vault_indexes(
            db_path, storage_root
        )
        if effective_inc:
            url_to_canon = dict(seeded_url_to_canon)
            sha_size_to_canon = dict(seeded_sha_to_canon)
            for k, v in list(state.url_cache.items()):
                resolved = _resolve_under_root(storage_root, v)
                if resolved is not None and resolved.is_file():
                    rel_posix = resolved.relative_to(storage_root).as_posix()
                    if rel_posix.startswith(f"{SHARED_FILES_DIRNAME}/"):
                        used_relpaths.add(rel_posix)
                    url_to_canon.setdefault(
                        k,
                        {
                            "canonical_uid": "",
                            "canonical_relpath": rel_posix,
                            "size_bytes": 0,
                            "sha256": "",
                            "etag": "",
                            "last_modified": "",
                        },
                    )
            state.url_cache = {k: v["canonical_relpath"] for k, v in url_to_canon.items()}
            all_items = self._load_attachments_from_db(
                db_path, storage_root, include_existing_ok=include_existing_ok
            )
        else:
            # --force-redownload-all / force_all: ignore prior URL/SHA caches so every unique URL is re-fetched ONCE
            url_to_canon = {}
            sha_size_to_canon = {}
            state.url_cache = {}
            all_items = self._load_attachments_from_db(
                db_path, storage_root, include_existing_ok=True
            )

        if limit is not None:
            all_items = all_items[: max(0, int(limit))]

        file_sess = self._get_file_session()
        head_cache: Dict[str, Dict[str, Any]] = {}
        run_url_to_canon: Dict[str, Dict[str, Any]] = {}
        failed_url_cache: Dict[str, Tuple[Optional[int], str]] = {}
        downloaded_now = 0
        failed_now = 0
        skipped_unchanged = 0
        cache_hits = 0
        neg_hits = 0
        total_items = len(all_items)
        current_idx = 0
        tmp_dir = _shared_tmp_dir(storage_root)

        def _flush_logs() -> None:
            for h in logging.getLogger().handlers + logger.handlers:
                try:
                    h.flush()
                except Exception:
                    pass
            try:
                sys.stderr.flush()
            except Exception:
                pass

        def _apply_canonical_hit(
            att_uid_val: str,
            entry: Dict[str, Any],
            url_key: str,
            raw_url_key: str,
        ) -> bool:
            canon_rel = (entry.get("canonical_relpath") or "").strip()
            resolved = _resolve_under_root(storage_root, canon_rel) if canon_rel else None
            if resolved is None or not resolved.is_file():
                return False
            f_size = int(entry.get("size_bytes") or 0)
            if f_size <= 0:
                f_size = resolved.stat().st_size
                entry["size_bytes"] = f_size
            sha_val = (entry.get("sha256") or "").strip().lower()
            if not sha_val:
                sha_val = _sha256_file(resolved)
                entry["sha256"] = sha_val
            cuid = (entry.get("canonical_uid") or "").strip()
            h_meta = head_cache.get(url_key) or {}
            meta_etag = (entry.get("etag") or h_meta.get("etag") or "").strip()
            meta_lm = (entry.get("last_modified") or h_meta.get("last_modified") or "").strip()
            self._update_attachment_status(
                db_path,
                att_uid=att_uid_val,
                download_status="ok",
                local_relpath=canon_rel,
                file_ext=resolved.suffix.lower(),
                file_size=f_size,
                sha256=sha_val,
                http_status=200,
                error_message="",
                downloaded_at=_utc_now_iso(),
                remote_etag=meta_etag if meta_etag else None,
                remote_last_modified=meta_lm if meta_lm else None,
                canonical_uid=cuid if cuid else None,
            )
            state.url_cache[url_key] = canon_rel
            if raw_url_key:
                state.url_cache[raw_url_key] = canon_rel
            return True

        try:
            for idx, item in enumerate(all_items):
                current_idx = idx
                if idx > 0 and idx % 250 == 0:
                    state.pending_items = []
                    save_crawl_state(state, state_path)

                if idx > 0 and idx % 100 == 0:
                    logger.info(
                        "Part1 attachment progress: %d/%d (downloaded=%d, failed=%d, skipped_unchanged=%d, cache_hits=%d, neg_hits=%d)",
                        idx,
                        total_items,
                        downloaded_now,
                        failed_now,
                        skipped_unchanged,
                        cache_hits,
                        neg_hits,
                    )
                    _flush_logs()

                att_uid = item["att_uid"]
                raw_url = (item.get("source_url") or "").strip()
                url = encode_attachment_url(raw_url)
                orig_name = item.get("original_filename") or f"attachment_{att_uid[:8]}"
                is_existing_ok = bool(
                    item.get("download_status") == "ok" and item.get("exists_on_disk")
                )
                item_cuid = (item.get("canonical_uid") or "").strip()
                is_uid_selected = bool(
                    effective_mode == "selective"
                    and selected_uids
                    and (att_uid in selected_uids or (item_cuid and item_cuid in selected_uids))
                )
                is_ever_dl = bool(
                    int(item.get("ever_downloaded") or 0) == 1
                    or item.get("download_status") == "ok"
                    or (url and url in ever_dl_urls)
                    or (raw_url and raw_url in ever_dl_urls)
                )

                if not url:
                    failed_now += 1
                    self._update_attachment_status(
                        db_path,
                        att_uid=att_uid,
                        download_status="failed",
                        error_message="Empty attachment source_url",
                    )
                    continue

                if (item.get("doc_status") or "").strip() == "Không còn sử dụng" and not is_uid_selected:
                    skipped_unchanged += 1
                    continue

                host_lower = (urlsplit(url).hostname or "").lower()
                is_intramart_host = host_lower == "vdm-intramart"
                dl_sess = (
                    self.session
                    if is_intramart_host and self.session is not None
                    else file_sess
                )

                if effective_mode == "selective" and is_uid_selected:
                    run_hit = run_url_to_canon.get(url) or (
                        run_url_to_canon.get(raw_url) if raw_url else None
                    )
                    if run_hit is not None and _apply_canonical_hit(att_uid, run_hit, url, raw_url):
                        downloaded_now += 1
                        cache_hits += 1
                        continue
                    url_to_canon.pop(url, None)
                    state.url_cache.pop(url, None)
                    if raw_url:
                        url_to_canon.pop(raw_url, None)
                        state.url_cache.pop(raw_url, None)
                elif effective_mode in ("new_only", "selective") and effective_inc:
                    if is_ever_dl:
                        if is_existing_ok:
                            skipped_unchanged += 1
                            continue
                        existing_hit = url_to_canon.get(url) or (
                            url_to_canon.get(raw_url) if raw_url else None
                        )
                        if existing_hit is not None and _apply_canonical_hit(
                            att_uid, existing_hit, url, raw_url
                        ):
                            downloaded_now += 1
                            cache_hits += 1
                            continue
                        # Moved off disk with ever_downloaded=1 -> skip without failing or re-downloading
                        skipped_unchanged += 1
                        continue
                elif effective_inc and effective_mode == "check_changed" and is_existing_ok:
                    # Legacy HEAD freshness check when update_file_mode='check_changed'
                    run_hit = run_url_to_canon.get(url) or (
                        run_url_to_canon.get(raw_url) if raw_url else None
                    )
                    if run_hit is not None and _apply_canonical_hit(att_uid, run_hit, url, raw_url):
                        downloaded_now += 1
                        cache_hits += 1
                        continue

                    head_info = self._check_url_head(url, dl_sess, is_intramart_host, head_cache)
                    if head_info.get("session_expired"):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired/unauthorized (HEAD {head_info.get('status_code')}) on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
                        counts = self._get_db_counts(db_path, storage_root)
                        self._record_crawl_run(
                            db_path,
                            {
                                "run_id": state.run_id,
                                "started_at": state.started_at,
                                "finished_at": _utc_now_iso(),
                                "expected_count": state.expected_count,
                                "estimated_bytes": state.estimated_bytes,
                                **counts,
                                "status": "paused_session_expired",
                                "notes": state.last_error,
                            },
                        )
                        return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    stored_size = item.get("file_size")
                    stored_etag = (item.get("remote_etag") or "").strip()
                    stored_lm = (item.get("remote_last_modified") or "").strip()
                    remote_cl = head_info.get("content_length")
                    remote_etag = (head_info.get("etag") or "").strip()
                    remote_lm = (head_info.get("last_modified") or "").strip()

                    size_changed = (
                        head_info.get("status_code") == 200
                        and remote_cl is not None
                        and stored_size is not None
                        and int(remote_cl) != int(stored_size)
                    )
                    etag_changed = bool(
                        head_info.get("status_code") == 200
                        and stored_etag
                        and remote_etag
                        and remote_etag != stored_etag
                    )
                    lm_changed = bool(
                        head_info.get("status_code") == 200
                        and stored_lm
                        and remote_lm
                        and remote_lm != stored_lm
                    )

                    if not (size_changed or etag_changed or lm_changed):
                        if head_info.get("status_code") == 200 and (
                            (not stored_etag and remote_etag) or (not stored_lm and remote_lm)
                        ):
                            self._update_attachment_status(
                                db_path,
                                att_uid=att_uid,
                                download_status="ok",
                                http_status=200,
                                error_message="",
                                remote_etag=remote_etag or None,
                                remote_last_modified=remote_lm or None,
                            )
                        skipped_unchanged += 1
                        continue

                    # Remote changed: invalidate stale url_to_canon entry so GET fetches fresh bytes
                    url_to_canon.pop(url, None)
                    state.url_cache.pop(url, None)
                    if raw_url:
                        url_to_canon.pop(raw_url, None)
                        state.url_cache.pop(raw_url, None)
                    old_sha = (item.get("sha256") or "").strip().lower()
                    if old_sha and stored_size is not None:
                        sha_size_to_canon.pop((old_sha, int(stored_size)), None)

                # Tier 1: Normalized URL hit (0ms, 0 sleep, 0 hardlink/copy)
                tier1_map = (
                    run_url_to_canon
                    if (not effective_inc or is_uid_selected)
                    else url_to_canon
                )
                tier1_hit = tier1_map.get(url) or (tier1_map.get(raw_url) if raw_url else None)
                if tier1_hit is not None and _apply_canonical_hit(att_uid, tier1_hit, url, raw_url):
                    downloaded_now += 1
                    cache_hits += 1
                    continue

                # 1b. In-run negative/404 cache check (0ms, 0 HTTP requests)
                if url in failed_url_cache or (raw_url and raw_url in failed_url_cache):
                    cached_sc, cached_err = (
                        failed_url_cache[url] if url in failed_url_cache else failed_url_cache[raw_url]
                    )
                    failed_now += 1
                    neg_hits += 1
                    self._update_attachment_status(
                        db_path,
                        att_uid=att_uid,
                        download_status="failed",
                        http_status=cached_sc,
                        error_message=cached_err,
                    )
                    continue

                # 2. Sequential HTTP GET -> shared_files/_tmp/ -> Tier 2 (sha256, size_bytes) dedup
                tmp_part_path = tmp_dir / f"{att_uid[:16]}_{os.getpid()}.part"
                try:
                    self._throttle()
                    resp = dl_sess.get(url, stream=True, timeout=60, allow_redirects=False)
                except requests.RequestException as exc:
                    failed_now += 1
                    self._update_attachment_status(
                        db_path,
                        att_uid=att_uid,
                        download_status="failed",
                        error_message=str(exc),
                    )
                    continue

                resp_etag = ""
                resp_lm = ""
                try:
                    status_code = int(getattr(resp, "status_code", 0) or 0)
                    headers = dict(getattr(resp, "headers", {}) or {})
                    lowered_hdrs = {str(k).lower(): str(v).strip() for k, v in headers.items() if v is not None}
                    resp_etag = lowered_hdrs.get("etag", "")
                    resp_lm = lowered_hdrs.get("last-modified", "")

                    if status_code in (401, 403) or (
                        status_code in (301, 302, 303, 307, 308)
                        and is_session_expired_response(status_code, "", headers=headers)
                    ):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired/unauthorized (HTTP {status_code}) on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
                        counts = self._get_db_counts(db_path, storage_root)
                        self._record_crawl_run(
                            db_path,
                            {
                                "run_id": state.run_id,
                                "started_at": state.started_at,
                                "finished_at": _utc_now_iso(),
                                "expected_count": state.expected_count,
                                "estimated_bytes": state.estimated_bytes,
                                **counts,
                                "status": "paused_session_expired",
                                "notes": state.last_error,
                            },
                        )
                        return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    if status_code != 200:
                        if status_code in (404, 410) or status_code >= 500 or not is_intramart_host:
                            failed_url_cache[url] = (status_code, f"HTTP {status_code}")
                            if raw_url:
                                failed_url_cache[raw_url] = (status_code, f"HTTP {status_code}")
                        failed_now += 1
                        self._update_attachment_status(
                            db_path,
                            att_uid=att_uid,
                            download_status="failed",
                            http_status=status_code,
                            error_message=f"HTTP {status_code}",
                        )
                        continue

                    content_type = lowered_hdrs.get("content-type", "").lower()
                    if is_intramart_host and ("html" in content_type or "text/plain" in content_type):
                        body_lower = (getattr(resp, "text", "") or "").lower()
                        if any(marker in body_lower for marker in _INTRAMART_ATTACHMENT_LOGIN_MARKERS) or (
                            not body_lower.strip() and self._probe_session_expired(PART1_BASE_URL)
                        ):
                            state.status = "paused_session_expired"
                            state.last_error = f"Session expired (login HTML) on {url}"
                            state.pending_items = all_items[idx:]
                            save_crawl_state(state, state_path)
                            counts = self._get_db_counts(db_path, storage_root)
                            self._record_crawl_run(
                                db_path,
                                {
                                    "run_id": state.run_id,
                                    "started_at": state.started_at,
                                    "finished_at": _utc_now_iso(),
                                    "expected_count": state.expected_count,
                                    "estimated_bytes": state.estimated_bytes,
                                    **counts,
                                    "status": "paused_session_expired",
                                    "notes": state.last_error,
                                },
                            )
                            return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    if (
                        is_intramart_host
                        and lowered_hdrs.get("content-length", "") == "0"
                        and self._probe_session_expired(PART1_BASE_URL)
                    ):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired (0-byte response + expired landing probe) on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
                        counts = self._get_db_counts(db_path, storage_root)
                        self._record_crawl_run(
                            db_path,
                            {
                                "run_id": state.run_id,
                                "started_at": state.started_at,
                                "finished_at": _utc_now_iso(),
                                "expected_count": state.expected_count,
                                "estimated_bytes": state.estimated_bytes,
                                **counts,
                                "status": "paused_session_expired",
                                "notes": state.last_error,
                            },
                        )
                        return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    try:
                        tmp_part_path.parent.mkdir(parents=True, exist_ok=True)
                        hasher = hashlib.sha256()
                        total_written = 0
                        with tmp_part_path.open("wb") as fh:
                            if hasattr(resp, "iter_content"):
                                for chunk in resp.iter_content(chunk_size=65536):
                                    if not chunk:
                                        continue
                                    fh.write(chunk)
                                    hasher.update(chunk)
                                    total_written += len(chunk)
                            else:
                                raw_bytes = getattr(resp, "content", b"") or b""
                                fh.write(raw_bytes)
                                hasher.update(raw_bytes)
                                total_written = len(raw_bytes)
                            fh.flush()
                            try:
                                os.fsync(fh.fileno())
                            except OSError:
                                pass
                    except Exception as exc:
                        if tmp_part_path.exists():
                            try:
                                tmp_part_path.unlink()
                            except OSError:
                                pass
                        failed_now += 1
                        self._update_attachment_status(
                            db_path,
                            att_uid=att_uid,
                            download_status="failed",
                            http_status=status_code,
                            error_message=f"Write error: {exc}",
                        )
                        continue
                finally:
                    if hasattr(resp, "close"):
                        try:
                            resp.close()
                        except Exception:
                            pass

                if is_intramart_host and total_written == 0 and self._probe_session_expired(PART1_BASE_URL):
                    if tmp_part_path.exists():
                        try:
                            tmp_part_path.unlink()
                        except OSError:
                            pass
                    state.status = "paused_session_expired"
                    state.last_error = f"Session expired (0-byte streamed HTTP 200 + expired landing probe) on {url}"
                    state.pending_items = all_items[idx:]
                    save_crawl_state(state, state_path)
                    counts = self._get_db_counts(db_path, storage_root)
                    self._record_crawl_run(
                        db_path,
                        {
                            "run_id": state.run_id,
                            "started_at": state.started_at,
                            "finished_at": _utc_now_iso(),
                            "expected_count": state.expected_count,
                            "estimated_bytes": state.estimated_bytes,
                            **counts,
                            "status": "paused_session_expired",
                            "notes": state.last_error,
                        },
                    )
                    return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                sha256_val = hasher.hexdigest()
                try:
                    cuid, target_rel = _commit_tmp_to_canonical_vault(
                        db_path,
                        storage_root,
                        tmp_part_path,
                        source_url=url,
                        original_filename=orig_name,
                        subsystem_code=SUBSYSTEM_CODE,
                        category_hint=str(item.get("category") or ""),
                        sha256_hex=sha256_val,
                        size_bytes=total_written,
                        etag=resp_etag,
                        last_modified=resp_lm,
                        sha_size_to_canon=sha_size_to_canon,
                        used_relpaths=used_relpaths,
                        reuse_relpath=(item.get("local_relpath") or "") if (is_existing_ok or not effective_inc or is_uid_selected) else "",
                    )
                except Exception as exc:
                    if tmp_part_path.exists():
                        try:
                            tmp_part_path.unlink()
                        except OSError:
                            pass
                    failed_now += 1
                    self._update_attachment_status(
                        db_path,
                        att_uid=att_uid,
                        download_status="failed",
                        http_status=status_code,
                        error_message=f"Vault commit error: {exc}",
                    )
                    continue

                canon_entry = {
                    "canonical_uid": cuid,
                    "canonical_relpath": target_rel,
                    "size_bytes": total_written,
                    "sha256": sha256_val,
                    "etag": resp_etag,
                    "last_modified": resp_lm,
                }
                url_to_canon[url] = canon_entry
                run_url_to_canon[url] = canon_entry
                ever_dl_urls.add(url)
                state.url_cache[url] = target_rel
                if raw_url:
                    url_to_canon[raw_url] = canon_entry
                    run_url_to_canon[raw_url] = canon_entry
                    ever_dl_urls.add(raw_url)
                    state.url_cache[raw_url] = target_rel
                if url in head_cache:
                    head_cache[url]["etag"] = resp_etag
                    head_cache[url]["last_modified"] = resp_lm
                    head_cache[url]["content_length"] = total_written

                self._update_attachment_status(
                    db_path,
                    att_uid=att_uid,
                    download_status="ok",
                    local_relpath=target_rel,
                    file_ext=Path(target_rel).suffix.lower(),
                    file_size=total_written,
                    sha256=sha256_val,
                    http_status=status_code,
                    error_message="",
                    downloaded_at=_utc_now_iso(),
                    remote_etag=resp_etag,
                    remote_last_modified=resp_lm,
                    canonical_uid=cuid,
                )
                downloaded_now += 1
        except Exception as exc:
            state.status = "error"
            state.last_error = f"Unexpected error during attachment download: {exc}"
            state.pending_items = all_items[current_idx:]
            save_crawl_state(state, state_path)
            raise

        state.pending_items = []
        save_crawl_state(state, state_path)
        return EXIT_OK, downloaded_now, failed_now, skipped_unchanged, None

    def crawl_bom(
        self,
        state: Optional[CrawlState] = None,
        ws: Optional[Dict[str, Path]] = None,
        run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Sequentially fetch and persist all BOM items (`DOCServlet?action=5245`)."""
        if self.session is None:
            raise ValueError("Intramart session is required for crawl_bom.")

        if ws is None:
            ws = ensure_part1_workspace(self.storage_dir)
        db_path = init_catalog_db(ws["root"])
        state_path = self._state_path(ws)
        own_state = state is None
        if state is None:
            state = load_crawl_state(state_path) or CrawlState(
                run_id=run_id or f"bom_{_utc_now_compact()}",
                subsystem_code=SUBSYSTEM_CODE,
                started_at=_utc_now_iso(),
                status="running_bom",
            )

        try:
            self._throttle()
            resp = self.session.post(
                PART1_BOM_SEARCH_URL,
                data={"edtPartNumber": "", "cboSrSetType": "1"},
                timeout=120,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            err_msg = f"BOM request failed: {exc}"
            state.last_error = err_msg
            save_crawl_state(state, state_path)
            return {"exit_code": EXIT_ERROR, "status": "error", "bom_upserted": 0, "error": err_msg}

        if self._check_response_session_expired(
            resp, expected_markers=("list_table", "let raw", "Passcode", "CompCode")
        ):
            state.status = "paused_session_expired"
            state.last_error = "Session expired during BOM crawl (action=5245)."
            save_crawl_state(state, state_path)
            counts = self._get_db_counts(db_path, ws["root"])
            self._record_crawl_run(
                db_path,
                {
                    "run_id": state.run_id if own_state else f"{state.run_id}_bom",
                    "started_at": state.started_at or _utc_now_iso(),
                    "finished_at": _utc_now_iso(),
                    "expected_count": counts["bom_count"],
                    "estimated_bytes": 0,
                    "fetched_records": counts["bom_count"],
                    "downloaded_files": 0,
                    "failed_files": 0,
                    "status": "paused_session_expired",
                    "notes": state.last_error,
                },
            )
            return {
                "exit_code": EXIT_SESSION_EXPIRED,
                "status": "paused_session_expired",
                "bom_upserted": 0,
                "error": state.last_error,
            }

        status_code = int(getattr(resp, "status_code", 0) or 0)
        if status_code != 200:
            err_msg = f"Unexpected HTTP {status_code} during BOM crawl (action=5245)."
            state.last_error = err_msg
            save_crawl_state(state, state_path)
            return {"exit_code": EXIT_ERROR, "status": "error", "bom_upserted": 0, "error": err_msg}

        html_text = resp.text or ""
        bom_raw_path = ws["raw_pages"] / "bom_all.html"
        atomic_write_text(bom_raw_path, html_text)

        items = parse_bom_page(html_text)
        upserted = upsert_bom_items(ws["root"], items, subsystem_code=SUBSYSTEM_CODE)
        state.bom_completed = True
        if "bom" not in state.completed_scopes:
            state.completed_scopes.append("bom")
        if own_state:
            state.status = "completed"
        save_crawl_state(state, state_path)

        self._record_crawl_run(
            db_path,
            {
                "run_id": state.run_id if own_state else f"{state.run_id}_bom",
                "started_at": state.started_at or _utc_now_iso(),
                "finished_at": _utc_now_iso(),
                "expected_count": len(items),
                "estimated_bytes": 0,
                "fetched_records": upserted,
                "downloaded_files": 0,
                "failed_files": 0,
                "status": "completed",
                "notes": f"bom_items_upserted={upserted}",
            },
        )
        return {
            "exit_code": EXIT_OK,
            "status": "completed",
            "bom_upserted": upserted,
            "raw_page": str(bom_raw_path),
        }

    def crawl_equipment(
        self,
        limit: Optional[int] = None,
        state: Optional[CrawlState] = None,
        ws: Optional[Dict[str, Path]] = None,
        run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Sequentially fetch and persist equipment list pages (`DOCServlet?action=5246`)."""
        if self.session is None:
            raise ValueError("Intramart session is required for crawl_equipment.")

        if ws is None:
            ws = ensure_part1_workspace(self.storage_dir)
        db_path = init_catalog_db(ws["root"])
        state_path = self._state_path(ws)
        own_state = state is None
        if state is None:
            state = load_crawl_state(state_path) or CrawlState(
                run_id=run_id or f"equip_{_utc_now_compact()}",
                subsystem_code=SUBSYSTEM_CODE,
                started_at=_utc_now_iso(),
                status="running_equipment",
            )

        start_page = max(1, (state.equip_current_page + 1) if state.equip_current_page > 0 else 1)
        page_num = start_page
        pages_fetched = 0
        total_upserted = 0
        expected_equip: Optional[int] = None

        while True:
            if limit is not None and pages_fetched >= int(limit):
                break
            if state.equip_total_pages is not None and state.equip_total_pages > 0 and page_num > state.equip_total_pages:
                break

            try:
                self._throttle()
                resp = self.session.post(
                    PART1_EQUIP_SEARCH_URL,
                    data={
                        "edtDeviceCode": "",
                        "edtDeviceName": "",
                        "edtProcessCode": "",
                        "edtProcessName": "",
                        "edtPageNumber": str(page_num),
                    },
                    timeout=60,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                err_msg = f"Equipment page {page_num} request failed: {exc}"
                state.last_error = err_msg
                save_crawl_state(state, state_path)
                return {
                    "exit_code": EXIT_ERROR,
                    "status": "error",
                    "equipment_upserted": total_upserted,
                    "error": err_msg,
                }

            if self._check_response_session_expired(
                resp, expected_markers=("list_table", "btnEdit", "spanTotalPage")
            ):
                state.status = "paused_session_expired"
                state.last_error = f"Session expired on equipment page {page_num} (action=5246)."
                save_crawl_state(state, state_path)
                self._record_crawl_run(
                    db_path,
                    {
                        "run_id": state.run_id if own_state else f"{state.run_id}_equip",
                        "started_at": state.started_at or _utc_now_iso(),
                        "finished_at": _utc_now_iso(),
                        "expected_count": expected_equip,
                        "estimated_bytes": 0,
                        "fetched_records": total_upserted,
                        "downloaded_files": 0,
                        "failed_files": 0,
                        "status": "paused_session_expired",
                        "notes": state.last_error,
                    },
                )
                return {
                    "exit_code": EXIT_SESSION_EXPIRED,
                    "status": "paused_session_expired",
                    "equipment_upserted": total_upserted,
                    "error": state.last_error,
                }

            status_code = int(getattr(resp, "status_code", 0) or 0)
            if status_code != 200:
                err_msg = f"Unexpected HTTP {status_code} on equipment page {page_num}."
                state.last_error = err_msg
                save_crawl_state(state, state_path)
                return {
                    "exit_code": EXIT_ERROR,
                    "status": "error",
                    "equipment_upserted": total_upserted,
                    "error": err_msg,
                }

            html_text = resp.text or ""
            equip_raw_path = ws["raw_pages"] / f"equip_p{page_num:04d}.html"
            atomic_write_text(equip_raw_path, html_text)

            parsed = parse_equipment_page(html_text)
            if parsed["total_pages"] is not None:
                state.equip_total_pages = int(parsed["total_pages"])
            if expected_equip is None and parsed["expected_count"] is not None:
                expected_equip = int(parsed["expected_count"])

            items = parsed["items"]
            if items:
                total_upserted += upsert_equipment_items(
                    ws["root"], items, subsystem_code=SUBSYSTEM_CODE
                )

            state.equip_current_page = page_num
            pages_fetched += 1
            save_crawl_state(state, state_path)

            if not items and (state.equip_total_pages is None or page_num >= state.equip_total_pages):
                break
            if state.equip_total_pages is not None and page_num >= state.equip_total_pages:
                break
            page_num += 1

        equip_complete = (
            state.equip_total_pages is not None and state.equip_current_page >= state.equip_total_pages
        ) or limit is None
        if equip_complete and "equipment" not in state.completed_scopes:
            state.completed_scopes.append("equipment")
        if own_state:
            state.status = "completed" if equip_complete else "partial_equipment"
        save_crawl_state(state, state_path)

        self._record_crawl_run(
            db_path,
            {
                "run_id": state.run_id if own_state else f"{state.run_id}_equip",
                "started_at": state.started_at or _utc_now_iso(),
                "finished_at": _utc_now_iso(),
                "expected_count": expected_equip or total_upserted,
                "estimated_bytes": 0,
                "fetched_records": total_upserted,
                "downloaded_files": 0,
                "failed_files": 0,
                "status": "completed" if equip_complete else "partial_equipment",
                "notes": f"equip_pages={state.equip_current_page}/{state.equip_total_pages}; upserted={total_upserted}",
            },
        )
        return {
            "exit_code": EXIT_OK,
            "status": "completed" if equip_complete else "partial_equipment",
            "equipment_upserted": total_upserted,
            "equip_current_page": state.equip_current_page,
            "equip_total_pages": state.equip_total_pages,
        }

    def _reparse_from_raw_pages(self, ws: Dict[str, Path]) -> Dict[str, Any]:
        """Offline re-parse existing `raw_pages/page_*.html` to rebuild `extra_json` & `cross_links` safely."""
        db_path = init_catalog_db(ws["root"])
        storage_root = ws["root"].resolve()
        raw_pages = sorted(ws["raw_pages"].glob("page_*.html"))

        records_updated = 0
        records_inserted = 0
        cross_links_written = 0
        unmatched_new: List[Dict[str, Any]] = []

        conn = sqlite3.connect(str(db_path), timeout=60.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 60000;")
        try:
            existing_rows = conn.execute(
                """
                SELECT record_uid, item_code, manage_no, doc_no, title, department, status,
                       extra_json, raw_page_relpath
                FROM catalog_records
                WHERE subsystem_code = ?
                """,
                (SUBSYSTEM_CODE,),
            ).fetchall()

            existing_uids: set[str] = set()
            used_uids: set[str] = set()
            by_raw_page_key: Dict[Tuple[str, str, str, str, str, str], List[str]] = {}
            by_meta_key: Dict[Tuple[str, str, str, str, str, str, str, str, str], List[str]] = {}

            for erow in existing_rows:
                ruid = erow["record_uid"]
                existing_uids.add(ruid)
                ex_dict: Dict[str, Any] = {}
                try:
                    ex_parsed = json.loads(erow["extra_json"] or "{}")
                    if isinstance(ex_parsed, dict):
                        ex_dict = ex_parsed
                except ValueError:
                    ex_dict = {}

                rp_rel = (erow["raw_page_relpath"] or "").strip()
                ic = (erow["item_code"] or "").strip()
                mn = (erow["manage_no"] or "").strip()
                dept = (erow["department"] or "").strip()
                st = (erow["status"] or "").strip()
                stt_v = str(ex_dict.get("stt") or "").strip()
                pg_v = str(ex_dict.get("page_number") or "").strip()
                pt_v = str(ex_dict.get("product_type") or "").strip()
                pal_v = str(ex_dict.get("pkg_pallet") or "").strip()
                ctn_v = str(ex_dict.get("pkg_carton") or "").strip()
                set_v = str(ex_dict.get("set_type") or "").strip()

                if rp_rel:
                    by_raw_page_key.setdefault((rp_rel, ic, stt_v, set_v, dept, st), []).append(ruid)
                by_meta_key.setdefault(
                    (ic, mn, stt_v, pg_v, pt_v, pal_v, ctn_v, set_v, dept),
                    [],
                ).append(ruid)

            def _pop_unused(cands: List[str]) -> Optional[str]:
                for cand in cands:
                    if cand not in used_uids:
                        return cand
                return None

            with conn:
                for raw_path in raw_pages:
                    html_text = raw_path.read_text(encoding="utf-8", errors="replace")
                    if not html_text.strip():
                        continue
                    raw_rel = raw_path.resolve().relative_to(storage_root).as_posix()
                    parsed = parse_search_page(html_text)
                    for rec in parsed.get("records") or []:
                        rec["raw_page_relpath"] = raw_rel
                        new_uid = str(rec.get("record_uid") or "")
                        extra_obj = rec.get("extra") if isinstance(rec.get("extra"), dict) else {}

                        target_uid: Optional[str] = None
                        if new_uid in existing_uids and new_uid not in used_uids:
                            target_uid = new_uid
                        else:
                            ic = str(rec.get("item_code") or "").strip()
                            mn = str(rec.get("manage_no") or "").strip()
                            dept = str(rec.get("department") or "").strip()
                            st = str(rec.get("status") or "").strip()
                            stt_v = str(extra_obj.get("stt") or "").strip()
                            pg_v = str(extra_obj.get("page_number") or "").strip()
                            pt_v = str(extra_obj.get("product_type") or "").strip()
                            pal_v = str(extra_obj.get("pkg_pallet") or "").strip()
                            ctn_v = str(extra_obj.get("pkg_carton") or "").strip()
                            set_v = str(extra_obj.get("set_type") or "").strip()

                            target_uid = _pop_unused(
                                by_raw_page_key.get((raw_rel, ic, stt_v, set_v, dept, st), [])
                            )
                            if target_uid is None:
                                target_uid = _pop_unused(
                                    by_meta_key.get(
                                        (ic, mn, stt_v, pg_v, pt_v, pal_v, ctn_v, set_v, dept),
                                        [],
                                    )
                                )

                        if target_uid is None:
                            unmatched_new.append(rec)
                            continue

                        used_uids.add(target_uid)
                        extra_json = _serialize_extra_json(rec)
                        doc_no = str(rec.get("doc_no") or "")
                        spec_summary = str(rec.get("spec_summary") or "")
                        token_input: Dict[str, Any] = {
                            "item_code": str(rec.get("item_code") or ""),
                            "manage_no": str(rec.get("manage_no") or ""),
                            "doc_no": doc_no,
                            "title": str(rec.get("title") or ""),
                            "spec_summary": spec_summary,
                            "cross_links": rec.get("cross_links"),
                            "extra": extra_obj,
                            "extra_json": extra_json,
                        }
                        tokens = extract_cross_link_tokens(token_input)
                        search_text_folded = _build_search_text_folded(rec, extra_json, tokens)

                        conn.execute(
                            """
                            UPDATE catalog_records
                            SET doc_no = ?,
                                spec_summary = ?,
                                extra_json = ?,
                                search_text_folded = ?,
                                raw_page_relpath = COALESCE(NULLIF(?, ''), raw_page_relpath),
                                updated_at = ?
                            WHERE record_uid = ?
                            """,
                            (
                                doc_no,
                                spec_summary,
                                extra_json,
                                search_text_folded,
                                raw_rel,
                                _utc_now_iso(),
                                target_uid,
                            ),
                        )
                        records_updated += 1

                        conn.execute(
                            "DELETE FROM cross_links WHERE subsystem_code = ? AND record_uid = ?",
                            (SUBSYSTEM_CODE, target_uid),
                        )
                        for ltype, lnorm, lraw, lhint in tokens:
                            cur = conn.execute(
                                """
                                INSERT OR IGNORE INTO cross_links (
                                    subsystem_code, record_uid, link_type, link_key_norm,
                                    link_key_raw, target_hint
                                ) VALUES (?, ?, ?, ?, ?, ?)
                                """,
                                (SUBSYSTEM_CODE, target_uid, ltype, lnorm, lraw, lhint),
                            )
                            cross_links_written += max(0, cur.rowcount)
        finally:
            conn.close()

        if unmatched_new:
            ins_stats = upsert_part1_records(ws["root"], unmatched_new)
            records_inserted += ins_stats.records_upserted
            cross_links_written += ins_stats.cross_links_written

        counts = self._get_db_counts(db_path, ws["root"])
        export_res = export_part1_outputs(ws["root"])
        return {
            "mode": "reparse",
            "status": "ok",
            "exit_code": EXIT_OK,
            "storage_dir": str(ws["root"]),
            "db_path": str(db_path),
            "pages_reparsed": len(raw_pages),
            "records_updated": records_updated,
            "records_inserted": records_inserted,
            "cross_links_written": cross_links_written,
            **counts,
            "exports": {
                "csv_path": str(export_res.csv_path),
                "xlsx_path": str(export_res.xlsx_path),
                "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                "bom_csv_path": str(export_res.bom_csv_path) if export_res.bom_csv_path else "",
                "bom_xlsx_path": str(export_res.bom_xlsx_path) if export_res.bom_xlsx_path else "",
                "equipment_csv_path": str(export_res.equipment_csv_path) if export_res.equipment_csv_path else "",
                "equipment_xlsx_path": str(export_res.equipment_xlsx_path) if export_res.equipment_xlsx_path else "",
            },
        }

    def run(
        self,
        mode: str = "crawl",
        limit: Optional[int] = None,
        max_pages: Optional[int] = None,
        head_sample: int = 50,
        run_id: Optional[str] = None,
        skip_bom: bool = False,
        skip_equip: bool = False,
        incremental: Optional[bool] = None,
        update_file_mode: Optional[str] = None,
        redownload_uids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Execute a Part 1 pipeline mode: check, reconcile, reparse, scan-pages, crawl, update, resume, crawl-bom, crawl-equip."""
        mode_norm = (mode or "crawl").strip().lower()
        valid_modes = (
            "check",
            "reconcile",
            "reparse",
            "scan-pages",
            "crawl",
            "update",
            "resume",
            "crawl-bom",
            "crawl-equip",
        )
        if mode_norm not in valid_modes:
            raise ValueError(f"Unsupported mode {mode!r}; expected one of {valid_modes}")

        raw_inc = self.incremental if incremental is None else bool(incremental)
        raw_ufm = update_file_mode if update_file_mode is not None else self.update_file_mode
        effective_update_mode, effective_incremental = _normalize_update_file_mode(
            raw_ufm,
            incremental=raw_inc,
        )
        effective_redownload_uids = sorted(
            _load_redownload_uid_set(
                redownload_uids if redownload_uids is not None else self.redownload_uids
            )
        )

        if mode_norm == "check":
            ws = ensure_part1_workspace(self.storage_dir)
            existing_state = load_crawl_state(self._state_path(ws))
            est_count = (
                existing_state.expected_count
                if existing_state and existing_state.expected_count is not None
                else SURVEY_BASELINE_RECORD_COUNT
            )
            est_bytes = (
                existing_state.estimated_bytes
                if existing_state and existing_state.estimated_bytes > 0
                else None
            )
            pre = self.preflight(expected_count=est_count, estimated_bytes=est_bytes)
            return {
                "mode": "check",
                "status": "ok" if pre["sufficient"] else "insufficient_disk",
                "exit_code": EXIT_OK if pre["sufficient"] else EXIT_DISK_INSUFFICIENT,
                **pre,
            }

        if mode_norm == "reconcile":
            ws = ensure_part1_workspace(self.storage_dir)
            db_path = init_catalog_db(ws["root"])
            counts = self._get_db_counts(db_path, ws["root"])
            export_res = export_part1_outputs(ws["root"])
            return {
                "mode": "reconcile",
                "status": "ok"
                if (counts["failed_files"] == 0 and counts["missing_on_disk"] == 0)
                else "attention_needed",
                "exit_code": EXIT_OK,
                "storage_dir": str(ws["root"]),
                "db_path": str(db_path),
                **counts,
                "exports": {
                    "csv_path": str(export_res.csv_path),
                    "xlsx_path": str(export_res.xlsx_path),
                    "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                    "bom_csv_path": str(export_res.bom_csv_path) if export_res.bom_csv_path else "",
                    "bom_xlsx_path": str(export_res.bom_xlsx_path) if export_res.bom_xlsx_path else "",
                    "equipment_csv_path": str(export_res.equipment_csv_path) if export_res.equipment_csv_path else "",
                    "equipment_xlsx_path": str(export_res.equipment_xlsx_path) if export_res.equipment_xlsx_path else "",
                    "record_count": export_res.record_count,
                    "attachment_count": export_res.attachment_count,
                    "cross_link_count": export_res.cross_link_count,
                    "bom_count": export_res.bom_count,
                    "equipment_count": export_res.equipment_count,
                },
            }

        if mode_norm == "reparse":
            ws = ensure_part1_workspace(self.storage_dir)
            return self._reparse_from_raw_pages(ws)

        # Online modes require a session
        if self.session is None:
            raise ValueError(
                f"Mode '{mode_norm}' requires an authenticated Intramart session "
                "(pass session=... or supply --jsessionid / --cookie / env vars)."
            )

        pre = self.preflight()
        if not pre["sufficient"]:
            return {
                "mode": mode_norm,
                "status": "insufficient_disk",
                "exit_code": EXIT_DISK_INSUFFICIENT,
                **pre,
            }

        ws = ensure_part1_workspace(self.storage_dir)
        db_path = ws["db_path"]
        state_path = self._state_path(ws)

        if mode_norm == "crawl-bom":
            bom_res = self.crawl_bom(ws=ws, run_id=run_id)
            export_res = export_part1_outputs(ws["root"])
            counts = self._get_db_counts(db_path, ws["root"])
            return {
                "mode": "crawl-bom",
                "status": bom_res["status"],
                "exit_code": bom_res["exit_code"],
                "bom_upserted": bom_res.get("bom_upserted", 0),
                "last_error": bom_res.get("error", ""),
                **counts,
                "exports": {
                    "csv_path": str(export_res.csv_path),
                    "xlsx_path": str(export_res.xlsx_path),
                    "bom_csv_path": str(export_res.bom_csv_path) if export_res.bom_csv_path else "",
                    "bom_xlsx_path": str(export_res.bom_xlsx_path) if export_res.bom_xlsx_path else "",
                    "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                },
            }

        if mode_norm == "crawl-equip":
            equip_limit = max_pages if max_pages is not None else limit
            equip_res = self.crawl_equipment(limit=equip_limit, ws=ws, run_id=run_id)
            export_res = export_part1_outputs(ws["root"])
            counts = self._get_db_counts(db_path, ws["root"])
            return {
                "mode": "crawl-equip",
                "status": equip_res["status"],
                "exit_code": equip_res["exit_code"],
                "equipment_upserted": equip_res.get("equipment_upserted", 0),
                "equip_current_page": equip_res.get("equip_current_page", 0),
                "equip_total_pages": equip_res.get("equip_total_pages"),
                "last_error": equip_res.get("error", ""),
                **counts,
                "exports": {
                    "csv_path": str(export_res.csv_path),
                    "xlsx_path": str(export_res.xlsx_path),
                    "equipment_csv_path": str(export_res.equipment_csv_path) if export_res.equipment_csv_path else "",
                    "equipment_xlsx_path": str(export_res.equipment_xlsx_path) if export_res.equipment_xlsx_path else "",
                    "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                },
            }

        if mode_norm == "scan-pages":
            state = CrawlState(
                run_id=run_id or f"scan_{_utc_now_compact()}",
                subsystem_code=SUBSYSTEM_CODE,
                started_at=_utc_now_iso(),
                status="scanning",
            )
            save_crawl_state(state, state_path)
            effective_max_pages = max_pages if max_pages is not None else limit
            rc, err = self._scan_pages_phase(
                ws=ws,
                state=state,
                start_page=1,
                max_pages=effective_max_pages,
                head_sample=head_sample,
                preserve_ok_status=effective_incremental,
            )
            export_res = export_part1_outputs(ws["root"])
            counts = self._get_db_counts(db_path, ws["root"])
            return {
                "mode": "scan-pages",
                "run_id": state.run_id,
                "status": state.status,
                "exit_code": rc,
                "expected_count": state.expected_count,
                "estimated_bytes": state.estimated_bytes,
                "current_page": state.current_page,
                "total_pages": state.total_pages,
                "last_error": err or "",
                **counts,
                "exports": {
                    "csv_path": str(export_res.csv_path),
                    "xlsx_path": str(export_res.xlsx_path),
                    "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                },
            }

        # mode_norm in ("crawl", "update", "resume")
        existing_state = load_crawl_state(state_path)
        if mode_norm == "resume" and existing_state is not None:
            state = existing_state
            if run_id:
                state.run_id = run_id
            state.status = "running"
            state.last_error = ""
            state.pending_items = []
        else:
            state = CrawlState(
                run_id=run_id or f"{mode_norm}_{_utc_now_compact()}",
                subsystem_code=SUBSYSTEM_CODE,
                started_at=_utc_now_iso(),
                status="running",
                url_cache=(
                    existing_state.url_cache
                    if (existing_state and effective_incremental)
                    else {}
                ),
            )

        save_crawl_state(state, state_path)

        # Determine if search pages still need scanning
        need_scan = True
        start_page = 1
        if mode_norm == "resume" and existing_state is not None:
            if (
                existing_state.status in ("scanned", "completed", "completed_with_errors")
                or "scan_pages" in existing_state.completed_scopes
            ):
                need_scan = False
            elif existing_state.total_pages is not None and existing_state.current_page >= existing_state.total_pages:
                need_scan = False
            elif existing_state.current_page > 0:
                start_page = existing_state.current_page + 1

        if need_scan:
            rc, err = self._scan_pages_phase(
                ws=ws,
                state=state,
                start_page=start_page,
                max_pages=max_pages,
                max_records=limit,
                head_sample=head_sample,
                preserve_ok_status=effective_incremental,
            )
            if rc != EXIT_OK:
                export_res = export_part1_outputs(ws["root"])
                counts = self._get_db_counts(db_path, ws["root"])
                return {
                    "mode": mode_norm,
                    "run_id": state.run_id,
                    "status": state.status,
                    "exit_code": rc,
                    "expected_count": state.expected_count,
                    "estimated_bytes": state.estimated_bytes,
                    "last_error": err or "",
                    **counts,
                    "exports": {
                        "csv_path": str(export_res.csv_path),
                        "xlsx_path": str(export_res.xlsx_path),
                        "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                    },
                }

        # Re-check disk space with actual estimated_bytes before downloading files
        pre_dl = self.preflight(estimated_bytes=state.estimated_bytes)
        if not pre_dl["sufficient"]:
            state.status = "insufficient_disk"
            state.last_error = (
                f"Insufficient disk space: free {pre_dl['storage_disk'].free_bytes} < "
                f"required {state.estimated_bytes}"
            )
            save_crawl_state(state, state_path)
            counts = self._get_db_counts(db_path, ws["root"])
            self._record_crawl_run(
                db_path,
                {
                    "run_id": state.run_id,
                    "started_at": state.started_at,
                    "finished_at": _utc_now_iso(),
                    "expected_count": state.expected_count,
                    "estimated_bytes": state.estimated_bytes,
                    **counts,
                    "status": "insufficient_disk",
                    "notes": state.last_error,
                },
            )
            return {
                "mode": mode_norm,
                "run_id": state.run_id,
                "status": "insufficient_disk",
                "exit_code": EXIT_DISK_INSUFFICIENT,
                **pre_dl,
            }

        dl_rc, dl_ok, dl_failed, skipped_unchanged, dl_err = self._download_pending_attachments(
            ws=ws,
            state=state,
            limit=limit,
            incremental=effective_incremental,
            include_existing_ok=(
                mode_norm == "update"
                or not effective_incremental
                or effective_update_mode in ("selective", "force_all")
            ),
            update_file_mode=effective_update_mode,
            redownload_uids=effective_redownload_uids,
        )
        if dl_rc != EXIT_OK:
            export_res = export_part1_outputs(ws["root"])
            counts = self._get_db_counts(db_path, ws["root"])
            return {
                "mode": mode_norm,
                "run_id": state.run_id,
                "status": state.status,
                "exit_code": dl_rc,
                "expected_count": state.expected_count,
                "estimated_bytes": state.estimated_bytes,
                "current_page": state.current_page,
                "total_pages": state.total_pages,
                "run_downloaded": dl_ok,
                "run_failed": dl_failed,
                "skipped_unchanged": skipped_unchanged,
                "incremental": effective_incremental,
                "update_file_mode": effective_update_mode,
                "last_error": dl_err or "",
                **counts,
                "exports": {
                    "csv_path": str(export_res.csv_path),
                    "xlsx_path": str(export_res.xlsx_path),
                    "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                },
            }

        # Sequential BOM & Equipment crawl phases
        bom_upserted = 0
        if not skip_bom and (mode_norm in ("crawl", "update") or not state.bom_completed):
            bom_res = self.crawl_bom(state=state, ws=ws)
            bom_upserted = bom_res.get("bom_upserted", 0)
            if bom_res["exit_code"] == EXIT_SESSION_EXPIRED:
                export_res = export_part1_outputs(ws["root"])
                counts = self._get_db_counts(db_path, ws["root"])
                return {
                    "mode": mode_norm,
                    "run_id": state.run_id,
                    "status": state.status,
                    "exit_code": EXIT_SESSION_EXPIRED,
                    "last_error": bom_res.get("error", ""),
                    **counts,
                    "exports": {
                        "csv_path": str(export_res.csv_path),
                        "xlsx_path": str(export_res.xlsx_path),
                        "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                    },
                }

        equip_upserted = 0
        if not skip_equip and (
            mode_norm in ("crawl", "update")
            or state.equip_total_pages is None
            or state.equip_current_page < state.equip_total_pages
        ):
            if mode_norm in ("crawl", "update"):
                state.equip_current_page = 0
                state.equip_total_pages = None
            equip_limit = max_pages if max_pages is not None else limit
            equip_res = self.crawl_equipment(limit=equip_limit, state=state, ws=ws)
            equip_upserted = equip_res.get("equipment_upserted", 0)
            if equip_res["exit_code"] == EXIT_SESSION_EXPIRED:
                export_res = export_part1_outputs(ws["root"])
                counts = self._get_db_counts(db_path, ws["root"])
                return {
                    "mode": mode_norm,
                    "run_id": state.run_id,
                    "status": state.status,
                    "exit_code": EXIT_SESSION_EXPIRED,
                    "last_error": equip_res.get("error", ""),
                    **counts,
                    "exports": {
                        "csv_path": str(export_res.csv_path),
                        "xlsx_path": str(export_res.xlsx_path),
                        "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
                    },
                }

        counts = self._get_db_counts(db_path, ws["root"])
        if "download_attachments" not in state.completed_scopes:
            state.completed_scopes.append("download_attachments")
        if counts["failed_files"] > 0 or counts["pending_files"] > 0 or counts["missing_on_disk"] > 0:
            state.status = "completed_with_errors"
        else:
            state.status = "completed"
        save_crawl_state(state, state_path)
        self._record_crawl_run(
            db_path,
            {
                "run_id": state.run_id,
                "started_at": state.started_at,
                "finished_at": _utc_now_iso(),
                "expected_count": state.expected_count,
                "estimated_bytes": state.estimated_bytes,
                "fetched_records": counts["fetched_records"],
                "downloaded_files": counts["downloaded_files"],
                "failed_files": counts["failed_files"],
                "status": state.status,
                "notes": (
                    f"incremental={effective_incremental}; update_file_mode={effective_update_mode}; "
                    f"run_downloaded={dl_ok}; skipped_unchanged={skipped_unchanged}; run_failed={dl_failed}; "
                    f"bom={bom_upserted}; equip={equip_upserted}"
                ),
            },
        )

        export_res = export_part1_outputs(ws["root"])
        return {
            "mode": mode_norm,
            "run_id": state.run_id,
            "status": state.status,
            "exit_code": EXIT_OK,
            "expected_count": state.expected_count,
            "estimated_bytes": state.estimated_bytes,
            "current_page": state.current_page,
            "total_pages": state.total_pages,
            "run_downloaded": dl_ok,
            "run_failed": dl_failed,
            "skipped_unchanged": skipped_unchanged,
            "incremental": effective_incremental,
            "update_file_mode": effective_update_mode,
            "bom_upserted": bom_upserted,
            "equipment_upserted": equip_upserted,
            "last_error": dl_err or "",
            **counts,
            "exports": {
                "csv_path": str(export_res.csv_path),
                "xlsx_path": str(export_res.xlsx_path),
                "bom_csv_path": str(export_res.bom_csv_path) if export_res.bom_csv_path else "",
                "bom_xlsx_path": str(export_res.bom_xlsx_path) if export_res.bom_xlsx_path else "",
                "equipment_csv_path": str(export_res.equipment_csv_path) if export_res.equipment_csv_path else "",
                "equipment_xlsx_path": str(export_res.equipment_xlsx_path) if export_res.equipment_xlsx_path else "",
                "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
            },
        }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _serialize_cli_result(obj: Any) -> Any:
    if isinstance(obj, DiskSpaceInfo):
        return asdict(obj)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _serialize_cli_result(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialize_cli_result(v) for v in obj]
    return obj


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_stdio()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    cfg = load_config()

    parser = argparse.ArgumentParser(
        description="Intramart Part 1 (Bộ 2.3.4 điểm) sequential resumable crawler"
    )
    parser.add_argument(
        "--mode",
        choices=(
            "check",
            "scan-pages",
            "crawl",
            "update",
            "resume",
            "reconcile",
            "reparse",
            "crawl-bom",
            "crawl-equip",
        ),
        default="check",
        help="Execution mode (check, reconcile, and reparse are 100%% offline)",
    )
    parser.add_argument(
        "--storage-dir",
        default=cfg.storage_dir,
        help=f"Target storage directory (default from config: {cfg.storage_dir})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=cfg.crawl_delay_sec if cfg.crawl_delay_sec >= MIN_DELAY_SECONDS else DEFAULT_DELAY_SECONDS,
        help=f"Delay in seconds between sequential HTTP requests (minimum {MIN_DELAY_SECONDS}s)",
    )
    parser.add_argument(
        "--jsessionid",
        default="",
        help="Intramart JSESSIONID (or set INTRAMART_JSESSIONID env var)",
    )
    parser.add_argument(
        "--user-id",
        default="",
        help="Intramart user ID (or set INTRAMART_USER_ID env var)",
    )
    parser.add_argument(
        "--cookie",
        default="",
        help="Full Cookie header string (or set INTRAMART_COOKIE env var)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on pages (scan-pages/crawl-equip) or records/attachments (crawl/update/resume)",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Optional cap on search result pages to scan",
    )
    parser.add_argument(
        "--head-sample",
        type=int,
        default=50,
        help="Number of unique URLs to sample via HEAD in scan-pages (0 = all unique URLs)",
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=2.0,
        help="Minimum free GB safety threshold on target drive (default: 2.0)",
    )
    parser.add_argument(
        "--skip-bom",
        action="store_true",
        help="Skip BOM crawl phase during crawl/update/resume",
    )
    parser.add_argument(
        "--skip-equip",
        action="store_true",
        help="Skip Equipment crawl phase during crawl/update/resume",
    )
    parser.add_argument(
        "--force-redownload-all",
        action="store_true",
        help="Disable incremental mode and re-download all attachments from scratch",
    )
    parser.add_argument(
        "--update-file-mode",
        choices=("new_only", "selective", "force_all"),
        default="new_only",
        help="Update file strategy: new_only (default), selective (--redownload-uids), or force_all",
    )
    parser.add_argument(
        "--redownload-uids",
        default="",
        help="Comma-separated canonical_uid or att_uid values to re-download in selective mode",
    )
    parser.add_argument(
        "--redownload-uids-file",
        default="",
        help="Path to JSON list or newline-separated file of canonical_uid / att_uid values",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)

    session: Optional[requests.Session] = None
    if args.mode in ("scan-pages", "crawl", "update", "resume", "crawl-bom", "crawl-equip"):
        try:
            session = build_intramart_session(
                jsessionid=args.jsessionid,
                user_id=args.user_id,
                raw_cookie=args.cookie or None,
                referer=PART1_BASE_URL,
                enable_http10=True,
            )
        except ValueError as exc:
            print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
            return EXIT_ERROR

    effective_update_mode, incremental_flag = _normalize_update_file_mode(
        args.update_file_mode,
        incremental=None,
        force_redownload_all=bool(args.force_redownload_all),
    )
    selected_uids = sorted(
        _load_redownload_uid_set(
            redownload_uids=args.redownload_uids,
            redownload_uids_file=args.redownload_uids_file or None,
        )
    )
    crawler = Part1Crawler(
        storage_dir=Path(args.storage_dir),
        delay=args.delay,
        session=session,
        min_free_gb=args.min_free_gb,
        incremental=incremental_flag,
        update_file_mode=effective_update_mode,
        redownload_uids=selected_uids,
    )
    result = crawler.run(
        mode=args.mode,
        limit=args.limit,
        max_pages=args.max_pages,
        head_sample=args.head_sample,
        skip_bom=bool(args.skip_bom),
        skip_equip=bool(args.skip_equip),
        incremental=incremental_flag,
        update_file_mode=effective_update_mode,
        redownload_uids=selected_uids,
    )
    print(json.dumps(_serialize_cli_result(result), ensure_ascii=False, indent=2))
    return int(result.get("exit_code", EXIT_OK))


if __name__ == "__main__":
    raise SystemExit(main())
