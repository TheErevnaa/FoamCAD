# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4534 (plain CPython): the BUG-4506 release of a closing view's shadow maps never ran. A view's viewport
reached Python as a plain QWidget (PySide types a wrapper by the modules loaded when it is made, and nothing had
imported QtOpenGLWidgets), so ``viewport.isValid()`` raised AttributeError, caught as "freeing shadow maps failed",
on every closed view (B392 run4 on ERE-3: 939 times in 69 rounds; run3 on the lead PC: 310) and each kept its shadow
maps. The scene display now imports QtOpenGLWidgets when it installs, before any view, and again before release."""
import ast
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui.scene_fx import shadows  # noqa: E402


def _calls(func_node):
    return [n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            for n in ast.walk(func_node) if isinstance(n, ast.Call)]


def _function(path, name):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


class LoadOrder(unittest.TestCase):
    def test_install_loads_the_type_before_the_rig(self):
        calls = _calls(_function(ROOT / "Gui" / "scene_fx" / "__init__.py", "install"))
        self.assertIn("load_gl_widget_type", calls)
        self.assertLess(calls.index("load_gl_widget_type"), calls.index("install"))

    def test_release_loads_the_type_before_reading_the_viewport(self):
        calls = _calls(_function(ROOT / "Gui" / "scene_fx" / "shadows.py", "release"))
        self.assertLess(calls.index("load_gl_widget_type"), calls.index("viewport"))

    def test_load_without_qt_is_harmless(self):
        shadows.load_gl_widget_type()  # no exception with or without PySide6


PROBE = textwrap.dedent("""
    import sys
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication([])
    from PySide6.QtUiTools import QUiLoader
    before = QUiLoader().createWidget("QOpenGLWidget")  # made in C++, like the 3D view's viewport
    sys.path.insert(0, sys.argv[1])
    from Gui.scene_fx import shadows
    shadows.load_gl_widget_type()
    view = QtWidgets.QGraphicsView()
    view.setViewport(QUiLoader().createWidget("QOpenGLWidget"))
    print(hasattr(before, "isValid"), hasattr(view.viewport(), "isValid"))
""")


class ViewportType(unittest.TestCase):
    def test_a_cpp_made_gl_viewport_is_typed_after_the_load(self):
        try:
            import PySide6.QtUiTools  # noqa: F401
        except ImportError:
            self.skipTest("PySide6 not available")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        out = subprocess.run([sys.executable, "-c", PROBE, str(ROOT)], capture_output=True, text=True, env=env,
                             check=False)
        last = (out.stdout.strip().splitlines() or [""])[-1]
        # red before the fix: "False False" (the BUG-4534 failure); the load types the viewport as QOpenGLWidget
        self.assertEqual(last, "False True", out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
