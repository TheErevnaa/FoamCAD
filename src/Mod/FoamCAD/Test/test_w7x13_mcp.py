# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X13: MCP / semantic residue (plain CPython, FoamCAD faked where needed).

BUG-3462: a surface region on a body also linked into an assembly was unmapped: ``dispatch._consumes`` counted an
App::Link as consuming its source. The live half is ``Test/w7x13_mcp_check.py`` (MCP server) and
``Test/w7x13_mcp_p24_gui_check.py`` (live window).
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.facade import dispatch  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    GeometricSignature, NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole, SurfaceType,
    TopologicalEntityRef, new_revision_id, new_surface_region_id)
from foamcad.semantic.reconcile import Outcome, Reconciler  # noqa: E402


class _Obj:
    """A document object: `kinds` are the types isDerivedFrom answers yes to."""

    def __init__(self, name, *kinds, links=()):
        self.Name = self.Label = name
        self.TypeId = kinds[0] if kinds else "Part::Feature"
        self._kinds = set(kinds) or {"Part::Feature"}
        self.InList, self.OutList, self.Group = [], [], []
        self.Shape = object()  # _consumed_operands takes only objects with a Shape
        for target in links:
            self.OutList.append(target)
            target.InList.append(self)

    def isDerivedFrom(self, kind):  # noqa: N802 - FoamCAD API
        return kind in self._kinds


class _Doc:
    Name = "Doc"

    def __init__(self, *objects):
        self.Objects = list(objects)


def _assembly_scene():
    box = _Obj("Box")
    link = _Obj("BoxLink", "App::Link", links=[box])
    asm = _Obj("Asm", "Assembly::AssemblyObject", "App::Part", links=[link])
    asm.Group = [link]
    return box, link, asm


class LinkConsumptionTests(unittest.TestCase):
    """BUG-3462: an App::Link is another instance of its source, not a feature built from it."""

    def test_an_assembly_occurrence_does_not_consume_its_source(self):
        box, link, asm = _assembly_scene()
        self.assertFalse(dispatch._consumes(link, box))
        self.assertEqual([o.Name for o in dispatch.top_level_objects(_Doc(box, link, asm))], ["Box", "BoxLink"])
        self.assertEqual(dispatch.object_consumers(_Doc(box, link, asm)), {})

    def test_a_loose_link_does_not_consume_its_source(self):
        box = _Obj("Bolt")
        link = _Obj("Bolt001", "App::Link", links=[box])  # an imported repeated part (prep import)
        self.assertFalse(dispatch._consumes(link, box))
        self.assertEqual([o.Name for o in dispatch.top_level_objects(_Doc(box, link))], ["Bolt", "Bolt001"])

    def test_a_consumed_link_still_consumes_its_source(self):
        # CAD.BODY.MERGE: the tool Body enters a PartDesign Boolean through a hidden link; it is merged.
        tool = _Obj("Tool", "PartDesign::Body")
        link = _Obj("ToolLink", "App::Link", links=[tool])
        boolean = _Obj("Merge", "PartDesign::Boolean", links=[link])
        self.assertTrue(dispatch._consumes(link, tool))
        self.assertEqual([o.Name for o in dispatch.top_level_objects(_Doc(tool, link, boolean))], ["Merge"])

    def test_assembly_operands_do_not_include_the_source(self):
        from foamcad.cad.assembly_operations import _consumed_operands
        box, link, _asm = _assembly_scene()
        self.assertEqual(_consumed_operands(link), [])  # CAD.DELETE operands / VISIBILITY.SET leave Box alone


def _sig(body, normal=(-1, 0, 0)):
    return GeometricSignature(surface_type=SurfaceType.PLANE, area=200.0, centroid=(0.0, 10.0, 5.0),
                              normal=normal, parent_body=body)


class OccurrenceTwinTests(unittest.TestCase):
    """BUG-3462: a link at the source's own place has faces identical to the source's."""

    def _run(self, owner):
        table, rev1, rev2 = RegionTable(), new_revision_id(), new_revision_id()
        region = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Inlet"),
                                role=SemanticRole.INLET, intent=PublishIntent.PUBLISH_AS_SURFACE)
        table.add_region(region)
        table.membership(region.sem_id, rev1).add(TopologicalEntityRef(owner, "Face1", "Doc"), _sig(owner))
        after = {"Doc#Box.Face1": _sig("Box"), "Doc#BoxLink.Face1": _sig("BoxLink")}
        report = Reconciler().reconcile(
            table, from_revision=rev1, to_revision=rev2, after=after)
        (outcome,) = report.outcomes
        members = [f"{m.object_name}.{m.subelement}" for m in table.membership(region.sem_id, rev2).members]
        return outcome, members

    def test_a_region_on_the_source_stays_on_the_source(self):
        outcome, members = self._run("Box")
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(members, ["Box.Face1"])

    def test_a_region_on_the_occurrence_stays_on_the_occurrence(self):
        outcome, members = self._run("BoxLink")
        self.assertIs(outcome.outcome, Outcome.ACCEPTED)
        self.assertEqual(members, ["BoxLink.Face1"])


