"""Insert picker lists placeable parts only and restores joint views (TD-L4-005/001)."""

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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SOLID = types.SimpleNamespace(isNull=lambda: False, Faces=[object()])
WIRE = types.SimpleNamespace(isNull=lambda: False, Faces=[])


class Obj:
    def __init__(self, doc, name, type_id, shape=SOLID):
        self.Name = name
        self.Label = name
        self.Document = doc
        self.TypeId = type_id
        self.InList = []
        self.Group = []
        self.Shape = shape
        self.ViewObject = types.SimpleNamespace(Visibility=True)

    def isDerivedFrom(self, kind):
        return kind == self.TypeId or (kind == "Part::Part2DObject"
                                       and self.TypeId == "Sketcher::SketchObject")


class Doc:
    Name = "Parts"

    def __init__(self):
        self.Objects = []

    def add(self, name, type_id="Part::Feature", shape=SOLID, consumers=(), group=None):
        obj = Obj(self, name, type_id, shape)
        for consumer in consumers:
            obj.InList.append(consumer)
        if group is not None:
            obj.InList.append(group)
            group.Group.append(obj)
        self.Objects.append(obj)
        return obj


class InsertPickerTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        fake_fc = types.ModuleType("FoamApp")
        fake_fc.listDocuments = lambda: {self.doc.Name: self.doc}
        fake_fc.GuiUp = False
        fake_fc.Console = types.SimpleNamespace(PrintWarning=lambda *_: None, PrintLog=lambda *_: None)
        fake_gui = types.ModuleType("FoamGui")
        fake_statusbar = types.ModuleType("Gui.statusbar")
        fake_statusbar.user_warning = fake_statusbar.user_error = lambda *_: None
        modules = patch_modules({"FoamApp": fake_fc, "FoamGui": fake_gui,
                                           "Gui.statusbar": fake_statusbar})
        modules.start()
        self.addCleanup(modules.stop)
        for name in ("Gui.assembly_ui", "Gui.assembly_guidance", "Gui.assembly_context"):
            sys.modules.pop(name, None)
        self.addCleanup(lambda: [sys.modules.pop(name, None) for name in
                                 ("Gui.assembly_ui", "Gui.assembly_guidance", "Gui.assembly_context")])
        self.ui = importlib.import_module("Gui.assembly_ui")

    def test_fuse_inputs_are_hidden_behind_their_result(self):
        # F36: House is a Fuse of Base and Roof; only the result is a part.
        fuse = self.doc.add("House", "Part::MultiFuse")
        base = self.doc.add("Base", consumers=[fuse])
        roof = self.doc.add("Roof", consumers=[fuse])
        listed = self.ui._source_objects(None)
        self.assertIn(fuse, listed)
        self.assertNotIn(base, listed)
        self.assertNotIn(roof, listed)

    def test_body_features_sketches_and_wires_are_not_parts(self):
        # F18: Body holds Pad and Sketch; Fillet consumes the Body.
        part = self.doc.add("Part", "App::Part")
        body = self.doc.add("Body", "PartDesign::Body", group=part)
        sketch = self.doc.add("Sketch", "Sketcher::SketchObject", shape=WIRE, consumers=[body])
        pad = self.doc.add("Pad", "PartDesign::Pad", consumers=[body])
        wire = self.doc.add("Path", "Part::Feature", shape=WIRE)
        listed = self.ui._source_objects(None)
        self.assertIn(body, listed)  # inside an App::Part is still a part
        for unwanted in (sketch, pad, wire):
            self.assertNotIn(unwanted, listed)
        fillet = self.doc.add("Fillet", "Part::Fillet")
        body.InList.append(fillet)
        listed = self.ui._source_objects(None)
        self.assertIn(fillet, listed)
        self.assertNotIn(body, listed)

    def test_attachment_and_assembly_placement_do_not_consume(self):
        anchor = self.doc.add("Anchor")
        attached = self.doc.add("Attached")
        attached.AttachmentSupport = [(anchor, ("Face1",))]
        anchor.InList.append(attached)
        assembly = self.doc.add("Assembly", "Assembly::AssemblyObject", shape=None)
        occurrence = self.doc.add("AnchorLink", "App::Link", shape=None, group=assembly)
        anchor.InList.append(occurrence)
        listed = self.ui._source_objects(None)
        self.assertIn(anchor, listed)
        self.assertIn(attached, listed)
        self.assertNotIn(occurrence, listed)

    def test_link_consumed_by_a_boolean_consumes_its_source(self):
        # F31: Merge consumes Body001Link, which links Body001.
        merge = self.doc.add("Merge", "PartDesign::Boolean")
        link = self.doc.add("Body001Link", "App::Link", shape=None, consumers=[merge])
        body = self.doc.add("Body001", "PartDesign::Body", consumers=[link])
        self.assertNotIn(body, self.ui._source_objects(None))

    def test_hidden_imports_stay_listed(self):
        imported = self.doc.add("Imported")
        imported.ViewObject.Visibility = False
        self.assertIn(imported, self.ui._source_objects(None))

    def test_restore_observer_repairs_every_document_object(self):
        joint = self.doc.add("Joint", "App::FeaturePython", shape=None)
        with patch.object(self.ui, "repair_joint_views", return_value=["Joint"]) as repair:
            self.assertEqual(self.ui._JointViewRepair.repair(self.doc), ["Joint"])
        self.assertIn(joint, repair.call_args[0][0])

    def test_direct_repair_skips_restoring_document(self):
        self.doc.Restoring = True
        with patch.object(self.ui, "repair_joint_views") as repair, \
                patch.object(self.ui, "apply_appearance") as appearance:
            self.assertEqual(self.ui._JointViewRepair.repair(self.doc), [])
            repair.assert_not_called()
            appearance.assert_not_called()

    def test_created_document_schedules_post_restore_repair(self):
        observer = self.ui._JointViewRepair()
        with patch.object(observer, "slotActivateDocument") as activate:
            observer.slotCreatedDocument(self.doc)
            activate.assert_called_once_with(self.doc)

    def test_activation_waits_for_restore_then_repairs(self):
        # Python document observers get no restore-finished slot, so repair
        # hooks activation and polls Restoring (TD-L4-001 in a GUI session).
        pending = []
        timer = types.SimpleNamespace(singleShot=lambda _ms, fn: pending.append(fn))
        self.doc.Restoring = True
        observer = self.ui._JointViewRepair()
        with patch.object(self.ui, "qt", return_value=(types.SimpleNamespace(QTimer=timer), None)), \
                patch.object(self.ui._JointViewRepair, "repair") as repair:
            observer.slotActivateDocument(self.doc)
            pending.pop(0)()
            repair.assert_not_called()
            self.doc.Restoring = False
            pending.pop(0)()
            repair.assert_called_once_with(self.doc)


if __name__ == "__main__":
    unittest.main()
