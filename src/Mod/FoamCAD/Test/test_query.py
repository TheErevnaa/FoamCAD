# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the query facade and the ten §15.9 read models (Contract A.6).

Defends the properties §15.9 rests on, which are easy to state and easy to lose
one refactor at a time:

    Clients must not need to traverse arbitrary FoamCAD internals to build
    their UI or agent context.

    1. Every model is versioned.
    2. Every model is a pure read -- no document, table, graph, or journal is
       touched by asking.
    3. Every payload is JSON-serializable and deterministically ordered.
    4. Every model carries document and revision provenance.
    5. A query that cannot be answered refuses legibly rather than raising,
       returning None, or inventing an empty answer.

Runs without FoamCAD. The document is a stub throughout: the read models need
object *attributes* -- Name, Label, TypeId, State, OutList, Shape -- and not a
kernel, which is exactly why the package stays pure and this suite can be the
main defence rather than a smoke test.
"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry, default_policy  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.query import (  # noqa: E402
    MODEL_VERSIONS,
    PROVIDER_NAMES,
    Query,
    QueryError,
    QueryFacade,
    QueryStatus,
    QuerySpec,
    ReadModels,
    RefusalReason,
    Refused,
    SPECS,
    query_facade,
    register_all as register_queries,
)
from foamcad.revision import (  # noqa: E402
    ArtifactStatus,
    OperationJournal,
    RevisionGraph,
    SoftwareStamp,
)
from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionTable,
    ReviewState,
    RevisionMembership,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_publication_id,
    new_surface_region_id,
    new_volume_region_id,
)

STAMP = SoftwareStamp(foamcad="0.0.1", core="1.1.1", occt="7.8.1")


# -- stubs ----------------------------------------------------------------
#
# Deliberately minimal, and deliberately *not* mocks. A mock would assert that
# the read models call particular methods; what matters is that they read the
# attributes a real FoamCAD object exposes, and a stub with those attributes
# tests exactly that.


class _FakeBoundBox:
    def __init__(self, size=(100.0, 60.0, 40.0)):
        self.XMin = self.YMin = self.ZMin = 0.0
        self.XMax, self.YMax, self.ZMax = size


class _FakeShape:
    def __init__(self, faces=6, solids=1, volume=240000.0, area=24800.0):
        self.Faces = [object()] * faces
        self.Solids = [object()] * solids
        self.Shells = [object()] * solids
        self.Edges = [object()] * (faces * 2)
        self.Vertexes = [object()] * (faces + 2)
        self.Volume = volume
        self.Area = area
        self.ShapeType = "Solid"
        self.BoundBox = _FakeBoundBox()
        self.CenterOfMass = (50.0, 30.0, 20.0)

    def isNull(self):
        return False

    def isClosed(self):
        return True

    def isValid(self):
        return True


class _FakeObject:
    def __init__(self, name, *, label="", type_id="Part::Box", faces=6, state=(),
                 out_list=(), shape=True):
        self.Name = name
        self.Label = label or name
        self.TypeId = type_id
        self.State = list(state)
        self.OutList = list(out_list)
        self.InList = []
        self.Shape = _FakeShape(faces=faces) if shape else None
        self.Placement = None


class _FakeDocument:
    def __init__(self, objects, name="fcq", file_name=""):
        self.Name = name
        self.Label = name
        self.FileName = file_name
        self.Objects = list(objects)
        for obj in self.Objects:
            for dependency in obj.OutList:
                if obj not in dependency.InList:
                    dependency.InList.append(obj)

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


def _document():
    """A cut model: Block and Tool consumed by Result.

    Shaped this way because the interesting inventory facts only exist in a
    document with a Boolean: `top_level_objects` must exclude the operands, and
    a client that measured all three would double-count the volume.
    """
    block = _FakeObject("Block", label="Housing")
    tool = _FakeObject("Tool", type_id="Part::Cylinder", faces=3)
    result = _FakeObject(
        "Result", type_id="Part::Cut", faces=8, out_list=[block, tool]
    )
    return _FakeDocument([block, tool, result])


class _Selection:
    def __init__(self, entries):
        self._entries = entries

    def selection(self):
        return list(self._entries)


class _Jobs:
    def __init__(self, jobs):
        self._jobs = jobs

    def jobs(self):
        return list(self._jobs)


