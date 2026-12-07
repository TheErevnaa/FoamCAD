# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2721: a native crash in a tool call does not take the headless MCP server from its client.

Headless (FoamCADCmd starts the server as the launcher does, `Host/mcp_entry.py`, and talks JSON-RPC to it). The
crash is real: with FOAMCAD_MCP_TEST_CRASH=CrashHere in the server's environment, the kernel child reads a null
pointer (an access violation) when the recipe step `CrashHere` starts, and the process ends with a non-zero exit
code (seen: 3 with FoamApp loaded, 0xC0000005 in a plain Python).

  * the supervised server lists the same tools and gives the same results as the server module run directly;
  * a workflow_run that crashes in its second step is answered with KERNEL_CRASH: step, operation and object named,
    exit code, retryable, and what was restored;
  * the server process is the same one afterwards, and the document is at the revision it had before the call:
    workflow_state (recipes, history) and document_inspect are what they were, the crashed run's first step is gone;
  * the next recipe builds (closed-form volume) and a checkpoint is written to the same folder;
  * a dry run that crashes, and a second crash, are handled the same way;
  * the same with no checkpoint folder (a document that only exists in memory) and with --document (a file);
  * a session_status round trip through the supervisor costs well under a millisecond more than without it; the
    cost of the recovery point on a call that changes the document (workflow_put) is measured and printed.

