from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ult.common.excel_studio import (
    open_template_picker_dialog,
    sync_from_master_excel_dialog,
)
from ult.common.admin_auth import MIN_PASSWORD_LENGTH, check_admin_password, set_admin_password
from ult.common.io_utils import clean_path_str, load_json_safe, normalize_email_addresses, save_json_safe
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

OUTLOOK_MODE_PAIRS = (
    ("Lưu vào Nháp (Drafts)", "save"),
    ("Mở cửa sổ xem trước (Display)", "display"),
    ("Gửi ngay (Send)", "send"),
)
OUTLOOK_MODE_LABELS = [lbl for lbl, _ in OUTLOOK_MODE_PAIRS]

_active_password_window = None


def outlook_mode_code_to_label(code: str) -> str:
    norm = str(code or "save").strip().lower()
    for lbl, c in OUTLOOK_MODE_PAIRS:
        if c == norm:
            return lbl
    return OUTLOOK_MODE_PAIRS[0][0]


def outlook_mode_label_to_code(label: str) -> str:
    norm = str(label or "").strip().lower()
    for lbl, c in OUTLOOK_MODE_PAIRS:
        if lbl.lower() == norm or c == norm:
            return c
    return "save"


def _get_send_config_path() -> str:
    return str(get_datasetc_dir("config", "ConfigSendEmail.json"))


def _get_monthly_config_path() -> str:
    return str(get_datasetc_dir("config", "ConfigMontlyData.json"))


def load_config() -> dict:
    """Đọc cấu hình gửi email từ ConfigSendEmail.json kèm giá trị mặc định an toàn."""
    cfg = load_json_safe(_get_send_config_path(), default={})
    cfg.setdefault("data_origin_path", "")
    cfg.setdefault("data_temp_path", "")
    cfg.setdefault("data_file_path", "")
    cfg.setdefault("cc_email", "p.baoph.sgc@mabuchi-motor.com")
    cfg.setdefault("outlook_send_mode", "save")
    cfg.setdefault("last_map_erp_file", "")
    cfg.setdefault("last_kjs_file", "")
    cfg.setdefault("last_master_excel_path", "")
    return cfg


def save_config(config: dict) -> None:
    """Lưu cấu hình gửi email vào ConfigSendEmail.json chuẩn UTF-8."""
    save_json_safe(_get_send_config_path(), config, indent=4)


def load_monthly_config() -> dict:
    """Đọc cấu hình Monthly Data từ ConfigMontlyData.json kèm giá trị mặc định."""
    cfg = load_json_safe(_get_monthly_config_path(), default={})
    cfg.setdefault("tempt_path", "")
    cfg.setdefault("origin_path", "")
    cfg.setdefault("excel_path", "")
    cfg.setdefault("last_kjs_path", "")
    return cfg


def save_monthly_config(config: dict) -> None:
    """Lưu cấu hình Monthly Data vào ConfigMontlyData.json chuẩn UTF-8."""
    save_json_safe(_get_monthly_config_path(), config, indent=4)


