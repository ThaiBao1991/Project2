"""Sequential, resumable multi-subsystem crawler for Intramart Parts 2..10.

Covers `part2_cpline` through `part10_ppap`, sharing `catalog_index.sqlite` and global
cross-part URL deduplication (`os.link` NTFS hardlink with `shutil.copy2` fallback) with Part 1.
Strictly excludes `Tra cứu biên bản giáo dục`. Zero hardcoded secrets.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import os
import posixpath
import re
import sys
import time
import warnings
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from urllib.parse import unquote, urljoin, urlsplit

import requests
import urllib3
from bs4 import BeautifulSoup
from urllib3.exceptions import InsecureRequestWarning

from intramart_common import (
    SHARED_FILES_DIRNAME,
    DiskSpaceInfo,
    build_intramart_session,
    configure_utf8_stdio,
    enable_http10_compat,
    ensure_safe_target_path,
    estimate_download_bytes,
    fold_vietnamese_text,
    get_subsystem,
    is_excluded_subsystem,
    is_session_expired_response,
    load_config,
    report_system_disk_space,
    safe_record_folder_name,
)
from part1_bo234_crawler import (
    LEGACY_POPUP_PATTERN,
    CrawlState,
    _STRONG_INTRAMART_LOGIN_MARKERS,
    _atomic_hardlink_or_copy,
    _commit_tmp_to_canonical_vault,
    _load_redownload_uid_set,
    _normalize_update_file_mode,
    _seed_canonical_vault_indexes,
    _seed_ever_downloaded_urls,
    _shared_tmp_dir,
    count_excel_export_rows,
    encode_attachment_url,
    load_crawl_state,
    parse_search_page,
    save_crawl_state,
)
from part1_bo234_exporter import (
    _connect_db,
    _resolve_under_root,
    _sha256_file,
    atomic_write_text,
    init_catalog_db,
    make_attachment_uid,
    mark_missing_records_inactive,
    upsert_records,
)
from parts_all_exporter import (
    ensure_subsystem_workspace,
    export_all_parts_outputs,
    export_subsystem_outputs,
    resolve_part_codes,
)

# ---------------------------------------------------------------------------
# Constants & Registry (`PART_SPECS` for Parts 2..10)
# ---------------------------------------------------------------------------

MIN_DELAY_SECONDS = 0.2
DEFAULT_DELAY_SECONDS = 0.2
MAX_DIR_DEPTH = 2

INTRAMART_IMART_BASE = "http://vdm-intramart/imart/"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DISK_INSUFFICIENT = 2
EXIT_SESSION_EXPIRED = 3

_INTRAMART_ATTACHMENT_LOGIN_MARKERS: Tuple[str, ...] = tuple(_STRONG_INTRAMART_LOGIN_MARKERS) + (
    "session has timed out",
    "the login session has timed out",
    "login session has timed out",
)

logger = logging.getLogger("parts_all_crawler")

_PAGER_ROW_COUNT_RE = re.compile(
    r"\(\s*([\d,\.]+)\s*(?:dòng|dong|rows?|items?|records?|kết quả|ket qua)\s*\)",
    re.IGNORECASE,
)
_PAGE_RATIO_RE = re.compile(r"(?:trang|page)\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)
_VIEW_DETAIL_RE = re.compile(r"viewDetail\s*\(\s*['\"]?([A-Za-z0-9_\-]+)['\"]?\s*\)", re.IGNORECASE)
_WINDOW_OPEN_URL_RE = re.compile(
    r"(?:window\.open|location\.href\s*=)\s*\(?\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)

PART_SPECS: Dict[str, Dict[str, Any]] = {
    "part2_cpline": {
        "id": 2,
        "code": "part2_cpline",
        "table_pattern": "gridtable1",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5312",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5314",
        "baseline_count": 27,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5312&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDocStatus": "",
                    "cboStandardizationStatus": "",
                },
            }
        ],
    },
    "part3_banve": {
        "id": 3,
        "code": "part3_banve",
        "table_pattern": "list_table",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5302",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5305",
        "baseline_count": 9976,
        "scopes": [
            {
                "scope": "active",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5302&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDrawingTypeId": "",
                    "isSearch": "1",
                },
            },
            {
                "scope": "cancelled",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5304&isSearch=2",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDrawingTypeId": "",
                },
            },
        ],
    },
    "part4_ngoaile": {
        "id": 4,
        "code": "part4_ngoaile",
        "table_pattern": "list_table",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5200",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5206",
        "baseline_count": 2724,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5200&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboPlaceOfDirective": "",
                    "cboDocType": "",
                    "cboDirectiveType": "",
                    "cboDocStatus": "",
                    "cboStandardizationStatus": "",
                    "cboPeriodWarning": "",
                },
            }
        ],
    },
    "part5_dieukien": {
        "id": 5,
        "code": "part5_dieukien",
        "table_pattern": "list_table",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5220",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5223",
        "baseline_count": 2254,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5220&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboStatus": "",
                },
            }
        ],
    },
    "part6_fvdm_fmab": {
        "id": 6,
        "code": "part6_fvdm_fmab",
        "table_pattern": "list_table_merged2",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5240",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5243",
        "baseline_count": 6892,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5240&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDocType": "",
                    "cboStatus": "",
                },
            }
        ],
    },
    "part7_chidaothaotac": {
        "id": 7,
        "code": "part7_chidaothaotac",
        "table_pattern": "list_table",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5320",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5325",
        "baseline_count": 2709,
        "scopes": [
            {
                "scope": "active",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5320&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDocStatus": "1",
                    "cboStandardizeStatus": "0",
                },
            },
            {
                "scope": "cancelled",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5320&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDocStatus": "2",
                    "cboStandardizeStatus": "0",
                },
            },
        ],
    },
    "part8_thuyetminhkt": {
        "id": 8,
        "code": "part8_thuyetminhkt",
        "table_pattern": "list_table_merged2",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5330",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5333",
        "baseline_count": 1767,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5330&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDocType": "",
                    "cboDocStatus": "",
                    "cboStandardizeStatus": "0",
                },
            }
        ],
    },
    "part9_cpfmea": {
        "id": 9,
        "code": "part9_cpfmea",
        "table_pattern": "tblList_paired",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5501",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5504",
        "detail_url_template": "http://vdm-intramart/imart/DOCServlet?action=140&docId={doc_id}&mode=view",
        "baseline_count": 587,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5501&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboDocType": "-1",
                    "cboStatus": "",
                },
            }
        ],
    },
    "part10_ppap": {
        "id": 10,
        "code": "part10_ppap",
        "table_pattern": "list_table",
        "landing_url": "http://vdm-intramart/imart/DOCServlet?action=5401",
        "excel_url": "http://vdm-intramart/imart/DOCServlet?action=5404",
        "detail_url_template": "http://vdm-intramart/imart/DOCServlet?action=150&docId={doc_id}&mode=view",
        "baseline_count": 563,
        "scopes": [
            {
                "scope": "default",
                "search_url": "http://vdm-intramart/imart/DOCServlet?action=5401&isSearch=1",
                "base_payload": {
                    "cboLanguage": "en",
                    "cboRequestVersion": "",
                    "cboRecognitionFileStatus": "",
                    "cboStatus": "",
                    "cboLanguageList": "",
                },
            }
        ],
    },
}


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


def _parse_int_clean(text: Any) -> Optional[int]:
    digits = re.sub(r"[^\d]", "", str(text or ""))
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _is_ip_fileserver(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower() == "192.168.40.23"


def _is_intramart_host(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower() == "vdm-intramart"


def _extract_pagination(soup: BeautifulSoup) -> Tuple[int, Optional[int], Optional[int]]:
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

    return current_page, total_pages, expected_count


def _derive_filename_from_url(abs_url: str, title: str, index: int) -> str:
    url_tail = unquote(urlsplit(abs_url).path.rstrip("/").rsplit("/", 1)[-1]).strip()
    url_ext = Path(url_tail).suffix if url_tail else ""
    title_clean = _clean_text(title)
    title_ext = Path(title_clean).suffix if title_clean else ""

    # Avoid treating servlet endpoint names like DOCServlet / UploadServlet as filename
    if url_tail and url_ext and "servlet" not in url_tail.lower():
        return url_tail
    if title_clean:
        if title_ext:
            return title_clean
        return f"{title_clean}{url_ext}" if url_ext else title_clean
    if url_tail and "servlet" not in url_tail.lower():
        return url_tail
    return f"attachment_{index}"


def build_subsystem_search_payload(
    subsystem_code: str,
    scope: str = "default",
    page_number: int = 1,
    cbo_language: str = "en",
    **overrides: Any,
) -> Tuple[str, Dict[str, str]]:
    """Build `(search_url, form_payload)` for any subsystem in Parts 2..10."""
    sub = get_subsystem(subsystem_code)
    if sub.code not in PART_SPECS:
        raise ValueError(f"Subsystem {subsystem_code!r} is not in PART_SPECS (Parts 2..10)")
    if int(page_number) < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number!r}")

    spec = PART_SPECS[sub.code]
    scope_entry: Optional[Dict[str, Any]] = None
    for sc in spec["scopes"]:
        if sc["scope"] == scope:
            scope_entry = sc
            break
    if scope_entry is None:
        available = [sc["scope"] for sc in spec["scopes"]]
        raise ValueError(f"Unknown scope {scope!r} for {sub.code}; expected {available}")

    payload = {k: str(v) for k, v in scope_entry["base_payload"].items()}
    payload["cboLanguage"] = str(cbo_language or "en")
    payload["edtPageNumber"] = str(int(page_number))
    for k, v in overrides.items():
        payload[str(k)] = "" if v is None else str(v)
    return str(scope_entry["search_url"]), payload


# ---------------------------------------------------------------------------
# Table & HTML Parsers (Parts 2..10)
# ---------------------------------------------------------------------------


def _is_pager_tr(tr: Any) -> bool:
    """Return True if `tr` is an Intramart pager/summary footer row rather than header or data."""
    if tr.select_one(
        "#spanTotalPage, #spanTotalRow, input[name='edtPageNumber'], select[name='cboPageNumber']"
    ):
        return True
    cells = tr.find_all(["th", "td"], recursive=False)
    if len(cells) <= 2:
        txt = _clean_text(tr.get_text(" ", strip=True))
        if re.search(r"/\s*\d+\s*\(\s*\d+\s*d[òo]ng\s*\)", txt, re.I):
            return True
    return False


def _cell_has_list_title(cell: Any) -> bool:
    return any("list_title" in c.lower() for c in (cell.get("class") or []))


def _is_list_title_tr(tr: Any) -> bool:
    if _is_pager_tr(tr):
        return False
    if any("list_title" in c.lower() for c in (tr.get("class") or [])):
        return True
    cells = tr.find_all(["th", "td"], recursive=False)
    return bool(cells) and all(_cell_has_list_title(c) for c in cells)


def _is_header_tr(tr: Any) -> bool:
    if _is_pager_tr(tr):
        return False
    tr_classes = [c.lower() for c in (tr.get("class") or [])]
    if any("list_data" in c for c in tr_classes):
        return False
    if tr.find("th", recursive=False):
        return True
    if _is_list_title_tr(tr):
        return True
    cells = tr.find_all(["th", "td"], recursive=False)
    if not cells:
        return False
    if len(cells) == 1 and cells[0].find("table"):
        return False
    first_folded = fold_vietnamese_text(_clean_text(cells[0].get_text(" ", strip=True)))
    second_folded = (
        fold_vietnamese_text(_clean_text(cells[1].get_text(" ", strip=True)))
        if len(cells) > 1
        else ""
    )
    if first_folded in ("stt", "no", "no.", "chi tiet", "ma so"):
        return True
    if second_folded in ("chi tiet", "ma so"):
        return True
    non_empty = [c for c in cells if _clean_text(c.get_text(" ", strip=True))]
    if len(cells) >= 2 and non_empty and all(
        (c.find("b") or c.find("strong"))
        and _clean_text(c.get_text(" ", strip=True))
        == _clean_text(" ".join(tag.get_text(" ", strip=True) for tag in c.find_all(["b", "strong"])))
        for c in non_empty
    ):
        return True
    return False


def _resolve_table_headers_and_rows(
    table: Any,
) -> Tuple[List[str], List[Any]]:
    """Resolve 1-row or 2-row merged (`rowspan`/`colspan`) headers and return `(headers, data_trs)`."""
    all_trs = table.find_all("tr")
    if not all_trs:
        return [], []

    thead = table.find("thead")
    header_trs: List[Any] = []
    if thead is not None:
        header_trs = thead.find_all("tr")
    if not header_trs:
        start_idx = 0
        while start_idx < len(all_trs):
            cand_cells = all_trs[start_idx].find_all(["th", "td"], recursive=False)
            if len(cand_cells) == 1 and cand_cells[0].find("table"):
                start_idx += 1
                continue
            break
        if start_idx < len(all_trs) and _is_header_tr(all_trs[start_idx]):
            first_tr = all_trs[start_idx]
            first_cells = first_tr.find_all(["th", "td"], recursive=False)
            needed_rows = (
                max((_parse_int_clean(c.get("rowspan")) or 1) for c in first_cells)
                if first_cells
                else 1
            )
            header_trs.append(first_tr)
            for tr in all_trs[start_idx + 1 :]:
                if _is_pager_tr(tr):
                    break
                tr_classes = [c.lower() for c in (tr.get("class") or [])]
                if any("list_data" in c for c in tr_classes):
                    break
                if len(header_trs) < needed_rows:
                    header_trs.append(tr)
                elif tr.find("th", recursive=False) or _is_list_title_tr(tr):
                    header_trs.append(tr)
                else:
                    break

    header_ids = {id(tr) for tr in header_trs}
    data_trs: List[Any] = []
    for tr in all_trs:
        if id(tr) in header_ids:
            continue
        if _is_pager_tr(tr):
            continue
        tds = tr.find_all("td", recursive=False)
        if not tds:
            continue
        if len(tds) == 1 and tds[0].find("table"):
            continue
        if _is_list_title_tr(tr):
            continue
        first_folded = fold_vietnamese_text(_clean_text(tds[0].get_text(" ", strip=True)))
        if first_folded in ("stt", "no", "no."):
            continue
        data_trs.append(tr)

    if not header_trs:
        return [], data_trs

    # Build 2D grid resolving rowspan & colspan
    grid: Dict[Tuple[int, int], str] = {}
    max_cols = 0
    for r_idx, tr in enumerate(header_trs):
        c_idx = 0
        for cell in tr.find_all(["th", "td"], recursive=False):
            while (r_idx, c_idx) in grid:
                c_idx += 1
            rs = max(1, _parse_int_clean(cell.get("rowspan")) or 1)
            cs = max(1, _parse_int_clean(cell.get("colspan")) or 1)
            txt = _clean_text(cell.get_text(" ", strip=True))
            for dr in range(rs):
                for dc in range(cs):
                    grid[(r_idx + dr, c_idx + dc)] = txt
            c_idx += cs
            if c_idx > max_cols:
                max_cols = c_idx

    num_header_rows = len(header_trs)
    headers: List[str] = []
    for c in range(max_cols):
        parts: List[str] = []
        for r in range(num_header_rows):
            val = grid.get((r, c), "")
            if val and val not in parts:
                parts.append(val)
        headers.append(" - ".join(parts) if parts else f"col_{c}")

    return headers, data_trs


_EMPTY_REV_PDF_RE = re.compile(r"(?:^|[\s/%])REV\s*\.[A-Za-z0-9]{2,5}$", re.IGNORECASE)
_HTML_COMMENT_STATUS_RE = re.compile(
    r"<!--(?:(?!-->).)*?(Đang\s+sử\s+dụng|Đang\s+hiệu\s+lực|Đã\s+hủy|Không\s+còn\s+sử\s+dụng|Không\s+sử\s+dụng)(?:(?!-->).)*?-->",
    re.IGNORECASE | re.DOTALL,
)
_EMPTY_TABLE_NOTICE_MARKERS: Tuple[str, ...] = (
    "khong tim thay du lieu",
    "khong tim thay",
    "khong co du lieu",
    "no data found",
    "no record found",
)


def _normalize_intramart_share_key(url: str) -> str:
    """Normalize equivalent Intramart virtual-share URLs (`vdm-wts07/A .../` vs `TLCTSX/`) for per-record dedup."""
    raw = unquote(str(url or "").strip()).replace("\\", "/")
    if not raw:
        return ""
    parsed = urlsplit(raw)
    path_low = re.sub(r"/+", "/", parsed.path.strip()).lower()
    # Both `/vdm-wts07/a 生産指示書類-tai lieu chi thi san xuat/<subpath>` and `/tlctsx/<subpath>` map to the same share root
    m_sub = re.search(r"/(24\.control\s*plan.*)$", path_low, re.IGNORECASE)
    if m_sub:
        return m_sub.group(1).strip("/")
    for marker in ("/tlctsx/", "tai lieu chi thi san xuat/"):
        pos = path_low.find(marker)
        if pos >= 0:
            return path_low[pos + len(marker) :].strip("/")
    return f"{parsed.netloc.lower()}/{path_low.lstrip('/')}"


def _is_bogus_intramart_href(
    raw_href: str,
    abs_url: str = "",
    link_text: str = "",
    link_title: str = "",
    has_img: bool = False,
) -> bool:
    """Return True for broken JSP `null*` links, blank `REV .pdf` placeholders, `/imart/1`, and invisible empty `<a>` tags."""
    href = (raw_href or "").strip()
    if not href or href.startswith("#") or href.lower().startswith("javascript:"):
        return True

    href_unq = unquote(href).strip()
    href_low = href_unq.lower()
    abs_unq = unquote(abs_url or "").strip()
    abs_low = abs_unq.lower()

    # 1. JSP null-concatenation bug (`href="null<Code> REV .pdf"` -> `/imart/null...`)
    if href_low.startswith("null") or "/imart/null" in href_low or "/imart/null" in abs_low:
        return True

    # 2. Empty filename `/.pdf` or broken `/imart/1` placeholder
    if href_low.endswith("/.pdf") or abs_low.endswith("/.pdf"):
        return True
    if href_unq in ("1", "/imart/1") or abs_low.rstrip("/").endswith("/imart/1"):
        return True

    # 3. Blank revision placeholder (`... REV .pdf` or `-` cell pointing to `CHO CONG NHAN/* REV .pdf`)
    if _EMPTY_REV_PDF_RE.search(href_unq) or _EMPTY_REV_PDF_RE.search(abs_unq):
        return True
    if link_text.strip() == "-" and "cho cong nhan" in fold_vietnamese_text(abs_unq or href_unq):
        if re.search(r"\brev\s*\.[a-z0-9]+$", abs_unq or href_unq, re.IGNORECASE):
            return True

    # 4. Completely invisible `<a>   </a>` tag (no visible text, no title, no icon/image)
    if not link_text.strip() and not link_title.strip() and not has_img:
        return True

    return False


def _extract_row_links_and_details(
    tr: Any, subsystem_code: str, row_label: str = ""
) -> Tuple[List[Dict[str, Any]], List[str]]:
    attachments: List[Dict[str, Any]] = []
    detail_doc_ids: List[str] = []
    seen_urls: set[str] = set()
    seen_share_keys: set[str] = set()

    def _scan_js_for_detail_or_url(js_str: str, title_hint: str = "") -> None:
        if not js_str:
            return
        for m in _VIEW_DETAIL_RE.finditer(js_str):
            did = m.group(1).strip()
            if did and did not in detail_doc_ids:
                detail_doc_ids.append(did)
        for m in _WINDOW_OPEN_URL_RE.finditer(js_str):
            win_raw = m.group(1).strip()
            if win_raw and not win_raw.startswith("#") and not win_raw.lower().startswith("javascript:"):
                abs_u = urljoin(INTRAMART_IMART_BASE, win_raw)
                if _is_bogus_intramart_href(win_raw, abs_u, link_text=title_hint or "open", has_img=True):
                    continue
                enc_u = encode_attachment_url(abs_u)
                share_k = _normalize_intramart_share_key(enc_u) if subsystem_code == "part9_cpfmea" else ""
                if (
                    enc_u
                    and enc_u not in seen_urls
                    and (not share_k or share_k not in seen_share_keys)
                    and "default.portal" not in enc_u.lower()
                ):
                    seen_urls.add(enc_u)
                    if share_k:
                        seen_share_keys.add(share_k)
                    t_val = title_hint or row_label
                    orig_n = _derive_filename_from_url(abs_u, t_val, len(attachments))
                    attachments.append(
                        {
                            "original_filename": orig_n,
                            "source_url": enc_u,
                            "title": t_val,
                            "download_status": "pending",
                        }
                    )
        if LEGACY_POPUP_PATTERN.lower() in js_str.lower():
            logger.warning(
                "Encountered legacy popup pattern %s in %s row",
                LEGACY_POPUP_PATTERN,
                subsystem_code,
            )

    _scan_js_for_detail_or_url(tr.get("onclick") or "")

    for a_tag in tr.find_all("a"):
        raw_href = (a_tag.get("href") or "").strip()
        onclick_val = (a_tag.get("onclick") or "").strip()
        link_title = _clean_text(a_tag.get("title"))
        link_text = _clean_text(a_tag.get_text(" ", strip=True))
        has_img = a_tag.find("img") is not None
        title_val = link_title or link_text or row_label
        _scan_js_for_detail_or_url(raw_href, title_val)
        _scan_js_for_detail_or_url(onclick_val, title_val)

        if not raw_href or raw_href.startswith("#") or raw_href.lower().startswith("javascript:"):
            continue

        abs_url = urljoin(INTRAMART_IMART_BASE, raw_href)
        if _is_bogus_intramart_href(
            raw_href=raw_href,
            abs_url=abs_url,
            link_text=link_text,
            link_title=link_title,
            has_img=has_img,
        ):
            continue

        encoded_url = encode_attachment_url(abs_url)
        share_k = _normalize_intramart_share_key(encoded_url) if subsystem_code == "part9_cpfmea" else ""
        if not encoded_url or encoded_url in seen_urls or (share_k and share_k in seen_share_keys):
            continue
        seen_urls.add(encoded_url)
        if share_k:
            seen_share_keys.add(share_k)

        orig_name = _derive_filename_from_url(abs_url, title_val, len(attachments))

        attachments.append(
            {
                "original_filename": orig_name,
                "source_url": encoded_url,
                "title": title_val,
                "download_status": "pending",
            }
        )

    for btn in tr.find_all(["button", "input", "span", "td"]):
        btn_title = _clean_text(btn.get("title") or btn.get("value") or btn.get_text(" ", strip=True))
        _scan_js_for_detail_or_url(btn.get("onclick") or "", btn_title)

    return attachments, detail_doc_ids


def _map_columns_to_record_fields(
    subsystem_code: str,
    headers: List[str],
    cells: List[str],
    scope: str,
    attachments: List[Dict[str, Any]],
    detail_doc_ids: List[str],
) -> Dict[str, Any]:
    columns_dict: Dict[str, str] = {}
    stt = ""
    stt_col_key: Optional[str] = None
    item_code = ""
    manage_no = ""
    doc_no = ""
    title = ""
    department = ""
    status = ""
    issue_date = ""
    product_type = ""
    customer = ""
    req_content = ""
    spec_parts: List[str] = []

    for idx, val in enumerate(cells):
        hdr = headers[idx] if idx < len(headers) else f"col_{idx}"
        hdr_clean = hdr or f"col_{idx}"
        key_name = hdr_clean if hdr_clean not in columns_dict else f"{hdr_clean}_{idx}"
        columns_dict[key_name] = val

        folded = fold_vietnamese_text(hdr_clean)
        if idx == 0 and (folded in ("stt", "no", "no.") or val.isdigit()):
            stt = val
            stt_col_key = key_name
            continue

        if val:
            spec_parts.append(f"{hdr_clean}: {val}")

        if not val or val == "-":
            continue

        # Explicit Part 10 (`PPAP`) column disambiguation (`Mã số S/S`, `Chủng loại`, `Tên khách hàng`, etc.)
        if subsystem_code == "part10_ppap":
            if "ma so s/s" in folded or folded in ("ma so ss", "s/s"):
                item_code = val
                continue
            if "chung loai" in folded:
                product_type = val
                continue
            if "tu vnm" in folded or "dgm" in folded or "ma ppap" in folded:
                doc_no = val
                continue
            if "soan thao ban dau" in folded:
                manage_no = val
                continue
            if "khach hang" in folded or "customer" in folded:
                customer = val
                continue
            if "noi dung yeu cau" in folded:
                req_content = val
                continue
            if "ngay gui" in folded:
                issue_date = val
                continue
            if not issue_date and "ky han" in folded:
                issue_date = val
                continue

        if "khach hang" in folded or "customer" in folded:
            if not customer:
                customer = val
            continue
        if "chung loai" in folded and not product_type:
            product_type = val

        if not status and any(k in folded for k in ("trang thai", "tinh trang", "status", "hieu luc", "phe duyet")):
            status = val
        elif not issue_date and any(k in folded for k in ("ngay", "date")):
            issue_date = val
        elif not department and any(k in folded for k in ("bo mon", "phong ban", "dept", "department", "noi phat hanh", "noi ap dung", "bo phan")):
            department = val
        elif not item_code and any(
            k in folded
            for k in ("ma so s/s", "ma so motor", "ma hang", "ma san pham", "item code", "part no", "part code", "ma linh kien", "linh kien", "model", "passcode", "rotor")
        ):
            item_code = val
        elif not doc_no and any(
            k in folded
            for k in (
                "xem ban viet",
                "code ban ve",
                "so chi thi",
                "ma chi thi",
                "ma tai lieu",
                "so van ban",
                "ma ban ve",
                "ma ppap",
                "doc no",
                "document no",
                "directive",
                "so hieu",
                "ma so",
            )
        ):
            doc_no = val
        elif not manage_no and any(
            k in folded for k in ("so quan ly", "ma quan ly", "manage", "cp line", "cp-line", "request", "control")
        ):
            manage_no = val
        elif not title and any(
            k in folded for k in ("ten", "tieu de", "noi dung", "title", "subject", "description", "hang muc")
        ):
            title = val

    # Subsystem-specific fallbacks when headers are sparse/generic
    if subsystem_code == "part10_ppap":
        if not doc_no and manage_no:
            doc_no = manage_no
        title_parts = [p for p in (item_code, doc_no or manage_no, req_content, customer) if p and p != "-"]
        title = " - ".join(title_parts) if title_parts else (doc_no or item_code or "PPAP")
    else:
        if not doc_no and len(cells) > 1 and cells[1] and cells[1] != "-":
            doc_no = cells[1]
        if not title:
            for att in attachments:
                t_cand = str(att.get("title") or "").strip()
                if t_cand and fold_vietnamese_text(t_cand) not in ("xem", "[xem]", "xem pdf", "xem thu muc"):
                    title = t_cand
                    break
        if not title:
            title = " - ".join(p for p in (doc_no, item_code, manage_no) if p) or f"{subsystem_code}_{scope}"

    if status in ("", "-"):
        if scope == "cancelled":
            status = "Đã hủy"
        elif scope == "active":
            status = "Đang hiệu lực"
        else:
            status = ""

    spec_summary = " | ".join(spec_parts[:10])
    fingerprint_cols = [
        f"{k}={v}"
        for k, v in columns_dict.items()
        if k != stt_col_key and fold_vietnamese_text(k) not in ("stt", "no", "no.")
    ]
    att_urls_fp = [str(a.get("source_url") or "") for a in attachments]
    uid_parts = (
        subsystem_code,
        scope,
        doc_no,
        manage_no,
        item_code,
        title,
        department,
        status,
        issue_date,
        spec_summary,
        "|".join(detail_doc_ids),
        "|".join(fingerprint_cols),
        "|".join(att_urls_fp),
    )
    record_uid = hashlib.sha1("\x1f".join(uid_parts).encode("utf-8")).hexdigest()

    extra: Dict[str, Any] = {
        "scope": scope,
        "stt": stt,
        "columns": columns_dict,
    }
    if product_type:
        extra["product_type"] = product_type
    if customer:
        extra["customer"] = customer
    if detail_doc_ids:
        extra["detail_doc_ids"] = detail_doc_ids

    return {
        "record_uid": record_uid,
        "subsystem_code": subsystem_code,
        "source_url": PART_SPECS[subsystem_code]["scopes"][0]["search_url"],
        "item_code": item_code,
        "manage_no": manage_no,
        "doc_no": doc_no,
        "title": title,
        "spec_summary": spec_summary,
        "department": department,
        "status": status,
        "issue_date": issue_date,
        "extra": extra,
        "attachments": attachments,
        "detail_doc_ids": detail_doc_ids,
    }


def _parse_part9_cpfmea_page(html_text: str, scope: str = "default") -> Dict[str, Any]:
    """Parse Part 9 (`CP - FMEA`, `#tblList` paired rows + `viewDetail(docId)`) with exact 10-column layout."""
    soup = BeautifulSoup(html_text, "lxml")
    current_page, total_pages, expected_count = _extract_pagination(soup)
    tbl_list = soup.find(id="tblList") or soup
    summary_rows = tbl_list.find_all("tr", attrs={"name": "list_item"})

    page_doc_status = "Đang sử dụng"
    status_sel = soup.find("select", attrs={"name": "cboStatus"})
    if status_sel is not None:
        opt_sel = status_sel.find("option", selected=True)
        if opt_sel is not None:
            opt_txt = _clean_text(opt_sel.get_text(" ", strip=True))
            if opt_txt and opt_txt != "--":
                page_doc_status = opt_txt

    part9_headers = [
        "STT",
        "Mã số Motor",
        "CP Code",
        "FMEA Code",
        "History",
        "Tên khách hàng",
        "Flow Chart",
        "D-FMEA",
        "KHSX",
        "Chi tiết",
    ]
    header_tr = tbl_list.find("tr")
    if header_tr is not None:
        ths = header_tr.find_all("th")
        if len(ths) >= 9:
            part9_headers = [_clean_text(th.get_text(" ", strip=True)) or f"col_{i}" for i, th in enumerate(ths)]

    records: List[Dict[str, Any]] = []
    for s_tr in summary_rows:
        inner_tr = s_tr.find("tr")
        tds = inner_tr.find_all("td", recursive=False) if inner_tr is not None else s_tr.find_all("td", recursive=False)
        cells = [_clean_text(td.get_text(" ", strip=True)) for td in tds]
        if not any(cells):
            continue
        if fold_vietnamese_text(" ".join(cells)) in _EMPTY_TABLE_NOTICE_MARKERS:
            continue

        def _cell(i: int) -> str:
            if i < len(cells):
                v = cells[i].strip()
                return "" if v == "-" else v
            return ""

        stt = _cell(0)
        motor_code = _cell(1)
        cp_code = _cell(2)
        fmea_code = _cell(3)
        history_val = _cell(4)
        customer_val = _cell(5)
        flowchart_val = _cell(6)
        dfmea_val = _cell(7)
        khsx_val = _cell(8)

        product_type = motor_code.split("-", 1)[0].strip() if "-" in motor_code else motor_code[:7].strip()
        title_parts = [p for p in (motor_code, cp_code or fmea_code, customer_val) if p]
        title = " - ".join(title_parts) if title_parts else (motor_code or cp_code or "CP-FMEA")

        atts_s, doc_ids_s = _extract_row_links_and_details(s_tr, "part9_cpfmea", title)
        detail_doc_ids: List[str] = list(doc_ids_s)
        merged_atts: List[Dict[str, Any]] = list(atts_s)
        seen_urls = {str(a.get("source_url") or "") for a in merged_atts}
        seen_shares = {
            _normalize_intramart_share_key(str(a.get("source_url") or ""))
            for a in merged_atts
            if a.get("source_url")
        }

        component_codes: List[str] = []
        d_tr = s_tr.find_next_sibling("tr")
        if d_tr is not None and (
            (d_tr.get("name") or "").strip().lower() == "item"
            or "item-row" in [c.lower() for c in (d_tr.get("class") or [])]
        ):
            for tbl_item in d_tr.select("table.tblItem"):
                for item_tr in tbl_item.find_all("tr"):
                    item_tds = item_tr.find_all("td", recursive=False)
                    if item_tds:
                        c_lbl = _clean_text(item_tds[0].get_text(" ", strip=True))
                        if c_lbl and c_lbl not in ("-", "O", "o") and c_lbl not in component_codes:
                            component_codes.append(c_lbl)

            atts_d, doc_ids_d = _extract_row_links_and_details(d_tr, "part9_cpfmea", title)
            for did in doc_ids_d:
                if did not in detail_doc_ids:
                    detail_doc_ids.append(did)
            for a in atts_d:
                u = str(a.get("source_url") or "")
                sk = _normalize_intramart_share_key(u)
                if u and u not in seen_urls and (not sk or sk not in seen_shares):
                    merged_atts.append(a)
                    seen_urls.add(u)
                    if sk:
                        seen_shares.add(sk)

        columns_dict: Dict[str, str] = {}
        for idx_c, raw_v in enumerate(cells):
            h_name = part9_headers[idx_c] if idx_c < len(part9_headers) else f"col_{idx_c}"
            if h_name != "Chi tiết":
                columns_dict[h_name] = raw_v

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
        spec_summary = " | ".join(spec_chunks)

        doc_no = fmea_code or cp_code
        manage_no = cp_code

        extra_dict: Dict[str, Any] = {
            "scope": scope,
            "stt": stt,
            "product_type": product_type,
            "customer": customer_val,
            "khsx_status": khsx_val,
            "flow_chart": flowchart_val,
            "d_fmea": dfmea_val,
            "history": history_val,
            "columns": columns_dict,
        }
        if component_codes:
            extra_dict["component_codes"] = component_codes
        if detail_doc_ids:
            extra_dict["detail_doc_ids"] = detail_doc_ids

        uid_parts = (
            "part9_cpfmea",
            scope,
            doc_no,
            manage_no,
            motor_code,
            title,
            "",
            page_doc_status,
            spec_summary,
            "|".join(detail_doc_ids),
        )
        record_uid = hashlib.sha1("\x1f".join(uid_parts).encode("utf-8")).hexdigest()

        records.append(
            {
                "record_uid": record_uid,
                "subsystem_code": "part9_cpfmea",
                "source_url": PART_SPECS["part9_cpfmea"]["scopes"][0]["search_url"],
                "item_code": motor_code,
                "manage_no": manage_no,
                "doc_no": doc_no,
                "title": title,
                "spec_summary": spec_summary,
                "department": "",
                "status": page_doc_status,
                "issue_date": "",
                "khsx_status": khsx_val,
                "extra": extra_dict,
                "attachments": merged_atts,
                "detail_doc_ids": detail_doc_ids,
            }
        )

    if total_pages is None:
        total_pages = 1 if records else 0

    return {
        "records": records,
        "current_page": current_page,
        "total_pages": total_pages,
        "expected_count": expected_count,
    }


def parse_subsystem_search_page(
    subsystem_code: str,
    html_text: str,
    scope: str = "default",
) -> Dict[str, Any]:
    """Dispatch HTML parsing for any subsystem in Parts 2..10."""
    sub = get_subsystem(subsystem_code)
    if sub.code not in PART_SPECS:
        raise ValueError(f"Unsupported subsystem for parts_all_crawler: {subsystem_code!r}")

    if not html_text or not str(html_text).strip():
        return {
            "records": [],
            "current_page": 1,
            "total_pages": 0,
            "expected_count": None,
        }

    spec = PART_SPECS[sub.code]
    pattern = spec["table_pattern"]

    if pattern == "tblList_paired":
        return _parse_part9_cpfmea_page(html_text, scope=scope)

    soup = BeautifulSoup(html_text, "lxml")
    current_page, total_pages, expected_count = _extract_pagination(soup)

    if pattern == "gridtable1":
        table = soup.select_one("table.gridtable1") or soup.find(id="list_table")
    else:
        table = soup.find(id="list_table") or soup.select_one("table.list_table")

    records: List[Dict[str, Any]] = []
    if table is not None:
        headers, data_trs = _resolve_table_headers_and_rows(table)
        for tr in data_trs:
            tds = tr.find_all("td", recursive=False)
            if not tds:
                continue
            cells = [_clean_text(td.get_text(" ", strip=True)) for td in tds]
            if not any(cells):
                continue
            joined_folded = fold_vietnamese_text(" ".join(c for c in cells if c))
            if len(tds) <= 2 and any(m in joined_folded for m in _EMPTY_TABLE_NOTICE_MARKERS):
                continue
            if len(tds) == 1 and tds[0].get("colspan") and any(m in joined_folded for m in _EMPTY_TABLE_NOTICE_MARKERS):
                continue
            if sub.code == "part6_fvdm_fmab" and len(tds) < 4 and not (cells[0].isdigit()):
                # Malformed split HTML fragment (`title="Xem PDF"` orphan cell)
                continue
            attachments, detail_doc_ids = _extract_row_links_and_details(tr, sub.code)
            rec = _map_columns_to_record_fields(
                subsystem_code=sub.code,
                headers=headers,
                cells=cells,
                scope=scope,
                attachments=attachments,
                detail_doc_ids=detail_doc_ids,
            )
            if sub.code == "part6_fvdm_fmab" and not rec.get("status"):
                m_comment = _HTML_COMMENT_STATUS_RE.search(str(tr))
                if m_comment:
                    comment_stat = _clean_text(m_comment.group(1))
                    rec["status"] = comment_stat
                    if isinstance(rec.get("extra"), dict) and isinstance(rec["extra"].get("columns"), dict):
                        rec["extra"]["columns"]["Tình trạng"] = comment_stat
            # Attach exact scope search URL
            for sc in spec["scopes"]:
                if sc["scope"] == scope:
                    rec["source_url"] = sc["search_url"]
                    break
            records.append(rec)

    if total_pages is None:
        total_pages = 1 if records else 0

    return {
        "records": records,
        "current_page": current_page,
        "total_pages": total_pages,
        "expected_count": expected_count,
    }


def parse_detail_popup_html(subsystem_code: str, html_text: str) -> Dict[str, Any]:
    """Parse Part 9 (`action=140`) or Part 10 (`action=150`) detail popup HTML."""
    get_subsystem(subsystem_code)
    if not html_text or not str(html_text).strip():
        return {"attachments": [], "extra_fields": {}, "spec_text": ""}

    soup = BeautifulSoup(html_text, "lxml")
    attachments: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add_url(raw_url: str, title_val: str, has_img: bool = True) -> None:
        if not raw_url or raw_url.startswith("#") or raw_url.lower().startswith("javascript:"):
            return
        abs_url = urljoin(INTRAMART_IMART_BASE, raw_url)
        if _is_bogus_intramart_href(
            raw_href=raw_url,
            abs_url=abs_url,
            link_text=title_val,
            link_title=title_val,
            has_img=has_img,
        ):
            return
        encoded = encode_attachment_url(abs_url)
        if not encoded or encoded in seen_urls:
            return
        # Skip non-document navigation actions if obvious (e.g. closing/menu)
        lower_u = encoded.lower()
        if "default.portal" in lower_u:
            return
        seen_urls.add(encoded)
        orig_name = _derive_filename_from_url(abs_url, title_val, len(attachments))
        attachments.append(
            {
                "original_filename": orig_name,
                "source_url": encoded,
                "title": title_val or orig_name,
                "download_status": "pending",
            }
        )

    for a_tag in soup.find_all("a"):
        raw_href = (a_tag.get("href") or "").strip()
        onclick_val = (a_tag.get("onclick") or "").strip()
        link_title = _clean_text(a_tag.get("title"))
        link_text = _clean_text(a_tag.get_text(" ", strip=True))
        title_val = link_title or link_text
        has_img = a_tag.find("img") is not None
        _add_url(raw_href, title_val, has_img=has_img)
        for m in _WINDOW_OPEN_URL_RE.finditer(onclick_val):
            _add_url(m.group(1).strip(), title_val or "popup", has_img=True)

    extra_fields: Dict[str, str] = {}
    for tr in soup.find_all("tr"):
        ths = tr.find_all("th", recursive=False)
        tds = tr.find_all("td", recursive=False)
        if len(ths) == 1 and len(tds) >= 1:
            k = _clean_text(ths[0].get_text(" ", strip=True)).rstrip(":")
            v = _clean_text(tds[0].get_text(" ", strip=True))
            if k and v:
                extra_fields[k] = v
        elif not ths and len(tds) == 2:
            k = _clean_text(tds[0].get_text(" ", strip=True)).rstrip(":")
            v = _clean_text(tds[1].get_text(" ", strip=True))
            if k and v and len(k) <= 60 and not tds[1].find("a"):
                extra_fields[k] = v

    spec_text = " | ".join(f"{k}: {v}" for k, v in list(extra_fields.items())[:12])
    return {
        "attachments": attachments,
        "extra_fields": extra_fields,
        "spec_text": spec_text,
    }


# ---------------------------------------------------------------------------
# IIS Directory Listing Detection & Parsing (`192.168.40.23`)
# ---------------------------------------------------------------------------


def is_iis_directory_listing(content_type: str, body_text: str) -> bool:
    """Return True if HTTP response is an IIS directory index HTML page (not an Intramart login page)."""
    ct_lower = (content_type or "").lower()
    if ct_lower and "html" not in ct_lower and "text/plain" not in ct_lower:
        return False

    body = body_text or ""
    body_lower = body.lower()
    if any(m in body_lower for m in _STRONG_INTRAMART_LOGIN_MARKERS):
        return False

    if "[to parent directory]" in body_lower:
        return True
    if "directory listing" in body_lower and "<a " in body_lower:
        return True
    if "<pre>" in body_lower and "<a href=" in body_lower and "<title>" in body_lower:
        # IIS 8.5 directory index format: `<title>host - /path/</title> ... <H1>host - /path/</H1><hr><pre>...`
        title_m = re.search(r"<title>\s*[^<]+-\s*/[^<]*</title>", body, re.IGNORECASE)
        if title_m:
            return True
    return False


def parse_iis_directory_links(base_url: str, html_text: str) -> List[str]:
    """Extract child file/folder URLs from an IIS directory listing, skipping parent/ancestor/sort links."""
    if not base_url or not html_text:
        return []

    base_parts = urlsplit(base_url)
    base_dir_url = base_url if base_parts.path.endswith("/") else (
        f"{base_parts.scheme}://{base_parts.netloc}{base_parts.path}/"
        + (f"?{base_parts.query}" if base_parts.query else "")
    )
    base_norm = posixpath.normpath(unquote(urlsplit(base_dir_url).path))
    if not base_norm.endswith("/"):
        base_norm += "/"

    soup = BeautifulSoup(html_text, "lxml")
    results: List[str] = []
    seen: set[str] = set()

    for a_tag in soup.find_all("a"):
        raw_href = (a_tag.get("href") or "").strip()
        link_text = _clean_text(a_tag.get_text(" ", strip=True)).lower()
        if not raw_href or raw_href.startswith("#") or raw_href.lower().startswith("javascript:"):
            continue
        if "[to parent directory]" in link_text or "parent directory" in link_text:
            continue
        if raw_href.startswith("?") or raw_href in ("./", ".", "../", "..") or raw_href.startswith("../"):
            continue

        resolved = urljoin(base_dir_url, raw_href)
        r_parts = urlsplit(resolved)
        if r_parts.query and re.match(r"^C=[NMSD];O=[AD]$", r_parts.query, re.IGNORECASE):
            continue
        if r_parts.netloc.lower() != base_parts.netloc.lower():
            continue

        raw_unquoted_path = unquote(r_parts.path)
        had_trailing_slash = raw_unquoted_path.endswith("/")
        child_norm = posixpath.normpath(raw_unquoted_path)
        if had_trailing_slash and not child_norm.endswith("/"):
            child_norm += "/"

        # Skip self, parent, and any ancestor or dot-segment (%2e%2e/) traversal paths
        if child_norm == base_norm or child_norm.rstrip("/") == base_norm.rstrip("/"):
            continue
        if not child_norm.startswith(base_norm):
            continue

        encoded = encode_attachment_url(resolved)
        if encoded and encoded not in seen:
            seen.add(encoded)
            results.append(encoded)

    return results


# ---------------------------------------------------------------------------
# PartsAllCrawler
# ---------------------------------------------------------------------------


class PartsAllCrawler:
    """Strictly sequential, resumable crawler for Parts 2..10 sharing SQLite & global url_cache."""

    def __init__(
        self,
        storage_dir: Optional[Union[str, Path]] = None,
        delay: float = DEFAULT_DELAY_SECONDS,
        session: Optional[requests.Session] = None,
        file_session: Optional[requests.Session] = None,
        min_free_gb: float = 2.0,
        incremental: bool = True,
        skip_detail_popups: bool = False,
        skip_scan: bool = False,
        skip_vdm_attachments: bool = False,
        max_pages: Optional[int] = None,
        limit: Optional[int] = None,
        allow_zero_delay_for_test: bool = False,
        update_file_mode: str = "new_only",
        redownload_uids: Optional[Sequence[str]] = None,
    ) -> None:
        cfg = load_config()
        self.storage_dir = Path(storage_dir) if storage_dir is not None else Path(cfg.storage_dir)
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
        self.skip_detail_popups = bool(skip_detail_popups)
        self.skip_scan = bool(skip_scan)
        self.skip_vdm_attachments = bool(skip_vdm_attachments)
        self.max_pages = max_pages
        self.limit = limit
        self.max_workers = 1
        self._request_count = 0

    @staticmethod
    def resolve_parts(part_arg: str = "all") -> List[str]:
        return resolve_part_codes(part_arg)

    def _throttle(self) -> None:
        if self._request_count > 0 and self.delay > 0:
            time.sleep(self.delay)
        self._request_count += 1

    def _get_file_session(self) -> requests.Session:
        if self.file_session is not None:
            return self.file_session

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

    def _state_path(self, ws: Dict[str, Path], subsystem_code: str) -> Path:
        return ws["logs"] / f"crawl_state_{subsystem_code}.json"

    def preflight(
        self,
        part_codes: Sequence[str],
        estimated_bytes: Optional[int] = None,
    ) -> Dict[str, Any]:
        if estimated_bytes is None:
            baseline = sum(PART_SPECS[c]["baseline_count"] for c in part_codes if c in PART_SPECS)
            est_bytes = estimate_download_bytes(baseline)
        else:
            est_bytes = max(0, int(estimated_bytes))

        drives = report_system_disk_space(
            self.storage_dir,
            estimated_bytes=est_bytes,
            min_free_gb=self.min_free_gb,
        )
        storage_disk = next(iter(drives.values()))
        db_path = init_catalog_db(self.storage_dir)
        for code in part_codes:
            ensure_subsystem_workspace(self.storage_dir, code)
        return {
            "storage_disk": storage_disk,
            "drives": drives,
            "estimated_bytes": est_bytes,
            "sufficient": storage_disk.sufficient,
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

    def _probe_session_expired(self, subsystem_code: str) -> bool:
        """Probe the subsystem landing URL after repeated 0-byte HTTP 200 responses."""
        spec = PART_SPECS.get(subsystem_code) or {}
        landing_url = spec.get("landing_url")
        if not landing_url:
            scopes = spec.get("scopes") or []
            if scopes:
                landing_url = str(scopes[0].get("search_url") or "").split("&isSearch=")[0]
        if not landing_url or self.session is None:
            return False
        try:
            probe_resp = self._http_request(
                self.session,
                "GET",
                landing_url,
                timeout=30,
                allow_redirects=False,
            )
        except requests.RequestException:
            return False

        try:
            if self._check_response_session_expired(
                probe_resp,
                expected_markers=(
                    "list_table",
                    "gridtable1",
                    "tbllist",
                    "spantotalpage",
                    "spantotalrow",
                    "formvm",
                    "edtpagenumber",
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

    def _seed_global_url_cache(
        self, db_path: Path, storage_root: Path
    ) -> Tuple[Dict[str, str], Dict[str, Tuple[str, str]]]:
        """Seed global cross-part `url_cache` & `(etag, last_modified)` across ALL subsystems 1..10."""
        url_cache: Dict[str, str] = {}
        meta_cache: Dict[str, Tuple[str, str]] = {}
        with contextlib.closing(_connect_db(db_path)) as conn:
            rows = conn.execute(
                """
                SELECT source_url, local_relpath, remote_etag, remote_last_modified
                FROM attachments
                WHERE download_status = 'ok' AND local_relpath != ''
                ORDER BY downloaded_at DESC, att_uid ASC
                """
            ).fetchall()

        for row in rows:
            src_url = (row["source_url"] or "").strip()
            rel_path = (row["local_relpath"] or "").strip()
            if not src_url or not rel_path:
                continue
            resolved = _resolve_under_root(storage_root, rel_path)
            if resolved is not None and resolved.is_file():
                rel_posix = resolved.relative_to(storage_root.resolve()).as_posix()
                url_cache.setdefault(src_url, rel_posix)
                enc = encode_attachment_url(src_url)
                if enc:
                    url_cache.setdefault(enc, rel_posix)
                    etag = (row["remote_etag"] or "").strip()
                    lm = (row["remote_last_modified"] or "").strip()
                    if etag or lm:
                        meta_cache.setdefault(enc, (etag, lm))
        return url_cache, meta_cache

    def _load_subsystem_attachments(
        self,
        db_path: Path,
        storage_root: Path,
        subsystem_code: str,
        include_existing_ok: bool = True,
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
                (subsystem_code,),
            ).fetchall()

        row_keys = rows[0].keys() if rows else ()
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
                    "remote_etag": (row["remote_etag"] or ""),
                    "remote_last_modified": (row["remote_last_modified"] or ""),
                    "download_status": status or "pending",
                    "exists_on_disk": exists_ok,
                }
            )
        return items

    def _get_subsystem_counts(
        self, db_path: Path, storage_root: Path, subsystem_code: str
    ) -> Dict[str, int]:
        with contextlib.closing(_connect_db(db_path)) as conn:
            rec_count = conn.execute(
                "SELECT COUNT(*) FROM catalog_records WHERE subsystem_code = ?",
                (subsystem_code,),
            ).fetchone()[0]
            att_rows = conn.execute(
                "SELECT local_relpath, download_status FROM attachments WHERE subsystem_code = ?",
                (subsystem_code,),
            ).fetchall()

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
        }

    def _record_crawl_run(
        self, db_path: Path, subsystem_code: str, run_meta: Dict[str, Any]
    ) -> None:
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
                        subsystem_code,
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
        subsystem_code: str,
        record_uid: str,
        att_uid: str,
        item_code: str,
        manage_no: str,
        doc_no: str,
        original_filename: str,
    ) -> Path:
        sub = get_subsystem(subsystem_code)
        safe_rec_key = safe_record_folder_name(
            record_uid,
            item_code=item_code,
            manage_no=manage_no,
            doc_no=doc_no,
        )
        rec_files_rel_dir = Path(sub.folder_name) / "files" / safe_rec_key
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

    def _http_request(
        self,
        sess: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> requests.Response:
        """Issue sequential HTTP request with `verify=False` + scoped warning suppression on `192.168.40.23`."""
        self._throttle()
        if _is_ip_fileserver(url):
            kwargs.setdefault("verify", False)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", InsecureRequestWarning)
                return sess.request(method, url, **kwargs)
        return sess.request(method, url, **kwargs)

    def _check_url_head(
        self,
        url: str,
        dl_sess: requests.Session,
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
        is_im = _is_intramart_host(url)
        try:
            resp = self._http_request(dl_sess, "HEAD", url, allow_redirects=True, timeout=30)
            try:
                sc = int(getattr(resp, "status_code", 0) or 0)
                hdrs = dict(getattr(resp, "headers", {}) or {})
                info["status_code"] = sc
                if sc in (401, 403) and is_im:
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

    def _scan_subsystem_pages(
        self,
        subsystem_code: str,
        ws: Dict[str, Path],
        state: CrawlState,
        max_pages: Optional[int] = None,
        max_records: Optional[int] = None,
        preserve_ok_status: bool = True,
        skip_detail_popups: bool = False,
    ) -> Tuple[int, Optional[str]]:
        if self.session is None:
            raise ValueError("Intramart session is required for scanning pages.")

        spec = PART_SPECS[subsystem_code]
        db_path = ws["db_path"]
        state_path = self._state_path(ws, subsystem_code)

        # Fetch official Excel row count once per run if not yet set
        if state.expected_count is None and spec.get("excel_url"):
            try:
                _, excel_payload = build_subsystem_search_payload(
                    subsystem_code,
                    scope=spec["scopes"][0]["scope"],
                    page_number=1,
                )
                excel_resp = self._http_request(
                    self.session,
                    "POST",
                    spec["excel_url"],
                    data=excel_payload,
                    timeout=60,
                    allow_redirects=False,
                )
                try:
                    if self._check_response_session_expired(excel_resp, allow_binary=True):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired fetching Excel export for {subsystem_code}."
                        save_crawl_state(state, state_path)
                        counts = self._get_subsystem_counts(db_path, ws["root"], subsystem_code)
                        self._record_crawl_run(
                            db_path,
                            subsystem_code,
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
                        excel_target = ws["exports"] / f"{subsystem_code}_SearchList.xlsx"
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
                            excel_rows = count_excel_export_rows(excel_target)
                            if excel_rows is not None and excel_rows > 0:
                                state.expected_count = excel_rows
                        except Exception as exc:
                            logger.warning(
                                "Failed to count rows in Excel %s (%s); falling back to pager count.",
                                excel_target,
                                exc,
                            )
                finally:
                    if hasattr(excel_resp, "close"):
                        try:
                            excel_resp.close()
                        except Exception:
                            pass
            except requests.RequestException as exc:
                logger.warning("Excel export request failed for %s: %s", subsystem_code, exc)

        # Preserve existing ok / ever_downloaded attachment status across re-scans when incremental
        existing_ok: Dict[str, sqlite3.Row] = {}
        existing_by_url: Dict[str, sqlite3.Row] = {}
        canon_by_url: Dict[str, sqlite3.Row] = {}
        existing_ok_urls_by_rec: Dict[str, List[str]] = {}
        if preserve_ok_status:
            with contextlib.closing(_connect_db(db_path)) as conn:
                ok_rows = conn.execute(
                    """
                    SELECT att_uid, record_uid, source_url, local_relpath, file_size, sha256,
                           remote_etag, remote_last_modified, canonical_uid,
                           ever_downloaded, download_status, http_status, downloaded_at
                    FROM attachments
                    WHERE subsystem_code = ?
                      AND (download_status = 'ok' OR ever_downloaded = 1)
                    ORDER BY CASE WHEN download_status = 'ok' THEN 0 ELSE 1 END,
                             downloaded_at DESC, att_uid ASC
                    """,
                    (subsystem_code,),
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
                existing_ok[row["att_uid"]] = row
                rec_u = row["record_uid"]
                src_u = encode_attachment_url((row["source_url"] or "").strip())
                if src_u:
                    existing_ok_urls_by_rec.setdefault(rec_u, []).append(src_u)
                    existing_by_url.setdefault(src_u, row)
            for cf in cf_rows:
                p_u = encode_attachment_url((cf["primary_url"] or "").strip())
                if p_u:
                    canon_by_url.setdefault(p_u, cf)

        total_records_fetched = len(state.completed_record_uids)
        scanned_from_start = not bool(state.completed_scopes) and state.current_page == 0
        seen_scan_uids: List[str] = []
        all_scopes_complete = True
        is_multi_scope = len(spec["scopes"]) > 1
        prev_expected_total = int(state.expected_count or 0) if is_multi_scope and state.completed_scopes else 0
        scope_expected_counts: Dict[str, int] = {}
        scope_has_pager_count = False

        for scope_entry in spec["scopes"]:
            scope_name = scope_entry["scope"]
            if scope_name in state.completed_scopes:
                continue

            page_num = max(1, state.current_page + 1) if state.current_page > 0 else 1
            pages_fetched_this_scope = 0
            scope_complete = False
            scope_pager_count: Optional[int] = None
            scope_fetched_records = 0

            while True:
                if max_pages is not None and pages_fetched_this_scope >= max_pages:
                    break
                if state.total_pages is not None and state.total_pages > 0 and page_num > state.total_pages:
                    scope_complete = True
                    break
                if max_records is not None and total_records_fetched >= max_records:
                    break

                search_url, payload = build_subsystem_search_payload(
                    subsystem_code, scope=scope_name, page_number=page_num
                )
                html_text = ""
                has_known_markers = False
                for attempt in range(4):
                    try:
                        resp = self._http_request(
                            self.session,
                            "POST",
                            search_url,
                            data=payload,
                            timeout=60,
                            allow_redirects=False,
                        )
                    except requests.RequestException as exc:
                        state.last_error = f"{subsystem_code} [{scope_name}] page {page_num} failed: {exc}"
                        save_crawl_state(state, state_path)
                        return EXIT_ERROR, state.last_error

                    try:
                        if self._check_response_session_expired(
                            resp,
                            expected_markers=("list_table", "gridtable1", "tblList", "spanTotalPage"),
                        ):
                            state.status = "paused_session_expired"
                            state.last_error = f"Session expired on {subsystem_code} [{scope_name}] page {page_num}."
                            save_crawl_state(state, state_path)
                            counts = self._get_subsystem_counts(db_path, ws["root"], subsystem_code)
                            self._record_crawl_run(
                                db_path,
                                subsystem_code,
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

                        sc = int(getattr(resp, "status_code", 0) or 0)
                        if sc != 200:
                            state.last_error = f"HTTP {sc} on {subsystem_code} [{scope_name}] page {page_num}."
                            save_crawl_state(state, state_path)
                            return EXIT_ERROR, state.last_error

                        html_text = resp.text or ""
                    finally:
                        if hasattr(resp, "close"):
                            try:
                                resp.close()
                            except Exception:
                                pass

                    stripped_html = html_text.strip()
                    lower_html = stripped_html.lower()
                    has_known_markers = any(
                        m in lower_html
                        for m in ("tbllist", "list_table", "gridtable1", "spantotalpage", "spantotalrow")
                    )
                    if stripped_html and len(stripped_html) >= 200 and has_known_markers:
                        break
                    if attempt < 3:
                        retry_sleep = max(self.delay, 0.5)
                        logger.warning(
                            "Transient short/empty HTTP 200 (len=%d, markers=%s) on %s [%s] page %d; retrying (%d/3) after %.2fs.",
                            len(stripped_html),
                            has_known_markers,
                            subsystem_code,
                            scope_name,
                            page_num,
                            attempt + 1,
                            retry_sleep,
                        )
                        time.sleep(retry_sleep)

                if not html_text.strip():
                    if self._probe_session_expired(subsystem_code):
                        state.status = "paused_session_expired"
                        state.last_error = (
                            f"Session expired (0-byte HTTP 200 + expired landing probe) on "
                            f"{subsystem_code} [{scope_name}] page {page_num}."
                        )
                        save_crawl_state(state, state_path)
                        counts = self._get_subsystem_counts(db_path, ws["root"], subsystem_code)
                        self._record_crawl_run(
                            db_path,
                            subsystem_code,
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
                        f"Empty 0-byte HTTP 200 response on {subsystem_code} [{scope_name}] "
                        f"page {page_num} after 3 retries."
                    )
                    save_crawl_state(state, state_path)
                    return EXIT_ERROR, state.last_error

                raw_page_path = ws["raw_pages"] / f"{scope_name}_p{page_num:04d}.html"
                atomic_write_text(raw_page_path, html_text)
                raw_page_rel = raw_page_path.resolve().relative_to(ws["root"].resolve()).as_posix()

                parsed = parse_subsystem_search_page(subsystem_code, html_text, scope=scope_name)
                if parsed["total_pages"] is not None and (
                    int(parsed["total_pages"]) > 0 or state.total_pages is None
                ):
                    state.total_pages = int(parsed["total_pages"])
                if parsed["expected_count"] and int(parsed["expected_count"]) > 0:
                    scope_pager_count = int(parsed["expected_count"])
                    scope_has_pager_count = True
                    if not is_multi_scope and (state.expected_count is None or state.expected_count <= 0):
                        state.expected_count = scope_pager_count

                page_records = parsed["records"]
                detail_tpl = spec.get("detail_url_template")
                for rec in page_records:
                    rec["raw_page_relpath"] = raw_page_rel

                    # Fetch viewDetail popups for Parts 9 & 10 when enabled
                    if detail_tpl and not skip_detail_popups and rec.get("detail_doc_ids"):
                        existing_urls = {a.get("source_url") for a in (rec.get("attachments") or [])}
                        for doc_id in rec["detail_doc_ids"]:
                            popup_url = detail_tpl.format(doc_id=doc_id)
                            popup_html = ""
                            popup_status = 0
                            popup_failed = False
                            for p_attempt in range(4):
                                try:
                                    p_resp = self._http_request(
                                        self.session,
                                        "GET",
                                        popup_url,
                                        timeout=60,
                                        allow_redirects=False,
                                    )
                                except requests.RequestException as exc:
                                    logger.warning("Detail popup failed (%s): %s", popup_url, exc)
                                    popup_failed = True
                                    break

                                try:
                                    if self._check_response_session_expired(
                                        p_resp, expected_markers=("DOCServlet", "table", "form")
                                    ):
                                        state.status = "paused_session_expired"
                                        state.last_error = f"Session expired on detail popup {popup_url}."
                                        save_crawl_state(state, state_path)
                                        counts = self._get_subsystem_counts(db_path, ws["root"], subsystem_code)
                                        self._record_crawl_run(
                                            db_path,
                                            subsystem_code,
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
                                    popup_status = int(getattr(p_resp, "status_code", 0) or 0)
                                    if popup_status == 200:
                                        popup_html = p_resp.text or ""
                                finally:
                                    if hasattr(p_resp, "close"):
                                        try:
                                            p_resp.close()
                                        except Exception:
                                            pass

                                if popup_status != 200 or popup_html.strip():
                                    break
                                if p_attempt < 3:
                                    time.sleep(max(self.delay, 0.5))

                            if popup_failed:
                                continue
                            if popup_status == 200 and not popup_html.strip():
                                if self._probe_session_expired(subsystem_code):
                                    state.status = "paused_session_expired"
                                    state.last_error = (
                                        f"Session expired (0-byte HTTP 200 on detail popup + "
                                        f"expired landing probe) at {popup_url}."
                                    )
                                    save_crawl_state(state, state_path)
                                    counts = self._get_subsystem_counts(db_path, ws["root"], subsystem_code)
                                    self._record_crawl_run(
                                        db_path,
                                        subsystem_code,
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
                                continue
                            if popup_status == 200 and popup_html.strip():
                                popup_parsed = parse_detail_popup_html(subsystem_code, popup_html)
                                if popup_parsed["extra_fields"]:
                                    rec.setdefault("extra", {}).setdefault("detail_popup", {}).update(
                                        popup_parsed["extra_fields"]
                                    )
                                if popup_parsed["spec_text"]:
                                    rec["spec_summary"] = (
                                        f"{rec['spec_summary']} | {popup_parsed['spec_text']}"
                                        if rec.get("spec_summary")
                                        else popup_parsed["spec_text"]
                                    )
                                for att in popup_parsed["attachments"]:
                                    if att["source_url"] not in existing_urls:
                                        rec.setdefault("attachments", []).append(att)
                                        existing_urls.add(att["source_url"])

                if page_records:
                    if preserve_ok_status and (existing_ok or existing_by_url or canon_by_url):
                        for rec in page_records:
                            rec_uid = rec["record_uid"]
                            rec_child_urls = existing_ok_urls_by_rec.get(rec_uid, [])
                            filtered_atts: List[Dict[str, Any]] = []
                            for a_idx, att in enumerate(rec.get("attachments") or []):
                                att_url_norm = encode_attachment_url((att.get("source_url") or "").strip())
                                dir_prefix = att_url_norm.rstrip("/") + "/" if att_url_norm else ""
                                if dir_prefix and any(u.startswith(dir_prefix) for u in rec_child_urls):
                                    # IIS directory already expanded into ok leaf attachments
                                    continue
                                a_uid = make_attachment_uid(
                                    rec_uid,
                                    source_url=att.get("source_url") or "",
                                    original_filename=att.get("original_filename") or "",
                                    index=a_idx,
                                    att_uid=att.get("att_uid") or "",
                                )
                                prev_row = existing_ok.get(a_uid) or (
                                    existing_by_url.get(att_url_norm) if att_url_norm else None
                                )
                                if prev_row is not None:
                                    att["download_status"] = "ok"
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
                                filtered_atts.append(att)
                            rec["attachments"] = filtered_atts

                    upsert_records(ws["root"], page_records, subsystem_code=subsystem_code)
                    scope_fetched_records += len(page_records)
                    for rec in page_records:
                        uid = rec["record_uid"]
                        seen_scan_uids.append(uid)
                        if uid not in state.completed_record_uids:
                            state.completed_record_uids.append(uid)
                    total_records_fetched = len(state.completed_record_uids)

                state.current_page = page_num
                pages_fetched_this_scope += 1
                save_crawl_state(state, state_path)

                if not page_records:
                    if state.total_pages is not None and page_num < state.total_pages:
                        state.status = "partial_scan"
                        state.last_error = (
                            f"0 records parsed on {subsystem_code} [{scope_name}] page {page_num} "
                            f"before total_pages={state.total_pages} (markers={has_known_markers})."
                        )
                        save_crawl_state(state, state_path)
                        return EXIT_ERROR, state.last_error
                    scope_complete = True
                    break
                if state.total_pages is not None and page_num >= state.total_pages:
                    scope_complete = True
                    break
                page_num += 1

            scope_expected_counts[scope_name] = (
                scope_pager_count if scope_pager_count is not None else scope_fetched_records
            )

            if scope_complete or (max_pages is None and max_records is None):
                state.completed_scopes.append(scope_name)
                state.current_page = 0
                state.total_pages = None
                save_crawl_state(state, state_path)
            else:
                all_scopes_complete = False
                break

        if (
            all_scopes_complete
            and scanned_from_start
            and max_pages is None
            and max_records is None
        ):
            inactivated = mark_missing_records_inactive(
                ws["root"],
                subsystem_code,
                seen_scan_uids,
                inactive_label="Không còn sử dụng",
            )
            if inactivated:
                logger.info(
                    "Marked %d missing %s records as 'Không còn sử dụng'.",
                    inactivated,
                    subsystem_code,
                )

        counts = self._get_subsystem_counts(db_path, ws["root"], subsystem_code)
        if is_multi_scope:
            if scope_has_pager_count:
                state.expected_count = prev_expected_total + sum(scope_expected_counts.values())
            elif state.expected_count is None or state.expected_count <= 0:
                state.expected_count = max(counts["fetched_records"], sum(scope_expected_counts.values()))
        elif state.expected_count is None or state.expected_count <= 0:
            state.expected_count = counts["fetched_records"]
        state.estimated_bytes = estimate_download_bytes(state.expected_count)
        if all_scopes_complete:
            state.status = "scanned"
            if "all_pages" not in state.completed_scopes:
                state.completed_scopes.append("all_pages")
        else:
            state.status = "partial_scan"
        save_crawl_state(state, state_path)

        self._record_crawl_run(
            db_path,
            subsystem_code,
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
                "notes": f"scopes={','.join(state.completed_scopes)}",
            },
        )
        return EXIT_OK, None

    def _download_single_leaf_file(
        self,
        ws: Dict[str, Path],
        subsystem_code: str,
        item: Dict[str, Any],
        leaf_url: str,
        leaf_filename: str,
        att_uid: str,
        dl_sess: requests.Session,
        cache_map: Dict[str, str],
        re_downloaded_urls: Dict[str, str],
        url_meta_cache: Dict[str, Tuple[str, str]],
        global_url_cache: Dict[str, str],
        resp_obj: Optional[requests.Response] = None,
        failed_url_cache: Optional[Dict[str, Tuple[Optional[int], str]]] = None,
        url_to_canon: Optional[Dict[str, Dict[str, Any]]] = None,
        run_url_to_canon: Optional[Dict[str, Dict[str, Any]]] = None,
        sha_size_to_canon: Optional[Dict[Tuple[str, int], Tuple[str, str]]] = None,
        used_relpaths: Optional[set[str]] = None,
        reuse_relpath: str = "",
    ) -> Tuple[int, Optional[str]]:
        """Download or canonical-link a single leaf file into `shared_files/` vault."""
        db_path = ws["db_path"]
        storage_root = ws["root"].resolve()
        record_uid = item["record_uid"]
        sha_map = sha_size_to_canon if sha_size_to_canon is not None else {}
        used_rels = used_relpaths if used_relpaths is not None else set()

        def _persist_ok(rel_p: str, f_size: int, sha_val: str, etag_v: str, lm_v: str, cuid: str) -> None:
            with contextlib.closing(_connect_db(db_path)) as conn:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO attachments (
                            att_uid, subsystem_code, record_uid, original_filename, local_relpath,
                            file_ext, file_size, sha256, source_url, remote_etag,
                            remote_last_modified, canonical_uid, ever_downloaded,
                            download_status, http_status, error_message, downloaded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'ok', 200, '', ?)
                        ON CONFLICT(att_uid) DO UPDATE SET
                            local_relpath = excluded.local_relpath,
                            file_ext = excluded.file_ext,
                            file_size = excluded.file_size,
                            sha256 = excluded.sha256,
                            source_url = excluded.source_url,
                            remote_etag = excluded.remote_etag,
                            remote_last_modified = excluded.remote_last_modified,
                            canonical_uid = CASE
                                WHEN excluded.canonical_uid != '' THEN excluded.canonical_uid
                                ELSE attachments.canonical_uid
                            END,
                            ever_downloaded = 1,
                            download_status = 'ok',
                            http_status = 200,
                            error_message = '',
                            downloaded_at = excluded.downloaded_at
                        """,
                        (
                            att_uid,
                            subsystem_code,
                            record_uid,
                            leaf_filename,
                            rel_p,
                            Path(rel_p).suffix.lower(),
                            f_size,
                            sha_val,
                            leaf_url,
                            etag_v,
                            lm_v,
                            cuid,
                            _utc_now_iso(),
                        ),
                    )

        # Tier 1: Normalized URL hit (0ms, 0 sleep, 0 hardlink/copy)
        canon_entry = None
        if resp_obj is None:
            if url_to_canon is not None and leaf_url in url_to_canon:
                canon_entry = url_to_canon[leaf_url]
            elif leaf_url in cache_map:
                c_rel = cache_map[leaf_url]
                canon_entry = {
                    "canonical_uid": "",
                    "canonical_relpath": c_rel,
                    "size_bytes": 0,
                    "sha256": "",
                    "etag": url_meta_cache.get(leaf_url, ("", ""))[0],
                    "last_modified": url_meta_cache.get(leaf_url, ("", ""))[1],
                }
        if resp_obj is None and canon_entry is not None:
            canon_rel = (canon_entry.get("canonical_relpath") or "").strip()
            cached_abs = _resolve_under_root(storage_root, canon_rel) if canon_rel else None
            if cached_abs is not None and cached_abs.is_file():
                f_size = int(canon_entry.get("size_bytes") or 0) or cached_abs.stat().st_size
                sha_val = (canon_entry.get("sha256") or "").strip().lower() or _sha256_file(cached_abs)
                cuid = (canon_entry.get("canonical_uid") or "").strip()
                etag_v = (canon_entry.get("etag") or "").strip() or url_meta_cache.get(leaf_url, ("", ""))[0]
                lm_v = (canon_entry.get("last_modified") or "").strip() or url_meta_cache.get(leaf_url, ("", ""))[1]
                _persist_ok(canon_rel, f_size, sha_val, etag_v, lm_v, cuid)
                return EXIT_OK, None

        opened_here = False
        if resp_obj is None:
            if failed_url_cache is not None and leaf_url in failed_url_cache:
                return EXIT_ERROR, failed_url_cache[leaf_url][1]
            try:
                resp_obj = self._http_request(
                    dl_sess,
                    "GET",
                    leaf_url,
                    stream=True,
                    timeout=60,
                    allow_redirects=(not _is_intramart_host(leaf_url)),
                )
                opened_here = True
            except requests.RequestException as exc:
                return EXIT_ERROR, str(exc)

        tmp_part_path = _shared_tmp_dir(storage_root) / f"{att_uid[:16]}_{os.getpid()}.part"
        try:
            sc = int(getattr(resp_obj, "status_code", 0) or 0)
            hdrs = dict(getattr(resp_obj, "headers", {}) or {})
            lowered_hdrs = {str(k).lower(): str(v).strip() for k, v in hdrs.items() if v is not None}
            if sc in (401, 403) or (
                sc in (301, 302, 303, 307, 308)
                and is_session_expired_response(sc, "", headers=hdrs)
            ):
                return EXIT_SESSION_EXPIRED, f"HTTP {sc} on {leaf_url}"
            if sc != 200:
                if failed_url_cache is not None and (
                    sc in (404, 410) or sc >= 500 or not _is_intramart_host(leaf_url)
                ):
                    failed_url_cache[leaf_url] = (sc, f"HTTP {sc}")
                return EXIT_ERROR, f"HTTP {sc}"

            ct_leaf = str(lowered_hdrs.get("content-type") or "").lower()
            if _is_intramart_host(leaf_url) and "html" in ct_leaf:
                body_lower_leaf = (getattr(resp_obj, "text", "") or "").lower()
                if any(m in body_lower_leaf for m in _INTRAMART_ATTACHMENT_LOGIN_MARKERS):
                    return EXIT_SESSION_EXPIRED, f"Session expired (login HTML) on {leaf_url}"

            tmp_part_path.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            total_written = 0
            with tmp_part_path.open("wb") as fh:
                if hasattr(resp_obj, "iter_content"):
                    for chunk in resp_obj.iter_content(chunk_size=65536):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        hasher.update(chunk)
                        total_written += len(chunk)
                else:
                    raw_bytes = getattr(resp_obj, "content", b"") or b""
                    fh.write(raw_bytes)
                    hasher.update(raw_bytes)
                    total_written = len(raw_bytes)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass

            etag_v = lowered_hdrs.get("etag", "")
            lm_v = lowered_hdrs.get("last-modified", "")
            sha_val = hasher.hexdigest()

            cuid, target_rel = _commit_tmp_to_canonical_vault(
                db_path,
                storage_root,
                tmp_part_path,
                source_url=leaf_url,
                original_filename=leaf_filename,
                subsystem_code=subsystem_code,
                category_hint=str(item.get("category") or ""),
                sha256_hex=sha_val,
                size_bytes=total_written,
                etag=etag_v,
                last_modified=lm_v,
                sha_size_to_canon=sha_map,
                used_relpaths=used_rels,
                reuse_relpath=reuse_relpath,
            )

            entry = {
                "canonical_uid": cuid,
                "canonical_relpath": target_rel,
                "size_bytes": total_written,
                "sha256": sha_val,
                "etag": etag_v,
                "last_modified": lm_v,
            }
            if url_to_canon is not None:
                url_to_canon[leaf_url] = entry
            if run_url_to_canon is not None:
                run_url_to_canon[leaf_url] = entry
            global_url_cache[leaf_url] = target_rel
            re_downloaded_urls[leaf_url] = target_rel
            url_meta_cache[leaf_url] = (etag_v, lm_v)
            _persist_ok(target_rel, total_written, sha_val, etag_v, lm_v, cuid)
            return EXIT_OK, None
        except Exception as exc:
            if tmp_part_path.exists():
                try:
                    tmp_part_path.unlink()
                except OSError:
                    pass
            return EXIT_ERROR, f"Write error: {exc}"
        finally:
            if opened_here and hasattr(resp_obj, "close"):
                try:
                    resp_obj.close()
                except Exception:
                    pass

    def _expand_and_download_directory(
        self,
        ws: Dict[str, Path],
        subsystem_code: str,
        item: Dict[str, Any],
        dir_url: str,
        dir_html: str,
        dl_sess: requests.Session,
        cache_map: Dict[str, str],
        re_downloaded_urls: Dict[str, str],
        url_meta_cache: Dict[str, Tuple[str, str]],
        global_url_cache: Dict[str, str],
        depth: int = 0,
        visited: Optional[set[str]] = None,
        failed_url_cache: Optional[Dict[str, Tuple[Optional[int], str]]] = None,
        url_to_canon: Optional[Dict[str, Dict[str, Any]]] = None,
        run_url_to_canon: Optional[Dict[str, Dict[str, Any]]] = None,
        sha_size_to_canon: Optional[Dict[Tuple[str, int], Tuple[str, str]]] = None,
        used_relpaths: Optional[set[str]] = None,
    ) -> Tuple[int, int, int, Optional[str]]:
        """Recursively expand IIS directory listings up to MAX_DIR_DEPTH and download leaf files."""
        if visited is None:
            visited = set()
        if dir_url in visited or depth >= MAX_DIR_DEPTH:
            return EXIT_OK, 0, 0, None
        visited.add(dir_url)

        child_urls = parse_iis_directory_links(dir_url, dir_html)
        dl_ok = 0
        dl_fail = 0
        db_path = ws["db_path"]
        record_uid = item["record_uid"]

        for child_idx, child_url in enumerate(child_urls):
            if failed_url_cache is not None and child_url in failed_url_cache:
                cached_sc, cached_err = failed_url_cache[child_url]
                dl_fail += 1
                leaf_name = _derive_filename_from_url(child_url, "", child_idx)
                child_att_uid = make_attachment_uid(
                    record_uid, source_url=child_url, original_filename=leaf_name, index=child_idx
                )
                with contextlib.closing(_connect_db(db_path)) as conn:
                    with conn:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO attachments (
                                att_uid, subsystem_code, record_uid, original_filename,
                                source_url, download_status, http_status, error_message
                            ) VALUES (?, ?, ?, ?, ?, 'failed', ?, ?)
                            """,
                            (child_att_uid, subsystem_code, record_uid, leaf_name, child_url, cached_sc, cached_err),
                        )
                continue

            # Tier 1 fast canonical hit without issuing HTTP GET
            if (url_to_canon is not None and child_url in url_to_canon) or (child_url in cache_map):
                leaf_name = _derive_filename_from_url(child_url, "", child_idx)
                child_att_uid = make_attachment_uid(
                    record_uid, source_url=child_url, original_filename=leaf_name, index=child_idx
                )
                rc, err = self._download_single_leaf_file(
                    ws=ws,
                    subsystem_code=subsystem_code,
                    item=item,
                    leaf_url=child_url,
                    leaf_filename=leaf_name,
                    att_uid=child_att_uid,
                    dl_sess=dl_sess,
                    cache_map=cache_map,
                    re_downloaded_urls=re_downloaded_urls,
                    url_meta_cache=url_meta_cache,
                    global_url_cache=global_url_cache,
                    failed_url_cache=failed_url_cache,
                    url_to_canon=url_to_canon,
                    run_url_to_canon=run_url_to_canon,
                    sha_size_to_canon=sha_size_to_canon,
                    used_relpaths=used_relpaths,
                )
                if rc == EXIT_OK:
                    dl_ok += 1
                else:
                    dl_fail += 1
                    with contextlib.closing(_connect_db(db_path)) as conn:
                        with conn:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO attachments (
                                    att_uid, subsystem_code, record_uid, original_filename,
                                    source_url, download_status, error_message
                                ) VALUES (?, ?, ?, ?, ?, 'failed', ?)
                                """,
                                (child_att_uid, subsystem_code, record_uid, leaf_name, child_url, err or "Canonical link failed"),
                            )
                continue

            try:
                resp = self._http_request(
                    dl_sess,
                    "GET",
                    child_url,
                    stream=True,
                    timeout=60,
                    allow_redirects=True,
                )
            except requests.RequestException as exc:
                dl_fail += 1
                leaf_name = _derive_filename_from_url(child_url, "", child_idx)
                child_att_uid = make_attachment_uid(
                    record_uid, source_url=child_url, original_filename=leaf_name, index=child_idx
                )
                with contextlib.closing(_connect_db(db_path)) as conn:
                    with conn:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO attachments (
                                att_uid, subsystem_code, record_uid, original_filename,
                                source_url, download_status, error_message
                            ) VALUES (?, ?, ?, ?, ?, 'failed', ?)
                            """,
                            (child_att_uid, subsystem_code, record_uid, leaf_name, child_url, str(exc)),
                        )
                continue

            try:
                sc = int(getattr(resp, "status_code", 0) or 0)
                hdrs = dict(getattr(resp, "headers", {}) or {})
                ct = str(hdrs.get("Content-Type") or hdrs.get("content-type") or "").lower()
                if sc in (401, 403):
                    return EXIT_SESSION_EXPIRED, dl_ok, dl_fail, f"HTTP {sc} on {child_url}"
                if sc != 200:
                    if failed_url_cache is not None and (sc in (404, 410) or sc >= 500 or not _is_intramart_host(child_url)):
                        failed_url_cache[child_url] = (sc, f"HTTP {sc}")
                    dl_fail += 1
                    leaf_name = _derive_filename_from_url(child_url, "", child_idx)
                    child_att_uid = make_attachment_uid(
                        record_uid, source_url=child_url, original_filename=leaf_name, index=child_idx
                    )
                    with contextlib.closing(_connect_db(db_path)) as conn:
                        with conn:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO attachments (
                                    att_uid, subsystem_code, record_uid, original_filename,
                                    source_url, download_status, http_status, error_message
                                ) VALUES (?, ?, ?, ?, ?, 'failed', ?, ?)
                                """,
                                (
                                    child_att_uid,
                                    subsystem_code,
                                    record_uid,
                                    leaf_name,
                                    child_url,
                                    sc,
                                    f"HTTP {sc}",
                                ),
                            )
                    continue

                final_url = encode_attachment_url(getattr(resp, "url", None) or child_url)
                if "html" in ct or "text/plain" in ct or not ct:
                    child_text = getattr(resp, "text", "") or ""
                    if is_iis_directory_listing(ct, child_text):
                        if depth + 1 < MAX_DIR_DEPTH:
                            sub_rc, sub_ok, sub_fail, sub_err = self._expand_and_download_directory(
                                ws=ws,
                                subsystem_code=subsystem_code,
                                item=item,
                                dir_url=final_url,
                                dir_html=child_text,
                                dl_sess=dl_sess,
                                cache_map=cache_map,
                                re_downloaded_urls=re_downloaded_urls,
                                url_meta_cache=url_meta_cache,
                                global_url_cache=global_url_cache,
                                depth=depth + 1,
                                visited=visited,
                                failed_url_cache=failed_url_cache,
                                url_to_canon=url_to_canon,
                                run_url_to_canon=run_url_to_canon,
                                sha_size_to_canon=sha_size_to_canon,
                                used_relpaths=used_relpaths,
                            )
                            dl_ok += sub_ok
                            dl_fail += sub_fail
                            if sub_rc == EXIT_SESSION_EXPIRED:
                                return sub_rc, dl_ok, dl_fail, sub_err
                        continue

                leaf_name = _derive_filename_from_url(final_url, "", child_idx)
                child_att_uid = make_attachment_uid(
                    record_uid, source_url=final_url, original_filename=leaf_name, index=child_idx
                )
                rc, err = self._download_single_leaf_file(
                    ws=ws,
                    subsystem_code=subsystem_code,
                    item=item,
                    leaf_url=final_url,
                    leaf_filename=leaf_name,
                    att_uid=child_att_uid,
                    dl_sess=dl_sess,
                    cache_map=cache_map,
                    re_downloaded_urls=re_downloaded_urls,
                    url_meta_cache=url_meta_cache,
                    global_url_cache=global_url_cache,
                    resp_obj=resp,
                    failed_url_cache=failed_url_cache,
                    url_to_canon=url_to_canon,
                    run_url_to_canon=run_url_to_canon,
                    sha_size_to_canon=sha_size_to_canon,
                    used_relpaths=used_relpaths,
                )
                if rc == EXIT_SESSION_EXPIRED:
                    return EXIT_SESSION_EXPIRED, dl_ok, dl_fail, err
                if rc == EXIT_OK:
                    dl_ok += 1
                else:
                    dl_fail += 1
                    with contextlib.closing(_connect_db(db_path)) as conn:
                        with conn:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO attachments (
                                    att_uid, subsystem_code, record_uid, original_filename,
                                    source_url, download_status, error_message
                                ) VALUES (?, ?, ?, ?, ?, 'failed', ?)
                                """,
                                (child_att_uid, subsystem_code, record_uid, leaf_name, final_url, err or "Download failed"),
                            )
            finally:
                if hasattr(resp, "close"):
                    try:
                        resp.close()
                    except Exception:
                        pass

        return EXIT_OK, dl_ok, dl_fail, None

    def _download_subsystem_attachments(
        self,
        subsystem_code: str,
        ws: Dict[str, Path],
        state: CrawlState,
        incremental: bool = True,
        limit: Optional[int] = None,
        include_existing_ok: bool = True,
        skip_vdm_attachments: bool = False,
        run_url_to_canon: Optional[Dict[str, Dict[str, Any]]] = None,
        head_cache: Optional[Dict[str, Dict[str, Any]]] = None,
        failed_url_cache: Optional[Dict[str, Tuple[Optional[int], str]]] = None,
        update_file_mode: str = "new_only",
        redownload_uids: Optional[Sequence[str]] = None,
    ) -> Tuple[int, int, int, int, Optional[str]]:
        db_path = ws["db_path"]
        storage_root = ws["root"].resolve()
        state_path = self._state_path(ws, subsystem_code)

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
            global_url_cache, url_meta_cache = self._seed_global_url_cache(db_path, storage_root)
            for k, v in list(state.url_cache.items()):
                resolved = _resolve_under_root(storage_root, v)
                if resolved is not None and resolved.is_file():
                    rel_posix = resolved.relative_to(storage_root).as_posix()
                    global_url_cache.setdefault(k, rel_posix)
                    if rel_posix.startswith(f"{SHARED_FILES_DIRNAME}/"):
                        used_relpaths.add(rel_posix)
                    url_to_canon.setdefault(
                        k,
                        {
                            "canonical_uid": "",
                            "canonical_relpath": rel_posix,
                            "size_bytes": 0,
                            "sha256": "",
                            "etag": url_meta_cache.get(k, ("", ""))[0],
                            "last_modified": url_meta_cache.get(k, ("", ""))[1],
                        },
                    )
            state.url_cache = global_url_cache
            all_items = self._load_subsystem_attachments(
                db_path,
                storage_root,
                subsystem_code,
                include_existing_ok=include_existing_ok,
            )
        else:
            url_to_canon = {}
            sha_size_to_canon = {}
            global_url_cache = {}
            url_meta_cache = {}
            state.url_cache = {}
            all_items = self._load_subsystem_attachments(
                db_path,
                storage_root,
                subsystem_code,
                include_existing_ok=True,
            )

        if limit is not None:
            all_items = all_items[: max(0, int(limit))]

        file_sess = self._get_file_session()
        if head_cache is None:
            head_cache = {}
        re_downloaded_urls: Dict[str, str] = {}
        if run_url_to_canon is None:
            run_url_to_canon = {}
        if failed_url_cache is None:
            failed_url_cache = {}
        downloaded_now = 0
        failed_now = 0
        skipped_unchanged = 0
        cache_hits = 0
        neg_hits = 0
        total_items = len(all_items)
        current_idx = 0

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

        try:
            for idx, item in enumerate(all_items):
                current_idx = idx
                if idx > 0 and idx % 250 == 0:
                    state.url_cache = global_url_cache
                    state.pending_items = []
                    save_crawl_state(state, state_path)

                if idx > 0 and idx % 100 == 0:
                    logger.info(
                        "%s attachment progress: %d/%d (downloaded=%d, failed=%d, skipped_unchanged=%d, cache_hits=%d, neg_hits=%d)",
                        subsystem_code,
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
                        db_path, att_uid=att_uid, download_status="failed", error_message="Empty source_url"
                    )
                    continue

                if (item.get("doc_status") or "").strip() == "Không còn sử dụng" and not is_uid_selected:
                    skipped_unchanged += 1
                    continue

                is_im = _is_intramart_host(url)
                if skip_vdm_attachments and is_im:
                    continue
                dl_sess = self.session if (is_im and self.session is not None) else file_sess

                if effective_mode == "selective" and is_uid_selected:
                    if url in run_url_to_canon or (raw_url and raw_url in run_url_to_canon):
                        sel_key = url if url in run_url_to_canon else raw_url
                        rc_rep, err_rep = self._download_single_leaf_file(
                            ws=ws,
                            subsystem_code=subsystem_code,
                            item=item,
                            leaf_url=sel_key,
                            leaf_filename=orig_name,
                            att_uid=att_uid,
                            dl_sess=dl_sess,
                            cache_map=re_downloaded_urls,
                            re_downloaded_urls=re_downloaded_urls,
                            url_meta_cache=url_meta_cache,
                            global_url_cache=global_url_cache,
                            failed_url_cache=failed_url_cache,
                            url_to_canon=run_url_to_canon,
                            run_url_to_canon=run_url_to_canon,
                            sha_size_to_canon=sha_size_to_canon,
                            used_relpaths=used_relpaths,
                        )
                        if rc_rep == EXIT_OK:
                            downloaded_now += 1
                            cache_hits += 1
                        else:
                            failed_now += 1
                            self._update_attachment_status(
                                db_path, att_uid=att_uid, download_status="failed", error_message=err_rep or ""
                            )
                        continue
                    url_to_canon.pop(url, None)
                    global_url_cache.pop(url, None)
                    if raw_url:
                        url_to_canon.pop(raw_url, None)
                        global_url_cache.pop(raw_url, None)
                elif effective_mode in ("new_only", "selective") and effective_inc:
                    if is_ever_dl:
                        if is_existing_ok:
                            skipped_unchanged += 1
                            continue
                        if (
                            url in url_to_canon
                            or (raw_url and raw_url in url_to_canon)
                            or url in global_url_cache
                            or (raw_url and raw_url in global_url_cache)
                        ):
                            cache_key_e = (
                                url if (url in url_to_canon or url in global_url_cache) else raw_url
                            )
                            rc_e, err_e = self._download_single_leaf_file(
                                ws=ws,
                                subsystem_code=subsystem_code,
                                item=item,
                                leaf_url=cache_key_e,
                                leaf_filename=orig_name,
                                att_uid=att_uid,
                                dl_sess=dl_sess,
                                cache_map=global_url_cache,
                                re_downloaded_urls=re_downloaded_urls,
                                url_meta_cache=url_meta_cache,
                                global_url_cache=global_url_cache,
                                failed_url_cache=failed_url_cache,
                                url_to_canon=url_to_canon,
                                run_url_to_canon=run_url_to_canon,
                                sha_size_to_canon=sha_size_to_canon,
                                used_relpaths=used_relpaths,
                            )
                            if rc_e == EXIT_OK:
                                downloaded_now += 1
                                cache_hits += 1
                                continue
                        # Moved off disk with ever_downloaded=1 -> skip cleanly without failing or re-downloading
                        skipped_unchanged += 1
                        continue
                elif effective_inc and effective_mode == "check_changed" and is_existing_ok:
                    if url in run_url_to_canon:
                        rc_rep, err_rep = self._download_single_leaf_file(
                            ws=ws,
                            subsystem_code=subsystem_code,
                            item=item,
                            leaf_url=url,
                            leaf_filename=orig_name,
                            att_uid=att_uid,
                            dl_sess=dl_sess,
                            cache_map=re_downloaded_urls,
                            re_downloaded_urls=re_downloaded_urls,
                            url_meta_cache=url_meta_cache,
                            global_url_cache=global_url_cache,
                            failed_url_cache=failed_url_cache,
                            url_to_canon=run_url_to_canon,
                            run_url_to_canon=run_url_to_canon,
                            sha_size_to_canon=sha_size_to_canon,
                            used_relpaths=used_relpaths,
                        )
                        if rc_rep == EXIT_OK:
                            downloaded_now += 1
                            cache_hits += 1
                        else:
                            failed_now += 1
                            self._update_attachment_status(
                                db_path, att_uid=att_uid, download_status="failed", error_message=err_rep or ""
                            )
                        continue

                    head_info = self._check_url_head(url, dl_sess, head_cache)
                    if head_info.get("session_expired"):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired (HEAD {head_info.get('status_code')}) on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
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
                                remote_etag=remote_etag or None,
                                remote_last_modified=remote_lm or None,
                            )
                        skipped_unchanged += 1
                        continue

                    existing_canon = url_to_canon.get(url) or (url_to_canon.get(raw_url) if raw_url else None)
                    if existing_canon and head_info.get("status_code") == 200:
                        canon_relp = (existing_canon.get("canonical_relpath") or "").strip()
                        canon_path = _resolve_under_root(storage_root, canon_relp) if canon_relp else None
                        if canon_path is not None and canon_path.is_file():
                            canon_etag = (existing_canon.get("etag") or "").strip()
                            canon_lm = (existing_canon.get("last_modified") or "").strip()
                            canon_size = int(existing_canon.get("size_bytes") or 0)
                            size_ok = (remote_cl is None or canon_size <= 0 or int(remote_cl) == canon_size)
                            canon_matches_head = False
                            if remote_etag and canon_etag:
                                canon_matches_head = (canon_etag == remote_etag) and size_ok
                            elif remote_lm and canon_lm:
                                canon_matches_head = (canon_lm == remote_lm) and size_ok
                            if canon_matches_head and (existing_canon.get("canonical_uid") or "") != (item.get("canonical_uid") or ""):
                                cache_key_c = url if url in url_to_canon else raw_url
                                rc_c, err_c = self._download_single_leaf_file(
                                    ws=ws,
                                    subsystem_code=subsystem_code,
                                    item=item,
                                    leaf_url=cache_key_c,
                                    leaf_filename=orig_name,
                                    att_uid=att_uid,
                                    dl_sess=dl_sess,
                                    cache_map=global_url_cache,
                                    re_downloaded_urls=re_downloaded_urls,
                                    url_meta_cache=url_meta_cache,
                                    global_url_cache=global_url_cache,
                                    failed_url_cache=failed_url_cache,
                                    url_to_canon=url_to_canon,
                                    run_url_to_canon=run_url_to_canon,
                                    sha_size_to_canon=sha_size_to_canon,
                                    used_relpaths=used_relpaths,
                                )
                                if rc_c == EXIT_OK:
                                    downloaded_now += 1
                                    cache_hits += 1
                                else:
                                    failed_now += 1
                                    self._update_attachment_status(
                                        db_path, att_uid=att_uid, download_status="failed", error_message=err_c or ""
                                    )
                                continue

                    url_to_canon.pop(url, None)
                    global_url_cache.pop(url, None)
                    if raw_url:
                        url_to_canon.pop(raw_url, None)
                        global_url_cache.pop(raw_url, None)
                    old_sha = (item.get("sha256") or "").strip().lower()
                    if old_sha and stored_size is not None:
                        sha_size_to_canon.pop((old_sha, int(stored_size)), None)

                tier1_canon = run_url_to_canon if (not effective_inc or is_uid_selected) else url_to_canon
                cache_map = re_downloaded_urls if (not effective_inc or is_uid_selected) else global_url_cache
                if (
                    url in tier1_canon
                    or (raw_url and raw_url in tier1_canon)
                    or url in cache_map
                    or (raw_url and raw_url in cache_map)
                ):
                    cache_key = url if (url in tier1_canon or url in cache_map) else raw_url
                    rc_hl, err_hl = self._download_single_leaf_file(
                        ws=ws,
                        subsystem_code=subsystem_code,
                        item=item,
                        leaf_url=cache_key,
                        leaf_filename=orig_name,
                        att_uid=att_uid,
                        dl_sess=dl_sess,
                        cache_map=cache_map,
                        re_downloaded_urls=re_downloaded_urls,
                        url_meta_cache=url_meta_cache,
                        global_url_cache=global_url_cache,
                        failed_url_cache=failed_url_cache,
                        url_to_canon=tier1_canon,
                        run_url_to_canon=run_url_to_canon,
                        sha_size_to_canon=sha_size_to_canon,
                        used_relpaths=used_relpaths,
                    )
                    if rc_hl == EXIT_OK:
                        downloaded_now += 1
                        cache_hits += 1
                    else:
                        failed_now += 1
                        self._update_attachment_status(
                            db_path, att_uid=att_uid, download_status="failed", error_message=err_hl or ""
                        )
                    continue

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

                # HTTP GET (allow redirects on 192.168.40.23 so folder URLs expand cleanly)
                try:
                    resp = self._http_request(
                        dl_sess,
                        "GET",
                        url,
                        stream=True,
                        timeout=60,
                        allow_redirects=(not is_im),
                    )
                except requests.RequestException as exc:
                    failed_now += 1
                    self._update_attachment_status(
                        db_path, att_uid=att_uid, download_status="failed", error_message=str(exc)
                    )
                    continue

                try:
                    sc = int(getattr(resp, "status_code", 0) or 0)
                    hdrs = dict(getattr(resp, "headers", {}) or {})
                    ct = str(hdrs.get("Content-Type") or hdrs.get("content-type") or "").lower()

                    if sc in (401, 403) or (
                        sc in (301, 302, 303, 307, 308)
                        and is_session_expired_response(sc, "", headers=hdrs)
                    ):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired/unauthorized (HTTP {sc}) on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
                        return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    if sc != 200:
                        if sc in (404, 410) or sc >= 500 or not is_im:
                            failed_url_cache[url] = (sc, f"HTTP {sc}")
                            if raw_url:
                                failed_url_cache[raw_url] = (sc, f"HTTP {sc}")
                        failed_now += 1
                        self._update_attachment_status(
                            db_path,
                            att_uid=att_uid,
                            download_status="failed",
                            http_status=sc,
                            error_message=f"HTTP {sc}",
                        )
                        continue

                    if is_im and "html" in ct:
                        body_lower = (getattr(resp, "text", "") or "").lower()
                        if any(marker in body_lower for marker in _INTRAMART_ATTACHMENT_LOGIN_MARKERS) or (
                            not body_lower.strip() and self._probe_session_expired(subsystem_code)
                        ):
                            state.status = "paused_session_expired"
                            state.last_error = f"Session expired (login HTML) on {url}"
                            state.pending_items = all_items[idx:]
                            save_crawl_state(state, state_path)
                            return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    if (
                        is_im
                        and str(hdrs.get("Content-Length") or hdrs.get("content-length") or "").strip() == "0"
                        and self._probe_session_expired(subsystem_code)
                    ):
                        state.status = "paused_session_expired"
                        state.last_error = f"Session expired (0-byte response + expired landing probe) on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
                        return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error

                    # Detect IIS directory listing & expand recursively up to MAX_DIR_DEPTH
                    # Check content-type BEFORE accessing resp.text so binary streams are never buffered
                    if not is_im and ("html" in ct or "text/plain" in ct or not ct):
                        dir_html = getattr(resp, "text", "") or ""
                        if is_iis_directory_listing(ct, dir_html):
                            final_dir_url = encode_attachment_url(getattr(resp, "url", None) or url)
                            exp_rc, exp_ok, exp_fail, exp_err = self._expand_and_download_directory(
                                ws=ws,
                                subsystem_code=subsystem_code,
                                item=item,
                                dir_url=final_dir_url,
                                dir_html=dir_html,
                                dl_sess=dl_sess,
                                cache_map=cache_map,
                                re_downloaded_urls=re_downloaded_urls,
                                url_meta_cache=url_meta_cache,
                                global_url_cache=global_url_cache,
                                depth=0,
                                failed_url_cache=failed_url_cache,
                                url_to_canon=url_to_canon,
                                run_url_to_canon=run_url_to_canon,
                                sha_size_to_canon=sha_size_to_canon,
                                used_relpaths=used_relpaths,
                            )
                            downloaded_now += exp_ok
                            failed_now += exp_fail
                            if exp_rc == EXIT_SESSION_EXPIRED:
                                state.status = "paused_session_expired"
                                state.last_error = exp_err or "Session expired during IIS directory expansion"
                                state.pending_items = all_items[idx:]
                                save_crawl_state(state, state_path)
                                return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error
                            # Remove placeholder directory row once expanded cleanly
                            with contextlib.closing(_connect_db(db_path)) as conn:
                                with conn:
                                    conn.execute("DELETE FROM attachments WHERE att_uid = ?", (att_uid,))
                            continue

                    rc_dl, err_dl = self._download_single_leaf_file(
                        ws=ws,
                        subsystem_code=subsystem_code,
                        item=item,
                        leaf_url=url,
                        leaf_filename=orig_name,
                        att_uid=att_uid,
                        dl_sess=dl_sess,
                        cache_map=cache_map,
                        re_downloaded_urls=re_downloaded_urls,
                        url_meta_cache=url_meta_cache,
                        global_url_cache=global_url_cache,
                        resp_obj=resp,
                        failed_url_cache=failed_url_cache,
                        url_to_canon=url_to_canon,
                        run_url_to_canon=run_url_to_canon,
                        sha_size_to_canon=sha_size_to_canon,
                        used_relpaths=used_relpaths,
                        reuse_relpath=(item.get("local_relpath") or "") if (is_existing_ok or not effective_inc or is_uid_selected) else "",
                    )
                    if rc_dl == EXIT_SESSION_EXPIRED:
                        state.status = "paused_session_expired"
                        state.last_error = err_dl or f"Session expired on {url}"
                        state.pending_items = all_items[idx:]
                        save_crawl_state(state, state_path)
                        return EXIT_SESSION_EXPIRED, downloaded_now, failed_now, skipped_unchanged, state.last_error
                    if rc_dl == EXIT_OK:
                        ever_dl_urls.add(url)
                        if raw_url:
                            ever_dl_urls.add(raw_url)
                        if raw_url and url in url_to_canon:
                            url_to_canon[raw_url] = url_to_canon[url]
                            run_url_to_canon[raw_url] = url_to_canon[url]
                            global_url_cache[raw_url] = url_to_canon[url]["canonical_relpath"]
                        downloaded_now += 1
                    else:
                        failed_now += 1
                        self._update_attachment_status(
                            db_path,
                            att_uid=att_uid,
                            download_status="failed",
                            error_message=err_dl or "Download failed",
                        )
                finally:
                    if hasattr(resp, "close"):
                        try:
                            resp.close()
                        except Exception:
                            pass
        except Exception as exc:
            state.status = "error"
            state.last_error = f"Unexpected error during attachment download: {exc}"
            state.url_cache = global_url_cache
            state.pending_items = all_items[current_idx:]
            save_crawl_state(state, state_path)
            raise

        state.url_cache = global_url_cache
        state.pending_items = []
        save_crawl_state(state, state_path)
        return EXIT_OK, downloaded_now, failed_now, skipped_unchanged, None

    def run(
        self,
        part: str = "all",
        mode: str = "crawl",
        limit: Optional[int] = None,
        max_pages: Optional[int] = None,
        incremental: Optional[bool] = None,
        skip_detail_popups: Optional[bool] = None,
        skip_scan: Optional[bool] = None,
        skip_vdm_attachments: Optional[bool] = None,
        run_id: Optional[str] = None,
        update_file_mode: Optional[str] = None,
        redownload_uids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        mode_norm = (mode or "crawl").strip().lower()
        valid_modes = ("check", "scan-pages", "crawl", "update", "resume", "reconcile")
        if mode_norm not in valid_modes:
            raise ValueError(f"Unsupported mode {mode!r}; expected one of {valid_modes}")

        part_codes = self.resolve_parts(part)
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
        effective_skip_popups = (
            self.skip_detail_popups if skip_detail_popups is None else bool(skip_detail_popups)
        )
        effective_skip_scan = self.skip_scan if skip_scan is None else bool(skip_scan)
        effective_skip_vdm = (
            self.skip_vdm_attachments if skip_vdm_attachments is None else bool(skip_vdm_attachments)
        )
        effective_max_pages = max_pages if max_pages is not None else self.max_pages
        effective_limit = limit if limit is not None else self.limit

        if mode_norm == "check":
            pre = self.preflight(part_codes)
            return {
                "mode": "check",
                "parts": part_codes,
                "status": "ok" if pre["sufficient"] else "insufficient_disk",
                "exit_code": EXIT_OK if pre["sufficient"] else EXIT_DISK_INSUFFICIENT,
                **pre,
            }

        if mode_norm == "reconcile":
            db_path = init_catalog_db(self.storage_dir)
            part_exports: Dict[str, Any] = {}
            for code in part_codes:
                ensure_subsystem_workspace(self.storage_dir, code)
                part_exports[code] = export_subsystem_outputs(self.storage_dir, code)
            all_export = export_all_parts_outputs(self.storage_dir)
            return {
                "mode": "reconcile",
                "parts": part_codes,
                "status": "ok",
                "exit_code": EXIT_OK,
                "db_path": str(db_path),
                "part_exports": part_exports,
                "all_parts_export": all_export,
            }

        if self.session is None and not (effective_skip_scan and effective_skip_vdm):
            raise ValueError(
                f"Mode '{mode_norm}' requires an authenticated Intramart session."
            )

        pre = self.preflight(part_codes)
        if not pre["sufficient"] and self.min_free_gb > 0:
            return {
                "mode": mode_norm,
                "parts": part_codes,
                "status": "insufficient_disk",
                "exit_code": EXIT_DISK_INSUFFICIENT,
                **pre,
            }

        per_part_results: Dict[str, Any] = {}
        overall_rc = EXIT_OK
        shared_run_url_to_canon: Dict[str, Dict[str, Any]] = {}
        shared_head_cache: Dict[str, Dict[str, Any]] = {}
        shared_failed_url_cache: Dict[str, Tuple[Optional[int], str]] = {}

        for code in part_codes:
            ws = ensure_subsystem_workspace(self.storage_dir, code)
            db_path = ws["db_path"]
            state_path = self._state_path(ws, code)
            existing_state = load_crawl_state(state_path)

            if mode_norm == "resume" and existing_state is not None:
                pre_counts = self._get_subsystem_counts(db_path, ws["root"], code)
                if (
                    existing_state.status == "completed"
                    and "download_attachments" in existing_state.completed_scopes
                    and pre_counts["pending_files"] == 0
                    and pre_counts["failed_files"] == 0
                    and pre_counts["missing_on_disk"] == 0
                ):
                    part_export = export_subsystem_outputs(self.storage_dir, code)
                    per_part_results[code] = {
                        "status": "completed",
                        "exit_code": EXIT_OK,
                        "skipped_completed": True,
                        "run_downloaded": 0,
                        "run_failed": 0,
                        "skipped_unchanged": pre_counts["downloaded_files"],
                        "last_error": "",
                        **pre_counts,
                        "export": part_export,
                    }
                    continue

                state = existing_state
                if run_id:
                    state.run_id = f"{run_id}_{code}"
                state.status = "running"
                state.last_error = ""
                state.pending_items = []
            else:
                state = CrawlState(
                    run_id=f"{run_id or mode_norm}_{code}_{_utc_now_compact()}",
                    subsystem_code=code,
                    started_at=_utc_now_iso(),
                    status="running",
                    url_cache=(
                        existing_state.url_cache
                        if (existing_state and effective_incremental)
                        else {}
                    ),
                )
            save_crawl_state(state, state_path)

            need_scan = True
            if effective_skip_scan:
                need_scan = False
            elif mode_norm == "resume" and existing_state is not None:
                if (
                    existing_state.status in ("scanned", "completed", "completed_with_errors")
                    or "all_pages" in existing_state.completed_scopes
                ):
                    need_scan = False

            if need_scan:
                scan_rc, scan_err = self._scan_subsystem_pages(
                    subsystem_code=code,
                    ws=ws,
                    state=state,
                    max_pages=effective_max_pages,
                    max_records=(effective_limit if mode_norm != "scan-pages" else None),
                    preserve_ok_status=effective_incremental,
                    skip_detail_popups=effective_skip_popups,
                )
                if scan_rc != EXIT_OK:
                    per_part_results[code] = {
                        "status": state.status,
                        "exit_code": scan_rc,
                        "last_error": scan_err or "",
                    }
                    overall_rc = scan_rc
                    if scan_rc == EXIT_SESSION_EXPIRED:
                        break
                    continue

            if mode_norm == "scan-pages":
                part_exports = export_subsystem_outputs(self.storage_dir, code)
                per_part_results[code] = {
                    "status": state.status,
                    "exit_code": EXIT_OK,
                    "expected_count": state.expected_count,
                    "export": part_exports,
                }
                continue

            dl_rc, dl_ok, dl_fail, skipped_unchanged, dl_err = self._download_subsystem_attachments(
                subsystem_code=code,
                ws=ws,
                state=state,
                incremental=effective_incremental,
                limit=effective_limit,
                include_existing_ok=(
                    mode_norm == "update"
                    or not effective_incremental
                    or effective_update_mode in ("selective", "force_all")
                ),
                skip_vdm_attachments=effective_skip_vdm,
                run_url_to_canon=shared_run_url_to_canon,
                head_cache=shared_head_cache,
                failed_url_cache=shared_failed_url_cache,
                update_file_mode=effective_update_mode,
                redownload_uids=effective_redownload_uids,
            )
            counts = self._get_subsystem_counts(db_path, ws["root"], code)
            if dl_rc == EXIT_OK:
                if "all_pages" not in state.completed_scopes and effective_skip_scan:
                    # Scan was deferred; preserve partial_scan so future resume without --skip-scan completes scanning
                    state.status = "partial_scan"
                else:
                    if "download_attachments" not in state.completed_scopes:
                        state.completed_scopes.append("download_attachments")
                    state.status = (
                        "completed_with_errors"
                        if (counts["failed_files"] > 0 or counts["pending_files"] > 0 or counts["missing_on_disk"] > 0)
                        else "completed"
                    )
                save_crawl_state(state, state_path)
                self._record_crawl_run(
                    db_path,
                    code,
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
                            f"downloaded={dl_ok}; skipped_unchanged={skipped_unchanged}; failed={dl_fail}"
                        ),
                    },
                )
            else:
                self._record_crawl_run(
                    db_path,
                    code,
                    {
                        "run_id": state.run_id,
                        "started_at": state.started_at,
                        "finished_at": _utc_now_iso(),
                        "expected_count": state.expected_count,
                        "estimated_bytes": state.estimated_bytes,
                        **counts,
                        "status": state.status,
                        "notes": dl_err or "",
                    },
                )

            part_export = export_subsystem_outputs(self.storage_dir, code)
            per_part_results[code] = {
                "status": state.status,
                "exit_code": dl_rc,
                "run_downloaded": dl_ok,
                "run_failed": dl_fail,
                "skipped_unchanged": skipped_unchanged,
                "last_error": dl_err or "",
                **counts,
                "export": part_export,
            }
            if dl_rc != EXIT_OK:
                overall_rc = dl_rc
                if dl_rc == EXIT_SESSION_EXPIRED:
                    break

        all_export = export_all_parts_outputs(self.storage_dir)
        return {
            "mode": mode_norm,
            "parts": part_codes,
            "status": "paused_session_expired" if overall_rc == EXIT_SESSION_EXPIRED else (
                "ok" if overall_rc == EXIT_OK else "error"
            ),
            "exit_code": overall_rc,
            "incremental": effective_incremental,
            "update_file_mode": effective_update_mode,
            "per_part": per_part_results,
            "all_parts_export": all_export,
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
        description="Intramart Parts 2..10 sequential resumable multi-subsystem crawler"
    )
    parser.add_argument(
        "--part",
        default="all",
        help="Target part(s): 2..10, part2_cpline..part10_ppap, or all (default: all)",
    )
    parser.add_argument(
        "--mode",
        choices=("check", "scan-pages", "crawl", "update", "resume", "reconcile"),
        default="check",
        help="Execution mode (check and reconcile are 100%% offline)",
    )
    parser.add_argument(
        "--storage-dir",
        default=cfg.storage_dir,
        help=f"Target storage directory (default from config: {cfg.storage_dir})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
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
    parser.add_argument(
        "--skip-detail-popups",
        action="store_true",
        help="Skip fetching viewDetail(docId) popups on Parts 9 and 10",
    )
    parser.add_argument(
        "--skip-scan",
        action="store_true",
        help="Skip search page scanning even if all_pages is incomplete (download already-scanned attachments)",
    )
    parser.add_argument(
        "--skip-vdm-attachments",
        action="store_true",
        help="Skip attachments hosted on vdm-intramart (keep status untouched as pending/failed)",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=None,
        help="Optional cap on search result pages per scope",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on records/attachments per subsystem",
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=2.0,
        help="Minimum free GB safety threshold on target drive (default: 2.0)",
    )

    args = parser.parse_args(list(argv) if argv is not None else None)
    if is_excluded_subsystem(args.part):
        print(json.dumps({"status": "error", "error": "Excluded subsystem requested."}, ensure_ascii=False))
        return EXIT_ERROR

    session: Optional[requests.Session] = None
    if args.mode in ("scan-pages", "crawl", "update", "resume"):
        try:
            session = build_intramart_session(
                jsessionid=args.jsessionid,
                user_id=args.user_id,
                raw_cookie=args.cookie or None,
                referer="http://vdm-intramart/imart/default.portal",
                enable_http10=True,
            )
        except ValueError as exc:
            if not (args.skip_scan and args.skip_vdm_attachments):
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
    crawler = PartsAllCrawler(
        storage_dir=Path(args.storage_dir),
        delay=args.delay,
        session=session,
        min_free_gb=args.min_free_gb,
        incremental=incremental_flag,
        skip_detail_popups=bool(args.skip_detail_popups),
        skip_scan=bool(args.skip_scan),
        skip_vdm_attachments=bool(args.skip_vdm_attachments),
        max_pages=args.max_pages,
        limit=args.limit,
        update_file_mode=effective_update_mode,
        redownload_uids=selected_uids,
    )
    result = crawler.run(
        part=args.part,
        mode=args.mode,
        limit=args.limit,
        max_pages=args.max_pages,
        incremental=incremental_flag,
        skip_detail_popups=bool(args.skip_detail_popups),
        skip_scan=bool(args.skip_scan),
        skip_vdm_attachments=bool(args.skip_vdm_attachments),
        update_file_mode=effective_update_mode,
        redownload_uids=selected_uids,
    )
    print(json.dumps(_serialize_cli_result(result), ensure_ascii=False, indent=2))
    return int(result.get("exit_code", EXIT_OK))


if __name__ == "__main__":
    raise SystemExit(main())
