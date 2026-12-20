from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import pandas as pd

from ult.common.paths import get_logger

logger = get_logger(__name__)

DEFAULT_ENCODINGS = ("utf-8-sig", "utf-8", "cp1258", "cp1252", "latin1", "iso-8859-1", "utf-16")

NAN_TOKENS = frozenset({"nan", "none", "null", "<na>", "n/a", "#n/a"})

CUSTOMER_ALIASES = {
    "CANON QUEVO": "CANON QUE VO",
}

DATA_CATALOG_COLUMNS = [
    "SS",
    "Mã hàng",
    "MSKH",
    "Part Number",
    "Đối tượng gửi dữ liệu",
    "Nguồn dữ liệu",
    "Yêu cầu đặc biệt khi gửi dữ liệu",
    "Gui_DL",
    "Nơi nhận dữ liệu",
    "DUNG LƯỢNG 1 LẦN GỬI",
]

EMAIL_CATALOG_COLUMNS = [
    "MÃ HÀNG",
    "Tên KH",
    "CategoryEmail",
    "Mã số KH",
    "Địa chỉ gửi mail",
    "Nội dung gửi mail",
    "Max MB",
]

MONTHLY_CATALOG_COLUMNS = [
    "Chủng loại",
    "Mã hàng",
    "Khách hàng",
]

_PERIOD_MAP = {
    "tháng": "MONTH",
    "tuần": "WEEK",
    "ngày": "DAY",
    "order": "DAY",
    "month": "MONTH",
    "week": "WEEK",
    "day": "DAY",
}

PERIOD_TARGET_TOKENS = {
    "MONTH": frozenset({"MONTH"}),
    "WEEK": frozenset({"WEEK", "GROUP SESSION"}),
    "DAY": frozenset({"DAY", "ORDER"}),
}


def clean_text(val, preserve_newlines: bool = False) -> str:
    """Clean cell values, turning None/NaN/'nan' into '' and normalizing whitespace."""
    if val is None:
        return ""
    if isinstance(val, float) and math.isnan(val):
        return ""
    if not isinstance(val, (list, dict, tuple, set)):
        try:
            if pd.isna(val):
                return ""
        except (TypeError, ValueError):
            pass

    text = str(val).replace("\r\n", "\n").replace("\r", "\n")
    stripped_lower = text.strip().lower()
    if stripped_lower in NAN_TOKENS:
        return ""

    if preserve_newlines:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)

    return re.sub(r"\s+", " ", text).strip()


def clean_path_str(val) -> str:
    """Clean a file/folder path string, stripping surrounding quotes from Windows 'Copy as path'."""
    txt = clean_text(val, preserve_newlines=False)
    while len(txt) >= 2 and txt[0] == txt[-1] and txt[0] in ('"', "'"):
        txt = txt[1:-1].strip()
    return txt.strip('"').strip("'").strip()


def ensure_writable_file(path: str | Path) -> None:
    """Clear Windows Read-Only attribute on a file if it exists so overwrites and COM Save() succeed."""
    p = Path(path)
    if p.exists():
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass


def copy_file_writable(src: str | Path, dst: str | Path) -> Path:
    """Copy src -> dst preserving timestamps while clearing any Read-Only attribute inherited from UNC shares."""
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    ensure_writable_file(dst_p)
    shutil.copy2(str(src), str(dst_p))
    ensure_writable_file(dst_p)
    return dst_p


def rmtree_writable(path: str | Path) -> None:
    """Remove a directory tree reliably on Windows even if copied files carried Read-Only attributes."""
    target = Path(path)
    if not target.exists():
        return

    def _on_rm_error(func, failed_path, _exc_info):
        try:
            os.chmod(failed_path, stat.S_IWRITE | stat.S_IREAD)
            func(failed_path)
        except OSError:
            pass

    shutil.rmtree(str(target), onerror=_on_rm_error)


def normalize_col_name(col) -> str:
    """Collapse internal newlines/spaces in column names for reliable matching."""
    return clean_text(col, preserve_newlines=False)


def normalize_customer_key(name) -> str:
    """Normalize customer names (uppercase, collapsed spaces, alias mapping)."""
    cleaned = clean_text(name, preserve_newlines=False).upper()
    if not cleaned or cleaned == "-":
        return ""
    return CUSTOMER_ALIASES.get(cleaned, cleaned)


