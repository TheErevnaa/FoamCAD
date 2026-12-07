# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named regions survive save/reopen and native Undo/Redo (TI-F-001, TI-E-002)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.param import Parameter, ParameterRegistry  # noqa: E402
from foamcad.param.registry import REGISTRY_ATTRIBUTE, registry_of  # noqa: E402
from foamcad.param import new_parameter_id  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import from_json, to_json  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    TopologicalEntityRef,
    new_surface_region_id,
)


class FakeObject(types.SimpleNamespace):
    def addProperty(self, _type, name, *_args):
        setattr(self, name, "")

    def setPropertyStatus(self, *_args):
        pass


class FakeDocument:
    """App.Document's object store plus a linear undo stack of whole states."""

    def __init__(self):
        self.objects = {}
        self.undo, self.redo = [], []
        self._before = None

    def getObject(self, name):
        return self.objects.get(name)

    def addObject(self, _type, name):
        self.objects[name] = FakeObject(Name=name)
        return self.objects[name]

    def _state(self):
        return {k: dict(vars(v)) for k, v in self.objects.items()}

    def _load(self, state):
        self.objects = {k: FakeObject(**v) for k, v in state.items()}

    def openTransaction(self, _label):
        self._before = self._state()

    def commitTransaction(self):
        if self._state() != self._before:
            self.undo.append(self._before)
            self.redo.clear()

    def abortTransaction(self):
        self._load(self._before)

    def do_undo(self):
        self.redo.append(self._state())
        self._load(self.undo.pop())

    def do_redo(self):
        self.undo.append(self._state())
        self._load(self.redo.pop())


class RoundTripTests(unittest.TestCase):
    def test_parameters_and_selections_survive(self):
        table = RegionTable()
        registry = ParameterRegistry()
        registry.add(Parameter(param_id=new_parameter_id(),
                               names=NameTriple.from_display("Inlet Width"),
                               value=12.0, default=10.0, minimum=1.0, unit="mm"))
        setattr(table, REGISTRY_ATTRIBUTE, registry)
        restored = from_json(to_json(table))
        (parameter,) = list(registry_of(restored))
        self.assertEqual(parameter.export_name, "inlet_width")
        self.assertEqual(parameter.value, 12.0)
        self.assertEqual(parameter.minimum, 1.0)


class UndoAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.document = FakeDocument()
        self.regions = RegionTable()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=self.regions,
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.document)
        self.region = SemanticRegion(sem_id=new_surface_region_id(),
                                     names=NameTriple.from_display("Inlet"),
                                     role=SemanticRole.INLET,
                                     intent=PublishIntent.PUBLISH_AS_SURFACE)

    def _commit(self, geometry, change):
        from copy import deepcopy
        before = deepcopy(vars(self.regions))
        parent = self.facade.head
        child = self.facade._graph.branch(actor="user")
        self.facade._carry_membership(parent, child.rev_id)
        self.document.openTransaction("x")
        if geometry:
            self.document.addObject("Part::Feature", "Geo%d" % len(self.document.objects))
        change(child.rev_id)
        self.facade._record_semantics(child.rev_id, parent, before)
        self.document.commitTransaction()
        self.facade._graph.commit(child.rev_id, advance_head=True)

    def _checkpoint(self):
        # What the history observer does after a native Undo/Redo.
        revision = self.facade._graph.branch(actor="human")
        self.facade._graph.commit(revision.rev_id)
        self.facade.sync_semantics_from_document()

    def _members(self):
        membership = self.regions.memberships.get((self.region.sem_id, self.facade.head))
        return [] if membership is None else sorted(m.subelement for m in membership.members)

    def _name(self, rev):
        self.regions.add_region(self.region)
        self.regions.membership(self.region.sem_id, rev).add(
            TopologicalEntityRef("Box", "Face1", "doc"))

    def test_naming_is_its_own_undo_step(self):
        self._commit(True, lambda rev: None)
        self._commit(False, self._name)
        self.assertEqual(len(self.document.undo), 2)
        self.document.do_undo()
        self._checkpoint()
        self.assertNotIn(self.region.sem_id, self.regions.regions)
        self.assertEqual(len(self.document.objects), 1)      # geometry kept
        self.document.do_redo()
        self._checkpoint()
        self.assertEqual(self._members(), ["Face1"])

    def test_undo_of_geometry_restores_names_at_that_point(self):
        self._commit(True, lambda rev: None)
        self._commit(False, self._name)
        self._commit(True, lambda rev: self.regions.membership(
            self.region.sem_id, rev).add(TopologicalEntityRef("Box", "Face9", "doc")))
        self.document.do_undo()
        self._checkpoint()
        self.assertEqual(self._members(), ["Face1"])
        self.document.do_redo()
        self._checkpoint()
        self.assertEqual(self._members(), ["Face1", "Face9"])


if __name__ == "__main__":
    unittest.main()
