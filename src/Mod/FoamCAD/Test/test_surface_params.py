# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-46: what each Surface-tab command sends to its op (`Gui.surface_params`)."""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import surface_params as sp  # noqa: E402


def q(value, unit="mm"):
    return Quantity(value, unit)


class HelperTest(unittest.TestCase):
    def test_refs_keep_order_drop_duplicates_and_filter_kinds(self):
        picks = [("A", "Edge2", None), ("A", "Face1", None), ("A", "Edge2", None), ("B", "", None)]
        self.assertEqual(sp.refs(picks, ("Edge",)), ["A.Edge2", "B"])
        self.assertEqual(sp.refs(picks, ("Edge",), objects=False), ["A.Edge2"])
        # "EdgeX" is not an edge reference.
        self.assertEqual(sp.refs([("A", "EdgeX", None)], ("Edge",)), [])

    def test_numbers_and_triples(self):
        self.assertEqual(sp.numbers("10, 20; 30", "S"), [10.0, 20.0, 30.0])
        self.assertEqual(sp.triples("0,0,0; 1,2,3", "P"), [[q(0.0), q(0.0), q(0.0)], [q(1.0), q(2.0), q(3.0)]])
        with self.assertRaisesRegex(ValueError, "x, y, z"):
            sp.triples("1, 2", "P")
        with self.assertRaisesRegex(ValueError, "numbers"):
            sp.numbers("a, 2", "S")

    def test_nearest_ends(self):
        a = ((0, 0, 0), (10, 0, 0))
        b = ((30, 0, 0), (12, 0, 0))
        self.assertEqual(sp.nearest_ends(a, b), ("end", "end"))

    def test_default_stations_are_inside_and_rounded(self):
        self.assertEqual(sp.default_stations(0.0, 600.0), [100.0, 200.0, 300.0, 400.0, 500.0])
        cuts = sp.default_stations(-1.0, 1.0, 3)
        self.assertEqual(cuts, [-0.5, 0.0, 0.5])


class CurveTest(unittest.TestCase):
    def test_spline_prefers_two_picked_vertices(self):
        picks = [("Box", "Vertex1", None), ("Box", "Vertex3", None)]
        self.assertEqual(sp.spline("spline", picks, {"closed": False, "points": "0,0,0"}),
                         {"kind": "spline", "closed": False, "vertices": ["Box.Vertex1", "Box.Vertex3"]})

    def test_spline_falls_back_to_typed_points_or_refuses(self):
        payload = sp.spline("polyline", [], {"closed": True, "points": "0,0,0; 10,0,0"})
        self.assertEqual(payload["points"][1], [q(10.0), q(0.0), q(0.0)])
        self.assertTrue(payload["closed"])
        with self.assertRaises(ValueError):
            sp.spline("spline", [("Box", "Vertex1", None)], {"closed": False, "points": " "})

    def test_spline_from_typed_poles(self):
        values = {"closed": False, "points": "0,0,0; 10,5,0; 20,0,0", "points_are": "Poles", "degree": 2}
        payload = sp.spline("spline", [], values)
        self.assertEqual((payload["degree"], payload["poles"][1]), (2, [q(10.0), q(5.0), q(0.0)]))
        self.assertNotIn("points", payload)
        payload = sp.spline("spline", [], dict(values, points_are="Through points"))
        self.assertEqual((sorted(payload), len(payload["points"])), (["closed", "kind", "points"], 3))

    def test_spline_end_tangents_typed(self):
        """BUG-2499: Start / End tangent are sent as [x, y, z] when typed, not at all when empty."""
        values = {"closed": False, "points": "0,0,0; 10,5,0; 20,0,0", "start_tangent": "0, 0, 1",
                  "end_tangent": ""}
        payload = sp.spline("spline", [], values)
        self.assertEqual((payload["start_tangent"], "end_tangent" in payload), ([0.0, 0.0, 1.0], False))
        picks = [("Box", "Vertex1", None), ("Box", "Vertex3", None)]
        self.assertEqual(sp.spline("spline", picks, dict(values, end_tangent="1,0,0"))["end_tangent"], [1.0, 0.0, 0.0])
        self.assertNotIn("start_tangent", sp.spline("polyline", [], values))
        with self.assertRaises(ValueError):
            sp.spline("spline", [], dict(values, start_tangent="1, 0"))

    def test_spline_fits_one_picked_edge(self):
        values = {"closed": True, "points": "", "pole_count": 48, "tolerance": 0.0}
        self.assertEqual(sp.spline("spline", [("OML_S03", "Edge1", None)], values),
                         {"kind": "spline", "fit": "OML_S03.Edge1", "pole_count": 48})
        payload = sp.spline("spline", [("OML_S03", "Edge1", None)], dict(values, tolerance=2.0))
        self.assertEqual(payload["tolerance"], q(2.0))
        with self.assertRaises(ValueError):  # a polyline never fits
            sp.spline("polyline", [("OML_S03", "Edge1", None)], values)

    def test_spline_fit_tolerance_accepts_the_units_combo_quantity(self):
        """BUG-481: the Fit tolerance field is a length (a Quantity), in any unit."""
        values = {"closed": True, "points": "", "pole_count": 48}
        picks = [("OML_S03", "Edge1", None)]
        payload = sp.spline("spline", picks, dict(values, tolerance=Quantity(0.5, "cm")))
        self.assertEqual(payload["tolerance"], q(5.0))
        payload = sp.spline("spline", picks, dict(values, tolerance=Quantity(0.0, "in")))
        self.assertNotIn("tolerance", payload)

    def test_helix(self):
        values = {"radius": q(10), "pitch": q(5), "height": q(20), "angle": q(0, "deg"),
                  "axis": "Z", "x": q(1), "y": q(2), "z": q(3), "left_handed": True}
        payload = sp.helix(values)
        self.assertEqual(payload["kind"], "helix")
        self.assertEqual(payload["position"], [q(1), q(2), q(3)])
        self.assertIs(payload["left_handed"], True)

    def test_iso_needs_one_face(self):
        self.assertEqual(sp.iso([("W", "Face2", None)], {"direction": "V", "parameter": 0.25}),
                         {"kind": "iso", "face": "W.Face2", "direction": "v", "parameter": 0.25})
        with self.assertRaises(ValueError):
            sp.iso([("W", "Edge1", None)], {"direction": "U", "parameter": 0.5})

    def test_project_first_pick_is_source_and_own_object_is_not_a_target(self):
        picks = [("C", "Edge1", None), ("C", "Face1", None), ("Body", "Face3", None), ("Hull", "", None)]
        payload = sp.project(picks, {"mode": "Direction", "direction": "-Z"})
        self.assertEqual(payload, {"source": "C.Edge1", "targets": ["Body.Face3", "Hull"],
                                   "mode": "direction", "direction": [0.0, 0.0, -1.0]})
        normal = sp.project(picks, {"mode": "Normal", "direction": "-Z"})
        self.assertNotIn("direction", normal)
        with self.assertRaises(ValueError):
            sp.project([("C", "Edge1", None), ("C", "Face1", None)], {"mode": "Normal", "direction": "Z"})

    def test_intersect_and_stations(self):
        self.assertEqual(sp.intersect([("A", "", None), ("B", "Face1", None)]),
                         {"kind": "pair", "a": "A", "b": "B.Face1"})
        with self.assertRaises(ValueError):
            sp.intersect([("A", "", None)])
        self.assertEqual(sp.stations("Hull", {"axis": "X", "stations": "100, 200"}),
                         {"kind": "stations", "target": "Hull", "axis": "X", "stations": [q(100.0), q(200.0)]})
        with self.assertRaises(ValueError):
            sp.stations("Hull", {"axis": "X", "stations": ""})

    def test_blend_curve_pairs_continuity_and_tension(self):
        values = {"start_end": "end", "end_end": "start", "start_continuity": "G1",
                  "end_continuity": "G2", "start_tension": 1.5, "end_tension": 0.5}
        payload = sp.blend_curve([("A", "", None), ("B", "Edge1", None)], values)
        self.assertEqual(payload, {"start": "A", "start_end": "end", "end": "B.Edge1", "end_end": "start",
                                   "continuity": ["G1", "G2"], "tension": [1.5, 0.5]})


