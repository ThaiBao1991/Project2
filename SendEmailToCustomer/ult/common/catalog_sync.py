"""Xuất Excel để sửa nhanh & Nạp cập nhật thông minh (upsert theo khóa) cho Danh mục Data / Email KH.

Quy tắc upsert:
- Khóa Data  = SS + Mã hàng + MSKH ; Khóa Email = Tên KH + CategoryEmail.
- Trùng khóa -> cập nhật các ô thay đổi; khóa mới -> thêm cuối; dòng không có trong file -> GIỮ NGUYÊN (không tự xóa).
- Cột không có trong file -> giữ giá trị cũ; cột có trong file -> lấy giá trị trong file (kể cả để trống).
- Lỗi: dòng thiếu khóa, khóa bị trùng trong chính file nạp (dòng xuất hiện sau bị báo lỗi).
- Luôn sao lưu file cũ vào DATASETC/backup/{tên}_{YYYYmmdd_HHMMSS}.csv (giữ 10 bản gần nhất) trước khi ghi.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime
from pathlib import Path
import re
import shutil
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import openpyxl
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd

from ult.common.io_utils import (
    DATA_CATALOG_COLUMNS,
    EMAIL_CATALOG_COLUMNS,
    MONTHLY_CATALOG_COLUMNS,
    build_email_json_dict,
    canonicalize_gui_dl_columns,
    clean_text,
    format_max_mb,
    get_excel_sheet_names,
    normalize_col_name,
    normalize_customer_key,
    normalize_data_catalog_df,
    normalize_email_addresses,
    normalize_email_catalog_df,
    read_csv_with_fallback,
    read_tabular_file,
    save_json_safe,
    split_multi_tokens,
    split_recipient_customers,
)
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
    populate_treeview,
)

logger = get_logger(__name__)

CATALOG_KEYS = {
    "data": ["SS", "Mã hàng", "MSKH"],
    "email": ["Tên KH", "CategoryEmail"],
    "monthly": ["Mã hàng", "Khách hàng"],
}
# Phần khóa bắt buộc phải có giá trị (danh mục thật có dòng hợp lệ với MSKH trống, vd: RS446VA75723A)
CATALOG_REQUIRED_KEYS = {
    "data": ["SS", "Mã hàng"],
    "email": ["Tên KH", "CategoryEmail"],
    "monthly": ["Mã hàng", "Khách hàng"],
}
CATALOG_COLUMNS = {
    "data": list(DATA_CATALOG_COLUMNS),
    "email": list(EMAIL_CATALOG_COLUMNS),
    "monthly": list(MONTHLY_CATALOG_COLUMNS),
}
CATALOG_TITLES = {
    "data": "Danh mục Data gửi mail",
    "email": "Danh mục Email khách hàng",
    "monthly": "Danh mục Monthly Data",
}
CATALOG_SHEETS = {
    "data": "Data",
    "email": "Email KH",
    "monthly": "FILE GOC",
}
CATALOG_FILE_PARTS = {
    "data": ("data.csv",),
    "email": ("Email", "email.csv"),
    "monthly": ("dataMontlydata", "dataMontly.csv"),
}
CATALOG_MULTILINE = {
    "data": {"Yêu cầu đặc biệt khi gửi dữ liệu"},
    "email": {"MÃ HÀNG", "Mã số KH", "Địa chỉ gửi mail", "Nội dung gửi mail"},
    "monthly": set(),
}
BACKUP_KEEP = 10
EMPTY_MARK = "(trống)"


# ---------------------------------------------------------------------------
# Đường dẫn, đọc / ghi danh mục & sao lưu
# ---------------------------------------------------------------------------
def _ds_dir(datasetc_dir: str | Path | None = None) -> Path:
    return Path(datasetc_dir) if datasetc_dir else get_datasetc_dir()


def get_catalog_path(kind: str, datasetc_dir: str | Path | None = None) -> Path:
    return _ds_dir(datasetc_dir).joinpath(*CATALOG_FILE_PARTS[kind])


def get_backup_dir(datasetc_dir: str | Path | None = None) -> Path:
    return _ds_dir(datasetc_dir) / "backup"


def load_catalog(kind: str, datasetc_dir: str | Path | None = None) -> pd.DataFrame:
    path = get_catalog_path(kind, datasetc_dir)
    cols = CATALOG_COLUMNS[kind]
    if not path.is_file():
        return pd.DataFrame(columns=cols)
    df = read_csv_with_fallback(path, dtype=str, keep_default_na=False)
    if kind == "data":
        df = canonicalize_gui_dl_columns(df)
    return df.reindex(columns=cols, fill_value="").fillna("")


def backup_catalog_file(
    path: str | Path,
    backup_dir: str | Path | None = None,
    keep: int = BACKUP_KEEP,
) -> Path | None:
    """Sao lưu file danh mục -> backup/{tên}_{YYYYmmdd_HHMMSS}.csv và chỉ giữ `keep` bản mới nhất."""
    src = Path(path)
    if not src.is_file():
        return None
    bdir = Path(backup_dir) if backup_dir else src.parent / "backup"
    if backup_dir is None and src.parent.name.lower() in ("email", "datamontlydata"):
        bdir = src.parent.parent / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    target = bdir / f"{src.stem}_{stamp}{src.suffix}"
    n = 1
    while target.exists():
        target = bdir / f"{src.stem}_{stamp}_{n}{src.suffix}"
        n += 1
    shutil.copy2(str(src), str(target))

    pattern = re.compile(rf"^{re.escape(src.stem)}_\d{{8}}_\d{{6}}(_\d+)?{re.escape(src.suffix)}$", re.IGNORECASE)
    backups = sorted(
        (p for p in bdir.iterdir() if p.is_file() and pattern.match(p.name)),
        key=lambda p: (p.stat().st_mtime, p.name),
    )
    for old in backups[:-keep] if keep > 0 else []:
        try:
            old.unlink()
        except OSError as exc:
            logger.warning("Không thể xóa bản sao lưu cũ %s: %s", old, exc)
    return target


def normalize_monthly_catalog_df(raw_df: pd.DataFrame | None) -> pd.DataFrame:
    """Chuẩn hóa Danh mục Monthly Data (Chủng loại, Mã hàng, Khách hàng viết hoa, khử trùng theo khóa)."""
    cols = CATALOG_COLUMNS["monthly"]
    if raw_df is None or (raw_df.empty and len(raw_df.columns) == 0):
        return pd.DataFrame(columns=cols)
    work = _rename_to_canonical("monthly", raw_df.copy())
    work = work.reindex(columns=cols, fill_value="").fillna("")
    for col in cols:
        work[col] = work[col].map(lambda v: clean_text(v).upper())
    work = work[(work["Mã hàng"] != "") | (work["Khách hàng"] != "")]
    work = work.drop_duplicates(subset=CATALOG_KEYS["monthly"], keep="last")
    return work.reset_index(drop=True)


def save_catalog(
    kind: str,
    df: pd.DataFrame,
    datasetc_dir: str | Path | None = None,
    backup: bool = True,
) -> tuple[pd.DataFrame, Path | None]:
    """Chuẩn hóa + (sao lưu) + ghi danh mục. Email: tái tạo email.json."""
    path = get_catalog_path(kind, datasetc_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = backup_catalog_file(path, backup_dir=get_backup_dir(datasetc_dir)) if backup else None
    if kind == "data":
        out = normalize_data_catalog_df(df)
        out.to_csv(path, index=False, encoding="utf-8-sig")
    elif kind == "monthly":
        out = normalize_monthly_catalog_df(df)
        out.to_csv(path, index=False, encoding="utf-8-sig")
    else:
        data_path = get_catalog_path("data", datasetc_dir)
        ref = read_csv_with_fallback(data_path, dtype=str, keep_default_na=False) if data_path.is_file() else None
        out, _fixes = normalize_email_catalog_df(df, data_df=ref)
        out.to_csv(path, index=False, encoding="utf-8-sig")
        save_json_safe(path.parent / "email.json", build_email_json_dict(out), indent=2)
    return out, backup_path


# ---------------------------------------------------------------------------
# Chuẩn hóa ô & khóa
# ---------------------------------------------------------------------------
def _norm_noi_nhan(raw_val) -> str:
    val = clean_text(raw_val)
    if not val or val == "-":
        return val
    parts = split_recipient_customers(val)
    return " & ".join(parts) if parts else val.upper()


def normalize_cell(kind: str, col: str, val) -> str:
    """Chuẩn hóa 1 ô theo đúng quy tắc của normalize_data/email/monthly_catalog_df (không bỏ dòng)."""
    if kind == "monthly":
        return clean_text(val).upper()
    if kind == "data":
        if col == "Yêu cầu đặc biệt khi gửi dữ liệu":
            return clean_text(val, preserve_newlines=True)
        if col in ("SS", "Mã hàng", "MSKH", "Đối tượng gửi dữ liệu", "Nguồn dữ liệu"):
            return clean_text(val).upper()
        if col == "Nơi nhận dữ liệu":
            return _norm_noi_nhan(val)
        if col == "DUNG LƯỢNG 1 LẦN GỬI":
            return format_max_mb(val, default_val="")
        return clean_text(val)
    # email
    if col == "MÃ HÀNG":
        return " & ".join(t.upper() for t in split_multi_tokens(val))
    if col == "Tên KH":
        return normalize_customer_key(val)
    if col == "CategoryEmail":
        cat = clean_text(val) or "1"
        if re.fullmatch(r"\d+\.0+", cat):
            cat = cat.split(".", 1)[0]
        return cat
    if col == "Mã số KH":
        return "\n".join(t.upper() for t in split_multi_tokens(val))
    if col == "Địa chỉ gửi mail":
        return normalize_email_addresses(val)
    if col == "Nội dung gửi mail":
        return clean_text(val, preserve_newlines=True)
    if col == "Max MB":
        return format_max_mb(val, default_val="")
    return clean_text(val)


def normalize_rows(kind: str, df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Chuẩn hóa từng ô (giữ nguyên số dòng & thứ tự)."""
    if df is None:
        return pd.DataFrame(columns=columns)
    work = df.copy()
    if kind == "data":
        work = canonicalize_gui_dl_columns(work)
    work = work.reindex(columns=columns, fill_value="").reset_index(drop=True)
    for col in columns:
        work[col] = work[col].map(lambda v, c=col: normalize_cell(kind, c, v))
    return work


