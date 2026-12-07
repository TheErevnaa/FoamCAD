# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-K, BUG-3062 (Low): an MCP import into a document that already shows a model is framed (live).

Baseline fault (P24-W1J-002): ``session_execute DOC.IMPORT.*`` into a document with content keeps the old camera,
because that path goes through neither ``open_router`` nor the first-feature observer; GUI File > Import frames
(BUG-2760). Acceptance: the same as ``bug2760_import_framing_p24_gui_check``, V1's 125-point grid (5x5x5 points of
the visible bounding box projected inside the viewport) after each import.

The attached live document shows a 10 mm box at the origin, fitted. For each case the earlier imports are hidden,
the view is fitted to the box again, and the file is imported over MCP (``session_execute``). Then the grid of
everything visible (the box and the new import) is measured.
Run: python <gui_slot.py> <token> --runtime e --script Test/bug3062_mcp_import_framing_p24_gui_check.py ...
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

CASES = (("DOC.IMPORT.STEP", "offset10km.step"), ("DOC.IMPORT.IGES", "offset10km.iges"),
         ("DOC.IMPORT.BREP", "offset10km.brep"), ("DOC.IMPORT.STL", "offset10km.stl"),
         ("DOC.IMPORT.OBJ", "offset10km.obj"), ("DOC.IMPORT.BREP", "rod5m.brep"),
         ("DOC.IMPORT.STEP", "big100m.step"))


def write_models(folder):
    def make(_doc):
        import FoamApp
        import Mesh
        import Part
        V = FoamApp.Vector
        tmp = FoamApp.newDocument("P24Models3062")
        box = tmp.addObject("Part::Feature", "OffsetBox")
        box.Shape = Part.makeBox(40, 20, 10, V(10000, -5000, 0))
        rod = tmp.addObject("Part::Feature", "Rod")
        rod.Shape = Part.makeCylinder(5, 5000, V(0, 0, 0), V(1, 0, 0))
        big = tmp.addObject("Part::Feature", "Big")
        big.Shape = Part.makeBox(100000, 60000, 3000)
        tmp.recompute()
        paths = {}
        for ext in ("step", "iges"):
            paths["offset10km." + ext] = str(folder / ("offset10km." + ext))
            Part.export([box], paths["offset10km." + ext])
        paths["offset10km.brep"] = str(folder / "offset10km.brep")
        box.Shape.exportBrep(paths["offset10km.brep"])
        for ext in ("stl", "obj"):
            paths["offset10km." + ext] = str(folder / ("offset10km." + ext))
            Mesh.export([box], paths["offset10km." + ext])
        paths["rod5m.brep"] = str(folder / "rod5m.brep")
        rod.Shape.exportBrep(paths["rod5m.brep"])
        paths["big100m.step"] = str(folder / "big100m.step")
        Part.export([big], paths["big100m.step"])
        FoamApp.closeDocument(tmp.Name)
        return paths
    return make


def reset(keep):
    """Hide everything but *keep*, fit the view to it; the number of objects before the import."""
    def go(doc):
        import FoamGui
        for obj in doc.Objects:
            vo = getattr(obj, "ViewObject", None)
            if vo is not None:
                vo.Visibility = obj.Name == keep
        FoamGui.getDocument(doc.Name).activeView().fitAll()
        return len(doc.Objects)
    return go


def grid(n0):
    def measure(doc):
        import FoamApp
        import FoamGui
        if len(doc.Objects) <= n0:
            return None
        view = FoamGui.getDocument(doc.Name).activeView()
        bb = None
        for o in doc.Objects:
            vo = getattr(o, "ViewObject", None)
            shape = getattr(o, "Shape", None)
            mesh = getattr(o, "Mesh", None)
            b = shape.BoundBox if shape is not None and not shape.isNull() else (mesh.BoundBox if mesh is not None
                                                                                  else None)
            if vo is None or not vo.Visibility or b is None or not b.isValid():
                continue
            if bb is None:
                bb = FoamApp.BoundBox(b)
            else:
                bb.add(b)
        if bb is None:
            return None
        w, h = view.getSize()
        inside = 0
        for i in range(5):
            for j in range(5):
                for k in range(5):
                    p = FoamApp.Vector(bb.XMin + bb.XLength * i / 4, bb.YMin + bb.YLength * j / 4,
                                       bb.ZMin + bb.ZLength * k / 4)
                    x, y = view.getPointOnViewport(p)
                    inside += 0 <= x <= w and 0 <= y <= h
        cam = view.getCameraNode()
        height = cam.height.getValue() if hasattr(cam, "height") else None
        return inside, [round(v, 1) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)], height
    return measure


def frames(doc):
    """The last framing entries of the native-call guard for *doc* (diagnostic)."""
    from Gui import native_calls
    return [{k: v for k, v in e.items() if k in ("op", "phase", "unframed", "shown")}
            for e in native_calls.GUARD.recent(32) if e.get("doc") == doc.Name and e.get("op") in ("frame", "fit_all")][-3:]


def scenario(live, lane):
    folder = live.folder / "models"
    folder.mkdir(exist_ok=True)
    paths = live.gui(write_models(folder))
    near = live.feature("Near", lambda Part, V: Part.makeBox(10, 10, 10))
    for op, key in CASES:
        label = "%s %s into a document showing a box" % (op, key)
        n0 = live.gui(reset(near))
        before = live.gui(grid(n0 - 1))
        lane.note("%s: before the import %s" % (label, before))
        ok, reply = live.ex(op, path=paths[key])
        if not lane.check(ok, "%s: session_execute commits" % label, reply):
            continue
        got, end = None, time.monotonic() + 90
        while got is None and time.monotonic() < end:
            time.sleep(1.0)
            got = live.gui(grid(n0))
        if got is not None:
            time.sleep(2.0)  # let a fit that follows the import land, then measure again
            got = live.gui(grid(n0))
        live.shot("mcp-import-" + key.replace(".", "_"))
        lane.note("%s: framing log %s" % (label, live.gui(frames)))
        if lane.check(got is not None, "%s: the import adds a visible model" % label):
            inside, bbox, height = got
            lane.check(inside == 125, "%s: the model is fully in view (125/125 grid points)" % label,
                       "%d/125 inside; bbox %s; camera height %s" % (inside, bbox, height))


L.run(scenario, "bug3062_mcp_import_framing_p24_gui_check", timeout=900)
