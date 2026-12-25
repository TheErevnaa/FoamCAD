# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Facade's parameter contract (IF-01, IF-10 / IA-A-03, IF-12).

NaN/infinity anywhere in a request, unknown keys, malformed face indices,
non-positive sizes, self-booleans and unknown commands are refused with a
failure envelope before any handler runs. `param_fuzz_check.py` covers the same
ground against real geometry under FoamCADCmd; this runs without FoamCAD.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.units import UnitError, to_deg, to_mm, to_scalar  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.facade import params  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

NAN, INF = float("nan"), float("inf")


def mm(value):
    return Quantity(value, "mm")


class TestParamContract(unittest.TestCase):
    def setUp(self):
        self.graph = RevisionGraph(root_actor="user")
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=self.journal)
        self.calls = []
        for op in ("CAD.FILLET", "DIRECT.PULL.PLANAR", "DIRECT.MOVE.BODY", "CAD.BOOLEAN.FUSE",
                   "CAD.PRIMITIVE.CREATE"):
            self.facade.register(op, lambda ctx: self.calls.append(ctx.command.command_id))

    def run_op(self, command_id, **params):
        head = self.graph.head
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=head, idempotency_key=f"k{len(self.journal)}", params=params))
        return result, head

    def assertRefused(self, command_id, needle, **params):
        result, head = self.run_op(command_id, **params)
        self.assertIs(result.status, LifecycleState.FAILED, result.message)
        self.assertIn(needle, result.message)
        self.assertEqual(self.graph.head, head)
        self.assertEqual(self.calls, [])
        return result.message

    def test_non_finite_refused_anywhere(self):
        self.assertRefused("DIRECT.PULL.PLANAR", "not a finite number", base="B", faces=[6],
                           distance=mm(NAN))
        self.assertRefused("DIRECT.PULL.PLANAR", "not a finite number", base="B", faces=[6],
                           distance=mm(INF))
        message = self.assertRefused("DIRECT.MOVE.BODY", "not a finite number", base="B",
                                     position=[mm(0), mm(-INF), mm(0)])
        self.assertIn("position[1]", message)
        # Ops without a declaration are still walked, nested dicts included.
        self.facade.register("CFD.ENCLOSURE.BOX", lambda ctx: self.calls.append("x"))
        self.assertRefused("CFD.ENCLOSURE.BOX", "not a finite number", margins={"top": mm(NAN)})

    def test_unknown_key_lists_accepted_keys(self):
        message = self.assertRefused("DIRECT.PULL.PLANAR", "does not accept parameter(s) ['distnace']",
                                     base="B", faces=[6], distnace=mm(1))
        self.assertIn("'distance'", message)

    def test_face_indices_are_integers(self):
        message = self.assertRefused("DIRECT.PULL.PLANAR", "1-based integer indices", base="B",
                                     faces=["x"], distance=mm(1))
        self.assertNotIn("invalid literal", message)

    def test_non_positive_radius_is_invalid_not_too_large(self):
        for radius in (-1.0, 0.0):
            with self.subTest(radius=radius):
                message = self.assertRefused("CAD.FILLET", "is invalid", base="B", radius=mm(radius))
                self.assertNotIn("smaller", message)
        self.assertRefused("CAD.FILLET", "not a finite number", base="B", radius=mm(NAN))

    def test_self_boolean_refused(self):
        self.assertRefused("CAD.BOOLEAN.FUSE", "same object", base="B", tool="B")

    def test_unknown_command_is_a_failure_envelope(self):
        result, _ = self.run_op("NO.SUCH.COMMAND")
        self.assertIs(result.status, LifecycleState.FAILED)
        self.assertIn("no handler registered", result.message)

    def test_valid_requests_still_run(self):
        result, _ = self.run_op("DIRECT.PULL.PLANAR", base="B", faces=[6, "7"], distance=mm(2),
                                result_policy="modify", symmetric=False)
        self.assertTrue(result.succeeded, result.message)
        result, _ = self.run_op("CAD.PRIMITIVE.CREATE", kind="box", length=mm(1), width=mm(1),
                                height=mm(1), position=[mm(0)] * 3)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.calls, ["DIRECT.PULL.PLANAR", "CAD.PRIMITIVE.CREATE"])


