# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R2: geometry_render_outline through the real stdio MCP server, as an outside client calls it.

Headless (FoamCADCmd starts the repo's MCP server as the launcher does and talks JSON-RPC to it):
  * a 100 x 60 x 40 mm box from six axis cameras at 1024 px: every rectangle matches the analytic pinhole projection
    of the box's corners (read back through document_inspect) within 1 px;
  * every camera result carries the document revision, and the call leaves the revision and geometry unchanged;
  * three cameras on the bracket (sketch, pad, slot, holes, fillets: about 30 faces): the first call tessellates,
    the next ones on that revision reuse the tessellation and answer in under 1 s (times printed);
  * `values` renders the bracket at another parameter value on a disposable copy: the outline widens in proportion
    and the document's revision and volume stay as they were;
  * files instead of base64 with `directory`; invalid input returns the MCP error shape (code, message).

Run:  Distribution/run_checks.py --filter render_outline_mcp
Env:  FOAMCAD_R2_OUT (evidence folder; default a temporary one).
"""
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import Client, Lane, mm, step  # noqa: E402

lane = Lane('render_outline_mcp')
OUT = Path(os.environ.get('FOAMCAD_R2_OUT') or tempfile.mkdtemp(prefix='r2-outline-'))
SIZE = 1024
AXES = {'+x': ((1, 0, 0), (0, 0, 1)), '-x': ((-1, 0, 0), (0, 0, 1)), '+y': ((0, 1, 0), (0, 0, 1)),
        '-y': ((0, -1, 0), (0, 0, 1)), '+z': ((0, 0, 1), (0, 1, 0)), '-z': ((0, 0, -1), (0, 1, 0))}


def look(direction, up, centre, distance, focal, size=SIZE):
    """Pinhole camera x = K (R X + t) looking along `direction` (camera +z), `up` up on screen (camera -y)."""
    z = np.asarray(direction, float) / np.linalg.norm(direction)
    y = -np.asarray(up, float)
    y = y - z * (y @ z)
    y /= np.linalg.norm(y)
    R = np.array([np.cross(y, z), y, z])
    t = -R @ (np.asarray(centre, float) - z * distance)
    K = [[focal, 0.0, (size - 1) / 2.0], [0.0, focal, (size - 1) / 2.0], [0.0, 0.0, 1.0]]
    return {'K': K, 'R': R.tolist(), 't': t.tolist(), 'width': size, 'height': size}


def project(camera, points):
    """The analytic oracle: u, v of world points under x = K (R X + t) (written here, not imported)."""
    cam = np.asarray(points, float) @ np.array(camera['R']).T + np.array(camera['t'])
    pix = cam @ np.array(camera['K']).T
    return pix[:, 0] / pix[:, 2], pix[:, 1] / pix[:, 2]


def solid(inspection, name):
    return next(o for o in inspection['objects'] if o['id'] == name)


def bounds(obj):
    box = obj['geometry'].get('bbox_tight') or obj['geometry']['bbox']
    return [box[k] for k in ('xmin', 'ymin', 'zmin', 'xmax', 'ymax', 'zmax')]


def corners(bbox):
    lo, hi = bbox[:3], bbox[3:]
    return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]


def bracket_with_more_holes():
    """The journey bracket (sketch, pad, slot, two holes) with twelve more d=4 through holes: about 30 faces."""
    _, ref, query, _ = J.codec()
    steps = J.bracket_a()
    body = ref('Pad', 1)
    for index, (x, y) in enumerate((x, y) for x in (-22, -12, -6, 6, 12, 22) for y in (-13, 13)):
        steps.append(step('CAD.HOLE', 'Extra%d' % index, base=body,
                          face=query(body, {'type': 'face', 'normal': '+z'}, 'subname'), diameter=mm(4),
                          end_condition='through_all', position=[mm(x), mm(y), mm(J.PLATE_T)], body=body,
                          name='Extra%d' % index))
    return steps


def timed(client, **arguments):
    started = time.perf_counter()
    value, error = client.tool('geometry_render_outline', **arguments)
    return value, error, time.perf_counter() - started


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    client = Client(OUT / 'server')
    timings = {}
    try:
        tools = {t['name']: t for t in client.rpc('tools/list', {})['result']['tools']}
        row = tools.get('geometry_render_outline')
        lane.check(row is not None and row['inputSchema']['required'] == ['cameras'],
                   'tools/list offers geometry_render_outline with cameras required', row and row['inputSchema'])

        # -- the box acceptance ------------------------------------------------------------------------------
        J.run_recipe(client, 'box', [step('CAD.PRIMITIVE.CREATE', 'Box', kind='box', name='Box', length=mm(100),
                                          width=mm(60), height=mm(40))], lane, 'a 100 x 60 x 40 mm box')
        before = client.tool('document_inspect')[0]
        revision = client.revision()
        box = bounds(solid(before, 'Box'))
        lane.check([round(b - a, 6) for a, b in zip(box[:3], box[3:])] == [100.0, 60.0, 40.0],
                   'the box reads back 100 x 60 x 40 mm', box)
        centre = [(a + b) / 2.0 for a, b in zip(box[:3], box[3:])]
        cameras = [look(d, up, centre, 400.0, 1800.0) for d, up in AXES.values()]
        result, error, seconds = timed(client, objects=['Box'], cameras=cameras, output='both')
        timings['box_six_cameras_s'] = seconds
        lane.check(not error and len(result.get('cameras', [])) == 6, 'six axis cameras render', result)
        if not error:
            worst = 0.0
            for (name, _), camera, view in zip(AXES.items(), cameras, result['cameras']):
                u, v = project(camera, corners(box))
                analytic = (u.min(), v.min(), u.max(), v.max())
                got = view['bbox_px']
                error_px = max(abs(g - a) for g, a in zip(got, analytic))
                size_px = max(abs((got[2] - got[0] + 1) - (analytic[2] - analytic[0])),
                              abs((got[3] - got[1] + 1) - (analytic[3] - analytic[1])))
                worst = max(worst, error_px, size_px)
                outer = [c for c in view['contours'] if not c['hole']]
                points = np.array(outer[0]['points']) if outer else np.zeros((1, 2))
                contour_px = max(abs(g - a) for g, a in zip(
                    (points[:, 0].min(), points[:, 1].min(), points[:, 0].max(), points[:, 1].max()), analytic))
                lane.check(error_px <= 1.0 and size_px <= 1.0 and contour_px <= 1.0 and len(view['contours']) == 1,
                           f'box from {name}: mask bbox, size and contour within 1 px of the analytic projection',
                           f'bbox {got} analytic {[round(a, 2) for a in analytic]} contour {contour_px:.2f} px')
                lane.check(view['revision'] == revision, f'box from {name}: the camera result carries the revision')
            print(f'   worst box deviation {worst:.3f} px', flush=True)
            png = base64.b64decode(result['cameras'][0]['mask']['data'])
            lane.check(png[:8] == b'\x89PNG\r\n\x1a\n', 'the mask is a PNG (base64)')
        after = client.tool('document_inspect')[0]
        lane.check(client.revision() == revision and J.fingerprint(after) == J.fingerprint(before),
                   'rendering left the revision and the geometry unchanged')

        # -- the bracket: about 30 faces, three cameras, cached tessellation ------------------------------------
        J.run_recipe(client, 'bracket-a', bracket_with_more_holes(), lane, 'bracket A (sketch, pad, slot, 14 holes)')
        edges = J.corner_edges(client.tool('document_inspect')[0])
        J.run_recipe(client, 'bracket-b', J.bracket_b(edges), lane, 'bracket B (corner fillets)')
        J.run_recipe(client, 'bracket-c', J.bracket_c_bind(), lane, 'bracket C (register + bind Width)')
        inspection = client.tool('document_inspect')[0]
        bracket = solid(inspection, 'CornerFillet')
        faces = len(bracket.get('faces', []))
        print(f'   bracket faces: {faces}', flush=True)
        revision = client.revision()
        bb = bounds(bracket)
        middle = [(a + b) / 2.0 for a, b in zip(bb[:3], bb[3:])]
        three = [look((0, 0, -1), (0, 1, 0), middle, 300.0, 1500.0), look((0, 1, 0), (0, 0, 1), middle, 300.0, 1500.0),
                 look((1, 1, -1), (0, 0, 1), middle, 300.0, 1500.0)]
        first, error, seconds = timed(client, objects=['CornerFillet'], cameras=three, output='both')
        timings['bracket_first_s'] = seconds
        lane.check(not error and not first['tessellation']['cached'], 'bracket, three cameras: first call tessellates',
                   f'{seconds:.3f} s, {first.get("tessellation")}')
        repeats = []
        for _ in range(3):
            again, error, seconds = timed(client, objects=['CornerFillet'], cameras=three, output='both')
            repeats.append(seconds)
            lane.check(not error and again['tessellation']['cached'], 'bracket: a later call reuses the tessellation')
        timings['bracket_cached_s'] = repeats
        lane.check(min(repeats) < 1.0, 'bracket, three cameras at 1024 px: under 1 s after the first call',
                   f'first {timings["bracket_first_s"]:.3f} s, then {[round(s, 3) for s in repeats]} s')
        lane.check(all(v['bbox_px'] == w['bbox_px'] for v, w in zip(first['cameras'], again['cameras'])),
                   'the cached render equals the first')
        top = first['cameras'][0]
        width_60 = top['bbox_px'][2] - top['bbox_px'][0] + 1
        lane.check(any(c['hole'] for c in top['contours']), 'from the top the slot and holes are contour holes',
                   [c['hole'] for c in top['contours']])

        # -- values: another design point on a disposable copy ------------------------------------------------
        volume = bracket.get('volume_mm3')
        wide, error, seconds = timed(client, objects=['CornerFillet'], cameras=three[:1], output='mask',
                                     values={'plate_width': 80})
        timings['values_s'] = seconds
        if lane.check(not error, 'values={plate_width: 80} renders', wide):
            width_80 = wide['cameras'][0]['bbox_px'][2] - wide['cameras'][0]['bbox_px'][0] + 1
            lane.check(abs(width_80 - width_60 * 80.0 / 60.0) <= 2.0,
                       'the outline at plate_width 80 is 80/60 as wide as at 60', (width_60, width_80))
            lane.check(wide['revision'] == revision and wide['cameras'][0]['revision'] == revision,
                       'the values render reports the document revision')
        now = client.tool('document_inspect')[0]
        lane.check(client.revision() == revision and solid(now, 'CornerFillet').get('volume_mm3') == volume,
                   'after the values render the document revision and volume are unchanged',
                   (client.revision(), revision, solid(now, 'CornerFillet').get('volume_mm3'), volume))
        back, error, _ = timed(client, objects=['CornerFillet'], cameras=three[:1], output='mask')
        lane.check(not error and back['cameras'][0]['bbox_px'] == top['bbox_px'],
                   'a render without values still shows the document at 60 mm')

        # -- defaults, files, depth and normals --------------------------------------------------------------
        files = OUT / 'files'
        value, error, _ = timed(client, cameras=three[:1], output='mask', depth=True, normals=True,
                                directory=str(files))
        lane.check(not error and sorted(value['objects']) == ['Body', 'Box']
                   and all(os.path.isfile(value['cameras'][0][k]['path']) for k in ('mask', 'depth', 'normals')),
                   'default objects are the visible top-level solids (the bracket Body, the box); directory= writes mask/depth/normals files',
                   value if error else value['objects'])

        # -- invalid input: the MCP error shape ------------------------------------------------------------------
        bad_camera = {**three[0], 'R': [[2, 0, 0], [0, 1, 0], [0, 0, 1]]}
        for label, arguments, code in (
                ('a non-rotation R', {'cameras': [bad_camera]}, 'INVALID_INPUT'),
                ('an unknown object', {'cameras': three[:1], 'objects': ['Nope']}, 'MISSING_REFERENCE'),
                ('an unknown parameter', {'cameras': three[:1], 'values': {'nope': 1}}, 'MISSING_REFERENCE'),
                ('a bad output', {'cameras': three[:1], 'output': 'svg'}, None)):
            value, error = client.tool('geometry_render_outline', **arguments)
            shaped = (value.get('code') == code and value.get('message')) if code else value.get('code') == -32602
            lane.check(error and shaped, f'{label} is refused with code and message', value)
        lane.check(client.revision() == revision, 'no call of the tool moved the revision')
    finally:
        client.close()
    (OUT / 'timings.json').write_text(json.dumps(timings, indent=1), encoding='utf-8')
    print('   timings: ' + json.dumps(timings), flush=True)
    return lane.finish(OUT)


status = main()
if status:
    raise SystemExit(status)
