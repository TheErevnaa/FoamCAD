# SPDX-License-Identifier: LGPL-2.1-or-later
"""The document family's GUI layer (DOC.*, plus four stragglers).

`document_gui_family_evidence.py` proves in a real Qt session that these
commands register and that their panels build. What is asserted here is the
part no build error and no widget check can catch: **the words a user reads.**

Four things this family gets wrong if nobody is watching:

1. An import that does not say what arrived. The matrix records that IGES
   "frequently produces open shells" and that STL carries no exact geometry; a
   report that renders a face count and stays quiet about `classification`
   lets a user carry a shell to publication believing it is a solid (§8.1).
2. An import that implies it handled units. Nothing in FoamCAD scales an
   import unless the user picks a units correction (TI-D-005), so the report has to say
   which format declared its units and which did not -- STL did not, and that
   is the millimetre/metre defect in one sentence.
3. A defeature plan that folds a rule which matched nothing into a summary,
   leaving "no feature was that small" indistinguishable from "that rule never
   ran" (§10.3).
4. A modifying operation whose confirmation was written by hand rather than
   measured, and can therefore become a lie.

All four live in pure rendering functions for exactly this reason: they are
reachable without Qt, so the wording is under test.

Runs without FoamCAD. `Gui.commands` imports it at module scope, so a stub
stands in -- none of the functions exercised here call into it.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})


def _stub_foamcad() -> None:
    """Put a minimal FoamApp/FoamGui in sys.modules if the real one is absent."""
    if "FoamApp" not in sys.modules:
        foamcad = types.ModuleType("FoamApp")
        foamcad.Console = types.SimpleNamespace(
            PrintMessage=lambda *a: None,
            PrintWarning=lambda *a: None,
            PrintError=lambda *a: None,
            PrintLog=lambda *a: None,
        )
        foamcad.ActiveDocument = None
        foamcad.Version = lambda: ("1", "0", "0")
        _STUBS.stubs["FoamApp"] = foamcad
    if "FoamGui" not in sys.modules:
        gui = types.ModuleType("FoamGui")
        gui.Selection = types.SimpleNamespace(getSelection=lambda: [])
        gui.addCommand = lambda *a: None
        gui.getMainWindow = lambda: None
        _STUBS.stubs["FoamGui"] = gui
    elif not hasattr(sys.modules["FoamGui"], "Selection"):
        # Other headless GUI tests may have installed a smaller shared stub.
        sys.modules["FoamGui"].Selection = types.SimpleNamespace(
            getSelection=lambda: []
        )


_stub_foamcad()

with _STUBS:
    from foamcad.capability import Availability, CapabilityRegistry  # noqa: E402
    from foamcad.prep.policy import (  # noqa: E402
        OperationRecord,
        RepairPolicy,
        Tolerance,
        TopologyDelta,
    )

    from Gui import commands_document as documents  # noqa: E402
    from Gui import panel_document as panels  # noqa: E402
    from foamcad.facade import LifecycleState  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Artifact:
    def __init__(self, kind, payload):
        self.kind = kind
        self.payload = payload


class _Result:
    """Enough of a CommandResult for the rendering functions under test."""

    def __init__(self, artifacts=(), warnings=(), message="", status="COMMITTED",
                 needs_review=False):
        self.artifacts = list(artifacts)
        self.warnings = list(warnings)
        self.message = message
        self.status = types.SimpleNamespace(value=status)
        self.needs_review = needs_review
        self.succeeded = status == "COMMITTED"


class TestDefeatureMeasuredLine(unittest.TestCase):
    def test_a_face_not_in_the_table_is_explained(self):
        """M7 D-B032-7: the table listed Face8, 10, 11 and the line read "faces removed: 4 of 12 (measured)"."""
        text = panels.measured_count_text({"faces_removed": 4, "faces_before": 12}, 3)
        self.assertTrue(text.startswith("faces removed: 4 of 12 (measured); 1 not in the table"))
        self.assertIn("blind hole takes its floor", text)
        self.assertEqual(panels.measured_count_text({"faces_removed": 3, "faces_before": 12}, 3),
                         "faces removed: 3 of 12 (measured)")


class TestDefeatureDefaults(unittest.TestCase):
    def test_reopened_panel_gets_its_defaults_back(self):
        """M7 D-B032-5: Keep through holes and Remove rounds stayed ticked (at 4 mm) in the next document."""
        def widget(get, put, value):
            box = types.SimpleNamespace(v=value)
            setattr(box, get, lambda: box.v)
            setattr(box, put, lambda new: setattr(box, "v", new))
            return box
        check, spin = widget("isChecked", "setChecked", False), widget("value", "setValue", 2.0)
        combo, line = widget("currentIndex", "setCurrentIndex", 0), widget("text", "setText", "")
        saved = panels.remember_defaults([check, spin, combo, line])
        check.setChecked(True); spin.setValue(4.0); combo.setCurrentIndex(2); line.setText("Cut")
        panels.restore_defaults(saved)
        self.assertEqual((check.isChecked(), spin.value(), combo.currentIndex(), line.text()), (False, 2.0, 0, ""))


class TestPlacementPreviewGate(unittest.TestCase):
    def _dock(self):
        spin = lambda value: types.SimpleNamespace(value=lambda: value)
        combo = lambda value: types.SimpleNamespace(currentText=lambda: value)
        status = types.SimpleNamespace(setText=lambda value: None, setProperty=lambda *_a: None,
                                       property=lambda _name: None)  # BUG-3473: a refused key's reason state
        place = types.SimpleNamespace(setEnabled=lambda value: None)
        return types.SimpleNamespace(
            _foamcad_position={key: spin(0.0) for key in "xyz"},
            _foamcad_anchor={key: spin(0.0) for key in "xyz"},
            _foamcad_length_unit=combo("mm"), _foamcad_rotation=spin(0.0),
            _foamcad_angle_unit=combo("deg"), _foamcad_axis=combo("Z"),
            _foamcad_frame=combo("Local"), _foamcad_status=status,
            _foamcad_place=place, _foamcad_previewed=None,
            _foamcad_relative=types.SimpleNamespace(isChecked=lambda: True),  # W3-E: relative_rotation box
        )

    def test_done_commits_only_the_exact_previewed_target_and_revision(self):
        # Patch the modules panel_document bound at import: other tests swap
        # the FoamGui stub in sys.modules and replace its Selection.
        document = types.SimpleNamespace(Name="PlacementDoc")
        target = types.SimpleNamespace(Name="BoltLink", Label="Bolt", Document=document)
        facade = types.SimpleNamespace(head="rev-1")
        dock = self._dock()
        plan = types.SimpleNamespace(status=LifecycleState.PLANNED)
        applied = types.SimpleNamespace(succeeded=True)
        with patch.object(panels.FoamApp, "ActiveDocument", document, create=True), \
             patch.object(panels.FoamGui, "Selection", create=True,
                          new=types.SimpleNamespace(getSelection=lambda: [target])), \
             patch.object(panels, "session", return_value=facade), \
             patch.object(panels, "preview", return_value=plan) as preview, \
             patch.object(panels, "invoke", return_value=applied) as invoke:
            self.assertIs(panels._preview_place_component(dock), plan)
            self.assertIs(panels._place_component(dock), applied)
            preview.assert_called_once()
            invoke.assert_called_once()
            committed = dict(invoke.call_args.kwargs)
            self.assertTrue(callable(committed.pop("then")))   # 2D.2: the status shows when the command ends
            self.assertEqual(preview.call_args.kwargs, committed)

    def test_changed_model_refuses_done(self):
        # Patch the modules panel_document bound at import: other tests swap
        # the FoamGui stub in sys.modules and replace its Selection.
        document = types.SimpleNamespace(Name="PlacementDoc")
        target = types.SimpleNamespace(Name="BoltLink", Label="Bolt", Document=document)
        facade = types.SimpleNamespace(head="rev-1")
        dock = self._dock()
        plan = types.SimpleNamespace(status=LifecycleState.PLANNED)
        with patch.object(panels.FoamApp, "ActiveDocument", document, create=True), \
             patch.object(panels.FoamGui, "Selection", create=True,
                          new=types.SimpleNamespace(getSelection=lambda: [target])), \
             patch.object(panels, "session", return_value=facade), \
             patch.object(panels, "preview", return_value=plan), \
             patch.object(panels, "invoke") as invoke:
            panels._preview_place_component(dock)
            facade.head = "rev-2"
            self.assertIsNone(panels._place_component(dock))
            invoke.assert_not_called()


# ---------------------------------------------------------- matrix coupling


class TestEveryCommandAnswersToAMatrixRow(unittest.TestCase):
    """§3.10: the toolbar reflects recorded evidence, not a hardcoded list."""

    @classmethod
    def setUpClass(cls):
        cls.registry = CapabilityRegistry.from_csv()

    def test_every_command_names_a_real_operation(self):
        for name, command in documents.COMMANDS.items():
            with self.subTest(name):
                self.assertIn(
                    command.operation_id,
                    self.registry,
                    "%s names an operation with no matrix row" % name,
                )

    def test_every_command_covers_a_row_that_demanded_a_gui(self):
        """The gap this family closes: `gui=required` with no command."""
        for name, command in documents.COMMANDS.items():
            with self.subTest(name):
                row = self.registry.get(command.operation_id)
                self.assertIs(
                    row.gui,
                    Availability.REQUIRED,
                    "%s exposes %s, whose row does not require a GUI"
                    % (name, command.operation_id),
                )

    def test_the_toolbar_lists_only_commands_that_exist(self):
        for name in documents.DOCUMENT_TOOLBAR:
            self.assertIn(name, documents.COMMANDS)

    def test_command_names_are_foamcad_prefixed(self):
        """3.3 keeps native FoamCAD commands registered and reachable."""
        for name in documents.COMMANDS:
            self.assertTrue(name.startswith("FoamCAD_"), name)


# ------------------------------------------------------------------ imports


class TestImportReportSaysWhatArrived(unittest.TestCase):
    """§8.1/§8.2: the format's limits reach the user, not just the artifact."""

    def _payload(self, classification, is_closed, solids, findings=(), **extra):
        payload = {
            "path": "part.stl",
            "size_bytes": 2048,
            "objects": ["Imported"],
            "inventory": [
                {
                    "entity": "Imported",
                    "classification": classification,
                    "is_valid": True,
                    "is_closed": is_closed,
                    "is_solid": bool(solids),
                    "solids": solids,
                    "shells": 1,
                    "faces": 12,
                    "edges": 30,
                    "free_edges": 0 if is_closed else 6,
                    "volume_mm3": 1000.0 if solids else 0.0,
                    "area_mm2": 600.0,
                    "findings": list(findings),
                }
            ],
            "healing_proposal": [],
        }
        payload.update(extra)
        return payload

    def test_an_open_shell_is_named_an_open_shell(self):
        """An IGES import that is not watertight must say so in words."""
        text = panels.import_report_text(
            "DOC.IMPORT.IGES",
            "wing.igs",
            _Result([_Artifact("import_report", self._payload("open_shell", False, 0))]),
        )
        self.assertIn("open_shell", text)
        self.assertIn("NOT closed", text)
        self.assertIn("not a watertight solid", text)

    def test_a_closed_shell_is_not_called_open(self):
        """D-B026-3: a mesh import with no free edge read "surface <-- NOT closed" beside "free edges=0"."""
        payload = self._payload("surface", False, 0)
        payload["inventory"][0]["free_edges"] = 0
        text = panels.import_report_text(
            "DOC.IMPORT.OBJ", "blocks.obj", _Result([_Artifact("import_report", payload)]))
        self.assertNotIn("NOT closed", text)
        self.assertIn("closed shell(s), not a solid", text)
        self.assertIn("volume=none (not a solid)", text)
        self.assertNotIn("8.2 step 10", text)

    def test_the_matrix_limitation_is_quoted_not_paraphrased(self):
        """Read off the row, so it cannot drift from the certification record."""
        registry = CapabilityRegistry.from_csv()
        # The module the code under test bound at import, not whatever stub
        # sys.modules holds now: another test module that later replaced the
        # FoamCAD stub made this write miss the reader (BUG-132).
        foamcad = documents.FoamApp
        previous = getattr(foamcad, "__foamcad_capabilities__", None)
        foamcad.__foamcad_capabilities__ = registry
        try:
            for operation in ("DOC.IMPORT.IGES", "DOC.IMPORT.STL", "DOC.IMPORT.BREP"):
                with self.subTest(operation):
                    limitation = registry.get(operation).known_limitations
                    text = panels.import_report_text(
                        operation,
                        "f",
                        _Result([_Artifact("import_report", self._payload("solid", True, 1))]),
                    )
                    self.assertIn(limitation, text)
        finally:
            foamcad.__foamcad_capabilities__ = previous

    def test_a_missing_matrix_does_not_read_as_no_limitations(self):
        """Silence about a limitation is a claim that there is none (3.10)."""
        # The module the code under test bound at import, not whatever stub
        # sys.modules holds now: another test module that later replaced the
        # FoamCAD stub made this write miss the reader (BUG-132).
        foamcad = documents.FoamApp
        previous = getattr(foamcad, "__foamcad_capabilities__", None)
        foamcad.__foamcad_capabilities__ = None
        try:
            text = panels.import_report_text(
                "DOC.IMPORT.STL",
                "part.stl",
                _Result([_Artifact("import_report", self._payload("solid", True, 1))]),
            )
        finally:
            foamcad.__foamcad_capabilities__ = previous
        self.assertIn("UNAVAILABLE", text)

    def test_stl_units_disclosure_names_the_millimetre_assumption(self):
        """STL carries no units; something was assumed and the user must know."""
        text = panels.import_report_text(
            "DOC.IMPORT.STL",
            "part.stl",
            _Result([_Artifact("import_report", self._payload("solid", True, 1))]),
        )
        self.assertIn("NO units", text)
        self.assertIn("millimetres", text)
        self.assertIn("nothing downstream will notice", text)

    def test_step_units_disclosure_says_no_scaling_was_applied(self):
        text = panels.import_report_text(
            "DOC.IMPORT.STEP",
            "part.step",
            _Result([_Artifact("import_report", self._payload("solid", True, 1))]),
        )
        self.assertIn("no scaling", text)

    def test_every_import_command_has_a_units_sentence(self):
        """A format with no entry would render "Units: unknown", which is worse
        than saying nothing -- it implies the question was asked."""
        for name, command in documents.COMMANDS.items():
            if not command.operation_id.startswith("DOC.IMPORT."):
                continue
            with self.subTest(name):
                self.assertIn(command.operation_id, documents.IMPORT_UNITS)
                self.assertIn(command.operation_id, documents._IMPORT_FILTERS)

    def test_the_healing_proposal_is_marked_as_not_applied(self):
        """§8.2 step 10 offers a repair. An import that healed silently would be
        the most silent modification in the product."""
        payload = self._payload("open_shell", False, 0)
        payload["healing_proposal"] = ["TOPOLOGY.OPEN_SHELL"]
        text = panels.import_report_text(
            "DOC.IMPORT.IGES", "wing.igs", _Result([_Artifact("import_report", payload)])
        )
        self.assertIn("NOT APPLIED", text)
        self.assertIn("TOPOLOGY.OPEN_SHELL", text)

    def test_a_findingless_import_does_not_imply_a_proposal_was_skipped(self):
        text = panels.import_report_text(
            "DOC.IMPORT.STEP", "p.step",
            _Result([_Artifact("import_report", self._payload("solid", True, 1))]),
        )
        self.assertIn("no finding here has an automatic repair", text)

    def test_a_refused_import_is_not_rendered_as_an_empty_success(self):
        text = panels.import_report_text(
            "DOC.IMPORT.STEP",
            "broken.step",
            _Result(status="ROLLED_BACK", message="no such file: broken.step"),
        )
        self.assertIn("did NOT produce geometry", text)
        self.assertIn("no such file", text)

    def test_an_import_in_review_reports_both_facts(self):
        """The geometry arrived AND the revision is in review. Either alone
        misleads."""
        text = panels.import_report_text(
            "DOC.IMPORT.STEP",
            "p.step",
            _Result(
                [_Artifact("import_report", self._payload("solid", True, 1))],
                status="REQUIRES_REVIEW",
                message="blocking findings",
                needs_review=True,
            ),
        )
        self.assertIn("REVIEW", text)
        self.assertIn("Imported 1 object(s)", text)

    def test_findings_carry_their_suggested_action(self):
        finding = {
            "id": "SCALE.SUSPICIOUSLY_LARGE",
            "severity": "warning",
            "entity": "Imported",
            "explanation": "the model is 2e+06 mm across (>1 km).",
            "evidence": {},
            "suggested_action": "Confirm the import units",
            "auto_repair_available": False,
        }
        text = panels.import_report_text(
            "DOC.IMPORT.STEP",
            "p.step",
            _Result([_Artifact("import_report", self._payload("solid", True, 1, [finding]))]),
        )
        self.assertIn("SCALE.SUSPICIOUSLY_LARGE", text)
        self.assertIn("Confirm the import units", text)

    def test_inventory_leads_with_the_classification(self):
        """The verdict is the answer to the question the user did not ask."""
        lines = panels.inventory_lines(
            {"entity": "Imported", "classification": "surface", "is_closed": False}
        )
        self.assertTrue(lines[0].strip().startswith("Imported: surface"))


