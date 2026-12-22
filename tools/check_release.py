"""Smoke-test the packaged distribution on disposable files with AI disabled."""
import json, os, secrets, sqlite3, subprocess, sys, tempfile, time
from http.client import HTTPConnection
from pathlib import Path
from docx import Document
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parents[1]
worker = Path(sys.argv[1]) if len(sys.argv)>1 else root/'build/rust-package/worker'
suffix = '.exe' if os.name=='nt' else ''
flags = getattr(subprocess,'CREATE_NO_WINDOW',0)
sys.path[:0] = [str(root), str(worker/'_internal')]
from smartbox.core import Store

def check_connection_preview(api):
    """Both unsaved providers must reach the selected URL with no saved changes."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    seen = []
    class MockProvider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((self.path, body['model'], self.headers.get('Authorization')))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"ok"}}]}')

    saved = api('settings')
    with ThreadingHTTPServer(('127.0.0.1', 0), MockProvider) as service:
        thread = Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            for small, name in [(True,'mini'), (False,'large')]:
                url = f'http://127.0.0.1:{service.server_port}/{name}/v1'
                draft = dict(base_url=url, model=name, api_key='test-only')
                result = api('test-ai', dict(small=small, draft=draft))
                assert result['base_url']==url and result['model']==name
                assert 'test-only' not in json.dumps(result)
                assert seen.pop()==(f'/{name}/v1/chat/completions',name,'Bearer test-only')
            assert not seen and api('settings')==saved
            print('PASS unsaved provider URL, model, credential and settings isolation')
        finally:
            service.shutdown()
            thread.join(5)


def run(folder):
    vault,home=folder/'测试目录',folder/'db'
    vault.mkdir()
    s=Store(home,vault,file_library_only=True,desktop_setup=True)
    s.save_settings(dict(vault=str(vault),model='offline',base_url='http://127.0.0.1:1/v1',ai_enabled=False))
    s.db.close()
    (vault/'01损坏.docx').write_bytes(b'broken')
    doc=Document()
    doc.add_paragraph('SmartBox 指针示例')
    doc.save(vault/'02测试.docx')
    (vault/'03文本.txt').write_text('UTF8 文件',encoding='utf8')
    image=Image.new('RGB',(1000,220),'white')
    ImageDraw.Draw(image).text((40,60),'SMARTBOX 2026',fill='black',font=ImageFont.truetype('arial.ttf' if os.name=='nt' else ('/System/Library/Fonts/Helvetica.ttc' if sys.platform=='darwin' else 'DejaVuSans.ttf'),80))
    picture=vault/'04扫描.png'
    image.save(picture)
    image.save(vault/'05扫描.pdf','PDF',resolution=150)
    from openpyxl import Workbook
    book=Workbook()
    book.active.append(['测试编号','A2026'])
    book.save(vault/'06工作簿.xlsx')
    import zipfile
    with zipfile.ZipFile(vault/'07课件.pptx','w') as slides:
        slides.writestr('ppt/slides/slide1.xml','<p:sld xmlns:p="urn:x" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>SmartBox slides</a:t></a:r></a:p></p:sld>')
    for p in vault.iterdir():
        os.utime(p,(time.time()-10,)*2)
    visual=folder/'visual.json'
    visual.write_text('{"text":"","locations":[]}',encoding='utf8')
    result=folder/'result.json'
    subprocess.run([worker/('smartbox-parser'+suffix),'--extract-file',picture,'--extract-output',result,'--visual',visual],
                   check=True,timeout=45,cwd=folder,creationflags=flags)
    assert json.loads(result.read_text(encoding='utf8'))['visual'][1].startswith('data:image/jpeg;base64,')
    key=secrets.token_hex(32)
    with subprocess.Popen([worker/('smartbox-service'+suffix),'--home',home,'--default-vault',vault,'--port','0'],
                          cwd=worker,env=dict(os.environ,SMARTBOX_DESKTOP_KEY=key,PYTHONIOENCODING='utf-8'),
                          stdout=subprocess.PIPE,creationflags=flags) as child:
        try:
            port=int(child.stdout.readline().strip().split(b':')[-1])
            def api(path,body=None):
                conn=HTTPConnection('127.0.0.1',port,timeout=8)
                try:
                    conn.request('POST' if body is not None else 'GET','/api/'+path,
                        json.dumps(body) if body is not None else None,{'Authorization':'Bearer '+key})
                    res=conn.getresponse()
                    assert res.status==200,res.status
                    return json.loads(res.read())
                finally:
                    conn.close()
            check_connection_preview(api)
            if sys.platform=='linux' and os.environ.get('SMARTBOX_TEST_KEYRING'):
                fake=secrets.token_hex(16)
                api('settings',dict(model='offline',base_url='http://127.0.0.1:1/v1',api_key=fake,ai_enabled=False))
                assert api('settings')['has_api_key']
                with sqlite3.connect((home/'index.sqlite3').as_uri()+'?mode=ro',uri=True) as check:
                    encrypted=json.loads(check.execute("SELECT value FROM settings WHERE key='api_key'").fetchone()[0])
                check.close()
                from smartbox.secrets import unseal
                assert encrypted.startswith('linux:') and fake not in encrypted and unseal(encrypted)==fake
                print('PASS Secret Service credential round trip')
            api('runtime',dict(scan=True,watch=True))
            start=time.monotonic()
            while time.monotonic()-start<100:
                api('runtime',dict(watch=True))
                with sqlite3.connect((home/'index.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
                    rows={path:(state,text,error) for path,state,text,error in db.execute('SELECT path,parse_state,text,error FROM files WHERE deleted=0')}
                db.close()
                if len(rows)==7 and not any(x[0] in ('reading','pending') for x in rows.values()):
                    break
                time.sleep(.3)
            print('parse',rows,flush=True)
            assert rows['01损坏.docx'][0]=='error'
            assert '指针' in rows['02测试.docx'][1]
            assert 'UTF8' in rows['03文本.txt'][1]
            assert '2026' in rows['04扫描.png'][1]
            assert '2026' in rows['05扫描.pdf'][1]
            assert 'A2026' in rows['06工作簿.xlsx'][1]
            assert 'slides' in rows['07课件.pptx'][1]
            for _ in range(25):
                assert len(api('state')['files'])==7
            print('PASS isolated parser, OCR, recovery and 25 state requests')
        finally:
            child.terminate()
            child.wait(timeout=10)

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder))
