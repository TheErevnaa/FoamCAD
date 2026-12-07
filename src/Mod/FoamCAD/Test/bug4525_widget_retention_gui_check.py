# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 1500 s -- BUG-4525: sketch, docs and mix run 20 reps each (about 10 s and 20 s a rep), enough
# to pass one purge of Qt's pixmap-cursor cache, so their GDI/USER verdict can tell that bounded cache from a leak.
"""BUG-4525: top-level widgets, GDI/USER objects and threads retained by repeated GUI work in one session.

The B392 soak on ERE-3 (r31) grew about 120 top-level widgets a round (193 -> 912 in 6 rounds), GDI 48 -> 157,
USER 79 -> 161, and closing the documents did not free them.  A round there was four scenarios; this check runs
each one on its own, so a growing count is pinned to the scenario that leaves it behind:

  sketch     a sketch document, Sketcher Point (4 clicks), Dimension and Radius tools in the 3D view, close
  workbench  Surface workbench and back to the home workbench
  customize  Tools > Customize: open, page through 5 pages, close
  docs       new document, edit, undo/redo, save, close, reopen, edit, save; rolling pool of 3 open documents
  mix        one B392 round: all four in a row

Each scenario runs B4525_WARMUP reps (default 3: caches, first-use widgets, the docs pool filling up), then
B4525_REPS reps (default 6; sketch, docs and mix B4525_LONG_REPS, default 20).  After each rep: processEvents + DeferredDelete flush + gc, then a sample of
the top-level widgets through Test/_qt_live (count and a class/objectName histogram), GetGuiResources GDI/USER, the thread
count, the QObject count under the top-level widgets, gc objects and private bytes.

Verdict per scenario, growth per rep after the warm-up (last sample minus the first post-warm-up sample, divided
by the reps between them): top-level widgets <= 1, GDI <= 2, USER <= 2; threads plateau (last <= first + 2).
GDI/USER, one exception: Qt's Windows pixmap-cursor cache keeps each new pixmap cursor (3 GDI + 1 USER; Sketcher
draws a fresh one at every tool start) until it holds about 50, then drops every cursor but the current one
(qwindowscursor.cpp, QTBUG-43515; lane M probe: +3/+1 a cursor, back to the start at the 50th). So GDI/USER also
pass when the series shows that purge (a fall of at least 60 GDI between two reps) and never rose more than
CURSOR_CACHE_GDI / CURSOR_CACHE_USER over the post-warm-up start: bounded, not retained.
Classes that grew are printed with their count change, so a FAIL names what accumulates.

Env: B4525_WARMUP, B4525_REPS, B4525_LONG_REPS, B4525_SCENARIOS (comma list, default all five), B4525_OUT (JSON record).
"""
import ctypes
import gc
import json
import math
import os
import sys
import tempfile
import time
import traceback
from collections import Counter
from ctypes import wintypes
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _qt_live  # noqa: E402  BUG-4533

WARMUP = int(os.environ.get("B4525_WARMUP", "3"))
REPS = int(os.environ.get("B4525_REPS", "6"))
LONG_REPS = int(os.environ.get("B4525_LONG_REPS", "20"))
LONG = ("sketch", "docs", "mix")  # docs: its USER count rises for ~8 reps, then plateaus (lane M probe2)
SCENARIOS = [s for s in os.environ.get("B4525_SCENARIOS", "sketch,workbench,customize,docs,mix").split(",") if s]
OUT = os.environ.get("B4525_OUT")
WORK = Path(tempfile.mkdtemp(prefix="b4525-"))
HOME_WB = os.environ.get("FOAMCAD_GUI_WORKBENCH", "FoamCADModel")
BAR_WIDGETS, BAR_GDI, BAR_USER, BAR_THREADS = 1.0, 2.0, 2.0, 2
CURSOR_CACHE_GDI, CURSOR_CACHE_USER, PURGE_DROP_GDI = 51 * 3 + 10, 51 + 10, 60
Q = QtCore.Qt


def top_widgets():
    return _qt_live.top_level_widgets()  # BUG-4533: the shared stale-wrapper repair


failed = []
passed = [0]


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + str(detail)[:600] if detail else ""), flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


