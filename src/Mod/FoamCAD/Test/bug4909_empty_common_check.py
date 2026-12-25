# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4909: an empty solid common is not taken as "clear" without a second look (headless).

The kernel gives an empty common for two drilled plates at 3 degrees that lie 4 mm deep in each other, and the
assembly interference said they were clear. The same answer was believed by the other overlap tools. A pair that
cannot be compared says so.
Run: python Distribution/run_checks.py --only bug4909_empty_common_check.py
"""
import os
import sys
import traceback
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

NAME = "bug4909_empty_common_check"
lane = J.Lane(NAME)


class Shape:
    """A real shape whose solid common is empty, or fails, as the kernel's is for some pairs."""

    def __init__(self, shape, fails=False):
        self._shape, self._fails = shape, fails

    def __getattr__(self, name):
        return getattr(self._shape, name)

    def common(self, *_args):
        import Part
        if self._fails:
            raise RuntimeError("the kernel gave up")
        return Part.makeCompound([])


    def cut(self, tool):
        return self._shape.cut(getattr(tool, "_shape", tool))


class Unreadable(Shape):
    """A body whose faces the kernel cannot read either: nobody knows whether it overlaps."""

    @property
    def Faces(self):  # noqa: N802
        raise RuntimeError("the kernel gave up")

    Solids = property(lambda self: [Unreadable._Solid(s) for s in self._shape.Solids])

    class _Solid:
        def __init__(self, solid):
            self.BoundBox, self.Volume, self.Faces = solid.BoundBox, solid.Volume, solid.Faces

        def isInside(self, *_args):  # noqa: N802
            return False


class Blind(Shape):
    """A freeform body the kernel also places every point outside of (BUG-300); the rest of it can be read."""

    Solids = property(lambda self: [Blind._Solid(s) for s in self._shape.Solids])

    class _Solid:
        def __init__(self, solid):
            self._solid = solid

        def __getattr__(self, name):
            return getattr(self._solid, name)

        def isInside(self, *_args):  # noqa: N802
            return False


def session(name):
    import FoamApp
    from foamcad.agent.discovery import register_families
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Actor, Command, Facade, Source
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic import RegionTable

    doc = FoamApp.newDocument(name)
    facade = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    register_families(facade)

    def run(op, **params):
        return facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API, expected_revision=facade.head,
                                      idempotency_key=uuid.uuid4().hex, params=params))
    return doc, run


def plate(n, z, turn):
    import Part
    from FoamApp import Vector as V
    p = 200.0 / n
    shape = Part.makeBox(200, 200, 10).cut(Part.makeCompound(
        [Part.makeCylinder(p * .3, 12, V((i + .5) * p, (j + .5) * p, -1)) for i in range(n) for j in range(n)]))
    shape.rotate(V(100, 100, 5), V(0.02, 0.03, 1), turn)
    shape.translate(V(0, 0, z))
    return shape.Solids[0]


def plates(name, n, z):
    """(run, assembly name) of two drilled plates in an assembly, the second turned 3 degrees and `z` higher."""
    from foamcad.facade import Quantity
    doc, run = session(name)
    for part, turn in (("A", 0), ("B", 3)):
        doc.addObject("Part::Feature", part + name).Shape = plate(n, z if turn else 0, turn)
    doc.recompute()
    assembly = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    for part in "AB":
        run("CAD.ASSEMBLY.INSERT", assembly=assembly, source=part + name, name="L" + part,
            position=[Quantity(0.0, "mm"), Quantity(0.0, "mm"), Quantity(float(z if part == "B" else 0), "mm")])
    return doc, run, assembly


def report(reply):
    return next((a.payload for a in reply.artifacts if a.kind == "interference_report"), {"pairs": [{}]})


