# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 7 lane AR: the Low rows BUG-4104/4106/4107/4108/4110/4113/4116/4117/4121. Plain CPython."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.agent.app_endpoint import AppEndpoint  # noqa: E402
from foamcad.cad import handlers  # noqa: E402
from foamcad.facade import messages, params  # noqa: E402
from foamcad.query import read_models  # noqa: E402
from Gui import result_text, toolmode  # noqa: E402


class SceneRoot(unittest.TestCase):
    """BUG-4104: with a Drawing page current the preview still finds the document's 3D view."""

    def _gui(self, active, views):
        doc = types.SimpleNamespace(activeView=lambda: active, mdiViewsOfType=lambda kind: views)
        return types.SimpleNamespace(activeDocument=lambda: doc)

    def test_a_page_current_uses_the_3d_view(self):
        from Gui import preview

        page = types.SimpleNamespace()  # a page view has no getSceneGraph
        view = types.SimpleNamespace(getSceneGraph=lambda: "root")
        self.assertEqual(preview.scene_root(self._gui(page, [view])), "root")

    def test_no_3d_view_is_refused_with_words(self):
        from Gui import preview

        with self.assertRaises(RuntimeError) as caught:
            preview.scene_root(self._gui(types.SimpleNamespace(), []))
        self.assertIn("no 3D view", str(caught.exception))

    def test_no_direct_active_view_scene_graph_left(self):
        source = (MODULE / "Gui" / "preview.py").read_text(encoding="utf-8")
        self.assertNotIn("activeView().getSceneGraph()", source)


class KeepOpenText(unittest.TestCase):
    """BUG-4106: a kept-open tool's success line is not followed by refusal wording."""

    def test_no_not_applied_under_the_success_line(self):
        shown = result_text.after_commit(("shell", "Shell: done", 1.0), "shell",
                                         "Not applied: The opening leaves the wall in 2 separate pieces", True, 1.5)
        self.assertTrue(shown.startswith("Shell: done"), shown)
        self.assertNotIn("Not applied", shown)
        self.assertNotIn("On the result:", shown)


class EdgeVertexInspect(unittest.TestCase):
    """BUG-4107: an edge or vertex pick is measured, not refused as not_found."""

    def _shape(self):
        Line = type("Line", (), {})
        edge = types.SimpleNamespace(Curve=Line(), Length=12.5)
        vertex = types.SimpleNamespace(X=1.0, Y=2.0, Z=3.0)
        return types.SimpleNamespace(Edges=[edge], Vertexes=[vertex])

    def test_edge_row(self):
        self.assertEqual(read_models._edge_or_vertex_row(self._shape(), "Edge1"),
                         {"reference": "Edge1", "curve_type": "Line", "length_mm": 12.5})

    def test_vertex_row(self):
        self.assertEqual(read_models._edge_or_vertex_row(self._shape(), "Vertex1"),
                         {"reference": "Vertex1", "point_mm": [1.0, 2.0, 3.0]})

    def test_out_of_range_and_faces_are_not_rows(self):
        for name in ("Edge2", "Vertex0", "Face1", "Edgex"):
            self.assertIsNone(read_models._edge_or_vertex_row(self._shape(), name), name)

    def test_follow_selection_is_quiet(self):
        source = (MODULE / "Gui" / "panel_query.py").read_text(encoding="utf-8")
        self.assertIn("_fill_from_selection(dock, followed=True)", source)
        ask = (MODULE / "Gui" / "commands_query.py").read_text(encoding="utf-8")
        self.assertIn("followed: bool = False", ask)


