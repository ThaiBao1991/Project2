"""Offline workspace, SQLite catalog, idempotent importer, and CSV/XLSX exporter for Intramart Part 1 (Bộ 2.3.4 điểm).

Zero network calls. Imports only intramart_common (M1), Python stdlib, and openpyxl.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from intramart_common import (
    SHARED_FILES_DIRNAME,
    build_canonical_vault_relpath,
    canonical_vault_group_from_url_and_subsystem,
    configure_utf8_stdio,
    ensure_safe_target_path,
    extract_cross_link_tokens,
    fold_vietnamese_text,
    get_catalog_db_path,
    get_subsystem,
    get_subsystem_dir,
    is_excluded_subsystem,
    list_subsystems,
    load_config,
    normalize_link_key,
    safe_record_folder_name,
)

# ---------------------------------------------------------------------------
# Constants & Dataclasses
# ---------------------------------------------------------------------------

MAX_EXCEL_CELL_CHARS = 32000
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
logger = logging.getLogger(__name__)

RECONCILIATION_COLUMNS: Tuple[str, ...] = (
    "row_kind",
    "run_id",
    "subsystem_code",
    "status",
    "expected_count",
    "estimated_bytes",
    "fetched_records",
    "downloaded_files",
    "failed_files",
    "missing_on_disk",
    "record_uid",
    "att_uid",
    "original_filename",
    "local_relpath",
    "http_status",
    "error_message",
)

RECORDS_EXPORT_COLUMNS: Tuple[str, ...] = (
    "record_uid",
    "subsystem_code",
    "item_code",
    "manage_no",
    "doc_no",
    "title",
    "spec_summary",
    "department",
    "status",
    "issue_date",
    "source_url",
    "raw_page_relpath",
    "attachment_count",
    "attachment_ok_count",
    "attachment_failed_count",
    "primary_local_relpath",
    "primary_abs_path",
    "all_local_relpaths",
    "all_abs_paths",
    "cross_link_keys",
    "updated_at",
)

ATTACHMENTS_EXPORT_COLUMNS: Tuple[str, ...] = (
    "att_uid",
    "record_uid",
    "item_code",
    "manage_no",
    "doc_no",
    "title",
    "original_filename",
    "local_relpath",
    "abs_path",
    "file_ext",
    "file_size",
    "sha256",
    "source_url",
    "download_status",
    "http_status",
    "error_message",
    "downloaded_at",
    "canonical_uid",
    "shared_ref_count",
)

CROSS_LINKS_EXPORT_COLUMNS: Tuple[str, ...] = (
    "link_id",
    "subsystem_code",
    "record_uid",
    "item_code",
    "manage_no",
    "doc_no",
    "link_type",
    "link_key_norm",
    "link_key_raw",
    "target_hint",
)

BOM_EXPORT_COLUMNS: Tuple[str, ...] = (
    "bom_uid",
    "subsystem_code",
    "model",
    "model_norm",
    "mtr_code",
    "mtr_code_norm",
    "part_no",
    "part_no_norm",
    "mtr_desc",
    "comp_code",
    "comp_code_norm",
    "comp_name",
    "customer_code",
    "customer_name",
    "pm_level",
    "updated_at",
)

EQUIPMENT_EXPORT_COLUMNS: Tuple[str, ...] = (
    "equip_uid",
    "subsystem_code",
    "equip_id",
    "process_code",
    "process_code_norm",
    "process_name",
    "device_name",
    "device_code",
    "device_code_norm",
    "note",
    "quantity",
    "updated_at",
)

DOWNLOADED_FILES_LEDGER_COLUMNS: Tuple[str, ...] = (
    "canonical_uid",
    "file_name",
    "category_folder",
    "relative_path",
    "size_bytes",
    "sha256",
    "first_downloaded_at",
    "last_seen_at",
    "on_disk_now",
    "ever_downloaded",
    "linked_records_count",
    "primary_url",
)


@dataclass
class ImportStats:
    records_upserted: int = 0
    attachments_upserted: int = 0
    files_written: int = 0
    files_failed: int = 0
    cross_links_written: int = 0


@dataclass
class ExportResult:
    csv_path: Path
    xlsx_path: Path
    reconciliation_csv_path: Path
    record_count: int
    attachment_count: int
    cross_link_count: int
    bom_csv_path: Optional[Path] = None
    bom_xlsx_path: Optional[Path] = None
    bom_count: int = 0
    equipment_csv_path: Optional[Path] = None
    equipment_xlsx_path: Optional[Path] = None
    equipment_count: int = 0
    canonical_files_count: int = 0
    logical_attachment_bytes: int = 0
    physical_vault_bytes: int = 0
    saved_bytes: int = 0


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_now_compact() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _opt_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _opt_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool) or str(val).strip() == "":
        return None
    return int(val)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _iter_json_strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_json_strings(v)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _iter_json_strings(item)


_ILLEGAL_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_CONTROL_RE = re.compile(r"[\r\n\t]+")


def _sanitize_export_text(value: Any) -> str:
    if value is None:
        return ""
    text = _ILLEGAL_CONTROL_CHARS_RE.sub("", str(value))
    return _WHITESPACE_CONTROL_RE.sub(" ", text)


def _resolve_under_root(storage_root: Path, relpath: str) -> Optional[Path]:
    if not relpath or not str(relpath).strip():
        return None
    rel_text = str(relpath).strip()
    if (
        os.path.isabs(rel_text)
        or (len(rel_text) >= 2 and rel_text[1] == ":")
        or rel_text.startswith(("/", "\\"))
    ):
        return None
    root_resolved = storage_root.resolve()
    candidate = (root_resolved / rel_text).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError:
        return None
    return candidate


def _rel_from_exports(target_abs: Optional[Path], exports_dir: Path) -> str:
    if target_abs is None:
        return ""
    return os.path.relpath(str(target_abs), start=str(exports_dir))


def _cap_excel_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = _sanitize_export_text(value)
    if len(text) <= MAX_EXCEL_CELL_CHARS:
        return text
    suffix = "...[truncated]"
    keep = max(0, MAX_EXCEL_CELL_CHARS - len(suffix))
    return text[:keep] + suffix


def _connect_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA journal_mode = DELETE;")
    return conn


# ---------------------------------------------------------------------------
# Workspace & Atomic File Operations
# ---------------------------------------------------------------------------


def _ensure_subsystem_workspace(
    storage_dir: Union[str, Path], subsystem_code: str
) -> Dict[str, Path]:
    sub = get_subsystem(subsystem_code)
    root = Path(storage_dir)
    subsystem_root = get_subsystem_dir(root, sub.code)
    raw_pages = subsystem_root / "raw_pages"
    files_dir = subsystem_root / "files"
    exports_dir = subsystem_root / "exports"
    logs_dir = subsystem_root / "logs"

    for d in (root, subsystem_root, raw_pages, files_dir, exports_dir, logs_dir):
        d.mkdir(parents=True, exist_ok=True)

    return {
        "root": root,
        "subsystem_root": subsystem_root,
        "raw_pages": raw_pages,
        "files": files_dir,
        "exports": exports_dir,
        "logs": logs_dir,
        "db_path": get_catalog_db_path(root),
    }


def ensure_part1_workspace(storage_dir: Union[str, Path]) -> Dict[str, Path]:
    """Create and return Part 1 workspace directories under storage_dir."""
    return _ensure_subsystem_workspace(storage_dir, "part1_bo234")


def atomic_write_bytes(target_path: Path, data: bytes) -> None:
    """Atomically write bytes via <target_path>.part + os.replace."""
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = Path(f"{target}.part")
    try:
        with part_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(part_path, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise


def atomic_write_text(target_path: Path, text: str) -> None:
    """Atomically write UTF-8 text via <target_path>.part + os.replace."""
    atomic_write_bytes(target_path, str(text).encode("utf-8"))


def _atomic_copy_file(src_path: Path, target_path: Path) -> None:
    src = Path(src_path)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = Path(f"{target}.part")
    try:
        with src.open("rb") as src_fh, part_path.open("wb") as dst_fh:
            shutil.copyfileobj(src_fh, dst_fh, length=65536)
            dst_fh.flush()
            try:
                os.fsync(dst_fh.fileno())
            except OSError:
                pass
        os.replace(part_path, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise


# ---------------------------------------------------------------------------
# SQLite Schema Initialization & Deterministic UIDs
# ---------------------------------------------------------------------------


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS subsystems (
    id INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    folder_name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS catalog_records (
    record_uid TEXT PRIMARY KEY,
    subsystem_code TEXT NOT NULL,
    source_url TEXT,
    item_code TEXT,
    manage_no TEXT,
    doc_no TEXT,
    title TEXT,
    spec_summary TEXT,
    department TEXT,
    status TEXT,
    issue_date TEXT,
    extra_json TEXT,
    search_text_folded TEXT,
    raw_page_relpath TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    khsx_status TEXT NOT NULL DEFAULT '',
    doc_status TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY(subsystem_code) REFERENCES subsystems(code)
);

CREATE VIEW IF NOT EXISTS part1_records AS
SELECT * FROM catalog_records WHERE subsystem_code = 'part1_bo234';

CREATE TABLE IF NOT EXISTS attachments (
    att_uid TEXT PRIMARY KEY,
    subsystem_code TEXT NOT NULL,
    record_uid TEXT NOT NULL,
    original_filename TEXT,
    local_relpath TEXT,
    file_ext TEXT,
    file_size INTEGER,
    sha256 TEXT,
    source_url TEXT,
    remote_etag TEXT DEFAULT '',
    remote_last_modified TEXT DEFAULT '',
    canonical_uid TEXT NOT NULL DEFAULT '',
    ever_downloaded INTEGER NOT NULL DEFAULT 0,
    download_status TEXT NOT NULL,
    http_status INTEGER,
    error_message TEXT,
    downloaded_at TEXT,
    FOREIGN KEY(subsystem_code) REFERENCES subsystems(code),
    FOREIGN KEY(record_uid) REFERENCES catalog_records(record_uid)
);

CREATE TABLE IF NOT EXISTS canonical_files (
    canonical_uid TEXT PRIMARY KEY,
    canonical_relpath TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    etag TEXT NOT NULL DEFAULT '',
    last_modified TEXT NOT NULL DEFAULT '',
    primary_url TEXT NOT NULL DEFAULT '',
    mime_or_ext TEXT NOT NULL DEFAULT '',
    ever_downloaded INTEGER NOT NULL DEFAULT 1,
    last_seen_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cross_links (
    link_id INTEGER PRIMARY KEY AUTOINCREMENT,
    subsystem_code TEXT NOT NULL,
    record_uid TEXT NOT NULL,
    link_type TEXT NOT NULL,
    link_key_norm TEXT NOT NULL,
    link_key_raw TEXT,
    target_hint TEXT,
    UNIQUE(subsystem_code, record_uid, link_type, link_key_norm),
    FOREIGN KEY(subsystem_code) REFERENCES subsystems(code),
    FOREIGN KEY(record_uid) REFERENCES catalog_records(record_uid)
);

CREATE TABLE IF NOT EXISTS crawl_runs (
    run_id TEXT PRIMARY KEY,
    subsystem_code TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    expected_count INTEGER,
    estimated_bytes INTEGER DEFAULT 0,
    fetched_records INTEGER DEFAULT 0,
    downloaded_files INTEGER DEFAULT 0,
    failed_files INTEGER DEFAULT 0,
    status TEXT NOT NULL,
    notes TEXT,
    FOREIGN KEY(subsystem_code) REFERENCES subsystems(code)
);

CREATE TABLE IF NOT EXISTS bom_items (
    bom_uid TEXT PRIMARY KEY,
    subsystem_code TEXT NOT NULL,
    model TEXT,
    model_norm TEXT,
    mtr_code TEXT,
    mtr_code_norm TEXT,
    part_no TEXT,
    part_no_norm TEXT,
    mtr_desc TEXT,
    comp_code TEXT,
    comp_code_norm TEXT,
    comp_name TEXT,
    customer_code TEXT,
    customer_name TEXT,
    pm_level TEXT,
    search_text_folded TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(subsystem_code) REFERENCES subsystems(code)
);

CREATE TABLE IF NOT EXISTS equipment_items (
    equip_uid TEXT PRIMARY KEY,
    subsystem_code TEXT NOT NULL,
    equip_id TEXT,
    process_code TEXT,
    process_code_norm TEXT,
    process_name TEXT,
    device_name TEXT,
    device_code TEXT,
    device_code_norm TEXT,
    note TEXT,
    quantity TEXT,
    search_text_folded TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(subsystem_code) REFERENCES subsystems(code)
);

CREATE INDEX IF NOT EXISTS idx_catalog_subsystem ON catalog_records(subsystem_code);
CREATE INDEX IF NOT EXISTS idx_catalog_item_code ON catalog_records(item_code);
CREATE INDEX IF NOT EXISTS idx_catalog_manage_no ON catalog_records(manage_no);
CREATE INDEX IF NOT EXISTS idx_catalog_doc_no ON catalog_records(doc_no);
CREATE INDEX IF NOT EXISTS idx_catalog_dept_status ON catalog_records(subsystem_code, department, status);
CREATE INDEX IF NOT EXISTS idx_att_record_uid ON attachments(record_uid);
CREATE INDEX IF NOT EXISTS idx_att_status ON attachments(download_status);
CREATE INDEX IF NOT EXISTS idx_attachments_source_url ON attachments(source_url);
CREATE INDEX IF NOT EXISTS idx_attachments_sub_status ON attachments(subsystem_code, download_status);
CREATE INDEX IF NOT EXISTS idx_canonical_sha256_size ON canonical_files(sha256, size_bytes);
CREATE INDEX IF NOT EXISTS idx_canonical_primary_url ON canonical_files(primary_url);
CREATE INDEX IF NOT EXISTS idx_cross_links_norm ON cross_links(link_key_norm);
CREATE INDEX IF NOT EXISTS idx_cross_links_record ON cross_links(subsystem_code, record_uid);
CREATE INDEX IF NOT EXISTS idx_bom_mtr_norm ON bom_items(mtr_code_norm);
CREATE INDEX IF NOT EXISTS idx_bom_comp_norm ON bom_items(comp_code_norm);
CREATE INDEX IF NOT EXISTS idx_bom_model_norm ON bom_items(model_norm);
CREATE INDEX IF NOT EXISTS idx_equip_process_norm ON equipment_items(process_code_norm);
CREATE INDEX IF NOT EXISTS idx_equip_device_norm ON equipment_items(device_code_norm);
CREATE INDEX IF NOT EXISTS idx_equip_id ON equipment_items(equip_id);
"""


