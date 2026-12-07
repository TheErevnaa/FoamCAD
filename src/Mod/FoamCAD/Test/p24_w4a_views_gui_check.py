# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-A (live): named views, projection, box zoom, capture, turntable and section planes, GUI vs MCP.

* BUG-2779 / BUG-2855 (T375, T376, T513): Save View from the ribbon stores the view in the document's one camera
  store through the facade (one undo step); view_named list / apply / save / rename / delete over MCP, the Named
  Views dialog (Restore, Rename, Delete), the Structure Views list and view_capture camera=<name> all see the
  same names; GUI and MCP give the same camera and the same undo steps.
* BUG-2780 (T381, T382): Perspective / Orthographic from the ribbon equal view_set projection.
* BUG-2857 / BUG-2962 (T386): Box Zoom dragged in the view equals view_set region from the same camera.
* BUG-2784 (T415): Capture Image (White, custom size) equals view_capture background=white; a side over
  4096 px is accepted over MCP as in the dialog (16..16384); an invalid size is refused with a reason.
* BUG-2859 (T416): Turntable dialog (frames, size, background, GIF / MP4) equals view_turntable.
* BUG-3207: the Section View dragger leaving the plane facing the other way keeps the cut side: the panel turns
  Flip on and the section read back (ui_state view.section) stays on the side the clip shows.
* BUG-3208 (T398): the Section Planes dialog (Std_ToggleClipPlane) X plane is read back over MCP (view.section.planes)
  and view_section at that plane gives the same image.
Run: python <gui_slot.py> <token> --runtime g --script Test/p24_w4a_views_gui_check.py --json <path>
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ROWS = {}
live_ref = [None]


# ---- reads on the GUI thread (never while a modal dialog is open: live.gui runs from the check's own loop)
def camera_now(_doc):
    import FoamGui
    view = FoamGui.ActiveDocument.ActiveView
    cam = view.getCameraNode()
    out = {"type": view.getCameraType(),
           "position": [round(v, 3) for v in cam.position.getValue().getValue()],
           "orientation": [round(v, 4) for v in cam.orientation.getValue().getValue()],
           "focal": round(cam.focalDistance.getValue(), 3)}
    if hasattr(cam, "height"):
        out["height"] = round(cam.height.getValue(), 3)
    if hasattr(cam, "heightAngle"):
        out["angle"] = round(cam.heightAngle.getValue(), 4)
    return out


def same_camera(a, b, tol=1e-2):
    if not a or not b or a.get("type") != b.get("type"):
        return False
    for key in ("position", "orientation"):
        if max(abs(x - y) for x, y in zip(a[key], b[key])) > tol * max(1.0, max(abs(v) for v in a[key])):
            return False
    for key in ("height", "angle"):
        if key in a and key in b and abs(a[key] - b[key]) > tol * max(1.0, abs(a[key])):
            return False
    return True


def store_now(doc):
    from foamcad.cad import camera_ops
    return {name: {"view": entry.get("view"), "projection": entry["camera"].get("projection")}
            for name, entry in camera_ops.load_store(doc).items()}


def structure_views(_doc):
    import FoamGui
    from PySide import QtWidgets
    from Gui import structure
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, structure.DOCK_NAME)
    structure._refresh_list(dock, "Views")
    widget = dock._foamcad_lists["Views"]
    return [widget.item(i).text() for i in range(widget.count())]


def views_dialog(_doc):
    from Gui import commands_views
    open_ = [d for d in commands_views._OPEN if d.isVisible()]
    if not open_:
        return None
    lst = open_[-1]._foamcad["list"]
    return {"names": [lst.item(i).text() for i in range(lst.count())],
            "note": open_[-1]._foamcad["note"].text()}


def pick_in_views_dialog(name):
    def run(_doc):
        from Gui import commands_views
        lst = [d for d in commands_views._OPEN if d.isVisible()][-1]._foamcad["list"]
        for i in range(lst.count()):
            if lst.item(i).text() == name:
                rect = lst.visualItemRect(lst.item(i))
                centre = lst.viewport().mapTo(lst, rect.center())
                return [centre.x(), centre.y()]
        return None
    return run


