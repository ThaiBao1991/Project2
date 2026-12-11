# -*- mode: python ; coding: utf-8 -*-
import os

block_cipher = None

# Whitelist chính xác các file danh mục & cấu hình chuẩn (tuyệt đối không nhúng ZipFile/, logs/, Data by classification/)
WHITELIST_ASSETS = [
    ('DATASETC/config/ConfigSendEmail.json', 'DATASETC/config'),
    ('DATASETC/config/ConfigMontlyData.json', 'DATASETC/config'),
    ('DATASETC/data.csv', 'DATASETC'),
    ('DATASETC/Email/email.csv', 'DATASETC/Email'),
    ('DATASETC/Email/email.json', 'DATASETC/Email'),
    ('DATASETC/dataMontlydata/dataMontly.csv', 'DATASETC/dataMontlydata'),
    ('CollecterData/LogoMabuchiWhite.png', 'CollecterData'),
]

datas = [
    (src, dst)
    for src, dst in WHITELIST_ASSETS
    if os.path.isfile(src)
]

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
        'xlrd',
        'pyxlsb',
        'fitz',
        'pymupdf',
        'PIL',
        'ult',
        'ult.common',
        'ult.common.paths',
        'ult.common.io_utils',
        'ult.common.ui_utils',
        'ult.common.excel_studio',
        'ult.common.catalog_sync',
        'ult.common.admin_auth',
        'ult.common.pipeline',
        'ult.common.flow_designer',
        'ult.SendEmail',
        'ult.SendEmail.Guidle',
        'ult.SendEmail.Guidle.config',
        'ult.SendEmail.Guidle.data',
        'ult.SendEmail.Guidle.gui',
        'ult.SendEmail.Guidle.state',
        'ult.SendEmail.File',
        'ult.SendEmail.File.email',
        'ult.SendEmail.File.Data',
        'ult.SendEmail.File.Data.file_data',
        'ult.FileMontlyData',
        'ult.FileMontlyData.Guidle',
        'ult.FileMontlyData.Guidle.GuiMontlyData',
        'ult.FileMontlyData.Guidle.stateMontly',
        'ult.FileMontlyData.File',
        'ult.FileMontlyData.File.file_data_montlydata',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=['xlwings', 'PyPDF2', 'matplotlib', 'scipy', 'pytest'],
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
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name='MonthlyDataApp',
)
