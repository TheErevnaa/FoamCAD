# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4482: gui_block_by_tool_check reads the pavilion STEP file in a FoamCADCmd child, not on the GUI thread.

R29 part B (ERE-3, build 18aa327e2a): every sweep session had a 7 s GUI-thread stall (hang dump: ShapeFix inside
`Part.read`) and a 2 s one (the 2172-face CenterOfMass search) at its first pavilion fixture. The product's own STEP
import already runs in the pool (open_router, DOC.IMPORT.STEP); this was the check's fixture. The child now reads the
STEP, finds the top face and writes a binary BREP; the GUI thread reads only that (0.15-0.3 s, probe in lane-f
FIXES.md). Plain CPython: the helper and the child script are taken from the check's source.
"""
import ast
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _module_stubs import patch_modules  # noqa: E402

_PATH = Path(__file__).resolve().parent / "gui_block_by_tool_check.py"
_TREE = ast.parse(_PATH.read_text(encoding="utf-8"))


def _namespace():
    """PAVILION_CHILD and read_pavilion_off_thread, executed alone (the check's module runs its main on import)."""
    keep = [n for n in _TREE.body if (isinstance(n, ast.FunctionDef) and n.name == "read_pavilion_off_thread")
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "PAVILION_CHILD" for t in n.targets))]
    ns = {"json": json, "os": os, "subprocess": subprocess}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(_PATH), "exec"), ns)  # noqa: S102 - our own source
    return ns


def _function(name):
    return next(n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name)


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Face:
    def __init__(self, z):
        self.CenterOfMass = _Vec(0.0, 0.0, z)
        self.ParameterRange = (0.0, 2.0, 0.0, 4.0)

    def valueAt(self, u, v):
        return _Vec(u, v, self.CenterOfMass.z)


class _Shape:
    def __init__(self, zs):
        self.Faces = [_Face(z) for z in zs]

    def exportBinary(self, path):
        with open(path, "wb") as handle:
            handle.write(b"bin")


class ChildScript(unittest.TestCase):
    def test_child_reads_the_step_finds_the_top_face_and_writes_a_binary_brep(self):
        ns = _namespace()
        part = types.ModuleType("Part")
        read = []
        part.read = lambda path: read.append(path) or _Shape([1.0, 9.0, 3.0])
        with tempfile.TemporaryDirectory() as tmp, patch_modules({"Part": part}), \
                mock.patch.dict(os.environ, {"FOAMCAD_BLOCK_STEP_IN": "pav.step",
                                             "FOAMCAD_BLOCK_STEP_OUT": os.path.join(tmp, "p.bin")}):
            exec(compile(ns["PAVILION_CHILD"], "blockcheck_pavilion_read.py", "exec"), {})  # noqa: S102
            with open(os.path.join(tmp, "p.bin.json"), encoding="utf-8") as handle:
                info = json.load(handle)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "p.bin")))
        self.assertEqual(read, ["pav.step"])
        self.assertEqual(info, {"top": 2, "point": [1.0, 2.0, 9.0], "faces": 3})   # Face2 is the highest
        self.assertNotIn("__main__", ns["PAVILION_CHILD"])   # FoamCADCmd runs it as a module named after the file


class _Proc:
    """A child that ends after `polls` looks and writes what the real one writes (or nothing)."""

    def __init__(self, cmd, env, polls=3, code=0, write=True, **_kw):
        self.cmd, self.env, self.left, self.code, self.write = cmd, env, polls, code, write
        self.returncode = None

    def poll(self):
        if self.left > 0:
            self.left -= 1
            return None
        if self.returncode is None and self.write:
            out = self.env["FOAMCAD_BLOCK_STEP_OUT"]
            with open(out, "wb") as handle:
                handle.write(b"bin")
            with open(out + ".json", "w", encoding="utf-8") as handle:
                json.dump({"top": 4, "point": [1, 2, 3061.5], "faces": 2172}, handle)
        self.returncode = self.code
        return self.code


class OffThreadRead(unittest.TestCase):
    def setUp(self):
        self.ns = _namespace()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.turns = 0

    def wait(self, done, limit=100):
        while limit and not done():   # each look is one GUI turn of the check's pump
            self.turns += 1
            limit -= 1

    def test_the_gui_pumps_while_the_child_reads(self):
        procs = []
        popen = lambda cmd, **kw: procs.append(_Proc(cmd, **kw)) or procs[-1]  # noqa: E731
        brep, top, point = self.ns["read_pavilion_off_thread"]("pav.step", "FoamCADCmd.exe", self.tmp.name,
                                                               self.wait, popen=popen)
        self.assertEqual(self.turns, 3)
        self.assertEqual((brep, top, point), (os.path.join(self.tmp.name, "pavilion.bin"), 4, (1.0, 2.0, 3061.5)))
        cmd = procs[0].cmd
        self.assertEqual(cmd[0], "FoamCADCmd.exe")
        self.assertTrue(os.path.isfile(cmd[1]))
        self.assertEqual(procs[0].env["FOAMCAD_BLOCK_STEP_IN"], "pav.step")

    def test_a_failed_child_says_why(self):
        def popen(cmd, stdout=None, **kw):
            stdout.write(b"Traceback: no such file pav.step")
            return _Proc(cmd, polls=0, code=1, write=False, **kw)

        with self.assertRaises(RuntimeError) as caught:
            self.ns["read_pavilion_off_thread"]("pav.step", "FoamCADCmd.exe", self.tmp.name, self.wait, popen=popen)
        self.assertIn("code 1", str(caught.exception))
        self.assertIn("no such file", str(caught.exception))

    def test_a_child_still_running_after_the_wait_is_not_waited_for_longer(self):
        popen = lambda cmd, **kw: _Proc(cmd, polls=10 ** 6, **kw)  # noqa: E731
        with self.assertRaises(RuntimeError) as caught:
            self.ns["read_pavilion_off_thread"]("pav.step", "FoamCADCmd.exe", self.tmp.name,
                                                lambda done: self.wait(done, limit=5), popen=popen)
        self.assertIn("still running", str(caught.exception))


class FixtureUsesTheChild(unittest.TestCase):
    def test_the_fixture_reads_the_pavilion_off_the_gui_thread(self):
        source = ast.unparse(_function("fixture"))
        self.assertIn("read_pavilion_off_thread(", source)
        self.assertIn("shape.importBinary(brep)", source)
        self.assertIn("top_face[kind] = (top, FoamApp.Vector(*point))", source)
        # the in-process STEP read is left only as the fallback when the child failed
        handlers = [h for h in ast.walk(_function("fixture")) if isinstance(h, ast.ExceptHandler)]
        reads = [n for n in ast.walk(_function("fixture")) if isinstance(n, ast.Call)
                 and ast.unparse(n.func) == "Part.read"]
        self.assertEqual(len(reads), 1)
        self.assertTrue(any(reads[0] in list(ast.walk(h)) for h in handlers))


if __name__ == "__main__":
    unittest.main()