_INACTIVE_STATUS_MARKERS: Tuple[str, ...] = (
    "da huy",
    "khong con su dung",
    "khong su dung",
    "cancelled",
    "canceled",
    "inactive",
    "het hieu luc",
    "ngung su dung",
)

_NOISE_CROSS_LINK_NORMS: frozenset[str] = frozenset(
    {
        "DWGNO",
        "SS-VDM",
        "CP-LINE-C",
        "VDM-WTS07/A",
        "VDM-WTS07",
        "TLCTSX",
        "FMEA-MASTER",
        "FMEA-AIAG",
        "XEM-PDF",
        "XEM-THU-MUC",
    }
)
_NOISE_COL_LINK_RE = re.compile(r"^COL-\d+$", re.IGNORECASE)


def filter_clean_cross_link_tokens(
    tokens: Sequence[Tuple[str, str, str, str]],
    extra_obj: Any = None,
    extra_json: str = "",
) -> List[Tuple[str, str, str, str]]:
    """Remove non-code label noise (`DWGNO`, `COL-2..10`, `SS-VDM`, `CP-LINE-C`, single chars) and extract `Code bản vẽ chung`."""
    cleaned: List[Tuple[str, str, str, str]] = []
    seen_pairs: set[Tuple[str, str]] = set()
    for ltype, lnorm, lraw, lhint in tokens:
        norm_u = (lnorm or "").strip().upper()
        if not norm_u or len(norm_u) < 2:
            continue
        if norm_u in _NOISE_CROSS_LINK_NORMS or _NOISE_COL_LINK_RE.match(norm_u):
            continue
        pair = (ltype, norm_u)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        cleaned.append((ltype, norm_u, lraw, lhint))

    # Extract comma/semicolon-separated motor passcodes from Part 3 `Code bản vẽ chung`
    extra_dict: Dict[str, Any] = {}
    if isinstance(extra_obj, dict):
        extra_dict = extra_obj
    elif extra_json:
        try:
            parsed = json.loads(extra_json)
            if isinstance(parsed, dict):
                extra_dict = parsed
        except ValueError:
            pass
    cols = extra_dict.get("columns")
    if isinstance(cols, dict):
        for col_k, col_v in cols.items():
            if "code ban ve chung" in fold_vietnamese_text(str(col_k)) and col_v:
                for piece in re.split(r"[,;/\s]+", str(col_v)):
                    cand = piece.strip()
                    if not cand or cand == "-":
                        continue
                    norm_c = normalize_link_key(cand)
                    if (
                        len(norm_c) >= 5
                        and any(ch.isdigit() for ch in norm_c)
                        and norm_c not in _NOISE_CROSS_LINK_NORMS
                    ):
                        pair = ("shared_drawing_code", norm_c)
                        if pair not in seen_pairs:
                            seen_pairs.add(pair)
                            cleaned.append(("shared_drawing_code", norm_c, cand, "part1_bo234"))
    return cleaned


def _derive_record_lifecycle_fields(
    status: str,
    extra_json: str = "",
    extra_obj: Any = None,
    explicit_is_active: Any = None,
    explicit_khsx: Any = None,
    explicit_doc_status: Any = None,
) -> Tuple[int, str, str]:
    """Derive (is_active, khsx_status, doc_status) from record status/extra metadata."""
    extra_dict: Dict[str, Any] = {}
    if isinstance(extra_obj, dict):
        extra_dict = extra_obj
    elif extra_json:
        try:
            parsed = json.loads(extra_json)
            if isinstance(parsed, dict):
                extra_dict = parsed
        except ValueError:
            pass

    status_clean = _opt_str(status)
    status_folded = fold_vietnamese_text(status_clean)
    scope_val = _opt_str(extra_dict.get("scope"))
    scope_folded = fold_vietnamese_text(scope_val)

    khsx_status = _opt_str(explicit_khsx)
    if not khsx_status:
        for k in ("khsx_status", "khsx", "KHSX", "tinh_trang_khsx"):
            val = _opt_str(extra_dict.get(k))
            if val:
                khsx_status = val
                break
    if not khsx_status and isinstance(extra_dict.get("columns"), dict):
        for k, v in extra_dict["columns"].items():
            kf = fold_vietnamese_text(str(k))
            if kf in ("khsx", "ke hoach san xuat", "khong khsx"):
                val = _opt_str(v)
                if val:
                    khsx_status = val
                    break
    if not khsx_status and status_folded in ("co", "khong"):
        khsx_status = status_clean

    doc_status = _opt_str(explicit_doc_status)
    if not doc_status:
        doc_status = _opt_str(extra_dict.get("doc_status"))
    if not doc_status:
        if scope_folded in ("cancelled", "canceled", "da huy", "inactive"):
            doc_status = "Đã hủy"
        elif status_clean and status_folded not in ("co", "khong"):
            doc_status = status_clean
        else:
            doc_status = "Đang sử dụng"

    if explicit_is_active is not None and str(explicit_is_active).strip() != "":
        if isinstance(explicit_is_active, bool):
            is_active = 1 if explicit_is_active else 0
        elif isinstance(explicit_is_active, (int, float)):
            is_active = 1 if int(explicit_is_active) != 0 else 0
        else:
            val_f = fold_vietnamese_text(str(explicit_is_active))
            is_active = 0 if val_f in ("0", "false", "no", "inactive") else 1
    else:
        combo_folded = fold_vietnamese_text(f"{doc_status} {status_clean} {scope_val}")
        is_active = (
            0 if any(marker in combo_folded for marker in _INACTIVE_STATUS_MARKERS) else 1
        )
        if is_active == 0 and status_folded in ("co", "khong") and not _opt_str(explicit_doc_status):
            if scope_folded in ("cancelled", "canceled", "da huy"):
                doc_status = "Đã hủy"

    return is_active, khsx_status, doc_status


def init_catalog_db(storage_dir: Union[str, Path]) -> Path:
    """Create catalog_index.sqlite schema, part1_records view, indexes, and 10 subsystems."""
    root = Path(storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    db_path = get_catalog_db_path(root)

    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            conn.executescript(_SCHEMA_SQL)

            # Safe migrations for catalog_records
            rec_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(catalog_records)").fetchall()
            }
            if "is_active" not in rec_cols:
                conn.execute(
                    "ALTER TABLE catalog_records ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
                )
            if "khsx_status" not in rec_cols:
                conn.execute(
                    "ALTER TABLE catalog_records ADD COLUMN khsx_status TEXT NOT NULL DEFAULT ''"
                )
            if "doc_status" not in rec_cols:
                conn.execute(
                    "ALTER TABLE catalog_records ADD COLUMN doc_status TEXT NOT NULL DEFAULT ''"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_catalog_is_active ON catalog_records(subsystem_code, is_active)"
            )

            # Safe migrations for attachments
            att_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(attachments)").fetchall()
            }
            if "remote_etag" not in att_cols:
                conn.execute(
                    "ALTER TABLE attachments ADD COLUMN remote_etag TEXT DEFAULT ''"
                )
            if "remote_last_modified" not in att_cols:
                conn.execute(
                    "ALTER TABLE attachments ADD COLUMN remote_last_modified TEXT DEFAULT ''"
                )
            if "canonical_uid" not in att_cols:
                conn.execute(
                    "ALTER TABLE attachments ADD COLUMN canonical_uid TEXT NOT NULL DEFAULT ''"
                )
            if "ever_downloaded" not in att_cols:
                conn.execute(
                    "ALTER TABLE attachments ADD COLUMN ever_downloaded INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_attachments_canonical_uid ON attachments(canonical_uid)"
            )

            # Safe migrations for canonical_files
            cf_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(canonical_files)").fetchall()
            }
            if "ever_downloaded" not in cf_cols:
                conn.execute(
                    "ALTER TABLE canonical_files ADD COLUMN ever_downloaded INTEGER NOT NULL DEFAULT 1"
                )
            if "last_seen_at" not in cf_cols:
                conn.execute(
                    "ALTER TABLE canonical_files ADD COLUMN last_seen_at TEXT NOT NULL DEFAULT ''"
                )

            # Safe backfills
            conn.execute(
                """
                UPDATE canonical_files
                SET last_seen_at = updated_at
                WHERE (last_seen_at = '' OR last_seen_at IS NULL) AND updated_at != ''
                """
            )
            conn.execute(
                """
                UPDATE attachments
                SET ever_downloaded = 1
                WHERE ever_downloaded = 0 AND (download_status = 'ok' OR canonical_uid != '')
                """
            )

            legacy_recs = conn.execute(
                """
                SELECT record_uid, status, extra_json, is_active, khsx_status, doc_status
                FROM catalog_records
                WHERE doc_status = '' OR doc_status IS NULL
                """
            ).fetchall()
            if legacy_recs:
                rec_updates = []
                for rr in legacy_recs:
                    ia, ks, ds = _derive_record_lifecycle_fields(
                        status=_opt_str(rr["status"]),
                        extra_json=_opt_str(rr["extra_json"]),
                        explicit_khsx=_opt_str(rr["khsx_status"]),
                    )
                    rec_updates.append((ia, ks, ds, rr["record_uid"]))
                conn.executemany(
                    """
                    UPDATE catalog_records
                    SET is_active = ?, khsx_status = ?, doc_status = ?
                    WHERE record_uid = ?
                    """,
                    rec_updates,
                )

            for sub in list_subsystems(include_disabled=True):
                if is_excluded_subsystem(sub.code) or is_excluded_subsystem(sub.name):
                    continue
                conn.execute(
                    """
                    INSERT INTO subsystems (id, code, name, folder_name, enabled)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        code = excluded.code,
                        name = excluded.name,
                        folder_name = excluded.folder_name,
                        enabled = excluded.enabled
                    """,
                    (sub.id, sub.code, sub.name, sub.folder_name, 1 if sub.enabled else 0),
                )
    return db_path


def make_record_uid(record: Dict[str, Any], subsystem_code: str = "part1_bo234") -> str:
    """Return explicit record_uid or deterministic SHA-1 over canonical record fields."""
    explicit = _opt_str(record.get("record_uid"))
    if explicit:
        return explicit

    parts = (
        _opt_str(subsystem_code),
        _opt_str(record.get("doc_no")),
        _opt_str(record.get("manage_no")),
        _opt_str(record.get("item_code")),
        _opt_str(record.get("source_url")),
        _opt_str(record.get("title")),
    )
    payload = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


def make_attachment_uid(
    record_uid: str,
    source_url: str = "",
    original_filename: str = "",
    index: int = 0,
    att_uid: str = "",
) -> str:
    """Return explicit att_uid or deterministic SHA-1 over attachment identity fields."""
    explicit = _opt_str(att_uid)
    if explicit:
        return explicit

    parts = (
        _opt_str(record_uid),
        _opt_str(source_url),
        _opt_str(original_filename),
        str(index),
    )
    payload = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


