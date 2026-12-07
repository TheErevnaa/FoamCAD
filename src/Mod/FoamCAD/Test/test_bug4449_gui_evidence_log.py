# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4449: a gui_evidence session keeps its FoamCAD.log and Diagnostics reports, named in the record.

gui_evidence started FoamCAD without a log file and removed the isolated profile with the session, so log-based
pass criteria ("no Access violation", "no Permission denied") could not be read from a run. Now FoamCAD writes
``--log-file`` beside the session record, the profile's Diagnostics reports are kept before the removal, and main
copies both next to the evidence json (also with ``--root ... --skip-build-check``, the ERE-3 form)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
with mock.patch.dict(os.environ):  # gui_evidence imports run_checks, which sets FOAMCAD_VERIFY_INCREMENTAL
    import gui_evidence as ge  # noqa: E402

PROFILE_LINE = "Log: User profile: C:\\T\\foamcad-gui-x\\profile\\ (custom: FOAMCAD_USER_HOME, FOAMCAD_USER_DATA or safe mode)"


class FakeSession:
    """Stands in for FoamCAD.exe: writes what the real session writes, where the command line and env say."""

    def __init__(self, args, env=None, **_kw):
        self.args, self.env, self.pid, self.returncode = list(args), dict(env or {}), 4449, 0

    def communicate(self, timeout=None):
        log = Path(self.args[self.args.index("--log-file") + 1])
        log.write_text("Msg: FoamCAD\n" + PROFILE_LINE + "\nLog: done\n", encoding="utf-8")
        diagnostics = Path(self.env["FOAMCAD_USER_HOME"]) / "Diagnostics"
        diagnostics.mkdir(parents=True, exist_ok=True)
        (diagnostics / "hang-4449-20261203.txt").write_text("Thread 0 stack", encoding="utf-8")
        (diagnostics / "fault.log").write_text("", encoding="utf-8")  # opened at start-up, empty: not kept
        record = {"format": ge.SESSION_FORMAT, "run_token": self.env[ge.ENV_TOKEN], "overall_ok": True,
                  "gui_up": True, "os_keys": {"mode": "dropping", "foreign_count": 0},
                  "records": [{"script": "x_check.py", "ok": True, "passes": 1, "failures": 0}]}
        Path(self.env[ge.ENV_SESSION]).write_text(json.dumps(record), encoding="utf-8")
        return "", ""


class SessionLog(unittest.TestCase):
    def test_the_log_sits_beside_its_json(self):
        self.assertEqual(ge.session_log_path(Path("a/b/evid-r11.json")), Path("a/b/evid-r11.FoamCAD.log"))

    def test_the_profile_line_is_read_from_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "FoamCAD.log"
            log.write_text("\ufeffMsg: x\n" + PROFILE_LINE + "\n", encoding="utf-8")
            self.assertEqual(ge.profile_line(log), PROFILE_LINE)
            self.assertEqual(ge.profile_line(Path(tmp) / "absent.log"), "")

    def test_keep_logs_copies_and_names_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            log, report = Path(tmp) / "s.FoamCAD.log", Path(tmp) / "crash-1.txt"
            log.write_text(PROFILE_LINE, encoding="utf-8")
            report.write_text("stack", encoding="utf-8")
            beside = Path(tmp) / "out" / "evid.json"
            logs = ge.keep_logs(log, [report], beside)
            self.assertEqual(logs["foamcad_log"], str(Path(tmp) / "out" / "evid.FoamCAD.log"))
            self.assertEqual(Path(logs["foamcad_log"]).read_text(encoding="utf-8"), PROFILE_LINE)
            self.assertEqual(logs["user_profile"], PROFILE_LINE)
            self.assertEqual(logs["diagnostics"], [str(Path(tmp) / "out" / "evid.diagnostics" / "crash-1.txt")])
            self.assertTrue(Path(logs["diagnostics"][0]).is_file())
            none = ge.keep_logs(None, [], Path(tmp) / "out" / "empty.json")
            self.assertEqual((none["foamcad_log"], none["note"]), ("", "FoamCAD wrote no log file"))


