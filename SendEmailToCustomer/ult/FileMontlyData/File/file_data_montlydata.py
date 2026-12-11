from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk
import pandas as pd

from ult.common.catalog_sync import (
    backup_catalog_file,
    export_catalog_for_editing,
    export_selected_catalog_rows,
    find_duplicate_key_index,
    get_backup_dir,
    handle_visual_import,
    normalize_monthly_catalog_df,
    open_restore_backup_dialog,
    start_catalog_update_import,
)
from ult.common.excel_studio import (
    export_excel_template,
    open_visual_excel_importer,
)
from ult.common.io_utils import (
    MONTHLY_CATALOG_COLUMNS,
    clean_text,
    read_csv_with_fallback,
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

DISPLAY_COLUMNS = list(MONTHLY_CATALOG_COLUMNS)
BULK_EDIT_MONTHLY_FIELDS = ["Chủng loại", "Khách hàng"]
MONTHLY_FIELD_HINTS = {
    "Chủng loại": "Ví dụ: FC140RD, RS385PH, SF260SA...",
    "Khách hàng": "Gợi ý: CANON / HP / DENSO",
}


def _get_csv_path() -> str:
    data_dir = get_datasetc_dir("dataMontlydata")
    data_dir.mkdir(parents=True, exist_ok=True)
    return str(data_dir / "dataMontly.csv")


def _normalize_monthly_df(raw_df: pd.DataFrame) -> pd.DataFrame:
    return normalize_monthly_catalog_df(raw_df)


def load_data() -> pd.DataFrame:
    csv_path = _get_csv_path()
    if os.path.exists(csv_path):
        try:
            loaded = read_csv_with_fallback(csv_path, dtype=str, keep_default_na=False)
            return _normalize_monthly_df(loaded)
        except Exception as exc:
            logger.warning("Failed to load Monthly data %s: %s", csv_path, exc)
            return pd.DataFrame(columns=DISPLAY_COLUMNS)
    return pd.DataFrame(columns=DISPLAY_COLUMNS)


def save_data(df: pd.DataFrame, parent=None, backup: bool = False) -> bool:
    csv_path = _get_csv_path()
    try:
        if backup and os.path.isfile(csv_path):
            backup_catalog_file(csv_path, backup_dir=get_backup_dir())
        norm = _normalize_monthly_df(df)
        norm.to_csv(csv_path, index=False, encoding="utf-8-sig")
        return True
    except OSError as exc:
        logger.exception("Failed saving Monthly data %s: %s", csv_path, exc)
        if parent is not None:
            messagebox.showerror(
                "File đang bị khóa",
                f"Không thể ghi vào dataMontly.csv (có thể đang mở trong Excel):\n{exc}",
                parent=parent,
            )
        return False


def open_data_montly_window(root):
    window = tk.Toplevel(root)
    window.title("Quản Lý Danh Mục Monthly Data (dataMontly.csv)")
    window.geometry("1160x650")
    window.minsize(880, 480)
    window.configure(bg=BG_COLOR)
    try:
        window.state("zoomed")
    except tk.TclError:
        pass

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

    header = tk.Frame(window, bg=HEADER_BG, padx=18, pady=10)
    header.pack(fill="x")
    tk.Label(
        header,
        text="DANH MỤC MÃ HÀNG BÁO CÁO MONTHLY DATA (CANON • HP • DENSO)",
        font=(FONT_FAMILY, 12, "bold"),
        bg=HEADER_BG,
        fg=HEADER_FG,
    ).pack(side=tk.LEFT)

    df = load_data()
    original_df = df.copy()
    filters: dict[str, str] = {}
    search_state = {"query": ""}
    count_var = tk.StringVar(value="")
    ctrl_ref: dict[str, CheckboxTreeviewController | None] = {"ctrl": None}

    def _get_filtered_df() -> pd.DataFrame:
        return apply_column_filters(df, filters, query=search_state["query"])

    def _on_search(q: str):
        search_state["query"] = q
        refresh_tree()

    search_bar, search_var, _ = attach_quick_search_bar(
        window,
        on_search=_on_search,
        count_var=count_var,
        bind_window=window,
        placeholder="Tích ☑ chọn nhiều dòng • Shift+Click tích dải • Chuột phải mở menu nhanh",
        on_select_visible=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].select_all_visible(),
        on_clear_selection=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].clear_all(),
    )
    search_bar.pack(fill="x", padx=14, pady=(10, 6))

    table_card = create_card_frame(window, padx=8, pady=8)
    table_card.pack(fill="both", expand=True, padx=14, pady=(0, 6))

    tree = ttk.Treeview(table_card, columns=DISPLAY_COLUMNS, show="headings", height=10)
    tree_ctrl = CheckboxTreeviewController(
        tree,
        DISPLAY_COLUMNS,
        bind_window=window,
        count_var=count_var,
        on_delete=lambda: delete_selected(),
    )
    ctrl_ref["ctrl"] = tree_ctrl

    for col in DISPLAY_COLUMNS:
        tree.heading(col, text=col)
        tree.column(col, width=260, anchor="center")

    scrollbar_y = ttk.Scrollbar(table_card, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(table_card, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    table_card.rowconfigure(0, weight=1)
    table_card.columnconfigure(0, weight=1)

    def refresh_tree():
        tree_ctrl.prune_valid_indices(df)
        filtered_df = _get_filtered_df()
        populate_treeview(
            tree,
            filtered_df,
            columns=DISPLAY_COLUMNS,
            filters=filters,
            use_df_index_iid=True,
            count_var=count_var,
            total_count=len(df),
            checkbox_ctrl=tree_ctrl,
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

    def clear_filter():
        filters.clear()
        search_var.set("")
        refresh_tree()

    def _open_add_or_duplicate(initial_values: dict | None = None, dialog_title: str = "Thêm Mã Hàng Monthly Data"):
        def _on_save(values):
            nonlocal df, original_df
            cleaned = {col: clean_text(values.get(col, "")).upper() for col in DISPLAY_COLUMNS}
            dup_idx, key_desc = find_duplicate_key_index(df, "monthly", cleaned)
            if dup_idx is not None:
                overwrite = messagebox.askyesno(
                    "Trùng khóa Monthly Data",
                    f"Khóa ({key_desc}) đã tồn tại trong danh mục Monthly Data!\n\n"
                    "Bạn có muốn CẬP NHẬT đè lên dòng cũ đó không?\n"
                    "(Chọn 'No' để giữ cửa sổ nhập và sửa lại Mã hàng / Khách hàng)",
                    parent=window,
                )
                if not overwrite:
                    return False
                for col in DISPLAY_COLUMNS:
                    df.at[dup_idx, col] = cleaned[col]
                if save_data(df, parent=window, backup=True):
                    df = load_data()
                    original_df = df.copy()
                    refresh_tree()
                return True

            if df.empty:
                df = pd.DataFrame([cleaned], columns=DISPLAY_COLUMNS)
            else:
                df.loc[len(df)] = cleaned
            df = df.reset_index(drop=True)
            if save_data(df, parent=window, backup=False):
                df = load_data()
                original_df = df.copy()
                refresh_tree()
            return True

        open_dynamic_form_dialog(
            window,
            dialog_title,
            DISPLAY_COLUMNS,
            initial_values=initial_values,
            required_fields=DISPLAY_COLUMNS,
            on_save=_on_save,
        )

    def add_data():
        _open_add_or_duplicate(None, "Thêm Mã Hàng Monthly Data")

    def duplicate_data():
        idx = tree_ctrl.get_single_focus_index(df, _get_filtered_df())
        if idx is None or idx not in df.index:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn 1 dòng mẫu để nhân bản!", parent=window)
            return
        seed = {col: df.at[idx, col] for col in DISPLAY_COLUMNS}
        _open_add_or_duplicate(seed, "Nhân Bản Mã Hàng Monthly Data (Đổi Mã hàng hoặc Khách hàng trước khi lưu)")

    def modify_data(_event=None):
        idx = tree_ctrl.get_single_focus_index(df, _get_filtered_df())
        if idx is None or idx not in df.index:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn một dòng để sửa!", parent=window)
            return

        row = df.loc[idx]
        initial_values = {col: row.get(col, "") for col in DISPLAY_COLUMNS}

        def _on_save(values):
            nonlocal df, original_df
            cleaned = {col: clean_text(values.get(col, "")).upper() for col in DISPLAY_COLUMNS}
            dup_idx, key_desc = find_duplicate_key_index(df, "monthly", cleaned, exclude_index=idx)
            if dup_idx is not None:
                messagebox.showwarning(
                    "Trùng khóa Monthly Data",
                    f"Khóa mới ({key_desc}) bị trùng với một dòng khác đã có trong dataMontly.csv!\n"
                    "Vui lòng kiểm tra lại Mã hàng / Khách hàng.",
                    parent=window,
                )
                return False
            for col in DISPLAY_COLUMNS:
                df.at[idx, col] = cleaned[col]
            if save_data(df, parent=window, backup=False):
                df = load_data()
                original_df = df.copy()
                refresh_tree()
            return True

        open_dynamic_form_dialog(
            window,
            "Sửa Mã Hàng Monthly Data",
            DISPLAY_COLUMNS,
            initial_values=initial_values,
            required_fields=DISPLAY_COLUMNS,
            on_save=_on_save,
        )

    def bulk_edit_monthly():
        indices = tree_ctrl.get_effective_indices(df, _get_filtered_df())
        if not indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng để sửa hàng loạt!",
                parent=window,
            )
            return

        def _apply_bulk(changes: dict[str, str]):
            nonlocal df, original_df
            norm_changes = {col: clean_text(val).upper() for col, val in changes.items()}
            if "Khách hàng" in norm_changes and not norm_changes["Khách hàng"]:
                messagebox.showwarning("Thiếu Khách hàng", "Cột 'Khách hàng' là cột khóa, không được xóa trắng!", parent=window)
                return False

            candidate = df.copy()
            for idx in indices:
                if idx in candidate.index:
                    for col, val in norm_changes.items():
                        candidate.at[idx, col] = val

            # Kiểm tra chống sinh trùng khóa (Mã hàng + Khách hàng) khi đổi Khách hàng hàng loạt
            key_pairs = list(zip(candidate["Mã hàng"].str.upper(), candidate["Khách hàng"].str.upper()))
            if len(key_pairs) != len(set(key_pairs)):
                messagebox.showwarning(
                    "Xung đột trùng khóa",
                    "Giá trị 'Khách hàng' mới sẽ làm trùng cặp (Mã hàng + Khách hàng) đã tồn tại trong danh mục!\n"
                    "Vui lòng bỏ chọn các mã đã có sẵn khách hàng này trước khi gán hàng loạt.",
                    parent=window,
                )
                return False

            df = candidate
            if save_data(df, parent=window, backup=True):
                df = load_data()
                original_df = df.copy()
                refresh_tree()
                messagebox.showinfo(
                    "Đã sửa hàng loạt",
                    f"Đã cập nhật {len(norm_changes)} cột cho {len(indices):,} mã hàng Monthly Data.",
                    parent=window,
                )
            return True

        open_bulk_edit_dialog(
            parent=window,
            title="Sửa Hàng Loạt Danh Mục Monthly Data",
            fields=BULK_EDIT_MONTHLY_FIELDS,
            row_count=len(indices),
            field_hints=MONTHLY_FIELD_HINTS,
            on_apply=_apply_bulk,
        )

    tree_ctrl.bind_double_click(modify_data)

    def _after_catalog_applied(new_df: pd.DataFrame):
        nonlocal df, original_df
        df = _normalize_monthly_df(new_df)
        original_df = df.copy()
        tree_ctrl.checked_ids.clear()
        refresh_tree()

    def export_monthly_for_edit():
        filt_df = _get_filtered_df()
        sel_df = tree_ctrl.get_selected_dataframe(df, filt_df)
        export_catalog_for_editing(window, "monthly", df, filt_df, df_selected=sel_df)

    def export_selected_now():
        sel_df = tree_ctrl.get_selected_dataframe(df, _get_filtered_df())
        export_selected_catalog_rows(window, "monthly", sel_df)

    def import_update():
        start_catalog_update_import(
            window,
            "monthly",
            get_old_df=lambda: df,
            on_applied=_after_catalog_applied,
        )

    def update_excel_visual():
        def _on_imported(imported_df: pd.DataFrame, mode: str, file_path: str):
            handle_visual_import(
                window,
                "monthly",
                imported_df,
                mode,
                file_path,
                get_old_df=lambda: df,
                on_applied=_after_catalog_applied,
            )

        open_visual_excel_importer(
            parent=window,
            target_columns=DISPLAY_COLUMNS,
            title="Nạp Trực Quan Danh Mục Monthly Data (Ưu tiên Sheet 'FILE GOC')",
            on_import=_on_imported,
            default_mode="merge",
            preferred_sheet="FILE GOC",
            template_kind="monthly_data",
        )

    def restore_backup():
        open_restore_backup_dialog(window, "monthly", on_restored=_after_catalog_applied)

    def delete_selected():
        nonlocal df, original_df
        idxs = tree_ctrl.get_effective_indices(df, _get_filtered_df())
        if not idxs:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 mã hàng để xóa!",
                parent=window,
            )
            return
        if not messagebox.askyesno(
            "Xác nhận xóa (Có tự động sao lưu)",
            f"Xóa {len(idxs):,} mã hàng Monthly Data đang chọn?\n"
            "(Hệ thống sẽ tự động sao lưu bản cũ vào DATASETC/backup/ trước khi xóa)",
            parent=window,
        ):
            return
        prev_df = df.copy()
        df = df.drop(index=idxs, errors="ignore").reset_index(drop=True)
        if save_data(df, parent=window, backup=True):
            original_df = df.copy()
            tree_ctrl.checked_ids.clear()
            refresh_tree()
        else:
            df = prev_df

    def delete_all():
        nonlocal df, original_df
        if df.empty:
            return
        if messagebox.askyesno(
            "Xác nhận xóa toàn bộ (Có tự động sao lưu)",
            f"Bạn có chắc chắn muốn xóa toàn bộ {len(df):,} mã hàng Monthly Data?\n"
            "(Bản sao lưu sẽ được lưu tự động vào DATASETC/backup/ để khôi phục)",
            parent=window,
        ):
            prev_df = df.copy()
            df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            if save_data(df, parent=window, backup=True):
                original_df = df.copy()
                filters.clear()
                tree_ctrl.checked_ids.clear()
                refresh_tree()
            else:
                df = prev_df

    def _build_context_menu(menu: tk.Menu, clicked_idx: int | None):
        eff = tree_ctrl.get_effective_indices(df, _get_filtered_df())
        n_sel = len(eff)
        if clicked_idx is not None:
            mark_lbl = "☐ Bỏ tích dòng này" if clicked_idx in tree_ctrl.checked_ids else "☑ Tích chọn dòng này"
            menu.add_command(label=mark_lbl, command=lambda i=clicked_idx: tree_ctrl.toggle_row(i))
            menu.add_separator()
        menu.add_command(label="✎ Sửa dòng đang chọn", command=modify_data)
        menu.add_command(label="📋 Nhân bản dòng đang chọn", command=duplicate_data)
        menu.add_command(
            label=f"⚡ Sửa hàng loạt ({n_sel:,} dòng đang chọn)...",
            command=bulk_edit_monthly,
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

    delete_menu = tk.Menu(window, tearoff=0, font=(FONT_FAMILY, 10))
    delete_menu.add_command(label="🗑 Xóa các dòng đang chọn (Delete)", command=delete_selected)
    delete_menu.add_command(label="⚠ Xóa toàn bộ danh mục (Có sao lưu)", command=delete_all)

    # Thanh công cụ Xuất / Nạp dữ liệu đặt ngay phía trên bảng
    io_toolbar = create_card_frame(window, padx=10, pady=7)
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
        export_monthly_for_edit,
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
        update_excel_visual,
        variant="warning",
        font_size=9,
        padx=11,
        pady=5,
    ).pack(side=tk.LEFT, padx=3)
    create_modern_button(
        io_toolbar,
        "📥 Xuất Mẫu",
        lambda: export_excel_template(window, "monthly_data"),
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
    frame_btn = tk.Frame(window, bg=BG_COLOR, padx=14, pady=8)
    frame_btn.pack(side=tk.BOTTOM, fill="x", before=table_card)

    create_modern_button(frame_btn, "+ Thêm Mã Hàng", add_data, variant="success", padx=12, pady=7).pack(
        side=tk.LEFT, padx=(0, 5)
    )
    create_modern_button(frame_btn, "✎ Sửa dòng", modify_data, variant="primary", padx=12, pady=7).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(frame_btn, "📋 Nhân bản", duplicate_data, variant="teal", padx=12, pady=7).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(frame_btn, "⚡ Sửa hàng loạt", bulk_edit_monthly, variant="purple", padx=13, pady=7).pack(
        side=tk.LEFT, padx=5
    )

    btn_delete = create_modern_button(frame_btn, "🗑 Xóa ▼", variant="danger", padx=13, pady=7)
    btn_delete.configure(
        command=lambda: delete_menu.tk_popup(
            btn_delete.winfo_rootx(),
            max(0, btn_delete.winfo_rooty() - 56),
        )
    )
    btn_delete.pack(side=tk.LEFT, padx=5)

    create_modern_button(frame_btn, "Đóng", on_close, variant="neutral", padx=18, pady=7).pack(
        side=tk.RIGHT, padx=(6, 0)
    )
    create_modern_button(frame_btn, "Xóa Bộ Lọc", clear_filter, variant="subtle", padx=13, pady=7).pack(
        side=tk.RIGHT, padx=5
    )

    refresh_tree()
    center_window(window, root)