# ---------------------------------------------------------------- resources
class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("pf", wintypes.DWORD), ("peak", ctypes.c_size_t), ("ws", ctypes.c_size_t),
                ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t), ("e", ctypes.c_size_t)]


class _TE32(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("tid", wintypes.DWORD),
                ("owner", wintypes.DWORD), ("pri", wintypes.LONG), ("dpri", wintypes.LONG), ("flags", wintypes.DWORD)]


_k = ctypes.WinDLL("kernel32", use_last_error=True)
_p = ctypes.WinDLL("psapi")
_u = ctypes.WinDLL("user32")
_k.GetCurrentProcess.restype = wintypes.HANDLE
_p.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
_u.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_TE32)]
_k.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_TE32)]
_k.CloseHandle.argtypes = [wintypes.HANDLE]
PID = os.getpid()


def thread_count():
    snap = _k.CreateToolhelp32Snapshot(0x4, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return -1
    n = 0
    try:
        te = _TE32()
        te.size = ctypes.sizeof(te)
        ok = _k.Thread32First(snap, ctypes.byref(te))
        while ok:
            if te.owner == PID:
                n += 1
            ok = _k.Thread32Next(snap, ctypes.byref(te))
    finally:
        _k.CloseHandle(snap)
    return n


_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def hwnd_count():
    """Native windows of this process (top-level and their children): the HWND part of the USER count."""
    n = [0]

    def child(h, _l):
        n[0] += 1
        return True

    def top(h, _l):
        pid = wintypes.DWORD()
        _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == PID:
            n[0] += 1
            _u.EnumChildWindows(h, cb_child, 0)
        return True

    cb_child, cb_top = _ENUM(child), _ENUM(top)
    _u.EnumWindows(cb_top, 0)
    return n[0]


def flush():
    app = QtWidgets.QApplication.instance()
    for _ in range(3):
        for _ in range(5):
            app.processEvents()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        gc.collect()
        QtTest.QTest.qWait(150)
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)


def widget_key(w):
    return "%s/%s" % (w.metaObject().className(), w.objectName())


def sample():
    flush()
    tops = top_widgets()
    hist = Counter(widget_key(w) for w in tops)
    qobjects = len(tops)
    for w in tops:
        try:
            qobjects += len(w.findChildren(QtCore.QObject))
        except RuntimeError:
            pass
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    me = _k.GetCurrentProcess()
    _p.GetProcessMemoryInfo(me, ctypes.byref(pmc), pmc.cb)
    return {"top": len(tops), "gdi": _u.GetGuiResources(me, 0), "user": _u.GetGuiResources(me, 1),
            "threads": thread_count(), "hwnd": hwnd_count(), "qobjects": qobjects, "py": len(gc.get_objects()),
            "private_mib": round(pmc.pagefile / 1048576.0, 1), "docs": len(App.listDocuments()), "hist": dict(hist)}


def describe_new(before_ids):
    """The top-level widgets that were not there at the baseline: class, objectName, title, visible, attributes."""
    out = []
    for w in top_widgets():
        if id(w) in before_ids:
            continue
        try:
            extra = ""
            if isinstance(w, QtWidgets.QMenu):
                chain, p = [], w.parent()
                while p is not None and len(chain) < 4:
                    chain.append("%s/%s" % (p.metaObject().className(), p.objectName()))
                    p = p.parent()
                users = [o.metaObject().className() for o in w.menuAction().associatedObjects()]
                extra = " menu=%r actions=%d parents=%s shown-in=%s" % (
                    w.title(), len(w.actions()), ">".join(chain) or "-", ",".join(users) or "-")
            out.append("%s title=%r visible=%s delOnClose=%s%s" % (
                widget_key(w), w.windowTitle()[:40], w.isVisible(),
                w.testAttribute(Q.WA_DeleteOnClose), extra))
        except RuntimeError:
            pass
    return out


# ---------------------------------------------------------------- GUI helpers (the B392 soak's drivers)
def qwait(ms):
    QtTest.QTest.qWait(int(ms))


def reap_modal():
    m = QtWidgets.QApplication.activeModalWidget()
    if m is None:
        return
    try:
        (m.reject if hasattr(m, "reject") else m.close)()
    except Exception:  # noqa: BLE001
        pass


def viewport_of(view):
    return view.graphicsView().viewport()


