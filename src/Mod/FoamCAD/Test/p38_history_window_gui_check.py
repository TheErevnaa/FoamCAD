# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-8, F-3-11 in the window: Roll Back to Here and Roll Forward leave only the finished body in view and in
the file, and the Loft panel does not make a closed loft of two sections."""
import math
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

WANT = 48000 - (25 - math.pi * 25 / 4) * 20 - 160


def edge(obj, mid):
    import FoamApp
    return next(i for i, e in enumerate(obj.Shape.Edges, 1) if (e.CenterOfMass - FoamApp.Vector(*mid)).Length < 1e-5)


def seen(doc):
    return sorted(o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature") and not o.Shape.isNull() and o.Shape.Volume > 0
                  and o.ViewObject.isVisible())


def solids(doc):
    return {o.Name: round(o.Shape.Volume, 1) for o in doc.Objects
            if o.isDerivedFrom("Part::Feature") and not o.Shape.isNull() and o.Shape.Solids}


def stl(live):
    import Mesh
    path = os.path.join(tempfile.mkdtemp(), "part.stl")
    live.ex("DOC.EXPORT.STL", path=path)
    mesh = Mesh.Mesh(path)
    return round(mesh.Volume, 1), mesh.countComponents()


def older(doc, path):
    """The document as an older version left it, opened from a file."""
    import FoamApp
    doc.Block.Visibility = True
    doc.saveCopy(path)
    doc.Block.Visibility = False
    FoamApp.openDocument(path)
    return doc.Name


def opened(_doc):
    import FoamApp
    return seen(next(d for d in FoamApp.listDocuments().values() if d.FileName.endswith("older.FCStd")))


def notice():
    import FoamGui
    from PySide import QtWidgets
    return next((b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QMessageBox, "FoamCADLeftShown") if b.isVisible()), None)


def box(_doc):
    return notice().text() if notice() else ""


def press_hide(_doc):
    from PySide import QtWidgets
    found = notice()
    next(b for b in found.buttons() if found.buttonRole(b) == QtWidgets.QMessageBox.AcceptRole).click()


def back(name):
    import FoamApp
    FoamApp.closeDocument(next(d.Name for d in FoamApp.listDocuments().values() if d.FileName.endswith("older.FCStd")))
    FoamApp.setActiveDocument(name)


def circles(doc):
    import FoamApp
    import Part
    for name in [o.Name for o in doc.Objects]:
        if doc.getObject(name) is not None:
            doc.removeObject(name)
    for name, radius, z in (("Low", 3, 0), ("High", 5, 30)):
        doc.addObject("Part::Feature", name).Shape = Part.Wire([Part.makeCircle(radius, FoamApp.Vector(0, 0, z))])
    doc.recompute()


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(60), width=mm(40), height=mm(20))
    live.ex("CAD.FILLET", base="Block", edges=[live.gui(lambda d: edge(d.Block, (60, 40, 10)))], radius=mm(5))
    live.ex("CAD.CHAMFER", base="Fillet", edges=[live.gui(lambda d: edge(d.Fillet, (0, 0, 10)))], distance=mm(4))
    live.ex("CAD.COMPONENT.CREATE", objects=["Chamfer"], label="Comp")
    good = lambda v: abs(v[0] - WANT) < 1 and v[1] == 1  # noqa: E731
    volume = stl(live)
    lane.check(live.gui(seen) == ["Chamfer"] and good(volume), "control: one body in view and in the STL",
               "%s %s" % (live.gui(seen), volume))
    live.select("Block")
    live.open_tool("FoamCAD_RollbackTo")
    time.sleep(1)
    lane.check(live.gui(seen) == ["Block"], "control: Roll Back to Here shows the Block", live.gui(seen))
    live.open_tool("FoamCAD_RollForward")
    time.sleep(1)
    volume = stl(live)
    lane.check(live.gui(seen) == ["Chamfer"], "after Roll Forward only the finished body is in view", live.gui(seen))
    lane.check(good(volume), "after Roll Forward the STL holds one body of %.1f mm3" % WANT, volume)

    path = os.path.join(tempfile.mkdtemp(), "older.FCStd")
    before = live.gui(lambda d: older(d, path))
    end = time.monotonic() + 20
    while not live.gui(box) and time.monotonic() < end:
        time.sleep(0.5)
    lane.check(live.gui(box) and "Block" in live.gui(box), "an older file with the Block left visible: a notice names it", live.gui(box))
    lane.check(live.gui(opened) == ["Block", "Chamfer"], "nothing is hidden before the answer", live.gui(opened))
    live.gui(press_hide)
    end = time.monotonic() + 20
    while live.gui(opened) != ["Chamfer"] and time.monotonic() < end:
        time.sleep(0.5)
    lane.check(live.gui(opened) == ["Chamfer"], "Hide in the notice hides the Block", live.gui(opened))
    live.gui(lambda d: back(before))

    live.esc_to_idle()
    want = math.pi * 30 / 3 * (9 + 15 + 25)
    for closed in (False, True):
        live.gui(circles)
        live.select("Low", "High")
        steps = live.undo()
        live.open_tool("FoamCAD_Loft", wait_ms=2500)
        if closed:
            widget, field = live.scroll_to("closed", None)
            live.ptr(action="click", widget=widget, point=live.inside(field, live.geometry(widget).get("width") or 270),
                     wait_ms=1500)
            lane.check((live.field("closed") or {}).get("value") is True, "control: Closed is ticked", live.field("closed"))
        live.commit("Done", wait_ms=4000)
        end = time.monotonic() + (6 if closed else 20)
        while live.undo() == steps and time.monotonic() < end:
            time.sleep(0.5)
        made = live.gui(solids)
        if closed:
            lane.check(live.undo() == steps and not made, "Loft panel, two sections, Closed: refused, nothing made", made)
        else:
            lane.check(live.undo() == steps + 1 and any(abs(v - want) < 1 for v in made.values()),
                       "control: the open loft holds %.1f mm3" % want, made)
        live.esc_to_idle()


L.run(scenario, "p38_history_window_gui_check")
