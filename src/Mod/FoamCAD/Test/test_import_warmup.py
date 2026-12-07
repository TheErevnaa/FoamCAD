# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-114: FoamCAD modules are entered in PySide's feature table before the
GUI imports them, so PySide's import hook never re-reads their source, and the
live agent command path's function-local imports are warmed after startup.
Plain CPython: PySide's feature module is faked."""
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import import_warmup  # noqa: E402


def fake_modules(table):
    feature = types.ModuleType("shibokensupport.feature")
    feature.pyside_feature_dict = table
    return {"shibokensupport.feature": feature}


class MarkFoamcadModules(unittest.TestCase):
    def test_every_foamcad_module_is_entered_as_using_no_feature(self):
        table = {}
        added = import_warmup.mark_foamcad_modules(str(ROOT), fake_modules(table))
        self.assertEqual(added, len(table))
        # The modules the BUG-114 profile saw re-read inside the first two commands.
        for name in ("foamcad", "foamcad.facade.dispatch", "foamcad.agent.recording",
                     "foamcad.agent.codec", "foamcad.param.registry", "foamcad.cad.partdesign",
                     "foamcad.agent.job", "foamcad.semantic.reconcile", "foamcad.cfd.handlers",
                     "Gui", "Gui.sketch_surface", "Gui.agent_session"):
            self.assertEqual(table.get(name), 0, name)
        self.assertFalse([n for n in table if "__pycache__" in n or n.startswith("Test")])

    def test_an_existing_entry_is_kept(self):
        table = {"foamcad.agent.job": 3, "Gui.ribbon": -1}
        import_warmup.mark_foamcad_modules(str(ROOT), fake_modules(table))
        self.assertEqual(table["foamcad.agent.job"], 3)
        self.assertEqual(table["Gui.ribbon"], -1)

    def test_without_pyside_nothing_happens(self):
        self.assertEqual(import_warmup.mark_foamcad_modules(str(ROOT), {}), 0)


class MarkEveryImport(unittest.TestCase):
    """BUG-4411: every other module was still read from source by PySide's hook on its first import (start-up)."""

    def test_loaded_modules_are_entered_and_pyside_keeps_its_own(self):
        modules = fake_modules({"Part": -1})
        modules.update({"Draft": object(), "inspect": object(), "PySide6.QtCore": object(), "Part": object()})
        table = modules["shibokensupport.feature"].pyside_feature_dict
        finders = []
        added = import_warmup.mark_every_import(modules, finders)
        self.assertEqual(added, 2)
        self.assertEqual(table, {"Part": -1, "Draft": 0, "inspect": 0})
        self.assertEqual(len(finders), 1)
        import_warmup.mark_every_import(modules, finders)
        self.assertEqual(len(finders), 1)  # installed once

    def test_a_later_import_is_entered_before_it_loads_and_found_elsewhere(self):
        modules = fake_modules({"draftviewproviders.view_array": 8})
        table = modules["shibokensupport.feature"].pyside_feature_dict
        finders = []
        import_warmup.mark_every_import(modules, finders)
        marker = finders[0]
        self.assertIsNone(marker.find_spec("draftviewproviders.view_base", None))
        self.assertIsNone(marker.find_spec("draftviewproviders.view_array", None))
        self.assertIsNone(marker.find_spec("shiboken6.Shiboken", None))
        self.assertEqual(table, {"draftviewproviders.view_array": 8, "draftviewproviders.view_base": 0})

    def test_without_pyside_nothing_is_installed(self):
        finders = []
        self.assertEqual(import_warmup.mark_every_import({}, finders), 0)
        self.assertEqual(finders, [])

    def test_initgui_installs_it_with_the_foamcad_marks(self):
        text = (ROOT / "InitGui.py").read_text(encoding="utf-8")
        self.assertLess(text.index("mark_foamcad_modules()"), text.index("mark_every_import()"))
        self.assertLess(text.index("mark_every_import()"), text.index("from Gui.icon_map import"))


class Wiring(unittest.TestCase):
    def test_warmed_modules_exist(self):
        names = set(import_warmup.foamcad_module_names(str(ROOT)))
        for name in import_warmup.AGENT_PATH_MODULES:
            if name.startswith(("foamcad.", "Gui.")):
                self.assertIn(name, names)

    def test_initgui_marks_before_any_other_gui_import(self):
        text = (ROOT / "InitGui.py").read_text(encoding="utf-8")
        mark = text.index("from Gui.import_warmup import mark_every_import, mark_foamcad_modules")
        first = min(text.index(line) for line in text.splitlines()
                    if line.strip().startswith("from Gui.") and "import_warmup" not in line
                    and not line.startswith(" " * 8))  # module level, not inside a method
        self.assertLess(mark, first)

    def test_agent_access_warms_the_command_path_after_startup(self):
        text = (ROOT / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        self.assertIn("QtCore.QTimer.singleShot(0, warm_agent_path)", text)

    def test_startup_heartbeat_check_settles_first_use_imports_before_its_phases(self):
        # BUG-4082: the check ran among warm_first_use's import slices; its recovery heartbeat measured them
        import ast
        path = ROOT / "Test" / "p27_ac_startup_heartbeat_gui_check.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        settle = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "settle_first_use_imports")
        self.assertIn("FIRST_USE_MODULES", ast.unparse(settle))
        main = next(n for n in tree.body if isinstance(n, ast.Try))
        calls = [ast.unparse(s) for s in main.body]
        self.assertEqual(calls[0], "settle_first_use_imports()")
        self.assertTrue(calls[1].startswith("for phase in (phase_icons, phase_recovery"))


if __name__ == "__main__":
    unittest.main()
