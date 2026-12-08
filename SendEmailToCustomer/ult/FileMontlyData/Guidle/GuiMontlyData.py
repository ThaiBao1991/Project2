import datetime
import os
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import zipfile

import openpyxl
import pandas as pd
import xlwings as xw

from ult.FileMontlyData.Guidle import stateMontly
from ult.common.io_utils import load_json_safe, read_csv_with_fallback, save_json_safe
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    apply_column_filters,
    bind_dialog_keys,
    center_window,
    make_modal,
    open_excel_converter_dialog,
    open_filter_dialog,
    populate_treeview,
)

logger = get_logger(__name__)

# Excel constants for Placement
xlMoveAndSize = 1         # Move and size with cells
xlMove = 2                # Move but don't size with cells
xlFreeFloating = 3        # Don't move or size with cells

CHECK_DIR = str(get_datasetc_dir("dataMontlydata", "Check"))
CHECK_CSV = str(get_datasetc_dir("dataMontlydata", "Check", "DataMontlyCheck.csv"))
DATA_CSV = str(get_datasetc_dir("dataMontlydata", "dataMontly.csv"))
DISPLAY_COLUMNS = ["Chủng loại", "Mã hàng", "Khách hàng", "Link", "Status"]
CHECK_COLUMNS = ["Chủng loại", "Mã hàng", "Khách hàng", "Link", "Status", "Link nguồn"]

CUSTOMER_XLS_RULES = {
    "CANON": {
        "verify_cell": "C8",
        "lot_range": (25, 1000, 39),
        "qty_col": "J",
        "customer_col": "L",
        "err_col": "W",
        "err_range": (7, 32),
        "err_delete_cols": ("P", "AZ"),
        "part_delete_cols": ("A", "M"),
        "order_cell": "P1",
        "adjust_objects": True,
        "delete_parts_before_restore_objects": False,
        "success_status": "Hoàn thành chỉnh sửa dữ liệu",
    },
    "HP": {
        "verify_cell": "D14",
        "lot_range": (31, 3930, 39),
        "qty_col": "L",
        "customer_col": "N",
        "err_col": "AE",
        "err_range": (13, 32),
        "err_delete_cols": ("R", "AZ"),
        "part_delete_cols": ("A", "T"),
        "order_cell": "X3",
        "adjust_objects": True,
        "delete_parts_before_restore_objects": True,
        "success_status": "Hoàn thành chỉnh sửa dữ liệu (HP)",
    },
    "DENSO": {
        "verify_cell": "C8",
        "lot_range": (24, 593, 19),
        "qty_col": "J",
        "customer_col": "L",
        "err_col": "AC",
        "err_range": (7, 32),
        "err_delete_cols": ("N", "AD"),
        "part_delete_cols": ("A", "L"),
        "order_cell": "N1",
        "adjust_objects": False,
        "delete_parts_before_restore_objects": False,
        "success_status": "Hoàn thành chỉnh sửa dữ liệu (DENSO)",
    },
}


def _ensure_check_dir():
    try:
        os.makedirs(CHECK_DIR, exist_ok=True)
    except OSError as exc:
        logger.warning("Could not create check directory %s: %s", CHECK_DIR, exc)


_ensure_check_dir()


def _iter_ws_objects(ws):
    """Yield all COM objects (Shapes, ChartObjects, OLEObjects) on worksheet ws."""
    collections = []
    try:
        collections.append(ws.api.Shapes)
    except Exception:
        pass
    for getter_name in ("ChartObjects", "OLEObjects"):
        try:
            getter = getattr(ws.api, getter_name, None)
            if callable(getter):
                collections.append(getter())
        except Exception:
            pass

    for col in collections:
        try:
            count = col.Count
        except Exception:
            continue
        for i in range(1, count + 1):
            try:
                yield col.Item(i)
            except Exception:
                continue


def _set_objects_placement(ws, placement):
    """Đổi Placement cho toàn bộ objects trên worksheet ws."""
    for obj in _iter_ws_objects(ws):
        try:
            obj.Placement = placement
        except Exception:
            pass


def _move_all_objects_up(ws, delta_points):
    """Dịch toàn bộ objects trên worksheet ws đi lên delta_points (đơn vị: points)."""
    if not delta_points or delta_points <= 0:
        return
    delta = float(delta_points)
    for obj in _iter_ws_objects(ws):
        try:
            obj.Top = max(0, obj.Top - delta)
        except Exception:
            pass


