# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2620: gui_block_by_tool_check appends its row records from a writer thread, not the GUI thread.

A row append on the shared D: disk was timed as a 1.0 s GUI block (BUG-2600). The writer keeps the lines complete and in
order and writes everything queued on `close`; the current-row marker stays a synchronous GUI-thread write made before
the row drives, so a session that dies in a row still leaves the marker the next session records as `hang`.
Plain CPython: the check's GUI imports are inside its `main`.
"""
import ast
import builtins
import importlib.util
import os
import tempfile
import threading
import unittest
from pathlib import Path

# Loaded under another name: as `gui_block_by_tool_check` (FoamCADCmd's module name) it would run its GUI `main`.
_PATH = Path(__file__).resolve().parent / "gui_block_by_tool_check.py"
_spec = importlib.util.spec_from_file_location("blockcheck_writer_under_test", _PATH)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class RecordWriterTests(unittest.TestCase):
    def test_lines_are_written_off_the_calling_thread_in_order(self):
        threads = []

        def recording_open(*args, **kwargs):
            threads.append(threading.get_ident())
            return builtins.open(*args, **kwargs)

        check.open = recording_open  # the module global shadows the builtin inside RecordWriter._run
        self.addCleanup(delattr, check, "open")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "tools-0of1.jsonl")
            writer = check.RecordWriter()
            for n in range(50):
                writer.append(path, "row %d\n" % n)
            writer.close()
            with open(path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        self.assertEqual(lines, ["row %d" % n for n in range(50)], "every line, whole and in order, after close")
        self.assertEqual(len(threads), 50)
        self.assertNotIn(threading.get_ident(), threads, "no append on the calling (GUI) thread")
        self.assertEqual(writer.errors, [])

    def test_a_failed_append_is_kept_and_the_next_lines_still_land(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "ok.jsonl")
            writer = check.RecordWriter()
            writer.append(good, "a\n")
            writer.append(os.path.join(tmp, "missing", "x.jsonl"), "lost\n")
            writer.append(good, "b\n")
            writer.close()
            with open(good, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "a\nb\n")
        self.assertEqual(len(writer.errors), 1)
        self.assertIn("x.jsonl", writer.errors[0])

    def test_the_default_folder_is_the_local_temp_disk_and_the_variable_overrides_it(self):
        self.assertEqual(check.DEFAULT_OUT, os.path.join(tempfile.gettempdir(), "foamcad-gui-block"))
        self.assertIn('os.environ.get("FOAMCAD_BLOCK_OUT") or DEFAULT_OUT', _PATH.read_text("utf-8"))


class RowOrderTests(unittest.TestCase):
    """The order part B keeps (INFRA, BUG-2612/2620): the marker is on disk before the row drives; the resume's
    `hang` line is on disk before any row; only the row record goes through the writer, which is closed at the end."""

    @classmethod
    def setUpClass(cls):
        tree = ast.parse(_PATH.read_text("utf-8"))
        part_b = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "part_b")
        cls.loop = next(n for n in ast.walk(part_b) if isinstance(n, ast.For)
                        and isinstance(n.iter, ast.Name) and n.iter.id == "todo")
        cls.part_b = part_b

    @staticmethod
    def _calls(node):
        return [ast.unparse(c.func) for c in ast.walk(node) if isinstance(c, ast.Call)]

    def test_the_marker_is_written_by_the_gui_thread_before_the_row_drives(self):
        body = [ast.unparse(s) for s in self.loop.body]
        marker = next(i for i, s in enumerate(body) if s.startswith("current.write_text("))
        drives = next(i for i, s in enumerate(body) if "drive(row['action'], kind)" in s)
        self.assertLess(marker, drives)
        self.assertNotIn("writer", body[marker])

    def test_only_the_row_record_goes_through_the_writer(self):
        calls = self._calls(self.loop)
        self.assertIn("writer.append", calls)
        self.assertNotIn("results.open", calls, "no GUI-thread append in the row loop")

    def test_the_resume_hang_line_is_written_before_the_writer_exists(self):
        source = ast.unparse(self.part_b)
        self.assertLess(source.index("'outcome': 'hang'"), source.index("writer = RecordWriter()"))

    def test_the_writer_is_closed_when_part_b_ends(self):
        tries = [n for n in ast.walk(self.part_b) if isinstance(n, ast.Try) and n.finalbody]
        self.assertTrue(any("writer.close" in self._calls(ast.Module(body=t.finalbody, type_ignores=[]))
                            for t in tries))


if __name__ == "__main__":
    unittest.main()
