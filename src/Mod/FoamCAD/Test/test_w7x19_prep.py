# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X19: lane E prep / repair / analysis rows of the final re-audit (pure, plain CPython).

BUG-3492: Fix Inexact Edges with a working tolerance above its maximum deviation is refused with the reason, beside
the field in the panel and as INVALID_INPUT with the policy's own words over the facade (it was "the parameters
could not be used (ValueError: ...); check each value's type"). BUG-3491: Surface from Curves' Constrained network
fill sends max_degree; the Check dock offers PREP.ANALYZE target_size and gap; the other keys the audit listed are
supplied from the picks or are not the operation's (asserted here as the evidence).
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from foamcad.facade.params import classify_failure  # noqa: E402
from foamcad.prep.policy import tolerance_from_params  # noqa: E402
from Gui import surface_b3_params as p3  # noqa: E402
from Gui import surface_d5_params as p5  # noqa: E402
from Gui import surface_keys_params as kp  # noqa: E402


def mm(value):
    return Quantity(value, "mm")


def source(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def block(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


class InexactEdgesRefusal(unittest.TestCase):
    """BUG-3492."""

    def refusal(self, **params):
        try:
            tolerance_from_params(params)
        except ValueError as exc:
            return classify_failure("PREP.FIX_INEXACT_EDGES", params, exc)
        self.fail("the tolerance was accepted")

    def test_tolerance_above_the_maximum_is_an_input_refusal_in_the_policy_words(self):
        code, message = self.refusal(tolerance=mm(0.02), max_deviation=mm(0.01))
        self.assertEqual(code, "INVALID_INPUT")
        self.assertIn("working tolerance 0.02 mm exceeds the declared maximum of 0.01 mm", message)
        self.assertTrue(message.startswith("PREP.FIX_INEXACT_EDGES: "), message)
        self.assertNotIn("ValueError", message)
        self.assertNotIn("could not be used", message)

    def test_policy_budget_refusal_is_an_input_refusal_too(self):
        code, message = self.refusal(policy="kernel_tolerance", tolerance=mm(5))
        self.assertEqual(code, "INVALID_INPUT")
        self.assertIn("permits at most", message)
        self.assertNotIn("ValueError", message)

    def test_a_valid_tolerance_builds(self):
        self.assertAlmostEqual(tolerance_from_params({"tolerance": mm(0.005), "max_deviation": mm(0.01)}).working_mm,
                               0.005)

    def test_the_panel_refuses_beside_the_field_as_fix_all_does(self):
        text = block(source("Gui", "commands_gp7.py"), "class FixInexactEdges", "_BOUNDARY_ROLES")
        self.assertIn("fix_tolerance_error(values)", text)
        self.assertIn('raise FieldError("tolerance", reason)', text)
        self.assertIn("fit_fix_tolerance(dock)", text)

    def test_fix_tolerance_error_wording(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _module_stubs import ModuleStubs  # noqa: PLC0415
        import types  # noqa: PLC0415

        stubs = ModuleStubs({})
        for name in ("FoamApp", "FoamGui"):
            if name not in sys.modules:
                stubs.stubs[name] = types.ModuleType(name)
        with stubs:
            from Gui import commands_repair  # noqa: PLC0415
            reason = commands_repair.fix_tolerance_error({"tolerance": mm(0.02), "max_deviation": mm(0.01)})
            self.assertIn("above the maximum deviation", reason or "")
            self.assertIsNone(commands_repair.fix_tolerance_error({"tolerance": mm(0.005),
                                                                   "max_deviation": mm(0.01)}))


def edge(name, n=1, point=None):
    return (name, "Edge%d" % n, point)


class SurfaceFromCurvesMaxDegree(unittest.TestCase):
    """BUG-3491 T287: max_degree reaches CAD.SURFACE.NETWORK for the Constrained fill."""

    ring = [edge("A"), edge("B"), edge("C"), edge("D")]

    def test_constrained_fill_sends_a_changed_max_degree(self):
        op, payload, _mode = p5.from_curves(self.ring, {"build": "Network", "fill_type": "Constrained",
                                                        "max_degree": 11})
        self.assertEqual(op, "CAD.SURFACE.NETWORK")
        self.assertEqual(payload["max_degree"], 11)

    def test_default_or_other_fill_sends_none(self):
        _op, payload, _ = p5.from_curves(self.ring, {"build": "Network", "fill_type": "Constrained", "max_degree": 8})
        self.assertNotIn("max_degree", payload)
        _op, payload, _ = p5.from_curves(self.ring, {"build": "Network", "fill_type": "Stretch", "max_degree": 11})
        self.assertNotIn("max_degree", payload)

    def test_the_panel_has_the_field(self):
        text = block(source("Gui", "commands_surface_d5.py"), "class SurfaceFromCurves", "def payload")
        self.assertIn('OptionField("max_degree"', text)

    def test_samples_belongs_to_the_gordon_form_surface_from_curves_never_builds(self):
        self.assertIn("profile/guide", SPEC["CAD.SURFACE.NETWORK"]["samples"].description)
        _op, payload, _ = p5.from_curves(self.ring, {"build": "Network", "fill_type": "Stretch"})
        self.assertNotIn("profiles", payload)
        self.assertNotIn("guides", payload)


class CheckDockKeys(unittest.TestCase):
    """BUG-3491 T321: the Check dock's Advanced group sets PREP.ANALYZE target_size and gap."""

    def test_keys_listed_and_sent_only_when_set(self):
        names = [key.name for key in kp.ADVANCED["PREP.ANALYZE"]]
        for name in ("min_feature", "samples", "target_size", "gap"):
            self.assertIn(name, names)
        sent = kp.params("PREP.ANALYZE", {"target_size": mm(2.5), "gap": mm(0.0)}, ("min_feature",))
        self.assertEqual(sent, {"target_size": mm(2.5)})
        for name in ("target_size", "gap"):
            self.assertIn(name, SPEC["PREP.ANALYZE"])

    def test_length_keys_get_a_millimetre_spin_box(self):
        text = source("Gui", "repair_check.py")
        self.assertIn('elif key.kind == "length":', text)
        self.assertIn('in ("deg", "mm")', text)


class KeysFromThePicks(unittest.TestCase):
    """BUG-3491: keys the audit read as missing that the panel sends from the picks, or that the op refuses."""

    def test_trim_curve_point_is_the_click_on_the_curve(self):  # T276
        picks = [edge("A", point=(1.0, 2.0, 3.0)), edge("B")]
        out = p5.trim_curve(picks, {"keep": "Nearest the picked point", "tolerance": mm(0.01)})
        self.assertEqual(out["keep"], "point")
        self.assertEqual(out["point"], [mm(1.0), mm(2.0), mm(3.0)])

    def test_untrim_loop_is_the_picked_edge(self):  # T306
        loop_mode = next(m for m in p3.UNTRIM_MODES if p3.UNTRIM_KEYS.get(m) == "loop")
        out = p3.untrim([("S", "Face1", None), ("S", "Edge5", None)], {"mode": loop_mode})
        self.assertEqual(out, {"source": "S.Face1", "mode": "loop", "loop": "S.Edge5"})

    def test_boundary_refuses_method_and_anisotropy(self):  # T288
        for key in ("method", "anisotropy"):
            self.assertIn("Not accepted by CAD.SURFACE.BOUNDARY", SPEC["CAD.SURFACE.BOUNDARY"][key].description)


if __name__ == "__main__":
    unittest.main()
