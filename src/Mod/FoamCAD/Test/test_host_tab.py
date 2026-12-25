# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4907: the files between a tab of Erevnaa.AI and FoamCAD, and what state.json calls work."""
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

sys.path.insert(0, os.path.join(_MODULE, "Test"))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({name: types.ModuleType(name) for name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import host_tab as gui  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove
from foamcad.support import host_tab as files  # noqa: E402

ID = "0d216c92a1764f23a0ec7a15e5a33385"


class _Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="host-tab-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.model = os.path.join(self.tmp, "L\u00fcfter \u7fbd\u6839.foamcad")
        Path(self.model).write_bytes(b"x")

    def ask(self, name=ID, **body):
        body = {"version": 1, "id": name, "action": "open", "file": self.model, "created": "x", **body}
        Path(self.tmp, name + ".request.json").write_text(json.dumps(body), encoding="utf-8")
        return files.read_request(self.tmp, name)


class Requests(_Folder):
    def test_a_file_foamcad_opens(self):
        self.assertEqual(self.ask(), (self.model, ""))
        self.assertEqual(self.ask(more={"unknown": 1}), (self.model, ""))
        hyphens = "0d216c92-a176-4f23-a0ec-7a15e5a33385"
        self.assertEqual(self.ask(hyphens, id=ID), (self.model, ""))
        self.assertEqual(sorted(files.requests(self.tmp)), sorted([ID, hyphens]))

    def test_what_is_refused_and_why(self):
        mesh = os.path.join(self.tmp, "a.foammesh")
        Path(mesh).write_bytes(b"x")
        for body, problem in (({"action": "import"}, "import"), ({"action": "close"}, "action"),
                              ({"file": mesh}, "suffix"), ({"file": self.model + "x.FCStd"}, "unreadable"),
                              ({"file": "a.foamcad"}, "malformed"), ({"file": None}, "malformed"),
                              ({"version": 2}, "malformed"), ({"id": "b" * 32}, "malformed")):
            with self.subTest(body=body):
                self.assertEqual(self.ask(**body)[1], problem)
        codes = {p: gui.refusal(p, mesh)[0] for p in
                 ("import", "suffix", "unreadable", "elsewhere", "question", "action", "malformed")}
        self.assertEqual(codes, {"import": "file_refused", "suffix": "file_refused", "unreadable": "file_refused",
                                 "elsewhere": "failed", "question": "busy", "action": "failed", "malformed": "failed"})
        self.assertIn("a.foammesh", gui.refusal("suffix", mesh)[1])

    def test_a_request_the_system_still_holds_is_read_later(self):
        self.ask()
        with mock.patch("builtins.open", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(files.read_request(self.tmp, ID), ("", "later"))
        Path(self.tmp, ID + ".request.json").write_text("{")
        self.assertEqual(files.read_request(self.tmp, ID), ("", "malformed"))

    def test_other_files_are_left_alone(self):
        for name in ("x.request.json", ID + ".tmp", ID.upper() + "0.request.json", ID + ".answer.json"):
            Path(self.tmp, name).write_text("{}")
        self.assertEqual(files.requests(self.tmp), [])
        self.assertEqual(files.requests(os.path.join(self.tmp, "gone")), [])

    def test_the_answer_replaces_the_request(self):
        self.ask()
        files.answer(self.tmp, ID, "busy", "Sp\u00e4ter.")
        self.assertEqual(files.requests(self.tmp), [])
        said = json.loads(Path(self.tmp, ID + ".answer.json").read_text(encoding="utf-8"))
        self.assertEqual(said, {"version": 1, "id": ID, "ok": False, "code": "busy", "message": "Sp\u00e4ter."})
        self.ask()
        files.answer(self.tmp, ID)
        said = json.loads(Path(self.tmp, ID + ".answer.json").read_text(encoding="utf-8"))
        self.assertEqual(said, {"version": 1, "id": ID, "ok": True, "message": ""})
        self.assertFalse([n for n in os.listdir(self.tmp) if n.endswith(".tmp")])


class State(_Folder):
    def test_the_variables_are_judged_alone(self):
        for value in ("", "relative", os.path.join(self.tmp, "gone"), self.model):
            self.assertIsNone(files.tab_dir({files.DIR_ENV: value}), value)
        self.assertEqual(files.tab_dir({files.DIR_ENV: self.tmp}), self.tmp)
        self.assertIsNone(files.state([], "", "", False, files.IDLE, {})["tab"])
        with mock.patch.dict(os.environ, {files.DIR_ENV: "", files.TAB_ENV: ""}):
            self.assertIsNone(gui.install())

    def test_the_file(self):
        body = files.state([self.model.replace("\\", "/")], self.model.replace("\\", "/"), "Fan", True, files.IDLE,
                           {files.TAB_ENV: ID})
        files.write_state(self.tmp, body, 0)
        self.assertEqual(json.loads(Path(self.tmp, "state.json").read_text(encoding="utf-8")), {
            "version": 1, "app": "foamcad", "pid": os.getpid(), "tab": ID, "file": self.model, "files": [self.model],
            "title": "Fan", "unsaved": True, "updated": "1970-01-01T00:00:00Z",
            "work": {"state": "idle", "kind": "other", "label": "", "percent": None, "cores": 0, "started": None}})


class WorkStates(_Folder):
    def receipt(self, ago, command="DOC.EXPORT.STEP", state="running", outcome=None):
        now = time.monotonic()
        return types.SimpleNamespace(command_id=command, state=state, submitted=now - ago, outcome=outcome,
                                     finished=now if outcome else None)

    def test_a_run_and_its_end(self):
        for outcome, state in (("COMMITTED", "finished"), ("REQUIRES_REVIEW", "finished"), ("FAILED", "failed"), ("crashed", "failed"),
                               ("rolled_back", "failed"), ("cancelled", "idle")):
            work, run = gui.Work(), self.receipt(5)
            work.look([(run, 4)], [], {})
            self.assertEqual((work.now["state"], work.now["kind"], work.now["cores"], work.now["percent"]),
                             ("running", "export", 4, None))
            started = work.now["started"]
            work.look([(run, 4)], [], {})
            self.assertEqual(work.now["started"], started)
            run.state, run.outcome, run.finished = "done", outcome, time.monotonic()
            work.look([], [run], {})
            self.assertEqual(work.now["state"], state, outcome)
            work.look([], [run], {})
            self.assertEqual(work.now["state"], state, "it stays")
            work.forget_end()
            self.assertEqual(work.now["state"], "idle")

    def test_short_operations_and_waiting_ones_are_no_runs(self):
        work = gui.Work()
        work.look([(self.receipt(0.1), 1), (self.receipt(9, state="queued"), 1)], [], {})
        self.assertEqual(work.now["state"], "idle")
        work.look([], [self.receipt(0.2, outcome="failed")], {})
        self.assertEqual(work.now["state"], "idle")

    def test_a_run_between_two_looks_is_reported(self):
        work = gui.Work()
        time.sleep(0.02)
        work.look([], [self.receipt(3, "CAD.BOOLEAN.FUSE", "done", "failed")], {})
        self.assertEqual((work.now["state"], work.now["kind"], work.now["label"]), ("failed", "other", "Fuse"))

    def test_a_save_is_finished_only_when_the_file_was_written(self):
        for write, state in ((True, "finished"), (False, "failed")):
            work = gui.Work()
            work.look([], [], {"Fan": self.model})
            self.assertEqual(work.now["state"], "running")
            if write:
                Path(self.model).write_bytes(b"longer than before")
            work.look([], [], {})
            self.assertEqual(work.now["state"], state)


if __name__ == "__main__":
    unittest.main()
