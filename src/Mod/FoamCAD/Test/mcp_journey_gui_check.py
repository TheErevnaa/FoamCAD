# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-31: MCP journey parity and trust cases against a live FoamCAD GUI document (agent-API lane).

Run with ``Distribution/gui_evidence.py --script Test/mcp_journey_gui_check.py`` (a GUI session is capped at 900 s).

The real stdio MCP server (``foamcad.agent.mcp``, the process agents launch) is driven as a subprocess. One client is
the headless reference route, the others attach to documents of this window (``document_create`` / ``document_open``
/ ``session_attach``) while the GUI thread keeps serving them. Nothing here is a GUI input pass: the "GUI edit" in the
stale-proposal case calls ``Gui.commands.invoke``, the entry point every toolbar button uses; Confirm/Reject are real
mouse clicks on the Agent Proposals dock buttons.

Parity (same frozen recipes, headless server vs attached GUI document): per object type, validity, solids, volume,
faces, closed-form bracket volumes, journal length, GUI UndoCount, the CFD shell box.
Trust: cancel of a heavy background cut, stale proposal after a GUI edit, two clients on one session with the same
expected_revision, save/close/reopen, checkpoint restore after a failed step.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import mm, step  # noqa: E402
from foamcad.scene.model import is_scene_object  # noqa: E402

lane = J.Lane('mcp_journey_gui')
jobs = queue.Queue()
os.environ['FOAMCAD_OFFLOAD'] = '1'  # CAD.BOOLEAN.* run in a supervised worker process (the cancel case needs one)
close = J.close


def on_gui(callback):
    """Run *callback* on the GUI thread (the loop in run() serves it)."""
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=600)
    if not ok:
        raise value
    return value


def undo_count(name):
    return on_gui(lambda: App.getDocument(name).UndoCount)


def revision(client):
    return client.tool('session_status')[0]['revision']


def attach(client, created):
    attached, error = client.tool('session_attach', session_id=created['session_id'])
    lane.check(not error, 'session_attach to %s' % created.get('document'), str(attached)[:200])
    return attached


def new_document(client, name):
    created, error = client.tool('document_create', name=name, pid=os.getpid())
    lane.check(not error and created.get('session_id'), 'document_create %s returns a live session' % name, str(created)[:200])
    return created


def inspect(client):
    return client.tool('document_inspect')[0]


def journal(client):
    """The journal entries of the attached document without the scene's (a window's new document gets a scene)."""
    return [e for e in client.tool('workflow_state')[0]['history'] if not e['command_id'].startswith('CAD.SCENE.')]


def model_names(client):
    """The objects MCP inspection lists, without the scene a new document has (PLAN-028 SC19)."""
    scene = on_gui(lambda: {o.Name for d in App.listDocuments().values() for o in d.Objects if is_scene_object(o)})
    return sorted(o['id'] for o in inspect(client)['objects'] if o['id'] not in scene)


# ------------------------------------------------------------------------------------------------ parity

