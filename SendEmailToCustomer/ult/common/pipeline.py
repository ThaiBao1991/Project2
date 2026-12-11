"""Bộ chạy luồng xử lý (Pipeline Engine) cho lọc dữ liệu nguồn MAP-ERP / KJS.

Một luồng (pipeline) gồm:
- ``lanes``: các làn nguồn (``MAP_ERP``, ``KJS``) — mỗi làn là chuỗi khối nối tiếp:
  ``source`` -> ``column_map`` -> ``normalize`` -> [các khối lọc kéo thả: ``date_filter`` / ``exclude_rule`` / ``keep_rule``]
- ``tail``: các khối xử lý cố định sau khi ghép (``match_catalog`` -> ``copy_compress``/``copy_origin`` -> ...).

Lưu tại ``DATASETC/config/pipelines.json``; thiếu file / thiếu luồng -> tự tạo từ mặc định trong code.
Luồng mặc định tái tạo chính xác hành vi cũ (Lọc ngày TẮT, Loại trừ TẮT; Monthly giữ PRODUCTION_ORDER_NO độ dài > 6).
"""
from __future__ import annotations

import copy
import datetime
from difflib import SequenceMatcher
from pathlib import Path
import re
import uuid

import pandas as pd

from ult.common.io_utils import (
    clean_text,
    load_json_safe,
    normalize_col_name,
    row_matches_period,
    save_json_safe,
)
from ult.common.paths import get_datasetc_dir, get_logger

logger = get_logger(__name__)

PIPELINES_VERSION = 1
PIPELINE_IDS = ("send_MONTH", "send_WEEK", "send_DAY", "monthly")
PIPELINE_TITLES = {
    "send_MONTH": "Gửi Email – Tháng (MONTH)",
    "send_WEEK": "Gửi Email – Tuần (WEEK)",
    "send_DAY": "Gửi Email – Ngày (DAY)",
    "monthly": "Monthly Data",
}
LANE_TITLES = {"MAP_ERP": "Làn MAP-ERP", "KJS": "Làn KJS"}

FILTER_TYPES = frozenset({"date_filter", "exclude_rule", "keep_rule"})
LANE_CORE_SEQUENCE = ("source", "column_map", "normalize")
FIRST_FILTER_INDEX = len(LANE_CORE_SEQUENCE)

BLOCK_LABELS = {
    "source": "Nguồn",
    "column_map": "Ánh xạ cột",
    "normalize": "Chuẩn hóa",
    "date_filter": "Lọc ngày",
    "exclude_rule": "Loại trừ",
    "keep_rule": "Chỉ giữ",
    "match_catalog": "Ghép danh mục Data",
    "copy_compress": "Copy / Nén PDF",
    "copy_origin": "Copy file gốc",
    "edit_excel": "Sửa Excel",
    "zip_split": "Chia ZIP",
    "outlook": "Outlook",
}
BLOCK_CATEGORY = {
    "source": "source",
    "column_map": "process",
    "normalize": "process",
    "date_filter": "filter",
    "exclude_rule": "filter",
    "keep_rule": "filter",
    "match_catalog": "process",
    "copy_compress": "process",
    "copy_origin": "process",
    "edit_excel": "process",
    "zip_split": "process",
    "outlook": "send",
}

OPS = {
    "equals": "bằng",
    "contains": "chứa",
    "not_empty": "không rỗng",
    "empty": "rỗng",
    "startswith": "bắt đầu bằng",
    "len_le": "độ dài ≤",
    "len_gt": "độ dài >",
}
OPS_NEED_TEXT = frozenset({"equals", "contains", "startswith"})
OPS_NEED_INT = frozenset({"len_le", "len_gt"})

