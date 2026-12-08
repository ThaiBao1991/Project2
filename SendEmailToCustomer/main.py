from ult.common.paths import (
    ensure_runtime_assets,
    get_asset_path,
    get_logger,
    setup_logging,
)

setup_logging()
logger = get_logger(__name__)
ensure_runtime_assets()

import tkinter as tk
from tkinter import messagebox

from ult.common.ui_utils import BG_COLOR, apply_app_theme, register_global_shortcuts
from ult.SendEmail.Guidle.gui import create_main_window, show_send_frame
from ult.SendEmail.Guidle.config import open_config_window
from ult.SendEmail.File.Data.file_data import open_data_window
from ult.SendEmail.File.email import open_email_window
from ult.FileMontlyData.Guidle.GuiMontlyData import open_gui_monthly_data
from ult.FileMontlyData.File.file_data_montlydata import open_data_montly_window


def main():
    root = tk.Tk()
    root.title("Gửi Dữ Liệu Khách Hàng")
    root.geometry("1200x600")
    root.minsize(960, 560)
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
    else:
        logger.info("Icon file not found at %s; using default window icon.", icon_path)

    def on_exit():
        if messagebox.askokcancel("Thoát", "Bạn có chắc chắn muốn thoát?", parent=root):
            try:
                root.quit()
            except tk.TclError:
                pass
            try:
                root.destroy()
            except tk.TclError:
                pass

    root.protocol("WM_DELETE_WINDOW", on_exit)

    menu_bar = tk.Menu(root)
    root.config(menu=menu_bar)

    file_menu = tk.Menu(menu_bar, tearoff=0)
    menu_bar.add_cascade(label="File", menu=file_menu)
    file_menu.add_command(label="Data", command=lambda: open_data_window(root))
    file_menu.add_command(label="Email", command=lambda: open_email_window(root))
    file_menu.add_separator()
    file_menu.add_command(label="Exit", command=on_exit)

    send_menu = tk.Menu(menu_bar, tearoff=0)
    menu_bar.add_cascade(label="Gửi dữ liệu", menu=send_menu)
    send_menu.add_command(label="Email Tháng", command=lambda: show_send_frame(root, "Tháng"))
    send_menu.add_command(label="Email Ngày", command=lambda: show_send_frame(root, "Ngày"))
    send_menu.add_command(label="Email Tuần", command=lambda: show_send_frame(root, "Tuần"))

    monthly_menu = tk.Menu(menu_bar, tearoff=0)
    menu_bar.add_cascade(label="Gửi Monthly", menu=monthly_menu)
    monthly_menu.add_command(label="Data Montly", command=lambda: open_data_montly_window(root))
    monthly_menu.add_command(label="Gửi Monthly Data", command=lambda: open_gui_monthly_data(root))

    register_global_shortcuts(root, lambda: open_config_window(root))

    btn_email_month, btn_email_week, btn_email_day, btn_monthly = create_main_window(root)
    btn_email_month.config(command=lambda: show_send_frame(root, "MONTH"))
    btn_email_week.config(command=lambda: show_send_frame(root, "WEEK"))
    btn_email_day.config(command=lambda: show_send_frame(root, "DAY"))
    btn_monthly.config(command=lambda: open_gui_monthly_data(root, parent_window=root))

    root.after(50, root.focus_force)
    root.mainloop()


if __name__ == "__main__":
    main()
