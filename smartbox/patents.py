"""Patent certificate segmentation and cross-file identity."""
import datetime
import hashlib
import json
import re
import unicodedata
import zipfile

CN = re.compile(r'ZL\s*((?:\d\s*){12})[.·]\s*([0-9X])',re.I)
US = re.compile(r'\(10\)\s*Patent No\.?:\s*US\s*([\d, ]+)\s*([AB]\d)',re.I)


def enabled(flow):
    return '专利号' in flow['fields'] and (flow['tag']=='专利' or '专利' in flow['name'])


def identity(value):
    number = re.sub(r'[\s,，]','',unicodedata.normalize('NFKC',value).upper())
    if re.fullmatch(r'US\d+[AB]\d',number):
        return 'US'+number[2:-2].lstrip('0')
    return number


def cn_fields(text, match):
    number = 'ZL'+''.join(match[1].split())+'.'+match[2].upper()
    data = {'专利号':number,'专利类型':{'1':'发明专利','2':'实用新型专利','3':'外观设计专利',
                                      '8':'发明专利','9':'实用新型专利'}.get(number[6],'')}
    clean = re.sub(r'[^\S\n]','',text)
    patterns = {'专利名称':r'(?:发明|友明|及明|实用新型|外观设计|专利)名称:\n?([^\n]+)',
                '发明人':r'(?:发明人|设计人|友明人):\n?([^\n]+)',
                '申请日':r'申[请情]日:(\d{4}年\d{1,2}月\d{1,2}日)',
                '授权日':r'授[权枚本]公告日:(\d{4}年\d{1,2}月\d{1,2}日)',
                '专利权人':r'利[权枚]人:([^\n]+)',
                '授权公告号':r'公告号:(CN\d+[A-Z]\d?)'}
    for k,pattern in patterns.items():
        m=re.search(pattern,clean)
        if m:
            data[k]=m[1].replace(';','；')
    return data


def us_fields(text, match, parser):
    data=parser(text)
    data['专利号']='US'+re.sub(r'[, ]','',match[1]).lstrip('0')+match[2].upper()
    if match[2].startswith('B'):
        data['专利类型']='发明专利'
    if data.get('发明人'):
        data['发明人']='；'.join(re.sub(r', [^,;]+ \([A-Z]{2}\)$','',n).strip() for n in data['发明人'].split(';'))
    for key in ('申请日','授权日'):
        if data.get(key):
            try:
                data[key]=datetime.datetime.strptime(data[key].replace('.',''),'%b %d, %Y').strftime('%Y年%m月%d日')
            except ValueError:
                pass
    return data


def segment(doc,fields,parser,local):
    text=doc['text'] or ''
    spans=json.loads(doc.get('source_spans') or '[]') or [dict(start=0,end=len(text),label='')]
    parts=[]
    for span in spans:
        page=unicodedata.normalize('NFKC',text[span['start']:span['end']])
        # Reset field context at certificate boundaries, even for unpaginated OCR.
        blocks = (re.split(r'(?=证书号第|^发明名称:|\(54\)\s*[A-Z])',page,flags=re.M)
                  if len(CN.findall(page))+len(US.findall(page))>1 else [page])
        for block in blocks:
            hits=sorted([*CN.finditer(block),*US.finditer(block)],key=lambda m:m.start())
            for hit in hits:
                if len(hits)>1:
                    data={'专利号':identity(hit[0]) if hit.re==CN else 'US'+re.sub('[ ,]','',hit[1])+hit[2]}
                else:
                    data=cn_fields(block,hit) if hit.re==CN else us_fields(block,hit,parser)
                    other=[k for k in fields if k not in data and k not in ('专利名称','发明人','申请日','授权日')]
                    if other:
                        data.update(local(dict(text=block,understanding={}),other))
                parts.append({'page':span['label'],'data':data})
    return parts


def archive_members(path):
    members=[]
    try:
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                if not entry.filename.lower().endswith('.pdf'):
                    continue
                if entry.file_size>100_000_000 or len(members)>=100:
                    return []
                with archive.open(entry) as stream:
                    members.append([hashlib.file_digest(stream,'sha256').hexdigest(),entry.filename])
    except (OSError,RuntimeError,zipfile.BadZipFile,NotImplementedError):
        return []
    return members