def make_key(kind: str, row: dict) -> tuple:
    return tuple(normalize_cell(kind, c, row.get(c, "")).upper() for c in CATALOG_KEYS[kind])


def find_duplicate_key_index(
    df: pd.DataFrame | None,
    kind: str,
    candidate_row: dict,
    exclude_index: int | None = None,
) -> tuple[int | None, str]:
    """
    Kiểm tra xem `candidate_row` có trùng khóa chính với dòng nào trong `df` (trừ `exclude_index`) không.
    Trả về (chỉ_số_trùng_hoặc_None, mô_tả_khóa).
    """
    if df is None or df.empty:
        return None, ""
    req_cols = CATALOG_REQUIRED_KEYS[kind]
    if not all(normalize_cell(kind, c, candidate_row.get(c, "")) for c in req_cols):
        return None, ""
    cand_key = make_key(kind, candidate_row)
    key_cols = CATALOG_KEYS[kind]
    key_desc = " | ".join(f"{c}: {v or EMPTY_MARK}" for c, v in zip(key_cols, cand_key))
    for idx, row in df.iterrows():
        if exclude_index is not None and idx == exclude_index:
            continue
        if make_key(kind, row.to_dict()) == cand_key:
            return int(idx), key_desc
    return None, key_desc


def list_catalog_backups(kind: str, datasetc_dir: str | Path | None = None) -> list[Path]:
    """Liệt kê các bản sao lưu của `kind` trong DATASETC/backup/ theo thứ tự mới nhất trước."""
    bdir = get_backup_dir(datasetc_dir)
    if not bdir.is_dir():
        return []
    src = get_catalog_path(kind, datasetc_dir)
    pattern = re.compile(rf"^{re.escape(src.stem)}_\d{{8}}_\d{{6}}(_\d+)?{re.escape(src.suffix)}$", re.IGNORECASE)
    backups = [p for p in bdir.iterdir() if p.is_file() and pattern.match(p.name)]
    return sorted(backups, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)


def display_value(val: str) -> str:
    txt = str(val or "")
    return txt.replace("\r\n", "\n").replace("\n", " ⏎ ")


# ---------------------------------------------------------------------------
# Tính khác biệt & áp dụng upsert
# ---------------------------------------------------------------------------
@dataclass
class CatalogDiff:
    kind: str
    key_cols: list[str]
    columns: list[str]
    present_cols: list[str]
    updated: list[dict] = field(default_factory=list)
    added: list[dict] = field(default_factory=list)
    unchanged: int = 0
    unchanged_rows: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    source_label: str = ""

    def summary(self) -> str:
        return (
            f"{len(self.updated):,} cập nhật / {len(self.added):,} thêm mới / "
            f"{self.unchanged:,} không đổi / {len(self.errors):,} lỗi"
        )

    @property
    def has_changes(self) -> bool:
        return bool(self.updated or self.added)


def resolve_present_columns(kind: str, columns) -> list[str]:
    """Ánh xạ tên cột file -> cột chuẩn của app (không phân biệt hoa thường/khoảng trắng)."""
    targets = {normalize_col_name(c).lower(): c for c in CATALOG_COLUMNS[kind]}
    present = []
    for col in columns:
        name = str(col)
        if kind == "data":
            name = canonicalize_gui_dl_columns(pd.DataFrame(columns=[name])).columns[0]
        tgt = targets.get(normalize_col_name(name).lower())
        if tgt and tgt not in present:
            present.append(tgt)
    return present


def _rename_to_canonical(kind: str, df: pd.DataFrame) -> pd.DataFrame:
    targets = {normalize_col_name(c).lower(): c for c in CATALOG_COLUMNS[kind]}
    work = canonicalize_gui_dl_columns(df.copy()) if kind == "data" else df.copy()
    rename = {}
    for col in work.columns:
        tgt = targets.get(normalize_col_name(col).lower())
        if tgt and tgt not in rename.values():
            rename[col] = tgt
    return work.rename(columns=rename)


