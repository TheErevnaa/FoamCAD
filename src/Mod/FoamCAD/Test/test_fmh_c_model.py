# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane C: the GUI's table and decision logic without Qt (plain CPython).

``Gui.foammesh_model`` holds everything the Publish to FoamMesh button, the pairs panel, the Interface Report's
Create Pairs, Find Partner and the CFD data panel compute from facade results, so it is tested here on fakes.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from Gui import foammesh_model as m  # noqa: E402  (pure: no FoamApp, FoamGui or Qt)


def _result(*payloads, message=""):
    return types.SimpleNamespace(artifacts=[types.SimpleNamespace(kind="k", payload=p) for p in payloads],
                                 message=message)


class Availability(unittest.TestCase):
    def test_unregistered_operation_names_itself(self):
        fac = types.SimpleNamespace(_handlers={m.SECTION: object()})
        self.assertEqual(m.unavailable(fac, m.SECTION), "")
        why = m.unavailable(fac, m.SECTION, m.HANDOVER)
        self.assertIn(m.HANDOVER, why)
        self.assertIn("not registered", why)

    def test_no_document(self):
        self.assertEqual(m.unavailable(None, m.SECTION), "open a document first")
        self.assertFalse(m.registered(None, m.SECTION))

    def test_find_payload_by_key(self):
        result = _result({"x": 1}, {"validation": {}})
        self.assertEqual(m.find_payload(result, "validation"), {"validation": {}})
        self.assertEqual(m.find_payload(result), {"x": 1})
        self.assertIsNone(m.find_payload(None, "validation"))


class PublishDecision(unittest.TestCase):
    def test_blocking_finding_blocks(self):
        payload = {"handoff": {}, "validation": {"status": "blocked", "findings": [
            {"code": "PAIR_STALE", "severity": "blocking", "message": "pair is stale", "ids": ["ifc_1"]},
            {"code": "W1", "severity": "warning", "message": "minor"}]}}
        decision, lines = m.publish_decision(m.validation_of(payload))
        self.assertEqual(decision, "block")
        self.assertEqual(lines, ["Pair is stale"])  # D-B037-5: no internal code or region id

    def test_validation_inside_handoff(self):
        payload = {"handoff": {"validation": {"status": "ok", "findings": [
            {"code": "W1", "severity": "warning", "message": "minor"}]}}}
        self.assertEqual(m.publish_decision(m.validation_of(payload)), ("send", ["Minor"]))

    def test_failed_status_without_findings_still_blocks(self):
        self.assertEqual(m.publish_decision({"status": "failed"})[0], "block")
        self.assertEqual(m.publish_decision({})[0], "send")

    def test_handover_wording(self):
        self.assertEqual(m.handover_text({"launched": True, "message": "FoamMesh started"}, "a.foamcad"),
                         "FoamMesh started")
        self.assertIn("File > Import", m.handover_text({"launched": False}, "a.foamcad"))
        self.assertIn("a.foamcad", m.handover_text({}, "a.foamcad"))

    def test_not_found_is_said(self):
        # lane B's not-found message names only the file; the outcome must say FoamMesh was not found
        text = m.handover_text({"launched": False, "message": "Saved. Open a.foamcad in FoamMesh with File → Import."},
                               "C:/x/a.foamcad")
        self.assertTrue(text.startswith("FoamMesh was not found on this computer."))
        self.assertIn("File → Import", text)
        self.assertNotIn("not found", m.handover_text({"launched": True, "message": "started"}, "a.foamcad"))