def aggregate(records, fields, edits):
    groups={}
    pending=[]
    archives=[]
    by_hash={}
    for row in records:
        if row['pending']:
            pending.append(row)
            continue
        if row.get('members'):
            archives.append(row)
            continue
        parts=row.get('parts') or []
        if not parts and row['values'].get('专利号'):
            parts=[dict(data=row['values'],page='')]
        if not parts:
            row['error']='未识别到专利号，请核对'
            pending.append(row)
        for part in parts:
            data=part['data']
            key=identity(data['专利号'])
            values={k:data.get(k,'') for k in fields}
            item=groups.setdefault(key,dict(hash='patent:'+key,id=row['id'],name=row['name'],
                pending=False,error='',values=values.copy(),sources=[],files=[]))
            for k,v in values.items():
                if v and v==item['values'][k]:
                    support=item.setdefault('support',{}).setdefault(k,[])
                    if row['hash'] not in support:
                        support.append(row['hash'])
                if v and not item['values'][k]:
                    item['values'][k]=v
                elif v and v!=item['values'][k] and k!='专利号' and k not in edits.get(key,{}):
                    item.setdefault('conflicts',[]).append(k)
                    item['error']='不同来源的字段不一致，请核对'
            item['manual']={k:v for k,v in edits.get(key,{}).items() if k in fields}
            source=dict(id=row['id'],path=row['path'],page=part['page'])
            if source not in item['sources']:
                item['sources'].append(source)
            item['files'].append(row['hash'])
            by_hash.setdefault(row['hash'],[]).append((item,part['page']))
    for archive in archives:
        unmatched=False
        for digest,name in archive['members']:
            if digest not in by_hash:
                unmatched=True
            for item,page in by_hash.get(digest,[]):
                source=dict(id=archive['id'],path=archive['path']+' / '+name,page=page)
                if source not in item['sources']:
                    item['sources'].append(source)
        if unmatched:
            archive['error']='压缩包中有尚未单独入库的 PDF，请解压核对'
            pending.append(archive)
    return sorted(groups.values(),key=lambda r:r['values'].get('授权日',''),reverse=True)+pending


def export_table(flow):
    """Native desktop Excel export, with a separate many-to-one source index."""
    import base64
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book=Workbook()
    sheet=book.active
    sheet.title='专利列表'
    sources=book.create_sheet('来源明细')
    fields=flow['fields']
    sheet.append([*fields,'来源数','核对提示'])
    sources.append(['专利号','来源文件（相对 SmartBox 目录）','证书页'])
    for row in flow['rows']:
        refs=row.get('sources',[])
        values=row['values']
        warning=row['error'] or ('待处理' if row['pending'] else '')
        sheet.append([*(values[k] for k in fields),len(refs),warning])
        for ref in refs or [dict(path=row.get('path',row['name']),page='')]:
            sources.append([values['专利号'],ref['path'],ref['page']])
    widths={'专利号':24,'专利名称':42,'发明人':44,'专利类型':15,'申请日':20,'授权日':20}
    for tab,sizes in [(sheet,[widths.get(k,24) for k in fields]+[11,24]),(sources,[24,88,14])]:
        tab.freeze_panes='B2'
        tab.auto_filter.ref=tab.dimensions
        tab.sheet_view.showGridLines=False
        for i,width in enumerate(sizes,1):
            tab.column_dimensions[get_column_letter(i)].width=width
        for i,cells in enumerate(tab.rows,1):
            tab.row_dimensions[i].height=28 if i==1 else (72 if tab==sheet else 44)
            for cell in cells:
                if isinstance(cell.value,str):
                    cell.data_type='s'
                cell.font=Font(name='Microsoft YaHei',size=10,bold=i==1,color='FFFFFF' if i==1 else '203936')
                cell.fill=PatternFill('solid',fgColor='216B59' if i==1 else ('F0F6F4' if i%2==0 else 'FFFFFF'))
                cell.alignment=Alignment(wrap_text=True,vertical='center',horizontal='left',indent=1)
    buf=io.BytesIO()
    book.save(buf)
    return {'data':base64.b64encode(buf.getvalue()).decode()}