class McpResidueTests(unittest.TestCase):
    def test_bug3419_resume_without_an_execution_is_a_structured_refusal(self):
        import tempfile
        from types import SimpleNamespace

        from foamcad.agent import mcp
        from foamcad.agent.errors import CadApiError
        from foamcad.agent.execution import Execution

        with tempfile.TemporaryDirectory() as folder:
            execution = Execution(SimpleNamespace(checkpoint_directory=Path(folder)))
            with self.assertRaises(CadApiError) as caught:
                execution.resume()
        payload = mcp._error_payload(caught.exception)
        self.assertEqual(payload["code"], "MISSING_REFERENCE")
        self.assertIn("execution_begin", payload["message"])

    def test_bug3420_the_reference_image_recipe_names_a_picture_that_exists(self):
        from foamcad.agent.examples import operation_examples

        step = operation_examples()["Op CAD.REFERENCE.IMAGE"][-1]
        picture = Path(step.params["file"])
        self.assertTrue(picture.is_absolute(), picture)  # BUG-2910
        self.assertTrue(picture.is_file(), picture)
        self.assertEqual(picture.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_bug3421_the_workflow_guide_lists_every_tool(self):
        from foamcad.agent import mcp

        guide = (MODULE / "Host" / "MCP-WORKFLOW.md").read_text(encoding="utf-8")
        missing = [t[0] for t in mcp.TOOLS if f"| `{t[0]}` |" not in guide]
        self.assertEqual(missing, [])
        # PLAN-028 SR-1: + scene_set, scene_light = 53 built in, PLAN-032: + document_list, project_folder = 55; the rest come from `tool_hooks.MODULES` (a parity
        # lane's module adds its tools without a hand edit here). Each built-in and each contributed tool once.
        from foamcad.agent import tool_hooks

        contributed = tool_hooks.names()
        self.assertEqual(len(mcp.TOOLS), 55 + len(contributed))
        self.assertEqual(len({t[0] for t in mcp.TOOLS}), len(mcp.TOOLS))
        self.assertEqual([t[0] for t in mcp.TOOLS[-len(contributed):]], list(contributed))
        self.assertTrue({"param_slider", "scene_grid", "scene_preferences", "scene_gui"} <= set(contributed))

    def test_bug4803_the_workflow_guide_names_every_argument_and_which_are_optional(self):
        from types import SimpleNamespace

        from foamcad.agent.mcp import Server

        server = Server(SimpleNamespace())
        server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        listed = server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})["result"]["tools"]
        guide = (MODULE / "Host" / "MCP-WORKFLOW.md").read_text(encoding="utf-8")
        rows = dict(re.findall(r"^\| `([a-z_]+)` \|.*\| ([^|]*) \|$", guide, re.M))
        self.assertGreater(len(listed), 60)
        for tool in listed:
            required = tool["inputSchema"].get("required", ())
            wanted = {name: name not in required for name in tool["inputSchema"].get("properties", {})}
            cell = re.sub(r"\(.*?\)", "", rows[tool["name"]])
            with self.subTest(tool=tool["name"]):
                self.assertEqual({name: bool(mark) for name, mark in re.findall(r"`([a-z_]+)`(\??)", cell)}, wanted)

    def test_bug3424_a_refused_query_carries_a_top_level_code(self):
        from foamcad.agent import mcp

        def refused(reason):
            return {"status": "REFUSED", "refusal": {"reason": reason, "message": "m", "remedy": ""}}

        self.assertEqual(mcp._query_code(refused("unknown_query"))["code"], "UNSUPPORTED_OPERATION")
        self.assertEqual(mcp._query_code(refused("bad_request"))["code"], "INVALID_INPUT")
        self.assertEqual(mcp._query_code(refused("not_found"))["code"], "MISSING_REFERENCE")
        self.assertEqual(mcp._query_code(refused("no_document"))["code"], "MISSING_REFERENCE")
        self.assertEqual(mcp._query_code({"status": "FAILED", "refusal": None})["code"], "INTERNAL_FAILURE")
        self.assertNotIn("code", mcp._query_code({"status": "ANSWERED", "refusal": None}))


def _ctx(op, **params):
    from types import SimpleNamespace
    return SimpleNamespace(command=SimpleNamespace(command_id=op, params=params), created=[], modified=[],
                           artifacts=[], warnings=[])