class _QueryCase(unittest.TestCase):
    """A wired query facade over a stub document and a populated region table."""

    def setUp(self):
        self.document = _document()
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user", software=STAMP)
        self.journal = OperationJournal()
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=self.journal,
            document=self.document,
        )
        register_naming(self.facade)

        self.inlet = self._region(
            "Inlet", SemanticRole.INLET, ["fcq#Result.Face1"],
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        self.walls = self._region(
            "Walls", SemanticRole.WALL,
            [f"fcq#Result.Face{i}" for i in range(2, 9)],
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        self.air = self._region(
            "Air", SemanticRole.FLUID_VOLUME, ["fcq#Result"],
            intent=PublishIntent.FLUID_VOLUME, kind="volume",
        )
        self.queries = query_facade(self.facade)

    # -- helpers ------------------------------------------------------

    def _region(self, name, role, members, *, intent=PublishIntent.AUTHORING_GEOMETRY,
                kind="surface", revision=None):
        sem_id = (
            new_volume_region_id() if kind == "volume" else new_surface_region_id()
        )
        region = SemanticRegion(
            sem_id=sem_id,
            names=NameTriple.from_display(name),
            role=role,
            intent=intent,
        )
        self.regions.add_region(region)
        revision = revision or self.graph.head
        membership = RevisionMembership(sem_id=sem_id, revision=revision)
        for reference in members:
            document, _, rest = str(reference).partition("#")
            obj, _, sub = rest.partition(".")
            membership.add(
                TopologicalEntityRef(object_name=obj, subelement=sub, document_name=document),
                GeometricSignature(
                    surface_type=SurfaceType.PLANE,
                    area=100.0,
                    centroid=(1.0, 2.0, 3.0),
                ),
            )
        self.regions.memberships[(sem_id, revision)] = membership
        return region

    def ask(self, query_id, **params):
        actor = params.pop("actor", Actor.USER)
        as_of = params.pop("as_of", None)
        return self.queries.ask(query_id, actor=actor, as_of=as_of, **params)

    def answer(self, query_id, **params):
        result = self.ask(query_id, **params)
        self.assertIs(
            result.status, QueryStatus.ANSWERED,
            f"{query_id} was not answered: {result.message} "
            f"({result.refusal.reason.value if result.refusal else '-'})",
        )
        return result.payload


# -- registration and catalogue ------------------------------------------


class TestRegistration(_QueryCase):
    """§15.9's models must be reachable the way commands are."""

    def test_all_ten_read_models_are_registered(self):
        self.assertEqual(len(self.queries), 10)
        self.assertEqual(len(MODEL_VERSIONS), 10)

    def test_register_all_returns_sorted_ids(self):
        facade = QueryFacade(ReadModels(graph=self.graph))
        bound = register_queries(facade)
        self.assertEqual(bound, sorted(bound))
        self.assertEqual(len(bound), 10)
        self.assertTrue(all(q.startswith("QUERY.") for q in bound))

    def test_every_spec_names_a_versioned_model(self):
        for spec in SPECS:
            self.assertIn(spec.model, MODEL_VERSIONS, spec.query_id)
            self.assertGreaterEqual(spec.model_version, 1)

    def test_summaries_carry_no_section_marks(self):
        """D-B048-8: the Inspect panel lists these summaries to the user."""
        for spec in SPECS:
            self.assertNotIn("§", spec.summary, spec.query_id)

    def test_every_model_has_exactly_one_query(self):
        """No model may be reachable under two IDs, and none may be orphaned."""
        models = [spec.model for spec in SPECS]
        self.assertEqual(sorted(models), sorted(MODEL_VERSIONS))

    def test_duplicate_registration_is_refused(self):
        facade = QueryFacade(ReadModels(graph=self.graph))
        register_queries(facade)
        with self.assertRaises(QueryError) as ctx:
            facade.register(SPECS[0])
        self.assertIn("already registered", str(ctx.exception))

    def test_spec_rejects_an_unversioned_model(self):
        with self.assertRaises(QueryError) as ctx:
            QuerySpec(
                query_id="QUERY.NOPE",
                model="not_a_model",
                summary="",
                handler=lambda models, query: {},
            )
        self.assertIn("MODEL_VERSIONS", str(ctx.exception))

    def test_spec_rejects_an_unknown_provider(self):
        with self.assertRaises(QueryError):
            QuerySpec(
                query_id="QUERY.NOPE",
                model="validation",
                summary="",
                handler=lambda models, query: {},
                requires_providers=frozenset({"telepathy"}),
            )

    def test_catalog_lists_every_query_with_its_requirements(self):
        catalog = self.queries.catalog()
        self.assertEqual(catalog["counts"]["queries"], 10)
        by_id = {row["query_id"]: row for row in catalog["queries"]}
        self.assertTrue(by_id["QUERY.DOCUMENT_INVENTORY"]["requires_document"])
        self.assertEqual(
            by_id["QUERY.CURRENT_SELECTION"]["requires_providers"], ["selection"]
        )
        self.assertFalse(by_id["QUERY.CURRENT_SELECTION"]["available"])
        self.assertTrue(by_id["QUERY.SEMANTIC_REGIONS"]["available"])

    def test_catalog_reports_the_capability_matrix_gap_honestly(self):
        """§6.8: a claim with no matrix row must not look like a certified one.

        Written when the eleven QUERY.* rows did not exist yet, so every query
        was a gap and the assertion was "all of them". The rows have since been
        added, which closes the gap for real -- so the honest assertion is that
        the reported gap matches the rows that are genuinely absent from the
        matrix, computed here from the registry rather than hard-coded. That
        keeps the test meaningful at zero gaps AND if a future query ships
        without a row.
        """
        registry = self.queries._capabilities
        expected = sorted(
            query_id
            for query_id in self.queries.query_ids()
            if registry is None or query_id not in registry
        )
        self.assertEqual(sorted(self.queries.capability_gaps()), expected)

        result = self.ask("QUERY.SEMANTIC_REGIONS")
        warned = any("Capability Assurance Matrix" in w for w in result.warnings)
        # A query that now HAS a row must not keep warning that it has none.
        self.assertEqual(warned, "QUERY.SEMANTIC_REGIONS" in expected)

    def test_read_model_catalog_reports_bindings_and_providers(self):
        catalog = self.queries.models.catalog()
        self.assertTrue(catalog["envelope"]["document_bound"])
        self.assertEqual(sorted(catalog["providers"]), sorted(PROVIDER_NAMES))
        self.assertEqual(len(catalog["models"]), 10)


# -- envelope, versioning, provenance ------------------------------------


class TestEnvelope(_QueryCase):
    """Contract A.6: plain data, versioned, with identity attached."""

    def test_every_model_answers_with_its_version(self):
        for query_id in self.queries.query_ids():
            if query_id in ("QUERY.CURRENT_SELECTION", "QUERY.REVISION_COMPARISON"):
                continue  # needs a provider / two revisions; covered separately
            with self.subTest(query=query_id):
                result = self.ask(query_id, **(
                    {"target": "Result"} if query_id == "QUERY.GEOMETRY_PROPERTIES" else {}
                ))
                self.assertIs(result.status, QueryStatus.ANSWERED, result.message)
                self.assertGreaterEqual(result.model_version, 1)
                self.assertEqual(
                    result.payload["model_version"], result.model_version,
                    "the payload's version must agree with the envelope's",
                )

    def test_every_model_carries_document_and_revision_provenance(self):
        for query_id in self.queries.query_ids():
            if query_id in ("QUERY.CURRENT_SELECTION", "QUERY.REVISION_COMPARISON"):
                continue
            with self.subTest(query=query_id):
                result = self.ask(query_id, **(
                    {"target": "Result"} if query_id == "QUERY.GEOMETRY_PROPERTIES" else {}
                ))
                provenance = result.provenance
                self.assertIsNotNone(provenance)
                self.assertEqual(provenance.head_revision, str(self.graph.head))
                if query_id != "QUERY.CAPABILITIES":
                    self.assertEqual(provenance.document, "fcq")
                    self.assertEqual(provenance.revision, str(self.graph.head))
                    self.assertTrue(provenance.is_head)

    def test_every_payload_is_json_serializable(self):
        """§15.9 read models cross process boundaries; a payload that will not
        serialize is a payload half the clients cannot have."""
        for query_id in self.queries.query_ids():
            if query_id == "QUERY.CURRENT_SELECTION":
                continue
            with self.subTest(query=query_id):
                result = self.ask(query_id, **_params_for(query_id, self.graph.head))
                json.dumps(result.to_dict())

    def test_answers_are_deterministic(self):
        """§20.5: repeated processing of one revision must not differ."""
        for query_id in self.queries.query_ids():
            if query_id == "QUERY.CURRENT_SELECTION":
                continue
            with self.subTest(query=query_id):
                params = _params_for(query_id, self.graph.head)
                first = json.dumps(self.ask(query_id, **params).to_dict(), sort_keys=True)
                second = json.dumps(self.ask(query_id, **params).to_dict(), sort_keys=True)
                self.assertEqual(first, second)

    def test_provenance_marks_a_historical_revision_as_not_head(self):
        parent = self.graph.head
        child = self.graph.branch(actor="user")
        self.graph.commit(child.rev_id, advance_head=True)
        result = self.ask("QUERY.SEMANTIC_REGIONS", revision=str(parent))
        self.assertEqual(result.provenance.revision, str(parent))
        self.assertEqual(result.provenance.head_revision, str(child.rev_id))
        self.assertFalse(result.provenance.is_head)

    def test_query_envelope_round_trips_to_plain_data(self):
        query = Query(
            query_id="QUERY.VALIDATION",
            actor=Actor.AGENT,
            source=Source.FOAMAGENT,
            params={"revision": str(self.graph.head)},
            request_id="r1",
        )
        payload = query.to_dict()
        json.dumps(payload)
        self.assertEqual(payload["actor"], "agent")
        self.assertEqual(payload["source"], "foamagent")


# -- purity ---------------------------------------------------------------


class TestPurity(_QueryCase):
    """§15.9 read models are reads. This is the property everything else rests on."""

    def test_no_query_mutates_the_region_table(self):
        before = copy.deepcopy(self.regions.regions)
        memberships_before = set(self.regions.memberships)
        for query_id in self.queries.query_ids():
            self.ask(query_id, **_params_for(query_id, self.graph.head))
        self.assertEqual(set(self.regions.memberships), memberships_before)
        self.assertEqual(sorted(map(str, self.regions.regions)), sorted(map(str, before)))
        for sem_id, region in self.regions.regions.items():
            self.assertEqual(region.display_name, before[sem_id].display_name)
            self.assertEqual(region.review_state, before[sem_id].review_state)

    def test_asking_about_a_revision_does_not_create_a_membership(self):
        """`RegionTable.membership()` creates on read. A query must not use it."""
        child = self.graph.branch(actor="user")
        self.graph.commit(child.rev_id, advance_head=True)
        before = len(self.regions.memberships)
        self.answer("QUERY.SEMANTIC_REGIONS")
        self.answer("QUERY.VALIDATION")
        self.answer("QUERY.DEPENDENCIES")
        self.assertEqual(len(self.regions.memberships), before)

    def test_no_query_mutates_the_revision_graph(self):
        before = len(self.graph)
        head = self.graph.head
        for query_id in self.queries.query_ids():
            self.ask(query_id, **_params_for(query_id, head))
        self.assertEqual(len(self.graph), before)
        self.assertEqual(self.graph.head, head)

    def test_no_query_appends_to_the_journal(self):
        """§21.1's journal records mutations. A read is not one."""
        before = len(self.journal)
        for query_id in self.queries.query_ids():
            self.ask(query_id, **_params_for(query_id, self.graph.head))
        self.assertEqual(len(self.journal), before)

    def test_payloads_are_detached_from_product_state(self):
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        payload["regions"][0]["display_name"] = "vandalised"
        payload["regions"][0]["members"].append("Result.Face99")
        again = self.answer("QUERY.SEMANTIC_REGIONS")
        self.assertNotEqual(again["regions"][0]["display_name"], "vandalised")
        self.assertNotIn("Result.Face99", again["regions"][0]["members"])

    def test_document_objects_are_not_modified(self):
        states = {o.Name: list(o.State) for o in self.document.Objects}
        labels = {o.Name: o.Label for o in self.document.Objects}
        for query_id in self.queries.query_ids():
            self.ask(query_id, **_params_for(query_id, self.graph.head))
        self.assertEqual({o.Name: list(o.State) for o in self.document.Objects}, states)
        self.assertEqual({o.Name: o.Label for o in self.document.Objects}, labels)


# -- refusal semantics ----------------------------------------------------


class TestRefusal(_QueryCase):
    """A read that cannot be answered says so as data, never as a traceback."""

    def test_unknown_query_is_refused_with_the_catalogue(self):
        result = self.ask("QUERY.NOT_A_THING")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.UNKNOWN_QUERY)
        self.assertIn("QUERY.VALIDATION", result.refusal.remedy)

    def test_missing_document_is_refused_not_faked(self):
        headless = query_facade(
            Facade(
                graph=RevisionGraph(root_actor="worker"),
                regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv(),
                journal=OperationJournal(),
            )
        )
        result = headless.ask("QUERY.DOCUMENT_INVENTORY")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.NO_DOCUMENT)
        self.assertEqual(result.payload, {})

    def test_missing_provider_is_refused_with_a_remedy(self):
        result = self.ask("QUERY.CURRENT_SELECTION")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.NO_PROVIDER)
        self.assertIn("providers=", result.refusal.remedy)

    def test_missing_required_parameter_is_refused(self):
        result = self.ask("QUERY.GEOMETRY_PROPERTIES")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)

    def test_unknown_object_is_not_found_not_empty(self):
        result = self.ask("QUERY.GEOMETRY_PROPERTIES", target="Nonexistent")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.NOT_FOUND)
        self.assertIn("Result", result.refusal.remedy)

    def test_unknown_revision_is_not_found(self):
        other = RevisionGraph(root_actor="user").head
        result = self.ask("QUERY.SEMANTIC_REGIONS", revision=str(other))
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.NOT_FOUND)

    def test_malformed_revision_is_a_bad_request(self):
        result = self.ask("QUERY.VALIDATION", revision="not-an-id")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)

    def test_a_broken_read_model_fails_rather_than_propagating(self):
        """A client's error path must be the same shape as its success path."""
        def explode(models, query):
            raise RuntimeError("kernel said no")

        facade = QueryFacade(ReadModels(graph=self.graph))
        facade.register(
            QuerySpec(
                query_id="QUERY.EXPLODES",
                model="validation",
                summary="",
                handler=explode,
            )
        )
        result = facade.ask("QUERY.EXPLODES")
        self.assertIs(result.status, QueryStatus.FAILED)
        self.assertIn("kernel said no", result.message)

    def test_refused_exception_carries_its_reason_to_the_result(self):
        def refuse(models, query):
            raise Refused(RefusalReason.NOT_FOUND, "gone", remedy="look elsewhere")

        facade = QueryFacade(ReadModels(graph=self.graph))
        facade.register(
            QuerySpec(query_id="QUERY.GONE", model="validation", summary="", handler=refuse)
        )
        result = facade.ask("QUERY.GONE")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.NOT_FOUND)
        self.assertEqual(result.refusal.remedy, "look elsewhere")

    def test_unknown_provider_name_is_rejected_at_construction(self):
        with self.assertRaises(QueryError):
            ReadModels(graph=self.graph, providers={"telepathy": object()})


