# SPDX-License-Identifier: LGPL-2.1-or-later
"""G1 STEP round trip (IO-3/IO-4, CR-14): the pure parts of foamcad.cad.step_compare
and the import-structure default. Plain CPython: no FoamCAD needed."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import step_compare as sc  # noqa: E402

_MM = ("#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n"
       "#2=PRODUCT('Asm','Asm','',(#8));\n#3=PRODUCT('Pin','Pin','',(#9));\n"
       "#4=NEXT_ASSEMBLY_USAGE_OCCURRENCE('1','a','',#5,#6,$);\n"
       "#7=COLOUR_RGB('',1.,0.,0.);\n#8=PRESENTATION_LAYER_ASSIGNMENT('Pins','',(#12));\n")
_INCH = ("#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n"
         "#2=( CONVERSION_BASED_UNIT('INCH',#3) LENGTH_UNIT() NAMED_UNIT(#4) );\n")
_PRIMARY = "#7=DRAUGHTING_PRE_DEFINED_COLOUR('red');"
_METRE = "#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );\n"


def occ(path, **kw):
    base = dict(path=path, name=path.split("/")[-1], placement=[0, 0, 0, 0, 0, 0, 1],
                colours=[[255, 0, 0]] * 6, face_names=[], volume=6000.0, area=2200.0,
                bbox=[0, 0, 0, 10, 20, 30], valid=True, layer="")
    base.update(kw)
    return base


def snap(*occs, units="mm", layers=()):
    return {"units": units, "occurrences": list(occs), "layers": list(layers)}


class StepText(unittest.TestCase):
    def test_units(self):
        self.assertEqual(sc.parse_step_text(_MM)["units"], "mm")
        self.assertEqual(sc.parse_step_text(_INCH)["units"], "inch")
        self.assertEqual(sc.parse_step_text(_METRE)["units"], "m")

    def test_products_occurrences_colours_layers(self):
        info = sc.parse_step_text(_MM)
        self.assertEqual(info["products"], ["Asm", "Pin"])
        self.assertEqual(info["assembly_usages"], 1)
        self.assertEqual(info["colour_count"], 1)
        self.assertEqual(info["layers"], ["Pins"])


    def test_primary_colours_are_counted(self):
        self.assertEqual(sc.parse_step_text(_PRIMARY)["colour_count"], 1)


class Compare(unittest.TestCase):
    def test_a_links_own_label_must_read_back(self):
        """BUG-441: the label of the App::Link travels as the usage name, so a reread that
        names the occurrence after its product is a mismatch, not a declared loss."""
        source = snap(occ("Asm/Sub2/Pin", name="Pin", link_components=[1]))
        lost = sc.compare_snapshots(source, snap(occ("Asm/Sub001/Pin001", name="Pin001")))
        self.assertFalse(lost["ok"], lost)
        self.assertEqual([m["attribute"] for m in lost["mismatches"]], ["instance_name"])
        kept = sc.compare_snapshots(source, snap(occ("Asm/Sub2/Pin", name="Pin001")))
        self.assertTrue(kept["ok"] and kept["lossless"], kept)

    def test_a_wrong_group_is_still_a_nesting_mismatch(self):
        source = snap(occ("Asm/Sub/Pin", name="Pin"))
        report = sc.compare_snapshots(source, snap(occ("Asm/Other/Pin", name="Pin")))
        self.assertEqual([m["attribute"] for m in report["mismatches"]], ["nesting"])

    def test_identical_is_complete(self):
        a = snap(occ("Asm/Pin"), occ("Asm/Pin2", name="Pin2", placement=[50, 0, 0, 0, 0, 0, 1],
                                    bbox=[50, 0, 0, 60, 20, 30]))
        report = sc.compare_snapshots(a, a)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["mismatches"], [])
        self.assertEqual(report["losses"], [])

    def test_numeric_suffix_added_by_the_reader_is_not_a_rename(self):
        report = sc.compare_snapshots(snap(occ("Asm/Pin")), snap(occ("Asm/Pin001")))
        self.assertTrue(report["ok"], report)

    def test_renamed_body_is_a_mismatch(self):
        report = sc.compare_snapshots(snap(occ("Asm/Pin")), snap(occ("Asm/Bolt")))
        self.assertFalse(report["ok"])
        self.assertEqual({m["attribute"] for m in report["mismatches"]}, {"name"})

    def test_changed_colour_is_a_mismatch(self):
        report = sc.compare_snapshots(snap(occ("Asm/Pin")),
                                      snap(occ("Asm/Pin", colours=[[0, 255, 0]] * 6)))
        self.assertFalse(report["ok"])
        self.assertEqual(report["mismatches"][0]["attribute"], "colours")

    def test_lost_occurrence_and_extra_occurrence(self):
        report = sc.compare_snapshots(snap(occ("Asm/Pin"), occ("Asm/Pin2", bbox=[5, 5, 5, 6, 6, 6], volume=1.0)),
                                      snap(occ("Asm/Pin")))
        self.assertFalse(report["ok"])
        self.assertEqual(report["mismatches"][0]["attribute"], "occurrence")

    def test_placement_difference_is_a_mismatch(self):
        moved = occ("Asm/Pin", placement=[1, 0, 0, 0, 0, 0, 1])
        report = sc.compare_snapshots(snap(occ("Asm/Pin")), snap(moved))
        self.assertIn("placement", {m["attribute"] for m in report["mismatches"]})

    def test_quaternion_sign_is_not_a_difference(self):
        a = occ("Asm/Pin", placement=[0, 0, 0, 0, 0, 0.5, 0.8660254037844386])
        b = occ("Asm/Pin", placement=[0, 0, 0, 0, 0, -0.5, -0.8660254037844386])
        self.assertTrue(sc.compare_snapshots(snap(a), snap(b))["ok"])

    def test_invalid_solid_is_a_mismatch(self):
        report = sc.compare_snapshots(snap(occ("Asm/Pin")), snap(occ("Asm/Pin", valid=False)))
        self.assertIn("valid", {m["attribute"] for m in report["mismatches"]})

    def test_unsupported_attribute_is_reported_as_loss_not_dropped(self):
        source = snap(occ("Asm/Pin", unsupported=["material"]))
        report = sc.compare_snapshots(source, snap(occ("Asm/Pin")))
        self.assertEqual([l["attribute"] for l in report["losses"]], ["material"])
        self.assertEqual(report["mismatches"], [])
        self.assertTrue(report["ok"])           # declared limit: reported, not a failure
        self.assertFalse(report["lossless"])    # but never silently "complete"

    def test_layers_edge_colours_and_instance_names_are_supported_now(self):
        """BUG-440 / BUG-441: written to the file, so a reread that lacks them is a mismatch."""
        self.assertTrue({"layer", "edge_colours", "instance_name"} <= set(sc.SUPPORTED))
        self.assertFalse({"layer", "edge_colours", "instance_name"} & set(sc.UNSUPPORTED))
        src = occ("Asm/Pin", layer="Pins", edge_colours=[[255, 0, 0]] * 12)
        lost = sc.compare_snapshots(snap(src, layers=["Pins"]), snap(occ("Asm/Pin", layers=[])))
        self.assertEqual({m["attribute"] for m in lost["mismatches"]}, {"layer", "edge_colours"})
        kept = sc.compare_snapshots(snap(src, layers=["Pins"]),
                                    snap(occ("Asm/Pin", layers=["Pins"], edge_colours=[[255, 0, 0]] * 12)))
        self.assertTrue(kept["ok"] and kept["lossless"], kept)

    def test_instance_colour_override_is_carried(self):
        """BUG-441: the writer carries a per-occurrence override (recoloured clone), so a file that lacks it is a mismatch."""
        self.assertNotIn("instance_colour", sc.UNSUPPORTED)
        src = occ("Asm/Pin", colours=[[255, 255, 0]] * 6, colour_override=True)
        lost = sc.compare_snapshots(snap(src), snap(occ("Asm/Pin")))
        self.assertEqual(lost["losses"], [])
        self.assertEqual([m["attribute"] for m in lost["mismatches"]], ["colours"])
        self.assertFalse(lost["ok"])
        self.assertTrue(sc.compare_snapshots(snap(src), snap(src))["lossless"])

    def test_face_names_compared_only_when_the_source_has_them(self):
        names = ["top", "", "", "", "", ""]
        self.assertTrue(sc.compare_snapshots(snap(occ("A/P")), snap(occ("A/P", face_names=names)))["ok"])
        report = sc.compare_snapshots(snap(occ("A/P", face_names=names)), snap(occ("A/P")))
        self.assertIn("face_names", {m["attribute"] for m in report["mismatches"]})

    def test_unit_difference_is_reported(self):
        report = sc.compare_snapshots(snap(occ("A/P")), snap(occ("A/P"), units="inch"))
        self.assertIn("units", {m["attribute"] for m in report["mismatches"]})


class Independent(unittest.TestCase):
    def test_solid_multiset_comparison(self):
        solids = [{"volume": 6000.0, "area": 2200.0, "bbox": [0, 0, 0, 10, 20, 30], "valid": True}]
        same = sc.compare_independent(snap(occ("A/P")), {"units": "mm", "solids": solids,
                                                         "products": ["P"], "assembly_usages": 0,
                                                         "layers": [], "colour_count": 1})
        self.assertTrue(same["ok"], same)
        solids[0]["volume"] = 5000.0
        bad = sc.compare_independent(snap(occ("A/P")), {"units": "mm", "solids": solids,
                                                        "products": ["P"], "assembly_usages": 0,
                                                        "layers": [], "colour_count": 1})
        self.assertFalse(bad["ok"])


class Topology(unittest.TestCase):
    """BUG-442: counts taken from the file's own entities, with no OCCT reader behind them."""

    SOLID = [{"volume": 6000.0, "area": 2200.0, "bbox": [0, 0, 0, 10, 20, 30], "valid": True}]

    def indep(self, **extra):
        return {"units": "mm", "solids": list(self.SOLID), "products": ["P"], "assembly_usages": 0,
                "layers": [], "colour_count": 1, **extra}

    def test_file_entity_counts_are_parsed(self):
        info = sc.parse_step_text("#1=ADVANCED_FACE('',(#2),#3,.T.);\n#4=ADVANCED_FACE('',(#2),#3,.T.);\n"
                                  "#5=MANIFOLD_SOLID_BREP('',#6);\n")
        self.assertEqual((info["face_count"], info["solid_count"]), (2, 1))

    def test_a_face_count_that_disagrees_with_the_source_is_a_mismatch(self):
        source = dict(snap(occ("A/P")), distinct_faces=6, distinct_solids=1)
        self.assertTrue(sc.compare_independent(source, self.indep(face_count=6, solid_count=1))["ok"])
        bad = sc.compare_independent(source, self.indep(face_count=5, solid_count=1))
        self.assertFalse(bad["ok"])
        self.assertEqual([m["attribute"] for m in bad["mismatches"]], ["topology"])

    EDGES = ("#1=CARTESIAN_POINT('',(0.,0.,0.));\n#2=CARTESIAN_POINT('',(3.,4.,0.));\n"
             "#3=CARTESIAN_POINT('',(0.,0.,1.));\n#4=VERTEX_POINT('',#1);\n#5=VERTEX_POINT('',#2);\n"
             "#6=VERTEX_POINT('',#3);\n#7=LINE('',#1,#9);\n#8=CIRCLE('',#10,2.);\n"
             "#11=EDGE_CURVE('',#4,#5,#7,.T.);\n#12=EDGE_CURVE('',#4,#6,#8,.T.);\n")

    def test_straight_edge_lengths_are_measured_from_the_file_in_its_unit(self):
        # BUG-442: no OCCT reader; only the EDGE_CURVE on a LINE counts, scaled by the declared unit.
        self.assertEqual(sc.parse_step_text(_MM + self.EDGES)["line_edge_lengths"], [5.0])
        self.assertEqual(sc.parse_step_text(_INCH + self.EDGES)["line_edge_lengths"], [127.0])
        self.assertIsNone(sc.parse_step_text(self.EDGES)["line_edge_lengths"])

    def test_a_straight_edge_of_the_wrong_length_is_a_geometry_mismatch(self):
        source = dict(snap(occ("A/P")), line_edge_lengths=[5.0])
        self.assertTrue(sc.compare_independent(source, self.indep(line_edge_lengths=[5.0]))["ok"])
        for wrong in ([5000.0], [5.0, 5.0]):
            bad = sc.compare_independent(source, self.indep(line_edge_lengths=wrong))
            self.assertEqual([m["attribute"] for m in bad["mismatches"]], ["geometry"], wrong)

    def test_circular_edge_radii_are_measured_from_the_file_in_its_unit(self):
        # BUG-442: the EDGE_CURVE on a CIRCLE reads its radius from the file, scaled by the declared unit.
        self.assertEqual(sc.parse_step_text(_MM + self.EDGES)["circle_edge_radii"], [2.0])
        self.assertEqual(sc.parse_step_text(_INCH + self.EDGES)["circle_edge_radii"], [50.8])
        self.assertIsNone(sc.parse_step_text(self.EDGES)["circle_edge_radii"])

    def test_a_circular_edge_of_the_wrong_radius_is_a_geometry_mismatch(self):
        source = dict(snap(occ("A/P")), circle_edge_radii=[2.0])
        self.assertTrue(sc.compare_independent(source, self.indep(circle_edge_radii=[2.0]))["ok"])
        for wrong in ([2.5], [2.0, 2.0]):
            bad = sc.compare_independent(source, self.indep(circle_edge_radii=wrong))
            self.assertEqual([m["attribute"] for m in bad["mismatches"]], ["geometry"], wrong)

    def test_missing_layer_is_a_mismatch_in_the_independent_reader(self):
        source = snap(occ("A/P", layer="Pins"), layers=["Pins"])
        bad = sc.compare_independent(source, self.indep())
        self.assertEqual([m["attribute"] for m in bad["mismatches"]], ["layer"])


