import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from smartbox.core import Store, extract


class AssistantFixture:
    preview_ask = Store.preview_ask
    ask = Store.ask

    def __init__(self):
        self.lock = threading.RLock()
        self.rows = [
            {'id': 'a', 'name': '项目报告.txt', 'path': '项目报告.txt', 'revision': 1,
             'text': '摘要\n' + '背景资料。\n' * 700 + '预算为五万元', 'hashtags': ['科研']},
            {'id': 'b', 'name': '比赛记录.txt', 'path': '比赛记录.txt', 'revision': 1,
             'text': '比赛报名费为二百元', 'hashtags': ['竞赛']},
        ]
        self.requests = []

    def get(self, key):
        return key == 'ai_enabled'

    def documents(self, include_text=False):
        return self.rows

    def material_library(self):
        return []

    def matches_tag(self, row, tag):
        return tag in row['hashtags']

    def ai(self, messages):
        self.requests.append(json.loads(messages[-1]['content']))
        return '参考来源 [1]'


class AssistantPreviewTests(unittest.TestCase):
    def setUp(self):
        self.store = AssistantFixture()

    def test_empty_scope_never_uses_other_tags(self):
        with self.assertRaisesRegex(ValueError, '所选标签'):
            self.store.ask('预算多少', '无匹配')
        self.assertEqual(self.store.requests, [])

    def test_preview_and_send_use_exact_excerpt_of_selected_source(self):
        preview = self.store.preview_ask('预算多少')
        self.assertEqual(self.store.requests, [])
        self.assertEqual(preview['sources'][0]['id'], 'a')
        self.assertIn('预算为五万元', preview['sources'][0]['excerpt'])
        result = self.store.ask('预算多少', source_ids=['a'], selection_token=preview['selection_token'])
        sources = self.store.requests[0]['sources']
        self.assertEqual([row['name'] for row in sources], ['项目报告.txt'])
        self.assertEqual(sources[0]['content'], preview['sources'][0]['excerpt'])
        self.assertEqual(result['sources'][0]['source'], 1)
        self.assertEqual(result['sources'][0]['excerpt'], preview['sources'][0]['excerpt'])
        self.assertTrue(result['sources'][0]['location'].startswith('第 '))

    def test_scope_and_stale_preview_are_checked_before_ai_call(self):
        preview = self.store.preview_ask('预算多少', '科研')
        with self.assertRaisesRegex(ValueError, '预览范围'):
            self.store.ask('预算多少', '科研', source_ids=['b'], selection_token=preview['selection_token'])
        self.store.rows[0]['revision'] += 1
        with self.assertRaisesRegex(ValueError, '已变化'):
            self.store.ask('预算多少', '科研', source_ids=['a'], selection_token=preview['selection_token'])
        self.assertEqual(self.store.requests, [])

    def test_structured_citation_stops_at_page_boundary(self):
        self.store.rows[0].update(path='报告.pdf', text='无关页内容\n预算为五万元', source_spans=json.dumps([
            {'start': 0, 'end': 5, 'label': '第 1 页'}, {'start': 6, 'end': 12, 'label': '第 2 页'},
        ]))
        preview = self.store.preview_ask('预算多少', '科研')
        self.assertEqual(preview['sources'][0]['location'], '第 2 页')
        self.assertEqual(preview['sources'][0]['excerpt'], '预算为五万元')


