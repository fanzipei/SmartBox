"""Create an isolated first-run profile and require a real WebKit response."""
from pathlib import Path
import os, subprocess, sys, tempfile, time

with tempfile.TemporaryDirectory() as tmp:
    profile=Path(tmp)
    (profile/'Documents').mkdir()
    exe=Path(sys.argv[1])
    if sys.platform=='darwin':
        exe=exe/'Contents/MacOS/SmartBox'
    with subprocess.Popen([exe],env=dict(os.environ,SMARTBOX_DATA_DIR=tmp,SMARTBOX_SMOKE='1')) as proc:
        try:
            code=proc.wait(timeout=80)
            assert code==0 and (profile/'ui-ready').is_file(),code
            print('PASS desktop WebKit, IPC, Markdown and first-run dialog')
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
            time.sleep(2)
