# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.FOAMMESH_HANDOVER: finding FoamMesh.exe and the not-found message (F1), plain CPython. Nothing is launched."""

import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
import uuid
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
sys.path.insert(0, MOD)
sys.path.insert(0, HERE)

from _module_stubs import patch_modules  # noqa: E402
from foamcad.publish import foammesh_handover as ho  # noqa: E402


class Find(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fmh-b-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _exe(self, *parts):
        folder = os.path.join(self.tmp, *parts)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, ho.EXE)
        with open(path, "wb") as handle:
            handle.write(b"MZ")
        return path

    def test_registry_first(self):
        reg = self._exe("reg")
        self._exe("Programs", "FoamMesh")
        env = {"PATH": "", "LOCALAPPDATA": self.tmp}
        self.assertEqual(ho.find_foammesh(env, registry=[reg]), os.path.abspath(reg))

    def test_path_then_known_dir(self):
        on_path = self._exe("onpath")
        known = self._exe("Programs", "FoamMesh")
        self.assertEqual(ho.find_foammesh({"PATH": os.path.dirname(on_path), "LOCALAPPDATA": self.tmp},
                                          registry=[]), os.path.abspath(on_path))
        self.assertEqual(ho.find_foammesh({"PATH": "", "LOCALAPPDATA": self.tmp}, registry=[]),
                         os.path.abspath(known))

    def test_missing_registry_entry_is_skipped(self):
        self.assertIsNone(ho.find_foammesh({"PATH": ""}, registry=[os.path.join(self.tmp, "gone", ho.EXE)]))


class Launch(unittest.TestCase):
    def test_not_found(self):
        result = ho.launch("C:/work/fan.foamcad", exe=None) if ho.find_foammesh() is None else None
        if result is None:
            self.skipTest("FoamMesh is installed on this machine")
        self.assertFalse(result["launched"])
        self.assertEqual(result["message"], "Saved. Open fan.foamcad in FoamMesh with File \u2192 Import.")

    def test_launches_detached_with_import(self):
        calls = []

        def launcher(args, cwd):
            calls.append((args, cwd))

        result = ho.launch("C:/work/fan.foamcad", exe="C:/Apps/FoamMesh/FoamMesh.exe", launcher=launcher)
        self.assertTrue(result["launched"])
        args, cwd = calls[0]
        self.assertEqual(args[:2], ["C:/Apps/FoamMesh/FoamMesh.exe", "--import"])
        self.assertTrue(args[2].endswith("fan.foamcad"))
        self.assertEqual(cwd, "C:/Apps/FoamMesh")

    def test_no_launcher_gives_the_import_message(self):
        """r46 security review: the App side starts no process; without the GUI's launcher the file is saved and
        the message says to import it."""
        with mock.patch.object(ho, "LAUNCHER", None):
            result = ho.launch("C:/work/fan.foamcad", exe="C:/Apps/FoamMesh/FoamMesh.exe")
        self.assertFalse(result["launched"])
        self.assertEqual(result["message"], "Saved. Open fan.foamcad in FoamMesh with File \u2192 Import.")

    def test_start_failure_falls_back_to_the_message(self):
        def launcher(args, cwd):
            raise OSError(2, "not found")

        result = ho.launch("C:/work/fan.foamcad", exe="C:/Apps/FoamMesh.exe", launcher=launcher)
        self.assertFalse(result["launched"])
        self.assertTrue(result["message"].startswith("Saved. Open fan.foamcad in FoamMesh with File"))


class _Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fmh-b-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = os.path.join(self.tmp, "L\u00fcfter 1 \u7fbd\u6839.foamcad")
        self.folder = os.path.join(self.tmp, "requests")
        os.mkdir(self.folder)
        with open(self.file, "wb") as handle:
            handle.write(b"x")

    def handover(self, env):
        """The payload of PUB.FOAMMESH_HANDOVER with *env* as the whole environment."""
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="PUB.FOAMMESH_HANDOVER",
                                                                  params={"path": self.file}),
                                    document=None, artifacts=[])
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(ho, "_registry_candidates", return_value=[]):
            ho.foammesh_handover(ctx)
        return ctx.artifacts[0].payload


