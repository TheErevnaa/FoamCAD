"""BUG-068: declared-dimensionless parameters accept a bare number.

CAD.ASSEMBLY.EXPLODE factor=1.0 was refused as "a bare number ... must be a
Quantity with an explicit unit (Contract A.3)". A ratio has no unit to forget,
so params.DIMENSIONLESS exempts it; lengths and angles still need units.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad.units import UnitError, to_scalar  # noqa: E402
from foamcad.facade import params  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


class DimensionlessContractTests(unittest.TestCase):
    def test_declared_keys_exist_on_their_ops(self):
        for op, keys in params.DIMENSIONLESS.items():
            with self.subTest(op=op):
                self.assertIn(op, params.DECLARED)
                self.assertLessEqual(keys, params.DECLARED[op])

    def test_explode_factor_and_import_scale_are_dimensionless(self):
        self.assertTrue(params.bare_number_allowed("CAD.ASSEMBLY.EXPLODE", "factor"))
        for fmt in ("STEP", "IGES", "BREP", "STL", "OBJ", "GLTF"):
            self.assertTrue(params.bare_number_allowed(f"DOC.IMPORT.{fmt}", "scale"))

    def test_lengths_and_angles_are_not(self):
        for op, key in (("CAD.FILLET", "radius"), ("CAD.PAD", "length"),
                        ("CAD.PATTERN.CIRCULAR", "angle"), ("CAD.ASSEMBLY.EXPLODE", "moves"),
                        ("PARAM.SET", "value"), ("DIRECT.PULL.PLANAR", "distance")):
            with self.subTest(op=op, key=key):
                self.assertFalse(params.bare_number_allowed(op, key))

    def test_to_scalar_bare_number_is_opt_in(self):
        self.assertEqual(to_scalar(1.5, bare_ok=True), 1.5)
        self.assertEqual(to_scalar(2, bare_ok=True), 2.0)
        self.assertEqual(to_scalar(Quantity(0.5, "ratio"), bare_ok=True), 0.5)
        for bad in (True, "1.0", float("nan")):
            with self.subTest(bad=bad), self.assertRaises(UnitError):
                to_scalar(bad, bare_ok=True)
        with self.assertRaises(UnitError):  # default unchanged: area-as-scalar callers
            to_scalar(1.5)
        with self.assertRaises(UnitError):
            to_scalar(Quantity(1.0, "mm"), bare_ok=True)

    def test_every_dimensionless_reader_accepts_a_bare_number(self):
        """Each op in DIMENSIONLESS must read its key with bare_ok (or a
        number check), or the boundary would pass a value the handler refuses."""
        readers = {
            "factor": ROOT / "foamcad" / "cad" / "assembly_configs.py",
            "scale": ROOT / "foamcad" / "prep" / "handlers.py",
            "value": ROOT / "foamcad" / "cad" / "features.py",
        }
        for key, path in readers.items():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                     and getattr(n.func, "id", None) == "to_scalar"
                     and any(k.arg == "bare_ok" for k in n.keywords)]
            with self.subTest(key=key):
                self.assertTrue(calls, f"{path.name} reads {key!r} without bare_ok")


class FacadeBoundaryTests(unittest.TestCase):
    """Facade.execute end to end with stand-in handlers (no FoamCAD)."""

    def setUp(self):
        from foamcad.capability import CapabilityRegistry  # noqa: PLC0415
        from foamcad.facade import Facade  # noqa: PLC0415
        from foamcad.revision import OperationJournal, RevisionGraph, SoftwareStamp  # noqa: PLC0415
        from foamcad.semantic import RegionTable  # noqa: PLC0415

        self.graph = RevisionGraph(root_actor="user", software=SoftwareStamp(
            foamcad="0.0.1", core="1.1.1", occt="7.8.1"))
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=self.journal)
        self.seen = []
        for op in ("CAD.ASSEMBLY.EXPLODE", "CAD.FILLET", "DOC.IMPORT.STL"):
            self.facade.register(op, lambda ctx: self.seen.append(dict(ctx.command.params)))

    def _run(self, op, **params_):
        from foamcad.facade import Actor, Command, Source  # noqa: PLC0415
        return self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"key-{len(self.journal)}", params=params_))

    def test_bare_explode_factor_is_accepted(self):
        # `name` is required (the explode handler saves a named config); the
        # Facade refuses the call without it since the P1 spec table.
        result = self._run("CAD.ASSEMBLY.EXPLODE", assembly="Assembly", name="Exploded", factor=1.0)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.seen[-1]["factor"], 1.0)

    def test_bare_import_scale_is_accepted(self):
        result = self._run("DOC.IMPORT.STL", path="C:/x.stl", scale=0.001)
        self.assertTrue(result.succeeded, result.message)

    def test_bare_length_is_still_refused_with_ratio_hint(self):
        result = self._run("CAD.FILLET", base="Box", radius=1.0)
        self.assertFalse(result.succeeded)
        self.assertIn("Contract A.3", result.message)
        self.assertIn("'ratio'", result.message)
        self.assertEqual(self.seen, [])

    def test_camera_floats_follow_the_contract(self):
        """BUG-2300: scale 2.5 is declared dimensionless; fov and lengths are Quantities; a bare float fov
        is refused by Contract A.3 (the message names the Quantity form)."""
        for op in ("CAD.CAMERA.SET", "CAD.CAMERA.RENDER"):
            self.facade.register(op, lambda ctx: self.seen.append(dict(ctx.command.params)))
        ok = self._run("CAD.CAMERA.SET", name="F", eye=[0, 0, 500], target=[0, 0, 0],
                       projection="orthographic", scale=2.5)
        self.assertTrue(ok.succeeded, ok.message)
        ok = self._run("CAD.CAMERA.SET", name="G", eye=[300, -400, 200], target=[0, 0, 0],
                       fov=Quantity(37.5, "deg"), sensor_height=Quantity(23.9, "mm"))
        self.assertTrue(ok.succeeded, ok.message)
        ok = self._run("CAD.CAMERA.RENDER", path="/x.png", scale=2.5, tolerance=Quantity(0.05, "mm"),
                       scale_bar=Quantity(12.5, "mm"))
        self.assertTrue(ok.succeeded, ok.message)
        for fov in (40, 37.5):  # a plain number is degrees, int or float alike (what was accepted before)
            ok = self._run("CAD.CAMERA.SET", name="H", eye=[1, 2, 3], target=[0, 0, 0], fov=fov)
            self.assertTrue(ok.succeeded, ok.message)
        ok = self._run("CAD.CAMERA.RENDER", path="/x.png", tolerance=0.05, scale_bar=12.5)
        self.assertTrue(ok.succeeded, ok.message)
        bad = self._run("CAD.CAMERA.SET", name="H", eye=[1, 2, 3], target=[0, 0, 0], fov=Quantity(37.5, "mm"))
        self.assertFalse(bad.succeeded, "an angle in mm is refused by the schema")
        bad = self._run("CAD.CAMERA.SET", name="H", eye=[1, 2, 3], target=[0, 0, 0], fov=-5.0)
        self.assertFalse(bad.succeeded, "a non-positive fov is refused by the schema")

    def test_an_old_workflow_step_with_plain_camera_numbers_still_validates(self):
        from foamcad.agent.workflow import WorkflowService  # noqa: PLC0415

        steps = [{"schema_version": 1, "command_id": "CAD.CAMERA.SET", "params": {"name": "Hero", "eye": [1, 2, 3], "target": [0, 0, 0],
                                                             "fov": 40, "sensor_height": 24}},
                 {"schema_version": 1, "command_id": "CAD.CAMERA.SET", "params": {"name": "Lens", "eye": [1, 2, 3], "target": [0, 0, 0],
                                                             "focal_length": 35.5}}]
        self.assertEqual(len(WorkflowService.validate_steps(steps)), 2)


class FloatClassScan(unittest.TestCase):
    """BUG-2300 class scan over the whole op registry: a parameter whose published type takes a plain
    non-integer number must be one Contract A.3 lets through (params.DIMENSIONLESS); otherwise a JSON client
    that sends 2.5 is told by the schema it may, then refused by the guard."""

    PROBES = (2.5, 0.5, 37.5, 0.001, -0.5, 1500.5)
    #: The value's dimension is the parameter's own, known only at run time; params.py states why PARAM.SET
    #: is not dimensionless (a bare value is stored unconverted). A dimensionless parameter takes
    #: Quantity(v, 'ratio'), a length Quantity(v, 'mm'); ints (integer parameters) pass A.3.
    RUNTIME_DIMENSION = {("PARAM.REGISTER", k) for k in ("default", "maximum", "minimum", "value")} | {
        ("PARAM.REPLACE", k) for k in ("default", "maximum", "minimum", "value")} | {("PARAM.SET", "value")}

    def test_no_schema_offers_a_float_the_guard_refuses(self):
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

        found = []
        for op, keys in sorted(SPEC.items()):
            for key, spec in keys.items():
                if (op, key) in self.RUNTIME_DIMENSION or params.bare_number_allowed(op, key):
                    continue
                taken = [v for v in self.PROBES if spec.type.accepts(v)]
                if taken:
                    found.append((op, key, taken[0]))
        self.assertEqual(found, [], "declare it dimensionless in params.DIMENSIONLESS, or give it a unit "
                                    "(a QuantityType) in param_spec")

    def test_the_runtime_dimension_list_is_still_needed(self):
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

        for op, key in sorted(self.RUNTIME_DIMENSION):
            with self.subTest(op=op, key=key):
                self.assertTrue(any(SPEC[op][key].type.accepts(v) for v in self.PROBES))
                self.assertFalse(params.bare_number_allowed(op, key))


if __name__ == "__main__":
    unittest.main()