def drilled_plates():
    doc, run, assembly = plates("Deep", 14, 6)
    reply = run("CAD.ASSEMBLY.INTERFERENCE", assembly=assembly)
    row = report(reply)["pairs"][0]
    lane.check(row.get("interferes") is True, "plates 4 mm deep in each other interfere", (row, reply.message))
    volume = row.get("common_volume_mm3")
    lane.check(volume is None or 80000 < volume < 110000, "their volume is about right or said to be unknown", volume)
    lane.check(report(reply).get("interference_count") == 1, "and are counted",
               ("in %s ms" % report(reply).get("elapsed_ms"), report(reply).get("interference_count")))
    reply = run("CAD.INTERFERENCE", targets=["ADeep", "BDeep"])
    row = report(reply)["pairs"][0]
    volume = row.get("common_volume_mm3")
    lane.check(row.get("interferes") is True and (volume is None or 80000 < volume < 110000),
               "Interference of the two bodies: the same", (row, reply.message))


def compared(run, assembly, a, b):
    """The interference report of two bodies given as the leaves of `assembly`."""
    from foamcad.cad import assembly_tools
    leaves = assembly_tools.leaf_occurrences
    assembly_tools.leaf_occurrences = lambda _assembly, **_: [
        {"name": n, "path": n, "chain": ["Asm", n], "names": {"Asm", n}, "label": n, "group": None, "shape": s} for n, s in (("P", a), ("Q", b))]
    try:
        reply = run("CAD.ASSEMBLY.INTERFERENCE", assembly=assembly)
    finally:
        assembly_tools.leaf_occurrences = leaves
    return reply, report(reply)


def clear_pairs():
    """Clear pairs whose boxes overlap: what the second look costs them."""
    import Part
    from FoamApp import Vector as V

    drilled = plate(14, 0, 0)
    corner = drilled.cut(Part.makeBox(150, 150, 10, V(50, 50, 0))).Solids[0]
    block = plate(14, 0, 0).common(Part.makeBox(140, 140, 10, V(55, 55, 0))).Solids[0]
    ell = Part.makeBox(30, 30, 10).cut(Part.makeBox(20, 20, 10, V(10, 10, 0)))
    pitch = 200.0 / 14
    doc, run = session("Clear")
    assembly = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    for label, a, b in (("a pin in a hole of a drilled plate", drilled,
                         Part.makeCylinder(3, 30, V(6.5 * pitch, 6.5 * pitch, -10))),
                        ("a drilled block in the corner of a drilled plate", corner, block),
                        ("a box in the corner of an L", ell, Part.makeBox(15, 15, 10, V(12, 12, 0)))):
        times, row = [], {}
        for _ in range(5):
            _reply, payload = compared(run, assembly, a, b)
            row = payload["pairs"][0]
            times.append(payload.get("elapsed_ms", 0))
        lane.check(row.get("interferes") is False and row.get("common_volume_mm3") == 0.0
                   and not row.get("comparison_failed"), label + " is clear",
                   ("best of 5: %.1f ms" % min(times), row))


