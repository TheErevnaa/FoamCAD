# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2540: notifications/cancelled stops a running 400-child CAD.BATCH, attached live, and rolls it back.

Run with ``Distribution/gui_evidence.py --script Test/mcp_batch_cancel_gui_check.py --timeout 600``.

An MCP server process (the one agents launch) attaches to a document of this window, as
mcp_live_matrix_gui_check does. A 400-child CAD.BATCH is sent through session_execute and
notifications/cancelled follows it after 0.3 s, 1.0 s and 2.0 s, and once while the GUI thread adopts the
worker's finished result (the window the live matrix hit; one batch each). Every one must
answer CANCELLED with CANCELLATION_COMPLETE and leave the objects, the undo history and the session
revision as they were. Each row also prints where the batch was when the cancel arrived (queued,
running in a worker, or being adopted on the GUI thread) and how long the GUI thread took to answer.
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

import FoamApp as App
from PySide6 import QtTest, QtWidgets

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter  # noqa: E402

DEADLINE_S = 500
DELAYS = (0.3, 1.0, 2.0, None)  # None: while the GUI thread adopts the worker's result
failed = []
passed = [0]
jobs = queue.Queue()


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def on_gui(callback):
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=300)
    if not ok:
        raise value
    return value


def foamcad_bin():
    home = Path(App.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(home / 'bin')


class Client:
    def __init__(self, folder):
        bootstrap = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                     f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        self.log = (folder / 'server.log').open('w', encoding='utf-8')
        self.process = subprocess.Popen([python_interpreter(), '-c', bootstrap, '--checkpoints',
                                         str(folder / 'mcp-checkpoints')],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.next_id = 0
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'batch cancel', 'version': '1'}})

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + '\n')
        self.process.stdin.flush()

    def rpc(self, method, params):
        self.next_id += 1
        self.send({'jsonrpc': '2.0', 'id': self.next_id, 'method': method, 'params': params})
        return json.loads(self.replies.get(timeout=300))

    def tool(self, tool_name, /, **arguments):
        reply = self.rpc('tools/call', {'name': tool_name, 'arguments': arguments})
        if 'error' in reply:
            return reply['error'], True
        return reply['result']['structuredContent'], reply['result'].get('isError', False)

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=20)
        self.log.close()


def objects(client):
    return {o['id'] for o in client.tool('document_inspect')[0]['objects']}


def where(name):
    """Where the batch is, read without the GUI thread (plain attribute reads)."""
    try:
        from Gui import job_host
        entry = job_host.host().entries.get(name)
        if entry is None:
            return 'no scheduler lane'
        sched = entry.scheduler
        queued = [t.command.command_id for t in list(sched._queue)]
        running = [(t.command.command_id, t.kind, t.receipt.state) for t in list(sched._running)]
        return 'queued=%s running=%s' % (queued, running)
    except Exception as exc:  # noqa: BLE001 - diagnostics only
        return 'unreadable: %r' % exc


def scenario(folder):
    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    client = Client(folder)
    try:
        created, error = client.tool('document_create', name='LiveCancel', pid=os.getpid())
        check(not error and created.get('session_id'), 'document_create returns a live session')
        name = created['document']
        client.tool('session_attach', session_id=created['session_id'])
        undo = lambda: on_gui(lambda: App.getDocument(name).UndoCount)  # noqa: E731
        for delay in DELAYS:
            revision = client.tool('session_status')[0]['revision']
            before, undo_before = objects(client), undo()
            tag = 'adopt' if delay is None else 'd%d' % int(delay * 1000)
            when = 'while adopting' if delay is None else 'after %.1f s' % delay
            slow = [{'id': 's%d' % i, 'operation': 'CAD.PRIMITIVE.CREATE',
                     'params': {'kind': 'box', 'name': '%s_%d' % (tag, i), 'length': mm(5), 'width': mm(5),
                                'height': mm(5 + i % 7)}} for i in range(400)]
            client.next_id += 1
            rpc_id = client.next_id
            started = time.perf_counter()
            client.send({'jsonrpc': '2.0', 'id': rpc_id, 'method': 'tools/call', 'params': {
                'name': 'session_execute', 'arguments': {'operation_id': 'CAD.BATCH',
                                                         'params': encode({'steps': slow}),
                                                         'expected_revision': revision,
                                                         'request_id': 'cancel-%s' % tag}}})
            if delay is None:
                # BUG-2540: the window the live matrix hit -- the worker has reported and the GUI thread is adopting
                # the 400 objects (the task has left the scheduler's running list, the reply has not come)
                seen = False
                while time.perf_counter() - started < 120:
                    state = where(name)
                    seen = seen or 'CAD.BATCH' in state
                    if seen and 'CAD.BATCH' not in state:
                        break
                    time.sleep(0.002)
            else:
                time.sleep(delay)
            at_cancel = where(name)
            cancelled_at = time.perf_counter()
            client.send({'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                         'params': {'requestId': rpc_id, 'reason': 'batch cancel check'}})
            ping = time.perf_counter()
            on_gui(lambda: None)
            ping = time.perf_counter() - ping
            reply = json.loads(client.replies.get(timeout=300))
            answered = time.perf_counter()
            value = reply.get('result', {}).get('structuredContent', {})
            codes = [e.get('code') for e in value.get('errors', [])]
            print('  cancel %s: batch was %s; GUI thread answered in %.2f s; reply %.2f s after the '
                  'cancel (%.2f s in all); timings %s' % (when, at_cancel, ping, answered - cancelled_at,
                                                          answered - started, value.get('timings')), flush=True)
            check(value.get('status') == 'CANCELLED' and 'CANCELLATION_COMPLETE' in codes,
                  'cancel %s stops the 400-child CAD.BATCH (%s %s: %s)'
                  % (when, value.get('status'), codes, str(value.get('message'))[:160]))
            check(objects(client) == before and undo() == undo_before
                  and client.tool('session_status')[0]['revision'] == revision,
                  'cancel %s rolls the batch back: objects, undo history and revision unchanged' % when)
        client.tool('document_close', name=name, discard_unsaved=True)
    finally:
        client.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    Gui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(tempfile.mkdtemp(prefix='batch-cancel-'))
    print('FOLDER: ' + str(folder), flush=True)
    errors = []
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder), daemon=True)
    worker.start()
    deadline = time.monotonic() + DEADLINE_S
    while worker.is_alive() and time.monotonic() < deadline:
        try:
            callback, done = jobs.get_nowait()
            try:
                done.put((True, callback()))
            except Exception as exc:
                done.put((False, exc))
        except queue.Empty:
            pass
        QtWidgets.QApplication.processEvents()
        QtTest.QTest.qWait(20)
    check(not worker.is_alive(), 'the scenario finished within %d s' % DEADLINE_S)
    for error in errors:
        check(False, 'the scenario raised %r' % error)
    for leftover in [d for d in App.listDocuments() if d.startswith('LiveCancel')]:
        App.closeDocument(leftover)
    print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


def _guard(errors, function, *args):
    try:
        function(*args)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        errors.append(exc)


run()