# Cột chuẩn của từng làn (tên dùng nội bộ sau khi ánh xạ) và cột bắt buộc theo loại luồng
LANE_FIELDS = {
    ("send", "MAP_ERP"): ["Sales Part No", "End Customer No", "Lot No", "W/d/r No", "Straight No"],
    ("send", "KJS"): ["ITEM", "CUSTOMER", "LOT_NO", "PRODUCTION_ORDER_NO"],
    ("monthly", "KJS"): ["ITEM", "PRODUCTION_ORDER_NO", "LOT_NO", "CUSTOMER", "ACCEPT_QTY"],
}
LANE_REQUIRED = {
    ("send", "MAP_ERP"): ["Sales Part No", "End Customer No", "Lot No"],
    ("send", "KJS"): ["ITEM", "CUSTOMER", "LOT_NO"],
    ("monthly", "KJS"): ["ITEM", "PRODUCTION_ORDER_NO"],
}
LANE_MATCH_KEYS = {
    ("send", "MAP_ERP"): ["Sales Part No", "End Customer No"],
    ("send", "KJS"): ["ITEM", "CUSTOMER"],
    ("monthly", "KJS"): ["ITEM"],
}
# Cột thường gặp trong file mẫu (gợi ý cho combobox + cảnh báo khi cấu hình cột lạ)
KNOWN_SOURCE_COLUMNS = {
    "MAP_ERP": [
        "Invoice No", "C/o No", "Line No", "Del No", "Customer No", "End Customer No", "Order Sales Company",
        "L/e", "Straight No", "Straight Line No", "Site", "Status", "Promised Etd", "Actual Ship Date",
        "Ship Via", "Delivery Terms", "Ordering Region", "Ordering Region Description", "Product Family",
        "Sales Part No", "Lot No", "W/d/r No", "Sales Qty", "Sales Uom", "Qty", "Return Reason Code",
        "Return Reason Description", "S/ I No", "Pj No",
    ],
    "KJS": [
        "ID", "KJS_NO", "FACTORY", "ITEM_CATEGORY", "LINE", "PROD_DATE", "TIME_ZONE", "ITEM", "LOT_NO",
        "PROD_CLASS", "WIND", "CUSTOMER", "APPLICATION_MODEL", "ACCEPT_QTY", "DEFECT_QTY", "PROD_ID",
        "GROUP", "SECTION_GROUP", "PRODUCTION_ORDER_NO", "APPLICATION", "MODEL_GROUP", "WORK_DATE",
        "REINSPECTION_LINE", "NOTE", "DISPOSAL", "SITE", "CREATE_DATE", "UPDATE_DATE",
    ],
}
DEFAULT_DATE_COLUMNS = {"MAP_ERP": "Actual Ship Date", "KJS": "PROD_DATE"}

REMOVED_SAMPLE_LIMIT = 20


class PipelineError(ValueError):
    """Lỗi cấu hình / dữ liệu khi chạy luồng."""


# ---------------------------------------------------------------------------
# Tạo khối & luồng mặc định
# ---------------------------------------------------------------------------
def new_block_id() -> str:
    return "b" + uuid.uuid4().hex[:8]


def make_block(btype: str, **params) -> dict:
    block = {"id": new_block_id(), "type": btype, "enabled": True}
    if btype == "date_filter":
        block.update({"column": "", "date_from": "", "date_to": "", "dayfirst": True, "enabled": False})
    elif btype in ("exclude_rule", "keep_rule"):
        block.update({"column": "", "op": "not_empty", "value": ""})
    block.update(params)
    return block


def is_filter_block(block: dict) -> bool:
    return str(block.get("type", "")) in FILTER_TYPES


def is_locked_block(block: dict) -> bool:
    return not is_filter_block(block)


def pipeline_kind(pipeline_id: str) -> str:
    return "monthly" if str(pipeline_id).startswith("monthly") else "send"


def lane_key(pipeline: dict, lane: str) -> tuple[str, str]:
    return (pipeline.get("kind") or pipeline_kind(pipeline.get("id", "")), lane)


def _default_send_pipeline(period: str) -> dict:
    erp_fields = LANE_FIELDS[("send", "MAP_ERP")]
    kjs_fields = LANE_FIELDS[("send", "KJS")]
    return {
        "id": f"send_{period}",
        "kind": "send",
        "title": PIPELINE_TITLES[f"send_{period}"],
        "lanes": {
            "MAP_ERP": [
                make_block("source", source="MAP_ERP", label="Nguồn MAP-ERP"),
                make_block("column_map", map={c: c for c in erp_fields}),
                make_block("normalize", upper_columns=list(LANE_MATCH_KEYS[("send", "MAP_ERP")])),
                make_block("date_filter", column=DEFAULT_DATE_COLUMNS["MAP_ERP"], enabled=False),
                make_block("exclude_rule", column="Return Reason Code", op="not_empty", value="", enabled=False),
            ],
            "KJS": [
                make_block("source", source="KJS", label="Nguồn KJS"),
                make_block("column_map", map={c: c for c in kjs_fields}),
                make_block("normalize", upper_columns=list(LANE_MATCH_KEYS[("send", "KJS")])),
                make_block("date_filter", column=DEFAULT_DATE_COLUMNS["KJS"], enabled=False),
            ],
        },
        "tail": [
            make_block("match_catalog", by="SS + MSKH"),
            make_block("copy_compress"),
            make_block("zip_split"),
            make_block("outlook"),
        ],
    }


