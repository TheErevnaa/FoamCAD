# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-31: shared pieces of the MCP journey lane (agent-API lane).

Imported by ``mcp_journey_headless_check.py`` (FoamCADCmd) and ``mcp_journey_gui_check.py`` (live GUI). It holds
the real stdio client (newline-delimited JSON-RPC to ``foamcad.agent.mcp``), the pass/fail record, the frozen
recipes (the q02 bracket and the shell-box CFD journey) and the geometry fingerprint used for parity.
"""
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

# FOAMCAD_N931_MODULE: development override (a copy of the module tree); runs use the tree the check lives in.
MODULE = Path(os.environ.get('FOAMCAD_N931_MODULE') or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter  # noqa: E402


class Lane:
    """Pass/fail record; ``check`` prints the [PASS]/[FAIL] lines the runner and the lead read."""

    def __init__(self, name):
        self.name = name
        self.records = []
        self.failed = []

    def check(self, ok, label, detail=''):
        ok = bool(ok)
        text = label + ((' -- ' + str(detail)[:300]) if detail != '' else '')
        print(('[PASS] ' if ok else '[FAIL] ') + text, flush=True)
        self.records.append({'check': label, 'pass': ok, 'detail': str(detail)[:600]})
        if not ok:
            self.failed.append(label)
        return ok

    def finish(self, folder=None):
        print('SUMMARY %s: %d passed, %d failed' % (self.name, len(self.records) - len(self.failed), len(self.failed)),
              flush=True)
        for label in self.failed:
            print('  - ' + label, flush=True)
        if folder is not None:
            Path(folder).mkdir(parents=True, exist_ok=True)
            (Path(folder) / ('%s-results.json' % self.name)).write_text(
                json.dumps({'passed': len(self.records) - len(self.failed), 'failed': len(self.failed),
                            'checks': self.records}, indent=1), encoding='utf-8')
        return 0 if not self.failed else 1


def foamcad_bin():
    import FoamApp
    home = Path(FoamApp.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(Path(getattr(FoamApp, '__file__', home / 'bin' / 'x')).resolve().parent)


class Client:
    """One stdio MCP server process. ``tool`` -> (structured content, is_error)."""

    def __init__(self, folder, checkpoints=True, extra_args=(), reply_timeout=300, entry=None, env=None):
        """*entry*: start that script as the launcher does (Host/mcp_entry.py, the supervised server of
        BUG-2721) instead of the server module; *env* adds environment variables for it."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.reply_timeout = reply_timeout
        bootstrap = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                     "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; "
                     f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        arguments = ['--checkpoints', str(folder / 'checkpoints')] if checkpoints else []
        self.log = (folder / 'server.log').open('w', encoding='utf-8')
        command, environment = [python_interpreter(), '-c', bootstrap], None
        if entry is not None:
            command = [python_interpreter(), str(entry)]
            environment = {**os.environ, 'PYTHONPATH': foamcad_bin(), **(env or {})}
        self.process = subprocess.Popen([*command, *arguments, *extra_args], env=environment,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.next_id = 0
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'N9-31 journey lane', 'version': '1'}})

    def send(self, method, params):
        self.next_id += 1
        request = {'jsonrpc': '2.0', 'id': self.next_id, 'method': method, 'params': params}
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()
        return request

    def receive(self, request):
        try:
            reply = json.loads(self.replies.get(timeout=self.reply_timeout))
        except queue.Empty:
            raise AssertionError('no reply to %s within %s s; server exit=%r' % (
                request['method'], self.reply_timeout, self.process.poll())) from None
        self.transcript.append({'request': request, 'response': reply})
        return reply

    def rpc(self, method, params):
        return self.receive(self.send(method, params))

    def tool(self, tool_name, /, **arguments):
        reply = self.rpc('tools/call', {'name': tool_name, 'arguments': arguments})
        if 'error' in reply:
            return reply['error'], True
        return reply['result']['structuredContent'], reply['result'].get('isError', False)

    def revision(self):
        value = self.tool('workflow_state')[0]
        return value.get('revision') or self.tool('session_status')[0]['revision']

    def alive(self):
        return self.process.poll() is None

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=30)
        self.log.close()
        (self.folder / 'transcript.json').write_text(json.dumps(self.transcript, indent=1), encoding='utf-8')


# ---------------------------------------------------------------- frozen recipes

def codec():
    from foamcad.agent.codec import FaceQuery, OutputRef, encode
    from foamcad.facade import Quantity
    return encode, OutputRef, FaceQuery, Quantity


def mm(value):
    return codec()[3](float(value), 'mm')


