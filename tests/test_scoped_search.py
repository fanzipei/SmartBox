import json
import tempfile
import unittest

from smartbox.core import Store


class ScopedSearchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = Store(self.folder.name)
        self.addCleanup(self.store.db.close)
        self.match = self.store.upload('实验设备.txt', '项目预算为 50 万元。'.encode())
        self.other = self.store.upload('预算说明.txt', '项目预算为 20 万元。'.encode())
        self.store.set_parents('实验', ['科研'])
        self.store.edit_documents([self.match['id']], hashtags=['实验'])
        self.store.edit_documents([self.other['id']], hashtags=['财务'])
        for row, text in ((self.match, '项目预算为 50 万元。'), (self.other, '项目预算为 20 万元。')):
            self.store.db.execute("UPDATE files SET text=?,parse_state='ready' WHERE id=?", (text, row['id']))
        self.store.db.commit()
        self.store.save_settings({'ai_enabled':True})

    def test_local_search_finds_body_and_descendant_without_contacting_model(self):
        self.store.ai = lambda _: self.fail('本地查找不应调用 AI')
        rows, mode = self.store.search('预算', semantic=False, hashtag='科研')
        self.assertEqual([row['id'] for row in rows], [self.match['id']])
        self.assertIn('本地', mode)
        self.assertIn('50 万元', rows[0]['search_excerpt'])

    def test_model_only_receives_scoped_candidates_and_failure_keeps_local_results(self):
        def unavailable(messages):
            payload = json.loads(messages[1]['content'])
            self.assertEqual([row['id'] for row in payload['files']], [self.match['id']])
            raise ValueError('provider unavailable')

        self.store.ai = unavailable
        rows, mode = self.store.search('预算', hashtag='科研')
        self.assertEqual([row['id'] for row in rows], [self.match['id']])
        self.assertIn('显示本地结果', mode)
        self.store.ai = lambda _: self.fail('空范围不应调用 AI')
        rows, _ = self.store.search('预算', hashtag='空范围')
        self.assertEqual(rows, [])

    def test_combined_tags_apply_to_candidate_pool_and_include_descendants(self):
        self.store.edit_documents([self.match['id']], hashtags=['实验','设备'])
        self.store.edit_documents([self.other['id']], hashtags=['财务','设备'])
        pool_ids = []
        def rank(messages):
            pool_ids.extend(row['id'] for row in json.loads(messages[1]['content'])['files'])
            return json.dumps([{'id': identifier, 'quote':'项目预算为 50 万元'} for identifier in pool_ids])
        self.store.ai = rank
        rows, _ = self.store.search('预算', hashtags=['科研','设备'], tag_match='all')
        self.assertEqual([row['id'] for row in rows], [self.match['id']])
        self.assertEqual(pool_ids, [self.match['id']])
        rows, _ = self.store.search('预算', semantic=False, hashtags=['科研','设备'], tag_match='any')
        self.assertEqual({row['id'] for row in rows}, {self.match['id'], self.other['id']})

    def test_maritime_maps_require_both_subject_and_figure_evidence(self):
        def asset(identifier, summary):
            return dict(id=identifier, name=identifier, path=identifier, asset_kind='image', copies=[],
                        hashtags=[], sources=[], text='', summary=summary, tags='')
        self.store.material_library = lambda: [asset('ship-map.png','Map visualization of AIS signal missing'),
                                              asset('model.png','AIS vessel forecast model'),
                                              asset('town.png','Map visualization of bicycle stations')]
        def model(messages):
            candidates = json.loads(messages[1]['content'])['files']
            self.assertEqual([item['id'] for item in candidates], ['ship-map.png'])
            return json.dumps([{'id':'ship-map.png','quote':'invented citation'},
                               {'id':'ship-map.png','quote':'Map visualization of AIS signal missing'}])
        self.store.ai = model
        for semantic in (False, True):
            rows, _ = self.store.search('与海运相关的地图可视化', semantic=semantic, kind='material')
            self.assertEqual([row['id'] for row in rows], ['ship-map.png'])
            self.assertIn('AIS', rows[0]['search_excerpt'])

    def test_paper_workflow_search_uses_the_english_caption_not_page_prose(self):
        refs = [
            ('workflow','图注：Overview of the proposed framework. Flow 1 acquires data.',self.match),
            ('results','图注：Qualitative detection results. The method uses a pipeline.',self.match),
            ('contract','图注：Workflow for signing. Step 1 checks the contract.',self.other),
        ]
        for identifier, caption, source in refs:
            self.store.db.execute('INSERT INTO material_refs VALUES(?,?,?,?,?)',
                                  (source['id'],identifier,'第 1 页 / 图 1',caption,source['hash']))
        self.store.db.commit()
        self.store.material_library = lambda: [dict(id=identifier, name=identifier+'-全流程协议.png',
            path=identifier, asset_kind='image', copies=[], hashtags=[], sources=[], text='', summary='', tags='')
            for identifier, _, _ in refs]
        self.store.ai = lambda _: '[]'
        for semantic in (False,True):
            rows, _ = self.store.search('论文流程图', kind='material', semantic=semantic)
            self.assertEqual([row['id'] for row in rows], ['workflow'])
            self.assertIn('Flow 1', rows[0]['search_excerpt'])
