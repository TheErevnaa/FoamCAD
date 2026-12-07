# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1250 -- vertex "Set rotation centre".

Selects a Box vertex, runs the menu action ``@set_rotation_centre``, reads ``view.getRotationCenter()``, then orbits
with a real mouse drag and checks the camera turned while the pinned vertex stayed put on screen. ``@reset_rotation_centre``
clears the pin. Needs the NavigationStyle / View3DPy change built.
"""
import math
import sys
import traceback
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from viewport_fixture import Counter, Fixture  # noqa: E402


def main():
    counts = Counter("ROTATION CENTRE")
    check = counts.check
    fx = Fixture("rotation_centre")
    try:
        from Gui import statusbar, viewport_menu
        from Gui.viewport_menu import Pick

        view = fx.view
        # the style is set before the pivot is pinned: a style change makes a new style object without the pin
        style = view.getNavigationType()
        view.setNavigationType("Gui::CADNavigationStyle")
        fx.settle(10)
        check("the view has the pivot API", hasattr(view, "setRotationCenter") and hasattr(view, "getRotationCenter"))
        check("no pivot is pinned at start", view.getRotationCenter() is None)

        vertex = fx.box.Shape.Vertexes[6]  # a corner away from the origin
        number = 7
        model = viewport_menu.menu_model([Pick(fx.doc.Name, "Box", "Vertex%d" % number, "Part::Feature", "Box")], "Vertex")
        check("the menu offers Set rotation centre for a vertex",
              any(r.key == "@set_rotation_centre" for r in model), [r.label for r in model])

        fx.select(("Box", "Vertex%d" % number))
        viewport_menu.activate("@set_rotation_centre")
        fx.settle(20)
        centre = view.getRotationCenter()
        check("the pivot is the vertex", centre is not None and all(abs(a - b) < 1e-3 for a, b in zip(centre, tuple(vertex.Point))),
              (centre, tuple(vertex.Point)))

        fx.Gui.Selection.clearSelection()
        fx.settle(20)
        before_q = tuple(view.getCameraOrientation().Q)
        sx0, sy0 = view.getPointOnScreen(vertex.Point)
        # orbit from a blank corner of the canvas (not on a body) so the press does not start a pick.
        # W7-X27: in FoamCAD's default CAD style a plain right-drag does not navigate (stock behaviour, measured
        # in viewport_rmb_gui_check); that style orbits with the middle button held, then the right button.
        p0 = fx.QtCore.QPoint(fx.canvas.width() // 2, fx.canvas.height() - 30)
        p1 = fx.QtCore.QPoint(p0.x() + 140, p0.y() - 10)
        Qt, test = fx.QtCore.Qt, fx.QtTest.QTest
        test.mousePress(fx.canvas, Qt.MiddleButton, Qt.NoModifier, p0)
        test.qWait(30)
        test.mousePress(fx.canvas, Qt.RightButton, Qt.NoModifier, p0)
        test.qWait(30)
        for i in range(1, 13):
            test.mouseMove(fx.canvas, fx.QtCore.QPoint(p0.x() + (p1.x() - p0.x()) * i // 12, p0.y() + (p1.y() - p0.y()) * i // 12))
            test.qWait(25)
        test.mouseRelease(fx.canvas, Qt.RightButton, Qt.NoModifier, p1)
        test.qWait(30)
        test.mouseRelease(fx.canvas, Qt.MiddleButton, Qt.NoModifier, p1)
        fx.settle(30)
        after_q = tuple(view.getCameraOrientation().Q)
        sx1, sy1 = view.getPointOnScreen(vertex.Point)
        # The camera turn is the rotation angle between the two orientations: a drag low in the canvas mostly rolls
        # the camera about the view axis, which the view direction alone does not show (W7-X27, probe_orbit).
        dot = min(1.0, abs(sum(a * b for a, b in zip(before_q, after_q))))
        turned = math.degrees(2.0 * math.acos(dot))
        check("the real drag turned the camera (more than 5 degrees)", turned > 5.0, (round(turned, 1), before_q, after_q))
        check("the pinned vertex stayed within 6 px on screen",
              abs(sx1 - sx0) <= 6 and abs(sy1 - sy0) <= 6, ((sx0, sy0), (sx1, sy1)))

        viewport_menu.activate("@reset_rotation_centre")
        fx.settle(10)
        check("Reset rotation centre clears the pin", view.getRotationCenter() is None)
        view.setNavigationType(style)
    except Exception:
        traceback.print_exc()
        check("rotation centre check completes without exception", False)
    finally:
        try:
            fx.view.setRotationCenter()
        except Exception:  # noqa: BLE001
            pass
        fx.close()
    return counts.finish()


if __name__ in ("__main__", "rotation_centre_gui_check"):
    sys.exit(main())