def step(operation, step_id, **params):
    encode = codec()[0]
    return {'command_id': operation, 'schema_version': 1, 'step_id': step_id, 'params': encode(params)}


PLATE_H, PLATE_T, SLOT_W, SLOT_H, HOLE_D, HOLE_X, FILLET_R = 40.0, 6.0, 20.0, 10.0, 6.0, 22.0, 4.0
SIZES = (80.0, 56.0, 100.0, 70.0, 90.0)  # not 50: the d=6 holes at x=+-22 would be tangent to the plate edge


def bracket_volume(width, radius=FILLET_R):
    """q02 closed form, mm^3."""
    return (width * PLATE_H * PLATE_T - SLOT_W * SLOT_H * PLATE_T - 2 * math.pi * (HOLE_D / 2) ** 2 * PLATE_T
            - 4 * (1 - math.pi / 4) * radius ** 2 * PLATE_T)


def bracket_a(width=60.0):
    """Sketch, named Width dimension, pad, slot pocket, two through holes (q02 steps 1-5)."""
    _, ref, query, _ = codec()
    body = ref('Pad', 1)
    steps = [step('CAD.SKETCH.CONSTRAIN', 'PlateSk', name='PlateSk', width=mm(width), height=mm(PLATE_H), plane='XY'),
             step('CAD.SKETCH.CONSTRAINT.REMOVE', 'DropDim', sketch=ref('PlateSk'), constraint_index=8),
             step('CAD.SKETCH.CONSTRAINT.ADD', 'NamedDim', sketch=ref('PlateSk'), constraint='distance_x', geometry=0,
                  point=1, other_geometry=0, other_point=2, value=mm(width), name='Width'),
             step('CAD.PAD', 'Pad', profile=ref('PlateSk'), length=mm(PLATE_T), name='PlatePad', body=True),
             step('CAD.SKETCH.CONSTRAIN', 'SlotSk', name='SlotSk', width=mm(SLOT_W), height=mm(SLOT_H), plane='XY',
                  offset=mm(PLATE_T)),
             step('CAD.POCKET', 'Slot', base=body, profile=ref('SlotSk'), depth=mm(PLATE_T), body=body)]
    for index, sign in enumerate((1, -1)):
        steps.append(step('CAD.HOLE', 'Hole%d' % index, base=body,
                          face=query(body, {'type': 'face', 'normal': '+z'}, 'subname'), diameter=mm(HOLE_D),
                          end_condition='through_all', position=[mm(sign * HOLE_X), mm(0), mm(PLATE_T)], body=body,
                          name='Hole%d' % index))
    return steps


def corner_edges(inspection, body='Body', width=60.0):
    """1-based indices of the four vertical corner edges, read from an MCP inspection (never from the kernel)."""
    obj = next(o for o in inspection['objects'] if o['id'] == body)
    found = []
    for edge in obj['edges']:
        mid = edge['midpoint_mm']
        if (abs(edge['length_mm'] - PLATE_T) < 1e-6 and abs(abs(mid[0]) - width / 2) < 1e-6
                and abs(abs(mid[1]) - PLATE_H / 2) < 1e-6):
            found.append(int(edge['reference'].removeprefix('Edge')))
    return sorted(found)


def bracket_b(edges):
    return [step('CAD.FILLET', 'Fillet', base='Body', edges=list(edges), radius=mm(FILLET_R), name='CornerFillet')]


def bracket_c_bind(width=60.0):
    return [step('PARAM.REGISTER', 'Reg', name='Plate width', value=mm(width)),
            step('PARAM.BIND.SKETCH', 'Bind', parameter='plate_width', object='PlateSk', constraint='Width')]


def bracket_regenerate(width, step_id='Regen'):
    return [step('PARAM.REGENERATE', step_id, values={'plate_width': mm(width)})]


# ---------------------------------------------------------------- reading back

def objects_by_id(inspection):
    return {o['id']: o for o in inspection['objects']}


def volume_of(inspection, object_id):
    obj = objects_by_id(inspection).get(object_id)
    return None if obj is None else obj.get('volume_mm3')


def close(a, b, rel=1e-6, absolute=1e-6):
    return a is not None and b is not None and abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def fingerprint(inspection, ids=None):
    """Route-independent description of the geometry: type, validity, solids, volume and faces per object."""
    result = {}
    for obj in inspection['objects']:
        if ids is not None and obj['id'] not in ids:
            continue
        faces = sorted((f['surface_type'], round(f.get('area_mm2', 0.0), 4), tuple(round(c, 3) for c in f['centroid_mm']))
                       for f in obj.get('faces', []) if f.get('area_mm2', 0.0) < 1e50)  # skip the infinite datum-plane faces
        result[obj['id']] = {'type': obj['type'], 'valid': obj.get('valid'), 'solids': obj.get('solids'),
                             'volume': obj.get('volume_mm3') or 0.0, 'faces': faces}
    return result


