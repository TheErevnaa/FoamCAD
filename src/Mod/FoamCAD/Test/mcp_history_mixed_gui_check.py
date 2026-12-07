# SPDX-License-Identifier: LGPL-2.1-or-later
"""MCP plan P3 and P7 verify, over the real stdio MCP, attached live (ADR-MCP-002, D4).

Run with ``Distribution/gui_evidence.py --script Test/mcp_history_mixed_gui_check.py --timeout 900`` (BUG-2524: gui_evidence's limit).

P3: the agent makes 3 edits, undoes 2, redoes 1 and saves; the session
revision, the document objects and the GUI undo stack agree. A native edit on
top makes the agent's undo refuse, and so does a native Undo; the agent's own
next step can be undone again. DOC.REVERT reloads the saved file.

P7: an agent proposal of SEM.AUTO_GROUP never commits until Confirm is pressed
in the Agent Proposals dock; a confirmed one commits exactly once; one whose
model moved is stale; a rejected one never runs.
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
                                'clientInfo': {'name': 'history mixed', 'version': '1'}})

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


def history(client, folder, name):
    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    document = lambda: App.getDocument(name)  # noqa: E731
    revision = lambda: client.tool('session_status')[0]['revision']  # noqa: E731

    def execute(op, mode='execute', **params):
        return client.tool('session_execute', operation_id=op, params=encode(params), expected_revision=revision(),
                           mode=mode)

    def gui_state():
        def read():
            doc = document()
            return {'objects': sorted(o.Name for o in doc.Objects if o.TypeId.startswith('Part::')),
                    'undo': list(doc.UndoNames), 'redo': list(doc.RedoNames)}
        return on_gui(read)

    def facade_head():
        from Gui import agent_session
        return on_gui(lambda: str(agent_session._LIVE[name].facade.head))

    revisions = [revision()]
    for index in (1, 2, 3):
        value, error = execute('CAD.PRIMITIVE.CREATE', kind='box', name='H%d' % index, length=mm(10 * index),
                               width=mm(10), height=mm(10))
        check(not error and value.get('ok'), 'agent edit %d commits (%s)' % (index, value.get('message', value)))
        revisions.append(value.get('after_revision'))
    state = gui_state()
    check(state['objects'] == ['H1', 'H2', 'H3'] and len(state['undo']) >= 3,
          'after 3 edits: objects %s, undo stack %s' % (state['objects'], state['undo'][:4]))
    label = state['undo'][0]

    planned, error = execute('DOC.HISTORY.UNDO', mode='dry_run')
    check(not error and planned.get('ok') and planned.get('status') == 'PLANNED' and revision() == revisions[3]
          and gui_state()['objects'] == ['H1', 'H2', 'H3'],
          'a dry-run undo is ok and changes nothing (%s)' % planned.get('message'))

    for expected in (revisions[2], revisions[1]):
        value, error = execute('DOC.HISTORY.UNDO')
        check(not error and value.get('ok') and value.get('after_revision') == expected,
              'agent undo moves the head to %s (%s)' % (expected, value.get('message')))
    value, error = execute('DOC.HISTORY.REDO')
    check(not error and value.get('ok') and value.get('after_revision') == revisions[2],
          'agent redo moves the head to %s (%s)' % (revisions[2], value.get('message')))
    path = folder / 'history.FCStd'
    value, error = execute('DOC.SAVE_AS', path=str(path))
    check(not error and value.get('ok') and path.exists(), 'DOC.SAVE_AS writes %s (%s)' % (path.name, value.get('message')))
    value, error = execute('DOC.SAVE')
    check(not error and value.get('ok') and value.get('after_revision') == value.get('before_revision'),
          'DOC.SAVE saves and creates no revision (%s)' % value.get('message'))

    state = gui_state()
    check(revision() == revisions[2] and facade_head() == revisions[2],
          'session revision and facade head agree on %s' % revisions[2])
    check(state['objects'] == ['H1', 'H2'], 'the document has H1 and H2 (%s)' % state['objects'])
    check(state['undo'][:2] == [label, label] and state['redo'][:1] == [label],
          'the GUI undo stack has the 2 agent steps on top and 1 to redo (undo %s, redo %s)'
          % (state['undo'][:3], state['redo'][:2]))

    def native_move():
        doc = document()
        doc.openTransaction('Native move')
        placement = doc.getObject('H1').Placement
        placement.Base.x += 5
        doc.getObject('H1').Placement = placement
        doc.commitTransaction()
        doc.recompute()
    on_gui(native_move)
    value, error = execute('DOC.HISTORY.UNDO')
    text = json.dumps(value)
    check(not value.get('ok') and 'ADR-MCP-002' in text, 'with a native edit on top the agent undo refuses (%s)'
          % value.get('message', text)[:240])
    check(on_gui(lambda: round(document().getObject('H1').Placement.Base.x, 6)) == 5.0
          and gui_state()['objects'] == ['H1', 'H2'], 'the refused undo left the native edit and H2 in place')

    import FoamGui as Gui
    on_gui(lambda: (App.setActiveDocument(name), Gui.runCommand('Std_Undo')))
    check(on_gui(lambda: round(document().getObject('H1').Placement.Base.x, 6)) == 0.0,
          'a native Undo undid the native move')
    value, error = execute('DOC.HISTORY.UNDO')
    check(not value.get('ok'), 'after a native Undo the agent undo refuses too (%s)' % value.get('message', '')[:240])
    value, error = execute('DOC.HISTORY.REDO')
    check(not value.get('ok'), 'and the agent redo refuses (%s)' % value.get('message', '')[:240])

    value, error = execute('CAD.PRIMITIVE.CREATE', kind='box', name='H4', length=mm(5), width=mm(5), height=mm(5))
    top = value.get('after_revision')
    value, error = execute('DOC.HISTORY.UNDO')
    check(value.get('ok') and 'H4' not in gui_state()['objects'] and revision() != top,
          "the agent's own next step can be undone again (%s)" % value.get('message'))

    value, error = execute('DOC.REVERT', discard_unsaved=False)
    check(not value.get('ok') and 'discard_unsaved' in json.dumps(value), 'DOC.REVERT refuses without discard_unsaved')
    on_gui(native_move)
    before = revision()
    value, error = execute('DOC.REVERT', discard_unsaved=True)
    check(value.get('ok') and value.get('after_revision') != before, 'DOC.REVERT commits a new revision (%s)'
          % value.get('message'))
    check(gui_state()['objects'] == ['H1', 'H2']
          and on_gui(lambda: round(document().getObject('H1').Placement.Base.x, 6)) == 0.0,
          'after the revert the document is the saved one (H1 unmoved, H2)')
    status, error = client.tool('session_status')
    check(not error and status.get('revision') == value.get('after_revision'),
          'the attached live session survives the revert (NEW-13) (%s)' % json.dumps(status)[:200])
    value, error = execute('DOC.RECOMPUTE')
    check(value.get('ok') and value.get('after_revision') == value.get('before_revision'),
          'DOC.RECOMPUTE with nothing touched creates no revision (%s)' % value.get('message'))


def proposals(client, name):
    from Gui import agent_proposals, agent_session
    revision = lambda: client.tool('session_status')[0]['revision']  # noqa: E731

    def journal_count(op):
        return on_gui(lambda: sum(1 for e in agent_session._LIVE[name].facade.journal
                                  if e.command_id == op and e.status in ('COMMITTED', 'REQUIRES_REVIEW')))

    value, error = client.tool('session_execute', operation_id='SEM.AUTO_GROUP', params={'target': 'H1'},
                               expected_revision=revision())
    check(not value.get('ok') and 'proposal_submit' in json.dumps(value),
          'the agent cannot execute SEM.AUTO_GROUP and is pointed to proposal_submit')

    head = revision()
    proposal, error = client.tool('proposal_submit', operation_id='SEM.AUTO_GROUP', params={'target': 'H1'},
                                  expected_revision=head, rationale='group the faces of H1')
    check(not error and proposal.get('status') == 'pending', 'proposal_submit queues a pending proposal (%s)'
          % json.dumps(proposal)[:300])
    pid = proposal.get('proposal_id', '')
    time.sleep(1.0)
    check(revision() == head and journal_count('SEM.AUTO_GROUP') == 0
          and client.tool('proposal_status', proposal_id=pid)[0].get('status') == 'pending',
          'without a confirmation nothing commits')

    def dock_state():
        from PySide6 import QtWidgets as W
        dock = agent_proposals._find_dock()
        table = dock.findChild(W.QTableWidget, 'FoamCADAgentProposalsTable') if dock else None
        return {'visible': bool(dock and dock.isVisible()),
                'rows': [table.item(r, 0).text() for r in range(table.rowCount())] if table else []}
    state = on_gui(dock_state)
    check(state['visible'] and pid in state['rows'], 'the Agent Proposals dock shows it (%s)' % state)

    def click(button_name, proposal_id):
        from PySide6 import QtCore, QtWidgets as W
        dock = agent_proposals._find_dock()
        table = dock.findChild(W.QTableWidget, 'FoamCADAgentProposalsTable')
        for row in range(table.rowCount()):
            if table.item(row, 0).text() == proposal_id:
                table.selectRow(row)
        button = dock.findChild(W.QPushButton, button_name)
        enabled = button.isEnabled()
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        detail = dock.findChild(W.QLabel, 'FoamCADAgentProposalsDetail').text()
        return enabled, detail

    enabled, detail = on_gui(lambda: click('FoamCADAgentProposalsConfirm', pid))
    status = client.tool('proposal_status', proposal_id=pid)[0]
    committed = status.get('result', {}).get('new_revision', '')
    check(enabled and status.get('status') == 'committed' and committed and revision() == committed,
          'Confirm in the dock commits it, as the user, at %s (%s; %s)' % (committed, status.get('status'), detail))
    check(journal_count('SEM.AUTO_GROUP') == 1, 'exactly one SEM.AUTO_GROUP entry in the journal')
    enabled, detail = on_gui(lambda: click('FoamCADAgentProposalsConfirm', pid))
    try:
        on_gui(lambda: agent_proposals.confirm(pid))
        again = 'ran'
    except Exception as exc:  # noqa: BLE001
        again = str(exc)
    check(not enabled and 'at most once' in again and journal_count('SEM.AUTO_GROUP') == 1
          and revision() == committed, 'a second Confirm runs nothing (button disabled; %s)' % again)

    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    section, error = client.tool('proposal_submit', operation_id='DIRECT.SECTION_EDIT',
                                 params=encode({'base': 'H2', 'axis': 'X', 'offset': Quantity(5, 'mm')}),
                                 expected_revision=revision(), rationale='cut H2 at x=5')
    check(not error and section.get('status') == 'pending', 'a DIRECT.SECTION_EDIT proposal is pending (%s)'
          % json.dumps(section)[:300])
    sid = section.get('proposal_id', '')
    client.tool('session_execute', operation_id='CAD.PRIMITIVE.CREATE',
                params=encode({'kind': 'box', 'name': 'H5', 'length': Quantity(3, 'mm'), 'width': Quantity(3, 'mm'),
                               'height': Quantity(3, 'mm')}), expected_revision=revision())
    moved = revision()
    enabled, detail = on_gui(lambda: click('FoamCADAgentProposalsConfirm', sid))
    status = client.tool('proposal_status', proposal_id=sid)[0]
    check(status.get('status') == 'stale' and revision() == moved and journal_count('DIRECT.SECTION_EDIT') == 0,
          'a proposal whose model moved is stale and runs nothing (%s; %s)' % (status.get('status'), detail[:160]))

    third, error = client.tool('proposal_submit', operation_id='SEM.AUTO_GROUP', params={'target': 'H2'},
                               expected_revision=revision())
    tid = third.get('proposal_id', '')
    on_gui(lambda: click('FoamCADAgentProposalsReject', tid))
    status = client.tool('proposal_status', proposal_id=tid)[0]
    check(status.get('status') == 'rejected' and journal_count('SEM.AUTO_GROUP') == 1,
          'Reject declines a proposal without running it')

    refused, error = client.tool('proposal_submit', operation_id='SEM.REVIEW.RESOLVE', params={},
                                 expected_revision=revision())
    # The proposal_submit schema enumerates only proposable ops, so MCP refuses
    # it as a wrong argument (BUG-2817: -32602 naming the argument and the
    # accepted values); the live session refuses it as a human decision.
    check(error and refused.get('code') == -32602 and "'operation_id' must be one of" in refused.get('message', '')
          and refused.get('data', {}).get('parameter') == 'operation_id',
          'proposal_submit refuses SEM.REVIEW.RESOLVE (%s)' % json.dumps(refused)[:200])

    def propose_resolve():
        from foamcad.agent.protocol import ApiRequest
        try:
            agent_session._LIVE[name].service.propose(
                ApiRequest(operation_id='SEM.REVIEW.RESOLVE', params={}, expected_revision=''), 'check')
        except Exception as exc:  # noqa: BLE001 - the refusal is the result
            return str(exc)
        return 'not refused'
    message = on_gui(propose_resolve)
    check('human_decision' in message, 'the live session never proposes SEM.REVIEW.RESOLVE (%s)' % message[:200])


def scenario(folder):
    client = Client(folder)
    try:
        created, error = client.tool('document_create', name='LiveHistory', pid=os.getpid())
        check(not error and created.get('session_id'), 'document_create returns a live session (%s)' % created)
        name = created['document']
        client.tool('session_attach', session_id=created['session_id'])
        history(client, folder, name)
        proposals(client, name)
    finally:
        client.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    Gui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(tempfile.mkdtemp(prefix='history-mixed-'))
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
    for leftover in [d for d in App.listDocuments() if d.startswith(('LiveHistory', 'history'))]:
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
