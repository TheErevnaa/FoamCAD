# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1482: closing a document drops face_hide's saved node state and pending runs."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui import face_hide  # noqa: E402


class _Doc:
    def __init__(self, name):
        self.Name = name


class FaceHideCloseTests(unittest.TestCase):
    def test_deleted_document_forgets_only_its_own_state(self):
        view = face_hide.FaceHideView(defer=lambda fn: None)
        view._saved = {("A", "Box", 1): "a", ("B", "Box", 1): "b"}
        view._pending = {("A", "Box"), ("B", "Cyl")}
        face_hide._Observer(view).slotDeletedDocument(_Doc("A"))
        self.assertEqual(view._saved, {("B", "Box", 1): "b"})
        self.assertEqual(view._pending, {("B", "Cyl")})

    def test_an_opened_document_is_swept_after_it_is_read(self):
        # BUG-4164: Python observers never get slotFinishRestoreDocument, so slotCreatedDocument queues the sweep;
        # FoamCAD's own hidden documents (previews) are left alone
        queued = []
        view = face_hide.FaceHideView(defer=queued.append)
        observer = face_hide._Observer(view)
        observer.slotCreatedDocument(_Doc("FoamCADPreview001"))
        self.assertEqual(queued, [])
        observer.slotCreatedDocument(_Doc("Opened"))
        self.assertEqual(len(queued), 1)


if __name__ == "__main__":
    unittest.main()
