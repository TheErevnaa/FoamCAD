# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I, BUG-2750 + BUG-2749 (High): the Camera panel previews and stores a camera from any view, with a
field for every CAD.CAMERA.SET key, and stores what MCP stores for the same keys (live).

Steps (input tools only; fixtures and MCP comparisons over MCP):
1. Top view (MCP view_set camera=top, where the old fixed up (0, 0, 1) is parallel to the view). Open Display >
   Camera; the Up fields show the view's up; typing Eye X and Target X +50 pans the view by 50 along X with the
   same orientation (an orthographic view ignores a move along its own axis, so the pan is sideways) (the preview is the camera, not a refusal); Done adds one undo step
   and follows "Keep tool open" (OD-1, owner 2026-12-19: unticked after one click on the ribbon, so the panel closes;
   ticked it stays open and Esc closes it with no step), and CAD.CAMERA.GET lists the camera with the typed eye and the view's up. The undo steps Done adds equal the
   steps MCP CAD.CAMERA.SET adds for a camera (route diff of the history).
2. Type a whole perspective camera (eye, target, up, focal length 50 on a 36 mm sensor, fit visible objects,
   a reference photo) and Done; MCP CAD.CAMERA.SET with the same keys stores the same camera (route diff).
3. Orthographic with a typed view height 123 mm: stored ortho_height is 123, not the opening view's height; MCP the
   same.