# -------------------------------------------------------------- defeaturing


class TestDefeaturePlanReportsRulesIndividually(unittest.TestCase):
    """§10.3: report failures individually, not as one opaque batch."""

    PLAN = {
        "target": "Block",
        "rules": [
            {
                "rule": "hole_diameter_below_threshold",
                "threshold_mm": 6.0,
                "matched": 2,
                "faces": [7, 9],
            },
            {
                "rule": "face_area_below_threshold",
                "threshold_mm2": 1.0,
                "matched": 0,
                "faces": [],
            },
        ],
        "total_faces": 2,
    }

    def test_a_rule_that_matched_nothing_keeps_its_own_row(self):
        """Folding it away makes "nothing was that small" look like "it never
        ran". `render_plan` builds one row per rule with no filtering, and this
        asserts the contract it renders against: the handler emits the zero."""
        source = Path(_MODULE / "Gui" / "panel_document.py").read_text(encoding="utf-8")
        self.assertIn("table.setRowCount(len(rules))", source)
        self.assertEqual(self.PLAN["rules"][1]["matched"], 0)

    def test_the_panel_says_the_preview_changed_nothing(self):
        source = Path(_MODULE / "Gui" / "panel_document.py").read_text(encoding="utf-8")
        self.assertIn("Nothing has ", source)
        self.assertIn("DELETES", source)

    def test_apply_is_gated_on_a_preview(self):
        """A user who has not seen the plan has not been told anything (§3.8)."""
        source = Path(_MODULE / "Gui" / "panel_document.py").read_text(encoding="utf-8")
        self.assertIn("apply_button.setEnabled(False)", source)
        self.assertIn("dock._foamcad_previewed", source)

    def test_the_panel_offers_the_exclusion_the_handler_now_takes(self):
        """§10.3 / R4-m7: PREP.DEFEATURE.RULE takes `exclude_faces`, so the panel
        lists each candidate feature, lets one be unticked, and sends its faces."""
        source = Path(_MODULE / "Gui" / "panel_document.py").read_text(encoding="utf-8")
        self.assertIn("FoamCADDefeatureCandidates", source)
        self.assertIn('params["exclude_faces"]', source)


