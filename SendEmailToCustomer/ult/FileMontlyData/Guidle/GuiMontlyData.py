from __future__ import annotations

import datetime
import os
from pathlib import Path
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import zipfile

import pandas as pd
import win32com.client as win32

from ult.FileMontlyData.Guidle import stateMontly
from ult.common.excel_studio import (
    EXCEL_CSV_FILETYPES,
    export_excel_template,
    open_visual_excel_importer,
)
from ult.common.io_utils import (
    clean_path_str,
    clean_text,
    copy_file_writable,
    ensure_writable_file,
    load_json_safe,
    normalize_col_name,
    read_csv_with_fallback,
    read_tabular_file,
    save_json_safe,
)
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.pipeline import PipelineError, get_pipeline, run_pipeline_lane
from ult.common.ui_utils import (
    BG_COLOR,
    CARD_BG,
    CheckboxTreeviewController,
    FONT_FAMILY,
    HEADER_BG,
    HEADER_FG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TaskProgress,
    apply_column_filters,
    ask_execution_scope_dialog,
    attach_quick_search_bar,
    bind_dialog_keys,
    center_window,
    create_card_frame,
    create_modern_button,
    export_table_status_dialog,
    make_modal,
    open_filter_dialog,
    populate_treeview,
    run_background_task,
)

logger = get_logger(__name__)

# Excel COM constants
xlShiftUp = -4162
xlMoveAndSize = 1
xlMove = 2
xlFreeFloating = 3

EXCEL_ERROR_PREFIXES = (
    "#DIV/0!",
    "#REF!",
    "#VALUE!",
    "#N/A",
    "#NAME?",
    "#NUM!",
    "#NULL!",
)

DISPLAY_COLUMNS = ["Chủng loại", "Mã hàng", "Khách hàng", "Link", "Status"]
CHECK_COLUMNS = ["Chủng loại", "Mã hàng", "Khách hàng", "Link", "Status", "Link nguồn"]

CUSTOMER_EXCEL_RULES = {
    "CANON": {
        "verify_cells": ("C8", "D8", "E8"),
        "lot_range": (25, 1005, 39),
        "default_qty_col": "J",
        "default_customer_col": "L",
        "err_col": "W",
        "err_range": (7, 32),
        "err_delete_cols": ("P", "AX"),  # Bảo toàn tuyệt đối bảng phụ AY26:BA38
        "part_delete_cols": ("A", "M"),
        "order_cells": ("P1",),
        "summary_hdr_row": 5,
        "right_shape_min_col": 16,  # Cột P (bảo vệ Line 13/24 ở cột N)
        "success_status": "Hoàn thành chỉnh sửa dữ liệu (CANON)",
    },
    "HP": {
        "verify_cells": ("C14", "D14", "E14"),
        "lot_range": (31, 3931, 39),
        "default_qty_col": "K",
        "default_customer_col": "N",
        "err_col": "AE",
        "err_range": (13, 38),
        "err_delete_cols": ("U", "BZ"),  # Tự động kiểm tra thêm dòng 11 (R11..V11)
        "part_delete_cols": ("A", "T"),
        "order_cells": ("U3", "P3"),
        "summary_hdr_row": 11,
        "right_shape_min_col": 21,  # Cột U
        "success_status": "Hoàn thành chỉnh sửa dữ liệu (HP)",
    },
    "DENSO": {
        "verify_cells": ("C8", "D8", "E8"),
        "lot_range": (24, 593, 19),
        "default_qty_col": "J",
        "default_customer_col": "L",
        "err_col": "AC",
        "err_range": (7, 32),
        "err_delete_cols": ("N", "AD"),
        "part_delete_cols": ("A", "L"),
        "order_cells": ("N1",),
        "summary_hdr_row": 5,
        "right_shape_min_col": 14,  # Cột N (bảo vệ Line 13 ở cột M)
        "success_status": "Hoàn thành chỉnh sửa dữ liệu (DENSO)",
    },
}


def _get_check_dir() -> Path:
    d = get_datasetc_dir("dataMontlydata", "Check")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get_check_csv_path() -> Path:
    return _get_check_dir() / "DataMontlyCheck.csv"


def _get_data_csv_path() -> Path:
    d = get_datasetc_dir("dataMontlydata")
    d.mkdir(parents=True, exist_ok=True)
    return d / "dataMontly.csv"


def _col_idx_to_letter(col_idx: int) -> str:
    """Chuyển chỉ số cột 1-based sang chữ cái Excel (1 -> A, 27 -> AA)."""
    letters = []
    n = int(col_idx)
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def _col_letter_to_idx(letter: str) -> int:
    idx = 0
    for ch in letter.strip().upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx


def _normalize_code_key(text: str) -> str:
    """Chuẩn hóa mã motor / Lot bỏ dấu gạch ngang & khoảng trắng để đối chiếu 1-1 chính xác."""
    return clean_text(text).replace("-", "").replace(" ", "").upper()


