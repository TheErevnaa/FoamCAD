# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1074: folders for the features inside a PartDesign Body (CAD.BODY.FEATURE_FOLDER).

Plain CPython with fake objects: the folder lives in a string property on the feature, so no document is needed.
The Feature Browser rendering and the real Body are covered by Test/feature_folders_native_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import browser, feature_folders as FF  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import param_spec, params  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Obj:
    def __init__(self, name, type_id="PartDesign::Pad"):
        self.Name = self.Label = name
        self.TypeId = type_id
        self.PropertiesList = []
        self.InList = []
        self.Group = []

    def addProperty(self, kind, name, group="", doc=""):
        self.PropertiesList.append(name)
        object.__setattr__(self, name, "")

    def setEditorMode(self, name, mode):
        self.mode = mode


def body_with(*names):
    body = Obj("Body", "PartDesign::Body")
    for n in names:
        feature = Obj(n)
        feature.InList = [body]
        body.Group.append(feature)
    return body


class Paths(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(FF.normalize(" Mounting / Holes/ "), "Mounting/Holes")
        self.assertEqual(FF.normalize("/"), "")
        self.assertEqual(FF.normalize(None), "")

    def test_depth_and_bad_characters_are_refused(self):
        with self.assertRaises(ValueError):
            FF.normalize("a/b/c/d/e")
        with self.assertRaises(ValueError):
            FF.normalize("a\\b")

    def test_ancestors_and_tree(self):
        self.assertEqual(FF.ancestors("A/B/C"), ["A", "A/B", "A/B/C"])
        self.assertEqual(FF.tree([("Pad", "A/B"), ("Hole", ""), ("Fillet", "A")]),
                         {"A": ["Fillet"], "A/B": ["Pad"]})


class Handler(unittest.TestCase):
    def setUp(self):
        self.body = body_with("Pad", "Pocket", "Fillet")
        self.objects = {"Body": self.body, **{f.Name: f for f in self.body.Group}}
        self._saved = (FF._object, FF._record)
        FF._object = lambda ctx, name: self.objects[name]
        FF._record = lambda ctx, obj, created=True: ctx.modified.append(obj.Name)

    def tearDown(self):
        FF._object, FF._record = self._saved

    def run_op(self, **p):
        command = Command("CAD.BODY.FEATURE_FOLDER", Actor.USER, Source.API, SemanticId.new(IdKind.REVISION),
                          "ff", p)
        ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                             regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=None)
        FF.assign_feature_folder(ctx)
        return ctx

    def test_features_are_filed_and_the_chain_is_untouched(self):
        chain = list(self.body.Group)
        ctx = self.run_op(features=["Pad", "Pocket"], folder="Mounting/Holes", body="Body")
        self.assertEqual([FF.folder_of(f) for f in self.body.Group], ["Mounting/Holes", "Mounting/Holes", ""])
        self.assertEqual(self.body.Group, chain)
        self.assertEqual(ctx.artifacts[-1].payload["folder"], "Mounting/Holes")

    def test_empty_folder_takes_a_feature_out(self):
        self.run_op(features=["Pad"], folder="A")
        ctx = self.run_op(features=["Pad"], folder="/")
        self.assertEqual(FF.folder_of(self.objects["Pad"]), "")
        self.assertTrue(ctx.artifacts[-1].payload["cleared"])

    def test_a_non_feature_is_refused(self):
        self.objects["Loose"] = Obj("Loose", "Part::Box")
        with self.assertRaisesRegex(GeometryError, "not a feature of a PartDesign Body"):
            self.run_op(features=["Loose"], folder="A")

    def test_a_feature_of_another_body_is_refused(self):
        other = body_with("Pad2")
        other.Name = "Other"
        self.objects.update({"Other": other, "Pad2": other.Group[0]})
        with self.assertRaisesRegex(GeometryError, "belongs to"):
            self.run_op(features=["Pad2"], folder="A", body="Body")

    def test_rename_moves_nested_folders_too(self):
        self.run_op(features=["Pad"], folder="A")
        self.run_op(features=["Pocket"], folder="A/B")
        self.run_op(features=["Fillet"], folder="Z")
        ctx = self.run_op(body="Body", folder="A", rename_to="Core")
        self.assertEqual([FF.folder_of(f) for f in self.body.Group], ["Core", "Core/B", "Z"])
        self.assertEqual(sorted(ctx.artifacts[-1].payload["features"]), ["Pad", "Pocket"])

    def test_rename_of_a_missing_folder_is_refused(self):
        with self.assertRaisesRegex(GeometryError, "no folder"):
            self.run_op(body="Body", folder="Nope", rename_to="X")

    def test_nothing_to_file_is_refused(self):
        with self.assertRaises(GeometryError):
            self.run_op(folder="A")


class Wiring(unittest.TestCase):
    def test_op_is_declared(self):
        self.assertIn("CAD.BODY.FEATURE_FOLDER", param_spec.SPEC)
        self.assertIn("CAD.BODY.FEATURE_FOLDER", params.DECLARED)

    def test_handler_is_in_the_merged_table(self):
        from foamcad.cad import handlers  # noqa: PLC0415

        self.assertIn("CAD.BODY.FEATURE_FOLDER", handlers._all_handlers())

    def test_browser_node_carries_the_folder(self):
        node = browser.FeatureNode(name="Pad", label="Pad", type_id="PartDesign::Pad", folder="A/B")
        self.assertEqual(node.to_dict()["folder"], "A/B")


if __name__ == "__main__":
    unittest.main()
