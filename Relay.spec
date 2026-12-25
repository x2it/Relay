# -*- mode: python ; coding: utf-8 -*-
# 单文件版（onefile）打包：一个 exe 直接分发。
# 注意：内核（bin/sing-box）与 console/web 必须一起打进来，否则打包版会丢 Web 控制台。
import os

# exe 的「文件版本 / 产品版本」必须与 config.APP_VERSION 同源。
# 以前只设了 name，Windows 属性里版本一栏是空的，用户对着「关于」里的 3.6.x
# 与属性里的空白，自然得出「版本号对不上」的结论。这里在打包时现生成。
def _write_version_info():
    from config import APP_VERSION
    parts = [int(x) for x in (APP_VERSION.split(".") + ["0", "0", "0"])[:4]
             if x.isdigit()]
    tup = tuple(parts[:4] + [0] * (4 - len(parts[:4])))
    txt = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080404B0', [
        StringStruct('CompanyName', 'w3b.pub'),
        StringStruct('FileDescription', 'Relay 一键接通 · 智能选路'),
        StringStruct('FileVersion', '{APP_VERSION}'),
        StringStruct('InternalName', 'Relay'),
        StringStruct('OriginalFilename', 'Relay.exe'),
        StringStruct('ProductName', 'Relay'),
        StringStruct('ProductVersion', '{APP_VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    with open(os.path.join("build", "version_info.txt"), "w",
              encoding="utf-8") as f:
        f.write(txt)
    return os.path.join("build", "version_info.txt")


os.makedirs("build", exist_ok=True)
_verfile = _write_version_info()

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
    version=_verfile,
)
