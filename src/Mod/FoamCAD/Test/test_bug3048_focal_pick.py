# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3048: a drop or drag point is read on the focal plane in Coin pixels (y up), not Qt's y-down pixels.

`Gui/assembly_drop.drop_point` and the assembly review drag (`commands_assembly_review._focal`) handed
`getPointOnFocalPlane` the Qt point, so the model point came out mirrored top-to-bottom. Stubbed FoamGui.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import assembly_drop  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

ROOT = Path(__file__).resolve().parents[1]


class _Point:
    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class _View:
    def __init__(self, target):
        self.target, self.asked = target, []

    def graphicsView(self):  # noqa: N802 - FoamCAD API
        return self.target

    def getSize(self):  # noqa: N802 - FoamCAD API
        return (400, 300)

    def getPointOnFocalPlane(self, x, y):  # noqa: N802 - FoamCAD API
        self.asked.append((x, y))
        return mock.Mock(x=float(x), y=float(y), z=0.0)


class DropPointTests(unittest.TestCase):
    def test_the_drop_point_is_flipped_into_coin_pixels(self):
        target = mock.Mock()
        target.devicePixelRatioF.return_value = 1.0
        target.mapFromGlobal.side_effect = lambda point: point
        view = _View(target)
        widget = mock.Mock()
        widget.mapToGlobal.side_effect = lambda point: point
        event = mock.Mock()
        event.position.return_value.toPoint.return_value = _Point(100, 50)
        import FoamGui  # the stub

        FoamGui.ActiveDocument.ActiveView = view
        assembly_drop.drop_point(widget, event)
        self.assertEqual(view.asked, [(100, 300 - 50 - 1)])

    def test_the_review_drag_converts_too(self):
        source = (ROOT / "Gui" / "commands_assembly_review.py").read_text(encoding="utf-8")
        body = source[source.index("    def _focal(self, widget, event):"):]
        body = body[:body.index("\n    def ", 10)]
        self.assertIn("_to_coin(view, target, pos.x(), pos.y())", body)
        self.assertIn("getPointOnFocalPlane(int(x), int(y))", body)


if __name__ == "__main__":
    unittest.main()