Run:  Distribution/run_checks.py --filter bug2721_mcp_crash_isolation
Env:  FOAMCAD_BUG2721_OUT (evidence folder; default a temporary one).
"""
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import Client, Lane, mm, step  # noqa: E402

lane = Lane('bug2721_mcp_crash_isolation')
OUT = Path(os.environ.get('FOAMCAD_BUG2721_OUT') or tempfile.mkdtemp(prefix='bug2721-'))
ENTRY = J.MODULE / 'Host' / 'mcp_entry.py'
CRASH = {'FOAMCAD_MCP_TEST_CRASH': 'CrashHere'}


def supervised(name, **options):
    return Client(OUT / name, entry=ENTRY, env=CRASH, **options)


def crashing_recipe(edges):
    """A box that builds, then the fillet step whose id the crash hook waits for."""
    return [step('CAD.PRIMITIVE.CREATE', 'Extra', kind='box', name='Extra', length=mm(5), width=mm(5), height=mm(5)),
            step('CAD.FILLET', 'CrashHere', base='Body', edges=list(edges), radius=mm(J.FILLET_R), name='CornerFillet')]


def picture(client):
    """What a client can read of the model: state (revision, recipes, history) and the inspection."""
    inspection = client.tool('document_inspect')[0]
    for row in inspection.get('objects', []):
        if isinstance(row.get('parents'), list):
            row['parents'] = sorted(row['parents'])  # the kernel's InList order is not kept by a save and reopen
    return client.tool('workflow_state')[0], inspection


def differences(a, b, path=''):
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for key in sorted(set(a) | set(b)) for d in differences(a.get(key), b.get(key), f'{path}/{key}')]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for index, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f'{path}/{index}')]
    return [] if a == b else [f'{path}: {a!r:.60} != {b!r:.60}']


def crash(client, label, name='crash', revision=None, **arguments):
    """Run the crashing recipe; check the reply. Returns its structured content."""
    before = picture(client)
    started = time.perf_counter()
    value, error = client.tool('workflow_run', name=name, expected_revision=revision or before[0]['revision'],
                               **arguments)
    seconds = time.perf_counter() - started
    block, details = value.get('error') or {}, value.get('details') or {}
    lane.check(error and value.get('code') == 'KERNEL_CRASH' and value.get('retryable') is True,
               f'{label}: the call is answered with KERNEL_CRASH, retryable ({seconds:.2f} s)', value)
    lane.check((block.get('code'), block.get('step_id'), block.get('step_index'), block.get('kind'), block.get('object'))
               == ('KERNEL_CRASH', 'CrashHere', 2, 'CAD.FILLET', 'CornerFillet'),
               f'{label}: the error block names step CrashHere, CAD.FILLET, object CornerFillet', block)
    code = details.get('exit_code')
    lane.check(isinstance(code, int) and code != 0 and ('0x%08X' % code) in value.get('message', ''),
               f'{label}: the exit code of the kernel process is reported ({code})', details)
    lane.check(details.get('restarted') is True and (details.get('restored') or {}).get('from') == 'recovery point'
               and details['restored'].get('revision') == before[0]['revision'],
               f'{label}: restarted, restored from the recovery point at the revision before the call',
               (details.get('restored'), before[0]['revision']))
    lane.check(client.alive(), f'{label}: the server process is still the one the client started')
    after = picture(client)
    lane.check(after[0] == before[0], f'{label}: workflow_state is what it was (revision, recipes, history)',
               '' if after[0] == before[0] else {k: (before[0].get(k), after[0].get(k)) for k in before[0]
                                                 if before[0].get(k) != after[0].get(k)})
    lane.check(after[1] == before[1], f'{label}: document_inspect is what it was',
               differences(before[1], after[1])[:6] or '')
    lane.check('Extra' not in J.objects_by_id(after[1]), f'{label}: the crashed run\'s first step left nothing behind')
    return value, seconds


def build_bracket(client, label):
    J.run_recipe(client, 'bracket-a', J.bracket_a(), lane, f'{label}: bracket A (sketch, pad, slot, holes)')
    edges = J.corner_edges(client.tool('document_inspect')[0])
    value, error = client.tool('workflow_put', name='crash', steps=crashing_recipe(edges),
                               expected_revision=client.revision())
    lane.check(not error, f'{label}: the crashing recipe is stored', value if error else '')
    return edges


def round_trip(client, count=300):
    """Median and 95th percentile of a session_status call, in milliseconds."""
    times = []
    for _ in range(count):
        started = time.perf_counter()
        client.tool('session_status')
        times.append((time.perf_counter() - started) * 1000)
    times.sort()
    return round(statistics.median(times), 4), round(times[int(count * 0.95)], 4)


def changing_call(client, count=20):
    """Median of a workflow_put (it changes the document, so a supervised server writes a recovery point), ms."""
    box, times = [step('CAD.PRIMITIVE.CREATE', 'B', kind='box', name='B', length=mm(1), width=mm(1), height=mm(1))], []
    revision = client.revision()
    for index in range(count):
        started = time.perf_counter()
        client.tool('workflow_put', name='timing-%d' % index, steps=box, expected_revision=revision)
        times.append((time.perf_counter() - started) * 1000)
    return round(statistics.median(times), 3)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    record = {}

    # -- checkpoint folder configured (the launcher's -Checkpoints) ---------------------------------------------
    plain = Client(OUT / 'plain')
    client = supervised('supervised')
    try:
        tools = [client.rpc('tools/list', {})['result'], plain.rpc('tools/list', {})['result']]
        lane.check(tools[0] == tools[1] and len(tools[0]['tools']) > 30,
                   'tools/list is identical with and without the supervisor (%d tools)' % len(tools[0]['tools']))
        same = [client.tool('workflow_examples')[0] == plain.tool('workflow_examples')[0],
                client.rpc('resources/read', {'uri': 'foamcad://operations/CAD.LOFT'})['result']
                == plain.rpc('resources/read', {'uri': 'foamcad://operations/CAD.LOFT'})['result']]
        lane.check(all(same), 'workflow_examples and a resource read are identical with and without it', same)
        lane.check(client.rpc('tools/call', {'name': 'nope', 'arguments': {}}).get('error', {}).get('code') == -32602,
                   'a protocol error passes through unchanged')

        edges = build_bracket(client, 'checkpoints')
        build_bracket(plain, 'unsupervised')
        prints = [J.fingerprint(c.tool('document_inspect')[0]) for c in (client, plain)]
        lane.check(not J.fingerprint_diff(*prints), 'the same recipe builds the same model with and without it',
                   J.fingerprint_diff(*prints))

        record['crash'], record['crash_s'] = crash(client, 'real run')
        result, error = J.run_recipe(client, 'bracket-b', J.bracket_b(edges), lane, 'after the crash: bracket B (fillet)')
        volume = J.volume_of(client.tool('document_inspect')[0], 'CornerFillet')
        lane.check(J.close(volume, J.bracket_volume(60.0), 1e-6),
                   'after the crash: the filleted bracket has its closed-form volume', (volume, J.bracket_volume(60.0)))
        saved, error = client.tool('workflow_checkpoint', label='after the crash')
        lane.check(not error and os.path.isfile(saved.get('path', ''))
                   and Path(saved['folder']) == (OUT / 'supervised' / 'checkpoints').resolve(),
                   'after the crash: workflow_checkpoint writes to the same checkpoint folder', saved)

        # The stored recipe is at an older base revision now; store it again and crash a dry run, then a real run.
        value, error = client.tool('workflow_put', name='crash2', steps=[
            step('CAD.PRIMITIVE.CREATE', 'Extra', kind='box', name='Extra', length=mm(5), width=mm(5), height=mm(5)),
            step('CAD.FILLET', 'CrashHere', base=J.codec()[1]('Extra'), edges=[1], radius=mm(1), name='CornerFillet')],
            expected_revision=client.revision())
        lane.check(not error, 'a second crashing recipe is stored', value if error else '')
        crash(client, 'dry run', name='crash2', dry_run=True)
        crash(client, 'third crash', name='crash2')
        lane.check(J.close(J.volume_of(client.tool('document_inspect')[0], 'CornerFillet'), volume, 1e-9),
                   'after three crashes the model is the filleted bracket still')

        # -- per-call cost of the extra process ------------------------------------------------------------------
        for each in (client, plain):
            round_trip(each, 50)  # warm
        record['round_trip_ms'] = {'supervised': round_trip(client), 'unsupervised': round_trip(plain)}
        added = record['round_trip_ms']['supervised'][0] - record['round_trip_ms']['unsupervised'][0]
        record['round_trip_ms']['added_median'] = round(added, 4)
        lane.check(added < 1.0, 'session_status round trip: median %.3f ms supervised, %.3f ms unsupervised '
                                '(+%.3f ms; gate 1 ms)' % (record['round_trip_ms']['supervised'][0],
                                                           record['round_trip_ms']['unsupervised'][0], added))
        record['workflow_put_ms'] = {'supervised': changing_call(client), 'unsupervised': changing_call(plain)}
        print('   workflow_put on the bracket (median of 20): %(supervised).2f ms supervised (with its recovery '
              'point), %(unsupervised).2f ms unsupervised' % record['workflow_put_ms'], flush=True)
        checkpoint = saved.get('path')
    finally:
        client.close()
        plain.close()
    lane.check(client.process.returncode == 0, 'the supervised server ends with exit code 0 when the client closes',
               client.process.returncode)

    # -- no checkpoint folder: the document only exists in the server's memory -----------------------------------
    client = supervised('memory', checkpoints=False)
    try:
        build_bracket(client, 'in memory')
        crash(client, 'in memory')
        J.run_recipe(client, 'bracket-b', J.bracket_b(edges), lane, 'in memory, after the crash: bracket B (fillet)')
    finally:
        client.close()

    # -- --document: the server opened a file --------------------------------------------------------------------
    client = supervised('file', extra_args=['--document', checkpoint])
    try:
        before = picture(client)
        lane.check(J.close(J.volume_of(before[1], 'CornerFillet'), volume, 1e-9), 'file: the server opened the bracket')
        value, error = client.tool('workflow_put', name='crash3', steps=[
            step('CAD.PRIMITIVE.CREATE', 'Extra', kind='box', name='Extra', length=mm(5), width=mm(5), height=mm(5)),
            step('CAD.FILLET', 'CrashHere', base=J.codec()[1]('Extra'), edges=[1], radius=mm(1), name='CornerFillet')],
            expected_revision=client.revision())
        lane.check(not error, 'file: the crashing recipe is stored', value if error else '')
        crash(client, 'file', name='crash3')
        result, error = J.run_recipe(client, 'more', [step('CAD.PRIMITIVE.CREATE', 'Block', kind='box', name='Block',
                                                           length=mm(3), width=mm(3), height=mm(3))],
                                     lane, 'file, after the crash: a box')
    finally:
        client.close()

    (OUT / 'record.json').write_text(json.dumps(record, indent=1), encoding='utf-8')
    print('   record: ' + json.dumps({k: v for k, v in record.items() if k != 'crash'}), flush=True)
    return lane.finish(OUT)


status = main()
if status:
    raise SystemExit(status)
