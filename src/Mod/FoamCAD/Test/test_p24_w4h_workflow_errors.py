# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-H: workflow refusals (BUG-2820 missing recipe, BUG-2821 workflow_put validation, BUG-2904 bundle
and checkpoint id messages), on WorkflowService and through the headless MCP server's error payload."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
from foamcad.agent.mcp import Server, _error_payload  # noqa: E402
from foamcad.agent.workflow import STEP_KEYS, WorkflowService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def step(op="CAD.PAD", step_id="pad", **extra):
    return {"command_id": op, "schema_version": 1, "params": {}, "step_id": step_id, **extra}


def service():
    facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    facade.register("CAD.PAD", lambda ctx: None)
    facade.register("CAD.BATCH", lambda ctx: None)
    return WorkflowService(facade)


class MissingRecipe(unittest.TestCase):
    """BUG-2820."""

    def setUp(self):
        self.s = service()
        self.head = str(self.s.facade.head)
        self.s.put("kept", [step()], self.head)

    def assert_readable(self, call):
        with self.assertRaises(ValueError) as caught:
            call()
        text = str(caught.exception)
        self.assertNotEqual(text, "'nope'")
        self.assertIn("Unknown recipe name 'nope'", text)
        self.assertIn("'kept'", text)
        self.assertIn("workflow_state", text)
        return caught.exception

    def test_run_preview_edit_suppress(self):
        self.assert_readable(lambda: self.s.run("nope", self.head))
        self.assert_readable(lambda: self.s.run("nope", self.head, preview=True))
        self.assert_readable(lambda: self.s.edit("nope", [step()], self.head))
        self.assert_readable(lambda: self.s.suppress("nope", "pad", self.head))

    def test_no_recipes_saved(self):
        empty = service()
        with self.assertRaises(ValueError) as caught:
            empty.recipe("nope")
        self.assertIn("this document has no saved recipes", str(caught.exception))

    def test_payload_names_the_argument(self):
        exc = self.assert_readable(lambda: self.s.run("nope", self.head))
        payload = _error_payload(exc, {"name": "nope", "expected_revision": self.head})
        self.assertEqual(payload["code"], "INVALID_INPUT")
        self.assertIn("name", payload["error"]["parameters"])

    def test_known_recipe_still_returned(self):
        self.assertEqual(self.s.recipe("kept")["steps"][0]["command_id"], "CAD.PAD")


class SecondSetWarning(unittest.TestCase):  # OD-8 (D-B093-1)
    def test_bodies_the_model_already_holds(self):
        from foamcad.agent.workflow import bodies_present, second_set_warning
        steps = [{"command_id": "CAD.PRIMITIVE.CREATE", "params": {"name": "Block"}},
                 {"command_id": "CAD.PRIMITIVE.CREATE", "params": {"name": "Boss"}},
                 {"command_id": "CAD.BOOLEAN.FUSE", "params": {"$type": "mapping", "items": {"name": "Housing"}}},
                 {"command_id": "CAD.MEASURE", "params": {}}]
        self.assertEqual(bodies_present(steps, {"Block", "Housing", "Housing001"}), ["Block", "Housing"])
        self.assertEqual(bodies_present(steps, set()), [])
        self.assertIn("already holds Block, Housing", second_set_warning(["Block", "Housing"]))


class PlainRefusals(unittest.TestCase):  # D-B093-2
    def test_a_recipe_saved_on_another_state_says_so(self):
        s = service()
        head = str(s.facade.head)
        s.put("old", [step()], head)
        s.store.put("old", {**s.recipe("old"), "base_revision": "an-earlier-revision"})
        with self.assertRaises(Exception) as caught:
            s.run("old", head, preview=True)
        self.assertIn("saved on an earlier state of the model", str(caught.exception))

    def test_a_missing_checkpoint_names_no_folder(self):
        s = service()
        with tempfile.TemporaryDirectory() as folder:
            s.checkpoint_directory = Path(folder)
            with self.assertRaises(ValueError) as caught:
                s.restore_checkpoint("033aa2fe-0000-4000-8000-000000000000")
        text = str(caught.exception)
        self.assertIn(".workflow folder", text)
        self.assertNotIn(folder, text)
        self.assertNotIn("033aa2fe-0000", text)


