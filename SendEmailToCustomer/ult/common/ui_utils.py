import math
import os
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import pandas as pd

from ult.common.paths import get_logger

logger = get_logger(__name__)

BG_COLOR = "#e8ecef"
HEADER_BG = "#2c3e50"
HEADER_FG = "#ffffff"
ROW_EVEN_BG = "#ffffff"
ROW_ODD_BG = "#f4f6f9"
SELECT_BG = "#3498db"
SELECT_FG = "#ffffff"


def apply_app_theme(root):
    """Apply consistent ttk and background styling across the application."""
    if root is not None:
        try:
            root.configure(bg=BG_COLOR)
        except tk.TclError:
            pass

    style = ttk.Style(root)
    try:
        if "clam" in style.theme_names():
            style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(
        "Treeview",
        background=ROW_EVEN_BG,
        fieldbackground=ROW_EVEN_BG,
        foreground="#2c3e50",
        rowheight=26,
        font=("Helvetica", 10),
        borderwidth=1,
    )
    style.map(
        "Treeview",
        background=[("selected", SELECT_BG)],
        foreground=[("selected", SELECT_FG)],
    )
    style.configure(
        "Treeview.Heading",
        background=HEADER_BG,
        foreground=HEADER_FG,
        font=("Helvetica", 10, "bold"),
        relief="flat",
        padding=(6, 5),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", "#34495e")],
        foreground=[("active", HEADER_FG)],
    )
    style.configure("TCombobox", padding=4)
    style.configure("TScrollbar", gripcount=0, borderwidth=0)
    return style


def center_window(win, parent=None):
    """Center a window relative to its visible parent, or on screen if parent is hidden/None."""
    if win is None or not win.winfo_exists():
        return
    win.update_idletasks()
    width = win.winfo_width()
    height = win.winfo_height()
    if width <= 1:
        width = win.winfo_reqwidth()
    if height <= 1:
        height = win.winfo_reqheight()

    use_parent = False
    if parent is not None:
        try:
            parent_top = parent.winfo_toplevel()
            if parent_top.winfo_exists() and parent_top.winfo_viewable():
                px = parent_top.winfo_rootx()
                py = parent_top.winfo_rooty()
                pw = parent_top.winfo_width()
                ph = parent_top.winfo_height()
                if pw > 1 and ph > 1:
                    x = px + (pw - width) // 2
                    y = py + (ph - height) // 2
                    use_parent = True
        except tk.TclError:
            use_parent = False

    if not use_parent:
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = (sw - width) // 2
        y = (sh - height) // 2

    x = max(0, x)
    y = max(0, y)
    win.geometry(f"+{x}+{y}")


def _resolve_visible_owner(win, parent=None):
    """Resolve an active visible toplevel owner for transient/modal placement."""
    try:
        prev_grab = win.grab_current()
    except tk.TclError:
        prev_grab = None

    owner = None
    if prev_grab is not None and prev_grab is not win:
        try:
            prev_top = prev_grab.winfo_toplevel()
            if prev_top.winfo_exists() and prev_top.winfo_viewable():
                owner = prev_top
        except tk.TclError:
            owner = None

    if owner is None and parent is not None:
        try:
            parent_top = parent.winfo_toplevel()
            if parent_top is not win and parent_top.winfo_exists() and parent_top.winfo_viewable():
                owner = parent_top
        except tk.TclError:
            owner = None

    return owner, prev_grab


def make_modal(win, parent=None):
    """Configure a Toplevel as modal without deadlocking on hidden/withdrawn owners."""
    owner, prev_grab = _resolve_visible_owner(win, parent=parent)

    if owner is not None:
        try:
            if owner.winfo_viewable():
                win.transient(owner)
        except tk.TclError:
            pass

    restored = {"done": False}

    def release_and_restore():
        if restored["done"]:
            return
        restored["done"] = True
        try:
            win.grab_release()
        except tk.TclError:
            pass

        if prev_grab is not None and prev_grab is not win:
            try:
                if prev_grab.winfo_exists() and prev_grab.winfo_viewable():
                    prev_grab.grab_set()
                    prev_top = prev_grab.winfo_toplevel()
                    if prev_top.winfo_exists() and prev_top.winfo_viewable():
                        prev_top.focus_set()
                    return
            except tk.TclError:
                pass

        if owner is not None:
            try:
                if owner.winfo_exists() and owner.winfo_viewable():
                    owner.focus_set()
            except tk.TclError:
                pass

    def on_close():
        release_and_restore()
        try:
            if win.winfo_exists():
                win.destroy()
        except tk.TclError:
            pass

    def on_destroy(event):
        if event.widget is win:
            release_and_restore()

    win.protocol("WM_DELETE_WINDOW", on_close)
    win.bind("<Destroy>", on_destroy, add="+")

    try:
        win.lift()
        win.grab_set()
        win.focus_force()
    except tk.TclError:
        pass

    return release_and_restore


