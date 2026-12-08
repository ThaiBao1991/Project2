import collections
import datetime
from difflib import SequenceMatcher
import io
import os
from pathlib import Path
import re
import shutil
import threading
import tkinter as tk
from tkinter import messagebox
import zipfile

import pandas as pd
from PIL import Image
from PyPDF2 import PdfReader, PdfWriter
import pythoncom
import win32com.client as win32

from ult.common.io_utils import (
    load_json_safe,
    read_csv_with_fallback,
    read_txt_with_fallback,
    save_json_safe,
    standardize_period,
)
from ult.common.paths import get_datasetc_dir, get_logger
from ult.common.ui_utils import apply_column_filters, populate_treeview

from . import state
from .config import load_config

os.environ["PYTHONUTF8"] = "1"

logger = get_logger(__name__)

selected_row_details = {}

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


def get_zip_dir() -> Path:
    zip_dir = get_datasetc_dir("ZipFile")
    try:
        zip_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Không thể tạo thư mục ZipFile %s: %s", zip_dir, exc)
    return zip_dir


ZIP_DIR = get_zip_dir()
ZIP_LOG_JSON = ZIP_DIR / "zipfile.json"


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
    subject,
    body,
    to_email,
    attachment_paths=None,
    cc_email="",
    action="send",
):
    """Create and send, save, or display an Outlook MailItem."""
    outlook = win32.Dispatch("Outlook.Application")
    mail = outlook.CreateItem(0)
    mail.Subject = subject
    mail.Body = body
    mail.To = to_email
    if cc_email:
        mail.CC = cc_email

    for attachment in attachment_paths or ():
        if not attachment:
            continue
        att_path = Path(attachment)
        if att_path.exists():
            mail.Attachments.Add(str(att_path))

    if action == "save":
        mail.Save()
    elif action == "display":
        mail.Display(True)
    else:
        mail.Send()
    return mail


def send_email_via_outlook(subject, body, to_email, attachment_paths):
    """Gửi email qua Outlook với các file đính kèm."""
    try:
        _dispatch_outlook_mail(
            subject=subject,
            body=body,
            to_email=to_email,
            attachment_paths=attachment_paths,
            action="send",
        )
        return True
    except Exception as exc:
        logger.exception("Lỗi khi gửi email cho %s: %s", to_email, exc)
        return False


def get_email_components(row, month_year):
    """Tạo subject và body email từ dữ liệu row."""
    try:
        if not month_year or not isinstance(month_year, str):
            month_year = datetime.datetime.now().strftime("%m/%Y")

        try:
            month, year = month_year.split("/")
            month_name = datetime.datetime.strptime(month, "%m").strftime("%B")
            formatted_month_year = f"{month_name}-{year}"
        except Exception:
            now = datetime.datetime.now()
            formatted_month_year = f"{now.strftime('%B')}-{now.year}"

        noi_nhan = str(row.get("Nơi nhận dữ liệu", "")).strip()
        ss = str(row.get("SS", "")).strip()
        ma_hang = str(row.get("Mã hàng", "")).strip()
        email_content = str(row.get("Nội dung gửi mail", "")).strip()

        subject_match = re.search(r"Subject:\s*(.*?)\n", email_content, re.IGNORECASE)
        content_match = re.search(r"Content:\s*(.*)", email_content, re.IGNORECASE | re.DOTALL)

        if subject_match and content_match:
            subject_template = subject_match.group(1)
            content_template = content_match.group(1)
        else:
            subject_template = "<Noi_Nhan> Motor outgoing inspection record on <Month-Year> <SS>-<Ma_Hang>"
            content_template = (
                "I send you the outgoing data in shipment on <Month-Year>.\n"
                "Please see attached file.\n"
                "If you have any question, please contact to me.\n"
                "Thanks and best regard."
            )

        subject = (
            subject_template.replace("<Noi_Nhan>", noi_nhan)
            .replace("<Month-Year>", formatted_month_year)
            .replace("<SS>", ss)
            .replace("<Ma_Hang>", ma_hang)
        )
        body = content_template.replace("<Month-Year>", formatted_month_year)
        return subject, body
    except Exception as exc:
        logger.exception("Lỗi khi tạo nội dung email: %s", exc)
        return None, None


def _normalize_pdf_filter(raw_filter):
    """Normalize PDF /Filter entry (NameObject or list/ArrayObject) to single filter name or None."""
    if raw_filter is None:
        return None
    if isinstance(raw_filter, (list, tuple)):
        if len(raw_filter) != 1:
            return None
        return str(raw_filter[0])
    return str(raw_filter)


def _is_supported_pdf_colorspace(color_space):
    """Return True if the PDF /ColorSpace is straightforward to decode with PIL."""
    if color_space is None:
        return True
    if isinstance(color_space, (list, tuple)):
        return False
    return str(color_space) in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK")


def compress_pdf(input_path, output_path, quality=50):
    """Giảm dung lượng file PDF bằng cách nén hình ảnh."""
    try:
        reader = PdfReader(input_path)
        writer = PdfWriter()

        for page in reader.pages:
            writer.add_page(page)

        for page in writer.pages:
            resources = page.get("/Resources")
            if not resources or "/XObject" not in resources:
                continue
            x_object = resources["/XObject"].get_object()
            for obj_name in x_object:
                img_obj = x_object[obj_name]
                if img_obj.get("/Subtype") != "/Image":
                    continue

                filter_name = _normalize_pdf_filter(img_obj.get("/Filter"))
                if filter_name not in ("/DCTDecode", "/FlateDecode"):
                    continue
                if "/SMask" in img_obj or not _is_supported_pdf_colorspace(img_obj.get("/ColorSpace")):
                    continue

                img_data = getattr(img_obj, "_data", None)
                if not img_data:
                    continue

                try:
                    img = Image.open(io.BytesIO(img_data))
                    if img.mode not in ("1", "L", "RGB", "RGBA", "P", "CMYK"):
                        continue
                    if img.mode != "RGB":
                        img = img.convert("RGB")

                    output_buffer = io.BytesIO()
                    img.save(output_buffer, format="JPEG", quality=quality, optimize=True)
                    compressed_data = output_buffer.getvalue()

                    img_obj._data = compressed_data
                    img_obj["/Filter"] = "/DCTDecode"
                    img_obj["/ColorSpace"] = "/DeviceRGB"
                    img_obj["/BitsPerComponent"] = 8
                    img_obj["/Width"] = img.width
                    img_obj["/Height"] = img.height
                except Exception as exc:
                    logger.debug("Bỏ qua nén ảnh trong PDF %s: %s", input_path, exc)
                    continue

        with open(output_path, "wb") as f:
            writer.write(f)

        original_size = os.path.getsize(input_path)
        compressed_size = os.path.getsize(output_path)
        if compressed_size >= original_size:
            logger.info(
                "File PDF nén (%d bytes) không nhỏ hơn file gốc (%d bytes), giữ nguyên file gốc: %s",
                compressed_size,
                original_size,
                input_path,
            )
            shutil.copy2(input_path, output_path)
            return False
        return True
    except Exception as exc:
        logger.warning("Lỗi khi nén PDF %s: %s", input_path, exc)
        shutil.copy2(input_path, output_path)
        return False


