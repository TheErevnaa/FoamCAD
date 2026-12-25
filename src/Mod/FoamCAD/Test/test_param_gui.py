# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Parameters workspace GUI (Master Plan §5.5, FC8).

Nine `PARAM.*` rows declare `gui=required`. Until `Gui/commands_param.py` there
were no buttons behind any of them, which is §3.10's problem stated the other
way round: a matrix promising a surface that does not exist is as dishonest as
a toolbar claiming certification it does not have. These tests hold the new
surface to the three rules that make it worth having.

  * **Completeness.** Every `gui=required` PARAM row has exactly one command,
    every command names a row that exists, and every command reaches a dialog.
    A command that only exists in a dict is not a GUI.

  * **No arithmetic in the GUI.** The stored value of a parameter authored as
    `1 in` is `25.4` with `unit="in"`, so the panel must label it `mm` -- a
    factor-of-25.4 misreport that needs no arithmetic to commit. And the value
    entry must hand the unit *string* to a Quantity rather than converting it,
    which is checked twice: once on the payload, and once by grepping the
    sources for a conversion factor.

  * **The disclosures say what is true.** §14.1's driven parameters are refused
    an editor with a reason; §3.8's change summary names the binding and the
    topology declaration; `outcome_text` distinguishes a rollback from a review
    instead of collapsing both into "not ok".

Runs on a bare interpreter. `FoamCAD` and `FoamGui` are stubbed because what
is under test is the GUI's *decisions* -- which row, which unit label, which
sentence -- not Qt. The live-Qt half is `Test/param_gui_family_evidence.py`, run
through `Distribution/gui_evidence.py`.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})


def _stub_foamcad():
    """Enough FoamCAD for the GUI modules to import, and no more.

    Deliberately inert. A stub that pretended to have a document would let a
    test pass against behaviour the real application does not have.
    """
    for name in ("FoamApp", "FoamGui"):
        if name in sys.modules:
            continue
        module = types.ModuleType(name)
        module.ActiveDocument = None
        module.Console = types.SimpleNamespace(
            PrintMessage=lambda *a, **k: None,
            PrintWarning=lambda *a, **k: None,
            PrintError=lambda *a, **k: None,
            PrintLog=lambda *a, **k: None,
        )
        module.Version = lambda: ("1", "0", "0")
        module.getMainWindow = lambda: None
        module.Selection = types.SimpleNamespace(getSelection=lambda: [])
        _STUBS.stubs[name] = module


_stub_foamcad()

with _STUBS:
    from Gui import commands as gui_commands  # noqa: E402
    from Gui import commands_param as param_gui  # noqa: E402
    from Gui import panel_param  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import LifecycleState, Quantity  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

#: The family this file owns, as the matrix spells the rows.
_FAMILY = "parameters"


def _code_only(path: Path) -> str:
    """The source with comments and string literals removed.

    Several assertions below are "this text does not appear in the GUI", and
    the prose that explains *why* it must not appear would otherwise trip them.
    Tokenizing is the honest way round that: the rule is about what the module
    executes, not about what it says.
    """
    import io  # noqa: PLC0415
    import tokenize  # noqa: PLC0415

    source = path.read_text(encoding="utf-8")
    kept = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        kept.append(token.string)
    return " ".join(kept)


class _Result:
    """A CommandResult stand-in with only the surface the GUI reads."""

    def __init__(self, status, message="", warnings=(), artifacts=()):
        self.status = status
        self.message = message
        self.warnings = list(warnings)
        self.artifacts = list(artifacts)

    @property
    def succeeded(self):
        return self.status is LifecycleState.COMMITTED

    @property
    def needs_review(self):
        return self.status is LifecycleState.REQUIRES_REVIEW


class _Artifact:
    def __init__(self, kind, payload, path=None):
        self.kind = kind
        self.payload = payload
        self.path = path


#: Rows a user may run (gui=required, so a user is never gated harder than an agent) that have no
#: Parameters-panel command yet; scripts, the console and MCP reach them. Remove a row when its command lands.
#: PARAM.REGISTER.BATCH (Register Several) and PARAM.RENAME (Rename Parameter) landed in PLAN-021 3E.
_NO_COMMAND_YET: dict[str, str] = {
    # PLAN-028 PS-1: the Parameters sliders preview on the worker lane and commit one PARAM.REGENERATE; the
    # coalesced edit bracket serves scripts and MCP, which have no lane.
    "PARAM.EDIT.BEGIN": "scripts / MCP: one undo step per coalesced drag",
    "PARAM.EDIT.COMMIT": "scripts / MCP: one undo step per coalesced drag",
    "PARAM.EDIT.CANCEL": "scripts / MCP: one undo step per coalesced drag",
    "PARAM.UNBIND": "PLAN-038: a choice in the Unregister Parameter form, not a command of its own",
}