# -- permission -----------------------------------------------------------


class TestPermission(_QueryCase):
    """§15.5: who is asking is a field, not a code path."""

    def test_the_selection_is_answered_wherever_a_session_binds_it(self):
        """BUG-2825: the matrix row is automation_safe, so an agent attached to the
        session reads the person's selection; what keeps a headless study or worker
        from acting on a highlight is that no selection provider is bound there."""
        selection = query_facade(
            self.facade, providers={"selection": _Selection(["fcq#Result.Face1"])}
        )
        for actor in Actor:
            with self.subTest(actor=actor):
                self.assertTrue(selection.ask("QUERY.CURRENT_SELECTION", actor=actor).answered)
        headless = query_facade(self.facade)
        for actor in (Actor.AGENT, Actor.STUDY, Actor.WORKER):
            with self.subTest(headless=actor):
                result = headless.ask("QUERY.CURRENT_SELECTION", actor=actor)
                self.assertIs(result.status, QueryStatus.REFUSED)
                self.assertIs(result.refusal.reason, RefusalReason.NO_PROVIDER)

    def test_every_actor_may_read_the_model_it_will_be_judged_on(self):
        for actor in Actor:
            with self.subTest(actor=actor):
                self.assertTrue(self.ask("QUERY.SEMANTIC_REGIONS", actor=actor).answered)
                self.assertTrue(self.ask("QUERY.VALIDATION", actor=actor).answered)
                self.assertTrue(self.ask("QUERY.CAPABILITIES", actor=actor).answered)

    def test_the_matrix_wins_when_it_carries_a_row(self):
        """Forward compatibility: when QUERY.* rows land, permission moves to
        the CSV without a line changing in the dispatcher."""
        registry = CapabilityRegistry.from_csv()
        borrowed = next(iter(registry)).operation_id
        facade = QueryFacade(
            ReadModels(graph=self.graph, capabilities=registry), capabilities=registry
        )
        spec = QuerySpec(
            query_id=borrowed,
            model="validation",
            summary="",
            handler=lambda models, query: models.validation(None),
            actors=frozenset(),  # the spec would refuse everyone
        )
        facade.register(spec)
        permitted, reason = facade.is_permitted(spec, actor=Actor.USER)
        expected, _ = registry.is_permitted(borrowed, actor="user")
        self.assertEqual(permitted, expected)
        self.assertNotIn("may not", reason if permitted else "")
        self.assertNotIn(borrowed, facade.capability_gaps())