def zip_folder_by_size(folder_path, output_prefix, max_size_mb):
    try:
        file_list = []
        for root_dir, _, files in os.walk(folder_path):
            for file in files:
                file_path = os.path.join(root_dir, file)
                file_size = os.path.getsize(file_path)
                file_list.append((file_path, file_size))

        file_list.sort(key=lambda x: x[1], reverse=True)

        part_num = 1
        current_size = 0
        current_files = []
        max_size_bytes = (max_size_mb - 0.3) * 1024 * 1024

        for file_path, file_size in file_list:
            if current_size + file_size > max_size_bytes and current_files:
                zip_path = f"{output_prefix}_{part_num:02d}.zip"
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                    for f_path, _ in current_files:
                        arcname = os.path.relpath(f_path, folder_path)
                        zipf.write(f_path, arcname)

                part_num += 1
                current_files = []
                current_size = 0

            current_files.append((file_path, file_size))
            current_size += file_size

        if current_files:
            zip_path = f"{output_prefix}_{part_num:02d}.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                for f_path, _ in current_files:
                    arcname = os.path.relpath(f_path, folder_path)
                    zipf.write(f_path, arcname)

        return True
    except Exception as exc:
        logger.exception("Lỗi khi nén thư mục %s: %s", folder_path, exc)
        return False


def similar(a, b):
    """Tính tỷ lệ giống nhau giữa hai chuỗi, bỏ qua khoảng trắng và chuẩn hóa chữ thường."""
    a_clean = str(a).replace(" ", "").lower()
    b_clean = str(b).replace(" ", "").lower()
    return SequenceMatcher(None, a_clean, b_clean).ratio()


def map_columns(df_columns, required_cols, threshold=0.85):
    """Ánh xạ cột dựa trên độ giống tên cột >= threshold."""
    mapping = {}
    for req_col in required_cols:
        best_match = None
        best_score = 0
        for col in df_columns:
            score = similar(req_col, col)
            if score > best_score and score >= threshold:
                best_score = score
                best_match = col
        if best_match:
            mapping[best_match] = req_col
    return mapping


def _ensure_text_columns(df: pd.DataFrame, columns) -> pd.DataFrame:
    """Ensure specified columns exist as clean string/object columns without NaNs."""
    for col in columns:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)
    return df


def initialize_data(period):
    """Khởi tạo dữ liệu chỉ từ data_{period}.csv."""
    state.filters = {}
    status_file = get_status_csv_path(period)

    if status_file.exists():
        try:
            df = read_csv_with_fallback(status_file, dtype=str, keep_default_na=False)
            df = df.reindex(columns=DISPLAY_COLUMNS, fill_value="")
            df = _ensure_text_columns(df, DISPLAY_COLUMNS)
        except Exception as exc:
            logger.exception("Không thể đọc %s: %s", status_file, exc)
            messagebox.showerror(
                "Lỗi", f"Không thể đọc file {status_file} với bất kỳ encoding nào."
            )
            df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            df.to_csv(status_file, index=False, encoding="utf-8-sig")
    else:
        df = pd.DataFrame(columns=DISPLAY_COLUMNS)
        df.to_csv(status_file, index=False, encoding="utf-8-sig")

    state.data_df = df
    state.original_df = df.copy()
    return state.data_df


def update_data(period, root):
    """
    Xóa data_{period}.csv, tạo lại từ data.csv, và cập nhật Treeview.
    Chỉ lấy các dòng có 'Đối tượng gửi dữ liệu' đúng với kỳ tương ứng.
    """
    period_value = standardize_period(period)
    status_file = get_status_csv_path(period)
    data_columns = [col for col in DISPLAY_COLUMNS if col != "Status"]

    state.filters = {}

    try:
        if status_file.exists():
            try:
                status_file.unlink()
            except OSError:
                messagebox.showwarning(
                    "Cảnh báo",
                    f"Không thể xóa file {status_file}. Vui lòng đóng file nếu đang mở và thử lại.",
                    parent=root,
                )
                return

        data_csv_path = get_datasetc_dir("data.csv")
        if not data_csv_path.exists():
            messagebox.showerror(
                "Lỗi",
                "Không tìm thấy file data.csv! Không thể cập nhật dữ liệu trạng thái.",
                parent=root,
            )
            state.data_df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            state.original_df = state.data_df.copy()
            update_table(state.data_df)
            return

        try:
            base_data = read_csv_with_fallback(
                data_csv_path, dtype=str, keep_default_na=False
            )
        except Exception as exc:
            logger.exception("Không thể đọc data.csv: %s", exc)
            base_data = None

        if base_data is None or base_data.empty or base_data.columns.empty:
            messagebox.showerror(
                "Lỗi",
                "Không thể đọc file data.csv hoặc file rỗng. Không thể cập nhật dữ liệu trạng thái.",
                parent=root,
            )
            state.data_df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            state.original_df = state.data_df.copy()
            update_table(state.data_df)
            return

        required_cols = [
            "SS",
            "Mã hàng",
            "MSKH",
            "Đối tượng gửi dữ liệu",
            "Nguồn dữ liệu",
            "Yêu cầu đặc biệt khi gửi dữ liệu",
            "Gui_DL",
            "Nơi nhận dữ liệu",
            "DUNG LƯỢNG 1 LẦN GỬI",
        ]
        col_mapping = map_columns(base_data.columns, required_cols)
        if col_mapping:
            base_data = base_data.rename(columns=col_mapping)

        missing_cols = [col for col in required_cols if col not in base_data.columns]
        if missing_cols:
            messagebox.showerror(
                "Lỗi",
                f"File data.csv thiếu các cột bắt buộc: {', '.join(missing_cols)}",
                parent=root,
            )
            state.data_df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            state.original_df = state.data_df.copy()
            update_table(state.data_df)
            return

        if period_value:
            before = len(base_data)
            base_data = base_data[
                base_data["Đối tượng gửi dữ liệu"].astype(str).str.strip().str.upper() == period_value
            ]
            logger.info(
                "Đã lọc dữ liệu cho kỳ '%s'. Số dòng trước: %d, sau: %d",
                period,
                before,
                len(base_data),
            )

        if base_data.empty:
            state.data_df = pd.DataFrame(columns=DISPLAY_COLUMNS)
            state.data_df.to_csv(status_file, index=False, encoding="utf-8-sig")
            state.original_df = state.data_df.copy()
            update_table(state.data_df)
            messagebox.showinfo(
                "Thông báo", f"Không có dữ liệu cho kỳ {period} trong data.csv.", parent=root
            )
            return

        df = base_data[[col for col in data_columns if col in base_data.columns]].copy()
        for col in DISPLAY_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        df = df.reindex(columns=DISPLAY_COLUMNS, fill_value="")
        df = _ensure_text_columns(df, DISPLAY_COLUMNS)
        df["Status"] = ""

        df.to_csv(status_file, index=False, encoding="utf-8-sig")
        state.data_df = df
        state.original_df = df.copy()
        update_table(state.data_df)
        messagebox.showinfo(
            "Thông báo", f"Đã cập nhật dữ liệu cho kỳ {period} từ data.csv!", parent=root
        )
    except Exception as exc:
        logger.exception("Lỗi khi cập nhật dữ liệu cho kỳ %s: %s", period, exc)
        messagebox.showerror("Lỗi", f"Lỗi khi cập nhật dữ liệu: {exc}", parent=root)
        state.data_df = pd.DataFrame(columns=DISPLAY_COLUMNS)
        state.original_df = state.data_df.copy()
        update_table(state.data_df)


