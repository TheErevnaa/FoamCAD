# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022: model_rebuild, workflow_run dry run, geometry_render_outline and the error block on an attached GUI session.

Run with ``Distribution/gui_evidence.py --script Test/plan022_live_session_gui_check.py``.

The real stdio MCP server (the process agents launch) attaches to a document of this window (``document_create`` /
``session_attach``) while the GUI thread keeps serving it. On a small parametric model (a plate with a hole, a pin;
parameters hole_radius and pin_height) it checks, reading the live document, its tree, undo stack and 3D view on the
GUI thread:

1. model_rebuild: values applied in the live document, measured ``recomputed``, ``valid``, an STL written, the
   revision moves; a stale ``expected_revision`` is STALE_REVISION; a batch with a failed variant leaves the live
   document as it started; the view provider of the pin shows the final height; the GUI thread keeps ticking.
2. workflow_run ``dry_run: true`` (and with ``values``): document_inspect identical, same revision, no undo step, no
   new object, document, view or scene node; a degenerate loft is a failed step, and the server and window live on.
3. geometry_render_outline: mask and contours, revision unchanged; a ``values`` render leaves the live document,
   tree, view and undo stack untouched.
4. A failing workflow_run: the ``error`` block (code, step_id, object), later steps ``skipped``; the Model workflow
   panel's "Stopped:" status carries the failed step's message, not a skipped step's.

Evidence (results, transcript, captures) goes to FOAMCAD_PLAN022_LIVE_EVIDENCE, else a temporary folder.
"""
import base64
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import mm, step  # noqa: E402

lane = J.Lane('plan022_live_session_gui')
jobs = queue.Queue()
DOC = 'P022Live'
ticks = []


def on_gui(callback):
    """Run *callback* on the GUI thread (the loop in run() serves it) and return its value."""
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=300)
    if not ok:
        raise value
    return value


def gui_state():
    """What the user sees of the document: tree objects, undo stack, documents, 3D views and scene nodes."""
    def read():
        doc, gdoc = App.getDocument(DOC), Gui.getDocument(DOC)
        return {'documents': sorted(App.listDocuments()),
                'objects': [o.Name for o in doc.Objects],
                'visible': sorted(o.Name for o in doc.Objects if gdoc.getObject(o.Name).Visibility),
                'undo': doc.UndoCount, 'undo_names': list(doc.UndoNames), 'redo': doc.RedoCount,
                'views': len(Gui.getMainWindow().findChildren(QtWidgets.QMdiSubWindow)),
                'scene_nodes': gdoc.ActiveView.getSceneGraph().getNumChildren(),
                'hole_radius': float(doc.getObject('Hole').Radius), 'pin_height': float(doc.getObject('Pin').Height),
                'cut_volume': round(doc.getObject('Cut1').Shape.Volume, 6)}
    return on_gui(read)


def shown_box(name):
    """Bounding box of what the 3D view draws for *name* (its view provider's scene node), in mm."""
    def read():
        from pivy import coin
        action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion(200, 200))
        action.apply(Gui.getDocument(DOC).getObject(name).RootNode)
        box = action.getBoundingBox()
        return [round(v, 4) for v in (*box.getMin().getValue(), *box.getMax().getValue())]
    return on_gui(read)


def pixels(path):
    image = QtGui.QImage(str(path)).convertToFormat(QtGui.QImage.Format_RGB32)
    return image.width(), image.height(), bytes(image.constBits())


def look(direction, up, centre, distance, focal, size=512):
    """Pinhole camera x = K (R X + t) looking along `direction` (camera +z), `up` up on screen (camera -y)."""
    import numpy as np
    z = np.asarray(direction, float) / np.linalg.norm(direction)
    y = -np.asarray(up, float)
    y = y - z * (y @ z)
    y /= np.linalg.norm(y)
    R = np.array([np.cross(y, z), y, z])
    t = -R @ (np.asarray(centre, float) - z * distance)
    K = [[focal, 0.0, (size - 1) / 2.0], [0.0, focal, (size - 1) / 2.0], [0.0, 0.0, 1.0]]
    return {'K': K, 'R': R.tolist(), 't': t.tolist(), 'width': size, 'height': size}


def primitive(kind, name, position=(0, 0, 0), **sizes):
    return step('CAD.PRIMITIVE.CREATE', name, kind=kind, name=name, position=[mm(v) for v in position],
                **{k: mm(v) for k, v in sizes.items()})


