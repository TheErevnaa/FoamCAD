"""BUG-4350: after the Section dock was closed with X the clip stayed on, and view_section enabled=false did not clear
it (R13-B: only closing and reopening the document did). The clip was removed from the *active* view's graph; with
another view active (the document's spreadsheet, a drawing page: no scene graph) nothing was removed but the panel
dropped its clip, so nothing could clear it any more. The clip is now removed from the graph it was put in, and
closing the dock clears the section.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
                                     PrintError=lambda *a: None, PrintLog=lambda *a: None)
_APP.ActiveDocument = None
_APP.Version = lambda: ("1", "0", "0")
_GUI = types.ModuleType("FoamGui")
_GUI.Selection = types.SimpleNamespace(getSelection=lambda: [])
_GUI.addCommand = lambda *a: None
_GUI.getMainWindow = lambda: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from Gui import panel  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Graph:
    def __init__(self, *nodes):
        self.nodes = list(nodes)

    def removeChild(self, node):  # noqa: N802 - Coin API
        self.nodes.remove(node)


class _Box:
    def __init__(self, checked):
        self.checked = checked

    def isChecked(self):  # noqa: N802 - Qt API
        return self.checked

    def blockSignals(self, _on):  # noqa: N802 - Qt API
        pass

    def setChecked(self, on):  # noqa: N802 - Qt API
        self.checked = on


class SectionClose(unittest.TestCase):
    def dock(self, graph, clip, caps):
        return types.SimpleNamespace(_foamcad_enabled=_Box(True), _foamcad_clip=clip, _foamcad_clip_graph=graph,
                                     _foamcad_cap_nodes=list(caps), _foamcad_sensor=None,
                                     _foamcad_status=types.SimpleNamespace(setText=lambda _t: None))

    def test_clear_removes_the_clip_from_its_view_while_another_view_is_active(self):
        clip, cap, other = object(), object(), object()
        graph = _Graph(cap, clip, other)
        dock = self.dock(graph, clip, [cap])
        with mock.patch.object(panel, "_scene_graph", lambda: None):   # the spreadsheet / page is active
            panel._clear_section(dock)
        self.assertEqual(graph.nodes, [other])                          # was: [cap, clip, other], clip forgotten
        self.assertIsNone(dock._foamcad_clip)
        self.assertIsNone(dock._foamcad_clip_graph)
        self.assertFalse(dock._foamcad_enabled.checked)

    def test_a_clip_from_before_the_graph_was_recorded_uses_the_active_view(self):
        clip = object()
        graph = _Graph(clip)
        dock = self.dock(None, clip, [])
        with mock.patch.object(panel, "_scene_graph", lambda: graph):
            panel._clear_section(dock)
        self.assertEqual(graph.nodes, [])

    def test_closing_the_dock_clears_the_section_and_the_caps_follow_the_clip_graph(self):
        source = Path(panel.__file__).read_text(encoding="utf-8")
        body = source[source.index("def show_section_panel("):source.index("def _set_section_reference(")]
        self.assertIn("QtCore.QEvent.Close", body)
        self.assertIn("installEventFilter", body)
        apply = source[source.index("def _apply_section("):source.index("def _scene_box(")]
        self.assertIn("dock._foamcad_clip_graph = graph", apply)
        done = source[source.index("def _section_drag_done("):source.index("def _remove_section_caps(")]
        self.assertIn("_section_graph(dock)", done)


if __name__ == "__main__":
    unittest.main()
