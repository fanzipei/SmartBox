import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from smartbox.core import Store, extract
from smartbox.file_understanding import local_document_type, merge_understanding, skill_guidance, verified_understanding
from smartbox.workspaces import workspace_catalog


class FileLibraryTests(unittest.TestCase):
    def test_file_type_boundaries_prioritize_purpose(self):
        cases = [
            ('考察邀请.docx','诚邀贵院专家来访。访问期间安排一场联合研讨会。','行政材料'),
            ('青年计算论坛征稿通知.docx','诚邀提交会议论文并参加学术研讨会。','会议材料'),
            ('年度大会邀请函.docx','诚邀参加年度学术大会，附参会注册方式。会后可访问实验室。','会议材料'),
            ('合作教授聘任人员申请表.docx','现任岗位、所在单位与协议期限。','人事材料'),
            ('高速计算资源需求.docx','现申请计算资源用于模拟，资源配额按量计费。','申报材料'),
            ('材料模拟计划.docx','Materials Research Plan\nTask 1: validate the dataset.\nResearch Roadmap: review the results.','项目材料'),
            ('交付系统操作演示.mp4','登录系统，上传与预览，校验处理结果。','项目材料'),
            ('试验报告讲稿.txt','接下来介绍测试结果。这一页介绍数据。感谢各位聆听。','汇报演示'),
            ('会议录屏.mp4','主持人介绍今天的议题。',''),
        ]
        for filename,body,expected in cases:
            with self.subTest(filename=filename):
                self.assertEqual(local_document_type(filename,body),expected)
        self.assertIn('兼职人员申请',skill_guidance())

    def test_file_service_removes_generated_assets_and_hides_retired_workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            legacy = Store(folder)
            document = legacy.vault/'成果库'/'source.txt'
            document.parent.mkdir()
            document.write_text('source',encoding='utf-8')
            (legacy.vault/'文献').mkdir()
            (legacy.material_root/'generated.png').write_bytes(b'generated preview')
            legacy.db.close()
            store = Store(folder,file_library_only=True)
            try:
                self.assertFalse(store.material_root.exists())
                self.assertEqual(store.db.execute('SELECT count(*) FROM materials').fetchone()[0],0)
                self.assertNotIn('文献',workspace_catalog(store.vault))
                self.assertEqual(document.read_text(encoding='utf-8'),'source')
            finally:
                store.db.close()

    def test_slide_chart_is_indexed_with_its_slide_location(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'report.pptx'
            with ZipFile(path,'w') as package:
                package.writestr('ppt/slides/slide1.xml','<s xmlns:a="urn:a"><a:p><a:t>年度报告</a:t></a:p></s>')
                package.writestr('ppt/slides/_rels/slide1.xml.rels',
                                 '<Relationships><Relationship Type="urn:office/chart" Target="../charts/chart1.xml"/></Relationships>')
                package.writestr('ppt/charts/chart1.xml',
                                 '<c:chart xmlns:c="urn:c"><c:title><c:v>年度访客</c:v></c:title>'
                                 '<c:ser><c:cat><c:v>一月</c:v></c:cat><c:val><c:v>42</c:v></c:val></c:ser></c:chart>')
            result = extract(path)
            self.assertIn('年度访客',result[0])
            self.assertIn('数值：42',result[0])
            self.assertIn('图表',result.locations[-1]['label'])

    def test_fields_require_original_evidence(self):
        evidence = '申报类别：创新能力建设'
        result = verified_understanding({'document_type':'申报材料','fields':{
            '申报类别':{'value':'创新能力建设','quote':evidence},
            '申报状态':{'value':'获批','quote':evidence},
        }},evidence)
        self.assertEqual(list(result['fields']),['申报类别'])

    def test_application_category_uses_the_explicit_form_field(self):
        evidence = '计划类别： 创新能力建设 平台类别： 科技创新平台建设'
        result = verified_understanding({'document_type':'申报材料','fields':{
            '申报类别':{'value':'平台类别','quote':'平台类别： 科技创新平台建设'},
        }},evidence)
        self.assertEqual(result['fields']['申报类别']['value'],'创新能力建设')

    def test_reanalysis_preserves_verified_fields_and_visual_evidence(self):
        previous = {'type':'申报材料','fields':{'申报类别':{'value':'创新能力建设','quote':'计划类别：创新能力建设'}},
                    'visual':{'location':'第 1 页','description':'申报书封面'}}
        current = {'type':'申报材料','fields':{'负责人':{'value':'张三','quote':'负责人：张三'}}}
        self.assertEqual(merge_understanding(previous,{}),previous)
        merged = merge_understanding(previous,current)
        self.assertEqual(set(merged['fields']),{'申报类别','负责人'})
        self.assertEqual(merged['visual'],previous['visual'])
        reclassified = merge_understanding(previous,{'type':'人事材料','fields':{}},confirmed_type='人事材料')
        self.assertEqual(reclassified['type'],'人事材料')
        self.assertNotIn('申报类别',reclassified['fields'])
        self.assertEqual(reclassified['visual'],previous['visual'])

    def test_visual_evidence_stays_searchable_when_text_model_omits_type(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder,file_library_only=True)
            try:
                store.save_settings({'ai_enabled':True,'myllm_enabled':True})
                row = store.upload('图.jpg',b'placeholder')
                with store.db:
                    store.db.execute("UPDATE files SET parse_state='ready',text='图表' WHERE id=?",(row['id'],))
                store.ai = lambda _, **options: ('第四季度访客上升' if options.get('visual') else
                                                 '{"hashtags":[],"summary":"图表","keywords":[]}')
                with patch('smartbox.file_visual.visual_excerpt',return_value=('原图','data:image/jpeg;base64,eA==')):
                    store.understand_one()
                docs,_ = store.search('第四季度访客',semantic=False,kind='file')
                self.assertEqual(docs[0]['understanding']['visual']['location'],'原图')
            finally:
                store.db.close()
