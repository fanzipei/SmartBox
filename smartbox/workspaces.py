"""Configuration owned by individual folders in the vault."""
import json
from dataclasses import dataclass, field
from pathlib import Path


MATERIAL_TYPES = frozenset({'image', 'table', 'video', 'audio'})


def is_link(path):
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def workspace_name(path):
    name, sep, _ = path.partition('/')
    return name if sep else ''


def reserved_path(path):
    parts = [part.rstrip(' .').casefold() for part in path.split('/')]
    return 'readme' in parts or parts[0] == '文献'


def ignored_file(name):
    name = name.rstrip(' .').casefold()
    return (name in {'desktop.ini', 'thumbs.db', 'ehthumbs.db', '.ds_store'}
            or name.startswith(('~$', '._')) or name.endswith(('.tmp', '.part', '.crdownload', '.download')))


@dataclass
class Workspace:
    name: str = ''
    readme: str = ''
    search: str = ''
    ask: str = ''
    tags: str = ''
    description: str = ''
    error: str = ''
    material_types: frozenset = MATERIAL_TYPES
    material_sources: frozenset | None = None
    search_aliases: dict = field(default_factory=dict)
    answer_materials: bool = True
    answer_source_limit: int = 12
    keywords: list = field(default_factory=list)
    auto_route: bool = True
    custom: bool = False

    def accepts(self, path, kind):
        return not self.error and kind in self.material_types and (self.material_sources is None
                                                or Path(path).suffix.lower() in self.material_sources)

    def expand(self, query):
        normalized = query.casefold()
        return [alias for trigger, aliases in self.search_aliases.items() if trigger in normalized for alias in aliases]

    def public(self, details=False):
        summary = {'name': self.name, 'description': self.description, 'error': self.error,
                   'keywords':self.keywords,'auto':self.auto_route,'custom':self.custom,'configured': bool(self.readme or self.description or self.search or self.ask or self.tags)}
        if details:
            summary.update(readme=self.readme, search=self.search, ask=self.ask, tags=self.tags)
        return summary


def config_text(path, limit=12000):
    if is_link(path):
        raise ValueError(f'{path.name} 必须是本地常规文件')
    if not path.is_file():
        return ''
    with path.open('rb') as stream:
        data = stream.read(limit+1)
    if len(data) > limit:
        raise ValueError(f'{path.name} 超过配置大小上限')
    return data.decode('utf-8-sig')


def read_workspace(folder):
    result = Workspace(name=folder.name)
    try:
        config = next((p for p in folder.iterdir() if p.name.casefold()=='readme' and p.is_dir()), None)
        if config is None:
            return result
        if is_link(config):
            raise ValueError('README 必须是本地文件夹')
        result.readme = config_text(config/'readme.md')
        result.search = config_text(config/'search.md', 4000)
        result.ask = config_text(config/'ask.md', 4000)
        result.tags = config_text(config/'tags.md', 4000)
        data = json.loads(config_text(config/'config.json') or '{}')
        if not isinstance(data, dict):
            raise ValueError('config.json 必须是 JSON 对象')
        description = data.get('description', '')
        material_types = data.get('material_types', sorted(MATERIAL_TYPES))
        material_sources = data.get('material_sources')
        answer_materials = data.get('answer_materials', True)
        answer_source_limit = data.get('answer_source_limit', 12)
        aliases = data.get('search_aliases', {})
        if not isinstance(description, str):
            raise ValueError('description 必须是文字')
        if (not isinstance(material_types, list) or not all(isinstance(kind, str) and kind in MATERIAL_TYPES for kind in material_types)):
            raise ValueError('material_types 仅支持 image、table、video、audio')
        if material_sources is not None and (not isinstance(material_sources,list) or
                not all(isinstance(ext,str) and ext.startswith('.') and ext[1:].isalnum() for ext in material_sources)):
            raise ValueError('material_sources 必须是扩展名列表，例如 .pdf')
        if type(answer_materials) is not bool or type(answer_source_limit) is not int or not 1<=answer_source_limit<=12:
            raise ValueError('answer_materials 必须是布尔值，answer_source_limit 必须为 1–12')
        if not isinstance(aliases,dict) or len(aliases)>30 or any(
                not key.strip() or len(key)>80 or not isinstance(values,list) or len(values)>8
                or not all(isinstance(value,str) and 0<len(value.strip())<=80 for value in values)
                for key,values in aliases.items()):
            raise ValueError('search_aliases 必须是词语到同义词列表的映射')
        result.description = description[:200]
        result.custom='folder_keywords' in data
        result.auto_route=data.get('auto_route',True) is True
        result.keywords=data.get('folder_keywords',folder_terms(folder.name,description))
        if not isinstance(result.keywords,list) or any(not isinstance(x,str) for x in result.keywords):
            raise ValueError('归档关键词格式不正确')
        if result.custom:
            hint='目录用途：'+result.description+'，关键词：'+'、'.join(result.keywords)
            result.search=hint+'\n'+result.search
            result.ask=hint+'\n'+result.ask
            result.tags=hint+'\n'+result.tags
        result.material_types = frozenset(material_types)
        result.material_sources = None if material_sources is None else frozenset(ext.lower() for ext in material_sources)
        result.search_aliases = {key.strip().casefold(): [v.strip().casefold() for v in values] for key,values in aliases.items()}
        result.answer_materials = answer_materials
        result.answer_source_limit = answer_source_limit
    except (OSError, ValueError) as e:
        result.error = str(e)[:220]
        result.search = ''
        result.ask = ''
        result.tags = ''
    return result


