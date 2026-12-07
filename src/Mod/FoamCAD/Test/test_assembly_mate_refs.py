# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1052: mate references - stored with geometry, re-found after element renumbering, paired by name.

Pure matching runs on descriptors; the handlers run against a fake part/assembly. The native joints
themselves are covered by Test/assembly_mate_refs_native_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import assembly_mate_refs as R  # noqa: E402
from foamcad.cad import assembly_mates as AM  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import param_spec  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


def plane(z, x=0.0, y=0.0, up=True):
    return AM.describe_kind("plane", (x, y, z), (0, 0, 1 if up else -1))


def bore(x, y, r=5.0):
    return AM.describe_kind("cylinder", (x, y, 0.0), (0, 0, 1), r, True)


def record(element, desc, role="primary", mate="Auto"):
    return {"element": element, "descriptor": R.pack(desc), "role": role, "mate_type": mate}


class Resolution(unittest.TestCase):
    def test_unchanged_reference_is_ok(self):
        cands = {"Face1": plane(0), "Face2": plane(10)}
        out = R.resolve(record("Face2", plane(10)), cands)
        self.assertEqual((out["status"], out["element"]), ("ok", "Face2"))

    def test_renumbered_face_is_followed(self):
        # the part was edited: the top face used to be Face2 and is Face4 now, with extra faces in between
        cands = {"Face1": plane(0), "Face2": bore(3, 3), "Face3": plane(5, 20, 20), "Face4": plane(10)}
        out = R.resolve(record("Face2", plane(10)), cands)
        self.assertEqual((out["status"], out["element"]), ("moved", "Face4"))

    def test_face_that_grew_is_followed_by_its_surface(self):
        grown = AM.describe_kind("plane", (5.0, 5.0, 10.0), (0, 0, 1))  # centre of mass moved in the plane
        out = R.resolve(record("Face2", plane(10)), {"Face2": bore(0, 0), "Face7": grown})
        self.assertEqual((out["status"], out["element"]), ("moved", "Face7"))

    def test_surface_that_moved_off_its_plane_is_lost_not_guessed(self):
        out = R.resolve(record("Face2", plane(10)), {"Face2": plane(12), "Face3": plane(0)})
        self.assertEqual(out["status"], "lost")
        self.assertIsNone(out["element"])

    def test_wrong_orientation_is_not_the_same_plane(self):
        out = R.resolve(record("Face2", plane(10)), {"Face9": plane(10, up=False)})
        self.assertEqual(out["status"], "lost")

    def test_two_equally_good_candidates_are_ambiguous(self):
        a, b = bore(10, 0), bore(-10, 0)
        stored = record("Face1", bore(0, 0))  # a hole at the centre that no longer exists; both are coaxial? no
        # same axis line only when they share it: use two coincident coplanar faces instead
        cands = {"Face4": plane(10, 1, 0), "Face5": plane(10, -1, 0)}
        out = R.resolve(record("Face2", plane(10)), cands)
        self.assertEqual(out["status"], "ambiguous")
        self.assertEqual(sorted(out["tied"]), ["Face4", "Face5"])
        del a, b, stored

    def test_bore_is_followed_by_axis_and_radius(self):
        cands = {"Face3": bore(0, 0, 5.0), "Face4": bore(0, 0, 6.0), "Face5": bore(20, 0, 5.0)}
        out = R.resolve(record("Face9", bore(0, 0, 5.0)), cands)
        self.assertEqual((out["status"], out["element"]), ("moved", "Face3"))
        # a hole whose diameter changed is lost: a different bore is never substituted
        out = R.resolve(record("Face9", bore(0, 0, 7.0)), cands)
        self.assertEqual(out["status"], "lost")

    def test_concave_and_convex_cylinders_differ(self):
        convex = AM.describe_kind("cylinder", (0, 0, 0), (0, 0, 1), 5.0, False)
        out = R.resolve(record("Face1", bore(0, 0)), {"Face1": convex})
        self.assertEqual(out["status"], "lost")

    def test_a_face_never_stands_in_for_an_edge(self):
        out = R.resolve(record("Edge1", AM.describe_kind("line", (0, 0, 0), (1, 0, 0))),
                        {"Face1": AM.describe_kind("line", (0, 0, 0), (1, 0, 0))})
        self.assertEqual(out["status"], "lost")

    def test_vertex_must_stay_put(self):
        point = AM.describe_kind("point", (1, 2, 3))
        self.assertEqual(R.resolve(record("Vertex1", point), {"Vertex1": point})["status"], "ok")
        self.assertEqual(R.resolve(record("Vertex1", point),
                                   {"Vertex1": AM.describe_kind("point", (1, 2, 4))})["status"], "lost")


class Pairing(unittest.TestCase):
    def test_pairs_by_name_case_insensitively_in_role_order(self):
        a = {"Seat": record("Face1", plane(0), "secondary"), "Shaft": record("Face2", bore(0, 0), "primary"),
             "only_a": record("Face3", plane(1))}
        b = {"shaft": record("Face1", bore(0, 0)), "SEAT": record("Face2", plane(0)), "only_b": record("Face3", plane(1))}
        pairs, only_a, only_b = R.pair_connectors(a, b)
        self.assertEqual(pairs, [("Shaft", "shaft"), ("Seat", "SEAT")])
        self.assertEqual((only_a, only_b), (["only_a"], ["only_b"]))
        self.assertEqual(R.pair_connectors(a, b, ["seat"])[0], [("Seat", "SEAT")])

    def test_names(self):
        self.assertEqual(R.check_name("  shaft "), "shaft")
        for bad in ("", "a.b", "x" * 65, "a\nb"):
            with self.assertRaises(ValueError):
                R.check_name(bad)

    def test_store_round_trip_and_damage(self):
        records = {"a": record("Face1", plane(0))}
        self.assertEqual(R.load(R.dump(records)), records)
        self.assertEqual(R.load("not json"), {})
        self.assertEqual(R.load('{"a": 3}'), {})