def compute_catalog_diff(
    old_df: pd.DataFrame,
    new_df: pd.DataFrame,
    kind: str,
    present_cols: list[str] | None = None,
    row_offset: int = 2,
    source_label: str = "",
) -> CatalogDiff:
    """So sánh danh mục hiện tại với dữ liệu nạp vào theo khóa (upsert, không xóa)."""
    columns = CATALOG_COLUMNS[kind]
    key_cols = CATALOG_KEYS[kind]
    new_work = _rename_to_canonical(kind, new_df if new_df is not None else pd.DataFrame())
    if present_cols is None:
        present = [c for c in columns if c in new_work.columns]
    else:
        present = [c for c in columns if c in set(present_cols) and c in new_work.columns]
    missing_keys = [k for k in key_cols if k not in present]
    if missing_keys:
        raise ValueError(f"File nạp thiếu cột khóa: {', '.join(missing_keys)}")

    diff = CatalogDiff(kind=kind, key_cols=list(key_cols), columns=list(columns), present_cols=present,
                       source_label=source_label)
    old_norm = normalize_rows(kind, old_df, columns)
    required_keys = CATALOG_REQUIRED_KEYS[kind]
    old_idx: dict[tuple, int] = {}
    for i, rec in enumerate(old_norm.to_dict("records")):
        k = tuple(str(rec[c]).upper() for c in key_cols)
        if all(rec[c] for c in required_keys) and k not in old_idx:
            old_idx[k] = i
    old_records = old_norm.to_dict("records")

    new_norm = normalize_rows(kind, new_work[present], present)
    seen: dict[tuple, int] = {}
    for pos, rec in enumerate(new_norm.to_dict("records")):
        row_no = pos + row_offset
        if not any(str(v).strip() for v in rec.values()):
            continue
        k = tuple(str(rec[c]).upper() for c in key_cols)
        key_text = " | ".join(rec[c] for c in key_cols)
        if not all(rec[c] for c in required_keys):
            empty_keys = [c for c in required_keys if not rec[c]]
            diff.errors.append({"row_no": row_no, "key": k, "row": rec,
                                "reason": f"Thiếu khóa: {', '.join(empty_keys)} để trống"})
            continue
        if k in seen:
            diff.errors.append({"row_no": row_no, "key": k, "row": rec,
                                "reason": f"Trùng khóa ({key_text}) với dòng {seen[k]} trong file"})
            continue
        seen[k] = row_no
        if k in old_idx:
            i = old_idx[k]
            old_rec = old_records[i]
            changes = {
                c: (old_rec[c], rec[c])
                for c in present
                if c not in key_cols and str(old_rec[c]) != str(rec[c])
            }
            if changes:
                merged = dict(old_rec)
                merged.update({c: rec[c] for c in present})
                diff.updated.append({"row_no": row_no, "key": k, "old_index": i, "changes": changes,
                                     "old_row": old_rec, "row": merged})
            else:
                diff.unchanged += 1
                diff.unchanged_rows.append(old_rec)
        else:
            full = {c: rec.get(c, "") for c in columns}
            diff.added.append({"row_no": row_no, "key": k, "row": full})
    return diff


def apply_catalog_upsert(old_df: pd.DataFrame, diff: CatalogDiff, selected: set | None = None) -> pd.DataFrame:
    """Trả về DataFrame mới: giữ thứ tự dòng cũ, cập nhật ô đã chọn, nối dòng mới vào cuối."""
    result = normalize_rows(diff.kind, old_df, diff.columns)
    for j, upd in enumerate(diff.updated):
        if selected is not None and ("u", j) not in selected:
            continue
        for col, (_old, new) in upd["changes"].items():
            result.at[upd["old_index"], col] = new
    add_rows = [a["row"] for j, a in enumerate(diff.added) if selected is None or ("a", j) in selected]
    if add_rows:
        result = pd.concat([result, pd.DataFrame(add_rows, columns=diff.columns)], ignore_index=True)
    return result.reset_index(drop=True)


def apply_and_save(
    kind: str,
    old_df: pd.DataFrame,
    diff: CatalogDiff,
    selected: set | None = None,
    datasetc_dir: str | Path | None = None,
) -> tuple[pd.DataFrame, Path | None]:
    new_df = apply_catalog_upsert(old_df, diff, selected)
    return save_catalog(kind, new_df, datasetc_dir=datasetc_dir, backup=True)


# ---------------------------------------------------------------------------
# Xuất Excel để sửa & đọc lại file sửa
# ---------------------------------------------------------------------------
def export_catalog_xlsx(df: pd.DataFrame, kind: str, output_path: str | Path) -> Path:
    """Xuất danh mục ra .xlsx: cột khóa tô xám + ghi chú, định dạng Text '@', đóng băng tiêu đề, AutoFilter."""
    columns = CATALOG_COLUMNS[kind]
    key_cols = set(CATALOG_KEYS[kind])
    multi = CATALOG_MULTILINE[kind]
    work = (df if df is not None else pd.DataFrame(columns=columns)).reindex(columns=columns, fill_value="")
    work = work.fillna("")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = CATALOG_SHEETS[kind]

    hdr_fill = PatternFill("solid", fgColor="1E293B")
    key_hdr_fill = PatternFill("solid", fgColor="6B7280")
    key_fill = PatternFill("solid", fgColor="E5E7EB")
    hdr_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Segoe UI", size=10, color="0F172A")
    key_font = Font(name="Segoe UI", size=10, color="374151", bold=True)
    side = Side(border_style="thin", color="CBD5E1")
    border = Border(left=side, right=side, top=side, bottom=side)
    wrap_top = Alignment(vertical="top", wrap_text=True)
    center_top = Alignment(vertical="top", horizontal="center")

    for c_idx, col in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=c_idx, value=col)
        is_key = col in key_cols
        cell.fill = key_hdr_fill if is_key else hdr_fill
        cell.font = hdr_font
        cell.border = border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if is_key:
            cell.comment = Comment("Không sửa cột khóa (dùng để nhận diện dòng)", "MonthlyDataApp")
    ws.row_dimensions[1].height = 32

    widths = {col: max(12, len(col) + 4) for col in columns}
    for r_idx, row in enumerate(work.itertuples(index=False, name=None), start=2):
        for c_idx, col in enumerate(columns, start=1):
            val = clean_text(row[c_idx - 1], preserve_newlines=col in multi)
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.number_format = "@"
            cell.border = border
            if col in key_cols:
                cell.fill = key_fill
                cell.font = key_font
                cell.alignment = center_top
            else:
                cell.font = body_font
                cell.alignment = wrap_top if col in multi else Alignment(vertical="top")
            longest = max((len(seg) for seg in val.split("\n")), default=0)
            if longest + 2 > widths[col]:
                widths[col] = longest + 2

    last_data_row = len(work) + 1
    # Định dạng sẵn kiểu Text cho 30 dòng trống phía dưới để nhập mã mới không mất số 0 đầu
    for r_idx in range(last_data_row + 1, last_data_row + 31):
        for c_idx in range(1, len(columns) + 1):
            ws.cell(row=r_idx, column=c_idx).number_format = "@"

    for c_idx, col in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(c_idx)].width = min(max(widths[col], 12), 60)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(last_data_row, 2)}"

    guide = wb.create_sheet("Hướng dẫn")
    key_txt = " + ".join(CATALOG_KEYS[kind])
    guide_rows = [
        ("Mục", "Hướng dẫn"),
        ("Mục đích", f"Sửa nhanh {CATALOG_TITLES[kind]} rồi nạp lại bằng nút '🔄 Nạp cập nhật từ Excel'."),
        ("Cột khóa (xám)", f"{key_txt} — KHÔNG sửa, dùng để nhận diện dòng cần cập nhật."),
        ("Sửa dòng", "Sửa trực tiếp các ô ở cột trắng. Ô để trống sẽ ghi đè thành trống khi nạp lại."),
        ("Thêm dòng mới", "Nhập dòng mới ở cuối bảng với khóa chưa tồn tại → sẽ được THÊM MỚI."),
        ("Xóa dòng", "Xóa dòng trong file KHÔNG xóa dữ liệu trong app (an toàn). Xóa trong app nếu cần."),
        ("Bớt cột", "Có thể xóa hẳn cột không cần sửa: cột không có trong file sẽ giữ nguyên giá trị cũ."),
        ("Xem trước", "Trước khi ghi, app hiện màn hình Cập nhật / Thêm mới / Không đổi / Lỗi để bạn bỏ chọn."),
        ("Sao lưu", "App tự sao lưu file cũ vào DATASETC/backup/ (giữ 10 bản gần nhất)."),
        ("Định dạng", "Mọi ô ở dạng Text (@) để giữ nguyên số 0 ở đầu mã (vd: 012345)."),
    ]
    for r_idx, (a, b) in enumerate(guide_rows, start=1):
        ca = guide.cell(row=r_idx, column=1, value=a)
        cb = guide.cell(row=r_idx, column=2, value=b)
        for cell in (ca, cb):
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.font = hdr_font if r_idx == 1 else body_font
            if r_idx == 1:
                cell.fill = hdr_fill
    guide.column_dimensions["A"].width = 22
    guide.column_dimensions["B"].width = 100

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    return out


