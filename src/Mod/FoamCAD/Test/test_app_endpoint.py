# SPDX-License-Identifier: LGPL-2.1-or-later
"""The app-level agent endpoint: ten calls, everything else refused (plan 2.5, ISSUE-31)."""

import os
import sys
import tempfile
import threading
import time
import json
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.app_endpoint import (
    AppClient,
    AppEndpoint,
    AppEndpointServer,
    find_app_endpoint,
    find_app_endpoints,
    launcher_choice,
)
from foamcad.agent.errors import CadApiError, ErrorCode
from foamcad.agent.session import list_active_sessions, write_discovery


class _Host:
    """Stands in for the GUI: documents by name, sessions started on request."""

    def __init__(self, folder):
        self.folder = folder
        self.docs = {"A": os.path.join(folder, "a.FCStd")}
        self.active = "A"
        self.sessions = {"A": "sid-A"}
        self.opened = []
        self.quits = 0
        self.saved = []
        self.closed = []
        self.fail_save = None

    def documents(self):
        return [{"document": name, "file_path": path, "active": name == self.active,
                 "session_id": self.sessions.get(name, "")} for name, path in self.docs.items()]

    def start_session(self, name):
        return self.sessions.setdefault(name, "sid-" + name)

    def new_document(self, name=None):
        name = name or "Unnamed%d" % len(self.docs)
        self.docs[name] = ""
        self.active = name
        return name

    def open_document(self, path):
        self.opened.append(path)
        name = Path(path).stem
        self.docs[name] = path
        self.active = name
        return name

    def activate(self, name):
        self.active = name

    def save_document(self, name, path):
        if self.fail_save is not None:
            raise self.fail_save
        self.docs[name] = path or self.docs[name]
        self.saved.append((name, path))
        Path(self.docs[name]).write_bytes(b"FCStd")
        return self.docs[name]

    def revision(self, name):
        return "rev-" + name

    dialog = None

    def refuse_beside_dialog(self):
        if self.dialog:
            raise CadApiError(ErrorCode.BUSY_DOCUMENT, self.dialog)

    def close_document(self, name):
        self.closed.append(name)
        del self.docs[name]

    def quit(self):
        self.quits += 1


