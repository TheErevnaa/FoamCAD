"""W7-X23 BUG-3024: the inputs a boolean consumed are hidden by the facade itself, so a headless (MCP) run and the
GUI agree on which objects show after Fill Holes. The GUI hid Box through PartGui's ViewProviderBoolean; a
headless CAD.HOLE left it visible, so the fill_holes_imm bundles differed (Box visible over MCP, hidden in the GUI).

Two fixtures, both through the facade: Box minus Cylinder by DIRECT.COMBINE.SUBTRACT (the
Combine tool's Subtract), and Box with a CAD.HOLE; then
DIRECT.FILL.HOLE on the result. Checked: the consumed inputs are hidden (App Visibility), the fill result shows.

Run: FoamCADCmd on this file (it runs at import), or python Distribution/run_checks.py --filter w7x23_fill_visibility.
"""
from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
failures = []


def check(label, condition, detail=""):
    if not condition:
        failures.append(label)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail else ""),
          flush=True)


def facade_for(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    register_direct(facade)
    return doc, facade


def run(facade, operation, **params):
    result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    check("%s committed" % operation, result.status.name == "COMMITTED", getattr(result, "message", ""))
    return result


def _body_hidden(o):
    """BUG-3680/3919: a face edit on a Body's tip is made on the Body and hides the Body; nothing in a hidden Body
    is drawn, whatever its features' own Visibility."""
    body = o.getParentGeoFeatureGroup() if hasattr(o, "getParentGeoFeatureGroup") else None
    return getattr(body, "TypeId", "") == "PartDesign::Body" and not body.Visibility


def shown(doc):
    """App Visibility of the solids (datums, origin features and the Body container left out; a feature of a
    hidden Body is not shown)."""
    return {o.Name: bool(o.Visibility) and not _body_hidden(o) for o in doc.Objects
            if hasattr(o, "Shape") and not o.TypeId.startswith("App::") and o.TypeId != "PartDesign::Body"}


def combine_fixture():
    doc, f = facade_for("W7X23FillCombine")
    run(f, "CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=MM(20), width=MM(20), height=MM(20))
    run(f, "CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=MM(3), height=MM(20),
        position=[MM(10), MM(10), MM(0)])
    run(f, "DIRECT.COMBINE.SUBTRACT", base="Box", tool="Cyl", name="Cut")
    run(f, "DIRECT.FILL.HOLE", base="Cut")
    vis = shown(doc)
    check("COMBINE fixture: Box and Cyl hidden, the fill shows", not vis["Box"] and not vis["Cyl"]
          and not vis["Cut"] and [n for n, v in vis.items() if v] == ["FillHole"], vis)
    FoamApp.closeDocument(doc.Name)


def hole_fixture():
    doc, f = facade_for("W7X23FillHole")
    run(f, "CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=MM(20), width=MM(20), height=MM(20))
    run(f, "CAD.HOLE", base="Box", face="Face6", diameter=MM(6), end_condition="through_all",
        position=[MM(10), MM(10), MM(20)], name="Hole")  # the L1 fill_hole fixture
    vis = shown(doc)
    check("BUG-3024: CAD.HOLE hides the drilled Box headless, as the GUI does", not vis.get("Box", True), vis)
    run(f, "DIRECT.FILL.HOLE", base="Hole")
    vis = shown(doc)
    check("BUG-3024: after Fill Holes only the fill shows", [n for n, v in vis.items() if v] == ["FillHole"], vis)
    FoamApp.closeDocument(doc.Name)


def axis_hole_fixture():
    """CAD.HOLE without a face: the Part::Cut route (scripted callers), which never hid its base headless."""
    doc, f = facade_for("W7X23FillAxisHole")
    run(f, "CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=MM(20), width=MM(20), height=MM(20))
    run(f, "CAD.HOLE", base="Box", diameter=MM(6), end_condition="through_all", axis="Z",
        position=[MM(10), MM(10), MM(20)], name="Hole")
    vis = shown(doc)
    check("BUG-3024: the Part::Cut hole hides the drilled Box headless, as the GUI does",
          not vis.get("Box", True) and not vis.get("HoleTool", True) and vis.get("Hole"), vis)
    run(f, "DIRECT.FILL.HOLE", base="Hole")
    vis = shown(doc)
    check("BUG-3024: after Fill Holes on the Part::Cut hole only the fill shows",
          [n for n, v in vis.items() if v] == ["FillHole"], vis)
    FoamApp.closeDocument(doc.Name)


for fixture in (combine_fixture, hole_fixture, axis_hole_fixture):
    try:
        fixture()
    except Exception as exc:  # noqa: BLE001
        check("%s ran" % fixture.__name__, False, repr(exc))

print("SUMMARY w7x23_fill_visibility_check: %s" % ("FAIL " + "; ".join(failures) if failures else "PASS"),
      flush=True)