# -- 1. document inventory ------------------------------------------------


class TestDocumentInventory(_QueryCase):

    def test_lists_every_object_with_identity_and_dependencies(self):
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        names = [row["name"] for row in payload["objects"]]
        self.assertEqual(names, ["Block", "Result", "Tool"])
        result = next(r for r in payload["objects"] if r["name"] == "Result")
        self.assertEqual(result["depends_on"], ["Block", "Tool"])
        self.assertEqual(result["type_id"], "Part::Cut")
        block = next(r for r in payload["objects"] if r["name"] == "Block")
        self.assertEqual(block["used_by"], ["Result"])
        self.assertEqual(block["label"], "Housing")

    def test_boolean_operands_are_not_top_level(self):
        """A client that measured all three would double-count the volume."""
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        self.assertEqual(payload["top_level"], ["Result"])
        self.assertEqual(payload["counts"]["top_level"], 1)
        self.assertEqual(payload["counts"]["objects"], 3)

    def test_reports_shape_measurements(self):
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        result = next(r for r in payload["objects"] if r["name"] == "Result")
        self.assertEqual(result["face_count"], 8)
        self.assertEqual(result["volume_mm3"], 240000.0)
        self.assertEqual(result["bounding_box"]["x_length"], 100.0)
        self.assertTrue(result["is_valid"])
        self.assertFalse(result["is_touched"])

    def test_links_objects_to_the_semantic_layer(self):
        """§12.18's join, done once here rather than in every client."""
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        result = next(r for r in payload["objects"] if r["name"] == "Result")
        self.assertIn(str(self.air.sem_id), result["regions"])
        self.assertIn(str(self.inlet.sem_id), result["regions"])
        self.assertEqual(payload["counts"]["named"], 1)

    def test_touched_and_invalid_objects_are_visible(self):
        self.document.Objects[2].State = ["Touched"]
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        self.assertEqual(payload["counts"]["touched"], 1)
        self.document.Objects[2].State = ["Invalid"]
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        self.assertEqual(payload["counts"]["invalid"], 1)

    def test_an_object_without_a_shape_is_reported_not_skipped(self):
        self.document.Objects.append(
            _FakeObject("Sheet", type_id="Spreadsheet::Sheet", shape=False)
        )
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        sheet = next(r for r in payload["objects"] if r["name"] == "Sheet")
        self.assertFalse(sheet["has_shape"])
        self.assertIsNone(sheet["volume_mm3"])
        self.assertEqual(payload["counts"]["objects"], 4)

    def test_counts_by_type(self):
        payload = self.answer("QUERY.DOCUMENT_INVENTORY")
        self.assertEqual(
            payload["by_type"],
            {"Part::Box": 1, "Part::Cut": 1, "Part::Cylinder": 1},
        )


# -- 2. geometry properties ----------------------------------------------


class TestGeometryProperties(_QueryCase):

    def test_whole_object_properties(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="Result")
        self.assertEqual(payload["object"]["name"], "Result")
        self.assertEqual(payload["shape"]["face_count"], 8)
        self.assertEqual(payload["shape"]["volume_mm3"], 240000.0)
        self.assertEqual(payload["shape"]["area_mm2"], 24800.0)
        self.assertEqual(payload["shape"]["center_of_mass"], [50.0, 30.0, 20.0])
        self.assertTrue(payload["shape"]["is_closed"])

    def test_accepts_the_reference_format_the_region_table_stores(self):
        for target in ("Result", "fcq#Result", "Result.Face1", "fcq#Result.Face1"):
            with self.subTest(target=target):
                result = self.ask("QUERY.GEOMETRY_PROPERTIES", target=target)
                # Subelement detail needs the geometry adapter, absent here;
                # what must hold is that the reference parses and resolves.
                self.assertIn(
                    result.status, (QueryStatus.ANSWERED, QueryStatus.REFUSED)
                )
                if result.answered:
                    self.assertEqual(result.payload["object"]["name"], "Result")

    def test_resolves_an_object_by_label(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="Housing")
        self.assertEqual(payload["object"]["name"], "Block")

    def test_reports_the_regions_that_claim_the_object(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="Result")
        self.assertIn(str(self.air.sem_id), payload["regions"])

    def test_empty_target_is_a_bad_request(self):
        result = self.ask("QUERY.GEOMETRY_PROPERTIES", target="   ")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)


# -- 3. current selection -------------------------------------------------


