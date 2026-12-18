from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk
import pandas as pd

from ult.common.catalog_sync import (
    CATALOG_KEYS,
    backup_catalog_file,
    export_catalog_for_editing,
    export_selected_catalog_rows,
    find_duplicate_key_index,
    get_backup_dir,
    handle_visual_import,
    open_restore_backup_dialog,
    start_catalog_update_import,
)
from ult.common.excel_studio import (
    export_excel_template,
    open_visual_excel_importer,
    sync_from_master_excel_dialog,
)
from ult.common.io_utils import (
    EMAIL_CATALOG_COLUMNS,
    build_email_json_dict,
    clean_text,
    normalize_email_catalog_df,
    read_csv_with_fallback,
    save_json_safe,
)
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import (
    BG_COLOR,
    CheckboxTreeviewController,
    FONT_FAMILY,
    HEADER_BG,
    HEADER_FG,
    apply_column_filters,
    attach_quick_search_bar,
    bind_dialog_keys,
    center_window,
    create_card_frame,
    create_modern_button,
    make_modal,
    open_bulk_edit_dialog,
    open_dynamic_form_dialog,
    open_filter_dialog,
    populate_treeview,
)

logger = get_logger(__name__)

EMAIL_COLUMNS = list(EMAIL_CATALOG_COLUMNS)
MULTILINE_EMAIL_FIELDS = {"MÃ HÀNG", "Mã số KH", "Địa chỉ gửi mail", "Nội dung gửi mail"}
REQUIRED_EMAIL_FIELDS = ["Tên KH", "CategoryEmail", "Địa chỉ gửi mail"]
BULK_EDIT_EMAIL_FIELDS = [c for c in EMAIL_COLUMNS if c not in CATALOG_KEYS["email"]]
EMAIL_FIELD_HINTS = {
    "MÃ HÀNG": "Nhập ALL hoặc danh sách mã hàng cách nhau bởi dấu & hoặc xuống dòng",
    "Mã số KH": "Mã MSKH lọc riêng cho nhóm nhận (để trống nếu nhận mọi MSKH của KH)",
    "Địa chỉ gửi mail": "Nhiều email phân cách bằng dấu ; hoặc xuống dòng",
    "Max MB": "Giới hạn dung lượng mỗi gói ZIP đính kèm (MB), vd: 8.0",
}