_ASSEMBLY = (
    "#10=PRODUCT('Machine','Machine','',(#8));\n#11=PRODUCT_DEFINITION_FORMATION('','',#10);\n"
    "#12=PRODUCT_DEFINITION('design','',#11,#9);\n"
    "#20=PRODUCT('Fastener','Fastener','',(#8));\n#21=PRODUCT_DEFINITION_FORMATION('','',#20);\n"
    "#22=PRODUCT_DEFINITION('design','',#21,#9);\n"
    "#30=PRODUCT('Plate','Plate','',(#8));\n#31=PRODUCT_DEFINITION_FORMATION('','',#30);\n"
    "#32=PRODUCT_DEFINITION('design','',#31,#9);\n"
    "#40=NEXT_ASSEMBLY_USAGE_OCCURRENCE('1','Plate','',#12,#32,$);\n"
    "#41=NEXT_ASSEMBLY_USAGE_OCCURRENCE('3','Fastener','',#12,#22,$);\n"
    "#42=NEXT_ASSEMBLY_USAGE_OCCURRENCE('4','Left clamp','',#12,#22,$);\n")


class _Obj:
    """The bits of a FoamCAD group/feature that `instance_labels` reads."""

    def __init__(self, name, label, group=None):
        self.Name, self.Label = name, label
        if group is not None:
            self.Group = group

    def isDerivedFrom(self, kind):
        return kind == "Part::Feature" and not hasattr(self, "Group")

    def hasExtension(self, kind):
        return kind == "App::GroupExtension" and hasattr(self, "Group")


