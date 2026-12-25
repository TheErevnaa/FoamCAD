# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4050 (lane R): Python document observers never get slotFinishRestoreDocument, so the scene, grid and texture
observers never saw an opened file through it. They now use ``slotCreatedDocument`` and ``nodes.when_read``, which
waits while the document is being read and then calls its callback once. Plain CPython."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import nodes  # noqa: E402


class WhenReadTest(unittest.TestCase):
    def setUp(self):
        self.doc = types.SimpleNamespace(Name="A", Restoring=True)
        self.docs = {"A": self.doc}
        self.queue, self.calls = [], []

    def run_once(self):
        nodes.when_read("A", self.calls.append, later=lambda ms, fn: self.queue.append((ms, fn)),
                        documents=lambda: self.docs)

    def test_waits_while_the_file_is_read_then_calls_once(self):
        self.run_once()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.queue[0][0], nodes.RESTORE_RETRY_MS)
        self.queue.pop(0)[1]()  # still reading
        self.assertEqual(self.calls, [])
        self.doc.Restoring = False
        self.queue.pop(0)[1]()
        self.assertEqual(self.calls, [self.doc])
        self.assertEqual(self.queue, [])

    def test_a_new_document_is_handled_at_once(self):
        self.doc.Restoring = False
        self.run_once()
        self.assertEqual(self.calls, [self.doc])

    def test_a_closed_document_is_dropped(self):
        self.run_once()
        del self.docs["A"]
        self.queue.pop(0)[1]()
        self.assertEqual((self.calls, self.queue), ([], []))

    def test_the_wait_is_bounded(self):
        self.run_once()
        for _ in range(nodes.RESTORE_TRIES + 5):
            if not self.queue:
                break
            self.queue.pop(0)[1]()
        self.assertEqual((self.calls, self.queue), ([], []))

    def test_no_scene_observer_relies_on_the_restore_slot(self):
        root = Path(nodes.__file__).resolve().parent
        for name in ("__init__.py", "grid_view.py", "texture_view.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("def slotFinishRestoreDocument", text, name)
            self.assertIn("nodes.when_read(", text, name)
        text = (root.parent / "theme_lines.py").read_text(encoding="utf-8")  # BUG-4770
        self.assertNotIn("def slotFinishRestoreDocument", text)
        self.assertIn("nodes.when_read(", text)


if __name__ == "__main__":
    unittest.main()
