# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-802 native check: SKETCH.EXPORT.DXF carries sketch constraints as XDATA; SKETCH.IMPORT.DXF restores them.

Run:  foamcadcmd Test/waveF_dxf_constraints_native_check.py   (not yet run: awaiting the serialized native wave)
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402
from a7_env import Env, V, check, finish, mm  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="foamcad_f802_"))


def plate(env, name):
    sk = env.doc.addObject("Sketcher::SketchObject", name)
    pts = [(0, 0), (40, 0), (40, 20), (0, 20)]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)))
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
    sk.addConstraint(Sketcher.Constraint("Vertical", 1))
    sk.addConstraint(Sketcher.Constraint("Vertical", 3))
    sk.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 40.0))
    sk.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, 20.0))
    sk.addGeometry(Part.Circle(V(20, 10, 0), V(0, 0, 1), 4))
    sk.addConstraint(Sketcher.Constraint("Radius", 4, 4.0))
    sk.addConstraint(Sketcher.Constraint("Symmetric", 0, 1, 2, 1, 4, 3))
    env.doc.recompute()
    return sk


def types(sk):
    out = {}
    for c in sk.Constraints:
        out[c.Type] = out.get(c.Type, 0) + 1
    return out


for version in ("R12", "R2000"):
    print(f"[{version}] export -> import round trip")
    env = Env("F802" + version)
    sk = plate(env, "Plate")
    check(sk.solve() == 0, "source sketch solves")
    path = WORK / f"plate_{version}.dxf"
    r = env.run("SKETCH.EXPORT.DXF", sketch="Plate", file=str(path), version=version)
    if not check(r.succeeded, "export succeeds: " + r.message[:80]):
        continue
    payload = [a for a in r.artifacts if a.kind == "dxf_export"][0].payload
    check(payload["constraints_written"] == len(sk.Constraints), f"all {len(sk.Constraints)} constraints written ({payload['constraints_written']})")
    text = path.read_text(errors="replace")
    check("FOAMCAD" in text and "FCG:0:0" in text, "XDATA appid and geometry tags are in the file")
    env2 = Env("F802in" + version)
    r = env2.run("SKETCH.IMPORT.DXF", file=str(path), name="Back")
    if not check(r.succeeded, "import succeeds: " + r.message[:80]):
        continue
    back = env2.doc.getObject("Back")
    got = types(back)
    check(got.get("Horizontal") == 2 and got.get("Vertical") == 2, f"H/V restored {got}")
    check(got.get("Radius") == 1 and got.get("DistanceX") == 1 and got.get("DistanceY") == 1 and got.get("Symmetric") == 1,
          f"dimensions and symmetry restored {got}")
    check(back.solve() == 0, "restored sketch solves")
    # the dimensions drive: edit the width and the geometry follows
    nx = next(i for i, c in enumerate(back.Constraints) if c.Type == "DistanceX")
    back.setDatum(nx, FoamApp.Units.Quantity(60.0, FoamApp.Units.Length))
    env2.doc.recompute()
    box = back.Shape.BoundBox
    check(abs(box.XLength - 60.0) < 1e-6, f"editing the restored width to 60 mm resizes the sketch ({box.XLength:.4f})")
    # inches: values follow the unit factor
    pin = WORK / f"plate_in_{version}.dxf"
    env.run("SKETCH.EXPORT.DXF", sketch="Plate", file=str(pin), version=version, units="in")
    env3 = Env("F802inch" + version)
    r = env3.run("SKETCH.IMPORT.DXF", file=str(pin), name="Inch")
    back = env3.doc.getObject("Inch")
    nx = next((c for c in back.Constraints if c.Type == "DistanceX"), None)
    check(nx is not None and abs(nx.Value - 40.0) < 1e-6, "an inch export restores the 40 mm width: " + str(getattr(nx, "Value", None)))

finish("waveF_dxf_constraints")
