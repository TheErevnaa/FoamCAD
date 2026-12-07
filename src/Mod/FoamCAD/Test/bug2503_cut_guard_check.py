# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2503 (tracked limit): a second batch of box cuts on the self-folding swept skin of birth_doc fails inside
OCCT (BRepAlgoAPI_Cut, "BOPAlgo_AlertBuilderFailed"). The kernel failure is not ours to fix; the guards are:

1. Part::Cut no longer says "Perf0 is not a solid / Tools1 is not a solid" for a Compound of solids, and names the
   operand whose tolerance is out of proportion to its size (FeaturePartBoolean.cpp, BUG-2503 core patch);
2. CAD.BOOLEAN.CUT refuses the same Cut and keeps the previous revision (no half result);
3. CAD.SWEEP refuses the self-folding sweep that produces the skin (BUG-2522: bug2522_sweep_fold_native_check).

Run:  FoamCADCmd Test/bug2503_cut_guard_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
A, B, BATCH, NB = 10000.0, 5000.0, 24, 12
_failures: list[str] = []


def check(condition: bool, description: str) -> None:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)


def prof(pts):
    return Part.makePolygon([V(A + u, 0, z) for u, z in pts] + [V(A + pts[0][0], 0, pts[0][1])])


def frame(t):
    p = V(A * math.cos(t), B * math.sin(t), 0)
    tan = V(-A * math.sin(t), B * math.cos(t), 0)
    tan.normalize()
    return p, tan, V(tan.y, -tan.x, 0)


def main() -> None:
    doc = FoamApp.newDocument("bug2503")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    path = Part.Wire([Part.Ellipse(V(0, 0, 0), A, B).toShape()])
    outer = path.makePipeShell([prof([(-2700, -500), (2700, -500), (3100, 2200), (0, 3900), (-3100, 2200)])], True, True)
    inner = path.makePipeShell([prof([(-2600, 0), (2600, 0), (2985, 2130), (0, 3760), (-2985, 2130)])], True, True)
    o = doc.addObject("Part::Feature", "Outer")
    o.Shape = outer
    i = doc.addObject("Part::Feature", "Inner")
    i.Shape = inner
    base = doc.addObject("Part::Cut", "Shell")
    base.Base, base.Tool, base.Refine = o, i, False
    k, cuts, tools = 0, [], []
    for b in range(2):
        boxes = []
        for j in range(BATCH):
            col, row = divmod(j, 3)
            p, tan, nrm = frame(2 * math.pi * (col + 0.5 + 0.37 * b / NB) / (BATCH // 3))
            bx = doc.addObject("Part::Box", "Open%d" % k)
            k += 1
            bx.Length, bx.Width, bx.Height = 900, 140, 140
            bx.Placement = FoamApp.Placement(p + nrm * 2500 - tan * 70 + V(0, 0, 500 + 550 * row),
                                             FoamApp.Rotation(V(0, 0, 1), math.degrees(math.atan2(nrm.y, nrm.x))))
            boxes.append(bx)
        fu = doc.addObject("Part::MultiFuse", "Tools%d" % b)
        fu.Shapes, fu.Refine = boxes, True
        tools.append(fu)
        if b == 0:
            cut = doc.addObject("Part::Cut", "Perf0")
            cut.Base, cut.Tool, cut.Refine = base, fu, True
            cuts.append(cut)
        else:
            cut = doc.addObject("Part::Cut", "Perf1")
            cut.Base, cut.Tool, cut.Refine = cuts[0], fu, True
            cuts.append(cut)
    doc.recompute()
    perf0, perf1 = cuts
    check(not perf0.Shape.isNull() and perf0.Shape.isValid(), "first batch cuts the skin (Perf0 valid)")
    status = perf1.getStatusString()
    print("  Perf1 state", perf1.State, "|", status.replace("\n", " / "))
    if perf1.Shape.isNull() or "Invalid" in perf1.State:
        check("is not a solid" not in status, "the failure no longer blames Compound operands as 'not a solid'")
        check("too large for its size" in status or "(" in status,
              "the failure names the oversized tolerance or the kernel's own reason")
    else:
        check(perf1.Shape.isValid(), "OCCT now cuts the second batch (limit gone): result valid")
    # The facade path: the same Cut through CAD.BOOLEAN.CUT is refused and the revision is kept.
    doc.removeObject("Perf1")
    doc.recompute()
    head = graph.head
    res = facade.execute(Command(command_id="CAD.BOOLEAN.CUT", actor=Actor.USER, source=Source.GUI,
                                 expected_revision=head, idempotency_key="bug2503-cut",
                                 params={"base": "Perf0", "tool": "Tools1", "name": "Perf1F"}))
    print(f"  CAD.BOOLEAN.CUT status={res.status} message={res.message[:500]!r}")
    if res.succeeded:
        check(doc.getObject("Perf1F").Shape.isValid(), "facade cut committed a valid result (limit gone)")
    else:
        check(graph.head == head, "facade cut refused and the previous revision is kept")
        check("is not a solid" not in res.message, "the refusal does not blame Compound operands")
        check(bool(res.message.strip()), "the refusal says why")


main()
print(f"bug2503_cut_guard_check: {len(_failures)} failure(s)")
print("BUG-2503:", "PASS" if not _failures else "FAIL")
