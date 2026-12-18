from __future__ import annotations

import datetime
import math
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd

from ult.common.io_utils import clean_text, read_tabular_file
from ult.common.paths import get_logger

logger = get_logger(__name__)

FONT_FAMILY = "Segoe UI"
BG_COLOR = "#f0f4f8"
CARD_BG = "#ffffff"
CARD_BORDER = "#cbd5e1"
HEADER_BG = "#1e293b"
HEADER_FG = "#ffffff"
TEXT_PRIMARY = "#0f172a"
TEXT_MUTED = "#475569"
ROW_EVEN_BG = "#ffffff"
ROW_ODD_BG = "#f8fafc"
SELECT_BG = "#2563eb"
SELECT_FG = "#ffffff"
CHECK_COL_ID = "__chk__"
CHECK_ON = "☑"
CHECK_OFF = "☐"

BUTTON_VARIANTS = {
    "primary": ("#2563eb", "#1d4ed8", "#ffffff"),
    "success": ("#16a34a", "#15803d", "#ffffff"),
    "warning": ("#d97706", "#b45309", "#ffffff"),
    "danger": ("#dc2626", "#b91c1c", "#ffffff"),
    "purple": ("#7c3aed", "#6d28d9", "#ffffff"),
    "teal": ("#0d9488", "#0f766e", "#ffffff"),
    "neutral": ("#64748b", "#475569", "#ffffff"),
    "subtle": ("#e2e8f0", "#cbd5e1", "#0f172a"),
}


class TaskCancelledError(Exception):
    """Raised inside a background worker when the user clicks Cancel."""


class TaskProgress:
    """Thread-safe progress reporter passed to background worker functions."""

    def __init__(self, msg_queue: queue.Queue | None = None, cancel_event: threading.Event | None = None):
        self._queue = msg_queue
        self.cancel_event = cancel_event or threading.Event()

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise TaskCancelledError("Tác vụ đã được người dùng hủy.")

    def update(self, current: int = 0, total: int = 0, message: str = "") -> None:
        if self._queue is not None:
            self._queue.put(("progress", current, total, message))

    def log(self, message: str) -> None:
        if self._queue is not None and message:
            self._queue.put(("log", message))


def create_modern_button(
    parent,
    text: str,
    command=None,
    variant: str = "primary",
    font_size: int = 10,
    bold: bool = True,
    padx: int = 14,
    pady: int = 7,
    width: int | None = None,
) -> tk.Button:
    """Create a flat modern button with Segoe UI typography and hover transition."""
    bg, hover_bg, fg = BUTTON_VARIANTS.get(variant, BUTTON_VARIANTS["primary"])
    font_spec = (FONT_FAMILY, font_size, "bold") if bold else (FONT_FAMILY, font_size)
    kwargs = {
        "text": text,
        "command": command,
        "font": font_spec,
        "bg": bg,
        "fg": fg,
        "activebackground": hover_bg,
        "activeforeground": fg,
        "relief": "flat",
        "bd": 0,
        " highlightthickness": 0,
        "padx": padx,
        "pady": pady,
        "cursor": "hand2",
    }
    # Fix key without leading space
    kwargs.pop(" highlightthickness", None)
    kwargs["highlightthickness"] = 0
    if width is not None:
        kwargs["width"] = width

    btn = tk.Button(parent, **kwargs)

    def _on_enter(_evt):
        if str(btn["state"]) != "disabled":
            btn.configure(bg=hover_bg)

    def _on_leave(_evt):
        if str(btn["state"]) != "disabled":
            btn.configure(bg=bg)

    btn.bind("<Enter>", _on_enter, add="+")
    btn.bind("<Leave>", _on_leave, add="+")
    return btn


def create_card_frame(parent, padx: int = 14, pady: int = 10) -> tk.Frame:
    """Create a white card container with subtle 1px border."""
    card = tk.Frame(
        parent,
        bg=CARD_BG,
        highlightbackground=CARD_BORDER,
        highlightthickness=1,
        padx=padx,
        pady=pady,
    )
    return card


def apply_app_theme(root):
    """Apply consistent Modern Clean Segoe UI ttk styling across the application."""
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
        foreground=TEXT_PRIMARY,
        rowheight=28,
        font=(FONT_FAMILY, 10),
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
        font=(FONT_FAMILY, 10, "bold"),
        relief="flat",
        padding=(8, 6),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", "#334155")],
        foreground=[("active", HEADER_FG)],
    )
    style.configure(
        "TCombobox",
        padding=4,
        font=(FONT_FAMILY, 10),
    )
    style.configure(
        "Horizontal.TProgressbar",
        troughcolor="#e2e8f0",
        background="#2563eb",
        bordercolor="#cbd5e1",
        lightcolor="#3b82f6",
        darkcolor="#1d4ed8",
        thickness=16,
    )
    style.configure("TScrollbar", gripcount=0, borderwidth=0)
    return style


def center_window(win, parent=None):
    """Center a non-zoomed window and clamp its size/position inside the visible screen work area."""
    if win is None or not win.winfo_exists():
        return
    try:
        if str(win.state()) == "zoomed":
            return
    except tk.TclError:
        pass

    win.update_idletasks()
    width = win.winfo_width()
    height = win.winfo_height()
    if width <= 1:
        width = win.winfo_reqwidth()
    if height <= 1:
        height = win.winfo_reqheight()

    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    max_w = max(640, sw - 32)
    max_h = max(460, sh - 76)
    clamped = False
    if width > max_w:
        width = max_w
        clamped = True
    if height > max_h:
        height = max_h
        clamped = True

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
        x = (sw - width) // 2
        y = (sh - height) // 2

    x = max(0, min(x, max(0, sw - width - 8)))
    y = max(0, min(y, max(0, sh - height - 56)))
    if clamped:
        win.geometry(f"{width}x{height}+{x}+{y}")
    else:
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


def apply_column_filters(df: pd.DataFrame | None, filters: dict | None, query: str = "") -> pd.DataFrame:
    """Apply case-insensitive column substring filters and optional global quick-search query."""
    if df is None:
        return pd.DataFrame()
    filtered = df.copy()
    if filtered.empty:
        return filtered

    if filters:
        for col, val in filters.items():
            val_str = str(val).strip() if val is not None else ""
            if val_str and col in filtered.columns:
                mask = filtered[col].astype(str).str.contains(
                    val_str, case=False, regex=False, na=False
                )
                filtered = filtered[mask]

    q = str(query).strip() if query else ""
    if q and not filtered.empty and len(filtered.columns) > 0:
        combined_mask = pd.Series(False, index=filtered.index)
        for col in filtered.columns:
            combined_mask = combined_mask | filtered[col].astype(str).str.contains(
                q, case=False, regex=False, na=False
            )
        filtered = filtered[combined_mask]

    return filtered


def _format_cell_value(val) -> str:
    return clean_text(val, preserve_newlines=False)


def _classify_status_tag(status_text: str) -> str | None:
    st = status_text.strip().lower()
    if not st:
        return None
    if "thiếu:" in st or any(k in st for k in ("không có dữ liệu", "trống", "chưa chọn")):
        return "status_warn"
    if any(k in st for k in ("lỗi", "không tìm thấy", "thiếu", "chỉ đọc", "khóa")):
        return "status_err"
    if any(k in st for k in ("đã copy", "đã gửi", "đã lưu nháp", "đã mở", "hoàn thành", "xác nhận có")):
        return "status_ok"
    return None


