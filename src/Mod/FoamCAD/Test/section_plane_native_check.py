# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A (finding A2-25): DIRECT.SECTION_EDIT through any plane, through the facade.

Run under FoamCADCmd. Checks: an oblique cut of a box keeps each side as asked and the two sides sum to the box;
an axis-aligned point + normal gives the axis + offset result (volume 1e-9 relative, same faces), also for a
negative normal; the node keeps the plane through a recompute; giving both forms is refused; one undo step.
"""
import sys
from pathlib import Path
from uuid import uuid4

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402

failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def close(a, b, rel=1e-9):
    return abs(a - b) <= rel * max(abs(a), abs(b), 1.0)


def mm(*values):
    return [Quantity(v, "mm") for v in values]


doc = FoamApp.newDocument("SectionPlane")
doc.UndoMode = 1
facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv(), document=doc)
register_all(facade)
register_direct(facade)
base = doc.addObject("Part::Feature", "Box")
base.Shape = Part.makeBox(100, 60, 40)
BOX = 100 * 60 * 40
doc.recompute()


def run(label, expect=True, text=None, **params):
    names = {o.Name for o in doc.Objects}
    undo = doc.UndoCount
    result = facade.execute(Command(command_id="DIRECT.SECTION_EDIT", actor=Actor.USER, source=Source.GUI,
                                    expected_revision=facade.head, idempotency_key=uuid4().hex,
                                    params={"base": "Box", **params}))
    status, message = result.status.value, result.message or ""
    added = [o for o in doc.Objects if o.Name not in names]
    print("  %s: %s; %s" % (label, status, message[:300]), flush=True)
    if not expect:
        check(label + " is refused", status not in ("COMMITTED", "REQUIRES_REVIEW") and not added, status)
        if text:
            check(label + " refusal text", text in message, repr(message[:200]))
        return None
    check(label + " commits (advisory op: REQUIRES_REVIEW)", status in ("COMMITTED", "REQUIRES_REVIEW") and len(added) == 1, status)
    check(label + " is one undo step", doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
    return added[0] if added else None


# Oblique: the plane through (50, 30, 20) with normal (1, 1, 1) halves the box by symmetry.
plus = run("oblique keep +", point=mm(50, 30, 20), normal=[1, 1, 1], keep_positive=True)
minus = run("oblique keep -", point=mm(50, 30, 20), normal=[1, 1, 1], keep_positive=False)
if plus is not None and minus is not None:
    vp, vm = abs(plus.Shape.Volume), abs(minus.Shape.Volume)
    check("oblique: the sides sum to the box", close(vp + vm, BOX), "%.9f + %.9f = %.9f" % (vp, vm, vp + vm))
    check("oblique: symmetric halves", close(vp, BOX / 2, 1e-9), "%.9f" % vp)
    check("oblique: + side is where the normal points", plus.Shape.BoundBox.XMax > 99.9 and minus.Shape.BoundBox.XMin < 0.1)
# An off-centre oblique plane: the two sides still sum to the box.
a = run("oblique off-centre +", point=mm(20, 10, 5), normal=[1, 2, 0.5], keep_positive=True)
b = run("oblique off-centre -", point=mm(20, 10, 5), normal=[1, 2, 0.5], keep_positive=False)
if a is not None and b is not None:
    check("off-centre: the sides sum to the box", close(abs(a.Shape.Volume) + abs(b.Shape.Volume), BOX),
          "%.9f" % (abs(a.Shape.Volume) + abs(b.Shape.Volume)))
    # recompute/replay: the node keeps the plane
    before = abs(a.Shape.Volume)
    a.touch()
    doc.recompute()
    check("recompute keeps the plane", close(abs(a.Shape.Volume), before), "%.9f" % abs(a.Shape.Volume))
    check("the node stores the unit normal", abs(a.Normal.Length - 1.0) < 1e-12, str(a.Normal))

# Parity: axis + offset vs the same plane as point + normal (+Z and -Z).
for keep in (True, False):
    ref = run("axis Z=15 keep %s" % keep, axis="Z", offset=Quantity(15, "mm"), keep_positive=keep)
    same = run("point+normal +Z keep %s" % keep, point=mm(3, 7, 15), normal=[0, 0, 2], keep_positive=keep)
    flip = run("point+normal -Z keep %s" % (not keep), point=mm(3, 7, 15), normal=[0, 0, -1],
               keep_positive=not keep)
    for label, got in (("+Z", same), ("-Z", flip)):
        if ref is not None and got is not None:
            check("parity %s keep %s: volume 1e-9" % (label, keep), close(abs(got.Shape.Volume), abs(ref.Shape.Volume)),
                  "%.9f vs %.9f" % (abs(got.Shape.Volume), abs(ref.Shape.Volume)))
            check("parity %s keep %s: faces" % (label, keep), len(got.Shape.Faces) == len(ref.Shape.Faces),
                  "%d vs %d" % (len(got.Shape.Faces), len(ref.Shape.Faces)))
            check("parity %s keep %s: same box" % (label, keep),
                  got.Shape.BoundBox.isInside(ref.Shape.BoundBox.Center) and close(got.Shape.BoundBox.ZMax, ref.Shape.BoundBox.ZMax)
                  and close(got.Shape.BoundBox.ZMin, ref.Shape.BoundBox.ZMin))

# Refusals.
run("both forms", expect=False, text="give the plane either as axis + offset or as point + normal, not both",
    point=mm(50, 30, 20), normal=[1, 1, 1], offset=Quantity(5, "mm"))
run("oblique plane outside the box", expect=False, text="does not cut the body",
    point=mm(500, 500, 500), normal=[1, 1, 1])

FoamApp.closeDocument(doc.Name)
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