def _merge_contiguous_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Gộp các dải dòng liền kề [(31, 69), (70, 108)] -> [(31, 108)] để xóa cực nhanh qua COM."""
    if not ranges:
        return []
    ordered = sorted(ranges, key=lambda x: (x[0], x[1]))
    merged = [ordered[0]]
    for cur_start, cur_end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if cur_start <= prev_end + 1:
            merged[-1] = (prev_start, max(prev_end, cur_end))
        else:
            merged.append((cur_start, cur_end))
    return merged


def _is_excel_error_cell(cell) -> bool:
    """Nhận diện chính xác ô lỗi công thức Excel (#DIV/0!, #REF!...) mà không nhầm với '#####' do cột hẹp."""
    try:
        c_val = cell.Value
    except Exception:
        c_val = None

    # Trong pywin32, lỗi CVErr (#DIV/0!, #REF!, #VALUE!...) trả về mã nguyên âm <= -2146826000
    if isinstance(c_val, int) and c_val <= -2146826000:
        return True

    try:
        c_text = str(cell.Text or "").strip().upper()
    except Exception:
        c_text = ""

    if any(c_text.startswith(prefix) for prefix in EXCEL_ERROR_PREFIXES):
        return True

    try:
        c_formula = str(cell.Formula or "").strip()
    except Exception:
        c_formula = ""

    if c_formula.startswith("=") and (c_val is None or str(c_val).strip() == ""):
        return True

    return False


def _detect_lot_header_cols(ws, row_idx: int, default_qty_col: str, default_cust_col: str) -> tuple[str, str]:
    """Dò nhãn 'QTY:' và 'Customer:' trên dòng tiêu đề Lot, kể cả khi ô nhãn được gộp nhiều cột (MergeArea)."""
    qty_col = default_qty_col
    cust_col = default_cust_col
    try:
        row_vals = ws.Range(f"A{row_idx}:Q{row_idx}").Value
        if row_vals and row_vals[0]:
            cells = row_vals[0]
            for c_idx_0, val in enumerate(cells):
                label = clean_text(val).upper().rstrip(":")
                if label in ("QTY", "CUSTOMER"):
                    lbl_cell = ws.Cells(row_idx, c_idx_0 + 1)
                    ma = lbl_cell.MergeArea
                    next_col_1based = int(ma.Column) + int(ma.Columns.Count)
                    if next_col_1based <= len(cells) + 2:
                        resolved_letter = _col_idx_to_letter(next_col_1based)
                        if label == "QTY":
                            qty_col = resolved_letter
                        else:
                            cust_col = resolved_letter
    except Exception as exc:
        logger.debug("Dynamic lot header col scan fallback on row %d: %s", row_idx, exc)
    return qty_col, cust_col


def _detect_summary_start_col(ws, hdr_row: int, default_start_col: str) -> str:
    """Dò cột bắt đầu có tiêu đề 'No' trên bảng tổng hợp (VD: U11 hoặc R11 của HP)."""
    try:
        row_vals = ws.Range(f"N{hdr_row}:W{hdr_row}").Value
        if row_vals and row_vals[0]:
            for offset, val in enumerate(row_vals[0]):
                txt = clean_text(val).upper().rstrip(".")
                if txt == "NO":
                    return _col_idx_to_letter(_col_letter_to_idx("N") + offset)
    except Exception:
        pass
    return default_start_col


def edit_monthly_workbook_with_com(
    app,
    file_path: str | Path,
    ma_hang: str,
    khach_hang: str,
    lots: list[dict],
) -> tuple[str, bool]:
    """
    Chỉnh sửa 1 workbook báo cáo Monthly Data (.xls hoặc .xlsx) trên tiến trình Excel COM dùng chung:
    - Giữ nguyên 100% công thức, định dạng và biểu đồ.
    - Hỗ trợ chuẩn xác tọa độ CANON, HP, DENSO.
    """
    kh_key = clean_text(khach_hang).upper()
    rule = CUSTOMER_EXCEL_RULES.get(kh_key)
    if rule is None:
        return f"Khách hàng chưa hỗ trợ ({kh_key})", False

    abs_path = str(Path(file_path).resolve())
    ensure_writable_file(abs_path)
    expected_norm = _normalize_code_key(ma_hang)

    wb = None
    try:
        try:
            wb = app.Workbooks.Open(
                abs_path,
                UpdateLinks=0,
                ReadOnly=False,
                IgnoreReadOnlyRecommended=True,
                Password="",
                WriteResPassword="",
            )
        except Exception as open_exc:
            err_l = str(open_exc).lower()
            if "password" in err_l or "mật khẩu" in err_l:
                return "File bị khóa mật khẩu Excel", False
            raise

        if bool(getattr(wb, "ReadOnly", False)):
            return "File đang bị khóa hoặc chỉ đọc (Read-Only)", False

        ws = wb.Sheets(1)

        # 1. Kiểm tra Mã hàng trong vùng verify_cells (VD: C14/D14/E14 cho HP, C8/D8 cho CANON/DENSO)
        verified = False
        for addr in rule["verify_cells"]:
            val = clean_text(ws.Range(addr).MergeArea.Cells(1, 1).Value)
            if val and _normalize_code_key(val) == expected_norm:
                verified = True
                break
        if not verified:
            return "File lỗi dữ liệu (Không khớp Mã hàng trong file)", False

        # 2. Lập bảng tra nhanh các Lot từ KJS
        lot_lookup: dict[str, dict] = {}
        for lot_item in lots or ():
            lk = _normalize_code_key(lot_item.get("LOT_NO", ""))
            if lk and lk not in lot_lookup:
                lot_lookup[lk] = lot_item

        # 3. Đọc toàn bộ cột E trong 1 lần gọi COM duy nhất
        lot_start, lot_stop, lot_step = rule["lot_range"]
        used_last_row = int(ws.UsedRange.Row + ws.UsedRange.Rows.Count)
        effective_stop = max(lot_start + lot_step, min(lot_stop, used_last_row + lot_step))

        col_e_matrix = ws.Range(f"E1:E{effective_stop}").Value
        order_no_list: list[str] = []
        found_lot = False
        has_any_lot_in_sheet = False
        part_ranges_to_delete: list[tuple[int, int]] = []
        resolved_cols: tuple[str, str] | None = None

        for start_row in range(lot_start, effective_stop, lot_step):
            raw_e = (
                col_e_matrix[start_row - 1][0]
                if (col_e_matrix and start_row - 1 < len(col_e_matrix))
                else None
            )
            cell_e_str = clean_text(raw_e)
            if not cell_e_str:
                part_ranges_to_delete.append((start_row, start_row + lot_step - 1))
                continue

            has_any_lot_in_sheet = True
            lot_norm = _normalize_code_key(cell_e_str)
            lot_info = lot_lookup.get(lot_norm)
            if lot_info is not None:
                if resolved_cols is None:
                    resolved_cols = _detect_lot_header_cols(
                        ws,
                        start_row,
                        rule["default_qty_col"],
                        rule["default_customer_col"],
                    )
                qty_col, cust_col = resolved_cols

                po_no = clean_text(lot_info.get("PRODUCTION_ORDER_NO", ""))
                qty_raw = clean_text(lot_info.get("ACCEPT_QTY", ""))
                cust_raw = clean_text(lot_info.get("CUSTOMER", ""))

                ws.Range(f"H{start_row}").MergeArea.Cells(1, 1).Value = po_no

                qty_cell = ws.Range(f"{qty_col}{start_row}").MergeArea.Cells(1, 1)
                if qty_raw.isdigit():
                    qty_cell.Value = int(qty_raw)
                else:
                    try:
                        qty_cell.Value = float(qty_raw) if qty_raw else ""
                    except ValueError:
                        qty_cell.Value = qty_raw

                cust_cell = ws.Range(f"{cust_col}{start_row}").MergeArea.Cells(1, 1)
                if cust_raw.startswith("0"):
                    cust_cell.NumberFormat = "@"
                cust_cell.Value = cust_raw

                if po_no and po_no not in order_no_list:
                    order_no_list.append(po_no)
                found_lot = True

        if not has_any_lot_in_sheet:
            return "Dữ liệu bị trống", False

        # 4. Khóa tạm thời Placement của toàn bộ Shapes (duyệt ws.Shapes đúng 1 lần!)
        err_c1_default, err_c2 = rule["err_delete_cols"]
        err_c1 = _detect_summary_start_col(ws, rule["summary_hdr_row"], err_c1_default)
        right_col_min = min(rule["right_shape_min_col"], _col_letter_to_idx(err_c1))

        shape_records = []
        try:
            shape_count = ws.Shapes.Count
        except Exception:
            shape_count = 0

        for s_idx in range(1, shape_count + 1):
            try:
                sh = ws.Shapes.Item(s_idx)
                orig_pl = sh.Placement
                col_num = int(sh.TopLeftCell.Column)
                is_right = col_num >= right_col_min
                sh.Placement = xlFreeFloating
                shape_records.append((sh, orig_pl, is_right))
            except Exception:
                continue

        # 5. Xóa các khối Lot trống bên trái TRƯỚC để mọi dòng tổng hợp trỏ vào Lot trống lập tức lộ rõ #REF!
        part_c1, part_c2 = rule["part_delete_cols"]
        part_blocks = _merge_contiguous_ranges(part_ranges_to_delete)
        for p_start, p_end in reversed(part_blocks):
            ws.Range(f"{part_c1}{p_start}:{part_c2}{p_end}").Delete(xlShiftUp)

        try:
            ws.Calculate()
        except Exception:
            pass

        # 6. Quét và xóa gọn các dòng lỗi (#DIV/0!, #REF!, công thức rỗng) trên bảng tổng hợp bên phải
        rows_to_delete: list[int] = []
        err_col = rule["err_col"]
        err_start, err_stop = rule["err_range"]
        for row_idx in range(err_start, err_stop):
            if _is_excel_error_cell(ws.Range(f"{err_col}{row_idx}")) or _is_excel_error_cell(
                ws.Range(f"{err_c1}{row_idx}")
            ):
                rows_to_delete.append(row_idx)

        total_deleted_height = 0.0
        for row_idx in sorted(set(rows_to_delete)):
            try:
                total_deleted_height += float(ws.Rows(row_idx).RowHeight)
            except Exception:
                pass

        err_blocks = _merge_contiguous_ranges([(r, r) for r in sorted(set(rows_to_delete))])
        for r_start, r_end in reversed(err_blocks):
            ws.Range(f"{err_c1}{r_start}:{err_c2}{r_end}").Delete(xlShiftUp)

        # 7. Dịch chuyển chính xác các biểu đồ bên phải lên đúng tổng chiều cao dòng đã xóa
        if total_deleted_height > 0:
            for sh, _, is_right in shape_records:
                if is_right:
                    try:
                        sh.Top = max(0.0, float(sh.Top) - total_deleted_height)
                    except Exception:
                        pass

        for sh, orig_pl, _ in shape_records:
            try:
                sh.Placement = orig_pl
            except Exception:
                pass

        # 6. Ghi ORDER No an toàn qua MergeArea.Cells(1, 1)
        if order_no_list:
            primary_addr = rule["order_cells"][0]
            for addr in rule["order_cells"]:
                target_cell = ws.Range(addr).MergeArea.Cells(1, 1)
                existing_txt = clean_text(target_cell.Value)
                if addr == primary_addr or existing_txt.upper().startswith("ORDER"):
                    sep = "; " if ";" in existing_txt else ", "
                    target_cell.Value = f"ORDER No: {sep.join(order_no_list)}"

        wb.Save()
        if found_lot:
            return rule["success_status"], True
        return "Không tìm thấy Lot khớp KJS trong file", False
    finally:
        if wb is not None:
            try:
                wb.Close(SaveChanges=False)
            except Exception as exc:
                logger.debug("Error closing workbook %s: %s", abs_path, exc)


def _edit_xls_for_customer(file_path, ma_hang, khach_hang, lots) -> tuple[str, bool]:
    """Hàm độc lập: mở 1 tiến trình Excel COM ẩn, chỉnh sửa file (.xls/.xlsx) và đóng sạch."""
    app = None
    try:
        app = win32.DispatchEx("Excel.Application")
        app.Visible = False
        app.DisplayAlerts = False
        app.ScreenUpdating = False
        return edit_monthly_workbook_with_com(app, file_path, ma_hang, khach_hang, lots)
    finally:
        if app is not None:
            try:
                app.Quit()
            except Exception as exc:
                logger.debug("Error quitting Excel COM app: %s", exc)


def open_config_monthly_window(root):
    from ult.SendEmail.File.Data.file_data import open_data_window  # noqa: F401
    from ult.FileMontlyData.File.file_data_montlydata import open_data_montly_window
    from ult.SendEmail.Guidle.config import (
        load_monthly_config,
        save_monthly_config,
        show_config_window,
    )

    window = tk.Toplevel(root)
    window.title("Config Monthly Data")
    window.geometry("860x390")
    window.minsize(740, 360)
    window.configure(bg=BG_COLOR)

    config = load_monthly_config()

    card = create_card_frame(window, padx=20, pady=16)
    card.pack(fill="both", expand=True, padx=14, pady=(14, 8))
    card.columnconfigure(1, weight=1)

    tk.Label(
        card,
        text="Thiết Lập Đường Dẫn Báo Cáo Monthly Data",
        font=(FONT_FAMILY, 12, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))

    # Thư mục tạm
    tk.Label(card, text="Thư mục làm việc tạm:", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=1, column=0, sticky="w", pady=8
    )
    entry_tempt = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_tempt.grid(row=1, column=1, sticky="ew", padx=10, pady=8, ipady=3)
    entry_tempt.insert(0, config.get("tempt_path", ""))

    def _pick_folder(entry_w, title_txt):
        cur = entry_w.get().strip()
        folder = filedialog.askdirectory(
            title=title_txt,
            initialdir=cur if cur and os.path.isdir(cur) else None,
            parent=window,
        )
        if folder:
            entry_w.delete(0, tk.END)
            entry_w.insert(0, folder)

    create_modern_button(
        card,
        "Chọn thư mục",
        lambda: _pick_folder(entry_tempt, "Chọn thư mục làm việc tạm"),
        variant="primary",
        padx=12,
        pady=5,
    ).grid(row=1, column=2, sticky="ew", pady=8)

    # Thư mục gốc trên Server
    tk.Label(card, text="Thư mục File gốc (Server):", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=2, column=0, sticky="w", pady=8
    )
    entry_origin = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_origin.grid(row=2, column=1, sticky="ew", padx=10, pady=8, ipady=3)
    entry_origin.insert(0, config.get("origin_path", ""))
    create_modern_button(
        card,
        "Chọn thư mục",
        lambda: _pick_folder(entry_origin, "Chọn thư mục chứa các mã hàng gốc"),
        variant="primary",
        padx=12,
        pady=5,
    ).grid(row=2, column=2, sticky="ew", pady=8)

    # File Excel Danh mục Monthly
    tk.Label(card, text="File Excel Danh mục gốc:", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=3, column=0, sticky="w", pady=8
    )
    entry_excel = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_excel.grid(row=3, column=1, sticky="ew", padx=10, pady=8, ipady=3)
    entry_excel.insert(0, config.get("excel_path", ""))

    def _pick_excel():
        fp = filedialog.askopenfilename(
            title="Chọn file Excel danh mục Monthly Data",
            filetypes=EXCEL_CSV_FILETYPES,
            parent=window,
        )
        if fp:
            entry_excel.delete(0, tk.END)
            entry_excel.insert(0, fp)

    create_modern_button(
        card,
        "Chọn File Excel",
        _pick_excel,
        variant="primary",
        padx=12,
        pady=5,
    ).grid(row=3, column=2, sticky="ew", pady=8)

    action_bar = tk.Frame(window, bg=BG_COLOR)
    action_bar.pack(fill="x", padx=14, pady=(4, 14))

    def _save():
        current_cfg = load_monthly_config()
        current_cfg["tempt_path"] = clean_path_str(entry_tempt.get())
        current_cfg["origin_path"] = clean_path_str(entry_origin.get())
        current_cfg["excel_path"] = clean_path_str(entry_excel.get())
        save_monthly_config(current_cfg)
        messagebox.showinfo("Thành công", "Đã lưu cấu hình Monthly Data!", parent=window)

    def _go_back():
        window.destroy()
        show_config_window(root)

    create_modern_button(
        action_bar,
        "📑 Quản lý Danh mục Monthly Data",
        lambda: open_data_montly_window(window),
        variant="purple",
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT, padx=(0, 6))

    create_modern_button(
        action_bar,
        "📥 Xuất Excel Mẫu Monthly",
        lambda: export_excel_template(window, "monthly_data"),
        variant="teal",
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT, padx=6)

    create_modern_button(
        action_bar,
        "Quay lại",
        _go_back,
        variant="neutral",
        padx=16,
        pady=7,
    ).pack(side=tk.RIGHT, padx=(6, 0))

    create_modern_button(
        action_bar,
        "✓ Lưu Cấu Hình",
        _save,
        variant="success",
        padx=18,
        pady=7,
    ).pack(side=tk.RIGHT, padx=6)

    make_modal(window, root)
    center_window(window, root)
    bind_dialog_keys(window, on_cancel=_go_back)
    entry_tempt.focus_set()


def update_check_data(preserve_existing: bool = True) -> pd.DataFrame:
    """
    Đồng bộ DataMontlyCheck.csv từ dataMontly.csv:
    - Khi preserve_existing=True (mặc định cho nút '🔄 Update Danh Mục'): gộp theo (Mã hàng, Khách hàng)
      để GIỮ NGUYÊN Link, Status, Link nguồn của các mã đã chạy xong; thêm mã mới và gỡ mã đã xóa.
    """
    check_csv = _get_check_csv_path()
    data_csv = _get_data_csv_path()

    existing_map: dict[tuple[str, str], dict[str, str]] = {}
    existing_keys: set[tuple[str, str]] = set()
    if preserve_existing and check_csv.is_file():
        try:
            old_df = read_csv_with_fallback(check_csv, dtype=str, keep_default_na=False).fillna("")
            for _, old_r in old_df.iterrows():
                mk = (
                    clean_text(old_r.get("Mã hàng", "")).upper(),
                    clean_text(old_r.get("Khách hàng", "")).upper(),
                )
                if mk[0] or mk[1]:
                    existing_keys.add(mk)
                    if mk not in existing_map:
                        existing_map[mk] = {
                            "Link": clean_text(old_r.get("Link", "")),
                            "Status": clean_text(old_r.get("Status", "")),
                            "Link nguồn": clean_text(old_r.get("Link nguồn", "")),
                        }
        except Exception as exc:
            logger.warning("Could not read existing DataMontlyCheck.csv for merge: %s", exc)

    if data_csv.exists():
        df = read_csv_with_fallback(data_csv, dtype=str, keep_default_na=False).fillna("")
        for col in CHECK_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df = df[CHECK_COLUMNS].copy()
        for col in ("Chủng loại", "Mã hàng", "Khách hàng"):
            df[col] = df[col].map(lambda v: clean_text(v).upper())
        df = df[(df["Mã hàng"] != "") | (df["Khách hàng"] != "")]
        df = df.drop_duplicates(subset=["Mã hàng", "Khách hàng"], keep="last").reset_index(drop=True)
    else:
        df = pd.DataFrame(columns=CHECK_COLUMNS)

    preserved_count = 0
    new_keys: set[tuple[str, str]] = set()
    for idx, row in df.iterrows():
        mk = (row["Mã hàng"], row["Khách hàng"])
        new_keys.add(mk)
        prev_info = existing_map.get(mk)
        if prev_info:
            df.at[idx, "Link"] = prev_info.get("Link", "")
            df.at[idx, "Status"] = prev_info.get("Status", "")
            df.at[idx, "Link nguồn"] = prev_info.get("Link nguồn", "")
            if prev_info.get("Status") or prev_info.get("Link"):
                preserved_count += 1
        else:
            df.at[idx, "Link"] = ""
            df.at[idx, "Status"] = ""
            df.at[idx, "Link nguồn"] = ""

    df.attrs["sync_stats"] = {
        "preserved": preserved_count,
        "added": len(new_keys - existing_keys) if existing_keys else len(new_keys),
        "removed": len(existing_keys - new_keys) if existing_keys else 0,
    }
    df.to_csv(check_csv, index=False, encoding="utf-8-sig")
    return df


def load_check_data() -> pd.DataFrame:
    check_csv = _get_check_csv_path()
    if not check_csv.exists():
        return update_check_data()
    try:
        df = read_csv_with_fallback(check_csv, dtype=str, keep_default_na=False).fillna("")
        for col in CHECK_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df = df[CHECK_COLUMNS].copy()
        if df.empty and _get_data_csv_path().exists():
            return update_check_data()
        return df
    except Exception as exc:
        logger.warning("Failed to load check data %s: %s", check_csv, exc)
        return pd.DataFrame(columns=CHECK_COLUMNS)


def save_check_data(df: pd.DataFrame) -> None:
    check_csv = _get_check_csv_path()
    out = df.copy()
    for col in CHECK_COLUMNS:
        if col not in out.columns:
            out[col] = ""
    out[CHECK_COLUMNS].to_csv(check_csv, index=False, encoding="utf-8-sig")


def match_monthly_kjs(
    kjs_df: pd.DataFrame,
    df_check: pd.DataFrame,
    pipeline: dict | None = None,
    date_from=None,
    date_to=None,
    progress: TaskProgress | None = None,
    selected_indices: list[int] | None = None,
) -> dict:
    """
    Đối chiếu dữ liệu KJS với danh mục Monthly: chạy luồng 'monthly' (Ánh xạ cột → Chuẩn hóa →
    Lọc ngày [mặc định TẮT] → Chỉ giữ PRODUCTION_ORDER_NO độ dài > 6) rồi ghép theo Mã hàng như cũ.
    Hỗ trợ chỉ đối chiếu riêng cho `selected_indices` nếu được truyền vào.
    Trả về {"df_check", "filter_rows", "json_dict", "found_count", "processed_count", "stats"}.
    """
    pipe = pipeline or get_pipeline("monthly")
    try:
        kjs_work, stats = run_pipeline_lane(pipe, "KJS", kjs_df, date_from, date_to)
    except PipelineError as exc:
        raise ValueError(str(exc)) from exc
    kjs_work = kjs_work.copy()
    kjs_work["_NORM_ITEM"] = kjs_work["ITEM"].map(_normalize_code_key)

    df_check = df_check.copy()
    if selected_indices is not None:
        sel_set = set(selected_indices)
        work_rows = df_check.loc[[i for i in df_check.index if i in sel_set]]
    else:
        work_rows = df_check

    total = max(1, len(work_rows))
    found_count = 0
    filter_rows: list[dict] = []
    json_dict: dict[str, list[dict]] = {}
    populated_norm_keys: set[str] = set()

    for step_i, (idx, row) in enumerate(work_rows.iterrows(), start=1):
        if progress is not None:
            progress.raise_if_cancelled()
        ma_hang = clean_text(row.get("Mã hàng", "")).upper()
        khach_hang = clean_text(row.get("Khách hàng", "")).upper()
        if progress is not None:
            progress.update(step_i, total, f"[{step_i}/{total}] Đối chiếu KJS cho {ma_hang}...")

        parts = ma_hang.split("-")
        chung_loai = (parts[0] + parts[1]) if len(parts) >= 2 else ma_hang
        chung_loai_mini = parts[1] if len(parts) >= 2 else ""
        ten_ma_hang_mini = parts[2] if len(parts) >= 3 else ""

        norm_mh = _normalize_code_key(ma_hang)
        matched = kjs_work[kjs_work["_NORM_ITEM"] == norm_mh]
        if matched.empty and ten_ma_hang_mini:
            matched = kjs_work[kjs_work["_NORM_ITEM"].str.endswith(ten_ma_hang_mini.upper(), na=False)]

        if not matched.empty:
            df_check.at[idx, "Status"] = "Xác nhận có dữ liệu KJS"
            found_count += 1
            record_json = norm_mh not in populated_norm_keys
            if record_json:
                populated_norm_keys.add(norm_mh)
            for _, kjs_row in matched.iterrows():
                row_dict = {k: v for k, v in kjs_row.to_dict().items() if k != "_NORM_ITEM"}
                if record_json:
                    filter_rows.append(row_dict)
                    item_info = {
                        "ChungLoai": chung_loai,
                        "ChungloaiMini": chung_loai_mini,
                        "TenmahangMini": ten_ma_hang_mini,
                        "KhachHang": khach_hang,
                        "LOT_NO": clean_text(kjs_row.get("LOT_NO", "")),
                        "CUSTOMER": clean_text(kjs_row.get("CUSTOMER", "")),
                        "ACCEPT_QTY": clean_text(kjs_row.get("ACCEPT_QTY", "")),
                        "PRODUCTION_ORDER_NO": clean_text(kjs_row.get("PRODUCTION_ORDER_NO", "")),
                    }
                    json_dict.setdefault(norm_mh, []).append(item_info)
        else:
            df_check.at[idx, "Status"] = "Không có dữ liệu trong KJS"

    return {
        "df_check": df_check,
        "filter_rows": filter_rows,
        "json_dict": json_dict,
        "found_count": found_count,
        "processed_count": len(work_rows),
        "stats": stats,
    }


def open_gui_monthly_data(root, parent_window=None):
    from ult.FileMontlyData.File.file_data_montlydata import open_data_montly_window
    from ult.SendEmail.Guidle.config import load_monthly_config, save_monthly_config

    window = tk.Toplevel(root)
    window.title("Gửi Monthly Data (CANON • HP • DENSO)")
    window.geometry("1260x700")
    window.minsize(960, 500)
    window.configure(bg=BG_COLOR)
    try:
        window.state("zoomed")
    except tk.TclError:
        pass

    if parent_window is not None:
        parent_window.withdraw()

    def on_close():
        try:
            window.grab_release()
        except tk.TclError:
            pass
        try:
            if window.winfo_exists():
                window.destroy()
        except tk.TclError:
            pass
        target = parent_window if parent_window is not None else root
        if target is not None:
            try:
                if target.winfo_exists():
                    if parent_window is not None:
                        target.deiconify()
                    target.lift()
                    target.focus_set()
            except tk.TclError:
                pass

    make_modal(window, parent_window or root)
    center_window(window, parent_window or root)
    window.protocol("WM_DELETE_WINDOW", on_close)

    # --- Top Navigation Banner ---
    nav_bar = tk.Frame(window, bg=HEADER_BG, padx=18, pady=10)
    nav_bar.pack(fill="x")

    create_modern_button(
        nav_bar,
        "← Trang chủ",
        on_close,
        variant="danger",
        font_size=10,
        padx=14,
        pady=5,
    ).pack(side=tk.LEFT)

    tk.Label(
        nav_bar,
        text="XỬ LÝ BÁO CÁO MONTHLY DATA TỰ ĐỘNG (.xls & .xlsx)",
        font=(FONT_FAMILY, 13, "bold"),
        bg=HEADER_BG,
        fg=HEADER_FG,
    ).pack(side=tk.LEFT, padx=16)

    def _open_temp_month_folder():
        cfg = load_monthly_config()
        m = month_cb.get()
        y = year_cb.get()
        base = Path(cfg.get("tempt_path", "")) / y / m
        target = base if base.exists() else Path(cfg.get("tempt_path", ""))
        if target and str(target) != "." and target.exists():
            os.startfile(str(target))
        else:
            messagebox.showinfo("Thông báo", f"Thư mục tạm chưa tồn tại:\n{base}", parent=window)

    create_modern_button(
        nav_bar,
        "📑 Danh mục Monthly Data",
        lambda: open_data_montly_window(window),
        variant="purple",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.RIGHT, padx=(6, 0))

    create_modern_button(
        nav_bar,
        "📂 Mở Thư Mục Tạm Tháng Này",
        _open_temp_month_folder,
        variant="neutral",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.RIGHT, padx=6)

    # --- Source KJS & Month/Year Card (Inline Comboboxes!) ---
    cfg_mon = load_monthly_config()
    top_card = create_card_frame(window, padx=14, pady=10)
    top_card.pack(fill="x", padx=14, pady=(10, 6))

    row_src = tk.Frame(top_card, bg=CARD_BG)
    row_src.pack(fill="x")

    tk.Label(
        row_src,
        text="File nguồn KJS:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(side=tk.LEFT, padx=(0, 8))

    entry_kjs = tk.Entry(row_src, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_kjs.pack(side=tk.LEFT, fill="x", expand=True, padx=(0, 8), ipady=3)
    remembered_kjs = cfg_mon.get("last_kjs_path", "")
    if remembered_kjs and os.path.isfile(remembered_kjs):
        entry_kjs.insert(0, remembered_kjs)

    kjs_badge_var = tk.StringVar(
        value="✓ Đã nhớ file gần nhất" if entry_kjs.get().strip() else "Chưa chọn file"
    )
    tk.Label(
        row_src,
        textvariable=kjs_badge_var,
        font=(FONT_FAMILY, 9, "bold"),
        bg=CARD_BG,
        fg="#15803d",
    ).pack(side=tk.LEFT, padx=(0, 8))

    def select_kjs_file():
        cur = entry_kjs.get().strip()
        init_dir = os.path.dirname(cur) if cur and os.path.exists(cur) else None
        path = filedialog.askopenfilename(
            title="Chọn file dữ liệu nguồn KJS (.xlsx/.xls/.csv/.txt)",
            initialdir=init_dir,
            filetypes=EXCEL_CSV_FILETYPES,
            parent=window,
        )
        if path:
            entry_kjs.delete(0, tk.END)
            entry_kjs.insert(0, path)
            c = load_monthly_config()
            c["last_kjs_path"] = path
            save_monthly_config(c)
            kjs_badge_var.set(f"✓ Đã chọn ({os.path.getsize(path) / 1024:,.0f} KB)")

    create_modern_button(
        row_src,
        "Chọn File KJS",
        select_kjs_file,
        variant="primary",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.LEFT, padx=(0, 6))

    create_modern_button(
        row_src,
        "📥 Xuất Mẫu KJS",
        lambda: export_excel_template(window, "kjs_sample"),
        variant="teal",
        font_size=9,
        padx=10,
        pady=5,
    ).pack(side=tk.LEFT, padx=(0, 18))

    # Inline Tháng / Năm Comboboxes
    now = datetime.datetime.now()
    tk.Label(
        row_src,
        text="Tháng / Năm:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(side=tk.LEFT, padx=(0, 6))

    month_cb = ttk.Combobox(
        row_src,
        values=[f"{i:02d}" for i in range(1, 13)],
        width=5,
        state="readonly",
    )
    month_cb.set(stateMontly.MonthSelect or now.strftime("%m"))
    month_cb.pack(side=tk.LEFT, padx=(0, 6))

    year_cb = ttk.Combobox(
        row_src,
        values=[str(y) for y in range(now.year - 4, now.year + 4)],
        width=7,
        state="readonly",
    )
    year_cb.set(stateMontly.YearsSelect or str(now.year))
    year_cb.pack(side=tk.LEFT)

    def _sync_period_selection(_evt=None):
        stateMontly.MonthSelect = month_cb.get()
        stateMontly.YearsSelect = year_cb.get()

    month_cb.bind("<<ComboboxSelected>>", _sync_period_selection)
    year_cb.bind("<<ComboboxSelected>>", _sync_period_selection)
    _sync_period_selection()

    # --- Quick Search Bar (Ctrl+F) ---
    full_df = load_check_data()
    filters: dict[str, str] = {}
    search_state = {"query": ""}
    count_var = tk.StringVar(value="")
    ctrl_ref: dict[str, CheckboxTreeviewController | None] = {"ctrl": None}

    def _get_filtered_check_df() -> pd.DataFrame:
        return apply_column_filters(full_df, filters, query=search_state["query"])

    def _on_search(q: str):
        search_state["query"] = q
        refresh_check_tree()

    def export_monthly_status():
        filt_df = _get_filtered_check_df()
        sel_df = (
            ctrl_ref["ctrl"].get_selected_dataframe(full_df[DISPLAY_COLUMNS], filt_df[DISPLAY_COLUMNS])
            if ctrl_ref["ctrl"] is not None and not full_df.empty
            else None
        )
        export_table_status_dialog(
            window,
            title="Xuất Bảng Trạng Thái Monthly Data",
            df_all=full_df[DISPLAY_COLUMNS] if not full_df.empty else pd.DataFrame(columns=DISPLAY_COLUMNS),
            df_filtered=filt_df[DISPLAY_COLUMNS] if not filt_df.empty else pd.DataFrame(columns=DISPLAY_COLUMNS),
            df_selected=sel_df,
            default_prefix="Trang_Thai_Monthly_Data",
            sheet_name="Monthly_Data",
        )

    search_bar, search_var, _ = attach_quick_search_bar(
        window,
        on_search=_on_search,
        count_var=count_var,
        bind_window=window,
        placeholder="Tích ☑ để chạy riêng / xóa tạm / xuất nhanh • Chuột phải mở menu • Nhấp đúp mở Excel tạm",
        on_select_visible=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].select_all_visible(),
        on_clear_selection=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].clear_all(),
        extra_right_buttons=[("📤 Xuất trạng thái", export_monthly_status, "teal")],
    )
    search_bar.pack(fill="x", padx=14, pady=(0, 6))

    # --- Treeview Card ---
    table_card = create_card_frame(window, padx=8, pady=8)
    table_card.pack(pady=(0, 6), padx=14, fill="both", expand=True)

    col_widths = {
        "Chủng loại": 110,
        "Mã hàng": 170,
        "Khách hàng": 115,
        "Link": 430,
        "Status": 230,
    }

    tree = ttk.Treeview(table_card, columns=DISPLAY_COLUMNS, show="headings", height=10)
    tree_ctrl = CheckboxTreeviewController(
        tree,
        DISPLAY_COLUMNS,
        bind_window=window,
        count_var=count_var,
        on_delete=lambda: remove_selected_check_rows(),
    )
    ctrl_ref["ctrl"] = tree_ctrl

    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col)
        anc = "w" if col in ("Link", "Status") else "center"
        tree.column(col, width=col_widths.get(col, 180), anchor=anc)

    scrollbar_y = ttk.Scrollbar(table_card, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(table_card, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    table_card.rowconfigure(0, weight=1)
    table_card.columnconfigure(0, weight=1)

    def refresh_check_tree():
        tree_ctrl.prune_valid_indices(full_df)
        target_df = _get_filtered_check_df()
        populate_treeview(
            tree,
            target_df,
            columns=DISPLAY_COLUMNS,
            filters=filters,
            use_df_index_iid=True,
            count_var=count_var,
            total_count=len(full_df),
            checkbox_ctrl=tree_ctrl,
        )

    def show_filter(col):
        def _on_apply(val):
            if val:
                filters[col] = val
            else:
                filters.pop(col, None)
            refresh_check_tree()

        open_filter_dialog(window, col, filters.get(col, ""), _on_apply)

    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col, command=lambda c=col: show_filter(c))

    refresh_check_tree()

    def clear_all_filters():
        filters.clear()
        search_var.set("")
        refresh_check_tree()

    def _resolve_scope_indices(action_title: str, only_selected: bool | None = None) -> tuple[bool, list[int] | None]:
        """Trả về (ok_to_proceed, selected_indices_or_None)."""
        eff = tree_ctrl.get_effective_indices(full_df, _get_filtered_check_df())
        n_checked = len(tree_ctrl.checked_ids)
        if only_selected is None and n_checked > 0:
            scope = ask_execution_scope_dialog(window, action_title, len(full_df), len(eff))
            if scope is None:
                return False, None
            only_selected = scope == "selected"
        if only_selected:
            if not eff:
                messagebox.showwarning(
                    "Chưa chọn dòng",
                    "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng trên bảng!",
                    parent=window,
                )
                return False, None
            return True, eff
        return True, None

    def reset_status_data(only_selected: bool | None = None):
        nonlocal full_df
        if full_df.empty:
            return
        ok, sel_indices = _resolve_scope_indices("Đặt lại trạng thái (Reset Status)", only_selected)
        if not ok:
            return
        if sel_indices is not None:
            if not messagebox.askyesno(
                "Xác nhận Reset dòng chọn",
                f"Đặt lại trạng thái và Link tạm về trống cho {len(sel_indices):,} dòng đang chọn?",
                parent=window,
            ):
                return
            for idx in sel_indices:
                if idx in full_df.index:
                    full_df.at[idx, "Status"] = ""
                    full_df.at[idx, "Link"] = ""
                    full_df.at[idx, "Link nguồn"] = ""
        else:
            if not messagebox.askyesno(
                "Xác nhận Reset toàn bộ",
                f"Đặt lại trạng thái và Link tạm về trống cho toàn bộ {len(full_df):,} mã Monthly Data?",
                parent=window,
            ):
                return
            full_df["Status"] = ""
            full_df["Link"] = ""
            full_df["Link nguồn"] = ""
        save_check_data(full_df)
        refresh_check_tree()

    def remove_selected_check_rows():
        nonlocal full_df
        if full_df.empty:
            return
        sel_indices = tree_ctrl.get_effective_indices(full_df, _get_filtered_check_df())
        if not sel_indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng cần bỏ khỏi bảng phiên chạy!",
                parent=window,
            )
            return
        if not messagebox.askyesno(
            "Bỏ dòng khỏi bảng phiên chạy",
            f"Bỏ tạm {len(sel_indices):,} dòng đang chọn khỏi bảng kiểm tra Monthly Data?\n\n"
            "• Dữ liệu gốc trong Danh mục Monthly Data (dataMontly.csv) KHÔNG bị xóa.\n"
            "• Bạn có thể bấm '🔄 Update Danh Mục' bất cứ lúc nào để nạp lại đầy đủ.",
            parent=window,
        ):
            return
        full_df = full_df.drop(index=sel_indices, errors="ignore").reset_index(drop=True)
        tree_ctrl.checked_ids.clear()
        save_check_data(full_df)
        refresh_check_tree()

    def reload_from_catalog():
        nonlocal full_df
        full_df = update_check_data(preserve_existing=True)
        stats = full_df.attrs.get("sync_stats") or {}
        filters.clear()
        search_var.set("")
        tree_ctrl.checked_ids.clear()
        refresh_check_tree()
        messagebox.showinfo(
            "Đã đồng bộ danh mục (Giữ nguyên tiến độ)",
            f"Đã đồng bộ {len(full_df):,} mã hàng từ dataMontly.csv!\n"
            f"• Giữ nguyên trạng thái & Link đã làm: {stats.get('preserved', 0):,} mã\n"
            f"• Thêm mới: {stats.get('added', 0):,} mã  |  Gỡ khỏi danh sách: {stats.get('removed', 0):,} mã",
            parent=window,
        )

    def open_file_from_tree(_event=None):
        idx = tree_ctrl.get_single_focus_index(full_df, _get_filtered_check_df())
        excel_path = ""
        if idx is not None and idx in full_df.index:
            excel_path = clean_text(full_df.at[idx, "Link"])
        else:
            selected = tree.selection()
            if not selected:
                return
            cols = list(tree["columns"])
            values = tree.item(selected[0], "values")
            if "Link" in cols and cols.index("Link") < len(values):
                excel_path = clean_text(values[cols.index("Link")])

        if not excel_path:
            messagebox.showinfo(
                "Chưa có file tạm",
                "Dòng này chưa có đường dẫn file Excel tạm.\n"
                "Vui lòng chạy '1. Xác nhận dữ liệu KJS' và '2. Chỉnh sửa nội dung' trước.",
                parent=window,
            )
            return
        if os.path.exists(excel_path):
            try:
                os.startfile(excel_path)
            except OSError as exc:
                logger.exception("Could not open Excel file %s", excel_path)
                messagebox.showerror("Lỗi", f"Không thể mở file:\n{exc}", parent=window)
        else:
            messagebox.showwarning("Không tìm thấy file", f"File không còn tồn tại:\n{excel_path}", parent=window)

    tree_ctrl.bind_double_click(open_file_from_tree)

    # --- Step 1: Xác nhận dữ liệu KJS ---
    def confirm_data(only_selected: bool | None = None):
        nonlocal full_df
        kjs_path = clean_path_str(entry_kjs.get())
        if not kjs_path or not os.path.isfile(kjs_path):
            messagebox.showwarning("Thiếu file KJS", "Vui lòng chọn file nguồn KJS hợp lệ!", parent=window)
            return

        ok, sel_indices = _resolve_scope_indices("1. Xác nhận dữ liệu KJS", only_selected)
        if not ok:
            return

        c = load_monthly_config()
        c["last_kjs_path"] = kjs_path
        save_monthly_config(c)

        def _worker(progress: TaskProgress):
            progress.update(0, 100, "Đang đọc file dữ liệu nguồn KJS...")
            kjs_df = read_tabular_file(kjs_path)
            try:
                sel_month = datetime.date(int(year_cb.get()), int(month_cb.get()), 1)
            except (TypeError, ValueError):
                sel_month = datetime.date.today().replace(day=1)
            next_month = (sel_month + datetime.timedelta(days=32)).replace(day=1)

            df_check = full_df.copy()
            res = match_monthly_kjs(
                kjs_df,
                df_check,
                date_from=sel_month,
                date_to=next_month - datetime.timedelta(days=1),
                progress=progress,
                selected_indices=sel_indices,
            )
            df_check = res["df_check"]
            filter_rows = res["filter_rows"]
            new_json_dict = res["json_dict"]
            found_count = res["found_count"]

            save_check_data(df_check)
            check_dir = _get_check_dir()
            json_path = check_dir / "DataMontlyFilter.json"
            if sel_indices is not None and json_path.is_file():
                merged_json = load_json_safe(json_path, default={})
                for idx in sel_indices:
                    if idx in df_check.index:
                        nmh = _normalize_code_key(clean_text(df_check.at[idx, "Mã hàng"]).upper())
                        merged_json.pop(nmh, None)
                merged_json.update(new_json_dict)
                final_json = merged_json
            else:
                final_json = new_json_dict

            if filter_rows:
                pd.DataFrame(filter_rows).to_csv(
                    check_dir / "DataMontlyFilter.csv",
                    index=False,
                    encoding="utf-8-sig",
                )
            save_json_safe(json_path, final_json, indent=2)
            return {
                "found_count": found_count,
                "total": res.get("processed_count", len(df_check)),
                "lot_rows": len(filter_rows),
            }

        def _on_done(res, err, cancelled):
            nonlocal full_df
            full_df = load_check_data()
            refresh_check_tree()
            if err is not None:
                messagebox.showerror("Lỗi xác nhận KJS", str(err), parent=window)
                return
            if cancelled or not res:
                return
            messagebox.showinfo(
                "Kết Quả Xác Nhận KJS",
                f"Đã đối chiếu xong {res['total']:,} mã hàng!\n"
                f"• Tìm thấy dữ liệu KJS: {res['found_count']:,} mã hàng ({res['lot_rows']:,} dòng Lot)\n"
                f"• Đã lưu DataMontlyFilter.csv & DataMontlyFilter.json.",
                parent=window,
            )

        run_background_task(
            parent=window,
            title="Đang đối chiếu dữ liệu KJS theo danh mục Monthly Data",
            worker_fn=_worker,
            on_done=_on_done,
        )

    # --- Step 2: Copy bản sạch từ gốc & Chỉnh sửa đồng loạt trên 1 Excel COM ẩn ---
    def edit_content(only_selected: bool | None = None):
        nonlocal full_df
        _sync_period_selection()
        month = stateMontly.MonthSelect or now.strftime("%m")
        year = stateMontly.YearsSelect or str(now.year)

        config = load_monthly_config()
        tempt_dir = clean_text(config.get("tempt_path", ""))
        origin_dir = clean_text(config.get("origin_path", ""))
        if not tempt_dir or not origin_dir:
            messagebox.showerror(
                "Thiếu cấu hình",
                "Vui lòng thiết lập 'Thư mục làm việc tạm' và 'Thư mục File gốc' trong Config Monthly Data trước!",
                parent=window,
            )
            return

        filter_json_path = _get_check_dir() / "DataMontlyFilter.json"
        if not filter_json_path.is_file():
            messagebox.showwarning(
                "Chưa xác nhận KJS",
                "Chưa có dữ liệu đối chiếu KJS. Vui lòng bấm '1. Xác nhận dữ liệu KJS' trước!",
                parent=window,
            )
            return

        ok, sel_indices = _resolve_scope_indices("2. Chỉnh sửa nội dung Excel", only_selected)
        if not ok:
            return
        sel_set = set(sel_indices) if sel_indices is not None else None

        def _worker(progress: TaskProgress):
            filter_data = load_json_safe(filter_json_path, default={})
            df_check = full_df.copy()

            eligible_indices = [
                idx
                for idx, row in df_check.iterrows()
                if (sel_set is None or idx in sel_set)
                and clean_text(row.get("Status", ""))
                in (
                    "Xác nhận có dữ liệu KJS",
                    "Hoàn thành chỉnh sửa dữ liệu",
                    "Hoàn thành chỉnh sửa dữ liệu (CANON)",
                    "Hoàn thành chỉnh sửa dữ liệu (HP)",
                    "Hoàn thành chỉnh sửa dữ liệu (DENSO)",
                )
            ]
            if not eligible_indices:
                raise ValueError(
                    "Không có mã hàng nào trong phạm vi đã chọn ở trạng thái 'Xác nhận có dữ liệu KJS' để chỉnh sửa!"
                )

            total_items = len(eligible_indices)
            copied_count = 0
            completed_files = 0
            empty_files = 0
            error_files = 0

            app = None
            try:
                progress.update(0, total_items, "Đang khởi tạo tiến trình Microsoft Excel ẩn...")
                app = win32.DispatchEx("Excel.Application")
                app.Visible = False
                app.DisplayAlerts = False
                app.ScreenUpdating = False

                for step_i, idx in enumerate(eligible_indices, start=1):
                    progress.raise_if_cancelled()
                    row = df_check.loc[idx]
                    ma_hang = clean_text(row.get("Mã hàng", "")).upper()
                    khach_hang = clean_text(row.get("Khách hàng", "")).upper()
                    parts = ma_hang.split("-")
                    if len(parts) < 3:
                        df_check.at[idx, "Status"] = "Lỗi định dạng Mã hàng"
                        error_files += 1
                        continue

                    chungloai_mini = parts[1]
                    tenmahang_mini = parts[2]
                    progress.update(
                        step_i,
                        total_items,
                        f"[{step_i}/{total_items}] Copy sạch & chỉnh sửa {ma_hang} ({khach_hang})...",
                    )

                    src_folder = os.path.join(
                        origin_dir,
                        f"Hang {chungloai_mini}",
                        f"Ma Hang {tenmahang_mini}",
                        year,
                    )
                    if not os.path.isdir(src_folder):
                        df_check.at[idx, "Status"] = "Không tìm thấy thư mục gốc"
                        error_files += 1
                        continue

                    pattern = f"{tenmahang_mini}-{year}.{month}".upper()
                    matched_src_files = [
                        fname
                        for fname in sorted(os.listdir(src_folder))
                        if pattern in fname.upper()
                        and fname.lower().endswith((".xls", ".xlsx"))
                        and not fname.startswith("~$")
                    ]
                    if not matched_src_files:
                        df_check.at[idx, "Status"] = f"Không tìm thấy file {year}.{month}"
                        error_files += 1
                        continue

                    fname = matched_src_files[0]
                    src_file = os.path.join(src_folder, fname)
                    dest_folder = os.path.join(tempt_dir, year, month, khach_hang)
                    os.makedirs(dest_folder, exist_ok=True)
                    dest_file = os.path.join(dest_folder, fname)

                    # Luôn chép đè bản sạch mới nhất từ origin_dir (tự gỡ cờ Read-Only nếu file trên Server chỉ đọc)
                    copy_file_writable(src_file, dest_file)
                    copied_count += 1
                    df_check.at[idx, "Link nguồn"] = src_file
                    df_check.at[idx, "Link"] = dest_file

                    norm_key = _normalize_code_key(ma_hang)
                    lots = filter_data.get(norm_key, [])
                    if not lots:
                        # Fallback tương thích file JSON cũ
                        for fk, flots in filter_data.items():
                            if _normalize_code_key(fk) == norm_key or tenmahang_mini in fk.upper():
                                lots.extend(flots)

                    try:
                        status_msg, ok = edit_monthly_workbook_with_com(
                            app,
                            dest_file,
                            ma_hang,
                            khach_hang,
                            lots,
                        )
                        df_check.at[idx, "Status"] = status_msg
                        if ok:
                            completed_files += 1
                        elif "trống" in status_msg.lower():
                            empty_files += 1
                        else:
                            error_files += 1
                    except Exception as exc:
                        logger.exception("Error editing Monthly Excel %s: %s", dest_file, exc)
                        df_check.at[idx, "Status"] = f"Lỗi xử lý Excel: {exc}"
                        error_files += 1

                    if step_i % 5 == 0:
                        save_check_data(df_check)
            finally:
                save_check_data(df_check)
                if app is not None:
                    try:
                        app.Quit()
                    except Exception as exc:
                        logger.debug("Error quitting batch Excel COM: %s", exc)

            return {
                "total": total_items,
                "copied": copied_count,
                "completed": completed_files,
                "empty": empty_files,
                "errors": error_files,
            }

        def _on_done(res, err, cancelled):
            nonlocal full_df
            full_df = load_check_data()
            refresh_check_tree()
            if err is not None:
                messagebox.showerror("Lỗi chỉnh sửa Monthly Data", str(err), parent=window)
                return
            if cancelled:
                messagebox.showinfo(
                    "Đã dừng tác vụ",
                    "Đã dừng chỉnh sửa theo yêu cầu. Các file hoàn tất trước đó đã được lưu.",
                    parent=window,
                )
                return
            if res:
                messagebox.showinfo(
                    "Hoàn Thành Chỉnh Sửa Báo Cáo",
                    f"Đã xử lý {res['total']:,} mã hàng (Tháng {month}/{year}):\n"
                    f"• Đã chép bản sạch từ gốc: {res['copied']:,} file\n"
                    f"• Chỉnh sửa hoàn tất: {res['completed']:,} file\n"
                    f"• File trống Lot: {res['empty']:,} file\n"
                    f"• Không tìm thấy / Lỗi: {res['errors']:,} file",
                    parent=window,
                )

        run_background_task(
            parent=window,
            title=f"Đang chỉnh sửa báo cáo Excel Monthly Data ({month}/{year})",
            worker_fn=_worker,
            on_done=_on_done,
        )

    # --- Step 3: Nén ZIP (toàn bộ thư mục khách hàng hoặc chỉ các dòng đang chọn) ---
    def nen_file(only_selected: bool | None = None):
        _sync_period_selection()
        month = stateMontly.MonthSelect or now.strftime("%m")
        year = stateMontly.YearsSelect or str(now.year)
        config = load_monthly_config()
        base_dir = Path(config.get("tempt_path", "")) / year / month
        if not base_dir.is_dir():
            messagebox.showwarning("Thiếu thư mục", f"Không tìm thấy thư mục tạm:\n{base_dir}", parent=window)
            return

        ok, sel_indices = _resolve_scope_indices("3. Nén file ZIP báo cáo Monthly Data", only_selected)
        if not ok:
            return

        if sel_indices is not None:
            selected_by_kh: dict[str, list[str]] = {}
            for idx in sel_indices:
                if idx not in full_df.index:
                    continue
                row = full_df.loc[idx]
                link = clean_text(row.get("Link", ""))
                kh = clean_text(row.get("Khách hàng", "")).upper() or "KH"
                if link and os.path.isfile(link) and not os.path.basename(link).startswith("~$"):
                    if link not in selected_by_kh.setdefault(kh, []):
                        selected_by_kh[kh].append(link)
            if not selected_by_kh:
                messagebox.showwarning(
                    "Chưa có file tạm",
                    "Các dòng đang chọn chưa có file Excel tạm hợp lệ để nén!\n"
                    "Hãy chạy '2. Chỉnh sửa nội dung' cho các dòng này trước.",
                    parent=window,
                )
                return

            def _sel_worker(progress: TaskProgress):
                zipped_paths: list[str] = []
                tot = len(selected_by_kh)
                for i, (kh, files) in enumerate(sorted(selected_by_kh.items()), start=1):
                    progress.raise_if_cancelled()
                    zip_name = f"{kh}_{month}_chon.zip"
                    progress.update(i, tot, f"[{i}/{tot}] Đang nén {zip_name} ({len(files)} file)...")
                    zip_path = base_dir / zip_name
                    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                        for fp in sorted(files):
                            zipf.write(fp, os.path.basename(fp))
                    zipped_paths.append(str(zip_path))
                return zipped_paths

            def _sel_done(res, err, cancelled):
                if err is not None:
                    messagebox.showerror("Lỗi nén file", str(err), parent=window)
                    return
                if cancelled or not res:
                    return
                messagebox.showinfo(
                    "Nén ZIP Dòng Chọn Thành Công",
                    f"Đã nén {len(res)} file ZIP cho các dòng đang chọn:\n• " + "\n• ".join(res),
                    parent=window,
                )

            run_background_task(
                parent=window,
                title=f"Đang nén ZIP các dòng Monthly Data đã chọn ({month}/{year})",
                worker_fn=_sel_worker,
                on_done=_sel_done,
            )
            return

        cust_dirs = [
            d
            for d in sorted(base_dir.iterdir(), key=lambda p: p.name.lower())
            if d.is_dir() and any(f.is_file() and not f.name.startswith("~$") for f in d.rglob("*"))
        ]
        if not cust_dirs:
            messagebox.showwarning(
                "Không có dữ liệu",
                f"Không tìm thấy thư mục khách hàng nào có file trong:\n{base_dir}",
                parent=window,
            )
            return

        def _worker(progress: TaskProgress):
            zipped_paths: list[str] = []
            tot = len(cust_dirs)
            for i, cdir in enumerate(cust_dirs, start=1):
                progress.raise_if_cancelled()
                kh = cdir.name
                progress.update(i, tot, f"[{i}/{tot}] Đang nén {kh}_{month}.zip...")
                zip_path = base_dir / f"{kh}_{month}.zip"
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                    for root_str, _, files in os.walk(cdir):
                        for file in sorted(files):
                            if file.startswith("~$"):
                                continue
                            fp = os.path.join(root_str, file)
                            arcname = os.path.relpath(fp, str(cdir))
                            zipf.write(fp, arcname)
                zipped_paths.append(str(zip_path))
            return zipped_paths

        def _on_done(res, err, cancelled):
            if err is not None:
                messagebox.showerror("Lỗi nén file", str(err), parent=window)
                return
            if cancelled or not res:
                return
            messagebox.showinfo(
                "Nén ZIP Thành Công",
                f"Đã nén {len(res)} file ZIP:\n• " + "\n• ".join(res),
                parent=window,
            )

        run_background_task(
            parent=window,
            title=f"Đang nén ZIP báo cáo Monthly Data ({month}/{year})",
            worker_fn=_worker,
            on_done=_on_done,
        )

    # --- Step 4: Di chuyển / Ghi đè về Server gốc (có xác nhận an toàn, hỗ trợ theo dòng chọn!) ---
    def move_files_back_safe(only_selected: bool | None = None):
        ok, sel_indices = _resolve_scope_indices("4. Hoàn trả file về Server gốc", only_selected)
        if not ok:
            return
        sel_set = set(sel_indices) if sel_indices is not None else None

        df_check = full_df.copy()
        pairs: list[tuple[str, str]] = []
        for idx, row in df_check.iterrows():
            if sel_set is not None and idx not in sel_set:
                continue
            link = clean_text(row.get("Link", ""))
            link_src = clean_text(row.get("Link nguồn", ""))
            st = clean_text(row.get("Status", ""))
            if link and link_src and os.path.isfile(link) and st.startswith("Hoàn thành"):
                pairs.append((link, link_src))

        if not pairs:
            messagebox.showwarning(
                "Chưa có file hoàn chỉnh",
                "Không có file nào trong phạm vi đã chọn ở trạng thái 'Hoàn thành chỉnh sửa dữ liệu' để hoàn trả về thư mục gốc!",
                parent=window,
            )
            return

        sample_targets = "\n".join(f"• {os.path.basename(dst)}  ->  {os.path.dirname(dst)}" for _, dst in pairs[:5])
        more_line = f"\n... và {len(pairs) - 5} file khác." if len(pairs) > 5 else ""
        if not messagebox.askyesno(
            "Xác Nhận Ghi Đè Về Thư Mục Gốc (Server)",
            f"Bạn sắp sao chép GHI ĐÈ {len(pairs):,} file Excel đã chỉnh sửa về thư mục gốc trên Server:\n\n"
            f"{sample_targets}{more_line}\n\n"
            f"Bạn đã kiểm tra kỹ nội dung các file tạm và chắc chắn muốn thực hiện?",
            parent=window,
        ):
            return

        def _worker(progress: TaskProgress):
            moved = 0
            errors = []
            tot = len(pairs)
            for i, (src_tmp, dst_orig) in enumerate(pairs, start=1):
                progress.raise_if_cancelled()
                progress.update(i, tot, f"[{i}/{tot}] Hoàn trả {os.path.basename(dst_orig)}...")
                try:
                    os.makedirs(os.path.dirname(dst_orig), exist_ok=True)
                    shutil.copy2(src_tmp, dst_orig)
                    moved += 1
                except Exception as exc:
                    logger.exception("Error copying file back %s -> %s: %s", src_tmp, dst_orig, exc)
                    errors.append(f"{os.path.basename(dst_orig)}: {exc}")
            return {"moved": moved, "errors": errors}

        def _on_done(res, err, cancelled):
            if err is not None:
                messagebox.showerror("Lỗi di chuyển file", str(err), parent=window)
                return
            if cancelled or not res:
                return
            err_detail = (
                f"\nLỗi ({len(res['errors'])}):\n- " + "\n- ".join(res["errors"][:5])
                if res["errors"]
                else ""
            )
            messagebox.showinfo(
                "Kết Quả Hoàn Trả File",
                f"Đã hoàn trả thành công {res['moved']:,} file về thư mục gốc!{err_detail}",
                parent=window,
            )

        run_background_task(
            parent=window,
            title="Đang hoàn trả file báo cáo về thư mục gốc",
            worker_fn=_worker,
            on_done=_on_done,
        )

    def _build_monthly_context_menu(menu: tk.Menu, clicked_idx: int | None):
        eff = tree_ctrl.get_effective_indices(full_df, _get_filtered_check_df())
        n_sel = len(eff)
        if clicked_idx is not None:
            mark_lbl = "☐ Bỏ tích dòng này" if clicked_idx in tree_ctrl.checked_ids else "☑ Tích chọn dòng này"
            menu.add_command(label=mark_lbl, command=lambda i=clicked_idx: tree_ctrl.toggle_row(i))
            menu.add_separator()
        menu.add_command(label="📂 Mở file Excel tạm của dòng này", command=open_file_from_tree)
        menu.add_command(
            label=f"▶ 1. Xác nhận KJS CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: confirm_data(only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"✎ 2. Chỉnh sửa Excel CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: edit_content(only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🗜 3. Nén ZIP CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: nen_file(only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"📤 4. Hoàn trả về Server CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: move_files_back_safe(only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_separator()
        menu.add_command(
            label=f"📤 Xuất bảng trạng thái ({n_sel:,} dòng chọn / toàn bảng)...",
            command=export_monthly_status,
        )
        menu.add_command(
            label=f"↺ Reset Status cho {n_sel:,} dòng đang chọn",
            command=lambda: reset_status_data(only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🗑 Bỏ {n_sel:,} dòng đang chọn khỏi bảng phiên chạy (Delete)",
            command=remove_selected_check_rows,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="☑ Chọn tất cả dòng đang hiển thị (Ctrl+A)", command=tree_ctrl.select_all_visible)
        menu.add_command(label="☐ Bỏ chọn tất cả", command=tree_ctrl.clear_all)

    tree_ctrl.bind_context_menu(_build_monthly_context_menu)

    # --- Bottom Action Bar (pinned before table_card so buttons never clip on 125%-150% DPI screens) ---
    frame_btn = tk.Frame(window, bg=BG_COLOR, padx=14, pady=10)
    frame_btn.pack(side=tk.BOTTOM, fill="x", before=table_card)

    create_modern_button(
        frame_btn,
        "1. Xác nhận dữ liệu KJS",
        lambda: confirm_data(),
        variant="success",
        font_size=10,
        padx=13,
        pady=8,
    ).pack(side=tk.LEFT, padx=(0, 5))

    create_modern_button(
        frame_btn,
        "2. Chỉnh sửa nội dung",
        lambda: edit_content(),
        variant="primary",
        font_size=10,
        padx=13,
        pady=8,
    ).pack(side=tk.LEFT, padx=5)

    create_modern_button(
        frame_btn,
        "3. Nén file ZIP",
        lambda: nen_file(),
        variant="warning",
        font_size=10,
        padx=13,
        pady=8,
    ).pack(side=tk.LEFT, padx=5)

    create_modern_button(
        frame_btn,
        "4. Hoàn trả Server gốc",
        lambda: move_files_back_safe(),
        variant="purple",
        font_size=10,
        padx=13,
        pady=8,
    ).pack(side=tk.LEFT, padx=5)

    create_modern_button(
        frame_btn,
        "Đóng",
        on_close,
        variant="neutral",
        font_size=10,
        padx=15,
        pady=8,
    ).pack(side=tk.RIGHT, padx=(5, 0))

    create_modern_button(
        frame_btn,
        "🔄 Update Danh Mục",
        reload_from_catalog,
        variant="teal",
        font_size=10,
        padx=13,
        pady=8,
    ).pack(side=tk.RIGHT, padx=5)

    create_modern_button(
        frame_btn,
        "Xóa Bộ Lọc",
        clear_all_filters,
        variant="subtle",
        font_size=10,
        padx=11,
        pady=8,
    ).pack(side=tk.RIGHT, padx=5)

    reset_monthly_menu = tk.Menu(window, tearoff=0, font=(FONT_FAMILY, 10))
    reset_monthly_menu.add_command(
        label="🎯 Reset Status CHỈ CÁC DÒNG ĐANG CHỌN",
        command=lambda: reset_status_data(only_selected=True),
    )
    reset_monthly_menu.add_command(
        label="↺ Reset Status TOÀN BỘ danh sách",
        command=lambda: reset_status_data(only_selected=False),
    )
    reset_monthly_menu.add_separator()
    reset_monthly_menu.add_command(
        label="🗑 Bỏ các dòng đang chọn khỏi bảng phiên chạy (Delete)",
        command=remove_selected_check_rows,
    )

    btn_reset_m = create_modern_button(
        frame_btn,
        "Reset / Bỏ dòng ▼",
        variant="danger",
        font_size=10,
        padx=13,
        pady=8,
    )
    btn_reset_m.configure(
        command=lambda: reset_monthly_menu.tk_popup(
            btn_reset_m.winfo_rootx(),
            max(0, btn_reset_m.winfo_rooty() - 88),
        )
    )
    btn_reset_m.pack(side=tk.RIGHT, padx=5)


def move_files_back(parent=None):
    """Tương thích hàm gọi trực tiếp: hoàn trả các file đã hoàn thành về nguồn."""
    df = load_check_data()
    moved_count = 0
    error_count = 0
    for _, row in df.iterrows():
        link = clean_text(row.get("Link", ""))
        link_src = clean_text(row.get("Link nguồn", ""))
        if link and link_src and os.path.exists(link):
            try:
                os.makedirs(os.path.dirname(link_src), exist_ok=True)
                shutil.copy2(link, link_src)
                moved_count += 1
            except Exception as exc:
                logger.exception("Error copying file back %s -> %s: %s", link, link_src, exc)
                error_count += 1
    if parent is not None:
        messagebox.showinfo(
            "Kết quả",
            f"Đã di chuyển {moved_count} file về nguồn.\nLỗi: {error_count}",
            parent=parent,
        )
    return moved_count, error_count
