# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-7 (B7): the pure side of CFD.SYMMETRY_CUT / CFD.PERIODIC_SECTOR / CFD.MIDSURFACE.

Runs without FoamCAD: the declared parameters, matrix rows, ribbon routes, the panel's
value translations and the angle helper. The geometry (volumes, areas, identity,
periodic transform) is `Test/cfd_cuts_check.py`; the panels are `Test/cfd_cuts_gui_check.py`.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.cfd import cuts  # noqa: E402
    from foamcad.cfd.handlers import HANDLERS  # noqa: E402
    from foamcad.facade import Quantity  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from foamcad.facade.params import DECLARED  # noqa: E402
    from Gui import commands_cfd_cuts as gui  # noqa: E402
    from Gui.ribbon_spec import iter_buttons  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

OPS = ("CFD.SYMMETRY_CUT", "CFD.PERIODIC_SECTOR", "CFD.MIDSURFACE")


class RegistrationTests(unittest.TestCase):
    def test_handlers_registered_with_the_cfd_family(self):
        for op in OPS:
            self.assertIs(HANDLERS[op], cuts.HANDLERS[op])

    def test_matrix_rows_valid_and_certified_by_the_check(self):
        registry = CapabilityRegistry.from_csv()
        for op in OPS:
            self.assertNotIn(op, registry.rejected, registry.rejected.get(op))
            self.assertIn(op, registry)
            self.assertEqual(registry.get(op).certification_corpus, "Test/cfd_cuts_check.py")

    def test_every_key_is_declared_and_typed(self):
        for op in OPS:
            self.assertEqual(set(DECLARED[op]), set(SPEC[op]))
            self.assertTrue(SPEC[op]["object"].required)
        self.assertEqual(set(SPEC["CFD.SYMMETRY_CUT"]),
                         {"object", "plane", "offset", "keep", "name", "region_name", "verify_symmetry",
                          "normal"})
        self.assertEqual(set(SPEC["CFD.PERIODIC_SECTOR"]),
                         {"object", "axis", "base", "angle", "start", "name", "region_name",
                          "verify_periodicity"})
        self.assertTrue(SPEC["CFD.PERIODIC_SECTOR"]["angle"].required)

    def test_enums_read_the_handler_tables(self):
        self.assertEqual(gui.PLANES, cuts.SYMMETRY_PLANES)
        self.assertEqual(gui.KEEP, cuts.KEEP_SIDES)
        self.assertEqual(gui.AXES, cuts.PERIODIC_AXES)
        self.assertEqual(set(cuts.SYMMETRY_PLANES), set(cuts._PLANE_NORMAL) | {"Custom"})  # BUG-970

    def test_ribbon_routes(self):
        routed = {b.facade: b.action for _, _, b in iter_buttons() if b.facade in OPS}
        self.assertEqual(routed, {"CFD.SYMMETRY_CUT": "FoamCAD_SymmetryCut",
                                  "CFD.PERIODIC_SECTOR": "FoamCAD_PeriodicSector",
                                  "CFD.MIDSURFACE": "FoamCAD_Midsurface"})
        self.assertEqual(set(gui.COMMANDS), set(routed.values()))
        for name, cls in gui.COMMANDS.items():
            self.assertIn(cls.operation_id, OPS)


class PanelValueTests(unittest.TestCase):
    def test_symmetry_values_reach_every_key(self):
        values = {"plane": "XZ", "offset": Quantity(20, "mm"), "keep": "negative",
                  "verify_symmetry": False, "name": "Half", "region_name": "Sym"}
        params = gui.symmetry_params(values, "Fluid")
        # "normal" travels only with plane Custom (BUG-970, test_custom_plane_sends_the_normal)
        self.assertEqual(set(params) | {"normal"}, set(DECLARED["CFD.SYMMETRY_CUT"]))
        self.assertEqual(params["keep"], "negative")
        self.assertIs(params["verify_symmetry"], False)

    def test_custom_plane_sends_the_normal(self):
        """BUG-970: plane Custom carries the panel's normal; the axis planes do not."""
        values = {"plane": "Custom", "offset": Quantity(3, "mm"), "keep": "positive",
                  "verify_symmetry": True, "name": "", "region_name": "",
                  "normal_x": 1.0, "normal_y": 1.0, "normal_z": 0.0}
        params = gui.symmetry_params(values, "F")
        self.assertEqual(params["normal"], [1.0, 1.0, 0.0])
        self.assertTrue(set(params) <= set(DECLARED["CFD.SYMMETRY_CUT"]))
        values["plane"] = "XZ"
        self.assertNotIn("normal", gui.symmetry_params(values, "F"))

    def test_blank_names_keep_the_defaults(self):
        values = {"plane": "XY", "offset": Quantity(0, "mm"), "keep": "positive",
                  "verify_symmetry": True, "name": "", "region_name": ""}
        self.assertEqual(set(gui.symmetry_params(values, "F")), {"object", "plane", "offset", "keep",
                                                                  "verify_symmetry"})

    def test_periodic_values_reach_every_key(self):
        values = {"axis": "Z", "angle": Quantity(120, "deg"), "start": Quantity(0, "deg"),
                  "base_x": Quantity(0, "mm"), "base_y": Quantity(0, "mm"), "base_z": Quantity(5, "mm"),
                  "verify_periodicity": True, "name": "S", "region_name": "P"}
        params = gui.periodic_params(values, "Fluid")
        self.assertEqual(set(params), set(DECLARED["CFD.PERIODIC_SECTOR"]))
        self.assertEqual(params["base"][2].value, 5)

    def test_midsurface_zero_limit_is_automatic(self):
        self.assertNotIn("max_thickness", gui.midsurface_params(
            {"max_thickness": Quantity(0, "mm"), "name": "", "region_name": ""}, "P"))
        self.assertIn("max_thickness", gui.midsurface_params(
            {"max_thickness": Quantity(3, "mm"), "name": "", "region_name": ""}, "P"))


class MidsurfaceSummaryTests(unittest.TestCase):
    def test_says_the_patches_are_inside_the_solid(self):
        """M7 D-B031-9: the new surface lay inside the plate and could not be seen until the plate was hidden."""
        text = cuts._midsurface_summary("Plate", 1, 4, 1200.0)
        self.assertIn("The patches lie inside Plate: hide it to see them.", text)
        self.assertTrue(text.startswith("1 mid-plane patch(es) from Plate; 4 face(s) not covered"))


class HelperBodyNoteTests(unittest.TestCase):
    def test_names_the_hidden_cutting_body(self):
        """M7 D-B031-4: Domain_Sector / Domain_XZPlane were left hidden in the document with no word about them."""
        text = cuts._helper_note("Domain_Sector", "PeriodicSector")
        self.assertIn("hidden helper body Domain_Sector", text)
        self.assertIn("deleting it breaks PeriodicSector", text)
        self.assertEqual((Path(cuts.__file__).read_text(encoding="utf-8")).count("_helper_note(tool.Name, result.Name)"), 3)


class AngleTests(unittest.TestCase):
    def test_wrap_folds_into_half_open_interval(self):
        self.assertAlmostEqual(cuts._wrap(190.0), -170.0)
        self.assertAlmostEqual(cuts._wrap(-190.0), 170.0)
        self.assertAlmostEqual(cuts._wrap(180.0), 180.0)
        self.assertAlmostEqual(cuts._wrap(-180.0), 180.0)
        self.assertAlmostEqual(cuts._wrap(720.0 + 30.0), 30.0)


if __name__ == "__main__":
    unittest.main()
