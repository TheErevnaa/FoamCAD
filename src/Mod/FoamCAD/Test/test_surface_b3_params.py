# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3: what the new and extended Surface-tab panels send to their facade ops (pure, no FoamCAD)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import surface_b3_params as p3  # noqa: E402
from Gui import surface_params as sp  # noqa: E402


def q(value):
    return Quantity(value, "mm")


def edges(*names):
    return [("Obj", f"Edge{n}", None) for n in names]


class Boundary(unittest.TestCase):
    base = {"scale": 1.0, "poles": 12, "tolerance": q(0.01), "angle_tolerance": Quantity(1.0, "deg")}

    def test_g0_edges_are_plain_references_and_g1_edges_carry_continuity(self):
        payload = p3.boundary(edges(1, 2, 3, 4), dict(self.base, c1="G1", c3="G2", supports="1=Face.Face2"))
        self.assertEqual(payload["boundary"][1], "Obj.Edge2")
        self.assertEqual(payload["boundary"][0], {"edge": "Obj.Edge1", "continuity": "G1", "scale": 1.0,
                                               "support": "Face.Face2"})
        self.assertEqual(payload["boundary"][2]["continuity"], "G2")
        self.assertEqual(payload["poles"], 12)

    def test_n_sided_loops_are_sent_whole_with_their_own_continuity(self):
        """BUG-930: a loop of 3, 5 or more edges is a boundary patch too (it is filled n-sided)."""
        three = p3.boundary(edges(1, 2, 3), dict(self.base))
        self.assertEqual(three["boundary"], ["Obj.Edge1", "Obj.Edge2", "Obj.Edge3"])
        five = p3.boundary(edges(1, 2, 3, 4, 5), dict(self.base, c5="G1", supports="5=Face.Face2"))
        self.assertEqual(len(five["boundary"]), 5)
        self.assertEqual(five["boundary"][4]["continuity"], "G1")
        with self.assertRaisesRegex(ValueError, "at least two"):
            p3.boundary(edges(1), dict(self.base))

    def test_automatic_poles_are_sent_either_way(self):
        # OD-10: the op's default is on, so an unticked box must send False
        self.assertIs(p3.boundary(edges(1, 2, 3, 4), dict(self.base))["auto_poles"], False)
        self.assertIs(p3.boundary(edges(1, 2, 3, 4), dict(self.base, auto_poles=True))["auto_poles"], True)

    def test_bad_supports_are_refused_with_a_sentence(self):
        with self.assertRaisesRegex(ValueError, "Supports"):
            p3.boundary(edges(1, 2), dict(self.base, supports="x"))
        with self.assertRaisesRegex(ValueError, "side 4"):
            p3.boundary(edges(1, 2), dict(self.base, supports="4=A.Face1"))


class Creation(unittest.TestCase):
    def test_ruled_needs_two_curves(self):
        self.assertEqual(p3.ruled(edges(1, 2), {"align": "Reverse"}), {"curves": ["Obj.Edge1", "Obj.Edge2"], "align": "reverse"})
        with self.assertRaises(ValueError):
            p3.ruled(edges(1), {"align": "Auto"})

    def test_profile_by_kind(self):
        ex = p3.profile(edges(1), {"kind": "Extrude", "length": q(5), "direction": "Normal", "symmetric": True})
        self.assertEqual((ex["kind"], ex["direction"], ex["symmetric"]), ("extrude", "normal", True))
        rev = p3.profile(edges(1, 2), {"kind": "Revolve", "axis": "Z"})
        self.assertEqual(rev["axis"], "Obj.Edge2")
        self.assertEqual(p3.profile(edges(1), {"kind": "Revolve", "axis": "Y"})["axis"], "Y")
        with self.assertRaisesRegex(ValueError, "path"):
            p3.profile(edges(1), {"kind": "Sweep"})
        self.assertEqual(p3.profile(edges(1, 2), {"kind": "Sweep", "frenet": True})["path"], "Obj.Edge2")


class Rework(unittest.TestCase):
    def test_untrim_loop_needs_an_edge(self):
        face = [("Obj", "Face1", None)]
        self.assertEqual(p3.untrim(face, {"mode": p3.UNTRIM_MODES[1]}), {"source": "Obj.Face1", "mode": "holes"})
        with self.assertRaisesRegex(ValueError, "edge"):
            p3.untrim(face, {"mode": p3.UNTRIM_MODES[2]})
        self.assertEqual(p3.untrim(face + edges(3), {"mode": p3.UNTRIM_MODES[2]})["loop"], "Obj.Edge3")

    def test_delete_face_and_rebuild_payloads(self):
        faces = [("Obj", "Face2", None)]
        d = p3.delete_face(faces, {"patch": p3.PATCH_MODES[1], "continuity": "G1", "poles": 12, "tolerance": q(0.01)})
        self.assertEqual((d["patch"], d["delete"]), ("boundary", ["Obj.Face2"]))
        r = p3.rebuild([("Obj", "Face1", None)], {"u_poles": 5, "v_poles": 6, "u_degree": 3, "v_degree": 3, "tolerance": q(0)})
        self.assertNotIn("tolerance", r)
        r = p3.rebuild([("Obj", "Face1", None)], {"u_poles": 5, "v_poles": 6, "u_degree": 3, "v_degree": 3, "tolerance": q(0.2)})
        self.assertEqual(r["u_poles"], 5)
        with self.assertRaises(ValueError):
            p3.rebuild([], {})

    def test_orient_and_nurbs(self):
        self.assertEqual(p3.orient([("Obj", "Face1", None)], {"action": "Unify"})["action"], "unify")
        self.assertEqual(p3.to_nurbs([("Obj", "Face1", None)], {}), {"source": ["Obj.Face1"]})


