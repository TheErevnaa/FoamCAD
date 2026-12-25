# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-14: a display of values goes off with the first change of its bodies, and is repeated only when small."""

import types
import unittest
from unittest import mock

from Gui import follow_model as fm


class _Shape:
    def __init__(self, faces=6):
        self.faces = faces

    def isNull(self):
        return False

    def isPartner(self, other):
        return self is other

    def countElement(self, _kind):
        return self.faces


class _Body:
    def __init__(self, document, name):
        self.Document, self.Name, self.Shape, self.place = document, name, _Shape(), 0.0

    def getGlobalPlacement(self):
        return types.SimpleNamespace(toMatrix=lambda: types.SimpleNamespace(A=(self.place,)))


class FollowModelTests(unittest.TestCase):
    def setUp(self):
        self.doc = types.SimpleNamespace(Name="D", bodies={})
        self.doc.getObject = self.doc.bodies.get
        self.a = self.doc.bodies["A"] = _Body(self.doc, "A")
        self.b = self.doc.bodies["B"] = _Body(self.doc, "B")
        self.observers, self.timers, self.log = [], [], []
        app = types.SimpleNamespace(
            listDocuments=lambda: {"D": self.doc}, ActiveDocument=self.doc, Console=mock.Mock(),
            addDocumentObserver=self.observers.append, removeDocumentObserver=self.observers.remove)
        self.app = app
        for patch in (mock.patch.object(fm, "_app", lambda: app),
                      mock.patch.object(fm, "_later", lambda _ms, call: self.timers.append(call)),
                      mock.patch.object(fm.face_hide, "mesh_stale", lambda _view: False),
                      mock.patch.object(fm, "out_of_date", lambda title: self.log.append("old " + title))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: [fm.unwatch(key) for key in list(fm._WATCHES)])

    def turn(self):
        calls, self.timers[:] = list(self.timers), []
        for call in calls:
            call()

    def change(self, body, prop="Shape"):
        self.observers[0].slotChangedObject(body, prop)

    def follow(self, again=True, **more):
        fm.follow("k", "Map", "D", ("A",), lambda: self.log.append("clear"),
                  (lambda wanted: self.log.append(wanted)) if again else None, **more)

    def test_observer_only_while_something_is_watched(self):
        self.assertEqual(self.observers, [])
        self.follow()
        self.assertEqual(len(self.observers), 1)
        fm.unwatch("k")
        self.assertEqual(self.observers, [])

    def test_signals_without_a_change_and_other_bodies_do_nothing(self):
        self.follow()
        self.change(self.a)
        self.b.Shape = _Shape()
        self.change(self.b)
        self.turn()
        self.assertEqual(self.log, [])

    def test_small_model_is_analysed_again_and_a_late_answer_is_dropped(self):
        self.follow()
        self.a.Shape = _Shape()
        self.change(self.a)
        self.turn()
        self.assertEqual(self.log, ["clear"])
        self.turn()
        wanted = self.log[1]
        self.assertTrue(wanted())
        self.a.Shape = _Shape()  # changed again while the analysis runs
        self.change(self.a)
        self.turn()
        self.assertFalse(wanted())

    def test_large_model_other_document_and_no_repeat_say_out_of_date(self):
        for prepare in (lambda: setattr(self.a.Shape, "faces", fm.FACE_LIMIT + 1),
                        lambda: setattr(self.app, "ActiveDocument", None)):
            self.log.clear()
            self.follow()
            self.a.Shape = _Shape()
            prepare()
            self.change(self.a)
            self.turn()
            self.turn()
            self.assertEqual(self.log, ["clear", "old Map"])
            self.app.ActiveDocument = self.doc
        self.log.clear()
        self.follow(again=False)
        del self.doc.bodies["A"]
        self.observers[0].slotDeletedObject(self.a)
        self.turn()
        self.assertEqual(self.log, ["clear", "old Map"])
        self.assertEqual(self.observers, [])

    def test_place_counts_only_when_asked(self):
        for place in (False, True):
            self.log.clear()
            self.follow(place=place)
            self.a.place += 5.0
            self.change(self.a, "Placement")
            self.turn()
            self.assertEqual(self.log, ["clear"] if place else [])
            self.turn()

    def test_a_change_before_the_answer_was_shown_counts(self):
        read = fm.state("D", ("A",))
        self.a.Shape = _Shape()
        self.follow(since=read)
        self.turn()
        self.assertEqual(self.log[:1], ["clear"])


if __name__ == "__main__":
    unittest.main()
