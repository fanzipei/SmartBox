import json
import os
import tempfile
import unittest
from pathlib import Path

from smartbox.core import Store, digest
from smartbox.documents_intake import DocumentsIntake


class DesktopOrganizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Documents'
        self.root.mkdir()
        self.store = Store(Path(self.temp.name) / 'data', self.root / 'SmartBox', file_library_only=True)
        self.addCleanup(self.store.db.close)

    def test_scan_excludes_system_metadata(self):
        for name in ('desktop.ini', 'Thumbs.DB', '.DS_Store', 'meaningful.ini'):
            path = self.store.vault / name
            path.write_text('section', encoding='utf8')
            os.utime(path, (1, 1))
        self.store.scan()
        self.assertEqual([row['path'] for row in self.store.documents()], ['meaningful.ini'])

    def test_intake_waits_for_stability_keeps_uncertain_and_never_overwrites(self):
        self.store.save_settings({'documents_intake':True})
        (self.store.vault/'文档材料').mkdir()
        (self.store.vault/'成果库').mkdir()
        ppt = self.root / 'lesson.pptx'
        ppt.write_bytes(b'incoming')
        (self.store.vault / 'PPT').mkdir()
        existing = self.store.vault / 'PPT' / ppt.name
        existing.write_bytes(b'older')
        proposal = self.root / 'draft.docx'
        proposal.write_bytes(b'proposal')
        award = self.root / 'award.jpg'
        award.write_bytes(b'image')
        unknown = self.root / 'unknown.pdf'
        unknown.write_bytes(b'unknown')
        (self.root / 'Unmanaged').mkdir()
        nested = self.root / 'Unmanaged' / 'nested.pptx'
        nested.write_bytes(b'nested')
        texts = {proposal: '项目申报书\n申请单位：某大学', award: '荣誉证书\n荣获一等奖'}
        intake = DocumentsIntake(self.store, self.root, lambda path: (texts.get(path, ''), ''), digest)
        intake.scan()
        self.assertTrue(ppt.exists())
        intake.scan()
        self.assertEqual(existing.read_bytes(), b'older')
        self.assertEqual((existing.parent / 'lesson (2).pptx').read_bytes(), b'incoming')
        self.assertTrue((self.store.vault / '文档材料' / proposal.name).is_file())
        self.assertTrue((self.store.vault / '成果库' / award.name).is_file())
        self.assertFalse(proposal.exists())
        self.assertFalse(award.exists())
        self.assertFalse(ppt.exists())
        self.assertTrue(unknown.exists())
        self.assertTrue(nested.exists())

    def test_reprocess_manual_modes_scoped_to_workspace(self):
        lesson = self.store.upload('PPT/lesson.txt', b'approach')
        other = self.store.upload('文档材料/report.txt', b'other')
        for row in (lesson, other):
            self.store.edit_documents([row['id']], ['人工检查'])
        self.assertEqual(self.store.reprocess_files('PPT', True), {'queued': 1})
        self.assertEqual(json.loads(self.store.file(lesson['id'])['hashtags']), ['人工检查'])
        self.assertEqual(self.store.reprocess_files('PPT', False), {'queued': 1})
        current = self.store.file(lesson['id'])
        self.assertEqual(json.loads(current['hashtags']), [])
        self.assertFalse(current['tag_manual'])
        self.assertEqual(current['state'], 'pending')
        self.assertEqual(json.loads(self.store.file(other['id'])['hashtags']), ['人工检查'])


    def test_undo_restores_file_and_suppresses_repeat_after_restart(self):
        self.store.save_settings({'documents_intake':True})
        (self.store.vault/'PPT').mkdir()
        source = self.root / 'lesson.pptx'
        source.write_bytes(b'presentation')
        extract = lambda path: ('', '')
        intake = DocumentsIntake(self.store, self.root, extract, digest)
        intake.scan()
        intake.scan()
        records = intake.notifications(0)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['path'], 'PPT/lesson.pptx')
        source.write_bytes(b'different contents')
        with self.assertRaisesRegex(ValueError, '同名'):
            intake.undo(records[0]['id'])
        self.assertEqual(source.read_bytes(), b'different contents')
        source.unlink()
        self.assertEqual(intake.undo(records[0]['id']), {'ok': True})
        self.assertEqual(intake.notifications(0), [])
        self.assertEqual(source.read_bytes(), b'presentation')
        restarted = DocumentsIntake(self.store, self.root, extract, digest)
        restarted.scan()
        restarted.scan()
        self.assertTrue(source.exists())
        self.assertFalse((self.store.vault / 'PPT' / source.name).exists())
        source.write_bytes(b'new presentation')
        restarted.scan()
        restarted.scan()
        self.assertFalse(source.exists())
        self.assertEqual(len(restarted.notifications(0)), 1)


    def test_history_is_deduplicated_and_persisted_per_workspace(self):
        (self.store.vault / 'PPT').mkdir()
        self.store.remember_file_search('指针', 'PPT')
        self.store.remember_file_search('C语言', 'PPT')
        self.store.remember_file_search('Ｃ语言', 'PPT')
        self.store.remember_file_search('总览')
        reopened = Store(self.store.home,file_library_only=True)
        try:
            self.assertEqual(reopened.recent_file_searches('PPT'), ['Ｃ语言', '指针'])
            self.assertEqual(reopened.recent_file_searches(), ['总览'])
        finally:
            reopened.db.close()

    def test_blank_workspace_custom_folder_route_search_and_undo(self):
        from smartbox.workspaces import configure_workspace,workspace_catalog
        self.assertFalse(self.store.get('documents_intake'))
        self.assertEqual(workspace_catalog(self.store.vault),{})
        intake=DocumentsIntake(self.store,self.store.vault,lambda path:('住宿发票',''),digest,vault_root=True)
        source=self.store.vault/'报销发票.txt'
        source.write_bytes(b'abc')
        intake.scan();intake.scan()
        self.assertTrue(source.exists())
        out=configure_workspace(self.store,dict(action='create',name='出行',description='用于整理差旅报销、住宿发票和行程单'))
        self.assertIn('发票',out['keywords'])
        self.assertTrue((self.store.vault/'出行'/'README'/'config.json').exists())
        intake.scan();intake.scan()
        self.assertFalse(source.exists())
        record=intake.notifications(0)[0]
        target=self.store.vault/record['path']
        os.utime(target,(1,1))
        self.store.scan()
        self.assertEqual(len(self.store.documents()),1)
        found,_=self.store.search('差旅',False)
        self.assertEqual(len(found),1)
        intake.undo(record['id'])
        intake.scan();intake.scan()
        self.assertTrue(source.exists())
        self.assertEqual(source.read_bytes(),b'abc')

    def test_no_phantom_folders_and_ambiguous_match(self):
        from smartbox.workspaces import configure_workspace
        self.store.save_settings({'documents_intake':True})
        path=self.root/'lecture.pptx'
        path.write_bytes(b'lesson')
        intake=DocumentsIntake(self.store,self.root,lambda path:('项目汇报',''),digest)
        for name in ['../危险','README','NUL','a/b','.hidden']:
            with self.assertRaises(ValueError):
                configure_workspace(self.store,dict(action='create',name=name))
        for name in ['会议','客户']:
            configure_workspace(self.store,dict(action='create',name=name,description='项目汇报'))
        intake.scan();intake.scan()
        self.assertTrue(path.exists())
        self.assertFalse((self.store.vault/'PPT').exists())
        configure_workspace(self.store,dict(action='edit',name='会议',description='项目汇报',auto=False))
        intake.scan();intake.scan()
        self.assertTrue((self.store.vault/'客户'/path.name).exists())
