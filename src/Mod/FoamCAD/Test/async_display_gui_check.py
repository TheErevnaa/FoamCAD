# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P4 gates G1 (GUI blocking), G3 (parity), G4 (cancellation), G5 (thread safety) for the asynchronous
display of big shapes (Part/Gui/DisplayApplyQueue.cpp, ViewProviderPartExt::updateVisual).

Run through Distribution/gui_evidence.py, with the stall threshold the gate uses:

    FOAMCAD_GUI_STALL_MS=16 python Distribution/gui_evidence.py --script Test/async_display_gui_check.py

Shapes: the pavilion cut result (N:/FoamCAD/scratch/responsive_fixtures/pavilion.result.brep, 2353 faces) and a
900-hole plate built here. FOAMCAD_ASYNC_ROUNDS (default 3) sets the G5 rounds, FOAMCAD_ASYNC_FIXTURES a comma list
(pavilion,plate900) to run fewer. The mesh is read back from the view provider's Coin nodes.
BUG-4471: G1d spins the view (the navigation's own spin, so the view is "moving") over the drawn mesh: longest turn
<= 50 ms, the moving mesh drew, and at rest the frame is identical to before. FOAMCAD_MOVING_TRIANGLES sets
Mod/Part/MovingMeshTriangles for the run (0 = no moving meshes, the "before" picture).
FOAMCAD_RESPONSIVE_FIXTURES names another folder holding pavilion.result.brep (ERE-3: C:/N/FoamCAD/scratch/...).
BUG-4452: a missing pavilion file is a [FAIL] that names the path; the plate900 gates still run.
BUG-2226/4471 (lane H): G1e draws the shown mesh as vertex arrays and per corner (PartGui.setFaceArrays): 0 pixels
differ, and the render pass while turning is printed both ways.
BUG-4490: the longest GUI turn of a window is at least its longest render pass (stall events only exist past
interval + threshold); G1d also checks that the heartbeat ran.
"""
import json
import math
import os
import struct
import time

import FoamApp
import FoamGui
import Part
import PartGui
from PySide6 import QtCore, QtWidgets

from Gui import stall_monitor

PART = "User parameter:BaseApp/Preferences/Mod/Part"
FIXTURES = os.environ.get("FOAMCAD_RESPONSIVE_FIXTURES", r"N:\FoamCAD\scratch\responsive_fixtures")
BLOCK_LIMIT_MS = 50.0       # G1: longest single GUI turn in a display window
SLOW_TURN_RATIO = 0.01      # G1: share of heartbeat ticks that are stalls (threshold 16 ms => p99 <= 16 ms)
SLICE_LIMIT_MS = 10.0       # G1: apply slice = 8 ms budget + timer jitter
# W7-X30b: a turn is judged on the GUI thread's own CPU time over it (stall_monitor event "cpu_ms"). A turn of real
# work (meshing, adopting, freeing, painting) spends 85-97 % of its wall time on CPU; one lost to load or to a GL
# driver wait (a view's context created or destroyed: 170-200 ms at 12-25 %) spends far less. Wall times are printed.

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is None


def stats():
    return PartGui.displayStats()


def settle(timeout=180.0):
    """Pump until the display queue is empty (builds finished and applied).

    W7-X24 (BUG-2226 G3): `displayStats()["pending"]` is building + queued only; triangulations still being handed
    to the document shapes (the adopt queue) are not in it, so a gate could start while the previous gate's adoption
    was still running and count it ("adopted 4 -> 6"). `whenDisplayIdle` waits for the adopt queue too."""
    idle = []
    ok = pump(timeout, lambda: stats()["pending"] == 0)
    PartGui.whenDisplayIdle(lambda: idle.append(True))
    ok = pump(timeout, lambda: bool(idle)) and ok
    pump(0.05)
    return ok


def plate(holes, pitch=38):
    base = Part.makeBox(holes * pitch + 40, holes * pitch + 40, 20)
    tools = [Part.makeCylinder(4, 40, FoamApp.Vector(20 + pitch * i, 20 + pitch * j, -10))
             for i in range(holes) for j in range(holes)]
    return base.cut(Part.makeCompound(tools))


def fixture_file(name):
    """The file a fixture is read from, or None when the check builds it (plate900)."""
    return os.path.join(FIXTURES, "pavilion.result.brep") if name == "pavilion" else None


def load_fixture(name):
    if name == "pavilion":
        return Part.read(fixture_file(name))
    return plate(30)


def hidden_feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.ViewObject.Visibility = False
    obj.Shape = shape
    FoamGui.updateGui()
    return obj


def find(obj, type_name):
    from pivy import coin
    search = coin.SoSearchAction()
    search.setType(coin.SoType.fromName(type_name))
    search.setInterest(coin.SoSearchAction.FIRST)
    search.apply(obj.ViewObject.RootNode)
    path = search.getPath()
    return None if path is None else path.getTail()


def drawn(obj):
    """The arrays the view provider's Coin nodes hold now."""
    faces, coords, norm = find(obj, "SoBrepFaceSet"), find(obj, "SoCoordinate3"), find(obj, "SoNormal")
    lines, points = find(obj, "SoBrepEdgeSet"), find(obj, "SoBrepPointSet")
    return {"faceIndex": list(faces.coordIndex.getValues()), "partIndex": list(faces.partIndex.getValues()),
            "lineIndex": list(lines.coordIndex.getValues()), "vertexStart": points.startIndex.getValue(),
            "coords": [c for v in coords.point.getValues(0) for c in v.getValue()],
            "normals": [c for v in norm.vector.getValues(0) for c in v.getValue()]}


def triangles(obj):
    faces = find(obj, "SoBrepFaceSet")
    return 0 if faces is None else len(faces.coordIndex.getValues()) // 4


def read_blob(data):
    n = struct.unpack_from("<5Q", data, 32)
    out, at = {"vertexStart": struct.unpack_from("<i", data, 8)[0]}, 72
    for key, count, code in zip(("coords", "normals", "faceIndex", "partIndex", "lineIndex"), n, "ffiii"):
        out[key] = list(struct.unpack_from("<%d%s" % (count, code), data, at))
        at += 4 * count
    return out


def max_diff(a, b):
    return max((abs(x - y) for x, y in zip(a, b)), default=0.0) if len(a) == len(b) else math.inf


class RenderStamp:
    """BUG-2226 attribution: each GL render pass of the active view's scene graph becomes a stall-monitor span
    "render" (a SoCallback at the head and one at the tail of the graph), so a stall names the draw itself, as
    opposed to the display pipeline (apply slices, adopt steps) or other GUI work. Attached for one window: objects
    added later would come after the tail node. Informational: the G1 bars are unchanged."""

    def __init__(self):
        self.root = self.head = self.tail = None
        self.t0 = None
        self.passes = []

    def attach(self):
        try:
            from pivy import coin
            root = FoamGui.ActiveDocument.ActiveView.getSceneGraph()
            self.head, self.tail = coin.SoCallback(), coin.SoCallback()
            self.head.setCallback(self._begin)
            self.tail.setCallback(self._end)
            root.insertChild(self.head, 0)
            root.addChild(self.tail)
            self.root = root
        except Exception:  # noqa: BLE001 - no 3D view (idle baseline before a document) / no pivy
            self.root = None
        return self

    def detach(self):
        if self.root is not None:
            for node in (self.head, self.tail):
                try:
                    self.root.removeChild(node)
                except Exception:  # noqa: BLE001 - the view closed first
                    pass
        self.root = None

    @staticmethod
    def _gl(action):
        from pivy import coin
        return action.isOfType(coin.SoGLRenderAction.getClassTypeId())

    def _begin(self, _data, action):
        if self._gl(action):
            self.t0 = time.perf_counter()

    def _end(self, _data, action):
        if self._gl(action) and self.t0 is not None:
            ms = (time.perf_counter() - self.t0) * 1000.0
            self.t0 = None
            self.passes.append(ms)
            stall_monitor.record("render", "coin", ms, "scene graph GL pass")


def render_share(event):
    """The part of a stall's wall time that a GL render pass of the scene graph covered (0..1)."""
    covered = sum(s.get("overlap_ms", 0.0) for s in event.get("stages", []) if s.get("stage") == "render")
    return min(1.0, covered / event["blocked_ms"]) if event.get("blocked_ms") else 0.0


class Window:
    """GUI turns between enter and exit, from the stall monitor (its clock is time.perf_counter)."""

    def __enter__(self):
        self.render = RenderStamp().attach()
        self.monitor = stall_monitor.active()
        self.t0 = time.perf_counter()
        PartGui.displayStats(True)  # reset the maxima: they belong to this window
        self.events0 = len(self.monitor.events) if self.monitor else 0
        self.ticks0 = self.monitor.ticks if self.monitor else 0
        return self

    def __exit__(self, *exc):
        self.t1 = time.perf_counter()
        self.render.detach()
        self.drained = getattr(self, "drained", self.t1)
        events = self.monitor.events[self.events0:] if self.monitor else []
        self.events = [e for e in events if e["at_s"] >= self.t0 - 0.05]
        self.ticks = max(1, (self.monitor.ticks - self.ticks0) if self.monitor else 1)
        self.max_block = max((e["blocked_ms"] for e in self.events), default=0.0)
        self.threshold = self.monitor.threshold_ms if self.monitor else 16.0
        self.has_cpu = all("cpu_ms" in e for e in self.events)
        # W7-X30b: the turn's own CPU time (wall when the monitor has no CPU clock). An event's cpu_ms covers the whole
        # heartbeat gap (the turn plus one 20 ms interval of other work), so it is capped at the turn's wall time.
        self.cpu = [min(e["blocked_ms"], e.get("cpu_ms", e["blocked_ms"])) for e in self.events]
        self.max_cpu = max(self.cpu, default=0.0)
        # BUG-4490: a stall event exists only when a heartbeat gap exceeds interval + threshold (36 ms at 16 ms), and
        # its size is the gap less one interval, so turns under that printed "longest GUI turn 0.0 ms" while render
        # passes of 3.8-22 ms ran. Every GL render pass is a GUI turn (or part of one) of at least its length, so the
        # longest pass is a floor for the longest turn, wall and CPU (the pass is the scene graph's traversal on this
        # thread). A gap still open at exit (a long turn whose tick had not run yet) counts for the wall time.
        self.longest_pass = max(self.render.passes, default=0.0)
        last = getattr(self.monitor, "_last", None) if self.monitor else None
        interval = getattr(self.monitor, "interval_ms", 20) if self.monitor else 20
        self.open_ms = max(0.0, (self.t1 - last) * 1000.0 - interval) if last is not None else 0.0
        self.max_block = max(self.max_block, self.longest_pass, self.open_ms if self.open_ms > self.threshold else 0.0)
        self.max_cpu = max(self.max_cpu, self.longest_pass)

    @property
    def ratio(self):
        return len(self.events) / self.ticks

    @property
    def cpu_ratio(self):
        """Ticks whose stall had over the threshold of GUI CPU time, as a share of all ticks."""
        return sum(1 for c in self.cpu if c > self.threshold) / self.ticks


def attribution_line(window):
    """BUG-2226: how many of the window's stalls (by the gate's CPU rule) a render pass mostly covered."""
    passes = window.render.passes
    over = [e for e, c in zip(window.events, window.cpu) if c > window.threshold]
    drawn = [e for e in over if render_share(e) >= 0.5]
    print("ASYNC   render passes %d (longest %.1f ms, over %.0f ms: %d); CPU stalls mostly inside a render pass: %d of %d"
          % (len(passes), max(passes, default=0.0), window.threshold,
             sum(1 for ms in passes if ms > window.threshold), len(drawn), len(over)), flush=True)


def judge(label, window, before=None):
    window.drained = LAST_DRAIN[0] if LAST_DRAIN[0] >= window.t0 else window.t1
    s = stats()
    print("ASYNC %s: %.2f s, max block %.1f ms, %d stalls / %d ticks (%.2f%%), max slice %.1f ms, "
          "max apply %.1f ms (cumulative after clear/fill/materials %s), max adopt step %.1f ms, slowest adopted face "
          "%.1f ms, worker stages %s%s" % (
              label, window.t1 - window.t0, window.max_block, len(window.events), window.ticks, 100 * window.ratio,
              s["max_slice_ms"], s["max_apply_ms"], [round(v, 1) for v in s["apply_stages_max_ms"]], s["max_adopt_step_ms"],
              s.get("max_adopt_face_ms", -1.0),
              json.dumps(s["stages_ms"], sort_keys=True),
              "" if before is None else ", before %s" % before), flush=True)
    for event in sorted(window.events, key=lambda e: -e["blocked_ms"])[:3]:
        print("ASYNC   stall %.1f ms (cpu %s ms) origin=%s stages=%s stack tail: %s" % (
            event["blocked_ms"], event.get("cpu_ms", "?"), event.get("origin"), [(x["stage"], x["overlap_ms"]) for x in event.get("stages", [])][:3],
            " | ".join(event.get("stack", "").splitlines()[-4:])[:400]), flush=True)
    print("ASYNC   stall start offsets in the window (s, of %.2f): %s; queue drained at %.2f s" % (
        window.t1 - window.t0, [round(e["at_s"] - window.t0, 2) for e in window.events][:12], window.drained - window.t0), flush=True)
    print("ASYNC   wall: longest turn %.1f ms, stalls %.2f%% of ticks; GUI CPU: longest turn %.1f ms, stalls %.2f%%%s; "
          "longest render pass %.1f ms, %d ticks"
          % (window.max_block, 100 * window.ratio, window.max_cpu, 100 * window.cpu_ratio,
             "" if window.has_cpu else " (no CPU clock: CPU = wall)", window.longest_pass, window.ticks), flush=True)
    attribution_line(window)
    check("%s: longest GUI turn %.1f ms CPU (%.1f ms wall) <= %.0f ms" % (
        label, window.max_cpu, window.max_block, BLOCK_LIMIT_MS), window.max_cpu <= BLOCK_LIMIT_MS)
    check("%s: stalls are %.2f%% of ticks by CPU (%.2f%% by wall) (<= %.0f%%)" % (
        label, 100 * window.cpu_ratio, 100 * window.ratio, 100 * SLOW_TURN_RATIO), window.cpu_ratio <= SLOW_TURN_RATIO)
    check("%s: apply slice %.1f ms <= %.0f ms" % (label, s["max_slice_ms"], SLICE_LIMIT_MS),
          s["max_slice_ms"] <= SLICE_LIMIT_MS)


def start_orbit():
    """A camera that turns 8 times a second, like a user dragging; returns the stop function."""
    try:
        view = FoamGui.ActiveDocument.ActiveView
        base = view.getCameraOrientation()
    except Exception as error:  # noqa: BLE001
        print("ASYNC orbit unavailable: %r" % error, flush=True)
        return lambda: None
    state = {"n": 0}

    def step():
        state["n"] += 1
        view.setCameraOrientation(base * FoamApp.Rotation(FoamApp.Vector(0, 0, 1), state["n"] * 3.0))

    timer = QtCore.QTimer()
    timer.timeout.connect(step)
    timer.start(125)
    return timer.stop


def moving_limit():
    return FoamApp.ParamGet(PART).GetInt("MovingMeshTriangles", 100000)


def frame_of(view):
    """The view's own frame at rest (glReadPixels of what is on screen, as Capture's GrabFramebuffer)."""
    view.redraw()
    pump(0.5)
    return view.getViewer().grabFramebuffer()


def differing_pixels(a, b):
    if a.size() != b.size():
        return -1
    if a == b:
        return 0
    da, db = bytes(a.constBits())[:a.sizeInBytes()], bytes(b.constBits())[:b.sizeInBytes()]
    return sum(1 for i in range(0, len(da), 4) if da[i:i + 4] != db[i:i + 4])


def gate_g1d(name, obj, applied_before):
    """BUG-4471: orbit over a drawn mesh while the view is moving (the navigation spin), then compare the frame at rest."""
    view = FoamGui.ActiveDocument.ActiveView
    count = triangles(obj)
    limit = moving_limit()
    big = 0 < limit < count
    if big:
        arrived = pump(180.0, lambda: stats().get("moving_applied", 0) > applied_before)
        check("G1d %s: the moving mesh of %d triangles arrived (MovingMeshTriangles %d)" % (name, count, limit), arrived)
    else:
        print("ASYNC G1d %s: %d triangles, MovingMeshTriangles %d: no moving mesh (full mesh while moving)"
              % (name, count, limit), flush=True)
    camera = view.getCamera()
    before = frame_of(view)
    draws0 = stats().get("moving_draws", 0)
    view.startAnimating(0.0, 0.0, 1.0, 1.0)
    try:
        pump(0.3)  # the first moving frames build the caches of the moving picture
        with Window() as w:
            pump(3.0)
    finally:
        view.stopAnimating()
    draws1 = stats().get("moving_draws", 0)
    print("ASYNC G1d %s spin: %.2f s, wall: longest turn %.1f ms, stalls %.2f%% of %d ticks; GUI CPU: longest turn %.1f ms "
          "(longest render pass %.1f ms); moving mesh passes %d" % (
              name, w.t1 - w.t0, w.max_block, 100 * w.ratio, w.ticks, w.max_cpu, w.longest_pass, draws1 - draws0),
          flush=True)
    attribution_line(w)
    # BUG-4490: with the heartbeat starved there are no stall events to read at all
    expected = (w.t1 - w.t0) * 1000.0 / (w.monitor.interval_ms if w.monitor else 20)
    check("G1d %s spin: the heartbeat ran (%d ticks of about %.0f)" % (name, w.ticks, expected), w.ticks >= expected / 2)
    check("G1d %s orbit while moving: longest GUI turn %.1f ms CPU (%.1f ms wall) <= %.0f ms"
          % (name, w.max_cpu, w.max_block, BLOCK_LIMIT_MS), w.max_cpu <= BLOCK_LIMIT_MS)
    if big and FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetBool("UseVBO", False):
        # BUG-4500: vertex buffers draw the full mesh while moving (SoBrepFaceSet::renderMoving keeps it there)
        print("ASYNC G1d %s: UseVBO on, the full mesh draws while moving (%d moving mesh passes, none expected)"
              % (name, draws1 - draws0), flush=True)
    elif big:
        check("G1d %s: the moving mesh drew while spinning (%d passes)" % (name, draws1 - draws0), draws1 > draws0)
    with Window() as release:  # the release redraw (the cache made at rest, or a new one)
        view.setCamera(camera)
        pump(0.5)
    after = frame_of(view)
    rest_draws = stats().get("moving_draws", 0) - draws1
    print("ASYNC G1d %s release: longest turn %.1f ms wall (information)" % (name, release.max_block), flush=True)
    diff = differing_pixels(before, after)
    check("G1d %s: at rest the frame equals the frame before the spin (%d pixels differ)" % (name, diff), diff == 0)
    check("G1d %s: at rest no moving mesh is drawn (%d passes)" % (name, rest_draws), rest_draws == 0)


def gate_g1e(name, obj):
    """BUG-2226/4471: the plain face draw as vertex arrays (PartGui.setFaceArrays, on by default). At rest the frame
    equals the per-corner draw's (0 pixels differ); the render pass while the camera turns, both ways, is printed."""
    view = FoamGui.ActiveDocument.ActiveView
    if not hasattr(PartGui, "setFaceArrays"):
        check("G1e %s: PartGui.setFaceArrays exists (the vertex-array face draw is built)" % name, False)
        return
    faces = find(obj, "SoBrepFaceSet")
    camera = view.getCamera()
    results = {}
    # BUG-2226 (R31 G1e): with UseVBO on, a shape of 2048+ triangles draws from its vertex buffer once that is built,
    # through neither the vertex arrays nor the per-corner loop, so both runs drew the same buffer (0 array draws, equal
    # frames that compared nothing). The two draws are compared with UseVBO off; the buffer's frame is printed after.
    view_prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    vbo = view_prefs.GetBool("UseVBO", False)
    try:
        if vbo:
            view_prefs.SetBool("UseVBO", False)
        for on in (True, False):
            PartGui.setFaceArrays(on)
            faces.touch()  # drop render caches compiled the other way
            # BUG-2226 (R30 G1e): setCameraOrientation starts a 500 ms camera animation; the last one of the turn below
            # still ran and moved the camera 36 degrees after setCamera, so the second frame showed another view
            # (164,104 px on the pavilion whichever draw made it). Stop it before the camera is restored.
            view.stopAnimating()
            view.setCamera(camera)
            draws0 = stats().get("array_draws", 0)
            frame = frame_of(view)
            drew = stats().get("array_draws", 0) - draws0
            stamp = RenderStamp().attach()
            base = view.getCameraOrientation()
            for step in range(1, 13):
                view.setCameraOrientation(base * FoamApp.Rotation(FoamApp.Vector(0, 0, 1), step * 3.0))
                pump(0.08)
            stamp.detach()
            results[on] = (frame, drew, sorted(stamp.passes))
    finally:
        PartGui.setFaceArrays(True)
        if vbo:
            view_prefs.SetBool("UseVBO", True)
        faces.touch()
        view.stopAnimating()
        view.setCamera(camera)
        pump(0.3)
    (arrays, drew, fast), (corners, drew_corner, slow) = results[True], results[False]
    if vbo:
        pump(1.0)  # the buffer is rebuilt in slices; until then the shape draws as vertex arrays
        draws0 = stats().get("array_draws", 0)
        buffered = frame_of(view)
        print("ASYNC G1e %s: UseVBO on: the buffer's frame differs from the per-corner draw's by %d pixels, %d array "
              "draws in it (information)" % (name, differing_pixels(buffered, corners),
                                            stats().get("array_draws", 0) - draws0), flush=True)

    def median(values):
        return values[len(values) // 2] if values else 0.0
    print("ASYNC G1e %s: render pass while turning: vertex arrays median %.1f ms, longest %.1f ms (%d passes); per-corner "
          "median %.1f ms, longest %.1f ms (%d passes)" % (name, median(fast), max(fast, default=0.0), len(fast),
                                                           median(slow), max(slow, default=0.0), len(slow)), flush=True)
    check("G1e %s: the faces drew as vertex arrays (%d array draws), the per-corner run drew none (%d)"
          % (name, drew, drew_corner), drew > 0 and drew_corner == 0)
    diff = differing_pixels(arrays, corners)
    check("G1e %s: vertex arrays and the per-corner draw give the same frame (%d pixels differ)" % (name, diff), diff == 0)


LAST_DRAIN = [0.0]


def show_and_wait(obj, timeout=180.0):
    obj.ViewObject.Visibility = True
    ok = settle(timeout)
    LAST_DRAIN[0] = time.perf_counter()
    return ok


def probe_contention(shape):
    """Informational: how long 48 valueAt/normalAt calls on the document shape take idle and during a build."""
    doc = FoamApp.newDocument("Probe")
    try:
        obj = hidden_feature(doc, "P", shape.copy())
        faces = obj.Shape.Faces

        def chunks():
            worst, total, count = 0.0, 0.0, 0
            for first in range(0, len(faces), 48):
                t = time.perf_counter()
                for face in faces[first:first + 48]:
                    u0, u1, v0, v1 = face.ParameterRange
                    face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
                    face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
                ms = (time.perf_counter() - t) * 1000.0
                worst, total, count = max(worst, ms), total + ms, count + 1
                QtWidgets.QApplication.processEvents()
            return worst, total / count
        idle = chunks()
        obj.ViewObject.Visibility = True
        building = []
        while stats()["building"] > 0 or not building:
            building.append(chunks())
            if len(building) > 40:
                break
        settle(60)
        print("ASYNC probe 48-face valueAt/normalAt chunk: idle worst %.1f ms mean %.1f ms; during build worst %.1f ms "
              "mean %.1f ms (%d passes)" % (idle[0], idle[1], max(b[0] for b in building),
                                            sum(b[1] for b in building) / len(building), len(building)), flush=True)
    finally:
        FoamApp.closeDocument(doc.Name)


def idle_baseline(seconds=4.0):
    with Window() as w:
        pump(seconds)
    print("ASYNC idle baseline (no display work): %.1f s, max block %.1f ms, %d stalls / %d ticks (%.2f%%)"
          % (seconds, w.max_block, len(w.events), w.ticks, 100 * w.ratio), flush=True)
    for event in w.events:  # BUG-2226: on idle ERE-3, 6 turns of ~20 ms 40 ms apart with no display work
        print("ASYNC   idle stall %.1f ms (cpu %s ms) stages=%s" % (
            event["blocked_ms"], event.get("cpu_ms", "?"),
            [(x["stage"], x["overlap_ms"]) for x in event.get("stages", [])][:3]), flush=True)
    attribution_line(w)


def gate_g1(name, shape):
    before = {"pavilion": "955 ms (show_new_base, P0)", "plate900": "104-226 ms (P0)"}.get(name)
    doc = FoamApp.newDocument("G1" + name)
    try:
        obj = hidden_feature(doc, "Cold", shape.copy())
        # W7-X30b: the new document's 3D view takes its first paint (a GL context, 170-200 ms in the driver at 12-25 %
        # CPU) on a later turn: let that happen before the cold-show window, which measures the show
        pump(0.5)
        moving_before = stats().get("moving_applied", 0)
        with Window() as w:
            done = show_and_wait(obj)
        check("G1a %s: mesh drawn (%d triangles)" % (name, triangles(obj)), done and triangles(obj) > 0)
        judge("G1a %s cold show" % name, w, before)
        gate_g1d(name, obj, moving_before)
        gate_g1e(name, obj)

        stop = start_orbit()
        try:
            obj2 = hidden_feature(doc, "Orbit", shape.copy())
            with Window() as w:
                done = show_and_wait(obj2)
            check("G1b %s: mesh drawn while orbiting (%d triangles)" % (name, triangles(obj2)), done and triangles(obj2) > 0)
            judge("G1b %s show while orbiting" % name, w)
        finally:
            stop()

        runs = [hidden_feature(doc, "Run%d" % index, shape.copy()) for index in range(3)]
        with Window() as w:
            for nxt in runs:
                done = show_and_wait(nxt)
        check("G1c %s: three appearances in a row all drawn" % name, done and triangles(nxt) > 0)
        judge("G1c %s three in a row" % name, w)
    finally:
        FoamApp.closeDocument(doc.Name)
        # W7-X30b: the closed document's 3D view is deleted on a later turn (Gui::Document::~Document, 170-200 ms
        # in the GL driver creating a context to free the old one, at 25 % CPU). That is a document close, not
        # display work: let it run here, not in the next fixture's G1a window.
        pump(0.5)


def face_colours(obj):
    """Every per-face diffuse colour list of the object's Coin tree (the node whose count matches the faces)."""
    from pivy import coin
    search = coin.SoSearchAction()
    search.setType(coin.SoMaterial.getClassTypeId())
    search.setInterest(coin.SoSearchAction.ALL)
    search.apply(obj.ViewObject.RootNode)
    best = []
    for path in search.getPaths():
        node = path.getTail()
        values = [tuple(round(c, 4) for c in v.getValue()) for v in node.diffuseColor.getValues(0)]
        if len(values) > len(best):
            best = values
    return best


def picks(obj, view, grid=14):
    """The element under each point of a screen grid (getObjectInfo is a real ray pick against the Coin tree)."""
    width, height = view.getSize()
    out = []
    for i in range(grid):
        for j in range(grid):
            info = view.getObjectInfo((int((i + 0.5) * width / grid), int((j + 0.5) * height / grid)))
            out.append(None if not info else (info.get("Object"), info.get("Component")))
    return out


def g3_colour_and_pick(doc, shape):
    """G3: per-face colours and element picks of the async-drawn object equal those of the synchronous one."""
    prefs = FoamApp.ParamGet(PART)
    view = FoamGui.ActiveDocument.ActiveView
    faces = len(shape.Faces)
    palette = [(((k * 37) % 255) / 255.0, ((k * 91) % 255) / 255.0, ((k * 53) % 255) / 255.0, 0.0) for k in range(faces)]
    objects = {}
    for label, threshold in (("sync", 0), ("async", 20)):
        prefs.SetInt("BackgroundMeshFaces", threshold)
        obj = hidden_feature(doc, "Pick" + label, shape.copy())
        obj.ViewObject.ShapeAppearance = tuple(FoamApp.Material(DiffuseColor=c) for c in palette)
        obj.ViewObject.Visibility = True
        settle(60)
        objects[label] = obj
        if label == "sync":
            obj.ViewObject.Visibility = False
    prefs.SetInt("BackgroundMeshFaces", 0)
    obj_sync, obj_async = objects["sync"], objects["async"]
    colours_async = face_colours(obj_async)  # while visible: a hidden object's switch hides its nodes from the search
    check("G3 colours: async object carries one colour per face (%d)" % len(colours_async), len(colours_async) == faces)
    obj_sync.ViewObject.Visibility = True
    obj_async.ViewObject.Visibility = False
    pump(0.2)
    colours_sync = face_colours(obj_sync)
    check("G3 colours: async per-face colours equal sync (%d faces)" % faces, colours_sync == colours_async and faces > 0)
    if colours_sync != colours_async:
        bad = [k for k in range(min(len(colours_sync), len(colours_async))) if colours_sync[k] != colours_async[k]]
        print("ASYNC G3 colour detail: sync %d colours, async %d colours, %d differ, first %s: sync %s async %s, "
              "expected %s" % (len(colours_sync), len(colours_async), len(bad), bad[:5],
                               [colours_sync[k] for k in bad[:2]], [colours_async[k] for k in bad[:2]],
                               [tuple(round(c, 4) for c in palette[k][:3]) for k in bad[:2]]), flush=True)

    results = {}
    for label, obj, other in (("sync", obj_sync, obj_async), ("async", obj_async, obj_sync)):
        other.ViewObject.Visibility = False
        obj.ViewObject.Visibility = True
        view.fitAll()
        pump(0.3)
        results[label] = picks(obj, view)
    hits = [p for p in results["sync"] if p]
    check("G3 picks: the grid hits the object (%d of %d points)" % (len(hits), len(results["sync"])), len(hits) >= 20)
    same = [a[1] == b[1] for a, b in zip(results["sync"], results["async"]) if a and b]
    # object names differ (PicksSync/PicksAsync); the component (FaceN) is what the mesh mapping decides
    check("G3 picks: async Face numbers equal sync on all %d hit points" % len(same), all(same) and len(same) == len(hits))
    check("G3 picks: no point is a hit in only one of them",
          [bool(a) for a in results["sync"]] == [bool(b) for b in results["async"]])


def gate_g3():
    """Same shape through the synchronous path, the asynchronous path and a worker blob."""
    prefs = FoamApp.ParamGet(PART)
    shape = plate(12)
    doc = FoamApp.newDocument("G3")
    try:
        prefs.SetInt("BackgroundMeshFaces", 0)
        sync = hidden_feature(doc, "Sync", shape.copy())
        show_and_wait(sync)
        reference = drawn(sync)
        prefs.SetInt("BackgroundMeshFaces", 20)
        s0 = stats()
        asynchronous = hidden_feature(doc, "Async", shape.copy())
        show_and_wait(asynchronous)
        s1 = stats()
        check("G3 the async path really built (builds %d -> %d)" % (s0["builds"], s1["builds"]), s1["builds"] == s0["builds"] + 1)
        check("G3 the document shape received its triangulations (adopted %d -> %d)" % (s0["adopted"], s1["adopted"]),
              s1["adopted"] == s0["adopted"] + 1)
        got = drawn(asynchronous)
        for key in ("faceIndex", "partIndex", "lineIndex"):
            check("G3 async %s equals sync (%d entries)" % (key, len(reference[key])), got[key] == reference[key])
        check("G3 async vertexStart equals sync", got["vertexStart"] == reference["vertexStart"])
        for key in ("coords", "normals"):
            d = max_diff(got[key], reference[key])
            check("G3 async %s equals sync within 1e-9 (max diff %g)" % (key, d), d <= 1e-9)

        # worker blob registered for another copy of the shape: no build, same arrays
        target = shape.copy()
        blob = Part.buildDisplayMesh(target.copy())
        parsed = read_blob(blob)
        check("G3 blob arrays equal the sync arrays", parsed["partIndex"] == reference["partIndex"]
              and parsed["faceIndex"] == reference["faceIndex"] and max_diff(parsed["coords"], reference["coords"]) <= 1e-9)
        Part.registerDisplayMesh(target, blob)
        s2 = stats()
        blobbed = hidden_feature(doc, "Blob", target)
        show_and_wait(blobbed)
        s3 = stats()
        check("G3 the registered blob was used (hits %d -> %d, builds %d -> %d)"
              % (s2["hits"], s3["hits"], s2["builds"], s3["builds"]), s3["hits"] == s2["hits"] + 1 and s3["builds"] == s2["builds"])
        check("G3 blob-drawn arrays equal sync", drawn(blobbed)["partIndex"] == reference["partIndex"]
              and max_diff(drawn(blobbed)["coords"], reference["coords"]) <= 1e-9)

        # re-showing the same object hits the cache
        s4 = stats()
        blobbed.ViewObject.Visibility = False
        blobbed.Shape = target
        blobbed.ViewObject.Visibility = True
        settle(30)
        check("G3 showing an unchanged shape again draws without a build (builds %d -> %d)" % (s4["builds"], stats()["builds"]),
              stats()["builds"] == s4["builds"])
        g3_colour_and_pick(doc, shape)
    finally:
        prefs.SetInt("BackgroundMeshFaces", 0)
        FoamApp.closeDocument(doc.Name)


def gate_g4(big):
    prefs = FoamApp.ParamGet(PART)
    prefs.SetInt("BackgroundMeshFaces", 20)
    small = plate(10)
    doc = FoamApp.newDocument("G4")
    try:
        # replace mid-build: exactly one apply, for the last shape
        obj = hidden_feature(doc, "R", big.copy())
        s0 = stats()
        obj.ViewObject.Visibility = True
        pump(0.05)
        obj.Shape = small
        FoamGui.updateGui()
        check("G4 replaced shape drawn", settle(120) and len(drawn(obj)["partIndex"]) == len(small.Faces))
        s1 = stats()
        check("G4 exactly one apply for two shapes (applied %d -> %d)" % (s0["applied"], s1["applied"]),
              s1["applied"] == s0["applied"] + 1)
        check("G4 the first build was cancelled (%d) within 1 s (%.0f ms)" % (s1["cancels"] - s0["cancels"], s1["last_cancel_latency_ms"]),
              s1["cancels"] > s0["cancels"] and s1["last_cancel_latency_ms"] <= 1000.0)

        # delete, hide/show, close while building, then a burst
        for round_ in range(3):
            victim = hidden_feature(doc, "D%d" % round_, big.copy())
            victim.ViewObject.Visibility = True
            pump(0.05 * (round_ + 1))
            doc.removeObject(victim.Name)
        check("G4 deleting an object while its mesh builds leaves the application running", settle(120))
        cycling = hidden_feature(doc, "C", big.copy())
        for _ in range(4):
            cycling.ViewObject.Visibility = True
            pump(0.05)
            cycling.ViewObject.Visibility = False
            pump(0.05)
        cycling.ViewObject.Visibility = True
        check("G4 hide/show cycles end with the mesh drawn", settle(120) and triangles(cycling) > 0)
        late = FoamApp.newDocument("G4Close")
        victim = hidden_feature(late, "X", big.copy())
        victim.ViewObject.Visibility = True
        pump(0.1)
        FoamApp.closeDocument(late.Name)
        check("G4 closing the document while a mesh builds leaves the application running", settle(120))
        burst = hidden_feature(doc, "Burst", small.copy())
        burst.ViewObject.Visibility = True
        s2 = stats()
        for index in range(20):
            burst.Shape = (big if index % 5 == 0 else small).copy()
            pump(0.01)
        burst.Shape = small.copy()
        settle(180)
        s3 = stats()
        check("G4 burst of 20 shapes ends with the last drawn (%d faces)" % len(drawn(burst)["partIndex"]),
              len(drawn(burst)["partIndex"]) == len(small.Faces))
        check("G4 nothing is left building (building %d, queued %d)" % (s3["building"], s3["queued"]),
              s3["building"] == 0 and s3["queued"] == 0)
        print("ASYNC G4 burst applied %d of 21 shapes" % (s3["applied"] - s2["applied"]), flush=True)
    finally:
        prefs.SetInt("BackgroundMeshFaces", 0)
        FoamApp.closeDocument(doc.Name)


def gate_g5(big, rounds):
    """Use the document's shape on the GUI thread while the background thread copies and meshes it."""
    prefs = FoamApp.ParamGet(PART)
    prefs.SetInt("BackgroundMeshFaces", 20)
    doc = FoamApp.newDocument("G5")
    errors, iterations, overlap = [], 0, 0
    try:
        for round_ in range(rounds):
            obj = hidden_feature(doc, "S%d" % round_, big.copy())
            obj.ViewObject.Visibility = True
            step = 0
            during = 0
            while step < 400 and (stats()["building"] > 0 or step < 30):
                if stats()["building"] > 0:
                    during += 1
                try:
                    live = obj.Shape
                    face = live.Faces[step % len(live.Faces)]
                    u0, u1, v0, v1 = face.ParameterRange
                    face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
                    face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
                    if step % 3 == 0:
                        face.tessellate(5.0)
                    if step % 7 == 0:
                        face.copy()
                        _ = face.Area, face.BoundBox
                    if step % 11 == 0:
                        face.exportBrep(os.path.join(os.environ.get("TEMP", "."), "async_display_probe.brep"))
                    if step % 13 == 0:
                        face.cut(Part.makeBox(5, 5, 5)).isValid()
                except Exception as error:  # noqa: BLE001
                    errors.append("%d/%d: %r" % (round_, step, error))
                iterations += 1
                step += 1
                QtWidgets.QApplication.processEvents()
            overlap += during
            settle(180)
            if triangles(obj) == 0:
                errors.append("round %d: nothing drawn" % round_)
        check("G5 %d iterations (%d while a build ran) over %d rounds of GUI-thread use raise nothing %s"
              % (iterations, overlap, rounds, errors[:2]), not errors and overlap >= 10 * rounds)
    finally:
        prefs.SetInt("BackgroundMeshFaces", 0)
        FoamApp.closeDocument(doc.Name)


def main():
    selected = os.environ.get("FOAMCAD_ASYNC_FIXTURES", "pavilion,plate900").split(",")
    prefs = FoamApp.ParamGet(PART)
    prefs.SetInt("BackgroundMeshFaces", 100)  # the shipped default after PLAN-019 P4
    if os.environ.get("FOAMCAD_MOVING_TRIANGLES"):  # BUG-4471: 0 = the picture without moving meshes
        prefs.SetInt("MovingMeshTriangles", int(os.environ["FOAMCAD_MOVING_TRIANGLES"]))
    for name in ("DisplayDeepCopy", "DisplayCopyOnGui"):  # R1/R2 fallbacks, to see their effect: FOAMCAD_ASYNC_<NAME>=1
        prefs.SetBool(name, bool(os.environ.get("FOAMCAD_ASYNC_" + name.upper())))
    print("ASYNC prefs: DisplayDeepCopy=%s DisplayCopyOnGui=%s" % (prefs.GetBool("DisplayDeepCopy", False),
                                                                 prefs.GetBool("DisplayCopyOnGui", False)), flush=True)
    print("ASYNC start: stats %s" % json.dumps(stats(), sort_keys=True), flush=True)
    shapes = {}
    for name in selected:
        path = fixture_file(name)
        if path is not None and not os.path.isfile(path):  # BUG-4452: was "0 pass / 0 fail" and an OCC error
            check("fixture %s present: %s is missing (copy pavilion.result.brep there or set "
                  "FOAMCAD_RESPONSIVE_FIXTURES to its folder); its G1 gates are not measured" % (name, path), False)
            continue
        shapes[name] = load_fixture(name)
        print("ASYNC fixture %s: %d faces" % (name, len(shapes[name].Faces)), flush=True)
    try:
        if not shapes:
            raise RuntimeError("async display GUI check: no fixture to measure (%s)" % ",".join(selected))
        idle_baseline()
        if os.environ.get("FOAMCAD_ASYNC_PROBE"):
            probe_contention(max(shapes.values(), key=lambda x: len(x.Faces)))
        for name, shape in shapes.items():
            gate_g1(name, shape)
        gate_g3()
        biggest = max(shapes.values(), key=lambda s: len(s.Faces))
        gate_g4(biggest)
        gate_g5(biggest, int(os.environ.get("FOAMCAD_ASYNC_ROUNDS", "3")))
    finally:
        prefs.SetInt("BackgroundMeshFaces", 0)
        if os.environ.get("FOAMCAD_MOVING_TRIANGLES"):
            prefs.RemoveInt("MovingMeshTriangles")
    print("ASYNC final stats %s" % json.dumps(stats(), sort_keys=True), flush=True)
    print("ASYNC DISPLAY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("async display GUI check failed")


main()