def rows(**lists):
    """{key: [ref | (ref, {option: value})]} -> the rows a PickList hands its tool."""
    out = {}
    for key, entries in lists.items():
        out[key] = []
        for entry in entries:
            ref, options = (entry, {}) if isinstance(entry, str) else entry
            out[key].append(dict(options, ref=ref))
    return out


class SurfaceTest(unittest.TestCase):
    EDGES = ["S.Edge%d" % i for i in range(1, 6)]

    def test_network_boundary_fill(self):
        payload = sp.network(rows(curves=self.EDGES[:4]), {"fill_type": "Coons"})
        self.assertEqual(payload, {"boundaries": ["S.Edge1", "S.Edge2", "S.Edge3", "S.Edge4"],
                                   "fill_type": "coons"})
        self.assertEqual(sp.network_mode(rows(curves=self.EDGES[:4])), "Boundary fill")
        with self.assertRaisesRegex(ValueError, "2 to 4"):
            sp.network(rows(curves=self.EDGES), {"fill_type": "Stretch"})

    def test_network_profiles_then_guides(self):
        values = {"fill_type": "Stretch", "samples": 8, "tolerance": q(0.01)}
        lists = rows(curves=self.EDGES[:2], guides=self.EDGES[2:])
        payload = sp.network(lists, values)
        self.assertEqual(payload["profiles"], ["S.Edge1", "S.Edge2"])
        self.assertEqual(payload["guides"], ["S.Edge3", "S.Edge4", "S.Edge5"])
        self.assertNotIn("fill_type", payload)
        self.assertEqual(sp.network_mode(lists), "Profiles + guides")
        with self.assertRaisesRegex(ValueError, "two or more profiles"):
            sp.network(rows(curves=self.EDGES[:1], guides=self.EDGES[2:]), values)

    def test_blend_surface(self):
        values = {"continuity": "G2", "first_tension": 1.0, "second_tension": 2.0, "reverse": "Auto"}
        payload = sp.blend_surface(rows(first=[("A.Edge1", {"support": "auto"})],
                                        second=[("B.Edge3", {"support": "auto"})]), values)
        self.assertEqual(payload["reverse"], "auto")
        self.assertNotIn("first_face", payload)
        lists = rows(first=[("A.Edge1", {"support": "A.Face2"})], second=[("B.Edge3", {"support": "B.Face1"})])
        payload = sp.blend_surface(lists, dict(values, reverse="Yes"))
        self.assertEqual((payload["first_face"], payload["second_face"], payload["reverse"]),
                         ("A.Face2", "B.Face1", True))
        with self.assertRaisesRegex(ValueError, "second edge missing"):
            sp.blend_surface(rows(first=["A.Edge1"], second=[]), values)


class LoftTest(unittest.TestCase):
    VALUES = {"solid": True, "ruled": False, "closed": False, "max_degree": 5, "normalize": False,
              "tolerance": q(0.05), "start": "G0", "end": "G0", "start_weight": 1.0, "end_weight": 2.0,
              "samples": 8, "fit_tolerance": q(0.01)}

    def test_plain_loft_keeps_the_part_loft_parameters(self):
        lists = rows(sections=["A", "B", "C"])
        payload = sp.loft(lists, self.VALUES)
        self.assertEqual(payload, {"sections": ["A", "B", "C"], "solid": True, "ruled": False,
                                   "closed": False, "max_degree": 5})
        self.assertEqual(sp.loft(lists, dict(self.VALUES, normalize=True))["normalize"],
                         {"tolerance": q(0.05)})
        self.assertEqual(sp.loft_shown(lists, self.VALUES), set(sp.LOFT_FIELDS["plain"]))
        with self.assertRaisesRegex(ValueError, "two or more sections"):
            sp.loft(rows(sections=["A"]), self.VALUES)

    def test_conditioned_ends(self):
        lists = rows(sections=["A", "B"], end_face=["W.Face3"])
        values = dict(self.VALUES, start="Normal", end="Tangent")
        payload = sp.loft(lists, values)
        self.assertEqual(payload["start"], {"condition": "normal", "weight": 1.0})
        self.assertEqual(payload["end"], {"condition": "tangent", "weight": 2.0, "face": "W.Face3"})
        self.assertEqual(payload["tolerance"], q(0.01))
        self.assertNotIn("ruled", payload)
        self.assertEqual(sp.loft_mode(lists, values), "conditioned")
        self.assertIn("start_weight", sp.loft_shown(lists, values))
        self.assertNotIn("end_weight", sp.loft_shown(lists, dict(values, end="G0")))
        with self.assertRaisesRegex(ValueError, "tangent to at its end"):
            sp.loft(rows(sections=["A", "B"]), values)
        with self.assertRaisesRegex(ValueError, "set End to Tangent"):
            sp.loft(lists, self.VALUES)

    def test_guided(self):
        lists = rows(sections=["A", "B"], guides=["G.Edge1", "G.Edge2"])
        payload = sp.loft(lists, self.VALUES)
        self.assertEqual(payload, {"sections": ["A", "B"], "guides": ["G.Edge1", "G.Edge2"],
                                   "solid": False, "samples": 8, "tolerance": q(0.01)})
        self.assertEqual(sp.loft_shown(lists, self.VALUES), {"samples", "fit_tolerance", "guide_weight"})
        with self.assertRaisesRegex(ValueError, "do not apply with guides"):
            sp.loft(rows(sections=["A", "B"], guides=["G.Edge1"], start_face=["W.Face1"]), self.VALUES)