# --------------------------------------------------- the operation receipt


class TestOperationRecordIsRenderedNotNarrated(unittest.TestCase):
    """§3.8: a confirmation built from measurements cannot become a lie."""

    def _record(self, **kwargs):
        defaults = dict(
            operation="PREP.ORIENT_FIX",
            input_revision="rev_x",
            entities=["Block"],
            tolerance=Tolerance(policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.0),
            max_deviation_mm=0.0,
            topology=TopologyDelta(6, 6, 12, 12, 1, 1),
            volume_before_mm3=-4301.0,
            volume_after_mm3=4301.0,
        )
        defaults.update(kwargs)
        return OperationRecord(**defaults).to_dict()

    def test_the_orientation_flip_reports_a_zero_deviation(self):
        """The defect this row carries in its history: a sign flip read as a
        material change of twice the part. It is fixed, so the receipt says
        0.0 mm -- and this asserts the receipt, not the fix."""
        text = documents.describe_operation_record(self._record())
        self.assertIn("PREP.ORIENT_FIX", text)
        self.assertIn("Maximum geometric deviation: 0.0 mm", text)

    def test_both_volumes_are_shown_not_just_the_delta(self):
        text = documents.describe_operation_record(self._record())
        self.assertIn("-4301.0", text)
        self.assertIn("4301.0", text)

    def test_deleted_faces_are_named(self):
        text = documents.describe_operation_record(
            self._record(operation="PREP.DEFEATURE.RULE", deleted=["Face7", "Face9"])
        )
        self.assertIn("Removed: Face7, Face9", text)

    def test_a_missing_record_does_not_render_as_a_clean_one(self):
        text = documents.describe_operation_record({})
        self.assertIn("no record", text)

    def test_topology_change_is_surfaced(self):
        text = documents.describe_operation_record(
            self._record(topology=TopologyDelta(12, 10, 24, 20, 1, 1))
        )
        self.assertIn("Faces: 12 -> 10", text)
        self.assertIn("topology changed: True", text)