class ExtendedPanels(unittest.TestCase):
    def test_extend_modes_targets_and_whole_boundary(self):
        picks = [("Obj", "Edge2", None), ("Obj", "Face1", None)]
        base = {"length": q(5)}
        self.assertEqual(sp.extend(picks, base), {"edge": "Obj.Edge2", "mode": "natural", "length": q(5), "face": "Obj.Face1"})
        self.assertEqual(sp.extend(picks, dict(base, mode="Tangent"))["mode"], "tangent")
        to_face = sp.extend(picks + [("Wall", "Face1", None)], dict(base, until="Picked face"))
        self.assertEqual((to_face["to_face"], "length" in to_face), ("Wall.Face1", False))
        with self.assertRaisesRegex(ValueError, "extend up to"):
            sp.extend(picks, dict(base, until="Picked face"))
        point = sp.extend(picks, dict(base, until="Point", to_point="1, 2, 3"))
        self.assertEqual(len(point["to_point"]), 3)
        whole = sp.extend([("Obj", "Face1", None)], dict(base, whole_boundary=True))
        self.assertEqual(whole, {"face": "Obj.Face1", "length": q(5), "whole_boundary": True, "mode": "natural"})
        tangent = sp.extend([("Obj", "Face1", None)], dict(base, whole_boundary=True, mode="Tangent"))
        self.assertEqual(tangent["mode"], "tangent")   # BUG-931: every continuity extends the whole boundary

    def test_trim_mutual_keeps_tool_points(self):
        picks = [("A", "Face1", (1.0, 2.0, 0.0)), ("B", "Face1", (0.0, 1.0, 3.0))]
        payload = sp.trim(picks, {"mode": "Keep picked piece", "direction": "Normal", "mutual": True})
        self.assertTrue(payload["mutual"])
        self.assertEqual(len(payload["keep"]), 2)
        plain = sp.trim(picks, {"mode": "Keep picked piece", "direction": "Normal"})
        self.assertEqual((len(plain["keep"]), "mutual" in plain), (1, False))

    def test_offset_per_face_distances(self):
        picks = [("Obj", "Face1", None)]
        payload = sp.offset(picks, {"distance": q(1), "tolerance": q(0.01), "face_distances": "Obj.Face1=2; Obj.Face2=-1.5"})
        self.assertEqual(sp.face_distances("Obj.Face1=2,5; Obj.Face2=-1.5"), {"Obj.Face1": 2.5, "Obj.Face2": -1.5})
        self.assertEqual(payload["face_distances"], {"Obj.Face1": 2.0, "Obj.Face2": -1.5})
        self.assertNotIn("face_distances", sp.offset(picks, {"distance": q(1), "tolerance": q(0.01)}))
        with self.assertRaisesRegex(ValueError, "Per-face"):
            sp.offset(picks, {"distance": q(1), "tolerance": q(0.01), "face_distances": "garbage"})

    def test_edit_surface_remove_knot_and_reduce_degree(self):
        values = {"action": "Remove knot", "direction": "u", "knot": 2, "tolerance": q(0.01)}
        self.assertEqual(sp.edit_surface("S.Face1", values),
                         {"target": "S.Face1", "action": "remove_knot", "direction": "u", "knot": 2, "tolerance": q(0.01)})
        values = {"action": "Reduce degree", "u_degree": 3, "v_degree": 3, "tolerance": q(0.01)}
        self.assertEqual(sp.edit_surface("S.Face1", values)["action"], "reduce_degree")
        self.assertEqual(set(sp.SURFACE_EDIT_FIELDS), set(sp.SURFACE_EDIT_ACTIONS.values()))



class UntrimQuantityTest(unittest.TestCase):
    """BUG-2427: Untrim All's Reach beyond face arrives as a Quantity in the field's unit."""

    def test_margin_in_mm_and_cm(self):
        face = [("Obj", "Face1", None)]
        for unit, want in (("mm", 2.0), ("cm", 20.0)):
            payload = p3.untrim(face, {"mode": p3.UNTRIM_MODES[0], "margin": Quantity(2.0, unit)})
            self.assertEqual((payload["mode"], payload["margin"].unit), ("all", "mm"))
            self.assertAlmostEqual(payload["margin"].value, want)
        self.assertNotIn("margin", p3.untrim(face, {"mode": p3.UNTRIM_MODES[0], "margin": Quantity(0.0, "cm")}))

if __name__ == "__main__":
    unittest.main()