def make_canonical_uid(sha256: str, size_bytes: int, fallback_url: str = "") -> str:
    """Deterministic canonical file UID from (sha256, size_bytes) or fallback_url."""
    sha_clean = _opt_str(sha256).lower()
    if sha_clean:
        payload = f"sha256:{sha_clean}:{int(size_bytes)}".encode("utf-8")
    else:
        payload = f"url:{_opt_str(fallback_url)}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def upsert_canonical_file(
    conn_or_db_path: Union[sqlite3.Connection, Path, str],
    *,
    canonical_uid: str,
    canonical_relpath: str,
    sha256: str,
    size_bytes: int,
    etag: str = "",
    last_modified: str = "",
    primary_url: str = "",
    mime_or_ext: str = "",
    ever_downloaded: int = 1,
    last_seen_at: str = "",
    updated_at: str = "",
) -> str:
    """Idempotently upsert a row in canonical_files using an open Connection or DB path."""
    cuid = _opt_str(canonical_uid)
    if not cuid:
        raise ValueError("canonical_uid must not be empty")
    rel_posix = _opt_str(canonical_relpath).replace("\\", "/")
    if not rel_posix:
        raise ValueError("canonical_relpath must not be empty")
    sha_clean = _opt_str(sha256).lower()
    size_int = max(0, int(size_bytes))
    etag_clean = _opt_str(etag)
    lmod_clean = _opt_str(last_modified)
    url_clean = _opt_str(primary_url)
    ext_clean = _opt_str(mime_or_ext)
    ever_int = 1 if int(ever_downloaded) else 0
    upd_ts = _opt_str(updated_at) or _utc_now_iso()
    seen_ts = _opt_str(last_seen_at) or upd_ts

    sql = """
        INSERT INTO canonical_files (
            canonical_uid, canonical_relpath, sha256, size_bytes, etag,
            last_modified, primary_url, mime_or_ext, ever_downloaded, last_seen_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(canonical_uid) DO UPDATE SET
            canonical_relpath = excluded.canonical_relpath,
            sha256 = COALESCE(NULLIF(excluded.sha256, ''), canonical_files.sha256),
            size_bytes = excluded.size_bytes,
            etag = COALESCE(NULLIF(excluded.etag, ''), canonical_files.etag),
            last_modified = COALESCE(NULLIF(excluded.last_modified, ''), canonical_files.last_modified),
            primary_url = COALESCE(NULLIF(excluded.primary_url, ''), canonical_files.primary_url),
            mime_or_ext = COALESCE(NULLIF(excluded.mime_or_ext, ''), canonical_files.mime_or_ext),
            ever_downloaded = MAX(canonical_files.ever_downloaded, excluded.ever_downloaded),
            last_seen_at = COALESCE(
                NULLIF(excluded.last_seen_at, ''),
                NULLIF(canonical_files.last_seen_at, ''),
                excluded.updated_at
            ),
            updated_at = excluded.updated_at
    """
    params = (
        cuid,
        rel_posix,
        sha_clean,
        size_int,
        etag_clean,
        lmod_clean,
        url_clean,
        ext_clean,
        ever_int,
        seen_ts,
        upd_ts,
    )

    if isinstance(conn_or_db_path, sqlite3.Connection):
        conn_or_db_path.execute(sql, params)
    else:
        db_path = Path(conn_or_db_path)
        with contextlib.closing(_connect_db(db_path)) as conn:
            with conn:
                conn.execute(sql, params)
    return cuid


def _phys_file_key(stat_res: os.stat_result, resolved_abs: Path) -> Tuple[Any, ...]:
    if stat_res.st_ino:
        return (int(stat_res.st_dev), int(stat_res.st_ino))
    return ("path", str(resolved_abs))


def _compute_vault_summary_for_atts(
    storage_root: Path,
    enriched_atts: Sequence[Dict[str, Any]],
    canonical_files_count: int = 0,
) -> Dict[str, int]:
    """Compute logical_attachment_bytes, physical_vault_bytes, and saved_bytes from resolved attachments."""
    logical_bytes = 0
    phys_sizes: Dict[Tuple[Any, ...], int] = {}
    for a in enriched_atts:
        if a.get("download_status") != "ok" or not a.get("file_exists"):
            continue
        resolved_abs = a.get("resolved_abs")
        if resolved_abs is None:
            continue
        try:
            st = resolved_abs.stat()
        except OSError:
            continue
        sz = int(st.st_size)
        logical_bytes += sz
        phys_sizes[_phys_file_key(st, resolved_abs)] = sz
    physical_bytes = sum(phys_sizes.values())
    saved_bytes = max(0, logical_bytes - physical_bytes)
    return {
        "canonical_files_count": int(canonical_files_count),
        "logical_attachment_bytes": logical_bytes,
        "physical_vault_bytes": physical_bytes,
        "saved_bytes": saved_bytes,
    }


def _atomic_link_or_copy(src_path: Path, target_path: Path) -> None:
    """Atomically materialize target_path via same-volume os.link + os.replace, falling back to copy."""
    src = Path(src_path)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = Path(f"{target}.part")
    try:
        if part_path.exists():
            part_path.unlink()
        try:
            os.link(src, part_path)
            os.replace(part_path, target)
            return
        except OSError:
            if part_path.exists():
                try:
                    part_path.unlink()
                except OSError:
                    pass
        _atomic_copy_file(src, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise


def migrate_to_canonical_vault(
    storage_root: Union[Path, str],
    dry_run: bool = False,
    cleanup_empty_dirs: bool = True,
) -> Dict[str, Any]:
    """Deduplicate all 'ok' attachments across Parts 1..10 into shared_files/<Group>/ single-copy vault."""
    root = Path(storage_root).resolve()
    db_path = get_catalog_db_path(root)

    if not dry_run:
        db_path = init_catalog_db(root)
    elif not db_path.is_file():
        return {
            "dry_run": True,
            "attachments_ok": 0,
            "missing_source_files": 0,
            "unique_physical_files_before": 0,
            "unique_physical_files_after": 0,
            "total_logical_bytes": 0,
            "physical_bytes_before": 0,
            "physical_bytes_after": 0,
            "saved_logical_bytes": 0,
            "saved_physical_bytes": 0,
            "urls_deduped": 0,
            "sha256_deduped": 0,
            "removed_redundant_files": 0,
            "missing_on_disk_after": 0,
            "canonical_files_count": 0,
        }

    with contextlib.closing(_connect_db(db_path)) as conn:
        att_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
        }
        has_etag = "remote_etag" in att_cols
        has_lmod = "remote_last_modified" in att_cols
        has_canon_tbl = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='canonical_files'"
            ).fetchone()
        )

        select_cols = [
            "att_uid",
            "subsystem_code",
            "record_uid",
            "original_filename",
            "local_relpath",
            "file_ext",
            "file_size",
            "sha256",
            "source_url",
            "remote_etag" if has_etag else "'' AS remote_etag",
            "remote_last_modified" if has_lmod else "'' AS remote_last_modified",
        ]
        ok_rows = conn.execute(
            f"""
            SELECT {", ".join(select_cols)}
            FROM attachments
            WHERE download_status = 'ok'
            ORDER BY subsystem_code, record_uid, att_uid
            """
        ).fetchall()

        existing_canonical_by_uid: Dict[str, str] = {}
        if has_canon_tbl:
            for crow in conn.execute(
                "SELECT canonical_uid, canonical_relpath FROM canonical_files"
            ).fetchall():
                existing_canonical_by_uid[crow["canonical_uid"]] = _opt_str(
                    crow["canonical_relpath"]
                ).replace("\\", "/")

    attachments_ok = len(ok_rows)
    missing_source_files = 0
    total_logical_bytes = 0
    before_inodes: Dict[Tuple[Any, ...], int] = {}
    inode_hash_cache: Dict[Tuple[Any, ...], Tuple[str, int]] = {}
    groups: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}

    for idx, row in enumerate(ok_rows, start=1):
        if idx % 5000 == 0:
            logger.info(
                "Canonical vault Phase 1 scan: %d/%d attachments...", idx, attachments_ok
            )
        local_rel = _opt_str(row["local_relpath"]).replace("\\", "/")
        resolved_abs = _resolve_under_root(root, local_rel)
        if resolved_abs is None or not resolved_abs.is_file():
            missing_source_files += 1
            continue

        st = resolved_abs.stat()
        phys_key = _phys_file_key(st, resolved_abs)
        size_bytes = int(st.st_size)
        before_inodes[phys_key] = size_bytes
        total_logical_bytes += size_bytes

        cached = inode_hash_cache.get(phys_key)
        if cached is not None:
            sha256_hex, size_bytes = cached
        else:
            db_sha = _opt_str(row["sha256"]).lower()
            db_size = row["file_size"]
            if (
                _SHA256_HEX_RE.match(db_sha)
                and db_size is not None
                and int(db_size) == size_bytes
            ):
                sha256_hex = db_sha
            else:
                sha256_hex = _sha256_file(resolved_abs)
            inode_hash_cache[phys_key] = (sha256_hex, size_bytes)

        groups.setdefault((sha256_hex, size_bytes), []).append(
            {
                "att_uid": row["att_uid"],
                "subsystem_code": _opt_str(row["subsystem_code"]),
                "record_uid": row["record_uid"],
                "original_filename": _opt_str(row["original_filename"]),
                "local_relpath": local_rel,
                "resolved_abs": resolved_abs,
                "file_ext": _opt_str(row["file_ext"]) or resolved_abs.suffix.lower(),
                "source_url": _opt_str(row["source_url"]),
                "remote_etag": _opt_str(row["remote_etag"]),
                "remote_last_modified": _opt_str(row["remote_last_modified"]),
                "sha256": sha256_hex,
                "size_bytes": size_bytes,
            }
        )

    unique_physical_files_before = len(before_inodes)
    physical_bytes_before = sum(before_inodes.values())

    urls_deduped = 0
    sha256_deduped = 0
    used_canonical_relpaths: Set[str] = set()
    used_canonical_relpaths_lower: Set[str] = set()
    retained_abs_paths: Set[Path] = set()
    retained_abs_paths_lower: Set[str] = set()
    candidate_remove_paths: Set[Path] = set()

    # Reserve any already-existing valid canonical relpaths belonging to other canonical_uids
    # so we never collide on canonical_files.canonical_relpath UNIQUE constraint.
    group_list = sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    current_group_cuids = {
        make_canonical_uid(sha256_hex, size_bytes)
        for (sha256_hex, size_bytes), _grp in group_list
    }
    for ex_cuid, ex_rel in existing_canonical_by_uid.items():
        if ex_rel and ex_cuid not in current_group_cuids:
            used_canonical_relpaths.add(ex_rel)
            used_canonical_relpaths_lower.add(ex_rel.lower())

    planned_groups: List[Dict[str, Any]] = []

    for (sha256_hex, size_bytes), grp in group_list:
        url_counts = Counter(item["source_url"] for item in grp if item["source_url"])
        grp_url_dups = sum(cnt - 1 for cnt in url_counts.values() if cnt > 1)
        grp_sha_dups = (len(grp) - 1) - grp_url_dups
        urls_deduped += grp_url_dups
        sha256_deduped += grp_sha_dups

        cuid = make_canonical_uid(sha256_hex, size_bytes)

        # Pick stable representative (prefer already-in-shared_files, else with source_url/filename)
        rep = next(
            (
                it
                for it in grp
                if it["local_relpath"].startswith(f"{SHARED_FILES_DIRNAME}/")
            ),
            None,
        )
        if rep is None:
            rep = next(
                (it for it in grp if it["source_url"] and it["original_filename"]),
                grp[0],
            )

        existing_rel = existing_canonical_by_uid.get(cuid, "")
        if (
            existing_rel
            and existing_rel.startswith(f"{SHARED_FILES_DIRNAME}/")
            and existing_rel.lower() not in used_canonical_relpaths_lower
            and _resolve_under_root(root, existing_rel) is not None
        ):
            target_relpath = existing_rel
        else:
            target_relpath = build_canonical_vault_relpath(
                storage_root=root,
                source_url=rep["source_url"],
                original_filename=rep["original_filename"] or rep["resolved_abs"].name,
                subsystem_code=rep["subsystem_code"],
                sha256=sha256_hex,
                existing_relpaths=used_canonical_relpaths,
            )

        used_canonical_relpaths.add(target_relpath)
        used_canonical_relpaths_lower.add(target_relpath.lower())
        target_abs = (root / target_relpath).resolve()

        # Verify target_abs stays inside storage_root
        target_abs.relative_to(root)
        retained_abs_paths.add(target_abs)
        retained_abs_paths_lower.add(str(target_abs).lower())

        for item in grp:
            if (
                item["resolved_abs"] != target_abs
                and str(item["resolved_abs"]).lower() != str(target_abs).lower()
            ):
                candidate_remove_paths.add(item["resolved_abs"])

        primary_url = next((it["source_url"] for it in grp if it["source_url"]), "")
        etag = next((it["remote_etag"] for it in grp if it["remote_etag"]), "")
        lmod = next((it["remote_last_modified"] for it in grp if it["remote_last_modified"]), "")
        mime_or_ext = rep["file_ext"] or Path(target_relpath).suffix.lower()

        planned_groups.append(
            {
                "canonical_uid": cuid,
                "canonical_relpath": target_relpath,
                "target_abs": target_abs,
                "sha256": sha256_hex,
                "size_bytes": size_bytes,
                "etag": etag,
                "last_modified": lmod,
                "primary_url": primary_url,
                "mime_or_ext": mime_or_ext,
                "items": grp,
            }
        )

    if dry_run:
        unique_physical_files_after = len(planned_groups)
        physical_bytes_after = sum(g["size_bytes"] for g in planned_groups)
        return {
            "dry_run": True,
            "attachments_ok": attachments_ok,
            "missing_source_files": missing_source_files,
            "unique_physical_files_before": unique_physical_files_before,
            "unique_physical_files_after": unique_physical_files_after,
            "total_logical_bytes": total_logical_bytes,
            "physical_bytes_before": physical_bytes_before,
            "physical_bytes_after": physical_bytes_after,
            "saved_logical_bytes": max(0, total_logical_bytes - physical_bytes_after),
            "saved_physical_bytes": max(0, physical_bytes_before - physical_bytes_after),
            "urls_deduped": urls_deduped,
            "sha256_deduped": sha256_deduped,
            "removed_redundant_files": 0,
            "missing_on_disk_after": missing_source_files,
            "canonical_files_count": len(planned_groups),
        }

    # Materialize one physical copy at each target_abs BEFORE modifying DB or unlinking old copies
    now_iso = _utc_now_iso()
    total_groups = len(planned_groups)
    for g_idx, grp_plan in enumerate(planned_groups, start=1):
        if g_idx % 2000 == 0:
            logger.info(
                "Canonical vault Phase 2 materialize: %d/%d groups...", g_idx, total_groups
            )
        target_abs = grp_plan["target_abs"]
        expected_sha = grp_plan["sha256"]
        expected_size = grp_plan["size_bytes"]

        need_write = True
        if target_abs.is_file():
            try:
                t_stat = target_abs.stat()
                if (
                    int(t_stat.st_size) == expected_size
                    and _sha256_file(target_abs) == expected_sha
                ):
                    need_write = False
            except OSError:
                need_write = True

        if need_write:
            src_abs = next(
                (it["resolved_abs"] for it in grp_plan["items"] if it["resolved_abs"].is_file()),
                None,
            )
            if src_abs is None:
                raise FileNotFoundError(
                    f"Missing source file during canonical migration for {grp_plan['canonical_relpath']}"
                )
            _atomic_link_or_copy(src_abs, target_abs)

    # Update DB in a single atomic transaction
    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            for grp_plan in planned_groups:
                cuid = upsert_canonical_file(
                    conn,
                    canonical_uid=grp_plan["canonical_uid"],
                    canonical_relpath=grp_plan["canonical_relpath"],
                    sha256=grp_plan["sha256"],
                    size_bytes=grp_plan["size_bytes"],
                    etag=grp_plan["etag"],
                    last_modified=grp_plan["last_modified"],
                    primary_url=grp_plan["primary_url"],
                    mime_or_ext=grp_plan["mime_or_ext"],
                    ever_downloaded=1,
                    last_seen_at=now_iso,
                    updated_at=now_iso,
                )
                att_updates = [
                    (
                        grp_plan["canonical_relpath"],
                        cuid,
                        grp_plan["size_bytes"],
                        grp_plan["sha256"],
                        it["att_uid"],
                    )
                    for it in grp_plan["items"]
                ]
                conn.executemany(
                    """
                    UPDATE attachments
                    SET local_relpath = ?, canonical_uid = ?, file_size = ?, sha256 = ?, ever_downloaded = 1
                    WHERE att_uid = ?
                    """,
                    att_updates,
                )

    # Remove redundant copies safely (never deleting any retained canonical path)
    removed_redundant_files = 0
    for old_path in sorted(candidate_remove_paths):
        resolved_old = old_path.resolve()
        if (
            resolved_old in retained_abs_paths
            or str(resolved_old).lower() in retained_abs_paths_lower
        ):
            continue
        if resolved_old.is_file():
            try:
                resolved_old.unlink()
                removed_redundant_files += 1
            except OSError:
                pass

    if cleanup_empty_dirs:
        for sub in list_subsystems(include_disabled=True):
            files_root = (root / sub.folder_name / "files").resolve()
            if not files_root.is_dir():
                continue
            for dirpath, _dirnames, _filenames in os.walk(files_root, topdown=False):
                dp = Path(dirpath).resolve()
                if dp == files_root:
                    continue
                try:
                    if not any(dp.iterdir()):
                        dp.rmdir()
                except OSError:
                    pass

    # Verify post-migration state from SQLite + disk
    missing_on_disk_after = 0
    after_inodes: Dict[Tuple[Any, ...], int] = {}
    with contextlib.closing(_connect_db(db_path)) as conn:
        after_rows = conn.execute(
            "SELECT local_relpath FROM attachments WHERE download_status = 'ok'"
        ).fetchall()
        canon_count = conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0]

    for row in after_rows:
        resolved = _resolve_under_root(root, _opt_str(row["local_relpath"]))
        if resolved is None or not resolved.is_file():
            missing_on_disk_after += 1
        else:
            st = resolved.stat()
            after_inodes[_phys_file_key(st, resolved)] = int(st.st_size)

    unique_physical_files_after = len(after_inodes)
    physical_bytes_after = sum(after_inodes.values())

    return {
        "dry_run": False,
        "attachments_ok": attachments_ok,
        "missing_source_files": missing_source_files,
        "unique_physical_files_before": unique_physical_files_before,
        "unique_physical_files_after": unique_physical_files_after,
        "total_logical_bytes": total_logical_bytes,
        "physical_bytes_before": physical_bytes_before,
        "physical_bytes_after": physical_bytes_after,
        "saved_logical_bytes": max(0, total_logical_bytes - physical_bytes_after),
        "saved_physical_bytes": max(0, physical_bytes_before - physical_bytes_after),
        "urls_deduped": urls_deduped,
        "sha256_deduped": sha256_deduped,
        "removed_redundant_files": removed_redundant_files,
        "missing_on_disk_after": missing_on_disk_after,
        "canonical_files_count": int(canon_count),
    }


