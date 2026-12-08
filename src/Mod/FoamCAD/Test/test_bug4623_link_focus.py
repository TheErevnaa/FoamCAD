# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4623: Focus on a document with App::Link occurrences corrupted the heap and crashed FoamCAD.

The face set of an occurrence is the source's own node, shared with every occurrence and reached from two display
modes inside one flat group; swapping it for a private copy replaced the same child twice there. Focus now never
edits a link's nodes: an occurrence is refused with a status message, and Ghost others leaves occurrences as drawn.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui import face_focus as ff  # noqa: E402


class LinkBackend:
    """Two parts, "Box" and the occurrence "Occ1"; records every look change."""

    def __init__(self):
        self.looks = {"Box": ["a", "b", "c"], "Occ1": ["x", "y", "z"]}
        self.applied = []

    def supports(self, mode):
        return True, ""

    def visible_parts(self, doc):
        return list(self.looks)

    def signature(self, doc, name):
        return (len(self.looks[name]),)

    def snapshot(self, doc, name):
        return list(self.looks[name])

    def apply(self, doc, name, mode, focus, snap):
        self.applied.append(name)
        self.looks[name] = [s if (i + 1) in focus else "ghost" for i, s in enumerate(snap)]

    def restore(self, doc, name, snap, topology_changed=False):
        self.looks[name] = list(snap)

    def refusal(self, doc, name):
        return ff.occurrence_refusal(name, "App::Link" if name == "Occ1" else "Part::Feature", "Src")


class TestOccurrenceRefusal(unittest.TestCase):
    def test_link_and_link_element_are_refused_with_the_source_named(self):
        for type_id in ("App::Link", "App::LinkElement"):
            text = ff.occurrence_refusal("Occ1", type_id, "Src")
            self.assertIn("Occ1 is an occurrence of Src", text)
            self.assertIn("Focus on the source", text)

    def test_plain_parts_are_not_refused(self):
        for type_id in ("Part::Feature", "PartDesign::Body", "Part::Box", ""):
            self.assertEqual(ff.occurrence_refusal("Box", type_id, "Src"), "")


class TestFocusStateRefuses(unittest.TestCase):
    def setUp(self):
        self.backend = LinkBackend()
        self.notes = []
        self.state = ff.FocusState(self.backend, self.notes.append)

    def test_start_on_an_occurrence_changes_nothing(self):
        ok, text = self.state.start("D", [("Box", 1), ("Occ1", 2)])
        self.assertFalse(ok)
        self.assertIn("occurrence", text)
        self.assertFalse(self.state.active())
        self.assertEqual(self.backend.applied, [])
        self.assertEqual(self.backend.looks, {"Box": ["a", "b", "c"], "Occ1": ["x", "y", "z"]})

    def test_start_on_a_plain_part_still_works(self):
        ok, _text = self.state.start("D", [("Box", 1)], scope=ff.SCOPE_PART)
        self.assertTrue(ok)
        self.assertEqual(self.backend.looks["Box"], ["a", "ghost", "ghost"])
        self.assertTrue(self.state.exit_focus())
        self.assertEqual(self.backend.looks["Box"], ["a", "b", "c"])

    def test_adding_an_occurrence_face_is_refused_with_a_note(self):
        self.state.start("D", [("Box", 1)], scope=ff.SCOPE_PART)
        self.assertFalse(self.state.add("D", "Occ1", "Face1"))
        self.assertEqual(self.backend.looks["Occ1"], ["x", "y", "z"])
        self.assertTrue(any("occurrence" in n for n in self.notes))


class TestViewBackendNeverEditsLinkNodes(unittest.TestCase):
    def test_link_has_no_nodes_to_edit(self):
        backend = ff.ViewBackend()
        backend._object = lambda doc, name: type("Link", (), {"TypeId": "App::Link"})()
        self.assertEqual(backend._nodes("D", "Occ1", "SoBrepFaceSet"), [])

    def test_no_scene_node_swapping_left(self):
        source = Path(ff.__file__).read_text(encoding="utf-8")
        self.assertNotIn("replaceChild", source)
        self.assertNotIn("_unshare_restore", source)


if __name__ == "__main__":
    unittest.main()
