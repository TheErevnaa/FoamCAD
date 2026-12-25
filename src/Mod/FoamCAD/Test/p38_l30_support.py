# SPDX-License-Identifier: LGPL-2.1-or-later
"""A headless document with its facade, for the p38_l30 checks."""
import FoamApp
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, Facade, Source
from foamcad.facade.envelope import ExecutionMode, Quantity
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.sched.state_mirror import families
from foamcad.semantic import RegionTable


def mm(value):
    return Quantity(float(value), "mm")


class Rig:
    def __init__(self):
        for name in [n for n in FoamApp.listDocuments() if n.startswith("P38L30")]:
            FoamApp.closeDocument(name)
        self.doc = FoamApp.newDocument("P38L30")
        self.doc.UndoMode = 1
        self.graph = RevisionGraph(root_actor="user")
        self.regions = RegionTable()
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        for family in families():
            family.register_all(self.facade)
        self.count = 0

    def run(self, operation, **params):
        self.count += 1
        return self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                           expected_revision=self.graph.head, idempotency_key=f"k{self.count}",
                                           params=params, mode=ExecutionMode.EXECUTE))

    def box(self, name="Box", x=0.0):
        result = self.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(20), width=mm(20), height=mm(10),
                          position=[mm(x), mm(0), mm(0)])
        assert result.succeeded, result.message
        return self.doc.getObject(name)

    def sketch(self, name):
        result = self.run("CAD.SKETCH.CREATE", plane="XY", name=name)
        assert result.succeeded, result.message
        return self.doc.getObject(name)
