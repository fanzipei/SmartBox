import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from smartbox import core


@unittest.skipUnless(core.engine and hasattr(core.engine, 'Database'), '0.5 engine not built')
class DesktopIndex(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'index.sqlite3'
        self.store = core.Store(tmp.name, file_library_only=True)
        self.addCleanup(self.store.db.close)
        self.db = self.store.db
        self.jobs = self.db.native

    def test_atomic_batches_rollback_and_cross_connection_visibility(self):
        with sqlite3.connect(self.path) as reader:
            self.addCleanup(reader.close)
            self.db.execute("INSERT INTO settings VALUES('check','1')")
            with self.assertRaises(RuntimeError):
                self.db.executemany("INSERT INTO settings VALUES(?,?)",
                                    [('part','2'), ('check','3')])
            self.assertIsNone(self.db.execute("SELECT value FROM settings WHERE key='part'").fetchone())
            query = "SELECT value FROM settings WHERE key='check'"
            self.assertIsNone(reader.execute(query).fetchone())
            self.db.commit()
            self.assertEqual(reader.execute(query).fetchone()[0], '1')
            with self.assertRaises(ValueError), self.db:
                self.db.execute("UPDATE settings SET value='2' WHERE key='check'")
                raise ValueError
            self.assertEqual(self.db.execute(query).fetchone()['value'], '1')

    def test_duplicates_claim_once_recover_on_restart(self):
        self.store.upload('copy.txt', b'test')
        self.store.upload('same.txt', b'test')
        self.assertTrue(self.jobs.pending(False))
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = list(pool.map(lambda _:self.jobs.claim_reader(),range(4)))
        self.assertEqual(sum(j is not None for j in jobs), 1)
        self.db.close()
        second = core.Store(self.path.parent, file_library_only=True)
        self.addCleanup(second.db.close)
        self.assertEqual(second.db.execute(
            "SELECT COUNT(*) FROM files WHERE parse_state='pending'").fetchone()[0],2)
        self.assertIsNotNone(second.db.native.claim_reader())

    def test_early_stop_and_wakeup(self):
        self.assertTrue(self.jobs.wait_task(3))
        self.assertFalse(self.jobs.retire())
        self.db.execute("INSERT INTO settings VALUES('new','true')")
        self.db.commit()
        self.jobs.finish_task(3,False,False)
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                self.assertTrue(pool.submit(self.jobs.wait_task,3).result(timeout=3))
                self.jobs.finish_task(3,False,False)
                waiting = pool.submit(self.jobs.wait_task,3)
                self.jobs.stop_jobs()
                self.assertFalse(waiting.result(timeout=3))
            finally:
                self.jobs.stop_jobs()

    def test_priority_and_idle(self):
        self.store.upload('first.zip', b'zip')
        text = self.store.upload('lesson.txt', b'C')
        self.assertEqual(self.jobs.claim_reader(), (text['id'],False))
        with self.db:
            self.db.execute("UPDATE files SET parse_state='ready',state='pending',text='text'")
        self.assertFalse(self.jobs.pending(False))
        self.assertTrue(self.jobs.pending(True))
        self.assertEqual(self.jobs.next_ai(True,False),text['id'])
        with self.db:
            self.db.execute("UPDATE files SET deleted=1 WHERE id=?",(text['id'],))
        self.assertFalse(self.jobs.pending(True))
        self.assertIsNone(self.jobs.next_ai(True, False))
