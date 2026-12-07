# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3752 (PLAN-027 lane D5): PLY and 3MF meshes import through DOC.IMPORT.MESH.

The Mesh reader already reads both; the facade had no op for them, so a scan
(.ply) or a 3D-print file (.3mf) could not be brought in at all. Plain CPython.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
                                     PrintError=lambda *a: None, PrintLog=lambda *a: None)
_APP.ActiveDocument = None
_GUI = types.ModuleType("FoamGui")
_GUI.Selection = types.SimpleNamespace(getSelection=lambda: [])
_GUI.addCommand = lambda *a: None
_GUI.getMainWindow = lambda: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from foamcad.facade.params import DECLARED  # noqa: E402
    from foamcad.prep.handlers import _IMPORT_FORMATS, _MESH_FORMATS  # noqa: E402
    from foamcad.prep.handlers import HANDLERS as PREP  # noqa: E402
    from Gui import commands_document as documents  # noqa: E402
    from Gui import open_router, ribbon_spec  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

OP = "DOC.IMPORT.MESH"


class TestMeshImportOp(unittest.TestCase):
    def test_ply_and_3mf_are_read_as_a_mesh(self):
        self.assertEqual(_IMPORT_FORMATS.get(OP), (".ply", ".3mf"))
        self.assertIn(OP, _MESH_FORMATS)
        self.assertIn(OP, PREP)
        self.assertEqual(DECLARED.get(OP), DECLARED["DOC.IMPORT.STL"])

    def test_the_gui_has_a_command_a_button_and_a_file_filter(self):
        command = documents.COMMANDS["FoamCAD_ImportMesh"]
        self.assertEqual(command.operation_id, OP)
        self.assertIn("FoamCAD_ImportMesh", documents.MODEL_DOCUMENT_TOOLBAR)
        self.assertIn("*.ply", documents._IMPORT_FILTERS[OP])
        self.assertIn("*.3mf", documents._IMPORT_FILTERS[OP])
        self.assertIn("NO units", documents.IMPORT_UNITS[OP])
        buttons = {b.action: b for _t, _g, b in ribbon_spec.iter_buttons()}
        self.assertEqual(buttons["FoamCAD_ImportMesh"].facade, OP)

    def test_options_are_the_mesh_ones(self):
        names = {f.name for f in documents.import_option_fields(OP)}
        self.assertIn("scale", names)
        self.assertNotIn("sew", names)
        self.assertNotIn("to_solid", names)

    def test_open_and_drop_route_ply_and_3mf(self):
        self.assertEqual(open_router.IMPORT_OPS[".ply"], OP)
        self.assertEqual(open_router.IMPORT_OPS[".3mf"], OP)
        self.assertEqual(open_router.classify("scan.PLY"), "import")


if __name__ == "__main__":
    unittest.main()