class TestUnitsRejectNonFinite(unittest.TestCase):
    def test_conversions(self):
        for convert, unit in ((to_mm, "mm"), (to_deg, "deg"), (to_scalar, "")):
            for value in (NAN, INF, -INF):
                with self.subTest(convert=convert.__name__, value=value):
                    with self.assertRaises(UnitError):
                        convert(Quantity(value, unit))
        self.assertEqual(to_mm(Quantity(1.0, "cm")), 10.0)


# -- drift guard ---------------------------------------------------------

_KEY_FUNCS = {"_require", "_maybe_mm", "_maybe_mm2", "_opt", "_named"}  # the last two: cad/bim_ops (BUG-4996)


def _is_params(node):
    return ((isinstance(node, ast.Name) and node.id == "params")
            or (isinstance(node, ast.Attribute) and node.attr == "params")
            # context_edit reads ``_params(ctx).get(...)`` inline
            or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_params"))


def _literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


#: One parse per source file and one lookup per function while the file is unchanged (path -> (mtime, tree,
#: {qualname: node})). Without it every function visited re-read and re-parsed its whole module, once per op
#: (features.py ~2200 lines, ~300 ops x the functions each one calls): over 150 s.
_PARSED: dict = {}


def _function_node(fn):
    """The def/class node of *fn* in its source file as it is now, or None."""
    path = Path(inspect.getsourcefile(fn))
    stamp = path.stat().st_mtime_ns
    held = _PARSED.get(path)
    if held is None or held[0] != stamp:
        held = _PARSED[path] = (stamp, ast.parse(path.read_text(encoding="utf-8")), {})
    nodes = held[2]
    if fn.__qualname__ not in nodes:
        tree = held[1]
        for part in fn.__qualname__.split("."):
            if part == "<locals>":
                continue
            tree = next((n for n in ast.walk(tree) if n is not tree
                         and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                         and n.name == part), None)
            if tree is None:
                break
        nodes[fn.__qualname__] = tree
    return nodes[fn.__qualname__]


def _keys_read(fn, seen):
    """String keys a handler reads from its params, following foamcad calls."""
    fn = inspect.unwrap(fn)
    if (not callable(fn) or fn in seen
            or not (getattr(fn, "__module__", "") or "").startswith("foamcad")):
        return set()
    seen.add(fn)
    # Found by qualified name in the file as it is now, not by line number:
    # inspect.getsource returns the wrong lines once the file has been edited
    # since import, which happens when this runs late in a long suite.
    try:
        tree = _function_node(fn)
    except (OSError, TypeError):
        return set()
    if tree is None:
        return set()
    names = dict(getattr(fn, "__globals__", {}))
    keys = set()
    for name, cell in zip(fn.__code__.co_freevars, fn.__closure__ or ()):
        names[name] = cell.cell_contents
        keys |= _keys_read(cell.cell_contents, seen)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            package = fn.__module__.rsplit(".", node.level)[0] + ("." + node.module if node.module else "")
            try:
                module = importlib.import_module(package)
                for alias in node.names:
                    value = getattr(module, alias.name, None)
                    if value is None:  # `from . import submodule` not imported yet
                        value = importlib.import_module(f"{package}.{alias.name}")
                    names[alias.asname or alias.name] = value
            except ImportError:  # needs FoamCAD; its keys are not followed
                continue

    def resolve(node):
        if isinstance(node, ast.Name):
            return names.get(node.id)
        if isinstance(node, ast.Attribute):
            owner = resolve(node.value)
            return getattr(owner, node.attr, None) if isinstance(owner, types.ModuleType) else None
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2):
            # getattr(module, name) with `name` bound in a closure (_delegate).
            owner, attr = resolve(node.args[0]), names.get(getattr(node.args[1], "id", None))
            if isinstance(owner, types.ModuleType) and isinstance(attr, str):
                return getattr(owner, attr, None)
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Attribute) and f.attr in ("get", "pop", "setdefault")
                    and _is_params(f.value) and node.args and _literal(node.args[0])):
                keys.add(_literal(node.args[0]))
            called = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
            if called in _KEY_FUNCS and len(node.args) > 1 and _literal(node.args[1]):
                keys.add(_literal(node.args[1]))
            if called == "_refs":  # assembly_mates._refs(ctx, assembly, ("reference1", "reference2")): the keys are the tuple
                for arg in node.args:
                    if isinstance(arg, (ast.Tuple, ast.List)):
                        keys |= {c.value for c in arg.elts if isinstance(c, ast.Constant) and isinstance(c.value, str)}
            target = resolve(f)
            if callable(target) and not isinstance(target, type):
                keys |= _keys_read(target, seen)
        elif isinstance(node, ast.Subscript) and _is_params(node.value) and _literal(node.slice):
            keys.add(_literal(node.slice))
        elif (isinstance(node, ast.Compare) and _literal(node.left)
              and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops)
              and any(_is_params(c) for c in node.comparators)):
            keys.add(_literal(node.left))
    return keys


