import argparse
import base64
import hmac
import json
import mimetypes
import os
import shutil
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import connections
from .core import engine, Conflict, MAX_FILE, Store, bounded_extract, digest, extract
from .documents_intake import DocumentsIntake
from .file_thumbnails import SLIDE_FORMATS, file_preview
from .workspaces import configure_workspace, selected_workspace, workspace_catalog

WEB = Path(__file__).resolve().parent.parent / 'web'


def public(row):
    return {k: v for k, v in row.items() if k not in ('text', 'source_spans')}


def make_handler(store, intake=None, desktop_key=None):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'SmartBox/0.1'

        def log_message(self, *args):
            pass

        def json_response(self, data, status=200):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            return hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + (desktop_key or store.get('token')))

        def local(self):
            host = self.headers.get('Host', '').split(':')[0]
            return self.client_address[0] in ('127.0.0.1', '::1') and host in ('127.0.0.1', 'localhost')

        def origin_valid(self):
            origin = self.headers.get('Origin')
            return not origin or origin == 'http://' + self.headers.get('Host', '')

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            if url.path == '/api/bootstrap':
                if desktop_key:
                    if not self.authorized() or not self.local() or not self.origin_valid():
                        return self.json_response({'error':'需要桌面会话'},403)
                    return self.json_response({'token':desktop_key})
                if not self.local() or not self.origin_valid():
                    return self.json_response({'error': '只能连接本机 SmartBox'}, 403)
                return self.json_response({'token': store.get('token')})
            if url.path == '/health':
                return self.json_response({'ok': True, 'app': 'SmartBox'})
            if url.path.startswith('/api/'):
                if not self.local() or not self.authorized() or not self.origin_valid():
                    return self.json_response({'error': '本机连接未授权'}, 401)
                try:
                    if url.path == '/api/intake/notifications' and intake:
                        since = urllib.parse.parse_qs(url.query).get('since', ['0'])[0]
                        return self.json_response(intake.notifications(since))
                    if url.path in {'/api/files/thumbnail', '/api/files/thumbnail-source'}:
                        query = urllib.parse.parse_qs(url.query)
                        fid = query.get('id',[''])[0]
                        row = store.file(fid)
                        if row['deleted'] or (query.get('v') and query['v'][0] != row['hash']):
                            return self.json_response({'error': '预览已过期'},404)
                        if url.path.endswith('-source'):
                            if Path(row['path']).suffix.lower() not in SLIDE_FORMATS:
                                return self.json_response({'error': '没有可用的课件预览'},404)
                            return self.json_response({'path': str(store.safe_path(row['path']))})
                        thumbnail = file_preview(store,fid)
                        if not thumbnail:
                            return self.json_response({'error': '没有可用的缩略图'},404)
                        self.send_response(200)
                        self.send_header('Content-Type','image/jpeg')
                        self.send_header('Content-Length',str(len(thumbnail)))
                        self.send_header('Cache-Control','private, max-age=300' if query.get('v') else 'no-store')
                        self.send_header('X-Content-Type-Options','nosniff')
                        self.end_headers()
                        self.wfile.write(thumbnail)
                        return
                    if url.path == '/api/state':
                        issue=connections.setup(store)
                        if issue:
                            return self.json_response({'setup':issue,'vault':store.get('vault')})
                        workspace = urllib.parse.parse_qs(url.query).get('workspace',[''])[0]
                        workspaces = workspace_catalog(store.vault)
                        current = selected_workspace(workspaces, workspace if workspace in workspaces else '')
                        scope = {'workspace':current.name} if current.name else {}
                        with store.lock:
                            assets = [] if store.file_library_only else store.material_library(include_text=False,**scope)
                            filtered = [] if store.file_library_only else store.material_library(include_text=False,filtered=True,**scope)
                            docs = store.documents(**scope)
                            snapshot = {'files':docs, 'assets':assets, 'filtered_assets':filtered,
                                        'workspace':current.name, 'search_history':store.recent_file_searches(current.name), 'workspaces':[item.public() for item in workspaces.values()],
                                        **store.catalog(docs=docs,assets=assets+filtered,**scope),
                                        'events':store.recent_events(**scope), 'feedback':store.recent_feedback(**scope), 'last_scan':store.last_scan,
                                        'scan_error':store.scan_error, 'processing':store.processing()}
                        return self.json_response(snapshot)
                    if url.path == '/api/workspace':
                        if not self.local():
                            return self.json_response({'error':'工作区配置只能在电脑上查看'},403)
                        name = urllib.parse.parse_qs(url.query).get('workspace',[''])[0]
                        current = selected_workspace(workspace_catalog(store.vault), name)
                        return self.json_response({**current.public(details=True), 'directory':str(store.vault/current.name)})
                    if url.path == '/api/graph':
                        return self.json_response(store.graph())
                    if url.path == '/api/processing':
                        name = urllib.parse.parse_qs(url.query).get('workspace',[''])[0]
                        selected = selected_workspace(workspace_catalog(store.vault),name) if name else None
                        return self.json_response(store.processing_details(selected.name) if selected else store.processing_details())
                    if store.file_library_only and url.path.startswith('/api/material/'):
                        return self.json_response({'error': '素材库已移除'}, 404)
                    if url.path == '/api/material/thumbnail':
                        mid = urllib.parse.parse_qs(url.query).get('id',[''])[0]
                        thumbnail = store.material_thumbnail(mid)
                        if thumbnail is None:
                            return self.json_response({'error': '没有可用的缩略图'}, 404)
                        self.send_response(200)
                        self.send_header('Content-Type', 'image/jpeg')
                        self.send_header('Content-Length', str(len(thumbnail)))
                        self.send_header('Cache-Control', 'no-store')
                        self.send_header('X-Content-Type-Options', 'nosniff')
                        self.end_headers()
                        self.wfile.write(thumbnail)
                        return
                    if url.path in ('/api/material/file','/api/material/info'):
                        mid = urllib.parse.parse_qs(url.query).get('id',[''])[0]
                        row = store.material_record(mid)
                        if url.path.endswith('/info'):
                            return self.json_response({'text':row['text'],'summary':row['summary']})
                        path = store.material_cache_path(row['cache_name'])
                        self.send_response(200)
                        self.send_header('Content-Type',row['mime'])
                        self.send_header('Content-Length',str(path.stat().st_size))
                        self.send_header('Content-Disposition','inline')
                        self.send_header('Content-Security-Policy',"default-src 'none'")
                        self.send_header('X-Content-Type-Options','nosniff')
                        self.send_header('Cache-Control','no-store')
                        self.end_headers()
                        with path.open('rb') as source:
                            shutil.copyfileobj(source,self.wfile,1024*1024)
                        return
                    if url.path == '/api/settings':
                        return self.json_response(store.settings())
                    if url.path == '/api/files/download':
                        fid = urllib.parse.parse_qs(url.query).get('id', [''])[0]
                        with store.scan_lock, store.lock:
                            row = store.file(fid)
                            if row['deleted']:
                                return self.json_response({'error': '文件已删除'}, 404)
                            path = store.safe_path(row['path'])
                            if path.stat().st_size > MAX_FILE:
                                raise ValueError('下载文件大小上限为 40 MB')
                            raw = path.read_bytes()
                            import hashlib
                            if hashlib.sha256(raw).hexdigest() != row['hash']:
                                raise Conflict('文件正在变化，请稍后下载')
                        return self.json_response({'file': public(row), 'data': base64.b64encode(raw).decode()})
                    return self.json_response({'error': '接口不存在'}, 404)
                except Conflict as e:
                    return self.json_response({'error': str(e)}, 409)
                except (ValueError, OSError) as e:
                    return self.json_response({'error': str(e)}, 400)
            name = url.path.lstrip('/') or 'index.html'
            if name not in {'index.html','smartbox.png','directories.js', 'app.js', 'style.css', 'workflows.js', 'workflows.css', 'icon.svg',
                            'materials-ui.js', 'materials-ui.css', 'assistant-ui.js',
                            'processing-ui.js', 'processing-ui.css', 'search-ui.js', 'search-suggestions.js',
                            'file-filters.js', 'file-interactions.js', 'file-previews.js', 'graph-ui.js', 'export-ui.js', 'export-ui.css'}:
                return self.json_response({'error': '页面不存在'}, 404)
            path = WEB / name
            raw = path.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', mimetypes.guess_type(name)[0] or 'application/octet-stream')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            if not self.local() or not self.authorized() or not self.origin_valid():
                return self.json_response({'error': '本机连接未授权'}, 401)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length < 1 or length > MAX_FILE * 4 // 3 + 16384:
                    raise ValueError('请求过大或为空')
                obj = json.loads(self.rfile.read(length))
                if not isinstance(obj, dict):
                    raise ValueError('请求格式错误')
                route = urllib.parse.urlsplit(self.path).path
                if desktop_key and route == '/api/runtime':
                    with store.lock:
                        import time as clock
                        now = clock.monotonic()
                        store.watch_expires = now + 8 if obj.get('watch') else 0
                        if obj.get('scan'):
                            # Repeat after the one-second file stability interval.
                            store.rescan_until = now + 6
                        ai=store.get('ai_enabled')
                        jobs = getattr(store, 'jobs', None)
                        pending=jobs.pending(bool(ai)) if jobs else store.db.execute("""SELECT 1 FROM files WHERE deleted=0 AND
                            (parse_state IN ('pending','reading') OR
                            (? AND state='pending' AND parse_state='ready' AND text!='')) LIMIT 1""",(ai,)).fetchone()
                        busy=bool(pending or store.reading or store.ai_running or store.workflow_active)
                        nap=bool(obj.get('sleep') and not busy and store.last_scan and not store.scan_lock.locked()
                                 and now >= store.rescan_until and not store.scan_error)
                        if jobs:
                            jobs.heartbeat(bool(obj.get('watch')), bool(obj.get('scan')))
                            nap = nap and jobs.retire()
                        if nap:
                            store.stop.set()
                        result=dict(setup=bool(connections.setup(store)),vault=str(store.vault),documents=store.get('documents_intake'),
                                    busy=busy,sleep=nap,moves=intake.notifications(obj.get('since',0)) if intake else [])
                    if nap:
                        threading.Thread(target=self.server.shutdown,daemon=True).start()
                    return self.json_response(result)
                if store.file_library_only and route.startswith('/api/material/'):
                    return self.json_response({'error': '素材库已移除'},404)
                if route == '/api/workspace':
                    return self.json_response(configure_workspace(store,obj))
                if route == '/api/workflows':
                    return self.json_response(store.workflow_command(obj))
                if route == '/api/vault':
                    store.save_settings({'vault':obj['vault'],'confirm_switch':obj.get('confirm_switch')},vault_only=True)
                    return self.json_response({'ok':True,'setup':connections.setup(store)})
                if route == '/api/settings':
                    if not self.local():
                        return self.json_response({'error': '只能在电脑上管理设置'}, 403)
                    store.save_settings(obj)
                    return self.json_response({'ok': True})
                if route == '/api/test-ai':
                    if not self.local():
                        return self.json_response({'error': '只能在电脑上测试接口'}, 403)
                    small=obj.get('small') is True
                    if small and not store.get('myllm_enabled'):
                        raise ValueError('请先保存小模型设置')
                    return self.json_response({'answer':store.ai([{'role':'user','content':'这是 SmartBox API 连通测试。请只回复：连接成功。'}],prefer_configured=not small)})
                if route == '/api/search/history':
                    store.remember_file_search(obj.get('query',''), obj.get('workspace',''))
                    return self.json_response({'ok':True})
                if route == '/api/search':
                    semantic = obj.get('semantic', True)
                    kind = obj.get('kind','file')
                    if type(semantic) is not bool or kind not in ('file', 'material', 'filtered', 'any'):
                        raise ValueError('检索方式无效')
                    rows, mode = store.search(str(obj.get('query', ''))[:1000], semantic=semantic, kind=kind, public_only=True,
                                              hashtag=str(obj.get('hashtag', ''))[:80],
                                              hashtags=obj.get('hashtags'), tag_match=obj.get('tag_match', 'all'),
                                              workspace=obj.get('workspace',''))
                    return self.json_response({'files': [public(r) for r in rows], 'mode': mode})
                if route in ('/api/ask/preview', '/api/ask'):
                    question = str(obj.get('question', ''))[:4000]
                    if not question.strip():
                        raise ValueError('请输入问题或填报字段')
                    hashtag = str(obj.get('hashtag', obj.get('project', '')))[:80]
                    if route.endswith('/preview'):
                        return self.json_response(store.preview_ask(question, hashtag, workspace=obj.get('workspace','')))
                    return self.json_response(store.ask(question, hashtag, source_ids=obj.get('source_ids'),
                                                        selection_token=obj.get('selection_token'), workspace=obj.get('workspace','')))
                if route == '/api/processing/retry':
                    return self.json_response(store.retry_file_processing(obj.get('id')))
                if route == '/api/hashtags/recommend':
                    return self.json_response(store.recommend_tag(obj.get('name'),obj.get('workspace','')))
                if route == '/api/metadata':
                    ids = obj['ids']
                    if not isinstance(ids,list) or not ids or not all(isinstance(i,str) for i in ids):
                        raise ValueError('请选择有效内容')
                    documents,materials = [i for i in ids if not i.startswith('asset:')],[i for i in ids if i.startswith('asset:')]
                    for fid in documents:
                        if store.file(fid)['deleted']:
                            raise ValueError('文件已不可用')
                    for mid in materials:
                        store.material_record(mid)
                    if obj.get('display_name') is not None and len(ids)!=1:
                        raise ValueError('显示名称请逐项修改')
                    options = {k:obj[k] for k in ('hashtags','mode','display_name','note','pinned','importance') if k in obj}
                    if documents:
                        store.edit_documents(documents,**options)
                    if materials:
                        store.edit_materials(materials,**options)
                    return self.json_response({'ok': True})
                if route == '/api/hashtags':
                    name = obj.get('workspace','')
                    scope = {'workspace':selected_workspace(workspace_catalog(store.vault),name).name} if name else {}
                    action = obj.get('action', 'create')
                    if action == 'create':
                        if 'parents' in obj:
                            store.set_parents(obj['name'], obj['parents'], **scope)
                        else:
                            store.create_tag(obj['name'], **scope)
                    elif action == 'delete':
                        store.delete_tag(obj['name'], **scope)
                    elif action == 'rename':
                        store.rename_tag(obj['name'], obj['target'], **scope)
                    elif action == 'parents':
                        store.set_parents(obj['name'], obj['parents'], **scope)
                    else:
                        raise ValueError('hashtag 操作无效')
                    return self.json_response({'ok': True, **store.catalog(**scope)})
                if route == '/api/access':
                    store.record_access(obj['id'])
                    return self.json_response({'ok': True})
                if route == '/api/open':
                    if not self.local():
                        return self.json_response({'error': '仅电脑端可打开本地文件'}, 403)
                    if obj['id'].startswith('asset:'):
                        row = store.material_record(obj['id'])
                        store.record_access(obj['id'])
                        return self.json_response({'path':str(store.material_cache_path(row['cache_name']))})
                    if hasattr(store.db,'native'):
                        import time as clock
                        with store.lock:
                            path=store.db.native.file_access(obj['id'],clock.time(),store.vault)
                        return self.json_response({'path':str(path)})
                    row = store.file(obj['id'])
                    if row['deleted']:
                        raise ValueError('文件已不可用')
                    candidates = [r for r in store.rows(include_text=False) if r['hash'] == row['hash']]
                    path = next((store.safe_path(r['path']) for r in candidates if store.safe_path(r['path']).is_file()), None)
                    if path is None:
                        raise ValueError('文件已不可用，请刷新')
                    store.record_access(obj['id'])
                    return self.json_response({'path': str(path)})
                if route == '/api/export/preview':
                    return self.json_response(store.preview_export(ids=obj.get('ids'), hashtag=obj.get('hashtag'),
                                                                  asset_ids=obj.get('asset_ids')))
                if route == '/api/export':
                    with tempfile.TemporaryDirectory(prefix='smartbox-export-') as folder:
                        archive = Path(folder) / 'SmartBox.zip'
                        count = store.export_zip(archive, ids=obj.get('ids'), hashtag=obj.get('hashtag'),
                                                 asset_ids=obj.get('asset_ids'), plan_token=obj.get('plan_token'))
                        self.send_response(200)
                        self.send_header('Content-Type', 'application/zip')
                        self.send_header('Content-Disposition', 'attachment; filename="SmartBox.zip"')
                        self.send_header('Content-Length', str(archive.stat().st_size))
                        self.send_header('X-SmartBox-File-Count', str(count))
                        self.send_header('Cache-Control', 'no-store')
                        self.end_headers()
                        if hasattr(self.wfile,'file'):
                            self.wfile.file(archive)
                            return
                        with archive.open('rb') as source:
                            shutil.copyfileobj(source, self.wfile, 1024*1024)
                    return
                if route == '/api/feedback':
                    store.feedback(obj['id'], str(obj.get('note', '')), str(obj.get('project', '')))
                    return self.json_response({'ok': True})
                if route == '/api/intake/undo' and intake:
                    return self.json_response(intake.undo(obj.get('id')))
                if route == '/api/files/reprocess':
                    return self.json_response(store.reprocess_files(obj.get('workspace',''), obj.get('preserve_manual',True)))
                if route == '/api/retry':
                    with store.lock:
                        store.db.execute("UPDATE files SET state='pending' WHERE state='error' AND deleted=0")
                        store.db.execute("UPDATE files SET parse_state='pending',error='' WHERE parse_state='error' AND deleted=0")
                        store.db.commit()
                    return self.json_response({'ok': True})
                if route == '/api/material/retry':
                    with store.lock:
                        store.db.execute("UPDATE files SET asset_state='pending',asset_error='' WHERE asset_state IN ('error','partial') AND deleted=0")
                        store.db.execute("UPDATE materials SET ai_state='pending',error='' WHERE ai_state='error'")
                        store.db.commit()
                    return self.json_response({'ok':True})
                if route == '/api/material/choice':
                    undo = store.choose_materials(obj.get('ids'),obj.get('choice'))
                    return self.json_response({'ok':True, 'undo':undo})
                if route == '/api/material/undo':
                    store.undo_material_choices(obj.get('undo'))
                    return self.json_response({'ok':True})
                if route == '/api/scan':
                    store.scan()
                    return self.json_response({'ok': not bool(store.scan_error), 'error': store.scan_error})
                if route == '/api/files/import':
                    data = base64.b64decode(obj['data'], validate=True)
                    return self.json_response({'file': public(store.upload(obj['path'], data))})
                return self.json_response({'error': '接口不存在'}, 404)
            except Conflict as e:
                return self.json_response({'error': str(e)}, 409)
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.json_response({'error': str(e)}, 400)
            except Exception:
                return self.json_response({'error': '内部处理失败，请查看文件状态并重试'}, 500)

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--home', default=os.environ.get('SMARTBOX_HOME', str(Path.home() / '.smartbox')))
    parser.add_argument('--host', choices=['127.0.0.1'], default='127.0.0.1')
    parser.add_argument('--port', default=8765, type=int)
    parser.add_argument('--default-vault')
    parser.add_argument('--documents-root')
    parser.add_argument('--extract-file')
    parser.add_argument('--extract-assets')
    parser.add_argument('--extract-output')
    args = parser.parse_args()
    if args.extract_assets:
        from .material_extract import extract_materials
        if not args.extract_output:
            parser.error('--extract-output is required')
        extract_materials(args.extract_assets,args.extract_output)
        return
    if args.extract_file:
        if not args.extract_output:
            parser.error('--extract-output is required')
        result = extract(Path(args.extract_file))
        content, error = result
        Path(args.extract_output).write_text(json.dumps({'text': content, 'error': error,
                                                        'locations': getattr(result, 'locations', [])}, ensure_ascii=False), encoding='utf8')
        return
    desktop_key=os.environ.pop('SMARTBOX_DESKTOP_KEY',None)
    store = Store(args.home, args.default_vault, file_library_only=True, desktop_setup=bool(desktop_key))
    store.desktop_transport = bool(desktop_key)
    intake = DocumentsIntake(store, args.documents_root, bounded_extract, digest) if args.documents_root else None
    vault_intake=DocumentsIntake(store,store.vault,bounded_extract,digest,vault_root=True)
    handler=make_handler(store,intake or vault_intake,desktop_key)
    if desktop_key and engine:
        from .native_http import DesktopHTTP
        server=DesktopHTTP(engine,handler,desktop_key)
    else:
        server=ThreadingHTTPServer((args.host,args.port),handler)
    if hasattr(store.db, 'native'):
        from .native_tasks import start
        start(store, vault_intake, intake)
    else:
        def watch_root():
            while not store.stop.wait(2):
                try:
                    vault_intake.scan()
                except OSError:
                    continue
        threading.Thread(target=watch_root,daemon=True).start()
        if intake:

            def watch_documents():
                while not store.stop.is_set():
                    if store.get('documents_intake'):
                        try:
                            intake.scan()
                        except OSError:
                            pass
                    else:
                        intake.seen.clear()
                        intake.completed.clear()
                        intake.retry.clear()
                    store.stop.wait(3)

            threading.Thread(target=watch_documents, daemon=True).start()
        threading.Thread(target=store.run, daemon=True).start()
        threading.Thread(target=store.run_reader, daemon=True).start()
        threading.Thread(target=store.run_workflows, daemon=True).start()
        threading.Thread(target=store.run_ai, daemon=True).start()
    print(f'SmartBox ready: http://127.0.0.1:{server.server_address[1]}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        store.stop.set()
        if hasattr(store,'jobs'):
            store.jobs.stop_jobs()
        server.server_close()


if __name__ == '__main__':
    main()