def fingerprint_diff(a, b, rel=1e-6):
    """Human-readable differences between two fingerprints (empty list = same within tolerance)."""
    differences = []
    for key in sorted(set(a) | set(b)):
        if key not in a or key not in b:
            differences.append('%s only in %s' % (key, 'second' if key not in a else 'first'))
            continue
        x, y = a[key], b[key]
        for field in ('type', 'valid', 'solids'):
            if x[field] != y[field]:
                differences.append('%s.%s %r != %r' % (key, field, x[field], y[field]))
        if not close(x['volume'], y['volume'], rel):
            differences.append('%s.volume %r != %r' % (key, x['volume'], y['volume']))
        if len(x['faces']) != len(y['faces']):
            differences.append('%s faces %d != %d' % (key, len(x['faces']), len(y['faces'])))
        else:
            for fx, fy in zip(x['faces'], y['faces']):
                if fx[0] != fy[0] or not close(fx[1], fy[1], rel, 1e-4) or any(abs(p - q) > 2e-3 for p, q in zip(fx[2], fy[2])):
                    differences.append('%s face %r != %r' % (key, fx, fy))
                    break
    return differences


def run_recipe(client, name, steps, lane=None, label=None):
    """workflow_put + workflow_run at the current head. Returns (run result, error)."""
    revision = client.revision()
    put, error = client.tool('workflow_put', name=name, steps=steps, expected_revision=revision)
    if error:
        if lane:
            lane.check(False, '%s: workflow_put accepted the recipe' % (label or name), put)
        return put, True
    result, error = client.tool('workflow_run', name=name, expected_revision=revision)
    if lane:
        failed = [(s['index'], s['command_id'], s['message']) for s in result.get('steps', []) if not s.get('committed')]
        lane.check(not error and result.get('ok'), '%s: workflow_run committed %d steps' % (label or name, len(steps)),
                   failed or '')
    return result, error


def bracket_plain(client, lane=None, tag='', sizes=SIZES):
    """The whole bracket journey with workflow_put/workflow_run; returns per-size volumes and the final inspection."""
    tagged = (lambda text: '%s%s' % (tag, text))
    run_recipe(client, 'bracket-a', bracket_a(), lane, tagged('bracket A (sketch, pad, slot, holes)'))
    inspection = client.tool('document_inspect')[0]
    edges = corner_edges(inspection)
    if lane:
        lane.check(len(edges) == 4, tagged('four vertical corner edges read back through document_inspect'), edges)
    run_recipe(client, 'bracket-b', bracket_b(edges), lane, tagged('bracket B (corner fillet)'))
    run_recipe(client, 'bracket-c', bracket_c_bind(), lane, tagged('bracket C (register + bind Width)'))
    volumes = {60.0: volume_of(client.tool('document_inspect')[0], 'CornerFillet')}
    for width in sizes:
        run_recipe(client, 'regen-%g' % width, bracket_regenerate(width), lane, tagged('regenerate to %g mm' % width))
        volumes[width] = volume_of(client.tool('document_inspect')[0], 'CornerFillet')
    return volumes, client.tool('document_inspect')[0]


# ---------------------------------------------------------------- shell-box CFD journey (N9-18b shape)

def shell_box_a():
    _, ref, query, _ = codec()
    return [step('CAD.PRIMITIVE.CREATE', 'Block', kind='box', name='Block', length=mm(20), width=mm(20), height=mm(20)),
            step('CAD.SHELL', 'Shell', base=ref('Block'),
                 faces=[query(ref('Block'), {'type': 'face', 'normal': '+z'}, 'index')], thickness=mm(2), name='Shell')]


def shell_box_extract(rim):
    return [step('CFD.EXTRACT_INTERNAL', 'Extract', walls=['Shell'], openings=['Shell.Face%d' % rim], name='Fluid')]


def artifact(result, kind, index=-1):
    """Payload of the last (or *index*th) artifact of *kind* among a run's steps."""
    payloads = [a['payload'] for s in result.get('steps', []) for a in s.get('artifacts', []) if a.get('kind') == kind]
    return payloads[index] if payloads else None


def process_alive(pid):
    if sys.platform != 'win32':
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    handle = kernel32.OpenProcess(0x00100000, False, pid)
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 0x102
    finally:
        kernel32.CloseHandle(handle)


def wait_until(condition, timeout, interval=0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(interval)
    return condition()
