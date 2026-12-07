# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-277: {document, object} references are resolved centrally, before validation."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.facade import params  # noqa: E402


class TestResolveQualified(unittest.TestCase):
    def test_same_document_reference_becomes_the_name(self):
        given = {"objects": {"document": "Doc", "object": "Box"}, "color": "red"}
        out = params.resolve_qualified("CAD.APPEARANCE.SET", given, "Doc")
        self.assertEqual(out["objects"], "Box")
        self.assertEqual(out["color"], "red")
        params.check("CAD.APPEARANCE.SET", out)  # the resolved request passes validation

    def test_reference_without_a_document_is_this_document(self):
        out = params.resolve_qualified("CAD.APPEARANCE.SET", {"objects": [{"object": "Box"}], "color": "red"}, "Doc")
        self.assertEqual(out["objects"], ["Box"])

    def test_lists_of_objects_are_resolved_item_by_item(self):
        given = {"base": "Box", "tools": [{"document": "Doc", "object": "Cyl"}, "Cone"]}
        out = params.resolve_qualified("CAD.BOOLEAN.FUSE", given, "Doc")
        self.assertEqual(out["tools"], ["Cyl", "Cone"])

    def test_another_document_is_refused_as_input(self):
        with self.assertRaises(params.InvalidParameter) as caught:
            params.resolve_qualified("CAD.APPEARANCE.SET",
                                     {"objects": {"document": "Other", "object": "Box"}, "color": "red"}, "Doc")
        self.assertIn("document 'Other'", str(caught.exception))
        self.assertEqual(caught.exception.error_code, params.INVALID_INPUT)

    def test_a_companion_document_key_takes_the_other_document(self):
        out = params.resolve_qualified("CAD.ASSEMBLY.INSERT",
                                       {"assembly": "Asm", "source": {"document": "Parts", "object": "Bolt"}}, "Doc")
        self.assertEqual((out["source"], out["source_document"]), ("Bolt", "Parts"))

    def test_cross_document_operations_keep_the_reference(self):
        given = {"assembly": "Asm", "targets": [{"document": "Other", "object": "Link"}]}
        self.assertIs(params.resolve_qualified("CAD.ASSEMBLY.DUPLICATE", given, "Doc"), given)

    def test_nothing_to_resolve_returns_the_same_mapping(self):
        given = {"objects": ["Box"], "color": "red"}
        self.assertIs(params.resolve_qualified("CAD.APPEARANCE.SET", given, "Doc"), given)

    def test_other_mappings_are_not_taken_for_references(self):
        # a mapping with other keys is not a {document, object} reference; validation refuses it as before
        given = {"objects": {"object": "Box", "face": 3}, "color": [1, 0, 0]}
        self.assertIs(params.resolve_qualified("CAD.APPEARANCE.SET", given, "Doc"), given)
        with self.assertRaises(params.InvalidParameter):
            params.check("CAD.APPEARANCE.SET", given)


if __name__ == "__main__":
    unittest.main()
