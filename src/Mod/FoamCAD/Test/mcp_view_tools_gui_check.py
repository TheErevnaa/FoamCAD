# SPDX-License-Identifier: LGPL-2.1-or-later
"""MCP plan P4 verify (ADR-MCP-001): the view_* tools over the real stdio MCP, attached live.

Run with ``Distribution/gui_evidence.py --script Test/mcp_view_tools_gui_check.py --timeout 900`` (BUG-2524: gui_evidence's limit).

An MCP server process attaches to a throwaway document of this window. For
each view tool call a view_capture before and after (camera current, no fit)
must differ, the tool's reported state must show the change, the call must be
a VIEW session event, and the session revision and the document's undo
history must not move. Detached, every view tool is refused.
"""
import hashlib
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

failed = []
passed = [0]
jobs = queue.Queue()
records = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    records.append({'check': label, 'pass': bool(ok)})
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def on_gui(callback):
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=600)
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
        self.folder = folder
        self.log = (folder / 'server.log').open('w', encoding='utf-8')
        self.process = subprocess.Popen([python_interpreter(), '-c', bootstrap, '--checkpoints',
                                         str(folder / 'mcp-checkpoints')],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'view tools', 'version': '1'}})

    def rpc(self, method, params):
        request = {'jsonrpc': '2.0', 'id': len(self.transcript) + 1, 'method': method, 'params': params}
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.replies.get(timeout=600))
        self.transcript.append({'request': request, 'response': reply})
        return reply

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
        (self.folder / 'transcript.json').write_text(json.dumps(self.transcript, indent=1), encoding='utf-8')


