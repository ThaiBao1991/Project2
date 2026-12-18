from __future__ import annotations

import datetime
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import pandas as pd

from ult.common.excel_studio import (
    EXCEL_CSV_FILETYPES,
    export_excel_template,
    open_template_picker_dialog,
    sync_from_master_excel_dialog,
)
from ult.common.io_utils import clean_path_str, clean_text, load_json_safe, standardize_period
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.pipeline import (
    date_filter_status,
    format_ui_date,
    get_pipeline,
    parse_ui_date,
    pipeline_id_for_period,
)
from ult.common.ui_utils import (
    BG_COLOR,
    CARD_BG,
    CheckboxTreeviewController,
    FONT_FAMILY,
    HEADER_BG,
    HEADER_FG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    ask_execution_scope_dialog,
    attach_quick_search_bar,
    bind_dialog_keys,
    center_window,
    create_card_frame,
    create_modern_button,
    export_table_status_dialog,
    make_modal,
    open_filter_dialog,
    run_background_task,
)

from . import state
from .config import (
    OUTLOOK_MODE_LABELS,
    load_config,
    outlook_mode_code_to_label,
)
from .data import (
    DISPLAY_COLUMNS,
    compute_send_source_preview,
    get_status_csv_path,
    get_zip_dir,
    gui_du_lieu,
    initialize_data,
    lot_entry_matches_month,
    nen_du_lieu,
    prepare_source_work_file,
    remove_selected_session_rows,
    reset_status,
    send_all_data,
    send_selected_data,
    update_data,
    update_table,
)

logger = get_logger(__name__)

COLUMN_WIDTHS = {
    "SS": 135,
    "Mã hàng": 85,
    "MSKH": 95,
    "Đối tượng gửi dữ liệu": 115,
    "Nguồn dữ liệu": 115,
    "Yêu cầu đặc biệt khi gửi dữ liệu": 220,
    "Part Number": 115,
    "Gui_DL": 80,
    "Nơi nhận dữ liệu": 145,
    "DUNG LƯỢNG 1 LẦN GỬI": 110,
    "Status": 150,
}