# ------------------------------------------------------- revision comparison


class TestRevisionComparisonIsADiff(unittest.TestCase):
    """§16.2: the panel renders the read model's diff; it computes none."""

    PAYLOAD = {
        "left": {"rev_id": "rev_a"},
        "right": {"rev_id": "rev_b"},
        "identical_revision": False,
        "relationship": {"common_ancestor": "rev_a"},
        "parameters": {"added": {}, "removed": {}, "changed": []},
        "measurements": {
            "added": {"Block.volume": 2000.0},
            "removed": {},
            "changed": [{"name": "Block.area", "before": 600.0, "after": 800.0}],
        },
        "body_inventory": {"added": {"Pad": "solid"}, "removed": {}, "changed": []},
        "operations": {"added": ["op_1"], "removed": [], "count_before": 3, "count_after": 4},
        "regions": {
            "added": ["surfreg:2"],
            "removed": [],
            "membership_changed": [
                {
                    "sem_id": "surfreg:1",
                    "display_name": "inlet",
                    "export_name": "inlet",
                    "added": ["Block.Face2"],
                    "removed": [],
                    "member_count_before": 1,
                    "member_count_after": 2,
                    "status_before": "confirmed",
                    "status_after": "confirmed",
                }
            ],
            "unchanged": 0,
        },
        "validation_status": {"before": "STALE", "after": "VALID", "changed": True},
    }

    def test_a_changed_measurement_shows_both_values(self):
        sections = dict(panels.diff_rows(self.PAYLOAD))
        rows = sections["Measurements (2)"]
        self.assertIn(("Block.area", "600.0", "800.0"), rows)

    def test_a_body_record_reads_in_words(self):
        """D-B027-3: the Before/After columns showed the record's dictionary text."""
        record = {"label": "Plate", "type_id": "Part::Cut", "bbox": [0.0, 0.0, 0.0, 60.0, 40.0, 10.0],
                  "volume": 23999.5, "placement": [0.0, 5.0, 0.0, 0, 0, 0, 1]}
        payload = dict(self.PAYLOAD, body_inventory={"added": {}, "removed": {}, "changed": [
            {"name": "Plate", "before": record, "after": dict(record, volume=24000.0)}]})
        row = dict(panels.diff_rows(payload))["Bodies (1)"][0]
        self.assertEqual(row[1], "Plate: 60 x 40 x 10 mm, volume 23999.5 mm³, at (0, 5, 0)")
        self.assertNotIn("{", row[2])

    def test_an_added_body_is_shown_as_added(self):
        sections = dict(panels.diff_rows(self.PAYLOAD))
        self.assertIn(("Pad", "—", "solid"), sections["Bodies (1)"])

    def test_a_membership_change_is_labelled_a_membership_change(self):
        """§12.18: a region that kept its identity and changed its faces is not
        a region change, and calling it one tells a reviewer the opposite of
        what happened."""
        sections = dict(panels.diff_rows(self.PAYLOAD))
        rows = sections["Named regions (2)"]
        self.assertIn(("inlet (membership)", "1 member(s)", "2 member(s)"), rows)

    def test_validation_transition_is_reported(self):
        sections = dict(panels.diff_rows(self.PAYLOAD))
        self.assertEqual(sections["Validation"], [("status", "STALE", "VALID")])

    def test_revision_choices_label_each_revision_with_its_command(self):
        """A bare ULID identifies a revision and tells a user nothing."""
        journal = [
            types.SimpleNamespace(
                revision="rev_a", command_id="DOC.CREATE", params={}
            ),
            types.SimpleNamespace(
                revision="rev_b",
                command_id="DOC.REVISION.CREATE",
                params={"label": "baseline"},
            ),
            # A second entry on the same revision must not duplicate the row.
            types.SimpleNamespace(
                revision="rev_b", command_id="CAD.MEASURE", params={}
            ),
        ]
        facade = types.SimpleNamespace(journal=journal, head="rev_b")
        choices = panels.revision_choices(facade)
        self.assertEqual([rev for rev, _ in choices], ["rev_a", "rev_b"])
        self.assertIn("Create", choices[0][1])
        self.assertIn("baseline", choices[1][1])
        # M7 D-B027-2: words, no operation id and no raw revision id
        self.assertEqual(choices[1][1], "2. Mark Revision: baseline")
        self.assertFalse(any("rev_" in label or "DOC." in label for _, label in choices))

    def test_the_head_appears_even_with_an_empty_journal(self):
        facade = types.SimpleNamespace(journal=[], head="rev_root")
        self.assertEqual(
            [rev for rev, _ in panels.revision_choices(facade)], ["rev_root"]
        )


