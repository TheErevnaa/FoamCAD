# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A3 (SR-2): a capture contains the effects the view shows.

Run with ``Distribution/gui_evidence.py --script Test/p28_sr2_capture_gui_check.py``. A box on a plate, a sun from
-X, shadows on: Capture (``commands_views.save_image``) and MCP ``view_capture`` (``agent_session.capture_view``)
with the current background keep the box's shadow (pixel probe against the same capture with shadows off), at the
view's own aspect and at a wider and a taller one. A white background falls back to the offscreen renderer and the
MCP reply says so (``effects_note``).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (OUT, add_sun, box, check, finish, new_doc, note, scene_set,  # noqa: E402
                                settle, top_view, wait_effects)
from PySide6 import QtGui  # noqa: E402
from pivy import coin  # noqa: E402

from Gui import commands_views  # noqa: E402
from Gui.agent_session import capture_view  # noqa: E402
from Gui.scene_fx import capture  # noqa: E402

SHADE, LIT = (20, 0, 0), (-30, 0, 0)


def image_probe(view, path, point, r=3):
    """Grey at world ``point`` in a capture at ``path`` taken with ``view``'s camera (the capture's own aspect)."""
    image = QtGui.QImage(str(path))
    camera = view.getCameraNode()
    aspect = image.width() / max(image.height(), 1)
    volume = camera.getViewVolume(aspect)
    if aspect < 1.0:  # Coin's ADJUST_CAMERA: a tall image keeps the camera's height across its width
        volume.scale(1.0 / aspect)
    screen = volume.projectToScreen(coin.SbVec3f(*point))
    x, y = int(round(screen[0] * image.width())), int(round((1.0 - screen[1]) * image.height()))
    values = sorted(QtGui.QColor(image.pixel(min(max(x + i, 0), image.width() - 1),
                                             min(max(y + j, 0), image.height() - 1))).value()
                    for i in range(-r, r + 1) for j in range(-r, r + 1))
    return values[len(values) // 2]


def shots(view, doc, tag):
    width, height = view.getSize()
    out = {}
    for label, size in (("own", (width, height)), ("wide", (int(height * 2.2), height)),
                        ("tall", (width, int(width * 1.3)))):
        path = OUT / ("capture_%s_%s.png" % (tag, label))
        commands_views.save_image(str(path), size, "Current", view)
        out[label] = (image_probe(view, path, SHADE), image_probe(view, path, LIT), capture.LAST[0])
    path = OUT / ("mcp_%s.png" % tag)
    reply = capture_view(doc, {"path": str(path), "width": 800, "height": 600, "view": "current", "fit": False})
    out["mcp"] = (image_probe(view, path, SHADE), image_probe(view, path, LIT), reply)
    return out


def run():
    doc = new_doc("P28Capture")
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    box(doc, "Box", -10, -10, 0, 20, 20, 20)
    add_sun(azimuth=270.0, elevation=45.0)
    view = top_view(doc, size=120)
    check(wait_effects(view, set()), "no effects to start with")
    off = shots(view, doc, "off")
    scene_set(shadows=True, shadow_darkness=0.8)
    check(wait_effects(view, {"shadows"}), "shadows on")
    on = shots(view, doc, "on")
    for label in ("own", "wide", "tall", "mcp"):
        note("%s: shade off %d on %d, lit off %d on %d" % (label, off[label][0], on[label][0], off[label][1],
                                                            on[label][1]))
        check(on[label][0] < off[label][0] - 25, "%s capture contains the shadow" % label)
        check(abs(on[label][1] - off[label][1]) <= 20, "%s capture: the lit ground is unchanged" % label)
    check(on["own"][2]["method"] == "frame", "Capture took the effect-rendered frame")
    reply = on["mcp"][2]
    check(reply.get("effects") == ["shadows"], "view_capture reply lists the effects: %r" % reply.get("effects"))
    white = capture_view(doc, {"path": str(OUT / "mcp_white.png"), "width": 640, "height": 480, "view": "current",
                               "fit": False, "background": "white"})
    note("white background note: %r" % white.get("effects_note"))
    check(bool(white.get("effects_note")) and "offscreen" in white["effects_note"],
          "a white background falls back to the offscreen renderer and says so")
    settle(200)
    check(wait_effects(view, {"shadows"}), "the view keeps its shadows after the captures")
    scene_set(shadows=False)
    check(wait_effects(view, set()), "shadows off")


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("P28 SR-2 CAPTURE GUI CHECK")
