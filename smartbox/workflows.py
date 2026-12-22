"""Local, content-addressed file workflows."""
import base64
import io
import json
import logging
import re
import uuid
import unicodedata

from . import awards, patents, workflow_review as review
import threading
from .organization import tag_name
from .workspaces import workspace_catalog, workspace_name, reserved_path
from pathlib import Path


def compact(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value))


def us_patent(text):
    front = text[:16000]
    number = re.search(r'\(10\)\s*Patent No\.?:\s*(US [\d,]+ [A-Z]\d)',front)
    if not number:
        return {}
    result = {'专利号':number[1]}
    for key,pattern in [('专利名称',r'\(54\)\s*(.{1,300}?)\n\(7\d\)'),
                        ('发明人',r'\(72\)\s*Inventors?:\s*(.{1,500}?)\n\(73\)'),
                        ('申请日',r'\(22\)\s*Filed:\s*([^\n]+)'),
                        ('授权日',r'\(45\)\s*Date of Patent:\s*([^\n]+)')]:
        match = re.search(pattern,front,re.S)
        if match:
            result[key] = ' '.join(match[1].split())
    return result


def local_fields(doc, fields):
    text = unicodedata.normalize('NFKC', doc['text'] or '')
    known = doc['understanding'].get('fields', {})
    primary = us_patent(text) if any(k in fields for k in ('专利号','发明人','专利名称')) else {}
    result = {}
    aliases = {'专利名称': '发明名称|友明名称|及明名称|实用新型名称|外观设计名称',
               '发明人': '友明人|设计人', '授权日': '授权公告日', '申请日': '专利申请日'}
    for key in fields:
        if primary and key in ('专利名称','专利号','发明人','专利类型','申请日','授权日'):
            if key in primary:
                result[key] = primary[key]
            continue
        item = known.get(key, {})
        value = item.get('value', '') if isinstance(item, dict) else ''
        names = [key, *aliases.get(key, '').split('|')]
        labels = '|'.join(r'[ \t]*'.join(map(re.escape, name)) for name in names if name)
        hit = re.search(r'^[ \t]*(?:' + labels + r')\s*[:：]\s*([^\r\n]{1,240})', text, re.M)
        if hit and not value and not re.search(r'[:：]',hit[1]):
            value = hit[1].strip()
        if key == '专利号':
            number = re.search(r'ZL\d{12}\.[0-9X]', compact(text[:4000]).upper())
            if number:
                value = number[0]
        if key == '专利类型':
            kind = re.search(r'(发明|实用新型|外观设计)专利(?:证书|授权公告)', compact(text[:1200]))
            if kind:
                value = kind[1] + '专利'
            elif re.match(r'ZL\d{12}\.[0-9X]$', compact(result.get('专利号',''))):
                value = {'1':'发明专利','2':'实用新型专利','3':'外观设计专利'}.get(compact(result['专利号'])[6], '')
        if value:
            result[key] = value
    return result


def extract(store, doc, fields, guidance="", formats=None):
    formats=formats or {}
    fields=[k for k in fields if k not in ('本人排名','国家/地区','年度')]
    ordered = sorted(fields, key=lambda k: k == '专利类型')
    values = local_fields(doc, ordered)
    if (awards.eligible(doc, fields) and store.get('ai_enabled')):
        try:
            picture = awards.extract_picture(store,doc,fields,guidance)
            if picture is not None:
                return dict(picture, _award_visual=fields), ''
        except Exception as exc:
            logging.warning('Award image reading failed: %s',type(exc).__name__)
            return values, '证书读图失败，已保留本地结果，请核对或重试'
    if '专利号' in fields:
        numbers = set(re.findall(r'ZL\d{12}\.[0-9X]',compact(doc['text'] or '').upper()))
        if len(numbers)>1 or (numbers and us_patent(doc['text'] or '')):
            return values, '含多个专利号，每份文件仅列一条，请核对原件'
    if not fields or not store.get('ai_enabled'):
        return values, ''
    from .field_evidence import extract as extract_evidence
    return extract_evidence(store,doc,fields,values,guidance,formats)


def native_sheets(flow):
    fields = flow['fields']
    if not patents.enabled(flow):
        rows = [['来源文件', *fields]]
        for row in flow['rows']:
            rows.append([row['name'], *(row['values'][k] for k in fields)])
        return [('信息表',[40]+[26]*len(fields),rows)]
    rows = [[*fields,'来源数','核对提示']]
    sources = [['专利号','来源文件（相对 SmartBox 目录）','证书页']]
    for row in flow['rows']:
        refs = row.get('sources',[])
        values = row['values']
        warning = row['error'] or ('待处理' if row['pending'] else '')
        rows.append([*(values[k] for k in fields),len(refs),warning])
        for ref in refs or [dict(path=row.get('path',row['name']),page='')]:
            sources.append([values['专利号'],ref['path'],ref['page']])
    widths={'专利号':24,'专利名称':42,'发明人':44,'专利类型':15,'申请日':20,'授权日':20}
    return [('专利列表',[widths.get(k,24) for k in fields]+[11,24],rows),('来源明细',[24,88,14],sources)]


