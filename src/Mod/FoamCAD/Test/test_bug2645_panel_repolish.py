# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2645: no widget is polished again while the options panel is built.

A value+unit field was made in the form and then moved into its row: the unit combo's popup list (polished when
its items were added) was polished again with its viewport and scroll bars, against the window's style sheet, once
per unit row (live: 12 per EnclosureBox card, PERF r10 h1; here 54 StyleChanges before, 20 after, all Qt's own).
A field with a second widget is now made in its row.
Uses the BUG-2566 panel fixture (Move Face fields under a style sheet, offscreen Qt).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_bug2566_panel_build as base  # noqa: E402

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
options_host = base.options_host


class PanelRepolishTests(base.PanelBuildTests):
    # only this module's test runs here; the BUG-2566 ones run in their own module
    test_no_polished_widget_is_moved_while_the_panel_is_built = None
    test_the_panel_keeps_its_shape = None

    def test_no_widget_gets_a_style_change_after_its_polish(self):
        import shiboken6
        QtCore, QtWidgets = self.QtCore, self.QtWidgets
        polished, again = set(), []

        class Watch(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                if isinstance(watched, QtWidgets.QWidget):
                    key = shiboken6.getCppPointer(watched)[0]
                    if event.type() == QtCore.QEvent.Polish:
                        polished.add(key)
                    elif event.type() == QtCore.QEvent.StyleChange and key in polished:
                        chain, w = [], watched
                        while w is not None and len(chain) < 4:
                            chain.append("%s/%s" % (w.metaObject().className(), w.objectName()))
                            w = w.parentWidget()
                        again.append(" < ".join(chain))
                return False

        watch = Watch()
        self.app.installEventFilter(watch)
        try:
            dock = options_host.show_options('Move', 'Move Face', base._move_face_fields(), lambda values: None,
                                             preview=lambda values: None)
        finally:
            self.app.removeEventFilter(watch)
        self.addCleanup(options_host._dispose_existing)
        # Qt's own: a combo's first addItem() makes its popup list and moves the list's two scroll bars into it
        # (inside QComboBox, the same for every combo); everything else is the panel's doing and must not happen
        own = [c for c in again if not c.startswith("QScrollBar/ < QWidget/qt_scrollarea_")
               or "< QComboBoxListView/" not in c]
        self.assertEqual(own, [], "widgets polished again while the panel was built")
        self.assertLessEqual(len(again), 2 * 10, again)  # 2 per combo: 4 choice + 6 unit combos

    def test_the_handle_chooser_is_made_in_the_card_it_goes_into(self):
        # live: the one re-polish left on the EnclosureBox card (PERF r10 h3) was the drag chooser, made in the dock
        # and inserted into the card's container; its popup list was polished again
        source = Path(options_host.__file__).with_name("manipulator.py").read_text(encoding="utf-8")
        self.assertIn("self.chooser = QtWidgets.QComboBox(dock.widget())", source)
        self.assertIn("QtWidgets.QPushButton(tr('Switch to Oblique View'), dock.widget())", source)

    def test_side_widget_fields_are_the_ones_made_in_a_row(self):
        field = options_host.OptionField
        for kind in ("length", "angle", "pick", "direction", "path"):
            self.assertTrue(options_host.has_side_widget(field("f", "F", kind, None)), kind)
        for kind in ("choice", "bool", "text", "int", "float"):
            self.assertFalse(options_host.has_side_widget(field("f", "F", kind, None)), kind)


if __name__ == '__main__':
    unittest.main()