class TestDeclarationsMatchHandlers(unittest.TestCase):
    """A declared op whose handler reads an undeclared key would refuse a valid
    request. Fails the moment a handler grows a parameter the table lacks."""

    def test_declared_keys_cover_what_handlers_read(self):
        from foamcad.cad import handlers as cad  # noqa: PLC0415
        from foamcad.direct import handlers as direct  # noqa: PLC0415

        table = dict(cad._all_handlers())
        table.update(direct.HANDLERS)
        # The other families are held to their declarations by test_param_coverage.
        from foamcad.scene import model as scene  # noqa: PLC0415

        # PLAN-028: these handlers read no key by name; CAD.SCENE.SET validates every key against the scene
        # contract's table and CAD.SCENE.ENSURE reads its populate keys through _populate's merged values (PLAN-028
        # PB). Their declarations must be exactly that table.
        table_driven = {"CAD.SCENE.SET": {f.key for f in scene.SCENE_FIELDS},
                        "CAD.SCENE.ENSURE": set(scene.POPULATE_KEYS)}
        for op, keys in sorted((op, keys) for op, keys in DECLARED.items() if op in table):
            with self.subTest(op=op):
                if op in table_driven:
                    self.assertEqual(set(keys), table_driven[op])
                    continue
                read = _keys_read(table[op], set())
                self.assertTrue(read, "extractor found no keys; the guard would be vacuous")
                if op in ("CAD.MIRROR", "CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR"):
                    # BUG-3883: on an assembly component they run CAD.ASSEMBLY.PATTERN on params of its own.
                    read -= DECLARED["CAD.ASSEMBLY.PATTERN"]
                self.assertEqual(sorted(read - keys), [])