class CheckboxTreeviewController:
    """
    Bộ điều khiển cột tích chọn nhiều dòng ('☑' / '☐') đầu bảng cho ttk.Treeview:
    - Lưu tập checked_ids theo chỉ số dòng của DataFrame gốc (bảo toàn qua nhiều lần lọc / Ctrl+F).
    - Hỗ trợ nhấp cột #1 đảo tích từng dòng, Shift+Click cột #1 tích theo dải, nhấp tiêu đề cột #1
      để chọn/bỏ chọn toàn bộ dòng đang hiển thị, phím Space, Ctrl+A, Delete và Menu chuột phải.
    """

    def __init__(
        self,
        tree: ttk.Treeview,
        data_columns: list[str],
        bind_window=None,
        count_var: tk.StringVar | None = None,
        on_change=None,
        on_delete=None,
    ):
        self.tree = tree
        self.data_columns = list(data_columns)
        self.all_columns = [CHECK_COL_ID] + self.data_columns
        self.count_var = count_var
        self.on_change = on_change
        self.on_delete = on_delete
        self.checked_ids: set[int] = set()
        self._visible_ids: list[int] = []
        self._total_count: int = 0
        self._last_clicked_id: int | None = None

        self._ensure_check_column()
        self.tree.bind("<Button-1>", self._on_left_click, add="+")
        self.tree.bind("<space>", self._on_space_key, add="+")

        target_win = bind_window or self.tree.winfo_toplevel()
        if target_win is not None:
            for seq in ("<Control-a>", "<Control-A>"):
                try:
                    target_win.bind(seq, self._on_ctrl_a, add="+")
                except tk.TclError:
                    pass
            try:
                target_win.bind("<Delete>", self._on_delete_key, add="+")
            except tk.TclError:
                pass

    @staticmethod
    def _is_text_input_widget(widget) -> bool:
        return isinstance(widget, (tk.Entry, tk.Text, ttk.Combobox, ttk.Entry, tk.Spinbox))

    @staticmethod
    def _iid_to_int(iid) -> int | None:
        try:
            return int(str(iid))
        except (TypeError, ValueError):
            return None

    def _ensure_check_column(self) -> None:
        if self.tree is None or not self.tree.winfo_exists():
            return
        cur_cols = list(self.tree["columns"])
        if not cur_cols or cur_cols[0] != CHECK_COL_ID:
            merged = [CHECK_COL_ID] + [c for c in (cur_cols or self.data_columns) if c != CHECK_COL_ID]
            self.tree["columns"] = merged
        self.tree.heading(CHECK_COL_ID, text=CHECK_OFF, command=self.toggle_all_visible)
        self.tree.column(CHECK_COL_ID, width=44, minwidth=40, anchor="center", stretch=False)

    def is_checkbox_event(self, event) -> bool:
        if event is None or self.tree is None or not self.tree.winfo_exists():
            return False
        return self.tree.identify_column(event.x) == "#1"

    def bind_double_click(self, callback) -> None:
        """Gắn sự kiện nhấp đúp dòng nhưng tự động bỏ qua khi nhấp đúp trên cột ô tích #1."""

        def _wrapped(event):
            if self.is_checkbox_event(event):
                return "break"
            if callable(callback):
                return callback(event)
            return None

        self.tree.bind("<Double-1>", _wrapped)

    def prune_valid_indices(self, df: pd.DataFrame | None) -> None:
        if df is None or df.empty:
            self.checked_ids.clear()
            self._last_clicked_id = None
            return
        valid = {int(i) for i in df.index if isinstance(i, (int,)) or str(i).lstrip("-").isdigit()}
        self.checked_ids.intersection_update(valid)
        if self._last_clicked_id not in valid:
            self._last_clicked_id = None

    def refresh_count_label(self) -> None:
        if self.count_var is None:
            return
        shown = len(self._visible_ids)
        tot = self._total_count if self._total_count >= shown else shown
        n_chk = len(self.checked_ids)
        if n_chk > 0:
            self.count_var.set(f"☑ Đã tích: {n_chk:,} dòng  |  Đang hiển thị {shown:,} / {tot:,} dòng")
        else:
            self.count_var.set(f"Đang hiển thị {shown:,} / {tot:,} dòng")

    def _update_header_mark(self) -> None:
        if self.tree is None or not self.tree.winfo_exists():
            return
        all_vis_checked = bool(self._visible_ids) and all(i in self.checked_ids for i in self._visible_ids)
        self.tree.heading(CHECK_COL_ID, text=CHECK_ON if all_vis_checked else CHECK_OFF, command=self.toggle_all_visible)

    def _refresh_visible_marks(self) -> None:
        if self.tree is None or not self.tree.winfo_exists():
            return
        for iid in self.tree.get_children():
            idx = self._iid_to_int(iid)
            if idx is None:
                continue
            vals = list(self.tree.item(iid, "values"))
            mark = CHECK_ON if idx in self.checked_ids else CHECK_OFF
            if vals:
                if vals[0] != mark:
                    vals[0] = mark
                    self.tree.item(iid, values=vals)
        self._update_header_mark()
        self.refresh_count_label()
        if callable(self.on_change):
            self.on_change(set(self.checked_ids))

    def sync_after_populate(self, visible_ids: list[int], total_count: int) -> None:
        self._visible_ids = list(visible_ids)
        self._total_count = int(total_count)
        self._update_header_mark()
        self.refresh_count_label()

    def _on_left_click(self, event):
        if self.tree is None or not self.tree.winfo_exists():
            return None
        region = self.tree.identify_region(event.x, event.y)
        col_id = self.tree.identify_column(event.x)
        if region == "cell" and col_id == "#1":
            iid = self.tree.identify_row(event.y)
            idx = self._iid_to_int(iid)
            if idx is None:
                return None
            is_shift = (int(getattr(event, "state", 0) or 0) & 0x0001) != 0
            target_state = idx not in self.checked_ids
            if is_shift and self._last_clicked_id in self._visible_ids and idx in self._visible_ids:
                p1 = self._visible_ids.index(self._last_clicked_id)
                p2 = self._visible_ids.index(idx)
                lo, hi = (p1, p2) if p1 <= p2 else (p2, p1)
                for r_id in self._visible_ids[lo : hi + 1]:
                    if target_state:
                        self.checked_ids.add(r_id)
                    else:
                        self.checked_ids.discard(r_id)
            else:
                if target_state:
                    self.checked_ids.add(idx)
                else:
                    self.checked_ids.discard(idx)
            self._last_clicked_id = idx
            try:
                self.tree.focus(iid)
            except tk.TclError:
                pass
            self._refresh_visible_marks()
            return "break"
        return None

    def _on_space_key(self, _event=None):
        if self.tree is None or not self.tree.winfo_exists():
            return None
        sel = self.tree.selection()
        if not sel:
            focused = self.tree.focus()
            if focused:
                sel = (focused,)
        idxs = [i for i in (self._iid_to_int(s) for s in sel) if i is not None]
        if not idxs:
            return None
        should_check = any(i not in self.checked_ids for i in idxs)
        for i in idxs:
            if should_check:
                self.checked_ids.add(i)
            else:
                self.checked_ids.discard(i)
        self._last_clicked_id = idxs[-1]
        self._refresh_visible_marks()
        return "break"

    def _on_ctrl_a(self, event=None):
        if event is not None and self._is_text_input_widget(event.widget):
            return None
        self.select_all_visible()
        return "break"

    def _on_delete_key(self, event=None):
        if event is not None and self._is_text_input_widget(event.widget):
            return None
        if callable(self.on_delete):
            self.on_delete()
            return "break"
        return None

    def toggle_row(self, idx: int) -> None:
        if idx in self.checked_ids:
            self.checked_ids.discard(idx)
        else:
            self.checked_ids.add(idx)
        self._last_clicked_id = idx
        self._refresh_visible_marks()

    def select_all_visible(self) -> None:
        if not self._visible_ids:
            return
        self.checked_ids.update(self._visible_ids)
        try:
            self.tree.selection_set(self.tree.get_children())
        except tk.TclError:
            pass
        self._refresh_visible_marks()

    def clear_all(self) -> None:
        if not self.checked_ids and not self.tree.selection():
            return
        self.checked_ids.clear()
        self._last_clicked_id = None
        try:
            self.tree.selection_remove(*self.tree.selection())
        except tk.TclError:
            pass
        self._refresh_visible_marks()

    def toggle_all_visible(self) -> None:
        if not self._visible_ids:
            return
        if all(i in self.checked_ids for i in self._visible_ids):
            for i in self._visible_ids:
                self.checked_ids.discard(i)
        else:
            self.checked_ids.update(self._visible_ids)
        self._refresh_visible_marks()

    def get_checked_indices(self, df_full: pd.DataFrame | None = None) -> list[int]:
        if df_full is not None:
            self.prune_valid_indices(df_full)
            return [int(i) for i in df_full.index if int(i) in self.checked_ids]
        return sorted(self.checked_ids)

    def get_highlighted_indices(
        self,
        df_full: pd.DataFrame | None = None,
        df_visible: pd.DataFrame | None = None,
    ) -> list[int]:
        if self.tree is None or not self.tree.winfo_exists():
            return []
        out: list[int] = []
        seen: set[int] = set()
        for iid in self.tree.selection():
            resolved = None
            idx = self._iid_to_int(iid)
            if idx is not None and (df_full is None or idx in df_full.index):
                resolved = idx
            elif df_visible is not None:
                try:
                    pos = self.tree.index(iid)
                    if 0 <= pos < len(df_visible):
                        resolved = int(df_visible.index[pos])
                except (tk.TclError, ValueError, TypeError):
                    resolved = None
            if resolved is not None and resolved not in seen:
                seen.add(resolved)
                out.append(resolved)
        return out

    def get_effective_indices(
        self,
        df_full: pd.DataFrame | None = None,
        df_visible: pd.DataFrame | None = None,
    ) -> list[int]:
        """Ưu tiên danh sách ô đã tích '☑'; nếu chưa tích ô nào thì lấy các dòng đang bôi đen."""
        checked = self.get_checked_indices(df_full)
        if checked:
            return checked
        return self.get_highlighted_indices(df_full, df_visible)

    def get_single_focus_index(
        self,
        df_full: pd.DataFrame | None = None,
        df_visible: pd.DataFrame | None = None,
    ) -> int | None:
        """Lấy 1 dòng đại diện cho thao tác Sửa / Nhân bản (ưu tiên dòng đang bôi đen, sau đó tới dòng tích đầu tiên)."""
        hi = self.get_highlighted_indices(df_full, df_visible)
        if hi:
            return hi[0]
        chk = self.get_checked_indices(df_full)
        if chk:
            return chk[0]
        return None

    def get_selected_dataframe(
        self,
        df_full: pd.DataFrame | None,
        df_visible: pd.DataFrame | None = None,
    ) -> pd.DataFrame:
        if df_full is None:
            return pd.DataFrame()
        idxs = self.get_effective_indices(df_full, df_visible)
        if not idxs:
            return pd.DataFrame(columns=df_full.columns)
        return df_full.loc[idxs].copy()

    def bind_context_menu(self, menu_builder) -> None:
        """
        Gắn Menu chuột phải (<Button-3>) lên bảng.
        menu_builder(menu: tk.Menu, clicked_idx: int | None) điền các lệnh vào menu.
        """

        def _on_right_click(event):
            if self.tree is None or not self.tree.winfo_exists():
                return None
            iid = self.tree.identify_row(event.y)
            clicked_idx = self._iid_to_int(iid)
            if iid:
                try:
                    self.tree.focus(iid)
                    if (not self.checked_ids or clicked_idx not in self.checked_ids) and iid not in self.tree.selection():
                        self.tree.selection_set(iid)
                except tk.TclError:
                    pass
            menu = tk.Menu(self.tree, tearoff=0, font=(FONT_FAMILY, 10))
            menu_builder(menu, clicked_idx)
            if menu.index("end") is not None:
                try:
                    menu.tk_popup(event.x_root, event.y_root)
                finally:
                    menu.grab_release()
            return "break"

        self.tree.bind("<Button-3>", _on_right_click, add="+")


