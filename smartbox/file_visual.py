"""A bounded visual excerpt for file understanding without a media library."""
import base64
from contextlib import closing
from io import BytesIO
from pathlib import Path
import re

from PIL import Image, ImageOps
from .file_thumbnails import PDF_PREVIEW_LOCK
from .formats import IMAGE_FORMATS, VIDEO_FORMATS


def video_preview(path):
    import av

    with av.open(str(path)) as video:
        stream = next(iter(video.streams.video),None)
        if stream is None:
            return None
        early_frame = None
        for index,frame in enumerate(video.decode(stream)):
            if index and ((frame.time or 0) >= 1.5 or index >= 90):
                return frame.to_image()
            if not index:
                early_frame = frame.to_image()
        return early_frame


def visual_excerpt(path,text,locations):
    import sys
    if getattr(sys,'frozen',False):
        if path.suffix.lower() not in IMAGE_FORMATS | VIDEO_FORMATS | {'.pdf'}:
            return None
        import json
        import smartbox_engine
        request=json.dumps(dict(text=text,locations=locations),ensure_ascii=False)
        data=json.loads(smartbox_engine.parse_document(path.absolute(),45,request))
        pair=data.get('visual')
        if not pair:
            return None
        if not (isinstance(pair,list) and len(pair)==2 and all(isinstance(v,str) for v in pair)
                and pair[1].startswith('data:image/jpeg;base64,')):
            raise ValueError('无效画面')
        return tuple(pair)
    return render_excerpt(path,text,locations)


def render_excerpt(path, text, locations):
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_FORMATS:
        with Image.open(path) as original:
            image = ImageOps.exif_transpose(original).convert('RGB')
        label = '原图'
    elif suffix in VIDEO_FORMATS:
        image = video_preview(path)
        if image is None:
            return None
        label = '视频片段'
    elif suffix == '.pdf':
        pages = [(int(match[1]),text[span['start']:span['end']]) for span in locations
                 if (match := re.fullmatch(r'第 (\d+) 页',span['label']))]
        page = next((n for n,body in pages if re.search(r'(?im)^\s*(?:fig(?:ure)?\.?|图|表)\s*\d+',body)),None)
        if page is None:
            page = next((int(match[1]) for span in locations if span.get('method')=='ocr'
                         and (match := re.fullmatch(r'第 (\d+) 页',span['label']))),None)
        if page is None and len(text.strip()) >= 80:
            return None
        from pypdfium2 import PdfDocument
        page = page or 1
        with PDF_PREVIEW_LOCK, closing(PdfDocument(path)) as pdf, closing(pdf[page-1]) as item:
            with closing(item.render(scale=min(2,1440/max(item.get_size())))) as bitmap:
                image = bitmap.to_pil().convert('RGB')
        label = f'第 {page} 页'
    else:
        return None
    image.thumbnail((1440,1440))
    output = BytesIO()
    image.save(output,format='JPEG',quality=83,optimize=True)
    return label,'data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode('ascii')