def convert_txt_to_csv(txt_file, mode="MAP_ERP"):
    """Chuyển file TXT sang data_work_{mode}.csv."""
    txt_path = Path(txt_file) if txt_file else None
    if not txt_file or not txt_path.is_file():
        messagebox.showwarning("Cảnh báo", "Đường dẫn file TXT không hợp lệ!")
        return False

    data_dir = get_datasetc_dir("Data by classification")
    data_dir.mkdir(parents=True, exist_ok=True)
    output_file = data_dir / f"data_work_{mode}.csv"

    logger.info("Đang đọc file TXT %s (mode=%s)", txt_path, mode)
    txt_data = read_txt_with_fallback(txt_path)
    if txt_data is not None and len(txt_data.columns) > 1:
        txt_data.to_csv(output_file, index=False, encoding="utf-8-sig")
        messagebox.showinfo(
            "Thông báo", f"Dữ liệu từ {txt_file} đã được chuyển sang {output_file}"
        )
        return True

    messagebox.showerror("Lỗi", f"Không thể đọc file TXT: {txt_file}")
    return False


def _cleanup_temp_folders(created_folders):
    """Xóa sạch các thư mục tạm đã tạo trong quá trình copy."""
    for _, folders in created_folders.items():
        temp_folder = folders.get("temp")
        if temp_folder and Path(temp_folder).exists():
            try:
                shutil.rmtree(str(temp_folder))
            except Exception as exc:
                logger.warning("Lỗi khi xóa thư mục tạm %s: %s", temp_folder, exc)


def _copy_and_compress_lots(
    lot_data,
    lot_col,
    wdr_col,
    ss,
    mahang,
    mskh,
    noi_nhan,
    part_number,
    data_origin_path,
    data_temp_path,
    selected_year,
    formatted_date,
    created_folders,
    json_data,
    unique_per_wdr=False,
):
    """Copy và nén PDF cho các lot phù hợp; trả về số file đã copy thành công."""
    if lot_data is None or lot_data.empty:
        return 0

    key = f"{ss}|{mahang}|{mskh}|{noi_nhan}"
    folder_name = ss if not part_number else f"{ss} ({part_number})"
    seen_wdr = set()
    copied_count = 0

    for _, lot_row in lot_data.iterrows():
        lot_no = str(lot_row.get(lot_col, "")).strip()
        wdr_no = str(lot_row.get(wdr_col, "")).strip()
        if unique_per_wdr:
            if not wdr_no or wdr_no in seen_wdr:
                continue
            seen_wdr.add(wdr_no)

        lot_folder = Path(data_origin_path) / selected_year / ss / lot_no
        if not lot_folder.exists():
            continue

        found_for_wdr = False
        for file_path in lot_folder.iterdir():
            if not file_path.is_file() or not file_path.name.lower().endswith(".pdf"):
                continue

            file_name_upper = file_path.name.upper()
            if not (
                lot_no.upper() in file_name_upper
                and mahang.upper() in file_name_upper
                and mskh.upper() in file_name_upper
            ):
                continue

            if noi_nhan not in created_folders:
                base_folder_temp = (
                    Path(data_temp_path)
                    / f"Gửi {noi_nhan}"
                    / selected_year
                    / f"Gửi {formatted_date}_temp"
                )
                base_folder_final = (
                    Path(data_temp_path)
                    / f"Gửi {noi_nhan}"
                    / selected_year
                    / f"Gửi {formatted_date}"
                )
                base_folder_temp.mkdir(parents=True, exist_ok=True)
                base_folder_final.mkdir(parents=True, exist_ok=True)
                created_folders[noi_nhan] = {
                    "temp": base_folder_temp,
                    "final": base_folder_final,
                }

            ss_folder_temp = created_folders[noi_nhan]["temp"] / folder_name
            ss_folder_temp.mkdir(parents=True, exist_ok=True)
            ss_folder_final = created_folders[noi_nhan]["final"] / folder_name
            ss_folder_final.mkdir(parents=True, exist_ok=True)

            str_no = str(lot_row.get("Straight No", "")).strip()
            if not wdr_no:
                new_filename = f"{lot_no}-{mahang}-{mskh}.pdf"
            elif str_no:
                new_filename = f"{lot_no}-{mahang}-{mskh}-{wdr_no} ({str_no}).pdf"
            else:
                new_filename = f"{lot_no}-{mahang}-{mskh}-{wdr_no}.pdf"

            temp_file = ss_folder_temp / new_filename
            final_file = ss_folder_final / new_filename

            try:
                shutil.copy2(str(file_path), str(temp_file))
                if not compress_pdf(str(temp_file), str(final_file)):
                    if not final_file.exists():
                        shutil.copy2(str(temp_file), str(final_file))
                if final_file.exists():
                    json_data.setdefault(key, []).append(
                        {
                            "Lot No": lot_no,
                            "W/d/r No": wdr_no,
                            "FolderLink": str(ss_folder_final),
                        }
                    )
                    copied_count += 1
                    found_for_wdr = True
            except Exception as exc:
                logger.warning("Lỗi khi xử lý file %s: %s", file_path, exc)

            if unique_per_wdr and found_for_wdr:
                break

    return copied_count


def _set_busy_cursor(busy: bool):
    """Đặt con trỏ chờ trên cửa sổ đang hiển thị nếu có."""
    widget = state.send_frame
    if widget is None or not widget.winfo_exists():
        return
    try:
        top = widget.winfo_toplevel()
        top.configure(cursor="watch" if busy else "")
        top.update_idletasks()
    except tk.TclError:
        pass


