import datetime
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import pandas as pd

from ult.common.io_utils import load_json_safe, read_csv_with_fallback, standardize_period
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    apply_column_filters,
    bind_dialog_keys,
    center_window,
    make_modal,
    open_filter_dialog,
    populate_treeview,
)

from . import state
from .data import (
    convert_txt_to_csv,
    get_status_csv_path,
    gui_du_lieu,
    initialize_data,
    nen_du_lieu as _data_nen_du_lieu,
    reset_status,
    send_all_data,
    send_selected_data,
    update_data,
)

logger = get_logger(__name__)

selected_row_details = {}

DISPLAY_COLUMNS = [
    "SS",
    "Mã hàng",
    "MSKH",
    "Đối tượng gửi dữ liệu",
    "Nguồn dữ liệu",
    "Yêu cầu đặc biệt khi gửi dữ liệu",
    "Part Number",
    "Gui_DL",
    "Nơi nhận dữ liệu",
    "DUNG LƯỢNG 1 LẦN GỬI",
    "Status",
]


def create_main_window(root):
    main_frame = tk.Frame(root, bg=BG_COLOR)
    main_frame.pack(fill="both", expand=True)
    state.main_frame = main_frame

    # Frame Gửi Email Khách Hàng
    frame_email = tk.LabelFrame(
        main_frame,
        text="Gửi Email Khách Hàng",
        font=("Helvetica", 14, "bold"),
        bg=BG_COLOR,
        padx=20,
        pady=20,
        fg="#2c3e50",
    )
    frame_email.pack(side="left", fill="both", expand=True, padx=30, pady=30)

    btn_email_month = tk.Button(
        frame_email,
        text="Gửi Email Tháng",
        font=("Helvetica", 13, "bold"),
        bg="#3498db",
        fg="white",
        height=2,
    )
    btn_email_week = tk.Button(
        frame_email,
        text="Gửi Email Tuần",
        font=("Helvetica", 13, "bold"),
        bg="#27ae60",
        fg="white",
        height=2,
    )
    btn_email_day = tk.Button(
        frame_email,
        text="Gửi Email Ngày",
        font=("Helvetica", 13, "bold"),
        bg="#f39c12",
        fg="white",
        height=2,
    )

    btn_email_month.pack(fill="x", pady=10)
    btn_email_week.pack(fill="x", pady=10)
    btn_email_day.pack(fill="x", pady=10)

    # Frame Gửi dữ liệu MonthData
    frame_monthdata = tk.LabelFrame(
        main_frame,
        text="Gửi dữ liệu MonthData",
        font=("Helvetica", 14, "bold"),
        bg=BG_COLOR,
        padx=20,
        pady=20,
        fg="#2c3e50",
    )
    frame_monthdata.pack(side="left", fill="both", expand=True, padx=30, pady=30)

    btn_monthly = tk.Button(
        frame_monthdata,
        text="Gửi Monthly",
        font=("Helvetica", 13, "bold"),
        bg="#8e44ad",
        fg="white",
        height=2,
    )
    btn_monthly.pack(fill="x", pady=10)

    return btn_email_month, btn_email_week, btn_email_day, btn_monthly