class _V:
    def __init__(self, x, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return _V(self.x - other.x, self.y - other.y)

    @property
    def Length(self):  # noqa: N802 - FoamCAD API
        return (self.x ** 2 + self.y ** 2) ** 0.5


class _Line:
    """A sketch line segment from (0, 0) to (length, 0)."""
    FirstParameter = 0.0

    def __init__(self, length):
        self.LastParameter = float(length)

    def isPeriodic(self):  # noqa: N802 - FoamCAD API
        return False

    def parameter(self, point):
        return point.x

    def value(self, u):
        return _V(u)


class KeyTriageTests(unittest.TestCase):
    """BUG-3422: keys accepted but dropped, and kernel text where a reason belongs."""

    def test_an_operation_offers_ifc_type_only_when_its_element_has_an_ifc_class(self):  # BUG-4996
        from foamcad.facade.params import DECLARED

        for op in ("AXIS", "AXIS_SYSTEM", "GRID", "SECTION_PLANE"):
            self.assertNotIn("ifc_type", DECLARED["CAD.BIM." + op], op)
        for op in ("LEVEL", "WALL", "STRUCTURE", "OPENING", "SPACE", "ROOF", "STAIRS", "HIERARCHY"):
            self.assertIn("ifc_type", DECLARED["CAD.BIM." + op], op)

    def test_through_on_a_line_is_refused(self):
        from foamcad.cad import sketch_operations
        from foamcad.cad.handlers import GeometryError

        spec = {"geometry": "line", "start": [0, 0], "end": [1, 0], "through": [[0, 0], [1, 1], [2, 0]]}
        with self.assertRaises(GeometryError) as caught:
            sketch_operations._build_geometry(spec, None, None)
        self.assertIn("circle or an arc", str(caught.exception))

    def test_attach_mode_without_support_is_refused(self):
        from unittest import mock

        from foamcad.cad import sketch_native
        from foamcad.cad.handlers import GeometryError
        try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
            from _module_stubs import patch_modules
        except ImportError:  # imported as Test.<module>
            from Test._module_stubs import patch_modules

        sketch = type("Sk", (), {"Name": "Sk", "MapMode": "FlatFace", "AttachmentSupport": None})()
        with mock.patch.object(sketch_native, "_sketch", return_value=sketch), \
                patch_modules({"Part": object()}):
            with self.assertRaises(GeometryError) as caught:
                sketch_native.attach_sketch(_ctx("CAD.SKETCH.ATTACH", sketch="Sk", mode="ObjectXY"))
        self.assertIn("give support", str(caught.exception))
        self.assertEqual(sketch.MapMode, "FlatFace")  # nothing detached

    def test_split_at_an_end_names_the_reason(self):
        from foamcad.cad import sketch_native

        sketch = type("Sk", (), {"Geometry": [_Line(10)]})()
        self.assertIn("end of geometry 0", sketch_native._split_reason(sketch, 0, _V(10)))
        self.assertIn("end of geometry 0", sketch_native._split_reason(sketch, 0, _V(15)))
        self.assertEqual(sketch_native._split_reason(sketch, 0, _V(4)), "")

    def test_join_g1_at_a_corner_names_the_reason(self):
        from unittest import mock

        from foamcad.cad import sketch_native
        from foamcad.cad.handlers import GeometryError

        class Sketch:
            Name, Constraints = "Sk", []

            def getPoint(self, geo, pos):
                return [[_V(0), _V(10)], [_V(10), _V(10, 10)]][geo][pos - 1]

            def join(self, *args):
                raise RuntimeError("BSpline curve: # Poles and degree mismatch")

        with mock.patch.object(sketch_native, "_sketch", return_value=Sketch()), \
                mock.patch.object(sketch_native, "_count", return_value=2):
            with self.assertRaises(GeometryError) as caught:
                sketch_native.join_sketch_curves(_ctx("CAD.SKETCH.JOIN", sketch="Sk", geometry=[0, 1],
                                                      continuity="g1"))
        self.assertIn("no Tangent constraint", str(caught.exception))

    def test_select_seed_edge_answers_the_edge_chain(self):
        from unittest import mock

        from foamcad.direct import handlers

        edge = type("E", (), {"Length": 5.0})()
        base = type("B", (), {"Name": "Body", "Shape": type("S", (), {"Edges": [edge] * 4})()})()
        ctx = _ctx("DIRECT.SELECT", target="Body", seed_edge=2)
        with mock.patch.object(handlers, "_object", return_value=base), \
                mock.patch("foamcad.cad.fillet_suite.tangent_chain", return_value={2, 3}):
            handlers.select(ctx)
        (artifact,) = ctx.artifacts
        self.assertEqual(artifact.payload["edges"], ["Edge2", "Edge3"])
        self.assertEqual(artifact.payload["seed"], "Edge2")
        self.assertNotIn("faces", artifact.payload)


class ContractJudgeTests(unittest.TestCase):
    def test_bug3448_click_canvas_counts_an_armed_tool_as_open(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from harness import contract

        draft = {"undo_delta": 1, "committed": True, "tool_open": False, "armed": True}
        self.assertEqual(contract.judge("C03_click_canvas", draft), "PASS")
        self.assertEqual(contract.outcome("C03_click_canvas", draft), "committed")
        self.assertEqual(contract.judge("C03_click_canvas", dict(draft, armed=False)), "FAIL")


if __name__ == "__main__":
    unittest.main()
