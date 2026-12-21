"""Locations paired with the exact text produced by the document reader."""
import posixpath
import re
import xml.etree.ElementTree as ET


class LocatedRead(tuple):
    def __new__(cls, text, error, locations):
        result = super().__new__(cls, (text, error))
        result.locations = locations
        return result


class LocatedText:
    def __init__(self, limit):
        self.limit = limit
        self.length = 0
        self.parts = []
        self.locations = []

    @property
    def full(self):
        return self.length + bool(self.parts) >= self.limit

    def append(self, text, label, **position):
        if not text.strip() or self.full:
            return
        separator = '\n' if self.parts else ''
        start = self.length + len(separator)
        text = text[:max(0, self.limit - start)]
        if not text:
            return
        self.parts.extend((separator, text))
        self.length = start + len(text)
        self.locations.append({'start': start, 'end': self.length, 'label': label, **position})

    def result(self, error=''):
        return LocatedRead(''.join(self.parts), error, self.locations)


def presentation_slides(package):
    """Return ordered ZIP parts. Missing manifest falls back without claiming slide numbers."""
    names = set(package.namelist())
    if {'ppt/presentation.xml', 'ppt/_rels/presentation.xml.rels'} <= names:
        manifest = ET.fromstring(package.read('ppt/presentation.xml'))
        relations = ET.fromstring(package.read('ppt/_rels/presentation.xml.rels'))
        slide_paths = {}
        for relation in relations:
            if not relation.get('Type', '').endswith('/slide') or relation.get('TargetMode') == 'External':
                continue
            target = relation.get('Target', '')
            target = posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'ppt/' + target)
            if target.startswith('ppt/') and target in names:
                slide_paths[relation.get('Id')] = target
        slide_list = manifest.find('{*}sldIdLst')
        if slide_list is not None:
            for page, entry in enumerate(slide_list, start=1):
                ident = next((value for name, value in entry.attrib.items() if name.endswith('}id')), None)
                if ident in slide_paths:
                    yield page, slide_paths[ident]
            return
    slides = sorted((name for name in names if re.fullmatch(r'ppt/slides/slide\d+\.xml', name)),
                    key=lambda name: int(re.search(r'(\d+)\.xml$', name).group(1)))
    yield from ((None, name) for name in slides)


def slide_text(package, filename, limit):
    """Read slide text nodes only, without opening related image or video ZIP members."""
    parts = []
    length = 0
    with package.open(filename) as source:
        for _, node in ET.iterparse(source, events=('end',)):
            if node.tag.endswith('}t') and node.text:
                value = node.text[:max(0,limit-length)]
                parts.append(value)
                length += len(value)
            elif node.tag.endswith('}p') and parts and parts[-1]!='\n':
                parts.append('\n')
                length += 1
            node.clear()
            if length >= limit:
                break
    return ''.join(parts).strip()


def chart_evidence(package, document_part):
    """Read values stored in OOXML charts without extracting separate media."""
    folder, filename = posixpath.split(document_part)
    relations = posixpath.join(folder,'_rels',filename+'.rels')
    try:
        entries = ET.fromstring(package.read(relations))
    except (KeyError,ET.ParseError):
        return
    for relation in entries:
        if not relation.get('Type','').endswith('/chart') or relation.get('TargetMode')=='External':
            continue
        target = relation.get('Target','')
        target = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(folder,target))
        if not re.fullmatch(r'(?:word|ppt)/charts/[^/]+\.xml',target):
            continue
        try:
            if package.getinfo(target).file_size > 2_000_000:
                continue
            root = ET.fromstring(package.read(target))
        except (KeyError,ET.ParseError):
            continue
        for title in root.findall('.//{*}title'):
            value = ' '.join(node.text for node in title.iter() if node.tag.rsplit('}',1)[-1] in ('t','v') and node.text)
            if value.strip():
                yield '图表标题：'+value.strip()
        for series in root.findall('.//{*}ser'):
            for side,label in (('tx','系列'),('cat','类别'),('xVal','X 值'),('yVal','Y 值'),('val','数值')):
                part = series.find('{*}'+side)
                if part is not None:
                    values = [n.text.strip() for n in part.iter() if n.tag.endswith('}v') and n.text and n.text.strip()][:24]
                    if values:
                        yield label+'：'+' | '.join(values)