class SweepTest(unittest.TestCase):
    VALUES = {"solid": True, "mode": "Corrected", "binormal": "Z", "transition": "Right corner",
              "scale": 1.0, "twist": 0.0, "tolerance": q(0.01)}

    def test_profile_along_a_path_object(self):
        payload = sp.sweep(rows(profiles=["P"], path=["H"]), self.VALUES)
        self.assertEqual(payload, {"profile": "P", "path": "H", "solid": True, "mode": "corrected",
                                   "transition": "Right corner"})
        self.assertEqual(sp.sweep_shown(self.VALUES), {"solid", "mode", "scale", "scale_law", "twist", "twist_turns",
                                                       "helix_pitch", "transition", "orientation", "thin",
                                                       "merge_faces"})

    def test_sections_along_path_edges_with_laws(self):
        values = dict(self.VALUES, mode="Binormal", binormal="X", scale=2.0, twist=90.0)
        payload = sp.sweep(rows(profiles=["P", "Q"], path=["W.Edge2", "W.Edge3"]), values)
        self.assertEqual(payload["sections"], ["P", "Q"])
        self.assertEqual((payload["path"], payload["path_edges"]), ("W", [2, 3]))
        self.assertEqual(payload["binormal"], sp.DIRECTIONS["X"])
        self.assertEqual((payload["scale"], payload["twist"]), (2.0, Quantity(90.0, "deg")))
        self.assertEqual(payload["tolerance"], q(0.01))
        self.assertNotIn("transition", payload)
        self.assertEqual(sp.sweep_shown(values), {"solid", "mode", "scale", "scale_law", "twist", "twist_turns",
                                                  "helix_pitch", "binormal", "tolerance", "orientation", "thin",
                                                  "merge_faces"})

    def test_twist_turns_and_helix_pitch(self):
        """D4 R1-B12 / R1-m53: turns ride the law path; a helix pitch replaces the picked path."""
        turns = sp.sweep(rows(profiles=["P"], path=["H"]), dict(self.VALUES, twist_turns=2.0))
        self.assertEqual((turns["twist_turns"], turns["tolerance"]), (2.0, q(0.01)))
        self.assertNotIn("twist", turns)
        values = dict(self.VALUES, helix_pitch=q(6.0), helix_turns=3.0, helix_axis="X", helix_left=True)
        helical = sp.sweep(rows(profiles=["P"], path=[]), values)
        self.assertEqual((helical["helix_pitch"], helical["helix_turns"], helical["helix_axis"], helical["helix_left"]),
                         (q(6.0), 3.0, "X", True))
        self.assertNotIn("path", helical)
        self.assertEqual(sp.sweep_shown(values) & {"helix_turns", "helix_axis", "helix_left"},
                         {"helix_turns", "helix_axis", "helix_left"})
        with self.assertRaisesRegex(ValueError, "makes its own path"):
            sp.sweep(rows(profiles=["P"], path=["H"]), values)

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "pick the path"):
            sp.sweep(rows(profiles=["P"], path=[]), self.VALUES)
        with self.assertRaisesRegex(ValueError, "on one object"):
            sp.sweep(rows(profiles=["P"], path=["W.Edge1", "V.Edge1"]), self.VALUES)
        with self.assertRaisesRegex(ValueError, "auxiliary spine the"):
            sp.sweep(rows(profiles=["P"], path=["H"]), dict(self.VALUES, mode="Auxiliary"))
        self.assertEqual(sp.sweep(rows(profiles=["P"], path=["H"], auxiliary=["A"]),
                                  dict(self.VALUES, mode="Auxiliary"))["auxiliary"], "A")
        with self.assertRaisesRegex(ValueError, "applies to Auxiliary mode"):
            sp.sweep(rows(profiles=["P"], path=["H"], auxiliary=["A"]), self.VALUES)


