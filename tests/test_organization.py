import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch
from smartbox.core import Store, extract


class OrganizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def read(self):
        with patch('smartbox.core.bounded_extract',side_effect=extract):
            while self.store.read_one():
                pass

    def snapshot(self):
        return {p.relative_to(self.store.vault).as_posix():(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_mtime_ns)
                for p in self.store.vault.rglob('*') if p.is_file()}

    def test_virtual_edits_never_mutate_source_and_zip_uses_alias(self):
        row=self.store.upload('原始资料/证书.txt','RoboCup 获奖材料'.encode())
        before=self.snapshot()
        self.store.save_settings({'auto_organize':True,'ai_enabled':True})
        self.read()
        self.store.ai=lambda _:json.dumps({'hashtags':['2026中国机器人大赛RoboCup足球机器人-人类组(Large)','获奖证书'],'summary':'竞赛获奖材料','keywords':[]})
        self.store.understand_one()
        self.assertEqual(self.store.file(row['id'])['path'],'原始资料/证书.txt')
        self.assertIn('RoboCup',self.store.documents()[0]['hashtags'])
        self.store.edit_documents([row['id']],display_name='竞赛获奖证明',hashtags=['RoboCup','获奖证书'])
        target=Path(self.temp.name)/'export.zip'
        self.assertEqual(self.store.export_zip(target,ids=[row['id']]),1)
        with zipfile.ZipFile(target) as z:
            self.assertEqual(z.namelist(),['竞赛获奖证明.txt'])
            self.assertEqual(z.read(z.namelist()[0]),'RoboCup 获奖材料'.encode())
        self.assertEqual(self.snapshot(),before)
        self.assertFalse(self.store.get('auto_organize'))

    def test_exact_duplicates_one_document_all_paths_searchable(self):
        first=self.store.upload('one.txt',b'identical')
        second=self.store.upload('another/copy.txt',b'identical')
        self.store.upload('near.txt',b'identical ')
        self.read()
        self.assertEqual(len(self.store.rows()),3)
        self.assertEqual(len(self.store.documents()),2)
        doc=next(d for d in self.store.documents() if d['copy_count']==2)
        self.store.edit_documents([second['id']],display_name='我的资料',hashtags=['科研'])
        found,_=self.store.search('another/copy.txt',semantic=False)
        self.assertEqual(found[0]['name'],'我的资料.txt')
        target=Path(self.temp.name)/'dedup.zip'
        self.assertEqual(self.store.export_zip(target,ids=[first['id'],second['id']]),1)
        self.store.delete(first['id'],first['revision'])
        remaining=next(d for d in self.store.documents() if d['id']==second['id'])
        self.assertEqual(remaining['name'],'我的资料.txt')
        self.assertEqual(remaining['hashtags'],['科研'])

    def test_tag_hierarchy_multiple_angles_and_cycle_rejection(self):
        row=self.store.upload('比赛.txt',b'material')
        self.store.edit_documents([row['id']],hashtags=['RoboCup','获奖证书'])
        doc=self.store.documents()[0]
        for tag in ('RoboCup','机器人竞赛','竞赛','获奖证书','资质证书'):
            self.assertTrue(self.store.matches_tag(doc,tag),tag)
        self.store.set_parents('RoboCup',['机器人竞赛','个人经历'])
        self.assertTrue(self.store.matches_tag(doc,'个人经历'))
        before=self.store.tag_edges()
        with self.assertRaises(ValueError):self.store.set_parents('竞赛',['RoboCup'])
        self.assertEqual(self.store.tag_edges(),before)

    def test_graph_covers_every_unique_file_including_untagged(self):
        a=self.store.upload('tagged.txt',b'tagged')
        b=self.store.upload('untagged.txt',b'untagged')
        self.store.upload('duplicate.txt',b'tagged')
        self.store.edit_documents([a['id']],hashtags=['科研','工作经历'])
        graph=self.store.graph()
        nodes={n['id'] for n in graph['nodes'] if n['kind']=='file'}
        self.assertEqual(nodes,{'file:'+a['id'],'file:'+b['id']})
        self.assertTrue(all(any(e['target']==node for e in graph['edges']) for node in nodes))
        self.assertEqual(sum(e['target']=='file:'+a['id'] for e in graph['edges']),2)

    def test_deleted_tag_stays_deleted_when_ai_finishes(self):
        row=self.store.upload('a.txt',b'content');self.read()
        self.store.create_tag('科研')
        self.store.save_settings({'ai_enabled':True})
        def model(_):
            self.store.delete_tag('科研')
            return json.dumps({'hashtags':['科研'],'summary':'材料摘要','keywords':[]})
        self.store.ai=model;self.store.understand_one()
        self.assertEqual(self.store.documents()[0]['hashtags'],[])
        self.assertNotIn('科研',[t['name'] for t in self.store.catalog()['hashtags']])

    def test_merge_aliases_and_manual_tags_survive_new_ai_result(self):
        row=self.store.upload('a.txt',b'content');self.read()
        self.store.edit_documents([row['id']],hashtags=['机器人比赛2025','获奖证书'])
        self.store.rename_tag('机器人比赛2025','RoboCup')
        self.assertIn('RoboCup',self.store.documents()[0]['hashtags'])
        self.store.save_settings({'ai_enabled':True})
        self.store.ai=lambda _:json.dumps({'hashtags':['其他分类'],'summary':'新版摘要','keywords':[]})
        self.store.understand_one()
        self.assertIn('RoboCup',self.store.documents()[0]['hashtags'])
        self.assertNotIn('其他分类',self.store.documents()[0]['hashtags'])

    def test_parent_choice_persists_across_restart(self):
        self.store.create_tag('RoboCup')
        self.store.set_parents('RoboCup',[])
        self.store.db.close();self.store=Store(self.temp.name)
        self.assertEqual(self.store.parents_of('RoboCup'),[])

    def test_usage_importance_and_pin_sorting_do_not_change_sync_revision(self):
        a=self.store.upload('a.txt',b'a');b=self.store.upload('b.txt',b'b');c=self.store.upload('c.txt',b'c')
        self.store.record_access(a['id'])
        self.assertEqual(self.store.documents()[0]['id'],a['id'])
        self.store.edit_documents([b['id']],importance=3)
        self.assertEqual(self.store.documents()[0]['id'],b['id'])
        self.store.edit_documents([c['id']],pinned=True)
        self.assertEqual(self.store.documents()[0]['id'],c['id'])
        self.assertEqual(self.store.file(c['id'])['revision'],c['revision'])

    def test_alias_validation_and_zip_name_collisions(self):
        a=self.store.upload('a.txt',b'a');b=self.store.upload('b.txt',b'b')
        for alias in ('../escape.txt','x/y.txt','CON.txt','bad.pdf'):
            with self.assertRaises(ValueError):self.store.edit_documents([a['id']],display_name=alias)
        self.store.edit_documents([a['id']],display_name='同名.txt')
        self.store.edit_documents([b['id']],display_name='同名.txt')
        target=Path(self.temp.name)/'collision.zip';self.store.export_zip(target)
        with zipfile.ZipFile(target) as z:
            self.assertEqual(set(z.namelist()),{'同名.txt','同名 (2).txt'})

    def test_export_refuses_changed_content(self):
        row=self.store.upload('a.txt',b'old')
        (self.store.vault/'a.txt').write_bytes(b'new')
        with self.assertRaises(ValueError):self.store.export_zip(Path(self.temp.name)/'stale.zip',ids=[row['id']])

    def test_export_preview_matches_archive_aliases_deduplication_and_sources(self):
        first = self.store.upload('原始资料/一.txt', b'first')
        duplicate = self.store.upload('重复/一.txt', b'first')
        second = self.store.upload('原始资料/二.txt', b'second')
        ids = [first['id'], duplicate['id'], second['id']]
        self.store.edit_documents([first['id']], display_name='材料组')
        self.store.edit_documents([second['id']], display_name='材料组')
        before = self.snapshot()

        preview = self.store.preview_export(ids=ids)
        entries = preview['entries']
        self.assertEqual([entry['name'] for entry in entries], ['材料组.txt', '材料组 (2).txt'])
        self.assertEqual(set(entries[0]['ids']), {first['id'], duplicate['id']})
        self.assertEqual(entries[0]['source_path'], '原始资料/一.txt')
        self.assertEqual(entries[0]['original_paths'], ['原始资料/一.txt', '重复/一.txt'])
        target = Path(self.temp.name) / 'preview.zip'
        self.assertEqual(self.store.export_zip(target, ids=ids, plan_token=preview['plan_token']), 2)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.namelist(), [entry['name'] for entry in entries])
            self.assertEqual([item.file_size for item in archive.infolist()], [entry['size'] for entry in entries])
        self.assertEqual(self.snapshot(), before)

    def test_export_preview_refuses_alias_change_before_writing(self):
        row = self.store.upload('source.txt', b'contents')
        ids = [row['id']]
        preview = self.store.preview_export(ids=ids)
        self.store.edit_documents(ids, display_name='changed')
        target = Path(self.temp.name) / 'outdated.zip'
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.store.export_zip(target, ids=ids, plan_token=preview['plan_token'])
        self.assertFalse(target.exists())

    def test_immediate_external_rename_preserves_identity_and_virtual_metadata(self):
        import os
        row=self.store.upload('new.txt',b'new file')
        self.store.edit_documents([row['id']],display_name='虚拟名字',hashtags=['科研'])
        target=self.store.vault/'renamed.txt'
        (self.store.vault/'new.txt').rename(target)
        self.store.scan()
        self.assertEqual(self.store.file(row['id'])['deleted'],0)
        os.utime(target,(time.time()-3,time.time()-3));self.store.scan()
        document=self.store.documents()[0]
        self.assertEqual(document['id'],row['id'])
        self.assertEqual(document['path'],'renamed.txt')
        self.assertEqual(document['name'],'虚拟名字.txt')
        self.assertEqual(document['hashtags'],['科研'])


if __name__=='__main__':unittest.main()
