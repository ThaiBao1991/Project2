# -*- coding: utf-8 -*-
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parent.parent
for _p in (_ROOT, _ROOT / "app" / "core", _ROOT / "app" / "oe", _ROOT / "app" / "qa"):
    _sp = str(_p)
    if _sp not in sys.path:
        sys.path.insert(0, _sp)
