# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3163: a burst of native selection adds resolves the picked object and its hidden faces once, not per add.

A 2172-face box selection notifies every observer once per face. The hidden-face filter (Gui/face_hide.py) and the
status bar's filter observer looked the picked object up through ``Document.getObject`` at every add: native samples
of the GUI thread put a quarter of the adds' time in that lookup. ``Gui.coalesce.BurstCache`` keeps the value for the
rest of the burst and forgets it on the next event-loop turn. The live side is Test/bug2611_native_adds_gui_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.coalesce import BurstCache  # noqa: E402


class BurstCacheTests(unittest.TestCase):
    def setUp(self):
        self.queue = []
        self.cache = BurstCache(self.queue.append)
        self.computed = []

    def compute(self, value):
        def run():
            self.computed.append(value)
            return value
        return run

    def test_a_key_is_computed_once_per_burst(self):
        for _ in range(2172):
            self.assertEqual(self.cache.get(("Doc", "Body"), self.compute("body")), "body")
        self.assertEqual(self.computed, ["body"])
        self.assertEqual(len(self.queue), 1)  # one forget scheduled for the whole burst

    def test_the_next_burst_reads_again(self):
        self.cache.get("k", self.compute(1))
        self.queue.pop()()
        self.cache.get("k", self.compute(2))
        self.assertEqual(self.computed, [1, 2])
        self.assertEqual(len(self.queue), 1)

    def test_falsy_values_are_kept(self):
        for _ in range(3):
            self.assertIsNone(self.cache.get("gone", self.compute(None)))
        self.assertEqual(self.computed, [None])


class HiddenFaceFilterTests(unittest.TestCase):
    def setUp(self):
        self.lookups = []
        self.removed = []
        target = types.SimpleNamespace(FoamCADHiddenFaces=[3])
        document = types.SimpleNamespace(getObject=lambda name: self.lookups.append(name) or target)
        self.saved = {k: sys.modules.get(k) for k in ("FoamApp", "FoamGui")}
        sys.modules["FoamApp"] = types.SimpleNamespace(getDocument=lambda name: document)
        sys.modules["FoamGui"] = types.SimpleNamespace(Selection=types.SimpleNamespace(
            removeSelection=lambda doc, obj, sub: self.removed.append(sub)))
        from Gui import face_hide
        self.queue = []
        self.filter = face_hide._HiddenFaceFilter(self.queue.append)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def test_a_burst_looks_the_object_up_once_and_still_drops_the_hidden_face(self):
        for n in range(1, 2173):
            self.filter.addSelection("Doc", "Body", "Face%d" % n)
        self.assertEqual(self.lookups, ["Body"])
        self.assertEqual(self.removed, ["Face3"])

    def test_faces_hidden_after_a_burst_are_seen_by_the_next(self):
        self.filter.addSelection("Doc", "Body", "Face1")
        self.queue.pop()()
        self.filter.addSelection("Doc", "Body", "Face3")
        self.assertEqual(self.lookups, ["Body", "Body"])
        self.assertEqual(self.removed, ["Face3"])


TREE = Path(__file__).resolve().parents[3] / "Gui" / "Tree.cpp"


@unittest.skipUnless(TREE.is_file(), "the core sources are not beside this tree (build copy)")
class TreeSelectTimerTests(unittest.TestCase):
    def test_a_pending_select_timer_is_not_restarted_per_add(self):
        text = TREE.read_text(encoding="utf-8")
        start = text.index("void TreeWidget::onSelectionChanged(const SelectionChanges& msg)")
        case = text[text.index("case SelectionChanges::ClrSelection", start):]
        case = case[:case.index("selectTimer->start(timeout);")]
        self.assertRegex(case, r"if \(selectTimer->isActive\(\)\) \{\s*break;\s*\}")


if __name__ == "__main__":
    unittest.main()