class TestCurrentSelection(_QueryCase):

    def facade_with(self, entries):
        return query_facade(self.facade, providers={"selection": _Selection(entries)})

    def test_resolves_string_references(self):
        queries = self.facade_with(["fcq#Result.Face1", "fcq#Result.Face2"])
        payload = queries.ask("QUERY.CURRENT_SELECTION").payload
        self.assertEqual(payload["counts"]["entries"], 2)
        self.assertEqual(payload["counts"]["faces"], 2)
        first = payload["entries"][0]
        self.assertEqual(first["object"], "Result")
        self.assertEqual(first["subelement"], "Face1")
        self.assertTrue(first["exists"])
        self.assertEqual(first["regions"], [str(self.inlet.sem_id)])

    def test_resolves_foamcad_shaped_selection_objects(self):
        class _Sel:
            DocumentName = "fcq"
            ObjectName = "Result"
            SubElementNames = ["Face2"]

        payload = self.facade_with([_Sel()]).ask("QUERY.CURRENT_SELECTION").payload
        entry = payload["entries"][0]
        self.assertEqual(entry["reference"], "fcq#Result.Face2")
        self.assertEqual(entry["regions"], [str(self.walls.sem_id)])

    def test_resolves_mapping_shaped_selection_entries(self):
        payload = self.facade_with(
            [{"document": "fcq", "object": "Result", "subelement": "Face1"}]
        ).ask("QUERY.CURRENT_SELECTION").payload
        self.assertEqual(payload["entries"][0]["kind"], "face")

    def test_a_stale_selection_is_reported_unresolved(self):
        payload = self.facade_with(["fcq#Deleted.Face1"]).ask(
            "QUERY.CURRENT_SELECTION"
        ).payload
        self.assertFalse(payload["entries"][0]["exists"])
        self.assertEqual(payload["counts"]["unresolved"], 1)

    def test_an_empty_selection_is_an_answer(self):
        payload = self.facade_with([]).ask("QUERY.CURRENT_SELECTION").payload
        self.assertEqual(payload["counts"]["entries"], 0)

    def test_entries_are_sorted(self):
        queries = self.facade_with(
            ["fcq#Result.Face3", "fcq#Block", "fcq#Result.Face1"]
        )
        payload = queries.ask("QUERY.CURRENT_SELECTION").payload
        self.assertEqual(
            [e["reference"] for e in payload["entries"]],
            ["fcq#Block", "fcq#Result.Face1", "fcq#Result.Face3"],
        )


# -- 4. semantic regions --------------------------------------------------


class TestSemanticRegions(_QueryCase):

    def test_reports_regions_and_their_membership_separately(self):
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        self.assertEqual(payload["counts"]["regions"], 3)
        inlet = next(r for r in payload["regions"] if r["display_name"] == "Inlet")
        self.assertEqual(inlet["sem_id"], str(self.inlet.sem_id))
        self.assertEqual(inlet["role"], "inlet")
        self.assertTrue(inlet["critical"])
        self.assertTrue(inlet["published"])
        self.assertEqual(inlet["member_count"], 1)
        self.assertEqual(inlet["members"], ["fcq#Result.Face1"])
        self.assertEqual(inlet["membership_status"], "current")

    def test_membership_is_per_revision(self):
        """§12.18: a new revision starts with no membership of its own."""
        child = self.graph.branch(actor="user")
        self.graph.commit(child.rev_id, advance_head=True)
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        self.assertEqual(payload["counts"]["regions"], 0)
        self.assertEqual(payload["counts"]["table_total"], 3)

    def test_a_historical_revision_can_be_read(self):
        parent = self.graph.head
        child = self.graph.branch(actor="user")
        self.graph.commit(child.rev_id, advance_head=True)
        payload = self.answer("QUERY.SEMANTIC_REGIONS", revision=str(parent))
        self.assertEqual(payload["counts"]["regions"], 3)
        self.assertEqual(payload["provenance"]["revision"], str(parent))

    def test_as_of_beats_the_parameter(self):
        parent = self.graph.head
        child = self.graph.branch(actor="user")
        self.graph.commit(child.rev_id, advance_head=True)
        result = self.ask(
            "QUERY.SEMANTIC_REGIONS", as_of=parent, revision=str(child.rev_id)
        )
        self.assertEqual(result.payload["provenance"]["revision"], str(parent))

    def test_grouped_counts_are_present_and_sorted(self):
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        self.assertEqual(payload["by_kind"], {"surfreg": 2, "volreg": 1})
        self.assertEqual(
            payload["by_role"], {"fluid_volume": 1, "inlet": 1, "wall": 1}
        )
        self.assertEqual(payload["counts"]["published"], 3)
        self.assertEqual(payload["counts"]["members"], 9)
        self.assertEqual(payload["export_names"], ["air", "inlet", "walls"])

    def test_review_state_is_visible(self):
        self.walls.review_state = ReviewState.PENDING_REVIEW
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        self.assertEqual(payload["pending_review"], [str(self.walls.sem_id)])
        self.assertEqual(payload["by_review_state"]["pending_review"], 1)

    def test_regions_are_ordered_deterministically(self):
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        keys = [(r["kind"], r["display_name"]) for r in payload["regions"]]
        self.assertEqual(keys, sorted(keys))

    def test_signature_area_is_reported_when_signatures_exist(self):
        payload = self.answer("QUERY.SEMANTIC_REGIONS")
        inlet = next(r for r in payload["regions"] if r["display_name"] == "Inlet")
        self.assertEqual(inlet["signature_count"], 1)
        self.assertEqual(inlet["total_area_mm2"], 100.0)


# -- 5. dependencies and stale state --------------------------------------


