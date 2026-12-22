import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from smartbox import core


@unittest.skipUnless(core.engine, 'Native engine not built')
class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = core.Store(tmp.name, file_library_only=True)
        self.addCleanup(self.store.db.close)
        self.db = Path(tmp.name) / 'index.sqlite3'

    def write(self, name, data):
        path = self.store.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (time.time()-5, time.time()-5))
        return path

    def test_move(self):
        for item in ['README/foo', '课件/Readme/x', 'desktop.ini', '~$abc.doc', '文献/a']:
            self.write(item, b'')
        body = '指针'.encode()*100000
        path = self.write('课件/测试.txt', body)
        self.assertEqual(core.digest(path), hashlib.sha256(body).hexdigest())
        self.store.scan()
        self.assertEqual(self.store.scan_error, '')
        self.assertEqual(core.engine.diff(self.store.vault,self.db), (1,[],[]))
        row, = self.store.rows()
        path.rename(path.with_name('改名.txt'))
        self.store.scan()
        moved, = self.store.rows()
        self.assertEqual((moved['id'],moved['path']), (row['id'],'课件/改名.txt'))

    def test_overlapping(self):
        matcher = core.engine.Matcher([('指针', 2),('指针数组', 4),('数组', 2)])
        content = '😀'*80 + '指针数组指针'
        self.assertEqual(matcher.score([(content, 3, 0, 0)]), (24,0,content[35:]))

    def test_public_search(self):
        self.write('测试.txt', b'abc')
        self.store.scan()
        self.store.db.execute("UPDATE files SET text='正文中有指针数组'")
        self.store.db.commit()
        def result():
            return self.store.search('指针',semantic=False,public_only=True)[0][0]
        native = result()
        self.assertNotIn('text',native)
        with patch.object(core,'engine',None):
            self.assertEqual(native['search_excerpt'],result()['search_excerpt'])
        with self.assertRaises(OSError):
            core.engine.Matcher([('指针',1)],self.db).score([('',1,0,0)],(0,native['id'],'changed'))

    def test_library_scope_and_cycles(self):
        for name in ['A/a.txt','A/b.txt','B/c.txt','A/README/d.txt']:
            self.write(name,b'one')
        self.store.scan()
        with self.store.db:
            self.store.db.execute("UPDATE files SET hashtags=?", ('["a"]',))
            self.store.db.executemany("INSERT INTO hashtag_edges VALUES(?,?)",[('a','b'),('b','a')])
        docs=self.store.documents(workspace='A')
        self.assertEqual([d['copy_count'] for d in docs],[2])
        self.assertEqual(self.store.tag_scope(docs,{'a','b'})[0],[0])
        self.assertEqual(self.store.tag_scope(docs,set())[1],{'a':1,'b':1})
        self.assertNotIn('text',self.store.search('',semantic=False,public_only=True)[0][0])

    def test_no_overwrite_and_changed_input(self):
        path=self.write('file.txt',b'original')
        other=self.write('second.txt',b'old')
        checksum=core.digest(path)
        with self.assertRaises(FileExistsError):
            core.engine.relocate(path,other,checksum)
        self.assertEqual(other.read_bytes(),b'old')
        other.unlink()
        with self.assertRaises(OSError):
            core.engine.relocate(path,other,'changed')
        self.assertTrue(path.exists())
        core.engine.relocate(path,other,checksum)
        self.assertFalse(path.exists())
        self.assertEqual(core.digest(other),checksum)

    def test_private_settings_and_loopback(self):
        import json,threading
        from http.server import BaseHTTPRequestHandler,HTTPServer
        seen=[]
        class Server(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                seen.append((self.path,self.headers['Authorization'],json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200 if len(seen)==1 else 302)
                self.send_header('Location','/unexpected')
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"ok"}}]}')
        with HTTPServer(('127.0.0.1',0),Server) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                s=self.store
                s.desktop_transport=True
                s.save_settings(dict(model='demo',api_key='dummy',base_url=f'http://127.0.0.1:{server.server_port}/v1'))
                public=s.settings()
                self.assertTrue(public['has_api_key'])
                self.assertNotIn('api_key',public)
                self.assertNotIn('token',public)
                self.assertEqual(s.ai([]),'ok')
                with self.assertRaisesRegex(ValueError,'302'):
                    s.ai([])
                self.assertEqual(len(seen),2)
                self.assertEqual(seen[0][:2],('/v1/chat/completions','Bearer dummy'))
                self.assertEqual(seen[0][2]['model'],'demo')
            finally:
                server.shutdown()
                t.join()

    def test_native_exports_and_corrections(self):
        from smartbox.workflows import apply_feedback
        rows=[dict(values={'姓名':'甲、乙','年份':'2022'},manual={'年份':'2024'})]
        apply_feedback(rows,[dict(field='姓名',before='甲',after='乙',entity=True),
                             dict(field='姓名',before='乙',after='丙',entity=True),
                             dict(field='年份',before='2022',after='2023')])
        self.assertEqual(rows[0]['values'],{'姓名':'乙、丙','年份':'2024'})
        self.assertEqual(rows[0]['automatic']['年份'],'2023')
        self.assertEqual(rows[0]['raw']['年份'],'2022')
        path=self.write('source.txt',b'source')
        target=path.with_suffix('.zip')
        with self.assertRaises(ValueError):
            core.engine.pack(target,[(path,'source.txt','stale')])
        self.assertFalse(target.exists())
        target.write_bytes(b'prior')
        with self.assertRaises(ValueError):
            core.engine.pack(target,[(path,'source.txt',core.digest(path))])
        self.assertEqual(target.read_bytes(),b'prior')

    def test_text_reader_and_legacy_fallback(self):
        text='指针😀'*50000
        path=self.write('utf.txt',text.encode('utf-8-sig'))
        with patch('smartbox.core.parser_command',side_effect=AssertionError('unexpected parser')):
            self.assertEqual(core.bounded_extract(path)[0],text[:core.TEXT_LIMIT])
        old=self.write('old.txt','中文测试'.encode('gb18030'))
        self.assertIsNone(core.engine.text_preview(old,core.TEXT_LIMIT))
        self.assertEqual(core.bounded_extract(old)[0],'中文测试')

    def test_parser_entry_is_independent(self):
        import subprocess,sys
        result=subprocess.run([sys.executable,'-B','-c',
            "import sys,smartbox.parser; assert not set(sys.modules).intersection(['smartbox.core','smartbox.server','smartbox_engine','smartbox.connections'])"],
            timeout=15,check=False)
        self.assertEqual(result.returncode,0)

    def test_keep_number_evidence(self):
        from smartbox.pdf_text import reading_score
        self.assertGreater(reading_score('REPORT 2025'),reading_score('szoz abcdex'))
