# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for CAD units and handler registration (FC3).

Runs without FoamCAD: the units layer is pure Python, and handler registration
only touches the capability matrix. Geometry itself is exercised by
fc3_model_workspace_check.py on a runtime.

The blend-corpus tests at the end are the same shape: they re-derive the
authored goldens rather than trusting them, which needs arithmetic and not a
kernel. Whether the operations reproduce those goldens is cad_corpus_check's
job, on a runtime.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: .../src/Mod/FoamCAD/Test -> the repository's corpus tree.
_BLEND_CORPUS = Path(__file__).resolve().parents[4] / "corpus" / "cad" / "blend"

from foamcad.cad import (  # noqa: E402
    HANDLERS,
    UnitError,
    _all_handlers,
    deg,
    mm,
    register_all,
    to_deg,
    to_mm,
    to_scalar,
)
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade, Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class TestLengthUnits(unittest.TestCase):
    """5.1 / 6.2: exact numeric input and units."""

    def test_metric(self):
        self.assertAlmostEqual(to_mm(Quantity(1.0, "mm")), 1.0)
        self.assertAlmostEqual(to_mm(Quantity(1.0, "cm")), 10.0)
        self.assertAlmostEqual(to_mm(Quantity(1.0, "m")), 1000.0)
        self.assertAlmostEqual(to_mm(Quantity(1.0, "um")), 0.001)

    def test_imperial(self):
        """A unit bug here is a plausible wrong answer all the way to a report."""
        self.assertAlmostEqual(to_mm(Quantity(1.0, "in")), 25.4)
        self.assertAlmostEqual(to_mm(Quantity(1.0, "ft")), 304.8)
        self.assertAlmostEqual(to_mm(Quantity(1.0, "thou")), 0.0254)

    def test_case_insensitive(self):
        self.assertAlmostEqual(to_mm(Quantity(1.0, "MM")), 1.0)
        self.assertAlmostEqual(to_mm(Quantity(1.0, "In")), 25.4)

    def test_unknown_unit_raises_with_guidance(self):
        with self.assertRaises(UnitError) as ctx:
            to_mm(Quantity(1.0, "furlong"))
        self.assertIn("furlong", str(ctx.exception))
        self.assertIn("mm", str(ctx.exception))

    def test_bare_float_rejected(self):
        """Contract A.3 forbids unit-bare dimensional values."""
        with self.assertRaises(UnitError) as ctx:
            to_mm(10.0)
        self.assertIn("explicit unit", str(ctx.exception))

    def test_angle_unit_is_not_a_length(self):
        with self.assertRaises(UnitError):
            to_mm(Quantity(90.0, "deg"))


class TestAngleUnits(unittest.TestCase):
    def test_degrees_and_radians(self):
        self.assertAlmostEqual(to_deg(Quantity(90.0, "deg")), 90.0)
        self.assertAlmostEqual(to_deg(Quantity(3.14159265358979, "rad")), 180.0, places=6)
        self.assertAlmostEqual(to_deg(Quantity(100.0, "grad")), 90.0)

    def test_length_unit_is_not_an_angle(self):
        with self.assertRaises(UnitError):
            to_deg(Quantity(10.0, "mm"))


class TestScalarUnits(unittest.TestCase):
    def test_dimensionless_accepted(self):
        self.assertEqual(to_scalar(Quantity(5, "")), 5.0)
        self.assertEqual(to_scalar(Quantity(3, "count")), 3.0)

    def test_dimensional_rejected(self):
        with self.assertRaises(UnitError):
            to_scalar(Quantity(5, "mm"))


class TestConvenience(unittest.TestCase):
    def test_constructors(self):
        self.assertEqual(mm(10.0), Quantity(10.0, "mm"))
        self.assertEqual(deg(90.0), Quantity(90.0, "deg"))


