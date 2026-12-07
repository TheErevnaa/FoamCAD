# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3742 (owner D34): Measure's Select behind. With Measure open, Alt+click steps through the faces under the
pointer, front to back (the stock pick-all ray, ``getObjectsInfo``), keeps the user's other picks, highlights the
face on top and says "Face n of m (Alt+click for the next)". Stubbed FoamApp/FoamGui; the live replay is the lead's.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import gestures  # noqa: E402
    from Gui import measure_live as ML  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

#: A wall seen face on: outer front, inner front, inner back, outer back (nearest first).
WALL = ["Box.Face1", "Box.Face2", "Box.Face3", "Box.Face4"]
GUI = Path(__file__).resolve().parents[1] / "Gui"


def walk(selected, clicks, candidates=WALL):
    """Apply `clicks` Alt+clicks as select_behind does; the selection after each one."""
    selected, last, seen = list(selected), None, []
    for _ in range(clicks):
        step = ML.behind_step(candidates, selected, last)
        if step["remove"]:
            selected.remove(step["remove"])
        if step["key"] not in selected:
            selected.append(step["key"])
        last = (step["key"], step["added"], "")
        seen.append((list(selected), step["index"] + 1, step["count"]))
    return seen


class SelectBehindStepTests(unittest.TestCase):
    def test_wall_is_click_then_alt_click(self):
        # the front face is picked by a plain click; the first Alt+click adds the face behind it
        (after, n, m), = walk(["Box.Face1"], 1)
        self.assertEqual(after, ["Box.Face1", "Box.Face2"])
        self.assertEqual((n, m), (2, 4))

    def test_steps_front_to_back_and_wraps_keeping_the_users_pick(self):
        seen = walk(["Box.Face1"], 4)
        self.assertEqual([s[0] for s in seen], [["Box.Face1", "Box.Face2"], ["Box.Face1", "Box.Face3"],
                                                ["Box.Face1", "Box.Face4"], ["Box.Face1"]])
        self.assertEqual([s[1] for s in seen], [2, 3, 4, 1])
        # and on round again: the user's pick was never removed
        self.assertEqual(walk(["Box.Face1"], 5)[-1][0], ["Box.Face1", "Box.Face2"])

    def test_nothing_selected_cycles_one_face(self):
        self.assertEqual([s[0] for s in walk([], 3)], [["Box.Face1"], ["Box.Face2"], ["Box.Face3"]])

    def test_a_pick_elsewhere_is_kept(self):
        self.assertEqual([s[0] for s in walk(["Plate.Face6"], 2)],
                         [["Plate.Face6", "Box.Face1"], ["Plate.Face6", "Box.Face2"]])

    def test_no_face_under_pointer_leaves_the_click_alone(self):
        self.assertIsNone(ML.behind_step([], ["Box.Face1"], None))

    def test_duplicate_hits_count_once(self):
        # a ray crosses a cylinder face twice
        step = ML.behind_step(["Pipe.Face1", "Pipe.Face1", "Pipe.Face2"], [], None)
        self.assertEqual(step["count"], 2)

    def test_status_text(self):
        self.assertEqual(ML.behind_status(1, 4), "Face 2 of 4 (Alt+click for the next)")


class PickRowTests(unittest.TestCase):
    def test_plain_face_row(self):
        self.assertEqual(ML.face_ref({"Document": "D", "Object": "Box", "Component": "Face3"}), ("D", "Box", "Face3"))

    def test_edges_and_vertices_are_skipped(self):
        self.assertIsNone(ML.face_ref({"Document": "D", "Object": "Box", "Component": "Edge3"}))
        self.assertIsNone(ML.face_ref({"Document": "D", "Object": "Box"}))

    def test_row_inside_a_body_selects_through_the_top_object(self):
        row = {"Document": "D", "Object": "Pad", "Component": "Face3", "ParentObject": mock.Mock(Name="Body"),
               "SubName": "Pad.Face3"}
        self.assertEqual(ML.face_ref(row), ("D", "Body", "Pad.Face3"))

    def test_mapped_names_compare_with_the_selection(self):
        self.assertEqual(ML.ref_key("Body", "Pad.;g12;SKT.Face3"), "Body.Pad.Face3")
        self.assertEqual(ML.ref_key("Box", "Face1"), "Box.Face1")


class WiringTests(unittest.TestCase):
    def test_gestures_alt_press_asks_the_open_tool_first(self):
        self.assertEqual(gestures.ALT_PICK, [None])
        source = (GUI / "gestures.py").read_text(encoding="utf-8")
        press = source[source.index("        def _press(self, event):"):]
        alt = press[press.index("QtCore.Qt.AltModifier"):]
        self.assertLess(alt.index("ALT_PICK[0]"), alt.index("cycle_depth(view, at)"))
        # BUG-4134: the press's own point, read before the override runs, goes to both pickers
        self.assertLess(alt.index("_to_coin(view, self.canvas, x, y)"), alt.index("override(view, at)"))

    def test_measure_panel_owns_alt_click_while_open(self):
        source = (GUI / "measure_live.py").read_text(encoding="utf-8")
        panel = source[source.index("def panel(body"):]
        self.assertIn("gestures.ALT_PICK[0] = behind", panel)  # REV-G: the panel's own handler
        self.assertIn("return select_behind(view, at)", panel)
        closed = panel[panel.index("def closed("):]
        self.assertIn("gestures.ALT_PICK[0] = None", closed)
        self.assertIn("clear_behind(", closed)
        # the stock pick-all ray, the face drawn on top, the status line
        behind = source[source.index("def select_behind("):source.index("class _Observer")]
        self.assertIn("getObjectsInfo(view.getCursorPos() if at is None else at)", behind)
        self.assertIn("_highlight_face(", behind)
        self.assertIn("statusBar().showMessage(text", behind)


if __name__ == "__main__":
    unittest.main()
