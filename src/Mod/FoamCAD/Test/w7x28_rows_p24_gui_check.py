"""W7-X28 core rows, measured in the live GUI after the build (the source side is Test/test_w7x28_rows.py).

* BUG-3499: Polyline, points clicked on the view, Enter, then Esc: the placed segments stay, in one undo step
  (BUG-3141), and the Esc does not take them back. Before the fix the Esc dropped the segment Enter had shown.
* BUG-3505: a Part::Feature ViewObject.__setattr__ is its own, not an extension's (App ExtensionContainerPy).
* BUG-3053: with a Python Gui document observer connected (slotChangedObject), a new Part box's ViewObject is the
  Part wrapper (ViewProviderPartExt, DiffuseColor readable), not the ViewProviderGeometryObject base wrapper.
* BUG-3301: the Start page's recent-files reload, cold (files just touched) and warm (unchanged): warm < 0.3 x cold.
  Side effect: the fixture files are appended to the recent-files list.
* BUG-3061: a curved body meshed in the background (BackgroundMeshFaces=1) shows a coarse picture first: time to the
  first picture with DisplayCoarseFirst on vs off; a preview is drawn and the fine mesh still follows.
One run of each case, small fixtures (no load loop). The Part parameters are restored at the end.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

PART = "User parameter:BaseApp/Preferences/Mod/Part"
RADIUS = float(os.environ.get("W7X28_SPHERE_MM", "15000"))


# ---- BUG-3499
def enter(doc):
    import FoamGui
    FoamGui.Selection.clearSelection()
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()
    gdoc.setEdit("SK")
    view = gdoc.ActiveView
    animated = view.isAnimationEnabled()
    view.setAnimationEnabled(False)  # a turn still running moves the camera set below
    view.viewTop()
    view.setAnimationEnabled(animated)
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(80)
    view.getCameraNode().position.setValue(0, 0, 100)
    return gdoc.getInEdit() is not None


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def in_edit(doc):
    return __import__("FoamGui").getDocument(doc.Name).getInEdit() is not None


def counts(doc):
    return len(doc.getObject("SK").Geometry), len(doc.UndoNames), list(doc.UndoNames)[:2]


def polyline(live, lane, label, points, want):
    if not live.gui(in_edit):
        live.gui(enter)
    g0, u0, _ = live.gui(counts)
    live.gui(lambda d: __import__("FoamGui").runCommand("Sketcher_CreatePolyline", 0))
    for x, y in points:
        live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=400)
    live.keys("Return", target="view", wait_ms=800)
    g1, u1, names1 = live.gui(counts)
    live.keys("Escape", target="view", wait_ms=600)
    g2, u2, names2 = live.gui(counts)
    lane.note("%s: after Enter geometry %d undo %d %s; after Esc %d %d %s; in edit %s"
              % (label, g1, u1, names1, g2, u2, names2, live.gui(in_edit)))
    lane.check(g1 - g0 == want and u1 - u0 == 1, "BUG-3499 %s: Enter commits %d segment(s) in one undo step" % (label, want),
               "geometry %d->%d undo %d->%d" % (g0, g1, u0, u1))
    lane.check(g2 - g0 == want and u2 - u0 == 1, "BUG-3499 %s: Esc after Enter keeps them" % label,
               "geometry %d->%d undo %d->%d" % (g0, g2, u0, u2))


# ---- BUG-3053
def observed_box(doc):
    import FoamGui

    class Obs:
        seen = 0

        def slotChangedObject(self, obj, prop):
            Obs.seen += 1

    obs = Obs()
    FoamGui.addDocumentObserver(obs)
    try:
        box = doc.addObject("Part::Box", "X28Box")
        doc.recompute()
        FoamGui.updateGui()
        vo = box.ViewObject
        try:
            colors = len(vo.DiffuseColor)
        except AttributeError as e:
            colors = "AttributeError: %s" % e
        return type(vo).__name__, colors, Obs.seen
    finally:
        FoamGui.removeDocumentObserver(obs)


# ---- BUG-3505
def dunder_setattr(doc):
    """A Part::Feature's ViewObject.__setattr__ is bound to the view object, not to one of its extensions."""
    import Part
    obj = doc.addObject("Part::Feature", "X28Dunder")
    obj.Shape = Part.makeSphere(5)
    doc.recompute()
    vo = obj.ViewObject
    bound = type(getattr(vo.__setattr__, "__self__", None)).__name__
    try:
        vo.__setattr__("Visibility", False)
        result = "ok, Visibility %s" % vo.Visibility
    except AttributeError as e:
        result = "AttributeError: %s" % e
    return type(vo).__name__, bound, result


