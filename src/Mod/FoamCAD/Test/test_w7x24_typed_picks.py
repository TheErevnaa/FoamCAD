# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2763 (W7-X24): a pick box takes typed references, checked like a view pick.

The box was read-only, so Pull Up To's Up to (and every pick field) could only be filled by a view pick. Now the
text is editable; Enter or leaving the box checks the references (`typed_picks`: the object/element exists, the
field's filter and limit) and marks the field with why not; Done refuses while a typed reference is bad.
Real Qt widgets offscreen (the shared fixture)."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import options_offscreen_check as fixture  # noqa: E402

with fixture._STUBS:
    from Gui import options_host
    from Gui.options_host import OptionField
setUpModule, tearDownModule = fixture.start, fixture.stop

UP_TO = OptionField("up_to", "Up to", "pick", "", kinds=("Face",), limit=1)
FACES = OptionField("faces", "Faces", "pick", "", kinds=("Face",), limit=0)
BODY = OptionField("body", "Body", "pick", "", kinds=("Body",), limit=1)


def exists(ref):
    return "" if ref.split(".")[0] in ("Box", "Tgt") else "%s: no object named %s" % (ref, ref.split(".")[0])


class TypedPicksTests(unittest.TestCase):
    def test_good_face(self):
        self.assertEqual(options_host.typed_picks(UP_TO, " Tgt.Face5 ", exists), (("Tgt.Face5",), ""))

    def test_missing_object(self):
        refs, why = options_host.typed_picks(UP_TO, "Nope.Face1", exists)
        self.assertIn("no object named Nope", why)

    def test_wrong_kind(self):
        _refs, why = options_host.typed_picks(UP_TO, "Tgt.Edge3", exists)
        self.assertIn("takes a face", why)
        self.assertIn("an edge", why)

    def test_limit(self):
        _refs, why = options_host.typed_picks(UP_TO, "Tgt.Face1, Tgt.Face2", exists)
        self.assertIn("takes 1", why)

    def test_list_and_duplicates(self):
        self.assertEqual(options_host.typed_picks(FACES, "Box.Face1, Box.Face2, Box.Face1", exists),
                         (("Box.Face1", "Box.Face2"), ""))

    def test_whole_body_lists_the_object(self):
        self.assertEqual(options_host.typed_picks(BODY, "Box.Face3", exists), (("Box",), ""))

    def test_empty_is_not_a_problem(self):
        self.assertEqual(options_host.typed_picks(UP_TO, "  ", exists), ((), ""))


class TypedPickBoxTests(unittest.TestCase):
    def setUp(self):
        fixture.window.resize(900, 600)
        fixture.window.show()
        # BUG-4310: a module that hid the shared window (test_p24_w2b_labels' tearDown) left the application with
        # no active window while the offscreen platform kept the hidden window as its focus window, so showing it
        # again activated nothing and the box never took the keyboard (Tab gave no editingFinished).
        fixture.QtWidgets.QApplication.setActiveWindow(fixture.window)
        fixture.app.processEvents()
        self.applied = []
        import types
        selection = types.SimpleNamespace(getSelectionEx=lambda *a: [], getSelection=lambda *a: [],
                                          addObserver=lambda *a: None, removeObserver=lambda *a: None,
                                          clearSelection=lambda *a: None, addSelection=lambda *a: None,
                                          getPreselection=lambda *a: None)
        self.patches = [patch.object(options_host, "ref_problem", exists),
                        patch.object(sys.modules["FoamGui"], "Selection", selection, create=True),
                        patch.object(fixture.document, "getObject", lambda _name: None, create=True)]
        for one in self.patches:
            one.start()
        fields = (OptionField("distance", "Offset", "length", 0.0), UP_TO)
        self.dock = options_host.show_options("Pull Up To", "Pull Up To", fields,
                                              lambda values: self.applied.append(dict(values)))
        fixture.app.processEvents()
        self.box = self.dock._foamcad_fields["up_to"][0]

    def tearDown(self):
        options_host._dispose_existing()
        fixture.app.processEvents()
        for one in reversed(self.patches):
            one.stop()

    def type_into(self, text):
        from PySide6 import QtCore, QtTest
        self.box.setFocus()
        self.box.selectAll()
        QtTest.QTest.keyClicks(self.box, text)
        QtTest.QTest.keyClick(self.box, QtCore.Qt.Key_Tab)  # leave the box: editingFinished
        fixture.app.processEvents()

    def error(self):
        from PySide6 import QtWidgets
        note = self.dock.findChild(QtWidgets.QLabel, "FoamCADFieldError_up_to")
        return note.text() if note is not None else ""

    def test_box_is_editable(self):
        self.assertFalse(self.box.isReadOnly())

    def test_bad_reference_is_marked_and_refused(self):
        self.type_into("Nope.Face1")
        self.assertIn("no object named Nope", self.error())
        self.dock._foamcad_apply_button.click()
        fixture.app.processEvents()
        self.assertEqual(self.applied, [])

    def test_good_reference_commits(self):
        self.type_into("Tgt.Face5")
        self.assertEqual(self.error(), "")
        self.dock._foamcad_apply_button.click()
        fixture.app.processEvents()
        self.assertTrue(self.applied)
        self.assertEqual(self.applied[-1]["up_to"], "Tgt.Face5")


if __name__ == "__main__":
    unittest.main()