4. Start from: choose the step-2 camera in "Start from": the fields show it; Done under a new name stores the same.
5. Esc: one Esc closes the panel, adds no undo step and puts the view back (after a sideways preview pan).
6. BUG-3225: with "Keep tool open" ticked by hand the panel stays open and armed after Done. With no new edit, MCP CAD.CAMERA.GET reads and
   MCP CAD.CAMERA.SET stores beside it (the idle panel holds nothing); once a value is typed, GET still reads and
   SET is refused BUSY_DOCUMENT (reason tool_panel_open), so the typed edit is not lost; Esc then closes it.
Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w1i_camera_gui_check.py --json <path>
"""
import math
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ACTION = "FoamCAD_Camera"
CAMERA_KEYS = ("eye", "target", "up", "projection", "fov", "focal_length", "sensor_height", "ortho_height", "width",
               "height")


def artifacts(reply, kind):
    return [a.get("payload") or {} for a in (reply or {}).get("artifacts") or [] if a.get("kind") == kind]


def stored(live, name):
    ok, v = live.ex("CAD.CAMERA.GET")
    cams = (artifacts(v, "cameras") or [{}])[0].get("cameras") or {}
    return cams.get(name)


def close(a, b, tol=1e-4):
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(close(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= tol * max(1.0, abs(a), abs(b))
    return a == b


def diff(gui, mcp):
    """Keys whose stored values differ between the GUI's and MCP's camera (record and photo)."""
    out = []
    g, m = (gui or {}).get("camera") or {}, (mcp or {}).get("camera") or {}
    for key in sorted(set(g) | set(m)):
        if not close(g.get(key), m.get(key)):
            out.append("%s: gui %s mcp %s" % (key, g.get(key), m.get(key)))
    if (gui or {}).get("photo") != (mcp or {}).get("photo"):
        out.append("photo: gui %s mcp %s" % ((gui or {}).get("photo"), (mcp or {}).get("photo")))
    return out


def refusal(reply):
    """The reply's status and first error, for a check's detail."""
    if not isinstance(reply, dict):
        return str(reply)[:300]
    return "%s %s" % (reply.get("status"), str((reply.get("errors") or [""])[0])[:300])


def done_ok(r, undo0):
    """P24 1-I r4: Done committed one step, the panel followed "Keep tool open" (D9 C14), Esc closed it with none."""
    stays = r["tool"] == "CameraPanel" if r["keep"] else not r["tool"]
    return stays and r["undo"] == undo0 + 1 and r["esc"] is not None and r["undo_esc"] == r["undo"]


def done_text(r, undo0):
    return "Keep tool open %s, open after Done: %s, undo %s -> %s, Esc presses %s, undo after Esc %s" % (
        r["keep"], r["tool"], undo0, r["undo"], r["esc"], r["undo_esc"])


def number(field):
    return float(str((field or {}).get("value")).split()[0].replace(",", "."))


def put(live, key, text):
    """Type *text* into the panel field *key* and press Tab with the shared, focus-checked helper (BUG-3072)."""
    _out, err = live.set_field(key, text)
    return not err


def choose(live, key, text):
    """Pick *text* in the choice field *key*: click the combo, then the item in its list (input tools only)."""
    name, f = live.scroll_to(key)
    if f is None:
        return False
    if str(f.get("value")) == text:
        return True
    point = live.inside(f, live.geometry(name).get("width") or 270, dx=40)
    for _ in range(3):  # a list that did not open, or a click that did not take, is tried again
        live.ptr(action="click", widget=name, point=point, wait_ms=800)
        live.ptr(action="click", item=text, wait_ms=900)
        if str((live.field(key) or {}).get("value")) == text:
            return True
    return False


def typed(live, values):
    for key, text in values:
        put(live, key, text)


def settled_view(live, tries=20):
    """The view once two reads agree."""
    last = live.ui().get("view") or {}
    for _ in range(tries):
        now = live.ui().get("view") or {}
        if (close(now.get("position"), last.get("position"), 1e-6)
                and close(now.get("orientation"), last.get("orientation"), 1e-7)):
            return now
        last = now
    return last


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
    live.esc_to_idle()

    # 1. from a Top view (BUG-2750 "from any view")
    live.c.tool("view_set", camera="top")
    view0 = settled_view(live)  # view_set may still be fitting the view (a stale read failed the pan check)
    live.open_tool(ACTION)
    panel = live.panel()
    if not lane.check(live.field("eye_z", panel) is not None, "the Camera panel opens", sorted(live.field_keys(panel))):
        return
    up = [number(live.field("up_" + a, panel)) for a in "xyz"]
    lane.check(abs(up[2]) < 1e-6 and abs(math.hypot(up[0], up[1]) - 1.0) < 1e-3,
               "Top view: the Up fields show the view's up (not the old fixed 0, 0, 1)", "up=%s" % up)
    eye_x, target_x = number(live.field("eye_x", panel)), number(live.field("target_x", panel))
    # The panel fills Eye from the view it opened on; view_set "top" may still have been fitting when view0
    # was read (runs camera_1/camera_3 read a mid-fit position), so the pan is measured from the panel's Eye.
    view0 = dict(view0, position=[eye_x, number(live.field("eye_y", panel)), number(live.field("eye_z", panel))])
    put(live, "name", "CamTop")
    put(live, "eye_x", "%.4f mm" % (eye_x + 50.0))
    put(live, "target_x", "%.4f mm" % (target_x + 50.0))
    view1 = live.ui().get("view") or {}
    live.shot("1-top-after-pan")
    p0, p1 = view0.get("position") or [0, 0, 0], view1.get("position") or [0, 0, 0]
    lane.check(abs((p1[0] - p0[0]) - 50.0) < 0.5 and abs(p1[1] - p0[1]) < 0.5
               and close(view0.get("orientation"), view1.get("orientation"), 1e-3),
               "Top view: typing Eye X and Target X +50 pans the view 50 mm along X, same orientation (live preview)",
               "position %s -> %s, orientation %s -> %s" % (p0, p1, view0.get("orientation"), view1.get("orientation")))
    undo0 = live.undo() or 0
    r = live.done(undo0)
    lane.check(done_ok(r, undo0), "Done adds one undo step, the panel follows Keep tool open (D9 C14), Esc closes "
               "it with no step", done_text(r, undo0))
    undo1 = r["undo"]
    rec = stored(live, "CamTop")
    m0 = live.undo() or 0
    ok, _v = live.ex("CAD.CAMERA.SET", name="CamTopMcp", **{k: v for k, v in ((rec or {}).get("camera") or {}).items()
                                                          if k in ("eye", "target", "up")})
    m1 = live.undo() or 0
    lane.check(ok and (undo1 - undo0) == (m1 - m0), "route diff: Done adds the undo steps MCP CAD.CAMERA.SET adds "
               "(GUI %d, MCP %d)" % (undo1 - undo0, m1 - m0))
    cam = (rec or {}).get("camera") or {}
    lane.check(rec is not None and close(cam.get("eye", [0, 0, 0])[0], eye_x + 50.0, 1e-3)
               and close(cam.get("up"), [round(u, 6) for u in up], 1e-3),
               "CAD.CAMERA.GET has CamTop with the typed Eye X and the view's up", str(rec)[:400])
    live.esc_to_idle()

    # 2. a whole perspective camera typed in the panel vs the same keys over MCP (route diff)
    folder = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir())
    photo = str(folder / "p24_w1i_photo.png")
    ok, v = live.ex("CAD.CAMERA.RENDER", camera={"eye": [60.0, -60.0, 40.0], "target": [5.0, 5.0, 5.0]},
                    path=photo, width=64, height=48)
    lane.check(ok and os.path.isfile(photo), "fixture: a reference photo PNG (MCP CAD.CAMERA.RENDER)", str(v)[:200])
    live.open_tool(ACTION)
    typed(live, [("name", "CamFull"), ("eye_x", "60 mm"), ("eye_y", "-60 mm"), ("eye_z", "40 mm"),
                 ("target_x", "5 mm"), ("target_y", "5 mm"), ("target_z", "5 mm"),
                 ("up_x", "0"), ("up_y", "0"), ("up_z", "1"), ("width", "640"), ("height", "480"),
                 ("focal_length", "50 mm"), ("sensor_height", "36 mm"), ("photo", photo), ("photo_opacity", "40")])
    lane.check(choose(live, "projection", "Perspective"), "Projection set to Perspective")
    lane.check(choose(live, "fit", "Visible objects"), "Fit set to Visible objects")
    live.shot("2-full-typed")
    undo0 = live.undo() or 0
    r = live.done(undo0)
    lane.check(done_ok(r, undo0), "Done stores CamFull: one undo step, Keep tool open followed, Esc adds none",
               done_text(r, undo0))
    ok, v = live.ex("CAD.CAMERA.SET", name="CamFullMcp", eye=[60.0, -60.0, 40.0], target=[5.0, 5.0, 5.0],
                    up=[0.0, 0.0, 1.0], projection="perspective", width=640, height=480, focal_length=mm(50),
                    sensor_height=mm(36), fit=True, photo={"file": photo, "opacity": 0.4})
    lane.check(ok, "MCP CAD.CAMERA.SET with the same keys commits", "" if ok else str(v)[:300])
    gui, mcp = stored(live, "CamFull"), stored(live, "CamFullMcp")
    lane.note("CamFull gui=%s mcp=%s" % (gui, mcp))
    d = diff(gui, mcp)
    lane.check(gui is not None and mcp is not None and not d,
               "route diff: the GUI camera equals MCP's for eye/target/up/focal_length/sensor_height/fit/photo", d)
    live.esc_to_idle()

    # 3. orthographic: the typed view height (BUG-2749), not the opening view's
    live.open_tool(ACTION)
    lane.check(choose(live, "projection", "Orthographic"), "Projection set to Orthographic")
    typed(live, [("name", "CamOrtho"), ("eye_x", "0 mm"), ("eye_y", "-100 mm"), ("eye_z", "5 mm"),
                 ("target_x", "5 mm"), ("target_y", "5 mm"), ("target_z", "5 mm"), ("up_x", "0"), ("up_y", "0"),
                 ("up_z", "1"), ("width", "640"), ("height", "480"), ("ortho_height", "123 mm"), ("scale", "0"),
                 ("sensor_height", "24 mm")])
    lane.check(choose(live, "fit", "No"), "Fit set to No")
    before = {k: (live.field(k) or {}).get("value") for k in ("name", "projection", "ortho_height", "fit")}
    undo0 = live.undo() or 0
    r = live.done(undo0)
    lane.note("CamOrtho panel before Done %s; Done: %s" % (before, done_text(r, undo0)))
    ok, v = live.ex("CAD.CAMERA.SET", name="CamOrthoMcp", eye=[0.0, -100.0, 5.0], target=[5.0, 5.0, 5.0],
                    up=[0.0, 0.0, 1.0], projection="orthographic", width=640, height=480, ortho_height=mm(123))
    gui, mcp = stored(live, "CamOrtho"), stored(live, "CamOrthoMcp")
    lane.note("CamOrtho gui=%s mcp=%s" % (gui, mcp))
    lane.check(gui is not None and close(((gui or {}).get("camera") or {}).get("ortho_height"), 123.0),
               "orthographic stores the typed view height 123 mm", str(gui)[:300])
    d = diff(gui, mcp)
    lane.check(gui is not None and mcp is not None and not d, "route diff: orthographic GUI camera equals MCP's", d)
    live.esc_to_idle()

    # 4. Start from a stored camera
    want = ((stored(live, "CamFull") or {}).get("camera") or {}).get("eye")  # read before the panel holds the doc
    live.open_tool(ACTION)
    lane.check(choose(live, "from", "CamFull"), "Start from: CamFull chosen")
    for _ in range(10):  # the fields refill when the choice is applied: read until they settle on it
        panel = live.panel()
        shown = [number(live.field(k, panel)) for k in ("eye_x", "eye_y", "eye_z")]
        if want is not None and close(shown, want, 1e-3):
            break
    lane.check(want is not None and close(shown, want, 1e-3), "Start from fills the fields with CamFull's eye",
               "shown %s stored %s" % (shown, want))
    put(live, "name", "CamCopy")
    undo0 = live.undo() or 0
    r = live.done(undo0)
    lane.check(done_ok(r, undo0), "Done (Start from) commits one step, Esc adds none", done_text(r, undo0))
    copy, full = stored(live, "CamCopy"), stored(live, "CamFull")
    d = diff({"camera": (copy or {}).get("camera")}, {"camera": (full or {}).get("camera")})
    lane.check(copy is not None and not d, "Done stores CamCopy equal to CamFull", d or str(copy)[:200])
    live.esc_to_idle()

    # 6. BUG-3225: an open keep-open panel and MCP. A read is never refused; a change waits only for a typed edit.
    live.open_tool(ACTION)
    live.ptr(action="click", widget="FoamCADOptions", item="Keep tool open", wait_ms=500)
    lane.check(live.keep_open() is True, "BUG-3225: a click ticks Keep tool open", str(live.keep_open()))
    put(live, "name", "CamKeep")
    put(live, "eye_x", "%.4f mm" % (number(live.field("eye_x")) + 20.0))
    undo0 = live.undo() or 0
    live.commit("Done", wait_ms=3000)
    end = time.monotonic() + 30.0
    while (live.undo() or 0) < undo0 + 1 and time.monotonic() < end:
        time.sleep(0.3)
    tool = live.active().get("options_tool")
    lane.check(tool == "CameraPanel" and (live.undo() or 0) == undo0 + 1,
               "BUG-3225: Done stores CamKeep (one step) and the panel stays open and armed (Keep tool open)",
               "open %s, undo %s -> %s" % (tool, undo0, live.undo()))
    ok, v = live.ex("CAD.CAMERA.GET", name="CamKeep")
    lane.check(ok and (artifacts(v, "cameras") or [{}])[0].get("cameras", {}).get("CamKeep") is not None,
               "BUG-3225: MCP CAD.CAMERA.GET reads beside the idle keep-open panel", refusal(v))
    u0 = live.undo() or 0
    ok, v = live.ex("CAD.CAMERA.SET", name="CamBeside", eye=[30.0, -30.0, 30.0], target=[5.0, 5.0, 5.0])
    lane.check(ok and (live.undo() or 0) == u0 + 1 and stored(live, "CamBeside") is not None,
               "BUG-3225: MCP CAD.CAMERA.SET stores beside the idle keep-open panel (one step)",
               "undo %s -> %s; %s" % (u0, live.undo(), refusal(v)))
    if live.active().get("options_tool") != "CameraPanel":  # the agent's change may retire the idle form
        live.esc_to_idle()
        live.open_tool(ACTION)
    put(live, "eye_x", "%.4f mm" % (number(live.field("eye_x")) + 15.0))
    ok, v = live.ex("CAD.CAMERA.GET")
    lane.check(ok, "BUG-3225: MCP CAD.CAMERA.GET reads beside a panel holding a typed edit", refusal(v))
    u0 = live.undo() or 0
    ok, v = live.ex("CAD.CAMERA.SET", name="CamRefused", eye=[31.0, -30.0, 30.0], target=[5.0, 5.0, 5.0])
    error = ((v or {}).get("errors") or [{}])[0] if isinstance(v, dict) else {}
    lane.check(not ok and error.get("code") == "BUSY_DOCUMENT"
               and (error.get("details") or {}).get("reason") == "tool_panel_open" and (live.undo() or 0) == u0,
               "BUG-3225: MCP CAD.CAMERA.SET is refused BUSY_DOCUMENT while the panel holds a typed edit",
               refusal(v))
    lane.check(live.active().get("options_tool") == "CameraPanel",
               "BUG-3225: the refused change leaves the panel and its typed edit open")
    live.esc_to_idle()
    lane.check(stored(live, "CamRefused") is None, "BUG-3225: nothing was stored by the refused change")

    # 5. Esc restores the view and adds nothing
    view0 = live.ui().get("view") or {}
    undo0 = live.undo() or 0
    live.open_tool(ACTION)
    eye_x, target_x = number(live.field("eye_x")), number(live.field("target_x"))
    put(live, "eye_x", "%.4f mm" % (eye_x + 80.0))
    put(live, "target_x", "%.4f mm" % (target_x + 80.0))
    moved = live.ui().get("view") or {}
    live.keys("Escape", wait_ms=1000)
    view1 = live.ui().get("view") or {}
    lane.check(not live.active().get("options_tool"), "one Esc closes the Camera panel")
    lane.check((live.undo() or 0) == undo0, "Esc adds no undo step (%s -> %s)" % (undo0, live.undo()))
    lane.check(not close(view0.get("position"), moved.get("position"), 1e-3)
               and close(view0.get("position"), view1.get("position"), 1e-3),
               "Esc puts the view back", "before %s, preview %s, after Esc %s"
               % (view0.get("position"), moved.get("position"), view1.get("position")))
    live.esc_to_idle()
    lane.note("input retries under load: %s" % getattr(live, "retries", []))
    missed = getattr(live, "missed", [])
    lane.check(not missed, "every typed field took the input (a click that focused no editor typed nothing)",
               str(missed))


L.run(scenario, "p24_w1i_camera_gui_check")