def show_send_frame(root, period):
    # Ẩn hoặc hủy các frame cũ trước khi tạo frame mới
    if state.send_frame and state.send_frame.winfo_exists():
        state.send_frame.pack_forget()
        state.send_frame.destroy()
        state.send_frame = None
    if state.main_frame and state.main_frame.winfo_exists():
        state.main_frame.pack_forget()
    if state.frame_buttons and state.frame_buttons.winfo_exists():
        state.frame_buttons.pack_forget()

    state.filter_mode_var = tk.StringVar(value="MAP_ERP")
    if state.month_year_var is None:
        state.month_year_var = tk.StringVar()
        state.month_year_var.set(datetime.datetime.now().strftime("%m/%Y"))

    try:
        root.state("zoomed")
    except tk.TclError:
        pass

    state.current_period = tk.StringVar(value=period)
    state.period = period
    state.data_df = initialize_data(period)

    send_frame = tk.Frame(root, bg=BG_COLOR)
    send_frame.pack(pady=8, fill="both", expand=True)
    state.send_frame = send_frame

    # Header bar với nút Quay lại ở góc trên trái
    header_bar = tk.Frame(send_frame, bg=BG_COLOR)
    header_bar.pack(fill="x", padx=20, pady=(4, 6))

    btn_back = tk.Button(
        header_bar,
        text="← Quay lại",
        font=("Helvetica", 11, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=16,
        pady=6,
        command=back_to_main,
    )
    btn_back.pack(side=tk.LEFT)
    state.btn_back = btn_back

    period_code = standardize_period(period)
    tk.Label(
        header_bar,
        text=f"Gửi Dữ Liệu ({period_code})",
        font=("Helvetica", 13, "bold"),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).pack(side=tk.LEFT, padx=16)

    # --- Phần chọn file và tháng (căn lưới gọn gàng) ---
    frame_file_month = tk.Frame(send_frame, bg=BG_COLOR)
    frame_file_month.pack(fill="x", padx=20, pady=4)
    frame_file_month.columnconfigure(1, weight=1)

    tk.Label(
        frame_file_month,
        text="Chọn file TXT MAP-ERP:",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=0, column=0, sticky="w", pady=4)
    entry_file = tk.Entry(frame_file_month, font=("Helvetica", 11))
    entry_file.grid(row=0, column=1, sticky="ew", padx=10, pady=4)
    state.entry_file = entry_file
    tk.Button(
        frame_file_month,
        text="Chọn file",
        command=lambda: chon_file_txt("MAP_ERP", state.entry_file),
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=4,
    ).grid(row=0, column=2, pady=4)

    tk.Label(
        frame_file_month,
        text="Chọn file TXT/CSV KJS:",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=1, column=0, sticky="w", pady=4)
    entry_file_kjs = tk.Entry(frame_file_month, font=("Helvetica", 11))
    entry_file_kjs.grid(row=1, column=1, sticky="ew", padx=10, pady=4)
    state.entry_file_kjs = entry_file_kjs
    tk.Button(
        frame_file_month,
        text="Chọn file",
        command=lambda: chon_file_txt("KJS", state.entry_file_kjs),
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=4,
    ).grid(row=1, column=2, pady=4)

    tk.Label(
        frame_file_month,
        text="Chọn tháng:",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=2, column=0, sticky="w", pady=4)

    month_year_box = tk.Frame(frame_file_month, bg=BG_COLOR)
    month_year_box.grid(row=2, column=1, sticky="w", padx=10, pady=4)

    month_values = [f"{i:02d}" for i in range(1, 13)]
    current_month = datetime.datetime.now().strftime("%m")
    month_cb = ttk.Combobox(
        month_year_box,
        values=month_values,
        width=4,
        font=("Helvetica", 11),
        state="readonly",
    )
    month_cb.set(current_month)
    month_cb.pack(side=tk.LEFT, padx=(0, 6))

    current_year = datetime.datetime.now().year
    year_values = [str(y) for y in range(current_year - 3, current_year + 4)]
    year_cb = ttk.Combobox(
        month_year_box,
        values=year_values,
        width=6,
        font=("Helvetica", 11),
        state="readonly",
    )
    year_cb.set(str(current_year))
    year_cb.pack(side=tk.LEFT)

    def update_month_year_var(event=None):
        value = f"{month_cb.get()}/{year_cb.get()}"
        state.month_year_var.set(value)
        state.month_year_value = value

    month_cb.bind("<<ComboboxSelected>>", update_month_year_var)
    year_cb.bind("<<ComboboxSelected>>", update_month_year_var)
    update_month_year_var()

    # Tạo Treeview
    frame_table = tk.Frame(send_frame, bg=BG_COLOR)
    frame_table.pack(pady=8, padx=20, fill="both", expand=True)
    state.frame_table = frame_table

    tree = ttk.Treeview(frame_table, columns=DISPLAY_COLUMNS, show="headings", height=18)
    state.tree = tree

    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col, command=lambda c=col: show_filter_entry(c, tree, root))
        tree.column(col, width=150, anchor="center")

    scrollbar_y = ttk.Scrollbar(frame_table, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(frame_table, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    frame_table.columnconfigure(0, weight=1)
    frame_table.rowconfigure(0, weight=1)

    tree.bind("<Double-1>", lambda event: show_details(root, event))

    # Tạo các nút điều khiển
    frame_status_buttons = tk.Frame(send_frame, bg=BG_COLOR)
    frame_status_buttons.pack(pady=10)
    state.frame_status_buttons = frame_status_buttons

    tk.Button(
        frame_status_buttons,
        text="Xác nhận dữ liệu",
        command=lambda: validate_and_process_data(
            state.entry_file.get(), state.entry_file_kjs.get()
        ),
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    tk.Button(
        frame_status_buttons,
        text="Nén dữ liệu",
        command=lambda: nen_du_lieu(
            state.data_df, state.current_period.get() if state.current_period else period
        ),
        font=("Helvetica", 11, "bold"),
        bg="#2980b9",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    tk.Button(
        frame_status_buttons,
        text="Reset",
        command=reset_status,
        font=("Helvetica", 11, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    send_data_menu = tk.Menu(root, tearoff=0)
    send_data_menu.add_command(
        label="Gửi toàn bộ",
        command=lambda: send_all_data(
            state.current_period.get() if state.current_period else period,
            state.data_df,
        ),
    )
    send_data_menu.add_command(
        label="Gửi các dòng đang chọn",
        command=lambda: send_selected_data(
            state.current_period.get() if state.current_period else period,
            state.data_df,
        ),
    )

    btn_send = tk.Button(
        frame_status_buttons,
        text="Gửi dữ liệu",
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=18,
        pady=9,
    )
    btn_send.configure(
        command=lambda: send_data_menu.tk_popup(
            btn_send.winfo_rootx(), btn_send.winfo_rooty() + btn_send.winfo_height()
        )
    )
    btn_send.pack(side=tk.LEFT, padx=8)

    tk.Button(
        frame_status_buttons,
        text="Hủy Filter",
        command=clear_filter,
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    tk.Button(
        frame_status_buttons,
        text="Update dữ liệu",
        command=lambda: update_data(
            state.current_period.get() if state.current_period else period, root
        ),
        font=("Helvetica", 11, "bold"),
        bg="#9b59b6",
        fg="white",
        padx=18,
        pady=9,
    ).pack(side=tk.LEFT, padx=8)

    update_table(state.data_df)
    if root.winfo_exists():
        logger.debug("Scheduling update_table refresh after 200ms")
        root.after(200, lambda: update_table(state.data_df))


def validate_and_process_data(map_erp_file, kjs_file):
    if not map_erp_file or not kjs_file:
        messagebox.showwarning("Cảnh báo", "Vui lòng chọn cả file MAP-ERP và KJS!")
        return

    period_val = state.current_period.get() if state.current_period else "MONTH"
    csv_file_path = get_status_csv_path(period_val)

    if not state.month_year_value:
        state.month_year_value = datetime.datetime.now().strftime("%m/%Y")

    gui_du_lieu(str(csv_file_path), period_val, state.month_year_value, state.data_df)


def back_to_main():
    root = None
    if state.send_frame and state.send_frame.winfo_exists():
        root = state.send_frame.winfo_toplevel()
        state.send_frame.pack_forget()
    if state.main_frame and state.main_frame.winfo_exists():
        if root is None:
            root = state.main_frame.winfo_toplevel()
        state.main_frame.pack(fill="both", expand=True)
    elif state.frame_buttons and state.frame_buttons.winfo_exists():
        if root is None:
            root = state.frame_buttons.winfo_toplevel()
        state.frame_buttons.pack(pady=50, fill="both", expand=True)

    if root is not None and root.winfo_exists():
        try:
            root.state("normal")
        except tk.TclError:
            pass
        root.focus_set()


def chon_file_txt(mode, entry_widget):
    file_path = filedialog.askopenfilename(
        title=f"Chọn file {'MAP-ERP' if mode == 'MAP_ERP' else 'KJS'}",
        filetypes=[("CSV files", "*.csv"), ("Text files", "*.txt"), ("All files", "*.*")],
        defaultextension=".csv",
    )
    if not file_path:
        return

    output_dir = get_datasetc_dir("Data by classification")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"data_work_{mode}.csv"

    entry_widget.delete(0, tk.END)
    entry_widget.insert(0, file_path)

    try:
        if file_path.lower().endswith(".csv"):
            df = read_csv_with_fallback(file_path, low_memory=False)
            if df.empty:
                messagebox.showwarning("Cảnh báo", "File CSV được chọn không có dữ liệu!")
                return
            df.to_csv(output_file, index=False, encoding="utf-8-sig")
            messagebox.showinfo("Thành công", "Đã sử dụng file CSV trực tiếp")
        else:
            convert_txt_to_csv(file_path, mode=mode)

        period_val = state.current_period.get() if state.current_period else "MONTH"
        initialize_data(period_val)
        update_table(state.data_df)
    except Exception as exc:
        logger.exception("Không thể xử lý file %s: %s", file_path, exc)
        messagebox.showerror("Lỗi", f"Không thể xử lý file: {exc}")


def update_table(df):
    """Cập nhật dữ liệu vào Treeview."""
    populate_treeview(
        state.tree,
        df,
        columns=DISPLAY_COLUMNS,
        filters=state.filters,
        use_df_index_iid=True,
    )


def show_details(root, event):
    if state.tree is None or not state.tree.winfo_exists():
        return

    selected = state.tree.selection()
    if not selected:
        return

    item_id = selected[0]
    values = state.tree.item(item_id, "values")
    tree_columns = list(state.tree["columns"])

    ss = str(values[tree_columns.index("SS")]).strip() if "SS" in tree_columns else ""
    mskh = str(values[tree_columns.index("MSKH")]).strip() if "MSKH" in tree_columns else ""
    ma_hang = (
        str(values[tree_columns.index("Mã hàng")]).strip() if "Mã hàng" in tree_columns else ""
    )

    period_val = state.current_period.get() if state.current_period else "MONTH"
    period_code = standardize_period(period_val).upper()
    json_file = get_datasetc_dir("Data by classification", f"json_data_{period_code}.json")
    if not json_file.exists():
        messagebox.showerror("Lỗi", f"Không tìm thấy file {json_file}", parent=root)
        return

    json_data = load_json_safe(json_file, default={})
    key_prefix = f"{ss}|{ma_hang}|{mskh}"
    lot_list = []
    for k, lots in json_data.items():
        if k == key_prefix or k.startswith(f"{key_prefix}|"):
            lot_list.extend(lots)

    if not lot_list:
        messagebox.showinfo("Thông báo", f"Không tìm thấy dữ liệu cho {key_prefix}!", parent=root)
        return

    detail_window = tk.Toplevel(root)
    detail_window.title(f"Chi tiết - SS: {ss}, Mã hàng: {ma_hang}, MSKH: {mskh}")
    detail_window.geometry("920x440")
    detail_window.configure(bg=BG_COLOR)

    table_frame = tk.Frame(detail_window, bg=BG_COLOR)
    table_frame.pack(fill="both", expand=True, padx=12, pady=(12, 6))

    display_cols = ["Lot No", "W/d/r No", "FolderLink"]
    detail_tree = ttk.Treeview(table_frame, columns=display_cols, show="headings")
    detail_tree.heading("Lot No", text="Lot No")
    detail_tree.column("Lot No", width=180, anchor="center")
    detail_tree.heading("W/d/r No", text="W/d/r No")
    detail_tree.column("W/d/r No", width=180, anchor="center")
    detail_tree.heading("FolderLink", text="FolderLink")
    detail_tree.column("FolderLink", width=480, anchor="w")

    scroll_y = ttk.Scrollbar(table_frame, orient="vertical", command=detail_tree.yview)
    scroll_x = ttk.Scrollbar(table_frame, orient="horizontal", command=detail_tree.xview)
    detail_tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

    detail_tree.grid(row=0, column=0, sticky="nsew")
    scroll_y.grid(row=0, column=1, sticky="ns")
    scroll_x.grid(row=1, column=0, sticky="ew")
    table_frame.columnconfigure(0, weight=1)
    table_frame.rowconfigure(0, weight=1)

    for idx, lot in enumerate(lot_list):
        lot_no = lot.get("Lot No", "")
        wdr_no = lot.get("W/d/r No", "")
        folder_link = lot.get("FolderLink") or ""
        tag = "even" if idx % 2 == 0 else "odd"
        detail_tree.insert("", "end", values=(lot_no, wdr_no, folder_link), tags=(tag,))

    detail_tree.tag_configure("even", background="#ffffff")
    detail_tree.tag_configure("odd", background="#f4f6f9")

    def open_selected_folder(evt=None):
        selected_items = detail_tree.selection()
        if not selected_items:
            messagebox.showwarning(
                "Cảnh báo", "Vui lòng chọn một dòng có FolderLink!", parent=detail_window
            )
            return
        item = selected_items[0]
        folder_link = detail_tree.item(item, "values")[2]
        if folder_link and os.path.exists(folder_link):
            try:
                os.startfile(folder_link)
            except OSError as exc:
                logger.warning("Không thể mở thư mục %s: %s", folder_link, exc)
                messagebox.showerror(
                    "Lỗi", f"Không thể mở thư mục:\n{folder_link}\n{exc}", parent=detail_window
                )
        else:
            messagebox.showinfo(
                "Thông báo", f"Không tìm thấy thư mục:\n{folder_link}", parent=detail_window
            )

    detail_tree.bind("<Double-1>", open_selected_folder)

    btn_frame = tk.Frame(detail_window, bg=BG_COLOR)
    btn_frame.pack(pady=10)
    tk.Button(
        btn_frame,
        text="Mở thư mục đã copy",
        command=open_selected_folder,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        btn_frame,
        text="Đóng",
        command=detail_window.destroy,
        font=("Helvetica", 11, "bold"),
        bg="#95a5a6",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=8)

    make_modal(detail_window, root)
    center_window(detail_window, root)
    bind_dialog_keys(detail_window, on_cancel=detail_window.destroy)


def show_filter_entry(column, tree_widget, parent_window):
    """Hiển thị cửa sổ nhập bộ lọc cho cột và áp dụng chuỗi lọc nhiều cột."""

    def _on_apply(value):
        if state.original_df is None:
            state.original_df = (
                state.data_df.copy() if state.data_df is not None else pd.DataFrame()
            )
        if value:
            state.filters[column] = value
        else:
            state.filters.pop(column, None)
        state.data_df = apply_column_filters(state.original_df, state.filters)
        update_table(state.data_df)

    open_filter_dialog(
        parent_window,
        column,
        state.filters.get(column, ""),
        _on_apply,
    )


def clear_filter():
    if state.original_df is None:
        state.original_df = (
            state.data_df.copy() if state.data_df is not None else pd.DataFrame()
        )
    state.filters.clear()
    state.data_df = state.original_df.copy()
    update_table(state.data_df)


def nen_du_lieu(data_df, period):
    _data_nen_du_lieu(data_df, period)
