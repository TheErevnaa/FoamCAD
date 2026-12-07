# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11, run R14-A: rows fixed in source that the GUI replays (BUG-4380, BUG-4296).

4380: Pull on a face of an assembly component whose part is in another file, with Up to picked: Done said
"No object named 'Chamfer'". The face resolves to the part file's feature; invoke maps it back through the selection,
but the Up to pick has replaced the selection by Done. Pull now reads the component when it opens, as Move Face does
(BUG-4118), and every request names it.

4296: Zebra / Isophote drew black on the integrated AMD GPU. The shaders carry no #version (GLSL 1.10), where
``mat3(mat4)`` is not allowed; AMD's compiler refuses the fragment stage. The rotation is built from columns.
"""
import re
import unittest
from pathlib import Path
try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules

_ROOT = Path(__file__).resolve().parent.parent


def _class_block(path, name):
    source = (_ROOT / path).read_text(encoding="utf-8")
    block = source[source.index("class %s(" % name):]
    return block[:block.index(chr(10) + "class ", 10)]


class PullOnAComponentOfAnotherFile(unittest.TestCase):
    def test_pull_reads_the_component_before_its_params(self):
        block = _class_block("Gui/commands.py", "Pull")
        self.assertIn('picked_component(FoamGui.Selection.getSelectionEx("", 0))', block)
        self.assertIn("base = picked_base(obj, ", block)
        self.assertLess(block.index("base = picked_base("), block.index("def params"))

    def test_no_request_names_the_picked_feature(self):
        block = _class_block("Gui/commands.py", "Pull")
        params = block[block.index("def params"):]
        self.assertNotIn('"base": obj.Name', params)
        self.assertNotIn("pull_up_to_params(values, obj.Name", params)
        self.assertNotIn("edge_round_request(values, obj.Name", params)
        self.assertNotIn("sketch_region_params(values, obj.Name", params)


class ZebraShadersCompileOnStrictDrivers(unittest.TestCase):
    def setUp(self):
        self.source = (_ROOT / "Gui" / "zebra.py").read_text(encoding="utf-8")

    def test_no_matrix_is_built_from_a_matrix_without_version_120(self):
        if re.search(r"#version\s+1[2-9]0", self.source):
            return
        # GLSL 1.10: matN(matM) is not a constructor there; AMD refuses the program (BUG-4296)
        self.assertIsNone(re.search(r"mat[234]\s*\(\s*gl_\w*Matrix\w*(\[\d\])?\s*\)", self.source))

    def test_world_rotation_reads_the_texture_matrix_columns(self):
        self.assertIn("gl_TextureMatrix[0][0].xyz, gl_TextureMatrix[0][1].xyz, gl_TextureMatrix[0][2].xyz",
                      self.source)


class _Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):  # noqa: N802 - Coin API
        return self.value

    def setValue(self, value):  # noqa: N802 - Coin API
        self.value = value


class _Node:
    def __init__(self, kind, on=True):
        self.kind, self.on = kind, _Field(on)

    def isOfType(self, kind):  # noqa: N802 - Coin API
        return self.kind == kind


class _Box:
    def __init__(self, checkable=True):
        self.checkable, self.checked = checkable, True

    def isCheckable(self):  # noqa: N802 - Qt API
        return self.checkable

    def setChecked(self, on):  # noqa: N802 - Qt API
        self.checked = on


class NativeSectionOff(unittest.TestCase):
    """BUG-4365: view_section enabled=false cleared only the panel's clip; the Section Planes dialog's planes
    (section_state source "native") stayed on."""

    def run_drop(self, nodes, boxes):
        import sys
        import types

        widgets = types.SimpleNamespace(QDialog="QDialog", QGroupBox="QGroupBox")
        dialog = types.SimpleNamespace(findChildren=lambda kind: list(boxes) if kind == "QGroupBox" else [],
                                       objectName=lambda: "Gui__Dialog__Clipping",  # as uic names it (BUG-4365)
                                       metaObject=lambda: types.SimpleNamespace(className=lambda: "QDialog"))
        window = types.SimpleNamespace(findChildren=lambda kind: [dialog] if kind == "QDialog" else [])
        coin = types.SimpleNamespace(SoClipPlane=types.SimpleNamespace(getClassTypeId=lambda: "clip"))
        modules = {"FoamGui": types.SimpleNamespace(getMainWindow=lambda: window),
                   "pivy": types.SimpleNamespace(coin=coin), "PySide": types.SimpleNamespace(QtWidgets=widgets)}
        graph = types.SimpleNamespace(getNumChildren=lambda: len(nodes), getChild=lambda i: nodes[i])
        sys.path.insert(0, str(_ROOT))
        try:
            with patch_modules(modules):
                from Gui import view_tools
                return view_tools._drop_native_section(types.SimpleNamespace(getSceneGraph=lambda: graph))
        finally:
            sys.path.remove(str(_ROOT))

    def test_the_dialogs_planes_go_off_and_its_boxes_untick(self):
        x, view_plane, other = _Node("clip"), _Node("clip"), _Node("separator")
        boxes = [_Box(), _Box(), _Box(checkable=False)]
        self.assertEqual(self.run_drop([x, other, view_plane], boxes), 2)
        self.assertFalse(x.on.getValue())
        self.assertFalse(view_plane.on.getValue())
        self.assertEqual([box.checked for box in boxes], [False, False, True])

    def test_no_native_plane_leaves_the_dialog_alone(self):
        boxes = [_Box()]
        self.assertEqual(self.run_drop([_Node("clip", on=False), _Node("separator")], boxes), 0)
        self.assertTrue(boxes[0].checked)

    def test_the_dialog_is_found_by_the_name_uic_gives_it(self):
        """R15-A (BUG-4365 reopened): uic names the Section Planes dialog "Gui__Dialog__Clipping"; the lookup for
        "Gui::Dialog::Clipping" found nothing, so the X box stayed ticked. Real Qt widgets."""
        import os
        import sys

        from unittest import mock

        # BUG-3304: unit tests run offscreen; BUG-4402: restore the environment afterwards
        with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
            from PySide6 import QtWidgets
            app =QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
        sys.path.insert(0, str(_ROOT))
        try:
            with patch_modules({"FoamGui": object()}):
                from Gui import view_tools
                window = QtWidgets.QMainWindow()
                dock = QtWidgets.QDockWidget("Clipping", window)
                dialog = QtWidgets.QDialog(dock)
                dialog.setObjectName("Gui__Dialog__Clipping")  # ui_Clipping.h: setObjectName("Gui__Dialog__Clipping")
                QtWidgets.QDialog(window).setObjectName("Other")
                self.assertEqual(view_tools._clipping_dialogs(window, QtWidgets), [dialog])
                self.assertEqual(view_tools._clipping_dialogs(None, QtWidgets), [])
                window.deleteLater()
                app.processEvents()
        finally:
            sys.path.remove(str(_ROOT))

    def test_enabled_false_drops_the_native_planes(self):
        source = (_ROOT / "Gui" / "view_tools.py").read_text(encoding="utf-8")
        body = source[source.index("def _view_section("):]
        off = body[body.index('if not args["enabled"]:'):body.index("return None")]
        self.assertIn("_drop_native_section(view)", off)


if __name__ == "__main__":
    unittest.main()
