"""Compare isolated readers with disposable inputs, including source offsets."""
import base64
from datetime import datetime
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

import av
from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from reportlab.pdfgen import canvas


def fixtures(folder):
    font = ('arial.ttf' if os.name == 'nt' else
            '/System/Library/Fonts/Helvetica.ttc' if sys.platform == 'darwin' else 'DejaVuSans.ttf')
    pic = Image.new('RGB', (1000, 220), 'white')
    ImageDraw.Draw(pic).text((40, 60), 'SMARTBOX 2026', fill='black', font=ImageFont.truetype(font, 80))
    pic.rotate(90, expand=True).save(folder / 'rotated.png')
    if os.name == 'nt':
        chinese = Image.new('RGB', (1200, 230), 'white')
        ImageDraw.Draw(chinese).text((40, 60), '科研成果获奖证书', fill='black',
                                     font=ImageFont.truetype('msyh.ttc', 76))
        chinese.save(folder / '中文.png')
    with av.open(str(folder / 'video.mp4'), 'w') as movie:
        stream = movie.add_stream('mpeg4', rate=2)
        stream.width, stream.height = pic.size
        stream.pix_fmt = 'yuv420p'
        for packet in stream.encode(av.VideoFrame.from_image(pic)) + stream.encode():
            movie.mux(packet)
    path = folder / 'mixed.pdf'
    pdf = canvas.Canvas(str(path), pagesize=(600, 450))
    pdf.drawString(30, 360, 'This first page has a native text layer and should not require OCR.')
    pdf.showPage()
    pdf.drawInlineImage(pic, 40, 120, 500, 110)
    pdf.showPage()
    pdf.drawString(30, 390, 'Figure 3. Text from the last page with an accompanying chart and figure.')
    pdf.showPage()
    pdf.save()
    encrypted = PdfWriter()
    encrypted.add_blank_page(width=100, height=100)
    encrypted.encrypt('test-only')
    encrypted.write(folder / 'protected.pdf')
    doc = Document()
    doc.add_paragraph('教材 🧭 指针与数组')
    row = doc.add_table(1, 2).rows[0].cells
    row[0].text, row[1].text = '单元', '第四讲'
    doc.save(folder / 'word.docx')
    book = Workbook()
    book.active.append(['季度', '合计'])
    book.active.append(['Q1', 994])
    book.create_sheet('登记表').append(['完成日期', datetime(2026, 1, 19)])
    book.save(folder / 'book.xlsx')
    with ZipFile(folder / 'slides.pptx', 'w') as z:
        z.writestr('ppt/presentation.xml', '<p:presentation xmlns:p="urn:p" xmlns:r="urn:r"><p:sldIdLst><p:sldId r:id="B"/><p:sldId r:id="A"/></p:sldIdLst></p:presentation>')
        z.writestr('ppt/_rels/presentation.xml.rels', '<Relationships><Relationship Type="x/slide" Target="slides/slide1.xml" Id="A"/><Relationship Type="x/slide" Target="slides/slide2.xml" Id="B"/></Relationships>')
        for i, heading in enumerate(['结尾', '开场'], 1):
            z.writestr(f'ppt/slides/slide{i}.xml', f'<s xmlns:a="urn:a"><a:p><a:t>{heading}</a:t></a:p></s>')
        z.writestr('ppt/slides/_rels/slide2.xml.rels', '<Relationships><Relationship Type="x/chart" Id="c1" Target="../charts/chart1.xml"/></Relationships>')
        z.writestr('ppt/charts/chart1.xml', '<c:chart xmlns:c="urn:c"><c:title><c:t>统计</c:t></c:title><c:ser><c:val><c:v>157</c:v></c:val></c:ser></c:chart>')
        z.writestr('ppt/media/ignored.mp4', b'ignored-media')
        buf = BytesIO()
        pic.save(buf, 'JPEG')
        z.writestr('docProps/thumbnail.jpeg', buf.getvalue())


def check(folder, worker):
    exe = worker / ('smartbox-parser.exe' if os.name == 'nt' else 'smartbox-parser')
    def run(name, visual=None):
        out = folder / 'out.json'
        out.unlink(missing_ok=True)
        args = [exe, '--extract-file', folder / name, '--extract-output', out]
        if visual:
            req = folder / 'visual.json'
            req.write_text(json.dumps(visual), encoding='utf8')
            args.extend(['--visual', req])
        subprocess.run(args, cwd=folder, check=True, timeout=65, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return json.loads(out.read_text(encoding='utf8'))
    def check_jpeg(data):
        with Image.open(BytesIO(base64.b64decode(data))) as img:
            assert img.format == 'JPEG' and min(img.size) > 0
            img.verify()
    def spans(r):
        return {v['label']:r['text'][v['start']:v['end']] for v in r['locations']}
    names = ['word.docx','book.xlsx','slides.pptx','rotated.png','mixed.pdf','video.mp4']
    if (folder / '中文.png').exists():
        names.append('中文.png')
    start = perf_counter()
    docs = {name:run(name) for name in names}
    print(worker, len(names), 'one-shot reads, seconds', round(perf_counter()-start, 3), flush=True)
    for name, r in docs.items():
        assert not r['error'], (name,r['error'])
        assert all(0 <= v['start'] < v['end'] <= len(r['text']) for v in r['locations'])
    assert '第四讲' in spans(docs['word.docx'])['表格 1，第 1 行']
    assert '994' in docs['book.xlsx']['text'] and '2026-01-19' in docs['book.xlsx']['text']
    if '工作表「登记表」第 1 行' in spans(docs['book.xlsx']):
        assert '2026-01-19' in spans(docs['book.xlsx'])['工作表「登记表」第 1 行']
    slides = docs['slides.pptx']['text']
    assert slides.index('开场') < slides.index('157') < slides.index('结尾') and 'ignored-media' not in slides
    assert '2026' in docs['rotated.png']['text']
    assert '2026' in docs['video.mp4']['text']
    check_jpeg(docs['video.mp4']['ocr_frame'])
    if '中文.png' in docs:
        print('Chinese OCR', docs['中文.png']['text'], flush=True)
    mixed = docs['mixed.pdf']
    pages = spans(mixed)
    assert 'first page' in pages['第 1 页'] and '2026' in pages['第 2 页'] and 'Figure 3' in pages['第 3 页']
    assert mixed['locations'][1]['method'] == 'ocr'
    selected = run('mixed.pdf', mixed)['visual']
    assert selected[0] == '第 3 页'
    check_jpeg(selected[1].split(',',1)[1])
    check_jpeg(run('mixed.pdf', {'proof':'第 2 页'})['image'])
    for name in ['mixed.pdf','slides.pptx']:
        check_jpeg(run(name, {'thumbnail':True})['thumbnail'])
    assert '密码' in run('protected.pdf')['error']
    print('PASS page offsets, charts, order, tables, dates, OCR, video, previews and protected PDF',flush=True)


if __name__ == '__main__':
    with TemporaryDirectory() as tmp:
        fixtures(Path(tmp))
        for worker_dir in sys.argv[1:] or ['build/native-package/worker']:
            check(Path(tmp), Path(worker_dir).resolve())