def section_dock(_doc):
    import FoamGui
    from PySide import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADSectionEdit")
    if dock is None or not hasattr(dock, "_foamcad_axis"):
        return None
    clip = dock._foamcad_clip
    plane = clip.plane.getValue() if clip is not None else None
    return {"enabled": dock._foamcad_enabled.isChecked(), "axis": dock._foamcad_axis.currentText(),
            "offset": round(dock._foamcad_offset.value(), 4), "flip": dock._foamcad_flip.isChecked(),
            "clip_normal": [round(v, 4) for v in plane.getNormal().getValue()] if plane else None,
            "clip_distance": round(plane.getDistanceFromOrigin(), 4) if plane else None}


def root_clips(_doc):
    """The switched-on SoClipPlanes at the scene root (where the Section Planes dialog puts its planes), raw."""
    import FoamGui
    from pivy import coin
    graph = FoamGui.ActiveDocument.ActiveView.getSceneGraph()
    out = []
    for index in range(graph.getNumChildren()):
        node = graph.getChild(index)
        if node.isOfType(coin.SoClipPlane.getClassTypeId()) and node.on.getValue():
            plane = node.plane.getValue()
            out.append({"normal": [round(v, 4) for v in plane.getNormal().getValue()],
                        "distance": round(plane.getDistanceFromOrigin(), 4)})
    return out


def move_section_clip(normal, distance):
    """What the dragger does on a drag: it writes the clip's plane (here the same plane facing the other way)."""
    def run(_doc):
        import FoamGui
        from pivy import coin
        from PySide import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADSectionEdit")
        dock._foamcad_clip.plane.setValue(coin.SbPlane(coin.SbVec3f(*normal), distance))
        return True
    return run


def image_info(path):
    def run(_doc):
        from PySide import QtGui
        image = QtGui.QImage(path)
        if image.isNull():
            return None
        corner = QtGui.QColor(image.pixel(2, 2))
        return {"width": image.width(), "height": image.height(),
                "corner": [corner.red(), corner.green(), corner.blue()]}
    return run


def image_diff(a, b):
    """Mean absolute grey difference (0..1) of two images, sampled on a 64x48 grid."""
    def run(_doc):
        from PySide import QtGui
        ia, ib = QtGui.QImage(a), QtGui.QImage(b)
        if ia.isNull() or ib.isNull():
            return None
        ia, ib = ia.scaled(64, 48), ib.scaled(64, 48)
        total = 0.0
        for y in range(48):
            for x in range(64):
                total += abs(QtGui.qGray(ia.pixel(x, y)) - QtGui.qGray(ib.pixel(x, y))) / 255.0
        return total / (64 * 48)
    return run


# ---- modal dialog driving through the input tools only
def dialogs(live):
    return [d for d in live.ui().get("dialogs") or []]


def wait_dialog(live, title=None, object_name=None, seconds=10.0, gone=False):
    end = time.time() + seconds
    while time.time() < end:
        found = [d for d in dialogs(live) if (title is None or d.get("title") == title)
                 and (object_name is None or d.get("objectName") == object_name)]
        if bool(found) != gone:
            return found[0] if found else True
        time.sleep(0.3)
    return None


def dialog_fields(live, name):
    return (live.ui(panel=name).get("panel") or {}).get("fields") or []


def dialog_row(live, name, label=None, kind=None, object_name=None):
    for row in dialog_fields(live, name):
        if not row.get("visible"):
            continue
        if label is not None and row.get("label") != label:
            continue
        if kind is not None and row.get("kind") != kind:
            continue
        if object_name is not None and row.get("objectName") != object_name:
            continue
        return row
    return None


