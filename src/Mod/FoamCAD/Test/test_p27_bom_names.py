"""BUG-3696: the parts of different part files are different BOM rows although each file calls its body 'Body', and a
name several parts share is told apart by the occurrence. A balloon finds the right one of them."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from foamcad.cad import assembly_tools as T  # noqa: E402
from foamcad.drawing import bom as B  # noqa: E402


def node(name, document, obj, label):
    return {"path": "A/" + name, "label": name, "leaf_part": True, "metadata": {},
            "source": {"document": document, "object": obj, "label": label}}


NODES = [node("BodyLink", "M7", "Body", "Body"), node("Housing", "M5", "Body", "Body"),
         node("Shaft", "M6", "Body", "Body"), node("Hinge", "M1", "Cut", "Cut"), node("Hinge2", "M1", "Cut", "Cut")]


class BomNames(unittest.TestCase):
    def test_the_drawing_table_keeps_the_parts_apart(self):
        rows = B.bom_rows({"nodes": NODES})
        self.assertEqual([(r["part"], r["quantity"]) for r in rows],
                         [("Body (Housing)", 1), ("Body (Shaft)", 1), ("Body (BodyLink)", 1), ("Cut", 2)])
        self.assertEqual(len({r["source_object"] for r in rows}), 4)
        self.assertEqual(rows[-1]["source_object"], "Cut")  # an unambiguous part keeps its plain name

    def test_a_balloon_finds_its_part(self):
        rows = B.bom_rows({"nodes": NODES})
        housing, shaft = (NS(Name="Body", Document=NS(Name=d)) for d in ("M5", "M6"))
        self.assertTrue(B.is_part(housing, rows[0]["source_object"]))
        self.assertFalse(B.is_part(shaft, rows[0]["source_object"]))
        self.assertTrue(B.is_part(NS(Name="Cut", Document=NS(Name="M1")), "Cut"))
        self.assertEqual(B.balloon_state(rows, rows[1]["source_object"])["item"], 2)

    def test_the_bill_of_materials_dialog_rows(self):
        for mode in ("flat", "indented"):
            names = {r["source_label"] for r in T.bom_rows(NODES, mode)}
            self.assertEqual(names, {"Body (BodyLink)", "Body (Housing)", "Body (Shaft)", "Cut"})


if __name__ == "__main__":
    unittest.main()
