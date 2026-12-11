from __future__ import annotations

from difflib import SequenceMatcher
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd

from ult.common.io_utils import (
    DATA_CATALOG_COLUMNS,
    EMAIL_CATALOG_COLUMNS,
    MONTHLY_CATALOG_COLUMNS,
    audit_catalog_consistency,
    build_email_json_dict,
    canonicalize_gui_dl_columns,
    clean_path_str,
    clean_text,
    get_excel_sheet_names,
    load_json_safe,
    normalize_col_name,
    normalize_data_catalog_df,
    normalize_email_catalog_df,
    read_tabular_file,
    save_json_safe,
)
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    CARD_BG,
    FONT_FAMILY,
    TEXT_MUTED,
    TEXT_PRIMARY,
    bind_dialog_keys,
    center_window,
    create_card_frame,
    create_modern_button,
    make_modal,
)

logger = get_logger(__name__)

EXCEL_CSV_FILETYPES = [
    ("Excel & CSV Files", "*.xlsx *.xlsm *.xls *.xlsb *.csv *.txt"),
    ("Excel Files", "*.xlsx *.xlsm *.xls *.xlsb"),
    ("CSV / Text Files", "*.csv *.txt"),
    ("All Files", "*.*"),
]

TEMPLATE_METADATA = {
    "master_2sheet": {
        "label": "Mẫu Excel Tổng 2 Sheet (Data + Email KH)",
        "default_filename": "Mau_Excel_Tong_Quan_Ly_Gui_Mail.xlsx",
    },
    "send_data": {
        "label": "Mẫu Danh Mục Data Gửi Mail (10 cột)",
        "default_filename": "Mau_Danh_Muc_Data_Gui_Mail.xlsx",
    },
    "email_list": {
        "label": "Mẫu Danh Mục Email Khách Hàng (7 cột)",
        "default_filename": "Mau_Danh_Muc_Email_Khach_Hang.xlsx",
    },
    "monthly_data": {
        "label": "Mẫu Danh Mục Monthly Data (Sheet FILE GOC)",
        "default_filename": "Mau_Danh_Muc_Monthly_Data.xlsx",
    },
    "kjs_sample": {
        "label": "Mẫu File Nguồn KJS",
        "default_filename": "Mau_Du_Lieu_Nguon_KJS.xlsx",
    },
    "map_erp_sample": {
        "label": "Mẫu File Nguồn MAP-ERP",
        "default_filename": "Mau_Du_Lieu_Nguon_MAP_ERP.xlsx",
    },
}


def _col_similarity(a: str, b: str) -> float:
    na = normalize_col_name(a).lower()
    nb = normalize_col_name(b).lower()
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if ("gửi lot dai dien" in na or na == "gui_dl") and (
        "gửi lot dai dien" in nb or "gui lot dai dien" in nb or nb == "gui_dl"
    ):
        return 0.99
    na_compact = na.replace(" ", "")
    nb_compact = nb.replace(" ", "")
    if na_compact == nb_compact:
        return 0.98
    return SequenceMatcher(None, na_compact, nb_compact).ratio()


def detect_best_header_row(
    raw_df: pd.DataFrame,
    target_columns: list[str],
    max_scan_rows: int = 25,
) -> int:
    """Scan top rows of a header=None DataFrame and return 0-based index of best header row."""
    if raw_df is None or raw_df.empty:
        return 0

    limit = min(len(raw_df), max_scan_rows)
    best_row = 0
    best_score = -1.0

    for r_idx in range(limit):
        row_vals = [clean_text(v) for v in raw_df.iloc[r_idx].tolist()]
        non_empty = [v for v in row_vals if v]
        if not non_empty:
            continue

        matched_score = 0.0
        for tcol in target_columns:
            col_best = max((_col_similarity(tcol, cell) for cell in non_empty), default=0.0)
            if col_best >= 0.78:
                matched_score += col_best

        if matched_score > best_score:
            best_score = matched_score
            best_row = r_idx

    return best_row


def build_headers_from_row(raw_df: pd.DataFrame, header_row: int) -> list[str]:
    """Build unique readable source column headers from the chosen header_row."""
    if raw_df is None or raw_df.empty:
        return []
    row_idx = max(0, min(header_row, len(raw_df) - 1))
    raw_cells = raw_df.iloc[row_idx].tolist()
    headers = []
    seen: dict[str, int] = {}
    for c_idx, val in enumerate(raw_cells):
        col_letter = get_column_letter(c_idx + 1)
        cleaned = normalize_col_name(val)
        base = cleaned if cleaned else f"(Cột {col_letter})"
        count = seen.get(base, 0)
        seen[base] = count + 1
        headers.append(base if count == 0 else f"{base} [{count + 1}]")
    return headers


def auto_map_columns(
    source_headers: list[str],
    target_columns: list[str],
    threshold: float = 0.76,
) -> dict[str, str]:
    """Return {target_col: matched_source_header_or_empty} using normalized fuzzy matching."""
    mapping: dict[str, str] = {}
    used_sources: set[str] = set()

    for tcol in target_columns:
        best_src = ""
        best_score = 0.0
        for sh in source_headers:
            if sh in used_sources:
                continue
            score = _col_similarity(tcol, sh)
            if score > best_score and score >= threshold:
                best_score = score
                best_src = sh
        if best_src:
            used_sources.add(best_src)
        mapping[tcol] = best_src
    return mapping


def extract_mapped_dataframe(
    raw_df: pd.DataFrame,
    header_row: int,
    source_headers: list[str],
    column_mapping: dict[str, str],
    target_columns: list[str],
    multiline_columns: set[str] | None = None,
) -> pd.DataFrame:
    """Slice data rows below header_row and project mapped columns cleanly."""
    if raw_df is None or raw_df.empty or header_row + 1 >= len(raw_df):
        return pd.DataFrame(columns=target_columns)

    multi_set = set(multiline_columns or ())
    body = raw_df.iloc[header_row + 1 :].copy().reset_index(drop=True)
    src_index_by_name = {name: idx for idx, name in enumerate(source_headers)}

    out_data = {}
    for tcol in target_columns:
        src_name = column_mapping.get(tcol, "")
        c_idx = src_index_by_name.get(src_name)
        preserve_nl = tcol in multi_set
        if c_idx is not None and 0 <= c_idx < body.shape[1]:
            out_data[tcol] = body.iloc[:, c_idx].map(
                lambda v, p=preserve_nl: clean_text(v, preserve_newlines=p)
            )
        else:
            out_data[tcol] = [""] * len(body)

    out_df = pd.DataFrame(out_data, columns=target_columns)
    non_empty_mask = out_df.apply(lambda r: any(bool(str(v).strip()) for v in r), axis=1)
    return out_df[non_empty_mask].reset_index(drop=True)