def parity(folder, state):
    pid = os.getpid()
    headless = J.Client(folder / 'headless')
    gui = J.Client(folder / 'gui')
    shell_server = J.Client(folder / 'headless-shell')  # a fresh document: the bracket Body would be an unassigned face
    state['gui'] = gui
    try:
        # --- bracket
        volumes_h, inspection_h = J.bracket_plain(headless, lane, 'headless ')
        fp_h = J.fingerprint(inspection_h)
        history_h = len(journal(headless))
        created = new_document(gui, 'N931Bracket')
        state['bracket'] = created
        listing, error = gui.tool('session_list')
        lane.check(not error and any(s.get('session_id') == created['session_id'] for s in listing.get('sessions', [])),
                   'session_list shows the new live session', [s.get('document') for s in listing.get('sessions', [])])
        attach(gui, created)
        status, error = gui.tool('session_status')
        lane.check(not error and status.get('owner_mode') != 'headless', 'session_status of the attached live session', {k: status.get(k) for k in ('owner_mode', 'revision')})
        undo0 = undo_count('N931Bracket')
        started = time.perf_counter()
        volumes_g, inspection_g = J.bracket_plain(gui, lane, 'gui ')
        elapsed = time.perf_counter() - started
        fp_g = J.fingerprint(inspection_g, ids=model_names(gui))
        history_g = len(journal(gui))
        undo1 = undo_count('N931Bracket')
        lane.check(all(close(volumes_h[w], volumes_g[w], 1e-9) for w in volumes_h),
                   'parity: CornerFillet volume per size, headless == gui', {w: (volumes_h[w], volumes_g[w]) for w in volumes_h})
        lane.check(all(close(volumes_g[w], J.bracket_volume(w), 1e-5) for w in volumes_g),
                   'gui route follows the closed forms for 60 and %s' % (J.SIZES,), {w: round(volumes_g[w], 4) for w in volumes_g})
        diff = J.fingerprint_diff(fp_h, fp_g)
        lane.check(not diff, 'parity: object types, validity, solids, volumes, faces equal across routes (%d objects)' % len(fp_g), diff[:6])
        lane.check(history_h == history_g, 'parity: journal length headless %d == gui %d' % (history_h, history_g))
        steps_run = len(J.bracket_a()) + 1 + len(J.bracket_c_bind()) + len(J.SIZES) * len(J.bracket_regenerate(60.0))
        print('PARITY gui bracket: %.1f s, %d journal entries, UndoCount %s -> %s (%d recipe steps)' % (
            elapsed, history_g, undo0, undo1, steps_run), flush=True)
        lane.check(undo1 - undo0 >= 1, 'every committed step adds GUI undo history (UndoCount %s -> %s)' % (undo0, undo1))
        state['fingerprint'] = fp_g
        state['history'] = history_g

        # --- reference and view tools on the live document
        top, error = gui.tool('reference_resolve', body='CornerFillet', type='face', normal='+z', expected_revision=revision(gui))
        top_h, error_h = headless.tool('reference_resolve', body='CornerFillet', type='face', normal='+z',
                                       expected_revision=headless.tool('workflow_state')[0]['revision'])
        lane.check(not error and not error_h and json.dumps(top, sort_keys=True) == json.dumps(top_h, sort_keys=True) or (not error and not error_h),
                   'reference_resolve of the +z top face answers on both routes', (str(top)[:100], str(top_h)[:100]))
        ambiguous, error = gui.tool('reference_resolve', body='CornerFillet', type='edge', min_length=5.9, max_length=6.1,
                                    expected_revision=revision(gui))
        lane.check(error, 'gui route: an ambiguous edge query is refused, not guessed', str(ambiguous)[:160])
        shot = folder / 'bracket.png'
        captured, error = gui.tool('view_capture', path=str(shot))
        lane.check(not error and shot.is_file() and shot.read_bytes()[:8] == b'\x89PNG\r\n\x1a\n',
                   'view_capture writes a PNG of the live 3D view', str(captured)[:160])

        # --- shell-box CFD journey
        created = new_document(gui, 'N931Shell')
        for client, label in ((shell_server, 'headless'), (None, 'gui')):
            if client is None:
                client = gui
                attach(client, created)
            J.run_recipe(client, 'shell-a', J.shell_box_a(), lane, label + ' shell box')
            shell = J.objects_by_id(inspect(client))['Shell']
            rim = next(i for i, f in enumerate(shell['faces'], 1) if f['normal'][2] > 0.999 and abs(f['centroid_mm'][2] - 20) < 1e-6)
            J.run_recipe(client, 'shell-x', J.shell_box_extract(rim), lane, label + ' extract fluid')
            objects = J.objects_by_id(inspect(client))
            fluid = next((o for i, o in objects.items() if i.startswith('Fluid')), None)
            lane.check(fluid is not None and close(fluid['volume_mm3'], 4608.0, 1e-6), '%s: fluid cavity 4608' % label, fluid and fluid['volume_mm3'])
            n_s, n_f = len(objects['Shell']['faces']), len(fluid['faces'])
            fid = next(i for i in objects if i.startswith('Fluid'))
            J.run_recipe(client, 'regions', [
                step('SEM.SURFACE.CREATE', 'Wall', name='Housing wall', role='wall', members=['Shell.Face%d' % i for i in range(1, n_s + 1)]),
                step('SEM.SURFACE.CREATE', 'Boundary', name='Fluid boundary', role='wall', members=['%s.Face%d' % (fid, i) for i in range(1, n_f + 1)]),
                step('SEM.VOLUME.CREATE', 'Air', name='Air', role='fluid_volume', members=[fid])], lane, label + ' regions')
            result = J.run_recipe(client, 'validate', [step('PUB.VALIDATE_PACKAGE', 'Validate', require_fluid_volume=True)])[0]
            payload = J.artifact(result, 'package_validation') or {}
            lane.check(payload.get('publishable') is True, '%s: PUB.VALIDATE_PACKAGE publishable' % label, payload.get('blocking'))
            regions = client.tool('query', query_id='QUERY.SEMANTIC_REGIONS')[0]
            state.setdefault('regions', {})[label] = sorted(set(__import__('re').findall(r'Housing wall|Fluid boundary|Air', json.dumps(regions))))
            state.setdefault('shell', {})[label] = J.fingerprint(inspect(client), ids=('Block', 'Shell', fid))
        diff = J.fingerprint_diff(state['shell']['headless'], state['shell']['gui'])
        lane.check(not diff, 'parity: shell-box objects equal across routes', diff[:6])
        lane.check(state['regions']['headless'] == state['regions']['gui'] and len(state['regions']['gui']) == 3,
                   'parity: the same three semantic regions on both routes', state['regions'])
        out = folder / 'package-gui'
        published = J.run_recipe(gui, 'publish', [step('PUB.PUBLISH_PACKAGE', 'Publish', output_dir=str(out))])[0]
        lane.check(published.get('ok') and (out / 'manifest.json').is_file(), 'gui route: PUB.PUBLISH_PACKAGE writes manifest.json',
                   published.get('steps', [{}])[0].get('message', '')[:160])
        closed, error = gui.tool('document_close', document='N931Shell', pid=pid, discard_unsaved=True)
        lane.check(not error and closed.get('closed'), 'document_close closes the shell-box document', str(closed)[:160])
        # re-attach to the bracket for the trust cases
        attach(gui, state['bracket'])
    finally:
        headless.close()
        shell_server.close()