class LocatedReadTests(unittest.TestCase):
    def test_pdfium_recovers_when_the_original_pdf_reader_rejects_structure(self):
        from reportlab.pdfgen import canvas
        from pypdf.errors import PdfReadError
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'recover.pdf'
            pdf=canvas.Canvas(str(path))
            pdf.drawString(50,650,'Recovered searchable PDF text')
            pdf.save()
            with patch('pypdf.PdfReader',side_effect=PdfReadError('Could not read Boolean object')):
                result=extract(path)
            self.assertIn('Recovered searchable PDF text',result[0])
            self.assertEqual(result.locations[0]['label'],'第 1 页')

    def test_presentation_reads_text_without_opening_media_members(self):
        from smartbox.material_extract import extract_materials
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'big.pptx'
            cache=Path(folder)/'cache'
            with zipfile.ZipFile(path,'w') as package:
                package.writestr('ppt/slides/slide1.xml','<s xmlns:a="urn:draw"><a:p><a:t>lecture content</a:t></a:p></s>')
                package.writestr('ppt/media/video.mp4', b'video is not a parse target')
                package.writestr('ppt/media/image.png', b'image is not a parse target')
            original=zipfile.ZipFile.open
            def open_text_only(archive,name,*args,**kwargs):
                self.assertNotIn('/media/', getattr(name,'filename',name))
                return original(archive,name,*args,**kwargs)
            with patch.object(zipfile.ZipFile,'open',open_text_only):
                self.assertIn('lecture content',extract(path)[0])
                extract_materials(path,cache)
            manifest=json.loads((cache/'manifest.json').read_text(encoding='utf8'))
            self.assertEqual(manifest['items'],[])

    def test_scanned_page_is_indexed_locally_with_its_own_citation(self):
        from PIL import Image
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas

        data = io.BytesIO()
        pdf = canvas.Canvas(data, pagesize=(360, 420))
        pdf.drawString(20, 370, 'Introduction to project budgeting and evaluation')
        pdf.showPage()
        pdf.drawImage(ImageReader(Image.new('RGB',(360,420),'white')),0,0,width=360,height=420)
        pdf.drawString(200, 20, '2')
        pdf.save()
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                fid = store.upload('扫描件.pdf',data.getvalue())['id']
                store.save_settings({'ai_enabled': True})
                store.ai = lambda *_args, **_kwargs: self.fail('扫描索引不应使用远程服务')
                with patch('smartbox.pdf_text.WINDOWS', True), \
                        patch('smartbox.core.bounded_extract', side_effect=extract), \
                        patch('smartbox.pdf_text.ocr_images', side_effect=lambda paths, **_: {
                            str(p): '扫描材料预算为五万元' for p in paths
                        }) as ocr:
                    self.assertTrue(store.read_one())
                self.assertEqual([p.name for p in ocr.call_args_list[0].args[0]], ['page-2.png'])
                document = store.file(fid)
                self.assertEqual(document['state'], 'ready')
                self.assertIn('扫描材料预算为五万元',document['summary'])
                self.assertIn('Introduction',document['text'])
                matches, _ = store.search('五万元', semantic=False, kind='file')
                self.assertEqual([row['id'] for row in matches], [fid])
                preview = store.preview_ask('预算是否为五万元')
                self.assertEqual(preview['sources'][0]['location'], '第 2 页')
                store.understand_one()
            finally:
                store.db.close()

    def test_pdf_spans_and_existing_index_backfill(self):
        from reportlab.pdfgen import canvas
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            buffer = io.BytesIO()
            pdf = canvas.Canvas(buffer)
            pdf.drawString(20, 30, 'Introduction')
            pdf.showPage()
            pdf.drawString(20, 30, 'Expected budget is 17000.')
            pdf.save()
            document = store.upload('report.pdf', buffer.getvalue())
            with patch('smartbox.core.bounded_extract', side_effect=extract):
                self.assertTrue(store.read_one())
                store.db.execute("UPDATE files SET source_spans=NULL,state='ready',summary='保留原有理解' WHERE id=?", (document['id'],))
                store.db.commit()
                self.assertTrue(store.read_one())
                self.assertFalse(store.read_one())
            preview = store.preview_ask('expected budget')
            self.assertEqual(preview['sources'][0]['location'], '第 2 页')
            self.assertIn('17000', preview['sources'][0]['excerpt'])
            self.assertEqual(store.file(document['id'])['summary'], '保留原有理解')
            self.assertEqual(store.file(document['id'])['state'], 'ready')
            store.db.close()

    def test_powerpoint_location_uses_the_presentation_order(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'reordered.pptx'
            with zipfile.ZipFile(path, 'w') as ppt:
                ppt.writestr('ppt/presentation.xml', '<p:presentation xmlns:p="p" xmlns:r="r"><p:sldIdLst><p:sldId id="1" r:id="second"/><p:sldId id="2" r:id="first"/></p:sldIdLst></p:presentation>')
                ppt.writestr('ppt/_rels/presentation.xml.rels', '<Relationships><Relationship Id="first" Target="slides/slide1.xml" Type="x/slide"/><Relationship Id="second" Target="slides/slide2.xml" Type="x/slide"/></Relationships>')
                ppt.writestr('ppt/slides/slide1.xml', '<p:sld xmlns:p="p" xmlns:a="a"><a:t>Budget</a:t></p:sld>')
                ppt.writestr('ppt/slides/slide2.xml', '<p:sld xmlns:p="p" xmlns:a="a"><a:t>Cover</a:t></p:sld>')
            parsed = extract(path)
            self.assertEqual(parsed[0], 'Cover\nBudget')
            self.assertEqual(parsed.locations[1]['label'], '第 2 张幻灯片')
