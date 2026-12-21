"""Workflow review, local entity corrections and application data."""
import base64
import io
import json
import re
import datetime
from collections import defaultdict
from pathlib import Path
from .workspaces import workspace_name,reserved_path

PEOPLE={'发明人','作者','获奖人','负责人','参与人','主要完成人','完成人','申请人','单位','专利权人','合作单位','颁发单位'}
SEP=r'([;；、\n])'


def members(text):
    return [x.strip() for x in re.split(SEP,text)[::2] if x.strip()]


def aliases(rules,key,text):
    mapping={r['before']:r['after'] for r in rules if r.get('entity') and r['field']==key}
    if not mapping:
        return text
    return ''.join(mapping.get(x.strip(),x) if i%2==0 else x for i,x in enumerate(re.split(SEP,text)))


def derive(flow,record):
    values=record['values']
    number=values.get('专利号','').upper()
    region='中国' if number.startswith(('ZL','CN')) else '美国' if number.startswith('US') else ''
    names=members(values.get('发明人') or values.get('作者') or values.get('获奖人',''))
    who={x.casefold() for x in members(flow.get('person',''))}
    rank=next((str(i) for i,x in enumerate(names,1) if x.casefold() in who),'')
    year=re.search(r'(?:19|20)\d{2}',values.get('授权日') or values.get('日期') or values.get('发表日期',''))
    record.update(region=region,rank=rank,year=year[0] if year else '')
    for k,v in [('国家/地区',region),('本人排名',rank),('年度',record['year'])]:
        if k in values and k not in record['manual'] and v:
            record['automatic'][k]=values[k]=v


def confidence(store,flow,records):
    confirmed={r[0]:json.loads(r[1]) for r in store.db.execute('SELECT key,data FROM flow_checks WHERE flow=?',(flow['id'],))}
    for r in records:
        derive(flow,r)
        checks=confirmed.get(r['hash'],{})
        r['checks']={}
        for k,v in r['values'].items():
            fmt=flow.get('formats',{}).get(k,'')
            if not v:
                state='未提取'
            elif checks.get(k)==v:
                state='已确认'
            elif k in r.get('linked',[]):
                state='引用确认值'
            elif fmt=='推断' and k not in r['manual']:
                state='推断待核对'
            elif ((fmt=='数字' and not re.fullmatch(r'[+-]?[0-9,]+(?:[.]\d+)?%?',v))
                    or (fmt=='日期' and not valid_date(v.replace('-','年',1).replace('-','月',1)+('日' if '-' in v else '')))
                    or (fmt.startswith('枚举') and v not in fmt[3:-1].split('|'))):
                state='建议核对'
            elif k in r.get('conflicts',[]) and k not in r['manual']:
                state='存在冲突'
            elif k in r['manual']:
                state='手动修改'
            elif r['raw'].get(k)!=v and k not in ('本人排名','年度','国家/地区'):
                state='自动纠错'
            elif k in ('本人排名','年度','国家/地区'):
                state='计算值'
            elif k in r.get('picture',{}):
                state='建议核对'
            elif r.get('ocr') or re.search('[�]|[\u30a0-\u30ff]|[A-Z]{2} [A-Z]{3} ',v) or r['error']:
                state='建议核对'
            elif len(r.get('support',{}).get(k,[]))>1 and k in ('申请日','授权日','专利号') and (
                    re.fullmatch(r'ZL\d{12}\.[\dX]|US\d{6,9}B\d',v) or valid_date(v)):
                state='多源一致'
            else:
                state='未确认'
            r['checks'][k]=state


def valid_date(v):
    try:
        datetime.datetime.strptime(v,'%Y年%m月%d日')
        return True
    except ValueError:
        return False


def coverage(store,flow,workspace,items):
    scope=flow['scope'] or workspace
    matched={d['id']:d for d in store.workflow_docs(flow,workspace,copies=True)}
    sources=defaultdict(list)
    for item in items:
        for s in item.get('sources') or [item]:
            if item not in sources[s['id']]:
                sources[s['id']].append(item)
    activity=dict(store.db.execute("SELECT path,max(at) FROM events WHERE kind='工作流' AND detail=? GROUP BY path",(flow['name'],)))
    entries=[]
    omitted=[]
    for row in store.db.execute('SELECT id,path,hash,parse_state FROM files WHERE deleted=0 ORDER BY updated DESC'):
        path=row['path']
        if reserved_path(path) or scope and workspace_name(path)!=scope:
            continue
        fid=row['id']
        base=dict(path=path,id=fid,at=activity.get(path,0))
        if fid not in matched:
            why='创建时未补录' if row['hash'] in flow['excluded'] else '文件名不匹配' if flow['keyword'] and flow['keyword'].casefold() not in path.casefold() else '标签不匹配'
            omitted.append(dict(base,why=why))
            continue
        linked=sources[fid]
        if not linked:
            linked=[r for r in items if r['hash']==row['hash']]
        done=[r for r in linked if not r['pending']]
        why='解析失败' if row['parse_state']=='error' else '已暂停' if not flow['enabled'] and not linked else '等待处理'
        if done:
            why=f"关联 {len(done)} 条 · 其中 {sum(len(r.get('sources',[]))>1 for r in done)} 条合并来源"
            if any(r['error'] for r in done):
                why+=' · 需核对'
        entries.append(dict(base,why=why))
    return dict(entries=sorted(entries,key=lambda x:-x['at']),omitted=omitted)