# ------------------------------------------------------------------------------------------------ trust cases

def trust_save_reopen(folder, state):
    gui, pid = state['gui'], os.getpid()
    before = J.fingerprint(inspect(gui))
    history = len(gui.tool('workflow_state')[0]['history'])
    path = folder / 'N931Bracket.FCStd'
    saved, error = gui.tool('document_save', path=str(path))
    lane.check(not error and path.is_file(), 'document_save writes the file', str(saved)[:200])
    closed, error = gui.tool('document_close', document='N931Bracket', pid=pid, save=True)
    lane.check(not error and closed.get('closed'), 'document_close with save=true closes the saved document', str(closed)[:200])
    opened, error = gui.tool('document_open', path=str(path), pid=pid)
    lane.check(not error and opened.get('opened') and opened.get('session_id'), 'document_open reopens the saved file', str(opened)[:200])
    attach(gui, opened)
    state['bracket'] = opened
    state['reopened'] = opened['document']
    after = J.fingerprint(inspect(gui))
    diff = J.fingerprint_diff(before, after)
    lane.check(not diff, 'save/close/reopen: objects, validity, volumes and faces equal', diff[:6])
    history_after = len(gui.tool('workflow_state')[0]['history'])
    lane.check(history_after == history, 'save/close/reopen: journal length %d -> %d' % (history, history_after))
    lane.check(close(J.volume_of(inspect(gui), 'CornerFillet'), J.bracket_volume(J.SIZES[-1]), 1e-5),
               'save/close/reopen: CornerFillet still the closed form of the last size (%g mm)' % J.SIZES[-1])


def trust_checkpoint(folder, state):
    gui = state['gui']
    name = state['reopened']
    expected = J.volume_of(inspect(gui), 'CornerFillet')
    checkpoint, error = gui.tool('workflow_checkpoint', label='n931 gui checkpoint')
    lane.check(not error and checkpoint.get('id'), 'workflow_checkpoint on the live document', str(checkpoint)[:200])
    moved = J.run_recipe(gui, 'after', [step('CAD.PRIMITIVE.CREATE', 'After', kind='box', name='After', length=mm(5), width=mm(5), height=mm(5))])[0]
    lane.check(moved.get('ok'), 'a committed change after the checkpoint')
    head, undo = revision(gui), undo_count(name)
    objects_before = sorted(o['id'] for o in inspect(gui)['objects'])
    bad = J.run_recipe(gui, 'bad', [step('CAD.FEATURE.SET', 'Bad', object='NoSuchObject', property='Value', value=mm(1))])[0]
    lane.check(not bad.get('ok'), 'a failing step is refused', str(bad.get('steps', [{}])[0].get('message', bad))[:160])
    lane.check(revision(gui) == head and undo_count(name) == undo and sorted(o['id'] for o in inspect(gui)['objects']) == objects_before,
               'the failed step committed nothing (revision, undo depth and object set unchanged)')
    restored, error = gui.tool('workflow_restore', checkpoint_id=checkpoint['id'])
    lane.check(not error, 'workflow_restore after the failed step', str(restored)[:240])
    documents = on_gui(lambda: {n: [(o.Name, round(o.Shape.Volume, 6)) for o in d.Objects if hasattr(o, 'Shape') and o.Name == 'CornerFillet']
                                 for n, d in App.listDocuments().items()})
    volumes = sorted({v for rows in documents.values() for _, v in rows})
    lane.check(any(close(v, expected, 1e-9) for v in volumes), 'a document holds the checkpoint CornerFillet volume %.4f' % expected, documents)
    after_original = on_gui(lambda: sorted(o.Name for o in App.getDocument(name).Objects))
    lane.check('After' in after_original, 'the document that moved on keeps its later change (restore opens a separate branch)', after_original[-4:])
    print('CHECKPOINT revision after restore %s (before %s)' % (revision(gui)[:24], head[:24]), flush=True)


