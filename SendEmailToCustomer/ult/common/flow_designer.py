"""Trình thiết kế luồng xử lý dạng kéo thả (Admin) trên tk.Canvas.

- Mỗi làn nguồn (MAP-ERP / KJS) là chuỗi khối nối tiếp: Nguồn → Ánh xạ cột → Chuẩn hóa → [khối lọc kéo thả].
- Các làn đổ vào khối "Ghép danh mục" rồi tới các khối xử lý cố định (Copy / ZIP / Outlook hoặc Sửa Excel...).
- Bảng khối bên trái (Lọc ngày / Loại trừ / Chỉ giữ) kéo thả vào làn, có vạch xanh báo vị trí thả.
- Mọi thao tác kéo thả đều gọi các hàm lập trình được: add_block_at, move_block, toggle_block,
  duplicate_block, delete_block, update_block, undo — để kiểm thử không cần chuột thật.
"""
from __future__ import annotations

import copy
import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

import pandas as pd

from ult.common.io_utils import clean_text, read_csv_with_fallback, read_tabular_file
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.pipeline import (
    BLOCK_CATEGORY,
    BLOCK_LABELS,
    FILTER_TYPES,
    FIRST_FILTER_INDEX,
    KNOWN_SOURCE_COLUMNS,
    LANE_FIELDS,
    LANE_REQUIRED,
    LANE_TITLES,
    OPS,
    OPS_NEED_INT,
    OPS_NEED_TEXT,
    PIPELINE_IDS,
    PIPELINE_TITLES,
    PipelineError,
    catalog_match_sets,
    default_pipeline,
    describe_block,
    format_ui_date,
    is_filter_block,
    load_pipelines,
    make_block,
    new_block_id,
    parse_ui_date,
    run_pipeline_lane,
    save_pipelines,
    validate_pipeline,
)
from ult.common.ui_utils import (
    BG_COLOR,
    CARD_BG,
    FONT_FAMILY,
    HEADER_BG,
    HEADER_FG,
    TEXT_MUTED,
    TEXT_PRIMARY,
    bind_dialog_keys,
    center_window,
    create_card_frame,
    create_modern_button,
    make_modal,
)

logger = get_logger(__name__)

BLOCK_W = 138
BLOCK_H = 66
GAP = 46
LANE_H = 128
LEFT = 118
TOP = 22
JOIN_EXTRA = 30
UNDO_LIMIT = 60

CATEGORY_COLORS = {
    "source": ("#dbeafe", "#2563eb"),
    "filter": ("#ffedd5", "#ea580c"),
    "process": ("#ede9fe", "#7c3aed"),
    "send": ("#dcfce7", "#16a34a"),
}
DISABLED_COLORS = ("#f1f5f9", "#94a3b8")
PALETTE_ITEMS = (
    ("date_filter", "📅  Lọc ngày", "Giữ dòng có ngày trong khoảng"),
    ("exclude_rule", "⛔  Loại trừ", "Bỏ dòng thỏa điều kiện"),
    ("keep_rule", "✅  Chỉ giữ", "Chỉ giữ dòng thỏa điều kiện"),
)
TAIL_LANE = "tail"


def _rounded_rect_points(x1, y1, x2, y2, r=12):
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


