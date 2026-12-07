# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X14 live check: the Motion card's Create and run is one undo step (BUG-3464).

The fixture is a grounded box and a cylinder on a Revolute joint whose frame-0 pose moves the cylinder (the case
that left two undo steps: MOTION.CREATE, then MOTION.RUN frame 0). Through the ribbon (Assembly > Motion...) and the
card's FoamCADMotionRun button, input tools only:

- the motion is created and its frames solved (the card reports them);
- exactly one undo step; one Undo removes the motion and puts the cylinder back where it was;
- the card's slider still shows a frame (MOTION.RUN, the card's scrub, unchanged);
- the MCP route: CAD.ASSEMBLY.MOTION.CREATE run=True is one undo step and returns the motion.run report.

Run: python Distribution/gui_slot.py <lane> --runtime p24-x14 --script Test/w7x14_motion_p24_gui_check.py --json <out>
"""

import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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


def fixture(live, lane, tag, y):
    mm = live.mm
    asm = "Asm" + tag
    steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="MA" + tag, length=mm(10), width=mm(10), height=mm(10),
                                           position=[mm(0), mm(y), mm(0)])),
             ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="MD" + tag, radius=mm(3), height=mm(10),
                                           position=[mm(-20), mm(y), mm(0)])),
             ("CAD.ASSEMBLY.CREATE", dict(name=asm)),
             ("CAD.ASSEMBLY.INSERT", dict(assembly=asm, source="MA" + tag, name="MLA" + tag)),
             ("CAD.ASSEMBLY.INSERT", dict(assembly=asm, source="MD" + tag, name="MLD" + tag)),
             ("CAD.ASSEMBLY.GROUND", dict(assembly=asm, target="MLA" + tag)),
             ("CAD.ASSEMBLY.JOINT.CREATE", dict(assembly=asm, joint_type="Revolute", name="MR" + tag,
                                                reference1="%s.MLA%s.Face6" % (asm, tag),
                                                reference2="%s.MLD%s.Face2" % (asm, tag)))]
    bad = [(op, errors(r)) for op, p in steps for ok, r in [live.ex(op, **p)] if not ok]
    lane.check(not bad, "fixture %s: a grounded box and a cylinder on a Revolute joint" % asm, bad)
    live.gui(lambda d: d.recompute())
    return asm, "MLD" + tag


def placement(live, name):
    return live.gui(lambda d: [round(v, 6) for v in list(d.getObject(name).Placement.Base)
                               + list(d.getObject(name).Placement.Rotation.Q)])


def motions(live):
    return sorted(live.gui(lambda d: [o.Name for o in d.Objects if hasattr(o, "Formula")]))


def card_status(_doc):
    from PySide6 import QtWidgets
    for top in _qt_live.top_level_widgets():
        label = top.findChild(QtWidgets.QLabel, "FoamCADMotionStatus")
        if label is not None and label.isVisible():
            return label.text() if "solved" in label.text() or "failed" in label.text() else None
    return None


def slider(_doc):
    from PySide6 import QtWidgets
    for top in _qt_live.top_level_widgets():
        s = top.findChild(QtWidgets.QSlider, "FoamCADMotionSlider")
        if s is not None and s.isVisible():
            return {"enabled": s.isEnabled(), "max": s.maximum(), "value": s.value()}
    return None


def close_card(live):
    for _ in range(3):
        if not any(d.get("objectName") == "FoamCADAssemblyMotionCard" for d in live.ui().get("dialogs") or []):
            return
        live.ptr(action="click", widget="FoamCADAssemblyMotionCard", item="Close", wait_ms=800)


def card_run(live, lane):
    asm, moving = fixture(live, lane, "G", 260)
    live.esc_to_idle()
    live.select(asm)
    live.open_tool("FoamCAD_AssemblyMotion", wait_ms=2000)
    card = wait_for(lambda: next((d for d in live.ui().get("dialogs") or []
                                  if d.get("objectName") == "FoamCADAssemblyMotionCard"), None), 8)
    before_pose = placement(live, moving)
    before = motions(live)
    undo0 = live.undo() or 0
    live.ptr(action="click", widget="FoamCADMotionRun", wait_ms=2000)
    shown = wait_for(lambda: live.gui(card_status), 30)
    time.sleep(1.0)  # a second step, if any, would land after the report
    undo = live.undo() or 0
    after_pose = placement(live, moving)
    made = [m for m in motions(live) if m not in before]
    live.shot("3464_card_solved")
    lane.note("frame-0 pose of %s: %s -> %s" % (moving, before_pose, after_pose))
    lane.check(bool(card) and bool(shown) and "solved" in shown and len(made) == 1,
               "BUG-3464: Motion card, Create and run creates the motion and solves its frames",
               "card %s, status %r, new motions %s" % (bool(card), shown, made))
    lane.check(undo == undo0 + 1, "BUG-3464: Create and run is exactly one undo step",
               "undo %s -> %s (pose moved: %s)" % (undo0, undo, before_pose != after_pose))
    frames = live.gui(slider)
    lane.check(bool(frames) and frames["enabled"] and frames["max"] >= 1,
               "BUG-3464: the solved frames can still be scrubbed (slider enabled)", text(frames))
    close_card(live)
    live.esc_to_idle()
    live.open_tool("Std_Undo", wait_ms=1500)
    gone = wait_for(lambda: (lambda m: m if not [x for x in m if x in made] else None)(motions(live)), 8)
    pose = placement(live, moving)
    lane.check(gone is not None and pose == before_pose and (live.undo() or 0) == undo0,
               "BUG-3464: one Undo removes the motion and puts the moved part back",
               "motions %s, pose %s (before %s), undo %s" % (motions(live), pose, before_pose, live.undo()))


def mcp_run(live, lane):
    asm, moving = fixture(live, lane, "H", 320)
    undo0 = live.undo() or 0
    ok, reply = live.ex("CAD.ASSEMBLY.MOTION.CREATE", assembly=asm, joint="MRH", run=True)
    undo = live.undo() or 0
    ops = [a.get("payload", {}).get("operation") for a in (reply.get("artifacts") or [])] if ok else []
    run = next((a.get("payload") for a in reply.get("artifacts") or []
                if a.get("payload", {}).get("operation") == "motion.run"), None) if ok else None
    lane.check(ok and undo == undo0 + 1 and run is not None and run.get("frames", 0) >= 2,
               "BUG-3464: MCP CAD.ASSEMBLY.MOTION.CREATE run=True is one undo step with the motion.run report",
               "ok %s, undo %s -> %s, artifacts %s, frames %s, errors %s"
               % (ok, undo0, undo, ops, (run or {}).get("frames"), errors(reply) if not ok else ""))


def scenario(live, lane):
    live.c.tool("view_set", camera="iso", fit="all")
    for part in (card_run, mcp_run):
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failed check, the rest still run
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
    lane.note("input retries: %s" % (getattr(live, "retries", [])[:10],))


L.run(scenario, "w7x14_motion", timeout=900)
