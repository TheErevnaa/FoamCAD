# SPDX-License-Identifier: LGPL-2.1-or-later
"""Auto-Prep (CF-1/CF-2/CF-3): presets, readiness, op registration, layering.

Bare-interpreter tests. The geometry behaviour (protected passage, bounded
repair, idempotence) is proved on the Q08-lite fixture by Test/autoprep_check.py
under FoamCADCmd, because it needs OCCT.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.prep import presets  # noqa: E402


class TestPresets(unittest.TestCase):
    def test_three_presets_external_default(self):
        self.assertEqual(set(presets.PRESETS), {"external_aero", "internal_flow", "cht"})
        self.assertEqual(presets.DEFAULT_PRESET, "external_aero")

    def test_unknown_preset_is_actionable(self):
        with self.assertRaises(ValueError) as caught:
            presets.preset("wind_tunnel")
        self.assertIn("external_aero", str(caught.exception))

    def test_internal_presets_keep_through_passages(self):
        self.assertTrue(presets.PRESETS["internal_flow"].keep_through)
        self.assertTrue(presets.PRESETS["cht"].keep_through)
        self.assertFalse(presets.PRESETS["external_aero"].keep_through)

    def test_sizes_scale_with_the_model(self):
        small = presets.resolve("external_aero", 100.0)
        large = presets.resolve("external_aero", 1000.0)
        self.assertAlmostEqual(large["max_hole_diameter_mm"], 10 * small["max_hole_diameter_mm"])

    def test_deviation_budget_is_implied_by_thresholds(self):
        cfg = presets.resolve("external_aero", 100.0)
        reach = max(cfg["max_hole_diameter_mm"] / 2.0, cfg["max_fillet_radius_mm"])
        self.assertAlmostEqual(cfg["max_deviation_mm"], reach + cfg["tolerance_mm"], places=6)

    def test_repair_ceiling_never_exceeds_ten_times_tolerance(self):
        cfg = presets.resolve("external_aero", 10000.0, tolerance_mm=0.01)
        self.assertLessEqual(cfg["repair_ceiling_mm"], 0.1 + 1e-12)

    def test_explicit_override_wins(self):
        cfg = presets.resolve("cht", 100.0, max_hole_mm=2.0, holes=True)
        self.assertEqual(cfg["max_hole_diameter_mm"], 2.0)
        self.assertTrue(cfg["holes"])


class TestReadiness(unittest.TestCase):
    def test_clean_is_ready(self):
        self.assertEqual(presets.is_ready([], True), (True, []))

    def test_unresolved_finding_is_never_ready(self):
        ok, why = presets.is_ready([{"id": "gap", "explanation": "0.05 mm gap"}], True)
        self.assertFalse(ok)
        self.assertIn("gap", why[0])

    def test_modified_protection_is_never_ready(self):
        ok, why = presets.is_ready([], False)
        self.assertFalse(ok)
        self.assertIn("PROTECTED", why[0])


class TestReviewMaterialMoved(unittest.TestCase):  # D-B049-3
    def test_topology_only_is_replaced_when_the_volume_moved(self):
        from foamcad.prep.review import material_moved
        topology = [{"id": "F1", "kind": "topology_only", "deviation_mm": 0.0, "volume_change_mm3": 0.0}]
        moved = material_moved(topology, 0.3, 24180.0, 24240.0)
        self.assertEqual(moved, [{"id": "F1", "kind": "material_added", "deviation_mm": 0.3,
                                  "volume_change_mm3": 60.0}])
        self.assertEqual(material_moved(topology, 0.0, 24180.0, 24180.0), topology)
        self.assertEqual(material_moved([], 0.0, 24180.0, 24240.0), [])

    def test_build_reports_the_volume_change(self):
        # M7 integration: the merge of D-B049-3 left build() naming `change` without setting it (NameError on
        # every same-domain merge)
        from unittest import mock
        from foamcad.prep import review

        class Shape:
            Solids = []
        with mock.patch.object(review, "unresolved", return_value=[]):
            payload = review.build(operation="PREP.MERGE_FACES", target="Plate", before=Shape(), after=Shape(),
                                   deviation_mm=0.0, budget_mm=None, topology_changed=True,
                                   findings=[{"id": "F1", "kind": "topology_only"}])
        self.assertIsNone(payload["volume_change_mm3"])


class TestRegistration(unittest.TestCase):
    def test_ops_have_param_specs_and_review_before_apply(self):
        from foamcad.facade import param_spec, preview

        for op in ("PREP.AUTO", "PREP.PROTECT"):
            self.assertIn(op, param_spec.SPEC)
        for op in ("PREP.AUTO", "PREP.REMOVE_SMALL", "PREP.DEFEATURE.HOLE", "PREP.DEFEATURE.FILLET"):
            self.assertIn(op, preview.GEOMETRY_COMMANDS)
        self.assertIn("prep_review", preview._PANEL_REPORTS)

    def test_auto_does_not_offer_share_close_or_infer(self):
        from foamcad.facade import param_spec

        keys = " ".join(param_spec.SPEC["PREP.AUTO"]).lower()
        for banned in ("share", "close", "inlet", "outlet"):
            self.assertNotIn(banned, keys)

    def test_foamcad_layer_does_not_import_gui(self):
        root = Path(__file__).resolve().parents[1] / "foamcad" / "prep"
        for name in ("auto.py", "protect.py", "review.py", "presets.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("import Gui", text)
            self.assertNotIn("from Gui", text)


class TestPanelWording(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))
        import panel_autoprep
        self.panel = panel_autoprep

    def test_rows_carry_counts_deviation_and_volume(self):
        report = {"stages": [
            {"stage": "check", "status": "applied", "message": "solid"},
            {"stage": "holes", "status": "applied", "faces_before": 12, "faces_after": 10,
             "max_deviation_mm": 0.6, "volume_change_mm3": 3.39, "message": ""},
            {"stage": "rounds", "status": "nothing_to_do", "message": "no fillet faces matched\nmore"},
        ]}
        rows = self.panel.step_rows(report)
        self.assertIn("faces 12 -> 10", rows[1])
        self.assertIn("max deviation 0.6 mm", rows[1])
        self.assertIn("volume +3.39 mm^3", rows[1])
        self.assertEqual(rows[2], "Remove small rounds: nothing to do; no fillet faces matched")

    def test_unresolved_is_never_called_ready(self):
        text = self.panel.verdict_text({"ready": False, "not_ready_because": ["GEOM.THIN_GAP: 0.05 mm", "X: y"]})
        self.assertTrue(text.startswith("NOT ready: GEOM.THIN_GAP (+1 more)"))
        self.assertTrue(self.panel.verdict_text({"ready": True}).startswith("Ready"))

    def test_skippable_steps_follow_the_form_switches(self):
        # A6-16: hole/round/sliver rows are tickable; a switched-off stage absent from the report still has a row.
        report = {"stages": [{"stage": "check"}, {"stage": "holes"}, {"stage": "rounds"}]}
        off = {"remove_rounds", "remove_small_faces"}
        rows = self.panel.switch_rows(report, lambda flag: flag not in off)
        self.assertEqual(rows, [("check", None, True), ("holes", "fill_holes", True),
                                ("rounds", "remove_rounds", False), ("small_faces", "remove_small_faces", False)])
        self.assertEqual(self.panel.switch_rows(None, lambda flag: True), [])

    def test_the_switches_read_the_widget_of_each_field_pair(self):
        # Build 2 live: options_host keeps (widget, units) per field; switch_on called .isChecked() on the tuple.
        source = (Path(__file__).resolve().parents[1] / "Gui" / "commands_autoprep.py").read_text(encoding="utf-8")
        body = source[source.index("def switch_widget(flag):"):source.index("def header(body):")]
        self.assertIn("pair[0]", body)
        self.assertNotIn("_foamcad_fields.get(flag) if dock is not None else None\n            return widget", body)

    def test_advanced_zero_means_preset(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        self.assertEqual(self.panel.step_rows(None), [])

    def test_wrap_names_the_kind_of_object_made(self):
        """M7 D-B032-9: at 0.4 mm the wrap made a Mesh object and the panel did not say so."""
        import panel_wrap
        base = {"triangles": 14652, "resolution_mm": 0.4, "effective_gap_close_mm": 0.8, "memory_budget_mb": 1024}
        self.assertIn("Made as: a Mesh object", panel_wrap.summary_rows(dict(base, representation="mesh"))[1])
        self.assertIn("Made as: a shell", panel_wrap.summary_rows(dict(base, representation="shell"))[1])

    def test_report_headers_open_the_form_at_the_top(self):
        """M7 D-B032-6/9: Auto-Prep and Wrap opened scrolled past their steps / passages lists."""
        gui = Path(__file__).resolve().parents[1] / "Gui"
        for name in ("panel_autoprep.py", "panel_wrap.py"):
            self.assertIn("self.widget._foamcad_open_at_top = True", (gui / name).read_text(encoding="utf-8"))
        self.assertIn('getattr(header_widget, "_foamcad_open_at_top", False)',
                      (gui / "options_host.py").read_text(encoding="utf-8"))


class TestProtectFacesForm(unittest.TestCase):
    """A6-17: Protect Faces is a form that protects, unprotects and clears, one operation per Enter."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_param_gui import _STUBS

        _STUBS.install()  # BUG-2453: its FoamApp / FoamGui stand-ins, for this class only
        cls.addClassCleanup(_STUBS.remove)
        from Gui import commands_autoprep

        cls.cmd = commands_autoprep

    def params(self, faces, action="Toggle", protected=(), label="Protected passage"):
        return self.cmd.protect_params({"faces": faces, "action": action, "label": label}, "Body", set(protected))

    def test_toggle_protects_unless_every_pick_is_protected(self):
        self.assertEqual(self.params(["Body.Face3", "Body.Face1"], protected={3}),
                         {"target": "Body", "faces": [1, 3], "action": "add", "label": "Protected passage"})
        self.assertEqual(self.params(["Body.Face3"], protected={3, 5}),
                         {"target": "Body", "faces": [3], "action": "remove"})

    def test_explicit_actions_and_clear(self):
        self.assertEqual(self.params(["Body.Face2"], "Unprotect")["action"], "remove")
        self.assertEqual(self.params(["Body.Face2"], "Protect", protected={2})["action"], "add")
        self.assertEqual(self.params([], "Clear all"), {"target": "Body", "action": "clear"})

    def test_nested_pick_on_the_body_counts_and_others_refuse(self):
        self.assertEqual(self.params("Asm.Body.Face4")["faces"], [4])
        with self.assertRaises(ValueError):
            self.params(["Other.Face1"])
        with self.assertRaises(ValueError):
            self.params([])

    def test_status_text_lists_the_protected_faces(self):
        self.assertEqual(self.cmd.protected_text(set()), "No face of this body is protected.")
        self.assertEqual(self.cmd.protected_text({7, 2}), "Protected now (2): Face2, Face7.")

    def test_protected_faces_is_protected_indices(self):
        """BUG-2629: the form's protected list is the kernel's answer (the box prefilter lives in protect.locate)."""
        from types import SimpleNamespace as NS

        from foamcad.prep import protect

        faces, entries = _protect_fixture()
        obj = NS(Shape=NS(Faces=faces))
        original = protect.read
        protect.read = lambda _obj: entries
        try:
            self.assertEqual(self.cmd.protected_faces(obj), {2, 4, 5})
        finally:
            protect.read = original
        self.assertEqual(self.cmd.protected_faces(None), set())

    def test_the_command_is_a_form_not_an_immediate_call(self):
        import ast
        import inspect

        source = ast.unparse(ast.parse(inspect.getsource(self.cmd.PrepProtect)))
        self.assertIn("show_options(", source)
        self.assertIn("reset=True", source)
        self.assertIn("then=refresh", source)
        self.assertEqual(self.cmd.PROTECT_ACTIONS, ("Toggle", "Protect", "Unprotect", "Clear all"))


