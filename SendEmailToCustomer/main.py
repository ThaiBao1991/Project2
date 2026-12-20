from __future__ import annotations

import importlib
import os
import site
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox

EXIT_MISSING_LIB_DIALOG = 2

REQUIRED_PACKAGES = {
    "pandas": "pandas>=2.0.0",
    "openpyxl": "openpyxl>=3.1.0",
    "xlrd": "xlrd>=2.0.1",
    "pyxlsb": "pyxlsb>=1.0.10",
    "PIL": "Pillow>=10.0.0",
    "pymupdf": "PyMuPDF>=1.23.0",
    "win32com.client": "pywin32>=306",
}


def _quote_pip_spec(spec: str) -> str:
    if any(ch in spec for ch in '<>=!~ []"'):
        return f'"{spec}"'
    return spec


def _can_import(mod_name: str) -> bool:
    try:
        importlib.import_module(mod_name)
        return True
    except ImportError:
        if mod_name == "pymupdf":
            try:
                importlib.import_module("fitz")
                return True
            except ImportError:
                return False
        return False


def _show_manual_install_dialog(missing_specs: list[str], error_detail: str = "") -> None:
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    user_flag = "" if in_venv else "--user "
    quoted_pkgs = " ".join(_quote_pip_spec(p) for p in missing_specs)
    cmd = f"python -m pip install {user_flag}{quoted_pkgs}"
    try:
        root = tk.Tk()
        root.withdraw()
        err_win = tk.Toplevel(root)
        err_win.title("Thiếu Thư Viện Python")
        err_win.geometry("650x340")

        def close_dialog():
            try:
                root.quit()
            except Exception:
                pass
            try:
                root.destroy()
            except Exception:
                pass

        err_win.protocol("WM_DELETE_WINDOW", close_dialog)

        tk.Label(
            err_win,
            text="Ứng dụng thiếu thư viện cần thiết và không thể tự động cài đặt.",
            fg="#dc2626",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=(14, 4))

        if error_detail:
            tk.Label(
                err_win,
                text=f"Chi tiết: {str(error_detail)[:220]}",
                fg="#475569",
                font=("Segoe UI", 9),
                wraplength=600,
                justify="left",
            ).pack(pady=(0, 6))

        tk.Label(
            err_win,
            text="Vui lòng sao chép lệnh dưới đây và chạy trong CMD:",
            font=("Segoe UI", 10),
        ).pack(pady=4)

        txt = tk.Text(err_win, height=4, width=74, font=("Consolas", 10))
        txt.pack(pady=8, padx=14)
        txt.insert(tk.END, cmd)
        txt.configure(state="disabled")

        copy_status = tk.Label(err_win, text="", fg="#16a34a", font=("Segoe UI", 9, "bold"))
        copy_status.pack()

        def copy_cmd():
            err_win.clipboard_clear()
            err_win.clipboard_append(cmd)
            err_win.update()
            copy_status.configure(text="Đã sao chép lệnh cài đặt vào Clipboard!")

        btn_frame = tk.Frame(err_win)
        btn_frame.pack(pady=10)
        tk.Button(btn_frame, text="Sao chép lệnh", command=copy_cmd, width=16).pack(
            side=tk.LEFT, padx=8
        )
        tk.Button(btn_frame, text="Thoát ứng dụng", command=close_dialog, width=16).pack(
            side=tk.LEFT, padx=8
        )
        root.mainloop()
    except tk.TclError:
        sys.stderr.write(f"[!] Thiếu thư viện ({error_detail}). Chạy thủ công: {cmd}\n")


def check_and_install_packages() -> None:
    """Tự động kiểm tra & cài đặt thư viện khi chạy từ mã nguồn (bỏ qua khi đóng gói .exe)."""
    if getattr(sys, "frozen", False):
        return

    missing_specs = [
        pip_spec
        for mod_name, pip_spec in REQUIRED_PACKAGES.items()
        if not _can_import(mod_name)
    ]
    if not missing_specs:
        return

    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    pip_cmd = [sys.executable, "-m", "pip", "install"]
    if not in_venv:
        pip_cmd.append("--user")

    try:
        subprocess.check_call(pip_cmd + missing_specs)
        if not in_venv:
            try:
                user_site = site.getusersitepackages()
                if user_site and os.path.isdir(user_site) and user_site not in sys.path:
                    sys.path.append(user_site)
            except Exception:
                pass
        importlib.invalidate_caches()

        still_missing = [
            pip_spec
            for mod_name, pip_spec in REQUIRED_PACKAGES.items()
            if not _can_import(mod_name)
        ]
        if still_missing:
            raise ImportError(f"Đã chạy pip nhưng chưa thể nạp: {', '.join(still_missing)}")
    except Exception as exc:
        _show_manual_install_dialog(missing_specs, str(exc))
        sys.exit(EXIT_MISSING_LIB_DIALOG)


check_and_install_packages()

