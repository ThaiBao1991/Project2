import os
import tkinter as tk
from tkinter import filedialog, messagebox
import pandas as pd

from ult.common.io_utils import load_json_safe, save_json_safe
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    bind_dialog_keys,
    center_window,
    make_modal,
    open_excel_converter_dialog,
)
from ult.FileMontlyData.Guidle.GuiMontlyData import open_config_monthly_window

logger = get_logger(__name__)

config_dir = str(get_datasetc_dir("config"))
CONFIG_FILE_SendEmail = str(get_datasetc_dir("config", "ConfigSendEmail.json"))
CONFIG_FILE_MontlyData = str(get_datasetc_dir("config", "ConfigMontlyData.json"))

_active_password_window = None


def load_config():
    """Đọc cấu hình gửi email từ ConfigSendEmail.json."""
    return load_json_safe(CONFIG_FILE_SendEmail, default={})


def save_config(config):
    """Lưu cấu hình gửi email vào ConfigSendEmail.json với UTF-8."""
    save_json_safe(CONFIG_FILE_SendEmail, config, indent=4)


def load_monthly_config():
    """Đọc cấu hình Monthly Data từ ConfigMontlyData.json."""
    return load_json_safe(CONFIG_FILE_MontlyData, default={})


def save_monthly_config(config):
    """Lưu cấu hình Monthly Data vào ConfigMontlyData.json với UTF-8."""
    save_json_safe(CONFIG_FILE_MontlyData, config, indent=4)


def open_config_window(root, event=None):
    """Mở cửa sổ nhập mật khẩu để vào config (có bảo vệ singleton)."""
    global _active_password_window

    if _active_password_window is not None:
        try:
            if _active_password_window.winfo_exists():
                _active_password_window.deiconify()
                _active_password_window.lift()
                _active_password_window.focus_force()
                entry_ref = getattr(_active_password_window, "_entry_password", None)
                if entry_ref is not None and entry_ref.winfo_exists():
                    entry_ref.focus_set()
                return "break"
        except tk.TclError:
            _active_password_window = None

    password_window = tk.Toplevel(root)
    password_window.title("Nhập Password")
    password_window.geometry("340x170")
    password_window.resizable(False, False)
    password_window.configure(bg=BG_COLOR)
    _active_password_window = password_window

    def _clear_singleton(evt=None):
        global _active_password_window
        if evt is None or evt.widget is password_window:
            _active_password_window = None

    password_window.bind("<Destroy>", _clear_singleton, add="+")

    tk.Label(
        password_window,
        text="Nhập password:",
        font=("Helvetica", 12),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).pack(pady=(16, 8))

    entry_password = tk.Entry(password_window, show="*", font=("Helvetica", 12), width=24)
    entry_password.pack(pady=4, padx=20)
    password_window._entry_password = entry_password

    def _submit():
        check_password(root, entry_password.get(), password_window)

    btn_frame = tk.Frame(password_window, bg=BG_COLOR)
    btn_frame.pack(pady=14)
    tk.Button(
        btn_frame,
        text="Xác nhận",
        command=_submit,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=6)
    tk.Button(
        btn_frame,
        text="Hủy",
        command=password_window.destroy,
        font=("Helvetica", 11, "bold"),
        bg="#95a5a6",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=6)

    make_modal(password_window, root)
    center_window(password_window, root)
    bind_dialog_keys(password_window, on_submit=_submit, on_cancel=password_window.destroy)
    entry_password.focus_set()
    return "break"


def check_password(root, password, window):
    """Kiểm tra mật khẩu config."""
    if password == "bao1991":
        if window is not None and window.winfo_exists():
            window.destroy()
        show_config_window(root)
    else:
        messagebox.showerror("Lỗi", "Password sai!", parent=window if window and window.winfo_exists() else root)
        if window is not None and window.winfo_exists():
            window.destroy()


