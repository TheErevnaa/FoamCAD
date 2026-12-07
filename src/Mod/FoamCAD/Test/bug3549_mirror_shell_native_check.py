# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: Shell on a face of a mirror copy shells the Symmetry group, not only its source
(BUG-3549, PLAN-027 replay R507), and Scale about the centre of mass takes a compound (replay R518).

- BUG-3549: Mirror a box (Symmetry group [box, copy]), Pull the copy's top face 2 mm (both members follow), then
  DIRECT.SHELL on the copy's top face. The edit is made on the source, as every edit of a linked copy is, but the
  shell (Part::Thickness) holds its body in `Faces`, not `Base`, so linked_edit found no new tip: the source was
  hollowed and the copy kept showing the solid Pull. Now the copy's Source is the Shell, the group holds the Shell,
  and the copy is hollow with its top face open. Fails on 1cdc81ad5e.
- R518: CAD.SCALE about="centre_of_mass" on a compound (the bodies fixture's K10_linpat, a fused Draft array)
  rolled back with "FoamCAD hit an internal error": a Part.Compound has no CenterOfMass. Fails on 1cdc81ad5e.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


class Model:
    def __init__(self, tag):
        self.doc = FoamApp.newDocument(tag)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        register_direct(self.facade)
        self.tag, self.count = tag, 0

    def run(self, operation, **params):
        self.count += 1
        result = self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"{self.tag}-{self.count}", params=params))
        if not result.succeeded:
            print(f"  {operation}: {result.status.value} {result.message}", flush=True)
        return result


def top_face(obj):
    return next(i for i, f in enumerate(obj.Shape.Faces, 1)
                if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.999)


def mirror_pull_shell():
    m = Model("Bug3549MirrorShell")
    doc = m.doc
    try:
        steps = [m.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(10), height=mm(30),
                       position=[mm(10), mm(0), mm(0)])]
        steps.append(m.run("CAD.MIRROR", base="Box", plane="YZ"))
        if not all(r.succeeded for r in steps):
            check("fixture: box and Mirror commit", False)
            return
        group = doc.getObject(steps[-1].created[-1].identifier)
        source = doc.getObject("Box")
        copy = next(o for o in group.Group if o is not source)
        pull = m.run("DIRECT.PULL.PLANAR", base=copy.Name, faces=[top_face(copy)], distance=mm(2))
        check(f"fixture: Pull of the copy's top face commits and both members follow (copy V {copy.Shape.Volume:.0f})",
              pull.succeeded and abs(copy.Shape.Volume - 6400.0) < 0.5)
        tip = group.Group[0]
        shell = m.run("DIRECT.SHELL", base=copy.Name, faces=[top_face(copy)], thickness=mm(2), inward=True)
        doc.recompute()
        made = doc.getObject(shell.created[-1].identifier) if shell.succeeded and shell.created else None
        check(f"Shell on the copy's face commits ({shell.status.value}: {shell.message[:120]}; warnings "
              f"{list(getattr(shell, 'warnings', ()) or ())})", made is not None)
        if made is None:
            return
        members = [o.Name for o in group.Group]
        check(f"the group holds the Shell in place of the Pull: {members}", members == [made.Name, copy.Name])
        check(f"the copy's Source is the Shell: {getattr(copy.Source, 'Name', None)}", copy.Source is made)
        solid = copy.Shape.Volume
        check(f"the copy is hollow like the source: copy V {solid:.0f}, shell V {made.Shape.Volume:.0f}, "
              f"faces {len(copy.Shape.Faces)} / {len(made.Shape.Faces)}",
              abs(solid - made.Shape.Volume) < 0.5 and solid < 6400.0 - 1.0
              and len(copy.Shape.Faces) == len(made.Shape.Faces) == 11)
        check(f"the Pull it replaced is hidden ({tip.Name} visible {tip.Visibility}), the Shell shown "
              f"({made.Visibility})", tip.Visibility is False and made.Visibility is True)
    finally:
        FoamApp.closeDocument(doc.Name)


def scale_compound():
    import Part  # noqa: PLC0415

    m = Model("R518ScaleCompound")
    doc = m.doc
    try:
        # the fixture's K10_linpat is a fused Draft array, a Part.Compound of solids; a plain compound stands for it
        pair = doc.addObject("Part::Feature", "Pair")
        pair.Shape = Part.makeCompound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, FoamApp.Vector(30, 0, 0))])
        doc.recompute()
        before = pair.Shape.Volume
        res = m.run("CAD.SCALE", target=["Pair"], factor=0.5, about="centre_of_mass")
        made = doc.getObject(res.created[-1].identifier) if res.succeeded and res.created else None
        volume = made.Shape.Volume if made is not None else None
        centre = made.Shape.BoundBox.Center if made is not None else None
        check(f"CAD.SCALE x0.5 about the centre of mass on a compound commits ({res.status.value}: "
              f"{res.message[:120]}), volume {before:.0f} -> {volume}, centre {centre}",
              made is not None and abs(volume - before / 8.0) < 0.01
              and centre is not None and abs(centre.x - 20.0) < 1e-6 and abs(centre.z - 5.0) < 1e-6)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    for part in (mirror_pull_shell, scale_compound):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - one broken part must not hide the others' verdicts
            check(f"{part.__name__} raised {type(exc).__name__}: {exc}", False)
    print(f"bug3549_mirror_shell_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