def export_catalog_csv(df: pd.DataFrame, kind: str, output_path: str | Path) -> Path:
    """Xuất danh mục ra .csv chuẩn UTF-8-BOM (mở trực tiếp bằng Excel, giữ nguyên số 0 đầu & tiếng Việt)."""
    columns = CATALOG_COLUMNS[kind]
    multi = CATALOG_MULTILINE[kind]
    work = (df if df is not None else pd.DataFrame(columns=columns)).reindex(columns=columns, fill_value="").copy()
    for col in columns:
        work[col] = work[col].map(lambda v, c=col: clean_text(v, preserve_newlines=c in multi))
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    work.to_csv(out, index=False, encoding="utf-8-sig")
    return out


def read_catalog_update_file(path: str | Path, kind: str) -> dict:
    """
    Đọc file sửa (.xlsx/.xls/.csv...). Trả về dict:
    {"ok": bool, "df": DataFrame, "present_cols": [...], "row_offset": int, "missing_keys": [...], "sheet": str}
    ok=False khi file không có đủ cột khóa theo đúng tên cột của app (cần mở Hộp thoại nạp trực quan).
    """
    from ult.common.excel_studio import build_headers_from_row, detect_best_header_row

    p = Path(path)
    ext = p.suffix.lower()
    sheet = 0
    sheet_name = ""
    if ext in (".xlsx", ".xlsm", ".xls", ".xlsb"):
        sheets = get_excel_sheet_names(p)
        wanted = CATALOG_SHEETS[kind].lower()
        chosen = next((s for s in sheets if s.strip().lower() == wanted), None)
        if chosen is None:
            chosen = next((s for s in sheets if s.strip().lower() != "hướng dẫn"), sheets[0] if sheets else 0)
        sheet = chosen
        sheet_name = str(chosen)
    raw = read_tabular_file(p, sheet_name=sheet, header=None)
    columns = CATALOG_COLUMNS[kind]
    if raw is None or raw.empty:
        return {"ok": False, "df": pd.DataFrame(), "present_cols": [], "row_offset": 2,
                "missing_keys": list(CATALOG_KEYS[kind]), "sheet": sheet_name}
    hdr = detect_best_header_row(raw, columns)
    headers = build_headers_from_row(raw, hdr)
    body = raw.iloc[hdr + 1:].reset_index(drop=True)
    body.columns = headers[: body.shape[1]] + [f"_extra{i}" for i in range(max(0, body.shape[1] - len(headers)))]
    work = _rename_to_canonical(kind, body)
    present = [c for c in columns if c in work.columns]
    missing_keys = [k for k in CATALOG_KEYS[kind] if k not in present]
    df = work[present].copy() if present else pd.DataFrame()
    return {"ok": not missing_keys, "df": df, "present_cols": present, "row_offset": hdr + 2,
            "missing_keys": missing_keys, "sheet": sheet_name}


# ---------------------------------------------------------------------------
# Giao diện: chọn phạm vi xuất, xuất file, khôi phục sao lưu & xem trước thay đổi
# ---------------------------------------------------------------------------
def _ask_export_scope(parent, n_all: int, n_filtered: int, n_selected: int = 0) -> str | None:
    result = {"value": None}
    win = tk.Toplevel(parent)
    win.title("Phạm vi xuất dữ liệu")
    win.configure(bg=BG_COLOR)
    win.resizable(False, False)
    card = create_card_frame(win, padx=20, pady=16)
    card.pack(fill="both", expand=True, padx=12, pady=12)
    tk.Label(card, text="Bạn muốn xuất những dòng nào ra Excel (.xlsx) / CSV (.csv) để sửa?",
             font=(FONT_FAMILY, 11, "bold"), bg=CARD_BG, fg=TEXT_PRIMARY).pack(anchor="w", pady=(0, 10))

    def _pick(v):
        result["value"] = v
        win.destroy()

    if n_selected > 0:
        create_modern_button(card, f"🎯 Chỉ xuất các dòng đang chọn ({n_selected:,} dòng)",
                             lambda: _pick("selected"), variant="success", pady=8).pack(fill="x", pady=4)
    if n_filtered != n_all:
        create_modern_button(card, f"🔍 Chỉ các dòng đang lọc / tìm kiếm ({n_filtered:,} dòng)",
                             lambda: _pick("filtered"), variant="teal", pady=8).pack(fill="x", pady=4)
    create_modern_button(card, f"📋 Toàn bộ danh mục ({n_all:,} dòng)", lambda: _pick("all"),
                         variant="primary", pady=8).pack(fill="x", pady=4)
    create_modern_button(card, "Hủy", win.destroy, variant="neutral", pady=6).pack(fill="x", pady=(10, 0))
    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_cancel=win.destroy)
    win.wait_window()
    return result["value"]


def _save_exported_catalog_dialog(parent, kind: str, target_df: pd.DataFrame):
    if target_df is None or target_df.empty:
        messagebox.showwarning("Không có dữ liệu", "Không có dòng nào để xuất!", parent=parent)
        return None
    base_map = {
        "data": "Sua_Danh_Muc_Data",
        "email": "Sua_Danh_Muc_Email_KH",
        "monthly": "Sua_Danh_Muc_Monthly",
    }
    base = base_map.get(kind, f"Sua_Danh_Muc_{kind}")
    out_path = filedialog.asksaveasfilename(
        title=f"Xuất {CATALOG_TITLES[kind]} ra Excel (.xlsx) hoặc CSV (.csv) để sửa",
        defaultextension=".xlsx",
        initialfile=f"{base}_{datetime.datetime.now():%Y%m%d_%H%M}.xlsx",
        filetypes=[
            ("Excel Workbook (.xlsx - Khuyên dùng, giữ số 0 đầu)", "*.xlsx"),
            ("CSV UTF-8 mở bằng Excel (.csv / datacsv)", "*.csv"),
        ],
        parent=parent,
    )
    if not out_path:
        return None
    try:
        if str(out_path).lower().endswith(".csv"):
            saved = export_catalog_csv(target_df, kind, out_path)
        else:
            saved = export_catalog_xlsx(target_df, kind, out_path)
    except Exception as exc:
        logger.exception("Export catalog %s failed: %s", kind, exc)
        messagebox.showerror("Lỗi xuất dữ liệu", f"Không thể xuất file:\n{exc}", parent=parent)
        return None
    messagebox.showinfo(
        "Đã xuất dữ liệu để sửa",
        f"Đã xuất {len(target_df):,} dòng ra:\n{saved}\n\n"
        "Sửa hoặc thêm dòng mới xong, bấm '🔄 Nạp cập nhật (Upsert)' để xem trước thay đổi và cập nhật.\n"
        f"(Không sửa các cột khóa nhận diện dòng: {' + '.join(CATALOG_KEYS[kind])})",
        parent=parent,
    )
    return saved


