# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P5 L-C: handle frame rate and preview latency during a real pointer drag (live GUI).

Run through the evidence runner, one fixture per session:

    P5_FIXTURE=box|plate900|pavilion  P5_OUT=<dir>  [P5_SECONDS=3] [P5_COMMIT=1]
    python Distribution/gui_evidence.py --script Test/p5_preview_drag_gui_check.py --skip-build-check --json <out>

It opens Pull on a planar face, finds the grip with real mouse events (as live_pointer_drag_check does), then sweeps the
pointer along the handle axis for P5_SECONDS (a move about every 8 ms, paced by the wall clock, along a sine so the value
changes in both directions). It records, over the drag window only:

  * frames per second, the p50/p95/max gap between renders, taken from a Coin render callback (idle gaps are kept);
  * the GUI-thread cost of one pointer event (the synchronous QApplication.sendEvent), p50/p95/max: the handle follows
    the pointer, so this is what a user feels;
  * the cost of every preview request (`preview.show`) on the GUI thread;
  * when each preview overlay was displayed, the delay from the request that produced it, and the settle latency (release to
    the last display);
  * the preview lane's own telemetry when a lane backend exists.

Gate G6 (handles): fps >= 30, p95 gap <= two refresh intervals (33.3 ms at 60 Hz; +1 ms stamp jitter), no event or
request over 50 ms. A screen under 60 Hz (BUG-4990) shows one frame per move, 30.0 a second at 30 Hz, and a move that
leaves the picture as it is draws none, so 30 cannot be reached there however fast the program is: on such a screen every
move asks for a repaint and nine of ten refreshes must be met. A program that needs more than one refresh per move
falls to about half the rate. The numbers are written to
P5_OUT/<fixture>-pull.json; PASS/FAIL lines print the gate verdicts. A pavilion is opened from a temporary COPY of
N:\\FoamCAD\\Pavilion_Shell.FCStd and never saved.

P5_SLOW=1 (BUG-2454) skips the drag: it types a value, waits past CANCEL_INFLIGHT_AFTER_S, types a second one, and
requires the slow first preview to be superseded (never shown), the second shown without waiting for the first, and the
status to stay "calculating" in between. The worker delay hook FOAMCAD_PREVIEW_DELAY_S must be in the RUNNER's
environment: the GUI inherits it and `JobHost.start_pool` (Gui/job_host.py:93, started at GUI start by
`install_workers`) copies os.environ into every worker it spawns; setting it inside this script is too late.

    FOAMCAD_PREVIEW_DELAY_S=20 P5_SLOW=1 P5_FIXTURE=box P5_OUT=<dir>
    python Distribution/gui_evidence.py --script Test/p5_preview_drag_gui_check.py --skip-build-check --json <out>

P5_GHOSTS=1 (BUG-2403 stage 1, build 3) skips the drag: for every face-edit kind it puts the ghost on screen through
`preview.GHOST.show` on the GUI thread and requires a ghost node in the scene graph within 300 ms, then opens Pull, types a
value and requires the lane's ghost before the exact preview lands. Run it on the pavilion:

    P5_GHOSTS=1 P5_FIXTURE=pavilion P5_OUT=<dir>
    python Distribution/gui_evidence.py --script Test/p5_preview_drag_gui_check.py --skip-build-check --json <out>
