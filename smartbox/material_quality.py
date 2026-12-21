"""Local filters for decorative images and single-record publication forms."""
import csv
import io
import re
import unicodedata

from PIL import Image


PUBLICATION_FIELDS = {
    'author': ('著者', '著者名', '執筆者', '作者', '作者姓名', '论文作者', '論文作者', '作者名', 'author', 'authors', 'author name', 'author names'),
    'title': ('論文標題', '論文題目', '論文タイトル', '標題', '論文名', '论文名称', '论文题目', '论文标题', '论文题名', '题名', '标题', '题目', 'paper title', 'article title', 'publication title', 'title'),
    'journal': ('雑誌名', '掲載誌', '掲載誌名', '掲載雑誌名', '期刊', '期刊名', '期刊名称', '刊物名称', '发表刊物', 'journal', 'journal name', 'venue'),
    'date': ('発行年', '出版年', '発表年', '出版年份', '发表年份', '发表时间', '发表日期', '发文年份', 'year', 'publication year', 'year of publication', 'publication date'),
    'volume': ('巻', '巻号', '巻・号', '卷', '卷号', '卷期', 'volume', 'vol'),
    'issue': ('号', '期号', 'issue', 'issue number'),
    'pages': ('最初と最後の頁', '最初と最後のページ', '頁', 'ページ', '页码', '起止页码', '页数', 'pages', 'page range'),
    'doi': ('doi', '掲載論文のdoi', '登載論文のdoi', '论文doi', '数字对象标识符', 'digital object identifier'),
    'review': ('査読の有無', '査読', '是否同行评审', 'peer reviewed', 'peer review'),
    'access': ('オープンアクセス', '开放获取', '是否开放获取', 'open access'),
    'coauthors': ('国際共著', '国际合著', 'international coauthorship'),
}
FIELD_ALIASES = {alias.replace(' ', ''): field for field, aliases in PUBLICATION_FIELDS.items() for alias in aliases}


def publication_label(cell):
    lines = cell.splitlines()
    heading = unicodedata.normalize('NFKC', lines[0]).strip().casefold()
    heading = re.sub(r'^\d{1,2}\s*[.、):]\s*', '', heading)
    label, _, inline_value = heading.partition(':')
    label = re.sub(r'\s*\([^)]*\)\s*$', '', label)
    field = FIELD_ALIASES.get(re.sub(r'\s+', '', label))
    has_value = bool(inline_value.strip() or any(line.strip() for line in lines[1:]))
    return field, has_value


def table_filter_reason(text):
    """Recognize a form describing one publication, rather than a dataset with column headers."""
    recognized = set()
    field_rows = 0
    row_count = 0
    try:
        for row in csv.reader(io.StringIO(text.lstrip('\ufeff'))):
            cells = [cell.strip() for cell in row if cell.strip()]
            if not cells:
                continue
            row_count += 1
            if row_count > 24 or len(cells) > 4:
                return ''
            labels = [publication_label(cell) for cell in cells]
            fields = [field for index, (field, own_value) in enumerate(labels) if field and (
                own_value or index + 1 < len(labels) and labels[index + 1][0] is None)]
            if any(field in recognized for field in fields) or len(fields) != len(set(fields)):
                return ''  # Repeated headings may represent more than one publication.
            if fields:
                recognized.update(fields)
                field_rows += 1
    except csv.Error:
        return ''
    identity = recognized.intersection({'author', 'title', 'doi'})
    if len(identity) >= 2 and len(recognized) >= 3 and field_rows >= 3 and field_rows * 4 >= row_count * 3:
        return '单条论文信息填报表，内容保留在原文件中'
    return ''


def decoration_reason(path, repeated=False):
    try:
        with Image.open(path) as source:
            width, height = source.size
            if min(width, height) < 96 or width * height < 20000:
                return '尺寸过小的图标或图片碎片'
            if max(width, height) / min(width, height) > 12:
                return '细长装饰条或图片碎片'
            # Decode JPEG at reduced resolution where supported, and avoid
            # converting millions of pixels to RGBA for a tiny statistics sample.
            source.draft('RGB',(128,128))
            source.thumbnail((128,128))
            image = source.convert('RGBA')
            background = Image.new('RGBA', image.size, 'white')
            background.alpha_composite(image)
            image = background.convert('RGB')
            image.thumbnail((128, 128))
            colors = image.quantize(colors=16).getcolors()
            dominant = max(n for n, _ in colors) / (image.width * image.height)
            if dominant > .94:
                return '纯色背景或缺少信息的装饰块'
            center = image.crop((int(image.width*.2),int(image.height*.2),int(image.width*.8),int(image.height*.8)))
            if dominant > .65 and all(high-low <= 12 for low,high in center.getextrema()):
                return '中心为空白或纯色的背景框、阴影装饰块'
            # Count separated foreground regions. Simple icons usually have few;
            # charts/diagrams tend to contain axes, text, marks and multiple regions.
            pixels = list(image.get_flattened_data()) if hasattr(image,'get_flattened_data') else list(image.getdata())
            background_color = max(image.getcolors(image.width*image.height), key=lambda p:p[0])[1]
            foreground = {i for i,p in enumerate(pixels) if sum(abs(p[j]-background_color[j]) for j in range(3)) > 100}
            occupancy = len(foreground)/len(pixels)
            def longest_run(indices):
                longest = run = 0
                for i in indices:
                    run = run+1 if i in foreground else 0
                    longest = max(longest,run)
                return longest
            # Preserve chart axes and structured rectangular diagrams even when
            # all their lines touch and therefore form a single component.
            horizontal = any(longest_run(range(y*image.width,(y+1)*image.width)) >= image.width*.55 for y in range(image.height))
            vertical = any(longest_run(range(x,len(pixels),image.width)) >= image.height*.55 for x in range(image.width))
            structured_lines = horizontal and vertical
            remaining = set(foreground)
            components = 0
            while remaining:
                start = remaining.pop();stack = [start];count = 0
                while stack:
                    i = stack.pop();count += 1
                    x,y = i%image.width,i//image.width
                    for xx,yy in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                        q=yy*image.width+xx
                        if 0<=xx<image.width and 0<=yy<image.height and q in remaining:
                            remaining.remove(q);stack.append(q)
                if count >= 3:
                    components += 1
            major_colors = sum(n/len(pixels)>.025 for n,_ in colors)
            if not structured_lines and components <= 4 and major_colors <= 3 and occupancy < .28:
                return '少量线条组成的简单图标或装饰轮廓'
            if repeated and not structured_lines and components <= 6 and occupancy < .35:
                return '多页反复出现的简单模板图案'
    except Exception:
        return '图片无法可靠读取'
    return ''