def scenario(folder):
    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    client = Client(folder)
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    shots = [0]

    def capture():
        shots[0] += 1
        path = folder / ('shot%02d.png' % shots[0])
        value, error = client.tool('view_capture', path=str(path), view='current', fit=False, width=480, height=360)
        if error or not path.exists():
            return None, value
        return hashlib.sha1(path.read_bytes()).hexdigest(), path.name

    try:
        created, error = client.tool('document_create', name='LiveView', pid=os.getpid())
        check(not error and created.get('session_id'), 'document_create returns a live session (%s)' % created)
        name = created['document']
        client.tool('session_attach', session_id=created['session_id'])

        def execute(op, **params):
            revision = client.tool('session_status')[0]['revision']
            value, error = client.tool('session_execute', operation_id=op, params=encode(params),
                                       expected_revision=revision)
            ok = not error and value.get('ok')
            check(ok, '%s commits (%s)' % (op, 'ok' if ok else json.dumps(value)[:300]))

        execute('CAD.PRIMITIVE.CREATE', kind='box', name='ViewBox', length=mm(40), width=mm(20), height=mm(10))
        execute('SEM.SURFACE.CREATE', name='Lid', members=['ViewBox.Face6'])
        state0 = client.tool('view_set', camera='iso', fit='all')[0].get('state', {})
        revision = client.tool('session_status')[0]['revision']
        undo = on_gui(lambda: list(App.getDocument(name).UndoNames))

        def live_events():
            from Gui import agent_session
            return on_gui(lambda: [e for e in agent_session._LIVE[name].service.get_events()
                                   if e['event_type'] == 'VIEW'])

        calls = [
            ('view_set', {'camera': 'front'}, lambda s: s['camera']['orientation'] != state0['camera']['orientation']),
            ('view_set', {'camera': 'top', 'fit': 'all'}, None),
            ('view_set', {'zoom': 2.0}, None),
            ('view_set', {'rotate': 45}, None),
            ('view_set', {'camera': 'iso', 'fit': 'objects', 'objects': ['ViewBox']}, None),
            ('view_set', {'align_to': 'ViewBox.Face6'}, None),
            ('view_set', {'camera': 'dimetric', 'fit': 'all'}, None),
            ('view_style', {'style': 'wireframe'}, lambda s: s['style'] == 'Wireframe'),
            ('view_style', {'style': 'hidden_line'}, lambda s: s['style'] == 'Hidden Line'),
            ('view_style', {'style': 'points'}, lambda s: s['style'] == 'Point'),
            ('view_style', {'style': 'shaded'}, lambda s: s['style'] == 'Shaded'),
            ('view_style', {'translucent': True}, None),
            ('view_style', {'translucent': False, 'style': 'flat_lines'}, lambda s: s['style'] == 'Flat Lines'),
            ('view_overlay', {'axes': True}, lambda s: s['axes']),
            ('view_overlay', {'bounding_box': True}, None),
            ('view_overlay', {'grid': True}, lambda s: s['grid']),
            ('view_overlay', {'grid': False, 'axes': False, 'bounding_box': False},
             lambda s: not s['grid'] and not s['axes']),
            ('view_regions', {'show_unassigned': True}, lambda s: 'show-unassigned' in s['regions']),
            ('view_regions', {'color_by_region': True}, lambda s: 'color-by-region' in s['regions']),
            ('view_regions', {'restore': True}, lambda s: not s['regions']),
            ('view_section', {'enabled': True, 'point': [20, 10, 5], 'normal': [1, 0, 0]}, lambda s: s['section']),
            ('view_section', {'enabled': False}, lambda s: not s['section']),
        ]
        for tool, args, expect in calls:
            before, info = capture()
            value, error = client.tool(tool, **args)
            after, info_after = capture()
            label = '%s %s' % (tool, json.dumps(args))
            if error:
                check(False, '%s applies (%s)' % (label, json.dumps(value)[:300]))
                continue
            state = value.get('state', {})
            check(before is not None and after is not None and before != after,
                  '%s: the capture after differs from the one before (%s -> %s)' % (label, info, info_after))
            if expect is not None:
                check(bool(expect(state)), '%s: the reported view state shows it (%s)'
                      % (label, json.dumps({k: state.get(k) for k in ('style', 'axes', 'grid', 'section', 'regions')})))
            check(value.get('revision') == revision, '%s: the reply names the unchanged revision' % label)

        events = live_events()
        check(len(events) >= len(calls) + 1 and all(e['revision'] == revision for e in events),
              '%d VIEW session events, all at revision %s' % (len(events), revision))
        check(client.tool('session_status')[0]['revision'] == revision, 'the session revision did not move')
        check(on_gui(lambda: list(App.getDocument(name).UndoNames)) == undo,
              'the document undo history did not change')

        shot = folder / 'setup.png'
        value, error = client.tool('view_capture', path=str(shot), setup={'view_set': {'camera': 'right', 'fit': 'all'},
                                                                         'view_style': {'style': 'wireframe'}})
        check(not error and shot.exists() and len(value.get('setup', [])) == 2,
              'view_capture setup applies view_set and view_style first (%s)' % json.dumps(value)[:300])
        client.tool('view_style', style='as_is')

        client.tool('session_detach')
        for tool, args, _ in calls[:1] + calls[7:8] + calls[13:14] + calls[17:18] + calls[20:21]:
            value, error = client.tool(tool, **args)
            check(error and 'no GUI session is attached' in json.dumps(value),
                  'detached, %s is refused (%s)' % (tool, json.dumps(value)[:160]))
    finally:
        client.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    Gui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(tempfile.mkdtemp(prefix='view-tools-'))
    print('FOLDER: ' + str(folder), flush=True)
    errors = []
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder), daemon=True)
    worker.start()
    deadline = time.monotonic() + 800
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
    check(not worker.is_alive(), 'the scenario finished within 800 s')
    for error in errors:
        check(False, 'the scenario raised %r' % error)
    for leftover in [d for d in App.listDocuments() if d.startswith('LiveView')]:
        App.closeDocument(leftover)
    (folder / 'results.json').write_text(json.dumps({'passed': passed[0], 'failed': len(failed), 'checks': records},
                                                    indent=1), encoding='utf-8')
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