def export_catalog_for_editing(
    parent,
    kind: str,
    df_all: pd.DataFrame,
    df_filtered: pd.DataFrame | None = None,
    df_selected: pd.DataFrame | None = None,
):
    """Hỏi phạm vi (đang chọn / đang lọc / toàn bộ) rồi xuất .xlsx hoặc .csv (UTF-8-BOM) để sửa nhanh."""
    n_all = len(df_all) if df_all is not None else 0
    n_filt = len(df_filtered) if df_filtered is not None else n_all
    n_sel = len(df_selected) if df_selected is not None else 0

    target_df = df_all
    if n_sel > 0 or (df_filtered is not None and n_filt != n_all):
        scope = _ask_export_scope(parent, n_all, n_filt, n_selected=n_sel)
        if scope is None:
            return None
        if scope == "selected":
            target_df = df_selected
        elif scope == "filtered":
            target_df = df_filtered
        else:
            target_df = df_all
    return _save_exported_catalog_dialog(parent, kind, target_df)


def export_selected_catalog_rows(parent, kind: str, df_selected: pd.DataFrame | None):
    """Xuất thẳng các dòng đang tích / chọn ra .xlsx hoặc .csv (dùng từ Menu chuột phải)."""
    if df_selected is None or df_selected.empty:
        messagebox.showwarning(
            "Chưa chọn dòng",
            "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng trên bảng để xuất nhanh!",
            parent=parent,
        )
        return None
    return _save_exported_catalog_dialog(parent, kind, df_selected)


