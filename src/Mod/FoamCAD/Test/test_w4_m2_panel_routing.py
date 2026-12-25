# SPDX-License-Identifier: LGPL-2.1-or-later
"""M2 adapter contracts: merge intent, target picks and actionable refusals.

Plain CPython tests of the callback boundary. Real geometry and pointer/key
input remain the live m2_followup_gui_check / solid_options_gui_check oracles.
FOAMCAD_M2_PRODUCT permits running a staged copy against the real pure modules.
"""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from contextlib import ExitStack
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
PRODUCT = Path(os.environ.get('FOAMCAD_M2_PRODUCT', MODULE))
GUI_SOURCE = Path(os.environ.get('FOAMCAD_M2_GUI_SOURCE', MODULE / 'Gui'))
sys.path.insert(0, str(PRODUCT))

def foamcad_stubs():
    app = types.ModuleType('FoamApp')
    app.ActiveDocument = None
    app.Console = types.SimpleNamespace(**{n: lambda *a, **k: None for n in
        ('PrintMessage', 'PrintWarning', 'PrintError', 'PrintLog')})
    app.Version = lambda: ('1','0','0')
    app.addDocumentObserver = lambda *a, **k: None
    gui = types.ModuleType('FoamGui')
    gui.getMainWindow = lambda: None
    gui.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])
    return app, gui

def load(name, path):  # test-hygiene-ok: registers the module it has just loaded under a private name
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins (used only when no FoamApp / FoamGui is loaded) are in sys.modules only while this
# module imports and runs; the options_host and solid_options copies bound to them go with them. (It used to
# register its stub-bound Gui.options_host for every later test module.)
_STUBS = ModuleStubs(dict(zip(('FoamApp', 'FoamGui'), foamcad_stubs())))
with _STUBS:
    from Gui import options_host as host
    import Gui
    SO = load('Gui._w4_m2_solid_options', GUI_SOURCE / 'solid_options.py')
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

def body(name):
    return types.SimpleNamespace(Name=name, TypeId='PartDesign::Body', Shape=types.SimpleNamespace(Solids=[]))

def sketch(name='Profile'):
    return types.SimpleNamespace(Name=name, TypeId='Sketcher::SketchObject')

class PanelRouting(unittest.TestCase):
    def form(self, selection, *, entries=None, kind='pad'):
        sent, errors, form = [], [], {}
        base = types.ModuleType('Gui.commands')
        profile = next(o for o in selection if o.TypeId.startswith('Sketcher::'))
        picked_base = next((o for o in selection if o is not profile), None)
        base.profile_and_base = lambda _selection: (picked_base, profile)
        base.invoke = lambda operation, **params: sent.append(('apply', operation, params)) or types.SimpleNamespace(succeeded=True)
        base.preview = lambda operation, **params: sent.append(('preview', operation, params)) or types.SimpleNamespace(succeeded=True)
        base.own_solid = lambda _profile: None  # BUG-3886: these cases pick no solid the sketch lies on
        base.merges_note = lambda body: '' if body is None else 'Merges with %s. ' % body.Label
        base.imprint_source = lambda obj: obj  # BUG-4112: these profiles are no imprints
        base.refuse_without_geometry = lambda _title, _objects: False  # PLAN-038 F-13-4: all picks have geometry
        gui = types.ModuleType('FoamGui')
        gui.Selection = types.SimpleNamespace(getSelection=lambda: selection, getSelectionEx=lambda:
            entries if entries is not None else [types.SimpleNamespace(ObjectName=o.Name, SubElementNames=()) for o in selection])
        status = types.ModuleType('Gui.statusbar')
        status.user_error = errors.append
        def show(_name, _title, fields, apply, *, preview, **_kwargs):
            form.update(apply=apply, preview=preview, values={f.name: f.default for f in fields})
            return None
        command = types.SimpleNamespace(operation_id='CAD.PAD' if kind == 'pad' else 'CAD.POCKET',
                                        menu_text='Pad' if kind == 'pad' else 'Pocket', _selected=lambda: selection)
        with ExitStack() as stack:
            stack.enter_context(patch_modules({'FoamGui': gui, 'Gui.commands': base, 'Gui.statusbar': status}))
            stack.enter_context(mock.patch.object(Gui, 'commands', base, create=True))
            stack.enter_context(mock.patch.object(host, 'show_options', show))
            SO._activate(command, kind)
        return form, sent, errors

    def test_whole_body_pick_is_pad_merge_target(self):
        form, sent, _ = self.form([body('Target'), sketch()])
        form['apply'](form['values'])
        self.assertEqual(sent[-1][2]['base'], 'Target')
        self.assertEqual(sent[-1][2]['profile'], 'Profile')

    def test_merge_off_free_profile_does_not_adopt_picked_body(self):
        form, sent, _ = self.form([body('Target'), sketch()])
        form['values']['merge'] = False
        form['apply'](form['values'])
        self.assertNotIn('base', sent[-1][2])
        self.assertIs(sent[-1][2]['merge'], False)

    def test_direction_edge_pick_is_not_a_merge_target(self):
        picked = body('DirectionBody')
        entries = [types.SimpleNamespace(ObjectName=picked.Name, SubElementNames=('Edge3',)),
                   types.SimpleNamespace(ObjectName='Profile', SubElementNames=())]
        form, sent, _ = self.form([picked, sketch()], entries=entries)
        form['apply'](form['values'])
        self.assertNotIn('base', sent[-1][2])
        self.assertEqual(sent[-1][2]['direction'], 'DirectionBody.Edge3')

    def test_face_limit_pick_is_not_also_a_merge_target(self):
        picked = body('Limit')
        entries = [types.SimpleNamespace(ObjectName='Limit', SubElementNames=('Face3',)),
                   types.SimpleNamespace(ObjectName='Profile', SubElementNames=())]
        form, sent, _ = self.form([picked, sketch()], entries=entries)
        form['values']['end_condition'] = 'Up To Face'
        form['apply'](form['values'])
        self.assertNotIn('base', sent[-1][2])
        self.assertEqual(sent[-1][2]['up_to_face'], 'Limit.Face3')

    def test_single_up_to_body_pick_remains_a_limit(self):
        form, sent, _ = self.form([body('Limit'), sketch()])
        form['values']['end_condition'] = 'Up To Body'
        form['apply'](form['values'])
        self.assertNotIn('base', sent[-1][2])
        self.assertEqual(sent[-1][2]['up_to_body'], 'Limit')

    def test_separate_merge_body_and_limit_keep_both_roles(self):
        form, sent, _ = self.form([body('Base'), sketch(), body('Limit')])
        form['values']['end_condition'] = 'Up To Body'
        form['apply'](form['values'])
        self.assertEqual(sent[-1][2]['base'], 'Base')
        self.assertEqual(sent[-1][2]['up_to_body'], 'Limit')

    def test_pocket_keeps_its_base_and_separate_limit(self):
        form, sent, _ = self.form([body('Base'), sketch(), body('Limit')], kind='pocket')
        form['values']['end_condition'] = 'Up To Body'
        form['apply'](form['values'])
        self.assertEqual(sent[-1][2]['base'], 'Base')
        self.assertEqual(sent[-1][2]['up_to_body'], 'Limit')

    def test_missing_vertex_apply_and_preview_preserve_reason_and_do_not_dispatch(self):
        form, sent, errors = self.form([body('Base'), sketch()])
        form['values']['end_condition'] = 'Up To Vertex'
        for callback in ('apply', 'preview'):
            result = form[callback](form['values'])
            self.assertIsNotNone(result)
            self.assertFalse(result.succeeded)
            self.assertEqual(result.error_code, 'INVALID_INPUT')
            self.assertIn('vertex', host._result_text(result).lower())
            self.assertIn('pick', result.message.lower())
            self.assertNotIn('no active document', host._result_text(result).lower())
            self.assertFalse(result.created or result.modified or result.deleted)
        self.assertEqual(sent, [])
        self.assertTrue(errors)
        form['values']['end_condition'] = 'Dimension'
        form['preview'](form['values'])
        self.assertEqual(len(sent), 1)

