# SPDX-License-Identifier: LGPL-2.1-or-later
"""DIRECT.REPLACE_FACE.NURBS certified evidence (SM-28, ADR-RG7-001).

Drives the promoted operation through the Facade, the way an agent or the GUI
reaches it, and checks the three RG7 criteria ADR-RG7-001 closed the gate on:

  1. every accepted result carries a certified upper bound on its deviation,
     never below the sampled measurement;
  2. every refusal leaves the previous revision intact and adds nothing;
  3. the certified classes are enforced -- an over-limit, holed or analytic
     case is refused with the reason.

It also re-derives the bound on recompute after a save and reopen, and checks
that an upstream change pushing the replacement past MaxDeviation fails the
recompute instead of keeping a stale number.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

OP = "DIRECT.REPLACE_FACE.NURBS"
failures = []


def check(condition, message):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", message))
    if not condition:
        failures.append(message)


def nurbs_box(doc, name):
    base = doc.addObject("Part::Feature", name)
    base.Shape = Part.makeBox(10, 20, 30).toNurbs()
    return base


def target_of(base):
    """Face index of the box's top (z = 30) face: a planar degree-1 B-spline."""
    for index, face in enumerate(base.Shape.Faces, 1):
        if type(face.Surface).__name__ == "BSplineSurface" and abs(face.CenterOfMass.z - 30) < 1e-9:
            return index
    raise AssertionError("no top face")


def bumped(face, height):
    """The same face as a bicubic net with one interior pole raised by `height`.

    The boundary poles do not move, so the replacement closes the same opening;
    only the interior departs from the original.
    """
    surface = face.Surface.copy()
    surface.increaseDegree(3, 3)
    for k in (0.25, 0.5, 0.75):
        u0, u1, v0, v1 = surface.bounds()
        surface.insertUKnot(u0 + (u1 - u0) * k, 1, 1e-9)
        surface.insertVKnot(v0 + (v1 - v0) * k, 1, 1e-9)
    i, j = surface.NbUPoles // 2 + 1, surface.NbVPoles // 2 + 1
    surface.setPole(i, j, surface.getPole(i, j) + FoamApp.Vector(0, 0, height))
    return surface.toShape()


def run(facade, graph, key, actor=Actor.USER, **params):
    return facade.execute(Command(
        command_id=OP, actor=actor, source=Source.GUI if actor is Actor.USER else Source.FOAMAGENT,
        expected_revision=graph.head, idempotency_key=key, params=params,
    ))


def evidence_of(result):
    return next((a.payload for a in result.artifacts if a.kind == "nurbs_replace_evidence"), {})


def refused_cleanly(doc, graph, result, before_head, before_names, label):
    check(not result.succeeded, "%s: refused" % label)
    check(graph.head == before_head, "%s: previous revision intact" % label)
    check(sorted(o.Name for o in doc.Objects) == before_names, "%s: no object added" % label)
    print("      %s" % (result.message or "")[:220].replace("\n", " "))


