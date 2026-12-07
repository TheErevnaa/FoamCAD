# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3809 (PLAN-026 w2-sketch-b): Fill has no chamfer variant. Face set fills a chamfer exactly (headless on a
40x30x20 box: one chamfer face, V 23865 -> 24000; a chain of four chamfer faces, 23730.67 -> 24000, 6 faces,
valid; `_lane/a/p3809.py`), but nothing on the form said so. The Variant field's help now names a chamfer (or a
chain of chamfer faces) under Face set.
"""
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
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class FillSaysFaceSetFillsAChamfer(unittest.TestCase):
    def test_variant_help_names_a_chamfer_under_face_set(self):
        fields = {f.name: f for f in commands.Fill.fields([(types.SimpleNamespace(Name="K01"), [3])])}
        text = fields["variant"].help
        self.assertIn("Face set", text)
        self.assertIn("chamfer", text)
        self.assertLess(text.index("Face set"), text.index("chamfer"))


if __name__ == "__main__":
    unittest.main()
