import json
import tempfile
import unittest
from contextlib import ExitStack
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile
from smartbox.document_purpose import presentation_course, presentation_purpose

from smartbox.core import Store


class CompactClassificationTests(unittest.TestCase):
    def test_presentation_purpose_is_decided_by_how_the_material_is_used(self):
        self.assertEqual(presentation_purpose('第8周_AI 前沿.pptx','论文和消融实验案例'),'教学')
        self.assertEqual(presentation_purpose('数组.pptx','授课人：老师\n程序设计例题'),'教学')
        self.assertEqual(presentation_purpose('课题组研究方向介绍.pptx','本科 硕士 博士经历'),'科研')
        self.assertEqual(presentation_purpose('汇报.pptx','','该PPT为学术报告材料，首节介绍个人教育经历。'),'科研')
        self.assertEqual(presentation_purpose('公司会议.pptx','产业与AI合作情况'),'')

    def test_existing_automatic_course_labels_migrate_and_keep_manual_tags(self):
        with ExitStack() as stack:
            store = Store(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.callback(store.db.close)
            course = store.upload('C语言 - 第1节.pptx',b'lecture')
            manual = store.upload('第2节 C语言.pptx',b'manual')
            store.create_tag('科研')
            with store.db:
                store.db.execute("INSERT INTO settings VALUES(?,?)",('classification_tags',json.dumps(['科研'])))
                store.db.execute("UPDATE files SET parse_state='ready',hashtags=?", (json.dumps(['科研']),))
                store.db.execute("UPDATE files SET tag_manual=1 WHERE id=?",(manual['id'],))
                store.db.execute("DELETE FROM settings WHERE key='presentation_topics_version'")
            store.migrate_presentation_topics()
            self.assertIn('教学',store.classification_tags())
            self.assertEqual(json.loads(store.file(course['id'])['hashtags']),['教学'])
            self.assertEqual(json.loads(store.file(manual['id'])['hashtags']),['科研'])
            store.db.execute("DELETE FROM settings WHERE key='presentation_courses_version'")
            store.migrate_presentation_courses()
            self.assertEqual(json.loads(store.file(course['id'])['hashtags']),['C语言'])
            self.assertEqual(store.parents_of('C语言'),['教学'])
            self.assertEqual(json.loads(store.file(manual['id'])['hashtags']),['科研'])

    def test_local_course_grouping_and_ai_reuse(self):
        def slides(*lines):
            buffer = BytesIO()
            content = ''.join(f'<a:p><a:t>{escape(line)}</a:t></a:p>' for line in lines)
            with ZipFile(buffer,'w') as archive:
                archive.writestr('ppt/slides/slide1.xml',f'<s xmlns:a="urn:draw">{content}</s>')
            return buffer.getvalue()

        with ExitStack() as stack:
            store = Store(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.callback(store.db.close)
            store.save_settings({'ai_enabled': True})
            items = [
                ('第1讲-网络分层.pptx', ['课程名称：计算机网络（2026秋）', '第一层']),
                ('第2讲-网络协议.pptx', ['计算机网络', '教学目标：理解网络协议']),
                ('第3讲-指针.pptx', ['编程实验', '#include <stdio.h>', 'printf("%d", value);', 'scanf("%d", &value);']),
                ('第4讲-综合练习.pptx', ['课堂练习', '熟悉操作']),
                ('课题组研究方向介绍.pptx', ['课程名称：计算机网络', '本组研究方向']),
            ]
            expected = ['计算机网络','计算机网络','C语言','教学','科研']
            for (filename, content), tag in zip(items, expected):
                doc = store.upload(filename,slides(*content))
                self.assertTrue(store.read_one())
                self.assertEqual(json.loads(store.file(doc['id'])['hashtags']),[tag])
                store.ai = lambda _: json.dumps({'hashtags':['科研'], 'summary':'正文摘要',
                                                  'keywords':[], 'course':'熟悉操作'})
                store.understand_one()
                self.assertEqual(json.loads(store.file(doc['id'])['hashtags']),[tag])
            self.assertEqual(store.parents_of('计算机网络'),['教学'])
            self.assertEqual(store.parents_of('C语言'),['教学'])
            self.assertEqual(presentation_course('PPT/C语言2026/第10节结构体.pptx',
                '结构体\n也可参考《数据结构》课程'),'C语言')

    def test_metadata_uses_existing_themes_without_creating_synonyms(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                item = store.upload('实验材料.zip', b'archive')
                store.db.execute("UPDATE files SET parse_state='metadata' WHERE id=?", (item['id'],))
                store.create_tag('科研')
                store.create_tag('科研论文')
                store.rename_tag('科研论文', '科研')
                store.db.execute('INSERT INTO settings VALUES(?,?)', ('classification_tags', json.dumps(['科研'])))
                store.db.commit()
                store.save_settings({'ai_enabled': True})
                store.ai = lambda _: json.dumps({'hashtags':['新细分主题','科研论文'], 'summary':'', 'keywords':[]})
                store.understand_one()
                self.assertEqual(json.loads(store.file(item['id'])['hashtags']), ['科研'])
                active = {row['name'] for row in store.catalog()['hashtags']}
                self.assertNotIn('新细分主题', active)
                self.assertNotIn('科研论文', active)
                self.assertTrue(store.create_tag('用户自定义'))
            finally:
                store.db.close()

    def test_pdf_exports_reuse_course_tags_and_keep_independent_files(self):
        with ExitStack() as stack:
            store = Store(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.callback(store.db.close)

            def indexed(name, text):
                row = store.upload(name,name.encode())
                with store.db:
                    store.db.execute("UPDATE files SET text=?,parse_state='ready' WHERE id=?",
                                     (text,row['id']))
                return row['id']

            text = ' '.join(f'课程编程示例第{i:03d}号返回值为{i*i:04d}' for i in range(70))
            other = ' '.join(f'本页介绍城市人口编码{300+i:03d}和年度{1970+i}' for i in range(60))
            original = indexed('PPT/课件/结构体.pptx',text)
            named = indexed('PPT/课件/结构体.pdf',text)
            renamed = indexed('PPT/课件/打印版.pdf',text.replace(' ', '\n'))
            unrelated = indexed('PPT/其他/结构体.pdf',other)
            wrong_same_name = indexed('PPT/课件/城市人口.pdf',other)
            indexed('PPT/课件/城市人口.pptx',' '.join(f'热力学实验{900+i:03d}压强{i**3}' for i in range(60)))
            store.edit_documents([original],hashtags=['课程A'])
            store.edit_documents([renamed],hashtags=['自行设置'])
            store.reconcile_presentation_exports()
            labels = lambda fid: json.loads(store.file(fid)['hashtags'])
            self.assertEqual(labels(named),['课程A'])
            self.assertEqual(labels(renamed),['自行设置'])

            self.assertEqual(labels(unrelated),[])
            self.assertEqual(labels(wrong_same_name),[])
            linked = {d['id']:d.get('presentation_source',{}).get('id') for d in store.documents(workspace='PPT')}
            self.assertEqual(linked[named],original)
            self.assertEqual(linked[renamed],original)
            self.assertIsNone(linked[wrong_same_name])
            store.edit_documents([original],hashtags=['课程B'])
            store.reconcile_presentation_exports()
            self.assertEqual(labels(named),['课程B'])
            self.assertEqual(labels(renamed),['自行设置'])
            store.delete(original,store.file(original)['revision'])
            store.reconcile_presentation_exports()
            self.assertEqual(labels(named),[])
            self.assertEqual(labels(renamed),['自行设置'])

    def test_workspace_rebuild_from_content_without_ai_or_existing_labels(self):
        with ExitStack() as stack:
            store = Store(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.callback(store.db.close)
            items = [
                ('PPT/第9周实验.pptx','神经网络，论文案例和课堂练习',['教学']),
                ('PPT/Slides.pptx','Research meeting\nNew spatial representation\nHow to train it?\nChen et al.', ['科研']),
                ('成果库/证明1.pdf','发明专利证书\n专利权人\n用于交通流预测',['专利']),
                ('成果库/文档2.pdf','RESEARCH-ARTICLE\nDOI: 10.1000/abc\nFriend Recommendation',['科研','推荐系统']),
                ('成果库/文档3.jpg','荣誉证书\n参赛作品荣获优秀奖\n特颁此证',['获奖证书']),
                ('成果库/文档4.pdf','科学研究費助成事業\n研究成果報告書',['科研项目']),
                ('成果库/文档5.pdf','关于开展团体标准的立项通知',['标准规范']),
                ('成果库/模糊.jpg','10 2024',['自行设置']),
            ]
            expected = {}
            for path,text,labels in items:
                item = store.upload(path,path.encode())
                with store.db:
                    store.db.execute("UPDATE files SET text=?,parse_state='ready' WHERE id=?",(text,item['id']))
                expected[item['id']] = labels
            store.edit_documents([item['id']],hashtags=['自行设置'])
            store.rebuild_workspace_tags()
            self.assertEqual({fid:json.loads(store.file(fid)['hashtags']) for fid in expected},expected)
