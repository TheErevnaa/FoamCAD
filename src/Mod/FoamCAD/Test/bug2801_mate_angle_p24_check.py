# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W2-E, BUG-2801: CAD.ASSEMBLY.MATE.CREATE mate_type=Angle holds its value.

Audit (PLAN-023 L5-024, checks/mate_angle): Angle between LA.Face2 (+x) and LB.Face1 (-x) was refused
"the native solver did not hold the Angle mate (residual 10 / 120)" with no angle, with 30 deg, and with 30 deg
on a perpendicular pair; JOINT.CREATE Angle with the same references committed. Cause: the native joint holds
the angle between its connector Z axes, and LB's connector points against LB's face normal, so 30 deg gave
150 between the normals.
Pass: each mate commits in a fresh MCP server, and the angle between the two face normals, measured from LB's
placement in document_inspect (not from the handler's own residual), is the asked angle.
Run: python Distribution/run_checks.py --filter bug2801_mate_angle_p24_check --no-units --no-native
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug2801_mate_angle_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-2801-")) / "bug2801"
mm, S = J.mm, J.step
deg = lambda v: J.codec()[3](float(v), "deg")  # noqa: E731
A = "Asm"
BASE = [
    S("CAD.PRIMITIVE.CREATE", "PA", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10)),
    S("CAD.PRIMITIVE.CREATE", "PB", kind="box", name="PartB", length=mm(10), width=mm(10), height=mm(10)),
    S("CAD.ASSEMBLY.CREATE", "A", name=A),
    S("CAD.ASSEMBLY.INSERT", "LA", fix_first=False, assembly=A, source="PartA", name="LA"),
    S("CAD.ASSEMBLY.INSERT", "LB", fix_first=False, assembly=A, source="PartB", name="LB"),
    S("CAD.ASSEMBLY.PLACE", "PlB", target="LB", position=[mm(37), mm(12), mm(4)]),
    S("CAD.ASSEMBLY.GROUND", "G", assembly=A, target="LA"),
]
# (case, LB face, its local outward normal, angle asked; None keeps the angle the faces stand at: 180)
CASES = [("no_angle", "Face1", (-1, 0, 0), None), ("a30", "Face1", (-1, 0, 0), 30.0),
         ("a90", "Face1", (-1, 0, 0), 90.0), ("a150", "Face1", (-1, 0, 0), 150.0),
         ("perp30", "Face3", (0, -1, 0), 30.0)]


def rotate(axis, angle_deg, v):
    """Rodrigues: v turned by angle_deg about the unit axis."""
    a = math.radians(angle_deg)
    n = math.sqrt(sum(c * c for c in axis)) or 1.0
    k = [c / n for c in axis]
    dot = sum(k[i] * v[i] for i in range(3))
    cross = (k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0])
    return tuple(v[i] * math.cos(a) + cross[i] * math.sin(a) + k[i] * dot * (1 - math.cos(a)) for i in range(3))


results = {}
for case, face, normal, angle in CASES:
    c = J.Client(OUT / case, checkpoints=False, reply_timeout=120)
    try:
        kw = dict(assembly=A, mate_type="Angle", reference1=f"{A}.LA.Face2", reference2=f"{A}.LB.{face}")
        if angle is not None:
            kw["angle"] = deg(angle)
        steps = BASE + [S("CAD.ASSEMBLY.MATE.CREATE", "M", **kw)]
        rev = c.revision()
        c.tool("workflow_put", name="w", steps=steps, expected_revision=rev)
        out, err = c.tool("workflow_run", name="w", expected_revision=rev)
        ok = bool(isinstance(out, dict) and out.get("ok") and not err)
        lb = next((o for o in c.tool("document_inspect")[0].get("objects", []) if o.get("id") == "LB"), {})
        rot = (lb.get("placement") or {}).get("rotation") or {}
        n2 = rotate(rot.get("axis", (0, 0, 1)), rot.get("angle_deg", 0.0), normal)
        got = math.degrees(math.acos(max(-1.0, min(1.0, n2[0]))))   # n1 = +x
        want = 180.0 if angle is None else angle
        results[case] = {"ok": ok, "rotation": rot, "normals_deg": got, "want": want,
                         "reply": json.dumps(out, default=str)[:300] if not ok else ""}
        lane.check(ok, f"{case}: MATE.CREATE Angle commits", results[case]["reply"])
        lane.check(ok and abs(got - want) < 1e-3, f"{case}: face normals at {want:g} deg (measured {got:.4f})")
    finally:
        c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
