# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-22 import structure: product names and STEP layers, from file text."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.prep import handlers  # noqa: E402
from foamcad.prep.handlers import _product_name, _step_layers  # noqa: E402

_LAYERED = """ISO-10303-21;
HEADER;
ENDSEC;
DATA;
#1=PRODUCT('Pin','Pin','',(#9));
#2=PRODUCT_DEFINITION_FORMATION('','',#1);
#3=PRODUCT_DEFINITION('design','',#2,#8);
#4=PRODUCT_DEFINITION_SHAPE('','',#3);
#5=SHAPE_DEFINITION_REPRESENTATION(#4,#6);
#6=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#7),#10);
#7=MANIFOLD_SOLID_BREP('',#11);
#12=STYLED_ITEM('color',(#13),#7);
#14=PRESENTATION_LAYER_ASSIGNMENT('Pins','',(#12));
#15=PRESENTATION_LAYER_ASSIGNMENT('Empty','',(#99));
ENDSEC;
END-ISO-10303-21;
"""


class ProductNames(unittest.TestCase):
    def test_placeholders_become_the_file_name(self):
        for label in ("", "  ", "Open CASCADE STEP translator 7.8 1", "COMPOUND", "Solid"):
            self.assertEqual(_product_name(label, "pump"), "pump", label)

    def test_real_names_are_kept(self):
        self.assertEqual(_product_name("Impeller", "pump"), "Impeller")
        self.assertEqual(_product_name("Solid bracket", "pump"), "Solid bracket")


class StepLayers(unittest.TestCase):
    def _write(self, text):
        folder = tempfile.mkdtemp()
        path = Path(folder) / "part.step"
        path.write_text(text, encoding="latin-1")
        return path

    def test_a_layer_names_the_products_on_it(self):
        layers = _step_layers(self._write(_LAYERED))
        self.assertEqual(layers["Pins"], ["Pin"])
        self.assertEqual(layers["Empty"], [])

    def test_no_layers_or_no_file_is_empty(self):
        self.assertEqual(_step_layers(self._write("ISO-10303-21;\nDATA;\nENDSEC;\n")), {})
        self.assertEqual(_step_layers(Path(tempfile.mkdtemp()) / "missing.step"), {})


def iges_text(entities):
    """A minimal IGES file: *entities* is ``[(type, form, label, params)]``."""
    d_lines, p_lines = [], []
    for i, (kind, form, label, params) in enumerate(entities):
        de = 2 * i + 1
        first = len(p_lines) + 1
        chunks = [params[j:j + 64] for j in range(0, len(params), 64)]
        p_lines += [c.ljust(64) + str(de).rjust(8) + "P" + str(len(p_lines) + k + 1).rjust(7, "0")
                    for k, c in enumerate(chunks)]
        d_lines.append("%8s%8d" % (kind, first) + "       0" * 6 + "00000000D" + str(de).rjust(7, "0"))
        d_lines.append("%8s       0       0%8d%8d" % (kind, len(chunks), form) + " " * 16
                       + label.rjust(8) + "       0D" + str(de + 1).rjust(7, "0"))
    start = ["IGES test".ljust(72) + "S0000001", "1H,,1H;;".ljust(72) + "G0000001"]
    return "\n".join(start + d_lines + p_lines) + "\n"


class _Shape:
    """Just enough of a Part shape for the IGES tree matcher."""

    def __init__(self, kind, children=(), tag=""):
        self.ShapeType, self.children, self.tag = kind, list(children), tag

    def childShapes(self, _a, _b):
        return self.children


def _faces(n, tag=""):
    return _Shape("Compound", [_Shape("Face") for _ in range(n)], tag)


class IgesGroups(unittest.TestCase):
    """ISSUE-22 item 3: IGES group names come from the file, matched by content."""

    def test_names_come_from_name_properties_subfigures_and_labels(self):
        text = iges_text([
            ("402", 1, "TOP", "402,2,3,7,0,1,5;"),
            ("402", 1, "=>[0:1:1", "402,0;"),
            ("406", 15, "", "406,1,10HWing, left;"),
            ("308", 0, "SUBFIG", "308,0,3HHub,0;"),
        ])
        names, members = handlers._iges_groups(text)
        # The name property wins over the label; a placeholder label is no name.
        self.assertEqual(names, {1: "Wing, left", 3: "", 7: "Hub"})
        self.assertEqual(members, {1: [3, 7], 3: [], 7: []})
        names, _ = handlers._iges_groups(text.replace("402,2,3,7,0,1,5;", "402,2,3,7,0,0,5;"))
        self.assertEqual(names[1], "TOP")

    def _tree(self, text, shape):
        folder = tempfile.mkdtemp()
        path = Path(folder) / "part.igs"
        path.write_text(text, encoding="latin-1")
        def names(item):
            return (item[0], [names(c) for c in item[2]])
        return names(handlers._read_iges_tree(path, shape, "part"))

    def test_an_empty_group_does_not_shift_the_names(self):
        # Frame{Empty, Wing{Rib, Spar}, Hub}: OCCT drops the empty group, so the
        # read has two compounds under Frame for three groups in the file.
        text = iges_text([
            ("402", 1, "FRAME", "402,3,3,5,7;"),
            ("402", 1, "EMPTY", "402,0;"),
            ("402", 1, "WING", "402,2,9,11;"),
            ("402", 1, "HUB", "402,6,13,13,13,13,13,13;"),
            ("402", 1, "RIB", "402,6,13,13,13,13,13,13;"),
            ("402", 1, "SPAR", "402,6,13,13,13,13,13,13;"),
            ("144", 0, "", "144,1,1,0,1;"),
        ])
        shape = _Shape("Compound", [_Shape("Compound", [_faces(6), _faces(6)]), _faces(6)])
        self.assertEqual(self._tree(text, shape),
                         ("FRAME", [("WING", [("RIB", []), ("SPAR", [])]), ("HUB", [])]))

    def test_groups_read_in_another_order_keep_their_names(self):
        text = iges_text([
            ("402", 1, "TOP", "402,2,3,5;"),
            ("402", 1, "SMALL", "402,1,7;"),
            ("402", 1, "BIG", "402,4,7,7,7,7;"),
            ("144", 0, "", "144,1,1,0,1;"),
        ])
        shape = _Shape("Compound", [_faces(4), _faces(1)])
        self.assertEqual(self._tree(text, shape), ("TOP", [("BIG", []), ("SMALL", [])]))


if __name__ == "__main__":
    unittest.main()
