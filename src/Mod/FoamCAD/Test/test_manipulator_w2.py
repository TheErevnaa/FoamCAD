"""PLAN-015 W2 N9-12: the handle, the pill and the dock field stay one value.

Offscreen Coin and Qt, callbacks driven directly. The live proof with real mouse
input is Test/w2_handles_gui_check.py.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_manipulator_offscreen as base
setUpModule, tearDownModule = base.fixture.start, base.fixture.stop  # BUG-2453
from pivy import coin


class PillValueTests(base.HandleTests):
    def pill(self, handle):
        pill = handle.pill
        self.assertIsNotNone(pill)
        self.assertIsNotNone(pill.line_edit)
        return pill

    def drag(self, handle, travel):
        handle.start(handle, handle.dragger)
        handle.dragger.translation = (travel, 0, 0)
        handle.motion(handle, handle.dragger)

    def test_drag_replaces_typed_text_in_a_focused_pill(self):
        handle = self.form()
        pill = self.pill(handle)
        pill.line_edit.setText('12')
        with patch.object(type(pill.line_edit), 'hasFocus', lambda _self: True):
            self.drag(handle, 2)
            widget = self.dock._foamcad_fields['distance'][0]
            self.assertEqual(pill.line_edit.text(), '%.4g' % widget.value())
            handle.finish(handle, handle.dragger)
            self.assertEqual(pill.line_edit.text(), '%.4g' % widget.value())
            self.assertFalse(pill._pending_text())

    def test_typing_is_not_overwritten_by_a_field_sync(self):
        handle = self.form()
        pill = self.pill(handle)
        pill.line_edit.setText('7')
        pill.line_edit.setModified(True)  # typed (BUG-5062: text nobody typed gives way to the value)
        with patch.object(type(pill.line_edit), 'hasFocus', lambda _self: True):
            pill.set_value(5.0)
        self.assertEqual(pill.line_edit.text(), '7')

    def test_unit_change_refreshes_pill_and_baseline(self):
        handle = self.form()
        pill = self.pill(handle)
        widget, units = self.dock._foamcad_fields['distance']
        units.setCurrentText('cm')
        self.assertEqual(pill.units_label.text(), 'cm')
        self.assertAlmostEqual(widget.value(), 0.5)
        self.assertAlmostEqual(handle.baseline, 0.5)
        self.assertEqual(pill.line_edit.text(), '0.5')
        self.assertAlmostEqual(pill.initial_value, 0.5)

    def test_a_click_on_the_handle_keeps_a_value_between_two_steps(self):
        """BUG-5061: press and release without a drag ran the drag step, which rounded 2.3 to the increment."""
        handle = self.form()
        widget = self.dock._foamcad_fields['distance'][0]
        widget.setValue(2.3)
        handle.start(handle, handle.dragger)
        handle.finish(handle, handle.dragger)
        self.assertEqual(widget.value(), 2.3)
        self.drag(handle, 1)
        self.assertNotAlmostEqual(widget.value(), 2.3)
        handle.dragger.translation = (0, 0, 0)  # back where it began: the start value, not its nearest step
        handle.motion(handle, handle.dragger)
        self.assertEqual(widget.value(), 2.3)

    def test_escape_during_a_drag_restores_and_ignores_the_rest(self):
        handle = self.form()
        widget = self.dock._foamcad_fields['distance'][0]
        self.drag(handle, 2)
        self.assertAlmostEqual(widget.value(), 14)
        self.assertTrue(handle.consume_escape())
        self.assertAlmostEqual(widget.value(), 5)
        handle.dragger.translation = (4, 0, 0)
        handle.motion(handle, handle.dragger)
        self.assertAlmostEqual(widget.value(), 5)
        handle.finish(handle, handle.dragger)
        self.assertFalse(handle.moving)
        self.assertAlmostEqual(widget.value(), 5)
        self.assertFalse(handle.consume_escape())
        self.assertEqual(self.applied, [])
        self.drag(handle, 1)  # the next gesture works again
        self.assertAlmostEqual(widget.value(), 9.5)

    def test_cancel_drag_is_what_the_host_calls(self):
        handle = self.form()
        widget = self.dock._foamcad_fields['distance'][0]
        self.drag(handle, 2)
        handle.cancel_drag()
        self.assertAlmostEqual(widget.value(), 5)

    def test_escape_reverts_unapplied_pill_text_before_the_tool(self):
        handle = self.form()
        pill = self.pill(handle)
        widget = self.dock._foamcad_fields['distance'][0]
        pill.line_edit.setText('30')
        self.assertTrue(handle.consume_escape())
        self.assertEqual(pill.line_edit.text(), '5')
        self.assertAlmostEqual(widget.value(), 5)
        self.assertFalse(handle.consume_escape())


    def test_move_triad_escape_restores_the_dragged_axis(self):
        from Gui.options_host import OptionField, show_options
        fields = (OptionField('position_x', 'Position X'), OptionField('position_y', 'Position Y'),
                  OptionField('position_z', 'Position Z'), OptionField('rotation', 'Rotate by', 'angle', 10),
                  OptionField('axis', 'About axis', 'choice', 'Z', ('X', 'Y', 'Z')))
        self.dock = show_options('Move', 'Move Body', fields, lambda v: self.applied.append(v),
                                 preview=lambda v: self.previews.append(v))
        handle = self.dock._foamcad_handle
        dragger = next(d for d, name in handle.draggers.items() if name == 'position_x')
        widget = self.dock._foamcad_fields['position_x'][0]
        handle.start(handle, dragger)
        dragger.translation = (2, 0, 0)
        handle.motion(handle, dragger)
        self.assertNotEqual(widget.value(), 0)
        self.assertTrue(handle.consume_escape())
        self.assertAlmostEqual(widget.value(), 0)
        dragger.translation = (3, 0, 0)
        handle.motion(handle, dragger)
        handle.finish(handle, dragger)
        self.assertAlmostEqual(widget.value(), 0)
        self.assertFalse(handle.moving)
        self.assertEqual(self.applied, [])


if __name__ == '__main__':
    unittest.main()
