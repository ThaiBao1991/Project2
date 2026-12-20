from __future__ import annotations

import collections
import datetime
from difflib import SequenceMatcher
import os
from pathlib import Path
import re
import shutil
import tkinter as tk
from tkinter import messagebox
import zipfile

try:
    import pymupdf as fitz
except ImportError:
    import fitz  # PyMuPDF fallback
import pandas as pd
import win32com.client as win32

from ult.common.io_utils import (
    canonicalize_gui_dl_columns,
    clean_path_str,
    clean_text,
    copy_file_writable,
    ensure_writable_file,
    is_skip_pdf_compression_note,
    load_json_safe,
    normalize_col_name,
    normalize_customer_key,
    normalize_email_addresses,
    product_token_matches,
    read_csv_with_fallback,
    read_tabular_file,
    read_txt_with_fallback,
    rmtree_writable,
    row_matches_period,
    save_json_safe,
    split_multi_tokens,
    split_recipient_customers,
    standardize_period,
)
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.pipeline import (
    LANE_TITLES,
    check_source_columns,
    get_pipeline,
    pipeline_id_for_period,
    run_pipeline_lane,
)
from ult.common.ui_utils import (
    TaskProgress,
    apply_column_filters,
    ask_execution_scope_dialog,
    populate_treeview,
    run_background_task,
)

from . import state
from .config import load_config, outlook_mode_label_to_code, save_config

os.environ["PYTHONUTF8"] = "1"

logger = get_logger(__name__)

DISPLAY_COLUMNS = [
    "SS",
    "Mã hàng",
    "MSKH",
    "Đối tượng gửi dữ liệu",
    "Nguồn dữ liệu",
    "Yêu cầu đặc biệt khi gửi dữ liệu",
    "Part Number",
    "Gui_DL",
    "Nơi nhận dữ liệu",
    "DUNG LƯỢNG 1 LẦN GỬI",
    "Status",
]

REQUIRED_ERP_COLS = ("Sales Part No", "End Customer No", "Lot No")
REQUIRED_KJS_COLS = ("ITEM", "CUSTOMER", "LOT_NO")
SOURCE_LANES = ("MAP_ERP", "KJS")
LANE_MATCH_COLUMNS = {"MAP_ERP": ("Sales Part No", "End Customer No", "Lot No"), "KJS": ("ITEM", "CUSTOMER", "LOT_NO")}


def get_zip_dir(period: str | None = None) -> Path:
    """Return period-isolated ZipFile directory DATASETC/ZipFile/{PERIOD}."""
    if period:
        period_code = standardize_period(period)
        zip_dir = get_datasetc_dir("ZipFile", period_code)
    else:
        zip_dir = get_datasetc_dir("ZipFile")
    try:
        zip_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Không thể tạo thư mục ZipFile %s: %s", zip_dir, exc)
    return zip_dir


def get_zip_log_path(period: str) -> Path:
    """Return canonical period-isolated zipfile_{PERIOD}.json path."""
    period_code = standardize_period(period)
    return get_zip_dir(period_code) / f"zipfile_{period_code}.json"


def get_status_csv_path(period: str) -> Path:
    """Return canonical status CSV path data_{month|week|day}.csv with legacy migration fallback."""
    period_code = standardize_period(period)
    customer_time_dir = get_datasetc_dir("DATA_customer_time")
    customer_time_dir.mkdir(parents=True, exist_ok=True)

    canonical_path = customer_time_dir / f"data_{period_code.lower()}.csv"
    legacy_path = customer_time_dir / f"data_{period_code.upper()}.csv"
    if not canonical_path.exists() and legacy_path.exists():
        try:
            shutil.move(str(legacy_path), str(canonical_path))
            logger.info("Migrated legacy status file %s -> %s", legacy_path, canonical_path)
        except OSError as exc:
            logger.warning("Could not migrate %s to %s: %s", legacy_path, canonical_path, exc)
            return legacy_path
    return canonical_path


def _dispatch_outlook_mail(
    subject: str,
    body: str,
    to_email: str,
    attachment_paths=None,
    cc_email: str = "",
    action: str = "save",
):
    """Create and save (Drafts), display, or send an Outlook MailItem."""
    outlook = win32.Dispatch("Outlook.Application")
    mail = outlook.CreateItem(0)
    mail.Subject = subject
    mail.Body = body
    mail.To = normalize_email_addresses(to_email)
    norm_cc = normalize_email_addresses(cc_email)
    if norm_cc:
        mail.CC = norm_cc

    for attachment in attachment_paths or ():
        if not attachment:
            continue
        att_path = Path(attachment)
        if att_path.exists():
            mail.Attachments.Add(str(att_path))

    act = str(action or "save").strip().lower()
    if act == "display":
        mail.Display(False)
    elif act == "send":
        mail.Send()
    else:
        mail.Save()
    return mail


def _replace_email_placeholders(text: str, month_year_str: str, ss_text: str = "") -> str:
    """Replace <Month-Year> and <SS> placeholders case-insensitively without leaving raw tokens."""
    out = re.sub(r"<\s*month\s*-\s*year\s*>", month_year_str, text, flags=re.IGNORECASE)
    if re.search(r"<\s*ss\s*>", out, flags=re.IGNORECASE):
        out = re.sub(r"<\s*ss\s*>", ss_text.strip(), out, flags=re.IGNORECASE)
        if not ss_text.strip():
            out = "\n".join(re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in out.split("\n"))
    return out


def parse_email_subject_and_body(
    raw_content: str,
    month_year_str: str,
    fallback_subject: str = "Motor outgoing inspection record",
    ss_text: str = "",
) -> tuple[str, str]:
    """Extract Subject and Body cleanly even with leading whitespace/newlines, <MONTH-YEAR>, or <SS>."""
    cleaned = clean_text(raw_content, preserve_newlines=True).lstrip()
    if not cleaned:
        subj = f"{fallback_subject} on {month_year_str}"
        body = (
            f"I send you the outgoing data in shipment on {month_year_str}.\n"
            "Please see attached file.\n"
            "If you have any question, please contact to me.\n"
            "Thanks and best regard."
        )
        return subj, body

    if cleaned.lower().startswith("subject:"):
        parts = cleaned.split("\n", 1)
        subject = parts[0][8:].strip()
        body = parts[1].strip() if len(parts) > 1 else ""
        if body.lower().startswith("content:"):
            body = body[8:].lstrip()
    else:
        subject = fallback_subject
        body = cleaned

    subject = _replace_email_placeholders(subject, month_year_str, ss_text=ss_text).strip()
    body = _replace_email_placeholders(body, month_year_str, ss_text=ss_text)
    return subject, body


def compress_pdf(input_path, output_path, quality: int = 65) -> bool:
    """
    Giảm dung lượng file PDF hiệu quả bằng PyMuPDF (subset_fonts + rewrite_images + deflate/garbage=4).
    Chỉ ghi kết quả nén nếu nhỏ hơn bản gốc; ngược lại giữ nguyên file gốc.
    """
    in_p = Path(input_path)
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    same_file = in_p.resolve() == out_p.resolve() if out_p.exists() else False

    try:
        original_size = in_p.stat().st_size
        doc = fitz.open(str(in_p))
        try:
            if hasattr(doc, "subset_fonts"):
                try:
                    doc.subset_fonts()
                except Exception as exc:
                    logger.debug("subset_fonts skipped on %s: %s", in_p, exc)

            if hasattr(doc, "rewrite_images"):
                try:
                    doc.rewrite_images(
                        dpi_threshold=150,
                        dpi_target=110,
                        quality=quality,
                    )
                except Exception as exc:
                    logger.debug("rewrite_images skipped on %s: %s", in_p, exc)

            compressed_bytes = doc.tobytes(
                garbage=4,
                deflate=True,
                deflate_images=True,
                deflate_fonts=True,
                clean=True,
            )
        finally:
            doc.close()

        if 0 < len(compressed_bytes) < original_size:
            ensure_writable_file(out_p)
            out_p.write_bytes(compressed_bytes)
            return True

        if not same_file:
            copy_file_writable(in_p, out_p)
        else:
            ensure_writable_file(out_p)
        return False
    except Exception as exc:
        logger.warning("Lỗi khi nén PDF %s: %s", in_p, exc)
        if not same_file:
            copy_file_writable(in_p, out_p)
        else:
            ensure_writable_file(out_p)
        return False


def similar(a, b) -> float:
    """Tính tỷ lệ giống nhau giữa hai tên cột (bỏ qua khoảng trắng và xuống dòng)."""
    a_clean = normalize_col_name(a).replace(" ", "").lower()
    b_clean = normalize_col_name(b).replace(" ", "").lower()
    if not a_clean or not b_clean:
        return 0.0
    return SequenceMatcher(None, a_clean, b_clean).ratio()


def map_columns(df_columns, required_cols, threshold: float = 0.82) -> dict:
    """Ánh xạ cột dựa trên độ giống tên cột >= threshold."""
    mapping = {}
    for req_col in required_cols:
        best_match = None
        best_score = 0.0
        for col in df_columns:
            score = similar(req_col, col)
            if score > best_score and score >= threshold:
                best_score = score
                best_match = col
        if best_match:
            mapping[best_match] = req_col
    return mapping


def _ensure_text_columns(df: pd.DataFrame, columns) -> pd.DataFrame:
    """Ensure specified columns exist as clean strings without 'nan'."""
    for col in columns:
        if col in df.columns:
            preserve_nl = col == "Yêu cầu đặc biệt khi gửi dữ liệu"
            df[col] = df[col].map(lambda v, p=preserve_nl: clean_text(v, preserve_newlines=p))
    return df


def update_table(df=None):
    """Cập nhật dữ liệu vào Treeview theo cả bộ lọc cột, thanh tìm kiếm nhanh Ctrl+F và cột tích ☑."""
    base_df = state.original_df if state.original_df is not None else df
    if state.tree_ctrl is not None:
        state.tree_ctrl.prune_valid_indices(base_df)
    total_rows = len(base_df) if base_df is not None else 0
    display_df = (
        df
        if df is not None
        else apply_column_filters(base_df, state.filters, query=state.search_query)
    )
    state.data_df = display_df
    populate_treeview(
        state.tree,
        display_df,
        columns=DISPLAY_COLUMNS,
        filters=state.filters,
        use_df_index_iid=True,
        count_var=state.row_count_var,
        total_count=total_rows,
        checkbox_ctrl=state.tree_ctrl,
    )


