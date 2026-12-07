# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (R5-m67): viewport quality knobs map onto FoamCAD's own View parameters."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import viewport_quality as vq  # noqa: E402


class _Params:
    def __init__(self, **values):
        self.values = dict(values)

    def GetInt(self, key, default):
        return self.values.get(key, default)

    def SetInt(self, key, value):
        self.values[key] = value


class TestKnobs(unittest.TestCase):
    def test_the_three_knobs_write_the_stock_view_keys(self):
        self.assertEqual({k.stock_key for k in vq.KNOBS},
                         {"AntiAliasing", "TransparentObjectRenderType", "RenderCache"})
        self.assertEqual(vq.GROUP, "User parameter:BaseApp/Preferences/View")

    def test_choice_and_stock_value_round_trip(self):
        for knob in vq.KNOBS:
            for index, choice in enumerate(knob.choices):
                value = knob.stock_value(choice)
                self.assertEqual(knob.choice_for(value), choice)
                self.assertEqual(index, knob.choices.index(choice))

    def test_antialiasing_uses_foamcads_msaa_codes(self):
        knob = vq.knob("AntiAliasing")
        self.assertEqual(knob.stock_value("Off"), 0)
        self.assertEqual(knob.stock_value("MSAA 2x"), 2)
        self.assertEqual(knob.stock_value("MSAA 4x"), 3)
        self.assertEqual(knob.stock_value("MSAA 8x"), 4)
        self.assertTrue(knob.needs_new_view)

    def test_transparency_and_cache_apply_at_once(self):
        self.assertFalse(vq.knob("RenderCache").needs_new_view)
        self.assertFalse(vq.knob("TransparentObjectRenderType").needs_new_view)

    def test_unknown_stock_value_reads_as_the_default(self):
        knob = vq.knob("RenderCache")
        self.assertEqual(knob.choice_for(99), knob.choices[0])

    def test_load_and_save_use_the_params(self):
        params = _Params(AntiAliasing=3)
        self.assertEqual(vq.load(params)["AntiAliasing"], "MSAA 4x")
        self.assertEqual(vq.load(params)["RenderCache"], "Auto")
        changed = vq.save(params, {"AntiAliasing": "MSAA 8x", "RenderCache": "Off"})
        self.assertEqual(params.values["AntiAliasing"], 4)
        self.assertEqual(params.values["RenderCache"], 2)
        self.assertEqual(changed, ["AntiAliasing", "RenderCache"])

    def test_save_reports_only_what_changed(self):
        params = _Params(RenderCache=1)
        self.assertEqual(vq.save(params, {"RenderCache": "On"}), [])

    def test_unknown_knob_or_choice_is_refused(self):
        with self.assertRaises(ValueError):
            vq.knob("Shadows")
        with self.assertRaises(ValueError):
            vq.save(_Params(), {"RenderCache": "Sometimes"})


if __name__ == "__main__":
    unittest.main()