def screen_point(view, vp, p):
    cx, cy = view.getPointOnScreen(p)
    ratio = vp.devicePixelRatioF()
    return QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))


def click(vp, pt, wait=250):
    QtTest.QTest.mouseMove(vp, pt)
    qwait(80)
    QtTest.QTest.mouseClick(vp, Q.LeftButton, Q.NoModifier, pt)
    qwait(wait)


def esc(vp, n=2):
    for _ in range(n):
        QtTest.QTest.keyClick(vp, Q.Key_Escape)
        qwait(200)


def leave_edit(doc_name):
    try:
        g = Gui.getDocument(doc_name)
        if g.getInEdit() is not None:
            g.resetEdit()
    except Exception:  # noqa: BLE001
        pass


def close_doc(name):
    try:
        leave_edit(name)
        if name in App.listDocuments():
            App.closeDocument(name)
    except Exception:  # noqa: BLE001
        pass


def customize_dialogs():
    return [w for w in top_widgets()
            if w.metaObject().className() == "Gui::Dialog::DlgCustomizeImp" and w.isVisible()]


def surface_workbench():
    names = Gui.listWorkbenches()
    for want in ("SurfaceWorkbench", "Surface", "AdvancedSurface"):
        if want in names:
            return want
    for n in sorted(names):
        if "surface" in n.lower():
            return n
    return None


def activate(name):
    Gui.activateWorkbench(name)
    for _ in range(10):
        QtWidgets.QApplication.processEvents()
    qwait(500)


def value_box_enter(text):
    win = Gui.getMainWindow()
    boxes = [w for w in win.findChildren(QtWidgets.QLineEdit)
             if w.objectName().startswith("FoamCADSketchValue") and w.isVisible()]
    target = boxes[-1] if boxes else None
    if target is not None:
        QtTest.QTest.mouseClick(target, Q.LeftButton, Q.NoModifier, target.rect().center())
        qwait(150)
    fw = target or QtWidgets.QApplication.focusWidget()
    if isinstance(fw, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox)):
        QtTest.QTest.keyClick(fw, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(fw, text)
        qwait(150)
        QtTest.QTest.keyClick(fw, Q.Key_Return)
        qwait(400)
        return len(boxes) or 1
    return 0


# ---------------------------------------------------------------- scenarios
POOL = []
COUNTER = [0]


def scen_sketch(i):
    import Part
    V = App.Vector
    COUNTER[0] += 1
    doc = App.newDocument("B4525Sk%d" % COUNTER[0])
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    qwait(400)
    sk = doc.addObject("Sketcher::SketchObject", "Sketch")
    for a, b in (((-30, -15), (30, -15)), ((30, -15), (30, 15)), ((30, 15), (-30, 15)), ((-30, 15), (-30, -15))):
        sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
    sk.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 8), False)
    doc.recompute()
    g = Gui.getDocument(doc.Name)
    g.setEdit(sk.Name)
    qwait(600)
    view = g.ActiveView
    view.viewTop()
    view.fitAll()
    qwait(500)
    vp = viewport_of(view)
    P = lambda x, y: screen_point(view, vp, V(x, y, 0))  # noqa: E731
    out = {}
    Gui.runCommand("Sketcher_CreatePoint")
    qwait(400)
    for x, y in ((-20, 5), (-10, -8), (15, 8), (22, -5)):
        click(vp, P(x, y))
    esc(vp)
    out["points"] = len(sk.Geometry) - 5
    Gui.runCommand("Sketcher_Dimension")
    qwait(400)
    click(vp, P(0, -15))
    click(vp, P(0, -24), 500)
    value_box_enter(str(55 + i % 5))
    esc(vp)
    c0 = len(sk.Constraints)
    Gui.runCommand("Sketcher_ConstrainRadius")
    qwait(400)
    click(vp, P(8 * math.cos(0.7), 8 * math.sin(0.7)))
    click(vp, P(14, 14), 500)
    value_box_enter(str(7 + i % 3))
    esc(vp)
    if len(sk.Constraints) - c0 <= 0:
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, sk.Name, "Edge5")
        Gui.runCommand("Sketcher_ConstrainRadius")
        qwait(600)
        value_box_enter(str(7 + i % 3))
        esc(vp)
    out["constraints"] = len(sk.Constraints)
    close_doc(doc.Name)
    qwait(300)
    return out