def initialize_data(period: str) -> pd.DataFrame:
    """Khởi tạo dữ liệu từ data_{period}.csv; nếu file chưa có dữ liệu thì tự nạp từ data.csv."""
    state.filters = {}
    state.search_query = ""
    status_file = get_status_csv_path(period)

    df = None
    if status_file.exists():
        try:
            loaded = read_csv_with_fallback(status_file, dtype=str, keep_default_na=False)
            loaded = canonicalize_gui_dl_columns(loaded)
            loaded = loaded.reindex(columns=DISPLAY_COLUMNS, fill_value="")
            loaded = _ensure_text_columns(loaded, DISPLAY_COLUMNS)
            if not loaded.empty:
                df = loaded
        except Exception as exc:
            logger.exception("Không thể đọc %s: %s", status_file, exc)

    if df is None:
        df = _build_period_dataframe_from_catalog(period)
        try:
            df.to_csv(status_file, index=False, encoding="utf-8-sig")
        except OSError as exc:
            logger.warning("Không thể khởi tạo file trạng thái %s: %s", status_file, exc)

    state.original_df = df.copy()
    state.data_df = df.copy()
    return state.data_df


def _build_period_dataframe_from_catalog(period: str) -> pd.DataFrame:
    """Lọc các dòng thuộc kỳ tương ứng từ DATASETC/data.csv theo quy tắc chuẩn."""
    data_csv_path = get_datasetc_dir("data.csv")
    if not data_csv_path.exists():
        return pd.DataFrame(columns=DISPLAY_COLUMNS)

    base_data = read_csv_with_fallback(data_csv_path, dtype=str, keep_default_na=False)
    if base_data is None or base_data.empty:
        return pd.DataFrame(columns=DISPLAY_COLUMNS)

    base_data = canonicalize_gui_dl_columns(base_data)
    required_cols = [col for col in DISPLAY_COLUMNS if col != "Status"]
    col_mapping = map_columns(base_data.columns, required_cols)
    if col_mapping:
        base_data = base_data.rename(columns=col_mapping)

    for col in required_cols:
        if col not in base_data.columns:
            base_data[col] = ""

    mask = base_data.apply(
        lambda r: row_matches_period(
            doi_tuong=r.get("Đối tượng gửi dữ liệu", ""),
            period=period,
            nguon_dl=r.get("Nguồn dữ liệu", ""),
            yeu_cau=r.get("Yêu cầu đặc biệt khi gửi dữ liệu", ""),
            noi_nhan=r.get("Nơi nhận dữ liệu", ""),
        ),
        axis=1,
    )
    filtered = base_data[mask].copy()
    if filtered.empty:
        return pd.DataFrame(columns=DISPLAY_COLUMNS)

    filtered["Status"] = ""
    filtered = filtered.reindex(columns=DISPLAY_COLUMNS, fill_value="")
    filtered = _ensure_text_columns(filtered, DISPLAY_COLUMNS)
    return filtered.reset_index(drop=True)


def _period_row_identity_key(row_like) -> tuple[str, str, str, str]:
    """Khóa nhận diện duy nhất 1 dòng trong bảng kỳ gửi: (SS, Mã hàng, MSKH, Nơi nhận chuẩn hóa)."""
    recips = " & ".join(split_recipient_customers(row_like.get("Nơi nhận dữ liệu", "")))
    return (
        clean_text(row_like.get("SS", "")).upper(),
        clean_text(row_like.get("Mã hàng", "")).upper(),
        clean_text(row_like.get("MSKH", "")).upper(),
        recips or clean_text(row_like.get("Nơi nhận dữ liệu", "")).upper(),
    )


def update_data(period: str, root=None):
    """
    Đồng bộ lại data_{period}.csv từ data.csv cho kỳ tương ứng theo cơ chế KHÔNG PHÁ HỦY:
    - Giữ nguyên cột Status của các mã đã chạy trước đó trong phiên (khớp SS + Mã hàng + MSKH + Nơi nhận).
    - Cập nhật quy tắc gửi mới nhất từ data.csv, thêm mã mới (Status trống) và gỡ mã không còn thuộc kỳ.
    """
    status_file = get_status_csv_path(period)
    state.filters = {}

    try:
        data_csv_path = get_datasetc_dir("data.csv")
        if not data_csv_path.exists():
            if root is not None:
                messagebox.showerror(
                    "Lỗi",
                    "Không tìm thấy file data.csv! Vui lòng đồng bộ từ Excel Tổng trước.",
                    parent=root,
                )
            empty_df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            state.original_df = empty_df
            update_table(empty_df)
            return empty_df

        prev_df = state.original_df
        if (prev_df is None or prev_df.empty) and status_file.is_file():
            try:
                prev_df = read_csv_with_fallback(status_file, dtype=str, keep_default_na=False)
                prev_df = canonicalize_gui_dl_columns(prev_df).reindex(columns=DISPLAY_COLUMNS, fill_value="")
            except Exception:
                prev_df = None

        existing_status_map: dict[tuple[str, str, str, str], str] = {}
        existing_keys: set[tuple[str, str, str, str]] = set()
        if prev_df is not None and not prev_df.empty:
            for _, old_row in prev_df.iterrows():
                rk = _period_row_identity_key(old_row)
                existing_keys.add(rk)
                st_val = clean_text(old_row.get("Status", ""))
                if st_val and rk not in existing_status_map:
                    existing_status_map[rk] = st_val

        df = _build_period_dataframe_from_catalog(period)
        preserved_count = 0
        new_keys: set[tuple[str, str, str, str]] = set()
        for idx, row in df.iterrows():
            rk = _period_row_identity_key(row)
            new_keys.add(rk)
            old_st = existing_status_map.get(rk, "")
            if old_st:
                df.at[idx, "Status"] = old_st
                preserved_count += 1

        added_count = len(new_keys - existing_keys) if existing_keys else len(new_keys)
        removed_count = len(existing_keys - new_keys) if existing_keys else 0

        df.to_csv(status_file, index=False, encoding="utf-8-sig")
        state.original_df = df.copy()
        if state.tree_ctrl is not None:
            state.tree_ctrl.checked_ids.clear()
        update_table()

        if root is not None:
            period_code = standardize_period(period)
            messagebox.showinfo(
                "Đã đồng bộ danh mục (Giữ nguyên tiến độ)",
                f"Đã đồng bộ {len(df):,} dòng cho kỳ {period_code} từ data.csv!\n"
                f"• Giữ nguyên trạng thái đã xử lý: {preserved_count:,} dòng\n"
                f"• Mã mới thêm vào kỳ: {added_count:,} dòng  |  Gỡ khỏi kỳ: {removed_count:,} dòng",
                parent=root,
            )
        return df
    except OSError as exc:
        logger.exception("Không thể ghi file trạng thái %s: %s", status_file, exc)
        if root is not None:
            messagebox.showwarning(
                "File đang mở",
                f"Không thể ghi đè file {status_file.name}.\n"
                f"Vui lòng đóng file nếu đang mở trong Excel và thử lại.\nChi tiết: {exc}",
                parent=root,
            )
        return None
    except Exception as exc:
        logger.exception("Lỗi khi cập nhật dữ liệu cho kỳ %s: %s", period, exc)
        if root is not None:
            messagebox.showerror("Lỗi", f"Lỗi khi cập nhật dữ liệu: {exc}", parent=root)
        return None


