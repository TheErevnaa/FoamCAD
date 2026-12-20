# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI surface for the eleven §15.9 read models (Gui/commands_query.py).

Three properties, and they are the ones that would rot quietly:

1. **Every `QUERY.*` matrix row has a command, and every command has a row.**
   The rows declare `gui=required`; a command set that drifted from them would
   either promise a surface that does not exist or ship one nothing certifies.

2. **A query does not mutate.** The read side has its own dispatcher precisely
   so that it cannot reach `Facade.execute`, and a GUI file that reached for it
   would put the mutation path back one import at a time.

3. **An answer is not rendered as more certain than it is (§3.10).** A refusal
   must not read as an empty answer, a historical revision must not read as the
   head, a gate that did not run must be named, and an unbound provider must
   not turn "nothing has reported this" into "this does not happen".

Runs without FoamCAD. `FoamCAD` and `FoamGui` are stubbed to the narrow
surface these modules touch -- which is itself worth asserting, because a GUI
module that needed more of FoamCAD than a console and a selection would be
doing something other than presenting a read model.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.query import (  # noqa: E402
    SPECS,
    Provenance,
    QueryResult,
    QueryStatus,
    ReadModels,
    Refusal,
    RefusalReason,
)
from foamcad.revision import ArtifactStatus, RevisionGraph  # noqa: E402
from foamcad.semantic import new_publication_id  # noqa: E402


# -- the narrow FoamCAD surface these modules touch ------------------------


class _Console:
    def __init__(self):
        self.lines = []

    def _record(self, text):
        self.lines.append(text)

    PrintMessage = PrintWarning = PrintError = PrintLog = _record


class _Selection:
    """A stand-in for FoamGui.Selection, holding whatever a test picked."""

    def __init__(self, picked=()):
        self.picked = list(picked)

    def getSelectionEx(self):  # noqa: N802 - FoamCAD's spelling
        return list(self.picked)

    def getSelection(self):  # noqa: N802 - FoamCAD's spelling
        return list(self.picked)

    def clearSelection(self):  # noqa: N802 - FoamCAD's spelling
        self.picked = []


class _Picked:
    """One `getSelectionEx` record: an object plus every subelement picked."""

    def __init__(self, document, obj, subs=()):
        self.DocumentName = document
        self.ObjectName = obj
        self.SubElementNames = list(subs)


#: The whole of FoamCAD these two modules touch. Worth stating as data: a GUI
#: module that needed more than a console, the active document, and the
#: selection would be doing something other than presenting a read model.
_FOAMCAD_SURFACE = (
    ("Console", _Console),
    ("ActiveDocument", lambda: None),
    ("GuiUp", lambda: True),
    ("Version", lambda: (lambda: ("1", "0", "0", "stub"))),
    ("__foamcad_capabilities__", lambda: None),
    ("__foamcad_policy__", lambda: None),
)

_FOAMCADGUI_SURFACE = (
    ("Selection", _Selection),
    ("addCommand", lambda: (lambda *a, **k: None)),
    ("getMainWindow", lambda: (lambda: None)),
    ("listCommands", lambda: (lambda: [])),
    ("ActiveDocument", lambda: None),
)


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})


def _install_stubs():
    """Fill in the FoamCAD surface these modules need, without displacing one.

    Additive rather than wholesale, because `sys.modules` is process-wide and
    outlives this file. Unit tests run on bare CPython, so under `unittest
    discover` a sibling test module may already have bound its own FoamCAD stub
    for its own reasons -- replacing it would break tests in a file that has
    nothing to do with this one, and the failure would be attributed there.
    Existing attributes are left alone; only what is missing is added.
    """
    modules = []
    for name, surface in (
        ("FoamApp", _FOAMCAD_SURFACE),
        ("FoamGui", _FOAMCADGUI_SURFACE),
    ):
        module = sys.modules.get(name) or _STUBS.stubs.get(name)
        if module is None:
            module = types.ModuleType(name)
            _STUBS.stubs[name] = module
        for attribute, factory in surface:
            if not hasattr(module, attribute):
                setattr(module, attribute, factory())
        modules.append(module)
    return tuple(modules)


_FOAMCAD, _FOAMCADGUI = _install_stubs()

