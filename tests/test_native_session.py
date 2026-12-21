import unittest
import threading
import tempfile
import json
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from smartbox.core import Store
from smartbox.server import make_handler


class NativeSession(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name, file_library_only=True)
        self.addCleanup(self.store.db.close)
        self.store.scan()
        server = ThreadingHTTPServer(('127.0.0.1', 0),
                                     make_handler(self.store, desktop_key='temporary-key'))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = server.server_address

    def request(self, route, key='', body=None):
        conn = HTTPConnection(*self.address, timeout=3)
        try:
            conn.request('GET' if body is None else 'POST', '/api/'+route,
                         None if body is None else json.dumps(body),
                         {'Authorization':'Bearer '+key})
            result = conn.getresponse()
            return result.status, json.loads(result.read())
        finally:
            conn.close()

    def test_ephemeral_key(self):
        self.assertEqual(self.request('bootstrap')[0],403)
        self.assertEqual(self.request('state',self.store.get('token'))[0],401)
        self.assertEqual(self.request('state','temporary-key')[0],200)

    def test_change_delays_sleep_and_watch_can_be_revoked(self):
        status, data = self.request('runtime','temporary-key',
                                    {'watch':True, 'scan':True, 'sleep':True})
        self.assertEqual(status,200)
        self.assertFalse(data['sleep'])
        self.assertGreater(self.store.watch_expires, self.store.rescan_until)
        self.request('runtime','temporary-key',{'watch':False})
        self.assertEqual(self.store.watch_expires,0)

    def test_quiet_watch_and_lost_heartbeat(self):
        store = self.store
        store.watch_expires = 65
        ticks = iter([0,2,4,60,62,66,68])
        times = []
        def read_time():
            times.append(next(ticks))
            return times[-1]
        scans = []
        with patch('smartbox.core.time.monotonic',side_effect=read_time), \
             patch.object(store,'scan',side_effect=lambda: scans.append(times[-1])), \
             patch.object(store.stop,'wait',side_effect=lambda _: store.stop.set() if len(times)==7 else None):
            store.run()
        self.assertEqual(scans,[0,60,66,68])

    def test_no_sleep_during_work(self):
        self.assertEqual(self.request('runtime','wrong',{'sleep':True})[0],401)
        for key in ['ai_running','reading','workflow_active']:
            setattr(self.store,key,True)
            self.assertFalse(self.request('runtime','temporary-key',{'sleep':True})[1]['sleep'])
            setattr(self.store,key,False)
        self.assertFalse(self.store.stop.is_set())
        self.assertTrue(self.request('runtime','temporary-key',{'sleep':True})[1]['sleep'])
        self.assertTrue(self.store.stop.is_set())

