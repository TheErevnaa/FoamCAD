# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2279: document inspection marks a feature whose rebuild failed instead of listing it as healthy.

Plain CPython: fake document and shapes.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import inspection  # noqa: E402
from foamcad.cad import history  # noqa: E402


class _Shape:
    BoundBox = None
    Faces = ()
    Edges = ()
    Solids = (1,)
    Volume = 10.0
    Area = 5.0

    def isNull(self):
        return False

    def isValid(self):
        return True

    def isClosed(self):
        return True


class _Obj:
    TypeId = "Part::Loft"
    Placement = None
    InList = ()
    OutList = ()

    def __init__(self, name, state=(), status="Valid", hold=None):
        self.Name = self.Label = name
        self.State = list(state)
        self.Shape = _Shape()
        self._status = status
        self.PropertiesList = []
        if hold is not None:
            self.PropertiesList.append(history.HOLD_PROP)
            setattr(self, history.HOLD_PROP, json.dumps(hold))

    def getStatusString(self):
        return self._status

    def isDerivedFrom(self, _t):
        return False


class _Doc:
    Name = "Bug2279"

    def __init__(self, *objects):
        self.Objects = list(objects)


class InspectErrorStateTests(unittest.TestCase):
    def _entry(self, obj):
        return inspection.inspect_document(_Doc(obj))["objects"][0]

    def test_healthy_feature_has_no_marker(self):
        entry = self._entry(_Obj("Loft"))
        self.assertNotIn("shape_stale", entry)
        self.assertNotIn("feature_state", entry)

    def test_failed_recompute_is_marked_stale_with_the_reason(self):
        entry = self._entry(_Obj("Loft", state=["Invalid"], status="Loft: Failed to create face"))
        self.assertEqual(entry["state"], ["Invalid"])
        self.assertTrue(entry["shape_stale"])
        self.assertEqual(entry["error"], "Loft: Failed to create face")

    def test_held_error_state_is_reported(self):
        hold = {"links": {}, "visible": True, "shell": False, "reasons": [
            {"kind": "error", "root": "Loft", "detail": "sections drifted", "cause": "PARAM.SET"}]}
        entry = self._entry(_Obj("Loft", hold=hold))
        self.assertEqual(entry["feature_state"]["kind"], "error")
        self.assertEqual(entry["feature_state"]["reason"], "sections drifted")


if __name__ == "__main__":
    unittest.main()