class InsideErevnaa(_Temp):
    """BUG-4887: OPEN-IN-FOAMMESH.md, the request file of version 1."""

    def setUp(self):
        super().setUp()
        self.env = {ho.REQUESTS_ENV: self.folder}

    def answer(self, request, body):
        with open(os.path.join(self.folder, request + ".answer.json"), "w", encoding="utf-8") as handle:
            handle.write(body if isinstance(body, str) else json.dumps(body))

    def test_the_operation_writes_the_request_and_starts_nothing(self):
        with mock.patch.object(ho, "LAUNCHER", side_effect=AssertionError("started")):
            payload = self.handover(self.env)
        self.assertEqual(payload["message"], f"Asked Erevnaa.AI to open {os.path.basename(self.file)} in FoamMesh.")
        self.assertFalse(payload["launched"])
        self.assertFalse(payload["not_found"])
        self.assertRegex(payload["request"], r"^[0-9a-f]{32}$")
        self.assertEqual(os.listdir(self.folder), [payload["request"] + ".request.json"])
        with open(os.path.join(self.folder, payload["request"] + ".request.json"), encoding="utf-8") as handle:
            body = json.load(handle)
        self.assertTrue(re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$", body.pop("created")))
        self.assertEqual(body, {"version": 1, "id": payload["request"], "app": "foammesh", "file": os.path.abspath(self.file),
                                "from": "foamcad", "pid": os.getpid()})

    def test_the_answer_is_read_once_and_removed(self):
        request = ho.write_request(self.file, self.folder)
        self.assertIsNone(ho.read_answer(self.folder, request))
        self.answer(request, {"version": 1, "ok": False, "message": "Nicht m\u00f6glich."})
        self.assertEqual(ho.read_answer(self.folder, request),
                         {"ok": False, "code": "", "message": "Nicht m\u00f6glich."})
        self.assertIsNone(ho.read_answer(self.folder, request))

    def test_the_code_comes_beside_the_message_never_instead_of_it(self):
        request = "a" * 32
        self.answer(request, {"version": 1, "id": request, "ok": False, "code": "app_not_installed", "message": "No."})
        self.assertEqual(ho.read_answer(self.folder, request),
                         {"ok": False, "code": "app_not_installed", "message": "No."})
        self.answer(request, {"version": 1, "ok": False, "code": "app_not_installed"})
        self.assertEqual(ho.read_answer(self.folder, request)["message"], "")

    def test_an_answer_with_another_id_is_no_answer(self):
        self.answer("a" * 32, {"version": 1, "id": "b" * 32, "ok": True})
        self.assertIsNone(ho.read_answer(self.folder, "a" * 32))
        self.answer("a" * 32, {"version": 1, "id": str(uuid.UUID("a" * 32)), "ok": True})
        self.assertTrue(ho.read_answer(self.folder, "a" * 32)["ok"], "with hyphens it is the same id")

    def test_an_answer_that_is_not_version_1_is_no_answer(self):
        for body in ("{", "[]", {"version": 2, "ok": True}):
            self.answer("a" * 32, body)
            self.assertIsNone(ho.read_answer(self.folder, "a" * 32))

    def test_withdraw_removes_only_this_request(self):
        first, second = (ho.write_request(self.file, self.folder) for _ in range(2))
        self.answer(first, {"version": 1, "ok": True})
        ho.withdraw_request(self.folder, first)
        self.assertEqual(os.listdir(self.folder), [second + ".request.json"])

    def test_an_answer_nobody_read_goes_with_a_later_request(self):
        first = ho.write_request(self.file, self.folder)
        self.answer(first, {"version": 1, "ok": True})
        ho._ASKED[first] -= ho.STALE_S + 1
        second = ho.write_request(self.file, self.folder)
        self.assertEqual(os.listdir(self.folder), [second + ".request.json"])

    def test_a_folder_that_cannot_be_written_is_said(self):
        with mock.patch.object(ho.os, "replace", side_effect=PermissionError(13, "Permission denied")):
            payload = self.handover(self.env)
        self.assertIsNone(payload["request"])
        self.assertFalse(payload["not_found"])
        self.assertIn("could not be asked", payload["message"])
        self.assertEqual(os.listdir(self.folder), [])

    def test_hosted_without_a_requests_folder_is_on_its_own(self):
        """An Erevnaa.AI that sets EREVNAA_HOSTED only, or names a folder that is not there."""
        for env in ({"EREVNAA_HOSTED": "1"}, {ho.REQUESTS_ENV: os.path.join(self.tmp, "gone")},
                    {ho.REQUESTS_ENV: ""}, {ho.REQUESTS_ENV: self.file}):
            with self.subTest(env=env):
                payload = self.handover({"EREVNAA_HOSTED": "1", **env})
                self.assertTrue(payload["not_found"])
                self.assertIsNone(payload["request"])
                self.assertEqual(payload["message"], ho.not_found_message(self.file))


class Remembered(_Temp):
    """BUG-4887: the FoamMesh.exe the person chose."""

    def setUp(self):
        super().setUp()
        self.values = {}
        group = types.SimpleNamespace(GetString=self.values.get, SetString=self.values.__setitem__,
                                      RemString=lambda key: self.values.pop(key, None))
        fake = types.ModuleType("FoamApp")
        fake.ParamGet = lambda _path: group
        patcher = patch_modules({"FoamApp": fake})
        patcher.start()
        self.addCleanup(patcher.stop)

    def exe(self, folder, name="FoamMesh.exe"):
        os.makedirs(os.path.join(self.tmp, folder), exist_ok=True)
        path = os.path.join(self.tmp, folder, name)
        with open(path, "wb") as handle:
            handle.write(b"MZ")
        return path

    def test_the_choice_comes_before_the_installed_one(self):
        chosen, installed = self.exe("f\u00fcr mich"), self.exe("installed")
        ho.remember_exe(chosen)
        self.assertEqual(ho.find_foammesh({"PATH": ""}, registry=[installed]), chosen)
        calls = []
        with mock.patch.object(ho, "LAUNCHER", lambda args, cwd: calls.append(args)):
            payload = self.handover({"EREVNAA_HOSTED": "1"})
        self.assertTrue(payload["launched"])
        self.assertEqual(calls, [[chosen, "--import", os.path.abspath(self.file)]])

    def test_a_choice_that_is_gone_is_forgotten(self):
        chosen, installed = self.exe("chosen"), self.exe("installed")
        ho.remember_exe(chosen)
        os.remove(chosen)
        self.assertEqual(ho.find_foammesh({"PATH": ""}, registry=[installed]), installed)
        self.assertEqual(self.values, {})

    def test_only_foammesh_exe_is_taken(self):
        self.assertTrue(ho.is_foammesh(self.exe("a", "foammesh.EXE")))
        self.assertFalse(ho.is_foammesh(self.exe("a", "Other.exe")))
        self.assertFalse(ho.is_foammesh(os.path.join(self.tmp, "gone", ho.EXE)))
        ho.remember_exe(self.exe("a", "Other.exe"))
        self.assertIsNone(ho.remembered_exe())

    def test_a_choice_that_does_not_start_is_forgotten(self):
        ho.remember_exe(self.exe("chosen"))

        def launcher(args, cwd):
            raise OSError("no")

        result = ho.launch(self.file, launcher=launcher)
        self.assertFalse(result["launched"])
        self.assertIsNone(ho.remembered_exe())


class RelayServerHasNoKernel(unittest.TestCase):
    """mcp-live-check: the MCP server .mcp.json starts (--session, so --metadata-only) loaded FoamApp.pyd and
    FoamCADApp.dll because publish.register_all installed the save observer, which imports FoamApp, on a facade
    with no document. The observer is installed only where the facade holds a document."""

    class _Facade:
        def __init__(self, document):
            self.document, self.bound = document, []

        def register(self, operation_id, handler):
            self.bound.append(operation_id)

    def _installs(self, document):
        from foamcad.publish import foammesh_handoff, handlers  # noqa: PLC0415

        with mock.patch.object(foammesh_handoff, "install_observer") as install:
            facade = self._Facade(document)
            handlers.register_all(facade)
        self.assertIn("PUB.FOAMMESH_HANDOVER", facade.bound)
        return install.called

    def test_no_document_installs_no_observer(self):
        self.assertFalse(self._installs(None))

    def test_a_bound_document_installs_it(self):
        self.assertTrue(self._installs(mock.Mock(Name="Doc")))


class HandoverRunsInTheGuiProcess(unittest.TestCase):
    """mcp-live-fix1 (r49): PUB.FOAMMESH_HANDOVER was routed to a headless scheduler worker, where LAUNCHER is None
    (and PATH is the worker's), so from the ribbon and over MCP it answered launched:false and FoamMesh never
    started. Only the GUI process holds the Qt launcher, so the op is pinned there like CAD.DISPLAY.SET."""

    def test_handover_is_pinned_to_the_gui_process(self):
        from types import SimpleNamespace  # noqa: PLC0415

        from foamcad.facade.envelope import ExecutionMode  # noqa: PLC0415
        from foamcad.sched.scheduler import GUI_PROCESS, Scheduler  # noqa: PLC0415

        self.assertIn("PUB.FOAMMESH_HANDOVER", GUI_PROCESS)
        command = SimpleNamespace(command_id="PUB.FOAMMESH_HANDOVER", mode=ExecutionMode.EXECUTE,
                                  params={"path": "C:/work/fan.foamcad"})
        self.assertEqual(Scheduler.classify(SimpleNamespace(facade=None), command), "pinned")


class AgreedNames(unittest.TestCase):
    """The names FoamMesh's installer writes (Plan/artifacts/foammesh-handoff-20261206/CONTRACT.md, "Finding
    FoamMesh"). Change them there and in FoamMesh.iss together, never here alone."""

    def test_keys_and_values(self):
        self.assertEqual(ho.EXE, "FoamMesh.exe")
        self.assertIn(r"Software\FoamMesh", ho.REGISTRY_KEYS)
        self.assertEqual(ho.APP_PATHS_KEY, r"Software\Microsoft\Windows\CurrentVersion\App Paths\FoamMesh.exe")

    def test_known_folders(self):
        env = {"LOCALAPPDATA": r"C:\L", "ProgramFiles": r"C:\P", "ProgramW6432": r"C:\W",
               "ProgramFiles(x86)": r"C:\X"}
        dirs = ho.known_dirs(env)
        for base in (os.path.join(r"C:\L", "Programs", "FoamMesh"), os.path.join(r"C:\P", "FoamMesh"),
                     os.path.join(r"C:\W", "FoamMesh"), os.path.join(r"C:\X", "FoamMesh")):
            self.assertIn(base, dirs)
            self.assertIn(os.path.join(base, "bin"), dirs)

    @unittest.skipUnless(sys.platform == "win32", "reads the Windows registry")
    def test_install_dir_value_is_read(self):
        values = {"InstallDir": r"C:\Program Files\FoamMesh"}

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def open_key(hive, key):
            if key == r"Software\FoamMesh" and hive == winreg.HKEY_LOCAL_MACHINE:
                return Key()
            raise OSError(2, "absent")

        def query(handle, value):
            if value in values:
                return values[value], 1
            raise OSError(2, "absent")

        import winreg
        with mock.patch.object(winreg, "OpenKey", open_key), mock.patch.object(winreg, "QueryValueEx", query):
            found = ho._registry_candidates()
        self.assertEqual(found[0], os.path.join(r"C:\Program Files\FoamMesh", "FoamMesh.exe"))


if __name__ == "__main__":
    unittest.main()