def open_restore_backup_dialog(
    parent,
    kind: str,
    on_restored=None,
    datasetc_dir: str | Path | None = None,
):
    """Mở hộp thoại chọn & xem trước các bản sao lưu trong DATASETC/backup/ để khôi phục 1-click."""
    backups = list_catalog_backups(kind, datasetc_dir=datasetc_dir)
    if not backups:
        messagebox.showinfo(
            "Chưa có bản sao lưu",
            f"Hiện chưa có bản sao lưu nào của {CATALOG_TITLES[kind]} trong thư mục DATASETC/backup/.\n"
            "(Hệ thống sẽ tự động tạo bản sao lưu mỗi khi bạn Xóa dòng hoặc Nạp cập nhật).",
            parent=parent,
        )
        return None

    win = tk.Toplevel(parent)
    win.title(f"Khôi phục bản sao lưu — {CATALOG_TITLES[kind]}")
    win.geometry("1040x620")
    win.minsize(820, 460)
    win.configure(bg=BG_COLOR)

    head = create_card_frame(win, padx=14, pady=10)
    head.pack(fill="x", padx=12, pady=(12, 6))
    tk.Label(
        head,
        text=f"↩ Khôi phục bản sao lưu — {CATALOG_TITLES[kind]} ({len(backups)} bản gần nhất)",
        font=(FONT_FAMILY, 12, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        head,
        text="Chọn 1 thời điểm sao lưu bên dưới để xem trước dữ liệu. Khi khôi phục, trạng thái hiện tại cũng được "
             "tự động sao lưu trước nên hoàn toàn an toàn.",
        font=(FONT_FAMILY, 9),
        bg=CARD_BG,
        fg=TEXT_MUTED,
        anchor="w",
    ).pack(fill="x", pady=(2, 0))

    list_card = create_card_frame(win, padx=8, pady=8)
    list_card.pack(fill="x", padx=12, pady=(0, 6))

    b_cols = ("Thời điểm sao lưu", "Tên tệp", "Số dòng", "Dung lượng")
    b_tree = ttk.Treeview(list_card, columns=b_cols, show="headings", selectmode="browse", height=6)
    b_widths = {"Thời điểm sao lưu": 180, "Tên tệp": 320, "Số dòng": 110, "Dung lượng": 120}
    for c in b_cols:
        b_tree.heading(c, text=c)
        b_tree.column(c, width=b_widths[c], anchor="center" if c != "Tên tệp" else "w")
    b_sb = ttk.Scrollbar(list_card, orient="vertical", command=b_tree.yview)
    b_tree.configure(yscrollcommand=b_sb.set)
    b_tree.pack(side=tk.LEFT, fill="x", expand=True)
    b_sb.pack(side=tk.RIGHT, fill="y")

    preview_card = create_card_frame(win, padx=8, pady=8)
    preview_card.pack(fill="both", expand=True, padx=12, pady=(0, 6))

    bottom = tk.Frame(win, bg=BG_COLOR)
    bottom.pack(side=tk.BOTTOM, fill="x", padx=12, pady=(4, 12), before=preview_card)

    preview_lbl_var = tk.StringVar(value="Xem trước dữ liệu bản sao lưu:")
    tk.Label(
        preview_card,
        textvariable=preview_lbl_var,
        font=(FONT_FAMILY, 10, "bold"),
        bg=CARD_BG,
        fg=TEXT_PRIMARY,
        anchor="w",
    ).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

    cat_cols = CATALOG_COLUMNS[kind]
    p_tree = ttk.Treeview(preview_card, columns=cat_cols, show="headings", height=8)
    for c in cat_cols:
        p_tree.heading(c, text=c)
        p_tree.column(c, width=150, anchor="w")
    p_sy = ttk.Scrollbar(preview_card, orient="vertical", command=p_tree.yview)
    p_sx = ttk.Scrollbar(preview_card, orient="horizontal", command=p_tree.xview)
    p_tree.configure(yscrollcommand=p_sy.set, xscrollcommand=p_sx.set)
    p_tree.grid(row=1, column=0, sticky="nsew")
    p_sy.grid(row=1, column=1, sticky="ns")
    p_sx.grid(row=2, column=0, sticky="ew")
    preview_card.rowconfigure(1, weight=1)
    preview_card.columnconfigure(0, weight=1)

    cached_dfs: dict[int, pd.DataFrame] = {}

    def _read_backup_df(idx: int) -> pd.DataFrame:
        if idx not in cached_dfs:
            raw = read_csv_with_fallback(backups[idx], dtype=str, keep_default_na=False)
            if kind == "data":
                raw = canonicalize_gui_dl_columns(raw)
            cached_dfs[idx] = raw.reindex(columns=cat_cols, fill_value="").fillna("")
        return cached_dfs[idx]

    for i, bp in enumerate(backups):
        mtime = datetime.datetime.fromtimestamp(bp.stat().st_mtime).strftime("%d/%m/%Y %H:%M:%S")
        kb = f"{bp.stat().st_size / 1024:.1f} KB"
        try:
            n_rows = f"{len(_read_backup_df(i)):,} dòng"
        except Exception:
            n_rows = "Lỗi đọc"
        b_tree.insert("", "end", iid=str(i), values=(mtime, bp.name, n_rows, kb))

    def _on_select_backup(_evt=None):
        sel = b_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        bp = backups[idx]
        try:
            bdf = _read_backup_df(idx)
            preview_lbl_var.set(f"Xem trước {min(30, len(bdf)):,} / {len(bdf):,} dòng của bản: {bp.name}")
            populate_treeview(p_tree, bdf.head(30), columns=cat_cols)
        except Exception as exc:
            preview_lbl_var.set(f"Không thể đọc bản sao lưu {bp.name}: {exc}")

    b_tree.bind("<<TreeviewSelect>>", _on_select_backup)
    if backups:
        b_tree.selection_set("0")
        b_tree.focus("0")
        _on_select_backup()

    def _do_restore():
        sel = b_tree.selection()
        if not sel:
            messagebox.showwarning("Chưa chọn bản sao lưu", "Vui lòng chọn 1 bản sao lưu để khôi phục!", parent=win)
            return
        idx = int(sel[0])
        bp = backups[idx]
        try:
            bdf = _read_backup_df(idx)
        except Exception as exc:
            messagebox.showerror("Lỗi đọc bản sao lưu", f"Không thể đọc {bp.name}:\n{exc}", parent=win)
            return
        if not messagebox.askyesno(
            "Xác nhận khôi phục",
            f"Sao lưu trạng thái hiện tại rồi khôi phục {CATALOG_TITLES[kind]} về bản:\n"
            f"• {bp.name} ({len(bdf):,} dòng)?",
            parent=win,
        ):
            return
        try:
            saved_df, prev_backup = save_catalog(kind, bdf, datasetc_dir=datasetc_dir, backup=True)
        except Exception as exc:
            logger.exception("Restore backup %s failed: %s", bp, exc)
            messagebox.showerror("Lỗi khôi phục", f"Không thể ghi danh mục:\n{exc}", parent=win)
            return
        if callable(on_restored):
            on_restored(saved_df)
        extra = "\n• Đã đồng bộ lại email.json." if kind == "email" else ""
        messagebox.showinfo(
            "Khôi phục thành công",
            f"Đã khôi phục {len(saved_df):,} dòng từ {bp.name}!{extra}\n"
            f"Trạng thái trước khi khôi phục đã được lưu tại:\n{prev_backup}",
            parent=win,
        )
        if win.winfo_exists():
            win.destroy()

    create_modern_button(bottom, "Đóng", win.destroy, variant="neutral", padx=18, pady=7).pack(
        side=tk.RIGHT, padx=(8, 0)
    )
    create_modern_button(
        bottom,
        "↩ Khôi phục bản sao lưu đã chọn",
        _do_restore,
        variant="success",
        padx=18,
        pady=7,
    ).pack(side=tk.RIGHT)

    make_modal(win, parent)
    center_window(win, parent)
    bind_dialog_keys(win, on_cancel=win.destroy)
    return win


def open_diff_preview_dialog(parent, diff: CatalogDiff, on_apply, title: str | None = None, on_close=None):
    """
    Màn hình xem trước thay đổi: 4 tab Cập nhật / Thêm mới / Không đổi / Lỗi.
    on_apply(selected_set) với selected_set gồm ("u", i) và ("a", j). on_close(applied: bool) khi đóng.
    """
    win = tk.Toplevel(parent)
    win.title(title or f"Xem trước thay đổi — {CATALOG_TITLES[diff.kind]}")
    win.geometry("1220x660")
    win.minsize(900, 480)
    win.configure(bg=BG_COLOR)

    selected: set = {("u", i) for i in range(len(diff.updated))} | {("a", j) for j in range(len(diff.added))}
    status = {"applied": False}

    head = create_card_frame(win, padx=14, pady=10)
    head.pack(fill="x", padx=12, pady=(12, 6))
    tk.Label(head, text=f"{CATALOG_TITLES[diff.kind]}: {diff.summary()}", font=(FONT_FAMILY, 12, "bold"),
             bg=CARD_BG, fg=TEXT_PRIMARY, anchor="w").pack(fill="x")
    absent = [c for c in diff.columns if c not in diff.present_cols]
    sub = (
        f"Khóa: {' + '.join(diff.key_cols)}  •  Không tự xóa dòng thiếu trong file  •  "
        + (f"Cột không có trong file (giữ nguyên): {', '.join(absent)}" if absent else "File có đủ mọi cột")
    )
    if diff.source_label:
        sub = f"Nguồn: {diff.source_label}\n" + sub
    tk.Label(head, text=sub, font=(FONT_FAMILY, 9), bg=CARD_BG, fg=TEXT_MUTED, anchor="w",
             justify="left").pack(fill="x", pady=(2, 0))

    nb = ttk.Notebook(win)
    nb.pack(fill="both", expand=True, padx=12, pady=4)

    def _make_tree(tab, cols, widths=None):
        frame = tk.Frame(tab, bg=CARD_BG)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="extended", height=10)
        for c in cols:
            tree.heading(c, text=c)
            w = (widths or {}).get(c, 150)
            tree.column(c, width=w, anchor="w", stretch=False)
        sy = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        sx = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        tree.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        tree.tag_configure("changed", background="#fef9c3", foreground="#713f12")
        tree.tag_configure("added", background="#ecfdf5", foreground="#166534")
        tree.tag_configure("error", background="#fef2f2", foreground="#991b1b")
        tree.tag_configure("off", background="#f1f5f9", foreground="#94a3b8")
        tree.tag_configure("plain", background="#ffffff", foreground=TEXT_PRIMARY)
        return tree

    sel_cols = ["Chọn", "Dòng"] + diff.columns
    upd_cols = ["Chọn", "Dòng"] + diff.key_cols + ["Các ô thay đổi (cũ → mới)"] + [
        c for c in diff.columns if c not in diff.key_cols
    ]
    widths = {"Chọn": 52, "Dòng": 60}
    for c in diff.key_cols:
        widths[c] = 130

    tab_upd = tk.Frame(nb, bg=CARD_BG)
    tab_add = tk.Frame(nb, bg=CARD_BG)
    tab_same = tk.Frame(nb, bg=CARD_BG)
    tab_err = tk.Frame(nb, bg=CARD_BG)
    nb.add(tab_upd, text=f"  Cập nhật ({len(diff.updated):,})  ")
    nb.add(tab_add, text=f"  Thêm mới ({len(diff.added):,})  ")
    nb.add(tab_same, text=f"  Không đổi ({diff.unchanged:,})  ")
    nb.add(tab_err, text=f"  Lỗi ({len(diff.errors):,})  ")

    tree_upd = _make_tree(tab_upd, upd_cols, {**widths, "Các ô thay đổi (cũ → mới)": 420,
                                             **{c: 230 for c in diff.columns if c not in diff.key_cols}})
    detail_var = tk.StringVar(value="Chọn 1 dòng để xem chi tiết ô thay đổi (cũ → mới). Nhấp cột 'Chọn' hoặc phím Space để bỏ/chọn dòng.")
    tk.Label(tab_upd, textvariable=detail_var, font=(FONT_FAMILY, 9), bg="#fffbeb", fg="#713f12", anchor="w",
             justify="left", wraplength=1150).pack(fill="x", pady=(4, 0))
    tree_add = _make_tree(tab_add, sel_cols, widths)
    tree_same = _make_tree(tab_same, diff.columns, widths)
    tree_err = _make_tree(tab_err, ["Dòng", "Lý do"] + diff.key_cols, {"Dòng": 60, "Lý do": 380, **widths})

    def _upd_values(j, upd):
        mark = "☑" if ("u", j) in selected else "☐"
        vals = [mark, upd["row_no"]] + [display_value(upd["old_row"].get(c, "")) for c in diff.key_cols]
        vals.append("; ".join(
            f"{c}: {display_value(o) or EMPTY_MARK} → {display_value(n) or EMPTY_MARK}" for c, (o, n) in upd["changes"].items()
        ))
        for c in diff.columns:
            if c in diff.key_cols:
                continue
            if c in upd["changes"]:
                old, new = upd["changes"][c]
                vals.append(f"✎ {display_value(old) or EMPTY_MARK} → {display_value(new) or EMPTY_MARK}")
            else:
                vals.append(display_value(upd["old_row"].get(c, "")))
        return vals

    def _add_values(j, add):
        mark = "☑" if ("a", j) in selected else "☐"
        return [mark, add["row_no"]] + [display_value(add["row"].get(c, "")) for c in diff.columns]

    for j, upd in enumerate(diff.updated):
        tree_upd.insert("", "end", iid=f"u{j}", values=_upd_values(j, upd), tags=("changed",))
    for j, add in enumerate(diff.added):
        tree_add.insert("", "end", iid=f"a{j}", values=_add_values(j, add), tags=("added",))
    for j, rec in enumerate(diff.unchanged_rows):
        tree_same.insert("", "end", iid=f"s{j}", values=[display_value(rec.get(c, "")) for c in diff.columns],
                         tags=("plain",))
    for j, err in enumerate(diff.errors):
        tree_err.insert("", "end", iid=f"e{j}",
                        values=[err["row_no"], err["reason"]] + [display_value(err["row"].get(c, "")) for c in diff.key_cols],
                        tags=("error",))

    apply_btn_ref = {}

    def _refresh_apply_label():
        n_u = sum(1 for s in selected if s[0] == "u")
        n_a = sum(1 for s in selected if s[0] == "a")
        btn = apply_btn_ref.get("btn")
        if btn is not None and btn.winfo_exists():
            btn.configure(text=f"✓ Sao lưu & Áp dụng ({n_u:,} cập nhật, {n_a:,} thêm mới)")

    def _toggle(item_ids):
        for iid in item_ids:
            kind_c, idx = iid[0], int(iid[1:])
            key = (kind_c, idx)
            if key in selected:
                selected.discard(key)
            else:
                selected.add(key)
            if kind_c == "u":
                tree_upd.item(iid, values=_upd_values(idx, diff.updated[idx]),
                              tags=("changed",) if key in selected else ("off",))
            elif kind_c == "a":
                tree_add.item(iid, values=_add_values(idx, diff.added[idx]),
                              tags=("added",) if key in selected else ("off",))
        _refresh_apply_label()

    def _on_click(event, tree):
        if tree.identify_region(event.x, event.y) == "cell" and tree.identify_column(event.x) == "#1":
            iid = tree.identify_row(event.y)
            if iid:
                _toggle([iid])
                return "break"
        return None

    for t in (tree_upd, tree_add):
        t.bind("<Button-1>", lambda e, tr=t: _on_click(e, tr), add="+")
        t.bind("<space>", lambda _e, tr=t: (_toggle(list(tr.selection())), "break")[1])

    def _on_upd_select(_evt=None):
        sel = tree_upd.selection()
        if not sel:
            return
        idx = int(sel[0][1:])
        upd = diff.updated[idx]
        lines = [f"Khóa: {' | '.join(upd['row'][c] for c in diff.key_cols)} (dòng {upd['row_no']} trong file)"]
        for c, (old, new) in upd["changes"].items():
            lines.append(f"• {c}: {display_value(old) or EMPTY_MARK}  →  {display_value(new) or EMPTY_MARK}")
        detail_var.set("\n".join(lines))

    tree_upd.bind("<<TreeviewSelect>>", _on_upd_select)

    def _set_all(flag: bool):
        selected.clear()
        if flag:
            selected.update({("u", i) for i in range(len(diff.updated))})
            selected.update({("a", j) for j in range(len(diff.added))})
        for j, upd in enumerate(diff.updated):
            tree_upd.item(f"u{j}", values=_upd_values(j, upd), tags=("changed",) if flag else ("off",))
        for j, add in enumerate(diff.added):
            tree_add.item(f"a{j}", values=_add_values(j, add), tags=("added",) if flag else ("off",))
        _refresh_apply_label()

    def _close():
        try:
            if win.winfo_exists():
                win.destroy()
        finally:
            if callable(on_close):
                on_close(status["applied"])

    def do_apply(confirm: bool = True):
        if not selected:
            if confirm:
                messagebox.showinfo("Không có thay đổi", "Không có dòng nào được chọn để áp dụng.", parent=win)
            return False
        n_u = sum(1 for s in selected if s[0] == "u")
        n_a = sum(1 for s in selected if s[0] == "a")
        if confirm and not messagebox.askyesno(
            "Xác nhận áp dụng",
            f"Sao lưu file hiện tại rồi ghi {n_u:,} dòng cập nhật và {n_a:,} dòng thêm mới?\n"
            "(Các dòng không có trong file vẫn được giữ nguyên.)",
            parent=win,
        ):
            return False
        try:
            on_apply(set(selected))
        except Exception as exc:
            logger.exception("Apply catalog diff failed: %s", exc)
            messagebox.showerror("Lỗi ghi danh mục", f"Không thể ghi danh mục:\n{exc}", parent=win)
            return False
        status["applied"] = True
        _close()
        return True

    bottom = tk.Frame(win, bg=BG_COLOR)
    bottom.pack(side=tk.BOTTOM, fill="x", padx=12, pady=(6, 12), before=nb)
    create_modern_button(bottom, "Chọn tất cả", lambda: _set_all(True), variant="subtle", padx=12, pady=6).pack(
        side=tk.LEFT, padx=(0, 6))
    create_modern_button(bottom, "Bỏ chọn tất cả", lambda: _set_all(False), variant="subtle", padx=12, pady=6).pack(
        side=tk.LEFT, padx=6)
    create_modern_button(bottom, "Hủy", _close, variant="neutral", padx=18, pady=7).pack(side=tk.RIGHT, padx=(8, 0))
    apply_btn = create_modern_button(bottom, "✓ Sao lưu & Áp dụng", lambda: do_apply(True), variant="success",
                                     padx=18, pady=7)
    apply_btn.pack(side=tk.RIGHT)
    apply_btn_ref["btn"] = apply_btn
    if not diff.has_changes:
        apply_btn.configure(state="disabled")
    _refresh_apply_label()

    if not diff.updated:
        nb.select(tab_add if diff.added else (tab_err if diff.errors else tab_same))

    make_modal(win, parent)
    center_window(win, parent)
    win.protocol("WM_DELETE_WINDOW", _close)
    bind_dialog_keys(win, on_cancel=_close)

    win.diff = diff
    win.selected = selected
    win.notebook = nb
    win.trees = {"updated": tree_upd, "added": tree_add, "unchanged": tree_same, "errors": tree_err}
    win.do_apply = do_apply
    win.toggle_items = _toggle
    win.set_all = _set_all
    return win