"""

import importlib.util
import json
import math
import os
import shutil
import tempfile
import time
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
PAVILION = r"N:\FoamCAD\Pavilion_Shell.FCStd"
_failures = []


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if not condition:
        _failures.append(text)
    return condition


def _live():
    spec = importlib.util.spec_from_file_location("p5_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)   # has a __spec__, so its main() does not run
    return module


class RenderCounter:
    """One stamp per rendered frame: GL render actions; two closer than 4 ms (extra passes, the
    nav cube's own action) count once. `Gui.frame_sampler.FrameProbe` counts every pass and every action."""

    def __init__(self, frames):
        self.frames, self.node, self.root = frames, None, None

    def attach(self, view):
        from pivy import coin
        self.root = view.getSceneGraph()
        self.node = coin.SoCallback()
        self.node.setCallback(self._render)
        self.root.insertChild(self.node, 0)

    def detach(self):
        if self.node is not None:
            try:
                self.root.removeChild(self.node)
            except Exception:  # noqa: BLE001 - the view closed first
                pass
            self.node = None

    def _render(self, _data, action):
        from pivy import coin
        if action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
            now = time.monotonic()
            if not self.frames or now - self.frames[-1] > 0.004:
                self.frames.append(now)


def pct(values, fraction):
    values = sorted(values)
    if not values:
        return 0.0
    return values[min(len(values) - 1, int(round(fraction * (len(values) - 1))))]


def stats(values):
    return {"n": len(values), "p50": round(pct(values, 0.5), 2), "p95": round(pct(values, 0.95), 2),
            "max": round(max(values), 2) if values else 0.0}


def camera_orientation(view):
    """The camera's orientation quaternion (x, y, z, w) as the view reports it."""
    return tuple(round(v, 3) for v in view.getCameraOrientation().Q)


def iso_view(view, wait, tries=3):
    """BUG-2242: turn the view isometric, then fit. Returns the number of `viewIsometric` calls it took (0: never).

    `viewIsometric` animates the turn. On a session's first document a start-up task stopped that animation before
    its first frame (W7-X24 diag iso1: the camera stayed in the new document's top view; a later call turned it), so
    the Pull axis (+Z) pointed at the eye and was 0 px long on screen. Each try waits up to 1.5 s for the turn."""
    top = (0.0, 0.0, 0.0, 1.0)
    for attempt in range(1, tries + 1):
        view.viewIsometric()
        for _ in range(15):
            wait(100)
            if camera_orientation(view) != top:
                break
        if camera_orientation(view) != top:
            wait(600)   # the rest of the animation
            view.fitAll()
            wait(1500)
            return attempt
    view.fitAll()
    wait(1500)
    return 0


def build_fixture(name, doc):
    """Returns (object, face name) of the planar face to pull."""
    import Part
    if name == "box":
        box = doc.addObject("Part::Box", "Box")
        box.Length, box.Width, box.Height = 30.0, 10.0, 10.0
        doc.recompute()
        return box, "Face6"
    if name == "plate900":
        base = Part.makeBox(1200, 1200, 20)
        cyl = Part.makeCompound([Part.makeCylinder(4, 40, FoamApp.Vector(20 + 38 * i, 20 + 38 * j, -10))
                                 for i in range(30) for j in range(30)])
        plate = doc.addObject("Part::Feature", "Plate")
        plate.Shape = base.cut(cyl)
        doc.recompute()
        return plate, top_face(plate)
    raise ValueError(name)


def top_face(obj):
    """The planar face with the highest centre whose normal points up (a face a user would pull)."""
    best, name = None, None
    for index, face in enumerate(obj.Shape.Faces, 1):
        try:
            normal = face.normalAt(0, 0)
        except Exception:  # noqa: BLE001
            continue
        if face.Surface.__class__.__name__ != "Plane" or normal.z < 0.99:
            continue
        key = (face.CenterOfMass.z, face.Area)
        if best is None or key > best:
            best, name = key, "Face%d" % index
    return name


def slow_case(fixture, doc, dock, widget, out, record, live, tmp):
    """BUG-2454: a new value cancels a preview in flight past CANCEL_INFLIGHT_AFTER_S and is shown without waiting."""
    from Gui import commands, job_host, preview
    pool = job_host.host().pool
    # BUG-2552: the supervisor hands workers an allowlisted environment; only `extra_env` reaches them. What the
    # worker really does is proved below: the first preview must still be in flight past the threshold.
    delay = float((getattr(pool, "extra_env", None) or {}).get("FOAMCAD_PREVIEW_DELAY_S", "0") or 0)
    threshold = getattr(preview, "CANCEL_INFLIGHT_AFTER_S", 5.0)
    ok = check(delay > threshold + 2.0, "%s slow: the worker spawn environment has FOAMCAD_PREVIEW_DELAY_S=%s (> %.0f s)"
               % (fixture, delay, threshold + 2.0))
    ok = check(preview.backend_for(doc, commands.session(doc)) is not None, "%s slow: the preview lane backend exists"
               % fixture) and ok
    status = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
    if ok:
        base = widget.value()
        widget.setValue(base + 3.0)
        QtTest.QTest.qWait(int((threshold + 1.0) * 1000))       # the first preview is now past the threshold
        lane = preview._LANES.get(doc.Name)
        seq_before = lane.state.seq if lane is not None else 0
        inflight = lane.state.inflight if lane is not None else None
        landed = [r for r in (lane.telemetry if lane is not None else []) if r["seq"] == (inflight or (0,))[0]]
        check(inflight is not None and not landed,
              "%s slow: the worker slept - the first preview is still in flight after %.0f s (a normal one lands in "
              "under 1 s; in flight %r)" % (fixture, threshold + 1.0, inflight))
        second = time.monotonic()
        widget.setValue(base + 5.0)
        texts, shown_at, seq_b = [], None, None
        limit = second + delay + 30.0
        while time.monotonic() < limit:
            QtTest.QTest.qWait(50)
            lane = preview._LANES.get(doc.Name)
            if lane is None:
                continue
            if seq_b is None and lane.state.seq > seq_before:
                seq_b = lane.state.seq
            if seq_b is not None and any(r["action"] == "display" and r["seq"] >= seq_b for r in lane.telemetry):
                shown_at = time.monotonic()
                break
            texts.append(status.text() if status is not None else "")
        telemetry = list(lane.telemetry) if lane is not None else []
        superseded = {r["seq"] for r in telemetry if r["action"] == "superseded"}
        shown = {r["seq"] for r in telemetry if r["action"] == "display"}
        waited = (shown_at - second) if shown_at is not None else None
        bound = delay + 8.0     # its own delay + a normal preview + a worker respawn; waiting for the first is >= delay + 14
        record.update({"slow_delay_s": delay, "slow_lane": telemetry, "slow_waited_s": waited,
                       "slow_status_texts": sorted(set(texts))})
        check(len(superseded) >= 1, "%s slow: %d preview(s) superseded by the second value" % (fixture, len(superseded)))
        check(not superseded & shown, "%s slow: no superseded preview was shown" % fixture)
        check(waited is not None and waited < bound, "%s slow: the second value's preview shown after %s s (< %.0f s)"
              % (fixture, None if waited is None else round(waited, 1), bound))
        check(bool(texts) and all("alculat" in t for t in texts), "%s slow: the status stayed calculating in between (%s)"
              % (fixture, sorted(set(texts))))
    cancel = live.button_named(dock, "cancel")
    if cancel is not None:
        cancel.click()
        live.wait(800)
    (out / ("%s-pull-slow.json" % fixture)).write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    FoamApp.closeDocument(doc.Name)
    live.wait(500)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


def ghost_case(fixture, doc, target, sub, out, record, live, tmp):
    """BUG-2403 stage 1: every face-edit kind has a ghost on screen within GHOST budget on this fixture."""
    import Part
    from foamcad.facade.envelope import Quantity
    from Gui import preview
    mm = lambda v: Quantity(v, "mm")   # noqa: E731
    deg = lambda v: Quantity(v, "deg")  # noqa: E731
    shape = target.Shape
    face = shape.getElement(sub)
    index = int(sub[4:])
    edge = next(i for i, e in enumerate(shape.Edges, 1)
                if type(e.Curve).__name__ in ("Line", "LineSegment") and any(e.isSame(x) for x in face.Edges))
    freeform = next((i for i, f in enumerate(shape.Faces, 1)
                     if type(f.Surface).__name__ == "BSplineSurface" and len(f.Wires) <= 8), None)
    curved = next((i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"), None)
    sheet = doc.addObject("Part::Feature", "GhostSheet")
    sheet.Shape = face.copy()
    stop = doc.addObject("Part::Feature", "GhostStop")
    box = shape.BoundBox
    stop.Shape = Part.makeBox(box.XLength or 1, box.YLength or 1, 1, FoamApp.Vector(box.XMin, box.YMin, box.ZMax + 50))
    doc.recompute()
    live.wait(1500)
    base = {"base": target.Name, "faces": [index], "distance": mm(20)}
    kinds = [
        ("pull planar", "DIRECT.PULL.PLANAR", base),
        ("pull planar symmetric", "DIRECT.PULL.PLANAR", dict(base, symmetric=True)),
        ("pull planar through all", "DIRECT.PULL.PLANAR", dict(base, through_all=True)),
        ("pull planar thickness", "DIRECT.PULL.PLANAR", dict(base, thickness=mm(2))),
        ("pull planar draft", "DIRECT.PULL.PLANAR", dict(base, taper=deg(5))),
        ("pull conical", "DIRECT.PULL.CONICAL", dict(base, taper=deg(5))),
        ("pull up to", "DIRECT.PULL.UP_TO", {"base": target.Name, "faces": [index], "target": "GhostStop",
                                             "target_face": next(i for i, f in enumerate(stop.Shape.Faces, 1)
                                                                 if f.BoundBox.ZMax < box.ZMax + 50 + 1e-6)}),
        ("pull revolve", "DIRECT.PULL.REVOLVE", {"base": target.Name, "faces": [index], "axis": "Edge%d" % edge,
                                                 "angle": deg(30)}),
        ("move face tilt", "DIRECT.MOVE.FACE", {"base": target.Name, "faces": [index], "rotation": deg(5), "axis": "X"}),
        ("move face", "DIRECT.MOVE.FACE", base),
        ("offset face", "DIRECT.OFFSET.FACE", base),
        ("move body", "DIRECT.MOVE.BODY", {"base": target.Name, "position": [mm(100), mm(0), mm(0)]}),
        ("sketch region", "DIRECT.PULL.SKETCH_REGION", {"base": "GhostSheet", "distance": mm(20)}),
    ]
    if freeform:
        kinds.append(("offset freeform Face%d" % freeform, "DIRECT.OFFSET.FACE",
                      {"base": target.Name, "faces": [freeform], "distance": mm(20)}))
    if curved:
        kinds.append(("pull cylindrical Face%d" % curved, "DIRECT.PULL.CYLINDRICAL",
                      {"base": target.Name, "faces": [curved], "distance": mm(2)}))
    record["ghosts"] = {}
    root = FoamGui.activeDocument().activeView().getSceneGraph()
    for label, command, params in kinds:
        t0 = time.perf_counter()
        shown = preview.GHOST.show(doc, command, params)
        ms = (time.perf_counter() - t0) * 1000.0
        node = preview.GHOST.node
        in_scene = node is not None and root.findChild(node[1]) >= 0
        live.wait(150)
        record["ghosts"][label] = {"command": command, "shown": bool(shown), "ms": round(ms, 1)}
        check(shown and in_scene and ms < 300.0, "%s ghost %s (%s): on screen in %.1f ms (< 300)"
              % (fixture, label, command, ms))
        preview.GHOST.clear()
        check(preview.GHOST.node is None and (node is None or root.findChild(node[1]) < 0),
              "%s ghost %s: cleared from the scene" % (fixture, label))
    # through the lane: the Pull tool's ghost is on screen before its exact preview lands
    dock = live.open_pull(doc, target, sub=sub)
    if check(dock is not None, "%s ghost lane: Pull opens" % fixture):
        widget = dock._foamcad_fields["distance"][0]
        widget.setValue(widget.value() + 7.0)
        live.wait(300)
        lane = preview._LANES.get(doc.Name)
        telemetry = list(lane.telemetry) if lane is not None else []
        displayed = any(r["action"] == "display" for r in telemetry)
        check(lane is not None and len(lane.ghosts) >= 1 and preview.GHOST.node is not None,
              "%s ghost lane: the ghost is on screen 300 ms after the value (exact preview displayed yet: %s)"
              % (fixture, displayed))
        cancel = live.button_named(dock, "cancel")
        if cancel is not None:
            cancel.click()
            live.wait(800)
        check(preview.GHOST.node is None, "%s ghost lane: Cancel took the ghost down" % fixture)
    (out / ("%s-ghosts.json" % fixture)).write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    FoamApp.closeDocument(doc.Name)
    live.wait(500)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


def main():
    fixture = os.environ.get("P5_FIXTURE", "box")
    out = Path(os.environ.get("P5_OUT") or tempfile.mkdtemp()).resolve()
    out.mkdir(parents=True, exist_ok=True)
    seconds = float(os.environ.get("P5_SECONDS", "3"))
    live = _live()
    wait = live.wait
    record = {"fixture": fixture, "tool": "pull", "seconds": seconds, "cpu_count": os.cpu_count(),
              "execution": os.environ.get("FOAMCAD_EXECUTION", "scheduled"), "steps": []}
    mw = FoamGui.getMainWindow()
    mw.resize(1920, 1080)
    wait(400)
    tmp = tempfile.mkdtemp(prefix="p5drag_")
    started = time.perf_counter()
    if fixture == "pavilion":
        copy = os.path.join(tmp, "Pavilion_copy.FCStd")
        shutil.copy2(PAVILION, copy)
        doc = FoamApp.openDocument(copy)
        FoamApp.setActiveDocument(doc.Name)
        solids = [o for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Solids]
        solids.sort(key=lambda o: -len(o.Shape.Faces))
        target, sub = solids[0], top_face(solids[0])
        record["objects"] = len(doc.Objects)
    else:
        doc = FoamApp.newDocument("P5Drag" + fixture)
        target, sub = build_fixture(fixture, doc)
    record["build_s"] = round(time.perf_counter() - started, 2)
    record["faces"] = len(target.Shape.Faces)
    view = FoamGui.activeDocument().activeView()
    turned = iso_view(view, wait)
    if fixture != "box":  # the display mesh arrives asynchronously: fit again once the shape is drawn
        wait(4000)
        view.fitAll()
        wait(1500)
    check(turned, "%s: the view is isometric after %s viewIsometric call(s) (camera orientation %s)"
          % (fixture, turned, camera_orientation(view)))
    _gv, vp = live.viewport()
    if not check(vp is not None and sub is not None, "%s: viewport and a planar face (%s.%s)" % (fixture, target.Name, sub)):
        return 1

    if os.environ.get("P5_GHOSTS") == "1":
        return ghost_case(fixture, doc, target, sub, out, record, live, tmp)
    from Gui import commands, options_host, preview
    t0 = time.perf_counter()
    dock = live.open_pull(doc, target, sub=sub)
    record["open_tool_s"] = round(time.perf_counter() - t0, 2)
    handle = getattr(dock, "_foamcad_handle", None) if dock is not None else None
    if not check(handle is not None, "%s: Pull opens with a manipulator handle" % fixture):
        return 1
    widget = dock._foamcad_fields["distance"][0]
    if os.environ.get("P5_SLOW") == "1":
        return slow_case(fixture, doc, dock, widget, out, record, live, tmp)
    wait(1500)
    grip, axis, factor = live.find_grip(view, vp, handle)
    if grip is None:  # a heavy document may still be drawing: wait, and say where the handle is
        wait(4000)
        anchor = live.anchor_of(handle)
        spot = live.to_qt(view, vp, (anchor.x, anchor.y, anchor.z))
        print("  diagnostic: handle at (%.1f, %.1f, %.1f) scale %.3g -> pixel (%d, %d), viewport %dx%d, axis (%.2f, %.2f, %.2f)"
              % (anchor.x, anchor.y, anchor.z, handle.scale, spot.x(), spot.y(), vp.width(), vp.height(),
                 axis.x, axis.y, axis.z), flush=True)
        grip, axis, factor = live.find_grip(view, vp, handle)
    if not check(grip is not None, "%s: a real press picks the handle (axis offset %s)" % (fixture, factor)):
        return 1
    ux, uy, length = live.screen_axis(view, vp, handle, axis)
    if not check(length > 5.0, "%s: the drag axis is %.0f px long on screen" % (fixture, length)):
        anchor = live.anchor_of(handle)
        print("  diagnostic: anchor %s axis %s scale %r type %s dir %r" % (anchor, axis, getattr(handle, "scale", None),
              type(handle).__name__, getattr(handle, "direction", None)), flush=True)
        far = live.along(anchor, axis, 10.0)
        print("  diagnostic: anchor px %s, +10 mm px %s, viewport %sx%s, camera %s" % (
              live.to_qt(view, vp, (anchor.x, anchor.y, anchor.z)), live.to_qt(view, vp, (far.x, far.y, far.z)),
              vp.width(), vp.height(), " ".join(view.getCamera().split())[:400]), flush=True)

    # instrumentation -------------------------------------------------------------------------------------
    frames = []
    probe = RenderCounter(frames)
    probe.attach(view)
    shows, displays = [], []
    real_show, real_display = preview.show, preview.display

    def timed_show(*args, **kwargs):
        began = time.monotonic()
        try:
            return real_show(*args, **kwargs)
        finally:
            shows.append((began, (time.monotonic() - began) * 1000.0))

    def timed_display(*args, **kwargs):
        began = time.monotonic()
        try:
            return real_display(*args, **kwargs)
        finally:
            displays.append((time.monotonic(), (time.monotonic() - began) * 1000.0))

    preview.show, preview.display = timed_show, timed_display
    # BUG-2242: a frame that waits one extra vertical refresh is the 30 fps case of G6; on this machine (the screen
    # reports 60 Hz, frames land 16.9 ms apart at p50) that gap is 33.5-34.3 ms, over a fixed 33.3 by construction
    # (W7-X24 p5g..p5i).
    # The limit is two refresh intervals (never under 33.3) plus 1 ms: the stamps are taken when a render starts.
    refresh = float(vp.screen().refreshRate() or 60.0) if vp.screen() is not None else 60.0
    slow_screen = refresh < 59.0
    record["lane_backend"] = hasattr(preview, "backend_for") and preview.backend_for(doc, commands.session(doc)) is not None
    try:
        amplitude = min(90.0, max(20.0, length * 0.8))
        event_ms, iter_ms, values = [], [], []
        press_t = time.monotonic()
        frames_before = len(frames)
        end = press_t + seconds
        while True:
            now = time.monotonic()
            if now >= end:
                break
            offset = amplitude * math.sin(2.0 * math.pi * (now - press_t) / 1.5)
            pos = QtCore.QPoint(int(grip.x() + ux * offset), int(grip.y() + uy * offset))
            began = time.perf_counter()
            live.move(vp, pos)
            if slow_screen:
                vp.update()
            event_ms.append((time.perf_counter() - began) * 1000.0)
            QtTest.QTest.qWait(8)
            iter_ms.append((time.perf_counter() - began) * 1000.0)
            values.append(widget.value())
        release_t = time.monotonic()
        window_frames = frames[frames_before:]
        live.release(vp, pos)
        last_value = widget.value()
        # settle: wait until no overlay was displayed for 1.5 s (or 90 s)
        settle_end = time.monotonic() + float(os.environ.get("P5_SETTLE_S", "90"))
        while time.monotonic() < settle_end:
            QtTest.QTest.qWait(50)
            last = displays[-1][0] if displays else release_t
            if time.monotonic() - max(last, release_t) > 1.5:
                break
        settle_ms = (max([d[0] for d in displays] + [release_t]) - release_t) * 1000.0
    finally:
        preview.show, preview.display = real_show, real_display
        probe.detach()

    # numbers ---------------------------------------------------------------------------------------------
    window = [f for f in window_frames if press_t <= f <= release_t]
    gaps = [(b - a) * 1000.0 for a, b in zip(window, window[1:])]
    fps = len(window) / max(release_t - press_t, 1e-9)
    in_window = [d for d in displays if press_t <= d[0] <= release_t + settle_ms / 1000.0 + 1]
    latencies = []
    for t, _cost in displays:
        earlier = [s[0] for s in shows if s[0] <= t]
        if earlier:
            latencies.append((t - earlier[-1]) * 1000.0)
    record.update({
        "frames": len(window), "fps": round(fps, 1), "gap_ms": stats(gaps),
        "event_ms": stats(event_ms), "iteration_ms": stats(iter_ms),
        "show_requests": len(shows), "show_ms": stats([s[1] for s in shows]),
        "displays": len(displays), "display_ms": stats([d[1] for d in displays]),
        "display_latency_ms": stats(latencies), "settle_ms": round(settle_ms, 1),
        "value_range": [round(min(values), 3), round(max(values), 3)] if values else None,
        "final_value": round(last_value, 3),
        "lane": preview.lane_telemetry(doc.Name)[-40:] if hasattr(preview, "lane_telemetry") else [],
    })
    print("  %s pull: %.1f fps, gap p95 %.1f ms max %.1f ms; event p95 %.1f ms max %.1f ms; show p95 %.1f ms; "
          "%d displays, latency p95 %.0f ms, settle %.0f ms" % (
              fixture, fps, record["gap_ms"]["p95"], record["gap_ms"]["max"], record["event_ms"]["p95"],
              record["event_ms"]["max"], record["show_ms"]["p95"], len(displays), record["display_latency_ms"]["p95"],
              settle_ms), flush=True)
    check(len(window) > 10, "%s: %d frames rendered during the drag" % (fixture, len(window)))
    check(max(values) - min(values) > 1e-6, "%s: the drag changed the distance (%s)" % (fixture, record["value_range"]))
    gap_limit = max(1000.0 / 30.0, 2000.0 / refresh) + 1.0
    record["refresh_hz"], record["gap_limit_ms"] = round(refresh, 2), round(gap_limit, 2)
    fps_bar = 0.9 * refresh if slow_screen else 30.0
    record["gates"] = {"G6_fps_ge_%.0f" % fps_bar: fps >= fps_bar, "G6_gap_p95_le_33": record["gap_ms"]["p95"] <= gap_limit,
                       "G6_no_event_over_50ms": record["event_ms"]["max"] <= 50.0,
                       "G6_no_request_over_50ms": record["show_ms"]["max"] <= 50.0}
    for gate, ok in record["gates"].items():
        check(ok, "%s: %s (fps %.1f, gap p95 %.1f ms, gap limit %.1f ms at %.1f Hz)"
              % (fixture, gate, fps, record["gap_ms"]["p95"], gap_limit, refresh))
    # BUG-2454: a preview in flight past CANCEL_INFLIGHT_AFTER_S is cancelled by the next value and never shown; only the
    # last display (no newer value came) may have run longer. 300 ms slack: the 150 ms request window and the pointer pace.
    lane = record["lane"]
    superseded = {r["seq"] for r in lane if r["action"] == "superseded"}
    shown = [r for r in lane if r["action"] == "display"]
    limit_ms = getattr(preview, "CANCEL_INFLIGHT_AFTER_S", 5.0) * 1000.0 + 300.0
    if lane:
        check(not superseded & {r["seq"] for r in shown} and all(r["compute_ms"] <= limit_ms for r in shown[:-1]),
              "%s: %d slow previews superseded by a newer value, none shown; no earlier display ran over %.0f ms"
              % (fixture, len(superseded), limit_ms))
        if fixture == "pavilion":   # ~3 s previews sit under the threshold: the drag shows them and cancels none
            check(not superseded and len(shown) >= 2, "%s: %d intermediate previews shown during the drag, none superseded"
                  % (fixture, len(shown)))

    # Esc: the baseline value returns, nothing is committed ---------------------------------------------
    undo_before = len(doc.UndoNames) if hasattr(doc, "UndoNames") else 0
    objects_before = len(doc.Objects)
    cancel = live.button_named(dock, "cancel")
    if cancel is not None:
        cancel.click()
        wait(800)
    check(len(doc.Objects) == objects_before, "%s: Cancel left the objects unchanged" % fixture)
    check((len(doc.UndoNames) if hasattr(doc, "UndoNames") else 0) == undo_before,
          "%s: Cancel created no undo step" % fixture)
    preview_left = getattr(preview, "_OVERLAY", [None])[0]
    check(preview_left is None, "%s: Cancel removed the preview overlay" % fixture)
    late = len(displays)
    wait(1500)
    check(len(displays) == late, "%s: no preview was displayed after Cancel" % fixture)

    # Enter: one undo step (box only unless P5_COMMIT=1: a heavy commit takes minutes) -------------------
    if fixture == "box" or os.environ.get("P5_COMMIT") == "1":
        dock = live.open_pull(doc, target, sub=sub)
        wait(800)
        w2 = dock._foamcad_fields["distance"][0]
        w2.setValue(4.0)
        wait(800)
        undo_a = len(doc.UndoNames)
        done = live.button_named(dock, "done")
        if check(done is not None, "%s: Done is visible" % fixture):
            done.click()
            wait(1500)
            try:
                from Test import job_wait
            except ImportError:
                import job_wait  # the check directory is on sys.path under the evidence runner
            job_wait.wait_idle(600.0)
            wait(500)
            check(len(doc.UndoNames) - undo_a == 1, "%s: Done made exactly one undo step (%d -> %d)"
                  % (fixture, undo_a, len(doc.UndoNames)))

    (out / ("%s-pull.json" % fixture)).write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    FoamApp.closeDocument(doc.Name)
    wait(500)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
