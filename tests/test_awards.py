import unittest
from unittest.mock import Mock, patch
from smartbox.awards import clean
from smartbox.workflows import extract

class TestAwards(unittest.TestCase):
    def test_roles(self):
        result=clean({'获奖人':'甲乙、丙丁、合作有限公司','颁发单位':'组委会（研究院代章）','证书编号':'A — 2025 — 1'},'')
        self.assertEqual(result,{'获奖人':'甲乙、丙丁','颁发单位':'组委会','证书编号':'A-2025-1'})
        self.assertNotIn('证书编号',clean({},'2025年11月\n123456789'))
        self.assertEqual(clean({},'Y1234B12345\n获奖证书')['证书编号'],'Y1234B12345')

    def test_overrides_ocr(self):
        doc=dict(path='a.jpg',text='奖项名称：错奖\n等级：三等',understanding={})
        store=Mock()
        store.safe_path.return_value='a.jpg'
        with patch('smartbox.awards.read',return_value={'奖项名称':'比赛','等级':'二等'}) as read:
            fields=['奖项名称','等级']
            result,error=extract(store,doc,fields)
            self.assertEqual(result['等级'],'二等')
            self.assertFalse(error)
            store.get.return_value=False
            self.assertEqual(extract(store,doc,fields)[0]['等级'],'三等')
            read.assert_called_once()
