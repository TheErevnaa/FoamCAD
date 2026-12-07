"""Pill closure removes the filter from the actual fallback MDI canvas."""

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.manipulator import FloatingDimensionPill


class _Canvas:
    def __init__(self):
        self.removed = []

    def removeEventFilter(self, event_filter):
        self.removed.append(event_filter)


class _Filter:
    def __init__(self):
        self.deleted = False

    def deleteLater(self):
        self.deleted = True


class _Widget:
    def __init__(self):
        self.hidden = False
        self.deleted = False

    def hide(self):
        self.hidden = True

    def deleteLater(self):
        self.deleted = True


class _PositionWidget:
    def __init__(self, parent):
        self.parent = parent
        self.position = None

    def isVisible(self):
        return True

    def parentWidget(self):
        return self.parent

    def width(self):
        return 100

    def height(self):
        return 40

    def move(self, x, y):
        self.position = (x, y)


class PillCleanupTests(unittest.TestCase):
    def test_close_removes_filter_from_stored_canvas_without_viewer_api(self):
        pill = FloatingDimensionPill.__new__(FloatingDimensionPill)
        canvas, event_filter, widget = _Canvas(), _Filter(), _Widget()
        pill.view = object()  # Native View3DViewerPy has no getGLWidget().
        pill._viewport_widget = [canvas]
        pill._viewport_filter = event_filter
        pill.widget = widget
        pill.close()
        self.assertEqual(canvas.removed, [event_filter])
        self.assertTrue(event_filter.deleted)
        self.assertTrue(widget.hidden)
        self.assertTrue(widget.deleted)
        self.assertIsNone(pill._viewport_filter)
        self.assertIsNone(pill._viewport_widget)
        pill.close()  # Closing twice must not touch the retired canvas.
        self.assertEqual(canvas.removed, [event_filter])

    def test_coin_physical_bottom_left_maps_to_qt_logical_top_left(self):
        pill = FloatingDimensionPill.__new__(FloatingDimensionPill)
        parent = type('Canvas', (), {
            'width': lambda self: 800,
            'height': lambda self: 600,
            'devicePixelRatioF': lambda self: 1.5,
        })()
        pill.widget = _PositionWidget(parent)
        pill.view = type('View', (), {
            'getPointOnScreen': lambda self, x, y, z: (600, 300),
        })()
        pill.update_position((0, 0, 0))
        # Anchor (400, 399) in Qt logical pixels; the pill sits above and
        # right of it, clear of the face it drives.
        height = pill.widget.height()
        self.assertEqual(pill.widget.position, (440, 399 - height - 40))

    def test_one_escape_restores_text_and_closes(self):
        class Edit:
            text_value = '12'
            def text(self): return self.text_value
            def setText(self, value): self.text_value = value
            def selectAll(self): pass
        closed = []
        pill = FloatingDimensionPill.__new__(FloatingDimensionPill)
        pill.line_edit = Edit()
        pill.widget = None
        pill._camera_timer = None
        pill.initial_value = 0.0
        pill.owner = None
        pill.dock = type('Dock', (), {
            '_foamcad_fields': {},
            '_foamcad_request_preview': lambda self: None,
            '_foamcad_close': lambda self: closed.append(True),
        })()
        # TI-A-29: a single Esc reverts the typed text and cancels the tool.
        pill.revert_or_cancel()
        self.assertEqual(pill.line_edit.text(), '0')
        self.assertEqual(closed, [True])


if __name__ == '__main__':
    unittest.main()
