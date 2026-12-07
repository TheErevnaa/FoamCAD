# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 11: BUG-4439 (ribbon tick ReferenceError at app_quit), BUG-4440 (Restore Selected's file
dialog opened in build/release/bin) and BUG-4442 (popups missing from MCP screenshots). Plain CPython: the functions
are read from the sources and run on stubs.
"""
import ast
import os
import re
import tempfile
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
SRC = MODULE.parents[2]


def source(relative):
    return (MODULE / relative).read_text(encoding="utf-8")


def function(relative, name, namespace):
    """Exec the top-level function *name* of *relative* into *namespace* and return it."""
    tree = ast.parse(source(relative))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), relative, "exec"), namespace)
    return namespace[name]


def body(relative, name):
    text = source(relative)
    node = next(n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(text, node)


class _Deleted:
    """A Base::PyObjectBase wrapper whose C++ object is gone: every attribute raises ReferenceError."""

    def __getattr__(self, name):
        raise ReferenceError("This object is already deleted most likely through closing a document.")


class TestBug4439ActiveViewOfClosedDocument(unittest.TestCase):
    def active_view(self, gui_doc):
        return function("Gui/commands_views.py", "active_view",
                        {"FoamGui": types.SimpleNamespace(ActiveDocument=gui_doc)})()

    def test_a_deleted_document_has_no_view_instead_of_raising(self):
        self.assertIsNone(self.active_view(_Deleted()))

    def test_a_deleted_view_has_no_view(self):
        self.assertIsNone(self.active_view(types.SimpleNamespace(ActiveView=_Deleted())))

    def test_a_live_view_is_returned(self):
        view = types.SimpleNamespace(getCamera=lambda: "")
        self.assertIs(self.active_view(types.SimpleNamespace(ActiveView=view)), view)
        self.assertIsNone(self.active_view(None))


class TestBug4439SyncStopsAtClose(unittest.TestCase):
    def stop_sync(self, dock):
        self.released = []
        return function("Gui/ribbon.py", "stop_sync", {"_SHELL": [dock], "_gate_release": self.released.append})

    def test_stop_sync_stops_the_dock_timer(self):
        stopped = []
        dock = types.SimpleNamespace(_foamcad_sync=types.SimpleNamespace(stop=lambda: stopped.append(1)))
        self.stop_sync(dock)()
        self.assertEqual(stopped, [1])
        self.assertEqual(self.released, [dock._foamcad_sync])  # BUG-2525: the idle gate lets go of it too

    def test_stop_sync_without_a_ribbon_or_with_a_deleted_timer_is_quiet(self):
        self.stop_sync(None)()

        def gone():
            raise RuntimeError("Internal C++ object (PySide6.QtCore.QTimer) already deleted.")
        self.stop_sync(types.SimpleNamespace(_foamcad_sync=types.SimpleNamespace(stop=gone)))()

    def test_install_ribbon_stops_the_tick_when_the_window_closes_or_the_app_quits(self):
        install = body("Gui/ribbon.py", "install_ribbon")
        self.assertIn('QtCore.SIGNAL("mainWindowClosed()"), stop_sync)', install)
        self.assertIn("aboutToQuit.connect(stop_sync)", install)

    def test_app_quit_stops_the_tick_before_closing_documents(self):
        quit_body = body("Gui/agent_session.py", "quit")
        self.assertLess(quit_body.index("stop_sync()"), quit_body.index("close_document(name)"))


class TestBug4439SetActiveDocumentOnTheModules(unittest.TestCase):
    """The root: Gui::Application::setActiveDocument ran `App.setActiveDocument(..)` / `Gui.ActiveDocument=..` by name
    in __main__; a console `import App` rebinds App, the script failed, and FoamGui.ActiveDocument kept the closed
    document's deleted wrapper that the ribbon tick then read."""

    def setUp(self):
        text = (SRC / "src" / "Gui" / "Application.cpp").read_text(encoding="utf-8")
        start = text.index("void Application::setActiveDocument(Gui::Document* pcDocument)")
        self.function = text[start:text.index("\n}\n", start)]

    def test_no_script_through_main_names(self):
        self.assertNotIn("runString", self.function)  # the App./Gui. text left is the macro comment only
        self.assertNotIn("Interpreter()", self.function)

    def test_sets_the_attributes_on_foamapp_and_foamgui(self):
        for module in ("FoamApp", "FoamGui"):
            self.assertRegex(self.function, r'Py::Module\("%s"\)\.setAttr\(std::string\("ActiveDocument"\)' % module)
        self.assertIn("App::GetApplication().setActiveDocument(", self.function)

    def test_the_failure_mode_the_old_script_had(self):
        main = {"App": types.ModuleType("App")}  # what `import App` binds: a namespace package, no setActiveDocument
        with self.assertRaises(AttributeError):
            exec('App.setActiveDocument("")\nApp.ActiveDocument=None', main)


