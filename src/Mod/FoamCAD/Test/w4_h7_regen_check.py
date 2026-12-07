# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-7: PARAM.REGENERATE gives the same answer whatever edits led to a size (BUG-1922, BUG-1924).

Headless (FoamCADCmd), MCP only: every bracket is built through the real stdio MCP server (N9-22 steps A, B, C) and
resized with workflow_run of PARAM.REGENERATE. Oracle: Plan/artifacts/plan015-W4-20261024/H-7/ORACLE.md section B.
  - closed forms are written here from the plate dimensions (not read from the code under test): below 50 mm the
    d=6 holes at x=22 break out of the side faces and only a circular segment of each is cut;
  - the reference verdict of a width is what a fresh bracket reports after ONE regenerate 60 -> width;
  - a sequence is correct when each step's verdict equals that reference, the fillet is never silently missing
    (no fillet => a warning that names CornerFillet), and returning to 60 mm gives the fillet back.
Run:  Distribution/run_checks.py --filter w4_h7_regen
Env:  FOAMCAD_H7_OUT (evidence folder).
"""
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile

import FoamApp  # noqa: F401 - the lane runs in FoamCADCmd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import Client, Lane, close  # noqa: E402

lane = Lane('w4_h7_regen')
OUT = Path(os.environ.get('FOAMCAD_H7_OUT') or tempfile.mkdtemp(prefix='h7-regen-'))


def hole_area(width):
    """Area of one d=6 hole at x=22 that lies inside a plate of this width (a circular segment leaves it below 50 mm)."""
    r = J.HOLE_D / 2.0
    over = J.HOLE_X + r - width / 2.0
    if over <= 0:
        return math.pi * r * r
    if over >= 2 * r:
        return 0.0
    segment = r * r * math.acos((r - over) / r) - (r - over) * math.sqrt(2 * r * over - over * over)
    return math.pi * r * r - segment


def no_fillet(width):
    """Closed form of the bracket without the corner fillet, mm^3."""
    return width * J.PLATE_H * J.PLATE_T - J.SLOT_W * J.SLOT_H * J.PLATE_T - 2 * hole_area(width) * J.PLATE_T


def with_fillet(width):
    return no_fillet(width) - 4 * (1 - math.pi / 4) * J.FILLET_R ** 2 * J.PLATE_T

SEQUENCES = {
    'A_60_56_50_back_60': [56, 50, 60],            # BUG-1922
    'B_five_sizes_then_48': [80, 56, 100, 70, 90, 48],   # BUG-1924 (the follow side)
    'C_60_90_48': [90, 48],                        # BUG-1924 (the suppress side)
    'D_60_50_56': [50, 56],                        # a failed size and then a valid one
}
REFERENCE_WIDTHS = (56, 50, 48, 90)


def build(name):
    client = Client(OUT / name)
    J.run_recipe(client, 'a', J.bracket_a())
    inspection = client.tool('document_inspect')[0]
    J.run_recipe(client, 'b', J.bracket_b(J.corner_edges(inspection)))
    J.run_recipe(client, 'c', J.bracket_c_bind())
    return client


def resize(client, width):
    """(verdict, warnings, detail) after one PARAM.REGENERATE; verdict is fillet / nofillet / other."""
    result, _error = J.run_recipe(client, 'r%g' % width, J.bracket_regenerate(width))
    warnings = [w for s in result.get('steps', []) for w in s.get('warnings', [])]
    objects = J.objects_by_id(client.tool('document_inspect')[0])
    shown = objects['CornerFillet']['volume_mm3']
    solid = objects['CornerFillet'].get('valid') and objects['CornerFillet'].get('solids') == 1
    if close(shown, with_fillet(width), 1e-5) and solid:
        verdict = 'fillet'
    elif close(shown, no_fillet(width), 1e-5):
        verdict = 'nofillet'
    else:
        verdict = 'other'
    return verdict, warnings, 'ok=%s shown=%.4f fillet-form=%.4f plain-form=%.4f' % (
        result.get('ok'), shown, with_fillet(width), no_fillet(width))


def mentions_fillet(warnings):
    return any('CornerFillet' in w for w in warnings)


shutil.rmtree(OUT, ignore_errors=True)

reference = {}
for width in REFERENCE_WIDTHS:
    print('\n== reference 60 -> %g' % width, flush=True)
    client = build('ref_%g' % width)
    try:
        verdict, warnings, detail = resize(client, width)
        reference[width] = verdict
        lane.check(verdict in ('fillet', 'nofillet'), 'reference %g mm is either the filleted or the plain bracket: %s' % (width, verdict), detail)
        lane.check(verdict == 'fillet' or mentions_fillet(warnings),
                   'reference %g mm: a missing fillet is named in the warnings' % width, warnings[:2])
    finally:
        client.close()
reference[60] = 'fillet'

for name, widths in SEQUENCES.items():
    print('\n== %s' % name, flush=True)
    client = build(name)
    try:
        for width in widths:
            verdict, warnings, detail = resize(client, width)
            lane.check(verdict in ('fillet', 'nofillet'), '%s: %g mm shows the filleted or the plain bracket (%s)' % (name, width, verdict), detail)
            lane.check(verdict == 'fillet' or mentions_fillet(warnings),
                       '%s: %g mm has no silent missing fillet (verdict %s)' % (name, width, verdict), warnings[:2])
            if width in reference:
                lane.check(verdict == reference[width],
                           '%s: %g mm gives the same verdict as a fresh 60 -> %g (%s)' % (name, width, width, reference[width]), verdict)
    finally:
        client.close()

code = lane.finish(OUT)
print('EVIDENCE FOLDER: %s' % OUT, flush=True)
sys.stdout.flush()
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(code)