class TestInputValidation(unittest.TestCase):
    """BUG-227..231 (ET-22): typed values, a length bound, and refusal codes."""

    OPS = ("CAD.BOOLEAN.FUSE", "CAD.BODY.MERGE", "DIRECT.COMBINE.MERGE", "CAD.PRIMITIVE.CREATE",
           "PREP.HEAL", "DOC.CREATE", "CAD.COMPONENT.CREATE", "CAD.PART.METADATA.SET",
           "CAD.CURVATURE", "CAD.CLEARANCE", "CAD.ASSEMBLY.DUPLICATE")

    def setUp(self):
        self.graph = RevisionGraph(root_actor="user")
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=self.journal)
        self.calls = []
        for op in self.OPS:
            self.facade.register(op, lambda ctx: self.calls.append(ctx.command.command_id))

    def run_op(self, command_id, **params):
        return self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head, idempotency_key=f"k{len(self.journal)}",
            params=params))

    def assertInvalidInput(self, command_id, needle, **params):
        result = self.run_op(command_id, **params)
        self.assertIs(result.status, LifecycleState.FAILED, result.message)
        self.assertEqual(result.error_code, "INVALID_INPUT", result.message)
        self.assertIn(needle, result.message)
        self.assertEqual(self.calls, [])
        return result.message

    def test_bug227_non_list_tools_refused_before_the_handler(self):
        for value in (mm(0), True, mm(-1), 5, {"a": 1}, [mm(1)]):
            message = self.assertInvalidInput("CAD.BOOLEAN.FUSE", "tools must be a list of object names",
                                              base="Box", tool="Cyl", tools=value)
            self.assertNotIn("not iterable", message)
        for op in ("CAD.BODY.MERGE", "DIRECT.COMBINE.MERGE"):
            self.assertInvalidInput(op, "tools must be", base="Box", tools=mm(1))
        self.assertInvalidInput("CAD.CLEARANCE", "targets must be", targets=mm(0))
        # A list of names runs. BUG-264 NEW-2: a single name is refused, as the
        # handler iterates tools (a bare "Cyl" was read as objects C, y and l).
        self.assertTrue(self.run_op("CAD.BOOLEAN.FUSE", base="Box", tools=["Cyl", "C2"]).succeeded)
        self.calls.clear()
        self.assertInvalidInput("CAD.BOOLEAN.FUSE", "tools must be a list of object names",
                                base="Box", tools="Cyl")
        self.assertInvalidInput("CAD.BOOLEAN.FUSE", "same object", base="Box", tools=["Box"])

    def test_qualified_document_object_references_are_names(self):
        # assembly_contract_native_check: CAD.ASSEMBLY.DUPLICATE targets mix a
        # bare name with a {document, object} reference to another document.
        ref = {"document": "ExternalSource", "object": "Bolt"}
        self.assertTrue(self.run_op("CAD.ASSEMBLY.DUPLICATE", assembly="Asm",
                                    targets=["Box", ref]).succeeded)
        self.calls.clear()
        # The handler needs a list (it refused a bare value after the facade passed it).
        self.assertInvalidInput("CAD.ASSEMBLY.DUPLICATE", "targets must be", assembly="Asm", targets=ref)
        self.assertInvalidInput("CAD.ASSEMBLY.DUPLICATE", "targets must be", assembly="Asm",
                                targets=["Box", {"document": "ExternalSource"}])
        # BUG-264 NEW-2: only the assembly ops resolve one; CAD.CLEARANCE would
        # str() the dict into an object name, so it is refused there.
        self.assertInvalidInput("CAD.CLEARANCE", "targets must be", targets=["Box", ref])

    def test_bug228_lengths_beyond_the_model_size_limit_refused(self):
        from foamcad.facade.params import MAX_LENGTH_MM
        message = self.assertInvalidInput("CAD.PRIMITIVE.CREATE", "model-size limit", kind="box",
                                          length=mm(1e12), width=mm(1), height=mm(1))
        self.assertIn("length", message)
        self.assertInvalidInput("PREP.HEAL", "model-size limit", target="Box",
                                tolerance=mm(1e12))
        self.assertInvalidInput("PREP.HEAL", "model-size limit", target="Box",
                                tolerance=Quantity(1e5, "km"))  # 1e11 mm, after the unit
        self.assertInvalidInput("CAD.PRIMITIVE.CREATE", "position[0]", kind="box",
                                position=[mm(-2e7), mm(0), mm(0)])
        # The limit itself, a 10 km CFD-scale length and other dimensions pass.
        self.assertTrue(self.run_op("CAD.PRIMITIVE.CREATE", kind="box", length=mm(MAX_LENGTH_MM),
                                    width=Quantity(10, "km"), height=mm(1)).succeeded)
        self.assertTrue(self.run_op("PREP.HEAL", target="Box", tolerance=mm(0.01)).succeeded)
        self.assertTrue(self.run_op("CAD.PRIMITIVE.CREATE", kind="cone", radius1=mm(1),
                                    radius2=mm(2), height=mm(3),
                                    angle=Quantity(1e9, "deg")).succeeded)  # not a length

    def test_bug231_name_label_description_must_be_strings(self):
        for value in ({"a": 1}, mm(5), True, None, ["x"]):
            self.assertInvalidInput("DOC.CREATE", "name must be a string", name=value)
        self.assertInvalidInput("CAD.COMPONENT.CREATE", "label must be a string",
                                objects=["Box"], label=mm(0))
        self.assertInvalidInput("CAD.PART.METADATA.SET", "description must be a string",
                                objects=["Box"], description=False)
        self.assertInvalidInput("CAD.PART.METADATA.SET", "part_number must be a string",
                                objects=["Box"], part_number={"a": 1})
        message = self.assertInvalidInput("CAD.PRIMITIVE.CREATE", "at most 255 characters",
                                          kind="box", name="N" * 10000)
        self.assertIn("10000-character string", message)
        self.assertNotIn("N" * 100, message)
        self.assertTrue(self.run_op("CAD.PRIMITIVE.CREATE", kind="box", name="N" * 255).succeeded)
        # A long description is fine; only names are bounded.
        self.assertTrue(self.run_op("CAD.PART.METADATA.SET", objects=["Box"],
                                    description="d" * 10000).succeeded)

    def test_face_index_scalars_and_lists_typed(self):
        # BUG-264 NEW-3: a list only; no handler wraps a scalar index.
        self.assertInvalidInput("CAD.CURVATURE", "faces must be a list of 1-based integer indices",
                                target="Box", faces=mm(0))
        self.assertInvalidInput("CAD.CURVATURE", "faces must be a list of 1-based integer indices",
                                target="Box", faces="Face1")
        self.assertInvalidInput("CAD.CURVATURE", "faces must be a list of 1-based integer indices",
                                target="Box", faces=1)
        self.assertInvalidInput("CAD.CURVATURE", "1-based integer indices", target="Box",
                                faces=["Face1"])
        self.assertTrue(self.run_op("CAD.CURVATURE", target="Box", faces=[1, "2"]).succeeded)

    def test_bug230_validation_refusals_are_invalid_input(self):
        # Bare number, NaN, unknown key: all the caller's to fix.
        self.assertInvalidInput("PREP.HEAL", "bare number", target="Box", tolerance=0.1)
        self.assertInvalidInput("PREP.HEAL", "not a finite number", target="Box",
                                tolerance=mm(NAN))
        self.assertInvalidInput("PREP.HEAL", "does not accept", target="Box", zz=1)
        unsupported = self.run_op("NO.SUCH.OP")
        self.assertEqual(unsupported.error_code, "UNSUPPORTED_OPERATION")
        self.assertEqual(self.run_op("MESH.GENERATE").error_code, "UNSUPPORTED_OPERATION")

    def _rolled_back(self, exc, **params):
        def handler(ctx):
            raise exc
        self.facade.register("DIRECT.PULL.SKETCH_REGION", handler)
        result = self.run_op("DIRECT.PULL.SKETCH_REGION", **params)
        self.assertIs(result.status, LifecycleState.ROLLED_BACK, result.message)
        return result

    def test_bug229_230_handler_input_errors_classified(self):
        from foamcad.cad.handlers import GeometryError
        from foamcad.facade.params import input_error
        # A bare KeyError on a declared key the caller left out.
        result = self._rolled_back(KeyError("base"))
        self.assertEqual(result.error_code, "INVALID_INPUT")
        self.assertIn("missing required parameter 'base'", result.message)
        # A raw TypeError: named, prefixed with the op, coded INVALID_INPUT.
        result = self._rolled_back(TypeError("'Quantity' object is not iterable"), base="B")
        self.assertEqual(result.error_code, "INVALID_INPUT")
        self.assertTrue(result.message.startswith("DIRECT.PULL.SKETCH_REGION: the parameters "
                                                  "could not be used (TypeError: "), result.message)
        # UnitError and a UnitError rewrapped in GeometryError keep INVALID_INPUT.
        self.assertEqual(self._rolled_back(UnitError("bad unit"), base="B").error_code,
                         "INVALID_INPUT")
        try:
            try:
                raise UnitError("expected a Quantity")
            except UnitError as inner:
                raise GeometryError(f"distance: {inner}") from None
        except GeometryError as wrapped:
            result = self._rolled_back(wrapped, base="B")
        self.assertEqual(result.error_code, "INVALID_INPUT")
        # N9-29: a bare helper message now carries the operation id in front (four-part rule).
        self.assertEqual(result.message, "DIRECT.PULL.SKETCH_REGION: distance: expected a Quantity")
        # A helper's marked refusal; and a geometric failure stays uncoded.
        marked = input_error(GeometryError("DIRECT.PULL.SKETCH_REGION requires parameter 'base'"))
        self.assertEqual(self._rolled_back(marked).error_code, "INVALID_INPUT")
        plain = self._rolled_back(GeometryError("Pocket failed to recompute"), base="B")
        self.assertEqual(plain.error_code, "")
        self.assertEqual(plain.message, "DIRECT.PULL.SKETCH_REGION: Pocket failed to recompute. The model is unchanged -- reduce the size or change the selection, then retry.")  # N9-29
        # An AttributeError is as likely FoamCAD's own defect: never INVALID_INPUT. PLAN-027 RW: it is
        # INTERNAL_FAILURE with a plain message; the Python text stays out of the message.
        own = self._rolled_back(AttributeError("'Part.Feature' object has no attribute 'Refine'"),
                                base="B")
        self.assertEqual(own.error_code, "INTERNAL_FAILURE")
        self.assertNotIn("has no attribute", own.message)

    def test_session_reports_the_facade_code(self):
        from foamcad.agent.protocol import ApiRequest
        from foamcad.agent.session import SessionService
        service = SessionService(self.facade, session_id="t")
        reply = service.execute_command(ApiRequest(operation_id="CAD.BOOLEAN.FUSE",
                                                   params={"base": "Box", "tools": mm(0)}))
        self.assertFalse(reply.ok)
        self.assertEqual(reply.errors[0]["code"], "INVALID_INPUT")
        self.assertIn("tools must be", reply.errors[0]["message"])
        reply = service.execute_command(ApiRequest(operation_id="PREP.HEAL",
                                                   params={"target": "Box", "tolerance": 0.5}))
        self.assertEqual(reply.errors[0]["code"], "INVALID_INPUT")

    def test_typed_keys_appear_in_the_mcp_schema(self):
        from foamcad.agent.discovery import declared_parameters
        schema = declared_parameters("CAD.BOOLEAN.FUSE")["input_schema"]["properties"]
        # BUG-264 NEW-2: FUSE iterates its tools, so a list of names only.
        self.assertEqual(schema["tools"]["type"], "array")
        self.assertEqual(schema["tools"]["items"], {"type": "string", "maxLength": 255})
        # A {document, object} reference only where the handler resolves one.
        targets = declared_parameters("CAD.ASSEMBLY.DUPLICATE")["input_schema"]["properties"]["targets"]
        self.assertEqual(targets["type"], "array")
        ref = targets["items"]
        self.assertEqual(ref["anyOf"][0], {"type": "string", "maxLength": 255})
        self.assertEqual(ref["anyOf"][1]["properties"]["object"], {"type": "string"})
        self.assertEqual(ref["anyOf"][1]["required"], ["object"])
        self.assertEqual({k: v for k, v in schema["name"].items() if k != "description"},
                         {"type": "string", "maxLength": 255})
        # P1: every key is typed and described (refine was {} before).
        self.assertEqual(schema["refine"]["type"], "boolean")
        self.assertTrue(all(prop.get("description") for prop in schema.values()), schema)


