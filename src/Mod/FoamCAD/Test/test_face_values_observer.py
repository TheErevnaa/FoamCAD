# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-3: the observer that moves face colours and hidden faces does nothing while an undo, a redo, a file
being read or a change set puts the shape and the numbers back together. Plain CPython, fake objects."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import face_values  # noqa: E402

FLAGS = ("Transacting", "Restoring", "ApplyingChangeSet")


class _Shape:
    def __init__(self, null=False):
        self.null = null

    def isNull(self):  # noqa: N802 - the kernel's name
        return self.null


class _Doc:
    Name, Recomputing = "Doc", False
    Transacting = Restoring = ApplyingChangeSet = False


class _Obj:
    def __init__(self):
        self.Document, self.Name, self.Shape, self.values = _Doc(), "Box", _Shape(), True


class FaceValuesObserver(unittest.TestCase):
    def setUp(self):
        self.followed = []
        for name, double in (("follow", lambda obj, old: self.followed.append(old)),
                             ("has_values", lambda obj: obj.values)):
            patch = mock.patch.object(face_values, name, double)
            patch.start()
            self.addCleanup(patch.stop)
        self.observer, self.obj = face_values.FaceValuesObserver(), _Obj()

    def _change(self, shape=None):
        self.observer.slotBeforeChangeObject(self.obj, "Shape")
        self.obj.Shape = shape or _Shape()
        self.observer.slotChangedObject(self.obj, "Shape")

    def test_an_edit_is_followed_once(self):
        old = self.obj.Shape
        self._change()
        self.observer.slotRecomputedObject(self.obj)
        self.assertEqual(self.followed, [old])

    def test_nothing_is_followed_while_a_change_set_is_applied(self):
        for flag in FLAGS:
            with self.subTest(flag):
                setattr(self.obj.Document, flag, True)
                self._change()
                self.observer.slotRecomputedObject(self.obj)
                setattr(self.obj.Document, flag, False)
                self.observer.slotRecomputedObject(self.obj)
                self.assertEqual(self.followed, [])

    def test_a_failed_step_before_it_leaves_nothing_to_follow(self):
        for flag in FLAGS:
            with self.subTest(flag):
                self.obj.Shape, self.obj.values = _Shape(), True
                self._change(_Shape(null=True))  # the step failed: its shape is kept for the next good one
                setattr(self.obj.Document, flag, True)
                self.obj.values = False  # the values come back first
                self._change()
                setattr(self.obj.Document, flag, False)
                self.observer.slotRecomputedObject(self.obj)
                self.assertEqual(self.followed, [])


if __name__ == "__main__":
    unittest.main()
