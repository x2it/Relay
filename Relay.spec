# -*- mode: python ; coding: utf-8 -*-
import os


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    # 内核随包分发：bin/ 下存在 sing-box(.exe) 就打进去，运行时从 _MEIPASS 找
_engine = []
for _n in ('bin/sing-box.exe', 'bin/sing-box'):
    if os.path.exists(_n):
        _engine.append((_n, 'bin'))
datas=[('assets/Relay.ico', 'assets')] + _engine,
    hiddenimports=['bs4', 'soupsieve', 'requests', 'urllib3'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Relay',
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
    icon=['assets/Relay.ico'],
)
