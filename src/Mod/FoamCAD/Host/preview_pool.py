# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bounded, latest-request-wins preview jobs; never touches a CAD document."""
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import json
import os
import shutil
import stat
import sys
import threading
import time
import uuid

from .protocol import ResourceLimits, WorkerRequest
from .supervisor import Cancellation, WorkerSupervisor

#: A warm preview child exits after this long without a request, and is not
#: handed requests after its lifetime (D-02).
IDLE_SECONDS = 30
LIFETIME_SECONDS = 300
#: Wall-clock limit for one preview, enforced by the host.
PREVIEW_SECONDS = 120
#: A superseded preview may finish within this and keep its child warm;
#: past it the child is killed.
CANCEL_GRACE_SECONDS = 0.5
#: BUG-4043: the child's os.replace (MoveFileEx) still holds the renamed result open with DELETE access for a
#: moment after the new name appears; an open without FILE_SHARE_DELETE (every Python open) in that moment is a
#: sharing violation, raised as PermissionError. The host retries that only, for at most this long.
SHARING_RETRY_SECONDS = 2.0


def _when_unshared(action, seconds=SHARING_RETRY_SECONDS, step=0.005):
    """`action()`, again while it raises PermissionError and `seconds` have not passed; then the last error."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(step)


def remove_private_directory(path, root):
    """Remove only a verified private child workspace, never an arbitrary path."""
    path, root = Path(path).resolve(), Path(root).resolve()
    if path == root or root not in path.parents:
        raise ValueError('Preview cleanup escaped its private root')
    if not path.exists():
        return
    for child in path.rglob('*'):
        resolved = child.resolve()
        if path not in resolved.parents:
            raise ValueError('Preview cleanup found an external link')
    def writable_remove(function, filename, _error):
        os.chmod(filename, stat.S_IWRITE | stat.S_IREAD)
        function(filename)
    # ``onexc`` replaced the deprecated ``onerror`` in 3.12; the handler ignores its third argument.
    shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": writable_remove})


class ResultCache:
    def __init__(self, max_bytes=32 * 1024**2):
        self.max_bytes = max_bytes
        self.bytes = 0
        self.items = OrderedDict()

    def get(self, key):
        item = self.items.get(key)
        if item is None:
            return None
        self.items.move_to_end(key)
        return deepcopy(item[0])

    def put(self, key, value):
        size = len(json.dumps(value, allow_nan=False).encode('utf-8'))
        old = self.items.pop(key, None)
        if old:
            self.bytes -= old[1]
        if size > self.max_bytes:
            return
        self.items[key] = (deepcopy(value), size)
        self.bytes += size
        while self.bytes > self.max_bytes:
            _, (_, count) = self.items.popitem(last=False)
            self.bytes -= count


@dataclass
class Ticket:
    generation: int
    key: str
    cancellation: Cancellation
    submitted: float
    future: object = None


class PreviewPool:
    """A single interactive lane, bounded separately from batch job managers.

    Threads only supervise child processes and transfer JSON. All snapshot,
    result validation and display work belongs to the GUI owner thread.
    """
    def __init__(self, runner, *, cache_bytes=32 * 1024**2):
        self.runner = runner
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='FoamCAD-preview')
        self.cache = ResultCache(cache_bytes)
        self.generation = 0
        self.active = None
        self.records = deque(maxlen=256)
        self._lock = threading.Lock()
        self._closed = False

    def submit(self, key, request):
        if self._closed:
            raise RuntimeError('Preview pool is closed')
        self.cancel()
        ticket = Ticket(self.generation, key, Cancellation(), time.monotonic())
        self.active = ticket
        cached = self.cache.get(key)
        if cached is not None:
            from concurrent.futures import Future
            ticket.future = Future()
            ticket.future.set_result(cached)
            self.records.append({'event': 'cache_hit', 'generation': ticket.generation})
        else:
            ticket.future = self.executor.submit(self._run, ticket, request)
        return ticket

    def _run(self, ticket, request):
        started = time.monotonic()
        with self._lock:
            self.records.append({'event': 'worker_started', 'generation': ticket.generation})
        try:
            if ticket.cancellation.requested:
                return {'status': 'CANCELLED', 'message': 'Preview superseded'}
            return self.runner(request, ticket.cancellation)
        finally:
            with self._lock:
                self.records.append({'event': 'worker', 'generation': ticket.generation,
                                     'queue_ms': (started-ticket.submitted)*1000,
                                     'elapsed_ms': (time.monotonic()-started)*1000,
                                     'cancelled': ticket.cancellation.requested})

    def take(self, ticket, *, cache_success=True):
        """Return only a finished current generation; never block the UI."""
        if ticket is not self.active or ticket.generation != self.generation:
            return None
        if not ticket.future.done():
            return None
        try:
            result = ticket.future.result()
        except Exception as exc:
            result = {'status': 'FAILED', 'message': str(exc), 'artifacts': []}
        if cache_success and result.get('status') == 'PLANNED':
            self.cache.put(ticket.key, result)
        self.active = None
        return result

    def cancel(self):
        self.generation += 1
        if self.active is not None:
            self.active.cancellation.cancel()
            if self.active.future is not None:
                self.active.future.cancel()
            self.active = None

    def close(self, wait=False):
        self._closed = True
        self.cancel()
        self.executor.shutdown(wait=wait, cancel_futures=True)
        close = getattr(self.runner, 'close', None)
        if close is not None:
            close(wait=wait)

    def telemetry(self):
        with self._lock:
            return list(self.records)


class _Slot:
    def __init__(self, token):
        self.token = token
        self.created = self.used = time.monotonic()
        self.served = 0
        self.cancellation = Cancellation()  # kills the child
        self.capture = {}
        self.done = threading.Event()
        self.result = None
        self.error = None


class ContainedPreviewRunner:
    """Runs previews in contained FoamCADCmd children kept warm between requests (D-02).

    Starting FoamCADCmd and importing the kernel cost more than most previews,
    so a child imports once and then serves one request after another, each
    in its own snapshot document and facade. A superseded preview that does
    not finish within ``CANCEL_GRACE_SECONDS`` kills its child; a spare child
    is kept starting so the next request does not wait for a cold start.
    Children exit after ``IDLE_SECONDS`` unused and are retired after
    ``LIFETIME_SECONDS``.
    """
    def __init__(self, root, executable, module_path, environment=None):
        self.root = Path(root)
        self.executable = Path(executable)
        self.module_path = Path(module_path)
        self.environment = dict(environment or os.environ)
        self.events = deque(maxlen=64)
        self.event_lock = threading.Lock()
        self._warm = []
        self._slots = []
        self._closed = False

    def telemetry(self):
        with self.event_lock:
            return list(self.events)

    def _event(self, event):
        with self.event_lock:
            self.events.append(event.to_dict())

    def _spawn(self):
        slot = _Slot('preview-' + uuid.uuid4().hex)
        supervisor = WorkerSupervisor(self.root, allowed_executables=(self.executable,),
                                      base_environment=self.environment, require_os_limits=True,
                                      admission_priority=0, poll_seconds=0.25)  # BUG-2483: a cancel wakes it at once
        request = WorkerRequest(slot.token, 'interactive-preview',
                                (str(self.executable), str(self.module_path / 'Host' / 'preview_entry.py')),
                                slot.token, (), (),
                                # Limits cover the child's whole life; results
                                # are read from its tmp/ while it runs.
                                ResourceLimits(wall_seconds=LIFETIME_SECONDS+PREVIEW_SECONDS, cpu_seconds=300,
                                               memory_bytes=2*1024**3, output_bytes=64*1024**2),
                                environment={'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
                                             'FOAMCAD_PREVIEW_IDLE_SECONDS': str(IDLE_SECONDS),
                                             'FOAMCAD_PREVIEW_LIFETIME_SECONDS': str(LIFETIME_SECONDS)})

        def run():
            try:
                slot.result = self._collect(supervisor, request, slot.cancellation, slot.capture)
            except Exception as exc:  # noqa: BLE001 - re-raised on the requesting thread
                slot.error = exc
            finally:
                try:
                    remove_private_directory(self.root / slot.token, self.root)
                finally:
                    slot.done.set()
        with self.event_lock:
            self._slots = [item for item in self._slots if item[1].is_alive()]
            thread = threading.Thread(target=run, name='FoamCAD-preview-worker', daemon=True)
            self._slots.append((slot, thread))
            if self._closed:
                slot.cancellation.cancel()
        thread.start()
        return slot

    @staticmethod
    def _fresh(slot, now):
        return (not slot.done.is_set() and now-slot.used < IDLE_SECONDS-5
                and now-slot.created < LIFETIME_SECONDS-5)

    def _take(self):
        """The warm child to use next, or a new one."""
        now = time.monotonic()
        while self._warm:
            slot = self._warm.pop(0)
            if self._fresh(slot, now):
                return slot
            slot.cancellation.cancel()  # too close to its own exit to trust
        return self._spawn()

    def primed(self):
        """Whether a started child is waiting for a request."""
        now = time.monotonic()
        return any(self._fresh(slot, now) for slot in self._warm)

    def prime(self):
        """Start a child before the first request unless one is already warm."""
        if not self._closed and not self.primed():
            self._warm.append(self._spawn())

    def __call__(self, request_data, cancellation):
        result = self._serve(request_data, cancellation)
        if (isinstance(result, dict) and result.get('child_ended') and not cancellation.requested
                and not self._closed):
            # A child that ends without answering (a failed clean-up, a killed process, a store that
            # was busy) is not the preview's fault and a preview is idempotent: once more on a fresh
            # child, so the user sees the preview and not the death (BUG-316).
            retried = self._serve(request_data, cancellation)
            if isinstance(retried, dict) and retried.get('child_ended'):
                retried['worker']['attempts'] = 2
            return retried
        return result

    def _serve(self, request_data, cancellation):
        if self._closed:
            raise RuntimeError('Preview runner is closed')
        source = Path(request_data['source'])
        slot = self._take()
        workspace = self.root / slot.token
        # Hand over only once the child has imported everything and says so.
        # A preview superseded before then leaves the child warming for the
        # next one, so rapid edits do not each pay for a cold start.
        # tmp/ is the child's scratch, never a supervised output.
        while not ((workspace / 'tmp' / 'ready').is_file() or slot.done.wait(0.005)):
            if cancellation.requested:
                self._warm.insert(0, slot)
                return {'status': 'CANCELLED', 'message': 'Preview superseded', 'artifacts': []}
        number = slot.served
        result_path = workspace / 'tmp' / ('result-%d.json' % number)
        if not slot.done.is_set():
            staging = workspace / 'tmp' / ('incoming-%d' % number)
            staging.mkdir()
            for name in ('snapshot.foamcad', 'preview.json'):
                shutil.copyfile(source / name, staging / name)
            os.replace(staging, staging.with_name('request-%d' % number))  # atomic hand-over
        try:
            handed, superseded = time.monotonic(), None
            while not (result_path.is_file() or slot.done.wait(0.005)):
                now = time.monotonic()
                if superseded is None and cancellation.requested:
                    superseded = now  # the GUI has already moved on; this runs on the pool thread
                if superseded is not None and (now-superseded > CANCEL_GRACE_SECONDS or self._closed):
                    # The slot's supervisor kills the child and removes its files.
                    slot.cancellation.cancel()
                    return {'status': 'CANCELLED', 'message': 'Preview superseded', 'artifacts': []}
                if now-handed > PREVIEW_SECONDS:
                    slot.cancellation.cancel()
                    return {'status': 'FAILED', 'message': 'Background preview exceeded its time limit.',
                            'artifacts': []}
            try:
                if result_path.stat().st_size > 64*1024**2:
                    raise ValueError('Preview result exceeds the display transfer limit')
                result = json.loads(_when_unshared(lambda: result_path.read_text(encoding='utf-8')))
                _when_unshared(result_path.unlink)
            except FileNotFoundError:  # the child ended without answering
                slot.done.wait()
                if slot.error is not None:
                    raise slot.error
                return slot.result
            except Exception:
                slot.cancellation.cancel()  # do not trust this child again
                raise
            slot.served, slot.used = number + 1, time.monotonic()
            self._warm.insert(0, slot)
            if cancellation.requested:
                return {'status': 'CANCELLED', 'message': 'Preview superseded', 'artifacts': []}
            result['worker'] = {'token': slot.token, 'request': number,
                                'admission': slot.capture.get('admission', {})}
            return result
        finally:
            # Only now: a child starting beside a preview slows that preview.
            if not any(other is not slot for other in self._warm):
                self._warm.append(self._spawn())  # the next request never waits for a cold start

    def close(self, wait=False):
        with self.event_lock:
            self._closed = True
            slots = list(self._slots)
        for slot, _thread in slots:
            slot.cancellation.cancel()
        if wait:
            for _slot, thread in slots:
                thread.join()

    def _collect(self, supervisor, request, cancellation, capture):
        """The record of a child that ended without answering its request."""
        outcome = supervisor.run(request, source_root=self.root, cancellation=cancellation,
                                 capture=capture, on_event=self._event)
        record = outcome.to_dict()
        record['usage'] = supervisor.last_usage.to_dict()
        record['admission'] = capture.get('admission', {})
        record['log_tail'] = {key: (value.decode('utf-8', errors='replace') if isinstance(value, bytes)
                                    else str(value))[-8000:] for key, value in capture.items()}
        message = 'Background preview did not complete; inspect performance diagnostics.'
        why = self._why(request, record)
        if why:
            message = message[:-1] + ' (' + why + ').'
        return {'status': 'CANCELLED' if cancellation.requested else 'FAILED',
                'message': message, 'child_ended': True,
                'artifacts': [], 'worker': record}

    def _why(self, request, record):
        """The child's own last error line, else how it ended: what a failed preview is diagnosed from."""
        error = self.root / request.workspace / 'tmp' / 'error.txt'
        try:
            lines = [line.strip() for line in error.read_text(encoding='utf-8', errors='replace').splitlines()
                     if line.strip()]
            record['child_error'] = chr(10).join(lines)[-4000:]
            if lines:
                return lines[-1][:200]
        except OSError:
            pass
        detail = str(record.get('detail') or '')
        return ('worker %s, exit code %s%s' % (record.get('state'), record.get('returncode'),
                                              ': ' + detail if detail else ''))[:300]
