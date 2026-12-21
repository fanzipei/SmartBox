"""Worker functions for the native desktop scheduler. Threads sleep outside the GIL."""
import logging
from .connections import setup
import threading


def start(store, vault_intake, intake):
    jobs = store.jobs = store.db.native

    def scan():
        store.scan()
        if store.scan_error:
            raise OSError(store.scan_error)

    def documents():
        if intake and store.get('documents_intake'):
            intake.scan()
        elif intake:
            intake.seen.clear()
            intake.completed.clear()
            intake.retry.clear()

    def workflow():
        store.workflow_active = True
        try:
            return store.workflow_step()
        finally:
            store.workflow_active = False

    def worker(lane, action):
        while jobs.wait_task(lane):
            worked = failed = False
            try:
                if store.stop.is_set():
                    return
                if not setup(store):
                    worked = bool(action())
            except Exception:
                failed = True
                logging.exception('SmartBox task %s failed', lane)
            finally:
                jobs.finish_task(lane, worked, failed)

    for lane, action in enumerate((scan, vault_intake.scan, documents, store.read_one,
                                   store.understand_one, workflow)):
        threading.Thread(target=worker, args=(lane, action), daemon=True,
                         name=f'SmartBox-{action.__name__}').start()
