# -*- coding: utf-8 -*-
"""Quản lý đường dẫn chuẩn của dự án JobDetail (độc lập với thư mục chạy lệnh)."""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = ROOT_DIR / "app"
CORE_DIR = APP_DIR / "core"
OE_DIR = APP_DIR / "oe"
QA_DIR = APP_DIR / "qa"
DOCS_DIR = ROOT_DIR / "docs"
OE_DOCS_DIR = DOCS_DIR / "oe"
PROFILE_DOCS_DIR = DOCS_DIR / "profile"
CADIVI_QA_DIR = ROOT_DIR / "CADIVI_QA"
CV_DIR = ROOT_DIR / "cv"
CV_HUB_PATH = CV_DIR / "CV_Studio_Hub.html"
DB_PATH = ROOT_DIR / "job_detail.db"


def setup_sys_path():
    """Đảm bảo có thể import trực tiếp các module trong app/core, app/oe, app/qa và root."""
    for p in (ROOT_DIR, CORE_DIR, OE_DIR, QA_DIR):
        sp = str(p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
