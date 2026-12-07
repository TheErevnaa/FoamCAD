# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane C: ribbon entry -> command -> facade operation, the FoamMesh icon, packaging, and the
"not registered yet" gate (plain CPython, FoamCAD faked).
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

from Gui import icon_map, ribbon_spec  # noqa: E402  (both pure)

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    foamcad = types.ModuleType("FoamApp")
    foamcad.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                            PrintMessage=lambda *_: None, PrintError=lambda *_: None)
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import commands_foammesh  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

GUI = MODULE / "Gui"
CMAKE = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
ICON_DIR = MODULE / "Resources" / "foammesh-icons"
NEW_FILES = ("Gui/commands_foammesh.py", "Gui/foammesh_model.py", "Gui/foammesh_handover.py",
             "Gui/panel_pairs.py", "Gui/panel_cfd_data.py", "Test/test_fmh_c_model.py",
             "Test/test_fmh_c_wiring.py", "Test/foammesh_gui_check.py",
             "Test/foammesh_pairs_gui_check.py")
#: command -> (module whose COMMANDS dict registers it, class, operation the ribbon names, icon key)
ENTRIES = {
    "FoamCAD_PublishToFoamMesh": ("commands_publish.py", "PublishToFoamMesh", "PUB.FOAMMESH_SECTION", "foammesh"),
    "FoamCAD_PairsPanel": ("commands_foammesh.py", "PairsPanel", "", "pairspanel"),
    "FoamCAD_CfdDataPanel": ("commands_foammesh.py", "CfdDataPanel", "", "cfddata"),
}


def _commands_dict(filename):
    """The ``COMMANDS = {...}`` literal of a Gui module: {command name: class name}."""
    tree = ast.parse((GUI / filename).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        target = getattr(node, "target", None) if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
        if isinstance(target, ast.Name) and target.id == "COMMANDS" and isinstance(node.value, ast.Dict):
            return {k.value: v.id for k, v in zip(node.value.keys, node.value.values)
                    if isinstance(k, ast.Constant) and isinstance(v, ast.Name)}
    return {}


def _class_attr(filename, cls, attr):
    tree = ast.parse((GUI / filename).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, ast.Assign) and any(getattr(t, "id", "") == attr for t in item.targets):
                    return ast.unparse(item.value)
    return None


class RibbonToCommand(unittest.TestCase):
    def test_each_button_routes_to_its_command_and_operation(self):
        buttons = {button.action: (tab.label, group.label, button) for tab, group, button in ribbon_spec.iter_buttons()}
        for name, (module, cls, facade, icon) in ENTRIES.items():
            with self.subTest(name):
                self.assertIn(name, buttons, "the ribbon has no %s button" % name)
                _tab, _group, button = buttons[name]
                self.assertEqual(button.icon, icon)
                self.assertEqual(button.facade, facade)
                self.assertEqual(_commands_dict(module).get(name), cls)
                self.assertIn(name, ribbon_spec.SEARCH_KEYWORDS)

    def test_publish_button_sits_beside_publish_package(self):
        groups = {(tab.label, group.label): [b.action for b in group.buttons]
                  for tab in ribbon_spec.RIBBON_SPEC for group in tab.groups}
        publish = next(actions for key, actions in groups.items() if "FoamCAD_PublishPackage" in actions)
        self.assertEqual(publish.index("FoamCAD_PublishToFoamMesh"), publish.index("FoamCAD_PublishPackage") + 1)
        regions = next(actions for key, actions in groups.items() if "FoamCAD_PairsPanel" in actions)
        self.assertIn("FoamCAD_CfdDataPanel", regions)

    def test_publish_command_needs_both_operations(self):
        self.assertEqual(_class_attr("commands_publish.py", "PublishToFoamMesh", "operation_id"),
                         "'PUB.FOAMMESH_SECTION'")
        self.assertEqual(_class_attr("commands_publish.py", "PublishToFoamMesh", "needs"),
                         "('PUB.FOAMMESH_SECTION', 'PUB.FOAMMESH_HANDOVER')")
        self.assertEqual(_class_attr("commands_publish.py", "PublishToFoamMesh", "icon_key"), "'foammesh'")


class Icon(unittest.TestCase):
    def test_foammesh_icon_files_and_notice(self):
        for size in (32, 64, 128, 256):
            path = ICON_DIR / ("foammesh_icon_%d.png" % size)
            with self.subTest(size=size):
                self.assertTrue(path.is_file(), path)
                self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                self.assertIn("Resources/foammesh-icons/foammesh_icon_%d.png" % size, CMAKE)
        notice = (ICON_DIR / "NOTICE.txt").read_text(encoding="utf-8")
        self.assertIn("FoamMesh", notice)
        self.assertIn("Resources/foammesh-icons/NOTICE.txt", CMAKE)
        self.assertIn("DESTINATION Mod/FoamCAD/Resources/foammesh-icons", CMAKE)

    def test_icon_keys_resolve(self):
        for key in ("foammesh", "pairspanel", "cfddata"):
            with self.subTest(key):
                self.assertTrue(Path(icon_map.icon_path(key)).is_file(), icon_map.icon_path(key))
        self.assertTrue(icon_map.icon_path("foammesh").endswith("foammesh_icon_64.png"))

    def test_only_the_publish_button_uses_foammesh_icons(self):
        users = [b.action for _t, _g, b in ribbon_spec.iter_buttons()
                 if "foammesh-icons" in icon_map.ICON_MAP.get(b.icon, "")]
        self.assertEqual(users, ["FoamCAD_PublishToFoamMesh"])


class Packaging(unittest.TestCase):
    def test_every_new_file_is_installed(self):
        for name in NEW_FILES:
            with self.subTest(name):
                self.assertTrue((MODULE / name).is_file(), name)
                self.assertIn("    %s\n" % name, CMAKE.replace("\r\n", "\n"))

    def test_model_imports_no_qt_or_foamcad_app(self):
        tree = ast.parse((GUI / "foammesh_model.py").read_text(encoding="utf-8"))
        imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                    for alias in node.names}
        imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(imported & {"FoamApp", "FoamGui", "PySide", "PySide6", "pivy"}, imported)

    def test_panel_object_names(self):
        texts = {name: (GUI / name).read_text(encoding="utf-8") for name in
                 ("panel_pairs.py", "panel_cfd_data.py", "interface_report_panel.py", "commands_regions.py")}
        for name, needle in (("panel_pairs.py", '"FoamCADPairs"'), ("panel_pairs.py", '"FoamCADFindPairs"'),
                             ("panel_cfd_data.py", '"FoamCADCfdData"'),
                             ("interface_report_panel.py", '"FoamCADInterfaceCreatePair"'),
                             ("interface_report_panel.py", '"FoamCADInterfaceCreateAll"'),
                             ("commands_regions.py", '"FoamCADCreateInterfaceFindPartner"')):
            with self.subTest(name=name, needle=needle):
                self.assertIn(needle, texts[name])


