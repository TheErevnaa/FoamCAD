# SPDX-License-Identifier: LGPL-2.1-or-later
"""Region display overlays are reversible presentation only (Gui/region_display.py).

FoamCAD, FoamGui and the Facade session are stubbed; the view objects are
plain namespaces, so every assertion is about the ViewObject properties the
controller wrote and then restored.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

import Gui  # noqa: E402,F401 - package imported once, outside the patched modules

GREY = (0.8, 0.8, 0.8)
RED = (1.0, 0.0, 0.0)
ORANGE = (1.0, 0.25, 0.0)


class _Shape:
    def __init__(self, faces):
        self.Faces = [object()] * faces

    def isNull(self):
        return False


class _Object:
    def __init__(self, name, faces):
        self.Name = name
        self.Shape = _Shape(faces)
        self.ViewObject = types.SimpleNamespace(
            Visibility=True, Transparency=0, ShapeColor=GREY, DiffuseColor=[]
        )


class _Document:
    Name = "Doc"

    def __init__(self, *objects):
        self.Objects = list(objects)

    def getObject(self, name):
        return next((obj for obj in self.Objects if obj.Name == name), None)


class _Facade:
    def __init__(self):
        self.rows = []
        self.unassigned = []
        self.fail = None

    def named_regions(self):
        if self.fail:
            raise RuntimeError(self.fail)
        return self.rows

    def unassigned_faces(self):
        return self.unassigned


def _baseline(obj):
    view = obj.ViewObject
    return (view.Visibility, view.Transparency, tuple(view.ShapeColor), list(view.DiffuseColor))


class TestReferenceHelpers(unittest.TestCase):
    def setUp(self):
        patch_modules({"FoamApp": types.ModuleType("FoamApp"),
                                 "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        sys.modules.pop("Gui.region_display", None)
        self.rd = importlib.import_module("Gui.region_display")

    def test_parse_reference_accepts_every_documented_shape(self):
        ref = self.rd.EntityReference
        self.assertEqual(self.rd.parse_reference("Doc#Body.Face3"), ref("Body", "Face3", "Doc"))
        self.assertEqual(self.rd.parse_reference("Body.Face3").face_index, 3)
        self.assertEqual(self.rd.parse_reference("Body"), ref("Body"))
        self.assertEqual(
            self.rd.parse_reference({"object": "Body", "subelement_name": "Edge2"}),
            ref("Body", "Edge2"),
        )
        entity = types.SimpleNamespace(object_name="Body", subelement="Face1", document_name="D")
        self.assertEqual(self.rd.parse_reference(entity), ref("Body", "Face1", "D"))

    def test_dotted_label_is_not_mistaken_for_a_subelement(self):
        self.assertEqual(self.rd.parse_reference("Wing.v2"), self.rd.EntityReference("Wing.v2"))

    def test_empty_references_are_rejected(self):
        for value in (None, "", "   ", {"object": ""}, ".Face1"):
            self.assertIsNone(self.rd.parse_reference(value), value)

    def test_reference_string_round_trips(self):
        self.assertEqual(str(self.rd.parse_reference("Doc#Body.Face3")), "Doc#Body.Face3")

    def test_normalise_color_accepts_unit_and_byte_ranges(self):
        self.assertEqual(self.rd.normalise_color((1, 0.5, 0, 0)), (1.0, 0.5, 0.0))
        self.assertEqual(self.rd.normalise_color((255, 0, 51)), (1.0, 0.0, 0.2))
        qcolor = types.SimpleNamespace(getRgbF=lambda: (0.1, 0.2, 0.3, 1.0))
        self.assertEqual(self.rd.normalise_color(qcolor), (0.1, 0.2, 0.3))

    def test_normalise_color_rejects_invalid_evidence(self):
        for value in (None, (1, 2), ("a", 0, 0), (float("nan"), 0, 0), (-1, 0, 0), (300, 0, 0), 5):
            self.assertIsNone(self.rd.normalise_color(value), value)

    def test_row_references_drops_malformed_members(self):
        row = {"members": ["Body.Face1", "", None, {"object_name": "Tool"}]}
        self.assertEqual(
            [str(ref) for ref in self.rd.row_references(row)], ["Body.Face1", "Tool"]
        )
        self.assertEqual(len(self.rd.row_references({"members": "Body"})), 1)
        self.assertEqual(self.rd.row_references({}), ())

    def test_action_names_are_normalised_and_unknown_ones_refused(self):
        self.assertEqual(self.rd._normalise_action("UI:Color_By_Region"), "color-by-region")
        with self.assertRaisesRegex(ValueError, "unknown region-display action"):
            self.rd._normalise_action("paint-everything")

    def test_interface_rows_include_the_sides_an_interface_names(self):
        rows = (
            {"sem_id": "i1", "kind": "interface", "side_a": "s1", "side_b": "s2"},
            {"sem_id": "s1", "kind": "surface"},
            {"sem_id": "s2", "kind": "surface"},
            {"sem_id": "p", "kind": "surface", "intent": "publish_as_interface"},
            {"sem_id": "x", "kind": "surface"},
        )
        self.assertEqual(
            [row["sem_id"] for row in self.rd._interface_rows(rows)], ["i1", "s1", "s2", "p"]
        )

    def test_domain_rows_are_published_volume_regions_only(self):
        rows = (
            {"sem_id": "v1", "kind": "volume_region", "published": True},
            {"sem_id": "v2", "kind": "VOLREG", "published": True},
            {"sem_id": "v3", "kind": "volume_region", "published": False},
            {"sem_id": "s", "kind": "surface", "published": True},
        )
        self.assertEqual([row["sem_id"] for row in self.rd._domain_rows(rows)], ["v1", "v2"])


class TestRegionDisplayController(unittest.TestCase):
    def setUp(self):
        self.body = _Object("Body", 3)
        self.tool = _Object("Tool", 2)
        self.document = _Document(self.body, self.tool)
        self.facade = _Facade()
        self.messages = []
        foamcad = types.ModuleType("FoamApp")
        foamcad.ActiveDocument = self.document
        foamcad_gui = types.ModuleType("FoamGui")
        foamcad_gui.activeDocument = lambda: None
        commands = types.ModuleType("Gui.commands")
        commands.session = lambda _document: self.facade
        statusbar = types.ModuleType("Gui.statusbar")
        statusbar.user_message = lambda line: self.messages.append(("info", line))
        statusbar.user_warning = lambda line: self.messages.append(("warn", line))
        patch_modules({
            "FoamApp": foamcad, "FoamGui": foamcad_gui,
            "Gui.commands": commands, "Gui.statusbar": statusbar,
        }).start()
        self.addCleanup(patch.stopall)
        sys.modules.pop("Gui.region_display", None)
        self.rd = importlib.import_module("Gui.region_display")
        self.controller = self.rd.RegionDisplayController()
        self.baseline = {obj.Name: _baseline(obj) for obj in self.document.Objects}

    def assertBaseline(self):
        for obj in self.document.Objects:
            self.assertEqual(_baseline(obj), self.baseline[obj.Name], obj.Name)

    def test_overlays_stack_and_disabling_one_keeps_the_other(self):
        self.facade.rows = [{"sem_id": "r", "color": RED, "members": ["Body.Face2"]}]
        self.facade.unassigned = ["Tool.Face1"]

        result = self.controller.toggle(self.rd.COLOR_BY_REGION)
        self.assertTrue(result.applied and result.active)
        self.assertEqual(self.body.ViewObject.DiffuseColor, [GREY, RED, GREY])

        self.controller.toggle(self.rd.SHOW_UNASSIGNED)
        self.assertEqual(self.body.ViewObject.DiffuseColor, [GREY, RED, GREY])
        self.assertEqual(self.tool.ViewObject.DiffuseColor, [ORANGE, GREY])

        off = self.controller.toggle(self.rd.COLOR_BY_REGION)
        self.assertFalse(off.active)
        self.assertEqual(_baseline(self.body), self.baseline["Body"])
        self.assertEqual(self.tool.ViewObject.DiffuseColor, [ORANGE, GREY])
        self.assertEqual(self.controller.active_modes, (self.rd.SHOW_UNASSIGNED,))

        self.controller.restore()
        self.assertBaseline()
        self.assertEqual(self.controller.state()["active"], [])

    def test_isolate_hides_everything_outside_the_published_domain(self):
        self.facade.rows = [{"sem_id": "v", "kind": "volume_region", "published": True,
                             "members": ["Body"]}]
        self.controller.set_enabled(self.rd.ISOLATE_DOMAIN, True)
        self.assertTrue(self.body.ViewObject.Visibility)
        self.assertFalse(self.tool.ViewObject.Visibility)
        self.controller.set_enabled(self.rd.ISOLATE_DOMAIN, False)
        self.assertBaseline()

    def test_xray_ghosts_everything_but_the_interface(self):
        self.facade.rows = [{"sem_id": "i", "kind": "interface", "members": ["Tool.Face1"]}]
        self.controller.toggle(self.rd.INTERFACE_XRAY)
        self.assertEqual(self.body.ViewObject.Transparency, 80)
        self.assertEqual(self.tool.ViewObject.Transparency, 0)
        self.controller.toggle(self.rd.INTERFACE_XRAY)
        self.assertBaseline()

    def test_unavailable_overlay_is_refused_with_a_reason_and_changes_nothing(self):
        result = self.controller.toggle(self.rd.ISOLATE_DOMAIN)
        self.assertFalse(result.applied)
        self.assertIn("No published volume-region membership", result.message)
        self.assertEqual(self.messages[-1][0], "warn")
        self.assertBaseline()

    def test_repeated_enable_is_idempotent(self):
        self.facade.rows = [{"sem_id": "r", "color": RED, "members": ["Body.Face1"]}]
        self.controller.set_enabled(self.rd.COLOR_BY_REGION, True)
        again = self.controller.set_enabled(self.rd.COLOR_BY_REGION, True)
        self.assertTrue(again.applied)
        self.assertIn("already on", again.message)

    def test_unresolved_members_are_reported_not_applied(self):
        self.facade.rows = [{"sem_id": "r", "color": RED,
                             "members": ["Body.Face1", "Ghost.Face1", "Body.Face9"]}]
        result = self.controller.toggle(self.rd.COLOR_BY_REGION)
        self.assertTrue(result.applied)
        self.assertEqual(result.missing_references, ("Body.Face9", "Ghost.Face1"))
        self.assertEqual(self.body.ViewObject.DiffuseColor, [RED, GREY, GREY])

    def test_read_model_failure_is_a_refusal(self):
        self.facade.fail = "session closed"
        result = self.controller.toggle(self.rd.COLOR_BY_REGION)
        self.assertFalse(result.applied)
        self.assertIn("session closed", result.message)
        self.assertBaseline()

    def test_no_active_document_is_a_refusal(self):
        sys.modules["FoamApp"].ActiveDocument = None
        result = self.controller.toggle(self.rd.COLOR_BY_REGION)
        self.assertFalse(result.applied)
        self.assertEqual(result.message, "No active document")


if __name__ == "__main__":
    unittest.main()