def scen_workbench(i):
    wb = surface_workbench()
    if wb is None:
        raise RuntimeError("no surface workbench")
    activate(wb)
    qwait(600)
    activate(HOME_WB)
    return {"workbench": wb}


def scen_customize(i):
    Gui.runCommand("Std_DlgCustomize")
    qwait(700)
    dlgs = customize_dialogs()
    pages = 0
    if dlgs:
        try:
            # isinstance, not "is not None": PySide can hand back a stale wrapper of another type (a QWidgetItem
            # once freed at the same address) for model(); such a view is skipped (after2, lane M)
            views = [v for v in dlgs[0].findChildren(QtWidgets.QAbstractItemView)
                     if _qt_live.view_model(v) is not None
                     and _qt_live.view_model(v).rowCount() > 1
                     and v.isVisible()]
            if views:
                model = _qt_live.view_model(views[0])
                for row in range(min(model.rowCount(), 5)):
                    views[0].setCurrentIndex(model.index(row, 0))
                    qwait(350)
                    pages += 1
        finally:
            dlgs[0].close()  # always: a dialog left open would turn every later rep into a no-op
            qwait(500)
    return {"opened": len(dlgs), "pages": pages, "still_open": len(customize_dialogs())}


def scen_docs(i):
    import Part  # noqa: F401
    COUNTER[0] += 1
    n = COUNTER[0]
    d = App.newDocument("B4525D%d" % n)
    App.setActiveDocument(d.Name)
    Gui.setActiveDocument(d.Name)
    qwait(300)
    box = d.addObject("Part::Box", "Box")
    cyl = d.addObject("Part::Cylinder", "Cyl")
    d.recompute()
    try:
        Gui.getDocument(d.Name).ActiveView.fitAll()
    except Exception:  # noqa: BLE001
        pass
    qwait(300)
    box.Length = 10 + n % 7
    cyl.Radius = 3 + n % 4
    d.recompute()
    box.Height = 12
    d.recompute()
    d.undo()
    d.redo()
    path = str(WORK / ("b4525_%d.FCStd" % n))  # never the file of a document still open in the pool
    d.saveAs(path)
    App.closeDocument(d.Name)
    qwait(300)
    d2 = App.openDocument(path)
    qwait(400)
    d2.getObject("Box").Width = 9 + n % 5
    d2.recompute()
    d2.save()
    POOL.append(d2.Name)
    while len(POOL) > 3:
        close_doc(POOL.pop(0))
    qwait(300)
    return {"pool": len(POOL)}


def scen_mix(i):
    return {"sketch": scen_sketch(i), "workbench": scen_workbench(i), "customize": scen_customize(i),
            "docs": scen_docs(i)}


SCEN = {"sketch": scen_sketch, "workbench": scen_workbench, "customize": scen_customize, "docs": scen_docs,
        "mix": scen_mix}


