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
    DATA_CATALOG_COLUMNS,
    normalize_data_catalog_df,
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

SHOW_COLUMNS = list(DATA_CATALOG_COLUMNS)
# Khớp với CATALOG_REQUIRED_KEYS["data"]: cho phép sửa các dòng chưa cấu hình quy tắc gửi hoặc dòng MSKH rỗng hợp lệ
CORE_REQUIRED_FIELDS = ["SS", "Mã hàng"]
MULTILINE_DATA_FIELDS = {"Yêu cầu đặc biệt khi gửi dữ liệu"}
BULK_EDIT_DATA_FIELDS = [c for c in SHOW_COLUMNS if c not in CATALOG_KEYS["data"]]
DATA_FIELD_HINTS = {
    "Đối tượng gửi dữ liệu": "Gợi ý: MONTH / WEEK / GROUP SESSION / DAY / ORDER",
    "Nguồn dữ liệu": "Gợi ý: MAP / KJS",
    "Gui_DL": "Gợi ý: DD / TB",
    "Nơi nhận dữ liệu": "Tên KH nhận mail (ghép nhiều KH bằng dấu &, vd: SPO & CANON VN)",
    "DUNG LƯỢNG 1 LẦN GỬI": "Dung lượng tối đa 1 file ZIP (MB), vd: 8.0",
}


