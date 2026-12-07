# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ, BUG-3200: sheet positions of a cropped view's model points include the crop window's offset.

A view shown through a crop window (DRAWING.VIEW.CROP, a DrawViewClip) is drawn at the window's X/Y plus its own
X/Y (crop_view sets the view to 0, 0). Before the fix, to_page read only view.X/Y, so on a cropped view a surface
finish symbol, a callout's reported tip and a dimension placed at a sheet x/y all landed off by the window offset.

Expected numbers come from the same edge drawn by the same view before it was cropped: cropping moves the drawn
view from (100, 100) to the window centre (250, 150), so every sheet point moves by (150, 50).

Run: FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

sys.modules["__main__"].App = FoamApp

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(v, "mm")  # noqa: E731
SHIFT = (150.0, 50.0)
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def artifact(result, kind):
    return next((item.payload for item in result.artifacts if item.kind == kind), {})


def ok(label, result):
    check(label, result.succeeded, (result.message or "")[:300])
    return result


def near(a, b, tol=1e-3):
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def session():
    doc = FoamApp.newDocument("Crop%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(100, 50, 20).cut(Part.makeCylinder(5, 20, FoamApp.Vector(50, 25, 0)))
    doc.recompute()
    rim = next("Plate.Edge%d" % i for i, e in enumerate(plate.Shape.Edges, 1)
               if type(e.Curve).__name__ == "Circle" and abs(e.Curve.Center.z - 20) < 1e-6)
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")),
                     "drawing_sheet")["sheet"]
    ok("top view at (100, 100)", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Plate", direction="top",
                                     name="Top", scale=1.0, x=MM(100), y=MM(100)))
    return doc, facade, rim


def sample(facade, doc, rim, tag):
    """(finish symbol anchor, callout tip, dimension label) on sheet mm for view Top."""
    fin = ok("%s: surface finish on the rim" % tag, run(facade, "DRAWING.ANNOTATE", kind="surface_finish", view="Top",
                                                         edge=rim, text="Ra 1.6", name="Fin" + tag))
    sym = doc.getObject("Fin" + tag)
    anchor = (sym.X.Value if hasattr(sym.X, "Value") else float(sym.X)) - 0.0, \
             (sym.Y.Value if hasattr(sym.Y, "Value") else float(sym.Y)) - 9.0
    call = artifact(ok("%s: hole callout on the rim" % tag, run(facade, "DRAWING.DIMENSION.CALLOUT", view="Top",
                                                               edge=rim, kind="hole", name="Call" + tag)),
                    "drawing_callout")
    return fin, anchor, tuple(call.get("tip_mm") or (None, None))


doc, facade, rim = session()
_f, anchor0, tip0 = sample(facade, doc, rim, "A")
print("    uncropped: finish anchor %s, callout tip %s" % (anchor0, tip0), flush=True)
ok("crop Top through a window centred at (250, 150)",
   run(facade, "DRAWING.VIEW.CROP", views=["Top"], width=MM(120), height=MM(80), x=MM(250), y=MM(150), name="Win"))
_f, anchor1, tip1 = sample(facade, doc, rim, "B")
want_anchor = (anchor0[0] + SHIFT[0], anchor0[1] + SHIFT[1])
want_tip = (tip0[0] + SHIFT[0], tip0[1] + SHIFT[1])
check("cropped: the surface finish symbol sits on the rim as drawn through the window", near(anchor1, want_anchor),
      "anchor %s, want %s" % (anchor1, want_anchor))
check("cropped: the callout reports the rim's sheet position through the window", near(tip1, want_tip),
      "tip %s, want %s" % (tip1, want_tip))
leader = doc.getObject("CallBLeader")
leader0 = doc.getObject("CallALeader")
check("cropped: the callout leader attaches at the same view-local point as before the crop",
      leader is not None and near((leader.X.Value, leader.Y.Value), (leader0.X.Value, leader0.Y.Value)),
      "%s vs %s" % ((leader.X.Value, leader.Y.Value) if leader else None, (leader0.X.Value, leader0.Y.Value)))
refresh = ok("refresh after the crop", run(facade, "DRAWING.REFRESH", sheet="Sheet"))
after = doc.getObject("CallBLeader")
check("refresh leaves the cropped callout's leader where it is",
      near((after.X.Value, after.Y.Value), (leader0.X.Value, leader0.Y.Value)), "%s" % ((after.X.Value, after.Y.Value),))
sym = doc.getObject("FinB")
check("refresh leaves the cropped surface finish where it is",
      near((sym.X.Value, sym.Y.Value - 9.0), want_anchor), "%s" % ((sym.X.Value, sym.Y.Value),))
edge = next("Plate.Edge%d" % i for i, e in enumerate(doc.getObject("Plate").Shape.Edges, 1)
            if type(e.Curve).__name__ == "Line" and abs(e.Length - 100) < 1e-6)
ok("dimension placed at sheet (260, 200) on the cropped view",
   run(facade, "DRAWING.DIMENSION", view="Top", edge=edge, name="DimB", x=MM(260), y=MM(200)))
dim = doc.getObject("DimB")
win = doc.getObject("Win")
page_xy = (win.X.Value + doc.getObject("Top").X.Value + dim.X.Value,
           win.Y.Value + doc.getObject("Top").Y.Value + dim.Y.Value)
check("cropped: the dimension text lands at the sheet point given", near(page_xy, (260.0, 200.0)), "%s" % (page_xy,))

print("bug3200_crop_to_page_p24_check: %d passed, %d failed" % (passed, failed), flush=True)
FoamApp.closeDocument(doc.Name)
if failed:
    raise RuntimeError("bug3200_crop_to_page_p24_check: %d failed" % failed)