def _default_monthly_pipeline() -> dict:
    fields = LANE_FIELDS[("monthly", "KJS")]
    return {
        "id": "monthly",
        "kind": "monthly",
        "title": PIPELINE_TITLES["monthly"],
        "lanes": {
            "KJS": [
                make_block("source", source="KJS", label="Nguồn KJS"),
                make_block("column_map", map={c: c for c in fields}),
                make_block("normalize", upper_columns=list(LANE_MATCH_KEYS[("monthly", "KJS")])),
                make_block("date_filter", column=DEFAULT_DATE_COLUMNS["KJS"], enabled=False),
                make_block("keep_rule", column="PRODUCTION_ORDER_NO", op="len_gt", value="6", enabled=True),
            ],
        },
        "tail": [
            make_block("match_catalog", by="Mã hàng"),
            make_block("copy_origin"),
            make_block("edit_excel"),
            make_block("zip_split"),
        ],
    }


def default_pipeline(pipeline_id: str) -> dict:
    if pipeline_id == "monthly":
        return _default_monthly_pipeline()
    period = str(pipeline_id).replace("send_", "", 1).upper() or "MONTH"
    if period not in ("MONTH", "WEEK", "DAY"):
        period = "MONTH"
    return _default_send_pipeline(period)


def default_pipelines() -> dict:
    return {pid: default_pipeline(pid) for pid in PIPELINE_IDS}


def pipeline_id_for_period(period: str) -> str:
    p = str(period or "MONTH").upper()
    if p not in ("MONTH", "WEEK", "DAY"):
        p = "MONTH"
    return f"send_{p}"


# ---------------------------------------------------------------------------
# Lưu / đọc pipelines.json
# ---------------------------------------------------------------------------
def get_pipelines_path() -> Path:
    return get_datasetc_dir("config", "pipelines.json")


def _sanitize_pipeline(pid: str, raw) -> dict:
    """Hợp nhất 1 luồng đọc từ file với cấu trúc chuẩn; luồng hỏng -> mặc định."""
    base = default_pipeline(pid)
    if not isinstance(raw, dict):
        return base
    lanes_raw = raw.get("lanes")
    tail_raw = raw.get("tail")
    if not isinstance(lanes_raw, dict) or not isinstance(tail_raw, list):
        return base
    out = {"id": pid, "kind": base["kind"], "title": base["title"], "lanes": {}, "tail": []}
    for lane_name in base["lanes"]:
        blocks = lanes_raw.get(lane_name)
        if not isinstance(blocks, list) or not blocks:
            out["lanes"][lane_name] = base["lanes"][lane_name]
            continue
        clean_blocks = []
        for blk in blocks:
            if isinstance(blk, dict) and blk.get("type") in BLOCK_LABELS:
                b = copy.deepcopy(blk)
                b.setdefault("id", new_block_id())
                b.setdefault("enabled", True)
                clean_blocks.append(b)
        out["lanes"][lane_name] = clean_blocks or base["lanes"][lane_name]
    clean_tail = []
    for blk in tail_raw:
        if isinstance(blk, dict) and blk.get("type") in BLOCK_LABELS:
            b = copy.deepcopy(blk)
            b.setdefault("id", new_block_id())
            b.setdefault("enabled", True)
            clean_tail.append(b)
    out["tail"] = clean_tail or base["tail"]
    return out