def split_recipient_customers(noi_nhan) -> list[str]:
    """Split compound recipient fields like 'SPO & CANON THAI' into canonical customer names."""
    raw = clean_text(noi_nhan, preserve_newlines=False)
    if not raw or raw == "-":
        return []
    parts = re.split(r"[&;\n\r]+", raw)
    result = []
    seen = set()
    for part in parts:
        norm = normalize_customer_key(part)
        if norm and norm != "-" and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def split_multi_tokens(val) -> list[str]:
    """Split multi-value cells (MÃ HÀNG, Mã số KH) by &, newline, comma, or semicolon."""
    if isinstance(val, (list, tuple, set)):
        raw_items = [str(x) for x in val]
        raw = "&".join(raw_items)
    else:
        raw = clean_text(val, preserve_newlines=True)
    if not raw or raw == "-":
        return []

    tokens = []
    seen = set()
    for piece in re.split(r"[&\n\r,;]+", raw):
        cleaned = clean_text(piece, preserve_newlines=False)
        if not cleaned or cleaned == "-" or cleaned.lower() in NAN_TOKENS:
            continue
        upper = cleaned.upper()
        if upper not in seen:
            seen.add(upper)
            tokens.append(cleaned)
    return tokens


def normalize_email_addresses(raw_emails) -> str:
    """Normalize one or multiple email addresses into Outlook's '; '-separated format."""
    text = clean_text(raw_emails, preserve_newlines=True)
    if not text:
        return ""
    addrs = []
    seen = set()
    for piece in re.split(r"[;\n\r,]+", text):
        addr = piece.strip()
        if not addr or addr == "-" or addr.lower() in NAN_TOKENS:
            continue
        low = addr.lower()
        if low not in seen:
            seen.add(low)
            addrs.append(addr)
    return "; ".join(addrs)


def format_max_mb(val, default_val: str = "") -> str:
    """Format Max MB cleanly (e.g. '8.0', '3.5', or default_val if empty/invalid)."""
    cleaned = clean_text(val, preserve_newlines=False)
    if not cleaned or cleaned == "-":
        return default_val
    num_match = re.search(r"(\d+(?:\.\d+)?)", cleaned.replace(",", "."))
    if not num_match:
        return default_val
    try:
        num = float(num_match.group(1))
        if num <= 0 or num > 1000:
            return default_val
        return f"{num:.1f}"
    except ValueError:
        return default_val


def standardize_period(period: str) -> str:
    """Normalize Vietnamese/English period labels to MONTH, WEEK, or DAY."""
    return _PERIOD_MAP.get(clean_text(period).lower(), "MONTH")


def is_non_email_special_row(nguon_dl="", yeu_cau="", noi_nhan="") -> bool:
    """Return True for rows excluded from email dispatch (e.g. 'thùng carton' or Nguồn == '-')."""
    recipients = split_recipient_customers(noi_nhan)
    if not recipients:
        return True
    nguon_clean = clean_text(nguon_dl).upper()
    if nguon_clean == "-":
        return True
    yeu_cau_clean = clean_text(yeu_cau).lower()
    if "thùng carton" in yeu_cau_clean or "thung carton" in yeu_cau_clean:
        return True
    return False


def is_skip_pdf_compression_note(yeu_cau="") -> bool:
    """Return True when special note instructs to keep original PDF uncompressed ('ko nén file')."""
    note = clean_text(yeu_cau).lower()
    return any(
        kw in note
        for kw in ("ko nén file", "không nén file", "ko nen file", "khong nen file")
    )


def row_matches_period(
    doi_tuong: str,
    period: str,
    nguon_dl: str = "",
    yeu_cau: str = "",
    noi_nhan: str = "",
) -> bool:
    """Check whether a catalog row belongs to the requested sending period (MONTH, WEEK, DAY)."""
    if is_non_email_special_row(nguon_dl=nguon_dl, yeu_cau=yeu_cau, noi_nhan=noi_nhan):
        return False

    period_code = standardize_period(period)
    allowed_targets = PERIOD_TARGET_TOKENS.get(period_code, frozenset({"MONTH"}))
    target_clean = clean_text(doi_tuong).upper()
    if target_clean in allowed_targets:
        return True

    if period_code == "WEEK" and not target_clean and clean_text(nguon_dl).upper() == "GROUP SESSION":
        return True
    return False