# ---------------------------------------------------------------------------
# Idempotent Importer
# ---------------------------------------------------------------------------


def _serialize_extra_json(rec: Dict[str, Any]) -> str:
    if rec.get("extra_json") is not None:
        raw = rec.get("extra_json")
        if isinstance(raw, str):
            return raw
        return json.dumps(raw, ensure_ascii=False, sort_keys=True)
    if rec.get("extra") is not None:
        extra_val = rec.get("extra")
        if isinstance(extra_val, str):
            return extra_val
        return json.dumps(extra_val, ensure_ascii=False, sort_keys=True)
    return ""


def _build_search_text_folded(
    rec: Dict[str, Any],
    extra_json: str,
    tokens: Sequence[Tuple[str, str, str, str]],
) -> str:
    chunks: List[str] = []
    for key in (
        "item_code",
        "manage_no",
        "doc_no",
        "title",
        "spec_summary",
        "department",
        "status",
    ):
        val = _opt_str(rec.get(key))
        if val:
            chunks.append(val)

    if rec.get("extra") is not None:
        for s in _iter_json_strings(rec.get("extra")):
            s_clean = s.strip()
            if s_clean:
                chunks.append(s_clean)
    elif extra_json:
        try:
            parsed = json.loads(extra_json)
            for s in _iter_json_strings(parsed):
                s_clean = s.strip()
                if s_clean:
                    chunks.append(s_clean)
        except ValueError:
            chunks.append(extra_json)

    for _ltype, norm, raw, _hint in tokens:
        if norm:
            chunks.append(norm)
        if raw:
            chunks.append(raw)

    return fold_vietnamese_text(" ".join(chunks))


def _derive_attachment_filename(att: Dict[str, Any], index: int) -> str:
    for candidate in (att.get("original_filename"), att.get("filename")):
        val = _opt_str(candidate)
        if val:
            return val
    src_path = _opt_str(att.get("source_file_path"))
    if src_path:
        return Path(src_path).name or f"attachment_{index}"
    src_url = _opt_str(att.get("source_url"))
    if src_url:
        tail = src_url.split("?")[0].split("#")[0].rstrip("/").rsplit("/", 1)[-1]
        if tail:
            return tail
    return f"attachment_{index}"


