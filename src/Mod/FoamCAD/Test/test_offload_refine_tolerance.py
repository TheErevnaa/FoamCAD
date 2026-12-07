"""BUG-2164 on the offload path: the refine-inflated-tolerance test is shared by the worker and the handler,
so a boolean the worker already judged is not recomputed on the GUI thread (28 s on the pavilion)."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.cad.handlers import refine_inflated  # noqa: E402


class RefineInflatedTest(unittest.TestCase):
    def test_pavilion_cut_is_inflated(self):
        self.assertTrue(refine_inflated(4.07e7, 3.6, 2.0e4))

    def test_ordinary_growth_is_not(self):
        self.assertFalse(refine_inflated(0.05, 0.01, 1.0e3))   # under 100x the operands
        self.assertFalse(refine_inflated(0.05, 1.0e-7, 1.0e3))  # under 1e-4 of the diagonal

    def test_both_limits_must_be_passed(self):
        self.assertTrue(refine_inflated(1.0, 1.0e-3, 1.0e3))   # 1000x operands, 1e-3 of the diagonal


class WorkerSourceTest(unittest.TestCase):
    def test_worker_and_handler_use_the_one_test_and_the_attested_fields(self):
        root = Path(__file__).resolve().parents[1] / "foamcad" / "cad"
        worker = (root / "offload_compute.py").read_text(encoding="utf-8")
        handler = (root / "handlers.py").read_text(encoding="utf-8")
        self.assertIn("refine_inflated(result_tolerance", worker)
        for field in ("refine_dropped", "max_tolerance_mm"):
            self.assertIn(field, worker)
            self.assertIn(field, handler)


class _Frame:
    """A Placement stand-in: a translation along x."""

    def __init__(self, x=0.0):
        self.x = x

    def isIdentity(self, tol=0.0):
        return abs(self.x) <= tol

    def inverse(self):
        return _Frame(-self.x)

    def multiply(self, other):
        return _Frame(self.x + other.x)


class _Body:
    """Valid only at the identity frame (the vents50 body under BRepCheck, BUG-2497)."""

    def __init__(self, x=0.0):
        self.Placement = _Frame(x)
        self.calls = []

    def isValid(self, trusted=None):
        self.calls.append(trusted)
        return self.Placement.isIdentity()

    def copy(self, _geom=True):
        return _Body(self.Placement.x)


class ValidInOwnFrameTest(unittest.TestCase):
    def setUp(self):
        import types

        fake = types.ModuleType("FreeCAD")
        fake.Placement = _Frame
        self._saved = sys.modules.get("FreeCAD")
        sys.modules["FreeCAD"] = fake

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("FreeCAD", None)
        else:
            sys.modules["FreeCAD"] = self._saved

    def test_a_placed_body_is_judged_without_its_placement(self):
        from foamcad.cad.tolerance_health import valid_in_own_frame

        body = _Body(1000.0)
        self.assertFalse(body.isValid())
        self.assertTrue(valid_in_own_frame(body))

    def test_a_result_is_judged_in_its_base_frame(self):
        from foamcad.cad.tolerance_health import valid_in_own_frame

        result = _Body(1000.0)  # the faces it kept carry the base's Placement
        self.assertTrue(valid_in_own_frame(result, frame=_Frame(1000.0)))
        self.assertFalse(valid_in_own_frame(result, frame=_Frame(500.0)))

    def test_no_copy_and_trusted_kept_at_the_identity(self):
        from foamcad.cad.tolerance_health import valid_in_own_frame

        body = _Body(0.0)
        body.copy = None  # a copy at the identity is a failure here
        self.assertTrue(valid_in_own_frame(body, ["operand"]))
        self.assertEqual(body.calls, [["operand"]])

    def test_every_gate_uses_the_one_rule(self):
        root = Path(__file__).resolve().parents[1] / "foamcad"
        for rel, needle in (("cad/handlers.py", "valid_in_own_frame(shape)"),
                            ("cad/handlers.py", "valid_in_own_frame(fixed, frame=frame)"),
                            ("cad/offload_compute.py", "valid_in_own_frame(result, trusted, frame=base.Placement)"),
                            ("cad/offload_compute.py", "valid_in_own_frame(fixed, frame=base.Placement)"),
                            ("cad/fuzzy_boolean.py", "valid_in_own_frame(shape, trusted, frame=frame)"),
                            ("cad/closure_health.py", "return valid_in_own_frame(shape)"),
                            ("direct/stack.py", "valid_in_own_frame(result, frame=getattr(shape, \"Placement\", None))"),
                            ("direct/handlers.py", "valid_in_own_frame(obj.Shape)"),
                            ("cad/handlers.py", '"is_valid": valid_in_own_frame(shape)'),
                            ("cad/quality_report.py", '"valid": valid_in_own_frame(shape)'),
                            ("prep/diagnose.py", "is_valid=valid_in_own_frame(shape)"),
                            ("agent/inspection.py", "valid = valid_in_own_frame(shape)"),
                            ("facade/preview.py", "else valid_in_own_frame(shape)"),
                            ("cad/history.py", "broken = not valid_in_own_frame(shape)"),
                            ("cad/step_compare.py", '"valid": valid_in_own_frame(solid)'),
                            ("prep/handlers.py", "valid_in_own_frame(base.Shape)")):
            self.assertIn(needle, (root / rel).read_text(encoding="utf-8"), rel)


class _Refinable:
    """A shape stand-in whose removeSplitter hands back ``result`` (BUG-2526)."""

    ShapeType = "Solid"

    def __init__(self, fall_back):
        self.fall_back = fall_back

    def isNull(self):
        return False

    def removeSplitter(self):
        return _Refinable(False) if not self.fall_back else _Same(self)

    def isSame(self, other):
        return False


class _Same(_Refinable):
    """removeSplitter's silent fallback: a new wrapper around the input's own TShape."""

    def __init__(self, source):
        super().__init__(False)
        self.source = source

    def isSame(self, other):
        return other is self.source


class RefineFallbackWarningTest(unittest.TestCase):
    """BUG-2526: refine that gave its input back is reported as skipped, and the unrefined shape is kept."""

    def _run(self, shape):
        import types
        from unittest import mock

        from foamcad.cad import tolerance_health as th

        printed = []
        console = types.SimpleNamespace(PrintWarning=printed.append)
        with patch_modules({"FoamApp": types.SimpleNamespace(Console=console)}), \
                mock.patch.object(th, "tight_refined", lambda merged, raw: merged):
            return th.refined(shape), printed

    def test_fallback_warns_and_keeps_the_input(self):
        shape = _Refinable(True)
        body, printed = self._run(shape)
        self.assertIs(body, shape)
        self.assertEqual(len(printed), 1)
        self.assertIn("Refine skipped", printed[0])

    def test_real_refine_is_silent(self):
        shape = _Refinable(False)
        body, printed = self._run(shape)
        self.assertIsNot(body, shape)
        self.assertEqual(printed, [])


if __name__ == "__main__":
    unittest.main()