def load_pipelines(path: str | Path | None = None) -> dict:
    """Đọc pipelines.json (thiếu file/luồng -> tạo từ mặc định, không ghi đè file)."""
    p = Path(path) if path else get_pipelines_path()
    raw = load_json_safe(p, default={}) if p.is_file() else {}
    raw_pipes = raw.get("pipelines", raw) if isinstance(raw, dict) else {}
    result = {}
    for pid in PIPELINE_IDS:
        result[pid] = _sanitize_pipeline(pid, raw_pipes.get(pid)) if isinstance(raw_pipes, dict) else default_pipeline(pid)
    return result


def save_pipelines(pipelines: dict, path: str | Path | None = None) -> Path:
    p = Path(path) if path else get_pipelines_path()
    payload = {"version": PIPELINES_VERSION, "pipelines": {pid: pipelines[pid] for pid in PIPELINE_IDS if pid in pipelines}}
    save_json_safe(p, payload, indent=2)
    return p


def get_pipeline(pipeline_id: str, path: str | Path | None = None) -> dict:
    pipes = load_pipelines(path)
    return pipes.get(pipeline_id) or default_pipeline(pipeline_id)


# ---------------------------------------------------------------------------
# Tiện ích ngày & so khớp cột
# ---------------------------------------------------------------------------
_DATE_FORMATS_DAYFIRST = (
    "%d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y", "%d-%m-%Y %H:%M:%S", "%d.%m.%Y",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y%m%d",
    "%d/%m/%y", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M",
)
_DATE_FORMATS_MONTHFIRST = (
    "%m/%d/%Y", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m-%d-%Y", "%m.%d.%Y",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y%m%d",
    "%m/%d/%y", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M",
)
_EXCEL_EPOCH = datetime.date(1899, 12, 30)


def parse_date_value(value, dayfirst: bool = True) -> datetime.date | None:
    """Đọc ngày đa định dạng: dd/mm/yyyy, yyyy/mm/dd hh:mm:ss, yyyy-mm-dd, số serial Excel..."""
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, pd.Timestamp):
        return None if pd.isna(value) else value.date()
    text = clean_text(value)
    if not text:
        return None
    # Số serial Excel (vd: 45870 hoặc 45870.0)
    if re.fullmatch(r"\d{5}(\.\d+)?", text):
        try:
            serial = float(text)
            if 20000 <= serial <= 80000:
                return _EXCEL_EPOCH + datetime.timedelta(days=int(serial))
        except ValueError:
            pass
    # Bỏ phần mili-giây
    text_main = re.sub(r"\.\d+$", "", text) if re.search(r"\d:\d{2}:\d{2}\.\d+$", text) else text
    formats = _DATE_FORMATS_DAYFIRST if dayfirst else _DATE_FORMATS_MONTHFIRST
    for fmt in formats:
        try:
            return datetime.datetime.strptime(text_main, fmt).date()
        except ValueError:
            continue
    return None


def parse_ui_date(text: str) -> datetime.date | None:
    """Đọc ngày nhập trên giao diện theo định dạng dd/mm/yyyy (nghiêm ngặt)."""
    t = clean_text(text)
    if not t:
        return None
    try:
        return datetime.datetime.strptime(t, "%d/%m/%Y").date()
    except ValueError:
        return None