def main():
    doc = FoamApp.newDocument("rg7_nurbs")
    base = nurbs_box(doc, "NurbsBase")
    target = target_of(base)
    top = base.Shape.Faces[target - 1]

    copy = doc.addObject("Part::Feature", "CopyFace")
    copy.Shape = top.copy()
    small = doc.addObject("Part::Feature", "Bump05")
    small.Shape = bumped(top, 0.5)
    holed = doc.addObject("Part::Feature", "HoledFace")
    holed.Shape = top.cut(Part.makeCylinder(2, 60, FoamApp.Vector(5, 10, 0)))
    doc.recompute()

    graph = RevisionGraph(root_actor="user")
    facade = Facade(
        graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(), document=doc,
    )
    register_all(facade)
    common = {"base": base.Name, "face": target, "replacement_face": 1,
              "boundary_tolerance": Quantity(0.001, "mm")}

    print("1. identical replacement, max_deviation 0.001 mm")
    result = run(facade, graph, "copy", replacement=copy.Name,
                 max_deviation=Quantity(0.001, "mm"), **common)
    evidence = evidence_of(result)
    check(result.succeeded, "commits (%s)" % result.status)
    check(evidence.get("certified_bound") is True, "evidence carries a certified bound")
    check(evidence.get("deviation_bound_mm", 1) <= 1e-6, "bound ~ 0 (%s)" % evidence.get("deviation_bound_mm"))
    check(evidence.get("gate_status") == "CLOSED (ADR-RG7-001)", "gate recorded closed")
    check(evidence.get("release_class") == "post_v1", "release class post_v1")
    node = doc.getObject("ReplaceFaceNURBS")
    check(node is not None and node.CertifiedDeviationBound, "node carries the certified flag")
    check(doc.getObject(base.Name) is not None, "base retained as lineage")

    print("2. bumped interior pole 0.5 mm, max_deviation 0.05 mm (over limit)")
    head, names = graph.head, sorted(o.Name for o in doc.Objects)
    result = run(facade, graph, "bump-over", replacement=small.Name,
                 max_deviation=Quantity(0.05, "mm"), **common)
    refused_cleanly(doc, graph, result, head, names, "over limit")
    evidence = evidence_of(result)
    check(evidence.get("accepted") is False and "max_deviation" in result.message,
          "refusal names the limit")

    print("3. same bump, max_deviation 1 mm, run by an agent")
    result = run(facade, graph, "bump-ok", actor=Actor.AGENT, replacement=small.Name,
                 max_deviation=Quantity(1.0, "mm"), name="ReplaceBump", **common)
    evidence = evidence_of(result)
    check(result.status.value != "rejected" and evidence.get("accepted") is True,
          "agent may run it (%s)" % result.status)
    bound = evidence.get("deviation_bound_mm") or 0.0
    sampled = evidence.get("sampled_max_deviation_mm") or 0.0
    check(0 < sampled <= bound <= 1.0, "sampled %.6g <= bound %.6g <= 1" % (sampled, bound))
    check(bound <= 0.5 + 1e-6, "bound no worse than the pole move (%.6g)" % bound)

    print("4. no max_deviation: commits with the bound reported")
    result = run(facade, graph, "bump-nolimit", replacement=small.Name, name="ReplaceNoLimit", **common)
    check(result.succeeded and any("certified upper bound" in w for w in result.warnings),
          "warning reports the bound")

    print("5. replacement with a hole: outside the certified classes")
    head, names = graph.head, sorted(o.Name for o in doc.Objects)
    result = run(facade, graph, "holed", replacement=holed.Name, **common)
    refused_cleanly(doc, graph, result, head, names, "holed")

    print("6. analytic target: routed to ANALYTIC")
    plain = doc.addObject("Part::Feature", "PlainBox")
    plain.Shape = Part.makeBox(10, 20, 30)
    doc.recompute()
    head, names = graph.head, sorted(o.Name for o in doc.Objects)
    result = run(facade, graph, "analytic", base=plain.Name, face=6, replacement=copy.Name,
                 replacement_face=1)
    refused_cleanly(doc, graph, result, head, names, "analytic")
    check("DIRECT.REPLACE_FACE.ANALYTIC" in result.message, "refusal points to ANALYTIC")

    print("7. save, reopen, recompute: the bound is re-derived")
    path = os.path.join(tempfile.mkdtemp(), "rg7_nurbs.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    node = doc.getObject("ReplaceBump")
    before = float(node.DeviationBound.Value)
    node.touch()
    doc.recompute()
    check(node.isValid() and abs(float(node.DeviationBound.Value) - before) < 1e-9,
          "re-derived bound matches (%.6g)" % float(node.DeviationBound.Value))
    check(node.Shape.isValid() and node.Shape.Solids, "replaced body is a valid solid")

    print("8. upstream change past MaxDeviation fails the recompute")
    doc.getObject("Bump05").Shape = bumped(top, 3.0)
    doc.recompute()
    check(not node.isValid(), "node invalid after its bound exceeds MaxDeviation")
    FoamApp.closeDocument(doc.Name)

    print("RG7 NURBS CHECK: %s" % ("FAILED" if failures else "PASSED (ADR-RG7-001 certified classes)"))
    return 1 if failures else 0


# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
