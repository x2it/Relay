# -*- mode: python ; coding: utf-8 -*-
# 目录版（onedir）打包：不做自解压，启动更快，也不会出现 onefile 解压失败（zlib -11）的问题
import os

_engine = []
for _n in ('bin/sing-box.exe', 'bin/sing-box'):
    if os.path.exists(_n):
        _engine.append((_n, 'bin'))

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/Relay.ico', 'assets'),
           ('console/web', 'console/web')] + _engine,
    hiddenimports=['bs4', 'soupsieve', 'requests', 'urllib3', 'pystray', 'pystray._win32', 'PIL.Image', 'PIL.ImageDraw', 'segno'],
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
    [],
    exclude_binaries=True,
    name='Relay',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/Relay.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Relay',
)
