"""Read PDF text in page order and OCR pages containing a scan."""
import os
import sys
import re
import tempfile
import time
from contextlib import ExitStack, closing
from pathlib import Path

from .image_search import ocr_images
from .source_locations import LocatedText


WINDOWS = os.name == 'nt'
LOCAL_OCR = WINDOWS or sys.platform in ('linux','darwin')


def has_page_image(page):
    import pypdfium2
    x0, y0, x1, y1 = page.get_bbox()
    page_area = (x1-x0)*(y1-y0)
    if not page_area:
        return False
    coverage = 0
    for image in page.get_objects(filter=[pypdfium2.raw.FPDF_PAGEOBJ_IMAGE], max_depth=5):
        left, bottom, right, top = image.get_bounds()
        coverage += max(0,min(x1,right)-max(x0,left))*max(0,min(y1,top)-max(y0,bottom))
        if coverage >= .24*page_area:
            return True
    return False


def read_pdf(path, limit):
    from pypdf import PdfReader
    from pypdfium2 import PdfDocument

    located = LocatedText(limit)
    try:
        reader = PdfReader(path)
        total = len(reader.pages)
    except Exception:
        reader = None
        total = 0
    deadline = time.monotonic()+95
    unread_pages = 0
    batch = []
    rendered = None
    timed_out = False

    def flush_pages():
        paths = [image for _,_,image in batch if image is not None]
        results = ocr_images(paths, document=True) if paths else {}
        for number,_,image in batch:
            if image is not None and number <= 3 and sum(c.isalpha() for c in results.get(str(image),'')) < 45:
                results[str(image)] = rotated_reading(image,results.get(str(image),''))
        missed = 0
        for number, native, image in batch:
            recognized = results.get(str(image), '').strip() if image else ''
            if image and sum(c.isalnum() for c in recognized) <= sum(c.isalnum() for c in native):
                recognized = ''
                missed += 1
            position = {'method':'ocr'} if recognized else {}
            located.append(recognized or native, f'第 {number} 页', **position)
            if image:
                image.unlink(missing_ok=True)
        batch.clear()
        return missed

    with ExitStack() as stack:
        if reader is None:
            try:
                rendered = stack.enter_context(PdfDocument(path))
                total = len(rendered)
            except Exception as error:
                if 'password' in str(error).casefold():
                    return located.result('解析失败：PDF 需要密码或已加密')
                return located.result('解析失败：PDF 结构损坏，备用读取器也无法打开')
        folder = None
        for number in range(1,total+1):
            if located.full:
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            try:
                text = reader.pages[number-1].extract_text() or '' if reader else ''
            except Exception:
                text = ''
            image = None
            if sum(c.isalnum() for c in text) < 50:
                try:
                    if rendered is None:
                        rendered = stack.enter_context(PdfDocument(path))
                    with closing(rendered[number-1]) as visual:
                        with closing(visual.get_textpage()) as native:
                            alternate = native.get_text_range().replace('\r\n','\n')
                        if sum(c.isalnum() for c in alternate) > sum(c.isalnum() for c in text):
                            text = alternate
                        native_chars = sum(c.isalnum() for c in text)
                        if LOCAL_OCR and native_chars < 50 and (has_page_image(visual) or (number <= 3 and native_chars < 12)):
                            if folder is None:
                                folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='smartbox-ocr-')))
                            target = folder / f'page-{number}.png'
                            width, height = visual.get_size()
                            with closing(visual.render(scale=min(3, 2650/max(width,height)))) as bitmap:
                                bitmap.to_pil().convert('RGB').save(target, 'PNG', compress_level=1)
                            image = target
                except Exception:
                    unread_pages += 1
            if image is None and not batch:
                located.append(text, f'第 {number} 页')
            else:
                batch.append((number,text,image))
                if len(batch) >= 8:
                    unread_pages += flush_pages()
        unread_pages += flush_pages()
    if timed_out:
        return located.result('PDF 读取达到本地处理时限，已保留读到的页面')
    if not located.parts:
        message = '本地 OCR 未读到正文，请检查扫描清晰度和 Windows 识别语言' if unread_pages else 'PDF 中未找到可读正文'
        return located.result(message)
    if unread_pages:
        return located.result(f'其中 {unread_pages} 页本地 OCR 未读到正文')
    return located.result()


def read_image(path, limit):
    from PIL import Image, ImageOps
    located = LocatedText(limit)
    if not LOCAL_OCR:
        return located.result('当前系统未提供本地图片 OCR')
    with tempfile.TemporaryDirectory(prefix='smartbox-ocr-') as temp:
        target = Path(temp)/'image.png'
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert('RGBA')
            image.thumbnail((2650,2650))
            paper = Image.new('RGB',image.size,'white')
            paper.paste(image, mask=image.getchannel('A'))
            paper.save(target, 'PNG', compress_level=1)
        text = ocr_images([target], document=True).get(str(target),'').strip()
        if sum(character.isalpha() for character in text) < 16:
            text = rotated_reading(target,text)
    located.append(text, '原图文字', method='ocr')
    return located.result('' if text else '本地 OCR 未读到文字')


def reading_score(text):
    readable=sum(c.isalnum() for c in text)
    years=len(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)',text))
    words=len(re.findall(r'[A-Za-z]{4,}|[\u3400-\u9fff]{3,}',text))
    return readable + 4*years + 2*words


def rotated_reading(path, original):
    from PIL import Image

    rotated = []
    try:
        with Image.open(path) as image:
            for angle in (90,180,270):
                candidate = path.with_name(f'{path.stem}-{angle}.png')
                image.rotate(angle,expand=True).save(candidate,'PNG',compress_level=1)
                rotated.append(candidate)
        alternatives = ocr_images(rotated,document=True)
        # A backwards OCR pass can turn digits into letters. Prefer coherent
        # numbers and words, retaining the original orientation on ties.
        return max([original,*alternatives.values()],key=reading_score).strip()
    finally:
        for candidate in rotated:
            candidate.unlink(missing_ok=True)


def scan_topics(text):
    return [label for label,pattern in (
        ('获奖证书',r'获奖|一等奖|二等奖|三等奖|优胜奖|荣获|优秀指导教师|award'),
        ('竞赛',r'竞赛|比赛|挑战赛|competition|contest'),
        ('大数据',r'大数据|big data'),
        ('学历资质',r'学位证|毕业证|学历学位认证'),
        ('专利',r'专利号|专利证书|patent certificate'),
    ) if re.search(pattern,text,re.I)]


def image_excerpt(text):
    facts = []
    event = re.search(r'(?m)^.{0,75}(?:比赛|竞赛|挑战赛).{0,18}$', text)
    if event:
        facts.append('赛事 · '+event[0].strip())
    award = re.search(r'特等奖|[一二三四]等奖|优胜奖|优秀指导教师', text)
    if award:
        facts.append('奖项 · '+award[0])
    date = re.search(r'20\d{2}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?', text)
    if date:
        facts.append('日期 · '+ ' '.join(date[0].split()))
    return '\n'.join(facts)


def scan_excerpt(text, locations):
    """Take verbatim lines from OCR pages without generating facts."""
    lines = []
    for position in locations:
        if position.get('method') != 'ocr':
            continue
        body = text[position['start']:position['end']]
        for line in body.splitlines():
            line = ' '.join(line.split())
            if len(re.findall(r'[^\W\d_]', line)) >= 8 and line not in lines:
                lines.append(line[:180])
            if len(lines) == 3:
                break
        if len(lines) == 3:
            break
    return '本地 OCR 摘录：\n'+'\n'.join(lines) if lines else ''
