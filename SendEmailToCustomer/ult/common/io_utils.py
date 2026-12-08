from __future__ import annotations

import copy
import json
from pathlib import Path
import pandas as pd

from ult.common.paths import get_logger

logger = get_logger(__name__)

DEFAULT_ENCODINGS = ("utf-8-sig", "utf-8", "latin1", "iso-8859-1", "utf-16")

_PERIOD_MAP = {
    "tháng": "MONTH",
    "tuần": "WEEK",
    "ngày": "DAY",
    "month": "MONTH",
    "week": "WEEK",
    "day": "DAY",
}


def standardize_period(period: str) -> str:
    """Normalize Vietnamese/English period labels to MONTH, WEEK, or DAY."""
    return _PERIOD_MAP.get(str(period).strip().lower(), "MONTH")


def read_csv_with_fallback(path, encodings=DEFAULT_ENCODINGS, **kwargs) -> pd.DataFrame:
    """Read a CSV file trying multiple encodings in sequence."""
    read_kwargs = dict(kwargs)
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
    encodings=("utf-8-sig", "utf-16", "latin1", "utf-8"),
    separators=("\t", ",", ";"),
) -> pd.DataFrame | None:
    """Read a delimited text file trying encoding/separator pairs; returns None if unreadable."""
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
                    engine="python",
                    on_bad_lines="warn",
                )
                if len(df.columns) > 1:
                    logger.info(
                        "Read TXT file %s with sep=%r encoding=%s (%d rows)",
                        txt_path,
                        sep,
                        encoding,
                        len(df),
                    )
                    return df
            except Exception as exc:
                logger.debug(
                    "TXT read failed for %s (encoding=%s, sep=%r): %s",
                    txt_path,
                    encoding,
                    sep,
                    exc,
                )
                continue

    return None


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