def _calls_with(filename, first_arg):
    """The keyword names of each ``call(<invoke>, <first_arg>, ...)`` in a Gui module."""
    tree = ast.parse((GUI / filename).read_text(encoding="utf-8"))
    return [{k.arg for k in node.keywords} for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "call" and len(node.args) >= 2
            and ast.unparse(node.args[1]) == first_arg]


class FixedSends(unittest.TestCase):
    """fmh-fix4: what the GUI sends must be what the operations declare and need."""

    def test_report_create_sends_accept(self):
        sends = [k for k in _calls_with("interface_report_panel.py", "fm.FROM_REPORT") if "mode" not in k]
        self.assertTrue(sends)
        for keys in sends:
            self.assertIn("accept", keys)  # without it SEM.INTERFACE.FROM_REPORT creates nothing

    def test_find_accept_sends_no_kinds(self):
        self.assertNotIn('"kinds"', (GUI / "panel_pairs.py").read_text(encoding="utf-8"))
        self.assertNotIn('"kinds"', (GUI / "foammesh_model.py").read_text(encoding="utf-8"))

    def test_publish_outcome_is_not_modal(self):
        text = (GUI / "foammesh_handover.py").read_text(encoding="utf-8")
        self.assertNotIn("exec_(", text)
        self.assertNotIn(".exec(", text)
        self.assertIn("setModal(False)", text)
        self.assertIn('"FoamCADFoamMeshOutcome"', text)


class NotRegisteredYet(unittest.TestCase):
    """Lanes A and B land in parallel: a missing operation disables the command and says which one."""

    def _reason(self, registry, handlers, document=object()):
        fac = types.SimpleNamespace(_handlers=handlers)
        with patch.object(commands_foammesh.FoamApp, "ActiveDocument", document, create=True), \
                patch.object(commands_foammesh.FoamApp, "__foamcad_capabilities__", registry, create=True), \
                patch("Gui.commands.session_if_ready", return_value=fac, create=True):
            command = commands_foammesh.CfdDataPanel()
            return command.IsActive(), command.unavailable_reason()

    def test_missing_from_the_registry(self):
        active, why = self._reason(set(), {})
        self.assertFalse(active)
        self.assertIn("PUB.FOAMMESH_MEASURE", why)
        self.assertIn("not registered", why)

    def test_registered_everywhere(self):
        self.assertEqual(self._reason({"PUB.FOAMMESH_MEASURE"}, {"PUB.FOAMMESH_MEASURE": object()}), (True, ""))

    def test_in_the_matrix_but_no_handler(self):
        active, why = self._reason({"PUB.FOAMMESH_MEASURE"}, {})
        self.assertFalse(active)
        self.assertIn("PUB.FOAMMESH_MEASURE", why)

    def test_no_document(self):
        active, why = self._reason({"PUB.FOAMMESH_MEASURE"}, {}, document=None)
        self.assertFalse(active)
        self.assertIn("open a document", why)


if __name__ == "__main__":
    unittest.main()
