# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

from pathlib import Path
import sys
root=Path(SPECPATH).parent
datas = [(str(root/'smartbox/index.sql'), 'smartbox'),
         (str(root/'web'), 'web'),
         (str(root/'skills/file-understanding'), 'skills/file-understanding')]
ext='smartbox_engine.so' if sys.platform=='darwin' else 'smartbox_engine.pyd'
binaries = [(str(root/'build'/'engine'/ext), '.')]
hiddenimports = []
tmp_ret = collect_all('pypdf')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('docx')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('openpyxl')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    [str(root/'desktop/service.py')],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['onnxruntime'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,


    [], exclude_binaries=True,
    name='smartbox-service',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# The two entry points share packaged modules and DLLs, but not a process.
assert Path(a.scripts[-1][1]).name == 'service.py'
parser_exe = EXE(pyz, list(a.scripts[:-1])+[('parser_entry',str(root/'desktop/parser_entry.py'),'PYSOURCE')],
                 [], exclude_binaries=True, name='smartbox-parser', console=True, upx=False)
coll = COLLECT(exe, parser_exe, a.binaries, a.datas, strip=False, upx=False, name='worker')