class TestEveryPromisedRowHasAButton(unittest.TestCase):
    """§3.10: the matrix and the toolbar must agree in both directions."""

    @classmethod
    def setUpClass(cls):
        cls.registry = CapabilityRegistry.from_csv()
        cls.required = sorted(
            capability.operation_id
            for capability in cls.registry
            if capability.capability_family == _FAMILY
            and capability.is_available_in_gui
            and capability.operation_id not in _NO_COMMAND_YET
        )

    def test_the_family_has_the_fifteen_rows_this_module_claims(self):
        # +PARAM.REPLACE, +PARAM.UNREGISTER (ISSUE-31), +4 PARAM.CONFIG.* (PM-5), +PARAM.STUDY.RUN (PM-9),
        # +PARAM.CONFIG.FROM_TABLE (D6 design table), +PARAM.REGISTER.BATCH, +PARAM.RENAME (PLAN-021 3E)
        self.assertEqual(len(self.required), 19, self.required)

    def test_every_gui_required_row_has_a_command(self):
        covered = {cls.operation_id for cls in param_gui.COMMANDS.values()}
        self.assertEqual(
            sorted(set(self.required) - covered),
            [],
            "matrix rows promising a GUI with no command behind them",
        )

    def test_the_rows_without_a_command_still_have_none(self):
        covered = {cls.operation_id for cls in param_gui.COMMANDS.values()}
        self.assertEqual(sorted(set(_NO_COMMAND_YET) & covered), [], "the command landed: drop it from _NO_COMMAND_YET")
        for op in _NO_COMMAND_YET:
            self.assertIn(op, self.registry)

    def test_every_command_names_a_row_that_exists(self):
        for name, cls in param_gui.COMMANDS.items():
            with self.subTest(command=name):
                self.assertIn(
                    cls.operation_id,
                    self.registry,
                    "a button must route to a committed Facade command (§3.5)",
                )

    def test_command_names_do_not_collide_with_the_curated_set(self):
        clashes = sorted(set(param_gui.COMMANDS) & set(gui_commands.COMMANDS))
        self.assertEqual(clashes, [], "a family may not shadow a curated command")

    def test_command_names_are_foamcad_prefixed(self):
        for name in param_gui.COMMANDS:
            self.assertTrue(name.startswith("FoamCAD_"), name)

    def test_the_toolbar_only_names_commands_that_exist(self):
        for name in param_gui.PARAMETERS_TOOLBAR:
            self.assertIn(name, param_gui.COMMANDS, name)

    def test_the_toolbar_carries_the_whole_family(self):
        self.assertEqual(
            sorted(param_gui.PARAMETERS_TOOLBAR), sorted(param_gui.COMMANDS)
        )

    def test_every_command_reaches_a_dialog(self):
        """A command that only exists in a dict is not a GUI."""
        available = panel_param.entry_points()
        for name, cls in param_gui.COMMANDS.items():
            with self.subTest(command=name):
                self.assertIn(cls.entry_point, available)