class DxfGuidance(unittest.TestCase):
    def command(self):
        base = types.ModuleType('Gui.commands')
        class Command:
            available = True
            def IsActive(self):
                return self.available
        base._FoamCADCommand = Command
        with patch_modules({'Gui.commands': base}), mock.patch.object(Gui, 'commands', base, create=True):
            module = load('Gui._w4_m2_commands_dxf', GUI_SOURCE / 'commands_dxf.py')
        return module.ExportDxf()

    def test_missing_sketch_explanation_is_reachable_without_export(self):
        command = self.command()
        called, errors = [], []
        sketch_module = types.ModuleType('Gui.commands_sketch')
        sketch_module.target_sketch = lambda: None
        status = types.ModuleType('Gui.statusbar')
        status.user_error = errors.append
        dialog = types.ModuleType('Gui.dxf_export_dialog')
        dialog.open_dialog = called.append
        with patch_modules({'Gui.commands_sketch': sketch_module, 'Gui.statusbar': status,
                                         'Gui.dxf_export_dialog': dialog}):
            # BUG-2845: off without a sketch; BUG-1572's explanation is now the disabled reason (and a forced
            # run still refuses with it)
            self.assertFalse(command.IsActive())
            self.assertIn('select a sketch', command.unavailable_reason().lower())
            command.Activated()
        self.assertEqual(called, [])
        self.assertTrue(any('select a sketch' in e.lower() for e in errors))

    def test_unavailable_document_still_disables_export(self):
        command = self.command()
        command.available = False
        sketch_module = types.ModuleType('Gui.commands_sketch')
        sketch_module.target_sketch = lambda: sketch()
        with patch_modules({'Gui.commands_sketch': sketch_module}):
            self.assertFalse(command.IsActive())

    def test_selected_sketch_still_opens_the_real_dialog_boundary(self):
        command = self.command()
        chosen, called = sketch(), []
        sketch_module = types.ModuleType('Gui.commands_sketch')
        sketch_module.target_sketch = lambda: chosen
        dialog = types.ModuleType('Gui.dxf_export_dialog')
        dialog.open_dialog = called.append
        with patch_modules({'Gui.commands_sketch': sketch_module, 'Gui.dxf_export_dialog': dialog}), \
             mock.patch.object(Gui, 'dxf_export_dialog', dialog, create=True):
            self.assertTrue(command.IsActive())
            command.Activated()
        self.assertEqual(called, [chosen])

if __name__ == '__main__':
    unittest.main()
