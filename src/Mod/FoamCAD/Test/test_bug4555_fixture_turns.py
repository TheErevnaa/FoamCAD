# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4555 (R40 replay on merge 39): the hang watchdog fired in 5 of 6 m4pi runs during the check's own q20 fixture
build. The 1,000-occurrence build (links, recompute, joints, save, Lightweight, save) took 7.6-7.9 s on ERE-3 as one
GUI turn (probe k_fixgen: links+recompute 3.5-3.7 s, Lightweight 2.3 s, two saves 1 s).

- Lightweight read every property of every object in each occurrence's InList, so the assembly's whole Group list
  was built once per occurrence (about 1 M pair tests at 1,000 occurrences). Plain link lists are skipped now.
- The fixture build lets the event loop run every 100 occurrences and between its steps in the GUI, as a user's
  separate commands would; headless it does not."""
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Test"))
from foamcad.cad import assembly_scale  # noqa: E402


class _Obj:
    def __init__(self, name, types_by_prop=None, **props):
        self.Name = self.Label = name
        self._types = types_by_prop or {}
        self.PropertiesList = list(props)
        self.reads = []
        for key, value in props.items():
            object.__setattr__(self, "_v_" + key, value)

    def getTypeIdOfProperty(self, prop):  # noqa: N802 - FoamCAD API
        return self._types.get(prop, "App::PropertyString")

    def __getattr__(self, prop):
        if prop.startswith("_v_") or prop.startswith("__"):
            raise AttributeError(prop)
        self.reads.append(prop)
        return object.__getattribute__(self, "_v_" + prop)


class ElementUsersSkipsLinkLists(unittest.TestCase):
    def test_group_list_is_not_read_and_a_sub_reference_is_still_found(self):
        occurrence = types.SimpleNamespace(Name="Occ00001")
        group = [types.SimpleNamespace(Name="Occ%05d" % i) for i in range(1000)] + [occurrence]
        assembly = _Obj("Assembly", {"Group": "App::PropertyLinkList"}, Group=group, Label2="")
        dimension = _Obj("Dim", {"References3D": "App::PropertyLinkSubList"},
                         References3D=[(occurrence, ("Edge3",))])
        occurrence.InList = [assembly, dimension]
        self.assertEqual(assembly_scale._element_users(occurrence, ()), [dimension])
        self.assertNotIn("Group", assembly.reads)
        self.assertIn("References3D", dimension.reads)

    def test_hidden_and_child_link_lists_are_objects_only_but_xlink_lists_are_read(self):
        obj = _Obj("O", {"A": "App::PropertyLinkListHidden", "B": "App::PropertyLinkListChild",
                         "C": "App::PropertyXLinkList", "D": "App::PropertyLinkSub"})
        self.assertTrue(assembly_scale._objects_only(obj, "A"))
        self.assertTrue(assembly_scale._objects_only(obj, "B"))
        self.assertFalse(assembly_scale._objects_only(obj, "C"))
        self.assertFalse(assembly_scale._objects_only(obj, "D"))

    def test_an_object_without_property_types_is_read(self):
        self.assertFalse(assembly_scale._objects_only(types.SimpleNamespace(), "Group"))


class FixtureBuildYields(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "Test" / "q20_scale_fixture.py").read_text(encoding="utf-8")

    def test_link_loop_pumps_every_hundred(self):
        loop = self.text[self.text.index("for index in range(total):"):self.text.index("doc.recompute()")]
        self.assertIn("if (index + 1) % PUMP_EVERY == 0:", loop)
        self.assertIn("PUMP_EVERY = 100", self.text)

    def test_each_step_of_write_fixtures_starts_on_a_new_turn(self):
        body = self.text[self.text.index("def write_fixtures("):self.text.index("# ----", self.text.index("def write_fixtures("))]
        for step in ('doc.saveAs(str(exact))', 'run("CAD.ASSEMBLY.LIGHTWEIGHT"', 'doc.saveAs(str(light))'):
            before = body[:body.index(step)].rstrip().splitlines()
            self.assertTrue(any("pump()" in line for line in before[-3:]), step)

    def test_pump_does_nothing_headless(self):
        import q20_scale_fixture as q20

        stub = types.ModuleType("FoamApp")
        stub.GuiUp = 0
        saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = stub
        try:
            q20.pump()  # no QApplication touched, no error
        finally:
            if saved is None:
                sys.modules.pop("FoamApp", None)
            else:
                sys.modules["FoamApp"] = saved


if __name__ == "__main__":
    unittest.main()