class FlowDesigner:
    """Cửa sổ thiết kế luồng xử lý. Dùng open_flow_designer(parent) để mở."""

    def __init__(
        self,
        parent,
        initial_id: str = "send_MONTH",
        pipelines_path: str | Path | None = None,
        data_dir: str | Path | None = None,
        catalog_path: str | Path | None = None,
        modal: bool = True,
    ):
        self.parent = parent
        self.pipelines_path = Path(pipelines_path) if pipelines_path else None
        self.data_dir = Path(data_dir) if data_dir else get_datasetc_dir("Data by classification")
        self.catalog_path = Path(catalog_path) if catalog_path else get_datasetc_dir("data.csv")
        self.pipelines = load_pipelines(self.pipelines_path)
        self._saved_snapshot = copy.deepcopy(self.pipelines)
        self.current_id = initial_id if initial_id in PIPELINE_IDS else "send_MONTH"
        self.undo_stack: dict[str, list] = {pid: [] for pid in PIPELINE_IDS}
        self.selected: tuple[str, str] | None = None
        self.dry_results: dict[str, dict] = {}
        self._drag: dict | None = None
        self._positions: dict[str, tuple] = {}
        self._lane_rows: dict[str, tuple[float, float]] = {}

        self.win = tk.Toplevel(parent)
        self.win.title("🧩 Thiết Kế Luồng Xử Lý (Admin)")
        self.win.geometry("1480x800")
        self.win.minsize(1180, 640)
        self.win.configure(bg=BG_COLOR)
        self._build_ui()
        self.redraw()
        if modal:
            make_modal(self.win, parent)
        center_window(self.win, parent)
        try:
            self.win.state("zoomed")
        except tk.TclError:
            pass
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        bind_dialog_keys(self.win, on_cancel=self.close)
        self.win.designer = self

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        top = tk.Frame(self.win, bg=HEADER_BG, padx=14, pady=9)
        top.pack(fill="x")
        tk.Label(top, text="THIẾT KẾ LUỒNG XỬ LÝ", font=(FONT_FAMILY, 12, "bold"), bg=HEADER_BG,
                 fg=HEADER_FG).pack(side=tk.LEFT, padx=(0, 14))
        tk.Label(top, text="Luồng:", font=(FONT_FAMILY, 10, "bold"), bg=HEADER_BG, fg=HEADER_FG).pack(side=tk.LEFT)
        self.pipeline_var = tk.StringVar(value=PIPELINE_TITLES[self.current_id])
        self.pipeline_cb = ttk.Combobox(top, textvariable=self.pipeline_var, state="readonly", width=28,
                                        values=[PIPELINE_TITLES[p] for p in PIPELINE_IDS])
        self.pipeline_cb.pack(side=tk.LEFT, padx=(6, 12))
        self.pipeline_cb.bind("<<ComboboxSelected>>", self._on_pipeline_selected)

        create_modern_button(top, "Sao chép từ luồng...", self.ask_copy_from, variant="subtle", font_size=9,
                             padx=10, pady=5).pack(side=tk.LEFT, padx=4)
        create_modern_button(top, "▶ Chạy thử", self.ask_dry_run, variant="teal", font_size=9, padx=12,
                             pady=5).pack(side=tk.LEFT, padx=4)
        create_modern_button(top, "💾 Lưu", lambda: self.save(show_message=True), variant="success", font_size=9,
                             padx=14, pady=5).pack(side=tk.LEFT, padx=4)
        create_modern_button(top, "↺ Khôi phục mặc định", lambda: self.reset_default(confirm=True),
                             variant="warning", font_size=9, padx=10, pady=5).pack(side=tk.LEFT, padx=4)
        create_modern_button(top, "Đóng", self.close, variant="neutral", font_size=9, padx=14,
                             pady=5).pack(side=tk.RIGHT)
        self.status_var = tk.StringVar(value="")
        tk.Label(top, textvariable=self.status_var, font=(FONT_FAMILY, 9, "bold"), bg=HEADER_BG,
                 fg="#fde68a").pack(side=tk.RIGHT, padx=10)

        body = tk.Frame(self.win, bg=BG_COLOR)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        # Palette (left)
        pal = create_card_frame(body, padx=10, pady=10)
        pal.pack(side=tk.LEFT, fill="y")
        tk.Label(pal, text="Bảng khối lọc", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG,
                 fg=TEXT_PRIMARY).pack(anchor="w")
        tk.Label(pal, text="Kéo thả vào làn\n(sau khối Chuẩn hóa)", font=(FONT_FAMILY, 8), bg=CARD_BG,
                 fg=TEXT_MUTED, justify="left").pack(anchor="w", pady=(0, 8))
        self.palette_tiles = {}
        for btype, title, hint in PALETTE_ITEMS:
            tile = tk.Label(pal, text=f"{title}\n{hint}", font=(FONT_FAMILY, 9, "bold"), bg="#ffedd5",
                            fg="#9a3412", relief="solid", bd=1, padx=8, pady=8, justify="left", cursor="fleur",
                            width=26, anchor="w")
            tile.pack(fill="x", pady=4)
            tile.bind("<ButtonPress-1>", lambda e, t=btype: self._palette_press(e, t))
            tile.bind("<B1-Motion>", self._palette_motion)
            tile.bind("<ButtonRelease-1>", self._palette_release)
            self.palette_tiles[btype] = tile
        legend = tk.Frame(pal, bg=CARD_BG)
        legend.pack(fill="x", pady=(16, 0))
        tk.Label(legend, text="Chú thích màu", font=(FONT_FAMILY, 9, "bold"), bg=CARD_BG,
                 fg=TEXT_PRIMARY).pack(anchor="w")
        for name, cat in (("Nguồn", "source"), ("Lọc", "filter"), ("Xử lý", "process"), ("Gửi", "send")):
            row = tk.Frame(legend, bg=CARD_BG)
            row.pack(anchor="w", pady=1)
            tk.Label(row, text="   ", bg=CATEGORY_COLORS[cat][0], highlightbackground=CATEGORY_COLORS[cat][1],
                     highlightthickness=2).pack(side=tk.LEFT)
            tk.Label(row, text=f" {name}", font=(FONT_FAMILY, 8), bg=CARD_BG).pack(side=tk.LEFT)
        tk.Label(legend, text="🔒 khối cố định\nNét đứt xám = đang TẮT", font=(FONT_FAMILY, 8), bg=CARD_BG,
                 fg=TEXT_MUTED, justify="left").pack(anchor="w", pady=(4, 0))

        # Right panel
        right = tk.Frame(body, bg=BG_COLOR, width=390)
        right.pack(side=tk.RIGHT, fill="y", padx=(8, 0))
        right.pack_propagate(False)
        self.props_card = create_card_frame(right, padx=10, pady=8)
        self.props_card.pack(fill="x")
        self.props_body = tk.Frame(self.props_card, bg=CARD_BG)
        self.props_body.pack(fill="x")

        val_card = create_card_frame(right, padx=10, pady=8)
        val_card.pack(fill="x", pady=(8, 0))
        tk.Label(val_card, text="Kiểm tra luồng", font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG,
                 fg=TEXT_PRIMARY).pack(anchor="w")
        self.validation_list = tk.Listbox(val_card, height=6, font=(FONT_FAMILY, 9), relief="flat",
                                          bg="#f8fafc", activestyle="none")
        self.validation_list.pack(fill="x", pady=(4, 0))

        sample_card = create_card_frame(right, padx=10, pady=8)
        sample_card.pack(fill="both", expand=True, pady=(8, 0))
        self.sample_title_var = tk.StringVar(value="Mẫu dòng bị loại (sau khi Chạy thử)")
        tk.Label(sample_card, textvariable=self.sample_title_var, font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG,
                 fg=TEXT_PRIMARY, wraplength=360, justify="left").pack(anchor="w")
        sbox = tk.Frame(sample_card, bg=CARD_BG)
        sbox.pack(fill="both", expand=True, pady=(4, 0))
        self.sample_tree = ttk.Treeview(sbox, show="headings", height=6)
        ssy = ttk.Scrollbar(sbox, orient="vertical", command=self.sample_tree.yview)
        ssx = ttk.Scrollbar(sbox, orient="horizontal", command=self.sample_tree.xview)
        self.sample_tree.configure(yscrollcommand=ssy.set, xscrollcommand=ssx.set)
        self.sample_tree.grid(row=0, column=0, sticky="nsew")
        ssy.grid(row=0, column=1, sticky="ns")
        ssx.grid(row=1, column=0, sticky="ew")
        sbox.rowconfigure(0, weight=1)
        sbox.columnconfigure(0, weight=1)

        # Canvas (center)
        center = create_card_frame(body, padx=4, pady=4)
        center.pack(side=tk.LEFT, fill="both", expand=True, padx=(8, 0))
        self.canvas = tk.Canvas(center, bg="#ffffff", highlightthickness=0)
        csx = ttk.Scrollbar(center, orient="horizontal", command=self.canvas.xview)
        csy = ttk.Scrollbar(center, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=csx.set, yscrollcommand=csy.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        csy.grid(row=0, column=1, sticky="ns")
        csx.grid(row=1, column=0, sticky="ew")
        center.rowconfigure(0, weight=1)
        center.columnconfigure(0, weight=1)
        tk.Label(center, text="Kéo khối từ bảng bên trái thả vào làn  •  Kéo khối lọc để đổi thứ tự  •  Nhấp đúp để "
                              "cấu hình  •  Chuột phải: Bật/Tắt / Nhân bản / Xóa  •  Delete: xóa  •  Ctrl+Z: hoàn tác",
                 font=(FONT_FAMILY, 8), bg=CARD_BG, fg=TEXT_MUTED).grid(row=2, column=0, columnspan=2, sticky="w")

        self.canvas.bind("<ButtonPress-1>", self._canvas_press)
        self.canvas.bind("<B1-Motion>", self._canvas_motion)
        self.canvas.bind("<ButtonRelease-1>", self._canvas_release)
        self.canvas.bind("<Double-1>", self._canvas_double)
        self.canvas.bind("<Button-3>", self._canvas_context)
        for seq in ("<Delete>",):
            self.win.bind(seq, lambda _e: self._delete_selected_shortcut())
        for seq in ("<Control-z>", "<Control-Z>"):
            self.win.bind(seq, lambda _e: (self.undo(), "break")[1])

        self.ctx_menu = tk.Menu(self.win, tearoff=0, font=(FONT_FAMILY, 10))

    # ------------------------------------------------------------- model
    @property
    def pipeline(self) -> dict:
        return self.pipelines[self.current_id]

    def lane_names(self) -> list[str]:
        return list(self.pipeline.get("lanes", {}).keys())

    def lane_blocks(self, lane: str) -> list[dict]:
        if lane == TAIL_LANE:
            return self.pipeline["tail"]
        return self.pipeline["lanes"][lane]

    def find_block(self, block_id: str) -> tuple[str, int, dict] | None:
        for lane in self.lane_names():
            for i, b in enumerate(self.pipeline["lanes"][lane]):
                if b.get("id") == block_id:
                    return lane, i, b
        for i, b in enumerate(self.pipeline["tail"]):
            if b.get("id") == block_id:
                return TAIL_LANE, i, b
        return None

    def _push_undo(self):
        stack = self.undo_stack.setdefault(self.current_id, [])
        stack.append(copy.deepcopy(self.pipeline))
        if len(stack) > UNDO_LIMIT:
            del stack[0]

    def _after_change(self):
        self.dry_results.pop(self.current_id, None)
        self.redraw()

    def is_dirty(self) -> bool:
        return self.pipelines != self._saved_snapshot

    # ------------------------------------------------- programmatic actions
    def set_pipeline(self, pipeline_id: str):
        if pipeline_id not in PIPELINE_IDS:
            raise ValueError(f"Luồng không hợp lệ: {pipeline_id}")
        self.current_id = pipeline_id
        self.selected = None
        self.pipeline_var.set(PIPELINE_TITLES[pipeline_id])
        self.redraw()

    def add_block_at(self, lane: str, index: int, btype: str, **params) -> str:
        if btype not in FILTER_TYPES:
            raise ValueError(f"Chỉ được thêm khối lọc (Lọc ngày / Loại trừ / Chỉ giữ), không phải '{btype}'.")
        if lane not in self.lane_names():
            raise ValueError(f"Làn không hợp lệ: {lane}")
        blocks = self.lane_blocks(lane)
        if index < FIRST_FILTER_INDEX or index > len(blocks):
            raise ValueError("Vị trí thả không hợp lệ: khối lọc phải nằm sau khối Chuẩn hóa.")
        if btype == "date_filter" and "column" not in params:
            params["column"] = "Actual Ship Date" if lane == "MAP_ERP" else "PROD_DATE"
            params.setdefault("enabled", True)
        block = make_block(btype, **params)
        self._push_undo()
        blocks.insert(index, block)
        self.selected = (lane, block["id"])
        self._after_change()
        return block["id"]

    def move_block(self, lane: str, block_id: str, new_index: int) -> bool:
        blocks = self.lane_blocks(lane)
        old = next((i for i, b in enumerate(blocks) if b.get("id") == block_id), None)
        if old is None:
            raise ValueError(f"Không tìm thấy khối {block_id} trong làn {lane}.")
        if not is_filter_block(blocks[old]):
            raise ValueError("Khối cố định (🔒) không thể di chuyển.")
        target = new_index - 1 if new_index > old else new_index
        target = max(FIRST_FILTER_INDEX, min(target, len(blocks) - 1))
        if target == old:
            return False
        self._push_undo()
        blk = blocks.pop(old)
        blocks.insert(target, blk)
        self.selected = (lane, block_id)
        self._after_change()
        return True

    def toggle_block(self, lane: str, block_id: str) -> bool:
        found = self.find_block(block_id)
        if not found or found[0] != lane:
            raise ValueError(f"Không tìm thấy khối {block_id}.")
        blk = found[2]
        if not is_filter_block(blk):
            raise ValueError("Chỉ bật/tắt được khối lọc.")
        self._push_undo()
        blk["enabled"] = not bool(blk.get("enabled", True))
        self._after_change()
        return blk["enabled"]

    def duplicate_block(self, lane: str, block_id: str) -> str:
        found = self.find_block(block_id)
        if not found or found[0] != lane or not is_filter_block(found[2]):
            raise ValueError("Chỉ nhân bản được khối lọc.")
        self._push_undo()
        clone = copy.deepcopy(found[2])
        clone["id"] = new_block_id()
        self.lane_blocks(lane).insert(found[1] + 1, clone)
        self.selected = (lane, clone["id"])
        self._after_change()
        return clone["id"]

    def delete_block(self, lane: str, block_id: str) -> bool:
        found = self.find_block(block_id)
        if not found or found[0] != lane:
            raise ValueError(f"Không tìm thấy khối {block_id}.")
        if not is_filter_block(found[2]):
            raise ValueError("Khối cố định (🔒) không thể xóa.")
        self._push_undo()
        del self.lane_blocks(lane)[found[1]]
        if self.selected and self.selected[1] == block_id:
            self.selected = None
        self._after_change()
        return True

    def update_block(self, lane: str, block_id: str, params: dict) -> None:
        found = self.find_block(block_id)
        if not found or found[0] != lane:
            raise ValueError(f"Không tìm thấy khối {block_id}.")
        blk = found[2]
        if not is_filter_block(blk) and blk.get("type") != "column_map":
            raise ValueError("Khối này không có thông số chỉnh sửa được.")
        new_vals = {k: v for k, v in params.items() if k not in ("id", "type")}
        if all(blk.get(k) == v for k, v in new_vals.items()):
            return
        self._push_undo()
        blk.update(copy.deepcopy(new_vals))
        self._after_change()

    def undo(self) -> bool:
        stack = self.undo_stack.get(self.current_id) or []
        if not stack:
            self.status_var.set("Không còn thao tác để hoàn tác")
            return False
        self.pipelines[self.current_id] = stack.pop()
        if self.selected and not self.find_block(self.selected[1]):
            self.selected = None
        self._after_change()
        self.status_var.set("Đã hoàn tác (Ctrl+Z)")
        return True

    def copy_from(self, source_id: str) -> bool:
        if source_id == self.current_id or source_id not in self.pipelines:
            return False
        src = self.pipelines[source_id]
        if src.get("kind") != self.pipeline.get("kind"):
            raise ValueError("Chỉ sao chép được giữa các luồng cùng loại (Gửi Email ↔ Gửi Email).")
        self._push_undo()
        clone = copy.deepcopy(src)
        clone["id"] = self.current_id
        clone["title"] = PIPELINE_TITLES[self.current_id]
        for lane_blocks in clone["lanes"].values():
            for b in lane_blocks:
                b["id"] = new_block_id()
        for b in clone["tail"]:
            b["id"] = new_block_id()
        self.pipelines[self.current_id] = clone
        self.selected = None
        self._after_change()
        return True

    def reset_default(self, confirm: bool = True) -> bool:
        if confirm and not messagebox.askyesno(
            "Khôi phục mặc định",
            f"Khôi phục luồng '{PIPELINE_TITLES[self.current_id]}' về mặc định (hành vi gốc)?\n"
            "Thay đổi chỉ được ghi khi bấm 💾 Lưu.",
            parent=self.win,
        ):
            return False
        self._push_undo()
        self.pipelines[self.current_id] = default_pipeline(self.current_id)
        self.selected = None
        self._after_change()
        return True

    def validate(self) -> dict:
        avail = (self.dry_results.get(self.current_id) or {}).get("columns")
        return validate_pipeline(self.pipeline, available_columns=avail)

    def save(self, show_message: bool = True) -> bool:
        problems = {pid: validate_pipeline(p) for pid, p in self.pipelines.items()}
        cur = self.validate()
        problems[self.current_id] = cur
        bad = {pid: r["errors"] for pid, r in problems.items() if r["errors"]}
        if bad:
            if show_message:
                lines = []
                for pid, errs in bad.items():
                    lines.append(f"[{PIPELINE_TITLES[pid]}]")
                    lines.extend(f"  • {e}" for e in errs[:8])
                messagebox.showerror("Không thể lưu — luồng chưa hợp lệ", "\n".join(lines), parent=self.win)
            self.status_var.set("✗ Chưa lưu: luồng có lỗi")
            return False
        try:
            save_pipelines(self.pipelines, self.pipelines_path)
        except OSError as exc:
            logger.exception("Save pipelines failed: %s", exc)
            if show_message:
                messagebox.showerror("Lỗi lưu", f"Không thể ghi pipelines.json:\n{exc}", parent=self.win)
            return False
        self._saved_snapshot = copy.deepcopy(self.pipelines)
        self.status_var.set(f"✓ Đã lưu lúc {datetime.datetime.now():%H:%M:%S}")
        if show_message:
            messagebox.showinfo("Đã lưu", "Đã lưu cấu hình luồng xử lý (pipelines.json).", parent=self.win)
        return True

    def close(self):
        if self.is_dirty():
            ans = messagebox.askyesnocancel("Lưu thay đổi?", "Luồng xử lý có thay đổi chưa lưu. Lưu trước khi đóng?",
                                            parent=self.win)
            if ans is None:
                return
            if ans and not self.save(show_message=True):
                return
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except tk.TclError:
            pass

    # --------------------------------------------------------- dry run
    def _load_lane_source(self, lane: str) -> pd.DataFrame | None:
        if self.pipeline.get("kind") == "monthly":
            try:
                from ult.SendEmail.Guidle.config import load_monthly_config

                kjs_path = clean_text(load_monthly_config().get("last_kjs_path", ""))
                if kjs_path and Path(kjs_path).is_file() and self.data_dir == get_datasetc_dir("Data by classification"):
                    return read_tabular_file(kjs_path)
            except Exception as exc:
                logger.warning("Dry-run monthly: không đọc được file KJS đã nhớ: %s", exc)
        work = self.data_dir / f"data_work_{lane}.csv"
        if not work.is_file():
            return None
        return read_csv_with_fallback(work, dtype=str, keep_default_na=False, low_memory=False)

    def run_dry_run(self, date_from: datetime.date | None, date_to: datetime.date | None) -> dict:
        """Chạy thử luồng hiện tại trên data_work_*.csv gần nhất. Không copy / gửi gì."""
        result = {"lanes": {}, "columns": {}, "errors": [], "date_from": date_from, "date_to": date_to}
        period = self.current_id.replace("send_", "") if self.pipeline.get("kind") == "send" else ""
        ss_set, mskh_set = set(), set()
        if period and self.catalog_path.is_file():
            try:
                cat = read_csv_with_fallback(self.catalog_path, dtype=str, keep_default_na=False)
                ss_set, mskh_set = catalog_match_sets(cat, period)
            except Exception as exc:
                result["errors"].append(f"Không đọc được danh mục Data: {exc}")
        key_cols = {"MAP_ERP": ("Sales Part No", "End Customer No"), "KJS": ("ITEM", "CUSTOMER")}
        for lane in self.lane_names():
            src = self._load_lane_source(lane)
            if src is None:
                result["errors"].append(f"{LANE_TITLES.get(lane, lane)}: chưa có file data_work_{lane}.csv")
                continue
            result["columns"][lane] = [str(c) for c in src.columns]
            try:
                out, stats = run_pipeline_lane(self.pipeline, lane, src, date_from, date_to)
            except PipelineError as exc:
                result["errors"].append(str(exc))
                continue
            matched = None
            if period and lane in key_cols and all(c in out.columns for c in key_cols[lane]):
                c_ss, c_mk = key_cols[lane]
                matched = int((out[c_ss].isin(ss_set) & out[c_mk].isin(mskh_set)).sum())
            result["lanes"][lane] = {"stats": stats, "rows_in": len(src), "rows_out": len(out), "matched": matched}
        self.dry_results[self.current_id] = result
        self.redraw()
        self._show_dry_summary_in_status(result)
        return result

    def _show_dry_summary_in_status(self, result: dict):
        parts = []
        for lane, info in result["lanes"].items():
            txt = f"{lane.replace('_', '-')}: {info['rows_in']:,}→{info['rows_out']:,}"
            if info.get("matched") is not None:
                txt += f" (khớp {info['matched']:,})"
            parts.append(txt)
        if result["errors"]:
            parts.append("⚠ " + "; ".join(result["errors"])[:120])
        self.status_var.set("Chạy thử: " + "  |  ".join(parts))

    def ask_dry_run(self):
        today = datetime.date.today()
        first = today.replace(day=1)
        last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        dlg = tk.Toplevel(self.win)
        dlg.title("Chạy thử luồng")
        dlg.configure(bg=BG_COLOR)
        dlg.resizable(False, False)
        card = create_card_frame(dlg, padx=18, pady=14)
        card.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(card, text="Khoảng ngày dùng cho khối Lọc ngày (dd/mm/yyyy):", font=(FONT_FAMILY, 10, "bold"),
                 bg=CARD_BG, fg=TEXT_PRIMARY).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        tk.Label(card, text="Từ ngày", bg=CARD_BG, font=(FONT_FAMILY, 10)).grid(row=1, column=0, sticky="w")
        e_from = tk.Entry(card, width=14, font=(FONT_FAMILY, 10), relief="solid", bd=1)
        e_from.grid(row=1, column=1, padx=6)
        e_from.insert(0, format_ui_date(first))
        tk.Label(card, text="Đến ngày", bg=CARD_BG, font=(FONT_FAMILY, 10)).grid(row=1, column=2, sticky="w")
        e_to = tk.Entry(card, width=14, font=(FONT_FAMILY, 10), relief="solid", bd=1)
        e_to.grid(row=1, column=3, padx=6)
        e_to.insert(0, format_ui_date(last))
        tk.Label(card, text=f"Dữ liệu: data_work_*.csv mới nhất trong\n{self.data_dir}\n(Chạy thử KHÔNG copy / gửi gì)",
                 font=(FONT_FAMILY, 8), bg=CARD_BG, fg=TEXT_MUTED, justify="left").grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(8, 0))

        def _go():
            d_from = parse_ui_date(e_from.get())
            d_to = parse_ui_date(e_to.get())
            if d_from is None or d_to is None or d_from > d_to:
                messagebox.showwarning("Ngày không hợp lệ", "Nhập ngày đúng dd/mm/yyyy và Từ ngày ≤ Đến ngày.",
                                       parent=dlg)
                return
            dlg.destroy()
            self.win.config(cursor="watch")
            self.win.update_idletasks()
            try:
                res = self.run_dry_run(d_from, d_to)
            finally:
                self.win.config(cursor="")
            if res["errors"]:
                messagebox.showwarning("Chạy thử — cảnh báo", "\n".join(res["errors"]), parent=self.win)

        btns = tk.Frame(card, bg=CARD_BG)
        btns.grid(row=3, column=0, columnspan=4, pady=(12, 0))
        create_modern_button(btns, "▶ Chạy thử", _go, variant="teal", padx=14, pady=6).pack(side=tk.LEFT, padx=4)
        create_modern_button(btns, "Hủy", dlg.destroy, variant="neutral", padx=14, pady=6).pack(side=tk.LEFT, padx=4)
        make_modal(dlg, self.win)
        center_window(dlg, self.win)
        bind_dialog_keys(dlg, on_submit=_go, on_cancel=dlg.destroy)

    def ask_copy_from(self):
        kind = self.pipeline.get("kind")
        options = [p for p in PIPELINE_IDS if p != self.current_id and self.pipelines[p].get("kind") == kind]
        if not options:
            messagebox.showinfo("Sao chép từ luồng", "Không có luồng cùng loại để sao chép.", parent=self.win)
            return
        dlg = tk.Toplevel(self.win)
        dlg.title("Sao chép từ luồng")
        dlg.configure(bg=BG_COLOR)
        card = create_card_frame(dlg, padx=18, pady=14)
        card.pack(fill="both", expand=True, padx=12, pady=12)
        tk.Label(card, text=f"Sao chép toàn bộ khối vào luồng '{PIPELINE_TITLES[self.current_id]}' từ:",
                 font=(FONT_FAMILY, 10, "bold"), bg=CARD_BG).pack(anchor="w")
        var = tk.StringVar(value=PIPELINE_TITLES[options[0]])
        ttk.Combobox(card, textvariable=var, state="readonly", width=34,
                     values=[PIPELINE_TITLES[p] for p in options]).pack(fill="x", pady=8)

        def _ok():
            pid = next((p for p in options if PIPELINE_TITLES[p] == var.get()), None)
            dlg.destroy()
            if pid:
                self.copy_from(pid)

        btns = tk.Frame(card, bg=CARD_BG)
        btns.pack()
        create_modern_button(btns, "Sao chép", _ok, variant="primary", padx=14, pady=6).pack(side=tk.LEFT, padx=4)
        create_modern_button(btns, "Hủy", dlg.destroy, variant="neutral", padx=14, pady=6).pack(side=tk.LEFT, padx=4)
        make_modal(dlg, self.win)
        center_window(dlg, self.win)
        bind_dialog_keys(dlg, on_submit=_ok, on_cancel=dlg.destroy)

    # ------------------------------------------------------------ layout
    def _compute_layout(self):
        pos = {}
        rows = {}
        lanes = self.lane_names()
        max_end = LEFT
        for i, lane in enumerate(lanes):
            y0 = TOP + i * LANE_H
            rows[lane] = (y0, y0 + LANE_H)
            yc = y0 + LANE_H / 2
            blocks = self.pipeline["lanes"][lane]
            for j, b in enumerate(blocks):
                x1 = LEFT + j * (BLOCK_W + GAP)
                pos[b["id"]] = (x1, yc - BLOCK_H / 2, x1 + BLOCK_W, yc + BLOCK_H / 2)
                max_end = max(max_end, x1 + BLOCK_W)
        # Hàng "Sau khi ghép" nằm dưới các làn để nhìn trọn luồng không cần cuộn ngang
        ty0 = TOP + len(lanes) * LANE_H + JOIN_EXTRA
        tyc = ty0 + LANE_H / 2
        for j, b in enumerate(self.pipeline["tail"]):
            x1 = LEFT + j * (BLOCK_W + GAP)
            pos[b["id"]] = (x1, tyc - BLOCK_H / 2, x1 + BLOCK_W, tyc + BLOCK_H / 2)
        self._positions = pos
        self._lane_rows = rows
        self._tail_row = (ty0, ty0 + LANE_H)
        self._bus_x = max_end + GAP / 2 + 6

    def slot_at(self, cx: float, cy: float, restrict_lane: str | None = None) -> tuple[str, int] | None:
        """Vị trí thả (làn, chỉ số chèn) tại tọa độ canvas; None nếu ngoài vùng cho phép."""
        for lane, (y0, y1) in self._lane_rows.items():
            if not (y0 <= cy <= y1):
                continue
            if restrict_lane and lane != restrict_lane:
                return None
            blocks = self.pipeline["lanes"][lane]
            idx = sum(1 for b in blocks if (self._positions[b["id"]][0] + self._positions[b["id"]][2]) / 2 < cx)
            idx = max(FIRST_FILTER_INDEX, min(idx, len(blocks)))
            if blocks:
                last_x2 = self._positions[blocks[-1]["id"]][2]
                if cx > last_x2 + GAP + BLOCK_W:
                    return None
            return lane, idx
        return None

    def _slot_x(self, lane: str, idx: int) -> float:
        blocks = self.pipeline["lanes"][lane]
        if idx < len(blocks):
            return self._positions[blocks[idx]["id"]][0] - GAP / 2
        return self._positions[blocks[-1]["id"]][2] + GAP / 2

    # ------------------------------------------------------------ drawing
    def redraw(self):
        c = self.canvas
        c.delete("all")
        self._compute_layout()
        dry = (self.dry_results.get(self.current_id) or {}).get("lanes", {})
        lanes = self.lane_names()

        for i, lane in enumerate(lanes):
            y0, y1 = self._lane_rows[lane]
            c.create_rectangle(6, y0 + 6, LEFT + 10 + len(self.pipeline["lanes"][lane]) * (BLOCK_W + GAP), y1 - 6,
                               fill="#f8fafc" if i % 2 == 0 else "#f1f5f9", outline="#e2e8f0", tags=("lane_bg",))
            c.create_text(14, (y0 + y1) / 2, text=LANE_TITLES.get(lane, lane).replace("Làn ", "Làn\n"),
                          anchor="w", font=(FONT_FAMILY, 10, "bold"), fill="#334155", tags=("lane_label",))
            blocks = self.pipeline["lanes"][lane]
            lane_stats = {s["id"]: s for s in (dry.get(lane, {}) or {}).get("stats", [])}
            for j, b in enumerate(blocks):
                if j + 1 < len(blocks):
                    self._draw_arrow(b["id"], blocks[j + 1]["id"], lane_stats.get(b["id"]))
            if blocks and self.pipeline["tail"]:
                last = blocks[-1]["id"]
                info = dry.get(lane)
                label = None
                if info:
                    label = f"{info['rows_out']:,} dòng"
                    if info.get("matched") is not None:
                        label += f" • khớp DM: {info['matched']:,}"
                self._draw_join_connector(last, self.pipeline["tail"][0]["id"], label, i)
            for b in blocks:
                self._draw_block(lane, b, lane_stats.get(b["id"]))
        tail = self.pipeline["tail"]
        if tail:
            ty0, ty1 = self._tail_row
            tail_end = self._positions[tail[-1]["id"]][2]
            c.create_rectangle(6, ty0 + 6, tail_end + 20, ty1 - 6, fill="#f5f3ff", outline="#e2e8f0",
                               tags=("lane_bg",))
            c.create_text(14, (ty0 + ty1) / 2, text="Sau khi\nghép", anchor="w", font=(FONT_FAMILY, 10, "bold"),
                          fill="#4c1d95", tags=("lane_label",))
            c.tag_lower("lane_bg")
        for j, b in enumerate(tail):
            if j + 1 < len(tail):
                self._draw_arrow(b["id"], tail[j + 1]["id"], None)
            self._draw_block(TAIL_LANE, b, None)

        bbox = c.bbox("all") or (0, 0, 800, 400)
        c.configure(scrollregion=(0, 0, bbox[2] + 60, bbox[3] + 40))
        self._refresh_props()
        self._refresh_validation()
        self._refresh_sample()

    def _draw_arrow(self, from_id: str, to_id: str, stat: dict | None, text: str | None = None, color="#475569"):
        a = self._positions[from_id]
        b = self._positions[to_id]
        x1, y1 = a[2], (a[1] + a[3]) / 2
        x2, y2 = b[0], (b[1] + b[3]) / 2
        self.canvas.create_line(x1 + 2, y1, x2 - 3, y2, arrow=tk.LAST, width=2, fill=color, tags=("arrow",))
        if stat is not None and text is None:
            text = f"{stat['rows_in']:,}→{stat['rows_out']:,}"
        if text:
            # Nhãn số dòng vào→ra đặt phía trên mũi tên (không đè lên nội dung khối)
            mx = (x1 + x2) / 2
            top = min(a[1], b[1])
            self.canvas.create_text(mx, top - 11, text=text, font=(FONT_FAMILY, 8, "bold"), fill="#0f766e",
                                    tags=("arrow_label",), justify="center")

    def _draw_join_connector(self, from_id: str, join_id: str, text: str | None, lane_idx: int):
        """Đường gấp khúc từ khối cuối của làn xuống khối 'Ghép danh mục' ở hàng 'Sau khi ghép'."""
        a = self._positions[from_id]
        j = self._positions[join_id]
        x1, y1 = a[2] + 2, (a[1] + a[3]) / 2
        bus = self._bus_x + lane_idx * 8
        ych = j[1] - 16 - lane_idx * 6
        jx = (j[0] + j[2]) / 2 + (lane_idx - 0.5) * 18
        self.canvas.create_line(x1, y1, bus, y1, bus, ych, jx, ych, jx, j[1] - 2, arrow=tk.LAST, width=2,
                                fill="#64748b", tags=("arrow", "join_connector"))
        if text:
            self.canvas.create_text(bus + 10, y1 - 10, text=text, anchor="w", font=(FONT_FAMILY, 8, "bold"),
                                    fill="#0f766e", tags=("arrow_label",))

    def _draw_block(self, lane: str, block: dict, stat: dict | None):
        c = self.canvas
        x1, y1, x2, y2 = self._positions[block["id"]]
        btype = block.get("type", "")
        cat = BLOCK_CATEGORY.get(btype, "process")
        enabled = bool(block.get("enabled", True))
        fill, outline = CATEGORY_COLORS[cat] if enabled else DISABLED_COLORS
        is_sel = self.selected is not None and self.selected[1] == block["id"]
        tag_id = f"blk:{block['id']}"
        tags = ("block", tag_id, f"lane:{lane}")
        c.create_polygon(_rounded_rect_points(x1, y1, x2, y2), smooth=True, fill=fill,
                         outline="#0f172a" if is_sel else outline, width=3 if is_sel else 2,
                         dash=() if enabled else (5, 3), tags=tags)
        title = block.get("label") or BLOCK_LABELS.get(btype, btype)
        prefix = "🔒 " if not is_filter_block(block) else ""
        if btype == "source":
            title = block.get("label") or f"Nguồn {block.get('source', '')}"
        c.create_text((x1 + x2) / 2, y1 + 15, text=f"{prefix}{title}", font=(FONT_FAMILY, 9, "bold"),
                      fill="#0f172a" if enabled else "#64748b", width=BLOCK_W - 10, tags=tags)
        sub = ""
        if btype in FILTER_TYPES:
            full = describe_block(block)
            sub = full.split(": ", 1)[1] if ": " in full else ""
            if not enabled:
                sub = "(TẮT) " + sub
        elif btype == "column_map":
            sub = f"{len([v for v in (block.get('map') or {}).values() if v])} cột chuẩn"
        elif btype == "normalize":
            sub = "strip + VIẾT HOA khóa"
        elif btype == "match_catalog":
            sub = f"theo {block.get('by', '')}"
        elif btype == "outlook":
            sub = "Nháp / Xem / Gửi"
        elif btype == "zip_split":
            sub = "theo Max MB"
        c.create_text((x1 + x2) / 2, y1 + 42, text=sub, font=(FONT_FAMILY, 8),
                      fill="#475569" if enabled else "#94a3b8", width=BLOCK_W - 12, tags=tags)
        if stat is not None and stat.get("removed"):
            c.create_text(x2 - 6, y2 + 9, text=f"-{stat['removed']:,}", anchor="e", font=(FONT_FAMILY, 8, "bold"),
                          fill="#dc2626", tags=tags)

    # ------------------------------------------------------- right panel
    def _refresh_validation(self):
        res = self.validate()
        lb = self.validation_list
        lb.delete(0, tk.END)
        for e in res["errors"]:
            lb.insert(tk.END, f"✗ {e}")
            lb.itemconfig(tk.END, foreground="#b91c1c")
        for w in res["warnings"]:
            lb.insert(tk.END, f"⚠ {w}")
            lb.itemconfig(tk.END, foreground="#b45309")
        if not res["errors"] and not res["warnings"]:
            lb.insert(tk.END, "✓ Luồng hợp lệ — có thể Lưu.")
            lb.itemconfig(tk.END, foreground="#15803d")
        self.last_validation = res

    def _refresh_sample(self):
        tree = self.sample_tree
        tree.delete(*tree.get_children())
        tree["columns"] = ()
        if not self.selected:
            return
        lane, bid = self.selected
        dry = (self.dry_results.get(self.current_id) or {}).get("lanes", {}).get(lane)
        if not dry:
            self.sample_title_var.set("Mẫu dòng bị loại (sau khi Chạy thử)")
            return
        stat = next((s for s in dry["stats"] if s["id"] == bid), None)
        if stat is None:
            return
        sample = stat.get("removed_sample")
        self.sample_title_var.set(
            f"{stat['label']}: {stat['rows_in']:,} → {stat['rows_out']:,} (loại {stat['removed']:,})"
            + (f"\n{stat['note']}" if stat.get("note") else "")
        )
        if sample is None or sample.empty:
            return
        cols = [str(c) for c in sample.columns][:14]
        tree["columns"] = cols
        for col in cols:
            tree.heading(col, text=col)
            tree.column(col, width=110, anchor="w", stretch=False)
        for rec in sample[cols].itertuples(index=False, name=None):
            tree.insert("", "end", values=[clean_text(v) for v in rec])

    def _column_choices(self, lane: str) -> list[str]:
        avail = ((self.dry_results.get(self.current_id) or {}).get("columns") or {}).get(lane)
        base = list(avail) if avail else list(KNOWN_SOURCE_COLUMNS.get(lane, []))
        for f in LANE_FIELDS.get((self.pipeline.get("kind"), lane), []):
            if f not in base:
                base.append(f)
        return base

    def build_block_form(self, container, lane: str, block: dict, on_done=None):
        """Dựng form thuộc tính khối (dùng chung cho khung phải & hộp thoại nhấp đúp)."""
        for w in container.winfo_children():
            w.destroy()
        btype = block.get("type", "")
        locked = not is_filter_block(block)
        tk.Label(container, text=f"{'🔒 ' if locked else ''}{BLOCK_LABELS.get(btype, btype)}",
                 font=(FONT_FAMILY, 11, "bold"), bg=CARD_BG, fg=TEXT_PRIMARY).grid(row=0, column=0, columnspan=2,
                                                                                 sticky="w")
        lane_txt = "Sau khi ghép" if lane == TAIL_LANE else LANE_TITLES.get(lane, lane)
        tk.Label(container, text=f"{lane_txt} • mã khối {block.get('id')}", font=(FONT_FAMILY, 8), bg=CARD_BG,
                 fg=TEXT_MUTED).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
        getters = {}
        row = 2

        def _lbl(text, r):
            tk.Label(container, text=text, font=(FONT_FAMILY, 9, "bold"), bg=CARD_BG, fg=TEXT_PRIMARY).grid(
                row=r, column=0, sticky="w", pady=2, padx=(0, 6))

        if btype in FILTER_TYPES:
            en_var = tk.BooleanVar(value=bool(block.get("enabled", True)))
            tk.Checkbutton(container, text="Bật khối này", variable=en_var, bg=CARD_BG,
                           font=(FONT_FAMILY, 9)).grid(row=row, column=0, columnspan=2, sticky="w")
            getters["enabled"] = en_var.get
            row += 1
            _lbl("Cột:", row)
            col_var = tk.StringVar(value=block.get("column", ""))
            ttk.Combobox(container, textvariable=col_var, values=self._column_choices(lane), width=28).grid(
                row=row, column=1, sticky="ew", pady=2)
            getters["column"] = lambda v=col_var: clean_text(v.get())
            row += 1
            if btype == "date_filter":
                df_var = tk.BooleanVar(value=bool(block.get("dayfirst", True)))
                tk.Checkbutton(container, text="Ngày dạng dd/mm (ngày trước tháng)", variable=df_var, bg=CARD_BG,
                               font=(FONT_FAMILY, 9)).grid(row=row, column=0, columnspan=2, sticky="w")
                getters["dayfirst"] = df_var.get
                row += 1
                for key, text in (("date_from", "Từ ngày cố định:"), ("date_to", "Đến ngày cố định:")):
                    _lbl(text, row)
                    v = tk.StringVar(value=block.get(key, ""))
                    tk.Entry(container, textvariable=v, width=14, font=(FONT_FAMILY, 9), relief="solid", bd=1).grid(
                        row=row, column=1, sticky="w", pady=2)
                    getters[key] = lambda vv=v: clean_text(vv.get())
                    row += 1
                tk.Label(container, text="Để trống = dùng ô Từ ngày – Đến ngày ở màn hình Gửi.", font=(FONT_FAMILY, 8),
                         bg=CARD_BG, fg=TEXT_MUTED).grid(row=row, column=0, columnspan=2, sticky="w")
                row += 1
            else:
                _lbl("Phép so sánh:", row)
                op_labels = [f"{lbl} ({code})" for code, lbl in OPS.items()]
                cur_op = block.get("op", "not_empty")
                op_var = tk.StringVar(value=f"{OPS.get(cur_op, cur_op)} ({cur_op})")
                ttk.Combobox(container, textvariable=op_var, values=op_labels, state="readonly", width=26).grid(
                    row=row, column=1, sticky="ew", pady=2)
                getters["op"] = lambda v=op_var: v.get().rsplit("(", 1)[-1].rstrip(")").strip()
                row += 1
                _lbl("Giá trị:", row)
                val_var = tk.StringVar(value=block.get("value", ""))
                tk.Entry(container, textvariable=val_var, width=28, font=(FONT_FAMILY, 9), relief="solid", bd=1).grid(
                    row=row, column=1, sticky="ew", pady=2)
                getters["value"] = lambda v=val_var: clean_text(v.get())
                row += 1
                tk.Label(container, text="So sánh không phân biệt hoa thường; 'độ dài' cần số nguyên.",
                         font=(FONT_FAMILY, 8), bg=CARD_BG, fg=TEXT_MUTED).grid(row=row, column=0, columnspan=2,
                                                                                sticky="w")
                row += 1
        elif btype == "column_map":
            kind = self.pipeline.get("kind")
            required = LANE_REQUIRED.get((kind, lane), [])
            cmap = dict(block.get("map") or {})
            map_vars = {}
            tk.Label(container, text="Cột chuẩn  ←  Cột trong file (tự khớp mờ nếu khác tên)", font=(FONT_FAMILY, 8),
                     bg=CARD_BG, fg=TEXT_MUTED).grid(row=row, column=0, columnspan=2, sticky="w")
            row += 1
            for field in LANE_FIELDS.get((kind, lane), []):
                _lbl(f"{field}{' *' if field in required else ''}:", row)
                v = tk.StringVar(value=cmap.get(field, field))
                ttk.Combobox(container, textvariable=v, values=self._column_choices(lane), width=24).grid(
                    row=row, column=1, sticky="ew", pady=2)
                map_vars[field] = v
                row += 1
            getters["map"] = lambda mv=map_vars: {k: clean_text(v.get()) for k, v in mv.items()}
        else:
            desc = {
                "source": f"Đọc file nguồn {block.get('source', '')} (data_work_{block.get('source', '')}.csv) — "
                          "giữ tương thích định dạng file cũ.",
                "normalize": "Cắt khoảng trắng + VIẾT HOA cột khóa: "
                             + ", ".join(block.get("upper_columns") or []) + " (danh mục cũng viết hoa 2 phía).",
                "match_catalog": f"Ghép với danh mục theo {block.get('by', '')} (đúng logic hiện tại).",
                "copy_compress": "Copy PDF theo Lot & nén PyMuPDF (giữ bản gốc nếu 'ko nén file').",
                "copy_origin": "Luôn chép bản sạch từ thư mục gốc trước khi sửa.",
                "edit_excel": "Sửa Excel qua 1 tiến trình Excel COM ẩn (giữ công thức).",
                "zip_split": "Chia gói ZIP theo Max MB của danh mục Email.",
                "outlook": "Chế độ Outlook (Nháp / Xem trước / Gửi ngay) chọn ở màn hình Gửi.",
            }.get(btype, "")
            tk.Label(container, text=desc, font=(FONT_FAMILY, 9), bg=CARD_BG, fg=TEXT_PRIMARY, wraplength=350,
                     justify="left").grid(row=row, column=0, columnspan=2, sticky="w")
            row += 1
            tk.Label(container, text="Khối cố định — không thể xóa / di chuyển.", font=(FONT_FAMILY, 8),
                     bg=CARD_BG, fg=TEXT_MUTED).grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
            row += 1
        container.columnconfigure(1, weight=1)

        if getters:
            def _apply():
                params = {k: g() for k, g in getters.items()}
                try:
                    self.update_block(lane, block["id"], params)
                except ValueError as exc:
                    messagebox.showerror("Không thể áp dụng", str(exc), parent=self.win)
                    return
                if callable(on_done):
                    on_done()

            create_modern_button(container, "✓ Áp dụng thay đổi", _apply, variant="primary", font_size=9, padx=12,
                                 pady=5).grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        return getters

    def _refresh_props(self):
        body = self.props_body
        if not self.selected or not self.find_block(self.selected[1]):
            for w in body.winfo_children():
                w.destroy()
            tk.Label(body, text="Thuộc tính khối", font=(FONT_FAMILY, 11, "bold"), bg=CARD_BG,
                     fg=TEXT_PRIMARY).pack(anchor="w")
            tk.Label(body, text="Nhấp chọn 1 khối trên sơ đồ để xem / sửa thông số.", font=(FONT_FAMILY, 9),
                     bg=CARD_BG, fg=TEXT_MUTED).pack(anchor="w")
            return
        lane, _idx, blk = self.find_block(self.selected[1])
        self.build_block_form(body, lane, blk)

    def open_block_dialog(self, block_id: str):
        found = self.find_block(block_id)
        if not found:
            return None
        lane, _i, blk = found
        dlg = tk.Toplevel(self.win)
        dlg.title(f"Cấu hình khối — {BLOCK_LABELS.get(blk.get('type'), blk.get('type'))}")
        dlg.configure(bg=BG_COLOR)
        card = create_card_frame(dlg, padx=16, pady=12)
        card.pack(fill="both", expand=True, padx=10, pady=10)
        self.build_block_form(card, lane, blk, on_done=dlg.destroy)
        make_modal(dlg, self.win)
        center_window(dlg, self.win)
        bind_dialog_keys(dlg, on_cancel=dlg.destroy)
        return dlg

    # -------------------------------------------------------- events
    def _on_pipeline_selected(self, _evt=None):
        title = self.pipeline_var.get()
        pid = next((p for p in PIPELINE_IDS if PIPELINE_TITLES[p] == title), self.current_id)
        self.set_pipeline(pid)

    def _block_at(self, cx, cy) -> str | None:
        for item in reversed(self.canvas.find_overlapping(cx - 1, cy - 1, cx + 1, cy + 1)):
            for t in self.canvas.gettags(item):
                if t.startswith("blk:"):
                    return t[4:]
        return None

    def _canvas_xy(self, event):
        return self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)

    def _canvas_press(self, event):
        self.canvas.focus_set()
        cx, cy = self._canvas_xy(event)
        bid = self._block_at(cx, cy)
        if bid is None:
            self.selected = None
            self._drag = None
            self.redraw()
            return
        found = self.find_block(bid)
        self.selected = (found[0], bid)
        self._drag = None
        if is_filter_block(found[2]):
            self._drag = {"mode": "move", "lane": found[0], "id": bid, "x0": cx, "y0": cy, "moved": False}
        self.redraw()

    def _show_drag_feedback(self, cx, cy, slot, label):
        c = self.canvas
        c.delete("drag_ghost")
        c.delete("drop_ind")
        c.create_rectangle(cx - BLOCK_W / 2, cy - BLOCK_H / 2, cx + BLOCK_W / 2, cy + BLOCK_H / 2,
                           outline="#ea580c", dash=(4, 3), width=2, tags=("drag_ghost",))
        c.create_text(cx, cy, text=label, font=(FONT_FAMILY, 9, "bold"), fill="#9a3412", tags=("drag_ghost",))
        if slot:
            lane, idx = slot
            x = self._slot_x(lane, idx)
            y0, y1 = self._lane_rows[lane]
            c.create_line(x, y0 + 14, x, y1 - 14, fill="#2563eb", width=5, tags=("drop_ind",))

    def _clear_drag_feedback(self):
        self.canvas.delete("drag_ghost")
        self.canvas.delete("drop_ind")

    def _canvas_motion(self, event):
        d = self._drag
        if not d or d.get("mode") != "move":
            return
        cx, cy = self._canvas_xy(event)
        if not d["moved"] and abs(cx - d["x0"]) + abs(cy - d["y0"]) < 6:
            return
        d["moved"] = True
        slot = self.slot_at(cx, cy, restrict_lane=d["lane"])
        _lane, _i, blk = self.find_block(d["id"])
        self._show_drag_feedback(cx, cy, slot, BLOCK_LABELS.get(blk.get("type"), ""))

    def _canvas_release(self, event):
        d = self._drag
        self._drag = None
        self._clear_drag_feedback()
        if not d or d.get("mode") != "move" or not d.get("moved"):
            return
        cx, cy = self._canvas_xy(event)
        slot = self.slot_at(cx, cy, restrict_lane=d["lane"])
        if slot:
            self.move_block(d["lane"], d["id"], slot[1])

    def _canvas_double(self, event):
        cx, cy = self._canvas_xy(event)
        bid = self._block_at(cx, cy)
        if bid:
            self.open_block_dialog(bid)

    def _canvas_context(self, event):
        cx, cy = self._canvas_xy(event)
        bid = self._block_at(cx, cy)
        if not bid:
            return
        lane, _i, blk = self.find_block(bid)
        self.selected = (lane, bid)
        self.redraw()
        m = self.ctx_menu
        m.delete(0, tk.END)
        is_f = is_filter_block(blk)
        state = "normal" if is_f else "disabled"
        m.add_command(label="Tắt khối" if blk.get("enabled", True) else "Bật khối",
                      command=lambda: self.toggle_block(lane, bid), state=state)
        m.add_command(label="Nhân bản", command=lambda: self.duplicate_block(lane, bid), state=state)
        m.add_command(label="Xóa", command=lambda: self.delete_block(lane, bid), state=state)
        m.add_separator()
        m.add_command(label="Cấu hình...", command=lambda: self.open_block_dialog(bid))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _delete_selected_shortcut(self):
        focus = self.win.focus_get()
        if isinstance(focus, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text, tk.Spinbox)):
            return None
        if not self.selected:
            return "break"
        lane, bid = self.selected
        found = self.find_block(bid)
        if found and is_filter_block(found[2]):
            self.delete_block(lane, bid)
        return "break"

    # palette drag
    def _palette_press(self, event, btype):
        self._drag = {"mode": "new", "type": btype, "moved": False}

    def _root_to_canvas(self, x_root, y_root):
        cx = self.canvas.canvasx(x_root - self.canvas.winfo_rootx())
        cy = self.canvas.canvasy(y_root - self.canvas.winfo_rooty())
        inside = 0 <= x_root - self.canvas.winfo_rootx() <= self.canvas.winfo_width() and \
            0 <= y_root - self.canvas.winfo_rooty() <= self.canvas.winfo_height()
        return cx, cy, inside

    def _palette_motion(self, event):
        d = self._drag
        if not d or d.get("mode") != "new":
            return
        d["moved"] = True
        cx, cy, inside = self._root_to_canvas(event.x_root, event.y_root)
        if not inside:
            self._clear_drag_feedback()
            return
        self._show_drag_feedback(cx, cy, self.slot_at(cx, cy), BLOCK_LABELS.get(d["type"], ""))

    def _palette_release(self, event):
        d = self._drag
        self._drag = None
        self._clear_drag_feedback()
        if not d or d.get("mode") != "new":
            return
        cx, cy, inside = self._root_to_canvas(event.x_root, event.y_root)
        slot = self.slot_at(cx, cy) if inside else None
        if slot:
            self.add_block_at(slot[0], slot[1], d["type"])
        elif d.get("moved"):
            self.status_var.set("Thả không hợp lệ: hãy thả khối lọc vào làn, sau khối Chuẩn hóa")


def open_flow_designer(parent, initial_id: str = "send_MONTH", **kwargs) -> FlowDesigner:
    return FlowDesigner(parent, initial_id=initial_id, **kwargs)