def gui_du_lieu(file_path, period, month_year, data_df):
    """Xác nhận dữ liệu, lọc MAP-ERP/KJS, copy và nén PDF theo cấu hình từng khách hàng."""
    period = standardize_period(period)
    input_dir = get_datasetc_dir("Data by classification")
    input_dir.mkdir(parents=True, exist_ok=True)
    data_ERP = input_dir / "data_work_MAP_ERP.csv"
    data_KJS = input_dir / "data_work_KJS.csv"
    json_file = input_dir / f"json_data_{period.upper()}.json"
    created_folders = {}

    if data_df is None or data_df.empty:
        messagebox.showwarning("Cảnh báo", "Không có dữ liệu trong bảng để xác nhận!")
        return

    if not data_ERP.exists():
        messagebox.showwarning(
            "Cảnh báo",
            f"Không tìm thấy file dữ liệu {data_ERP.name} !\nVui lòng kiểm tra lại logic tạo file.",
        )
        return
    if not data_KJS.exists():
        messagebox.showwarning(
            "Cảnh báo",
            f"Không tìm thấy file dữ liệu {data_KJS.name} !\nVui lòng kiểm tra lại logic tạo file.",
        )
        return

    json_data = load_json_safe(json_file, default={})

    try:
        data_ERP_df = read_csv_with_fallback(data_ERP, low_memory=False)
    except Exception as exc:
        logger.exception("Không thể đọc %s: %s", data_ERP, exc)
        messagebox.showerror("Lỗi", f"Không thể đọc file {data_ERP}: {exc}")
        return

    try:
        data_KJS_df = read_csv_with_fallback(data_KJS, low_memory=False)
    except Exception as exc:
        logger.exception("Không thể đọc %s: %s", data_KJS, exc)
        messagebox.showerror("Lỗi", f"Không thể đọc file {data_KJS}: {exc}")
        return

    required_cols_ERP = ["Sales Part No", "End Customer No", "Lot No"]
    if not all(col in data_ERP_df.columns for col in required_cols_ERP):
        missing = [col for col in required_cols_ERP if col not in data_ERP_df.columns]
        messagebox.showerror(
            "Lỗi", f"File {data_ERP.name} thiếu các cột bắt buộc: {', '.join(missing)}"
        )
        return

    required_cols_KJS = ["ITEM", "CUSTOMER", "LOT_NO"]
    if not all(col in data_KJS_df.columns for col in required_cols_KJS):
        missing = [col for col in required_cols_KJS if col not in data_KJS_df.columns]
        messagebox.showerror(
            "Lỗi", f"File {data_KJS.name} thiếu các cột bắt buộc: {', '.join(missing)}"
        )
        return

    data_ERP_csv = input_dir / f"data_ERP_{period}.csv"
    data_KJS_csv = input_dir / f"data_KJS_{period}.csv"

    if not month_year:
        month_year = datetime.datetime.now().strftime("%m/%Y")
    selected_date = datetime.datetime.strptime(month_year, "%m/%Y")
    selected_year = selected_date.strftime("%Y")
    formatted_date = selected_date.strftime("%y.%m")

    try:
        config = load_config()
        data_origin_path = config.get("data_origin_path", "")
        data_temp_path = config.get("data_temp_path", "")

        if not data_origin_path or not data_temp_path:
            messagebox.showerror(
                "Lỗi", "Vui lòng cấu hình đường dẫn thư mục gốc và thư mục tạm trước!"
            )
            return

        work_df = data_df.copy()
        work_df["SS"] = work_df["SS"].astype(str).str.strip()
        work_df["MSKH"] = work_df["MSKH"].astype(str).str.strip()
        data_ERP_df["Sales Part No"] = data_ERP_df["Sales Part No"].astype(str).str.strip()
        data_ERP_df["End Customer No"] = data_ERP_df["End Customer No"].astype(str).str.strip()
        data_KJS_df["ITEM"] = data_KJS_df["ITEM"].astype(str).str.strip()
        data_KJS_df["CUSTOMER"] = data_KJS_df["CUSTOMER"].astype(str).str.strip()

        filtered_ERP_df = data_ERP_df[
            (data_ERP_df["Sales Part No"].isin(work_df["SS"]))
            & (data_ERP_df["End Customer No"].isin(work_df["MSKH"]))
        ]
        filtered_KJS_df = data_KJS_df[
            (data_KJS_df["ITEM"].isin(work_df["SS"]))
            & (data_KJS_df["CUSTOMER"].isin(work_df["MSKH"]))
        ]

        if filtered_ERP_df.empty:
            messagebox.showinfo("Thông báo", "Không có dữ liệu nào thỏa mãn điều kiện lọc ERP!")
            return
        if filtered_KJS_df.empty:
            messagebox.showinfo("Thông báo", "Không có dữ liệu nào thỏa mãn điều kiện lọc KJS!")
            return

        for old_csv in (data_ERP_csv, data_KJS_csv):
            if old_csv.exists():
                try:
                    old_csv.unlink()
                    logger.info("Đã xóa file cũ: %s", old_csv)
                except OSError as exc:
                    messagebox.showerror("Lỗi", f"Không thể xóa file {old_csv}: {exc}")
                    return

        filtered_ERP_df.to_csv(data_ERP_csv, index=False, encoding="utf-8-sig")
        filtered_KJS_df.to_csv(data_KJS_csv, index=False, encoding="utf-8-sig")
    except Exception as exc:
        logger.exception("Lỗi đọc config và xuất data KJS/ERP: %s", exc)
        messagebox.showerror("Lỗi", f"Không đọc được file config và xuất data KJS hoặc ERP: {exc}")
        return

    _set_busy_cursor(True)
    try:
        current_df = read_csv_with_fallback(
            file_path, dtype=str, keep_default_na=False, low_memory=False
        )
        if "Status" not in current_df.columns:
            current_df["Status"] = ""
        current_df = _ensure_text_columns(current_df, DISPLAY_COLUMNS)

        current_df = current_df.sort_values("Nơi nhận dữ liệu").drop_duplicates(
            subset=["SS", "Mã hàng", "MSKH"], keep="first"
        )

        for index, row in current_df.iterrows():
            current_status = str(row.get("Status", "")).strip()
            if current_status in [
                "Đã xác nhận",
                "Đã copy dữ liệu",
                "Đã gửi dữ liệu",
                "Không có dữ liệu",
            ]:
                continue

            ss = str(row.get("SS", "")).strip()
            mahang = str(row.get("Mã hàng", "")).strip()
            mskh = str(row.get("MSKH", "")).strip()
            gui_dl = str(row.get("Gui_DL", "")).strip().upper()
            nguon_dl = str(row.get("Nguồn dữ liệu", "")).strip().upper()
            noi_nhan = str(row.get("Nơi nhận dữ liệu", "")).strip()
            part_number = str(row.get("Part Number", "")).strip()
            if part_number in ["", "NAN", "NaN", "nan", "-"]:
                part_number = ""

            if not ss or not mskh:
                continue

            pipeline_cfg = None
            if nguon_dl == "MAP" and gui_dl in ("DD", "DD (QMF-004)"):
                lot_data = filtered_ERP_df[
                    (filtered_ERP_df["Sales Part No"].astype(str).str.strip() == ss)
                    & (filtered_ERP_df["End Customer No"].astype(str).str.strip() == mskh)
                ]
                pipeline_cfg = (lot_data, "Lot No", "W/d/r No", True)
            elif nguon_dl == "MAP" and gui_dl == "TB":
                lot_data = filtered_ERP_df[
                    (filtered_ERP_df["Sales Part No"].astype(str).str.strip() == ss)
                    & (filtered_ERP_df["End Customer No"].astype(str).str.strip() == mskh)
                ]
                pipeline_cfg = (lot_data, "Lot No", "W/d/r No", False)
            elif nguon_dl == "KJS" and gui_dl == "TB":
                lot_data = filtered_KJS_df[
                    (filtered_KJS_df["ITEM"].astype(str).str.strip() == ss)
                    & (filtered_KJS_df["CUSTOMER"].astype(str).str.strip() == mskh)
                ]
                pipeline_cfg = (lot_data, "LOT_NO", "PRODUCTION_ORDER_NO", False)

            if pipeline_cfg is None:
                continue

            lot_data, lot_col, wdr_col, unique_per_wdr = pipeline_cfg
            key = f"{ss}|{mahang}|{mskh}|{noi_nhan}"
            existing_len = len(json_data.get(key, []))

            if lot_data.empty:
                current_df.loc[index, "Status"] = "Không có dữ liệu"
            else:
                copied_count = _copy_and_compress_lots(
                    lot_data=lot_data,
                    lot_col=lot_col,
                    wdr_col=wdr_col,
                    ss=ss,
                    mahang=mahang,
                    mskh=mskh,
                    noi_nhan=noi_nhan,
                    part_number=part_number,
                    data_origin_path=data_origin_path,
                    data_temp_path=data_temp_path,
                    selected_year=selected_year,
                    formatted_date=formatted_date,
                    created_folders=created_folders,
                    json_data=json_data,
                    unique_per_wdr=unique_per_wdr,
                )
                if copied_count > 0 or len(json_data.get(key, [])) > existing_len:
                    current_df.loc[index, "Status"] = "Đã copy dữ liệu"
                else:
                    current_df.loc[index, "Status"] = "Không có dữ liệu"

            save_status(period, current_df)
            state.original_df = current_df.copy()
            state.data_df = apply_column_filters(state.original_df, state.filters)
            update_table(state.data_df)
            _cleanup_temp_folders(created_folders)

        try:
            save_json_safe(json_file, json_data, indent=2)
        except Exception as exc:
            logger.exception("Lỗi khi ghi file json %s: %s", json_file, exc)

        messagebox.showinfo("Thông báo", "Đã hoàn thành copy dữ liệu")
    except Exception as exc:
        logger.exception("Đã bị lỗi lúc copy dữ liệu: %s", exc)
        messagebox.showerror("Lỗi", f"Đã bị lỗi lúc copy dữ liệu: {exc}")
    finally:
        _cleanup_temp_folders(created_folders)
        _set_busy_cursor(False)


