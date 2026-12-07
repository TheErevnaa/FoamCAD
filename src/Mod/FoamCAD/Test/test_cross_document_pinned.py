"""G-H7 (b9): a command that takes objects from another open document runs in the GUI process.

A worker holds a replica of the bound document only, so CAD.ASSEMBLY.INSERT source_document='H7Bolt' refused there
with "source document 'H7Bolt' is not open" although the document is open in the GUI.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade.envelope import ExecutionMode  # noqa: E402
from foamcad.sched import scheduler as sched  # noqa: E402


def scheduler(bound="H7Asm"):
    s = object.__new__(sched.Scheduler)
    s._is_instant = lambda _id: False
    s.facade = types.SimpleNamespace(document=types.SimpleNamespace(Name=bound))
    return s


def command(cid, **params):
    return types.SimpleNamespace(command_id=cid, mode=ExecutionMode.EXECUTE, params=params)


class CrossDocumentTests(unittest.TestCase):
    def test_a_source_in_another_document_is_pinned(self):
        s = scheduler()
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Bolt",
                                            source_document="H7Bolt")), "pinned")
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.REPLACE", source="Bolt", source_document="H7Bolt")),
                         "pinned")
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm",
                                            sources=["Plate", {"object": "Bolt", "document": "H7Bolt"}])), "pinned")
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm",
                                            source={"object": "Bolt", "document": "H7Bolt"})), "pinned")

    def test_an_assembly_op_on_a_document_linking_out_is_pinned(self):
        s = scheduler()
        asm = types.SimpleNamespace(Name="H7Asm")
        s.facade.document.getDependentDocuments = lambda: [asm, types.SimpleNamespace(Name="H7Bolt")]
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", targets=["B2"],
                                            configuration="M10")), "pinned")
        # BUG-3917: any command of it; a replica in the temporary folder breaks the links' relative paths
        self.assertEqual(s.classify(command("DIRECT.MOVE.BODY", base="B2")), "pinned")
        s.facade.document.getDependentDocuments = lambda: [asm]
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", targets=["B2"])), "routed")
        self.assertEqual(s.classify(command("DIRECT.PULL.PLANAR")), "routed")

    def test_the_bound_document_or_no_document_still_routes(self):
        s = scheduler()
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Bolt",
                                            source_document="H7Asm")), "routed")
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Bolt")), "routed")
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Bolt",
                                            source_document=None)), "routed")
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.INSERT", assembly="Asm",
                                            sources=["Plate", {"object": "Bolt"}])), "routed")
        self.assertEqual(s.classify(types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR",
                                                          mode=ExecutionMode.EXECUTE)), "routed")


if __name__ == "__main__":
    unittest.main()


class ReplicaRegistryTests(unittest.TestCase):
    """PLAN-024 BUG-2985: OCCURRENCE.CONFIGURE refused "PartB has no configuration 'Mcp2' (defined: none)" while the
    card listed Mcp2: the routed command ran on a replica whose saved metadata predates PARAM.CONFIG.ADD. The running
    facade's region table carries the registry; the handler reads it for a part in its own document."""

    def test_the_running_table_wins_over_stale_document_metadata(self):
        from foamcad.cad import occurrence_config as OC
        from foamcad.param.registry import REGISTRY_ATTRIBUTE, ParameterRegistry
        from foamcad.revision.persistence import DOCUMENT_PROPERTY, RegionTable

        part = types.SimpleNamespace(Document=types.SimpleNamespace(**{DOCUMENT_PROPERTY: ""}), Label="PartB")
        self.assertEqual(OC.configurations_of(part)["configurations"], [])   # what the replica's metadata says
        live = RegionTable()
        registry = ParameterRegistry()
        registry.configurations = [{"name": "Mcp2", "values": {}, "suppressed": [], "properties": {"part_number": "Z"}}]
        setattr(live, REGISTRY_ATTRIBUTE, registry)
        self.assertEqual([c["name"] for c in OC.configurations_of(part, live)["configurations"]], ["Mcp2"])
        self.assertEqual(OC.configurations_of(part, RegionTable())["configurations"], [])  # no registry: the document