def gui_verdict(series, base, key, bar, cap):
    """(ok, how): growth per rep <= bar, or the cursor cache's bounded saw-tooth (a purge seen, rise <= cap)."""
    reps = len(series) - 1
    per = (series[-1] - base) / float(reps)
    if per <= bar:
        return True, "%.2f/rep" % per
    purged = any(a - b >= (PURGE_DROP_GDI if key == "gdi" else PURGE_DROP_GDI // 3) for a, b in zip(series, series[1:]))
    rise = max(series) - base
    return purged and rise <= cap, "%.2f/rep, purge seen=%s, max rise %d (cap %d)" % (per, purged, rise, cap)


def run_scenario(name):
    fn = SCEN[name]
    reps = LONG_REPS if name in LONG else REPS
    errors = []
    for i in range(WARMUP):
        try:
            fn(i)
        except Exception as exc:  # noqa: BLE001
            errors.append("warm-up %d: %s" % (i, exc))
            traceback.print_exc()
    base = sample()
    base_ids = {id(w) for w in top_widgets()}
    keep = list(top_widgets())  # keeps ids unique while we compare
    samples = [base]
    results = []
    for i in range(WARMUP, WARMUP + reps):
        try:
            results.append(fn(i))
        except Exception as exc:  # noqa: BLE001
            errors.append("rep %d: %s" % (i, exc))
            traceback.print_exc()
        samples.append(sample())
        s = samples[-1]
        print("[INFO] %s rep %d: top=%d gdi=%d user=%d hwnd=%d threads=%d qobj=%d py=%d priv=%.0f docs=%d" % (
            name, i, s["top"], s["gdi"], s["user"], s["hwnd"], s["threads"], s["qobjects"], s["py"], s["private_mib"],
            s["docs"]), flush=True)
    last = samples[-1]
    per = lambda key: (last[key] - base[key]) / float(reps)  # noqa: E731
    grown = Counter(last["hist"])
    grown.subtract(Counter(base["hist"]))
    grew = {k: v for k, v in grown.items() if v}
    new = describe_new(base_ids)
    del keep
    rec = {"scenario": name, "warmup": WARMUP, "reps": reps, "base": {k: v for k, v in base.items() if k != "hist"},
           "samples": [{k: v for k, v in s.items() if k != "hist"} for s in samples],
           "per_rep": {k: round(per(k), 2) for k in ("top", "gdi", "user", "hwnd", "threads", "qobjects", "py",
                                                      "private_mib")},
           "classes_grown": grew, "new_widgets": Counter(new).most_common(40), "errors": errors, "results": results[-1:]}
    print("[INFO] %s per rep: %s" % (name, rec["per_rep"]), flush=True)
    if grew:
        print("[INFO] %s classes grown over %d reps: %s" % (name, reps, sorted(grew.items(), key=lambda kv: -kv[1])),
              flush=True)
    for line, n in Counter(new).most_common(15):
        print("[INFO]   new x%d: %s" % (n, line), flush=True)
    check("BUG-4525 %s: no error in the scenario" % name, not errors, errors[:3])
    check("BUG-4525 %s: top-level widgets per rep %.2f (bar <= %.0f)" % (name, per("top"), BAR_WIDGETS),
          per("top") <= BAR_WIDGETS, grew)
    gdi_ok, gdi_how = gui_verdict([x["gdi"] for x in samples], base["gdi"], "gdi", BAR_GDI, CURSOR_CACHE_GDI)
    user_ok, user_how = gui_verdict([x["user"] for x in samples], base["user"], "user", BAR_USER, CURSOR_CACHE_USER)
    check("BUG-4525 %s: GDI %s, USER %s (bar <= %.0f/rep or the bounded cursor cache)" % (
        name, gdi_how, user_how, BAR_GDI), gdi_ok and user_ok, [(x["gdi"], x["user"]) for x in samples])
    threads, how = last["threads"], ""
    if threads > base["threads"] + BAR_THREADS:
        # pool workers (QThreadPool expiry 30 s, the Windows thread pool) end on their own when idle; only threads
        # still there after an idle pause are retained (lane M soak2: 83 -> 87 over 26 rounds, 83 after cleanup)
        qwait(40000)
        threads, how = thread_count(), ", after 40 s idle"
    check("BUG-4525 %s: threads plateau (%d -> %d%s, bar +%d)" % (name, base["threads"], threads, how, BAR_THREADS),
          threads <= base["threads"] + BAR_THREADS)
    return rec


def main():
    reaper = QtCore.QTimer()
    reaper.setInterval(400)
    reaper.timeout.connect(reap_modal)
    reaper.start()
    records = {"start": {k: v for k, v in sample().items() if k != "hist"}, "scenarios": []}
    try:
        if not Gui.activeWorkbench().name() == HOME_WB:
            activate(HOME_WB)
    except Exception:  # noqa: BLE001
        pass
    print("[INFO] start: %s" % records["start"], flush=True)
    for name in SCENARIOS:
        if name not in SCEN:
            check("BUG-4525 unknown scenario %r" % name, False)
            continue
        records["scenarios"].append(run_scenario(name))
        for n in list(POOL):
            close_doc(n)
        POOL.clear()
    reaper.stop()
    if OUT:
        Path(OUT).write_text(json.dumps(records, indent=1, default=str), encoding="utf-8")
    print("BUG-4525 WIDGET RETENTION: %d pass, %d fail" % (passed[0], len(failed)), flush=True)
    return 0 if not failed else 1


main()