def split_and_zip(folder_path, zip_prefix, max_mb, zip_dir=None):
    """Nén các file PDF trong folder_path thành nhiều file zip nhỏ hơn max_mb (MB)."""
    target_zip_dir = Path(zip_dir) if zip_dir else get_zip_dir()
    target_zip_dir.mkdir(parents=True, exist_ok=True)
    max_bytes = int((max_mb - 0.1) * 1024 * 1024)

    pdf_files = []
    for root_dir, _, files in os.walk(folder_path):
        for file in files:
            if file.lower().endswith(".pdf"):
                pdf_files.append(os.path.join(root_dir, file))

    zip_files = []
    part = 1
    current_zip_files = []
    current_size = 0

    for pdf in pdf_files:
        size = os.path.getsize(pdf)
        if current_size + size > max_bytes and current_zip_files:
            zip_name = f"{zip_prefix}_{part:02d}.zip" if part > 1 else f"{zip_prefix}.zip"
            zip_path = os.path.join(str(target_zip_dir), zip_name)
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in current_zip_files:
                    arcname = os.path.relpath(f, folder_path)
                    zf.write(f, arcname)
            zip_files.append(zip_path)
            part += 1
            current_zip_files = []
            current_size = 0
        current_zip_files.append(pdf)
        current_size += size

    if current_zip_files:
        zip_name = f"{zip_prefix}_{part:02d}.zip" if part > 1 else f"{zip_prefix}.zip"
        zip_path = os.path.join(str(target_zip_dir), zip_name)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in current_zip_files:
                arcname = os.path.relpath(f, folder_path)
                zf.write(f, arcname)
        zip_files.append(zip_path)

    return zip_files


def group_and_zip_folders(folder_paths, zip_prefix, max_mb, zip_dir):
    """
    Gộp liên tiếp các thư mục mã hàng vào file zip nhỏ hơn max_mb (MB).
    Nếu một thư mục mã hàng vượt quá max_mb thì chia nhỏ riêng thư mục đó.
    """
    if not folder_paths:
        return []

    max_bytes = int((max_mb - 0.1) * 1024 * 1024)
    zip_files = []
    part = 1
    i = 0

    while i < len(folder_paths):
        folder = folder_paths[i]
        folder_size = 0
        pdf_files = []
        for root_dir, _, files in os.walk(folder):
            for file in files:
                if file.lower().endswith(".pdf"):
                    file_path = os.path.join(root_dir, file)
                    pdf_files.append(file_path)
                    folder_size += os.path.getsize(file_path)

        if folder_size > max_bytes:
            split_result = split_and_zip(folder, f"{zip_prefix}_{part:02d}", max_mb, zip_dir=zip_dir)
            zip_files += split_result
            part += len(split_result)
            i += 1
            continue

        current_files = pdf_files.copy()
        current_size = folder_size
        j = i + 1
        while j < len(folder_paths):
            next_folder = folder_paths[j]
            next_size = 0
            next_files = []
            for root_dir, _, files in os.walk(next_folder):
                for file in files:
                    if file.lower().endswith(".pdf"):
                        file_path = os.path.join(root_dir, file)
                        next_files.append(file_path)
                        next_size += os.path.getsize(file_path)
            if current_size + next_size > max_bytes:
                break
            current_files += next_files
            current_size += next_size
            j += 1

        zip_name = f"{zip_prefix}_{part:02d}.zip" if part > 1 else f"{zip_prefix}.zip"
        zip_path = os.path.join(str(zip_dir), zip_name)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            common_root = os.path.commonpath(folder_paths)
            for f in current_files:
                arcname = os.path.relpath(f, common_root)
                zf.write(f, arcname)
        zip_files.append(zip_path)
        part += 1
        i = j

    return zip_files