with _STUBS:
    import commands_query  # noqa: E402
    import panel_query  # noqa: E402
    from Gui.statusbar import publication_state  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


# -- 1. the matrix rows and the commands agree ----------------------------


class TestCommandsCoverTheMatrix(unittest.TestCase):
    """One command per `QUERY.*` row, and no command without one."""

    def setUp(self):
        self.registry = CapabilityRegistry.from_csv()
        self.rows = sorted(
            c.operation_id for c in self.registry if c.operation_id.startswith("QUERY.")
        )

    def test_every_query_row_has_a_command(self):
        offered = sorted(cls.operation_id for cls in commands_query.COMMANDS.values())
        self.assertEqual(offered, self.rows)

    def test_every_registered_read_model_has_a_command(self):
        """The dispatcher's registry and the matrix must not diverge unseen."""
        offered = {cls.operation_id for cls in commands_query.COMMANDS.values()}
        self.assertEqual(offered, {spec.query_id for spec in SPECS})

    def test_every_row_declares_a_gui_surface(self):
        for operation_id in self.rows:
            with self.subTest(operation_id=operation_id):
                self.assertTrue(
                    self.registry.get(operation_id).is_available_in_gui,
                    "the command would be permanently disabled",
                )

    def test_command_names_are_foamcad_prefixed_and_unique(self):
        for name in commands_query.COMMANDS:
            self.assertTrue(name.startswith("FoamCAD_Query"), name)
        self.assertEqual(
            len(set(commands_query.COMMANDS)), len(commands_query.COMMANDS)
        )

    def test_the_toolbar_carries_every_command_once(self):
        self.assertEqual(
            sorted(commands_query.QUERY_TOOLBAR), sorted(commands_query.COMMANDS)
        )

    def test_no_name_collides_with_the_curated_command_set(self):
        """`discover_family_commands` reports a collision and drops the loser;
        a family that silently lost its buttons would be hard to notice."""
        import commands as curated  # noqa: PLC0415

        self.assertEqual(set(curated.COMMANDS) & set(commands_query.COMMANDS), set())

    def test_the_selection_row_is_disclosed_as_a_live_session_read(self):
        """The selection is a live session's state; an attached agent may read it (BUG-2825)."""
        tip = commands_query.QueryCurrentSelection.tool_tip
        self.assertIn("live GUI session", tip)
        self.assertIn("headless", tip)
        self.assertIn("agent attached", tip)
        self.assertNotIn("human_decision", tip)


# -- 2. a query does not mutate -------------------------------------------


class TestTheReadPathCannotMutate(unittest.TestCase):
    """The read side has its own dispatcher so it cannot reach `execute`."""

    FILES = ("commands_query.py", "panel_query.py")

    def _source(self, name):
        return (_MODULE / "Gui" / name).read_text(encoding="utf-8")

    def test_no_gui_query_file_executes_a_command(self):
        """Asserted over the syntax tree, not the text.

        These modules discuss `invoke` and `Facade.execute` at length in their
        docstrings -- explaining why the read path is not them is most of the
        point -- and a grep would be satisfied by deleting the explanation.
        """
        for name in self.FILES:
            with self.subTest(module=name):
                tree = ast.parse(self._source(name), filename=name)
                called = set()
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    target = node.func
                    if isinstance(target, ast.Attribute):
                        called.add(target.attr)
                    elif isinstance(target, ast.Name):
                        called.add(target.id)
                self.assertNotIn("execute", called)
                self.assertNotIn("invoke", called)

    def test_no_gui_query_file_imports_the_command_envelope(self):
        for name in self.FILES:
            with self.subTest(module=name):
                tree = ast.parse(self._source(name), filename=name)
                imported = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        imported.update(alias.name for alias in node.names)
                self.assertNotIn("Command", imported)
                self.assertNotIn("invoke", imported)

    def test_the_read_path_is_the_query_facade(self):
        source = self._source("commands_query.py")
        self.assertIn("from foamcad.query import query_facade", source)
        self.assertIn("queries.ask(", source)


# -- 3. the selection adapter ---------------------------------------------


