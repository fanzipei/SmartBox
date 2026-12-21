import io
import json
import tempfile
import unittest
from unittest.mock import patch

from smartbox.core import Store


class AIRoutingTests(unittest.TestCase):
    def test_myllm_handles_short_text_and_preserves_existing_provider(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(directory.name)
        self.addCleanup(store.db.close)
        store.save_settings({'myllm_enabled': True,'model':'primary','myllm_model':'small', 'myllm_base_url':'https://small.invalid/v1', 'myllm_api_key': 'test-myllm',
                             'api_key': 'test-existing', 'base_url': 'https://example.invalid/v1'})
        cases = [
            ('短文本', 'small.invalid', 'test-myllm', 120, 512),
            ('长' * 4000, 'example.invalid', 'test-existing', 90, 4096),
            ([{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,eA=='}}],
             'example.invalid', 'test-existing', 90, 4096),
        ]
        for content, host, key, timeout, tokens in cases:
            with self.subTest(host=host, tokens=tokens), patch.dict('os.environ', {'MYLLM_API_KEY': ''}), patch(
                'smartbox.core.urllib.request.urlopen',
                return_value=io.BytesIO(b'{"choices":[{"message":{"content":"OK"}}]}'),
            ) as send:
                self.assertEqual(store.ai([{'role':'user','content':content}]), 'OK')
                request = send.call_args.args[0]
                payload = json.loads(request.data)
                self.assertEqual(request.host, host)
                self.assertEqual(request.get_header('Authorization'), 'Bearer '+key)
                self.assertEqual(send.call_args.kwargs['timeout'], timeout)
                self.assertEqual(payload['max_tokens'], tokens)
                if host == 'small.invalid':
                    self.assertEqual(payload['model'],'small')
        self.assertNotIn('myllm_api_key', store.settings())