def nen_du_lieu(data_df, period):
    """Nén các thư mục đã copy thành các file ZIP theo giới hạn Max MB và ghi zipfile.json."""
    email_json = get_datasetc_dir("Email", "email.json")
    zip_dir = get_zip_dir()
    zip_log_json = zip_dir / "zipfile.json"

    if not email_json.exists():
        messagebox.showerror("Lỗi", f"Không tìm thấy file {email_json}!")
        return

    email_dict = load_json_safe(email_json, default={})
    config = load_config()
    data_temp_path = config.get("data_temp_path", "")
    if not data_temp_path:
        messagebox.showerror("Lỗi", "Vui lòng cấu hình đường dẫn thư mục tạm trước!")
        return

    for file in os.listdir(zip_dir):
        if file.endswith(".zip"):
            try:
                os.remove(zip_dir / file)
            except OSError as exc:
                logger.warning("Không thể xóa file zip cũ %s: %s", file, exc)

    if not state.month_year_value:
        state.month_year_value = datetime.datetime.now().strftime("%m/%Y")
    currentdt = datetime.datetime.strptime(state.month_year_value, "%m/%Y")
    selected_year = currentdt.strftime("%Y")
    formatted_date = currentdt.strftime("%y.%m")

    zip_log = []
    _set_busy_cursor(True)
    try:
        for _, info in email_dict.items():
            ten_kh = info.get("Tên KH", "")
            category = info.get("CategoryEmail", "")
            ma_hang_list = info.get("MÃ HÀNG", ["ALL"])
            dia_chi_email = info.get("Địa chỉ gửi mail", "")
            max_mb = info.get("Max MB", "")
            try:
                max_mb = float(max_mb)
                if max_mb <= 0 or max_mb > 1000:
                    max_mb = 8.0
            except Exception:
                max_mb = 8.0

            customer_folder = os.path.join(
                data_temp_path, f"Gửi {ten_kh}", selected_year, f"Gửi {formatted_date}"
            )
            if not os.path.exists(customer_folder):
                continue

            if ma_hang_list == ["ALL"]:
                folder_paths = [
                    os.path.join(customer_folder, d)
                    for d in os.listdir(customer_folder)
                    if os.path.isdir(os.path.join(customer_folder, d))
                ]
            else:
                folder_paths = []
                for ma in ma_hang_list:
                    for d in os.listdir(customer_folder):
                        candidate = os.path.join(customer_folder, d)
                        if ma in d and os.path.isdir(candidate):
                            folder_paths.append(candidate)

            zip_prefix = f"{ten_kh}_{category}"
            zip_files = group_and_zip_folders(folder_paths, zip_prefix, max_mb, str(zip_dir))
            for zip_path in zip_files:
                zip_log.append(
                    {
                        "Tên KH": ten_kh,
                        "CategoryEmail": category,
                        "MÃ HÀNG": "ALL" if ma_hang_list == ["ALL"] else ",".join(ma_hang_list),
                        "zip_path": zip_path,
                        "dia_chi_email": dia_chi_email,
                        "noi_dung": info.get("Nội dung gửi mail", ""),
                    }
                )

        save_json_safe(zip_log_json, zip_log, indent=2)
        messagebox.showinfo(
            "Thành công", f"Đã nén và ghi log {len(zip_log)} file zip vào {zip_log_json}"
        )
    finally:
        _set_busy_cursor(False)


def send_all_data(period, df):
    """Soạn nháp email Outlook từ zipfile.json."""
    current_month_year = (
        state.month_year_value
        if state.month_year_value
        else datetime.datetime.now().strftime("%m/%Y")
    )
    month, year = (
        current_month_year.split("/")
        if "/" in current_month_year
        else (
            datetime.datetime.now().strftime("%m"),
            datetime.datetime.now().strftime("%Y"),
        )
    )
    month_year_str = f"{month}-{year}"

    zip_log_json = get_zip_dir() / "zipfile.json"
    if not zip_log_json.exists():
        messagebox.showerror("Lỗi", "Không tìm thấy file zipfile.json!")
        return

    zip_log = load_json_safe(zip_log_json, default=[])

    grouped = collections.defaultdict(list)
    for entry in zip_log:
        key = (entry.get("Tên KH", ""), str(entry.get("CategoryEmail", "")))
        grouped[key].append(entry)

    success, fail = 0, 0
    for _, entries in grouped.items():
        total_parts = len(entries)
        for idx, entry in enumerate(entries, 1):
            to_email = entry.get("dia_chi_email", "")
            cc_email = "p.baoph.sgc@mabuchi-motor.com"
            zip_path = entry.get("zip_path", "")
            noi_dung = entry.get("noi_dung", "")

            if noi_dung.lower().startswith("subject:"):
                parts = noi_dung.split("\n", 1)
                subject = parts[0][8:].strip()
                body = parts[1].strip() if len(parts) > 1 else ""
            else:
                subject = "Gửi dữ liệu khách hàng"
                body = noi_dung

            subject = subject.replace("<Month-Year>", month_year_str)
            body = body.replace("<Month-Year>", month_year_str)

            part_info = f" (part {idx}/{total_parts})" if total_parts > 1 else ""
            subject_with_part = subject + part_info

            try:
                _dispatch_outlook_mail(
                    subject=subject_with_part,
                    body=body,
                    to_email=to_email,
                    attachment_paths=[zip_path],
                    cc_email=cc_email,
                    action="save",
                )
                success += 1
            except Exception as exc:
                logger.exception("Lỗi khi soạn email cho %s: %s", to_email, exc)
                fail += 1

    messagebox.showinfo(
        "Kết quả", f"Đã soạn {success} email thành công\nLỗi: {fail} email"
    )


