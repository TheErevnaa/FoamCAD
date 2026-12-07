"""Selection gestures must never interpret tree, ribbon or editor clicks."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import input_context
from Gui.input_context import is_model_viewport, is_text_input


class Widget:
    def __init__(self, kind, parent=None):
        self.kind, self.parent = kind, parent

    def inherits(self, kind):
        return self.kind == kind

    def parentWidget(self):
        return self.parent


class InputBoundaryTests(unittest.TestCase):
    def test_only_native_render_surface_accepts_gestures(self):
        viewer = Widget('Gui::View3DInventorViewer')
        self.assertTrue(is_model_viewport(Widget('QOpenGLWidget', viewer)))
        for kind in ('QTreeWidget', 'QToolButton', 'QLineEdit', 'QWidget'):
            self.assertFalse(is_model_viewport(Widget(kind, viewer)))
        self.assertFalse(is_model_viewport(Widget('QOpenGLWidget')))
        self.assertFalse(is_model_viewport(None))

    def test_numeric_editor_children_are_text_input(self):
        self.assertTrue(is_text_input(Widget('QWidget', Widget('QAbstractSpinBox'))))
        self.assertFalse(is_text_input(Widget('QToolButton')))


class NativeMenuReturnTests(unittest.TestCase):
    """PLAN-016 5.1: the stock 3D menu offers the way back to FoamCAD's menu."""

    def test_entry_only_on_a_viewport_popup_while_foamcad_menu_is_off(self):
        offer = input_context.offer_foamcad_menu
        self.assertTrue(offer(False, True, False))
        self.assertFalse(offer(True, True, False))     # FoamCAD's menu is on: no stock popup
        self.assertFalse(offer(False, False, False))   # a ribbon or tree popup
        self.assertFalse(offer(False, True, True))     # already added to this popup

    def test_pointer_help_documents_selection_rules(self):
        original = (input_context.viewport_context_actions_enabled, input_context.navigation_style)
        input_context.viewport_context_actions_enabled = lambda: True
        input_context.navigation_style = lambda: "CAD"
        try:
            text = input_context.pointer_help_text()
        finally:
            input_context.viewport_context_actions_enabled, input_context.navigation_style = original
        for fragment in ("Shift+LMB adds", "Ctrl+LMB toggles", "outside the selection",
                         "Sketcher menu by design", "Use FoamCAD menu"):
            self.assertIn(fragment, text)


if __name__ == '__main__':
    unittest.main()
