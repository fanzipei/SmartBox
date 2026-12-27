"""Virtual organization: content deduplication, hashtags, aliases and ZIP exports.

These operations never rename, move, or remove a source file.
"""
import hashlib
import json
import math
import re
import time
import zipfile
from pathlib import Path
from .file_understanding import short_file_summary
from .workspaces import ignored_file, reserved_path, workspace_name

GENERIC = {'待整理', '未分类', '材料', '资料', '文件', 'documents', 'inbox', '未标注'}
PARENTS = {'RoboCup': '机器人竞赛', '机器人竞赛': '竞赛', '论文': '科研', '项目申报': '科研',
           '科研项目': '科研', '获奖证书': '资质证书', '学历学位': '资质证书',
           '合同': '任职聘用', '任职聘用': '工作经历', '报销': '财务', '预算': '财务'}


def tag_name(value):
    if not isinstance(value, str):
        raise ValueError('hashtag 必须为文字')
    value = re.sub(r'^[#＃]+', '', value.strip()).strip()
    if not value or any(c in value for c in '\r\n\t,，;；/\\'):
        raise ValueError('hashtag 为 1–40 个字符，不能包含分隔符或路径')
    if re.search(r'robocup|机器人.*(?:足球|大赛)|3v3.*足球', value, re.I):
        return 'RoboCup'
    if len(value)>40:
        raise ValueError('hashtag 最多 40 个字符')
    return re.sub(r'\s+', '_', value)


def broad_tag(value):
    if not isinstance(value, str) or not value.strip() or value.casefold() in GENERIC:
        return ''
    if re.search(r'robocup|机器人.*(?:足球|大赛)|3v3.*足球', value, re.I):
        return 'RoboCup'
    if re.search(r'合同|辞令|聘任|聘用|任职', value):
        return '任职聘用'
    if len(value) > 16:
        if re.search(r'研究|科研|论文|预测|模型|系统', value):
            return '科研'
        return ''
    return tag_name(value)


def export_name(value, original):
    name = str(value).strip()
    if not name:
        return ''
    if len(name) > 180 or name in ('.', '..') or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith(('.', ' ')):
        raise ValueError('显示名称必须为有效的单个文件名，不能包含路径或特殊字符')
    if re.match(r'^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\.|$)', name, re.I):
        raise ValueError('此文件名为系统保留名称')
    suffix = Path(original).suffix
    entered = Path(name).suffix
    if not entered:
        name += suffix
    elif suffix and entered.lower() != suffix.lower():
        raise ValueError('请保留原文件扩展名 ' + suffix)
    return name


