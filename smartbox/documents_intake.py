"""Conservative local intake for the top level of the Documents folder."""
import errno
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from .document_purpose import presentation_purpose
from .file_understanding import local_document_type
from .formats import IMAGE_FORMATS, VIDEO_FORMATS
from .workspaces import is_link, ignored_file, workspace_catalog
from .workspace_tags import outcome_tags


DOCUMENTS = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.tsv', '.md', '.txt', '.rtf'}
SLIDES = {'.ppt', '.pptx', '.pptm', '.odp'}
OUTCOMES = {'成果论文', '获奖证书', '专利资料'}
MATERIALS = {'申报材料', '合同协议', '人事材料', '行政材料', '会议材料', '项目材料'}
RESEARCH_GRAPH = re.compile(r'architecture|framework|research roadmap|模型架构|研究路线图|模型框架', re.I)
RESEARCH_CONTENT = re.compile(r'embedding|quantiz|encoder|decoder|training|transformer|实验结果|训练|算法|消融实验', re.I)


def destination(path, text):
    suffix = path.suffix.lower()
    if suffix in SLIDES:
        return 'PPT'
    kind = local_document_type(path.name, text)
    title = path.stem
    if suffix == '.pdf' and presentation_purpose(path.name, text) in {'教学', '科研'}:
        if kind not in OUTCOMES and (kind == '教学课件' or re.search(r'课件|讲义|幻灯片|slides|presentation|学术报告|汇报', title, re.I)):
            return 'PPT'
    if kind in OUTCOMES:
        return '成果库'
    if kind in MATERIALS:
        return '文档材料'
    if suffix in DOCUMENTS | IMAGE_FORMATS:
        labels = outcome_tags(path.name, text)
        if labels and labels[0] in {'RoboCup', '获奖证书', '专利', '学历资质'}:
            return '成果库'
    if suffix in DOCUMENTS and re.search(r'申报书|申请书|意见书|申请表|工作总结|会议纪要|评审意见', title):
        return '文档材料'
    if suffix in IMAGE_FORMATS and RESEARCH_GRAPH.search(text[:1600]) and RESEARCH_CONTENT.search(text[:1600]):
        return '成果库'
    return ''


def routing_text(text,metadata):
    # Only promote values that can be checked against the actual file.
    from .field_evidence import norm
    body=norm(text)
    clues=[]
    for item in metadata.get('fields',{}).values():
        value=item.get('value','') if isinstance(item,dict) else ''
        if (2<=len(value)<=60 and item.get('review','') in ('','图文一致')
                and norm(value) in body and norm(value) in norm(item.get('quote',''))):
            clues.append(value)
    return '\n'.join(dict.fromkeys(clues))[:240] if len(set(clues))>=2 else ''


def match_folder(path,text,catalog):
    legacy=destination(path,text)
    title=path.stem.casefold()
    body=text.casefold()
    scores=[]
    for name,folder in catalog.items():
        if folder.error or not folder.auto_route:
            continue
        if not folder.custom and name in ('PPT','成果库','文档材料'):
            if name==legacy:
                scores.append((5,name))
            continue
        signals=[]
        for term in folder.keywords:
            key=term.casefold()
            if len(key)<2:
                continue
            if key in title or key==path.suffix[1:].casefold():
                signals.append(7)
            elif key in body[:250]:
                signals.append(5)
            elif body.count(key)>=2:
                signals.append(4)
            elif key in body:
                signals.append(2)
        if signals:
            scores.append((max(signals)+min(3,len(signals)-1),name))
    scores.sort(reverse=True)
    if not scores or scores[0][0]<4 or (len(scores)>1 and scores[0][0]==scores[1][0]):
        return ''
    return scores[0][1]


