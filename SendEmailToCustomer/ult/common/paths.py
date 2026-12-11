from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import sys


_LOGGER_BASE_NAME = "SendEmailToCustomer"
_logging_configured = False
_devnull_streams = []

# Whitelist các file cấu hình / danh mục chuẩn được chép từ bundle ra cạnh .exe lần đầu
SEEDED_DATASETC_FILES = (
    ("config", "ConfigSendEmail.json"),
    ("config", "ConfigMontlyData.json"),
    ("data.csv",),
    ("Email", "email.csv"),
    ("Email", "email.json"),
    ("dataMontlydata", "dataMontly.csv"),
)

RUNTIME_DATASETC_DIRS = (
    ("config",),
    ("Email",),
    ("dataMontlydata",),
    ("dataMontlydata", "Check"),
    ("DATA_customer_time",),
    ("Data by classification",),
    ("ZipFile",),
    ("logs",),
)


def is_frozen() -> bool:
    """Return True when running from a frozen PyInstaller executable."""
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """Return writable application root directory (EXE dir when frozen, else repo root)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_bundle_dir() -> Path:
    """Return read-only bundled resource directory (_MEIPASS when frozen, else app dir)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass).resolve()
    return get_app_dir()


def get_datasetc_dir(*parts: str) -> Path:
    """Return path inside external writable DATASETC directory under get_app_dir()."""
    return get_app_dir().joinpath("DATASETC", *parts)


def get_asset_path(*parts: str) -> Path:
    """Resolve an asset path, preferring external app dir and falling back to bundle dir."""
    app_candidate = get_app_dir().joinpath(*parts)
    if app_candidate.exists():
        return app_candidate
    bundle_candidate = get_bundle_dir().joinpath(*parts)
    if bundle_candidate.exists():
        return bundle_candidate
    return app_candidate


def configure_stdio_utf8() -> None:
    """Ensure stdio streams exist (--noconsole) and use UTF-8 encoding (Windows console)."""
    if sys.stdout is None:
        stream_out = open(os.devnull, "w", encoding="utf-8")
        _devnull_streams.append(stream_out)
        sys.stdout = stream_out
    elif hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if sys.stderr is None:
        stream_err = open(os.devnull, "w", encoding="utf-8")
        _devnull_streams.append(stream_err)
        sys.stderr = stream_err
    elif hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def setup_logging() -> logging.Logger:
    """Configure UTF-8 rotating file logging and guard None stdio in --noconsole builds."""
    global _logging_configured

    configure_stdio_utf8()

    logger = logging.getLogger(_LOGGER_BASE_NAME)
    if _logging_configured and logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        try:
            log_file = get_datasetc_dir("logs", "app.log")
            log_file.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(
                log_file,
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            formatter = logging.Formatter(
                "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
            handler.setFormatter(formatter)
            logger.addHandler(handler)
        except OSError:
            logger.addHandler(logging.NullHandler())

    _logging_configured = True
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the application logger hierarchy."""
    setup_logging()
    if not name:
        return logging.getLogger(_LOGGER_BASE_NAME)
    if name == _LOGGER_BASE_NAME or name.startswith(f"{_LOGGER_BASE_NAME}."):
        return logging.getLogger(name)
    return logging.getLogger(f"{_LOGGER_BASE_NAME}.{name}")


def ensure_runtime_assets() -> Path:
    """Ensure writable DATASETC directories, whitelisted catalog files, and logo exist."""
    logger = get_logger(__name__)
    app_dir = get_app_dir()
    target_datasetc = get_datasetc_dir()

    try:
        target_datasetc.mkdir(parents=True, exist_ok=True)
        for sub_parts in RUNTIME_DATASETC_DIRS:
            target_datasetc.joinpath(*sub_parts).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Could not create DATASETC directory %s: %s", target_datasetc, exc)
        return target_datasetc

    if is_frozen():
        bundle_dir = get_bundle_dir()
        src_datasetc = bundle_dir / "DATASETC"
        if src_datasetc.is_dir():
            for rel_parts in SEEDED_DATASETC_FILES:
                src_file = src_datasetc.joinpath(*rel_parts)
                dst_file = target_datasetc.joinpath(*rel_parts)
                if src_file.is_file() and not dst_file.exists():
                    try:
                        dst_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_file, dst_file)
                    except OSError as exc:
                        logger.warning("Could not seed DATASETC file %s: %s", dst_file, exc)

        src_logo = bundle_dir / "CollecterData" / "LogoMabuchiWhite.png"
        dst_logo = app_dir / "CollecterData" / "LogoMabuchiWhite.png"
        if src_logo.is_file() and not dst_logo.exists():
            try:
                dst_logo.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_logo, dst_logo)
            except OSError as exc:
                logger.warning("Could not copy bundled logo to %s: %s", dst_logo, exc)

    return target_datasetc
