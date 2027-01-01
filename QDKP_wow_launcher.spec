# -*- mode: python ; coding: utf-8 -*-
import os

import lupa
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

# pystray and PIL are imported lazily by tray.py (system tray icon).
hiddenimports = collect_submodules("pystray") + ["PIL.Image", "PIL.ImageDraw"]

# Pillow references numpy only in optional array helpers; excluding it keeps the
# exe small (numpy + its MKL runtime would add ~190 MB).
excludes = ["numpy", "scipy", "matplotlib", "pandas"]

# lupa loads its Lua runtime modules dynamically (lua54.cpXY-win_amd64.pyd)
# via os.listdir(package_dir), so copy the package .pyd files next to it.
_lupa_dir = os.path.dirname(lupa.__file__)
binaries = [
    (os.path.join(_lupa_dir, name), "lupa")
    for name in os.listdir(_lupa_dir)
    if name.lower().endswith((".pyd", ".dll"))
]
binaries += collect_dynamic_libs("lupa")

_icon = os.path.join("assets", "QDKP_wow_launcher.ico")
_icon = _icon if os.path.isfile(_icon) else None
datas = [(_icon, "assets")] if _icon else []

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="QDKP_wow_launcher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=_icon,
)
