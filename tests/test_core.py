import base64
import json
import os
import tempfile
import threading
import time
import unittest
import sys
from unittest.mock import patch
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from smartbox.core import Conflict, Store, extract, bounded_extract, TEXT_LIMIT
from smartbox.server import make_handler
from smartbox.secrets import seal, unseal


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)

    def tearDown(self):
        self.store.stop.set()
        self.store.db.close()
        self.temp.cleanup()

    def read_all(self):
        with patch('smartbox.core.bounded_extract', side_effect=extract):
            while self.store.read_one():
                pass

    def scan_and_read(self):
        self.store.scan()
        self.read_all()

    def write(self, name, text):
        path = self.store.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf8')
        os.utime(path, (time.time()-3, time.time()-3))
        return path

    def test_lifecycle_move_edit_delete_recreate(self):
        path = self.write('初稿.txt', '星河项目，负责人李明，预算 20 万元')
        self.scan_and_read()
        row = self.store.rows()[0]
        target = self.store.vault / '手动项目' / '终稿.txt'
        target.parent.mkdir()
        path.rename(target)
        self.scan_and_read()
        moved = self.store.rows()[0]
        self.assertEqual(row['id'], moved['id'])
        self.assertEqual(moved['path'], '手动项目/终稿.txt')
        self.assertEqual(moved['tag_manual'], 0)
        self.write('手动项目/终稿.txt', '预算修改为30万元')
        self.scan_and_read()
        edited = self.store.rows()[0]
        self.assertEqual(edited['id'], row['id'])
        self.assertIn('30万元', edited['text'])
        self.assertGreater(edited['revision'], moved['revision'])
        target.unlink()
        self.scan_and_read()
        self.assertEqual(len(self.store.rows()), 0)
        self.assertEqual(self.store.rows(True)[0]['deleted'], 1)
        self.write('手动项目/终稿.txt', '重新创建')
        self.scan_and_read()
        self.assertEqual(len(self.store.rows()), 1)
        self.assertNotEqual(self.store.rows()[0]['id'], row['id'])

    def test_sync_conflict_and_trash(self):
        r = self.store.upload('预算.txt', b'first')
        with self.assertRaises(Conflict):
            self.store.upload('预算.txt', b'overwrite')
        new = self.store.upload(r['path'], b'second', r['revision'], r['id'])
        with self.assertRaises(Conflict):
            self.store.upload(r['path'], b'stale', r['revision'], r['id'])
        self.write(r['path'], 'unscanned desktop edit')
        with self.assertRaises(Conflict):
            self.store.upload(new['path'], b'bad', new['revision'], new['id'])
        self.scan_and_read()
        latest = self.store.file(r['id'])
        self.store.delete(latest['id'], latest['revision'])
        self.assertEqual(len(self.store.rows()), 0)
        self.assertEqual(len(list((self.store.home/'trash').iterdir())), 1)

    def test_ai_organize_feedback_and_manual_preference(self):
        self.write('原始/子目录/申报.txt', '星河项目预算20万元')
        self.scan_and_read()
        self.store.save_settings({'ai_enabled': True})
        self.store.ai = lambda _: '{"project":"星河项目","summary":"项目预算","tags":["申报"]}'
        self.store.understand_one()
        row = self.store.rows()[0]
        self.assertEqual(row['state'], 'ready')
        self.assertEqual(row['path'], '原始/子目录/申报.txt')
        self.assertEqual(json.loads(row['hashtags']), ['星河项目'])
        self.store.feedback(row['id'], '这是长期项目，预算材料统一放这里', '长期项目')
        new = self.store.file(row['id'])
        self.assertEqual(new['path'], '原始/子目录/申报.txt')
        self.assertEqual(json.loads(new['hashtags']), ['长期项目'])
        self.write(new['path'], '已更新预算35万元')
        self.scan_and_read()
        self.store.understand_one()
        self.assertEqual(self.store.file(row['id'])['project'], '长期项目')

    def test_unsafe_paths_and_no_overwrite(self):
        for path in ('../escape.txt', 'a/../../escape', 'C:/secret', 'a\\b', '/absolute', '.hidden/../x'):
            with self.assertRaises(ValueError, msg=path):
                self.store.upload(path, b'bad')
        a = self.store.upload('a.txt', b'one')
        self.store.upload('project/a.txt', b'two')
        self.store.feedback(a['id'], 'move', 'project')
        self.assertEqual((self.store.vault/'project/a.txt').read_bytes(), b'two')
        self.assertNotEqual(self.store.file(a['id'])['path'], 'project/a.txt')

    def test_stale_ai_result_cannot_rewrite_new_revision(self):
        row = self.store.upload('a.txt', '旧版本'.encode())
        self.read_all()
        self.store.save_settings({'ai_enabled': True})
        def model(_):
            self.store.upload('a.txt', '新版本'.encode(), row['revision'], row['id'])
            return '{"project":"旧项目","summary":"旧结果","tags":[]}'
        self.store.ai = model
        self.store.understand_one()
        current = self.store.file(row['id'])
        self.assertEqual(current['state'], 'pending')
        self.assertEqual(current['summary'], '')
        self.assertEqual(current['path'], 'a.txt')

    def test_missing_root_preserves_index(self):
        self.store.upload('a.txt', b'data')
        root = self.store.vault
        root.rename(root.with_name('temporarily-offline'))
        self.scan_and_read()
        self.assertTrue(self.store.scan_error)
        self.assertEqual(len(self.store.rows()), 1)

    def test_feedback_during_ai_request_wins(self):
        row = self.store.upload('人工项目/a.txt', '材料'.encode())
        self.read_all()
        self.store.save_settings({'ai_enabled': True})
        def model(_):
            self.store.feedback(row['id'], '确认归属，请保持', '人工项目')
            return '{"project":"错误项目","summary":"旧分类结果","tags":[]}'
        self.store.ai = model
        self.store.understand_one()
        self.assertEqual(self.store.file(row['id'])['project'], '人工项目')
        self.assertEqual(self.store.file(row['id'])['tag_manual'], 1)

    def test_search_ask_and_no_deleted_sources(self):
        a = self.store.upload('a.txt', '星河项目负责人李明'.encode())
        b = self.store.upload('b.txt', '预算20万元'.encode())
        self.read_all()
        rows, mode = self.store.search('负责人')
        self.assertEqual(rows[0]['id'], a['id'])
        self.store.delete(b['id'], b['revision'])
        self.store.save_settings({'ai_enabled': True})
        captured = []
        def model(messages):
            captured.append(messages)
            return '负责人李明 [1]'
        self.store.ai = model
        result = self.store.ask('负责人是谁')
        self.assertEqual(len(result['sources']), 1)
        self.assertNotIn('预算20万元', str(captured))

    def test_secret_protection(self):
        key = 'test-local-credential'
        self.assertEqual(unseal(seal(key)), key)
        self.store.save_settings({'api_key': key})
        self.assertEqual(self.store.get('api_key'), key)
        self.assertNotIn('api_key', self.store.settings())
        if os.name == 'nt':
            value = self.store.db.execute("SELECT value FROM settings WHERE key='api_key'").fetchone()[0]
            self.assertNotIn(key, value)

    def test_document_extractors(self):
        from docx import Document
        from openpyxl import Workbook
        doc = Document()
        doc.add_paragraph('项目负责人：王明')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = '预算30万元'
        path = self.store.vault / '材料.docx'
        doc.save(path)
        text, error = extract(path)
        self.assertFalse(error)
        self.assertIn('预算30万元', text)
        book = Workbook()
        book.active.append(['负责人', '王明'])
        path = self.store.vault / '表格.xlsx'
        book.save(path)
        text, error = extract(path)
        self.assertFalse(error)
        self.assertIn('王明', text)


    def test_batch_registration_does_not_parse_documents(self):
        for i in range(40):
            self.write(f'doc-{i}.pdf', 'not yet parsed')
        with patch('smartbox.core.extract', side_effect=AssertionError('scan must not parse')):
            self.store.scan()
        self.assertEqual(len(self.store.rows()), 40)
        self.assertTrue(all(r['parse_state'] == 'pending' for r in self.store.rows()))
        self.assertEqual(self.store.processing()['read_pending'], 1)
        self.assertEqual(self.store.catalog()['stats']['duplicate_count'],39)

    def test_timeout_does_not_block_following_files(self):
        self.store.upload('a.pdf', b'slow document')
        self.store.upload('b.txt', '后面的文件照常读取'.encode())
        def read(path):
            return ('', '读取超时：测试') if path.suffix == '.pdf' else extract(path)
        with patch('smartbox.core.bounded_extract', side_effect=read):
            self.store.read_one()
            self.store.read_one()
        rows = {r['path']: r for r in self.store.rows()}
        self.assertEqual(rows['a.pdf']['parse_state'], 'error')
        self.assertEqual(rows['b.txt']['parse_state'], 'ready')
        self.assertIn('照常读取', rows['b.txt']['text'])

    def test_parser_deadline_kills_stuck_process(self):
        path = self.write('slow.txt', 'test')
        with patch('smartbox.core.parser_command', return_value=[sys.executable, '-c', 'import time; time.sleep(30)']):
            start = time.monotonic()
            text, error = bounded_extract(path, timeout=.15)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(text, '')
        self.assertIn('读取超时', error)

    def test_stale_read_cannot_replace_new_content(self):
        row = self.store.upload('a.txt', b'old')
        def edit_while_reading(_):
            self.store.upload('a.txt', b'new', row['revision'], row['id'])
            return 'old', ''
        with patch('smartbox.core.bounded_extract', side_effect=edit_while_reading):
            self.store.read_one()
        self.assertEqual(self.store.file(row['id'])['text'], '')
        self.assertEqual(self.store.file(row['id'])['parse_state'], 'pending')
        self.read_all()
        self.assertEqual(self.store.file(row['id'])['text'], 'new')

    def test_restart_recovers_interrupted_reader(self):
        row = self.store.upload('a.txt', b'test')
        self.store.db.execute("UPDATE files SET parse_state='reading' WHERE id=?", (row['id'],))
        self.store.db.commit()
        self.store.db.close()
        self.store = Store(self.temp.name)
        self.assertEqual(self.store.file(row['id'])['parse_state'], 'pending')

    def test_pdf_stops_at_text_budget(self):
        from types import SimpleNamespace
        first_page = SimpleNamespace(extract_text=lambda: 'x' * TEXT_LIMIT)
        def should_not_read():
            raise AssertionError('later pages must not be parsed after budget is used')
        later_page = SimpleNamespace(extract_text=should_not_read)
        path = self.write('budget.pdf', 'fake PDF')
        with patch('pypdf.PdfReader', return_value=SimpleNamespace(pages=[first_page, later_page])):
            text, error = extract(path)
        self.assertEqual(len(text), TEXT_LIMIT)
        self.assertEqual(error, '')

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.store))
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = 'http://127.0.0.1:' + str(self.server.server_address[1])

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.store.db.close()
        self.temp.cleanup()

    def request(self, route, data=None, auth=True, extra=None):
        headers = {'Content-Type': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bearer ' + self.store.get('token')
        headers.update(extra or {})
        req = urllib.request.Request(self.url + route, data=json.dumps(data).encode() if data is not None else None, headers=headers)
        with urllib.request.urlopen(req) as r:
            return json.load(r)

    def test_auth_origin_and_dns_rebinding(self):
        for route, extra in [('/api/state', {}), ('/api/bootstrap', {'Origin': 'https://evil.example'}), ('/api/bootstrap', {'Host': 'evil.example'})]:
            with self.assertRaises(urllib.error.HTTPError):
                self.request(route, auth=False, extra=extra)
        self.assertTrue(self.request('/api/bootstrap', auth=False)['token'])
        with self.assertRaises(urllib.error.HTTPError):
            self.request('/api/settings', {'ai_enabled': True}, extra={'Origin': 'https://evil.example'})

    def test_settings_and_scan_remain_responsive_during_read(self):
        self.store.upload('slow.pdf', b'blocked parser')
        entered, release = threading.Event(), threading.Event()
        def slow(_):
            entered.set()
            release.wait(5)
            return 'content', ''
        with patch('smartbox.core.bounded_extract', side_effect=slow):
            reader = threading.Thread(target=self.store.read_one)
            reader.start()
            try:
                self.assertTrue(entered.wait(2))
                start = time.monotonic()
                self.assertIn('vault', self.request('/api/settings'))
                self.request('/api/settings', {'ai_enabled': False})
                self.assertLess(time.monotonic() - start, 1)
                path = self.store.vault / 'new.txt'
                path.write_text('new')
                os.utime(path, (time.time()-3, time.time()-3))
                self.store.scan()
                state = self.request('/api/state')
                self.assertEqual(len(state['files']), 2)
                self.assertEqual(state['processing']['reading'], 'slow.pdf')
            finally:
                release.set()
                reader.join(timeout=3)
                self.assertFalse(reader.is_alive())

    def test_desktop_file_import_download_and_removed_sync_routes(self):
        row = self.request('/api/files/import', {
            'path': '新文件.txt', 'data': base64.b64encode('你好'.encode()).decode(),
        })['file']
        download = self.request('/api/files/download?id=' + row['id'])
        self.assertEqual(base64.b64decode(download['data']).decode(), '你好')
        self.assertNotIn('text', self.request('/api/state')['files'][0])
        for route, body in [
            ('/api/sync/manifest', None), ('/api/sync/file?id=' + row['id'], None),
            ('/api/sync/upload', {}), ('/api/sync/delete', {}),
        ]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request(route, body)
            self.assertEqual(error.exception.code, 404)

    def test_metadata_graph_and_binary_zip_api_preserve_originals(self):
        import io,zipfile
        first=self.store.upload('a.txt',b'content')
        self.store.upload('copy.txt',b'content')
        self.request('/api/metadata',{'ids':[first['id']],'display_name':'分享材料','hashtags':['RoboCup','获奖证书'],'importance':2,'pinned':True})
        state=self.request('/api/state')
        self.assertEqual(len(state['files']),1)
        self.assertEqual(state['stats']['duplicate_count'],1)
        self.assertEqual(state['files'][0]['name'],'分享材料.txt')
        self.assertTrue(self.request('/api/graph')['edges'])
        req=urllib.request.Request(self.url+'/api/export',data=json.dumps({'ids':[first['id']]}).encode(),headers={'Authorization':'Bearer '+self.store.get('token'),'Content-Type':'application/json'})
        with urllib.request.urlopen(req) as response:
            self.assertEqual(response.headers['Content-Type'],'application/zip')
            data=response.read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(),['分享材料.txt'])
            self.assertEqual(archive.read('分享材料.txt'),b'content')
        self.assertEqual((self.store.vault/'a.txt').read_bytes(),b'content')
        self.assertEqual((self.store.vault/'copy.txt').read_bytes(),b'content')


if __name__ == '__main__':
    unittest.main()