class PairTable(unittest.TestCase):
    REGIONS = [
        {"sem_id": "srf_a", "display_name": "inlet", "members": ["Doc#Box.Face1"]},
        {"sem_id": "srf_b", "display_name": "outlet", "members": ["Doc#Box.Face2"]},
        {"sem_id": "ifc_1", "display_name": "periodic 1", "side_a": "srf_a", "side_b": "srf_b"},
        {"sem_id": "srf_c", "display_name": "wall"},
    ]

    def test_rows_columns_and_states(self):
        details = {"ifc_1": {"side_a": "srf_a", "side_b": "srf_b", "kind": "cyclic",
                             "transform": {"type": "translational", "separationVector": [10, 0, 0]},
                             "match_tolerance": 0.01,
                             "check": {"status": "failed", "reason": "areas differ by 4%"}}}
        rows = m.pair_rows(self.REGIONS, details)
        self.assertEqual(len(rows), 1, "only the interface region is a pair row")
        row = rows[0]
        self.assertEqual(m.table_cells(row), ("periodic 1", "cyclic", "inlet", "outlet", "translate (10, 0, 0)",
                                              "0.01", "failed: areas differ by 4%"))
        self.assertEqual(row["faces_a"], ["Doc#Box.Face1"])
        self.assertEqual(len(m.COLUMNS), len(m.table_cells(row)))
        self.assertEqual(m.attention_rows(rows), rows)
        self.assertIn("stop Publish to FoamMesh", m.attention_text(rows))

    def test_legacy_pair_without_new_fields(self):
        rows = m.pair_rows(self.REGIONS, {})
        self.assertEqual(rows[0]["kind"], "interface")
        self.assertEqual(rows[0]["state"], "unchecked")
        self.assertEqual(rows[0]["transform_text"], "-")
        self.assertIn("not checked", m.attention_text(rows))

    def test_check_states(self):
        self.assertEqual(m.check_state({"status": "passed"}), ("passed", "passed"))
        self.assertEqual(m.check_state({"status": "stale"})[0], "stale")
        self.assertEqual(m.check_state(None), ("unchecked", "not checked"))

    def test_pair_dict_from_object(self):
        pair = types.SimpleNamespace(side_a="srf_a", side_b="srf_b", kind="mapped", transform=None,
                                     match_tolerance=None, check=None, zone=None)
        data = m.pair_dict(pair)
        self.assertEqual((data["side_a"], data["kind"]), ("srf_a", "mapped"))

    def test_rotational_transform_text_and_axis(self):
        t = {"type": "rotational", "rotationCentre": [0, 0, 0], "rotationAxis": [0, 0, 1],
             "rotationAngleDegrees": 60}
        self.assertEqual(m.transform_text(t), "rotate 60 deg about (0, 0, 1) at (0, 0, 0)")
        lines = m.transform_lines(t, (5, 5, 5), 20)
        self.assertTrue(lines)
        self.assertEqual(m.transform_lines({"type": "coincident"}, (0, 0, 0), 1), [])

    def test_split_member(self):
        self.assertEqual(m.split_member("Doc#Body.Face12"), ("Body", "Face12"))
        self.assertEqual(m.split_member("Body"), ("", ""))