def populate_treeview(
    tree,
    df,
    columns=None,
    filters=None,
    use_df_index_iid: bool = False,
    count_var: tk.StringVar | None = None,
    total_count: int | None = None,
    checkbox_ctrl: CheckboxTreeviewController | None = None,
):
    """Populate a ttk.Treeview using itertuples, alternating/status row tags, filter headings, and optional ☑ column."""
    if tree is None or not tree.winfo_exists():
        return

    if columns is not None:
        cols = [c for c in columns if c != CHECK_COL_ID]
    elif df is not None and len(df.columns) > 0:
        cols = [c for c in df.columns if c != CHECK_COL_ID]
    else:
        cols = [c for c in tree["columns"] if c != CHECK_COL_ID]

    tree_cols = ([CHECK_COL_ID] + cols) if checkbox_ctrl is not None else cols
    if list(tree["columns"]) != tree_cols:
        tree["columns"] = tree_cols
    if checkbox_ctrl is not None:
        checkbox_ctrl._ensure_check_column()
        use_df_index_iid = True

    tree.delete(*tree.get_children())
    tree.tag_configure("even", background=ROW_EVEN_BG, foreground=TEXT_PRIMARY)
    tree.tag_configure("odd", background=ROW_ODD_BG, foreground=TEXT_PRIMARY)
    tree.tag_configure("status_ok", background="#ecfdf5", foreground="#166534")
    tree.tag_configure("status_warn", background="#fefce8", foreground="#854d0e")
    tree.tag_configure("status_err", background="#fef2f2", foreground="#991b1b")

    status_col_idx = cols.index("Status") if "Status" in cols else -1
    shown_rows = 0
    visible_ids: list[int] = []

    if df is not None and not df.empty and cols:
        if list(df.columns) == cols:
            iter_df = df
        else:
            iter_df = df.reindex(columns=cols, fill_value="")
            iter_df.index = df.index

        for row_pos, row in enumerate(iter_df.itertuples(index=True, name=None)):
            df_idx = row[0]
            data_values = tuple(_format_cell_value(v) for v in row[1:])
            tag = "even" if row_pos % 2 == 0 else "odd"
            if status_col_idx >= 0 and status_col_idx < len(data_values):
                st_tag = _classify_status_tag(data_values[status_col_idx])
                if st_tag:
                    tag = st_tag
            if checkbox_ctrl is not None:
                try:
                    int_idx = int(df_idx)
                except (TypeError, ValueError):
                    int_idx = row_pos
                mark = CHECK_ON if int_idx in checkbox_ctrl.checked_ids else CHECK_OFF
                values = (mark,) + data_values
            else:
                int_idx = None
                values = data_values
            try:
                if use_df_index_iid:
                    iid = str(df_idx)
                    if tree.exists(iid):
                        tree.insert("", "end", values=values, tags=(tag,))
                    else:
                        tree.insert("", "end", iid=iid, values=values, tags=(tag,))
                else:
                    tree.insert("", "end", values=values, tags=(tag,))
                shown_rows += 1
                if int_idx is not None:
                    visible_ids.append(int_idx)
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

    tot = shown_rows if total_count is None else total_count
    if checkbox_ctrl is not None:
        checkbox_ctrl.sync_after_populate(visible_ids, total_count=tot)
    elif count_var is not None:
        count_var.set(f"Đang hiển thị {shown_rows:,} / {tot:,} dòng")

    tree.update_idletasks()


