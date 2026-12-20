"""Shared utilities for the Intramart Part 1 (Bộ 2.3.4 điểm) offline pipeline & lookup app.

Pure stdlib + requests module (no live HTTP calls at import time, no hardcoded secrets).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union
from urllib.parse import unquote, urlparse

import requests

# ---------------------------------------------------------------------------
# Constants & Subsystem Registry
# ---------------------------------------------------------------------------

DEFAULT_DATA_DIR = Path(r"D:\Intramart_TaiLieuChiThiSX")
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config_local.json"

EXCLUDED_SUBSYSTEM_KEYWORDS: Tuple[str, ...] = (
    "tra cuu bien ban giao duc",
    "bien ban giao duc",
)

WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

APP_CONFIG_FIELDS: Tuple[str, ...] = (
    "storage_dir",
    "read_dir",
    "crawl_delay_sec",
    "last_search_query",
    "updated_at",
)

SHARED_FILES_DIRNAME = "shared_files"
VAULT_GROUP_FALLBACK = "TaiLieuKhac"


@dataclass(frozen=True)
class SubsystemDef:
    id: int
    code: str
    name: str
    folder_name: str
    enabled: bool


SUBSYSTEMS: Dict[str, SubsystemDef] = {
    "part1_bo234": SubsystemDef(
        id=1,
        code="part1_bo234",
        name="Bộ 2.3.4 điểm",
        folder_name="01_Bo_2_3_4_Diem",
        enabled=True,
    ),
    "part2_cpline": SubsystemDef(
        id=2,
        code="part2_cpline",
        name="Bản chỉ thị thay đổi CP-Line",
        folder_name="02_Ban_Chi_Thi_Thay_Doi_CP_Line",
        enabled=True,
    ),
    "part3_banve": SubsystemDef(
        id=3,
        code="part3_banve",
        name="Bản vẽ linh kiện",
        folder_name="03_Ban_Ve_Linh_Kien",
        enabled=True,
    ),
    "part4_ngoaile": SubsystemDef(
        id=4,
        code="part4_ngoaile",
        name="Chỉ thị ngoại lệ-thao tác đặc biệt",
        folder_name="04_Chi_Thi_Ngoai_Le_Thao_Tac_Dac_Biet",
        enabled=True,
    ),
    "part5_dieukien": SubsystemDef(
        id=5,
        code="part5_dieukien",
        name="Biểu điều kiện sản xuất",
        folder_name="05_Bieu_Dieu_Kien_San_Xuat",
        enabled=True,
    ),
    "part6_fvdm_fmab": SubsystemDef(
        id=6,
        code="part6_fvdm_fmab",
        name="FVDM - FMAB - Hình mẫu",
        folder_name="06_FVDM_FMAB_Hinh_Mau",
        enabled=True,
    ),
    "part7_chidaothaotac": SubsystemDef(
        id=7,
        code="part7_chidaothaotac",
        name="Quản lý Bản Chỉ Đạo Thao Tác",
        folder_name="07_Quan_Ly_Ban_Chi_Dao_Thao_Tac",
        enabled=True,
    ),
    "part8_thuyetminhkt": SubsystemDef(
        id=8,
        code="part8_thuyetminhkt",
        name="Bản Thuyết Minh Kiểm Tra",
        folder_name="08_Ban_Thuyet_Minh_Kiem_Tra",
        enabled=True,
    ),
    "part9_cpfmea": SubsystemDef(
        id=9,
        code="part9_cpfmea",
        name="CP - FMEA",
        folder_name="09_CP_FMEA",
        enabled=True,
    ),
    "part10_ppap": SubsystemDef(
        id=10,
        code="part10_ppap",
        name="PPAP",
        folder_name="10_PPAP",
        enabled=True,
    ),
}


def fold_vietnamese_text(text: str) -> str:
    """Fold Vietnamese/Unicode text to lowercase accent-stripped ASCII-friendly search text.

    Normalizes NFKC first (folding full-width characters), maps đ/Đ -> d/D prior to NFD
    diacritic removal, normalizes NFC, applies casefold, and collapses whitespace.
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = unicodedata.normalize("NFC", s).casefold()
    return " ".join(s.split())


