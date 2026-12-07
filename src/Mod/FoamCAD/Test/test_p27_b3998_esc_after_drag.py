# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3998 (PLAN-027 replay P4a): Pull, drag the arrow, type 4 in the in-canvas box, Esc committed the Pull.

The drag gives the 3D view the keyboard, so the typed 4 goes through the view into the in-canvas box, which then
holds the focus. That box is a child of the 3D view's GL widget. The Options form's own Esc filter leaves a text
field outside the form alone, and toolmode's "Esc in the view clears the selection" (BUG-3615) took the key: it
cleared the target, the form read the cleared selection as an empty click and committed the typed value (one undo
step, the tool stayed open). The rule now leaves Esc to an open Options form, so the box's own Esc closes the
tool with nothing applied. Move, Offset, Fill and Scale use the same form and box, so the same rule covers them.
Fake widgets and key events stand in for Qt.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host, toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

ESCAPE, KEYPAD, NO_MODIFIER = 0x01000000, 0x20000000, 0


class _Meta:
    def __init__(self, name):
        self._name = name

    def className(self):  # noqa: N802 - Qt API
        return self._name


class FakeWidget:
    def __init__(self, cls, parent=None):
        self._cls, self._parent = cls, parent

    def metaObject(self):  # noqa: N802 - Qt API
        return _Meta(self._cls)

    def parentWidget(self):  # noqa: N802 - Qt API
        return self._parent


class FakeKey:
    def __init__(self, key=ESCAPE, modifiers=NO_MODIFIER):
        self._key, self._modifiers = key, modifiers

    def key(self):
        return self._key

    def modifiers(self):
        return self._modifiers


class FakeDock:
    def __init__(self, visible=True):
        self._visible = visible

    def isVisible(self):  # noqa: N802 - Qt API
        return self._visible


def _view_and_box():
    """The 3D view's GL widget and the in-canvas box (FoamCADFloatingPill's QLineEdit) parented to it."""
    viewer = FakeWidget('Gui::View3DInventorViewer')
    gl = FakeWidget('QOpenGLWidget', viewer)
    pill = FakeWidget('QWidget', gl)
    return gl, FakeWidget('QLineEdit', pill)


class _Selection:
    def __init__(self):
        self.cleared = 0

    def hasSelection(self):  # noqa: N802 - FoamGui API
        return True

    def clearSelection(self):  # noqa: N802 - FoamGui API
        self.cleared += 1


def _qt(focus):
    QtCore = types.SimpleNamespace(Qt=types.SimpleNamespace(Key_Escape=ESCAPE, KeypadModifier=KEYPAD))
    app = types.SimpleNamespace(focusWidget=lambda: focus, activePopupWidget=lambda: None,
                                activeModalWidget=lambda: None)
    return QtCore, None, types.SimpleNamespace(QApplication=app)


class EscapeAfterDragTest(unittest.TestCase):
    def _press_escape(self, watched, focus, dock):
        selection = _Selection()
        doc = types.SimpleNamespace(getInEdit=lambda: None)
        gui = sys.modules['FoamGui']
        with mock.patch.object(toolmode, '_qt', lambda: _qt(focus)), \
                mock.patch.object(options_host, '_find', lambda: dock), \
                mock.patch.object(gui, 'Selection', selection, create=True), \
                mock.patch.object(gui, 'activeDocument', lambda: doc, create=True), \
                mock.patch.object(gui, 'Control', types.SimpleNamespace(activeDialog=lambda: None), create=True):
            taken = toolmode._clear_selection_escape(watched, FakeKey())
        return taken, selection.cleared

    def test_esc_in_the_box_with_the_options_form_open_is_left_to_the_form(self):
        _gl, box = _view_and_box()
        taken, cleared = self._press_escape(box, box, FakeDock(visible=True))
        self.assertFalse(taken)  # the box's own Esc (pill.escape -> the form's escape) closes the tool
        self.assertEqual(cleared, 0)  # the target stays: no empty click, no commit

    def test_esc_in_the_view_with_the_form_open_keeps_the_target(self):
        gl, _box = _view_and_box()
        taken, cleared = self._press_escape(gl, gl, FakeDock(visible=True))
        self.assertFalse(taken)
        self.assertEqual(cleared, 0)

    def test_esc_in_the_view_with_nothing_open_still_clears_the_selection(self):  # BUG-3615 kept
        gl, _box = _view_and_box()
        self.assertEqual(self._press_escape(gl, gl, None), (True, 1))
        self.assertEqual(self._press_escape(gl, gl, FakeDock(visible=False)), (True, 1))

    def test_the_rule_leaves_esc_to_an_open_form(self):
        base = dict(escape=True, modifiers=False, in_view=True, popup=False, modal=False, task_open=False,
                    editing=False, draft_running=False, selected=True)
        self.assertTrue(toolmode.escape_clears_selection(**base))
        self.assertFalse(toolmode.escape_clears_selection(**base, options_open=True))

    def test_the_forms_own_filter_leaves_the_box_to_its_own_esc(self):
        # Why toolmode must decline: the form's filter leaves a text field outside the form alone, so the box's
        # key filter (FloatingDimensionPill._key_event -> escape -> the form's _foamcad_escape) is what closes it.
        self.assertFalse(options_host.should_cancel_on_escape(
            dock_visible=True, armed=False, modal=False, popup=False, editing=False,
            focus_is_text=True, focus_in_dock=False))


if __name__ == '__main__':
    unittest.main()