def guarded(lane, label, fn):
    """Run one part; an exception is a FAIL of that part and the next part still runs."""
    try:
        fn()
    except Exception as e:  # noqa: BLE001 (the check records it)
        import traceback
        lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(e).__name__, e))
        lane.note(traceback.format_exc()[-1500:])


# ---- BUG-3301
def mru_fixtures(folder):
    def run(_doc):
        import FoamApp
        import FoamGui
        from PySide6 import QtCore
        act = FoamGui.getMainWindow().findChild(QtCore.QObject, "recentFiles")
        paths = []
        for i in range(4):
            d = FoamApp.newDocument("X28Mru%d" % i)
            d.addObject("Part::Box", "B")
            d.recompute()
            p = str(folder / ("x28_mru_%d.FCStd" % i))
            d.saveAs(p)
            FoamApp.closeDocument(d.Name)
            QtCore.QMetaObject.invokeMethod(act, "appendFile", QtCore.Q_ARG(str, p))
            paths.append(p)
        FoamGui.runCommand("Start_Start", 0)
        return act is not None, paths
    return run


def start_sub():
    import FoamGui
    from PySide6 import QtWidgets
    area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
    subs = [w for w in (area.subWindowList() if area else [])
            if w.widget() is not None and w.widget().metaObject().className() == "StartGui::StartView"]
    return area, (subs[0] if subs else None)


def start_open(_doc):
    return start_sub()[1] is not None


def reload_ms(_doc):
    """One reload of the Start page's recent-files list. A list change seen while the page is not the active
    subwindow only marks it stale (BUG-3157) and the page reads it when activated; a session window that is not in
    front has no active subwindow at all, so the change is followed by the page's activation signal: one of the
    two does the read, the other is a no-op, and the sum is one reload either way."""
    import FoamGui
    from PySide6 import QtCore
    act = FoamGui.getMainWindow().findChild(QtCore.QObject, "recentFiles")
    area, sub = start_sub()
    t = time.perf_counter()
    QtCore.QMetaObject.invokeMethod(act, "recentFilesListModified", QtCore.Qt.DirectConnection)
    area.subWindowActivated.emit(sub)
    return (time.perf_counter() - t) * 1000.0


# ---- BUG-3061
def params(values=None):
    def run(_doc):
        import FoamApp
        grp = FoamApp.ParamGet(PART)
        old = {"BackgroundMeshFaces": grp.GetInt("BackgroundMeshFaces", 0),
               "MeshDeviationMaxAbsolute": grp.GetFloat("MeshDeviationMaxAbsolute", 0.0),
               "DisplayCoarseFirst": grp.GetBool("DisplayCoarseFirst", True)}
        for k, v in (values or {}).items():
            {int: grp.SetInt, float: grp.SetFloat, bool: grp.SetBool}[type(v)](k, v)
        return old
    return run


def add_sphere(name, radius):
    def run(doc):
        import Part
        import PartGui
        before = PartGui.displayStats()["previews_applied"]
        t0 = time.perf_counter()
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = Part.makeSphere(radius)
        return t0, before
    return run


def sphere_state(name):
    def run(doc):
        import PartGui
        s = PartGui.displayStats()
        return doc.getObject(name).ViewObject.MeshGeneration, s["pending"], s["previews_applied"]
    return run