class TestRegistration(unittest.TestCase):
    """3.5 / 6.8: every handler must correspond to a matrix row."""

    def setUp(self):
        self.facade = Facade(
            graph=RevisionGraph(),
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )

    def test_all_handlers_register(self):
        registered = register_all(self.facade)
        from foamcad.cad import HISTORY_OPS  # PM-1/2/3: bound beside the handler table
        self.assertEqual(len(registered), len(_all_handlers()) + 1 + len(HISTORY_OPS))  # + CAD.BATCH (SM-01b)
        self.assertIn("CAD.BATCH", registered)

    def test_every_handler_has_a_matrix_row(self):
        """6.8: an operation with no row has no declared safety or corpus."""
        registry = CapabilityRegistry.from_csv()
        missing = sorted(op for op in _all_handlers() if op not in registry)
        self.assertEqual(missing, [], f"handlers absent from the matrix: {missing}")

    def test_registered_operations_declare_a_facade_command(self):
        registry = CapabilityRegistry.from_csv()
        for operation_id in _all_handlers():
            with self.subTest(op=operation_id):
                self.assertTrue(
                    registry.get(operation_id).has_facade_command,
                    f"{operation_id} has a handler but facade != required",
                )

    def test_every_v1_cad_operation_has_a_handler(self):
        """FC3 completion: the Model workspace must run what it advertises.

        This is the FC3 deliverable stated as an assertion. It was previously
        an expected-remainder list; it is now zero, and this test is what keeps
        it there as the matrix grows.
        """
        registry = CapabilityRegistry.from_csv()
        v1_cad = {
            c.operation_id
            for c in registry.family("cad_modelling")
            if c.release_class.value == "V1"
        }
        uncovered = sorted(v1_cad - set(_all_handlers()))
        self.assertEqual(
            uncovered, [], f"V1 CAD operations with no handler: {uncovered}"
        )

    def test_pattern_limitation_is_declared(self):
        """3.10 / 1.2: an unmet commitment is recorded, not quietly downgraded.

        The pattern handlers are shape-based because parametric arrays need
        Draft, which needs PySide6. The row still declares
        parameterized=required -- that commitment stands -- so the shortfall
        must be visible in known_limitations rather than the column being
        softened to match the code.
        """
        registry = CapabilityRegistry.from_csv()
        for operation_id in ("CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR"):
            with self.subTest(op=operation_id):
                capability = registry.get(operation_id)
                self.assertEqual(capability.parameterized, "required")
                self.assertIn("shape-based", capability.known_limitations)


class TestTightBounds(unittest.TestCase):
    def test_measure_bounds_ignore_the_display_triangulation(self):
        # BUG-040: optimalBoundingBox() defaults to useTriangulation=True, so
        # in the GUI the coarse display mesh inflated CAD.MEASURE's box.
        from foamcad.cad.handlers import optimal_bounds

        class Shape:
            BoundBox = "safe"

            def optimalBoundingBox(self, use_triangulation=True, use_shape_tolerance=False):
                return (use_triangulation, use_shape_tolerance)

        self.assertEqual(optimal_bounds(Shape()), (False, False))

    def test_loose_bounds_ignore_the_display_triangulation(self):
        # BUG-191: with a mesh on the faces, Shape.BoundBox is the mesh's box,
        # which can lie inside the surface; the loose box comes from a mesh-free copy.
        from foamcad.cad.handlers import enclosing_bounds

        class Shape:
            BoundBox = "mesh"

            def copy(self, copy_geometry=True, copy_mesh=False):
                return type("Copy", (), {"BoundBox": "poles" if not copy_mesh else "mesh"})()

        self.assertEqual(enclosing_bounds(Shape()), "poles")

class TestPostV1BlendOperations(unittest.TestCase):
    """CAD.FILLET.VARIABLE and CAD.DRAFT: the post-V1 half of the blend family."""

    def setUp(self):
        self.registry = CapabilityRegistry.from_csv()

    def test_both_operations_have_a_handler(self):
        for operation_id in ("CAD.FILLET.VARIABLE", "CAD.DRAFT"):
            with self.subTest(op=operation_id):
                self.assertIn(operation_id, _all_handlers())

    def test_both_certify_against_the_blend_corpus(self):
        """The corpus they are certified against must be the one they share."""
        for operation_id in ("CAD.FILLET.VARIABLE", "CAD.DRAFT"):
            with self.subTest(op=operation_id):
                self.assertEqual(
                    self.registry.get(operation_id).certification_corpus,
                    "corpus/cad/blend",
                )

    def test_known_limitations_stay_declared(self):
        """3.10: the limitation is the reason half these goldens are bounds.

        If either row ever lost its known_limitations text, the corpus would
        still be full of bounds and uncertified properties with nothing in the
        matrix explaining why. The declaration and the evidence have to move
        together or neither can be read.
        """
        expected = {
            "CAD.FILLET.VARIABLE": "OCCT support uneven",
            "CAD.DRAFT": "Neutral-plane selection sensitive",
        }
        for operation_id, text in expected.items():
            with self.subTest(op=operation_id):
                self.assertIn(text, self.registry.get(operation_id).known_limitations)


