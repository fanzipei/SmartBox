import os
import time
import tempfile
import unittest
from unittest.mock import patch
from io import BytesIO
from base64 import b64decode

from openpyxl import load_workbook
from smartbox.core import Store, extract


class Workflows(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.store = Store(home.name, file_library_only=True)
        self.addCleanup(self.store.db.close)
        self.call = self.store.workflow_command

    def add(self, name, text):
        path = self.store.vault / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text,encoding='utf8')
        os.utime(path,(time.time()-4,)*2)
        self.store.scan()
        with patch('smartbox.core.bounded_extract',side_effect=extract):
            while self.store.read_one():
                pass
        return path

    def rows(self):
        return self.call(dict(action='list'))['items'][0]['rows']

    def test_lifecycle(self):
        self.add('old.txt','old')
        config = dict(action='save',name='测试',fields=['发明人','专利类型','专利号'],pin=True)
        fid = self.call(config)['id']
        self.assertFalse(self.store.workflow_step())
        text = '友明人 ： 张三；李四\nZL 2020 1 1234567 ． 5'
        path = self.add('new.txt',text)
        self.add('copy.txt',text)
        self.assertTrue(self.store.workflow_step())
        self.assertFalse(self.store.workflow_step())
        row, = self.rows()
        self.assertEqual(row['values'],{'发明人':'张三;李四','专利类型':'发明专利','专利号':'ZL202011234567.5'})
        self.assertTrue(self.store.file(row['id'])['pinned'])
        self.call(dict(action='correct',id=fid,hash=row['hash'],values={'发明人':'=1+1'}))
        self.call(dict(action='retry',id=fid,hash=row['hash']))
        self.store.workflow_step()
        book = load_workbook(BytesIO(b64decode(self.call(dict(action='export',id=fid))['data'])))
        self.assertEqual(book.active['B2'].data_type,'s')
        self.assertEqual(book.active['B2'].value,'=1+1')
        self.call(dict(action='toggle',id=fid))
        self.add('new.txt','发明人：李明')
        self.assertFalse(self.store.workflow_step())
        self.call(dict(action='toggle',id=fid))
        self.assertTrue(self.store.workflow_step())
        path.unlink()
        self.store.scan()
        self.assertEqual(len(self.rows()),1)
        self.call(dict(action='delete',id=fid))
        self.assertEqual(self.call(dict(action='list'))['items'],[])

    def test_tag_scope_and_grounding(self):
        self.add('成果库/证书.txt','样本中有示例大学')
        doc = self.store.documents()[0]
        self.call(dict(action='save',name='清单',tag='专利',scope='成果库',keyword='证书',
                       fields=['单位','项目'],backfill=True))
        self.assertFalse(self.store.workflow_step())
        self.store.edit_documents([doc['id']],hashtags=['专利'])
        self.store.save_settings({'ai_enabled':True,'myllm_enabled':True})
        with patch.object(self.store,'ai',return_value='{"单位":"示例大学","项目":"猜测"}') as ai:
            self.assertTrue(self.store.workflow_step())
            self.assertTrue(ai.call_args.kwargs['understanding'])
        self.assertEqual(self.rows()[0]['values'],{'单位':'示例大学','项目':''})


    def test_combined_patents_split_and_merge(self):
        self.add('bundle.txt','(54) SMART SEARCH\n(71) Applicant: Test\n(72) Inventors: A, B\n(73) Assignee: Example\n'
                 '(10) Patent No.: US 11,000,000 B2\n(45) Date of Patent: Jan. 1, 2025\n'
                 '发明名称：另一件专利\n专利号：ZL202011234567.5\n发明人：张三')
        self.call(dict(action='save',name='专利列表',fields=['专利号','发明人','专利名称'],backfill=True))
        self.assertTrue(self.store.workflow_step())
        self.add('copy2.txt','发明名称：另一件专利\n专利号：ZL 2020 1 1234567．5\n发明人：张三')
        self.assertTrue(self.store.workflow_step())
        us,cn = sorted(self.rows(),key=lambda r:r['values']['专利号'])
        self.assertEqual(us['values'],{'专利号':'US11000000B2','发明人':'A, B','专利名称':'SMART SEARCH'})
        self.assertEqual(len(cn['sources']),2)
        self.assertEqual(cn['values']['发明人'],'张三')
        self.call(dict(action='correct',id=self.store.flows()[0]['id'],hash=cn['hash'],values={'发明人':'李四'}))
        self.assertEqual(self.rows()[1]['values']['发明人'],'李四')
        self.assertEqual(self.rows()[0]['values']['发明人'],'A, B')

    def test_invalid_label_does_not_block_other_flows(self):
        with self.assertRaises(ValueError):
            self.call(dict(action='save',name='无效',tag='a,b',fields=['作者']))
        self.assertEqual(self.call(dict(action='list'))['items'],[])
    def test_patent_export_split_with_sources(self):
        self.add('清单.txt','证书号第1号\n发明名称：第一项\n专利号：ZL202011234567.5\n'
                 '证书号第2号\n发明名称：第二项\n专利号：ZL202011234568.X')
        self.add('单独.txt','专利号：ZL 2020 1 1234567．5')
        fid=self.call(dict(action='save',name='专利列表',fields=['专利号','专利名称'],backfill=True))['id']
        while self.store.workflow_step():
            pass
        rows=self.rows()
        self.assertEqual(len(rows),2)
        self.assertEqual(len(rows[0]['sources']),2)
        self.assertEqual(rows[1]['values']['专利名称'],'第二项')
        book=load_workbook(BytesIO(b64decode(self.call(dict(action='export',id=fid))['data'])))
        self.assertEqual(book['专利列表'].max_row,3)
        self.assertEqual(book['来源明细'].max_row,4)

    def test_feedback_reversible_and_scoped(self):
        self.add('first.txt','单位：甲校')
        self.add('second.txt','单位：甲校\n负责人：甲校')
        self.add('third.txt','单位：甲校分校')
        config=dict(action='save',name='项目',fields=['单位','负责人'],backfill=True)
        fid=self.call(config)['id']
        self.call(dict(config,name='另一个工作流'))
        while self.store.workflow_step():
            pass
        first=self.rows()[0]
        self.call(dict(action='correct',id=fid,hash=first['hash'],values={'单位':'乙校'},learn={'单位':'甲校'}))
        self.add('future.txt','单位：甲校\n新增')
        while self.store.workflow_step():
            pass
        a,b,c,d=self.rows()
        self.assertEqual(a['manual'],{'单位':'乙校'})
        self.assertEqual(b['values'],{'单位':'乙校','负责人':'甲校'})
        self.assertEqual(c['values']['单位'],'甲校分校')
        self.assertEqual(d['values']['单位'],'乙校')
        items=self.call(dict(action='list'))['items']
        self.assertEqual(items[1]['rows'][0]['values']['单位'],'甲校')
        self.call(dict(action='forget',id=fid,rule=items[0]['rules'][0]['id']))
        self.assertEqual(self.rows()[1]['values']['单位'],'甲校')
        self.assertEqual(self.rows()[0]['values']['单位'],'乙校')
        self.call(dict(action='correct',id=fid,hash=first['hash'],reset=['单位']))
        self.assertEqual(self.rows()[0]['values']['单位'],'甲校')
    def test_aggregate_zip_deduplicates_members(self):
        from zipfile import ZipFile
        from smartbox.bundles import read_bundle
        from unittest.mock import Mock
        path=self.add('原始.txt','某项目原始资料')
        z=self.store.vault/'成果.zip'
        with ZipFile(z,'w') as bundle:
            bundle.write(path,'目录/另一个名字.txt')
            bundle.writestr('b.txt','新增文件内容')
            bundle.writestr('c.txt','新增文件内容')
            bundle.writestr('README/note.txt','排除')
        parse=Mock(side_effect=extract)
        data,summary,metadata=read_bundle(self.store,z,parse)
        self.assertIn('3 份文件',summary)
        self.assertEqual(parse.call_count,1)
        self.assertIn('新增文件内容',data[0])
        self.assertEqual(len(metadata['members']),3)
        self.assertIn('id',metadata['members'][0])

    def test_entity_confirmation_and_draft(self):
        self.add('甲.txt','发明人：某甲；某乙')
        self.add('乙.txt','发明人：某甲；某丙')
        config=self.call(dict(action='draft',text='整理国内外专利，列出本人排名'))
        self.assertIn('国家/地区',config['fields'])
        fid=self.call(dict(action='save',name='名单',fields=['发明人','本人排名'],person='张三',backfill=True))['id']
        while self.store.workflow_step():
            pass
        row=self.rows()[0]
        self.call(dict(action='correct',id=fid,hash=row['hash'],values={'发明人':'张三；某乙'},
                       entities={'发明人':['某甲','张三']},confirm=['发明人']))
        r1,r2=self.rows()
        self.assertEqual(r1['checks']['发明人'],'已确认')
        self.assertEqual(r2['values']['发明人'],'张三;某丙')
        self.assertEqual(r2['values']['本人排名'],'1')
        self.assertEqual(r2['checks']['发明人'],'自动纠错')
        self.assertEqual(len(self.call(dict(action='coverage',id=fid))['entries']),2)
        self.assertIn('某甲',self.call(dict(action='proof',file=r2['id'],field='发明人'))['text'])

    def test_evidence_link_and_manual_validation(self):
        self.add('报告.txt','报告初稿')
        base=dict(action='save',fields=['负责人','阶段：枚举(开始|完成)'],backfill=True)
        fid=self.call(dict(base,name='项目清单'))['id']
        self.call(dict(base,name='引用清单',reference=fid))
        while self.store.workflow_step():
            pass
        first=self.rows()[0]
        self.call(dict(action='correct',id=fid,hash=first['hash'],values={'负责人':'李明','阶段':'归档'},confirm=['负责人']))
        primary,other=self.call(dict(action='list'))['items']
        self.assertEqual(primary['rows'][0]['checks']['阶段'],'建议核对')
        self.assertEqual(other['rows'][0]['checks']['负责人'],'引用确认值')
        self.assertEqual(other['rows'][0]['values']['负责人'],'李明')
        self.assertEqual(other['rows'][0]['values']['阶段'],'')

    def test_inferred_value_is_labeled(self):
        self.add('报告.txt','课题总预算为两万元')
        self.store.save_settings({'ai_enabled':True,'myllm_enabled':True})
        self.call(dict(action='save',name='申报清单',fields=['方向：推断','负责人'],backfill=True))
        with patch.object(self.store,'ai',return_value='{"方向":"项目管理","负责人":"猜测"}'):
            self.assertTrue(self.store.workflow_step())
        row=self.rows()[0]
        self.assertEqual(row['checks']['方向'],'推断待核对')
        self.assertEqual(row['values']['负责人'],'')