def show_config_window(root):
    """Mở cửa sổ chọn loại cấu hình."""
    config_window = tk.Toplevel(root)
    config_window.title("Config")
    config_window.geometry("420x260")
    config_window.resizable(False, False)
    config_window.configure(bg=BG_COLOR)

    def _open_email_cfg():
        config_window.destroy()
        show_email_config_window(root)

    def _open_monthly_cfg():
        open_config_monthly_window(root)

    menu_bar = tk.Menu(config_window)
    config_menu = tk.Menu(menu_bar, tearoff=0)
    menu_bar.add_cascade(label="Config", menu=config_menu)
    config_menu.add_command(label="Config Gửi Email Tự động", command=_open_email_cfg)
    config_menu.add_command(label="Config Montly Data", command=_open_monthly_cfg)
    config_window.config(menu=menu_bar)

    container = tk.Frame(config_window, bg=BG_COLOR, padx=24, pady=24)
    container.pack(fill="both", expand=True)

    tk.Label(
        container,
        text="Chọn mục cấu hình",
        font=("Helvetica", 13, "bold"),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).pack(pady=(0, 16))

    tk.Button(
        container,
        text="Config Gửi Email Tự động",
        command=_open_email_cfg,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        pady=10,
    ).pack(fill="x", pady=6)

    tk.Button(
        container,
        text="Config Montly Data",
        command=_open_monthly_cfg,
        font=("Helvetica", 11, "bold"),
        bg="#8e44ad",
        fg="white",
        pady=10,
    ).pack(fill="x", pady=6)

    tk.Button(
        container,
        text="Đóng",
        command=config_window.destroy,
        font=("Helvetica", 11, "bold"),
        bg="#95a5a6",
        fg="white",
        pady=8,
    ).pack(fill="x", pady=(10, 0))

    make_modal(config_window, root)
    center_window(config_window, root)
    bind_dialog_keys(config_window, on_cancel=config_window.destroy)


