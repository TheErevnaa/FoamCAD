# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): the effects pause while the view is orbited, panned or zoomed, and come back after it stops.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_navigation_gui_check.py``. With shadows and AO on and
WhileNavigating = Pause all: a camera turn pauses both (the shadow group inactive, the AO pass switched off), and
NavigationResumeDelay after the last move they are back. Pause AO pauses only AO; Keep pauses nothing. Editing the
model (a placement change) moves no camera and pauses nothing; a held turntable keeps the effects on.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (App, add_sun, box, check, finish, navigation, new_doc, note,  # noqa: E402
                                scene_set, settle, top_view, wait_effects)
from pivy import coin  # noqa: E402

from Gui.scene_fx import ambient_occlusion, nodes, shadows  # noqa: E402


def live(view):
    """(shadows active, AO drawn) now."""
    group = nodes.SceneParts(view, shadows.GROUP_NAME).wrapper
    active = bool(group is not None and coin.cast(group.getField("isActive"), "SoSFBool").getValue())
    ao_root = nodes.find_child(view.getSceneGraph(), ambient_occlusion.ROOT_NAME)
    switch = nodes.find_child(ao_root, ambient_occlusion.SWITCH_NAME) if ao_root is not None else None
    return active, bool(switch is not None and switch.whichChild.getValue() != coin.SO_SWITCH_NONE)


def turn(view, deg=3.0):
    camera = view.getCameraNode()
    camera.orientation.setValue(camera.orientation.getValue()
                                * coin.SbRotation(coin.SbVec3f(0, 0, 1), deg * 3.14159265 / 180.0))


def run():
    doc = new_doc("P28Navigation")
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    body = box(doc, "Box", -10, -10, 0, 20, 20, 20)
    add_sun()
    view = top_view(doc, size=150)
    scene_set(shadows=True, ambient_occlusion=True, while_navigating="Pause all", navigation_resume_delay=400)
    check(wait_effects(view, {"shadows", "ambient_occlusion"}), "shadows and AO on")
    check(live(view) == (True, True), "both live while the view is still: %s" % (live(view),))

    for _ in range(5):
        turn(view)
        settle(40)
    state = navigation.state(view)
    note("while orbiting: paused=%s moves=%s live=%s" % (state.paused, state.moves, live(view)))
    check(state.paused and live(view) == (False, False), "Pause all: both pause while the camera turns")
    settle(800)
    check(not navigation.state(view).paused and live(view) == (True, True), "both are back after the delay")

    scene_set(while_navigating="Pause AO")
    settle(300)
    turn(view)
    settle(40)
    check(live(view) == (True, False), "Pause AO: only AO pauses (%s)" % (live(view),))
    settle(800)
    scene_set(while_navigating="Keep")
    settle(300)
    turn(view)
    settle(40)
    check(live(view) == (True, True) and not navigation.state(view).paused, "Keep: nothing pauses")

    scene_set(while_navigating="Pause all")
    settle(800)
    moves = navigation.state(view).moves
    body.Placement = App.Placement(App.Vector(5, 0, 0), App.Rotation())
    doc.recompute()
    settle(60)
    check(not navigation.state(view).paused and navigation.state(view).moves == moves,
          "editing the model is not navigation")
    with navigation.held():
        turn(view)
        settle(40)
        check(live(view) == (True, True), "a held turntable keeps the effects on")
    settle(800)
    scene_set(shadows=False, ambient_occlusion=False)
    check(wait_effects(view, set()), "effects off")


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("P28 SR-2 NAVIGATION GUI CHECK")
