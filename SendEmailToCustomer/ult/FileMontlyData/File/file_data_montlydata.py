import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import pandas as pd

from ult.common.io_utils import read_csv_with_fallback
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    apply_column_filters,
    bind_dialog_keys,
    make_modal,
    open_dynamic_form_dialog,
    open_filter_dialog,
    populate_treeview,
)

logger = get_logger(__name__)

DATA_DIR = str(get_datasetc_dir("dataMontlydata"))
CSV_PATH = str(get_datasetc_dir("dataMontlydata", "dataMontly.csv"))

DISPLAY_COLUMNS = ["Chủng loại", "Mã hàng", "Khách hàng"]


def _ensure_data_dir():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except OSError as exc:
        logger.warning("Could not create Monthly data directory %s: %s", DATA_DIR, exc)


_ensure_data_dir()


def load_data():
    if os.path.exists(CSV_PATH):
        try:
            return read_csv_with_fallback(CSV_PATH, dtype=str, keep_default_na=False).fillna("")
        except Exception as exc:
            logger.warning("Failed to load Monthly data %s: %s", CSV_PATH, exc)
            return pd.DataFrame(columns=DISPLAY_COLUMNS)
    return pd.DataFrame(columns=DISPLAY_COLUMNS)


def save_data(df):
    _ensure_data_dir()
    df.to_csv(CSV_PATH, index=False, encoding="utf-8-sig")


