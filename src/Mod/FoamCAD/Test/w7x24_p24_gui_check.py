# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X24 live check, through the GUI.

- BUG-2248: the application pool's foamcad-sched-* folder names this process; a stale folder of a gone process
  (and an old legacy one) is swept, a live one is kept; the run script checks after exit that the POOLROOT printed
  here is gone (JobHost.shutdown now waits for the delete).

Parts are chosen with W7X24_PARTS (comma list of part names; default all).
Run: python Distribution/gui_slot.py <lane> --script Test/w7x24_p24_gui_check.py --json <out>
"""

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import FoamApp as App  # noqa: E402,F401
import p24_live as L  # noqa: E402


def text(v, n=500):
    return json.dumps(v, ensure_ascii=False, default=str)[:n]


def wait_for(cond, seconds=10.0, step=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return cond()


def errors(reply):
    return text(reply.get("errors") if isinstance(reply, dict) else reply, 700)


# ------------------------------------------------------------------ BUG-2248
def sched_root(live, lane):
    import subprocess
    from Host import worker_pool as wp

    ok, r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="SchedBox", length=live.mm(5), width=live.mm(5),
                    height=live.mm(5))
    lane.check(ok, "BUG-2248: a scheduled op ran", errors(r))

    def root():
        from Gui import job_host
        pool = job_host.host().pool
        return str(pool.root) if pool is not None else ""
    path = L.on_gui(root)
    name = os.path.basename(path)
    lane.check(name.startswith(wp.root_prefix()) and os.path.isdir(path),
               "BUG-2248: the pool folder names this process and exists while FoamCAD runs", path)
    print("POOLROOT %s" % path, flush=True)
    temp = tempfile.gettempdir()
    child = subprocess.Popen(["cmd", "/c", "exit"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    child.wait()
    dead = os.path.join(temp, "%s%d-w7x24" % (wp.ROOT_PREFIX, child.pid))
    legacy = os.path.join(temp, wp.ROOT_PREFIX + "w7x24legacy")
    for folder in (dead, legacy):
        os.makedirs(os.path.join(folder, "pw-p0", "tmp"), exist_ok=True)
        with open(os.path.join(folder, "budget.sqlite"), "wb") as f:
            f.write(b"x")
    stamp = time.time() - 2 * wp.LEGACY_MIN_AGE
    os.utime(legacy, (stamp, stamp))
    counts = wp.sweep_stale_roots(temp)
    lane.check(not os.path.exists(dead) and not os.path.exists(legacy) and os.path.isdir(path),
               "BUG-2248: the startup sweep removes a gone owner's folder and an old legacy one, keeps ours",
               "dead %s legacy %s ours %s counts %s" % (os.path.exists(dead), os.path.exists(legacy),
                                                       os.path.isdir(path), counts))


# ------------------------------------------------------------------ BUG-2763
def face_pixel(doc, obj_name, face, centre):
    """A logical viewport pixel (origin top-left, as input_pointer takes it) whose pick is *obj_name.face*, found
    near the projected *centre* with the view's own pick (getObjectInfo: device px, origin bottom-left); the pixel's
    neighbours one pick radius away must name the same face (a click prefers an edge within the radius)."""
    import FoamApp
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    width, height = view.getSize()
    ratio = view.graphicsView().viewport().devicePixelRatioF()
    cx, cy = view.getPointOnScreen(FoamApp.Vector(*centre))
    margin = int(FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetFloat("PickRadius", 5.0)) + 3

    def hit(x, y):
        info = view.getObjectInfo((int(x), int(y))) or {}
        return str(info.get("Object", "")) == obj_name and str(info.get("Component", "")) == face
    for r in range(0, 60, 4):
        for dx in range(-r, r + 1, 4):
            for dy in (-r, r) if abs(dx) != r else range(-r, r + 1, 4):
                x, y = int(cx + dx), int(cy + dy)
                if 0 < x < width and 0 < y < height and all(hit(x + a, y + b) for a in (-margin, 0, margin)
                                                           for b in (-margin, 0, margin)):
                    return [round(x / ratio), round((height - y - 1) / ratio)]
    return None


def zmax(live, name):
    """The top of the visible body *name* became (a direct edit may replace it by a result object)."""
    def top(d):
        import FoamGui
        shown = [o for o in d.Objects if o.Name != "UTgt" and hasattr(o, "Shape") and not o.Shape.isNull()
                 and o.Shape.Solids and FoamGui.getDocument(d.Name).getObject(o.Name).Visibility]
        return round(max(o.Shape.BoundBox.ZMax for o in shown), 4) if shown else None
    return live.gui(top)


def wait_undo(live, target, seconds=30.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        n = live.undo() or 0
        if n >= target:
            return n
        time.sleep(0.3)
    return live.undo() or 0


def open_up_to(live):
    live.esc_to_idle()
    live.select("UBase.Face6")
    live.open_tool("FoamCAD_DirectPullUpTo", wait_ms=2000)
    wait_for(lambda: live.field("up_to"), 10)


def pull_up_to(live, lane):
    live.feature("UBase", lambda Part, V: Part.makeBox(10, 10, 10, V(0, 0, 0)))
    live.feature("UTgt", lambda Part, V: Part.makeBox(10, 10, 10, V(40, 0, 30)))
    live.c.tool("view_set", camera="iso", fit="all")
    face = live.gui(lambda d: next("Face%d" % (i + 1) for i, f in enumerate(d.getObject("UTgt").Shape.Faces)
                                   if abs(f.CenterOfMass.z - 30) < 1e-6))
    # typed, invalid: marked on the field, Done refused, nothing changes
    open_up_to(live)
    lane.check((live.field("up_to") or {}).get("enabled") is not False and live.field("up_to") is not None,
               "BUG-2763: Pull Up To opens with its Up to box", text(live.field("up_to")))
    u0 = live.undo() or 0
    live.set_field("up_to", "Nope.Face1", then="Tab", verify=False)
    time.sleep(0.5)
    left = live.panel()
    after_tab = text(left.get("messages"), 600)
    lane.note("after Tab: focus %s, messages %s" % (text(live.ui().get("focus"), 200), after_tab))
    live.commit("Done", wait_ms=2000)
    time.sleep(1.0)
    after_done = text(live.panel().get("messages"), 600)
    lane.check("no object named Nope" in after_tab,
               "BUG-2763: leaving the Up to box with a reference to nothing marks the field with why", after_tab)
    lane.check((live.undo() or 0) == u0 and zmax(live, "UBase") == 10.0 and "no object named Nope" in after_done,
               "BUG-2763: Done with that reference applies nothing and keeps the reason on the field",
               "undo %s -> %s, zmax %s, messages %s" % (u0, live.undo(), zmax(live, "UBase"), after_done))
    live.esc_to_idle()
    # typed, valid: one undo step, the top face reaches the target face
    open_up_to(live)
    u0 = live.undo() or 0
    live.set_field("up_to", "UTgt.%s" % face, then="Tab")
    shown = (live.field("up_to") or {}).get("value")
    live.commit("Done", wait_ms=3000)
    u1 = wait_undo(live, u0 + 1)
    z = zmax(live, "UBase")
    lane.check(shown == "UTgt.%s" % face and u1 == u0 + 1 and abs(z - 30.0) < 1e-6,
               "BUG-2763: Up to typed (UTgt.%s), Done: one undo step, the face pulled up to z=30" % face,
               "shown %r, undo %s -> %s, zmax %s" % (shown, u0, u1, z))
    live.esc_to_idle()
    live.keys("Ctrl+Z", wait_ms=1500)
    wait_for(lambda: zmax(live, "UBase") == 10.0, 15)
    # picked in the view: Pick arms the box, a click on the target face fills it, Done commits
    open_up_to(live)
    u0 = live.undo() or 0
    px = live.gui(lambda d: face_pixel(d, "UTgt", face, (45, 5, 30)))
    if px is None:
        live.c.tool("view_set", camera="bottom", fit="all")
        time.sleep(0.8)
        px = live.gui(lambda d: face_pixel(d, "UTgt", face, (45, 5, 30)))
    live.ptr(action="click", widget="FoamCADPickButton_up_to", wait_ms=500)
    if px is not None:
        live.ptr(action="click", point=px, wait_ms=1200)
    picked = wait_for(lambda: (live.field("up_to") or {}).get("value"), 5)
    live.commit("Done", wait_ms=3000)
    u1 = wait_undo(live, u0 + 1)
    z = zmax(live, "UBase")
    lane.check(picked == "UTgt.%s" % face and u1 == u0 + 1 and abs(z - 30.0) < 1e-6,
               "BUG-2763: Up to picked in the view (click on UTgt.%s), Done: one undo step, pulled to z=30" % face,
               "pixel %s, box %r, undo %s -> %s, zmax %s" % (px, picked, u0, u1, z))
    live.esc_to_idle()


PARTS = (pull_up_to, sched_root)


def scenario(live, lane):
    want = {p.strip() for p in os.environ.get("W7X24_PARTS", "").split(",") if p.strip()}
    for part in PARTS:
        if want and part.__name__ not in want:
            continue
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failed check, the rest still run
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))


def quit_path():
    """BUG-2248: the real quit path. gui_evidence ends the process with TerminateProcess (no aboutToQuit), so the
    check emits aboutToQuit itself once the scenario is over: the agent shutdown stops the pools and JobHost.shutdown
    must leave the folder deleted when it returns."""
    from PySide6 import QtWidgets
    from Gui import job_host
    host = job_host._HOST[0]
    pool = host.pool if host is not None else None
    if pool is None:
        print("[FAIL] BUG-2248 quit path: no application pool to stop", flush=True)
        return
    root = str(pool.root)
    t0 = time.perf_counter()
    QtWidgets.QApplication.instance().aboutToQuit.emit()
    ms = (time.perf_counter() - t0) * 1000.0
    gone = not os.path.exists(root)
    print("[%s] BUG-2248 quit path: aboutToQuit returned in %.0f ms and the pool folder is %s -- %s"
          % ("PASS" if gone else "FAIL", ms, "gone" if gone else "still there", root), flush=True)


_LANE = L.run(scenario, "w7x24", timeout=1500)
if not os.environ.get("W7X24_PARTS") or "sched_root" in os.environ.get("W7X24_PARTS", ""):
    quit_path()