def is_excluded_subsystem(text: str) -> bool:
    """Return True if text refers to the strictly excluded 'Tra cứu biên bản giáo dục'."""
    if not text:
        return False
    folded = fold_vietnamese_text(text)
    folded_sep = " ".join(re.sub(r"[-_]+", " ", folded).split())
    return any(kw in folded or kw in folded_sep for kw in EXCLUDED_SUBSYSTEM_KEYWORDS)


def get_subsystem(code: str) -> SubsystemDef:
    """Return SubsystemDef for a registered subsystem code; reject unknown or excluded codes."""
    if not code or is_excluded_subsystem(str(code)):
        raise ValueError(f"Subsystem code is unknown or strictly excluded: {code!r}")
    sub = SUBSYSTEMS.get(code)
    if sub is None or is_excluded_subsystem(sub.name):
        raise ValueError(f"Unknown subsystem code: {code!r}")
    return sub


def list_subsystems(include_disabled: bool = True) -> List[SubsystemDef]:
    """List registered subsystems ordered by id."""
    items = sorted(SUBSYSTEMS.values(), key=lambda s: s.id)
    if include_disabled:
        return items
    return [s for s in items if s.enabled]


def list_part2_to_10_subsystems() -> List[SubsystemDef]:
    """List Parts 2..10 subsystems ordered by id."""
    return [s for s in list_subsystems(include_disabled=False) if s.id >= 2]


# ---------------------------------------------------------------------------
# UTF-8 Stdio & HTTP/1.0 Session Helpers
# ---------------------------------------------------------------------------