class Proposals(unittest.TestCase):
    PROPOSALS = [{"id": "p1", "side_a": "srf_a", "side_b": "srf_b", "kind": "cyclic"},
                 {"id": "p2", "side_a": "srf_c", "side_b": "srf_d", "kind": "mapped"}]

    #: lane A's real proposal shape (SEM.INTERFACE.FIND / FROM_REPORT)
    LANE_A = [{"id": "q1", "kind": "cyclic", "sideA": ["Sector.Face2"], "sideB": ["Sector.Face3"],
               "bodyA": "Sector", "bodyB": "Sector", "check": {"status": "passed"}},
              {"id": "q2", "kind": "mapped", "sideA": ["A.Face1"], "sideB": ["B.Face4"],
               "bodyA": "A", "bodyB": "B", "check": {"status": "failed", "reason": "gap"}}]

    def test_accept_only_ticked(self):
        # SEM.INTERFACE.FIND declares bodies/axis/dry_run/accept only: no "kinds" key may be sent
        self.assertEqual(m.accept_params(self.PROPOSALS, [True, False]), {"accept": ["p1"]})
        self.assertEqual(m.accept_params(self.PROPOSALS, [True, True]), {"accept": ["p1", "p2"]})

    def test_accept_params_keys_are_declared_by_find(self):
        try:
            from foamcad.facade.param_spec_fmh_a import SPEC_FMH_A  # noqa: PLC0415
        except ImportError:
            self.skipTest("lane A param specs not importable here")
        spec = SPEC_FMH_A.get(m.FIND)
        if spec is None:
            self.skipTest("no FIND spec table entry")
        declared = set(spec) if isinstance(spec, dict) else {getattr(s, "name", s) for s in spec}
        self.assertLessEqual(set(m.accept_params(self.LANE_A, [True, True])), declared)

    def test_lane_a_proposal_words(self):
        text = m.proposal_text(self.LANE_A[0])
        self.assertIn("Sector.Face2 <-> Sector.Face3", text)
        self.assertNotIn("- <-> -", text)

    def test_passing_ids(self):
        self.assertEqual(m.passing_ids(self.LANE_A), ["q1"])
        self.assertEqual(m.passing_ids([]), [])

    def test_from_report_skipped_rows(self):
        payload = {"proposals": [], "skipped": [{"a": "A", "b": "B", "kind": "overlapping", "reason": "overlap"}]}
        refusals = m.refusals_of(payload)
        self.assertEqual(len(refusals), 1)
        self.assertEqual(m.refusal_text(refusals[0]), "A/B: overlap")

    def test_payload_keys_and_refusals(self):
        self.assertEqual(m.proposals_of({"pairs": self.PROPOSALS}), self.PROPOSALS)
        self.assertEqual(m.proposals_of(None), [])
        self.assertIn("overlap", m.refusal_text({"row": {"a": "A", "b": "B"}, "reason": "overlap"}))
        self.assertIn("proposed", m.proposal_text(self.PROPOSALS[0], {"srf_a": "inlet"}))

    def test_report_rows_pairable(self):
        rows = [{"kind": "conformal"}, {"kind": "overlapping"}, {"kind": "non_conformal"}, {"kind": "separate"}]
        self.assertEqual(m.report_rows_for(rows), [rows[0], rows[2]])
        self.assertEqual(m.report_rows_for(rows, 1), [])
        self.assertEqual(m.report_rows_for(rows, 2), [rows[2]])
        self.assertIn("overlap", m.pairable_reason(rows[1]))
        self.assertIn("no face to pair", m.pairable_reason(rows[3]))
        self.assertEqual(m.pairable_reason(rows[0]), "")


class FindPartner(unittest.TestCase):
    ROWS = [{"sem_id": "srf_a", "members": ["Doc#Blade.Face3"]},
            {"sem_id": "srf_b", "members": ["Doc#Blade.Face7", "Doc#Blade.Face8"]}]

    def test_partner_faces_skip_the_seed(self):
        payload = {"target": "Blade", "seed": "Face3", "faces": ["Face3", "Face7", "Face8"],
                   "transform": {"type": "rotational"}}
        self.assertEqual(m.partner_faces(payload), ["Blade.Face7", "Blade.Face8"])
        self.assertEqual(m.partner_faces(None), [])

    def test_sides_from_seed_and_partner(self):
        self.assertEqual(m.partner_sides(self.ROWS, "Blade.Face3", ["Blade.Face7"]), ("srf_a", "srf_b"))
        self.assertEqual(m.seed_of("Blade.Face3"), ("Blade", 3))
        self.assertEqual(m.seed_of("Blade.Edge3"), (None, None))

    def test_refusals_say_what_to_do(self):
        side, why = m.partner_sides(self.ROWS, "Blade.Face3", [])
        self.assertIsNone(side)
        self.assertIn("no partner face", why)
        self.assertIn("name them first", m.partner_sides(self.ROWS, "Blade.Face3", ["Blade.Face9"])[1])
        self.assertIn("name it first", m.partner_sides(self.ROWS, "Blade.Face1", ["Blade.Face7"])[1])
        self.assertIn("same named surface", m.partner_sides(self.ROWS, "Blade.Face7", ["Blade.Face8"])[1])

    def test_kind_follows_a_periodic_transform(self):
        self.assertEqual(m.kind_for_transform({"type": "rotational"}, "interface"), "cyclic")
        self.assertEqual(m.kind_for_transform(None, "mapped"), "mapped")
        self.assertEqual(m.kind_for_transform({"type": "translational"}, "interface", m.LEGACY_KINDS), "periodic")
        self.assertEqual(m.kind_for_transform({"type": "coincident"}, "interface"), "interface")