def _edit_xls_for_customer(file_path, ma_hang, khach_hang, lots):
    """Edit a .xls file using CUSTOMER_XLS_RULES and ensure Excel COM cleanup."""
    rule = CUSTOMER_XLS_RULES.get(khach_hang)
    if rule is None:
        return "Khách hàng không hỗ trợ", False

    app = None
    wb = None
    try:
        app = xw.App(visible=False)
        app.display_alerts = False
        app.screen_updating = False
        wb = app.books.open(file_path)
        ws = wb.sheets[0]

        if ws.range(rule["verify_cell"]).value != ma_hang:
            return "File lỗi dữ liệu", False

        order_no_list = []
        found_lot = False
        part_ranges_to_delete = []
        lot_start, lot_stop, lot_step = rule["lot_range"]

        for start_row in range(lot_start, lot_stop, lot_step):
            cell_e = ws.range(f"E{start_row}").value
            if not cell_e:
                part_ranges_to_delete.append((start_row, start_row + lot_step - 1))
                continue
            lot_no_excel = str(cell_e).replace("-", "")
            lot_info = next(
                (lot for lot in lots if str(lot.get("LOT_NO", "")).replace("-", "") == lot_no_excel),
                None,
            )
            if lot_info:
                po_no = lot_info.get("PRODUCTION_ORDER_NO", "")
                ws.range(f"H{start_row}").value = po_no
                ws.range(f"{rule['qty_col']}{start_row}").value = lot_info.get("ACCEPT_QTY", "")
                ws.range(f"{rule['customer_col']}{start_row}").value = lot_info.get("CUSTOMER", "")
                if po_no and po_no not in order_no_list:
                    order_no_list.append(po_no)
                found_lot = True

        rows_to_delete = []
        err_col = rule["err_col"]
        err_start, err_stop = rule["err_range"]
        for row_idx in range(err_start, err_stop):
            cell = ws.range(f"{err_col}{row_idx}")
            cell_val = cell.value
            cell_formula = cell.formula
            if isinstance(cell_val, str) and cell_val.startswith("#"):
                rows_to_delete.append(row_idx)
            elif cell_val is None and isinstance(cell_formula, str) and cell_formula.startswith("="):
                rows_to_delete.append(row_idx)

        total_deleted_height = 0.0
        if rule["adjust_objects"]:
            _set_objects_placement(ws, xlFreeFloating)
            for row_idx in sorted(set(rows_to_delete)):
                try:
                    total_deleted_height += float(ws.api.Rows(row_idx).RowHeight)
                except Exception:
                    pass
            logger.info(
                "Deleting rows %s (total height=%s) in %s (%s)",
                rows_to_delete,
                total_deleted_height,
                file_path,
                khach_hang,
            )

        err_c1, err_c2 = rule["err_delete_cols"]
        for row_idx in sorted(rows_to_delete, reverse=True):
            ws.range(f"{err_c1}{row_idx}:{err_c2}{row_idx}").delete(shift="up")

        part_c1, part_c2 = rule["part_delete_cols"]
        if rule["adjust_objects"]:
            if rule["delete_parts_before_restore_objects"]:
                for start, end in sorted(part_ranges_to_delete, reverse=True):
                    ws.range(f"{part_c1}{start}:{part_c2}{end}").delete(shift="up")
                _move_all_objects_up(ws, total_deleted_height / 2)
                _set_objects_placement(ws, xlMoveAndSize)
            else:
                _move_all_objects_up(ws, total_deleted_height / 2)
                _set_objects_placement(ws, xlMoveAndSize)
                for start, end in sorted(part_ranges_to_delete, reverse=True):
                    ws.range(f"{part_c1}{start}:{part_c2}{end}").delete(shift="up")
        else:
            for start, end in sorted(part_ranges_to_delete, reverse=True):
                ws.range(f"{part_c1}{start}:{part_c2}{end}").delete(shift="up")

        if order_no_list:
            ws.range(rule["order_cell"]).value = f"ORDER No: {', '.join(order_no_list)}"

        wb.save()
        if found_lot:
            return rule["success_status"], True
        return "File lỗi dữ liệu", False
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception as exc:
                logger.debug("Error closing Excel workbook %s: %s", file_path, exc)
        if app is not None:
            try:
                app.quit()
            except Exception as exc:
                logger.debug("Error quitting Excel COM app: %s", exc)