class SweepLoftExtrasTest(unittest.TestCase):
    """B2: guide, cut, thin, merge faces, profile placement; centreline, seams, interior sections."""

    SWEEP = SweepTest.VALUES
    LOFT = dict(LoftTest.VALUES, interior_weight=1.0)

    def test_sweep_guide_cut_thin_merge_and_placement(self):
        values = dict(self.SWEEP, orientation="Normal to path", thin=True, thin_wall=q(2.0),
                      thin_side="Outside", merge_faces=True)
        lists = rows(profiles=["P"], path=["H"], guide=["G.Edge1"], cut_from=["Block"])
        payload = sp.sweep(lists, values)
        self.assertEqual((payload["guide"], payload["cut"]), ("G.Edge1", "Block"))
        self.assertEqual(payload["profile_orientation"], "normal_to_path")
        self.assertEqual((payload["thin"], payload["thin_side"], payload["merge_faces"]),
                         (q(2.0), "outside", True))
        self.assertEqual(payload["tolerance"], q(0.01))
        self.assertNotIn("transition", payload)
        shown = sp.sweep_shown(values, lists)
        self.assertNotIn("scale", shown)
        self.assertLessEqual({"thin_wall", "thin_side", "tolerance", "orientation"}, shown)

    def test_open_wall_sides_reach_the_payload(self):
        """BUG-924: Wall side offers Left / Right (an open section's one-sided wall) beside Both / Inside / Outside."""
        self.assertLessEqual({"Left", "Right"}, set(sp.THIN_SIDES))
        values = dict(self.SWEEP, thin=True, thin_wall=q(2.0), thin_side="Left")
        payload = sp.sweep(rows(profiles=["P"], path=["H"]), values)
        self.assertEqual((payload["thin"], payload["thin_side"]), (q(2.0), "left"))

    def test_sweep_defaults_add_nothing(self):
        payload = sp.sweep(rows(profiles=["P"], path=["H"]), dict(self.SWEEP, orientation="As drawn",
                                                                  thin=False, merge_faces=False))
        self.assertEqual(set(payload), {"profile", "path", "solid", "mode", "transition"})

    def test_sweep_refusals(self):
        with self.assertRaisesRegex(ValueError, "one profile"):
            sp.sweep(rows(profiles=["P", "Q"], path=["H"], guide=["G"]), self.SWEEP)
        with self.assertRaisesRegex(ValueError, "guide sets the profile's scale"):
            sp.sweep(rows(profiles=["P"], path=["H"], guide=["G"]), dict(self.SWEEP, scale=2.0))
        with self.assertRaisesRegex(ValueError, "wall thickness"):
            sp.sweep(rows(profiles=["P"], path=["H"]), dict(self.SWEEP, thin=True))

    def test_loft_centerline_cut_thin(self):
        values = dict(self.LOFT, thin=True, thin_wall=q(1.0))
        payload = sp.loft(rows(sections=["A", "B", "C"], centerline=["Spine.Edge1"], cut_from=["Block"]), values)
        self.assertEqual(payload, {"sections": ["A", "B", "C"], "centerline": "Spine", "solid": True,
                                   "thin": q(1.0), "cut": "Block"})
        lists = rows(sections=["A", "B"], centerline=["Spine"])
        self.assertEqual(sp.loft_mode(lists, values), "centerline")
        self.assertLessEqual({"thin_wall", "thin_side", "merge_faces"}, sp.loft_shown(lists, values))
        with self.assertRaisesRegex(ValueError, "centreline sweeps"):
            sp.loft(rows(sections=["A", "B"], centerline=["S"], seams=["A.Vertex1", "B.Vertex1"]), self.LOFT)

    def test_loft_plain_thin_and_merge(self):
        payload = sp.loft(rows(sections=["A", "B"]), dict(self.LOFT, thin=True, thin_wall=q(1.5),
                                                          merge_faces=True))
        self.assertEqual((payload["thin"], payload["merge_faces"]), (q(1.5), True))

    def test_loft_seams_one_vertex_per_section_in_section_order(self):
        lists = rows(sections=["A", "B"], seams=["B.Vertex3", "A.Vertex2"])
        payload = sp.loft(lists, self.LOFT)
        self.assertEqual(payload["seams"], ["A.Vertex2", "B.Vertex3"])
        self.assertEqual(sp.loft_mode(lists, self.LOFT), "conditioned")
        self.assertEqual(payload["tolerance"], q(0.01))
        with self.assertRaisesRegex(ValueError, "every section.*missing: B"):
            sp.loft(rows(sections=["A", "B"], seams=["A.Vertex1"]), self.LOFT)
        with self.assertRaisesRegex(ValueError, "one seam vertex per section"):
            sp.loft(rows(sections=["A", "B"], seams=["A.Vertex1", "A.Vertex2"]), self.LOFT)
        with self.assertRaisesRegex(ValueError, "not on one of the sections"):
            sp.loft(rows(sections=["A", "B"], seams=["A.Vertex1", "B.Vertex1", "Z.Vertex1"]), self.LOFT)

    def test_loft_interior_sections(self):
        lists = rows(sections=["A", ("B", {"interior": "Normal"}), "C"])
        values = dict(self.LOFT, interior_weight=1.5)
        payload = sp.loft(lists, values)
        self.assertEqual(payload["interior"], [{"section": 2, "weight": 1.5}])
        self.assertEqual(sp.loft_mode(lists, values), "conditioned")
        self.assertIn("interior_weight", sp.loft_shown(lists, values))
        self.assertNotIn("interior_weight", sp.loft_shown(rows(sections=["A", "B"]), values))
        with self.assertRaisesRegex(ValueError, "section 1 is an end section"):
            sp.loft(rows(sections=[("A", {"interior": "Normal"}), "B", "C"]), values)

    def test_loft_thin_with_conditions_is_sent_and_guides_exclude_extras(self):
        # E4 (BUG-924): thin + start / end conditions is a supported loft now
        payload = sp.loft(rows(sections=["A", "B"]), dict(self.LOFT, start="Normal", thin=True, thin_wall=q(1.0)))
        self.assertEqual((payload["start"]["condition"], payload["thin"]), ("normal", q(1.0)))
        with self.assertRaisesRegex(ValueError, "guides build a surface"):
            sp.loft(rows(sections=["A", "B"], guides=["G.Edge1"], cut_from=["Block"]), self.LOFT)


class FillTest(unittest.TestCase):
    VALUES = {"wire": 0, "degree": 3, "points_on_curve": 15, "iterations": 2, "max_degree": 8,
              "max_segments": 9, "anisotropy": False, "tolerance_3d": q(0.01), "tolerance_g1": 0.573,
              "tolerance_g2": 0.1, "tolerance_2d": 1e-5}
    EDGE = {"continuity": "G0", "support": "none"}

    def test_legacy_fill_of_one_object(self):
        lists = rows(boundaries=[("Patch", self.EDGE)])
        self.assertEqual(sp.fill_mode(lists), "legacy")
        self.assertEqual(sp.fill(lists, self.VALUES), {"boundary": "Patch"})
        self.assertEqual(sp.fill(lists, dict(self.VALUES, wire=2)), {"boundary": "Patch", "wire": 2})
        self.assertEqual(sp.fill_shown(lists), {"wire"})

    def test_constrained_filling(self):
        lists = rows(boundaries=[("S.Edge1", dict(self.EDGE, continuity="G1", support="S.Face2")),
                                 ("S.Edge2", self.EDGE)],
                     guides=[("G.Edge1", self.EDGE)], points=["V.Vertex1"])
        payload = sp.fill(lists, self.VALUES)
        self.assertEqual(payload["method"], "filling")
        self.assertEqual(payload["boundaries"], [{"edge": "S.Edge1", "continuity": "G1", "support": "S.Face2"},
                                                 "S.Edge2"])
        self.assertEqual((payload["guides"], payload["points"]), (["G.Edge1"], ["V.Vertex1"]))
        self.assertEqual(payload["tolerance_g1"], Quantity(0.573, "deg"))
        self.assertIs(payload["anisotropy"], False)
        self.assertEqual(payload["tolerance_2d"], 1e-5)  # a float, not int(1e-5) == 0 (BUG-146)
        self.assertEqual(sp.fill_shown(lists), set(sp.FILL_SETTINGS))
        with self.assertRaisesRegex(ValueError, "needs a support face"):
            sp.fill(rows(boundaries=[("S.Edge1", dict(self.EDGE, continuity="G2"))]), self.VALUES)
        with self.assertRaisesRegex(ValueError, "not both"):
            sp.fill(rows(boundaries=[("W", self.EDGE), ("S.Edge1", self.EDGE)]), self.VALUES)

    def test_whole_curves_picked_in_the_tree_are_their_edges(self):
        """M7 D-B040-2: four curve objects picked whole fill as their edges (a wire object of two edges too)."""
        lists = rows(boundaries=[(name, self.EDGE) for name in ("A", "B", "C", "W")])
        payload = sp.fill(lists, self.VALUES, {"A": 1, "B": 1, "C": 1, "W": 2}.get)
        self.assertEqual(payload["boundaries"], ["A.Edge1", "B.Edge1", "C.Edge1", "W.Edge1", "W.Edge2"])
        self.assertEqual(sp.fill(rows(boundaries=[("W", self.EDGE)]), self.VALUES, {"W": 2}.get), {"boundary": "W"})