class TestGuiSelectionProvider(unittest.TestCase):
    """The GUI supplies selection; the read model resolves what it means."""

    def setUp(self):
        # Both are restored: a sibling test module may share these stubs.
        self.addCleanup(setattr, _FOAMCADGUI, "Selection", _FOAMCADGUI.Selection)
        self.addCleanup(setattr, _FOAMCAD, "GuiUp", _FOAMCAD.GuiUp)
        _FOAMCAD.GuiUp = True

    def pick(self, *records):
        _FOAMCADGUI.Selection = _Selection(records)

    def test_every_picked_subelement_becomes_its_own_entry(self):
        """`getSelectionEx` groups faces per object and the read model reads
        only the first; six picked faces must not arrive as one."""
        self.pick(_Picked("fc", "Block", ["Face1", "Face2", "Face3"]))
        entries = commands_query._GuiSelection().selection()
        self.assertEqual([e["subelement"] for e in entries], ["Face1", "Face2", "Face3"])
        self.assertEqual({e["object"] for e in entries}, {"Block"})

    def test_a_whole_object_pick_has_no_subelement(self):
        self.pick(_Picked("fc", "Block", []))
        entries = commands_query._GuiSelection().selection()
        self.assertEqual(entries, [{"document": "fc", "object": "Block", "subelement": ""}])

    def test_the_read_model_resolves_what_the_adapter_supplies(self):
        """The adapter's shape is only right if the seam accepts it."""
        self.pick(_Picked("fc", "Block", ["Face1"]), _Picked("fc", "Cyl", []))
        models = ReadModels(
            document=_StubDocument("fc", ["Block", "Cyl"]),
            graph=_graph(),
            providers={"selection": commands_query._GuiSelection()},
        )
        payload = models.current_selection()
        self.assertEqual(payload["counts"]["entries"], 2)
        self.assertEqual(payload["counts"]["faces"], 1)
        self.assertEqual(payload["counts"]["unresolved"], 0)
        self.assertEqual(payload["entries"][0]["reference"], "fc#Block.Face1")

    def test_selection_targets_format_references_for_the_target_field(self):
        self.pick(_Picked("fc", "Block", ["Face7"]), _Picked("fc", "Cyl", []))
        self.assertEqual(commands_query.selection_targets(), ["Block.Face7", "Cyl"])

    def test_no_gui_means_no_selection_provider(self):
        """A session with no GUI has no selection, and must refuse rather than
        report an empty one -- 'nothing is selected' is a different claim."""
        _FOAMCAD.GuiUp = False
        self.assertIsNone(commands_query._providers())
        _FOAMCAD.GuiUp = True
        self.assertIn("selection", commands_query._providers())

    def test_only_selection_is_ever_bound(self):
        """Binding a stub for publications or jobs would turn
        'nothing has reported this' into 'this does not happen'."""
        self.assertEqual(set(commands_query._providers()), {"selection"})

    def test_ask_without_a_document_answers_none(self):
        self.addCleanup(setattr, _FOAMCAD, "ActiveDocument", _FOAMCAD.ActiveDocument)
        _FOAMCAD.ActiveDocument = None
        self.assertIsNone(commands_query.ask("QUERY.DOCUMENT_INVENTORY"))


class _StubDocument:
    def __init__(self, name, objects):
        self.Name = name
        self.Label = name
        self.FileName = ""
        self.Objects = [_StubObject(n) for n in objects]


class _StubObject:
    def __init__(self, name):
        self.Name = name
        self.Label = name
        self.TypeId = "Part::Feature"
        self.State = []
        self.OutList = []


def _graph():
    return RevisionGraph(root_actor="user")


# -- 4. the answer is rendered no more certainly than it is ---------------


def _answered(query_id, model, payload, **kwargs):
    return QueryResult(
        status=QueryStatus.ANSWERED,
        query_id=query_id,
        model=model,
        model_version=1,
        payload=payload,
        **kwargs,
    )


