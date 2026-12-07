# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1301: after a mesh swap the hidden faces are mirrored into the new nodes BEFORE face focus snapshots them."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from Gui import face_hide  # noqa: E402


class _Doc:
    Name = "D"


class _Obj:
    Name = "Box"
    Document = _Doc()


class _Vobj:
    Object = _Obj()


class _View:
    def __init__(self, log):
        self.log = log

    def apply(self, obj):
        self.log.append("apply")
        return True

    def schedule(self, obj):
        self.log.append("schedule")

    def defer(self, fn):
        fn()


class _Observer:
    def __init__(self, log):
        self.view = _View(log)

    def _has_state(self, obj):
        return True


class MeshRebuildOrder(unittest.TestCase):
    def test_hidden_faces_applied_before_focus_is_told(self):
        log = []
        saved = dict(face_hide._MESH_LISTENERS)
        face_hide._MESH_LISTENERS.clear()
        face_hide._MESH_LISTENERS["t"] = lambda doc, obj: log.append("focus")
        try:
            face_hide._GuiObserver(_Observer(log)).slotChangedObject(_Vobj(), "MeshGeneration")
        finally:
            face_hide._MESH_LISTENERS.clear()
            face_hide._MESH_LISTENERS.update(saved)
        self.assertEqual(log, ["apply", "schedule", "focus"])

    def test_other_properties_do_not_apply_inline(self):
        log = []
        face_hide._GuiObserver(_Observer(log)).slotChangedObject(_Vobj(), "ShapeAppearance")
        self.assertEqual(log, ["schedule"])


if __name__ == "__main__":
    unittest.main()
