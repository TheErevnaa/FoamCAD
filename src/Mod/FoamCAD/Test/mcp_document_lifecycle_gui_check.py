# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-52 / gate P5: save, close and reopen over the real stdio MCP in a live window.

Run with ``Distribution/gui_evidence.py --script Test/mcp_document_lifecycle_gui_check.py``.

An MCP server process (the one agents launch) drives this window's app
endpoint while the GUI thread keeps serving it. On a throwaway document,
attached the whole time, it checks:

- close without save/discard, save of a never-saved document, save to a
  missing folder and close of an unknown document are refused, and the
  session stays attached;
- save returns the real file path and the session's revision; a retried
  save returns the same; a stale revision is refused;
- Save As writes the new file, keeps the old one, and the checkpoint
  follows the document beside the new file;
- a failed save or Save As (target file locked) is a structured error and
  never closes the document or detaches the session;
- close with discard_unsaved closes without saving and detaches; reopen
  finds the last saved model, and a retried open finds it open.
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

failed = []
jobs = queue.Queue()


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def on_gui(callback):
    """Run *callback* on the GUI thread (the loop in run() serves it) and return its value."""
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=120)
    if not ok:
        raise value
    return value


def foamcad_bin():
    home = Path(App.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(home / 'bin')


def scenario(folder):
    from foamcad.agent.codec import encode
    from foamcad.agent.examples import box
    bootstrap = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                 f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
    log = (folder / 'server.log').open('w', encoding='utf-8')
    process = subprocess.Popen([python_interpreter(), '-c', bootstrap, '--checkpoints', str(folder / 'mcp-checkpoints')],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)
    replies = queue.Queue()
    threading.Thread(target=lambda: [replies.put(line) for line in process.stdout], daemon=True).start()
    transcript = []

    def tool(tool_name, **arguments):
        request = {'jsonrpc': '2.0', 'id': len(transcript) + 1, 'method': 'tools/call',
                   'params': {'name': tool_name, 'arguments': arguments}}
        process.stdin.write(json.dumps(request) + '\n')
        process.stdin.flush()
        reply = json.loads(replies.get(timeout=120))
        transcript.append({'request': request, 'response': reply})
        return reply['result']['structuredContent'], reply['result'].get('isError', False)

    def refused(tool_name, code, label, **arguments):
        value, error = tool(tool_name, **arguments)
        check(error and value.get('code') == code, '%s is refused with %s (%s)' % (label, code, value.get('code')))

    def attached():
        value, _ = tool('session_status')
        return value.get('attached') is True

    def execute(alias, revision):
        step = box(alias, (10, 10, 10), (len(alias) * 15, 0, 0))
        return tool('session_execute', operation_id=step.command_id, params=encode(step.params),
                    expected_revision=revision, request_id='sm52-' + alias)

    pid = os.getpid()
    try:
        process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 0, 'method': 'initialize', 'params': {
            'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'sm52', 'version': '1'}}}) + '\n')
        process.stdin.flush()
        replies.get(timeout=120)

        created, error = tool('document_create', name='Sm52Life', pid=pid)
        check(not error and created['document'] == 'Sm52Life' and created['session_id'],
              'document_create names the document and returns its session (%s)' % created)
        name = created['document']
        tool('session_attach', session_id=created['session_id'])
        revision = tool('session_status')[0]['revision']
        value, error = execute('B', revision)
        check(not error and value.get('ok'), 'session_execute adds a box to the attached document')
        checkpoint = on_gui(lambda: _checkpoint(name))['id']

        refused('document_close', 'INVALID_INPUT', 'close without save or discard')
        refused('document_save', 'INVALID_INPUT', 'save of a never-saved document without a path')
        refused('document_save', 'MISSING_REFERENCE', 'save into a missing folder', path=str(folder / 'no' / 'x.FCStd'))
        refused('document_close', 'MISSING_REFERENCE', 'close of an unknown document', document='Nope',
                discard_unsaved=True)
        check(attached(), 'after every refusal the session is still attached')

        one, two = folder / 'one.FCStd', folder / 'two.FCStd'
        saved, error = tool('document_save', path=str(one))
        status = tool('session_status')[0]
        check(not error and Path(saved['file_path']) == one and one.is_file(),
              'save writes and returns the real path (%s)' % saved.get('file_path'))
        check(saved.get('revision') == status['revision'] and saved['document'] == name,
              'save returns the document and its session revision (%s / %s)' % (saved.get('revision'), status['revision']))
        again, error = tool('document_save', path=str(one))
        check(not error and again == saved, 'a retried save returns the same result')

        value, error = execute('BB', status['revision'])
        check(not error and value.get('ok'), 'a second box after the first save')
        stale, error = execute('BBB', status['revision'])
        codes = [e.get('code') for e in stale.get('errors', [])]
        check(not stale.get('ok') and codes == ['STALE_REVISION'], 'a stale expected_revision is refused (%s)' % codes)

        old_one = one.read_bytes()
        saved_as, error = tool('document_save', path=str(two))
        check(not error and Path(saved_as['file_path']) == two and two.is_file(),
              'Save As writes the new file (%s)' % saved_as.get('file_path'))
        check(one.read_bytes() == old_one, 'Save As leaves the old file as it was')
        copied = sorted(p.name for p in (folder / 'two.workflow' / 'checkpoints').glob('*.foamcad')) \
            if (folder / 'two.workflow' / 'checkpoints').is_dir() else []
        check(checkpoint + '.foamcad' in copied, 'the checkpoint follows Save As beside the new file (%s)' % copied)

        value, error = execute('BBBB', tool('session_status')[0]['revision'])
        check(not error and value.get('ok'), 'a third box, left unsaved')
        two_bytes = two.read_bytes()
        with open(two, 'rb'):  # held open: Windows refuses to replace it
            value, error = tool('document_close', save=True)
        check(error and value.get('code') == 'EXPORT_FAILURE', 'close with save onto a locked file fails (%s)'
              % value.get('code'))
        check(attached() and on_gui(lambda: name in App.listDocuments()),
              'the failed save neither closed the document nor detached the session')
        with open(one, 'rb'):
            value, error = tool('document_save', path=str(one))
        check(error and value.get('code') == 'EXPORT_FAILURE', 'Save As onto a locked file fails (%s)'
              % value.get('code'))
        check(attached() and on_gui(lambda: name in App.listDocuments()), 'still open and attached after it')
        named = on_gui(lambda: (App.getDocument(name).FileName, App.getDocument(name).Label))
        check(Path(named[0]) == two and named[1] == 'two',
              'the failed Save As left the document named for its last good save (%s)' % (named,))

        closed, error = tool('document_close', discard_unsaved=True)
        check(not error and closed['closed'] and not closed['saved'] and Path(closed['file_path']) == two,
              'close with discard_unsaved closes without saving (%s)' % closed)
        check(not attached() and on_gui(lambda: name not in App.listDocuments()),
              'the closed document is gone and the session detached')
        check(two.read_bytes() == two_bytes, 'discarding left the saved file untouched')

        opened, error = tool('document_open', path=str(two), pid=pid)
        check(not error and opened['opened'] and opened['session_id'], 'document_open reopens the saved file')
        tool('session_attach', session_id=opened['session_id'])
        boxes = [o for o in tool('document_inspect')[0]['objects'] if o.get('solids') == 1]
        check(len(boxes) == 2, 'the reopened model is the last save: two boxes (%d)' % len(boxes))
        retried, error = tool('document_open', path=str(two), pid=pid)
        check(not error and not retried['opened'] and retried['document'] == opened['document'],
              'a retried open finds the open document')
        closed, error = tool('document_close', discard_unsaved=True)
        check(not error and closed['closed'], 'the reopened document closes')
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=20)
        log.close()
        (folder / 'transcript.json').write_text(json.dumps(transcript, indent=1), encoding='utf-8')


def _checkpoint(name):
    from foamcad.agent.workflow import WorkflowService
    from Gui.agent_session import _LIVE
    return WorkflowService(_LIVE[name].facade, follow_document=True).checkpoint('SM-52')


def run():
    from Gui import agent_session
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(tempfile.mkdtemp(prefix='sm52-'))
    print('FOLDER: ' + str(folder), flush=True)
    errors = []
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder), daemon=True)
    worker.start()
    deadline = time.monotonic() + 600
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
    check(not worker.is_alive(), 'the scenario finished within 600 s')
    for error in errors:
        check(False, 'the scenario raised %r' % error)
    for leftover in ('Sm52Life', 'two'):
        if leftover in App.listDocuments():
            App.closeDocument(leftover)
    print('SUMMARY: %d failed' % len(failed), flush=True)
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