class EditTest(unittest.TestCase):
    def test_extend(self):
        self.assertEqual(sp.extend([("S", "Edge2", None), ("S", "Face1", None)], {"length": q(10)}),
                         {"edge": "S.Edge2", "mode": "natural", "length": q(10), "face": "S.Face1"})
        with self.assertRaises(ValueError):
            sp.extend([("S", "Face1", None)], {"length": q(10)})

    def test_trim_split_keep_discard_and_direction(self):
        picks = [("Skin", "Face1", (1.0, 2.0, 3.0)), ("Cutter", "", None)]
        split = sp.trim(picks, {"mode": "Split", "direction": "Normal"})
        self.assertEqual(split, {"target": ["Skin.Face1"], "tool": ["Cutter"]})
        keep = sp.trim(picks, {"mode": "Keep picked piece", "direction": "-Z"})
        self.assertEqual(keep["keep"], [[q(1.0), q(2.0), q(3.0)]])
        self.assertEqual(keep["direction"], [0.0, 0.0, -1.0])
        discard = sp.trim(picks, {"mode": "Discard picked piece", "direction": "Normal"})
        self.assertIn("discard", discard)
        # BUG-178: every pick on the target is a piece, as the MCP keep/discard lists allow
        several = sp.trim([("Skin", "Face1", (1.0, 2.0, 3.0)), ("Skin", "Face4", (4.0, 5.0, 6.0)),
                           ("Cutter", "", None)], {"mode": "Keep picked piece", "direction": "Normal"})
        self.assertEqual(several["target"], ["Skin.Face1", "Skin.Face4"])
        self.assertEqual(several["keep"], [[q(1.0), q(2.0), q(3.0)], [q(4.0), q(5.0), q(6.0)]])
        typed = sp.trim(picks, {"mode": "Keep picked piece", "direction": "Normal", "points": "7, 8, 9"})
        self.assertEqual(typed["keep"], [[q(1.0), q(2.0), q(3.0)], [q(7.0), q(8.0), q(9.0)]])
        with self.assertRaisesRegex(ValueError, "picked point"):
            sp.trim([("Skin", "Face1", None), ("Cutter", "", None)],
                    {"mode": "Keep picked piece", "direction": "Normal"})
        with self.assertRaises(ValueError):
            sp.trim([("Skin", "Face1", None)], {"mode": "Split", "direction": "Normal"})

    def test_offset_and_thicken(self):
        picks = [("S", "Face1", None), ("S", "Face2", None)]
        self.assertEqual(sp.offset(picks, {"distance": q(-1), "tolerance": q(0.01)}),
                         {"source": ["S.Face1", "S.Face2"], "distance": q(-1), "tolerance": q(0.01)})
        self.assertEqual(sp.thicken(picks, {"thickness": q(2), "side": "Symmetric", "tolerance": q(0.01)})["side"],
                         "symmetric")
        with self.assertRaises(ValueError):
            sp.offset([("S", "Edge1", None)], {"distance": q(1), "tolerance": q(0.01)})

    def test_match_locks_and_optional_limit(self):
        values = {"side": "auto", "continuity": "G2", "lock_u0": True, "lock_u1": False,
                  "lock_v0": False, "lock_v1": True, "max_deformation": q(0)}
        payload = sp.match([("T", "Face1", None), ("R", "Face2", None)], values)
        self.assertEqual(payload["locks"], ["u0", "v1"])
        self.assertNotIn("max_deformation", payload)
        payload = sp.match([("T", "Face1", None), ("R", "Face2", None)], dict(values, max_deformation=q(2)))
        self.assertEqual(payload["max_deformation"], q(2))

    def test_symmetric_locks_levels_and_optional_limit(self):
        values = {"plane": "XZ", "continuity": "G2", "solid": False, "tolerance": q(0.001),
                  "lock_u0": "G1", "lock_u1": "none", "lock_v0": "none", "lock_v1": "G0", "max_deformation": q(0)}
        payload = sp.symmetric([("Half", "Face1", None), ("Half", "Face2", None)], values)
        self.assertEqual(payload, {"half": ["Half.Face1", "Half.Face2"], "plane": "XZ", "continuity": "G2",
                                   "solid": False, "tolerance": q(0.001), "locks": {"u0": "G1", "v1": "G0"}})
        self.assertEqual(sp.symmetric([("Half", "", None)], dict(values, max_deformation=q(2)))["max_deformation"],
                         q(2))
        with self.assertRaises(ValueError):
            sp.symmetric([], values)

    def test_edit_curve_sends_only_the_action_keys(self):
        base = {"poles": "2, 3", "dx": q(1), "dy": q(0), "dz": q(0), "preserve_start": "none",
                "preserve_end": "none", "parameter": 0.5, "multiplicity": 1, "knot": 2,
                "tolerance": q(0.01), "degree": 4}
        move = sp.edit_curve("Spline", dict(base, action="Move poles"))
        self.assertEqual(set(move), {"target", "action", "poles", "delta"})
        self.assertEqual(move["poles"], [2, 3])
        move = sp.edit_curve("Spline", dict(base, action="Move poles", preserve_start="G1"))
        self.assertEqual(move["preserve"], ["G1", "none"])
        for label, keys in (("Insert knot", {"parameter", "multiplicity"}),
                            ("Remove knot", {"knot", "tolerance"}), ("Raise degree", {"degree"})):
            payload = sp.edit_curve("Spline", dict(base, action=label))
            self.assertEqual(set(payload) - {"target", "action"}, keys)
        with self.assertRaises(ValueError):
            sp.edit_curve("Spline", dict(base, action="Move poles", poles="0"))

    def test_edit_fields_cover_every_action(self):
        self.assertEqual(set(sp.EDIT_FIELDS), set(sp.EDIT_ACTIONS.values()))