class TestTheGuiDoesNoUnitArithmetic(unittest.TestCase):
    """A millimetre becoming a metre is how a plausible wrong answer ships."""

    def test_a_stored_value_is_labelled_with_the_unit_it_is_stored_in(self):
        """The 25.4 trap: `unit` is what was authored, `value` is canonical."""
        row = {"dimension": "length", "unit": "in", "value": 25.4}
        self.assertEqual(param_gui.canonical_unit(row), "mm")

    def test_angles_and_scalars_have_canonical_units_too(self):
        self.assertEqual(
            param_gui.canonical_unit({"dimension": "angle", "unit": "rad"}), "deg"
        )
        self.assertEqual(param_gui.canonical_unit({"dimension": "scalar"}), "")
        self.assertEqual(param_gui.canonical_unit({}), "")

    def test_entry_opens_on_the_canonical_unit(self):
        offered = param_gui.units_for({"dimension": "length", "unit": "in"})
        self.assertEqual(offered[0], "mm")
        self.assertIn("in", offered)

    def test_a_dimensional_value_rides_in_a_quantity_unconverted(self):
        row = {"type": "continuous", "dimension": "length", "unit": "in"}
        payload = param_gui.value_payload(row, 1.0, "in")
        self.assertIsInstance(payload, Quantity)
        # 1.0, not 25.4: the conversion belongs to foamcad.cad.units, and a
        # panel that did it here is how a millimetre becomes a metre.
        self.assertEqual(payload.value, 1.0)
        self.assertEqual(payload.unit, "in")

    def test_counts_flags_and_categories_are_not_quantities(self):
        self.assertIs(param_gui.value_payload({"type": "boolean"}, 1), True)
        self.assertEqual(param_gui.value_payload({"type": "integer"}, 3), 3)
        self.assertEqual(param_gui.value_payload({"type": "categorical"}, "a"), "a")

    def test_a_typed_cell_value_rides_unconverted(self):
        """TI-F-018: the table cell is the entry field; no arithmetic there."""
        row = {"type": "continuous", "dimension": "length", "unit": "in"}
        payload, display = param_gui.cell_value(row, "2 in")
        self.assertEqual((payload.value, payload.unit), (2.0, "in"))
        self.assertEqual(display, "2 in")
        payload, display = param_gui.cell_value(row, "70")
        self.assertEqual((payload.value, payload.unit), (70.0, "mm"))
        self.assertEqual(display, "70 mm")

    def test_a_typed_cell_value_is_refused_with_a_reason(self):
        row = {"type": "continuous", "dimension": "length", "unit": "mm"}
        for text in ("", "70 kg", "seventy", "1 2 3"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                param_gui.cell_value(row, text)
        with self.assertRaises(ValueError):
            param_gui.cell_value({"type": "integer"}, "2.5")
        with self.assertRaises(ValueError):
            param_gui.cell_value({"type": "categorical", "choices": ["a", "b"]}, "c")

    def test_typed_counts_flags_and_categories(self):
        self.assertEqual(param_gui.cell_value({"type": "integer"}, "3"), (3, "3"))
        self.assertEqual(param_gui.cell_value({"type": "boolean"}, "yes"), (True, "True"))
        self.assertEqual(param_gui.cell_value({"type": "boolean"}, "0"), (False, "False"))
        self.assertEqual(
            param_gui.cell_value({"type": "categorical", "choices": ["a", "b"]}, "b"),
            ("b", "b"),
        )

    def test_set_and_variant_open_the_panel_flow(self):
        """TI-F-018: one panel, not a Set dialog and a Variant dialog."""
        available = panel_param.entry_points()
        self.assertIs(available["set_value"], panel_param.edit_values)
        self.assertIs(available["regenerate"], panel_param.edit_values)

    def test_no_conversion_factor_is_written_into_the_gui_sources(self):
        """Grep the *code*, because a helper is easy to add and easy to forget.

        Every factor here is a value in `foamcad.cad.units`' tables. One of
        them appearing in executable GUI code means the panel converted
        something. Comments and docstrings are stripped first: this file's own
        prose explains the 25.4 trap at length, and a check that could not
        survive being described is not a check worth having.
        """
        factors = ("25.4", "304.8", "57.2957", "0.0254", "1000.0")
        for name in ("commands_param.py", "panel_param.py"):
            code = _code_only(_MODULE / "Gui" / name)
            for factor in factors:
                with self.subTest(source=name, factor=factor):
                    self.assertNotIn(
                        factor, code, "the GUI must not convert units (Contract A.3)"
                    )


class TestDrivenParametersAreNotEditable(unittest.TestCase):
    """§14.1: an expression-driven parameter is unsafe to edit directly."""

    def test_a_formula_makes_a_parameter_read_only(self):
        editable, reason = param_gui.editability(
            {"display_name": "Height", "formula": "width * 2"}
        )
        self.assertFalse(editable)
        self.assertIn("width * 2", reason)
        self.assertIn("§14.1", reason)

    def test_a_plain_parameter_is_editable(self):
        editable, reason = param_gui.editability({"display_name": "Width"})
        self.assertTrue(editable)
        self.assertEqual(reason, "")


class TestTheChangeDisclosure(unittest.TestCase):
    """§3.8: the user must know what will change, before it changes."""

    ROWS = [
        {
            "display_name": "Length",
            "export_name": "length",
            "value": 40.0,
            "dimension": "length",
            "unit": "mm",
            "may_change_topology": True,
            "may_invalidate_names": True,
            "requires_remeshing": True,
            "binding": {
                "kind": "property",
                "object_name": "Box",
                "target": "Length",
            },
        },
        {
            "display_name": "Twice length",
            "export_name": "twice",
            "formula": "length * 2",
            "value": 80.0,
            "dimension": "length",
            "binding": {"kind": "none", "object_name": "", "target": ""},
        },
    ]

    def _lines(self):
        return param_gui.change_disclosure(self.ROWS, {"length": "1 in"})

    def test_it_names_the_document_property_that_will_be_written(self):
        self.assertTrue(
            any("Box.Length" in line for line in self._lines()), self._lines()
        )

    def test_it_shows_both_units_because_they_differ(self):
        """"40.0 -> 1.0" would mislead more than saying nothing."""
        head = self._lines()[0]
        self.assertIn("40.0 mm", head)
        self.assertIn("1 in", head)

    def test_it_repeats_the_topology_declaration(self):
        joined = "\n".join(self._lines())
        self.assertIn("topology", joined)
        self.assertIn("§12.15", joined)

    def test_it_names_the_formulas_that_will_be_re_evaluated(self):
        self.assertTrue(
            any("Twice length" in line for line in self._lines()), self._lines()
        )

    def test_an_unbound_parameter_is_reported_as_unbound(self):
        self.assertEqual(param_gui.binding_summary(self.ROWS[1]), "unbound")


class TestTheComparisonRendering(unittest.TestCase):
    """§3.8's before/after measurement, formatted -- never recomputed."""

    PAYLOAD = {
        "objects": {
            "Box": {
                "status": "changed",
                "volume_delta_mm3": 1200.0,
                "area_delta_mm2": 240.0,
                "face_delta": 2,
                "topology_changed": True,
            },
            "Gone": {"status": "deleted"},
        },
        "regions": {
            "sem:surface:1": {
                "member_delta": -1,
                "area_delta_mm2": -50.0,
                "review_state": "pending_review",
            }
        },
    }

    def test_a_topology_change_is_called_out(self):
        joined = "\n".join(param_gui.comparison_lines(self.PAYLOAD))
        self.assertIn("TOPOLOGY CHANGED", joined)

    def test_deleted_objects_and_region_drift_both_appear(self):
        joined = "\n".join(param_gui.comparison_lines(self.PAYLOAD))
        self.assertIn("Gone: deleted", joined)
        self.assertIn("sem:surface:1", joined)
        self.assertIn("pending_review", joined)

    def test_no_difference_is_said_rather_than_shown_as_an_empty_panel(self):
        self.assertEqual(
            param_gui.comparison_lines({"objects": {}, "regions": {}}),
            ["no measurable difference"],
        )


class TestTheOutcomeIsNotCollapsedToABoolean(unittest.TestCase):
    """A revision that entered review is not a revision that committed."""

    def test_committed(self):
        self.assertEqual(
            param_gui.outcome_text(_Result(LifecycleState.COMMITTED)), "committed"
        )

    def test_review_is_distinguished_from_rollback(self):
        review = param_gui.outcome_text(
            _Result(LifecycleState.REQUIRES_REVIEW, "1 blocking finding")
        )
        rollback = param_gui.outcome_text(
            _Result(LifecycleState.ROLLED_BACK, "no property 'Nope'")
        )
        self.assertIn("requires review", review)
        self.assertNotIn("requires review", rollback)
        self.assertIn("no property", rollback)

    def test_no_document_is_its_own_answer(self):
        self.assertEqual(param_gui.outcome_text(None), "no active document")

    def test_artifacts_are_found_by_kind_not_by_index(self):
        result = _Result(
            LifecycleState.COMMITTED,
            artifacts=[_Artifact("noise", {"a": 1}), _Artifact("design_point", {"b": 2})],
        )
        self.assertEqual(
            param_gui.artifact_payload(result, "design_point"), {"b": 2}
        )
        self.assertIsNone(param_gui.artifact_payload(result, "absent"))


class TestTheBindRefusalIsPutInFrontOfTheUser(unittest.TestCase):
    """The §14.4 row's whole value is that the refusal arrives at bind time.

    A study binds once and sweeps for hours. `_verify_binding` refuses a target
    that is not there *now* rather than at design point 1 of 200 -- and a
    refusal printed to a console nobody is watching costs those hours anyway.
    So the GUI's job is to be modal about it, and that is what is asserted
    here: the message reaches a critical dialog, carrying the Facade's own
    words.
    """

    def setUp(self):
        self.shown = []
        self._real_tell = panel_param._tell
        self._real_tell_inline = panel_param._tell_inline
        self._real_status = panel_param._status
        panel_param._tell = lambda title, text, detail="", icon="information": (
            self.shown.append((title, text, detail, icon))
        )
        # PLAN-024 W3-H: a successful bind's note goes to the panel's result line (no modal); a refusal stays modal
        panel_param._tell_inline = panel_param._tell
        panel_param._status = lambda text: None

    def tearDown(self):
        panel_param._tell = self._real_tell
        panel_param._tell_inline = self._real_tell_inline
        panel_param._status = self._real_status

    def test_a_refused_binding_is_modal_and_critical(self):
        message = (
            "PARAM.BIND.DIRECT_EDIT: Pull has no property 'Distanse'. A binding "
            "to a property that does not exist fails at the first regeneration, "
            "not here."
        )
        panel_param._report_bind(
            "direct_edit",
            "PARAM.BIND.DIRECT_EDIT",
            _Result(LifecycleState.ROLLED_BACK, message),
        )
        self.assertEqual(len(self.shown), 1)
        title, text, detail, icon = self.shown[0]
        self.assertEqual(icon, "critical")
        self.assertIn("refused", title.lower())
        self.assertEqual(text, message, "the Facade's words, not a paraphrase")
        self.assertIn("bind time", detail)
        self.assertIn("untouched", detail)

    def test_every_binding_kind_refuses_visibly(self):
        for kind in ("property", "sketch", "spreadsheet", "direct_edit"):
            with self.subTest(kind=kind):
                self.shown.clear()
                panel_param._report_bind(
                    kind, "PARAM.BIND.X", _Result(LifecycleState.ROLLED_BACK, "no")
                )
                self.assertEqual([s[3] for s in self.shown], ["critical"])

    def test_a_successful_direct_edit_bind_still_says_it_is_not_cad_intent(self):
        """§14.4: the user must not believe they recovered design intent."""
        panel_param._report_bind(
            "direct_edit", "PARAM.BIND.DIRECT_EDIT", _Result(LifecycleState.COMMITTED)
        )
        self.assertEqual(len(self.shown), 1)
        _title, text, _detail, icon = self.shown[0]
        self.assertEqual(icon, "warning")
        self.assertIn("not recovered CAD intent", text)
        self.assertIn("not for an unattended sweep", text)  # D-B058-5: said in words, not the review_required flag

    def test_a_successful_property_bind_does_not_nag(self):
        panel_param._report_bind(
            "property", "PARAM.BIND.PROPERTY", _Result(LifecycleState.COMMITTED)
        )
        self.assertEqual(self.shown, [])


class TestTheAutomationSafetyDisclosure(unittest.TestCase):
    """§3.10 applies to automation safety, not only to certification.

    `PARAM.BIND.DIRECT_EDIT` is `review_required`: certified for a human at a
    GUI, not for an unattended sweep. The tooltip says so in the registry's own
    words rather than a paraphrase that can drift out of step with it.
    """

    def test_the_review_required_row_is_the_one_that_is_disclosed(self):
        registry = CapabilityRegistry.from_csv()
        not_safe = sorted(
            capability.operation_id
            for capability in registry
            if capability.capability_family == _FAMILY
            and not capability.is_automation_safe
        )
        self.assertEqual(not_safe, ["PARAM.BIND.DIRECT_EDIT"])

    def test_the_disclosure_comes_from_the_registry(self):
        registry = CapabilityRegistry.from_csv()
        _, reason = registry.is_permitted("PARAM.BIND.DIRECT_EDIT", actor="study")
        self.assertIn("review_required", reason)

    def test_the_command_asks_the_registry_rather_than_hardcoding_a_string(self):
        source = (_MODULE / "Gui" / "commands_param.py").read_text(encoding="utf-8")
        self.assertIn("is_permitted(", source)
        self.assertIn("is_automation_safe", source)


class TestTheParameterTableIsTheFacadesOwn(unittest.TestCase):
    """§3.5/§15.9: the panel renders a read model, it does not build one."""

    def test_the_rows_come_from_the_facades_read_model(self):
        source = (_MODULE / "Gui" / "commands_param.py").read_text(encoding="utf-8")
        self.assertIn("session(document).parameters()", source)

    def test_reading_the_table_is_not_a_command(self):
        """§15.9: opening a panel must not cost a revision.

        `parameter_rows` used to be `invoke("PARAM.STUDY_CONTRACT")`, which
        branched a revision, opened a transaction, journalled an entry and
        advanced the head -- on every refresh, and on every open, because
        `show_parameters_panel` refreshes. A read model has no such cost, and
        the way to keep it that way is for the refresh path to contain no
        command at all.
        """
        source = (_MODULE / "Gui" / "commands_param.py").read_text(encoding="utf-8")
        body = source[source.index("def parameter_rows(") :]
        code = "\n".join(
            line for line in body.splitlines() if not line.strip().startswith("#")
        )
        self.assertNotIn("invoke(", code)
        self.assertNotIn("preview(", code)

    def test_the_read_model_creates_no_registry_to_answer_with(self):
        """A query with a side effect is still a side effect (§15.9).

        `param.handlers._registry` attaches a registry on first use. The read
        model must not: answering "how many parameters?" by creating the place
        parameters live would mutate the region table of every document a user
        merely looked at.
        """
        from foamcad.param.registry import REGISTRY_ATTRIBUTE, registry_of

        class _Regions:
            pass

        regions = _Regions()
        self.assertIsNone(registry_of(regions))
        self.assertFalse(hasattr(regions, REGISTRY_ATTRIBUTE))

    def test_the_gui_never_reaches_into_the_parameter_registry(self):
        for name in ("commands_param.py", "panel_param.py"):
            code = _code_only(_MODULE / "Gui" / name)
            with self.subTest(source=name):
                self.assertNotIn("__foamcad_parameters__", code)
                self.assertNotIn("ParameterRegistry", code)

    def test_the_gui_evaluates_no_expression(self):
        for name in ("commands_param.py", "panel_param.py"):
            code = _code_only(_MODULE / "Gui" / name)
            with self.subTest(source=name):
                self.assertNotIn("foamcad.param.formula", code)
                self.assertNotIn("eval (", code)


class TestPromoteBindsTheDimension(unittest.TestCase):
    """TI-F-003/TI-F-014: the bind combo offers dimensions, Distance first."""

    class _PullNode:
        PropertiesList = ["Base", "Distance", "EditKind", "Label", "Placement",
                          "Suppressed", "Targets"]
        _types = {"Base": "App::PropertyLink", "Distance": "App::PropertyDistance",
                  "EditKind": "App::PropertyString", "Label": "App::PropertyString",
                  "Placement": "App::PropertyPlacement",
                  "Suppressed": "App::PropertyBool",
                  "Targets": "App::PropertyStringList"}

        def getTypeIdOfProperty(self, name):
            return self._types[name]

    def test_distance_is_the_default_target_of_a_direct_edit(self):
        self.assertEqual(panel_param._targets_for("direct_edit", self._PullNode()),
                         ["Distance"])

    def test_internal_properties_are_not_offered(self):
        targets = panel_param._targets_for("property", self._PullNode())
        for internal in ("Base", "Placement", "Targets", "EditKind"):
            self.assertNotIn(internal, targets)

    def test_placement_coordinates_are_offered_for_a_property_binding(self):
        # BUG-037: Placement.Base.x/y/z are bindable through the dotted path;
        # BUG-059: the rotation angle too, now it is written in radians.
        targets = panel_param._targets_for("property", self._PullNode())
        self.assertEqual(targets[-4:], ["Placement.Base.x", "Placement.Base.y",
                                        "Placement.Base.z", "Placement.Rotation.Angle"])


class TestATypedValueAppliesOnEnter(unittest.TestCase):
    """A6-10: with Rebuild on Enter ticked a typed value is applied; unticked it waits for Apply Variant."""

    def test_the_step_a_typed_value_takes(self):
        self.assertEqual(panel_param.edit_commit(True, False, True), "apply")
        self.assertEqual(panel_param.edit_commit(False, False, True), "pend")
        self.assertEqual(panel_param.edit_commit(True, True, False), "refuse")
        self.assertEqual(panel_param.edit_commit(True, False, False), "none")

    def test_the_panel_has_the_box_and_queues_the_rebuild(self):
        source = Path(panel_param.__file__).read_text(encoding="utf-8")
        self.assertIn('setObjectName("FoamCADParamAutoRebuild")', source)
        self.assertIn("QtCore.QTimer.singleShot(0, apply_variant)", source)


class TestBindFromAPickedDimension(unittest.TestCase):
    """A6-11: a dimension clicked in the view fills Bind's object and target (2B pick_list.dimension_target)."""

    class _C:
        def __init__(self, name):
            self.Name = name

    def objects(self):
        sketch = types.SimpleNamespace(Name="Sketch", Constraints=[self._C("Width"), self._C("")])
        pull = types.SimpleNamespace(Name="Pull001", Distance=5.0)
        return {"Sketch": sketch, "Pull001": pull}.get

    def test_a_named_constraint_binds_by_name(self):
        self.assertEqual(panel_param.bind_target_from_pick("sketch", "Sketch.Constraint1", self.objects()),
                         ("Sketch", "Width"))
        with self.assertRaises(ValueError):
            panel_param.bind_target_from_pick("sketch", "Sketch.Constraint2", self.objects())

    def test_a_feature_dimension_binds_as_a_property(self):
        get = self.objects()
        self.assertEqual(panel_param.bind_target_from_pick("property", "Pull001.Distance", get), ("Pull001", "Distance"))
        self.assertEqual(panel_param.bind_target_from_pick("property", "Pull001", get), ("Pull001", "Distance"))
        self.assertEqual(panel_param.bind_target_from_pick("direct_edit", "Pull001", get), ("Pull001", "Distance"))

    def test_other_picks_bind_nothing(self):
        get = self.objects()
        self.assertIsNone(panel_param.bind_target_from_pick("property", "Box.Face1", get))
        self.assertIsNone(panel_param.bind_target_from_pick("property", "Sketch.Constraint1", get))
        self.assertIsNone(panel_param.bind_target_from_pick("sketch", "Pull001.Distance", get))


class TestBindUsesTheSelectedRow(unittest.TestCase):
    """A6-11: Bind binds the selected parameter row and lists objects by their labels."""

    def test_objects_are_listed_by_label(self):
        self.assertEqual(panel_param.object_label("Box001", "Wing"), "Wing (Box001)")
        self.assertEqual(panel_param.object_label("Box", "Box"), "Box")
        self.assertEqual(panel_param.object_label("Box", ""), "Box")

    def test_bind_asks_for_a_parameter_only_with_none_selected(self):
        import ast

        tree = ast.parse(Path(panel_param.__file__).read_text(encoding="utf-8"))
        bind = ast.unparse(next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_bind"))
        # PLAN-024 W3-H (BUG-2974): the selected row, else the first, is preselected in the form's Parameter combo
        # (never a dead end asking to select a row first)
        self.assertIn("build_bind_dialog(kind, row, objects, rows)", bind)
        self.assertIn("table.currentRow()", bind)
        self.assertNotIn("_choose_parameter(", bind)


class TestDefinitionFormsOpenInThePanel(unittest.TestCase):
    """A6-12: Register, Edit Definition, Unregister and Bind are forms in the Parameters panel, not modals."""

    def test_no_modal_in_the_four_flows(self):
        import ast

        tree = ast.parse(Path(panel_param.__file__).read_text(encoding="utf-8"))
        functions = {node.name: ast.unparse(node) for node in tree.body if isinstance(node, ast.FunctionDef)}
        for name in ("register_parameter", "replace_parameter", "unregister_parameter", "_bind",
                     "_selected_or_chosen"):
            with self.subTest(flow=name):
                source = functions[name]
                for banned in (".exec(", "QMessageBox", "QInputDialog", "_choose_parameter(", "_tell("):
                    self.assertNotIn(banned, source)
        for name in ("register_parameter", "replace_parameter", "unregister_parameter", "_bind"):
            with self.subTest(form=name):
                self.assertIn("show_inline(", functions[name])
        self.assertIn("then=", functions["_bind"])  # BUG-353: a successful Register continues into Bind



class TestRegeneratePendingRows(unittest.TestCase):
    """BUG-2478: a parameter set but not regenerated shows both values, the dock counts them, Revert sends one command."""

    @staticmethod
    def _row(name, value, model=None, **extra):
        row = {"export_name": name, "display_name": name, "type": "continuous", "dimension": "length",
               "value": value, "formula": ""}
        if model is not None:
            row.update(regenerate_pending=True, model_value=model)
        row.update(extra)
        return row

    def test_a_pending_row_names_the_value_the_model_is_built_with(self):
        self.assertEqual(panel_param.pending_note(self._row("lid", 0.0, 10.0)), "regenerate pending: model built with 10 mm")
        self.assertEqual(panel_param.pending_note(self._row("lid", 0.0)), "")
        flag = self._row("open", False, True, type="boolean", dimension="scalar")
        self.assertEqual(panel_param.pending_note(flag), "regenerate pending: model built with True")
        count = self._row("n", 4, 3, type="integer", dimension="scalar")
        self.assertEqual(panel_param.pending_note(count), "regenerate pending: model built with 3")

    def test_the_banner_counts_the_pending_rows(self):
        rows = [self._row("a", 1.0, 2.0), self._row("b", 1.0), self._row("c", 5.0, 6.0, formula="a * 3")]
        self.assertEqual(panel_param.pending_banner(rows), "2 parameter(s) changed since the last regenerate")
        self.assertEqual(panel_param.pending_banner([self._row("b", 1.0)]), "")

    def test_one_pending_parameter_reverts_with_one_param_set(self):
        rows = [self._row("lid", 0.0, 10.0), self._row("span", 40.0)]
        self.assertEqual(panel_param.revert_request(rows),
                         ("PARAM.SET", {"parameter": "lid", "value": Quantity(10.0, "mm")}))

    def test_several_revert_as_one_design_point_and_a_driven_one_is_not_sent(self):
        rows = [self._row("lid", 0.0, 10.0), self._row("span", 55.0, 40.0),
                self._row("twice", 110.0, 80.0, formula="2 * span"),
                self._row("n", 4, 3, type="integer", dimension="scalar")]
        operation, params = panel_param.revert_request(rows)
        self.assertEqual(operation, "PARAM.REGENERATE")
        self.assertEqual(params, {"values": {"lid": Quantity(10.0, "mm"), "span": Quantity(40.0, "mm"), "n": 3}})

    def test_nothing_to_revert(self):
        self.assertIsNone(panel_param.revert_request([self._row("span", 40.0)]))
        self.assertIsNone(panel_param.revert_request([self._row("twice", 110.0, 80.0, formula="2 * span")]))

    def test_the_dock_wires_the_banner_and_refreshes_on_undo(self):
        import ast

        source = Path(panel_param.__file__).read_text(encoding="utf-8")
        for name in ("FoamCADParamRegeneratePending", "FoamCADParamRegeneratePendingText",
                     "FoamCADParamRegenerateNow", "FoamCADParamRevertToModel", "FoamCADParamAutoRebuild"):
            self.assertIn('"%s"' % name, source)
        self.assertIn("after_history(_after_history)", source)  # history_observer's undo/redo, not a new observer
        self.assertNotIn("addDocumentObserver", source)
        self.assertIn("QtCore.QTimer.singleShot(0, refresh)", source)
        history = (Path(panel_param.__file__).parent / "history_observer.py").read_text(encoding="utf-8")
        for step in ("Undo", "Redo"):
            body = history.split("def slot%sDocument" % step, 1)[1].split("\n    def ", 1)[0]
            self.assertLess(body.index("self._sync_semantics(document)"), body.index("_run_after_history(document)"))
        functions = {node.name: ast.unparse(node) for node in ast.parse(source).body
                     if isinstance(node, ast.FunctionDef)}
        self.assertIn("call(invoke, operation, done", functions["revert_to_model"])
        self.assertIn("refresh()", functions["revert_to_model"])
        self.assertIn("_show_regenerate_pending(dock, rows)", functions["_refresh_now"])
        self.assertIn("_edit_guarded(dock, 'refresh', _refresh_now)", functions["refresh"])  # BUG-2430 guard kept
        for name in ("revert_to_model", "regenerate_now", "_show_regenerate_pending"):
            for banned in (".exec(", "QMessageBox", "processEvents", "sleep("):
                self.assertNotIn(banned, functions[name])


class PendingValuesBelongToTheirDocument(unittest.TestCase):
    """BUG-1511: values typed against document A are never applied to B's same-named parameters after a switch."""

    def _dock(self, typed_in):
        status = types.SimpleNamespace(text="", setText=lambda t: setattr(status, "text", t))
        box = types.SimpleNamespace(shown=True, setVisible=lambda v: setattr(box, "shown", v))
        return types.SimpleNamespace(_foamcad_pending={"width": ("width", "40 mm")}, _foamcad_pending_doc=typed_in,
                                     _foamcad_pending_box=box, _foamcad_status=status)

    def _take(self, dock, active):
        from unittest import mock
        with mock.patch.object(panel_param, "_find_dock", lambda _name: dock),                 mock.patch.object(panel_param.FoamApp, "ActiveDocument", active, create=True):
            return panel_param._take_pending()

    def test_a_document_switch_drops_the_typed_values_and_says_so(self):
        doc_a, doc_b = object(), object()
        dock = self._dock(doc_a)
        self.assertEqual(self._take(dock, doc_b), {})
        self.assertEqual(dock._foamcad_pending, {})
        self.assertFalse(dock._foamcad_pending_box.shown)
        self.assertIn("discarded", dock._foamcad_status.text)
        self.assertIs(dock._foamcad_pending_doc, doc_b)

    def test_the_same_document_keeps_them(self):
        doc_a = object()
        dock = self._dock(doc_a)
        self.assertEqual(self._take(dock, doc_a), {"width": ("width", "40 mm")})
        self.assertEqual(dock._foamcad_status.text, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