def workbook(flow):
    from .core import engine
    if engine:
        raw = engine.xlsx(json.dumps(native_sheets(flow),ensure_ascii=False))
        return {'data':base64.b64encode(raw).decode()}
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    if patents.enabled(flow):
        return patents.export_table(flow)
    book = Workbook()
    sheet = book.active
    sheet.title = '信息表'
    sheet.freeze_panes = 'B2'
    fields = flow['fields']
    sheet.append(['来源文件', *fields])
    for row in flow['rows']:
        sheet.append([row['name'], *(row['values'][k] for k in fields)])
    for cells in sheet.rows:
        for cell in cells:
            cell.data_type = 's'  # never interpret filenames or extracted text as formulas
    sheet.auto_filter.ref = sheet.dimensions
    for col in range(1,len(fields)+2):
        sheet.column_dimensions[get_column_letter(col)].width = 40 if col == 1 else 26
    output = io.BytesIO()
    book.save(output)
    return {'data':base64.b64encode(output.getvalue()).decode()}


def apply_feedback(records, rules):
    # Evaluate against the original extraction once, never chain replacements.
    from .core import engine
    if engine:
        changes=[(r['field'],r['before'],r['after'],bool(r.get('entity'))) for r in rules]
        automatic=engine.corrections(changes,[r['values'] for r in records])
        for record,auto in zip(records,automatic):
            manual=record.get('manual',{})
            record.update(raw=record['values'].copy(),automatic=auto,manual=manual,values={**auto,**manual})
        return
    lookup={(r['field'],r['before']):r['after'] for r in rules if not r.get('entity')}
    for record in records:
        raw=record['values'].copy()
        auto={key:lookup.get((key,value),review.aliases(rules,key,value)) for key,value in raw.items()}
        manual=record.get('manual',{})
        record.update(raw=raw,automatic=auto,manual=manual,values={**auto,**manual})


def update_correction(flow, record, obj):
    edits=record['manual'].copy()
    rules=flow.setdefault('rules',[])
    for key in obj.get('reset',[]):
        edits.pop(key,None)
    for key,value in obj.get('values',{}).items():
        if key not in flow['fields'] or not isinstance(value,str) or len(value)>1000:
            raise ValueError('字段已变化或内容过长，请刷新后重试')
        if record.get('sources') and key=='专利号' and patents.identity(value)!=record['hash'][7:]:
            raise ValueError('专利号是合并依据，请核对原件并重新抽取')
        edits[key]=value.strip()
    for key,before in obj.get('learn',{}).items():
        after=edits.get(key)
        if key=='专利号' or not before or not after or before==after or record['raw'].get(key)!=before:
            raise ValueError('原始值已变化或无法用于纠错，请重新核对')
        rules[:]=[r for r in rules if (r['field'],r['before'])!=(key,before)]
        rules.append(dict(id=uuid.uuid4().hex,field=key,before=before,after=after))
    for k,pair in obj.get('entities',{}).items():
        if k not in review.PEOPLE or len(pair)!=2:
            raise ValueError('仅人员、单位字段支持逐项纠错')
        before,after=pair
        if before not in review.members(record['raw'][k]) or after not in review.members(edits.get(k,'')) or before==after:
            raise ValueError('姓名或单位与本次修改不符')
        rules[:]=[r for r in rules if not(r.get('entity') and r['field']==k and r['before']==before)]
        rules.append(dict(id=uuid.uuid4().hex,field=k,before=before,after=after,entity=True))
    return edits