def bind_dialog_keys(win, on_submit=None, on_cancel=None):
    """Bind <Return> and <Escape> cleanly on modal dialogs."""
    if callable(on_submit):
        def _handle_return(event):
            if isinstance(event.widget, tk.Text):
                return None
            on_submit()
            return "break"

        win.bind("<Return>", _handle_return, add="+")

    cancel_cb = on_cancel if callable(on_cancel) else win.destroy

    def _handle_escape(event):
        cancel_cb()
        return "break"

    win.bind("<Escape>", _handle_escape, add="+")


def apply_column_filters(df, filters):
    """Apply case-insensitive literal substring filters across all active filter columns."""
    if df is None:
        return pd.DataFrame()
    filtered = df.copy()
    if not filters:
        return filtered

    for col, val in filters.items():
        val_str = str(val).strip() if val is not None else ""
        if val_str and col in filtered.columns:
            mask = filtered[col].astype(str).str.contains(
                val_str, case=False, regex=False, na=False
            )
            filtered = filtered[mask]
    return filtered


def _format_cell_value(val):
    if val is None:
        return ""
    if not isinstance(val, (list, dict, tuple, set)):
        try:
            if pd.isna(val):
                return ""
        except (TypeError, ValueError):
            pass
    return str(val)


def populate_treeview(tree, df, columns=None, filters=None, use_df_index_iid=False):
    """Populate a ttk.Treeview using itertuples, alternating row tags, and filter headings."""
    if tree is None or not tree.winfo_exists():
        return

    if columns is not None:
        cols = list(columns)
    elif df is not None and len(df.columns) > 0:
        cols = list(df.columns)
    else:
        cols = list(tree["columns"])

    if list(tree["columns"]) != cols:
        tree["columns"] = cols

    tree.delete(*tree.get_children())
    tree.tag_configure("even", background=ROW_EVEN_BG)
    tree.tag_configure("odd", background=ROW_ODD_BG)

    if df is not None and not df.empty and cols:
        if list(df.columns) == cols:
            iter_df = df
        else:
            iter_df = df.reindex(columns=cols, fill_value="")
            iter_df.index = df.index

        for row_pos, row in enumerate(iter_df.itertuples(index=True, name=None)):
            df_idx = row[0]
            values = tuple(_format_cell_value(v) for v in row[1:])
            tag = "even" if row_pos % 2 == 0 else "odd"
            try:
                if use_df_index_iid:
                    iid = str(df_idx)
                    if tree.exists(iid):
                        tree.insert("", "end", values=values, tags=(tag,))
                    else:
                        tree.insert("", "end", iid=iid, values=values, tags=(tag,))
                else:
                    tree.insert("", "end", values=values, tags=(tag,))
            except tk.TclError as exc:
                logger.warning("Failed inserting tree row %r: %s", df_idx, exc)
                continue

    active_filters = filters or {}
    for col in cols:
        val = active_filters.get(col)
        val_str = str(val).strip() if val is not None else ""
        if val_str:
            tree.heading(col, text=f"{col} [Lọc: {val_str}]")
        else:
            tree.heading(col, text=str(col))

    tree.update_idletasks()


