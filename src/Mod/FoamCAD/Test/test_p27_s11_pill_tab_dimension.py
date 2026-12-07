# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4166 (PLAN-027 audit-8 PF1b, CM1-CM3): Tab in the in-canvas box moved the handle to a dimension the panel
hides (Pull's second side, Pattern's spacing2), so the box read that field's 0 while the panel held the typed
value, and typing in the panel afterwards did not reach the box. Tab now steps only to an enabled dimension and
the box shows the value of the field it is on. Fake chooser and box stand in for Qt.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import manipulator  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Item:
    def __init__(self, enabled):
        self.enabled = enabled

    def isEnabled(self):  # noqa: N802 - Qt API
        return self.enabled


class _Model:
    def __init__(self, items):
        self.items = items

    def item(self, index):
        return self.items[index]


class FakeChooser:
    def __init__(self, names, enabled, owner):
        self.names, self.model_ = names, _Model([_Item(e) for e in enabled])
        self.index, self.owner = 0, owner

    def count(self):
        return len(self.names)

    def currentIndex(self):  # noqa: N802 - Qt API
        return self.index

    def model(self):
        return self.model_

    def itemData(self, index):  # noqa: N802 - Qt API
        return self.names[index]

    def setCurrentIndex(self, index):  # noqa: N802 - Qt API
        self.index = index
        self.owner.name = self.names[index]  # ParameterHandle.rebuild reads the chooser


class FakeSpin:
    def __init__(self, value):
        self.v = value

    def value(self):
        return self.v


class FakeLine:
    def __init__(self):
        self.text_ = ''

    def setText(self, text):  # noqa: N802 - Qt API
        self.text_ = text

    def hasFocus(self):  # noqa: N802 - Qt API
        return True  # Tab is consumed by the box, so it keeps the focus


class FakeDock:
    pass


def _pill(names, enabled, values):
    owner = types.SimpleNamespace(name=names[0], moving=False)
    owner.chooser = FakeChooser(names, enabled, owner)
    pill = manipulator.FloatingDimensionPill.__new__(manipulator.FloatingDimensionPill)
    pill.owner, pill.line_edit, pill.current_value = owner, FakeLine(), 0.0
    pill.dock = FakeDock()
    pill.dock._foamcad_fields = {n: (FakeSpin(v), None) for n, v in zip(names, values)}
    return pill, owner


class PillTabDimension(unittest.TestCase):
    def test_tab_stays_on_the_only_enabled_dimension(self):
        pill, owner = _pill(['distance', 'distance2'], [True, False], [4.0, 0.0])
        pill.cycle_dimension()
        self.assertEqual(owner.name, 'distance')
        self.assertEqual(pill.line_edit.text_, '4')

    def test_tab_skips_a_hidden_dimension(self):
        pill, owner = _pill(['spacing', 'spacing2', 'count_angle'], [True, False, True], [51.0, 20.0, 30.0])
        pill.cycle_dimension()
        self.assertEqual(owner.name, 'count_angle')
        self.assertEqual(pill.line_edit.text_, '30')  # the box shows the field it now drags

    def test_tab_skips_a_field_in_a_collapsed_group(self):
        # R12-A: Pull planar, Tab from Distance went to Wall thickness (thin) in the collapsed Advanced group;
        # the chooser item stays enabled there, only the form knows the group is closed
        pill, owner = _pill(['distance', 'draft', 'thickness'], [True, True, True], [4.0, 0.0, 0.0])
        pill.dock._foamcad_fields_on_screen = lambda: {'distance', 'draft', 'direction'}
        pill.cycle_dimension()
        self.assertEqual(owner.name, 'draft')
        pill.cycle_dimension()
        self.assertEqual(owner.name, 'distance')  # not thickness
        self.assertEqual(pill.line_edit.text_, '4')

    def test_linear_pattern_tab_skips_spacing2_with_second_direction_closed(self):
        pill, owner = _pill(['spacing', 'spacing2'], [True, True], [51.0, 20.0])
        pill.dock._foamcad_fields_on_screen = lambda: {'count', 'spacing', 'axis', 'name'}
        pill.cycle_dimension()
        self.assertEqual(owner.name, 'spacing')
        self.assertEqual(pill.line_edit.text_, '51')

    def test_circular_pattern_tab_reaches_centre_not_angle_spacing(self):
        names = ['angle', 'centre_x', 'centre_y', 'centre_z', 'angle_spacing']
        pill, owner = _pill(names, [True] * 5, [360.0, 1.0, 2.0, 3.0, 30.0])
        pill.dock._foamcad_fields_on_screen = lambda: {'count', 'angle', 'axis', 'centre_x', 'centre_y', 'centre_z'}
        visited = []
        for _ in range(4):
            pill.cycle_dimension()
            visited.append(owner.name)
        self.assertEqual(visited, ['centre_x', 'centre_y', 'centre_z', 'angle'])

    def test_next_enabled_choice(self):
        owner = types.SimpleNamespace(name='a')
        self.assertIsNone(manipulator.next_enabled_choice(FakeChooser(['a', 'b'], [True, False], owner)))
        self.assertEqual(manipulator.next_enabled_choice(FakeChooser(['a', 'b', 'c'], [True, False, True], owner)), 2)


if __name__ == '__main__':
    unittest.main()
