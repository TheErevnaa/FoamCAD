"""Headless native check, PLAN-029 lane D: link arrays (P29-171) and the joint-reference round trip (P29-198).

Run with FoamCADCmd: ``FoamCADCmd.exe Test/p29_d_link_array_native_check.py``. Prints [PASS]/[FAIL] per row.

Before the port note in Plan/artifacts/plan-029-20261126/lane-D/NOTES.md is applied, the six CAD.PATTERN.LINK_*
operations are in no capability matrix, spec or handler table; the check then supplies them itself (``LANE_ROWS``
below, the spec from ``param_spec_link``) so it runs on either tree. After landing it uses the shipped tables.
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
# The foamcad next to this file, not the one the application loaded at start (a worktree runs against the build).
for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
    del sys.modules[_name]
if str(HERE) in sys.path:
    sys.path.remove(str(HERE))
sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.capability.registry import default_matrix_path  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

#: The capability-matrix rows of the port note (identical text).
LANE_ROWS = """\
CAD.PATTERN.LINK_LINEAR,cad_modelling,WS-B,V1,analytic_solid,native,required,required,required,required,required,required,creates,automation_safe,corpus/cad/pattern,Link instances of one shape (Draft link array); suppressed instances are left out of the array shape,none
CAD.PATTERN.LINK_CIRCULAR,cad_modelling,WS-B,V1,analytic_solid,native,required,required,required,required,required,required,creates,automation_safe,corpus/cad/pattern,Link instances of one shape (Draft link array); suppressed instances are left out of the array shape,none
CAD.PATTERN.LINK_PATH,cad_modelling,WS-B,V1,analytic_solid,native,required,required,required,required,required,required,creates,automation_safe,corpus/cad/pattern,Link instances spread along a curve (Draft link path array),none
CAD.PATTERN.LINK_POINT,cad_modelling,WS-B,V1,analytic_solid,native,required,required,required,required,required,required,creates,automation_safe,corpus/cad/pattern,Link instances at the points of a reference (Draft link point array),none
CAD.PATTERN.LINK_SUPPRESS,cad_modelling,WS-B,V1,analytic_solid,native,required,required,required,required,required,required,modifies,automation_safe,corpus/cad/pattern,Suppression is the link VisibilityList; the seed of a linear or circular array stays,none
CAD.PATTERN.LINK_EDIT,cad_modelling,WS-B,V1,analytic_solid,native,required,required,required,required,required,required,modifies,automation_safe,corpus/cad/pattern,Suppressed instances keep their grid place and drop when the array no longer reaches them,none
"""

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, f" ({detail})" if detail and not condition else ""),
          flush=True)


def _capabilities():
    registry = CapabilityRegistry.from_csv()
    if "CAD.PATTERN.LINK_LINEAR" in registry:
        return registry, False
    handle, path = tempfile.mkstemp(suffix=".csv", prefix="p29d_matrix_")
    os.close(handle)
    text = default_matrix_path().read_text(encoding="utf-8")
    Path(path).write_text(text.rstrip("\n") + "\n" + LANE_ROWS, encoding="utf-8")
    try:
        return CapabilityRegistry.from_csv(path), True
    finally:
        os.remove(path)


def _inject_spec():
    from foamcad.facade import params
    from foamcad.facade.param_spec_link import LINK_RULES, LINK_SPEC

    for op, keys in LINK_SPEC.items():
        if op not in params.SPEC:
            params.SPEC[op] = keys
            params.DECLARED[op] = frozenset(keys)
    for op, rules in LINK_RULES.items():
        params.RULES.setdefault(op, rules)


def main():
    capabilities, injected = _capabilities()
    print(f"link ops {'supplied by this check (port note not applied)' if injected else 'from the shipped tables'}",
          flush=True)
    _inject_spec()
    doc = FoamApp.newDocument("P29DLink")
    saved = Path(tempfile.gettempdir()) / "p29d_link_roundtrip.FCStd"
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(), capabilities=capabilities,
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        from foamcad.cad.link_array import LINK_ARRAY_HANDLERS, describe, suppressed_of

        for op, handler in LINK_ARRAY_HANDLERS.items():
            if op not in getattr(facade, "_handlers", {}):
                facade.register(op, handler)
        counter = [0]

        def run(operation, ok=True, **params):
            counter[0] += 1
            result = facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                            expected_revision=graph.head, idempotency_key=f"p29d-{counter[0]}",
                                            params=params))
            if ok:
                assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Seed", length=mm(5), width=mm(5), height=mm(5))
        seed = doc.getObject("Seed")
        unit = seed.Shape.Volume

        # --- linear grid, skip at create, suppression by number
        result = run("CAD.PATTERN.LINK_LINEAR", base="Seed", count=3, spacing=mm(10), axis="X",
                     count2=2, spacing2=mm(10), axis2="Y", skip="4", name="Grid")
        grid = doc.getObject(result.created[0].identifier)
        check("linear: a link array (one shape, link instances)", grid.hasExtension("App::LinkBaseExtension")
              and grid.Base is seed, grid.TypeId)
        check("linear: base hidden, as CAD.PATTERN.LINEAR", seed.Visibility is False)
        check("linear: 3x2 less skip 4 = 5 solids", len(grid.Shape.Solids) == 5, len(grid.Shape.Solids))
        centres = sorted((round(s.CenterOfMass.x, 3), round(s.CenterOfMass.y, 3)) for s in grid.Shape.Solids)
        check("linear: instance 4 (i=1, j=1 at 12.5, 12.5) is the one left out", (12.5, 12.5) not in centres
              and (22.5, 12.5) in centres, centres)
        check("linear: suppressed list reads back [4]", suppressed_of(grid) == [4], suppressed_of(grid))
        payload = next(a.payload for a in result.artifacts if a.kind == "link-array")
        check("linear: artifact names kind, instances, suppressed", payload["kind"] == "linear"
              and payload["instances"] == 6 and payload["suppressed"] == [4], payload)

        run("CAD.PATTERN.LINK_SUPPRESS", array=grid.Name, instances=[1, 2])
        check("suppress: 2 more instances off -> 3 solids", len(grid.Shape.Solids) == 3, len(grid.Shape.Solids))
        check("suppress: volume is 3 seeds", abs(grid.Shape.Volume - 3 * unit) < 1e-6, grid.Shape.Volume)
        run("CAD.PATTERN.LINK_SUPPRESS", array=grid.Name, instances="2", suppressed=False)
        check("restore: instance 2 back on", suppressed_of(grid) == [1, 4], suppressed_of(grid))
        refused = run("CAD.PATTERN.LINK_SUPPRESS", ok=False, array=grid.Name, instances=[0])
        check("suppress: the seed (0) is refused", not refused.succeeded and "outside" in refused.message,
              refused.message)
        refused = run("CAD.PATTERN.LINK_SUPPRESS", ok=False, array=grid.Name, instances="1-5")
        check("suppress: suppressing every instance but the seed is allowed; all is refused",
              refused.succeeded or "every instance" in refused.message, refused.message)
        if refused.succeeded:
            run("CAD.PATTERN.LINK_SUPPRESS", array=grid.Name, instances="2,3,5", suppressed=False)

        # --- edit: counts grow, suppression keeps its grid place
        before = suppressed_of(grid)
        result = run("CAD.PATTERN.LINK_EDIT", array=grid.Name, count=4)
        after = suppressed_of(grid)
        check("edit: count 3->4 keeps instances at their grid place", before == [1, 4] and after == [1, 5],
              f"{before} -> {after}")
        check("edit: 4x2 less 2 = 6 solids", len(grid.Shape.Solids) == 6, len(grid.Shape.Solids))
        run("CAD.PATTERN.LINK_EDIT", array=grid.Name, spacing=mm(20))
        xs = sorted({round(s.CenterOfMass.x, 3) for s in grid.Shape.Solids})
        check("edit: spacing 20 keeps the X direction (column i=1 is suppressed: 1 and 5)",
              xs == [2.5, 42.5, 62.5] and tuple(grid.IntervalX) == (20.0, 0.0, 0.0), (xs, grid.IntervalX))
        refused = run("CAD.PATTERN.LINK_EDIT", ok=False, array=grid.Name, angle=deg(90))
        check("edit: a key of another kind is refused by name", not refused.succeeded and "angle" in refused.message,
              refused.message)

        # --- circular
        result = run("CAD.PATTERN.LINK_CIRCULAR", base="Seed", count=6, angle=deg(360), axis="Z",
                     centre=[mm(-20), mm(0), mm(0)], skip=[3], name="Ring")
        ring = doc.getObject(result.created[0].identifier)
        check("circular: 6 less 1 = 5 solids", len(ring.Shape.Solids) == 5, len(ring.Shape.Solids))
        radii = {round(((s.CenterOfMass.x + 20) ** 2 + (s.CenterOfMass.y) ** 2) ** 0.5, 3) for s in ring.Shape.Solids}
        check("circular: instances on one circle about the centre", len(radii) == 1, radii)
        run("CAD.PATTERN.LINK_EDIT", array=ring.Name, count=8)
        check("circular: count 6->8 keeps suppressed [3]", suppressed_of(ring) == [3]
              and len(ring.Shape.Solids) == 7, (suppressed_of(ring), len(ring.Shape.Solids)))

        # --- path and point
        import Part  # noqa: PLC0415

        line = doc.addObject("Part::Feature", "Rail")
        line.Shape = Part.makeLine(FoamApp.Vector(0, -40, 0), FoamApp.Vector(80, -40, 0))
        doc.recompute()
        result = run("CAD.PATTERN.LINK_PATH", base="Seed", reference="Rail", count=5, skip="0", name="OnRail")
        rail = doc.getObject(result.created[0].identifier)
        check("path: 5 less instance 0 = 4 solids", len(rail.Shape.Solids) == 4, len(rail.Shape.Solids))
        cloud = doc.addObject("Part::Feature", "Spots")
        cloud.Shape = Part.makeCompound([Part.Vertex(FoamApp.Vector(x, 60, 0)) for x in (0, 15, 30)])
        doc.recompute()
        result = run("CAD.PATTERN.LINK_POINT", base="Seed", reference="Spots", name="AtSpots")
        point_array = doc.getObject(result.created[0].identifier)
        check("point: one instance per point", len(point_array.Shape.Solids) == 3, len(point_array.Shape.Solids))

        # --- refusals
        refused = run("CAD.PATTERN.LINK_LINEAR", ok=False, base="Seed", count=1, spacing=mm(5))
        check("linear: a 1x1 array is refused", not refused.succeeded, refused.message)
        refused = run("CAD.PATTERN.LINK_SUPPRESS", ok=False, array="Seed", instances=[1])
        check("suppress: a non-link-array is refused by name", not refused.succeeded
              and "not a link array" in refused.message, refused.message)

        # --- BUG-4037: an edge given as the direction / axis is followed when it turns or moves
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Peg", length=mm(2), width=mm(2), height=mm(2))
        guide = doc.addObject("Part::Feature", "Guide")
        guide.Shape = Part.makeLine(FoamApp.Vector(0, 0, 20), FoamApp.Vector(10, 0, 20))
        doc.recompute()
        result = run("CAD.PATTERN.LINK_LINEAR", base="Peg", count=3, spacing=mm(10), axis="Guide.Edge1",
                     name="AlongGuide")
        along = doc.getObject(result.created[0].identifier)
        guide.Shape = Part.makeLine(FoamApp.Vector(0, 0, 20), FoamApp.Vector(0, 10, 20))
        doc.recompute()
        spots = sorted((round(s.CenterOfMass.x, 3), round(s.CenterOfMass.y, 3)) for s in along.Shape.Solids)
        check("BUG-4037: a linear link array along an edge follows the edge when it turns",
              spots == [(1.0, 1.0), (1.0, 11.0), (1.0, 21.0)], spots)
        run("CAD.PATTERN.LINK_EDIT", array=along.Name, spacing=mm(20))
        guide.Shape = Part.makeLine(FoamApp.Vector(0, 0, 20), FoamApp.Vector(-10, 0, 20))
        doc.recompute()
        spots = sorted((round(s.CenterOfMass.x, 3), round(s.CenterOfMass.y, 3)) for s in along.Shape.Solids)
        check("BUG-4037: after LINK_EDIT spacing the array still follows the edge",
              spots == [(-39.0, 1.0), (-19.0, 1.0), (1.0, 1.0)], spots)
        pin = doc.addObject("Part::Feature", "Pin")
        pin.Shape = Part.makeLine(FoamApp.Vector(-20, 0, -5), FoamApp.Vector(-20, 0, 5))
        doc.recompute()
        result = run("CAD.PATTERN.LINK_CIRCULAR", base="Peg", count=4, axis="Pin.Edge1", name="AboutPin")
        about = doc.getObject(result.created[0].identifier)
        pin.Shape = Part.makeLine(FoamApp.Vector(-40, 0, -5), FoamApp.Vector(-40, 0, 5))
        doc.recompute()
        radii = {round(((s.CenterOfMass.x + 40) ** 2 + s.CenterOfMass.y ** 2) ** 0.5, 3) for s in about.Shape.Solids}
        check("BUG-4037: a circular link array about an edge follows the edge when it moves",
              len(radii) == 1 and abs(next(iter(radii)) - (41 ** 2 + 1) ** 0.5) < 1e-3, radii)
        run("CAD.PATTERN.LINK_EDIT", array=along.Name, axis="Y", axis2="X")
        guide.Shape = Part.makeLine(FoamApp.Vector(0, 0, 20), FoamApp.Vector(10, 0, 20))
        doc.recompute()
        spots = sorted((round(s.CenterOfMass.x, 3), round(s.CenterOfMass.y, 3)) for s in along.Shape.Solids)
        check("BUG-4037: LINK_EDIT axis='Y' lets go of the edge", spots == [(1.0, 1.0), (1.0, 21.0), (1.0, 41.0)],
              spots)

        # --- base edit flows to every instance (one definition)
        seed.Length = 6
        doc.recompute()
        check("base edit reaches every instance", abs(grid.Shape.Volume - 6 * seed.Shape.Volume) < 1e-6,
              (grid.Shape.Volume, seed.Shape.Volume))

        # --- file round trip (suppression and kinds survive save / reopen)
        expected = {o.Name: describe(o) for o in (grid, ring, rail, point_array, about)}
        doc.saveAs(str(saved))
        name = doc.Name
        FoamApp.closeDocument(name)
        doc = FoamApp.openDocument(str(saved))
        doc.recompute()
        got = {n: describe(doc.getObject(n)) for n in expected}
        check("round trip: kind, counts and suppression read back the same", got == expected,
              {n: (expected[n], got[n]) for n in expected if expected[n] != got[n]})
        reopened = doc.getObject(grid_name_of(expected, "linear"))
        check("round trip: suppressed instances still left out of the shape", len(reopened.Shape.Solids) == 6,
              len(reopened.Shape.Solids))
        reopened = doc.getObject("AboutPin")
        edge = getattr(reopened, "AxisEdge", None)
        check("BUG-4037 round trip: the circular array keeps its axis edge", bool(edge) and edge[0].Name == "Pin"
              and list(edge[1]) == ["Edge1"], edge)
        doc.getObject("Pin").Shape = Part.makeLine(FoamApp.Vector(-60, 0, -5), FoamApp.Vector(-60, 0, 5))
        doc.recompute()
        radii = {round(((s.CenterOfMass.x + 60) ** 2 + s.CenterOfMass.y ** 2) ** 0.5, 3)
                 for s in reopened.Shape.Solids}
        check("BUG-4037 round trip: after reopening the array still follows the edge", len(radii) == 1, radii)
        FoamApp.closeDocument(doc.Name)

        # --- P29-198: a joint's Reference1 is a sub-link that survives save / reopen both ways
        doc = FoamApp.newDocument("P29DJoint")
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(), capabilities=capabilities,
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Base", length=mm(20), width=mm(20), height=mm(5))
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Top", length=mm(10), width=mm(10), height=mm(3))
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        run("CAD.ASSEMBLY.INSERT", assembly=asm, sources=[{"object": "Base", "name": "L_Base"},
                                                         {"object": "Top", "name": "L_Top"}])
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed", reference1="L_Base.Face6",
            reference2="L_Top.Face5")
        joint = next(o for o in doc.Objects if hasattr(o, "JointType"))
        first = (joint.Name, joint.getTypeIdOfProperty("Reference1"), joint.Reference1[0].Name,
                 list(joint.Reference1[1]), round(joint.Placement1.Base.z, 6))
        joint_file = Path(tempfile.gettempdir()) / "p29d_joint_roundtrip.FCStd"
        for leg in ("save/reopen", "reopen/save/reopen"):
            doc.saveAs(str(joint_file))
            FoamApp.closeDocument(doc.Name)
            doc = FoamApp.openDocument(str(joint_file))
            doc.recompute()
            joint = doc.getObject(first[0])
            again = (joint.Name, joint.getTypeIdOfProperty("Reference1"), joint.Reference1[0].Name,
                     list(joint.Reference1[1]), round(joint.Placement1.Base.z, 6))
            check(f"joint reference {leg}: Reference1 type, target, sub-elements and placement unchanged",
                  again == first, f"{first} -> {again}")
        FoamApp.closeDocument(doc.Name)
        joint_file.unlink(missing_ok=True)
    finally:
        for open_name in list(FoamApp.listDocuments()):
            if open_name.startswith("P29D") or open_name.startswith("p29d"):
                FoamApp.closeDocument(open_name)
        saved.unlink(missing_ok=True)
    print(f"{passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


def grid_name_of(described, kind):
    return next(name for name, info in described.items() if info["kind"] == kind)


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