def rect(name, z, side):
    ref = J.codec()[1]
    h = side / 2.0
    points = [(-h, -h), (h, -h), (h, h), (-h, h)]
    out = [step('CAD.SKETCH.CREATE', name, name=name, station={'axis': 'Z', 'offset': mm(z)})]
    for i in range(4):
        a, b = points[i], points[(i + 1) % 4]
        out.append(step('CAD.SKETCH.GEOMETRY.CREATE', '%s_l%d' % (name, i), sketch=ref(name), geometry='line',
                        start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])]))
    return out


def loft(names):
    ref = J.codec()[1]
    return step('CAD.LOFT', 'loft', name='Lft', sections=[ref(n) for n in names], solid=True)


def failing(prefix):
    """A box, a fillet twice its size, a box: the fillet fails, the last step is skipped."""
    ref = J.codec()[1]
    return [primitive('box', prefix + 'Cube', (300, 0, 0), length=10, width=10, height=10),
            step('CAD.FILLET', 'round', base=ref(prefix + 'Cube'), radius=mm(20), edges=[1], name=prefix + 'Rnd'),
            primitive('box', prefix + 'Later', (340, 0, 0), length=5, width=5, height=5)]


def scenario(folder):
    ref, quantity = J.codec()[1], J.codec()[3]
    client = J.Client(folder / 'server')
    record = {}

    def revision():
        return client.tool('session_status')[0]['revision']

    def inspect():
        return client.tool('document_inspect')[0]

    def capture(name):
        path = folder / (name + '.png')
        value, error = client.tool('view_capture', path=str(path), view='iso')
        lane.check(not error and path.is_file(), 'view_capture %s writes the live 3D view' % name, str(value)[:200])
        return pixels(path) if path.is_file() else None

    def untouched(label, before_state, before_inspect, before_revision, before_image=None):
        """The live document after a read-only call: inspect, revision, tree, undo stack, views, scene, picture."""
        after_state = gui_state()
        lane.check(inspect() == before_inspect, label + ': document_inspect identical before and after')
        lane.check(revision() == before_revision, label + ': same revision', (revision(), before_revision))
        lane.check(after_state == before_state, label + ': tree, undo stack, documents, views and scene unchanged',
                   {k: (before_state[k], after_state[k]) for k in before_state if before_state[k] != after_state[k]})
        if before_image is not None:
            lane.check(capture(label.split(':')[0].replace(' ', '_') + '_after') == before_image,
                       label + ': the 3D view picture is pixel-identical')

    try:
        tools = {t['name'] for t in client.rpc('tools/list', {})['result']['tools']}
        lane.check({'model_rebuild', 'geometry_render_outline', 'workflow_run'} <= tools,
                   'tools/list offers model_rebuild, geometry_render_outline and workflow_run')
        created, error = client.tool('document_create', name=DOC, pid=os.getpid())
        lane.check(not error and created.get('session_id'), 'document_create returns a live session', str(created)[:200])
        attached, error = client.tool('session_attach', session_id=created['session_id'])
        status = client.tool('session_status')[0]
        lane.check(not error and status.get('attached') is True and status.get('owner_mode') != 'headless',
                   'the MCP server is attached to the live GUI session',
                   {k: status.get(k) for k in ('attached', 'owner_mode')})

        build = [primitive('box', 'Plate', length=100, width=60, height=10),
                 primitive('cylinder', 'Hole', (30, 30, -5), radius=4, height=40),
                 step('CAD.BOOLEAN.CUT', 'Cut1', base=ref('Plate'), tool=ref('Hole'), name='Cut1'),
                 primitive('cylinder', 'Pin', (150, 0, 0), radius=3, height=30),
                 step('PARAM.REGISTER', 'reg_hole', name='hole radius', value=mm(4), maximum=mm(50)),
                 step('PARAM.BIND.PROPERTY', 'bind_hole', parameter='hole_radius', object='Hole', property='Radius'),
                 step('PARAM.REGISTER', 'reg_pin', name='pin height', value=mm(30), maximum=mm(200)),
                 step('PARAM.BIND.PROPERTY', 'bind_pin', parameter='pin_height', object='Pin', property='Height')]
        J.run_recipe(client, 'build', build, lane, 'the parametric model (plate, hole, cut, pin, two parameters)')
        state0 = gui_state()
        lane.check({'Plate', 'Hole', 'Cut1', 'Pin'} <= set(state0['objects']) and state0['hole_radius'] == 4.0,
                   'the model is in the live document tree', state0['objects'])

        # ---------------------------------------------------------------- 1. model_rebuild
        rev0, undo0 = revision(), state0['undo']
        stl = folder / 'live.stl'
        beat = len(ticks)
        built, error = client.tool('model_rebuild', values={'hole_radius': 6.0}, expected_revision=rev0,
                                   export={'format': 'stl', 'path': str(stl)})
        record['model_rebuild'] = built
        state1 = gui_state()
        lane.check(not error and built.get('committed') is True and built.get('values') == {'hole_radius': 6.0},
                   'model_rebuild answers committed with the values', str(built)[:300])
        lane.check(state1['hole_radius'] == 6.0, 'the value is applied in the live document (Hole.Radius 6)',
                   state1['hole_radius'])
        names = set(built.get('recomputed') or ())
        lane.check({'Hole', 'Cut1'} <= names and not names & {'Plate', 'Pin'},
                   'recomputed is what depends on hole_radius (Hole, Cut1; not Plate, Pin)', sorted(names))
        per = {o['name']: o for o in built.get('per_object', [])}
        lane.check(built.get('valid') is True and set(per) == {'Cut1', 'Pin'} and all(o['valid'] for o in per.values()),
                   'valid is true and per_object covers the result bodies', sorted(per))
        lane.check('Cut1' in per and abs(per['Cut1']['volume'] - state1['cut_volume']) < 1e-4
                   and state1['cut_volume'] < state0['cut_volume'],
                   'per_object volume is the live Cut1 shape, smaller than with the 4 mm hole',
                   (per.get('Cut1', {}).get('volume'), state1['cut_volume'], state0['cut_volume']))
        lane.check(built.get('export_paths', {}).get('stl') == str(stl) and stl.is_file() and stl.stat().st_size > 1000,
                   'the STL export is written', (built.get('export_paths'), stl.stat().st_size if stl.is_file() else 0))
        lane.check(built.get('revision') not in ('', None, rev0) and built.get('revision') == revision(),
                   'the revision moves and is the session head', (rev0, built.get('revision')))
        lane.check(state1['undo'] == undo0 + 1 and state1['objects'] == state0['objects'],
                   'the rebuild is one GUI undo step and adds no object', (undo0, state1['undo']))

        stale, error = client.tool('model_rebuild', values={'hole_radius': 5.0}, expected_revision=rev0)
        lane.check(error and stale.get('code') == 'STALE_REVISION' and (stale.get('error') or {}).get('code')
                   == 'STALE_REVISION', 'a stale expected_revision is STALE_REVISION', str(stale)[:300])
        lane.check(gui_state() == state1, 'the stale call changed nothing in the live document')

        box0 = shown_box('Pin')
        taller, error = client.tool('model_rebuild', values={'pin_height': 60.0}, expected_revision=revision())
        box1 = shown_box('Pin')
        lane.check(not error and taller.get('valid') is True and set(taller.get('recomputed') or ()) == {'Pin'},
                   'pin_height 60 rebuilds only the Pin', taller.get('recomputed'))
        lane.check(abs((box0[5] - box0[2]) - 30.0) < 0.5 and abs((box1[5] - box1[2]) - 60.0) < 0.5,
                   'the 3D view draws the final state: the Pin scene node is 30 mm, then 60 mm tall', (box0, box1))
        capture('after_rebuild')

        start_state, start_print, start_inspect = gui_state(), J.fingerprint(inspect()), inspect()
        start_rev = revision()
        alone, error = client.tool('model_rebuild', variants=[{'values': {'hole_radius': 0.0}}],
                                   expected_revision=start_rev)
        block = (alone.get('variants') or [{}])[0]
        record['failed_variant'] = block
        lane.check(not error and block.get('valid') is False and (block.get('error') or {}).get('code')
                   and 'Hole' in [f.get('name') for f in block.get('failed_features', [])],
                   'a variant that does not rebuild reports valid=false, the failing feature and an error code',
                   str(block)[:400])
        after = gui_state()
        lane.check(inspect() == start_inspect and revision() == start_rev and after == start_state,
                   'the failed variant leaves the live document as it started (inspect, revision, tree, undo, values)',
                   {k: (start_state[k], after[k]) for k in start_state if start_state[k] != after[k]})

        batch, error = client.tool('model_rebuild', expected_revision=revision(),
                                   export={'format': 'stl', 'path': str(folder / 'batch')},
                                   variants=[{'values': {'hole_radius': 5.0}}, {'values': {'hole_radius': 0.0}},
                                             {'values': {'pin_height': 45.0}}])
        blocks = batch.get('variants') or []
        record['batch'] = {k: batch.get(k) for k in ('left_at', 'restore', 'revision', 'start_revision', 'valid')}
        lane.check(not error and [b.get('valid') for b in blocks] == [True, False, True],
                   'the batch goes on after the failed variant (valid, failed, valid)', [b.get('valid') for b in blocks])
        lane.check(len(blocks) == 3 and not blocks[1].get('export_paths') and all(
            os.path.isfile(p) for b in (blocks[0], blocks[2]) for p in b.get('export_paths', {}).values())
                   and blocks[0].get('export_paths'), 'the built variants exported an STL each, the failed one none',
                   [b.get('export_paths') for b in blocks])
        after = gui_state()
        lane.check(batch.get('left_at') == 'start' and J.fingerprint(inspect()) == start_print
                   and (after['hole_radius'], after['pin_height'], after['cut_volume'], after['objects'])
                   == (6.0, 60.0, start_state['cut_volume'], start_state['objects']),
                   'after the batch the live document is as it started (geometry, values, tree)',
                   (batch.get('left_at'), after['hole_radius'], after['pin_height']))
        box2 = shown_box('Pin')
        lane.check(abs((box2[5] - box2[2]) - 60.0) < 0.5 and shown_box('Cut1')[3:] == [100.0, 60.0, 10.0],
                   'after the batch the 3D view draws the start state again (Pin 60 mm)', box2)
        gaps = [b - a for a, b in zip(ticks[beat:], ticks[beat + 1:])]
        record['gui_max_gap_s'] = round(max(gaps), 3) if gaps else None
        lane.check(len(gaps) > 5 and max(gaps) < 5.0,
                   'the GUI thread kept serving events through the rebuilds (longest pause %.2f s over %d ticks)'
                   % (max(gaps) if gaps else -1, len(gaps)))

        # ---------------------------------------------------------------- 2. dry run
        rev = revision()
        put, error = client.tool('workflow_put', name='taper', expected_revision=rev,
                                 steps=rect('A', 100, 30) + rect('B', 130, 20) + rect('C', 160, 16) + [loft('ABC')])
        lane.check(not error, 'workflow_put taper (three sections and a loft, not run)', str(put)[:200])
        put, error = client.tool('workflow_put', name='flat', expected_revision=rev,
                                 steps=rect('D', 100, 20) + rect('E', 130, 15) + rect('F', 130, 10) + [loft('DEF')])
        lane.check(not error, 'workflow_put flat (two sections at one station, not run)', str(put)[:200])
        rev, state, before, image = revision(), gui_state(), inspect(), capture('dry_run_before')

        dry, error = client.tool('workflow_run', name='taper', expected_revision=rev, dry_run=True)
        record['dry_run'] = dry
        rows = dry.get('steps', [])
        lane.check(not error and dry.get('dry_run') is True and dry.get('would_build') is True
                   and dry.get('parent_unchanged') is True and dry.get('revision') == rev
                   and rows and all(s.get('status') == 'ok' for s in rows),
                   'dry run of taper: would_build, parent_unchanged, the live revision, %d steps ok' % len(rows),
                   str({k: dry.get(k) for k in ('would_build', 'parent_unchanged', 'revision', 'error')})[:300])
        deviation = next((s.get('deviation') for s in rows if s.get('kind') == 'CAD.LOFT'), None) or {}
        lane.check(isinstance(deviation.get('max_mm'), float) and deviation['max_mm'] > 0.01
                   and len(deviation.get('sections', [])) == 3,
                   'the loft step carries a measured deviation block', {k: deviation.get(k) for k in ('max_mm', 'compatible')})
        untouched('dry run', state, before, rev, image)

        dry, error = client.tool('workflow_run', name='taper', expected_revision=rev, dry_run=True,
                                 values={'hole_radius': J.codec()[0](quantity(9.0, 'mm'))})
        record['dry_run_values'] = dry
        last = (dry.get('steps') or [{}])[-1]
        lane.check(not error and dry.get('would_build') is True and last.get('step_id') == 'values'
                   and last.get('status') == 'ok' and dry.get('revision') == rev,
                   'dry run with values: the values step builds on the copy', str(last)[:200])
        untouched('dry run with values', state, before, rev, image)

        dry, error = client.tool('workflow_run', name='flat', expected_revision=rev, dry_run=True)
        record['dry_run_degenerate'] = dry
        bad = [s for s in dry.get('steps', []) if s.get('status') == 'failed']
        lane.check(not error and dry.get('would_build') is False and len(bad) == 1 and bad[0].get('step_id') == 'loft'
                   and (bad[0].get('error') or {}).get('code') == 'LOFT_STATION_SPACING'
                   and (dry.get('error') or {}).get('object') == 'Lft',
                   'dry run of the degenerate loft: one failed step (loft, LOFT_STATION_SPACING, object Lft)',
                   str(dry.get('error'))[:300])
        lane.check(client.alive() and client.tool('session_status')[0].get('attached') is True,
                   'no crash: the server is alive and still attached after the degenerate loft')
        untouched('dry run of the degenerate loft', state, before, rev, image)
        refused, error = client.tool('workflow_run', name='taper', expected_revision='rev_stale', dry_run=True)
        lane.check(error and refused.get('code') == 'STALE_REVISION', 'a dry run with a stale revision is STALE_REVISION',
                   refused.get('code'))

        # ---------------------------------------------------------------- 3. outline
        top = look((0, 0, -1), (0, 1, 0), (50, 30, 5), 300.0, 900.0)
        side = look((0, 1, 0), (0, 0, 1), (75, 0, 30), 400.0, 900.0)
        outline, error = client.tool('geometry_render_outline', objects=['Cut1', 'Pin'], cameras=[top, side], output='both')
        views = outline.get('cameras', []) if not error else []
        record['outline'] = {'tessellation': outline.get('tessellation'), 'timing': outline.get('timing'),
                             'cameras': [{k: v.get(k) for k in ('area_px', 'bbox_px', 'revision')} for v in views]}
        lane.check(not error and len(views) == 2 and all(v.get('area_px', 0) > 0 and v.get('contours') for v in views),
                   'geometry_render_outline: two cameras return a mask area and contours', str(outline)[:200])
        if views:
            lane.check(base64.b64decode(views[0]['mask']['data'])[:8] == b'\x89PNG\r\n\x1a\n', 'the mask is a PNG')
            holes = [c for c in views[0]['contours'] if c['hole']]
            lane.check(len(holes) == 1, 'from above the 6 mm hole is one contour hole', [c['hole'] for c in views[0]['contours']])
            lane.check(outline.get('revision') == rev and all(v['revision'] == rev for v in views),
                       'every camera result carries the live revision')
        untouched('outline render', state, before, rev)
        wide, error = client.tool('geometry_render_outline', objects=['Cut1'], cameras=[top], output='mask',
                                  values={'hole_radius': 12.0})
        plain, error2 = client.tool('geometry_render_outline', objects=['Cut1'], cameras=[top], output='mask')
        if lane.check(not error and not error2, 'the values render answers', str(wide)[:200]):
            a, b = plain['cameras'][0]['area_px'], wide['cameras'][0]['area_px']
            record['outline']['area_px_r6_r12'] = (a, b)
            import math
            lost = (a - b) / (math.pi * (12.0 ** 2 - 6.0 ** 2) * 9.0)  # 900 px focal at 300 mm: 3 px per mm
            lane.check(0.9 < lost < 1.1 and wide.get('revision') == rev,
                       'values={hole_radius: 12}: the mask loses the larger hole\'s area, at the live revision',
                       (a, b, round(lost, 3)))
        untouched('outline render with values', state, before, rev, image)

        # ---------------------------------------------------------------- 4. the error block
        put, error = client.tool('workflow_put', name='bad', steps=failing('M'), expected_revision=rev)
        result, error2 = client.tool('workflow_run', name='bad', expected_revision=rev)
        record['failing_run'] = {k: result.get(k) for k in ('ok', 'skipped', 'error')}
        rows = result.get('steps', [])
        block = result.get('error') or {}
        # PLAN-024 BUG-2819: a failing run is a normal reply with isError set
        lane.check(not error and error2 and result.get('ok') is False and result.get('skipped') == 1,
                   'the failing workflow_run answers ok=false with one skipped step', str(result)[:300])
        lane.check((block.get('code'), block.get('step_id'), block.get('object'))
                   == ('FILLET_RADIUS_TOO_LARGE', 'round', 'MRnd'),
                   'the error block names code, step_id and object', {k: block.get(k) for k in ('code', 'step_id', 'object')})
        lane.check([s.get('status') for s in rows][1:] == ['ROLLED_BACK', 'skipped'] and rows[1].get('error') == block
                   and rows[2].get('message') == 'not run: step round failed',
                   'the failed step carries the block and the later step is skipped',
                   [(s.get('step_id'), s.get('status'), s.get('message')) for s in rows])
        live = gui_state()
        lane.check('MCube' in live['objects'] and not {'MRnd', 'MLater'} & set(live['objects']),
                   'the live tree has the committed box, not the failed fillet or the skipped box', live['objects'])

        put, error = client.tool('workflow_put', name='badpanel', steps=failing('N'), expected_revision=revision())
        lane.check(not error, 'workflow_put badpanel (for the Model workflow panel)', str(put)[:200])
        panel = on_gui(panel_run)
        record['panel'] = panel
        failed_message = rows[1].get('message', '') if len(rows) > 1 else ''
        lane.check(panel['status'].startswith('Stopped: ') and 'not run' not in panel['status'],
                   'the panel status is "Stopped:" with no skipped-step text', panel['status'])
        expected = failed_message.replace('MCube', 'NCube').replace('MRnd', 'NRnd')
        lane.check(expected != '' and panel['status'] == 'Stopped: ' + expected and 'fillet' in expected.lower(),
                   'the panel status is the failed fillet step message', (panel['status'], expected))
        lane.check('NCube' in panel['objects'] and not {'NRnd', 'NLater'} & set(panel['objects']),
                   'the panel run committed the box and stopped at the fillet', panel['objects'])
        capture('final')
        closed, error = client.tool('document_close', discard_unsaved=True)
        lane.check(not error and closed.get('closed'), 'the live document closes over MCP', str(closed)[:200])
    finally:
        client.close()
        (folder / 'record.json').write_text(json.dumps(record, indent=1, default=str), encoding='utf-8')


