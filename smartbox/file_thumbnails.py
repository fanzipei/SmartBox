"""Small local previews for the file list."""
from contextlib import closing
from functools import lru_cache
from io import BytesIO
from threading import BoundedSemaphore, Lock
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps

from .formats import IMAGE_FORMATS


SLIDE_FORMATS = {'.ppt', '.pptx', '.pptm', '.pps', '.ppsx', '.ppsm'}
THUMB_SIZE = (192, 144)
_render_slots = BoundedSemaphore(3)
PDF_PREVIEW_LOCK = Lock()


def pdf_preview(path):
    from pypdfium2 import PdfDocument, PdfiumError

    # PDFium calls are serialized across preview requests.
    try:
        with PDF_PREVIEW_LOCK, closing(PdfDocument(path)) as pdf:
            if not len(pdf):
                return None
            with closing(pdf[0]) as page:
                width, height = page.get_size()
                scale = min(THUMB_SIZE[0] / width, THUMB_SIZE[1] / height)
                with closing(page.render(scale=scale)) as bitmap:
                    return bitmap.to_pil().convert('RGB')
    except (PdfiumError, ZeroDivisionError):
        return None


def embedded_slide_preview(path):
    if path.suffix.lower() in {'.ppt', '.pps'}:
        return None
    with ZipFile(path) as archive:
        item = next((entry for entry in archive.infolist()
                     if entry.filename.lower().startswith('docprops/thumbnail.')
                     and 0 < entry.file_size <= 4 * 1024 * 1024), None)
        if item is None:
            return None
        with Image.open(BytesIO(archive.read(item))) as original:
            return original.copy()


@lru_cache(maxsize=300)
def cached_preview(path, version, export, export_version):
    with _render_slots:
        try:
            suffix = path.suffix.lower()
            if suffix in IMAGE_FORMATS:
                with Image.open(path) as original:
                    original.draft('RGB', THUMB_SIZE)
                    image = ImageOps.exif_transpose(original)
            elif suffix == '.pdf':
                image = pdf_preview(path)
            elif suffix in SLIDE_FORMATS:
                image = embedded_slide_preview(path)
                if image is None and export is not None:
                    image = pdf_preview(export)
            else:
                return None
            if image is None:
                return None
            image.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
            layer = image.convert('RGBA')
            preview = Image.new('RGB', layer.size, '#ffffff')
            preview.paste(layer, mask=layer.getchannel('A'))
            output = BytesIO()
            preview.save(output, 'JPEG', quality=83)
            return output.getvalue()
        except (OSError, ValueError, BadZipFile, Image.DecompressionBombError):
            return None


def file_version(path):
    if path is None:
        return None
    info = path.stat()
    return info.st_mtime_ns, info.st_size


def file_preview(store, file_id):
    row = store.file(file_id)
    if row['deleted']:
        return None
    path = store.safe_path(row['path'])
    export = None
    if path.suffix.lower() in SLIDE_FORMATS:
        with store.lock:
            paired = store.db.execute("""SELECT f.path
                FROM presentation_exports e JOIN files f ON f.hash=e.pdf_hash
                WHERE e.slide_id=? AND f.deleted=0 AND lower(f.path) LIKE '%.pdf' LIMIT 1""",
                (file_id,)).fetchone()
        if paired:
            try:
                candidate = store.safe_path(paired['path'])
                if candidate.is_file():
                    export = candidate
            except (OSError, ValueError):
                pass
    return cached_preview(path, file_version(path), export, file_version(export))