# -- handlers on a fake part ----------------------------------------------------------------------------------


class Shape:
    def __init__(self, faces):
        self.Faces, self.Edges, self.Vertexes = faces, [], []

    def getElement(self, name):
        return self.Faces[int(name[4:]) - 1]


class Part:
    Name = "Bracket"
    PropertiesList: list = []

    def __init__(self, faces):
        self.Shape = Shape(faces)
        self.PropertiesList = []

    def addProperty(self, kind, name, group="", doc=""):  # noqa: N802
        self.PropertiesList.append(name)
        setattr(self, name, "")

    def setEditorMode(self, name, mode):  # noqa: N802
        pass


class Doc:
    Name = "D"

    def __init__(self, *objs):
        self.objs = {o.Name: o for o in objs}

    def getObject(self, name):  # noqa: N802
        return self.objs.get(name)


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.part = Part(["f1", "f2", "f3"])
        self.descs = {"f1": plane(0), "f2": plane(10), "f3": bore(3, 3)}
        self._classify = AM.classify_shape
        AM.classify_shape = lambda shape: self.descs[shape]
        import foamcad.cad.handlers as H  # noqa: PLC0415
        self._record = H._record
        H._record = lambda ctx, obj, created=True: (ctx.created if created else ctx.modified).append(obj.Name)
        self.H = H

    def tearDown(self):
        AM.classify_shape = self._classify
        self.H._record = self._record

    def run_op(self, handler, op, **params):
        command = Command(op, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION), op + "-t", params)
        ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                             regions=types.SimpleNamespace(), policy=types.SimpleNamespace(),
                             document=Doc(self.part))
        handler(ctx)
        return ctx

    def test_set_stores_element_and_geometry_and_list_follows_a_renumber(self):
        ctx = self.run_op(R.set_reference, "CAD.ASSEMBLY.MATEREF.SET", part="Bracket", name="seat", element="Face2",
                          role="secondary")
        payload = ctx.artifacts[-1].payload
        self.assertEqual((payload["kind"], payload["role"], payload["replaced"]), ("plane", "secondary", False))
        # the part is edited so that the same top face is now Face3 and Face2 is a bore
        self.part.Shape = Shape(["f1", "f3", "f2"])
        listed = self.run_op(R.list_references, "CAD.ASSEMBLY.MATEREF.LIST", part="Bracket").artifacts[-1].payload
        row = listed["references"][0]
        self.assertEqual((row["status"], row["stored_element"], row["element"]), ("moved", "Face2", "Face3"))
        self.assertEqual(listed["broken"], [])

    def test_set_replaces_and_delete_removes(self):
        self.run_op(R.set_reference, "CAD.ASSEMBLY.MATEREF.SET", part="Bracket", name="seat", element="Face2")
        again = self.run_op(R.set_reference, "CAD.ASSEMBLY.MATEREF.SET", part="Bracket", name="seat", element="Face1")
        self.assertTrue(again.artifacts[-1].payload["replaced"])
        self.run_op(R.delete_reference, "CAD.ASSEMBLY.MATEREF.DELETE", part="Bracket", name="seat")
        self.assertEqual(R.stored(self.part), {})
        with self.assertRaises(GeometryError):
            self.run_op(R.delete_reference, "CAD.ASSEMBLY.MATEREF.DELETE", part="Bracket", name="seat")

    def test_set_refuses_bad_input(self):
        for kwargs in ({"name": "a.b", "element": "Face1"}, {"name": "x", "element": ""},
                       {"name": "x", "element": "Face1", "role": "fourth"},
                       {"name": "x", "element": "Face1", "mate_type": "Welded"}):
            with self.assertRaises(GeometryError, msg=str(kwargs)):
                self.run_op(R.set_reference, "CAD.ASSEMBLY.MATEREF.SET", part="Bracket", **kwargs)

    def test_a_lost_reference_is_listed_as_broken(self):
        self.run_op(R.set_reference, "CAD.ASSEMBLY.MATEREF.SET", part="Bracket", name="seat", element="Face2")
        self.descs["f2"] = plane(11)  # the face moved off its plane
        listed = self.run_op(R.list_references, "CAD.ASSEMBLY.MATEREF.LIST", part="Bracket").artifacts[-1].payload
        self.assertEqual(listed["broken"], ["seat"])


class Wiring(unittest.TestCase):
    def test_specs_and_rules(self):
        for op in R.HANDLERS:
            self.assertIn(op, param_spec.SPEC, op)
        self.assertIn("CAD.ASSEMBLY.MATEREF.APPLY", param_spec.RULES)
        self.assertIn("mate_references", param_spec.SPEC["CAD.ASSEMBLY.INSERT"])
        self.assertIn("configuration", param_spec.SPEC["CAD.ASSEMBLY.INSERT"])

    def test_handlers_reach_the_cad_table_and_matrix(self):
        from foamcad.cad import handlers  # noqa: PLC0415

        table = handlers._all_handlers()
        matrix = (Path(__file__).resolve().parents[1] / "Resources" / "capability-assurance-matrix.csv").read_text(
            encoding="utf-8")
        for op in R.HANDLERS:
            self.assertIn(op, table)
            self.assertIn("\n" + op + ",", matrix)


if __name__ == "__main__":
    unittest.main()