class TestBug4440DialogStartFolder(unittest.TestCase):
    def test_first_folder_skips_empty_and_missing_folders(self):
        first_folder = function("Gui/options_host.py", "first_folder", {})
        with tempfile.TemporaryDirectory() as there:
            missing = os.path.join(there, "missing")
            self.assertEqual(first_folder(("", None, missing, there), os.path.isdir), there)
            self.assertEqual(first_folder(("", missing), os.path.isdir), "")

    def default(self, last_used, documents, home):
        params = types.SimpleNamespace(GetString=lambda name, default: last_used if name == "FileOpenSavePath" else default)
        foam_app = types.SimpleNamespace(ParamGet=lambda path: params, ConfigGet=lambda key: home if key == "UserHomePath" else "")
        paths = types.SimpleNamespace(writableLocation=lambda location: documents,
                                      StandardLocation=types.SimpleNamespace(DocumentsLocation=1))
        namespace = {"FoamApp": foam_app, "_qt": lambda: (types.SimpleNamespace(QStandardPaths=paths), None, None)}
        function("Gui/options_host.py", "first_folder", namespace)
        return function("Gui/options_host.py", "default_dialog_folder", namespace)()

    def test_last_used_then_documents_then_home(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b, tempfile.TemporaryDirectory() as c:
            self.assertEqual(self.default(a, b, c), a)
            self.assertEqual(self.default("", b, c), b)
            self.assertEqual(self.default(os.path.join(a, "gone"), "", c), c)

    def test_never_the_working_directory(self):
        cwd = os.getcwd()
        self.assertNotEqual(self.default("", "", ""), "")  # falls back to ~, not "" (which Qt reads as the CWD)
        with tempfile.TemporaryDirectory() as documents:
            self.assertNotEqual(self.default("", documents, ""), cwd)

    def test_file_dialog_falls_back_to_the_default_folder(self):
        self.assertRegex(body("Gui/options_host.py", "file_dialog"),
                         re.escape("start = dialog_folder(key) or default_dialog_folder()"))


class _Widget:
    def __init__(self, cls, name="", title="", visible=True):
        self.cls, self.name, self.title, self.visible = cls, name, title, visible

    def metaObject(self):
        return types.SimpleNamespace(className=lambda: self.cls)

    def objectName(self):
        return self.name

    def windowTitle(self):
        return self.title

    def isVisible(self):
        return self.visible


class TestBug4442PopupsInScreenshots(unittest.TestCase):
    def popups_left_out(self, overlays, children):
        window = types.SimpleNamespace(findChildren=lambda _cls: children)
        namespace = {"Any": object, "_overlays": lambda _window: overlays,
                     "_qt": lambda: (None, None, None, types.SimpleNamespace(QListWidget=object))}
        return function("Gui/input_tools.py", "popups_left_out", namespace)(window)

    def test_the_scene_capture_names_the_visible_popups_it_leaves_out(self):
        menu = _Widget("QMenu", "FoamCADContextMenu")
        tips = _Widget("Gui::CallTipsList")
        hidden = _Widget("Gui::CallTipsList", visible=False)
        other = _Widget("QListWidget")
        self.assertEqual(self.popups_left_out([menu], [tips, hidden, other]),
                         ["QMenu FoamCADContextMenu", "Gui::CallTipsList"])
        self.assertEqual(self.popups_left_out([], [hidden]), [])

    def test_ui_state_and_view_capture_window_paint_the_same_overlays(self):
        self.assertIn("paint_overlays(image, window)", body("Gui/input_tools.py", "_screenshot"))
        capture = body("Gui/agent_session.py", "capture_view")
        window_branch = capture[capture.index("image = _grab_window(view)"):]
        self.assertLess(window_branch.index("paint_overlays(image"), window_branch.index('image.save(args["path"]'))

    def test_the_scene_only_reply_says_what_it_left_out(self):
        capture = body("Gui/agent_session.py", "capture_view")
        self.assertIn("left_out = popups_left_out(FoamGui.getMainWindow())", capture)
        self.assertIn('"popups_left_out": left_out', capture)
        self.assertIn("popups_left_out", source("foamcad/agent/mcp.py"))


if __name__ == "__main__":
    unittest.main()
