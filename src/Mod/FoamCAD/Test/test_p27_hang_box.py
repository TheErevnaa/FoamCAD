"""D2 (ADR hang-box threshold, option 1): the "not responding" question appears after 30 s of a silent GUI thread, not
at the 5 s diagnostic dump, and its Yes restarts FoamCAD on the files that were open (BUG-3851)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import patch_modules  # noqa: E402
from Gui import native_stacks, stall_monitor  # noqa: E402


def _watched(ask_after):
    """(questions asked, dump episodes) while a sleeping child's beat is 10 s old and the dump threshold is 1 s."""
    asked, episodes = [], []
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(native_stacks, "ask_user", lambda *a: asked.append(a) or False), \
                unittest.mock.patch.object(native_stacks, "_episode", lambda *a: episodes.append(a)):
            beat = os.path.join(tmp, "b.beat")
            with open(beat, "w", encoding="utf-8") as handle:
                handle.write("x")
            os.utime(beat, (time.time() - 10, time.time() - 10))
            threading.Timer(3.0, child.kill).start()
            native_stacks.watch(child.pid, beat, os.path.join(tmp, "out.txt"), 1.0, ask=True, ask_after=ask_after)
    finally:
        child.kill()
        child.wait()
    return len(asked), len(episodes)


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class Threshold(unittest.TestCase):
    def test_dump_without_question_below_the_ask_threshold(self):
        self.assertEqual(_watched(30.0), (0, 1))

    def test_one_question_past_the_ask_threshold(self):
        self.assertEqual(_watched(5.0), (1, 1))

    @unittest.mock.patch.object(stall_monitor, "diagnostics_dir", return_value=".")
    def test_product_command_asks_at_30_s_and_dumps_at_5(self, _dir):
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("FOAMCAD_HANG_ASK_S", None)
            command = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "o", stall_monitor.HANG_DUMP_S,
                                                           evidence=False)
        self.assertEqual(command[command.index("--ask-after") + 1], "30.0")
        self.assertEqual(command[command.index("o") + 1], "5.0")


class OpenFiles(unittest.TestCase):
    def test_list_follows_the_open_documents_and_is_written_only_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = os.path.join(tmp, "a.foamcad")
            Path(saved).write_text("", encoding="utf-8")
            docs = {"A": types.SimpleNamespace(FileName=saved, Temporary=False),
                    "B": types.SimpleNamespace(FileName="", Temporary=False),
                    "C": types.SimpleNamespace(FileName="c.foamcad", Temporary=True)}
            app = types.ModuleType("FoamApp")
            app.listDocuments = lambda: docs
            beat = os.path.join(tmp, "x.beat")
            with patch_modules({"FoamApp": app}):
                first = stall_monitor.write_open_documents(beat, None)
                self.assertEqual(first, [saved])
                os.remove(beat + ".docs")
                self.assertEqual(stall_monitor.write_open_documents(beat, first), first)
                self.assertFalse(os.path.exists(beat + ".docs"))
            with open(beat + ".docs", "w", encoding="utf-8") as handle:
                json.dump([saved, os.path.join(tmp, "gone.foamcad")], handle)
            self.assertEqual(native_stacks.open_documents(beat), [saved])
            self.assertEqual(native_stacks.open_documents(os.path.join(tmp, "none")), [])

    def test_restart_passes_the_files(self):
        started = []
        with unittest.mock.patch.object(native_stacks, "image_path", return_value="FoamCAD.exe"), \
                unittest.mock.patch.object(subprocess, "Popen", lambda args, **_k: started.append(args)):
            native_stacks.restart_target(0, None, ["a.foamcad"])   # pid 0 cannot be opened: nothing is ended
        self.assertEqual(started, [["FoamCAD.exe", "a.foamcad"]])


if __name__ == "__main__":
    unittest.main()
