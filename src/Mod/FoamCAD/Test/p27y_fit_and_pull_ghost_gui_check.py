# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane Y live check: BUG-3552 (fit-all with an origin, a datum and a hidden body) and BUG-4075 (the Pull
preview's added slab drawn on K02_cyl, not at the origin).

BUG-3552: a Body with a box and a datum plane plus a hidden box far away; view_set fit=all must succeed and frame
the 10 mm box (camera height or focal distance well under 200 mm), not the +-1e100 origin planes.
BUG-4075: on a cylinder placed as K02_cyl of the PLAN-026 bodies fixture (x = 100, radius 15, height 40), the exact
preview of a Pull of its top face by 7 mm must put its overlay on the cylinder (x 85..115, z 40..47), not at the origin.

Run: python Distribution/gui_evidence.py --script Test/p27y_fit_and_pull_ghost_gui_check.py
"""
import sys

import FoamApp
import FoamGui

results = []


def verdict(name, ok, detail):
    results.append(ok)
    print("[%s] %s: %s" % ("PASS" if ok else "FAIL", name, detail))  # the harness counts [PASS]/[FAIL]


# --- BUG-3552 -------------------------------------------------------------------------------------------------
try:
    doc = FoamApp.newDocument("P27Y3552")
    body = doc.addObject("PartDesign::Body", "Body")
    box = doc.addObject("PartDesign::AdditiveBox", "Box")
    body.addObject(box)
    plane = doc.addObject("PartDesign::Plane", "DatumPlane")
    body.addObject(plane)
    far = doc.addObject("Part::Box", "HiddenBox")
    far.Placement.Base = FoamApp.Vector(5000, 0, 0)
    doc.recompute()
    far.ViewObject.Visibility = False
    FoamGui.updateGui()
    from Gui import view_tools
    from Gui.agent_session import _visible_fit_names

    names = _visible_fit_names(doc)
    view_tools.apply(doc, "view_set", {"camera": "iso", "fit": "all"})
    FoamGui.updateGui()
    view = FoamGui.getDocument(doc.Name).ActiveView
    node = view.getCameraNode()
    size = node.height.getValue() if view.getCameraType() == "Orthographic" else node.focalDistance.getValue()
    verdict("BUG-3552 fit=all frames the shown box", size < 200.0 and "DatumPlane" not in (names or [])
            and "HiddenBox" not in (names or []), "fit names %s, camera size %.1f mm" % (names, size))
    FoamApp.closeDocument(doc.Name)
except Exception as exc:  # noqa: BLE001 - a failure is the verdict
    verdict("BUG-3552 fit=all frames the shown box", False, "raised %r" % (exc,))

# --- BUG-4075 -------------------------------------------------------------------------------------------------
try:
    doc = FoamApp.newDocument("P27Y4075")
    cyl = doc.addObject("Part::Cylinder", "K02_cyl")
    cyl.Radius, cyl.Height = 15, 40
    cyl.Placement.Base.x = 100
    doc.recompute()
    top = next(i for i, face in enumerate(cyl.Shape.Faces, 1) if face.BoundBox.ZMin > 39)
    FoamGui.updateGui()
    from pivy import coin
    from foamcad.facade import Actor, Command, Quantity, Source
    from foamcad.facade.preview import geometry_preview
    from Gui import preview
    from Gui.commands import session

    facade = session(doc)
    command = Command("DIRECT.PULL.PLANAR", Actor.USER, Source.GUI, facade.head, "p27y-4075",
                      dict(base=cyl.Name, faces=[top], distance=Quantity(7, "mm"), result_policy="modify"))
    result = geometry_preview(facade, command)
    preview.display(doc, result)
    FoamGui.updateGui()
    overlay = preview._OVERLAY[0][1] if preview._OVERLAY[0] else None
    action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
    action.apply(overlay)
    low, high = action.getBoundingBox().getMin().getValue(), action.getBoundingBox().getMax().getValue()
    ok = 84.0 < low[0] and high[0] < 116.0 and 39.0 < low[2] and high[2] < 48.0
    verdict("BUG-4075 Pull preview drawn on K02_cyl", ok, "overlay box min %s max %s" % (
        tuple(round(v, 1) for v in low), tuple(round(v, 1) for v in high)))
    preview.clear()
    FoamApp.closeDocument(doc.Name)
except Exception as exc:  # noqa: BLE001
    verdict("BUG-4075 Pull preview drawn on K02_cyl", False, "raised %r" % (exc,))

sys.exit(0 if all(results) else 1)
