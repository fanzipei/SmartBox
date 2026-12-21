import unittest
from unittest.mock import Mock,patch
from smartbox import field_evidence as fe
from smartbox.workflows import extract
from smartbox.documents_intake import routing_text


class EvidenceTests(unittest.TestCase):
    def test_json_validation(self):
        pairs={'日期':{'value':'2025年2月29日','quote':'2025年2月29日'},
               '甲方':{'value':'某公司','quote':'其他人'},
               '乙方':{'value':'研究院','quote':'乙方 研究院'}}
        self.assertEqual(list(fe.fields_in(pairs,pairs,{'日期':'日期'})),['乙方'])
        self.assertFalse(fe.valid('9.8元','数字'))
        self.assertTrue(fe.valid('1,800.00','数字'))

    def test_picture_overrides_ocr_and_warns(self):
        doc=dict(path='p.jpg',text='姓名：错字',understanding={})
        store=Mock()
        store.safe_path.return_value='p.jpg'
        store.ai.return_value='{"fields":{"姓名":{"value":"正确","quote":"姓名 正确"}}}'
        with patch('smartbox.file_visual.visual_excerpt',return_value=('原图','uri')):
            v,e=extract(store,doc,['姓名'])
        self.assertFalse(e)
        self.assertEqual(v['姓名'],'正确')
        self.assertEqual(v['_picture_conflicts'],['姓名'])
        self.assertTrue(store.ai.call_args.kwargs['visual'])
        doc['understanding']['visual']={'location':'原图','fields':v['_picture_fields']}
        self.assertEqual(extract(store,doc,['姓名'])[0]['姓名'],'正确')
        self.assertEqual(store.ai.call_count,1)

    def test_context_and_routing(self):
        text='项目名称：示例项目\n'+'文字'*1600+'\n计划类别：科学研究\n负责人：甲乙'
        self.assertIn('科学研究',fe.sample(text,['计划类别']))
        m=dict(fields=fe.labelled(text,['项目名称','计划类别']))
        self.assertIn('科学研究',routing_text(text,m))
        m['fields']['计划类别']['review']='原图待核对'
        self.assertFalse(routing_text(text,m))

    def test_select_page(self):
        doc=dict(path='合同.pdf',text='标题押金',source_spans='[{"label":"第 1 页","method":"ocr","start":0,"end":2},{"label":"第 2 页","method":"ocr","start":2,"end":4}]')
        self.assertEqual(fe.page_for(doc,['押金']),'第 2 页')

    def test_offline(self):
        st=Mock()
        st.get.return_value=False
        v,_=extract(st,dict(path='p.png',text='甲方：单位',understanding={}),['甲方','乙方'])
        self.assertEqual(v,{'甲方':'单位'})
        st.ai.assert_not_called()

    def test_different_pages_and_reuse(self):
        doc=dict(path='合同.pdf',text='甲方押金',source_spans='[{"label":"第 1 页","method":"ocr","start":0,"end":2},{"label":"第 2 页","method":"ocr","start":2,"end":4}]',
                 understanding={'visual':{'location':'第 1 页','fields':{'甲方':{'value':'甲公司','quote':'甲方 甲公司'}}}})
        st=Mock()
        st.safe_path.return_value='合同.pdf'
        st.ai.return_value='{"fields":{"押金":{"value":"120元","quote":"押金120元"}}}'
        with patch('smartbox.file_visual.visual_excerpt',return_value=('第 2 页','uri')) as preview:
            v,e=extract(st,doc,['甲方','押金'])
        self.assertFalse(e)
        self.assertEqual(preview.call_args.args[2][0]['label'],'第 2 页')
        self.assertEqual(v['_picture_fields']['甲方']['location'],'第 1 页')
        self.assertEqual(v['_picture_fields']['押金']['location'],'第 2 页')
        st.ai.assert_called_once()

    def test_no_unproven_outcome(self):
        obj={'short_summary':'获批重点研发项目','summary':'已签订的协议。已获批。'}
        fe.guard_status(obj,'待签字',{'fields':{'项目名称':{'quote':'项目名称：测试','value':'测试'}}})
        self.assertEqual(obj['short_summary'],'测试')
        self.assertNotIn('获批',obj['summary'])
        self.assertNotIn('签订',obj['summary'])