class PutValidation(unittest.TestCase):
    """BUG-2821."""

    def setUp(self):
        self.s = service()
        self.head = str(self.s.facade.head)

    def refused(self, steps, name="bad"):
        with self.assertRaises(ValueError) as caught:
            self.s.put(name, steps, self.head)
        self.assertNotIn(name, self.s.recipes)
        return caught.exception

    def test_unregistered_operation(self):
        for op in ("CAD.NO_SUCH", "NATIVE.PART", "CAD.FILLET"):  # CAD.FILLET: in the matrix, no handler here
            exc = self.refused([step(), step(op, "s2")])
            self.assertIn(repr(op), str(exc))
            self.assertIn("steps[1]", str(exc))
            self.assertEqual((exc.step_id, exc.step_index, exc.kind), ("s2", 2, op))

    def test_unregistered_batch_child(self):
        batch = step("CAD.BATCH", "b", params={"steps": [{"id": "c", "operation": "CAD.NO_SUCH", "params": {}}]})
        exc = self.refused([batch])
        self.assertIn("'CAD.NO_SUCH'", str(exc))

    def test_unknown_step_key(self):
        exc = self.refused([step(bogus_key=1)])
        self.assertIn("bogus_key", str(exc))
        self.assertIn("steps[0]", str(exc))

    def test_every_written_key_is_accepted(self):
        stored = self.s.put("ok", [step(note="n", group="g", fixed_reference=True, confirmed=False)], self.head)
        self.assertTrue(set(stored["steps"][0]) <= STEP_KEYS)
        self.assertEqual(stored["steps"][0]["group"], "g")

    def test_edit_refuses_before_branching(self):
        self.s.put("r", [step()], self.head)
        with self.assertRaises(ValueError):
            self.s.edit("r", [step("CAD.NO_SUCH")], self.head)
        self.assertEqual(self.s.recipes["r"]["steps"][0]["command_id"], "CAD.PAD")

    def test_static_validation_without_registry_is_unchanged(self):
        self.assertEqual(len(WorkflowService.validate_steps([step("CAD.NO_SUCH")])), 1)


class BundleAndCheckpointMessages(unittest.TestCase):
    """BUG-2904."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.s = service()

    def message(self, call):
        with self.assertRaises(ValueError) as caught:
            call()
        payload = _error_payload(caught.exception, {})
        self.assertEqual(payload["code"], "INVALID_INPUT")
        self.assertNotIn("Errno", payload["message"])
        return payload["message"]

    def test_missing_folder(self):
        missing = self.temp / "gone"
        text = self.message(lambda: self.s.open_bundle(str(missing)))
        self.assertIn(str(missing.resolve()), text)
        self.assertIn("does not exist", text)

    def test_folder_without_manifest(self):
        self.assertIn("no manifest.json", self.message(lambda: self.s.open_bundle(str(self.temp))))

    def test_unreadable_manifest(self):
        (self.temp / "manifest.json").write_text("{not json", encoding="utf-8")
        self.assertIn("cannot be read", self.message(lambda: self.s.open_bundle(str(self.temp))))

    def test_malformed_checkpoint_id(self):
        for bad in ("garbage", "", "1234"):
            text = self.message(lambda: self.s.restore_checkpoint(bad))
            self.assertIn("checkpoint_id %r" % bad, text)
            self.assertNotIn("hexadecimal", text)


class HeadlessServer(unittest.TestCase):
    """The same refusals as structured MCP results (isError, INVALID_INPUT), not -32602 or INTERNAL_FAILURE."""

    def call(self, server, tool, /, **arguments):
        reply = server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                               "params": {"name": tool, "arguments": arguments}})
        return reply["result"]

    def test_server_replies(self):
        s = service()
        server = Server(s)
        server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        head = str(s.facade.head)
        result = self.call(server, "workflow_run", name="nope", expected_revision=head)
        self.assertTrue(result["isError"])
        self.assertIn("Unknown recipe name 'nope'", result["structuredContent"]["message"])
        result = self.call(server, "workflow_put", name="x", steps=[step("CAD.NO_SUCH")], expected_revision=head)
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["kind"], "CAD.NO_SUCH")
        result = self.call(server, "workflow_restore", checkpoint_id="garbage")
        self.assertEqual(json.loads(result["content"][0]["text"])["code"], "INVALID_INPUT")


if __name__ == "__main__":
    unittest.main()