def open_data_window(parent):
    data_dir = get_datasetc_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_file_path = str(data_dir / "data.csv")

    filters: dict[str, str] = {}
    view_state = {"query": "", "is_dirty": False, "load_ok": True}
    ctrl_ref: dict[str, CheckboxTreeviewController | None] = {"ctrl": None}

    def _load_catalog() -> pd.DataFrame:
        if os.path.exists(csv_file_path):
            try:
                loaded = read_csv_with_fallback(csv_file_path, dtype=str, keep_default_na=False)
                norm = normalize_data_catalog_df(loaded)
                view_state["load_ok"] = True
                return norm
            except Exception as exc:
                logger.exception("Lỗi khi đọc data.csv: %s", exc)
                view_state["load_ok"] = False
                messagebox.showerror(
                    "Lỗi đọc file",
                    f"Không thể đọc file data.csv:\n{exc}\n(Chế độ bảo vệ đã bật để tránh ghi đè dữ liệu cũ)",
                    parent=parent,
                )
                return pd.DataFrame(columns=SHOW_COLUMNS)
        empty = pd.DataFrame(columns=SHOW_COLUMNS)
        empty.to_csv(csv_file_path, index=False, encoding="utf-8-sig")
        return empty

    original_df = _load_catalog()
    data_df = original_df.copy()

    data_window = tk.Toplevel(parent)
    data_window.title("Quản Lý Danh Mục Mã Hàng Gửi Mail (data.csv)")
    data_window.geometry("1260x680")
    data_window.minsize(920, 480)
    data_window.configure(bg=BG_COLOR)
    try:
        data_window.state("zoomed")
    except tk.TclError:
        pass

    header = tk.Frame(data_window, bg=HEADER_BG, padx=18, pady=10)
    header.pack(fill="x")
    tk.Label(
        header,
        text="DANH MỤC MÃ HÀNG & QUY TẮC GỬI DỮ LIỆU KHÁCH HÀNG (data.csv)",
        font=(FONT_FAMILY, 12, "bold"),
        bg=HEADER_BG,
        fg=HEADER_FG,
    ).pack(side=tk.LEFT)

    count_var = tk.StringVar(value="")

    def _on_search(q: str):
        nonlocal data_df
        view_state["query"] = q
        data_df = apply_column_filters(original_df, filters, query=q)
        update_table(data_df)

    search_bar, search_var, _ = attach_quick_search_bar(
        data_window,
        on_search=_on_search,
        count_var=count_var,
        bind_window=data_window,
        placeholder="Tích ☑ để chọn nhiều dòng • Shift+Click tích dải • Chuột phải mở menu nhanh",
        on_select_visible=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].select_all_visible(),
        on_clear_selection=lambda: ctrl_ref["ctrl"] and ctrl_ref["ctrl"].clear_all(),
    )
    search_bar.pack(fill="x", padx=14, pady=(10, 6))

    table_card = create_card_frame(data_window, padx=8, pady=8)
    table_card.pack(pady=(0, 6), padx=14, fill="both", expand=True)

    col_widths = {
        "SS": 135,
        "Mã hàng": 90,
        "MSKH": 95,
        "Part Number": 115,
        "Đối tượng gửi dữ liệu": 120,
        "Nguồn dữ liệu": 110,
        "Yêu cầu đặc biệt khi gửi dữ liệu": 235,
        "Gui_DL": 80,
        "Nơi nhận dữ liệu": 145,
        "DUNG LƯỢNG 1 LẦN GỬI": 110,
    }

    tree = ttk.Treeview(table_card, columns=SHOW_COLUMNS, show="headings", height=10)
    tree_ctrl = CheckboxTreeviewController(
        tree,
        SHOW_COLUMNS,
        bind_window=data_window,
        count_var=count_var,
        on_delete=lambda: delete_selected_data(),
    )
    ctrl_ref["ctrl"] = tree_ctrl

    for col in SHOW_COLUMNS:
        tree.heading(
            col,
            text=col,
            command=lambda c=col: show_filter_entry(c),
        )
        anc = "w" if col in ("Yêu cầu đặc biệt khi gửi dữ liệu", "Nơi nhận dữ liệu") else "center"
        tree.column(col, width=col_widths.get(col, 130), anchor=anc)

    scrollbar_y = ttk.Scrollbar(table_card, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(table_card, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    table_card.columnconfigure(0, weight=1)
    table_card.rowconfigure(0, weight=1)

    def update_table(df_to_show=None):
        nonlocal data_df
        tree_ctrl.prune_valid_indices(original_df)
        if df_to_show is None:
            data_df = apply_column_filters(original_df, filters, query=view_state["query"])
        else:
            data_df = df_to_show
        populate_treeview(
            tree,
            data_df,
            columns=SHOW_COLUMNS,
            filters=filters,
            use_df_index_iid=True,
            count_var=count_var,
            total_count=len(original_df),
            checkbox_ctrl=tree_ctrl,
        )

    def save_to_csv(backup: bool = False) -> bool:
        nonlocal original_df
        try:
            os.makedirs(os.path.dirname(csv_file_path), exist_ok=True)
            if backup and os.path.isfile(csv_file_path):
                backup_catalog_file(csv_file_path, backup_dir=get_backup_dir())
            original_df = normalize_data_catalog_df(original_df)
            original_df.to_csv(csv_file_path, index=False, encoding="utf-8-sig")
            view_state["is_dirty"] = False
            view_state["load_ok"] = True
            return True
        except OSError as exc:
            logger.exception("Không thể lưu data.csv: %s", exc)
            messagebox.showerror(
                "File đang bị khóa",
                f"Không thể ghi vào data.csv (có thể đang mở trong Excel):\n{exc}",
                parent=data_window,
            )
            return False

    def _open_add_or_duplicate(initial_values: dict | None = None, dialog_title: str = "Thêm Mã Hàng Vào Danh Mục Data"):
        def _on_save(values):
            nonlocal original_df
            new_row = {col: values.get(col, "") for col in SHOW_COLUMNS}
            dup_idx, key_desc = find_duplicate_key_index(original_df, "data", new_row)
            if dup_idx is not None:
                overwrite = messagebox.askyesno(
                    "Trùng khóa danh mục",
                    f"Khóa ({key_desc}) đã tồn tại trong danh mục!\n\n"
                    "Bạn có muốn CẬP NHẬT đè lên dòng cũ đó không?\n"
                    "(Chọn 'No' để giữ nguyên cửa sổ nhập và sửa lại mã khóa khác)",
                    parent=data_window,
                )
                if not overwrite:
                    return False
                for col in SHOW_COLUMNS:
                    original_df.at[dup_idx, col] = new_row[col]
                view_state["is_dirty"] = True
                save_to_csv(backup=True)
                update_table()
                return True

            if original_df.empty:
                original_df = pd.DataFrame([new_row], columns=SHOW_COLUMNS)
            else:
                original_df.loc[len(original_df)] = new_row
            view_state["is_dirty"] = True
            save_to_csv(backup=False)
            update_table()
            return True

        open_dynamic_form_dialog(
            parent=data_window,
            title=dialog_title,
            fields=SHOW_COLUMNS,
            initial_values=initial_values,
            required_fields=CORE_REQUIRED_FIELDS,
            multiline_fields=MULTILINE_DATA_FIELDS,
            on_save=_on_save,
        )

    def add_data():
        _open_add_or_duplicate(None, "Thêm Mã Hàng Vào Danh Mục Data")

    def duplicate_data():
        index = tree_ctrl.get_single_focus_index(original_df, data_df)
        if index is None or index not in original_df.index:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn 1 dòng mẫu để nhân bản!", parent=data_window)
            return
        seed = {col: original_df.at[index, col] for col in SHOW_COLUMNS}
        _open_add_or_duplicate(seed, "Nhân Bản Dòng Danh Mục Data (Sửa SS / Mã hàng / MSKH trước khi lưu)")

    def modify_data():
        index = tree_ctrl.get_single_focus_index(original_df, data_df)
        if index is None or index not in original_df.index:
            messagebox.showwarning("Chưa chọn dòng", "Vui lòng chọn một dòng để sửa!", parent=data_window)
            return

        current_data = {col: original_df.at[index, col] for col in SHOW_COLUMNS}

        def _on_save(values):
            nonlocal original_df
            dup_idx, key_desc = find_duplicate_key_index(original_df, "data", values, exclude_index=index)
            if dup_idx is not None:
                messagebox.showwarning(
                    "Trùng khóa danh mục",
                    f"Khóa mới ({key_desc}) bị trùng với một dòng khác đã có trong data.csv!\n"
                    "Vui lòng kiểm tra lại SS / Mã hàng / MSKH.",
                    parent=data_window,
                )
                return False
            for col in SHOW_COLUMNS:
                if col in values:
                    original_df.at[index, col] = values[col]
            view_state["is_dirty"] = True
            save_to_csv(backup=False)
            update_table()
            return True

        open_dynamic_form_dialog(
            parent=data_window,
            title="Chỉnh Sửa Dòng Danh Mục Data",
            fields=SHOW_COLUMNS,
            initial_values=current_data,
            required_fields=CORE_REQUIRED_FIELDS,
            multiline_fields=MULTILINE_DATA_FIELDS,
            on_save=_on_save,
        )

    def bulk_edit_data():
        indices = tree_ctrl.get_effective_indices(original_df, data_df)
        if not indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng để sửa hàng loạt!",
                parent=data_window,
            )
            return

        def _apply_bulk(changes: dict[str, str]):
            nonlocal original_df
            for idx in indices:
                if idx in original_df.index:
                    for col, val in changes.items():
                        original_df.at[idx, col] = val
            view_state["is_dirty"] = True
            if save_to_csv(backup=True):
                update_table()
                messagebox.showinfo(
                    "Đã sửa hàng loạt",
                    f"Đã cập nhật {len(changes)} cột cho {len(indices):,} dòng (đã tạo bản sao lưu tự động).",
                    parent=data_window,
                )
            return True

        open_bulk_edit_dialog(
            parent=data_window,
            title="Sửa Hàng Loạt Quy Tắc Gửi Dữ Liệu (data.csv)",
            fields=BULK_EDIT_DATA_FIELDS,
            row_count=len(indices),
            multiline_fields=MULTILINE_DATA_FIELDS,
            field_hints=DATA_FIELD_HINTS,
            on_apply=_apply_bulk,
        )

    tree_ctrl.bind_double_click(lambda _event: modify_data())

    def delete_selected_data():
        nonlocal original_df
        indices = tree_ctrl.get_effective_indices(original_df, data_df)
        if not indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất một dòng để xóa!",
                parent=data_window,
            )
            return

        if not messagebox.askyesno(
            "Xác nhận xóa (Có tự động sao lưu)",
            f"Xóa {len(indices):,} dòng đang chọn khỏi data.csv?\n"
            "(Hệ thống sẽ tự động sao lưu bản cũ vào DATASETC/backup/ trước khi xóa)",
            parent=data_window,
        ):
            return

        prev_df = original_df.copy()
        original_df = original_df.drop(index=indices, errors="ignore").reset_index(drop=True)
        view_state["is_dirty"] = True
        if save_to_csv(backup=True):
            tree_ctrl.checked_ids.clear()
            update_table()
        else:
            original_df = prev_df

    def delete_all_data():
        nonlocal original_df
        if original_df.empty:
            return
        if messagebox.askyesno(
            "Xác nhận xóa toàn bộ (Có tự động sao lưu)",
            f"Bạn có chắc chắn muốn xóa toàn bộ {len(original_df):,} dòng trong data.csv?\n"
            "(Bản sao lưu sẽ được lưu tự động vào DATASETC/backup/ để có thể khôi phục)",
            parent=data_window,
        ):
            prev_df = original_df.copy()
            original_df = pd.DataFrame(columns=SHOW_COLUMNS)
            view_state["is_dirty"] = True
            if save_to_csv(backup=True):
                tree_ctrl.checked_ids.clear()
                update_table()
            else:
                original_df = prev_df

    def _after_catalog_applied(new_df: pd.DataFrame):
        nonlocal original_df
        original_df = normalize_data_catalog_df(new_df)
        tree_ctrl.checked_ids.clear()
        view_state["is_dirty"] = False
        view_state["load_ok"] = True
        update_table()

    def import_visual():
        def _on_imported(imported_df: pd.DataFrame, mode: str, file_path: str):
            if view_state["is_dirty"] and view_state["load_ok"]:
                save_to_csv(backup=False)
            handle_visual_import(
                data_window,
                "data",
                imported_df,
                mode,
                file_path,
                get_old_df=lambda: original_df,
                on_applied=_after_catalog_applied,
            )

        open_visual_excel_importer(
            parent=data_window,
            target_columns=SHOW_COLUMNS,
            title="Nạp Trực Quan Danh Mục Data Gửi Mail (Excel / CSV)",
            on_import=_on_imported,
            default_mode="merge",
            preferred_sheet="main",
            template_kind="send_data",
            multiline_columns=MULTILINE_DATA_FIELDS,
        )

    def export_for_edit():
        sel_df = tree_ctrl.get_selected_dataframe(original_df, data_df)
        export_catalog_for_editing(data_window, "data", original_df, data_df, df_selected=sel_df)

    def export_selected_now():
        sel_df = tree_ctrl.get_selected_dataframe(original_df, data_df)
        export_selected_catalog_rows(data_window, "data", sel_df)

    def import_update():
        if view_state["is_dirty"] and view_state["load_ok"]:
            save_to_csv(backup=False)
        start_catalog_update_import(
            data_window,
            "data",
            get_old_df=lambda: original_df,
            on_applied=_after_catalog_applied,
        )

    def restore_backup():
        open_restore_backup_dialog(data_window, "data", on_restored=_after_catalog_applied)

    def sync_master():
        def _after_sync(_rep):
            nonlocal original_df
            original_df = _load_catalog()
            tree_ctrl.checked_ids.clear()
            view_state["is_dirty"] = False
            update_table()

        sync_from_master_excel_dialog(data_window, on_done=_after_sync)

    def show_filter_entry(column):
        def _on_apply(value):
            if value:
                filters[column] = value
            else:
                filters.pop(column, None)
            update_table()

        open_filter_dialog(
            data_window,
            column,
            filters.get(column, ""),
            _on_apply,
        )

    def clear_filter():
        filters.clear()
        search_var.set("")
        update_table()

    def _build_context_menu(menu: tk.Menu, clicked_idx: int | None):
        eff = tree_ctrl.get_effective_indices(original_df, data_df)
        n_sel = len(eff)
        if clicked_idx is not None:
            mark_lbl = "☐ Bỏ tích dòng này" if clicked_idx in tree_ctrl.checked_ids else "☑ Tích chọn dòng này"
            menu.add_command(label=mark_lbl, command=lambda i=clicked_idx: tree_ctrl.toggle_row(i))
            menu.add_separator()
        menu.add_command(label="✎ Sửa dòng đang chọn", command=modify_data)
        menu.add_command(label="📋 Nhân bản dòng đang chọn", command=duplicate_data)
        menu.add_command(
            label=f"⚡ Sửa hàng loạt ({n_sel:,} dòng đang chọn)...",
            command=bulk_edit_data,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"📤 Xuất nhanh {n_sel:,} dòng đang chọn (.xlsx / .csv)...",
            command=export_selected_now,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_command(
            label=f"🗑 Xóa {n_sel:,} dòng đang chọn (Delete)",
            command=delete_selected_data,
            state="normal" if n_sel > 0 else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="☑ Chọn tất cả dòng đang hiển thị (Ctrl+A)", command=tree_ctrl.select_all_visible)
        menu.add_command(label="☐ Bỏ chọn tất cả", command=tree_ctrl.clear_all)

    tree_ctrl.bind_context_menu(_build_context_menu)

    def on_data_close():
        if view_state["is_dirty"] and view_state["load_ok"]:
            if not save_to_csv(backup=False):
                return
        if data_window.winfo_exists():
            data_window.destroy()
        if parent is not None and parent.winfo_exists():
            try:
                parent.focus_set()
            except tk.TclError:
                pass

    # Thanh công cụ Xuất / Nạp dữ liệu đặt ngay phía trên bảng
    io_toolbar = create_card_frame(data_window, padx=10, pady=7)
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
        lambda: export_excel_template(data_window, "send_data"),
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
    frame_buttons = tk.Frame(data_window, bg=BG_COLOR, padx=14, pady=8)
    frame_buttons.pack(side=tk.BOTTOM, fill="x", before=table_card)

    create_modern_button(frame_buttons, "+ Thêm Mã Hàng", add_data, variant="success", padx=12, pady=7).pack(
        side=tk.LEFT, padx=(0, 5)
    )
    create_modern_button(frame_buttons, "✎ Sửa dòng", modify_data, variant="primary", padx=12, pady=7).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(frame_buttons, "📋 Nhân bản", duplicate_data, variant="teal", padx=12, pady=7).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(frame_buttons, "⚡ Sửa hàng loạt", bulk_edit_data, variant="purple", padx=13, pady=7).pack(
        side=tk.LEFT, padx=5
    )

    delete_menu = tk.Menu(data_window, tearoff=0, font=(FONT_FAMILY, 10))
    delete_menu.add_command(label="🗑 Xóa các dòng đang chọn (Delete)", command=delete_selected_data)
    delete_menu.add_command(label="⚠ Xóa toàn bộ dữ liệu (Có sao lưu)", command=delete_all_data)

    btn_delete = create_modern_button(frame_buttons, "🗑 Xóa ▼", variant="danger", padx=13, pady=7)
    btn_delete.configure(
        command=lambda: delete_menu.tk_popup(
            btn_delete.winfo_rootx(),
            max(0, btn_delete.winfo_rooty() - 56),
        )
    )
    btn_delete.pack(side=tk.LEFT, padx=5)

    create_modern_button(frame_buttons, "Đóng", on_data_close, variant="neutral", padx=18, pady=7).pack(
        side=tk.RIGHT, padx=(6, 0)
    )
    create_modern_button(frame_buttons, "Xóa Bộ Lọc", clear_filter, variant="subtle", padx=13, pady=7).pack(
        side=tk.RIGHT, padx=5
    )

    update_table()
    make_modal(data_window, parent)
    center_window(data_window, parent)
    data_window.protocol("WM_DELETE_WINDOW", on_data_close)
    bind_dialog_keys(data_window, on_cancel=on_data_close)
