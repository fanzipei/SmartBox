import csv
import io
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from smartbox.core import Store, extract
from smartbox.material_quality import table_filter_reason


JAPANESE_SINGLE_RECORD = [
    ['論文名\n地域交通の研究', '著者\n山田太郎', ''],
    ['掲載誌\n交通研究', '発行年\n2025', ''],
    ['巻\n42', '号\n3', 'ページ\n21–32'],
    ['DOI\n10.1000/local-transport', '出版社\n学術出版', ''],
]
CHINESE_VERTICAL_FORM = [
    ['论文题目', '交通网络案例研究'],
    ['作者', '张三、李四'],
    ['期刊名称', '交通信息'],
    ['发表日期', '2025-08-03'],
    ['DOI', '10.1000/transport-ontology'],
]
ENGLISH_VERTICAL_FORM = [
    ['Article Title', 'Assessing the transit model'],
    ['Authors', 'Alex Doe; Morgan Roe'],
    ['Journal', 'Corpus of Test Studies'],
    ['Publication Date', '2026-01-03'],
    ['DOI', '10.1000/transit-model'],
]
BIBLIOGRAPHY_ANNOTATED_RECORDS = [
    ['论文题目', '作者', '期刊名称', '发表日期', 'DOI'],
    ['交通网络案例研究', '张三', '交通信息', '2025-08-03', '10.1000/first'],
    ['通勤路线观察', '李四', '规划与交通', '2026-01-03', '10.1000/second'],
]
EXPERIMENT_RESULTS = [
    ['指标', '测量值'],
    ['Accuracy', '0.91'],
    ['F1', '0.87'],
    ['Recall', '0.89'],
]


def text_rows(rows):
    buffer = io.StringIO(newline='')
    csv.writer(buffer).writerows(rows)
    return buffer.getvalue()


class TableMaterialFilterTests(unittest.TestCase):
    def test_single_record_bibliographic_forms_are_filtered(self):
        for name, rows in (
            ('Japanese labels and values in quoted multiline cells', JAPANESE_SINGLE_RECORD),
            ('Chinese labels in first column', CHINESE_VERTICAL_FORM),
            ('English labels in first column', ENGLISH_VERTICAL_FORM),
        ):
            with self.subTest(layout=name):
                self.assertTrue(table_filter_reason(text_rows(rows)))

    def test_bibliography_and_measurements_are_kept(self):
        for name, rows in (
            ('multiple publications in ordinary columns', BIBLIOGRAPHY_ANNOTATED_RECORDS),
            ('two-column measured results', EXPERIMENT_RESULTS),
        ):
            with self.subTest(layout=name):
                self.assertFalse(table_filter_reason(text_rows(rows)))

    def test_import_upgrade_restore_and_source_search(self):
        book = Workbook()
        book.remove(book.active)
        for name, rows in (
            ('书目信息', CHINESE_VERTICAL_FORM),
            ('論文情報', JAPANESE_SINGLE_RECORD),
            ('实验结果', EXPERIMENT_RESULTS),
        ):
            sheet = book.create_sheet(name)
            for row in rows:
                sheet.append(row)
        buffer = io.BytesIO()
        book.save(buffer)
        book.close()
        raw = buffer.getvalue()

        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            try:
                source = store.upload('实验记录.xlsx', raw)
                with patch('smartbox.core.bounded_extract', side_effect=extract):
                    self.assertTrue(store.read_one())
                self.assertTrue(store.extract_material_one())
                by_name = {row['name']: row for row in store.material_library(filtered=True)}
                self.assertEqual(len(by_name), 2)
                form = next(row for row in by_name.values() if 'transport-ontology' in row['text'])
                override = next(row for row in by_name.values() if row['id'] != form['id'])
                self.assertTrue(form['quality_reason'])
                self.assertEqual(len(store.material_library()), 1)
                self.assertIn('0.91', store.material_library()[0]['text'])

                store.choose_materials([override['id']], 'keep')
                # Emulate the visible cached state before the classifier was installed.
                store.db.execute("UPDATE materials SET quality_state='accepted',quality_reason='' WHERE asset_kind='table'")
                store.db.execute("DELETE FROM settings WHERE key='material_table_filter_version'")
                store.db.commit()
            finally:
                store.db.close()

            reopened = Store(folder)
            try:
                visible = {row['id']: row for row in reopened.material_library()}
                filtered = {row['id']: row for row in reopened.material_library(filtered=True)}
                self.assertNotIn(form['id'], visible)
                self.assertIn(form['id'], filtered)
                self.assertTrue(filtered[form['id']]['quality_reason'])
                self.assertEqual(visible[override['id']]['manual_choice'], 'keep')
                self.assertNotIn(override['id'], filtered)

                reopened.db.execute("UPDATE materials SET ai_state='ready' WHERE quality_state='accepted'")
                reopened.db.commit()
                report = next(row for row in reopened.processing_details()['files'] if row['id'] == source['id'])
                self.assertEqual(report['stages']['review']['state'], 'done')

                docs, _ = reopened.search('transport-ontology', semantic=False, kind='file')
                self.assertEqual([row['id'] for row in docs], [source['id']])
                assets, _ = reopened.search('transport-ontology', semantic=False, kind='material')
                self.assertNotIn(form['id'], {row['id'] for row in assets})
                archived, _ = reopened.search('transport-ontology', semantic=False, kind='filtered')
                self.assertIn(form['id'], {row['id'] for row in archived})
                self.assertEqual((reopened.vault / '实验记录.xlsx').read_bytes(), raw)
            finally:
                reopened.db.close()