def open_email_window(parent):
    email_dir = get_datasetc_dir("Email")
    email_dir.mkdir(parents=True, exist_ok=True)
    email_csv_path = str(email_dir / "email.csv")
    email_json_path = str(email_dir / "email.json")
    data_csv_path = str(get_datasetc_dir("data.csv"))

    filters: dict[str, str] = {}
    search_state = {"query": "", "is_dirty": False, "load_ok": True}
    ctrl_ref: dict[str, CheckboxTreeviewController | None] = {"ctrl": None}

    def _load_current_df() -> pd.DataFrame:
        if os.path.exists(email_csv_path):
            try:
                loaded = read_csv_with_fallback(email_csv_path, dtype=str, keep_default_na=False)
                for col in EMAIL_COLUMNS:
                    if col not in loaded.columns:
                        loaded[col] = ""
                loaded = loaded[EMAIL_COLUMNS].copy()
                for col in EMAIL_COLUMNS:
                    loaded[col] = loaded[col].map(
                        lambda v, p=(col in MULTILINE_EMAIL_FIELDS): clean_text(v, preserve_newlines=p)
                    )
                search_state["load_ok"] = True
                return loaded
            except Exception as exc:
                logger.exception("Lỗi khi đọc file CSV %s: %s", email_csv_path, exc)
                search_state["load_ok"] = False
                messagebox.showerror(
                    "Lỗi đọc file",
                    f"Không thể đọc file email.csv:\n{exc}\n(Chế độ bảo vệ đã bật để tránh ghi đè mất dữ liệu cũ)",
                    parent=parent,
                )
                return pd.DataFrame(columns=EMAIL_COLUMNS)
        return pd.DataFrame(columns=EMAIL_COLUMNS)

    df = _load_current_df()

    email_window = tk.Toplevel(parent)
    email_window.title("Quản Lý Danh Mục Email Khách Hàng")
    email_window.geometry("1220x660")
    email_window.minsize(900, 480)
    email_window.configure(bg=BG_COLOR)
    try:
        email_window.state("zoomed")
    except tk.TclError:
        pass

    header = tk.Frame(email_window, bg=HEADER_BG, padx=18, pady=10)
    header.pack(fill="x")
    tk.Label(
        header,
        text="DANH MỤC EMAIL & DUNG LƯỢNG GỬI KHÁCH HÀNG (email.csv / email.json)",
        font=(FONT_FAMILY, 12, "bold"),
        bg=HEADER_BG,
        fg=HEADER_FG,
    ).pack(side=tk.LEFT)

    count_var = tk.StringVar(value="")

    def _on_search(q: str):
        search_state["query"] = q
        update_table()

    search_bar, search_var, _ = attach_quick_search_bar(
        email_window,
        on_search=_on_search,
        count_var=count_var,
        bind_window=email_window,
        placeholder="Tích ☑ để chọn nhiều dòng • Shift+Click tích dải • Chuột phải mở menu nhanh",
        on_select_visible=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].select_all_visible(),
        on_clear_selection=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].clear_all(),
    )
    search_bar.pack(fill="x", padx=14, pady=(10, 6))

    table_card = create_card_frame(email_window, padx=8, pady=8)
    table_card.pack(pady=(0, 6), padx=14, fill="both", expand=True)

    col_widths = {
        "MÃ HÀNG": 165,
        "Tên KH": 135,
        "CategoryEmail": 95,
        "Mã số KH": 115,
        "Địa chỉ gửi mail": 225,
        "Nội dung gửi mail": 310,
        "Max MB": 80,
    }

    tree = ttk.Treeview(table_card, columns=EMAIL_COLUMNS, show="headings", height=10)
    tree_ctrl = CheckboxTreeviewController(
        tree,
        EMAIL_COLUMNS,
        bind_window=email_window,
        count_var=count_var,
        on_delete=lambda: delete_selected(),
    )
    ctrl_ref["ctrl"] = tree_ctrl

    for col in EMAIL_COLUMNS:
        tree.heading(
            col,
            text=col,
            command=lambda c=col: show_filter_entry(c),
        )
        anc = "w" if col in ("MÃ HÀNG", "Địa chỉ gửi mail", "Nội dung gửi mail") else "center"
        tree.column(col, width=col_widths.get(col, 150), anchor=anc)

    scrollbar_y = ttk.Scrollbar(table_card, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(table_card, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    table_card.columnconfigure(0, weight=1)
    table_card.rowconfigure(0, weight=1)

    def _get_filtered_df() -> pd.DataFrame:
        return apply_column_filters(df, filters, query=search_state["query"])

    def update_table():
        tree_ctrl.prune_valid_indices(df)
        display_df = _get_filtered_df()
        populate_treeview(
            tree,
            display_df,
            columns=EMAIL_COLUMNS,
            filters=filters,
            use_df_index_iid=True,
            count_var=count_var,
            total_count=len(df),
            checkbox_ctrl=tree_ctrl,
        )

    def save_to_csv_and_json(backup: bool = False) -> bool:
        nonlocal df
        try:
            if backup and os.path.isfile(email_csv_path):
                backup_catalog_file(email_csv_path, backup_dir=get_backup_dir())
            ref_data = (
                read_csv_with_fallback(data_csv_path, dtype=str, keep_default_na=False)
                if os.path.isfile(data_csv_path)
                else None
            )
            df, _ = normalize_email_catalog_df(df, data_df=ref_data)
            df.to_csv(email_csv_path, index=False, encoding="utf-8-sig")
            json_dict = build_email_json_dict(df)
            save_json_safe(email_json_path, json_dict, indent=2)
            search_state["is_dirty"] = False
            search_state["load_ok"] = True
            return True
        except OSError as exc:
            logger.exception("Không thể lưu email.csv/email.json: %s", exc)
            messagebox.showerror(
                "File đang bị khóa",
                f"Không thể ghi vào email.csv (có thể đang mở trong Excel):\n{exc}",
                parent=email_window,
            )
            return False

    def _open_add_or_duplicate(initial_values: dict | None = None, dialog_title: str = "Thêm Cấu Hình Email Khách Hàng"):
        def _on_save(values):
            nonlocal df
            new_row = {col: values.get(col, "") for col in EMAIL_COLUMNS}
            dup_idx, key_desc = find_duplicate_key_index(df, "email", new_row)
            if dup_idx is not None:
                overwrite = messagebox.askyesno(
                    "Trùng khóa cấu hình Email",
                    f"Khóa ({key_desc}) đã tồn tại trong danh mục Email!\n\n"
                    "Bạn có muốn CẬP NHẬT đè lên dòng cấu hình cũ đó không?\n"
                    "(Chọn 'No' để quay lại sửa Tên KH hoặc tăng CategoryEmail sang nhóm khác)",
                    parent=email_window,
                )
                if not overwrite:
                    return False
                for col in EMAIL_COLUMNS:
                    df.at[dup_idx, col] = new_row[col]
                search_state["is_dirty"] = True
                save_to_csv_and_json(backup=True)
                update_table()
                return True

            if df.empty:
                df = pd.DataFrame([new_row], columns=EMAIL_COLUMNS)
            else:
                df.loc[len(df)] = new_row
            search_state["is_dirty"] = True
            save_to_csv_and_json(backup=False)
            update_table()
            return True

        open_dynamic_form_dialog(
            parent=email_window,
            title=dialog_title,
            fields=EMAIL_COLUMNS,
            initial_values=initial_values,
            required_fields=REQUIRED_EMAIL_FIELDS,
            multiline_fields=MULTILINE_EMAIL_FIELDS,
            on_save=_on_save,
        )

    def add_email():
        _open_add_or_duplicate(None, "Thêm Cấu Hình Email Khách Hàng")

    def duplicate_email():
        index = tree_ctrl.get_single_focus_index(df, _get_filtered_df())
        if index is None or index not in df.index:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn 1 dòng mẫu để nhân bản!", parent=email_window)
            return
        seed = {col: df.at[index, col] for col in EMAIL_COLUMNS}
        _open_add_or_duplicate(seed, "Nhân Bản Cấu Hình Email (Đổi Tên KH hoặc CategoryEmail trước khi lưu)")

    def modify_email():
        nonlocal df
        index = tree_ctrl.get_single_focus_index(df, _get_filtered_df())
        if index is None or index not in df.index:
            messagebox.showwarning("Cảnh báo", "Vui lòng chọn một dòng để sửa!", parent=email_window)
            return

        initial_values = {col: df.at[index, col] for col in EMAIL_COLUMNS}

        def _on_save(values):
            nonlocal df
            dup_idx, key_desc = find_duplicate_key_index(df, "email", values, exclude_index=index)
            if dup_idx is not None:
                messagebox.showwarning(
                    "Trùng khóa cấu hình Email",
                    f"Khóa mới ({key_desc}) bị trùng với một dòng khác đã có trong email.csv!\n"
                    "Vui lòng kiểm tra lại Tên KH / CategoryEmail.",
                    parent=email_window,
                )
                return False
            for col in EMAIL_COLUMNS:
                df.at[index, col] = values.get(col, "")
            search_state["is_dirty"] = True
            save_to_csv_and_json(backup=False)
            update_table()
            return True

        open_dynamic_form_dialog(
            parent=email_window,
            title="Sửa Cấu Hình Email Khách Hàng",
            fields=EMAIL_COLUMNS,
            initial_values=initial_values,
            required_fields=REQUIRED_EMAIL_FIELDS,
            multiline_fields=MULTILINE_EMAIL_FIELDS,
            on_save=_on_save,
        )

    def bulk_edit_email():
        indices = tree_ctrl.get_effective_indices(df, _get_filtered_df())
        if not indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng để sửa hàng loạt!",
                parent=email_window,
            )
            return

        def _apply_bulk(changes: dict[str, str]):
            nonlocal df
            for idx in indices:
                if idx in df.index:
                    for col, val in changes.items():
                        df.at[idx, col] = val
            search_state["is_dirty"] = True
            if save_to_csv_and_json(backup=True):
                update_table()
                messagebox.showinfo(
                    "Đã sửa hàng loạt",
                    f"Đã cập nhật {len(changes)} cột cho {len(indices):,} dòng Email & đồng bộ lại email.json.",
                    parent=email_window,
                )
            return True

        open_bulk_edit_dialog(
            parent=email_window,
            title="Sửa Hàng Loạt Cấu Hình Email Khách Hàng",
            fields=BULK_EDIT_EMAIL_FIELDS,
            row_count=len(indices),
            multiline_fields=MULTILINE_EMAIL_FIELDS,
            field_hints=EMAIL_FIELD_HINTS,
            on_apply=_apply_bulk,
        )

    tree_ctrl.bind_double_click(lambda _event: modify_email())

    def show_filter_entry(column):
        def _on_apply(value):
            if value:
                filters[column] = value
            else:
                filters.pop(column, None)
            update_table()

        open_filter_dialog(
            email_window,
            column,
            filters.get(column, ""),
            _on_apply,
        )

    def _after_catalog_applied(new_df: pd.DataFrame):
        nonlocal df
        df = new_df.reindex(columns=EMAIL_COLUMNS, fill_value="").reset_index(drop=True)
        tree_ctrl.checked_ids.clear()
        search_state["is_dirty"] = False
        search_state["load_ok"] = True
        update_table()

    def import_visual():
        def _on_imported(imported_df: pd.DataFrame, mode: str, file_path: str):
            if search_state["is_dirty"] and search_state["load_ok"]:
                save_to_csv_and_json(backup=False)
            handle_visual_import(
                email_window,
                "email",
                imported_df,
                mode,
                file_path,
                get_old_df=lambda: df,
                on_applied=_after_catalog_applied,
            )

        open_visual_excel_importer(
            parent=email_window,
            target_columns=EMAIL_COLUMNS,
            title="Nạp Trực Quan Danh Mục Email Khách Hàng (Excel / CSV)",
            on_import=_on_imported,
            default_mode="merge",
            preferred_sheet="mail gửi KH",
            template_kind="email_list",
            multiline_columns=MULTILINE_EMAIL_FIELDS,
        )

    def export_for_edit():
        filt_df = _get_filtered_df()
        sel_df = tree_ctrl.get_selected_dataframe(df, filt_df)
        export_catalog_for_editing(email_window, "email", df, filt_df, df_selected=sel_df)

    def export_selected_now():
        sel_df = tree_ctrl.get_selected_dataframe(df, _get_filtered_df())
        export_selected_catalog_rows(email_window, "email", sel_df)

    def import_update():
        if search_state["is_dirty"] and search_state["load_ok"]:
            save_to_csv_and_json(backup=False)
        start_catalog_update_import(
            email_window,
            "email",
            get_old_df=lambda: df,
            on_applied=_after_catalog_applied,
        )

    def restore_backup():
        open_restore_backup_dialog(email_window, "email", on_restored=_after_catalog_applied)

    def sync_master():
        def _after_sync(_rep):
            nonlocal df
            df = _load_current_df()
            tree_ctrl.checked_ids.clear()
            search_state["is_dirty"] = False
            update_table()

        sync_from_master_excel_dialog(email_window, on_done=_after_sync)

    def delete_selected():
        nonlocal df
        indices = tree_ctrl.get_effective_indices(df, _get_filtered_df())
        if not indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất một dòng để xóa!",
                parent=email_window,
            )
            return

        if not messagebox.askyesno(
            "Xác nhận xóa (Có tự động sao lưu)",
            f"Xóa {len(indices):,} dòng cấu hình Email đang chọn?\n"
            "(Bản sao lưu sẽ tự động lưu vào DATASETC/backup/ trước khi xóa)",
            parent=email_window,
        ):
            return

        prev_df = df.copy()
        df = df.drop(index=indices, errors="ignore").reset_index(drop=True)
        search_state["is_dirty"] = True
        if save_to_csv_and_json(backup=True):
            tree_ctrl.checked_ids.clear()
            update_table()
        else:
            df = prev_df

    def delete_all():
        nonlocal df
        if df.empty:
            return
        if messagebox.askyesno(
            "Xác nhận xóa toàn bộ (Có tự động sao lưu)",
            f"Bạn có chắc chắn muốn xóa toàn bộ {len(df):,} dòng danh mục Email khách hàng?\n"
            "(Bản sao lưu sẽ tự động lưu vào DATASETC/backup/ để có thể khôi phục)",
            parent=email_window,
        ):
            prev_df = df.copy()
            df = pd.DataFrame(columns=EMAIL_COLUMNS)
            search_state["is_dirty"] = True
            if save_to_csv_and_json(backup=True):
                tree_ctrl.checked_ids.clear()
                update_table()
            else:
                df = prev_df

    def clear_filter():
        filters.clear()
        search_var.set("")
        update_table()

    def _build_context_menu(menu: tk.Menu, clicked_idx: int | None):
        eff = tree_ctrl.get_effective_indices(df, _get_filtered_df())
        n_sel = len(eff)
        if clicked_idx is not None:
            mark_lbl = "☐ Bỏ tích dòng này" if clicked_idx in tree_ctrl.checked_ids else "☑ Tích chọn dòng này"
            menu.add_command(label=mark_lbl, command=lambda i=clicked_idx: tree_ctrl.toggle_row(i))
            menu.add_separator()
        menu.add_command(label="✎ Sửa dòng đang chọn", command=modify_email)
        menu.add_command(label="📋 Nhân bản dòng đang chọn", command=duplicate_email)
        menu.add_command(
            label=f"⚡ Sửa hàng loạt ({n_sel:,} dòng đang chọn)...",
            command=bulk_edit_email,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"📤 Xuất nhanh {n_sel:,} dòng đang chọn (.xlsx / .csv)...",
            command=export_selected_now,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🗑 Xóa {n_sel:,} dòng đang chọn (Delete)",
            command=delete_selected,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="☑ Chọn tất cả dòng đang hiển thị (Ctrl+A)", command=tree_ctrl.select_all_visible)
        menu.add_command(label="☐ Bỏ chọn tất cả", command=tree_ctrl.clear_all)

    tree_ctrl.bind_context_menu(_build_context_menu)

    def on_close():
        if search_state["is_dirty"] and search_state["load_ok"]:
            if not save_to_csv_and_json(backup=False):
                return
        if email_window.winfo_exists():
            email_window.destroy()
        if parent is not None and parent.winfo_exists():
            try:
                parent.focus_set()
            except tk.TclError:
                pass

    # Thanh công cụ Xuất / Nạp dữ liệu đặt ngay phía trên bảng
    io_toolbar = create_card_frame(email_window, padx=10, pady=7)
    io_toolbar.pack(fill="x", padx=14, pady=(8, 0), before=search_bar)

    tk.Label(
        io_toolbar,
        text="Xuất / Nhập:",
        font=(FONT_FAMILY, 10, "bold"),
        bg="#ffffff",
        fg="#0f172a",
    ).pack(side=tk.LEFT, padx=(2, 6))

    create_modern_button(
        io_toolbar,
        "📤 Xuất để sửa (.xlsx / .csv)",
        export_for_edit,
        variant="teal",
        font_size=9,
        padx=11,
        pady=5,
    ).pack(side=tk.LEFT, padx=3)
    create_modern_button(
        io_toolbar,
        "🔄 Nạp cập nhật (Upsert)",
        import_update,
        variant="success",
        font_size=9,
        padx=11,
        pady=5,
    ).pack(side=tk.LEFT, padx=3)
    create_modern_button(
        io_toolbar,
        "📂 Nạp Trực Quan",
        import_visual,
        variant="warning",
        font_size=9,
        padx=11,
        pady=5,
    ).pack(side=tk.LEFT, padx=3)
    create_modern_button(
        io_toolbar,
        "⚡ Đồng bộ Excel Tổng",
        sync_master,
        variant="purple",
        font_size=9,
        padx=11,
        pady=5,
    ).pack(side=tk.LEFT, padx=3)
    create_modern_button(
        io_toolbar,
        "📥 Xuất Mẫu",
        lambda: export_excel_template(email_window, "email_list"),
        variant="subtle",
        font_size=9,
        padx=10,
        pady=5,
    ).pack(side=tk.LEFT, padx=3)
    create_modern_button(
        io_toolbar,
        "↩ Khôi phục sao lưu",
        restore_backup,
        variant="neutral",
        font_size=9,
        padx=11,
        pady=5,
    ).pack(side=tk.RIGHT, padx=3)

    # Thanh nút thao tác dòng neo cố định ở đáy (pack side=BOTTOM trước table_card)
    frame_buttons = tk.Frame(email_window, bg=BG_COLOR, padx=14, pady=8)
    frame_buttons.pack(side=tk.BOTTOM, fill="x", before=table_card)

    create_modern_button(frame_buttons, "+ Thêm Email", add_email, variant="success", padx=12, pady=7).pack(
        side=tk.LEFT, padx=(0, 5)
    )
    create_modern_button(frame_buttons, "✎ Sửa dòng", modify_email, variant="primary", padx=12, pady=7).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(frame_buttons, "📋 Nhân bản", duplicate_email, variant="teal", padx=12, pady=7).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(frame_buttons, "⚡ Sửa hàng loạt", bulk_edit_email, variant="purple", padx=13, pady=7).pack(
        side=tk.LEFT, padx=5
    )

    delete_menu = tk.Menu(email_window, tearoff=0, font=(FONT_FAMILY, 10))
    delete_menu.add_command(label="🗑 Xóa các dòng đang chọn (Delete)", command=delete_selected)
    delete_menu.add_command(label="⚠ Xóa toàn bộ danh mục (Có sao lưu)", command=delete_all)

    btn_del = create_modern_button(frame_buttons, "🗑 Xóa ▼", variant="danger", padx=13, pady=7)
    btn_del.configure(
        command=lambda: delete_menu.tk_popup(
            btn_del.winfo_rootx(),
            max(0, btn_del.winfo_rooty() - 56),
        )
    )
    btn_del.pack(side=tk.LEFT, padx=5)

    create_modern_button(frame_buttons, "Đóng", on_close, variant="neutral", padx=18, pady=7).pack(
        side=tk.RIGHT, padx=(6, 0)
    )
    create_modern_button(frame_buttons, "Xóa Bộ Lọc", clear_filter, variant="subtle", padx=13, pady=7).pack(
        side=tk.RIGHT, padx=5
    )

    update_table()
    make_modal(email_window, parent)
    center_window(email_window, parent)
    email_window.protocol("WM_DELETE_WINDOW", on_close)
    bind_dialog_keys(email_window, on_cancel=on_close)
