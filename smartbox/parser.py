"""One-shot document reader. No catalog, network client or service initialization."""
import argparse
import codecs
import json
import tempfile
from pathlib import Path
from .formats import IMAGE_FORMATS, VIDEO_FORMATS
from .source_locations import LocatedText, chart_evidence, presentation_slides, slide_text
from .pdf_text import read_image, read_pdf

TEXT_LIMIT=100_000
TEXT_FORMATS={'.txt','.md','.csv','.tsv','.json','.yaml','.yml','.log','.py','.js','.ts','.html','.tex'}


def extract(path):
    suffix = path.suffix.lower()
    try:
        if suffix in TEXT_FORMATS:
            with path.open('rb') as stream:
                raw = stream.read(TEXT_LIMIT*4+4)
                truncated = bool(stream.read(1))
            for enc in ('utf-8-sig', 'gb18030', 'utf-16'):
                try:
                    return codecs.getincrementaldecoder(enc)().decode(raw,final=not truncated)[:TEXT_LIMIT], ''
                except UnicodeError:
                    pass
            return '', '无法识别文字编码'
        if suffix == '.pdf':
            return read_pdf(path, TEXT_LIMIT)
        if suffix in IMAGE_FORMATS:
            return read_image(path, TEXT_LIMIT)
        if suffix in VIDEO_FORMATS:
            from .file_visual import video_preview
            located = LocatedText(TEXT_LIMIT)
            image = video_preview(path)
            if image is None:
                return located.result('未读到可用的视频画面')
            with tempfile.TemporaryDirectory(prefix='smartbox-video-') as folder:
                image.thumbnail((1800,1800))
                frame = Path(folder)/'frame.png'
                image.save(frame)
                text,_ = read_image(frame,TEXT_LIMIT)
            located.append(text,'视频片段',method='ocr')
            result = located.result('' if text else '视频片段未读到文字')
            # Return the same pixels used for OCR. The Rust service controls
            # whether this evidence may be reused in a model request.
            from base64 import b64encode
            from io import BytesIO
            stream = BytesIO()
            image.thumbnail((1280,1280))
            image.convert('RGB').save(stream, 'JPEG', quality=83)
            result.ocr_frame = b64encode(stream.getvalue()).decode('ascii')
            return result
        if suffix == '.doc':
            from .legacy_word import read_word_binary
            return read_word_binary(path,TEXT_LIMIT)
        if suffix == '.zip':
            from .workspace_tags import archive_members
            located = LocatedText(TEXT_LIMIT)
            located.append('\n'.join(archive_members(path)),'压缩包目录')
            return located.result('' if located.parts else '未发现可读取的压缩包目录')
        if suffix == '.docx':
            from zipfile import ZipFile
            from docx import Document
            doc = Document(path)
            located = LocatedText(TEXT_LIMIT)
            for number, paragraph in enumerate(doc.paragraphs, start=1):
                located.append(paragraph.text, f'正文第 {number} 段')
                if located.full:
                    return located.result()
            for number, table in enumerate(doc.tables, start=1):
                for row_number, row in enumerate(table.rows, start=1):
                    located.append(' | '.join(cell.text for cell in row.cells), f'表格 {number}，第 {row_number} 行')
                    if located.full:
                        return located.result()
            with ZipFile(path) as package:
                located.append('\n'.join(chart_evidence(package,'word/document.xml')),'正文图表')
            return located.result()
        if suffix == '.xlsx':
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True, data_only=True)
            located = LocatedText(TEXT_LIMIT)
            try:
                for sheet in book:
                    lines = ['工作表：' + sheet.title]
                    size = located.length + len(lines[0]) + 1
                    for row in sheet.iter_rows(values_only=True):
                        line = ' | '.join('' if v is None else str(v) for v in row)
                        lines.append(line)
                        size += len(line) + 1
                        if size >= TEXT_LIMIT:
                            break
                    located.append('\n'.join(lines), f'工作表「{sheet.title}」')
                    if located.full:
                        break
            finally:
                book.close()
            return located.result()
        if suffix == '.xls':
            import xlrd

            book = xlrd.open_workbook(str(path),on_demand=True)
            located = LocatedText(TEXT_LIMIT)
            try:
                for index in range(book.nsheets):
                    sheet = book.sheet_by_index(index)
                    for number in range(sheet.nrows):
                        values = [str(cell.value) if cell.ctype != xlrd.XL_CELL_DATE else
                                  xlrd.xldate_as_datetime(cell.value,book.datemode).isoformat(sep=' ')
                                  for cell in sheet.row(number)]
                        if any(value.strip() for value in values):
                            located.append(' | '.join(values),f'工作表「{sheet.name}」第 {number+1} 行')
                        if located.full:
                            return located.result()
            finally:
                book.release_resources()
            return located.result()
        if suffix in ('.pptx','.pptm'):
            import zipfile
            import xml.etree.ElementTree as ET
            with zipfile.ZipFile(path) as package:
                located = LocatedText(TEXT_LIMIT)
                skipped = 0
                for number, slide in presentation_slides(package):
                    try:
                        text = slide_text(package, slide, TEXT_LIMIT-located.length)
                    except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile):
                        skipped += 1
                        continue
                    label = f'第 {number} 张幻灯片' if number is not None else f'幻灯片片段（{Path(slide).name}）'
                    located.append(text, label)
                    if not located.full:
                        located.append('\n'.join(chart_evidence(package,slide)),label+' · 图表')
                    if located.full:
                        break
                return located.result(f'其中 {skipped} 张幻灯片未能读取' if skipped else '')
        return '', '此格式仅登记元数据，暂不解析内容'
    except Exception as e:
        return '', '解析失败：' + type(e).__name__


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--extract-file',required=True,type=Path)
    parser.add_argument('--extract-output',required=True,type=Path)
    parser.add_argument('--visual',type=Path)
    args=parser.parse_args()
    # Published reader is restricted to document rendering and OCR inputs.
    import sys
    if getattr(sys,'frozen',False) and args.extract_file.suffix.lower() not in (
            IMAGE_FORMATS | VIDEO_FORMATS | {'.pdf','.doc','.docx','.xlsx','.xls','.pptx','.pptm','.ppsx'}):
        parser.error('不支持的解析类型')
    if args.visual:
        if getattr(sys,'frozen',False) and args.extract_file.suffix.lower() not in {'.pdf','.pptx','.pptm','.ppsx'}:
            parser.error('只允许请求 PDF 或 Office 页面')
        from .file_visual import render_excerpt
        data=json.loads(args.visual.read_text(encoding='utf8'))
        if 'proof' in data and args.extract_file.suffix.lower()=='.pdf':
            import re
            from base64 import b64encode
            from contextlib import closing
            from io import BytesIO
            from pypdfium2 import PdfDocument
            match=re.search(r'第\s*(\d+)\s*页',data['proof'])
            index=int(match[1])-1 if match else 0
            with closing(PdfDocument(args.extract_file)) as pdf:
                if not 0 <= index < len(pdf):
                    raise ValueError('无效的页码')
                with closing(pdf[index]) as page:
                    with closing(page.render(scale=min(2,1500/max(page.get_size())))) as bitmap:
                        stream=BytesIO()
                        bitmap.to_pil().convert('RGB').save(stream,'JPEG',quality=85)
                        output={'image':b64encode(stream.getvalue()).decode()}
        elif data.get('thumbnail'):
            from .file_thumbnails import cached_preview
            from base64 import b64encode
            raw=cached_preview(args.extract_file,None,None,None)
            output={'thumbnail':b64encode(raw).decode() if raw else None}
        else:
            output={'visual':render_excerpt(args.extract_file,data['text'],data['locations'])}
    else:
        result=extract(args.extract_file)
        output={'text':result[0],'error':result[1],'locations':getattr(result,'locations',[])}
        if hasattr(result, 'ocr_frame'):
            output['ocr_frame'] = result.ocr_frame
    with args.extract_output.open('x',encoding='utf8') as f:
        json.dump(output,f,ensure_ascii=False)


if __name__=='__main__':
    main()
