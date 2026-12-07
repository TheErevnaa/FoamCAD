# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G, BUG-2741: ``deviation_mm`` takes a plain number (mm) or a length Quantity on every op that
declares it, and the File > Export GUI always sends a Quantity."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from foamcad.facade import Quantity, params  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from foamcad.publish import handlers  # noqa: E402
from foamcad.publish.handlers import PublishError  # noqa: E402
from test_param_gui import _STUBS  # noqa: E402  FoamApp / FoamGui stand-ins under plain CPython

with _STUBS:
    from Gui import commands_export as CE  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

OPS = sorted(op for op, keys in SPEC.items() if "deviation_mm" in keys)
EXPORTS = sorted(handlers.EXPORT_FORMATS)


def _deviation(value, op="DOC.EXPORT.STL"):
    ctx = SimpleNamespace(command=SimpleNamespace(params={"deviation_mm": value}, command_id=op))
    return handlers._deviation_mm(ctx, [])


class TestDeviationContract(unittest.TestCase):
    def test_every_export_format_declares_deviation(self):
        self.assertTrue(set(EXPORTS) <= set(OPS), sorted(set(EXPORTS) - set(OPS)))

    def test_spec_takes_bare_and_quantity_on_every_op(self):
        for op in OPS:
            with self.subTest(op=op):
                kind = SPEC[op]["deviation_mm"].type
                for value in (0.1, 1, Quantity(0.1, "mm"), Quantity(0.01, "cm")):
                    self.assertTrue(kind.accepts(value), f"{op} refuses deviation_mm={value!r}")
                self.assertFalse(kind.accepts("0.1"))
                self.assertFalse(kind.accepts(Quantity(1, "deg")))
                # the facade's bare-float gate (dispatch, Contract A.3) reads the same declaration
                self.assertTrue(params.bare_number_allowed(op, "deviation_mm"))
                self.assertIn("plain number", kind.text)

    def test_handler_converts_bare_and_quantity_the_same_on_every_op(self):
        for op in OPS:
            with self.subTest(op=op):
                self.assertEqual(_deviation(0.1, op), 0.1)
                self.assertEqual(_deviation(1, op), 1.0)
                self.assertEqual(_deviation(Quantity(0.1, "mm"), op), 0.1)
                self.assertAlmostEqual(_deviation(Quantity(0.01, "cm"), op), 0.1)

    def test_handler_refuses_with_a_reason(self):
        for bad, why in ((0, "positive finite"), (-0.5, "positive finite"), (Quantity(0, "mm"), "positive finite"),
                         ("0.1", "is a length"), (True, "is a length"), (float("nan"), "positive finite")):
            with self.subTest(value=bad):
                with self.assertRaisesRegex(PublishError, why):
                    _deviation(bad)


class TestGuiExportParams(unittest.TestCase):
    def test_plain_save_sends_quantities(self):
        # the values a Save in the file dialog writes with (fresh tool memory), as Export.Activated builds them
        for op in CE.MESH_FORMATS + ("DOC.EXPORT.GLTF", "DOC.EXPORT.STEP"):
            with self.subTest(op=op):
                fields = CE.option_fields(op, has_selection=False, exists=False, deviation=0.1)
                values = CE.quick_values(fields, {})
                if "feature_angle" in values:
                    values["feature_angle"] = 30.0
                out = CE.export_params(op, values, [])
                if op in CE.MESH_FORMATS:
                    self.assertEqual(out["deviation_mm"], Quantity(0.1, "mm"))
                if "feature_angle" in values:
                    self.assertEqual(out["feature_angle"], Quantity(30.0, "deg"))
                params.check(op, dict(out, path="C:/x." + op.rsplit(".", 1)[1].lower()))

    def test_quantity_values_pass_through(self):
        out = CE.export_params("DOC.EXPORT.STL", {"deviation": Quantity(0.02, "cm")}, [])
        self.assertEqual(out["deviation_mm"], Quantity(0.02, "cm"))


if __name__ == "__main__":
    unittest.main()
