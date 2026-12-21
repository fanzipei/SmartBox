import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from PIL import Image, ImageDraw
from smartbox.core import Store
from smartbox.material_extract import extract_materials


def png(color='red'):
    buffer=io.BytesIO();image=Image.new('RGB',(400,300),'white');draw=ImageDraw.Draw(image)
    draw.line((30,20,30,270,380,270),fill='black',width=3)
    for i in range(6):draw.rectangle((50+i*50,250-i*30,80+i*50,269),fill=color)
    image.save(buffer,format='PNG');return buffer.getvalue()


def embedded_document(image=None, video=None, text='RoboCup 获奖素材'):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as package:
        package.writestr('word/document.xml', '<w:document xmlns:w="urn:word"><w:t>'+text+'</w:t></w:document>')
        if image is not None:
            package.writestr('word/media/image1.png',image)
        if video is not None:
            package.writestr('word/media/video1.mp4',video)
    return buffer.getvalue()


def video_bytes():
    import av
    buffer=io.BytesIO()
    with av.open(buffer,'w',format='mp4') as out:
        stream=out.add_stream('mpeg4',rate=6);stream.width=160;stream.height=120;stream.pix_fmt='yuv420p'
        for i in range(12):
            frame=av.VideoFrame.from_image(Image.new('RGB',(160,120),'red' if i<6 else 'blue'))
            for packet in stream.encode(frame):out.mux(packet)
        for packet in stream.encode():out.mux(packet)
    return buffer.getvalue()


class MaterialsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Store(self.temp.name)
        self.store.save_settings({'image_filter_mode':'hybrid'})

    def tearDown(self):
        self.store.db.close();self.temp.cleanup()

    def drain(self):
        while self.store.extract_material_one():pass
        # Lifecycle fixtures represent figures that have passed a separate visual review.
        self.store.db.execute("UPDATE materials SET quality_state='accepted'")
        self.store.db.commit()

    def test_docx_media_extracted_deduplicated_and_graph_linked(self):
        data=embedded_document(png())
        first=self.store.upload('演示.docx',data)
        self.store.upload('副本.docx',data)
        self.store.edit_documents([first['id']],hashtags=['RoboCup'])
        self.drain()
        library=self.store.material_library()
        self.assertEqual(len(library),1)
        asset=library[0]
        self.assertEqual(asset['asset_kind'],'image')
        self.assertEqual(len(asset['sources']),1)
        self.assertIn('内嵌媒体',asset['sources'][0]['locator'])
        self.assertIn('RoboCup',asset['hashtags'])
        self.assertEqual(self.store.material_cache_path(self.store.material_record(asset['id'])['cache_name']).read_bytes(),png())
        graph=self.store.graph()
        self.assertTrue(any(n['kind']=='file' for n in graph['nodes']))
        self.assertFalse(any(n['kind']=='material' for n in graph['nodes']))
        self.assertFalse(any(e['kind']=='source' for e in graph['edges']))

    def test_source_update_and_delete_remove_only_unreferenced_material(self):
        a=self.store.upload('a.docx',embedded_document(png('red'),text='a'))
        b=self.store.upload('b.docx',embedded_document(png('red'),text='b'))
        self.drain()
        red=self.store.material_library()[0]
        self.assertEqual(len(red['sources']),2)
        red_cache=self.store.material_cache_path(self.store.material_record(red['id'])['cache_name'])
        updated=self.store.upload('a.docx',embedded_document(png('blue'),text='new'),a['revision'],a['id'])
        self.assertEqual(len(self.store.material_library()[0]['sources']),1)
        self.drain();self.assertEqual(len(self.store.material_library()),2)
        self.store.delete(b['id'],b['revision']);self.store.prune_materials()
        self.assertEqual(len(self.store.material_library()),1)
        self.assertFalse(red_cache.exists())
        self.store.delete(updated['id'],updated['revision']);self.store.prune_materials()
        self.assertEqual(self.store.material_library(),[])
        self.assertEqual(list(self.store.material_root.iterdir()),[])

    def test_pdf_images_and_tables_are_real_extracted_content(self):
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader
        buffer=io.BytesIO();c=canvas.Canvas(buffer,pagesize=(500,500))
        c.drawImage(ImageReader(io.BytesIO(png())),30,250,width=160,height=120)
        for x in (30,200,370):c.line(x,50,x,110)
        for y in (50,80,110):c.line(30,y,370,y)
        c.drawString(40,90,'Name');c.drawString(210,90,'Budget')
        c.drawString(40,60,'RoboCup');c.drawString(210,60,'20000');c.save()
        row=self.store.upload('表格图片.pdf',buffer.getvalue());self.drain()
        assets=self.store.material_library()
        self.assertIn('image',{a['asset_kind'] for a in assets})
        tables=[a for a in assets if a['asset_kind']=='table'];self.assertTrue(tables)
        self.assertIn('20000',tables[0]['text'])
        self.assertIn('第 1 页',tables[0]['sources'][0]['locator'])
        hits,_=self.store.search('20000',semantic=False,kind='material')
        self.assertEqual(hits[0]['id'],tables[0]['id'])

    def test_embedded_video_has_sampled_frames_and_original_bytes(self):
        video=video_bytes()
        row=self.store.upload('video.docx',embedded_document(video=video));self.drain()
        asset=self.store.material_library()[0]
        self.assertEqual(asset['asset_kind'],'video')
        record=self.store.material_record(asset['id'])
        self.assertEqual(len(json.loads(record['frames'])),3)
        self.assertEqual(self.store.material_cache_path(record['cache_name']).read_bytes(),video)

    def test_vision_understanding_and_manual_tags(self):
        self.store.upload('image.docx',embedded_document(png()));self.drain()
        asset=self.store.material_library()[0]
        self.store.edit_materials([asset['id']],hashtags=['RoboCup'],display_name='获奖画面')
        self.store.save_settings({'ai_enabled':True})
        requests=[]
        def model(messages):
            requests.append(messages)
            return json.dumps({'keep':True,'reason':'完整柱状图','summary':'红色柱状图','hashtags':['科研']})
        self.store.ai=model;self.store.understand_material_one()
        updated=self.store.material_library()[0]
        self.assertEqual(updated['ai_state'],'ready')
        self.assertEqual(updated['hashtags'],['RoboCup'])
        self.assertEqual(updated['name'],'获奖画面.png')
        self.assertTrue(any(part.get('type')=='image_url' for part in requests[0][1]['content']))

    def test_asset_export_alias_and_cross_role_duplicate_filter(self):
        self.store.upload('image.docx',embedded_document(png()));self.drain()
        asset=self.store.material_library()[0]
        original=self.store.upload('image.png',png())
        self.store.edit_materials([asset['id']],display_name='插图')
        output=Path(self.temp.name)/'assets.zip'
        self.assertEqual(self.store.export_zip(output,asset_ids=[asset['id']]),1)
        with zipfile.ZipFile(output) as z:self.assertEqual(z.namelist(),['插图.png'])
        self.assertEqual(self.store.export_zip(output,ids=[original['id']],asset_ids=[asset['id']]),1)

    def test_tag_delete_updates_materials_and_ai_cannot_restore(self):
        self.store.upload('image.docx',embedded_document(png()));self.drain()
        asset=self.store.material_library()[0]
        self.store.edit_materials([asset['id']],hashtags=['科研'])
        self.store.delete_tag('科研')
        self.assertNotIn('科研',self.store.material_library()[0]['hashtags'])
        self.store.save_settings({'ai_enabled':True})
        self.store.ai=lambda _:json.dumps({'keep':True,'summary':'柱状图','hashtags':['科研']})
        self.store.understand_material_one()
        self.assertNotIn('科研',self.store.material_library()[0]['hashtags'])

    def test_retained_asset_keeps_manual_metadata_after_source_update(self):
        source=self.store.upload('slides.docx',embedded_document(png(),text='old'))
        self.drain();asset=self.store.material_library()[0]
        self.store.edit_materials([asset['id']],display_name='保留图片',hashtags=['RoboCup'])
        self.store.upload('slides.docx',embedded_document(png(),text='updated'),source['revision'],source['id'])
        self.assertEqual(self.store.material_library(),[])
        self.store.prune_materials()
        self.drain()
        updated=self.store.material_library()[0]
        self.assertEqual(updated['id'],asset['id'])
        self.assertEqual(updated['name'],'保留图片.png')
        self.assertEqual(updated['hashtags'],['RoboCup'])

    def test_images_hidden_until_review_and_rejected_icon_never_searchable(self):
        self.store.upload('paper.docx',embedded_document(png(),text='模型框架研究'))
        while self.store.extract_material_one():pass
        self.assertEqual(self.store.material_library(),[])
        self.store.save_settings({'ai_enabled':True})
        requests=[]
        def reject(messages):
            requests.append(messages)
            return json.dumps({'keep':False,'reason':'单独装饰图标','summary':'','hashtags':[]})
        self.store.ai=reject;self.store.understand_material_one()
        self.assertEqual(self.store.material_library(),[])
        self.assertEqual(self.store.material_library(include_unreviewed=True)[0]['quality_state'],'rejected')
        self.assertNotIn('模型框架研究',json.dumps(requests,ensure_ascii=False))
        self.assertFalse(any(n.get('kind')=='material' for n in self.store.graph()['nodes']))

    def test_flat_background_rejected_without_ai_call(self):
        buffer=io.BytesIO();Image.new('RGB',(900,500),'peachpuff').save(buffer,format='PNG')
        self.store.upload('template.docx',embedded_document(buffer.getvalue()))
        while self.store.extract_material_one():pass
        self.store.save_settings({'ai_enabled':True})
        def unexpected(_):raise AssertionError('背景不应调用AI')
        self.store.ai=unexpected;self.store.understand_material_one()
        row=self.store.material_library(include_unreviewed=True)[0]
        self.assertEqual(row['quality_state'],'rejected')
        self.assertEqual(row['ai_state'],'local')
        self.assertEqual(row['summary'],'')

    def test_missing_filter_verdict_cannot_publish_image(self):
        self.store.upload('figure.docx',embedded_document(png()))
        while self.store.extract_material_one():pass
        self.store.save_settings({'ai_enabled':True})
        self.store.ai=lambda _:json.dumps({'summary':'整篇论文内容','hashtags':['科研']})
        self.store.understand_material_one()
        self.assertEqual(self.store.material_library(),[])
        self.assertEqual(self.store.material_library(include_unreviewed=True)[0]['ai_state'],'error')

    def test_local_mode_runs_without_ai_and_does_not_send_images(self):
        self.store.save_settings({'image_filter_mode':'local','ai_enabled':False})
        self.store.upload('chart.docx',embedded_document(png()))
        while self.store.extract_material_one():pass
        def unexpected(_):raise AssertionError('本地模式不得调用模型')
        self.store.ai=unexpected
        self.assertTrue(self.store.understand_material_one())
        row=self.store.material_library()[0]
        self.assertEqual(row['ai_state'],'local')
        self.assertIn('尚未进行语义理解',row['summary'])
        self.assertFalse(self.store.understand_material_one())
        self.store.save_settings({'image_filter_mode':'hybrid'})
        self.assertEqual(self.store.material_library(),[])
        self.assertEqual(self.store.material_library(include_unreviewed=True)[0]['ai_state'],'pending')

    def test_local_mode_with_ai_enabled_still_sends_no_image_requests(self):
        self.store.save_settings({'image_filter_mode':'local','ai_enabled':True})
        self.store.upload('chart.docx',embedded_document(png()))
        while self.store.extract_material_one():pass
        def unexpected(_):raise AssertionError('启用文字AI不能绕过本地图片模式')
        self.store.ai=unexpected;self.store.understand_material_one()
        self.assertEqual(self.store.material_library()[0]['ai_state'],'local')

    def test_local_filter_rejects_shadowed_colored_background(self):
        from smartbox.material_quality import decoration_reason
        image=Image.new('RGB',(708,360),'white');draw=ImageDraw.Draw(image)
        draw.rectangle((15,5,690,350),fill='gray')
        draw.rectangle((30,20,707,359),fill='peachpuff')
        target=Path(self.temp.name)/'shadow.png';image.save(target)
        self.assertTrue(decoration_reason(target))

    def test_manual_choices_override_filter_and_survive_cache_removal(self):
        self.store.save_settings({'image_filter_mode':'local'})
        source=self.store.upload('slides.docx',embedded_document(png(),text='old'))
        while self.store.extract_material_one():pass
        self.store.understand_material_one()
        asset=self.store.material_library()[0]
        self.store.choose_materials([asset['id']],'exclude')
        self.assertEqual(self.store.material_library(),[])
        self.assertEqual(self.store.material_library(filtered=True)[0]['manual_choice'],'exclude')
        # Source revision changes while the same embedded image remains.
        source=self.store.upload('slides.docx',embedded_document(png(),text='new'),source['revision'],source['id'])
        while self.store.extract_material_one():pass
        self.assertEqual(self.store.material_library(),[])
        self.assertEqual(len(self.store.material_library(filtered=True)),1)
        # Choices outlive both the source and its derived cache.
        self.store.delete(source['id'],source['revision']);self.store.prune_materials()
        self.assertEqual(self.store.material_library(filtered=True),[])
        self.store.upload('renamed.docx',embedded_document(png(),text='readded'))
        while self.store.extract_material_one():pass
        self.assertEqual(self.store.material_library(),[])
        restored=self.store.material_library(filtered=True)[0]
        self.store.choose_materials([restored['id']],'keep')
        self.assertEqual(self.store.material_library()[0]['manual_choice'],'keep')
        self.assertEqual(self.store.material_library(filtered=True),[])
        self.store.db.execute("UPDATE materials SET ai_state='pending',quality_state='rejected'");self.store.db.commit()
        self.assertFalse(self.store.understand_material_one())
        self.assertEqual(len(self.store.material_library()),1)

    def test_material_only_tag_does_not_inflate_file_counts(self):
        self.store.upload('slides.docx',embedded_document(png()))
        self.drain();asset=self.store.material_library()[0]
        self.store.edit_materials([asset['id']],hashtags=['产学合作'])
        self.assertEqual(next(t for t in self.store.catalog()['hashtags'] if t['name']=='产学合作')['count'],0)
        self.assertFalse(any(n['id']=='tag:产学合作' for n in self.store.graph()['nodes']))

    def test_manual_restore_overrides_automatic_background_rejection(self):
        self.store.save_settings({'image_filter_mode':'local'})
        buffer=io.BytesIO();Image.new('RGB',(500,300),'peachpuff').save(buffer,format='PNG')
        self.store.upload('background.docx',embedded_document(buffer.getvalue()))
        while self.store.extract_material_one():pass
        self.store.understand_material_one()
        filtered=self.store.material_library(filtered=True)[0]
        self.store.choose_materials([filtered['id']],'keep')
        self.assertEqual(self.store.material_library()[0]['quality_state'],'accepted')
        self.assertEqual(self.store.material_library(filtered=True),[])
        # Changing the filter mode cannot override the user's restoration.
        self.store.save_settings({'image_filter_mode':'hybrid','ai_enabled':True})
        self.assertFalse(self.store.understand_material_one())
        self.assertEqual(len(self.store.material_library()),1)


if __name__=='__main__':unittest.main()