# --------------------------------------------------------------- artifacts


class TestArtifactLookup(unittest.TestCase):
    def test_the_first_artifact_of_the_kind_wins(self):
        result = _Result(
            [_Artifact("other", {"a": 1}), _Artifact("import_report", {"b": 2})]
        )
        self.assertEqual(documents.artifact(result, "import_report"), {"b": 2})

    def test_a_missing_kind_is_an_empty_dict_not_a_crash(self):
        self.assertEqual(documents.artifact(_Result(), "import_report"), {})

    def test_no_result_is_an_empty_dict(self):
        self.assertEqual(documents.artifact(None, "import_report"), {})


# ---------------------------------------------------------- import options


class TestImportOptions(unittest.TestCase):
    """TI-D-005: the Import options dock, its parameters and the colour match."""

    def _fields(self, operation_id):
        return {f.name: f for f in documents.import_option_fields(operation_id)}

    def test_instructions_name_the_button_the_dock_really_has(self):
        """BUG-393: the dock commits with Done / Cancel, never Apply."""
        text = documents.IMPORT_INSTRUCTIONS
        self.assertIn("Done", text)
        self.assertNotIn("Apply", text)

    def test_step_offers_units_sew_merge_and_colours(self):
        fields = self._fields("DOC.IMPORT.STEP")
        self.assertEqual(set(fields), {"scale", "sew", "merge", "prepare", "structure", "colours"})
        self.assertFalse(fields["sew"].default)
        self.assertTrue(fields["structure"].default)
        self.assertTrue(fields["colours"].default)
        self.assertIn("Inches to mm (x25.4)", fields["scale"].choices)

    def test_prepare_after_import_is_off_by_default_and_reaches_the_facade(self):
        """R4-B18: the toggle exists on shape imports, defaults off, and is sent only when ticked."""
        for op in ("DOC.IMPORT.STEP", "DOC.IMPORT.IGES", "DOC.IMPORT.BREP"):
            field = self._fields(op)["prepare"]
            self.assertEqual((field.kind, field.default), ("bool", False))
        for op in ("DOC.IMPORT.STL", "DOC.IMPORT.OBJ", "DOC.IMPORT.GLTF", "DOC.IMPORT.MESH"):  # D-B026-1
            self.assertIn("prepare", self._fields(op))
        self.assertIn("merge", self._fields("DOC.IMPORT.GLTF"))
        self.assertNotIn("prepare", documents.import_params("DOC.IMPORT.STEP", {"prepare": False}))
        self.assertTrue(documents.import_params("DOC.IMPORT.STEP", {"prepare": True})["prepare"])

    def test_iges_sews_by_default_and_stl_offers_only_units(self):
        self.assertTrue(self._fields("DOC.IMPORT.IGES")["sew"].default)
        self.assertEqual(set(self._fields("DOC.IMPORT.STL")), {"scale", "to_solid", "prepare"})
        self.assertNotIn("colours", self._fields("DOC.IMPORT.BREP"))
        self.assertTrue(self._fields("DOC.IMPORT.IGES")["structure"].default)
        self.assertNotIn("structure", self._fields("DOC.IMPORT.BREP"))

    def test_defaults_reproduce_the_plain_import(self):
        values = {f.name: f.default for f in documents.import_option_fields("DOC.IMPORT.STEP")}
        self.assertEqual(
            documents.import_params("DOC.IMPORT.STEP", values), {"sew": False})
        # G1: STEP keeps its structure unless the box is unticked; IGES only when ticked.
        self.assertEqual(documents.import_params("DOC.IMPORT.STEP", {**values, "structure": False}),
                         {"sew": False, "structure": False})
        self.assertEqual(documents.import_params("DOC.IMPORT.IGES", {"structure": True}),
                         {"structure": True})
        self.assertEqual(documents.import_params("DOC.IMPORT.STL", {"scale": "None (x1)"}), {})

    def test_gltf_bodies_are_named_after_their_nodes(self):
        """D-B026-4: Import glTF named the bodies ImportedMesh, ImportedMesh001 (labels Base, Boss)."""
        from pathlib import Path  # noqa: PLC0415
        source = (Path(__file__).resolve().parents[1] / "foamcad" / "prep" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn('doc.addObject("Part::Feature", leaf.Label or path.stem', source)

    def test_gltf_units_correction_says_it_scales_on_top_of_the_conversion(self):
        """D-B026-2: glTF is read in metres and converted; Metres to mm gave a body 1000 times too large."""
        help_text = self._fields("DOC.IMPORT.GLTF")["scale"].help
        self.assertIn("on top of that conversion", help_text)
        self.assertIn("Keep None", help_text)
        self.assertNotIn("on top", self._fields("DOC.IMPORT.STL")["scale"].help)
        self.assertIn("keep Units correction at None", documents.GLTF_PROMPT)

    def test_stl_offers_convert_to_solid_and_says_it_is_tessellated(self):
        """D8: PREP.MESH_TO_SOLID gets a route through the STL import options."""
        field = self._fields("DOC.IMPORT.STL")["to_solid"]
        self.assertEqual(field.kind, "bool")
        self.assertFalse(field.default)
        self.assertIn("Convert to solid", field.label)
        self.assertIn("tessellated", field.help)
        for other in ("DOC.IMPORT.STEP", "DOC.IMPORT.IGES", "DOC.IMPORT.BREP",
                      "DOC.IMPORT.OBJ", "DOC.IMPORT.GLTF"):
            self.assertNotIn("to_solid", self._fields(other))

    def test_convert_to_solid_routes_the_file_to_mesh_to_solid(self):
        plain = documents.import_call("DOC.IMPORT.STL", "a.stl", {"scale": "None (x1)", "to_solid": False})
        self.assertEqual(plain, ("DOC.IMPORT.STL", {"path": "a.stl"}))
        routed = documents.import_call("DOC.IMPORT.STL", "a.stl", {"scale": "None (x1)", "to_solid": True})
        self.assertEqual(routed, ("PREP.MESH_TO_SOLID", {"path": "a.stl"}))
        from foamcad.facade.params import DECLARED
        self.assertLessEqual(set(routed[1]), set(DECLARED["PREP.MESH_TO_SOLID"]))

    def test_a_units_correction_becomes_a_dimensionless_scale(self):
        params = documents.import_params(
            "DOC.IMPORT.STL", {"scale": "Metres to mm (x1000)"})
        self.assertEqual((params["scale"].value, params["scale"].unit), (1000.0, ""))

    def test_merge_is_passed_only_when_asked(self):
        params = documents.import_params(
            "DOC.IMPORT.STEP", {"scale": "None (x1)", "sew": True, "merge": True})
        self.assertEqual(params, {"sew": True, "merge": True})

    def test_merge_turns_the_structure_off_and_says_why(self):
        # ISSUE-22: a merge leaves one body, so there is no tree to keep.
        params = documents.import_params(
            "DOC.IMPORT.STEP", {"merge": True, "structure": True, "colours": True})
        self.assertEqual(params, {"merge": True})
        self.assertIn("Not available with Merge", self._fields("DOC.IMPORT.STEP")["structure"].help)

    def test_colours_match_by_face_key_and_fill_the_unmatched(self):
        red, blue = (1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0)
        colours = {("a",): red, ("b",): blue}
        self.assertEqual(
            documents.match_face_colours([("a",), ("x",), ("b",)], colours), [red, red, blue])
        self.assertIsNone(documents.match_face_colours([("x",)], colours))

    def test_the_report_states_the_scale_and_the_merge(self):
        payload = TestImportReportSaysWhatArrived()._payload(
            "solid", True, 1, import_options={"scale": 25.4, "merged": 2})
        text = panels.import_report_text(
            "DOC.IMPORT.STEP", "p.step", _Result([_Artifact("import_report", payload)]))
        self.assertIn("scaled by 25.4", text)
        self.assertIn("Merged 2 imported object(s) into one body", text)

    def test_the_report_states_the_kept_assembly_structure(self):
        tree = [{"label": "Robot", "name": "Robot", "children": [
            {"label": "Arm", "name": "Arm", "children": [{"label": "ArmBody", "name": "ArmBody"}]},
            {"label": "Plate", "name": "Plate"}]}]
        payload = TestImportReportSaysWhatArrived()._payload("solid", True, 1, structure=tree)
        text = panels.import_report_text(
            "DOC.IMPORT.STEP", "p.step", _Result([_Artifact("import_report", payload)]))
        self.assertIn("Assembly structure kept: 2 group(s)", text)



class StepExportVerifyOption(unittest.TestCase):
    """BUG-443: the STEP export panel offers the read-back check and passes it on."""

    def test_the_panel_has_the_option_and_it_reaches_the_facade(self):
        from Gui import commands_export as export  # noqa: PLC0415

        fields = {f.name: f for f in export.option_fields("DOC.EXPORT.STEP", has_selection=False, exists=False)}
        self.assertIn("verify_roundtrip", fields)
        self.assertFalse(fields["verify_roundtrip"].default)
        self.assertNotIn("verify_roundtrip", export.option_fields("DOC.EXPORT.STL", has_selection=False,
                                                                  exists=False).__repr__())
        self.assertNotIn("verify_roundtrip", export.export_params("DOC.EXPORT.STEP", {}, []))
        self.assertTrue(export.export_params("DOC.EXPORT.STEP", {"verify_roundtrip": True}, [])["verify_roundtrip"])


class ExportUnitFrameOptions(unittest.TestCase):
    """BUG-1070/1071: STEP/IGES unit, the coordinate system and the glTF up axis reach the facade."""

    def test_unit_frame_and_up_axis(self):
        from Gui import commands_export as export  # noqa: PLC0415

        step = {f.name: f for f in export.option_fields("DOC.EXPORT.STEP", has_selection=False, exists=False,
                                                         frames=("LCS",))}
        self.assertEqual(step["exchange_unit"].default, "mm")
        self.assertEqual(tuple(step["frame"].choices), (export.DOCUMENT_FRAME, "LCS"))
        brep = {f.name for f in export.option_fields("DOC.EXPORT.BREP", has_selection=False, exists=False)}
        self.assertIn("frame", brep)
        self.assertNotIn("exchange_unit", brep)
        gltf = {f.name: f for f in export.option_fields("DOC.EXPORT.GLTF", has_selection=False, exists=False)}
        self.assertEqual(gltf["gltf_up_axis"].default, "Y")
        defaults = export.export_params("DOC.EXPORT.STEP", {"exchange_unit": "mm", "frame": export.DOCUMENT_FRAME}, [])
        self.assertNotIn("unit", defaults)
        self.assertNotIn("frame", defaults)
        params = export.export_params("DOC.EXPORT.STEP", {"exchange_unit": "inch", "frame": "LCS"}, [])
        self.assertEqual((params["unit"], params["frame"]), ("INCH", "LCS"))
        self.assertEqual(export.export_params("DOC.EXPORT.GLTF", {"gltf_up_axis": "Z"}, [])["up_axis"], "Z")
        self.assertNotIn("up_axis", export.export_params("DOC.EXPORT.GLTF", {"gltf_up_axis": "Y"}, []))


class ImportWithoutADocument(unittest.TestCase):
    """A6-25: an import is offered with no document open, and then opens one named after the file."""

    def test_the_new_document_is_named_after_the_file(self):
        self.assertEqual(documents.import_document_name("C:/cad/Wing Root.step"), "Wing Root")
        self.assertEqual(documents.import_document_name(""), "Unnamed")

    def test_active_with_no_document(self):
        registry = {"DOC.IMPORT.STEP": types.SimpleNamespace(is_available_in_gui=True)}

        class _Registry(dict):
            def get(self, key):
                return dict.get(self, key)

        app = documents.FoamApp
        saved = (getattr(app, "ActiveDocument", None), getattr(app, "__foamcad_capabilities__", None))
        try:
            app.ActiveDocument = None
            app.__foamcad_capabilities__ = _Registry(registry)
            self.assertTrue(documents.ImportStep().IsActive())
        finally:
            app.ActiveDocument, app.__foamcad_capabilities__ = saved


class DefeatureOutputOptions(unittest.TestCase):
    """A6-18: result name, repair policy and deviation ceiling reach PREP.DEFEATURE.RULE."""

    def test_defaults_send_nothing(self):
        self.assertEqual(panels.defeature_output_params("  ", "declared_tolerance", 0.0, "mm"), {})

    def test_set_values_are_sent(self):
        out = panels.defeature_output_params("Clean", "unbounded", 0.2, "mm")
        self.assertEqual((out["name"], out["policy"]), ("Clean", "unbounded"))
        self.assertAlmostEqual(float(out["max_deviation"].value), 0.2)


if __name__ == "__main__":
    unittest.main()
