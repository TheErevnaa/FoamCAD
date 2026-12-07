# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-41: the ordered pick lists of the armed surface tools (`Gui.pick_list`)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import pick_list as pl  # noqa: E402

LOFT = (pl.Slot("sections", "Sections", ("Body", "Edge"), whole=True),
        pl.Slot("guides", "Guides", ("Edge", "Body")),
        pl.Slot("start_face", "Start face", ("Face",), limit=1),
        pl.Slot("end_face", "End face", ("Face",), limit=1))
BLEND = (pl.Slot("first", "First edge", ("Edge",), limit=1, attrs=(("support", "auto"),)),
         pl.Slot("second", "Second edge", ("Edge",), limit=1, attrs=(("support", "auto"),)))


class KindTest(unittest.TestCase):
    def test_kind_of(self):
        self.assertEqual([pl.kind_of(r) for r in ("Obj", "Obj.Edge3", "Obj.Face1", "Obj.Vertex2")],
                         ["Body", "Edge", "Face", "Vertex"])


class AddTest(unittest.TestCase):
    def test_whole_object_list_stores_the_object_once(self):
        model = pl.PickList(LOFT)
        self.assertEqual(model.add("Sketch.Edge3"), "sections")
        self.assertIsNone(model.add("Sketch.Edge1"))  # the same sketch again
        self.assertEqual(model.add("Sketch001"), "sections")
        self.assertEqual(model.refs("sections"), ["Sketch", "Sketch001"])

    def test_a_kind_the_active_list_refuses_goes_to_the_next_that_takes_it(self):
        model = pl.PickList(LOFT)
        model.seed(["A", "B", "W.Face3", "W.Face5"])
        self.assertEqual(model.refs("start_face"), ["W.Face3"])
        self.assertEqual(model.refs("end_face"), ["W.Face5"])
        self.assertEqual(model.active, "sections")
        self.assertIsNone(model.add("W.Face6"))
        self.assertIn("full", model.rejected("W.Face6"))

    def test_a_list_that_fills_hands_on_the_active_role(self):
        model = pl.PickList(BLEND)
        model.seed(["A.Edge1", "B.Edge3"])
        self.assertEqual((model.refs("first"), model.refs("second")), (["A.Edge1"], ["B.Edge3"]))
        self.assertEqual(model.rows["first"][0], {"ref": "A.Edge1", "support": "auto"})
        self.assertIn("already listed", model.rejected("A.Edge1"))
        self.assertIn("does not go on any list", model.rejected("A.Vertex1"))

    def test_the_active_list_wins(self):
        model = pl.PickList(LOFT)
        model.active = "guides"
        self.assertEqual(model.add("G.Edge1"), "guides")
        self.assertEqual(model.add_to("sections", "S"), "sections")
        self.assertIsNone(model.add_to("start_face", "S.Edge1"))


class EditTest(unittest.TestCase):
    def setUp(self):
        self.model = pl.PickList(LOFT)
        self.model.seed(["A", "B", "C"])

    def test_move_reorder_remove(self):
        self.assertEqual(self.model.move("sections", 0, 1), 1)
        self.assertEqual(self.model.refs("sections"), ["B", "A", "C"])
        self.assertEqual(self.model.move("sections", 2, 1), 2)  # clamped at the end
        self.model.reorder("sections", ["C", "A", "B"])
        self.assertEqual(self.model.refs("sections"), ["C", "A", "B"])
        with self.assertRaises(ValueError):
            self.model.reorder("sections", ["C", "A"])
        self.model.remove("sections", 0)
        self.assertEqual(self.model.refs("sections"), ["A", "B"])

    def test_discard_finds_the_row_of_a_whole_object(self):
        self.assertTrue(self.model.discard("B.Edge2"))
        self.assertEqual(self.model.refs("sections"), ["A", "C"])
        self.model.add_to("guides", "G.Edge1")
        self.assertFalse(self.model.discard("G"))  # guides keep edges, not objects
        self.assertTrue(self.model.discard("G.Edge1"))

    def test_row_options(self):
        model = pl.PickList(BLEND)
        model.add("A.Edge1")
        model.set("first", 0, "support", "A.Face2")
        self.assertEqual(model.rows["first"][0]["support"], "A.Face2")
        with self.assertRaises(KeyError):
            model.set("first", 0, "ref", "B.Edge1")
        with self.assertRaises(KeyError):
            model.set("first", 0, "tension", "1")

    def test_clear_and_prompt(self):
        self.model.active = "guides"
        self.assertIn("edge or body for Guides (0)", self.model.prompt())
        self.model.clear()
        self.assertEqual(self.model.all_refs(), [])
        self.assertEqual(self.model.active, "sections")
        self.assertIn("Enter to apply, Esc to cancel", self.model.prompt())

    def test_a_pick_list_needs_a_slot(self):
        with self.assertRaises(ValueError):
            pl.PickList(())


class WaitingTest(unittest.TestCase):
    def test_waiting_reads_as_a_non_planned_result(self):
        waiting = pl.Waiting("pick the path")
        self.assertEqual((waiting.status, waiting.artifacts, waiting.message),
                         ("WAITING", (), "pick the path"))


if __name__ == "__main__":
    unittest.main()