class WorkflowMixin:
    def init_workflows(self):
        self.workflow_active=False
        self.proof_lock=threading.Lock()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS flow_checks(flow TEXT,key TEXT,data TEXT,PRIMARY KEY(flow,key));
            CREATE TABLE IF NOT EXISTS patent_edits(flow TEXT, number TEXT, edits TEXT, PRIMARY KEY(flow,number));
            CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, config TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS workflow_rows(
                flow TEXT, hash TEXT, signature TEXT, extracted TEXT, edits TEXT DEFAULT '{}', error TEXT,
                PRIMARY KEY(flow,hash));
        """)

    def flows(self):
        return [json.loads(r[0]) for r in self.db.execute('SELECT config FROM workflows ORDER BY rowid')]

    def workflow_command(self, obj):
        if obj.get('action')=='draft':
            return review.draft(self,obj)
        if obj.get('action')=='proof':
            return review.evidence(self,obj)
        with self.lock, self.db:
            action = obj.get('action')
            fid = obj.get('id')
            flow = next((f for f in self.flows() if f['id']==fid), None)
            if action == 'list':
                return self.workflow_view(obj.get('workspace',''))
            if not flow and (fid or action!='save'):
                raise ValueError('工作流已不存在')
            if action=='coverage':
                ws=obj.get('workspace','')
                return review.coverage(self,flow,ws,self.workflow_view(ws,fid)['items'][0]['rows'])
            if action == 'export':
                items = self.workflow_view(obj.get('workspace',''),fid)['items']
                if not items:
                    raise ValueError('请切换到对应目录')
                if 'keys' in obj:
                    items[0]['rows']=[r for r in items[0]['rows'] if r['hash'] in obj['keys']]
                return workbook(items[0])
            if action == 'delete':
                self.db.execute('DELETE FROM flow_checks WHERE flow=?',(fid,))
                self.db.execute('DELETE FROM patent_edits WHERE flow=?',(fid,))
                self.db.execute('DELETE FROM workflow_rows WHERE flow=?',(fid,))
                self.db.execute('DELETE FROM workflows WHERE id=?',(fid,))
                return {}
            if action=='forget':
                flow['rules']=[r for r in flow.get('rules',[]) if r['id']!=obj.get('rule')]
                self.db.execute('UPDATE workflows SET config=? WHERE id=?',(json.dumps(flow),fid))
                return {}
            if action in ('correct','retry'):
                key=obj.get('hash')
                records=self.workflow_view('',fid)['items'][0]['rows']
                record=next((r for r in records if r['hash']==key),None)
                if not record:
                    raise ValueError('记录已变化，请刷新')
                if action=='retry':
                    self.db.executemany("UPDATE workflow_rows SET signature='' WHERE flow=? AND hash=?",
                                        [(fid,h) for h in record.get('files',[key])])
                    return {}
                if 'expected' in obj and obj['expected']!=record['values']:
                    raise ValueError('抽取结果已变化，请关闭后重新核对')
                edits=update_correction(flow,record,obj)
                if 'confirm' in obj:
                    checks={k:edits.get(k,record['automatic'][k]) for k in obj['confirm'] if k in flow['fields']}
                    self.db.execute('REPLACE INTO flow_checks VALUES(?,?,?)',(fid,key,json.dumps(checks)))
                else:
                    self.db.execute('DELETE FROM flow_checks WHERE flow=? AND key=?',(fid,key))
                if key.startswith('patent:'):
                    self.db.execute('REPLACE INTO patent_edits VALUES(?,?,?)',(fid,key[7:],json.dumps(edits)))
                else:
                    self.db.execute('UPDATE workflow_rows SET edits=? WHERE flow=? AND hash=?',(json.dumps(edits),fid,key))
                self.db.execute('UPDATE workflows SET config=? WHERE id=?',(json.dumps(flow),fid))
                return {}
            if action=='toggle':
                flow['enabled'] = not flow['enabled']
            elif action=='save':
                name, tag, keyword, scope = [str(obj.get(k,'')).strip() for k in ('name','tag','keyword','scope')]
                fields = list(dict.fromkeys(k.strip() for k in obj.get('fields',[]) if isinstance(k,str) and k.strip()))
                formats={}
                plain=[]
                for spec in fields:
                    match=re.fullmatch(r'(.+?)[:：](文本|数字|日期|多值|推断|枚举[（(].+[）)])',spec)
                    if match:
                        formats[match[1]]=match[2]
                        plain.append(match[1])
                    else:
                        plain.append(spec)
                fields=list(dict.fromkeys(plain))
                if not name or len(name)>60 or len(fields)>16 or any(len(k)>32 for k in fields):
                    raise ValueError('请填写名称，最多设置 16 个字段，每个字段不超过 32 字')
                if scope and scope not in workspace_catalog(self.vault):
                    raise ValueError('目录不存在')
                pin = obj.get('pin') is True
                if not fields and not pin:
                    raise ValueError('请添加字段或选择置顶操作')
                if not flow:
                    fid = uuid.uuid4().hex
                    excluded = [] if obj.get('backfill') else [r[0] for r in self.db.execute('SELECT DISTINCT hash FROM files WHERE deleted=0')]
                    flow = dict(id=fid,enabled=True,excluded=excluded)
                for k in ('person','guidance'):
                    if k in obj:
                        flow[k]=str(obj[k]).strip()[:250]
                source=obj.get('reference',flow.get('reference',''))
                if source and source not in {f['id'] for f in self.flows() if f['id']!=fid}:
                    raise ValueError('请重新选择引用工作流')
                flow['reference']=source
                flow['formats']=formats
                flow.update(name=name,tag=tag_name(tag) if tag else '',keyword=keyword,scope=scope,fields=fields,pin=pin)
            else:
                raise ValueError('未知操作')
            self.db.execute('INSERT INTO workflows VALUES(?,?) ON CONFLICT(id) DO UPDATE SET config=excluded.config',
                            (fid,json.dumps(flow,ensure_ascii=False)))
            return {'id':fid}

    def workflow_docs(self, flow, workspace='', copies=False):
        native = getattr(self.db, 'native', None)
        if native:
            tag = flow['tag']
            if tag and tag != '__untagged__':
                tag = tag_name(tag)
            keys = ('id','hash','path','display_name','hashtags','parse_state','name')
            for row in native.workflow_docs(flow['scope'] or workspace, list(flow['excluded']),
                                            flow['keyword'].lower(),tag,copies):
                yield dict(zip(keys,row))
            return
        skip = set(flow['excluded'])
        # Use the same first active copy as documents(), without rebuilding previews
        # and summaries for every file on each background pass.
        scope = flow['scope'] or workspace
        seen = set()
        rows = self.db.execute("""SELECT id,hash,path,display_name,hashtags,parse_state
                                  FROM files WHERE deleted=0 ORDER BY rowid""")
        parents = {}
        for row in rows:
            if row['hash'] in skip or (not copies and row['hash'] in seen) or reserved_path(row['path']):
                continue
            if scope and workspace_name(row['path'])!=scope:
                continue
            name = row['display_name'] or Path(row['path']).name
            if flow['keyword'] and flow['keyword'].casefold() not in name.casefold():
                continue
            if flow['tag']:
                tags = row['hashtags']
                if tags not in parents:
                    parents[tags] = self.matches_tag({'hashtags':json.loads(tags)},flow['tag'])
                if not parents[tags]:
                    continue
            seen.add(row['hash'])
            yield dict(row,name=name)

    def workflow_view(self, workspace, only=None, allow_links=True):
        items = []
        for flow in self.flows():
            if only and flow['id']!=only:
                continue
            if workspace and flow['scope'] not in ('',workspace):
                continue
            saved = {r['hash']:r for r in self.db.execute('SELECT * FROM workflow_rows WHERE flow=?',(flow['id'],))}
            records = []
            ocr={r[0] for r in self.db.execute("SELECT hash FROM files WHERE deleted=0 AND (source_spans LIKE '%ocr%' OR lower(path) GLOB '*.jpg' OR lower(path) GLOB '*.png')")}
            split=patents.enabled(flow)
            for doc in self.workflow_docs(flow, workspace, copies=split):
                row = saved.get(doc['hash'])
                if row and row['signature'] and json.loads(row['signature'])[:2] != [flow['fields'],flow['pin']]:
                    row = None
                if not row and not flow['enabled']:
                    continue
                values=json.loads(row['extracted']) if row else {}
                manual=json.loads(row['edits']) if row else {}
                if split and manual and not values.get('_parts'):
                    values.update(manual)
                records.append(dict(picture=values.get('_picture_fields',{}),conflicts=values.get('_picture_conflicts',[]),manual={k:v for k,v in manual.items() if k in flow['fields']},path=doc['path'],parts=values.get('_parts'),members=values.get('_members'),hash=doc['hash'],id=doc['id'],name=doc['name'],
                                    values={k:values.get(k,'') for k in flow['fields']},
                                    pending=not row or not row['signature'],error=row['error'] if row else ''))
            if split:
                edits={k:json.loads(v) for k,v in self.db.execute('SELECT number,edits FROM patent_edits WHERE flow=?',(flow['id'],))}
                records=patents.aggregate(records,flow['fields'],edits)
            apply_feedback(records,flow.get('rules',[]))
            for r in records:
                r['ocr']=all(h in ocr for h in r.get('files',[r['hash']]))
            if allow_links and flow.get('reference'):
                # Only explicitly verified, same-key values can fill blanks.
                refs={}
                for source in self.workflow_view(workspace,flow['reference'],False)['items']:
                    for other in source['rows']:
                        if not other['pending']:
                            refs[other['hash']]={k:v for k,v in other['values'].items() if other['checks'][k]=='已确认'}
                for record in records:
                    record['linked']=[]
                    for k,v in refs.get(record['hash'],{}).items():
                        if v and k in record['values'] and not record['values'][k] and k not in record['manual']:
                            record['values'][k]=record['automatic'][k]=v
                            record['linked'].append(k)
            review.confidence(self,flow,records)
            items.append({k:v for k,v in flow.items() if k!='excluded'} | {'rows':records})
        return {'items':items}

    def workflow_step(self):
        with self.lock:
            for flow in self.flows():
                if not flow['enabled']:
                    continue
                saved = dict(self.db.execute('SELECT hash,signature FROM workflow_rows WHERE flow=?',(flow['id'],)))
                metadata = dict(self.db.execute('SELECT hash,metadata FROM file_understanding'))
                for doc in self.workflow_docs(flow):
                    if doc['parse_state'] in ('pending','reading'):
                        continue
                    doc['understanding'] = json.loads(metadata.get(doc['hash'],'{}'))
                    signature = json.dumps([flow['fields'],flow['pin'],doc['understanding'].get('fields'),doc['parse_state'],patents.enabled(flow),flow.get('guidance',''),flow.get('formats',{})])
                    if awards.eligible(doc,flow['fields']):
                        previous = saved.get(doc['hash'])
                        if (self.get('ai_enabled')) or (previous and awards.VERSION in previous):
                            parts = json.loads(signature)
                            parts[2] = awards.VERSION
                            signature = json.dumps(parts)
                    if saved.get(doc['hash']) != signature:
                        break
                else:
                    continue
                break
            else:
                return False
            current = self.file(doc['id'])
            doc.update(text=current['text'],source_spans=current['source_spans'])
            guidance=flow.get('guidance','')
            if guidance and not patents.enabled(flow):
                examples=[]
                for example, in self.db.execute('SELECT data FROM flow_checks WHERE flow=? ORDER BY rowid DESC LIMIT 8',(flow['id'],)):
                    values={k:v[:45] for k,v in json.loads(example).items() if k in flow['fields'] and v}
                    if values:
                        examples.append(values)
                    if len(examples)>=2:
                        break
                if examples:
                    guidance+='。已核对的格式示例，不得照抄：'+json.dumps(examples,ensure_ascii=False)
        if patents.enabled(flow):
            error=''
            if Path(doc['path']).suffix.lower()=='.zip':
                values={'_members':patents.archive_members(self.safe_path(doc['path']))}
            else:
                values={'_parts':patents.segment(doc,flow['fields'],us_patent,local_fields)}
        else:
            values,error = extract(self,doc,flow['fields'],guidance,flow.get('formats'))
        with self.lock, self.db:
            if flow not in self.flows() or not any(d['hash']==doc['hash'] for d in self.workflow_docs(flow)):
                return True
            prior = saved.get(doc['hash'])
            live = self.db.execute('SELECT signature FROM workflow_rows WHERE flow=? AND hash=?',
                                   (flow['id'],doc['hash'])).fetchone()
            if (live[0] if live else None) != prior or self.file(doc['id'])['revision'] != current['revision']:
                return True
            if error and prior is not None and (awards.VERSION in prior or error.startswith(('原图识别失败','证书读图失败'))):
                earlier = self.db.execute('SELECT extracted FROM workflow_rows WHERE flow=? AND hash=?',
                                          (flow['id'],doc['hash'])).fetchone()
                if earlier and json.loads(earlier[0]) and (not prior or json.loads(prior)[0]==flow['fields']):
                    values = json.loads(earlier[0])
                    error = '读图失败，已保留上次结果，请核对或重试'
            if flow['pin'] and (not prior or not json.loads(prior)[1]):
                self.db.execute('UPDATE files SET pinned=1 WHERE hash=? AND deleted=0',(doc['hash'],))
            self.db.execute("""INSERT INTO workflow_rows(flow,hash,signature,extracted,error) VALUES(?,?,?,?,?)
                            ON CONFLICT(flow,hash) DO UPDATE SET signature=excluded.signature,
                            extracted=excluded.extracted,error=excluded.error""",
                            (flow['id'],doc['hash'],signature,json.dumps(values,ensure_ascii=False),error))
            self.event('工作流',doc['path'],flow['name'])
        return True

    def run_workflows(self):
        seen = -1
        while not self.stop.wait(.3):
            try:
                with self.lock:
                    version = self.db.total_changes
                    self.workflow_active=version != seen
                if version != seen and not self.workflow_step():
                    seen = version
            except Exception:
                logging.exception('Workflow processing failed')
                self.stop.wait(5)
            finally:
                self.workflow_active=False
