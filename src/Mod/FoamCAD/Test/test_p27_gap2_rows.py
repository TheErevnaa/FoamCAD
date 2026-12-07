# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane GAP2: the code parts left open on partly coded rows of lanes B, B2, B3 and C."""

import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui.commands import _default_pull_target, pull_targets  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


def _solid(name, parent=None, shown=True, solids=1):
    return types.SimpleNamespace(Name=name, Shape=types.SimpleNamespace(Solids=[object()] * solids),
                                 ViewObject=types.SimpleNamespace(Visibility=shown),
                                 getParentGeoFeatureGroup=lambda: parent)


class PullTargetBodies(unittest.TestCase):
    """BUG-3675: Pull's Target body list showed the features inside a Body (Chamfer) by internal name."""

    def test_a_body_stands_for_its_features_and_hidden_operands_are_not_offered(self):
        body = types.SimpleNamespace(Name="Body", TypeId="PartDesign::Body")
        pad, chamfer = _solid("Pad", body, shown=False), _solid("Chamfer", body)
        whole = _solid("Body")
        document = types.SimpleNamespace(Objects=[whole, pad, chamfer, _solid("Box", shown=False),
                                                  _solid("Cut"), _solid("Pair", solids=2)])
        self.assertEqual(pull_targets(document), ("Body", "Cut"))
        # a sketch on a face of the Body's Pad (or a pick on the Chamfer) defaults to the Body
        sketch = types.SimpleNamespace(Name="Sketch", Support=None, AttachmentSupport=[(pad, ("Face6",))])
        self.assertEqual(_default_pull_target(sketch, ("Body", "Cut")), "Body")
        self.assertEqual(_default_pull_target(chamfer, ("Body", "Cut")), "Body")


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class OpenFormTitle(unittest.TestCase):
    """BUG-3735: ui_state said options_tool "Pull" while Replace Face was open (the family shares the id)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def test_the_form_title_names_the_tool(self):
        dock = QtWidgets.QDockWidget("Options — Replace Face")
        dock._foamcad_tool_id = "Pull"
        self.assertEqual(self.tools.open_form(dock), (None, None))  # not shown
        dock.show()
        try:
            self.assertEqual(self.tools.open_form(dock), ("Pull", "Options — Replace Face"))
        finally:
            dock.close()
        self.assertEqual(self.tools.open_form(None), (None, None))
        source = Path(self.tools.__file__).read_text(encoding="utf-8")
        self.assertIn('"options_title": open_form(dock)[1]', source)


if __name__ == "__main__":
    unittest.main()