class AnalyseTest(unittest.TestCase):
    def test_curve_analysis_target_forms(self):
        values = {"samples": 64, "tolerance": q(0.001), "angle_tolerance": q(0.05, "deg"),
                  "curvature_tolerance": 0.01}
        sent = {"samples": 64, "tolerance": q(0.001), "angle_tolerance": q(0.05, "deg"), "curvature_tolerance": 0.01}
        self.assertEqual(sp.curve_analysis([("C", "", None)], values), dict(sent, target="C"))
        self.assertEqual(sp.curve_analysis([("C", "Edge2", None)], values)["target"], "C.Edge2")
        payload = sp.curve_analysis([("C", "Edge3", None), ("C", "Edge1", None)], values)
        self.assertEqual(payload, dict(sent, target="C", edges=[1, 3]))
        # M7 D-B044-8: picks on several objects go together (joins between them), edges as Object.EdgeN
        payload = sp.curve_analysis([("C", "Edge3", None), ("C", "Edge1", None), ("D", "Edge1", None),
                                     ("E", "", None)], values)
        self.assertEqual(payload, dict(sent, target=["C.Edge3", "C.Edge1", "D.Edge1", "E"]))

    def test_continuity_edge_or_two_faces(self):
        values = {"g0_tolerance": q(0.01), "g1_tolerance": q(0.5, "deg"), "stations": 33, "worst": 5,
                  "g2_absolute_per_mm": 1e-5, "g2_relative": 0.01, "search_tolerance": q(1.0), "refine_levels": 4}
        self.assertEqual(sp.continuity([("S", "Edge4", None)], values),
                         dict(values, edge="S.Edge4"))
        payload = sp.continuity([("S", "Face1", None), ("S", "Face2", None)], values)
        self.assertEqual((payload["first"], payload["second"]), ("S.Face1", "S.Face2"))
        with self.assertRaises(ValueError):
            sp.continuity([("S", "Edge4", None), ("S", "Face1", None)], values)

    def test_deviation_optional_tolerance(self):
        values = {"samples": 12, "worst": 5, "tolerance": q(0)}
        payload = sp.deviation([("Skin", "", None), ("Scan", "", None)], values)
        self.assertEqual(payload, {"target": "Skin", "reference": "Scan", "samples": 12, "worst": 5})
        self.assertEqual(sp.deviation([("Skin", "", None), ("Scan", "", None)],
                                      dict(values, tolerance=q(0.1)))["tolerance"], q(0.1))


class FrameTest(unittest.TestCase):
    """BUG-2494 / BUG-2495: world numbers of a payload as the op reads them (`sp.in_target_frame`)."""

    @staticmethod
    def into(point, direction):
        """A container turned 90 deg about Z and moved by (100, 0, 0): world -> container coordinates."""
        def turn(v):
            return (v[1], -v[0], v[2])
        local = turn((point[0] - 100.0, point[1], point[2])) if point is not None else None
        return local, (turn(direction) if direction is not None else None)

    def test_mixed_frames_keep_world_numbers_and_say_world(self):
        payload = {"source": "A", "offset": [q(1), q(2), q(3)]}
        out = sp.in_target_frame(dict(payload), None, vectors=("offset",))
        self.assertEqual(out, dict(payload, frame="world"))

    def test_one_frame_turns_a_move_and_moves_a_point(self):
        out = sp.in_target_frame({"offset": [q(10), q(0), q(0)], "point": [q(100), q(5), q(0)]}, self.into,
                                 points=("point",), vectors=("offset",))
        self.assertNotIn("frame", out)
        self.assertEqual(out["offset"], [q(0.0), q(-10.0), q(0.0)])  # turned only, never moved by (100, 0, 0)
        self.assertEqual(out["point"], [q(5.0), q(0.0), q(0.0)])

    def test_transform_move_along_world_x_in_a_turned_part(self):
        values = {"mode": "Move", "copy": False, "dx": q(10), "dy": q(0), "dz": q(0)}
        payload = sp.surface_transform([("A", "", None)], values)
        out = sp.in_target_frame(payload, self.into, vectors=("offset",))
        self.assertEqual(out["offset"], [q(0.0), q(-10.0), q(0.0)])
        rotate = sp.surface_transform([("A", "", None)], dict(values, mode="Rotate", angle=q(30, "deg"), axis="+Z"))
        self.assertEqual(sp.in_target_frame(dict(rotate), self.into, vectors=("offset",)), rotate)  # no offset

    def test_transform_rotate_about_a_world_axis_in_a_turned_part(self):
        """Lead round 7: a typed Rotate axis is a world one, like the Move offset: turned into the frame, plain
        numbers (the op's axis is Vector(NUMBER, 3)); targets in different frames keep it and say world."""
        values = {"mode": "Rotate", "copy": False, "angle": q(30, "deg"), "axis": "+X"}
        rotate = sp.surface_transform([("A", "", None)], values)
        out = sp.in_target_frame(dict(rotate), self.into, vectors=("offset",), directions=("axis",))
        self.assertEqual(out["axis"], [0.0, -1.0, 0.0])
        self.assertTrue(all(type(c) is float for c in out["axis"]))
        self.assertEqual(out["angle"], rotate["angle"])
        mixed = sp.in_target_frame(dict(rotate), None, vectors=("offset",), directions=("axis",))
        self.assertEqual((mixed["axis"], mixed["frame"]), ([1.0, 0.0, 0.0], "world"))

    def test_trim_pieces_and_lattice_handles(self):
        """F-21-1: a list of points is moved point by point, a lattice handle's offset is turned."""
        q = lambda v: sp.Quantity(v, "mm")  # noqa: E731
        one = sp.in_target_frame({"point": [q(100), q(5), q(0)]}, self.into, points=("point",))["point"]
        out = sp.in_target_frame({"keep": [[q(100), q(5), q(0)], [q(1), q(2), q(3)]],
                                  "handles": [{"index": [0, 1, 2], "offset": [q(10), q(0), q(0)]}]},
                                 self.into, points=("keep",), vectors=("handles",))
        self.assertEqual(out["keep"][0], one)
        self.assertEqual(len(out["keep"]), 2)
        turned = sp.in_target_frame({"offset": [q(10), q(0), q(0)]}, self.into, vectors=("offset",))["offset"]
        self.assertEqual(out["handles"], [{"index": [0, 1, 2], "offset": turned}])

    def test_an_edit_shows_the_model_and_keeps_what_nobody_changed(self):
        """F-21-1: the form's numbers are the model's, 4 decimals of a point; a stored value comes back as it was."""
        from math import cos, sin

        q = lambda v: sp.Quantity(v, "mm")  # noqa: E731
        numbers = lambda value: [float(getattr(c, "value", c)) for c in value]  # noqa: E731

        def into(point, direction, a=-0.7, by=(3.3, 0, 0)):
            turn = lambda v: (v[0] * cos(a) - v[1] * sin(a), v[0] * sin(a) + v[1] * cos(a), v[2])  # noqa: E731
            return (point and turn([p - b for p, b in zip(point, by)]), direction and turn(direction))

        def out_of(point, direction):
            back = into(point, None, 0.7, (0, 0, 0))[0] if point else None
            return (back and tuple(p + b for p, b in zip(back, (3.3, 0, 0))), into(None, direction, 0.7)[1])

        record = {"source": ["A"], "mode": "rotate", "angle": sp.Quantity(30, "deg"), "axis": [0.6, 0.8, 0.0],
                  "center": [q(1.123456789), q(2), q(3)], "factor": [1.0, 2.0, 3.0], "lattice": [3, 3, 4],
                  "keep": [[q(1), q(2), q(3)]]}
        shown = sp.edit_in_model(record, out_of)
        self.assertEqual([shown[k] for k in ("factor", "lattice", "angle")], [[1.0, 2.0, 3.0], [3, 3, 4], record["angle"]])
        self.assertNotEqual(numbers(shown["center"]), numbers(record["center"]))
        plan = sp.edit_plan(shown, ("source",))
        form = {name: tuple(round(c, 4) for c in default) if kind == "point" else default
                for name, kind, default, _limit in plan}
        params = sp.edit_params(plan, shown, form)
        self.assertEqual(sp.edit_out_of_model(plan, record, params, into, True), dict(params, **{
            k: record[k] for k in ("axis", "center", "keep")}))
        changed = sp.edit_out_of_model(plan, record, sp.edit_params(plan, shown, dict(form, center=(3.3, 0.0, 5.0))),
                                       into, True)
        self.assertTrue(all(abs(a - b) < 1e-9 for a, b in zip(numbers(changed["center"]), (0, 0, 5))))
        self.assertEqual(changed["axis"], record["axis"])
        elsewhere = sp.edit_out_of_model(plan, record, params, None, False)  # an input picked in another part
        self.assertEqual((elsewhere["frame"], elsewhere["keep"]), ("world", shown["keep"]))

    def test_commands_send_their_numbers_through_the_frame(self):
        """The commands, read as source: Transform turns its offset, Curve Trim maps its point, Curve Offset
        and Curve Trim say frame="world" for curves in different frames."""
        for module, cls, call in (
                ("commands_surface", "SurfaceTransform",
                 "points=('center',), vectors=('offset',), directions=('axis',)"),
                ("commands_surface", "SurfaceDeform", "points=('center',), vectors=('handles',)"),
                ("commands_surface", "SurfaceTrim", "points=('keep', 'discard')"),
                ("commands_surface", "SurfaceExtend", "points=('to_point',)"),
                ("commands_surface", "CurveProject", "directions=('direction', 'target_direction')"),
                ("commands_surface_d5", "CurveTrim", "points=('point',)"),
                ("commands_surface_d5", "CurveOffset", "framed_payload(")):
            tree = ast.parse((ROOT / "Gui" / (module + ".py")).read_text(encoding="utf-8"))
            node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
            payload = next(f for f in node.body if isinstance(f, ast.FunctionDef) and f.name == "payload")
            self.assertIn(call, ast.unparse(payload), cls)
            self.assertIn("framed_payload(", ast.unparse(payload), cls)


