# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X2: BUG-3341 (typed values for the stock sketch draw tools in the Options dock) and BUG-3347
(Attach attaches the selected sketch to the other selected references). Plain CPython; the live run is
bug3341_3347_sketch_values_attach_p24_gui_check.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui import sketch_attach, sketch_values  # noqa: E402

SK = "Sketcher::SketchObject"


class TestAttachRequest(unittest.TestCase):
    def test_sketch_and_face_attach_the_sketch_to_the_face(self):
        self.assertEqual(sketch_attach.attach_request([("S", SK, ()), ("Box", "Part::Box", ("Face6",))]),
                         ("attach", "S", ["Box.Face6"]))

    def test_order_and_several_references(self):
        got = sketch_attach.attach_request([("Box", "Part::Box", ("Edge1", "Vertex2")), ("S", SK, ()),
                                            ("Plane", "App::Plane", ())])
        self.assertEqual(got, ("attach", "S", ["Box.Edge1", "Box.Vertex2", "Plane"]))

    def test_sketch_alone_is_refused_with_what_to_add(self):
        kind, reason = sketch_attach.attach_request([("S", SK, ())])
        self.assertEqual(kind, "refuse")
        self.assertIn("face, edge or vertex", reason)
        self.assertIn("S", reason)

    def test_other_selections_keep_the_stock_command(self):
        for selection in ([("Box", "Part::Box", ("Face6",))],  # references only: the stock list of sketches
                          [("S", SK, ()), ("T", SK, ())],  # two sketches: which one is ambiguous
                          [("S", SK, ("Edge1",)), ("Box", "Part::Box", ("Face1",))],  # sketch geometry is a reference
                          []):
            self.assertEqual(sketch_attach.attach_request(selection), ("stock",), selection)

    def test_the_ribbon_routes_attach_before_the_stock_command(self):
        ribbon = (_MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        run = ribbon[ribbon.index("def _run(action: str)"):]
        run = run[:run.index("\ndef ")]
        self.assertLess(run.index('action == "Sketcher_MapSketch"'), run.index("return run_command(action)"))
        self.assertIn("attach_selected()", run)
        source = (_MODULE / "Gui" / "sketch_attach.py").read_text(encoding="utf-8")
        self.assertIn('invoke("CAD.SKETCH.ATTACH"', source)  # facade only: one undo step, journaled


class TestSketchValues(unittest.TestCase):
    def test_show_all_written_once(self):
        self.assertEqual(sketch_values.ovp_visibility_to_set(False), 2)
        self.assertIsNone(sketch_values.ovp_visibility_to_set(True))

    def test_apply_writes_once_then_keeps_the_users_choice(self):
        class Group:
            def __init__(self):
                self.ints, self.bools = {"OnViewParameterVisibility": 1}, {}

            def GetBool(self, name, default):  # noqa: N802 - parameter group API
                return self.bools.get(name, default)

            def SetBool(self, name, value):  # noqa: N802
                self.bools[name] = value

            def SetInt(self, name, value):  # noqa: N802
                self.ints[name] = value

        group = Group()
        self.assertEqual(sketch_values.apply_ovp_default(group), 2)
        self.assertEqual(group.ints["OnViewParameterVisibility"], 2)
        group.ints["OnViewParameterVisibility"] = 1  # the user picks "dimensional only" in the settings
        self.assertIsNone(sketch_values.apply_ovp_default(group))
        self.assertEqual(group.ints["OnViewParameterVisibility"], 1)

    def test_labels_follow_the_unit(self):
        labels = sketch_values.value_labels
        self.assertEqual(labels([("ovp:x", "-10 mm"), ("ovp:y", "5.00 mm")]), ["X", "Y"])
        self.assertEqual(labels([("ovp:length", "12 mm"), ("ovp:angle", "30°")]), ["Length", "Angle"])
        self.assertEqual(labels([("ovp:diameter", "10 mm")]), ["Diameter"])
        # a build whose view does not name its boxes: the unit's kind, numbered when used twice
        self.assertEqual(labels([("", "-10 mm"), ("", "5.00 mm")]), ["Length 1", "Length 2"])
        self.assertEqual(labels([("", "12.86 mm"), ("", "38.94°")]), ["Length", "Angle"])

    def test_the_view_names_its_boxes(self):  # the one core change: EditableDatumLabel names its spin box
        source = (_MODULE.parents[1] / "Gui" / "EditableDatumLabel.cpp").read_text(encoding="utf-8")
        names = source[source.index("static const char* const names[]"):]
        names = names[:names.index("};")]
        order = ["ANGLE", "DISTANCE", "DISTANCEX", "DISTANCEY", "RADIUS", "DIAMETER", "SYMMETRIC", "ARCLENGTH"]
        header = (_MODULE.parents[1] / "Gui" / "SoDatumLabel.h").read_text(encoding="utf-8")
        enum = header[header.index("enum Type"):header.index("};", header.index("enum Type"))]
        self.assertEqual([w.strip(" ,") for w in enum.split("{")[1].split() if w.strip(" ,")], order)
        quoted = [part for i, part in enumerate(names.split('"')) if i % 2]
        self.assertEqual(quoted, ["ovp:angle", "ovp:length", "ovp:x", "ovp:y", "ovp:radius", "ovp:diameter",
                                  "ovp:symmetric", "ovp:arc_length"])
        self.assertTrue(set(quoted) <= set(sketch_values.OVP_NAMES))
        self.assertEqual(source.count("nameSpinbox(spinBox"), 2)  # at startEdit and at setLabelType

    def test_refusal_names_the_reason(self):
        self.assertEqual(sketch_values.refusal("12", True), "")
        self.assertIn("abc", sketch_values.refusal("abc", False))
        self.assertTrue(sketch_values.refusal("  ", True))

    def test_wired_into_the_hosted_tool_widget(self):
        settings = (_MODULE / "Gui" / "sketch_tool_settings.py").read_text(encoding="utf-8")
        self.assertIn("mirror(widget)", settings[settings.index("def host("):])
        self.assertIn("apply_ovp_default(", settings[settings.index("def install("):])
        give_back = settings[settings.index("def _give_back"):settings.index("def _gone")]
        self.assertIn("_stop_values()", give_back)
        values = (_MODULE / "Gui" / "sketch_values.py").read_text(encoding="utf-8")
        self.assertIn("Qt.Key_Return", values)  # a typed value is locked in its OVP as Enter there does
        self.assertNotIn("deleteLater", values)  # the group is the Sketcher widget's child

    def test_a_new_value_box_always_gets_a_fresh_creation_number(self):
        # BUG-4692: the view frees its value boxes (deleteLater) and a new one can take a freed one's address, the
        # key of `order`; keeping the old number put a line's Angle box first and a typed length set the angle
        values = (_MODULE / "Gui" / "sketch_values.py").read_text(encoding="utf-8")
        self.assertNotIn("self.order.setdefault(", values)
        self.assertIn("self.order[_key(event.child())] = self.made", values)
        self.assertIn("self.made += 1", values)


if __name__ == "__main__":
    unittest.main()
