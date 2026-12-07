# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3783: Move's Reference object opens empty, not on an unrelated body.

The field defaults to "" but "" was not among the choices, so the combo showed its first item (K01_box, or
K02_cyl when K01_box was the target) as if it were the reference.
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


class _Obj:
    def __init__(self, name, placed=True):
        self.Name = name
        if placed:
            self.Placement = object()


class ReferenceChoices(unittest.TestCase):
    def test_the_empty_default_is_the_first_choice_and_the_target_is_left_out(self):
        box, cyl, sketch_free = _Obj('K01_box'), _Obj('K02_cyl'), _Obj('Spreadsheet', placed=False)
        target = _Obj('K01_box_r90')
        target.Document = types.SimpleNamespace(Objects=[box, cyl, target, sketch_free])
        choices = commands.reference_choices(target)
        self.assertEqual(choices, ('', 'K01_box', 'K02_cyl'))
        self.assertEqual(choices.index(''), 0)  # the field's default "" is shown, not K01_box


if __name__ == '__main__':
    unittest.main()
