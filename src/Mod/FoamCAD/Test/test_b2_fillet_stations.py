# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-7: the Fillet panel's tables and request (`Gui.fillet_stations`), pure."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import fillet_stations as fs  # noqa: E402


def q(v):
    return Quantity(v, "mm")


class TablesAsText(unittest.TestCase):
    def test_stations_round_trip(self):
        rows = [(0.25, 8.0), (0.6, 5.5)]
        text = fs.stations_text(rows)
        self.assertEqual(text, "0.25:8; 0.6:5.5")
        self.assertEqual([(s["at"], s["radius"].value) for s in fs.parse_stations(text)], rows)
        self.assertEqual(fs.parse_stations("  "), [])

    def test_a_malformed_station_says_how_to_write_one(self):
        for text in ("0.25", "0.25:8:1", "a:8"):
            with self.assertRaisesRegex(ValueError, "at:radius"):
                fs.parse_stations(text)

    def test_station_rows_are_checked_in_order_between_the_ends(self):
        fs.check_stations([(0.2, 3.0), (0.7, 4.0)])
        with self.assertRaisesRegex(ValueError, "Station 2 is at 0.1.*increasing order"):
            fs.check_stations([(0.2, 3.0), (0.1, 4.0)])
        with self.assertRaisesRegex(ValueError, "Station 1 is at 1"):
            fs.check_stations([(1.0, 3.0)])
        with self.assertRaisesRegex(ValueError, "radius must be greater than zero"):
            fs.check_stations([(0.5, 0.0)])

    def test_next_station_goes_halfway_to_the_end_at_the_mean_radius(self):
        self.assertEqual(fs.next_station([], 4.0), (0.5, 4.0))
        self.assertEqual(fs.next_station([(0.5, 4.0), (0.75, 6.0)], 1.0), (0.875, 5.0))

    def test_rows_round_trip(self):
        rows = [{"edges": [1, 2], "radius": 3.0}, {"edges": [4], "radius": 5.5}]
        self.assertEqual(fs.rows_text(rows), "1,2:3; 4:5.5")
        self.assertEqual(fs.parse_rows("1,2:3; 4:5.5"), rows)
        self.assertEqual(fs.parse_rows("1 2 : 3"), [{"edges": [1, 2], "radius": 3.0}])
        for text in ("3", "a:3", "0:3", ":3", "1:x"):
            with self.assertRaisesRegex(ValueError, "edges:radius"):
                fs.parse_rows(text)


class Request(unittest.TestCase):
    VALUES = {"radius_mode": "Constant", "radius": 2.0, "radius_start": 2.0, "radius_end": 4.0,
              "stations": "", "radius_rows": "", "width": 3.0, "propagate": True, "method": "Edge"}

    def req(self, edges=(3,), faces=(), **change):
        return fs.request(dict(self.VALUES, **change), "Block", list(edges), faces)

    def test_plain_constant_and_variable_keep_their_payloads(self):
        self.assertEqual(self.req(), ("CAD.FILLET", {"base": "Block", "edges": [3], "radius": 2.0}))
        op, params = self.req(radius_mode="Variable", stations="0.25:8")
        self.assertEqual(op, "CAD.FILLET.VARIABLE")
        self.assertEqual((params["radius_start"], params["radius_end"]), (2.0, 4.0))
        self.assertEqual(params["stations"][0]["at"], 0.25)
        self.assertNotIn("radius", params)

    def test_radius_rows_and_the_remaining_edges(self):
        op, params = self.req(edges=(1, 2, 3), radius_rows="1,2:5")
        self.assertEqual(op, "CAD.FILLET")
        self.assertEqual(params["rows"], [{"edges": [1, 2], "radius": q(5.0)},
                                          {"edges": [3], "radius": 2.0}])
        self.assertNotIn("edges", params)
        _op, all_named = self.req(edges=(1, 2), radius_rows="1:5; 2:6")
        self.assertEqual(len(all_named["rows"]), 2)

    def test_chordal_width(self):
        self.assertEqual(self.req(radius_mode="Chordal width"),
                         ("CAD.FILLET", {"base": "Block", "edges": [3], "width": 3.0}))

    def test_full_round_needs_one_face_or_three(self):
        op, params = self.req(edges=(), faces=(5,), radius_mode="Full round")
        self.assertEqual((op, params["full_round"]), ("CAD.FILLET", {"face": 5}))
        _op, params = self.req(edges=(), faces=(5, 1, 2), radius_mode="Full round")
        self.assertEqual(params["full_round"], {"face": 5, "sides": [1, 2]})
        with self.assertRaisesRegex(ValueError, "centre face alone"):
            self.req(edges=(), faces=(5, 1), radius_mode="Full round")
        with self.assertRaisesRegex(ValueError, "select the face to round away"):
            self.req(radius_mode="Full round")

    def test_advanced_options_route_to_the_suite(self):
        _op, params = self.req(propagate=False)
        self.assertEqual((params["propagate"], params["radius"]), (False, 2.0))
        _op, params = self.req(method="Rolling ball")
        self.assertEqual(params["method"], "rolling_ball")
        op, params = self.req(radius_mode="Variable", stations="0.5:6", propagate=False)
        self.assertEqual(op, "CAD.FILLET")
        self.assertEqual(params["rows"][0]["stations"][0]["at"], 0.5)
        self.assertEqual(params["rows"][0]["edges"], [3])

    def test_no_edges_is_asked_for(self):
        with self.assertRaisesRegex(ValueError, "select the edge"):
            self.req(edges=())

    def test_each_mode_shows_its_own_fields_and_tables(self):
        self.assertEqual(fs.shown_fields("Constant"), {"radius", "setback", "propagate", "method"})
        self.assertEqual(fs.shown_fields("Variable"), {"radius_start", "radius_end", "propagate", "method"})
        self.assertEqual(fs.shown_fields("Chordal width"), {"width", "propagate", "method"})
        self.assertEqual(fs.shown_tables("Constant"), ("rows",))
        self.assertEqual(fs.shown_tables("Variable"), ("stations",))
        self.assertEqual(fs.shown_tables("Full round"), ())


class RememberedMode(unittest.TestCase):
    """BUG-2542: Variable is never remembered (its Stations are text, which a form never remembers), nor a mode
    that needs this opening's picks; Constant, Chordal width and Conic are complete with numbers alone."""

    def test_only_modes_complete_with_numbers_are_remembered(self):
        import types  # noqa: PLC0415

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _module_stubs import ModuleStubs  # noqa: PLC0415

        stubs = ModuleStubs({})
        for name in ("FoamApp", "FoamGui"):
            if name not in sys.modules:
                stubs.stubs[name] = types.ModuleType(name)  # only while options_host imports
        with stubs:
            from Gui.options_host import OptionField, rememberable  # noqa: PLC0415

        field = OptionField("radius_mode", "Radius", "choice", "Constant", fs.MODES, remember=fs.REMEMBERED_MODES)
        self.assertEqual([m for m in fs.MODES if rememberable(field, m)], ["Constant", "Chordal width", "Conic"])
        self.assertTrue(set(fs.REMEMBERED_MODES) <= set(fs.MODES))
        source = (ROOT / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("remember=fs.REMEMBERED_MODES,", source)


if __name__ == "__main__":
    unittest.main()
