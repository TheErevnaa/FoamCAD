# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 F-B074-1: cosmetic marks keep their edges when TechDraw gives them new tags.

TechDraw does not save a cosmetic edge's tag, so a saved and reopened sheet (or one moved from the worker to the GUI
process) has new tags. ``refresh_marks`` used to forget such a mark as deleted and recompute the view; inside an SVG
export that recompute crashed TechDraw's redraw of a hatched face. Now the mark finds its edges again by their end
points, and writing the record never recomputes the view.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app

with _STUBS:
    from foamcad.drawing import notes  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

V = SimpleNamespace


def _edge(tag, start, end):
    return V(Tag=tag, Start=V(x=start[0], y=start[1], z=0.0), End=V(x=end[0], y=end[1], z=0.0))


class _View:
    Name = "Drawing_Top"

    def __init__(self, edges, marks):
        self.CosmeticEdges = edges
        self.PropertiesList = ["FcMarks"]
        self.FcMarks = notes.json.dumps(marks)
        self.recomputes = 0
        self.status = None

    def recompute(self):
        self.recomputes += 1

    def setPropertyStatus(self, name, status):
        self.status = (name, status)


def _mark(tags, sigs):
    geo = [["line", [0.0, 0.0, 10.0], [1.0, 0.0, 10.0]]]
    return {"id": "m1", "kind": "centre_mark", "refs": [], "ext": 3.0, "tags": tags, "sigs": sigs, "geo": geo,
            "status": "ok", "reason": ""}


class RefreshMarks(unittest.TestCase):
    def setUp(self):
        self._geometry = notes.mark_geometry
        notes.mark_geometry = lambda *a: [["line", [0.0, 0.0, 10.0], [1.0, 0.0, 10.0]]]

    def tearDown(self):
        notes.mark_geometry = self._geometry

    def test_retagged_edges_are_adopted_without_a_recompute(self):
        view = _View([_edge("new-a", (-21.0, 0.0), (-3.0, 0.0)), _edge("new-b", (-12.0, -9.0), (-12.0, 9.0))],
                     [_mark(["old-a", "old-b"], [[-21.0, 0.0, 0.0, -3.0, 0.0, 0.0], [-12.0, -9.0, 0.0, -12.0, 9.0, 0.0]])])
        rows = notes.refresh_marks(None, view)
        self.assertEqual([r["status"] for r in rows], ["ok"])
        self.assertEqual(notes.json.loads(view.FcMarks)[0]["tags"], ["new-a", "new-b"])
        self.assertEqual(view.recomputes, 0)
        self.assertEqual(view.status, ("FcMarks", ["Output", "NoRecompute"]))

    def test_end_points_rounded_by_the_file_still_match(self):
        view = _View([_edge("new-a", (-21.0000004, 0.0), (-3.0, 0.0))],
                     [_mark(["old-a"], [[-21.0, 0.0, 0.0, -3.0, 0.0, 0.0]])])
        self.assertEqual(notes.refresh_marks(None, view)[0]["status"], "ok")

    def test_deleted_edges_still_forget_the_mark(self):
        view = _View([_edge("other", (50.0, 0.0), (60.0, 0.0))],
                     [_mark(["old-a"], [[-21.0, 0.0, 0.0, -3.0, 0.0, 0.0]])])
        rows = notes.refresh_marks(None, view)
        self.assertEqual([r["status"] for r in rows], ["removed"])
        self.assertEqual(notes.json.loads(view.FcMarks), [])
        self.assertEqual(view.recomputes, 0)

    def test_a_mark_made_before_the_fix_has_no_end_points_and_is_forgotten(self):
        view = _View([_edge("new-a", (-21.0, 0.0), (-3.0, 0.0))], [_mark(["old-a"], None)])
        self.assertEqual(notes.refresh_marks(None, view)[0]["status"], "removed")

    def test_an_edge_kept_by_another_mark_is_not_taken(self):
        kept = _mark(["keep"], [[-21.0, 0.0, 0.0, -3.0, 0.0, 0.0]])
        kept["id"] = "m0"
        view = _View([_edge("keep", (-21.0, 0.0), (-3.0, 0.0))], [kept, _mark(["old-a"], [[-21.0, 0.0, 0.0, -3.0, 0.0, 0.0]])])
        rows = notes.refresh_marks(None, view)
        self.assertEqual(sorted(r["status"] for r in rows), ["ok", "removed"])


if __name__ == "__main__":
    unittest.main()
