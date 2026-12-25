# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I, BUG-2751 (High) + BUG-2856 (Low): Render Camera Image has every CAD.CAMERA.RENDER key and its PNG
equals MCP's for the same keys; Match Photo Camera has a sensor height field (live).

Steps (input tools only; fixtures and the MCP comparison over MCP):
1. MCP stores camera Cam1. Display > Camera > Render Camera Image opens an options panel (no camera list dialog, no
   save dialog) with a control for width, height, scale, scale_bar, fit, objects, tolerance.
2. Type width 320, height 240, objects Box, fit on, scale bar 20 mm, tolerance 0.05 mm and a PNG path; Done writes
   the PNG, adds no undo step; MCP CAD.CAMERA.RENDER with the same keys writes a PNG with the same pixels.
3. Again with scale 3 px/mm (no fit), tolerance 0 (automatic; the panel remembers step 2's 0.05 mm) and an
   automatic scale bar: GUI and MCP PNGs agree.
4. Match Photo Camera (the photo dialog is stubbed to return the fixture photo, as e8_export_gui_check does
   for its save dialog): the panel has a Sensor height field.
Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w1i_render_photo_gui_check.py --json <path>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

KEYS = ["width", "height", "scale", "scale_bar", "fit", "objects", "tolerance"]


def scroll_to(live, key):
    return live.scroll_to(key)  # BUG-3072: the shared helper (collapsed group, footer)


def width_of(live, name):
    return live.geometry(name).get("width") or 270


inside = L.Live.inside


def put(live, key, text):
    """Type *text* into the panel field *key* and press Tab with the shared, focus-checked helper (BUG-3072)."""
    _out, err = live.set_field(key, text)
    return not err


def choose(live, key, text):
    """Pick *text* in the choice field *key*: click the combo, then the item in its list (input tools only)."""
    name, f = scroll_to(live, key)
    if f is None:
        return False
    if str(f.get("value")) == text:
        return True
    point = inside(f, width_of(live, name), dx=40)
    for _ in range(3):  # a list that did not open, or a click that did not take, is tried again
        live.ptr(action="click", widget=name, point=point, wait_ms=800)
        live.ptr(action="click", item=text, wait_ms=900)
        if str((live.field(key) or {}).get("value")) == text:
            return True
    return False


def tick(live, key, on=True):
    """Set the check box *key* to *on* with the shared helper (a click on its box, retried clear of the header)."""
    return live.tick(key, on)


def visibility(live, *names):
    return live.gui(lambda d: {n: bool(d.getObject(n).Visibility) for n in names})


def same_pixels(a, b):
    """(equal, detail): the two PNGs hold the same image (read with Qt on this worker thread)."""
    if not (os.path.isfile(a) and os.path.isfile(b)):
        return False, "missing: %s %s" % (os.path.isfile(a), os.path.isfile(b))
    if Path(a).read_bytes() == Path(b).read_bytes():
        return True, "byte-identical"
    from PySide import QtGui
    ia, ib = QtGui.QImage(a), QtGui.QImage(b)
    if ia.size() != ib.size():
        return False, "size %sx%s vs %sx%s" % (ia.width(), ia.height(), ib.width(), ib.height())
    differ = sum(1 for y in range(ia.height()) for x in range(ia.width()) if ia.pixel(x, y) != ib.pixel(x, y))
    return differ == 0, "%d of %d pixels differ" % (differ, ia.width() * ia.height())


def panel_text(live):
    """The options panel's labels (its status and error lines), read only."""
    def read(_doc):
        import FoamGui
        from PySide import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, L.DOCK_NAME)
        if dock is None or not dock.isVisible():
            return []
        return [w.text()[:200] for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text()]
    return live.gui(read)


def wait_png(path, seconds=60.0):
    """BUG-3098: poll (bounded) until *path* exists and its size holds for two reads, instead of a fixed number of
    round trips (a render under load took longer than 20 ui_state calls). Returns the seconds waited."""
    start = time.monotonic()
    size = -1
    while time.monotonic() - start < seconds:
        now = os.path.getsize(path) if os.path.isfile(path) else -1
        if now > 0 and now == size:
            break
        size = now
        time.sleep(0.25)
    return time.monotonic() - start


