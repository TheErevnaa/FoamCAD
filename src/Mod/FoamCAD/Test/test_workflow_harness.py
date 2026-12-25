# SPDX-License-Identifier: LGPL-2.1-or-later
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from foamcad.agent.codec import encode, decode, OutputRef, resolve
from foamcad.agent.job import JobManager, JobStep, JobError
from foamcad.agent import persistence
from foamcad.agent.persistence import snapshot, restore, save_to_document, load_from_document
from foamcad.facade import Facade, Quantity, EntityRef, Command, Actor, Source
from foamcad.cad.support_reference import SupportReference
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph, OperationJournal
from foamcad.semantic import RegionTable, GeometricSignature, SurfaceType
from foamcad.semantic.ids import SemanticId, IdKind
from foamcad.naming import register_all
from _interpreter import python_interpreter


def facade():
    result = Facade(graph=RevisionGraph(), journal=OperationJournal(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(result)
    return result


def fresh_graph(model):
    """The graph encoded from scratch, without the row cache."""
    cache = persistence._ENCODED.pop(model._graph, None)
    try:
        return json.loads(json.dumps(persistence._encoded_graph(model._graph)))
    finally:
        if cache is not None:
            persistence._ENCODED[model._graph] = cache


class HarnessTests(unittest.TestCase):
    def test_typed_nested_roundtrip_and_reserved_keys(self):
        value = {"$type": "user-data", "qty": Quantity(25, "mm"), "bool": False,
                 "nested": ([OutputRef("box"), EntityRef("object", "Box"),
                             SupportReference("Assembly", "Box", "Face3")], None)}
        self.assertEqual(decode(json.loads(json.dumps(encode(value)))), value)
        with self.assertRaises(TypeError):
            encode(object())
        with self.assertRaises(ValueError):
            encode(float("nan"))

    def test_output_resolution_is_exact_and_missing_fails(self):
        self.assertEqual(resolve({"base": OutputRef("box")}, {"box": [EntityRef("object", "Box001")]}), {"base": "Box001"})
        with self.assertRaises(ValueError):
            resolve(OutputRef("later"), {})

    def test_persisted_graph_journal_resume(self):
        first = facade()
        result = JobManager(first).run([JobStep("SEM.SURFACE.CREATE", {"name": "Inlet"})])
        self.assertTrue(result.ok)
        payload = json.loads(json.dumps(snapshot(first)))
        graph, journal = restore(payload)
        self.assertEqual(graph.to_dict(), first._graph.to_dict())
        self.assertEqual([v.to_dict() for v in journal], [v.to_dict() for v in first.journal])
        self.assertEqual(str(graph.head), result.final_head)

    def test_snapshot_reuses_encodings_but_matches_a_fresh_encode(self):
        # BUG-039: entries and revision rows keep their encoding between
        # rewrites; the result must never differ from encoding from scratch.
        model = facade()
        for name in ("Inlet", "Outlet", "Wall"):
            self.assertTrue(JobManager(model).run([JobStep("SEM.SURFACE.CREATE", {"name": name})]).ok)
            payload = snapshot(model)
            self.assertEqual(json.loads(json.dumps(payload["graph"])), fresh_graph(model))
            self.assertEqual(payload["journal"], encode([entry.to_dict() for entry in model.journal]))
        first = snapshot(model)["journal"]
        self.assertIs(snapshot(model)["journal"][0], first[0])

    def test_saved_text_is_a_plain_dump_although_rows_keep_their_text(self):
        # BUG-074: the property text splices each row's cached JSON instead of
        # dumping the whole history per step; it must be byte-identical.
        class Document:
            def addProperty(self, _type, name, *_args):
                setattr(self, name, "")

            def setPropertyStatus(self, *_args):
                pass

        model = facade()
        model._document = Document()
        for name in ("Inlet", "Outlet", "Wall"):
            self.assertTrue(JobManager(model).run([JobStep("SEM.SURFACE.CREATE", {"name": name})]).ok)
            text, payload = save_to_document(model, {"r": {"steps": ["x"]}}, workflow_version=2)
            self.assertEqual(text, json.dumps(payload, sort_keys=True, allow_nan=False))
            self.assertEqual(json.loads(text)["graph"], fresh_graph(model))

    def test_inventory_is_saved_as_a_delta_and_restores_exactly(self):
        # BUG-077: each row saved the whole body inventory, so the property
        # grew with revisions x objects.
        model = facade()
        for name in ("Inlet", "Outlet", "Wall", "Symmetry"):
            self.assertTrue(JobManager(model).run([JobStep("SEM.SURFACE.CREATE", {"name": name})]).ok)
        revisions = sorted(model._graph._revisions.values(), key=lambda r: r.created_ms)
        for i, revision in enumerate(revisions):
            revision.body_inventory = {f"Body{k}": {"label": f"Body{k}", "volume": float(k)}
                                       for k in range(200 + i)}
        revisions[-1].body_inventory.pop("Body3")
        revisions[-1].body_inventory["Body7"] = {"label": "Moved", "volume": 7.5}
        payload = json.loads(json.dumps(snapshot(model)))
        rows = payload["graph"]["items"]["revisions"]
        self.assertTrue(all("body_inventory" not in row["items"] for row in rows))
        self.assertLess(max(len(json.dumps(row)) for row in rows[1:]),
                        len(json.dumps(encode(revisions[0].body_inventory))))
        graph, _journal = restore(payload)
        self.assertEqual(graph.to_dict(), model._graph.to_dict())
        # Rows written before BUG-077 hold the whole inventory and still load.
        for row in rows:
            row["items"]["body_inventory"] = encode(
                model._graph.get(SemanticId.parse(row["items"]["rev_id"])).body_inventory)
            del row["items"]["body_inventory_delta"]
        self.assertEqual(restore(payload)[0].to_dict(), model._graph.to_dict())

    def test_remap_signature_survives_workflow_document_reload(self):
        class Document:
            def addProperty(self, _type, name, *_args):
                setattr(self, name, "")

            def setPropertyStatus(self, *_args):
                pass

        model = facade()
        signature = GeometricSignature(
            surface_type=SurfaceType.CYLINDER, area=31.5,
            centroid=(1.0, 2.0, 3.0), normal=(0.0, 0.0, 1.0),
            radius=5.0, loop_count=2, edge_count=4,
            edge_lengths=(2.0, 3.0), parent_body='Body',
            parent_volume=SemanticId.new(IdKind.VOLUME_REGION),
            neighbor_hashes=('adjacent',),
        )
        original_head = model.head
        result = model.execute(Command(
            'SEM.REMAP', Actor.USER, Source.GUI, original_head, 'remap-signature',
            params={'from_revision': str(original_head),
                    'after': {'Body.Face1': signature}},
        ))
        self.assertTrue(result.succeeded, result.message)
        document = Document()
        model._document = document
        save_to_document(model)
        graph, journal = load_from_document(document)
        self.assertEqual(graph.to_dict(), model._graph.to_dict())
        remap = next(entry for entry in journal if entry.command_id == 'SEM.REMAP')
        self.assertEqual(remap.params['after']['Body.Face1'], signature)
        self.assertEqual(remap.params['after']['Body.Face1'].surface_type,
                         SurfaceType.CYLINDER)

    def test_captured_revision_rejects_intervening_edit(self):
        model = facade()
        before = model.head
        jobs = JobManager(model)
        jobs.run([JobStep("SEM.SURFACE.CREATE", {"name": "Inlet"})])
        with self.assertRaises(JobError):
            jobs.run([JobStep("SEM.SURFACE.CREATE", {"name": "Outlet"})], expected_revision=before)

    def test_step_codec_preserves_units_without_replaying_confirmation(self):
        step = JobStep("CAD.PAD", {"length": Quantity(10, "mm"), "base": OutputRef("sketch")}, step_id="pad")
        restored = JobStep.from_dict(json.loads(json.dumps(step.to_dict())))
        self.assertEqual(restored.params, step.params)
        self.assertEqual(restored.step_id, "pad")
        self.assertIsNone(restored.confirmation)

    def test_real_stdio_client(self):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "workflow_state"}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "python", "arguments": {"code": "raise RuntimeError()"}}},
        ]
        # The timeout only guards against a server that never exits on end of input; it is not a speed claim.
        # 30 s was exceeded under full-suite load (interpreter start plus imports, INT run), so it is generous.
        process = subprocess.run([python_interpreter(), "-m", "foamcad.agent.mcp", "--metadata-only"], input="\n".join(json.dumps(v) for v in messages) + "\n", text=True, capture_output=True, env=env, timeout=300)
        self.assertEqual(process.returncode, 0, process.stderr)
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual(len(replies), 4)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("workflow_preview", [tool["name"] for tool in replies[1]["result"]["tools"]])
        self.assertIn("revision", replies[2]["result"]["structuredContent"])
        self.assertEqual(replies[3]["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
