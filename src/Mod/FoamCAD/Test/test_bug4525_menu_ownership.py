# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4525: a workbench switch must free the menu bar's old menus.

`MenuManager::setup` rebuilds the menu bar on every workbench switch with `QMenuBar::clear()`, which only removes
the actions; the menus it had created (children of the menu bar, with their submenus and the drop-down menus
`ActionGroup::addTo` hangs off them) stayed alive. The B392 soak grew about 23 hidden top-level windows a switch
(193 -> 912 top-level widgets in 6 rounds). The fix deletes the menus the menu bar owns when it clears them, and
`WorkbenchGroup::addTo` connects its menu refresh with the menu as context, so the connection ends with the menu
instead of calling into a deleted one at the next workbench-list refresh.

Source pins here (the core files are C++); the live parity check is Test/bug4525_widget_retention_gui_check.py,
which runs each soak scenario on its own and judges the top-level widget count per rep.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
MENU_MANAGER = SRC / "Gui" / "MenuManager.cpp"
ACTION = SRC / "Gui" / "Action.cpp"
CHECK = Path(__file__).resolve().parent / "bug4525_widget_retention_gui_check.py"
CMAKE = Path(__file__).resolve().parents[1] / "CMakeLists.txt"


def _setup_body(text):
    start = text.index("void MenuManager::setup(MenuItem* menuItems) const")
    return text[start:text.index("void MenuManager::setup(MenuItem* item, QMenu* menu) const")]


class MenuBarSetupFreesOldMenus(unittest.TestCase):
    def setUp(self):
        self.body = _setup_body(MENU_MANAGER.read_text(encoding="utf-8"))

    def test_old_menus_collected_before_clear_and_deleted_after(self):
        collect = self.body.index("oldMenus.append(menu)")
        clear = self.body.index("menuBar->clear();")
        delete = self.body.index("menu->deleteLater();")
        self.assertLess(collect, clear, "the menus must be read from the bar before clear() empties it")
        self.assertLess(clear, delete)

    def test_only_menus_the_bar_owns_are_deleted(self):
        # a menu someone else owns and added with addMenu(QMenu*) is not the bar's to delete
        self.assertRegex(self.body, r"menu && menu->parent\(\) == menuBar")

    def test_deferred_delete(self):
        # a switch can start from a menu-bar menu's own action (View > Workbench): delete it from the event loop
        self.assertNotRegex(self.body, r"\bdelete menu\b")


class WorkbenchMenuConnectionEndsWithMenu(unittest.TestCase):
    def test_refresh_connection_uses_menu_as_context(self):
        text = ACTION.read_text(encoding="utf-8")
        body = text[text.index("void WorkbenchGroup::addTo(QWidget* widget)"):
                    text.index("void WorkbenchGroup::refreshWorkbenchList()")]
        self.assertRegex(body, r"connect\(this, &WorkbenchGroup::workbenchListRefreshed, menu, \[menu\]")
        self.assertNotRegex(body, r"workbenchListRefreshed, this, \[menu\]")


class ParityCheckShipped(unittest.TestCase):
    def test_gui_check_listed_and_judges_each_scenario(self):
        self.assertIn("Test/bug4525_widget_retention_gui_check.py", CMAKE.read_text(encoding="utf-8"))
        text = CHECK.read_text(encoding="utf-8")
        for name in ("sketch", "workbench", "customize", "docs", "mix"):
            self.assertRegex(text, r'"%s": scen_%s' % (name, name))
        self.assertTrue(re.search(r"BAR_WIDGETS, BAR_GDI, BAR_USER, BAR_THREADS = 1\.0, 2\.0, 2\.0, 2", text))


class SketchChipKeepsOneMenu(unittest.TestCase):
    """BUG-4525 (after-run r34): the sketch status chip made a new QMenu at every status change and never freed
    the old one (about 6 untitled, empty hidden top-level menus per sketch edit). It now reuses its one menu."""

    def test_menu_reused_and_emptied(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "b4525_chip", Path(__file__).resolve().parents[1] / "Gui" / "sketch_status_chip.py")
        chip_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(chip_mod)

        class Menu:
            made = []

            def __init__(self, parent):
                self.parent, self.name, self.cleared = parent, "", 0
                parent.children.append(self)
                Menu.made.append(self)

            def setObjectName(self, name):
                self.name = name

            def clear(self):
                self.cleared += 1

        class Chip:
            def __init__(self):
                self.children = []

            def findChild(self, cls, name):
                return next((c for c in self.children if isinstance(c, cls) and c.name == name), None)

        qtw = type("QtWidgets", (), {"QMenu": Menu})
        chip = Chip()
        first = chip_mod._menu(chip, qtw)
        second = chip_mod._menu(chip, qtw)
        self.assertIs(first, second)
        self.assertEqual(len(Menu.made), 1)
        self.assertEqual(first.cleared, 2)
        src = (Path(__file__).resolve().parents[1] / "Gui" / "sketch_status_chip.py").read_text(encoding="utf-8")
        self.assertEqual(src.count("QtWidgets.QMenu(chip)"), 1)  # only inside _menu


if __name__ == "__main__":
    unittest.main()
