import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from smartbox.core import Store
from smartbox.material_extract import extract_materials


class PdfFigureTests(unittest.TestCase):
    def test_captionless_vector_pdf_becomes_searchable_without_ocr_or_ai(self):
        content = io.BytesIO()
        pdf = canvas.Canvas(content, pagesize=(420, 400))
        pdf.setLineWidth(2)
        for x in (30, 150, 270):
            pdf.rect(x, 195, 75, 42)
        for x in (105, 225):
            pdf.line(x, 216, x+45, 216)
            pdf.line(x+36, 222, x+45, 216)
            pdf.line(x+36, 210, x+45, 216)
        pdf.showPage()
        for y in (120, 150, 180, 210, 240):
            pdf.line(30, y, 390, y)
        for x in (30, 120, 210, 300, 390):
            pdf.line(x, 120, x, 240)
        pdf.save()
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            try:
                source = store.upload('研究示例.pdf', content.getvalue())
                store.edit_documents([source['id']], hashtags=['科研'])
                self.assertTrue(store.extract_material_one())
                self.assertFalse(store.db.execute('SELECT 1 FROM material_image_index').fetchone())
                rows, _ = store.search('论文流程图', semantic=False, kind='material')
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['sources'][0]['locator'], '第 1 页 / 矢量图 1')
                self.assertIn('流程框与连接线', rows[0]['search_excerpt'])
                self.assertEqual(sum(row['asset_kind']=='image' for row in store.material_library()), 1)
            finally:
                store.db.close()

    def test_tiles_with_one_caption_make_one_figure(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'plots.pdf'
            output = Path(directory) / 'cache'
            pdf = canvas.Canvas(str(source), pagesize=(420, 400))
            for x, color in [(30, 'red'), (105, 'blue'), (200, 'green')]:
                image = ImageReader(Image.new('RGB', (100, 100), color))
                pdf.drawImage(image, x, 235, 75, 75)
            pdf.drawString(30, 213, 'Fig. 11. Performance comparison of the three panels.')
            pdf.drawImage(ImageReader(Image.new('RGB', (100, 100), 'yellow')), 30, 90, 75, 75)
            pdf.drawString(30, 73, 'Fig. 12. An independent image.')
            pdf.save()
            extract_materials(source, output)
            import json
            data = json.loads((output / 'manifest.json').read_text(encoding='utf8'))
            self.assertEqual(data['warnings'], [])
            images = [item for item in data['items'] if item['kind'] == 'image']
            self.assertEqual([item['locator'] for item in images], ['第 1 页 / 图 11', '第 1 页 / 图 12'])
            with Image.open(output / images[0]['file']) as first:
                colors = set(first.getdata())
                self.assertTrue({(255, 0, 0), (0, 0, 255), (0, 128, 0)} <= colors)