def prepare_source_work_file(
    file_path: str | Path,
    mode: str = "MAP_ERP",
    period: str | None = None,
) -> tuple[int, Path]:
    """
    Đọc file nguồn (.txt/.csv/.xlsx/.xls/.xlsm/.xlsb), kiểm tra cột bắt buộc qua khối 'Ánh xạ cột'
    của luồng xử lý (tự khớp mờ tên cột), lưu ra data_work_{mode}.csv (giữ nguyên số 0 đầu)
    và trả về (số_dòng, đường_dẫn_csv).
    """
    src_path = Path(file_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file nguồn: {src_path}")

    df = read_tabular_file(src_path)
    if df is None or df.empty:
        raise ValueError("File được chọn không có dữ liệu!")

    # Chuẩn hóa tên cột thừa khoảng trắng
    df.columns = [normalize_col_name(c) for c in df.columns]

    pipeline = get_pipeline(pipeline_id_for_period(period or state.period or "MONTH"))
    missing = check_source_columns(list(df.columns), pipeline, mode)
    if missing:
        raise ValueError(
            f"File thiếu các cột bắt buộc của {mode}: {', '.join(missing)}\n"
            f"(Các cột hiện có: {', '.join(list(df.columns)[:8])})\n"
            "Admin có thể chỉnh 'Ánh xạ cột' trong Thiết kế luồng xử lý."
        )

    output_dir = get_datasetc_dir("Data by classification")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"data_work_{mode}.csv"
    df.to_csv(output_file, index=False, encoding="utf-8-sig")

    cfg = load_config()
    cfg_key = "last_map_erp_file" if mode == "MAP_ERP" else "last_kjs_file"
    cfg[cfg_key] = str(src_path)
    save_config(cfg)

    return len(df), output_file


def convert_txt_to_csv(txt_file, mode="MAP_ERP") -> bool:
    """Tương thích hàm cũ: chuyển file TXT/CSV/Excel sang data_work_{mode}.csv."""
    try:
        rows, output_file = prepare_source_work_file(txt_file, mode=mode)
        logger.info("Converted %s -> %s (%d rows)", txt_file, output_file, rows)
        return True
    except Exception as exc:
        logger.exception("Không thể chuyển đổi file %s: %s", txt_file, exc)
        return False


def _cleanup_temp_folders(created_folders: dict):
    """Xóa sạch các thư mục _temp trung gian (kể cả file có cờ Read-Only từ UNC server)."""
    for _, folders in created_folders.items():
        temp_folder = folders.get("temp")
        if temp_folder and Path(temp_folder).exists():
            try:
                rmtree_writable(temp_folder)
            except Exception as exc:
                logger.warning("Lỗi khi xóa thư mục tạm %s: %s", temp_folder, exc)


def lot_entry_matches_month(entry: dict, month_year: str, formatted_date: str | None = None) -> bool:
    """Kiểm tra bản ghi trong json_data_{PERIOD}.json có thuộc đúng kỳ Tháng/Năm hiện tại và còn tồn tại trên đĩa không."""
    fl = clean_text(entry.get("FileLink", ""))
    if not fl or not Path(fl).is_file():
        return False
    rec_my = clean_text(entry.get("MonthYear", ""))
    if rec_my:
        return rec_my == clean_text(month_year)
    if formatted_date:
        return f"Gửi {formatted_date}" in fl
    return True


def _copy_and_compress_lots(
    lot_data: pd.DataFrame,
    lot_col: str,
    wdr_col: str,
    ss: str,
    mahang: str,
    mskh: str,
    recipients: list[str],
    noi_nhan_raw: str,
    part_number: str,
    data_origin_path: str,
    data_temp_path: str,
    selected_year: str,
    formatted_date: str,
    created_folders: dict,
    json_data: dict,
    unique_per_wdr: bool = False,
    skip_pdf_compression: bool = False,
    month_year: str = "",
) -> int:
    """
    Copy & nén PDF (hoặc giữ nguyên nếu skip_pdf_compression=True) cho danh sách khách hàng nhận.
    Hỗ trợ nơi nhận ghép (VD: 'SPO & CANON THAI') bằng cách xuất đồng thời cho từng KH đích.
    """
    if lot_data is None or lot_data.empty or not recipients:
        return 0

    folder_name = ss if not part_number else f"{ss} ({part_number})"
    seen_wdr: set[str] = set()
    seen_tb_tuples: set[tuple[str, str, str]] = set()
    copied_count = 0

    for _, lot_row in lot_data.iterrows():
        lot_no = clean_text(lot_row.get(lot_col, ""))
        wdr_no = clean_text(lot_row.get(wdr_col, ""))
        str_no = clean_text(lot_row.get("Straight No", ""))

        if not lot_no:
            continue

        if unique_per_wdr:
            dedup_key = wdr_no if wdr_no else lot_no
            if dedup_key in seen_wdr:
                continue
        else:
            tb_tuple = (lot_no.upper(), wdr_no.upper(), str_no.upper())
            if tb_tuple in seen_tb_tuples:
                continue
            seen_tb_tuples.add(tb_tuple)

        lot_folder = Path(data_origin_path) / selected_year / ss / lot_no
        if not lot_folder.is_dir():
            continue

        found_for_wdr = False
        for file_path in sorted(lot_folder.iterdir(), key=lambda p: p.name.lower()):
            if not file_path.is_file() or not file_path.name.lower().endswith(".pdf"):
                continue

            file_name_upper = file_path.name.upper()
            if not (
                lot_no.upper() in file_name_upper
                and mahang.upper() in file_name_upper
                and mskh.upper() in file_name_upper
            ):
                continue

            if not wdr_no:
                new_filename = f"{lot_no}-{mahang}-{mskh}.pdf"
            elif str_no:
                new_filename = f"{lot_no}-{mahang}-{mskh}-{wdr_no} ({str_no}).pdf"
            else:
                new_filename = f"{lot_no}-{mahang}-{mskh}-{wdr_no}.pdf"

            # Nén 1 lần vào thư mục tạm của KH đầu tiên, sau đó chép sang các KH ghép còn lại
            primary_recipient = recipients[0]
            for cust in recipients:
                if cust not in created_folders:
                    base_temp = (
                        Path(data_temp_path)
                        / f"Gửi {cust}"
                        / selected_year
                        / f"Gửi {formatted_date}_temp"
                    )
                    base_final = (
                        Path(data_temp_path)
                        / f"Gửi {cust}"
                        / selected_year
                        / f"Gửi {formatted_date}"
                    )
                    base_temp.mkdir(parents=True, exist_ok=True)
                    base_final.mkdir(parents=True, exist_ok=True)
                    created_folders[cust] = {"temp": base_temp, "final": base_final}

            primary_final_dir = created_folders[primary_recipient]["final"] / folder_name
            primary_final_dir.mkdir(parents=True, exist_ok=True)
            primary_final_file = primary_final_dir / new_filename

            try:
                if skip_pdf_compression:
                    copy_file_writable(file_path, primary_final_file)
                else:
                    primary_temp_dir = created_folders[primary_recipient]["temp"] / folder_name
                    primary_temp_dir.mkdir(parents=True, exist_ok=True)
                    temp_file = primary_temp_dir / new_filename
                    copy_file_writable(file_path, temp_file)
                    compress_pdf(str(temp_file), str(primary_final_file))
                    if not primary_final_file.exists():
                        copy_file_writable(temp_file, primary_final_file)

                if primary_final_file.exists():
                    for cust in recipients:
                        cust_final_dir = created_folders[cust]["final"] / folder_name
                        cust_final_dir.mkdir(parents=True, exist_ok=True)
                        cust_final_file = cust_final_dir / new_filename
                        if cust != primary_recipient:
                            copy_file_writable(primary_final_file, cust_final_file)

                        lot_entry = {
                            "Lot No": lot_no,
                            "W/d/r No": wdr_no,
                            "Mã hàng": mahang,
                            "MSKH": mskh,
                            "Recipient": cust,
                            "MonthYear": month_year,
                            "FolderLink": str(cust_final_dir),
                            "FileLink": str(cust_final_file),
                        }
                        rec_key = f"{ss}|{mahang}|{mskh}|{cust}"
                        existing_entries = json_data.setdefault(rec_key, [])
                        if not any(
                            e.get("FileLink") == lot_entry["FileLink"]
                            and e.get("Lot No") == lot_no
                            and e.get("W/d/r No") == wdr_no
                            for e in existing_entries
                        ):
                            existing_entries.append(lot_entry)

                    copied_count += 1
                    found_for_wdr = True
            except Exception as exc:
                logger.warning("Lỗi khi xử lý file %s: %s", file_path, exc)

            if unique_per_wdr and found_for_wdr:
                seen_wdr.add(wdr_no if wdr_no else lot_no)
                break

    return copied_count


def _resolve_row_lot_source(
    nguon_dl: str,
    gui_dl: str,
    ss: str,
    mskh: str,
    erp_df: pd.DataFrame | None,
    kjs_df: pd.DataFrame | None,
) -> tuple[pd.DataFrame | None, str, str, bool, str]:
    """
    Xác định nguồn dữ liệu Lot cho từng dòng.
    Trả về (lot_data, lot_col, wdr_col, unique_per_wdr, missing_source_status).
    """
    nguon_u = clean_text(nguon_dl).upper()
    gui_u = clean_text(gui_dl).upper()
    if not gui_u or gui_u == "-":
        return None, "", "", False, ""

    unique_per_wdr = gui_u.startswith("DD")
    if not (unique_per_wdr or gui_u.startswith("TB")):
        return None, "", "", False, ""

    def _query_erp() -> pd.DataFrame:
        return erp_df[(erp_df["Sales Part No"] == ss) & (erp_df["End Customer No"] == mskh)]

    def _query_kjs() -> pd.DataFrame:
        return kjs_df[(kjs_df["ITEM"] == ss) & (kjs_df["CUSTOMER"] == mskh)]

    if nguon_u.startswith("MAP"):
        if erp_df is None:
            return None, "", "", unique_per_wdr, "Chưa chọn file MAP-ERP"
        return _query_erp(), "Lot No", "W/d/r No", unique_per_wdr, ""

    if nguon_u.startswith("KJS"):
        if kjs_df is None:
            return None, "", "", unique_per_wdr, "Chưa chọn file KJS"
        return _query_kjs(), "LOT_NO", "PRODUCTION_ORDER_NO", unique_per_wdr, ""

    if nguon_u == "GROUP SESSION":
        if erp_df is not None:
            erp_matches = _query_erp()
            if not erp_matches.empty or kjs_df is None:
                return erp_matches, "Lot No", "W/d/r No", unique_per_wdr, ""
        if kjs_df is not None:
            return _query_kjs(), "LOT_NO", "PRODUCTION_ORDER_NO", unique_per_wdr, ""
        return None, "", "", unique_per_wdr, "Chưa chọn file nguồn"

    return None, "", "", False, ""


def catalog_key_sets(current_df: pd.DataFrame) -> tuple[set[str], set[str]]:
    """Tập SS / MSKH của bảng kỳ gửi — chuẩn hóa strip + VIẾT HOA (khớp 2 phía với khối Chuẩn hóa)."""
    if current_df is None or current_df.empty:
        return set(), set()
    work_ss = {clean_text(v).upper() for v in current_df.get("SS", [])} - {""}
    work_mskh = {clean_text(v).upper() for v in current_df.get("MSKH", [])} - {""}
    return work_ss, work_mskh


def filter_send_sources(
    period_code: str,
    use_erp: bool,
    use_kjs: bool,
    work_ss: set[str],
    work_mskh: set[str],
    date_from=None,
    date_to=None,
    input_dir: Path | None = None,
    pipeline: dict | None = None,
    progress: TaskProgress | None = None,
) -> dict:
    """
    Đọc data_work_MAP_ERP.csv / data_work_KJS.csv, chạy luồng xử lý của kỳ (Ánh xạ cột → Chuẩn hóa →
    Lọc ngày / Loại trừ / Chỉ giữ) rồi giữ các dòng khớp SS + MSKH của danh mục.
    Trả về {"MAP_ERP": df|None, "KJS": df|None, "info": {lane: {...}}, "pipeline": pipeline}.
    """
    in_dir = Path(input_dir) if input_dir else get_datasetc_dir("Data by classification")
    pipe = pipeline or get_pipeline(pipeline_id_for_period(period_code))
    out: dict = {"MAP_ERP": None, "KJS": None, "info": {}, "pipeline": pipe}
    for lane, use in (("MAP_ERP", use_erp), ("KJS", use_kjs)):
        src_path = in_dir / f"data_work_{lane}.csv"
        if not use or not src_path.is_file():
            continue
        if progress is not None:
            progress.update(0, 0, f"Đang đọc & lọc dữ liệu nguồn {lane.replace('_', '-')}...")
        raw = read_csv_with_fallback(src_path, dtype=str, keep_default_na=False, low_memory=False)
        raw.columns = [normalize_col_name(c) for c in raw.columns]
        lane_df, stats = run_pipeline_lane(pipe, lane, raw, date_from, date_to)
        ss_col, mskh_col, lot_col = LANE_MATCH_COLUMNS[lane]
        matched = lane_df[lane_df[ss_col].isin(work_ss) & lane_df[mskh_col].isin(work_mskh)].copy()
        out[lane] = matched
        lots = matched[lot_col].map(clean_text) if lot_col in matched.columns else pd.Series(dtype=str)
        out["info"][lane] = {
            "title": LANE_TITLES.get(lane, lane),
            "rows_in": len(raw),
            "rows_after_filters": len(lane_df),
            "matched_rows": len(matched),
            "matched_lots": int(lots[lots != ""].nunique()),
            "stats": stats,
        }
    return out


def compute_send_source_preview(
    period_code: str,
    current_df: pd.DataFrame,
    use_erp: bool,
    use_kjs: bool,
    date_from=None,
    date_to=None,
    input_dir: Path | None = None,
    pipeline: dict | None = None,
) -> dict:
    """Số liệu Xem trước lọc nguồn (không copy / gửi gì)."""
    work_ss, work_mskh = catalog_key_sets(current_df)
    res = filter_send_sources(
        period_code, use_erp, use_kjs, work_ss, work_mskh,
        date_from=date_from, date_to=date_to, input_dir=input_dir, pipeline=pipeline,
    )
    return {"info": res["info"], "pipeline": res["pipeline"], "catalog_rows": len(current_df)}


def _run_confirm_and_copy_worker(
    status_file_path: Path,
    period_code: str,
    month_year: str,
    use_erp: bool,
    use_kjs: bool,
    progress: TaskProgress,
    date_from=None,
    date_to=None,
    selected_indices: list[int] | None = None,
) -> dict:
    """Luồng nền: lọc dữ liệu ERP/KJS theo luồng xử lý, copy và nén PDF theo quy tắc từng khách hàng."""
    input_dir = get_datasetc_dir("Data by classification")
    input_dir.mkdir(parents=True, exist_ok=True)
    json_file = input_dir / f"json_data_{period_code}.json"

    config = load_config()
    data_origin_path = clean_text(config.get("data_origin_path", ""))
    data_temp_path = clean_text(config.get("data_temp_path", ""))
    if not data_origin_path or not data_temp_path:
        raise ValueError("Vui lòng cấu hình 'Thư mục Data gốc' và 'Thư mục Data tạm' trong Config trước!")

    current_df = read_csv_with_fallback(status_file_path, dtype=str, keep_default_na=False)
    current_df = canonicalize_gui_dl_columns(current_df)
    if "Status" not in current_df.columns:
        current_df["Status"] = ""
    current_df = current_df.reindex(columns=DISPLAY_COLUMNS, fill_value="")
    current_df = _ensure_text_columns(current_df, DISPLAY_COLUMNS)

    if current_df.empty:
        raise ValueError("Không có dòng dữ liệu nào trong bảng để xác nhận!")

    if selected_indices is not None:
        sel_set = set(selected_indices)
        target_df = current_df.loc[[i for i in current_df.index if i in sel_set]]
        if target_df.empty:
            raise ValueError("Không tìm thấy dòng hợp lệ nào trong danh sách đã chọn để xử lý!")
    else:
        target_df = current_df

    work_ss, work_mskh = catalog_key_sets(target_df)
    sources = filter_send_sources(
        period_code,
        use_erp,
        use_kjs,
        work_ss,
        work_mskh,
        date_from=date_from,
        date_to=date_to,
        input_dir=input_dir,
        progress=progress,
    )
    filtered_erp = sources["MAP_ERP"]
    filtered_kjs = sources["KJS"]
    if filtered_erp is None and filtered_kjs is None:
        raise ValueError("Chưa có dữ liệu nguồn hợp lệ! Vui lòng chọn ít nhất 1 file (MAP-ERP hoặc KJS).")
    if filtered_erp is not None:
        filtered_erp.to_csv(input_dir / f"data_ERP_{period_code}.csv", index=False, encoding="utf-8-sig")
    if filtered_kjs is not None:
        filtered_kjs.to_csv(input_dir / f"data_KJS_{period_code}.csv", index=False, encoding="utf-8-sig")

    if not month_year:
        month_year = datetime.datetime.now().strftime("%m/%Y")
    selected_date = datetime.datetime.strptime(month_year, "%m/%Y")
    selected_year = selected_date.strftime("%Y")
    formatted_date = selected_date.strftime("%y.%m")

    json_data = load_json_safe(json_file, default={})
    created_folders: dict = {}

    total_rows = len(target_df)
    copied_rows = 0
    empty_rows = 0
    skipped_rows = 0
    total_pdfs = 0

    try:
        for step_idx, (index, row) in enumerate(target_df.iterrows(), start=1):
            progress.raise_if_cancelled()

            current_status = clean_text(row.get("Status", ""))
            if current_status in (
                "Đã xác nhận",
                "Đã copy dữ liệu",
                "Đã gửi dữ liệu",
                "Đã lưu nháp Outlook",
                "Đã mở Outlook",
            ) or current_status.startswith(("Đã lưu nháp ", "Đã mở ", "Đã gửi ")):
                skipped_rows += 1
                continue

            ss = clean_text(row.get("SS", "")).upper()
            mahang = clean_text(row.get("Mã hàng", "")).upper()
            mskh = clean_text(row.get("MSKH", "")).upper()
            gui_dl = clean_text(row.get("Gui_DL", "")).upper()
            nguon_dl = clean_text(row.get("Nguồn dữ liệu", "")).upper()
            yeu_cau = clean_text(row.get("Yêu cầu đặc biệt khi gửi dữ liệu", ""), preserve_newlines=True)
            noi_nhan_raw = clean_text(row.get("Nơi nhận dữ liệu", ""))
            recipients = split_recipient_customers(noi_nhan_raw)
            part_number = clean_text(row.get("Part Number", ""))
            if part_number == "-":
                part_number = ""

            if not ss or not mskh or not recipients:
                skipped_rows += 1
                continue

            progress.update(
                step_idx,
                total_rows,
                f"[{step_idx}/{total_rows}] Đang xử lý {ss} ({noi_nhan_raw})...",
            )

            lot_data, lot_col, wdr_col, unique_per_wdr, missing_status = _resolve_row_lot_source(
                nguon_dl=nguon_dl,
                gui_dl=gui_dl,
                ss=ss,
                mskh=mskh,
                erp_df=filtered_erp,
                kjs_df=filtered_kjs,
            )

            if missing_status:
                current_df.at[index, "Status"] = missing_status
                skipped_rows += 1
                continue

            if lot_data is None:
                skipped_rows += 1
                continue

            if lot_data.empty:
                current_df.at[index, "Status"] = "Không có dữ liệu"
                empty_rows += 1
            else:
                skip_compress = is_skip_pdf_compression_note(yeu_cau)
                copied_files = _copy_and_compress_lots(
                    lot_data=lot_data,
                    lot_col=lot_col,
                    wdr_col=wdr_col,
                    ss=ss,
                    mahang=mahang,
                    mskh=mskh,
                    recipients=recipients,
                    noi_nhan_raw=noi_nhan_raw,
                    part_number=part_number,
                    data_origin_path=data_origin_path,
                    data_temp_path=data_temp_path,
                    selected_year=selected_year,
                    formatted_date=formatted_date,
                    created_folders=created_folders,
                    json_data=json_data,
                    unique_per_wdr=unique_per_wdr,
                    skip_pdf_compression=skip_compress,
                    month_year=month_year,
                )
                has_existing = any(
                    any(
                        lot_entry_matches_month(e, month_year, formatted_date)
                        for e in json_data.get(f"{ss}|{mahang}|{mskh}|{cust}", [])
                    )
                    for cust in recipients
                )
                if copied_files > 0 or has_existing:
                    current_df.at[index, "Status"] = "Đã copy dữ liệu"
                    copied_rows += 1
                    total_pdfs += copied_files
                else:
                    current_df.at[index, "Status"] = "Không có dữ liệu"
                    empty_rows += 1

            if step_idx % 10 == 0:
                current_df.to_csv(status_file_path, index=False, encoding="utf-8-sig")
                save_json_safe(json_file, json_data, indent=2)
    finally:
        current_df.to_csv(status_file_path, index=False, encoding="utf-8-sig")
        save_json_safe(json_file, json_data, indent=2)
        _cleanup_temp_folders(created_folders)

    return {
        "df": current_df,
        "copied_rows": copied_rows,
        "empty_rows": empty_rows,
        "skipped_rows": skipped_rows,
        "total_pdfs": total_pdfs,
    }


def gui_du_lieu(
    file_path,
    period,
    month_year,
    data_df,
    parent=None,
    use_erp: bool = True,
    use_kjs: bool = True,
    date_from=None,
    date_to=None,
    selected_indices: list[int] | None = None,
):
    """Xác nhận dữ liệu, lọc MAP-ERP/KJS theo luồng xử lý, copy và nén PDF trên luồng nền có thanh tiến trình."""
    period_code = standardize_period(period)
    status_path = Path(file_path)

    if data_df is None or data_df.empty:
        if parent is not None:
            messagebox.showwarning("Cảnh báo", "Không có dữ liệu trong bảng để xác nhận!", parent=parent)
        return None

    # Lưu bản hiện tại trước khi worker đọc
    if state.original_df is not None and not state.original_df.empty:
        state.original_df.to_csv(status_path, index=False, encoding="utf-8-sig")

    def _worker(progress: TaskProgress):
        return _run_confirm_and_copy_worker(
            status_file_path=status_path,
            period_code=period_code,
            month_year=month_year,
            use_erp=use_erp,
            use_kjs=use_kjs,
            progress=progress,
            date_from=date_from,
            date_to=date_to,
            selected_indices=selected_indices,
        )

    def _on_done(res, err, cancelled):
        if status_path.exists():
            try:
                reloaded = read_csv_with_fallback(status_path, dtype=str, keep_default_na=False)
                reloaded = _ensure_text_columns(
                    reloaded.reindex(columns=DISPLAY_COLUMNS, fill_value=""),
                    DISPLAY_COLUMNS,
                )
                state.original_df = reloaded
                update_table()
            except Exception as exc:
                logger.warning("Reload status after worker failed: %s", exc)

        if err is not None:
            if parent is not None:
                messagebox.showerror("Lỗi xác nhận dữ liệu", str(err), parent=parent)
            return
        if cancelled:
            if parent is not None:
                messagebox.showinfo(
                    "Đã dừng tác vụ",
                    "Đã dừng tác vụ theo yêu cầu. Tiến độ các dòng đã copy trước đó vẫn được lưu an toàn.",
                    parent=parent,
                )
            return
        if res and parent is not None:
            messagebox.showinfo(
                "Hoàn thành Xác Nhận & Copy Dữ Liệu",
                f"Đã xử lý xong kỳ {period_code} ({month_year}):\n"
                f"• Dòng đã copy PDF: {res['copied_rows']:,} dòng ({res['total_pdfs']:,} file PDF)\n"
                f"• Không có dữ liệu Lot/PDF: {res['empty_rows']:,} dòng\n"
                f"• Bỏ qua / Đã xử lý trước: {res['skipped_rows']:,} dòng",
                parent=parent,
            )

    return run_background_task(
        parent=parent,
        title=f"Đang xác nhận & nén PDF ({period_code})",
        worker_fn=_worker,
        on_done=_on_done,
    )


def _pdf_matches_email_rule(
    pdf_path: Path,
    ss_folder_name: str,
    ma_hang_tokens: list[str],
    mskh_tokens: list[str],
) -> bool:
    """
    Kiểm tra chính xác 1 file PDF trong thư mục {SS (Part Number)} có thuộc cấu hình email (MÃ HÀNG, Mã số KH) không.
    """
    ss_code = ss_folder_name.split(" (", 1)[0].strip().upper()
    pdf_upper = pdf_path.name.upper()

    # Rút trích mahang từ tên file {lot_no}-{mahang}-{mskh}... nếu khớp định dạng
    stem = pdf_path.stem.upper()
    stem_main = stem.split(" (", 1)[0]
    segs = [s.strip() for s in stem_main.split("-") if s.strip()]

    # Kiểm tra MÃ HÀNG
    effective_ma = [t for t in ma_hang_tokens if clean_text(t).upper() != "ALL"]
    if effective_ma:
        ma_ok = False
        for tok in effective_ma:
            if product_token_matches(tok, ss=ss_code):
                ma_ok = True
                break
            if any(product_token_matches(tok, mahang=seg) for seg in segs[1:]):
                ma_ok = True
                break
        if not ma_ok:
            return False

    # Kiểm tra Mã số KH (MSKH)
    if mskh_tokens:
        mskh_ok = False
        for m_tok in mskh_tokens:
            mu = clean_text(m_tok).upper()
            if not mu:
                continue
            if f"-{mu}-" in pdf_upper or pdf_upper.endswith(f"-{mu}.PDF") or mu in segs[2:]:
                mskh_ok = True
                break
        if not mskh_ok:
            return False

    return True


def package_customer_pdfs(
    customer_folder: str | Path,
    pdf_files: list[Path],
    zip_prefix: str,
    max_mb: float,
    zip_dir: str | Path,
) -> tuple[list[str], list[str]]:
    """
    Đóng gói danh sách file PDF của 1 nhóm email vào 1 hoặc nhiều file ZIP <= max_mb:
    - Luôn giữ nguyên cấu trúc thư mục con '{SS (Part Number)}/{filename}.pdf' trong mọi file ZIP.
    - Đánh số sạch liên tục: 1 gói -> '{prefix}.zip'; nhiều gói -> '{prefix}_01.zip', '{prefix}_02.zip'...
    - Trả về (danh_sách_zip_paths, danh_sách_cảnh_báo_file_vượt_dung_lượng).
    """
    cust_root = Path(customer_folder)
    target_dir = Path(zip_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    if not pdf_files:
        return [], []

    safe_max_mb = max_mb if (isinstance(max_mb, (int, float)) and 0 < max_mb <= 1000) else 8.0
    # Chừa biên header ZIP an toàn nhưng không bao giờ âm với Max MB nhỏ
    margin_mb = min(0.15, safe_max_mb * 0.08)
    max_bytes = max(64 * 1024, int((safe_max_mb - margin_mb) * 1024 * 1024))

    ordered_pdfs = sorted(
        pdf_files,
        key=lambda p: (p.parent.name.lower(), p.name.lower()),
    )

    chunks: list[list[Path]] = []
    current_chunk: list[Path] = []
    current_bytes = 0
    oversize_warnings: list[str] = []

    for pdf_p in ordered_pdfs:
        fsize = pdf_p.stat().st_size
        if fsize > max_bytes:
            oversize_warnings.append(
                f"{pdf_p.parent.name}/{pdf_p.name} ({fsize / (1024 * 1024):.2f} MB > giới hạn {safe_max_mb:.1f} MB)"
            )

        if current_chunk and (current_bytes + fsize > max_bytes):
            chunks.append(current_chunk)
            current_chunk = []
            current_bytes = 0

        current_chunk.append(pdf_p)
        current_bytes += fsize

    if current_chunk:
        chunks.append(current_chunk)

    total_parts = len(chunks)
    created_zips: list[str] = []
    for idx, chunk_files in enumerate(chunks, start=1):
        zip_name = (
            f"{zip_prefix}.zip"
            if total_parts == 1
            else f"{zip_prefix}_{idx:02d}.zip"
        )
        zip_path = target_dir / zip_name
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f_p in chunk_files:
                arcname = os.path.relpath(str(f_p), str(cust_root))
                zf.write(str(f_p), arcname)
        created_zips.append(str(zip_path))

    return created_zips, oversize_warnings


def _extract_ss_codes_from_zip(zip_path: str | Path) -> list[str]:
    """Trích xuất danh sách mã SS duy nhất từ các thư mục con bên trong file ZIP để điền <SS>."""
    codes: list[str] = []
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for arc in zf.namelist():
                top = arc.replace("\\", "/").split("/", 1)[0].strip()
                if not top or top.lower().endswith(".pdf"):
                    continue
                ss_code = top.split(" (", 1)[0].strip().upper()
                if ss_code and ss_code not in seen:
                    seen.add(ss_code)
                    codes.append(ss_code)
    except Exception:
        pass
    return codes


def _collect_period_allowed_files(
    period_code: str,
    data_df: pd.DataFrame | None,
    month_year: str = "",
    formatted_date: str = "",
) -> tuple[set[str] | None, set[str] | None]:
    """
    Trả về (active_customers_set_or_None, period_copied_files_norm_set_or_None):
    - Trong luồng ứng dụng thực (có cột 'Status' hoặc có json_data_{PERIOD}.json), luôn trả về tập `fset`
      tường minh (kể cả `set()` rỗng sau khi Reset Status) để khóa chặt không gom nhầm PDF mồ côi.
    - Chỉ chấp nhận các bản ghi khớp với dòng nằm trong phạm vi `data_df` (toàn kỳ hoặc các dòng đã chọn).
    """
    ref_df = data_df if (data_df is not None and not data_df.empty) else state.original_df
    has_status_col = ref_df is not None and "Status" in ref_df.columns
    active_customers: set[str] | None = None
    active_json_keys: set[str] | None = None
    if ref_df is not None and not ref_df.empty and "Nơi nhận dữ liệu" in ref_df.columns:
        has_code_cols = any(c in ref_df.columns for c in ("SS", "Mã hàng", "MSKH"))
        custs: set[str] = set()
        jkeys: set[str] = set()
        for _, r in ref_df.iterrows():
            recips = split_recipient_customers(r.get("Nơi nhận dữ liệu", ""))
            if has_status_col:
                st = clean_text(r.get("Status", ""))
                if not st or st == "Không có dữ liệu" or st.startswith("Thiếu"):
                    continue
            custs.update(recips)
            ss = clean_text(r.get("SS", "")).upper()
            mh = clean_text(r.get("Mã hàng", "")).upper()
            mskh = clean_text(r.get("MSKH", "")).upper()
            for cust in recips:
                jkeys.add(f"{ss}|{mh}|{mskh}|{cust}")
        if custs or has_status_col:
            active_customers = custs
        if has_code_cols or has_status_col:
            active_json_keys = jkeys

    json_file = get_datasetc_dir("Data by classification", f"json_data_{period_code}.json")
    if not json_file.is_file() and not has_status_col:
        return active_customers, None

    fset: set[str] = set()
    if json_file.is_file():
        jdata = load_json_safe(json_file, default={})
        for jkey, entries in jdata.items():
            if active_json_keys is not None and str(jkey).upper() not in active_json_keys:
                continue
            for item in entries or ():
                if month_year and not lot_entry_matches_month(item, month_year, formatted_date):
                    continue
                fl = item.get("FileLink")
                if fl:
                    fset.add(os.path.normcase(os.path.abspath(fl)))

    return active_customers, fset


def _run_zip_packaging_worker(
    data_df: pd.DataFrame | None,
    period_code: str,
    month_year: str,
    progress: TaskProgress,
) -> dict:
    """Luồng nền: gom nhóm PDF theo email.json vào DATASETC/ZipFile/{PERIOD}/ và ghi zipfile_{PERIOD}.json."""
    email_json_path = get_datasetc_dir("Email", "email.json")
    if not email_json_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy cấu hình email: {email_json_path}")

    email_dict = load_json_safe(email_json_path, default={})
    config = load_config()
    data_temp_path = clean_text(config.get("data_temp_path", ""))
    if not data_temp_path:
        raise ValueError("Vui lòng cấu hình 'Thư mục Data tạm' trong Config trước!")

    zip_dir = get_zip_dir(period_code)
    zip_log_json = get_zip_log_path(period_code)

    # Xóa sạch file .zip cũ CHỈ trong thư mục kỳ hiện tại (không ảnh hưởng kỳ khác!)
    for item in zip_dir.iterdir():
        if item.is_file() and item.suffix.lower() == ".zip":
            try:
                item.unlink()
            except OSError as exc:
                logger.warning("Không thể xóa file zip cũ %s: %s", item, exc)

    if not month_year:
        month_year = datetime.datetime.now().strftime("%m/%Y")
    currentdt = datetime.datetime.strptime(month_year, "%m/%Y")
    selected_year = currentdt.strftime("%Y")
    formatted_date = currentdt.strftime("%y.%m")

    active_customers, period_files = _collect_period_allowed_files(
        period_code,
        data_df,
        month_year=month_year,
        formatted_date=formatted_date,
    )

    zip_log: list[dict] = []
    oversize_all: list[str] = []
    packaged_customers: set[str] = set()
    used_prefixes: dict[str, int] = {}

    email_items = list(email_dict.items())
    total_cfg = max(1, len(email_items))

    for idx, (_, info) in enumerate(email_items, start=1):
        progress.raise_if_cancelled()

        ten_kh = normalize_customer_key(info.get("Tên KH", ""))
        if not ten_kh:
            continue
        if active_customers is not None and ten_kh not in active_customers:
            continue

        category = clean_text(info.get("CategoryEmail", "")) or "1"
        ma_hang_list = split_multi_tokens(info.get("MÃ HÀNG", ["ALL"])) or ["ALL"]
        mskh_tokens = split_multi_tokens(info.get("Mã số KH", ""))
        dia_chi_email = normalize_email_addresses(info.get("Địa chỉ gửi mail", ""))
        max_mb_raw = info.get("Max MB", "")
        try:
            max_mb = float(max_mb_raw)
            if max_mb <= 0 or max_mb > 1000:
                max_mb = 8.0
        except Exception:
            max_mb = 8.0

        customer_folder = (
            Path(data_temp_path)
            / f"Gửi {ten_kh}"
            / selected_year
            / f"Gửi {formatted_date}"
        )
        if not customer_folder.is_dir():
            continue

        progress.update(
            idx,
            total_cfg,
            f"[{idx}/{total_cfg}] Đang nén ZIP cho {ten_kh} (Nhóm {category})...",
        )

        matched_pdfs: list[Path] = []
        for sub_dir in sorted(customer_folder.iterdir(), key=lambda p: p.name.lower()):
            if not sub_dir.is_dir():
                continue
            for pdf_p in sorted(sub_dir.iterdir(), key=lambda p: p.name.lower()):
                if not pdf_p.is_file() or pdf_p.suffix.lower() != ".pdf":
                    continue
                if period_files is not None:
                    norm_fp = os.path.normcase(os.path.abspath(str(pdf_p)))
                    if norm_fp not in period_files:
                        continue
                if _pdf_matches_email_rule(pdf_p, sub_dir.name, ma_hang_list, mskh_tokens):
                    matched_pdfs.append(pdf_p)

        if not matched_pdfs:
            continue

        base_prefix = f"{ten_kh}_{category}"
        prefix_seq = used_prefixes.get(base_prefix, 0) + 1
        used_prefixes[base_prefix] = prefix_seq
        zip_prefix = base_prefix if prefix_seq == 1 else f"{base_prefix}_r{prefix_seq}"

        created_zips, oversize_list = package_customer_pdfs(
            customer_folder=customer_folder,
            pdf_files=matched_pdfs,
            zip_prefix=zip_prefix,
            max_mb=max_mb,
            zip_dir=zip_dir,
        )
        oversize_all.extend(oversize_list)
        if created_zips:
            packaged_customers.add(ten_kh)

        for zip_path in created_zips:
            ss_codes = _extract_ss_codes_from_zip(zip_path)
            zip_log.append(
                {
                    "Tên KH": ten_kh,
                    "CategoryEmail": category,
                    "group_key": zip_prefix,
                    "MÃ HÀNG": "ALL" if ma_hang_list == ["ALL"] else ",".join(ma_hang_list),
                    "Mã số KH": ",".join(mskh_tokens),
                    "ss_codes": ss_codes,
                    "zip_path": zip_path,
                    "dia_chi_email": dia_chi_email,
                    "noi_dung": info.get("Nội dung gửi mail", ""),
                    "period": period_code,
                }
            )

    # Kiểm tra các khách hàng có thư mục PDF đã copy nhưng chưa có trong email.json
    unconfigured_with_data: list[str] = []
    if active_customers:
        for cust in sorted(active_customers - packaged_customers):
            cf = Path(data_temp_path) / f"Gửi {cust}" / selected_year / f"Gửi {formatted_date}"
            if cf.is_dir() and any(cf.rglob("*.pdf")):
                unconfigured_with_data.append(cust)

    save_json_safe(zip_log_json, zip_log, indent=2)
    return {
        "zip_count": len(zip_log),
        "zip_dir": str(zip_dir),
        "zip_log_path": str(zip_log_json),
        "oversize_warnings": oversize_all,
        "unconfigured_customers": unconfigured_with_data,
    }


def nen_du_lieu(data_df, period, parent=None, only_selected: bool | None = None):
    """Nén các thư mục đã copy thành các file ZIP theo giới hạn Max MB trên luồng nền (hỗ trợ theo dòng chọn)."""
    period_code = standardize_period(period)
    month_year = state.month_year_value or datetime.datetime.now().strftime("%m/%Y")
    full_df = state.original_df if state.original_df is not None else data_df
    target_df = full_df

    if parent is not None and state.tree_ctrl is not None and full_df is not None and not full_df.empty:
        eff_indices = state.tree_ctrl.get_effective_indices(full_df, state.data_df)
        n_checked = len(state.tree_ctrl.checked_ids)
        if only_selected is None and n_checked > 0:
            scope = ask_execution_scope_dialog(
                parent,
                "2. Nén ZIP theo khách hàng",
                len(full_df),
                len(eff_indices),
            )
            if scope is None:
                return None
            only_selected = scope == "selected"
        if only_selected:
            if not eff_indices:
                messagebox.showwarning(
                    "Chưa chọn dòng",
                    "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng đã copy PDF để nén ZIP!",
                    parent=parent,
                )
                return None
            target_df = full_df.loc[[i for i in eff_indices if i in full_df.index]].copy()

    def _worker(progress: TaskProgress):
        return _run_zip_packaging_worker(
            data_df=target_df,
            period_code=period_code,
            month_year=month_year,
            progress=progress,
        )

    def _on_done(res, err, cancelled):
        if err is not None:
            if parent is not None:
                messagebox.showerror("Lỗi nén dữ liệu", str(err), parent=parent)
            return
        if cancelled:
            if parent is not None:
                messagebox.showinfo("Đã hủy", "Đã hủy tác vụ nén ZIP.", parent=parent)
            return
        if res and parent is not None:
            msg_lines = [
                f"Đã tạo thành công {res['zip_count']:,} gói ZIP cho kỳ {period_code}!",
                f"Thư mục ZIP: {res['zip_dir']}",
            ]
            if res["unconfigured_customers"]:
                msg_lines.append(
                    "\n⚠ Khách hàng có PDF đã copy nhưng chưa có cấu hình trong mục Email:\n  - "
                    + ", ".join(res["unconfigured_customers"])
                )
            if res["oversize_warnings"]:
                preview_warn = "\n  - ".join(res["oversize_warnings"][:5])
                msg_lines.append(
                    f"\n⚠ Có {len(res['oversize_warnings'])} file PDF đơn lẻ vượt quá Max MB:\n  - {preview_warn}"
                )
            messagebox.showinfo("Hoàn thành Nén ZIP", "\n".join(msg_lines), parent=parent)

    return run_background_task(
        parent=parent,
        title=f"Đang đóng gói ZIP theo khách hàng ({period_code})",
        worker_fn=_worker,
        on_done=_on_done,
    )


def _entry_matches_selected_rows(entry: dict, selected_specs: list[dict]) -> bool:
    """Kiểm tra 1 gói ZIP trong zipfile_{PERIOD}.json có khớp với các dòng người dùng đang chọn không."""
    entry_kh = normalize_customer_key(entry.get("Tên KH", ""))
    entry_ma_tokens = split_multi_tokens(entry.get("MÃ HÀNG", "ALL")) or ["ALL"]
    entry_mskh_tokens = [t.upper() for t in split_multi_tokens(entry.get("Mã số KH", ""))]

    for spec in selected_specs:
        if entry_kh not in spec["recipients"]:
            continue
        ma_ok = any(
            product_token_matches(tok, mahang=spec["mahang"], ss=spec["ss"])
            for tok in entry_ma_tokens
        )
        if not ma_ok:
            continue
        if entry_mskh_tokens and spec["mskh"] and spec["mskh"] not in entry_mskh_tokens:
            continue
        return True
    return False


def _resolve_active_outlook_action(explicit_action: str | None = None) -> str:
    if explicit_action in ("save", "display", "send"):
        return explicit_action
    if state.outlook_mode_var is not None:
        try:
            return outlook_mode_label_to_code(state.outlook_mode_var.get())
        except tk.TclError:
            pass
    cfg = load_config()
    return str(cfg.get("outlook_send_mode", "save")).strip().lower() or "save"


def _status_label_for_action(action: str) -> str:
    if action == "send":
        return "Đã gửi dữ liệu"
    if action == "display":
        return "Đã mở Outlook"
    return "Đã lưu nháp Outlook"


def _run_outlook_dispatch_worker(
    period_code: str,
    month_year: str,
    action: str,
    selected_specs: list[dict] | None,
    progress: TaskProgress,
) -> dict:
    """Luồng nền: soạn nháp / hiển thị / gửi Outlook từ zipfile_{PERIOD}.json."""
    zip_log_json = get_zip_log_path(period_code)
    legacy_zip_log = get_zip_dir() / "zipfile.json"
    target_log_path = zip_log_json if zip_log_json.is_file() else legacy_zip_log
    if not target_log_path.is_file():
        raise FileNotFoundError(
            f"Chưa có danh sách gói ZIP cho kỳ {period_code}!\n"
            f"Vui lòng bấm 'Nén dữ liệu' trước khi gửi."
        )

    zip_log = load_json_safe(target_log_path, default=[])
    if not zip_log:
        raise ValueError("Danh sách gói ZIP đang trống. Hãy kiểm tra lại bước 'Nén dữ liệu'.")

    if "/" in str(month_year):
        month, year = str(month_year).split("/", 1)
    else:
        now = datetime.datetime.now()
        month, year = now.strftime("%m"), now.strftime("%Y")
    month_year_str = f"{month}-{year}"

    cfg = load_config()
    cc_email = normalize_email_addresses(cfg.get("cc_email", ""))

    grouped = collections.defaultdict(list)
    for entry in zip_log:
        if selected_specs is not None and not _entry_matches_selected_rows(entry, selected_specs):
            continue
        norm_kh = normalize_customer_key(entry.get("Tên KH", ""))
        norm_cat = clean_text(entry.get("CategoryEmail", ""))
        grp_id = clean_text(entry.get("group_key", "")) or f"{norm_kh}_{norm_cat}"
        key = (norm_kh, norm_cat, grp_id)
        grouped[key].append(entry)

    if not grouped:
        raise ValueError("Không tìm thấy gói ZIP nào khớp với các dòng đang chọn!")

    total_mails = sum(len(v) for v in grouped.values())
    sent_ok = 0
    sent_fail = 0
    dispatched_entries: list[dict] = []
    step = 0

    for (ten_kh, cat, _), entries in grouped.items():
        total_parts = len(entries)
        for part_idx, entry in enumerate(entries, start=1):
            progress.raise_if_cancelled()
            step += 1

            to_email = normalize_email_addresses(entry.get("dia_chi_email", ""))
            zip_path = clean_text(entry.get("zip_path", ""))
            progress.update(
                step,
                total_mails,
                f"[{step}/{total_mails}] Outlook ({action}) -> {ten_kh} (Nhóm {cat}, phần {part_idx}/{total_parts})...",
            )

            if not to_email or not zip_path or not os.path.isfile(zip_path):
                logger.warning(
                    "Bỏ qua gói %s_%s: to_email=%r zip_path=%r",
                    ten_kh,
                    cat,
                    to_email,
                    zip_path,
                )
                sent_fail += 1
                continue

            raw_ss_codes = entry.get("ss_codes")
            if isinstance(raw_ss_codes, list) and raw_ss_codes:
                ss_text = ", ".join(clean_text(x) for x in raw_ss_codes if clean_text(x))
            else:
                ss_text = ", ".join(_extract_ss_codes_from_zip(zip_path))

            subject, body = parse_email_subject_and_body(
                entry.get("noi_dung", ""),
                month_year_str=month_year_str,
                fallback_subject=f"{ten_kh} Motor outgoing inspection record",
                ss_text=ss_text,
            )
            part_info = f" (part {part_idx}/{total_parts})" if total_parts > 1 else ""
            full_subject = f"{subject}{part_info}"

            try:
                _dispatch_outlook_mail(
                    subject=full_subject,
                    body=body,
                    to_email=to_email,
                    attachment_paths=[zip_path],
                    cc_email=cc_email,
                    action=action,
                )
                sent_ok += 1
                dispatched_entries.append(entry)
            except Exception as exc:
                logger.exception("Lỗi Outlook cho %s (%s): %s", ten_kh, to_email, exc)
                sent_fail += 1

    return {
        "success": sent_ok,
        "fail": sent_fail,
        "action": action,
        "dispatched_entries": dispatched_entries,
    }


_ELIGIBLE_DISPATCH_STATUSES = frozenset(
    {
        "Đã copy dữ liệu",
        "Đã xác nhận",
        "Đã lưu nháp Outlook",
        "Đã mở Outlook",
        "Đã gửi dữ liệu",
    }
)


def _short_action_prefix(action: str) -> str:
    if action == "send":
        return "Đã gửi"
    if action == "display":
        return "Đã mở"
    return "Đã lưu nháp"


def _apply_dispatched_status_to_df(period: str, dispatched_entries: list[dict], action: str):
    """
    Cập nhật cột Status trên bảng CHỈ cho những dòng đã copy PDF thực tế và khớp gói ZIP đã xử lý.
    Với dòng nơi nhận ghép (VD: 'SPO & CANON THAI'), chỉ đánh dấu hoàn tất khi ĐỦ mọi KH đích đã được gửi/lưu nháp.
    """
    if state.original_df is None or state.original_df.empty or not dispatched_entries:
        return

    new_status = _status_label_for_action(action)
    short_prefix = _short_action_prefix(action)

    for idx, row in state.original_df.iterrows():
        cur_st = clean_text(row.get("Status", ""))
        is_partial_prev = cur_st.startswith(("Đã lưu nháp ", "Đã mở ", "Đã gửi ")) and "(thiếu:" in cur_st
        if cur_st not in _ELIGIBLE_DISPATCH_STATUSES and not is_partial_prev:
            continue

        recipients = split_recipient_customers(row.get("Nơi nhận dữ liệu", ""))
        if not recipients:
            continue

        mahang = clean_text(row.get("Mã hàng", "")).upper()
        ss = clean_text(row.get("SS", "")).upper()
        mskh = clean_text(row.get("MSKH", "")).upper()

        # Phục hồi danh sách KH đã gửi ở lần chạy một phần trước đó (nếu có)
        done_customers: set[str] = set()
        if is_partial_prev:
            m = re.search(r"\(thiếu:\s*([^)]+)\)", cur_st)
            if m:
                prev_missing = {normalize_customer_key(x) for x in m.group(1).split(",")}
                done_customers.update(c for c in recipients if c not in prev_missing)

        newly_matched = False
        for cust in recipients:
            single_spec = [
                {
                    "recipients": [cust],
                    "mahang": mahang,
                    "ss": ss,
                    "mskh": mskh,
                }
            ]
            if any(_entry_matches_selected_rows(ent, single_spec) for ent in dispatched_entries):
                done_customers.add(cust)
                newly_matched = True

        if not newly_matched:
            continue

        missing_custs = [c for c in recipients if c not in done_customers]
        if not missing_custs:
            state.original_df.at[idx, "Status"] = new_status
        else:
            state.original_df.at[idx, "Status"] = (
                f"{short_prefix} {len(done_customers)}/{len(recipients)} KH (thiếu: {', '.join(missing_custs)})"
            )

    save_status(period, state.original_df)
    update_table()


def send_all_data(period, df, parent=None, action_mode: str | None = None):
    """Gửi / Lưu nháp toàn bộ gói ZIP của kỳ hiện tại qua Microsoft Outlook."""
    period_code = standardize_period(period)
    action = _resolve_active_outlook_action(action_mode)
    month_year = state.month_year_value or datetime.datetime.now().strftime("%m/%Y")

    if action == "send" and parent is not None:
        if not messagebox.askyesno(
            "Xác nhận GỬI NGAY",
            f"Bạn đang chọn chế độ 'Gửi ngay (Send)' cho TOÀN BỘ gói ZIP kỳ {period_code}.\n"
            "Email sẽ được gửi thẳng tới khách hàng qua Outlook (không qua thư mục Nháp).\n\n"
            "Bạn có chắc chắn muốn gửi ngay không?",
            parent=parent,
        ):
            return None

    def _worker(progress: TaskProgress):
        return _run_outlook_dispatch_worker(
            period_code=period_code,
            month_year=month_year,
            action=action,
            selected_specs=None,
            progress=progress,
        )

    def _on_done(res, err, cancelled):
        if err is not None:
            if parent is not None:
                messagebox.showerror("Lỗi Outlook", str(err), parent=parent)
            return
        if res and res.get("dispatched_entries"):
            _apply_dispatched_status_to_df(period_code, res["dispatched_entries"], action)
        if cancelled:
            if parent is not None:
                messagebox.showinfo("Đã dừng", "Đã dừng tác vụ Outlook.", parent=parent)
            return
        if res and parent is not None:
            verb = (
                "gửi"
                if action == "send"
                else ("mở cửa sổ xem trước" if action == "display" else "lưu vào Nháp (Drafts)")
            )
            messagebox.showinfo(
                "Kết quả Outlook",
                f"Đã {verb} thành công: {res['success']:,} email\nLỗi / Bỏ qua: {res['fail']:,} email",
                parent=parent,
            )

    return run_background_task(
        parent=parent,
        title=f"Đang xử lý email Outlook ({period_code})",
        worker_fn=_worker,
        on_done=_on_done,
    )


def send_selected_data(period, df, parent=None, action_mode: str | None = None):
    """Gửi / Lưu nháp chỉ các gói ZIP tương ứng với các dòng đang được chọn trên bảng."""
    period_code = standardize_period(period)
    action = _resolve_active_outlook_action(action_mode)
    month_year = state.month_year_value or datetime.datetime.now().strftime("%m/%Y")

    if state.tree is None or not state.tree.winfo_exists():
        if parent is not None:
            messagebox.showwarning("Cảnh báo", "Giao diện bảng chưa sẵn sàng!", parent=parent)
        return None

    base_df = state.original_df if state.original_df is not None else df
    if base_df is None or base_df.empty:
        return None

    selected_rows: list[pd.Series] = []
    if state.tree_ctrl is not None:
        eff_indices = state.tree_ctrl.get_effective_indices(base_df, df)
        for idx in eff_indices:
            if idx in base_df.index:
                selected_rows.append(base_df.loc[idx])
    else:
        for item in state.tree.selection():
            row = None
            try:
                idx = int(item)
                if idx in base_df.index:
                    row = base_df.loc[idx]
            except ValueError:
                pass
            if row is None and df is not None:
                pos = state.tree.index(item)
                if 0 <= pos < len(df):
                    row = df.iloc[pos]
            if row is not None:
                selected_rows.append(row)

    if not selected_rows:
        if parent is not None:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng trên bảng trước!",
                parent=parent,
            )
        return None

    selected_specs: list[dict] = []
    for row in selected_rows:
        recips = split_recipient_customers(row.get("Nơi nhận dữ liệu", ""))
        if not recips:
            continue
        selected_specs.append(
            {
                "recipients": recips,
                "mahang": clean_text(row.get("Mã hàng", "")).upper(),
                "ss": clean_text(row.get("SS", "")).upper(),
                "mskh": clean_text(row.get("MSKH", "")).upper(),
            }
        )

    if not selected_specs:
        if parent is not None:
            messagebox.showwarning("Cảnh báo", "Các dòng đang chọn không có thông tin khách hàng hợp lệ!", parent=parent)
        return None

    if action == "send" and parent is not None:
        if not messagebox.askyesno(
            "Xác nhận GỬI NGAY",
            f"Bạn đang chọn chế độ 'Gửi ngay (Send)' cho {len(selected_specs)} dòng đã chọn.\n"
            "Email sẽ được gửi thẳng tới khách hàng qua Outlook.\n\nTiếp tục?",
            parent=parent,
        ):
            return None

    def _worker(progress: TaskProgress):
        return _run_outlook_dispatch_worker(
            period_code=period_code,
            month_year=month_year,
            action=action,
            selected_specs=selected_specs,
            progress=progress,
        )

    def _on_done(res, err, cancelled):
        if err is not None:
            if parent is not None:
                messagebox.showerror("Lỗi Outlook", str(err), parent=parent)
            return
        if res and res.get("dispatched_entries"):
            _apply_dispatched_status_to_df(period_code, res["dispatched_entries"], action)
        if cancelled:
            return
        if res and parent is not None:
            verb = (
                "gửi"
                if action == "send"
                else ("mở cửa sổ xem trước" if action == "display" else "lưu vào Nháp (Drafts)")
            )
            messagebox.showinfo(
                "Kết quả Outlook (Dòng Đã Chọn)",
                f"Đã {verb} thành công: {res['success']:,} email\nLỗi / Bỏ qua: {res['fail']:,} email",
                parent=parent,
            )

    return run_background_task(
        parent=parent,
        title=f"Đang xử lý Outlook cho dòng đã chọn ({period_code})",
        worker_fn=_worker,
        on_done=_on_done,
    )


def save_status(period, df):
    if df is None or (df.empty and len(df.columns) == 0):
        return
    status_file = get_status_csv_path(period)
    try:
        df.to_csv(status_file, index=False, encoding="utf-8-sig")
    except Exception as exc:
        logger.exception("Không thể lưu trạng thái vào %s: %s", status_file, exc)


def _build_json_keys_for_rows(rows_df: pd.DataFrame) -> set[str]:
    keys: set[str] = set()
    for _, row in rows_df.iterrows():
        ss = clean_text(row.get("SS", "")).upper()
        mh = clean_text(row.get("Mã hàng", "")).upper()
        mskh = clean_text(row.get("MSKH", "")).upper()
        for cust in split_recipient_customers(row.get("Nơi nhận dữ liệu", "")):
            keys.add(f"{ss}|{mh}|{mskh}|{cust}")
    return keys


def _purge_temp_pdfs_and_json_history(
    period_code: str,
    month_year: str,
    target_rows_df: pd.DataFrame | None = None,
) -> int:
    """
    Xóa bản ghi lịch sử thuộc `month_year` trong json_data_{period_code}.json (toàn bộ hoặc theo `target_rows_df`)
    VÀ xóa an toàn các file PDF bản sao tương ứng nằm trong `data_temp_path`.
    Tuyệt đối KHÔNG BAO GIỜ chạm tới bất kỳ đường dẫn nào ngoài `data_temp_path` hay trùng `data_origin_path`.
    """
    json_file = get_datasetc_dir("Data by classification", f"json_data_{period_code}.json")
    if not json_file.is_file():
        return 0

    active_my = month_year or datetime.datetime.now().strftime("%m/%Y")
    try:
        fmt_date = datetime.datetime.strptime(active_my, "%m/%Y").strftime("%y.%m")
    except ValueError:
        fmt_date = ""

    target_jkeys = _build_json_keys_for_rows(target_rows_df) if target_rows_df is not None else None
    jdata = load_json_safe(json_file, default={})
    pruned: dict[str, list[dict]] = {}
    removed_links: list[str] = []
    remaining_norms: set[str] = set()

    for k, entries in jdata.items():
        k_matches_scope = target_jkeys is None or str(k).upper() in target_jkeys
        kept: list[dict] = []
        for e in entries or ():
            is_month = lot_entry_matches_month(e, active_my, fmt_date)
            if k_matches_scope and is_month:
                fl = clean_text(e.get("FileLink", ""))
                if fl:
                    removed_links.append(fl)
            else:
                kept.append(e)
                fl = clean_text(e.get("FileLink", ""))
                if fl:
                    remaining_norms.add(os.path.normcase(os.path.abspath(fl)))
        if kept:
            pruned[k] = kept

    save_json_safe(json_file, pruned, indent=2)

    # Xóa file PDF bản sao an toàn chỉ khi nằm gọn bên trong data_temp_path (và khác data_origin_path)
    config = load_config()
    temp_raw = clean_text(config.get("data_temp_path", ""))
    orig_raw = clean_text(config.get("data_origin_path", ""))
    if not temp_raw or not os.path.isdir(temp_raw):
        return 0

    temp_root = os.path.normcase(os.path.abspath(temp_raw))
    orig_root = os.path.normcase(os.path.abspath(orig_raw)) if orig_raw else ""
    if orig_root and (temp_root == orig_root or temp_root.startswith(orig_root + os.sep)):
        logger.warning("Skip deleting temp PDFs because data_temp_path overlaps data_origin_path!")
        return 0

    deleted_files = 0
    candidate_dirs: set[str] = set()
    for fl in removed_links:
        try:
            abs_fl = os.path.abspath(fl)
            norm_fl = os.path.normcase(abs_fl)
            if norm_fl in remaining_norms:
                continue
            if not norm_fl.startswith(temp_root + os.sep):
                continue
            if orig_root and (norm_fl == orig_root or norm_fl.startswith(orig_root + os.sep)):
                continue
            if norm_fl.lower().endswith(".pdf") and os.path.isfile(abs_fl):
                ensure_writable_file(abs_fl)
                os.remove(abs_fl)
                deleted_files += 1
                candidate_dirs.add(os.path.dirname(abs_fl))
        except OSError as exc:
            logger.debug("Could not delete stale temp PDF %s: %s", fl, exc)

    for dpath in sorted(candidate_dirs, key=len, reverse=True):
        try:
            norm_d = os.path.normcase(os.path.abspath(dpath))
            if norm_d.startswith(temp_root + os.sep) and os.path.isdir(dpath) and not os.listdir(dpath):
                os.rmdir(dpath)
        except OSError:
            pass

    return deleted_files


def reset_status(parent=None, only_selected: bool | None = None):
    """
    Reset trạng thái về rỗng (cho toàn bộ kỳ hoặc chỉ các dòng đang chọn)
    và dọn sạch cả lịch sử json_data_{PERIOD}.json lẫn file PDF bản sao tạm tương ứng.
    """
    if state.original_df is None or state.original_df.empty:
        messagebox.showinfo("Thông báo", "Không có dữ liệu trong bảng để reset trạng thái!", parent=parent)
        return

    sel_indices = (
        state.tree_ctrl.get_effective_indices(state.original_df, state.data_df)
        if state.tree_ctrl is not None
        else []
    )
    n_checked = len(state.tree_ctrl.checked_ids) if state.tree_ctrl is not None else 0

    if only_selected is None:
        if n_checked > 0:
            scope = ask_execution_scope_dialog(
                parent,
                "Đặt lại trạng thái (Reset Status) & dọn PDF tạm",
                len(state.original_df),
                len(sel_indices),
            )
            if scope is None:
                return
            only_selected = scope == "selected"
        else:
            only_selected = False

    period_to_save = state.current_period.get() if state.current_period else "MONTH"
    period_code = standardize_period(period_to_save)
    active_my = state.month_year_value or datetime.datetime.now().strftime("%m/%Y")

    if only_selected:
        if not sel_indices:
            messagebox.showwarning(
                "Chưa chọn dòng",
                "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng cần Reset Status!",
                parent=parent,
            )
            return
        if not messagebox.askyesno(
            "Xác nhận Reset dòng đã chọn",
            f"Đặt lại cột 'Status' về trống và dọn các file PDF tạm đã copy (tháng {active_my}) "
            f"cho {len(sel_indices):,} dòng đang chọn?",
            parent=parent,
        ):
            return
        target_rows = state.original_df.loc[[i for i in sel_indices if i in state.original_df.index]].copy()
        for idx in target_rows.index:
            state.original_df.at[idx, "Status"] = ""
        deleted_pdfs = _purge_temp_pdfs_and_json_history(period_code, active_my, target_rows_df=target_rows)
        save_status(period_code, state.original_df)
        update_table()
        messagebox.showinfo(
            "Đã Reset Dòng Đã Chọn",
            f"Đã đặt lại trạng thái cho {len(target_rows):,} dòng (đã dọn {deleted_pdfs:,} file PDF tạm cũ).",
            parent=parent,
        )
        return

    if not messagebox.askyesno(
        "Xác nhận Reset toàn bộ kỳ",
        f"Đặt lại cột 'Status' về trống cho toàn bộ {len(state.original_df):,} dòng trong kỳ {period_code} "
        f"và dọn sạch file PDF tạm của tháng {active_my}?",
        parent=parent,
    ):
        return

    state.original_df["Status"] = ""
    deleted_pdfs = _purge_temp_pdfs_and_json_history(period_code, active_my, target_rows_df=None)
    save_status(period_code, state.original_df)
    update_table()
    messagebox.showinfo(
        "Đã Reset Toàn Bộ",
        f"Đã đặt lại toàn bộ trạng thái kỳ {period_code} về trống (đã dọn {deleted_pdfs:,} file PDF tạm cũ)!",
        parent=parent,
    )


def remove_selected_session_rows(parent=None):
    """
    Bỏ tạm các dòng đang chọn khỏi bảng phiên chạy hiện tại (`data_{period}.csv`) mà không xóa `data.csv` gốc.
    Đồng thời dọn PDF tạm đã copy (nếu có) của các dòng bị bỏ để bước Nén ZIP không gom nhầm.
    """
    if state.original_df is None or state.original_df.empty:
        return
    sel_indices = (
        state.tree_ctrl.get_effective_indices(state.original_df, state.data_df)
        if state.tree_ctrl is not None
        else []
    )
    if not sel_indices:
        messagebox.showwarning(
            "Chưa chọn dòng",
            "Vui lòng tích chọn (☑) hoặc bôi đen ít nhất 1 dòng cần bỏ khỏi bảng phiên chạy!",
            parent=parent,
        )
        return

    period_to_save = state.current_period.get() if state.current_period else "MONTH"
    period_code = standardize_period(period_to_save)
    active_my = state.month_year_value or datetime.datetime.now().strftime("%m/%Y")

    if not messagebox.askyesno(
        "Bỏ dòng khỏi phiên chạy hiện tại",
        f"Bỏ {len(sel_indices):,} dòng đang chọn khỏi bảng phiên chạy kỳ {period_code}?\n\n"
        "• Dữ liệu trong Danh mục Data gốc (data.csv) KHÔNG bị xóa.\n"
        "• Các file PDF tạm đã copy (nếu có) của những dòng này sẽ được dọn sạch.\n"
        "• Bấm '🔄 Update Danh Mục' bất cứ lúc nào để nạp lại đầy đủ.",
        parent=parent,
    ):
        return

    target_rows = state.original_df.loc[[i for i in sel_indices if i in state.original_df.index]].copy()
    _purge_temp_pdfs_and_json_history(period_code, active_my, target_rows_df=target_rows)
    state.original_df = state.original_df.drop(index=sel_indices, errors="ignore").reset_index(drop=True)
    if state.tree_ctrl is not None:
        state.tree_ctrl.checked_ids.clear()
    save_status(period_code, state.original_df)
    update_table()