def attach_quick_search_bar(
    parent,
    on_search,
    count_var: tk.StringVar | None = None,
    bind_window=None,
    placeholder: str = "Nhập từ khóa bất kỳ để lọc nhanh toàn bảng...",
    on_select_visible=None,
    on_clear_selection=None,
    extra_right_buttons: list[tuple[str, object, str]] | None = None,
):
    """
    Create a quick-search bar (Ctrl+F) with instant filtering, optional batch-select buttons,
    optional right-side action buttons, and row counter badge.
    Returns (bar_frame, search_var, search_entry).
    """
    bar = create_card_frame(parent, padx=12, pady=6)
    search_var = tk.StringVar(value="")

    tk.Label(
        bar,
        text="Tìm nhanh (Ctrl+F):",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(side=tk.LEFT, padx=(0, 8))

    entry = tk.Entry(
        bar,
        textvariable=search_var,
        font=(FONT_FAMILY, 10),
        relief="solid",
        bd=1,
        width=30 if (on_select_visible or extra_right_buttons) else 38,
    )
    entry.pack(side=tk.LEFT, padx=(0, 6), ipady=3)

    def _clear():
        if search_var.get():
            search_var.set("")
        entry.focus_set()

    create_modern_button(
        bar,
        text="Xóa tìm",
        command=_clear,
        variant="subtle",
        font_size=9,
        padx=9,
        pady=3,
    ).pack(side=tk.LEFT, padx=(0, 4))

    if callable(on_select_visible):
        create_modern_button(
            bar,
            text="☑ Chọn đang lọc",
            command=on_select_visible,
            variant="subtle",
            font_size=9,
            padx=9,
            pady=3,
        ).pack(side=tk.LEFT, padx=3)

    if callable(on_clear_selection):
        create_modern_button(
            bar,
            text="☐ Bỏ chọn",
            command=on_clear_selection,
            variant="subtle",
            font_size=9,
            padx=9,
            pady=3,
        ).pack(side=tk.LEFT, padx=3)

    if placeholder:
        tk.Label(
            bar,
            text=placeholder,
            font=(FONT_FAMILY, 9),
            bg=CARD_BG,
            fg=TEXT_MUTED,
        ).pack(side=tk.LEFT, padx=(8, 0))

    if extra_right_buttons:
        for btn_text, btn_cmd, btn_variant in reversed(extra_right_buttons):
            create_modern_button(
                bar,
                text=btn_text,
                command=btn_cmd,
                variant=btn_variant,
                font_size=9,
                padx=11,
                pady=4,
            ).pack(side=tk.RIGHT, padx=(6, 0))

    if count_var is not None:
        tk.Label(
            bar,
            textvariable=count_var,
            font=(FONT_FAMILY, 10, "bold"),
            bg=CARD_BG,
            fg="#1d4ed8",
        ).pack(side=tk.RIGHT, padx=(8, 4))

    def _on_change(*_args):
        if callable(on_search):
            on_search(search_var.get())

    search_var.trace_add("write", _on_change)

    target_win = bind_window or parent.winfo_toplevel()
    if target_win is not None:
        def _focus_search(_evt=None):
            if entry.winfo_exists():
                entry.focus_set()
                entry.selection_range(0, tk.END)
                return "break"
            return None

        for seq in ("<Control-f>", "<Control-F>"):
            try:
                target_win.bind(seq, _focus_search, add="+")
            except tk.TclError:
                pass

    return bar, search_var, entry


def run_background_task(
    parent,
    title: str,
    worker_fn,
    on_done=None,
    indeterminate: bool = False,
    cancellable: bool = True,
):
    """
    Run worker_fn(progress: TaskProgress) on a COM-initialized background thread
    with a live modal progress dialog and Cancel button.
    If parent is None (e.g. headless test), runs synchronously.
    """
    if parent is None:
        progress = TaskProgress()
        try:
            result = worker_fn(progress)
            if callable(on_done):
                on_done(result, None, False)
            return result
        except TaskCancelledError:
            if callable(on_done):
                on_done(None, None, True)
            return None
        except Exception as exc:
            if callable(on_done):
                on_done(None, exc, False)
            raise

    msg_queue: queue.Queue = queue.Queue()
    cancel_event = threading.Event()
    progress = TaskProgress(msg_queue=msg_queue, cancel_event=cancel_event)

    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.geometry("560x295")
    dlg.resizable(False, False)
    dlg.configure(bg=BG_COLOR)

    card = create_card_frame(dlg, padx=18, pady=14)
    card.pack(fill="both", expand=True, padx=14, pady=14)

    lbl_title = tk.Label(
        card,
        text=title,
        font=(FONT_FAMILY, 12, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    )
    lbl_title.pack(fill="x")

    status_var = tk.StringVar(value="Đang khởi tạo tác vụ...")
    lbl_status = tk.Label(
        card,
        textvariable=status_var,
        font=(FONT_FAMILY, 10),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
    )
    lbl_status.pack(fill="x", pady=(4, 8))

    bar_mode = "indeterminate" if indeterminate else "determinate"
    pbar = ttk.Progressbar(card, orient="horizontal", mode=bar_mode, maximum=100)
    pbar.pack(fill="x", pady=(0, 8))
    if indeterminate:
        pbar.start(12)

    log_frame = tk.Frame(card, bg=CARD_BG)
    log_frame.pack(fill="both", expand=True, pady=(2, 8))
    log_text = tk.Text(
        log_frame,
        height=5,
        font=("Consolas", 9),
        bg="#f8fafc",
        fg=TEXT_PRIMARY,
        relief="solid",
        bd=1,
        state="disabled",
        wrap="word",
    )
    log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=log_text.yview)
    log_text.configure(yscrollcommand=log_scroll.set)
    log_text.pack(side=tk.LEFT, fill="both", expand=True)
    log_scroll.pack(side=tk.RIGHT, fill="y")

    btn_row = tk.Frame(card, bg=CARD_BG)
    btn_row.pack(fill="x")

    pct_var = tk.StringVar(value="")
    tk.Label(
        btn_row,
        textvariable=pct_var,
        font=(FONT_FAMILY, 9, "bold"),
        bg=CARD_BG,
        fg="#2563eb",
    ).pack(side=tk.LEFT)

    btn_cancel = None

    def _request_cancel():
        if not cancel_event.is_set():
            cancel_event.set()
            status_var.set("Đang dừng tác vụ an toàn, vui lòng chờ...")
            if btn_cancel is not None and btn_cancel.winfo_exists():
                btn_cancel.configure(state="disabled", text="Đang hủy...")

    if cancellable:
        btn_cancel = create_modern_button(
            btn_row,
            text="Hủy tác vụ",
            command=_request_cancel,
            variant="danger",
            font_size=9,
            padx=14,
            pady=5,
        )
        btn_cancel.pack(side=tk.RIGHT)

    release_modal = make_modal(dlg, parent)
    center_window(dlg, parent)
    dlg.protocol("WM_DELETE_WINDOW", _request_cancel if cancellable else lambda: None)

    def _append_log(line: str):
        if not log_text.winfo_exists():
            return
        log_text.configure(state="normal")
        log_text.insert(tk.END, f"{line}\n")
        log_text.see(tk.END)
        log_text.configure(state="disabled")

    def _runner():
        com_inited = False
        try:
            try:
                import pythoncom

                pythoncom.CoInitialize()
                com_inited = True
            except Exception:
                com_inited = False

            res = worker_fn(progress)
            msg_queue.put(("done", res, None, cancel_event.is_set()))
        except TaskCancelledError:
            msg_queue.put(("done", None, None, True))
        except Exception as exc:
            logger.exception("Background task '%s' failed: %s", title, exc)
            msg_queue.put(("done", None, exc, False))
        finally:
            if com_inited:
                try:
                    import pythoncom

                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    worker_thread = threading.Thread(target=_runner, daemon=True)
    worker_thread.start()

    def _poll():
        finished = False
        final_tuple = None
        while True:
            try:
                item = msg_queue.get_nowait()
            except queue.Empty:
                break

            kind = item[0]
            if kind == "progress":
                _, cur, tot, msg = item
                if msg:
                    status_var.set(msg)
                    _append_log(msg)
                if tot and tot > 0:
                    if str(pbar["mode"]) == "indeterminate":
                        pbar.stop()
                        pbar.configure(mode="determinate")
                    pct = min(100.0, max(0.0, (cur / tot) * 100.0))
                    pbar["value"] = pct
                    pct_var.set(f"{cur:,} / {tot:,} ({pct:.0f}%)")
            elif kind == "log":
                _append_log(item[1])
            elif kind == "done":
                finished = True
                final_tuple = item[1:]

        if finished:
            try:
                if indeterminate:
                    pbar.stop()
            except tk.TclError:
                pass
            release_modal()
            try:
                if dlg.winfo_exists():
                    dlg.destroy()
            except tk.TclError:
                pass
            if callable(on_done) and final_tuple is not None:
                res, err, was_cancelled = final_tuple
                on_done(res, err, was_cancelled)
            return

        if dlg.winfo_exists():
            dlg.after(40, _poll)

    dlg.after(40, _poll)


def open_filter_dialog(parent, column, current_value, on_apply):
    """Open a modal column filter dialog with keyboard ergonomics."""
    win = tk.Toplevel(parent)
    win.title(f"Lọc cột - {column}")
    win.geometry("390x175")
    win.resizable(False, False)
    win.configure(bg=BG_COLOR)

    card = create_card_frame(win, padx=16, pady=14)
    card.pack(fill="both", expand=True, padx=12, pady=12)

    tk.Label(
        card,
        text=f"Nhập giá trị lọc cho '{column}':",
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
    ).pack(pady=(0, 8), anchor="w")

    entry = tk.Entry(card, width=36, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry.pack(pady=2, fill="x", ipady=3)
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

    btn_frame = tk.Frame(card, bg=CARD_BG)
    btn_frame.pack(pady=(14, 0))
    create_modern_button(btn_frame, "Áp dụng", _apply, variant="primary", padx=14, pady=5).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(btn_frame, "Xóa lọc", _clear, variant="warning", padx=14, pady=5).pack(
        side=tk.LEFT, padx=5
    )
    create_modern_button(btn_frame, "Hủy", win.destroy, variant="neutral", padx=14, pady=5).pack(
        side=tk.LEFT, padx=5
    )

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=_apply, on_cancel=win.destroy)
    entry.focus_set()


def open_excel_converter_dialog(parent, excel_path, output_suffix, on_converted):
    """Open a modal Excel sheet/range selector and export the selected range to CSV."""
    if not excel_path or not os.path.exists(excel_path):
        messagebox.showwarning("Cảnh báo", "Vui lòng chọn file Excel hợp lệ!", parent=parent)
        return

    try:
        xl = pd.ExcelFile(excel_path)
        sheet_names = xl.sheet_names
    except Exception as exc:
        logger.exception("Cannot read Excel file %s", excel_path)
        messagebox.showerror("Lỗi", f"Không thể đọc file Excel: {exc}", parent=parent)
        return

    if not sheet_names:
        messagebox.showwarning("Cảnh báo", "File Excel không có sheet nào!", parent=parent)
        return

    win = tk.Toplevel(parent)
    win.title("Chọn sheet và vùng dữ liệu")
    win.geometry("450x325")
    win.resizable(False, False)
    win.configure(bg=BG_COLOR)

    form = create_card_frame(win, padx=16, pady=14)
    form.pack(fill="both", expand=True, padx=12, pady=12)

    tk.Label(form, text="Chọn sheet:", font=(FONT_FAMILY, 10), bg=CARD_BG).grid(
        row=0, column=0, sticky="w", pady=6
    )
    sheet_var = tk.StringVar(value=sheet_names[0])
    sheet_menu = ttk.Combobox(
        form,
        textvariable=sheet_var,
        values=sheet_names,
        state="readonly",
        font=(FONT_FAMILY, 10),
        width=24,
    )
    sheet_menu.grid(row=0, column=1, sticky="ew", pady=6, padx=(8, 0))

    tk.Label(form, text="Dòng bắt đầu (từ 0):", font=(FONT_FAMILY, 10), bg=CARD_BG).grid(
        row=1, column=0, sticky="w", pady=6
    )
    entry_row_start = tk.Entry(form, width=12, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_row_start.grid(row=1, column=1, sticky="w", pady=6, padx=(8, 0))
    entry_row_start.insert(0, "0")

    tk.Label(form, text="Dòng kết thúc (trống = hết):", font=(FONT_FAMILY, 10), bg=CARD_BG).grid(
        row=2, column=0, sticky="w", pady=6
    )
    entry_row_end = tk.Entry(form, width=12, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_row_end.grid(row=2, column=1, sticky="w", pady=6, padx=(8, 0))

    tk.Label(form, text="Cột bắt đầu (từ 0):", font=(FONT_FAMILY, 10), bg=CARD_BG).grid(
        row=3, column=0, sticky="w", pady=6
    )
    entry_col_start = tk.Entry(form, width=12, font=(FONT_FAMILY, 10), relief="solid", bd=1)
    entry_col_start.grid(row=3, column=1, sticky="w", pady=6, padx=(8, 0))
    entry_col_start.insert(0, "0")

    tk.Label(form, text="Cột kết thúc (trống = hết):", font=(FONT_FAMILY, 10), bg=CARD_BG).grid(
        row=4, column=0, sticky="w", pady=6
    )
    entry_col_end = tk.Entry(form, width=12, font=(FONT_FAMILY, 10), relief="solid", bd=1)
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

            df = read_tabular_file(excel_path, sheet_name=sheet, header=None)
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
            messagebox.showerror("Lỗi", f"Không thể convert file Excel: {exc}", parent=win)

    btn_frame = tk.Frame(form, bg=CARD_BG)
    btn_frame.grid(row=5, column=0, columnspan=2, pady=(14, 2))
    create_modern_button(btn_frame, "Convert", do_convert, variant="warning", padx=18, pady=6).pack(
        side=tk.LEFT, padx=6
    )
    create_modern_button(btn_frame, "Hủy", win.destroy, variant="neutral", padx=18, pady=6).pack(
        side=tk.LEFT, padx=6
    )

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
    multiline_fields=None,
    on_save=None,
):
    """Open a scrollable add/edit form modal supporting multi-line Text fields and required validation."""
    field_list = list(fields or [])
    init_map = dict(initial_values or {})
    req_set = set(required_fields or [])
    multi_set = set(multiline_fields or [])

    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=BG_COLOR)

    if not field_list:
        tk.Label(
            win,
            text="Không có trường dữ liệu nào để hiển thị.",
            font=(FONT_FAMILY, 11),
            bg=BG_COLOR,
        ).pack(padx=24, pady=20)
        create_modern_button(win, "Đóng", win.destroy, variant="danger", padx=18, pady=6).pack(
            pady=(0, 16)
        )
        make_modal(win, parent)
        center_window(win, parent)
        bind_dialog_keys(win, on_cancel=win.destroy)
        return

    num_fields = len(field_list)
    use_single_col = bool(multi_set) or num_fields <= 8
    max_rows = num_fields if use_single_col else (12 if num_fields <= 12 else 15)
    num_grid_cols = 1 if use_single_col else max(1, math.ceil(num_fields / max_rows))
    rows_per_col = num_fields if use_single_col else min(max_rows, math.ceil(num_fields / num_grid_cols))

    container = create_card_frame(win, padx=12, pady=10)
    container.pack(fill="both", expand=True, padx=14, pady=(14, 6))

    canvas = tk.Canvas(container, bg=CARD_BG, highlightthickness=0)
    scrollbar_y = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    scrollable_frame = tk.Frame(canvas, bg=CARD_BG)

    scrollable_frame.bind(
        "<Configure>",
        lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
    )
    canvas_window = canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
    canvas.bind(
        "<Configure>",
        lambda e: canvas.itemconfigure(canvas_window, width=max(e.width, scrollable_frame.winfo_reqwidth())),
    )
    canvas.configure(yscrollcommand=scrollbar_y.set)

    canvas.grid(row=0, column=0, sticky="nsew")
    scrollbar_y.grid(row=0, column=1, sticky="ns")
    container.columnconfigure(0, weight=1)
    container.rowconfigure(0, weight=1)

    widgets = {}
    first_widget = None
    for idx, field in enumerate(field_list):
        grid_col = idx // rows_per_col
        grid_row = idx % rows_per_col
        is_multi = field in multi_set

        lbl_frame = tk.Frame(scrollable_frame, bg=CARD_BG)
        lbl_frame.grid(
            row=grid_row,
            column=grid_col * 2,
            padx=(10, 8),
            pady=6,
            sticky="ne" if is_multi else "e",
        )
        tk.Label(
            lbl_frame,
            text=f"{field}:",
            font=(FONT_FAMILY, 10, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
        ).pack(side=tk.LEFT)
        if field in req_set:
            tk.Label(
                lbl_frame,
                text=" *",
                fg="#dc2626",
                font=(FONT_FAMILY, 10, "bold"),
                bg=CARD_BG,
            ).pack(side=tk.LEFT)

        raw_init = init_map.get(field, "")
        init_val = clean_text(raw_init, preserve_newlines=is_multi)

        if is_multi:
            txt_box = tk.Frame(scrollable_frame, bg=CARD_BG)
            txt_box.grid(row=grid_row, column=grid_col * 2 + 1, padx=4, pady=6, sticky="ew")
            height_lines = 5 if "Nội dung" in field else 3
            txt = tk.Text(
                txt_box,
                width=46,
                height=height_lines,
                font=(FONT_FAMILY, 10),
                relief="solid",
                bd=1,
                wrap="word",
            )
            txt_sb = ttk.Scrollbar(txt_box, orient="vertical", command=txt.yview)
            txt.configure(yscrollcommand=txt_sb.set)
            txt.pack(side=tk.LEFT, fill="both", expand=True)
            txt_sb.pack(side=tk.RIGHT, fill="y")
            if init_val:
                txt.insert("1.0", init_val)
            widgets[field] = ("text", txt)
            if first_widget is None:
                first_widget = txt
        else:
            entry = tk.Entry(
                scrollable_frame,
                width=46 if use_single_col else 32,
                font=(FONT_FAMILY, 10),
                relief="solid",
                bd=1,
            )
            entry.grid(
                row=grid_row,
                column=grid_col * 2 + 1,
                padx=4,
                pady=6,
                sticky="ew",
                ipady=3,
            )
            if init_val:
                entry.insert(0, init_val)
            widgets[field] = ("entry", entry)
            if first_widget is None:
                first_widget = entry

    for gc in range(num_grid_cols):
        scrollable_frame.columnconfigure(gc * 2 + 1, weight=1)

    def _read_field(field_name: str) -> str:
        kind, w = widgets[field_name]
        if kind == "text":
            return clean_text(w.get("1.0", "end-1c"), preserve_newlines=True)
        return clean_text(w.get(), preserve_newlines=False)

    def _submit():
        values = {field: _read_field(field) for field in field_list}
        missing = [f for f in field_list if f in req_set and not str(values[f]).strip()]
        if missing:
            messagebox.showwarning(
                "Cảnh báo",
                f"Vui lòng điền đầy đủ các trường bắt buộc (*):\n- " + "\n- ".join(missing),
                parent=win,
            )
            widgets[missing[0]][1].focus_set()
            return

        if callable(on_save):
            result = on_save(values)
            if result is False:
                return
        if win.winfo_exists():
            win.destroy()

    btn_frame = tk.Frame(win, bg=BG_COLOR)
    btn_frame.pack(pady=(6, 14))
    create_modern_button(btn_frame, "Lưu dữ liệu", _submit, variant="success", padx=22, pady=7).pack(
        side=tk.LEFT, padx=8
    )
    create_modern_button(btn_frame, "Hủy", win.destroy, variant="neutral", padx=22, pady=7).pack(
        side=tk.LEFT, padx=8
    )

    extra_multi_h = sum(70 if "Nội dung" in f else 42 for f in field_list if f in multi_set)
    window_width = min(640 if use_single_col else (480 + 360 * (num_grid_cols - 1)), 1080)
    window_height = min(150 + 44 * rows_per_col + extra_multi_h, 680)
    win.geometry(f"{window_width}x{window_height}")

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=_submit, on_cancel=win.destroy)
    if first_widget is not None:
        first_widget.focus_set()


def open_bulk_edit_dialog(
    parent,
    title: str,
    fields: list[str],
    row_count: int,
    multiline_fields=None,
    field_hints: dict[str, str] | None = None,
    on_apply=None,
):
    """
    Hộp thoại sửa hàng loạt các cột được tích chọn cho `row_count` dòng:
    - Tích cột nào thì mới ghi đè cột đó (nếu tích nhưng để trống ô nhập -> xóa trắng cột đó đồng loạt).
    - Nhấp thẳng vào ô nhập đang khóa sẽ tự động tích bật cột đó để thao tác nhanh.
    """
    field_list = list(fields or [])
    multi_set = set(multiline_fields or [])
    hints = dict(field_hints or {})

    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=BG_COLOR)

    head = create_card_frame(win, padx=14, pady=10)
    head.pack(fill="x", padx=14, pady=(12, 6))
    tk.Label(
        head,
        text=f"⚡ Sửa đồng loạt cho {row_count:,} dòng đang chọn",
        font=(FONT_FAMILY, 11, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        head,
        text="Tích vào cột muốn gán giá trị mới (hoặc nhấp thẳng vào ô nhập để bật). Cột không tích sẽ giữ nguyên. "
             "Nếu tích cột và để trống ô nhập, cột đó sẽ được xóa trắng trên các dòng đã chọn.",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
        justify="left",
        wraplength=640,
    ).pack(fill="x", pady=(2, 0))

    container = create_card_frame(win, padx=12, pady=10)
    container.pack(fill="both", expand=True, padx=14, pady=(0, 6))

    btn_bar = tk.Frame(win, bg=BG_COLOR)
    btn_bar.pack(side=tk.BOTTOM, fill="x", padx=14, pady=(4, 12), before=container)

    canvas = tk.Canvas(container, bg=CARD_BG, highlightthickness=0)
    sb_y = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
    body = tk.Frame(canvas, bg=CARD_BG)
    body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    cw = canvas.create_window((0, 0), window=body, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(cw, width=max(e.width, body.winfo_reqwidth())))
    canvas.configure(yscrollcommand=sb_y.set)
    canvas.grid(row=0, column=0, sticky="nsew")
    sb_y.grid(row=0, column=1, sticky="ns")
    container.columnconfigure(0, weight=1)
    container.rowconfigure(0, weight=1)

    controls: dict[str, tuple[tk.BooleanVar, str, tk.Widget]] = {}

    for r_idx, field in enumerate(field_list):
        is_multi = field in multi_set
        chk_var = tk.BooleanVar(value=False)

        cb = tk.Checkbutton(
            body,
            text=field,
            variable=chk_var,
            font=(FONT_FAMILY, 10, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
            activebackground=CARD_BG,
            anchor="w",
            cursor="hand2",
        )
        cb.grid(row=r_idx, column=0, padx=(6, 10), pady=6, sticky="nw" if is_multi else "w")

        input_wrap = tk.Frame(body, bg=CARD_BG)
        input_wrap.grid(row=r_idx, column=1, padx=4, pady=6, sticky="ew")

        if is_multi:
            w = tk.Text(
                input_wrap,
                width=42,
                height=3,
                font=(FONT_FAMILY, 10),
                relief="solid",
                bd=1,
                wrap="word",
                state="disabled",
                bg="#f1f5f9",
            )
            w.pack(fill="x", expand=True)
            kind = "text"
        else:
            w = tk.Entry(
                input_wrap,
                width=44,
                font=(FONT_FAMILY, 10),
                relief="solid",
                bd=1,
                state="disabled",
                disabledbackground="#f1f5f9",
            )
            w.pack(fill="x", expand=True, ipady=3)
            kind = "entry"

        if field in hints:
            tk.Label(
                input_wrap,
                text=hints[field],
                font=(FONT_FAMILY, 8),
                bg=CARD_BG,
                fg=TEXT_MUTED,
                anchor="w",
            ).pack(fill="x", pady=(2, 0))

        def _sync_state(var=chk_var, widget=w, wkind=kind):
            if var.get():
                widget.configure(state="normal", bg="#ffffff")
                widget.focus_set()
            else:
                widget.configure(state="disabled", bg="#f1f5f9")

        def _auto_enable(_evt, var=chk_var, sync_fn=_sync_state):
            if not var.get():
                var.set(True)
                sync_fn()

        cb.configure(command=_sync_state)
        w.bind("<Button-1>", _auto_enable, add="+")
        controls[field] = (chk_var, kind, w)

    body.columnconfigure(1, weight=1)

    def _submit():
        changes: dict[str, str] = {}
        for field, (var, kind, w) in controls.items():
            if not var.get():
                continue
            if kind == "text":
                changes[field] = clean_text(w.get("1.0", "end-1c"), preserve_newlines=True)
            else:
                changes[field] = clean_text(w.get(), preserve_newlines=False)
        if not changes:
            messagebox.showwarning(
                "Chưa chọn cột",
                "Vui lòng tích chọn ít nhất 1 cột cần cập nhật hàng loạt!",
                parent=win,
            )
            return
        summary_lines = [
            f"• {col}  →  {val if val else '(Xóa trắng)'}"
            for col, val in changes.items()
        ]
        if not messagebox.askyesno(
            "Xác nhận sửa hàng loạt",
            f"Áp dụng cập nhật {len(changes)} cột dưới đây cho {row_count:,} dòng đang chọn?\n\n"
            + "\n".join(summary_lines),
            parent=win,
        ):
            return
        if callable(on_apply):
            res = on_apply(changes)
            if res is False:
                return
        if win.winfo_exists():
            win.destroy()

    create_modern_button(
        btn_bar,
        f"⚡ Áp dụng cho {row_count:,} dòng",
        _submit,
        variant="success",
        padx=18,
        pady=7,
    ).pack(side=tk.RIGHT, padx=(8, 0))
    create_modern_button(btn_bar, "Hủy", win.destroy, variant="neutral", padx=18, pady=7).pack(side=tk.RIGHT)

    win_h = min(210 + 54 * len(field_list) + 36 * len(multi_set), 660)
    win.geometry(f"700x{win_h}")
    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_submit=_submit, on_cancel=win.destroy)


def ask_execution_scope_dialog(
    parent,
    action_title: str,
    n_total: int,
    n_selected: int,
    selected_label: str = "dòng đang tích chọn",
) -> str | None:
    """
    Nếu người dùng đang tích chọn dòng (`n_selected > 0`), hỏi nhanh chạy cho 'selected' hay 'all'.
    Nếu chưa tích dòng nào (`n_selected == 0`), trả về 'all' ngay để giữ thao tác 1-click.
    """
    if n_selected <= 0:
        return "all"
    choice = {"value": None}
    win = tk.Toplevel(parent)
    win.title("Chọn phạm vi thực hiện")
    win.configure(bg=BG_COLOR)
    win.resizable(False, False)

    card = create_card_frame(win, padx=20, pady=16)
    card.pack(fill="both", expand=True, padx=12, pady=12)
    tk.Label(
        card,
        text=action_title,
        font=(FONT_FAMILY, 11, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x", pady=(0, 4))
    tk.Label(
        card,
        text=f"Bạn đang tích chọn {n_selected:,} dòng trên bảng. Chọn phạm vi muốn xử lý:",
        font=(FONT_FAMILY, 10),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
    ).pack(fill="x", pady=(0, 12))

    def _pick(val: str):
        choice["value"] = val
        win.destroy()

    create_modern_button(
        card,
        f"🎯 Chỉ xử lý {n_selected:,} {selected_label}",
        lambda: _pick("selected"),
        variant="success",
        pady=8,
    ).pack(fill="x", pady=4)
    create_modern_button(
        card,
        f"📋 Xử lý toàn bộ danh sách ({n_total:,} dòng)",
        lambda: _pick("all"),
        variant="primary",
        pady=8,
    ).pack(fill="x", pady=4)
    create_modern_button(card, "Hủy", win.destroy, variant="neutral", pady=6).pack(fill="x", pady=(10, 0))

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_cancel=win.destroy)
    win.wait_window()
    return choice["value"]


def _save_status_report_xlsx(df: pd.DataFrame, out_path: str, sheet_name: str = "Trang Thai") -> None:
    cols = [c for c in df.columns if c != CHECK_COL_ID]
    work = df.reindex(columns=cols, fill_value="").fillna("")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name[:31] or "Trang Thai"

    hdr_fill = PatternFill("solid", fgColor="1E293B")
    ok_fill = PatternFill("solid", fgColor="ECFDF5")
    warn_fill = PatternFill("solid", fgColor="FEFCE8")
    err_fill = PatternFill("solid", fgColor="FEF2F2")
    hdr_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Segoe UI", size=10, color="0F172A")
    side = Side(border_style="thin", color="CBD5E1")
    border = Border(left=side, right=side, top=side, bottom=side)

    for c_idx, col in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=c_idx, value=col)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.border = border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 30

    status_idx = cols.index("Status") if "Status" in cols else -1
    widths = {col: max(12, len(col) + 4) for col in cols}
    for r_idx, row in enumerate(work.itertuples(index=False, name=None), start=2):
        row_fill = None
        if 0 <= status_idx < len(row):
            st_tag = _classify_status_tag(clean_text(row[status_idx]))
            if st_tag == "status_ok":
                row_fill = ok_fill
            elif st_tag == "status_warn":
                row_fill = warn_fill
            elif st_tag == "status_err":
                row_fill = err_fill

        for c_idx, col in enumerate(cols, start=1):
            val = clean_text(row[c_idx - 1], preserve_newlines=True)
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.number_format = "@"
            cell.font = body_font
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=("\n" in val))
            if row_fill is not None:
                cell.fill = row_fill
            longest = max((len(seg) for seg in val.split("\n")), default=0)
            if longest + 2 > widths[col]:
                widths[col] = longest + 2

    for c_idx, col in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(c_idx)].width = min(max(widths[col], 12), 62)
    ws.freeze_panes = "A2"
    if cols:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{max(len(work) + 1, 2)}"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb.save(out_path)


