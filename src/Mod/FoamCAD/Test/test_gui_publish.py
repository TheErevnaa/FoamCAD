# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Validate and Publish workspace's GUI layer (5.6, FC9, §17).

What is asserted here is not that the buttons exist -- `gui_workflows_check.py`
proves that in a real Qt session -- but the two things this family can get
wrong in a way no build error catches:

1. A refusal that does not say what it refused on (Contract E.4).
2. A tessellation tolerance presented as an achieved chordal error (§17.2).

Both live in pure formatting functions for exactly this reason: they are
reachable without Qt, so the wording a user reads is under test.

Runs without FoamCAD. `Gui.commands` imports it at module scope, so a stub
stands in -- these functions never call into it.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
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


_stub_foamcad()

with _STUBS:
    from Gui import commands_publish as publish  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _all_category_evidence():
    return [
        {
            "id": category_id,
            "label": label,
            "checked": True,
            "passed": True,
            "blocking": 0,
            "warnings": 0,
            "finding_ids": [],
            "checks": ["focused test evidence"],
        }
        for category_id, label in publish.REQUIRED_CATEGORIES
    ]


class TestRefusalExplainsItself(unittest.TestCase):
    """Contract E.4: publication refusal is the default, so it must be legible."""

    def test_blocking_findings_are_listed_not_counted(self):
        payload = {
            "publishable": False,
            "partition_checked": True,
            "faces_examined": 6,
            "summary": {"blocking_error": 2},
            "blocking": [
                {
                    "id": "SEMANTIC.UNRESOLVED_REVIEW",
                    "entity": "surfreg:1",
                    "why": "region 'inlet' has an unresolved mapping",
                },
                {
                    "id": "PARTITION.UNASSIGNED_FACE",
                    "entity": "Box:Face3",
                    "why": "no published patch claims this face",
                },
            ],
        }
        rows = publish.blocking_rows(payload)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["finding_id"], "SEMANTIC.UNRESOLVED_REVIEW")
        self.assertEqual(rows[0]["entity"], "surfreg:1")
        self.assertIn("unresolved mapping", rows[0]["explanation"])

    def test_warnings_are_listed_and_say_they_do_not_block(self):
        """D-B036-2: "publishable with 2 warnings" lists the two warnings."""
        rows = publish.warning_rows({"warnings": [
            {"id": "SEMANTIC.CRITICAL_UNREVIEWED", "entity": "Inlet", "why": "critical region not reviewed"}]})
        self.assertEqual([r["finding_id"] for r in rows], ["SEMANTIC.CRITICAL_UNREVIEWED"])
        self.assertIn("does not block", rows[0]["explanation"])
        self.assertEqual(publish.warning_rows({}), [])

    def test_unresolved_review_points_at_the_reviewer(self):
        """12.16 blocks until a reviewer decides, so the step is a person's."""
        step = publish.next_step("SEMANTIC.UNRESOLVED_REVIEW")
        self.assertIn("Named Regions", step)
        self.assertIn("12.16", step)

    def test_unknown_finding_gets_no_invented_advice(self):
        self.assertEqual(publish.next_step("SOMETHING.NEW"), "")

    def test_gate_summary_names_the_refusal(self):
        summary = publish.gate_summary(
            {
                "publishable": False,
                "partition_checked": True,
                "faces_examined": 6,
                "summary": {"blocking_error": 3},
                "blocking": [{"id": "X", "entity": "y", "why": "z"}] * 3,
            }
        )
        self.assertIn("REFUSED", summary)
        self.assertIn("3 blocking", summary)

    def test_unchecked_partition_is_not_reported_as_a_pass(self):
        """The handler's words: an unchecked partition "is not a pass"."""
        summary = publish.gate_summary(
            {"publishable": True, "partition_checked": False, "blocking": []}
        )
        self.assertIn("NOT CHECKED", summary)
        self.assertNotIn("publishable:", summary)

    def test_an_unchecked_partition_does_not_hide_the_findings_that_were_found(self):
        """Both are true at once on a document with no readable top-level shape."""
        summary = publish.gate_summary(
            {
                "publishable": False,
                "partition_checked": False,
                "summary": {"blocking_error": 1},
                "blocking": [{"id": "VOLUME.NO_FLUID_VOLUME", "entity": "", "why": "x"}],
            }
        )
        self.assertIn("NOT CHECKED", summary)
        self.assertIn("REFUSED", summary)