def open_filter_dialog(parent, column, current_value, on_apply):
    """Open a modal column filter dialog with keyboard ergonomics."""
    win = tk.Toplevel(parent)
    win.title(f"Lọc - {column}")
    win.geometry("360x165")
    win.resizable(False, False)
    win.configure(bg=BG_COLOR)

    tk.Label(
        win,
        text=f"Nhập giá trị lọc cho '{column}':",
        font=("Helvetica", 11),
        bg=BG_COLOR,
        fg="#2c3e50",
    ).pack(pady=(16, 8), padx=16, anchor="w")

    entry = tk.Entry(win, width=34, font=("Helvetica", 11))
    entry.pack(pady=4, padx=16, fill="x")
    if current_value:
        entry.insert(0, str(current_value))
        entry.selection_range(0, tk.END)

    def _apply():
        val = entry.get().strip()
        win.destroy()
        if callable(on_apply):
            on_apply(val)

    def _clear():
        win.destroy()
        if callable(on_apply):
            on_apply("")

    btn_frame = tk.Frame(win, bg=BG_COLOR)
    btn_frame.pack(pady=14)
    tk.Button(
        btn_frame,
        text="Áp dụng",
        command=_apply,
        font=("Helvetica", 10, "bold"),
        bg="#3498db",
        fg="white",
        padx=14,
        pady=5,
    ).pack(side=tk.LEFT, padx=6)
    tk.Button(
        btn_frame,
        text="Xóa lọc",
        command=_clear,
        font=("Helvetica", 10, "bold"),
        bg="#f39c12",
        fg="white",
        padx=14,
        pady=5,
    ).pack(side=tk.LEFT, padx=6)
    tk.Button(
        btn_frame,
        text="Hủy",
        command=win.destroy,
        font=("Helvetica", 10, "bold"),
        bg="#95a5a6",
        fg="white",
        padx=14,
        pady=5,
    ).pack(side=tk.LEFT, padx=6)

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=_apply, on_cancel=win.destroy)
    entry.focus_set()


def open_excel_converter_dialog(parent, excel_path, output_suffix, on_converted):
    """Open a modal Excel sheet/range selector and export the selected range to CSV."""
    if not excel_path or not os.path.exists(excel_path):
        messagebox.showwarning(
            "Cảnh báo", "Vui lòng chọn file Excel hợp lệ!", parent=parent
        )
        return

    try:
        xl = pd.ExcelFile(excel_path)
        sheet_names = xl.sheet_names
    except Exception as exc:
        logger.exception("Cannot read Excel file %s", excel_path)
        messagebox.showerror("Lỗi", f"Không thể đọc file Excel: {exc}", parent=parent)
        return

    if not sheet_names:
        messagebox.showwarning(
            "Cảnh báo", "File Excel không có sheet nào!", parent=parent
        )
        return

    win = tk.Toplevel(parent)
    win.title("Chọn sheet và vùng dữ liệu")
    win.geometry("430x310")
    win.resizable(False, False)
    win.configure(bg=BG_COLOR)

    form = tk.Frame(win, bg=BG_COLOR, padx=16, pady=12)
    form.pack(fill="both", expand=True)

    tk.Label(form, text="Chọn sheet:", font=("Helvetica", 11), bg=BG_COLOR).grid(
        row=0, column=0, sticky="w", pady=6
    )
    sheet_var = tk.StringVar(value=sheet_names[0])
    sheet_menu = ttk.Combobox(
        form,
        textvariable=sheet_var,
        values=sheet_names,
        state="readonly",
        font=("Helvetica", 11),
        width=24,
    )
    sheet_menu.grid(row=0, column=1, sticky="ew", pady=6, padx=(8, 0))

    tk.Label(form, text="Dòng bắt đầu (từ 0):", font=("Helvetica", 11), bg=BG_COLOR).grid(
        row=1, column=0, sticky="w", pady=6
    )
    entry_row_start = tk.Entry(form, width=12, font=("Helvetica", 11))
    entry_row_start.grid(row=1, column=1, sticky="w", pady=6, padx=(8, 0))
    entry_row_start.insert(0, "0")

    tk.Label(
        form, text="Dòng kết thúc (trống = hết):", font=("Helvetica", 11), bg=BG_COLOR
    ).grid(row=2, column=0, sticky="w", pady=6)
    entry_row_end = tk.Entry(form, width=12, font=("Helvetica", 11))
    entry_row_end.grid(row=2, column=1, sticky="w", pady=6, padx=(8, 0))

    tk.Label(form, text="Cột bắt đầu (từ 0):", font=("Helvetica", 11), bg=BG_COLOR).grid(
        row=3, column=0, sticky="w", pady=6
    )
    entry_col_start = tk.Entry(form, width=12, font=("Helvetica", 11))
    entry_col_start.grid(row=3, column=1, sticky="w", pady=6, padx=(8, 0))
    entry_col_start.insert(0, "0")

    tk.Label(
        form, text="Cột kết thúc (trống = hết):", font=("Helvetica", 11), bg=BG_COLOR
    ).grid(row=4, column=0, sticky="w", pady=6)
    entry_col_end = tk.Entry(form, width=12, font=("Helvetica", 11))
    entry_col_end.grid(row=4, column=1, sticky="w", pady=6, padx=(8, 0))

    form.columnconfigure(1, weight=1)

    def _parse_bound(raw_val, label, default_val=None):
        text = raw_val.strip()
        if not text:
            return default_val
        value = int(text)
        if value < 0:
            raise ValueError(f"{label} phải là số nguyên không âm!")
        return value

    def do_convert():
        try:
            sheet = sheet_var.get()
            row_start = _parse_bound(entry_row_start.get(), "Dòng bắt đầu", 0)
            row_end = _parse_bound(entry_row_end.get(), "Dòng kết thúc", None)
            col_start = _parse_bound(entry_col_start.get(), "Cột bắt đầu", 0)
            col_end = _parse_bound(entry_col_end.get(), "Cột kết thúc", None)

            df = pd.read_excel(excel_path, sheet_name=sheet, header=None)
            df = df.iloc[row_start:row_end, col_start:col_end]

            base_name = os.path.splitext(os.path.basename(excel_path))[0]
            output_csv = os.path.join(
                os.path.dirname(excel_path), f"{base_name}{output_suffix}.csv"
            )
            df.to_csv(output_csv, index=False, header=False, encoding="utf-8-sig")

            if callable(on_converted):
                on_converted(excel_path, output_csv)

            messagebox.showinfo(
                "Thành công",
                f"Đã convert file Excel sang CSV:\n{output_csv}",
                parent=win,
            )
            win.destroy()
        except Exception as exc:
            logger.exception("Excel conversion failed for %s", excel_path)
            messagebox.showerror(
                "Lỗi", f"Không thể convert file Excel: {exc}", parent=win
            )

    btn_frame = tk.Frame(win, bg=BG_COLOR)
    btn_frame.pack(pady=(4, 14))
    tk.Button(
        btn_frame,
        text="Convert",
        command=do_convert,
        font=("Helvetica", 11, "bold"),
        bg="#f39c12",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        btn_frame,
        text="Hủy",
        command=win.destroy,
        font=("Helvetica", 11, "bold"),
        bg="#95a5a6",
        fg="white",
        padx=18,
        pady=6,
    ).pack(side=tk.LEFT, padx=8)

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=do_convert, on_cancel=win.destroy)
    entry_row_start.focus_set()


