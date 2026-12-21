import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from smartbox.core import Store
from smartbox.workspaces import workspace_catalog


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.addCleanup(self.store.db.close)
        self.store.save_settings({'ai_enabled':True})

    def workspace(self, name, settings):
        folder = self.store.vault / name / 'README'
        folder.mkdir(parents=True, exist_ok=True)
        (folder/'config.json').write_text(json.dumps(settings), encoding='utf8')
        return folder

    def add_text(self, path, body):
        row = self.store.upload(path, body.encode())
        self.store.db.execute("UPDATE files SET text=?,parse_state='ready' WHERE id=?", (body,row['id']))
        self.store.db.commit()
        return row

    def test_readme_never_registers_from_scan_or_upload(self):
        config = self.workspace('材料', {})
        self.workspace('材料/内层', {})
        (config/'guide.pdf').write_bytes(b'config_only')
        doc = self.store.vault/'材料'/'普通说明.md'
        doc.write_text('work content', encoding='utf8')
        for path in self.store.vault.rglob('*'):
            old = time.time()-10
            os.utime(path, (old,old))
        self.store.scan()
        self.assertEqual([row['path'] for row in self.store.rows()], ['材料/普通说明.md'])
        with self.assertRaisesRegex(ValueError, 'README'):
            self.store.upload('材料/readme/extra.md', b'virtual policy')
        self.assertEqual(list(workspace_catalog(self.store.vault)), ['材料'])

    def test_scope_uses_the_local_copy_and_search_guidance(self):
        self.add_text('材料/会议.txt','annual survey')
        copy = self.add_text('参考资料/论文.txt','annual survey')
        self.add_text('参考资料/其他.txt','another paper')
        self.workspace('材料', {})
        config = self.workspace('参考资料', {'search_aliases':{'综述':['survey']}, 'answer_source_limit':1})
        (config/'search.md').write_text('优先查证参考资料类型。', encoding='utf8')
        (config/'ask.md').write_text('先列研究方法。', encoding='utf8')
        found, _ = self.store.search('综述', kind='file', semantic=False, workspace='参考资料')
        self.assertEqual([row['path'] for row in found], ['参考资料/论文.txt'])
        self.assertEqual(found[0]['copies'], [{'id':copy['id'],'path':'参考资料/论文.txt'}])
        found, _ = self.store.search('综述', kind='file', semantic=False, workspace='材料')
        self.assertEqual(found, [])
        requests = []
        def fake_model(messages):
            data = json.loads(messages[-1]['content'])
            requests.append(data)
            return json.dumps([{'id':copy['id'],'quote':'annual survey'}]) if 'files' in data else '参考 [1]'
        self.store.ai = fake_model
        self.store.search('综述', kind='file', workspace='参考资料')
        self.assertTrue(all(item['id']!=self.store.documents(workspace='材料')[0]['id'] for item in requests[0]['files']))
        self.assertIn('查证参考资料类型',requests[0]['workspace_search_guidance'])
        preview = self.store.preview_ask('综述', workspace='参考资料')
        self.assertEqual([row['id'] for row in preview['sources']], [copy['id']])
        self.store.ask('综述', source_ids=[copy['id']], selection_token=preview['selection_token'], workspace='参考资料')
        self.assertIn('先列研究方法', requests[1]['workspace_answer_guidance'])
        (config/'ask.md').write_text('用表格整理。',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.store.ask('综述', source_ids=[copy['id']], selection_token=preview['selection_token'], workspace='参考资料')

    def test_material_rules_apply_per_source_and_reload(self):
        a = self.add_text('材料/来源.txt','shared file')
        b = self.add_text('参考资料/论文.txt','shared file')
        self.workspace('材料', {'material_types':[]})
        self.workspace('参考资料', {'material_types':['table']})
        hash_value = 'a'*64
        mid = 'asset:'+hash_value
        self.store.db.execute("""INSERT INTO materials(id,hash,asset_kind,name,cache_name,mime,text,quality_state,updated)
            VALUES(?,?,'table','统计.csv',?,'text/csv','报告中的统计','accepted',1)""", (mid,hash_value,hash_value+'.csv'))
        for source in (a,b):
            self.store.db.execute('INSERT INTO material_refs VALUES(?,?,?,?,?)',
                                  (source['id'],mid,'第 1 页 / 表格 1','',source['hash']))
        self.store.db.commit()
        self.assertEqual(self.store.material_library(workspace='材料'), [])
        library = self.store.material_library()
        self.assertEqual([ref['path'] for ref in library[0]['sources']], ['参考资料/论文.txt'])
        self.workspace('材料', {'material_types':['table'], 'material_sources':['.txt']})
        self.assertEqual(self.store.material_library(workspace='材料')[0]['id'], mid)
        self.store.edit_materials([mid], hashtags=['共享素材'])
        self.assertIn('共享素材',{item['name'] for item in self.store.catalog(workspace='参考资料')['hashtags']})
        self.assertIn('虚拟整理素材',{event['kind'] for event in self.store.recent_events('参考资料')})

    def test_tag_catalog_and_history_filter_before_the_display_limit(self):
        a = self.add_text('材料/来源.txt','first')
        b = self.add_text('参考资料/论文.txt','second')
        self.store.edit_documents([a['id']],hashtags=['广义'],note='材料偏好')
        self.store.set_parents('方法',['研究'])
        self.store.edit_documents([b['id']],hashtags=['方法'],note='论文偏好')
        self.store.create_tag('参考资料专用',workspace='参考资料')
        self.assertEqual({t['name']:t['count'] for t in self.store.catalog(workspace='参考资料')['hashtags']},
                         {'方法':1,'研究':1,'参考资料专用':0})
        self.assertEqual([t['name'] for t in self.store.catalog(workspace='材料')['hashtags']], ['广义'])
        self.store.rename_tag('参考资料专用','待研读',workspace='参考资料')
        self.assertIn('待研读',{tag['name'] for tag in self.store.catalog(workspace='参考资料')['hashtags']})
        self.store.event('移动','参考资料/新位置.txt','材料/旧位置.txt')
        for _ in range(45):
            self.store.event('更新','PPT/演示稿.pptx')
        self.store.db.commit()
        self.assertTrue(all(e['path']!='PPT/演示稿.pptx' for e in self.store.recent_events('参考资料')))
        self.assertIn('移动',{event['kind'] for event in self.store.recent_events('材料')})
        self.assertIn('合并 hashtag',{event['kind'] for event in self.store.recent_events('参考资料')})
        self.assertEqual([row['note'] for row in self.store.recent_feedback('参考资料')], ['论文偏好'])
        self.assertEqual([row['note'] for row in self.store.recent_feedback('材料')], ['材料偏好'])

    def test_manual_tag_recommendations_stay_in_scope_and_do_not_edit_candidates(self):
        self.add_text('PPT/课程讲义.txt','第一周授课内容')
        self.add_text('参考资料/课程记录.txt','课程计划')
        existing=self.add_text('PPT/示例课件.txt','教学计划')
        self.store.edit_documents([existing['id']],hashtags=['教学'])
        result=self.store.recommend_tag('教学','PPT')
        self.assertEqual([row['path'] for row in result['files']],['PPT/课程讲义.txt'])
        self.assertIn('课程',result['files'][0]['evidence'])
        self.assertEqual(json.loads(self.store.file(result['files'][0]['id'])['hashtags']),[])