class OrganizationMixin:
    def init_organization(self):
        with self.lock:
            columns = {r[1] for r in self.db.execute('PRAGMA table_info(files)')}
            for name, definition in {'hashtags': "TEXT DEFAULT '[]'", 'display_name': "TEXT DEFAULT ''",
                                     'tag_manual': 'INTEGER DEFAULT 0', 'meta_revision': 'INTEGER DEFAULT 1',
                                     'pinned': 'INTEGER DEFAULT 0', 'importance': 'INTEGER DEFAULT 0',
                                     'access_count': 'INTEGER DEFAULT 0', 'last_access': 'REAL DEFAULT 0'}.items():
                if name not in columns:
                    self.db.execute(f'ALTER TABLE files ADD COLUMN {name} {definition}')
            self.db.executescript('''
              CREATE TABLE IF NOT EXISTS hashtag_catalog(name TEXT PRIMARY KEY COLLATE NOCASE,active INTEGER NOT NULL DEFAULT 1);
              CREATE TABLE IF NOT EXISTS hashtag_alias(source TEXT PRIMARY KEY COLLATE NOCASE,target TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS hashtag_edges(parent TEXT COLLATE NOCASE,child TEXT COLLATE NOCASE,PRIMARY KEY(parent,child));
              CREATE TABLE IF NOT EXISTS hashtag_parent_overrides(name TEXT PRIMARY KEY COLLATE NOCASE);
              CREATE TABLE IF NOT EXISTS workspace_tags(workspace TEXT, name TEXT COLLATE NOCASE,
                PRIMARY KEY(workspace,name));
            ''')
            marker = self.db.execute("SELECT value FROM settings WHERE key='organization_version'").fetchone()
            if marker is None:
                # Migrate old project names without consulting or touching the filesystem.
                for row in self.db.execute('SELECT id,project,path FROM files').fetchall():
                    name = broad_tag(row['project'])
                    if not name and re.search(r'robocup|机器人.*(?:足球|大赛)|3v3.*足球', row['path'], re.I):
                        name = 'RoboCup'
                    tags = [name] if name else []
                    if name:
                        self.db.execute('INSERT OR IGNORE INTO hashtag_catalog(name) VALUES(?)', (name,))
                    self.db.execute("UPDATE files SET hashtags=?,project=?,state=CASE WHEN parse_state='ready' THEN 'pending' ELSE state END WHERE id=?",
                                    (json.dumps(tags, ensure_ascii=False), name or '待整理', row['id']))
                self.db.execute("INSERT INTO settings VALUES('organization_version','1')")
            self.db.execute("UPDATE settings SET value='false' WHERE key='auto_organize'")
            self.db.commit()
            self._coalesce_existing_duplicates()
            for row in self.db.execute('SELECT name FROM hashtag_catalog WHERE active=1').fetchall():
                self._default_parents(row['name'])
            self.db.commit()

    def _coalesce_existing_duplicates(self):
        groups = {}
        for row in self.db.execute('SELECT rowid AS ordinal,* FROM files WHERE deleted=0 ORDER BY rowid'):
            groups.setdefault(row['hash'], []).append(dict(row))
        for rows in groups.values():
            if len(rows) < 2:
                continue
            manual = next((r for r in rows if r['tag_manual']), None)
            labels = json.loads(manual['hashtags']) if manual else list(dict.fromkeys(t for r in rows for t in json.loads(r['hashtags'])))
            best = next((r for r in rows if r['state'] == 'ready' and r['text']), None) or next((r for r in rows if r['parse_state'] == 'ready'), rows[0])
            alias = next((r['display_name'] for r in rows if r['display_name']), '')
            self.db.execute('UPDATE files SET hashtags=?,display_name=?,tag_manual=?,text=?,source_spans=?,summary=?,tags=?,parse_state=?,state=?,error=?,pinned=?,importance=?,access_count=?,last_access=? WHERE hash=? AND deleted=0',
                            (json.dumps(labels, ensure_ascii=False), alias, int(manual is not None), best['text'], best['source_spans'], best['summary'], best['tags'], best['parse_state'], best['state'], best['error'], max(r['pinned'] for r in rows), max(r['importance'] for r in rows), max(r['access_count'] for r in rows), max(r['last_access'] for r in rows), best['hash']))
        self.db.commit()

    def inherit_duplicate(self, fid, file_hash):
        # Caller holds the database lock. Reuse content and manual metadata for an identical copy.
        previous = self.db.execute('SELECT * FROM files WHERE hash=? AND id!=? AND deleted=0 ORDER BY rowid LIMIT 1', (file_hash, fid)).fetchone()
        if previous:
            columns = ('hashtags', 'display_name', 'tag_manual', 'text', 'source_spans', 'summary', 'tags', 'parse_state', 'state', 'error', 'pinned', 'importance', 'access_count', 'last_access')
            values = [previous[k] for k in columns]
            if previous['parse_state'] == 'reading':
                values[columns.index('parse_state')] = 'pending'
            self.db.execute('UPDATE files SET ' + ','.join(k+'=?' for k in columns) + ' WHERE id=?', (*values, fid))

    def _fallback_snapshot(self, include_text, workspace, now):
        """Development mode without the compiled engine."""
        groups = {}
        for row in self.rows(include_text=include_text, stable=True):
            path = row['path']
            if reserved_path(path) or ignored_file(path.rsplit('/',1)[-1].rstrip(' .')):
                continue
            if not workspace or workspace_name(path) == workspace:
                groups.setdefault(row['hash'], []).append(row)
        metadata = dict(self.db.execute('SELECT hash,metadata FROM file_understanding'))
        docs = []
        for copies in groups.values():
            doc = dict(copies[0])
            doc['hashtags'] = list(dict.fromkeys(t for r in copies for t in json.loads(r['hashtags'])))
            doc['copies'] = [{'id': r['id'], 'path': r['path']} for r in copies]
            doc['copy_count'] = len(copies)
            doc['_metadata'] = metadata.get(doc['hash'])
            doc['rank_score'] = (doc['pinned'] * 10000 + doc['importance'] * 500
                + math.log1p(doc['access_count']) * 20
                + (30 * math.exp((doc['last_access']-now)/(30*86400)) if doc['last_access'] else 0))
            docs.append(doc)
        return sorted(docs, key=lambda r: (r['rank_score'], r['updated'] or 0), reverse=True)

    def documents(self, include_text=False, workspace=''):
        return self._document_snapshot(include_text, workspace)[0]

    def documents_with_progress(self, workspace=''):
        with self.lock:
            docs, counts = self._document_snapshot(False, workspace)
            # The toolbar always reports global progress, including other folders.
            return docs, self.processing(None if workspace else counts)

    def _document_snapshot(self, include_text, workspace):
        from .core import engine
        counts = None
        with self.lock:
            native = getattr(self.db, 'native', None)
            if engine and hasattr(native, 'file_snapshot'):
                docs, counts = native.file_snapshot(workspace, time.time(), include_text)
            else:
                docs = self._fallback_snapshot(include_text, workspace, time.time())
            pictures = {}
            for h,raw,edits in self.db.execute("""SELECT hash,extracted,edits FROM workflow_rows
                    WHERE signature!='' AND extracted LIKE '%"_award_visual"%' ORDER BY rowid"""):
                fields = json.loads(raw)
                if requested := fields.pop('_award_visual',None):
                    pictures[h] = (fields,json.loads(edits),requested)
            sources = dict(self.db.execute('SELECT pdf_hash,slide_id FROM presentation_exports')) if not workspace or workspace.casefold() == 'ppt' else {}
        source_docs = {r['id']:doc for doc in docs for r in doc['copies']} if sources else {}
        for result in docs:
            result['name'] = result['display_name'] or result['path'].rsplit('/',1)[-1]
            metadata = result.pop('_metadata')
            details = result['understanding'] = json.loads(metadata) if metadata else {}
            if result['hash'] in pictures and details.get('type') in (None,'获奖证书','其他文件'):
                from .file_understanding import DIMENSIONS
                fields, edits, requested = pictures[result['hash']]
                details['type'] = '获奖证书'
                current = details.setdefault('fields',{})
                for key in DIMENSIONS['获奖证书']:
                    if key not in requested:
                        continue
                    value = edits.get(key,fields.get(key))
                    if value:
                        current[key] = {'value':value, 'quote':'手动修改' if key in edits else '证书原图识别，建议核对'}
                    else:
                        current.pop(key,None)
            names = (result['path'], result['name'])
            result['short_summary'] = (
                short_file_summary(details.get('short_summary'),filenames=names)
                or short_file_summary(result['summary'],filenames=names)
                or short_file_summary(details.get('visual',{}).get('description'),filenames=names,fields=details.get('fields'))
            )
            source = source_docs.get(sources.get(result['hash']))
            if source:
                result['presentation_source'] = {'id':source['id'], 'name':source['display_name'] or Path(source['path']).name}
        return docs, counts

    def tag_scope(self, contents, wanted, mode='all', *, edges=None):
        from .core import engine
        if edges is None:
            edges = self.tag_edges()
        edges = [(p.casefold(),c.casefold()) for p,c in edges]
        tags = [[t.casefold() for t in doc['hashtags']] for doc in contents]
        if engine:
            return engine.tag_scope(tags, edges, wanted, mode=='all')
        counts, ids = {}, []
        for i,pending in enumerate(tags):
            if wanted and not pending:
                pending.append('__untagged__')
            seen = set()
            while pending:
                name = pending.pop()
                if name not in seen:
                    seen.add(name)
                    pending.extend(a for a,b in edges if b==name)
            if not wanted:
                for tag in seen:
                    counts[tag] = counts.get(tag,0)+1
            elif (wanted <= seen if mode=='all' else not wanted.isdisjoint(seen)):
                ids.append(i)
        return ids,counts

    def catalog(self, workspace='', assets=None, docs=None):
        if docs is None:
            docs = self.documents(workspace=workspace) if workspace else self.documents()
        if assets is None:
            assets = self.material_library(include_text=False, workspace=workspace) if workspace else []
        with self.lock:
            edges = self.tag_edges()
            parents = {}
            for parent,child in edges:
                parents.setdefault(child.casefold(), []).append(parent)
            _,counts = self.tag_scope(docs+assets, set(), edges=edges)
            visible = set(counts)
            if workspace:
                assigned = [r[0] for r in self.db.execute('SELECT name FROM workspace_tags WHERE workspace=?', (workspace,))]
                if assigned:
                    _, inherited = self.tag_scope([{'hashtags':assigned}], set(), edges=edges)
                    visible.update(inherited)
            labels = [{'name':name, 'count':counts.get(name.casefold(),0), 'parents':parents.get(name.casefold(),[])}
                      for name, in self.db.execute('SELECT name FROM hashtag_catalog WHERE active=1 ORDER BY name COLLATE NOCASE')]
            raw = sum(doc['copy_count'] for doc in docs)
        if workspace:
            labels = [tag for tag in labels if tag['name'].casefold() in visible]
            edges = [(parent,child) for parent,child in edges if child.casefold() in visible and parent.casefold() in visible]
        return {'hashtags': labels, 'edges': edges, 'stats': {'original_count': raw, 'unique_count': len(docs), 'duplicate_count': raw-len(docs)}}

    def classification_tags(self):
        """Return the configured automatic themes, following later user merges."""
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE key='classification_tags'").fetchone()
            if row is None:
                return []
            aliases = dict(self.db.execute('SELECT source,target FROM hashtag_alias'))
            active = {r[0] for r in self.db.execute('SELECT name FROM hashtag_catalog WHERE active=1')}
            return list(dict.fromkeys(aliases.get(tag, tag) for tag in json.loads(row[0]) if aliases.get(tag, tag) in active))

    def resolve_tag(self, name):
        seen = set()
        while name.casefold() not in seen:
            seen.add(name.casefold())
            alias = self.db.execute('SELECT target FROM hashtag_alias WHERE source=?', (name,)).fetchone()
            if not alias:
                break
            name = alias['target']
        return name

    def normalize_tags(self, values, manual=False, *, extra_allowed=()):
        if not isinstance(values, list) or len(values) > 20:
            raise ValueError('请选择最多 20 个 hashtag')
        allowed = set(self.classification_tags()) if not manual else set()
        if allowed:
            allowed.update(self.resolve_tag(name) for name in extra_allowed)
        result = []
        for value in values:
            name = tag_name(value)
            if not manual and name.casefold() in GENERIC:
                continue
            name = self.resolve_tag(name)
            if allowed and name not in allowed:
                continue
            existing = self.db.execute('SELECT * FROM hashtag_catalog WHERE name=?', (name,)).fetchone()
            if existing and not existing['active'] and not manual:
                continue
            if existing:
                name = existing['name']
                if manual:
                    self.db.execute('UPDATE hashtag_catalog SET active=1 WHERE name=?', (name,))
            else:
                self.db.execute('INSERT INTO hashtag_catalog(name) VALUES(?)', (name,))
                self._default_parents(name)
            if name.casefold() not in {t.casefold() for t in result}:
                result.append(name)
        return result[:2] if allowed else result

    def automatic_course_tag(self, value, parent):
        """Register a course under teaching without expanding the general AI vocabulary."""
        name = self.resolve_tag(tag_name(value))
        existing = self.db.execute('SELECT name,active FROM hashtag_catalog WHERE name=?', (name,)).fetchone()
        if existing:
            if not existing['active']:
                return ''
            name = existing['name']
        if name.casefold() in {tag.casefold() for tag in self.ancestors(parent)} or name.casefold() in GENERIC:
            return ''
        if parent.casefold() in {tag.casefold() for tag in self.ancestors(name)}:
            return name
        if self.db.execute('SELECT 1 FROM hashtag_parent_overrides WHERE name=?', (name,)).fetchone():
            return ''
        self.db.execute('INSERT OR IGNORE INTO hashtag_catalog(name) VALUES(?)', (name,))
        self.db.execute('INSERT OR IGNORE INTO hashtag_edges VALUES(?,?)', (parent, name))
        return name

    def edit_documents(self, ids, hashtags=None, mode='replace', display_name=None, note='', pinned=None, importance=None):
        if not isinstance(ids, list) or not ids or len(ids) > 10000 or not all(isinstance(x, str) for x in ids):
            raise ValueError('请选择文件')
        if mode not in ('replace', 'add', 'remove'):
            raise ValueError('标签操作无效')
        if display_name is not None and len(ids) != 1:
            raise ValueError('显示名称请逐个文件修改')
        if pinned is not None and not isinstance(pinned, bool):
            raise ValueError('置顶状态无效')
        if importance is not None and (type(importance) is not int or importance not in range(4)):
            raise ValueError('重要程度为 0–3')
        with self.scan_lock, self.lock:
            targets = {}
            for fid in ids:
                row = self.file(fid)
                if row['deleted']:
                    raise ValueError('文件已不存在，请刷新后再试')
                targets[row['hash']] = row
            # Validate the whole batch before any mutation.
            if hashtags is not None:
                if not isinstance(hashtags, list) or len(hashtags) > 20:
                    raise ValueError('最多设置 20 个 hashtag')
                for value in hashtags:
                    tag_name(value)
            alias = export_name(display_name, next(iter(targets.values()))['path']) if display_name is not None else None
            try:
                labels = self.normalize_tags(hashtags, manual=True) if hashtags is not None else None
                for file_hash, row in targets.items():
                    current = json.loads(row['hashtags'])
                    if labels is not None:
                        if mode == 'replace':
                            current = labels
                        elif mode == 'add':
                            current = list(dict.fromkeys(current + labels))
                        else:
                            current = [t for t in current if t.casefold() not in {x.casefold() for x in labels}]
                        self.db.execute('UPDATE files SET hashtags=?,tag_manual=1,meta_revision=meta_revision+1,updated=? WHERE hash=? AND deleted=0',
                                        (json.dumps(current, ensure_ascii=False), time.time(), file_hash))
                    if alias is not None:
                        self.db.execute('UPDATE files SET display_name=?,meta_revision=meta_revision+1,updated=? WHERE hash=? AND deleted=0', (alias, time.time(), file_hash))
                    for key, value in (('pinned', pinned), ('importance', importance)):
                        if value is not None:
                            self.db.execute(f'UPDATE files SET {key}=?,meta_revision=meta_revision+1 WHERE hash=? AND deleted=0', (int(value), file_hash))
                    self.db.execute('INSERT INTO feedback(at,file_id,note,project) VALUES(?,?,?,?)',
                                    (time.time(), row['id'], str(note)[:2000], ' '.join('#'+t for t in current)))
                    self.event('虚拟整理', row['path'], ' '.join('#'+t for t in current))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    def create_tag(self, name, workspace=''):
        with self.lock:
            result = self.normalize_tags([name], manual=True)[0]
            if workspace:
                self.db.execute('INSERT OR IGNORE INTO workspace_tags VALUES(?,?)', (workspace,result))
            self.db.commit()
            return result

    def delete_tag(self, name, workspace=''):
        name = tag_name(name)
        with self.lock:
            existing = self.db.execute('SELECT name FROM hashtag_catalog WHERE name=? AND active=1', (name,)).fetchone()
            if not existing:
                raise ValueError('hashtag 不存在')
            name = existing['name']
            self.db.execute('UPDATE hashtag_catalog SET active=0 WHERE name=?', (name,))
            self.db.execute('DELETE FROM hashtag_edges WHERE parent=? OR child=?', (name, name))
            self.db.execute('DELETE FROM workspace_tags WHERE name=?', (name,))
            for table in ('files','materials'):
                for row in self.db.execute(f'SELECT id,hashtags FROM {table}').fetchall():
                    tags = json.loads(row['hashtags'])
                    updated = [t for t in tags if t.casefold() != name.casefold()]
                    if updated != tags:
                        self.db.execute(f'UPDATE {table} SET hashtags=? WHERE id=?', (json.dumps(updated, ensure_ascii=False), row['id']))
            self.event('删除 hashtag', '', '#'+name, workspaces=(workspace,))
            self.db.commit()

    def rename_tag(self, source, target, workspace=''):
        source, target = tag_name(source), tag_name(target)
        if source.casefold() == target.casefold():
            return
        with self.lock:
            if not self.db.execute('SELECT 1 FROM hashtag_catalog WHERE name=? AND active=1', (source,)).fetchone():
                raise ValueError('hashtag 不存在')
            self.db.execute('DELETE FROM hashtag_alias WHERE source=?', (target,))
            target = self.normalize_tags([target], manual=True)[0]
            for table in ('files','materials'):
                for row in self.db.execute(f'SELECT id,hashtags FROM {table}').fetchall():
                    labels = json.loads(row['hashtags'])
                    updated = list(dict.fromkeys(target if t.casefold() == source.casefold() else t for t in labels))
                    if updated != labels:
                        self.db.execute(f'UPDATE {table} SET hashtags=? WHERE id=?', (json.dumps(updated, ensure_ascii=False), row['id']))
            self.db.execute('UPDATE hashtag_catalog SET active=0 WHERE name=?', (source,))
            self.db.execute('UPDATE hashtag_alias SET target=? WHERE target=? COLLATE NOCASE', (target, source))
            self.db.execute('INSERT OR REPLACE INTO hashtag_alias VALUES(?,?)', (source, target))
            self.db.execute('INSERT OR IGNORE INTO workspace_tags SELECT workspace,? FROM workspace_tags WHERE name=?', (target,source))
            self.db.execute('DELETE FROM workspace_tags WHERE name=?', (source,))
            edges = [(target if a.casefold() == source.casefold() else a, target if b.casefold() == source.casefold() else b) for a, b in self.tag_edges()]
            edges = list(dict.fromkeys((a, b) for a, b in edges if a.casefold() != b.casefold()))
            if self._cyclic(edges):
                self.db.rollback()
                raise ValueError('合并会使标签层级形成循环，请先调整上级标签')
            self.db.execute('DELETE FROM hashtag_edges')
            self.db.executemany('INSERT OR IGNORE INTO hashtag_edges VALUES(?,?)', edges)
            self.event('合并 hashtag', '#'+source, '#'+target, workspaces=(workspace,))
            self.db.commit()

    def _export_documents(self, ids, hashtag, asset_ids):
        docs = self.documents() if asset_ids is None or ids is not None else []
        if ids is not None:
            if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
                raise ValueError('请选择要打包的文件')
            owners = {copy['id']: doc for doc in docs for copy in doc['copies']}
            if not set(ids).issubset(owners):
                raise ValueError('部分所选文件已不存在，请刷新')
            docs = list({owners[fid]['id']: owners[fid] for fid in ids}.values())
        else:
            docs.sort(key=lambda doc: doc['id'])
        selected_ids = set(ids) if ids is not None else None
        if hashtag is not None:
            docs = [d for d in docs if self.matches_tag(d, hashtag)]
        requested = [
            (doc, [copy['id'] for copy in doc['copies'] if copy['id'] in selected_ids]
             if selected_ids is not None else [doc['id']])
            for doc in docs
        ]
        if asset_ids is not None:
            if not isinstance(asset_ids, list) or not asset_ids or not all(isinstance(i, str) for i in asset_ids):
                raise ValueError('请选择要打包的素材')
            materials = {a['id']: a for a in self.material_library(include_text=False)}
            if not set(asset_ids).issubset(materials):
                raise ValueError('部分素材来源已变化，请刷新')
            requested.extend(
                (materials[mid], [mid]) for mid in dict.fromkeys(asset_ids)
                if hashtag is None or self.matches_tag(materials[mid], hashtag)
            )
        if not requested:
            raise ValueError('没有可打包的文件')
        return requested

    def _export_plan(self, ids, hashtag, asset_ids):
        used_names = set()
        entries_by_hash = {}
        with self.lock:
            for doc, requested_ids in self._export_documents(ids, hashtag, asset_ids):
                material = bool(doc.get('asset_kind'))
                if material:
                    original_paths = list(dict.fromkeys(
                        f"{src['path']} / {src['locator']}" for src in doc['sources']
                    ))
                else:
                    original_paths = [copy['path'] for copy in doc['copies']]

                entry = entries_by_hash.get(doc['hash'])
                if entry:
                    entry['ids'].extend(requested_ids)
                    entry['original_paths'] = list(dict.fromkeys(entry['original_paths'] + original_paths))
                    continue

                source_path = doc['path']
                if material:
                    source = self.material_cache_path(self.material_record(doc['id'])['cache_name'])
                    if not source.is_file():
                        source = None
                else:
                    source = None
                    for path in original_paths:
                        candidate = self.safe_path(path)
                        if candidate.is_file():
                            source, source_path = candidate, path
                            break
                if source is None:
                    raise ValueError(f'源文件不可用：{doc["name"]}。请刷新清单后重试。')

                original = doc['name'] if material else doc['path']
                name = export_name(doc['name'], original) or Path(doc['path']).name
                stem, suffix, index = Path(name).stem, Path(name).suffix, 2
                while name.casefold() in used_names:
                    name = f'{stem} ({index}){suffix}'
                    index += 1
                used_names.add(name.casefold())
                entries_by_hash[doc['hash']] = {
                    'name': name, 'source_path': source_path, 'original_paths': original_paths,
                    'ids': requested_ids, 'size': source.stat().st_size, 'source': source, 'hash': doc['hash'],
                }
        return list(entries_by_hash.values())

    @staticmethod
    def _export_plan_token(entries):
        snapshot = [{key: value for key, value in entry.items() if key != 'source'} for entry in entries]
        return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()

    def preview_export(self, ids=None, hashtag=None, asset_ids=None):
        entries = self._export_plan(ids, hashtag, asset_ids)
        return {
            'entries': [{key: entry[key] for key in ('name', 'source_path', 'original_paths', 'ids', 'size')}
                        for entry in entries],
            'plan_token': self._export_plan_token(entries),
        }

    def export_zip(self, target, ids=None, hashtag=None, asset_ids=None, plan_token=None):
        entries = self._export_plan(ids, hashtag, asset_ids)
        if plan_token is not None and plan_token != self._export_plan_token(entries):
            raise ValueError('打包清单已变化，请重新预览后再保存。')
        from .core import engine
        if engine and isinstance(target,(str,Path)) and not Path(target).exists():
            engine.pack(Path(target).absolute(),[(e['source'],e['name'],e['hash']) for e in entries])
            return len(entries)
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
            for entry in entries:
                checksum = hashlib.sha256()
                with entry['source'].open('rb') as src, archive.open(entry['name'], 'w', force_zip64=True) as dst:
                    for chunk in iter(lambda: src.read(1024*1024), b''):
                        checksum.update(chunk)
                        dst.write(chunk)
                if checksum.hexdigest() != entry['hash']:
                    raise ValueError('源文件在打包时发生变化，未导出；请稍后重试')
        return len(entries)

    def tag_edges(self):
        with self.lock:
            return [(r['parent'], r['child']) for r in self.db.execute('SELECT parent,child FROM hashtag_edges')]

    def parents_of(self, name):
        return [a for a, b in self.tag_edges() if b.casefold() == name.casefold()]

    def ancestors(self, name):
        result, pending = set(), [name]
        edges = self.tag_edges()
        while pending:
            item = pending.pop()
            if item in result:
                continue
            result.add(item)
            pending.extend(a for a, b in edges if b.casefold() == item.casefold())
        return result

    def matches_tag(self, doc, name):
        if name == '__untagged__':
            return not doc['hashtags']
        name = tag_name(name).casefold()
        return any(name in {a.casefold() for a in self.ancestors(t)} for t in doc['hashtags'])

    @staticmethod
    def _cyclic(edges):
        adjacency, active, done = {}, set(), set()
        for a, b in edges:
            adjacency.setdefault(a.casefold(), set()).add(b.casefold())
        def visit(node):
            if node in active:
                return True
            if node in done:
                return False
            active.add(node)
            if any(visit(child) for child in adjacency.get(node, ())):
                return True
            active.remove(node)
            done.add(node)
            return False
        return any(visit(n) for n in adjacency)

    def set_parents(self, name, parents, workspace=''):
        name = tag_name(name)
        if not isinstance(parents, list) or len(parents) > 10:
            raise ValueError('最多设置 10 个上级 hashtag')
        for parent in parents:
            tag_name(parent)
        with self.lock:
            try:
                name = self.normalize_tags([name], manual=True)[0]
                parents = self.normalize_tags(parents, manual=True)
                edges = [(a, b) for a, b in self.tag_edges() if b.casefold() != name.casefold()] + [(p, name) for p in parents]
                if self._cyclic(edges):
                    raise ValueError('标签层级不能形成循环，也不能把自身设为上级')
                self.db.execute('DELETE FROM hashtag_edges WHERE child=?', (name,))
                self.db.execute('INSERT OR IGNORE INTO hashtag_parent_overrides VALUES(?)', (name,))
                self.db.executemany('INSERT OR IGNORE INTO hashtag_edges VALUES(?,?)', [(p, name) for p in parents])
                if workspace:
                    self.db.execute('INSERT OR IGNORE INTO workspace_tags VALUES(?,?)', (workspace,name))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise

    def _default_parents(self, name):
        if self.db.execute('SELECT 1 FROM hashtag_parent_overrides WHERE name=?', (name,)).fetchone():
            return
        parent = PARENTS.get(name)
        if not parent:
            return
        row = self.db.execute('SELECT active FROM hashtag_catalog WHERE name=?', (parent,)).fetchone()
        if row and not row['active']:
            return
        self.db.execute('INSERT OR IGNORE INTO hashtag_catalog(name) VALUES(?)', (parent,))
        self.db.execute('INSERT OR IGNORE INTO hashtag_edges VALUES(?,?)', (parent, name))
        self._default_parents(parent)

    def record_access(self, fid):
        with self.lock:
            if hasattr(self.db,'native') and not fid.startswith('asset:') and not self.db.in_transaction:
                self.db.native.file_access(fid,time.time(),None)
                return
            if fid.startswith('asset:'):
                self.material_record(fid)
                self.db.execute('UPDATE materials SET access_count=access_count+1,last_access=? WHERE id=?',(time.time(),fid))
                self.db.commit()
                return
            row = self.file(fid)
            if row['deleted']:
                raise ValueError('文件已不存在')
            self.db.execute('UPDATE files SET access_count=access_count+1,last_access=? WHERE hash=? AND deleted=0', (time.time(), row['hash']))
            self.db.commit()

    def graph(self):
        catalog = self.catalog()
        docs = self.documents()
        labels = [t for t in catalog['hashtags'] if t['count']]
        names = {t['name'] for t in labels}
        nodes = [{'id': 'tag:'+t['name'], 'kind': 'tag', 'label': '#'+t['name'], 'count': t['count']} for t in labels]
        edges = [{'source': 'tag:'+a, 'target': 'tag:'+b, 'kind': 'hierarchy'} for a, b in catalog['edges'] if a in names and b in names]
        if any(not d['hashtags'] for d in docs):
            nodes.append({'id': 'tag:__untagged__', 'kind': 'tag', 'label': '未标注', 'count': sum(not d['hashtags'] for d in docs)})
        for doc in docs:
            nodes.append({'id': 'file:'+doc['id'], 'kind': 'file', 'label': doc['name'], 'file_id': doc['id'], 'pinned': doc['pinned'], 'importance': doc['importance']})
            for label in doc['hashtags'] or ['__untagged__']:
                edges.append({'source': 'tag:'+label, 'target': 'file:'+doc['id'], 'kind': 'tagged'})
        return {'nodes': nodes, 'edges': edges}
