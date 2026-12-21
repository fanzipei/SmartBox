import hashlib
import tempfile
import unittest

from smartbox.core import Store


class ProcessingRetryTests(unittest.TestCase):
    def test_retry_is_scoped_to_source_content_and_respects_material_choices(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            try:
                self.exercise_retry(store)
            finally:
                store.db.close()

    def exercise_retry(self, store):
        source_bytes = b'%PDF-invalid fixture'
        source = store.upload('source.pdf', source_bytes)
        duplicate = store.upload('duplicate.pdf', source_bytes)
        unrelated = store.upload('other.pdf', b'%PDF-other fixture')
        specs = [
            (source, 'source-image'),
            (unrelated, 'unrelated-image'),
            (source, 'excluded-image'),
        ]
        hashes = {}
        with store.lock, store.db:
            store.db.execute("""
                UPDATE files SET parse_state='error', error='读取失败示例',
                                 asset_state='partial', asset_error='提取超时示例'
            """)
            for file, name in specs:
                material_hash = hashlib.sha256(name.encode()).hexdigest()
                material_id = 'asset:' + material_hash
                hashes[name] = material_hash
                store.db.execute("""
                    INSERT INTO materials(id,hash,asset_kind,name,ai_state,error)
                    VALUES (?,?,'image',?,'error','图像处理超时')
                """, (material_id, material_hash, name))
                store.db.execute("""
                    INSERT INTO material_refs(file_id,material_id,locator,source_hash)
                    VALUES (?,?,'第1页',?)
                """, (file['id'], material_id, file['hash']))
            store.db.execute("INSERT INTO material_choices VALUES (?,'exclude',0)", (hashes['excluded-image'],))

        report = {file['id']: file for file in store.processing_details()['files']}
        self.assertEqual(len(report), 2)
        self.assertTrue(report[source['id']]['retryable'])
        self.assertEqual(report[source['id']]['stages']['read']['reason'], '读取失败示例')
        self.assertIn('1 项失败', report[source['id']]['stages']['review']['reason'])

        self.assertEqual(store.retry_file_processing(duplicate['id']), {'queued': ['read', 'extract', 'review']})
        for file in (source, duplicate):
            updated = store.file(file['id'])
            self.assertEqual(updated['parse_state'], 'pending')
            self.assertEqual(updated['asset_state'], 'pending')
        self.assertEqual(store.file(unrelated['id'])['parse_state'], 'error')
        material_states = dict(store.db.execute('SELECT hash,ai_state FROM materials'))
        self.assertEqual(material_states[hashes['source-image']], 'pending')
        self.assertEqual(material_states[hashes['unrelated-image']], 'error')
        self.assertEqual(material_states[hashes['excluded-image']], 'error')
        self.assertEqual(store.retry_file_processing(source['id']), {'queued': []})
        self.assertEqual((store.vault / 'source.pdf').read_bytes(), source_bytes)