def show_email_config_window(root):
    """Mở cửa sổ cấu hình gửi email khách hàng."""
    email_config_window = tk.Toplevel(root)
    email_config_window.title("Config Gửi Email Khách Hàng")
    email_config_window.geometry("820x360")
    email_config_window.minsize(700, 340)
    email_config_window.configure(bg=BG_COLOR)

    config = load_config()

    form_frame = tk.Frame(email_config_window, bg=BG_COLOR, padx=20, pady=16)
    form_frame.pack(fill="both", expand=True)
    form_frame.columnconfigure(1, weight=1)

    tk.Label(
        form_frame,
        text="Địa chỉ lưu data gốc:",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=0, column=0, sticky="w", pady=8)
    entry_origin = tk.Entry(form_frame, font=("Helvetica", 11))
    entry_origin.grid(row=0, column=1, sticky="ew", padx=10, pady=8)
    entry_origin.insert(0, config.get("data_origin_path", ""))
    tk.Button(
        form_frame,
        text="Chọn",
        command=lambda: select_folder(entry_origin, parent=email_config_window),
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=12,
    ).grid(row=0, column=2, pady=8)

    tk.Label(
        form_frame,
        text="Địa chỉ lưu data tạm:",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=1, column=0, sticky="w", pady=8)
    entry_temp = tk.Entry(form_frame, font=("Helvetica", 11))
    entry_temp.grid(row=1, column=1, sticky="ew", padx=10, pady=8)
    entry_temp.insert(0, config.get("data_temp_path", ""))
    tk.Button(
        form_frame,
        text="Chọn",
        command=lambda: select_folder(entry_temp, parent=email_config_window),
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=12,
    ).grid(row=1, column=2, pady=8)

    tk.Label(
        form_frame,
        text="File Data (Excel):",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=2, column=0, sticky="w", pady=8)
    entry_data = tk.Entry(form_frame, font=("Helvetica", 11))
    entry_data.grid(row=2, column=1, sticky="ew", padx=10, pady=8)
    entry_data.insert(0, config.get("data_file_path", ""))
    tk.Button(
        form_frame,
        text="Chọn",
        command=lambda: select_file(entry_data, parent=email_config_window),
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=12,
    ).grid(row=2, column=2, pady=8)

    tk.Label(
        form_frame,
        text="File Excel:",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=3, column=0, sticky="w", pady=8)
    entry_excel = tk.Entry(form_frame, font=("Helvetica", 11))
    entry_excel.grid(row=3, column=1, sticky="ew", padx=10, pady=8)
    entry_excel.insert(0, config.get("excel_convert_path", ""))

    excel_btn_frame = tk.Frame(form_frame, bg=BG_COLOR)
    excel_btn_frame.grid(row=3, column=2, pady=8)

    def select_excel_file():
        file_path = filedialog.askopenfilename(
            title="Chọn file Excel",
            filetypes=[("Excel files", "*.xlsx *.xls")],
            parent=email_config_window,
        )
        if file_path:
            entry_excel.delete(0, tk.END)
            entry_excel.insert(0, file_path)

    def _on_excel_converted(excel_path, output_csv):
        cfg = load_config()
        cfg["excel_convert_path"] = excel_path
        cfg["excel_convert_csv"] = output_csv
        save_config(cfg)

    def convert_excel_to_csv():
        open_excel_converter_dialog(
            email_config_window,
            entry_excel.get(),
            "convertcsv",
            _on_excel_converted,
        )

    tk.Button(
        excel_btn_frame,
        text="Chọn",
        command=select_excel_file,
        font=("Helvetica", 11, "bold"),
        bg="#3498db",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT, padx=(0, 6))
    tk.Button(
        excel_btn_frame,
        text="Convert to CSV",
        command=convert_excel_to_csv,
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
        fg="white",
        padx=10,
    ).pack(side=tk.LEFT)

    action_frame = tk.Frame(email_config_window, bg=BG_COLOR)
    action_frame.pack(pady=(8, 18))

    def _go_back():
        email_config_window.destroy()
        show_config_window(root)

    tk.Button(
        action_frame,
        text="Xuất Data",
        command=lambda: xuat_data(entry_data, parent=email_config_window),
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=8,
    ).pack(side=tk.LEFT, padx=8)

    tk.Button(
        action_frame,
        text="Save",
        command=lambda: save_email_config(
            entry_origin.get(),
            entry_temp.get(),
            entry_data.get(),
            parent=email_config_window,
        ),
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=8,
    ).pack(side=tk.LEFT, padx=8)

    tk.Button(
        action_frame,
        text="Quay lại",
        command=_go_back,
        font=("Helvetica", 11, "bold"),
        bg="#e74c3c",
        fg="white",
        padx=18,
        pady=8,
    ).pack(side=tk.LEFT, padx=8)

    make_modal(email_config_window, root)
    center_window(email_config_window, root)
    bind_dialog_keys(email_config_window, on_cancel=_go_back)
    entry_origin.focus_set()


def select_folder(entry, parent=None):
    """Chọn thư mục và cập nhật entry."""
    folder_path = filedialog.askdirectory(title="Chọn thư mục", parent=parent)
    if folder_path:
        entry.delete(0, tk.END)
        entry.insert(0, folder_path)


def select_file(entry, parent=None):
    """Chọn file Excel và cập nhật entry."""
    file_path = filedialog.askopenfilename(
        title="Chọn file Excel",
        filetypes=[("Excel files", "*.xlsx *.xls")],
        parent=parent,
    )
    if file_path:
        entry.delete(0, tk.END)
        entry.insert(0, file_path)