def configure_utf8_stdio() -> None:
    """Reconfigure stdout and stderr to UTF-8 on Windows consoles when supported."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (AttributeError, ValueError, OSError):
                pass


def enable_http10_compat() -> None:
    """Force http.client to HTTP/1.0 to avoid IIS 8.5 malformed chunked responses."""
    http.client.HTTPConnection._http_vsn = 10
    http.client.HTTPConnection._http_vsn_str = "HTTP/1.0"


def build_intramart_session(
    jsessionid: str = "",
    user_id: str = "",
    raw_cookie: Optional[str] = None,
    referer: str = "http://vdm-intramart/imart/default.portal",
    enable_http10: bool = True,
) -> requests.Session:
    """Build a requests.Session configured for Intramart without hardcoding credentials."""
    arg_cookie = (raw_cookie or "").strip()
    arg_jsess = (jsessionid or "").strip()
    if arg_cookie:
        cookie_val = arg_cookie
        jsess_val = arg_jsess
    elif arg_jsess:
        cookie_val = ""
        jsess_val = arg_jsess
    else:
        cookie_val = os.environ.get("INTRAMART_COOKIE", "").strip()
        jsess_val = os.environ.get("INTRAMART_JSESSIONID", "").strip()

    if not cookie_val and not jsess_val:
        raise ValueError(
            "Missing Intramart credentials: supply jsessionid/raw_cookie or set "
            "INTRAMART_JSESSIONID / INTRAMART_COOKIE environment variables."
        )

    uid_val = (user_id or "").strip() or os.environ.get("INTRAMART_USER_ID", "").strip() or "bao12953"

    if enable_http10:
        enable_http10_compat()

    session = requests.Session()
    session.trust_env = False
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,vi;q=0.8,ja;q=0.7",
            "Origin": "http://vdm-intramart",
            "Referer": referer,
        }
    )

    if cookie_val:
        session.headers["Cookie"] = cookie_val
    else:
        session.headers["Cookie"] = (
            f"im_user_id={uid_val}; "
            f"jp.co.intra_mart.session.cookie=|user|pc|en|UTF-8|default|{uid_val}|blue|/imart/default.portal|; "
            f"JSESSIONID={jsess_val}"
        )

    return session


_LOGIN_REDIRECT_MARKERS: Tuple[str, ...] = (
    "login",
    "default.portal",
    "auth",
    "session",
    "timeout",
    "expired",
)

_LOGIN_BODY_MARKERS: Tuple[str, ...] = (
    "session timeout",
    "session has timed out",
    "session has expired",
    "please login",
    "im_user_id",
    "default.portal",
    "j_security_check",
    "authentication required",
    "login",
)


def is_session_expired_response(
    status_code: int,
    body_text: str,
    headers: Optional[Dict[str, str]] = None,
    expected_markers: Tuple[str, ...] = (),
) -> bool:
    """Detect expired/unauthenticated Intramart responses from status, headers, or HTML body."""
    if status_code in (401, 403):
        return True

    if status_code in (301, 302, 303, 307, 308):
        if headers:
            lowered_headers = {str(k).lower(): str(v).lower() for k, v in headers.items()}
            location = lowered_headers.get("location", "")
            if any(marker in location for marker in _LOGIN_REDIRECT_MARKERS):
                return True
        return False

    lowered_body = (body_text or "").lower()
    if expected_markers and any(m.lower() in lowered_body for m in expected_markers if m):
        return False

    return any(marker in lowered_body for marker in _LOGIN_BODY_MARKERS)


# ---------------------------------------------------------------------------
# Config Manager (Secret-Free, Whitelisted)
# ---------------------------------------------------------------------------


@dataclass
class AppConfig:
    storage_dir: str = str(DEFAULT_DATA_DIR)
    read_dir: str = str(DEFAULT_DATA_DIR)
    crawl_delay_sec: float = 1.5
    last_search_query: str = ""
    updated_at: str = ""


def _coerce_float(value: Any, default: float) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return parsed


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    """Load AppConfig from JSON using strict APP_CONFIG_FIELDS whitelisting."""
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    if not path.exists():
        return AppConfig()

    with path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)

    if not isinstance(raw, dict):
        return AppConfig()

    defaults = AppConfig()
    whitelisted = {k: raw[k] for k in APP_CONFIG_FIELDS if k in raw}

    storage_dir = str(whitelisted.get("storage_dir") or "").strip() or defaults.storage_dir
    read_dir = str(whitelisted.get("read_dir") or "").strip() or defaults.read_dir
    crawl_delay_sec = _coerce_float(whitelisted.get("crawl_delay_sec"), defaults.crawl_delay_sec)
    last_search_query = (
        str(whitelisted["last_search_query"])
        if whitelisted.get("last_search_query") is not None
        else defaults.last_search_query
    )
    updated_at = (
        str(whitelisted["updated_at"])
        if whitelisted.get("updated_at") is not None
        else defaults.updated_at
    )

    return AppConfig(
        storage_dir=storage_dir,
        read_dir=read_dir,
        crawl_delay_sec=crawl_delay_sec,
        last_search_query=last_search_query,
        updated_at=updated_at,
    )


def save_config(cfg: AppConfig, config_path: Optional[Path] = None) -> Path:
    """Atomically persist strictly whitelisted APP_CONFIG_FIELDS to UTF-8 JSON."""
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)

    payload: Dict[str, Any] = {}
    defaults = AppConfig()
    for field_name in APP_CONFIG_FIELDS:
        val = getattr(cfg, field_name, getattr(defaults, field_name))
        if field_name == "crawl_delay_sec":
            payload[field_name] = _coerce_float(val, defaults.crawl_delay_sec)
        elif field_name in ("storage_dir", "read_dir"):
            payload[field_name] = str(val or "").strip() or getattr(defaults, field_name)
        else:
            payload[field_name] = "" if val is None else str(val)

    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.part")
    try:
        with tmp_path.open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return path


def get_catalog_db_path(base_dir: Union[str, Path]) -> Path:
    """Return path to catalog_index.sqlite under base_dir."""
    return Path(base_dir) / "catalog_index.sqlite"


def get_subsystem_dir(base_dir: Union[str, Path], subsystem_code: str) -> Path:
    """Return path to a subsystem's folder under base_dir after validating subsystem_code."""
    sub = get_subsystem(subsystem_code)
    return Path(base_dir) / sub.folder_name


# ---------------------------------------------------------------------------
# Windows-Safe Path & Filename Sanitizer
# ---------------------------------------------------------------------------

_INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f\r\n\t]+')


def _prefix_if_reserved(name: str) -> str:
    stem = Path(name).stem
    first_label = stem.split(".")[0].strip().upper()
    if first_label in WINDOWS_RESERVED_NAMES:
        return f"_{name}"
    return name


