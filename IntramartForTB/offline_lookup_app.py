"""100% offline catalog reader and CustomTkinter lookup GUI for Intramart Parts 1..10.

Strictly zero network imports or calls. Reads catalog_index.sqlite in read-only URI mode,
resolves relative paths safely under read_dir, supports Vietnamese unaccented/đ-Đ & Japanese
multi-field search, BOM/Equipment cross-queries, scrollable 14-category 5x3 C-engine grid,
bidirectional smart cross-linking across Parts 1..10 + BOM + Equipment, browser-style
navigation history, reconciliation view, and CSV/XLSX export.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
import unicodedata
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union
from urllib.parse import unquote

import customtkinter as ctk

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
except ImportError:  # pragma: no cover - optional fallback
    openpyxl = None  # type: ignore[assignment]
    Font = None  # type: ignore[assignment]
    PatternFill = None  # type: ignore[assignment]
    get_column_letter = None  # type: ignore[assignment]

from intramart_common import (
    AppConfig,
    SUBSYSTEMS,
    configure_utf8_stdio,
    fold_vietnamese_text,
    get_catalog_db_path,
    get_subsystem,
    is_excluded_subsystem,
    list_subsystems,
    load_config,
    normalize_link_key,
    save_config,
)
from part1_bo234_exporter import (
    export_downloaded_files_ledger as _exporter_export_downloaded_files_ledger,
    get_downloaded_files_ledger as _exporter_get_downloaded_files_ledger,
    make_canonical_uid as _exporter_make_canonical_uid,
)
from vault_repair_and_audit import (
    format_repair_report_markdown,
    needs_offline_vault_repair,
    repair_offline_vault,
)

MAX_EXCEL_CELL_CHARS = 32000
_ILLEGAL_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MTR_COPY_SUFFIX_RE = re.compile(r"\(\s*\d+\s*\)$")
_CAT_NUM_PREFIX_RE = re.compile(r"^\s*\d+\.\s*")
_PERCENT_HEX_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_CORE_CODE_TAIL_RE = re.compile(r"(\d{4,6}[A-Z]{1,3})$")
_DRAWING_BASE_RE = re.compile(r"(-[A-Z]+)\d+$")
_K_DRAWING_CODE_RE = re.compile(r"\b(K\d?-\d{4,8}[A-Z]?)\b", re.IGNORECASE)
_MOTOR_FAMILY_PREFIX_RE = re.compile(r"^([A-Z]{2,4}\d{2,4})")

EXPORT_COLUMNS: Tuple[str, ...] = (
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
    "attachment_count",
    "attachment_ok_count",
    "attachment_failed_count",
    "primary_local_relpath",
    "primary_abs_path",
    "raw_page_relpath",
    "cross_link_keys",
    "source_url",
    "updated_at",
)

PART1_SPEC_ORDER: Tuple[str, ...] = (
    "Comi",
    "Dây đồng",
    "Đường kính",
    "Số vòng dây",
    "D_V",
    "Sơ đồ kết dây",
    "Mã số rotor",
)

PART1_14_CATEGORIES: Tuple[str, ...] = (
    "Lai lịch",
    "Quy cách sản phẩm",
    "TCCĐ có mã vạch (PLOT)",
    "CP Line",
    "Chỉ thị ngoại lệ/Bản CT TTĐBTT",
    "Tiêu chuẩn chất lượng",
    "Phiếu kiểm tra",
    "Bản vẽ ngoại quan",
    "Bản vẽ MTR hoàn thành",
    "Bản vẽ linh kiện",
    "Bản vẽ đóng gói Pallet",
    "Bản vẽ đóng gói thùng Carton",
    "Bản chỉ thị thay đổi CP-Line",
    "CP Line của code linh kiện liên quan",
)

# Dark palette aligned with customtkinter-perf-ui
PALETTE: Dict[str, str] = {
    "bg": "#11161d",
    "sidebar": "#18202b",
    "card": "#1d2633",
    "card_alt": "#232e3d",
    "border": "#2f3d50",
    "accent": "#2b82f6",
    "accent_hover": "#1d6fe0",
    "text": "#eef3f8",
    "muted": "#9cb0c7",
    "success": "#1f9d63",
    "warning": "#d9822b",
    "error": "#d94b4b",
    "row_even": "#1a222d",
    "row_odd": "#202a37",
}


def _decode_percent_utf8(text: str) -> str:
    if not text or "%" not in text:
        return text

    def _repl(match: re.Match[str]) -> str:
        raw_hex = match.group(0).replace("%", "")
        try:
            return bytes.fromhex(raw_hex).decode("utf-8", errors="replace")
        except ValueError:
            return match.group(0)

    return _PERCENT_HEX_RE.sub(_repl, text)


def _sanitize_export_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return value
    return _ILLEGAL_CONTROL_CHARS_RE.sub("", str(value))


def _format_bytes(size_bytes: int) -> str:
    val = float(max(0, int(size_bytes or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{int(size_bytes)} B"


def _truncate_excel_cell(value: Any, max_chars: int = MAX_EXCEL_CELL_CHARS) -> Any:
    sanitized = _sanitize_export_value(value)
    if isinstance(sanitized, (int, float, bool)):
        return sanitized
    text = str(sanitized)
    if len(text) <= max_chars:
        return text
    suffix = "...[truncated]"
    keep = max(0, max_chars - len(suffix))
    return f"{text[:keep]}{suffix}"


def build_update_crawler_args(
    incremental: bool = True,
    storage_dir: Optional[Union[str, Path]] = None,
    delay: Optional[float] = 1.5,
    target_scope: str = "part1",
    update_file_mode: Optional[str] = None,
    redownload_uids_file: Optional[Union[str, Path]] = None,
) -> List[str]:
    """Build secret-free CLI args for part1_bo234_crawler.py or parts_all_crawler.py --mode update."""
    scope = (target_scope or "part1").strip().lower()
    if is_excluded_subsystem(scope):
        raise ValueError(f"Target scope is strictly excluded: {target_scope!r}")

    if scope in ("part1", "1", "part1_bo234"):
        args: List[str] = ["--mode", "update"]
    elif scope in ("all", "parts2_to_10", "parts2-10", "parts_all"):
        args = ["--part", "all", "--mode", "update"]
    elif scope in {str(i) for i in range(2, 11)} or (
        scope in SUBSYSTEMS and scope != "part1_bo234"
    ):
        args = ["--part", scope, "--mode", "update"]
    else:
        raise ValueError(f"Unknown target_scope: {target_scope!r}")

    if storage_dir is not None and str(storage_dir).strip():
        args.extend(["--storage-dir", str(storage_dir).strip()])
    if delay is not None:
        args.extend(["--delay", str(float(delay))])

    mode_clean = (update_file_mode or "").strip().lower()
    if mode_clean in ("new_only", "selective", "force_all"):
        args.extend(["--update-file-mode", mode_clean])
        if mode_clean == "selective" and redownload_uids_file is not None and str(redownload_uids_file).strip():
            args.extend(["--redownload-uids-file", str(redownload_uids_file).strip()])
        elif mode_clean == "force_all":
            args.append("--force-redownload-all")
    elif not incremental:
        args.append("--force-redownload-all")
    return args


def _derive_record_lifecycle_info(
    rec: Dict[str, Any],
    extra_dict: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str, str]:
    """Return normalized (is_active, khsx_status, doc_status) with legacy DB fallback."""
    extra = extra_dict if isinstance(extra_dict, dict) else {}
    status_clean = str(rec.get("status") or "").strip()
    status_f = fold_vietnamese_text(status_clean)
    scope_f = fold_vietnamese_text(str(extra.get("scope") or ""))

    khsx = str(rec.get("khsx_status") or "").strip()
    if not khsx:
        specs = extra.get("specs") if isinstance(extra.get("specs"), dict) else {}
        cols = extra.get("columns") if isinstance(extra.get("columns"), dict) else {}
        for k in ("khsx_status", "khsx", "KHSX", "tinh_trang_khsx"):
            v = str(extra.get(k) or specs.get(k) or "").strip()
            if v:
                khsx = v
                break
        if not khsx:
            for ck, cv in cols.items():
                if "khsx" in fold_vietnamese_text(str(ck)) and str(cv or "").strip():
                    khsx = str(cv).strip()
                    break
        if not khsx and status_f in ("co", "khong"):
            khsx = status_clean

    doc_status = str(rec.get("doc_status") or "").strip()
    if not doc_status:
        doc_status = str(extra.get("doc_status") or "").strip()
    if not doc_status:
        if scope_f in ("cancelled", "canceled", "da huy", "inactive"):
            doc_status = "Đã hủy"
        elif status_clean and status_f not in ("co", "khong"):
            doc_status = status_clean
        else:
            doc_status = "Đang sử dụng"

    raw_active = rec.get("is_active")
    if raw_active is not None and str(raw_active).strip() != "":
        try:
            is_active = 1 if int(raw_active) != 0 else 0
        except (TypeError, ValueError):
            is_active = 0 if fold_vietnamese_text(str(raw_active)) in ("0", "false", "no", "inactive") else 1
    else:
        combo_f = fold_vietnamese_text(f"{doc_status} {status_clean} {scope_f}")
        inactive_markers = (
            "da huy",
            "khong con su dung",
            "khong su dung",
            "huy",
            "ngung",
            "cancelled",
            "canceled",
            "inactive",
        )
        is_active = 0 if any(m in combo_f for m in inactive_markers) else 1

    if is_active == 0 and fold_vietnamese_text(doc_status) in ("", "dang su dung", "co", "khong"):
        doc_status = "Đã hủy" if scope_f in ("cancelled", "canceled", "da huy") else "Không còn sử dụng"

    return is_active, khsx, doc_status


def _compile_search_tokens(query: str) -> List[Tuple[str, str, str]]:
    raw_tokens = [tok for tok in (query or "").strip().split() if tok]
    compiled: List[Tuple[str, str, str]] = []
    for tok in raw_tokens:
        folded_tok = fold_vietnamese_text(tok)
        nfkc_tok = unicodedata.normalize("NFKC", tok)
        is_ascii_code_tok = all(ch.isascii() for ch in nfkc_tok) and any(
            ch.isalnum() for ch in nfkc_tok
        )
        norm_tok = normalize_link_key(tok) if is_ascii_code_tok else ""
        compiled.append((tok.casefold(), folded_tok, norm_tok))
    return compiled


def _tokens_match(
    tokens: List[Tuple[str, str, str]],
    folded_haystack: str,
    norm_keys: List[str],
    raw_haystack: str = "",
) -> bool:
    if not tokens:
        return True
    for raw_cf, folded_tok, norm_tok in tokens:
        hit = False
        if folded_tok and folded_tok in folded_haystack:
            hit = True
        elif norm_tok and any(norm_tok in nk for nk in norm_keys if nk):
            hit = True
        elif not folded_tok and not norm_tok and raw_cf in raw_haystack:
            hit = True
        if not hit:
            return False
    return True


def _candidate_mtr_norms(item_code: str) -> List[str]:
    norms: List[str] = []
    raw_val = (item_code or "").strip()
    stripped_val = _MTR_COPY_SUFFIX_RE.sub("", raw_val).strip()
    for candidate in (raw_val, stripped_val):
        nk = normalize_link_key(candidate)
        if nk and nk not in norms:
            norms.append(nk)
    return norms


def _extract_core_codes(code: str) -> List[str]:
    """Extract 5-6 char core motor codes (e.g. 75186D from RZ54AXA75186D) and stripped prefixes."""
    cores: List[str] = []
    for mtr_n in _candidate_mtr_norms(code):
        m = _CORE_CODE_TAIL_RE.search(mtr_n)
        if m:
            tail = m.group(1)
            if len(tail) >= 5 and tail not in cores and tail != mtr_n:
                cores.append(tail)
        if len(mtr_n) >= 10:
            tail6 = mtr_n[-6:]
            if any(c.isdigit() for c in tail6) and tail6 not in cores and tail6 != mtr_n:
                cores.append(tail6)
    return cores


def _extract_drawing_base_codes(code: str) -> List[str]:
    """Normalize drawing/component codes such as 10-JFAAA-A11 <-> 10-JFAAA-A <-> 10JFAAAA11 and 98BZU <-> 98-BZU."""
    norm = normalize_link_key(code)
    if not norm:
        return []
    bases: List[str] = []

    def _push(val: str) -> None:
        if val and val not in bases:
            bases.append(val)

    _push(norm)
    base1 = _DRAWING_BASE_RE.sub(r"\1", norm)
    _push(base1)
    if "-" in norm:
        prefix = norm.rsplit("-", 1)[0]
        if len(prefix) >= 5:
            _push(prefix)
    compact = re.sub(r"[^A-Z0-9]+", "", norm)
    if compact and len(compact) >= 5:
        _push(compact)
        # Bridge hyphenless BOM component codes (`98BZU` -> `98-BZU`, `10JFAAAA11` -> `10-JFAAA-A`)
        if compact[:2].isdigit() and len(compact) >= 5:
            _push(f"{compact[:2]}-{compact[2:]}")
            if len(compact) >= 8 and compact[7].isalpha():
                _push(f"{compact[:2]}-{compact[2:7]}-{compact[7]}")
            if len(compact) == 7:
                _push(f"{compact[:2]}-{compact[2:7]}")
    if len(compact) >= 8 and any(ch.isalpha() for ch in compact):
        c_prefix = re.sub(r"\d{1,2}$", "", compact)
        if len(c_prefix) >= 6:
            _push(c_prefix)
            if c_prefix[:2].isdigit() and len(c_prefix) >= 5:
                _push(f"{c_prefix[:2]}-{c_prefix[2:]}")
    return bases


def _like_escape(val: str) -> str:
    return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _minimal_base_needles(codes: Sequence[str]) -> List[str]:
    """Reduce drawing/component base codes to minimal non-redundant substring needles."""
    ordered = sorted({str(c).strip() for c in codes if str(c).strip()}, key=lambda s: (len(s), s))
    kept: List[str] = []
    for item in ordered:
        if any(prev in item for prev in kept):
            continue
        kept.append(item)
    return kept


def _parse_extra_dict(raw_extra: Any) -> Dict[str, Any]:
    if isinstance(raw_extra, dict):
        return raw_extra
    if not raw_extra:
        return {}
    try:
        parsed = json.loads(str(raw_extra))
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except (json.JSONDecodeError, TypeError, ValueError):
        return {"raw_extra_json": str(raw_extra)}


def _extract_product_type(detail_row: Dict[str, Any], extra_dict: Dict[str, Any]) -> str:
    for candidate in (
        detail_row.get("product_type"),
        extra_dict.get("product_type"),
        extra_dict.get("ChungLoai"),
        extra_dict.get("chung_loai"),
        extra_dict.get("Chủng loại"),
    ):
        val = str(candidate or "").strip()
        if val:
            return val
    cols = extra_dict.get("columns")
    if isinstance(cols, dict):
        for k, v in cols.items():
            fk = fold_vietnamese_text(str(k))
            if any(marker in fk for marker in ("chung loai", "product", "doi tuong", "model")):
                val = str(v or "").strip()
                if val:
                    return val
    return ""


def _extract_customer(detail_row: Dict[str, Any], extra_dict: Dict[str, Any]) -> str:
    for candidate in (
        detail_row.get("customer"),
        extra_dict.get("customer"),
        extra_dict.get("customer_name"),
        extra_dict.get("Khách hàng"),
    ):
        val = str(candidate or "").strip()
        if val:
            return val
    cols = extra_dict.get("columns")
    if isinstance(cols, dict):
        for k, v in cols.items():
            fk = fold_vietnamese_text(str(k))
            if "khach hang" in fk or "customer" in fk:
                val = str(v or "").strip()
                if val:
                    return val
    return ""


def _normalize_part1_specs(specs_raw: Any, fallback_manage_no: str = "") -> Dict[str, str]:
    out: Dict[str, str] = {key: "" for key in PART1_SPEC_ORDER}
    if isinstance(specs_raw, dict):
        for raw_k, raw_v in specs_raw.items():
            val = str(raw_v or "").strip()
            if not val:
                continue
            fk = fold_vietnamese_text(str(raw_k))
            if "comi" in fk:
                out["Comi"] = val
            elif "day dong" in fk or "copper" in fk:
                out["Dây đồng"] = val
            elif "duong kinh" in fk or "diameter" in fk:
                out["Đường kính"] = val
            elif "so vong" in fk or "turns" in fk:
                out["Số vòng dây"] = val
            elif fk in ("d_v", "d/v", "dv") or "d_v" in fk or "d/v" in fk:
                out["D_V"] = val
            elif "so do" in fk or "ket day" in fk or "wiring" in fk:
                out["Sơ đồ kết dây"] = val
            elif "rotor" in fk:
                out["Mã số rotor"] = val
    if not out["Mã số rotor"] and fallback_manage_no:
        out["Mã số rotor"] = fallback_manage_no
    return out


def _match_part1_category_slot(category_name: str) -> Optional[int]:
    """Map raw `.tblItem` category title to 0-based index in PART1_14_CATEGORIES."""
    cleaned = _CAT_NUM_PREFIX_RE.sub("", str(category_name or "")).strip()
    folded = fold_vietnamese_text(cleaned)
    if not folded:
        return None
    if "lien quan" in folded and "cp" in folded:
        return 13
    if "thay doi" in folded and "cp" in folded:
        return 12
    if "cp line" in folded or "cp-line" in folded or folded == "cpline":
        return 3
    if "lai lich" in folded:
        return 0
    if "quy cach" in folded:
        return 1
    if "tccd" in folded or "plot" in folded or "ma vach" in folded:
        return 2
    if "ngoai le" in folded or "ttdbtt" in folded or "dac biet" in folded:
        return 4
    if "chat luong" in folded:
        return 5
    if "phieu kiem tra" in folded:
        return 6
    if "ngoai quan" in folded:
        return 7
    if "mtr hoan thanh" in folded or ("mtr" in folded and "ban ve" in folded):
        return 8
    if "ban ve linh kien" in folded:
        return 9
    if "pallet" in folded or "palet" in folded:
        return 10
    if "carton" in folded:
        return 11
    return None


def _infer_part1_category_slot_from_url(url_or_path: str) -> Optional[int]:
    """Fallback category inference from folder path segments in attachment URLs/relpaths."""
    if not url_or_path:
        return None
    decoded = _decode_percent_utf8(str(url_or_path))
    folded = fold_vietnamese_text(decoded.replace("\\", "/").replace("_", " ").replace("-", " "))
    if not folded:
        return None
    if "cp line cua code linh kien" in folded or "cpline cua code linh kien" in folded:
        return 13
    if "thay doi cp" in folded or "chi thi thay doi cp" in folded:
        return 12
    if "/cp line/" in folded or "/cp-line/" in folded or "/cpline/" in folded:
        return 3
    if "/quy cach san pham/" in folded or "quy cach san pham" in folded:
        return 1
    if "/plot/" in folded or "tccd co ma vach" in folded:
        return 2
    if "/ngoai le/" in folded or "thao tac dac biet" in folded or "ttdbtt" in folded:
        return 4
    if "tieu chuan chat luong" in folded or "/tccl/" in folded:
        return 5
    if "phieu kiem tra" in folded:
        return 6
    if "/ngoai quan/" in folded or "ban ve ngoai quan" in folded:
        return 7
    if "/mtr hoan thanh/" in folded or "mtr hoan thanh" in folded:
        return 8
    if "/pallet/" in folded or "/palet/" in folded or "dong goi pallet" in folded:
        return 10
    if "/carton/" in folded or "dong goi carton" in folded or "dong goi thung carton" in folded:
        return 11
    if "/linh kien/" in folded or "ban ve linh kien" in folded:
        return 9
    if "/lai lich/" in folded or "lai lich" in folded:
        return 0
    return None


def _atomic_write_text(target_path: Path, text: str, encoding: str = "utf-8-sig") -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f"{target_path.name}.{os.getpid()}.part")
    try:
        with tmp_path.open("w", encoding=encoding, newline="") as fh:
            fh.write(text)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


class OfflineCatalogReader:
    """Headless, read-only SQLite data reader for the offline Intramart catalog."""

    def __init__(
        self,
        read_dir: Union[str, Path],
        alt_files_dir: Union[Path, str, None] = None,
    ) -> None:
        self.read_dir = Path(read_dir)
        self.db_path = get_catalog_db_path(self.read_dir)
        self.alt_files_dir: Optional[Path] = (
            Path(alt_files_dir) if alt_files_dir and str(alt_files_dir).strip() else None
        )
        self._alt_filename_cache_key: Optional[Tuple[str, int]] = None
        self._alt_filename_map: Dict[str, Path] = {}
        self._p3_index_cache_key: Optional[Tuple[Any, ...]] = None
        self._p3_base_to_uids: Dict[str, List[str]] = {}
        self._p3_links_by_uid: Dict[str, List[str]] = {}
        self.last_search_has_more: bool = False

    def set_alt_files_dir(self, path: Union[Path, str, None]) -> Optional[Path]:
        """Set or clear optional fallback PDF folder for moved-file resolution."""
        cleaned = str(path or "").strip()
        self.alt_files_dir = Path(cleaned) if cleaned else None
        self._alt_filename_cache_key = None
        self._alt_filename_map = {}
        return self.alt_files_dir

    def _connect_ro(self) -> sqlite3.Connection:
        db_resolved = self.db_path.resolve()
        uri = f"file:{db_resolved.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000;")
        conn.execute("PRAGMA query_only = ON;")
        return conn

    @staticmethod
    def _chunked(seq: Sequence[str], size: int = 450) -> Iterable[Sequence[str]]:
        for idx in range(0, len(seq), size):
            yield seq[idx : idx + size]

    def _fetch_primary_relpaths(
        self, conn: sqlite3.Connection, record_uids: Sequence[str]
    ) -> Dict[str, str]:
        uids = list(dict.fromkeys(str(u) for u in record_uids if u))
        out: Dict[str, str] = {}
        if not uids:
            return out
        tables = self._existing_tables(conn)
        att_cols = self._attachments_columns(conn)
        use_canon = "canonical_files" in tables and "canonical_uid" in att_cols
        for chunk in self._chunked(uids):
            ph = ",".join("?" for _ in chunk)
            if use_canon:
                rows = conn.execute(
                    f"""
                    SELECT
                        a.record_uid,
                        SUBSTR(
                            MIN(
                                CASE
                                    WHEN a.download_status = 'ok' AND COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath, '') != ''
                                    THEN (CASE WHEN UPPER(COALESCE(a.original_filename, '')) LIKE '% REV %' THEN '1|' ELSE '0|' END)
                                         || COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath)
                                    ELSE NULL
                                END
                            ),
                            3
                        ) AS primary_local_relpath
                    FROM attachments a
                    LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid
                    WHERE a.record_uid IN ({ph})
                    GROUP BY a.record_uid
                    """,
                    list(chunk),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT
                        record_uid,
                        SUBSTR(
                            MIN(
                                CASE
                                    WHEN download_status = 'ok' AND COALESCE(local_relpath, '') != ''
                                    THEN (CASE WHEN UPPER(COALESCE(original_filename, '')) LIKE '% REV %' THEN '1|' ELSE '0|' END)
                                         || local_relpath
                                    ELSE NULL
                                END
                            ),
                            3
                        ) AS primary_local_relpath
                    FROM attachments
                    WHERE record_uid IN ({ph})
                    GROUP BY record_uid
                    """,
                    list(chunk),
                ).fetchall()
            for r in rows:
                out[str(r["record_uid"])] = str(r["primary_local_relpath"] or "")
        return out

    def _fetch_attachment_stats_map(
        self, conn: sqlite3.Connection, record_uids: Sequence[str]
    ) -> Dict[str, Tuple[int, int, int, str]]:
        uids = list(dict.fromkeys(str(u) for u in record_uids if u))
        out: Dict[str, Tuple[int, int, int, str]] = {}
        if not uids:
            return out
        tables = self._existing_tables(conn)
        att_cols = self._attachments_columns(conn)
        use_canon = "canonical_files" in tables and "canonical_uid" in att_cols
        for chunk in self._chunked(uids):
            ph = ",".join("?" for _ in chunk)
            if use_canon:
                rows = conn.execute(
                    f"""
                    SELECT
                        a.record_uid,
                        COUNT(*) AS att_total,
                        SUM(CASE WHEN a.download_status = 'ok' THEN 1 ELSE 0 END) AS att_ok,
                        SUM(CASE WHEN a.download_status != 'ok' THEN 1 ELSE 0 END) AS att_failed,
                        SUBSTR(
                            MIN(
                                CASE
                                    WHEN a.download_status = 'ok' AND COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath, '') != ''
                                    THEN (CASE WHEN UPPER(COALESCE(a.original_filename, '')) LIKE '% REV %' THEN '1|' ELSE '0|' END)
                                         || COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath)
                                    ELSE NULL
                                END
                            ),
                            3
                        ) AS primary_local_relpath
                    FROM attachments a
                    LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid
                    WHERE a.record_uid IN ({ph})
                    GROUP BY a.record_uid
                    """,
                    list(chunk),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT
                        record_uid,
                        COUNT(*) AS att_total,
                        SUM(CASE WHEN download_status = 'ok' THEN 1 ELSE 0 END) AS att_ok,
                        SUM(CASE WHEN download_status != 'ok' THEN 1 ELSE 0 END) AS att_failed,
                        SUBSTR(
                            MIN(
                                CASE
                                    WHEN download_status = 'ok' AND COALESCE(local_relpath, '') != ''
                                    THEN (CASE WHEN UPPER(COALESCE(original_filename, '')) LIKE '% REV %' THEN '1|' ELSE '0|' END)
                                         || local_relpath
                                    ELSE NULL
                                END
                            ),
                            3
                        ) AS primary_local_relpath
                    FROM attachments
                    WHERE record_uid IN ({ph})
                    GROUP BY record_uid
                    """,
                    list(chunk),
                ).fetchall()
            for r in rows:
                out[str(r["record_uid"])] = (
                    int(r["att_total"] or 0),
                    int(r["att_ok"] or 0),
                    int(r["att_failed"] or 0),
                    str(r["primary_local_relpath"] or ""),
                )
        return out

    def _existing_tables(self, conn: sqlite3.Connection) -> set[str]:
        return {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }

    def _attachments_columns(self, conn: sqlite3.Connection) -> set[str]:
        return {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(attachments)").fetchall()
        }

    def _record_columns(self, conn: sqlite3.Connection) -> set[str]:
        return {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(catalog_records)").fetchall()
        }

    def _canonical_files_columns(self, conn: sqlite3.Connection) -> set[str]:
        return {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(canonical_files)").fetchall()
        }

    def _normalize_subsystem_filter(self, subsystem_code: Optional[str]) -> str:
        raw = str(subsystem_code or "").strip()
        if not raw or raw.upper() == "ALL":
            return ""
        get_subsystem(raw)  # Rejects excluded or unknown subsystems
        return raw

    @staticmethod
    def _resolve_under_base(base_dir: Path, relpath: Optional[str]) -> Optional[Path]:
        if not relpath or not isinstance(relpath, str):
            return None
        cleaned = relpath.strip()
        if not cleaned:
            return None

        normalized = cleaned.replace("\\", "/")
        if normalized.startswith("/") or normalized.startswith("//"):
            return None
        if len(normalized) >= 2 and normalized[1] == ":" and normalized[0].isalpha():
            return None

        raw_rel = Path(normalized)
        if raw_rel.is_absolute() or ".." in raw_rel.parts:
            return None

        try:
            base_resolved = base_dir.resolve()
            candidate_resolved = (base_resolved / raw_rel).resolve()
            candidate_resolved.relative_to(base_resolved)
        except (ValueError, OSError, RuntimeError):
            return None

        if candidate_resolved == base_resolved:
            return None
        return candidate_resolved

    def _find_in_alt_files_dir(self, normalized_rel: str) -> Optional[Path]:
        if self.alt_files_dir is None or not self.alt_files_dir.is_dir():
            return None

        # 1. Exact relative path under alt_files_dir
        direct = self._resolve_under_base(self.alt_files_dir, normalized_rel)
        if direct is not None and direct.is_file():
            return direct

        # 2. Relative path stripped of shared_files/ or <part>/files/ prefix
        parts = Path(normalized_rel).parts
        stripped_rel = ""
        if len(parts) >= 2 and parts[0].lower() == "shared_files":
            stripped_rel = Path(*parts[1:]).as_posix()
        elif len(parts) >= 3 and parts[1].lower() == "files":
            stripped_rel = Path(*parts[2:]).as_posix()
        if stripped_rel:
            sub_match = self._resolve_under_base(self.alt_files_dir, stripped_rel)
            if sub_match is not None and sub_match.is_file():
                return sub_match

        # 3. Cached filename lookup inside alt_files_dir (bounded & verified inside alt_files_dir)
        fname = Path(normalized_rel).name.lower()
        if not fname:
            return None
        try:
            alt_resolved = self.alt_files_dir.resolve()
            mtime_ns = int(alt_resolved.stat().st_mtime_ns)
        except OSError:
            return None
        cache_key = (str(alt_resolved), mtime_ns)
        if cache_key != self._alt_filename_cache_key:
            fmap: Dict[str, Path] = {}
            for dirpath, _dirnames, filenames in os.walk(alt_resolved):
                for fn in filenames:
                    low = fn.lower()
                    if low not in fmap:
                        cand = (Path(dirpath) / fn).resolve()
                        try:
                            cand.relative_to(alt_resolved)
                            fmap[low] = cand
                        except ValueError:
                            continue
                if len(fmap) >= 50000:
                    break
            self._alt_filename_cache_key = cache_key
            self._alt_filename_map = fmap
        hit = self._alt_filename_map.get(fname)
        if hit is not None and hit.is_file():
            return hit
        return None

    def resolve_safe_path(self, relpath: Optional[str]) -> Optional[Path]:
        """Resolve a relative path safely under read_dir (falling back to alt_files_dir if file moved)."""
        primary = self._resolve_under_base(self.read_dir, relpath)
        if primary is None:
            return None
        if primary.is_file():
            return primary
        if self.alt_files_dir is not None:
            cleaned = str(relpath or "").strip().replace("\\", "/")
            alt_hit = self._find_in_alt_files_dir(cleaned)
            if alt_hit is not None:
                return alt_hit
        return primary

    def status(self) -> Dict[str, Any]:
        """Return directory/database readiness and summary counts without raising."""
        dir_exists = self.read_dir.is_dir()
        db_exists = self.db_path.is_file()
        base: Dict[str, Any] = {
            "read_dir": str(self.read_dir),
            "db_path": str(self.db_path),
            "dir_exists": dir_exists,
            "db_exists": db_exists,
            "ready": False,
            "record_count": 0,
            "attachment_count": 0,
            "cross_link_count": 0,
            "bom_count": 0,
            "equipment_count": 0,
            "canonical_files_count": 0,
            "message": "",
        }
        if not dir_exists:
            base["message"] = (
                f"Chưa tìm thấy dữ liệu tại '{self.read_dir}'. "
                "Thư mục không tồn tại. Vui lòng chọn đúng thư mục dữ liệu hoặc chạy crawler tải dữ liệu."
            )
            return base
        if not db_exists:
            base["message"] = (
                f"Chưa tìm thấy dữ liệu tại '{self.read_dir}' (thiếu catalog_index.sqlite). "
                "Vui lòng chọn đúng thư mục dữ liệu hoặc chạy crawler tải dữ liệu."
            )
            return base

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            required = {"catalog_records", "attachments", "cross_links", "subsystems"}
            missing_tables = sorted(required - tables)
            if missing_tables:
                base["message"] = (
                    f"Cơ sở dữ liệu tại '{self.db_path}' thiếu bảng bắt buộc: {', '.join(missing_tables)}."
                )
                return base

            rec_count = conn.execute("SELECT COUNT(*) FROM catalog_records").fetchone()[0]
            att_count = conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0]
            link_count = conn.execute("SELECT COUNT(*) FROM cross_links").fetchone()[0]
            bom_count = (
                conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0]
                if "bom_items" in tables
                else 0
            )
            equip_count = (
                conn.execute("SELECT COUNT(*) FROM equipment_items").fetchone()[0]
                if "equipment_items" in tables
                else 0
            )
            canon_count = (
                conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0]
                if "canonical_files" in tables
                else 0
            )

            base["ready"] = True
            base["record_count"] = int(rec_count or 0)
            base["attachment_count"] = int(att_count or 0)
            base["cross_link_count"] = int(link_count or 0)
            base["bom_count"] = int(bom_count or 0)
            base["equipment_count"] = int(equip_count or 0)
            base["canonical_files_count"] = int(canon_count or 0)
            base["message"] = (
                f"Sẵn sàng: {base['record_count']} bản ghi, "
                f"{base['attachment_count']} tệp đính kèm, "
                f"{base['cross_link_count']} liên kết chéo, "
                f"{base['bom_count']} BOM, "
                f"{base['equipment_count']} thiết bị."
            )
            return base
        except (sqlite3.Error, OSError) as exc:
            base["message"] = f"Không thể đọc cơ sở dữ liệu tại '{self.db_path}': {exc}"
            return base
        finally:
            if conn is not None:
                conn.close()

    def get_filter_options(self, subsystem_code: str = "") -> Dict[str, List[str]]:
        """Return distinct sorted department and status options for a subsystem or all subsystems."""
        if not self.db_path.is_file():
            return {"departments": [], "statuses": []}

        raw_sub = str(subsystem_code or "").strip()
        if raw_sub and raw_sub.upper() != "ALL":
            if is_excluded_subsystem(raw_sub):
                return {"departments": [], "statuses": []}
            try:
                sub_filter = self._normalize_subsystem_filter(raw_sub)
            except ValueError:
                return {"departments": [], "statuses": []}
        else:
            sub_filter = ""

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            if sub_filter:
                dept_rows = conn.execute(
                    """
                    SELECT DISTINCT department FROM catalog_records
                    WHERE subsystem_code = ? AND TRIM(COALESCE(department, '')) != ''
                    ORDER BY department ASC
                    """,
                    (sub_filter,),
                ).fetchall()
                stat_rows = conn.execute(
                    """
                    SELECT DISTINCT status FROM catalog_records
                    WHERE subsystem_code = ? AND TRIM(COALESCE(status, '')) != ''
                    ORDER BY status ASC
                    """,
                    (sub_filter,),
                ).fetchall()
            else:
                dept_rows = conn.execute(
                    """
                    SELECT DISTINCT department FROM catalog_records
                    WHERE TRIM(COALESCE(department, '')) != ''
                    ORDER BY department ASC
                    """
                ).fetchall()
                stat_rows = conn.execute(
                    """
                    SELECT DISTINCT status FROM catalog_records
                    WHERE TRIM(COALESCE(status, '')) != ''
                    ORDER BY status ASC
                    """
                ).fetchall()
            return {
                "departments": [str(r[0]) for r in dept_rows if r[0]],
                "statuses": [str(r[0]) for r in stat_rows if r[0]],
            }
        except (sqlite3.Error, OSError):
            return {"departments": [], "statuses": []}
        finally:
            if conn is not None:
                conn.close()

    def get_file_extensions(self, subsystem_code: str = "") -> List[str]:
        """Return distinct normalized lowercase file extensions present in attachments."""
        if not self.db_path.is_file():
            return []
        raw_sub = str(subsystem_code or "").strip()
        if raw_sub and raw_sub.upper() != "ALL":
            if is_excluded_subsystem(raw_sub):
                return []
            try:
                sub_filter = self._normalize_subsystem_filter(raw_sub)
            except ValueError:
                return []
        else:
            sub_filter = ""

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            if sub_filter:
                rows = conn.execute(
                    """
                    SELECT DISTINCT LOWER(TRIM(file_ext)) AS ext
                    FROM attachments
                    WHERE subsystem_code = ? AND TRIM(COALESCE(file_ext, '')) != ''
                    ORDER BY ext ASC
                    """,
                    (sub_filter,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT DISTINCT LOWER(TRIM(file_ext)) AS ext
                    FROM attachments
                    WHERE TRIM(COALESCE(file_ext, '')) != ''
                    ORDER BY ext ASC
                    """
                ).fetchall()
            out: List[str] = []
            for r in rows:
                ext = str(r["ext"] or "").strip().lower()
                if ext and not ext.startswith("."):
                    ext = f".{ext}"
                if ext and ext not in out:
                    out.append(ext)
            return out
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def _matching_mtr_norms_for_bom_part(
        self,
        conn: sqlite3.Connection,
        tables: set[str],
        bom_part_query: str,
    ) -> set[str]:
        if "bom_items" not in tables:
            return set()
        tokens = _compile_search_tokens(bom_part_query)
        if not tokens:
            return set()
        where_parts: List[str] = []
        params: List[Any] = []
        for raw_cf, folded_tok, norm_tok in tokens:
            ors = ["COALESCE(search_text_folded, '') = ''"]
            if folded_tok:
                pat_f = f"%{_like_escape(folded_tok.lower())}%"
                ors.append("LOWER(COALESCE(search_text_folded, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_f)
                ors.append("LOWER(COALESCE(comp_name, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_f)
            if norm_tok:
                pat_n = f"%{_like_escape(norm_tok.upper())}%"
                ors.append("comp_code_norm LIKE ? ESCAPE '\\'")
                params.append(pat_n)
                ors.append("part_no_norm LIKE ? ESCAPE '\\'")
                params.append(pat_n)
            elif raw_cf:
                pat_r = f"%{_like_escape(raw_cf)}%"
                ors.append("LOWER(COALESCE(comp_code, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_r)
                ors.append("LOWER(COALESCE(comp_name, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_r)
            where_parts.append(f"({' OR '.join(ors)})")
        where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        rows = conn.execute(
            f"""
            SELECT mtr_code, mtr_code_norm, comp_code, comp_code_norm,
                   comp_name, part_no, part_no_norm, search_text_folded
            FROM bom_items
            {where_sql}
            LIMIT 2000
            """,
            params,
        ).fetchall()
        matched_mtrs: set[str] = set()
        for row in rows:
            code_norms = [
                str(row["comp_code_norm"] or "") or normalize_link_key(str(row["comp_code"] or "")),
                str(row["part_no_norm"] or "") or normalize_link_key(str(row["part_no"] or "")),
            ]
            folded_haystack = " ".join(
                p
                for p in (
                    str(row["search_text_folded"] or ""),
                    fold_vietnamese_text(str(row["comp_code"] or "")),
                    fold_vietnamese_text(str(row["comp_name"] or "")),
                    fold_vietnamese_text(str(row["part_no"] or "")),
                )
                if p
            )
            raw_haystack = " ".join(
                str(row[f] or "") for f in ("comp_code", "comp_name", "part_no")
            ).casefold()
            if _tokens_match(tokens, folded_haystack, code_norms, raw_haystack):
                mtr_n = str(row["mtr_code_norm"] or "") or normalize_link_key(
                    str(row["mtr_code"] or "")
                )
                if mtr_n:
                    matched_mtrs.add(mtr_n)
        return matched_mtrs

    def _record_matches_filters(
        self,
        rec: Dict[str, Any],
        extra_dict: Dict[str, Any],
        specs_norm: Dict[str, str],
        cat_texts: Dict[int, str],
        rec_links: List[Tuple[str, str]],
        compiled_filters: Dict[str, Tuple[str, List[Tuple[str, str, str]]]],
        bom_mtr_norms: Optional[set[str]],
    ) -> bool:
        if bom_mtr_norms is not None:
            if not bom_mtr_norms:
                return False
            rec_mtr_cands = set(_candidate_mtr_norms(str(rec.get("item_code") or "")))
            doc_norm = normalize_link_key(str(rec.get("doc_no") or ""))
            if doc_norm:
                rec_mtr_cands.add(doc_norm)
            if not (rec_mtr_cands & bom_mtr_norms):
                return False

        if not compiled_filters:
            return True

        link_norms = [nk for nk, _ in rec_links if nk]
        link_raw_folded = fold_vietnamese_text(" ".join(rk for _, rk in rec_links if rk))
        cols_dict = extra_dict.get("columns") if isinstance(extra_dict.get("columns"), dict) else {}
        cols_folded = fold_vietnamese_text(
            " ".join(f"{k} {v}" for k, v in cols_dict.items() if v)
        )

        def _cat_text(*slots: int) -> str:
            return " ".join(cat_texts.get(s, "") for s in slots if cat_texts.get(s))

        for fkey, (raw_val, tokens) in compiled_filters.items():
            if not tokens:
                continue
            raw_norm = normalize_link_key(raw_val)
            folded_val = fold_vietnamese_text(raw_val)

            if fkey == "item_code":
                hay = " ".join(
                    p
                    for p in (
                        fold_vietnamese_text(str(rec.get("item_code") or "")),
                        link_raw_folded,
                    )
                    if p
                )
                norms = _candidate_mtr_norms(str(rec.get("item_code") or "")) + link_norms
                if not _tokens_match(tokens, hay, norms, str(rec.get("item_code") or "").casefold()):
                    return False
            elif fkey == "product_standard":
                hay = " ".join(
                    p
                    for p in (
                        _cat_text(1),
                        fold_vietnamese_text(str(rec.get("doc_no") or "")),
                        link_raw_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "quality_standard":
                hay = " ".join(p for p in (_cat_text(5), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "inspection_standard":
                hay = " ".join(p for p in (_cat_text(6), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "cover_drawing":
                hay = " ".join(p for p in (_cat_text(7), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "motor_drawing":
                hay = " ".join(p for p in (_cat_text(8), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "part_drawing":
                hay = " ".join(p for p in (_cat_text(9), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "package_drawing":
                hay = " ".join(
                    p
                    for p in (
                        _cat_text(10),
                        fold_vietnamese_text(str(rec.get("pkg_pallet") or "")),
                        link_raw_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "carton_drawing":
                hay = " ".join(
                    p
                    for p in (
                        _cat_text(11),
                        fold_vietnamese_text(str(rec.get("pkg_carton") or "")),
                        link_raw_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "plot":
                hay = " ".join(p for p in (_cat_text(2), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "operation_exception":
                hay = " ".join(p for p in (_cat_text(4), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "cp_line_change":
                hay = " ".join(p for p in (_cat_text(12), link_raw_folded) if p)
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "cp_line":
                hay = " ".join(
                    p
                    for p in (
                        _cat_text(3, 13),
                        fold_vietnamese_text(str(rec.get("manage_no") or "")),
                        link_raw_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "set_type":
                set_val = fold_vietnamese_text(str(rec.get("set_type") or ""))
                if not _tokens_match(tokens, set_val, [normalize_link_key(str(rec.get("set_type") or ""))]):
                    return False
            elif fkey == "line":
                hay = " ".join(
                    p
                    for p in (
                        fold_vietnamese_text(str(rec.get("department") or "")),
                        fold_vietnamese_text(str(extra_dict.get("line") or "")),
                        cols_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, [normalize_link_key(str(rec.get("department") or ""))]):
                    return False
            elif fkey == "department":
                dept_col_parts = [fold_vietnamese_text(str(rec.get("department") or ""))]
                dept_norms = [normalize_link_key(str(rec.get("department") or ""))]
                raw_cols = extra_dict.get("columns")
                if isinstance(raw_cols, dict):
                    for ck, cv in raw_cols.items():
                        ck_f = fold_vietnamese_text(str(ck))
                        if any(
                            dk in ck_f
                            for dk in (
                                "bo mon",
                                "phong ban",
                                "line",
                                "phong",
                                "dept",
                                "department",
                                "noi phat hanh",
                                "noi ap dung",
                                "bo phan",
                            )
                        ):
                            dept_col_parts.append(fold_vietnamese_text(str(cv or "")))
                            dept_norms.append(normalize_link_key(str(cv or "")))
                hay = " ".join(p for p in dept_col_parts if p)
                if not _tokens_match(tokens, hay, [n for n in dept_norms if n]):
                    return False
            elif fkey == "khsx":
                khsx_raw = fold_vietnamese_text(
                    str(extra_dict.get("khsx") or rec.get("status") or "")
                )
                if folded_val in ("0", "co", "yes"):
                    if khsx_raw not in ("co", "0", "yes", "true"):
                        return False
                elif folded_val in ("1", "khong", "no"):
                    if khsx_raw not in ("khong", "1", "no", "false"):
                        return False
                elif not _tokens_match(tokens, khsx_raw, []):
                    return False
            elif fkey == "status":
                st_folded = fold_vietnamese_text(str(rec.get("status") or ""))
                if not _tokens_match(tokens, st_folded, []):
                    return False
            elif fkey == "rotor":
                rotor_val = specs_norm.get("Mã số rotor") or str(rec.get("manage_no") or "")
                hay = fold_vietnamese_text(f"{rotor_val} {rec.get('manage_no') or ''}")
                norms = [normalize_link_key(rotor_val), normalize_link_key(str(rec.get("manage_no") or ""))]
                if not _tokens_match(tokens, hay, norms):
                    return False
            elif fkey == "product_type":
                ptype = str(rec.get("product_type") or "")
                hay = " ".join(
                    p
                    for p in (
                        fold_vietnamese_text(ptype),
                        fold_vietnamese_text(str(rec.get("title") or "")),
                        fold_vietnamese_text(str(rec.get("spec_summary") or "")),
                        cols_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, [normalize_link_key(ptype)]):
                    return False
            elif fkey == "customer":
                cust = str(rec.get("customer") or "")
                hay = " ".join(
                    p
                    for p in (
                        fold_vietnamese_text(cust),
                        fold_vietnamese_text(str(rec.get("title") or "")),
                        cols_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, [normalize_link_key(cust)]):
                    return False
            elif fkey == "comi":
                val = specs_norm.get("Comi") or ""
                if not _tokens_match(tokens, fold_vietnamese_text(val), [normalize_link_key(val)]):
                    return False
            elif fkey == "copper_wire":
                val = specs_norm.get("Dây đồng") or ""
                if not _tokens_match(tokens, fold_vietnamese_text(val), [normalize_link_key(val)]):
                    return False
            elif fkey == "diameter":
                val = specs_norm.get("Đường kính") or ""
                if not _tokens_match(tokens, fold_vietnamese_text(val), [normalize_link_key(val)]):
                    return False
            elif fkey == "turns":
                val = specs_norm.get("Số vòng dây") or ""
                if not _tokens_match(tokens, fold_vietnamese_text(val), [normalize_link_key(val)]):
                    return False
            elif fkey == "d_v":
                val = specs_norm.get("D_V") or ""
                if not _tokens_match(tokens, fold_vietnamese_text(val), [normalize_link_key(val)]):
                    return False
            elif fkey == "wiring_diagram":
                val = specs_norm.get("Sơ đồ kết dây") or ""
                if not _tokens_match(tokens, fold_vietnamese_text(val), [normalize_link_key(val)]):
                    return False
            elif fkey == "doc_no":
                hay = " ".join(
                    p
                    for p in (
                        fold_vietnamese_text(str(rec.get("doc_no") or "")),
                        fold_vietnamese_text(str(rec.get("manage_no") or "")),
                        fold_vietnamese_text(str(rec.get("item_code") or "")),
                        cols_folded,
                    )
                    if p
                )
                norms = [
                    normalize_link_key(str(rec.get("doc_no") or "")),
                    normalize_link_key(str(rec.get("manage_no") or "")),
                    normalize_link_key(str(rec.get("item_code") or "")),
                ]
                if not _tokens_match(tokens, hay, norms):
                    return False
            elif fkey == "title":
                hay = " ".join(
                    p
                    for p in (
                        fold_vietnamese_text(str(rec.get("title") or "")),
                        fold_vietnamese_text(str(rec.get("spec_summary") or "")),
                        cols_folded,
                    )
                    if p
                )
                if not _tokens_match(tokens, hay, link_norms):
                    return False
            elif fkey == "related_code":
                detail_ids = extra_dict.get("detail_doc_ids") or []
                hay = " ".join(
                    p
                    for p in (
                        link_raw_folded,
                        fold_vietnamese_text(str(rec.get("item_code") or "")),
                        fold_vietnamese_text(str(rec.get("manage_no") or "")),
                        fold_vietnamese_text(str(rec.get("doc_no") or "")),
                        fold_vietnamese_text(str(rec.get("spec_summary") or "")),
                        fold_vietnamese_text(" ".join(str(x) for x in detail_ids)),
                    )
                    if p
                )
                norms = link_norms + [
                    normalize_link_key(str(rec.get("item_code") or "")),
                    normalize_link_key(str(rec.get("manage_no") or "")),
                    normalize_link_key(str(rec.get("doc_no") or "")),
                ]
                if not _tokens_match(tokens, hay, norms):
                    return False
            else:
                hay = fold_vietnamese_text(
                    f"{rec.get('search_text_folded') or ''} {rec.get('extra_json') or ''}"
                )
                if not _tokens_match(tokens, hay, link_norms + ([raw_norm] if raw_norm else [])):
                    return False
        return True

    def search_records(
        self,
        query: str = "",
        department: str = "",
        status: str = "",
        subsystem_code: str = "part1_bo234",
        limit: int = 5000,
        filters: Optional[Dict[str, str]] = None,
        file_ext: str = "",
        file_status: str = "",
        usage_status: str = "",
        khsx_status: str = "",
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Search catalog records across one or ALL subsystems with multi-field + file + lifecycle filters."""
        self.last_search_has_more = False
        sub_filter = self._normalize_subsystem_filter(subsystem_code)

        if not self.db_path.is_file():
            return []

        where_clauses: List[str] = []
        params: List[Any] = []

        if sub_filter:
            where_clauses.append("r.subsystem_code = ?")
            params.append(sub_filter)
        if department:
            where_clauses.append("r.department = ?")
            params.append(department)
        if status and status not in ("Tất cả", "all", "--"):
            where_clauses.append("r.status = ?")
            params.append(status)

        att_conds: List[str] = ["a.record_uid = r.record_uid"]
        clean_ext = str(file_ext or "").strip().lower()
        if clean_ext and clean_ext not in ("tat ca", "tất cả", "all", "--"):
            if not clean_ext.startswith("."):
                clean_ext = f".{clean_ext}"
            att_conds.append("LOWER(TRIM(COALESCE(a.file_ext, ''))) = ?")
            params.append(clean_ext)

        clean_fstat = str(file_status or "").strip()
        clean_fstat_folded = fold_vietnamese_text(clean_fstat)
        if clean_fstat_folded and clean_fstat_folded not in ("tat ca", "all", "--"):
            if clean_fstat_folded in ("ok", "da tai ok", "da tai"):
                att_conds.append("LOWER(COALESCE(a.download_status, '')) = 'ok'")
            elif clean_fstat_folded in ("failed", "not_ok", "chua tai / loi", "loi", "chua tai"):
                att_conds.append("LOWER(COALESCE(a.download_status, '')) != 'ok'")
            else:
                att_conds.append("LOWER(COALESCE(a.download_status, '')) = ?")
                params.append(clean_fstat.lower())

        if len(att_conds) > 1:
            where_clauses.append(f"EXISTS (SELECT 1 FROM attachments a WHERE {' AND '.join(att_conds)})")

        compiled_tokens = _compile_search_tokens(query)
        compiled_filters: Dict[str, Tuple[str, List[Tuple[str, str, str]]]] = {}
        bom_part_query = ""
        if filters:
            for fk, fv in filters.items():
                val_str = str(fv or "").strip()
                if not val_str or fold_vietnamese_text(val_str) in ("tat ca", "all", "--"):
                    continue
                if fk == "bom_part":
                    bom_part_query = val_str
                else:
                    compiled_filters[fk] = (val_str, _compile_search_tokens(val_str))

        for raw_cf, folded_tok, norm_tok in compiled_tokens:
            tok_ors: List[str] = ["COALESCE(r.search_text_folded, '') = ''"]
            if folded_tok:
                pat_fold = f"%{_like_escape(folded_tok.lower())}%"
                tok_ors.append("LOWER(COALESCE(r.search_text_folded, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_fold)
                tok_ors.append("LOWER(COALESCE(r.title, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_fold)
            if norm_tok:
                pat_norm = f"%{_like_escape(norm_tok.upper())}%"
                tok_ors.append(
                    "REPLACE(REPLACE(REPLACE(UPPER(COALESCE(r.item_code, '')), '-', ''), '_', ''), ' ', '') LIKE ? ESCAPE '\\'"
                )
                params.append(pat_norm)
                tok_ors.append(
                    "REPLACE(REPLACE(REPLACE(UPPER(COALESCE(r.doc_no, '')), '-', ''), '_', ''), ' ', '') LIKE ? ESCAPE '\\'"
                )
                params.append(pat_norm)
                tok_ors.append(
                    "EXISTS (SELECT 1 FROM cross_links cl WHERE cl.subsystem_code = r.subsystem_code AND cl.record_uid = r.record_uid AND cl.link_key_norm LIKE ? ESCAPE '\\')"
                )
                params.append(pat_norm)
            elif raw_cf:
                pat_raw = f"%{_like_escape(raw_cf)}%"
                tok_ors.append("LOWER(COALESCE(r.title, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_raw)
                tok_ors.append("LOWER(COALESCE(r.extra_json, '')) LIKE ? ESCAPE '\\'")
                params.append(pat_raw)
            where_clauses.append(f"({' OR '.join(tok_ors)})")

        clean_usage_folded = fold_vietnamese_text(str(usage_status or "").strip())
        if clean_usage_folded in ("tat ca", "all", "--", "tinh trang: tat ca"):
            clean_usage_folded = ""
        clean_khsx_folded = fold_vietnamese_text(str(khsx_status or "").strip())
        if clean_khsx_folded in ("tat ca", "all", "--", "khsx: tat ca"):
            clean_khsx_folded = ""

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        safe_offset = max(0, int(offset or 0))
        sql_limit = ""
        if (
            not compiled_tokens
            and not compiled_filters
            and not bom_part_query
            and not clean_usage_folded
            and not clean_khsx_folded
            and limit
            and limit > 0
        ):
            sql_limit = f"LIMIT {safe_offset + int(limit) + 50}"

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            rec_cols = {
                str(r["name"]) for r in conn.execute("PRAGMA table_info(catalog_records)").fetchall()
            }
            active_order = "COALESCE(r.is_active, 1) DESC, " if "is_active" in rec_cols else ""
            code_nonempty_order = (
                "CASE WHEN COALESCE(NULLIF(TRIM(r.item_code), ''), NULLIF(TRIM(r.doc_no), ''), '') IN ('', '-') THEN 1 ELSE 0 END ASC, "
            )
            sql = f"""
                SELECT
                    r.*,
                    COALESCE(s.name, r.subsystem_code) AS subsystem_name
                FROM catalog_records r
                LEFT JOIN subsystems s ON s.code = r.subsystem_code
                {where_sql}
                ORDER BY {active_order}{code_nonempty_order}r.subsystem_code ASC, COALESCE(NULLIF(TRIM(r.item_code), ''), NULLIF(TRIM(r.doc_no), ''), r.title) ASC, r.updated_at DESC, r.record_uid ASC
                {sql_limit}
            """

            bom_mtr_norms: Optional[set[str]] = None
            if bom_part_query:
                bom_mtr_norms = self._matching_mtr_norms_for_bom_part(conn, tables, bom_part_query)
                if not bom_mtr_norms:
                    return []

            rows = conn.execute(sql, params).fetchall()
            if not rows:
                return []

            need_links_during_filter = bool(compiled_tokens or compiled_filters)
            link_map: Dict[str, List[Tuple[str, str]]] = {}
            if need_links_during_filter:
                candidate_uids = [str(r["record_uid"]) for r in rows]
                for chunk in self._chunked(candidate_uids):
                    ph = ",".join("?" for _ in chunk)
                    if sub_filter:
                        link_rows = conn.execute(
                            f"SELECT record_uid, link_key_norm, COALESCE(link_key_raw, '') AS link_key_raw FROM cross_links WHERE subsystem_code = ? AND record_uid IN ({ph})",
                            [sub_filter, *chunk],
                        ).fetchall()
                    else:
                        link_rows = conn.execute(
                            f"SELECT record_uid, link_key_norm, COALESCE(link_key_raw, '') AS link_key_raw FROM cross_links WHERE record_uid IN ({ph})",
                            list(chunk),
                        ).fetchall()
                    for lr in link_rows:
                        link_map.setdefault(lr["record_uid"], []).append(
                            (str(lr["link_key_norm"] or ""), str(lr["link_key_raw"] or ""))
                        )

            results: List[Dict[str, Any]] = []
            matched_seen = 0
            for row in rows:
                rec = dict(row)
                sub_code = str(rec.get("subsystem_code") or "")
                sub_name = str(rec.get("subsystem_name") or "")
                if sub_code in SUBSYSTEMS and (not sub_name or sub_name == sub_code):
                    sub_name = SUBSYSTEMS[sub_code].name
                    rec["subsystem_name"] = sub_name
                if is_excluded_subsystem(sub_code) or is_excluded_subsystem(sub_name):
                    continue

                extra_dict = _parse_extra_dict(rec.get("extra_json"))
                is_act, khsx_val, doc_stat_val = _derive_record_lifecycle_info(rec, extra_dict)
                rec["is_active"] = is_act
                rec["khsx_status"] = khsx_val
                rec["doc_status"] = doc_stat_val

                if clean_usage_folded:
                    ds_f = fold_vietnamese_text(doc_stat_val)
                    if clean_usage_folded == "dang su dung":
                        if is_act != 1 or any(m in ds_f for m in ("da huy", "khong con su dung", "khong su dung")):
                            continue
                    elif clean_usage_folded == "da huy":
                        if "da huy" not in ds_f and not (is_act == 0 and "khong con su dung" not in ds_f and "khong su dung" not in ds_f):
                            continue
                    elif clean_usage_folded in ("khong con su dung", "khong su dung"):
                        if "khong con su dung" not in ds_f and "khong su dung" not in ds_f and is_act != 0:
                            continue
                    elif clean_usage_folded not in ds_f:
                        continue

                if clean_khsx_folded:
                    if fold_vietnamese_text(khsx_val) != clean_khsx_folded:
                        continue

                rec["product_type"] = _extract_product_type(rec, extra_dict)
                rec["pkg_pallet"] = str(extra_dict.get("pkg_pallet") or "")
                rec["pkg_carton"] = str(extra_dict.get("pkg_carton") or "")
                rec["set_type"] = str(extra_dict.get("set_type") or "")
                rec["customer"] = _extract_customer(rec, extra_dict)

                uid = str(rec["record_uid"])
                rec_links = link_map.get(uid, [])
                norm_keys: List[str] = [nk for nk, _ in rec_links if nk]
                for key_field in ("item_code", "manage_no", "doc_no"):
                    nk = normalize_link_key(str(rec.get(key_field) or ""))
                    if nk:
                        norm_keys.append(nk)

                if compiled_tokens:
                    pre_folded = str(rec.get("search_text_folded") or "")
                    fast_parts = [
                        pre_folded,
                        fold_vietnamese_text(str(rec.get("item_code") or "")),
                        fold_vietnamese_text(str(rec.get("manage_no") or "")),
                        fold_vietnamese_text(str(rec.get("doc_no") or "")),
                        fold_vietnamese_text(str(rec.get("title") or "")),
                        fold_vietnamese_text(str(rec.get("department") or "")),
                        fold_vietnamese_text(str(rec.get("status") or "")),
                    ]
                    if rec_links:
                        fast_parts.append(fold_vietnamese_text(" ".join(raw_k for _, raw_k in rec_links if raw_k)))
                    if not pre_folded:
                        fast_parts.append(fold_vietnamese_text(str(rec.get("spec_summary") or "")))
                        fast_parts.append(fold_vietnamese_text(str(rec.get("extra_json") or "")))
                    folded_haystack = " ".join(p for p in fast_parts if p)
                    raw_haystack = " ".join(
                        str(rec.get(f) or "")
                        for f in ("item_code", "manage_no", "doc_no", "title", "department", "status")
                    ).casefold()
                    if not _tokens_match(compiled_tokens, folded_haystack, norm_keys, raw_haystack):
                        if pre_folded:
                            full_folded = (
                                f"{folded_haystack} "
                                f"{fold_vietnamese_text(str(rec.get('spec_summary') or ''))} "
                                f"{fold_vietnamese_text(str(rec.get('extra_json') or ''))}"
                            )
                            full_raw = f"{raw_haystack} {str(rec.get('spec_summary') or '').casefold()} {str(rec.get('extra_json') or '').casefold()}"
                            if not _tokens_match(compiled_tokens, full_folded, norm_keys, full_raw):
                                continue
                        else:
                            continue

                if compiled_filters or bom_mtr_norms is not None:
                    specs_norm = _normalize_part1_specs(
                        extra_dict.get("specs"), fallback_manage_no=str(rec.get("manage_no") or "")
                    )
                    cat_texts: Dict[int, str] = {}
                    raw_cats = extra_dict.get("categories")
                    if isinstance(raw_cats, list):
                        for cat_obj in raw_cats:
                            if not isinstance(cat_obj, dict):
                                continue
                            slot = _match_part1_category_slot(str(cat_obj.get("category") or ""))
                            for it in cat_obj.get("items") or []:
                                if not isinstance(it, dict):
                                    continue
                                item_slot = slot
                                if item_slot is None:
                                    item_slot = _infer_part1_category_slot_from_url(
                                        str(it.get("source_url") or it.get("local_relpath") or "")
                                    )
                                if item_slot is None:
                                    continue
                                txt_chunk = fold_vietnamese_text(
                                    f"{it.get('doc_label') or ''} {it.get('title') or ''} {it.get('original_filename') or ''}"
                                )
                                if txt_chunk:
                                    cat_texts[item_slot] = (
                                        f"{cat_texts.get(item_slot, '')} {txt_chunk}".strip()
                                    )

                    if not self._record_matches_filters(
                        rec=rec,
                        extra_dict=extra_dict,
                        specs_norm=specs_norm,
                        cat_texts=cat_texts,
                        rec_links=rec_links,
                        compiled_filters=compiled_filters,
                        bom_mtr_norms=bom_mtr_norms,
                    ):
                        continue

                matched_seen += 1
                if matched_seen <= safe_offset:
                    continue
                if limit and limit > 0 and len(results) >= limit:
                    self.last_search_has_more = True
                    break
                results.append(rec)

            if results:
                matched_uids = [str(r["record_uid"]) for r in results]
                att_stats = self._fetch_attachment_stats_map(conn, matched_uids)
                if not need_links_during_filter:
                    for chunk in self._chunked(matched_uids):
                        ph = ",".join("?" for _ in chunk)
                        if sub_filter:
                            link_rows = conn.execute(
                                f"SELECT record_uid, link_key_norm, COALESCE(link_key_raw, '') AS link_key_raw FROM cross_links WHERE subsystem_code = ? AND record_uid IN ({ph})",
                                [sub_filter, *chunk],
                            ).fetchall()
                        else:
                            link_rows = conn.execute(
                                f"SELECT record_uid, link_key_norm, COALESCE(link_key_raw, '') AS link_key_raw FROM cross_links WHERE record_uid IN ({ph})",
                                list(chunk),
                            ).fetchall()
                        for lr in link_rows:
                            link_map.setdefault(lr["record_uid"], []).append(
                                (str(lr["link_key_norm"] or ""), str(lr["link_key_raw"] or ""))
                            )

                for rec in results:
                    uid = str(rec["record_uid"])
                    att_tot, att_ok, att_fail, primary_rel = att_stats.get(uid, (0, 0, 0, ""))
                    rec["attachment_count"] = att_tot
                    rec["attachment_ok_count"] = att_ok
                    rec["attachment_failed_count"] = att_fail
                    rec["primary_local_relpath"] = primary_rel
                    primary_safe = self.resolve_safe_path(primary_rel)
                    rec["primary_abs_path"] = str(primary_safe) if primary_safe is not None else ""

                    rec_links = link_map.get(uid, [])
                    rec["cross_link_keys"] = "; ".join(sorted({nk for nk, _ in rec_links if nk}))

                    raw_safe = self.resolve_safe_path(rec.get("raw_page_relpath"))
                    rec["raw_page_abs_path"] = str(raw_safe) if raw_safe is not None else ""
                    rec["raw_page_exists"] = bool(raw_safe is not None and raw_safe.is_file())

            return results
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def search_bom(
        self,
        query: str = "",
        subsystem_code: str = "part1_bo234",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        """Search bom_items with multi-token Vietnamese/Japanese + normalized code matching."""
        if subsystem_code:
            get_subsystem(subsystem_code)
        if not self.db_path.is_file():
            return []

        compiled_tokens = _compile_search_tokens(query)
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            if "bom_items" not in self._existing_tables(conn):
                return []

            if subsystem_code:
                rows = conn.execute(
                    """
                    SELECT * FROM bom_items
                    WHERE subsystem_code = ?
                    ORDER BY model ASC, mtr_code ASC, comp_code ASC, bom_uid ASC
                    """,
                    (subsystem_code,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM bom_items
                    ORDER BY model ASC, mtr_code ASC, comp_code ASC, bom_uid ASC
                    """
                ).fetchall()

            results: List[Dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                if is_excluded_subsystem(str(item.get("subsystem_code") or "")):
                    continue

                if compiled_tokens:
                    code_norms = [
                        str(item.get("model_norm") or "") or normalize_link_key(str(item.get("model") or "")),
                        str(item.get("mtr_code_norm") or "") or normalize_link_key(str(item.get("mtr_code") or "")),
                        str(item.get("part_no_norm") or "") or normalize_link_key(str(item.get("part_no") or "")),
                        str(item.get("comp_code_norm") or "") or normalize_link_key(str(item.get("comp_code") or "")),
                    ]
                    code_norms = [c for c in code_norms if c]

                    folded_parts = [
                        str(item.get("search_text_folded") or ""),
                        fold_vietnamese_text(str(item.get("model") or "")),
                        fold_vietnamese_text(str(item.get("mtr_code") or "")),
                        fold_vietnamese_text(str(item.get("part_no") or "")),
                        fold_vietnamese_text(str(item.get("mtr_desc") or "")),
                        fold_vietnamese_text(str(item.get("comp_code") or "")),
                        fold_vietnamese_text(str(item.get("comp_name") or "")),
                        fold_vietnamese_text(str(item.get("customer_code") or "")),
                        fold_vietnamese_text(str(item.get("customer_name") or "")),
                        fold_vietnamese_text(str(item.get("pm_level") or "")),
                    ]
                    folded_haystack = " ".join(p for p in folded_parts if p)
                    raw_haystack = " ".join(
                        str(item.get(f) or "")
                        for f in (
                            "model",
                            "mtr_code",
                            "part_no",
                            "mtr_desc",
                            "comp_code",
                            "comp_name",
                            "customer_code",
                            "customer_name",
                            "pm_level",
                        )
                    ).casefold()

                    if not _tokens_match(compiled_tokens, folded_haystack, code_norms, raw_haystack):
                        continue

                results.append(item)
                if limit and limit > 0 and len(results) >= limit:
                    break
            return results
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def search_equipment(
        self,
        query: str = "",
        subsystem_code: str = "part1_bo234",
        limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        """Search equipment_items with multi-token Vietnamese/Japanese + normalized code matching."""
        if subsystem_code:
            get_subsystem(subsystem_code)
        if not self.db_path.is_file():
            return []

        compiled_tokens = _compile_search_tokens(query)
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            if "equipment_items" not in self._existing_tables(conn):
                return []

            if subsystem_code:
                rows = conn.execute(
                    """
                    SELECT * FROM equipment_items
                    WHERE subsystem_code = ?
                    ORDER BY process_code ASC, device_code ASC, device_name ASC, equip_uid ASC
                    """,
                    (subsystem_code,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM equipment_items
                    ORDER BY process_code ASC, device_code ASC, device_name ASC, equip_uid ASC
                    """
                ).fetchall()

            results: List[Dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                if is_excluded_subsystem(str(item.get("subsystem_code") or "")):
                    continue

                if compiled_tokens:
                    code_norms = [
                        str(item.get("process_code_norm") or "")
                        or normalize_link_key(str(item.get("process_code") or "")),
                        str(item.get("device_code_norm") or "")
                        or normalize_link_key(str(item.get("device_code") or "")),
                    ]
                    code_norms = [c for c in code_norms if c]

                    folded_parts = [
                        str(item.get("search_text_folded") or ""),
                        fold_vietnamese_text(str(item.get("equip_id") or "")),
                        fold_vietnamese_text(str(item.get("process_code") or "")),
                        fold_vietnamese_text(str(item.get("process_name") or "")),
                        fold_vietnamese_text(str(item.get("device_name") or "")),
                        fold_vietnamese_text(str(item.get("device_code") or "")),
                        fold_vietnamese_text(str(item.get("note") or "")),
                        fold_vietnamese_text(str(item.get("quantity") or "")),
                    ]
                    folded_haystack = " ".join(p for p in folded_parts if p)
                    raw_haystack = " ".join(
                        str(item.get(f) or "")
                        for f in (
                            "equip_id",
                            "process_code",
                            "process_name",
                            "device_name",
                            "device_code",
                            "note",
                            "quantity",
                        )
                    ).casefold()

                    if not _tokens_match(compiled_tokens, folded_haystack, code_norms, raw_haystack):
                        continue

                results.append(item)
                if limit and limit > 0 and len(results) >= limit:
                    break
            return results
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def _get_part3_lookup_index(
        self, conn: sqlite3.Connection
    ) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
        """Build or reuse a lightweight Part 3 base-code -> record_uid map invalidated on DB write."""
        try:
            st = self.db_path.stat()
            wal_path = self.db_path.with_name(self.db_path.name + "-wal")
            wal_st = wal_path.stat() if wal_path.is_file() else None
            cache_key: Optional[Tuple[Any, ...]] = (
                str(self.db_path.resolve()),
                int(st.st_mtime_ns),
                int(st.st_size),
                int(wal_st.st_mtime_ns) if wal_st else 0,
                int(wal_st.st_size) if wal_st else 0,
            )
        except OSError:
            cache_key = None

        if cache_key is not None and cache_key == self._p3_index_cache_key:
            return self._p3_base_to_uids, self._p3_links_by_uid

        base_to_uids: Dict[str, List[str]] = {}
        links_by_uid: Dict[str, List[str]] = {}

        xl_rows = conn.execute(
            "SELECT record_uid, link_key_norm FROM cross_links WHERE subsystem_code = 'part3_banve'"
        ).fetchall()
        for lr in xl_rows:
            uid = str(lr["record_uid"] or "")
            lk = str(lr["link_key_norm"] or "")
            if uid and lk:
                links_by_uid.setdefault(uid, []).append(lk)

        rec_cols = {
            str(r["name"]) for r in conn.execute("PRAGMA table_info(catalog_records)").fetchall()
        }
        p3_order = "ORDER BY COALESCE(is_active, 1) DESC, doc_no ASC, item_code ASC" if "is_active" in rec_cols else "ORDER BY doc_no ASC, item_code ASC"
        rec_rows = conn.execute(
            f"SELECT record_uid, item_code, manage_no, doc_no FROM catalog_records WHERE subsystem_code = 'part3_banve' {p3_order}"
        ).fetchall()
        for rr in rec_rows:
            uid = str(rr["record_uid"] or "")
            if not uid:
                continue
            seen_for_rec: set[str] = set()
            for fv in (rr["item_code"], rr["manage_no"], rr["doc_no"]):
                for b in _extract_drawing_base_codes(str(fv or "")):
                    seen_for_rec.add(b)
            for lk in links_by_uid.get(uid, ()):
                for b in _extract_drawing_base_codes(lk):
                    seen_for_rec.add(b)
            for b in seen_for_rec:
                base_to_uids.setdefault(b, []).append(uid)

        self._p3_index_cache_key = cache_key
        self._p3_base_to_uids = base_to_uids
        self._p3_links_by_uid = links_by_uid
        return base_to_uids, links_by_uid

    def _find_part3_drawings_conn(
        self,
        conn: sqlite3.Connection,
        component_codes: List[str],
    ) -> List[Dict[str, Any]]:
        """Find Part 3 (`Bản vẽ linh kiện`) records via cached Part 3 base-code index (<1ms after warm-up)."""
        target_bases: set[str] = set()
        for raw_c in component_codes:
            for b in _extract_drawing_base_codes(raw_c):
                if b:
                    target_bases.add(b)
        if not target_bases:
            return []

        base_to_uids, links_by_uid = self._get_part3_lookup_index(conn)
        shared_keys = target_bases & set(base_to_uids.keys())
        if not shared_keys:
            return []

        candidate_uids: List[str] = []
        seen_cand: set[str] = set()
        for bk in sorted(shared_keys):
            for uid in base_to_uids[bk]:
                if uid not in seen_cand:
                    seen_cand.add(uid)
                    candidate_uids.append(uid)
                    if len(candidate_uids) >= 150:
                        break
            if len(candidate_uids) >= 150:
                break

        rows: List[sqlite3.Row] = []
        for chunk in self._chunked(candidate_uids):
            ph = ",".join("?" for _ in chunk)
            rows.extend(
                conn.execute(
                    f"""
                    SELECT r.*, COALESCE(s.name, r.subsystem_code) AS subsystem_name
                    FROM catalog_records r
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE r.subsystem_code = 'part3_banve' AND r.record_uid IN ({ph})
                    """,
                    list(chunk),
                ).fetchall()
            )

        matches: List[Dict[str, Any]] = []
        for row in rows:
            rec = dict(row)
            uid = str(rec["record_uid"])
            rec_bases: set[str] = set()
            for field_val in (rec.get("item_code"), rec.get("manage_no"), rec.get("doc_no")):
                for b in _extract_drawing_base_codes(str(field_val or "")):
                    rec_bases.add(b)
            for lk in links_by_uid.get(uid, []):
                for b in _extract_drawing_base_codes(lk):
                    rec_bases.add(b)

            shared = sorted(target_bases & rec_bases)
            if not shared:
                continue

            rec["matched_key"] = shared[0]
            rec["match_reason"] = f"Khớp mã bản vẽ linh kiện {shared[0]}"
            extra_d = _parse_extra_dict(rec.get("extra_json"))
            ia, ks, ds = _derive_record_lifecycle_info(rec, extra_d)
            rec["is_active"] = ia
            rec["khsx_status"] = ks
            rec["doc_status"] = ds
            matches.append(rec)

        if matches:
            rel_map = self._fetch_primary_relpaths(conn, [str(m["record_uid"]) for m in matches])
            for m in matches:
                rel = rel_map.get(str(m["record_uid"]), "")
                m["primary_local_relpath"] = rel
                safe_p = self.resolve_safe_path(rel)
                m["primary_abs_path"] = str(safe_p) if safe_p is not None else ""
                m["file_exists"] = bool(safe_p is not None and safe_p.is_file())

        # Fallback to Part 1 Category 10 (`BanVeLinhKien`) when Part 3 has no downloaded file on disk
        if target_bases and not any(m.get("file_exists") for m in matches):
            p1_bvlk_rows = conn.execute(
                """
                SELECT a.record_uid, a.original_filename, a.local_relpath, r.item_code, r.doc_no, r.title
                FROM attachments a
                JOIN catalog_records r ON r.record_uid = a.record_uid
                WHERE a.subsystem_code = 'part1_bo234'
                  AND a.download_status = 'ok'
                  AND LOWER(COALESCE(a.local_relpath, '')) LIKE '%banvelinhkien/%'
                """
            ).fetchall()
            for pr in p1_bvlk_rows:
                stem = Path(str(pr["original_filename"] or pr["local_relpath"] or "")).stem
                stem_bases = set(_extract_drawing_base_codes(stem))
                shared_fb = sorted(target_bases & stem_bases)
                if not shared_fb:
                    continue
                rel_fb = str(pr["local_relpath"] or "")
                safe_fb = self.resolve_safe_path(rel_fb)
                if safe_fb is not None and safe_fb.is_file():
                    matches.append(
                        {
                            "record_uid": str(pr["record_uid"] or ""),
                            "subsystem_code": "part1_bo234",
                            "subsystem_name": SUBSYSTEMS["part1_bo234"].name,
                            "item_code": stem,
                            "manage_no": str(pr["item_code"] or ""),
                            "doc_no": stem,
                            "title": f"{stem} (từ Bộ 2.3.4 điểm: {pr['item_code'] or ''})",
                            "status": "Đang sử dụng",
                            "is_active": 1,
                            "doc_status": "Đang sử dụng",
                            "matched_key": shared_fb[0],
                            "match_reason": f"Bản vẽ linh kiện từ Bộ 2.3.4 điểm ({shared_fb[0]})",
                            "primary_local_relpath": rel_fb,
                            "primary_abs_path": str(safe_fb),
                            "file_exists": True,
                        }
                    )
                    break

        matches.sort(
            key=lambda r: (
                0 if r.get("file_exists") else 1,
                0 if int(r.get("is_active") or 0) == 1 else 1,
                str(r.get("doc_no") or ""),
                str(r.get("item_code") or ""),
            )
        )
        return matches

    def find_part3_drawing_for_component(
        self,
        comp_code: str,
        extra_hint: str = "",
    ) -> List[Dict[str, Any]]:
        """Public helper finding Part 3 drawings matching a component/drawing code (e.g. 10-JFAAA-A11 <-> 10-JFAAA-A)."""
        if not self.db_path.is_file():
            return []
        cands = [c for c in (comp_code, extra_hint) if str(c or "").strip()]
        if not cands:
            return []
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            return self._find_part3_drawings_conn(conn, cands)
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def find_bom_motors_for_component(self, comp_code: str) -> List[Dict[str, Any]]:
        """Find BOM entries and Part 1 motor records using SQL filtering (no full-table scan)."""
        if not self.db_path.is_file() or not str(comp_code or "").strip():
            return []
        target_bases = set(_extract_drawing_base_codes(comp_code))
        tokens = _compile_search_tokens(comp_code)
        min_needles = _minimal_base_needles(list(target_bases))

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            if "bom_items" not in tables:
                return []

            # Fast path: exact indexed hit on bom_items.comp_code_norm first
            bom_rows: List[sqlite3.Row] = []
            if target_bases:
                sorted_bases = sorted(target_bases)[:40]
                ph = ",".join("?" for _ in sorted_bases)
                bom_rows = conn.execute(
                    f"SELECT * FROM bom_items WHERE comp_code_norm IN ({ph}) ORDER BY model ASC, mtr_code ASC LIMIT 300",
                    sorted_bases,
                ).fetchall()

            if not bom_rows:
                bom_ors: List[str] = []
                bom_params: List[Any] = []
                if target_bases:
                    sorted_bases = sorted(target_bases)[:40]
                    ph = ",".join("?" for _ in sorted_bases)
                    bom_ors.append(f"part_no_norm IN ({ph})")
                    bom_params.extend(sorted_bases)
                for nb in min_needles[:15]:
                    pat_u = f"%{_like_escape(nb)}%"
                    pat_l = f"%{_like_escape(nb.lower())}%"
                    bom_ors.append(
                        "(comp_code_norm LIKE ? ESCAPE '\\' OR part_no_norm LIKE ? ESCAPE '\\' OR search_text_folded LIKE ? ESCAPE '\\')"
                    )
                    bom_params.extend([pat_u, pat_u, pat_l])
                for raw_cf, folded_tok, norm_tok in tokens:
                    if norm_tok:
                        pat_n = f"%{_like_escape(norm_tok)}%"
                        bom_ors.append(
                            "(comp_code_norm LIKE ? ESCAPE '\\' OR part_no_norm LIKE ? ESCAPE '\\')"
                        )
                        bom_params.extend([pat_n, pat_n])
                    if folded_tok:
                        pat_f = f"%{_like_escape(folded_tok.lower())}%"
                        bom_ors.append(
                            "(search_text_folded LIKE ? ESCAPE '\\' OR comp_name LIKE ? ESCAPE '\\')"
                        )
                        bom_params.extend([pat_f, pat_f])
                    elif raw_cf:
                        pat_r = f"%{_like_escape(raw_cf)}%"
                        bom_ors.append(
                            "(comp_code LIKE ? ESCAPE '\\' OR comp_name LIKE ? ESCAPE '\\')"
                        )
                        bom_params.extend([pat_r, pat_r])

                bom_where = f"WHERE {' OR '.join(bom_ors)}" if bom_ors else ""
                bom_rows = conn.execute(
                    f"SELECT * FROM bom_items {bom_where} ORDER BY model ASC, mtr_code ASC LIMIT 300",
                    bom_params,
                ).fetchall()

            matched_mtr_norms: Dict[str, Dict[str, Any]] = {}
            for row in bom_rows:
                item = dict(row)
                row_bases: set[str] = set()
                for f in ("comp_code_norm", "comp_code", "part_no_norm", "part_no"):
                    for b in _extract_drawing_base_codes(str(item.get(f) or "")):
                        row_bases.add(b)
                folded_hay = fold_vietnamese_text(
                    f"{item.get('comp_code') or ''} {item.get('part_no') or ''} {item.get('comp_name') or ''}"
                )
                if not (target_bases & row_bases) and not _tokens_match(tokens, folded_hay, list(row_bases)):
                    continue
                mtr_n = str(item.get("mtr_code_norm") or "") or normalize_link_key(str(item.get("mtr_code") or ""))
                if mtr_n and mtr_n not in matched_mtr_norms:
                    matched_mtr_norms[mtr_n] = item

            if not matched_mtr_norms:
                return []

            p1_rows: List[sqlite3.Row] = []
            seen_p1_uids: set[str] = set()
            mtr_list = sorted(matched_mtr_norms.keys())
            for m_chunk in self._chunked(mtr_list, size=20):
                or_parts: List[str] = []
                p_params: List[Any] = ["part1_bo234"]
                ph = ",".join("?" for _ in m_chunk)
                or_parts.append(f"item_code IN ({ph})")
                p_params.extend(m_chunk)
                or_parts.append(f"doc_no IN ({ph})")
                p_params.extend(m_chunk)
                for mtr_n in m_chunk:
                    pat_u = f"%{_like_escape(mtr_n)}%"
                    pat_l = f"%{_like_escape(mtr_n.lower())}%"
                    or_parts.append(
                        "(item_code LIKE ? ESCAPE '\\' OR doc_no LIKE ? ESCAPE '\\' OR LOWER(COALESCE(search_text_folded, '')) LIKE ? ESCAPE '\\')"
                    )
                    p_params.extend([pat_u, pat_u, pat_l])
                batch = conn.execute(
                    f"""
                    SELECT * FROM catalog_records
                    WHERE subsystem_code = ?
                      AND ({' OR '.join(or_parts)})
                    ORDER BY item_code ASC
                    LIMIT 100
                    """,
                    p_params,
                ).fetchall()
                for pr in batch:
                    uid = str(pr["record_uid"] or "")
                    if uid and uid not in seen_p1_uids:
                        seen_p1_uids.add(uid)
                        p1_rows.append(pr)
                        if len(p1_rows) >= 100:
                            break
                if len(p1_rows) >= 100:
                    break

            results: List[Dict[str, Any]] = []
            for r in p1_rows:
                rec = dict(r)
                cands = set(_candidate_mtr_norms(str(rec.get("item_code") or "")))
                doc_n = normalize_link_key(str(rec.get("doc_no") or ""))
                if doc_n:
                    cands.add(doc_n)
                hit_mtrs = sorted(cands & set(matched_mtr_norms.keys()))
                if not hit_mtrs:
                    continue
                bm = matched_mtr_norms[hit_mtrs[0]]
                extra_d = _parse_extra_dict(rec.get("extra_json"))
                rec["product_type"] = _extract_product_type(rec, extra_d)
                rec["customer"] = _extract_customer(rec, extra_d)
                rec["bom_comp_code"] = bm.get("comp_code") or comp_code
                rec["bom_comp_name"] = bm.get("comp_name") or ""
                rec["match_reason"] = f"Motor dùng LK {bm.get('comp_code') or comp_code} (MTR {hit_mtrs[0]})"
                results.append(rec)

            if results:
                rel_map = self._fetch_primary_relpaths(conn, [str(r["record_uid"]) for r in results])
                for rec in results:
                    rel = rel_map.get(str(rec["record_uid"]), "")
                    rec["primary_local_relpath"] = rel
                    safe_p = self.resolve_safe_path(rel)
                    rec["primary_abs_path"] = str(safe_p) if safe_p is not None else ""
                    rec["file_exists"] = bool(safe_p is not None and safe_p.is_file())
            return results
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def _find_bom_and_equipment_matches(
        self,
        conn: sqlite3.Connection,
        tables: set[str],
        item_code: str,
        product_type: str = "",
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        bom_matches: List[Dict[str, Any]] = []
        equipment_matches: List[Dict[str, Any]] = []

        mtr_norms = _candidate_mtr_norms(item_code)
        ptype_norm = normalize_link_key(product_type)

        if "bom_items" in tables:
            if mtr_norms:
                placeholders = ",".join("?" for _ in mtr_norms)
                bom_rows = conn.execute(
                    f"""
                    SELECT * FROM bom_items
                    WHERE mtr_code_norm IN ({placeholders})
                    ORDER BY model ASC, mtr_code ASC, comp_code ASC
                    LIMIT 500
                    """,
                    mtr_norms,
                ).fetchall()
                bom_matches = [dict(r) for r in bom_rows]
            if not bom_matches and ptype_norm:
                bom_rows = conn.execute(
                    """
                    SELECT * FROM bom_items
                    WHERE model_norm = ?
                    ORDER BY model ASC, mtr_code ASC, comp_code ASC
                    LIMIT 500
                    """,
                    (ptype_norm,),
                ).fetchall()
                bom_matches = [dict(r) for r in bom_rows]

            # Enrich each BOM component with Part 3 drawing status
            if bom_matches:
                comp_codes = []
                for bm in bom_matches:
                    if bm.get("comp_code"):
                        comp_codes.append(str(bm["comp_code"]))
                    if bm.get("part_no"):
                        comp_codes.append(str(bm["part_no"]))
                p3_list = self._find_part3_drawings_conn(conn, comp_codes) if comp_codes else []
                p3_by_base: Dict[str, Dict[str, Any]] = {}
                for p3 in p3_list:
                    for fv in (p3.get("item_code"), p3.get("manage_no"), p3.get("doc_no"), p3.get("matched_key")):
                        for b in _extract_drawing_base_codes(str(fv or "")):
                            p3_by_base.setdefault(b, p3)
                for bm in bom_matches:
                    matched_p3: Optional[Dict[str, Any]] = None
                    for f in ("comp_code", "part_no"):
                        for b in _extract_drawing_base_codes(str(bm.get(f) or "")):
                            if b in p3_by_base:
                                matched_p3 = p3_by_base[b]
                                break
                        if matched_p3 is not None:
                            break
                    if matched_p3 is not None:
                        bm["part3_record_uid"] = matched_p3.get("record_uid") or ""
                        bm["part3_doc_no"] = matched_p3.get("doc_no") or matched_p3.get("item_code") or ""
                        bm["part3_abs_path"] = matched_p3.get("primary_abs_path") or ""
                        bm["part3_file_exists"] = bool(matched_p3.get("file_exists"))
                    else:
                        bm["part3_record_uid"] = ""
                        bm["part3_doc_no"] = ""
                        bm["part3_abs_path"] = ""
                        bm["part3_file_exists"] = False

        if "equipment_items" in tables and (ptype_norm or item_code):
            if ptype_norm:
                eq_rows = conn.execute(
                    """
                    SELECT * FROM equipment_items
                    WHERE process_code_norm = ?
                    ORDER BY process_code ASC, device_code ASC, device_name ASC
                    LIMIT 500
                    """,
                    (ptype_norm,),
                ).fetchall()
                equipment_matches = [dict(r) for r in eq_rows]

            if not equipment_matches:
                # Motor-family prefix fallback (e.g. RS385PH -> RS385, FC140RE -> FC140, RZ54AXA -> RZ54)
                fam_prefixes: List[str] = []
                for src_code in (ptype_norm, normalize_link_key(item_code)):
                    if not src_code:
                        continue
                    compact_c = re.sub(r"[^A-Z0-9]+", "", src_code)
                    m_fam = _MOTOR_FAMILY_PREFIX_RE.match(compact_c)
                    if m_fam:
                        fp = m_fam.group(1)
                        if len(fp) >= 4 and fp not in fam_prefixes:
                            fam_prefixes.append(fp)
                    elif len(compact_c) >= 5 and compact_c[:5] not in fam_prefixes:
                        fam_prefixes.append(compact_c[:5])
                if fam_prefixes:
                    eq_ors: List[str] = []
                    eq_params: List[str] = []
                    for fp in fam_prefixes[:4]:
                        eq_ors.append("process_code_norm = ?")
                        eq_params.append(fp)
                        eq_ors.append("process_code_norm LIKE ? ESCAPE '\\'")
                        eq_params.append(f"{_like_escape(fp)}%")
                    eq_rows = conn.execute(
                        f"""
                        SELECT * FROM equipment_items
                        WHERE {' OR '.join(eq_ors)}
                        ORDER BY process_code ASC, device_code ASC, device_name ASC
                        LIMIT 500
                        """,
                        eq_params,
                    ).fetchall()
                    equipment_matches = [dict(r) for r in eq_rows]

        return bom_matches, equipment_matches

    def get_smart_links_for_record(
        self,
        record_uid: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Compute deep bidirectional smart links across Parts 1..10, BOM, and Equipment (fast indexed SQL)."""
        empty: Dict[str, Any] = {
            "record": None,
            "groups": {
                "part1": [],
                "bom": [],
                "equipment": [],
                "parts2_to_10": [],
                "by_subsystem": {},
            },
            "all_links": [],
        }
        if detail is None:
            detail = self.get_record_detail(record_uid)
        if detail is None:
            return empty

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)

            src_sub = str(detail.get("subsystem_code") or "")
            item_code = str(detail.get("item_code") or "")
            manage_no = str(detail.get("manage_no") or "")
            doc_no = str(detail.get("doc_no") or "")
            product_type = str(detail.get("product_type") or "")
            dept = str(detail.get("department") or "")
            specs_norm = _normalize_part1_specs(
                (detail.get("extra") or {}).get("specs") if isinstance(detail.get("extra"), dict) else {},
                fallback_manage_no=manage_no,
            )
            rotor_code = specs_norm.get("Mã số rotor") or manage_no

            mtr_norms = set(_candidate_mtr_norms(item_code))
            core_codes = set(_extract_core_codes(item_code) + _extract_core_codes(doc_no))
            ptype_norm = normalize_link_key(product_type)
            drawing_bases = set(
                _extract_drawing_base_codes(item_code)
                + _extract_drawing_base_codes(doc_no)
                + _extract_drawing_base_codes(manage_no)
                + _extract_drawing_base_codes(rotor_code)
            )

            bom_matches = detail.get("matching_bom") or []
            for bm in bom_matches:
                for bf in ("comp_code", "part_no"):
                    for b in _extract_drawing_base_codes(str(bm.get(bf) or "")):
                        drawing_bases.add(b)

            # 1. Direct cross_links matches using idx_cross_links_record + idx_cross_links_norm (NO att_agg!)
            if src_sub:
                cross_rows = conn.execute(
                    """
                    SELECT DISTINCT
                        dst.link_key_norm,
                        r.record_uid,
                        r.subsystem_code,
                        COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                        r.item_code,
                        r.manage_no,
                        r.doc_no,
                        r.title,
                        r.department,
                        r.status,
                        r.extra_json
                    FROM cross_links src
                    JOIN cross_links dst ON dst.link_key_norm = src.link_key_norm
                    JOIN catalog_records r ON r.record_uid = dst.record_uid
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE src.subsystem_code = ? AND src.record_uid = ? AND dst.record_uid != ?
                    LIMIT 150
                    """,
                    (src_sub, record_uid, record_uid),
                ).fetchall()
            else:
                cross_rows = conn.execute(
                    """
                    SELECT DISTINCT
                        dst.link_key_norm,
                        r.record_uid,
                        r.subsystem_code,
                        COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                        r.item_code,
                        r.manage_no,
                        r.doc_no,
                        r.title,
                        r.department,
                        r.status,
                        r.extra_json
                    FROM cross_links src
                    JOIN cross_links dst ON dst.link_key_norm = src.link_key_norm
                    JOIN catalog_records r ON r.record_uid = dst.record_uid
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE src.record_uid = ? AND dst.record_uid != ?
                    LIMIT 150
                    """,
                    (record_uid, record_uid),
                ).fetchall()

            seen_uids: Dict[str, Dict[str, Any]] = {}

            def _register_candidate(rec_dict: Dict[str, Any], reason: str) -> None:
                uid = str(rec_dict.get("record_uid") or "")
                sub_code = str(rec_dict.get("subsystem_code") or "")
                sub_name = str(rec_dict.get("subsystem_name") or "")
                if not uid or uid == record_uid or is_excluded_subsystem(sub_code) or is_excluded_subsystem(sub_name):
                    return
                if sub_code in SUBSYSTEMS and (not sub_name or sub_name == sub_code):
                    sub_name = SUBSYSTEMS[sub_code].name
                if uid in seen_uids:
                    existing_reason = seen_uids[uid]["match_reason"]
                    if reason not in existing_reason:
                        seen_uids[uid]["match_reason"] = f"{existing_reason}; {reason}"
                    return
                seen_uids[uid] = {
                    "target_subsystem": sub_code,
                    "target_subsystem_name": sub_name,
                    "target_record_uid": uid,
                    "item_code": str(rec_dict.get("item_code") or ""),
                    "manage_no": str(rec_dict.get("manage_no") or ""),
                    "doc_no": str(rec_dict.get("doc_no") or ""),
                    "title": str(rec_dict.get("title") or ""),
                    "status": str(rec_dict.get("status") or ""),
                    "match_reason": reason,
                    "primary_abs_path": str(rec_dict.get("primary_abs_path") or ""),
                    "file_exists": bool(rec_dict.get("file_exists", False)),
                }

            for cr in cross_rows:
                d = dict(cr)
                _register_candidate(d, f"Liên kết mã {d.get('link_key_norm')}")

            # 2. Targeted candidate queries (NO full-table catalog_records scan / NO att_agg!)
            candidate_rows: Dict[str, Dict[str, Any]] = {}

            def _collect_sql_rows(sql_stmt: str, sql_params: Sequence[Any]) -> None:
                for row in conn.execute(sql_stmt, sql_params).fetchall():
                    d = dict(row)
                    u = str(d.get("record_uid") or "")
                    if u and u != record_uid and u not in candidate_rows:
                        candidate_rows[u] = d

            code_needles = sorted(mtr_norms | core_codes)
            if code_needles:
                # 2a. cross_links indexed lookup on norm keys
                for chunk in self._chunked(code_needles):
                    ph = ",".join("?" for _ in chunk)
                    _collect_sql_rows(
                        f"""
                        SELECT DISTINCT
                            r.record_uid, r.subsystem_code, COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                            r.item_code, r.manage_no, r.doc_no, r.title, r.department, r.status, r.extra_json
                        FROM cross_links cl
                        JOIN catalog_records r ON r.record_uid = cl.record_uid
                        LEFT JOIN subsystems s ON s.code = r.subsystem_code
                        WHERE cl.link_key_norm IN ({ph}) AND r.record_uid != ?
                        LIMIT 120
                        """,
                        [*chunk, record_uid],
                    )

                # 2b. catalog_records targeted filter for mtr_norms & core_codes
                for n_chunk in self._chunked(code_needles, size=15):
                    or_parts: List[str] = []
                    c_params: List[Any] = [record_uid]
                    for nd in n_chunk:
                        pat_u = f"%{_like_escape(nd)}%"
                        pat_l = f"%{_like_escape(nd.lower())}%"
                        or_parts.append(
                            "(r.item_code LIKE ? ESCAPE '\\' OR r.doc_no LIKE ? ESCAPE '\\' OR r.manage_no LIKE ? ESCAPE '\\' OR r.title LIKE ? ESCAPE '\\' OR r.search_text_folded LIKE ? ESCAPE '\\')"
                        )
                        c_params.extend([pat_u, pat_u, pat_u, pat_u, pat_l])
                    _collect_sql_rows(
                        f"""
                        SELECT
                            r.record_uid, r.subsystem_code, COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                            r.item_code, r.manage_no, r.doc_no, r.title, r.department, r.status, r.extra_json
                        FROM catalog_records r
                        LEFT JOIN subsystems s ON s.code = r.subsystem_code
                        WHERE r.record_uid != ?
                          AND ({' OR '.join(or_parts)})
                        LIMIT 120
                        """,
                        c_params,
                    )

            # 2c. Reuse cached _find_part3_drawings_conn for drawing_bases
            if drawing_bases:
                for p3_rec in self._find_part3_drawings_conn(conn, sorted(drawing_bases)):
                    _register_candidate(
                        p3_rec,
                        str(p3_rec.get("match_reason") or f"Khớp mã bản vẽ linh kiện {p3_rec.get('matched_key') or ''}").strip(),
                    )

            # 2d. Targeted product_type lookup (Parts 2..10 prioritized first, then Part 1 fallback)
            if ptype_norm:
                ptype_folded = fold_vietnamese_text(product_type) or ptype_norm.lower()
                pat_pt_l = f"%{_like_escape(ptype_folded)}%"
                pat_pt_u = f"%{_like_escape(product_type.strip())}%"
                pt_cond = (
                    "(r.search_text_folded LIKE ? ESCAPE '\\' "
                    "OR r.title LIKE ? ESCAPE '\\' "
                    "OR r.spec_summary LIKE ? ESCAPE '\\' "
                    "OR (COALESCE(r.search_text_folded, '') = '' AND r.extra_json LIKE ? ESCAPE '\\'))"
                )
                _collect_sql_rows(
                    f"""
                    SELECT
                        r.record_uid, r.subsystem_code, COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                        r.item_code, r.manage_no, r.doc_no, r.title, r.department, r.status, r.extra_json
                    FROM catalog_records r
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE r.record_uid != ?
                      AND r.subsystem_code != 'part1_bo234'
                      AND {pt_cond}
                    LIMIT 80
                    """,
                    (record_uid, pat_pt_l, pat_pt_l, pat_pt_u, pat_pt_l),
                )
                _collect_sql_rows(
                    f"""
                    SELECT
                        r.record_uid, r.subsystem_code, COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                        r.item_code, r.manage_no, r.doc_no, r.title, r.department, r.status, r.extra_json
                    FROM catalog_records r
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE r.record_uid != ?
                      AND r.subsystem_code = 'part1_bo234'
                      AND {pt_cond}
                    LIMIT 40
                    """,
                    (record_uid, pat_pt_l, pat_pt_l, pat_pt_u, pat_pt_l),
                )

            for d in candidate_rows.values():
                sub_code = str(d.get("subsystem_code") or "")
                if is_excluded_subsystem(sub_code):
                    continue
                cand_item = str(d.get("item_code") or "")
                cand_doc = str(d.get("doc_no") or "")
                cand_mgr = str(d.get("manage_no") or "")
                cand_title = str(d.get("title") or "")
                cand_extra = _parse_extra_dict(d.get("extra_json"))
                cand_ptype = normalize_link_key(_extract_product_type(d, cand_extra))

                cand_mtrs = set(_candidate_mtr_norms(cand_item))
                if mtr_norms and (cand_mtrs & mtr_norms):
                    hit = sorted(cand_mtrs & mtr_norms)[0]
                    _register_candidate(d, f"Cùng mã MTR {hit}")
                    continue

                if drawing_bases and sub_code == "part3_banve":
                    cand_bases = set(
                        _extract_drawing_base_codes(cand_item)
                        + _extract_drawing_base_codes(cand_doc)
                        + _extract_drawing_base_codes(cand_mgr)
                    )
                    shared_draw = sorted(drawing_bases & cand_bases)
                    if shared_draw:
                        _register_candidate(d, f"Khớp mã bản vẽ linh kiện {shared_draw[0]}")
                        continue

                if core_codes:
                    cand_upper = normalize_link_key(f"{cand_item} {cand_doc} {cand_mgr} {cand_title}")
                    matched_core = [cc for cc in sorted(core_codes) if cc in cand_upper]
                    if matched_core:
                        _register_candidate(d, f"Cùng mã lõi {matched_core[0]}")
                        continue

                if ptype_norm and cand_ptype and cand_ptype == ptype_norm:
                    _register_candidate(d, f"Cùng chủng loại {product_type}")
                    continue

            # 3. If this record is in Parts 2..10 (e.g. Part 3 drawing), also find BOM motors referencing its codes
            if src_sub != "part1_bo234":
                for motor_rec in self.find_bom_motors_for_component(item_code or doc_no):
                    _register_candidate(motor_rec, str(motor_rec.get("match_reason") or "Liên kết BOM"))

            # 4. Equipment links (by product_type or department/line SQL filter)
            equip_matches = list(detail.get("matching_equipment") or [])
            if not equip_matches and "equipment_items" in tables and dept:
                dept_folded = fold_vietnamese_text(dept)
                if dept_folded:
                    pat_d = f"%{_like_escape(dept_folded)}%"
                    pat_dr = f"%{_like_escape(dept.strip().lower())}%"
                    eq_rows = conn.execute(
                        """
                        SELECT * FROM equipment_items
                        WHERE LOWER(COALESCE(search_text_folded, '')) LIKE ? ESCAPE '\\'
                           OR LOWER(COALESCE(process_code, '')) LIKE ? ESCAPE '\\'
                           OR LOWER(COALESCE(process_name, '')) LIKE ? ESCAPE '\\'
                           OR LOWER(COALESCE(note, '')) LIKE ? ESCAPE '\\'
                        LIMIT 50
                        """,
                        (pat_d, pat_dr, pat_dr, pat_dr),
                    ).fetchall()
                    for er in eq_rows:
                        ed = dict(er)
                        eq_hay = fold_vietnamese_text(
                            f"{ed.get('process_code') or ''} {ed.get('process_name') or ''} {ed.get('note') or ''}"
                        )
                        if dept_folded in eq_hay:
                            equip_matches.append(ed)

            # 5. Resolve primary_local_relpath ONCE for matched UIDs missing path resolution
            need_rel_uids = [uid for uid, info in seen_uids.items() if not info.get("primary_abs_path")]
            if need_rel_uids:
                rel_map = self._fetch_primary_relpaths(conn, need_rel_uids)
                for uid in need_rel_uids:
                    rel = rel_map.get(uid, "")
                    if rel:
                        safe_p = self.resolve_safe_path(rel)
                        seen_uids[uid]["primary_abs_path"] = str(safe_p) if safe_p is not None else ""
                        seen_uids[uid]["file_exists"] = bool(safe_p is not None and safe_p.is_file())

            all_links = sorted(
                seen_uids.values(),
                key=lambda x: (
                    SUBSYSTEMS[x["target_subsystem"]].id if x["target_subsystem"] in SUBSYSTEMS else 99,
                    x["item_code"],
                    x["doc_no"],
                ),
            )

            part1_links = [lk for lk in all_links if lk["target_subsystem"] == "part1_bo234"]
            parts2_to_10_links = [lk for lk in all_links if lk["target_subsystem"] != "part1_bo234"]
            by_subsystem: Dict[str, List[Dict[str, Any]]] = {}
            for lk in all_links:
                by_subsystem.setdefault(lk["target_subsystem"], []).append(lk)

            return {
                "record": detail,
                "groups": {
                    "part1": part1_links,
                    "bom": bom_matches,
                    "equipment": equip_matches,
                    "parts2_to_10": parts2_to_10_links,
                    "by_subsystem": by_subsystem,
                },
                "all_links": all_links,
            }
        except (sqlite3.Error, OSError):
            return empty
        finally:
            if conn is not None:
                conn.close()

    def get_record_detail(self, record_uid: str) -> Optional[Dict[str, Any]]:
        """Fetch full record metadata and safely resolved raw HTML snapshot path."""
        if not record_uid or not self.db_path.is_file():
            return None

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            row = conn.execute(
                """
                SELECT r.*, COALESCE(s.name, r.subsystem_code) AS subsystem_name
                FROM catalog_records r
                LEFT JOIN subsystems s ON s.code = r.subsystem_code
                WHERE r.record_uid = ?
                """,
                (record_uid,),
            ).fetchone()
            if row is None:
                return None

            detail = dict(row)
            if is_excluded_subsystem(str(detail.get("subsystem_code") or "")) or is_excluded_subsystem(
                str(detail.get("subsystem_name") or "")
            ):
                return None

            extra_dict = _parse_extra_dict(detail.get("extra_json"))
            detail["extra"] = extra_dict
            is_act, khsx_val, doc_stat_val = _derive_record_lifecycle_info(detail, extra_dict)
            detail["is_active"] = is_act
            detail["khsx_status"] = khsx_val
            detail["doc_status"] = doc_stat_val
            product_type = _extract_product_type(detail, extra_dict)
            detail["product_type"] = product_type
            detail["pkg_pallet"] = str(extra_dict.get("pkg_pallet") or "")
            detail["pkg_carton"] = str(extra_dict.get("pkg_carton") or "")
            detail["set_type"] = str(extra_dict.get("set_type") or "")
            detail["customer"] = _extract_customer(detail, extra_dict)

            raw_safe = self.resolve_safe_path(detail.get("raw_page_relpath"))
            detail["raw_page_abs_path"] = str(raw_safe) if raw_safe is not None else ""
            detail["raw_page_exists"] = bool(raw_safe is not None and raw_safe.is_file())

            att_count = conn.execute(
                "SELECT COUNT(*) FROM attachments WHERE record_uid = ?",
                (record_uid,),
            ).fetchone()[0]
            link_count = conn.execute(
                "SELECT COUNT(*) FROM cross_links WHERE record_uid = ?",
                (record_uid,),
            ).fetchone()[0]
            detail["attachment_count"] = int(att_count or 0)
            detail["cross_link_count"] = int(link_count or 0)

            bom_matches, equip_matches = self._find_bom_and_equipment_matches(
                conn, tables, str(detail.get("item_code") or ""), product_type
            )
            detail["matching_bom"] = bom_matches
            detail["matching_equipment"] = equip_matches
            return detail
        except (sqlite3.Error, OSError):
            return None
        finally:
            if conn is not None:
                conn.close()

    def get_record_attachments(self, record_uid: str) -> List[Dict[str, Any]]:
        """Fetch attachments for record_uid with canonical vault relpath & fast indexed shared_count."""
        if not record_uid or not self.db_path.is_file():
            return []

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            att_cols = self._attachments_columns(conn)
            cf_cols = self._canonical_files_columns(conn) if "canonical_files" in tables else set()
            has_canonical_table = "canonical_files" in tables
            has_canonical_col = "canonical_uid" in att_cols
            has_att_ever = "ever_downloaded" in att_cols
            has_cf_ever = "ever_downloaded" in cf_cols

            if has_canonical_table and has_canonical_col:
                cf_ever_expr = "COALESCE(cf.ever_downloaded, 0)" if has_cf_ever else "1"
                rows = conn.execute(
                    f"""
                    SELECT a.*,
                           COALESCE(cf.canonical_relpath, '') AS canonical_relpath,
                           {cf_ever_expr} AS cf_ever_downloaded
                    FROM attachments a
                    LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid
                    WHERE a.record_uid = ?
                    ORDER BY a.original_filename ASC, a.att_uid ASC
                    """,
                    (record_uid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM attachments
                    WHERE record_uid = ?
                    ORDER BY original_filename ASC, att_uid ASC
                    """,
                    (record_uid,),
                ).fetchall()

            results: List[Dict[str, Any]] = []
            c_uids: List[str] = []
            fallback_rels: List[str] = []
            fallback_shas: List[str] = []

            for row in rows:
                att = dict(row)
                if is_excluded_subsystem(str(att.get("subsystem_code") or "")):
                    continue
                cuid = str(att.get("canonical_uid") or "").strip() if has_canonical_col else ""
                crel = str(att.get("canonical_relpath") or "").strip()
                eff_rel = str(att.get("local_relpath") or "").strip() or crel
                att["canonical_uid"] = cuid
                att["canonical_relpath"] = crel or eff_rel
                if not att.get("local_relpath") and eff_rel:
                    att["local_relpath"] = eff_rel

                dl_stat_low = str(att.get("download_status") or "").strip().lower()
                raw_att_ever = int(att.get("ever_downloaded") or 0) if has_att_ever else 0
                raw_cf_ever = int(att.get("cf_ever_downloaded") or 0) if has_canonical_table and has_canonical_col and cuid else 0
                ever_dl = bool(raw_att_ever or raw_cf_ever or dl_stat_low == "ok")
                att["ever_downloaded"] = ever_dl

                safe_path = self.resolve_safe_path(eff_rel)
                att["abs_path"] = str(safe_path) if safe_path is not None else ""
                att["file_exists"] = bool(safe_path is not None and safe_path.is_file())
                att["on_disk_now"] = att["file_exists"]
                att["shared_count"] = 1
                results.append(att)

                if cuid:
                    c_uids.append(cuid)
                elif eff_rel:
                    fallback_rels.append(eff_rel)
                elif att.get("sha256"):
                    fallback_shas.append(str(att["sha256"]))

            # Prioritize downloaded files on disk and main `<Code>.pdf` drawings before `REV` / 404 entries
            def _att_sort_key(a: Dict[str, Any]) -> Tuple[int, int, int, str, str]:
                dl_low = str(a.get("download_status") or "").strip().lower()
                ok_rank = 0 if (dl_low == "ok" and a.get("file_exists")) else (1 if dl_low == "ok" else 2)
                fname_u = str(a.get("original_filename") or "").upper()
                url_u = str(a.get("source_url") or "").upper()
                is_rev = (
                    1
                    if (
                        " REV " in fname_u
                        or fname_u.endswith(" REV.PDF")
                        or "CHO%20CONG%20NHAN" in url_u
                        or "CHO CONG NHAN" in url_u
                    )
                    else 0
                )
                ext_rank = 0 if str(a.get("file_ext") or "").lower() == ".pdf" else 1
                return (
                    ok_rank,
                    is_rev,
                    ext_rank,
                    str(a.get("original_filename") or "").lower(),
                    str(a.get("att_uid") or ""),
                )

            results.sort(key=_att_sort_key)

            # Fast indexed shared_count ONLY on this record's attachments (never full-table GROUP BY)
            cuid_rec_sets: Dict[str, set[str]] = {}
            for chunk in self._chunked(c_uids):
                ph = ",".join("?" for _ in chunk)
                srows = conn.execute(
                    f"""
                    SELECT a.canonical_uid, a.record_uid, a.subsystem_code, COALESCE(s.name, '') AS subsystem_name
                    FROM attachments a
                    LEFT JOIN subsystems s ON s.code = a.subsystem_code
                    WHERE a.canonical_uid IN ({ph})
                      AND COALESCE(s.enabled, 1) = 1
                    """,
                    list(chunk),
                ).fetchall()
                for sr in srows:
                    sc = str(sr["subsystem_code"] or "")
                    sn = str(sr["subsystem_name"] or "")
                    if is_excluded_subsystem(sc) or is_excluded_subsystem(sn):
                        continue
                    cuid_rec_sets.setdefault(str(sr["canonical_uid"]), set()).add(str(sr["record_uid"]))

            rel_rec_sets: Dict[str, set[str]] = {}
            for chunk in self._chunked(fallback_rels):
                ph = ",".join("?" for _ in chunk)
                srows = conn.execute(
                    f"""
                    SELECT a.local_relpath, a.record_uid, a.subsystem_code, COALESCE(s.name, '') AS subsystem_name
                    FROM attachments a
                    LEFT JOIN subsystems s ON s.code = a.subsystem_code
                    WHERE a.local_relpath IN ({ph})
                      AND COALESCE(s.enabled, 1) = 1
                    """,
                    list(chunk),
                ).fetchall()
                for sr in srows:
                    sc = str(sr["subsystem_code"] or "")
                    sn = str(sr["subsystem_name"] or "")
                    if is_excluded_subsystem(sc) or is_excluded_subsystem(sn):
                        continue
                    rel_rec_sets.setdefault(str(sr["local_relpath"]), set()).add(str(sr["record_uid"]))

            sha_rec_sets: Dict[str, set[str]] = {}
            for chunk in self._chunked(fallback_shas):
                ph = ",".join("?" for _ in chunk)
                srows = conn.execute(
                    f"""
                    SELECT a.sha256, a.record_uid, a.subsystem_code, COALESCE(s.name, '') AS subsystem_name
                    FROM attachments a
                    LEFT JOIN subsystems s ON s.code = a.subsystem_code
                    WHERE a.sha256 IN ({ph})
                      AND COALESCE(s.enabled, 1) = 1
                    """,
                    list(chunk),
                ).fetchall()
                for sr in srows:
                    sc = str(sr["subsystem_code"] or "")
                    sn = str(sr["subsystem_name"] or "")
                    if is_excluded_subsystem(sc) or is_excluded_subsystem(sn):
                        continue
                    sha_rec_sets.setdefault(str(sr["sha256"]), set()).add(str(sr["record_uid"]))

            for att in results:
                cuid = att["canonical_uid"]
                eff_rel = str(att.get("local_relpath") or "")
                sha = str(att.get("sha256") or "")
                if cuid and cuid in cuid_rec_sets:
                    att["shared_count"] = max(1, len(cuid_rec_sets[cuid]))
                elif eff_rel and eff_rel in rel_rec_sets:
                    att["shared_count"] = max(1, len(rel_rec_sets[eff_rel]))
                elif sha and sha in sha_rec_sets:
                    att["shared_count"] = max(1, len(sha_rec_sets[sha]))

            return results
        except (sqlite3.Error, OSError):
            return []
        finally:
            if conn is not None:
                conn.close()

    def get_attachment_shared_records(
        self,
        att_uid: str = "",
        canonical_uid: str = "",
        local_relpath: str = "",
    ) -> Dict[str, Any]:
        """List all distinct non-excluded records sharing a canonical/local file."""
        empty: Dict[str, Any] = {
            "canonical_uid": "",
            "canonical_relpath": "",
            "shared_count": 0,
            "records": [],
        }
        if not self.db_path.is_file():
            return empty
        clean_att = str(att_uid or "").strip()
        clean_cuid = str(canonical_uid or "").strip()
        clean_rel = str(local_relpath or "").strip()
        if not clean_att and not clean_cuid and not clean_rel:
            return empty

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            att_cols = self._attachments_columns(conn)
            has_canonical_table = "canonical_files" in tables
            has_canonical_col = "canonical_uid" in att_cols

            sha_val = ""
            if clean_att:
                row = conn.execute("SELECT * FROM attachments WHERE att_uid = ?", (clean_att,)).fetchone()
                if row is not None:
                    d_row = dict(row)
                    if not clean_cuid and has_canonical_col:
                        clean_cuid = str(d_row.get("canonical_uid") or "").strip()
                    if not clean_rel:
                        clean_rel = str(d_row.get("local_relpath") or "").strip()
                    sha_val = str(d_row.get("sha256") or "").strip()

            canon_relpath = clean_rel
            if has_canonical_table and clean_cuid:
                cf_row = conn.execute(
                    "SELECT canonical_relpath FROM canonical_files WHERE canonical_uid = ?",
                    (clean_cuid,),
                ).fetchone()
                if cf_row is not None and cf_row["canonical_relpath"]:
                    canon_relpath = str(cf_row["canonical_relpath"])

            if clean_cuid and has_canonical_col:
                where_clause = "a.canonical_uid = ?"
                where_param = clean_cuid
            elif clean_rel:
                where_clause = "a.local_relpath = ?"
                where_param = clean_rel
            elif sha_val:
                where_clause = "a.sha256 = ?"
                where_param = sha_val
            else:
                return empty

            rows = conn.execute(
                f"""
                SELECT
                    r.subsystem_code,
                    COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                    COALESCE(s.enabled, 1) AS subsystem_enabled,
                    r.record_uid,
                    r.item_code,
                    r.doc_no,
                    r.title,
                    r.status,
                    a.original_filename,
                    a.att_uid,
                    a.local_relpath
                FROM attachments a
                JOIN catalog_records r ON r.record_uid = a.record_uid
                LEFT JOIN subsystems s ON s.code = r.subsystem_code
                WHERE {where_clause}
                  AND COALESCE(s.enabled, 1) = 1
                ORDER BY COALESCE(s.id, 999) ASC, r.subsystem_code ASC, r.item_code ASC, r.record_uid ASC
                """,
                (where_param,),
            ).fetchall()

            seen_records: set[str] = set()
            records_out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                sub_code = str(d.get("subsystem_code") or "")
                sub_name = str(d.get("subsystem_name") or "")
                if sub_code in SUBSYSTEMS and (not sub_name or sub_name == sub_code):
                    sub_name = SUBSYSTEMS[sub_code].name
                if is_excluded_subsystem(sub_code) or is_excluded_subsystem(sub_name):
                    continue
                rec_uid = str(d.get("record_uid") or "")
                if not rec_uid or rec_uid in seen_records:
                    continue
                seen_records.add(rec_uid)
                records_out.append(
                    {
                        "subsystem_code": sub_code,
                        "subsystem_name": sub_name,
                        "record_uid": rec_uid,
                        "item_code": str(d.get("item_code") or ""),
                        "doc_no": str(d.get("doc_no") or ""),
                        "title": str(d.get("title") or ""),
                        "status": str(d.get("status") or ""),
                        "original_filename": str(d.get("original_filename") or ""),
                    }
                )

            return {
                "canonical_uid": clean_cuid,
                "canonical_relpath": canon_relpath,
                "shared_count": len(records_out),
                "records": records_out,
            }
        except (sqlite3.Error, OSError):
            return empty
        finally:
            if conn is not None:
                conn.close()

    def _compute_canonical_vault_stats_conn(
        self,
        conn: sqlite3.Connection,
        tables: set[str],
        att_cols: set[str],
    ) -> Dict[str, Any]:
        empty = {
            "canonical_files_count": 0,
            "attachments_ok": 0,
            "total_logical_bytes": 0,
            "physical_vault_bytes": 0,
            "saved_bytes": 0,
        }
        if "canonical_files" not in tables:
            return empty

        cf_row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(COALESCE(size_bytes, 0)), 0) AS phys_bytes FROM canonical_files"
        ).fetchone()
        canonical_files_count = int(cf_row["cnt"] or 0) if cf_row else 0
        physical_vault_bytes = int(cf_row["phys_bytes"] or 0) if cf_row else 0

        if "canonical_uid" in att_cols:
            ok_rows = conn.execute(
                """
                SELECT
                    a.subsystem_code,
                    COUNT(*) AS ok_cnt,
                    COALESCE(SUM(CASE WHEN COALESCE(a.file_size, 0) > 0 THEN a.file_size ELSE COALESCE(cf.size_bytes, 0) END), 0) AS logical_bytes,
                    COALESCE(SUM(CASE WHEN COALESCE(a.canonical_uid, '') != '' THEN (CASE WHEN COALESCE(a.file_size, 0) > 0 THEN a.file_size ELSE COALESCE(cf.size_bytes, 0) END) ELSE 0 END), 0) AS canon_logical_bytes
                FROM attachments a
                LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid
                WHERE a.download_status = 'ok'
                GROUP BY a.subsystem_code
                """
            ).fetchall()
        else:
            ok_rows = conn.execute(
                """
                SELECT
                    subsystem_code,
                    COUNT(*) AS ok_cnt,
                    COALESCE(SUM(COALESCE(file_size, 0)), 0) AS logical_bytes,
                    0 AS canon_logical_bytes
                FROM attachments
                WHERE download_status = 'ok'
                GROUP BY subsystem_code
                """
            ).fetchall()

        attachments_ok = 0
        total_logical_bytes = 0
        canon_logical_bytes = 0
        for r in ok_rows:
            if is_excluded_subsystem(str(r["subsystem_code"] or "")):
                continue
            attachments_ok += int(r["ok_cnt"] or 0)
            total_logical_bytes += int(r["logical_bytes"] or 0)
            canon_logical_bytes += int(r["canon_logical_bytes"] or 0)

        saved_bytes = max(0, canon_logical_bytes - physical_vault_bytes)
        return {
            "canonical_files_count": canonical_files_count,
            "attachments_ok": attachments_ok,
            "total_logical_bytes": total_logical_bytes,
            "physical_vault_bytes": physical_vault_bytes,
            "saved_bytes": saved_bytes,
        }

    def get_canonical_vault_stats(self) -> Dict[str, Any]:
        """Return Single-Copy Vault statistics (`canonical_files` vs logical attachments); zeros on legacy DBs."""
        empty = {
            "canonical_files_count": 0,
            "attachments_ok": 0,
            "total_logical_bytes": 0,
            "physical_vault_bytes": 0,
            "saved_bytes": 0,
        }
        if not self.db_path.is_file():
            return empty
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            att_cols = self._attachments_columns(conn)
            return self._compute_canonical_vault_stats_conn(conn, tables, att_cols)
        except (sqlite3.Error, OSError):
            return empty
        finally:
            if conn is not None:
                conn.close()

    def get_downloaded_files_ledger(self) -> List[Dict[str, Any]]:
        """Return persistent downloaded-files ledger with live on_disk_now and alt_files_dir resolution."""
        if not self.db_path.is_file():
            return []
        try:
            rows = _exporter_get_downloaded_files_ledger(self.read_dir)
        except (sqlite3.Error, OSError):
            return []

        for row in rows:
            rel = str(row.get("relative_path") or "")
            if not row.get("on_disk_now") and self.alt_files_dir is not None and rel:
                alt_p = self.resolve_safe_path(rel)
                if alt_p is not None and alt_p.is_file():
                    row["resolved_abs_path"] = str(alt_p)
                    row["available_offline"] = True
                else:
                    row["resolved_abs_path"] = ""
                    row["available_offline"] = False
            else:
                primary_p = self._resolve_under_base(self.read_dir, rel) if rel else None
                row["resolved_abs_path"] = str(primary_p) if (row.get("on_disk_now") and primary_p) else ""
                row["available_offline"] = bool(row.get("on_disk_now"))
        return rows

    def export_downloaded_files_ledger(self, out_csv_path: Optional[Union[str, Path]] = None) -> Path:
        """Export downloaded_files_ledger.csv cleanly offline."""
        return _exporter_export_downloaded_files_ledger(self.read_dir, out_csv_path=out_csv_path)

    def get_cross_links(
        self,
        record_uid: str,
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Fetch record's cross-link tokens, related records across Parts 1..10, and BOM/Equipment matches."""
        empty: Dict[str, List[Dict[str, Any]]] = {
            "record_links": [],
            "related_records": [],
            "bom_matches": [],
            "equipment_matches": [],
            "related_bom": [],
            "related_equipment": [],
        }
        if not record_uid or not self.db_path.is_file():
            return empty

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)

            src_sub = str(detail.get("subsystem_code") or "") if detail else ""
            rec_row = None
            if not src_sub or detail is None:
                rec_row = conn.execute(
                    "SELECT subsystem_code, item_code, extra_json FROM catalog_records WHERE record_uid = ?",
                    (record_uid,),
                ).fetchone()
                if rec_row is not None and not src_sub:
                    src_sub = str(rec_row["subsystem_code"] or "")

            if src_sub:
                own_rows = conn.execute(
                    """
                    SELECT cl.*, COALESCE(s.name, cl.subsystem_code) AS subsystem_name
                    FROM cross_links cl
                    LEFT JOIN subsystems s ON s.code = cl.subsystem_code
                    WHERE cl.subsystem_code = ? AND cl.record_uid = ?
                    ORDER BY cl.link_type ASC, cl.link_key_norm ASC
                    """,
                    (src_sub, record_uid),
                ).fetchall()
            else:
                own_rows = conn.execute(
                    """
                    SELECT cl.*, COALESCE(s.name, cl.subsystem_code) AS subsystem_name
                    FROM cross_links cl
                    LEFT JOIN subsystems s ON s.code = cl.subsystem_code
                    WHERE cl.record_uid = ?
                    ORDER BY cl.link_type ASC, cl.link_key_norm ASC
                    """,
                    (record_uid,),
                ).fetchall()
            record_links = [
                dict(r)
                for r in own_rows
                if not is_excluded_subsystem(str(r["subsystem_code"] or ""))
            ]

            if src_sub:
                rel_rows = conn.execute(
                    """
                    SELECT DISTINCT
                        dst.link_type,
                        dst.link_key_norm,
                        dst.link_key_raw,
                        dst.target_hint,
                        r.record_uid,
                        r.subsystem_code,
                        COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                        COALESCE(s.enabled, 0) AS subsystem_enabled,
                        r.item_code,
                        r.manage_no,
                        r.doc_no,
                        r.title,
                        r.department,
                        r.status,
                        r.issue_date
                    FROM cross_links src
                    JOIN cross_links dst ON dst.link_key_norm = src.link_key_norm
                    JOIN catalog_records r ON r.record_uid = dst.record_uid
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE src.subsystem_code = ?
                      AND src.record_uid = ?
                      AND dst.record_uid != ?
                    ORDER BY COALESCE(s.id, 999) ASC, r.subsystem_code ASC, r.item_code ASC, r.record_uid ASC
                    LIMIT 200
                    """,
                    (src_sub, record_uid, record_uid),
                ).fetchall()
            else:
                rel_rows = conn.execute(
                    """
                    SELECT DISTINCT
                        dst.link_type,
                        dst.link_key_norm,
                        dst.link_key_raw,
                        dst.target_hint,
                        r.record_uid,
                        r.subsystem_code,
                        COALESCE(s.name, r.subsystem_code) AS subsystem_name,
                        COALESCE(s.enabled, 0) AS subsystem_enabled,
                        r.item_code,
                        r.manage_no,
                        r.doc_no,
                        r.title,
                        r.department,
                        r.status,
                        r.issue_date
                    FROM cross_links src
                    JOIN cross_links dst ON dst.link_key_norm = src.link_key_norm
                    JOIN catalog_records r ON r.record_uid = dst.record_uid
                    LEFT JOIN subsystems s ON s.code = r.subsystem_code
                    WHERE src.record_uid = ?
                      AND dst.record_uid != ?
                    ORDER BY COALESCE(s.id, 999) ASC, r.subsystem_code ASC, r.item_code ASC, r.record_uid ASC
                    LIMIT 200
                    """,
                    (record_uid, record_uid),
                ).fetchall()

            related_records: List[Dict[str, Any]] = []
            for r in rel_rows:
                d = dict(r)
                if is_excluded_subsystem(str(d.get("subsystem_code") or "")) or is_excluded_subsystem(
                    str(d.get("subsystem_name") or "")
                ):
                    continue
                related_records.append(d)

            if detail is not None and "matching_bom" in detail and "matching_equipment" in detail:
                bom_matches = list(detail.get("matching_bom") or [])
                equipment_matches = list(detail.get("matching_equipment") or [])
            else:
                bom_matches = []
                equipment_matches = []
                if rec_row is not None:
                    extra_dict = _parse_extra_dict(rec_row["extra_json"])
                    product_type = _extract_product_type(dict(rec_row), extra_dict)
                    bom_matches, equipment_matches = self._find_bom_and_equipment_matches(
                        conn, tables, str(rec_row["item_code"] or ""), product_type
                    )

            return {
                "record_links": record_links,
                "related_records": related_records,
                "bom_matches": bom_matches,
                "equipment_matches": equipment_matches,
                "related_bom": bom_matches,
                "related_equipment": equipment_matches,
            }
        except (sqlite3.Error, OSError):
            return empty
        finally:
            if conn is not None:
                conn.close()

    def get_part1_structured_detail(self, record_uid: str) -> Optional[Dict[str, Any]]:
        """Parse Part 1 specs, exact 14 website categories with URL-folder fallback, and smart cross-links."""
        detail = self.get_record_detail(record_uid)
        if detail is None:
            return None

        attachments = self.get_record_attachments(record_uid)
        cross_links = self.get_cross_links(record_uid, detail=detail)
        smart_links = self.get_smart_links_for_record(record_uid, detail=detail)
        extra = detail.get("extra") if isinstance(detail.get("extra"), dict) else {}

        specs = _normalize_part1_specs(
            extra.get("specs"), fallback_manage_no=str(detail.get("manage_no") or "")
        )

        att_by_url: Dict[str, List[Dict[str, Any]]] = {}
        att_by_name: Dict[str, List[Dict[str, Any]]] = {}
        for att in attachments:
            s_url = str(att.get("source_url") or "").strip()
            if s_url:
                att_by_url.setdefault(s_url, []).append(att)
            fname = str(att.get("original_filename") or "").strip().lower()
            if fname:
                att_by_name.setdefault(fname, []).append(att)

        used_att_uids: set[str] = set()
        buckets: List[List[Dict[str, Any]]] = [[] for _ in PART1_14_CATEGORIES]

        raw_cats = extra.get("categories")
        if isinstance(raw_cats, list):
            for cat_obj in raw_cats:
                if not isinstance(cat_obj, dict):
                    continue
                cat_slot = _match_part1_category_slot(str(cat_obj.get("category") or ""))
                for raw_item in cat_obj.get("items") or []:
                    if not isinstance(raw_item, dict):
                        continue
                    src_url = str(raw_item.get("source_url") or "").strip()
                    orig_fname = str(raw_item.get("original_filename") or "").strip().lower()
                    matched_att: Optional[Dict[str, Any]] = None
                    if src_url and src_url in att_by_url:
                        for cand in att_by_url[src_url]:
                            if str(cand["att_uid"]) not in used_att_uids:
                                matched_att = cand
                                break
                        if matched_att is None:
                            matched_att = att_by_url[src_url][0]
                    elif orig_fname and orig_fname in att_by_name:
                        for cand in att_by_name[orig_fname]:
                            if str(cand["att_uid"]) not in used_att_uids:
                                matched_att = cand
                                break
                        if matched_att is None:
                            matched_att = att_by_name[orig_fname][0]

                    if matched_att is not None:
                        used_att_uids.add(str(matched_att["att_uid"]))

                    slot = cat_slot
                    if slot is None:
                        slot = _infer_part1_category_slot_from_url(
                            src_url
                            or (str(matched_att.get("local_relpath") or "") if matched_att else "")
                            or orig_fname
                        )
                    if slot is None:
                        slot = 0

                    buckets[slot].append(
                        {
                            "doc_label": str(raw_item.get("doc_label") or ""),
                            "title": str(
                                raw_item.get("title")
                                or (matched_att.get("original_filename") if matched_att else "")
                                or raw_item.get("doc_label")
                                or ""
                            ),
                            "source_url": src_url,
                            "att_uid": str(matched_att.get("att_uid") or "") if matched_att else "",
                            "abs_path": str(matched_att.get("abs_path") or "") if matched_att else "",
                            "local_relpath": str(matched_att.get("local_relpath") or "")
                            if matched_att
                            else "",
                            "file_exists": bool(matched_att.get("file_exists"))
                            if matched_att
                            else False,
                            "file_ext": str(matched_att.get("file_ext") or "")
                            if matched_att
                            else Path(orig_fname).suffix.lower(),
                            "download_status": str(matched_att.get("download_status") or "")
                            if matched_att
                            else ("text_only" if not src_url else "missing"),
                            "http_status": matched_att.get("http_status") if matched_att else None,
                            "file_size": matched_att.get("file_size") if matched_att else None,
                            "canonical_uid": str(matched_att.get("canonical_uid") or "") if matched_att else "",
                            "canonical_relpath": str(matched_att.get("canonical_relpath") or "") if matched_att else "",
                            "shared_count": int(matched_att.get("shared_count") or 1) if matched_att else 1,
                            "ever_downloaded": bool(matched_att.get("ever_downloaded")) if matched_att else False,
                            "on_disk_now": bool(matched_att.get("file_exists")) if matched_att else False,
                        }
                    )

        for att in attachments:
            uid = str(att["att_uid"])
            if uid in used_att_uids:
                continue
            slot = _infer_part1_category_slot_from_url(
                str(att.get("source_url") or "") or str(att.get("local_relpath") or "")
            )
            if slot is None:
                slot = 0
            buckets[slot].append(
                {
                    "doc_label": str(att.get("file_ext") or "").lstrip(".").upper() or "FILE",
                    "title": str(att.get("original_filename") or att.get("local_relpath") or uid),
                    "source_url": str(att.get("source_url") or ""),
                    "att_uid": uid,
                    "abs_path": str(att.get("abs_path") or ""),
                    "local_relpath": str(att.get("local_relpath") or ""),
                    "file_exists": bool(att.get("file_exists")),
                    "file_ext": str(att.get("file_ext") or ""),
                    "download_status": str(att.get("download_status") or ""),
                    "http_status": att.get("http_status"),
                    "file_size": att.get("file_size"),
                    "canonical_uid": str(att.get("canonical_uid") or ""),
                    "canonical_relpath": str(att.get("canonical_relpath") or ""),
                    "shared_count": int(att.get("shared_count") or 1),
                    "ever_downloaded": bool(att.get("ever_downloaded")),
                    "on_disk_now": bool(att.get("file_exists")),
                }
            )

        set_type_folded = fold_vietnamese_text(str(extra.get("set_type") or detail.get("set_type") or ""))
        cat_notes: Dict[int, str] = {}
        if not buckets[7] and ("2 diem" in set_type_folded or "3 diem" in set_type_folded):
            cat_notes[7] = "Bộ 2/3 điểm — xem nhóm 10"
        elif not any(it.get("file_exists") for it in buckets[7]):
            fb_hints = self._find_appearance_drawing_fallbacks(detail, extra, buckets[7])
            if fb_hints:
                buckets[7].extend(fb_hints)

        categories_14 = [
            {
                "index": idx + 1,
                "name": cat_name,
                "items": buckets[idx],
                "note": cat_notes.get(idx, ""),
            }
            for idx, cat_name in enumerate(PART1_14_CATEGORIES)
        ]

        return {
            "record": detail,
            "specs": specs,
            "categories_14": categories_14,
            "attachments": attachments,
            "cross_links": cross_links,
            "smart_links": smart_links,
        }

    def _find_appearance_drawing_fallbacks(
        self,
        detail: Dict[str, Any],
        extra: Dict[str, Any],
        existing_slot7: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Find non-mutating appearance drawing hints from sibling `K-...` codes, sibling motor series, or Part 3."""
        if not self.db_path.is_file():
            return []

        hints: List[Dict[str, Any]] = []
        seen_paths: set[str] = set()
        record_uid = str(detail.get("record_uid") or "")
        item_code = str(detail.get("item_code") or "").strip()
        set_type_f = fold_vietnamese_text(str(extra.get("set_type") or detail.get("set_type") or ""))

        k_codes: List[str] = []
        for it in existing_slot7:
            for field_v in (it.get("doc_label"), it.get("title"), it.get("source_url")):
                for m_k in _K_DRAWING_CODE_RE.finditer(unquote(str(field_v or ""))):
                    kc = m_k.group(1).upper()
                    if kc not in k_codes:
                        k_codes.append(kc)

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            tables = self._existing_tables(conn)
            att_cols = self._attachments_columns(conn)
            use_canon = "canonical_files" in tables and "canonical_uid" in att_cols
            rel_expr = (
                "COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath, '')"
                if use_canon
                else "COALESCE(a.local_relpath, '')"
            )
            join_cf = "LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid" if use_canon else ""

            def _push_hint(row_d: Dict[str, Any], badge_txt: str, label_txt: str) -> None:
                rel_p = str(row_d.get("eff_rel") or "").strip()
                safe_p = self.resolve_safe_path(rel_p)
                if safe_p is None or not safe_p.is_file():
                    return
                abs_s = str(safe_p)
                if abs_s.lower() in seen_paths:
                    return
                seen_paths.add(abs_s.lower())
                hints.append(
                    {
                        "doc_label": label_txt,
                        "title": str(row_d.get("original_filename") or safe_p.name),
                        "source_url": str(row_d.get("source_url") or ""),
                        "att_uid": str(row_d.get("att_uid") or ""),
                        "abs_path": abs_s,
                        "local_relpath": rel_p,
                        "file_exists": True,
                        "file_ext": safe_p.suffix.lower(),
                        "download_status": "ok",
                        "http_status": 200,
                        "file_size": row_d.get("file_size"),
                        "canonical_uid": str(row_d.get("canonical_uid") or ""),
                        "canonical_relpath": rel_p,
                        "shared_count": 1,
                        "ever_downloaded": True,
                        "on_disk_now": True,
                        "is_fallback_hint": True,
                        "fallback_badge": badge_txt,
                    }
                )

            # 1. Exact same `K-...` drawing code already downloaded on a sibling motor (`10/11` 404 cases)
            for kc in k_codes[:4]:
                pat_k = f"%{_like_escape(kc)}%"
                k_rows = conn.execute(
                    f"""
                    SELECT a.*, r.item_code AS owner_item_code, {rel_expr} AS eff_rel
                    FROM attachments a
                    {join_cf}
                    JOIN catalog_records r ON r.record_uid = a.record_uid
                    WHERE a.download_status = 'ok'
                      AND a.record_uid != ?
                      AND (
                          UPPER(COALESCE(a.original_filename, '')) LIKE ? ESCAPE '\\'
                          OR UPPER(COALESCE(a.local_relpath, '')) LIKE ? ESCAPE '\\'
                      )
                    ORDER BY CASE WHEN LOWER({rel_expr}) LIKE '%banvengoaiquan/%' THEN 0 ELSE 1 END ASC
                    LIMIT 3
                    """,
                    (record_uid, pat_k, pat_k),
                ).fetchall()
                for kr in k_rows:
                    kd = dict(kr)
                    owner_m = str(kd.get("owner_item_code") or "")
                    _push_hint(
                        kd,
                        f"[🔗 Cùng mã {kc} từ {owner_m}]" if owner_m else f"[🔗 Cùng mã {kc}]",
                        kc,
                    )
                    if len(hints) >= 3:
                        return hints

            # 2. For `4 điểm` motors with blank appearance drawing cell: check Part 3 shared motor passcode & sibling series
            if "4 diem" in set_type_f and item_code:
                cores = _extract_core_codes(item_code)
                if cores and "cross_links" in tables:
                    ph_c = ",".join("?" for _ in cores)
                    p3_rows = conn.execute(
                        f"""
                        SELECT a.*, r.doc_no AS p3_doc, {rel_expr} AS eff_rel
                        FROM cross_links cl
                        JOIN catalog_records r ON r.record_uid = cl.record_uid
                        JOIN attachments a ON a.record_uid = r.record_uid
                        {join_cf}
                        WHERE cl.subsystem_code = 'part3_banve'
                          AND cl.link_key_norm IN ({ph_c})
                          AND COALESCE(r.is_active, 1) = 1
                          AND a.download_status = 'ok'
                        LIMIT 3
                        """,
                        cores,
                    ).fetchall()
                    for pr in p3_rows:
                        pd = dict(pr)
                        _push_hint(pd, "[🔗 Bản vẽ chung từ Phần 3]", str(pd.get("p3_doc") or "Phần 3"))
                        if len(hints) >= 3:
                            return hints

                norm_item = re.sub(r"[^A-Z0-9]+", "", normalize_link_key(_MTR_COPY_SUFFIX_RE.sub("", item_code)))
                series_base = re.sub(r"[A-Z]$", "", norm_item)
                if len(series_base) >= 9 and any(c.isdigit() for c in series_base[-5:]):
                    sib_rows = conn.execute(
                        f"""
                        SELECT a.*, r.item_code AS sib_code, {rel_expr} AS eff_rel
                        FROM catalog_records r
                        JOIN attachments a ON a.record_uid = r.record_uid
                        {join_cf}
                        WHERE r.subsystem_code = 'part1_bo234'
                          AND r.record_uid != ?
                          AND REPLACE(REPLACE(UPPER(COALESCE(r.item_code, '')), '-', ''), ' ', '') LIKE ? ESCAPE '\\'
                          AND a.download_status = 'ok'
                          AND LOWER({rel_expr}) LIKE '%banvengoaiquan/%'
                        ORDER BY COALESCE(r.khsx_status, '') = 'Có' DESC, r.item_code ASC
                        LIMIT 2
                        """,
                        (record_uid, f"{_like_escape(series_base)}%"),
                    ).fetchall()
                    for sr in sib_rows:
                        sd = dict(sr)
                        sib_c = str(sd.get("sib_code") or "cùng seri")
                        _push_hint(sd, f"[🔗 Tham khảo mã cùng seri {sib_c}]", sib_c)
                        if len(hints) >= 3:
                            return hints
            return hints
        except (sqlite3.Error, OSError):
            return hints
        finally:
            if conn is not None:
                conn.close()

    def get_reconciliation_summary(self) -> Dict[str, Any]:
        """Return subsystem overview across Parts 1..10, crawl_runs history, and live attachment breakdown."""
        st = self.status()
        summary: Dict[str, Any] = {
            "status": st,
            "subsystems": [],
            "subsystem_summary": [],
            "crawl_runs": [],
            "bom_count": int(st.get("bom_count", 0)),
            "equipment_count": int(st.get("equipment_count", 0)),
            "canonical_vault": {
                "canonical_files_count": 0,
                "attachments_ok": 0,
                "total_logical_bytes": 0,
                "physical_vault_bytes": 0,
                "saved_bytes": 0,
            },
            "attachment_breakdown": {
                "total": 0,
                "ok": 0,
                "failed": 0,
                "missing_on_disk": 0,
                "other": 0,
            },
        }
        if not st["ready"]:
            for sub in list_subsystems(include_disabled=True):
                row_sub = {
                    "id": sub.id,
                    "code": sub.code,
                    "name": sub.name,
                    "folder_name": sub.folder_name,
                    "enabled": sub.enabled,
                    "record_count": 0,
                    "attachment_count": 0,
                    "attachment_ok_count": 0,
                    "attachment_failed_count": 0,
                    "missing_on_disk_count": 0,
                    "cross_link_count": 0,
                }
                summary["subsystems"].append(row_sub)
            summary["subsystem_summary"] = list(summary["subsystems"])
            return summary

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = self._connect_ro()
            sub_rows = conn.execute(
                """
                SELECT
                    s.id,
                    s.code,
                    s.name,
                    s.folder_name,
                    s.enabled,
                    (SELECT COUNT(*) FROM catalog_records r WHERE r.subsystem_code = s.code) AS record_count,
                    (SELECT COUNT(*) FROM attachments a WHERE a.subsystem_code = s.code) AS attachment_count,
                    (SELECT COUNT(*) FROM attachments a WHERE a.subsystem_code = s.code AND a.download_status = 'ok') AS attachment_ok_count,
                    (SELECT COUNT(*) FROM attachments a WHERE a.subsystem_code = s.code AND a.download_status != 'ok') AS attachment_failed_count,
                    (SELECT COUNT(*) FROM cross_links c WHERE c.subsystem_code = s.code) AS cross_link_count
                FROM subsystems s
                ORDER BY s.id ASC
                """
            ).fetchall()

            sub_by_code: Dict[str, Dict[str, Any]] = {}
            subsystems_list: List[Dict[str, Any]] = []
            for r in sub_rows:
                d = dict(r)
                if is_excluded_subsystem(str(d.get("code") or "")) or is_excluded_subsystem(str(d.get("name") or "")):
                    continue
                d["enabled"] = bool(d.get("enabled"))
                d["attachment_ok_count"] = 0
                d["attachment_failed_count"] = 0
                d["missing_on_disk_count"] = 0
                subsystems_list.append(d)
                sub_by_code[str(d["code"])] = d

            for sub in list_subsystems(include_disabled=True):
                if sub.code not in sub_by_code and not is_excluded_subsystem(sub.code):
                    d = {
                        "id": sub.id,
                        "code": sub.code,
                        "name": sub.name,
                        "folder_name": sub.folder_name,
                        "enabled": sub.enabled,
                        "record_count": 0,
                        "attachment_count": 0,
                        "attachment_ok_count": 0,
                        "attachment_failed_count": 0,
                        "missing_on_disk_count": 0,
                        "cross_link_count": 0,
                    }
                    subsystems_list.append(d)
                    sub_by_code[sub.code] = d
            subsystems_list.sort(key=lambda item: int(item.get("id") or 999))

            tables = self._existing_tables(conn)
            att_cols = self._attachments_columns(conn)
            if "crawl_runs" in tables:
                run_rows = conn.execute(
                    "SELECT * FROM crawl_runs ORDER BY started_at DESC, run_id DESC"
                ).fetchall()
                summary["crawl_runs"] = [dict(r) for r in run_rows]

            if "canonical_files" in tables and "canonical_uid" in att_cols:
                att_rows = conn.execute(
                    """
                    SELECT a.subsystem_code, a.download_status,
                           COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath, '') AS local_relpath
                    FROM attachments a
                    LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid
                    """
                ).fetchall()
            else:
                att_rows = conn.execute(
                    "SELECT subsystem_code, download_status, local_relpath FROM attachments"
                ).fetchall()
            breakdown = summary["attachment_breakdown"]
            rel_exists_cache: Dict[str, bool] = {}
            for ar in att_rows:
                sub_code = str(ar["subsystem_code"] or "")
                sub_entry = sub_by_code.get(sub_code)
                breakdown["total"] += 1
                dl_status = str(ar["download_status"] or "").lower()
                if dl_status == "ok":
                    rel_key = str(ar["local_relpath"] or "")
                    exists_flag = rel_exists_cache.get(rel_key)
                    if exists_flag is None:
                        safe_p = self.resolve_safe_path(rel_key)
                        exists_flag = bool(safe_p is not None and safe_p.is_file())
                        rel_exists_cache[rel_key] = exists_flag
                    if exists_flag:
                        breakdown["ok"] += 1
                        if sub_entry is not None:
                            sub_entry["attachment_ok_count"] += 1
                    else:
                        breakdown["missing_on_disk"] += 1
                        if sub_entry is not None:
                            sub_entry["missing_on_disk_count"] += 1
                elif dl_status in ("failed", "error"):
                    breakdown["failed"] += 1
                    if sub_entry is not None:
                        sub_entry["attachment_failed_count"] += 1
                else:
                    breakdown["other"] += 1
                    if sub_entry is not None:
                        sub_entry["attachment_failed_count"] += 1

            summary["subsystems"] = subsystems_list
            summary["subsystem_summary"] = subsystems_list
            summary["canonical_vault"] = self._compute_canonical_vault_stats_conn(conn, tables, att_cols)
            return summary
        except (sqlite3.Error, OSError):
            return summary
        finally:
            if conn is not None:
                conn.close()

    def export_filtered_records(
        self,
        records: List[Dict[str, Any]],
        out_path: Union[str, Path],
    ) -> Path:
        """Export filtered records to UTF-8-SIG CSV or openpyxl XLSX (capped at 32,000 chars)."""
        target = Path(out_path)
        ext = target.suffix.lower()
        if ext not in (".csv", ".xlsx"):
            raise ValueError(f"Định dạng xuất không hỗ trợ: {target.suffix!r} (chỉ hỗ trợ .csv hoặc .xlsx)")

        target.parent.mkdir(parents=True, exist_ok=True)

        normalized_rows: List[Dict[str, Any]] = []
        for rec in records:
            row_dict: Dict[str, Any] = {}
            for col in EXPORT_COLUMNS:
                row_dict[col] = _sanitize_export_value(rec.get(col, ""))
            normalized_rows.append(row_dict)

        if ext == ".csv":
            import io

            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=list(EXPORT_COLUMNS))
            writer.writeheader()
            for row_dict in normalized_rows:
                writer.writerow(row_dict)
            _atomic_write_text(target, buf.getvalue(), encoding="utf-8-sig")
            return target

        if openpyxl is None:
            raise RuntimeError("Thư viện openpyxl chưa được cài đặt để xuất .xlsx.")

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "FilteredRecords"

        header_font = Font(bold=True, color="FFFFFF") if Font else None
        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid") if PatternFill else None

        ws.append(list(EXPORT_COLUMNS))
        for col_idx in range(1, len(EXPORT_COLUMNS) + 1):
            cell = ws.cell(row=1, column=col_idx)
            if header_font:
                cell.font = header_font
            if header_fill:
                cell.fill = header_fill

        for row_dict in normalized_rows:
            ws.append([_truncate_excel_cell(row_dict[col]) for col in EXPORT_COLUMNS])

        ws.freeze_panes = "A2"
        last_col_letter = get_column_letter(len(EXPORT_COLUMNS))
        ws.auto_filter.ref = f"A1:{last_col_letter}{max(1, len(normalized_rows) + 1)}"

        for col_idx, col_name in enumerate(EXPORT_COLUMNS, start=1):
            max_len = len(col_name)
            for r_idx in range(2, min(len(normalized_rows) + 2, 250)):
                val = ws.cell(row=r_idx, column=col_idx).value
                if val is not None:
                    max_len = max(max_len, min(len(str(val)), 60))
            ws.column_dimensions[get_column_letter(col_idx)].width = max(12, min(max_len + 3, 60))

        tmp_path = target.with_name(f"{target.stem}.{os.getpid()}.part.xlsx")
        try:
            wb.save(tmp_path)
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise
        finally:
            wb.close()
        return target


# ---------------------------------------------------------------------------
# CustomTkinter High-Performance Offline Lookup UI
# ---------------------------------------------------------------------------


_PART1_ADV_FIELD_DEFS: Tuple[Tuple[str, str], ...] = (
    ("item_code", "Mã số bộ tiêu chuẩn"),
    ("product_standard", "Quy cách sản phẩm"),
    ("quality_standard", "Tiêu chuẩn chất lượng"),
    ("inspection_standard", "Phiếu kiểm tra"),
    ("cover_drawing", "Bản vẽ ngoại quan"),
    ("motor_drawing", "Bản vẽ MTR hoàn thành"),
    ("part_drawing", "Bản vẽ linh kiện"),
    ("package_drawing", "Bản vẽ đóng gói Pallet"),
    ("carton_drawing", "Bản vẽ đóng gói Carton"),
    ("plot", "TCCĐ mã vạch (PLOT)"),
    ("operation_exception", "CT ngoại lệ / TTĐBTT"),
    ("set_type", "Phân loại bộ"),
    ("line", "Line / Phòng"),
    ("cp_line_change", "Bản CT thay đổi CP-Line"),
    ("cp_line", "CP Line"),
    ("khsx", "Có KHSX (Có / Không)"),
    ("rotor", "Mã số Rotor"),
    ("product_type", "Chủng loại"),
    ("customer", "Khách hàng"),
    ("bom_part", "BOM (Mã số linh kiện)"),
    ("comi", "Comi"),
    ("copper_wire", "Dây đồng"),
    ("diameter", "Đường kính"),
    ("turns", "Số vòng dây quấn"),
    ("d_v", "D/V"),
    ("wiring_diagram", "Sơ đồ kết dây"),
)
_PART1_ADV_LABELS: Dict[str, str] = dict(_PART1_ADV_FIELD_DEFS)


class OfflineLookupApp(ctk.CTk):
    """100% offline CustomTkinter + C-engine Treeview/Listbox lookup application."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        super().__init__()
        configure_utf8_stdio()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.config_path = config_path
        self.app_config: AppConfig = load_config(self.config_path)
        self._alt_files_dir: Optional[Path] = None
        self.reader = OfflineCatalogReader(self.app_config.read_dir, alt_files_dir=self._alt_files_dir)
        self._selected_redownload_uids: set[str] = set()
        self._active_ledger_dlg: Optional[ctk.CTkToplevel] = None

        self._search_after_id: Optional[str] = None
        self._all_search_after_id: Optional[str] = None
        self._bom_search_after_id: Optional[str] = None
        self._equip_search_after_id: Optional[str] = None
        self._search_seq = 0
        self._all_search_seq = 0
        self._bom_search_seq = 0
        self._equip_search_seq = 0
        self._reload_seq = 0
        self._is_closing = False
        self._crawler_running = False

        self._active_nav_key = "part1_bo234"
        self._p1_subview_mode = "main"  # main | bom | equip
        self._p1_adv_visible = False

        # Browser-style navigation history
        self._nav_history: List[Dict[str, str]] = []
        self._nav_history_idx: int = -1
        self._restoring_history: bool = False

        self._current_records: List[Dict[str, Any]] = []
        self._records_by_uid: Dict[str, Dict[str, Any]] = {}
        self._current_attachments: List[Dict[str, Any]] = []
        self._attachments_by_uid: Dict[str, Dict[str, Any]] = {}
        self._current_detail: Optional[Dict[str, Any]] = None
        self._current_p1_structured: Optional[Dict[str, Any]] = None
        self._cat_box_items: List[List[Dict[str, Any]]] = [[] for _ in PART1_14_CATEGORIES]
        self._selected_grid_item: Optional[Dict[str, Any]] = None
        self._current_related_records_p1: Dict[str, Dict[str, Any]] = {}
        self._p1_bom_rows_map: Dict[str, Dict[str, Any]] = {}

        self._all_current_records: List[Dict[str, Any]] = []
        self._all_records_by_uid: Dict[str, Dict[str, Any]] = {}
        self._all_current_attachments: List[Dict[str, Any]] = []
        self._all_attachments_by_uid: Dict[str, Dict[str, Any]] = {}
        self._all_current_detail: Optional[Dict[str, Any]] = None
        self._all_related_records: Dict[str, Dict[str, Any]] = {}

        self._current_bom: List[Dict[str, Any]] = []
        self._bom_by_uid: Dict[str, Dict[str, Any]] = {}
        self._current_equip: List[Dict[str, Any]] = []
        self._equip_by_uid: Dict[str, Dict[str, Any]] = {}
        self._all_page_index: int = 0
        self._all_page_size: int = 5000
        self._all_has_more: bool = False
        self._repair_running: bool = False

        self.title("Tra cứu Tài liệu Chỉ thị Sản xuất (Offline) — Parts 1–10")
        self.geometry("1480x920")
        self.minsize(1160, 720)
        self.configure(fg_color=PALETTE["bg"])

        self._configure_ttk_styles()
        self._build_layout()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._push_nav_history(
            nav_key="part1_bo234",
            subview="main",
            record_uid="",
            query=self.app_config.last_search_query,
        )
        self.after(50, self.reload_catalog_async)
        self.after(120, lambda: self._set_p1_paned_ratio(0.42))

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Offline.Treeview",
            background=PALETTE["card"],
            foreground=PALETTE["text"],
            fieldbackground=PALETTE["card"],
            bordercolor=PALETTE["border"],
            borderwidth=0,
            rowheight=26,
            font=("Segoe UI", 10),
        )
        style.map(
            "Offline.Treeview",
            background=[("selected", PALETTE["accent"])],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "Offline.Treeview.Heading",
            background=PALETTE["sidebar"],
            foreground=PALETTE["text"],
            relief="flat",
            borderwidth=1,
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Offline.Treeview.Heading",
            background=[("active", PALETTE["card_alt"])],
        )

    def _bind_mousewheel_recursive(
        self,
        widget: tk.Misc,
        canvas: tk.Canvas,
        allow_child_listbox_scroll: bool = True,
    ) -> None:
        def _on_wheel(event: tk.Event) -> str:
            delta = getattr(event, "delta", 0)
            if delta == 0:
                return "break"
            steps = int(-1 * (delta / 120))
            if steps == 0:
                steps = -1 if delta > 0 else 1

            src_widget = getattr(event, "widget", None)
            if allow_child_listbox_scroll and isinstance(src_widget, tk.Listbox):
                top_f, bot_f = src_widget.yview()
                if (steps < 0 and top_f > 0.0) or (steps > 0 and bot_f < 1.0):
                    src_widget.yview_scroll(steps, "units")
                    return "break"

            canvas.yview_scroll(steps, "units")
            return "break"

        widget.bind("<MouseWheel>", _on_wheel, add="+")
        for child in widget.winfo_children():
            self._bind_mousewheel_recursive(
                child, canvas, allow_child_listbox_scroll=allow_child_listbox_scroll
            )

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # 1. Top path, status & incremental update bar
        top_frame = ctk.CTkFrame(self, fg_color=PALETTE["sidebar"], corner_radius=8)
        top_frame.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 6))
        top_frame.grid_columnconfigure(1, weight=1)
        top_frame.grid_columnconfigure(4, weight=1)

        ctk.CTkLabel(
            top_frame, text="Thư mục đọc (read_dir):", text_color=PALETTE["muted"], font=("Segoe UI", 12, "bold")
        ).grid(row=0, column=0, padx=(10, 6), pady=(8, 4), sticky="w")
        self.read_dir_var = tk.StringVar(value=self.app_config.read_dir)
        self.read_dir_entry = ctk.CTkEntry(
            top_frame, textvariable=self.read_dir_var, state="readonly", fg_color=PALETTE["card"], border_color=PALETTE["border"]
        )
        self.read_dir_entry.grid(row=0, column=1, padx=(0, 6), pady=(8, 4), sticky="ew")
        self.browse_read_btn = ctk.CTkButton(
            top_frame, text="Chọn đọc...", width=92, command=self._browse_read_dir
        )
        self.browse_read_btn.grid(row=0, column=2, padx=(0, 12), pady=(8, 4))

        ctk.CTkLabel(
            top_frame, text="Thư mục lưu (storage_dir):", text_color=PALETTE["muted"], font=("Segoe UI", 12, "bold")
        ).grid(row=0, column=3, padx=(0, 6), pady=(8, 4), sticky="w")
        self.storage_dir_var = tk.StringVar(value=self.app_config.storage_dir)
        self.storage_dir_entry = ctk.CTkEntry(
            top_frame, textvariable=self.storage_dir_var, state="readonly", fg_color=PALETTE["card"], border_color=PALETTE["border"]
        )
        self.storage_dir_entry.grid(row=0, column=4, padx=(0, 6), pady=(8, 4), sticky="ew")
        self.browse_storage_btn = ctk.CTkButton(
            top_frame, text="Chọn lưu...", width=92, fg_color=PALETTE["card_alt"], hover_color=PALETTE["border"], command=self._browse_storage_dir
        )
        self.browse_storage_btn.grid(row=0, column=5, padx=(0, 8), pady=(8, 4))

        self.reload_btn = ctk.CTkButton(
            top_frame, text="Tải lại", width=80, command=self.reload_catalog_async
        )
        self.reload_btn.grid(row=0, column=6, padx=(0, 8), pady=(8, 4))

        self.status_badge = ctk.CTkLabel(
            top_frame,
            text="Đang kiểm tra...",
            fg_color=PALETTE["card_alt"],
            text_color=PALETTE["text"],
            corner_radius=6,
            padx=10,
            pady=4,
            font=("Segoe UI", 12, "bold"),
        )
        self.status_badge.grid(row=0, column=7, padx=(0, 10), pady=(8, 4))

        # Incremental / Selective / Force Update + Ledger + Alt PDF Dir row
        update_bar = ctk.CTkFrame(top_frame, fg_color="transparent")
        update_bar.grid(row=1, column=0, columnspan=8, sticky="ew", padx=10, pady=(0, 8))
        update_bar.grid_columnconfigure(1, weight=1)

        self.incremental_var = tk.BooleanVar(value=True)
        self._update_file_mode_options: List[Tuple[str, str]] = [
            ("new_only", "Chỉ tải tệp MỚI & cập nhật tình trạng (Bỏ qua tệp đã tải/di chuyển)"),
            ("selective", "Tải bù theo danh sách chọn lọc"),
            ("force_all", "Tải lại toàn bộ tệp (--force-redownload-all)"),
        ]
        self._update_file_label_to_code: Dict[str, str] = {
            lbl: code for code, lbl in self._update_file_mode_options
        }
        self._update_file_code_to_label: Dict[str, str] = {
            code: lbl for code, lbl in self._update_file_mode_options
        }
        self.update_file_mode_var = tk.StringVar(value=self._update_file_mode_options[0][1])

        def _on_mode_menu_change(chosen_lbl: str) -> None:
            mode_code = self._update_file_label_to_code.get(chosen_lbl, "new_only")
            self.incremental_var.set(mode_code != "force_all")

        def _on_inc_checkbox_toggle() -> None:
            if self.incremental_var.get():
                if self._selected_update_file_mode() == "force_all":
                    self.update_file_mode_var.set(self._update_file_code_to_label["new_only"])
            else:
                self.update_file_mode_var.set(self._update_file_code_to_label["force_all"])

        self.incremental_checkbox = ctk.CTkCheckBox(
            update_bar,
            text="Chỉ tải mới/cập nhật tình trạng",
            variable=self.incremental_var,
            command=_on_inc_checkbox_toggle,
            text_color=PALETTE["text"],
            font=("Segoe UI", 11),
            width=215,
        )
        self.incremental_checkbox.grid(row=0, column=0, sticky="w", padx=(0, 6))

        self.update_file_mode_menu = ctk.CTkOptionMenu(
            update_bar,
            variable=self.update_file_mode_var,
            values=[lbl for _, lbl in self._update_file_mode_options],
            command=_on_mode_menu_change,
            width=390,
        )
        self.update_file_mode_menu.grid(row=0, column=1, sticky="w", padx=(0, 8))

        self.alt_dir_btn = ctk.CTkButton(
            update_bar,
            text="📂 PDF dự phòng...",
            width=130,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._browse_alt_files_dir,
        )
        self.alt_dir_btn.grid(row=0, column=2, padx=(0, 6), sticky="e")

        self.ledger_btn = ctk.CTkButton(
            update_bar,
            text="📋 Danh sách tệp đã tải",
            width=165,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._open_downloaded_files_ledger_dialog,
        )
        self.ledger_btn.grid(row=0, column=3, padx=(0, 6), sticky="e")

        self._update_target_options: List[Tuple[str, str]] = [
            ("part1", "Phần 1 (2.3.4 + BOM + Thiết bị)"),
            ("parts2_to_10", "Phần 2–10 (9 phân hệ)"),
            ("all_1_to_10", "Tất cả Phần 1–10"),
        ]
        self._update_target_label_to_scope = {
            label: code for code, label in self._update_target_options
        }
        self.update_target_var = tk.StringVar(value=self._update_target_options[0][1])
        self.update_target_menu = ctk.CTkOptionMenu(
            update_bar,
            variable=self.update_target_var,
            values=[label for _, label in self._update_target_options],
            width=215,
        )
        self.update_target_menu.grid(row=0, column=4, padx=(0, 8), sticky="e")

        self.repair_vault_btn = ctk.CTkButton(
            update_bar,
            text="🛠 Chuẩn hóa DB",
            width=128,
            fg_color="#b45309",
            hover_color="#92400e",
            command=self._open_vault_repair_dialog,
        )
        self.repair_vault_btn.grid(row=0, column=5, padx=(0, 6), sticky="e")

        self.update_data_btn = ctk.CTkButton(
            update_bar,
            text="Cập nhật dữ liệu",
            width=135,
            fg_color=PALETTE["accent"],
            hover_color=PALETTE["accent_hover"],
            command=self._open_update_dialog,
        )
        self.update_data_btn.grid(row=0, column=6, sticky="e")

        # 2. Missing-DB / Vault-Repair Banner
        self.banner_frame = ctk.CTkFrame(
            self, fg_color="#3b2614", border_color=PALETTE["warning"], border_width=1, corner_radius=8
        )
        self.banner_label = ctk.CTkLabel(
            self.banner_frame,
            text="",
            text_color="#ffd8a8",
            font=("Segoe UI", 12),
            anchor="w",
            justify="left",
        )
        self.banner_label.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        self.banner_repair_btn = ctk.CTkButton(
            self.banner_frame,
            text="🛠 Sửa ngay (100% Offline)",
            width=185,
            height=28,
            fg_color="#d97706",
            hover_color="#b45309",
            font=("Segoe UI", 11, "bold"),
            command=self._open_vault_repair_dialog,
        )
        self.banner_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        self.banner_frame.grid_remove()

        # 3. Main Body: Left Sidebar + Right Workspace Container
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 6))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(body, width=228, fg_color=PALETTE["sidebar"], corner_radius=8)
        sidebar.grid(row=0, column=0, sticky="ns", padx=(0, 8))
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            sidebar,
            text="Tài liệu chỉ thị sản xuất",
            text_color=PALETTE["text"],
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))

        self._nav_buttons: Dict[str, ctk.CTkButton] = {}
        nav_items: List[Tuple[str, str]] = []
        for sub in list_subsystems(include_disabled=True):
            if is_excluded_subsystem(sub.code) or is_excluded_subsystem(sub.name):
                continue
            nav_items.append((sub.code, f"{sub.id:02d}. {sub.name}"))
        nav_items.append(("ALL", "Tất cả (01–10)"))
        nav_items.append(("RECON", "Đối chiếu toàn bộ"))

        for idx, (nav_key, nav_label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                sidebar,
                text=nav_label,
                anchor="w",
                height=31,
                corner_radius=6,
                font=("Segoe UI", 11, "bold" if nav_key == "part1_bo234" else "normal"),
                fg_color=PALETTE["accent"] if nav_key == "part1_bo234" else "transparent",
                hover_color=PALETTE["card_alt"],
                text_color=PALETTE["text"],
                command=lambda k=nav_key: self._select_nav(k),
            )
            btn.grid(row=idx, column=0, sticky="ew", padx=8, pady=2)
            self._nav_buttons[nav_key] = btn

        # Right Workspace Container (Row 0: Nav History Bar, Row 1: View Host)
        right_shell = ctk.CTkFrame(body, fg_color="transparent")
        right_shell.grid(row=0, column=1, sticky="nsew")
        right_shell.grid_columnconfigure(0, weight=1)
        right_shell.grid_rowconfigure(1, weight=1)

        nav_bar = ctk.CTkFrame(right_shell, fg_color=PALETTE["sidebar"], corner_radius=8)
        nav_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.nav_back_btn = ctk.CTkButton(
            nav_bar,
            text="⬅ Quay lại",
            width=92,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            state="disabled",
            command=self._navigate_back,
        )
        self.nav_back_btn.pack(side="left", padx=(8, 4), pady=5)
        self.nav_fwd_btn = ctk.CTkButton(
            nav_bar,
            text="➡ Tiếp",
            width=76,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            state="disabled",
            command=self._navigate_forward,
        )
        self.nav_fwd_btn.pack(side="left", padx=(0, 10), pady=5)
        self.breadcrumb_label = ctk.CTkLabel(
            nav_bar,
            text="01. Bộ 2.3.4 điểm",
            text_color=PALETTE["muted"],
            font=("Segoe UI", 12, "bold"),
            anchor="w",
        )
        self.breadcrumb_label.pack(side="left", fill="x", expand=True, padx=(0, 10), pady=5)

        self.workspace_container = ctk.CTkFrame(right_shell, fg_color="transparent")
        self.workspace_container.grid(row=1, column=0, sticky="nsew")
        self.workspace_container.grid_columnconfigure(0, weight=1)
        self.workspace_container.grid_rowconfigure(0, weight=1)

        self.part1_view = ctk.CTkFrame(self.workspace_container, fg_color="transparent")
        self.other_parts_view = ctk.CTkFrame(self.workspace_container, fg_color="transparent")
        self.recon_view = ctk.CTkFrame(self.workspace_container, fg_color=PALETTE["sidebar"], corner_radius=8)

        self._build_part1_view(self.part1_view)
        self._build_other_parts_view(self.other_parts_view)
        self._build_reconciliation_view(self.recon_view)

        self.part1_view.grid(row=0, column=0, sticky="nsew")

        # 4. Footer status bar
        footer = ctk.CTkFrame(self, fg_color=PALETTE["sidebar"], height=28, corner_radius=6)
        footer.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 8))
        self.footer_var = tk.StringVar(value="Chế độ 100% Offline — Không kết nối mạng.")
        ctk.CTkLabel(
            footer, textvariable=self.footer_var, text_color=PALETTE["muted"], font=("Segoe UI", 11)
        ).pack(side="left", padx=10, pady=3)

    # ------------------------------------------------------------------
    # Browser-Style Navigation History Stack
    # ------------------------------------------------------------------

    def _current_nav_snapshot(self) -> Dict[str, str]:
        uid = ""
        query = ""
        if self._active_nav_key == "part1_bo234":
            sel = self.records_tree.selection() if hasattr(self, "records_tree") else ()
            uid = sel[0] if sel else ""
            query = self.search_var.get() if hasattr(self, "search_var") else ""
        elif self._active_nav_key != "RECON":
            sel = self.all_records_tree.selection() if hasattr(self, "all_records_tree") else ()
            uid = sel[0] if sel else ""
            query = self.all_search_var.get() if hasattr(self, "all_search_var") else ""
        return {
            "nav_key": self._active_nav_key,
            "subview": self._p1_subview_mode,
            "record_uid": uid,
            "query": query,
        }

    def _update_breadcrumb_and_history_buttons(self) -> None:
        if self._active_nav_key == "part1_bo234":
            base = "01. Bộ 2.3.4 điểm"
            if self._p1_subview_mode == "bom":
                base += " › Tra cứu BOM"
            elif self._p1_subview_mode == "equip":
                base += " › Danh sách thiết bị"
            elif self._current_detail:
                code = self._current_detail.get("item_code") or self._current_detail.get("doc_no") or ""
                if code:
                    base += f" › {code}"
        elif self._active_nav_key == "ALL":
            base = "Tất cả (01–10)"
            if self._all_current_detail:
                code = self._all_current_detail.get("doc_no") or self._all_current_detail.get("item_code") or ""
                if code:
                    base += f" › {code}"
        elif self._active_nav_key == "RECON":
            base = "Đối chiếu toàn bộ"
        else:
            sub = SUBSYSTEMS.get(self._active_nav_key)
            base = f"{sub.id:02d}. {sub.name}" if sub else self._active_nav_key
            if self._all_current_detail:
                code = self._all_current_detail.get("doc_no") or self._all_current_detail.get("item_code") or ""
                if code:
                    base += f" › {code}"

        self.breadcrumb_label.configure(text=base)
        self.nav_back_btn.configure(state="normal" if self._nav_history_idx > 0 else "disabled")
        self.nav_fwd_btn.configure(
            state="normal" if 0 <= self._nav_history_idx < len(self._nav_history) - 1 else "disabled"
        )

    def _push_nav_history(
        self,
        nav_key: Optional[str] = None,
        subview: Optional[str] = None,
        record_uid: Optional[str] = None,
        query: Optional[str] = None,
    ) -> None:
        if self._restoring_history:
            self._update_breadcrumb_and_history_buttons()
            return
        snap = self._current_nav_snapshot()
        if nav_key is not None:
            snap["nav_key"] = nav_key
        if subview is not None:
            snap["subview"] = subview
        if record_uid is not None:
            snap["record_uid"] = record_uid
        if query is not None:
            snap["query"] = query

        if 0 <= self._nav_history_idx < len(self._nav_history):
            if self._nav_history[self._nav_history_idx] == snap:
                self._update_breadcrumb_and_history_buttons()
                return

        if self._nav_history_idx < len(self._nav_history) - 1:
            self._nav_history = self._nav_history[: self._nav_history_idx + 1]
        self._nav_history.append(snap)
        if len(self._nav_history) > 80:
            self._nav_history = self._nav_history[-80:]
        self._nav_history_idx = len(self._nav_history) - 1
        self._update_breadcrumb_and_history_buttons()

    def _restore_nav_entry(self, entry: Dict[str, str]) -> None:
        self._restoring_history = True
        try:
            nav_key = entry.get("nav_key", "part1_bo234")
            subview = entry.get("subview", "main")
            uid = entry.get("record_uid", "")
            query = entry.get("query", "")
            if nav_key == "part1_bo234":
                if hasattr(self, "search_var"):
                    self.search_var.set(query)
                self._select_nav("part1_bo234", target_record_uid=uid or None, record_history=False)
                for lbl, mode_code in self._p1_subview_labels.items():
                    if mode_code == subview:
                        self.p1_subview_seg.set(lbl)
                        self._on_p1_subview_switched(lbl, record_history=False)
                        break
                if subview == "main":
                    self._run_search_now(select_uid=uid or None)
            elif nav_key == "RECON":
                self._select_nav("RECON", record_history=False)
            else:
                if hasattr(self, "all_search_var"):
                    self.all_search_var.set(query)
                self._select_nav(nav_key, target_record_uid=uid or None, record_history=False)
        finally:
            self._restoring_history = False
            self._update_breadcrumb_and_history_buttons()

    def _navigate_back(self) -> None:
        if self._nav_history_idx <= 0:
            return
        self._nav_history_idx -= 1
        self._restore_nav_entry(self._nav_history[self._nav_history_idx])

    def _navigate_forward(self) -> None:
        if self._nav_history_idx >= len(self._nav_history) - 1:
            return
        self._nav_history_idx += 1
        self._restore_nav_entry(self._nav_history[self._nav_history_idx])

    # ------------------------------------------------------------------
    # View A: 01. Bộ 2.3.4 điểm (with nested BOM & Equipment switcher)
    # ------------------------------------------------------------------

    def _build_part1_view(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        switcher_bar = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        switcher_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))

        self._p1_subview_labels: Dict[str, str] = {
            "Bộ tiêu chuẩn 2.3.4 điểm": "main",
            "Tra cứu BOM (MTR ↔ Linh kiện)": "bom",
            "Danh sách thiết bị khả sử dụng": "equip",
        }
        self.p1_subview_seg = ctk.CTkSegmentedButton(
            switcher_bar,
            values=list(self._p1_subview_labels.keys()),
            command=self._on_p1_subview_switched,
            selected_color=PALETTE["accent"],
            fg_color=PALETTE["card"],
        )
        self.p1_subview_seg.set("Bộ tiêu chuẩn 2.3.4 điểm")
        self.p1_subview_seg.pack(side="left", padx=10, pady=6)

        self.p1_subview_host = ctk.CTkFrame(parent, fg_color="transparent")
        self.p1_subview_host.grid(row=1, column=0, sticky="nsew")
        self.p1_subview_host.grid_columnconfigure(0, weight=1)
        self.p1_subview_host.grid_rowconfigure(0, weight=1)

        self.p1_main_frame = ctk.CTkFrame(self.p1_subview_host, fg_color="transparent")
        self.p1_bom_frame = ctk.CTkFrame(self.p1_subview_host, fg_color="transparent")
        self.p1_equip_frame = ctk.CTkFrame(self.p1_subview_host, fg_color="transparent")

        self._build_part1_main_subview(self.p1_main_frame)
        self._build_bom_subview(self.p1_bom_frame)
        self._build_equipment_subview(self.p1_equip_frame)

        self.p1_main_frame.grid(row=0, column=0, sticky="nsew")

    def _on_p1_subview_switched(self, label: str, record_history: bool = True) -> None:
        mode = self._p1_subview_labels.get(label, "main")
        self._p1_subview_mode = mode
        for f in (self.p1_main_frame, self.p1_bom_frame, self.p1_equip_frame):
            f.grid_remove()
        if mode == "bom":
            self.p1_bom_frame.grid(row=0, column=0, sticky="nsew")
        elif mode == "equip":
            self.p1_equip_frame.grid(row=0, column=0, sticky="nsew")
        else:
            self.p1_main_frame.grid(row=0, column=0, sticky="nsew")
        if record_history:
            self._push_nav_history(nav_key="part1_bo234", subview=mode)
        else:
            self._update_breadcrumb_and_history_buttons()

    def _build_part1_main_subview(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(3, weight=1)

        # Row 0: Compact quick search + lifecycle filters
        qbar = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        qbar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        qbar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            qbar, text="Mã số bộ tiêu chuẩn cần tra:", text_color=PALETTE["muted"], font=("Segoe UI", 12, "bold")
        ).grid(row=0, column=0, padx=(10, 6), pady=(7, 4), sticky="w")

        self.search_var = tk.StringVar(value=self.app_config.last_search_query)
        self.search_entry = ctk.CTkEntry(
            qbar,
            textvariable=self.search_var,
            placeholder_text="Mã tiêu chuẩn, mã MTR, tên, không dấu, đ/Đ, tiếng Nhật...",
            fg_color=PALETTE["card"],
            border_color=PALETTE["border"],
        )
        self.search_entry.grid(row=0, column=1, padx=(0, 8), pady=(7, 4), sticky="ew")
        self.search_entry.bind("<KeyRelease>", self._on_search_key_release)
        self.search_entry.bind("<Return>", lambda _e: self._run_search_now(persist_query=True))

        ctk.CTkButton(
            qbar, text="Tìm kiếm", width=84, command=lambda: self._run_search_now(persist_query=True)
        ).grid(row=0, column=2, padx=(0, 6), pady=(7, 4))

        ctk.CTkButton(
            qbar,
            text="Xóa bộ lọc",
            width=84,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._clear_filters,
        ).grid(row=0, column=3, padx=(0, 6), pady=(7, 4))

        self.p1_adv_toggle_btn = ctk.CTkButton(
            qbar,
            text=f"▼ Mở Tra cứu chi tiết ({len(_PART1_ADV_FIELD_DEFS)} tiêu chí)",
            width=210,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._toggle_p1_advanced_filters,
        )
        self.p1_adv_toggle_btn.grid(row=0, column=4, padx=(0, 6), pady=(7, 4))

        self.export_btn = ctk.CTkButton(
            qbar,
            text="Xuất đang lọc",
            width=110,
            fg_color=PALETTE["success"],
            hover_color="#178250",
            command=self._export_filtered_clicked,
        )
        self.export_btn.grid(row=0, column=5, padx=(0, 10), pady=(7, 4))

        qbar_filters = ctk.CTkFrame(qbar, fg_color="transparent")
        qbar_filters.grid(row=1, column=0, columnspan=6, sticky="ew", padx=10, pady=(0, 6))

        self.p1_file_ext_var = tk.StringVar(value="Loại file: Tất cả")
        self.p1_file_ext_menu = ctk.CTkOptionMenu(
            qbar_filters,
            variable=self.p1_file_ext_var,
            values=["Loại file: Tất cả"],
            width=135,
            height=26,
            command=lambda _v: self._run_search_now(),
        )
        self.p1_file_ext_menu.pack(side="left", padx=(0, 6))

        self.p1_file_status_var = tk.StringVar(value="Trạng thái tệp: Tất cả")
        self.p1_file_status_menu = ctk.CTkOptionMenu(
            qbar_filters,
            variable=self.p1_file_status_var,
            values=["Trạng thái tệp: Tất cả", "Đã tải OK", "Chưa tải / Lỗi"],
            width=158,
            height=26,
            command=lambda _v: self._run_search_now(),
        )
        self.p1_file_status_menu.pack(side="left", padx=(0, 6))

        self.p1_usage_status_var = tk.StringVar(value="Tình trạng: Tất cả")
        self.p1_usage_status_menu = ctk.CTkOptionMenu(
            qbar_filters,
            variable=self.p1_usage_status_var,
            values=["Tình trạng: Tất cả", "Đang sử dụng", "Đã hủy", "Không còn sử dụng"],
            width=165,
            height=26,
            command=lambda _v: self._run_search_now(),
        )
        self.p1_usage_status_menu.pack(side="left", padx=(0, 6))

        self.p1_khsx_var = tk.StringVar(value="KHSX: Tất cả")
        self.p1_khsx_menu = ctk.CTkOptionMenu(
            qbar_filters,
            variable=self.p1_khsx_var,
            values=["KHSX: Tất cả", "Có", "Không"],
            width=120,
            height=26,
            command=lambda _v: self._run_search_now(),
        )
        self.p1_khsx_menu.pack(side="left", padx=(0, 6))

        # Row 1: Compact 1-line Active Filter Chips bar (hidden when empty)
        self.p1_chips_frame = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=6, height=32)
        self.p1_chips_frame.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        self.p1_chips_frame.grid_remove()

        # Row 2: Bounded-height collapsible TRA CỨU CHI TIẾT (starts COLLAPSED!)
        self.p1_adv_frame = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8, height=205)
        self.p1_adv_frame.grid_propagate(False)
        self.p1_adv_frame.grid_columnconfigure(0, weight=1)
        self.p1_adv_frame.grid_rowconfigure(0, weight=1)

        adv_canvas = tk.Canvas(self.p1_adv_frame, bg=PALETTE["sidebar"], highlightthickness=0, bd=0, height=195)
        adv_vsb = ttk.Scrollbar(self.p1_adv_frame, orient="vertical", command=adv_canvas.yview)
        adv_inner = tk.Frame(adv_canvas, bg=PALETTE["sidebar"])
        adv_win = adv_canvas.create_window((0, 0), window=adv_inner, anchor="nw")
        adv_canvas.configure(yscrollcommand=adv_vsb.set)
        adv_canvas.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=4)
        adv_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=4)

        adv_canvas.bind("<Configure>", lambda e: adv_canvas.itemconfigure(adv_win, width=e.width))
        adv_inner.bind("<Configure>", lambda _e: adv_canvas.configure(scrollregion=adv_canvas.bbox("all")))

        self.p1_adv_vars: Dict[str, tk.StringVar] = {}
        cols_per_row = 4
        for c_idx in range(cols_per_row):
            adv_inner.grid_columnconfigure(c_idx * 2 + 1, weight=1)

        for idx, (fkey, flabel) in enumerate(_PART1_ADV_FIELD_DEFS):
            r = idx // cols_per_row
            c = (idx % cols_per_row) * 2
            tk.Label(
                adv_inner,
                text=f"{flabel}:",
                bg=PALETTE["sidebar"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 9),
                anchor="w",
            ).grid(row=r, column=c, padx=(8, 4), pady=3, sticky="w")
            var = tk.StringVar()
            self.p1_adv_vars[fkey] = var
            ent = ctk.CTkEntry(
                adv_inner,
                textvariable=var,
                height=26,
                fg_color=PALETTE["card"],
                border_color=PALETTE["border"],
                font=("Segoe UI", 11),
            )
            ent.grid(row=r, column=c + 1, padx=(0, 8), pady=3, sticky="ew")
            ent.bind("<Return>", lambda _e: self._run_search_now())

        self._bind_mousewheel_recursive(adv_inner, adv_canvas, allow_child_listbox_scroll=False)
        self.p1_adv_frame.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        self.p1_adv_frame.grid_remove()  # Collapsed by default

        # Row 3: Draggable Vertical tk.PanedWindow
        self.p1_paned = tk.PanedWindow(
            parent,
            orient=tk.VERTICAL,
            sashwidth=8,
            sashrelief=tk.RAISED,
            bg=PALETTE["border"],
            bd=0,
        )
        self.p1_paned.grid(row=3, column=0, sticky="nsew")

        # Top Pane: Results Treeview
        res_panel = ctk.CTkFrame(self.p1_paned, fg_color=PALETTE["sidebar"], corner_radius=8)
        res_panel.grid_columnconfigure(0, weight=1)
        res_panel.grid_rowconfigure(1, weight=1)

        res_hdr = ctk.CTkFrame(res_panel, fg_color="transparent")
        res_hdr.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(6, 4))
        self.result_count_label = ctk.CTkLabel(
            res_hdr, text="Kết quả: 0 bản ghi", text_color=PALETTE["text"], font=("Segoe UI", 12, "bold")
        )
        self.result_count_label.pack(side="left")

        # 3 quick-layout buttons
        ctk.CTkButton(
            res_hdr,
            text="Phóng to Chi tiết",
            width=120,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            font=("Segoe UI", 11),
            command=lambda: self._set_p1_paned_ratio(0.25),
        ).pack(side="right", padx=(4, 0))
        ctk.CTkButton(
            res_hdr,
            text="Cân đối",
            width=75,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            font=("Segoe UI", 11),
            command=lambda: self._set_p1_paned_ratio(0.42),
        ).pack(side="right", padx=(4, 0))
        ctk.CTkButton(
            res_hdr,
            text="Bảng rộng",
            width=85,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            font=("Segoe UI", 11),
            command=lambda: self._set_p1_paned_ratio(0.68),
        ).pack(side="right")

        p1_cols = (
            "stt",
            "item_code",
            "product_type",
            "pkg_pallet",
            "pkg_carton",
            "set_type",
            "department",
            "status",
            "doc_status",
            "customer",
            "att_count",
        )
        self.records_tree = ttk.Treeview(
            res_panel,
            columns=p1_cols,
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
            height=9,
        )
        p1_headings = {
            "stt": ("STT", 45, "center"),
            "item_code": ("Mã số bộ tiêu chuẩn", 145, "w"),
            "product_type": ("Chủng loại", 100, "w"),
            "pkg_pallet": ("PKG Palet", 90, "w"),
            "pkg_carton": ("PKG Carton", 90, "w"),
            "set_type": ("Phân loại bộ", 90, "w"),
            "department": ("Line/Phòng", 90, "w"),
            "status": ("KHSX", 60, "center"),
            "doc_status": ("Tình trạng", 115, "center"),
            "customer": ("Khách hàng", 150, "w"),
            "att_count": ("Tệp OK/Tổng", 85, "center"),
        }
        for col, (text, width, anchor) in p1_headings.items():
            self.records_tree.heading(col, text=text)
            self.records_tree.column(
                col, width=width, minwidth=40, anchor=anchor, stretch=(col in ("item_code", "customer"))
            )
        self.records_tree.tag_configure("even", background=PALETTE["row_even"])
        self.records_tree.tag_configure("odd", background=PALETTE["row_odd"])

        rec_vsb = ttk.Scrollbar(res_panel, orient="vertical", command=self.records_tree.yview)
        rec_hsb = ttk.Scrollbar(res_panel, orient="horizontal", command=self.records_tree.xview)
        self.records_tree.configure(yscrollcommand=rec_vsb.set, xscrollcommand=rec_hsb.set)
        self.records_tree.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(0, 0))
        rec_vsb.grid(row=1, column=1, sticky="ns", padx=(0, 6), pady=(0, 0))
        rec_hsb.grid(row=2, column=0, sticky="ew", padx=(8, 0), pady=(0, 6))
        self.records_tree.bind("<<TreeviewSelect>>", self._on_record_selected)

        # Bottom Pane: Clickable Spec Bar + Detail Sub-tabs
        det_panel = ctk.CTkFrame(self.p1_paned, fg_color=PALETTE["sidebar"], corner_radius=8)
        det_panel.grid_columnconfigure(0, weight=1)
        det_panel.grid_rowconfigure(1, weight=1)

        spec_bar = ctk.CTkFrame(det_panel, fg_color=PALETTE["card"], corner_radius=6)
        spec_bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 4))

        # Clickable Chủng loại & Line chips + 7 Specs
        ctk.CTkLabel(
            spec_bar, text="Chủng loại:", text_color=PALETTE["muted"], font=("Segoe UI", 11, "bold")
        ).pack(side="left", padx=(8, 2), pady=4)
        self.p1_ptype_btn = ctk.CTkButton(
            spec_bar,
            text="🔗 -",
            width=75,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            font=("Segoe UI", 11, "bold"),
            command=self._jump_by_selected_product_type,
        )
        self.p1_ptype_btn.pack(side="left", padx=(0, 6), pady=4)

        ctk.CTkLabel(
            spec_bar, text="Line:", text_color=PALETTE["muted"], font=("Segoe UI", 11, "bold")
        ).pack(side="left", padx=(4, 2), pady=4)
        self.p1_line_btn = ctk.CTkButton(
            spec_bar,
            text="🔗 -",
            width=70,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            font=("Segoe UI", 11),
            command=self._jump_by_selected_line,
        )
        self.p1_line_btn.pack(side="left", padx=(0, 6), pady=4)

        self._spec_value_labels: Dict[str, ctk.CTkLabel] = {}
        for spec_name in PART1_SPEC_ORDER:
            if spec_name == "Mã số rotor":
                ctk.CTkLabel(
                    spec_bar, text="Rotor:", text_color=PALETTE["muted"], font=("Segoe UI", 11, "bold")
                ).pack(side="left", padx=(4, 2), pady=4)
                self.rotor_btn = ctk.CTkButton(
                    spec_bar,
                    text="🔗 -",
                    width=80,
                    height=24,
                    fg_color=PALETTE["card_alt"],
                    hover_color=PALETTE["accent"],
                    font=("Segoe UI", 11, "bold"),
                    command=self._filter_by_selected_rotor,
                )
                self.rotor_btn.pack(side="left", padx=(0, 6), pady=4)
            else:
                ctk.CTkLabel(
                    spec_bar,
                    text=f"{spec_name}:",
                    text_color=PALETTE["muted"],
                    font=("Segoe UI", 11, "bold"),
                ).pack(side="left", padx=(4, 2), pady=4)
                val_lbl = ctk.CTkLabel(
                    spec_bar, text="-", text_color=PALETTE["text"], font=("Segoe UI", 11)
                )
                val_lbl.pack(side="left", padx=(0, 6), pady=4)
                self._spec_value_labels[spec_name] = val_lbl

        self.p1_doc_status_badge = ctk.CTkLabel(
            spec_bar,
            text="-",
            fg_color=PALETTE["card_alt"],
            text_color=PALETTE["text"],
            corner_radius=5,
            padx=8,
            pady=2,
            font=("Segoe UI", 11, "bold"),
        )
        self.p1_doc_status_badge.pack(side="right", padx=(4, 6), pady=4)

        ctk.CTkButton(
            spec_bar,
            text="Mở trang gốc",
            width=100,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._open_raw_page,
        ).pack(side="right", padx=8, pady=4)

        self.tabview = ctk.CTkTabview(
            det_panel,
            fg_color=PALETTE["sidebar"],
            segmented_button_fg_color=PALETTE["card"],
            segmented_button_selected_color=PALETTE["accent"],
        )
        self.tabview.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 6))

        tab_grid = self.tabview.add("14 Nhóm tài liệu (Lưới 3 cột)")
        tab_all_att = self.tabview.add("Tất cả Tệp đính kèm")
        tab_bom_match = self.tabview.add("BOM của mã này")
        tab_eq_match = self.tabview.add("Thiết bị theo Chủng loại")
        tab_cross = self.tabview.add("Liên kết chéo (Phần 2–10)")

        self._build_p1_14grid_tab(tab_grid)
        self._build_p1_all_attachments_tab(tab_all_att)
        self._build_p1_bom_match_tab(tab_bom_match)
        self._build_p1_equip_match_tab(tab_eq_match)
        self._build_p1_cross_links_tab(tab_cross)

        self.p1_paned.add(res_panel, minsize=180, stretch="always")
        self.p1_paned.add(det_panel, minsize=220, stretch="always")

    def _set_p1_paned_ratio(self, top_ratio: float) -> None:
        if self._is_closing or not hasattr(self, "p1_paned"):
            return
        self.p1_paned.update_idletasks()
        total_h = self.p1_paned.winfo_height()
        if total_h < 300:
            total_h = 620
        y = max(180, min(int(total_h * top_ratio), max(220, total_h - 220)))
        try:
            self.p1_paned.sash_place(0, 0, y)
        except tk.TclError:
            pass

    def _build_p1_14grid_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        # Toolbar above scrollable 14-category grid
        abar = ctk.CTkFrame(parent, fg_color="transparent")
        abar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 4))
        ctk.CTkButton(
            abar, text="Xem / Mở tệp", width=110, height=26, command=self._open_selected_grid_item
        ).pack(side="left", padx=(0, 5))
        ctk.CTkButton(
            abar,
            text="Mở thư mục",
            width=96,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._open_selected_grid_folder,
        ).pack(side="left", padx=(0, 5))
        ctk.CTkButton(
            abar,
            text="Sao chép đường dẫn",
            width=132,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._copy_selected_grid_path,
        ).pack(side="left", padx=(0, 5))
        ctk.CTkButton(
            abar,
            text="🔗 Liên kết",
            width=92,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._open_selected_grid_cross_link,
        ).pack(side="left", padx=(0, 5))

        self.grid_shared_btn = ctk.CTkButton(
            abar,
            text="🔗 Xem các mã dùng chung",
            width=168,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._show_shared_records_for_grid_item,
        )
        self.grid_shared_btn.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            abar,
            text="▲ Lên đầu",
            width=80,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=lambda: self.cat_canvas.yview_moveto(0.0),
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            abar,
            text="▼ Xuống cuối",
            width=95,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=lambda: self.cat_canvas.yview_moveto(1.0),
        ).pack(side="left", padx=(0, 10))

        self.collapse_empty_var = tk.BooleanVar(value=True)
        self.collapse_empty_checkbox = ctk.CTkCheckBox(
            abar,
            text="Thu gọn nhóm trống (0)",
            variable=self.collapse_empty_var,
            text_color=PALETTE["text"],
            font=("Segoe UI", 11),
            command=self._refresh_14_grid_layout,
        )
        self.collapse_empty_checkbox.pack(side="left", padx=(0, 10))

        self.grid_selected_info_label = ctk.CTkLabel(
            abar,
            text="Nhấp đúp tài liệu để mở ngay.",
            text_color=PALETTE["muted"],
            font=("Segoe UI", 11),
            anchor="w",
        )
        self.grid_selected_info_label.pack(side="left", fill="x", expand=True)

        # Scrollable tk.Canvas + ttk.Scrollbar + inner tk.Frame
        scroll_host = ctk.CTkFrame(parent, fg_color=PALETTE["bg"], corner_radius=6)
        scroll_host.grid(row=1, column=0, sticky="nsew", padx=2, pady=(0, 2))
        scroll_host.grid_columnconfigure(0, weight=1)
        scroll_host.grid_rowconfigure(0, weight=1)

        self.cat_canvas = tk.Canvas(scroll_host, bg=PALETTE["bg"], highlightthickness=0, bd=0)
        cat_vsb = ttk.Scrollbar(scroll_host, orient="vertical", command=self.cat_canvas.yview)
        self.cat_inner_frame = tk.Frame(self.cat_canvas, bg=PALETTE["bg"])
        self._cat_canvas_win = self.cat_canvas.create_window(
            (0, 0), window=self.cat_inner_frame, anchor="nw"
        )
        self.cat_canvas.configure(yscrollcommand=cat_vsb.set)

        self.cat_canvas.grid(row=0, column=0, sticky="nsew")
        cat_vsb.grid(row=0, column=1, sticky="ns")

        self.cat_canvas.bind(
            "<Configure>",
            lambda e: self.cat_canvas.itemconfigure(self._cat_canvas_win, width=e.width),
        )
        self.cat_inner_frame.bind(
            "<Configure>",
            lambda _e: self.cat_canvas.configure(scrollregion=self.cat_canvas.bbox("all")),
        )

        for col_i in range(3):
            self.cat_inner_frame.grid_columnconfigure(col_i, weight=1, uniform="catcol")

        self._cat_cards: List[ctk.CTkFrame] = []
        self._cat_headers: List[ctk.CTkLabel] = []
        self._cat_open_btns: List[ctk.CTkButton] = []
        self._cat_listbox_frames: List[tk.Frame] = []
        self._cat_listboxes: List[tk.Listbox] = []

        for idx, cat_name in enumerate(PART1_14_CATEGORIES):
            r = idx // 3
            c = idx % 3
            box = ctk.CTkFrame(
                self.cat_inner_frame,
                fg_color=PALETTE["card"],
                corner_radius=6,
                border_width=1,
                border_color=PALETTE["border"],
            )
            box.grid(row=r, column=c, sticky="nsew", padx=4, pady=4)
            box.grid_columnconfigure(0, weight=1)
            box.grid_rowconfigure(1, weight=1)
            self._cat_cards.append(box)

            hdr_row = ctk.CTkFrame(box, fg_color="transparent")
            hdr_row.grid(row=0, column=0, sticky="ew", padx=6, pady=(4, 2))
            hdr_row.grid_columnconfigure(0, weight=1)

            hdr = ctk.CTkLabel(
                hdr_row,
                text=f"{idx + 1}. {cat_name} (0)",
                text_color=PALETTE["muted"],
                font=("Segoe UI", 11, "bold"),
                anchor="w",
            )
            hdr.grid(row=0, column=0, sticky="ew")
            self._cat_headers.append(hdr)

            open_btn = ctk.CTkButton(
                hdr_row,
                text="Xem",
                width=46,
                height=20,
                font=("Segoe UI", 10, "bold"),
                fg_color=PALETTE["accent"],
                hover_color=PALETTE["accent_hover"],
                command=lambda cat_idx=idx: self._open_card_item(cat_idx),
            )
            open_btn.grid(row=0, column=1, padx=(4, 0))
            open_btn.grid_remove()
            self._cat_open_btns.append(open_btn)

            lb_frame = tk.Frame(box, bg=PALETTE["card"])
            lb_frame.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
            lb_frame.grid_columnconfigure(0, weight=1)
            lb_frame.grid_rowconfigure(0, weight=1)
            self._cat_listbox_frames.append(lb_frame)

            lb = tk.Listbox(
                lb_frame,
                bg=PALETTE["card"],
                fg=PALETTE["text"],
                selectbackground=PALETTE["accent"],
                selectforeground="#ffffff",
                activestyle="none",
                font=("Segoe UI", 10),
                highlightthickness=0,
                borderwidth=0,
                exportselection=False,
                height=3,
            )
            vsb = ttk.Scrollbar(lb_frame, orient="vertical", command=lb.yview)
            lb.configure(yscrollcommand=vsb.set)
            lb.grid(row=0, column=0, sticky="nsew")
            vsb.grid(row=0, column=1, sticky="ns")

            lb.bind("<<ListboxSelect>>", lambda _e, cat_idx=idx: self._on_grid_listbox_select(cat_idx))
            lb.bind("<Double-Button-1>", lambda _e, cat_idx=idx: self._on_grid_listbox_double_click(cat_idx))
            self._cat_listboxes.append(lb)

        self._bind_mousewheel_recursive(self.cat_inner_frame, self.cat_canvas, allow_child_listbox_scroll=True)

    def _refresh_14_grid_layout(self) -> None:
        collapse_empty = bool(self.collapse_empty_var.get())
        for idx in range(len(PART1_14_CATEGORIES)):
            items = self._cat_box_items[idx]
            lb = self._cat_listboxes[idx]
            lb_frame = self._cat_listbox_frames[idx]
            hdr = self._cat_headers[idx]
            open_btn = self._cat_open_btns[idx]
            if items:
                hdr.configure(text_color=PALETTE["text"])
                open_btn.grid()
                lb.configure(height=min(max(3, len(items)), 8))
                lb_frame.grid()
            else:
                hdr.configure(text_color=PALETTE["muted"])
                open_btn.grid_remove()
                if collapse_empty:
                    lb_frame.grid_remove()
                else:
                    lb.configure(height=2)
                    lb_frame.grid()
        self.cat_inner_frame.update_idletasks()
        self.cat_canvas.configure(scrollregion=self.cat_canvas.bbox("all"))

    def _build_p1_all_attachments_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)

        att_frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        att_frame.grid(row=0, column=0, sticky="nsew", padx=4, pady=(4, 6))
        att_frame.grid_rowconfigure(0, weight=1)
        att_frame.grid_columnconfigure(0, weight=1)

        att_cols = ("filename", "ext", "size", "dl_status", "exists")
        self.attachments_tree = ttk.Treeview(
            att_frame,
            columns=att_cols,
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, width, anchor in (
            ("filename", "Tên tệp đính kèm", 340, "w"),
            ("ext", "Đuôi", 65, "center"),
            ("size", "Dung lượng", 95, "e"),
            ("dl_status", "Trạng thái tải", 100, "center"),
            ("exists", "Trên đĩa", 80, "center"),
        ):
            self.attachments_tree.heading(col, text=text)
            self.attachments_tree.column(col, width=width, minwidth=45, anchor=anchor, stretch=(col == "filename"))

        att_vsb = ttk.Scrollbar(att_frame, orient="vertical", command=self.attachments_tree.yview)
        self.attachments_tree.configure(yscrollcommand=att_vsb.set)
        self.attachments_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        att_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)
        self.attachments_tree.bind("<Double-1>", lambda _e: self._open_selected_attachment())

        action_bar = ctk.CTkFrame(parent, fg_color="transparent")
        action_bar.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 4))
        ctk.CTkButton(action_bar, text="Mở tệp", width=110, command=self._open_selected_attachment).pack(
            side="left", padx=(0, 8)
        )
        ctk.CTkButton(
            action_bar,
            text="Mở thư mục",
            width=120,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._open_selected_attachment_folder,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            action_bar,
            text="Sao chép đường dẫn",
            width=155,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._copy_selected_attachment_path,
        ).pack(side="left", padx=(0, 8))
        self.att_shared_btn = ctk.CTkButton(
            action_bar,
            text="🔗 Xem các mã dùng chung",
            width=175,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._show_shared_records_for_p1_attachment,
        )
        self.att_shared_btn.pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            action_bar,
            text="Mở trang gốc",
            width=120,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._open_raw_page,
        ).pack(side="left")

    def _build_p1_bom_match_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 4))
        ctk.CTkButton(
            bar,
            text="📄 Mở bản vẽ Phần 3",
            width=155,
            height=26,
            command=self._open_part3_from_p1_bom,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            bar,
            text="🔗 Các Motor dùng linh kiện này",
            width=210,
            height=26,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._find_motors_from_p1_bom,
        ).pack(side="left")

        frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        frame.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        self.p1_bom_tree = ttk.Treeview(
            frame,
            columns=("mtr_code", "comp_code", "comp_name", "model", "customer_name", "pm_level", "part3_status"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("mtr_code", "Mã số MTR", 115),
            ("comp_code", "Mã số LK", 115),
            ("comp_name", "Tên LK", 220),
            ("model", "Model", 95),
            ("customer_name", "Khách hàng", 135),
            ("pm_level", "Cấp", 55),
            ("part3_status", "Bản vẽ (Phần 3)", 125),
        ):
            self.p1_bom_tree.heading(col, text=text)
            self.p1_bom_tree.column(col, width=w, minwidth=45, anchor="w", stretch=(col == "comp_name"))

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.p1_bom_tree.yview)
        self.p1_bom_tree.configure(yscrollcommand=vsb.set)
        self.p1_bom_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)
        self.p1_bom_tree.bind("<Double-1>", lambda _e: self._open_part3_from_p1_bom())

    def _build_p1_equip_match_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        frame.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        self.p1_equip_tree = ttk.Treeview(
            frame,
            columns=("process_code", "process_name", "device_code", "device_name", "quantity", "note"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("process_code", "Chủng loại / Công đoạn", 150),
            ("process_name", "Tên công đoạn", 160),
            ("device_code", "Mã thiết bị", 120),
            ("device_name", "Tên thiết bị", 220),
            ("quantity", "SL", 55),
            ("note", "Ghi chú", 180),
        ):
            self.p1_equip_tree.heading(col, text=text)
            self.p1_equip_tree.column(col, width=w, minwidth=45, anchor="w", stretch=(col == "device_name"))

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.p1_equip_tree.yview)
        self.p1_equip_tree.configure(yscrollcommand=vsb.set)
        self.p1_equip_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)

    def _build_p1_cross_links_tab(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)
        parent.grid_rowconfigure(3, weight=2)

        ctk.CTkLabel(
            parent, text="Từ khóa liên kết của bản ghi đang chọn:", text_color=PALETTE["text"], font=("Segoe UI", 11, "bold")
        ).grid(row=0, column=0, sticky="w", padx=6, pady=(4, 2))

        own_frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        own_frame.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 6))
        own_frame.grid_rowconfigure(0, weight=1)
        own_frame.grid_columnconfigure(0, weight=1)

        self.own_links_tree = ttk.Treeview(
            own_frame,
            columns=("link_type", "link_key_norm", "link_key_raw", "target_hint"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("link_type", "Loại", 95),
            ("link_key_norm", "Khóa chuẩn hóa", 160),
            ("link_key_raw", "Giá trị gốc", 160),
            ("target_hint", "Gợi ý phân hệ", 130),
        ):
            self.own_links_tree.heading(col, text=text)
            self.own_links_tree.column(col, width=w, minwidth=60, anchor="w")

        own_vsb = ttk.Scrollbar(own_frame, orient="vertical", command=self.own_links_tree.yview)
        self.own_links_tree.configure(yscrollcommand=own_vsb.set)
        self.own_links_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=4)
        own_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=4)

        rel_hdr = ctk.CTkFrame(parent, fg_color="transparent")
        rel_hdr.grid(row=2, column=0, sticky="ew", padx=6, pady=(0, 2))
        ctk.CTkLabel(
            rel_hdr,
            text="Liên kết chéo thông minh (01, BOM, Thiết bị, 02..10):",
            text_color=PALETTE["text"],
            font=("Segoe UI", 11, "bold"),
        ).pack(side="left")
        ctk.CTkButton(
            rel_hdr,
            text="↪ Nhảy tới bản ghi gốc",
            width=155,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._jump_from_p1_cross_link,
        ).pack(side="right", padx=(4, 0))
        ctk.CTkButton(
            rel_hdr,
            text="📄 Mở tệp ngay",
            width=120,
            height=24,
            command=self._open_file_from_p1_cross_link,
        ).pack(side="right")

        rel_frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        rel_frame.grid(row=3, column=0, sticky="nsew", padx=4, pady=(0, 4))
        rel_frame.grid_rowconfigure(0, weight=1)
        rel_frame.grid_columnconfigure(0, weight=1)

        self.related_links_tree = ttk.Treeview(
            rel_frame,
            columns=("subsystem", "match_reason", "doc_no", "title", "file_ready"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("subsystem", "Phân hệ", 155),
            ("match_reason", "Lý do khớp", 190),
            ("doc_no", "Mã tài liệu", 115),
            ("title", "Tiêu đề", 220),
            ("file_ready", "Tệp", 65),
        ):
            self.related_links_tree.heading(col, text=text)
            self.related_links_tree.column(col, width=w, minwidth=50, anchor="w", stretch=(col == "title"))

        rel_vsb = ttk.Scrollbar(rel_frame, orient="vertical", command=self.related_links_tree.yview)
        self.related_links_tree.configure(yscrollcommand=rel_vsb.set)
        self.related_links_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=4)
        rel_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=4)
        self.related_links_tree.bind("<Double-1>", lambda _e: self._jump_from_p1_cross_link())

    def _build_bom_subview(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        bar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            bar, text="Tìm BOM:", text_color=PALETTE["muted"], font=("Segoe UI", 12, "bold")
        ).grid(row=0, column=0, padx=(10, 6), pady=8, sticky="w")

        self.bom_search_var = tk.StringVar()
        self.bom_search_entry = ctk.CTkEntry(
            bar,
            textvariable=self.bom_search_var,
            placeholder_text="Model, Mã MTR, PartNo, Mã linh kiện con, Tên linh kiện, Khách hàng...",
            fg_color=PALETTE["card"],
            border_color=PALETTE["border"],
        )
        self.bom_search_entry.grid(row=0, column=1, padx=(0, 8), pady=8, sticky="ew")
        self.bom_search_entry.bind("<KeyRelease>", self._on_bom_key_release)
        self.bom_search_entry.bind("<Return>", lambda _e: self._run_bom_search_now())

        ctk.CTkButton(
            bar,
            text="Xóa lọc",
            width=72,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._clear_bom_filter,
        ).grid(row=0, column=2, padx=(0, 6), pady=8)

        ctk.CTkButton(
            bar,
            text="📄 Mở bản vẽ Phần 3",
            width=155,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._open_part3_from_bom_view,
        ).grid(row=0, column=3, padx=(0, 6), pady=8)

        ctk.CTkButton(
            bar,
            text="🔗 Các Motor dùng LK này",
            width=185,
            command=self._jump_from_bom_to_part1,
        ).grid(row=0, column=4, padx=(0, 8), pady=8)

        self.bom_count_label = ctk.CTkLabel(
            bar, text="BOM: 0 dòng", text_color=PALETTE["text"], font=("Segoe UI", 12, "bold")
        )
        self.bom_count_label.grid(row=0, column=5, padx=(0, 10), pady=8)

        tree_frame = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        tree_frame.grid(row=1, column=0, sticky="nsew")
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)

        bom_cols = ("model", "mtr_code", "part_no", "mtr_desc", "comp_code", "comp_name", "customer_name", "pm_level")
        self.bom_tree = ttk.Treeview(
            tree_frame,
            columns=bom_cols,
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("model", "Model", 110),
            ("mtr_code", "Mã MTR", 125),
            ("part_no", "Part No", 115),
            ("mtr_desc", "Mô tả MTR", 210),
            ("comp_code", "Mã LK con", 115),
            ("comp_name", "Tên LK con", 210),
            ("customer_name", "Khách hàng", 160),
            ("pm_level", "PM", 65),
        ):
            self.bom_tree.heading(col, text=text)
            self.bom_tree.column(col, width=w, minwidth=50, anchor="w", stretch=(col in ("mtr_desc", "comp_name")))

        self.bom_tree.tag_configure("even", background=PALETTE["row_even"])
        self.bom_tree.tag_configure("odd", background=PALETTE["row_odd"])

        bom_vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.bom_tree.yview)
        bom_hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.bom_tree.xview)
        self.bom_tree.configure(yscrollcommand=bom_vsb.set, xscrollcommand=bom_hsb.set)
        self.bom_tree.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=(8, 0))
        bom_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=(8, 0))
        bom_hsb.grid(row=1, column=0, sticky="ew", padx=(8, 0), pady=(0, 8))
        self.bom_tree.bind("<Double-1>", lambda _e: self._jump_from_bom_to_part1())

    def _build_equipment_subview(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        bar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            bar, text="Tìm thiết bị:", text_color=PALETTE["muted"], font=("Segoe UI", 12, "bold")
        ).grid(row=0, column=0, padx=(10, 6), pady=8, sticky="w")

        self.equip_search_var = tk.StringVar()
        self.equip_search_entry = ctk.CTkEntry(
            bar,
            textvariable=self.equip_search_var,
            placeholder_text="Mã công đoạn / Chủng loại, Tên công đoạn, Mã thiết bị, Tên thiết bị, Ghi chú...",
            fg_color=PALETTE["card"],
            border_color=PALETTE["border"],
        )
        self.equip_search_entry.grid(row=0, column=1, padx=(0, 8), pady=8, sticky="ew")
        self.equip_search_entry.bind("<KeyRelease>", self._on_equip_key_release)
        self.equip_search_entry.bind("<Return>", lambda _e: self._run_equip_search_now())

        ctk.CTkButton(
            bar,
            text="Xóa lọc",
            width=76,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._clear_equip_filter,
        ).grid(row=0, column=2, padx=(0, 6), pady=8)

        ctk.CTkButton(
            bar,
            text="Tìm Bộ 2.3.4 theo Chủng loại",
            width=215,
            command=self._jump_from_equip_to_part1,
        ).grid(row=0, column=3, padx=(0, 8), pady=8)

        self.equip_count_label = ctk.CTkLabel(
            bar, text="Thiết bị: 0 dòng", text_color=PALETTE["text"], font=("Segoe UI", 12, "bold")
        )
        self.equip_count_label.grid(row=0, column=4, padx=(0, 10), pady=8)

        tree_frame = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        tree_frame.grid(row=1, column=0, sticky="nsew")
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)

        eq_cols = ("process_code", "process_name", "device_code", "device_name", "quantity", "note", "equip_id")
        self.equip_tree = ttk.Treeview(
            tree_frame,
            columns=eq_cols,
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("process_code", "Mã công đoạn / Chủng loại", 160),
            ("process_name", "Tên công đoạn", 180),
            ("device_code", "Mã thiết bị", 120),
            ("device_name", "Tên thiết bị", 220),
            ("quantity", "SL", 65),
            ("note", "Ghi chú", 220),
            ("equip_id", "ID", 75),
        ):
            self.equip_tree.heading(col, text=text)
            anchor = "center" if col in ("quantity", "equip_id") else "w"
            self.equip_tree.column(col, width=w, minwidth=50, anchor=anchor, stretch=(col in ("device_name", "note")))

        self.equip_tree.tag_configure("even", background=PALETTE["row_even"])
        self.equip_tree.tag_configure("odd", background=PALETTE["row_odd"])

        eq_vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.equip_tree.yview)
        eq_hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.equip_tree.xview)
        self.equip_tree.configure(yscrollcommand=eq_vsb.set, xscrollcommand=eq_hsb.set)
        self.equip_tree.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=(8, 0))
        eq_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=(8, 0))
        eq_hsb.grid(row=1, column=0, sticky="ew", padx=(8, 0), pady=(0, 8))
        self.equip_tree.bind("<Double-1>", lambda _e: self._jump_from_equip_to_part1())

    # ------------------------------------------------------------------
    # View B: Parts 2..10 & Tất cả (01–10)
    # ------------------------------------------------------------------

    def _build_other_parts_view(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)

        fbar = ctk.CTkFrame(parent, fg_color=PALETTE["sidebar"], corner_radius=8)
        fbar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        for col_i in (1, 3, 5, 7):
            fbar.grid_columnconfigure(col_i, weight=1)

        self.other_header_label = ctk.CTkLabel(
            fbar, text="Phân hệ", text_color=PALETTE["text"], font=("Segoe UI", 13, "bold"), anchor="w"
        )
        self.other_header_label.grid(row=0, column=0, columnspan=4, padx=10, pady=(8, 4), sticky="w")

        self.all_export_btn = ctk.CTkButton(
            fbar,
            text="Xuất danh sách đang lọc",
            width=165,
            fg_color=PALETTE["success"],
            hover_color="#178250",
            command=self._export_all_filtered_clicked,
        )
        self.all_export_btn.grid(row=0, column=6, columnspan=2, padx=10, pady=(8, 4), sticky="e")

        self.all_search_var = tk.StringVar()
        self.other_filter_vars: Dict[str, tk.StringVar] = {
            "doc_no": tk.StringVar(),
            "title": tk.StringVar(),
            "product_type": tk.StringVar(),
            "department": tk.StringVar(),
            "customer": tk.StringVar(),
            "related_code": tk.StringVar(),
        }

        def _add_field(row_i: int, col_i: int, label_txt: str, var: tk.StringVar) -> ctk.CTkEntry:
            ctk.CTkLabel(
                fbar, text=label_txt, text_color=PALETTE["muted"], font=("Segoe UI", 11)
            ).grid(row=row_i, column=col_i, padx=(10 if col_i == 0 else 6, 4), pady=3, sticky="w")
            ent = ctk.CTkEntry(
                fbar, textvariable=var, height=26, fg_color=PALETTE["card"], border_color=PALETTE["border"]
            )
            ent.grid(row=row_i, column=col_i + 1, padx=(0, 6), pady=3, sticky="ew")
            ent.bind("<Return>", lambda _e: self._run_all_search_now())
            return ent

        self.all_search_entry = _add_field(1, 0, "Từ khóa chung:", self.all_search_var)
        self.all_search_entry.bind("<KeyRelease>", self._on_all_search_key_release)
        _add_field(1, 2, "Mã TL/BV/CT:", self.other_filter_vars["doc_no"])
        _add_field(1, 4, "Tên/Nội dung:", self.other_filter_vars["title"])
        _add_field(1, 6, "Chủng loại/ĐT:", self.other_filter_vars["product_type"])

        _add_field(2, 0, "Phòng ban/Line:", self.other_filter_vars["department"])
        _add_field(2, 2, "Khách hàng:", self.other_filter_vars["customer"])
        _add_field(2, 4, "Mã liên lạc:", self.other_filter_vars["related_code"])

        ctrl_row = ctk.CTkFrame(fbar, fg_color="transparent")
        ctrl_row.grid(row=2, column=6, columnspan=2, padx=(0, 10), pady=3, sticky="ew")

        self.all_status_var = tk.StringVar(value="Tất cả trạng thái")
        self.all_status_menu = ctk.CTkOptionMenu(
            ctrl_row,
            variable=self.all_status_var,
            values=["Tất cả trạng thái"],
            width=145,
            command=lambda _v: self._run_all_search_now(),
        )
        self.all_status_menu.pack(side="left", padx=(0, 6))

        self.all_file_ext_var = tk.StringVar(value="Loại file: Tất cả")
        self.all_file_ext_menu = ctk.CTkOptionMenu(
            ctrl_row,
            variable=self.all_file_ext_var,
            values=["Loại file: Tất cả"],
            width=120,
            command=lambda _v: self._run_all_search_now(),
        )
        self.all_file_ext_menu.pack(side="left", padx=(0, 6))

        self.all_usage_status_var = tk.StringVar(value="Tình trạng: Tất cả")
        self.all_usage_status_menu = ctk.CTkOptionMenu(
            ctrl_row,
            variable=self.all_usage_status_var,
            values=["Tình trạng: Tất cả", "Đang sử dụng", "Đã hủy", "Không còn sử dụng"],
            width=155,
            command=lambda _v: self._run_all_search_now(),
        )
        self.all_usage_status_menu.pack(side="left", padx=(0, 6))

        ctk.CTkButton(ctrl_row, text="Tìm kiếm", width=80, command=self._run_all_search_now).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(
            ctrl_row,
            text="Xóa lọc",
            width=72,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._clear_all_filters,
        ).pack(side="left")

        split = ctk.CTkFrame(parent, fg_color="transparent")
        split.grid(row=1, column=0, sticky="nsew")
        split.grid_columnconfigure(0, weight=5)
        split.grid_columnconfigure(1, weight=5)
        split.grid_rowconfigure(0, weight=1)

        left_panel = ctk.CTkFrame(split, fg_color=PALETTE["sidebar"], corner_radius=8)
        left_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        left_panel.grid_rowconfigure(1, weight=1)
        left_panel.grid_columnconfigure(0, weight=1)

        lhdr = ctk.CTkFrame(left_panel, fg_color="transparent")
        lhdr.grid(row=0, column=0, columnspan=2, sticky="ew", padx=10, pady=(6, 4))
        self.all_result_count_label = ctk.CTkLabel(
            lhdr, text="Kết quả: 0 bản ghi", text_color=PALETTE["text"], font=("Segoe UI", 12, "bold")
        )
        self.all_result_count_label.pack(side="left")

        self.all_next_page_btn = ctk.CTkButton(
            lhdr,
            text="Trang sau ▶",
            width=92,
            height=22,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            font=("Segoe UI", 10, "bold"),
            state="disabled",
            command=self._next_all_page,
        )
        self.all_next_page_btn.pack(side="right", padx=(4, 0))

        self.all_prev_page_btn = ctk.CTkButton(
            lhdr,
            text="◀ Trang trước",
            width=96,
            height=22,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            font=("Segoe UI", 10, "bold"),
            state="disabled",
            command=self._prev_all_page,
        )
        self.all_prev_page_btn.pack(side="right")

        all_cols = ("subsystem", "item_code", "manage_no", "doc_no", "title", "department", "status", "doc_status", "att_count")
        self.all_records_tree = ttk.Treeview(
            left_panel,
            columns=all_cols,
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, width in (
            ("subsystem", "Phân hệ", 130),
            ("item_code", "Mã LK", 95),
            ("manage_no", "Mã QL", 90),
            ("doc_no", "Mã tài liệu", 105),
            ("title", "Tên / Nội dung", 190),
            ("department", "Phòng ban", 90),
            ("status", "Trạng thái", 80),
            ("doc_status", "Tình trạng", 110),
            ("att_count", "Tệp", 55),
        ):
            self.all_records_tree.heading(col, text=text)
            anchor = "center" if col == "att_count" else "w"
            self.all_records_tree.column(col, width=width, minwidth=40, anchor=anchor, stretch=(col == "title"))
        self.all_records_tree.tag_configure("even", background=PALETTE["row_even"])
        self.all_records_tree.tag_configure("odd", background=PALETTE["row_odd"])

        all_vsb = ttk.Scrollbar(left_panel, orient="vertical", command=self.all_records_tree.yview)
        all_hsb = ttk.Scrollbar(left_panel, orient="horizontal", command=self.all_records_tree.xview)
        self.all_records_tree.configure(yscrollcommand=all_vsb.set, xscrollcommand=all_hsb.set)
        self.all_records_tree.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(0, 0))
        all_vsb.grid(row=1, column=1, sticky="ns", padx=(0, 6), pady=(0, 0))
        all_hsb.grid(row=2, column=0, sticky="ew", padx=(8, 0), pady=(0, 8))
        self.all_records_tree.bind("<<TreeviewSelect>>", self._on_all_record_selected)

        right_panel = ctk.CTkFrame(split, fg_color=PALETTE["sidebar"], corner_radius=8)
        right_panel.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        right_panel.grid_rowconfigure(0, weight=1)
        right_panel.grid_columnconfigure(0, weight=1)

        self.all_detail_tabview = ctk.CTkTabview(
            right_panel,
            fg_color=PALETTE["sidebar"],
            segmented_button_fg_color=PALETTE["card"],
            segmented_button_selected_color=PALETTE["accent"],
        )
        self.all_detail_tabview.grid(row=0, column=0, sticky="nsew", padx=8, pady=6)

        tab_det = self.all_detail_tabview.add("Chi tiết & Tệp đính kèm")
        tab_link = self.all_detail_tabview.add("Liên kết chéo (Parts 1..10)")

        tab_det.grid_columnconfigure(0, weight=1)
        tab_det.grid_rowconfigure(0, weight=3)
        tab_det.grid_rowconfigure(2, weight=2)

        det_box_frame = ctk.CTkFrame(tab_det, fg_color="transparent")
        det_box_frame.grid(row=0, column=0, sticky="nsew", padx=4, pady=(4, 6))
        det_box_frame.grid_columnconfigure(0, weight=1)
        det_box_frame.grid_rowconfigure(0, weight=1)

        self.all_detail_text = ctk.CTkTextbox(
            det_box_frame,
            fg_color=PALETTE["card"],
            text_color=PALETTE["text"],
            font=("Consolas", 12),
            wrap="word",
            corner_radius=8,
        )
        self.all_detail_text.grid(row=0, column=0, sticky="nsew")
        self._set_all_detail_text("Chọn một bản ghi ở danh sách bên trái để xem chi tiết.")

        raw_bar = ctk.CTkFrame(tab_det, fg_color="transparent")
        raw_bar.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 6))
        ctk.CTkButton(
            raw_bar,
            text="Mở trang gốc",
            width=125,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._open_all_raw_page,
        ).pack(side="left")
        self.all_raw_page_info_label = ctk.CTkLabel(
            raw_bar, text="", text_color=PALETTE["muted"], font=("Segoe UI", 11)
        )
        self.all_raw_page_info_label.pack(side="left", padx=10)

        att_frame = ctk.CTkFrame(tab_det, fg_color=PALETTE["card"], corner_radius=8)
        att_frame.grid(row=2, column=0, sticky="nsew", padx=4, pady=(0, 6))
        att_frame.grid_rowconfigure(0, weight=1)
        att_frame.grid_columnconfigure(0, weight=1)

        self.all_attachments_tree = ttk.Treeview(
            att_frame,
            columns=("filename", "ext", "size", "dl_status", "exists"),
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, w, anchor in (
            ("filename", "Tên tệp đính kèm", 250, "w"),
            ("ext", "Đuôi", 60, "center"),
            ("size", "Dung lượng", 85, "e"),
            ("dl_status", "Trạng thái tải", 90, "center"),
            ("exists", "Trên đĩa", 75, "center"),
        ):
            self.all_attachments_tree.heading(col, text=text)
            self.all_attachments_tree.column(col, width=w, minwidth=45, anchor=anchor, stretch=(col == "filename"))

        all_att_vsb = ttk.Scrollbar(att_frame, orient="vertical", command=self.all_attachments_tree.yview)
        self.all_attachments_tree.configure(yscrollcommand=all_att_vsb.set)
        self.all_attachments_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        all_att_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)
        self.all_attachments_tree.bind("<Double-1>", lambda _e: self._open_selected_all_attachment())

        act_bar = ctk.CTkFrame(tab_det, fg_color="transparent")
        act_bar.grid(row=3, column=0, sticky="ew", padx=4, pady=(0, 4))
        ctk.CTkButton(act_bar, text="Mở tệp", width=110, command=self._open_selected_all_attachment).pack(
            side="left", padx=(0, 8)
        )
        ctk.CTkButton(
            act_bar,
            text="Mở thư mục",
            width=120,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._open_selected_all_attachment_folder,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            act_bar,
            text="Sao chép đường dẫn",
            width=155,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=self._copy_selected_all_attachment_path,
        ).pack(side="left", padx=(0, 8))
        self.all_att_shared_btn = ctk.CTkButton(
            act_bar,
            text="🔗 Xem các mã dùng chung",
            width=175,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._show_shared_records_for_all_attachment,
        )
        self.all_att_shared_btn.pack(side="left")

        tab_link.grid_columnconfigure(0, weight=1)
        tab_link.grid_rowconfigure(1, weight=1)
        link_hdr = ctk.CTkFrame(tab_link, fg_color="transparent")
        link_hdr.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 4))
        ctk.CTkLabel(
            link_hdr,
            text="Liên kết chéo thông minh (01, BOM, Thiết bị, 02..10):",
            text_color=PALETTE["text"],
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left")
        ctk.CTkButton(
            link_hdr,
            text="↪ Nhảy tới bản ghi gốc",
            width=150,
            height=24,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._jump_from_all_cross_link,
        ).pack(side="right", padx=(4, 0))
        ctk.CTkButton(
            link_hdr,
            text="📄 Mở tệp ngay",
            width=115,
            height=24,
            command=self._open_file_from_all_cross_link,
        ).pack(side="right")

        all_rel_frame = ctk.CTkFrame(tab_link, fg_color=PALETTE["card"], corner_radius=8)
        all_rel_frame.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
        all_rel_frame.grid_rowconfigure(0, weight=1)
        all_rel_frame.grid_columnconfigure(0, weight=1)

        self.all_cross_links_tree = ttk.Treeview(
            all_rel_frame,
            columns=("subsystem", "match_reason", "doc_no", "title", "file_ready"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("subsystem", "Phân hệ", 150),
            ("match_reason", "Lý do khớp", 180),
            ("doc_no", "Mã tài liệu", 110),
            ("title", "Tiêu đề", 210),
            ("file_ready", "Tệp", 60),
        ):
            self.all_cross_links_tree.heading(col, text=text)
            self.all_cross_links_tree.column(col, width=w, minwidth=50, anchor="w", stretch=(col == "title"))

        all_rel_vsb = ttk.Scrollbar(all_rel_frame, orient="vertical", command=self.all_cross_links_tree.yview)
        self.all_cross_links_tree.configure(yscrollcommand=all_rel_vsb.set)
        self.all_cross_links_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        all_rel_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)
        self.all_cross_links_tree.bind("<Double-1>", lambda _e: self._jump_from_all_cross_link())

    # ------------------------------------------------------------------
    # View C: Đối chiếu toàn bộ
    # ------------------------------------------------------------------

    def _build_reconciliation_view(self, parent: ctk.CTkFrame) -> None:
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=2)
        parent.grid_rowconfigure(3, weight=1)

        recon_hdr = ctk.CTkFrame(parent, fg_color="transparent")
        recon_hdr.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        recon_hdr.grid_columnconfigure(0, weight=1)

        self.recon_summary_label = ctk.CTkLabel(
            recon_hdr,
            text="Chưa có dữ liệu đối chiếu.",
            text_color=PALETTE["text"],
            font=("Segoe UI", 13, "bold"),
            justify="left",
            anchor="w",
        )
        self.recon_summary_label.grid(row=0, column=0, sticky="ew", padx=(0, 10))

        self.recon_repair_btn = ctk.CTkButton(
            recon_hdr,
            text="🛠 Chuẩn hóa & Sửa lỗi DB (Offline)",
            width=225,
            fg_color="#b45309",
            hover_color="#92400e",
            command=self._open_vault_repair_dialog,
        )
        self.recon_repair_btn.grid(row=0, column=1, padx=(0, 8), sticky="e")

        self.recon_ledger_btn = ctk.CTkButton(
            recon_hdr,
            text="📋 Danh sách tệp đã tải",
            width=175,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=self._open_downloaded_files_ledger_dialog,
        )
        self.recon_ledger_btn.grid(row=0, column=2, sticky="e")

        sub_frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        sub_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        sub_frame.grid_rowconfigure(0, weight=1)
        sub_frame.grid_columnconfigure(0, weight=1)

        self.recon_sub_tree = ttk.Treeview(
            sub_frame,
            columns=("id", "name", "enabled", "records", "att_ok", "att_fail", "missing", "links"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("id", "STT", 45),
            ("name", "Phân hệ", 250),
            ("enabled", "Kích hoạt", 85),
            ("records", "Bản ghi", 80),
            ("att_ok", "Tệp OK", 80),
            ("att_fail", "Tệp lỗi", 80),
            ("missing", "Thiếu đĩa", 85),
            ("links", "Liên kết", 80),
        ):
            self.recon_sub_tree.heading(col, text=text)
            anchor = "w" if col == "name" else "center"
            self.recon_sub_tree.column(col, width=w, minwidth=40, anchor=anchor, stretch=(col == "name"))

        sub_vsb = ttk.Scrollbar(sub_frame, orient="vertical", command=self.recon_sub_tree.yview)
        self.recon_sub_tree.configure(yscrollcommand=sub_vsb.set)
        self.recon_sub_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        sub_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)

        ctk.CTkLabel(
            parent, text="Lịch sử các lần tải (crawl_runs):", text_color=PALETTE["text"], font=("Segoe UI", 12, "bold")
        ).grid(row=2, column=0, sticky="w", padx=12, pady=(0, 4))

        runs_frame = ctk.CTkFrame(parent, fg_color=PALETTE["card"], corner_radius=8)
        runs_frame.grid(row=3, column=0, sticky="nsew", padx=10, pady=(0, 10))
        runs_frame.grid_rowconfigure(0, weight=1)
        runs_frame.grid_columnconfigure(0, weight=1)

        self.recon_runs_tree = ttk.Treeview(
            runs_frame,
            columns=("run_id", "subsystem", "status", "expected", "fetched", "dl_ok", "dl_fail", "started_at"),
            show="headings",
            style="Offline.Treeview",
        )
        for col, text, w in (
            ("run_id", "Run ID", 145),
            ("subsystem", "Phân hệ", 125),
            ("status", "Trạng thái", 120),
            ("expected", "Dự kiến", 75),
            ("fetched", "Đã lấy", 75),
            ("dl_ok", "Tải OK", 75),
            ("dl_fail", "Tải lỗi", 75),
            ("started_at", "Bắt đầu", 150),
        ):
            self.recon_runs_tree.heading(col, text=text)
            anchor = "w" if col in ("run_id", "subsystem", "status", "started_at") else "center"
            self.recon_runs_tree.column(col, width=w, minwidth=50, anchor=anchor)

        runs_vsb = ttk.Scrollbar(runs_frame, orient="vertical", command=self.recon_runs_tree.yview)
        self.recon_runs_tree.configure(yscrollcommand=runs_vsb.set)
        self.recon_runs_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        runs_vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)

    # ------------------------------------------------------------------
    # Navigation & Config Helpers
    # ------------------------------------------------------------------

    def _select_nav(
        self,
        nav_key: str,
        target_record_uid: Optional[str] = None,
        record_history: bool = True,
    ) -> None:
        self._active_nav_key = nav_key
        for k, btn in self._nav_buttons.items():
            btn.configure(
                fg_color=PALETTE["accent"] if k == nav_key else "transparent",
                font=("Segoe UI", 11, "bold" if k == nav_key else "normal"),
            )
        for view in (self.part1_view, self.other_parts_view, self.recon_view):
            view.grid_remove()

        if nav_key == "part1_bo234":
            self.part1_view.grid(row=0, column=0, sticky="nsew")
            if target_record_uid and target_record_uid in self._records_by_uid:
                self.records_tree.selection_set(target_record_uid)
                self.records_tree.see(target_record_uid)
                self._load_record_context(target_record_uid)
            if record_history:
                self._push_nav_history(nav_key="part1_bo234", record_uid=target_record_uid or "")
            else:
                self._update_breadcrumb_and_history_buttons()
        elif nav_key == "RECON":
            self.recon_view.grid(row=0, column=0, sticky="nsew")
            if record_history:
                self._push_nav_history(nav_key="RECON", record_uid="")
            else:
                self._update_breadcrumb_and_history_buttons()
        else:
            self._all_page_index = 0
            if nav_key == "part3_banve" and hasattr(self, "all_usage_status_var"):
                if target_record_uid:
                    self.all_usage_status_var.set("Tình trạng: Tất cả")
                elif self.all_usage_status_var.get() == "Tình trạng: Tất cả":
                    self.all_usage_status_var.set("Đang sử dụng")
            label_title = (
                "Tất cả Phân hệ (01–10)"
                if nav_key == "ALL"
                else f"{SUBSYSTEMS[nav_key].id:02d}. {SUBSYSTEMS[nav_key].name}"
            )
            self.other_header_label.configure(text=label_title)
            self.other_parts_view.grid(row=0, column=0, sticky="nsew")
            if record_history:
                self._push_nav_history(nav_key=nav_key, record_uid=target_record_uid or "")
            else:
                self._update_breadcrumb_and_history_buttons()
            self._refresh_other_parts_options_and_search(select_uid=target_record_uid)

    def _open_vault_repair_dialog(self) -> None:
        """Run 100% Offline SQLite + Raw-HTML Vault Repair in-process (zero PowerShell/CMD)."""
        if self._repair_running:
            messagebox.showinfo("Đang xử lý", "Tiến trình chuẩn hóa kho dữ liệu đang chạy.")
            return
        if self._crawler_running:
            messagebox.showwarning("Đang tải dữ liệu", "Vui lòng đợi tiến trình cập nhật dữ liệu hoàn tất trước.")
            return

        target_dir = Path(self.app_config.read_dir)
        db_file = get_catalog_db_path(target_dir)
        if not db_file.is_file():
            messagebox.showerror("Chưa có dữ liệu", f"Không tìm thấy catalog_index.sqlite tại:\n{target_dir}")
            return

        dlg = ctk.CTkToplevel(self)
        dlg.title("🛠 Chuẩn hóa & Kiểm toán Kho dữ liệu Offline (0 PowerShell)")
        dlg.geometry("760x560")
        dlg.configure(fg_color=PALETTE["bg"])
        dlg.transient(self)
        dlg.grab_set()
        dlg.grid_columnconfigure(0, weight=1)
        dlg.grid_rowconfigure(2, weight=1)

        title_lbl = ctk.CTkLabel(
            dlg,
            text="Đang chuẩn hóa cơ sở dữ liệu Offline (tự động sao lưu trước khi sửa, bảo toàn 100% file đã tải)...",
            text_color=PALETTE["text"],
            font=("Segoe UI", 12, "bold"),
            anchor="w",
            justify="left",
        )
        title_lbl.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))

        pbar = ctk.CTkProgressBar(dlg)
        pbar.set(0.02)
        pbar.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        log_box = ctk.CTkTextbox(
            dlg,
            fg_color=PALETTE["card"],
            text_color=PALETTE["text"],
            font=("Consolas", 11),
            wrap="word",
        )
        log_box.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 10))

        close_btn = ctk.CTkButton(
            dlg,
            text="Đóng & Tải lại giao diện",
            width=190,
            state="disabled",
            command=dlg.destroy,
        )
        close_btn.grid(row=3, column=0, pady=(0, 12))

        def _append_msg(msg: str, frac: float) -> None:
            if self._is_closing or not dlg.winfo_exists():
                return
            pbar.set(max(0.02, min(1.0, frac)))
            title_lbl.configure(text=msg)
            log_box.insert("end", f"[{int(frac * 100):3d}%] {msg}\n")
            log_box.see("end")

        def _progress_cb(msg: str, frac: float) -> None:
            if not self._is_closing:
                self.after(0, lambda m=msg, f=frac: _append_msg(m, f))

        self._repair_running = True

        def _worker() -> None:
            try:
                rep = repair_offline_vault(
                    storage_dir=target_dir,
                    progress_cb=_progress_cb,
                    export_reports=True,
                )
                md_text = format_repair_report_markdown(rep)
                err_msg = ""
            except Exception as exc:
                rep = {}
                md_text = ""
                err_msg = str(exc)

            def _finish() -> None:
                self._repair_running = False
                if not self._is_closing and dlg.winfo_exists():
                    close_btn.configure(state="normal")
                    if err_msg:
                        title_lbl.configure(text=f"❌ Có lỗi xảy ra: {err_msg}", text_color=PALETTE["error"])
                        log_box.insert("end", f"\nLỖI: {err_msg}\n")
                    else:
                        pbar.set(1.0)
                        title_lbl.configure(
                            text="✅ Đã chuẩn hóa & kiểm toán kho dữ liệu thành công!",
                            text_color=PALETTE["success"],
                        )
                        log_box.insert("end", "\n" + "=" * 72 + "\n" + md_text)
                    log_box.see("end")
                if not err_msg and not self._is_closing:
                    self.reload_catalog_async()

            if not self._is_closing:
                self.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    def _persist_config(self) -> None:
        self.app_config.updated_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        try:
            save_config(self.app_config, self.config_path)
        except OSError as exc:
            self.footer_var.set(f"Cảnh báo: Không thể lưu config_local.json ({exc})")

    def _browse_read_dir(self) -> None:
        chosen = filedialog.askdirectory(
            title="Chọn thư mục dữ liệu để đọc (read_dir)",
            initialdir=self.app_config.read_dir if Path(self.app_config.read_dir).exists() else str(Path.home()),
        )
        if not chosen:
            return
        self.app_config.read_dir = str(Path(chosen))
        self.read_dir_var.set(self.app_config.read_dir)
        self.reader = OfflineCatalogReader(self.app_config.read_dir, alt_files_dir=self._alt_files_dir)
        self._persist_config()
        self.reload_catalog_async()

    def _set_alt_files_dir(self, path: Union[Path, str, None]) -> Optional[Path]:
        cleaned = str(path or "").strip()
        self._alt_files_dir = Path(cleaned) if cleaned else None
        self.reader.set_alt_files_dir(self._alt_files_dir)
        if hasattr(self, "alt_dir_btn"):
            if self._alt_files_dir is not None:
                self.alt_dir_btn.configure(text=f"📂 Dự phòng: {self._alt_files_dir.name[:14]}")
            else:
                self.alt_dir_btn.configure(text="📂 PDF dự phòng...")
        return self._alt_files_dir

    def _browse_alt_files_dir(self) -> Optional[Path]:
        init_dir = (
            str(self._alt_files_dir)
            if self._alt_files_dir and self._alt_files_dir.exists()
            else (self.app_config.read_dir if Path(self.app_config.read_dir).exists() else str(Path.home()))
        )
        chosen = filedialog.askdirectory(
            title="Chọn thư mục chứa PDF dự phòng (khi đã di chuyển tệp khỏi shared_files)",
            initialdir=init_dir,
        )
        if not chosen:
            return None
        res = self._set_alt_files_dir(chosen)
        self.footer_var.set(f"Đã đặt thư mục PDF dự phòng: {chosen}")
        self.reload_catalog_async()
        return res

    def _selected_update_file_mode(self) -> str:
        return self._update_file_label_to_code.get(
            self.update_file_mode_var.get(),
            "new_only" if self.incremental_var.get() else "force_all",
        )

    def _set_update_file_mode(self, mode_code: str) -> None:
        code = (mode_code or "new_only").strip().lower()
        if code not in self._update_file_code_to_label:
            code = "new_only"
        self.update_file_mode_var.set(self._update_file_code_to_label[code])
        self.incremental_var.set(code != "force_all")

    def _browse_storage_dir(self) -> None:
        chosen = filedialog.askdirectory(
            title="Chọn thư mục lưu dữ liệu crawler (storage_dir)",
            initialdir=self.app_config.storage_dir if Path(self.app_config.storage_dir).exists() else str(Path.home()),
        )
        if not chosen:
            return
        self.app_config.storage_dir = str(Path(chosen))
        self.storage_dir_var.set(self.app_config.storage_dir)
        self._persist_config()
        self.footer_var.set(f"Đã cập nhật thư mục lưu: {self.app_config.storage_dir}")

    # ------------------------------------------------------------------
    # Background Reload & Part 1 Search + Active Filter Chips
    # ------------------------------------------------------------------

    def _toggle_p1_advanced_filters(self) -> None:
        self._p1_adv_visible = not self._p1_adv_visible
        if self._p1_adv_visible:
            self.p1_adv_frame.grid()
            self.p1_adv_toggle_btn.configure(
                text=f"▲ Ẩn Tra cứu chi tiết ({len(_PART1_ADV_FIELD_DEFS)} tiêu chí)"
            )
        else:
            self.p1_adv_frame.grid_remove()
            self.p1_adv_toggle_btn.configure(
                text=f"▼ Mở Tra cứu chi tiết ({len(_PART1_ADV_FIELD_DEFS)} tiêu chí)"
            )

    def _collect_p1_filters(self) -> Dict[str, str]:
        return {k: v.get().strip() for k, v in self.p1_adv_vars.items() if v.get().strip()}

    def _selected_p1_file_ext(self) -> str:
        val = self.p1_file_ext_var.get()
        return "" if val.startswith("Loại file:") else val

    def _selected_p1_file_status(self) -> str:
        val = self.p1_file_status_var.get()
        return "" if val.startswith("Trạng thái tệp:") else val

    def _selected_p1_usage_status(self) -> str:
        val = self.p1_usage_status_var.get() if hasattr(self, "p1_usage_status_var") else ""
        return "" if (not val or val.startswith("Tình trạng:")) else val

    def _selected_p1_khsx_status(self) -> str:
        val = self.p1_khsx_var.get() if hasattr(self, "p1_khsx_var") else ""
        return "" if (not val or val.startswith("KHSX:")) else val

    def _refresh_p1_filter_chips(self) -> None:
        for child in self.p1_chips_frame.winfo_children():
            child.destroy()

        chips: List[Tuple[str, str, Any]] = []
        ext_val = self._selected_p1_file_ext()
        if ext_val:
            chips.append(("Loại file", ext_val, lambda: self._clear_single_p1_chip("file_ext")))
        fstat_val = self._selected_p1_file_status()
        if fstat_val:
            chips.append(("Trạng thái tệp", fstat_val, lambda: self._clear_single_p1_chip("file_status")))
        usage_val = self._selected_p1_usage_status()
        if usage_val:
            chips.append(("Tình trạng", usage_val, lambda: self._clear_single_p1_chip("usage_status")))
        khsx_val = self._selected_p1_khsx_status()
        if khsx_val:
            chips.append(("KHSX", khsx_val, lambda: self._clear_single_p1_chip("khsx_filter")))
        for fkey, fval in self._collect_p1_filters().items():
            lbl = _PART1_ADV_LABELS.get(fkey, fkey)
            chips.append((lbl, fval, lambda k=fkey: self._clear_single_p1_chip(k)))

        if not chips:
            self.p1_chips_frame.grid_remove()
            return

        ctk.CTkLabel(
            self.p1_chips_frame,
            text="Đang lọc:",
            text_color=PALETTE["muted"],
            font=("Segoe UI", 11, "bold"),
        ).pack(side="left", padx=(8, 6), pady=3)
        for lbl, val, cb in chips[:8]:
            ctk.CTkButton(
                self.p1_chips_frame,
                text=f"{lbl}: {val} ✕",
                height=22,
                corner_radius=10,
                fg_color=PALETTE["card_alt"],
                hover_color=PALETTE["error"],
                font=("Segoe UI", 10),
                command=cb,
            ).pack(side="left", padx=(0, 5), pady=3)
        if len(chips) > 8:
            ctk.CTkLabel(
                self.p1_chips_frame,
                text=f"+{len(chips) - 8} tiêu chí khác",
                text_color=PALETTE["muted"],
                font=("Segoe UI", 10),
            ).pack(side="left", padx=4)
        self.p1_chips_frame.grid()

    def _clear_single_p1_chip(self, chip_key: str) -> None:
        if chip_key == "file_ext":
            self.p1_file_ext_var.set("Loại file: Tất cả")
        elif chip_key == "file_status":
            self.p1_file_status_var.set("Trạng thái tệp: Tất cả")
        elif chip_key == "usage_status" and hasattr(self, "p1_usage_status_var"):
            self.p1_usage_status_var.set("Tình trạng: Tất cả")
        elif chip_key == "khsx_filter" and hasattr(self, "p1_khsx_var"):
            self.p1_khsx_var.set("KHSX: Tất cả")
        elif chip_key in self.p1_adv_vars:
            self.p1_adv_vars[chip_key].set("")
        self._run_search_now()

    def _selected_other_subsystem_code(self) -> str:
        if self._active_nav_key in ("part1_bo234", "RECON"):
            return "ALL"
        return self._active_nav_key

    def reload_catalog_async(self) -> None:
        if self._is_closing:
            return
        self._reload_seq += 1
        seq = self._reload_seq
        reader = OfflineCatalogReader(self.app_config.read_dir, alt_files_dir=self._alt_files_dir)
        self.reader = reader

        p1_query = self.search_var.get()
        p1_filters = self._collect_p1_filters()
        p1_ext = self._selected_p1_file_ext()
        p1_fstat = self._selected_p1_file_status()
        p1_usage = self._selected_p1_usage_status()
        p1_khsx = self._selected_p1_khsx_status()
        self._refresh_p1_filter_chips()

        other_sub = self._selected_other_subsystem_code()
        other_query = self.all_search_var.get()
        other_filters = {k: v.get().strip() for k, v in self.other_filter_vars.items() if v.get().strip()}
        other_status = "" if self.all_status_var.get() == "Tất cả trạng thái" else self.all_status_var.get()
        other_ext = "" if self.all_file_ext_var.get().startswith("Loại file:") else self.all_file_ext_var.get()
        other_usage = (
            ""
            if (not hasattr(self, "all_usage_status_var") or self.all_usage_status_var.get().startswith("Tình trạng:"))
            else self.all_usage_status_var.get()
        )

        bom_query = self.bom_search_var.get()
        equip_query = self.equip_search_var.get()

        self.status_badge.configure(text="Đang tải...", fg_color=PALETTE["card_alt"])
        self.reload_btn.configure(state="disabled")

        def _worker() -> None:
            st = reader.status()
            p1_exts = reader.get_file_extensions("part1_bo234") if st["ready"] else []
            other_opts = reader.get_filter_options(subsystem_code=other_sub) if st["ready"] else {"departments": [], "statuses": []}
            other_exts = reader.get_file_extensions(other_sub) if st["ready"] else []
            recon = reader.get_reconciliation_summary()
            records = (
                reader.search_records(
                    query=p1_query,
                    subsystem_code="part1_bo234",
                    limit=5000,
                    filters=p1_filters,
                    file_ext=p1_ext,
                    file_status=p1_fstat,
                    usage_status=p1_usage,
                    khsx_status=p1_khsx,
                )
                if st["ready"]
                else []
            )
            all_records = (
                reader.search_records(
                    query=other_query,
                    status=other_status,
                    subsystem_code=other_sub,
                    limit=self._all_page_size,
                    filters=other_filters,
                    file_ext=other_ext,
                    usage_status=other_usage,
                    offset=self._all_page_index * self._all_page_size,
                )
                if st["ready"]
                else []
            )
            all_has_more = bool(reader.last_search_has_more) if st["ready"] else False
            repair_diag = needs_offline_vault_repair(reader.read_dir) if st["ready"] else {"needs_repair": False}
            bom_rows = reader.search_bom(query=bom_query, subsystem_code="part1_bo234", limit=2000) if st["ready"] else []
            equip_rows = reader.search_equipment(query=equip_query, subsystem_code="part1_bo234", limit=2000) if st["ready"] else []
            if not self._is_closing:
                self.after(
                    0,
                    lambda: self._apply_reload_result(
                        seq,
                        st,
                        p1_exts,
                        other_opts,
                        other_exts,
                        recon,
                        records,
                        all_records,
                        bom_rows,
                        equip_rows,
                        all_has_more=all_has_more,
                        repair_diag=repair_diag,
                    ),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_reload_result(
        self,
        seq: int,
        st: Dict[str, Any],
        p1_exts: List[str],
        other_opts: Dict[str, List[str]],
        other_exts: List[str],
        recon: Dict[str, Any],
        records: List[Dict[str, Any]],
        all_records: List[Dict[str, Any]],
        bom_rows: List[Dict[str, Any]],
        equip_rows: List[Dict[str, Any]],
        all_has_more: bool = False,
        repair_diag: Optional[Dict[str, Any]] = None,
    ) -> None:
        if self._is_closing or seq != self._reload_seq:
            return

        self._all_has_more = bool(all_has_more)
        self.reload_btn.configure(state="normal")
        if st["ready"]:
            self.status_badge.configure(
                text=f"Sẵn sàng ({st['record_count']} bản ghi)",
                fg_color=PALETTE["success"],
            )
            if repair_diag and repair_diag.get("needs_repair"):
                reasons_txt = "; ".join(repair_diag.get("reasons") or [])
                self.banner_label.configure(
                    text=f"⚠ Phát hiện dữ liệu cần chuẩn hóa Offline ({reasons_txt}). Bấm '🛠 Sửa ngay' để tự động làm sạch trong vài giây (bảo toàn 100% file đã tải)."
                )
                self.banner_repair_btn.pack(side="right", padx=(6, 12), pady=6)
                self.banner_frame.grid()
            else:
                self.banner_repair_btn.pack_forget()
                self.banner_frame.grid_remove()
        else:
            self.banner_repair_btn.pack_forget()
            self.status_badge.configure(text="Chưa có dữ liệu", fg_color=PALETTE["warning"])
            self.banner_label.configure(
                text=f"Chưa tìm thấy dữ liệu tại {st['read_dir']}. Vui lòng chọn đúng thư mục dữ liệu hoặc chạy crawler tải dữ liệu.\nChi tiết: {st['message']}"
            )
            self.banner_frame.grid()

        ext_vals = ["Loại file: Tất cả"] + p1_exts
        self.p1_file_ext_menu.configure(values=ext_vals)
        if self.p1_file_ext_var.get() not in ext_vals:
            self.p1_file_ext_var.set("Loại file: Tất cả")

        other_statuses = ["Tất cả trạng thái"] + other_opts.get("statuses", [])
        self.all_status_menu.configure(values=other_statuses)
        if self.all_status_var.get() not in other_statuses:
            self.all_status_var.set("Tất cả trạng thái")

        other_ext_vals = ["Loại file: Tất cả"] + other_exts
        self.all_file_ext_menu.configure(values=other_ext_vals)
        if self.all_file_ext_var.get() not in other_ext_vals:
            self.all_file_ext_var.set("Loại file: Tất cả")

        self._populate_reconciliation(recon)
        self._populate_records_tree(records)
        self._populate_all_records_tree(all_records)
        self._populate_bom_tree(bom_rows)
        self._populate_equip_tree(equip_rows)
        self.footer_var.set(st["message"])

    def _on_search_key_release(self, _event: tk.Event) -> None:
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
        self._search_after_id = self.after(120, self._run_search_now)

    def _run_search_now(
        self,
        persist_query: bool = False,
        select_uid: Optional[str] = None,
    ) -> None:
        if self._is_closing:
            return
        self._search_after_id = None
        query = self.search_var.get()
        if persist_query and query != self.app_config.last_search_query:
            self.app_config.last_search_query = query
            self._persist_config()

        self._search_seq += 1
        seq = self._search_seq
        reader = self.reader
        filters = self._collect_p1_filters()
        file_ext = self._selected_p1_file_ext()
        file_status = self._selected_p1_file_status()
        usage_status = self._selected_p1_usage_status()
        khsx_status = self._selected_p1_khsx_status()
        self._refresh_p1_filter_chips()

        def _worker() -> None:
            records = reader.search_records(
                query=query,
                subsystem_code="part1_bo234",
                limit=5000,
                filters=filters,
                file_ext=file_ext,
                file_status=file_status,
                usage_status=usage_status,
                khsx_status=khsx_status,
            )
            if not self._is_closing:
                self.after(0, lambda: self._apply_search_result(seq, records, select_uid))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_search_result(
        self,
        seq: int,
        records: List[Dict[str, Any]],
        select_uid: Optional[str] = None,
    ) -> None:
        if self._is_closing or seq != self._search_seq:
            return
        self._populate_records_tree(records, select_uid=select_uid)

    def _clear_filters(self) -> None:
        self.search_var.set("")
        self.p1_file_ext_var.set("Loại file: Tất cả")
        self.p1_file_status_var.set("Trạng thái tệp: Tất cả")
        if hasattr(self, "p1_usage_status_var"):
            self.p1_usage_status_var.set("Tình trạng: Tất cả")
        if hasattr(self, "p1_khsx_var"):
            self.p1_khsx_var.set("KHSX: Tất cả")
        for var in self.p1_adv_vars.values():
            var.set("")
        self._run_search_now(persist_query=True)

    def _filter_by_selected_rotor(self) -> None:
        rotor_val = self.rotor_btn.cget("text").replace("🔗", "").strip()
        if not rotor_val or rotor_val == "-":
            return
        if not self._p1_adv_visible:
            self._toggle_p1_advanced_filters()
        self.p1_adv_vars["rotor"].set(rotor_val)
        self._run_search_now()

    def _jump_by_selected_product_type(self) -> None:
        if not self._current_detail:
            return
        ptype = str(self._current_detail.get("product_type") or "").strip()
        if not ptype:
            return
        self._push_nav_history(nav_key="part1_bo234", subview="equip")
        self.p1_subview_seg.set("Danh sách thiết bị khả sử dụng")
        self._on_p1_subview_switched("Danh sách thiết bị khả sử dụng")
        self.equip_search_var.set(ptype)
        self._run_equip_search_now()

    def _jump_by_selected_line(self) -> None:
        if not self._current_detail:
            return
        dept = str(self._current_detail.get("department") or "").strip()
        if not dept:
            return
        self._select_nav("ALL")
        self.other_filter_vars["department"].set(dept)
        self._run_all_search_now()

    # ------------------------------------------------------------------
    # Part 1 Treeview & 14-Category Scrollable Detail Grid Population
    # ------------------------------------------------------------------

    def _populate_records_tree(
        self,
        records: List[Dict[str, Any]],
        select_uid: Optional[str] = None,
    ) -> None:
        self._current_records = records
        self._records_by_uid = {str(r["record_uid"]): r for r in records}

        self.records_tree.delete(*self.records_tree.get_children())
        for idx, rec in enumerate(records, start=1):
            uid = str(rec["record_uid"])
            tag = "even" if idx % 2 == 0 else "odd"
            att_ok = int(rec.get("attachment_ok_count") or 0)
            att_tot = int(rec.get("attachment_count") or 0)
            att_display = f"{att_ok}/{att_tot}" if att_tot else "0"
            self.records_tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    idx,
                    rec.get("item_code") or "",
                    rec.get("product_type") or "",
                    rec.get("pkg_pallet") or "",
                    rec.get("pkg_carton") or "",
                    rec.get("set_type") or "",
                    rec.get("department") or "",
                    rec.get("khsx_status") or rec.get("status") or "",
                    rec.get("doc_status") or ("Đang sử dụng" if rec.get("is_active", 1) else "Không còn sử dụng"),
                    rec.get("customer") or "",
                    att_display,
                ),
                tags=(tag,),
            )

        self.result_count_label.configure(text=f"Kết quả: {len(records)} bản ghi")
        if records:
            target_uid = select_uid if (select_uid and select_uid in self._records_by_uid) else str(records[0]["record_uid"])
            self.records_tree.selection_set(target_uid)
            self.records_tree.focus(target_uid)
            self.records_tree.see(target_uid)
            self._load_record_context(target_uid)
        else:
            self._clear_record_context()

    def _clear_record_context(self) -> None:
        self._current_detail = None
        self._current_p1_structured = None
        self._current_attachments = []
        self._attachments_by_uid = {}
        self._selected_grid_item = None
        self._current_related_records_p1 = {}
        self._p1_bom_rows_map = {}
        for lbl in self._spec_value_labels.values():
            lbl.configure(text="-")
        self.p1_ptype_btn.configure(text="🔗 -")
        self.p1_line_btn.configure(text="🔗 -")
        self.rotor_btn.configure(text="🔗 -")
        if hasattr(self, "p1_doc_status_badge"):
            self.p1_doc_status_badge.configure(text="-", fg_color=PALETTE["card_alt"])
        for idx, lb in enumerate(self._cat_listboxes):
            lb.delete(0, "end")
            self._cat_box_items[idx] = []
            self._cat_headers[idx].configure(text=f"{idx + 1}. {PART1_14_CATEGORIES[idx]} (0)")
        self._refresh_14_grid_layout()
        self.grid_selected_info_label.configure(text="Không có bản ghi phù hợp bộ lọc hiện tại.")
        self.attachments_tree.delete(*self.attachments_tree.get_children())
        self.p1_bom_tree.delete(*self.p1_bom_tree.get_children())
        self.p1_equip_tree.delete(*self.p1_equip_tree.get_children())
        self.own_links_tree.delete(*self.own_links_tree.get_children())
        self.related_links_tree.delete(*self.related_links_tree.get_children())
        self._update_breadcrumb_and_history_buttons()

    def _on_record_selected(self, _event: tk.Event) -> None:
        sel = self.records_tree.selection()
        if not sel:
            return
        self._load_record_context(sel[0])

    def _load_record_context(self, record_uid: str) -> None:
        structured = self.reader.get_part1_structured_detail(record_uid)
        if structured is None:
            self._clear_record_context()
            return

        self._current_p1_structured = structured
        detail = structured["record"]
        self._current_detail = detail
        attachments = structured["attachments"]
        cross = structured["cross_links"]
        smart_links = structured.get("smart_links") or {}
        specs = structured["specs"]

        for spec_name, lbl in self._spec_value_labels.items():
            lbl.configure(text=specs.get(spec_name) or "-")
        self.p1_ptype_btn.configure(text=f"🔗 {detail.get('product_type') or '-'}")
        self.p1_line_btn.configure(text=f"🔗 {detail.get('department') or '-'}")
        self.rotor_btn.configure(text=f"🔗 {specs.get('Mã số rotor') or '-'}")
        if hasattr(self, "p1_doc_status_badge"):
            doc_stat = str(detail.get("doc_status") or "Đang sử dụng")
            is_act = int(detail.get("is_active", 1))
            badge_bg = PALETTE["success"] if is_act == 1 else PALETTE["error"]
            self.p1_doc_status_badge.configure(text=doc_stat, fg_color=badge_bg)

        # Populate 14 C-engine Listbox boxes inside scrollable canvas
        self._selected_grid_item = None
        for cat in structured["categories_14"]:
            idx = int(cat["index"]) - 1
            lb = self._cat_listboxes[idx]
            lb.delete(0, "end")
            items = cat["items"]
            self._cat_box_items[idx] = items
            cat_note = str(cat.get("note") or "").strip()
            hdr_suffix = f"({len(items)} — {cat_note})" if cat_note else f"({len(items)})"
            self._cat_headers[idx].configure(text=f"{cat['index']}. {cat['name']} {hdr_suffix}")
            for item in items:
                if item.get("is_fallback_hint") and item.get("fallback_badge"):
                    badge = str(item["fallback_badge"])
                elif item.get("file_exists"):
                    badge = "[✔ Sẵn sàng mở]"
                elif item.get("ever_downloaded"):
                    badge = "[📦 Đã tải (đã di chuyển tệp)]"
                elif item.get("http_status") == 404 or str(item.get("download_status") or "").lower() in ("failed", "error"):
                    badge = "[404 / Lỗi]"
                elif item.get("source_url"):
                    badge = "[Chưa tải]"
                else:
                    badge = "[Tham chiếu]"
                lbl_txt = item.get("doc_label") or ""
                title_txt = item.get("title") or ""
                shared_cnt = int(item.get("shared_count") or 1)
                shared_tag = f" [Dùng chung: {shared_cnt} mã]" if shared_cnt > 1 else ""
                display = (
                    f"{badge}{shared_tag} {lbl_txt}: {title_txt}"
                    if (lbl_txt and lbl_txt != title_txt)
                    else f"{badge}{shared_tag} {title_txt}"
                )
                lb.insert("end", display)

        self._refresh_14_grid_layout()
        self.cat_canvas.yview_moveto(0.0)
        self.grid_selected_info_label.configure(
            text=f"{detail.get('item_code') or ''} — Nhấp đúp tài liệu trong lưới 14 nhóm để mở."
        )

        # Populate Attachments Treeview
        self._current_attachments = attachments
        self._attachments_by_uid = {str(a["att_uid"]): a for a in attachments}
        self.attachments_tree.delete(*self.attachments_tree.get_children())
        for att in attachments:
            uid = str(att["att_uid"])
            size_val = att.get("file_size")
            size_str = f"{int(size_val):,} B" if isinstance(size_val, int) else "-"
            if att.get("file_exists"):
                exists_str = "✔ Sẵn sàng"
            elif att.get("ever_downloaded"):
                exists_str = "📦 Đã di chuyển"
            else:
                exists_str = "Thiếu"
            base_fname = str(att.get("original_filename") or att.get("local_relpath") or uid)
            shared_cnt = int(att.get("shared_count") or 1)
            if not att.get("file_exists") and att.get("ever_downloaded"):
                base_fname = f"[📦 Đã tải (đã di chuyển tệp)] {base_fname}"
            fname_disp = f"{base_fname} [Dùng chung: {shared_cnt} mã]" if shared_cnt > 1 else base_fname
            self.attachments_tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    fname_disp,
                    att.get("file_ext") or "",
                    size_str,
                    att.get("download_status") or "",
                    exists_str,
                ),
            )
        if attachments:
            first_att = str(attachments[0]["att_uid"])
            self.attachments_tree.selection_set(first_att)

        # Populate BOM match (with Part 3 status) & Equipment match tabs
        self.p1_bom_tree.delete(*self.p1_bom_tree.get_children())
        self._p1_bom_rows_map = {}
        for idx, bm in enumerate(cross.get("bom_matches", [])):
            iid = f"p1b_{idx}"
            self._p1_bom_rows_map[iid] = bm
            p3_doc = bm.get("part3_doc_no") or ""
            p3_status = (
                f"OK ({p3_doc})"
                if bm.get("part3_file_exists")
                else (f"Có mã ({p3_doc})" if p3_doc else "Chưa có")
            )
            self.p1_bom_tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    bm.get("mtr_code") or "",
                    bm.get("comp_code") or "",
                    bm.get("comp_name") or bm.get("mtr_desc") or "",
                    bm.get("model") or "",
                    bm.get("customer_name") or "",
                    bm.get("pm_level") or "",
                    p3_status,
                ),
            )

        self.p1_equip_tree.delete(*self.p1_equip_tree.get_children())
        for idx, eq in enumerate(cross.get("equipment_matches", [])):
            self.p1_equip_tree.insert(
                "",
                "end",
                iid=f"p1e_{idx}",
                values=(
                    eq.get("process_code") or "",
                    eq.get("process_name") or "",
                    eq.get("device_code") or "",
                    eq.get("device_name") or "",
                    eq.get("quantity") or "",
                    eq.get("note") or "",
                ),
            )

        # Populate Cross-links (smart_links across 01, BOM, Thiết bị, 02..10)
        self.own_links_tree.delete(*self.own_links_tree.get_children())
        for idx, lk in enumerate(cross.get("record_links", [])):
            self.own_links_tree.insert(
                "",
                "end",
                iid=f"own_{idx}",
                values=(
                    lk.get("link_type") or "",
                    lk.get("link_key_norm") or "",
                    lk.get("link_key_raw") or "",
                    lk.get("target_hint") or "",
                ),
            )

        self.related_links_tree.delete(*self.related_links_tree.get_children())
        self._current_related_records_p1 = {}
        for idx, rel in enumerate(smart_links.get("all_links", [])):
            iid = f"rel_{idx}"
            self._current_related_records_p1[iid] = rel
            self.related_links_tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    rel.get("target_subsystem_name") or rel.get("target_subsystem") or "",
                    rel.get("match_reason") or "",
                    rel.get("doc_no") or rel.get("item_code") or "",
                    rel.get("title") or "",
                    "Có" if rel.get("file_exists") else "-",
                ),
            )

        self._update_breadcrumb_and_history_buttons()

    def _on_grid_listbox_select(self, cat_idx: int) -> None:
        lb = self._cat_listboxes[cat_idx]
        sel = lb.curselection()
        if not sel:
            return
        for idx, other_lb in enumerate(self._cat_listboxes):
            if idx != cat_idx:
                other_lb.selection_clear(0, "end")
        item_idx = int(sel[0])
        items = self._cat_box_items[cat_idx]
        if 0 <= item_idx < len(items):
            item = items[item_idx]
            self._selected_grid_item = item
            path_txt = item.get("abs_path") or item.get("local_relpath") or item.get("source_url") or "(Chưa có tệp)"
            shared_cnt = int(item.get("shared_count") or 1)
            if shared_cnt > 1:
                path_txt = f"[Dùng chung: {shared_cnt} mã] {path_txt}"
            self.grid_selected_info_label.configure(text=path_txt)

    def _on_grid_listbox_double_click(self, cat_idx: int) -> None:
        self._on_grid_listbox_select(cat_idx)
        self._open_selected_grid_item()

    def _open_card_item(self, cat_idx: int) -> None:
        items = self._cat_box_items[cat_idx]
        if not items:
            return
        lb = self._cat_listboxes[cat_idx]
        sel = lb.curselection()
        if not sel:
            lb.selection_set(0)
        self._on_grid_listbox_select(cat_idx)
        self._open_selected_grid_item()

    def _open_selected_grid_item(self) -> None:
        item = self._selected_grid_item
        if not item:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một tài liệu trong lưới 14 nhóm trước.")
            return
        abs_path = item.get("abs_path") or ""
        if not abs_path or not item.get("file_exists") or not Path(abs_path).is_file():
            self._handle_missing_or_moved_file(item)
            return
        norm_path = os.path.normpath(abs_path)
        try:
            os.startfile(norm_path)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{norm_path}\n\nChi tiết: {exc}")

    def _open_selected_grid_folder(self) -> None:
        item = self._selected_grid_item
        if not item:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một tài liệu trong lưới 14 nhóm trước.")
            return
        abs_path = item.get("abs_path") or ""
        if not abs_path or not Path(abs_path).is_file():
            messagebox.showerror("Không tìm thấy tệp", "Không tìm thấy tệp trên đĩa để mở thư mục.")
            return
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(abs_path)])
        except OSError as exc:
            messagebox.showerror("Lỗi mở thư mục", f"Không thể mở Explorer:\n{exc}")

    def _copy_selected_grid_path(self) -> None:
        item = self._selected_grid_item
        if not item:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một tài liệu trong lưới 14 nhóm trước.")
            return
        path_val = item.get("abs_path") or item.get("local_relpath") or ""
        if not path_val:
            messagebox.showwarning("Cảnh báo", "Mục này chưa có đường dẫn tệp cục bộ.")
            return
        norm_path = os.path.normpath(path_val)
        self.clipboard_clear()
        self.clipboard_append(norm_path)
        self.footer_var.set(f"Đã sao chép đường dẫn: {norm_path}")

    def _open_selected_grid_cross_link(self) -> None:
        item = self._selected_grid_item
        if item:
            code_hint = str(item.get("doc_label") or item.get("title") or "").strip()
            p3_hits = self.reader.find_part3_drawing_for_component(code_hint)
            if p3_hits:
                self._push_nav_history()
                self._select_nav("part3_banve", target_record_uid=str(p3_hits[0]["record_uid"]))
                return
        self.tabview.set("Liên kết chéo (Phần 2–10)")

    def _open_part3_from_p1_bom(self) -> None:
        sel = self.p1_bom_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một dòng BOM trước.")
            return
        bm = self._p1_bom_rows_map.get(sel[0]) or {}
        abs_p = str(bm.get("part3_abs_path") or "")
        if abs_p and bm.get("part3_file_exists") and Path(abs_p).is_file():
            try:
                os.startfile(os.path.normpath(abs_p))  # type: ignore[attr-defined]
                return
            except OSError as exc:
                messagebox.showerror("Lỗi mở tệp", f"Không thể mở bản vẽ Phần 3:\n{exc}")
                return
        p3_uid = str(bm.get("part3_record_uid") or "")
        if p3_uid:
            self._push_nav_history()
            self._select_nav("part3_banve", target_record_uid=p3_uid)
            return
        comp_code = str(bm.get("comp_code") or bm.get("part_no") or "")
        hits = self.reader.find_part3_drawing_for_component(comp_code, str(bm.get("part_no") or ""))
        if hits:
            if hits[0].get("file_exists") and hits[0].get("primary_abs_path"):
                os.startfile(os.path.normpath(hits[0]["primary_abs_path"]))  # type: ignore[attr-defined]
            else:
                self._push_nav_history()
                self._select_nav("part3_banve", target_record_uid=str(hits[0]["record_uid"]))
            return
        messagebox.showinfo("Không tìm thấy", f"Chưa tìm thấy bản vẽ Phần 3 cho linh kiện '{comp_code}'.")

    def _find_motors_from_p1_bom(self) -> None:
        sel = self.p1_bom_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một dòng BOM trước.")
            return
        bm = self._p1_bom_rows_map.get(sel[0]) or {}
        comp_code = str(bm.get("comp_code") or bm.get("part_no") or "").strip()
        if not comp_code:
            return
        self._push_nav_history()
        if not self._p1_adv_visible:
            self._toggle_p1_advanced_filters()
        self.p1_adv_vars["bom_part"].set(comp_code)
        self._run_search_now()

    def _jump_from_p1_cross_link(self) -> None:
        sel = self.related_links_tree.selection()
        if not sel:
            return
        rel = self._current_related_records_p1.get(sel[0])
        if not rel:
            return
        target_sub = str(rel.get("target_subsystem") or "")
        target_uid = str(rel.get("target_record_uid") or "")
        if target_sub:
            self._push_nav_history()
            self._select_nav(target_sub, target_record_uid=target_uid)

    def _open_file_from_p1_cross_link(self) -> None:
        sel = self.related_links_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một bản ghi liên kết trước.")
            return
        rel = self._current_related_records_p1.get(sel[0])
        if not rel:
            return
        abs_p = str(rel.get("primary_abs_path") or "")
        if not abs_p or not rel.get("file_exists") or not Path(abs_p).is_file():
            messagebox.showwarning("Chưa có tệp", "Bản ghi liên kết này chưa có tệp tải sẵn trên đĩa.")
            return
        try:
            os.startfile(os.path.normpath(abs_p))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{exc}")

    # ------------------------------------------------------------------
    # BOM & Equipment Handlers (Inside Part 1)
    # ------------------------------------------------------------------

    def _on_bom_key_release(self, _event: tk.Event) -> None:
        if self._bom_search_after_id is not None:
            try:
                self.after_cancel(self._bom_search_after_id)
            except tk.TclError:
                pass
        self._bom_search_after_id = self.after(120, self._run_bom_search_now)

    def _run_bom_search_now(self) -> None:
        if self._is_closing:
            return
        self._bom_search_after_id = None
        self._bom_search_seq += 1
        seq = self._bom_search_seq
        reader = self.reader
        query = self.bom_search_var.get()

        def _worker() -> None:
            rows = reader.search_bom(query=query, subsystem_code="part1_bo234", limit=2000)
            if not self._is_closing:
                self.after(0, lambda: self._apply_bom_result(seq, rows))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_bom_result(self, seq: int, rows: List[Dict[str, Any]]) -> None:
        if self._is_closing or seq != self._bom_search_seq:
            return
        self._populate_bom_tree(rows)

    def _clear_bom_filter(self) -> None:
        self.bom_search_var.set("")
        self._run_bom_search_now()

    def _populate_bom_tree(self, rows: List[Dict[str, Any]]) -> None:
        self._current_bom = rows
        self._bom_by_uid = {str(r["bom_uid"]): r for r in rows}
        self.bom_tree.delete(*self.bom_tree.get_children())
        for idx, row in enumerate(rows):
            uid = str(row["bom_uid"])
            tag = "even" if idx % 2 == 0 else "odd"
            self.bom_tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    row.get("model") or "",
                    row.get("mtr_code") or "",
                    row.get("part_no") or "",
                    row.get("mtr_desc") or "",
                    row.get("comp_code") or "",
                    row.get("comp_name") or "",
                    row.get("customer_name") or "",
                    row.get("pm_level") or "",
                ),
                tags=(tag,),
            )
        self.bom_count_label.configure(text=f"BOM: {len(rows)} dòng")

    def _open_part3_from_bom_view(self) -> None:
        sel = self.bom_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một dòng BOM trước.")
            return
        item = self._bom_by_uid.get(sel[0]) or {}
        comp_code = str(item.get("comp_code") or item.get("part_no") or "").strip()
        hits = self.reader.find_part3_drawing_for_component(comp_code, str(item.get("part_no") or ""))
        if not hits:
            messagebox.showinfo("Không tìm thấy", f"Chưa có bản vẽ Phần 3 khớp mã linh kiện '{comp_code}'.")
            return
        if hits[0].get("file_exists") and hits[0].get("primary_abs_path"):
            try:
                os.startfile(os.path.normpath(hits[0]["primary_abs_path"]))  # type: ignore[attr-defined]
                return
            except OSError as exc:
                messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{exc}")
                return
        self._push_nav_history()
        self._select_nav("part3_banve", target_record_uid=str(hits[0]["record_uid"]))

    def _jump_from_bom_to_part1(self) -> None:
        sel = self.bom_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một dòng BOM trước.")
            return
        item = self._bom_by_uid.get(sel[0]) or {}
        comp_code = str(item.get("comp_code") or "").strip()
        mtr_code = str(item.get("mtr_code") or item.get("model") or "").strip()
        self._push_nav_history()
        self.p1_subview_seg.set("Bộ tiêu chuẩn 2.3.4 điểm")
        self._on_p1_subview_switched("Bộ tiêu chuẩn 2.3.4 điểm", record_history=False)
        if comp_code:
            if not self._p1_adv_visible:
                self._toggle_p1_advanced_filters()
            self.p1_adv_vars["bom_part"].set(comp_code)
            self._run_search_now()
        elif mtr_code:
            self.search_var.set(mtr_code)
            self._run_search_now()

    def _on_equip_key_release(self, _event: tk.Event) -> None:
        if self._equip_search_after_id is not None:
            try:
                self.after_cancel(self._equip_search_after_id)
            except tk.TclError:
                pass
        self._equip_search_after_id = self.after(120, self._run_equip_search_now)

    def _run_equip_search_now(self) -> None:
        if self._is_closing:
            return
        self._equip_search_after_id = None
        self._equip_search_seq += 1
        seq = self._equip_search_seq
        reader = self.reader
        query = self.equip_search_var.get()

        def _worker() -> None:
            rows = reader.search_equipment(query=query, subsystem_code="part1_bo234", limit=2000)
            if not self._is_closing:
                self.after(0, lambda: self._apply_equip_result(seq, rows))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_equip_result(self, seq: int, rows: List[Dict[str, Any]]) -> None:
        if self._is_closing or seq != self._equip_search_seq:
            return
        self._populate_equip_tree(rows)

    def _clear_equip_filter(self) -> None:
        self.equip_search_var.set("")
        self._run_equip_search_now()

    def _populate_equip_tree(self, rows: List[Dict[str, Any]]) -> None:
        self._current_equip = rows
        self._equip_by_uid = {str(r["equip_uid"]): r for r in rows}
        self.equip_tree.delete(*self.equip_tree.get_children())
        for idx, row in enumerate(rows):
            uid = str(row["equip_uid"])
            tag = "even" if idx % 2 == 0 else "odd"
            self.equip_tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    row.get("process_code") or "",
                    row.get("process_name") or "",
                    row.get("device_code") or "",
                    row.get("device_name") or "",
                    row.get("quantity") or "",
                    row.get("note") or "",
                    row.get("equip_id") or "",
                ),
                tags=(tag,),
            )
        self.equip_count_label.configure(text=f"Thiết bị: {len(rows)} dòng")

    def _jump_from_equip_to_part1(self) -> None:
        sel = self.equip_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một dòng thiết bị trước.")
            return
        item = self._equip_by_uid.get(sel[0]) or {}
        target_code = str(item.get("process_code") or item.get("device_code") or "").strip()
        if not target_code:
            return
        self._push_nav_history()
        self.p1_subview_seg.set("Bộ tiêu chuẩn 2.3.4 điểm")
        self._on_p1_subview_switched("Bộ tiêu chuẩn 2.3.4 điểm", record_history=False)
        self.search_var.set(target_code)
        self._run_search_now()

    # ------------------------------------------------------------------
    # Parts 2..10 & All-Parts View Handlers
    # ------------------------------------------------------------------

    def _refresh_other_parts_options_and_search(self, select_uid: Optional[str] = None) -> None:
        if self._is_closing:
            return
        sub_code = self._selected_other_subsystem_code()
        reader = self.reader

        def _worker() -> None:
            opts = reader.get_filter_options(subsystem_code=sub_code)
            exts = reader.get_file_extensions(subsystem_code=sub_code)
            if not self._is_closing:
                self.after(0, lambda: self._apply_other_opts_and_search(opts, exts, select_uid))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_other_opts_and_search(
        self,
        opts: Dict[str, List[str]],
        exts: List[str],
        select_uid: Optional[str] = None,
    ) -> None:
        if self._is_closing:
            return
        statuses = ["Tất cả trạng thái"] + opts.get("statuses", [])
        self.all_status_menu.configure(values=statuses)
        if self.all_status_var.get() not in statuses:
            self.all_status_var.set("Tất cả trạng thái")

        ext_vals = ["Loại file: Tất cả"] + exts
        self.all_file_ext_menu.configure(values=ext_vals)
        if self.all_file_ext_var.get() not in ext_vals:
            self.all_file_ext_var.set("Loại file: Tất cả")

        self._run_all_search_now(select_uid=select_uid)

    def _on_all_search_key_release(self, _event: tk.Event) -> None:
        if self._all_search_after_id is not None:
            try:
                self.after_cancel(self._all_search_after_id)
            except tk.TclError:
                pass
        self._all_page_index = 0
        self._all_search_after_id = self.after(120, self._run_all_search_now)

    def _prev_all_page(self) -> None:
        if self._all_page_index > 0:
            self._all_page_index -= 1
            self._run_all_search_now(keep_page=True)

    def _next_all_page(self) -> None:
        if self._all_has_more:
            self._all_page_index += 1
            self._run_all_search_now(keep_page=True)

    def _run_all_search_now(
        self,
        select_uid: Optional[str] = None,
        keep_page: bool = False,
    ) -> None:
        if self._is_closing:
            return
        if not keep_page:
            self._all_page_index = 0
        self._all_search_after_id = None
        self._all_search_seq += 1
        seq = self._all_search_seq
        reader = self.reader
        query = self.all_search_var.get()
        sub_code = self._selected_other_subsystem_code()
        status_val = "" if self.all_status_var.get() == "Tất cả trạng thái" else self.all_status_var.get()
        file_ext = "" if self.all_file_ext_var.get().startswith("Loại file:") else self.all_file_ext_var.get()
        usage_val = (
            ""
            if (not hasattr(self, "all_usage_status_var") or self.all_usage_status_var.get().startswith("Tình trạng:"))
            else self.all_usage_status_var.get()
        )
        filters = {k: v.get().strip() for k, v in self.other_filter_vars.items() if v.get().strip()}
        page_offset = self._all_page_index * self._all_page_size
        page_limit = self._all_page_size

        def _worker() -> None:
            rows = reader.search_records(
                query=query,
                status=status_val,
                subsystem_code=sub_code,
                limit=page_limit,
                filters=filters,
                file_ext=file_ext,
                usage_status=usage_val,
                offset=page_offset,
            )
            has_more = bool(reader.last_search_has_more)
            if not self._is_closing:
                self.after(0, lambda: self._apply_all_search_result(seq, rows, select_uid, has_more))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_all_search_result(
        self,
        seq: int,
        records: List[Dict[str, Any]],
        select_uid: Optional[str] = None,
        has_more: bool = False,
    ) -> None:
        if self._is_closing or seq != self._all_search_seq:
            return
        self._all_has_more = bool(has_more)
        self._populate_all_records_tree(records, select_uid=select_uid)

    def _clear_all_filters(self) -> None:
        self.all_search_var.set("")
        for var in self.other_filter_vars.values():
            var.set("")
        self.all_status_var.set("Tất cả trạng thái")
        self.all_file_ext_var.set("Loại file: Tất cả")
        if hasattr(self, "all_usage_status_var"):
            self.all_usage_status_var.set("Tình trạng: Tất cả")
        self._run_all_search_now()

    def _populate_all_records_tree(
        self,
        records: List[Dict[str, Any]],
        select_uid: Optional[str] = None,
    ) -> None:
        self._all_current_records = records
        self._all_records_by_uid = {str(r["record_uid"]): r for r in records}
        self.all_records_tree.delete(*self.all_records_tree.get_children())
        for idx, rec in enumerate(records):
            uid = str(rec["record_uid"])
            tag = "even" if idx % 2 == 0 else "odd"
            att_ok = int(rec.get("attachment_ok_count") or 0)
            att_tot = int(rec.get("attachment_count") or 0)
            att_display = f"{att_ok}/{att_tot}" if att_tot else "0"
            self.all_records_tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    rec.get("subsystem_name") or rec.get("subsystem_code") or "",
                    rec.get("item_code") or "",
                    rec.get("manage_no") or "",
                    rec.get("doc_no") or "",
                    rec.get("title") or "",
                    rec.get("department") or "",
                    rec.get("status") or "",
                    rec.get("doc_status") or ("Đang sử dụng" if rec.get("is_active", 1) else "Không còn sử dụng"),
                    att_display,
                ),
                tags=(tag,),
            )
        if self._all_page_index > 0 or self._all_has_more:
            start_n = self._all_page_index * self._all_page_size + (1 if records else 0)
            end_n = self._all_page_index * self._all_page_size + len(records)
            more_txt = " — còn trang tiếp" if self._all_has_more else ""
            self.all_result_count_label.configure(
                text=f"Kết quả: dòng {start_n:,}–{end_n:,} (Trang {self._all_page_index + 1}{more_txt})"
            )
        else:
            self.all_result_count_label.configure(text=f"Kết quả: {len(records)} bản ghi")
        if hasattr(self, "all_prev_page_btn"):
            self.all_prev_page_btn.configure(state="normal" if self._all_page_index > 0 else "disabled")
        if hasattr(self, "all_next_page_btn"):
            self.all_next_page_btn.configure(state="normal" if self._all_has_more else "disabled")
        if records:
            target_uid = select_uid if (select_uid and select_uid in self._all_records_by_uid) else str(records[0]["record_uid"])
            self.all_records_tree.selection_set(target_uid)
            self.all_records_tree.focus(target_uid)
            self.all_records_tree.see(target_uid)
            self._load_all_record_context(target_uid)
        else:
            self._clear_all_record_context()

    def _clear_all_record_context(self) -> None:
        self._all_current_detail = None
        self._all_current_attachments = []
        self._all_attachments_by_uid = {}
        self._all_related_records = {}
        self._set_all_detail_text("Không có bản ghi phù hợp bộ lọc hiện tại.")
        self.all_raw_page_info_label.configure(text="")
        self.all_attachments_tree.delete(*self.all_attachments_tree.get_children())
        self.all_cross_links_tree.delete(*self.all_cross_links_tree.get_children())
        self._update_breadcrumb_and_history_buttons()

    def _on_all_record_selected(self, _event: tk.Event) -> None:
        sel = self.all_records_tree.selection()
        if not sel:
            return
        self._load_all_record_context(sel[0])

    def _load_all_record_context(self, record_uid: str) -> None:
        detail = self.reader.get_record_detail(record_uid)
        attachments = self.reader.get_record_attachments(record_uid)
        smart_links = self.reader.get_smart_links_for_record(record_uid, detail=detail)
        self._all_current_detail = detail

        if detail is None:
            self._clear_all_record_context()
            return

        extra_pretty = json.dumps(detail.get("extra", {}), ensure_ascii=False, indent=2)
        lines = [
            f"Record UID   : {detail.get('record_uid', '')}",
            f"Phân hệ      : {detail.get('subsystem_name', '')} ({detail.get('subsystem_code', '')})",
            f"Mã linh kiện : {detail.get('item_code', '')}",
            f"Mã quản lý   : {detail.get('manage_no', '')}",
            f"Số tài liệu  : {detail.get('doc_no', '')}",
            f"Tiêu đề      : {detail.get('title', '')}",
            f"Bộ phận      : {detail.get('department', '')}",
            f"Trạng thái   : {detail.get('status', '')}",
            f"Tình trạng SD: {detail.get('doc_status', 'Đang sử dụng')} (is_active={detail.get('is_active', 1)})",
            f"KHSX         : {detail.get('khsx_status', '')}",
            f"Ngày ban hành: {detail.get('issue_date', '')}",
            f"Cập nhật lúc : {detail.get('updated_at', '')}",
            f"URL nguồn    : {detail.get('source_url', '')}",
            f"Trang gốc    : {detail.get('raw_page_relpath', '')} "
            f"({'Tồn tại' if detail.get('raw_page_exists') else 'Không có trên đĩa'})",
            "",
            "--- Tóm tắt quy cách / Nội dung ---",
            str(detail.get("spec_summary") or "(Không có)"),
            "",
            "--- Thông tin mở rộng (extra_json) ---",
            extra_pretty,
        ]
        self._set_all_detail_text("\n".join(lines))

        if detail.get("raw_page_exists"):
            self.all_raw_page_info_label.configure(text=detail.get("raw_page_abs_path", ""))
        else:
            self.all_raw_page_info_label.configure(text="Chưa có trang HTML gốc trên đĩa")

        self._all_current_attachments = attachments
        self._all_attachments_by_uid = {str(a["att_uid"]): a for a in attachments}
        self.all_attachments_tree.delete(*self.all_attachments_tree.get_children())
        for att in attachments:
            uid = str(att["att_uid"])
            size_val = att.get("file_size")
            size_str = f"{int(size_val):,} B" if isinstance(size_val, int) else "-"
            if att.get("file_exists"):
                exists_str = "✔ Sẵn sàng"
            elif att.get("ever_downloaded"):
                exists_str = "📦 Đã di chuyển"
            else:
                exists_str = "Thiếu"
            base_fname = str(att.get("original_filename") or att.get("local_relpath") or uid)
            shared_cnt = int(att.get("shared_count") or 1)
            if not att.get("file_exists") and att.get("ever_downloaded"):
                base_fname = f"[📦 Đã tải (đã di chuyển tệp)] {base_fname}"
            fname_disp = f"{base_fname} [Dùng chung: {shared_cnt} mã]" if shared_cnt > 1 else base_fname
            self.all_attachments_tree.insert(
                "",
                "end",
                iid=uid,
                values=(
                    fname_disp,
                    att.get("file_ext") or "",
                    size_str,
                    att.get("download_status") or "",
                    exists_str,
                ),
            )
        if attachments:
            first_att = str(attachments[0]["att_uid"])
            self.all_attachments_tree.selection_set(first_att)

        self.all_cross_links_tree.delete(*self.all_cross_links_tree.get_children())
        self._all_related_records = {}
        for idx, rel in enumerate(smart_links.get("all_links", [])):
            iid = f"all_rel_{idx}"
            self._all_related_records[iid] = rel
            self.all_cross_links_tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    rel.get("target_subsystem_name") or rel.get("target_subsystem") or "",
                    rel.get("match_reason") or "",
                    rel.get("doc_no") or rel.get("item_code") or "",
                    rel.get("title") or "",
                    "Có" if rel.get("file_exists") else "-",
                ),
            )
        self._update_breadcrumb_and_history_buttons()

    def _jump_from_all_cross_link(self) -> None:
        sel = self.all_cross_links_tree.selection()
        if not sel:
            return
        rel = self._all_related_records.get(sel[0])
        if not rel:
            return
        target_sub = str(rel.get("target_subsystem") or "")
        target_uid = str(rel.get("target_record_uid") or "")
        if target_sub:
            self._push_nav_history()
            self._select_nav(target_sub, target_record_uid=target_uid)

    def _open_file_from_all_cross_link(self) -> None:
        sel = self.all_cross_links_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một bản ghi liên kết trước.")
            return
        rel = self._all_related_records.get(sel[0])
        if not rel:
            return
        abs_p = str(rel.get("primary_abs_path") or "")
        if not abs_p or not rel.get("file_exists") or not Path(abs_p).is_file():
            messagebox.showwarning("Chưa có tệp", "Bản ghi liên kết này chưa có tệp tải sẵn trên đĩa.")
            return
        try:
            os.startfile(os.path.normpath(abs_p))  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{exc}")

    def _set_all_detail_text(self, text: str) -> None:
        self.all_detail_text.configure(state="normal")
        self.all_detail_text.delete("1.0", "end")
        self.all_detail_text.insert("1.0", text)
        self.all_detail_text.configure(state="disabled")

    def _populate_reconciliation(self, recon: Dict[str, Any]) -> None:
        bd = recon.get("attachment_breakdown", {})
        st = recon.get("status", {})
        vault = recon.get("canonical_vault") or {}
        canon_cnt = int(vault.get("canonical_files_count") or st.get("canonical_files_count", 0))
        vault_ok = int(vault.get("attachments_ok", 0))
        phys_bytes = int(vault.get("physical_vault_bytes", 0))
        logic_bytes = int(vault.get("total_logical_bytes", 0))
        saved_bytes = int(vault.get("saved_bytes", 0))
        vault_line = (
            f"Kho dùng chung (shared_files/): {canon_cnt} tệp vật lý ({_format_bytes(phys_bytes)}) | "
            f"Tham chiếu hợp lệ: {vault_ok} | "
            f"Tiết kiệm: {_format_bytes(saved_bytes)} (so với {_format_bytes(logic_bytes)} logic)"
        )
        self.recon_summary_label.configure(
            text=(
                f"Trạng thái DB: {'Sẵn sàng' if st.get('ready') else 'Chưa có dữ liệu'} | "
                f"Bản ghi: {st.get('record_count', 0)} | "
                f"BOM: {recon.get('bom_count', st.get('bom_count', 0))} | "
                f"Thiết bị: {recon.get('equipment_count', st.get('equipment_count', 0))} | "
                f"Tệp đính kèm: {bd.get('total', 0)} "
                f"(OK: {bd.get('ok', 0)}, Lỗi: {bd.get('failed', 0)}, Thiếu trên đĩa: {bd.get('missing_on_disk', 0)})\n"
                f"{vault_line}"
            )
        )

        self.recon_sub_tree.delete(*self.recon_sub_tree.get_children())
        for sub in recon.get("subsystems", []):
            self.recon_sub_tree.insert(
                "",
                "end",
                values=(
                    sub.get("id", ""),
                    sub.get("name", ""),
                    "Có" if sub.get("enabled") else "Chưa",
                    sub.get("record_count", 0),
                    sub.get("attachment_ok_count", 0),
                    sub.get("attachment_failed_count", 0),
                    sub.get("missing_on_disk_count", 0),
                    sub.get("cross_link_count", 0),
                ),
            )

        self.recon_runs_tree.delete(*self.recon_runs_tree.get_children())
        for run in recon.get("crawl_runs", []):
            self.recon_runs_tree.insert(
                "",
                "end",
                values=(
                    run.get("run_id", ""),
                    run.get("subsystem_code", ""),
                    run.get("status", ""),
                    run.get("expected_count") if run.get("expected_count") is not None else "-",
                    run.get("fetched_records", 0),
                    run.get("downloaded_files", 0),
                    run.get("failed_files", 0),
                    run.get("started_at", ""),
                ),
            )

    # ------------------------------------------------------------------
    # File / Folder / Export Actions
    # ------------------------------------------------------------------

    def _get_selected_attachment(self) -> Optional[Dict[str, Any]]:
        sel = self.attachments_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một tệp đính kèm trước.")
            return None
        return self._attachments_by_uid.get(sel[0])

    def _open_selected_attachment(self) -> None:
        att = self._get_selected_attachment()
        if not att:
            return
        abs_path = att.get("abs_path") or ""
        if not abs_path or not att.get("file_exists") or not Path(abs_path).is_file():
            self._handle_missing_or_moved_file(att)
            return
        norm_path = os.path.normpath(abs_path)
        try:
            os.startfile(norm_path)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{norm_path}\n\nChi tiết: {exc}")

    def _open_selected_attachment_folder(self) -> None:
        att = self._get_selected_attachment()
        if not att:
            return
        abs_path = att.get("abs_path") or ""
        if not abs_path or not Path(abs_path).is_file():
            messagebox.showerror(
                "Không tìm thấy tệp",
                f"Không tìm thấy tệp để mở thư mục:\n{att.get('local_relpath') or '(trống)'}",
            )
            return
        norm_path = os.path.normpath(abs_path)
        try:
            subprocess.Popen(["explorer", "/select,", norm_path])
        except OSError as exc:
            messagebox.showerror("Lỗi mở thư mục", f"Không thể mở Explorer:\n{exc}")

    def _copy_selected_attachment_path(self) -> None:
        att = self._get_selected_attachment()
        if not att:
            return
        path_val = att.get("abs_path") or att.get("local_relpath") or ""
        if not path_val:
            messagebox.showwarning("Cảnh báo", "Tệp đính kèm chưa có đường dẫn hợp lệ.")
            return
        norm_path = os.path.normpath(path_val)
        self.clipboard_clear()
        self.clipboard_append(norm_path)
        self.footer_var.set(f"Đã sao chép đường dẫn: {norm_path}")

    def _open_raw_page(self) -> None:
        if not self._current_detail:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một bản ghi trước.")
            return
        raw_abs = self._current_detail.get("raw_page_abs_path") or ""
        if not raw_abs or not self._current_detail.get("raw_page_exists") or not Path(raw_abs).is_file():
            messagebox.showwarning(
                "Không tìm thấy trang gốc",
                f"Trang HTML gốc chưa được lưu hoặc đường dẫn không hợp lệ:\n{self._current_detail.get('raw_page_relpath') or '(trống)'}",
            )
            return
        norm_path = os.path.normpath(raw_abs)
        try:
            os.startfile(norm_path)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở trang gốc", f"Không thể mở trang gốc:\n{norm_path}\n\nChi tiết: {exc}")

    def _get_selected_all_attachment(self) -> Optional[Dict[str, Any]]:
        sel = self.all_attachments_tree.selection()
        if not sel:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một tệp đính kèm trước.")
            return None
        return self._all_attachments_by_uid.get(sel[0])

    def _open_selected_all_attachment(self) -> None:
        att = self._get_selected_all_attachment()
        if not att:
            return
        abs_path = att.get("abs_path") or ""
        if not abs_path or not att.get("file_exists") or not Path(abs_path).is_file():
            self._handle_missing_or_moved_file(att)
            return
        norm_path = os.path.normpath(abs_path)
        try:
            os.startfile(norm_path)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{norm_path}\n\nChi tiết: {exc}")

    def _handle_missing_or_moved_file(self, item_or_att: Dict[str, Any]) -> None:
        """Handle missing or moved PDFs cleanly without crashing."""
        rel_path = str(item_or_att.get("local_relpath") or item_or_att.get("canonical_relpath") or "")
        if item_or_att.get("ever_downloaded"):
            self._open_moved_pdf_dialog(item_or_att)
            return
        messagebox.showerror(
            "Không tìm thấy tệp",
            f"Tệp cục bộ chưa được tải hoặc không tồn tại trên đĩa:\n"
            f"{rel_path or item_or_att.get('title') or '(trống)'}",
        )

    def _open_moved_pdf_dialog(self, item_or_att: Dict[str, Any]) -> None:
        rel_path = str(
            item_or_att.get("canonical_relpath")
            or item_or_att.get("local_relpath")
            or item_or_att.get("title")
            or "(trống)"
        )
        mark_uid = str(item_or_att.get("canonical_uid") or "").strip()
        if not mark_uid:
            mark_uid = _exporter_make_canonical_uid(
                str(item_or_att.get("sha256") or ""),
                int(item_or_att.get("file_size") or 0),
                fallback_url=str(item_or_att.get("source_url") or rel_path or ""),
            )

        dlg = ctk.CTkToplevel(self)
        dlg.title("Tệp PDF đã được di chuyển khỏi kho gốc")
        dlg.geometry("620x250")
        dlg.resizable(False, False)
        dlg.configure(fg_color=PALETTE["sidebar"])
        dlg.transient(self)
        dlg.grab_set()
        dlg.grid_columnconfigure(0, weight=1)

        msg = (
            "Tệp PDF này đã được tải trước đó (ever_downloaded=1) nhưng hiện đã được di chuyển/xóa khỏi:\n"
            f"  {rel_path}\n\n"
            "Toàn bộ thông tin chi tiết, mã bộ tiêu chuẩn, BOM, thiết bị và liên kết chéo vẫn đầy đủ 100%.\n"
            "Bạn có thể trỏ tới thư mục PDF dự phòng hoặc đánh dấu tải bù ở lần cập nhật tiếp theo:"
        )
        ctk.CTkLabel(
            dlg,
            text=msg,
            text_color=PALETTE["text"],
            font=("Segoe UI", 12),
            justify="left",
            wraplength=580,
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 12))

        btn_row = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_row.grid(row=1, column=0, sticky="ew", padx=16, pady=(4, 14))

        def _pick_alt_and_retry() -> None:
            chosen = self._browse_alt_files_dir()
            if chosen is None:
                return
            resolved = self.reader.resolve_safe_path(rel_path)
            if resolved is not None and resolved.is_file():
                dlg.destroy()
                try:
                    os.startfile(os.path.normpath(str(resolved)))  # type: ignore[attr-defined]
                except OSError as exc:
                    messagebox.showerror("Lỗi mở tệp", f"Không thể mở tệp:\n{resolved}\n\nChi tiết: {exc}")
            else:
                messagebox.showinfo(
                    "Chưa thấy tệp trong thư mục dự phòng",
                    f"Không tìm thấy tệp khớp '{Path(rel_path).name}' trong:\n{chosen}",
                    parent=dlg,
                )

        def _mark_redownload() -> None:
            if mark_uid:
                self._selected_redownload_uids.add(mark_uid)
                self._set_update_file_mode("selective")
                self.footer_var.set(
                    f"Đã đánh dấu tải lại ({len(self._selected_redownload_uids)} tệp chọn lọc)."
                )
            dlg.destroy()

        ctk.CTkButton(
            btn_row,
            text="Chọn thư mục chứa PDF dự phòng...",
            width=235,
            command=_pick_alt_and_retry,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="Đánh dấu tải lại ở lần Cập nhật tới",
            width=235,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=_mark_redownload,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="Đóng",
            width=85,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=dlg.destroy,
        ).pack(side="right")

    @staticmethod
    def _filter_ledger_rows(
        rows: List[Dict[str, Any]],
        query: str = "",
        disk_filter: str = "Tất cả",
    ) -> List[Dict[str, Any]]:
        tokens = _compile_search_tokens(query)
        df_low = fold_vietnamese_text(disk_filter)
        filtered: List[Dict[str, Any]] = []
        for row in rows:
            on_disk = bool(row.get("on_disk_now"))
            if "di chuyen" in df_low or "thieu" in df_low:
                if on_disk:
                    continue
            elif "con tren dia" in df_low:
                if not on_disk:
                    continue
            if tokens:
                hay = fold_vietnamese_text(
                    f"{row.get('file_name') or ''} {row.get('category_folder') or ''} "
                    f"{row.get('relative_path') or ''} {row.get('canonical_uid') or ''}"
                )
                norms = [normalize_link_key(str(row.get("file_name") or ""))]
                if not _tokens_match(tokens, hay, norms):
                    continue
            filtered.append(row)
        return filtered

    def _open_downloaded_files_ledger_dialog(self) -> None:
        all_rows = self.reader.get_downloaded_files_ledger()
        dlg = ctk.CTkToplevel(self)
        dlg.title("Danh sách tệp đã tải & Tùy chọn tải lại (Ledger)")
        dlg.geometry("1120x620")
        dlg.configure(fg_color=PALETTE["bg"])
        dlg.transient(self)
        dlg.grab_set()
        dlg.grid_columnconfigure(0, weight=1)
        dlg.grid_rowconfigure(2, weight=1)
        self._active_ledger_dlg = dlg

        working_selected: set[str] = set(self._selected_redownload_uids)
        filtered_rows_ref: List[Dict[str, Any]] = []
        row_by_cuid: Dict[str, Dict[str, Any]] = {
            str(r.get("canonical_uid") or ""): r for r in all_rows if r.get("canonical_uid")
        }

        moved_total = sum(1 for r in all_rows if not r.get("on_disk_now"))
        on_disk_total = sum(1 for r in all_rows if r.get("on_disk_now"))
        hdr_lbl = ctk.CTkLabel(
            dlg,
            text=(
                f"Tổng tệp đã tải trong sổ: {len(all_rows)} | "
                f"Còn trên đĩa: {on_disk_total} | "
                f"Đã di chuyển (thiếu trên đĩa): {moved_total}"
            ),
            text_color=PALETTE["text"],
            font=("Segoe UI", 12, "bold"),
            anchor="w",
        )
        hdr_lbl.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))

        fbar = ctk.CTkFrame(dlg, fg_color=PALETTE["sidebar"], corner_radius=8)
        fbar.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        fbar.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(fbar, text="Tìm kiếm:", text_color=PALETTE["muted"], font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, padx=(10, 6), pady=6, sticky="w"
        )
        ledger_search_var = tk.StringVar(value="")
        search_ent = ctk.CTkEntry(
            fbar,
            textvariable=ledger_search_var,
            placeholder_text="Tên tệp, thư mục phân nhóm, đường dẫn...",
            fg_color=PALETTE["card"],
            border_color=PALETTE["border"],
        )
        search_ent.grid(row=0, column=1, padx=(0, 8), pady=6, sticky="ew")

        ledger_disk_var = tk.StringVar(value="Tất cả")
        disk_menu = ctk.CTkOptionMenu(
            fbar,
            variable=ledger_disk_var,
            values=["Tất cả", "Đã di chuyển (thiếu trên đĩa)", "Còn trên đĩa"],
            width=220,
        )
        disk_menu.grid(row=0, column=2, padx=(0, 8), pady=6)

        sel_count_lbl = ctk.CTkLabel(
            fbar,
            text=f"Đang chọn: {len(working_selected)} tệp",
            text_color=PALETTE["accent"],
            font=("Segoe UI", 11, "bold"),
        )
        sel_count_lbl.grid(row=0, column=3, padx=(0, 10), pady=6)

        tree_frame = ctk.CTkFrame(dlg, fg_color=PALETTE["card"], corner_radius=8)
        tree_frame.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 8))
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)

        ledger_cols = (
            "sel",
            "disk_status",
            "file_name",
            "category",
            "size",
            "shared_cnt",
            "first_dl",
            "relpath",
        )
        ledger_tree = ttk.Treeview(
            tree_frame,
            columns=ledger_cols,
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, w, anchor in (
            ("sel", "Chọn", 50, "center"),
            ("disk_status", "Trạng thái trên đĩa", 160, "center"),
            ("file_name", "Tên tệp", 230, "w"),
            ("category", "Phân nhóm", 145, "w"),
            ("size", "Dung lượng", 90, "e"),
            ("shared_cnt", "Số mã dùng chung", 110, "center"),
            ("first_dl", "Ngày tải", 130, "center"),
            ("relpath", "Đường dẫn tương đối", 240, "w"),
        ):
            ledger_tree.heading(col, text=text)
            ledger_tree.column(col, width=w, minwidth=45, anchor=anchor, stretch=(col in ("file_name", "relpath")))

        lvsb = ttk.Scrollbar(tree_frame, orient="vertical", command=ledger_tree.yview)
        lhsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=ledger_tree.xview)
        ledger_tree.configure(yscrollcommand=lvsb.set, xscrollcommand=lhsb.set)
        ledger_tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=(6, 0))
        lvsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=(6, 0))
        lhsb.grid(row=1, column=0, sticky="ew", padx=(6, 0), pady=(0, 6))

        def _render_ledger_tree(*_args: Any) -> None:
            filtered = self._filter_ledger_rows(all_rows, ledger_search_var.get(), ledger_disk_var.get())
            filtered_rows_ref[:] = filtered
            ledger_tree.delete(*ledger_tree.get_children())
            for r in filtered:
                cuid = str(r.get("canonical_uid") or "")
                if not cuid:
                    continue
                checked = "✓" if cuid in working_selected else " "
                if r.get("on_disk_now"):
                    d_stat = "✔ Còn trên đĩa"
                elif r.get("available_offline"):
                    d_stat = "📂 Ở thư mục dự phòng"
                else:
                    d_stat = "📦 Đã di chuyển (thiếu)"
                ledger_tree.insert(
                    "",
                    "end",
                    iid=cuid,
                    values=(
                        checked,
                        d_stat,
                        r.get("file_name") or "",
                        r.get("category_folder") or "",
                        _format_bytes(int(r.get("size_bytes") or 0)),
                        int(r.get("linked_records_count") or 0),
                        str(r.get("first_downloaded_at") or "")[:19],
                        r.get("relative_path") or "",
                    ),
                )
            sel_count_lbl.configure(text=f"Đang chọn: {len(working_selected)} tệp")

        def _select_all_moved() -> None:
            for r in all_rows:
                cuid = str(r.get("canonical_uid") or "")
                if cuid and not r.get("on_disk_now"):
                    working_selected.add(cuid)
            _render_ledger_tree()

        def _select_all_filtered() -> None:
            for r in filtered_rows_ref:
                cuid = str(r.get("canonical_uid") or "")
                if cuid:
                    working_selected.add(cuid)
            _render_ledger_tree()

        def _clear_selection() -> None:
            working_selected.clear()
            _render_ledger_tree()

        def _toggle_selected_row() -> None:
            sel = ledger_tree.selection()
            if not sel:
                return
            for cuid in sel:
                if cuid in working_selected:
                    working_selected.remove(cuid)
                else:
                    working_selected.add(cuid)
                if cuid in row_by_cuid:
                    cur_vals = list(ledger_tree.item(cuid, "values"))
                    if cur_vals:
                        cur_vals[0] = "✓" if cuid in working_selected else " "
                        ledger_tree.item(cuid, values=tuple(cur_vals))
            sel_count_lbl.configure(text=f"Đang chọn: {len(working_selected)} tệp")

        def _export_ledger_csv() -> None:
            chosen = filedialog.asksaveasfilename(
                title="Xuất sổ tệp đã tải (downloaded_files_ledger.csv)",
                initialfile="downloaded_files_ledger.csv",
                defaultextension=".csv",
                filetypes=[("CSV UTF-8 (*.csv)", "*.csv")],
                parent=dlg,
            )
            if not chosen:
                return
            try:
                out_p = self.reader.export_downloaded_files_ledger(chosen)
                messagebox.showinfo("Xuất thành công", f"Đã xuất sổ tệp đã tải ra:\n{out_p}", parent=dlg)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Lỗi xuất CSV", f"Không thể xuất sổ:\n{exc}", parent=dlg)

        def _apply_and_close() -> None:
            self._selected_redownload_uids = set(working_selected)
            if self._selected_redownload_uids:
                self._set_update_file_mode("selective")
            self.footer_var.set(f"Đã chọn lọc {len(self._selected_redownload_uids)} tệp để tải bù.")
            self._active_ledger_dlg = None
            dlg.destroy()

        def _apply_and_update_now() -> None:
            self._selected_redownload_uids = set(working_selected)
            if not self._selected_redownload_uids:
                messagebox.showinfo(
                    "Chưa chọn tệp",
                    "Vui lòng tích chọn ít nhất 1 tệp (hoặc bấm 'Chọn tất cả tệp đã di chuyển').",
                    parent=dlg,
                )
                return
            self._set_update_file_mode("selective")
            self._active_ledger_dlg = None
            dlg.destroy()
            self._open_update_dialog()

        search_ent.bind("<KeyRelease>", _render_ledger_tree)
        disk_menu.configure(command=lambda _v: _render_ledger_tree())
        ledger_tree.bind("<Double-1>", lambda _e: _toggle_selected_row())
        ledger_tree.bind("<space>", lambda _e: _toggle_selected_row())

        # Expose testable methods/vars cleanly on dialog
        dlg.ledger_tree = ledger_tree  # type: ignore[attr-defined]
        dlg.ledger_search_var = ledger_search_var  # type: ignore[attr-defined]
        dlg.ledger_disk_var = ledger_disk_var  # type: ignore[attr-defined]
        dlg.select_all_moved = _select_all_moved  # type: ignore[attr-defined]
        dlg.select_all_filtered = _select_all_filtered  # type: ignore[attr-defined]
        dlg.clear_selection = _clear_selection  # type: ignore[attr-defined]
        dlg.toggle_selected_row = _toggle_selected_row  # type: ignore[attr-defined]
        dlg.apply_and_close = _apply_and_close  # type: ignore[attr-defined]
        dlg.refresh_view = _render_ledger_tree  # type: ignore[attr-defined]

        btn_bar1 = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_bar1.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 6))
        ctk.CTkButton(btn_bar1, text="Chọn tất cả tệp đã di chuyển", width=195, command=_select_all_moved).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(
            btn_bar1,
            text="Chọn toàn bộ đang lọc",
            width=165,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=_select_all_filtered,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            btn_bar1,
            text="Bỏ chọn tất cả",
            width=125,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=_clear_selection,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            btn_bar1,
            text="Tích chọn / Bỏ chọn dòng",
            width=165,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=_toggle_selected_row,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            btn_bar1,
            text="Xuất downloaded_files_ledger.csv",
            width=220,
            fg_color=PALETTE["success"],
            hover_color="#178250",
            command=_export_ledger_csv,
        ).pack(side="right")

        btn_bar2 = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_bar2.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 10))
        ctk.CTkButton(
            btn_bar2,
            text="Áp dụng chọn lọc & Đóng",
            width=185,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["accent"],
            command=_apply_and_close,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_bar2,
            text="Cập nhật ngay các tệp đã chọn",
            width=215,
            fg_color=PALETTE["accent"],
            hover_color=PALETTE["accent_hover"],
            command=_apply_and_update_now,
        ).pack(side="left")
        ctk.CTkButton(
            btn_bar2,
            text="Đóng",
            width=85,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=dlg.destroy,
        ).pack(side="right")

        _render_ledger_tree()

    def _open_selected_all_attachment_folder(self) -> None:
        att = self._get_selected_all_attachment()
        if not att:
            return
        abs_path = att.get("abs_path") or ""
        if not abs_path or not Path(abs_path).is_file():
            messagebox.showerror(
                "Không tìm thấy tệp",
                f"Không tìm thấy tệp để mở thư mục:\n{att.get('local_relpath') or '(trống)'}",
            )
            return
        norm_path = os.path.normpath(abs_path)
        try:
            subprocess.Popen(["explorer", "/select,", norm_path])
        except OSError as exc:
            messagebox.showerror("Lỗi mở thư mục", f"Không thể mở Explorer:\n{exc}")

    def _copy_selected_all_attachment_path(self) -> None:
        att = self._get_selected_all_attachment()
        if not att:
            return
        path_val = att.get("abs_path") or att.get("local_relpath") or ""
        if not path_val:
            messagebox.showwarning("Cảnh báo", "Tệp đính kèm chưa có đường dẫn hợp lệ.")
            return
        norm_path = os.path.normpath(path_val)
        self.clipboard_clear()
        self.clipboard_append(norm_path)
        self.footer_var.set(f"Đã sao chép đường dẫn: {norm_path}")

    def _jump_to_shared_record(self, target_sub: str, target_uid: str) -> None:
        if not target_sub or not target_uid or is_excluded_subsystem(target_sub):
            return
        self._push_nav_history()
        self._select_nav(target_sub, target_record_uid=target_uid)

    def _show_shared_records_for_grid_item(self) -> None:
        item = self._selected_grid_item
        if not item:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một tài liệu trong lưới 14 nhóm trước.")
            return
        self._open_shared_records_dialog(item)

    def _show_shared_records_for_p1_attachment(self) -> None:
        att = self._get_selected_attachment()
        if not att:
            return
        self._open_shared_records_dialog(att)

    def _show_shared_records_for_all_attachment(self) -> None:
        att = self._get_selected_all_attachment()
        if not att:
            return
        self._open_shared_records_dialog(att)

    def _open_shared_records_dialog(self, item_or_att: Dict[str, Any]) -> None:
        shared_info = self.reader.get_attachment_shared_records(
            att_uid=str(item_or_att.get("att_uid") or ""),
            canonical_uid=str(item_or_att.get("canonical_uid") or ""),
            local_relpath=str(item_or_att.get("local_relpath") or ""),
        )
        records = shared_info.get("records") or []
        if not records:
            messagebox.showinfo("Thông báo", "Chưa tìm thấy bản ghi nào liên kết tới tệp này.")
            return

        dlg = ctk.CTkToplevel(self)
        dlg.title("Các mã / bản ghi dùng chung tệp")
        dlg.geometry("920x460")
        dlg.configure(fg_color=PALETTE["bg"])
        dlg.transient(self)
        dlg.grab_set()
        dlg.grid_columnconfigure(0, weight=1)
        dlg.grid_rowconfigure(1, weight=1)

        canon_rel = shared_info.get("canonical_relpath") or "(Chưa có tệp cục bộ)"
        hdr_lbl = ctk.CTkLabel(
            dlg,
            text=(
                f"Đường dẫn dùng chung: {canon_rel}  |  "
                f"Số bản ghi dùng chung: {shared_info.get('shared_count', len(records))}"
            ),
            text_color=PALETTE["text"],
            font=("Segoe UI", 12, "bold"),
            anchor="w",
        )
        hdr_lbl.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))

        frame = ctk.CTkFrame(dlg, fg_color=PALETTE["card"], corner_radius=8)
        frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        tree = ttk.Treeview(
            frame,
            columns=("sub", "item_code", "doc_no", "title", "status", "filename"),
            show="headings",
            selectmode="browse",
            style="Offline.Treeview",
        )
        for col, text, width in (
            ("sub", "Phân hệ", 170),
            ("item_code", "Mã linh kiện / TL", 140),
            ("doc_no", "Số tài liệu", 130),
            ("title", "Tiêu đề", 230),
            ("status", "Trạng thái", 90),
            ("filename", "Tên tệp", 140),
        ):
            tree.heading(col, text=text)
            tree.column(col, width=width, minwidth=50, anchor="w", stretch=(col == "title"))

        row_map: Dict[str, Dict[str, Any]] = {}
        for idx, rec in enumerate(records):
            iid = f"sh_{idx}"
            row_map[iid] = rec
            tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    rec.get("subsystem_name") or rec.get("subsystem_code") or "",
                    rec.get("item_code") or "",
                    rec.get("doc_no") or "",
                    rec.get("title") or "",
                    rec.get("status") or "",
                    rec.get("original_filename") or "",
                ),
            )
        first_iid = tree.get_children()
        if first_iid:
            tree.selection_set(first_iid[0])

        vsb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        vsb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)

        def _jump_selected() -> None:
            sel = tree.selection()
            if not sel:
                return
            chosen = row_map.get(sel[0])
            if not chosen:
                return
            t_sub = str(chosen.get("subsystem_code") or "")
            t_uid = str(chosen.get("record_uid") or "")
            dlg.destroy()
            self._jump_to_shared_record(t_sub, t_uid)

        tree.bind("<Double-1>", lambda _e: _jump_selected())

        btn_bar = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_bar.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
        ctk.CTkButton(
            btn_bar,
            text="↪ Nhảy tới bản ghi",
            width=155,
            command=_jump_selected,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_bar,
            text="Đóng",
            width=90,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=dlg.destroy,
        ).pack(side="right")

    def _open_all_raw_page(self) -> None:
        if not self._all_current_detail:
            messagebox.showinfo("Thông báo", "Vui lòng chọn một bản ghi trước.")
            return
        raw_abs = self._all_current_detail.get("raw_page_abs_path") or ""
        if not raw_abs or not self._all_current_detail.get("raw_page_exists") or not Path(raw_abs).is_file():
            messagebox.showwarning(
                "Không tìm thấy trang gốc",
                f"Trang HTML gốc chưa được lưu hoặc đường dẫn không hợp lệ:\n{self._all_current_detail.get('raw_page_relpath') or '(trống)'}",
            )
            return
        norm_path = os.path.normpath(raw_abs)
        try:
            os.startfile(norm_path)  # type: ignore[attr-defined]
        except OSError as exc:
            messagebox.showerror("Lỗi mở trang gốc", f"Không thể mở trang gốc:\n{norm_path}\n\nChi tiết: {exc}")

    def _export_filtered_clicked(self) -> None:
        if not self._current_records:
            messagebox.showinfo("Thông báo", "Danh sách đang lọc trống, không có dữ liệu để xuất.")
            return

        default_name = f"part1_filtered_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        chosen = filedialog.asksaveasfilename(
            title="Xuất danh sách đang lọc",
            initialfile=default_name,
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook (*.xlsx)", "*.xlsx"), ("CSV UTF-8 (*.csv)", "*.csv")],
        )
        if not chosen:
            return

        records_snapshot = list(self._current_records)
        reader = self.reader
        self.export_btn.configure(state="disabled")
        self.footer_var.set(f"Đang xuất {len(records_snapshot)} bản ghi ra {chosen}...")

        def _worker() -> None:
            try:
                out_file = reader.export_filtered_records(records_snapshot, chosen)
                if not self._is_closing:
                    self.after(0, lambda: self._on_export_done(out_file, len(records_snapshot), None))
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
                if not self._is_closing:
                    self.after(0, lambda: self._on_export_done(Path(chosen), len(records_snapshot), err_msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_export_done(self, out_file: Path, count: int, error_msg: Optional[str]) -> None:
        if self._is_closing:
            return
        self.export_btn.configure(state="normal")
        if error_msg:
            self.footer_var.set(f"Lỗi xuất file: {error_msg}")
            messagebox.showerror("Lỗi xuất danh sách", f"Không thể xuất dữ liệu:\n{error_msg}")
        else:
            self.footer_var.set(f"Đã xuất {count} bản ghi thành công: {out_file}")
            messagebox.showinfo("Xuất thành công", f"Đã xuất {count} bản ghi ra:\n{out_file}")

    def _export_all_filtered_clicked(self) -> None:
        if not self._all_current_records:
            messagebox.showinfo("Thông báo", "Danh sách đang lọc trống, không có dữ liệu để xuất.")
            return

        default_name = f"parts_filtered_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        chosen = filedialog.asksaveasfilename(
            title="Xuất danh sách đang lọc (Parts 1–10)",
            initialfile=default_name,
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook (*.xlsx)", "*.xlsx"), ("CSV UTF-8 (*.csv)", "*.csv")],
        )
        if not chosen:
            return

        records_snapshot = list(self._all_current_records)
        reader = self.reader
        self.all_export_btn.configure(state="disabled")
        self.footer_var.set(f"Đang xuất {len(records_snapshot)} bản ghi ra {chosen}...")

        def _worker() -> None:
            try:
                out_file = reader.export_filtered_records(records_snapshot, chosen)
                if not self._is_closing:
                    self.after(0, lambda: self._on_all_export_done(out_file, len(records_snapshot), None))
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
                if not self._is_closing:
                    self.after(0, lambda: self._on_all_export_done(Path(chosen), len(records_snapshot), err_msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_all_export_done(self, out_file: Path, count: int, error_msg: Optional[str]) -> None:
        if self._is_closing:
            return
        self.all_export_btn.configure(state="normal")
        if error_msg:
            self.footer_var.set(f"Lỗi xuất file: {error_msg}")
            messagebox.showerror("Lỗi xuất danh sách", f"Không thể xuất dữ liệu:\n{error_msg}")
        else:
            self.footer_var.set(f"Đã xuất {count} bản ghi thành công: {out_file}")
            messagebox.showinfo("Xuất thành công", f"Đã xuất {count} bản ghi ra:\n{out_file}")

    # ------------------------------------------------------------------
    # Incremental Crawler Launcher (Runtime Credentials Only)
    # ------------------------------------------------------------------

    def _open_update_dialog(self) -> None:
        if self._crawler_running:
            messagebox.showinfo("Đang chạy", "Tiến trình cập nhật dữ liệu đang chạy ở nền.")
            return

        base_dir = Path(__file__).resolve().parent
        part1_script = base_dir / "part1_bo234_crawler.py"
        parts_all_script = base_dir / "parts_all_crawler.py"
        target_code = self._update_target_label_to_scope.get(self.update_target_var.get(), "part1")
        target_label = self.update_target_var.get()

        missing_scripts: List[str] = []
        if target_code in ("part1", "all_1_to_10") and not part1_script.is_file():
            missing_scripts.append(part1_script.name)
        if target_code in ("parts2_to_10", "all_1_to_10") and not parts_all_script.is_file():
            missing_scripts.append(parts_all_script.name)
        if missing_scripts:
            messagebox.showwarning(
                "Chưa có crawler",
                f"Chưa tìm thấy tệp: {', '.join(missing_scripts)}.\n"
                "Vui lòng đảm bảo các script crawler nằm cùng thư mục với offline_lookup_app.py.",
            )
            return

        file_mode = self._selected_update_file_mode()
        incremental = bool(self.incremental_var.get()) and file_mode != "force_all"
        if file_mode == "selective" and not self._selected_redownload_uids:
            messagebox.showinfo(
                "Chưa chọn tệp tải bù",
                "Chế độ hiện tại là 'Tải bù theo danh sách chọn lọc' nhưng bạn chưa chọn tệp nào.\n"
                "Hãy mở 'Danh sách tệp đã tải' để chọn các tệp cần tải lại trước.",
            )
            return

        if file_mode == "new_only":
            mode_desc = "Chỉ tải tệp MỚI & cập nhật tình trạng (Bỏ qua tệp đã tải/di chuyển)"
        elif file_mode == "selective":
            mode_desc = f"Tải bù chọn lọc ({len(self._selected_redownload_uids)} tệp được chọn)"
        else:
            mode_desc = "Tải lại toàn bộ tệp (--force-redownload-all)"

        dlg = ctk.CTkToplevel(self)
        dlg.title("Cập nhật dữ liệu Intramart (Runtime Session)")
        dlg.geometry("540x330")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        dlg.configure(fg_color=PALETTE["sidebar"])
        dlg.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            dlg,
            text=(
                f"Phạm vi: {target_label}\n"
                f"Chế độ: {mode_desc}\n"
                f"Thư mục lưu: {self.app_config.storage_dir}\n"
                "(Session chỉ giữ trong RAM, không lưu vào config_local.json)"
            ),
            text_color=PALETTE["muted"],
            justify="left",
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=(14, 10))

        ctk.CTkLabel(dlg, text="User ID:", text_color=PALETTE["text"]).grid(
            row=1, column=0, padx=(16, 8), pady=6, sticky="w"
        )
        uid_var = tk.StringVar(value=os.environ.get("INTRAMART_USER_ID", "bao12953"))
        ctk.CTkEntry(dlg, textvariable=uid_var, fg_color=PALETTE["card"]).grid(
            row=1, column=1, padx=(0, 16), pady=6, sticky="ew"
        )

        ctk.CTkLabel(dlg, text="JSESSIONID:", text_color=PALETTE["text"]).grid(
            row=2, column=0, padx=(16, 8), pady=6, sticky="w"
        )
        jsess_var = tk.StringVar(value="")
        ctk.CTkEntry(dlg, textvariable=jsess_var, show="*", fg_color=PALETTE["card"]).grid(
            row=2, column=1, padx=(0, 16), pady=6, sticky="ew"
        )

        ctk.CTkLabel(dlg, text="Hoặc Cookie đầy đủ:", text_color=PALETTE["text"]).grid(
            row=3, column=0, padx=(16, 8), pady=6, sticky="w"
        )
        cookie_var = tk.StringVar(value="")
        ctk.CTkEntry(dlg, textvariable=cookie_var, show="*", fg_color=PALETTE["card"]).grid(
            row=3, column=1, padx=(0, 16), pady=6, sticky="ew"
        )

        btn_row = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_row.grid(row=4, column=0, columnspan=2, sticky="e", padx=16, pady=(14, 12))

        def _start() -> None:
            jsess = jsess_var.get().strip()
            raw_cookie = cookie_var.get().strip()
            uid = uid_var.get().strip() or "bao12953"
            jsess_var.set("")
            cookie_var.set("")
            if not jsess and not raw_cookie:
                messagebox.showwarning(
                    "Thiếu phiên đăng nhập",
                    "Vui lòng nhập JSESSIONID hoặc Cookie đầy đủ để chạy cập nhật.",
                    parent=dlg,
                )
                return
            dlg.destroy()
            self._launch_update_subprocess(
                target_code=target_code,
                part1_script=part1_script,
                parts_all_script=parts_all_script,
                incremental=incremental,
                update_file_mode=file_mode,
                user_id=uid,
                jsessionid=jsess,
                raw_cookie=raw_cookie,
            )

        ctk.CTkButton(
            btn_row,
            text="Hủy",
            width=90,
            fg_color=PALETTE["card_alt"],
            hover_color=PALETTE["border"],
            command=dlg.destroy,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(btn_row, text="Bắt đầu cập nhật", width=150, command=_start).pack(side="left")

    def _launch_update_subprocess(
        self,
        target_code: str,
        part1_script: Path,
        parts_all_script: Path,
        incremental: bool,
        user_id: str,
        jsessionid: str,
        raw_cookie: str,
        update_file_mode: str = "new_only",
    ) -> None:
        redownload_json_path: Optional[Path] = None
        if update_file_mode == "selective":
            storage_root = Path(self.app_config.storage_dir)
            logs_dir = storage_root / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            redownload_json_path = logs_dir / f"redownload_uids_{os.getpid()}_{int(dt.datetime.now().timestamp())}.json"
            _atomic_write_text(
                redownload_json_path,
                json.dumps(sorted(self._selected_redownload_uids), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        runs_to_execute: List[Tuple[Path, List[str]]] = []
        if target_code in ("part1", "all_1_to_10"):
            runs_to_execute.append(
                (
                    part1_script,
                    build_update_crawler_args(
                        incremental=incremental,
                        storage_dir=self.app_config.storage_dir,
                        delay=self.app_config.crawl_delay_sec,
                        target_scope="part1",
                        update_file_mode=update_file_mode,
                        redownload_uids_file=redownload_json_path,
                    ),
                )
            )
        if target_code in ("parts2_to_10", "all_1_to_10"):
            runs_to_execute.append(
                (
                    parts_all_script,
                    build_update_crawler_args(
                        incremental=incremental,
                        storage_dir=self.app_config.storage_dir,
                        delay=0.2,
                        target_scope="all",
                        update_file_mode=update_file_mode,
                        redownload_uids_file=redownload_json_path,
                    ),
                )
            )

        child_env = os.environ.copy()
        child_env["INTRAMART_USER_ID"] = user_id
        if jsessionid:
            child_env["INTRAMART_JSESSIONID"] = jsessionid
        else:
            child_env.pop("INTRAMART_JSESSIONID", None)
        if raw_cookie:
            child_env["INTRAMART_COOKIE"] = raw_cookie
        else:
            child_env.pop("INTRAMART_COOKIE", None)

        self._crawler_running = True
        self.update_data_btn.configure(state="disabled", text="Đang cập nhật...")
        self.footer_var.set(f"Đang chạy cập nhật ({update_file_mode})...")

        def _worker() -> None:
            rc = 0
            lines_tail: List[str] = []
            try:
                for script_path, cli_args in runs_to_execute:
                    cmd = [sys.executable, str(script_path), *cli_args]
                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(script_path.parent),
                        env=child_env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    if proc.stdout is not None:
                        for line in proc.stdout:
                            clean = line.strip()
                            if clean:
                                lines_tail.append(clean)
                                lines_tail = lines_tail[-5:]
                                if not self._is_closing:
                                    self.after(0, lambda msg=clean: self.footer_var.set(f"Crawler: {msg[:140]}"))
                    rc = proc.wait()
                    if rc != 0:
                        break
            except OSError as exc:
                rc = -1
                lines_tail.append(str(exc))
            finally:
                child_env.pop("INTRAMART_JSESSIONID", None)
                child_env.pop("INTRAMART_COOKIE", None)
                if redownload_json_path is not None and redownload_json_path.exists():
                    try:
                        redownload_json_path.unlink()
                    except OSError:
                        pass

            err_tail = "\n".join(lines_tail)
            if not self._is_closing:
                self.after(0, lambda: self._on_update_subprocess_done(rc, err_tail))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_subprocess_done(self, return_code: int, tail_output: str) -> None:
        self._crawler_running = False
        if self._is_closing:
            return
        self.update_data_btn.configure(state="normal", text="Cập nhật dữ liệu")
        self.reload_catalog_async()
        if return_code == 0:
            self.footer_var.set("Cập nhật dữ liệu hoàn tất.")
            messagebox.showinfo("Hoàn tất", "Đã cập nhật dữ liệu thành công và tải lại danh mục.")
        elif return_code == 3:
            self.footer_var.set("Phiên đăng nhập Intramart hết hạn (exit code 3), đã lưu checkpoint.")
            messagebox.showwarning(
                "Hết phiên đăng nhập",
                "Phiên JSESSIONID/Cookie đã hết hạn. Crawler đã lưu checkpoint an toàn.\n"
                "Vui lòng lấy JSESSIONID mới và chạy cập nhật lại.",
            )
        else:
            self.footer_var.set(f"Crawler kết thúc với mã {return_code}.")
            messagebox.showerror(
                "Lỗi cập nhật",
                f"Crawler kết thúc với mã lỗi {return_code}:\n{tail_output}",
            )

    def _on_close(self) -> None:
        self._is_closing = True
        for after_id in (
            self._search_after_id,
            self._all_search_after_id,
            self._bom_search_after_id,
            self._equip_search_after_id,
        ):
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
        self.destroy()


def main() -> int:
    configure_utf8_stdio()
    app = OfflineLookupApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
