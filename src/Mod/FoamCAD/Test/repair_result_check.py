# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-5-2, F-5-3, F-5-6: a repair never takes an empty, flattened or self-cutting result.

Headless facade (FoamCADCmd); every expected value is box, tube or plane arithmetic.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, Placement, Rotation = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
X, Z = V(1, 0, 0), V(0, 0, 1)
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def session():
    doc = FoamApp.newDocument("P38L28")
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(operation, **params):
        before = {o.Name for o in doc.Objects}
        result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        made = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape")]
        return result, (made[-1] if made else None)

    return doc, run


def box(doc, name, length, width, height, at=(0, 0, 0)):
    o = doc.addObject("Part::Box", name)
    o.Length, o.Width, o.Height, o.Placement.Base = length, width, height, V(*at)
    doc.recompute()
    return o


def face(shape, normal):
    for i, f in enumerate(shape.Faces, 1):
        u0, u1, v0, v1 = f.ParameterRange
        if type(f.Surface).__name__ == "Plane" and f.normalAt((u0 + u1) / 2, (v0 + v1) / 2).dot(normal) > 0.999:
            return i
    raise LookupError(normal)


def told(result):
    return " ".join([str(result.message)] + [str(w) for w in result.warnings])


def near(a, b, tol=1e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


def tube_without_outer_wall():
    tube = Part.makeCylinder(20, 100).cut(Part.makeCylinder(15, 100))
    return Part.Shell([f for f in tube.Faces if not (type(f.Surface).__name__ == "Cylinder" and near(f.Surface.Radius, 20))])


def clean(shape):
    try:
        shape.check(True)
        return True
    except Exception:  # noqa: BLE001 - the kernel reports by raising
        return False


def holder(shape):
    doc, run = session()
    o = doc.addObject("Part::Feature", "Src")
    o.Shape = shape
    doc.recompute()
    return doc, run, o


def corpus(name):
    places = [r / "corpus" / "prep" / "diagnose" / name / "input" / (name + ".step")
              for r in (*HERE.parents, *Path(FoamApp.getHomePath()).parents)]
    shape = Part.Shape()
    shape.read(str(next(path for path in places if path.is_file())))
    return shape


def heal_with_defaults():
    """What a user meets: Repair > Heal > Done on a body thinner or smaller than the working tolerance (0.01 mm)."""
    for name in ("short_edges_wafer", "scale_micron_block", "zero_volume_block"):
        shape = corpus(name)
        doc, run, o = holder(shape)
        result, made = run("PREP.HEAL", target="Src")
        check("%s, default tolerances: refused, the source stays shown" % name, made is None and o.Visibility,
              "" if made is None else "faces %d -> %d, volume %.4g -> %.4g" % (len(shape.Faces), len(made.Shape.Faces), shape.Volume, made.Shape.Volume))
    _, run, _ = holder(corpus("short_edges_chamfer"))
    _, made = run("PREP.HEAL", target="Src")
    check("control: short_edges_chamfer is healed to 6 faces, 240000", made is not None and len(made.Shape.Faces) == 6
          and near(made.Shape.Volume, 240000))


def heal_never_empties():
    for size, tol in (((20, 30, 40), 45), ((1, 2, 3), 5)):
        doc, run, o = holder(Part.makeBox(*size))
        result, made = run("PREP.HEAL", target="Src", tolerance=mm(tol))
        check("box %s healed at %g mm is refused, the source stays" % (size, tol), made is None and o.Visibility, told(result)[:160])


def heal_open_shell():
    for tol in (11, 50):
        doc, run, o = holder(Part.Shell(Part.makeBox(10, 20, 30).Faces[:5]))
        result, made = run("PREP.HEAL", target="Src", tolerance=mm(tol))
        check("open shell 10x20x30 at %g mm is refused in words" % tol, made is None and o.Visibility
              and "tolerance" in told(result).lower() and "Access violation" not in told(result), told(result)[:160])


def healed_feature_never_flattens():
    from foamcad.prep.handlers import HealedFeature
    from foamcad.prep.policy import RepairPolicy, Tolerance

    doc, _ = session()
    s = box(doc, "Src", 100, 100, 20)
    h = doc.addObject("Part::FeaturePython", "Healed")
    HealedFeature.setup(h, s, Tolerance(policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=2.0, maximum_mm=2.0))
    doc.recompute()
    check("control: healed sound box keeps 200000", near(h.Shape.Volume, 200000))
    s.Height = 1
    doc.recompute()
    check("source 1 mm thin, tolerance 2 mm: right volume or an error", "Invalid" in h.State or near(h.Shape.Volume, 10000),
          "V=%.1f F=%d %s" % (h.Shape.Volume, len(h.Shape.Faces), h.State))


def loops_inside_each_other():
    want = math.pi * (400 - 225) * 100
    open_box = Part.makeBox(20, 30, 40)
    open_box = Part.Shell([f for f in open_box.Faces if f.CenterOfMass.z < 39.9])
    for op in ("PREP.FILL_HOLES", "PREP.CAP_OPENING"):
        _, run, _ = holder(open_box)
        _, made = run(op, target="Src")
        check("control: %s closes a box" % op, made is not None and near(made.Shape.Volume, 24000))
        _, run, _ = holder(tube_without_outer_wall())
        result, made = run(op, target="Src")
        check("%s: rings, not two disks, or a refusal" % op, made is None or (near(made.Shape.Volume, want) and clean(made.Shape)),
              told(result)[:120] if made is None else "V=%.0f want %.0f clean=%s" % (made.Shape.Volume, want, clean(made.Shape)))
    doc, run, _ = holder(tube_without_outer_wall())
    run("CFD.CAP_ALL_OPENINGS", walls=["Src"])
    fluid = doc.getObject("Fluid")
    check("Cap All: the fluid does not cut through itself, or a refusal", fluid is None or clean(fluid.Shape),
          "" if fluid is None else "A=%.1f" % fluid.Shape.Area)


CASES = (heal_with_defaults, heal_never_empties, heal_open_shell, healed_feature_never_flattens, loops_inside_each_other)


def main():
    for case in CASES:
        try:
            case()
        except Exception:  # noqa: BLE001
            check("%s ran without an exception" % case.__name__, False, traceback.format_exc()[-500:])
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("%s: %d pass, %d fail" % (__name__, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
