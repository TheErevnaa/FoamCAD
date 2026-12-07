# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): the shadow catcher shows a shadow with no floor object.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_catcher_gui_check.py``. A box alone (no ground, no
plate) and a sun from -X: with the catcher on, the background beside the box on +X darkens; on -X it does not.
Also: no object is added to the document, the catcher sits at the lowest point, a light 5 degrees high is held at the
upstream slope 0.25, and moving the camera does not rebuild the catcher (it is redrawn only when the model or a light changes).
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (OUT, add_sun, box, check, finish, frame, fx, new_doc, note, probe,  # noqa: E402
                                scene_set, settle, top_view, wait_effects)
from Gui.commands import invoke  # noqa: E402
from Gui.scene_fx import nodes, shadow_catcher  # noqa: E402


def catcher_state(view):
    """The catcher's fitted state: "box|direction|darkness|softness" ("" when there is no catcher)."""
    root = nodes.find_child(view.getSceneGraph(), shadow_catcher.ROOT_NAME)
    info = shadow_catcher._find(root, "State") if root is not None else None
    return info.string.getValue().getString() if info is not None else ""


def run():
    doc = new_doc("P28Catcher")
    box(doc, "Box", -10, -10, 5, 20, 20, 20)  # lowest point z = 5
    add_sun(azimuth=270.0, elevation=45.0)
    view = top_view(doc, size=120)
    # Lane R: the probes read the bare background, which comes from the profile the session copies (the owner's
    # Dark pack: #1f1f1f, where a 0.8 darkness can only take 25 grey levels off). A plain mid grey for this view
    # only (no preference is written) makes the probe independent of the profile.
    viewer = view.getViewer()
    viewer.setGradientBackground("NONE")
    viewer.setBackgroundColor(0.6, 0.6, 0.6)
    settle(200)
    shapes = [o.Name for o in doc.Objects if hasattr(o, "Shape")]
    off = frame(view)
    beside_off, other_off = probe(view, off, (22, 0, 5)), probe(view, off, (-22, 0, 5))

    scene_set(shadow_catcher=True, shadow_darkness=0.8)
    check(wait_effects(view, {"shadow_catcher"}), "catcher on: the view draws it")
    on = frame(view)
    on.save(str(OUT / "catcher_on.png"))
    beside_on, other_on = probe(view, on, (22, 0, 5)), probe(view, on, (-22, 0, 5))
    note("background on +X: off %d, on %d; on -X: off %d, on %d" % (beside_off, beside_on, other_off, other_on))
    check(beside_on < beside_off - 25, "the catcher's shadow darkens the background on +X")
    check(abs(other_on - other_off) <= 12, "the lit side (-X) stays as it was")
    check([o.Name for o in doc.Objects if hasattr(o, "Shape")] == shapes, "no floor object was added")
    state = catcher_state(view)
    note("catcher state: %s" % state)
    fitted = [float(v) for v in state.split("|")[0].split(",")] if "|" in state else []
    check(len(fitted) == 6 and abs(fitted[2] - 5.0) < 1e-3, "the catcher sits at the lowest point (z = 5)")

    camera = view.getCameraNode()
    before = catcher_state(view)
    x, y, z = camera.position.getValue().getValue()
    camera.position.setValue(x + 5, y, z)
    settle(400)
    check(catcher_state(view) == before, "moving the camera does not redraw the catcher")

    for obj in fx.light_objects(doc):
        invoke("CAD.SCENE.LIGHT.SET", light=obj.Name, elevation=5.0)
    settle(600)
    after = catcher_state(view)
    check(after != before, "a light change redraws the catcher")
    direction = [float(v) for v in after.split("|")[1].split(",")] if "|" in after else [0, 0, -1]
    used = fx.clamp_elevation(direction)
    expected = math.degrees(math.atan(0.25 / math.cos(math.radians(5.0))))
    check(abs(fx.elevation_deg(used) - expected) < 1e-3,
          "a 5 degree light is held at the upstream slope 0.25 (%.2f degrees)" % expected)
    _cx, _cy, side, _z0 = fx.catcher_footprint(fitted or (0, 0, 0, 1, 1, 1), direction)
    # PC (CA02) holds the light's unit z at -0.25: a shadow is at most 1 / 0.25 = 4 heights long, so the footprint
    # of the 20 mm box is at most (20 + 4 * 20) plus the margins (the old 15 degree rule gave 117 mm)
    longest = (20 + 20 / fx.CATCHER_MIN_SLOPE) * (1.0 + 2.0 * fx.CATCHER_MARGIN)
    check(side <= longest + 1e-6, "the clamped shadow stays finite (catcher %.1f mm wide, at most %.1f)"
          % (side, longest))

    scene_set(shadow_catcher=False)
    check(wait_effects(view, set()), "catcher off removes it")


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("P28 SR-2 CATCHER GUI CHECK")
