# SPDX-License-Identifier: LGPL-2.1-or-later
"""The two-part assembly the native mate checks of PLAN-037 d2 work on (bug4970, bug4976, bug4991); not a check itself."""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import assembly_mates as mates  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if not ok:
        FAILED.append(f"{label}  ({detail})")
    print(("[PASS] " if ok else "[FAIL] ") + label + (f"  ({detail})" if detail else ""), flush=True)


class Bench:
    """Asm with A (grounded, at the origin) and B; a box (Edge1 upright through the origin), a rod or a
    block with a bore."""

    def __init__(self, a, b, at=(30.0, 9.0, 4.0), turn=0.0, doc=None):
        if doc is None:
            for name in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(name)
        self.doc = doc or FoamApp.newDocument("Axes")
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        self.count = 0
        if doc is None:
            self.run("CAD.ASSEMBLY.CREATE", name="Asm")
            for name, make in (("A", a), ("B", b)):
                self.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source=make(self.doc, "Src" + name).Name,
                         name=name)
            self.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="A")
            self.doc.B.Placement = FoamApp.Placement(FoamApp.Vector(*at), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), turn))
            self.doc.recompute()

    def execute(self, operation, **params):
        self.count += 1
        return self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                           expected_revision=self.graph.head, idempotency_key=f"ax-{self.count}",
                                           params=params))

    def run(self, operation, **params):
        result = self.execute(operation, **params)
        if not result.succeeded:
            raise RuntimeError(f"{operation}: {result.message}")
        return result

    def kinds(self, refs):
        return [mates.classify_shape(Part.getShape(self.doc.getObject(r.split(".")[0]), r.split(".")[1],
                                                   needSubElement=True)) for r in refs]

    def gap(self, refs):
        """Between the surfaces or edges, measured from the axes (1000 when they are not parallel)."""
        d1, d2 = self.kinds(refs)
        if not mates.parallel(d1["dir"], d2["dir"]):
            return 1000.0
        return mates.axis_to_axis(d1, d2) - float(d1["radius"] or 0.0) - float(d2["radius"] or 0.0)

    def joint(self):
        return next(o for o in self.doc.Objects if hasattr(o, "JointType"))

    def pose(self):
        return list(self.doc.B.Placement.toMatrix().A)

    def mate(self, refs, **params):
        return self.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1=refs[0],
                            reference2=refs[1], **params)


def box(doc, name):
    obj = doc.addObject("Part::Box", name)
    obj.Length = obj.Width = 20
    obj.Height = 10
    return obj


def rod(radius, height=12):
    def make(doc, name):
        obj = doc.addObject("Part::Cylinder", name)
        obj.Radius, obj.Height = radius, height
        return obj
    return make


def bored(doc, name):
    """A block 40 x 40 x 10 with an R8 bore on the Z axis through the origin."""
    block, tool = doc.addObject("Part::Box", name + "Blk"), doc.addObject("Part::Cylinder", name + "Tool")
    block.Length = block.Width = 40
    block.Placement.Base = FoamApp.Vector(-20, -20, 0)
    tool.Radius = 8
    cut = doc.addObject("Part::Cut", name)
    cut.Base, cut.Tool = block, tool
    doc.recompute()
    return cut


def bore_face(doc):
    return "A.Face%d" % next(i for i, f in enumerate(doc.SrcA.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")


def moved(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
TOP, BOTTOM = "A.Face6", "B.Face5"  # A is 20 x 20 x 10 at the origin: B stands on it at z 10
VALUES = ("JointType", "Reference1", "Reference2", "Distance", "Angle", "Offset2", "LengthMin", "EnableLengthMin", "AngleMin",
          "EnableAngleMin", "Suppressed", "Label", "FoamCADMate")


def joints(bench):
    return [o for o in bench.doc.Objects if hasattr(o, "JointType")]


def state(bench):
    return ([[str(getattr(j, name, "")) for name in VALUES] for j in joints(bench)], bench.doc.UndoCount)


def refused(label, bench, words, ask):
    """``ask()`` is refused in *words* and changed nothing."""
    pose, was = bench.pose(), state(bench)
    result = ask()
    off, same = moved(pose, bench.pose()), state(bench) == was
    check(f"{label}: refused, nothing changed", not result.succeeded and all(w in result.message for w in words) and off < 1e-9 and same
          and "internal error" not in result.message, f"{result.message}, moved {off:.4g}, joints as before {same}")