class ThickenRearm(unittest.TestCase):
    """BUG-4108: Thicken has no TOOL_MODES row, so a re-arm found no mode and closed the tool."""

    def test_thicken_resolves_a_mode(self):
        self.assertIsNone(toolmode.mode_for("FoamCAD_SurfaceThicken"))
        self.assertIsNotNone(toolmode.mode_for_command("FoamCAD_SurfaceThicken"))

    def test_unknown_command_has_none(self):
        self.assertIsNone(toolmode.mode_for_command("FoamCAD_NoSuchCommand", buttons=[]))
        self.assertIsNone(toolmode.mode_for_command(""))

    def test_rearm_uses_it(self):
        source = (MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        self.assertIn("lifecycle.armed() or lifecycle.mode_for_command(rerun_command)", source)
        self.assertIn("rerun_command = opening or \"FoamCAD_\" + str(tool_id or \"\")", source)
        self.assertNotIn("lifecycle.mode_for(opening)", source)


class Box:
    def __init__(self, *b):
        self.XMin, self.YMin, self.ZMin, self.XMax, self.YMax, self.ZMax = b
        self.DiagonalLength = sum((b[3 + i] - b[i]) ** 2 for i in range(3)) ** 0.5


class _Face:
    def __init__(self):
        self.Surface = type("BSplineSurface", (), {})()
        self.tessellated = 0
        self.box = Box(0, 0, 0, 1, 1, 1)

    def optimalBoundingBox(self, *_a):
        return self.box

    def copy(self, *_a):
        return self

    @property
    def BoundBox(self):
        return self.box

    def tessellate(self, _deflection):
        self.tessellated += 1
        P = types.SimpleNamespace
        return [P(x=0, y=0, z=0), P(x=1, y=1, z=1)], []


class SharedFitBudget(unittest.TestCase):
    """BUG-4110: a camera fit over many objects shares one tessellation budget (it held the GUI 5 s)."""

    def test_expired_deadline_skips_tessellation(self):
        faces = [_Face() for _ in range(3)]
        shape = types.SimpleNamespace(Faces=faces, BoundBox=Box(0, 0, 0, 1, 1, 1))
        handlers._clamp_to_trimmed(shape, Box(0, 0, 0, 1, 1, 1), time.perf_counter() - 1.0)
        self.assertEqual([f.tessellated for f in faces], [0, 0, 0])

    def test_world_bounds_does_not_tessellate(self):
        # BUG-4268 supersedes the shared budget here: a camera fit reads the display mesh (`view_box`), never
        # the inspection box with its fresh tessellation
        source = (MODULE / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        self.assertIn("box.add(view_box(shape))", source)


class _SteppedHost:
    """A GUI host whose open runs in slices: two looks report running, the third done."""

    def __init__(self):
        self.docs, self.looks, self.blocking = {}, 0, 0

    def documents(self):
        return [{"document": n, "file_path": p, "active": True, "session_id": ""} for n, p in self.docs.items()]

    def start_session(self, name):
        return "sid-" + name

    def open_document(self, path):
        self.blocking += 1
        self.docs[Path(path).stem] = path
        return Path(path).stem

    def begin_open(self, path):
        return types.SimpleNamespace(path=path)

    def open_state(self, opening):
        self.looks += 1
        if self.looks < 3:
            return "running", "", ""
        self.docs[Path(opening.path).stem] = opening.path
        return "done", Path(opening.path).stem, ""


class SteppedAgentOpen(unittest.TestCase):
    """BUG-4110: the agent open runs in slices off the GUI thread, as File > Open does."""

    def _open(self, host, path, on_thread):
        endpoint = AppEndpoint(host)
        message = {"type": "app", "method": "open", "args": {"path": path}}
        if not on_thread:
            return endpoint.handle_message(message)
        out = {}
        worker = threading.Thread(target=lambda: out.update(reply=endpoint.handle_message(message)))
        worker.start()
        worker.join(10)
        return out["reply"]

    def test_off_the_gui_thread_it_steps_and_waits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "big.foamcad")
            Path(path).write_bytes(b"x")
            host = _SteppedHost()
            reply = self._open(host, path, True)
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["result"]["document"], "big")
            self.assertEqual((host.looks, host.blocking), (3, 0))

    def test_on_the_main_thread_the_blocking_open_stays(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "small.foamcad")
            Path(path).write_bytes(b"x")
            host = _SteppedHost()
            reply = self._open(host, path, False)
            self.assertTrue(reply["ok"], reply)
            self.assertEqual((host.looks, host.blocking), (0, 1))

    def test_a_failed_stepped_open_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "bad.foamcad")
            Path(path).write_bytes(b"x")
            host = _SteppedHost()
            host.open_state = lambda opening: ("failed", "", "not a document")
            reply = self._open(host, path, True)
            self.assertFalse(reply["ok"], reply)
            self.assertIn("not a document", str(reply))


