"""Assemble native executables and PDFium. Python is a build tool only."""
import os
from importlib.metadata import distribution
from pathlib import Path
from shutil import copy2
import sys

root = Path(__file__).resolve().parents[1]
worker = root / 'build/native-package/worker'
suffix = '.exe' if os.name == 'nt' else ''
lib = {'win32': 'pdfium.dll', 'linux': 'libpdfium.so', 'darwin': 'libpdfium.dylib'}[sys.platform]
dist = distribution('pypdfium2')
files = {
    'smartbox-' + name + suffix: root / 'native' / name / 'target/release' / ('smartbox-' + name + suffix)
    for name in ('service', 'parser')
}
if os.name == 'nt':
    deps = root / 'build/ff'
    ff = deps / 'ffmpeg-9.1'
    files['smartbox-video.exe'] = ff / 'ffmpeg.exe'
    files['video-licenses/FFmpeg-LGPL.txt'] = ff / 'COPYING.LGPLv2.1'
    for notice in ('COPYING', 'PATENTS'):
        files['video-licenses/dav1d-' + notice + '.txt'] = deps / 'ucrt64/share/licenses/dav1d' / notice
    files['video-licenses/build-video.ps1'] = root / 'native/build-video.ps1'
    files['video-licenses/build-video.sh'] = root / 'native/build-video.sh'
    files['video-licenses/SOURCES.txt'] = root / 'native/video-sources.txt'
if sys.platform == 'darwin':
    ff = root / 'build/ffmpeg-9.1'
    files['smartbox-video'] = ff / 'ffmpeg'
    files['video-licenses/FFmpeg-LGPL.txt'] = ff / 'COPYING.LGPLv2.1'
    files['video-licenses/build-video-macos.sh'] = root / 'native/build-video-macos.sh'
    files['video-licenses/SOURCES.txt'] = root / 'native/macos/video-sources.txt'
files[lib] = Path(dist.locate_file('pypdfium2_raw/' + lib))
for item in dist.files or []:
    parts = item.parts
    if len(parts) > 2 and parts[0].endswith('.dist-info') and parts[1] == 'licenses':
        files[Path('pdfium-licenses', *parts[2:])] = Path(dist.locate_file(item))
if not any(Path(k).parts[0]=="pdfium-licenses" for k in files):
    raise RuntimeError('Missing PDFium licenses')
worker.mkdir(parents=True, exist_ok=True)
expected = {Path(name).parts[0] for name in files}
if sys.platform == 'darwin':
    expected.add('smartbox-ocr')
if any(p.name not in expected for p in worker.iterdir()):
    raise RuntimeError('Unexpected files in native worker staging directory')
for name, src in files.items():
    dest = worker / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    copy2(src, dest)
print(f'Native worker staged with PDFium from pypdfium2 {dist.version}')
