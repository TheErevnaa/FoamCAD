# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-31: the N9-22 bracket and N9-25 CFD journeys through the real stdio MCP server (agent-API lane).

Headless (FoamCADCmd): every scenario starts the repo's MCP server as the launcher does and talks JSON-RPC to it.
Oracles are declared in Plan/artifacts/plan015-W4-20261024/N9-31/ORACLE.md (closed forms, not read from the code
under test). Route for every step: "MCP only". Reopened files are read by this process, not by the server.

Run:  Distribution/run_checks.py --filter mcp_journey_headless
Env:  FOAMCAD_N931_OUT (evidence folder), FOAMCAD_N931_ONLY (comma list of scenario names, development only).
"""
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

import FoamApp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import Client, Lane, bracket_volume, close, mm, step, volume_of  # noqa: E402

lane = Lane('mcp_journey_headless')
OUT = Path(os.environ.get('FOAMCAD_N931_OUT') or tempfile.mkdtemp(prefix='n931-headless-'))
ONLY = [s for s in os.environ.get('FOAMCAD_N931_ONLY', '').split(',') if s]


def scenario(function):
    """Run one scenario in its own folder; a crash is a failed check with the traceback, not a skipped lane."""
    name = function.__name__
    if ONLY and name not in ONLY:
        return
    print('\n== %s' % name, flush=True)
    folder = OUT / name
    shutil.rmtree(folder, ignore_errors=True)
    started = time.perf_counter()
    try:
        function(folder)
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        lane.check(False, '%s ran to the end' % name)
    print('   (%s: %.1f s)' % (name, time.perf_counter() - started), flush=True)


def head(client):
    return client.tool('workflow_state')[0]['revision']


def inspect(client):
    return client.tool('document_inspect')[0]


# ---------------------------------------------------------------------------------------------- J22 durable bracket

@scenario
def j22_bracket_durable(folder):
    client = Client(folder)
    try:
        tools = client.rpc('tools/list', {})['result']['tools']
        lane.check(len(tools) >= 40, 'tools/list serves the tool surface (%d tools)' % len(tools))
        status, error = client.tool('session_status')
        lane.check(not error and status.get('owner_mode') == 'headless', 'session_status of the standalone server', status)
        sessions, error = client.tool('session_list')
        lane.check(not error and 'sessions' in sessions, 'session_list answers (%d live sessions)' % len(sessions.get('sessions', [])))
        caps, error = client.tool('capabilities', family='query')
        lane.check(not error and caps['summary']['total'] >= 8, 'capabilities(family=query) lists the read models', caps['summary'])
        examples, error = client.tool('workflow_examples')
        lane.check(not error and len(examples['recipes']) > 10, 'workflow_examples serves recipes (%d)' % len(examples['recipes']))

        a_steps = J.bracket_a()
        revision = head(client)
        put, error = client.tool('workflow_put', name='bracket-a', steps=a_steps, expected_revision=revision)
        lane.check(not error and len(put['steps']) == len(a_steps), 'workflow_put stores bracket A (%d steps)' % len(a_steps))
        stale_put, error = client.tool('workflow_put', name='stale', steps=a_steps, expected_revision='rev_stale')
        lane.check(error and 'revision' in json.dumps(stale_put).lower(), 'workflow_put with a wrong revision is refused', stale_put)
        begun, error = client.tool('execution_begin', name='bracket-a', expected_revision=revision)
        lane.check(not error and begun.get('status') == 'ready', 'execution_begin makes a checkpoint and is ready', begun.get('status'))

        expected_after = {4: 14400.0, 6: 13200.0, 8: 13200.0 - 2 * math.pi * 9 * 6}
        steps_done = 0
        for index in range(len(a_steps)):
            if index == 2:  # a pause between steps refuses the next step, continue resumes it
                paused, error = client.tool('execution_control', action='pause')
                refused, error = client.tool('execution_step', request_id='paused-try', expected_revision=head(client))
                lane.check(error and 'not ready' in json.dumps(refused), 'a paused execution refuses the next step', refused)
                resumed, error = client.tool('execution_control', action='continue')
                lane.check(not error and resumed.get('status') == 'ready', 'continue makes it ready again')
            revision = head(client)
            receipt, error = client.tool('execution_step', request_id='a-%d' % index, expected_revision=revision)
            ok = not error and receipt.get('result', {}).get('ok')
            lane.check(ok, 'execution_step %d (%s) commits' % (index + 1, a_steps[index]['command_id']),
                       receipt.get('result', {}).get('steps', [{}])[0].get('message') if not ok else '')
            if not ok:
                return
            steps_done += 1
            again, error = client.tool('execution_step', request_id='a-%d' % index, expected_revision=revision)
            lane.check(not error and again == receipt, 'retrying step %d with the same request_id returns the same receipt' % (index + 1))
            lane.check(head(client) == receipt['revision'], 'the retry committed nothing more (revision unchanged)')
            if index + 1 in expected_after:
                volume = volume_of(inspect(client), 'Body')
                lane.check(close(volume, expected_after[index + 1], 1e-6),
                           'after step %d the Body volume is %.4f (closed form %.4f)' % (index + 1, volume or -1, expected_after[index + 1]))
        status, error = client.tool('execution_status')
        lane.check(status.get('status') == 'completed', 'execution_status: bracket A completed', status.get('status'))
        reused, error = client.tool('execution_step', request_id='a-0', expected_revision='rev_other')
        lane.check(error and 'reused' in json.dumps(reused), 'a request_id reused with other inputs is refused', reused)

        # B: the four corner edges are read back (not guessed) and filleted
        inspection = inspect(client)
        edges = J.corner_edges(inspection)
        lane.check(len(edges) == 4, 'four corner edges read back through document_inspect', edges)
        revision = head(client)
        client.tool('workflow_put', name='bracket-b', steps=J.bracket_b(edges), expected_revision=revision)
        client.tool('execution_begin', name='bracket-b', expected_revision=revision)
        wrong, error = client.tool('execution_step', request_id='b-stale', expected_revision='rev_not_head')
        lane.check(error and 'conflict' in json.dumps(wrong).lower(), 'a wrong expected_revision is refused by execution_step', wrong)
        lane.check(head(client) == revision, 'the refusal committed nothing')
        receipt, error = client.tool('execution_step', request_id='b-0', expected_revision=revision)
        lane.check(not error and receipt['result']['ok'], 'the corner fillet commits')
        inspection = inspect(client)
        fillet = J.objects_by_id(inspection).get('CornerFillet')
        lane.check(fillet is not None and close(fillet['volume_mm3'], bracket_volume(60.0), 1e-5),
                   'CornerFillet volume %.4f = closed form %.4f' % (fillet['volume_mm3'] if fillet else -1, bracket_volume(60.0)))
        lane.check(fillet is not None and fillet.get('valid') and fillet['solids'] == 1, 'the bracket is one valid solid')
        holes = sum(1 for f in (fillet or {}).get('faces', []) if f['surface_type'] == 'cylinder' and abs(f.get('area_mm2', 0) - math.pi * 6 * 6) < 1e-3)
        lane.check(holes == 2, 'two r=3 hole faces (area pi*d*t) in the bracket', holes)

        # C: the early dimension, five sizes, each read back after its own committed step
        revision = head(client)
        c_steps = J.bracket_c_bind() + [s for w in J.SIZES for s in J.bracket_regenerate(w, 'Regen%g' % w)]
        client.tool('workflow_put', name='bracket-c', steps=c_steps, expected_revision=revision)
        client.tool('execution_begin', name='bracket-c', expected_revision=revision)
        sizes_ok = []
        for index, s in enumerate(c_steps):
            revision = head(client)
            receipt, error = client.tool('execution_step', request_id='c-%d' % index, expected_revision=revision)
            ok = not error and receipt['result']['ok']
            lane.check(ok, 'execution_step %s commits' % s['step_id'],
                       receipt['result']['steps'][0]['message'] if not ok else '')
            if not ok:
                return
            if s['step_id'].startswith('Regen'):
                width = float(s['step_id'].removeprefix('Regen'))
                inspection = inspect(client)
                fillet = J.objects_by_id(inspection)['CornerFillet']
                good = close(fillet['volume_mm3'], bracket_volume(width), 1e-5) and fillet.get('valid') and fillet['solids'] == 1
                sizes_ok.append(good)
                lane.check(good, 'width %g mm: CornerFillet %.4f = closed form %.4f (one valid solid)' % (
                    width, fillet['volume_mm3'], bracket_volume(width)))
                x = fillet['geometry']['bbox_tight']['lengths'][0]
                lane.check(close(x, width, 1e-6), 'width %g mm: overall X length %.6f' % (width, x))
        lane.check(len(sizes_ok) == 5 and all(sizes_ok), 'five sizes all follow the early dimension')
        history = client.tool('workflow_state')[0]['history']
        committed = len(a_steps) + 1 + len(c_steps)
        lane.check(len(history) == committed, 'the operation journal holds %d committed steps (workflow_state.history)' % committed, len(history))

        # a failing early edit: at 30 mm the d=6 holes (x=+-22) lie outside the plate, so the hole features cut nothing
        revision = head(client)
        client.tool('workflow_put', name='narrow', steps=J.bracket_regenerate(30.0, 'Regen30'), expected_revision=revision)
        ran, error = client.tool('workflow_run', name='narrow', expected_revision=revision)
        warnings = [w for s in ran.get('steps', []) for w in s.get('warnings', [])]
        lane.check(not error and any('Hole' in w and 'BLOCKING' in w for w in warnings),
                   'a regenerate the hole features cannot follow is flagged BLOCKING and names Hole0/Hole1', warnings[:1])
        narrow = 30 * 40 * 6 - 1200 - 4 * (1 - math.pi / 4) * 16 * 6
        lane.check(close(volume_of(inspect(client), 'CornerFillet'), narrow, 1e-6), 'width 30: closed form %.4f (no hole cuts, slot, fillets)' % narrow)
        revision = head(client)
        client.tool('workflow_put', name='back', steps=J.bracket_regenerate(60.0, 'Regen60'), expected_revision=revision)
        ran, error = client.tool('workflow_run', name='back', expected_revision=revision)
        warnings = [w for s in ran.get('steps', []) for w in s.get('warnings', [])]
        restored = volume_of(inspect(client), 'CornerFillet')
        holes_back = close(restored, bracket_volume(60.0), 1e-5)
        lane.check(holes_back or any('Hole' in w for w in warnings),
                   'BUG-1922: restoring a valid size either brings the holes back (%.4f) or says the holes stay suppressed' % restored, warnings[:1])
        if not holes_back:
            fix = J.run_recipe(client, 'unsuppress-holes', [step('CAD.FEATURE.SUPPRESS', 'U0', object='Hole0', suppressed=False),
                                                            step('CAD.FEATURE.SUPPRESS', 'U1', object='Hole1', suppressed=False)])[0]
            lane.check(fix.get('ok') and close(volume_of(inspect(client), 'CornerFillet'), bracket_volume(60.0), 1e-5),
                       'the suppressed holes can be restored through MCP (unsuppress Hole0/Hole1 -> %.4f)' % bracket_volume(60.0),
                       [s['message'][:120] for s in fix.get('steps', [])])

        # references
        top, error = client.tool('reference_resolve', body='CornerFillet', type='face', normal='+z', expected_revision=head(client))
        faces = [f for f in J.objects_by_id(inspect(client))['CornerFillet']['faces'] if f['normal'][2] > 0.999]
        lane.check(not error and len(faces) == 1, 'reference_resolve returns the single +z top face', top)
        face_ref = str(top.get('reference') or top.get('face') or top)
        lane.check(str(faces[0]['reference']) in face_ref or face_ref.endswith(str(faces[0]['reference'])[4:]),
                   'the resolved reference names Face (%s; inspected %s)' % (face_ref[:80], faces[0]['reference']))
        ambiguous, error = client.tool('reference_resolve', body='CornerFillet', type='edge', min_length=5.9, max_length=6.1,
                                       expected_revision=head(client))
        lane.check(error and ('ambig' in json.dumps(ambiguous).lower() or 'match' in json.dumps(ambiguous).lower()),
                   'an ambiguous edge query is refused, not guessed', ambiguous)
        stale, error = client.tool('reference_resolve', body='CornerFillet', type='face', normal='+z', expected_revision='rev_old')
        lane.check(error, 'reference_resolve with a stale expected_revision is refused', stale)
        inventory, error = client.tool('query', query_id='QUERY.DOCUMENT_INVENTORY')
        lane.check(not error and inventory, 'query QUERY.DOCUMENT_INVENTORY answers', str(inventory)[:160])
        validation, error = client.tool('query', query_id='QUERY.VALIDATION')
        lane.check(not error, 'query QUERY.VALIDATION answers', str(validation)[:160])
    finally:
        client.close()


# ---------------------------------------------------------------------------------------------- save / reopen / export

@scenario
def j22_save_reopen_export(folder):
    client = Client(folder)
    try:
        volumes, inspection = J.bracket_plain(client, lane, sizes=(80.0,))
        lane.check(close(volumes[60.0], bracket_volume(60.0), 1e-5) and close(volumes[80.0], bracket_volume(80.0), 1e-5),
                   'plain workflow_run: 60 mm and 80 mm closed forms', volumes)
        final = volume_of(inspect(client), 'CornerFillet')
        history = len(client.tool('workflow_state')[0]['history'])

        checkpoint, error = client.tool('workflow_checkpoint', label='n931 after 80 mm')
        lane.check(not error and Path(checkpoint['path']).is_file(), 'workflow_checkpoint writes a native file', checkpoint.get('path'))
        client.tool('workflow_put', name='more', steps=J.bracket_regenerate(56.0), expected_revision=head(client))
        client.tool('workflow_run', name='more', expected_revision=head(client))
        lane.check(close(volume_of(inspect(client), 'CornerFillet'), bracket_volume(56.0), 1e-5), 'the model moved on to 56 mm')
        restored, error = client.tool('workflow_restore', checkpoint_id=checkpoint['id'])
        lane.check(not error and restored.get('previous_document_preserved'), 'workflow_restore opens a separate branch', restored)
        lane.check(close(volume_of(inspect(client), 'CornerFillet'), final, 1e-9),
                   'the restored branch holds the checkpoint volume %.4f' % final)
        lane.check(len(client.tool('workflow_state')[0]['history']) == history, 'the restored branch has the checkpoint journal length', history)

        bundle = folder / 'bundle'
        exported, error = client.tool('workflow_export', directory=str(bundle))
        lane.check(not error and (bundle / 'model.foamcad').is_file() and (bundle / 'manifest.json').is_file(), 'workflow_export writes model + manifest', exported)
        non_empty, error = client.tool('workflow_export', directory=str(bundle))
        lane.check(error, 'workflow_export into a non-empty folder is refused', non_empty)
        step_out = folder / 'step'
        step_result, error = client.tool('geometry_export_step', directory=str(step_out))
        lane.check(not error, 'geometry_export_step answers', str(step_result)[:240])
        files = sorted(p.name for p in step_out.glob('*')) if step_out.exists() else []
        lane.check(any(n.lower().endswith(('.step', '.stp')) for n in files) and any(n.endswith('.json') for n in files),
                   'STEP + sidecar/manifest files exist', files)

        # independent readers: this process, not the exporting server
        import Part
        doc = FoamApp.openDocument(str(bundle / 'model.foamcad'))
        try:
            fillet = doc.getObject('CornerFillet')
            lane.check(fillet is not None and close(fillet.Shape.Volume, final, 1e-9) and fillet.Shape.isValid(),
                       'bundle model.foamcad reopened by FoamCAD: CornerFillet %.4f' % (fillet.Shape.Volume if fillet else -1))
            from foamcad.agent.persistence import load_from_document
            _, journal = load_from_document(doc)
            lane.check(len(journal) == history, 'reopened journal length equals the committed steps (%d)' % history, len(journal))
        finally:
            FoamApp.closeDocument(doc.Name)
        for name in files:
            if name.endswith('.json'):
                try:
                    json.loads((step_out / name).read_text(encoding='utf-8'))
                    parsed = True
                except ValueError:
                    parsed = False
                lane.check(parsed, 'sidecar %s parses as JSON' % name)
        step_file = next((step_out / n for n in files if n.lower().endswith(('.step', '.stp'))), None)
        if step_file:
            shape = Part.read(str(step_file))
            volume = sum(s.Volume for s in shape.Solids)
            lane.check(len(shape.Solids) >= 1 and shape.isValid(), 'STEP re-read by OCCT: %d solid(s), valid' % len(shape.Solids))
            lane.check(any(close(s.Volume, final, 1e-6) for s in shape.Solids) or close(volume, final, 1e-6),
                       'STEP solid volumes %s (bracket %.4f)' % ([round(s.Volume, 3) for s in shape.Solids], final))
            lane.check(any(close(s.Volume, final, 1e-6) for s in shape.Solids), 'one exported solid is the bracket (rel 1e-6)')
    finally:
        client.close()

    # a fresh server opens the bundle: workflow_open_bundle reproduces the model
    fresh = Client(folder / 'fresh')
    try:
        opened, error = fresh.tool('workflow_open_bundle', directory=str(folder / 'bundle'))
        lane.check(not error and opened.get('document'), 'a fresh server opens the bundle', opened)
        lane.check(close(volume_of(inspect(fresh), 'CornerFillet'), final, 1e-9), 'fresh server: CornerFillet volume equals the exported one')
        lane.check(len(fresh.tool('workflow_state')[0]['history']) == history, 'fresh server: journal length equals the exported one')
        tampered = folder / 'bundle-bad'
        shutil.copytree(folder / 'bundle', tampered)
        with (tampered / 'model.foamcad').open('ab') as handle:
            handle.write(b'x')
        bad, error = fresh.tool('workflow_open_bundle', directory=str(tampered))
        lane.check(error and 'checksum' in json.dumps(bad).lower(), 'a tampered bundle is refused (checksum)', bad)
    finally:
        fresh.close()


@scenario
def j22_failed_fillet_repair(folder):
    """The N9-22 'repair a failed feature' step: a plate too narrow for its rounds (39 mm, two rounds of 19.8 mm)."""
    client = Client(folder)
    try:
        volumes, _ = J.bracket_plain(client, lane, sizes=(56.0,))
        lane.check(close(volumes[56.0], bracket_volume(56.0), 1e-5), '56 mm follows the closed form', volumes)
        revision = head(client)
        client.tool('workflow_put', name='tangent', steps=J.bracket_regenerate(50.0, 'Regen50'), expected_revision=revision)
        ran, error = client.tool('workflow_run', name='tangent', expected_revision=revision)
        # a hole touches the plate's side: the fillet failed here once, was then put back by geometry (H-7) and has kept
        # its edges since BUG-5054
        fillet = J.objects_by_id(inspect(client))['CornerFillet']
        lane.check(not error and close(fillet['volume_mm3'], bracket_volume(50.0), 1e-5) and fillet.get('valid') and fillet['solids'] == 1,
                   '56 -> 50 mm: one valid solid with its four rounds (%.4f)' % bracket_volume(50.0), fillet['volume_mm3'])
        J.run_recipe(client, 'regen-60', J.bracket_regenerate(60.0), lane, 'regenerate to 60 mm')
        J.run_recipe(client, 'big', [step('CAD.FEATURE.EDIT', 'Edit', object='CornerFillet', property='Radius', value=mm(19.8))])
        lane.check(close(volume_of(inspect(client), 'CornerFillet'), bracket_volume(60.0, 19.8), 1e-5), '60 mm holds rounds of 19.8 mm')
        revision = head(client)
        client.tool('workflow_put', name='narrow', steps=J.bracket_regenerate(39.0, 'Regen39'), expected_revision=revision)
        ran, error = client.tool('workflow_run', name='narrow', expected_revision=revision)
        warnings = [w for s in ran.get('steps', []) for w in s.get('warnings', [])]
        lane.check(not error and any('BLOCKING: CornerFillet' in w for w in warnings),
                   'premise: 39 mm is too narrow for the rounds, and that is reported for CornerFillet', warnings or ran)
        objects = J.objects_by_id(inspect(client))
        lane.check(close(objects['CornerFillet']['volume_mm3'], objects['Body']['volume_mm3'], 1e-9),
                   'the edited Body is shown without the failed fillet (%.4f)' % objects['CornerFillet']['volume_mm3'])
        revision = head(client)
        client.tool('workflow_put', name='back', steps=J.bracket_regenerate(60.0, 'Regen60'), expected_revision=revision)
        ran, error = client.tool('workflow_run', name='back', expected_revision=revision)
        warnings = [w for s in ran.get('steps', []) for w in s.get('warnings', [])]
        lane.check(not error and any('CornerFillet' in w for w in warnings),
                   'BUG-1922: after the edit that restores a valid size the still-suppressed fillet is mentioned, not silent', warnings[:1])
        ran, error = J.run_recipe(client, 'repair', [step('CAD.FEATURE.SUPPRESS', 'Unsuppress', object='CornerFillet', suppressed=False)])
        repaired = J.objects_by_id(inspect(client))['CornerFillet']
        message = ran['steps'][0]['message'] if ran.get('steps') else str(ran)
        lane.check(ran.get('ok') and close(repaired['volume_mm3'], bracket_volume(60.0, 19.8), 1e-5),
                   'BUG-1920: the failed fillet can be repaired through MCP (unsuppress at 60 mm restores %.4f)' % bracket_volume(60.0, 19.8), message[:200])
        lane.check(ran.get('ok') or 'sketch attached' not in message,
                   'BUG-1921: the refusal to unsuppress names a real cause (no sketch is attached to the fillet)', message[:200])
        ran, error = J.run_recipe(client, 'edit-noop', [step('CAD.FEATURE.EDIT', 'Edit', object='CornerFillet', property='Radius', value=mm(4))])
        still = J.objects_by_id(inspect(client))['CornerFillet']
        lane.check(not (ran.get('ok') and not ran['steps'][0].get('warnings') and not close(still['volume_mm3'], bracket_volume(60.0), 1e-5)),
                   'BUG-1920: CAD.FEATURE.EDIT on the broken fillet is not a silent committed no-op', ran['steps'][0]['message'])
    finally:
        client.close()


@scenario
def j22_explicit_fillet_repair(folder):
    """BUG-1920/1921: automatic restore, named refusal, and explicit edge repair.

    R3-D now restores the suppressed fillet at 50 mm too. An impossible 100 mm radius supplies a real refusal;
    restoring the original radius and re-picking the four corners must recover the closed-form solid.
    """
    client = Client(folder)
    try:
        J.bracket_plain(client, lane, sizes=())
        J.run_recipe(client, 'sup', [step('CAD.FEATURE.SUPPRESS', 'Sup', object='CornerFillet', suppressed=True)])
        J.run_recipe(client, 'rg50', J.bracket_regenerate(50.0, 'R50'))
        broken = J.objects_by_id(inspect(client))['CornerFillet']
        lane.check(broken.get('suppressed') is True, 'inspection shows the suppressed fillet as suppressed', broken.get('suppressed'))
        ran, _ = J.run_recipe(client, 'unsup', [step('CAD.FEATURE.SUPPRESS', 'Un', object='CornerFillet', suppressed=False)])
        restored = J.objects_by_id(inspect(client))['CornerFillet']
        lane.check(ran.get('ok') and not restored.get('suppressed') and close(restored['volume_mm3'], bracket_volume(50.0), 1e-5),
                   'the topology change restores the fillet automatically at 50 mm', restored.get('volume_mm3'))
        J.run_recipe(client, 'sup-again', [step('CAD.FEATURE.SUPPRESS', 'SupAgain', object='CornerFillet', suppressed=True)])
        J.run_recipe(client, 'bad-radius', [step('CAD.FEATURE.EDIT', 'BadRadius', object='CornerFillet', property='Radius', value=mm(100))])
        ran, _ = J.run_recipe(client, 'unsup-bad-radius', [step('CAD.FEATURE.SUPPRESS', 'UnBadRadius', object='CornerFillet', suppressed=False)])
        message = ran['steps'][0]['message'] if ran.get('steps') else str(ran)
        lane.check(not ran.get('ok'), 'unsuppress with an impossible 100 mm fillet radius is refused', message[:300])
        lane.check('sketch attached' not in message and 'CornerFillet' in message and 'CAD.FEATURE.EDIT' in message,
                   'BUG-1921: the refusal names the fillet and the way out, not a sketch that does not exist', message[:400])
        J.run_recipe(client, 'repair-radius', [step('CAD.FEATURE.EDIT', 'RepairRadius', object='CornerFillet', property='Radius', value=mm(J.FILLET_R))])
        edges = J.corner_edges(inspect(client), width=50.0)
        lane.check(len(edges) == 4, 'four corner edges read back at 50 mm', edges)
        fixed_run, _ = J.run_recipe(client, 'repick', [step('CAD.FEATURE.EDIT', 'Repick', object='CornerFillet', property='Edges',
                                                            value=edges, unsuppress=True)])
        message = fixed_run['steps'][0]['message'] if fixed_run.get('steps') else str(fixed_run)
        fixed = J.objects_by_id(inspect(client))['CornerFillet']
        lane.check(fixed_run.get('ok') and not fixed.get('suppressed') and close(fixed['volume_mm3'], bracket_volume(50.0), 1e-5),
                   'BUG-1920: CAD.FEATURE.EDIT Edges + unsuppress restores the fillet (V(50) = %.4f)' % bracket_volume(50.0),
                   {'message': message[:300], 'suppressed': fixed.get('suppressed'), 'volume': fixed.get('volume_mm3')})
        bad, _ = J.run_recipe(client, 'repick-bad', [step('CAD.FEATURE.EDIT', 'Bad', object='CornerFillet', property='Edges', value=[9999])])
        lane.check(not bad.get('ok') or bad['steps'][0].get('warnings'),
                   'an out-of-range edge index is refused or warned, not silently kept', bad['steps'][0]['message'] if bad.get('steps') else bad)
    finally:
        client.close()


@scenario
def n931_execution_resume(folder):
    """N9-31 gap: execution_resume after the server process is gone (same checkpoint folder, new process)."""
    a_steps = J.bracket_a()
    first = Client(folder)
    try:
        revision = head(first)
        first.tool('workflow_put', name='bracket-a', steps=a_steps, expected_revision=revision)
        begun, error = first.tool('execution_begin', name='bracket-a', expected_revision=revision)
        lane.check(not error and begun.get('status') == 'ready', 'resume: execution_begin is ready', begun.get('status'))
        for index in range(4):
            receipt, error = first.tool('execution_step', request_id='r-%d' % index, expected_revision=head(first))
            lane.check(not error and receipt.get('result', {}).get('ok'), 'resume: step %d commits before the restart' % (index + 1))
    finally:
        first.close()
    second = Client(folder)
    try:
        resumed, error = second.tool('execution_resume')
        lane.check(not error and resumed.get('next_step') == 4 and resumed.get('status') == 'ready',
                   'execution_resume after a restart returns next_step 4, status ready',
                   {k: resumed.get(k) for k in ('next_step', 'status')} if isinstance(resumed, dict) else resumed)
        status, error = second.tool('execution_status')
        lane.check(not error and status.get('next_step') == 4, 'execution_status agrees with the resumed state', status.get('next_step'))
        lane.check(close(volume_of(inspect(second), 'Body'), 14400.0, 1e-6),
                   'the resumed document holds the padded plate (14400 mm3) built before the restart',
                   volume_of(inspect(second), 'Body'))
        for index in range(4, len(a_steps)):
            receipt, error = second.tool('execution_step', request_id='r-%d' % index, expected_revision=head(second))
            ok = not error and receipt.get('result', {}).get('ok')
            lane.check(ok, 'resume: step %d commits after the restart' % (index + 1), receipt if not ok else '')
            if not ok:
                return
        status, error = second.tool('execution_status')
        lane.check(status.get('status') == 'completed', 'resume: the run completes after the restart', status.get('status'))
        expected = 13200.0 - 2 * math.pi * 9 * 6
        lane.check(close(volume_of(inspect(second), 'Body'), expected, 1e-6),
                   'resume: the finished Body matches the closed form %.4f' % expected, volume_of(inspect(second), 'Body'))
    finally:
        second.close()


# ---------------------------------------------------------------------------------------------- recipe edits

@scenario
def j22_recipe_edit_preview_suppress(folder):
    client = Client(folder)
    try:
        revision = head(client)
        peek = [step('CAD.PRIMITIVE.CREATE', 'Peek', kind='box', name='Peek', length=mm(5), width=mm(5), height=mm(5))]
        client.tool('workflow_put', name='peek', steps=peek, expected_revision=revision)
        preview, error = client.tool('workflow_preview', name='peek', expected_revision=revision)
        lane.check(not error and preview.get('parent_unchanged') and preview['result']['ok'], 'workflow_preview runs a geometry recipe in a disposable document', str(preview)[:200])
        lane.check(head(client) == revision and not inspect(client)['objects'], 'the preview left the parent document empty and at its revision')
        client.tool('workflow_put', name='bracket-a', steps=J.bracket_a(60.0), expected_revision=revision)
        # BUG-1923 (H-1): the sketch recipe is previewable now. The old assertions here ("refused: geometry commands only")
        # recorded the limit; they are replaced by a positive preview check and a refusal that names its command.
        shown, error = client.tool('workflow_preview', name='bracket-a', expected_revision=revision)
        lane.check(not error and shown.get('parent_unchanged') and shown['result']['ok'],
                   'BUG-1923: workflow_preview of the sketch recipe (bracket A) runs in a disposable document', str(shown)[:200])
        lane.check(head(client) == revision and not inspect(client)['objects'],
                   'BUG-1923: the sketch-recipe preview left the parent document empty and at its revision')
        client.tool('workflow_put', name='mixed', expected_revision=revision, steps=J.bracket_a(60.0)[:2] + [
            step('DOC.SAVE', 'SaveIt')])
        refused, error = client.tool('workflow_preview', name='mixed', expected_revision=revision)
        lane.check(error and 'DOC.SAVE' in json.dumps(refused) and 'CAD.SKETCH' not in refused.get('message', ''),
                   'BUG-1923: a recipe the staging cannot show is refused naming the command (DOC.SAVE) and the reason', str(refused)[:300])
        ran, error = client.tool('workflow_run', name='bracket-a', expected_revision=revision)
        lane.check(not error and ran['ok'], 'workflow_run commits bracket A')
        lane.check(close(volume_of(inspect(client), 'Body'), 13200 - 2 * math.pi * 9 * 6, 1e-6), 'Body = 12860.7080 after the holes')
        edited, error = client.tool('workflow_edit', name='bracket-a', steps=J.bracket_a(70.0), expected_revision=head(client))
        lane.check(not error, 'workflow_edit versions the recipe on its base (width 70)', str(edited)[:160])
        ran, error = client.tool('workflow_run', name='bracket-a', expected_revision=head(client))
        lane.check(not error and ran['ok'], 'the edited recipe runs on the restored base')
        lane.check(close(volume_of(inspect(client), 'Body'), 70 * 40 * 6 - 1200 - 2 * math.pi * 9 * 6, 1e-6),
                   'edited Body = 70*40*6 - 1200 - 339.292 = %.4f' % (70 * 40 * 6 - 1200 - 2 * math.pi * 9 * 6))
        suppressed, error = client.tool('workflow_suppress', name='bracket-a', step_id='Hole1', expected_revision=head(client))
        lane.check(not error, 'workflow_suppress removes the second hole step', str(suppressed)[:160])
        ran, error = client.tool('workflow_run', name='bracket-a', expected_revision=head(client))
        lane.check(not error and ran['ok'] and len(ran['steps']) == len(J.bracket_a()) - 1, 'the suppressed recipe runs with one step fewer')
        lane.check(close(volume_of(inspect(client), 'Body'), 70 * 40 * 6 - 1200 - math.pi * 9 * 6, 1e-6),
                   'one hole only: Body = %.4f' % (70 * 40 * 6 - 1200 - math.pi * 9 * 6))
        missing, error = client.tool('workflow_suppress', name='bracket-a', step_id='NoSuchStep', expected_revision=head(client))
        lane.check(error and 'Unknown' in json.dumps(missing), 'suppressing an unknown step is refused', missing)
        forward, error = client.tool('workflow_put', name='bad', steps=[step('CAD.PAD', 'P', profile=J.codec()[1]('Nope'), length=mm(5))],
                                     expected_revision=head(client))
        lane.check(error and 'forward' in json.dumps(forward).lower(), 'a forward reference is refused at workflow_put', forward)
        bare, error = client.tool('workflow_put', name='bad2', steps=[{'command_id': 'CAD.PAD', 'schema_version': 1, 'step_id': 'p',
                                                                         'params': {'length': 5.0}}], expected_revision=head(client))
        lane.check(error, 'a bare-number dimension is refused at workflow_put', str(bare)[:200])
    finally:
        client.close()


# ---------------------------------------------------------------------------------------------- trust (headless)

@scenario
def trust_headless(folder):
    client = Client(folder)
    try:
        revision = head(client)
        a_steps = J.bracket_a()
        client.tool('workflow_put', name='bracket-a', steps=a_steps, expected_revision=revision)
        client.tool('execution_begin', name='bracket-a', expected_revision=revision)
        for index in range(4):  # sketch .. pad
            client.tool('execution_step', request_id='t-%d' % index, expected_revision=head(client))
        before = {k: v for k, v in J.fingerprint(inspect(client)).items()}
        revision = head(client)
        cancelled, error = client.tool('execution_control', action='cancel')
        lane.check(not error and cancelled.get('status') == 'cancelled', 'execution_control cancel stops the run', cancelled.get('status'))
        after_cancel, error = client.tool('execution_step', request_id='t-late', expected_revision=head(client))
        lane.check(error and 'not ready' in json.dumps(after_cancel), 'a step after cancel is refused (no orphan job)', after_cancel)
        lane.check(head(client) == revision and not J.fingerprint_diff(before, J.fingerprint(inspect(client))),
                   'cancel left the model exactly as the last committed step (no partial commit)')
        again, error = client.tool('execution_control', action='cancel')
        lane.check(error, 'cancelling a stopped execution is refused', again)

        # failed step then checkpoint restore
        stable = J.fingerprint(inspect(client))
        stable_committed = sum(e.get('status') == 'COMMITTED' for e in client.tool('workflow_state')[0]['history'])
        checkpoint, error = client.tool('workflow_checkpoint', label='before the bad step')
        bad_steps = [step('CAD.POCKET', 'BadPocket', base='Body', profile='NoSuchSketch', depth=mm(5), body='Body')]
        revision = head(client)
        put, error = client.tool('workflow_put', name='bad', steps=bad_steps, expected_revision=revision)
        if not error:
            client.tool('execution_begin', name='bad', expected_revision=revision)
            receipt, error = client.tool('execution_step', request_id='bad-0', expected_revision=revision)
            # PLAN-024 BUG-2819: a failed step is a normal reply with isError set
            lane.check(error and receipt['result']['ok'] is False and receipt['status'] == 'failed',
                       'a failing step is reported failed, typed', (receipt.get('error_code'), receipt['result']['steps'][0]['message'][:120]))
            lane.check(head(client) == revision and not J.fingerprint_diff(stable, J.fingerprint(inspect(client))),
                       'the failed step committed nothing (revision and geometry unchanged)')
            after_history = client.tool('workflow_state')[0]['history']
            lane.check(sum(e.get('status') == 'COMMITTED' for e in after_history) == stable_committed and after_history[-1].get('status') == 'FAILED',
                       'the journal gained no COMMITTED entry for the failed step (a name no object has is refused before the start: FAILED)', [e.get('status') for e in after_history][-3:])
            retry, error = client.tool('execution_step', request_id='bad-0', expected_revision=revision)
            lane.check(error and retry == receipt, 'the failed receipt is durable: a retry returns it')
        else:
            lane.check(True, 'the bad step was refused already at workflow_put (earlier is fine)', str(put)[:160])
        restored, error = client.tool('workflow_restore', checkpoint_id=checkpoint['id'])
        lane.check(not error, 'workflow_restore after the failed step', restored)
        lane.check(not J.fingerprint_diff(stable, J.fingerprint(inspect(client))), 'the restored branch equals the pre-failure geometry', J.fingerprint_diff(stable, J.fingerprint(inspect(client)))[:4])
        unknown, error = client.tool('workflow_restore', checkpoint_id='00000000-0000-0000-0000-000000000000')
        lane.check(error and 'is not with the model' in json.dumps(unknown),  # M7 D-B093-2 wording
                   'restoring an unknown checkpoint is refused', unknown)
        lane.check(client.alive(), 'the server survived every refusal')

        # two servers on one checkpoint directory
        second = None
        try:
            second = Client(folder, reply_timeout=20)
            # PLAN-024 BUG-2908: the refused server answers initialize with a JSON-RPC error naming the host lock
            first = (second.transcript[0]['response'] if second.transcript else {}).get('error') or {}
            lane.check((first.get('data') or {}).get('reason') == 'host_locked',
                       'a second server on the same checkpoint directory is refused (JSON-RPC error, host lock)', first)
        except AssertionError as exc:
            lane.check(True, 'a second server on the same checkpoint directory is refused (no reply, host lock)', str(exc)[:160])
        finally:
            if second is not None:
                second.close()
        log = (folder / 'server.log').read_text(encoding='utf-8', errors='replace')
        lane.check(client.alive(), 'the first server is unaffected by the refused second one', log[-100:])
    finally:
        client.close()
    # the refused second host names its cause on stderr
    if True:
        lock_folder = folder / 'lock'
        first = Client(lock_folder)
        try:
            import subprocess
            probe = subprocess.run([J.python_interpreter(), '-c',
                                    f"import sys; sys.path.insert(0,{J.foamcad_bin()!r}); import runpy,FoamApp; "
                                    f"sys.path.insert(0,{str(J.MODULE)!r}); sys.argv=['x','--checkpoints',{str(lock_folder / 'checkpoints')!r}]; "
                                    "runpy.run_module('foamcad.agent.mcp',run_name='__main__')"],
                                   input='', capture_output=True, text=True, timeout=120)
            lane.check(probe.returncode != 0 and 'Another MCP host owns this checkpoint directory' in probe.stderr,
                       'the refused second host names the cause on stderr (exit %s)' % probe.returncode, probe.stderr.strip()[-160:])
        finally:
            first.close()


# ---------------------------------------------------------------------------------------------- J25 CFD

def import_brep(client, shape_writer, name, folder):
    path = folder / (name + '.brep')
    shape_writer(str(path))
    result = J.run_recipe(client, 'import-' + name, [step('DOC.IMPORT.BREP', 'Import', path=str(path))])[0]
    return result


@scenario
def j25_fixture_a_autoprep(folder):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _autoprep_fixture as fx
    client = Client(folder)
    try:
        shape = fx.build_shape()
        folder.mkdir(parents=True, exist_ok=True)
        ran = import_brep(client, shape.exportBrep, 'DirtyAssembly', folder)
        lane.check(ran.get('ok'), 'DOC.IMPORT.BREP imports the dirty assembly', [s['message'] for s in ran.get('steps', [])][:2])
        inspection = inspect(client)
        dirty = J.objects_by_id(inspection).get('DirtyAssembly')
        lane.check(dirty is not None, 'the imported object is named DirtyAssembly', list(J.objects_by_id(inspection)))
        if dirty is None:
            return
        sum_solid = sum(s.Volume for s in shape.Solids)
        lane.check(close(sum_solid, 19991.579532, 1e-6), 'fixture oracle: sum of solid volumes 19991.579532 (%.6f)' % sum_solid)
        lane.check(dirty['solids'] == 3, 'dirty assembly has 3 solids', dirty['solids'])
        passage = next(i for i, f in enumerate(dirty['faces'], 1)
                       if f['surface_type'] == 'cylinder' and abs(f['area_mm2'] - math.pi * 0.8 * 10) < 1e-6)
        analysis = J.run_recipe(client, 'analyze', [step('PREP.ANALYZE', 'Analyze', target='DirtyAssembly', gap=mm(0.1), interference=True)])[0]
        report = J.artifact(analysis, 'prep_report') or J.artifact(analysis, 'geometry_report') or {}
        kinds = json.dumps([a for s in analysis.get('steps', []) for a in s.get('artifacts', [])])
        lane.check(analysis.get('ok') and ('0.05' in kinds or 'gap' in kinds.lower()) and ('overlap' in kinds.lower() or 'interference' in kinds.lower()),
                   'PREP.ANALYZE reports the 0.05 mm gap and the overlap', kinds[:200])
        protected = J.run_recipe(client, 'protect', [step('PREP.PROTECT', 'Protect', target='DirtyAssembly', faces=[passage], label='bleed passage')])[0]
        lane.check(protected.get('ok'), 'PREP.PROTECT accepts the passage face', protected.get('steps', [{}])[0].get('message'))
        revision = head(client)
        refused = J.run_recipe(client, 'defeature', [step('PREP.DEFEATURE.HOLE', 'Defeature', target='DirtyAssembly', faces=[passage])])[0]
        text = json.dumps(refused).lower()
        lane.check(not refused.get('ok') and 'protect' in text, 'PREP.DEFEATURE.HOLE on the protected bore is refused naming the protection',
                   refused.get('steps', [{}])[0].get('message', '')[:160])
        lane.check(head(client) == revision, 'the refusal committed nothing')

        before_objects = len(inspect(client)['objects'])
        revision = head(client)
        client.tool('workflow_put', name='autoprep', steps=[step('PREP.AUTO', 'Auto', target='DirtyAssembly', preset='external_aero')], expected_revision=revision)
        preview, error = client.tool('workflow_preview', name='autoprep', expected_revision=revision)
        lane.check(not error, 'workflow_preview of PREP.AUTO answers (staged document)', str(preview)[:200])
        lane.check(head(client) == revision and len(inspect(client)['objects']) == before_objects, 'the staged Auto-Prep changed nothing in the document')
        applied, error = client.tool('workflow_run', name='autoprep', expected_revision=revision)
        lane.check(not error and applied['ok'] and head(client) != revision, 'PREP.AUTO applies as one new revision', applied['steps'][0]['message'])
        auto = J.artifact(applied, 'autoprep_report') or {}
        lane.check(auto.get('changed') is True and auto.get('ready') is False, 'report: changed, not ready (gap reported, not closed)',
                   {k: auto.get(k) for k in ('changed', 'ready')})
        lane.check((auto.get('protected') or {}).get('intact') is True, 'report: protection intact', auto.get('protected'))
        inspection = inspect(client)
        objects = J.objects_by_id(inspection)
        result_id = next((i for i in objects if i != 'DirtyAssembly' and objects[i].get('solids') == 2), None)
        lane.check(result_id is not None and 'DirtyAssembly' in objects, 'an auto-prep result (the second object, 2 solids) exists and the original is kept', list(objects))
        if result_id is None:
            return
        result = objects[result_id]
        lane.check(result['solids'] == 2, 'duplicate solid removed (3 -> 2 solids)', result['solids'])
        lane.check(close(result['volume_mm3'], 13994.973452, 1e-6) or close(result['volume_mm3'], 13991.580532, 1e-6),
                   'prepared volume %.6f (N9-25 oracle: 13991.580532 after the small-feature clean, 13994.973452 without it)' % result['volume_mm3'])
        bore = [f for f in result['faces'] if f['surface_type'] == 'cylinder' and abs(f['area_mm2'] - math.pi * 0.8 * 10) < 1e-6]
        lane.check(len(bore) == 1, 'the 0.8 mm passage wall (area 25.132741) survives auto-prep', len(bore))
        # repeat is a no-op
        revision = head(client)
        count = len(inspection['objects'])
        client.tool('workflow_put', name='autoprep2', steps=[step('PREP.AUTO', 'Auto2', target=result_id, preset='external_aero')], expected_revision=revision)
        second, error = client.tool('workflow_run', name='autoprep2', expected_revision=revision)
        again = J.artifact(second, 'autoprep_report') or {}
        lane.check(not error and again.get('changed') is False, 'repeat Auto-Prep reports changed=False', again.get('changed'))
        after = inspect(client)
        lane.check(len(after['objects']) == count, 'repeat Auto-Prep created no object', len(after['objects']) - count)
        lane.check(close(J.objects_by_id(after)[result_id]['volume_mm3'], result['volume_mm3'], 1e-9), 'repeat Auto-Prep left the volume unchanged')
        # enclosure + fluid
        enclosure = J.run_recipe(client, 'enclosure', [step('CFD.ENCLOSURE.BOX', 'Enc', around=[result_id], name='Farfield', subtract_obstacles=True,
                                                          margins={'upstream': mm(30), 'downstream': mm(60), 'side': mm(20), 'top': mm(20), 'bottom': mm(20)})])[0]
        lane.check(enclosure.get('ok'), 'CFD.ENCLOSURE.BOX with subtract_obstacles', enclosure['steps'][0]['message'])
        objects = J.objects_by_id(inspect(client))
        fluids = [o for i, o in objects.items() if o.get('solids') == 1 and i not in (result_id, 'DirtyAssembly') and o['volume_mm3'] > 100000]
        lane.check(len(fluids) >= 1 and any(close(o['volume_mm3'], 480150 - 13994.973452, 1e-6) for o in fluids),
                   'fluid volume = 480150 - 13994.973452 (auto-prepped solids) = 466155.026548 (rel 1e-6)', [round(o['volume_mm3'], 3) for o in fluids])
    finally:
        client.close()


@scenario
def j25_fixture_b_manifold(folder):
    import Part
    from FoamApp import Vector as V
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _volume_fixtures as vx
    client = Client(folder)
    try:
        half, rp, rs = 60.0, 4.0, 15.0
        block = Part.makeBox(2 * half, 2 * half, 2 * half, V(-half, -half, -half))
        cyl = lambda d: Part.makeCylinder(rp, half + 10 if d != (0, 0, 1) else 40.0, V(0, 0, 0), V(*d))  # noqa: E731
        wall = block.cut([Part.makeSphere(rs), cyl((1, 0, 0)), cyl((-1, 0, 0)), cyl((0, 1, 0)), cyl((0, 0, 1))])
        compound = Part.makeCompound([wall, wall.copy()])
        ran = import_brep(client, compound.exportBrep, 'DirtyManifold', folder)
        lane.check(ran.get('ok'), 'DOC.IMPORT.BREP imports the duplicated manifold walls')
        dirty = J.objects_by_id(inspect(client)).get('DirtyManifold')
        lane.check(dirty is not None and dirty['solids'] == 2, 'two solids (the wall stored twice)', dirty and dirty['solids'])
        deduped = J.run_recipe(client, 'dedupe', [step('PREP.REMOVE_DUPLICATES', 'Dedupe', target='DirtyManifold', name='Manifold')])[0]
        lane.check(deduped.get('ok'), 'PREP.REMOVE_DUPLICATES', deduped['steps'][0]['message'])
        objects = J.objects_by_id(inspect(client))
        manifold = objects.get('Manifold')
        lane.check(manifold is not None and manifold['solids'] == 1, 'duplicates removed -> 1 solid', manifold and manifold['solids'])
        detected = J.run_recipe(client, 'detect', [step('CFD.DETECT_OPENINGS', 'Detect', walls=['Manifold'])])[0]
        text = json.dumps([a for s in detected.get('steps', []) for a in s.get('artifacts', [])])
        ids = sorted(set(__import__('re').findall(r'Manifold:O\d+', text)))
        lane.check(detected.get('ok') and len(ids) == 3, 'three openings detected', ids)
        port_area = math.pi * rp * rp
        areas = sorted(set(round(float(x), 6) for x in __import__('re').findall(r'"area_mm2": ([0-9.]+)', text)))
        lane.check(any(abs(a - port_area) < 1e-4 for a in areas), 'a detected opening has area pi*r^2 = %.6f' % port_area, areas[:6])
        revision = head(client)
        count = len(inspect(client)['objects'])
        leak = J.run_recipe(client, 'leak', [step('CFD.EXTRACT_INTERNAL', 'Leak', walls=['Manifold'], caps_accepted=ids[:2],
                                                   seed=[mm(0), mm(0), mm(0)], name='Fluid')])[0]
        leak_text = json.dumps(leak)
        lane.check(not leak.get('ok') and ids[2] in leak_text, 'extraction with 2 of 3 caps is refused and names the open opening %s' % ids[2],
                   leak['steps'][0]['message'][:160])
        lane.check(head(client) == revision and len(inspect(client)['objects']) == count, 'the refused extraction created nothing')
        extracted = J.run_recipe(client, 'extract', [step('CFD.EXTRACT_INTERNAL', 'Extract', walls=['Manifold'], caps_accepted=ids,
                                                           seed=[mm(0), mm(0), mm(0)], name='Fluid')])[0]
        lane.check(extracted.get('ok'), 'extraction with all three caps', extracted['steps'][0]['message'][:160])
        objects = J.objects_by_id(inspect(client))
        fluid = next((o for i, o in objects.items() if i.startswith('Fluid')), None)
        expected = vx.plenum_volume(rs, rp, [half, half, half, 40.0])
        lane.check(fluid is not None and close(fluid['volume_mm3'], expected, 1e-6) and fluid['solids'] == 1 and fluid.get('valid'),
                   'fluid volume %.6f = closed form %.6f (rel 1e-6)' % (fluid['volume_mm3'] if fluid else -1, expected))
        lane.check(fluid is not None and len(fluid['faces']) == 9, 'fluid has 9 faces (3 caps + 6)', fluid and len(fluid['faces']))
    finally:
        client.close()


def build_shell_box(client):
    J.run_recipe(client, 'shell-a', J.shell_box_a(), lane, 'shell box (cube + open-top shell)')
    objects = J.objects_by_id(inspect(client))
    shell = objects['Shell']
    rim = next(i for i, f in enumerate(shell['faces'], 1) if f['normal'][2] > 0.999 and abs(f['centroid_mm'][2] - 20) < 1e-6)
    J.run_recipe(client, 'shell-x', J.shell_box_extract(rim), lane, 'extract the fluid through the open rim')
    objects = J.objects_by_id(inspect(client))
    fluid_id = next((i for i in objects if i.startswith('Fluid')), None)
    lane.check(fluid_id is not None and close(objects[fluid_id]['volume_mm3'], 4608.0, 1e-6),
               'fluid cavity 16*16*18 = 4608', fluid_id and objects[fluid_id]['volume_mm3'])
    n_shell, n_fluid = len(objects['Shell']['faces']), len(objects[fluid_id]['faces'])
    regions = [step('SEM.SURFACE.CREATE', 'Wall', name='Housing wall', role='wall', members=['Shell.Face%d' % i for i in range(1, n_shell + 1)]),
               step('SEM.SURFACE.CREATE', 'Boundary', name='Fluid boundary', role='wall', members=['%s.Face%d' % (fluid_id, i) for i in range(1, n_fluid + 1)]),
               step('SEM.VOLUME.CREATE', 'Air', name='Air', role='fluid_volume', members=[fluid_id])]
    J.run_recipe(client, 'regions', regions, lane, 'semantic regions on walls and fluid')
    regions_answer, error = client.tool('query', query_id='QUERY.SEMANTIC_REGIONS')
    text = json.dumps(regions_answer)
    lane.check(not error and 'Housing wall' in text and 'Air' in text, 'QUERY.SEMANTIC_REGIONS names the three regions', text[:200])
    return fluid_id, rim


def validate_package(client, label):
    result = J.run_recipe(client, 'validate-' + label, [step('PUB.VALIDATE_PACKAGE', 'Validate', require_fluid_volume=True)])[0]
    return J.artifact(result, 'package_validation') or {}


@scenario
def j25_shell_box_publish(folder):
    client = Client(folder)
    try:
        fluid_id, rim = build_shell_box(client)
        payload = validate_package(client, 'fresh')
        lane.check(payload.get('publishable') is True, 'fresh model: PUB.VALIDATE_PACKAGE publishable', payload.get('blocking'))
        out = folder / 'package-ok'
        published = J.run_recipe(client, 'publish-ok', [step('PUB.PUBLISH_PACKAGE', 'Publish', output_dir=str(out))])[0]
        lane.check(published.get('ok') and (out / 'manifest.json').is_file(), 'PUB.PUBLISH_PACKAGE writes manifest.json at the fresh state',
                   published['steps'][0]['message'][:160])
        if (out / 'manifest.json').is_file():
            manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
            lane.check(isinstance(manifest, dict) and manifest, 'manifest.json parses (independent json reader)', list(manifest)[:8])

        # leg 2: a followed edit. The fluid follows (3332) and every name stays on its own face (PLAN-038).
        thick = J.run_recipe(client, 'thicker', [step('CAD.FEATURE.SET', 'Thicker', object='Shell', property='Value', value=mm(-3))])[0]
        warnings = thick['steps'][0].get('warnings', [])
        lane.check(any('re-extracted' in w for w in warnings), 'wall 3 mm: the fluid is re-extracted', warnings)
        objects = J.objects_by_id(inspect(client))
        lane.check(close(objects[fluid_id]['volume_mm3'], 3332.0, 1e-6), 'fluid cavity 14*14*17 = 3332', objects[fluid_id]['volume_mm3'])
        lane.check(thick.get('ok'), 'the names follow the thicker wall without a review', thick['steps'][0]['message'][:160])
        # leg 2b: a slot leaves a critical name on two faces: that needs a human review
        zero, five = mm(0), mm(5)
        split = J.run_recipe(client, 'split-inlet', [
            step('CAD.PRIMITIVE.CREATE', 'Duct', kind='box', name='Duct', length=mm(20), width=mm(20), height=mm(20),
                 position=[mm(100), zero, zero]),
            step('SEM.SURFACE.CREATE', 'Inlet', name='Duct inlet', role='inlet', members=['Duct.Face1']),
            step('CAD.PRIMITIVE.CREATE', 'Slot', kind='box', name='Slot', length=five, width=five, height=mm(40),
                 position=[mm(98), mm(8), mm(-10)]),
            step('DIRECT.COMBINE.SUBTRACT', 'Cut', base='Duct', tool='Slot')])[0]
        lane.check((not split.get('ok')) and 'requires review' in json.dumps(split), 'the cut that splits the inlet reports ok=False "requires review" (by design)',
                   split['steps'][-1]['message'][:160])
        payload = validate_package(client, 'after-thicker')
        ids = [b['id'] for b in payload.get('blocking', [])]
        lane.check(payload.get('publishable') is False and 'SEMANTIC.UNRESOLVED_REVIEW' in ids,
                   'publication is blocked by SEMANTIC.UNRESOLVED_REVIEW until a human reviews', ids)
        out2 = folder / 'package-review'
        refused = J.run_recipe(client, 'publish-review', [step('PUB.PUBLISH_PACKAGE', 'Publish', output_dir=str(out2))])[0]
        lane.check(not refused.get('ok') and not (out2 / 'manifest.json').exists(), 'PUB.PUBLISH_PACKAGE refuses and writes nothing while review is open',
                   refused['steps'][0]['message'][:200])
        accept = J.run_recipe(client, 'accept-all', [step('SEM.REVIEW.ACCEPT_ALL', 'Accept')])[0]
        lane.check(not accept.get('ok'), 'the agent cannot resolve the review itself (SEM.REVIEW.ACCEPT_ALL is human-only)',
                   accept['steps'][0]['message'][:200])
        text = accept['steps'][0]['message'].lower()
        lane.check('human' in text or 'person' in text or 'gui' in text,
                   'BUG-1925: the refusal says the review decision is for a human (not just that it failed)', accept['steps'][0]['message'][:300])
    finally:
        client.close()

    # leg 3 (fresh server): a wall that goes away makes the fluid stale and publication refuses it. A thickness of 12 mm
    # is no such change: no wall comes of it, so the shell refuses it and all stays as it was (BUG-5116).
    client = Client(folder / 'stale')
    try:
        fluid_id, rim = build_shell_box(client)
        thick = J.run_recipe(client, 'too-thick', [step('CAD.FEATURE.SET', 'TooThick', object='Shell', property='Value', value=mm(-12))])[0]
        lane.check(not thick.get('ok') and 'wall did not come out right' in thick['steps'][0]['message'],
                   'a thickness that leaves no room is refused', thick['steps'][0]['message'][:200])
        payload = validate_package(client, 'too-thick')
        lane.check(payload.get('publishable') is True, 'after the refusal the 2 mm shell and its fluid are publishable', payload.get('blocking'))
        broken = J.run_recipe(client, 'broken', [step('CAD.FEATURE.SUPPRESS', 'Broken', object='Shell', suppressed=True)])[0]
        lane.check(any('out-of-date' in w for s in broken.get('steps', []) for w in s.get('warnings', [])),
                   'a change the fluid cannot follow is flagged', [s.get('warnings') for s in broken.get('steps', [])])
        payload = validate_package(client, 'stale')
        stale_rows = [b for b in payload.get('blocking', []) if 'STALE' in b['id']]
        lane.check(payload.get('publishable') is False and any(fluid_id in r['why'] for r in stale_rows),
                   'stale fluid: not publishable, the finding names %s' % fluid_id, stale_rows)
        out = folder / 'package-stale'
        refused = J.run_recipe(client, 'publish-stale', [step('PUB.PUBLISH_PACKAGE', 'Publish', output_dir=str(out))])[0]
        lane.check(not refused.get('ok') and fluid_id in json.dumps(refused) and not (out / 'manifest.json').exists(),
                   'PUB.PUBLISH_PACKAGE refuses the stale fluid and writes nothing', refused['steps'][0]['message'][:200])
        J.run_recipe(client, 'unbreak', [step('CAD.FEATURE.SUPPRESS', 'Back', object='Shell', suppressed=False)])
        payload = validate_package(client, 'back')
        lane.check(not any('STALE' in b['id'] for b in payload.get('blocking', [])),
                   'bringing the wall back clears the stale-fluid finding', [b['id'] for b in payload.get('blocking', [])])
    finally:
        client.close()


@scenario
def j23_assembly_model(folder):
    """N9-23 model side through MCP: repeated components, replace, mass, BOM, interference, ground/DOF, bundle round trip.

    Declared limits (not passes): per-occurrence configuration (BUG-1614), assembly drag (CAD.ASSEMBLY.DRAG needs the GUI
    solver loop), drawings/BOM balloons (N9-23 GUI lane)."""
    client = Client(folder)
    try:
        def pos(x, y, z):
            return [mm(x), mm(y), mm(z)]

        def box(name, length, width, height):
            return step('CAD.PRIMITIVE.CREATE', name, kind='box', name=name, length=mm(length), width=mm(width), height=mm(height))

        def run(name, steps):
            result = J.run_recipe(client, name, steps, lane, name)[0]
            return result, [J.artifact(result, kind) for kind in ('assembly_operation',)][0]
        run('parts', [box('Base', 40, 40, 10), box('Pin', 4, 4, 20)])
        run('assembly', [step('CAD.ASSEMBLY.CREATE', 'Asm', name='Asm')])
        run('insert', [step('CAD.ASSEMBLY.INSERT', 'I1', fix_first=False, assembly='Asm', source='Base', name='BaseLink', position=pos(0, 0, 0)),
                       step('CAD.ASSEMBLY.INSERT', 'I2', fix_first=False, assembly='Asm', source='Pin', name='PinLink', position=pos(0, 0, 10))])
        _, pattern = run('pattern', [step('CAD.ASSEMBLY.PATTERN', 'P', assembly='Asm', kind='linear', target='PinLink', count=4, spacing=mm(8), direction='X')])
        lane.check(pattern and pattern.get('created') == ['PinLink_lin1', 'PinLink_lin2', 'PinLink_lin3'],
                   'linear pattern, count 4 with the original: 3 new occurrences', pattern and pattern.get('created'))
        links = [o['id'] for o in inspect(client)['objects'] if o['type'] == 'App::Link']
        lane.check(len(links) == 5, 'five link occurrences (1 base + 4 pins)', links)

        def mass():
            result = J.run_recipe(client, 'mass', [step('CAD.ASSEMBLY.MASS', 'M', assembly='Asm', density=7850)])[0]
            return J.artifact(result, 'assembly_mass') or {}
        total = mass()
        expected_volume = 16000 + 4 * 320
        lane.check(close(total.get('total_volume_mm3'), expected_volume, 1e-9) and close(total.get('total_mass_kg'), expected_volume * 7850e-9, 1e-9),
                   'mass: volume %d mm^3, %.6f kg at 7850 kg/m^3' % (expected_volume, expected_volume * 7850e-9), {k: total.get(k) for k in ('total_volume_mm3', 'total_mass_kg')})
        run('pin2', [box('Pin2', 6, 6, 20)])
        _, replaced = run('replace', [step('CAD.ASSEMBLY.REPLACE', 'R', assembly='Asm', source='Pin2', target='PinLink_lin1')])
        lane.check(replaced and replaced.get('old_source') == 'Pin' and replaced.get('new_source') == 'Pin2', 'replace swaps one occurrence definition', replaced)
        total = mass()
        expected_volume = 16000 + 3 * 320 + 720
        lane.check(close(total.get('total_volume_mm3'), expected_volume, 1e-9) and close(total.get('total_mass_kg'), expected_volume * 7850e-9, 1e-9),
                   'mass after replace: %d mm^3, %.6f kg' % (expected_volume, expected_volume * 7850e-9), {k: total.get(k) for k in ('total_volume_mm3', 'total_mass_kg')})
        bom = J.run_recipe(client, 'bom', [step('CAD.ASSEMBLY.BOM', 'B', assembly='Asm', mode='flat')])[0]
        rows = {r['source_object']: r['quantity'] for r in (J.artifact(bom, 'assembly_operation') or {}).get('rows', [])}
        lane.check(rows == {'Base': 1, 'Pin': 3, 'Pin2': 1}, 'flat BOM quantities Base 1, Pin 3, Pin2 1', rows)
        run('buried', [step('CAD.ASSEMBLY.INSERT', 'I3', fix_first=False, assembly='Asm', source='Pin', name='Buried', position=pos(10, 10, 0))])
        report = J.artifact(J.run_recipe(client, 'interference', [step('CAD.ASSEMBLY.INTERFERENCE', 'X', assembly='Asm')])[0], 'interference_report') or {}
        pairs = {(p['left'], p['right']): p for p in report.get('pairs', [])}
        buried = pairs.get(('BaseLink', 'Buried')) or pairs.get(('Buried', 'BaseLink')) or {}
        lane.check(buried.get('interferes') is True and close(buried.get('common_volume_mm3'), 4 * 4 * 10, 1e-6),
                   'interference: the pin buried in the base shares 4*4*10 = 160 mm^3', {k: buried.get(k) for k in ('interferes', 'common_volume_mm3')})
        touching = pairs.get(('BaseLink', 'PinLink')) or {}
        lane.check(touching.get('interferes') is False and touching.get('contact_only') is True, 'a pin resting on the base is contact only, not an interference')
        J.run_recipe(client, 'ground', [step('CAD.ASSEMBLY.GROUND', 'G', assembly='Asm', target='BaseLink')], lane, 'ground the base')
        dof = J.artifact(J.run_recipe(client, 'dof', [step('CAD.ASSEMBLY.DOF', 'D', assembly='Asm')])[0], 'assembly_operation') or {}
        lane.check(dof.get('grounded') == ['BaseLink'] and dof.get('dof') == 0 and len(dof.get('unconnected', [])) == 5,
                   'DOF: base grounded, five unjoined occurrences reported', {k: dof.get(k) for k in ('grounded', 'dof', 'unconnected')})
        bundle = folder / 'asm-bundle'
        exported, error = client.tool('workflow_export', directory=str(bundle))
        lane.check(not error and (bundle / 'model.foamcad').is_file(), 'workflow_export of the assembly document', str(exported)[:160])
        doc = FoamApp.openDocument(str(bundle / 'model.foamcad'))
        try:
            reread = sorted(o.Name for o in doc.Objects if o.TypeId == 'App::Link')
            lane.check(len(reread) == 6, 'bundle reopened by FoamCAD: six link occurrences survive', reread)
        finally:
            FoamApp.closeDocument(doc.Name)
    finally:
        client.close()


# ---------------------------------------------------------------------------------------------- finish

code = lane.finish(OUT)
print('EVIDENCE FOLDER: %s' % OUT, flush=True)
sys.stdout.flush()
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(code)
