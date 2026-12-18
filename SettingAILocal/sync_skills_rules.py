#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Forwarding wrapper to SharedAIHub/tools/hub_doctor.py (replaces conflict-broken sync script)."""

import pathlib
import subprocess
import sys

DOCTOR = pathlib.Path(r"C:\Users\games\Desktop\Project\Python\Python MyWork\SharedAIHub\tools\hub_doctor.py")

if __name__ == "__main__":
    raise SystemExit(subprocess.call([sys.executable, "-B", "-X", "utf8", str(DOCTOR), *sys.argv[1:]]))