def upsert_records(
    storage_dir: Union[str, Path],
    records: List[Dict[str, Any]],
    subsystem_code: str = "part1_bo234",
    run_meta: Optional[Dict[str, Any]] = None,
) -> ImportStats:
    """Idempotently upsert records, raw HTML snapshots, cross-links, attachments, and crawl_runs."""
    sub = get_subsystem(subsystem_code)
    ws = _ensure_subsystem_workspace(storage_dir, sub.code)
    db_path = init_catalog_db(ws["root"])
    storage_root = ws["root"].resolve()

    stats = ImportStats()

    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            for rec in records:
                if not isinstance(rec, dict):
                    raise TypeError(f"Expected dict record, got {type(rec).__name__}")

                record_uid = make_record_uid(rec, subsystem_code=sub.code)
                source_url = _opt_str(rec.get("source_url"))
                item_code = _opt_str(rec.get("item_code"))
                manage_no = _opt_str(rec.get("manage_no"))
                doc_no = _opt_str(rec.get("doc_no"))
                title = _opt_str(rec.get("title"))
                spec_summary = _opt_str(rec.get("spec_summary"))
                department = _opt_str(rec.get("department"))
                status = _opt_str(rec.get("status"))
                issue_date = _opt_str(rec.get("issue_date"))
                extra_json = _serialize_extra_json(rec)
                updated_at = _opt_str(rec.get("updated_at")) or _utc_now_iso()
                is_active, khsx_status, doc_status = _derive_record_lifecycle_fields(
                    status=status,
                    extra_json=extra_json,
                    extra_obj=rec.get("extra"),
                    explicit_is_active=rec.get("is_active"),
                    explicit_khsx=rec.get("khsx_status"),
                    explicit_doc_status=rec.get("doc_status"),
                )

                token_input: Dict[str, Any] = {
                    "item_code": item_code,
                    "manage_no": manage_no,
                    "doc_no": doc_no,
                    "title": title,
                    "spec_summary": spec_summary,
                    "cross_links": rec.get("cross_links"),
                    "extra": rec.get("extra"),
                    "extra_json": extra_json,
                }
                tokens = filter_clean_cross_link_tokens(
                    extract_cross_link_tokens(token_input),
                    extra_obj=rec.get("extra"),
                    extra_json=extra_json,
                )
                search_text_folded = _build_search_text_folded(rec, extra_json, tokens)

                safe_rec_key = safe_record_folder_name(
                    record_uid,
                    item_code=item_code,
                    manage_no=manage_no,
                    doc_no=doc_no,
                )

                raw_page_relpath = ""
                raw_page_content = rec.get("raw_page_content")
                if raw_page_content is not None:
                    raw_rel_dir = Path(sub.folder_name) / "raw_pages"
                    raw_target = ensure_safe_target_path(
                        storage_root, raw_rel_dir, f"{safe_rec_key}.html"
                    )
                    if isinstance(raw_page_content, (bytes, bytearray)):
                        atomic_write_bytes(raw_target, bytes(raw_page_content))
                    else:
                        atomic_write_text(raw_target, str(raw_page_content))
                    raw_page_relpath = raw_target.resolve().relative_to(storage_root).as_posix()
                else:
                    provided_raw_rel = _opt_str(rec.get("raw_page_relpath"))
                    if provided_raw_rel:
                        resolved_raw = _resolve_under_root(storage_root, provided_raw_rel)
                        if resolved_raw is None:
                            raise ValueError(
                                f"Invalid or traversing raw_page_relpath: {provided_raw_rel!r}"
                            )
                        raw_page_relpath = resolved_raw.relative_to(storage_root).as_posix()

                conn.execute(
                    """
                    INSERT INTO catalog_records (
                        record_uid, subsystem_code, source_url, item_code, manage_no, doc_no,
                        title, spec_summary, department, status, issue_date, extra_json,
                        search_text_folded, raw_page_relpath, is_active, khsx_status,
                        doc_status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(record_uid) DO UPDATE SET
                        subsystem_code = excluded.subsystem_code,
                        source_url = excluded.source_url,
                        item_code = excluded.item_code,
                        manage_no = excluded.manage_no,
                        doc_no = excluded.doc_no,
                        title = excluded.title,
                        spec_summary = excluded.spec_summary,
                        department = excluded.department,
                        status = excluded.status,
                        issue_date = excluded.issue_date,
                        extra_json = excluded.extra_json,
                        search_text_folded = excluded.search_text_folded,
                        raw_page_relpath = COALESCE(
                            NULLIF(excluded.raw_page_relpath, ''),
                            catalog_records.raw_page_relpath
                        ),
                        is_active = excluded.is_active,
                        khsx_status = COALESCE(
                            NULLIF(excluded.khsx_status, ''),
                            catalog_records.khsx_status
                        ),
                        doc_status = COALESCE(
                            NULLIF(excluded.doc_status, ''),
                            catalog_records.doc_status
                        ),
                        updated_at = excluded.updated_at
                    """,
                    (
                        record_uid,
                        sub.code,
                        source_url,
                        item_code,
                        manage_no,
                        doc_no,
                        title,
                        spec_summary,
                        department,
                        status,
                        issue_date,
                        extra_json,
                        search_text_folded,
                        raw_page_relpath,
                        is_active,
                        khsx_status,
                        doc_status,
                        updated_at,
                    ),
                )
                stats.records_upserted += 1

                # Rebuild cross_links cleanly inside the same transaction
                conn.execute(
                    "DELETE FROM cross_links WHERE subsystem_code = ? AND record_uid = ?",
                    (sub.code, record_uid),
                )
                for ltype, lnorm, lraw, lhint in tokens:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO cross_links (
                            subsystem_code, record_uid, link_type, link_key_norm,
                            link_key_raw, target_hint
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (sub.code, record_uid, ltype, lnorm, lraw, lhint),
                    )
                    stats.cross_links_written += max(0, cur.rowcount)

                # Track sanitized paths per record to disambiguate collisions deterministically
                existing_rows = conn.execute(
                    "SELECT att_uid, local_relpath FROM attachments WHERE record_uid = ?",
                    (record_uid,),
                ).fetchall()
                path_owner: Dict[str, str] = {}
                for row in existing_rows:
                    rel_val = _opt_str(row["local_relpath"])
                    if rel_val:
                        path_owner[rel_val] = row["att_uid"]

                rec_files_rel_dir = Path(sub.folder_name) / "files" / safe_rec_key
                att_list = rec.get("attachments") or []
                for idx, att in enumerate(att_list):
                    if not isinstance(att, dict):
                        raise TypeError(f"Expected dict attachment, got {type(att).__name__}")

                    att_source_url = _opt_str(att.get("source_url"))
                    orig_filename = _derive_attachment_filename(att, idx)
                    att_uid = make_attachment_uid(
                        record_uid,
                        source_url=att_source_url,
                        original_filename=orig_filename,
                        index=idx,
                        att_uid=_opt_str(att.get("att_uid")),
                    )

                    content_bytes = att.get("content_bytes")
                    source_file_path = _opt_str(att.get("source_file_path"))
                    provided_local_rel = _opt_str(att.get("local_relpath"))
                    remote_etag = _opt_str(att.get("remote_etag"))
                    remote_last_modified = _opt_str(att.get("remote_last_modified"))
                    canonical_uid = _opt_str(att.get("canonical_uid"))
                    http_status = _opt_int(att.get("http_status"))
                    error_message = _opt_str(att.get("error_message"))
                    downloaded_at = _opt_str(att.get("downloaded_at"))
                    download_status = _opt_str(att.get("download_status"))

                    local_relpath = ""
                    file_ext = Path(orig_filename).suffix.lower()
                    file_size = _opt_int(att.get("file_size"))
                    sha256_val = _opt_str(att.get("sha256"))

                    if content_bytes is not None or source_file_path:
                        target_path = ensure_safe_target_path(
                            storage_root, rec_files_rel_dir, orig_filename
                        )
                        candidate_rel = target_path.resolve().relative_to(storage_root).as_posix()

                        owner = path_owner.get(candidate_rel)
                        if owner is not None and owner != att_uid:
                            p_safe = Path(target_path.name)
                            stem_part = p_safe.stem
                            max_stem = max(1, 75 - 2 - len(att_uid[:8]) - len(p_safe.suffix))
                            if len(stem_part) > max_stem:
                                stem_part = stem_part[:max_stem].rstrip(" ._") or "f"
                            disambig_name = f"{stem_part}__{att_uid[:8]}{p_safe.suffix}"
                            target_path = ensure_safe_target_path(
                                storage_root, rec_files_rel_dir, disambig_name
                            )
                            candidate_rel = (
                                target_path.resolve().relative_to(storage_root).as_posix()
                            )

                        path_owner[candidate_rel] = att_uid
                        if content_bytes is not None:
                            data = (
                                bytes(content_bytes)
                                if isinstance(content_bytes, (bytes, bytearray))
                                else str(content_bytes).encode("utf-8")
                            )
                            atomic_write_bytes(target_path, data)
                        else:
                            _atomic_copy_file(Path(source_file_path), target_path)

                        local_relpath = candidate_rel
                        file_ext = target_path.suffix.lower() or file_ext
                        file_size = target_path.stat().st_size
                        sha256_val = _sha256_file(target_path)
                        download_status = download_status or "ok"
                        downloaded_at = downloaded_at or _utc_now_iso()
                        stats.files_written += 1
                    else:
                        if provided_local_rel:
                            resolved_local = _resolve_under_root(storage_root, provided_local_rel)
                            if resolved_local is None:
                                raise ValueError(
                                    f"Invalid or traversing local_relpath: {provided_local_rel!r}"
                                )
                            local_relpath = resolved_local.relative_to(storage_root).as_posix()
                            path_owner[local_relpath] = att_uid
                            file_ext = resolved_local.suffix.lower() or file_ext
                            if resolved_local.is_file():
                                if file_size is None:
                                    file_size = resolved_local.stat().st_size
                                if not sha256_val:
                                    sha256_val = _sha256_file(resolved_local)
                                if not download_status:
                                    download_status = "ok"
                            else:
                                if not download_status:
                                    download_status = "missing"
                        else:
                            if not download_status:
                                if error_message or (http_status is not None and http_status >= 400):
                                    download_status = "failed"
                                else:
                                    download_status = "pending"

                        if download_status != "ok":
                            stats.files_failed += 1

                    ever_downloaded_flag = (
                        1
                        if (
                            att.get("ever_downloaded")
                            or download_status == "ok"
                            or canonical_uid != ""
                        )
                        else 0
                    )

                    conn.execute(
                        """
                        INSERT INTO attachments (
                            att_uid, subsystem_code, record_uid, original_filename, local_relpath,
                            file_ext, file_size, sha256, source_url, remote_etag,
                            remote_last_modified, canonical_uid, ever_downloaded,
                            download_status, http_status, error_message, downloaded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(att_uid) DO UPDATE SET
                            subsystem_code = excluded.subsystem_code,
                            record_uid = excluded.record_uid,
                            original_filename = excluded.original_filename,
                            local_relpath = COALESCE(
                                NULLIF(excluded.local_relpath, ''),
                                attachments.local_relpath
                            ),
                            file_ext = COALESCE(NULLIF(excluded.file_ext, ''), attachments.file_ext),
                            file_size = COALESCE(excluded.file_size, attachments.file_size),
                            sha256 = COALESCE(NULLIF(excluded.sha256, ''), attachments.sha256),
                            source_url = excluded.source_url,
                            remote_etag = COALESCE(
                                NULLIF(excluded.remote_etag, ''),
                                attachments.remote_etag
                            ),
                            remote_last_modified = COALESCE(
                                NULLIF(excluded.remote_last_modified, ''),
                                attachments.remote_last_modified
                            ),
                            canonical_uid = COALESCE(
                                NULLIF(excluded.canonical_uid, ''),
                                attachments.canonical_uid
                            ),
                            ever_downloaded = MAX(
                                attachments.ever_downloaded,
                                excluded.ever_downloaded
                            ),
                            download_status = excluded.download_status,
                            http_status = excluded.http_status,
                            error_message = excluded.error_message,
                            downloaded_at = COALESCE(
                                NULLIF(excluded.downloaded_at, ''),
                                attachments.downloaded_at
                            )
                        """,
                        (
                            att_uid,
                            sub.code,
                            record_uid,
                            orig_filename,
                            local_relpath,
                            file_ext,
                            file_size,
                            sha256_val,
                            att_source_url,
                            remote_etag,
                            remote_last_modified,
                            canonical_uid,
                            ever_downloaded_flag,
                            download_status,
                            http_status,
                            error_message,
                            downloaded_at,
                        ),
                    )
                    if canonical_uid and download_status == "ok":
                        conn.execute(
                            "UPDATE canonical_files SET last_seen_at = ? WHERE canonical_uid = ?",
                            (updated_at, canonical_uid),
                        )
                    stats.attachments_upserted += 1

            if run_meta is not None:
                run_id = _opt_str(run_meta.get("run_id")) or f"run_{_utc_now_compact()}"
                started_at = _opt_str(run_meta.get("started_at")) or _utc_now_iso()
                finished_at = _opt_str(run_meta.get("finished_at")) or None
                expected_count = _opt_int(run_meta.get("expected_count"))
                estimated_bytes = int(run_meta.get("estimated_bytes") or 0)
                fetched_records = (
                    int(run_meta["fetched_records"])
                    if run_meta.get("fetched_records") is not None
                    else stats.records_upserted
                )
                downloaded_files = (
                    int(run_meta["downloaded_files"])
                    if run_meta.get("downloaded_files") is not None
                    else stats.files_written
                )
                failed_files = (
                    int(run_meta["failed_files"])
                    if run_meta.get("failed_files") is not None
                    else stats.files_failed
                )
                run_status = _opt_str(run_meta.get("status")) or "completed"
                notes = _opt_str(run_meta.get("notes"))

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
                        run_id,
                        sub.code,
                        started_at,
                        finished_at,
                        expected_count,
                        estimated_bytes,
                        fetched_records,
                        downloaded_files,
                        failed_files,
                        run_status,
                        notes,
                    ),
                )

    return stats


def upsert_part1_records(
    storage_dir: Union[str, Path],
    records: List[Dict[str, Any]],
    run_meta: Optional[Dict[str, Any]] = None,
) -> ImportStats:
    """Convenience wrapper calling upsert_records(..., subsystem_code='part1_bo234')."""
    return upsert_records(
        storage_dir=storage_dir,
        records=records,
        subsystem_code="part1_bo234",
        run_meta=run_meta,
    )


def mark_missing_records_inactive(
    conn_or_storage_root: Union[sqlite3.Connection, Path, str],
    subsystem_code: str,
    seen_record_uids: Sequence[str],
    scope_filter: Optional[str] = None,
    inactive_label: str = "Không còn sử dụng",
) -> int:
    """Mark previously active records missing from live search as is_active=0 without deleting rows."""
    sub = get_subsystem(subsystem_code)
    seen_set = {_opt_str(uid) for uid in seen_record_uids if _opt_str(uid)}
    scope_norm = fold_vietnamese_text(_opt_str(scope_filter)) if scope_filter else ""
    label_clean = _opt_str(inactive_label) or "Không còn sử dụng"
    now_iso = _utc_now_iso()

    def _run_on_conn(conn: sqlite3.Connection) -> int:
        active_rows = conn.execute(
            """
            SELECT record_uid, extra_json
            FROM catalog_records
            WHERE subsystem_code = ? AND is_active = 1
            """,
            (sub.code,),
        ).fetchall()

        to_inactivate: List[Tuple[str, str, str]] = []
        for row in active_rows:
            uid = _opt_str(row["record_uid"])
            if not uid or uid in seen_set:
                continue
            if scope_norm:
                extra_raw = _opt_str(row["extra_json"])
                row_scope = ""
                if extra_raw:
                    try:
                        parsed = json.loads(extra_raw)
                        if isinstance(parsed, dict):
                            row_scope = fold_vietnamese_text(_opt_str(parsed.get("scope")))
                    except ValueError:
                        pass
                if row_scope != scope_norm:
                    continue
            to_inactivate.append((label_clean, now_iso, uid))

        if to_inactivate:
            conn.executemany(
                """
                UPDATE catalog_records
                SET is_active = 0, doc_status = ?, updated_at = ?
                WHERE record_uid = ?
                """,
                to_inactivate,
            )
        return len(to_inactivate)

    if isinstance(conn_or_storage_root, sqlite3.Connection):
        return _run_on_conn(conn_or_storage_root)

    db_path = init_catalog_db(Path(conn_or_storage_root))
    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            return _run_on_conn(conn)


def _fast_fold_text(text: str) -> str:
    if not text:
        return ""
    if text.isascii():
        return " ".join(text.lower().split())
    return fold_vietnamese_text(text)


