import math
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import pandas as pd

from ult.common.io_utils import read_csv_with_fallback, save_json_safe
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    apply_column_filters,
    bind_dialog_keys,
    center_window,
    make_modal,
    open_dynamic_form_dialog,
    open_filter_dialog,
    populate_treeview,
)

logger = get_logger(__name__)

EMAIL_COLUMNS = [
    "MÃ HÀNG",
    "Tên KH",
    "CategoryEmail",
    "Mã số KH",
    "Địa chỉ gửi mail",
    "Nội dung gửi mail",
    "Max MB",
]

_email_dir = get_datasetc_dir("Email")
EMAIL_DIR = str(_email_dir)
EMAIL_CSV = str(_email_dir / "email.csv")
EMAIL_JSON = str(_email_dir / "email.json")


def open_email_window(parent):
    email_dir = get_datasetc_dir("Email")
    email_dir.mkdir(parents=True, exist_ok=True)
    email_csv_path = str(email_dir / "email.csv")
    email_json_path = str(email_dir / "email.json")

    filters = {}
    if os.path.exists(email_csv_path):
        try:
            df = read_csv_with_fallback(
                email_csv_path, dtype=str, keep_default_na=False
            )
            for col in EMAIL_COLUMNS:
                if col not in df.columns:
                    df[col] = ""
            df = df[EMAIL_COLUMNS].copy()
            for col in EMAIL_COLUMNS:
                df[col] = df[col].fillna("").astype(str)
        except Exception as exc:
            logger.exception("Lỗi khi đọc file CSV %s: %s", email_csv_path, exc)
            df = pd.DataFrame(columns=EMAIL_COLUMNS)
    else:
        df = pd.DataFrame(columns=EMAIL_COLUMNS)

    original_df = df.copy()

    email_window = tk.Toplevel(parent)
    email_window.title("Quản lý Email Khách Hàng")
    email_window.geometry("1100x600")
    email_window.configure(bg=BG_COLOR)
    try:
        email_window.state("zoomed")
    except tk.TclError:
        pass

    frame_table = tk.Frame(email_window, bg=BG_COLOR)
    frame_table.pack(pady=10, padx=12, fill="both", expand=True)

    tree = ttk.Treeview(frame_table, columns=EMAIL_COLUMNS, show="headings", height=20)
    for col in EMAIL_COLUMNS:
        tree.heading(
            col,
            text=col,
            command=lambda c=col: show_filter_entry(c, tree, email_window),
        )
        tree.column(col, width=180, anchor="center")

    scrollbar_y = ttk.Scrollbar(frame_table, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(frame_table, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    frame_table.columnconfigure(0, weight=1)
    frame_table.rowconfigure(0, weight=1)

    def _resolve_df_index(item):
        try:
            idx = int(item)
            if idx in df.index:
                return idx
        except ValueError:
            pass
        displayed = apply_column_filters(df, filters)
        pos = tree.index(item)
        if 0 <= pos < len(displayed):
            return displayed.index[pos]
        return None

    def update_table(filtered_df=None):
        display_df = (
            filtered_df
            if filtered_df is not None
            else apply_column_filters(df, filters)
        )
        populate_treeview(
            tree,
            display_df,
            columns=EMAIL_COLUMNS,
            filters=filters,
            use_df_index_iid=True,
        )

    def save_to_csv_and_json():
        df.to_csv(email_csv_path, index=False, encoding="utf-8-sig")
        json_dict = {}
        for idx, row in df.iterrows():
            ten_kh = str(row.get("Tên KH", "")).strip()
            category = str(row.get("CategoryEmail", "")).strip()
            ma_so_kh = str(row.get("Mã số KH", "")).strip()
            dia_chi = str(row.get("Địa chỉ gửi mail", "")).strip()
            if not ten_kh or not category:
                continue
            key = f"{ten_kh}|{category}|{ma_so_kh}|{dia_chi}|{idx}"
            ma_hang = str(row.get("MÃ HÀNG", "")).strip()
            noi_dung = str(row.get("Nội dung gửi mail", "")).strip()
            max_mb = row.get("Max MB", "")
            if pd.isna(max_mb) or (isinstance(max_mb, float) and math.isnan(max_mb)):
                max_mb = ""
            else:
                max_mb_str = str(max_mb).strip()
                max_mb = "" if max_mb_str.lower() == "nan" else max_mb_str
            ma_list = ["ALL"]
            if ma_hang and ma_hang.lower() != "nan":
                ma_list = [m.strip() for m in str(ma_hang).split("&") if m.strip()]
            json_dict[key] = {
                "Tên KH": ten_kh,
                "MÃ HÀNG": ma_list,
                "CategoryEmail": category,
                "Mã số KH": ma_so_kh,
                "Địa chỉ gửi mail": dia_chi,
                "Nội dung gửi mail": noi_dung,
                "Max MB": max_mb,
            }
        save_json_safe(email_json_path, json_dict, indent=2)

    def modify_email():
        nonlocal df, original_df
        selected = tree.selection()
        if not selected:
            messagebox.showwarning(
                "Cảnh báo", "Vui lòng chọn một dòng để sửa!", parent=email_window
            )
            return

        index = _resolve_df_index(selected[0])
        if index is None or index not in df.index:
            messagebox.showwarning(
                "Cảnh báo", "Không tìm thấy dòng dữ liệu để sửa!", parent=email_window
            )
            return

        initial_values = {col: df.at[index, col] for col in EMAIL_COLUMNS}

        def _on_save(values):
            nonlocal df, original_df
            for col in EMAIL_COLUMNS:
                df.at[index, col] = values.get(col, "")
            original_df = df.copy()
            save_to_csv_and_json()
            update_table()

        open_dynamic_form_dialog(
            parent=email_window,
            title="Sửa Email",
            fields=EMAIL_COLUMNS,
            initial_values=initial_values,
            required_fields=["Tên KH"],
            on_save=_on_save,
        )

    tree.bind("<Double-1>", lambda event: modify_email())

    def show_filter_entry(column, tree_widget, parent_window):
        def _on_apply(value):
            if value:
                filters[column] = value
            else:
                filters.pop(column, None)
            update_table(apply_column_filters(df, filters))

        open_filter_dialog(
            parent_window,
            column,
            filters.get(column, ""),
            _on_apply,
        )

    def add_email():
        def _on_save(values):
            nonlocal df, original_df
            new_row = {col: values.get(col, "") for col in EMAIL_COLUMNS}
            if df.empty:
                df = pd.DataFrame([new_row], columns=EMAIL_COLUMNS)
            else:
                df.loc[len(df)] = new_row
            original_df = df.copy()
            save_to_csv_and_json()
            update_table()

        open_dynamic_form_dialog(
            parent=email_window,
            title="Thêm Email",
            fields=EMAIL_COLUMNS,
            required_fields=["Tên KH"],
            on_save=_on_save,
        )

    def import_csv():
        nonlocal df, original_df
        file_path = filedialog.askopenfilename(
            title="Chọn file CSV",
            filetypes=[("CSV files", "*.csv")],
            parent=email_window,
        )
        if not file_path:
            return

        data_csv = str(get_datasetc_dir("data.csv"))

        def normalize_name(name):
            if pd.isna(name):
                return ""
            return str(name).lstrip().replace("\n", "").replace("\r", "")

        try:
            new_df = read_csv_with_fallback(
                file_path, dtype=str, keep_default_na=False
            )
            available_cols = [col for col in EMAIL_COLUMNS if col in new_df.columns]
            if not available_cols:
                messagebox.showwarning(
                    "Cảnh báo",
                    "File không chứa các cột cần thiết!",
                    parent=email_window,
                )
                return

            new_df = new_df[available_cols]
            if df.empty:
                merged_df = new_df.reindex(columns=EMAIL_COLUMNS, fill_value="")
            else:
                merged_df = pd.concat([df, new_df], ignore_index=True).reindex(
                    columns=EMAIL_COLUMNS, fill_value=""
                )
            for col in EMAIL_COLUMNS:
                merged_df[col] = merged_df[col].fillna("").astype(str)
            merged_df = merged_df.drop_duplicates(
                subset=["Tên KH", "MÃ HÀNG", "Địa chỉ gửi mail"], keep="last"
            ).reset_index(drop=True)

            if os.path.exists(data_csv):
                data_full_df = read_csv_with_fallback(
                    data_csv, dtype=str, keep_default_na=False
                )
                if (
                    "Nơi nhận dữ liệu" in data_full_df.columns
                    and "DUNG LƯỢNG 1 LẦN GỬI" in data_full_df.columns
                ):
                    data_full_df["Nơi nhận dữ liệu chuẩn"] = data_full_df[
                        "Nơi nhận dữ liệu"
                    ].apply(normalize_name)
                    mb_map = dict(
                        zip(
                            data_full_df["Nơi nhận dữ liệu chuẩn"],
                            data_full_df["DUNG LƯỢNG 1 LẦN GỬI"].fillna("").astype(str),
                        )
                    )
                    merged_df["Tên KH chuẩn"] = merged_df["Tên KH"].apply(normalize_name)

                    def get_mb(row):
                        current_mb = str(row.get("Max MB", "")).strip()
                        if not current_mb or current_mb.lower() == "nan":
                            return str(mb_map.get(row["Tên KH chuẩn"], "")).strip()
                        return current_mb

                    merged_df["Max MB"] = merged_df.apply(get_mb, axis=1).astype(str)
                    merged_df = merged_df.drop(columns=["Tên KH chuẩn"], errors="ignore")

            df = merged_df
            original_df = df.copy()
            save_to_csv_and_json()
            update_table()
            messagebox.showinfo(
                "Thành công",
                f"Đã nhập dữ liệu từ file: {file_path}",
                parent=email_window,
            )
        except Exception as exc:
            logger.exception("Lỗi khi nhập dữ liệu email từ %s: %s", file_path, exc)
            messagebox.showerror(
                "Lỗi", f"Lỗi khi nhập dữ liệu: {exc}", parent=email_window
            )

    def delete_selected():
        nonlocal df, original_df
        selected = tree.selection()
        if not selected:
            messagebox.showwarning(
                "Cảnh báo",
                "Vui lòng chọn ít nhất một dòng để xóa!",
                parent=email_window,
            )
            return

        indices = [idx for idx in (_resolve_df_index(item) for item in selected) if idx is not None]
        if not indices:
            messagebox.showwarning(
                "Cảnh báo",
                "Không xác định được dòng cần xóa!",
                parent=email_window,
            )
            return

        df = df.drop(index=indices, errors="ignore").reset_index(drop=True)
        original_df = df.copy()
        save_to_csv_and_json()
        update_table()
        messagebox.showinfo(
            "Thông báo", "Đã xóa các dòng dữ liệu được chọn!", parent=email_window
        )

    def delete_all():
        nonlocal df, original_df
        if messagebox.askyesno(
            "Xác nhận",
            "Bạn có chắc chắn muốn xóa toàn bộ dữ liệu email?",
            parent=email_window,
        ):
            df = pd.DataFrame(columns=EMAIL_COLUMNS)
            original_df = df.copy()
            save_to_csv_and_json()
            update_table()
            messagebox.showinfo(
                "Thông báo", "Đã xóa toàn bộ dữ liệu email!", parent=email_window
            )

    def clear_filter():
        filters.clear()
        update_table(df)

    frame_buttons = tk.Frame(email_window, bg=BG_COLOR)
    frame_buttons.pack(pady=10)
    tk.Button(
        frame_buttons,
        text="Thêm Email",
        command=add_email,
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_buttons,
        text="Nhập CSV",
        command=import_csv,
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_buttons,
        text="Xóa đã chọn",
        command=delete_selected,
        font=("Helvetica", 11, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_buttons,
        text="Xóa toàn bộ",
        command=delete_all,
        font=("Helvetica", 11, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        frame_buttons,
        text="Clear Filter",
        command=clear_filter,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    def on_close():
        save_to_csv_and_json()
        if email_window.winfo_exists():
            email_window.destroy()
        if parent is not None and parent.winfo_exists():
            try:
                parent.focus_set()
            except tk.TclError:
                pass

    update_table()
    make_modal(email_window, parent)
    center_window(email_window, parent)
    email_window.protocol("WM_DELETE_WINDOW", on_close)
    bind_dialog_keys(email_window, on_cancel=on_close)
