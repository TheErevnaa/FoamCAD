# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): real-time shadows darken the ground under a box lit by a sun.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_shadows_gui_check.py``; the session record is the
result. A 20 mm box on a 200 mm ground plate, a sun from -X at 45 degrees: the box's shadow falls on +X. The pixel
probe compares the ground there with shadows off and on, and the lit ground on -X (it must not change). Also:
SoShadowGroup exists in this Coin, the map size respects GL_MAX_TEXTURE_SIZE, the Shadows button with no casting
light adds a Sun in one undo step, and shadows off removes the group.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (OUT, Gui, add_sun, box, check, finish, frame, fx, new_doc, note,  # noqa: E402
                                probe, scene_set, settle, shadows, top_view, wait_effects)
from pivy import coin  # noqa: E402


def run():
    check(not coin.SoType.fromName("SoShadowGroup").isBad(), "this Coin has SoShadowGroup")
    doc = new_doc("P28Shadows")
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    box(doc, "Box", -10, -10, 0, 20, 20, 20)
    view = top_view(doc, size=120)
    reason = shadows.availability(view)
    note("availability: %r, GL_MAX_TEXTURE_SIZE %d" % (reason, shadows.max_texture_size(view)))
    check(reason == "", "shadows are available on this GPU")

    # the Shadows button with no light that casts adds a Sun, in the same undo step
    undo = doc.UndoCount
    start = time.monotonic()
    Gui.runCommand("FoamCAD_SceneShadows", 0)
    while not fx.light_objects(doc) and time.monotonic() < start + 15:  # BUG-5092: it ends in a worker, later on a busy PC
        settle(50)
    note("the Sun was there after %.0f ms" % ((time.monotonic() - start) * 1000))
    settle(400)
    lights = [fx.read_light(o) for o in fx.light_objects(doc)]
    check(len(lights) == 1 and lights[0].casting, "Shadows with no caster added a casting Sun")
    check(doc.UndoCount == undo + 1, "the toggle and the Sun are one undo step (%d -> %d)" % (undo, doc.UndoCount))
    scene_set(shadows=False)
    for obj in fx.light_objects(doc):
        doc.removeObject(obj.Name)
    add_sun(azimuth=270.0, elevation=45.0)
    check(wait_effects(view, set()), "shadows off: no shadow group in the view")
    off = frame(view)
    shade_off, lit_off = probe(view, off, (20, 0, 0)), probe(view, off, (-30, 0, 0))

    scene_set(shadows=True, shadow_darkness=0.8)
    check(wait_effects(view, {"shadows"}), "shadows on: the view draws them")
    on = frame(view)
    on.save(str(OUT / "shadows_on.png"))
    shade_on, lit_on = probe(view, on, (20, 0, 0)), probe(view, on, (-30, 0, 0))
    note("ground in the shadow: off %d, on %d; lit ground: off %d, on %d" % (shade_off, shade_on, lit_off, lit_on))
    check(shade_on < shade_off - 25, "the ground under the box's shadow is darker with shadows on")
    check(abs(lit_on - lit_off) <= 20, "the lit ground keeps its brightness")

    group = view.getSceneGraph()
    found = coin.SoSearchAction()
    found.setName(shadows.GROUP_NAME)
    found.apply(group)
    path = found.getPath()
    check(path is not None, "the model is inside FoamCADShadows")
    if path is not None:
        node = path.getTail()
        precision = coin.cast(node.getField("precision"), "SoSFFloat").getValue()
        size = precision * shadows.max_texture_size(view)
        check(size <= shadows.max_texture_size(view), "the shadow map fits GL_MAX_TEXTURE_SIZE (%.0f px)" % size)
    for quality in ("Low", "Medium", "High"):
        scene_set(shadow_quality=quality)
        settle(200)
        check(wait_effects(view, {"shadows"}), "quality %s keeps the shadows" % quality)

    scene_set(shadows=False)
    check(wait_effects(view, set()), "shadows off again removes the group")
    after = frame(view)
    check(abs(probe(view, after, (20, 0, 0)) - shade_off) <= 12, "the ground is as bright as before")


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("P28 SR-2 SHADOWS GUI CHECK")
