# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2660: the Inspect dock's first build makes only the widgets the shown query needs.

Plain CPython, Qt replaced by mocks that count the widgets made. The dock's first ``setWidget`` sizes the body,
which polishes every widget under it against the window's style sheet: a 797 ms GUI turn for QueryCapabilities in a
sweep. The old `_build` made every parameter row (target, density, revisions, release class: 2 line edits, 5 combo
boxes, 9 labels...) for every query; now a row is built the first time a query declares its parameter.
"""

import sys
import types
import unittest
from importlib import util
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(MODULE / "Gui"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from _module_stubs import ModuleStubs  # noqa: E402


def _stub(name, **attributes):
    module = sys.modules.get(name) or types.ModuleType(name)
    for key, value in attributes.items():
        if not hasattr(module, key):
            setattr(module, key, value)
    return module


class _Console:
    def _record(self, *_args):
        pass

    PrintMessage = PrintWarning = PrintError = PrintLog = _record


_STUBS = ModuleStubs({
    "FoamApp": _stub("FoamApp", Console=_Console(), ActiveDocument=None, GuiUp=True,
                     Version=lambda: ("1", "0", "0", "stub")),
    "FoamGui": _stub("FoamGui", getMainWindow=lambda: None, ActiveDocument=None),
})
with _STUBS:
    _spec = util.spec_from_file_location("bug2660_panel_query", MODULE / "Gui" / "panel_query.py")
    panel_query = util.module_from_spec(_spec)
    _spec.loader.exec_module(panel_query)
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

PARAMETER_WIDGETS = ("QLineEdit", "QPushButton", "QCheckBox", "QComboBox", "QLabel")


class Form:
    """A QFormLayout that keeps its rows in order."""

    def __init__(self, *_args):
        self.rows = []

    def addRow(self, label, widget):  # noqa: N802 - Qt spelling
        self.rows.append(widget)

    def insertRow(self, index, label, widget):  # noqa: N802 - Qt spelling
        self.rows.insert(index, widget)


class Widget(mock.MagicMock):
    """Every widget made is its own object."""


def _qt(query_id):
    QtCore, QtGui = mock.MagicMock(), mock.MagicMock()
    made = {}

    def maker(kind):
        def make(*_args, **_kwargs):
            made[kind] = made.get(kind, 0) + 1
            widget = Widget()
            widget.itemData.return_value = query_id  # the selector shows *query_id*
            return widget

        return make

    for kind in PARAMETER_WIDGETS + ("QDockWidget", "QWidget", "QTreeWidget"):
        setattr(QtGui, kind, mock.MagicMock(side_effect=maker(kind)))
    QtGui.QFormLayout = Form
    return QtCore, QtGui, made


class FirstBuild(unittest.TestCase):
    def build(self, query_id):
        QtCore, QtGui, made = _qt(query_id)
        app = mock.MagicMock(ActiveDocument=None)
        with mock.patch.object(panel_query, "_qt", lambda: (QtCore, QtGui)), \
                mock.patch.object(panel_query, "FoamApp", app), \
                mock.patch.object(panel_query, "_follow_selection") as follow, \
                mock.patch.object(panel_query, "_fill_revisions") as revisions:
            dock = panel_query._build(mock.MagicMock())
            self.dock, self.made, self.follow, self.revisions = dock, made, follow, revisions
            self.patches = (QtCore, QtGui, app)
        return dock

    def show(self, query_id):
        QtCore, QtGui, app = self.patches
        self.dock._foamcad_selector.itemData.return_value = query_id
        with mock.patch.object(panel_query, "_qt", lambda: (QtCore, QtGui)), \
                mock.patch.object(panel_query, "_follow_selection", self.follow), \
                mock.patch.object(panel_query, "_fill_revisions", self.revisions):
            panel_query._show_fields(self.dock)

    def test_the_first_build_makes_no_parameter_row(self):
        dock = self.build("QUERY.DOCUMENT_INVENTORY")
        self.assertEqual(dock._foamcad_fields, {})
        self.assertNotIn("QLineEdit", self.made)
        self.assertEqual(self.made.get("QComboBox"), 1, "only the query selector: %s" % self.made)
        self.assertEqual(self.made.get("QLabel"), 1, "only the header: %s" % self.made)
        self.follow.assert_not_called()

    def test_capabilities_builds_only_its_release_class(self):
        self.build("QUERY.DOCUMENT_INVENTORY")
        self.show("QUERY.CAPABILITIES")
        self.assertEqual(sorted(self.dock._foamcad_fields), ["release_class"])
        self.assertEqual(self.made.get("QComboBox"), 2, self.made)  # the selector and the release class

    def test_a_row_is_built_once_and_in_form_order(self):
        dock = self.build("QUERY.DOCUMENT_INVENTORY")
        form = dock._foamcad_form
        QtCore, QtGui, _app = self.patches
        with mock.patch.object(panel_query, "_qt", lambda: (QtCore, QtGui)), \
                mock.patch.object(panel_query, "_follow_selection", self.follow):
            panel_query._ensure_field(dock, "density")  # built first, shown after the target rows
            target = panel_query._ensure_field(dock, "target")
            self.assertIs(panel_query._ensure_field(dock, "target"), target)
        self.assertEqual(self.made.get("QLineEdit"), 2, self.made)  # target and density, once each
        order = [next(k for k, (_label, w) in dock._foamcad_fields.items() if w is row) for row in form.rows]
        self.assertEqual(order, ["target", "target_from_selection", "density", "density_from_preset",
                                 "target_from_follow"])
        self.follow.assert_called_once()

    def test_geometry_properties_shows_its_rows(self):
        self.build("QUERY.DOCUMENT_INVENTORY")
        self.show("QUERY.GEOMETRY_PROPERTIES")
        self.assertEqual(sorted(self.dock._foamcad_fields), ["density", "density_from_preset", "target",
                                                             "target_from_follow", "target_from_selection"])
        for key, (label, widget) in self.dock._foamcad_fields.items():
            widget.setVisible.assert_called_with(True)
        self.show("QUERY.CAPABILITIES")  # rows another query built are hidden, not destroyed
        self.dock._foamcad_fields["target"][1].setVisible.assert_called_with(False)
        self.dock._foamcad_fields["release_class"][1].setVisible.assert_called_with(True)

    def test_revision_rows_are_filled_when_declared(self):
        self.build("QUERY.DOCUMENT_INVENTORY")
        self.show("QUERY.REVISION_COMPARISON")
        self.assertEqual(sorted(self.dock._foamcad_fields), ["left", "right"])
        self.revisions.assert_called_once()

    def test_every_declared_widget_parameter_has_a_builder(self):
        from foamcad.query import SPECS

        declared = {name for spec in SPECS for name, _ in spec.params}
        # mass and the section plane have never had a widget in the dock
        self.assertEqual(declared - set(panel_query._FIELD_BUILDERS), {"mass", "section_plane", "section_offset"})
        self.assertTrue(set(panel_query._FIELD_BUILDERS) <= set(panel_query._FIELD_ORDER))

    def test_object_names_are_kept(self):
        text = (MODULE / "Gui" / "panel_query.py").read_text(encoding="utf-8")
        self.assertIn('DOCK_NAME = "FoamCADInspect"', text)
        self.assertIn('preset.setObjectName("FoamCADDensityPreset")', text)
        self.assertIn('follow.setObjectName("FoamCADInspectFollow")', text)


if __name__ == "__main__":
    unittest.main()