class TestDependencies(_QueryCase):

    def test_reports_the_whole_chain_in_order(self):
        payload = self.answer("QUERY.DEPENDENCIES")
        self.assertEqual(payload["chain"][0], "authoring_document")
        self.assertEqual(payload["chain"][-1], "report_revision")
        self.assertEqual(len(payload["chain"]), 9)
        self.assertEqual(set(payload["artifacts"]), set(payload["chain"]))

    def test_a_clean_model_is_current_up_to_validation(self):
        payload = self.answer("QUERY.DEPENDENCIES")
        for artifact in (
            "authoring_document", "evaluated_geometry",
            "semantic_memberships", "validation_evidence",
        ):
            self.assertEqual(payload["artifacts"][artifact], "CURRENT", artifact)

    def test_downstream_is_stale_until_something_says_otherwise(self):
        """§3.14: conservative broad invalidation. A stale mesh reported fresh
        is the §27 risk this exists to prevent."""
        payload = self.answer("QUERY.DEPENDENCIES")
        for artifact in ("mesh_revision", "solver_case_revision", "result_revision"):
            self.assertNotEqual(payload["artifacts"][artifact], "CURRENT")
        self.assertIn("mesh_revision", payload["stale"])

    def test_a_touched_feature_makes_geometry_stale(self):
        self.document.Objects[2].State = ["Touched"]
        payload = self.answer("QUERY.DEPENDENCIES")
        self.assertNotEqual(payload["artifacts"]["evaluated_geometry"], "CURRENT")
        self.assertEqual(payload["evidence"]["touched_objects"], ["Result"])
        self.assertFalse(payload["publishable"])

    def test_an_empty_published_region_makes_memberships_unhealthy(self):
        empty = self._region(
            "Outlet", SemanticRole.OUTLET, [], intent=PublishIntent.PUBLISH_AS_SURFACE
        )
        payload = self.answer("QUERY.DEPENDENCIES")
        self.assertNotEqual(payload["artifacts"]["semantic_memberships"], "CURRENT")
        self.assertIn(str(empty.sem_id), payload["evidence"]["unhealthy_regions"])
        self.assertIn("NAME.EMPTY_REGION", payload["evidence"]["blocking_findings"])

    def test_the_evidence_behind_the_verdict_travels_with_it(self):
        payload = self.answer("QUERY.DEPENDENCIES")
        evidence = payload["evidence"]
        for key in (
            "touched_objects", "invalid_objects", "unhealthy_regions",
            "blocking_findings", "ungoverned_mutations", "external_mutations",
            "revision_status", "validation_status",
        ):
            self.assertIn(key, evidence)

    def test_revision_context_is_reported(self):
        child = self.graph.branch(actor="user")
        self.graph.commit(child.rev_id, advance_head=True)
        payload = self.answer("QUERY.DEPENDENCIES")
        self.assertEqual(payload["revision"]["head"], str(self.graph.head))
        self.assertEqual(payload["revision"]["depth"], 1)
        self.assertEqual(payload["revision"]["revision_count"], 2)

    def test_an_open_draft_is_visible(self):
        draft = self.graph.branch(actor="agent")
        payload = self.answer("QUERY.DEPENDENCIES")
        self.assertIn(str(draft.rev_id), payload["revision"]["open_drafts"])


# -- 6. validation --------------------------------------------------------


class TestValidation(_QueryCase):

    def test_a_clean_model_is_publishable(self):
        payload = self.answer("QUERY.VALIDATION")
        self.assertTrue(payload["publishable"])
        self.assertEqual(payload["counts"]["blocking"], 0)

    def test_a_duplicate_export_name_blocks(self):
        """§20.5: 100% detection of duplicate export names."""
        clash = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple(display_name="Inlet copy", export_name="inlet"),
            role=SemanticRole.INLET,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        self.regions.add_region(clash)
        membership = RevisionMembership(sem_id=clash.sem_id, revision=self.graph.head)
        membership.add(TopologicalEntityRef(object_name="Result", subelement="Face4"))
        self.regions.memberships[(clash.sem_id, self.graph.head)] = membership

        payload = self.answer("QUERY.VALIDATION")
        self.assertFalse(payload["publishable"])
        self.assertIn("NAME.DUPLICATE_EXPORT", payload["blocking_ids"])

    def test_an_empty_published_region_blocks(self):
        self._region("Outlet", SemanticRole.OUTLET, [],
                     intent=PublishIntent.PUBLISH_AS_SURFACE)
        payload = self.answer("QUERY.VALIDATION")
        self.assertIn("NAME.EMPTY_REGION", payload["blocking_ids"])

    def test_findings_carry_the_thirteen_four_fields(self):
        self._region("Outlet", SemanticRole.OUTLET, [],
                     intent=PublishIntent.PUBLISH_AS_SURFACE)
        payload = self.answer("QUERY.VALIDATION")
        finding = payload["findings"][0]
        for key in (
            "finding_id", "severity", "entity", "explanation",
            "evidence", "suggested_action", "auto_repair_available",
        ):
            self.assertIn(key, finding)

    def test_blocking_findings_sort_first(self):
        self._region("Outlet", SemanticRole.OUTLET, [],
                     intent=PublishIntent.PUBLISH_AS_SURFACE)
        self.walls.review_state = ReviewState.UNREVIEWED
        payload = self.answer("QUERY.VALIDATION")
        severities = [f["severity"] for f in payload["findings"]]
        self.assertEqual(severities, sorted(severities, key=lambda s: s != "blocking_error"))

    def test_the_gates_that_did_not_run_are_named(self):
        """A green panel over gates that were never run is worse than a red one."""
        payload = self.answer("QUERY.VALIDATION")
        self.assertIn("VOLUME.NO_FLUID_VOLUME", payload["gates_not_run"])
        self.assertIn("PARTITION.UNASSIGNED_FACE", payload["gates_not_run"])

    def test_it_agrees_with_the_facade_gate(self):
        """A read-side reimplementation would show green over a refused package."""
        self._region("Outlet", SemanticRole.OUTLET, [],
                     intent=PublishIntent.PUBLISH_AS_SURFACE)
        payload = self.answer("QUERY.VALIDATION")
        report = self.facade.validation(self.graph.head)
        self.assertEqual(payload["publishable"], report.is_publishable)
        self.assertEqual(payload["counts"]["findings"], len(report.findings))


# -- 7. capability discovery ----------------------------------------------


class TestCapabilityDiscovery(_QueryCase):

    def test_reports_every_matrix_row(self):
        payload = self.answer("QUERY.CAPABILITIES")
        registry = CapabilityRegistry.from_csv()
        self.assertEqual(payload["counts"]["operations"], len(registry))
        self.assertEqual(payload["counts"]["matrix_total"], len(registry))

    def test_filters_by_release_class(self):
        payload = self.answer("QUERY.CAPABILITIES", release_class="V1")
        self.assertTrue(payload["capabilities"])
        self.assertTrue(all(r["release_class"] == "V1" for r in payload["capabilities"]))
        self.assertEqual(payload["filter"]["release_class"], "V1")

    def test_an_unknown_release_class_is_a_bad_request(self):
        result = self.ask("QUERY.CAPABILITIES", release_class="platinum")
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)

    def test_inherited_capability_is_not_presented_as_certified(self):
        """§3.10, the rule this model exists to keep."""
        payload = self.answer("QUERY.CAPABILITIES", release_class="inherited")
        for row in payload["capabilities"]:
            self.assertFalse(row["certified"])

    def test_reports_what_this_runtime_actually_bound(self):
        payload = self.answer("QUERY.CAPABILITIES")
        self.assertIn("SEM.SURFACE.CREATE", payload["bound_operations"])
        self.assertNotIn("SEM.SURFACE.CREATE", payload["unbound_v1_operations"])
        self.assertIn("PUB.PUBLISH_PACKAGE", payload["unbound_v1_operations"])

    def test_rows_are_sorted_by_operation_id(self):
        payload = self.answer("QUERY.CAPABILITIES")
        ids = [row["operation_id"] for row in payload["capabilities"]]
        self.assertEqual(ids, sorted(ids))

    def test_the_profile_and_mode_are_stated(self):
        payload = self.answer("QUERY.CAPABILITIES")
        self.assertEqual(payload["profile"], default_policy().profile.value)
        self.assertEqual(payload["mode"], default_policy().mode.value)


