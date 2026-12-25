# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 closing rows: Repair policy words (D-B048-14), BIM pick boxes drawn by label (D-B087-4)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import bim_panel, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Obj:
    def __init__(self, name, label):
        self.Name, self.Label = name, label


class _Doc:
    def __init__(self, *objs):
        self.objs = {o.Name: o for o in objs}

    def getObject(self, name):  # noqa: N802 - FreeCAD API
        return self.objs.get(name)

    def getObjectsByLabel(self, label):  # noqa: N802 - FreeCAD API
        return [o for o in self.objs.values() if o.Label == label]


class _Box:
    def __init__(self):
        self._text = ""

    def setText(self, text):  # noqa: N802 - Qt API
        self._text = text

    def text(self):
        return self._text


class RepairPolicyWordsTests(unittest.TestCase):
    def test_every_policy_value_is_drawn_in_words(self):
        from foamcad.prep.policy import RepairPolicy

        for policy in RepairPolicy:
            self.assertNotEqual(options_host.choice_label(policy.value), policy.value)
        self.assertEqual(options_host.choice_label("declared_tolerance"), "Up to Maximum deviation")

    def test_the_directions_of_a_pulled_edge_are_german(self):
        """PLAN-037: made while Pull runs, one of them with the number of a face."""
        from Gui import i18n
        from test_i18n import _qt_app

        _qt_app()
        self.assertEqual(options_host.choice_label("Face6 normal"), "Face6 normal")
        self.addCleanup(i18n.set_language, "")
        self.assertTrue(i18n.set_language("de"))
        self.assertEqual([options_host.choice_label(c) for c in ("Face6 normal", "Between the faces", "Along the face")],
                         ["Normale von Face6", "Zwischen den Flächen", "Entlang der Fläche"])


class PickLabelTests(unittest.TestCase):
    def setUp(self):
        self.doc = _Doc(_Obj("Wall001", "Wall South"), _Obj("Room_volume", "Room volume"), _Obj("Face6", "x"))
        self.field = options_host.OptionField("boundaries", "Bounded by", "pick", (), show_labels=True)

    def test_box_shows_labels_and_reads_names(self):
        box = _Box()
        options_host.set_pick_box(self.field, box, ("Wall001", "Room_volume.Face6"), self.doc)
        self.assertEqual(box.text(), "Wall South, Room volume.Face6")
        self.assertEqual(options_host.pick_box_refs(self.field, box), ("Wall001", "Room_volume.Face6"))

    def test_typed_labels_become_names(self):
        self.assertEqual(options_host.pick_named("Room volume.Face6", self.doc), "Room_volume.Face6")
        self.assertEqual(options_host.pick_named("Wall001", self.doc), "Wall001")
        self.assertEqual(options_host.pick_named("Nothing", self.doc), "Nothing")

    def test_other_fields_keep_the_names(self):
        box = _Box()
        plain = options_host.OptionField("target", "Target", "pick", "")
        options_host.set_pick_box(plain, box, ("Wall001",), self.doc)
        self.assertEqual(box.text(), "Wall001")
        self.assertEqual(options_host.pick_box_refs(plain, box), ("Wall001",))

    def test_space_tool_pick_fields_are_pick_kind(self):
        kinds = {f["name"]: f["kind"] for f in bim_panel.TOOLS["Space"]["fields"]}
        self.assertEqual((kinds["boundaries"], kinds["base"]), ("pick", "pick"))


class BomPartNumberName(unittest.TestCase):
    """p24_w2e: a part used once whose row has a part number keeps its own name (occurrence_names' docstring)."""

    def test_a_numbered_part_keeps_its_name(self):
        from foamcad.cad.assembly_export import occurrence_names
        rows = [{"source_document": "D", "source_object": "A", "source_label": "PartA", "occurrence": "LA",
                 "quantity": 1, "part_number": "P-001"},
                {"source_document": "D", "source_object": "B", "source_label": "PartB", "occurrence": "LB",
                 "quantity": 1, "part_number": ""}]
        self.assertEqual([r["source_label"] for r in occurrence_names(rows, "source_label")],
                         ["PartA", "PartB (LB)"])


if __name__ == "__main__":
    unittest.main()