def file_version(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def publish(source, target):
    """Use a file operation that fails if the destination name is occupied."""
    if os.name == 'nt':
        source.rename(target)
    else:
        os.link(source, target)
        source.unlink()


def move_file(source, target, version, digest, checksum):
    if is_link(source) or file_version(source) != version:
        raise OSError('源文件已更改')
    from .core import engine
    if engine:
        return engine.relocate(source,target,checksum)
    try:
        publish(source, target)
        return
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, 'winerror', None) != 17:
            raise
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.part', delete=False) as staging:
        staged = Path(staging.name)
    try:
        shutil.copy2(source, staged)
        if digest(staged) != checksum or file_version(source) != version:
            raise OSError('源文件复制期间已更改')
        publish(staged, target)
        if file_version(source) == version and not is_link(source):
            source.unlink()
    finally:
        staged.unlink(missing_ok=True)


class DocumentsIntake:
    def __init__(self, store, root, extract, digest, vault_root=False):
        self.vault_root=vault_root
        self.signature=None
        self.store = store
        self.root = Path(root).resolve()
        self.extract = extract
        self.digest = digest
        self.seen = {}
        self.completed = {}
        self.retry = {}

        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS documents_intake_moves (
                id TEXT PRIMARY KEY, at REAL NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL,
                checksum TEXT NOT NULL, vault TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0)""")

            if 'origin' not in {r[1] for r in store.db.execute('PRAGMA table_info(documents_intake_moves)')}:
                store.db.execute("ALTER TABLE documents_intake_moves ADD COLUMN origin TEXT DEFAULT 'documents'")

    def notifications(self, since):
        since = float(since)
        with self.store.lock:
            return [dict(row) for row in self.store.db.execute(
                """SELECT id,name,path FROM documents_intake_moves
                   WHERE at>=? AND undone=0 ORDER BY at,id""", (since,))]

    def undo(self, move_id):
        store = self.store
        with store.scan_lock, store.lock, store.db:
            record = store.db.execute("SELECT * FROM documents_intake_moves WHERE id=?", (move_id,)).fetchone()
            if not record or record['undone'] or Path(record['vault']) != store.vault:
                raise ValueError('这次移动已撤销，或工作区已切换')
            current = store.safe_path(record['path'])
            root=store.vault if record['origin']=='vault' else self.root
            original = root / record['name']
            if not root.is_dir() or is_link(root) or os.path.lexists(original):
                raise ValueError('文档目录不可用，或已有同名文件')
            if not current.is_file():
                raise ValueError('归档后的文件已移动或删除')
            version = file_version(current)
            if self.digest(current) != record['checksum']:
                raise ValueError('归档后的文件已有修改')
            move_file(current, original, version, self.digest, record['checksum'])
            store.db.execute("UPDATE documents_intake_moves SET undone=1 WHERE id=?", (move_id,))
            store.event('撤销文档归档', record['path'], record['name'])
        return {'ok': True}

    def scan(self):
        vault = self.store.vault
        if self.vault_root:
            self.root=vault
        catalog=workspace_catalog(vault)
        signature=(vault,[(n,w.keywords,w.auto_route,w.error) for n,w in catalog.items()])
        if signature!=self.signature:
            self.completed.clear()
            self.signature=signature
        if not catalog or (not self.vault_root and self.root.is_relative_to(vault)) or not self.root.is_dir() or not vault.is_dir():
            self.seen.clear()
            self.completed.clear()
            self.retry.clear()
            return
        supported=DOCUMENTS | SLIDES | IMAGE_FORMATS | VIDEO_FORMATS
        if self.vault_root:
            supported=supported|{'.zip','.json','.yaml','.yml','.html','.tex','.py','.log'}
        seen = {}
        for path in self.root.iterdir():
            if (self.store.stop.is_set() or ignored_file(path.name) or is_link(path) or not path.is_file()
                    or path.suffix.lower() not in supported):
                continue
            try:
                seen[path] = file_version(path)
            except OSError:
                continue
        completed = {path: value for path, value in self.completed.items() if seen.get(path) == value}
        self.retry = {path: value for path, value in self.retry.items() if seen.get(path) == value[0]}
        for path, version in seen.items():
            if self.store.stop.is_set():
                break
            retry_at = self.retry.get(path, (None, 0))[1]
            if self.seen.get(path) != version or path in completed or time.monotonic() < retry_at:
                continue
            try:
                if self.route(path, version, vault,catalog):
                    completed[path] = version
            except (OSError, ValueError) as error:
                with self.store.lock, self.store.db:
                    self.store.event('文档归档待重试', path.name, str(error))
                self.retry[path] = (version, time.monotonic() + 60)
        self.seen = seen
        self.completed = completed

    def route(self, path, version, vault,catalog):
        checksum = self.digest(path)
        with self.store.lock:
            restored = self.store.db.execute(
                "SELECT 1 FROM documents_intake_moves WHERE name=? AND checksum=? AND undone=1 AND origin=? AND vault=?",
                (path.name, checksum,"vault" if self.vault_root else "documents",str(vault))).fetchone()
        if restored:
            return True
        with self.store.lock:
            cached=self.store.db.execute("SELECT text,parse_state FROM files WHERE hash=? AND deleted=0 ORDER BY length(text) DESC LIMIT 1",(checksum,)).fetchone()
        if self.vault_root and cached and cached['parse_state'] in ('pending','reading'):
            return False
        if cached and cached['text']:
            text=cached['text']
        elif path.suffix.lower() in SLIDES and not any(f.custom for f in catalog.values()):
            text=''
        else:
            text,_=self.extract(path)
        folder = match_folder(path,text,catalog)
        if not folder and self.vault_root and text and any(w.custom and w.auto_route for w in catalog.values()):
            with self.store.lock:
                row=self.store.db.execute("""SELECT f.state,u.metadata FROM files f
                    LEFT JOIN file_understanding u ON f.hash=u.hash
                    WHERE f.deleted=0 AND f.hash=? LIMIT 1""",(checksum,)).fetchone()
                if (row and row['state']=='pending' and not row['metadata']
                        and self.store.get('ai_enabled')):
                    return False
            if row and row['metadata']:
                clues=routing_text(text,json.loads(row['metadata']))
                if clues:
                    candidate=match_folder(path,clues+'\n'+text,catalog)
                    if candidate and catalog[candidate].custom and not destination(path,text):
                        folder=candidate
                        text=clues+'\n'+text
        if not folder:
            with self.store.lock, self.store.db:
                self.store.event('根目录待归档' if self.vault_root else '文档待归档', path.name, '用途不够明确，文件留在原处。')
            return True
        with self.store.scan_lock:
            if self.store.stop.is_set() or (not self.vault_root and not self.store.get('documents_intake')) or self.store.vault != vault:
                return False
            workspace = vault / folder
            if is_link(workspace):
                raise ValueError('工作区是目录联接或符号链接')
            if not workspace.is_dir() or match_folder(path,text,workspace_catalog(vault))!=folder:
                return False
            if self.digest(path) != checksum:
                return False
            for number in range(1, 1001):
                name = path.name if number == 1 else f'{path.stem[:220]} ({number}){path.suffix}'
                if os.path.lexists(workspace / name):
                    continue
                target = self.store.safe_path(folder + '/' + name)
                try:
                    move_file(path, target, version, self.digest, checksum)
                except FileExistsError:
                    continue
                with self.store.lock, self.store.db:
                    rel = folder + '/' + name
                    self.store.db.execute("INSERT INTO documents_intake_moves VALUES(?,?,?,?,?,?,0,?)",
                                          (uuid.uuid4().hex, time.time(), path.name, rel, checksum, str(vault),"vault" if self.vault_root else "documents"))
                    self.store.event('根目录自动归档' if self.vault_root else '文档自动归档', rel, path.name)
                return True
        raise ValueError('同名文件过多')

