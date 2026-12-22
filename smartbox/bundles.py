"""Read ZIP entries as data. Never extract a member to its supplied path."""
import hashlib
import json
import re
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from .file_understanding import local_document_type
from .source_locations import LocatedRead
from .workspaces import ignored_file, reserved_path


def describe(name, text, summary='', kind=''):
    sample = re.sub(r'\s+', ' ', summary or text).strip()
    kind = kind or local_document_type(name,text[:6000]) or '其他文件'
    if re.search('批准通知书',name):
        kind='批准通知书'
    if kind=='其他文件':
        kind=Path(name).suffix.lstrip('.').upper() or '其他文件'
    return kind, sample[:190]


def read_bundle(store,path,parse):
    entries=[]
    budget=4*1024**3
    seen={}
    with store.lock:
        known={r['hash']:dict(r) for r in store.db.execute("""SELECT f.id,f.hash,f.summary,substr(f.text,1,1800) AS text,
              f.parse_state,u.metadata FROM files f LEFT JOIN file_understanding u ON u.hash=f.hash
              WHERE deleted=0 AND lower(f.path) NOT LIKE '%.zip' ORDER BY f.rowid DESC""")}
    def walk(archive,base,depth):
        nonlocal budget
        with zipfile.ZipFile(archive) as package:
            from .core import engine
            try:
                native=engine.Bundle(archive) if engine else None
            except (ValueError,OSError):
                native=None
            for index,member in enumerate(package.infolist()):
                name=member.filename.replace('\\','/')
                if member.is_dir() or reserved_path(name) or ignored_file(name.split('/')[-1]) or name.startswith('__MACOSX/'):
                    continue
                label=base+name
                item={'name':label,'status':'未解析','kind':'其他文件','summary':''}
                try:
                    if member.flag_bits & 1:
                        raise ValueError('已加密')
                    if member.file_size>budget:
                        raise ValueError('超出安全解包容量')
                    suffix=Path(name).suffix.lower()
                    if not re.fullmatch(r'\.[a-z0-9]{1,12}',suffix):
                        suffix='.bin'
                    with tempfile.TemporaryDirectory(prefix='sb-zip-') as folder:
                        target=Path(folder)/('member'+suffix)
                        budget-=member.file_size
                        key=native.unpack(index,member.filename,member.file_size,member.CRC,target) if native else None
                        if key is None:
                            h=hashlib.sha256()
                            with package.open(member) as source,target.open('xb') as dest:
                                while block:=source.read(1024**2):
                                    if dest.tell()+len(block)>member.file_size:
                                        raise ValueError('超出安全解包容量')
                                    h.update(block)
                                    dest.write(block)
                            key=h.hexdigest()
                        item['hash']=key
                        ref=known.get(key)
                        if suffix=='.zip' and depth<3:
                            walk(target,label+' / ',depth+1)
                            continue
                        if ref and (ref['text'] or ref['summary']):
                            meta=json.loads(ref['metadata'] or '{}')
                            kind,brief=describe(name,ref['text'],ref['summary'],meta.get('type'))
                            item.update(status='复用原件',id=ref['id'],kind=kind,summary=brief)
                        elif key in seen:
                            item.update(seen[key],name=label)
                        else:
                            with store.lock:
                                prior=store.db.execute('SELECT kind,brief FROM zip_cache WHERE hash=?',(key,)).fetchone()
                            if prior:
                                item.update(status='复用解析',kind=prior[0],summary=prior[1])
                            else:
                                text,error=parse(target)
                                if not text.strip():
                                    raise ValueError(error or '暂无可读正文')
                                kind,brief=describe(name,text)
                                item.update(status='独立解析',kind=kind,summary=brief)
                                with store.lock,store.db:
                                    store.db.execute('REPLACE INTO zip_cache VALUES(?,?,?)',(key,kind,brief))
                        seen[key]=item.copy()
                except Exception as exc:
                    item['summary']=str(exc)[:120] if isinstance(exc,ValueError) else '无法读取该成员，请检查文件格式'
                entries.append(item)
    walk(path,'',0)
    counts=Counter(i['kind'] for i in entries if i['status']!='未解析')
    missing=len(entries)-sum(counts.values())
    overview='、'.join(f'{k} {n} 份' for k,n in counts.most_common())
    linked=sum('id' in i for i in entries)
    summary=f'共 {len(entries)} 份文件，'+('包含'+overview if overview else '暂无可读内容')+'。'
    if linked:
        summary+=f'其中 {linked} 份与库内原件一致。'
    if missing:
        summary+=f'{missing} 份未解析，详见成员清单。'
    highlights={}
    for item in entries:
        if item['status']=='未解析':
            continue
        sample=item['summary']
        phrase=re.search(r'《([^》]{4,48})》|“([^”]{4,48})”',sample)
        topic=(phrase[1] or phrase[2]) if phrase else re.sub(r'^([_0-9. ]+|该文件为|这是一份|本文件为)','',sample)[:42]
        highlights.setdefault(item['kind'],topic)
    if highlights:
        summary+='\n'+'；'.join(k+'：'+v+('…' if len(v)>=42 else '') for k,v in highlights.items() if v)
    lines=[]; spans=[];offset=0
    for item in entries:
        line=item['name']+' '+item['kind']+' '+item['summary']
        spans.append(dict(start=offset,end=offset+len(line),label=item['name']))
        offset+=len(line)+1
        lines.append(line)
    meta=dict(type='压缩包',members=entries,short_summary=('、'.join(list(counts)[:4])+f'等 {len(entries)} 份文件')[:32])
    return LocatedRead('\n'.join(lines) or summary,'',spans),summary,meta
