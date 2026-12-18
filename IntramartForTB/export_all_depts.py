import argparse
import csv
import html
import http.client
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

# Legacy IIS 8.5 / Intramart sometimes emits malformed HTTP/1.1 chunked frames
# (e.g. extra CRLF -> InvalidChunkLength). Using HTTP/1.0 avoids chunked encoding.
http.client.HTTPConnection._http_vsn = 10
http.client.HTTPConnection._http_vsn_str = "HTTP/1.0"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

BASE_URL = "http://vdm-intramart/imart/EDPServlet"
SEARCH_URL = f"{BASE_URL}?action=5003"
SEARCH_POST_URL = f"{BASE_URL}?action=5003&isSearch=1"
EXPORT_URL = f"{BASE_URL}?action=5004"


def build_session(jsessionid: str, user_id: str, raw_cookie: Optional[str] = None) -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,vi;q=0.8,ja;q=0.7",
            "Origin": "http://vdm-intramart",
            "Referer": SEARCH_POST_URL,
        }
    )
    if raw_cookie:
        session.headers["Cookie"] = raw_cookie.strip()
    else:
        cookie_str = (
            f"im_user_id={user_id}; "
            f"jp.co.intra_mart.session.cookie=|user|pc|en|UTF-8|default|{user_id}|blue|/imart/default.portal|; "
            f"JSESSIONID={jsessionid}"
        )
        session.headers["Cookie"] = cookie_str
    return session


def is_login_or_expired_html(text: str) -> bool:
    lowered = text.lower()
    markers = [
        "im_user_id",
        "login",
        "session timeout",
        "session has expired",
        "please login",
        "authentication",
        "default.portal",
    ]
    if "<select" in lowered and "cbomaindept" in lowered:
        return False
    return any(m in lowered for m in markers) and "<table" not in lowered


def parse_select_options(soup: BeautifulSoup, select_name: str) -> List[Tuple[str, str]]:
    sel = soup.find("select", attrs={"name": select_name})
    if not sel:
        return []
    options: List[Tuple[str, str]] = []
    for opt in sel.find_all("option"):
        val = (opt.get("value") or "").strip()
        label = " ".join(opt.get_text(" ", strip=True).split())
        options.append((val, label))
    return options


def build_base_payload(
    main_dept: str = "",
    form_code: str = "",
    status: str = "-1",
    dept_code: str = "",
    exe_dept_code: str = "",
) -> Dict[str, str]:
    return {
        "cboMainDept": main_dept,
        "cboFormCode": form_code,
        "cboStatus": status,
        "cboIssueName": "",
        "cboDeptCode": dept_code,
        "edtApplyFromDate": "",
        "edtApplyToDate": "",
        "edtDescription": "",
        "edtAppNo": "",
        "edtSeqNo": "",
        "edtPersonInCharge": "",
        "cboExeDeptCode": exe_dept_code,
        "edtPageNumber": "1",
        "hedtSort": "1",
        "hedtSortColumn": "1",
        "hedtPolicy": "1",
        "hedtCase": "1",
    }


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" ._")
    return cleaned[:80] if cleaned else "empty"


def fetch_form_page(session: requests.Session, main_dept: Optional[str] = None, status: str = "-1") -> Tuple[int, str]:
    payload = build_base_payload(main_dept=main_dept or "", form_code="", status=status)
    resp = session.post(SEARCH_POST_URL, data=payload, timeout=30)
    resp.encoding = "utf-8"
    return resp.status_code, resp.text


def parse_array_child(page_html: str) -> List[Tuple[str, str, str]]:
    """Extract (main_dept, form_code, form_name) from JS arrayChild definitions."""
    pat = re.compile(
        r'itemChild\[0\]\s*=\s*"([^"]*)";\s*'
        r'itemChild\[1\]\s*=\s*"([^"]*)";\s*'
        r'itemChild\[2\]\s*=\s*"([^"]*)";',
        re.S,
    )
    items: List[Tuple[str, str, str]] = []
    for form_code, form_name, main_dept in pat.findall(page_html):
        items.append((main_dept.strip(), form_code.strip(), " ".join(html.unescape(form_name).split())))
    return items


