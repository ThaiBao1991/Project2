#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Forwarding launcher to SharedAIHub/SkillRuleApp.py (Python 3.14 Tcl 9.0 safe)."""

import pathlib
import subprocess
import sys

APP = pathlib.Path(r"C:\Users\games\Desktop\Project\Python\Python MyWork\SharedAIHub\SkillRuleApp.py")

if __name__ == "__main__":
    raise SystemExit(subprocess.call([sys.executable, "-B", "-X", "utf8", str(APP), *sys.argv[1:]]))