def centre(row):
    x, y, w, h = row["rect"]
    return [x + w // 2, y + h // 2]


def type_into(live, name, row, text):
    live.ptr(action="click", widget=name, point=centre(row), wait_ms=400)
    live.keys("ctrl+a", wait_ms=200)
    live.typ(text, wait_ms=200)
    live.keys("Tab", wait_ms=300)


def choose(live, name, label, item):
    """Pick *item* in the combo labelled *label*; the popup is sometimes not open yet when the item click lands
    (input timing), so pick again, up to 3 tries, until the combo reads it back. Returns the tries used."""
    for tries in range(1, 4):
        row = dialog_row(live, name, label=label)
        if row is None or row.get("value") == item:
            return tries - 1
        live.ptr(action="click", widget=name, point=centre(row), wait_ms=900)
        live.ptr(action="click", item=item, wait_ms=900)
    row = dialog_row(live, name, label=label)
    return 3 if row and row.get("value") == item else None


def safe(lane, label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - one part failing is recorded, the rest still runs
        import traceback
        traceback.print_exc()
        lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
    finally:
        try:
            for d in dialogs(live_ref[0]):  # a modal left open would block every later read
                if d.get("modal"):
                    live_ref[0].keys("Escape", wait_ms=500)
            live_ref[0].esc_to_idle()
        except Exception:  # noqa: BLE001
            pass


def scenario(live, lane):
    live_ref[0] = live
    mm = live.mm
    ok, out = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="SBox", length=mm(40), width=mm(40), height=mm(40),
                      position=[mm(-20), mm(-20), mm(-20)])
    lane.check(ok, "fixture: SBox", out)
    ok, out = live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(8), height=mm(30),
                      position=[mm(40), mm(0), mm(-20)])
    lane.check(ok, "fixture: Cyl", out)
    live.c.tool("view_set", camera="iso", fit="all")
    folder = live.folder

    def named_views():
        live.c.tool("view_set", camera="front", fit="all")
        saved_cam = live.gui(camera_now)
        undo0 = live.undo()
        live.open_tool("FoamCAD_SaveNamedView", wait_ms=1500)
        dlg = wait_dialog(live, title="Save view")
        lane.check(bool(dlg), "BUG-2779 GUI: Save View asks for a name (modal)", dialogs(live))
        live.keys("ctrl+a", wait_ms=200)
        live.typ("Front Detail", wait_ms=200)
        live.keys("Return", wait_ms=1500)
        wait_dialog(live, title="Save view", gone=True)
        time.sleep(0.8)
        undo1 = live.undo()
        store = live.gui(store_now)
        ROWS["save_gui"] = {"undo": [undo0, undo1], "store": store, "camera": saved_cam}
        lane.check(undo1 == undo0 + 1, "BUG-2779 GUI Save View is one undo step", [undo0, undo1])
        lane.check("Front Detail" in store and isinstance(store["Front Detail"]["view"], dict),
                   "BUG-2779 GUI Save View stores the view (camera + display state) in the camera store", store)

        listed, err = live.c.tool("view_named", action="list")
        ROWS["list_mcp"] = {"reply": listed, "err": err}
        lane.check(not err and "Front Detail" in ((listed or {}).get("detail") or {}).get("names", []),
                   "BUG-2779 MCP view_named list sees the GUI-saved view", (err, listed))

        live.c.tool("view_set", camera="top", fit="all")
        reply, err = live.c.tool("view_named", action="apply", name="Front Detail")
        mcp_cam = live.gui(camera_now)
        live.c.tool("view_set", camera="top", fit="all")
        live.open_tool("FoamCAD_NamedViews", wait_ms=1500)
        dlg = live.gui(views_dialog)
        at = live.gui(pick_in_views_dialog("Front Detail"))
        if at:
            live.ptr(action="click", widget="FoamCADNamedViewsList", point=at, wait_ms=500)
        live.ptr(action="click", widget="FoamCADNamedViews", item="Restore", wait_ms=1200)
        gui_cam = live.gui(camera_now)
        ROWS["apply"] = {"reply": reply, "err": err, "mcp": mcp_cam, "gui": gui_cam, "saved": saved_cam,
                         "dialog": dlg}
        lane.check(dlg and "Front Detail" in dlg["names"], "BUG-2779 GUI Named Views lists the saved view", dlg)
        lane.check(not err and same_camera(mcp_cam, saved_cam), "BUG-2779 MCP view_named apply restores the camera",
                   (err, reply, mcp_cam, saved_cam))
        lane.check(same_camera(gui_cam, mcp_cam), "BUG-2779 route diff: GUI Restore and MCP apply give one camera",
                   (gui_cam, mcp_cam))

        undo2 = live.undo()
        live.c.tool("view_set", camera="right", fit="all")
        reply, err = live.c.tool("view_named", action="save", name="MCP Right")
        undo3 = live.undo()
        store = live.gui(store_now)
        names_tree = live.gui(structure_views)
        ROWS["save_mcp"] = {"reply": reply, "err": err, "undo": [undo2, undo3], "store": store,
                            "structure": names_tree}
        lane.check(not err and undo3 == undo2 + 1 and "MCP Right" in store
                   and isinstance(store["MCP Right"]["view"], dict),
                   "BUG-2779 route diff: view_named save is one undo step and stores the view like Save View",
                   (err, reply, [undo2, undo3], store))
        lane.check(names_tree == sorted(store), "BUG-2779 the Structure Views list shows the store's names",
                   (names_tree, sorted(store)))

        shot = str(folder / "named-capture.png")
        reply, err = live.c.tool("view_capture", path=shot, camera="Front Detail", width=320, height=240)
        ROWS["capture_named"] = {"reply": reply, "err": err}
        lane.check(not err and os.path.isfile(shot), "BUG-2779 view_capture camera=<named view> renders it",
                   (err, reply))

        # Rename and Delete: GUI dialog vs MCP, the same one undo step each
        live.gui(lambda d: [x._foamcad["refill"]() for x in __import__("Gui.commands_views",
                                                                         fromlist=["_OPEN"])._OPEN if x.isVisible()])
        at = live.gui(pick_in_views_dialog("MCP Right"))
        if at:
            live.ptr(action="click", widget="FoamCADNamedViewsList", point=at, wait_ms=500)
        undo4 = live.undo()
        live.ptr(action="click", widget="FoamCADNamedViews", item="Rename", wait_ms=1200)
        wait_dialog(live, title="Rename view")
        live.keys("ctrl+a", wait_ms=200)
        live.typ("GUI Right", wait_ms=200)
        live.keys("Return", wait_ms=1500)
        wait_dialog(live, title="Rename view", gone=True)
        time.sleep(0.6)
        undo5 = live.undo()
        store_gui = live.gui(store_now)
        reply, err = live.c.tool("view_named", action="rename", name="GUI Right", new_name="Side")
        undo6 = live.undo()
        store_mcp = live.gui(store_now)
        ROWS["rename"] = {"undo": [undo4, undo5, undo6], "gui": store_gui, "mcp": store_mcp, "reply": reply,
                          "err": err}
        lane.check("GUI Right" in store_gui and "MCP Right" not in store_gui and undo5 == undo4 + 1,
                   "BUG-2855 GUI Rename renames in the store, one undo step", ([undo4, undo5], store_gui))
        lane.check(not err and "Side" in store_mcp and "GUI Right" not in store_mcp and undo6 == undo5 + 1
                   and store_mcp["Side"] == store_gui["GUI Right"],
                   "BUG-2855 route diff: view_named rename equals the dialog's Rename", (err, reply, store_mcp))
        reply, err = live.c.tool("view_named", action="rename", name="Side", new_name="Front Detail")
        ROWS["rename_clash"] = {"reply": reply, "err": err}
        lane.check(err and "already" in json.dumps(reply), "BUG-2855 a rename onto an existing name is refused "
                   "with a reason", reply)

        live.gui(lambda d: [x._foamcad["refill"]() for x in __import__("Gui.commands_views",
                                                                         fromlist=["_OPEN"])._OPEN if x.isVisible()])
        at = live.gui(pick_in_views_dialog("Side"))
        if at:
            live.ptr(action="click", widget="FoamCADNamedViewsList", point=at, wait_ms=500)
        undo7 = live.undo()
        live.ptr(action="click", widget="FoamCADNamedViews", item="Delete", wait_ms=1200)
        time.sleep(0.6)
        undo8 = live.undo()
        store_gui = live.gui(store_now)
        reply, err = live.c.tool("view_named", action="delete", name="Front Detail")
        undo9 = live.undo()
        store_mcp = live.gui(store_now)
        dlg = live.gui(views_dialog)
        ROWS["delete"] = {"undo": [undo7, undo8, undo9], "gui": store_gui, "mcp": store_mcp, "reply": reply,
                          "err": err, "dialog": dlg}
        lane.check("Side" not in store_gui and undo8 == undo7 + 1, "BUG-2855 GUI Delete removes it, one undo step",
                   ([undo7, undo8], store_gui))
        lane.check(not err and store_mcp == {} and undo9 == undo8 + 1,
                   "BUG-2855 route diff: view_named delete equals the dialog's Delete", (err, reply, store_mcp))
        reply, err = live.c.tool("view_named", action="apply", name="Front Detail")
        lane.check(err and "Front Detail" in json.dumps(reply), "BUG-2779 apply of a missing view is refused "
                   "with a reason", reply)
        live.ptr(action="click", widget="FoamCADNamedViews", item="Close", wait_ms=800)

    def projection():
        live.c.tool("view_set", projection="perspective", camera="iso", fit="all")
        start = live.gui(camera_now)
        live.open_tool("Std_OrthographicCamera", wait_ms=1200)
        gui = live.gui(camera_now)
        live.c.tool("view_set", projection="perspective")
        back = live.gui(camera_now)
        reply, err = live.c.tool("view_set", projection="orthographic")
        mcp = live.gui(camera_now)
        live.open_tool("Std_PerspectiveCamera", wait_ms=1200)
        gui_p = live.gui(camera_now)
        ROWS["projection"] = {"start": start, "gui": gui, "back": back, "mcp": mcp, "gui_p": gui_p, "reply": reply,
                              "err": err}
        lane.check(start["type"] == "Perspective" and gui["type"] == "Orthographic",
                   "BUG-2780 GUI Orthographic switches the camera", (start, gui))
        lane.check(back["type"] == "Perspective", "BUG-2780 view_set projection=perspective switches back", back)
        lane.check(not err and same_camera(mcp, gui), "BUG-2780 route diff: view_set projection=orthographic "
                   "equals the ribbon's Orthographic", (err, mcp, gui))
        lane.check(gui_p["type"] == "Perspective", "BUG-2780 GUI Perspective switches back", gui_p)
        reply, err = live.c.tool("view_set", projection="fisheye")
        lane.check(err, "BUG-2780 an unknown projection is refused with a reason", reply)

    def box_zoom():
        live.c.tool("view_set", projection="orthographic", camera="iso", fit="all")
        start = live.gui(camera_now)
        box = [140, 110, 300, 230]
        live.open_tool("Std_ViewBoxZoom", wait_ms=800)
        live.ptr(action="drag", path=[[box[0], box[1]], [box[2], box[3]]], steps=8, wait_ms=1200)
        gui = live.gui(camera_now)
        live.shot("boxzoom-gui")
        live.esc_to_idle()
        live.c.tool("view_set", camera="iso", fit="all")
        again = live.gui(camera_now)
        reply, err = live.c.tool("view_set", region=box)
        mcp = live.gui(camera_now)
        live.shot("boxzoom-mcp")
        diff = live.gui(image_diff(str(folder / "boxzoom-gui.png"), str(folder / "boxzoom-mcp.png")))
        ROWS["box_zoom"] = {"start": start, "again": again, "gui": gui, "mcp": mcp, "reply": reply, "err": err,
                            "image_diff": diff}
        lane.check(not same_camera(gui, start), "BUG-2857 GUI Box Zoom drag changes the camera", (start, gui))
        lane.check(same_camera(start, again), "BUG-2857 the MCP route starts from the same camera", (start, again))
        lane.check(not err and same_camera(mcp, gui, tol=3e-2),
                   "BUG-2857/2962 route diff: view_set region equals the dragged Box Zoom", (err, reply, mcp, gui))
        lane.check(diff is not None and diff < 0.03, "BUG-2857/2962 route diff: the two images match", diff)
        reply, err = live.c.tool("view_set", region=[10, 10, 11, 40])
        lane.check(err and "empty" in json.dumps(reply), "BUG-2962 an empty box is refused with a reason", reply)
        reply, err = live.c.tool("view_set", region=[5000, 5000, 5100, 5100])
        lane.check(err and "outside" in json.dumps(reply), "BUG-2962 a box outside the view is refused", reply)

    def capture_image():
        live.c.tool("view_set", projection="perspective", camera="iso", fit="all")
        gui_path = str(folder / "capture-gui.png")
        mcp_path = str(folder / "capture-mcp.png")
        live.open_tool("FoamCAD_CaptureImage", wait_ms=1500)
        name = "FoamCADCaptureImage"
        lane.check(bool(wait_dialog(live, object_name=name)), "BUG-2784 GUI Capture Image opens its dialog")
        ROWS.setdefault("choose_tries", []).append(choose(live, name, "Size", "Custom"))
        type_into(live, name, dialog_row(live, name, label="Width"), "640")
        type_into(live, name, dialog_row(live, name, label="Height"), "480")
        ROWS.setdefault("choose_tries", []).append(choose(live, name, "Background", "White"))
        type_into(live, name, dialog_row(live, name, kind="text"), gui_path)
        fields = dialog_fields(live, name)
        live.ptr(action="click", widget=name, item="OK", wait_ms=3000)
        wait_dialog(live, object_name=name, gone=True, seconds=20)
        reply, err = live.c.tool("view_capture", path=mcp_path, width=640, height=480, background="white")
        gui_img = live.gui(image_info(gui_path))
        mcp_img = live.gui(image_info(mcp_path))
        diff = live.gui(image_diff(gui_path, mcp_path))
        ROWS["capture"] = {"fields": [(f.get("label"), f.get("value")) for f in fields], "gui": gui_img,
                           "mcp": mcp_img, "reply": reply, "err": err, "image_diff": diff}
        lane.check(gui_img and gui_img["width"] == 640 and gui_img["corner"] == [255, 255, 255],
                   "BUG-2784 GUI Capture Image writes 640x480 on White", gui_img)
        lane.check(not err and mcp_img == gui_img, "BUG-2784 route diff: view_capture background=white equals "
                   "the dialog (size, background)", (err, reply, mcp_img, gui_img))
        lane.check(diff is not None and diff < 0.02, "BUG-2784 route diff: the two images match", diff)
        big = str(folder / "capture-big.png")
        reply, err = live.c.tool("view_capture", path=big, width=4400, height=300, background="black")
        info = live.gui(image_info(big))
        ROWS["capture_big"] = {"reply": reply, "err": err, "image": info}
        lane.check(not err and info and info["width"] == 4400 and info["corner"] == [0, 0, 0],
                   "BUG-2784 view_capture takes a side over 4096 px (as the dialog, up to 16384)", (err, info))
        reply, err = live.c.tool("view_capture", path=big, width=16385, height=300)
        lane.check(err and "16..16384" in json.dumps(reply), "BUG-2784 a side over 16384 is refused with a reason",
                   reply)
        reply, err = live.c.tool("view_capture", path=big, background="pink")
        lane.check(err, "BUG-2784 an unknown background is refused", reply)

    def turntable():
        live.c.tool("view_set", projection="perspective", camera="iso", fit="all")
        start = live.gui(camera_now)
        encoder = live.gui(lambda d: bool(__import__("Gui.capture", fromlist=["find_encoder"]).find_encoder()))
        gui_dir, mcp_dir = folder / "turntable-gui", folder / "turntable-mcp"
        gui_dir.mkdir(exist_ok=True)
        mcp_dir.mkdir(exist_ok=True)
        live.open_tool("FoamCAD_Turntable", wait_ms=1500)
        name = "FoamCADTurntable"
        lane.check(bool(wait_dialog(live, object_name=name)), "BUG-2859 GUI Turntable opens its dialog")
        ROWS.setdefault("choose_tries", []).append(choose(live, name, "Size", "Custom"))
        type_into(live, name, dialog_row(live, name, label="Width"), "320")
        type_into(live, name, dialog_row(live, name, label="Height"), "240")
        ROWS.setdefault("choose_tries", []).append(choose(live, name, "Background", "White"))
        type_into(live, name, dialog_row(live, name, label="Frames (360 degrees)"), "4")
        video = dialog_row(live, name, object_name="FoamCADTurntable_video")
        if video and not video["value"]:
            live.ptr(action="click", widget=name, point=centre(video), wait_ms=400)
        type_into(live, name, dialog_row(live, name, label="Video speed"), "6")
        type_into(live, name, dialog_row(live, name, kind="text"), str(gui_dir))
        fields = dialog_fields(live, name)
        live.ptr(action="click", widget=name, item="OK", wait_ms=5000)
        wait_dialog(live, object_name=name, gone=True, seconds=60)
        kind = "mp4" if encoder else "gif"
        reply, err = live.c.tool("view_turntable", directory=str(mcp_dir), frames=4, width=320, height=240,
                                 background="white", video=kind, fps=6)
        if kind == "mp4":
            time.sleep(8)  # the MP4 is encoded in the background (BUG-2190)
        after = live.gui(camera_now)
        gui_files = sorted(os.listdir(gui_dir))
        mcp_files = sorted(os.listdir(mcp_dir))
        diffs = [live.gui(image_diff(str(gui_dir / f), str(mcp_dir / f))) for f in gui_files if f.endswith(".png")]
        ROWS["turntable"] = {"fields": [(f.get("label"), f.get("value")) for f in fields], "gui_files": gui_files,
                             "mcp_files": mcp_files, "reply": reply, "err": err, "diffs": diffs, "encoder": encoder,
                             "start": start, "after": after}
        lane.check(gui_files == sorted(["turntable_001.png", "turntable_002.png", "turntable_003.png",
                                        "turntable_004.png", "turntable." + kind]),
                   "BUG-2859 GUI Turntable writes 4 frames and the %s" % kind, gui_files)
        lane.check(not err and mcp_files == gui_files, "BUG-2859 route diff: view_turntable writes the same files",
                   (err, reply, mcp_files, gui_files))
        lane.check(diffs and all(d is not None and d < 0.02 for d in diffs),
                   "BUG-2859 route diff: every frame matches", diffs)
        lane.check(same_camera(start, after), "BUG-2859 the camera is put back after view_turntable",
                   (start, after))
        reply, err = live.c.tool("view_turntable", directory=str(mcp_dir), frames=1)
        lane.check(err and "frames" in json.dumps(reply), "BUG-2859 frames below 2 is refused with a reason", reply)

    def dragger_flip():
        live.c.tool("view_set", camera="iso", fit="all")
        live.select("SBox")
        live.open_tool("FoamCAD_SectionPanel", wait_ms=2500)
        time.sleep(1.0)
        before = live.gui(section_dock)
        read0 = (live.ui().get("view") or {}).get("section")
        live.shot("drag-before")
        n, d = before["clip_normal"], before["clip_distance"]
        live.gui(move_section_clip([-c for c in n], -d))
        time.sleep(1.5)
        after = live.gui(section_dock)
        read1 = (live.ui().get("view") or {}).get("section")
        live.shot("drag-after")
        ROWS["dragger_flip"] = {"before": before, "after": after, "read_before": read0, "read_after": read1}
        lane.check(before and not before["flip"], "BUG-3207 fixture: the panel opens unflipped", before)
        lane.check(after and after["flip"] and after["axis"] == before["axis"]
                   and abs(after["offset"] - before["offset"]) < 1e-3,
                   "BUG-3207 the dragger turning the plane round sets the panel's Flip (same axis, offset)",
                   (before, after))
        lane.check(after and after["clip_normal"] == [-c for c in n],
                   "BUG-3207 the panel keeps the side the dragger left (the clip is not turned back)", after)
        lane.check(read1 and read0 and read1.get("normal") == [-c for c in read0.get("normal")]
                   and read1.get("flip") is True, "BUG-3207 MCP reads the flipped section back", (read0, read1))
        live.c.tool("view_section", enabled=False)
        live.esc_to_idle()

    def section_planes():
        live.c.tool("view_section", enabled=False)
        live.c.tool("view_set", camera="iso", fit="all")
        live.open_tool("Std_ToggleClipPlane", wait_ms=1500)
        geo = (live.c.tool("input_probe", widget="groupBoxX")[0].get("widget") or {}).get("geometry") or {}
        live.ptr(action="click", widget="groupBoxX", point=[12, 9], wait_ms=500)
        read = (live.ui().get("view") or {}).get("section") or {}
        if not read.get("planes"):
            live.keys("space", widget="groupBoxX", wait_ms=500)
            read = (live.ui().get("view") or {}).get("section") or {}
        # Ctrl+A sometimes lands before the click's focus does, so "5" joins the old text (514 in a final run of
        # 2026-11-20): type again, up to 3 tries, until the dialog's plane reads 5; the tries are recorded.
        for tries in range(1, 4):
            live.ptr(action="click", widget="clipX", wait_ms=500)
            live.keys("ctrl+a", wait_ms=300)
            live.typ("5", wait_ms=200)
            live.keys("Tab", wait_ms=600)
            if [c["distance"] for c in live.gui(root_clips)] == [5.0]:
                break
        ROWS["clipx_tries"] = tries
        read = (live.ui().get("view") or {}).get("section") or {}
        live.shot("clipping-gui")
        ROWS["section_planes_gui"] = {"read": read, "group_geometry": geo}
        lane.check(read.get("enabled") and read.get("source") == "native"
                   and read.get("planes") == [{"point": [5.0, 0.0, 0.0], "normal": [-1.0, 0.0, 0.0]}],
                   "BUG-3208 MCP reads the Section Planes dialog's X plane back (point, normal to the hidden side)",
                   read)
        # the dialog's Close button (the command only opens it); closing removes its planes
        dialog_clip = live.gui(root_clips)
        tried = []
        for anchor in ("Clipping", "buttonBox"):  # the dock (DockWindowManager names it), else the button row
            out, err = live.ptr(action="click", widget=anchor, item="Close", wait_ms=1200)
            tried.append({"widget": anchor, "reply": out, "err": err})
            if not err:
                break
        ROWS["clipping_close"] = tried
        gone = (live.ui().get("view") or {}).get("section")
        lane.check(not (gone or {}).get("planes"), "BUG-3208 closing the dialog clears the read-back", gone)
        reply, err = live.c.tool("view_section", enabled=True, point=read.get("point") or [5, 0, 0],
                                 normal=read.get("normal") or [-1, 0, 0], cap=False)
        time.sleep(1.0)
        live.shot("clipping-mcp")
        mcp_clip = live.gui(section_dock) or {}
        mcp_plane = {"normal": mcp_clip.get("clip_normal"), "distance": mcp_clip.get("clip_distance")}
        # The windows differ (the Clipping dock narrows the view; the panel draws its dragger), so the route diff
        # is the clip the renderer applies: the same plane keeping the same side (a clip keeps where its normal
        # points), read from the dialog's SoClipPlane and from the panel's.
        ROWS["section_planes_mcp"] = {"reply": reply, "err": err, "dialog_clip": dialog_clip, "panel_clip": mcp_plane}
        lane.check(not err and dialog_clip == [mcp_plane],
                   "BUG-3208 route diff: view_section at the dialog's read-back clips the same plane and side",
                   (err, dialog_clip, mcp_plane))
        live.c.tool("view_section", enabled=False)

    for label, fn in (("named views", named_views), ("projection", projection), ("box zoom", box_zoom),
                      ("capture image", capture_image), ("turntable", turntable), ("dragger flip", dragger_flip),
                      ("section planes", section_planes)):
        safe(lane, label, fn)
    (live.folder / "rows.json").write_text(json.dumps(ROWS, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_w4a_views_gui_check", timeout=1200)
