import tempfile
import unittest
from unittest.mock import patch

from smartbox import core


@unittest.skipUnless(core.engine, 'Native engine not built')
class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s = self.store = core.Store(tmp.name, file_library_only=True)
        self.addCleanup(s.db.close)
        with s.db:
            s.db.executemany('''INSERT INTO files
                (id,path,hash,parse_state,state,hashtags,text,updated,source_spans)
                VALUES (?,?,?,?,?,?,?,100,'[1]')''', [
                ('skip','A_/README/config','h','error','error','[]','hidden'),
                ('first','B/file','h','ready','pending','["data"]','指针'),
                ('second','A_/file','h','error','pending','["data","课程"]','指针'),
                ('third','A_/copy','h','pending','pending','[]','指针'),
                ('f','A_/test','f','pending','pending','["课程"]','😀'*80+'指针数组'),
                ('g','A_/other','g','metadata','pending','[]',''),
                ('e','Ax/fail','e','error','pending','[]',''),
                ('a','B/AI','a','ready','error','[]',''),
                ('d','B/removed','d','pending','pending','[]',''),
                ('sys','A_/Desktop.INI','sys','pending','pending','[]','hidden'),
            ])
            s.db.execute("UPDATE files SET deleted=1 WHERE id='d'")
            s.db.execute("UPDATE files SET pinned=1,display_name='显示名称' WHERE id='first'")
            s.db.execute("UPDATE files SET error='PDF 读取不完整' WHERE id='first'")
            s.db.execute("UPDATE files SET error='失败' WHERE id IN ('e','a')")
            s.db.execute("INSERT INTO file_understanding VALUES('h',?)", ('{"type":"课程资料"}',))
            s.db.execute("INSERT INTO presentation_exports VALUES('f','third','[]')")
            s.db.execute("INSERT INTO hashtag_edges VALUES('教学','课程')")
            s.db.execute("INSERT INTO hashtag_edges VALUES('课程','教学')")

    def test_snapshot_parity_and_global_progress(self):
        s = self.store
        for workspace in ('', 'A_', 'Ax', 'B', 'missing'):
            with self.subTest(workspace=workspace):
                docs, progress = s.documents_with_progress(workspace)
                self.assertEqual(progress, s.processing())
                for doc in docs:
                    self.assertTrue({'text','source_spans','_metadata'}.isdisjoint(doc))
                private = s.documents(True,workspace)
                with patch.object(core,'engine',None):
                    self.assertEqual(docs, s.documents(workspace=workspace))
                    self.assertEqual(private, s.documents(True,workspace))
                    self.assertEqual(progress, s.processing())
        first, other, *_ = s.documents()
        self.assertEqual(first['hashtags'],['data','课程'])
        self.assertEqual(first['copy_count'],3)
        self.assertEqual(other['presentation_source']['name'],'显示名称')
        self.assertEqual(first['understanding']['type'],'课程资料')
        self.assertEqual(s.documents(workspace='A_')[0]['copy_count'],2)
        self.assertEqual(progress['read_done'],2)
        self.assertEqual(progress['read_pending'],1)
        self.assertEqual(progress['ai_pending'],1)

    def test_progress_without_materializing_documents(self):
        s = self.store
        s.reading = 'A_/test'
        s.ai_running = 'A_/copy'
        for ai in (True,False):
            with s.db:
                s.db.execute("UPDATE settings SET value=? WHERE key='ai_enabled'",('true' if ai else 'false',))
            for workspace in ('','A_','B'):
                with patch.object(core,'engine',None):
                    reference = s.processing_details(workspace)
                with patch.object(s,'documents',side_effect=AssertionError):
                    self.assertEqual(s.processing_details(workspace),reference)
                    self.assertEqual(s.processing()['read_errors'],1)

    def test_batched_public_search_and_ties(self):
        s = self.store
        for term in ('指针','指针数组','课程资料','DATA','显示名称','notfound'):
            with self.subTest(term=term):
                rows,mode = s.search(term,semantic=False,public_only=True,hashtags=['教学'])
                with patch.object(core,'engine',None):
                    expected,_ = s.search(term,semantic=False,hashtags=['教学'])
                for r in expected:
                    r.pop('text')
                    r.pop('source_spans')
                self.assertEqual(rows,expected)
                self.assertEqual(mode,'本地关键词检索')
        self.assertEqual([r['id'] for r in s.search('指针',False,public_only=True)[0]],['first','f'])

    def test_stale_or_invalid_batch(self):
        matcher = core.engine.Matcher([('指针',1)],self.store.home/'index.sqlite3')
        with self.assertRaises(OSError):
            matcher.rank_files([('first','changed',[''])],[1],0)
        with self.assertRaises(ValueError):
            matcher.rank_files([('first','h',[])],[1],0)
