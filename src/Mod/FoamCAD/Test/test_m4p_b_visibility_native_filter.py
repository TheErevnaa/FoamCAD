# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 M4P-B: the ribbon's Show hidden / Invert visibility probes ask FoamCAD for the Part::Feature objects
instead of walking every object (plain CPython, FoamCAD faked).

At 10,000 App::Link occurrences the full walk cost about 120 ms per probe, several probes per ribbon pass, four
passes per selection change.  The answer must not change: same booleans as the unfiltered walk, and the occurrences
are never touched.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_visibility_invert as base  # noqa: E402  (installs the FoamCAD fakes)
setUpModule, tearDownModule = base._STUBS.install, base._STUBS.remove  # BUG-2453: base's fakes, while this runs

display = base.display


class _Link(base._Obj):
    touched = 0

    @property
    def InList(self):  # noqa: N802
        type(self).touched += 1
        return []

    @InList.setter
    def InList(self, value):  # noqa: N802
        pass


class _FilteringDoc(base._Doc):
    """A document that answers findObjects like FoamCAD does: by type, in document order."""

    def __init__(self, *objects):
        super().__init__(*objects)
        self.asked = []

    def findObjects(self, type_name):  # noqa: N802 - FoamCAD API
        self.asked.append(type_name)
        return [o for o in self.Objects if not str(getattr(o, "TypeId", "")).startswith("App::Link")]


class NativeFilter(unittest.TestCase):
    def doc(self, links, bodies, hidden_at=None):
        _Link.touched = 0
        objects = []
        for i in range(links):
            link = _Link("Occ%d" % i)
            link.TypeId = "App::Link"
            objects.append(link)
        objects += [base._Obj("B%d" % i, visible=(i != hidden_at)) for i in range(bodies)]
        return _FilteringDoc(*objects)

    def test_links_are_never_visited(self):
        doc = self.doc(2000, 3)
        self.assertTrue(display.has_visibility_group(doc))
        self.assertFalse(display.has_visibility_group(doc, hidden_only=True))
        self.assertEqual(_Link.touched, 0)
        self.assertEqual(doc.asked, ["Part::Feature", "Part::Feature"])

    def test_hidden_body_among_links_is_found(self):
        doc = self.doc(2000, 3, hidden_at=2)
        self.assertTrue(display.has_visibility_group(doc, hidden_only=True))

    def test_only_links_means_no_group(self):
        doc = self.doc(500, 0)
        self.assertFalse(display.has_visibility_group(doc))
        self.assertFalse(display.has_visibility_group(doc, hidden_only=True))

    def test_document_without_the_native_filter_still_works(self):
        doc = base._Doc(base._Obj("A"), base._Obj("B", visible=False))
        self.assertTrue(display.has_visibility_group(doc, hidden_only=True))


if __name__ == "__main__":
    unittest.main()