def _style_worksheet(
    ws,
    headers: list[str],
    sample_rows: list[list[str]],
    banner_title: str | None = None,
    text_preformat_rows: int = 40,
):
    """Apply clean professional formatting, column auto-widths, freeze panes, and '@' text format."""
    navy_fill = PatternFill("solid", fgColor="1E293B")
    banner_fill = PatternFill("solid", fgColor="0F172A")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    white_fill = PatternFill("solid", fgColor="FFFFFF")

    header_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    banner_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Segoe UI", size=10, color="0F172A")

    thin_side = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    start_row = 1
    if banner_title:
        ws.cell(row=1, column=1, value=banner_title)
        if len(headers) > 1:
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        bcell = ws.cell(row=1, column=1)
        bcell.fill = banner_fill
        bcell.font = banner_font
        bcell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[1].height = 28
        start_row = 2

    ws.row_dimensions[start_row].height = 30
    for c_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=c_idx, value=h_text)
        cell.fill = navy_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = cell_border

    data_start = start_row + 1
    for r_offset, row_vals in enumerate(sample_rows):
        r_num = data_start + r_offset
        fill = white_fill if r_offset % 2 == 0 else zebra_fill
        max_lines = 1
        for c_idx in range(1, len(headers) + 1):
            val = row_vals[c_idx - 1] if c_idx - 1 < len(row_vals) else ""
            val_str = str(val) if val is not None else ""
            max_lines = max(max_lines, val_str.count("\n") + 1)
            cell = ws.cell(row=r_num, column=c_idx, value=val_str)
            cell.font = body_font
            cell.fill = fill
            cell.border = cell_border
            cell.number_format = "@"
            cell.alignment = Alignment(
                horizontal="left" if "\n" in val_str or len(val_str) > 22 else "center",
                vertical="center",
                wrap_text=True,
            )
        ws.row_dimensions[r_num].height = max(22, min(95, 18 * max_lines))

    # Pre-format empty input rows as Text ('@') so leading zeros (e.g. '012345') are preserved
    blank_start = data_start + len(sample_rows)
    for r_num in range(blank_start, blank_start + text_preformat_rows):
        for c_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=r_num, column=c_idx)
            cell.number_format = "@"
            cell.font = body_font
            cell.border = cell_border

    ws.freeze_panes = f"A{data_start}"

    for c_idx, h_text in enumerate(headers, start=1):
        col_letter = get_column_letter(c_idx)
        max_len = max((len(seg) for seg in str(h_text).split("\n")), default=10)
        for row_vals in sample_rows:
            if c_idx - 1 < len(row_vals) and row_vals[c_idx - 1]:
                for seg in str(row_vals[c_idx - 1]).split("\n"):
                    max_len = max(max_len, len(seg))
        ws.column_dimensions[col_letter].width = min(max(max_len + 5, 14), 48)


def _add_guide_sheet(wb: openpyxl.Workbook, title: str, guide_rows: list[tuple[str, str, str]]):
    ws = wb.create_sheet(title="Hướng dẫn")
    _style_worksheet(
        ws,
        headers=["Tên Cột / Mục", "Bắt buộc?", "Giải thích & Giá trị hợp lệ"],
        sample_rows=[list(r) for r in guide_rows],
        banner_title=title,
        text_preformat_rows=5,
    )