class CfdData(unittest.TestCase):
    SETUP = {
        "rotatingParts": [{"name": "rotor 1", "zone": "vol_r", "origin": [0, 0, 0.1], "axis": [0, 0, 1],
                           "diameter": 0.2}],
        "domain": {"bounds": {"min": [-1, -1, -1], "max": [1, 1, 1]}, "flowAxis": [1, 0, 0],
                   "body": {"centre": [0, 0, 0]}},
        "surfaces": [{"surface": "inlet", "centre": [0, 0, 0], "normal": [1, 0, 0], "area": 0.01}],
        "regions": [{"region": "fluid", "insidePoint": [0.5, 0, 0]}],
        "datums": [{"name": "D1", "kind": "point", "position": [0, 0, 0]}],
    }

    def test_groups_in_order(self):
        groups = m.cfd_rows(self.SETUP)
        self.assertEqual(tuple(g for g, _ in groups), m.GROUPS)
        rotor = groups[0][1][0]
        self.assertEqual((rotor["label"], rotor["kind"], rotor["pick"]), ("rotor 1", "rotor", "vol_r"))
        self.assertIn(("diameter", "0.2"), rotor["fields"])
        self.assertEqual(len(groups[1][1]), 2, "the enclosure and the body in it")
        self.assertEqual(m.cfd_rows({})[0], ("Rotating parts", []))
        # D-B034-7: rows read the region's display name, not its stable id
        named = dict(m.cfd_rows(self.SETUP, {"inlet": "Inlet", "fluid": "Fluid"}))
        self.assertEqual(named["Surfaces"][0]["label"], "Inlet")
        self.assertEqual(named["Regions"][0]["label"], "Fluid")

    def test_units_and_marks(self):
        setup, unit, to_model = m.pick_setup({"setup": self.SETUP, "units": {"length": "m"}})
        self.assertEqual((unit, to_model), ("m", 1000.0))
        self.assertIs(setup, self.SETUP)
        self.assertEqual(m.pick_setup({"rotatingParts": [], "units": {"length": "mm"}})[2], 1.0)
        rotor = m.cfd_rows(setup)[0][1][0]
        lines = m.cfd_lines(rotor, to_model)
        self.assertTrue(lines)
        # The axis passes through the origin in model millimetres (0, 0, 100).
        start, end = lines[0][0]
        self.assertAlmostEqual((start[2] + end[2]) / 2.0, 100.0)
        for group, entities in m.cfd_rows(setup):
            for entity in entities:
                self.assertTrue(m.cfd_lines(entity, to_model), "%s / %s draws nothing" % (group, entity["label"]))

    def test_measure_payload_shape(self):
        # fmh-fix6 (r46): PUB.FOAMMESH_MEASURE's artifact is {setup_mm, setup_m, findings, cached}; the panel read
        # the payload itself as the setup and listed no rotating part
        payload = {"setup_mm": {"rotatingParts": [{"name": "rotor", "axis": [0, 0, 1], "origin": [1, 2, 3]}]},
                   "setup_m": self.SETUP, "findings": [], "cached": False}
        setup, unit, to_model = m.pick_setup(payload)
        self.assertIs(setup, self.SETUP)
        self.assertEqual((unit, to_model), ("m", 1000.0))
        self.assertEqual(len(m.cfd_rows(setup)[0][1]), 1)
        setup, unit, to_model = m.pick_setup({"setup_mm": payload["setup_mm"]})
        self.assertEqual((unit, to_model), ("mm", 1.0))
        self.assertEqual(m.cfd_rows(setup)[0][1][0]["label"], "rotor")

    def test_cad_pick_params_send_only_what_changed(self):
        self.assertEqual(m.cad_pick_params("vol_r", rotor_bodies=["Hub", "Blade"]),
                         {"region": "vol_r", "rotor_bodies": ["Hub", "Blade"]})
        self.assertEqual(m.cad_pick_params("vol_r", axis_source="Hub.Face4"),
                         {"region": "vol_r", "axis_source": "Hub.Face4"})


if __name__ == "__main__":
    unittest.main()
