# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gate P0 / plan 15.2: transactions and every published recipe over the real stdio MCP, attached live.

Run with ``Distribution/gui_evidence.py --script Test/mcp_live_matrix_gui_check.py --timeout 900`` (BUG-2524:
gui_evidence's limit; the whole check ran in 65 s in October and its scenario must finish within DEADLINE_S).

An MCP server process (the one agents launch) attaches to documents of this
window, as mcp_document_lifecycle_gui_check does, while the GUI thread keeps
serving it. Each document is a throwaway created through document_create.

Transactions, on one attached document:

- a CAD.BATCH (box, box, fuse of both) through session_execute commits, and
  its retried request returns the same result without a second commit;
- the batch is one step of the document's undo history: one undo removes all
  three objects, one redo brings them back, and MCP inspection agrees;
- a batch failing at its middle child is refused, names the child, and leaves
  the objects, the undo history and the session revision as they were;
- a stale expected_revision is refused; preview_only adds nothing;
- an unknown session is refused, and a second open document is never touched.

Recipes: every operation example (SM-53), surfacing recipe (SM-51) and
option variant the examples leave out (loft normalize, conditions and guides,
sweep laws and a curved-face profile, station sketch, helix, intersect
stations, trim split and discard) runs through workflow_put and workflow_run
on its own attached document. Each
must finish ok, every shape it creates must be valid, and its last step must
create something or return a report.
"""
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

import FoamApp as App
from PySide6 import QtTest, QtWidgets

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter  # noqa: E402
from foamcad.scene.model import is_scene_object  # noqa: E402

DEADLINE_S = 800  # BUG-2524: under gui_evidence's 900 s limit, with room to report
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
    """Run *callback* on the GUI thread (the loop in run() serves it) and return its value."""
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


def write_png(path, width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x20\x40\x80" * width for _ in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return str(path)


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
                                'clientInfo': {'name': 'live matrix', 'version': '1'}})

    def rpc(self, method, params):
        request = {'jsonrpc': '2.0', 'id': len(self.transcript) + 1, 'method': method, 'params': params}
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.replies.get(timeout=900))
        self.transcript.append({'request': request, 'response': reply})
        return reply

    def tool(self, tool_name, /, **arguments):
        """(structuredContent, isError) of one tool call."""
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


def objects(client):
    return {o['id']: (round(o.get('volume_mm3') or 0.0, 6), o.get('valid'))
            for o in client.tool('document_inspect')[0]['objects']}


def transactions(client, pid):
    from foamcad.agent.codec import OutputRef, encode
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731

    def box(name, length, width, height):
        return {'kind': 'box', 'name': name, 'length': mm(length), 'width': mm(width), 'height': mm(height)}

    children = [
        {'id': 'a', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': box('BatchA', 20, 10, 10)},
        {'id': 'b', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': box('BatchB', 10, 10, 20)},
        {'id': 'fuse', 'operation': 'CAD.BOOLEAN.FUSE',
         'params': {'base': OutputRef('a'), 'tool': OutputRef('b'), 'name': 'BatchL'}},
    ]
    created, error = client.tool('document_create', name='LiveTx', pid=pid)
    check(not error and created.get('session_id'), 'document_create returns a live session (%s)' % created)
    name = created['document']
    other, error = client.tool('document_create', name='LiveTxOther', pid=pid)
    check(not error and other.get('session_id') != created.get('session_id'),
          'a second document gets its own session (%s)' % other.get('document'))
    wrong, error = client.tool('session_attach', session_id='no-such-session')
    check(error and wrong.get('code') == 'MISSING_REFERENCE',
          'attaching to an unknown session is refused as a missing reference (%s)' % str(wrong)[:200])
    client.tool('session_attach', session_id=created['session_id'])
    doc_undo = lambda: on_gui(lambda: App.getDocument(name).UndoCount)  # noqa: E731
    revision = client.tool('session_status')[0]['revision']
    undo0 = doc_undo()

    def execute(params_children, request_id, revision, mode='execute'):
        return client.tool('session_execute', operation_id='CAD.BATCH', params=encode({'steps': params_children}),
                           expected_revision=revision, request_id=request_id, mode=mode)

    first, error = execute(children, 'tx-batch', revision)
    check(not error and first.get('ok'), 'CAD.BATCH (box, box, fuse) commits in the live document (%s)'
          % ([e.get('message') for e in first.get('errors', [])] if not first.get('ok') else 'ok'))
    after = objects(client)
    check({'BatchA', 'BatchB', 'BatchL'} <= set(after) and after['BatchL'][0] > 0 and after['BatchL'][1],
          'MCP inspection shows BatchA, BatchB and a valid BatchL (%s)' % sorted(after))
    retry, error = execute(children, 'tx-batch', revision)
    check(not error and retry == first and objects(client) == after,
          'the retried request returns the same result and commits nothing more')
    undo1 = doc_undo()
    check(undo1 == undo0 + 1, 'the batch is one undo step (UndoCount %s -> %s)' % (undo0, undo1))

    on_gui(lambda: App.getDocument(name).undo())
    undone = objects(client)
    check(not {'BatchA', 'BatchB', 'BatchL'} & set(undone),
          'one undo removes all three objects, as MCP inspection reads it (%s)' % sorted(undone))
    on_gui(lambda: App.getDocument(name).redo())
    redone = objects(client)
    check(redone == after, 'one redo restores them with the same volumes')

    revision = client.tool('session_status')[0]['revision']
    undo_before, before = doc_undo(), objects(client)
    bad = [children[0], {'id': 'bad', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': box('Bad', -5, 10, 10)},
           {**children[1], 'params': box('BatchC', 10, 10, 20)}]
    failed_batch, error = execute(bad, 'tx-bad', revision)
    text = json.dumps(failed_batch)
    check(not failed_batch.get('ok') and 'bad' in text, 'a batch failing at its middle child is refused and names it (%s)'
          % text[:300])
    check(objects(client) == before and doc_undo() == undo_before
          and client.tool('session_status')[0]['revision'] == revision,
          'after it the objects, the undo history and the session revision are unchanged')

    stale, error = execute(children[:1], 'tx-stale', 'stale-revision')
    codes = [e.get('code') for e in stale.get('errors', [])]
    check(not stale.get('ok') and 'STALE_REVISION' in codes, 'a stale expected_revision is refused (%s)' % codes)
    preview, error = execute([{'id': 'p', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': box('Peek', 5, 5, 5)}],
                             'tx-preview', revision, mode='preview_only')
    now, head = objects(client), client.tool('session_status')[0]['revision']
    check(not error and now == before and head == revision,
          'preview_only adds nothing and keeps the revision (%s, status %s, %s; changed %s; revision %s -> %s)'
          % (preview.get('ok'), preview.get('status'), str(error)[:200], sorted(set(now.items()) ^ set(before.items())), revision, head))
    # Plan 4.1 / Gate P0: notifications/cancelled stops a running batch between children.
    slow = [{'id': 's%d' % i, 'operation': 'CAD.PRIMITIVE.CREATE', 'params': box('Slow%d' % i, 5, 5, 5 + i % 7)}
            for i in range(400)]
    rpc_id = len(client.transcript) + 1
    request = {'jsonrpc': '2.0', 'id': rpc_id, 'method': 'tools/call', 'params': {
        'name': 'session_execute', 'arguments': {'operation_id': 'CAD.BATCH', 'params': encode({'steps': slow}),
                                                 'expected_revision': revision, 'request_id': 'tx-cancel'}}}
    started = time.perf_counter()
    client.process.stdin.write(json.dumps(request) + '\n')
    client.process.stdin.flush()
    time.sleep(2.0)
    cancelled_at = time.perf_counter()
    client.process.stdin.write(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/cancelled',
                                           'params': {'requestId': rpc_id, 'reason': 'live matrix'}}) + '\n')
    client.process.stdin.flush()
    reply = json.loads(client.replies.get(timeout=900))
    answered = time.perf_counter()
    client.transcript.append({'request': request, 'response': reply})
    value = reply.get('result', {}).get('structuredContent', {})
    codes = [e.get('code') for e in value.get('errors', [])]
    check(value.get('status') == 'CANCELLED' and 'CANCELLATION_COMPLETE' in codes,
          'notifications/cancelled stops a running 400-child CAD.BATCH (%s %s, %.2f s after the cancel, '
          '%.2f s in all: %s)' % (value.get('status'), codes, answered - cancelled_at, answered - started,
                                  str(value.get('message'))[:160]))
    check(objects(client) == before and doc_undo() == undo_before
          and client.tool('session_status')[0]['revision'] == revision,
          'the cancelled batch is rolled back: objects, undo history and revision unchanged')

    # Same children one by one: the batch's final geometry equals the sequential one.
    for child in children:
        params = dict(child['params'])
        if 'base' in params:
            params.update(base='SeqA', tool='SeqB', name='SeqL')
        else:
            params['name'] = params['name'].replace('Batch', 'Seq')
        current = client.tool('session_status')[0]['revision']
        step, error = client.tool('session_execute', operation_id=child['operation'], params=encode(params),
                                  expected_revision=current, request_id='tx-seq-' + child['id'])
        check(not error and step.get('ok'), 'sequential %s (%s)' % (child['id'], step.get('ok')))
    sequential = objects(client)
    check(sequential.get('SeqL') == after['BatchL'],
          'the batch equals the same children run one by one (BatchL %s, SeqL %s)'
          % (after['BatchL'], sequential.get('SeqL')))
    # PLAN-028 SC19: a new document has a scene (lights, grid) of its own
    count = on_gui(lambda: len([o for o in App.getDocument(other['document']).Objects if not is_scene_object(o)]))
    check(count == 0, 'the other open document was never changed (%d objects)' % count)
    closed, error = client.tool('document_close', discard_unsaved=True)
    check(not error and closed.get('closed'), 'the transaction document closes')
    closed, error = client.tool('document_close', document=other['document'], pid=pid,
                                discard_unsaved=True)
    check(not error and closed.get('closed'), 'the other document closes by name')


def surfaces(client, pid, folder):
    """The plan's MCP surfaces that are tools or options rather than one recipe
    step: timings (SM-03), checkpoint path (SM-05), control-point B-splines and
    ellipses (SM-10/11), NURBS face replacement (SM-28), zebra capture
    (SM-31/34) and preview metrics (SM-50)."""
    import Part
    from foamcad.agent.codec import encode
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    xy = lambda x, y: [mm(x), mm(y)]  # noqa: E731
    created, error = client.tool('document_create', name='LiveTools', pid=pid)
    name = created['document']
    client.tool('session_attach', session_id=created['session_id'])

    def execute(operation, request_id, mode='execute', **params):
        revision = client.tool('session_status')[0]['revision']
        return client.tool('session_execute', operation_id=operation, params=encode(params),
                           expected_revision=revision, request_id=request_id, mode=mode)[0]

    try:
        box = execute('CAD.PRIMITIVE.CREATE', 'tools-box', kind='box', name='Block', length=mm(20), width=mm(10),
                      height=mm(5))
        check(box.get('ok') and box.get('timings'), 'SM-03: an executed op reports its timings (%s)'
              % sorted(box.get('timings') or {}))
        peek = execute('CAD.PRIMITIVE.CREATE', 'tools-peek', mode='preview_only', kind='box', name='Peek',
                       length=mm(5), width=mm(5), height=mm(5))
        metrics = next((a['payload'] for a in peek.get('artifacts', []) if a.get('kind') == 'preview_metrics'), {})
        check(metrics.get('would_succeed') is True and 'Peek' not in objects(client),
              'SM-50: preview_only returns preview_metrics and creates nothing (%s)' % sorted(metrics)[:8])

        sketch = execute('CAD.SKETCH.CREATE', 'tools-sketch', name='Frame', plane='XY')
        check(sketch.get('ok'), 'a sketch for the curve tools (%s)' % sketch.get('ok'))
        ellipse = execute('CAD.SKETCH.GEOMETRY.CREATE', 'tools-ellipse', sketch='Frame', geometry='ellipse',
                          center=xy(5, 2), major_radius=mm(30), minor_radius=mm(20), angle=Quantity(90, 'deg'))
        spline = execute('CAD.SKETCH.GEOMETRY.CREATE', 'tools-spline', sketch='Frame', geometry='bspline',
                         poles=[xy(0, 0), xy(10, 10), xy(20, -10), xy(30, 0)], degree=3,
                         weights=[1.0, 2.0, 2.0, 1.0])
        kinds = on_gui(lambda: [g.TypeId for g in App.getDocument(name).getObject('Frame').Geometry])
        check(ellipse.get('ok') and spline.get('ok')
              # W7-X6: the axes, foci and poles come with them as construction geometry
              and {k: kinds.count(k) for k in ('Part::GeomEllipse', 'Part::GeomBSplineCurve')}
              == {'Part::GeomEllipse': 1, 'Part::GeomBSplineCurve': 1},
              'SM-10/11: a weighted control-point B-spline and an ellipse go into the live sketch (%s)' % kinds)

        def fixture():
            # Test fixture only: a B-spline box and a copy of its top face.
            doc = App.getDocument(name)
            base = doc.addObject('Part::Feature', 'NurbsBase')
            base.Shape = Part.makeBox(10, 20, 30).toNurbs()
            index = next(i for i, f in enumerate(base.Shape.Faces, 1) if abs(f.CenterOfMass.z - 30) < 1e-9)
            copy = doc.addObject('Part::Feature', 'TopCopy')
            copy.Shape = base.Shape.Faces[index - 1].copy()
            doc.recompute()
            return index
        target = on_gui(fixture)
        nurbs = execute('DIRECT.REPLACE_FACE.NURBS', 'tools-nurbs', base='NurbsBase', face=target,
                        replacement='TopCopy', replacement_face=1, max_deviation=mm(0.001),
                        boundary_tolerance=mm(0.001))
        evidence = next((a['payload'] for a in nurbs.get('artifacts', [])
                         if a.get('kind') == 'nurbs_replace_evidence'), {})
        check(nurbs.get('ok') and evidence.get('certified_bound') is True,
              'SM-28: DIRECT.REPLACE_FACE.NURBS commits live with a certified bound (%s)'
              % evidence.get('deviation_bound_mm'))

        def bumpy():
            # Test fixture only: a B-spline patch whose poles stand off its surface.
            import math
            doc = App.getDocument(name)
            grid = [[App.Vector(10.0 * i, 10.0 * j, 6.0 * math.sin(1.3 * i) * math.cos(0.9 * j)) for j in range(5)]
                    for i in range(5)]
            surface = Part.BSplineSurface()
            surface.interpolate(grid)
            doc.addObject('Part::Feature', 'Bumpy').Shape = surface.toShape()
            doc.recompute()
            tight = doc.getObject('Bumpy').Shape.optimalBoundingBox(False, False)
            return [tight.XMin, tight.YMin, tight.ZMin, tight.XMax, tight.YMax, tight.ZMax]
        reference = on_gui(bumpy)
        measured = execute('CAD.MEASURE', 'tools-measure', target='Bumpy')
        props = next((a['payload'] for a in measured.get('artifacts', []) if a.get('kind') == 'measurement'), {})
        six = lambda b: list(b['min']) + list(b['max']) if 'min' in b else [  # noqa: E731
            b['xmin'], b['ymin'], b['zmin'], b['xmax'], b['ymax'], b['zmax']]
        tight, loose = six(props.get('bounding_box_mm') or {'min': [0] * 3, 'max': [0] * 3}), six(
            props.get('bounding_box_loose_mm') or {'min': [0] * 3, 'max': [0] * 3})
        sticks = max(max(t - lo for lo, t in zip(loose[:3], tight[:3])), max(lo - t for lo, t in zip(loose[3:], tight[3:])))
        # BUG-191: every side of the loose box encloses, even over the display mesh.
        inside = max(max(lo - t for lo, t in zip(loose[:3], tight[:3])), max(t - lo for lo, t in zip(loose[3:], tight[3:])))
        inspected = next((o for o in client.tool('document_inspect')[0]['objects'] if o['id'] == 'Bumpy'), {})
        check(measured.get('ok') and props.get('bounding_box_kind') == 'tight'
              and max(abs(a - b) for a, b in zip(tight, reference)) < 1e-6 and sticks > 0.1 and inside <= 1e-6
              and max(abs(a - b) for a, b in zip(six(inspected.get('geometry', {}).get('bbox_tight') or {'min': [1e9] * 3, 'max': [1e9] * 3}), tight)) < 1e-5,
              'SM-35: CAD.MEASURE and document_inspect report the tight box of a live spline patch '
              '(loose sticks out %.3f mm, %.6f mm inside)' % (sticks, inside))

        png = folder / 'zebra.png'
        shot, error = client.tool('view_capture', path=str(png), display='zebra', view='iso',
                                  zebra={'style': 'isophote', 'direction': 'z', 'stripes': 24, 'width': 0.3})
        check(not error and png.is_file() and png.stat().st_size > 1000,
              'SM-31/34: view_capture renders zebra isophotes of the live document (%s)' % str(shot)[:160])

        saved, error = client.tool('workflow_checkpoint', label='Live tools')
        check(not error and Path(saved.get('path', '')).is_absolute() and Path(saved['path']).is_file(),
              'SM-05: the checkpoint reply names its absolute file (%s)' % saved.get('path'))
    finally:
        client.tool('document_close', discard_unsaved=True)


def recipe(client, pid, label, steps):
    created, error = client.tool('document_create', name='LiveRecipe', pid=pid)
    if error:
        check(False, '%s: document_create failed (%s)' % (label, created))
        return
    client.tool('session_attach', session_id=created['session_id'])
    try:
        revision = client.tool('session_status')[0]['revision']
        put, error = client.tool('workflow_put', name=label, steps=[s.to_dict() for s in steps],
                                 expected_revision=revision)
        if error:
            check(False, '%s: workflow_put refused (%s)' % (label, json.dumps(put)[:300]))
            return
        result, error = client.tool('workflow_run', name=label, expected_revision=revision)
        if error or not result.get('ok'):
            check(False, '%s: workflow_run failed (%s)' % (label, json.dumps(result)[:400]))
            return
        shapes = {o['id']: o for o in client.tool('document_inspect')[0]['objects'] if 'valid' in o}
        made = [c['identifier'] for s in result['steps'] for c in s['created']]
        invalid = [i for i in made if i in shapes and not shapes[i]['valid']]
        last = result['steps'][-1]
        reported = last['created'] or last.get('artifacts')
        check(not invalid and reported and len(result['steps']) == len(steps),
              '%s: %d steps ok live, created shapes valid, last step %s' % (
                  label, len(steps), 'creates ' + ','.join(c['identifier'] for c in last['created'])
                  if last['created'] else 'reports ' + ','.join(a['kind'] for a in last.get('artifacts', []))))
    finally:
        client.tool('document_close', discard_unsaved=True)


def option_recipes():
    """Option variants the one-op examples leave out, one recipe each."""
    import math
    from foamcad.agent.examples import _patch, _pt, box, spline
    from foamcad.agent.job import JobStep
    from foamcad.agent.codec import OutputRef
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731

    def step(op, alias, **params):
        return JobStep(op, params, step_id=alias)

    def ring(alias, x, radius, n):
        return spline(alias, [(x, 1.2 * radius * math.cos(a), radius * math.sin(a))
                              for a in (2 * math.pi * k / n for k in range(n))], closed=True)

    pod = [ring('Ring0', 0, 6, 8), ring('Ring1', 40, 14, 12), ring('Ring2', 100, 8, 16)]
    rings = [OutputRef('Ring%d' % i) for i in range(3)]

    def z(x, y):
        return 10 * math.sin(math.pi * x / 200) * math.cos(math.pi * (y - 60) / 240)
    net = [spline('P%d' % y, [(200 * k / 20, y, z(200 * k / 20, y)) for k in range(21)]) for y in (0, 40, 80, 120)]
    net += [spline('G%d' % x, [(x, 120 * k / 20, z(x, 120 * k / 20)) for k in range(21)]) for x in (0, 100, 200)]

    spine = spline('Spine', [(0, 0, 0), (30, 0, 0), (60, 0, 10), (100, 0, 30)])
    circle = spline('Round', [(0, 5 * math.cos(a), 5 * math.sin(a)) for a in (2 * math.pi * k / 12 for k in range(12))],
                    closed=True)
    patch = _patch('Patch', 0, 60, lift=4)
    rise = step('CAD.CURVE.CREATE', 'Rise', kind='polyline', name='Rise', points=[_pt(30, 20, 4), _pt(30, 20, 44)])
    return {
        'Option SM-06 CAD.LOFT normalize': pod + [step('CAD.LOFT', 'Pod', name='Pod', sections=rings, solid=True,
                                                       normalize={'tolerance': mm(0.1)})],
        'Option SM-22 CAD.LOFT start and end conditions': pod + [step(
            'CAD.LOFT', 'Pod', name='Pod', sections=rings, solid=True,
            start={'condition': 'normal', 'weight': 2.0}, end={'condition': 'normal'})],
        'Option SM-22 CAD.LOFT guides': net + [step(
            'CAD.LOFT', 'Guided', name='Guided', sections=[OutputRef('P%d' % y) for y in (0, 40, 80, 120)],
            guides=[OutputRef('G%d' % x) for x in (0, 100, 200)])],
        'Option SM-23 CAD.SWEEP corrected scale and twist laws': [spine, circle, step(
            'CAD.SWEEP', 'Tapered', name='Tapered', profile=OutputRef('Round'), path=OutputRef('Spine'),
            mode='corrected', scale=[[0, 1], [1, 0.5]], twist=Quantity(60, 'deg'))],
        'Option SM-62 CAD.SWEEP non-planar face profile': patch + [rise, step(
            'CAD.SWEEP', 'Raised', name='Raised', profile=OutputRef('Patch'), path=OutputRef('Rise'))],
        'Option SM-43 CAD.SKETCH.CREATE station': [box('Hull', (200, 20, 40)), step(
            'CAD.SKETCH.CREATE', 'Station', name='Station', station={'axis': 'X', 'offset': mm(25)})],
        'Option SM-12 CAD.CURVE.CREATE helix': [step(
            'CAD.CURVE.CREATE', 'Coil', kind='helix', name='Coil', radius=mm(5), pitch=mm(2), height=mm(10),
            axis='X', left_handed=True)],
        'Option SM-14 CAD.CURVE.INTERSECT stations': [box('Block', (60, 20, 10)), step(
            'CAD.CURVE.INTERSECT', 'Cuts', kind='stations', name='Cuts', target=OutputRef('Block'), axis='X',
            stations=[mm(5), mm(15), mm(30)])],
        'Option SM-25 CAD.SURFACE.TRIM split': patch + [box('Cutter', (30, 60, 40), (30, -10, -20)), step(
            'CAD.SURFACE.TRIM', 'Halves', name='Halves', target=[OutputRef('Patch')], tool=[OutputRef('Cutter')])],
        'Option SM-25 CAD.SURFACE.TRIM discard': patch + [box('Cutter', (30, 60, 40), (30, -10, -20)), step(
            'CAD.SURFACE.TRIM', 'Kept', name='Kept', target=[OutputRef('Patch')], tool=[OutputRef('Cutter')],
            discard=[_pt(45, 20, 4)])],
    }


def scenario(folder):
    from foamcad.agent.examples import operation_examples, surfacing_corpus
    client = Client(folder)
    pid = os.getpid()
    try:
        transactions(client, pid)
        surfaces(client, pid, folder)
        corpus = {**operation_examples(write_png(folder / 'blueprint.png', 40, 20)), **surfacing_corpus(),
                  **option_recipes()}
        for label, steps in corpus.items():
            started = time.perf_counter()
            recipe(client, pid, label, steps)
            print('  %s: %.1f s' % (label, time.perf_counter() - started), flush=True)
    finally:
        client.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    # The harness starts on the empty workbench, where Std_DrawStyle has no
    # actions; the product starts on FoamCADModel (branding StartWorkbench).
    Gui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(tempfile.mkdtemp(prefix='live-matrix-'))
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
    for leftover in [d for d in App.listDocuments() if d.startswith(('LiveTx', 'LiveRecipe', 'LiveTools'))]:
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
