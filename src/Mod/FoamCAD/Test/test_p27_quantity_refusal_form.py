"""BUG-3636/BUG-3691: "40 mm" and {"value", "unit"} are taken as Quantities; a refusal names the form.

"height must be a length Quantity (e.g. 10 mm); got str '40 mm'" suggested the very
text it refused; the only accepted form is {"$type": "quantity", "value": 40, "unit": "mm"}.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import params  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.facade.value_types import AnyOf, STRING, QuantityType, Vector, coerce_quantities  # noqa: E402

FORM = '{"$type": "quantity", "value": '


class QuantityRefusalForm(unittest.TestCase):
    def test_text_and_number_name_the_wire_form(self):
        length, angle = QuantityType("length"), QuantityType("angle")
        self.assertIn(FORM + '10, "unit": "mm"}', length.reason("40 mm"))
        self.assertIn(FORM + '40, "unit": "mm"}', length.reason(40))
        self.assertIn('"unit": "deg"', angle.reason("45"))
        self.assertIn('"unit": "mm3"', QuantityType("volume").reason(2.0))

    def test_no_hint_where_the_form_was_right(self):
        length = QuantityType("length", positive=True, bare_ok=True)
        self.assertEqual(length.reason(Quantity(-1, "mm")), "")
        self.assertEqual(length.reason(-1), "")  # a plain number is a valid form here
        self.assertEqual(length.reason(None), "")

    def test_text_and_untagged_dict_coerce(self):
        length = QuantityType("length")
        self.assertEqual(coerce_quantities(length, "40 mm"), Quantity(40.0, "mm"))
        self.assertEqual(coerce_quantities(length, "-10mm"), Quantity(-10.0, "mm"))
        self.assertEqual(coerce_quantities(length, {"value": 2, "unit": "in"}), Quantity(2, "in"))
        self.assertEqual(coerce_quantities(QuantityType("angle"), "45 deg"), Quantity(45.0, "deg"))
        vec = coerce_quantities(Vector(length, 3), ["1 mm", {"value": 2, "unit": "mm"}, Quantity(3, "mm")])
        self.assertEqual(vec, [Quantity(1.0, "mm"), Quantity(2, "mm"), Quantity(3, "mm")])

    def test_unchanged_where_no_unit_or_wrong_dimension(self):
        length = QuantityType("length")
        for value in (40, "40", "40 deg", "mm", {"value": 1}, None):
            self.assertIs(coerce_quantities(length, value), value)
        either = AnyOf(STRING, length)
        self.assertEqual(coerce_quantities(either, "40 mm"), "40 mm")  # text was already a valid form

    def test_check_takes_text_lengths_drag(self):
        params_in = {"assembly": "Assembly", "target": "Link", "translation": ["-10 mm", "0 mm", "5 mm"]}
        params.check("CAD.ASSEMBLY.DRAG", params_in)
        self.assertEqual(params_in["translation"][0], Quantity(-10.0, "mm"))

    def test_check_message_carries_the_form(self):
        op, key = next((op, key) for op, spec in params.SPEC.items() for key, p in spec.items()
                       if isinstance(p.type, QuantityType) and p.type.dimension == "length"
                       and not p.type.bare_ok)
        with self.assertRaises(Exception) as caught:
            params.check(op, {key: "forty"}, draft=True)
        self.assertIn(FORM, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