def show_diff_and_apply(parent, kind: str, diff: CatalogDiff, get_old_df, on_applied=None,
                        datasetc_dir: str | Path | None = None, on_close=None, title: str | None = None):
    """Mở màn hình xem trước; khi Áp dụng -> sao lưu + ghi upsert -> on_applied(new_df)."""

    def _apply(sel):
        new_df, backup_path = apply_and_save(kind, get_old_df(), diff, sel, datasetc_dir=datasetc_dir)
        if callable(on_applied):
            on_applied(new_df)
        n_u = sum(1 for s in sel if s[0] == "u")
        n_a = sum(1 for s in sel if s[0] == "a")
        extra = "\n• Đã tái tạo email.json" if kind == "email" else ""
        messagebox.showinfo(
            "Đã cập nhật danh mục",
            f"Đã ghi {n_u:,} cập nhật và {n_a:,} thêm mới → tổng {len(new_df):,} dòng.{extra}\n"
            f"Bản sao lưu: {backup_path or '(file mới, không có bản cũ)'}",
            parent=parent,
        )

    return open_diff_preview_dialog(parent, diff, _apply, title=title, on_close=on_close)


def handle_visual_import(parent, kind: str, imported_df: pd.DataFrame, mode: str, file_path: str, get_old_df,
                         on_applied=None, datasetc_dir: str | Path | None = None):
    """Xử lý kết quả Hộp thoại nạp trực quan: Merge -> upsert + xem trước; Replace -> sao lưu + thay thế."""
    if mode == "replace":
        new_df, backup_path = save_catalog(kind, imported_df, datasetc_dir=datasetc_dir, backup=True)
        if callable(on_applied):
            on_applied(new_df)
        messagebox.showinfo(
            "Đã thay thế danh mục",
            f"Đã thay thế {CATALOG_TITLES[kind]} bằng {len(new_df):,} dòng từ:\n{file_path}\n"
            f"Bản sao lưu: {backup_path or '(không có)'}",
            parent=parent,
        )
        return None
    present = list(imported_df.attrs.get("mapped_columns") or imported_df.columns)
    try:
        diff = compute_catalog_diff(get_old_df(), imported_df, kind, present_cols=present, row_offset=1,
                                    source_label=str(file_path))
    except ValueError as exc:
        messagebox.showerror("Thiếu cột khóa", f"{exc}\nVui lòng ánh xạ đủ cột khóa {' + '.join(CATALOG_KEYS[kind])}.",
                             parent=parent)
        return None
    return show_diff_and_apply(parent, kind, diff, get_old_df, on_applied, datasetc_dir=datasetc_dir)


