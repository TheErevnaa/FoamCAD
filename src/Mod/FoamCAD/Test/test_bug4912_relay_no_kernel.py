# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4912 (BUG-4572 again): a relay MCP server answers its first calls without asking for the CAD kernel.

The server runs as its own process, as a client starts it (``--metadata-only``), with an import hook that notes
every request for FoamApp or a workbench kernel module and answers "no such module".
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCRIPT = r'''
import json, sys
sys.path.insert(0, sys.argv.pop(1))
asked = []
class Hook:
    def find_spec(self, name, path=None, target=None):
        if name in ("FoamApp", "FoamGui", "Part", "Sketcher", "Import", "Mesh"):
            asked.append(name)
            raise ModuleNotFoundError("No module named %r" % name, name=name)
sys.meta_path.insert(0, Hook())
from foamcad.agent import mcp
server = mcp.Server(mcp._service_from_arguments())
calls = [("initialize", {}), ("tools/list", {}), ("resources/list", {}),
         ("tools/call", {"name": "capabilities", "arguments": {"compact": True}}),
         ("tools/call", {"name": "document_list", "arguments": {}}),
         ("tools/call", {"name": "document_list", "arguments": {"scope": "samples"}})]
answers = []
for number, (method, params) in enumerate(calls, 1):
    before = len(asked)
    reply = server.dispatch({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
    answers.append({"call": [method, params], "asked": asked[before:], "reply": reply})
print("ANSWER " + json.dumps({"start": asked[:len(asked) - sum(len(a["asked"]) for a in answers)],
                              "answers": answers}, default=str))
'''


class RelayAsksForNoKernel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            environment = {**os.environ, "LOCALAPPDATA": folder,  # no open window is found
                           "FOAMCAD_USER_HOME": folder, "PYTHONIOENCODING": "utf-8"}
            environment.pop("FOAMCAD_PROJECT_DIR", None)
            done = subprocess.run([sys.executable, "-c", SCRIPT, str(ROOT), "--metadata-only"], env=environment,
                                  stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
        line = next((x for x in done.stdout.splitlines() if x.startswith("ANSWER ")), None)
        if line is None:
            raise AssertionError(done.stdout[-2000:] + done.stderr[-4000:])
        cls.result = json.loads(line[7:])

    def answer(self, number):
        return self.result["answers"][number]["reply"]

    def test_no_call_asks_for_it(self):
        self.assertEqual(self.result["start"], [])
        self.assertEqual({json.dumps(a["call"]): a["asked"] for a in self.result["answers"] if a["asked"]}, {})

    def test_initialize_still_tells_the_product_version(self):
        version = ElementTree.parse(ROOT / "Distribution" / "branding.xml").getroot().findtext("ExeVersion").strip()
        self.assertEqual(self.answer(0)["result"]["serverInfo"]["version"], version)

    def test_the_tools_are_listed(self):
        self.assertIn("capabilities", [tool["name"] for tool in self.answer(1)["result"]["tools"]])

    def test_capabilities_says_why_it_knows_no_add_ons(self):
        result = self.answer(3)["result"]
        self.assertFalse(result.get("isError"), result)
        value = json.loads(result["content"][0]["text"])
        self.assertTrue(value["operations"])
        self.assertEqual(value["addons"], [])
        self.assertIn("window", value["addons_note"])

    def test_the_file_lists_are_answered(self):
        for number, scope in ((4, "all"), (5, "samples")):
            result = self.answer(number)["result"]
            self.assertFalse(result.get("isError"), result)
            value = json.loads(result["content"][0]["text"])
            self.assertEqual(value["scope"], scope)
            if scope == "all":
                self.assertEqual(value["files"], [])
            self.assertEqual("user.cfg" in value.get("note", ""), scope == "all")  # the user folder is empty


class AddOnsOfTheWindow(unittest.TestCase):
    ROWS = [{"name": "Gears", "enabled": True}]

    def test_an_attached_relay_asks_its_window(self):
        from foamcad.agent import app_endpoint, mcp
        server = mcp.Server(service=mock.Mock())
        client = mock.Mock()
        client.call.return_value = {"addons": self.ROWS}
        with mock.patch.object(mcp, "_loaded_app", return_value=None), \
                mock.patch.object(server, "window_pid", return_value=7), \
                mock.patch.object(app_endpoint, "find_app_endpoint", return_value={"pid": 7}) as found, \
                mock.patch.object(app_endpoint, "AppClient", return_value=client):
            self.assertEqual(server.addons(), {"addons": self.ROWS})
        found.assert_called_once_with(7)
        client.call.assert_called_once_with("addons")
        client.close.assert_called_once_with()

    def test_an_older_window_is_named_as_the_reason(self):
        from foamcad.agent import app_endpoint, mcp
        from foamcad.agent.errors import CadApiError, ErrorCode
        server = mcp.Server(service=mock.Mock())
        client = mock.Mock()
        client.call.side_effect = CadApiError(ErrorCode.UNSUPPORTED_OPERATION, "answers only list")
        with mock.patch.object(mcp, "_loaded_app", return_value=None), \
                mock.patch.object(server, "window_pid", return_value=7), \
                mock.patch.object(app_endpoint, "find_app_endpoint", return_value={"pid": 7}), \
                mock.patch.object(app_endpoint, "AppClient", return_value=client):
            value = server.addons()
        self.assertEqual(value["addons"], [])
        self.assertIn("answers only list", value["addons_note"])

    def test_the_window_answers_from_its_own_application(self):
        from types import SimpleNamespace
        from foamcad import addons
        from foamcad.agent import app_endpoint
        app = SimpleNamespace(getUserAppDataDir=lambda: "C:/data", ParamGet=lambda group: group)
        endpoint = app_endpoint.AppEndpoint(SimpleNamespace(app=app))
        with mock.patch.object(addons, "report", return_value=self.ROWS) as report:
            reply = endpoint.handle_message({"type": "app", "method": "addons", "args": {}})
        self.assertEqual(reply, {"ok": True, "result": {"addons": self.ROWS}})
        report.assert_called_once_with(os.path.join("C:/data", "Mod"), addons.DISABLED_GROUP)


if __name__ == "__main__":
    unittest.main()