def product_token_matches(token: str, mahang: str = "", ss: str = "") -> bool:
    """
    Match an email MÃ HÀNG token (e.g. '75052' or '74925B' or 'ALL') against Mã hàng / SS.
    Prevents false substring matches against unrelated Part Numbers.
    """
    tok = clean_text(token).upper()
    if not tok:
        return False
    if tok == "ALL":
        return True

    mh = clean_text(mahang).upper()
    if mh:
        if mh == tok:
            return True
        if len(tok) == 5 and len(mh) == 6 and mh[:5] == tok and mh[5].isalpha():
            return True

    ss_u = clean_text(ss).upper()
    if ss_u:
        if ss_u == tok or ss_u.endswith(tok):
            return True
        if len(tok) == 5 and len(ss_u) >= 6 and ss_u[-6:-1] == tok and ss_u[-1].isalpha():
            return True
    return False


def canonicalize_gui_dl_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Rename multi-line Gui_DL column header variants to canonical 'Gui_DL'."""
    if df is None or df.columns.empty:
        return df
    rename_map = {}
    for col in df.columns:
        norm = normalize_col_name(col).lower()
        if "gửi lot dai dien" in norm or "gui lot dai dien" in norm or norm == "gui_dl":
            rename_map[col] = "Gui_DL"
    if rename_map:
        df = df.rename(columns=rename_map)
    return df


def normalize_data_catalog_df(df: pd.DataFrame) -> pd.DataFrame:
    """Clean and normalize a data.csv DataFrame to canonical 10 columns."""
    if df is None or df.empty and df.columns.empty:
        return pd.DataFrame(columns=DATA_CATALOG_COLUMNS)

    work = canonicalize_gui_dl_columns(df.copy())
    col_map = {}
    target_by_norm = {normalize_col_name(c).lower(): c for c in DATA_CATALOG_COLUMNS}
    for col in work.columns:
        norm = normalize_col_name(col).lower()
        if norm in target_by_norm:
            col_map[col] = target_by_norm[norm]
    if col_map:
        work = work.rename(columns=col_map)

    for col in DATA_CATALOG_COLUMNS:
        if col not in work.columns:
            work[col] = ""
    work = work[DATA_CATALOG_COLUMNS].copy()

    multiline_cols = {"Yêu cầu đặc biệt khi gửi dữ liệu"}
    for col in DATA_CATALOG_COLUMNS:
        preserve_nl = col in multiline_cols
        work[col] = work[col].map(lambda v, p=preserve_nl: clean_text(v, preserve_newlines=p))

    work["SS"] = work["SS"].str.upper()
    work["Mã hàng"] = work["Mã hàng"].str.upper()
    work["MSKH"] = work["MSKH"].str.upper()
    work["Đối tượng gửi dữ liệu"] = work["Đối tượng gửi dữ liệu"].str.upper()
    work["Nguồn dữ liệu"] = work["Nguồn dữ liệu"].str.upper()

    def _norm_noi_nhan(raw_val: str) -> str:
        val = clean_text(raw_val)
        if not val or val == "-":
            return val
        parts = split_recipient_customers(val)
        return " & ".join(parts) if parts else val.upper()

    work["Nơi nhận dữ liệu"] = work["Nơi nhận dữ liệu"].map(_norm_noi_nhan)
    work["DUNG LƯỢNG 1 LẦN GỬI"] = work["DUNG LƯỢNG 1 LẦN GỬI"].map(
        lambda v: format_max_mb(v, default_val="")
    )

    non_empty_mask = (
        (work["SS"] != "")
        | (work["Mã hàng"] != "")
        | (work["MSKH"] != "")
    )
    work = work[non_empty_mask].drop_duplicates(
        subset=["SS", "Mã hàng", "MSKH", "Đối tượng gửi dữ liệu", "Nơi nhận dữ liệu"],
        keep="last",
    ).reset_index(drop=True)
    return work


def normalize_email_catalog_df(
    df: pd.DataFrame,
    data_df: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """
    Clean and normalize an email.csv DataFrame (7 columns), syncing Max MB and fixing known aliases/typos.
    Returns (normalized_email_df, list_of_applied_fixes).
    """
    fixes: list[str] = []
    if df is None or (df.empty and df.columns.empty):
        return pd.DataFrame(columns=EMAIL_CATALOG_COLUMNS), fixes

    work = df.copy()
    target_by_norm = {normalize_col_name(c).lower(): c for c in EMAIL_CATALOG_COLUMNS}
    col_map = {}
    for col in work.columns:
        norm = normalize_col_name(col).lower()
        if norm in target_by_norm:
            col_map[col] = target_by_norm[norm]
    if col_map:
        work = work.rename(columns=col_map)

    for col in EMAIL_CATALOG_COLUMNS:
        if col not in work.columns:
            work[col] = ""
    work = work[EMAIL_CATALOG_COLUMNS].copy()

    for col in EMAIL_CATALOG_COLUMNS:
        preserve_nl = col in {"Nội dung gửi mail", "Mã số KH", "MÃ HÀNG"}
        work[col] = work[col].map(lambda v, p=preserve_nl: clean_text(v, preserve_newlines=p))

    mb_lookup: dict[str, str] = {}
    customer_mskh_in_data: dict[str, set[str]] = {}
    if data_df is not None and not data_df.empty:
        for _, drow in data_df.iterrows():
            mb_val = format_max_mb(drow.get("DUNG LƯỢNG 1 LẦN GỬI", ""))
            mskh_val = clean_text(drow.get("MSKH", "")).upper()
            for cust in split_recipient_customers(drow.get("Nơi nhận dữ liệu", "")):
                if mb_val and cust not in mb_lookup:
                    mb_lookup[cust] = mb_val
                if mskh_val and mskh_val != "-":
                    customer_mskh_in_data.setdefault(cust, set()).add(mskh_val)

    cleaned_rows = []
    for _, row in work.iterrows():
        raw_kh = row["Tên KH"]
        norm_kh = normalize_customer_key(raw_kh)
        if not norm_kh and not clean_text(row["Địa chỉ gửi mail"]):
            continue
        if raw_kh and raw_kh != norm_kh:
            fixes.append(f"Chuẩn hóa Tên KH: {raw_kh!r} -> {norm_kh!r}")

        ma_tokens = split_multi_tokens(row["MÃ HÀNG"])
        ma_hang_clean = " & ".join(t.upper() for t in ma_tokens)

        cat_clean = clean_text(row["CategoryEmail"]) or "1"
        if re.fullmatch(r"\d+\.0+", cat_clean):
            cat_clean = cat_clean.split(".", 1)[0]

        mskh_tokens = [t.upper() for t in split_multi_tokens(row["Mã số KH"])]
        # Auto-heal known typo ADVICS 192005 -> 192055 when verified against data_df or catalog standard
        if norm_kh == "ADVICS" and "192005" in mskh_tokens:
            data_mskhs = customer_mskh_in_data.get("ADVICS", {"192055"})
            if "192055" in data_mskhs and "192005" not in data_mskhs:
                mskh_tokens = ["192055" if t == "192005" else t for t in mskh_tokens]
                fixes.append("Chuẩn hóa Mã số KH ADVICS: '192005' -> '192055'")
        mskh_clean = "\n".join(mskh_tokens)

        email_clean = normalize_email_addresses(row["Địa chỉ gửi mail"])
        noi_dung_clean = clean_text(row["Nội dung gửi mail"], preserve_newlines=True)

        max_mb_clean = format_max_mb(row["Max MB"])
        if not max_mb_clean:
            max_mb_clean = mb_lookup.get(norm_kh, "8.0")
            if norm_kh in mb_lookup:
                fixes.append(f"Đồng bộ Max MB cho {norm_kh}: {max_mb_clean} MB")

        cleaned_rows.append(
            {
                "MÃ HÀNG": ma_hang_clean,
                "Tên KH": norm_kh,
                "CategoryEmail": cat_clean,
                "Mã số KH": mskh_clean,
                "Địa chỉ gửi mail": email_clean,
                "Nội dung gửi mail": noi_dung_clean,
                "Max MB": max_mb_clean,
            }
        )

    result_df = pd.DataFrame(cleaned_rows, columns=EMAIL_CATALOG_COLUMNS)
    if not result_df.empty:
        result_df = result_df.drop_duplicates(
            subset=["Tên KH", "CategoryEmail", "MÃ HÀNG", "Mã số KH"],
            keep="last",
        ).reset_index(drop=True)
    return result_df, fixes


def build_email_json_dict(email_df: pd.DataFrame) -> dict:
    """Build clean email.json dictionary from email_df without any 'nan' strings."""
    json_dict = {}
    if email_df is None or email_df.empty:
        return json_dict

    for idx, row in email_df.iterrows():
        ten_kh = normalize_customer_key(row.get("Tên KH", ""))
        category = clean_text(row.get("CategoryEmail", "")) or "1"
        if re.fullmatch(r"\d+\.0+", category):
            category = category.split(".", 1)[0]
        if not ten_kh:
            continue

        mskh_tokens = [t.upper() for t in split_multi_tokens(row.get("Mã số KH", ""))]
        ma_so_kh = "\n".join(mskh_tokens)
        dia_chi = normalize_email_addresses(row.get("Địa chỉ gửi mail", ""))
        noi_dung = clean_text(row.get("Nội dung gửi mail", ""), preserve_newlines=True)
        max_mb = format_max_mb(row.get("Max MB", ""), default_val="8.0")

        ma_tokens = [t.upper() for t in split_multi_tokens(row.get("MÃ HÀNG", ""))]
        ma_list = ma_tokens if ma_tokens else ["ALL"]

        key = f"{ten_kh}|{category}|{ma_so_kh}|{dia_chi}|{idx}"
        json_dict[key] = {
            "Tên KH": ten_kh,
            "MÃ HÀNG": ma_list,
            "CategoryEmail": category,
            "Mã số KH": ma_so_kh,
            "Địa chỉ gửi mail": dia_chi,
            "Nội dung gửi mail": noi_dung,
            "Max MB": max_mb,
        }
    return json_dict


def audit_catalog_consistency(data_df: pd.DataFrame, email_df: pd.DataFrame) -> dict:
    """Cross-check active customers and MSKH between data_df and email_df."""
    active_customers: set[str] = set()
    data_mskh_by_customer: dict[str, set[str]] = {}

    if data_df is not None and not data_df.empty:
        for _, row in data_df.iterrows():
            nguon = row.get("Nguồn dữ liệu", "")
            yeu_cau = row.get("Yêu cầu đặc biệt khi gửi dữ liệu", "")
            noi_nhan = row.get("Nơi nhận dữ liệu", "")
            doi_tuong = clean_text(row.get("Đối tượng gửi dữ liệu", "")).upper()
            if is_non_email_special_row(nguon_dl=nguon, yeu_cau=yeu_cau, noi_nhan=noi_nhan):
                continue
            if not doi_tuong and clean_text(nguon).upper() not in ("GROUP SESSION", "MAP", "KJS"):
                continue
            mskh = clean_text(row.get("MSKH", "")).upper()
            for cust in split_recipient_customers(noi_nhan):
                active_customers.add(cust)
                if mskh and mskh != "-":
                    data_mskh_by_customer.setdefault(cust, set()).add(mskh)

    email_customers: set[str] = set()
    mskh_warnings: list[str] = []
    if email_df is not None and not email_df.empty:
        for _, erow in email_df.iterrows():
            kh = normalize_customer_key(erow.get("Tên KH", ""))
            if not kh:
                continue
            email_customers.add(kh)
            em_mskhs = [t.upper() for t in split_multi_tokens(erow.get("Mã số KH", ""))]
            known_mskhs = data_mskh_by_customer.get(kh, set())
            for em_m in em_mskhs:
                if known_mskhs and em_m not in known_mskhs:
                    mskh_warnings.append(
                        f"KH '{kh}' (Cat {erow.get('CategoryEmail', '')}) có Mã số KH '{em_m}' không khớp với Data ({sorted(known_mskhs)})"
                    )

    missing_email_customers = sorted(active_customers - email_customers)
    return {
        "active_customers": sorted(active_customers),
        "email_customers": sorted(email_customers),
        "missing_email_customers": missing_email_customers,
        "mskh_warnings": mskh_warnings,
    }


def read_csv_with_fallback(path, encodings=DEFAULT_ENCODINGS, **kwargs) -> pd.DataFrame:
    """Read a CSV file trying multiple encodings in sequence (defaults to string mode)."""
    read_kwargs = {"dtype": str, "keep_default_na": False}
    read_kwargs.update(kwargs)
    read_kwargs.pop("encoding", None)

    last_error = None
    for encoding in encodings:
        try:
            return pd.read_csv(path, encoding=encoding, **read_kwargs)
        except Exception as exc:
            last_error = exc
            logger.debug("CSV read failed for %s with encoding %s: %s", path, encoding, exc)

    if last_error is not None:
        raise last_error
    raise ValueError(f"Could not read CSV file {path}: no encodings provided.")


def read_txt_with_fallback(
    path,
    encodings=("utf-8-sig", "utf-16", "cp1258", "cp1252", "latin1", "utf-8"),
    separators=("\t", ",", ";", "|"),
    header: int | None = 0,
    nrows: int | None = None,
) -> pd.DataFrame | None:
    """Read a delimited text file as clean strings trying encoding/separator pairs."""
    txt_path = Path(path)
    if not txt_path.is_file():
        return None

    for encoding in encodings:
        for sep in separators:
            try:
                df = pd.read_csv(
                    txt_path,
                    sep=sep,
                    encoding=encoding,
                    header=header,
                    nrows=nrows,
                    dtype=str,
                    keep_default_na=False,
                    engine="python",
                    on_bad_lines="warn",
                )
                if len(df.columns) > 1:
                    logger.info(
                        "Read delimited file %s with sep=%r encoding=%s (%d rows)",
                        txt_path,
                        sep,
                        encoding,
                        len(df),
                    )
                    return df
            except Exception as exc:
                logger.debug(
                    "Delimited read failed for %s (encoding=%s, sep=%r): %s",
                    txt_path,
                    encoding,
                    sep,
                    exc,
                )
                continue

    return None


def get_excel_sheet_names(path) -> list[str]:
    """Return sheet names for an Excel workbook (.xlsx, .xlsm, .xls, .xlsb)."""
    file_path = Path(path)
    ext = file_path.suffix.lower()
    engine = "pyxlsb" if ext == ".xlsb" else None
    with pd.ExcelFile(file_path, engine=engine) as xl:
        return list(xl.sheet_names)


def read_tabular_file(
    path,
    sheet_name=0,
    header=0,
    nrows: int | None = None,
) -> pd.DataFrame:
    """
    Universal string-preserving reader for .xlsx, .xlsm, .xls, .xlsb, .csv, and .txt files.
    Never converts leading-zero codes into integers or empty cells into 'nan'.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file: {file_path}")

    ext = file_path.suffix.lower()
    if ext in (".xlsx", ".xlsm", ".xls", ".xlsb"):
        engine = "pyxlsb" if ext == ".xlsb" else None
        df = pd.read_excel(
            file_path,
            sheet_name=sheet_name,
            header=header,
            nrows=nrows,
            dtype=str,
            keep_default_na=False,
            engine=engine,
        )
        return df.fillna("")

    if ext == ".txt":
        df_txt = read_txt_with_fallback(file_path, header=header, nrows=nrows)
        if df_txt is None:
            raise ValueError(f"Không thể nhận diện định dạng cột của file TXT: {file_path}")
        return df_txt.fillna("")

    # Default CSV (also fallback to ; / \t / | delimiter probing when comma yields 1 column)
    df_csv = read_csv_with_fallback(
        file_path,
        header=header,
        nrows=nrows,
        dtype=str,
        keep_default_na=False,
        low_memory=False,
    )
    if len(df_csv.columns) <= 1:
        sample_probe = str(df_csv.columns[0]) if header is not None else ""
        if not df_csv.empty:
            sample_probe += " " + str(df_csv.iloc[0, 0])
        if ext != ".csv" or any(sep in sample_probe for sep in (";", "\t", "|")):
            df_alt = read_txt_with_fallback(
                file_path,
                separators=(";", "\t", "|", ","),
                header=header,
                nrows=nrows,
            )
            if df_alt is not None and len(df_alt.columns) > 1:
                return df_alt.fillna("")
    return df_csv.fillna("")


def load_json_safe(path, default=None):
    """Load JSON safely with UTF-8 encoding, returning a copy of default on missing/invalid file."""
    fallback = {} if default is None else default
    json_path = Path(path)
    if not json_path.is_file():
        return copy.deepcopy(fallback)
    try:
        with json_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
            return copy.deepcopy(fallback) if data is None else data
    except Exception as exc:
        logger.warning("Failed to load JSON %s: %s", json_path, exc)
        return copy.deepcopy(fallback)


def save_json_safe(path, data, indent=2):
    """Write JSON safely with UTF-8 encoding and ensure_ascii=False."""
    json_path = Path(path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=indent)