def workspace_catalog(root):
    if not root.is_dir():
        return {}
    return {p.name: read_workspace(p) for p in sorted(root.iterdir(), key=lambda p:p.name.casefold())
            if not reserved_path(p.name) and not p.name.startswith('.') and not is_link(p) and p.is_dir()}


def selected_workspace(catalog, name):
    if name == '':
        return Workspace()
    if not isinstance(name,str) or name not in catalog:
        raise ValueError('工作区不存在，请重新选择')
    return catalog[name]

def folder_terms(name,description):
    import re
    # Keep domain phrases intact. Short generic verbs must not route a document.
    text=re.sub(r'用于|用来|关于|主要|有关|相关|整理|归档|收集|保存|存放|管理|存储|包含|包括|比如|例如|以及|各种|所有|我的|这里|这个|文件夹|文件|资料|材料|等|的|和|与|或|及',' ',description)
    words=[name,*re.findall(r'[a-zA-Z0-9+#.-]+|[\u4e00-\u9fff]{2,}',text)]
    words.extend(w for w in ('报销','发票','合同','协议','账单','差旅','机票','行程单','住宿','预算','凭证','专利','证书','论文','课件','讲义','申报','采购','收据','简历','会议纪要','照片','教案','作业') if w in text)
    return list(dict.fromkeys(w.casefold() for w in words if 2<=len(w)<=48 and w not in ('其他','分类','文档','报告','项目','工作','个人','综合','日常','有关')))[:30]


def configure_workspace(store,obj):
    import re,os,tempfile
    name=str(obj.get('name','')).strip()
    description=str(obj.get('description','')).strip()
    if (not name or len(name)>80 or name.startswith('.') or name.endswith('.') or reserved_path(name)
            or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or ignored_file(name)
            or re.match(r'^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)',name,re.I)):
        raise ValueError('请使用有效的单层目录名，避开 README、文献和系统保留名称')
    if len(description)>200:
        raise ValueError('目录描述最多 200 字')
    action=obj.get('action')
    if action=='suggest':
        return {'keywords':folder_terms(name,description)}
    terms=obj.get('keywords',folder_terms(name,description))
    if not isinstance(terms,list) or len(terms)>40 or any(not isinstance(x,str) or not 2<=len(x.strip())<=48 for x in terms):
        raise ValueError('最多 40 个关键词，每个 2–48 字')
    terms=list(dict.fromkeys(x.strip().casefold() for x in terms))
    with store.scan_lock,store.lock,store.db:
        target=store.vault/name
        if is_link(target):
            raise ValueError('不支持目录联接')
        if action=='create':
            if target.exists():
                raise ValueError('目录已经存在')
            target.mkdir()
        elif action=='edit':
            if name not in workspace_catalog(store.vault):
                raise ValueError('目录不存在')
        else:
            raise ValueError('未知目录操作')
        config=target/'README'
        if is_link(config):
            raise ValueError('README 必须是常规目录')
        config.mkdir(exist_ok=True)
        settings=config/'config.json'
        data=json.loads(config_text(settings) or '{}')
        if not isinstance(data,dict):
            raise ValueError('请先检查原有 config.json')
        previous=data.get('description','')
        data.update(description=description,folder_keywords=terms,auto_route=obj.get('auto',True) is True)
        encoded=json.dumps(data,ensure_ascii=False,indent=2)
        if len(encoded.encode())>12000:
            raise ValueError('目录配置过大')
        with tempfile.NamedTemporaryFile('w',dir=config,encoding='utf8',delete=False) as tmp:
            tmp.write(encoded)
        os.replace(tmp.name,settings)
        if action=='edit':
            note=config/'readme.md'
            generated=f'# {name}\n\n{previous}\n\n目录用途与归档关键词可在 SmartBox 目录管理中修改。'
            if note.is_file() and not is_link(note) and note.stat().st_size<=2000 and note.read_text(encoding='utf8',errors='replace')==generated:
                note.write_text(f'# {name}\n\n{description}\n\n目录用途与归档关键词可在 SmartBox 目录管理中修改。',encoding='utf8')
        if action=='create':
            for file,body in [('readme.md',f'# {name}\n\n{description}\n\n目录用途与归档关键词可在 SmartBox 目录管理中修改。'),
                              ('search.md','结合目录用途与归档关键词检索，优先采用有正文证据的文件。'),
                              ('ask.md','仅依据当前目录内有证据的内容回答，注明来源。'),
                              ('tags.md','结合目录用途归类，优先复用已有标签。')]:
                with (config/file).open('x',encoding='utf8') as stream:
                    stream.write(body)
        store.event('新建目录' if action=='create' else '更新目录',name,description)
        return read_workspace(target).public()
