# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pull Join/Cut target inference across native sketch support shapes."""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui.commands import _default_pull_target, _support_object  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class PullTargetInferenceTests(unittest.TestCase):
    def setUp(self):
        self.body = types.SimpleNamespace(Name='Body')
        self.other = types.SimpleNamespace(Name='Other')

    def test_direct_link_sub_tuple_resolves_support(self):
        self.assertIs(_support_object((self.body, ('Face7',))), self.body)

    def test_native_link_sub_list_resolves_support(self):
        self.assertIs(_support_object([(self.body, ('Face7',))]), self.body)

    def test_repeated_faces_on_one_support_are_unambiguous(self):
        value = [(self.body, ('Face1',)), (self.body, ('Face2',))]
        self.assertIs(_support_object(value), self.body)

    def test_distinct_supports_do_not_choose_the_first(self):
        value = [(self.body, ('Face1',)), (self.other, ('Face2',))]
        self.assertIsNone(_support_object(value))

    def test_attachment_support_wins_among_multiple_solids(self):
        sketch = types.SimpleNamespace(
            Name='Sketch', Support=None,
            AttachmentSupport=[(self.body, ('Face7',))],
        )
        self.assertEqual(_default_pull_target(sketch, ('Body', 'Other')), 'Body')

    def test_ambiguous_model_without_support_keeps_target_empty(self):
        sketch = types.SimpleNamespace(Name='Sketch', Support=None, AttachmentSupport=[])
        self.assertEqual(_default_pull_target(sketch, ('Body', 'Other')), '')

    def test_sole_solid_remains_safe_fallback(self):
        sketch = types.SimpleNamespace(Name='Sketch', Support=None, AttachmentSupport=[])
        self.assertEqual(_default_pull_target(sketch, ('Body',)), 'Body')


if __name__ == '__main__':
    unittest.main()