def create_main_window(root):
    """Dựng màn hình chính Modern Clean với Header & 2 Card nghiệp vụ."""
    from ult.FileMontlyData.File.file_data_montlydata import open_data_montly_window
    from ult.SendEmail.File.Data.file_data import open_data_window
    from ult.SendEmail.File.email import open_email_window

    main_frame = tk.Frame(root, bg=BG_COLOR)
    main_frame.pack(fill="both", expand=True)
    state.main_frame = main_frame

    # Top Hero Banner
    hero = tk.Frame(main_frame, bg=HEADER_BG, padx=26, pady=16)
    hero.pack(fill="x")

    title_box = tk.Frame(hero, bg=HEADER_BG)
    title_box.pack(side=tk.LEFT)
    tk.Label(
        title_box,
        text="HỆ THỐNG GỬI DỮ LIỆU & BÁO CÁO KHÁCH HÀNG",
        font=(FONT_FAMILY, 15, "bold"),
        bg=HEADER_BG,
        fg=HEADER_FG,
        anchor="w",
    ).pack(anchor="w")
    tk.Label(
        title_box,
        text="Tự động lọc Lot MAP-ERP / KJS • Nén PDF thông minh • Chia gói ZIP • Outlook & Monthly Excel COM",
        font=(FONT_FAMILY, 9),
        bg=HEADER_BG,
        fg="#cbd5e1",
        anchor="w",
    ).pack(anchor="w", pady=(2, 0))

    quick_box = tk.Frame(hero, bg=HEADER_BG)
    quick_box.pack(side=tk.RIGHT)

    create_modern_button(
        quick_box,
        "⚡ Đồng bộ Excel Tổng",
        lambda: sync_from_master_excel_dialog(root),
        variant="warning",
        font_size=10,
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT, padx=5)

    create_modern_button(
        quick_box,
        "📥 Xuất Excel Mẫu",
        lambda: open_template_picker_dialog(root),
        variant="teal",
        font_size=10,
        padx=14,
        pady=7,
    ).pack(side=tk.LEFT, padx=(5, 0))

    # Body 2 Cards
    cards_wrap = tk.Frame(main_frame, bg=BG_COLOR, padx=28, pady=24)
    cards_wrap.pack(fill="both", expand=True)
    cards_wrap.columnconfigure(0, weight=1, uniform="home_cards")
    cards_wrap.columnconfigure(1, weight=1, uniform="home_cards")
    cards_wrap.rowconfigure(0, weight=1)

    # Card 1: Gửi Email Khách Hàng
    card_email = create_card_frame(cards_wrap, padx=26, pady=22)
    card_email.grid(row=0, column=0, sticky="nsew", padx=(0, 14))

    tk.Label(
        card_email,
        text="✉  Gửi Email Khách Hàng",
        font=(FONT_FAMILY, 14, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        card_email,
        text="Lọc Lot theo chu kỳ, tự động nén giảm dung lượng PDF, chia gói ZIP theo Max MB và lưu Nháp / gửi qua Microsoft Outlook.",
        font=(FONT_FAMILY, 10),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
        justify="left",
        wraplength=460,
    ).pack(fill="x", pady=(4, 18))

    btn_email_month = create_modern_button(
        card_email,
        "Gửi Email Kỳ Tháng (MONTH)",
        variant="primary",
        font_size=12,
        pady=11,
    )
    btn_email_week = create_modern_button(
        card_email,
        "Gửi Email Kỳ Tuần (WEEK / GROUP SESSION)",
        variant="success",
        font_size=12,
        pady=11,
    )
    btn_email_day = create_modern_button(
        card_email,
        "Gửi Email Kỳ Ngày / Order (DAY)",
        variant="warning",
        font_size=12,
        pady=11,
    )

    btn_email_month.pack(fill="x", pady=6)
    btn_email_week.pack(fill="x", pady=6)
    btn_email_day.pack(fill="x", pady=6)

    sub_email_bar = tk.Frame(card_email, bg=CARD_BG)
    sub_email_bar.pack(fill="x", pady=(16, 0))
    create_modern_button(
        sub_email_bar,
        "📋 Danh mục Data",
        lambda: open_data_window(root),
        variant="subtle",
        font_size=10,
        pady=6,
    ).pack(side=tk.LEFT, fill="x", expand=True, padx=(0, 6))
    create_modern_button(
        sub_email_bar,
        "👥 Danh mục Email KH",
        lambda: open_email_window(root),
        variant="subtle",
        font_size=10,
        pady=6,
    ).pack(side=tk.LEFT, fill="x", expand=True, padx=(6, 0))

    # Card 2: Gửi Monthly Data
    card_monthly = create_card_frame(cards_wrap, padx=26, pady=22)
    card_monthly.grid(row=0, column=1, sticky="nsew", padx=(14, 0))

    tk.Label(
        card_monthly,
        text="📊  Báo Cáo Monthly Data",
        font=(FONT_FAMILY, 14, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        card_monthly,
        text="Đối chiếu dữ liệu KJS theo tháng, tự động điền Lot / Order / Qty và dọn dòng lỗi trên file .xls & .xlsx (CANON, HP, DENSO) giữ nguyên 100% công thức & biểu đồ.",
        font=(FONT_FAMILY, 10),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
        justify="left",
        wraplength=460,
    ).pack(fill="x", pady=(4, 18))

    btn_monthly = create_modern_button(
        card_monthly,
        "Mở Phân Hệ Gửi Monthly Data",
        variant="purple",
        font_size=12,
        pady=12,
    )
    btn_monthly.pack(fill="x", pady=6)

    create_modern_button(
        card_monthly,
        "📑 Quản lý Danh mục Data Monthly",
        lambda: open_data_montly_window(root),
        variant="subtle",
        font_size=10,
        pady=8,
    ).pack(fill="x", pady=(10, 4))

    footer = tk.Frame(main_frame, bg=BG_COLOR, padx=28, pady=8)
    footer.pack(fill="x")
    tk.Label(
        footer,
        text="Tìm kiếm nhanh trên mọi bảng: Ctrl+F",
        font=(FONT_FAMILY, 9),
        bg=BG_COLOR,
        fg=TEXT_MUTED,
    ).pack(side=tk.LEFT)

    return btn_email_month, btn_email_week, btn_email_day, btn_monthly


def _open_folder_safe(folder_path: str | Path, parent=None):
    p = Path(folder_path) if folder_path else None
    if p and p.exists():
        try:
            os.startfile(str(p))
            return
        except OSError as exc:
            messagebox.showerror("Lỗi", f"Không thể mở thư mục:\n{p}\n{exc}", parent=parent)
            return
    messagebox.showinfo("Thông báo", f"Thư mục chưa tồn tại:\n{folder_path}", parent=parent)


def _describe_remembered_source(file_path: str, mode: str) -> str:
    if not file_path:
        return "Chưa chọn"
    p = Path(file_path)
    if not p.is_file():
        return "File cũ không còn tồn tại"
    work_csv = get_datasetc_dir("Data by classification", f"data_work_{mode}.csv")
    if work_csv.is_file() and work_csv.stat().st_mtime >= p.stat().st_mtime:
        try:
            # Đếm dòng cực nhanh không nạp toàn bộ vào RAM
            with work_csv.open("rb") as fh:
                lines = max(0, sum(1 for _ in fh) - 1)
            return f"✓ Sẵn sàng ({lines:,} dòng)"
        except OSError:
            pass
    size_kb = p.stat().st_size / 1024.0
    return f"✓ Đã chọn ({size_kb:,.0f} KB)"


def show_send_frame(root, period):
    """Hiển thị màn hình Gửi Dữ Liệu theo kỳ (MONTH / WEEK / DAY)."""
    if state.send_frame and state.send_frame.winfo_exists():
        state.send_frame.pack_forget()
        state.send_frame.destroy()
        state.send_frame = None
    if state.main_frame and state.main_frame.winfo_exists():
        state.main_frame.pack_forget()

    if state.month_year_var is None:
        state.month_year_var = tk.StringVar(value=datetime.datetime.now().strftime("%m/%Y"))

    try:
        root.state("zoomed")
    except tk.TclError:
        pass

    period_code = standardize_period(period)
    state.current_period = tk.StringVar(value=period_code)
    state.period = period_code
    state.row_count_var = tk.StringVar(value="")
    initialize_data(period_code)

    cfg = load_config()
    state.outlook_mode_var = tk.StringVar(
        value=outlook_mode_code_to_label(cfg.get("outlook_send_mode", "save"))
    )

    send_frame = tk.Frame(root, bg=BG_COLOR)
    send_frame.pack(fill="both", expand=True)
    state.send_frame = send_frame

    # --- Top Navigation Bar ---
    nav_bar = tk.Frame(send_frame, bg=HEADER_BG, padx=18, pady=10)
    nav_bar.pack(fill="x")

    create_modern_button(
        nav_bar,
        "← Trang chủ",
        back_to_main,
        variant="danger",
        font_size=10,
        padx=14,
        pady=5,
    ).pack(side=tk.LEFT)

    period_titles = {
        "MONTH": "GỬI EMAIL KỲ THÁNG (MONTH)",
        "WEEK": "GỬI EMAIL KỲ TUẦN (WEEK & GROUP SESSION)",
        "DAY": "GỬI EMAIL KỲ NGÀY / ORDER (DAY & ORDER)",
    }
    tk.Label(
        nav_bar,
        text=period_titles.get(period_code, f"GỬI DỮ LIỆU ({period_code})"),
        font=(FONT_FAMILY, 13, "bold"),
        bg=HEADER_BG,
        fg=HEADER_FG,
    ).pack(side=tk.LEFT, padx=16)

    create_modern_button(
        nav_bar,
        "📥 Xuất Excel Mẫu",
        lambda: open_template_picker_dialog(root),
        variant="teal",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.RIGHT, padx=(6, 0))

    create_modern_button(
        nav_bar,
        "⚡ Đồng bộ Excel Tổng",
        lambda: sync_from_master_excel_dialog(
            root,
            on_done=lambda _rep: update_data(period_code, root),
        ),
        variant="warning",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.RIGHT, padx=6)

    create_modern_button(
        nav_bar,
        f"🗜 Mở Thư Mục ZIP ({period_code})",
        lambda: _open_folder_safe(get_zip_dir(period_code), parent=root),
        variant="neutral",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.RIGHT, padx=6)

    create_modern_button(
        nav_bar,
        "📂 Mở Thư Mục Tạm",
        lambda: _open_folder_safe(load_config().get("data_temp_path", ""), parent=root),
        variant="neutral",
        font_size=9,
        padx=12,
        pady=5,
    ).pack(side=tk.RIGHT, padx=6)

    # --- Source Files & Options Card ---
    src_card = create_card_frame(send_frame, padx=14, pady=10)
    src_card.pack(fill="x", padx=14, pady=(10, 6))
    src_card.columnconfigure(1, weight=1)

    state.map_status_var = tk.StringVar(value="Chưa chọn")
    state.kjs_status_var = tk.StringVar(value="Chưa chọn")

    # Row 0: MAP-ERP
    tk.Label(
        src_card,
        text="File nguồn MAP-ERP:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).grid(row=0, column=0, sticky="w", pady=4)

    entry_file = tk.Entry(src_card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_file.grid(row=0, column=1, sticky="ew", padx=8, pady=4, ipady=3)
    state.entry_file = entry_file
    last_erp = cfg.get("last_map_erp_file", "")
    if last_erp and os.path.isfile(last_erp):
        entry_file.insert(0, last_erp)
    state.map_status_var.set(_describe_remembered_source(entry_file.get().strip(), "MAP_ERP"))

    tk.Label(
        src_card,
        textvariable=state.map_status_var,
        font=(FONT_FAMILY, 9, "bold"),
        bg=CARD_BG,
        fg="#15803d",
        width=24,
        anchor="w",
    ).grid(row=0, column=2, sticky="w", padx=4)

    erp_btns = tk.Frame(src_card, bg=CARD_BG)
    erp_btns.grid(row=0, column=3, sticky="e", pady=4)
    create_modern_button(
        erp_btns,
        "Chọn File",
        lambda: chon_file_nguon("MAP_ERP", entry_file, state.map_status_var, root),
        variant="primary",
        font_size=9,
        padx=12,
        pady=4,
    ).pack(side=tk.LEFT, padx=(0, 4))
    create_modern_button(
        erp_btns,
        "Xóa",
        lambda: _clear_source_entry(entry_file, state.map_status_var),
        variant="subtle",
        font_size=9,
        padx=8,
        pady=4,
    ).pack(side=tk.LEFT, padx=(0, 4))
    create_modern_button(
        erp_btns,
        "Mẫu ERP",
        lambda: export_excel_template(root, "map_erp_sample"),
        variant="teal",
        font_size=9,
        padx=8,
        pady=4,
    ).pack(side=tk.LEFT)

    # Row 1: KJS
    tk.Label(
        src_card,
        text="File nguồn KJS:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).grid(row=1, column=0, sticky="w", pady=4)

    entry_file_kjs = tk.Entry(src_card, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_file_kjs.grid(row=1, column=1, sticky="ew", padx=8, pady=4, ipady=3)
    state.entry_file_kjs = entry_file_kjs
    last_kjs = cfg.get("last_kjs_file", "")
    if last_kjs and os.path.isfile(last_kjs):
        entry_file_kjs.insert(0, last_kjs)
    state.kjs_status_var.set(_describe_remembered_source(entry_file_kjs.get().strip(), "KJS"))

    tk.Label(
        src_card,
        textvariable=state.kjs_status_var,
        font=(FONT_FAMILY, 9, "bold"),
        bg=CARD_BG,
        fg="#15803d",
        width=24,
        anchor="w",
    ).grid(row=1, column=2, sticky="w", padx=4)

    kjs_btns = tk.Frame(src_card, bg=CARD_BG)
    kjs_btns.grid(row=1, column=3, sticky="e", pady=4)
    create_modern_button(
        kjs_btns,
        "Chọn File",
        lambda: chon_file_nguon("KJS", entry_file_kjs, state.kjs_status_var, root),
        variant="primary",
        font_size=9,
        padx=12,
        pady=4,
    ).pack(side=tk.LEFT, padx=(0, 4))
    create_modern_button(
        kjs_btns,
        "Xóa",
        lambda: _clear_source_entry(entry_file_kjs, state.kjs_status_var),
        variant="subtle",
        font_size=9,
        padx=8,
        pady=4,
    ).pack(side=tk.LEFT, padx=(0, 4))
    create_modern_button(
        kjs_btns,
        "Mẫu KJS",
        lambda: export_excel_template(root, "kjs_sample"),
        variant="teal",
        font_size=9,
        padx=8,
        pady=4,
    ).pack(side=tk.LEFT)

    # Row 2: Month/Year + Outlook Mode
    tk.Label(
        src_card,
        text="Tháng / Năm gửi:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).grid(row=2, column=0, sticky="w", pady=(6, 2))

    opts_row = tk.Frame(src_card, bg=CARD_BG)
    opts_row.grid(row=2, column=1, columnspan=3, sticky="ew", padx=8, pady=(6, 2))

    now = datetime.datetime.now()
    saved_my = state.month_year_value or now.strftime("%m/%Y")
    init_m, init_y = saved_my.split("/") if "/" in saved_my else (now.strftime("%m"), str(now.year))

    month_cb = ttk.Combobox(
        opts_row,
        values=[f"{i:02d}" for i in range(1, 13)],
        width=5,
        state="readonly",
    )
    month_cb.set(init_m)
    month_cb.pack(side=tk.LEFT, padx=(0, 6))

    year_cb = ttk.Combobox(
        opts_row,
        values=[str(y) for y in range(now.year - 4, now.year + 4)],
        width=7,
        state="readonly",
    )
    year_cb.set(init_y)
    year_cb.pack(side=tk.LEFT, padx=(0, 20))

    def _sync_month_year(_evt=None):
        val = f"{month_cb.get()}/{year_cb.get()}"
        state.month_year_var.set(val)
        state.month_year_value = val

    month_cb.bind("<<ComboboxSelected>>", _sync_month_year)
    year_cb.bind("<<ComboboxSelected>>", _sync_month_year)
    _sync_month_year()

    tk.Label(
        opts_row,
        text="Chế độ Outlook:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(side=tk.LEFT, padx=(4, 6))

    outlook_cb = ttk.Combobox(
        opts_row,
        textvariable=state.outlook_mode_var,
        values=OUTLOOK_MODE_LABELS,
        width=28,
        state="readonly",
    )
    outlook_cb.pack(side=tk.LEFT)

    tk.Label(
        opts_row,
        text="(Hỗ trợ chạy chỉ với 1 nguồn MAP-ERP hoặc KJS)",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
    ).pack(side=tk.RIGHT)

    # Row 3: Khoảng ngày (Từ ngày – Đến ngày) + huy hiệu Lọc ngày theo luồng xử lý
    tk.Label(
        src_card,
        text="Khoảng ngày dữ liệu:",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).grid(row=3, column=0, sticky="w", pady=(4, 2))

    date_row = tk.Frame(src_card, bg=CARD_BG)
    date_row.grid(row=3, column=1, columnspan=3, sticky="ew", padx=8, pady=(4, 2))
    state.date_from_var = tk.StringVar(value="")
    state.date_to_var = tk.StringVar(value="")
    state.date_badge_var = tk.StringVar(value="")

    tk.Label(date_row, text="Từ ngày", font=(FONT_FAMILY, 9), bg=CARD_BG, fg=TEXT_PRIMARY).pack(side=tk.LEFT)
    entry_from = tk.Entry(date_row, textvariable=state.date_from_var, width=12, font=(FONT_FAMILY, 10),
                          relief="solid", bd=1)
    entry_from.pack(side=tk.LEFT, padx=(4, 8), ipady=2)
    tk.Label(date_row, text="–  Đến ngày", font=(FONT_FAMILY, 9), bg=CARD_BG, fg=TEXT_PRIMARY).pack(side=tk.LEFT)
    entry_to = tk.Entry(date_row, textvariable=state.date_to_var, width=12, font=(FONT_FAMILY, 10),
                        relief="solid", bd=1)
    entry_to.pack(side=tk.LEFT, padx=(4, 6), ipady=2)
    tk.Label(date_row, text="(dd/mm/yyyy)", font=(FONT_FAMILY, 8), bg=CARD_BG, fg=TEXT_MUTED).pack(side=tk.LEFT)

    def _fill_range(which: str = "default"):
        d_from, d_to = compute_period_range(period_code, state.month_year_value, which=which)
        state.date_from_var.set(format_ui_date(d_from))
        state.date_to_var.set(format_ui_date(d_to))

    def _validate_entry(_evt=None, var=None, widget=None):
        ok = parse_ui_date(var.get()) is not None
        widget.configure(bg="#ffffff" if ok else "#fee2e2")

    entry_from.bind("<FocusOut>", lambda e: _validate_entry(e, state.date_from_var, entry_from))
    entry_to.bind("<FocusOut>", lambda e: _validate_entry(e, state.date_to_var, entry_to))

    create_modern_button(date_row, "Kỳ này", lambda: _fill_range("current"), variant="subtle", font_size=9,
                         padx=10, pady=3).pack(side=tk.LEFT, padx=(10, 4))
    create_modern_button(date_row, "Kỳ trước", lambda: _fill_range("previous"), variant="subtle", font_size=9,
                         padx=10, pady=3).pack(side=tk.LEFT, padx=4)

    state.date_badge_label = tk.Label(
        date_row,
        textvariable=state.date_badge_var,
        font=(FONT_FAMILY, 9, "bold"),
        bg="#f1f5f9",
        fg=TEXT_MUTED,
        padx=8,
        pady=2,
    )
    state.date_badge_label.pack(side=tk.LEFT, padx=(14, 0))
    refresh_date_filter_badge(period_code)
    _fill_range("default")

    def _on_month_changed(_evt=None):
        _sync_month_year()
        if period_code == "MONTH":
            _fill_range("current")

    month_cb.bind("<<ComboboxSelected>>", _on_month_changed)
    year_cb.bind("<<ComboboxSelected>>", _on_month_changed)

    # --- Quick Search Bar (Ctrl+F) ---
    def _on_quick_search(q: str):
        state.search_query = q
        update_table()

    def _export_send_status():
        sel_df = (
            state.tree_ctrl.get_selected_dataframe(state.original_df, state.data_df)
            if state.tree_ctrl is not None
            else None
        )
        export_table_status_dialog(
            root,
            title=f"Xuất Bảng Trạng Thái Gửi Email ({period_code})",
            df_all=state.original_df,
            df_filtered=state.data_df,
            df_selected=sel_df,
            default_prefix=f"Trang_Thai_Gui_Email_{period_code}",
            sheet_name=f"Gui_Email_{period_code}",
        )

    search_bar, search_var, _ = attach_quick_search_bar(
        send_frame,
        on_search=_on_quick_search,
        count_var=state.row_count_var,
        bind_window=root,
        placeholder="Tích ☑ để chạy riêng / xóa tạm / xuất nhanh • Chuột phải mở menu • Nhấp đúp xem Lot PDF",
        on_select_visible=lambda: state.tree_ctrl and state.tree_ctrl.select_all_visible(),
        on_clear_selection=lambda: state.tree_ctrl and state.tree_ctrl.clear_all(),
        extra_right_buttons=[("📤 Xuất trạng thái", _export_send_status, "teal")],
    )
    search_bar.pack(fill="x", padx=14, pady=(0, 6))

    # --- Table Card ---
    table_card = create_card_frame(send_frame, padx=8, pady=8)
    table_card.pack(fill="both", expand=True, padx=14, pady=(0, 6))

    tree = ttk.Treeview(table_card, columns=DISPLAY_COLUMNS, show="headings", height=10)
    state.tree = tree
    tree_ctrl = CheckboxTreeviewController(
        tree,
        DISPLAY_COLUMNS,
        bind_window=root,
        count_var=state.row_count_var,
        on_delete=lambda: remove_selected_session_rows(parent=root),
    )
    state.tree_ctrl = tree_ctrl

    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col, command=lambda c=col: show_filter_entry(c, tree, root))
        anchor = "w" if col in ("Yêu cầu đặc biệt khi gửi dữ liệu", "Nơi nhận dữ liệu") else "center"
        tree.column(col, width=COLUMN_WIDTHS.get(col, 130), anchor=anchor)

    scrollbar_y = ttk.Scrollbar(table_card, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(table_card, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    table_card.columnconfigure(0, weight=1)
    table_card.rowconfigure(0, weight=1)

    tree_ctrl.bind_double_click(lambda event: show_details(root, event))

    def _build_send_context_menu(menu: tk.Menu, clicked_idx: int | None):
        eff = tree_ctrl.get_effective_indices(state.original_df, state.data_df)
        n_sel = len(eff)
        if clicked_idx is not None:
            mark_lbl = "☐ Bỏ tích dòng này" if clicked_idx in tree_ctrl.checked_ids else "☑ Tích chọn dòng này"
            menu.add_command(label=mark_lbl, command=lambda i=clicked_idx: tree_ctrl.toggle_row(i))
            menu.add_separator()
        menu.add_command(label="🔍 Xem chi tiết Lot & PDF đã copy", command=lambda: show_details(root))
        menu.add_command(
            label=f"▶ 1. Xác nhận & Copy PDF CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: validate_and_process_data(
                state.entry_file.get(), state.entry_file_kjs.get(), parent=root, only_selected=True
            ),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🗜 2. Nén ZIP theo KH CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: nen_du_lieu(state.data_df, period_code, parent=root, only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🎯 3. Xử lý Outlook CHỈ {n_sel:,} DÒNG ĐANG CHỌN",
            command=lambda: send_selected_data(period_code, state.data_df, parent=root),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_separator()
        menu.add_command(
            label=f"📤 Xuất bảng trạng thái ({n_sel:,} dòng chọn / toàn bảng)...",
            command=_export_send_status,
        )
        menu.add_command(
            label=f"↺ Reset Status & dọn PDF tạm cho {n_sel:,} dòng đang chọn",
            command=lambda: reset_status(parent=root, only_selected=True),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🗑 Bỏ {n_sel:,} dòng đang chọn khỏi phiên chạy (Delete)",
            command=lambda: remove_selected_session_rows(parent=root),
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="☑ Chọn tất cả dòng đang hiển thị (Ctrl+A)", command=tree_ctrl.select_all_visible)
        menu.add_command(label="☐ Bỏ chọn tất cả", command=tree_ctrl.clear_all)

    tree_ctrl.bind_context_menu(_build_send_context_menu)

    # --- Bottom Action Bar (pinned before table_card so buttons never clip on 125%-150% DPI screens) ---
    action_bar = tk.Frame(send_frame, bg=BG_COLOR, padx=14, pady=8)
    action_bar.pack(side=tk.BOTTOM, fill="x", before=table_card)

    create_modern_button(
        action_bar,
        "1. Xác nhận & Copy PDF",
        lambda: validate_and_process_data(
            state.entry_file.get(),
            state.entry_file_kjs.get(),
            parent=root,
        ),
        variant="success",
        font_size=10,
        padx=14,
        pady=8,
    ).pack(side=tk.LEFT, padx=(0, 6))

    create_modern_button(
        action_bar,
        "2. Nén ZIP theo KH",
        lambda: nen_du_lieu(state.data_df, period_code, parent=root),
        variant="primary",
        font_size=10,
        padx=14,
        pady=8,
    ).pack(side=tk.LEFT, padx=5)

    send_data_menu = tk.Menu(root, tearoff=0, font=(FONT_FAMILY, 10))
    send_data_menu.add_command(
        label="✉  Xử lý Outlook TOÀN BỘ gói ZIP của kỳ này",
        command=lambda: send_all_data(period_code, state.data_df, parent=root),
    )
    send_data_menu.add_command(
        label="🎯  Xử lý Outlook CHỈ CÁC DÒNG ĐANG CHỌN (☑ / bôi đen)",
        command=lambda: send_selected_data(period_code, state.data_df, parent=root),
    )

    btn_send = create_modern_button(
        action_bar,
        "3. Gửi / Lưu Nháp Outlook ▼",
        variant="purple",
        font_size=10,
        padx=14,
        pady=8,
    )
    btn_send.configure(
        command=lambda: send_data_menu.tk_popup(
            btn_send.winfo_rootx(),
            max(0, btn_send.winfo_rooty() - 56),
        )
    )
    btn_send.pack(side=tk.LEFT, padx=5)

    create_modern_button(
        action_bar,
        "🔄 Update Danh Mục",
        lambda: update_data(period_code, root),
        variant="teal",
        font_size=10,
        padx=13,
        pady=8,
    ).pack(side=tk.RIGHT, padx=(5, 0))

    def _clear_all_filters():
        search_var.set("")
        clear_filter()

    create_modern_button(
        action_bar,
        "Xóa Bộ Lọc",
        _clear_all_filters,
        variant="warning",
        font_size=10,
        padx=12,
        pady=8,
    ).pack(side=tk.RIGHT, padx=5)

    reset_menu = tk.Menu(root, tearoff=0, font=(FONT_FAMILY, 10))
    reset_menu.add_command(
        label="🎯 Reset Status & dọn PDF tạm CHỈ CÁC DÒNG ĐANG CHỌN",
        command=lambda: reset_status(parent=root, only_selected=True),
    )
    reset_menu.add_command(
        label="↺ Reset Status & dọn PDF tạm TOÀN BỘ kỳ hiện tại",
        command=lambda: reset_status(parent=root, only_selected=False),
    )
    reset_menu.add_separator()
    reset_menu.add_command(
        label="🗑 Bỏ các dòng đang chọn khỏi phiên chạy (Delete)",
        command=lambda: remove_selected_session_rows(parent=root),
    )

    btn_reset = create_modern_button(
        action_bar,
        "Reset / Bỏ dòng ▼",
        variant="danger",
        font_size=10,
        padx=13,
        pady=8,
    )
    btn_reset.configure(
        command=lambda: reset_menu.tk_popup(
            btn_reset.winfo_rootx(),
            max(0, btn_reset.winfo_rooty() - 88),
        )
    )
    btn_reset.pack(side=tk.RIGHT, padx=5)

    update_table()


def compute_period_range(period: str, month_year: str | None = None, which: str = "default", today=None):
    """
    Khoảng ngày mặc định theo kỳ:
    - MONTH: cả tháng đã chọn (Kỳ trước = tháng liền trước).
    - WEEK : mặc định / Kỳ trước = Thứ 2 → Chủ nhật tuần trước; Kỳ này = tuần hiện tại.
    - DAY  : mặc định / Kỳ trước = hôm qua; Kỳ này = hôm nay.
    """
    today = today or datetime.date.today()
    p = standardize_period(period)
    if p == "MONTH":
        try:
            sel = datetime.datetime.strptime(clean_text(month_year), "%m/%Y").date()
        except ValueError:
            sel = today
        first = sel.replace(day=1)
        if which == "previous":
            first = (first - datetime.timedelta(days=1)).replace(day=1)
        nxt = (first + datetime.timedelta(days=32)).replace(day=1)
        return first, nxt - datetime.timedelta(days=1)
    if p == "WEEK":
        monday = today - datetime.timedelta(days=today.weekday())
        start = monday if which == "current" else monday - datetime.timedelta(days=7)
        return start, start + datetime.timedelta(days=6)
    day = today if which == "current" else today - datetime.timedelta(days=1)
    return day, day


def refresh_date_filter_badge(period_code: str):
    """Cập nhật huy hiệu: Lọc ngày ĐANG TẮT / BẬT theo luồng xử lý của kỳ."""
    if state.date_badge_var is None:
        return
    try:
        on, desc = date_filter_status(get_pipeline(pipeline_id_for_period(period_code)))
    except Exception as exc:
        logger.warning("Không đọc được pipelines.json: %s", exc)
        on, desc = False, ""
    if on:
        state.date_badge_var.set(f"Lọc ngày: BẬT – cột {desc}")
        if state.date_badge_label is not None and state.date_badge_label.winfo_exists():
            state.date_badge_label.configure(bg="#dcfce7", fg="#166534")
    else:
        state.date_badge_var.set("Lọc ngày: ĐANG TẮT (admin bật trong Thiết kế luồng)")
        if state.date_badge_label is not None and state.date_badge_label.winfo_exists():
            state.date_badge_label.configure(bg="#f1f5f9", fg=TEXT_MUTED)


def read_send_date_range(parent=None):
    """Đọc & kiểm tra ô Từ ngày – Đến ngày. Trả về (ok, date_from, date_to)."""
    if state.date_from_var is None or state.date_to_var is None:
        return True, None, None
    d_from = parse_ui_date(state.date_from_var.get())
    d_to = parse_ui_date(state.date_to_var.get())
    if d_from is None or d_to is None:
        messagebox.showerror(
            "Ngày không hợp lệ",
            "Vui lòng nhập Từ ngày / Đến ngày đúng định dạng dd/mm/yyyy (vd: 01/08/2025).",
            parent=parent,
        )
        return False, None, None
    if d_from > d_to:
        messagebox.showerror("Ngày không hợp lệ", "'Từ ngày' phải nhỏ hơn hoặc bằng 'Đến ngày'.", parent=parent)
        return False, None, None
    return True, d_from, d_to


def open_source_filter_preview_dialog(parent, preview: dict, on_continue, date_from=None, date_to=None):
    """Hộp thoại Xem trước lọc nguồn: số dòng vào/ra/bị loại từng khối (ERP & KJS) → Tiếp tục / Hủy."""
    win = tk.Toplevel(parent)
    win.title("Xem trước lọc nguồn dữ liệu")
    win.geometry("900x560")
    win.minsize(760, 440)
    win.configure(bg=BG_COLOR)

    head = create_card_frame(win, padx=14, pady=10)
    head.pack(fill="x", padx=12, pady=(12, 6))
    on, desc = date_filter_status(preview.get("pipeline") or {})
    rng = f"{format_ui_date(date_from)} → {format_ui_date(date_to)}" if date_from and date_to else "(không áp dụng)"
    tk.Label(head, text="Xem trước kết quả lọc nguồn trước khi copy PDF", font=(FONT_FAMILY, 12, "bold"),
             bg=CARD_BG, fg=TEXT_PRIMARY, anchor="w").pack(fill="x")
    tk.Label(
        head,
        text=f"Khoảng ngày: {rng}  •  Lọc ngày: {'BẬT – ' + desc if on else 'ĐANG TẮT'}  •  "
             f"Số dòng danh mục kỳ này: {preview.get('catalog_rows', 0):,}",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
    ).pack(fill="x", pady=(2, 0))

    body = create_card_frame(win, padx=10, pady=8)
    body.pack(fill="both", expand=True, padx=12, pady=4)
    cols = ("Khối", "Trạng thái", "Vào", "Ra", "Bị loại", "Ghi chú")
    tree = ttk.Treeview(body, columns=cols, show="tree headings", height=14)
    tree.heading("#0", text="Làn")
    tree.column("#0", width=150, anchor="w")
    widths = {"Khối": 230, "Trạng thái": 70, "Vào": 80, "Ra": 80, "Bị loại": 80, "Ghi chú": 260}
    for c in cols:
        tree.heading(c, text=c)
        tree.column(c, width=widths[c], anchor="e" if c in ("Vào", "Ra", "Bị loại") else "w")
    sb = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side=tk.LEFT, fill="both", expand=True)
    sb.pack(side=tk.RIGHT, fill="y")
    tree.tag_configure("lane", background="#e0e7ff", foreground="#1e3a8a")
    tree.tag_configure("removed", foreground="#b91c1c")
    tree.tag_configure("off", foreground="#94a3b8")
    tree.tag_configure("total", background="#ecfdf5", foreground="#166534")

    info = preview.get("info") or {}
    if not info:
        tree.insert("", "end", text="(Không có nguồn)", values=("Chưa có file data_work_*.csv", "", "", "", "", ""))
    for lane, li in info.items():
        parent_id = tree.insert(
            "", "end", text=li.get("title", lane), open=True, tags=("lane",),
            values=(f"{li['rows_in']:,} dòng nguồn", "", f"{li['rows_in']:,}", f"{li['rows_after_filters']:,}",
                    f"{li['rows_in'] - li['rows_after_filters']:,}", "Sau toàn bộ khối lọc"),
        )
        for st in li.get("stats", []):
            tag = "off" if not st.get("enabled", True) else ("removed" if st.get("removed") else "")
            tree.insert(parent_id, "end", text="", tags=(tag,) if tag else (),
                        values=(st["label"], "BẬT" if st.get("enabled", True) else "TẮT", f"{st['rows_in']:,}",
                                f"{st['rows_out']:,}", f"{st['removed']:,}", st.get("note", "")))
        tree.insert(parent_id, "end", text="", tags=("total",),
                    values=("→ Khớp danh mục (SS + MSKH)", "", f"{li['rows_after_filters']:,}",
                            f"{li['matched_rows']:,}", "", f"{li['matched_lots']:,} Lot khác nhau"))

    result = {"continued": False}

    def _continue():
        result["continued"] = True
        if win.winfo_exists():
            win.destroy()
        if callable(on_continue):
            on_continue()

    btns = tk.Frame(win, bg=BG_COLOR)
    btns.pack(fill="x", padx=12, pady=(6, 12))
    create_modern_button(btns, "Hủy", win.destroy, variant="neutral", padx=18, pady=7).pack(side=tk.RIGHT, padx=(8, 0))
    create_modern_button(btns, "▶ Tiếp tục (Copy & Nén PDF)", _continue, variant="success", padx=18,
                         pady=7).pack(side=tk.RIGHT)

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=_continue, on_cancel=win.destroy)
    win.preview_tree = tree
    win.do_continue = _continue
    win.result = result
    return win


def _clear_source_entry(entry_widget, status_var):
    entry_widget.delete(0, tk.END)
    if status_var is not None:
        status_var.set("Chưa chọn")


def chon_file_nguon(mode: str, entry_widget, status_var, parent=None):
    """Chọn file nguồn MAP-ERP hoặc KJS (.csv/.txt/.xlsx/.xls/.xlsm/.xlsb) và kiểm tra ngay."""
    cur_val = clean_path_str(entry_widget.get())
    init_dir = os.path.dirname(cur_val) if cur_val and os.path.exists(cur_val) else None

    file_path = filedialog.askopenfilename(
        title=f"Chọn file dữ liệu nguồn {'MAP-ERP' if mode == 'MAP_ERP' else 'KJS'}",
        initialdir=init_dir,
        filetypes=EXCEL_CSV_FILETYPES,
        parent=parent,
    )
    if not file_path:
        return

    try:
        rows, _ = prepare_source_work_file(file_path, mode=mode, period=state.period)
        entry_widget.delete(0, tk.END)
        entry_widget.insert(0, file_path)
        if status_var is not None:
            status_var.set(f"✓ Hợp lệ ({rows:,} dòng)")
    except Exception as exc:
        logger.exception("Không thể xử lý file nguồn %s (%s): %s", file_path, mode, exc)
        if status_var is not None:
            status_var.set("❌ File không hợp lệ")
        messagebox.showerror("Lỗi đọc file nguồn", str(exc), parent=parent)


def validate_and_process_data(map_erp_file: str, kjs_file: str, parent=None, only_selected: bool | None = None):
    """Kiểm tra ít nhất 1 trong 2 nguồn (MAP-ERP hoặc KJS), hỏi phạm vi nếu có dòng tích ☑, và chạy Xác nhận."""
    erp_path = clean_path_str(map_erp_file)
    kjs_path = clean_path_str(kjs_file)

    if not erp_path and not kjs_path:
        messagebox.showwarning(
            "Chưa chọn file nguồn",
            "Vui lòng chọn ít nhất 1 file nguồn (MAP-ERP hoặc KJS) trước khi xác nhận!",
            parent=parent,
        )
        return

    ok_dates, date_from, date_to = read_send_date_range(parent)
    if not ok_dates:
        return

    use_erp = False
    use_kjs = False

    if erp_path:
        if not os.path.isfile(erp_path):
            messagebox.showerror("File không tồn tại", f"Không tìm thấy file MAP-ERP:\n{erp_path}", parent=parent)
            return
        work_erp = get_datasetc_dir("Data by classification", "data_work_MAP_ERP.csv")
        if not work_erp.is_file() or work_erp.stat().st_mtime < os.path.getmtime(erp_path):
            try:
                rows, _ = prepare_source_work_file(erp_path, mode="MAP_ERP", period=state.period)
                if state.map_status_var is not None:
                    state.map_status_var.set(f"✓ Hợp lệ ({rows:,} dòng)")
            except Exception as exc:
                messagebox.showerror("Lỗi file MAP-ERP", str(exc), parent=parent)
                return
        use_erp = True

    if kjs_path:
        if not os.path.isfile(kjs_path):
            messagebox.showerror("File không tồn tại", f"Không tìm thấy file KJS:\n{kjs_path}", parent=parent)
            return
        work_kjs = get_datasetc_dir("Data by classification", "data_work_KJS.csv")
        if not work_kjs.is_file() or work_kjs.stat().st_mtime < os.path.getmtime(kjs_path):
            try:
                rows, _ = prepare_source_work_file(kjs_path, mode="KJS", period=state.period)
                if state.kjs_status_var is not None:
                    state.kjs_status_var.set(f"✓ Hợp lệ ({rows:,} dòng)")
            except Exception as exc:
                messagebox.showerror("Lỗi file KJS", str(exc), parent=parent)
                return
        use_kjs = True

    period_val = state.current_period.get() if state.current_period else "MONTH"
    csv_file_path = get_status_csv_path(period_val)

    if not state.month_year_value:
        state.month_year_value = datetime.datetime.now().strftime("%m/%Y")

    if state.data_df is None or state.data_df.empty:
        messagebox.showwarning("Cảnh báo", "Không có dữ liệu trong bảng để xác nhận!", parent=parent)
        return

    period_code = standardize_period(period_val)
    full_catalog_df = state.original_df if state.original_df is not None else state.data_df
    selected_indices: list[int] | None = None

    if state.tree_ctrl is not None and full_catalog_df is not None and not full_catalog_df.empty:
        eff_indices = state.tree_ctrl.get_effective_indices(full_catalog_df, state.data_df)
        n_checked = len(state.tree_ctrl.checked_ids)
        if only_selected is None and n_checked > 0:
            scope = ask_execution_scope_dialog(
                parent,
                "1. Xác nhận & Copy PDF",
                len(full_catalog_df),
                len(eff_indices),
            )
            if scope is None:
                return
            only_selected = scope == "selected"
        if only_selected:
            if not eff_indices:
                messagebox.showwarning(
                    "Chưa chọn dòng",
                    "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng để chạy riêng!",
                    parent=parent,
                )
                return
            selected_indices = eff_indices

    preview_df = (
        full_catalog_df.loc[[i for i in selected_indices if i in full_catalog_df.index]]
        if selected_indices is not None
        else full_catalog_df
    )

    def _run_main():
        gui_du_lieu(
            str(csv_file_path),
            period_val,
            state.month_year_value,
            preview_df,
            parent=parent,
            use_erp=use_erp,
            use_kjs=use_kjs,
            date_from=date_from,
            date_to=date_to,
            selected_indices=selected_indices,
        )

    def _preview_worker(_progress):
        return compute_send_source_preview(
            period_code,
            preview_df,
            use_erp,
            use_kjs,
            date_from=date_from,
            date_to=date_to,
        )

    def _preview_done(res, err, cancelled):
        if cancelled:
            return
        if err is not None:
            messagebox.showerror("Lỗi xem trước lọc nguồn", str(err), parent=parent)
            return
        open_source_filter_preview_dialog(parent, res, _run_main, date_from=date_from, date_to=date_to)

    run_background_task(
        parent=parent,
        title="Đang xem trước kết quả lọc nguồn...",
        worker_fn=_preview_worker,
        on_done=_preview_done,
        indeterminate=True,
    )


def back_to_main():
    root = None
    state.tree = None
    state.tree_ctrl = None
    if state.send_frame and state.send_frame.winfo_exists():
        root = state.send_frame.winfo_toplevel()
        state.send_frame.pack_forget()
        state.send_frame.destroy()
        state.send_frame = None
    if state.main_frame and state.main_frame.winfo_exists():
        if root is None:
            root = state.main_frame.winfo_toplevel()
        state.main_frame.pack(fill="both", expand=True)

    if root is not None and root.winfo_exists():
        try:
            root.state("normal")
        except tk.TclError:
            pass
        root.focus_set()


def show_details(root, event=None):
    """Hiển thị danh sách Lot & file PDF đã copy khi nhấp đúp vào dòng trên bảng."""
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
    ma_hang = str(values[tree_columns.index("Mã hàng")]).strip() if "Mã hàng" in tree_columns else ""

    period_val = state.current_period.get() if state.current_period else "MONTH"
    period_code = standardize_period(period_val).upper()
    json_file = get_datasetc_dir("Data by classification", f"json_data_{period_code}.json")
    if not json_file.exists():
        messagebox.showinfo(
            "Chưa có chi tiết Lot",
            "Chưa có lịch sử copy PDF cho kỳ này.\nHãy chạy '1. Xác nhận & Copy PDF' trước.",
            parent=root,
        )
        return

    json_data = load_json_safe(json_file, default={})
    active_my = state.month_year_value or datetime.datetime.now().strftime("%m/%Y")
    try:
        fmt_date = datetime.datetime.strptime(active_my, "%m/%Y").strftime("%y.%m")
    except ValueError:
        fmt_date = ""

    key_prefix = f"{ss}|{ma_hang}|{mskh}"
    lot_list = []
    for k, lots in json_data.items():
        if k == key_prefix or k.startswith(f"{key_prefix}|"):
            for lot_item in lots or ():
                if lot_entry_matches_month(lot_item, active_my, fmt_date):
                    lot_list.append(lot_item)

    if not lot_list:
        messagebox.showinfo(
            "Thông báo",
            f"Chưa có file PDF nào được copy cho mã {ss} (Mã hàng: {ma_hang}, MSKH: {mskh}).",
            parent=root,
        )
        return

    detail_window = tk.Toplevel(root)
    detail_window.title(f"Chi tiết Lot đã copy — SS: {ss} | Mã hàng: {ma_hang} | MSKH: {mskh}")
    detail_window.geometry("980x460")
    detail_window.configure(bg=BG_COLOR)

    table_card = create_card_frame(detail_window, padx=10, pady=10)
    table_card.pack(fill="both", expand=True, padx=12, pady=(12, 6))

    display_cols = ["Khách hàng", "Lot No", "W/d/r No", "FolderLink", "FileLink"]
    detail_tree = ttk.Treeview(table_card, columns=display_cols, show="headings")
    detail_tree.heading("Khách hàng", text="Khách hàng")
    detail_tree.column("Khách hàng", width=130, anchor="center")
    detail_tree.heading("Lot No", text="Lot No")
    detail_tree.column("Lot No", width=130, anchor="center")
    detail_tree.heading("W/d/r No", text="W/d/r No")
    detail_tree.column("W/d/r No", width=130, anchor="center")
    detail_tree.heading("FolderLink", text="Thư mục đích")
    detail_tree.column("FolderLink", width=260, anchor="w")
    detail_tree.heading("FileLink", text="Đường dẫn file PDF")
    detail_tree.column("FileLink", width=280, anchor="w")

    scroll_y = ttk.Scrollbar(table_card, orient="vertical", command=detail_tree.yview)
    scroll_x = ttk.Scrollbar(table_card, orient="horizontal", command=detail_tree.xview)
    detail_tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

    detail_tree.grid(row=0, column=0, sticky="nsew")
    scroll_y.grid(row=0, column=1, sticky="ns")
    scroll_x.grid(row=1, column=0, sticky="ew")
    table_card.columnconfigure(0, weight=1)
    table_card.rowconfigure(0, weight=1)

    detail_tree.tag_configure("even", background="#ffffff")
    detail_tree.tag_configure("odd", background="#f8fafc")

    for idx, lot in enumerate(lot_list):
        tag = "even" if idx % 2 == 0 else "odd"
        detail_tree.insert(
            "",
            "end",
            values=(
                lot.get("Recipient", ""),
                lot.get("Lot No", ""),
                lot.get("W/d/r No", ""),
                lot.get("FolderLink", ""),
                lot.get("FileLink", ""),
            ),
            tags=(tag,),
        )

    def _open_selected(open_pdf: bool = False):
        sel = detail_tree.selection()
        if not sel:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn một dòng trong bảng!", parent=detail_window)
            return
        vals = detail_tree.item(sel[0], "values")
        target = vals[4] if (open_pdf and len(vals) > 4 and vals[4]) else vals[3]
        _open_folder_safe(target, parent=detail_window)

    detail_tree.bind("<Double-1>", lambda _e: _open_selected(open_pdf=True))

    btn_frame = tk.Frame(detail_window, bg=BG_COLOR)
    btn_frame.pack(pady=(4, 12))
    create_modern_button(
        btn_frame,
        "📄 Mở File PDF",
        lambda: _open_selected(open_pdf=True),
        variant="primary",
        padx=16,
        pady=6,
    ).pack(side=tk.LEFT, padx=6)
    create_modern_button(
        btn_frame,
        "📂 Mở Thư Mục Chứa File",
        lambda: _open_selected(open_pdf=False),
        variant="teal",
        padx=16,
        pady=6,
    ).pack(side=tk.LEFT, padx=6)
    create_modern_button(
        btn_frame,
        "Đóng",
        detail_window.destroy,
        variant="neutral",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=6)

    make_modal(detail_window, root)
    center_window(detail_window, root)
    bind_dialog_keys(detail_window, on_cancel=detail_window.destroy)


def show_filter_entry(column, tree_widget, parent_window):
    """Hiển thị cửa sổ nhập bộ lọc cho cột."""

    def _on_apply(value):
        if state.original_df is None:
            state.original_df = state.data_df.copy() if state.data_df is not None else pd.DataFrame()
        if value:
            state.filters[column] = value
        else:
            state.filters.pop(column, None)
        update_table()

    open_filter_dialog(
        parent_window,
        column,
        state.filters.get(column, ""),
        _on_apply,
    )


def clear_filter():
    state.filters.clear()
    update_table()