def upsert_bom_items(
    storage_dir: Union[str, Path],
    items: List[Dict[str, Any]],
    subsystem_code: str = "part1_bo234",
) -> int:
    """Chunked idempotent batch upsert for bom_items inside a single transaction."""
    sub = get_subsystem(subsystem_code)
    ws = _ensure_subsystem_workspace(storage_dir, sub.code)
    db_path = init_catalog_db(ws["root"])

    if not items:
        return 0

    now_iso = _utc_now_iso()
    norm_cache: Dict[str, str] = {}

    def _norm_cached(val: str) -> str:
        if not val:
            return ""
        hit = norm_cache.get(val)
        if hit is not None:
            return hit
        res = normalize_link_key(val)
        if len(norm_cache) < 50000:
            norm_cache[val] = res
        return res

    prepared_rows: List[Tuple[str, ...]] = []
    seen_tuple_counts: Dict[Tuple[str, ...], int] = {}
    for item in items:
        if not isinstance(item, dict):
            raise TypeError(f"Expected dict BOM item, got {type(item).__name__}")
        model = _opt_str(item.get("model") if item.get("model") is not None else item.get("Model"))
        mtr_code = _opt_str(
            item.get("mtr_code") if item.get("mtr_code") is not None else item.get("Passcode")
        )
        part_no = _opt_str(item.get("part_no") if item.get("part_no") is not None else item.get("PartNo"))
        mtr_desc = _opt_str(
            item.get("mtr_desc")
            if item.get("mtr_desc") is not None
            else item.get("PasscodeDescription")
        )
        comp_code = _opt_str(
            item.get("comp_code") if item.get("comp_code") is not None else item.get("CompCode")
        )
        comp_name = _opt_str(
            item.get("comp_name")
            if item.get("comp_name") is not None
            else item.get("CompCodeDescription")
        )
        customer_code = _opt_str(
            item.get("customer_code")
            if item.get("customer_code") is not None
            else item.get("CustomerCode")
        )
        customer_name = _opt_str(
            item.get("customer_name")
            if item.get("customer_name") is not None
            else item.get("CustomerName")
        )
        pm_level = _opt_str(item.get("pm_level") if item.get("pm_level") is not None else item.get("PmCode"))
        updated_at = _opt_str(item.get("updated_at")) or now_iso

        explicit_uid = _opt_str(item.get("bom_uid"))
        if explicit_uid:
            bom_uid = explicit_uid
        else:
            full_tuple = (
                sub.code,
                model,
                mtr_code,
                part_no,
                mtr_desc,
                comp_code,
                comp_name,
                customer_code,
                customer_name,
                pm_level,
            )
            occ = seen_tuple_counts.get(full_tuple, 0) + 1
            seen_tuple_counts[full_tuple] = occ
            uid_parts = full_tuple if occ == 1 else (*full_tuple, f"dup#{occ}")
            uid_payload = "\x1f".join(uid_parts).encode("utf-8")
            bom_uid = hashlib.sha1(uid_payload).hexdigest()

        model_norm = _norm_cached(model)
        mtr_code_norm = _norm_cached(mtr_code)
        part_no_norm = _norm_cached(part_no)
        comp_code_norm = _norm_cached(comp_code)

        search_raw = " ".join(
            p
            for p in (
                model,
                model_norm,
                mtr_code,
                mtr_code_norm,
                part_no,
                part_no_norm,
                mtr_desc,
                comp_code,
                comp_code_norm,
                comp_name,
                customer_code,
                customer_name,
                pm_level,
            )
            if p
        )
        search_text_folded = _fast_fold_text(search_raw)

        prepared_rows.append(
            (
                bom_uid,
                sub.code,
                model,
                model_norm,
                mtr_code,
                mtr_code_norm,
                part_no,
                part_no_norm,
                mtr_desc,
                comp_code,
                comp_code_norm,
                comp_name,
                customer_code,
                customer_name,
                pm_level,
                search_text_folded,
                updated_at,
            )
        )

    upsert_sql = """
        INSERT INTO bom_items (
            bom_uid, subsystem_code, model, model_norm, mtr_code, mtr_code_norm,
            part_no, part_no_norm, mtr_desc, comp_code, comp_code_norm, comp_name,
            customer_code, customer_name, pm_level, search_text_folded, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(bom_uid) DO UPDATE SET
            subsystem_code = excluded.subsystem_code,
            model = excluded.model,
            model_norm = excluded.model_norm,
            mtr_code = excluded.mtr_code,
            mtr_code_norm = excluded.mtr_code_norm,
            part_no = excluded.part_no,
            part_no_norm = excluded.part_no_norm,
            mtr_desc = excluded.mtr_desc,
            comp_code = excluded.comp_code,
            comp_code_norm = excluded.comp_code_norm,
            comp_name = excluded.comp_name,
            customer_code = excluded.customer_code,
            customer_name = excluded.customer_name,
            pm_level = excluded.pm_level,
            search_text_folded = excluded.search_text_folded,
            updated_at = excluded.updated_at
    """

    chunk_size = 5000
    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            for start in range(0, len(prepared_rows), chunk_size):
                conn.executemany(upsert_sql, prepared_rows[start : start + chunk_size])

    return len(prepared_rows)


def upsert_equipment_items(
    storage_dir: Union[str, Path],
    items: List[Dict[str, Any]],
    subsystem_code: str = "part1_bo234",
) -> int:
    """Chunked idempotent batch upsert for equipment_items inside a single transaction."""
    sub = get_subsystem(subsystem_code)
    ws = _ensure_subsystem_workspace(storage_dir, sub.code)
    db_path = init_catalog_db(ws["root"])

    if not items:
        return 0

    now_iso = _utc_now_iso()
    norm_cache: Dict[str, str] = {}

    def _norm_cached(val: str) -> str:
        if not val:
            return ""
        hit = norm_cache.get(val)
        if hit is not None:
            return hit
        res = normalize_link_key(val)
        if len(norm_cache) < 50000:
            norm_cache[val] = res
        return res

    prepared_rows: List[Tuple[str, ...]] = []
    for item in items:
        if not isinstance(item, dict):
            raise TypeError(f"Expected dict equipment item, got {type(item).__name__}")
        equip_id = _opt_str(item.get("equip_id"))
        process_code = _opt_str(item.get("process_code"))
        process_name = _opt_str(item.get("process_name"))
        device_name = _opt_str(item.get("device_name"))
        device_code = _opt_str(item.get("device_code"))
        note = _opt_str(item.get("note"))
        quantity = _opt_str(item.get("quantity"))
        updated_at = _opt_str(item.get("updated_at")) or now_iso

        explicit_uid = _opt_str(item.get("equip_uid"))
        if explicit_uid:
            equip_uid = explicit_uid
        else:
            uid_payload = "\x1f".join(
                (sub.code, equip_id, process_code, device_code, device_name)
            ).encode("utf-8")
            equip_uid = hashlib.sha1(uid_payload).hexdigest()

        process_code_norm = _norm_cached(process_code)
        device_code_norm = _norm_cached(device_code)

        search_raw = " ".join(
            p
            for p in (
                equip_id,
                process_code,
                process_code_norm,
                process_name,
                device_name,
                device_code,
                device_code_norm,
                note,
                quantity,
            )
            if p
        )
        search_text_folded = _fast_fold_text(search_raw)

        prepared_rows.append(
            (
                equip_uid,
                sub.code,
                equip_id,
                process_code,
                process_code_norm,
                process_name,
                device_name,
                device_code,
                device_code_norm,
                note,
                quantity,
                search_text_folded,
                updated_at,
            )
        )

    upsert_sql = """
        INSERT INTO equipment_items (
            equip_uid, subsystem_code, equip_id, process_code, process_code_norm,
            process_name, device_name, device_code, device_code_norm, note,
            quantity, search_text_folded, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(equip_uid) DO UPDATE SET
            subsystem_code = excluded.subsystem_code,
            equip_id = excluded.equip_id,
            process_code = excluded.process_code,
            process_code_norm = excluded.process_code_norm,
            process_name = excluded.process_name,
            device_name = excluded.device_name,
            device_code = excluded.device_code,
            device_code_norm = excluded.device_code_norm,
            note = excluded.note,
            quantity = excluded.quantity,
            search_text_folded = excluded.search_text_folded,
            updated_at = excluded.updated_at
    """

    chunk_size = 5000
    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            for start in range(0, len(prepared_rows), chunk_size):
                conn.executemany(upsert_sql, prepared_rows[start : start + chunk_size])

    return len(prepared_rows)


def import_manifest_json(
    storage_dir: Union[str, Path],
    manifest_path: Union[str, Path],
    subsystem_code: str = "part1_bo234",
) -> ImportStats:
    """Import records (and optional run_meta) from a UTF-8 JSON manifest file."""
    get_subsystem(subsystem_code)
    path = Path(manifest_path)
    with path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)

    run_meta: Optional[Dict[str, Any]] = None
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        if payload.get("subsystem_code") is not None:
            get_subsystem(str(payload["subsystem_code"]))
        records = payload.get("records")
        if records is None:
            raise ValueError("Manifest dict must contain a 'records' list")
        if not isinstance(records, list):
            raise TypeError("'records' in manifest must be a list")
        raw_meta = payload.get("run_meta")
        if raw_meta is not None:
            if not isinstance(raw_meta, dict):
                raise TypeError("'run_meta' in manifest must be a dict")
            run_meta = raw_meta
    else:
        raise TypeError(f"Unsupported manifest JSON root type: {type(payload).__name__}")

    return upsert_records(
        storage_dir=storage_dir,
        records=records,
        subsystem_code=subsystem_code,
        run_meta=run_meta,
    )


# ---------------------------------------------------------------------------
# CSV / XLSX / Reconciliation Exporter
# ---------------------------------------------------------------------------