class TestHeaderHonesty(unittest.TestCase):
    """§3.10 in the one place a read model can be quietly overstated."""

    def test_simple_summary_retains_warnings_and_historical_status_without_hashes(self):
        result = _answered(
            'QUERY.VALIDATION', 'validation', {'counts': {}},
            warnings=['Attachment needs repair'],
            provenance=Provenance(document='Car', revision='rev_old',
                                  head_revision='rev_new', is_head=False),
        )
        text = '\n'.join(panel_query._summary_lines(result))
        self.assertIn('Historical result', text)
        self.assertIn('Attachment needs repair', text)
        self.assertIn('Car', text)
        self.assertNotIn('rev_old', text)
        self.assertNotIn('QUERY.', text)

    def test_simple_summary_retains_refusal_and_remedy(self):
        result = QueryResult(status=QueryStatus.REFUSED, query_id='QUERY.CURRENT_SELECTION',
                             refusal=Refusal(reason=RefusalReason.NO_PROVIDER,
                                             message='Selection is unavailable',
                                             remedy='Open a model'))
        text = '\n'.join(panel_query._summary_lines(result))
        self.assertIn('Selection is unavailable', text)
        self.assertIn('Open a model', text)

    def test_a_refusal_states_its_reason_and_its_remedy(self):
        result = QueryResult(
            status=QueryStatus.REFUSED,
            query_id="QUERY.CURRENT_SELECTION",
            refusal=Refusal(
                reason=RefusalReason.NO_PROVIDER,
                message="no 'selection' provider is bound",
                remedy="run this in a GUI session",
            ),
        )
        text = "\n".join(panel_query._header_lines(result))
        self.assertIn("REFUSED", text)
        self.assertIn("no_provider", text)
        self.assertIn("remedy: run this in a GUI session", text)

    def test_a_historical_revision_is_never_shown_as_the_head(self):
        result = _answered(
            "QUERY.SEMANTIC_REGIONS",
            "semantic_regions",
            {"counts": {}},
            provenance=Provenance(
                document="fc", revision="rev_OLD", head_revision="rev_NEW", is_head=False
            ),
        )
        text = "\n".join(panel_query._header_lines(result))
        self.assertIn("HISTORICAL", text)
        self.assertIn("rev_NEW", text)

    def test_the_head_is_labelled_as_the_head(self):
        result = _answered(
            "QUERY.SEMANTIC_REGIONS",
            "semantic_regions",
            {"counts": {}},
            provenance=Provenance(
                document="fc", revision="rev_NEW", head_revision="rev_NEW", is_head=True
            ),
        )
        self.assertIn("(head)", "\n".join(panel_query._header_lines(result)))

    def test_warnings_reach_the_header(self):
        result = _answered(
            "QUERY.VALIDATION", "validation", {"counts": {}}, warnings=["no matrix row"]
        )
        self.assertIn("warning: no matrix row", "\n".join(panel_query._header_lines(result)))

    def test_a_clear_validation_still_names_the_gates_that_did_not_run(self):
        """A green panel must not read as 'everything was checked'."""
        lines = panel_query._headlines(
            "QUERY.VALIDATION",
            {
                "publishable": True,
                "counts": {"blocking": 0, "warnings": 0},
                "gates_not_run": ["VOLUME.NO_FLUID_VOLUME", "PARTITION.UNASSIGNED_FACE"],
            },
        )
        text = "\n".join(lines)
        # M7 D-B046-7: in words, as checks left to Validate Package, not as finding ids
        self.assertIn("Not checked here (Publish > Validate Package checks them): a fluid volume exists, "
                      "every face is in a region", text)
        self.assertNotIn("VOLUME.NO_FLUID_VOLUME", text)

    def test_unbound_jobs_do_not_imply_a_complete_history(self):
        lines = panel_query._headlines(
            "QUERY.JOB_STATUS",
            {
                "counts": {"jobs": 0, "journal_entries": 4},
                "provider_bound": False,
                "journal": {"ungoverned_mutations": True, "external_mutations": False},
            },
        )
        text = "\n".join(lines)
        self.assertIn("not a complete job history", text)
        self.assertIn("did not go through the Facade", text)

    def test_regions_awaiting_review_are_stated_above_the_tree(self):
        lines = panel_query._headlines(
            "QUERY.SEMANTIC_REGIONS",
            {
                "counts": {"regions": 4, "published": 2, "empty": 0},
                "pending_review": ["surfreg_A", "surfreg_B"],
            },
        )
        self.assertIn("2 region(s) awaiting a human review decision", "\n".join(lines))

    def test_the_selection_headline_says_it_has_no_headless_equivalent(self):
        lines = panel_query._headlines(
            "QUERY.CURRENT_SELECTION",
            {"counts": {"entries": 1, "faces": 1, "edges": 0, "named": 0, "unresolved": 0}},
        )
        text = "\n".join(lines)
        self.assertNotIn("human_decision", text)
        self.assertIn("no headless equivalent", text)

    def test_stale_artifacts_are_named_not_counted_away(self):
        lines = panel_query._headlines(
            "QUERY.DEPENDENCIES",
            {
                "publishable": False,
                "stale": ["semantic_memberships"],
                "counts": {},
            },
        )
        text = "\n".join(lines)
        self.assertIn("semantic_memberships", text)

    def test_every_query_has_a_headline(self):
        """A model with no headline is one whose caveats nobody chose."""
        for spec in SPECS:
            with self.subTest(query=spec.query_id):
                lines = panel_query._headlines(spec.query_id, {"counts": {}})
                self.assertTrue(lines, f"{spec.query_id} renders no summary line")


