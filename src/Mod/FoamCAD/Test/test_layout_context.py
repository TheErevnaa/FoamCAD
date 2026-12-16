# SPDX-License-Identifier: LGPL-2.1-or-later
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.layout_context import (TaskVisibility, apply_idle_suggestions,
                                command_catalog, reference_layout_preset,
                                visible_tab_labels)
from Gui.ribbon_spec import TAB_BY_LABEL, TAB_ORDER, compact_design_spec


class TaskLifecycleTests(unittest.TestCase):
    def test_reference_layout_migrates_once_then_preserves_explicit_choice(self):
        from types import SimpleNamespace
        values = {'Preset': 'simple'}
        prefs = SimpleNamespace(
            GetInt=lambda key, default: values.get(key, default),
            SetInt=lambda key, value: values.update({key: value}),
            GetString=lambda key, default: values.get(key, default),
            SetString=lambda key, value: values.update({key: value}))
        # PLAN-034 D5: versions below 3 were held on 'all', so they move to the default tab set
        self.assertEqual(reference_layout_preset(prefs), 'custom')
        values['Preset'] = 'all'
        self.assertEqual(reference_layout_preset(prefs), 'all')
        self.assertEqual(values['ReferenceLayoutVersion'], 4)

    def test_forced_compact_migrates_back_to_reference_default(self):
        from types import SimpleNamespace
        values = {'Preset': 'compact', 'ReferenceLayoutVersion': 2}
        prefs = SimpleNamespace(
            GetInt=lambda key, default: values.get(key, default),
            SetInt=lambda key, value: values.update({key: value}),
            GetString=lambda key, default: values.get(key, default),
            SetString=lambda key, value: values.update({key: value}))
        self.assertEqual(reference_layout_preset(prefs), 'custom')
        values['Preset'] = 'compact'
        self.assertEqual(reference_layout_preset(prefs), 'compact')

    def test_core_tabs_visible_and_other_tabs_can_be_revealed_or_pinned(self):
        core = {'File', 'Design', 'Sketch', 'Assembly', 'Prepare', 'Regions'}
        self.assertEqual(visible_tab_labels(TAB_ORDER), core)
        self.assertEqual(visible_tab_labels(TAB_ORDER, current='Measure'), core | {'Measure'})
        self.assertEqual(visible_tab_labels(TAB_ORDER, pinned={'Display'}), core | {'Display'})
        self.assertEqual(visible_tab_labels(TAB_ORDER, mode='all'), set(TAB_ORDER))

    def test_advanced_tab_needs_the_developer_preference(self):
        # D8 (R5-C2.5): FoamCAD's six workbench switches and the developer tools are not
        # on every user's ribbon; Advanced / Developer mode or the preference shows them.
        for mode in ('all', 'compact', 'simple'):
            shown = visible_tab_labels(TAB_ORDER, mode=mode, pinned={'Advanced'},
                                       current='Advanced', developer=False)
            self.assertNotIn('Advanced', shown, mode)
        self.assertIn('Advanced', visible_tab_labels(TAB_ORDER, mode='all', developer=True))
        self.assertIn('Advanced', visible_tab_labels(TAB_ORDER, mode='all'))
        self.assertEqual(visible_tab_labels(TAB_ORDER, mode='all', developer=False),
                         set(TAB_ORDER) - {'Advanced'})

    def test_developer_tools_follow_mode_or_preference(self):
        from Gui.layout_context import developer_tools_wanted
        self.assertFalse(developer_tools_wanted('standard', False))
        self.assertTrue(developer_tools_wanted('standard', True))
        self.assertTrue(developer_tools_wanted('advanced', False))
        self.assertTrue(developer_tools_wanted('developer', False))

    def test_compact_design_overflow_and_search_reach_every_design_route(self):
        compact, overflow = compact_design_spec()
        def routes(button):
            return {button.action, *(entry.action for entry in button.menu)}
        full = {action for group in TAB_BY_LABEL['Design'].groups
                for button in group.buttons for action in routes(button)}
        exposed = {action for group in compact.groups
                   for button in group.buttons for action in routes(button)}
        offered = {action for _group, button in overflow for action in routes(button)}
        # The compact layout borrows the Sketch tab's New Sketch button, menu
        # (Sketch at Station, SM-43; Import/Export DXF, IO-1/IO-2) included.
        self.assertEqual(full | {'FoamCAD_CreateSketch', 'FoamCAD_SketchAtStation', 'FoamCAD_ImportDxf', 'FoamCAD_ExportDxf'}, exposed | offered)
        self.assertTrue({'FoamCAD_Select', 'FoamCAD_Pull', 'FoamCAD_MoveFace',
                         'FoamCAD_Fill', 'FoamCAD_DirectCombineMerge',
                         'FoamCAD_CreateBox', 'FoamCAD_CreateCylinder',
                         'FoamCAD_CreateSketch'} <= exposed)
        searchable = {action for _label, action in command_catalog()}
        self.assertTrue(full <= searchable)

    def test_idle_suggestions_default_off_and_explicit_choice_on(self):
        from types import SimpleNamespace
        preferences = {}
        def group(path):
            values = preferences.setdefault(path, {})
            return SimpleNamespace(GetBool=lambda key, default: values.get(key, default),
                                   SetBool=lambda key, value: values.update({key: value}))
        app = SimpleNamespace(ParamGet=group)
        apply_idle_suggestions(app)
        self.assertFalse(preferences['User parameter:BaseApp/Preferences/General']['ShowTaskWatcher'])
        group('User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout').SetBool('IdleSuggestions', True)
        apply_idle_suggestions(app)
        self.assertTrue(preferences['User parameter:BaseApp/Preferences/General']['ShowTaskWatcher'])

    def test_hidden_panel_returns_hidden_after_native_edit_shows_it(self):
        state = TaskVisibility()
        self.assertFalse(state.update(False, False))
        self.assertFalse(state.update(True, True))
        self.assertFalse(state.update(True, True))
        self.assertTrue(state.update(False, True))

    def test_existing_user_visible_panel_is_preserved(self):
        state = TaskVisibility()
        state.update(False, True)
        state.update(True, True)
        self.assertFalse(state.update(False, True))

    def test_pin_during_edit_keeps_panel_open(self):
        state = TaskVisibility()
        state.update(False, False)
        state.update(True, True)
        self.assertFalse(state.update(False, True, pinned=True))

    def test_user_close_between_edits_is_respected(self):
        state = TaskVisibility()
        state.update(False, True)
        state.update(True, True)
        state.update(False, True)
        state.update(False, False)
        state.update(True, True)
        self.assertTrue(state.update(False, True))

    def test_idle_never_forces_dock_visibility(self):
        state = TaskVisibility()
        for visible in (True, False, True, False):
            self.assertFalse(state.update(False, visible))



class MeasureDrawingGroupTests(unittest.TestCase):
    """BUG-1094: the Measure tab's Drawing group never shows next to the Drawing tab."""

    def test_group_hides_whenever_the_drawing_tab_shows(self):
        from Gui.layout_context import auto_hidden_groups
        self.assertIn('Drawing', [g.label for g in TAB_BY_LABEL['Measure'].groups])
        hidden_with = auto_hidden_groups(visible_tab_labels(TAB_ORDER, 'all'))
        self.assertEqual(hidden_with, {'Measure/Drawing'})
        for mode, current in (('simple', 'Measure'), ('compact', 'Measure')):
            shown = visible_tab_labels(TAB_ORDER, mode, current=current)
            self.assertIn('Measure', shown)
            self.assertEqual(auto_hidden_groups(shown), frozenset(), mode)

    def test_customize_apply_merges_the_automatic_hides_without_saving_them(self):
        source = (Path(__file__).resolve().parents[1] / 'Gui' / 'ribbon_customize.py').read_text(encoding='utf-8')
        self.assertIn('getattr(tabs, "_foamcad_auto_hidden", frozenset())', source)
        self.assertIn('an automatic hide never empties a tab', source)

if __name__ == '__main__':
    unittest.main()