#: Declared op keys no Surface-tab panel field is named after, and where each comes from.
SET_ELSEWHERE = {
    "CAD.CURVE.CREATE": {"kind", "vertices", "face", "position", "poles", "fit"},
    # kind: the command; vertices / face / fit: the picks; position: Helix x, y, z;
    # poles: the Points field read as poles ("Typed points are" = Poles).
    "CAD.CURVE.PROJECT": {"source", "targets", "target", "frame"},  # the picks (target: the second curve of Curve mode)
    # frame (BUG-2491, here and on Transform, Deform, Trim): set by the command, "world" exactly when the
    # picks sit in different frames (commands_surface.framed_payload)
    "CAD.CURVE.INTERSECT": {"a", "b", "kind", "target"},  # the picks; kind is the command
    "CAD.CURVE.BLEND": {"start", "end", "continuity", "tension"},  # picks; start_/end_ fields
    "CAD.SURFACE.FILL": {"boundary", "method", "frame"},  # boundary: the one-loop pick; method follows the lists
    # frame (BUG-2494, and on Deviation): reads typed [x, y, z] points (MCP); the panels send picked references
    "CAD.SURFACE.NETWORK": {"boundaries", "profiles", "guide_tangents", "max_degree", "max_segments", "tolerance_3d", "tolerance_g1"},
    # pick lists; guide_tangents is built from the first / last guide face slots (BUG-1050); the four patch settings
    # (fill_type "constrained") are read by the handler but have no Network panel field yet (KNOWN_ISSUES.md)
    "CAD.SURFACE.BLEND": {"first_edge", "first_face", "second_edge", "second_face"},  # pick lists
    "CAD.CURVE.EDIT": {"target", "delta", "moves", "preserve"},
    # target: the pick; delta: dx, dy, dz; moves: canvas pole drags; preserve: preserve_start/_end
    "CAD.SURFACE.EDIT": {"target", "moves", "delta", "normal"},  # the canvas pole session
    "CAD.SURFACE.EXTEND": {"edge", "face", "to_face"},  # the picks (to_face: the second picked face)
    # B3 surface tools: every unset key is a pick (the edges, curves, faces or objects the tool works on)
    "CAD.SURFACE.BOUNDARY": {"boundary"}, "CAD.SURFACE.RULED": {"curves"}, "CAD.SURFACE.PLANAR": {"boundary"},
    "CAD.SURFACE.PROFILE": {"profile", "path", "reversed"},
    # reversed: Pull's Reverse direction on a reference
    "CAD.SURFACE.UNTRIM": {"source", "loop"},
    "CAD.SURFACE.DELETE_FACE": {"delete"}, "CAD.SURFACE.REBUILD": {"source"},
    "CAD.SURFACE.TO_NURBS": {"source"}, "CAD.SURFACE.ORIENT": {"source"},
    # B4 transform / fair / deform / flatten: source is the pick; offset is the dx, dy, dz fields
    "CAD.SURFACE.TRANSFORM": {"source", "offset", "frame"}, "CAD.SURFACE.FAIR": {"source"},
    "CAD.SURFACE.DEFORM": {"source", "frame"},
    "CAD.SURFACE.FLATTEN": {"source", "seams"},  # seams: edges picked beside the face
    # C-wave curve, 3D sketch and analysis tools: picks, plus keys another field or the canvas sets
    "CAD.CURVE.COMPOSITE": {"sources"},  # the picked edges
    "CAD.CURVE.STYLE": {"target", "delta", "moves", "preserve", "length", "direction"},
    # target: the pick; delta: dx, dy, dz; moves: canvas pole drags; preserve: preserve_start/_end;
    # length, direction: tangent_length, tangent_dir
    "CAD.SKETCH3D.CREATE": {"elements"},  # built from the clicked or typed points and the element fields
    "CAD.SKETCH3D.EDIT": {"target"},  # the picked 3D sketch
    "CAD.ANALYZE.DRAFT": {"target", "pull_direction"},  # target: the pick; pull_direction: pull, pull_x/y/z
    "CAD.COMPARE.BODIES": {"target", "reference"},  # the two picked bodies, new first
    "CAD.CHECK.GEOMETRY": {"target"},  # D22: the picked body; the command has no panel
    "CAD.SURFACE.TRIM": {"target", "tool", "keep", "discard", "frame"},  # picks; Mode keeps or discards the pick
    "CAD.SURFACE.OFFSET": {"source"},
    "CAD.SURFACE.THICKEN": {"source", "thickness", "side", "face_offsets", "replace"},
    # source: the picks; thickness / side: the legacy form, kept for MCP and old recipes, the panel sets offset1 / offset2 / reverse;
    # face_offsets: the faces table (FoamCADThickenFaces), built in opened(), not an OptionField
    # replace: the re-edit panel's Done when Result / Target changed (SurfaceThicken.edit_restructure), not a field
    "CAD.SURFACE.MATCH": {"target", "reference"},
    "CAD.SURFACE.SYMMETRIC": {"half"},
    "CAD.CURVE.ANALYZE": {"target", "edges"},
    "CAD.SURFACE.CONTINUITY": {"edge", "first", "second"},
    "CAD.SURFACE.DEVIATION": {"target", "reference", "points", "frame"},  # points: an MCP scan cloud
    "CAD.SURFACE.SEW": {"sources"},
    "CAD.CURVATURE": {"target", "faces", "vertices", "teeth"},  # vertices, teeth: Curvature Map's worker reads (BUG-2653/2656)
    # D5 curve and sweep tools: every unset key is a pick (point: the click that picks the piece to keep)
    "CAD.CURVE.OFFSET": {"source", "face", "frame"}, "CAD.CURVE.TRIM": {"source", "boundary", "point", "frame"},
    # frame (BUG-2494): set by the command (commands_surface.framed_payload), as on Transform
    "CAD.CURVE.ON_SURFACE": {"face", "points"}, "CAD.CURVE.MESH_SECTION": {"source"},
    "CAD.SURFACE.SWEEP2": {"profile", "rail1", "rail2"}, "CAD.SURFACE.TOLERANCE": {"target"},
    "CAD.ANALYZE.CONTINUITY": {"edge_refs", "target"},  # the picks (the panel now offers store and time_budget_s)
}


