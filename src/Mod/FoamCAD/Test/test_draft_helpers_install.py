# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-990 / PLAN-021 A3-19: the Draft helpers are installed when the ribbon first loads Draft.

Before, the Trim/Extend and Stretch facade routes (BUG-990) and the Split route (BUG-991) were installed only
after Draft_Split ran or the Drafting tab was selected, so plain Trim/Extend and Stretch took the stock path.
`ribbon._ensure_grid_command` imports DraftTools once a document exists; it now installs the helpers there.
This drives that function with stub Draft modules and never selects a tab.

Runs without FoamCAD.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))


def _stub_draft():
    def cls(name, *methods):
        return type(name, (), {m: (lambda self, *a, **k: None) for m in methods})

    modules = {
        "DraftTools": types.ModuleType("DraftTools"),
        "DraftGui": types.ModuleType("DraftGui"),
        "draftguitools": types.ModuleType("draftguitools"),
        "draftguitools.gui_trimex": types.ModuleType("draftguitools.gui_trimex"),
        "draftguitools.gui_stretch": types.ModuleType("draftguitools.gui_stretch"),
        "draftguitools.gui_split": types.ModuleType("draftguitools.gui_split"),
        "draftutils": types.ModuleType("draftutils"),
        "draftutils.utils": types.ModuleType("draftutils.utils"),
    }
    modules["DraftGui"].DraftToolBar = cls("DraftToolBar", "pointUi")
    modules["draftguitools.gui_trimex"].Trimex = cls("Trimex", "trimObject")
    modules["draftguitools.gui_stretch"].Stretch = cls("Stretch", "doStretch", "addPoint")  # as stock
    modules["draftguitools.gui_split"].Split = cls("Split", "proceed")
    for sub in ("gui_trimex", "gui_stretch", "gui_split"):
        setattr(modules["draftguitools"], sub, modules["draftguitools." + sub])
    modules["draftutils"].utils = modules["draftutils.utils"]
    return modules


class TestTheRibbonInstallsTheDraftHelpers(unittest.TestCase):
    def test_first_draft_load_routes_every_tool_and_types_points(self):
        draft = _stub_draft()
        app, gui = mock.MagicMock(), mock.MagicMock()
        app.ActiveDocument = object()
        stubs = dict(draft, FoamApp=app, FoamGui=gui)
        gone = [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]
        saved = {k: sys.modules.pop(k) for k in gone}
        try:
            with patch_modules(stubs):
                from Gui import ribbon  # noqa: PLC0415

                # not loaded yet on the first call, registered after the import
                with mock.patch.object(ribbon, "_registered_enabled", side_effect=[False, True]), \
                        mock.patch.object(ribbon, "select_drafting_tab", create=True) as tab:
                    ribbon._ensure_grid_command()
                    tab.assert_not_called()
                self.assertTrue(getattr(draft["draftguitools.gui_trimex"].Trimex, "_foamcad_routed", False))
                self.assertTrue(getattr(draft["draftguitools.gui_stretch"].Stretch, "_foamcad_routed", False))
                self.assertTrue(getattr(draft["draftguitools.gui_split"].Split, "_foamcad_routed", False))
                self.assertTrue(getattr(draft["DraftGui"].DraftToolBar, "_foamcad_coordinate_entry", False))
        finally:
            for k in [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]:
                sys.modules.pop(k)
            sys.modules.update(saved)


class TestTheLayerManagerIsModeless(unittest.TestCase):
    """PLAN-021 A3-22: the stock Layer Manager ends in `self.dialog.exec_()`, which blocks the window."""

    def _module(self):
        gone = [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]
        self.addCleanup(lambda: sys.modules.update(gone_saved))
        gone_saved = {k: sys.modules.pop(k) for k in gone}
        with patch_modules({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()}):
            from Gui import commands_drafting  # noqa: PLC0415
        for k in [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]:
            sys.modules.pop(k)
        return commands_drafting

    def test_exec_hosts_the_dialog_in_the_options_dock(self):
        module = self._module()
        dialog = mock.Mock()
        stock = mock.Mock(Selection="selection")
        stock.PySideUic.loadUi.return_value = dialog
        gui = module._ModelessUi(stock)
        self.assertIs(gui.PySideUic.loadUi(":/ui/dialogLayers.ui"), dialog)
        stock.PySideUic.loadUi.assert_called_once_with(":/ui/dialogLayers.ui")
        dialog.setModal.assert_called_once_with(False)
        dialog.setParent.assert_not_called()  # parentless: host_widget docks it (A3-13)
        with mock.patch.object(module, "host_dialog", return_value="dock") as host:
            self.assertEqual(dialog.exec_(), "dock")
        host.assert_called_once_with("LayerManager", "Layers", dialog)
        self.assertEqual(gui.Selection, "selection")  # every other name is the stock module's

    def test_the_lock_button_needs_a_real_dialog_whatever_pyside_is_loaded(self):
        """Order independence: another module may alias the real PySide6 as PySide; a stand-in dialog then gets
        no lock button instead of a TypeError from QPushButton (seen in the full unit run)."""
        module = self._module()
        with patch_modules({"PySide": None}):  # headless: no PySide at all
            self.assertIsNone(module.add_layer_lock(mock.Mock()))
        try:
            import PySide6  # noqa: PLC0415
            from PySide6 import QtGui, QtWidgets  # noqa: F401, PLC0415 - loaded, as the aliasing modules do
        except ImportError:
            self.skipTest("PySide6 is not available")
        with patch_modules({"PySide": PySide6}):
            self.assertIsNone(module.add_layer_lock(mock.Mock()))

    def test_the_patch_is_installed_once(self):
        module = self._module()
        layers = types.ModuleType("draftguitools.gui_layers")
        layers.Gui = stock = mock.Mock()
        layers.Layer = type("Layer", (), {"Activated": lambda self: "stock"})
        package = types.ModuleType("draftguitools")
        package.gui_layers = layers
        with patch_modules({"draftguitools": package, "draftguitools.gui_layers": layers}):
            self.assertTrue(module.make_layer_manager_modeless())
            first = layers.Gui
            self.assertTrue(module.make_layer_manager_modeless())
        self.assertIsInstance(first, module._ModelessUi)
        self.assertIs(layers.Gui, first)
        self.assertIs(first._gui, stock)
        with mock.patch.object(module, "open_new_layer", return_value="card") as card:
            self.assertEqual(layers.Layer().Activated(), "card")  # New Layer asks for the name first
            card.assert_called_once_with()

    def test_new_layer_name_step_and_make_current(self):
        from Gui import drafting_panels as panels  # noqa: PLC0415

        self.assertEqual(panels.new_layer_params({"name": " Walls ", "line_width": 3, "current": True}),
                         {"action": "create", "name": "Walls", "line_width": 3.0})
        with self.assertRaises(ValueError):
            panels.new_layer_params({"name": "  "})
        with self.assertRaises(ValueError):
            panels.new_layer_params({"name": "A", "line_width": 0})
        self.assertEqual(panels.layer_at(["Layer", "", "Layer001"], 2), "Layer001")
        self.assertEqual(panels.layer_at(["Layer", ""], 1), "", "a row not created yet")
        self.assertEqual(panels.layer_at(["Layer"], -1), "", "nothing picked")
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn('call(invoke, "DRAFT.LAYER", made, **params)', source)
        self.assertIn("FoamGui.draftToolBar.setAutoGroup(result.created[-1].identifier)", source)
        self.assertIn("bar.setAutoGroup(name)", source)