def sanitize_filename(name: str, max_len: int = 80, default: str = "unnamed") -> str:
    """Sanitize a filename safely for Windows/NTFS with deterministic hash truncation."""
    raw_str = "" if name is None else str(name)
    normalized = unicodedata.normalize("NFC", raw_str)
    cleaned = _INVALID_FILENAME_RE.sub("_", normalized)
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._")

    if not cleaned:
        fallback = unicodedata.normalize("NFC", str(default or "unnamed"))
        fallback = re.sub(r"_+", "_", _INVALID_FILENAME_RE.sub("_", fallback)).strip(" ._")
        cleaned = fallback or "unnamed"

    cleaned = _prefix_if_reserved(cleaned)

    if max_len < 1:
        max_len = 1

    if len(cleaned) > max_len:
        digest = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:6]
        p = Path(cleaned)
        ext = p.suffix
        use_ext = bool(ext) and len(ext) <= 16 and (max_len - len(ext) - 7) >= 1
        suffix_part = f"_{digest}{ext}" if use_ext else f"_{digest}"

        if len(suffix_part) < max_len:
            keep_len = max_len - len(suffix_part)
            base_source = p.stem if use_ext else cleaned
            truncated_stem = base_source[:keep_len].rstrip(" ._")
            if not truncated_stem:
                truncated_stem = "f"
            candidate = f"{truncated_stem}{suffix_part}"
        else:
            candidate = digest[:max_len]

        # Re-check Windows reserved names after truncation
        stem_after = Path(candidate).stem
        if stem_after.split(".")[0].strip().upper() in WINDOWS_RESERVED_NAMES:
            if len(candidate) + 1 <= max_len:
                candidate = f"_{candidate}"
            elif len(suffix_part) + 1 < max_len:
                keep_len = max_len - len(suffix_part) - 1
                base_source = p.stem if use_ext else cleaned
                truncated_stem = base_source[:keep_len].rstrip(" ._") or "f"
                candidate = f"_{truncated_stem}{suffix_part}"
            else:
                candidate = f"_{digest[: max(0, max_len - 1)]}"

        cleaned = candidate[:max_len].rstrip(" .")
        if not cleaned:
            cleaned = "f"

    return cleaned


def safe_record_folder_name(
    record_uid: str,
    item_code: str = "",
    manage_no: str = "",
    doc_no: str = "",
    max_len: int = 64,
) -> str:
    """Build deterministic folder name '<sanitized_primary_key>_<sha1(record_uid)[:8]>'."""
    uid_str = str(record_uid or "")
    uid_hash = hashlib.sha1(uid_str.encode("utf-8")).hexdigest()[:8]

    primary_raw = ""
    for candidate in (item_code, manage_no, doc_no, uid_str):
        val = str(candidate or "").strip()
        if val:
            primary_raw = val
            break

    suffix = f"_{uid_hash}"
    if max_len <= len(suffix) + 1:
        return uid_hash[: max(1, max_len)]

    pk_budget = max_len - len(suffix)
    pk_sanitized = sanitize_filename(primary_raw or "rec", max_len=pk_budget, default="rec")
    return f"{pk_sanitized}{suffix}"


def ensure_safe_target_path(
    base_dir: Path,
    rel_dir: Path,
    filename: str,
    max_total_len: int = 240,
) -> Path:
    """Resolve and validate target file path under base_dir/rel_dir with path-length & traversal guards."""
    base = Path(base_dir)
    rel = Path(rel_dir)

    if rel.is_absolute():
        raise ValueError(f"Relative directory must not be absolute: {rel_dir!r}")

    target_dir = base / rel
    base_resolved = base.resolve()
    dir_resolved = target_dir.resolve()

    try:
        dir_resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(f"Path traversal detected for directory {target_dir!r}") from exc

    budget = max_total_len - len(str(target_dir)) - 1
    if budget < 10:
        raise ValueError(
            f"Remaining filename path budget ({budget} chars) is below minimum 10 chars under {target_dir}"
        )

    safe_name = sanitize_filename(filename, max_len=80)
    candidate = target_dir / safe_name

    if len(str(candidate)) > max_total_len:
        safe_name = sanitize_filename(filename, max_len=budget)
        candidate = target_dir / safe_name

    candidate_resolved = candidate.resolve()
    try:
        candidate_resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(f"Path traversal detected for target {candidate!r}") from exc

    return candidate


