# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F, BUG-2915: CFD.EXTRACT_INTERNAL caps on surface (skin) walls.

Audit (PLAN-023 M2-013, CFD.EXTRACT_INTERNAL__opn/v00_caps and __opn2/v00_caps): a ruled-loft square tube skin
(20 x 20 x 10 mm, open at both ends) with a disc cap at each end died "ValueError: Null shape" and was reported as
INVALID_INPUT "the parameters could not be used"; the disc plug was fused with a skin that has no material.
Pass: both caps close the skin and the fluid is the 20 x 20 x 10 box (4000 mm3), with and without a seed; one cap
only is refused with a reason that names the open loop (not "the parameters could not be used"); a cap away from
every opening is refused by name; solid walls with caps still extract as before; CFD.EXTRACT_PREPARED cap_openings on a
closed body is refused with its own reason, not the "parameters could not be used" wrapper.
Run: python Distribution/run_checks.py --filter bug2915_cfd_skin_caps_p24_check --no-units --no-native
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2915_cfd_skin_caps_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2915-")) / "bug2915"
mm, S = J.mm, J.step

TUBE = [
    S("CAD.SKETCH.CREATE", "T1", name="T1", plane="XY", offset=mm(0)),
    S("CAD.SKETCH.RECTANGLE", "T1r", sketch="T1", points=[[mm(0), mm(0)], [mm(20), mm(20)]]),
    S("CAD.SKETCH.CREATE", "T2", name="T2", plane="XY", offset=mm(10)),
    S("CAD.SKETCH.RECTANGLE", "T2r", sketch="T2", points=[[mm(0), mm(0)], [mm(20), mm(20)]]),
    S("CAD.LOFT", "DF", sections=["T1", "T2"], solid=False, ruled=True, name="Opn"),
]
BOTTOM = {"centre": [mm(10), mm(10), mm(0)], "normal": [0.0, 0.0, -1.0], "radius": mm(15)}
TOP = {"centre": [mm(10), mm(10), mm(10)], "normal": [0.0, 0.0, 1.0], "radius": mm(15)}
AWAY = {"centre": [mm(10), mm(10), mm(5)], "normal": [0.0, 0.0, 1.0], "radius": mm(15)}
SOLID = [
    S("CAD.PRIMITIVE.CREATE", "B", kind="box", name="Blk", length=mm(20), width=mm(20), height=mm(20)),
    S("CAD.SHELL", "Sh", base="Blk", faces=[6], thickness=mm(2), name="Cup"),
]
CASES = [
    ("two_caps", TUBE, dict(walls=["Opn"], caps=[BOTTOM, TOP]), 4000.0),
    ("two_caps_seed", TUBE, dict(walls=["Opn"], caps=[BOTTOM, TOP], seed=[mm(10), mm(10), mm(5)]), 4000.0),
    ("one_cap", TUBE, dict(walls=["Opn"], caps=[BOTTOM]), "still open"),
    ("cap_away", TUBE, dict(walls=["Opn"], caps=[BOTTOM, TOP, AWAY]), "cover no open loop"),
    ("solid_cup_cap", SOLID, dict(walls=["Cup"], caps=[{"centre": [mm(10), mm(10), mm(20)],
                                                       "normal": [0.0, 0.0, 1.0], "radius": mm(9)}]), 16 * 16 * 18.0),
]

CLOSED = [S("CAD.PRIMITIVE.CREATE", "B", kind="box", name="Closed", length=mm(20), width=mm(20), height=mm(20))]

results = {}
for case, base, params, want in CASES + [("prepared_closed", CLOSED, "prepared", "no open boundary to cap")]:
    c = J.Client(OUT / case, checkpoints=False, reply_timeout=180)
    try:
        if params == "prepared":  # the same wrapper also hid EXTRACT_PREPARED's refusal on a closed body
            steps = base + [S("CFD.EXTRACT_PREPARED", "X", walls=["Closed"], cap_openings=True)]
        else:
            steps = base + [S("CFD.EXTRACT_INTERNAL", "X", name="Fluid", **params)]
        result, error = J.run_recipe(c, case, steps)
        ok = bool(isinstance(result, dict) and result.get("ok") and not error)
        err = (result or {}).get("error") or {}
        message = str(err.get("message", ""))
        volume = None
        if ok:
            objects = J.objects_by_id(c.tool("document_inspect")[0])
            fluid = objects.get("Fluid") or {}
            volume = fluid.get("volume_mm3", fluid.get("volume"))
        results[case] = {"ok": ok, "volume": volume, "error": err,
                         "artifacts": [a.get("kind") for s in (result or {}).get("steps", []) for a in s.get("artifacts", [])]}
        if isinstance(want, float):
            lane.check(ok, f"{case}: CFD.EXTRACT_INTERNAL commits", json.dumps(err)[:400])
            lane.check(ok and volume is not None and abs(float(volume) - want) < 1e-3 * want,
                       f"{case}: the fluid is {want:g} mm3", volume)
        else:
            lane.check(not ok and want in message and "could not be used" not in message
                       and "Null shape" not in message,
                       f"{case}: refused with a reason ({want!r})", message[:400])
    finally:
        c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