def send_all_data_old(period, df):
    """Gửi toàn bộ dữ liệu đã xác nhận và gửi email (legacy)."""
    if state.original_df is None:
        status_file = get_status_csv_path(period)
        if status_file.exists():
            state.original_df = read_csv_with_fallback(
                status_file, dtype=str, keep_default_na=False
            )
            state.original_df = _ensure_text_columns(state.original_df, DISPLAY_COLUMNS)

    current_month_year = (
        state.month_year_var.get()
        if state.month_year_var
        else datetime.datetime.now().strftime("%m/%Y")
    )

    if df is None or df.empty:
        messagebox.showwarning("Cảnh báo", "Không có dữ liệu để gửi!")
        return

    if "Status" not in df.columns:
        messagebox.showwarning("Cảnh báo", "Không tìm thấy cột 'Status' trong dữ liệu.")
        return

    rows_to_send = df[df["Status"] == "Đã copy dữ liệu"]
    if rows_to_send.empty:
        messagebox.showwarning(
            "Cảnh báo", "Không có dữ liệu nào ở trạng thái 'Đã copy dữ liệu' để gửi!"
        )
        return

    config = load_config()
    data_temp_path = config.get("data_temp_path", "")
    if not data_temp_path:
        messagebox.showerror("Lỗi", "Không tìm thấy đường dẫn thư mục tạm trong cấu hình!")
        return

    if not current_month_year or not isinstance(current_month_year, str):
        current_month_year = datetime.datetime.now().strftime("%m/%Y")

    try:
        selected_date = datetime.datetime.strptime(current_month_year, "%m/%Y")
        selected_year = selected_date.strftime("%Y")
        formatted_date = selected_date.strftime("%y.%m")
    except Exception as exc:
        logger.warning("Lỗi định dạng tháng/năm %s: %s", current_month_year, exc)
        now = datetime.datetime.now()
        selected_year = now.strftime("%Y")
        formatted_date = now.strftime("%y.%m")

    success_count = 0
    fail_count = 0
    recipients_dict = {}

    rows_to_send = state.original_df[state.original_df["Status"] == "Đã copy dữ liệu"]
    for index, row in rows_to_send.iterrows():
        noi_nhan = str(row.get("Nơi nhận dữ liệu", "")).strip()
        email_address = str(row.get("Địa chỉ gửi mail", "")).strip()

        if not noi_nhan or not email_address:
            logger.warning("Bỏ qua dòng %s - thiếu nơi nhận hoặc email", index)
            fail_count += 1
            continue

        if noi_nhan not in recipients_dict:
            recipients_dict[noi_nhan] = {
                "email": email_address,
                "rows": [index],
                "subject_body": get_email_components(row, current_month_year),
            }
        else:
            recipients_dict[noi_nhan]["rows"].append(index)

    for noi_nhan, data in recipients_dict.items():
        base_folder = os.path.join(data_temp_path, f"Gửi {noi_nhan}", selected_year)
        zip_files = []
        zip_prefix = f"{noi_nhan.replace(' ', '_')}_{formatted_date.replace('.', '-')}"

        single_zip = os.path.join(base_folder, f"{zip_prefix}.zip")
        if os.path.exists(single_zip):
            zip_files.append(single_zip)
        else:
            i = 1
            while True:
                part_zip = os.path.join(base_folder, f"{zip_prefix}_{i:02d}.zip")
                if os.path.exists(part_zip):
                    zip_files.append(part_zip)
                    i += 1
                else:
                    break

        if not zip_files:
            logger.warning("Không tìm thấy file zip cho %s", noi_nhan)
            fail_count += 1
            continue

        subject, body = data["subject_body"]
        if not subject or not body:
            logger.warning("Không thể tạo nội dung email cho %s", noi_nhan)
            fail_count += 1
            continue

        sent_for_recipient = 0
        for zip_file in zip_files:
            if send_email_via_outlook(subject, body, data["email"], [zip_file]):
                success_count += 1
                sent_for_recipient += 1
            else:
                fail_count += 1

        if sent_for_recipient > 0:
            state.original_df["Status"] = state.original_df["Status"].fillna("").astype(str)
            for row_index in data["rows"]:
                state.original_df.loc[row_index, "Status"] = "Đã gửi dữ liệu"

    state.data_df = apply_column_filters(state.original_df, state.filters)
    save_status(period, state.original_df)
    update_table(state.data_df)

    messagebox.showinfo(
        "Kết quả",
        f"Đã gửi {success_count} email thành công\nGửi thất bại {fail_count} email",
    )


def send_selected_data(period, df):
    """Gửi các dòng dữ liệu được chọn và gửi email."""
    if df is None or df.empty:
        messagebox.showwarning("Cảnh báo", "Không có dữ liệu để gửi!")
        return

    if state.tree is None or not state.tree.winfo_exists():
        messagebox.showwarning("Cảnh báo", "Giao diện bảng chưa sẵn sàng.")
        return

    selected_items = state.tree.selection()
    if not selected_items:
        messagebox.showwarning("Cảnh báo", "Vui lòng chọn các dòng để gửi!")
        return

    if state.original_df is None:
        state.original_df = df.copy()

    current_month_year = (
        state.month_year_var.get()
        if state.month_year_var
        else datetime.datetime.now().strftime("%m/%Y")
    )

    config = load_config()
    data_temp_path = config.get("data_temp_path", "")
    if not data_temp_path:
        messagebox.showerror("Lỗi", "Không tìm thấy đường dẫn thư mục tạm trong cấu hình!")
        return

    selected_date = datetime.datetime.strptime(current_month_year, "%m/%Y")
    selected_year = selected_date.strftime("%Y")
    selected_day = datetime.datetime.now().day
    formatted_date = f"{selected_date.strftime('%y.%m')}.{selected_day:02d}"

    success_count = 0
    fail_count = 0
    recipients_dict = {}

    for item in selected_items:
        try:
            try:
                row_index = int(item)
            except ValueError:
                pos = state.tree.index(item)
                row_index = df.index[pos] if 0 <= pos < len(df) else None

            if row_index is None or row_index not in state.original_df.index:
                continue

            row = state.original_df.loc[row_index]
            if str(row.get("Status", "")).strip() != "Đã copy dữ liệu":
                continue

            noi_nhan = str(row.get("Nơi nhận dữ liệu", "")).strip()
            email_address = str(row.get("Địa chỉ gửi mail", "")).strip()

            if not noi_nhan or not email_address:
                logger.warning("Bỏ qua dòng %s - thiếu nơi nhận hoặc email", row_index)
                fail_count += 1
                continue

            if noi_nhan not in recipients_dict:
                recipients_dict[noi_nhan] = {
                    "email": email_address,
                    "rows": [row_index],
                    "subject_body": get_email_components(row, current_month_year),
                }
            else:
                recipients_dict[noi_nhan]["rows"].append(row_index)
        except Exception as exc:
            logger.warning("Lỗi khi xử lý dòng được chọn %s: %s", item, exc)
            fail_count += 1

    for noi_nhan, data in recipients_dict.items():
        base_folder = os.path.join(data_temp_path, f"Gửi {noi_nhan}", selected_year)
        zip_files = []
        zip_prefix = f"{noi_nhan.replace(' ', '_')}_{formatted_date.replace('.', '-')}"

        single_zip = os.path.join(base_folder, f"{zip_prefix}.zip")
        if os.path.exists(single_zip):
            zip_files.append(single_zip)
        else:
            i = 1
            while True:
                part_zip = os.path.join(base_folder, f"{zip_prefix}_{i:02d}.zip")
                if os.path.exists(part_zip):
                    zip_files.append(part_zip)
                    i += 1
                else:
                    break

        if not zip_files:
            logger.warning("Không tìm thấy file zip cho %s", noi_nhan)
            fail_count += 1
            continue

        subject, body = data["subject_body"]
        if not subject or not body:
            logger.warning("Không thể tạo nội dung email cho %s", noi_nhan)
            fail_count += 1
            continue

        total_parts = len(zip_files)
        sent_for_recipient = 0
        for idx, zip_file in enumerate(zip_files, 1):
            part_info = f" (part {idx}/{total_parts})" if total_parts > 1 else ""
            subject_with_part = subject + part_info
            if send_email_via_outlook(subject_with_part, body, data["email"], [zip_file]):
                success_count += 1
                sent_for_recipient += 1
            else:
                fail_count += 1

        if sent_for_recipient > 0:
            state.original_df["Status"] = state.original_df["Status"].fillna("").astype(str)
            for row_index in data["rows"]:
                state.original_df.loc[row_index, "Status"] = "Đã gửi dữ liệu"

    state.data_df = apply_column_filters(state.original_df, state.filters)
    save_status(period, state.original_df)
    update_table(state.data_df)

    messagebox.showinfo(
        "Kết quả",
        f"Đã gửi {success_count} email thành công\nGửi thất bại {fail_count} email",
    )