class _Tabs:
    """The ribbon's QTabWidget: tab labels, a current index and its currentChanged signal."""

    def __init__(self, labels, current):
        self.labels, self.current, self.props, self.slots = labels, current, {}, []
        self.currentChanged = mock.Mock(connect=self.slots.append)

    def tabBar(self):  # noqa: N802 - Qt API
        return mock.Mock(tabData=lambda index: self.labels[index])

    def tabText(self, index):  # noqa: N802 - Qt API
        return self.labels[index]

    def currentIndex(self):  # noqa: N802 - Qt API
        return self.current

    def property(self, name):
        return self.props.get(name)

    def setProperty(self, name, value):  # noqa: N802 - Qt API
        self.props[name] = value


class TestTheDraftFurnitureFollowsTheDraftingTab(unittest.TestCase):
    """PLAN-021 A3-21: Draft's tray (current layer, working plane, style) and its status-bar widgets show while
    the Drafting tab is current; stock Draft shows them only when its workbench activates."""

    def test_shown_on_drafting_hidden_elsewhere_hooked_once(self):
        tabs = _Tabs(["Design", "Drafting"], 0)
        window = mock.Mock(findChild=lambda *_a: tabs)
        tray = mock.Mock()
        gui = types.SimpleNamespace(getMainWindow=lambda: window, draftToolBar=types.SimpleNamespace(tray=tray))
        bar = types.SimpleNamespace(show_draft_statusbar=mock.Mock(), hide_draft_statusbar=mock.Mock())
        utils = types.ModuleType("draftutils")
        utils.init_draft_statusbar = bar
        pyside = types.ModuleType("PySide")
        pyside.QtWidgets = types.SimpleNamespace(QTabWidget=object)
        stubs = {"FoamGui": gui, "FoamApp": mock.MagicMock(), "PySide": pyside, "draftutils": utils,
                 "draftutils.init_draft_statusbar": bar}
        gone = [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]
        saved = {k: sys.modules.pop(k) for k in gone}
        try:
            with patch_modules(stubs):
                from Gui import commands_drafting  # noqa: PLC0415

                commands_drafting.install_draft_furniture()
                tray.setVisible.assert_called_with(False)
                bar.hide_draft_statusbar.assert_called_once_with()
                self.assertEqual(len(tabs.slots), 1)
                tabs.slots[0](1)  # the user opens the Drafting tab
                tray.setVisible.assert_called_with(True)
                bar.show_draft_statusbar.assert_called_once_with()
                commands_drafting.install_draft_furniture()
                self.assertEqual(len(tabs.slots), 1, "hooked once")
        finally:
            for k in [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]:
                sys.modules.pop(k)
            sys.modules.update(saved)



def _drafting_module():
    """`Gui.commands_drafting` loaded against stub FoamApp/FoamGui, with the Gui package removed again."""
    saved = {k: sys.modules.pop(k) for k in [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]}
    try:
        with patch_modules({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()}):
            from Gui import commands_drafting, drafting_panels  # noqa: PLC0415
    finally:
        for k in [k for k in list(sys.modules) if k == "Gui" or k.startswith("Gui.")]:
            sys.modules.pop(k)
        sys.modules.update(saved)
    return commands_drafting, drafting_panels


class TestQuickTrim(unittest.TestCase):
    """PLAN-021 A3-23: one click trims or extends the nearer end to the nearest crossing, and the tool repeats."""

    def setUp(self):
        self.module, self.panels = _drafting_module()

    def test_the_nearer_end_is_the_one_moved(self):
        points = [(0, 0, 0), (10, 0, 0), (10, 10, 0)]
        self.assertEqual(self.panels.nearest_end(points, (9, 9, 0)), "end")
        self.assertEqual(self.panels.nearest_end(points, (1, 0, 0)), "start")

    def test_the_crossing_nearest_the_tip_ahead_of_the_base_wins(self):
        base, tip = (0, 0, 0), (10, 0, 0)
        crossings = {"Wall": [(6, 0, 0)], "Far": [(25, 0, 0)], "Behind": [(-3, 0, 0)]}
        self.assertEqual(self.panels.nearest_boundary(base, tip, crossings), ("Wall", (6, 0, 0)))  # trims
        self.assertEqual(self.panels.nearest_boundary(base, tip, {"Far": [(25, 0, 0)], "Behind": [(-3, 0, 0)]}),
                         ("Far", (25, 0, 0)))  # extends
        self.assertEqual(self.panels.nearest_boundary(base, tip, {"Tip": [(10, 0, 0)], "Far": [(14, 0, 0)]}),
                         ("Far", (14, 0, 0)), "a boundary the end already touches is passed over")
        self.assertIsNone(self.panels.nearest_boundary(base, tip, {"Behind": [(-3, 0, 0)]}))

    def test_the_rule_is_the_facades(self):
        source = (_MODULE / "foamcad" / "cad" / "draft_2d.py").read_text(encoding="utf-8")
        self.assertIn("ahead = [h for h in hits if (h - base).dot(direction) > 1e-6]", source)
        self.assertIn("new = min(ahead, key=lambda h: (h - tip).Length)", source)
        self.assertIn("hits = end_crossings(base, tip, boundary.Shape)", source)  # one search for both
        mine = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("hits = end_crossings(base, tip, shape)", mine)
        self.assertIn('invoke("DRAFT.MODIFY", action="trim_extend", objects=[obj.Name], end=end,', mine)  # BUG-2604
        self.assertIn("boundary=target[0])", mine)
        self.assertIn('run_command("Draft_Trimex")', mine)

    def test_quick_mode_only_without_a_selection_and_stock_otherwise(self):
        stock = mock.Mock()
        trimex = type("Trimex", (), {"Activated": lambda self: stock.activated(),
                                     "proceed": lambda self: stock.proceed()})
        module = types.ModuleType("draftguitools.gui_trimex")
        module.Trimex = trimex
        package = types.ModuleType("draftguitools")
        package.gui_trimex = module
        gui = mock.MagicMock()
        with patch_modules({"draftguitools": package, "draftguitools.gui_trimex": module,
                                           "FoamGui": gui}):
            self.assertTrue(self.module.install_quick_trim())
            self.assertTrue(self.module.install_quick_trim())
            tool = trimex()
            gui.Selection.getSelection.return_value = []
            tool.Activated()
            stock.activated.assert_called_once_with()
            with mock.patch.object(self.module, "quick_trim", return_value=True) as quick:
                tool.proceed()
                quick.assert_called_once_with(tool)
            stock.proceed.assert_not_called()
            with mock.patch.object(self.module, "quick_trim", return_value=False):
                tool.proceed()  # no crossing: the stock drag
            self.assertEqual(stock.proceed.call_count, 1)
            gui.Selection.getSelection.return_value = ["Line"]
            tool.Activated()
            with mock.patch.object(self.module, "quick_trim") as quick:
                tool.proceed()
                quick.assert_not_called()
            self.assertEqual(stock.proceed.call_count, 2)

    def test_a_click_with_no_move_after_it_proceeds(self):
        """BUG-2604 (b8 live): the stock view callback proceeds on the event after the pick, so a click not followed
        by a move trimmed nothing. The selection observer's pass proceeds a quick-mode tool once, after the pick."""
        stock = mock.Mock()
        trimex = type("Trimex", (), {"Activated": lambda self: stock.activated(),
                                     "proceed": lambda self: stock.proceed()})
        module = types.ModuleType("draftguitools.gui_trimex")
        module.Trimex = trimex
        package = types.ModuleType("draftguitools")
        package.gui_trimex = module
        gui, app = mock.MagicMock(), types.ModuleType("FoamApp")
        with patch_modules({"draftguitools": package, "draftguitools.gui_trimex": module,
                            "FoamGui": gui, "FoamApp": app}):
            self.module.install_quick_trim()
            tool = trimex()
            app.activeDraftCommand = tool
            gui.Selection.getSelection.return_value = []
            tool.Activated()
            gui.Selection.hasSelection.return_value = False
            with mock.patch.object(self.module, "quick_trim", return_value=True) as quick:
                self.module.proceed_quick_pick()
                quick.assert_not_called()  # nothing picked yet
                gui.Selection.hasSelection.return_value = True
                self.module.proceed_quick_pick()
                quick.assert_called_once_with(tool)
                self.module.proceed_quick_pick()  # proceeded already: not twice
                quick.assert_called_once_with(tool)
            tool.Activated()  # re-armed: the same instance starts clean
            self.assertFalse(tool._foamcad_proceeded)
            gui.Selection.getSelection.return_value = ["Line"]
            tool.Activated()  # a selection made first: the stock flow, not quick mode
            with mock.patch.object(self.module, "quick_trim") as quick:
                self.module.proceed_quick_pick()
                quick.assert_not_called()
        observer = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        run = observer[observer.index("    def _run(self):"):observer.index("    def _later(self")]
        self.assertIn("proceed_quick_pick()", run)
        self.assertLess(run.index("drop_locked_picks()"), run.index("proceed_quick_pick()"))  # a locked pick is gone