def format_ui_date(d: datetime.date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else ""


def _col_similarity(a: str, b: str) -> float:
    na = normalize_col_name(a).lower()
    nb = normalize_col_name(b).lower()
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ca = re.sub(r"[\s_/\-\.]+", "", na)
    cb = re.sub(r"[\s_/\-\.]+", "", nb)
    if ca == cb:
        return 0.98
    return SequenceMatcher(None, ca, cb).ratio()


def find_source_column(columns, wanted: str, threshold: float = 0.9) -> str:
    """Tìm cột trong file khớp với tên mong muốn: chính xác -> không phân biệt hoa thường -> khớp mờ."""
    cols = [str(c) for c in columns]
    if not wanted:
        return ""
    if wanted in cols:
        return wanted
    w_norm = normalize_col_name(wanted).lower()
    for c in cols:
        if normalize_col_name(c).lower() == w_norm:
            return c
    best, best_score = "", 0.0
    for c in cols:
        score = _col_similarity(wanted, c)
        if score > best_score and score >= threshold:
            best, best_score = c, score
    return best


def resolve_column_map(columns, block: dict, kind: str, lane: str) -> tuple[dict, list[str]]:
    """Trả về ({cột_trong_file: cột_chuẩn}, [cột_chuẩn_bắt_buộc_bị_thiếu])."""
    fields = LANE_FIELDS.get((kind, lane), [])
    required = LANE_REQUIRED.get((kind, lane), [])
    cmap = dict(block.get("map") or {})
    rename: dict[str, str] = {}
    missing: list[str] = []
    used: set[str] = set()
    for canon in fields:
        wanted = clean_text(cmap.get(canon, "")) or canon
        src = find_source_column([c for c in columns if c not in used], wanted)
        if not src and wanted != canon:
            src = find_source_column([c for c in columns if c not in used], canon)
        if src:
            used.add(src)
            rename[src] = canon
        elif canon in required:
            missing.append(canon)
    return rename, missing


# ---------------------------------------------------------------------------
# Chạy luồng
# ---------------------------------------------------------------------------
def describe_block(block: dict) -> str:
    """Mô tả ngắn gọn 1 khối (dùng cho nhãn trên Canvas / xem trước)."""
    btype = block.get("type", "")
    label = block.get("label") or BLOCK_LABELS.get(btype, btype)
    if btype == "date_filter":
        col = block.get("column") or "?"
        return f"{label}: {col}"
    if btype in ("exclude_rule", "keep_rule"):
        col = block.get("column") or "?"
        op = block.get("op", "")
        op_lbl = OPS.get(op, op)
        val = block.get("value", "")
        if op in OPS_NEED_TEXT or op in OPS_NEED_INT:
            return f"{label}: {col} {op_lbl} {val}"
        return f"{label}: {col} {op_lbl}"
    return label


def _rule_mask(series: pd.Series, op: str, value: str) -> pd.Series:
    vals = series.map(clean_text)
    v = clean_text(value).upper()
    if op == "equals":
        return vals.str.upper() == v
    if op == "contains":
        return vals.str.upper().str.contains(v, regex=False, na=False)
    if op == "startswith":
        return vals.str.upper().str.startswith(v, na=False)
    if op == "not_empty":
        return vals != ""
    if op == "empty":
        return vals == ""
    if op in OPS_NEED_INT:
        try:
            n = int(float(clean_text(value)))
        except (TypeError, ValueError) as exc:
            raise PipelineError(f"Giá trị độ dài không hợp lệ: '{value}'") from exc
        lengths = vals.str.len()
        return lengths <= n if op == "len_le" else lengths > n
    raise PipelineError(f"Phép so sánh không hỗ trợ: '{op}'")


def _resolve_runtime_column(df: pd.DataFrame, column: str) -> str:
    if not column:
        return ""
    return find_source_column(list(df.columns), column, threshold=0.9)


def _date_range_for_block(block: dict, ctx: dict) -> tuple[datetime.date | None, datetime.date | None]:
    d_from = parse_ui_date(block.get("date_from", "")) or ctx.get("date_from")
    d_to = parse_ui_date(block.get("date_to", "")) or ctx.get("date_to")
    return d_from, d_to


def run_lane(df: pd.DataFrame, steps: list[dict], ctx: dict | None = None) -> tuple[pd.DataFrame, list[dict]]:
    """
    Chạy tuần tự các khối của 1 làn trên DataFrame.
    ctx: {"kind": "send"|"monthly", "lane": "MAP_ERP"|"KJS", "date_from": date, "date_to": date}
    Trả về (df_kết_quả, stats) — stats từng khối: rows_in, rows_out, removed_sample (<=20 dòng), note.
    """
    ctx = dict(ctx or {})
    kind = ctx.get("kind", "send")
    lane = ctx.get("lane", "MAP_ERP")
    work = df.copy() if df is not None else pd.DataFrame()
    work.columns = [normalize_col_name(c) for c in work.columns]
    stats: list[dict] = []

    for block in steps or []:
        btype = block.get("type", "")
        enabled = bool(block.get("enabled", True))
        rows_in = len(work)
        stat = {
            "id": block.get("id", ""),
            "type": btype,
            "label": describe_block(block),
            "enabled": enabled,
            "rows_in": rows_in,
            "rows_out": rows_in,
            "removed": 0,
            "removed_sample": None,
            "note": "",
        }

        if btype == "column_map":
            rename, missing = resolve_column_map(list(work.columns), block, kind, lane)
            if missing:
                raise PipelineError(
                    f"File {lane.replace('_', '-')} thiếu cột bắt buộc: {', '.join(missing)}\n"
                    f"(Các cột hiện có: {', '.join(list(work.columns)[:10])})\n"
                    "Admin có thể chỉnh 'Ánh xạ cột' trong Thiết kế luồng xử lý."
                )
            for src, canon in rename.items():
                if src == canon:
                    continue
                if canon in work.columns:
                    work = work.drop(columns=[canon])
                work = work.rename(columns={src: canon})
            mapped = [f"{c}←{s}" for s, c in rename.items() if s != c]
            stat["note"] = ("Đổi tên: " + ", ".join(mapped)) if mapped else "Khớp đủ cột chuẩn"

        elif btype == "normalize":
            fields = LANE_FIELDS.get((kind, lane), [])
            required = LANE_REQUIRED.get((kind, lane), [])
            upper_cols = list(block.get("upper_columns") or LANE_MATCH_KEYS.get((kind, lane), []))
            for col in dict.fromkeys(list(required) + upper_cols):
                if col in work.columns:
                    work[col] = work[col].map(clean_text)
            for col in upper_cols:
                if col in work.columns:
                    work[col] = work[col].str.upper()
            stat["note"] = "strip + VIẾT HOA: " + ", ".join(upper_cols) if fields else ""

        elif btype in FILTER_TYPES and not enabled:
            stat["note"] = "Đang TẮT (bỏ qua)"

        elif btype == "date_filter":
            col = _resolve_runtime_column(work, block.get("column", ""))
            d_from, d_to = _date_range_for_block(block, ctx)
            if not col:
                raise PipelineError(f"Lọc ngày: không tìm thấy cột ngày '{block.get('column', '')}' trong file {lane}.")
            if d_from is None and d_to is None:
                stat["note"] = "Chưa có khoảng ngày → bỏ qua"
            else:
                dayfirst = bool(block.get("dayfirst", True))
                cache: dict[str, datetime.date | None] = {}

                def _parse(v, _c=cache, _df=dayfirst):
                    key = str(v)
                    if key not in _c:
                        _c[key] = parse_date_value(v, dayfirst=_df)
                    return _c[key]

                parsed = work[col].map(_parse)
                invalid = parsed.isna()
                in_range = ~invalid
                if d_from is not None:
                    in_range &= parsed.map(lambda d: d is not None and d >= d_from)
                if d_to is not None:
                    in_range &= parsed.map(lambda d: d is not None and d <= d_to)
                removed_df = work[~in_range]
                work = work[in_range].copy()
                stat["removed_sample"] = removed_df.head(REMOVED_SAMPLE_LIMIT)
                n_invalid = int(invalid.sum())
                stat["note"] = (
                    f"{format_ui_date(d_from) or '…'} → {format_ui_date(d_to) or '…'} (cột {col})"
                    + (f"; {n_invalid:,} dòng ngày không đọc được" if n_invalid else "")
                )

        elif btype in ("exclude_rule", "keep_rule"):
            col = _resolve_runtime_column(work, block.get("column", ""))
            if not col:
                raise PipelineError(
                    f"{BLOCK_LABELS[btype]}: không tìm thấy cột '{block.get('column', '')}' trong file {lane}."
                )
            mask = _rule_mask(work[col], block.get("op", ""), block.get("value", ""))
            keep_mask = ~mask if btype == "exclude_rule" else mask
            removed_df = work[~keep_mask]
            work = work[keep_mask].copy()
            stat["removed_sample"] = removed_df.head(REMOVED_SAMPLE_LIMIT)

        stat["rows_out"] = len(work)
        stat["removed"] = rows_in - len(work)
        stats.append(stat)

    return work, stats


def _coerce_ctx_date(value):
    """Chấp nhận date / datetime / chuỗi dd/mm/yyyy cho khoảng ngày của luồng."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return parse_ui_date(str(value))


def lane_ctx(pipeline: dict, lane: str, date_from=None, date_to=None) -> dict:
    kind = pipeline.get("kind") or pipeline_kind(pipeline.get("id", ""))
    return {
        "kind": kind,
        "lane": lane,
        "date_from": _coerce_ctx_date(date_from),
        "date_to": _coerce_ctx_date(date_to),
    }


def run_pipeline_lane(pipeline: dict, lane: str, df: pd.DataFrame, date_from=None, date_to=None):
    steps = (pipeline.get("lanes") or {}).get(lane) or []
    return run_lane(df, steps, lane_ctx(pipeline, lane, date_from, date_to))


def check_source_columns(columns, pipeline: dict, lane: str) -> list[str]:
    """Trả về danh sách cột chuẩn bắt buộc bị thiếu theo khối Ánh xạ cột của luồng."""
    kind = pipeline.get("kind") or pipeline_kind(pipeline.get("id", ""))
    blocks = (pipeline.get("lanes") or {}).get(lane) or []
    cmap_block = next((b for b in blocks if b.get("type") == "column_map"), {"map": {}})
    norm_cols = [normalize_col_name(c) for c in columns]
    _, missing = resolve_column_map(norm_cols, cmap_block, kind, lane)
    return missing


def date_filter_status(pipeline: dict) -> tuple[bool, str]:
    """(có khối Lọc ngày đang BẬT không, mô tả cột theo từng làn)."""
    parts = []
    any_on = False
    for lane, blocks in (pipeline.get("lanes") or {}).items():
        for b in blocks:
            if b.get("type") == "date_filter" and b.get("enabled"):
                any_on = True
                parts.append(f"{lane.replace('_', '-')}: {b.get('column', '')}")
    return any_on, ", ".join(parts)


def catalog_match_sets(catalog_df: pd.DataFrame, period: str) -> tuple[set[str], set[str]]:
    """Tập SS / MSKH (VIẾT HOA) của các dòng danh mục thuộc kỳ gửi (dùng cho Chạy thử)."""
    if catalog_df is None or catalog_df.empty:
        return set(), set()
    mask = catalog_df.apply(
        lambda r: row_matches_period(
            doi_tuong=r.get("Đối tượng gửi dữ liệu", ""),
            period=period,
            nguon_dl=r.get("Nguồn dữ liệu", ""),
            yeu_cau=r.get("Yêu cầu đặc biệt khi gửi dữ liệu", ""),
            noi_nhan=r.get("Nơi nhận dữ liệu", ""),
        ),
        axis=1,
    )
    sub = catalog_df[mask]
    ss = {clean_text(v).upper() for v in sub.get("SS", [])} - {""}
    mskh = {clean_text(v).upper() for v in sub.get("MSKH", [])} - {""}
    return ss, mskh


# ---------------------------------------------------------------------------
# Kiểm tra hợp lệ luồng
# ---------------------------------------------------------------------------
def validate_pipeline(pipeline: dict, available_columns: dict | None = None) -> dict:
    """
    Kiểm tra luồng. Trả về {"errors": [...], "warnings": [...]}.
    available_columns: {lane: [cột trong file thật]} (tùy chọn, từ Chạy thử) để bắt điều kiện trỏ tới cột không tồn tại.
    """
    errors: list[str] = []
    warnings: list[str] = []
    pid = pipeline.get("id", "")
    base = default_pipeline(pid) if pid in PIPELINE_IDS else None
    if base is None:
        return {"errors": [f"Mã luồng không hợp lệ: '{pid}'"], "warnings": []}
    kind = base["kind"]
    lanes = pipeline.get("lanes") or {}

    for lane_name in base["lanes"]:
        lane_title = LANE_TITLES.get(lane_name, lane_name)
        blocks = lanes.get(lane_name)
        if not isinstance(blocks, list) or len(blocks) < FIRST_FILTER_INDEX:
            errors.append(f"{lane_title}: thiếu các khối cố định (Nguồn → Ánh xạ cột → Chuẩn hóa).")
            continue
        for pos, expected in enumerate(LANE_CORE_SEQUENCE):
            if blocks[pos].get("type") != expected:
                errors.append(
                    f"{lane_title}: vị trí {pos + 1} phải là khối '{BLOCK_LABELS[expected]}' (đang là "
                    f"'{BLOCK_LABELS.get(blocks[pos].get('type'), blocks[pos].get('type'))}')."
                )
        seen_ids: set[str] = set()
        for pos, blk in enumerate(blocks):
            bid = blk.get("id", "")
            if bid in seen_ids:
                errors.append(f"{lane_title}: trùng mã khối '{bid}'.")
            seen_ids.add(bid)
            if pos >= FIRST_FILTER_INDEX and not is_filter_block(blk):
                errors.append(
                    f"{lane_title}: khối '{BLOCK_LABELS.get(blk.get('type'), blk.get('type'))}' không được đặt "
                    "trong vùng khối lọc."
                )
        cmap_block = blocks[1] if len(blocks) > 1 and blocks[1].get("type") == "column_map" else None
        if cmap_block is not None:
            cmap = cmap_block.get("map") or {}
            for req in LANE_REQUIRED.get((kind, lane_name), []):
                if not clean_text(cmap.get(req, "")):
                    errors.append(f"{lane_title}: Ánh xạ cột chưa chọn cột nguồn cho '{req}'.")

        avail = None
        if available_columns and available_columns.get(lane_name):
            avail = {normalize_col_name(c).lower() for c in available_columns[lane_name]}
            avail |= {c.lower() for c in LANE_FIELDS.get((kind, lane_name), [])}
        known = {c.lower() for c in KNOWN_SOURCE_COLUMNS.get(lane_name, [])}
        known |= {c.lower() for c in LANE_FIELDS.get((kind, lane_name), [])}

        for pos, blk in enumerate(blocks[FIRST_FILTER_INDEX:], start=FIRST_FILTER_INDEX + 1):
            if not is_filter_block(blk):
                continue
            target = errors if blk.get("enabled", True) else warnings
            desc = f"{lane_title} • khối {pos} ({describe_block(blk)})"
            col = clean_text(blk.get("column", ""))
            if not col:
                target.append(f"{desc}: chưa chọn cột.")
            else:
                col_l = normalize_col_name(col).lower()
                if avail is not None and col_l not in avail:
                    target.append(f"{desc}: cột '{col}' không tồn tại trong file nguồn.")
                elif avail is None and col_l not in known:
                    warnings.append(f"{desc}: cột '{col}' không có trong mẫu file chuẩn — kiểm tra lại tên cột.")
            if blk.get("type") == "date_filter":
                df_txt = clean_text(blk.get("date_from", ""))
                dt_txt = clean_text(blk.get("date_to", ""))
                d_from = parse_ui_date(df_txt) if df_txt else None
                d_to = parse_ui_date(dt_txt) if dt_txt else None
                if df_txt and d_from is None:
                    target.append(f"{desc}: 'Từ ngày cố định' sai định dạng dd/mm/yyyy ('{df_txt}').")
                if dt_txt and d_to is None:
                    target.append(f"{desc}: 'Đến ngày cố định' sai định dạng dd/mm/yyyy ('{dt_txt}').")
                if d_from and d_to and d_from > d_to:
                    target.append(f"{desc}: 'Từ ngày' lớn hơn 'Đến ngày'.")
            else:
                op = blk.get("op", "")
                if op not in OPS:
                    target.append(f"{desc}: phép so sánh không hợp lệ '{op}'.")
                elif op in OPS_NEED_TEXT and not clean_text(blk.get("value", "")):
                    target.append(f"{desc}: chưa nhập giá trị so sánh.")
                elif op in OPS_NEED_INT:
                    try:
                        n = int(float(clean_text(blk.get("value", ""))))
                        if n < 0:
                            raise ValueError
                    except (TypeError, ValueError):
                        target.append(f"{desc}: độ dài phải là số nguyên ≥ 0 (đang là '{blk.get('value', '')}').")

    extra_lanes = set(lanes) - set(base["lanes"])
    for ln in sorted(extra_lanes):
        errors.append(f"Làn không hợp lệ cho luồng này: '{ln}'.")

    tail = pipeline.get("tail") or []
    tail_types = [b.get("type") for b in tail]
    base_tail_types = [b.get("type") for b in base["tail"]]
    if tail_types != base_tail_types:
        errors.append(
            "Các khối xử lý sau ghép phải đúng thứ tự cố định: "
            + " → ".join(BLOCK_LABELS[t] for t in base_tail_types)
        )
    return {"errors": errors, "warnings": warnings}