def update_table(df):
    """Cập nhật dữ liệu vào Treeview."""
    populate_treeview(
        state.tree,
        df,
        columns=DISPLAY_COLUMNS,
        filters=state.filters,
        use_df_index_iid=True,
    )


def save_status(period, df):
    if df is None or df.empty:
        logger.info("Không lưu trạng thái cho kỳ %s vì DataFrame rỗng.", period)
        return

    status_file = get_status_csv_path(period)
    try:
        df.to_csv(status_file, index=False, encoding="utf-8-sig")
    except Exception as exc:
        logger.exception("Không thể lưu trạng thái vào %s: %s", status_file, exc)
        messagebox.showerror("Lỗi", f"Không thể lưu trạng thái: {exc}")


def create_and_display_email(subject, body, to_email, zip_path):
    """Tạo và hiển thị cửa sổ soạn thảo Outlook an toàn trong luồng nền với COM."""
    pythoncom.CoInitialize()
    try:
        _dispatch_outlook_mail(
            subject=subject,
            body=body,
            to_email=to_email,
            attachment_paths=[zip_path],
            action="display",
        )
        return True
    except Exception as exc:
        logger.exception("Lỗi khi soạn email cho %s: %s", to_email, exc)
        return False
    finally:
        pythoncom.CoUninitialize()


def reset_status():
    """Reset trạng thái về rỗng cho toàn bộ dữ liệu (kể cả khi đang filter)."""
    if state.original_df is None or state.original_df.empty:
        messagebox.showinfo("Thông báo", "Không có dữ liệu trong bảng để reset trạng thái!")
        return

    if "Status" not in state.original_df.columns:
        messagebox.showwarning("Cảnh báo", "Không tìm thấy cột 'Status' để reset.")
        return

    state.original_df["Status"] = state.original_df["Status"].fillna("").astype(str)
    state.original_df.loc[:, "Status"] = ""
    state.data_df = apply_column_filters(state.original_df, state.filters)

    period_to_save = state.current_period.get() if state.current_period else "Tháng"
    save_status(period_to_save, state.original_df)
    update_table(state.data_df)

    messagebox.showinfo("Thông báo", "Đã reset toàn bộ trạng thái!")


def send_zip_emails():
    """Mở cửa sổ soạn email Outlook theo zipfile.json trên luồng nền không chặn giao diện."""
    zip_log_json = get_zip_dir() / "zipfile.json"
    email_json = get_datasetc_dir("Email", "email.json")

    if not zip_log_json.exists():
        messagebox.showerror("Lỗi", "Không tìm thấy file zipfile.json!")
        return
    if not email_json.exists():
        messagebox.showerror("Lỗi", "Không tìm thấy file email.json!")
        return

    zip_log = load_json_safe(zip_log_json, default=[])
    email_dict = load_json_safe(email_json, default={})

    lock = threading.Lock()
    counts = {"success": 0, "fail": 0}
    threads = []

    def _worker(subject, body, to_email, zip_path):
        ok = create_and_display_email(subject, body, to_email, zip_path)
        with lock:
            if ok:
                counts["success"] += 1
            else:
                counts["fail"] += 1

    for entry in zip_log:
        ten_kh = entry.get("Tên KH", "")
        category = str(entry.get("CategoryEmail", ""))
        zip_path = Path(entry.get("zip_path", ""))
        noi_dung = entry.get("noi_dung", "")

        to_email = ""
        for _, info in email_dict.items():
            if info.get("Tên KH") == ten_kh and str(info.get("CategoryEmail")) == category:
                to_email = info.get("Địa chỉ gửi mail", "")
                break

        if not to_email:
            logger.warning("Không tìm thấy địa chỉ gửi mail cho %s - %s", ten_kh, category)
            with lock:
                counts["fail"] += 1
            continue

        subject = f"Gửi dữ liệu {ten_kh} - {category}"
        body = noi_dung
        t = threading.Thread(
            target=_worker, args=(subject, body, to_email, zip_path), daemon=True
        )
        t.start()
        threads.append(t)

    root = None
    try:
        if state.tree is not None and state.tree.winfo_exists():
            root = state.tree.winfo_toplevel()
        elif tk._default_root is not None and tk._default_root.winfo_exists():
            root = tk._default_root
    except (tk.TclError, RuntimeError):
        root = None

    def _show_result():
        with lock:
            ok_count = counts["success"]
            err_count = counts["fail"]
        parent_win = None
        try:
            if root is not None and root.winfo_exists():
                parent_win = root
        except (tk.TclError, RuntimeError):
            parent_win = None
        messagebox.showinfo(
            "Kết quả",
            f"Đã soạn {ok_count} email thành công\nLỗi: {err_count} email",
            parent=parent_win,
        )

    if not threads:
        _show_result()
        return

    if root is not None:
        def _poll_done():
            try:
                if any(t.is_alive() for t in threads):
                    if root.winfo_exists():
                        root.after(100, _poll_done)
                    return
                _show_result()
            except (tk.TclError, RuntimeError):
                pass

        try:
            if root.winfo_exists():
                root.after(100, _poll_done)
                return
        except (tk.TclError, RuntimeError):
            pass

    for t in threads:
        t.join()
    _show_result()
