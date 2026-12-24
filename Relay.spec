# -*- mode: python ; coding: utf-8 -*-
# 单文件版（onefile）打包：一个 exe 直接分发。
# 注意：内核（bin/sing-box）与 console/web 必须一起打进来，否则打包版会丢 Web 控制台。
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
    hiddenimports=['bs4', 'soupsieve', 'requests', 'urllib3',
                   'pystray', 'pystray._win32', 'PIL.Image', 'PIL.ImageDraw', 'segno'],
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