class CommandTableTest(unittest.TestCase):
    """The command module, read as source: every command is listed and on the ribbon."""

    def test_every_command_is_registered_and_on_the_surface_tab(self):
        from Gui.ribbon_spec import TAB_BY_LABEL, iter_buttons
        tree = ast.parse((ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8"))
        table = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], "id", "") == "COMMANDS")
        names = {key.value for key in table.keys}
        surface = {b.action for tab, _g, b in iter_buttons() if tab is TAB_BY_LABEL["Surface"]}
        self.assertEqual(len(names), 28)  # SM-41 moved Loft, Sweep and Fill here; SM-44 Symmetric; B4 Transform, Fair, Deform, Flatten
        # UX-0.6: Loft and Sweep have one ribbon entry, on Design, not on the Surface tab.
        self.assertLessEqual(names, surface | {"FoamCAD_Loft", "FoamCAD_Sweep"})

    def test_every_declared_option_has_a_panel_field(self):
        """SM-45: an op key the panel cannot set is a pick, a mapped field, or listed here with why."""
        from foamcad.facade import params
        from Gui.ribbon_spec import TAB_BY_LABEL, iter_buttons
        surface = {b.facade for tab, _g, b in iter_buttons() if tab is TAB_BY_LABEL["Surface"]}
        nodes = [node for module in ("commands_surface", "commands_surface_b3", "commands_surface_d5", "commands_datum_analysis", "commands_style",
                       "commands", "commands_gp7", "commands_quality")
                 for node in ast.parse((ROOT / "Gui" / (module + ".py")).read_text(encoding="utf-8")).body]
        seam = next(ast.literal_eval(n.value) for n in nodes if isinstance(n, ast.Assign)
                    and getattr(n.targets[0], "id", "") == "SEAM_FIELDS")
        offered = {}
        for node in nodes:
            if not isinstance(node, ast.ClassDef):
                continue
            op = next((n.value.value for n in node.body if isinstance(n, ast.Assign)
                       and getattr(n.targets[0], "id", "") == "operation_id"), None)
            if op not in surface:
                continue
            names = offered.setdefault(op, set())
            for call in ast.walk(node):
                if (isinstance(call, ast.Call) and getattr(call.func, "id", getattr(call.func, "attr", ""))
                        in ("OptionField", "Slot") and call.args and isinstance(call.args[0], ast.Constant)):
                    names.add(call.args[0].value)
                elif isinstance(call, ast.BinOp) and getattr(call.left, "value", None) == "lock_":
                    names.add("locks")
                elif isinstance(call, ast.Call) and getattr(call.func, "id", "") == "seam_fields":
                    names.update(seam)  # A4-21: Continuity's thresholds are the Quality Report's one table
        self.assertEqual(set(offered), surface - {None, ""})  # every Surface-tab op (Zebra, Curvature Map: view only)
        from foamcad.facade.value_types import Refused
        # A Refused key is declared only so a sibling handler's read is visible; no panel may set it.
        unset = {op: {key for key in set(params.DECLARED[op]) - names - {"name"}
                      if not isinstance(params.SPEC[op][key].type, Refused)} for op, names in offered.items()}
        self.assertEqual({op: keys for op, keys in unset.items() if keys}, SET_ELSEWHERE)


if __name__ == "__main__":
    unittest.main()