def _write_csv_atomic(
    target_path: Path, headers: Sequence[str], rows: Sequence[Sequence[Any]]
) -> None:
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = Path(f"{target}.part")
    try:
        with part_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow([_sanitize_export_text(h) for h in headers])
            for row in rows:
                writer.writerow(
                    [
                        ""
                        if v is None
                        else (
                            v
                            if isinstance(v, (int, float)) and not isinstance(v, bool)
                            else _sanitize_export_text(v)
                        )
                        for v in row
                    ]
                )
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(part_path, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise


def _style_worksheet(ws: Any, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws.freeze_panes = "A2"
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for col_idx, header_text in enumerate(headers, start=1):
        max_len = len(str(header_text or ""))
        for row in rows[:200]:
            if col_idx - 1 < len(row) and row[col_idx - 1] is not None:
                val_str = str(row[col_idx - 1])
                first_line = val_str.splitlines()[0] if val_str else ""
                if len(first_line) > max_len:
                    max_len = len(first_line)
        width = max(12, min(60, max_len + 3))
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _save_workbook_atomic(wb: openpyxl.Workbook, target_path: Path) -> None:
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = Path(f"{target}.part")
    try:
        wb.save(str(part_path))
        os.replace(part_path, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise


def _export_streaming_table(
    cursor: sqlite3.Cursor,
    headers: Sequence[str],
    csv_path: Path,
    xlsx_path: Path,
    sheet_title: str,
) -> int:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_part = Path(f"{csv_path}.part")
    xlsx_part = Path(f"{xlsx_path}.part")
    wb = openpyxl.Workbook(write_only=True)
    row_count = 0
    try:
        ws = wb.create_sheet(title=sheet_title)
        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        header_cells = []
        for h in headers:
            cell = WriteOnlyCell(ws, value=_cap_excel_cell(h))
            cell.fill = header_fill
            cell.font = header_font
            header_cells.append(cell)
        ws.append(header_cells)

        with csv_part.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow([_sanitize_export_text(h) for h in headers])
            while True:
                batch = cursor.fetchmany(5000)
                if not batch:
                    break
                for db_row in batch:
                    row_vals = [db_row[col] for col in headers]
                    writer.writerow(
                        [
                            ""
                            if v is None
                            else (
                                v
                                if isinstance(v, (int, float)) and not isinstance(v, bool)
                                else _sanitize_export_text(v)
                            )
                            for v in row_vals
                        ]
                    )
                    ws.append([_cap_excel_cell(v) for v in row_vals])
                    row_count += 1
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass

        wb.save(str(xlsx_part))
        os.replace(csv_part, csv_path)
        os.replace(xlsx_part, xlsx_path)
    except Exception:
        for p in (csv_part, xlsx_part):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        raise
    finally:
        wb.close()

    return row_count


def export_part1_outputs(storage_dir: Union[str, Path]) -> ExportResult:
    """Export Part 1 summary CSV/XLSX, BOM CSV/XLSX, Equipment CSV/XLSX, and reconciliation CSV."""
    ws_paths = ensure_part1_workspace(storage_dir)
    db_path = init_catalog_db(ws_paths["root"])
    storage_root = ws_paths["root"].resolve()
    exports_dir = ws_paths["exports"].resolve()

    bom_csv_path = exports_dir / "part1_bom_list.csv"
    bom_xlsx_path = exports_dir / "part1_bom_list.xlsx"
    equip_csv_path = exports_dir / "part1_equipment_list.csv"
    equip_xlsx_path = exports_dir / "part1_equipment_list.xlsx"

    with contextlib.closing(_connect_db(db_path)) as conn:
        record_rows = conn.execute(
            """
            SELECT * FROM catalog_records
            WHERE subsystem_code = 'part1_bo234'
            ORDER BY item_code, manage_no, doc_no, record_uid
            """
        ).fetchall()

        attachment_rows = conn.execute(
            """
            SELECT a.*, r.item_code, r.manage_no, r.doc_no, r.title
            FROM attachments a
            JOIN catalog_records r ON r.record_uid = a.record_uid
            WHERE a.subsystem_code = 'part1_bo234'
            ORDER BY a.record_uid, a.att_uid
            """
        ).fetchall()

        cross_link_rows = conn.execute(
            """
            SELECT c.link_id, c.subsystem_code, c.record_uid,
                   r.item_code, r.manage_no, r.doc_no,
                   c.link_type, c.link_key_norm, c.link_key_raw, c.target_hint
            FROM cross_links c
            JOIN catalog_records r ON r.record_uid = c.record_uid
            WHERE c.subsystem_code = 'part1_bo234'
            ORDER BY c.record_uid, c.link_type, c.link_key_norm
            """
        ).fetchall()

        crawl_run_rows = conn.execute(
            """
            SELECT * FROM crawl_runs
            WHERE subsystem_code = 'part1_bo234'
            ORDER BY started_at, run_id
            """
        ).fetchall()

        bom_cursor = conn.execute(
            """
            SELECT bom_uid, subsystem_code, model, model_norm, mtr_code, mtr_code_norm,
                   part_no, part_no_norm, mtr_desc, comp_code, comp_code_norm, comp_name,
                   customer_code, customer_name, pm_level, updated_at
            FROM bom_items
            WHERE subsystem_code = 'part1_bo234'
            ORDER BY model_norm, mtr_code_norm, comp_code_norm, bom_uid
            """
        )
        bom_count = _export_streaming_table(
            bom_cursor, BOM_EXPORT_COLUMNS, bom_csv_path, bom_xlsx_path, "BOM"
        )

        equip_cursor = conn.execute(
            """
            SELECT equip_uid, subsystem_code, equip_id, process_code, process_code_norm,
                   process_name, device_name, device_code, device_code_norm, note,
                   quantity, updated_at
            FROM equipment_items
            WHERE subsystem_code = 'part1_bo234'
            ORDER BY process_code_norm, device_code_norm, equip_id, equip_uid
            """
        )
        equipment_count = _export_streaming_table(
            equip_cursor,
            EQUIPMENT_EXPORT_COLUMNS,
            equip_csv_path,
            equip_xlsx_path,
            "Equipment",
        )

        shared_ref_rows = conn.execute(
            """
            SELECT canonical_uid, COUNT(*) AS cnt
            FROM attachments
            WHERE canonical_uid != ''
            GROUP BY canonical_uid
            """
        ).fetchall()
        shared_ref_counts = {r["canonical_uid"]: int(r["cnt"]) for r in shared_ref_rows}
        canonical_files_total = int(
            conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0]
        )

    # Build per-attachment resolved info
    atts_by_record: Dict[str, List[Dict[str, Any]]] = {}
    enriched_atts: List[Dict[str, Any]] = []
    for row in attachment_rows:
        local_rel = _opt_str(row["local_relpath"])
        resolved_abs = _resolve_under_root(storage_root, local_rel)
        file_exists = bool(resolved_abs is not None and resolved_abs.is_file())
        abs_str = str(resolved_abs) if resolved_abs is not None else ""
        rel_export = _rel_from_exports(resolved_abs, exports_dir) if resolved_abs is not None else ""
        cuid = _opt_str(row["canonical_uid"])
        ref_cnt = shared_ref_counts.get(cuid, 1 if file_exists else 0) if cuid else (1 if file_exists else 0)
        item = {
            "att_uid": row["att_uid"],
            "subsystem_code": row["subsystem_code"],
            "record_uid": row["record_uid"],
            "item_code": _opt_str(row["item_code"]),
            "manage_no": _opt_str(row["manage_no"]),
            "doc_no": _opt_str(row["doc_no"]),
            "title": _opt_str(row["title"]),
            "original_filename": _opt_str(row["original_filename"]),
            "local_relpath": local_rel,
            "abs_path": abs_str,
            "resolved_abs": resolved_abs,
            "rel_from_exports": rel_export,
            "file_exists": file_exists,
            "file_ext": _opt_str(row["file_ext"]),
            "file_size": row["file_size"],
            "sha256": _opt_str(row["sha256"]),
            "source_url": _opt_str(row["source_url"]),
            "download_status": _opt_str(row["download_status"]),
            "http_status": row["http_status"],
            "error_message": _opt_str(row["error_message"]),
            "downloaded_at": _opt_str(row["downloaded_at"]),
            "canonical_uid": cuid,
            "shared_ref_count": ref_cnt,
        }
        enriched_atts.append(item)
        atts_by_record.setdefault(row["record_uid"], []).append(item)

    # Group cross-link keys per record
    links_by_record: Dict[str, List[str]] = {}
    for cl in cross_link_rows:
        norm = _opt_str(cl["link_key_norm"])
        if norm:
            bucket = links_by_record.setdefault(cl["record_uid"], [])
            if norm not in bucket:
                bucket.append(norm)

    # Build Records rows & hyperlinks
    records_data_rows: List[List[Any]] = []
    record_hyperlinks: List[Dict[int, str]] = []  # col_idx (0-based) -> relative target

    for rec in record_rows:
        rec_uid = rec["record_uid"]
        rec_atts = atts_by_record.get(rec_uid, [])
        att_count = len(rec_atts)
        att_ok_count = sum(
            1 for a in rec_atts if a["download_status"] == "ok" and a["file_exists"]
        )
        att_failed_count = att_count - att_ok_count

        primary_att: Optional[Dict[str, Any]] = None
        for a in rec_atts:
            if a["download_status"] == "ok" and a["local_relpath"]:
                primary_att = a
                break
        if primary_att is None:
            for a in rec_atts:
                if a["local_relpath"]:
                    primary_att = a
                    break

        primary_rel = primary_att["local_relpath"] if primary_att else ""
        primary_abs = primary_att["abs_path"] if primary_att else ""
        primary_export_rel = primary_att["rel_from_exports"] if primary_att else ""

        all_local_rels = "; ".join(a["local_relpath"] for a in rec_atts if a["local_relpath"])
        all_abs = "; ".join(a["abs_path"] for a in rec_atts if a["abs_path"])
        cross_link_keys = "; ".join(links_by_record.get(rec_uid, []))

        raw_rel = _opt_str(rec["raw_page_relpath"])
        raw_abs = _resolve_under_root(storage_root, raw_rel)
        raw_export_rel = _rel_from_exports(raw_abs, exports_dir) if raw_abs is not None else ""

        row_vals = [
            rec_uid,
            _opt_str(rec["subsystem_code"]),
            _opt_str(rec["item_code"]),
            _opt_str(rec["manage_no"]),
            _opt_str(rec["doc_no"]),
            _opt_str(rec["title"]),
            _opt_str(rec["spec_summary"]),
            _opt_str(rec["department"]),
            _opt_str(rec["status"]),
            _opt_str(rec["issue_date"]),
            _opt_str(rec["source_url"]),
            raw_rel,
            att_count,
            att_ok_count,
            att_failed_count,
            primary_rel,
            primary_abs,
            all_local_rels,
            all_abs,
            cross_link_keys,
            _opt_str(rec["updated_at"]),
        ]
        records_data_rows.append(row_vals)

        hl_map: Dict[int, str] = {}
        if primary_export_rel:
            hl_map[15] = primary_export_rel  # primary_local_relpath
        if raw_export_rel:
            hl_map[11] = raw_export_rel  # raw_page_relpath
        record_hyperlinks.append(hl_map)

    # Build Attachments rows & hyperlinks
    att_data_rows: List[List[Any]] = []
    att_hyperlinks: List[Dict[int, str]] = []
    for a in enriched_atts:
        att_data_rows.append(
            [
                a["att_uid"],
                a["record_uid"],
                a["item_code"],
                a["manage_no"],
                a["doc_no"],
                a["title"],
                a["original_filename"],
                a["local_relpath"],
                a["abs_path"],
                a["file_ext"],
                a["file_size"] if a["file_size"] is not None else "",
                a["sha256"],
                a["source_url"],
                a["download_status"],
                a["http_status"] if a["http_status"] is not None else "",
                a["error_message"],
                a["downloaded_at"],
                a["canonical_uid"],
                a["shared_ref_count"],
            ]
        )
        hl_map = {}
        if a["rel_from_exports"]:
            hl_map[7] = a["rel_from_exports"]  # local_relpath
        att_hyperlinks.append(hl_map)

    # Build Reconciliation rows (used for both reconciliation_report.csv and XLSX Reconciliation sheet)
    downloaded_ok_total = sum(
        1 for a in enriched_atts if a["download_status"] == "ok" and a["file_exists"]
    )
    failed_total = sum(1 for a in enriched_atts if a["download_status"] != "ok")
    missing_on_disk_total = sum(
        1 for a in enriched_atts if a["download_status"] == "ok" and not a["file_exists"]
    )

    latest_run = crawl_run_rows[-1] if crawl_run_rows else None
    summary_expected = (
        latest_run["expected_count"]
        if latest_run is not None and latest_run["expected_count"] is not None
        else ""
    )
    summary_est_bytes = (
        latest_run["estimated_bytes"]
        if latest_run is not None and latest_run["estimated_bytes"] is not None
        else 0
    )
    summary_status = (
        "ok" if (failed_total == 0 and missing_on_disk_total == 0) else "attention_needed"
    )

    vault_summary = _compute_vault_summary_for_atts(
        storage_root, enriched_atts, canonical_files_count=canonical_files_total
    )

    recon_rows: List[List[Any]] = [
        [
            "SUMMARY",
            "",
            "part1_bo234",
            summary_status,
            summary_expected,
            summary_est_bytes,
            len(record_rows),
            downloaded_ok_total,
            failed_total,
            missing_on_disk_total,
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "BOM_SUMMARY",
            "",
            "part1_bo234",
            "ok",
            "",
            0,
            bom_count,
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "EQUIPMENT_SUMMARY",
            "",
            "part1_bo234",
            "ok",
            "",
            0,
            equipment_count,
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "VAULT_SUMMARY",
            "",
            "part1_bo234",
            "ok" if missing_on_disk_total == 0 else "attention_needed",
            "",
            vault_summary["physical_vault_bytes"],
            vault_summary["canonical_files_count"],
            downloaded_ok_total,
            "",
            missing_on_disk_total,
            "",
            "",
            "",
            "",
            "",
            (
                f"canonical_files_count={vault_summary['canonical_files_count']}; "
                f"logical_attachment_bytes={vault_summary['logical_attachment_bytes']}; "
                f"physical_vault_bytes={vault_summary['physical_vault_bytes']}; "
                f"saved_bytes={vault_summary['saved_bytes']}"
            ),
        ],
    ]

    for run_row in crawl_run_rows:
        recon_rows.append(
            [
                "RUN",
                _opt_str(run_row["run_id"]),
                _opt_str(run_row["subsystem_code"]),
                _opt_str(run_row["status"]),
                run_row["expected_count"] if run_row["expected_count"] is not None else "",
                run_row["estimated_bytes"] if run_row["estimated_bytes"] is not None else 0,
                run_row["fetched_records"] if run_row["fetched_records"] is not None else 0,
                run_row["downloaded_files"] if run_row["downloaded_files"] is not None else 0,
                run_row["failed_files"] if run_row["failed_files"] is not None else 0,
                "",
                "",
                "",
                "",
                "",
                "",
                _opt_str(run_row["notes"]),
            ]
        )

    for a in enriched_atts:
        if a["download_status"] != "ok" or not a["file_exists"]:
            err_status = (
                "missing_on_disk"
                if (a["download_status"] == "ok" and not a["file_exists"])
                else a["download_status"]
            )
            err_msg = a["error_message"] or (
                "File missing on disk"
                if (a["download_status"] == "ok" and not a["file_exists"])
                else ""
            )
            recon_rows.append(
                [
                    "ERROR_ITEM",
                    "",
                    a["subsystem_code"],
                    err_status,
                    "",
                    "",
                    "",
                    "",
                    "",
                    1 if (a["download_status"] == "ok" and not a["file_exists"]) else 0,
                    a["record_uid"],
                    a["att_uid"],
                    a["original_filename"],
                    a["local_relpath"],
                    a["http_status"] if a["http_status"] is not None else "",
                    err_msg,
                ]
            )

    # Build CrossLinks rows
    cross_link_data_rows: List[List[Any]] = [
        [
            cl["link_id"],
            _opt_str(cl["subsystem_code"]),
            _opt_str(cl["record_uid"]),
            _opt_str(cl["item_code"]),
            _opt_str(cl["manage_no"]),
            _opt_str(cl["doc_no"]),
            _opt_str(cl["link_type"]),
            _opt_str(cl["link_key_norm"]),
            _opt_str(cl["link_key_raw"]),
            _opt_str(cl["target_hint"]),
        ]
        for cl in cross_link_rows
    ]

    # Write CSV files atomically (utf-8-sig)
    csv_path = exports_dir / "part1_bo234_summary.csv"
    recon_csv_path = exports_dir / "reconciliation_report.csv"
    xlsx_path = exports_dir / "part1_bo234_summary.xlsx"

    _write_csv_atomic(csv_path, RECORDS_EXPORT_COLUMNS, records_data_rows)
    _write_csv_atomic(recon_csv_path, RECONCILIATION_COLUMNS, recon_rows)

    # Build 4-sheet XLSX workbook
    wb = openpyxl.Workbook()
    try:
        hyperlink_font = Font(color="0563C1", underline="single")

        def _populate_sheet(
            ws: Any,
            headers: Sequence[str],
            rows: Sequence[Sequence[Any]],
            hyperlinks: Optional[Sequence[Dict[int, str]]] = None,
        ) -> None:
            ws.append([_cap_excel_cell(h) for h in headers])
            capped_rows: List[List[Any]] = []
            for r_idx, raw_row in enumerate(rows):
                capped = [_cap_excel_cell(v) for v in raw_row]
                capped_rows.append(capped)
                ws.append(capped)
                if hyperlinks and r_idx < len(hyperlinks):
                    hl_map = hyperlinks[r_idx]
                    excel_row = r_idx + 2
                    for col_zero_idx, rel_target in hl_map.items():
                        if rel_target:
                            cell = ws.cell(row=excel_row, column=col_zero_idx + 1)
                            cell.hyperlink = rel_target
                            cell.font = hyperlink_font
            _style_worksheet(ws, headers, capped_rows)

        ws_records = wb.active
        ws_records.title = "Records"
        _populate_sheet(ws_records, RECORDS_EXPORT_COLUMNS, records_data_rows, record_hyperlinks)

        ws_attachments = wb.create_sheet(title="Attachments")
        _populate_sheet(ws_attachments, ATTACHMENTS_EXPORT_COLUMNS, att_data_rows, att_hyperlinks)

        ws_recon = wb.create_sheet(title="Reconciliation")
        _populate_sheet(ws_recon, RECONCILIATION_COLUMNS, recon_rows)

        ws_cross = wb.create_sheet(title="CrossLinks")
        _populate_sheet(ws_cross, CROSS_LINKS_EXPORT_COLUMNS, cross_link_data_rows)

        _save_workbook_atomic(wb, xlsx_path)
    finally:
        wb.close()

    return ExportResult(
        csv_path=csv_path,
        xlsx_path=xlsx_path,
        reconciliation_csv_path=recon_csv_path,
        record_count=len(record_rows),
        attachment_count=len(enriched_atts),
        cross_link_count=len(cross_link_rows),
        bom_csv_path=bom_csv_path,
        bom_xlsx_path=bom_xlsx_path,
        bom_count=bom_count,
        equipment_csv_path=equip_csv_path,
        equipment_xlsx_path=equip_xlsx_path,
        equipment_count=equipment_count,
        canonical_files_count=vault_summary["canonical_files_count"],
        logical_attachment_bytes=vault_summary["logical_attachment_bytes"],
        physical_vault_bytes=vault_summary["physical_vault_bytes"],
        saved_bytes=vault_summary["saved_bytes"],
    )


def _ledger_category_folder(rel_posix: str) -> str:
    if not rel_posix:
        return ""
    parts = Path(rel_posix).parts
    if len(parts) >= 3 and parts[0] == SHARED_FILES_DIRNAME:
        return parts[1]
    if len(parts) >= 2:
        return parts[-2]
    return ""


def _sanitize_ledger_csv_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, (int, float)):
        return value
    text = _sanitize_export_text(value)
    if text and text.lstrip()[:1] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


def get_downloaded_files_ledger(storage_root: Union[Path, str]) -> List[Dict[str, Any]]:
    """Return persistent downloaded-files ledger rows with live on_disk_now status."""
    root = Path(storage_root).resolve()
    db_path = get_catalog_db_path(root)
    if not db_path.is_file():
        return []

    ledger: List[Dict[str, Any]] = []
    with contextlib.closing(_connect_db(db_path)) as conn:
        has_canon_tbl = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='canonical_files'"
            ).fetchone()
        )
        att_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
        }
        has_att_cuid = "canonical_uid" in att_cols
        has_att_ever = "ever_downloaded" in att_cols

        if has_canon_tbl:
            cf_cols = {
                r["name"]
                for r in conn.execute("PRAGMA table_info(canonical_files)").fetchall()
            }
            has_cf_ever = "ever_downloaded" in cf_cols
            has_cf_seen = "last_seen_at" in cf_cols
            where_clause = "WHERE cf.ever_downloaded = 1" if has_cf_ever else ""
            seen_expr = (
                "COALESCE(NULLIF(cf.last_seen_at, ''), cf.updated_at)"
                if has_cf_seen
                else "cf.updated_at"
            )
            ever_expr = "cf.ever_downloaded" if has_cf_ever else "1"

            if has_att_cuid:
                rows = conn.execute(
                    f"""
                    SELECT cf.canonical_uid, cf.canonical_relpath, cf.sha256, cf.size_bytes,
                           cf.primary_url, cf.updated_at AS first_downloaded_at,
                           {seen_expr} AS last_seen_at,
                           {ever_expr} AS ever_downloaded,
                           COUNT(DISTINCT a.record_uid) AS linked_records_count
                    FROM canonical_files cf
                    LEFT JOIN attachments a ON a.canonical_uid = cf.canonical_uid
                    {where_clause}
                    GROUP BY cf.canonical_uid
                    ORDER BY cf.canonical_relpath, cf.canonical_uid
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT cf.canonical_uid, cf.canonical_relpath, cf.sha256, cf.size_bytes,
                           cf.primary_url, cf.updated_at AS first_downloaded_at,
                           {seen_expr} AS last_seen_at,
                           {ever_expr} AS ever_downloaded,
                           0 AS linked_records_count
                    FROM canonical_files cf
                    {where_clause}
                    ORDER BY cf.canonical_relpath, cf.canonical_uid
                    """
                ).fetchall()

            for r in rows:
                rel_posix = _opt_str(r["canonical_relpath"]).replace("\\", "/")
                resolved = _resolve_under_root(root, rel_posix)
                on_disk_now = bool(resolved is not None and resolved.is_file())
                ledger.append(
                    {
                        "canonical_uid": _opt_str(r["canonical_uid"]),
                        "file_name": Path(rel_posix).name if rel_posix else "",
                        "category_folder": _ledger_category_folder(rel_posix),
                        "relative_path": rel_posix,
                        "size_bytes": int(r["size_bytes"] or 0),
                        "sha256": _opt_str(r["sha256"]).lower(),
                        "first_downloaded_at": _opt_str(r["first_downloaded_at"]),
                        "last_seen_at": _opt_str(r["last_seen_at"]),
                        "on_disk_now": on_disk_now,
                        "ever_downloaded": int(r["ever_downloaded"] or 1),
                        "linked_records_count": int(r["linked_records_count"] or 0),
                        "primary_url": _opt_str(r["primary_url"]),
                    }
                )

        # Also include any legacy ever_downloaded/'ok' attachments not yet linked to canonical_files
        cond_cuid = "(a.canonical_uid = '' OR a.canonical_uid IS NULL)" if has_att_cuid else "1=1"
        cond_ever = (
            "(a.ever_downloaded = 1 OR a.download_status = 'ok')"
            if has_att_ever
            else "a.download_status = 'ok'"
        )
        legacy_rows = conn.execute(
            f"""
            SELECT a.att_uid, a.record_uid, a.original_filename, a.local_relpath,
                   a.file_size, a.sha256, a.source_url, a.downloaded_at
            FROM attachments a
            WHERE {cond_cuid} AND {cond_ever}
            ORDER BY a.local_relpath, a.att_uid
            """
        ).fetchall()

    legacy_buckets: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for lr in legacy_rows:
        rel_posix = _opt_str(lr["local_relpath"]).replace("\\", "/")
        sha_val = _opt_str(lr["sha256"]).lower()
        key = (rel_posix, sha_val) if (rel_posix or sha_val) else ("att", _opt_str(lr["att_uid"]))
        size_val = int(lr["file_size"] or 0)
        dl_at = _opt_str(lr["downloaded_at"])
        bucket = legacy_buckets.get(key)
        if bucket is None:
            cuid = make_canonical_uid(sha_val, size_val, fallback_url=_opt_str(lr["source_url"]) or rel_posix)
            bucket = {
                "canonical_uid": cuid,
                "relative_path": rel_posix,
                "file_name": Path(rel_posix).name if rel_posix else _opt_str(lr["original_filename"]),
                "category_folder": _ledger_category_folder(rel_posix),
                "size_bytes": size_val,
                "sha256": sha_val,
                "first_downloaded_at": dl_at,
                "last_seen_at": dl_at,
                "primary_url": _opt_str(lr["source_url"]),
                "record_uids": {_opt_str(lr["record_uid"])} if _opt_str(lr["record_uid"]) else set(),
            }
            legacy_buckets[key] = bucket
        else:
            if _opt_str(lr["record_uid"]):
                bucket["record_uids"].add(_opt_str(lr["record_uid"]))
            if dl_at and (not bucket["first_downloaded_at"] or dl_at < bucket["first_downloaded_at"]):
                bucket["first_downloaded_at"] = dl_at
            if dl_at and dl_at > bucket["last_seen_at"]:
                bucket["last_seen_at"] = dl_at
            if not bucket["primary_url"] and _opt_str(lr["source_url"]):
                bucket["primary_url"] = _opt_str(lr["source_url"])

    for bucket in legacy_buckets.values():
        rel_posix = bucket["relative_path"]
        resolved = _resolve_under_root(root, rel_posix)
        on_disk_now = bool(resolved is not None and resolved.is_file())
        ledger.append(
            {
                "canonical_uid": bucket["canonical_uid"],
                "file_name": bucket["file_name"],
                "category_folder": bucket["category_folder"],
                "relative_path": rel_posix,
                "size_bytes": bucket["size_bytes"],
                "sha256": bucket["sha256"],
                "first_downloaded_at": bucket["first_downloaded_at"],
                "last_seen_at": bucket["last_seen_at"],
                "on_disk_now": on_disk_now,
                "ever_downloaded": 1,
                "linked_records_count": len(bucket["record_uids"]),
                "primary_url": bucket["primary_url"],
            }
        )

    ledger.sort(key=lambda r: (r["category_folder"], r["file_name"], r["canonical_uid"]))
    return ledger


