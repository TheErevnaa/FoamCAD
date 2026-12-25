# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3576: document_create / document_open in a FoamCAD window that already holds other documents says so (two
clients ended up in one instance, their documents mixed, one was lost), and the launcher says on its console that
it focused a running FoamCAD instead of starting one. Plain CPython."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.agent.app_endpoint import AppEndpoint, shared_window_note  # noqa: E402
from test_app_endpoint import _Host  # noqa: E402

_LAUNCHER = Path(__file__).resolve().parents[4] / "Launch-FoamCAD.ps1"


class SharedWindowNote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.host = _Host(self.tmp.name)
        self.endpoint = AppEndpoint(self.host, endpoint_id="app-test")

    def call(self, method, **args):
        return self.endpoint.handle_message({"type": "app", "method": method, "args": args})["result"]

    def test_create_beside_another_document_warns(self):
        note = self.call("create")["shared_window"]
        self.assertIn("also holds A", note)
        self.assertIn(str(os.getpid()), note)
        self.assertIn("-NewInstance", note)

    def test_alone_says_nothing(self):
        self.host.docs.clear()
        self.assertNotIn("shared_window", self.call("create"))
        self.assertEqual(shared_window_note([], 1), "")

    def test_reopening_an_open_document_does_not_warn(self):
        self.assertNotIn("shared_window", self.call("open", path=self.host.docs["A"]))

    def test_launcher_says_it_focused_a_running_instance(self):
        text = _LAUNCHER.read_text(encoding="utf-8")
        focus = text[text.index("Focused existing instance"):]
        self.assertIn('Write-Host "FoamCAD is already running', focus[:focus.index("return")])

    @unittest.skipUnless(sys.platform == "win32", "PowerShell launcher")
    def test_launcher_never_writes_its_log_into_a_model(self):
        """BUG-5085: two models dropped on Launch-FoamCAD.bat; the log went into the second, which then no longer
        opened. The copy here has no FoamCAD beside it, so the launcher logs, says what is missing and stops."""
        root = Path(self.tmp.name) / "repo"
        log = root / "build" / "release" / "bin" / "launch.log"
        log.parent.mkdir(parents=True)
        for name in ("Launch-FoamCAD.ps1", "Launch-FoamCAD.bat"):
            shutil.copy(_LAUNCHER.with_name(name), root / name)
        models = [root / "first model.foamcad", root / "second.foamcad"]
        for model in models:
            model.write_bytes(b"model")
        subprocess.run(["cmd", "/c", str(root / "Launch-FoamCAD.bat"), *map(str, models)], capture_output=True,
                       timeout=60, stdin=subprocess.DEVNULL, check=False,
                       env={**os.environ, "EREVNAA_TAB_ID": "test"})  # does not touch a FoamCAD that is running
        self.assertEqual([model.read_bytes() for model in models], [b"model", b"model"])
        text = log.read_text(encoding="utf-8", errors="replace")
        self.assertIn("Arguments: %s %s" % tuple(models), text)
        self.assertIn("FATAL: Missing FoamCAD runtime dependency", text)


if __name__ == "__main__":
    unittest.main()
