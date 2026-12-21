
from contextlib import ExitStack
import io
import json
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image
from pypdf import PdfWriter

from smartbox.core import Store
from smartbox.file_thumbnails import file_preview
from smartbox.file_understanding import short_file_summary


class FilePreviewTests(unittest.TestCase):
    def test_image_pdf_and_presentation_thumbnails(self):
        with tempfile.TemporaryDirectory() as home, ExitStack() as cleanup:
            store = Store(home, file_library_only=True)
            cleanup.callback(store.db.close)
            picture = io.BytesIO()
            Image.new('RGB', (350, 200), '#588c6b').save(picture, 'PNG')
            pdf = io.BytesIO()
            writer = PdfWriter()
            writer.add_blank_page(width=200, height=300)
            writer.write(pdf)
            ppt = io.BytesIO()
            with ZipFile(ppt, 'w') as deck:
                deck.writestr('docProps/thumbnail.png', picture.getvalue())
            for path, data in [('map.png', picture), ('scan.pdf', pdf), ('slides.pptx', ppt)]:
                row = store.upload(path, data.getvalue())
                preview = file_preview(store,row['id'])
                with Image.open(io.BytesIO(preview)) as result:
                    self.assertEqual(result.format,'JPEG')
                    self.assertLessEqual(result.width,192)
                    self.assertLessEqual(result.height,144)
                    if path.endswith(('.png','.pptx')):
                        self.assertGreater(result.width,result.height)
            text = store.upload('notes.txt', b'plain text')
            self.assertIsNone(file_preview(store,text['id']))

    def test_summary_removes_boilerplate_and_title_repetition(self):
        self.assertEqual(short_file_summary('文件名是道通报价单，含税报价为90000元。', filenames=('道通报价单.docx',)),
                         '含税报价为90000元')
        self.assertEqual(short_file_summary('这是一份王小明的简历。曾在示例大学担任特任讲师。',
                                            filenames=('王小明简历.docx',)),
                         '曾在示例大学担任特任讲师')
        self.assertEqual(short_file_summary('AISFuser 模型。通过捕捉时序属性提升海上轨迹预测精度。',
                                            filenames=('AISfuser.pdf',)),
                         '通过捕捉时序属性提升海上轨迹预测精度')
        self.assertEqual(short_file_summary('文件名是“在留卡”，未提供正文。', filenames=('在留卡.pdf',)), '')
        self.assertEqual(short_file_summary('该文件为道通报价单。主要内容包括动作闭环设计。',
                                            filenames=('道通报价单.pdf',)), '动作闭环设计')

    def test_compact_summary_reuses_legacy_ai_text_and_prefers_dedicated_summary(self):
        self.assertEqual(len(short_file_summary('研' * 90)),32)
        self.assertEqual(short_file_summary('摘要：说明课程内容。'),'说明课程内容')
        with tempfile.TemporaryDirectory() as home:
            store = Store(home,file_library_only=True)
            try:
                with store.db:
                    store.db.execute("INSERT INTO files(id,path,hash,size,summary,updated) VALUES(?,?,?,?,?,?)",
                                     ('id','notes.txt','digest',1,'教' * 85,0))
                self.assertEqual(len(store.documents()[0]['short_summary']),32)
                with store.db:
                    store.db.execute('INSERT INTO file_understanding VALUES(?,?)',
                                     ('digest',json.dumps({'short_summary':'C语言指针与数组练习'},ensure_ascii=False)))
                self.assertEqual(store.documents()[0]['short_summary'],'C语言指针与数组练习')
            finally:
                store.db.close()