def open_dynamic_form_dialog(
    parent,
    title,
    fields,
    initial_values=None,
    required_fields=None,
    on_save=None,
):
    """Open a scrollable multi-column add/edit form modal with required validation."""
    field_list = list(fields or [])
    init_map = dict(initial_values or {})
    req_set = set(required_fields or [])

    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=BG_COLOR)

    if not field_list:
        tk.Label(
            win,
            text="Không có trường dữ liệu nào để hiển thị.",
            font=("Helvetica", 11),
            bg=BG_COLOR,
        ).pack(padx=24, pady=20)
        tk.Button(
            win,
            text="Đóng",
            command=win.destroy,
            font=("Helvetica", 11, "bold"),
            bg="#e74c3c",
            fg="white",
            padx=18,
            pady=6,
        ).pack(pady=(0, 16))
        make_modal(win, parent)
        center_window(win, parent)
        bind_dialog_keys(win, on_cancel=win.destroy)
        return

    num_fields = len(field_list)
    max_rows = 12 if num_fields <= 12 else 15
    num_grid_cols = max(1, math.ceil(num_fields / max_rows))
    rows_per_col = min(max_rows, math.ceil(num_fields / num_grid_cols))

    container = tk.Frame(win, bg=BG_COLOR)
    container.pack(fill="both", expand=True, padx=10, pady=(10, 4))

    canvas = tk.Canvas(container, bg=BG_COLOR, highlightthickness=0)
    scrollbar_y = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    scrollbar_x = ttk.Scrollbar(container, orient="horizontal", command=canvas.xview)
    scrollable_frame = tk.Frame(canvas, bg=BG_COLOR)

    scrollable_frame.bind(
        "<Configure>",
        lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
    )
    canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
    canvas.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)

    canvas.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    scrollbar_x.grid(row=1, column=0, sticky="ew")
    container.columnconfigure(0, weight=1)
    container.rowconfigure(0, weight=1)

    entries = {}
    first_entry = None
    for idx, field in enumerate(field_list):
        grid_col = idx // rows_per_col
        grid_row = idx % rows_per_col

        tk.Label(
            scrollable_frame,
            text=f"{field}:",
            font=("Helvetica", 11),
            bg=BG_COLOR,
            fg="#2c3e50",
        ).grid(row=grid_row, column=grid_col * 3, padx=(10, 6), pady=6, sticky="e")

        entry = tk.Entry(scrollable_frame, width=32, font=("Helvetica", 11))
        entry.grid(row=grid_row, column=grid_col * 3 + 1, padx=4, pady=6, sticky="w")
        init_val = _format_cell_value(init_map.get(field, ""))
        if init_val:
            entry.insert(0, init_val)
        entries[field] = entry
        if first_entry is None:
            first_entry = entry

        if field in req_set:
            tk.Label(
                scrollable_frame,
                text="*",
                fg="#e74c3c",
                font=("Helvetica", 11, "bold"),
                bg=BG_COLOR,
            ).grid(row=grid_row, column=grid_col * 3 + 2, padx=(0, 8), sticky="w")

    def _submit():
        values = {field: entries[field].get() for field in field_list}
        missing = [f for f in field_list if f in req_set and not str(values[f]).strip()]
        if missing:
            messagebox.showwarning(
                "Cảnh báo",
                f"Vui lòng điền đầy đủ các trường bắt buộc!\nThiếu: {', '.join(missing)}",
                parent=win,
            )
            entries[missing[0]].focus_set()
            return

        if callable(on_save):
            result = on_save(values)
            if result is False:
                return
        if win.winfo_exists():
            win.destroy()

    btn_frame = tk.Frame(win, bg=BG_COLOR)
    btn_frame.pack(pady=12)
    tk.Button(
        btn_frame,
        text="Lưu",
        command=_submit,
        font=("Helvetica", 11, "bold"),
        bg="#27ae60",
        fg="white",
        padx=22,
        pady=7,
    ).pack(side=tk.LEFT, padx=8)
    tk.Button(
        btn_frame,
        text="Hủy",
        command=win.destroy,
        font=("Helvetica", 11, "bold"),
        bg="#95a5a6",
        fg="white",
        padx=22,
        pady=7,
    ).pack(side=tk.LEFT, padx=8)

    window_width = min(460 + 360 * (num_grid_cols - 1), 1060)
    window_height = min(130 + 42 * rows_per_col, 620)
    win.geometry(f"{window_width}x{window_height}")

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=_submit, on_cancel=win.destroy)
    if first_entry is not None:
        first_entry.focus_set()


