# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-802 (plain CPython): the reader picks FoamCAD's constraint XDATA out of a DXF and tags the primitives."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.cad import dxf_parse  # noqa: E402


def tags(*pairs):
    return "\n".join("%3d\n%s" % p for p in pairs) + "\n"


class XdataTest(unittest.TestCase):
    def test_tags_and_record_are_read(self):
        record = json.dumps({"v": 1, "f": 1.0, "c": [["Horizontal", 0, 0, -2000, 0, -2000, 0, 0.0, 1, ""]]},
                            separators=(",", ":"))
        half = len(record) // 2
        text = tags(
            (0, "SECTION"), (2, "HEADER"), (9, "$INSUNITS"), (70, 4), (0, "ENDSEC"),
            (0, "SECTION"), (2, "ENTITIES"),
            (0, "LINE"), (8, "SKETCH"), (10, 0), (20, 0), (30, 0), (11, 10), (21, 0), (31, 0),
            (1001, "FOAMCAD"), (1000, "FCG:3:0"), (1000, "FCC0:" + record[:half]), (1000, "FCC1:" + record[half:]),
            (0, "ARC"), (8, "SKETCH"), (10, 0), (20, 0), (30, 0), (40, 5), (50, 0), (51, 90),
            (1001, "FOAMCAD"), (1000, "FCG:4:1"),
            (0, "LINE"), (8, "SKETCH"), (10, 0), (20, 0), (30, 0), (11, 1), (21, 1), (31, 0),
            (1001, "OTHERAPP"), (1000, "FCG:9:0"),
            (0, "ENDSEC"), (0, "EOF"))
        drawing = dxf_parse.parse_dxf(text)
        self.assertEqual([p.tag for p in drawing.prims], [(3, False), (4, True), None])
        self.assertEqual(drawing.sketch_constraints["c"][0][0], "Horizontal")

    def test_no_record_means_none(self):
        text = tags((0, "SECTION"), (2, "ENTITIES"), (0, "LINE"), (8, "0"), (10, 0), (20, 0), (30, 0),
                    (11, 1), (21, 0), (31, 0), (0, "ENDSEC"), (0, "EOF"))
        self.assertIsNone(dxf_parse.parse_dxf(text).sketch_constraints)


if __name__ == "__main__":
    unittest.main()