def xuat_data(entry_data, parent=None):
    """Xuất dữ liệu từ file Excel với cột được chọn."""
    data_path = entry_data.get()
    if not data_path:
        messagebox.showwarning(
            "Cảnh báo",
            "Vui lòng chọn file Data trước khi xuất!",
            parent=parent,
        )
        return

    column_window = tk.Toplevel(parent)
    column_window.title("Chọn cột để xuất")
    column_window.geometry("380x200")
    column_window.resizable(False, False)
    column_window.configure(bg=BG_COLOR)

    form = tk.Frame(column_window, bg=BG_COLOR, padx=20, pady=14)
    form.pack(fill="both", expand=True)

    tk.Label(
        form,
        text="Cột bắt đầu (số từ 0):",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=0, column=0, sticky="w", pady=8)
    entry_start = tk.Entry(form, width=12, font=("Helvetica", 11))
    entry_start.grid(row=0, column=1, sticky="w", padx=10, pady=8)

    tk.Label(
        form,
        text="Cột kết thúc (số từ 0):",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).grid(row=1, column=0, sticky="w", pady=8)
    entry_end = tk.Entry(form, width=12, font=("Helvetica", 11))
    entry_end.grid(row=1, column=1, sticky="w", padx=10, pady=8)

    def confirm_export():
        try:
            df = pd.read_excel(data_path, header=1)
            num_columns = len(df.columns)
            start_col = entry_start.get().strip()
            end_col = entry_end.get().strip()

            if not start_col and not end_col:
                output_df = df
            else:
                if not start_col:
                    messagebox.showwarning(
                        "Cảnh báo", "Vui lòng nhập cột bắt đầu!", parent=column_window
                    )
                    return
                try:
                    start_idx = int(start_col)
                    if start_idx < 0:
                        messagebox.showerror(
                            "Lỗi", "Cột bắt đầu phải là số không âm!", parent=column_window
                        )
                        return
                    if start_idx >= num_columns:
                        messagebox.showerror(
                            "Lỗi",
                            f"Cột bắt đầu vượt quá số cột ({num_columns})!",
                            parent=column_window,
                        )
                        return
                except ValueError:
                    messagebox.showerror(
                        "Lỗi", "Cột bắt đầu phải là số nguyên!", parent=column_window
                    )
                    return

                if end_col:
                    try:
                        end_idx = int(end_col)
                        if end_idx < 0:
                            messagebox.showerror(
                                "Lỗi",
                                "Cột kết thúc phải là số không âm!",
                                parent=column_window,
                            )
                            return
                        if end_idx >= num_columns:
                            messagebox.showerror(
                                "Lỗi",
                                f"Cột kết thúc vượt quá số cột ({num_columns})!",
                                parent=column_window,
                            )
                            return
                        if end_idx < start_idx:
                            messagebox.showerror(
                                "Lỗi",
                                "Cột kết thúc phải lớn hơn hoặc bằng cột bắt đầu!",
                                parent=column_window,
                            )
                            return
                    except ValueError:
                        messagebox.showerror(
                            "Lỗi", "Cột kết thúc phải là số nguyên!", parent=column_window
                        )
                        return
                    output_df = df.iloc[:, start_idx : end_idx + 1]
                else:
                    output_df = df.iloc[:, start_idx:]

            output_path = os.path.splitext(data_path)[0] + "_filtered.csv"
            output_df.to_csv(output_path, index=False, encoding="utf-8-sig")
            messagebox.showinfo(
                "Thông báo",
                f"Dữ liệu đã được xuất thành công ra file: {output_path}",
                parent=column_window,
            )
            column_window.destroy()
        except Exception as exc:
            logger.exception("Failed exporting columns from %s", data_path)
            messagebox.showerror(
                "Lỗi", f"Đã xảy ra lỗi khi xử lý file: {exc}", parent=column_window
            )

    btn_frame = tk.Frame(column_window, bg=BG_COLOR)
    btn_frame.pack(pady=(0, 14))
    tk.Button(
        btn_frame,
        text="Xác nhận",
        command=confirm_export,
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        btn_frame,
        text="Hủy",
        command=column_window.destroy,
        font=("Helvetica", 11, "bold"),
        bg="#95a5a6",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=8)

    make_modal(column_window, parent)
    center_window(column_window, parent)
    bind_dialog_keys(
        column_window, on_submit=confirm_export, on_cancel=column_window.destroy
    )
    entry_start.focus_set()


def save_email_config(origin_path, temp_path, data_path, parent=None):
    """Lưu cấu hình email."""
    config = load_config()
    config["data_origin_path"] = origin_path
    config["data_temp_path"] = temp_path
    config["data_file_path"] = data_path
    save_config(config)
    messagebox.showinfo("Thông báo", "Đã lưu cấu hình thành công!", parent=parent)


def config_monthly_data():
    """Placeholder cho config dữ liệu tháng."""
    messagebox.showinfo("Config", "Config Montly Data (Chưa triển khai chi tiết)")
