# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ (live): the Named Views dialog follows the store; older Meta views are carried over.

* BUG-3217: the non-modal Named Views dialog, left open, shows views saved, renamed or deleted elsewhere (view_named
  over MCP, Save View) without being reopened.
* BUG-3218: a file whose camera store was made before the Meta named views were carried over still lists those
  views in the dialog, and keeps listing them after a new view is saved (they are written into the store).
Run: python <gui_slot.py> <token> --runtime b --script Test/bug3217_named_views_refresh_gui_check.py --json <path>
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_FRONT = ("#Inventor V2.1 ascii\n\nOrthographicCamera {\n  viewportMapping ADJUST_CAMERA\n  position 0 -100 0\n"
          "  orientation 1 0 0 1.5707964\n  nearDistance 1\n  farDistance 200\n  aspectRatio 1\n"
          "  focalDistance 100\n  height 50\n\n}\n")


def views_dialog(_doc):
    from Gui import commands_views
    open_ = [d for d in commands_views._OPEN if d.isVisible()]
    if not open_:
        return None
    lst = open_[-1]._foamcad["list"]
    return [lst.item(i).text() for i in range(lst.count())]


def old_file(doc):
    """What a file from a BUG-3070 build holds: a store object with one camera, and Meta named views."""
    from foamcad.cad import camera_ops as ops
    doc.Meta = dict(doc.Meta, **{ops.VIEWS_KEY: json.dumps({"Legacy Front": {"camera": _FRONT}})})
    doc.openTransaction("fixture")
    obj = doc.addObject("App::FeaturePython", ops.STORE_OBJECT)
    obj.addProperty("App::PropertyString", ops.STORE_PROPERTY, "FoamCAD", "fixture")
    setattr(obj, ops.STORE_PROPERTY, json.dumps({"Old Cam": {"camera": {"eye": [0, -100, 0], "target": [0, 0, 0]}}}))
    doc.commitTransaction()
    return sorted(ops.load_store(doc))


def wait_names(live, want, seconds=5.0):
    end = time.time() + seconds
    names = None
    while time.time() < end:
        names = live.gui(views_dialog)
        if names is not None and want(names):
            return True, names
        time.sleep(0.25)
    return False, names


def scenario(live, lane):
    mm = live.mm
    ok, out = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="VBox", length=mm(20), width=mm(20), height=mm(20))
    lane.check(ok, "fixture: VBox", out)
    store = live.gui(old_file)
    lane.check(store == ["Legacy Front", "Old Cam"], "BUG-3218 an older file's Meta view is read beside its store",
               store)
    live.c.tool("view_set", camera="iso", fit="all")
    live.open_tool("FoamCAD_NamedViews", wait_ms=1500)
    names = live.gui(views_dialog)
    lane.check(names is not None and "Legacy Front" in names, "BUG-3218 the dialog lists the older Meta view", names)

    reply, err = live.c.tool("view_named", action="save", name="MCP Saved")
    got, names = wait_names(live, lambda n: "MCP Saved" in n)
    lane.check(not err and got, "BUG-3217 a view saved over MCP shows in the open dialog", (err, names))
    lane.check(bool(names) and "Legacy Front" in names and "Old Cam" in names,
               "BUG-3218 after the first save the older Meta view is still listed (carried into the store)", names)

    reply, err = live.c.tool("view_named", action="rename", name="MCP Saved", new_name="MCP Renamed")
    got, names = wait_names(live, lambda n: "MCP Renamed" in n and "MCP Saved" not in n)
    lane.check(not err and got, "BUG-3217 a rename over MCP shows in the open dialog", (err, reply, names))

    reply, err = live.c.tool("view_named", action="delete", name="Legacy Front")
    got, names = wait_names(live, lambda n: "Legacy Front" not in n)
    lane.check(not err and got, "BUG-3217/3218 deleting the carried-over view removes it from the open dialog "
               "(Meta is not read again)", (err, reply, names))

    undo0 = live.undo()
    live.open_tool("FoamCAD_SaveNamedView", wait_ms=1500)
    live.keys("ctrl+a", wait_ms=200)
    live.typ("GUI Saved", wait_ms=200)
    live.keys("Return", wait_ms=1500)
    got, names = wait_names(live, lambda n: "GUI Saved" in n)
    lane.check(got and live.undo() == undo0 + 1, "BUG-3217 Save View shows in the open dialog (one undo step)",
               (names, undo0, live.undo()))
    live.keys("ctrl+z", wait_ms=1200)
    got, names = wait_names(live, lambda n: "GUI Saved" not in n)
    lane.check(got, "BUG-3217 Ctrl+Z of Save View shows in the open dialog", names)


L.run(scenario, "bug3217_named_views_refresh_gui_check", timeout=600)
