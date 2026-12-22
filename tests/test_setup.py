import tempfile
import unittest
import threading
import io
import json
from http.client import HTTPConnection
from unittest.mock import patch
from pathlib import Path
from smartbox import core,connections
from smartbox.server import make_handler
from smartbox.native_http import DesktopHTTP


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.vault=self.root/'SmartBox'
        self.store=core.Store(self.root/'db', self.vault, file_library_only=True,desktop_setup=True)
        self.addCleanup(self.store.db.close)
        self.config={'model':'big','base_url':'https://example.invalid/v1','api_key':'dummy',
                     'vault':str(self.vault),'ai_enabled':True}

    def test_first_and_unavailable(self):
        s=self.store
        self.assertEqual(connections.setup(s),'first')
        self.assertFalse(self.vault.exists())
        with self.assertRaises(ValueError):
            s.save_settings({'vault':str(self.vault)})
        s.save_settings({'vault':str(self.vault)},vault_only=True)
        self.assertEqual(connections.setup(s),'provider')
        s.save_settings(self.config)
        s.upload('test.txt',b'hello')
        self.vault.rename(self.root/'disconnected')
        s.db.close()
        s=core.Store(self.root/'db',self.vault,file_library_only=True,desktop_setup=True)
        self.addCleanup(s.db.close)
        s.scan()
        self.assertEqual(connections.setup(s),'unavailable')
        self.assertFalse(self.vault.exists())
        self.assertEqual(len(s.rows()),1)
        other=self.root/'other'
        with self.assertRaises(ValueError):
            s.save_settings({'vault':str(other)})
        s.save_settings({'vault':str(other),'confirm_switch':True})
        self.assertFalse(s.rows())
        (self.root/'disconnected').rename(self.vault)
        s.save_settings({'vault':str(self.vault),'confirm_switch':True})
        self.assertEqual(s.rows()[0]['path'],'test.txt')

    def test_draft_does_not_replace_saved_model_or_borrow_credentials(self):
        s = self.store
        s.save_settings({**self.config, 'myllm_enabled':True, 'myllm_model':'mini',
                         'myllm_base_url':'https://old.invalid/v1', 'myllm_api_key':'small-test'})
        saved = s.settings()
        draft = dict(base_url='https://new.invalid/v1', model='mini')
        with patch.object(s, '_chat',return_value='private mock reply') as send:
            with self.assertRaises(ValueError):
                s.test_provider(True, draft)
            with self.assertRaises(ValueError):
                s.save_settings({'myllm_base_url':draft['base_url']})
            send.assert_not_called()
            for values, key in [({'key_action':'reuse'},'small-test'), ({'api_key':'changed'},'changed')]:
                result = s.test_provider(True, {**draft, **values})
                self.assertEqual(send.call_args.args[:3], (draft['base_url'],'mini',key))
                self.assertEqual(result, {**draft, 'answer':'连接成功'})
            s.test_provider(False, dict(base_url=s.get('base_url')+'/',model='large'))
            self.assertEqual(send.call_args.args[2], 'dummy')
            self.assertEqual(saved, s.settings())
            self.assertEqual(s.get('myllm_api_key'),'small-test')
            s.save_settings({'myllm_base_url':draft['base_url'], 'myllm_key_action':'reuse'})
            s.ai([{'role':'user','content':'test'}])
            self.assertEqual(send.call_args.args[:3],(draft['base_url'],'mini','small-test'))

    def test_draft_optional_small_model_and_loopback(self):
        s = self.store
        s.save_settings(self.config)
        local = dict(base_url='http://127.0.0.1:9100/v1',model='local')
        with patch.object(s, '_chat') as send:
            s.test_provider(True, local)
            self.assertEqual(send.call_args.args[:3], (local['base_url'],'local',''))
            self.assertFalse(s.get('myllm_enabled'))
            s.test_provider(False, {**local,'key_action':'clear'})
            self.assertEqual(send.call_args.args[2],'')
            self.assertEqual(s.get('api_key'),'dummy')
            with self.assertRaises(ValueError):
                s.test_provider(False, dict(base_url='https://other.invalid',model='large',key_action='clear'))
            s.save_settings({**local,'key_action':'clear'})
            self.assertEqual(s.get('api_key'),'')

    def test_primary_only_and_optional_vision(self):
        s=self.store
        s.save_settings(self.config)
        for opts,visual,model in [
            ({},False,'big'),({},True,'big'),
            ({'myllm_base_url':'http://127.0.0.1:9000/v1','myllm_model':'small','myllm_enabled':True},False,'small'),
            ({},True,'big'),({'myllm_visual_model':'vision'},True,'vision'),
            ({'myllm_enabled':False},False,'big')]:
            s.save_settings(opts)
            with patch('urllib.request.urlopen',return_value=io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')) as send:
                s.ai([{'role':'user','content':'abc'}],understanding=True,visual=visual)
                req=send.call_args.args[0]
                self.assertEqual(json.loads(req.data)['model'],model)
                if model!='big':
                    self.assertIsNone(req.get_header('Authorization'))
        with self.assertRaises(ValueError):
            s.save_settings({'base_url':'https://new.invalid/v1'})
        self.assertNotIn('api_key',s.settings())

    @unittest.skipUnless(core.engine,'Native only')
    def test_native_http(self):
        s=self.store
        server=DesktopHTTP(core.engine,make_handler(s,desktop_key='testing'),'testing')
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,5)
        self.addCleanup(server.shutdown)
        def call(route,payload=None,auth='testing',status=200,**headers):
            c=HTTPConnection(*server.server_address,timeout=5)
            try:
                c.request('GET' if payload is None else 'POST',route,
                          json.dumps(payload) if payload is not None else None,
                          {'Authorization':'Bearer '+auth,**headers})
                r=c.getresponse()
                data=r.read()
                self.assertEqual(r.status,status,(route,data[:120]))
                return data
            finally:
                c.close()
        self.assertIn(b'connections.js',call('/'))
        call('/api/bootstrap',auth='',status=403)
        call('/api/state',auth='wrong',status=401)
        call('/api/state',Origin='http://example.invalid',status=403)
        self.assertEqual(json.loads(call('/api/state'))['setup'],'first')
        call('/api/settings',self.config)
        item=json.loads(call('/api/files/import',{'path':'sample.txt','data':'YQ=='}))['file']
        self.assertTrue(json.loads(call('/api/open',{'id':item['id']}))['path'].endswith('sample.txt'))
        self.assertEqual(len(json.loads(call('/api/state'))['files']),1)
        self.assertTrue(call('/api/export',{'ids':[item['id']]}).startswith(b'PK'))
        call('/api/files/import',{'path':'sample.txt','data':'Yg=='},status=409)
        self.assertEqual((self.vault/'sample.txt').read_bytes(),b'a')