class AppEndpointCalls(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.host = _Host(self.tmp.name)
        self.dispatched = []
        self.endpoint = AppEndpoint(self.host, lambda cb: (self.dispatched.append(1), cb())[1],
                                    endpoint_id="app-test")

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, method, **args):
        return self.endpoint.handle_message({"type": "app", "method": method, "args": args})

    def test_list_reports_open_documents(self):
        reply = self.call("list")
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["result"]["documents"], [
            {"document": "A", "file_path": self.host.docs["A"], "active": True, "session_id": "sid-A"}])
        self.assertEqual(self.dispatched, [1], "calls run through the owner-thread dispatcher")

    def test_create_returns_the_new_documents_session(self):
        reply = self.call("create")
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["result"]["document"], "Unnamed1")
        self.assertEqual(reply["result"]["session_id"], "sid-Unnamed1")
        self.assertTrue(reply["result"]["active"])

    def test_create_takes_an_optional_name(self):
        reply = self.call("create", name="Fuselage")
        self.assertTrue(reply["ok"])
        self.assertEqual((reply["result"]["document"], reply["result"]["session_id"]), ("Fuselage", "sid-Fuselage"))
        self.assertEqual(self.call("create", name="")["error"]["code"], ErrorCode.INVALID_INPUT.value)
        self.assertEqual(self.call("create", name=3)["error"]["code"], ErrorCode.INVALID_INPUT.value)

    def test_nothing_is_saved_or_closed_beside_a_dialog_of_the_user(self):
        """PLAN-038 F-29-1."""
        self.host.dialog = "a dialog is open in the GUI (Pad)"
        for method, args in (("save", {"document": "A"}), ("close", {"document": "A", "discard_unsaved": True}),
                             ("close", {"document": "A", "save": True}), ("quit", {})):
            reply = self.call(method, **args)
            self.assertEqual(reply["error"]["code"], "BUSY_DOCUMENT", method)
            self.assertIn("(Pad)", reply["error"]["message"])
        self.assertEqual((self.host.saved, self.host.closed, self.host.quits), ([], [], 0))
        self.assertTrue(self.call("list")["ok"])

    def test_save_in_place_or_to_an_absolute_fcstd_path(self):
        self.assertEqual(self.call("save", document="A")["result"],
                         {"document": "A", "file_path": self.host.docs["A"], "saved": True, "revision": "rev-A"})
        self.host.new_document()
        refused = self.call("save", document="Unnamed1")
        self.assertEqual(refused["error"]["code"], ErrorCode.INVALID_INPUT.value, "never saved: needs a path")
        for bad in ("rel.FCStd", os.path.join(self.tmp.name, "x.step")):
            self.assertEqual(self.call("save", document="Unnamed1", path=bad)["error"]["code"],
                             ErrorCode.INVALID_INPUT.value, bad)
        self.assertEqual(self.call("save", document="Unnamed1", path=os.path.join(self.tmp.name, "no", "x.FCStd"))
                         ["error"]["code"], ErrorCode.MISSING_REFERENCE.value)
        path = os.path.join(self.tmp.name, "u.FCStd")
        self.assertEqual(self.call("save", document="Unnamed1", path=path)["result"]["file_path"], path)
        self.assertEqual(self.host.saved, [("A", None), ("Unnamed1", path)])
        self.assertEqual(self.call("save", document="Nope")["error"]["code"], ErrorCode.MISSING_REFERENCE.value)

    def test_a_saved_unchanged_document_closes_without_a_flag(self):
        """BUG-1926: nothing to lose, so no flag; unsaved, never-saved or unknown state still needs one."""
        self.host.new_document()
        modified = {"A": False, "Unnamed1": True}
        self.host.documents = lambda: [
            {"document": n, "file_path": p, "active": n == self.host.active, "session_id": "", "modified": modified[n]}
            for n, p in self.host.docs.items()]
        refused = self.call("close", document="Unnamed1")
        self.assertEqual(refused["error"]["code"], ErrorCode.INVALID_INPUT.value)
        self.assertIn("never been saved", refused["error"]["message"])
        modified["A"] = True
        refused = self.call("close", document="A")
        self.assertIn("has unsaved changes", refused["error"]["message"])
        modified["A"] = None
        self.assertIn("not known", self.call("close", document="A")["error"]["message"])
        self.assertEqual(self.host.closed, [])
        modified["A"] = False
        reply = self.call("close", document="A")
        self.assertEqual((reply["result"]["closed"], reply["result"]["saved"], self.host.closed), (True, False, ["A"]))
        self.assertEqual(self.host.saved, [], "closing an unchanged document writes nothing")

    def test_close_must_say_save_or_discard(self):
        self.host.new_document()
        for args in ({}, {"save": True, "discard_unsaved": True}, {"save": "yes"}):
            self.assertEqual(self.call("close", document="A", **args)["error"]["code"],
                             ErrorCode.INVALID_INPUT.value, args)
        self.assertEqual(self.host.closed, [])
        reply = self.call("close", document="A", save=True)
        self.assertEqual(reply["result"], {"document": "A", "closed": True, "saved": True,
                                           "file_path": os.path.join(self.tmp.name, "a.FCStd"), "revision": "rev-A"})
        self.assertEqual(self.host.saved, [("A", None)])
        reply = self.call("close", document="Unnamed1", discard_unsaved=True)
        self.assertEqual((reply["result"]["saved"], self.host.closed), (False, ["A", "Unnamed1"]))
        self.assertEqual(len(self.host.saved), 1, "discard never saves")

    def test_a_failed_save_is_structured_and_never_closes(self):
        # SM-52: the host's own failure, or a save that left no file, refuses; the document stays open.
        self.host.fail_save = OSError("disk full")
        for args in ({}, {"path": os.path.join(self.tmp.name, "b.FCStd")}):
            reply = self.call("save", document="A", **args)
            self.assertEqual(reply["error"]["code"], ErrorCode.EXPORT_FAILURE.value, args)
            self.assertIn("disk full", reply["error"]["message"])
        reply = self.call("close", document="A", save=True)
        self.assertEqual(reply["error"]["code"], ErrorCode.EXPORT_FAILURE.value)
        self.assertEqual((self.host.closed, list(self.host.docs)), ([], ["A"]))
        self.host.fail_save = None
        self.host.save_document = lambda name, path: os.path.join(self.tmp.name, "never-written.FCStd")
        reply = self.call("close", document="A", save=True)
        self.assertEqual(reply["error"]["code"], ErrorCode.EXPORT_FAILURE.value, "no file on disk is no save")
        self.assertEqual(self.host.closed, [])

    def test_open_returns_existing_session_for_an_open_path(self):
        reply = self.call("open", path=self.host.docs["A"].upper())
        self.assertTrue(reply["ok"])
        self.assertEqual((reply["result"]["session_id"], reply["result"]["opened"]), ("sid-A", False))
        self.assertEqual(self.host.opened, [])

    def test_open_opens_an_unopened_file_and_returns_its_new_session(self):
        path = os.path.join(self.tmp.name, "b.FCStd")
        Path(path).write_bytes(b"")
        reply = self.call("open", path=path)
        self.assertTrue(reply["ok"])
        self.assertEqual((reply["result"]["document"], reply["result"]["session_id"]), ("b", "sid-b"))
        self.assertTrue(reply["result"]["opened"])
        self.assertEqual(self.host.opened, [path])

    def test_open_missing_file_is_a_structured_error(self):
        reply = self.call("open", path=os.path.join(self.tmp.name, "missing.FCStd"))
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"]["code"], ErrorCode.MISSING_REFERENCE.value)

    def test_activate_brings_a_document_forward(self):
        self.host.new_document()
        reply = self.call("activate", document="A")
        self.assertTrue(reply["ok"])
        self.assertEqual(self.host.active, "A")
        self.assertEqual(reply["result"]["session_id"], "sid-A")
        self.assertEqual(self.call("activate", document="Nope")["error"]["code"],
                         ErrorCode.MISSING_REFERENCE.value)

    def test_quit_discards_every_document_without_saving(self):
        self.host.new_document()
        reply = self.call("quit")
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["result"], {"quitting": True, "pid": os.getpid(), "discarded": ["A", "Unnamed1"]})
        self.assertEqual(self.host.quits, 1)
        self.assertEqual(self.call("quit", save="yes")["error"]["code"], ErrorCode.INVALID_INPUT.value)
        self.assertEqual(self.host.quits, 1)

    def test_quit_does_not_list_a_saved_unchanged_document(self):
        """BUG-3660: quitting listed a document saved minutes earlier as discarded."""
        self.host.new_document()
        modified = {"A": False, "Unnamed1": True}
        self.host.documents = lambda: [
            {"document": n, "file_path": p, "active": n == self.host.active, "session_id": "", "modified": modified[n]}
            for n, p in self.host.docs.items()]
        self.assertEqual(self.call("quit")["result"]["discarded"], ["Unnamed1"])
        modified["A"] = None
        self.assertEqual(self.call("quit")["result"]["discarded"], ["A", "Unnamed1"])

    def test_files_and_project(self):
        """PLAN-032 F2: the lists of the File tab, and the project folder, through the endpoint."""
        from foamcad.support import project_files
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ):
            os.environ.pop(project_files.PROJECT_ENV, None)
            self.assertEqual(self.call("files", scope="project")["error"]["code"], ErrorCode.MISSING_REFERENCE.value)
            self.assertEqual(self.call("files", scope="x")["error"]["code"], ErrorCode.INVALID_INPUT.value)
            self.assertEqual(self.call("project")["result"], {"project": None, "folder": None})
            missing = self.call("project", path=os.path.join(root, "none"))
            self.assertEqual(missing["error"]["code"], ErrorCode.MISSING_REFERENCE.value)
            design = os.path.join(root, "design")
            self.assertEqual(self.call("project", path=root)["result"], {"project": root, "folder": design})
            model = os.path.join(design, "m.foamcad")
            Path(model).write_bytes(b"x")
            self.host.docs["M"] = model
            listed = self.call("files")["result"]
            self.assertEqual((listed["scope"], [f["path"] for f in listed["files"]]), ("project", [model]))
            self.assertTrue(listed["files"][0]["open"])

    def test_anything_else_is_refused_without_touching_the_host(self):
        for message in ({"type": "app", "method": "delete", "args": {}},
                        {"type": "app"},
                        {"type": "execute", "request": {"operation_id": "CAD.BOX"}},
                        {"type": "inspect"}, {"type": "workflow", "method": "run"}):
            reply = self.endpoint.handle_message(message)
            self.assertFalse(reply["ok"], message)
            self.assertEqual(reply["error"]["code"], ErrorCode.UNSUPPORTED_OPERATION.value, message)
        self.assertEqual(self.call("open")["error"]["code"], ErrorCode.INVALID_INPUT.value)
        self.assertEqual(self.call("list", extra="x")["error"]["code"], ErrorCode.INVALID_INPUT.value)
        self.assertEqual(self.dispatched, [])