class TestPublicationStatusChip(unittest.TestCase):
    """The status chip mirrors the real QUERY.PUBLICATION_STATUS vocabulary."""

    @staticmethod
    def _payload(status: ArtifactStatus):
        graph = RevisionGraph(root_actor="user")
        graph.get(graph.head).validation_status = status
        return ReadModels(graph=graph).publication_status()

    def test_every_artifact_status_round_trips_from_the_real_read_model(self):
        for status in ArtifactStatus:
            with self.subTest(status=status.value):
                payload = self._payload(status)
                self.assertEqual(payload["readiness"]["validation_status"], status.value)
                self.assertEqual(publication_state(payload), status.value)

    def test_a_real_publication_transition_reports_published(self):
        graph = RevisionGraph(root_actor="user")
        head = graph.get(graph.head)
        head.validation_status = ArtifactStatus.PUBLISHABLE
        head.bind_publication(new_publication_id())

        payload = ReadModels(graph=graph).publication_status()

        self.assertEqual(payload["readiness"]["revision_status"], "published")
        self.assertEqual(payload["readiness"]["validation_status"], "PUBLISHED")
        self.assertEqual(payload["latest_publication"]["status"], "published")
        self.assertEqual(publication_state(payload), "PUBLISHED")

    def test_external_modification_preserves_the_real_review_state(self):
        graph = RevisionGraph(root_actor="user")
        graph.get(graph.head).mark_externally_modified("test")

        payload = ReadModels(graph=graph).publication_status()

        self.assertTrue(payload["readiness"]["externally_modified"])
        self.assertEqual(payload["readiness"]["validation_status"], "REQUIRES_REVIEW")
        self.assertEqual(publication_state(payload), "REQUIRES_REVIEW")


class TestValueRendering(unittest.TestCase):
    def test_absent_is_not_rendered_as_empty(self):
        """`None` means 'not measured' in these payloads -- an unrecomputed
        shape has no volume -- and a blank cell reads as zero."""
        self.assertEqual(panel_query._text(None), "(none)")
        self.assertEqual(panel_query._text(0), "0")
        self.assertEqual(panel_query._text(False), "false")
        self.assertEqual(panel_query._text(True), "true")

    def test_records_are_labelled_by_their_own_identity(self):
        self.assertEqual(
            panel_query._label_for({"finding_id": "NAME.DUPLICATE_EXPORT"}, 3),
            "NAME.DUPLICATE_EXPORT",
        )
        self.assertEqual(panel_query._label_for({"nothing": "useful"}, 3), "[3]")

    def test_the_selector_is_read_from_the_dispatcher(self):
        self.assertEqual(
            [spec.query_id for spec in panel_query._specs()],
            [spec.query_id for spec in SPECS],
        )

    def test_a_query_spec_is_found_by_id(self):
        spec = panel_query._spec_for("QUERY.REVISION_COMPARISON")
        self.assertEqual({name for name, _ in spec.params}, {"left", "right"})
        self.assertIsNone(panel_query._spec_for("QUERY.NOT_A_QUERY"))


class AnalysisViewFilterTests(unittest.TestCase):
    """TI-E-008: PREP.ANALYZE serialises a finding's ID under `id`."""

    def test_filter_reads_the_serialised_id(self):
        payload = {"artifacts": [{"kind": "diagnosis", "payload": {"findings": [
            {"id": "GEOM.FREE_EDGES"}, {"id": "GEOM.SLIVER_FACES"},
            {"finding_id": "GEOM.OPEN_SHELL"},
        ]}}]}
        found = panel_query.filter_findings(payload, ("GEOM.FREE_EDGES", "GEOM.OPEN_SHELL"))
        self.assertEqual(len(found), 2)


