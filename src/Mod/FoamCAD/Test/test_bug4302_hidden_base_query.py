# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4302: a read by the Name a Direct Edit left on its hidden base says so and names the visible result.

After a Direct Edit the result (`OffsetFace`) takes the body label "VentSmall"; the base keeps the Name `VentSmall`,
hidden, as "VentSmall original". QUERY.GEOMETRY_PROPERTIES and reference_resolve by that Name still read the base
(a tool that edits the base addresses it so), and now carry a `hidden_base` note naming the body the user sees.
Plain CPython; stand-in documents.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

_TEST = Path(__file__).resolve().parent
for _path in (str(_TEST), str(_TEST.parent)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.agent import references as R  # noqa: E402
from foamcad.facade import result_names as rn  # noqa: E402
from test_query import _FakeObject, _QueryCase  # noqa: E402


def _edit(document, base, result, label):
    """What `name_results` leaves after a Direct Edit replaced `base` with `result`."""
    for obj in (base, result):
        obj.Document = document
        obj.PropertiesList = getattr(obj, "PropertiesList", [])
        obj.Visibility = True
    base.PropertiesList.append(rn.BODY_LABEL)
    setattr(base, rn.BODY_LABEL, [label, result.Name])
    base.Visibility = False
    base.Label = f"{label} original"
    result.Label = label


class HiddenBaseNote(unittest.TestCase):
    def setUp(self):
        self.doc = type("Doc", (), {})()
        self.vent = _FakeObject("VentSmall")
        self.offset = _FakeObject("OffsetFace", out_list=[self.vent])
        self.doc.Objects = [self.vent, self.offset]
        self.doc.getObject = lambda name: next((o for o in self.doc.Objects if o.Name == name), None)
        _edit(self.doc, self.vent, self.offset, "VentSmall")

    def test_the_base_names_the_visible_result(self):
        note = rn.hidden_base(self.vent)
        self.assertEqual(note["name"], "VentSmall")
        self.assertEqual(note["label"], "VentSmall original")
        self.assertEqual(note["visible"], [{"name": "OffsetFace", "label": "VentSmall"}])
        self.assertIn("'OffsetFace'", note["message"])

    def test_the_visible_result_and_a_plain_body_carry_no_note(self):
        self.assertIsNone(rn.hidden_base(self.offset))
        self.assertIsNone(rn.hidden_base(_FakeObject("Block")))

    def test_a_later_edit_is_followed_to_the_body_shown(self):
        fillet = _FakeObject("Fillet", out_list=[self.offset])
        self.doc.Objects.append(fillet)
        _edit(self.doc, self.offset, fillet, "VentSmall")
        self.offset.Label = "OffsetFace"
        self.assertEqual(rn.hidden_base(self.vent)["visible"], [{"name": "Fillet", "label": "VentSmall"}])

    def test_no_note_once_the_result_is_deleted(self):
        self.doc.Objects.remove(self.offset)
        self.assertIsNone(rn.hidden_base(self.vent))


class GeometryPropertiesNote(_QueryCase):
    def setUp(self):
        super().setUp()
        self.vent = _FakeObject("VentSmall")
        self.offset = _FakeObject("OffsetFace", type_id="Part::Feature", out_list=[self.vent])
        self.vent.InList.append(self.offset)
        self.document.Objects += [self.vent, self.offset]
        _edit(self.document, self.vent, self.offset, "VentSmall")

    def test_the_name_reads_the_base_and_says_so(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="VentSmall")
        self.assertEqual(payload["object"]["name"], "VentSmall")
        self.assertEqual(payload["hidden_base"]["visible"], [{"name": "OffsetFace", "label": "VentSmall"}])

    def test_the_result_name_has_no_note(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="OffsetFace")
        self.assertEqual(payload["object"]["label"], "VentSmall")
        self.assertNotIn("hidden_base", payload)

    def test_a_plain_body_has_no_note(self):
        self.assertNotIn("hidden_base", self.answer("QUERY.GEOMETRY_PROPERTIES", target="Result"))


class ReferenceResolveNote(unittest.TestCase):
    def setUp(self):
        self.doc = type("Doc", (), {"Name": "D"})()
        self.vent = _FakeObject("VentSmall")
        self.offset = _FakeObject("OffsetFace", out_list=[self.vent])
        self.doc.Objects = [self.vent, self.offset]
        self.doc.getObject = lambda name: next((o for o in self.doc.Objects if o.Name == name), None)
        _edit(self.doc, self.vent, self.offset, "VentSmall")
        face = {"reference": "Face1", "surface_type": "plane", "normal": [0, 0, 1], "area_mm2": 10.0}
        # BUG-4195/4239: resolve reads the named object's elements only (object_elements), not a document inspection
        patcher = patch.object(R, "object_elements", return_value={"faces": [face], "edges": []})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_base_resolves_with_a_note(self):
        answer = R.resolve_reference(self.doc, {"body": "VentSmall", "type": "face", "normal": "+Z"})
        self.assertEqual((answer["body"], answer["reference"]), ("VentSmall", "Face1"))
        self.assertEqual(answer["hidden_base"]["visible"], [{"name": "OffsetFace", "label": "VentSmall"}])

    def test_the_visible_result_has_no_note(self):
        answer = R.resolve_reference(self.doc, {"body": "OffsetFace", "type": "face", "normal": "+Z"})
        self.assertNotIn("hidden_base", answer)


if __name__ == "__main__":
    unittest.main()