def register_global_shortcuts(root, on_open_config):
    """Register global Shift+Alt+S shortcut via bind_all with event.serial dedup."""
    last_serial = [None]

    def _trigger(event):
        serial = getattr(event, "serial", None)
        if serial is not None and serial == last_serial[0]:
            return "break"
        last_serial[0] = serial
        if callable(on_open_config):
            on_open_config()
        return "break"

    def _on_global_keypress(event):
        state = getattr(event, "state", 0)
        has_shift = (state & 0x0001) != 0
        has_ctrl = (state & 0x0004) != 0
        if sys.platform == "win32":
            has_alt = (state & 0x20000) != 0
        else:
            has_alt = (state & 0x20000) != 0 or (state & 0x0008) != 0

        is_s_key = (
            getattr(event, "keycode", None) == 83
            or str(getattr(event, "keysym", "")).lower() == "s"
        )
        if is_s_key and has_shift and not has_ctrl and has_alt:
            return _trigger(event)
        return None

    for seq in ("<Shift-Alt-S>", "<Shift-Alt-s>", "<Alt-Shift-S>", "<Alt-Shift-s>"):
        try:
            root.bind_all(seq, _trigger, add="+")
        except tk.TclError:
            pass
    for seq in ("<Shift-Alt-KeyPress>", "<Alt-Shift-KeyPress>", "<KeyPress>"):
        try:
            root.bind_all(seq, _on_global_keypress, add="+")
        except tk.TclError:
            pass
