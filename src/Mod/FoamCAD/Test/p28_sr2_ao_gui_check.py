# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): ambient occlusion darkens a concave corner.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_ao_gui_check.py``. A 30 mm box standing on a ground
plate, seen from the top: the ground right beside the box's wall is a concave corner, the ground 60 mm away is open.
With AO on the corner must get darker relative to the open ground; with AO off both are lit alike. Also: radius 0
is automatic (6 % of the scene), a transparent box is left out of the pass (ShowRoom parity AO08: the corner is lit
as with AO off) and casts occlusion again once opaque, the quality levels build, and AO off removes the pass.

BUG-4138: the transparent step used to read the frame 250 ms after the change, before the rig's 400 ms poll had
taken the box out of the pass, so it passed on a stale pass (contrast 20) or failed once the poll had run (0).
It now waits until the pass holds exactly the boxes it should.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (OUT, box, check, finish, frame, fx, new_doc, note, probe, rig,  # noqa: E402
                                scene_set, settle, top_view, wait_effects)
from Gui.scene_fx import nodes  # noqa: E402

CORNER, OPEN = (16.5, 0, 0), (60, 0, 0)


def ao_holds(view, obj, timeout_s=5.0):
    """Wait until the AO pass of ``view`` holds ``obj``'s view root or not; returns whether it holds it."""
    address = nodes.node_address(obj.ViewObject.RootNode)
    want = not nodes._see_through(obj)
    deadline = time.monotonic() + timeout_s
    while True:
        mirrors = rig._MIRRORS.get(id(view))
        group = mirrors.ao if mirrors is not None else None
        held = group is not None and any(nodes.node_address(group.getChild(i)) == address
                                         for i in range(group.getNumChildren()))
        if held == want or time.monotonic() > deadline:
            settle(250)  # one more frame with the pass rebuilt
            return held
        settle(50)


def contrast(view):
    image = frame(view)
    return probe(view, image, OPEN, 2) - probe(view, image, CORNER, 2), image


def run():
    doc = new_doc("P28AO")
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    body = box(doc, "Box", -15, -15, 0, 30, 30, 30)
    view = top_view(doc, size=160)
    check(wait_effects(view, set()), "AO off: no pass in the view")
    before, _ = contrast(view)

    scene_set(ambient_occlusion=True, ao_intensity=2.0, ao_radius=0)
    check(wait_effects(view, {"ambient_occlusion"}), "AO on: the view draws the pass")
    on, image = contrast(view)
    image.save(str(OUT / "ao_on.png"))
    note("open minus corner grey: off %d, on %d" % (before, on))
    check(on >= before + 12, "the concave corner is darker with AO on")
    box_now = rig.scene_bounds(doc)
    check(box_now is not None and abs(fx.ao_radius(0, box_now) - fx.auto_ao_radius(box_now)) < 1e-9
          and fx.ao_radius(0, box_now) > 0, "radius 0 is automatic: %.2f mm" % fx.ao_radius(0, box_now or (0,) * 6))

    body.ViewObject.Transparency = 70
    doc.recompute()
    check(wait_effects(view, {"ambient_occlusion"}), "AO stays on with a transparent box")
    check(not ao_holds(view, body), "the 70 % transparent box is left out of the AO pass (AO08)")
    see_through, _ = contrast(view)
    note("open minus corner grey with the box 70 %% transparent: %d" % see_through)
    check(abs(see_through - before) <= 6 and see_through <= on - 12,
          "a transparent object casts no occlusion: the corner is lit as with AO off (AO08)")
    body.ViewObject.Transparency = 0
    doc.recompute()
    check(ao_holds(view, body), "the box is back in the AO pass once opaque")
    opaque_again, _ = contrast(view)
    note("open minus corner grey with the box opaque again: %d" % opaque_again)
    check(opaque_again >= before + 12, "the opaque box darkens the corner again")

    for quality in ("Low", "Medium", "High"):
        scene_set(ao_quality=quality)
        check(wait_effects(view, {"ambient_occlusion"}), "quality %s builds" % quality)
    scene_set(ambient_occlusion=False)
    check(wait_effects(view, set()), "AO off removes the pass")
    after, _ = contrast(view)
    check(abs(after - before) <= 6, "the corner is back to its plain shading")


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("P28 SR-2 AO GUI CHECK")