# ---------------------------------------------------------------------------
# Canonical Cross-Link Key Normalizer
# ---------------------------------------------------------------------------

_UNICODE_DASHES_RE = re.compile(r"[\u2010-\u2015\u2212\uFF0D]")

_TOKEN_PATTERN_UPPER = re.compile(
    r"(?<![A-Z0-9])[A-Z]{1,6}[-_][A-Z0-9]{2,}(?:[-_/][A-Z0-9]+)*(?![A-Z0-9])"
)
_TOKEN_PATTERN_ALNUM_DIGIT = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{1,8}[-_][A-Za-z0-9]*\d[A-Za-z0-9]*(?:[-_/][A-Za-z0-9]+)*(?![A-Za-z0-9])"
)
_TOKEN_PATTERN_DOMAIN = re.compile(
    r"(?<![A-Za-z0-9])(?:CP[-_\s]?LINE|CP[-_\s]?FMEA|FMEA|PPAP|FVDM|FMAB|DWG|DRW)[-_\s#:]*[A-Z0-9]+(?:[-_/][A-Z0-9]+)*(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def normalize_link_key(raw: str) -> str:
    """Normalize a cross-link identifier key across Unicode widths, dashes, spaces, and underscores."""
    if raw is None:
        return ""
    raw_str = str(raw)
    if not raw_str.strip():
        return ""

    s = unicodedata.normalize("NFKC", raw_str).strip().upper()
    s = _UNICODE_DASHES_RE.sub("-", s)
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    s = re.sub(r"[^A-Z0-9\-\./]", "", s)
    s = re.sub(r"-{2,}", "-", s)
    return s.strip("-./")


def _infer_target_hint(norm_key: str) -> str:
    if norm_key.startswith("CP-LINE") or norm_key.startswith("CPLINE"):
        return "part2_cpline"
    if norm_key.startswith("CP-FMEA") or norm_key.startswith("FMEA"):
        return "part9_cpfmea"
    if norm_key.startswith("PPAP"):
        return "part10_ppap"
    if norm_key.startswith("FVDM") or norm_key.startswith("FMAB"):
        return "part6_fvdm_fmab"
    if norm_key.startswith("DWG") or norm_key.startswith("DRW"):
        return "part3_banve"
    return ""


def _iter_strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k == "cross_links":
                continue
            yield from _iter_strings(v)
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            yield from _iter_strings(item)


def extract_cross_link_tokens(record_dict: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    """Extract deduplicated (link_type, link_key_norm, link_key_raw, target_hint) tuples."""
    if not isinstance(record_dict, dict):
        return []

    results: List[Tuple[str, str, str, str]] = []
    seen_pairs: set[Tuple[str, str]] = set()
    seen_norms: set[str] = set()

    def _add(link_type: str, raw_val: Any, target_hint: str = "") -> None:
        if raw_val is None:
            return
        raw_str = str(raw_val).strip()
        if not raw_str:
            return
        norm = normalize_link_key(raw_str)
        if not norm:
            return
        pair = (link_type, norm)
        if pair in seen_pairs:
            return
        seen_pairs.add(pair)
        seen_norms.add(norm)
        hint = str(target_hint or "").strip() or _infer_target_hint(norm)
        results.append((link_type, norm, raw_str, hint))

    # 1. Primary structured fields
    for field_name in ("item_code", "manage_no", "doc_no"):
        _add(field_name, record_dict.get(field_name))

    # 2. Explicit cross_links in record_dict or extra
    explicit_lists: List[Any] = []
    if record_dict.get("cross_links") is not None:
        explicit_lists.append(record_dict.get("cross_links"))
    extra_val = record_dict.get("extra")
    if isinstance(extra_val, dict) and extra_val.get("cross_links") is not None:
        explicit_lists.append(extra_val.get("cross_links"))

    for cl_container in explicit_lists:
        if not isinstance(cl_container, (list, tuple)):
            continue
        for entry in cl_container:
            if isinstance(entry, str):
                _add("cross_link", entry)
            elif isinstance(entry, dict):
                ltype = str(entry.get("link_type") or entry.get("type") or "cross_link").strip() or "cross_link"
                raw_key = (
                    entry.get("link_key_raw")
                    or entry.get("link_key")
                    or entry.get("key")
                    or entry.get("value")
                    or entry.get("link_key_norm")
                )
                hint = str(entry.get("target_hint") or entry.get("target") or "").strip()
                _add(ltype, raw_key, hint)
            elif isinstance(entry, (list, tuple)):
                if len(entry) >= 4:
                    _add(str(entry[0] or "cross_link"), entry[2] or entry[1], str(entry[3] or ""))
                elif len(entry) == 3:
                    _add(str(entry[0] or "cross_link"), entry[1], str(entry[2] or ""))
                elif len(entry) == 2:
                    _add(str(entry[0] or "cross_link"), entry[1])
                elif len(entry) == 1:
                    _add("cross_link", entry[0])

    # 3. Regex token extraction across title, spec_summary, and extra strings
    text_chunks: List[str] = []
    for key in ("title", "spec_summary"):
        val = record_dict.get(key)
        if val:
            text_chunks.append(str(val))
    if extra_val is not None:
        if isinstance(extra_val, str):
            text_chunks.append(extra_val)
        else:
            text_chunks.extend(_iter_strings(extra_val))
    elif record_dict.get("extra_json"):
        text_chunks.append(str(record_dict.get("extra_json")))

    for chunk in text_chunks:
        nfkc_chunk = _UNICODE_DASHES_RE.sub("-", unicodedata.normalize("NFKC", chunk))
        for pattern in (_TOKEN_PATTERN_DOMAIN, _TOKEN_PATTERN_UPPER, _TOKEN_PATTERN_ALNUM_DIGIT):
            for match in pattern.finditer(nfkc_chunk):
                raw_tok = match.group(0).strip()
                norm = normalize_link_key(raw_tok)
                if not norm or norm in seen_norms:
                    continue
                _add("text_token", raw_tok)

    return results


# ---------------------------------------------------------------------------
# Disk Space Checker & Download Volume Estimator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DiskSpaceInfo:
    path: str
    drive_root: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    free_gb: float
    min_required_gb: float
    estimated_bytes: int
    sufficient: bool


def estimate_download_bytes(
    expected_count: int,
    avg_bytes_per_record: int = 512 * 1024,
    safety_factor: float = 1.25,
) -> int:
    """Estimate total download bytes for expected_count records with safety margin."""
    if expected_count <= 0:
        return 0
    return int(expected_count * avg_bytes_per_record * safety_factor)


def check_disk_space(
    path: Union[str, Path],
    min_free_gb: float = 2.0,
    estimated_bytes: int = 0,
) -> DiskSpaceInfo:
    """Check free disk space on the nearest existing ancestor of path."""
    target = Path(os.path.abspath(str(path)))
    probe = target
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            break
        probe = parent

    if not probe.exists():
        raise OSError(f"Drive root or target path does not exist: {path!r}")

    usage = shutil.disk_usage(probe)
    drive_root = str(target.anchor) if target.anchor else "/"
    required_bytes = max(int(min_free_gb * (1024 ** 3)), max(0, int(estimated_bytes)))

    return DiskSpaceInfo(
        path=str(target),
        drive_root=drive_root,
        total_bytes=usage.total,
        used_bytes=usage.used,
        free_bytes=usage.free,
        free_gb=usage.free / (1024 ** 3),
        min_required_gb=float(min_free_gb),
        estimated_bytes=max(0, int(estimated_bytes)),
        sufficient=usage.free >= required_bytes,
    )


def report_system_disk_space(
    storage_dir: Union[str, Path],
    estimated_bytes: int = 0,
    min_free_gb: float = 2.0,
) -> Dict[str, DiskSpaceInfo]:
    """Check storage_dir drive plus D:\\ and C:\\ (when present) for multi-drive preflight."""
    results: Dict[str, DiskSpaceInfo] = {}
    storage_info = check_disk_space(
        storage_dir,
        min_free_gb=min_free_gb,
        estimated_bytes=estimated_bytes,
    )
    results[storage_info.drive_root] = storage_info

    for root in ("D:\\", "C:\\"):
        if root not in results and Path(root).exists():
            results[root] = check_disk_space(
                root,
                min_free_gb=min_free_gb,
                estimated_bytes=estimated_bytes,
            )

    return results


# ---------------------------------------------------------------------------
# Canonical Single-Copy Vault (shared_files/) Helpers
# ---------------------------------------------------------------------------

_SUBSYSTEM_VAULT_GROUPS: Dict[str, str] = {
    "part1_bo234": "Bo234Diem",
    "part2_cpline": "ThayDoiCPLine",
    "part3_banve": "BanVeLinhKien",
    "part4_ngoaile": "NgoaiLe",
    "part5_dieukien": "DieuKienSX",
    "part6_fvdm_fmab": "FVDM_FMAB",
    "part7_chidaothaotac": "ChiDaoThaoTac",
    "part8_thuyetminhkt": "ThuyetMinhKT",
    "part9_cpfmea": "CPFMEA",
    "part10_ppap": "PPAP",
}


def _match_vault_group_from_text(
    folded_folder_path: str,
    folded_full_path: str,
    folded_segments: List[str],
    folded_filename: str,
    decoded_raw: str,
    netloc_folded: str = "",
) -> str:
    if (
        "vdm-wts07" in netloc_folded
        or "14.ban tieu chuan pbcd" in folded_full_path
        or "ban tieu chuan pbcd" in folded_full_path
        or "/fvdm/" in folded_folder_path
        or "/fmab/" in folded_folder_path
        or "fvdm" in folded_segments
        or "fmab" in folded_segments
    ):
        return "FVDM_FMAB"

    if "22.bieu dieu kien san xuat" in folded_full_path or "bieu dieu kien san xuat" in folded_full_path:
        return "DieuKienSX"

    if (
        "04.ban chi thi thao tac dac biet" in folded_full_path
        or "thao tac dac biet" in folded_full_path
    ):
        return "ThaoTacDacBiet"

    if (
        "03.ban chi thi ngoai le" in folded_full_path
        or "chi thi ngoai le" in folded_full_path
        or "ngoai le" in folded_segments
    ):
        return "NgoaiLe"

    if "thay doi cp" in folded_full_path:
        return "ThayDoiCPLine"

    if "mtr hoan thanh" in folded_full_path:
        return "BanVeMTR"

    if "ngoai quan" in folded_full_path or "外観" in decoded_raw:
        return "BanVeNgoaiQuan"

    if (
        "/pallet/" in folded_full_path
        or "/carton/" in folded_full_path
        or "pallet" in folded_segments
        or "carton" in folded_segments
        or "梱包" in decoded_raw
    ):
        return "BanVeDongGoi"

    if "quy cach san pham" in folded_full_path or "quy cach" in folded_segments:
        return "QuyCach"

    if "lai lich" in folded_full_path:
        return "LaiLich"

    if "tieu chuan chat luong" in folded_full_path:
        return "TieuChuanCL"

    if "phieu kiem tra" in folded_full_path:
        return "PhieuKiemTra"

    if "/plot/" in folded_full_path or "plot" in folded_segments:
        return "PLOT"

    if (
        "ban ve linh kien" in folded_full_path
        or "/linh kien/" in folded_folder_path
        or "linh kien" in folded_segments
        or "部品図" in decoded_raw
    ):
        return "BanVeLinhKien"

    if (
        "/cp line/" in folded_folder_path
        or "cp line" in folded_segments
        or re.search(r"(?:^|[/_\s])cp_[a-z0-9]", folded_full_path)
    ):
        return "CPLine"

    if re.search(r"(?:^|[/_\s])p-[a-z0-9]", folded_filename) or any(
        re.search(r"(?:^|\s)p-[a-z0-9]", seg) for seg in folded_segments
    ):
        return "BanVeLinhKien"

    return ""


def canonical_vault_group_from_url_and_subsystem(
    source_url: str,
    subsystem_code: str = "",
    category_hint: str = "",
) -> str:
    """Map URL folder clues, category_hint, and subsystem_code into a clean ASCII vault group."""
    sub_code = str(subsystem_code or "").strip()
    if sub_code and is_excluded_subsystem(sub_code):
        raise ValueError(f"Subsystem is strictly excluded: {subsystem_code!r}")

    raw_url = str(source_url or "").strip()
    if raw_url:
        decoded_url = unquote(raw_url).replace("\\", "/")
        parsed = urlparse(decoded_url)
        netloc_folded = fold_vietnamese_text(parsed.netloc)
        raw_segments = [seg for seg in parsed.path.split("/") if seg]
        folded_segments = [fold_vietnamese_text(seg) for seg in raw_segments]
        folder_segments = folded_segments[:-1] if len(folded_segments) > 1 else folded_segments
        folded_folder_path = "/" + "/".join(folder_segments) + "/" if folder_segments else "/"
        folded_full_path = "/" + "/".join(folded_segments) + "/" if folded_segments else "/"
        folded_filename = folded_segments[-1] if folded_segments else ""
        matched = _match_vault_group_from_text(
            folded_folder_path=folded_folder_path,
            folded_full_path=folded_full_path,
            folded_segments=folder_segments,
            folded_filename=folded_filename,
            decoded_raw=decoded_url,
            netloc_folded=netloc_folded,
        )
        if matched:
            return matched

    raw_hint = str(category_hint or "").strip()
    if raw_hint:
        folded_hint = fold_vietnamese_text(raw_hint)
        hint_segments = [s.strip() for s in re.split(r"[/\\|>]+", folded_hint) if s.strip()]
        hint_path = "/" + "/".join(hint_segments) + "/" if hint_segments else f"/{folded_hint}/"
        matched = _match_vault_group_from_text(
            folded_folder_path=hint_path,
            folded_full_path=hint_path,
            folded_segments=hint_segments or [folded_hint],
            folded_filename=folded_hint,
            decoded_raw=raw_hint,
            netloc_folded=folded_hint,
        )
        if matched:
            return matched

    if sub_code in _SUBSYSTEM_VAULT_GROUPS:
        return _SUBSYSTEM_VAULT_GROUPS[sub_code]

    return VAULT_GROUP_FALLBACK


def build_canonical_vault_relpath(
    storage_root: Union[Path, str],
    source_url: str,
    original_filename: str,
    subsystem_code: str = "",
    category_hint: str = "",
    sha256: str = "",
    existing_relpaths: Optional[Set[str]] = None,
) -> str:
    """Build a collision-safe, traversal-safe relative path under shared_files/<Group>/."""
    root = Path(storage_root)
    group = canonical_vault_group_from_url_and_subsystem(
        source_url=source_url,
        subsystem_code=subsystem_code,
        category_hint=category_hint,
    )
    rel_dir = Path(SHARED_FILES_DIRNAME) / group

    raw_name = str(original_filename or "").strip()
    if not raw_name and source_url:
        decoded_path = unquote(str(source_url)).replace("\\", "/")
        raw_name = Path(urlparse(decoded_path).path).name
    if not raw_name:
        raw_name = "unnamed"

    target_path = ensure_safe_target_path(root, rel_dir, raw_name)
    relpath = target_path.relative_to(root).as_posix()

    if existing_relpaths:
        existing_lower = {str(p).replace("\\", "/").lower() for p in existing_relpaths}
        if relpath.lower() in existing_lower:
            seed_sha = str(sha256 or "").strip().lower()
            seed_url = str(source_url or "").strip()
            base_seed = seed_sha or seed_url or raw_name
            budget = 240 - len(str(root / rel_dir)) - 1
            max_name_len = min(80, budget)

            p_orig = Path(target_path.name)
            orig_stem = p_orig.stem
            orig_ext = p_orig.suffix if len(p_orig.suffix) <= 16 else ""

            attempt = 0
            while True:
                digest_input = base_seed if attempt == 0 else f"{base_seed}#{attempt}"
                hash8 = hashlib.sha1(digest_input.encode("utf-8")).hexdigest()[:8]
                suffix = f"_{hash8}{orig_ext}"
                keep_stem = max(1, max_name_len - len(suffix))
                trimmed_stem = orig_stem[:keep_stem].rstrip(" ._") or "f"
                candidate_name = f"{trimmed_stem}{suffix}"
                candidate_path = ensure_safe_target_path(root, rel_dir, candidate_name)
                candidate_rel = candidate_path.relative_to(root).as_posix()
                if candidate_rel.lower() not in existing_lower:
                    relpath = candidate_rel
                    break
                attempt += 1

    return relpath