def export_table_status_dialog(
    parent,
    title: str,
    df_all: pd.DataFrame | None,
    df_filtered: pd.DataFrame | None = None,
    df_selected: pd.DataFrame | None = None,
    default_prefix: str = "Bao_Cao_Trang_Thai",
    sheet_name: str = "Trang Thai",
):
    """Xuất nhanh bảng trạng thái thực thi (Đang chọn / Đang lọc / Dòng lỗi-thiếu / Toàn bộ) ra .xlsx hoặc .csv."""
    all_clean = df_all.copy() if df_all is not None else pd.DataFrame()
    if all_clean.empty:
        messagebox.showwarning("Không có dữ liệu", "Bảng hiện chưa có dòng dữ liệu nào để xuất!", parent=parent)
        return None

    filt_clean = df_filtered.copy() if df_filtered is not None else all_clean
    sel_clean = df_selected.copy() if df_selected is not None else pd.DataFrame(columns=all_clean.columns)
    if "Status" in all_clean.columns:
        issue_mask = all_clean["Status"].map(
            lambda v: _classify_status_tag(clean_text(v)) in ("status_warn", "status_err")
        )
        issues_df = all_clean[issue_mask].copy()
    else:
        issues_df = pd.DataFrame(columns=all_clean.columns)

    picked = {"df": None}
    has_multiple_scopes = (not sel_clean.empty) or (len(filt_clean) != len(all_clean)) or (not issues_df.empty)
    if not has_multiple_scopes:
        picked["df"] = all_clean
    else:
        win = tk.Toplevel(parent)
        win.title(title)
        win.configure(bg=BG_COLOR)
        win.resizable(False, False)

        card = create_card_frame(win, padx=20, pady=16)
        card.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(
            card,
            text="Chọn phạm vi dữ liệu muốn xuất ra Excel (.xlsx) / CSV (.csv):",
            font=(FONT_FAMILY, 11, "bold"),
            bg=CARD_BG,
            fg=TEXT_PRIMARY,
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        def _choose(target_df):
            picked["df"] = target_df
            win.destroy()

        if not sel_clean.empty:
            create_modern_button(
                card,
                f"🎯 Chỉ xuất các dòng đang chọn ({len(sel_clean):,} dòng)",
                lambda: _choose(sel_clean),
                variant="success",
                pady=8,
            ).pack(fill="x", pady=4)
        if len(filt_clean) != len(all_clean):
            create_modern_button(
                card,
                f"🔍 Chỉ xuất các dòng đang lọc / tìm kiếm ({len(filt_clean):,} dòng)",
                lambda: _choose(filt_clean),
                variant="teal",
                pady=8,
            ).pack(fill="x", pady=4)
        if not issues_df.empty:
            create_modern_button(
                card,
                f"⚠ Chỉ xuất các dòng Lỗi / Thiếu / Không có dữ liệu ({len(issues_df):,} dòng)",
                lambda: _choose(issues_df),
                variant="warning",
                pady=8,
            ).pack(fill="x", pady=4)
        create_modern_button(
            card,
            f"📋 Xuất toàn bộ bảng ({len(all_clean):,} dòng)",
            lambda: _choose(all_clean),
            variant="primary",
            pady=8,
        ).pack(fill="x", pady=4)
        create_modern_button(card, "Hủy", win.destroy, variant="neutral", pady=6).pack(fill="x", pady=(10, 0))

        make_modal(win, parent)
        center_window(win, parent)
        bind_dialog_keys(win, on_cancel=win.destroy)
        win.wait_window()

    target = picked["df"]
    if target is None or target.empty:
        return None

    out_path = filedialog.asksaveasfilename(
        title=title,
        defaultextension=".xlsx",
        initialfile=f"{default_prefix}_{datetime.datetime.now():%Y%m%d_%H%M}.xlsx",
        filetypes=[
            ("Excel Workbook (.xlsx - Giữ số 0 đầu & màu trạng thái)", "*.xlsx"),
            ("CSV UTF-8 mở bằng Excel (.csv)", "*.csv"),
        ],
        parent=parent,
    )
    if not out_path:
        return None

    try:
        cols = [c for c in target.columns if c != CHECK_COL_ID]
        if str(out_path).lower().endswith(".csv"):
            target[cols].to_csv(out_path, index=False, encoding="utf-8-sig")
        else:
            _save_status_report_xlsx(target[cols], out_path, sheet_name=sheet_name)
    except Exception as exc:
        logger.exception("Export status table failed: %s", exc)
        messagebox.showerror("Lỗi xuất file", f"Không thể xuất bảng trạng thái:\n{exc}", parent=parent)
        return None

    messagebox.showinfo(
        "Đã xuất bảng trạng thái",
        f"Đã xuất {len(target):,} dòng ra:\n{out_path}",
        parent=parent,
    )
    return out_path


def register_global_shortcuts(root, on_open_config):
    """
    Register the ONLY admin shortcut to open Config: Ctrl+Shift+S
    (explicit <Control-Shift-S>/<Control-Shift-s> + physical keycode 83 fallback with Ctrl+Shift state
    for CapsLock / UniKey / Vietnamese IME). F12 and Shift+Alt+S are intentionally NOT registered.
    """
    last_serial = [None]

    def _has_alt(state: int) -> bool:
        if sys.platform == "win32":
            return (state & 0x20000) != 0
        return (state & 0x20000) != 0 or (state & 0x0008) != 0

    def _trigger(event):
        try:
            if _has_alt(int(getattr(event, "state", 0) or 0)):
                return None  # Ctrl+Alt (AltGr) + Shift + S không phải phím tắt Admin
        except (TypeError, ValueError):
            pass
        serial = getattr(event, "serial", None)
        if serial is not None and serial == last_serial[0]:
            return "break"
        last_serial[0] = serial
        if callable(on_open_config):
            on_open_config()
        return "break"

    def _on_global_keypress(event):
        state = getattr(event, "state", 0)
        try:
            state = int(state)
        except (TypeError, ValueError):
            return None
        has_shift = (state & 0x0001) != 0
        has_ctrl = (state & 0x0004) != 0
        has_alt = _has_alt(state)
        keysym = str(getattr(event, "keysym", ""))
        is_s_key = getattr(event, "keycode", None) == 83 or keysym.lower() == "s"
        if is_s_key and has_ctrl and has_shift and not has_alt:
            return _trigger(event)
        return None

    for seq in ("<Control-Shift-S>", "<Control-Shift-s>"):
        try:
            root.bind_all(seq, _trigger, add="+")
        except tk.TclError:
            pass
    try:
        root.bind_all("<KeyPress>", _on_global_keypress, add="+")
    except tk.TclError:
        pass
    # Cho phép kiểm thử đường dự phòng keycode 83 (UniKey / IME đổi keysym) không cần bàn phím thật
    root._admin_shortcut_keypress = _on_global_keypress
