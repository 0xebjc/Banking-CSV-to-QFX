# PyInstaller spec — produces a single-file Windows .exe from app.py.
# Used by build.bat (Windows) and the GitHub Actions workflow.
#
# Run with:   pyinstaller BankingCSVtoQFX.spec

# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ["src/app.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    # convert.py imports parsers/{bofa_credit,usaa,usbank}.py dynamically
    # via banks.py. PyInstaller's import scanner usually picks these up,
    # but we list them explicitly so a stripped-down build doesn't miss them.
    hiddenimports=[
        "parsers.bofa_credit",
        "parsers.usaa",
        "parsers.usbank",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="BankingCSVtoQFX",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,             # no console window — pure GUI app
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