def open_data_montly_window(root):
    window = tk.Toplevel(root)
    window.title("Data Montly")
    try:
        window.state("zoomed")
    except tk.TclError:
        window.geometry("1100x650")
    window.configure(bg=BG_COLOR)

    release_modal = make_modal(window, root)

    def on_close():
        release_modal()
        try:
            if window.winfo_exists():
                window.destroy()
        except tk.TclError:
            pass
        if root is not None:
            try:
                if root.winfo_exists() and root.winfo_viewable():
                    root.lift()
                    root.focus_set()
            except tk.TclError:
                pass

    window.protocol("WM_DELETE_WINDOW", on_close)
    bind_dialog_keys(window, on_cancel=on_close)

    # Frame cho các nút
    frame_btn = tk.Frame(window, bg=BG_COLOR)
    frame_btn.pack(fill="x", pady=10, padx=10)

    # Treeview + Scrollbars
    frame_tree = tk.Frame(window, bg=BG_COLOR)
    frame_tree.pack(fill="both", expand=True, padx=10, pady=10)

    tree = ttk.Treeview(frame_tree, columns=DISPLAY_COLUMNS, show="headings", height=25)
    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col)
        tree.column(col, width=250, anchor="center")

    scrollbar_y = ttk.Scrollbar(frame_tree, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(frame_tree, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    frame_tree.rowconfigure(0, weight=1)
    frame_tree.columnconfigure(0, weight=1)

    # Load data
    df = load_data()
    original_df = df.copy()
    filters = {}

    def refresh_tree():
        filtered_df = apply_column_filters(df, filters)
        populate_treeview(
            tree,
            filtered_df,
            columns=DISPLAY_COLUMNS,
            filters=filters,
            use_df_index_iid=True,
        )

    def show_filter(col):
        def _on_apply(val):
            if val:
                filters[col] = val
            else:
                filters.pop(col, None)
            refresh_tree()

        open_filter_dialog(window, col, filters.get(col, ""), _on_apply)

    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col, command=lambda c=col: show_filter(c))

    refresh_tree()

    def clear_filter():
        filters.clear()
        refresh_tree()

    # AddData
    def add_data():
        def _on_save(values):
            nonlocal df, original_df
            cleaned = {col: str(values[col]).strip() for col in DISPLAY_COLUMNS}
            df.loc[len(df)] = cleaned
            df = df.reset_index(drop=True)
            original_df = df.copy()
            save_data(df)
            refresh_tree()

        open_dynamic_form_dialog(
            window,
            "Thêm dữ liệu",
            DISPLAY_COLUMNS,
            required_fields=DISPLAY_COLUMNS,
            on_save=_on_save,
        )

    # Sửa dữ liệu (double click)
    def modify_data(event):
        selected = tree.selection()
        if not selected:
            return
        item_iid = selected[0]
        try:
            idx = int(item_iid)
        except ValueError:
            idx = item_iid
        if idx not in df.index:
            return

        row = df.loc[idx]
        initial_values = {col: row.get(col, "") for col in DISPLAY_COLUMNS}

        def _on_save(values):
            nonlocal df, original_df
            for col in DISPLAY_COLUMNS:
                df.at[idx, col] = str(values[col]).strip()
            original_df = df.copy()
            save_data(df)
            refresh_tree()

        open_dynamic_form_dialog(
            window,
            "Sửa dữ liệu",
            DISPLAY_COLUMNS,
            initial_values=initial_values,
            required_fields=DISPLAY_COLUMNS,
            on_save=_on_save,
        )

    tree.bind("<Double-1>", modify_data)

    # UpdateExcelFileXlsx
    def update_excel():
        file_path = filedialog.askopenfilename(
            title="Chọn file Excel",
            filetypes=[("Excel files", "*.xlsx *.xls")],
            parent=window,
        )
        if not file_path:
            return
        try:
            xls = pd.ExcelFile(file_path)
            if "FILE GOC" not in xls.sheet_names:
                messagebox.showerror("Lỗi", "Không tìm thấy sheet 'FILE GOC' trong file Excel!", parent=window)
                return
            df_xlsx = pd.read_excel(
                file_path,
                sheet_name="FILE GOC",
                header=None,
                dtype=str,
                keep_default_na=False,
            ).fillna("")
            first_row = df_xlsx.iloc[0, :3].tolist()
            if first_row == DISPLAY_COLUMNS:
                df_xlsx = df_xlsx.iloc[1:, :]
            df_new = df_xlsx.iloc[:, :3].copy()
            df_new.columns = DISPLAY_COLUMNS
            nonlocal df, original_df
            df = df_new.reset_index(drop=True)
            original_df = df.copy()
            save_data(df)
            refresh_tree()
            messagebox.showinfo("Thành công", "Đã cập nhật dữ liệu từ file Excel!", parent=window)
        except Exception as exc:
            logger.exception("Failed updating Monthly data from Excel %s", file_path)
            messagebox.showerror("Lỗi", f"Không thể đọc file Excel: {exc}", parent=window)

    # DeleteData menu
    def delete_selected():
        selected = tree.selection()
        if not selected:
            messagebox.showwarning("Chọn dòng", "Vui lòng chọn dòng để xóa!", parent=window)
            return
        idxs = []
        for item_iid in selected:
            try:
                idx = int(item_iid)
            except ValueError:
                idx = item_iid
            if idx in df.index:
                idxs.append(idx)
        if not idxs:
            return
        nonlocal df, original_df
        df = df.drop(idxs).reset_index(drop=True)
        original_df = df.copy()
        save_data(df)
        refresh_tree()

    def delete_all():
        if messagebox.askyesno("Xác nhận", "Bạn có chắc chắn muốn xóa toàn bộ dữ liệu?", parent=window):
            nonlocal df, original_df
            df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            original_df = df.copy()
            filters.clear()
            save_data(df)
            refresh_tree()

    def show_delete_menu(event=None):
        menu = tk.Menu(window, tearoff=0)
        menu.add_command(label="Delete Selected File", command=delete_selected)
        menu.add_command(label="Delete All File", command=delete_all)
        x = btn_delete.winfo_rootx()
        y = btn_delete.winfo_rooty() + btn_delete.winfo_height()
        menu.tk_popup(x, y)

    # Nút chức năng
    tk.Button(
        frame_btn,
        text="Add Data",
        command=add_data,
        font=("Helvetica", 12, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=10)
    btn_delete = tk.Button(
        frame_btn,
        text="Delete Data ▼",
        font=("Helvetica", 12, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=6,
    )
    btn_delete.pack(side=tk.LEFT, padx=10)
    btn_delete.bind("<Button-1>", show_delete_menu)
    tk.Button(
        frame_btn,
        text="UpdateExcelFileXlsx",
        command=update_excel,
        font=("Helvetica", 12, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=10)
    tk.Button(
        frame_btn,
        text="Clear Filter",
        command=clear_filter,
        font=("Helvetica", 12, "bold"),
        bg="#3498db",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=10)

    tk.Button(
        window,
        text="Đóng",
        command=on_close,
        font=("Helvetica", 12, "bold"),
        bg="#8e44ad",
        fg="white",
        padx=20,
        pady=8,
    ).pack(pady=12)
