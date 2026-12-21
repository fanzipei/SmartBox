import hashlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from smartbox.core import Store


class ImageSearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.store.save_settings({'ai_enabled': True})
        self.source = self.store.upload('实验研究.txt', b'Transactions on examples')
        self.store.edit_documents([self.source['id']], hashtags=['科研'])

    def add_image(self, image, source=None):
        source = source or self.source
        data = io.BytesIO()
        image.save(data, 'PNG')
        content = data.getvalue()
        digest = hashlib.sha256(content).hexdigest()
        mid, name = 'asset:'+digest, digest+'.png'
        path = self.store.material_cache_path(name)
        path.write_bytes(content)
        self.store.db.execute('''INSERT INTO materials(id,hash,asset_kind,name,cache_name,mime,quality_state,updated)
            VALUES(?,?,'image','图片.png',?,'image/png','accepted',1)''', (mid,digest,name))
        self.store.db.execute('INSERT INTO material_refs VALUES(?,?,?,?,?)',
                              (source['id'], mid, '第 1 页 / 图片 1', '', source['hash']))
        self.store.db.commit()
        return mid, path

    def test_captionless_workflow_and_map_are_locally_searchable(self):
        diagram = Image.new('RGB', (640,220), 'white')
        draw = ImageDraw.Draw(diagram)
        for x in (20,240,460):
            draw.rectangle((x,65,x+155,145), outline='black', width=7)
        for x in (175,395):
            draw.line((x,105,x+65,105), fill='black', width=7)
        workflow, _ = self.add_image(diagram)
        for x in (20,240,460):
            draw.rectangle((x,65,x+155,145), fill='#27344a')
        self.add_image(diagram)
        map_id, map_path = self.add_image(Image.new('RGB', (320,180), 'lightblue'))
        with patch('smartbox.materials.ocr_images', return_value={str(map_path): 'Longitude Latitude  Singapore Strait'}):
            self.assertTrue(self.store.index_image_batch())
            self.assertFalse(self.store.index_image_batch())
        self.store.ai = lambda *args, **kwargs: self.fail('本地查找不应调用 AI')
        for query, expected, evidence in (('论文流程图', workflow, '流程框'),
                                           ('地图', map_id, '经纬度'),
                                           ('Singapore Strait', map_id, '图片文字')):
            rows, _ = self.store.search(query, kind='material', semantic=False)
            self.assertEqual([row['id'] for row in rows], [expected])
            self.assertIn(evidence, rows[0]['search_excerpt'])

    def test_vision_only_checks_a_shortlist_and_reuses_both_verdicts(self):
        private = self.store.upload('个人材料.txt', b'Private')
        self.store.edit_documents([private['id']], hashtags=['个人资料'])
        identifiers = []
        for i in range(4):
            image = Image.new('RGB', (320,180), (120,170,200))
            draw = ImageDraw.Draw(image)
            draw.polygon([(0,0),(90+i*5,20),(155,70),(170,180),(0,180)], fill='gray')
            draw.polygon([(0,0),(45+i*5,25),(80,60),(80,180),(0,180)], fill='darkgreen')
            mid, _ = self.add_image(image, private if i==3 else None)
            identifiers.append(mid)
        with patch('smartbox.materials.ocr_images', return_value={}):
            self.store.index_image_batch()
        calls = []
        def vision(messages, *, max_tokens):
            content = messages[0]['content']
            sent = [item['text'] for item in content[1:] if item['type'] == 'text']
            self.assertEqual(set(sent), set(identifiers[:3]))
            self.assertEqual(sum(item['type']=='image_url' for item in content), 3)
            self.assertLessEqual(max_tokens, 1024)
            calls.append(sent)
            return json.dumps([{'id': mid, 'match': mid==identifiers[0], 'evidence':'可见海岸线'} for mid in sent])
        self.store.ai = vision
        local, _ = self.store.search('地图', kind='material', semantic=False)
        self.assertEqual(local, [])
        for _ in range(2):
            rows, _ = self.store.search('地图', kind='material')
            self.assertEqual([row['id'] for row in rows], identifiers[:1])
            self.assertIn('视觉复核', rows[0]['search_excerpt'])
        self.assertEqual(len(calls), 1)

    def test_visual_backfill_keeps_ocr_and_only_reviews_uncertain_images(self):
        identifiers = []
        for color in ('white', 'gray', 'blue', 'green'):
            identifiers.append(self.add_image(Image.new('RGB', (320,180), color)))
        with patch('smartbox.materials.ocr_images', return_value={str(identifiers[0][1]): 'place name'}):
            self.store.index_image_batch()
        model_scores = {
            identifiers[0][1]: {'map': (.41, .08)},
            identifiers[1][1]: {'map': (.35, .005)},
            identifiers[2][1]: {'map': (.31, -.09)},
            identifiers[3][1]: {'workflow': (.42, .08)},
        }
        class LocalModel:
            def score(self, path):
                return model_scores[path]
        with patch('smartbox.materials.ocr_images', return_value={}) as ocr:
            self.assertTrue(self.store.index_image_batch(LocalModel()))
            self.assertFalse(self.store.index_image_batch(LocalModel()))
            ocr.assert_not_called()
        matches, _ = self.store.search('地图', kind='material', semantic=False)
        self.assertEqual([row['id'] for row in matches], [identifiers[0][0]])
        self.assertIn('本地视觉模型', matches[0]['search_excerpt'])
        matches, _ = self.store.search('论文流程图', kind='material', semantic=False)
        self.assertEqual([row['id'] for row in matches], [identifiers[3][0]])
        matches, _ = self.store.search('place name', kind='material', semantic=False)
        self.assertEqual([row['id'] for row in matches], [identifiers[0][0]])
        with patch.object(self.store,'review_image_search',return_value={}) as review:
            self.store.search('地图', kind='material', semantic=True)
            self.assertEqual([r['id'] for r in review.call_args.args[1]], [identifiers[1][0]])
        files, _ = self.store.search('实验研究', kind='file', semantic=False)
        self.assertEqual([row['id'] for row in files], [self.source['id']])
        self.assertNotIn(self.source['id'], {row['id'] for row in self.store.search('实验研究', kind='material', semantic=False)[0]})