def _protect_fixture():
    """Duck-typed faces (area reads counted) and entries with one answer each: {0: 2, 1: 4, 2: 5, 3: None}."""
    from types import SimpleNamespace as NS

    class Face:
        def __init__(self, kind, area, centre, box=True):
            self.Surface = type(kind, (), {})()
            self._area = area
            self.CenterOfMass = NS(x=centre[0], y=centre[1], z=centre[2])
            self.area_reads = 0
            if box:
                lo = [c - 1.0 for c in centre]
                hi = [c + 1.0 for c in centre]
                self.optimalBoundingBox = lambda *_: NS(XMin=lo[0], YMin=lo[1], ZMin=lo[2],
                                                       XMax=hi[0], YMax=hi[1], ZMax=hi[2])

        @property
        def Area(self):
            self.area_reads += 1
            return self._area

    faces = [Face("Plane", 4.0, (0, 0, 0)), Face("Plane", 4.0, (10, 0, 0)), Face("Plane", 4.0, (10, 0, 0)),
             Face("Cylinder", 2.0, (5, 5, 5), box=False), Face("Plane", 9.0, (20, 0, 0))]
    entries = [{"kind": "plane", "area": 4.0, "centre": [10, 0, 0]},      # two equal faces: the first, 2
               {"kind": "cylinder", "area": 2.0, "centre": [5, 5, 5]},    # a face with no box: still found
               {"kind": "plane", "area": 9.0, "centre": [20, 0, 1e-6]},   # within MATCH_MM
               {"kind": "plane", "area": 4.0, "centre": [30, 0, 0]}]      # nowhere
    return faces, entries