def _blend_truths():
    """Every authored case in corpus/cad/blend, as (name, truth)."""
    out = []
    for case in sorted(_BLEND_CORPUS.iterdir()):
        truth_path = case / "expected" / "truth.json"
        if truth_path.exists():
            out.append((case.name, json.loads(truth_path.read_text(encoding="utf-8"))))
    return out


def _cases(operation, *, succeeds=True):
    return [(n, t) for n, t in _blend_truths()
            if t["operation"] == operation and t["expect"]["succeeds"] is succeeds]


class TestBlendCorpusGoldens(unittest.TestCase):
    """Re-derive the authored goldens rather than trusting the script.

    The authoring script and this test are the two independent statements of
    the same arithmetic. Where a golden here disagrees with the script, one of
    them is wrong and neither gets to be the answer by default.
    """

    def setUp(self):
        if not _BLEND_CORPUS.is_dir():
            self.skipTest(f"{_BLEND_CORPUS} not present")

    def test_every_case_declares_its_operation(self):
        """`_cases_for` in cad_corpus_check selects on this key alone."""
        for name, truth in _blend_truths():
            with self.subTest(case=name):
                self.assertIn("operation", truth)

    def test_draft_volume_is_the_frustum_integral(self):
        """Independent route to the same number: exact Simpson, not the formula.

        The drafted section is (L -+ 2*t*z) by (W -+ 2*t*z), a quadratic in z,
        and Simpson's rule is exact for a quadratic. So evaluating it over
        three points reproduces the integral without restating the script's
        closed form -- which is the point of checking at all.
        """
        cases = _cases("CAD.DRAFT")
        self.assertGreaterEqual(len(cases), 2)
        for name, truth in cases:
            with self.subTest(case=name):
                base = truth["base"]
                length, width = float(base["length"]), float(base["width"])
                height = float(base["height"])
                t = math.tan(math.radians(truth["angle_deg"]))
                sign = 1.0 if truth["outward"] else -1.0

                def section(z, _l=length, _w=width, _t=t, _s=sign):
                    return (_l + _s * 2 * _t * z) * (_w + _s * 2 * _t * z)

                simpson = (height / 6.0) * (
                    section(0.0) + 4 * section(height / 2.0) + section(height)
                )
                self.assertAlmostEqual(
                    truth["analytic"]["volume_mm3"], simpson, places=5
                )

    def test_draft_bounding_box_moves_by_the_taper_reach(self):
        for name, truth in _cases("CAD.DRAFT"):
            with self.subTest(case=name):
                base = truth["base"]
                height = float(base["height"])
                reach = math.tan(math.radians(truth["angle_deg"])) * height
                box = truth["analytic"]["bounding_box_mm"]
                # An inward draft keeps the neutral section's extent; an
                # outward one grows by the reach on every side.
                grow = reach if truth["outward"] else 0.0
                self.assertAlmostEqual(box["min"][0], -grow, places=5)
                self.assertAlmostEqual(box["min"][2], 0.0, places=9)
                self.assertAlmostEqual(box["max"][0], float(base["length"]) + grow, places=5)
                self.assertAlmostEqual(box["max"][2], height, places=9)

    def test_variable_fillet_volume_is_recorded_uncertified(self):
        """3.10: nothing uncertified may present itself as certified.

        This is the assertion that keeps the honesty from decaying. A future
        edit that dropped a measured volume into these truths would make the
        corpus certify CAD.FILLET.VARIABLE against its own output, and this is
        the test that refuses it.
        """
        cases = _cases("CAD.FILLET.VARIABLE")
        self.assertGreaterEqual(len(cases), 2)
        for name, truth in cases:
            with self.subTest(case=name):
                analytic = truth["analytic"]
                self.assertIs(analytic["volume_certified"], False)
                self.assertNotIn("volume_mm3", analytic)
                self.assertTrue(analytic["volume_uncertified_reason"].strip())

    def test_variable_fillet_bounds_are_the_constant_blend_closed_form(self):
        """The bounds are exact: (4 - pi) * r^2 * H removed at each end.

        Stated here as (4 - pi) rather than the script's 4 * (1 - pi/4), so a
        transcription slip in either place shows up as a disagreement.
        """
        for name, truth in _cases("CAD.FILLET.VARIABLE"):
            with self.subTest(case=name):
                base = truth["base"]
                volume_box = float(base["length"]) * float(base["width"]) * float(base["height"])
                height = float(base["height"])
                r_lo = float(min(truth["radius_start"], truth["radius_end"]))
                r_hi = float(max(truth["radius_start"], truth["radius_end"]))
                bounds = truth["analytic"]["volume_bounds_mm3"]
                self.assertAlmostEqual(
                    bounds["lower_exclusive"],
                    volume_box - (4 - math.pi) * r_hi * r_hi * height, places=5,
                )
                self.assertAlmostEqual(
                    bounds["upper_exclusive"],
                    volume_box - (4 - math.pi) * r_lo * r_lo * height, places=5,
                )
                self.assertLess(bounds["lower_exclusive"], bounds["upper_exclusive"])
                # The blends must not reach each other, or the four-independent
                # -corners rule the bounds rest on stops being true.
                self.assertLessEqual(2 * r_hi, min(base["length"], base["width"]))

    def test_variable_fillet_mirror_pairs_point_at_each_other(self):
        """The congruence is only assertable if both halves are authored."""
        by_name = dict(_cases("CAD.FILLET.VARIABLE"))
        pairs = 0
        for name, truth in by_name.items():
            mirror = truth["analytic"].get("mirror_case")
            if mirror is None:
                continue
            pairs += 1
            self.assertIn(mirror, by_name, f"{name} names a mirror that is not authored")
            self.assertEqual(by_name[mirror]["analytic"]["mirror_case"], name)
            self.assertEqual(truth["radius_start"], by_name[mirror]["radius_end"])
            self.assertEqual(truth["radius_end"], by_name[mirror]["radius_start"])
            self.assertEqual(truth["base"], by_name[mirror]["base"])
        self.assertGreaterEqual(pairs, 2, "no mirror pair is authored")

    def test_refusal_cases_carry_a_derived_threshold(self):
        """A refusal is a golden only if its threshold was derived, not seen."""
        refusals = _cases("CAD.FILLET.VARIABLE", succeeds=False) + _cases("CAD.DRAFT", succeeds=False)
        self.assertGreaterEqual(len(refusals), 2)
        for name, truth in refusals:
            with self.subTest(case=name):
                self.assertIs(truth["expect"]["refused"], True)
                self.assertTrue(truth["analytic"]["rule"].strip())
                self.assertTrue(truth["analytic"]["derivation"].strip())
                self.assertTrue(truth["expect"]["message_contains"].strip())

    def test_the_draft_refusal_threshold_is_where_the_section_closes(self):
        """An inward draft survives only while L - 2*tan(a)*H > 0."""
        for name, truth in _cases("CAD.DRAFT", succeeds=False):
            threshold = truth["analytic"].get("refusal_threshold_deg")
            if threshold is None:
                continue
            with self.subTest(case=name):
                base = truth["input"]["base"]
                closes_at = math.degrees(
                    math.atan(float(base["length"]) / (2.0 * float(base["height"])))
                )
                self.assertAlmostEqual(threshold, closes_at, places=5)
                self.assertGreater(truth["input"]["angle_deg"], threshold)

    def test_the_variable_fillet_refusal_threshold_is_half_the_plan_width(self):
        for name, truth in _cases("CAD.FILLET.VARIABLE", succeeds=False):
            with self.subTest(case=name):
                base = truth["input"]["base"]
                self.assertAlmostEqual(
                    truth["analytic"]["refusal_threshold_mm"],
                    min(base["length"], base["width"]) / 2.0,
                    places=9,
                )
                self.assertGreater(
                    max(truth["input"]["radius_start"], truth["input"]["radius_end"]),
                    truth["analytic"]["refusal_threshold_mm"],
                )


class TestBlendAuthoringIsDeterministic(unittest.TestCase):
    """Artifact 5 §4: an authored corpus must regenerate byte-identically.

    Run against a COPY of the authoring script in a temporary tree, so the
    check cannot disturb the corpus it is checking: the script resolves its
    output root relative to its own file.
    """

    def test_three_runs_produce_identical_bytes(self):
        script = _BLEND_CORPUS / "authoring" / "author_cases.py"
        if not script.exists():
            self.skipTest(f"{script} not present")

        digests = set()
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp) / "blend" / "authoring" / script.name
            staged.parent.mkdir(parents=True)
            shutil.copy2(script, staged)

            for _ in range(3):
                result = subprocess.run(
                    [sys.executable, str(staged)],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

                digest = hashlib.sha256()
                root = staged.parents[1]
                for path in sorted(p for p in root.rglob("*")
                                   if p.is_file() and p.suffix in (".json", ".yaml")):
                    digest.update(str(path.relative_to(root)).replace("\\", "/").encode())
                    digest.update(path.read_bytes())
                digests.add(digest.hexdigest())

        self.assertEqual(len(digests), 1, f"authoring is not deterministic: {digests}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