class HorizontalRefusal(unittest.TestCase):
    """BUG-4113: Horizontal on a vertical line says why in the status bar, not only in the notification area."""

    def test_status_bar_message(self):
        source = (MODULE.parents[1] / "Mod" / "Sketcher" / "Gui" / "CommandConstraints.cpp").read_text(
            encoding="utf-8")
        self.assertIn("static void refuseHorVer(", source)
        # BUG-4135: through FoamCAD's prompt zone (statusbar.REFUSAL_PROPERTY), which keeps the whole sentence
        self.assertIn('window->setProperty("foamcadRefusal", text)', source)
        self.assertGreaterEqual(source.count("refuseHorVer("), 4)

    def test_refusal_gets_the_room_it_needs(self):
        """BUG-4135: an error notice hides the chips beside the prompt zone until its sentence fits, and the next
        notice or the timeout shows them again."""
        source = (MODULE / "Gui" / "statusbar.py").read_text(encoding="utf-8")
        notify = source[source.index("def notify("):source.index("def end_notice(")]
        self.assertLess(notify.index("_give_back_room()"), notify.index("_make_room(body, prompt"))
        self.assertLess(notify.index("_make_room(body, prompt"), notify.index("prompt.setText(plain_message(text))"))
        self.assertIn("# BUG-4384/4388", notify)  # errors and warnings (refusals); M7: plain messages too
        self.assertIn("D-B052-5", notify)
        self.assertEqual(notify.count("_give_back_room()"), 2)  # the next notice, and the timeout's restore


class FailureWording(unittest.TestCase):
    """BUG-4117: a failed recompute is said once, without "rolled back" or the preview's name."""

    def test_unchanged_sentence_once(self):
        text = params.add_next_action("Shell001 failed to recompute. The previous revision is preserved.")
        self.assertEqual(messages.user_text(text).lower().count("the model is unchanged"), 1)
        self.assertIn("Next, reduce the size or change the selection and retry.", text)

    def test_preview_name_scrubbed(self):
        shown = messages.user_text("Preview#Shell001 failed to recompute")
        self.assertNotIn("Preview#", shown)
        self.assertIn("Shell001", shown)
        self.assertNotIn("#", messages.user_text("FoamCADPreview12#Pad failed"))

    def test_console_line_has_no_status_word(self):
        source = (MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("line if line.startswith(name) else name + ': ' + line", source)


class GuiChecksImportQtTest(unittest.TestCase):
    """BUG-4121: the PySide shim has no QtTest; GUI checks import it from PySide6."""

    def test_no_qttest_from_the_shim(self):
        offenders = [path.name for path in (MODULE / "Test").glob("*_check.py")
                     if "from PySide import" in (text := path.read_text(encoding="utf-8", errors="replace"))
                     and any("QtTest" in line for line in text.splitlines() if line.startswith("from PySide import"))]
        self.assertEqual(offenders, [])



class PerspectiveButtonFollowsCamera(unittest.TestCase):
    """BUG-3654: a camera change raises no signal the ribbon follows, so both camera routes refresh it."""

    def test_ribbon_camera_commands_refresh(self):
        source = (MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        start = source.index('if action in ("Std_PerspectiveCamera", "Std_OrthographicCamera"):')
        block = source[start:source.index("return result", start)]
        self.assertIn("FoamGui.runCommand(action, 1)", block)
        self.assertIn("after_command()", block)

    def test_view_set_projection_refreshes(self):
        source = (MODULE / "Gui" / "view_tools.py").read_text(encoding="utf-8")
        start = source.index("view.setCameraType(PROJECTIONS[")
        self.assertIn("after_command()", source[start:start + 300])


if __name__ == "__main__":
    unittest.main()