class TestFixRound3Spec(unittest.TestCase):
    """BUG-264 / BUG-265: the spec says what the handler does (CPython, no FoamCAD).

    Each case was a value the facade accepted and the handler then ignored,
    misread or crashed on (the ET-22 rows of
    Plan/artifacts/mcp-coverage-20261013/STATUS.md section 4).
    """

    def refused(self, op, needle, **values):
        with self.assertRaises(params.InvalidParameter) as caught:
            params.check(op, values)
        self.assertIn(needle, str(caught.exception))
        return str(caught.exception)

    def passes(self, op, **values):
        params.check(op, values)

    def test_new1_sphere_takes_radius_or_clearance(self):
        self.assertFalse(params.SPEC["CFD.ENCLOSURE.SPHERE"]["clearance"].required)
        self.passes("CFD.ENCLOSURE.SPHERE", around="Body", radius=mm(500))
        self.passes("CFD.ENCLOSURE.SPHERE", around="Body", clearance=mm(50))
        self.passes("CFD.ENCLOSURE.SPHERE", around="Body")

    def test_new2_iterated_names_are_lists(self):
        self.refused("PREP.SHARE_TOPOLOGY", "bodies must be a list of at least 2", bodies="Box")
        self.refused("PREP.SHARE_TOPOLOGY", "bodies must be", bodies=["Box"])
        self.passes("PREP.SHARE_TOPOLOGY", bodies=["Box", "Cyl"])
        self.refused("DIRECT.COMBINE.MERGE", "tools must be a list", base="Box", tools="Cyl")

    def test_new3_index_lists_only(self):
        self.refused("CAD.FILLET", "edges must be a list of 1-based integer indices",
                     base="Box", radius=mm(1), edges=1)
        self.passes("CAD.FILLET", base="Box", radius=mm(1), edges=[1])

    def test_bug229_residual_rectangle_needs_positive_sides(self):
        # A 0 mm side reached the Sketcher, which answered "Both points are equal".
        for key in ("width", "height"):
            for bad in (mm(0), mm(-1)):
                sides = {"width": mm(5), "height": mm(4), key: bad}
                self.refused("CAD.SKETCH.CONSTRAIN", f"{key} {bad} is invalid", **sides)
        self.passes("CAD.SKETCH.CONSTRAIN", width=mm(5), height=mm(4))

    def test_new5_refinement_level_is_the_panel_range(self):
        for bad in (0, 21, "x", mm(3), 2.5):
            self.refused("CFD.REFINEMENT_VOLUME", "level must be", around="Body", level=bad)
        self.passes("CFD.REFINEMENT_VOLUME", around="Body", level=5)

    def test_new6_rule_areas_take_an_area(self):
        for op, key in (("DIRECT.SELECT.RULE", "min_area"), ("DIRECT.SELECT.RULE", "max_area"),
                        ("PREP.DEFEATURE.RULE", "min_face_area"), ("PREP.REMOVE_SMALL", "min_area")):
            required = {k: "Box" for k, p in params.SPEC[op].items() if p.required}
            with self.subTest(op=op, key=key):
                params.check(op, {**required, key: Quantity(5, "mm^2")})
                params.check(op, {**required, key: Quantity(5, "")})
                self.refused(op, f"{key} must be", **required, **{key: 5.0})
                self.refused(op, f"{key} must be", **required, **{key: mm(5)})

    def test_new9_keys_an_op_never_reads_are_refused(self):
        message = self.refused("CAD.BOOLEAN.CUT", "tools must be left out", base="Box", tool="Cyl",
                               tools=["Cyl"])
        self.assertIn("pass tool", message)
        self.refused("CAD.PAD", "axis must be left out", profile="Sketch", axis="X")
        self.refused("DOC.IMPORT.STL", "sew must be left out", path="C:/a.stl", sew=True)
        self.refused("DOC.IMPORT.STEP", "name must be left out", path="C:/a.step", name="A")
        self.refused("DOC.EXPORT.STL", "schema must be left out", path="C:/a.stl", schema="AP242")
        self.passes("DOC.EXPORT.STEP", path="C:/a.step", schema="AP242")
        self.passes("DOC.EXPORT.STL", path="C:/a.stl", binary=True, per_patch_files=True)
        self.refused("CFD.OVERSET_REGION", "mesher decides it", around="Rotor",
                     background="Domain", fringe_layers=3)
        # None is "absent", as for every optional key.
        self.passes("CAD.BOOLEAN.CUT", base="Box", tool="Cyl", tools=None)
        self.passes("DIRECT.FILL.ROUND", base="Box", seed=1, intent="single")
        self.refused("DIRECT.FILL.ROUND", "intent must be", base="Box", seed=1, intent="coplanar")

    def test_new10_impact_is_a_mapping(self):
        self.refused("PARAM.REGISTER", "impact must be", name="L", impact="geometry")

    def test_param_values_typed_by_dimension(self):
        for value in (mm(5), Quantity(10, "deg"), 3, Quantity(2, ""), True, "coarse"):
            self.passes("PARAM.SET", parameter="L", value=value)
        for bad in ({"a": 1}, [1, 2], "x" * 300):
            self.refused("PARAM.SET", "value must be", parameter="L", value=bad)

    def test_conditional_requirements_are_checked(self):
        self.refused("CAD.CHAMFER", "needs angle when mode is 'distance_angle'",
                     base="Box", distance=mm(1), mode="Distance_Angle")
        self.passes("CAD.CHAMFER", base="Box", distance=mm(1), mode="distance_angle",
                    angle=Quantity(30, "deg"))
        self.passes("CAD.CHAMFER", base="Box", distance=mm(1))
        message = self.refused("CFD.SUBTRACT_OBSTACLE", "exactly one of obstacle / obstacles",
                               enclosure="Domain", obstacle="A", obstacles=["B"])
        self.assertIn("got obstacle and obstacles", message)
        self.refused("CFD.SUBTRACT_OBSTACLE", "exactly one of", enclosure="Domain")
        # The zone default is a cylinder; a box needs its lengths.
        self.refused("CFD.POROUS_REGION", "needs radius and height", fluid="F")
        self.refused("CFD.POROUS_REGION", "needs lengths", fluid="F", zone="box")
        self.passes("CFD.POROUS_REGION", fluid="F", zone="box", lengths=[mm(1), mm(2), mm(3)])
        self.passes("CFD.ROTATING_REGION", **{k: "F" for k, p in params.SPEC["CFD.ROTATING_REGION"].items()
                                              if p.required}, radius=mm(1), height=mm(2))
        self.refused("CAD.SKETCH.CONSTRAINT.ADD", "needs value", sketch="S", geometry=0,
                     constraint="radius")
        self.refused("CAD.SKETCH.CONSTRAINT.ADD", "needs other_geometry", sketch="S", geometry=0,
                     constraint="Parallel")
        self.refused("PREP.ANALYZE", "needs pull_direction", target="Box", surface_quality=["draft"])
        self.refused("SEM.BULK_RENAME", "needs find", regions=["r"], operation="find_replace")
        self.refused("CAD.SKETCH.FILLET", "one of corners / edges + points", sketch="S", radius=mm(1))

    def test_rules_publish_as_json_schema(self):
        from foamcad.facade.value_types import AnyRequired, OneRequired, RequiredWhen
        self.assertEqual(AnyRequired("a", ("b", "c")).schema(),
                         {"anyOf": [{"required": ["a"]}, {"required": ["b", "c"]}]})
        self.assertEqual(OneRequired("a", "b").schema(), {"oneOf": [{"required": ["a"]}, {"required": ["b"]}]})
        rule = RequiredWhen("zone", ("cylinder",), ("radius",), default="cylinder")
        self.assertEqual(rule.schema()["then"], {"required": ["radius"]})
        self.assertNotIn("required", rule.schema()["if"])  # absent zone is a cylinder too
        self.assertEqual(RequiredWhen("zone", ("box",), ("lengths",)).schema()["if"]["required"], ["zone"])


if __name__ == "__main__":
    unittest.main()
