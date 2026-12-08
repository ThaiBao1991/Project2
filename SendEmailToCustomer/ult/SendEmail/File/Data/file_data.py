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
    center_window,
    make_modal,
    open_dynamic_form_dialog,
    open_filter_dialog,
    populate_treeview,
)

logger = get_logger(__name__)

REQUIRED_COLUMNS = [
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

SHOW_COLUMNS = [
    "SS",
    "Mã hàng",
    "MSKH",
    "Part Number",
    "Đối tượng gửi dữ liệu",
    "Nguồn dữ liệu",
    "Yêu cầu đặc biệt khi gửi dữ liệu",
    "Gui_DL",
    "Nơi nhận dữ liệu",
    "DUNG LƯỢNG 1 LẦN GỬI",
]

_GUI_DL_COL_MAPPING = {
    'Gửi Lot DAI DIEN: "DD"\nGửi TOAN BO Lot: "TB"': "Gui_DL",
    'Gửi Lot DAI DIEN: "DD" Gửi TOAN BO Lot: "TB"': "Gui_DL",
    "Gửi Lot DAI DIEN: 'DD' Gửi TOAN BO Lot: 'TB'": "Gui_DL",
    "Gửi Lot DAI DIEN: 'DD'  Gửi TOAN BO Lot: 'TB'": "Gui_DL",
    "Gửi Lot DAI DIEN: 'DD'\nGửi TOAN BO Lot: 'TB'": "Gui_DL",
}


def find_project_root(current_path, marker_file_or_dir=".git"):
    """Tìm thư mục gốc của dự án bằng cách đi lên các cấp thư mục."""
    current_dir = current_path
    while not os.path.exists(os.path.join(current_dir, marker_file_or_dir)):
        parent_dir = os.path.dirname(current_dir)
        if parent_dir == current_dir:
            raise FileNotFoundError(
                f"Không tìm thấy thư mục gốc dự án với dấu hiệu '{marker_file_or_dir}'"
            )
        current_dir = parent_dir
    return current_dir


def open_data_window(parent):
    data_dir = get_datasetc_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_file_path = str(data_dir / "data.csv")

    if os.path.exists(csv_file_path):
        try:
            data_df = read_csv_with_fallback(
                csv_file_path, dtype=str, keep_default_na=False
            )
            data_df = data_df.rename(columns=_GUI_DL_COL_MAPPING)
            for col in data_df.columns:
                data_df[col] = data_df[col].fillna("").astype(str)
        except Exception as exc:
            logger.exception("Lỗi khi đọc data.csv: %s", exc)
            messagebox.showerror(
                "Lỗi",
                "Không thể đọc file data.csv với bất kỳ encoding nào.",
                parent=parent,
            )
            data_df = pd.DataFrame()
    else:
        data_df = pd.DataFrame()
        data_df.to_csv(csv_file_path, index=False, encoding="utf-8-sig")

    original_df = data_df.copy()
    filters = {}

    data_window = tk.Toplevel(parent)
    data_window.title("Data")
    data_window.geometry("1200x600")
    data_window.configure(bg=BG_COLOR)

    frame_table = tk.Frame(data_window, bg=BG_COLOR)
    frame_table.pack(pady=10, padx=12, fill="both", expand=True)

    columns = list(data_df.columns) if not data_df.empty else list(data_df.columns)
    tree = ttk.Treeview(frame_table, columns=columns, show="headings", height=20)

    scrollbar_y = ttk.Scrollbar(frame_table, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(frame_table, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    frame_table.columnconfigure(0, weight=1)
    frame_table.rowconfigure(0, weight=1)

    frame_buttons = tk.Frame(data_window, bg=BG_COLOR)
    frame_buttons.pack(pady=10)

    def update_table(df, tree_widget=tree):
        cols = list(df.columns) if df is not None else []
        if list(tree_widget["columns"]) != cols:
            tree_widget["columns"] = cols
            for col in cols:
                tree_widget.column(col, width=150, anchor="center")
        for col in cols:
            tree_widget.heading(
                col,
                text=col,
                command=lambda c=col: show_filter_entry(c, tree_widget, data_window),
            )
        populate_treeview(
            tree_widget,
            df,
            columns=cols,
            filters=filters,
            use_df_index_iid=True,
        )

    def save_to_csv():
        try:
            os.makedirs(os.path.dirname(csv_file_path), exist_ok=True)
            target_df = original_df if original_df is not None else data_df
            if target_df is not None and (not target_df.empty or len(target_df.columns) > 0):
                target_df.to_csv(csv_file_path, index=False, encoding="utf-8-sig")
            else:
                pd.DataFrame(columns=REQUIRED_COLUMNS).to_csv(
                    csv_file_path, index=False, encoding="utf-8-sig"
                )
        except Exception as exc:
            logger.exception("Không thể lưu data.csv: %s", exc)
            messagebox.showerror(
                "Lỗi", f"Không thể lưu file: {exc}", parent=data_window
            )

    def _resolve_df_index(item):
        try:
            idx = int(item)
            if idx in original_df.index:
                return idx
        except ValueError:
            pass
        pos = tree.index(item)
        if 0 <= pos < len(data_df):
            return data_df.index[pos]
        return None

    def add_data():
        nonlocal data_df, original_df
        if original_df.empty and not original_df.columns.any():
            messagebox.showwarning(
                "Cảnh báo",
                "Chưa có cột nào trong data.csv!\nVui lòng sử dụng 'Update CSV Link' để thêm file có cột.",
                parent=data_window,
            )
            return

        columns_to_show = [col for col in REQUIRED_COLUMNS if col in original_df.columns]
        if not columns_to_show:
            columns_to_show = [col for col in SHOW_COLUMNS if col in original_df.columns]
        if not columns_to_show:
            columns_to_show = list(original_df.columns)

        def _on_save(values):
            nonlocal data_df, original_df
            new_data = {col: values.get(col, "") for col in original_df.columns}
            if original_df.empty:
                original_df = pd.DataFrame([new_data], columns=original_df.columns)
            else:
                original_df.loc[len(original_df)] = new_data
            data_df = apply_column_filters(original_df, filters)
            save_to_csv()
            update_table(data_df)

        open_dynamic_form_dialog(
            parent=data_window,
            title="Add Data",
            fields=columns_to_show,
            required_fields=columns_to_show,
            on_save=_on_save,
        )

    def modify_data(parent_window, tree_widget):
        nonlocal data_df, original_df
        selected = tree_widget.selection()
        if not selected:
            messagebox.showwarning(
                "Cảnh báo", "Vui lòng chọn một dòng để sửa!", parent=parent_window
            )
            return

        index = _resolve_df_index(selected[0])
        if index is None or index not in original_df.index:
            messagebox.showwarning(
                "Cảnh báo", "Không tìm thấy dòng dữ liệu để sửa!", parent=parent_window
            )
            return

        columns_to_show = [col for col in SHOW_COLUMNS if col in original_df.columns]
        if not columns_to_show:
            columns_to_show = list(original_df.columns)
        current_data = {col: original_df.at[index, col] for col in columns_to_show}

        def _on_save(values):
            nonlocal data_df, original_df
            modified_data = {
                col: values[col] if col in values else original_df.at[index, col]
                for col in original_df.columns
            }
            for col, val in modified_data.items():
                original_df.at[index, col] = val
            data_df = apply_column_filters(original_df, filters)
            save_to_csv()
            update_table(data_df)

        open_dynamic_form_dialog(
            parent=parent_window,
            title="Modify Data",
            fields=columns_to_show,
            initial_values=current_data,
            required_fields=columns_to_show,
            on_save=_on_save,
        )

    tree.bind("<Double-1>", lambda event: modify_data(data_window, tree))

    def delete_selected_data():
        nonlocal data_df, original_df
        selected = tree.selection()
        if not selected:
            messagebox.showwarning(
                "Cảnh báo", "Vui lòng chọn ít nhất một dòng để xóa!", parent=data_window
            )
            return

        indices = [idx for idx in (_resolve_df_index(item) for item in selected) if idx is not None]
        if not indices:
            messagebox.showwarning(
                "Cảnh báo", "Không xác định được dòng cần xóa!", parent=data_window
            )
            return

        original_df = original_df.drop(index=indices, errors="ignore").reset_index(drop=True)
        data_df = apply_column_filters(original_df, filters)
        save_to_csv()
        update_table(data_df)
        messagebox.showinfo(
            "Thông báo", "Đã xóa các dòng dữ liệu được chọn!", parent=data_window
        )

    def delete_all_data():
        nonlocal data_df, original_df
        if messagebox.askyesno(
            "Xác nhận",
            "Bạn có chắc chắn muốn xóa toàn bộ dữ liệu trong data.csv?",
            parent=data_window,
        ):
            original_df = (
                pd.DataFrame(columns=original_df.columns)
                if len(original_df.columns) > 0
                else pd.DataFrame()
            )
            data_df = original_df.copy()
            save_to_csv()
            update_table(data_df)
            messagebox.showinfo(
                "Thông báo", "Đã xóa toàn bộ dữ liệu!", parent=data_window
            )

    delete_menu = tk.Menu(data_window, tearoff=0)
    delete_menu.add_command(label="Xóa dữ liệu đang chọn", command=delete_selected_data)
    delete_menu.add_command(label="Xóa toàn bộ dữ liệu", command=delete_all_data)

    def delete_data():
        delete_menu.tk_popup(
            btn_delete.winfo_rootx(),
            btn_delete.winfo_rooty() + btn_delete.winfo_height(),
        )

    def update_csv_link():
        nonlocal data_df, original_df
        file_path = filedialog.askopenfilename(
            title="Chọn file CSV",
            filetypes=[("CSV files", "*.csv")],
            parent=data_window,
        )
        if not file_path:
            return

        try:
            new_df = read_csv_with_fallback(
                file_path, dtype=str, keep_default_na=False
            )
            available_columns = [col for col in REQUIRED_COLUMNS if col in new_df.columns]
            if not available_columns:
                available_columns = [col for col in SHOW_COLUMNS if col in new_df.columns]
            if not available_columns:
                messagebox.showwarning(
                    "Cảnh báo",
                    "File không chứa các cột cần thiết!",
                    parent=data_window,
                )
                return

            new_df = new_df[available_columns].copy()
            new_df = new_df.rename(columns=_GUI_DL_COL_MAPPING)
            if "Gui_DL" not in new_df.columns and len(new_df.columns) > 7:
                old_column_name = new_df.columns[7]
                new_df = new_df.rename(columns={old_column_name: "Gui_DL"})
                logger.info(
                    "Đã đổi tên cột thứ 8 từ '%s' thành 'Gui_DL'", old_column_name
                )

            if not original_df.empty:
                target_cols = list(new_df.columns)
                base_df = original_df.reindex(columns=target_cols, fill_value="")
                merged_df = pd.concat([base_df, new_df], ignore_index=True)
            else:
                merged_df = new_df

            for col in merged_df.columns:
                merged_df[col] = merged_df[col].fillna("").astype(str)

            if all(col in merged_df.columns for col in ["SS", "Mã hàng", "MSKH"]):
                merged_df = merged_df.drop_duplicates(
                    subset=["SS", "Mã hàng", "MSKH"], keep="last"
                )

            original_df = merged_df.reset_index(drop=True)
            data_df = apply_column_filters(original_df, filters)
            save_to_csv()
            update_table(data_df)
            messagebox.showinfo(
                "Thành công",
                f"Đã cập nhật dữ liệu từ file: {file_path}",
                parent=data_window,
            )
        except Exception as exc:
            logger.exception("Lỗi khi cập nhật dữ liệu từ %s: %s", file_path, exc)
            messagebox.showerror(
                "Lỗi", f"Lỗi khi cập nhật dữ liệu: {exc}", parent=data_window
            )

    def show_filter_entry(column, tree_widget, parent_window):
        def _on_apply(value):
            nonlocal data_df
            if value:
                filters[column] = value
            else:
                filters.pop(column, None)
            data_df = apply_column_filters(original_df, filters)
            update_table(data_df)

        open_filter_dialog(
            parent_window,
            column,
            filters.get(column, ""),
            _on_apply,
        )

    def clear_filter():
        nonlocal data_df
        filters.clear()
        data_df = original_df.copy()
        update_table(data_df)

    tk.Button(
        frame_buttons,
        text="Add Data",
        command=add_data,
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    btn_delete = tk.Button(
        frame_buttons,
        text="Delete Data",
        command=delete_data,
        font=("Helvetica", 11, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=9,
    )
    btn_delete.pack(side=tk.LEFT, padx=8)

    tk.Button(
        frame_buttons,
        text="Update CSV Link",
        command=update_csv_link,
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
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

    def on_data_close():
        if original_df is not None and not original_df.empty:
            save_to_csv()
        if data_window.winfo_exists():
            data_window.destroy()
        if parent is not None and parent.winfo_exists():
            try:
                parent.focus_set()
            except tk.TclError:
                pass

    update_table(data_df)
    make_modal(data_window, parent)
    center_window(data_window, parent)
    data_window.protocol("WM_DELETE_WINDOW", on_data_close)
    bind_dialog_keys(data_window, on_cancel=on_data_close)
