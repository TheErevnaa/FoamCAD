# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ, BUG-3222 (was BUG-3179; Inexact Edges commit ~124 s): the result's validity is asked once, not four times.

W3/R2/inexact_prof.log (pavilion vents50): Part.Shape.isValid ran 4 times for 54 s in one PREP.FIX_INEXACT_EDGES
commit -- the handler's own gate on the result, then the same result again in the review (diagnose.analyze), in
_recompute's check of the new feature and in the record's `validation`. The handler's gate stays; the other
three read its answer (the TShape memo of direct.stack). Profiled here on a box whose edges and vertices carry a
0.5 mm tolerance (the fixture's own numbers); an invalid result is still refused (the gate is not dropped).

Run: FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import cProfile
import pstats
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def session():
    doc = FoamApp.newDocument("Inexact%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    shape = Part.makeBox(30, 20, 10)
    fixer = Part.ShapeFix.ShapeTolerance()
    fixer.setTolerance(shape, 0.5, 6)  # edges
    fixer.setTolerance(shape, 0.5, 7)  # vertices
    body = doc.addObject("Part::Feature", "Wide")
    body.Shape = shape
    doc.recompute()
    return doc, facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def isvalid_calls(stats):
    return sum(entry[1] for key, entry in stats.stats.items() if "isValid" in key[2] and "Part" in key[2])


doc, facade = session()
check("fixture: the box carries 0.5 mm tolerances", abs(doc.getObject("Wide").Shape.getTolerance(1) - 0.5) < 1e-9,
      str(doc.getObject("Wide").Shape.getTolerance(1)))
profile = cProfile.Profile()
profile.enable()
result = run(facade, "PREP.FIX_INEXACT_EDGES", target="Wide")
profile.disable()
stats = pstats.Stats(profile)
calls = isvalid_calls(stats)
check("PREP.FIX_INEXACT_EDGES commits on the wide box", result.succeeded, (result.message or "")[:300])
made = [o for o in doc.Objects if o.Name.startswith("ExactEdges")]
check("the result carries the geometry's tolerances", bool(made) and made[-1].Shape.getTolerance(1) < 0.01,
      str(made[-1].Shape.getTolerance(1)) if made else "no result")
check("BUG-3222: Part.Shape.isValid runs once in the commit (the handler's gate), not again per stage",
      calls == 1, "isValid calls: %d" % calls)
review = next((a.payload for a in result.artifacts if a.kind == "prep_review"), {})
record = next((a.payload for a in result.artifacts if a.kind == "operation_record"), {})
check("the review still reports the result valid", review.get("verdict") not in (None, "invalid"),
      str({k: review.get(k) for k in ("verdict", "committed")}))
print("bug3222_inexact_validity_once_p24_check: %d passed, %d failed" % (passed, failed), flush=True)
FoamApp.closeDocument(doc.Name)
if failed:
    raise RuntimeError("bug3222_inexact_validity_once_p24_check: %d failed" % failed)
