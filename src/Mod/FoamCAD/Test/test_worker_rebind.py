# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2234: a worker rebinds the master document's name in command params onto its replica document."""

import os
import sys
import unittest
from types import MappingProxyType

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.sched.worker_facade import hide_boolean_operands, hide_new_origins, rebind_document  # noqa: E402


class RebindDocument(unittest.TestCase):
    def test_references_to_the_master_point_at_the_replica(self):
        params = MappingProxyType({
            "support_ref": {"document": "Bracket", "object": "Pad", "subelement": "Face6"},
            "members": ["Bracket#Box.Face1", ("Bracket#Box.Face2",)],
            "support": "Pad",
        })
        got = rebind_document(params, "Bracket", "snap_w0_0")
        self.assertEqual(got["support_ref"]["document"], "snap_w0_0")
        self.assertEqual(got["members"], ["snap_w0_0#Box.Face1", ("snap_w0_0#Box.Face2",)])
        self.assertEqual(got["support"], "Pad")

    def test_an_object_named_like_the_document_is_left_alone(self):  # BUG-4654
        params = {"sketch": "Sketch", "targets": ["Sketch", "Sketch.Edge1"], "name": "Sketch",
                  "source": {"object": "Sketch", "document": "Sketch"}, "source_document": "Sketch"}
        self.assertEqual(rebind_document(params, "Sketch", "base_1"),
                         {"sketch": "Sketch", "targets": ["Sketch", "Sketch.Edge1"], "name": "Sketch",
                          "source": {"object": "Sketch", "document": "base_1"}, "source_document": "base_1"})

    def test_names_that_only_contain_the_document_name_are_left_alone(self):
        got = rebind_document({"name": "BracketSketch", "label": "my Bracket", "n": 3}, "Bracket", "r")
        self.assertEqual(got, {"name": "BracketSketch", "label": "my Bracket", "n": 3})


class StandingIn(unittest.TestCase):
    """BUG-2804, BUG-2970: while a worker task runs, the replica answers with the master's name, label and file."""

    def test_the_replica_names_the_master_only_while_the_task_runs(self):
        from foamcad.replica.header import document_file, document_label, document_name, standing_in
        replica = type("D", (), {"Name": "prime_p0_ab12", "Label": "prime-p0-ab12",
                                 "FileName": "C:/Temp/foamcad-replica-x/prime-p0-ab12.FCStd"})()
        with standing_in(replica, "Bracket", "My bracket", "D:/models/Bracket.foamcad"):
            self.assertEqual((document_name(replica), document_label(replica), document_file(replica)),
                             ("Bracket", "My bracket", "D:/models/Bracket.foamcad"))
        self.assertEqual((document_name(replica), document_label(replica)), ("prime_p0_ab12", "prime-p0-ab12"))

    def test_an_unsaved_master_has_no_file_and_an_old_master_changes_nothing(self):
        from foamcad.replica.header import document_file, document_name, standing_in
        replica = type("D", (), {"Name": "snap_w0_0", "Label": "snap", "FileName": "C:/Temp/snap.FCStd"})()
        with standing_in(replica, "Unnamed", "Unnamed", ""):
            self.assertEqual(document_file(replica), "")
        with standing_in(replica, ""):
            self.assertEqual((document_name(replica), document_file(replica)), ("snap_w0_0", "C:/Temp/snap.FCStd"))


if __name__ == "__main__":
    unittest.main()

class _Obj:
    def __init__(self, name, type_id="Part::Feature", **props):
        self.Name, self.TypeId, self.Visibility = name, type_id, True
        self.PropertiesList = list(props)
        self.__dict__.update(props)


class HideBooleanOperands(unittest.TestCase):
    """BUG-2247: a headless replica hides a new boolean's operands as the GUI view provider does."""

    def test_new_cut_hides_base_and_tool_only(self):
        base, tool, old = _Obj("Base"), _Obj("Tool"), _Obj("Old")
        cut = _Obj("Cut", "Part::Cut", Base=base, Tool=tool)
        doc = type("D", (), {"Objects": [base, tool, old, cut]})()
        got = hide_boolean_operands(doc, {"Base", "Tool", "Old"})
        self.assertEqual((got, base.Visibility, tool.Visibility, old.Visibility, cut.Visibility),
                         (["Base", "Tool"], False, False, True, True))

    def test_multifuse_shapes_and_untouched_booleans(self):
        a, b = _Obj("A"), _Obj("B")
        fuse = _Obj("Fuse", "Part::MultiFuse", Shapes=[a, b])
        doc = type("D", (), {"Objects": [a, b, fuse]})()
        self.assertEqual(hide_boolean_operands(doc, {"A", "B", "Fuse"}), [])   # not created by this task
        self.assertEqual(hide_boolean_operands(doc, {"A", "B"}), ["A", "B"])


    def test_a_new_draft_hatch_leaves_its_base_shown(self):
        base = _Obj("Rectangle", "Part::Part2DObjectPython")
        hatch = _Obj("Hatch", "Part::FeaturePython", Base=base)
        hatch.Proxy = type("P", (), {"Type": "Hatch"})()
        doc = type("D", (), {"Objects": [base, hatch]})()
        self.assertEqual((hide_boolean_operands(doc, {"Rectangle"}), base.Visibility), ([], True))

    def test_a_new_section_curve_leaves_its_bodies_shown(self):
        """W7-X32 (BUG-123): CAD.CURVE.INTERSECT of two whole bodies is a stock Part::Section, which consumes
        nothing; the worker hid Base and Tool as for a Cut, and the GUI showed both bodies hidden."""
        a, b = _Obj("BodyA"), _Obj("BodyB")
        section = _Obj("Cut", "Part::Section", Base=a, Tool=b)
        doc = type("D", (), {"Objects": [a, b, section]})()
        self.assertEqual((hide_boolean_operands(doc, {"BodyA", "BodyB"}), a.Visibility, b.Visibility), ([], True, True))


class HideNewOrigins(unittest.TestCase):
    def test_only_origins_this_task_made_are_hidden(self):
        old, new, axis = _Obj("Origin", "App::Origin"), _Obj("Origin001", "App::Origin"), _Obj("X_Axis", "App::Line")
        doc = type("D", (), {"Objects": [old, new, axis]})()
        self.assertEqual(hide_new_origins(doc, {"Origin"}), ["Origin001"])
        self.assertEqual((old.Visibility, new.Visibility, axis.Visibility), (True, False, True))
