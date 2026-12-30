"""Durable, nonblocking admission of Desktop AOI runs. Workers retain normal preflight."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import threading

from .desktop_jobs import atomic_json, read_json, utc_now


class AoiSubmissions:
    def __init__(self, root, recover, cancel_partial=lambda key: None):
        self.root = Path(root) / 'aoi-submissions'
        self.recover = recover
        self.cancel_partial = cancel_partial
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='sarvex-aoi-admission')
        self.live = set()
        self.cancel_events = {}
        self.closed = False

    def path(self, key):
        if not re.fullmatch(r'[0-9a-f]{32}', key):
            raise ValueError('Invalid AOI submission ID')
        return self.root / (key + '.json')

    def status(self, key):
        with self.lock:
            path = self.path(key)
            if not path.exists():
                raise KeyError('Unknown AOI submission')
            record = read_json(path)
            if key not in self.live and record['state'] in ('QUEUED', 'VALIDATING', 'SUBMITTING', 'CANCELLING'):
                # A previous process may have stopped after writing the run journal.
                completed = self.recover(key)
                record.update(state='COMPLETED' if completed else 'INTERRUPTED', updated_utc=utc_now())
                if completed:
                    record.update(stage='done', batch_id=key)
                else:
                    record['error'] = 'Запуск перервано. Перевірте журнал AOI перед повторенням.'
                atomic_json(path, record)
            return record

    def begin(self, key, body, submit):
        encoded = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        if len(encoded) > 8 * 1024**2:
            raise ValueError('AOI submission is too large')
        digest = hashlib.sha256(encoded).hexdigest()
        with self.lock:
            path = self.path(key)
            if path.exists():
                record = self.status(key)
                if record['request_sha256'] != digest:
                    raise ValueError('AOI submission ID belongs to a different request')
                return record
            if self.closed:
                raise ValueError('Desktop is shutting down')
            record = dict(id=key, state='QUEUED', stage='queued', request_sha256=digest,
                          created_utc=utc_now(), updated_utc=utc_now())
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_json(path, record)
            self.live.add(key)
            self.cancel_events[key] = threading.Event()
            try:
                self.pool.submit(self._run, key, record, body, submit)
            except Exception:
                self.live.discard(key)
                self.cancel_events.pop(key, None)
                raise
            return dict(record)

    def cancel(self, key):
        with self.lock:
            record = self.status(key)
            if key not in self.live or record['state'] in ('COMPLETED', 'FAILED', 'CANCELLED', 'INTERRUPTED'):
                return record
            self.cancel_events[key].set()
            record.update(state='CANCELLING', stage='cancelling', updated_utc=utc_now())
            atomic_json(self.path(key), record)
            return dict(record)

    def _run(self, key, record, body, submit):
        event = self.cancel_events[key]
        def check():
            if event.is_set():
                raise InterruptedError('Підготовку запуску перервано.')
        def update(state, stage, **detail):
            with self.lock:
                check()
                record.update(state=state, stage=stage, updated_utc=utc_now(), **detail)
                atomic_json(self.path(key), record)
        try:
            update('VALIDATING', 'coverage')
            submit(body, batch=key, cancelled=event.is_set,
                   progress=lambda stage, **kw: update('SUBMITTING', stage, **kw))
            update('COMPLETED', 'done', batch_id=key)
        except Exception as exc:
            with self.lock:
                if not event.is_set():
                    if self.recover(key):
                        update('COMPLETED', 'done', batch_id=key)
                    else:
                        update('FAILED', 'failed', error=str(getattr(exc, 'detail', exc)))
                    return
            try:
                self.cancel_partial(key)
                detail = {}
            except Exception as cleanup_error:
                detail = {'error': str(cleanup_error)}
            with self.lock:
                record.update(state='CANCELLED', stage='cancelled', updated_utc=utc_now(), **detail)
                atomic_json(self.path(key), record)
        finally:
            with self.lock:
                self.live.discard(key)
                self.cancel_events.pop(key, None)

    def close(self):
        with self.lock:
            self.closed = True
        self.pool.shutdown(wait=True)