def time_display(live, name, radius, timeout=120.0):
    t0, prev0 = live.gui(add_sphere(name, radius))
    first = done = None
    gen = pending = prev = 0
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        gen, pending, prev = live.gui(sphere_state(name))
        now = time.perf_counter()
        if gen > 0 and first is None:
            first = now - t0
        if gen > 0 and pending == 0:
            done = now - t0
            break
        time.sleep(0.02)
    live.gui(lambda d: setattr(d.getObject(name).ViewObject, "Visibility", False))  # not vo.__setattr__ (BUG-3505)
    return first, done, gen, prev - prev0


def part_3053(live, lane):
    vtype, colors, seen = live.gui(observed_box)
    lane.check(vtype == "ViewProviderPartExt" and isinstance(colors, int),
               "BUG-3053: with a Gui observer the box ViewObject is the Part wrapper",
               "type %s DiffuseColor %s, observer calls %d" % (vtype, colors, seen))


def part_3505(live, lane):
    vtype, bound, result = live.gui(dunder_setattr)
    lane.check(bound == vtype and result.startswith("ok"),
               "BUG-3505: ViewObject.__setattr__ of a Part::Feature is the view object's own",
               "type %s, __setattr__ bound to %s, %s" % (vtype, bound, result))


def part_3499(live, lane):
    ok = live.ex("CAD.SKETCH.CREATE", name="SK", plane="XY")[0]
    if lane.check(ok and live.gui(enter), "fixture: sketch SK open for drawing"):
        try:
            polyline(live, lane, "one segment", [(-10, -10), (10, 5)], 1)
            polyline(live, lane, "two segments", [(-20, 10), (0, 20), (20, 10)], 2)
        finally:
            live.gui(leave)


def part_3061(live, lane):
    old = live.gui(params({"BackgroundMeshFaces": 1, "MeshDeviationMaxAbsolute": 2.0, "DisplayCoarseFirst": False}))
    try:
        off = time_display(live, "X28Off", RADIUS)
        live.gui(params({"DisplayCoarseFirst": True}))
        on = time_display(live, "X28On", RADIUS + 1.0)  # another radius: no mesh-cache hit from the first run
    finally:
        live.gui(params(old))
    lane.note("BUG-3061 off: first %s s done %s s gen %d previews %d; on: first %s s done %s s gen %d previews %d"
              % (off + on))
    lane.check(on[3] > 0 and on[2] >= 2 and on[1] is not None,
               "BUG-3061: a coarse preview is drawn, then the fine mesh", "on=%s" % (on,))
    lane.check(off[0] is not None and on[0] is not None and on[0] < 0.5 * off[0],
               "BUG-3061: first picture with DisplayCoarseFirst under half the time without",
               "on %s s, off %s s" % (on[0], off[0]))


def part_3301(live, lane):
    have, paths = live.gui(mru_fixtures(live.folder))
    time.sleep(2.5)  # the Start page connects to the list 2 s after it is built
    shown = live.gui(start_open)
    if not lane.check(have and shown, "fixture: recent files added, Start page open", "%s %s" % (have, shown)):
        return
    now = time.time()
    for p in paths:
        os.utime(p, (now, now))
    cold = live.gui(reload_ms)
    warm = live.gui(reload_ms)
    lane.note("BUG-3301 reload: cold %.1f ms, warm %.1f ms" % (cold, warm))
    lane.check(warm < 0.3 * cold, "BUG-3301: a reload with unchanged files costs under 0.3 x a cold one",
               "cold %.1f ms warm %.1f ms" % (cold, warm))


def scenario(live, lane):
    # BUG-3053 first: a fresh document, no view object made yet. Each part records its own FAIL and the next runs.
    for label, part in (("BUG-3053", part_3053), ("BUG-3505", part_3505), ("BUG-3499", part_3499),
                        ("BUG-3061", part_3061), ("BUG-3301", part_3301)):
        guarded(lane, label, lambda part=part: part(live, lane))


L.run(scenario, "w7x28_rows_p24_gui_check", timeout=900)