def panel_run():
    """Open Model workflow on the live document, select recipe badpanel, click Run; return the status text."""
    from Gui import workflow_panel
    from Gui.agent_session import _LIVE
    facade = _LIVE[DOC].facade
    dialog = workflow_panel.show(facade)
    try:
        tree = dialog.findChild(QtWidgets.QTreeWidget)
        item = next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount())
                    if tree.topLevelItem(i).text(0) == 'badpanel')
        child = item.child(0)
        while child.data(0, QtCore.Qt.UserRole) is None:
            child = child.child(0)
        tree.setCurrentItem(child)
        button = next(b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text() == 'Run')
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        QtWidgets.QApplication.processEvents()
        status = next(w for w in dialog.findChildren(QtWidgets.QLabel) if w.wordWrap()).text()
        dialog.grab().save(str(Path(os.environ['PLAN022_LIVE_FOLDER']) / 'workflow_panel.png'))
        return {'status': status, 'objects': [o.Name for o in App.getDocument(DOC).Objects]}
    finally:
        dialog.close()


def run():
    from Gui import agent_session
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(os.environ.get('FOAMCAD_PLAN022_LIVE_EVIDENCE') or tempfile.mkdtemp(prefix='p022live-'))
    folder.mkdir(parents=True, exist_ok=True)
    os.environ['PLAN022_LIVE_FOLDER'] = str(folder)
    print('FOLDER: ' + str(folder), flush=True)
    beat = QtCore.QTimer()
    beat.timeout.connect(lambda: ticks.append(time.monotonic()))
    beat.start(50)
    errors = []
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder), daemon=True)
    worker.start()
    deadline = time.monotonic() + 780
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
    beat.stop()
    lane.check(not worker.is_alive(), 'the scenario finished within 780 s')
    for error in errors:
        lane.check(False, 'the scenario raised %r' % error)
    lane.check(Gui.getMainWindow().isVisible(), 'the main window is still up')
    if DOC in App.listDocuments():
        App.closeDocument(DOC)
    lane.finish(folder)


def _guard(errors, function, *args):
    try:
        function(*args)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        errors.append(exc)


run()
