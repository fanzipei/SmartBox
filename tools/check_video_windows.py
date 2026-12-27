"""Offline comparison of Windows and bundled decoders with generated clips."""
from pathlib import Path
import argparse
import base64
from io import BytesIO
import json
import os
import subprocess
import tempfile

import av
from PIL import Image, ImageDraw, ImageFont


def generate(folder):
    pic = Image.new('RGB', (800, 320), 'white')
    ImageDraw.Draw(pic).text((35, 95), 'SMARTBOX 2026', fill='black', font=ImageFont.truetype('arial.ttf', 72))
    for name, codec, pix, opts in [
        ('H264.mp4', 'libx264', 'yuv420p', dict(preset='ultrafast')),
        ('HEVC.mp4', 'libx265', 'yuv420p', {'preset':'ultrafast','x265-params':'pools=1:log-level=error'}),
        ('VP9.webm', 'libvpx-vp9', 'yuv420p', {'deadline':'realtime'}),
        ('AV1.mkv', 'libsvtav1', 'yuv420p', {'preset':'12','svtav1-params':'lp=1'}),
        ('无损 FFV1.mkv', 'ffv1', 'yuv420p', {}),
        ('ProRes.mov', 'prores_ks', 'yuv422p10le', {}),
        ('MJPEG.avi', 'mjpeg', 'yuvj420p', {}),
        ('WMV2.wmv', 'wmv2', 'yuv420p', {}),
    ]:
        path = folder / name
        with av.open(str(path), 'w') as output:
            track = output.add_stream(codec, rate=2)
            track.width, track.height = pic.size
            track.pix_fmt = pix
            track.options = opts
            track.thread_count = 1
            for packet in track.encode(av.VideoFrame.from_image(pic)) + track.encode():
                output.mux(packet)
        yield path


def run(worker, path, force=False):
    dest = path.with_suffix('.json')
    dest.unlink(missing_ok=True)
    args = [worker.resolve() / 'smartbox-parser.exe', '--extract-file', path, '--extract-output', dest]
    if force:
        args.append('--bundled-video-only')
    result = subprocess.run(args, cwd=path.parent, timeout=75, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or not dest.exists():
        return 'exit', False
    data = json.loads(dest.read_text(encoding='utf8'))
    if not data.get('ocr_frame'):
        return 'unreadable', False
    with Image.open(BytesIO(base64.b64decode(data['ocr_frame']))) as pic:
        assert pic.format == 'JPEG' and max(pic.size) <= 1280
        pic.verify()
    return data.get('decoder', 'system'), '2026' in data['text']


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--worker', type=Path, default=Path('build/native-package/worker'))
    cli.add_argument('--old', type=Path)
    args = cli.parse_args()
    os.environ['SVT_LOG'] = '0'
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        failures = []
        for path in generate(folder):
            old = run(args.old, path) if args.old else None
            new = run(args.worker, path)
            forced = run(args.worker, path, True)
            print(path.name, old, new, forced, flush=True)
            if not new[1] or forced != ('bundled',True):
                failures.append(path.name)
        bad = folder / 'broken.mp4'
        bad.write_bytes(b'not video')
        assert run(args.worker, bad, True) == ('unreadable',False)
        assert not failures, failures