def render_gui(live, lane, label, path, entries, fit, bar, bar_length=None):
    live.esc_to_idle()
    if os.path.isfile(path):
        os.remove(path)  # a file from an earlier run is not this render's
    live.open_tool("FoamCAD_RenderCamera", wait_ms=2500)
    for key, text in [("path", path)] + entries:
        lane.check(put(live, key, text), "%s: typed %s = %s" % (label, key, text))
    lane.check(tick(live, "fit", fit), "%s: Fit objects %s" % (label, "ticked" if fit else "clear"),
               str(live.field("fit")))
    lane.check(choose(live, "scale_bar", bar), "%s: Scale bar %s" % (label, bar))
    if bar_length:
        lane.check(put(live, "scale_bar_length", bar_length), "%s: typed scale_bar_length = %s" % (label, bar_length))
    live.shot(label.replace(" ", "_") + "-panel")
    undo0 = live.undo() or 0
    live.commit("Done", wait_ms=6000)
    waited = wait_png(path)
    lane.check(os.path.isfile(path), "%s: Done writes the PNG" % label, "%s after %.1f s; panel text %s"
               % (path, waited, panel_text(live)))
    lane.check((live.undo() or 0) == undo0, "%s: a render adds no undo step (%s -> %s)" % (label, undo0, live.undo()))
    live.esc_to_idle()


def scenario(live, lane):
    mm = live.mm
    folder = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp()) / "p24_w1i_render_photo_gui_check"
    folder.mkdir(parents=True, exist_ok=True)
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
    live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(12),
            position=[mm(20), mm(0), mm(0)])
    ok, v = live.ex("CAD.CAMERA.SET", name="Cam1", eye=[60.0, -60.0, 40.0], target=[5.0, 5.0, 5.0],
                    projection="perspective", width=640, height=480)
    if not lane.check(ok, "fixture: camera Cam1 stored over MCP", "" if ok else str(v)[:300]):
        return

    # 1. a panel with every key
    L.keys_case(live, lane, "Render Camera Image", "FoamCAD_RenderCamera", KEYS)
    lane.check(not (live.ui().get("dialogs") or []), "no camera list or save dialog is left open")

    # 2. fit, objects, scale bar length, tolerance, size
    gui_png, mcp_png = str(folder / "gui_fit.png"), str(folder / "mcp_fit.png")
    render_gui(live, lane, "render fit", gui_png, [("width", "320"), ("height", "240"), ("objects", "Box"),
                                                   ("tolerance", "0.05 mm")], True, "Length", "20 mm")
    ok, v = live.ex("CAD.CAMERA.RENDER", camera="Cam1", path=mcp_png, width=320, height=240, objects=["Box"],
                    fit=True, scale_bar=mm(20), tolerance=mm(0.05))
    lane.check(ok, "MCP CAD.CAMERA.RENDER with the same keys", "" if ok else str(v)[:300])
    lane.check(all(visibility(live, "Box", "Cyl").values()), "Box and Cyl are still shown (no stray key reached the "
               "3D view)", str(visibility(live, "Box", "Cyl")))
    same, detail = same_pixels(gui_png, mcp_png)
    lane.check(same, "route diff: GUI and MCP renders agree (fit, objects, scale bar 20 mm, tolerance, 320x240)",
               detail)

    # 3. scale and an automatic scale bar
    gui_png, mcp_png = str(folder / "gui_scale.png"), str(folder / "mcp_scale.png")
    render_gui(live, lane, "render scale", gui_png, [("width", "400"), ("height", "300"), ("scale", "3"),
                                                     ("tolerance", "0 mm")], False,
               "Automatic")
    ok, v = live.ex("CAD.CAMERA.RENDER", camera="Cam1", path=mcp_png, width=400, height=300, scale=3.0,
                    scale_bar=True)
    lane.check(ok, "MCP CAD.CAMERA.RENDER with scale 3 and scale_bar true", "" if ok else str(v)[:300])
    same, detail = same_pixels(gui_png, mcp_png)
    lane.check(same, "route diff: GUI and MCP renders agree (scale 3 px/mm, automatic scale bar)", detail)

    # 4. Match Photo: sensor height (BUG-2856); the photo is step 2's MCP render
    photo = str(folder / "mcp_fit.png")

    def stub(_doc):
        # a window driven by the input tools opens Qt's own dialog, not the static call (W7-X9, BUG-3348)
        from Gui import options_host
        options_host._p24_dialog = options_host._qt_file_dialog
        options_host._qt_file_dialog = lambda *a, **k: (photo, "")

    def unstub(_doc):
        from Gui import options_host
        options_host._qt_file_dialog = options_host._p24_dialog

    live.gui(stub)
    try:
        L.keys_case(live, lane, "Match Photo Camera", "FoamCAD_MatchPhotoCamera", ["sensor_height"])
    finally:
        live.gui(unstub)


L.run(scenario, "p24_w1i_render_photo_gui_check")
