# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 NS3, BUG-3839: an assembly link to a bare solid follows the Body a Hole wraps it in.

A Hole on a part whose last object is a bare feature ("Cut") adopts it as the BaseFeature of a new Body. The
assembly link in another file still pointed at "Cut", so the hinge kept its old shape with no message
(w4-assembly-b D4). `body_for` now records the Body as the result standing for the adopted solid, which is what
`linked_edit.current_body` follows when the assembly solves (D17) (plain CPython; fails on 9c2efcde80).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import linked_edit, partdesign  # noqa: E402


class _Obj(types.SimpleNamespace):
    def addProperty(self, _type, name, *_args):  # noqa: N802 - FreeCAD's name
        self.PropertiesList.append(name)
        setattr(self, name, [])

    def setEditorMode(self, *_args):  # noqa: N802 - FreeCAD's name
        pass

    def getParentGeoFeatureGroup(self):  # noqa: N802 - FreeCAD's name
        return None


class AdoptedBodyLink(unittest.TestCase):
    def test_link_to_the_adopted_solid_follows_the_new_body(self):
        doc = types.SimpleNamespace(Objects=[], recompute=mock.Mock())
        doc.getObject = lambda name: next((o for o in doc.Objects if o.Name == name), None)
        cut = _Obj(Name="Cut", Label="Cut", TypeId="Part::Cut", PropertiesList=[], Placement="P", Visibility=True,
                   Document=doc)
        doc.Objects.append(cut)

        def add(_type, name):
            body = _Obj(Name=name, Label=name, TypeId=_type, PropertiesList=[], BaseFeature=None, Document=doc)
            doc.Objects.append(body)
            return body

        doc.addObject = add
        ctx = types.SimpleNamespace(document=doc, modified=[],
                                    command=types.SimpleNamespace(command_id="CAD.HOLE", params={}))
        with mock.patch.object(partdesign, "_doc", return_value=doc), \
                mock.patch.object(partdesign, "_body_of", return_value=None):
            body = partdesign.body_for(ctx, profile=None, base=cut)
        self.assertIs(body.BaseFeature, cut)
        self.assertIs(linked_edit.current_body(cut), body)


if __name__ == "__main__":
    unittest.main()