def inspect_dropdowns(session: requests.Session, status: str = "-1") -> Tuple[Dict[str, List[Tuple[str, str]]], List[Tuple[str, str, str]]]:
    code, text = fetch_form_page(session, main_dept=None, status=status)
    print(f"[INSPECT] POST {SEARCH_POST_URL} -> HTTP {code}, len={len(text)}")
    if code != 200:
        raise RuntimeError(f"HTTP {code} khi truy cập {SEARCH_POST_URL}")

    soup = BeautifulSoup(text, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else "(no title)"
    print(f"[INSPECT] Page title: {title}")

    if not soup.find("select", attrs={"name": "cboMainDept"}):
        snippet = " ".join(text[:500].split())
        raise RuntimeError(
            "Không tìm thấy dropdown cboMainDept (có thể JSESSIONID đã hết hạn hoặc bị redirect login). "
            f"Snippet: {snippet}"
        )

    select_names = ["cboMainDept", "cboFormCode", "cboStatus", "cboDeptCode", "cboExeDeptCode"]
    result: Dict[str, List[Tuple[str, str]]] = {}
    for name in select_names:
        sel = soup.find("select", attrs={"name": name})
        onchange = sel.get("onchange") if sel else None
        opts = parse_select_options(soup, name)
        result[name] = opts
        print(f"\n--- <select name='{name}'> (count={len(opts)}, onchange={onchange!r}) ---")
        for val, label in opts:
            print(f"  value={val!r} | label={label!r}")

    array_child = parse_array_child(text)
    print(f"\n--- JS arrayChild (cboMainDept -> cboFormCode): count={len(array_child)} ---")
    for idx, (md, fc, fn) in enumerate(array_child, start=1):
        print(f"  {idx:2d}. dept={md:6s} | form={fc:10s} | {fn}")

    return result, array_child


def detect_file_kind(raw_bytes: bytes) -> str:
    head = raw_bytes[:512].lstrip()
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole_xls"
    if head.startswith(b"PK\x03\x04"):
        return "xlsx_zip"
    head_lower = head.lower()
    if b"<table" in head_lower or b"<html" in head_lower or b"<!doctype html" in head_lower or b"<tr" in head_lower:
        return "html_xls"
    if b"<?xml" in head_lower or b"<workbook" in head_lower:
        return "xml_xls"
    return "unknown"


def parse_html_xls(raw_bytes: bytes) -> Tuple[List[str], List[List[str]]]:
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1258", "cp1252", "shift_jis", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")

    soup = BeautifulSoup(text, "lxml")
    tables = soup.find_all("table")
    if not tables:
        return [], []

    # Pick the table with the most rows
    target_table = max(tables, key=lambda t: len(t.find_all("tr")))
    rows: List[List[str]] = []
    for tr in target_table.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if not cells:
            continue
        row_vals = [" ".join(html.unescape(c.get_text(" ", strip=True)).split()) for c in cells]
        if any(row_vals):
            rows.append(row_vals)

    if not rows:
        return [], []

    # Find header row: usually first row with multiple non-empty columns
    header_idx = 0
    max_cols = max(len(r) for r in rows)
    for i, r in enumerate(rows):
        if len(r) == max_cols and sum(1 for c in r if c) >= max(2, max_cols // 2):
            header_idx = i
            break

    header = rows[header_idx]
    data_rows = [r for r in rows[header_idx + 1 :] if len(r) == len(header)]
    return header, data_rows


def parse_ole_xls(raw_bytes: bytes) -> Tuple[List[str], List[List[str]]]:
    try:
        import xlrd  # type: ignore
    except ImportError:
        return [], []

    wb = xlrd.open_workbook(file_contents=raw_bytes)
    sheet = wb.sheet_by_index(0)
    rows: List[List[str]] = []
    for r_idx in range(sheet.nrows):
        row_vals: List[str] = []
        for c_idx in range(sheet.ncols):
            cell = sheet.cell(r_idx, c_idx)
            val = cell.value
            if cell.ctype == xlrd.XL_CELL_DATE:
                try:
                    dt_tuple = xlrd.xldate_as_tuple(val, wb.datemode)
                    if dt_tuple[3:] == (0, 0, 0):
                        val_str = f"{dt_tuple[0]:04d}-{dt_tuple[1]:02d}-{dt_tuple[2]:02d}"
                    else:
                        val_str = f"{dt_tuple[0]:04d}-{dt_tuple[1]:02d}-{dt_tuple[2]:02d} {dt_tuple[3]:02d}:{dt_tuple[4]:02d}:{dt_tuple[5]:02d}"
                except Exception:
                    val_str = str(val)
            elif cell.ctype == xlrd.XL_CELL_NUMBER and float(val).is_integer():
                val_str = str(int(val))
            else:
                val_str = str(val)
            row_vals.append(" ".join(val_str.strip().split()))
        if any(row_vals):
            rows.append(row_vals)

    if not rows:
        return [], []

    # Locate the table header row (e.g. contains 'STT' / 'No' / 'Mã đơn' / 'Application' or max non-empty cells)
    header_idx = 0
    best_score = -1
    for i, r in enumerate(rows[:15]):
        non_empty = sum(1 for c in r if c)
        joined = " ".join(r).lower()
        bonus = 5 if any(k in joined for k in ("stt", "application", "mã đơn", "số quản lý", "tiêu đề", "trạng thái")) else 0
        score = non_empty + bonus
        if score > best_score:
            best_score = score
            header_idx = i

    header = rows[header_idx]
    next_idx = header_idx + 1

    # Intramart WF 7.2 XLS uses a 2-row merged header where row+1 has 'Từ ngày' / 'Đến ngày'
    if next_idx < len(rows):
        sub_row = rows[next_idx]
        if not sub_row[0] and any(c in ("Từ ngày", "Đến ngày") for c in sub_row):
            combined: List[str] = []
            last_parent = ""
            for h_cell, s_cell in zip(header, sub_row):
                parent = h_cell or last_parent
                if h_cell:
                    last_parent = h_cell
                if s_cell:
                    combined.append(f"{parent} ({s_cell})" if parent else s_cell)
                else:
                    combined.append(h_cell)
            header = combined
            next_idx += 1

    data_rows = rows[next_idx:]
    return header, data_rows


def export_one(
    session: requests.Session,
    main_dept: str,
    form_code: str,
    status: str,
    dept_code: str = "",
    exe_dept_code: str = "",
) -> Tuple[int, Dict[str, str], bytes]:
    payload = build_base_payload(
        main_dept=main_dept,
        form_code=form_code,
        status=status,
        dept_code=dept_code,
        exe_dept_code=exe_dept_code,
    )
    resp = session.post(EXPORT_URL, data=payload, timeout=60)
    return resp.status_code, dict(resp.headers), resp.content


def run_export_all(
    session: requests.Session,
    status: str,
    output_dir: Path,
    delay: float,
    include_empty_form: bool = False,
    limit: Optional[int] = None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    xls_dir = output_dir / "raw_xls"
    xls_dir.mkdir(parents=True, exist_ok=True)

    dropdowns, array_child = inspect_dropdowns(session, status=status)
    dept_label_map = {v: l for v, l in dropdowns.get("cboMainDept", []) if v}
    print(f"\n[EXPORT] Tổng số cboMainDept: {len(dept_label_map)} | Tổng số cặp trong arrayChild: {len(array_child)}")

    tasks: List[Tuple[str, str, str, str]] = []
    seen = set()
    for dept_val, form_val, form_label in array_child:
        key = (dept_val, form_val)
        if key in seen or not dept_val or not form_val:
            continue
        seen.add(key)
        dept_label = dept_label_map.get(dept_val, dept_val)
        tasks.append((dept_val, dept_label, form_val, form_label))

    if include_empty_form:
        depts_with_forms = {d for d, _, _, _ in tasks}
        for dept_val, dept_label in dept_label_map.items():
            if dept_val not in depts_with_forms:
                tasks.append((dept_val, dept_label, "", "ALL"))

    if limit is not None:
        tasks = tasks[:limit]

    print(f"\n[EXPORT] Tổng số cặp (cboMainDept, cboFormCode) sẽ xuất: {len(tasks)}")
    if not tasks:
        print("[EXPORT] Không có cặp nào để xuất.")
        return

    merged_headers: Optional[List[str]] = None
    merged_rows: List[List[str]] = []
    summary_rows: List[Dict[str, object]] = []

    for idx, (dept_val, dept_label, form_val, form_label) in enumerate(tasks, start=1):
        print(f"[{idx}/{len(tasks)}] Xuất cboMainDept={dept_val} ({dept_label}) | cboFormCode={form_val} ({form_label})...")
        status_code, headers, raw_bytes = export_one(
            session=session,
            main_dept=dept_val,
            form_code=form_val,
            status=status,
        )
        ctype = headers.get("Content-Type", "")
        cdisp = headers.get("Content-Disposition", "")
        kind = detect_file_kind(raw_bytes)

        fname = f"{sanitize_filename(dept_val)}_{sanitize_filename(form_val or 'ALL')}.xls"
        fpath = xls_dir / fname
        fpath.write_bytes(raw_bytes)

        row_count = 0
        note = ""
        if status_code != 200:
            note = f"HTTP {status_code}"
        elif "excel" not in ctype.lower() and "attachment" not in cdisp.lower() and kind == "unknown":
            note = f"Không phải file Excel (Content-Type={ctype})"
        elif kind == "html_xls":
            hdr, rows = parse_html_xls(raw_bytes)
            row_count = len(rows)
            if hdr and rows:
                if merged_headers is None:
                    merged_headers = ["MainDeptCode", "MainDeptName", "FormCode", "FormName"] + hdr
                for r in rows:
                    merged_rows.append([dept_val, dept_label, form_val, form_label] + r)
            note = f"html_xls ({row_count} dòng)"
        elif kind == "ole_xls":
            hdr, rows = parse_ole_xls(raw_bytes)
            row_count = len(rows)
            if hdr and rows:
                if merged_headers is None:
                    merged_headers = ["MainDeptCode", "MainDeptName", "FormCode", "FormName"] + hdr
                for r in rows:
                    # Pad/trim to match merged_headers length
                    target_data_len = len(merged_headers) - 4
                    norm_r = (r + [""] * target_data_len)[:target_data_len]
                    merged_rows.append([dept_val, dept_label, form_val, form_label] + norm_r)
                note = f"ole_xls ({row_count} dòng)"
            elif hdr:
                note = "ole_xls (0 dòng dữ liệu)"
            else:
                note = f"ole_xls ({len(raw_bytes)} bytes - thiếu xlrd hoặc sheet rỗng)"
        else:
            note = f"Định dạng {kind} ({len(raw_bytes)} bytes) - đã lưu file gốc"

        print(f"    -> HTTP {status_code} | {len(raw_bytes)} bytes | kind={kind} | {note}")
        summary_rows.append(
            {
                "MainDeptCode": dept_val,
                "MainDeptName": dept_label,
                "FormCode": form_val,
                "FormName": form_label,
                "HTTPStatus": status_code,
                "Bytes": len(raw_bytes),
                "FileKind": kind,
                "RowCount": row_count,
                "SavedFile": str(fpath.name),
                "Note": note,
            }
        )
        if delay > 0 and idx < len(tasks):
            time.sleep(delay)

    # Save summary CSV
    summary_csv = output_dir / "export_summary.csv"
    with summary_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "MainDeptCode",
                "MainDeptName",
                "FormCode",
                "FormName",
                "HTTPStatus",
                "Bytes",
                "FileKind",
                "RowCount",
                "SavedFile",
                "Note",
            ],
        )
        writer.writeheader()
        writer.writerows(summary_rows)
    print(f"\n[DONE] Đã lưu báo cáo tổng hợp: {summary_csv}")

    # Save merged CSV & XLSX (if openpyxl available)
    if merged_headers and merged_rows:
        merged_csv = output_dir / "all_departments_merged.csv"
        with merged_csv.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(merged_headers)
            writer.writerows(merged_rows)
        print(f"[DONE] Đã gộp {len(merged_rows)} dòng dữ liệu vào: {merged_csv}")

        try:
            import openpyxl  # type: ignore

            wb_out = openpyxl.Workbook()
            ws = wb_out.active
            ws.title = "AllDepartments"
            ws.append(merged_headers)
            for r in merged_rows:
                ws.append(r)
            merged_xlsx = output_dir / "all_departments_merged.xlsx"
            wb_out.save(merged_xlsx)
            print(f"[DONE] Đã xuất file Excel gộp: {merged_xlsx}")
        except ImportError:
            print("[INFO] Không có openpyxl nên chỉ xuất CSV UTF-8-SIG (mở trực tiếp bằng Excel không lỗi font).")
    else:
        print("[INFO] Chưa có dòng dữ liệu nào được gộp (kiểm tra export_summary.csv và thư mục raw_xls/).")