def export_downloaded_files_ledger(
    storage_root: Union[Path, str],
    out_csv_path: Optional[Union[Path, str]] = None,
) -> Path:
    """Atomically export downloaded_files_ledger.csv (utf-8-sig, formula-injection sanitized)."""
    root = Path(storage_root).resolve()
    target = (
        Path(out_csv_path)
        if out_csv_path is not None
        else (root / "exports_all" / "downloaded_files_ledger.csv")
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    part_path = Path(f"{target}.part")

    rows = get_downloaded_files_ledger(root)
    try:
        with part_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(DOWNLOADED_FILES_LEDGER_COLUMNS)
            for item in rows:
                writer.writerow(
                    [_sanitize_ledger_csv_cell(item.get(col)) for col in DOWNLOADED_FILES_LEDGER_COLUMNS]
                )
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(part_path, target)
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise

    return target


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_stdio()
    cfg = load_config()

    parser = argparse.ArgumentParser(
        description="Intramart Part 1 (Bộ 2.3.4 điểm) offline catalog importer & exporter"
    )
    parser.add_argument(
        "--storage-dir",
        default=cfg.storage_dir,
        help=f"Target storage directory (default from config: {cfg.storage_dir})",
    )
    parser.add_argument(
        "--init-only",
        action="store_true",
        help="Initialize Part 1 workspace folders and SQLite catalog schema only",
    )
    parser.add_argument(
        "--manifest",
        default="",
        help="Path to JSON manifest file to import into catalog_index.sqlite",
    )
    parser.add_argument(
        "--subsystem",
        default="part1_bo234",
        help="Target subsystem code for --manifest import (default: part1_bo234)",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Export CSV, XLSX, and reconciliation report from existing SQLite catalog",
    )
    parser.add_argument(
        "--migrate-canonical-vault",
        action="store_true",
        help="Deduplicate existing attachments into shared_files/ canonical single-copy vault",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate --migrate-canonical-vault without modifying files or SQLite",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)
    storage_dir = Path(args.storage_dir)

    if args.migrate_canonical_vault:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            stream=sys.stderr,
        )
        mig_res = migrate_to_canonical_vault(storage_dir, dry_run=args.dry_run)
        print(
            json.dumps(
                {
                    "action": "migrate_canonical_vault",
                    "storage_dir": str(storage_dir),
                    "db_path": str(get_catalog_db_path(storage_dir)),
                    "migration": mig_res,
                },
                ensure_ascii=False,
            )
        )
        return 0

    ws = ensure_part1_workspace(storage_dir)
    db_path = init_catalog_db(ws["root"])

    if args.init_only:
        print(
            json.dumps(
                {
                    "action": "init_only",
                    "storage_dir": str(ws["root"]),
                    "db_path": str(db_path),
                },
                ensure_ascii=False,
            )
        )
        return 0

    import_stats: Optional[ImportStats] = None
    if args.manifest:
        import_stats = import_manifest_json(
            storage_dir=ws["root"],
            manifest_path=Path(args.manifest),
            subsystem_code=args.subsystem,
        )

    export_res: Optional[ExportResult] = None
    if args.export_only or not args.manifest or args.subsystem == "part1_bo234":
        export_res = export_part1_outputs(ws["root"])

    summary: Dict[str, Any] = {
        "storage_dir": str(ws["root"]),
        "db_path": str(db_path),
    }
    if import_stats is not None:
        summary["import"] = {
            "records_upserted": import_stats.records_upserted,
            "attachments_upserted": import_stats.attachments_upserted,
            "files_written": import_stats.files_written,
            "files_failed": import_stats.files_failed,
            "cross_links_written": import_stats.cross_links_written,
        }
    if export_res is not None:
        summary["export"] = {
            "csv_path": str(export_res.csv_path),
            "xlsx_path": str(export_res.xlsx_path),
            "reconciliation_csv_path": str(export_res.reconciliation_csv_path),
            "record_count": export_res.record_count,
            "attachment_count": export_res.attachment_count,
            "cross_link_count": export_res.cross_link_count,
            "bom_csv_path": str(export_res.bom_csv_path) if export_res.bom_csv_path else "",
            "bom_xlsx_path": str(export_res.bom_xlsx_path) if export_res.bom_xlsx_path else "",
            "bom_count": export_res.bom_count,
            "equipment_csv_path": (
                str(export_res.equipment_csv_path) if export_res.equipment_csv_path else ""
            ),
            "equipment_xlsx_path": (
                str(export_res.equipment_xlsx_path) if export_res.equipment_xlsx_path else ""
            ),
            "equipment_count": export_res.equipment_count,
        }

    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
