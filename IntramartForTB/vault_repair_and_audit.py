"""100% Offline SQLite & Raw-HTML Vault Repair, Re-Indexer, and Self-Verification Engine.

Repairs all audited data-quality defects in `catalog_index.sqlite` completely offline
using already-crawled `raw_pages/*.html` and structured `extra_json` fallbacks, while
preserving 100% of physical files in `shared_files/` and `canonical_files`.

Designed to run in-process inside `offline_lookup_app.py` (zero PowerShell / zero CMD)
or directly via `python vault_repair_and_audit.py`.
Strictly excludes `Tra cứu biên bản giáo dục`. Zero hardcoded credentials.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import logging
import os
import py_compile
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union
from urllib.parse import unquote, urljoin, urlsplit

from intramart_common import (
    configure_utf8_stdio,
    extract_cross_link_tokens,
    fold_vietnamese_text,
    get_catalog_db_path,
    get_subsystem_dir,
    is_excluded_subsystem,
    list_subsystems,
    load_config,
    normalize_link_key,
)
from part1_bo234_exporter import (
    _NOISE_COL_LINK_RE,
    _NOISE_CROSS_LINK_NORMS,
    _build_search_text_folded,
    _connect_db,
    _derive_record_lifecycle_fields,
    _resolve_under_root,
    atomic_write_text,
    export_part1_outputs,
    filter_clean_cross_link_tokens,
    init_catalog_db,
    upsert_bom_items,
    upsert_equipment_items,
)
from parts_all_exporter import (
    export_all_parts_outputs,
    export_subsystem_outputs,
)

logger = logging.getLogger("vault_repair_and_audit")

ProgressCallback = Callable[[str, float], None]

INTRAMART_IMART_BASE = "http://vdm-intramart/imart/"
_RESULT_NUM_CLEAN_RE = re.compile(r"(?:[\s\}\]\);,]+|^)\bresultNum\s*=\s*\d+.*$", re.IGNORECASE)
_PPAP_FOLDER_ONLY_RE = re.compile(r"/1\.%20THEO%20YEU%20CAU%20PPAP/[^/]+$", re.IGNORECASE)
_HTML_COMMENT_STATUS_RE = re.compile(
    r"<!--(?:(?!-->).)*?(Đang\s+sử\s+dụng|Đang\s+hiệu\s+lực|Đã\s+hủy|Không\s+còn\s+sử\s+dụng|Không\s+sử\s+dụng)(?:(?!-->).)*?-->",
    re.IGNORECASE | re.DOTALL,
)


def _normalize_intramart_share_key(url: str) -> str:
    """Normalize equivalent Intramart virtual-share URLs (`vdm-wts07/A .../` vs `TLCTSX/`) for per-record dedup."""
    raw = unquote(str(url or "").strip()).replace("\\", "/")
    if not raw:
        return ""
    parsed = urlsplit(raw)
    path_low = re.sub(r"/+", "/", parsed.path.strip()).lower()
    m_sub = re.search(r"/(24\.control\s*plan.*)$", path_low, re.IGNORECASE)
    if m_sub:
        return m_sub.group(1).strip("/")
    for marker in ("/tlctsx/", "tai lieu chi thi san xuat/"):
        pos = path_low.find(marker)
        if pos >= 0:
            return path_low[pos + len(marker) :].strip("/")
    return f"{parsed.netloc.lower()}/{path_low.lstrip('/')}"


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_json_loads(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return dict(parsed) if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _emit(cb: Optional[ProgressCallback], message: str, fraction: float) -> None:
    logger.info("[%.0f%%] %s", fraction * 100.0, message)
    if cb is not None:
        try:
            cb(message, max(0.0, min(1.0, float(fraction))))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Fast Read-Only Diagnostic Check (< 50 ms on 30k-row SQLite DB)
# ---------------------------------------------------------------------------


def needs_offline_vault_repair(storage_dir: Union[str, Path]) -> Dict[str, Any]:
    """Fast read-only check returning whether un-repaired defects remain in `catalog_index.sqlite`."""
    root = Path(storage_dir)
    db_path = get_catalog_db_path(root)
    info: Dict[str, Any] = {
        "db_exists": db_path.is_file(),
        "needs_repair": False,
        "null_attachments": 0,
        "empty_rev_attachments": 0,
        "part7_fake_rows": 0,
        "part9_shifted_rows": 0,
        "part10_unmapped_rows": 0,
        "part5_wrong_active_rows": 0,
        "equip_noise_rows": 0,
        "bom_count": 0,
        "bom_html_exists": (root / "01_Bo_2_3_4_Diem" / "raw_pages" / "bom_all.html").is_file(),
        "reasons": [],
    }
    if not info["db_exists"]:
        return info

    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "attachments" not in tables or "catalog_records" not in tables:
            return info

        info["null_attachments"] = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM attachments
                WHERE subsystem_code = 'part3_banve'
                  AND download_status != 'ok'
                  AND (LOWER(source_url) LIKE '%/imart/null%' OR LOWER(original_filename) LIKE 'null%')
                """
            ).fetchone()[0]
        )
        info["empty_rev_attachments"] = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM attachments
                WHERE subsystem_code = 'part3_banve'
                  AND download_status != 'ok'
                  AND (
                      source_url LIKE '%REV .pdf'
                      OR source_url LIKE '%REV%20.pdf'
                      OR original_filename LIKE '%REV .pdf'
                  )
                """
            ).fetchone()[0]
        )
        info["part7_fake_rows"] = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM catalog_records
                WHERE subsystem_code = 'part7_chidaothaotac'
                  AND COALESCE(doc_no, '') = ''
                  AND COALESCE(item_code, '') = ''
                  AND (
                      title LIKE 'part7_chidaothaotac_%'
                      OR LOWER(COALESCE(spec_summary, '')) LIKE '%không tìm thấy%'
                  )
                """
            ).fetchone()[0]
        )
        info["part9_shifted_rows"] = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM catalog_records
                WHERE subsystem_code = 'part9_cpfmea'
                  AND COALESCE(spec_summary, '') LIKE 'Loại SP:%'
                """
            ).fetchone()[0]
        )
        info["part10_unmapped_rows"] = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM catalog_records
                WHERE subsystem_code = 'part10_ppap'
                  AND (COALESCE(spec_summary, '') LIKE 'col_2:%' OR title = 'Xem thư mục')
                """
            ).fetchone()[0]
        )
        rec_cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(catalog_records)").fetchall()
        }
        if "is_active" in rec_cols:
            info["part5_wrong_active_rows"] = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM catalog_records
                    WHERE subsystem_code = 'part5_dieukien'
                      AND is_active = 1
                      AND LOWER(COALESCE(status, '')) LIKE '%không sử dụng%'
                    """
                ).fetchone()[0]
            )
        p6_raw_exists = (get_subsystem_dir(root, "part6_fvdm_fmab") / "raw_pages").is_dir()
        info["part6_missing_status_rows"] = (
            int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM catalog_records
                    WHERE subsystem_code = 'part6_fvdm_fmab'
                      AND COALESCE(TRIM(status), '') = ''
                    """
                ).fetchone()[0]
            )
            if p6_raw_exists
            else 0
        )
        if "bom_items" in tables:
            info["bom_count"] = int(conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0])
        if "equipment_items" in tables:
            info["equip_noise_rows"] = int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM equipment_items
                    WHERE LOWER(COALESCE(quantity, '')) LIKE '%resultnum=%'
                       OR LOWER(COALESCE(note, '')) LIKE '%resultnum=%'
                       OR LOWER(COALESCE(process_code, '')) IN ('mã công đoạn', 'process code', 'processcode')
                    """
                ).fetchone()[0]
            )

        reasons: List[str] = []
        if info["null_attachments"] > 0 or info["empty_rev_attachments"] > 0:
            reasons.append(
                f"Phần 3 còn {info['null_attachments'] + info['empty_rev_attachments']} link rác null/REV rỗng"
            )
        if info["part9_shifted_rows"] > 0:
            reasons.append(f"Phần 9 có {info['part9_shifted_rows']} dòng lệch cột")
        if info["part10_unmapped_rows"] > 0:
            reasons.append(f"Phần 10 có {info['part10_unmapped_rows']} dòng col_2..col_10")
        if info["part5_wrong_active_rows"] > 0:
            reasons.append(f"Phần 5 có {info['part5_wrong_active_rows']} dòng 'Không sử dụng' đang active")
        if info.get("part6_missing_status_rows", 0) > 0:
            reasons.append(f"Phần 6 còn {info['part6_missing_status_rows']} dòng thiếu cột Tình trạng")
        if info["part7_fake_rows"] > 0:
            reasons.append(f"Phần 7 có {info['part7_fake_rows']} dòng rỗng 'Không tìm thấy'")
        if info["bom_html_exists"] and 0 < info["bom_count"] < 73000:
            reasons.append(f"BOM đang thiếu dòng ({info['bom_count']:,} / ~73,195)")
        if info["equip_noise_rows"] > 0:
            reasons.append(f"Thiết bị có {info['equip_noise_rows']} dòng nhiễu header/resultNum")

        info["reasons"] = reasons
        info["needs_repair"] = bool(reasons)
        return info
    except sqlite3.Error:
        return info
    finally:
        if conn is not None:
            conn.close()


# ---------------------------------------------------------------------------
# Snapshot Metrics Collector
# ---------------------------------------------------------------------------


def _collect_db_metrics(conn: sqlite3.Connection, storage_root: Path) -> Dict[str, Any]:
    tables = {
        str(r["name"])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    rec_cols = {
        str(r["name"]) for r in conn.execute("PRAGMA table_info(catalog_records)").fetchall()
    }
    att_cols = {
        str(r["name"]) for r in conn.execute("PRAGMA table_info(attachments)").fetchall()
    }

    total_records = int(conn.execute("SELECT COUNT(*) FROM catalog_records").fetchone()[0])
    canonical_count = (
        int(conn.execute("SELECT COUNT(*) FROM canonical_files").fetchone()[0])
        if "canonical_files" in tables
        else 0
    )
    att_total = int(conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0])
    att_ok = int(
        conn.execute("SELECT COUNT(*) FROM attachments WHERE download_status = 'ok'").fetchone()[0]
    )
    att_failed = int(
        conn.execute("SELECT COUNT(*) FROM attachments WHERE download_status != 'ok'").fetchone()[0]
    )
    null_atts = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM attachments
            WHERE LOWER(source_url) LIKE '%/imart/null%' OR LOWER(original_filename) LIKE 'null%'
            """
        ).fetchone()[0]
    )
    empty_rev_atts = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM attachments
            WHERE download_status != 'ok'
              AND (
                  source_url LIKE '%REV .pdf'
                  OR source_url LIKE '%REV%20.pdf'
                  OR original_filename LIKE '%REV .pdf'
              )
            """
        ).fetchone()[0]
    )
    cross_links_total = (
        int(conn.execute("SELECT COUNT(*) FROM cross_links").fetchone()[0])
        if "cross_links" in tables
        else 0
    )
    bom_total = (
        int(conn.execute("SELECT COUNT(*) FROM bom_items").fetchone()[0])
        if "bom_items" in tables
        else 0
    )
    equip_total = (
        int(conn.execute("SELECT COUNT(*) FROM equipment_items").fetchone()[0])
        if "equipment_items" in tables
        else 0
    )
    equip_noise = (
        int(
            conn.execute(
                """
                SELECT COUNT(*) FROM equipment_items
                WHERE LOWER(COALESCE(quantity, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(note, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(process_code, '')) IN ('mã công đoạn', 'process code', 'processcode')
                """
            ).fetchone()[0]
        )
        if "equipment_items" in tables
        else 0
    )
    p5_wrong_active = (
        int(
            conn.execute(
                """
                SELECT COUNT(*) FROM catalog_records
                WHERE subsystem_code = 'part5_dieukien'
                  AND is_active = 1
                  AND LOWER(COALESCE(status, '')) LIKE '%không sử dụng%'
                """
            ).fetchone()[0]
        )
        if "is_active" in rec_cols
        else 0
    )
    p6_with_status = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM catalog_records
            WHERE subsystem_code = 'part6_fvdm_fmab'
              AND COALESCE(status, '') != ''
            """
        ).fetchone()[0]
    )
    p7_fake = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM catalog_records
            WHERE subsystem_code = 'part7_chidaothaotac'
              AND COALESCE(doc_no, '') = ''
              AND COALESCE(item_code, '') = ''
              AND (
                  title LIKE 'part7_chidaothaotac_%'
                  OR LOWER(COALESCE(spec_summary, '')) LIKE '%không tìm thấy%'
              )
            """
        ).fetchone()[0]
    )
    p9_clean = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM catalog_records
            WHERE subsystem_code = 'part9_cpfmea'
              AND COALESCE(spec_summary, '') NOT LIKE 'Loại SP:%'
            """
        ).fetchone()[0]
    )
    p10_clean = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM catalog_records
            WHERE subsystem_code = 'part10_ppap'
              AND COALESCE(item_code, '') != ''
              AND title != 'Xem thư mục'
            """
        ).fetchone()[0]
    )

    # Deduplicated disk-presence check over canonical_files / unique relpaths
    missing_on_disk = 0
    if "canonical_files" in tables and "canonical_uid" in att_cols:
        rel_rows = conn.execute(
            """
            SELECT DISTINCT COALESCE(NULLIF(a.local_relpath, ''), cf.canonical_relpath, '') AS rel
            FROM attachments a
            LEFT JOIN canonical_files cf ON cf.canonical_uid = a.canonical_uid
            WHERE a.download_status = 'ok'
            """
        ).fetchall()
    else:
        rel_rows = conn.execute(
            "SELECT DISTINCT local_relpath AS rel FROM attachments WHERE download_status = 'ok'"
        ).fetchall()

    for rr in rel_rows:
        rel_val = str(rr["rel"] or "").strip()
        resolved = _resolve_under_root(storage_root, rel_val) if rel_val else None
        if resolved is None or not resolved.is_file():
            missing_on_disk += 1

    per_sub: Dict[str, Dict[str, int]] = {}
    for sub in list_subsystems(include_disabled=True):
        if is_excluded_subsystem(sub.code):
            continue
        r_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM catalog_records WHERE subsystem_code = ?",
                (sub.code,),
            ).fetchone()[0]
        )
        ok_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM attachments WHERE subsystem_code = ? AND download_status = 'ok'",
                (sub.code,),
            ).fetchone()[0]
        )
        fail_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM attachments WHERE subsystem_code = ? AND download_status != 'ok'",
                (sub.code,),
            ).fetchone()[0]
        )
        per_sub[sub.code] = {
            "records": r_cnt,
            "attachments_ok": ok_cnt,
            "attachments_failed": fail_cnt,
        }

    return {
        "total_records": total_records,
        "canonical_files": canonical_count,
        "attachments_total": att_total,
        "attachments_ok": att_ok,
        "attachments_failed": att_failed,
        "null_attachments": null_atts,
        "empty_rev_attachments": empty_rev_atts,
        "missing_unique_files_on_disk": missing_on_disk,
        "cross_links_total": cross_links_total,
        "bom_items": bom_total,
        "equipment_items": equip_total,
        "equipment_noise_rows": equip_noise,
        "part5_wrong_active_rows": p5_wrong_active,
        "part6_rows_with_status": p6_with_status,
        "part7_fake_rows": p7_fake,
        "part9_clean_rows": p9_clean,
        "part10_clean_rows": p10_clean,
        "subsystems": per_sub,
    }


# ---------------------------------------------------------------------------
# Subsystem-Specific Offline HTML & Fallback Repair Helpers
# ---------------------------------------------------------------------------


def _scan_part5_invisible_urls(storage_root: Path) -> Set[str]:
    """Return encoded URLs in Part 5 `raw_pages/*.html` that ONLY appear in invisible empty `<a>   </a>` tags."""
    raw_dir = get_subsystem_dir(storage_root, "part5_dieukien") / "raw_pages"
    if not raw_dir.is_dir():
        return set()
    try:
        from bs4 import BeautifulSoup
        from part1_bo234_crawler import encode_attachment_url
    except ImportError:
        return set()

    visible_urls: Set[str] = set()
    invisible_urls: Set[str] = set()
    for html_file in sorted(raw_dir.glob("*.html")):
        try:
            text = html_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        soup = BeautifulSoup(text, "lxml")
        table = soup.find(id="list_table") or soup.select_one("table.list_table") or soup
        for a_tag in table.find_all("a"):
            href = (a_tag.get("href") or "").strip()
            if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                continue
            enc = encode_attachment_url(urljoin(INTRAMART_IMART_BASE, href))
            if not enc:
                continue
            l_txt = " ".join((a_tag.get_text(" ", strip=True) or "").split())
            l_title = " ".join((a_tag.get("title") or "").split())
            has_img = a_tag.find("img") is not None
            if not l_txt and not l_title and not has_img:
                invisible_urls.add(enc)
            else:
                visible_urls.add(enc)
    return invisible_urls - visible_urls


def _scan_part6_commented_statuses(storage_root: Path) -> Tuple[Dict[Tuple[str, str], str], Dict[str, str]]:
    """Extract commented `Tình trạng` (`Đang sử dụng` / `Đã hủy`) from `06_FVDM_FMAB_Hinh_Mau/raw_pages/*.html`."""
    by_page_stt: Dict[Tuple[str, str], str] = {}
    by_page_doc_rev: Dict[str, str] = {}
    sub_dir = get_subsystem_dir(storage_root, "part6_fvdm_fmab")
    raw_dir = sub_dir / "raw_pages"
    if not raw_dir.is_dir():
        return by_page_stt, by_page_doc_rev
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return by_page_stt, by_page_doc_rev

    for html_file in sorted(raw_dir.glob("*.html")):
        try:
            rel_posix = html_file.resolve().relative_to(storage_root.resolve()).as_posix()
            html_text = html_file.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        soup = BeautifulSoup(html_text, "lxml")
        table = soup.find(id="list_table") or soup.select_one("table.list_table") or soup
        for tr in table.find_all("tr"):
            tds = tr.find_all("td", recursive=False)
            if len(tds) < 4:
                continue
            m = _HTML_COMMENT_STATUS_RE.search(str(tr))
            if not m:
                continue
            stat_val = " ".join(m.group(1).split())
            stt_val = " ".join(tds[0].get_text(" ", strip=True).split())
            doc_val = " ".join(tds[1].get_text(" ", strip=True).split())
            rev_val = " ".join(tds[3].get_text(" ", strip=True).split()) if len(tds) > 3 else ""
            if stt_val:
                by_page_stt[(rel_posix, stt_val)] = stat_val
            if doc_val:
                by_page_doc_rev[f"{rel_posix}|{doc_val}|{rev_val}"] = stat_val
                by_page_doc_rev.setdefault(f"*|{doc_val}|{rev_val}", stat_val)
    return by_page_stt, by_page_doc_rev


def _rebuild_record_cross_links_in_conn(
    conn: sqlite3.Connection,
    subsystem_code: str,
    record_uid: str,
    rec_fields: Dict[str, Any],
    extra_dict: Dict[str, Any],
    extra_json: str,
) -> str:
    """Rebuild `cross_links` for a single `record_uid` and return refreshed `search_text_folded`."""
    token_input: Dict[str, Any] = {
        "item_code": rec_fields.get("item_code") or "",
        "manage_no": rec_fields.get("manage_no") or "",
        "doc_no": rec_fields.get("doc_no") or "",
        "title": rec_fields.get("title") or "",
        "spec_summary": rec_fields.get("spec_summary") or "",
        "extra": extra_dict,
        "extra_json": extra_json,
    }
    clean_tokens = filter_clean_cross_link_tokens(
        extract_cross_link_tokens(token_input),
        extra_obj=extra_dict,
        extra_json=extra_json,
    )
    conn.execute(
        "DELETE FROM cross_links WHERE subsystem_code = ? AND record_uid = ?",
        (subsystem_code, record_uid),
    )
    if clean_tokens:
        conn.executemany(
            """
            INSERT OR IGNORE INTO cross_links (
                subsystem_code, record_uid, link_type, link_key_norm, link_key_raw, target_hint
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (subsystem_code, record_uid, ltype, lnorm, lraw, lhint)
                for ltype, lnorm, lraw, lhint in clean_tokens
            ],
        )
    rec_for_fold = {
        **rec_fields,
        "extra": extra_dict,
    }
    return _build_search_text_folded(rec_for_fold, extra_json, clean_tokens)