class TestTheFilletCard(unittest.TestCase):
    """PLAN-021 A3-24: Draft_Fillet starts without a selection, previews, and applies through DRAFT.MODIFY."""

    def setUp(self):
        self.module, self.panels = _drafting_module()

    def test_two_objects_on_their_first_edge(self):
        self.assertEqual(self.panels.fillet_objects(("Line.Edge1", "Line001.Edge1")), ["Line", "Line001"])
        with self.assertRaises(ValueError):
            self.panels.fillet_objects(("Line.Edge1",))
        with self.assertRaises(ValueError):
            self.panels.fillet_objects(("Wire.Edge1", "Wire.Edge1"))
        with self.assertRaisesRegex(ValueError, "Edge3"):
            self.panels.fillet_objects(("Wire.Edge3", "Line.Edge1"))

    def test_params(self):
        params = self.panels.fillet_params({"edges": ("A.Edge1", "B.Edge1"), "radius": 5.0, "chamfer": True})
        self.assertEqual(params, {"action": "fillet", "objects": ["A", "B"], "radius": 5.0, "chamfer": True,
                                  "delete": False})
        self.assertTrue(self.panels.fillet_params({"edges": ("A.Edge1", "B.Edge1"), "radius": 5.0,
                                                   "delete": True})["delete"])
        with self.assertRaises(ValueError):
            self.panels.fillet_params({"edges": ("A.Edge1", "B.Edge1"), "radius": 0.0})

    def test_a_length_field_hands_over_a_quantity(self):
        """BUG-2427: the radius field gives a Quantity in the unit picked in its combo; the params are in mm."""
        from foamcad.facade import Quantity  # noqa: PLC0415

        params = self.panels.fillet_params({"edges": ("A.Edge1", "B.Edge1"), "radius": Quantity(0.5, "cm")})
        self.assertAlmostEqual(params["radius"], 5.0)
        self.assertIsInstance(params["radius"], float)

    def test_the_ghost_is_the_commits_geometry(self):
        geo = types.ModuleType("DraftGeomUtils")
        geo.fillet = mock.Mock(return_value=["a", "arc", "b"])
        objects = [types.SimpleNamespace(Shape=types.SimpleNamespace(Edges=[n + "1", n + "2"])) for n in "AB"]
        from foamcad.cad.draft_2d import fillet_edges  # noqa: PLC0415

        with patch_modules({"DraftGeomUtils": geo}):
            self.assertEqual(fillet_edges(objects, 3.0, False), ["a", "arc", "b"])
            geo.fillet.assert_called_once_with(["A1", "B1"], 3.0, False)
            geo.fillet.return_value = ["a", "b"]  # refused: the edges come back unchanged
            self.assertEqual(fillet_edges(objects, 3.0, False), [])
        self.assertIn("edges = fillet_edges(objects, params[\"radius\"], params[\"chamfer\"])",
                      (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8"))
        stock = (_MODULE.parent / "Draft" / "draftmake" / "make_fillet.py").read_text(encoding="utf-8")
        self.assertIn("edges.append(shape.Edges[0])", stock)
        self.assertIn("edges = DraftGeomUtils.fillet(edges, radius, chamfer)", stock)
        kernel = (_MODULE / "foamcad" / "cad" / "draft_2d.py").read_text(encoding="utf-8")
        self.assertIn("if not fillet_edges(objects, radius, chamfer):", kernel)  # BUG-2941: the same test first
        self.assertIn('delete = bool(params.get("delete", False))', kernel)
        self.assertIn("Draft.make_fillet(objects, radius, chamfer, delete)", kernel)

    def test_the_lines_are_replaced_unless_switched_off(self):
        """BUG-4682: Draft's own default left the untrimmed lines under the new curve."""
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn('delete = preferences.GetBool("DraftFilletReplaces", True)', source)
        self.assertNotIn("FilletDeleteMode\"", source)
        self.assertIn("if any(len(o.Shape.Edges) > 1 for o in objects):", source)   # a wire's other edges are not lost
        kernel = (_MODULE / "foamcad" / "cad" / "draft_2d.py").read_text(encoding="utf-8")
        self.assertIn("if delete and more:", kernel)

    def test_the_stock_command_opens_the_card_without_a_selection(self):
        fillet = type("Fillet", (), {"IsActive": lambda self: False, "Activated": lambda self, name="Fillet": None})
        module = types.ModuleType("draftguitools.gui_fillets")
        module.Fillet = fillet
        package = types.ModuleType("draftguitools")
        package.gui_fillets = module
        app = mock.MagicMock()
        with patch_modules({"draftguitools": package, "draftguitools.gui_fillets": module,
                                           "FoamApp": app}):
            self.assertTrue(self.module.route_fillet_to_options())
            self.assertTrue(self.module.route_fillet_to_options())
            self.assertTrue(fillet().IsActive())
            with mock.patch.object(self.module, "open_fillet") as card:
                fillet().Activated()
                card.assert_called_once_with()
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn('invoke("DRAFT.MODIFY", action="fillet", objects=[o.Name for o in objects],', source)  # BUG-2604
        self.assertIn('chamfer=params["chamfer"], delete=params["delete"])', source)
        self.assertIn('OptionField("edges", "Edges", "pick", picked[:2], kinds=("Edge",), limit=2,', source)
        self.assertIn("preview=ghost", source)


class TestTheFilletCardLabelsItsChecks(unittest.TestCase):
    """BUG-2604: a bool field's check box has no text of its own; its row label is its accessible name, which is
    what draft_modify_3b_gui_check reads for "Delete original objects"."""

    def test_the_label_is_the_accessible_name(self):
        host = (_MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn("widget = _check_class()(parent)", host)  # BUG-3779: a QCheckBox subclass that takes a row click
        self.assertIn("widget.setAccessibleName(label)", host)
        drafting = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn('OptionField("delete", "Delete original objects", "bool"', drafting)
        check = (_MODULE / "Test" / "draft_modify_3b_gui_check.py").read_text(encoding="utf-8")
        self.assertIn("w.text() or w.accessibleName()", check)

    def test_the_check_reads_a_scheduled_edit_once_it_ended(self):
        """BUG-2604: b8 read the trim after a fixed 1.5 s; it landed later and the extend click met the old line.
        Done may also delete the Options dock with the card."""
        import ast
        check = (_MODULE / "Test" / "draft_modify_3b_gui_check.py").read_text(encoding="utf-8")
        tree = ast.parse(check)
        settled = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "settled")
        self.assertIn("wait_idle(", ast.unparse(settled))
        for action in ("click(live, view, vp, (9.0, 0.0, 0.0))", "click(live, view, vp, (5.0, 0.0, 0.0))",
                       "done[0].click()"):
            after = check[check.index(action) + len(action):].lstrip()
            self.assertTrue(after.startswith("settled()"), action)
        self.assertNotIn("wait(1500)", check)
        self.assertIn("shiboken6.isValid(dock) and dock.isVisible()", check)


class TestNoEditOnSelection(unittest.TestCase):
    """BUG-2938 (was PLAN-021 A3-25 grips): picking a Draft object no longer starts Draft_Edit, whose panel
    blocked the next tool's panel (Hatch, OrthoArray, Add to Layer)."""

    def test_the_selection_observer_never_runs_a_command(self):
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertNotIn("def update_grips", text)
        self.assertNotIn('run_command("Draft_Edit")', text)


class TestDraftLifecycle(unittest.TestCase):
    """BUG-2746: a Draft tool ends whenever its panel is closed; the pure pieces."""

    def setUp(self):
        self.module, self.panels = _drafting_module()

    def test_panel_widgets(self):
        bar = types.SimpleNamespace(sourceCmd=None, isTaskOn=True, baseWidget="base")
        cmd = types.SimpleNamespace(ui=bar, task=types.SimpleNamespace(form="scale"))
        self.assertEqual(self.panels.panel_widgets(cmd, bar), ["scale"], "the shared panel is another tool's")
        bar.sourceCmd = cmd
        self.assertEqual(self.panels.panel_widgets(cmd, bar), ["base", "scale"])
        bar.isTaskOn = False
        array = types.SimpleNamespace(ui=types.SimpleNamespace(form=["a", "b"]))
        self.assertEqual(self.panels.panel_widgets(array, bar), ["a", "b"])
        self.assertEqual(self.panels.panel_widgets(types.SimpleNamespace(), None), [])

    def test_queued_dialog_closes_are_dropped(self):
        def closeDialog():  # noqa: N802 - the name is what is matched
            pass

        def other():
            pass

        entries = [(closeDialog, None), (other, 1), (closeDialog, None)]
        self.assertEqual(self.panels.drop_dialog_closes(entries), [(other, 1)])

    def test_no_dialog_while_finishing(self):
        real = mock.Mock()
        real.activeDialog.return_value = True
        seen = self.panels.NoDialog(real)
        self.assertFalse(seen.activeDialog())
        self.assertIsNone(seen.activeTaskDialog())
        seen.closeDialog()
        real.closeDialog.assert_not_called()
        seen.showDialog("panel")
        real.showDialog.assert_called_once_with("panel")

    def test_a_script_close_runs_the_end_check_after_closing(self):
        order = []
        real = mock.Mock()
        real.closeDialog.side_effect = lambda: order.append("closed")
        control = self.panels.ClosingControl(real, lambda: order.append("checked"))
        control.closeDialog()
        self.assertEqual(order, ["closed", "checked"])
        control.showDialog("panel")
        real.showDialog.assert_called_once_with("panel")

    def test_a_panel_gone_inside_the_tools_own_finish_does_not_finish_it_again(self):
        """Draft's finish spins the event loop (end_all_events); the deferred check ran inside it and finished the
        tool a second time: Point removed its view callbacks twice and crashed, trackers raised in Draft's queue."""
        module = self.module
        ended = []

        class Tool:
            def finish(self):
                module._panel_gone(self)  # what the spun event loop ran

        cmd = Tool()
        app = types.SimpleNamespace(activeDraftCommand=cmd)
        with patch_modules({"FoamApp": app}), mock.patch.object(module, "owns_dialog", return_value=False), \
                mock.patch.object(module, "end_draft_tool", side_effect=ended.append):
            cmd.finish()
            self.assertEqual(ended, [], "ended again from inside its own finish")
            module._panel_gone(cmd)
        self.assertEqual(ended, [cmd], "outside its finish the check still ends it")

    def test_an_array_tool_ends_through_completed(self):
        """W1-B2 sweep: Polar Array closed through the API kept its view callbacks (its finish() leaves them; its
        completed() takes them off, then finishes), so every later mouse move raised on the deleted panel."""
        module, calls = self.module, []

        class Tool:
            doc = None

            def finish(self):
                calls.append((type(self).__name__, "finish"))

        class Array(Tool):
            def completed(self):
                calls.append((type(self).__name__, "completed"))

        control = mock.Mock()
        control.activeDialog.return_value = False
        todo = types.SimpleNamespace(ToDo=types.SimpleNamespace(itinerary=[]))
        for cmd in (Array(), Tool()):
            app = types.SimpleNamespace(activeDraftCommand=cmd, listDocuments=dict, Console=mock.Mock())
            gui = types.SimpleNamespace(Control=control, draftToolBar=None)
            with patch_modules({"FoamApp": app, "FoamGui": gui, "draftutils": types.SimpleNamespace(todo=todo),
                                "draftutils.todo": todo, "Gui.drafting_panels": self.panels}), \
                    mock.patch.object(module, "owns_dialog", return_value=False):
                module.end_draft_tool(cmd)
            self.assertIsNone(app.activeDraftCommand)
            self.assertIs(gui.Control, control, "the real Control is put back")
        self.assertEqual(calls, [("Array", "completed"), ("Tool", "finish")])

    def test_an_ended_tool_takes_its_point_request_along(self):
        """W1-B2 sweep: Arc by 3 Points closed through the API left the Snapper's view callbacks; the next click fed
        the ended tool and its tracker was finalized twice (Tracker._removeSwitch TypeError in Draft's queue)."""
        kinds = types.SimpleNamespace(getClassTypeId=lambda: "button")
        moves = types.SimpleNamespace(getClassTypeId=lambda: "location")
        coin = types.SimpleNamespace(SoMouseButtonEvent=kinds, SoLocation2Event=moves)
        view = mock.Mock()
        snapper = types.SimpleNamespace(callbackClick="click", callbackMove="move", view=view)
        with patch_modules({"pivy": types.SimpleNamespace(coin=coin), "pivy.coin": coin}):
            self.assertTrue(self.module.drop_point_request(snapper))
            self.assertFalse(self.module.drop_point_request(snapper), "nothing left the second time")
        view.removeEventCallbackPivy.assert_has_calls([mock.call("button", "click"), mock.call("location", "move")])
        self.assertEqual((snapper.callbackClick, snapper.callbackMove), (None, None))
        self.assertFalse(self.module.drop_point_request(None), "no Snapper yet")
        source = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        body = source[source.index("def end_draft_tool"):source.index("def install_draft_lifecycle")]
        self.assertIn('drop_point_request(getattr(FoamGui, "Snapper", None))', body)

    def test_draft_edits_close_only_panel_is_its_own(self):
        """W1-B2 sweep (BUG-2938): Draft Edit's panel is the toolbar's form-less task (makeDumbTask: a Close button);
        Edit ended by Hatch or an array kept it on screen, so their own panel was refused ("Active task dialog
        found"). It is Edit's while its close callback is Edit's and the dialog shows exactly that panel's content."""
        held = self.module.holds_dumb_task

        class Edit:
            def finish(self):
                pass

        edit, other = Edit(), Edit()
        toolbar = types.SimpleNamespace(sourceCmd=edit)
        toolbar.finish = types.MethodType(lambda self: None, toolbar)
        owner = self.module.dumb_task_owner
        self.assertIs(owner(toolbar, toolbar.finish), edit, "editUi closes through the toolbar's finish")
        self.assertIs(owner(toolbar, other.finish), other, "selectUi closes through the tool's finish")
        self.assertIsNone(owner(toolbar, None))
        bar = types.SimpleNamespace(foamcadDumbTask=(edit, None))
        self.assertTrue(held(edit, bar, []))
        self.assertFalse(held(edit, bar, ["sketch form"]), "another dialog came since (a sketch)")
        self.assertFalse(held(other, bar, []), "another tool's close callback")
        self.assertFalse(held(edit, types.SimpleNamespace(), []), "no form-less task was made")
        self.assertFalse(held(edit, None, []))
        extra = object()
        bar.foamcadDumbTask = (edit, extra)
        self.assertTrue(held(edit, bar, [extra]))
        self.assertFalse(held(edit, bar, [object()]))
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        body = text[text.index("def owns_dialog"):text.index("def watch_tool")]
        self.assertIn("holds_dumb_task(cmd", body)
        self.assertIn("bar.makeDumbTask = dumb_task", text)

    def test_a_tool_s_next_panel_is_its_own_before_it_shows(self):
        """W1-B2 sweep (early_end_probe): Scale's factor panel after its base point, and the next point panel of Arc
        by 3 Points, were not visible yet when the previous panel's deletion was handled, so the tool was taken as
        closed by another route and ended (Scale scaled nothing, the arc was never made). The dialog content
        decides: the tool's own form, or Draft's shared panel while it is on, is the tool's."""
        shows = self.module.shows_draft_panel
        cmd, other = object(), object()
        form, base, sketch = object(), object(), object()
        bar = types.SimpleNamespace(isTaskOn=True, baseWidget=base)
        self.assertTrue(shows(cmd, bar, [form], [form]), "Scale's factor panel")
        self.assertTrue(shows(cmd, bar, [base], []), "the next point panel on Draft's shared panel")
        self.assertFalse(shows(cmd, bar, [sketch], [form]), "a sketch opened by Edit Sketch -> Yes")
        bar.isTaskOn = False
        self.assertFalse(shows(cmd, bar, [base], []), "the shared panel is off: not a Draft panel any more")
        self.assertFalse(shows(cmd, None, [sketch], []))
        bar.foamcadDumbTask = (cmd, None)
        self.assertTrue(shows(cmd, bar, [], []), "Draft Edit's form-less panel")
        self.assertFalse(shows(other, bar, [], []))

        class TaskBox:  # what getDialogContent hands back: the task box that holds the form
            def __init__(self, held):
                self.held = held

            def isAncestorOf(self, widget):  # noqa: N802 - Qt API
                return widget is self.held

        del bar.foamcadDumbTask  # no form-less task now
        bar.isTaskOn = True
        self.assertTrue(shows(cmd, bar, [TaskBox(base)], []), "Draft's shared panel inside its task box")
        self.assertTrue(shows(cmd, bar, [TaskBox(form)], [form]), "the tool's form inside its task box")
        self.assertFalse(shows(cmd, bar, [TaskBox(sketch)], [form]))

    def test_an_ended_tool_leaves_no_point_prompt(self):
        """W1-B2 (early_end_probe): Arc by 3 Points ended while it waited for a point left the toolbar's point
        callback (Snapper.getPoint) set, so the next tool's typed point (Scale's base point) went to the ended
        arc, raised in its tracker and closed Scale's panel. Ending a tool clears it, as Draft's offUi does."""
        bar = types.SimpleNamespace(pointcallback=object())
        self.assertTrue(self.module.clear_point_prompt(bar))
        self.assertIsNone(bar.pointcallback)
        self.assertFalse(self.module.clear_point_prompt(bar))
        self.assertFalse(self.module.clear_point_prompt(None))
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        body = text[text.index("def end_draft_tool"):text.index("def menu_done")]
        self.assertIn("clear_point_prompt(bar)", body)
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        body = text[text.index("def _panel_gone"):text.index("def end_draft_tool")]
        self.assertIn("todo.ToDo.itinerary and tries > 0", body, "waits while Draft's own steps are queued")

    def test_a_foamcad_tool_ends_the_running_draft_tool(self):
        """W1-B2 sweep: Draft Line kept running (its panel and point callbacks) when Pull armed."""
        module, ended = self.module, []
        cmd = types.SimpleNamespace()
        app = types.SimpleNamespace(activeDraftCommand=cmd)
        with patch_modules({"FoamApp": app}), mock.patch.object(module, "end_draft_tool", side_effect=ended.append):
            self.assertIs(module.end_active_draft_tool(), cmd)
            app.activeDraftCommand = None
            self.assertIsNone(module.end_active_draft_tool())
        self.assertEqual(ended, [cmd])

    def test_a_menu_command_ends_when_its_menu_closes(self):
        """W1-B2 sweep (BUG-2938): Add to Layer (and Move to Group) stay the active Draft command after their menu
        closes, chosen or dismissed, so Esc never ended them; they end with the menu now."""
        module, ended = self.module, []
        cmd, other = types.SimpleNamespace(), types.SimpleNamespace()
        bar = types.SimpleNamespace(sourceCmd=cmd)
        app = types.SimpleNamespace(activeDraftCommand=cmd)
        with patch_modules({"FoamApp": app}), mock.patch.object(module, "end_draft_tool", side_effect=ended.append):
            self.assertTrue(module.menu_done(bar, cmd), "dismissed: the command is still active")
            self.assertIsNone(bar.sourceCmd)
            app.activeDraftCommand, bar.sourceCmd = other, other
            self.assertFalse(module.menu_done(bar, cmd), "another tool runs now: left alone")
            self.assertIs(bar.sourceCmd, other)
            self.assertFalse(module.menu_done(bar, None))
        self.assertEqual(ended, [cmd])
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("bar.popupMenu = popup_menu", text)

    def test_a_menu_command_ends_the_running_tool_first(self):
        """W1-B2 sweep (BUG-2938): Add to Layer (a menu, never the active Draft command) left Draft Edit running
        with the toolbar's source taken over, so Edit could no longer end from its panel. The running tool ends
        before the menu shows and the menu command stays the toolbar's source for its entry."""
        module, ended = self.module, []
        menu_cmd, edit = types.SimpleNamespace(), types.SimpleNamespace()
        bar = types.SimpleNamespace(sourceCmd=menu_cmd)
        app = types.SimpleNamespace(activeDraftCommand=edit)

        def finish(cmd):  # stock DraftTool.finish clears the toolbar's source
            ended.append(cmd)
            bar.sourceCmd = None
            app.activeDraftCommand = None

        with patch_modules({"FoamApp": app}), mock.patch.object(module, "end_draft_tool", side_effect=finish):
            self.assertIs(module.end_for_menu(bar, menu_cmd), edit)
            self.assertIs(bar.sourceCmd, menu_cmd)
            self.assertIsNone(module.end_for_menu(bar, menu_cmd), "nothing runs: nothing ended")
            app.activeDraftCommand = menu_cmd
            self.assertIsNone(module.end_for_menu(bar, menu_cmd), "the menu command itself is not ended")
        self.assertEqual(ended, [edit])
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("end_for_menu(self, self.sourceCmd)", text)

    def test_an_array_panel_takes_the_focus_for_esc(self):
        """W1-B2 sweep: Esc reaches a task panel only through the focus; the array tools left it on the ribbon, so
        Esc did not cancel them. A panel that already holds the focus (Draft's point fields) keeps it."""
        module = self.module

        class Form:
            def __init__(self, inner=()):
                self.inner, self.focused = list(inner), False

            def isVisible(self):  # noqa: N802 - Qt API
                return True

            def isAncestorOf(self, widget):  # noqa: N802 - Qt API
                return widget in self.inner

            def setFocus(self):  # noqa: N802 - Qt API
                self.focused = True

        field = object()
        form = Form([field])
        self.assertTrue(module.focus_panel([form], "ribbon button"))
        self.assertTrue(form.focused)
        form.focused = False
        self.assertFalse(module.focus_panel([form], field), "the point field keeps the focus")
        self.assertFalse(module.focus_panel([form], form))
        self.assertFalse(module.focus_panel([], None), "no panel")
        self.assertFalse(form.focused)

    def test_the_focus_waits_until_the_array_panel_shows(self):
        """W1-B2 sweep (edit_menu_probe): one event-loop turn after OrthoArray started, its panel was not shown yet,
        so the focus stayed on the ribbon and Esc did not cancel it. The focus step waits for the panel and stops
        once the tool no longer runs."""
        module = self.module

        class Form:
            def __init__(self, shown):
                self.shown, self.focused = shown, False

            def isVisible(self):  # noqa: N802 - Qt API
                return self.shown

            def isAncestorOf(self, widget):  # noqa: N802 - Qt API
                return False

            def setFocus(self):  # noqa: N802 - Qt API
                self.focused = True

        cmd, form = object(), Form(False)
        self.assertEqual(module.focus_step(cmd, cmd, True, [form], None), "wait", "panel not shown yet")
        self.assertEqual(module.focus_step(cmd, cmd, False, [form], None), "wait", "not its dialog yet")
        self.assertEqual(module.focus_step(cmd, None, True, [form], None), "stop", "the tool ended")
        form.shown = True
        self.assertEqual(module.focus_step(cmd, cmd, True, [form], None), "done")
        self.assertTrue(form.focused)
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn('step == "wait" and tries > 0', text)

    def test_every_draft_tool_base_is_wrapped(self):
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("install_draft_lifecycle()  # BUG-2746", text)
        self.assertIn("(gui_base_original.DraftTool, gui_base.GuiCommandBase, gui_hatch.Draft_Hatch)", text)


class TestStretchTypedCorner(unittest.TestCase):
    """W1-B2 (T226): stock Stretch set its selection rectangle's opposite corner only on a mouse move, so a typed
    second corner was ignored and nothing was stretched (sweep-b5: the wire stayed as it was)."""

    def test_a_typed_second_corner_sets_the_rectangle(self):
        module, _panels = _drafting_module()
        calls = []

        class Tracker:
            def update(self, point):
                calls.append(("update", point))

        class Stretch:
            step = 2
            rectracker = Tracker()

            def addPoint(self, point):  # noqa: N802 - Draft API
                calls.append(("stock", point, self.step))

        add = module.stretch_typed_corner(Stretch.addPoint)
        tool = Stretch()
        add(tool, "p2")
        self.assertEqual(calls, [("update", "p2"), ("stock", "p2", 2)])
        calls.clear()
        tool.step = 3
        add(tool, "p3")
        self.assertEqual(calls, [("stock", "p3", 3)], "the displacement points leave the rectangle")
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("stretch.addPoint = stretch_typed_corner(stretch.addPoint)", text)


class TestFilletRadiusFitsTheSelection(unittest.TestCase):
    """BUG-2774: the Fillet card started at Draft's remembered 100 mm on two 20 mm lines."""

    def setUp(self):
        self.module, self.panels = _drafting_module()

    def test_scaled(self):
        radius = self.panels.scaled_radius
        self.assertEqual(radius(100.0, [20.0, 20.0]), 5.0)
        self.assertEqual(radius(100.0, [50.0, 80.0]), 10.0)
        self.assertEqual(radius(100.0, [9.0]), 2.0)
        self.assertEqual(radius(3.0, [20.0, 20.0]), 3.0, "a remembered radius that fits is kept")
        self.assertEqual(radius(100.0, []), 100.0, "nothing picked: the remembered radius")


class TestReceiptsAreReadWhenSettled(unittest.TestCase):
    """BUG-2421: a routed op returns a pending Receipt from the GUI invoke; sketch OFFSET and REGION.SYNC were
    read at once (safe only while both ops stay instant). Their results are now read in a `when_done`."""

    @staticmethod
    def _function(path, name):
        import ast  # noqa: PLC0415

        tree = ast.parse((_MODULE / "Gui" / path).read_text(encoding="utf-8"))
        return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)

    def test_offset_remembers_the_distance_once_settled(self):
        import ast  # noqa: PLC0415

        apply = next(n for n in ast.walk(self._function("sketch_tools.py", "show_offset"))
                     if isinstance(n, ast.FunctionDef) and n.name == "apply")
        direct = [n for n in apply.body if isinstance(n, ast.If)]
        self.assertEqual(direct, [], "apply must not read the result before it settles")
        calls = [n.func.id for n in ast.walk(apply) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
        self.assertIn("when_done", calls)

    def test_offset_remembers_the_distance_in_mm(self):
        """BUG-2427: the remembered distance is float() of the field's Quantity (mm), not its `.value`."""
        from foamcad.facade import Quantity  # noqa: PLC0415

        text = (_MODULE / "Gui" / "sketch_tools.py").read_text(encoding="utf-8")
        self.assertIn('SetFloat("SketchOffsetDistance", float(values["distance"]))', text)
        self.assertNotIn('getattr(values["distance"], "value"', text)
        self.assertAlmostEqual(float(Quantity(1.5, "cm")), 15.0)  # what that read gets from a cm entry
        self.assertNotEqual(Quantity(1.5, "cm").value, 15.0)  # what the old `.value` read stored as mm

    def test_region_sync_selects_in_a_done_callback(self):
        import ast  # noqa: PLC0415

        # BUG-3730: begin's finished() hands the sync to _sync_regions, which every sketch exit shares.
        calls = [n.func.id for n in ast.walk(self._function("draw_session.py", "finished"))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
        self.assertIn("_sync_regions", calls)
        finished = self._function("draw_session.py", "_sync_regions")
        wrapped = [n for n in ast.walk(finished) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "when_done"
                   and isinstance(n.args[0], ast.Call) and any(isinstance(a, ast.Constant) and a.value == "CAD.SKETCH.REGION.SYNC"
                           for a in ast.walk(n.args[0]))]
        self.assertEqual(len(wrapped), 1)
        reads = [n for n in ast.walk(finished) if isinstance(n, ast.Attribute) and n.attr == "succeeded"]
        select = next(n for n in ast.walk(finished) if isinstance(n, ast.FunctionDef) and n.name == "select")
        self.assertTrue(all(any(r is m for m in ast.walk(select)) for r in reads), "only select() reads the result")


class TestCleanupMeetsDeletedObjects(unittest.TestCase):
    """BUG-2417: the grips' Draft_Edit finish and the hosted dialog's deleteLater may meet a deleted object."""

    _module = TestTheLayerManagerIsModeless._module

    def test_quietly_swallows_a_deleted_object_only(self):
        module = self._module()
        gone = mock.Mock(side_effect=RuntimeError("Internal C++ object already deleted."))
        self.assertFalse(module.quietly(gone))
        self.assertFalse(module.quietly(mock.Mock(side_effect=ReferenceError("dead"))))
        self.assertTrue(module.quietly(mock.Mock()))
        with self.assertRaises(ValueError):  # anything else is a real fault and is not hidden
            module.quietly(mock.Mock(side_effect=ValueError("bug")))

    def test_both_cleanups_use_it(self):
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        self.assertIn("quietly(dialog.deleteLater)", text)


class TestALockedObjectIsNotEdited(unittest.TestCase):
    """PLAN-021 layer lock: a tree double-click on an object of a locked layer does not leave it in edit."""

    _module = TestTheLayerManagerIsModeless._module

    def test_the_edit_is_left_with_the_reason(self):
        module = self._module()
        gui_document = mock.Mock()
        gui = mock.MagicMock()
        gui.getDocument.return_value = gui_document
        status = types.ModuleType("Gui.statusbar")
        status.user_error = mock.Mock()
        obj = mock.Mock(Label="Wall line", Document=mock.Mock(Name="Doc"))
        with patch_modules({"FoamGui": gui, "Gui.statusbar": status}):
            module.refuse_locked_edit(obj, mock.Mock(Label="Walls"))
        gui_document.resetEdit.assert_called_once_with()
        self.assertIn("locked layer Walls", status.user_error.call_args[0][0])

    def test_the_grip_observer_watches_edits(self):
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        install = text[text.index("def install_grips"):text.index("def open_bridge")]  # BUG-2938: no update_grips
        self.assertIn("FoamGui.addDocumentObserver(observer)", install)
        slot = text[text.index("def slotInEdit"):text.index("def refuse_locked_edit")]
        self.assertIn("locked_layer(obj)", slot)
        self.assertIn("refuse_locked_edit(obj, layer)", slot)


class TestDraftCommandsPassObjectNames(unittest.TestCase):
    """BUG-2604: Trim/Extend, Fillet and Stretch handed DRAFT.MODIFY the Draft objects themselves. A routed command
    encodes its parameters for the worker (foamcad.agent.codec), which refuses an object ("Unsupported workflow value:
    FeaturePython"), and the facade looks objects up by name anyway. Every `objects=` is a list of names."""

    def test_every_draft_invoke_names_its_objects(self):
        import ast

        tree = ast.parse((_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8"))
        seen = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "invoke" and node.args
                    and isinstance(node.args[0], ast.Constant) and str(node.args[0].value).startswith("DRAFT.")):
                continue
            for keyword in node.keywords:
                if keyword.arg != "objects":
                    continue
                value = keyword.value
                items = [value.elt] if isinstance(value, ast.ListComp) else getattr(value, "elts", [value])
                for item in items:
                    seen.append(ast.unparse(item))
                    named = (isinstance(item, ast.Attribute) and item.attr == "Name") or (
                        isinstance(item, ast.Subscript) and ast.unparse(item.slice) == "'Object'")  # Draft snap info
                    self.assertTrue(named, "line %d passes %s, not a name" % (node.lineno, ast.unparse(value)))
        self.assertGreaterEqual(len(seen), 5, seen)

    def test_the_worker_codec_takes_names_and_refuses_objects(self):
        from foamcad.agent.codec import encode

        self.assertEqual(encode(["Line", "Line001"]), ["Line", "Line001"])
        with self.assertRaises(TypeError):
            encode([types.SimpleNamespace(Name="Line")])



class TestDraftHandlersOwnDocument(unittest.TestCase):
    """W1-B2: a DRAFT.* handler runs with its command's document active (Draft's make_* write to the active one)
    and gives the previous active document back."""

    def test_the_command_s_document_is_active_while_the_handler_runs(self):
        from foamcad.cad import draft_2d

        target, other = types.SimpleNamespace(Name="Target"), types.SimpleNamespace(Name="Other")
        docs = {"Target": target, "Other": other}
        app = types.SimpleNamespace(ActiveDocument=other)
        app.setActiveDocument = lambda name: setattr(app, "ActiveDocument", docs[name])
        seen = []
        handler = draft_2d._on_own_document(lambda ctx: seen.append(app.ActiveDocument))
        with patch_modules({"FoamApp": app}):
            handler(types.SimpleNamespace(document=target))
        self.assertEqual((seen, app.ActiveDocument), ([target], other))

    def test_every_draft_handler_is_wrapped(self):
        from foamcad.cad import draft_2d

        self.assertEqual({op: fn.__code__.co_name for op, fn in draft_2d.DRAFT_HANDLERS.items()},
                         {op: "run" for op in draft_2d.DRAFT_HANDLERS})



class TestCallbackRelease(unittest.TestCase):
    """W1-B3 (BUG-3084/3085/2942): a Draft tool's view callback is taken off the view once. The view's removal
    released a reference whether or not the callback was still registered, so a second removal freed the callable
    while the tool still held it."""

    def setUp(self):
        self.module, _panels = _drafting_module()

    def test_the_tool_s_call_is_cleared_when_it_is_taken_off(self):
        call = object()
        tool = types.SimpleNamespace(call=call)
        self.assertTrue(self.module.release_call(tool, call))
        self.assertIsNone(tool.call)
        self.assertFalse(self.module.release_call(tool, call), "taken off once")

    def test_another_callback_or_none_leaves_the_tool_s_call(self):
        call = object()
        tool = types.SimpleNamespace(call=call)
        self.assertFalse(self.module.release_call(tool, object()))
        self.assertFalse(self.module.release_call(tool, None))
        self.assertIs(tool.call, call)
        self.assertFalse(self.module.release_call(types.SimpleNamespace(), call), "a tool without a call")

    def test_scale_s_numeric_input_takes_the_call_off_at_the_base_point_and_the_third_point(self):
        takes = self.module.scale_takes_call_off
        call = object()
        self.assertTrue(takes(types.SimpleNamespace(call=call, pickmode=False, node=[])), "the base point")
        self.assertFalse(takes(types.SimpleNamespace(call=call, pickmode=True, node=[1])), "the reference start")
        self.assertTrue(takes(types.SimpleNamespace(call=call, pickmode=True, node=[1, 2])), "the reference end")
        self.assertFalse(takes(types.SimpleNamespace(call=None, pickmode=False, node=[])), "nothing to take off")

    def test_a_tool_being_ended_up_the_stack_is_not_ended_again(self):
        finishing = self.module._finishing
        cmd, other = object(), object()

        def completed(self):  # noqa: ARG001 - the frame's self is what is read
            return finishing(cmd)

        def finish(self):  # noqa: ARG001
            return finishing(cmd)

        def end_draft_tool(cmd):  # noqa: ARG001 - the frame's cmd is what is read
            return finishing(other)

        self.assertTrue(completed(cmd), "the array tools' completed()")
        self.assertTrue(finish(cmd))
        self.assertFalse(completed(other), "another tool's completed()")
        self.assertTrue(end_draft_tool(other))
        self.assertFalse(finishing(cmd), "nothing up the stack")

    def test_the_lifecycle_installs_the_release(self):
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        body = text.split("def install_draft_lifecycle", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("install_callback_release()", body)
        release = text.split("def install_callback_release", 1)[1].split("\nclass ", 1)[0]
        for hook in ("tool.end_callbacks = end_callbacks", "scale.numericInput = numeric_input"):
            self.assertIn(hook, release)



class TestTypedPointKept(unittest.TestCase):
    """W1-B3 (BUG-3086): a Draft field's edit survives the window losing the activation. Gui::InputField's focus-out
    rewrote "-20,95" as "-2095.00" (no unit on Draft's fields; the comma read as a group separator), so Enter gave X
    only and the first point was lost; a selected "0.00 mm" lost its selection and the next point was appended."""

    def setUp(self):
        self.module, _panels = _drafting_module()

    def test_a_rewritten_typed_point_is_given_back_with_its_cursor(self):
        back = self.module.edit_given_back(("-20,95", -1, 0, 6), ("-2095.00", -1, 0, 8))
        self.assertEqual(back, {"text": "-20,95", "selection": None, "cursor": 6})

    def test_a_lost_selection_is_given_back(self):
        back = self.module.edit_given_back(("0.00 mm", 0, 7, 7), ("0.00 mm", -1, 0, 7))
        self.assertEqual(back, {"text": None, "selection": (0, 7), "cursor": None})

    def test_an_untouched_edit_is_left_alone(self):
        self.assertIsNone(self.module.edit_given_back(("50,30", -1, 0, 5), ("50,30", -1, 0, 5)))

    def test_a_task_panel_field_keeps_the_keyboard_when_the_window_is_activated_again(self):
        # FreeCAD's MainWindow::changeEvent re-activated the MDI view on ActivationChange and took the keyboard
        self.assertTrue(self.module.field_keeps_keyboard(True, True))

    def test_otherwise_the_stock_activation_runs(self):
        self.assertFalse(self.module.field_keeps_keyboard(False, True))  # the window loses the activation
        self.assertFalse(self.module.field_keeps_keyboard(True, False))  # the keyboard was not in the task panel

    def test_every_draft_panel_gets_the_keeper(self):
        text = (_MODULE / "Gui" / "commands_drafting.py").read_text(encoding="utf-8")
        body = text.split("def install_draft_lifecycle", 1)[1].split("\ndef ", 1)[0]
        task_ui = body.split("def task_ui", 1)[1].split("bar.taskUi = task_ui", 1)[0]
        self.assertIn("keep_typed_point(self)", task_ui)


if __name__ == "__main__":
    unittest.main()