class TestFindingSelection(unittest.TestCase):
    """TI-E-017: a Check finding row points at the geometry it is about."""

    def test_free_edges_select_their_edges(self):
        finding = {
            "id": "GEOM.FREE_EDGES", "entity": "Shell",
            "evidence": {"count": 2, "edges": [3, 7]},
        }
        self.assertEqual(
            panel_query.finding_selection(finding), ("Shell", ["Edge3", "Edge7"])
        )

    def test_sliver_faces_select_their_faces(self):
        finding = {"id": "GEOM.SLIVER_FACES", "entity": "Body", "evidence": {"faces": [2]}}
        self.assertEqual(panel_query.finding_selection(finding), ("Body", ["Face2"]))

    def test_a_finding_without_indices_selects_the_object(self):
        finding = {"id": "GEOM.NO_SOLID", "entity": "Shell", "evidence": {"faces": 6}}
        self.assertEqual(panel_query.finding_selection(finding), ("Shell", []))

    def test_a_region_finding_names_its_face(self):
        finding = {"id": "PARTITION.UNASSIGNED_FACE", "entity": "doc#Block.Face4"}
        self.assertEqual(panel_query.finding_selection(finding), ("Block", ["Face4"]))

    def test_non_findings_select_nothing(self):
        self.assertIsNone(panel_query.finding_selection({"entity": "Shell", "faces": 6}))
        self.assertIsNone(panel_query.finding_selection(["GEOM.NO_SOLID"]))


class TestLongListsRenderInChunks(unittest.TestCase):
    """BUG-2577: a 6508-edge Curve Analysis report built every row up front and held the GUI 83 s."""

    def setUp(self):
        class Signal:
            def __init__(self):
                self.slots = []

            def connect(self, slot):
                self.slots.append(slot)

            def emit(self, *args):
                for slot in self.slots:
                    slot(*args)

        class Tree:
            def __init__(self):
                self.children, self.itemExpanded = [], Signal()

        class Item:
            ShowIndicator = 0

            def __init__(self, parent, texts):
                self.parent, self.texts, self.children = parent, texts, []
                parent.children.append(self)

            def treeWidget(self):  # noqa: N802
                node = self.parent
                while isinstance(node, Item):
                    node = node.parent
                return node

            def setData(self, *_args):  # noqa: N802
                pass

            setToolTip = setExpanded = setChildIndicatorPolicy = setData

        qtgui = types.SimpleNamespace(QTreeWidget=Tree, QTreeWidgetItem=Item)
        qtcore = types.SimpleNamespace(Qt=types.SimpleNamespace(UserRole=32))
        patcher = unittest.mock.patch.object(panel_query, "_qt", lambda: (qtcore, qtgui))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tree = Tree()

    def test_rows_beyond_a_chunk_wait_behind_a_more_row(self):
        chunk = panel_query._CHUNK_ROWS
        panel_query._render(self.tree, {"edges": [{"edge": i, "comb": [[i, 0, 0]] * 3} for i in range(chunk * 2 + 5)]})
        edges = self.tree.children[0]
        self.assertEqual(len(edges.children), chunk + 1)
        more = edges.children[-1]
        self.assertEqual(more.texts[0], "... %d more" % (chunk + 5))
        self.assertEqual(more.children, [])
        self.tree.itemExpanded.emit(more)  # opening it renders the next chunk, and only once
        self.tree.itemExpanded.emit(more)
        self.assertEqual(len(more.children), chunk + 1)
        last = more.children[-1]
        self.tree.itemExpanded.emit(last)
        self.assertEqual([r.texts[0] for r in last.children], ["[%d]" % i for i in range(chunk * 2, chunk * 2 + 5)])

    def test_a_list_of_findings_renders_whole(self):
        findings = [{"finding_id": "F%d" % i, "entity": "Box"} for i in range(panel_query._CHUNK_ROWS * 2)]
        panel_query._render(self.tree, {"findings": findings})
        self.assertEqual(len(self.tree.children[0].children), len(findings))


if __name__ == "__main__":
    unittest.main()
