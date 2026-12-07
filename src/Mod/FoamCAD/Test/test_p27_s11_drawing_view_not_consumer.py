# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4241 (PLAN-027 audit-8 W4e): Show all left M7's hidden Body hidden.

Show all shows `top_level_objects`; M7's Body has its drawing's views and dimensions (TechDraw::DrawViewPart,
DrawViewSection, DrawViewDimension...) in its InList, and `_consumes` counted every link as a feature built on the
body, so the Body was an "operand" and never shown. A TechDraw object only reads a body; a page still holds its
own views. Plain stand-ins for the document objects.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade.dispatch import _consumes, top_level_objects  # noqa: E402


def _obj(name, type_id, users=()):
    obj = SimpleNamespace(Name=name, TypeId=type_id, InList=list(users))
    obj.isDerivedFrom = lambda t, _obj=obj: t == _obj.TypeId
    return obj


class DrawingViewIsNotAConsumer(unittest.TestCase):
    def test_body_drawn_on_a_page_stays_top_level(self):
        page = _obj("Page", "TechDraw::DrawPage")
        view = _obj("Front", "TechDraw::DrawViewPart", [page])
        dimension = _obj("Len50", "TechDraw::DrawViewDimension", [page])
        body = _obj("Body", "PartDesign::Body", [view, dimension])
        cut = _obj("Cut", "Part::Cut")
        tool = _obj("Tool", "Part::Box", [cut])
        self.assertFalse(_consumes(view, body))
        self.assertFalse(_consumes(dimension, body))
        self.assertTrue(_consumes(page, view))  # the page's own views stay under it
        self.assertTrue(_consumes(cut, tool))  # a Boolean still replaces its operand
        doc = SimpleNamespace(Objects=[body, page, view, dimension, cut, tool])
        self.assertEqual([o.Name for o in top_level_objects(doc)], ["Body", "Page", "Cut"])


if __name__ == "__main__":
    unittest.main()
