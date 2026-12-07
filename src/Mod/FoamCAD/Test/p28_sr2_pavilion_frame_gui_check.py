# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): GUI-thread frame time on the pavilion with shadows, catcher and AO, recorded.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_pavilion_frame_gui_check.py``. The pavilion
(``FOAMCAD_BLOCK_PAVILION``, default the vents50 STEP) in an axonometric view; for each case 30 synchronous frames
(each finished on the GPU) while still and while orbiting 2 degrees a frame: effects off, shadows, AO, catcher,
all three with WhileNavigating = Keep (the worst case) and all three with Pause all (the default). The PLAN-019
stall monitor's GUI-thread stalls over each window are recorded with it. The numbers go to
``p28_sr2_pavilion_frames.json`` in the evidence folder.

Pass: every case ran and was recorded; while orbiting with Pause all the frame costs no more than with the effects
off plus 50 % (the pause works); turning the effects on does not stall the GUI thread over 250 ms (the bounds are
measured on a worker).
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (App, Gui, check, finish, navigation, new_doc, note, render_ms, rig,  # noqa: E402
                                scene_set, settle, wait_effects, write_json)
import Part  # noqa: E402

from Gui import stall_monitor  # noqa: E402

PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or "N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step"
CASES = (
    ("off", {}, set()),
    ("shadows", {"shadows": True}, {"shadows"}),
    ("ao", {"ambient_occlusion": True}, {"ambient_occlusion"}),
    ("catcher", {"shadow_catcher": True}, {"shadow_catcher"}),
    ("all_keep", {"shadows": True, "ambient_occlusion": True, "shadow_catcher": True, "while_navigating": "Keep"},
     {"shadows", "ambient_occlusion", "shadow_catcher"}),
    ("all_pause", {"shadows": True, "ambient_occlusion": True, "shadow_catcher": True,
                   "while_navigating": "Pause all"}, {"shadows", "ambient_occlusion", "shadow_catcher"}),
)
RESET = {"shadows": False, "ambient_occlusion": False, "shadow_catcher": False, "while_navigating": "Pause all"}


def stalls(since):
    monitor = stall_monitor.active()
    if monitor is None:
        return None
    events = [e for e in monitor.events[since:]]
    return {"count": len(events), "max_blocked_ms": round(max((e["blocked_ms"] for e in events), default=0.0), 1)}


def run():
    doc = new_doc("P28Pavilion")
    body = doc.addObject("Part::Feature", "Pavilion")
    body.Shape = Part.read(PAVILION)
    doc.recompute()
    view = Gui.getDocument(doc.Name).activeView()
    view.setAnimationEnabled(False)
    view.viewAxonometric()
    view.fitAll()
    settle(500)
    invoke_sun()
    note("pavilion: %d faces, view %s, stall monitor %s" % (len(body.Shape.Faces), view.getSize(),
                                                          "on" if stall_monitor.active() else "off"))
    record = {"model": PAVILION, "faces": len(body.Shape.Faces), "view": list(view.getSize()), "cases": {}}
    for name, params, wanted in CASES:
        scene_set(**RESET)
        wait_effects(view, set())
        monitor = stall_monitor.active()
        since = len(monitor.events) if monitor is not None else 0
        t0 = time.perf_counter()
        if params:
            scene_set(**params)
        built = wait_effects(view, wanted, timeout_s=30.0)
        switch_s = time.perf_counter() - t0
        switch_stalls = stalls(since)
        check(built, "%s: the view draws %s" % (name, sorted(wanted) or "no effect"))
        still = render_ms(view, 30, 0.0)
        since = len(monitor.events) if monitor is not None else 0
        orbit = render_ms(view, 30, 2.0)
        settle(600)  # the pause ends
        record["cases"][name] = {"still": still, "orbit": orbit, "switch_on_s": round(switch_s, 2),
                                 "switch_on_stalls": switch_stalls, "orbit_stalls": stalls(since)}
        note("%s: still %s, orbit %s, switched on in %.2f s, stalls %s" % (name, still, orbit, switch_s,
                                                                         switch_stalls))
        if switch_stalls is not None:
            check(switch_stalls["max_blocked_ms"] <= 250.0,
                  "%s: switching on never blocks the GUI thread over 250 ms (%.1f ms)"
                  % (name, switch_stalls["max_blocked_ms"]))
    cases = record["cases"]
    check(len(cases) == len(CASES), "every case was recorded")
    # Lane R: the frame time of this session jumps between ~1 ms and the display's refresh interval (~11 ms, the
    # swap waits for vblank) and stays there, whatever the scene holds (effects off included). Measured minutes
    # apart, "off" and "all_pause" can land in different regimes, so they are compared in pairs taken back to back.
    pairs, paused_flags = [], []
    for _round in range(3):
        pair = []
        for params, wanted in ((RESET, set()), (dict(CASES[-1][1]), CASES[-1][2])):
            scene_set(**params)
            wait_effects(view, wanted, timeout_s=30.0)
            pair.append(render_ms(view, 30, 2.0)["median_ms"])
            if wanted:
                state = navigation.state(view)
                paused_flags.append(bool(state is not None and state.paused))
            settle(600)
        pairs.append(pair)
    record["paired_orbit_ms"] = pairs
    note("paired orbit medians [off, all_pause]: %s" % pairs)
    check(paused_flags and all(paused_flags), "Pause all: the effects were paused at the end of every orbit %s"
          % paused_flags)
    off = sorted(p[0] for p in pairs)[1]
    paused = sorted(p[1] for p in pairs)[1]
    check(paused <= off * 1.5 + 2.0, "orbiting with Pause all costs about what no effects cost (%.1f vs %.1f ms)"
          % (paused, off))
    scene_set(**RESET)
    write_json("p28_sr2_pavilion_frames.json", record)
    note("rig status: %s" % rig.sync_view(view, doc))


def invoke_sun():
    from Gui.commands import invoke

    invoke("CAD.SCENE.RIG", rig="Sun")
    settle(200)


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    for open_name in list(App.listDocuments()):
        App.closeDocument(open_name)
    finish("P28 SR-2 PAVILION FRAME GUI CHECK")
