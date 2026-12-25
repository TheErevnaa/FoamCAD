# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038, F-14-1 and F-12-2: the one rule for a typed number (foamcad/cad/number_text.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad.number_text import Cells, read, read_list, to_plain  # noqa: E402
from foamcad.param.formula import evaluate_typed  # noqa: E402
from p38_number_cases import CASES, EXPRESSIONS  # noqa: E402

SIGNS = {"en_US": (".", ","), "en_IN": (".", ","), "de_DE": (",", "."), "de_CH": (".", "\u2019"),
         "fr_FR": (",", "\u202f")}


def value(reader, *args):
    try:
        return reader(*args)
    except ValueError:
        return None


class NumberText(unittest.TestCase):
    def test_the_table_of_cases(self):
        for form, window, text, want in CASES:
            with self.subTest(form=form, window=window, text=text):
                self.assertEqual(value(read, text, *SIGNS[form], SIGNS[window][0]), want)

    def test_the_formulas_of_the_table(self):
        for form, window, text, want in EXPRESSIONS:
            with self.subTest(form=form, window=window, text=text):
                self.assertAlmostEqual(evaluate_typed(to_plain(text, *SIGNS[form], SIGNS[window][0]), {})[0], want)

    def test_names_and_functions_stay(self):
        for text in ("wall_2 * 3", "Sheet.A1 + 2", "clamp(wall, 1, 2.5)", "<<a 1,5>>", "1.5e-3", "2 + -3", "max(1, 2)"):
            for form, window in (("en_US", "."), ("de_CH", ",")):
                with self.subTest(text=text, form=form):
                    self.assertEqual(to_plain(text, *SIGNS[form], window), text)

    def test_point_and_comma_are_decimal_in_every_format(self):
        for form, signs in SIGNS.items():
            for text, want in (("0.5", 0.5), ("12.5", 12.5), ("-2.25", -2.25), ("1.5e-3", 0.0015), ("3.", 3.0), ("+7", 7)):
                for typed in (text, text.replace(".", ",")) if text != "3." else (text,):
                    self.assertEqual(read(typed, *signs, "."), want, (form, typed))

    def test_any_space_groups_where_the_format_groups_with_one(self):
        for space in " \u00a0\u202f":
            self.assertEqual(read("1%s234,5" % space, ",", "\u202f", ","), 1234.5)
            self.assertIsNone(value(read, "1%s23" % space, ",", "\u202f", ","))
        self.assertIsNone(value(read, "1 234"))
        self.assertEqual(to_plain("<<a 1 234>> + 1 234 mm", ",", "\u202f", ","), "<<a 1 234>> + 1234 mm")
        self.assertEqual(to_plain("1 1/2", ",", "\u202f", ","), "1 1/2")

    def test_no_number(self):
        for text in ("", "abc", "nan", "inf", "1e999", "2,5 abc", "1 2"):
            self.assertIsNone(value(read, text), text)

    def test_the_text_says_why(self):
        with self.assertRaisesRegex(ValueError, r"^'1,234' is unclear: type 1234 or 1\.234\.$"):
            read("1,234", ".", ",", ",")
        with self.assertRaisesRegex(ValueError, r"^'1,2,3' is not a number\.$"):
            read("1,2,3")

    def test_cells_of_a_file(self):
        for others, text, want in (
                ((), "2,5", (2.5, "")), ((), "12,5 mm", (12.5, "mm")), ((), "1.234,5", (1234.5, "")),
                ((), "1,234.5", (1234.5, "")), ((), "1.234", (1.234, "")), ((), "1,234", None),
                (("2,5",), "1,234", (1.234, "")), (("2.5 mm",), "1,234", (1234.0, "")), (("2.5", "2,5"), "1,234", None),
                (("1,234,567",), "1,234", (1234.0, "")), (("2,5",), "1.234", None), (("2.5",), "1.234", (1.234, "")),
                (("2.5", "2,5"), "1.234", (1.234, "")), ((), "1\u2019234.5", (1234.5, "")), ((), "1\u2019234", (1234.0, "")),
                ((), "-1,5e3 mm", (-1500.0, "mm")), ((), "3.", (3.0, "")), ((), "1,2,3", None), ((), "A1", None),
                ((), "2,5 abc", (2.5, "abc")), ((), ".5", (0.5, "")), ((), "7", (7.0, ""))):
            with self.subTest(others=others, text=text):
                self.assertEqual(value(Cells((*others, text)).read, text), want)

    def test_lists(self):
        for text, count, want in (
                ("1,2,3", 0, [1, 2, 3]), ("1, 2, 3", 0, [1, 2, 3]), ("2,5", 0, [2, 5]), ("2,5", 1, [2.5]), ("1.5,2.5", 0, [1.5, 2.5]),
                ("1,5;2,5", 0, [1.5, 2.5]), ("10,5; 20,5", 0, [10.5, 20.5]), ("1,5 2,5", 0, [1.5, 2.5]),
                ("1,5\t2", 0, [1.5, 2]), ("1.5,2.5 3.5", 0, [1.5, 2.5, 3.5]), ("1.5,2.5, 3.5", 0, [1.5, 2.5, 3.5]),
                ("1,2, 3", 3, [1, 2, 3]), ("1,2 3", 3, [1, 2, 3]), ("1,5, 2,5, 3,5", 3, None), ("1,234 2", 0, [1.234, 2]),
                ("1.234,5; 2", 0, [1234.5, 2]), ("1; 2; 3", 0, [1, 2, 3]), ("-1,5 +2,5e1", 0, [-1.5, 25]),
                ("", 0, []), ("1;x", 0, None)):
            with self.subTest(text=text, count=count):
                self.assertEqual(value(read_list, text, count), want)

    def test_mass_and_density_texts(self):
        from foamcad.cad.handlers import GeometryError, _mass_kg, density_kg_m3

        for text, want in (("2.5 kg", 2.5), ("2,5 kg", 2.5), ("2,5", 2.5), ("500 g", 0.5), (" 1e3 g ", 1.0)):
            self.assertAlmostEqual(_mass_kg(text), want, msg=text)
        for text, want in (("7850", 7850), ("7.85 g/cm3", 7850), ("7,85 g/cm^3", 7850), ("7850 kg/m3", 7850)):
            self.assertAlmostEqual(density_kg_m3(text, None), want, msg=text)
        for text in ("7,850", "1,2,3 kg", "heavy", "2.5 stone"):  # 7,850: a decimal comma or a group sign
            with self.assertRaises(GeometryError, msg=text):
                _mass_kg(text)
            with self.assertRaises(GeometryError, msg=text):
                density_kg_m3(text, None)


if __name__ == "__main__":
    unittest.main()