def open_config_monthly_window(root):
    from ult.SendEmail.Guidle.config import load_monthly_config, save_monthly_config

    window = tk.Toplevel(root)
    window.title("Config Monthly Data")
    window.geometry("900x400")
    window.resizable(False, False)
    window.configure(bg=BG_COLOR)

    config = load_monthly_config()

    # ====== Địa chỉ file nguồn ======
    frame_tempt = tk.Frame(window, bg=BG_COLOR)
    frame_tempt.pack(pady=15, fill="x", padx=30)
    tk.Label(frame_tempt, text="Chọn thư mục tạm:", font=("Helvetica", 12), bg=BG_COLOR, width=18, anchor="w").pack(side=tk.LEFT)
    entry_tempt = tk.Entry(frame_tempt, width=42, font=("Helvetica", 12))
    entry_tempt.pack(side=tk.LEFT, padx=10, fill="x", expand=True)
    entry_tempt.insert(0, config.get("tempt_path", ""))

    def select_tempt_folder():
        folder = filedialog.askdirectory(title="Chọn thư mục tạm", parent=window)
        if folder:
            entry_tempt.delete(0, tk.END)
            entry_tempt.insert(0, folder)

    tk.Button(
        frame_tempt,
        text="Chọn",
        command=select_tempt_folder,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT)

    # ====== Địa chỉ file gốc ======
    frame_origin = tk.Frame(window, bg=BG_COLOR)
    frame_origin.pack(pady=15, fill="x", padx=30)
    tk.Label(frame_origin, text="Địa chỉ file gốc:", font=("Helvetica", 12), bg=BG_COLOR, width=18, anchor="w").pack(side=tk.LEFT)
    entry_origin = tk.Entry(frame_origin, width=42, font=("Helvetica", 12))
    entry_origin.pack(side=tk.LEFT, padx=10, fill="x", expand=True)
    entry_origin.insert(0, config.get("origin_path", ""))

    def select_origin_folder():
        folder = filedialog.askdirectory(title="Chọn thư mục gốc", parent=window)
        if folder:
            entry_origin.delete(0, tk.END)
            entry_origin.insert(0, folder)

    tk.Button(
        frame_origin,
        text="Chọn",
        command=select_origin_folder,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT)

    # ====== File Excel ======
    frame_excel = tk.Frame(window, bg=BG_COLOR)
    frame_excel.pack(pady=15, fill="x", padx=30)
    tk.Label(frame_excel, text="File Excel:", font=("Helvetica", 12), bg=BG_COLOR, width=18, anchor="w").pack(side=tk.LEFT)
    entry_excel = tk.Entry(frame_excel, width=32, font=("Helvetica", 12))
    entry_excel.pack(side=tk.LEFT, padx=10, fill="x", expand=True)
    entry_excel.insert(0, config.get("excel_path", ""))

    def select_excel_file():
        file_path = filedialog.askopenfilename(
            title="Chọn file Excel",
            filetypes=[("Excel files", "*.xlsx *.xls *.xlsm *.csv"), ("All files", "*.*")],
            parent=window,
        )
        if file_path:
            entry_excel.delete(0, tk.END)
            entry_excel.insert(0, file_path)

    tk.Button(
        frame_excel,
        text="Chọn",
        command=select_excel_file,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT)

    def _on_excel_converted(excel_path, output_csv):
        current_cfg = load_monthly_config()
        current_cfg["excel_path"] = excel_path
        current_cfg["excel_csv"] = output_csv
        save_monthly_config(current_cfg)

    def convert_excel_to_csv():
        open_excel_converter_dialog(
            window,
            entry_excel.get().strip(),
            "_monthly_convert",
            _on_excel_converted,
        )

    tk.Button(
        frame_excel,
        text="Convert to CSV",
        command=convert_excel_to_csv,
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT, padx=(8, 0))

    # ====== Nút lưu và đóng ======
    frame_btn = tk.Frame(window, bg=BG_COLOR)
    frame_btn.pack(pady=28)

    def save():
        current_cfg = load_monthly_config()
        current_cfg["tempt_path"] = entry_tempt.get().strip()
        current_cfg["origin_path"] = entry_origin.get().strip()
        current_cfg["excel_path"] = entry_excel.get().strip()
        save_monthly_config(current_cfg)
        messagebox.showinfo("Thành công", "Đã lưu cấu hình Monthly Data!", parent=window)

    tk.Button(
        frame_btn,
        text="Lưu cấu hình",
        command=save,
        font=("Helvetica", 12, "bold"),
        bg="#27ae60",
        fg="white",
        padx=20,
        pady=6,
    ).pack(side=tk.LEFT, padx=20)
    tk.Button(
        frame_btn,
        text="Đóng",
        command=window.destroy,
        font=("Helvetica", 12, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=20,
        pady=6,
    ).pack(side=tk.LEFT, padx=20)

    make_modal(window, root)
    center_window(window, root)
    bind_dialog_keys(window, on_cancel=window.destroy)
    entry_tempt.focus_set()


def update_check_data():
    _ensure_check_dir()
    if os.path.exists(CHECK_CSV):
        os.remove(CHECK_CSV)
    if os.path.exists(DATA_CSV):
        df = read_csv_with_fallback(DATA_CSV, dtype=str, keep_default_na=False).fillna("")
        for col in CHECK_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df = df[CHECK_COLUMNS]
        df.to_csv(CHECK_CSV, index=False, encoding="utf-8-sig")
    else:
        df = pd.DataFrame(columns=CHECK_COLUMNS)
        df.to_csv(CHECK_CSV, index=False, encoding="utf-8-sig")


def load_check_data():
    if os.path.exists(CHECK_CSV):
        try:
            return read_csv_with_fallback(CHECK_CSV, dtype=str, keep_default_na=False).fillna("")
        except Exception as exc:
            logger.warning("Failed to load check data %s: %s", CHECK_CSV, exc)
            return pd.DataFrame(columns=DISPLAY_COLUMNS)
    return pd.DataFrame(columns=DISPLAY_COLUMNS)


def save_check_data(df):
    _ensure_check_dir()
    df.to_csv(CHECK_CSV, index=False, encoding="utf-8-sig")


def open_gui_monthly_data(root, parent_window=None):
    window = tk.Toplevel(root)
    window.title("Gửi Monthly Data")
    window.geometry("1200x700")
    window.minsize(960, 560)
    window.configure(bg=BG_COLOR)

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

    # ==== Khu vực chọn file KJS và chọn tháng ====
    frame_top = tk.Frame(window, bg=BG_COLOR)
    frame_top.pack(pady=10, fill="x", padx=12)

    tk.Label(frame_top, text="Chọn file KJS:", font=("Helvetica", 12), bg=BG_COLOR).pack(side=tk.LEFT, padx=(4, 0))
    entry_kjs = tk.Entry(frame_top, width=40, font=("Helvetica", 12))
    entry_kjs.pack(side=tk.LEFT, padx=6, fill="x", expand=True)

    def select_kjs_file():
        path = filedialog.askopenfilename(
            title="Chọn file KJS",
            filetypes=[("Excel/CSV", "*.xlsx *.xls *.csv"), ("All files", "*.*")],
            parent=window,
        )
        if path:
            entry_kjs.delete(0, tk.END)
            entry_kjs.insert(0, path)

    tk.Button(
        frame_top,
        text="Chọn",
        command=select_kjs_file,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT, padx=5)

    tk.Label(frame_top, text="Chọn tháng:", font=("Helvetica", 12), bg=BG_COLOR).pack(side=tk.LEFT, padx=(24, 0))
    default_month = stateMontly.MonthSelect or ""
    default_year = stateMontly.YearsSelect or ""
    initial_month_text = f"{default_month}/{default_year}" if (default_month and default_year) else ""
    month_var = tk.StringVar(value=initial_month_text)

    def pick_month():
        top = tk.Toplevel(window)
        top.title("Chọn tháng")
        top.geometry("300x230")
        top.resizable(False, False)
        top.configure(bg=BG_COLOR)

        tk.Label(top, text="Tháng:", font=("Helvetica", 12), bg=BG_COLOR).pack(pady=(16, 4))
        month_cb = ttk.Combobox(
            top,
            values=[f"{i:02d}" for i in range(1, 13)],
            width=8,
            font=("Helvetica", 12),
            state="readonly",
        )
        month_cb.pack()
        month_cb.set(stateMontly.MonthSelect or datetime.datetime.now().strftime("%m"))

        tk.Label(top, text="Năm:", font=("Helvetica", 12), bg=BG_COLOR).pack(pady=(12, 4))
        cur_year = datetime.datetime.now().year
        year_cb = ttk.Combobox(
            top,
            values=[str(y) for y in range(cur_year - 3, cur_year + 4)],
            width=10,
            font=("Helvetica", 12),
            state="readonly",
        )
        year_cb.pack()
        year_cb.set(stateMontly.YearsSelect or str(cur_year))

        def set_month():
            month = month_cb.get()
            year = year_cb.get()
            month_var.set(f"{month}/{year}")
            stateMontly.MonthSelect = month
            stateMontly.YearsSelect = year
            top.destroy()

        tk.Button(
            top,
            text="Chọn",
            command=set_month,
            font=("Helvetica", 12, "bold"),
            bg="#27ae60",
            fg="white",
            padx=18,
            pady=4,
        ).pack(pady=16)

        make_modal(top, window)
        center_window(top, window)
        bind_dialog_keys(top, on_submit=set_month, on_cancel=top.destroy)
        month_cb.focus_set()

    entry_month = tk.Entry(frame_top, textvariable=month_var, width=10, font=("Helvetica", 12))
    entry_month.pack(side=tk.LEFT, padx=5)
    tk.Button(
        frame_top,
        text="Chọn tháng",
        command=pick_month,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT, padx=5)

    # TreeView + Scrollbars
    frame_table = tk.Frame(window, bg=BG_COLOR)
    frame_table.pack(pady=8, padx=12, fill="both", expand=True)

    tree = ttk.Treeview(frame_table, columns=DISPLAY_COLUMNS, show="headings", height=20)
    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col)
        tree.column(col, width=210, anchor="center")

    scrollbar_y = ttk.Scrollbar(frame_table, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(frame_table, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    frame_table.rowconfigure(0, weight=1)
    frame_table.columnconfigure(0, weight=1)

    full_df = load_check_data()
    filters = {}

    def refresh_check_tree(data=None):
        target_df = apply_column_filters(full_df, filters) if data is None else data
        populate_treeview(tree, target_df, columns=DISPLAY_COLUMNS, filters=filters)

    def reset_view():
        filters.clear()
        refresh_check_tree(full_df)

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

    def update_data():
        nonlocal full_df
        update_check_data()
        full_df = load_check_data()
        refresh_check_tree()

    def nen_file():
        from ult.SendEmail.Guidle.config import load_monthly_config

        month = stateMontly.MonthSelect or datetime.datetime.now().strftime("%m")
        year = stateMontly.YearsSelect or datetime.datetime.now().strftime("%Y")
        config = load_monthly_config()
        base_dir = os.path.join(config.get("tempt_path", ""), year, month)
        if not os.path.exists(base_dir):
            messagebox.showwarning("Thiếu thư mục", f"Không tìm thấy thư mục: {base_dir}", parent=window)
            return

        khach_hangs = ["CANON", "HP", "DENSO"]
        zipped = []
        for kh in khach_hangs:
            folder = os.path.join(base_dir, kh)
            if not os.path.exists(folder):
                continue
            zip_path = os.path.join(base_dir, f"{kh}_{month}.zip")
            try:
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                    for root_, _, files in os.walk(folder):
                        for file in files:
                            file_path = os.path.join(root_, file)
                            arcname = os.path.relpath(file_path, folder)
                            zipf.write(file_path, arcname)
                zipped.append(zip_path)
            except Exception as exc:
                logger.exception("Error zipping %s", kh)
                messagebox.showerror("Lỗi", f"Lỗi nén {kh}: {exc}", parent=window)

        if zipped:
            messagebox.showinfo("Thành công", "Đã nén:\n" + "\n".join(zipped), parent=window)
        else:
            messagebox.showwarning("Không có dữ liệu", "Không tìm thấy thư mục khách hàng để nén!", parent=window)

    def confirm_data():
        nonlocal full_df
        kjs_path = entry_kjs.get().strip()
        if not kjs_path or not os.path.exists(kjs_path):
            messagebox.showwarning("Thiếu file", "Vui lòng chọn file KJS hợp lệ!", parent=window)
            return

        try:
            if kjs_path.lower().endswith((".xlsx", ".xls")):
                kjs_df = pd.read_excel(kjs_path, dtype=str, keep_default_na=False).fillna("")
            else:
                kjs_df = read_csv_with_fallback(kjs_path, dtype=str, keep_default_na=False).fillna("")
        except Exception as exc:
            logger.exception("Failed reading KJS file %s", kjs_path)
            messagebox.showerror("Lỗi", f"Không thể đọc file KJS: {exc}", parent=window)
            return

        if "ITEM" not in kjs_df.columns or "PRODUCTION_ORDER_NO" not in kjs_df.columns:
            messagebox.showerror("Lỗi", "File KJS phải có cột 'ITEM' và 'PRODUCTION_ORDER_NO'!", parent=window)
            return

        df = load_check_data()
        found_count = 0
        filter_rows = []
        json_dict = {}

        for idx, row in df.iterrows():
            ma_hang = str(row.get("Mã hàng", ""))
            parts = ma_hang.split("-")
            if len(parts) >= 3:
                chung_loai = parts[0] + parts[1]
                chung_loai_mini = parts[1]
                ten_ma_hang_mini = parts[2]
            elif len(parts) == 2:
                chung_loai = parts[0] + parts[1]
                chung_loai_mini = parts[1]
                ten_ma_hang_mini = ""
            else:
                chung_loai = ma_hang
                chung_loai_mini = ""
                ten_ma_hang_mini = ""

            khach_hang = str(row.get("Khách hàng", ""))
            code = ma_hang.split("-")[-1].strip() if "-" in ma_hang else ma_hang.strip()

            matched = kjs_df[
                kjs_df["ITEM"].astype(str).str.contains(code, case=False, regex=False, na=False)
                & (kjs_df["PRODUCTION_ORDER_NO"].astype(str).str.len() > 6)
            ]
            if not matched.empty:
                df.at[idx, "Status"] = "Xác nhận có dữ liệu KJS"
                found_count += 1
                for _, kjs_row in matched.iterrows():
                    filter_rows.append(kjs_row)
                    item_key = str(kjs_row["ITEM"])
                    item_info = {
                        "ChungLoai": chung_loai,
                        "ChungloaiMini": chung_loai_mini,
                        "TenmahangMini": ten_ma_hang_mini,
                        "KhachHang": khach_hang,
                        "LOT_NO": kjs_row.get("LOT_NO", ""),
                        "CUSTOMER": kjs_row.get("CUSTOMER", ""),
                        "ACCEPT_QTY": kjs_row.get("ACCEPT_QTY", ""),
                        "PRODUCTION_ORDER_NO": kjs_row.get("PRODUCTION_ORDER_NO", ""),
                    }
                    json_dict.setdefault(item_key, []).append(item_info)
            else:
                df.at[idx, "Status"] = "Không có dữ liệu trong KJS"

        save_check_data(df)
        full_df = load_check_data()
        refresh_check_tree()

        if filter_rows:
            _ensure_check_dir()
            filter_df = pd.DataFrame(filter_rows)
            filter_csv_path = os.path.join(CHECK_DIR, "DataMontlyFilter.csv")
            filter_df.to_csv(filter_csv_path, index=False, encoding="utf-8-sig")
            filter_json_path = os.path.join(CHECK_DIR, "DataMontlyFilter.json")
            save_json_safe(filter_json_path, json_dict, indent=2)

        messagebox.showinfo(
            "Kết quả",
            f"Đã xác nhận xong!\nCó {found_count} mã hàng tìm thấy dữ liệu KJS.\n"
            f"Đã xuất file DataMontlyFilter.csv{' và DataMontlyFilter.json' if filter_rows else ''}.",
            parent=window,
        )

    def open_file_from_tree(event):
        selected = tree.selection()
        if not selected:
            return
        values = tree.item(selected[0], "values")
        if len(values) <= 3:
            return
        excel_path = values[3]  # Cột "Link"
        if excel_path and os.path.exists(excel_path):
            try:
                os.startfile(excel_path)
            except OSError as exc:
                logger.exception("Could not open Excel file %s", excel_path)
                messagebox.showerror("Lỗi", f"Không thể mở file:\n{exc}", parent=window)
        else:
            messagebox.showerror("Lỗi", f"Không tìm thấy file: {excel_path}", parent=window)

    tree.bind("<Double-1>", open_file_from_tree)

    def edit_content():
        nonlocal full_df
        from ult.SendEmail.Guidle.config import load_monthly_config

        config = load_monthly_config()
        tempt_dir = config.get("tempt_path", "")
        origin_dir = config.get("origin_path", "")

        month = stateMontly.MonthSelect or datetime.datetime.now().strftime("%m")
        year = stateMontly.YearsSelect or datetime.datetime.now().strftime("%Y")

        window.configure(cursor="watch")
        window.update_idletasks()
        try:
            df = load_check_data()
            copied_files = []
            for idx, row in df.iterrows():
                if str(row.get("Status", "")) != "Xác nhận có dữ liệu KJS":
                    continue
                parts = str(row.get("Mã hàng", "")).split("-")
                if len(parts) < 3:
                    continue
                chungloai_mini = parts[1]
                tenmahang_mini = parts[2]
                khach_hang = str(row.get("Khách hàng", ""))
                src_folder = os.path.join(origin_dir, f"Hang {chungloai_mini}", f"Ma Hang {tenmahang_mini}", year)
                if not os.path.isdir(src_folder):
                    continue
                pattern = f"{tenmahang_mini}-{year}.{month}"
                found_link = ""
                for fname in os.listdir(src_folder):
                    if pattern in fname and fname.lower().endswith((".xls", ".xlsx")):
                        src_file = os.path.join(src_folder, fname)
                        dest_folder = os.path.join(tempt_dir, year, month, khach_hang)
                        os.makedirs(dest_folder, exist_ok=True)
                        dest_file = os.path.join(dest_folder, fname)
                        if not os.path.exists(dest_file):
                            try:
                                shutil.copy2(src_file, dest_file)
                                copied_files.append(dest_file)
                                df.at[idx, "Link nguồn"] = src_file
                            except Exception as exc:
                                logger.exception("Failed copying %s -> %s: %s", src_file, dest_file, exc)
                        found_link = dest_file
                        break
                df.at[idx, "Link"] = found_link

            save_check_data(df)
            full_df = load_check_data()
            refresh_check_tree()
            messagebox.showinfo("Kết quả", f"Đã copy {len(copied_files)} file vào thư mục tạm.", parent=window)

            filter_json_path = os.path.join(CHECK_DIR, "DataMontlyFilter.json")
            if not os.path.exists(filter_json_path):
                messagebox.showwarning(
                    "Thiếu dữ liệu",
                    "Chưa có file DataMontlyFilter.json. Vui lòng chạy 'Xác nhận dữ liệu' trước!",
                    parent=window,
                )
                return

            filter_data = load_json_safe(filter_json_path, default={})
            df = load_check_data()

            total_files = 0
            completed_files = 0
            empty_files = 0
            error_files = 0

            for idx, row in df.iterrows():
                if str(row.get("Status", "")) != "Xác nhận có dữ liệu KJS":
                    continue
                ma_hang = str(row.get("Mã hàng", ""))
                khach_hang_raw = str(row.get("Khách hàng", ""))
                parts = ma_hang.split("-")
                if len(parts) < 3:
                    continue
                tenmahang_mini = parts[2]

                dest_folder = os.path.join(tempt_dir, year, month, khach_hang_raw)
                if not os.path.isdir(dest_folder):
                    df.at[idx, "Status"] = "Không tìm thấy file"
                    error_files += 1
                    continue

                pattern = f"{tenmahang_mini}-{year}.{month}"
                excel_files = [
                    f for f in os.listdir(dest_folder)
                    if pattern in f and f.lower().endswith((".xls", ".xlsx"))
                ]
                if not excel_files:
                    df.at[idx, "Status"] = "Không tìm thấy file"
                    error_files += 1
                    continue

                for excel_file in excel_files:
                    file_path = os.path.join(dest_folder, excel_file)
                    total_files += 1
                    try:
                        code = ma_hang.split("-")[-1].strip()
                        lot_list = []
                        for item_key, lots in filter_data.items():
                            if code in item_key:
                                for lot in lots:
                                    lot_list.append(str(lot.get("LOT_NO", "")).replace("-", ""))

                        if excel_file.lower().endswith(".xlsx"):
                            wb = openpyxl.load_workbook(file_path, data_only=True)
                            try:
                                ws = wb.active
                                cell_c8 = ws["C8"].value
                                if cell_c8 != ma_hang:
                                    df.at[idx, "Status"] = "File lỗi dữ liệu"
                                    error_files += 1
                                    continue

                                found_lot = False
                                checked_lot = set()
                                for id_lot, start_row in enumerate(range(25, 1000, 39)):
                                    cell_e = ws[f"E{start_row}"].value
                                    if not cell_e:
                                        df.at[idx, "Status"] = "Dữ liệu bị trống"
                                        empty_files += 1
                                        break
                                    lot_no_excel = str(cell_e).replace("-", "")
                                    if lot_no_excel in checked_lot:
                                        continue
                                    checked_lot.add(lot_no_excel)
                                    if lot_no_excel in lot_list:
                                        error_cells = [
                                            j for j in range(start_row + 32, start_row - 1, -1)
                                            if ws[f"I{j}"].value in ("#DIV/0!",)
                                        ]
                                        for j in error_cells:
                                            for col_letter in ("I", "J", "K", "L", "M"):
                                                ws[f"{col_letter}{j}"].value = None
                                        found_lot = True
                                        if id_lot == 0 and len(lot_list) == 1:
                                            for r in range(start_row + 39, 1001):
                                                for col_letter in ("A", "B", "C", "D", "E"):
                                                    ws[f"{col_letter}{r}"].value = None
                                        break

                                if found_lot:
                                    for j in range(25, 6, -1):
                                        if ws[f"X{j}"].value in ("#DIV/0!",):
                                            for col_ord in range(ord("P"), ord("A") + 24):
                                                ws[f"{chr(col_ord)}{j}"].value = None
                                    wb.save(file_path)
                                    df.at[idx, "Status"] = "Hoàn thành chỉnh sửa dữ liệu"
                                    completed_files += 1
                                elif df.at[idx, "Status"] != "Dữ liệu bị trống":
                                    df.at[idx, "Status"] = "File lỗi dữ liệu"
                                    error_files += 1
                            finally:
                                wb.close()

                        elif excel_file.lower().endswith(".xls"):
                            khach_hang = khach_hang_raw.strip().upper()
                            json_key = f"{parts[0]}{parts[1]}{parts[2]}"
                            lots = filter_data.get(json_key, [])
                            status_msg, ok = _edit_xls_for_customer(file_path, ma_hang, khach_hang, lots)
                            df.at[idx, "Status"] = status_msg
                            if ok:
                                completed_files += 1
                            else:
                                error_files += 1
                    except Exception as exc:
                        df.at[idx, "Status"] = "File lỗi dữ liệu"
                        error_files += 1
                        logger.exception("Error processing file %s: %s", file_path, exc)

            save_check_data(df)
            full_df = load_check_data()
            refresh_check_tree()
        finally:
            if window.winfo_exists():
                window.configure(cursor="")

        if window.winfo_exists():
            window.lift()
            window.focus_force()
            messagebox.showinfo(
                "Kết quả",
                f"Đã xử lý {total_files} file.\n"
                f"Hoàn thành: {completed_files}\n"
                f"Trống: {empty_files}\n"
                f"Lỗi: {error_files}",
                parent=window,
            )

    # Nút chức năng
    frame_btn = tk.Frame(window, bg=BG_COLOR)
    frame_btn.pack(pady=8)

    tk.Button(
        frame_btn,
        text="Xác nhận dữ liệu",
        font=("Helvetica", 12, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=6,
        command=confirm_data,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_btn,
        text="Chỉnh sửa nội dung",
        font=("Helvetica", 12, "bold"),
        bg="#3498db",
        fg="white",
        padx=18,
        pady=6,
        command=edit_content,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_btn,
        text="Nén file",
        font=("Helvetica", 12, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=6,
        command=nen_file,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_btn,
        text="Di chuyển File",
        font=("Helvetica", 12, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=6,
        command=lambda: move_files_back(window),
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_btn,
        text="Reset",
        font=("Helvetica", 12, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=6,
        command=reset_view,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_btn,
        text="Update dữ liệu",
        font=("Helvetica", 12, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=6,
        command=update_data,
    ).pack(side=tk.LEFT, padx=8)

    frame_bottom = tk.Frame(window, bg=BG_COLOR)
    frame_bottom.pack(pady=(4, 12))
    tk.Button(
        frame_bottom,
        text="Đóng",
        command=on_close,
        font=("Helvetica", 12, "bold"),
        bg="#8e44ad",
        fg="white",
        padx=20,
        pady=8,
    ).pack(side=tk.LEFT, padx=12)
    tk.Button(
        frame_bottom,
        text="Quay lại",
        command=on_close,
        font=("Helvetica", 12, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=20,
        pady=8,
    ).pack(side=tk.LEFT, padx=12)


def move_files_back(parent=None):
    df = load_check_data()
    moved_count = 0
    error_count = 0
    for _, row in df.iterrows():
        link = str(row.get("Link", "")).strip()
        link_src = str(row.get("Link nguồn", "")).strip()
        if link and link_src and os.path.exists(link):
            try:
                os.makedirs(os.path.dirname(link_src), exist_ok=True)
                shutil.copy2(link, link_src)
                moved_count += 1
            except Exception as exc:
                logger.exception("Error copying file back %s -> %s: %s", link, link_src, exc)
                error_count += 1
    messagebox.showinfo(
        "Kết quả",
        f"Đã di chuyển {moved_count} file về nguồn.\nLỗi: {error_count}",
        parent=parent,
    )