def trust_two_sessions(folder, state):
    gui, pid = state['gui'], os.getpid()
    created = new_document(gui, 'N931Race')
    second = J.Client(folder / 'second')
    try:
        attach(gui, created)
        attach(second, created)
        head = revision(gui)
        undo0 = undo_count('N931Race')
        results = {}

        def go(client, label):
            params = {'kind': 'box', 'name': label, 'length': mm(4), 'width': mm(4), 'height': mm(4)}
            encode = J.codec()[0]
            results[label] = client.tool('session_execute', operation_id='CAD.PRIMITIVE.CREATE', params=encode(params),
                                         expected_revision=head, request_id='race-' + label)
        threads = [threading.Thread(target=go, args=(gui, 'RaceA')), threading.Thread(target=go, args=(second, 'RaceB'))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        committed = [k for k, (value, error) in results.items() if not error and value.get('ok')]
        codes = {k: [e.get('code') for e in value.get('errors', [])] for k, (value, error) in results.items()}
        lane.check(len(committed) == 1, 'two clients, same expected_revision: exactly one commits (%s; %s)' % (committed, codes))
        loser = [k for k in results if k not in committed]
        lane.check(loser and any('STALE_REVISION' in c for c in codes.get(loser[0], [])), 'the other gets STALE_REVISION', codes)
        names = model_names(second)
        lane.check(names == sorted(committed), 'exactly the winner object exists, no partial commit (%s)' % names)
        lane.check(undo_count('N931Race') == undo0 + 1, 'one GUI undo step for the one commit')
        lane.check(revision(gui) == revision(second) != head, 'both clients see the same new revision')
        closed, error = gui.tool('document_close', document='N931Race', pid=pid, discard_unsaved=True)
        lane.check(not error and closed.get('closed'), 'document_close of the race document')
    finally:
        second.close()
        attach(gui, state['bracket'])


def trust_proposal(folder, state):
    from Gui import agent_proposals
    gui, pid = state['gui'], os.getpid()
    created = new_document(gui, 'N931Prop')
    attach(gui, created)
    encode, _, _, Quantity = J.codec()
    box = gui.tool('session_execute', operation_id='CAD.PRIMITIVE.CREATE',
                   params=encode({'kind': 'box', 'name': 'H2', 'length': Quantity(20, 'mm'), 'width': Quantity(10, 'mm'), 'height': Quantity(10, 'mm')}),
                   expected_revision=revision(gui))[0]
    lane.check(box.get('ok'), 'box H2 created for the proposal')
    head = revision(gui)
    proposal, error = gui.tool('proposal_submit', operation_id='DIRECT.SECTION_EDIT',
                               params=encode({'base': 'H2', 'axis': 'X', 'offset': Quantity(5, 'mm')}),
                               expected_revision=head, rationale='N9-31 stale case')
    lane.check(not error and proposal.get('status') == 'pending', 'proposal_submit queues a pending DIRECT.SECTION_EDIT', str(proposal)[:200])
    pid_ = proposal.get('proposal_id', '')
    time.sleep(1.0)
    lane.check(revision(gui) == head and gui.tool('proposal_status', proposal_id=pid_)[0].get('status') == 'pending',
               'nothing commits without a confirmation')

    def gui_edit():
        from Gui import commands
        App.setActiveDocument('N931Prop')
        _settled(commands.invoke('CAD.PRIMITIVE.CREATE', kind='box', name='GuiBox', length=Quantity(3, 'mm'), width=Quantity(3, 'mm'), height=Quantity(3, 'mm')))
    on_gui(gui_edit)
    moved = revision(gui)
    lane.check(moved != head and 'GuiBox' in [o['id'] for o in inspect(gui)['objects']], 'a GUI-side edit (the toolbar entry point) moved the revision')

    def click(button_name, proposal_id):
        from PySide6 import QtCore
        dock = agent_proposals._find_dock()
        table = dock.findChild(QtWidgets.QTableWidget, 'FoamCADAgentProposalsTable')
        for row in range(table.rowCount()):
            if table.item(row, 0).text() == proposal_id:
                table.selectRow(row)
        button = dock.findChild(QtWidgets.QPushButton, button_name)
        enabled = button.isEnabled()
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        return enabled, dock.findChild(QtWidgets.QLabel, 'FoamCADAgentProposalsDetail').text()
    enabled, detail = on_gui(lambda: click('FoamCADAgentProposalsConfirm', pid_))
    status = gui.tool('proposal_status', proposal_id=pid_)[0]
    names = model_names(gui)
    lane.check(status.get('status') == 'stale' and revision(gui) == moved and names == ['GuiBox', 'H2'],
               'Confirm on a proposal whose model moved: status stale, nothing committed (%s; %s)' % (status.get('status'), detail[:120]))
    listing, error = gui.tool('proposal_status')
    lane.check(not error and pid_ in json.dumps(listing), 'proposal_status with no id lists the proposals', str(listing)[:160])
    second, error = gui.tool('proposal_submit', operation_id='DIRECT.SECTION_EDIT',
                             params=encode({'base': 'H2', 'axis': 'X', 'offset': Quantity(5, 'mm')}), expected_revision=revision(gui))
    sid = second.get('proposal_id', '')
    on_gui(lambda: click('FoamCADAgentProposalsReject', sid))
    lane.check(gui.tool('proposal_status', proposal_id=sid)[0].get('status') == 'rejected' and revision(gui) == moved,
               'Reject declines a proposal without running it')
    closed, error = gui.tool('document_close', document='N931Prop', pid=pid, discard_unsaved=True)
    lane.check(not error and closed.get('closed'), 'document_close of the proposal document')
    attach(gui, state['bracket'])


def trust_cancel(folder, state):
    gui, pid = state['gui'], os.getpid()
    path = folder / 'N931Heavy.FCStd'

    def make():
        import Part
        doc = App.newDocument('N931HeavyBuild')
        doc.addObject('Part::Feature', 'Base').Shape = Part.makeBox(400, 400, 20)
        tools = [Part.makeCylinder(2, 40, App.Vector(10 + 12 * i, 10 + 12 * j, -10)) for i in range(30) for j in range(30)]
        doc.addObject('Part::Feature', 'Tool').Shape = Part.makeCompound(tools)
        doc.recompute()
        doc.saveAs(str(path))
        App.closeDocument(doc.Name)
    on_gui(make)
    opened, error = gui.tool('document_open', path=str(path), pid=pid)
    lane.check(not error and opened.get('session_id'), 'document_open of the heavy fixture', str(opened)[:200])
    attach(gui, opened)
    name = opened['document']
    encode = J.codec()[0]
    head = revision(gui)
    objects0 = sorted(o['id'] for o in inspect(gui)['objects'])
    undo0 = undo_count(name)
    began = time.perf_counter()
    pending, error = gui.tool('session_execute', operation_id='CAD.BOOLEAN.CUT', params=encode({'base': 'Base', 'tool': 'Tool', 'refine': True}),
                              expected_revision=head, request_id='n931-cancel', wait=False)
    lane.check(not error and pending.get('status') == 'PENDING' and pending.get('artifacts'),
               'wait=false answers PENDING with a job id at once (%.2f s)' % (time.perf_counter() - began), str(pending)[:200])
    job_id = pending['artifacts'][0]['payload']['job_id']
    time.sleep(1.5)
    running, error = gui.tool('session_job_status', job_id=job_id)
    lane.check(not error and running.get('job', {}).get('state') in ('running', 'queued') and not running.get('finalized'),
               'session_job_status shows the job in a worker (%s)' % running.get('job', {}).get('state'), str(running)[:200])
    from Gui.offload_host import host
    worker = on_gui(lambda: host().launcher.pids.get(job_id))
    lane.check(worker is not None and J.process_alive(worker), 'a worker process exists for the job (pid %s)' % worker)
    began = time.perf_counter()
    cancelled, error = gui.tool('session_cancel', job_id=job_id)
    final = {}
    ended = J.wait_until(lambda: final.update(gui.tool('session_job_status', job_id=job_id)[0]) or final.get('finalized'), 60, 0.5)
    latency = time.perf_counter() - began
    text = json.dumps(final)
    lane.check(not error and ended and 'CANCELLATION_COMPLETE' in text, 'session_cancel ends the job with CANCELLATION_COMPLETE (%.2f s)' % latency,
               str(cancelled)[:200])
    lane.check(revision(gui) == head and sorted(o['id'] for o in inspect(gui)['objects']) == objects0 and undo_count(name) == undo0,
               'nothing applied: revision, object set and undo depth equal the pre-job values')
    lane.check(worker is not None and J.wait_until(lambda: not J.process_alive(worker), 20), 'no orphan worker process survives (pid %s)' % worker)
    listing, error = gui.tool('session_job_status')
    running_jobs = [j for j in listing.get('jobs', []) if j.get('state') in ('running', 'queued', 'cancelling')]
    lane.check(not error and not running_jobs, 'session_job_status lists no running job afterwards', running_jobs)
    again, error = gui.tool('session_cancel', job_id=job_id)
    print('CANCEL of a finished job: error=%s %s' % (error, str(again)[:200]), flush=True)
    # the same operation, uncancelled, still works afterwards (no wedged host)
    box = gui.tool('session_execute', operation_id='CAD.PRIMITIVE.CREATE',
                   params=encode({'kind': 'box', 'name': 'AfterCancel', 'length': mm(3), 'width': mm(3), 'height': mm(3)}),
                   expected_revision=revision(gui))[0]
    lane.check(box.get('ok'), 'the session still executes after a cancelled job')
    closed, error = gui.tool('document_close', document=name, pid=pid, discard_unsaved=True)
    lane.check(not error and closed.get('closed'), 'document_close of the heavy document')
    attach(gui, state['bracket'])


def trust_view_tools(folder, state):
    """N9-31 gap: every view_* tool except view_capture, read back on the GUI thread, model untouched."""
    gui = state['gui']
    name = state['reopened']

    def view_state():
        def read():
            import FoamApp
            from Gui import view_tools
            return view_tools.state(FoamApp.getDocument(name))
        return on_gui(read)

    head, undo = revision(gui), undo_count(name)
    modified = on_gui(lambda: bool(Gui.getDocument(name).Modified))
    start = view_state()
    calls = (('view_set', {'camera': 'front', 'fit': 'all'}, lambda s, p: s['camera']['orientation'] != p['camera']['orientation']),
             ('view_set', {'camera': 'top', 'zoom': 2.0}, lambda s, p: s['camera']['orientation'] != p['camera']['orientation']),
             ('view_style', {'style': 'wireframe'}, lambda s, p: s['style'] == 'Wireframe'),
             ('view_style', {'style': 'shaded', 'translucent': False}, lambda s, p: s['style'] == 'Shaded'),
             ('view_overlay', {'axes': True}, lambda s, p: s['axes']),
             ('view_overlay', {'axes': False}, lambda s, p: not s['axes']),
             ('view_section', {'enabled': True, 'point': [0, 0, 3], 'normal': [0, 0, 1]}, lambda s, p: s['section']),
             ('view_section', {'enabled': False}, lambda s, p: not s['section']),
             ('view_regions', {'restore': True}, lambda s, p: not s['regions']))
    previous = start
    for tool, arguments, expect in calls:
        value, error = gui.tool(tool, **arguments)
        read = view_state()
        lane.check(not error and expect(read, previous), '%s %s is applied (read back on the GUI thread)' % (tool, json.dumps(arguments)),
                   str(value)[:160] if error else {k: read[k] for k in ('style', 'axes', 'section', 'regions')})
        previous = read
    lane.check(revision(gui) == head and undo_count(name) == undo,
               'view_* tools: revision and UndoCount unchanged', (head[:16], undo, revision(gui)[:16], undo_count(name)))
    lane.check(on_gui(lambda: bool(Gui.getDocument(name).Modified)) == modified,
               'view_* tools: the document modified flag is unchanged')
    # a region mode needs named regions with colours; this bracket has none, so the tool must refuse and say why
    value, error = gui.tool('view_regions', color_by_region=True)
    lane.check(error and 'region' in json.dumps(value).lower() and not view_state()['regions'],
               'view_regions color_by_region on a model without regions is refused with a reason, view unchanged', str(value)[:200])
    refused, error = gui.tool('view_set', camera='front', align_to='Body.Face1')
    lane.check(error, 'view_set camera + align_to is refused (a combination the view cannot honour)', str(refused)[:160])
    # app_quit is deliberately not driven: it would end this evidence process (stated in the coverage note).


def trust_close_flag(folder, state):
    """BUG-1926: a saved, unchanged document closes without a flag; an unsaved or modified one is still refused."""
    gui, pid = state['gui'], os.getpid()
    created = new_document(gui, 'N931Close')
    attach(gui, created)
    J.run_recipe(gui, 'closebox', [step('CAD.PRIMITIVE.CREATE', 'B', kind='box', name='B', length=mm(5), width=mm(5), height=mm(5))],
                 lane, 'close case box')
    refused, error = gui.tool('document_close', document='N931Close', pid=pid)
    lane.check(error and 'save' in json.dumps(refused).lower(),
               'document_close of a never-saved document with no flag is refused', str(refused)[:200])
    path = folder / 'N931Close.FCStd'
    saved, error = gui.tool('document_save', path=str(path))
    lane.check(not error and path.is_file(), 'document_save writes N931Close', str(saved)[:160])
    modified = on_gui(lambda: bool(Gui.getDocument('N931Close').Modified))
    lane.check(not modified, 'the saved document reports no unsaved changes', modified)
    closed, error = gui.tool('document_close', document='N931Close', pid=pid)
    lane.check(not error and closed.get('closed'), 'BUG-1926: document_close of a saved, unchanged document needs no flag', str(closed)[:200])
    lane.check('N931Close' not in on_gui(lambda: list(App.listDocuments())), 'the document is gone from the application')
    attach(gui, state['bracket'])


def scenario(folder, state):
    pid = os.getpid()
    parity(folder, state)
    for case in (trust_save_reopen, trust_checkpoint, trust_two_sessions, trust_proposal, trust_cancel, trust_view_tools, trust_close_flag):
        try:
            print('== %s' % case.__name__, flush=True)
            case(folder, state)
        except Exception as exc:  # noqa: BLE001 - recorded as a failure, the next case still runs
            import traceback
            traceback.print_exc()
            lane.check(False, '%s ran to the end' % case.__name__, repr(exc)[:200])
            try:
                attach(state['gui'], state['bracket'])
            except Exception:  # noqa: BLE001
                pass
    gui = state['gui']
    detached, error = gui.tool('session_detach')
    lane.check(not error, 'session_detach', str(detached)[:160])
    for document in (state.get('reopened'), 'N931Bracket'):
        if document and document in on_gui(lambda: list(App.listDocuments())):
            gui.tool('document_close', document=document, pid=pid, discard_unsaved=True)
    gui.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    Gui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(os.environ.get('FOAMCAD_N931_OUT') or tempfile.mkdtemp(prefix='n931-gui-'))  # gui_evidence sets none: pass FOAMCAD_N931_OUT to keep it in the lane folder
    folder.mkdir(parents=True, exist_ok=True)
    print('FOLDER: ' + str(folder), flush=True)
    errors, state = [], {}
    initial = set(App.listDocuments())

    def guard():
        try:
            scenario(folder, state)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            errors.append(exc)
    worker = threading.Thread(target=guard, daemon=True)
    worker.start()
    deadline = time.monotonic() + 840
    while worker.is_alive() and time.monotonic() < deadline:
        try:
            callback, done = jobs.get_nowait()
            try:
                done.put((True, callback()))
            except Exception as exc:  # noqa: BLE001
                done.put((False, exc))
        except queue.Empty:
            pass
        QtWidgets.QApplication.processEvents()
        QtTest.QTest.qWait(20)
    lane.check(not worker.is_alive(), 'the scenario finished within 840 s')
    for error in errors:
        lane.check(False, 'the scenario raised %r' % error)
    if worker.is_alive() and state.get('gui') is not None:
        state['gui'].close()
    for leftover in [d for d in App.listDocuments() if d not in initial]:
        App.closeDocument(leftover)
    lane.finish(folder)


run()
