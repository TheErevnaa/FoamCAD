# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A: BUG-3762 / BUG-2372, the legacy-body repair cache is shared by every worker.

The quiet GUI commit of the vent Pull on VentSmall stayed at 47 s after the warm-up landed (b8ea7fdd48), while the
same steps headless dropped from 53.8 to 18.4 s. In the GUI the warm-up and the commit run in two supervised
workers, and `Host/supervisor` gives a worker no LOCALAPPDATA and a private TEMP, so `tolerance_health` put each
worker's repair cache and lock in that worker's own temp folder: the commit never saw the warm-up's entry nor
waited for its lock, and both repaired the body cold side by side. Now the supervisor hands every worker the host's
cache folder (`tolerance_health.CACHE_ENV`).

Second part: a cache hit lost the repair's validity verdict, so the commit checked the whole 2172-face result again
(isValid 2.1 s); the entry now carries it.
"""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from foamcad.cad import tolerance_health as th
from Host.protocol import ResourceLimits, WorkerRequest
from Host.supervisor import WorkerState, WorkerSupervisor

DUMP_ENVIRONMENT = (
    "import os, json, pathlib\n"
    "p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
    "(p / 'env.json').write_text(json.dumps(dict(os.environ)), encoding='utf-8')\n"
)


def _request(workspace):
    return WorkerRequest(
        "request-" + workspace, workspace, (sys.executable, "-c", DUMP_ENVIRONMENT), workspace, (), ("out/env.json",),
        ResourceLimits(wall_seconds=60, cpu_seconds=30, memory_bytes=512 * 1024**2, output_bytes=1024 * 1024,
                       process_count=2), {})


class SharedCacheFolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "sources").mkdir()
        self.local = str(self.root / "LocalAppData")
        host = {k: v for k, v in os.environ.items() if k.upper() not in ("LOCALAPPDATA", th.CACHE_ENV)}
        host["LOCALAPPDATA"] = self.local
        self.supervisor = WorkerSupervisor(self.root / "workspaces", allowed_executables=(Path(sys.executable),),
                                           base_environment=host, poll_seconds=0.01)

    def worker_environment(self, workspace):
        result = self.supervisor.run(_request(workspace), source_root=self.root / "sources")
        self.assertIs(result.state, WorkerState.SUCCEEDED, result.detail)
        return json.loads((self.root / "workspaces" / workspace / "out" / "env.json").read_text(encoding="utf-8"))

    def test_two_workers_resolve_the_hosts_cache_folder(self):
        """The warm-up's worker and the commit's worker: one folder (one entry, one lock), the host's own."""
        first, second = self.worker_environment("warm"), self.worker_environment("commit")
        host_folder = os.path.join(self.local, "FoamCAD", "repair-cache")
        self.assertNotEqual(first["TEMP"], second["TEMP"])                 # private temp folders, as before
        self.assertNotIn("LOCALAPPDATA", {k.upper() for k in first})       # still not passed on
        self.assertEqual(th.cache_dir(first), host_folder)                 # was: <warm workspace>/tmp/FoamCAD/...
        self.assertEqual(th.cache_dir(second), host_folder)                # was: <commit workspace>/tmp/FoamCAD/...

    def test_without_localappdata_the_host_temp_folder_is_shared_not_the_workers(self):
        self.supervisor.base_environment = {k: v for k, v in self.supervisor.base_environment.items()
                                            if k.upper() != "LOCALAPPDATA"}
        environment = self.worker_environment("warm")
        self.assertEqual(th.cache_dir(environment), os.path.join(tempfile.gettempdir(), "FoamCAD", "repair-cache"))

    def test_a_folder_the_host_was_given_is_passed_on(self):
        given = str(self.root / "given-cache")
        self.supervisor.base_environment = dict(self.supervisor.base_environment, **{th.CACHE_ENV: given})
        self.assertEqual(th.cache_dir(self.worker_environment("warm")), given)


class _Stored:
    """A repaired shape double: `exportBinary` writes a file, `Part.Shape().importBinary` reads it back."""

    def exportBinary(self, path):  # noqa: N802 - Part API name
        Path(path).write_bytes(b"brep")


class _Loaded:
    def importBinary(self, path):  # noqa: N802 - Part API name
        self.path = path


class CachedValidityTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="p3762v_")
        env = mock.patch.dict(os.environ, {th.CACHE_ENV: self.folder})
        env.start()
        self.addCleanup(env.stop)
        self.proven = []
        proven = mock.patch.object(th, "_proven", lambda shape: self.proven.append(shape) or shape)
        proven.start()
        self.addCleanup(proven.stop)

    def read_back(self, key):
        part = types.ModuleType("Part")
        part.Shape = _Loaded
        with patch_modules({"Part": part}):
            return th._cache_get(key)

    def test_an_entry_the_repair_judged_valid_is_trusted_where_it_is_read(self):
        th._cache_put("kvalid", _Stored(), {"h": 1}, {"r": 2}, valid=True)
        fixed, heal, again = self.read_back("kvalid")
        self.assertEqual((heal, again), ({"h": 1}, {"r": 2}))
        self.assertEqual(self.proven, [fixed])                              # was: [], isValid again (2.1 s)

    def test_an_entry_never_judged_is_checked_as_before(self):
        th._cache_put("kplain", _Stored(), {"h": 1}, None)
        self.assertIsNotNone(self.read_back("kplain"))
        self.assertEqual(self.proven, [])

    def test_the_repair_records_its_verdict_by_route(self):
        stored = []
        with mock.patch.object(th, "_cache_put", lambda key, fixed, heal, again, valid=False: stored.append(valid)), \
                mock.patch("foamcad.cad.closure_health.unclosed", lambda shape: 0):
            with mock.patch.object(th, "_baked_then_healed", lambda shape: ("baked", {"h": 1}, {"r": 1})):
                th._repaired(object(), "k1", True)                          # judged valid by `_baked_then_healed`
            with mock.patch.object(th, "_baked_then_healed", lambda shape: None), \
                    mock.patch.object(th, "healed", lambda shape: ("healed", {"h": 1})):
                th._repaired(object(), "k2", True)                          # heal alone: never judged
        self.assertEqual(stored, [True, False])


if __name__ == "__main__":
    unittest.main()