def open_config_window(root, event=None):
    """Mở cửa sổ nhập mật khẩu để vào Config (có bảo vệ singleton)."""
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
    password_window.title("Xác Thực Cấu Hình")
    password_window.geometry("370x190")
    password_window.resizable(False, False)
    password_window.configure(bg=BG_COLOR)
    _active_password_window = password_window

    def _clear_singleton(evt=None):
        global _active_password_window
        if evt is None or evt.widget is password_window:
            _active_password_window = None

    password_window.bind("<Destroy>", _clear_singleton, add="+")

    card = create_card_frame(password_window, padx=18, pady=14)
    card.pack(fill="both", expand=True, padx=12, pady=12)

    tk.Label(
        card,
        text="Nhập mật khẩu quản trị (Config):",
        font=(FONT_FAMILY, 11, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(pady=(2, 8), anchor="w")

    entry_password = tk.Entry(
        card,
        show="*",
        font=(FONT_FAMILY, 11),
        relief="solid",
        bd=1,
    )
    entry_password.pack(fill="x", ipady=4)
    password_window._entry_password = entry_password

    def _submit():
        check_password(root, entry_password.get(), password_window)

    btn_frame = tk.Frame(card, bg=CARD_BG)
    btn_frame.pack(pady=(14, 0))
    create_modern_button(btn_frame, "Xác nhận", _submit, variant="primary", padx=18, pady=6).pack(
        side=tk.LEFT, padx=6
    )
    create_modern_button(
        btn_frame,
        "Hủy",
        password_window.destroy,
        variant="neutral",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=6)

    make_modal(password_window, root)
    center_window(password_window, root)
    bind_dialog_keys(password_window, on_submit=_submit, on_cancel=password_window.destroy)
    entry_password.focus_set()
    return "break"


def check_password(root, password, window, show_errors: bool = True) -> bool:
    """Kiểm tra mật khẩu Admin (PBKDF2, chống dò 5 lần sai -> khóa 60 giây)."""
    ok, msg = check_admin_password(password)
    if ok:
        if window is not None and window.winfo_exists():
            window.destroy()
        show_config_window(root)
        return True

    parent_win = window if window is not None and window.winfo_exists() else root
    if show_errors:
        messagebox.showerror("Sai mật khẩu", msg, parent=parent_win)
    if window is not None and window.winfo_exists():
        entry_ref = getattr(window, "_entry_password", None)
        if entry_ref is not None and entry_ref.winfo_exists():
            entry_ref.delete(0, tk.END)
            entry_ref.focus_set()
    return False


def open_change_password_dialog(root):
    """Hộp thoại đổi mật khẩu Admin (lưu PBKDF2 hash vào DATASETC/config/admin.json)."""
    win = tk.Toplevel(root)
    win.title("Đổi Mật Khẩu Admin")
    win.resizable(False, False)
    win.configure(bg=BG_COLOR)

    card = create_card_frame(win, padx=20, pady=16)
    card.pack(fill="both", expand=True, padx=12, pady=12)
    tk.Label(card, text="🔑 Đổi mật khẩu quản trị", font=(FONT_FAMILY, 12, "bold"), bg=CARD_BG,
             fg=TEXT_PRIMARY).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

    entries = {}
    for r, (key, label) in enumerate(
        (("old", "Mật khẩu hiện tại:"), ("new", "Mật khẩu mới:"), ("confirm", "Nhập lại mật khẩu mới:")), start=1
    ):
        tk.Label(card, text=label, font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(row=r, column=0, sticky="w", pady=5)
        ent = tk.Entry(card, show="*", width=28, font=(FONT_FAMILY, 10), relief="solid", bd=1)
        ent.grid(row=r, column=1, sticky="ew", padx=(10, 0), pady=5, ipady=3)
        entries[key] = ent
    tk.Label(
        card,
        text=f"Tối thiểu {MIN_PASSWORD_LENGTH} ký tự. Quên mật khẩu: xóa DATASETC/config/admin.json để về mặc định.",
        font=(FONT_FAMILY, 8),
        bg=CARD_BG,
        fg=TEXT_MUTED,
    ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _submit():
        new_pw = entries["new"].get()
        if new_pw != entries["confirm"].get():
            messagebox.showerror("Không khớp", "Mật khẩu mới nhập lại không khớp!", parent=win)
            return
        ok, msg = set_admin_password(entries["old"].get(), new_pw)
        if ok:
            messagebox.showinfo("Thành công", msg, parent=win)
            win.destroy()
        else:
            messagebox.showerror("Không thể đổi mật khẩu", msg, parent=win)
            entries["old"].delete(0, tk.END)
            entries["old"].focus_set()

    btns = tk.Frame(card, bg=CARD_BG)
    btns.grid(row=5, column=0, columnspan=2, pady=(14, 0))
    create_modern_button(btns, "✓ Đổi mật khẩu", _submit, variant="primary", padx=16, pady=6).pack(side=tk.LEFT, padx=6)
    create_modern_button(btns, "Hủy", win.destroy, variant="neutral", padx=16, pady=6).pack(side=tk.LEFT, padx=6)

    make_modal(win, root)
    center_window(win, root)
    bind_dialog_keys(win, on_submit=_submit, on_cancel=win.destroy)
    entries["old"].focus_set()
    win._entries = entries
    win._submit = _submit
    return win


def show_config_window(root):
    """Mở cửa sổ chọn phân hệ cấu hình."""
    from ult.FileMontlyData.Guidle.GuiMontlyData import open_config_monthly_window

    config_window = tk.Toplevel(root)
    config_window.title("Cấu Hình Hệ Thống")
    config_window.geometry("460x430")
    config_window.resizable(False, False)
    config_window.configure(bg=BG_COLOR)

    def _open_email_cfg():
        config_window.destroy()
        show_email_config_window(root)

    def _open_monthly_cfg():
        config_window.destroy()
        open_config_monthly_window(root)

    def _open_flow_designer():
        from ult.common.flow_designer import open_flow_designer

        config_window.destroy()
        open_flow_designer(root)

    def _open_change_password():
        config_window.destroy()
        open_change_password_dialog(root)

    card = create_card_frame(config_window, padx=24, pady=20)
    card.pack(fill="both", expand=True, padx=16, pady=16)

    tk.Label(
        card,
        text="Chọn Phân Hệ Cấu Hình",
        font=(FONT_FAMILY, 13, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(pady=(0, 6))

    tk.Label(
        card,
        text="Thiết lập thư mục dữ liệu, chế độ gửi Outlook, Email CC và đồng bộ Excel.",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
    ).pack(pady=(0, 14))

    create_modern_button(
        card,
        "✉   Config Gửi Email Khách Hàng",
        _open_email_cfg,
        variant="primary",
        font_size=11,
        pady=9,
    ).pack(fill="x", pady=5)

    create_modern_button(
        card,
        "📊  Config Monthly Data",
        _open_monthly_cfg,
        variant="purple",
        font_size=11,
        pady=9,
    ).pack(fill="x", pady=5)

    create_modern_button(
        card,
        "🧩  Thiết kế luồng xử lý",
        _open_flow_designer,
        variant="teal",
        font_size=11,
        pady=9,
    ).pack(fill="x", pady=5)

    create_modern_button(
        card,
        "🔑  Đổi mật khẩu Admin",
        _open_change_password,
        variant="warning",
        font_size=11,
        pady=9,
    ).pack(fill="x", pady=5)

    create_modern_button(
        card,
        "Đóng",
        config_window.destroy,
        variant="neutral",
        font_size=10,
        pady=7,
    ).pack(fill="x", pady=(10, 0))

    make_modal(config_window, root)
    center_window(config_window, root)
    bind_dialog_keys(config_window, on_cancel=config_window.destroy)


def show_email_config_window(root):
    """Mở cửa sổ cấu hình Gửi Email Khách Hàng."""
    from ult.SendEmail.File.Data.file_data import open_data_window
    from ult.SendEmail.File.email import open_email_window

    email_config_window = tk.Toplevel(root)
    email_config_window.title("Config Gửi Email Khách Hàng")
    email_config_window.geometry("860x450")
    email_config_window.minsize(760, 420)
    email_config_window.configure(bg=BG_COLOR)

    config = load_config()

    card = create_card_frame(email_config_window, padx=20, pady=16)
    card.pack(fill="both", expand=True, padx=14, pady=(14, 8))
    card.columnconfigure(1, weight=1)

    tk.Label(
        card,
        text="Thiết Lập Đường Dẫn & Chế Độ Gửi Outlook",
        font=(FONT_FAMILY, 12, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))

    # Row 1: Data gốc
    tk.Label(card, text="Thư mục Data gốc (PDF):", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=1, column=0, sticky="w", pady=7
    )
    entry_origin = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_origin.grid(row=1, column=1, sticky="ew", padx=10, pady=7, ipady=3)
    entry_origin.insert(0, config.get("data_origin_path", ""))
    create_modern_button(
        card,
        "Chọn thư mục",
        lambda: select_folder(entry_origin, parent=email_config_window),
        variant="primary",
        padx=12,
        pady=5,
    ).grid(row=1, column=2, sticky="ew", pady=7)

    # Row 2: Data tạm
    tk.Label(card, text="Thư mục Data tạm:", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=2, column=0, sticky="w", pady=7
    )
    entry_temp = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_temp.grid(row=2, column=1, sticky="ew", padx=10, pady=7, ipady=3)
    entry_temp.insert(0, config.get("data_temp_path", ""))
    create_modern_button(
        card,
        "Chọn thư mục",
        lambda: select_folder(entry_temp, parent=email_config_window),
        variant="primary",
        padx=12,
        pady=5,
    ).grid(row=2, column=2, sticky="ew", pady=7)

    # Row 3: File Excel Tổng 2 Sheet
    tk.Label(card, text="File Excel Tổng (2 Sheet):", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=3, column=0, sticky="w", pady=7
    )
    entry_master = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_master.grid(row=3, column=1, sticky="ew", padx=10, pady=7, ipady=3)
    entry_master.insert(
        0, config.get("last_master_excel_path") or config.get("data_file_path", "")
    )
    create_modern_button(
        card,
        "Chọn File Excel",
        lambda: select_file(entry_master, parent=email_config_window),
        variant="primary",
        padx=12,
        pady=5,
    ).grid(row=3, column=2, sticky="ew", pady=7)

    # Row 4: Email CC
    tk.Label(card, text="Email CC mặc định (;):", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=4, column=0, sticky="w", pady=7
    )
    entry_cc = tk.Entry(card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_cc.grid(row=4, column=1, sticky="ew", padx=10, pady=7, ipady=3)
    entry_cc.insert(0, config.get("cc_email", "p.baoph.sgc@mabuchi-motor.com"))
    tk.Label(
        card,
        text="(Trống = không CC)",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
    ).grid(row=4, column=2, sticky="w", pady=7)

    # Row 5: Chế độ Outlook mặc định
    tk.Label(card, text="Chế độ Outlook mặc định:", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).grid(
        row=5, column=0, sticky="w", pady=7
    )
    mode_var = tk.StringVar(
        value=outlook_mode_code_to_label(config.get("outlook_send_mode", "save"))
    )
    mode_cb = ttk.Combobox(
        card,
        textvariable=mode_var,
        values=OUTLOOK_MODE_LABELS,
        state="readonly",
        font=(FONT_FAMILY, 10),
    )
    mode_cb.grid(row=5, column=1, sticky="w", padx=10, pady=7)

    # Action bar
    action_frame = tk.Frame(email_config_window, bg=BG_COLOR)
    action_frame.pack(fill="x", padx=14, pady=(4, 14))

    def _go_back():
        email_config_window.destroy()
        show_config_window(root)

    def _do_save():
        cfg = load_config()
        cfg["data_origin_path"] = clean_path_str(entry_origin.get())
        cfg["data_temp_path"] = clean_path_str(entry_temp.get())
        master_p = clean_path_str(entry_master.get())
        cfg["data_file_path"] = master_p
        cfg["last_master_excel_path"] = master_p
        cfg["cc_email"] = normalize_email_addresses(entry_cc.get())
        cfg["outlook_send_mode"] = outlook_mode_label_to_code(mode_var.get())
        save_config(cfg)
        messagebox.showinfo(
            "Đã lưu cấu hình",
            "Đã lưu cấu hình Gửi Email Khách Hàng thành công!",
            parent=email_config_window,
        )

    create_modern_button(
        action_frame,
        "⚡ Đồng bộ 1-Click từ Excel Tổng",
        lambda: sync_from_master_excel_dialog(
            email_config_window,
            initial_path=entry_master.get().strip(),
        ),
        variant="warning",
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT, padx=(0, 6))

    create_modern_button(
        action_frame,
        "📥 Xuất Excel Mẫu",
        lambda: open_template_picker_dialog(email_config_window),
        variant="teal",
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT, padx=6)

    create_modern_button(
        action_frame,
        "Quản lý Data",
        lambda: open_data_window(email_config_window),
        variant="subtle",
        padx=12,
        pady=7,
    ).pack(side=tk.LEFT, padx=4)

    create_modern_button(
        action_frame,
        "Quản lý Email",
        lambda: open_email_window(email_config_window),
        variant="subtle",
        padx=12,
        pady=7,
    ).pack(side=tk.LEFT, padx=4)

    create_modern_button(
        action_frame,
        "Quay lại",
        _go_back,
        variant="neutral",
        padx=16,
        pady=7,
    ).pack(side=tk.RIGHT, padx=(6, 0))

    create_modern_button(
        action_frame,
        "✓ Lưu Cấu Hình",
        _do_save,
        variant="success",
        padx=18,
        pady=7,
    ).pack(side=tk.RIGHT, padx=6)

    make_modal(email_config_window, root)
    center_window(email_config_window, root)
    bind_dialog_keys(email_config_window, on_cancel=_go_back)
    entry_origin.focus_set()


def select_folder(entry, parent=None):
    """Chọn thư mục và cập nhật entry."""
    init_dir = entry.get().strip()
    folder_path = filedialog.askdirectory(
        title="Chọn thư mục",
        initialdir=init_dir if init_dir else None,
        parent=parent,
    )
    if folder_path:
        entry.delete(0, tk.END)
        entry.insert(0, folder_path)


def select_file(entry, parent=None):
    """Chọn file Excel và cập nhật entry."""
    file_path = filedialog.askopenfilename(
        title="Chọn file Excel",
        filetypes=[("Excel files", "*.xlsx *.xlsm *.xls *.xlsb"), ("All files", "*.*")],
        parent=parent,
    )
    if file_path:
        entry.delete(0, tk.END)
        entry.insert(0, file_path)
