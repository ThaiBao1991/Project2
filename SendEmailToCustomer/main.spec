# -*- mode: python ; coding: utf-8 -*-
import os

block_cipher = None

datas = []
if os.path.exists('DATASETC'):
    datas.append(('DATASETC', 'DATASETC'))
if os.path.exists('CollecterData'):
    datas.append(('CollecterData', 'CollecterData'))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[
        'win32com',
        'win32com.client',
        'win32timezone',
        'pythoncom',
        'pywintypes',
        'openpyxl',
        'xlwings',
        'PyPDF2',
        'PIL',
        'ult.common',
        'ult.common.paths',
        'ult.common.io_utils',
        'ult.common.ui_utils',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MonthlyDataApp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    name='MonthlyDataApp',
)