# -- 8. revision comparison -----------------------------------------------


class TestRevisionComparison(_QueryCase):

    def _child(self, **parameters):
        child = self.graph.branch(actor="user")
        for name, value in parameters.items():
            child.set_parameter(name, value)
        self.graph.commit(child.rev_id, advance_head=True)
        return child

    def test_identical_revisions_report_no_change(self):
        head = str(self.graph.head)
        payload = self.answer("QUERY.REVISION_COMPARISON", left=head, right=head)
        self.assertTrue(payload["identical_revision"])
        self.assertFalse(payload["changed"])

    def test_parameter_changes_carry_both_values(self):
        parent = self.graph.head
        child = self._child(length=150.0)
        payload = self.answer(
            "QUERY.REVISION_COMPARISON", left=str(parent), right=str(child.rev_id)
        )
        self.assertEqual(payload["parameters"]["added"], {"length": 150.0})
        self.assertTrue(payload["changed"])

        grandchild = self._child(length=200.0)
        payload = self.answer(
            "QUERY.REVISION_COMPARISON",
            left=str(child.rev_id), right=str(grandchild.rev_id),
        )
        self.assertEqual(
            payload["parameters"]["changed"],
            [{"name": "length", "before": 150.0, "after": 200.0}],
        )

    def test_ancestry_relationship_is_reported(self):
        parent = self.graph.head
        child = self._child()
        payload = self.answer(
            "QUERY.REVISION_COMPARISON", left=str(parent), right=str(child.rev_id)
        )
        self.assertTrue(payload["relationship"]["left_is_ancestor_of_right"])
        self.assertFalse(payload["relationship"]["right_is_ancestor_of_left"])
        self.assertEqual(payload["relationship"]["common_ancestor"], str(parent))

    def test_sibling_branches_share_a_common_ancestor(self):
        """§16.5 makes revisions a tree; a diff must not assume a line."""
        root = self.graph.head
        left = self.graph.branch(parent=root, actor="study")
        right = self.graph.branch(parent=root, actor="agent")
        self.graph.commit(left.rev_id, advance_head=False)
        self.graph.commit(right.rev_id, advance_head=False)
        payload = self.answer(
            "QUERY.REVISION_COMPARISON", left=str(left.rev_id), right=str(right.rev_id)
        )
        self.assertEqual(payload["relationship"]["common_ancestor"], str(root))
        self.assertFalse(payload["relationship"]["left_is_ancestor_of_right"])

    def test_membership_change_is_reported_as_membership_not_as_a_new_region(self):
        """§12.18: identity survives; only the membership moved."""
        parent = self.graph.head
        child = self.graph.branch(actor="user")
        membership = RevisionMembership(sem_id=self.inlet.sem_id, revision=child.rev_id)
        membership.add(
            TopologicalEntityRef(object_name="Result", subelement="Face9", document_name="fcq")
        )
        self.regions.memberships[(self.inlet.sem_id, child.rev_id)] = membership
        self.graph.commit(child.rev_id, advance_head=True)

        payload = self.answer(
            "QUERY.REVISION_COMPARISON", left=str(parent), right=str(child.rev_id)
        )
        self.assertEqual(payload["regions"]["added"], [])
        self.assertEqual(
            sorted(payload["regions"]["removed"]),
            sorted([str(self.walls.sem_id), str(self.air.sem_id)]),
        )
        change = next(
            c for c in payload["regions"]["membership_changed"]
            if c["sem_id"] == str(self.inlet.sem_id)
        )
        self.assertEqual(change["added"], ["fcq#Result.Face9"])
        self.assertEqual(change["removed"], ["fcq#Result.Face1"])

    def test_validation_status_change_is_reported(self):
        parent = self.graph.head
        child = self.graph.branch(actor="user")
        child.validation_status = ArtifactStatus.PUBLISHABLE
        self.graph.commit(child.rev_id, advance_head=True)
        payload = self.answer(
            "QUERY.REVISION_COMPARISON", left=str(parent), right=str(child.rev_id)
        )
        self.assertTrue(payload["validation_status"]["changed"])
        self.assertEqual(payload["validation_status"]["after"], "PUBLISHABLE")

    def test_both_revisions_are_required(self):
        head = str(self.graph.head)
        for params in ({"left": head}, {"right": head}, {}):
            with self.subTest(params=params):
                result = self.ask("QUERY.REVISION_COMPARISON", **params)
                self.assertIs(result.status, QueryStatus.REFUSED)
                self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)

    def test_a_non_revision_id_is_refused(self):
        result = self.ask(
            "QUERY.REVISION_COMPARISON",
            left=str(self.inlet.sem_id), right=str(self.graph.head),
        )
        self.assertIs(result.status, QueryStatus.REFUSED)
        self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)


# -- 10. publication status -----------------------------------------------


