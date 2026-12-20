# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4324 (step 12 R12-C2d): Offset Face with Keep tool open, after the second Enter the panel first read
"committed" above the commit's warnings, and only later "Offset Face applied (one undo step); the tool stays open...".

finish_apply set the status to the bare report (`_result_text`: "committed" when the facade's message is empty, then
the warnings); the "applied" line came only when the tool reopened on its result, a turn or a sliced re-find later.
A form that stays open now says the kept-open text from the moment its commit is in.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.result_text import commit_status, kept_open_text, stays_open_after_commit  # noqa: E402

_HOST = Path(__file__).resolve().parents[1] / "Gui" / "options_host.py"
_REPORT = "committed\nOffset face: VentSmall's tolerances were repaired"


class KeptOpenStatusTests(unittest.TestCase):
    def test_a_form_that_stays_open_never_shows_the_bare_word(self):
        text = commit_status("Offset Face", _REPORT, "DIRECT.OFFSET.FACE", True)
        self.assertEqual(text.split("\n")[0],
                         "Offset Face applied (one undo step); the tool stays open for the next one.")
        self.assertNotIn("committed", text.split("\n"))
        self.assertIn("tolerances were repaired", text)
        self.assertEqual(text, kept_open_text("Offset Face", _REPORT, "DIRECT.OFFSET.FACE"))  # = the reopened text

    def test_a_form_that_closes_keeps_the_report(self):
        self.assertEqual(commit_status("Offset Face", _REPORT, "", False), _REPORT)

    def test_refusals_and_no_change_are_kept(self):
        for report in ("Not applied: the face would vanish", "No change: the model is as it was"):
            self.assertEqual(commit_status("Offset Face", report, "", True), report)

    def test_a_file_write_names_its_files_and_folder(self):
        """D-B036-6: CFD Geometry wrote its set and the panel only said the model was unchanged."""
        import types  # noqa: PLC0415
        from Gui.result_text import written_line  # noqa: PLC0415
        manifest = types.SimpleNamespace(path="C:/out/cfd_geometry.json", payload={
            "regions": {"inlet": {"file": "inlet.stl"}, "walls": {"file": "walls.stl"}}, "combined": None})
        line = written_line([types.SimpleNamespace(kind="cfd_geometry", path="", payload={}), manifest])
        self.assertTrue(line.startswith("Wrote 3 file(s) in C:/out"), line)
        self.assertEqual(written_line([types.SimpleNamespace(kind="x", path="", payload={})]), "")
        one = written_line([types.SimpleNamespace(kind="export", path="C:/out/out.step", payload={})])
        self.assertTrue(one.startswith("Wrote out.step in C:/out"), one)  # D-B025-4 / D-B026-6
        # no "applied (one undo step)"; D-B075-2 (lane d): a written file's line says the tool stays open
        self.assertEqual(commit_status("CFD Geometry", line, "", True), line + "\nThe tool stays open for the next one.")

    def test_which_commits_stay_open(self):
        self.assertTrue(stays_open_after_commit(None, None, True))  # Keep tool open
        self.assertTrue(stays_open_after_commit(None, {"length": 1}, False))  # a loop tool
        self.assertTrue(stays_open_after_commit("pointer", None, False))  # an empty click re-targets
        self.assertTrue(stays_open_after_commit(("Doc", "Box", ("Face1",)), None, False))  # the next pick
        self.assertFalse(stays_open_after_commit(None, None, False))  # closes
        self.assertFalse(stays_open_after_commit("switch", None, True))  # another tool takes over

    def test_finish_apply_shows_it_at_once(self):
        source = _HOST.read_text(encoding="utf-8").replace("\r\n", "\n")
        start = source.index("    def finish_apply(")
        body = source[start:source.index("            pending.commit()", start)]
        self.assertIn("status.setText(commit_status(", body)
        self.assertIn("stays_open_after_commit(after, loop[0], repeat.isChecked())", body)

    def test_a_tool_closed_by_the_user_starts_clean(self):
        """PLAN-032 (surface_tab_gui_check): Polyline closed and opened again within the carry time showed
        "Polyline applied (one undo step)" over its own preview. Cancel, Close and Esc drop the report."""
        source = _HOST.read_text(encoding="utf-8").replace("\r\n", "\n")
        start = source.index("    def closed_by_user(")
        self.assertIn("_COMMIT_CARRY[0] = None\n        _STAYS_OPEN[0] = False", source[start:start + 500])  # OD-1
        self.assertIn("\n        close_options()", source[start:start + 500])
        self.assertIn("close_button.clicked.connect(closed_by_user)", source)
        self.assertIn("dock._foamcad_close = closed_by_user", source)
        escape = source[source.index("    def escape():"):]
        self.assertIn("closed_by_user()", escape[:escape.index('return "tool"')])


if __name__ == "__main__":
    unittest.main()
