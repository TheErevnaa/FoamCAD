# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6: the pure half of the Part properties sections (no Qt, no FoamCAD)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

import part_properties_ui as ui  # noqa: E402


def row(density=0.0, custom=None):
    return {"density_kg_m3": density, "custom": dict(custom or {})}


class TestSharedState(unittest.TestCase):
    def test_equal_density_is_shared_and_differing_is_none(self):
        parts = ["a", "b"]
        props = {"a": row(7850), "b": row(7850)}
        state = ui.shared_state(parts, props.get, lambda p: 1.0)
        self.assertEqual(state["density"], 7850)
        self.assertEqual(state["mass"], 2.0)
        props["b"] = row(2700)
        self.assertIsNone(ui.shared_state(parts, props.get, lambda p: 1.0)["density"])

    def test_only_custom_rows_all_parts_agree_on_are_shown(self):
        props = {"a": row(custom={"Finish": "Raw", "Lot": "1"}), "b": row(custom={"Finish": "Raw", "Lot": "2"})}
        self.assertEqual(ui.shared_state(["a", "b"], props.get, lambda p: None)["custom"], {"Finish": "Raw"})

    def test_mass_unknown_when_any_part_has_none(self):
        props = {"a": row(1), "b": row(1)}
        masses = {"a": 1.0, "b": None}
        self.assertIsNone(ui.shared_state(["a", "b"], props.get, masses.get)["mass"])


class TestChangedParams(unittest.TestCase):
    initial = {"density": 0.0, "custom": {"Finish": "Raw", "Lot": "1"}, "mass": None}

    def test_nothing_changed_sends_nothing(self):
        self.assertEqual(ui.changed_params(self.initial, 0.0, [("Finish", "Raw"), ("Lot", "1")], True, ""), {})

    def test_removed_row_is_sent_as_empty_value(self):
        out = ui.changed_params(self.initial, 0.0, [("Finish", "Raw")], False, "")
        self.assertEqual(out, {"custom": {"Lot": ""}})

    def test_new_and_edited_rows(self):
        out = ui.changed_params(self.initial, 0.0, [("Finish", "Anodised"), ("Lot", "1"), ("Vendor", "Acme")], False, "")
        self.assertEqual(out, {"custom": {"Finish": "Anodised", "Vendor": "Acme"}})

    def test_library_pick_sends_material_density_and_colour(self):
        out = ui.changed_params(self.initial, 7850.0, [("Finish", "Raw"), ("Lot", "1")], True, "Steel")
        self.assertEqual(out, {"density": 7850.0, "material": "Steel", "apply_appearance": True})

    def test_unknown_density_left_at_zero_is_not_sent(self):
        initial = {"density": None, "custom": {}, "mass": None}
        self.assertEqual(ui.changed_params(initial, 0.0, [], False, ""), {})

    def test_blank_name_rows_are_ignored(self):
        self.assertEqual(ui.changed_params(self.initial, 0.0, [("", "x"), ("Finish", "Raw"), ("Lot", "1")], False, ""), {})


if __name__ == "__main__":
    unittest.main()
