"""Bounded worker for embedded media and derived tables. Writes only to its job directory."""
import csv
import hashlib
import io
import json
import mimetypes
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

MAX_ASSET = 64 * 1024 * 1024
MAX_TOTAL = 200 * 1024 * 1024
MEDIA = {'.png': 'image', '.jpg': 'image', '.jpeg': 'image', '.gif': 'image', '.webp': 'image',
         '.bmp': 'image', '.tif': 'image', '.tiff': 'image', '.mp4': 'video', '.mov': 'video',
         '.mkv': 'video', '.avi': 'video', '.wmv': 'video', '.webm': 'video', '.mp3': 'audio',
         '.wav': 'audio', '.m4a': 'audio', '.aac': 'audio', '.ogg': 'audio'}


def extract_materials(source, output):
    source, output = Path(source), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    manifest = {'items': [], 'warnings': [], 'complete': False}
    seen, total = set(), 0

    def publish():
        temp = output / 'manifest.part'
        temp.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf8')
        temp.replace(output / 'manifest.json')

    def warning(message):
        if message not in manifest['warnings']:
            manifest['warnings'].append(message)
        publish()

    def emit(kind, name, data, locator, context='', text=''):
        nonlocal total
        key = (hashlib.sha256(data).hexdigest(), locator)
        if key in seen:
            return
        if len(data) > MAX_ASSET or total + len(data) > MAX_TOTAL or len(manifest['items']) >= 500:
            warning('部分素材超过单项 64 MB、总计 200 MB 或 500 项限制，已跳过')
            return
        seen.add(key)
        suffix = Path(name).suffix.lower() or '.bin'
        filename = key[0] + suffix
        (output / filename).write_bytes(data)
        total += len(data)
        item = {'hash': key[0], 'kind': kind, 'name': name, 'file': filename,
                'mime': mimetypes.guess_type(name)[0] or 'application/octet-stream',
                'locator': locator, 'context': context[:5000], 'text': text[:100000], 'frames': []}
        item['name'] = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', Path(name).stem)[:150] + suffix
        if kind == 'image':
            try:
                from PIL import Image
                Image.MAX_IMAGE_PIXELS = 40000000
                with Image.open(io.BytesIO(data)) as image:
                    image = image.convert('RGB')
                    image.thumbnail((1280, 1280))
                    preview = key[0] + '-frame-0.jpg'
                    image.save(output / preview, format='JPEG', quality=85)
                    item['frames'] = [preview]
            except Exception:
                item['context'] += '\n图像预览生成失败。'
        if kind == 'video':
            try:
                import av
                with av.open(str(output / filename)) as container:
                    stream = next((s for s in container.streams if s.type == 'video'), None)
                    if stream:
                        duration = float(stream.duration * stream.time_base) if stream.duration else (container.duration or 0) / 1000000
                        for index, fraction in enumerate((.1, .5, .9)):
                            target = max(0, duration * fraction)
                            if duration and stream.time_base:
                                container.seek(int(target / float(stream.time_base)), stream=stream, backward=True)
                            for count, frame in enumerate(container.decode(stream)):
                                if frame.time is not None and frame.time < target and count < 300:
                                    continue
                                image = frame.to_image().convert('RGB')
                                image.thumbnail((800, 600))
                                frame_name = key[0] + f'-frame-{index}.jpg'
                                image.save(output / frame_name, format='JPEG', quality=85)
                                item['frames'].append(frame_name)
                                break
            except Exception:
                item['context'] += '\n视频画面抽样失败；仅有来源上下文，未读取音轨。'
        manifest['items'].append(item)
        publish()

    def table(name, rows, locator, context=''):
        rows = [['' if cell is None else str(cell) for cell in row] for row in rows if row]
        if len(rows) < 2 or max((len(row) for row in rows), default=0) < 2:
            return
        buffer = io.StringIO(newline='')
        writer = csv.writer(buffer)
        for row in rows[:2000]:
            writer.writerow([("'"+cell if cell.lstrip().startswith(('=', '+', '-', '@')) else cell) for cell in row[:100]])
            if buffer.tell() > 100000:
                break
        value = buffer.getvalue()
        emit('table', name, ('\ufeff'+value).encode('utf8'), locator, context, value)

    publish()
    try:
        if source.suffix.lower() == '.pdf':
            from pypdf import PdfReader
            import pdfplumber
            import pypdfium2
            from .pdf_figures import figures
            from .pdf_vectors import vector_figures
            try:
                reader = PdfReader(source)
                len(reader.pages)
            except Exception:
                reader = None
            with pdfplumber.open(source) as document, pypdfium2.PdfDocument(source) as rendered:
                for page_index, layout_page in enumerate(document.pages):
                    if page_index >= 200:
                        warning('仅提取前 200 页的素材')
                        break
                    page = None
                    try:
                        page = reader.pages[page_index] if reader else None
                    except Exception:
                        pass
                    try:
                        context = ((page.extract_text() if page is not None else layout_page.extract_text()) or '')[:3000]
                    except Exception:
                        context = ''
                    try:
                        if layout_page.images or layout_page.edges or layout_page.curves:
                            render_page = rendered[page_index]
                            try:
                                for index, (data, suffix, number, evidence) in enumerate(figures(layout_page, page, render_page), 1):
                                    label = f'图 {number}' if number else f'图片 {index}'
                                    source_context = f"图注：{' '.join(evidence.split())}\n{context}" if evidence else context
                                    emit('image', f'{source.stem}-第{page_index+1}页-{label}.{suffix}',
                                         data, f'第 {page_index+1} 页 / {label}', source_context)
                                for index, (data, number, caption, marker) in enumerate(vector_figures(layout_page, render_page), 1):
                                    label = f'矢量图 {index}' + (f'（图 {number}）' if number else '')
                                    evidence = f"图注：{' '.join(caption.split())}\n" if caption else ''
                                    emit('image', f'{source.stem}-第{page_index+1}页-{label}.png',
                                         data, f'第 {page_index+1} 页 / {label}', f'{evidence}{marker}\n{context}')
                            finally:
                                render_page.close()
                    except Exception:
                        warning(f'第 {page_index+1} 页图片读取失败')
                    try:
                        extracted = layout_page.extract_tables()
                        for index, rows in enumerate(extracted):
                            table(f'{source.stem}-第{page_index+1}页-表格{index+1}.csv', rows,
                                  f'第 {page_index+1} 页 / 表格 {index+1}', context+'\n自动提取表格，字段对齐需核对。')
                    except Exception:
                        warning(f'第 {page_index+1} 页表格读取失败')
        elif source.suffix.lower() == '.docx':
            with zipfile.ZipFile(source) as package:
                names = set(package.namelist())
                context = ''
                if 'word/document.xml' in names:
                    context = ' '.join(e.text or '' for e in ET.fromstring(package.read('word/document.xml')).iter()
                                       if e.tag.endswith('}t'))[:5000]
                for name in sorted(names):
                    if not name.startswith('word/media/') or package.getinfo(name).file_size > MAX_ASSET:
                        continue
                    kind = MEDIA.get(Path(name).suffix.lower())
                    if kind:
                        emit(kind, source.stem+'-'+Path(name).name, package.read(name), '内嵌媒体 / '+Path(name).name, context)
        elif source.suffix.lower() == '.xlsx':
            from openpyxl import load_workbook
            book = load_workbook(source, read_only=True, data_only=True)
            try:
                for sheet in book:
                    rows = []
                    for index, row in enumerate(sheet.iter_rows(values_only=True)):
                        if index >= 2000:
                            warning('工作表素材最多提取前 2000 行')
                            break
                        rows.append(list(row[:100]))
                    table(source.stem+'-'+sheet.title+'.csv', rows, '工作表 / '+sheet.title, '工作表缓存值，未重新计算公式。')
            finally:
                book.close()
        manifest['complete'] = True
    except Exception as e:
        warning('素材提取失败：'+type(e).__name__)
    publish()