class TestRequiredCategoryEvidence(unittest.TestCase):
    """No empty or partial evidence set may become five green rows."""

    def test_missing_evidence_is_not_checked_even_with_publishable_true(self):
        payload = {
            "publishable": True,
            "partition_checked": True,
            "faces_examined": 6,
            "blocking": [],
        }
        rows = publish.validation_categories(payload)
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(not row["checked"] and not row["passed"] for row in rows))
        self.assertFalse(publish.all_required_categories_pass(payload))
        self.assertIn("NOT CHECKED", publish.gate_summary(payload))
        self.assertNotIn("publishable:", publish.gate_summary(payload))

    def test_one_unchecked_category_keeps_the_whole_gate_closed(self):
        evidence = _all_category_evidence()
        evidence[-1]["checked"] = False
        evidence[-1]["passed"] = False
        payload = {
            "publishable": False,
            "partition_checked": True,
            "category_evidence": evidence,
            "blocking": [],
        }
        self.assertFalse(publish.all_required_categories_pass(payload))
        self.assertIn("Units & CS", publish.gate_summary(payload))

    def test_all_five_explicit_passes_open_the_helper_gate(self):
        payload = {
            "publishable": True,
            "partition_checked": True,
            "faces_examined": 6,
            "category_evidence": _all_category_evidence(),
            "blocking": [],
        }
        self.assertTrue(publish.all_required_categories_pass(payload))
        self.assertIn("publishable:", publish.gate_summary(payload))

    def test_finding_category_is_preserved_from_facade_payload(self):
        rows = publish.blocking_rows(
            {
                "blocking": [
                    {
                        "id": "VOLUME.NO_FLUID_VOLUME",
                        "category": "domain",
                        "entity": "rev:1",
                        "why": "no fluid volume",
                    }
                ]
            }
        )
        self.assertEqual(rows[0]["category_id"], "domain")


class TestTessellationBoundIsPresentedAsABound(unittest.TestCase):
    """§17.2: `deviation_mm` is an upper bound, not an achieved chordal error."""

    def test_upper_bound_is_worded_as_one(self):
        text = publish.tessellation_summary(
            {
                "deviation_mm": 0.5,
                "angular_deflection_rad": 0.1,
                "deviation_is_upper_bound": True,
                "triangles": 500,
            }
        )
        self.assertIn("at most 0.5 mm", text)
        self.assertIn("not measured", text)

    def test_angular_criterion_is_disclosed(self):
        """Past ~0.019 mm the angular term binds, so hiding it hides the cause."""
        text = publish.tessellation_summary(
            {
                "deviation_mm": 5.0,
                "angular_deflection_rad": 0.1,
                "deviation_is_upper_bound": True,
                "triangles": 500,
            }
        )
        self.assertIn("angular criterion", text)
        self.assertIn("0.1000 rad", text)


class TestCommandSurface(unittest.TestCase):
    """Every matrix row this family owns has exactly one button behind it."""

    #: The nine rows that declared `gui=required` with nothing behind them.
    EXPECTED_OPERATIONS = {
        "PUB.VALIDATE_PACKAGE",
        "PUB.GENERATE_EXACT",
        "PUB.GENERATE_TESSELLATION",
        "PUB.GENERATE_MANIFEST",
        "PUB.PUBLISH_PACKAGE",
        "CFD.ENCLOSURE.CYLINDER",
        "CFD.ENCLOSURE.SPHERE",
    }

    def test_every_operation_has_a_command(self):
        covered = {cls.operation_id for cls in publish.COMMANDS.values()}
        self.assertTrue(
            self.EXPECTED_OPERATIONS <= covered,
            f"no GUI command for {sorted(self.EXPECTED_OPERATIONS - covered)}",
        )

    def test_names_are_foamcad_prefixed(self):
        for name in publish.COMMANDS:
            self.assertTrue(name.startswith("FoamCAD_"), name)

    def test_toolbar_only_names_registered_commands(self):
        for name in publish.PUBLISH_TOOLBAR + publish.ENCLOSURE_TOOLBAR:
            self.assertIn(name, publish.COMMANDS)

    def test_availability_comes_from_the_registry(self):
        """3.10: the matrix decides what is offered, not this module."""
        from Gui.commands import _FoamCADCommand

        for cls in publish.COMMANDS.values():
            self.assertTrue(issubclass(cls, _FoamCADCommand))
            self.assertFalse(
                "IsActive" in cls.__dict__,
                f"{cls.__name__} reimplements IsActive instead of inheriting "
                f"the capability-registry gate",
            )
            self.assertFalse(
                "GetResources" in cls.__dict__,
                f"{cls.__name__} reimplements GetResources and would lose the "
                f"uncertified disclosure (3.10)",
            )