def small_shapes():
    """The bodies of small cases as assembly rows, with a common that is empty or fails."""
    import Part
    from FoamApp import Vector as V
    from foamcad.cad import assembly_review, assembly_tools

    box = Part.makeBox(20, 20, 20)
    tilted = Part.makeBox(20, 20, 20)
    tilted.rotate(V(0, 0, 0), V(1, 0.3, 0), 2)
    tilted.translate(V(0, 0, 19.6))
    ell = Part.makeBox(30, 30, 10).cut(Part.makeBox(20, 20, 10, V(10, 10, 0)))
    bore = Part.makeBox(20, 20, 20).cut(Part.makeCylinder(5, 20, V(10, 10, 0)))
    cases = (("a corner dips in 0.4 mm", box, tilted, True),
             ("one inside the other", box, Part.makeBox(2, 2, 2, V(9, 9, 9)), True),
             ("a box in the corner of an L", ell, Part.makeBox(15, 15, 10, V(12, 12, 0)), False),
             ("a pin that fills its bore", bore, Part.makeCylinder(5, 20, V(10, 10, 0)), False),
             ("a ball that rests on a box", box, Part.makeSphere(5, V(10, 10, 25)), False),
             ("a ball that rests in a corner", ell, Part.makeSphere(3, V(13, 13, 5)), False),
             ("boxes side by side", box, Part.makeBox(20, 20, 20, V(20, 5, 5)), False))
    doc, run = session("Small")
    assembly = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    leaves = assembly_tools.leaf_occurrences

    def compare(a, b, kind):
        a, b = kind(a), kind(b)
        reply, payload = compared(run, assembly, a, b)
        assembly_tools.leaf_occurrences = lambda _assembly, **_: [
            {"name": n, "path": n, "chain": ["Asm", n], "names": {"Asm", n}, "label": n, "group": None, "shape": s} for n, s in (("P", a), ("Q", b))]
        try:
            hits = assembly_review._collisions(doc.getObject(assembly), {"P"}, 0.01)
        except Exception as exc:  # noqa: BLE001 - what the drag then says
            hits = [exc]
        finally:
            assembly_tools.leaf_occurrences = leaves
        return reply, payload, hits

    for label, a, b, overlap in cases:
        for how, kind in (("kernel", lambda s: s), ("empty", Shape), ("fails", lambda s: Shape(s, True))):
            reply, payload, hits = compare(a, b, kind)
            row = payload["pairs"][0]
            good = row.get("interferes") is overlap and bool(hits) is overlap
            if how == "fails" and not overlap:  # they touch and the kernel failed: no answer, never "clear"
                good = row.get("interferes") is None and bool(row.get("comparison_failed")) or good
            lane.check(good, "%s, common %s: %s" % (label, how, "overlap" if overlap else "none"),
                       (row, hits, reply.message))
    for label, a, b, overlap in cases:
        reply, payload, hits = compare(a.toNurbs(), b.toNurbs(), Blind)
        row = payload["pairs"][0]
        lane.check(row.get("interferes") is overlap and bool(hits) is overlap,
                   "%s, freeform, common empty, points misplaced: %s" % (label, "overlap" if overlap else "none"),
                   (row, hits, reply.message))
    reply, payload, hits = compare(box, tilted, lambda s: Unreadable(s, True))
    row = payload["pairs"][0]
    lane.check(reply.status.value == "COMMITTED" and row.get("interferes") is None
               and "gave up" in str(row.get("comparison_failed")) and row.get("common_volume_mm3") is None
               and payload.get("failed_count") == 1 and payload.get("interference_count") == 0,
               "a pair nobody can compare: the row says the comparison failed", (payload, reply.message))
    lane.check(len(hits) == 1 and isinstance(hits[0], dict) and hits[0].get("comparison_failed"),
               "a drag does not take it as clear", hits)


def other_tools():
    import Part
    from FoamApp import Vector as V
    from foamcad.agent import handoff
    from foamcad.cfd import interface_report
    from foamcad.prep import diagnose, repair_extra

    a, b = Part.makeBox(20, 20, 20), Part.makeBox(20, 20, 20, V(10, 10, 10))
    pair = [("A", Shape(a)), ("B", Shape(b))]
    rows = interface_report.measure(pair, tol=0.01, max_gap=1.0)
    lane.check(rows[0]["kind"] == "unmeasured", "Interface Report: an overlap of unknown volume is not a contact", rows)
    named = [SimpleNamespace(Name=n, Shape=s) for n, s in pair]
    lane.check(handoff._overlapping(named) == ["A/B"], "the export names the overlapping pair", handoff._overlapping(named))
    kept, trimmed = repair_extra.trim_overlaps([s for _n, s in pair])
    lane.check(trimmed == [1], "Trim Overlaps cuts the second body", trimmed)
    for how, shapes, wanted in (("empty", pair, "GEOM.OVERLAP"),
                                ("unreadable", [(n, Unreadable(s._shape, True)) for n, s in pair],
                                 "GEOM.OVERLAP_UNCHECKED")):
        try:
            found = [f.finding_id for f in diagnose.interference_findings(shapes)]
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            found = [repr(exc)]
        lane.check(wanted in found, "geometry check, common %s: %s" % (how, wanted), found)


def main():
    for part in (small_shapes, other_tools, clear_pairs, drilled_plates):
        try:
            part()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % part.__name__, exc)
    return lane.finish(os.environ.get("P24_CHECK_EVIDENCE"))


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
