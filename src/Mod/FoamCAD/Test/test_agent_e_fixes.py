# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for the tool deep-dive fixes in cad/handlers, revision and
the query read models (TD-L1-017, P2 #16, TD-L4-003, L5-012).

Plain CPython: the logic under test reads attributes a FoamCAD object exposes,
so stubs with those attributes test it. The geometry halves (wall thickness,
contact area, missing-face fill, the F18 pattern) need a kernel and are
checked headless under FoamCADCmd.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.handlers import GeometryError, _record, _recompute  # noqa: E402
from foamcad.query.read_models import _diff_inventory  # noqa: E402
from foamcad.revision.model import geometry_signature, refresh_body_inventory  # noqa: E402


class _Obj:
    def __init__(self, name, *, label="", state=(), status="Valid", placement=None):
        self.Name = name
        self.Label = label or name
        self.TypeId = "Part::Feature"
        self.State = list(state)
        self._status = status
        self.Shape = None
        self.Placement = placement

    def getStatusString(self):
        return self._status

    def isDerivedFrom(self, kind):  # every document object answers these (BUG-2487 join_container)
        return kind == self.TypeId

    def getParentGeoFeatureGroup(self):
        return None


class _Doc:
    """Recompute flips the objects named in `breaks` to Invalid."""

    def __init__(self, objects, breaks=()):
        self.Objects = list(objects)
        self._breaks = breaks

    def recompute(self):
        for obj in self.Objects:
            if obj.Name in self._breaks:
                obj.State = ["Invalid"]
                obj._status = "Missing edge link"


def _ctx(doc, command_id="CAD.PATTERN.LINEAR"):
    return SimpleNamespace(
        document=doc,
        command=SimpleNamespace(command_id=command_id, params={}),
        created=[],
        modified=[],
        revision=SimpleNamespace(body_inventory={}),
        add_time=lambda key, seconds: None,
    )


class TestRecomputeRefusesBrokenDependents(unittest.TestCase):
    """TD-L1-017 / P2 #16."""

    def test_a_newly_invalid_dependent_refuses_and_names_it(self):
        pattern = _Obj("LinearPattern")
        fillet = _Obj("Fillet", label="F18 Fillet")
        doc = _Doc([pattern, fillet], breaks={"Fillet"})
        with self.assertRaises(GeometryError) as caught:
            _recompute(_ctx(doc), pattern)
        message = str(caught.exception)
        self.assertIn("F18 Fillet (Fillet)", message)
        self.assertIn("Missing edge link", message)

    def test_an_object_already_invalid_before_the_command_is_not_its_fault(self):
        pattern = _Obj("LinearPattern")
        stale = _Obj("Assembly", state=["Invalid"], status="Stale")
        _recompute(_ctx(_Doc([pattern, stale])), pattern)  # does not raise

    def test_the_target_failing_carries_its_status_string(self):
        pad = _Obj("Pad", label="Boss")
        doc = _Doc([pad], breaks={"Pad"})
        with self.assertRaises(GeometryError) as caught:
            _recompute(_ctx(doc, "CAD.PAD"), pad)
        self.assertIn("Boss (Pad): Missing edge link", str(caught.exception))

    def test_a_broken_dependent_carries_a_structured_finding_and_its_chain(self):
        """SM-04: object, native error, dependency chain; the cause is not guessed."""
        sketch = _Obj("Sketch")
        loft = _Obj("Loft")
        fillet = _Obj("Fillet", label="F18 Fillet")
        sketch.InList, loft.InList, fillet.InList = [loft], [fillet], []
        doc = _Doc([sketch, loft, fillet], breaks={"Fillet"})
        with self.assertRaises(GeometryError) as caught:
            _recompute(_ctx(doc, "CAD.SKETCH.GEOMETRY.REPLACE"), sketch)
        [finding] = caught.exception.diagnostics
        self.assertEqual(finding["code"], "DEPENDENT_INVALID")
        self.assertEqual(finding["object"], "Fillet")
        self.assertEqual(finding["label"], "F18 Fillet")
        self.assertEqual(finding["native_error"], "Missing edge link")
        self.assertEqual(finding["chain"], ["Sketch", "Loft", "Fillet"])
        self.assertEqual(finding["cause"], "unknown")
        self.assertEqual(finding["operation"], "CAD.SKETCH.GEOMETRY.REPLACE")
        # F7: every chain member is measured as it stood at the failure.
        self.assertEqual([e["object"] for e in finding["evidence"]], ["Sketch", "Loft", "Fillet"])
        self.assertEqual(finding["evidence"][2]["state"], ["Invalid"])
        self.assertFalse(finding["evidence"][0]["shape"])

    def test_chain_evidence_reports_solids_and_validity(self):
        shape = SimpleNamespace(isNull=lambda: False, isValid=lambda: True,
                                Solids=[], Shells=[1, 2], Faces=[1] * 7)
        sketch, sides = _Obj("Sketch"), _Obj("BodySides")
        side = _Obj("Side_L")
        sides.Shape = shape
        sketch.InList, sides.InList, side.InList = [sides], [side], []
        doc = _Doc([sketch, sides, side], breaks={"Side_L"})
        with self.assertRaises(GeometryError) as caught:
            _recompute(_ctx(doc, "CAD.SKETCH.GEOMETRY.REPLACE"), sketch)
        [finding] = caught.exception.diagnostics
        self.assertEqual(finding["evidence"][1], {"object": "BodySides", "type_id": "Part::Feature",
                                                  "state": [], "shape": True, "null": False, "valid": True,
                                                  "solids": 0, "shells": 2, "faces": 7})


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Rot:
    Q = (0.0, 0.0, 0.0, 1.0)


class TestInventorySignature(unittest.TestCase):
    """TD-L4-003: Compare Revisions must see a body that moved."""

    def test_record_stores_the_placement(self):
        obj = _Obj("Box", placement=SimpleNamespace(Base=_Vec(10.0, 0.0, -0.0), Rotation=_Rot()))
        ctx = _ctx(None)
        _record(ctx, obj)
        entry = ctx.revision.body_inventory["Box"]
        self.assertEqual(entry["placement"], [10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0])
        self.assertEqual(entry["type_id"], "Part::Feature")

    def test_signature_tolerates_an_object_without_placement_or_shape(self):
        self.assertEqual(geometry_signature(SimpleNamespace()), {})

    def test_a_placement_change_is_a_body_change_naming_the_field(self):
        before = {"Box": {"type_id": "Part::Box", "label": "Box", "placement": [0.0] * 7}}
        after = {"Box": {"type_id": "Part::Box", "label": "Box", "placement": [5.0] + [0.0] * 6}}
        diff = _diff_inventory(before, after)
        self.assertEqual(len(diff["changed"]), 1)
        self.assertEqual(diff["changed"][0]["fields"], ["placement"])

    def test_a_revision_stored_without_signatures_is_not_a_false_change(self):
        old = {"Box": {"type_id": "Part::Box", "label": "Box"}}
        new = {"Box": {"type_id": "Part::Box", "label": "Box", "placement": [0.0] * 7,
                       "bbox": [0.0] * 6, "volume": 1.0}}
        self.assertEqual(_diff_inventory(old, new)["changed"], [])
        self.assertEqual(_diff_inventory(new, old)["changed"], [])

    def test_refresh_re_signs_a_body_moved_after_it_was_recorded(self):
        # Move up-to / Move with copy change the pose after _record ran.
        box = _Obj("Box", placement=SimpleNamespace(Base=_Vec(60.0, 0.0, 0.0), Rotation=_Rot()))
        revision = SimpleNamespace(body_inventory={
            "Box": {"type_id": "Part::Box", "label": "Box", "placement": [1.0] + [0.0] * 6},
            "Gone": {"type_id": "Part::Box", "label": "Gone"},
        })
        doc = SimpleNamespace(getObject={"Box": box}.get)
        refresh_body_inventory(revision, doc, list(revision.body_inventory))
        self.assertEqual(revision.body_inventory["Box"]["placement"][:3], [60.0, 0.0, 0.0])
        self.assertEqual(revision.body_inventory["Gone"], {"type_id": "Part::Box", "label": "Gone"})


if __name__ == "__main__":
    unittest.main()