def evidence(store,obj):
    with store.lock:
        row=dict(store.file(obj['file']))
        if row['deleted']:
            raise ValueError('来源已失效')
        path=store.safe_path(row['path'])
    text=row['text'] or ''
    spans=json.loads(row['source_spans'] or '[]')
    value=str(obj.get('value',''))[:250]
    key=str(obj.get('field',''))[:50]
    def score(span):
        sample=text[span['start']:span['end']]
        return (bool(value and value in sample),key in sample)
    span=next((s for s in spans if s['label']==obj.get('page')),None) or max(spans,key=score,default={})
    sample=text[span.get('start',0):span.get('end',len(text))]
    index=sample.find(value) if value else -1
    if index<0:
        index=max(0,sample.find(key))
    result=dict(text=sample[max(0,index-130):index+450],location=span.get('label',''))
    page=re.search(r'第\s*(\d+)\s*页',result['location'])
    if path.suffix.lower() in ('.pdf','.png','.jpg','.jpeg','.webp','.bmp'):
        try:
            from PIL import Image
            if path.suffix.lower()=='.pdf':
                import pypdfium2 as pdf
                with store.proof_lock,pdf.PdfDocument(path) as doc:
                    p=doc[int(page[1])-1 if page else 0]
                    image=p.render(scale=min(2.3,1800/max(p.get_size()))).to_pil().convert('RGB')
            else:
                with Image.open(path) as source:
                    source.thumbnail((1500,1800))
                    image=source.convert('RGB')
            buf=io.BytesIO()
            image.save(buf,'JPEG',quality=86)
            result['image']=base64.b64encode(buf.getvalue()).decode()
        except Exception:
            pass
    return result


def draft(store,obj):
    text=str(obj.get('text','')).strip()[:800]
    if not text:
        raise ValueError('请描述希望整理的资料')
    options=[('专利','专利列表','专利名称 专利号 发明人 专利类型 申请日 授权日'),
             ('获奖|奖项|证书','获奖证书','奖项名称 获奖人 等级 颁发单位 日期 证书编号'),
             ('论文|发表','成果论文','题名 作者 发表渠道 年份 DOI'),
             ('合同','合同台账','协议名称 签约方 金额 期间'),
             ('项目|申报','项目申报','项目名称 负责人 申报单位 预算')]
    for pattern,name,labels in options:
        if re.search(pattern,text):
            fields=labels.split()
            if '专利' in text and re.search('国内|国外|国家|地区|海外',text):
                fields.append('国家/地区')
            if re.search('排名|第几|顺序|排序',text):
                fields.append('本人排名')
            if '年度' in text:
                fields.append('年度')
            tag={'专利列表':'专利','获奖证书':'获奖证书','成果论文':'论文'}.get(name,'')
            break
    else:
        fields=[]
        tag=''
        name='自定义清单'
    match=re.search(r'(?:字段为|抽取|提取|记录|包括|包含)[：: ]*(.+?)(?:[。；]|$)',text)
    if match:
        for part in re.split('[，,、和及]',match[1]):
            key=part.strip()
            if 1<len(key)<=12 and not any(w in key for w in ('发明人','授权时间','排名','本人','全部','文件','地区','国家')):
                fields.append(key)
    if obj.get('model') and not (store.get('ai_enabled')):
        raise ValueError('AI 未启用，请取消勾选后生成本地草稿')
    if obj.get('model'):
        answer=store.ai([dict(role='system',content='将用户的整理请求转换成JSON，格式{"name":"工作流名称","tag":"单一已有标签或空","fields":["字段"]}。专利必须含专利号和发明人，排名用本人排名，地区用国家/地区。只输出对象。'),
                         dict(role='user',content=text)],understanding=True)
        result=json.loads(answer[answer.index('{'):answer.rindex('}')+1])
        if not isinstance(result.get('fields'),list):
            raise ValueError('未得到字段，请使用本地草稿')
        name=str(result.get('name') or name)
        tag=str(result.get('tag') or tag)
        fields=[k for k in result['fields'] if isinstance(k,str)]
    return dict(name=name[:60],tag=tag,fields=list(dict.fromkeys(fields))[:16],pin='置顶' in text)