from ult.common.excel_studio import open_template_picker_dialog, sync_from_master_excel_dialog
from ult.common.paths import (
    ensure_runtime_assets,
    get_asset_path,
    get_logger,
    setup_logging,
)
from ult.common.ui_utils import (
    BG_COLOR,
    FONT_FAMILY,
    apply_app_theme,
    register_global_shortcuts,
)
from ult.FileMontlyData.File.file_data_montlydata import open_data_montly_window
from ult.FileMontlyData.Guidle.GuiMontlyData import open_gui_monthly_data
from ult.SendEmail.File.Data.file_data import open_data_window
from ult.SendEmail.File.email import open_email_window
from ult.SendEmail.Guidle import state as send_state
from ult.SendEmail.Guidle.config import open_config_window
from ult.SendEmail.Guidle.data import update_data as refresh_send_period_data
from ult.SendEmail.Guidle.gui import create_main_window, show_send_frame

setup_logging()
logger = get_logger(__name__)
ensure_runtime_assets()


def build_app(root: tk.Tk) -> None:
    """Khởi tạo giao diện chính, thanh Menu và phím tắt toàn cục trên root."""
    root.title("Gửi Dữ Liệu & Báo Cáo Khách Hàng — MonthlyDataApp")
    root.geometry("1220x660")
    root.minsize(980, 560)
    root.configure(bg=BG_COLOR)
    apply_app_theme(root)

    icon_path = get_asset_path("CollecterData", "LogoMabuchiWhite.png")
    if icon_path.exists():
        try:
            icon = tk.PhotoImage(file=str(icon_path))
            root.iconphoto(True, icon)
            root._app_icon = icon
        except tk.TclError as exc:
            logger.warning("Cannot load icon %s: %s", icon_path, exc)

    def _force_clean_shutdown():
        try:
            root.quit()
        except tk.TclError:
            pass
        try:
            if root.winfo_exists():
                root.destroy()
        except tk.TclError:
            pass

    def on_exit():
        if messagebox.askokcancel("Thoát ứng dụng", "Bạn có chắc chắn muốn thoát chương trình?", parent=root):
            _force_clean_shutdown()

    root.protocol("WM_DELETE_WINDOW", on_exit)
    root._force_clean_shutdown = _force_clean_shutdown

    menu_font = (FONT_FAMILY, 10)
    menu_bar = tk.Menu(root, font=menu_font)
    root.config(menu=menu_bar)

    file_menu = tk.Menu(menu_bar, tearoff=0, font=menu_font)
    menu_bar.add_cascade(label="File", menu=file_menu)
    file_menu.add_command(label="Danh mục Data gửi mail...", command=lambda: open_data_window(root))
    file_menu.add_command(label="Danh mục Email khách hàng...", command=lambda: open_email_window(root))
    file_menu.add_separator()
    def _sync_master_from_menu():
        def _after_menu_sync(_rep):
            if send_state.send_frame and send_state.send_frame.winfo_exists() and send_state.period:
                refresh_send_period_data(send_state.period, None)

        sync_from_master_excel_dialog(root, on_done=_after_menu_sync)

    file_menu.add_command(
        label="⚡ Đồng bộ 1-Click từ Excel Tổng...",
        command=_sync_master_from_menu,
    )
    file_menu.add_command(
        label="📥 Xuất File Excel Mẫu...",
        command=lambda: open_template_picker_dialog(root),
    )
    file_menu.add_separator()
    file_menu.add_command(label="Thoát", command=on_exit)

    send_menu = tk.Menu(menu_bar, tearoff=0, font=menu_font)
    menu_bar.add_cascade(label="Gửi dữ liệu", menu=send_menu)
    send_menu.add_command(label="Email Kỳ Tháng (MONTH)", command=lambda: show_send_frame(root, "MONTH"))
    send_menu.add_command(label="Email Kỳ Tuần (WEEK)", command=lambda: show_send_frame(root, "WEEK"))
    send_menu.add_command(label="Email Kỳ Ngày / Order (DAY)", command=lambda: show_send_frame(root, "DAY"))

    monthly_menu = tk.Menu(menu_bar, tearoff=0, font=menu_font)
    menu_bar.add_cascade(label="Gửi Monthly", menu=monthly_menu)
    monthly_menu.add_command(
        label="Danh mục Data Monthly...",
        command=lambda: open_data_montly_window(root),
    )
    monthly_menu.add_command(
        label="Gửi Monthly Data...",
        command=lambda: open_gui_monthly_data(root, parent_window=root),
    )

    register_global_shortcuts(root, lambda: open_config_window(root))

    btn_email_month, btn_email_week, btn_email_day, btn_monthly = create_main_window(root)
    btn_email_month.config(command=lambda: show_send_frame(root, "MONTH"))
    btn_email_week.config(command=lambda: show_send_frame(root, "WEEK"))
    btn_email_day.config(command=lambda: show_send_frame(root, "DAY"))
    btn_monthly.config(command=lambda: open_gui_monthly_data(root, parent_window=root))


def main():
    root = tk.Tk()
    build_app(root)
    root.after(50, root.focus_force)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        if hasattr(root, "_force_clean_shutdown"):
            root._force_clean_shutdown()
    finally:
        try:
            if root.winfo_exists():
                root.destroy()
        except Exception:
            pass
    sys.exit(0)


if __name__ == "__main__":
    main()