def start_catalog_update_import(parent, kind: str, get_old_df, on_applied=None,
                                datasetc_dir: str | Path | None = None, file_path: str | None = None):
    """Nút '🔄 Nạp cập nhật từ Excel': đúng tên cột -> xem trước ngay; khác -> Hộp thoại nạp trực quan."""
    from ult.common.excel_studio import EXCEL_CSV_FILETYPES, open_visual_excel_importer

    fp = file_path or filedialog.askopenfilename(
        title=f"Chọn file Excel đã sửa — {CATALOG_TITLES[kind]}",
        filetypes=EXCEL_CSV_FILETYPES,
        parent=parent,
    )
    if not fp:
        return None
    try:
        info = read_catalog_update_file(fp, kind)
    except Exception as exc:
        logger.exception("Read catalog update file failed: %s", exc)
        messagebox.showerror("Lỗi đọc file", f"Không thể đọc file:\n{exc}", parent=parent)
        return None

    if not info["ok"]:
        messagebox.showinfo(
            "Cần ánh xạ cột",
            f"File chưa có đủ cột khóa đúng tên của app ({', '.join(info['missing_keys'])}).\n"
            "Mở Hộp thoại nạp trực quan để ánh xạ cột, sau đó sẽ hiện màn hình xem trước thay đổi.",
            parent=parent,
        )
        open_visual_excel_importer(
            parent=parent,
            target_columns=CATALOG_COLUMNS[kind],
            title=f"Nạp cập nhật — {CATALOG_TITLES[kind]} (ánh xạ cột)",
            on_import=lambda df, mode, path: handle_visual_import(parent, kind, df, mode, path, get_old_df,
                                                                  on_applied, datasetc_dir),
            default_mode="merge",
            preferred_sheet=CATALOG_SHEETS[kind],
            multiline_columns=CATALOG_MULTILINE[kind],
        )
        return None

    diff = compute_catalog_diff(get_old_df(), info["df"], kind, present_cols=info["present_cols"],
                                row_offset=info["row_offset"], source_label=str(fp))
    return show_diff_and_apply(parent, kind, diff, get_old_df, on_applied, datasetc_dir=datasetc_dir)


def run_master_sync_with_preview(parent, rep: dict, on_finished=None, datasetc_dir: str | Path | None = None):
    """Đồng bộ 1-Click Excel Tổng qua cùng cơ chế xem trước + sao lưu: Data trước, Email sau."""
    results = {"data": False, "email": False}

    def _email_step(_applied_data=False):
        results["data"] = bool(_applied_data)
        try:
            email_old = load_catalog("email", datasetc_dir)
            email_diff = compute_catalog_diff(email_old, rep["email_df"], "email",
                                              present_cols=rep.get("email_present_cols"), row_offset=2,
                                              source_label=f"{rep.get('excel_path', '')} • sheet '{rep.get('email_sheet', '')}'")
        except Exception as exc:
            messagebox.showerror("Lỗi so sánh Email", str(exc), parent=parent)
            if callable(on_finished):
                on_finished(results)
            return

        def _done(applied):
            results["email"] = bool(applied)
            if callable(on_finished):
                on_finished(results)

        show_diff_and_apply(parent, "email", email_diff, lambda: load_catalog("email", datasetc_dir),
                            datasetc_dir=datasetc_dir, on_close=_done,
                            title="Đồng bộ Excel Tổng — Bước 2/2: Danh mục Email KH")

    try:
        data_old = load_catalog("data", datasetc_dir)
        data_diff = compute_catalog_diff(data_old, rep["data_df"], "data",
                                         present_cols=rep.get("data_present_cols"), row_offset=2,
                                         source_label=f"{rep.get('excel_path', '')} • sheet '{rep.get('data_sheet', '')}'")
    except Exception as exc:
        messagebox.showerror("Lỗi so sánh Data", str(exc), parent=parent)
        return None
    return show_diff_and_apply(parent, "data", data_diff, lambda: load_catalog("data", datasetc_dir),
                               datasetc_dir=datasetc_dir, on_close=_email_step,
                               title="Đồng bộ Excel Tổng — Bước 1/2: Danh mục Data")


def sync_master_upsert_all(rep: dict, datasetc_dir: str | Path | None = None) -> dict:
    """Đồng bộ không giao diện: upsert toàn bộ (không xóa) + sao lưu cho Data rồi Email."""
    out = {}
    for kind, df_key, present_key in (("data", "data_df", "data_present_cols"), ("email", "email_df", "email_present_cols")):
        old = load_catalog(kind, datasetc_dir)
        diff = compute_catalog_diff(old, rep[df_key], kind, present_cols=rep.get(present_key))
        new_df, backup = apply_and_save(kind, old, diff, None, datasetc_dir=datasetc_dir)
        out[kind] = {"diff": diff, "rows": len(new_df), "backup": backup}
    return out


__all__ = [
    "CATALOG_COLUMNS",
    "CATALOG_KEYS",
    "CatalogDiff",
    "apply_and_save",
    "apply_catalog_upsert",
    "backup_catalog_file",
    "compute_catalog_diff",
    "export_catalog_csv",
    "export_catalog_for_editing",
    "export_catalog_xlsx",
    "export_selected_catalog_rows",
    "find_duplicate_key_index",
    "get_backup_dir",
    "handle_visual_import",
    "list_catalog_backups",
    "load_catalog",
    "normalize_monthly_catalog_df",
    "open_diff_preview_dialog",
    "open_restore_backup_dialog",
    "read_catalog_update_file",
    "run_master_sync_with_preview",
    "save_catalog",
    "show_diff_and_apply",
    "start_catalog_update_import",
    "sync_master_upsert_all",
]
