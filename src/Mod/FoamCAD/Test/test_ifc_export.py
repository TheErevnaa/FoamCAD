# SPDX-License-Identifier: LGPL-2.1-or-later
"""IFC building subset export (DR-7 / CR-22 / Q21): writer, independent reader, planning.

Plain CPython: the writer and the reader are pure Python and the planning helpers
take plain records. The FoamCADCmd run on real solids and the facade op is
Test/q21_ifc_check.py; the live GUI path is Test/ifc_gui_check.py.

When ifcopenshell is installed (the pixi environment has it) the writer's files
are also read with it: a second, third-party reader, skipped otherwise.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.publish import ifc_export as X  # noqa: E402
from foamcad.publish import ifc_inspect, ifc_writer as W  # noqa: E402

try:  # pragma: no cover - environment dependent
    import ifcopenshell  # noqa: E402
    import ifcopenshell.util.element as _ue  # noqa: E402
    import ifcopenshell.util.placement as _pl  # noqa: E402
except Exception:  # noqa: BLE001
    ifcopenshell = None


def box(w, d, h):
    v = [(x, y, z) for x in (0.0, w) for y in (0.0, d) for z in (0.0, h)]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tri = []
    for a, b, c, e in quads:
        tri += [(a, b, c), (a, c, e)]
    return W.Mesh(v, tri, True)


def spec(schema="IFC4", unit="mm", offset=(0.0, 0.0, 0.0), mode="site_placement", walls=3):
    s = W.ModelSpec(
        schema=schema, unit=unit, site_offset_mm=offset, offset_mode=mode,
        project_guid=W.derive_guid("p"), site_guid=W.derive_guid("s"), building_guid=W.derive_guid("b"),
        storeys=[W.StoreySpec("Level 0", W.derive_guid("l0"), 0.0),
                 W.StoreySpec("Level 1", W.derive_guid("l1"), 3000.0)])
    for i in range(walls):
        s.elements.append(W.ElementSpec(
            W.derive_guid("w", str(i)), f"Wall {i}", "IfcWall",
            W.Frame((offset[0] + i * 1000.0, offset[1] + 7.5, offset[2] + 10.0), (0, 0, 1), (1, 0, 0)),
            box(100.0, 200.0, 300.0), "Level 0", shape_key="wall-a",
            psets={"Pset_Test": {"Width": 0.5, "Mark": "A", "Fire": True, "Count": 3}},
            classifications=[W.Classification("Uniclass", "Ss_25_10", "Walls")]))
    s.elements.append(W.ElementSpec(
        W.derive_guid("x"), "Odd body", "IfcBuildingElementProxy",
        W.Frame((offset[0] + 50.0, offset[1], offset[2] + 3000.0), (0, 0, 1), (0, 1, 0)),
        box(10.0, 20.0, 30.0), "Level 1"))
    return s


class TestText(unittest.TestCase):
    def test_guid_form_and_determinism(self):
        g = W.derive_guid("a", "b")
        self.assertEqual(len(g), 22)
        self.assertTrue(W.is_guid(g))
        self.assertEqual(g, W.derive_guid("a", "b"))
        self.assertNotEqual(g, W.derive_guid("a", "c"))
        self.assertFalse(W.is_guid("short"))
        self.assertFalse(W.is_guid("Z" * 22))  # first character must fit 128 bits

    def test_string_escaping_round_trips(self):
        for text in ("plain", "it's", "back\\slash", "Straße 3 µm 中", "mix 'a'\\ é end"):
            quoted = W.step_string(text)
            self.assertTrue(quoted.isascii(), quoted)
            parsed = ifc_inspect._Parser(quoted).value()
            self.assertEqual(parsed, text)

    def test_reals_keep_every_digit(self):
        for value in (0.0, 1.0, -2.5, 1e-7, 1.2345678901234567, 499000007.1234568, 5e8, 1e21):
            text = W.step_real(value)
            self.assertIn(".", text)
            self.assertEqual(float(text.replace(".E", "E").replace(".e", "e")), value)


class TestWriterAndReader(unittest.TestCase):
    def test_hierarchy_units_counts_and_guids(self):
        s = spec()
        text, index = W.write_ifc(s)
        r = ifc_inspect.inspect_ifc(text)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["schema"], "IFC4")
        self.assertEqual(r["units"]["length"], "mm")
        self.assertEqual(r["units"]["mm_per_unit"], 1.0)
        self.assertEqual(r["project"]["guid"], s.project_guid)
        self.assertEqual(r["aggregates"][s.project_guid], [s.site_guid])
        self.assertEqual(r["aggregates"][s.site_guid], [s.building_guid])
        self.assertEqual(sorted(r["aggregates"][s.building_guid]), sorted(st.guid for st in s.storeys))
        self.assertEqual(sorted(r["elements"]), sorted(e.guid for e in s.elements))
        for e in s.elements:
            got = r["elements"][e.guid]
            self.assertEqual(got["class"], e.ifc_class.upper())
            self.assertEqual(got["storey_name"], e.storey)
            self.assertEqual(got["triangles"], 12)
            self.assertTrue(got["closed"])
        self.assertEqual(r["class_counts"]["IFCBUILDINGSTOREY"], 2)

    def test_units_metres_gives_same_millimetres(self):
        a = ifc_inspect.inspect_ifc(W.write_ifc(spec(unit="mm"))[0])
        b = ifc_inspect.inspect_ifc(W.write_ifc(spec(unit="m"))[0])
        self.assertEqual(b["units"]["length"], "m")
        self.assertEqual(b["units"]["mm_per_unit"], 1000.0)
        for guid, info in a["elements"].items():
            other = b["elements"][guid]
            for i in range(3):
                self.assertAlmostEqual(info["origin_global_mm"][i], other["origin_global_mm"][i], places=9)
            self.assertAlmostEqual(info["volume_mm3"], other["volume_mm3"], delta=1e-6 * info["volume_mm3"])

    def test_volume_and_bbox_from_the_file(self):
        r = ifc_inspect.inspect_ifc(W.write_ifc(spec())[0])
        wall = r["elements"][W.derive_guid("w", "0")]
        self.assertAlmostEqual(wall["volume_mm3"], 100.0 * 200.0 * 300.0, delta=1e-6)
        self.assertEqual(wall["bbox_min_global_mm"], (0.0, 7.5, 10.0))
        self.assertEqual(wall["bbox_max_global_mm"], (100.0, 207.5, 310.0))

    def test_rotation_survives(self):
        r = ifc_inspect.inspect_ifc(W.write_ifc(spec())[0])
        odd = r["elements"][W.derive_guid("x")]
        self.assertEqual(odd["x_axis"], (0.0, 1.0, 0.0))
        self.assertEqual(odd["z_axis"], (0.0, 0.0, 1.0))
        # box 10 x 20 x 30 turned 90 degrees about Z occupies x in [-20, 0], y in [0, 10]
        self.assertAlmostEqual(odd["bbox_min_global_mm"][0], 50.0 - 20.0, places=9)
        self.assertAlmostEqual(odd["bbox_max_global_mm"][1], 10.0, places=9)

    def test_large_coordinates_both_modes_lose_nothing(self):
        offset = (500_000_000.0, 499_000_000.0, 0.0)
        for mode in ("site_placement", "map_conversion"):
            for schema in ("IFC4", "IFC4X3"):
                s = spec(schema=schema, offset=offset, mode=mode)
                text, _ = W.write_ifc(s)
                r = ifc_inspect.inspect_ifc(text)
                self.assertEqual(r["problems"], [], (mode, schema))
                for e in s.elements:
                    got = r["elements"][e.guid]
                    for i in range(3):
                        self.assertEqual(got["origin_global_mm"][i], e.frame.origin[i], (mode, schema, e.name))
                # elements stay small relative to the site: no coordinate above a kilometre in a mesh
                wall = r["elements"][s.elements[0].guid]
                self.assertLess(max(abs(c) for c in wall["bbox_max_mm"]) if mode == "map_conversion"
                                else 1.0, 1e5)
                if mode == "map_conversion":
                    mc = r["map_conversion"]
                    self.assertEqual((mc["eastings_m"], mc["northings_m"]), (500000.0, 499000.0))
                    self.assertEqual(r["site_origin_mm"], (0.0, 0.0, 0.0))
                else:
                    self.assertIsNone(r["map_conversion"])
                    self.assertEqual(r["site_origin_mm"], offset)

    def test_repeated_elements_share_one_representation_map(self):
        text, index = W.write_ifc(spec(walls=4))
        r = ifc_inspect.inspect_ifc(text)
        self.assertEqual(r["class_counts"]["IFCREPRESENTATIONMAP"], 1)
        self.assertEqual(r["class_counts"]["IFCMAPPEDITEM"], 4)
        self.assertEqual(r["class_counts"]["IFCWALLTYPE"], 1)
        # one triangulated set for the type + one for the odd proxy, not five
        self.assertEqual(r["class_counts"]["IFCTRIANGULATEDFACESET"], 2)
        (only_type,) = r["types"].values()
        self.assertEqual(len(only_type["members"]), 4)
        self.assertTrue(all(r["elements"][W.derive_guid("w", str(i))]["shared_geometry"] for i in range(4)))
        self.assertEqual(index["representation_maps"], 1)
        # a mapped instance still lands where its placement says
        w3 = r["elements"][W.derive_guid("w", "3")]
        self.assertEqual(w3["bbox_min_global_mm"], (3000.0, 7.5, 10.0))

    def test_a_single_element_is_not_typed(self):
        r = ifc_inspect.inspect_ifc(W.write_ifc(spec(walls=1))[0])
        self.assertNotIn("IFCREPRESENTATIONMAP", r["class_counts"])
        self.assertNotIn("IFCWALLTYPE", r["class_counts"])
        self.assertFalse(r["elements"][W.derive_guid("w", "0")]["shared_geometry"])

    def test_properties_and_classification(self):
        r = ifc_inspect.inspect_ifc(W.write_ifc(spec())[0])
        wall = r["elements"][W.derive_guid("w", "1")]
        props = wall["psets"]["Pset_Test"]
        self.assertEqual(props["Width"], {"value": 0.5, "type": "IFCREAL"})
        self.assertEqual(props["Mark"], {"value": "A", "type": "IFCLABEL"})
        self.assertEqual(props["Count"], {"value": 3, "type": "IFCINTEGER"})
        self.assertEqual(props["Fire"]["value"], "T")
        self.assertEqual(wall["classifications"], [("Uniclass", "Ss_25_10")])

    def test_output_is_deterministic_and_unchanged_elements_keep_their_text(self):
        a, _ = W.write_ifc(spec())
        b, _ = W.write_ifc(spec())
        self.assertEqual(a, b)
        edited = spec()
        edited.elements[1].frame = W.Frame((9999.0, 1.0, 2.0), (0, 0, 1), (1, 0, 0))
        c, _ = W.write_ifc(edited)
        ra, rc = ifc_inspect.inspect_ifc(a), ifc_inspect.inspect_ifc(c)
        self.assertEqual(sorted(ra["guids"]), sorted(rc["guids"]))
        moved = W.derive_guid("w", "1")
        for guid, info in ra["elements"].items():
            if guid == moved:
                self.assertNotEqual(info["origin_global_mm"], rc["elements"][guid]["origin_global_mm"])
            else:
                for key in ("origin_global_mm", "bbox_min_global_mm", "volume_mm3", "psets", "storey"):
                    self.assertEqual(info[key], rc["elements"][guid][key], (guid, key))

    def test_refusals(self):
        s = spec()
        s.elements[0].ifc_class = "IfcStair"
        with self.assertRaisesRegex(W.IfcWriteError, "outside the declared subset"):
            W.write_ifc(s)
        s = spec()
        s.elements[0].storey = "Level 9"
        with self.assertRaisesRegex(W.IfcWriteError, "storey 'Level 9' is not defined"):
            W.write_ifc(s)
        s = spec()
        s.elements[1].guid = s.elements[0].guid
        with self.assertRaisesRegex(W.IfcWriteError, "used by both"):
            W.write_ifc(s)
        s = spec()
        s.elements[0].guid = "nope"
        with self.assertRaisesRegex(W.IfcWriteError, "no valid GlobalId"):
            W.write_ifc(s)
        with self.assertRaisesRegex(W.IfcWriteError, "schema must be"):
            W.write_ifc(spec(schema="IFC9"))

    def test_colour_material_and_quantities_round_trip(self):
        # BUG-743: styled face sets, IfcMaterial and base quantities are written and read back.
        s = spec(walls=2)
        q = {"GrossVolume": 6.0e6, "GrossSurfaceArea": 2.2e5, "Height": 300.0}
        for e in s.elements[:2]:
            e.colour, e.material, e.quantities = (0.2, 0.4, 0.6), "Concrete", dict(q)
        text, _ = W.write_ifc(s)
        r = ifc_inspect.inspect_ifc(text)
        wall = r["elements"][W.derive_guid("w", "1")]
        self.assertEqual(wall["colour"], (0.2, 0.4, 0.6))
        self.assertEqual(wall["material"], "Concrete")
        for k, v in q.items():
            self.assertAlmostEqual(wall["quantities"][k], v, delta=v * 1e-9)
        proxy = r["elements"][W.derive_guid("x")]
        self.assertEqual((proxy["colour"], proxy["material"], proxy["quantities"]), (None, None, {}))
        if ifcopenshell is not None:
            f = ifcopenshell.file.from_string(text)
            e = f.by_guid(W.derive_guid("w", "1"))
            import ifcopenshell.util.element as ue
            self.assertEqual(ue.get_material(e).Name, "Concrete")
            qto = ue.get_psets(e, qtos_only=True)["Qto_FoamCADBaseQuantities"]
            self.assertAlmostEqual(qto["GrossVolume"], 6.0e-3, places=12)
            self.assertAlmostEqual(qto["Height"], 300.0, places=9)  # project length unit is mm
            styles = f.by_type("IfcColourRgb")
            self.assertEqual([(c.Red, c.Green, c.Blue) for c in styles], [(0.2, 0.4, 0.6)])

    @unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
    def test_openings_and_face_colours_round_trip(self):
        # BUG-743: IfcOpeningElement + IfcRelVoidsElement, and IfcIndexedColourMap per-face colours.
        s = spec(walls=2)
        red, blue = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
        wall = s.elements[1]
        wall.shape_key = ""  # shared types carry the first member's styles; keep this one standalone
        wall.mesh.face_colours = [red if i < 6 else blue for i in range(len(wall.mesh.triangles))]
        wall.openings = [W.OpeningSpec(W.derive_guid("o", "door"), "Door void",
                                       W.Frame((20.0, -5.0, 0.0)), box(40.0, 210.0, 120.0))]
        wall.openings[0].filling_guid = s.elements[2].guid  # the proxy "Odd body" fills the void
        text, _ = W.write_ifc(s)
        f = ifcopenshell.file.from_string(text)
        fills = f.by_type("IfcRelFillsElement")
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0].RelatedBuildingElement.GlobalId, s.elements[2].guid)
        self.assertEqual(fills[0].RelatingOpeningElement.Name, "Door void")
        voids = f.by_type("IfcRelVoidsElement")
        self.assertEqual(len(voids), 1)
        opening = voids[0].RelatedOpeningElement
        self.assertTrue(opening.is_a("IfcOpeningElement"))
        self.assertEqual(opening.Name, "Door void")
        self.assertEqual(opening.GlobalId, W.derive_guid("o", "door"))
        self.assertEqual(voids[0].RelatingBuildingElement.GlobalId, wall.guid)
        self.assertEqual(voids[0].RelatingBuildingElement.Name, "Wall 1")
        # placement chain: the opening sits (20, -5, 0) from its wall
        m = _pl.get_local_placement(opening.ObjectPlacement)
        w = _pl.get_local_placement(voids[0].RelatingBuildingElement.ObjectPlacement)
        self.assertAlmostEqual(m[0][3] - w[0][3], 20.0, places=9)
        self.assertAlmostEqual(m[1][3] - w[1][3], -5.0, places=9)
        # per-face colours
        maps = f.by_type("IfcIndexedColourMap")
        self.assertEqual(len(maps), 1)
        cm = maps[0]
        self.assertEqual(cm.MappedTo.is_a(), "IfcTriangulatedFaceSet")
        self.assertEqual([tuple(c) for c in cm.Colours.ColourList], [red, blue])
        self.assertEqual(list(cm.ColourIndex), [1] * 6 + [2] * 6)
        # the plain walls carry neither
        self.assertEqual(len(f.by_type("IfcOpeningElement")), 1)
        # the independent reader still parses it, with no problems
        r = ifc_inspect.inspect_ifc(text)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["voids"], [(wall.guid, W.derive_guid("o", "door"), "Door void")])

    def test_opening_and_face_colour_refusals(self):
        s = spec(walls=1)
        s.elements[0].mesh.face_colours = [(0.1, 0.1, 0.1)]  # wrong length
        with self.assertRaises(W.IfcWriteError):
            W.write_ifc(s)
        s = spec(walls=1)
        s.elements[0].openings = [W.OpeningSpec("bad", "x", W.Frame(), box(1, 1, 1))]
        with self.assertRaises(W.IfcWriteError):
            W.write_ifc(s)

    @unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
    def test_doors_windows_layers_profiles_textures_round_trip(self):
        # BUG-743: IfcDoor/IfcWindow, layered and profiled materials, image textures.
        s = spec(walls=2)
        wall, odd = s.elements[0], s.elements[2]
        wall.shape_key = s.elements[1].shape_key = ""
        wall.layers = [("Brick", 100.0), ("Insulation", 50.0), ("Plaster", 15.0)]
        s.elements[1].texture_url, s.elements[1].texture_scale_mm = "textures/brick.png", 500.0
        odd.ifc_class = "IfcDoor"
        s.elements.append(W.ElementSpec(W.derive_guid("win"), "Window 1", "IfcWindow", W.Frame(), box(900.0, 60.0, 1200.0),
                                        "Level 0", profile=("Aluminium", 60.0, 40.0)))
        text, _ = W.write_ifc(s)
        f = ifcopenshell.file.from_string(text)
        door = f.by_guid(odd.guid)
        self.assertTrue(door.is_a("IfcDoor"))
        self.assertAlmostEqual(door.OverallHeight, 30.0, places=9)
        self.assertAlmostEqual(door.OverallWidth, 20.0, places=9)
        self.assertTrue(f.by_guid(W.derive_guid("win")).is_a("IfcWindow"))
        self.assertAlmostEqual(f.by_guid(W.derive_guid("win")).OverallWidth, 900.0, places=9)
        for schema in ("IFC4X3",):
            x = spec(schema=schema, walls=1)
            x.elements[1].ifc_class = "IfcDoor"
            g = ifcopenshell.file.from_string(W.write_ifc(x)[0]).by_guid(x.elements[1].guid)
            self.assertAlmostEqual(g.OverallHeight, 30.0, places=9)
        mat = _ue.get_material(f.by_guid(wall.guid))
        self.assertTrue(mat.is_a("IfcMaterialLayerSetUsage"))
        self.assertEqual([(l.Material.Name, l.LayerThickness) for l in mat.ForLayerSet.MaterialLayers],
                         [("Brick", 100.0), ("Insulation", 50.0), ("Plaster", 15.0)])
        prof = _ue.get_material(f.by_guid(W.derive_guid("win")))
        self.assertTrue(prof.is_a("IfcMaterialProfileSet"))
        self.assertEqual(prof.MaterialProfiles[0].Material.Name, "Aluminium")
        self.assertEqual((prof.MaterialProfiles[0].Profile.XDim, prof.MaterialProfiles[0].Profile.YDim), (60.0, 40.0))
        tm = f.by_type("IfcIndexedTriangleTextureMap")
        self.assertEqual(len(tm), 1)
        self.assertEqual(tm[0].Maps[0].URLReference, "textures/brick.png")
        self.assertEqual(len(tm[0].TexCoordIndex), 12)
        self.assertEqual(len(tm[0].TexCoords.TexCoordsList), 36)
        r = ifc_inspect.inspect_ifc(text)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["elements"][wall.guid]["layers"],
                         [("Brick", 100.0), ("Insulation", 50.0), ("Plaster", 15.0)])
        self.assertEqual(r["elements"][W.derive_guid("win")]["profile"], ("Aluminium", 60.0, 40.0))
        self.assertEqual(r["elements"][s.elements[1].guid]["texture"], "textures/brick.png")
        for bad in ({"layers": [("", 5.0)]}, {"layers": [("A", 0.0)]}, {"profile": ("", 1.0, 1.0)}):
            t = spec(walls=1)
            for k, v in bad.items():
                setattr(t.elements[0], k, v)
            with self.assertRaises(W.IfcWriteError):
                W.write_ifc(t)

    @unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
    def test_spaces_bodyless_elements_and_relations_round_trip(self):
        # BUG-743: IfcSpace, body-less elements and the stored non-containment relations are written.
        s = spec(walls=2)
        w0, w1, odd = s.elements[0], s.elements[1], s.elements[2]
        w0.shape_key = w1.shape_key = ""
        w1.ifc_class = "IfcCovering"
        space = W.ElementSpec(W.derive_guid("sp"), "Room 1", "IfcSpace", W.Frame(), box(900.0, 900.0, 2500.0),
                              "Level 0", predefined="INTERNAL")
        ghost = W.ElementSpec(W.derive_guid("gh"), "Ghost", "IfcBuildingElementProxy", W.Frame((5.0, 6.0, 7.0)),
                              W.Mesh([], [], False), "Level 0", bodyless=True,
                              psets={"Pset_Test": {"Mark": "G"}})
        s.elements += [space, ghost]
        ref = lambda e: {"guid": e.guid, "class": e.ifc_class, "name": e.name}  # noqa: E731
        w0.relations = {
            "aggregates": [ref(ghost)], "nested_by": [ref(odd)], "covers": [ref(w1)],
            "connects": [{"relation": "IfcRelConnectsPathElements", "direction": "to", **ref(w1),
                          "own_end": "ATEND", "other_end": "ATSTART"}],
            "groups": [{"guid": W.derive_guid("sys"), "class": "IfcSystem", "name": "HVAC"}],
            "space_boundaries": [{**ref(space), "physical": "PHYSICAL", "internal": "INTERNAL"}],
            "part_of": [{"guid": "missing-guid", "class": "IfcWall", "name": "gone"}],
        }
        w1.relations = {"groups": [{"guid": W.derive_guid("sys"), "class": "IfcSystem", "name": "HVAC"}],
                        "aggregates": [{"guid": "x" * 22, "class": "IfcWall", "name": "outside the file"}]}
        text, index = W.write_ifc(s)
        f = ifcopenshell.file.from_string(text)
        sp = f.by_guid(space.guid)
        self.assertTrue(sp.is_a("IfcSpace"))
        self.assertEqual(sp.Decomposes[0].RelatingObject.Name, "Level 0")
        g = f.by_guid(ghost.guid)
        self.assertIsNone(g.Representation)
        self.assertEqual(_ue.get_psets(g)["Pset_Test"]["Mark"], "G")
        self.assertEqual(g.Decomposes[0].RelatingObject.GlobalId, w0.guid)
        self.assertEqual(f.by_guid(odd.guid).Nests[0].RelatingObject.GlobalId, w0.guid)
        self.assertEqual(f.by_guid(w1.guid).CoversElements[0].RelatingBuildingElement.GlobalId, w0.guid)
        path = f.by_type("IfcRelConnectsPathElements")
        self.assertEqual(len(path), 1)
        self.assertEqual((path[0].RelatingElement.GlobalId, path[0].RelatedElement.GlobalId),
                         (w0.guid, w1.guid))
        self.assertEqual((path[0].RelatingConnectionType, path[0].RelatedConnectionType), ("ATEND", "ATSTART"))
        systems = f.by_type("IfcSystem")
        self.assertEqual(len(systems), 1)
        self.assertEqual(sorted(o.GlobalId for o in systems[0].IsGroupedBy[0].RelatedObjects),
                         sorted([w0.guid, w1.guid]))
        sb = f.by_type("IfcRelSpaceBoundary")
        self.assertEqual((len(sb), sb[0].RelatingSpace.GlobalId, sb[0].RelatedBuildingElement.GlobalId),
                         (1, space.guid, w0.guid))
        self.assertEqual(sb[0].InternalOrExternalBoundary, "INTERNAL")
        self.assertEqual([d["target"] for d in index["dropped_relations"]], ["x" * 22])
        r = ifc_inspect.inspect_ifc(text)
        self.assertEqual(r["problems"], [])
        self.assertEqual(r["elements"][space.guid]["storey_name"], "Level 0")
        self.assertIn(ghost.guid, r["elements"])
        bad = W.ElementSpec(W.derive_guid("b"), "B", "IfcWall", W.Frame(), box(1, 1, 1), "Level 0",
                            relations={"mystery": []})
        s.elements.append(bad)
        with self.assertRaises(W.IfcWriteError):
            W.write_ifc(s)

    @unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
    def test_relationship_ids_and_group_classes_round_trip(self):
        # BUG-1000: a relation record's ``rel`` id is written back as that relationship's GlobalId; members one
        # relationship joined stay in one; group classes keep their class and a schema-valid attribute count.
        import ifcopenshell.validate

        s = spec(walls=3)
        w0, w1, w2, odd = s.elements[:4]
        for e in (w0, w1, w2):
            e.shape_key = ""
        w2.ifc_class = "IfcCovering"
        space = W.ElementSpec(W.derive_guid("sp"), "Room 1", "IfcSpace", W.Frame(), box(900.0, 900.0, 2500.0),
                              "Level 0", predefined="INTERNAL",
                              relations={"part_of": [{"guid": s.storeys[0].guid, "class": "IfcBuildingStorey",
                                                      "name": "Level 0", "rel": W.derive_guid("r-sp")}]})
        s.elements.append(space)
        ref = lambda e, rel: {"guid": e.guid, "class": e.ifc_class, "name": e.name, "rel": W.derive_guid(rel)}  # noqa: E731
        zone = {"guid": W.derive_guid("zone"), "class": "IfcZone", "name": "Zone A", "rel": W.derive_guid("r-zone")}
        dist = {"guid": W.derive_guid("dist"), "class": "IfcDistributionSystem", "name": "Supply",
                "rel": W.derive_guid("r-dist")}
        w0.relations = {
            "aggregates": [ref(w1, "r-agg"), ref(odd, "r-agg")], "covers": [ref(w2, "r-cov")],
            "nested_by": [ref(odd, "r-nest")],
            "connects": [{"relation": "IfcRelConnectsElements", "direction": "to", **ref(w1, "r-con")}],
            "space_boundaries": [{**ref(space, "r-sb"), "physical": "PHYSICAL", "internal": "INTERNAL"}],
            "groups": [zone, dist]}
        w1.relations = {"groups": [dict(zone)]}
        space.relations["groups"] = [{**zone, "rel": W.derive_guid("r-zone-2")}]
        text, index = W.write_ifc(s)
        f = ifcopenshell.file.from_string(text)
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(f, logger)
        self.assertEqual([x["message"] for x in logger.statements], [])
        agg = f.by_guid(W.derive_guid("r-agg"))
        self.assertEqual(sorted(o.GlobalId for o in agg.RelatedObjects), sorted([w1.guid, odd.guid]))
        for rel, cls in (("r-cov", "IfcRelCoversBldgElements"), ("r-nest", "IfcRelNests"),
                         ("r-con", "IfcRelConnectsElements"), ("r-sb", "IfcRelSpaceBoundary"),
                         ("r-dist", "IfcRelAssignsToGroup"), ("r-sp", "IfcRelAggregates")):
            self.assertTrue(f.by_guid(W.derive_guid(rel)).is_a(cls), rel)
        self.assertEqual(f.by_guid(W.derive_guid("r-sp")).RelatingObject.GlobalId, s.storeys[0].guid)
        z = f.by_guid(zone["guid"])
        self.assertTrue(z.is_a("IfcZone"))
        self.assertEqual(sorted(o.GlobalId for o in f.by_guid(zone["rel"]).RelatedObjects), sorted([w0.guid, w1.guid]))
        self.assertEqual([o.GlobalId for o in f.by_guid(W.derive_guid("r-zone-2")).RelatedObjects], [space.guid])
        self.assertTrue(f.by_guid(dist["guid"]).is_a("IfcDistributionSystem"))
        self.assertEqual(index["kept_relation_ids"], 9)
        # an id another entity already uses is not reused: the relationship gets a derived one
        w0.relations["covers"] = [{**ref(w2, "x"), "rel": w1.guid}]
        f2 = ifcopenshell.file.from_string(W.write_ifc(s)[0])
        self.assertTrue(f2.by_guid(w1.guid).is_a("IfcWall"))
        self.assertEqual(len(f2.by_type("IfcRelCoversBldgElements")), 1)

    def test_reader_reports_what_it_cannot_read(self):
        text, _ = W.write_ifc(spec())
        broken = text.replace(".MILLI.", ".NANO.")
        r = ifc_inspect.inspect_ifc(broken)
        self.assertTrue(any("prefix" in p or "length unit" in p for p in r["problems"]), r["problems"])
        with self.assertRaises(ifc_inspect.IfcParseError):
            ifc_inspect.inspect_ifc("not a step file")

    @unittest.skipIf(ifcopenshell is None, "ifcopenshell is not installed")
    def test_ifcopenshell_agrees(self):
        offset = (500_000_000.0, 499_000_000.0, 0.0)
        for schema in ("IFC4", "IFC4X3"):
            for mode in ("site_placement", "map_conversion"):
                s = spec(schema=schema, offset=offset, mode=mode)
                text, _ = W.write_ifc(s)
                f = ifcopenshell.file.from_string(text)
                self.assertEqual(len(f.by_type("IfcBuildingStorey")), 2)
                self.assertEqual(len(f.by_type("IfcWall")), 3)
                shift = (0.0, 0.0, 0.0) if mode == "site_placement" else offset
                for e in f.by_type("IfcWall"):
                    spec_e = next(x for x in s.elements if x.guid == e.GlobalId)
                    m = _pl.get_local_placement(e.ObjectPlacement)
                    for i in range(3):
                        self.assertAlmostEqual(m[i][3] + (shift[i] if mode == "map_conversion" else 0.0),
                                               spec_e.frame.origin[i], delta=1e-6)
                    self.assertEqual(_ue.get_psets(e)["Pset_Test"]["Mark"], "A")
                    self.assertEqual(e.IsTypedBy[0].RelatingType.is_a(), "IfcWallType")


class TestPlanning(unittest.TestCase):
    def test_class_inference(self):
        self.assertEqual(X.infer_class("Wall"), "IfcWall")
        self.assertEqual(X.infer_class("Building Element Proxy"), "IfcBuildingElementProxy")
        self.assertEqual(X.infer_class("IfcSlab"), "IfcSlab")
        self.assertEqual(X.infer_class("Door"), "IfcDoor")
        self.assertEqual(X.infer_class("Stair"), None)  # outside the declared subset
        self.assertEqual(X.infer_class(""), None)
        self.assertEqual(X.infer_class(None), None)

    def test_offset_only_when_coordinates_are_large(self):
        self.assertEqual(X.choose_offset((0, 0, 0), (5000, 5000, 3000)), (0.0, 0.0, 0.0))
        off = X.choose_offset((500_000_123.4, 499_000_456.7, -10.0), (500_001_000.0, 499_001_000.0, 2000.0))
        self.assertEqual(off, (500_000_000.0, 499_000_000.0, 0.0))
        self.assertEqual(X.choose_offset((-2e6, 0, 0), (-1.9e6, 10, 10)), (-2_000_000.0, 0.0, 0.0))

    def test_storeys(self):
        recs = [dict(name="A", zmin=0.0, group=None, storey=None),
                dict(name="B", zmin=3100.0, group=None, storey=None),
                dict(name="C", zmin=6200.0, group=None, storey=None)]
        storeys, assign = X.plan_storeys(recs, "single")
        self.assertEqual(storeys, [("Level 0", 0.0)])
        self.assertEqual(set(assign.values()), {"Level 0"})
        storeys, assign = X.plan_storeys(recs, "by_elevation", height_mm=3000.0)
        self.assertEqual(storeys, [("Level 0", 0.0), ("Level 1", 3000.0), ("Level 2", 6000.0)])
        self.assertEqual(assign, {"A": "Level 0", "B": "Level 1", "C": "Level 2"})
        recs[0]["group"], recs[1]["group"] = "Ground", "Ground"
        storeys, assign = X.plan_storeys(recs, "by_group")
        self.assertEqual(assign["A"], "Ground")
        self.assertEqual(assign["C"], "Level 0")
        self.assertEqual(dict(storeys)["Ground"], 0.0)
        recs[2]["storey"] = "Roof"
        storeys, assign = X.plan_storeys(recs, "single")
        self.assertEqual(assign["C"], "Roof")  # an explicit assignment always wins
        self.assertEqual(dict(storeys)["Roof"], 6200.0)

    def test_shape_key_ignores_translation_not_size(self):
        m = box(100.0, 50.0, 20.0)
        moved = W.Mesh([(x + 7000.0, y - 3.0, z) for x, y, z in m.vertices], m.triangles, True)
        bigger = box(100.0, 50.0, 21.0)
        self.assertEqual(X.shape_key(m.vertices, m.triangles), X.shape_key(moved.vertices, moved.triangles))
        self.assertNotEqual(X.shape_key(m.vertices, m.triangles), X.shape_key(bigger.vertices, bigger.triangles))

    def test_loss_report_names_every_object_and_its_loss(self):
        rows = [
            X.ReportRow(object="Body", label="Body", ifc_class="IfcBuildingElementProxy", mapping="no BIM class: proxy",
                        guid="g" * 22, guid_origin="new", storey="Level 0", type_group=None, triangles=12,
                        volume_mm3=1.0, mesh_volume_mm3=1.0),
            X.ReportRow(object="Wall1", label="Wall1", ifc_class="IfcWall", mapping="assigned",
                        guid="h" * 22, guid_origin="stored", storey="Level 0", type_group="T1", triangles=12,
                        volume_mm3=2.0, mesh_volume_mm3=1.9),
        ]
        rep = X.build_report(rows, excluded=[("Sketch", "no solid")], options={"schema": "IFC4"})
        self.assertEqual(rep["counts"]["objects"], 2)
        self.assertEqual(rep["counts"]["proxies"], 1)
        self.assertEqual(rep["counts"]["excluded"], 1)
        self.assertEqual(rep["objects"][0]["class"], "IfcBuildingElementProxy")
        self.assertTrue(any("proxy" in loss for loss in rep["objects"][0]["losses"]))
        self.assertTrue(all("tessellat" in " ".join(o["losses"]) for o in rep["objects"]))
        self.assertEqual(rep["excluded"], [{"object": "Sketch", "reason": "no solid"}])
        self.assertIn("global_losses", rep)
        self.assertEqual(rep["objects"][1]["mesh_volume_error_mm3"], 0.1)


if __name__ == "__main__":
    unittest.main()