class UsageNames(unittest.TestCase):
    """BUG-441: a link's label is the assembly-usage name and must survive the reread."""

    def test_the_assembly_graph_is_read_from_the_file(self):
        graph = sc.parse_step_text(_ASSEMBLY)["assembly"]
        self.assertEqual(graph["top"], ["Machine"])
        self.assertEqual([child for _n, child in graph["children"]["Machine"]],
                         ["Plate", "Fastener", "Fastener"])
        self.assertEqual(graph["children"]["Machine"][2][0], "Left clamp")

    def test_a_repeat_is_named_after_its_usage_not_its_product(self):
        graph = sc.parse_step_text(_ASSEMBLY)["assembly"]
        root = _Obj("Machine", "Machine", [_Obj("P", "Plate"), _Obj("F", "Fastener", []),
                                           _Obj("F1", "Fastener001", [])])
        self.assertEqual(sc.instance_labels([root], graph), {"F1": "Left clamp"})

    def test_placeholder_usage_names_leave_the_product_name(self):
        for name in ("", "1", "NAUO12", "none"):
            self.assertEqual(sc.usage_label((name, "Pin"), "Pin001"), "Pin001")
        self.assertEqual(sc.usage_label(("Left pin", "Pin"), "Pin001"), "Left pin")


class Defaults(unittest.TestCase):
    def test_step_keeps_structure_by_default_and_iges_does_not(self):
        from foamcad.prep import handlers  # noqa: PLC0415
        self.assertTrue(handlers.structure_default("DOC.IMPORT.STEP"))
        self.assertFalse(handlers.structure_default("DOC.IMPORT.IGES"))
        self.assertFalse(handlers.structure_default("DOC.IMPORT.STL"))


if __name__ == "__main__":
    unittest.main()