class TestOneExportPath(unittest.TestCase):
    """A6-24: the ribbon's single-file buttons use the Publish panel's directory and options, and the
    written files come back as a list, not Report-view lines."""

    GUI = _MODULE / "Gui"

    def _body(self, name, function):
        source = (self.GUI / name).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == function:
                return ast.get_source_segment(source, node)
        self.fail("%s has no %s" % (name, function))

    def test_the_ribbon_buttons_run_the_panel_generator(self):
        body = self._body("commands_publish.py", "_PackageWriteCommand")
        self.assertIn("generate_from_ribbon(self.operation_id)", body)
        self.assertNotIn("_choose_directory", body, "no folder picker per click")
        source = (self.GUI / "commands_publish.py").read_text(encoding="utf-8")
        self.assertNotIn("def ask_tessellation_options", source, "no modal tessellation dialog")
        self.assertNotIn(".exec()", source)
        ribbon = self._body("panel_publish.py", "generate_from_ribbon")
        for name in ("_generate_tessellation(dock)", "_generate(dock, operation_id"):
            self.assertIn(name, ribbon)

    def test_the_directory_is_remembered_and_written_files_are_listed(self):
        panel = self._body("panel_publish.py", "show_publish_panel")
        self.assertIn('directory.setText(dialog_folder("publish") or helpers.default_output(', panel)  # W7-R-H-002
        self.assertIn('written.setObjectName("FoamCADPublishWritten")', panel)
        self.assertIn("_open_folder(item.text())", panel)
        for function in ("publish_package", "_generate"):
            self.assertIn("_show_written(dock,", self._body("panel_publish.py", function))

    def test_written_paths_lists_the_artifacts_with_a_path(self):
        from unittest import mock

        with patch_modules({"PySide": types.ModuleType("PySide")}):
            from Gui import panel_publish  # noqa: PLC0415
        artifact = types.SimpleNamespace
        result = types.SimpleNamespace(artifacts=[artifact(path="/x/geometry.step"), artifact(path=None),
                                                  artifact(path="/x/geometry.stl")])
        self.assertEqual(panel_publish.written_paths(result), ["/x/geometry.step", "/x/geometry.stl"])
        self.assertEqual(panel_publish.written_paths(None), [])
        # D-B036-5: per-region and feature-edge files are listed with the main file
        tess = artifact(path="/x/geometry.stl", payload={"extra_files": {
            "patch:inlet": "/x/geometry_inlet.stl", "feature_edges": "/x/geometry_features.obj"}})
        self.assertEqual(panel_publish.written_paths(types.SimpleNamespace(artifacts=[tess])),
                         ["/x/geometry.stl", "/x/geometry_inlet.stl", "/x/geometry_features.obj"])


class TestNoSecondPublicationPath(unittest.TestCase):
    """3.12: one writer, one atomic publication. Statically enforced.

    An `open(..., "w")` anywhere in this family would be a second path to a
    package, and the failure it produces -- a manifest describing geometry
    that was never exported -- surfaces downstream, in another product, at
    mesh time. So it is asserted here rather than discovered there.
    """

    GUI = _MODULE / "Gui"
    FAMILY = ("commands_publish.py", "panel_publish.py")

    def _tree(self, name):
        return ast.parse((self.GUI / name).read_text(encoding="utf-8"))

    def test_no_writing(self):
        for name in self.FAMILY:
            for node in ast.walk(self._tree(name)):
                if not isinstance(node, ast.Call):
                    continue
                if getattr(node.func, "id", "") != "open":
                    continue
                mode = node.args[1].value if len(node.args) > 1 else "r"
                for keyword in node.keywords:
                    if keyword.arg == "mode":
                        mode = keyword.value.value
                self.assertEqual(
                    mode,
                    "r",
                    f"{name} opens a file for writing; the Facade is the only "
                    f"writer of a package (3.12)",
                )

    def test_every_mutation_goes_through_invoke(self):
        """3.5: the GUI calls the Facade, it does not call handlers."""
        for name in self.FAMILY:
            for node in ast.walk(self._tree(name)):
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(
                        "publish.handlers",
                        node.module,
                        f"{name} imports the publication handlers directly",
                    )

    def test_publish_is_one_command_not_three(self):
        """A GUI-side sequence of the three generators would be non-atomic."""
        source = (self.GUI / "panel_publish.py").read_text(encoding="utf-8")
        body = source[source.index("def publish_package") : source.index("def _generate")]
        self.assertEqual(body.count("invoke_background("), 1, body)  # PLAN-019: one scheduled command
        self.assertEqual(body.count("PUB.GENERATE_"), 0, body)
        self.assertIn("PUB.PUBLISH_PACKAGE", body)


if __name__ == "__main__":
    unittest.main()