def run_merge_only(output_dir: Path) -> None:
    xls_dir = output_dir / "raw_xls"
    summary_csv = output_dir / "export_summary.csv"
    if not xls_dir.exists() or not summary_csv.exists():
        raise RuntimeError(f"Thiếu thư mục {xls_dir} hoặc file {summary_csv} để gộp lại.")

    with summary_csv.open("r", encoding="utf-8-sig") as f:
        existing_summary = list(csv.DictReader(f))

    merged_headers: Optional[List[str]] = None
    merged_rows: List[List[str]] = []
    updated_summary: List[Dict[str, object]] = []

    for item in existing_summary:
        dept_val = item["MainDeptCode"]
        dept_label = item["MainDeptName"]
        form_val = item["FormCode"]
        form_label = item["FormName"]
        fpath = xls_dir / item["SavedFile"]
        raw_bytes = fpath.read_bytes()
        kind = detect_file_kind(raw_bytes)
        row_count = 0
        note = ""
        if kind == "ole_xls":
            hdr, rows = parse_ole_xls(raw_bytes)
            row_count = len(rows)
            if hdr and rows:
                if merged_headers is None:
                    merged_headers = ["MainDeptCode", "MainDeptName", "FormCode", "FormName"] + hdr
                target_data_len = len(merged_headers) - 4
                for r in rows:
                    norm_r = (r + [""] * target_data_len)[:target_data_len]
                    merged_rows.append([dept_val, dept_label, form_val, form_label] + norm_r)
                note = f"ole_xls ({row_count} dòng)"
            else:
                note = "ole_xls (0 dòng dữ liệu)"
        elif kind == "html_xls":
            hdr, rows = parse_html_xls(raw_bytes)
            row_count = len(rows)
            if hdr and rows:
                if merged_headers is None:
                    merged_headers = ["MainDeptCode", "MainDeptName", "FormCode", "FormName"] + hdr
                for r in rows:
                    merged_rows.append([dept_val, dept_label, form_val, form_label] + r)
            note = f"html_xls ({row_count} dòng)"
        else:
            note = f"Định dạng {kind} ({len(raw_bytes)} bytes)"

        updated_summary.append(
            {
                "MainDeptCode": dept_val,
                "MainDeptName": dept_label,
                "FormCode": form_val,
                "FormName": form_label,
                "HTTPStatus": item["HTTPStatus"],
                "Bytes": len(raw_bytes),
                "FileKind": kind,
                "RowCount": row_count,
                "SavedFile": item["SavedFile"],
                "Note": note,
            }
        )

    with summary_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "MainDeptCode",
                "MainDeptName",
                "FormCode",
                "FormName",
                "HTTPStatus",
                "Bytes",
                "FileKind",
                "RowCount",
                "SavedFile",
                "Note",
            ],
        )
        writer.writeheader()
        writer.writerows(updated_summary)
    print(f"[MERGE] Đã cập nhật báo cáo tổng hợp: {summary_csv}")

    if merged_headers and merged_rows:
        merged_csv = output_dir / "all_departments_merged.csv"
        with merged_csv.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(merged_headers)
            writer.writerows(merged_rows)
        print(f"[MERGE] Đã gộp {len(merged_rows)} dòng dữ liệu thực vào: {merged_csv}")

        try:
            import openpyxl  # type: ignore

            wb_out = openpyxl.Workbook(write_only=True)
            ws = wb_out.create_sheet(title="AllDepartments")
            ws.append(merged_headers)
            for r in merged_rows:
                ws.append(r)
            merged_xlsx = output_dir / "all_departments_merged.xlsx"
            wb_out.save(merged_xlsx)
            print(f"[MERGE] Đã xuất file Excel gộp: {merged_xlsx}")
        except ImportError:
            print("[INFO] Không có openpyxl nên chỉ xuất CSV UTF-8-SIG.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Xuất dữ liệu WF 7.2 từ Intramart (EDPServlet?action=5004).")
    parser.add_argument("--mode", choices=["inspect", "export", "merge"], default="inspect", help="Chế độ chạy")
    parser.add_argument("--jsessionid", default=os.environ.get("INTRAMART_JSESSIONID", ""), help="JSESSIONID")
    parser.add_argument("--user-id", default=os.environ.get("INTRAMART_USER_ID", "bao12953"), help="im_user_id")
    parser.add_argument("--cookie", default=os.environ.get("INTRAMART_COOKIE", ""), help="Chuỗi Cookie đầy đủ")
    parser.add_argument("--status", default="-1", help="Giá trị cboStatus (mặc định: -1)")
    parser.add_argument("--output-dir", default="output_export", help="Thư mục lưu kết quả")
    parser.add_argument("--delay", type=float, default=0.5, help="Thời gian nghỉ giữa các request (giây)")
    parser.add_argument("--include-empty-form", action="store_true", help="Vẫn xuất khi cboFormCode trống")
    parser.add_argument("--limit", type=int, default=None, help="Giới hạn số cặp xuất (dùng để test)")
    args = parser.parse_args()

    if args.mode == "merge":
        run_merge_only(Path(args.output_dir))
        return 0

    if not args.cookie and not args.jsessionid:
        print("Lỗi: Cần truyền --jsessionid (hoặc biến môi trường INTRAMART_JSESSIONID / INTRAMART_COOKIE).", file=sys.stderr)
        return 2

    session = build_session(jsessionid=args.jsessionid, user_id=args.user_id, raw_cookie=args.cookie or None)

    if args.mode == "inspect":
        inspect_dropdowns(session, status=args.status)
    else:
        run_export_all(
            session=session,
            status=args.status,
            output_dir=Path(args.output_dir),
            delay=args.delay,
            include_empty_form=args.include_empty_form,
            limit=args.limit,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