class TestProtectLocate(unittest.TestCase):
    """BUG-2629: protect.locate's kind and box prefilter gives the full scan's answer and skips far faces' areas."""

    def test_same_answer_as_a_full_scan(self):
        from types import SimpleNamespace as NS

        from foamcad.prep import protect

        faces, entries = _protect_fixture()
        full = {position: next((index for index, face in enumerate(faces, start=1) if protect.matches(entry, face)),
                               None)
                for position, entry in enumerate(entries)}
        self.assertEqual(full, {0: 2, 1: 4, 2: 5, 3: None})
        for face in faces:
            face.area_reads = 0
        self.assertEqual(protect.locate(NS(Faces=faces), entries), full)
        self.assertEqual(protect.protected_indices(NS(Faces=faces), entries), {2, 4, 5})
        # Face1 is far from every plane entry and Face3 comes after the first match: neither area is read.
        self.assertEqual(faces[0].area_reads, 0)
        self.assertEqual(faces[2].area_reads, 0)

    def test_near_box(self):
        from foamcad.prep import protect

        self.assertFalse(protect.near_box((0, 0, 2.01), (-1, -1, -1, 1, 1, 1), protect.MATCH_MM))
        self.assertTrue(protect.near_box((0, 0, 1 + 5e-6), (-1, -1, -1, 1, 1, 1), protect.MATCH_MM))
        self.assertTrue(protect.near_box((9, 9, 9), None, protect.MATCH_MM))


if __name__ == "__main__":
    unittest.main()
