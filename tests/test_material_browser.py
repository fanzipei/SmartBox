import io
import tempfile
import unittest

from PIL import Image

from smartbox.core import Store
from test_materials import png, embedded_document


class MaterialBrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)
        self.addCleanup(self.store.db.close)
        self.store.upload('red.docx', embedded_document(png('red')))
        self.store.upload('blue.docx', embedded_document(png('blue')))
        while self.store.extract_material_one():
            pass
        assets = self.store.material_library(include_unreviewed=True)
        self.red = next(asset['id'] for asset in assets if asset['sources'][0]['name'] == 'red.docx')
        self.blue = next(asset['id'] for asset in assets if asset['sources'][0]['name'] == 'blue.docx')
        with self.store.db:
            self.store.db.execute("UPDATE materials SET quality_state='rejected' WHERE id=?", (self.red,))
            self.store.db.execute("UPDATE materials SET quality_state='accepted' WHERE id=?", (self.blue,))

    def test_batch_undo_restores_manual_and_automatic_choices(self):
        older = self.store.choose_materials([self.blue], 'exclude')
        latest = self.store.choose_materials([self.red, self.blue], 'keep')
        self.assertEqual({row['id'] for row in self.store.material_library()}, {self.red, self.blue})
        with self.assertRaises(ValueError):
            self.store.undo_material_choices(older)
        self.assertEqual(self.store.undo_material_choices(latest), 2)
        filtered = {row['id']:row['manual_choice'] for row in self.store.material_library(filtered=True)}
        self.assertEqual(filtered, {self.red:'', self.blue:'exclude'})
        with self.assertRaises(ValueError):
            self.store.undo_material_choices(latest)

    def test_filtered_asset_gets_small_preview_and_deleted_sources_do_not(self):
        preview = self.store.material_thumbnail(self.red)
        with Image.open(io.BytesIO(preview)) as thumbnail:
            self.assertEqual(thumbnail.format, 'JPEG')
            self.assertLessEqual(thumbnail.width, 320)
            self.assertLessEqual(thumbnail.height, 216)
        red = next(source for source in self.store.documents() if source['name'] == 'red.docx')
        self.store.delete(red['id'], red['revision'])
        with self.assertRaises(ValueError):
            self.store.material_thumbnail(self.red)