class TestPublicationStatus(_QueryCase):

    def test_an_unpublished_document_reports_no_publications(self):
        payload = self.answer("QUERY.PUBLICATION_STATUS")
        self.assertEqual(payload["counts"]["publications"], 0)
        self.assertIsNone(payload["latest_publication"])

    def test_readiness_carries_the_evidence_behind_it(self):
        payload = self.answer("QUERY.PUBLICATION_STATUS")
        self.assertIn("gates_clear", payload["readiness"])
        self.assertIn("blocking", payload["readiness"])
        self.assertTrue(payload["readiness"]["gates_clear"])
        self.assertTrue(payload["readiness"]["has_published_regions"])

    def test_a_blocked_head_is_not_publishable(self):
        self._region("Outlet", SemanticRole.OUTLET, [],
                     intent=PublishIntent.PUBLISH_AS_SURFACE)
        payload = self.answer("QUERY.PUBLICATION_STATUS")
        self.assertFalse(payload["readiness"]["publishable"])
        self.assertIn("NAME.EMPTY_REGION", payload["readiness"]["blocking"])

    def test_a_published_revision_is_reported(self):
        child = self.graph.branch(actor="user")
        child.validation_status = ArtifactStatus.PUBLISHABLE
        self.graph.commit(child.rev_id, advance_head=True)
        pub_id = new_publication_id()
        child.bind_publication(pub_id)

        payload = self.answer("QUERY.PUBLICATION_STATUS")
        self.assertEqual(payload["counts"]["publications"], 1)
        entry = payload["publications"][0]
        self.assertEqual(entry["publication_id"], str(pub_id))
        self.assertEqual(entry["revision"], str(child.rev_id))
        self.assertEqual(entry["status"], "published")
        self.assertTrue(entry["is_head"])
        self.assertEqual(payload["latest_publication"], entry)

    def test_publications_on_a_side_branch_are_found(self):
        """The graph is a tree; a walk that only followed the head would miss one."""
        side = self.graph.branch(parent=self.graph.root, actor="study")
        side.validation_status = ArtifactStatus.PUBLISHABLE
        self.graph.commit(side.rev_id, advance_head=False)
        side.bind_publication(new_publication_id())
        payload = self.answer("QUERY.PUBLICATION_STATUS")
        self.assertEqual(payload["counts"]["publications"], 1)
        self.assertFalse(payload["publications"][0]["is_head"])

    def test_a_provider_supplies_package_records(self):
        queries = query_facade(
            self.facade,
            providers={"publications": [{"publication_id": "pub_x", "path": "/tmp/p"}]},
        )
        payload = queries.ask("QUERY.PUBLICATION_STATUS").payload
        self.assertEqual(payload["counts"]["packages"], 1)
        self.assertEqual(payload["packages"][0]["publication_id"], "pub_x")


# -- 11. job status -------------------------------------------------------


class TestJobStatus(_QueryCase):

    def test_without_a_provider_the_journal_still_answers(self):
        self.facade.execute(
            Command(
                command_id="SEM.SURFACE.CREATE",
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key="q-1",
                params={"name": "Extra", "members": ["fcq#Result.Face2"]},
            )
        )
        payload = self.answer("QUERY.JOB_STATUS")
        self.assertFalse(payload["provider_bound"])
        self.assertEqual(payload["counts"]["jobs"], 0)
        self.assertGreaterEqual(payload["counts"]["journal_entries"], 1)
        self.assertIn("SEM.SURFACE.CREATE", payload["journal"]["by_command"])
        self.assertIn("user", payload["journal"]["by_actor"])

    def test_a_bound_provider_reports_jobs(self):
        queries = query_facade(
            self.facade,
            providers={
                "jobs": _Jobs([
                    {
                        "job_id": "job-2", "ok": False, "atomic": True,
                        "rolled_back": True, "committed": 1, "failed": 1,
                        "steps": [{"index": 0, "command_id": "CAD.BOX"}],
                    },
                    {"job_id": "job-1", "ok": True, "atomic": True, "committed": 3},
                ])
            },
        )
        payload = queries.ask("QUERY.JOB_STATUS").payload
        self.assertEqual(payload["counts"]["jobs"], 2)
        self.assertEqual(payload["counts"]["ok"], 1)
        self.assertEqual(payload["counts"]["rolled_back"], 1)
        self.assertEqual([j["job_id"] for j in payload["jobs"]], ["job-1", "job-2"])

    def test_a_real_job_result_is_accepted(self):
        """The provider contract is `JobResult.to_dict()`, not a bespoke shape."""
        from foamcad.agent.job import JobResult, StepOutcome

        result = JobResult(
            steps=[StepOutcome(index=0, command_id="CAD.BOX", status="COMMITTED",
                               committed=True, revision="rev_x")],
            started_head="a", final_head="b",
        )
        payload = query_facade(
            self.facade, providers={"jobs": [dict(result.to_dict(), job_id="j1")]}
        ).ask("QUERY.JOB_STATUS").payload
        self.assertEqual(payload["counts"]["jobs"], 1)
        self.assertTrue(payload["jobs"][0]["ok"])
        self.assertEqual(len(payload["jobs"][0]["steps"]), 1)

    def test_journal_summary_counts_are_sorted(self):
        payload = self.answer("QUERY.JOB_STATUS")
        for key in ("by_status", "by_actor", "by_command"):
            keys = list(payload["journal"][key])
            self.assertEqual(keys, sorted(keys))


# -- helpers --------------------------------------------------------------


def _params_for(query_id: str, revision) -> dict:
    """Valid parameters for one query, for the suite-wide property tests."""
    if query_id == "QUERY.GEOMETRY_PROPERTIES":
        return {"target": "Result"}
    if query_id == "QUERY.REVISION_COMPARISON":
        return {"left": str(revision), "right": str(revision)}
    return {}


class _MassSolid:
    Faces = []  # analytic: no adaptive integration
    Volume = 1000.0
    CenterOfMass = None
    MatrixOfInertia = SimpleNamespace(
        A11=1.0, A12=0.0, A13=0.0, A21=0.0, A22=1.0, A23=0.0, A31=0.0, A32=0.0, A33=1.0
    )


class _V:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def __mul__(self, k):
        return _V(self.x * k, self.y * k, self.z * k)

    def __add__(self, o):
        return _V(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return _V(self.x - o.x, self.y - o.y, self.z - o.z)


class TestGeometryPropertiesDensity(_QueryCase):
    """L5-012: Mass Properties takes a density and returns mass and inertia."""

    def setUp(self):
        super().setUp()
        solid = _MassSolid()
        solid.CenterOfMass = _V(5.0, 5.0, 5.0)
        self.document.getObject("Result").Shape.Solids = [solid]

    def test_no_density_and_no_material_gives_no_mass(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="Result")
        self.assertIsNone(payload["mass_properties"])

    def test_density_in_kg_m3_gives_mass(self):
        payload = self.answer("QUERY.GEOMETRY_PROPERTIES", target="Result", density=7850)
        mass = payload["mass_properties"]
        self.assertAlmostEqual(mass["mass_kg"], 1000.0 * 7850 * 1e-9)
        self.assertEqual(len(mass["principal_moments_kg_mm2"]), 3)

    def test_density_with_a_unit(self):
        payload = self.answer(
            "QUERY.GEOMETRY_PROPERTIES", target="Result", density="7.85 g/cm3"
        )
        self.assertAlmostEqual(payload["mass_properties"]["density_kg_m3"], 7850.0)

    def test_a_bad_density_is_refused_not_ignored(self):
        for bad in ("heavy", -1, "3 furlongs"):
            with self.subTest(density=bad):
                result = self.ask("QUERY.GEOMETRY_PROPERTIES", target="Result", density=bad)
                self.assertIs(result.status, QueryStatus.REFUSED)
                self.assertIs(result.refusal.reason, RefusalReason.BAD_REQUEST)


if __name__ == "__main__":
    unittest.main()