class SessionKeepsLog(unittest.TestCase):
    def test_the_session_writes_a_log_and_keeps_its_reports_after_the_profile_is_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "x_check.py"
            script.write_text("print('[PASS] x')\n", encoding="utf-8")
            session_file = Path(tmp) / "rec" / "session.json"
            with mock.patch.object(ge.subprocess, "Popen", FakeSession) as _popen, \
                    mock.patch.object(ge, "_adopt_into_kill_on_close_job"), \
                    mock.patch.object(ge, "_guard_session", return_value=lambda: None), \
                    mock.patch.object(ge, "gui_env", return_value={}), \
                    mock.patch.object(ge, "build_revisions", return_value={}), \
                    mock.patch.object(ge.tempfile, "mkdtemp", return_value=str(Path(tmp) / "foamcad-gui-t")), \
                    mock.patch.dict(os.environ, {"FOAMCAD_CRASH_SUPERVISOR": "0", ge.ENV_PROFILE: "isolated"}):
                (Path(tmp) / "foamcad-gui-t").mkdir()
                result = ge._session_once(Path(tmp), [script], session_path=session_file,
                                          foamcad=Path(tmp) / "FoamCAD.exe")
            self.assertTrue(result.ok, result.reason)
            self.assertTrue(result.session["profile"]["removed"])
            logs = result.session["logs"]
            self.assertEqual(logs["foamcad_log"], str(Path(tmp) / "rec" / "session.FoamCAD.log"))
            self.assertEqual(logs["user_profile"], PROFILE_LINE)
            self.assertEqual([Path(p).name for p in logs["diagnostics"]], ["hang-4449-20261203.txt"])
            self.assertTrue(all(Path(p).is_file() for p in logs["diagnostics"]))


class MainCopiesBesideTheEvidence(unittest.TestCase):
    def test_root_and_skip_build_check_put_the_log_next_to_the_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "C" / "N" / "foamcad-src"
            (root / "src" / "Mod" / "FoamCAD" / "Test").mkdir(parents=True)
            (root / "src" / "Mod" / "FoamCAD" / "Test" / "x_check.py").write_text("", encoding="utf-8")
            scratch = Path(tmp) / "foamcad-gui-s"
            (scratch / "crash-dumps").mkdir(parents=True)
            (scratch / "session.FoamCAD.log").write_text(PROFILE_LINE + "\n", encoding="utf-8")
            (scratch / "crash-dumps" / "crash-1-2.txt").write_text("stack", encoding="utf-8")
            result = ge.GuiSessionResult(ok=True, returncode=0, timed_out=False, verdict="PASS", session={
                "records": [{"script": "x_check.py", "ok": True, "passes": 1, "failures": 0}],
                "logs": {"foamcad_log": str(scratch / "session.FoamCAD.log"), "user_profile": PROFILE_LINE,
                         "diagnostics": [str(scratch / "crash-dumps" / "crash-1-2.txt")]}})
            out = Path(tmp) / "results" / "evid-r11.json"
            with mock.patch.object(ge.dirlock, "acquire"), \
                    mock.patch.object(ge, "run_gui_session", return_value=result) as run, \
                    mock.patch.object(ge, "evidence_document", lambda r, x: {"run": x.to_dict()}), \
                    mock.patch("sys.stdout"):
                code = ge.main(["--root", str(root), "--skip-build-check", "--script", "Test/x_check.py",
                                "--json", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(run.call_args.args[0], root.resolve())
            logs = json.loads(out.read_text(encoding="utf-8"))["run"]["session"]["logs"]
            self.assertEqual(logs["foamcad_log"], str(Path(tmp) / "results" / "evid-r11.FoamCAD.log"))
            self.assertIn("User profile:", Path(logs["foamcad_log"]).read_text(encoding="utf-8"))
            self.assertEqual(logs["user_profile"], PROFILE_LINE)
            self.assertEqual(logs["session_log"], str(scratch / "session.FoamCAD.log"))
            self.assertEqual(logs["diagnostics"], [str(Path(tmp) / "results" / "evid-r11.diagnostics" / "crash-1-2.txt")])
            self.assertTrue(Path(logs["diagnostics"][0]).is_file())


if __name__ == "__main__":
    unittest.main()