def _unshift_part9_from_existing_row(row: sqlite3.Row, extra_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Fallback unshifter reconstructing exact Part 9 fields from existing DB row when raw HTML is absent."""
    cols = extra_dict.get("columns") if isinstance(extra_dict.get("columns"), dict) else {}
    spec_old = str(row["spec_summary"] or "")
    kv_spec: Dict[str, str] = {}
    for part in spec_old.split("|"):
        if ":" in part:
            k, v = part.split(":", 1)
            kv_spec[k.strip()] = v.strip()

    def _clean_dash(v: Any) -> str:
        s = str(v or "").strip()
        return "" if s == "-" else s

    motor_code = _clean_dash(row["item_code"])
    cp_code = _clean_dash(cols.get("CP Code") or kv_spec.get("Loại SP") or cols.get("Chủng loại"))
    customer_val = _clean_dash(cols.get("Tên khách hàng") or kv_spec.get("Bộ") or cols.get("Phân loại bộ"))
    fmea_code = _clean_dash(cols.get("FMEA Code") or kv_spec.get("Pallet") or cols.get("PKG Palet"))
    history_val = _clean_dash(cols.get("History") or kv_spec.get("Carton") or cols.get("PKG Carton"))
    khsx_val = _clean_dash(cols.get("KHSX") or kv_spec.get("Khách hàng") or row["khsx_status"])
    flowchart_val = _clean_dash(cols.get("Flow Chart") or row["department"])
    dfmea_val = _clean_dash(cols.get("D-FMEA") or row["status"])
    if dfmea_val in ("Đang sử dụng", "Đã hủy", "Đang hiệu lực"):
        dfmea_val = _clean_dash(cols.get("D-FMEA"))

    product_type = motor_code.split("-", 1)[0].strip() if "-" in motor_code else motor_code[:7].strip()
    title_parts = [p for p in (motor_code, cp_code or fmea_code, customer_val) if p]
    title = " - ".join(title_parts) if title_parts else (motor_code or cp_code or "CP-FMEA")

    spec_chunks = []
    for lbl, val in (
        ("CP Code", cp_code),
        ("FMEA Code", fmea_code),
        ("Khách hàng", customer_val),
        ("History", history_val),
        ("Flow Chart", flowchart_val),
        ("D-FMEA", dfmea_val),
        ("KHSX", khsx_val),
    ):
        if val:
            spec_chunks.append(f"{lbl}: {val}")

    new_extra = dict(extra_dict)
    new_extra["product_type"] = product_type
    new_extra["customer"] = customer_val
    new_extra["khsx_status"] = khsx_val
    new_extra["flow_chart"] = flowchart_val
    new_extra["d_fmea"] = dfmea_val
    new_extra["history"] = history_val
    new_extra["columns"] = {
        "STT": str(extra_dict.get("stt") or ""),
        "Mã số Motor": motor_code or "-",
        "CP Code": cp_code or "-",
        "FMEA Code": fmea_code or "-",
        "History": history_val or "-",
        "Tên khách hàng": customer_val or "-",
        "Flow Chart": flowchart_val or "-",
        "D-FMEA": dfmea_val or "-",
        "KHSX": khsx_val or "-",
    }

    return {
        "item_code": motor_code,
        "manage_no": cp_code,
        "doc_no": fmea_code or cp_code,
        "title": title,
        "spec_summary": " | ".join(spec_chunks),
        "department": "",
        "status": "Đang sử dụng",
        "issue_date": str(row["issue_date"] or ""),
        "khsx_status": khsx_val,
        "extra": new_extra,
    }


def _unmap_part10_from_existing_row(row: sqlite3.Row, extra_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Fallback mapper reconstructing exact Part 10 (`PPAP`) fields from `col_2..col_10` in `extra_json`."""
    cols = extra_dict.get("columns") if isinstance(extra_dict.get("columns"), dict) else {}
    if not cols and row["spec_summary"]:
        cols = {}
        for part in str(row["spec_summary"]).split("|"):
            if ":" in part:
                k, v = part.split(":", 1)
                cols[k.strip()] = v.strip()

    def _c(*keys: str) -> str:
        for k in keys:
            val = str(cols.get(k) or "").strip()
            if val and val != "-":
                return val
        return ""

    ss_code = _c("Mã số S/S", "col_2")
    prod_type = _c("Chủng loại", "col_3")
    req_vnm = _c("Mã số yêu cầu soạn thảo từ VNM hoặc DGM", "col_4")
    req_init = _c("Mã số yêu cầu soạn thảo ban đầu", "col_5")
    customer = _c("Tên khách hàng", "col_6")
    req_content = _c("Nội dung yêu cầu", "col_7")
    req_ver = _c("Phiên bản yêu cầu", "col_8")
    due_date = _c("Kỳ hạn soạn thảo", "col_9")
    done_date = _c("Ngày gửi file hoàn tất", "col_10")

    doc_no = req_vnm or req_init
    manage_no = req_init
    issue_date = done_date or due_date
    title_parts = [p for p in (ss_code, doc_no or manage_no, req_content, customer) if p]
    title = " - ".join(title_parts) if title_parts else (doc_no or ss_code or "PPAP")

    clean_cols = {
        "Mã số S/S": ss_code or "-",
        "Chủng loại": prod_type or "-",
        "Mã số yêu cầu soạn thảo từ VNM hoặc DGM": req_vnm or "-",
        "Mã số yêu cầu soạn thảo ban đầu": req_init or "-",
        "Tên khách hàng": customer or "-",
        "Nội dung yêu cầu": req_content or "-",
        "Phiên bản yêu cầu": req_ver or "-",
        "Kỳ hạn soạn thảo": due_date or "-",
        "Ngày gửi file hoàn tất": done_date or "-",
    }
    spec_summary = " | ".join(f"{k}: {v}" for k, v in clean_cols.items() if v)
    new_extra = dict(extra_dict)
    new_extra["columns"] = clean_cols
    if prod_type:
        new_extra["product_type"] = prod_type
    if customer:
        new_extra["customer"] = customer

    return {
        "item_code": ss_code,
        "manage_no": manage_no,
        "doc_no": doc_no,
        "title": title,
        "spec_summary": spec_summary,
        "department": "",
        "status": "Đang sử dụng",
        "issue_date": issue_date,
        "khsx_status": "",
        "extra": new_extra,
    }


def _deduplicate_part9_mirror_attachments(conn: sqlite3.Connection) -> int:
    """Remove duplicate mirror attachment rows on the same Part 9 `record_uid` (preserving `'ok'` rows)."""
    rows = conn.execute(
        """
        SELECT att_uid, record_uid, canonical_uid, local_relpath, source_url, download_status
        FROM attachments
        WHERE subsystem_code = 'part9_cpfmea'
        ORDER BY
            record_uid ASC,
            CASE WHEN download_status = 'ok' THEN 0 ELSE 1 END ASC,
            CASE WHEN COALESCE(local_relpath, '') != '' THEN 0 ELSE 1 END ASC,
            CASE WHEN LOWER(COALESCE(source_url, '')) LIKE 'https://192.168.40.23/tlctsx/%' THEN 0 ELSE 1 END ASC,
            att_uid ASC
        """
    ).fetchall()

    seen_canon_per_rec: Set[Tuple[str, str]] = set()
    seen_share_per_rec: Set[Tuple[str, str]] = set()
    to_delete: List[Tuple[str]] = []

    for r in rows:
        rec_u = str(r["record_uid"] or "")
        att_u = str(r["att_uid"] or "")
        cuid = str(r["canonical_uid"] or "").strip()
        s_url = str(r["source_url"] or "").strip()
        share_k = _normalize_intramart_share_key(s_url)

        dup = False
        if cuid:
            if (rec_u, cuid) in seen_canon_per_rec:
                dup = True
            else:
                seen_canon_per_rec.add((rec_u, cuid))
        if not dup and share_k:
            if (rec_u, share_k) in seen_share_per_rec:
                dup = True
            else:
                seen_share_per_rec.add((rec_u, share_k))
        if dup:
            to_delete.append((att_u,))

    if to_delete:
        conn.executemany("DELETE FROM attachments WHERE att_uid = ?", to_delete)
    return len(to_delete)


# ---------------------------------------------------------------------------
# Main Offline Vault Repair & Self-Verification Pipeline
# ---------------------------------------------------------------------------


def self_verify_vault_and_compile(
    storage_dir: Union[str, Path],
    workspace_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Run in-process `py_compile` syntax checks and post-repair SQLite verification assertions."""
    ws_root = Path(workspace_dir) if workspace_dir is not None else Path(__file__).resolve().parent
    py_targets = [
        "intramart_common.py",
        "part1_bo234_crawler.py",
        "part1_bo234_exporter.py",
        "parts_all_crawler.py",
        "parts_all_exporter.py",
        "vault_repair_and_audit.py",
        "offline_lookup_app.py",
    ]
    compile_results: Dict[str, str] = {}
    compile_ok = True
    for fname in py_targets:
        fpath = ws_root / fname
        if not fpath.is_file():
            continue
        try:
            py_compile.compile(str(fpath), doraise=True)
            compile_results[fname] = "ok"
        except py_compile.PyCompileError as exc:
            compile_results[fname] = f"ERROR: {exc}"
            compile_ok = False

    storage_root = Path(storage_dir)
    db_path = get_catalog_db_path(storage_root)
    db_metrics: Dict[str, Any] = {}
    bom_sample_checks: List[Dict[str, Any]] = []
    if db_path.is_file():
        with contextlib.closing(_connect_db(db_path)) as conn:
            db_metrics = _collect_db_metrics(conn, storage_root)
            # Sample check: active Part 3 drawings with files beat cancelled revisions
            sample_codes = ("98-BZU", "98-CJB", "98-CK8", "98-EL5", "98-FAQ", "FC-140RE-01A")
            for sc in sample_codes:
                norm_sc = re.sub(r"[^A-Z0-9]+", "", sc.upper())
                hit = conn.execute(
                    """
                    SELECT r.record_uid, r.doc_no, r.is_active, r.doc_status,
                           COALESCE(a.local_relpath, '') AS rel,
                           COALESCE(a.download_status, '') AS dl
                    FROM catalog_records r
                    LEFT JOIN attachments a ON a.record_uid = r.record_uid
                    WHERE r.subsystem_code = 'part3_banve'
                      AND REPLACE(REPLACE(UPPER(COALESCE(r.doc_no, '')), '-', ''), ' ', '') LIKE ?
                    ORDER BY
                      CASE WHEN a.download_status = 'ok' THEN 0 ELSE 1 END ASC,
                      COALESCE(r.is_active, 0) DESC,
                      r.doc_no ASC
                    LIMIT 1
                    """,
                    (f"{norm_sc}%",),
                ).fetchone()
                if hit is not None:
                    bom_sample_checks.append(
                        {
                            "code": sc,
                            "picked_doc_no": str(hit["doc_no"] or ""),
                            "is_active": int(hit["is_active"] or 0),
                            "download_status": str(hit["dl"] or ""),
                            "local_relpath": str(hit["rel"] or ""),
                        }
                    )

    checks_passed = (
        compile_ok
        and db_metrics.get("null_attachments", 0) == 0
        and db_metrics.get("empty_rev_attachments", 0) == 0
        and db_metrics.get("missing_unique_files_on_disk", 0) == 0
        and db_metrics.get("part7_fake_rows", 0) == 0
        and db_metrics.get("part5_wrong_active_rows", 0) == 0
        and db_metrics.get("equipment_noise_rows", 0) == 0
    )

    return {
        "verified_at": _utc_now_iso(),
        "all_checks_passed": checks_passed,
        "compile_ok": compile_ok,
        "compile_results": compile_results,
        "db_metrics": db_metrics,
        "part3_priority_samples": bom_sample_checks,
    }


def repair_offline_vault(
    storage_dir: Optional[Union[str, Path]] = None,
    progress_cb: Optional[ProgressCallback] = None,
    export_reports: bool = True,
    workspace_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Execute full Phase A offline SQLite + raw-HTML repair safely with pre-repair backup & verification."""
    cfg = load_config()
    storage_root = (Path(storage_dir) if storage_dir is not None else Path(cfg.read_dir)).resolve()
    db_path = get_catalog_db_path(storage_root)
    if not db_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy cơ sở dữ liệu tại: {db_path}")

    _emit(progress_cb, "Đang kiểm tra trạng thái kho dữ liệu và tạo bản sao lưu an toàn...", 0.04)
    init_catalog_db(storage_root)

    pre_backup = storage_root / "catalog_index.sqlite.pre_repair.bak"
    rolling_backup = storage_root / "catalog_index.sqlite.last_repair.bak"
    backup_target = pre_backup if not pre_backup.exists() else rolling_backup

    with contextlib.closing(_connect_db(db_path)) as src_conn:
        before_metrics = _collect_db_metrics(src_conn, storage_root)
        with contextlib.closing(sqlite3.connect(str(backup_target))) as bak_conn:
            src_conn.backup(bak_conn)

    actions: Dict[str, int] = {}
    now_iso = _utc_now_iso()

    _emit(progress_cb, "Đang quét raw_pages HTML của Phần 5 & Phần 6 để lọc thẻ ẩn và khôi phục Tình trạng...", 0.12)
    part5_invisible_urls = _scan_part5_invisible_urls(storage_root)
    part6_by_stt, part6_by_doc_rev = _scan_part6_commented_statuses(storage_root)

    # Pre-parse Part 9 & Part 10 raw HTML pages outside the write transaction for minimal DB lock time
    _emit(progress_cb, "Đang phân tích lại raw_pages HTML của Phần 9 (CP-FMEA) & Phần 10 (PPAP)...", 0.22)
    part9_parsed_by_page: Dict[str, List[Dict[str, Any]]] = {}
    part10_parsed_by_page: Dict[str, List[Dict[str, Any]]] = {}
    try:
        from parts_all_crawler import _parse_part9_cpfmea_page, parse_subsystem_search_page

        p9_raw_dir = get_subsystem_dir(storage_root, "part9_cpfmea") / "raw_pages"
        if p9_raw_dir.is_dir():
            for hf in sorted(p9_raw_dir.glob("*.html")):
                try:
                    rel_p = hf.resolve().relative_to(storage_root).as_posix()
                    parsed = _parse_part9_cpfmea_page(hf.read_text(encoding="utf-8", errors="replace"))
                    if parsed.get("records"):
                        part9_parsed_by_page[rel_p] = parsed["records"]
                except (OSError, ValueError):
                    continue

        p10_raw_dir = get_subsystem_dir(storage_root, "part10_ppap") / "raw_pages"
        if p10_raw_dir.is_dir():
            for hf in sorted(p10_raw_dir.glob("*.html")):
                try:
                    rel_p = hf.resolve().relative_to(storage_root).as_posix()
                    parsed = parse_subsystem_search_page(
                        "part10_ppap", hf.read_text(encoding="utf-8", errors="replace")
                    )
                    if parsed.get("records"):
                        part10_parsed_by_page[rel_p] = parsed["records"]
                except (OSError, ValueError):
                    continue
    except ImportError:
        pass

    # Pre-parse BOM & Equipment raw HTML pages if available
    _emit(progress_cb, "Đang đọc bom_all.html và trang Thiết bị gốc từ ổ đĩa...", 0.34)
    p1_raw_dir = get_subsystem_dir(storage_root, "part1_bo234") / "raw_pages"
    parsed_bom_items: List[Dict[str, Any]] = []
    parsed_equip_items: List[Dict[str, Any]] = []
    try:
        from part1_bo234_crawler import parse_bom_page, parse_equipment_page

        bom_html_path = p1_raw_dir / "bom_all.html"
        if bom_html_path.is_file():
            try:
                parsed_bom_items = parse_bom_page(bom_html_path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                parsed_bom_items = []

        if p1_raw_dir.is_dir():
            equip_html_files = sorted(p1_raw_dir.glob("equip*.html"))
            for ef in equip_html_files:
                try:
                    eq_res = parse_equipment_page(ef.read_text(encoding="utf-8", errors="replace"))
                    parsed_equip_items.extend(eq_res.get("items") or [])
                except OSError:
                    continue
    except ImportError:
        pass

    _emit(progress_cb, "Đang cập nhật chuẩn hóa SQLite trong transaction an toàn...", 0.48)
    with contextlib.closing(_connect_db(db_path)) as conn:
        with conn:
            # 1. Clean bogus/phantom failed attachments (NEVER touches download_status='ok')
            cur_p3_null = conn.execute(
                """
                DELETE FROM attachments
                WHERE subsystem_code = 'part3_banve'
                  AND download_status != 'ok'
                  AND (
                      LOWER(source_url) LIKE '%/imart/null%'
                      OR LOWER(source_url) LIKE 'null%'
                      OR LOWER(original_filename) LIKE 'null%'
                  )
                """
            )
            actions["part3_deleted_null_attachments"] = max(0, cur_p3_null.rowcount)

            cur_p3_rev = conn.execute(
                """
                DELETE FROM attachments
                WHERE subsystem_code = 'part3_banve'
                  AND download_status != 'ok'
                  AND (
                      source_url LIKE '%REV .pdf'
                      OR source_url LIKE '%REV%20.pdf'
                      OR original_filename LIKE '%REV .pdf'
                  )
                """
            )
            actions["part3_deleted_empty_rev_attachments"] = max(0, cur_p3_rev.rowcount)

            cur_p4_imart1 = conn.execute(
                """
                DELETE FROM attachments
                WHERE download_status != 'ok'
                  AND (
                      LOWER(RTRIM(source_url, '/')) LIKE '%/imart/1'
                      OR original_filename IN ('1', 'BC OK')
                      OR LOWER(source_url) LIKE '%/.pdf'
                  )
                """
            )
            actions["deleted_imart1_or_empty_pdf_attachments"] = max(0, cur_p4_imart1.rowcount)

            p5_deleted = 0
            if part5_invisible_urls:
                inv_list = sorted(part5_invisible_urls)
                for start in range(0, len(inv_list), 400):
                    chunk = inv_list[start : start + 400]
                    ph = ",".join("?" for _ in chunk)
                    c5 = conn.execute(
                        f"""
                        DELETE FROM attachments
                        WHERE subsystem_code = 'part5_dieukien'
                          AND download_status != 'ok'
                          AND source_url IN ({ph})
                        """,
                        chunk,
                    )
                    p5_deleted += max(0, c5.rowcount)
            c5_xem = conn.execute(
                """
                DELETE FROM attachments
                WHERE subsystem_code = 'part5_dieukien'
                  AND download_status != 'ok'
                  AND original_filename = 'Xem PDF'
                """
            )
            p5_deleted += max(0, c5_xem.rowcount)
            actions["part5_deleted_invisible_attachments"] = p5_deleted

            actions["part9_deduped_mirror_attachments"] = _deduplicate_part9_mirror_attachments(conn)

            # Clarify IIS 404.3 MIME restriction on .msg / .lnk & drop empty folder link when popup files exist
            c10_mime = conn.execute(
                """
                UPDATE attachments
                SET error_message = 'IIS chặn tải định dạng .msg/.lnk (HTTP 404.3 MIME restriction)'
                WHERE download_status != 'ok'
                  AND (
                      LOWER(COALESCE(file_ext, '')) IN ('.msg', '.lnk')
                      OR LOWER(COALESCE(original_filename, '')) LIKE '%.msg'
                      OR LOWER(COALESCE(original_filename, '')) LIKE '%.lnk'
                  )
                """
            )
            actions["tagged_mime_blocked_msg_lnk"] = max(0, c10_mime.rowcount)

            p10_folder_rows = conn.execute(
                """
                SELECT a.att_uid, a.source_url
                FROM attachments a
                WHERE a.subsystem_code = 'part10_ppap'
                  AND a.download_status != 'ok'
                  AND COALESCE(a.file_ext, '') = ''
                  AND EXISTS (
                      SELECT 1 FROM attachments ok_a
                      WHERE ok_a.record_uid = a.record_uid AND ok_a.download_status = 'ok'
                  )
                """
            ).fetchall()
            p10_folder_del = [
                (str(r["att_uid"]),)
                for r in p10_folder_rows
                if _PPAP_FOLDER_ONLY_RE.search(str(r["source_url"] or ""))
            ]
            if p10_folder_del:
                conn.executemany("DELETE FROM attachments WHERE att_uid = ?", p10_folder_del)
            actions["part10_deleted_redundant_folder_links"] = len(p10_folder_del)

            # 2. Fix Part 5 `Không sử dụng` lifecycle (`is_active = 0`)
            p5_rows = conn.execute(
                """
                SELECT record_uid, status, extra_json, khsx_status
                FROM catalog_records
                WHERE subsystem_code = 'part5_dieukien'
                """
            ).fetchall()
            p5_updates = []
            for rr in p5_rows:
                ia, ks, ds = _derive_record_lifecycle_fields(
                    status=str(rr["status"] or ""),
                    extra_json=str(rr["extra_json"] or ""),
                    explicit_khsx=str(rr["khsx_status"] or ""),
                )
                p5_updates.append((ia, ks, ds, str(rr["record_uid"])))
            if p5_updates:
                conn.executemany(
                    """
                    UPDATE catalog_records
                    SET is_active = ?, khsx_status = ?, doc_status = ?
                    WHERE record_uid = ?
                    """,
                    p5_updates,
                )
            actions["part5_lifecycle_recomputed"] = len(p5_updates)

            # 3. Restore Part 6 HTML-commented `Tình trạng` & purge orphan `title='Xem PDF'` split fragments
            c6_frag = conn.execute(
                """
                DELETE FROM catalog_records
                WHERE subsystem_code = 'part6_fvdm_fmab'
                  AND COALESCE(doc_no, '') = ''
                  AND COALESCE(item_code, '') = ''
                  AND title = 'Xem PDF'
                  AND NOT EXISTS (
                      SELECT 1 FROM attachments a
                      WHERE a.record_uid = catalog_records.record_uid AND a.download_status = 'ok'
                  )
                """
            )
            actions["part6_deleted_malformed_fragments"] = max(0, c6_frag.rowcount)

            p6_rows = conn.execute(
                """
                SELECT record_uid, doc_no, status, extra_json, raw_page_relpath, khsx_status
                FROM catalog_records
                WHERE subsystem_code = 'part6_fvdm_fmab'
                """
            ).fetchall()
            p6_updated = 0
            for rr in p6_rows:
                rec_u = str(rr["record_uid"])
                cur_stat = str(rr["status"] or "").strip()
                extra_d = _safe_json_loads(rr["extra_json"])
                raw_rel = str(rr["raw_page_relpath"] or "").strip().replace("\\", "/")
                stt_v = str(extra_d.get("stt") or "").strip()
                cols_d = extra_d.get("columns") if isinstance(extra_d.get("columns"), dict) else {}
                rev_v = str(cols_d.get("REV") or "").strip()
                doc_v = str(rr["doc_no"] or "").strip()

                recovered = cur_stat
                if not recovered:
                    recovered = (
                        (part6_by_stt.get((raw_rel, stt_v)) if raw_rel else None)
                        or (part6_by_doc_rev.get(f"{raw_rel}|{doc_v}|{rev_v}") if raw_rel else None)
                        or part6_by_doc_rev.get(f"*|{doc_v}|{rev_v}")
                        or ""
                    )
                if recovered and recovered != cur_stat:
                    if isinstance(extra_d.get("columns"), dict):
                        extra_d["columns"]["Tình trạng"] = recovered
                    new_extra_json = json.dumps(extra_d, ensure_ascii=False, sort_keys=True)
                    ia, ks, ds = _derive_record_lifecycle_fields(
                        status=recovered,
                        extra_obj=extra_d,
                        explicit_khsx=str(rr["khsx_status"] or ""),
                    )
                    conn.execute(
                        """
                        UPDATE catalog_records
                        SET status = ?, is_active = ?, doc_status = ?, extra_json = ?
                        WHERE record_uid = ?
                        """,
                        (recovered, ia, ds, new_extra_json, rec_u),
                    )
                    p6_updated += 1
            actions["part6_restored_commented_status"] = p6_updated

            # 4. Delete 2 fake Part 7 `"Không tìm thấy"` rows & normalize `status='-'`
            fake_p7 = conn.execute(
                """
                SELECT record_uid FROM catalog_records
                WHERE subsystem_code = 'part7_chidaothaotac'
                  AND COALESCE(doc_no, '') = ''
                  AND COALESCE(item_code, '') = ''
                  AND (
                      title LIKE 'part7_chidaothaotac_%'
                      OR LOWER(COALESCE(spec_summary, '')) LIKE '%không tìm thấy%'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM attachments a WHERE a.record_uid = catalog_records.record_uid
                  )
                """
            ).fetchall()
            for fr in fake_p7:
                conn.execute("DELETE FROM cross_links WHERE record_uid = ?", (fr["record_uid"],))
                conn.execute("DELETE FROM catalog_records WHERE record_uid = ?", (fr["record_uid"],))
            actions["part7_deleted_fake_rows"] = len(fake_p7)

            p7_rows = conn.execute(
                """
                SELECT record_uid, status, extra_json, raw_page_relpath
                FROM catalog_records
                WHERE subsystem_code = 'part7_chidaothaotac'
                """
            ).fetchall()
            p7_stat_updates = []
            for rr in p7_rows:
                st_cur = str(rr["status"] or "").strip()
                extra_d = _safe_json_loads(rr["extra_json"])
                scope_v = str(extra_d.get("scope") or "").strip().lower()
                raw_rel = str(rr["raw_page_relpath"] or "").lower()
                is_canc = scope_v == "cancelled" or "cancelled" in raw_rel
                if st_cur in ("", "-"):
                    st_new = "Đã hủy" if is_canc else "Đang hiệu lực"
                else:
                    st_new = st_cur
                ia = 0 if is_canc or "huy" in fold_vietnamese_text(st_new) else 1
                ds = "Đã hủy" if ia == 0 else "Đang sử dụng"
                p7_stat_updates.append((st_new, ia, ds, str(rr["record_uid"])))
            if p7_stat_updates:
                conn.executemany(
                    """
                    UPDATE catalog_records
                    SET status = ?, is_active = ?, doc_status = ?
                    WHERE record_uid = ?
                    """,
                    p7_stat_updates,
                )
            actions["part7_status_normalized"] = len(p7_stat_updates)

            # 5. Re-map Part 9 (`587` rows) in-place preserving `record_uid` & attachments
            p9_db_rows = conn.execute(
                "SELECT * FROM catalog_records WHERE subsystem_code = 'part9_cpfmea' ORDER BY raw_page_relpath, record_uid"
            ).fetchall()
            p9_used_html: Set[Tuple[str, int]] = set()
            p9_updated_cnt = 0
            for rr in p9_db_rows:
                rec_u = str(rr["record_uid"])
                raw_rel = str(rr["raw_page_relpath"] or "").strip()
                extra_old = _safe_json_loads(rr["extra_json"])
                old_doc_ids = [str(x) for x in (extra_old.get("detail_doc_ids") or []) if x]
                old_item = str(rr["item_code"] or "").strip()
                old_title = str(rr["title"] or "")

                matched_parsed: Optional[Dict[str, Any]] = None
                cands = part9_parsed_by_page.get(raw_rel) or []
                for idx_c, cand in enumerate(cands):
                    if (raw_rel, idx_c) in p9_used_html:
                        continue
                    c_ids = [str(x) for x in (cand.get("detail_doc_ids") or []) if x]
                    if old_doc_ids and c_ids and set(old_doc_ids) == set(c_ids):
                        matched_parsed = cand
                        p9_used_html.add((raw_rel, idx_c))
                        break
                if matched_parsed is None:
                    for idx_c, cand in enumerate(cands):
                        if (raw_rel, idx_c) in p9_used_html:
                            continue
                        c_item = str(cand.get("item_code") or "").strip()
                        c_cp = str(cand.get("manage_no") or "").strip()
                        if c_item == old_item and (not c_cp or c_cp in old_title):
                            matched_parsed = cand
                            p9_used_html.add((raw_rel, idx_c))
                            break

                if matched_parsed is not None:
                    upd = {
                        "item_code": str(matched_parsed.get("item_code") or ""),
                        "manage_no": str(matched_parsed.get("manage_no") or ""),
                        "doc_no": str(matched_parsed.get("doc_no") or ""),
                        "title": str(matched_parsed.get("title") or ""),
                        "spec_summary": str(matched_parsed.get("spec_summary") or ""),
                        "department": "",
                        "status": str(matched_parsed.get("status") or "Đang sử dụng"),
                        "issue_date": str(rr["issue_date"] or ""),
                        "khsx_status": str(matched_parsed.get("khsx_status") or ""),
                        "extra": dict(matched_parsed.get("extra") or {}),
                    }
                else:
                    upd = _unshift_part9_from_existing_row(rr, extra_old)

                new_extra_json = json.dumps(upd["extra"], ensure_ascii=False, sort_keys=True)
                ia, ks, ds = _derive_record_lifecycle_fields(
                    status=upd["status"],
                    extra_obj=upd["extra"],
                    explicit_khsx=upd["khsx_status"],
                )
                folded_search = _rebuild_record_cross_links_in_conn(
                    conn, "part9_cpfmea", rec_u, upd, upd["extra"], new_extra_json
                )
                conn.execute(
                    """
                    UPDATE catalog_records
                    SET item_code = ?, manage_no = ?, doc_no = ?, title = ?, spec_summary = ?,
                        department = ?, status = ?, khsx_status = ?, is_active = ?, doc_status = ?,
                        extra_json = ?, search_text_folded = ?
                    WHERE record_uid = ?
                    """,
                    (
                        upd["item_code"],
                        upd["manage_no"],
                        upd["doc_no"],
                        upd["title"],
                        upd["spec_summary"],
                        upd["department"],
                        upd["status"],
                        ks,
                        ia,
                        ds,
                        new_extra_json,
                        folded_search,
                        rec_u,
                    ),
                )
                p9_updated_cnt += 1
            actions["part9_repaired_records"] = p9_updated_cnt

            # 6. Re-map Part 10 (`563` rows) in-place preserving `record_uid` & attachments
            p10_db_rows = conn.execute(
                "SELECT * FROM catalog_records WHERE subsystem_code = 'part10_ppap' ORDER BY raw_page_relpath, record_uid"
            ).fetchall()
            p10_used_html: Set[Tuple[str, int]] = set()
            p10_updated_cnt = 0
            for rr in p10_db_rows:
                rec_u = str(rr["record_uid"])
                raw_rel = str(rr["raw_page_relpath"] or "").strip()
                extra_old = _safe_json_loads(rr["extra_json"])
                old_stt = str(extra_old.get("stt") or "").strip()
                old_ids = [str(x) for x in (extra_old.get("detail_doc_ids") or []) if x]

                matched_parsed = None
                cands = part10_parsed_by_page.get(raw_rel) or []
                for idx_c, cand in enumerate(cands):
                    if (raw_rel, idx_c) in p10_used_html:
                        continue
                    c_extra = cand.get("extra") if isinstance(cand.get("extra"), dict) else {}
                    c_stt = str(c_extra.get("stt") or "").strip()
                    c_ids = [str(x) for x in (cand.get("detail_doc_ids") or []) if x]
                    if (old_stt and c_stt == old_stt) or (old_ids and c_ids and set(old_ids) == set(c_ids)):
                        matched_parsed = cand
                        p10_used_html.add((raw_rel, idx_c))
                        break

                if matched_parsed is not None:
                    c_extra = dict(matched_parsed.get("extra") or {})
                    if old_ids and "detail_doc_ids" not in c_extra:
                        c_extra["detail_doc_ids"] = old_ids
                    upd = {
                        "item_code": str(matched_parsed.get("item_code") or ""),
                        "manage_no": str(matched_parsed.get("manage_no") or ""),
                        "doc_no": str(matched_parsed.get("doc_no") or ""),
                        "title": str(matched_parsed.get("title") or ""),
                        "spec_summary": str(matched_parsed.get("spec_summary") or ""),
                        "department": str(matched_parsed.get("department") or ""),
                        "status": str(matched_parsed.get("status") or "") or "Đang sử dụng",
                        "issue_date": str(matched_parsed.get("issue_date") or ""),
                        "khsx_status": "",
                        "extra": c_extra,
                    }
                else:
                    upd = _unmap_part10_from_existing_row(rr, extra_old)

                new_extra_json = json.dumps(upd["extra"], ensure_ascii=False, sort_keys=True)
                ia, ks, ds = _derive_record_lifecycle_fields(
                    status=upd["status"],
                    extra_obj=upd["extra"],
                )
                folded_search = _rebuild_record_cross_links_in_conn(
                    conn, "part10_ppap", rec_u, upd, upd["extra"], new_extra_json
                )
                conn.execute(
                    """
                    UPDATE catalog_records
                    SET item_code = ?, manage_no = ?, doc_no = ?, title = ?, spec_summary = ?,
                        department = ?, status = ?, issue_date = ?, is_active = ?, doc_status = ?,
                        extra_json = ?, search_text_folded = ?
                    WHERE record_uid = ?
                    """,
                    (
                        upd["item_code"],
                        upd["manage_no"],
                        upd["doc_no"],
                        upd["title"],
                        upd["spec_summary"],
                        upd["department"],
                        upd["status"],
                        upd["issue_date"],
                        ia,
                        ds,
                        new_extra_json,
                        folded_search,
                        rec_u,
                    ),
                )
                p10_updated_cnt += 1
            actions["part10_repaired_records"] = p10_updated_cnt

            # 7. Enrich Part 3 `Code bản vẽ chung` motor passcodes into `cross_links` & purge global noise tokens
            noise_list = sorted(_NOISE_CROSS_LINK_NORMS)
            ph_noise = ",".join("?" for _ in noise_list)
            c_noise = conn.execute(
                f"""
                DELETE FROM cross_links
                WHERE UPPER(link_key_norm) IN ({ph_noise})
                   OR LENGTH(TRIM(COALESCE(link_key_norm, ''))) < 2
                   OR UPPER(link_key_norm) GLOB 'COL-[0-9]*'
                """,
                noise_list,
            )
            actions["deleted_noise_cross_links"] = max(0, c_noise.rowcount)

            p3_shared_rows = conn.execute(
                """
                SELECT record_uid, extra_json
                FROM catalog_records
                WHERE subsystem_code = 'part3_banve'
                  AND extra_json LIKE '%Code bản vẽ chung%'
                """
            ).fetchall()
            p3_shared_links: List[Tuple[str, str, str, str, str, str]] = []
            for rr in p3_shared_rows:
                rec_u = str(rr["record_uid"])
                ex_d = _safe_json_loads(rr["extra_json"])
                cols_d = ex_d.get("columns") if isinstance(ex_d.get("columns"), dict) else {}
                for ck, cv in cols_d.items():
                    if "code ban ve chung" in fold_vietnamese_text(str(ck)) and cv:
                        for piece in re.split(r"[,;/\s]+", str(cv)):
                            cand = piece.strip()
                            if not cand or cand == "-":
                                continue
                            norm_c = normalize_link_key(cand)
                            if (
                                len(norm_c) >= 5
                                and any(ch.isdigit() for ch in norm_c)
                                and norm_c not in _NOISE_CROSS_LINK_NORMS
                                and not _NOISE_COL_LINK_RE.match(norm_c)
                            ):
                                p3_shared_links.append(
                                    ("part3_banve", rec_u, "shared_drawing_code", norm_c, cand, "part1_bo234")
                                )
            if p3_shared_links:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO cross_links (
                        subsystem_code, record_uid, link_type, link_key_norm, link_key_raw, target_hint
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    p3_shared_links,
                )
            actions["part3_added_shared_motor_links"] = len(p3_shared_links)

            # 8. Sanitize Equipment items in-place (and reload if full raw pages present)
            c_eq_hdr = conn.execute(
                """
                DELETE FROM equipment_items
                WHERE LOWER(TRIM(COALESCE(process_code, ''))) IN ('mã công đoạn', 'ma cong doan', 'process code', 'processcode')
                   OR LOWER(TRIM(COALESCE(equip_id, ''))) IN ('stt', 'no', 'no.')
                """
            )
            actions["equipment_deleted_header_rows"] = max(0, c_eq_hdr.rowcount)

            dirty_eq = conn.execute(
                """
                SELECT equip_uid, equip_id, process_code, process_name, device_name, device_code, note, quantity
                FROM equipment_items
                WHERE LOWER(COALESCE(quantity, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(note, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(device_code, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(device_name, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(process_name, '')) LIKE '%resultnum=%'
                   OR LOWER(COALESCE(process_code, '')) LIKE '%resultnum=%'
                """
            ).fetchall()
            eq_clean_updates = []
            for er in dirty_eq:
                pc = _RESULT_NUM_CLEAN_RE.sub("", str(er["process_code"] or "")).strip(" },];")
                pn = _RESULT_NUM_CLEAN_RE.sub("", str(er["process_name"] or "")).strip(" },];")
                dn = _RESULT_NUM_CLEAN_RE.sub("", str(er["device_name"] or "")).strip(" },];")
                dc = _RESULT_NUM_CLEAN_RE.sub("", str(er["device_code"] or "")).strip(" },];")
                nt = _RESULT_NUM_CLEAN_RE.sub("", str(er["note"] or "")).strip(" },];")
                qt = _RESULT_NUM_CLEAN_RE.sub("", str(er["quantity"] or "")).strip(" },];")
                pc_n = normalize_link_key(pc)
                dc_n = normalize_link_key(dc)
                folded_eq = fold_vietnamese_text(
                    " ".join(x for x in (str(er["equip_id"] or ""), pc, pc_n, pn, dn, dc, dc_n, nt, qt) if x)
                )
                eq_clean_updates.append((pc, pc_n, pn, dn, dc, dc_n, nt, qt, folded_eq, now_iso, str(er["equip_uid"])))
            if eq_clean_updates:
                conn.executemany(
                    """
                    UPDATE equipment_items
                    SET process_code = ?, process_code_norm = ?, process_name = ?,
                        device_name = ?, device_code = ?, device_code_norm = ?,
                        note = ?, quantity = ?, search_text_folded = ?, updated_at = ?
                    WHERE equip_uid = ?
                    """,
                    eq_clean_updates,
                )
            actions["equipment_cleaned_resultnum_rows"] = len(eq_clean_updates)

    # 9. Reload full `73,195` BOM rows from `bom_all.html` using updated collision-free `upsert_bom_items`
    if parsed_bom_items and len(parsed_bom_items) >= before_metrics.get("bom_items", 0):
        _emit(
            progress_cb,
            f"Đang nạp lại đầy đủ {len(parsed_bom_items):,} dòng BOM từ bom_all.html...",
            0.66,
        )
        with contextlib.closing(_connect_db(db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM bom_items WHERE subsystem_code = 'part1_bo234'")
        inserted_bom = upsert_bom_items(storage_root, parsed_bom_items, subsystem_code="part1_bo234")
        actions["bom_reloaded_rows"] = inserted_bom
    else:
        actions["bom_reloaded_rows"] = 0

    if parsed_equip_items and len(parsed_equip_items) >= before_metrics.get("equipment_items", 0) - 2:
        _emit(
            progress_cb,
            f"Đang đồng bộ {len(parsed_equip_items):,} dòng Thiết bị sạch từ raw_pages...",
            0.72,
        )
        with contextlib.closing(_connect_db(db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM equipment_items WHERE subsystem_code = 'part1_bo234'")
        inserted_eq = upsert_equipment_items(storage_root, parsed_equip_items, subsystem_code="part1_bo234")
        actions["equipment_reloaded_rows"] = inserted_eq

    # Verify zero canonical files were lost
    with contextlib.closing(_connect_db(db_path)) as conn:
        after_metrics = _collect_db_metrics(conn, storage_root)
    if after_metrics["canonical_files"] != before_metrics["canonical_files"]:
        raise RuntimeError(
            f"Bất biến canonical_files thay đổi bất thường: trước={before_metrics['canonical_files']}, "
            f"sau={after_metrics['canonical_files']}"
        )

    export_errors: List[str] = []
    if export_reports:
        _emit(progress_cb, "Đang xuất lại các báo cáo Excel/CSV đối chiếu...", 0.80)
        try:
            export_part1_outputs(storage_root)
        except Exception as exc:
            export_errors.append(f"part1_bo234: {exc}")

        for sub_code in (
            "part3_banve",
            "part4_ngoaile",
            "part5_dieukien",
            "part6_fvdm_fmab",
            "part7_chidaothaotac",
            "part9_cpfmea",
            "part10_ppap",
        ):
            try:
                export_subsystem_outputs(storage_root, sub_code)
            except Exception as exc:
                export_errors.append(f"{sub_code}: {exc}")

        _emit(progress_cb, "Đang xuất bảng tổng hợp toàn bộ 10 phân hệ (all_parts_summary)...", 0.90)
        try:
            export_all_parts_outputs(storage_root)
        except Exception as exc:
            export_errors.append(f"all_parts: {exc}")

    _emit(progress_cb, "Đang chạy tự kiểm chứng (py_compile + kiểm toán SQLite)...", 0.96)
    verification = self_verify_vault_and_compile(storage_root, workspace_dir=workspace_dir)

    report: Dict[str, Any] = {
        "repaired_at": _utc_now_iso(),
        "storage_dir": str(storage_root),
        "backup_path": str(backup_target),
        "before": before_metrics,
        "after": after_metrics,
        "actions": actions,
        "export_warnings": export_errors,
        "verification": verification,
    }

    exports_all_dir = storage_root / "exports_all"
    exports_all_dir.mkdir(parents=True, exist_ok=True)
    report_json_path = exports_all_dir / "repair_audit_report.json"
    report_md_path = exports_all_dir / "repair_audit_report.md"
    atomic_write_text(report_json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(report_md_path, format_repair_report_markdown(report))

    _emit(progress_cb, "Hoàn tất chuẩn hóa & kiểm toán kho dữ liệu 100% Offline!", 1.0)
    return report


def format_repair_report_markdown(report: Dict[str, Any]) -> str:
    """Render a clear Vietnamese summary report comparing Before vs After metrics."""
    b = report.get("before") or {}
    a = report.get("after") or {}
    act = report.get("actions") or {}
    ver = report.get("verification") or {}
    warn_list = report.get("export_warnings") or []

    lines = [
        "# Biên Bản Chuẩn Hóa & Kiểm Toán Kho Dữ Liệu Offline",
        "",
        f"- **Thời điểm thực hiện:** `{report.get('repaired_at', '')}`",
        f"- **Thư mục kho dữ liệu:** `{report.get('storage_dir', '')}`",
        f"- **Bản sao lưu DB an toàn:** `{report.get('backup_path', '')}`",
        f"- **Kết quả tự kiểm chứng (`py_compile` + SQLite):** **{'ĐẠT 100% (PASS)' if ver.get('all_checks_passed') else 'CẦN KIỂM TRA'}**",
        "",
        "## 1. So sánh Chỉ số Trước & Sau Chuẩn Hóa",
        "",
        "| Chỉ số kiểm toán | Trước khi sửa | Sau khi sửa |",
        "| :--- | ---: | ---: |",
        f"| Tệp vật lý duy nhất (`canonical_files` / `shared_files/`) | {b.get('canonical_files', 0):,} | **{a.get('canonical_files', 0):,}** |",
        f"| Tệp thiếu trên đĩa (`missing_unique_files_on_disk`) | {b.get('missing_unique_files_on_disk', 0):,} | **{a.get('missing_unique_files_on_disk', 0):,}** |",
        f"| Tổng bản ghi (`catalog_records`) | {b.get('total_records', 0):,} | **{a.get('total_records', 0):,}** |",
        f"| Liên kết rác `null*` ở Phần 3 (`null_attachments`) | {b.get('null_attachments', 0):,} | **{a.get('null_attachments', 0):,}** |",
        f"| Liên kết placeholder `REV .pdf` rỗng ở Phần 3 | {b.get('empty_rev_attachments', 0):,} | **{a.get('empty_rev_attachments', 0):,}** |",
        f"| Tổng đính kèm lỗi (`attachments_failed`) | {b.get('attachments_failed', 0):,} | **{a.get('attachments_failed', 0):,}** |",
        f"| Dòng BOM (`bom_items`) | {b.get('bom_items', 0):,} | **{a.get('bom_items', 0):,}** |",
        f"| Dòng Thiết bị (`equipment_items`) | {b.get('equipment_items', 0):,} | **{a.get('equipment_items', 0):,}** |",
        f"| Nhiễu Thiết bị (header lặp / `resultNum=`) | {b.get('equipment_noise_rows', 0):,} | **{a.get('equipment_noise_rows', 0):,}** |",
        f"| Phần 5 `'Không sử dụng'` bị gắn nhầm `is_active=1` | {b.get('part5_wrong_active_rows', 0):,} | **{a.get('part5_wrong_active_rows', 0):,}** |",
        f"| Phần 6 có đầy đủ cột `Tình trạng` | {b.get('part6_rows_with_status', 0):,} | **{a.get('part6_rows_with_status', 0):,}** |",
        f"| Phần 7 dòng giả `'Không tìm thấy'` | {b.get('part7_fake_rows', 0):,} | **{a.get('part7_fake_rows', 0):,}** |",
        f"| Phần 9 (`CP - FMEA`) chuẩn cột | {b.get('part9_clean_rows', 0):,} | **{a.get('part9_clean_rows', 0):,}** |",
        f"| Phần 10 (`PPAP`) chuẩn `Mã số S/S` & tiêu đề | {b.get('part10_clean_rows', 0):,} | **{a.get('part10_clean_rows', 0):,}** |",
        f"| Liên kết chéo sạch (`cross_links`) | {b.get('cross_links_total', 0):,} | **{a.get('cross_links_total', 0):,}** |",
        "",
        "## 2. Chi tiết Tác vụ Đã Thực thi",
        "",
    ]
    for k, v in act.items():
        lines.append(f"- `{k}`: **{v:,}**" if isinstance(v, int) else f"- `{k}`: `{v}`")

    if warn_list:
        lines.append("")
        lines.append("## 3. Lưu ý Khi Ghi Xuất File Excel/CSV (Đang mở bởi Excel)")
        for w in warn_list:
            lines.append(f"- {w}")

    return "\n".join(lines) + "\n"


def _build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Chuẩn hóa & kiểm toán kho dữ liệu Intramart 100% Offline (không xóa file vật lý)."
    )
    parser.add_argument(
        "--storage-dir",
        default=None,
        help="Đường dẫn thư mục kho dữ liệu (mặc định đọc từ config_local.json).",
    )
    parser.add_argument(
        "--skip-exports",
        action="store_true",
        help="Chỉ sửa SQLite và chạy kiểm chứng, bỏ qua bước ghi lại file Excel/CSV.",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Chỉ kiểm tra nhanh xem DB có cần chuẩn hóa không (chế độ chỉ đọc).",
    )
    parser.add_argument(
        "--auto-if-needed",
        action="store_true",
        help="Tự động kiểm tra (<50ms) và chỉ chạy chuẩn hóa khi phát hiện DB còn lỗi chưa sửa.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_stdio()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    args = _build_cli().parse_args(argv)
    cfg = load_config()
    target_dir = Path(args.storage_dir) if args.storage_dir else Path(cfg.read_dir)

    if args.check_only:
        diag = needs_offline_vault_repair(target_dir)
        print(json.dumps(diag, ensure_ascii=False, indent=2))
        return 0

    if args.auto_if_needed:
        diag = needs_offline_vault_repair(target_dir)
        if not diag.get("needs_repair"):
            return 0
        logger.info("Phát hiện kho dữ liệu cần chuẩn hóa Offline (%s) — đang tự động sửa...", "; ".join(diag.get("reasons") or []))

    report = repair_offline_vault(
        storage_dir=target_dir,
        export_reports=not args.skip_exports,
    )
    print(format_repair_report_markdown(report))
    return 0 if report.get("verification", {}).get("all_checks_passed") else 1


if __name__ == "__main__":
    sys.exit(main())