@unittest.skipUnless(sys.platform == "win32", "named pipes")
class AppEndpointOverPipe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        self.env.start()
        self.host = _Host(self.tmp.name)
        self.server = AppEndpointServer(AppEndpoint(self.host))
        self.server.start()

    def tearDown(self):
        self.server.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_discovery_kind_calls_and_refusal(self):
        meta = find_app_endpoint()
        self.assertEqual((meta["kind"], meta["session_id"]), ("app", self.server.service.session_id))
        self.assertEqual(list_active_sessions(), [], "the app endpoint is not a document session")
        client = AppClient(meta)
        try:
            self.assertEqual(client.call("list")["documents"][0]["session_id"], "sid-A")
            with self.assertRaises(CadApiError) as refused:
                client.call("delete", document="A")
            self.assertEqual(refused.exception.code, ErrorCode.UNSUPPORTED_OPERATION)
            reply = client._client._request({"type": "execute", "request": {"operation_id": "CAD.BOX"}})
            self.assertEqual(reply["error"]["code"], ErrorCode.UNSUPPORTED_OPERATION.value)
        finally:
            client.close()

    def test_repeated_discovery_keeps_a_live_endpoint(self):
        # BUG-010: probing with os.path.exists connected to the pipe, so a
        # quick second probe found it busy and deleted the live record.
        connections = []
        self.server._handle_client = connections.append
        for _ in range(20):
            self.assertIsNotNone(find_app_endpoint())
        time.sleep(0.2)
        self.assertEqual(connections, [], "a discovery probe must not connect to the pipe")
        self.assertTrue(self.server.discovery_file.exists())

    @unittest.skipUnless(os.name == "nt", "named pipes")
    def test_a_listing_that_misses_the_pipe_keeps_the_record(self):
        # BUG-3995: under suite load one \\.\pipe\ listing missed the live pipe and the record was deleted for good.
        connections = []
        self.server._handle_client = connections.append
        with patch("foamcad.agent.session.os.listdir", return_value=[]):
            self.assertIsNotNone(find_app_endpoint())
        with patch("foamcad.agent.session.os.listdir", side_effect=OSError("enumeration failed")):
            self.assertIsNotNone(find_app_endpoint())
        self.assertTrue(self.server.discovery_file.exists())
        time.sleep(0.2)
        self.assertEqual(connections, [], "the confirmation must not connect to the pipe")
        gone = self.server.discovery_file.with_name("app-gone.json")
        write_discovery(gone, {"kind": "app", "pipe_name": "\\\\.\\pipe\\foamcad-session-app-gone-b3995", "pid": 1})
        with patch("foamcad.agent.session.os.listdir", return_value=[]):
            self.assertEqual(len(find_app_endpoints()), 1)
        self.assertFalse(gone.exists(), "a record whose pipe is really gone is still removed")

    @unittest.skipUnless(os.name == "nt", "Windows refuses to delete an open file")
    def test_an_ended_windows_record_that_cannot_be_deleted_is_left(self):
        # BUG-5110: another process was reading the record; the refused delete ended the caller's own request.
        gone = self.server.discovery_file.with_name("app-gone.json")
        write_discovery(gone, {"kind": "app", "pipe_name": "\\\\.\\pipe\\foamcad-session-app-gone-b5110", "pid": 1})
        with gone.open("rb"):  # open without FILE_SHARE_DELETE: WinError 32
            self.assertEqual([m["pid"] for m in find_app_endpoints()], [os.getpid()])
            self.assertTrue(gone.exists())
        find_app_endpoints()
        self.assertFalse(gone.exists(), "the next look removes it")

    def _start_while_its_record_is_read(self, release_after):
        """BUG-5111: a second endpoint starts while someone reads its record (WinError 5 on the replace)."""
        server = AppEndpointServer(AppEndpoint(self.host))
        self.addCleanup(server.stop)
        server.discovery_file.write_text("{}", encoding="utf-8")
        reader = server.discovery_file.open("rb")
        self.addCleanup(reader.close)
        if release_after:
            timer = threading.Timer(release_after, reader.close)
            timer.start()
            self.addCleanup(timer.join)
        server.start()
        return server, reader

    def _found(self, server):
        return server.service.session_id in [m["session_id"] for m in find_app_endpoints()]

    def test_a_record_read_for_a_moment_is_written_all_the_same(self):
        server, _reader = self._start_while_its_record_is_read(0.15)
        self.assertTrue(self._found(server))

    def test_a_record_refused_longer_is_written_later(self):
        server, reader = self._start_while_its_record_is_read(None)
        self.assertFalse(server.published)
        self.assertFalse(server.publish(attempts=1))
        reader.close()
        self.assertTrue(server.publish(attempts=1))
        client = AppClient(next(m for m in find_app_endpoints() if m["session_id"] == server.service.session_id))
        self.addCleanup(client.close)
        self.assertEqual(client.call("list")["documents"][0]["session_id"], "sid-A")

    def test_the_record_is_complete_from_its_first_write(self):
        # BUG-5111: written, read back and written again, it could be refused in between and was then never found.
        written = []
        real = os.replace
        with patch("foamcad.agent.session.os.replace",
                   side_effect=lambda src, dst: (written.append(json.loads(Path(src).read_text())), real(src, dst))):
            server = AppEndpointServer(AppEndpoint(self.host))
            self.addCleanup(server.stop)
            server.start()
        self.assertEqual([(m.get("kind"), m["pid"]) for m in written], [("app", os.getpid())])

    def test_a_starting_server_record_without_kind_is_kept(self):
        # BUG-3995: SessionServer.start writes the record before AppEndpointServer adds kind=app; a discovery in
        # that window deleted the live record (and start then failed reading it back).
        meta = json.loads(self.server.discovery_file.read_text(encoding="utf-8"))
        write_discovery(self.server.discovery_file, {k: v for k, v in meta.items() if k != "kind"})
        self.assertIsNone(find_app_endpoint())
        self.assertTrue(self.server.discovery_file.exists())

    def test_launcher_choice_prefers_open_then_active_then_the_empty_window(self):
        path = os.path.join(self.tmp.name, "b.FCStd")
        Path(path).write_bytes(b"")
        self.assertEqual(launcher_choice(path)["session_id"], "sid-b")
        self.assertEqual(launcher_choice()["session_id"], "sid-b")  # b is now active
        # PLAN-032: with no model in front, connecting names the window and makes no document
        self.host.active = ""
        before = list(self.host.docs)
        self.assertEqual(launcher_choice(), {"action": "window", "pid": os.getpid()})
        self.assertEqual(list(self.host.docs), before)

    def test_two_windows_are_never_guessed(self):
        # BUG-072: with several FoamCAD windows the launcher attached to whichever
        # endpoint file sorted first; it now refuses unless a pid names one.
        other_host = _Host(self.tmp.name)
        other_host.sessions = {"A": "sid-other"}
        other = AppEndpointServer(AppEndpoint(other_host))
        other.start()
        self.addCleanup(other.stop)
        meta = json.loads(other.discovery_file.read_text(encoding="utf-8"))
        other.discovery_file.write_text(json.dumps({**meta, "pid": 999999}), encoding="utf-8")
        refused = launcher_choice()
        self.assertEqual(refused["action"], "refuse")
        self.assertEqual(refused["pids"], sorted([os.getpid(), 999999], key=str))
        self.assertIn("-ProcessId", refused["message"])
        self.assertEqual(launcher_choice(pid=os.getpid())["session_id"], "sid-A")
        self.assertEqual(launcher_choice(pid=999999)["session_id"], "sid-other")
        self.assertEqual(find_app_endpoint(999999)["session_id"], other.service.session_id)
        self.assertIsNone(find_app_endpoint(123))


class LauncherWithoutEndpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_not_running_starts_and_running_with_setting_off_refuses(self):
        self.assertEqual(launcher_choice(), {"action": "start"})
        refused = launcher_choice(running=True)
        self.assertEqual(refused["action"], "refuse")
        self.assertIn("Start Agent Session", refused["message"])
        # ISSUE-28: it may be an older build or a run with no window to click in
        self.assertIn("publishes no agent endpoint", refused["message"])
        self.assertIn("no window", refused["message"])
        self.assertIn("close that process", refused["message"])
        self.assertIn("process 42", launcher_choice(running=True, pid=42)["message"])

    def test_named_document_beside_a_hand_started_session_says_why(self):
        sessions = [{"session_id": "s1", "document_id": "D1", "pid": 11, "started_at": 1}]
        with patch.dict(launcher_choice.__globals__, list_active_sessions=lambda: sessions):
            refused = launcher_choice("other.FCStd", running=True)
        self.assertEqual(refused["action"], "refuse")
        self.assertIn("manually started agent session", refused["message"])
        self.assertIn("'other.FCStd'", refused["message"])

    def test_discovery_record_is_written_atomically_and_private(self):
        from foamcad.agent.session import _get_discovery_dir, write_discovery
        path = _get_discovery_dir() / "s.json"
        write_discovery(path, {"auth_token": "t"})
        write_discovery(path, {"auth_token": "u"})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"auth_token": "u"})
        self.assertEqual([p.name for p in path.parent.iterdir()], ["s.json"])  # no temp left
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_hand_started_sessions_in_two_windows_are_never_guessed(self):
        # BUG-072 without app endpoints: fall back only within one process.
        sessions = [{"session_id": "s1", "document_id": "D1", "pid": 11, "started_at": 1},
                    {"session_id": "s2", "document_id": "D2", "pid": 22, "started_at": 2}]
        with patch.dict(launcher_choice.__globals__, list_active_sessions=lambda: sessions):
            refused = launcher_choice(running=True)
            self.assertEqual((refused["action"], refused["pids"]), ("refuse", [11, 22]))
            self.assertEqual(launcher_choice(running=True, pid=11),
                             {"action": "attach", "session_id": "s1", "document": "D1"})
        with patch.dict(launcher_choice.__globals__, list_active_sessions=lambda: sessions[:1]):
            self.assertEqual(launcher_choice(running=True)["session_id"], "s1")

    def test_stale_discovery_is_removed(self):
        from foamcad.agent.app_endpoint import app_discovery_dir
        stale = app_discovery_dir() / "app-1.json"
        stale.write_text('{"kind": "app", "pipe_name": "\\\\\\\\.\\\\pipe\\\\foamcad-none"}', encoding="utf-8")
        self.assertIsNone(find_app_endpoint())
        self.assertFalse(stale.exists())


if __name__ == "__main__":
    unittest.main()