def generate_excel_template_file(template_kind: str, output_path: str | Path) -> Path:
    """Generate a professionally formatted .xlsx template file on disk."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    ws0 = wb.active

    sample_send_headers = [
        "SS",
        "Mã hàng",
        "MSKH",
        "Part Number",
        "Đối tượng gửi dữ liệu",
        "Nguồn dữ liệu",
        "Yêu cầu đặc biệt khi gửi dữ liệu",
        'Gửi Lot DAI DIEN: "DD"\nGửi TOAN BO Lot: "TB"',
        "Nơi nhận dữ liệu",
        "DUNG LƯỢNG 1 LẦN GỬI",
    ]
    sample_send_rows = [
        [
            "RK370CA45322E",
            "45322E",
            "951103E",
            "QK1-8962",
            "MONTH",
            "MAP",
            "",
            "TB",
            "CANON THAI",
            "3.5",
        ],
        [
            "RS645VA44867G",
            "44867G",
            "860064V",
            "",
            "WEEK",
            "GROUP SESSION",
            "List excel\nFile data PDF\n(Nhập SLSX vào file data PDF+ ko nén file)",
            "DD",
            "BROTHER",
            "8.0",
        ],
        [
            "TBOSL2047204C",
            "47204C",
            "505461U",
            "",
            "ORDER",
            "KJS",
            "",
            "TB",
            "PG",
            "8.0",
        ],
        [
            "RK370CA44926F",
            "44926F",
            "957258S",
            "",
            "MONTH",
            "MAP",
            "",
            "TB",
            "SPO & CANON THAI",
            "3.5",
        ],
    ]

    sample_email_rows = [
        [
            "",
            "CANON THAI",
            "1",
            "",
            "customer@example.com",
            "Subject: CANON THAILAND Motor outgoing inspection record on <Month-Year>\n"
            "I send you the outgoing data in shipment on <Month-Year>.\n"
            "Please see attached file.\nThanks and best regard.",
            "3.5",
        ],
        [
            "70438 & 75052",
            "THO (KD)",
            "1",
            "950956E",
            "tho_customer@example.com; sub_contact@example.com",
            "Subject: Motor outgoing inspection record on <Month-Year>\n"
            "Please see attached file.\nThanks and best regard.",
            "8.0",
        ],
    ]

    if template_kind == "master_2sheet":
        ws0.title = "main"
        _style_worksheet(
            ws0,
            headers=sample_send_headers,
            sample_rows=sample_send_rows,
            banner_title="DANH MỤC QUẢN LÝ GỬI DỮ LIỆU KHÁCH HÀNG (SHEET 'main' — ĐỒNG BỘ 1-CLICK)",
        )
        ws_mail = wb.create_sheet(title="mail gửi KH")
        _style_worksheet(
            ws_mail,
            headers=EMAIL_CATALOG_COLUMNS,
            sample_rows=sample_email_rows,
            banner_title=None,
        )
        _add_guide_sheet(
            wb,
            "HƯỚNG DẪN ĐIỀN FILE EXCEL TỔNG 2 SHEET (ĐỒNG BỘ 1-CLICK)",
            [
                ("Sheet 'main'", "Bắt buộc", "Chứa danh mục mã hàng gửi dữ liệu (tự nhận diện dòng tiêu đề)."),
                ("Đối tượng gửi dữ liệu", "Bắt buộc", "Điền MONTH (kỳ Tháng), WEEK (kỳ Tuần), hoặc DAY / ORDER (kỳ Ngày)."),
                ("Nguồn dữ liệu", "Bắt buộc", "Điền MAP, KJS, hoặc GROUP SESSION. Nếu '-' hoặc 'thùng carton' ứng dụng tự bỏ qua gửi mail."),
                ("Gui_DL", "Bắt buộc", "Điền DD (gửi 1 Lot đại diện/Order) hoặc TB (gửi toàn bộ Lot)."),
                ("Nơi nhận dữ liệu", "Bắt buộc", "Tên KH khớp với sheet 'mail gửi KH'. Hỗ trợ nơi nhận ghép như 'SPO & CANON THAI'."),
                ("Yêu cầu đặc biệt", "Tùy chọn", "Nếu ghi 'ko nén file' (như BROTHER), app giữ nguyên PDF gốc không giảm chất lượng khi đóng ZIP."),
                ("Sheet 'mail gửi KH'", "Bắt buộc", "Chứa cấu hình người nhận email theo Tên KH & CategoryEmail."),
                ("MÃ HÀNG (sheet mail)", "Tùy chọn", "Để trống = nhận ALL mã hàng của KH; hoặc ghi nhiều mã cách nhau bởi dấu '&' hay xuống dòng."),
                ("Mã số KH (sheet mail)", "Tùy chọn", "Lọc riêng theo MSKH khi 1 KH có nhiều Category (cách nhau bằng dấu '&' hoặc xuống dòng)."),
            ],
        )

    elif template_kind == "send_data":
        ws0.title = "Data"
        _style_worksheet(
            ws0,
            headers=DATA_CATALOG_COLUMNS,
            sample_rows=sample_send_rows,
            banner_title=None,
        )
        _add_guide_sheet(
            wb,
            "HƯỚNG DẪN ĐIỀN DANH MỤC DATA GỬI MAIL",
            [
                ("SS", "Bắt buộc", "Mã thành phẩm đầy đủ (VD: RK370CA45322E). Đã định dạng Text giữ số 0 đầu."),
                ("Mã hàng", "Bắt buộc", "Mã hàng rút gọn 6 ký tự (VD: 45322E)."),
                ("MSKH", "Bắt buộc", "Mã số khách hàng trên ERP/KJS (VD: 951103E, 860072V)."),
                ("Đối tượng gửi dữ liệu", "Bắt buộc", "MONTH / WEEK / DAY / ORDER."),
                ("Nguồn dữ liệu", "Bắt buộc", "MAP / KJS / GROUP SESSION."),
                ("Gui_DL", "Bắt buộc", "DD (Lot đại diện) hoặc TB (Toàn bộ Lot)."),
                ("Nơi nhận dữ liệu", "Bắt buộc", "Tên khách hàng (hỗ trợ ghép bằng '&', VD: SPO & CANON THAI)."),
                ("DUNG LƯỢNG 1 LẦN GỬI", "Tùy chọn", "Giới hạn dung lượng mỗi file ZIP tính bằng MB (VD: 8.0, 3.5)."),
            ],
        )

    elif template_kind == "email_list":
        ws0.title = "mail gửi KH"
        _style_worksheet(
            ws0,
            headers=EMAIL_CATALOG_COLUMNS,
            sample_rows=sample_email_rows,
            banner_title=None,
        )
        _add_guide_sheet(
            wb,
            "HƯỚNG DẪN ĐIỀN DANH MỤC EMAIL KHÁCH HÀNG",
            [
                ("MÃ HÀNG", "Tùy chọn", "Trống = ALL; hoặc liệt kê mã cách nhau bởi '&' / xuống dòng (VD: 70438 & 75052)."),
                ("Tên KH", "Bắt buộc", "Tên khách hàng chuẩn (VD: CANON THAI, THO (KD), CANON QUE VO)."),
                ("CategoryEmail", "Bắt buộc", "Số nhóm email của khách hàng (1, 2, 3...)."),
                ("Mã số KH", "Tùy chọn", "Lọc theo MSKH nếu khách hàng tách nhóm theo MSKH."),
                ("Địa chỉ gửi mail", "Bắt buộc", "Một hoặc nhiều email phân cách bằng dấu ';'."),
                ("Nội dung gửi mail", "Bắt buộc", "Dòng đầu 'Subject: ... <Month-Year>', các dòng sau là nội dung email."),
                ("Max MB", "Tùy chọn", "Dung lượng ZIP tối đa mỗi mail (mặc định 8.0 MB; CANON 3.5 MB)."),
            ],
        )

    elif template_kind == "monthly_data":
        ws0.title = "FILE GOC"
        _style_worksheet(
            ws0,
            headers=MONTHLY_CATALOG_COLUMNS,
            sample_rows=[
                ["RK-370", "RK-370CA-44926G", "CANON"],
                ["RK-370", "RK-370CA-47142B", "HP"],
                ["RS-380", "RS-380PH-71039J", "DENSO"],
            ],
            banner_title=None,
        )
        _add_guide_sheet(
            wb,
            "HƯỚNG DẪN ĐIỀN DANH MỤC MONTHLY DATA",
            [
                ("Sheet 'FILE GOC'", "Khuyên dùng", "Mặc định tự chọn sheet 'FILE GOC' (hoặc chọn sheet bất kỳ trong hộp thoại nạp trực quan)."),
                ("Chủng loại", "Bắt buộc", "Tên dòng motor (VD: RK-370, RS-385, RS-380)."),
                ("Mã hàng", "Bắt buộc", "Mã motor đầy đủ có dấu gạch ngang (VD: RK-370CA-44926G)."),
                ("Khách hàng", "Bắt buộc", "CANON, HP, hoặc DENSO."),
            ],
        )

    elif template_kind == "kjs_sample":
        ws0.title = "KJS_DATA"
        _style_worksheet(
            ws0,
            headers=["ITEM", "LOT_NO", "PRODUCTION_ORDER_NO", "ACCEPT_QTY", "CUSTOMER"],
            sample_rows=[
                ["RK370CA44926G", "HDB55521-1", "A0140133", "11690", "860072V"],
                ["RK370CA47142B", "HNB35506-2", "A0139709", "7061", "962407H"],
                ["RS380PH71039J", "HD775506-2", "A0139713", "2091", "101097"],
            ],
            banner_title=None,
        )
        _add_guide_sheet(
            wb,
            "HƯỚNG DẪN DỮ LIỆU NGUỒN KJS",
            [
                ("ITEM", "Bắt buộc", "Mã thành phẩm (VD: RK370CA44926G)."),
                ("LOT_NO", "Bắt buộc", "Số Lot sản xuất (VD: HDB55521-1)."),
                ("PRODUCTION_ORDER_NO", "Bắt buộc", "Mã lệnh sản xuất (> 6 ký tự khi đối chiếu Monthly Data, VD: A0140133)."),
                ("ACCEPT_QTY", "Khuyên dùng", "Số lượng đạt (điền tự động vào báo cáo Monthly Data)."),
                ("CUSTOMER", "Bắt buộc", "Mã số khách hàng (MSKH, VD: 860072V)."),
            ],
        )

    elif template_kind == "map_erp_sample":
        ws0.title = "MAP_ERP_DATA"
        _style_worksheet(
            ws0,
            headers=["Sales Part No", "End Customer No", "Lot No", "W/d/r No", "Straight No"],
            sample_rows=[
                ["RK370CA45322E", "951103E", "HDB555283", "A0142008", "MG1244041"],
                ["RS445PD44146G", "860072V", "HDB555120", "A0141990", ""],
            ],
            banner_title=None,
        )
        _add_guide_sheet(
            wb,
            "HƯỚNG DẪN DỮ LIỆU NGUỒN MAP-ERP",
            [
                ("Sales Part No", "Bắt buộc", "Mã SS thành phẩm (khớp cột SS trong danh mục Data)."),
                ("End Customer No", "Bắt buộc", "Mã số khách hàng (khớp cột MSKH trong danh mục Data)."),
                ("Lot No", "Bắt buộc", "Số Lot để tìm thư mục PDF trong Data gốc."),
                ("W/d/r No", "Khuyên dùng", "Số Order/WDR (dùng để lọc 1 Lot đại diện ở chế độ DD và đặt tên file PDF)."),
                ("Straight No", "Tùy chọn", "Mã Straight No đính kèm trong ngoặc tên file PDF nếu có."),
            ],
        )

    else:
        raise ValueError(f"Loại mẫu Excel không hợp lệ: {template_kind}")

    wb.save(out)
    wb.close()
    return out


def export_excel_template(parent=None, template_kind: str = "master_2sheet") -> Path | None:
    """Prompt user for save path, generate formatted Excel template, and offer to open it."""
    meta = TEMPLATE_METADATA.get(template_kind, TEMPLATE_METADATA["master_2sheet"])
    save_path = filedialog.asksaveasfilename(
        title=f"Lưu {meta['label']}",
        defaultextension=".xlsx",
        initialfile=meta["default_filename"],
        filetypes=[("Excel Workbook (*.xlsx)", "*.xlsx")],
        parent=parent,
    )
    if not save_path:
        return None

    try:
        out_path = generate_excel_template_file(template_kind, save_path)
        if messagebox.askyesno(
            "Xuất Excel Mẫu Thành Công",
            f"Đã tạo file Excel mẫu tại:\n{out_path}\n\nBạn có muốn mở file này ngay không?",
            parent=parent,
        ):
            try:
                os.startfile(str(out_path))
            except OSError as exc:
                logger.warning("Could not open template file %s: %s", out_path, exc)
        return out_path
    except Exception as exc:
        logger.exception("Failed exporting Excel template (%s): %s", template_kind, exc)
        messagebox.showerror("Lỗi", f"Không thể xuất file Excel mẫu:\n{exc}", parent=parent)
        return None


def open_template_picker_dialog(parent):
    """Open a clean modal allowing user to choose and export any of the 6 Excel templates."""
    win = tk.Toplevel(parent)
    win.title("Xuất File Excel Mẫu")
    win.geometry("520x420")
    win.resizable(False, False)
    win.configure(bg=BG_COLOR)

    card = create_card_frame(win, padx=18, pady=14)
    card.pack(fill="both", expand=True, padx=14, pady=14)

    tk.Label(
        card,
        text="Chọn loại File Excel Mẫu cần xuất",
        font=(FONT_FAMILY, 12, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x", pady=(0, 4))

    tk.Label(
        card,
        text="Mỗi file mẫu đã có sẵn tiêu đề chuẩn, dòng ví dụ, định dạng Text giữ số 0 đầu và sheet Hướng dẫn.",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
        wraplength=460,
        justify="left",
    ).pack(fill="x", pady=(0, 10))

    for kind, meta in TEMPLATE_METADATA.items():
        variant = "primary" if kind == "master_2sheet" else "teal"
        create_modern_button(
            card,
            text=f"📥  {meta['label']}",
            command=lambda k=kind: export_excel_template(win, k),
            variant=variant,
            font_size=10,
            padx=12,
            pady=7,
        ).pack(fill="x", pady=4)

    create_modern_button(
        card,
        text="Đóng",
        command=win.destroy,
        variant="neutral",
        font_size=10,
        padx=14,
        pady=6,
    ).pack(pady=(10, 0))

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_cancel=win.destroy)


def _locate_master_sheets(excel_path: Path) -> tuple[str, int, str, int]:
    """
    Auto-detect (data_sheet_name, data_header_row, email_sheet_name, email_header_row)
    inside a 2-sheet master workbook.
    """
    sheets = get_excel_sheet_names(excel_path)
    if not sheets:
        raise ValueError("File Excel không chứa sheet nào!")

    data_sheet = None
    email_sheet = None

    for s in sheets:
        low = s.strip().lower()
        if low == "main" and data_sheet is None:
            data_sheet = s
        elif ("mail" in low or "email" in low) and email_sheet is None:
            email_sheet = s

    # Fallback detection by scanning header signatures across sheets
    sheet_previews: dict[str, pd.DataFrame] = {}
    for s in sheets:
        sheet_previews[s] = read_tabular_file(excel_path, sheet_name=s, header=None, nrows=25)

    if data_sheet is None:
        best_s, best_sc = None, -1.0
        for s in sheets:
            if s == email_sheet:
                continue
            preview = sheet_previews[s]
            r = detect_best_header_row(preview, DATA_CATALOG_COLUMNS)
            hdrs = build_headers_from_row(preview, r)
            mapped = auto_map_columns(hdrs, ["SS", "Mã hàng", "MSKH", "Nơi nhận dữ liệu"])
            sc = sum(1 for v in mapped.values() if v)
            if sc > best_sc:
                best_sc = sc
                best_s = s
        if best_s and best_sc >= 2:
            data_sheet = best_s

    if email_sheet is None:
        best_s, best_sc = None, -1.0
        for s in sheets:
            if s == data_sheet:
                continue
            preview = sheet_previews[s]
            r = detect_best_header_row(preview, EMAIL_CATALOG_COLUMNS)
            hdrs = build_headers_from_row(preview, r)
            mapped = auto_map_columns(hdrs, ["Tên KH", "Địa chỉ gửi mail", "Nội dung gửi mail"])
            sc = sum(1 for v in mapped.values() if v)
            if sc > best_sc:
                best_sc = sc
                best_s = s
        if best_s and best_sc >= 2:
            email_sheet = best_s

    if not data_sheet or not email_sheet:
        raise ValueError(
            f"Không tìm thấy đủ 2 sheet Data ('main') và Email ('mail gửi KH') trong file.\n"
            f"Các sheet hiện có: {', '.join(sheets)}"
        )

    data_hdr_row = detect_best_header_row(sheet_previews[data_sheet], DATA_CATALOG_COLUMNS)
    email_hdr_row = detect_best_header_row(sheet_previews[email_sheet], EMAIL_CATALOG_COLUMNS)
    return data_sheet, data_hdr_row, email_sheet, email_hdr_row


def sync_from_master_excel_file(excel_path: str | Path, save: bool = True) -> dict:
    """
    Read a 2-sheet master Excel workbook directly, normalize Data + Email catalogs,
    and atomically update data.csv, email.csv, and email.json without intermediate CSVs.
    """
    path_obj = Path(excel_path)
    if not path_obj.is_file():
        raise FileNotFoundError(f"Không tìm thấy file Excel: {path_obj}")

    data_sheet, data_hdr_row, email_sheet, email_hdr_row = _locate_master_sheets(path_obj)

    raw_data = read_tabular_file(path_obj, sheet_name=data_sheet, header=None)
    data_src_headers = build_headers_from_row(raw_data, data_hdr_row)
    data_col_map = auto_map_columns(data_src_headers, DATA_CATALOG_COLUMNS, threshold=0.72)
    extracted_data = extract_mapped_dataframe(
        raw_data,
        header_row=data_hdr_row,
        source_headers=data_src_headers,
        column_mapping=data_col_map,
        target_columns=DATA_CATALOG_COLUMNS,
        multiline_columns={"Yêu cầu đặc biệt khi gửi dữ liệu"},
    )
    norm_data = normalize_data_catalog_df(extracted_data)

    raw_email = read_tabular_file(path_obj, sheet_name=email_sheet, header=None)
    email_src_headers = build_headers_from_row(raw_email, email_hdr_row)
    email_col_map = auto_map_columns(email_src_headers, EMAIL_CATALOG_COLUMNS, threshold=0.72)
    extracted_email = extract_mapped_dataframe(
        raw_email,
        header_row=email_hdr_row,
        source_headers=email_src_headers,
        column_mapping=email_col_map,
        target_columns=EMAIL_CATALOG_COLUMNS,
        multiline_columns={"MÃ HÀNG", "Mã số KH", "Nội dung gửi mail"},
    )
    norm_email, fixes = normalize_email_catalog_df(extracted_email, data_df=norm_data)
    email_json = build_email_json_dict(norm_email)
    audit = audit_catalog_consistency(norm_data, norm_email)
    data_present = [t for t, s in data_col_map.items() if s]
    email_present = [t for t, s in email_col_map.items() if s]

    rep = {
        "excel_path": str(path_obj),
        "data_sheet": data_sheet,
        "data_header_row": data_hdr_row + 1,
        "email_sheet": email_sheet,
        "email_header_row": email_hdr_row + 1,
        "data_rows": len(norm_data),
        "email_rows": len(norm_email),
        "fixes": fixes,
        "audit": audit,
        "data_df": norm_data,
        "email_df": norm_email,
        "email_json": email_json,
        "data_present_cols": data_present,
        "email_present_cols": email_present,
    }

    if save:
        # Không ghi đè mù: upsert theo khóa (không xóa dòng) + sao lưu DATASETC/backup trước khi ghi
        from ult.common.catalog_sync import sync_master_upsert_all

        rep["upsert"] = sync_master_upsert_all(rep)
        _remember_master_excel_path(path_obj)

    return rep


def _remember_master_excel_path(path_obj: Path) -> None:
    cfg_path = get_datasetc_dir("config", "ConfigSendEmail.json")
    cfg = load_json_safe(cfg_path, default={})
    cfg["last_master_excel_path"] = str(path_obj)
    cfg["data_file_path"] = str(path_obj)
    save_json_safe(cfg_path, cfg, indent=4)


def sync_from_master_excel_dialog(parent, initial_path: str | None = None, on_done=None):
    """Open interactive 1-Click Master Excel Sync dialog with preview & consistency report."""
    cfg_path = get_datasetc_dir("config", "ConfigSendEmail.json")
    cfg = load_json_safe(cfg_path, default={})
    remembered = initial_path or cfg.get("last_master_excel_path") or cfg.get("data_file_path") or ""

    win = tk.Toplevel(parent)
    win.title("Đồng Bộ 1-Click Từ File Excel Tổng (2 Sheet)")
    win.geometry("760x520")
    win.minsize(680, 460)
    win.configure(bg=BG_COLOR)

    top_card = create_card_frame(win, padx=16, pady=12)
    top_card.pack(fill="x", padx=14, pady=(14, 8))

    tk.Label(
        top_card,
        text="Đồng Bộ Trực Tiếp Danh Mục Data & Email Khách Hàng (Không Qua CSV Trung Gian)",
        font=(FONT_FAMILY, 11, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x", pady=(0, 8))

    file_row = tk.Frame(top_card, bg=CARD_BG)
    file_row.pack(fill="x")

    path_var = tk.StringVar(value=remembered)
    entry_path = tk.Entry(
        file_row,
        textvariable=path_var,
        font=(FONT_FAMILY, 10),
        relief="solid",
        bd=1,
    )
    entry_path.pack(side=tk.LEFT, fill="x", expand=True, padx=(0, 8), ipady=4)

    report_card = create_card_frame(win, padx=16, pady=12)
    report_card.pack(fill="both", expand=True, padx=14, pady=4)

    tk.Label(
        report_card,
        text="Kết quả kiểm tra & xem trước cấu trúc Workbook:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x", pady=(0, 6))

    report_txt = tk.Text(
        report_card,
        font=("Consolas", 10),
        bg="#f8fafc",
        fg=TEXT_PRIMARY,
        relief="solid",
        bd=1,
        wrap="word",
        state="disabled",
    )
    report_sb = ttk.Scrollbar(report_card, orient="vertical", command=report_txt.yview)
    report_txt.configure(yscrollcommand=report_sb.set)
    report_txt.pack(side=tk.LEFT, fill="both", expand=True)
    report_sb.pack(side=tk.RIGHT, fill="y")

    def _set_report(text: str):
        report_txt.configure(state="normal")
        report_txt.delete("1.0", tk.END)
        report_txt.insert("1.0", text)
        report_txt.configure(state="disabled")

    def _format_report(rep: dict, saved: bool) -> str:
        lines = [
            f"Trạng thái   : {'ĐÃ ĐỒNG BỘ & LƯU THÀNH CÔNG' if saved else 'XEM TRƯỚC HỢP LỆ — SẴN SÀNG ĐỒNG BỘ'}",
            f"File Excel   : {rep['excel_path']}",
            f"Sheet Data   : '{rep['data_sheet']}' (Tiêu đề ở dòng {rep['data_header_row']}) -> {rep['data_rows']:,} dòng hợp lệ",
            f"Sheet Email  : '{rep['email_sheet']}' (Tiêu đề ở dòng {rep['email_header_row']}) -> {rep['email_rows']:,} cấu hình email",
            "-" * 68,
        ]
        fixes = rep.get("fixes") or []
        lines.append(f"Chuẩn hóa tự động ({len(fixes)} mục):")
        if fixes:
            for fx in fixes[:20]:
                lines.append(f"  ✓ {fx}")
            if len(fixes) > 20:
                lines.append(f"  ... và {len(fixes) - 20} mục khác.")
        else:
            lines.append("  ✓ Dữ liệu đã sạch chuẩn 100%.")

        audit = rep.get("audit") or {}
        missing_em = audit.get("missing_email_customers") or []
        mskh_warn = audit.get("mskh_warnings") or []
        lines.append("-" * 68)
        if missing_em:
            lines.append(
                f"⚠ Khách hàng có trong Data nhưng chưa khai báo trong sheet Email ({len(missing_em)}): "
                + ", ".join(missing_em)
            )
        else:
            lines.append("✓ Tất cả khách hàng gửi mail trong Data đều đã có cấu hình Email.")

        if mskh_warn:
            lines.append(f"⚠ Cảnh báo lệch Mã số KH ({len(mskh_warn)}):")
            for w in mskh_warn:
                lines.append(f"  - {w}")
        else:
            lines.append("✓ Đối chiếu Mã số KH giữa Data và Email khớp 100%.")
        return "\n".join(lines)

    def _preview_current(_evt=None):
        p = clean_path_str(path_var.get())
        if p != path_var.get():
            path_var.set(p)
        if not p or not os.path.isfile(p):
            _set_report(
                "Hãy chọn file Excel tổng gồm 2 sheet ('main' và 'mail gửi KH'),\n"
                "hoặc nhấn nút 'Xuất Excel Mẫu Tổng' để tạo mẫu chuẩn."
            )
            return
        try:
            rep = sync_from_master_excel_file(p, save=False)
            _set_report(_format_report(rep, saved=False))
        except Exception as exc:
            _set_report(f"❌ Không thể đọc cấu trúc 2 sheet từ file này:\n{exc}")

    def _browse():
        cur_p = clean_path_str(path_var.get())
        init_dir = os.path.dirname(cur_p) if os.path.isfile(cur_p) else None
        fp = filedialog.askopenfilename(
            title="Chọn File Excel Tổng (2 Sheet: main & mail gửi KH)",
            initialdir=init_dir,
            filetypes=[("Excel Files", "*.xlsx *.xlsm *.xls *.xlsb"), ("All Files", "*.*")],
            parent=win,
        )
        if fp:
            path_var.set(fp)
            _preview_current()

    entry_path.bind("<Return>", _preview_current)

    create_modern_button(file_row, "Chọn File Excel...", _browse, variant="primary", padx=12, pady=5).pack(
        side=tk.LEFT, padx=(0, 6)
    )
    create_modern_button(
        file_row,
        "Kiểm tra thử",
        _preview_current,
        variant="subtle",
        padx=10,
        pady=5,
    ).pack(side=tk.LEFT)

    def _do_sync():
        p = clean_path_str(path_var.get())
        if p != path_var.get():
            path_var.set(p)
        if not p or not os.path.isfile(p):
            messagebox.showwarning("Thiếu file", "Vui lòng chọn file Excel tổng hợp lệ!", parent=win)
            return
        try:
            rep = sync_from_master_excel_file(p, save=False)
        except Exception as exc:
            logger.exception("Master Excel sync failed for %s: %s", p, exc)
            messagebox.showerror("Lỗi đồng bộ", f"Không thể đọc file Excel:\n{exc}", parent=win)
            return

        from ult.common.catalog_sync import run_master_sync_with_preview

        def _finished(results: dict):
            applied_any = results.get("data") or results.get("email")
            if applied_any:
                _remember_master_excel_path(Path(p))
            if win.winfo_exists():
                _set_report(
                    _format_report(rep, saved=bool(applied_any))
                    + "\n" + "-" * 68
                    + f"\nData: {'ĐÃ ÁP DỤNG' if results.get('data') else 'không ghi'}  •  "
                    f"Email: {'ĐÃ ÁP DỤNG' if results.get('email') else 'không ghi'}"
                    + "\n(Upsert theo khóa, không xóa dòng; bản cũ đã sao lưu trong DATASETC/backup)"
                )
            if applied_any and callable(on_done):
                on_done(rep)

        run_master_sync_with_preview(win, rep, on_finished=_finished)

    btn_bar = tk.Frame(win, bg=BG_COLOR)
    btn_bar.pack(fill="x", padx=14, pady=(6, 14))

    create_modern_button(
        btn_bar,
        "📥 Xuất Excel Mẫu Tổng (2 Sheet)",
        lambda: export_excel_template(win, "master_2sheet"),
        variant="teal",
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT)

    create_modern_button(
        btn_bar,
        "Đóng",
        win.destroy,
        variant="neutral",
        padx=18,
        pady=7,
    ).pack(side=tk.RIGHT, padx=(8, 0))

    create_modern_button(
        btn_bar,
        "⚡ Đồng Bộ (Xem trước thay đổi)",
        _do_sync,
        variant="success",
        padx=18,
        pady=7,
    ).pack(side=tk.RIGHT)

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_cancel=win.destroy)
    _preview_current()


def open_visual_excel_importer(
    parent,
    target_columns: list[str],
    title: str,
    on_import,
    default_mode: str = "merge",
    preferred_sheet: str | None = None,
    template_kind: str | None = None,
    multiline_columns: set[str] | None = None,
):
    """
    Visual Excel/CSV Importer dialog:
    - Pick any .xlsx/.xlsm/.xls/.xlsb/.csv/.txt file
    - Pick Sheet & auto-detect Header Row (or click directly on any preview row to set as header!)
    - Visual 25-row preview Treeview + automatic fuzzy column mapping Comboboxes
    - Choose Merge (Gộp & Cập nhật) or Replace (Thay thế toàn bộ)
    - Optional 1-click 'Xuất Excel Mẫu' button
    """
    win = tk.Toplevel(parent)
    win.title(title)
    win.geometry("1040x650")
    win.minsize(860, 490)
    win.configure(bg=BG_COLOR)

    state_box = {
        "file_path": "",
        "is_excel": False,
        "raw_df": pd.DataFrame(),
        "source_headers": [],
    }

    # --- Top Bar: File picker + Sheet + Header Row + Template button ---
    top_card = create_card_frame(win, padx=14, pady=10)
    top_card.pack(fill="x", padx=12, pady=(12, 6))

    row1 = tk.Frame(top_card, bg=CARD_BG)
    row1.pack(fill="x", pady=(0, 8))

    tk.Label(
        row1,
        text="File nguồn:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(side=tk.LEFT, padx=(0, 8))

    path_var = tk.StringVar(value="")
    entry_path = tk.Entry(
        row1,
        textvariable=path_var,
        font=(FONT_FAMILY, 10),
        relief="solid",
        bd=1,
    )
    entry_path.pack(side=tk.LEFT, fill="x", expand=True, padx=(0, 8), ipady=3)

    row2 = tk.Frame(top_card, bg=CARD_BG)
    row2.pack(fill="x")

    tk.Label(row2, text="Sheet:", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).pack(
        side=tk.LEFT, padx=(0, 6)
    )
    sheet_var = tk.StringVar(value="")
    sheet_cb = ttk.Combobox(row2, textvariable=sheet_var, state="disabled", width=22)
    sheet_cb.pack(side=tk.LEFT, padx=(0, 16))

    tk.Label(row2, text="Dòng tiêu đề (từ 1):", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).pack(
        side=tk.LEFT, padx=(0, 6)
    )
    header_row_var = tk.StringVar(value="1")
    header_spin = tk.Spinbox(
        row2,
        from_=1,
        to=50,
        textvariable=header_row_var,
        width=6,
        font=(FONT_FAMILY, 10),
    )
    header_spin.pack(side=tk.LEFT, padx=(0, 10))

    def _read_header_row_1based(max_rows: int) -> int:
        try:
            raw_txt = str(header_row_var.get() or "").strip()
            parsed = int(float(raw_txt)) if raw_txt else 1
        except (tk.TclError, ValueError, TypeError):
            parsed = 1
        return max(1, min(parsed, max(1, max_rows)))

    info_var = tk.StringVar(value="Chưa chọn file.")
    tk.Label(
        row2,
        textvariable=info_var,
        font=(FONT_FAMILY, 9, "bold"),
        bg=CARD_BG,
        fg="#1d4ed8",
    ).pack(side=tk.RIGHT)

    # --- Middle: Preview Treeview ---
    preview_card = create_card_frame(win, padx=12, pady=8)
    preview_card.pack(fill="both", expand=True, padx=12, pady=4)

    hdr_bar = tk.Frame(preview_card, bg=CARD_BG)
    hdr_bar.pack(fill="x", pady=(0, 4))
    tk.Label(
        hdr_bar,
        text="Xem trước 25 dòng đầu của file (Mẹo: Nhấp đúp vào một dòng để đặt dòng đó làm Tiêu đề cột):",
        font=(FONT_FAMILY, 9, "bold"),
        bg=CARD_BG,
        fg=TEXT_MUTED,
    ).pack(side=tk.LEFT)

    tree_box = tk.Frame(preview_card, bg=CARD_BG)
    tree_box.pack(fill="both", expand=True)
    preview_tree = ttk.Treeview(tree_box, show="headings", height=7)
    sb_y = ttk.Scrollbar(tree_box, orient="vertical", command=preview_tree.yview)
    sb_x = ttk.Scrollbar(tree_box, orient="horizontal", command=preview_tree.xview)
    preview_tree.configure(yscrollcommand=sb_y.set, xscrollcommand=sb_x.set)
    preview_tree.grid(row=0, column=0, sticky="nsew")
    sb_y.grid(row=0, column=1, sticky="ns")
    sb_x.grid(row=1, column=0, sticky="ew")
    tree_box.columnconfigure(0, weight=1)
    tree_box.rowconfigure(0, weight=1)

    preview_tree.tag_configure("header_active", background="#dbeafe", foreground="#1e3a8a")
    preview_tree.tag_configure("above_header", background="#f1f5f9", foreground="#94a3b8")
    preview_tree.tag_configure("even", background="#ffffff", foreground=TEXT_PRIMARY)
    preview_tree.tag_configure("odd", background="#f8fafc", foreground=TEXT_PRIMARY)

    # --- Mapping + Mode Card ---
    map_card = create_card_frame(win, padx=14, pady=10)
    map_card.pack(fill="x", padx=12, pady=4)

    tk.Label(
        map_card,
        text="Ánh xạ cột tự động (Cột đích của phần mềm  ←  Cột trong file nguồn):",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x", pady=(0, 6))

    map_grid = tk.Frame(map_card, bg=CARD_BG)
    map_grid.pack(fill="x")

    SKIP_OPTION = "(Bỏ qua / Để trống)"
    map_vars: dict[str, tk.StringVar] = {}
    map_cbs: dict[str, ttk.Combobox] = {}

    cols_per_row = 2 if len(target_columns) <= 8 else 3
    for idx, tcol in enumerate(target_columns):
        r_i = idx // cols_per_row
        c_i = (idx % cols_per_row) * 2
        tk.Label(
            map_grid,
            text=f"{tcol}:",
            font=(FONT_FAMILY, 9, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
        ).grid(row=r_i, column=c_i, sticky="e", padx=(8, 4), pady=3)
        var = tk.StringVar(value=SKIP_OPTION)
        cb = ttk.Combobox(map_grid, textvariable=var, state="readonly", width=24)
        cb.grid(row=r_i, column=c_i + 1, sticky="ew", padx=(0, 10), pady=3)
        map_grid.columnconfigure(c_i + 1, weight=1)
        map_vars[tcol] = var
        map_cbs[tcol] = cb

    # --- Bottom Bar: Mode radios + Action buttons (packed BOTTOM before preview_card so buttons never clip) ---
    bottom_bar = tk.Frame(win, bg=BG_COLOR)
    bottom_bar.pack(side=tk.BOTTOM, fill="x", padx=12, pady=(6, 12), before=preview_card)
    map_card.pack_configure(side=tk.BOTTOM, fill="x", padx=12, pady=4, before=preview_card)

    mode_var = tk.StringVar(value=default_mode if default_mode in ("merge", "replace") else "merge")
    mode_box = tk.Frame(bottom_bar, bg=BG_COLOR)
    mode_box.pack(side=tk.LEFT)
    tk.Label(
        mode_box,
        text="Chế độ nạp:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=BG_COLOR,
        fg=TEXT_PRIMARY,
    ).pack(side=tk.LEFT, padx=(0, 8))
    tk.Radiobutton(
        mode_box,
        text="Gộp & Cập nhật (Merge)",
        variable=mode_var,
        value="merge",
        font=(FONT_FAMILY, 10),
        bg=BG_COLOR,
    ).pack(side=tk.LEFT, padx=(0, 10))
    tk.Radiobutton(
        mode_box,
        text="Thay thế toàn bộ (Replace)",
        variable=mode_var,
        value="replace",
        font=(FONT_FAMILY, 10),
        bg=BG_COLOR,
    ).pack(side=tk.LEFT)

    def _refresh_preview_and_mapping():
        raw_df = state_box["raw_df"]
        preview_tree.delete(*preview_tree.get_children())
        if raw_df is None or raw_df.empty:
            return

        hdr_1 = _read_header_row_1based(len(raw_df))
        hdr_0 = hdr_1 - 1
        if str(header_row_var.get()).strip() != str(hdr_1):
            header_row_var.set(str(hdr_1))

        src_headers = build_headers_from_row(raw_df, hdr_0)
        state_box["source_headers"] = src_headers

        ncols = len(src_headers)
        tree_cols = ["_row_no"] + [f"c{i}" for i in range(ncols)]
        preview_tree["columns"] = tree_cols
        preview_tree.heading("_row_no", text="Dòng #")
        preview_tree.column("_row_no", width=68, anchor="center", stretch=False)
        for i, hname in enumerate(src_headers):
            col_id = f"c{i}"
            col_letter = get_column_letter(i + 1)
            preview_tree.heading(col_id, text=f"{col_letter}: {hname[:28]}")
            preview_tree.column(col_id, width=145, anchor="w")

        preview_limit = min(len(raw_df), 25)
        for r_idx in range(preview_limit):
            vals = [f"Dòng {r_idx + 1}" + (" ★" if r_idx == hdr_0 else "")]
            vals.extend(clean_text(v) for v in raw_df.iloc[r_idx].tolist())
            if r_idx < hdr_0:
                tag = "above_header"
            elif r_idx == hdr_0:
                tag = "header_active"
            else:
                tag = "even" if (r_idx - hdr_0) % 2 == 1 else "odd"
            preview_tree.insert("", "end", iid=str(r_idx), values=vals, tags=(tag,))

        auto_map = auto_map_columns(src_headers, target_columns)
        cb_options = [SKIP_OPTION] + src_headers
        matched_count = 0
        for tcol in target_columns:
            map_cbs[tcol]["values"] = cb_options
            suggested = auto_map.get(tcol, "")
            if suggested:
                map_vars[tcol].set(suggested)
                matched_count += 1
            else:
                map_vars[tcol].set(SKIP_OPTION)

        est_data_rows = max(0, len(raw_df) - (hdr_0 + 1))
        info_var.set(
            f"Tổng ~{est_data_rows:,} dòng dữ liệu | Đã khớp tự động {matched_count}/{len(target_columns)} cột"
        )

    def _load_selected_sheet(auto_detect_hdr: bool = True):
        fp = state_box["file_path"]
        if not fp or not os.path.isfile(fp):
            return
        try:
            sh = sheet_var.get() if state_box["is_excel"] else 0
            raw_df = read_tabular_file(fp, sheet_name=sh, header=None)
            state_box["raw_df"] = raw_df
            header_spin.configure(to=max(1, min(50, len(raw_df))))
            if auto_detect_hdr:
                best_hdr = detect_best_header_row(raw_df, target_columns)
                header_row_var.set(str(best_hdr + 1))
            _refresh_preview_and_mapping()
        except Exception as exc:
            logger.exception("Visual importer failed reading %s: %s", fp, exc)
            messagebox.showerror("Lỗi đọc file", f"Không thể đọc dữ liệu từ file:\n{exc}", parent=win)

    def _apply_chosen_file(fp: str):
        fp = clean_path_str(fp)
        if not fp:
            return
        if not os.path.isfile(fp):
            messagebox.showwarning("Không tìm thấy file", f"File không tồn tại:\n{fp}", parent=win)
            return
        path_var.set(fp)
        state_box["file_path"] = fp
        ext = Path(fp).suffix.lower()
        state_box["is_excel"] = ext in (".xlsx", ".xlsm", ".xls", ".xlsb")

        if state_box["is_excel"]:
            try:
                sheets = get_excel_sheet_names(fp)
            except Exception as exc:
                messagebox.showerror("Lỗi", f"Không thể đọc danh sách Sheet:\n{exc}", parent=win)
                return
            sheet_cb.configure(state="readonly", values=sheets)
            chosen_sheet = sheets[0] if sheets else ""
            if preferred_sheet:
                for s in sheets:
                    if s.strip().lower() == preferred_sheet.strip().lower():
                        chosen_sheet = s
                        break
            sheet_var.set(chosen_sheet)
        else:
            sheet_cb.configure(state="disabled", values=[])
            sheet_var.set("(CSV / TXT)")

        _load_selected_sheet(auto_detect_hdr=True)

    def _pick_file():
        cur_p = clean_path_str(path_var.get())
        init_dir = os.path.dirname(cur_p) if cur_p and os.path.exists(cur_p) else None
        fp = filedialog.askopenfilename(
            title="Chọn file Excel hoặc CSV cần nạp",
            initialdir=init_dir,
            filetypes=EXCEL_CSV_FILETYPES,
            parent=win,
        )
        if not fp:
            return
        _apply_chosen_file(fp)

    entry_path.bind("<Return>", lambda _e: (_apply_chosen_file(path_var.get()), "break")[1])

    def _set_selected_row_as_header(_evt=None):
        sel = preview_tree.selection()
        if not sel:
            return
        try:
            r_idx = int(sel[0])
            header_row_var.set(str(r_idx + 1))
            _refresh_preview_and_mapping()
        except ValueError:
            pass

    preview_tree.bind("<Double-1>", _set_selected_row_as_header)
    sheet_cb.bind("<<ComboboxSelected>>", lambda _e: _load_selected_sheet(auto_detect_hdr=True))
    header_spin.configure(command=_refresh_preview_and_mapping)
    header_spin.bind("<Return>", lambda _e: _refresh_preview_and_mapping())
    header_spin.bind("<FocusOut>", lambda _e: _refresh_preview_and_mapping())

    create_modern_button(row1, "Chọn File...", _pick_file, variant="primary", padx=14, pady=5).pack(
        side=tk.LEFT, padx=(0, 6)
    )
    if template_kind:
        create_modern_button(
            row1,
            "📥 Xuất Excel Mẫu",
            lambda: export_excel_template(win, template_kind),
            variant="teal",
            padx=12,
            pady=5,
        ).pack(side=tk.LEFT)

    create_modern_button(
        row2,
        "Đặt dòng đang chọn làm Tiêu đề",
        _set_selected_row_as_header,
        variant="subtle",
        font_size=9,
        padx=10,
        pady=4,
    ).pack(side=tk.LEFT)

    def _confirm_import():
        raw_df = state_box["raw_df"]
        if raw_df is None or raw_df.empty:
            messagebox.showwarning("Chưa có dữ liệu", "Vui lòng chọn file có dữ liệu trước!", parent=win)
            return

        col_mapping = {
            tcol: ("" if map_vars[tcol].get() == SKIP_OPTION else map_vars[tcol].get())
            for tcol in target_columns
        }
        if not any(col_mapping.values()):
            messagebox.showwarning(
                "Chưa ánh xạ cột",
                "Vui lòng ánh xạ ít nhất 1 cột từ file nguồn vào cột đích!",
                parent=win,
            )
            return

        hdr_0 = _read_header_row_1based(len(raw_df)) - 1
        imported_df = extract_mapped_dataframe(
            raw_df,
            header_row=hdr_0,
            source_headers=state_box["source_headers"],
            column_mapping=col_mapping,
            target_columns=target_columns,
            multiline_columns=multiline_columns,
        )
        if imported_df.empty:
            messagebox.showwarning(
                "Dữ liệu rỗng",
                "Không có dòng dữ liệu hợp lệ nào phía dưới dòng tiêu đề đã chọn!",
                parent=win,
            )
            return

        chosen_mode = mode_var.get()
        if chosen_mode == "replace":
            if not messagebox.askyesno(
                "Xác nhận thay thế",
                f"Bạn đã chọn 'Thay thế toàn bộ'.\n"
                f"Toàn bộ dữ liệu hiện tại sẽ được thay bằng {len(imported_df):,} dòng mới.\n"
                f"Tiếp tục?",
                parent=win,
            ):
                return

        if callable(on_import):
            imported_df.attrs["mapped_columns"] = [t for t, s in col_mapping.items() if s]
            on_import(imported_df, chosen_mode, state_box["file_path"])
        if win.winfo_exists():
            win.destroy()

    create_modern_button(bottom_bar, "Hủy", win.destroy, variant="neutral", padx=18, pady=7).pack(
        side=tk.RIGHT, padx=(8, 0)
    )
    create_modern_button(
        bottom_bar,
        "✓ Nhập Dữ Liệu Vào Bảng",
        _confirm_import,
        variant="success",
        padx=20,
        pady=7,
    ).pack(side=tk.RIGHT)

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_cancel=win.destroy)
    win.after(80, _pick_file)
