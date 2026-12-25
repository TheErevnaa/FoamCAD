# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python contract checks for the approved GUI shell specification."""

from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path


MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from Gui.icon_map import ICON_MAP, missing_source_icons  # noqa: E402
from Gui.ribbon_spec import (  # noqa: E402
    RIBBON_SPEC,
    STRUCTURE_GROUP_ORDER as GROUP_ORDER,
    STRUCTURE_TAB_ORDER as STRUCTURE_TABS,
    TAB_ORDER,
    TOOL_SCHEMAS,
    iter_buttons,
)
from unittest import mock

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove



def _class_method_source(relative_path: str, class_name: str, method_name: str) -> str:
    """Return one method's source without importing GUI/FoamCAD modules."""
    source = MODULE.joinpath(relative_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for member in node.body:
            if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name == method_name:
                return ast.get_source_segment(source, member) or ""
    raise AssertionError("%s.%s not found in %s" % (class_name, method_name, relative_path))


def _class_node(relative_path: str, class_name: str) -> ast.ClassDef:
    source = MODULE.joinpath(relative_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return node
    raise AssertionError("%s not found in %s" % (class_name, relative_path))


def _method_node(relative_path: str, class_name: str, method_name: str) -> ast.FunctionDef:
    cls = _class_node(relative_path, class_name)
    for member in cls.body:
        if isinstance(member, ast.FunctionDef) and member.name == method_name:
            return member
    raise AssertionError("%s.%s not found in %s" % (class_name, method_name, relative_path))


def _call_name(call: ast.Call) -> str:
    return getattr(call.func, "id", None) or getattr(call.func, "attr", None) or ""


def _contains_name(node: ast.AST, name: str) -> bool:
    return any(isinstance(item, ast.Name) and item.id == name for item in ast.walk(node))


def _option_fields(method: ast.FunctionDef) -> dict[str, bool]:
    """Return exact-entry field names and whether each has an explicit seed.

    Most fields name themselves directly. ``CreateBox`` deliberately builds
    three fields from a generator, so the second branch resolves the first
    tuple column instead of exempting that command from the same contract.
    """
    found: dict[str, bool] = {}
    for node in ast.walk(method):
        if not isinstance(node, ast.Call) or _call_name(node) != "OptionField" or not node.args:
            continue
        seeded = len(node.args) >= 4 or any(keyword.arg == "default" for keyword in node.keywords)
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            found[first.value] = seeded
            continue
        if not isinstance(first, ast.Name):
            continue
        for generator in (item for item in ast.walk(method) if isinstance(item, ast.GeneratorExp)):
            if not generator.generators:
                continue
            binding = generator.generators[0]
            target = binding.target
            if not isinstance(target, (ast.Tuple, ast.List)):
                continue
            names = [item.id if isinstance(item, ast.Name) else "" for item in target.elts]
            if first.id not in names:
                continue
            column = names.index(first.id)
            values = binding.iter.elts if isinstance(binding.iter, (ast.Tuple, ast.List)) else ()
            for value in values:
                if not isinstance(value, (ast.Tuple, ast.List)) or column >= len(value.elts):
                    continue
                cell = value.elts[column]
                if isinstance(cell, ast.Constant) and isinstance(cell.value, str):
                    found[cell.value] = seeded
    return found


def _form_node(path: str, owner: str) -> ast.FunctionDef:
    """The method that opens the tool's form: ``open_form`` where a re-edit opens the same one (BUG-4818: Hole,
    Shell; ``Activated`` only reads the selection and calls it), else ``Activated``."""
    named = {member.name for member in _class_node(path, owner).body if isinstance(member, ast.FunctionDef)}
    return _method_node(path, owner, "open_form" if "open_form" in named else "Activated")


def _show_options_call(method: ast.FunctionDef) -> ast.Call:
    calls = [
        node for node in ast.walk(method)
        if isinstance(node, ast.Call) and _call_name(node) == "show_options"
    ]
    if len(calls) != 1:
        raise AssertionError("Activated must install exactly one Options surface; got %d" % len(calls))
    return calls[0]


class _EagerFacadeCalls(ast.NodeVisitor):
    """Find Facade calls executed while Activated is merely opening a form."""

    def __init__(self):
        self.names: list[str] = []

    def visit_FunctionDef(self, node):  # noqa: N802 - ast visitor API
        return  # local callbacks are definitions, not eager execution

    def visit_Lambda(self, node):  # noqa: N802 - ast visitor API
        return  # Apply/Preview callbacks are likewise deferred

    def visit_Call(self, node):  # noqa: N802 - ast visitor API
        name = _call_name(node)
        if name in ("invoke", "preview"):
            self.names.append(name)
        self.generic_visit(node)


# The plan calls this a 22-command package, but its literal list contains 25
# entries when the three enclosures and the two region kinds are counted
# separately. Keep the literal list: silently dropping three to match the
# prose count would make the acceptance check certify less than the plan asks.
_GP2_EXACT_ENTRY = (
    # label, module, Activated owner, editable field names, forwarding shape
    # Pad and Pocket open Gui/solid_options.py; their GP2 contract is audited in Test/test_solid_options.py (A2).
    ("Pull", "Gui/commands.py", "Pull", ("distance", "mode"), "router"),
    ("Move Face", "Gui/commands.py", "MoveFace", ("target", "distance", "position_x", "position_y", "position_z", "rotation", "axis"), "router"),
    ("Replace Face", "Gui/commands_direct.py", "ReplaceFace", ("offset",), "direct"),
    ("Offset Face", "Gui/commands.py", "OffsetFace", ("distance",), "direct"),
    ("Shell Faces", "Gui/commands_direct.py", "ShellBody", ("thickness",), "direct"),
    ("Box", "Gui/commands.py", "CreateBox", ("length", "width", "height"), "direct"),
    ("Cylinder", "Gui/commands.py", "CreateCylinder", ("radius", "height"), "direct"),
    # P12 made this a transform: one "Support" control answers one question,
    # and the answer becomes either plane= or support=/support_face=.
    ("Sketch", "Gui/commands.py", "CreateSketch", ("plane",), "transform"),
    ("Revolve", "Gui/commands.py", "Revolve", ("axis", "angle"), "direct"),
    ("Hole", "Gui/commands.py", "Hole", ("diameter",), "direct"),
    ("Fillet", "Gui/commands.py", "Fillet", ("radius",), "direct"),
    ("Chamfer", "Gui/commands.py", "Chamfer", ("distance",), "direct"),
    ("Shell", "Gui/commands.py", "Shell", ("thickness",), "transform"),
    ("Mirror", "Gui/commands.py", "Mirror", ("plane",), "direct"),
    ("Linear Pattern", "Gui/commands.py", "PatternLinear", ("count", "spacing", "axis"), "direct"),
    ("Circular Pattern", "Gui/commands.py", "PatternCircular", ("count", "angle", "axis"), "direct"),
    ("Box Enclosure", "Gui/commands.py", "EnclosureBox", ("shape", "upstream", "downstream", "side", "flow_axis"), "router"),
    ("Cylinder Enclosure", "Gui/commands_publish.py", "EnclosureCylinder", ("upstream", "downstream", "side", "flow_axis"), "transform"),
    ("Sphere Enclosure", "Gui/commands_publish.py", "EnclosureSphere", ("clearance",), "direct"),
    ("Rotating Region", "Gui/commands.py", "RotatingRegion", ("radius", "height", "base_x", "base_y", "base_z"), "transform"),
    ("Porous Region", "Gui/commands.py", "RotatingRegion", ("radius", "height", "base_x", "base_y", "base_z"), "transform"),
    ("Name Surface", "Gui/commands.py", "NameSurface", ("name", "export_name", "role"), "transform"),
    ("Name Volume", "Gui/commands.py", "NameVolume", ("name", "export_name", "role", "publish"), "transform"),
)


def object_names_of(spec):
    """(tab, group) identities; unique per ribbon, so one per group."""
    return {(tab.label, group.label.replace(" ", "")) for tab in spec for group in tab.groups}


def _nested_entries(spec):
    """Menu entries at any depth below the top-level ribbon buttons."""
    def count(buttons):
        return sum(len(button.menu) + count(button.menu) for button in buttons)
    return sum(count(group.buttons) for tab in spec for group in tab.groups)


class GuiShellContractTests(unittest.TestCase):
    def test_frozen_ribbon_shape(self):
        """Tab order is frozen; sizes are not (BUG-621/662).

        Literal group/button/variant counts broke on every concurrent ribbon
        addition without catching a real defect. The committed per-control rows
        in Test/mcp_coverage/ribbon_routes.csv (regenerated with --write) pin the
        exact ribbon content; what stays here holds for any ribbon size.
        """
        self.assertEqual(
            TAB_ORDER,
            (
                "File", "Design", "Sketch", "Surface", "Display", "Assembly", "Measure",
                "Drawing", "Drafting", "BIM", "Repair", "Prepare", "Regions", "Parameters",
                "Publish", "Material", "Advanced",
            ),
        )
        groups = sum(len(tab.groups) for tab in RIBBON_SPEC)
        buttons = sum(len(group.buttons) for tab in RIBBON_SPEC for group in tab.groups)
        self.assertTrue(all(tab.groups for tab in RIBBON_SPEC), "a tab has no groups")
        self.assertTrue(
            all(group.buttons for tab in RIBBON_SPEC for group in tab.groups), "a group has no buttons")
        # Group objectNames are (tab, label without spaces); they must be unique.
        self.assertEqual(groups, len(object_names_of(RIBBON_SPEC)))
        # iter_buttons() recurses into split-button menus; it must yield every
        # top-level button and every menu entry exactly once.
        self.assertEqual(sum(1 for _ in iter_buttons()), buttons + _nested_entries(RIBBON_SPEC))

    def test_every_ribbon_button_has_a_stock_icon(self):
        unknown = sorted(
            {button.icon for _tab, _group, button in iter_buttons()} - set(ICON_MAP)
        )
        self.assertEqual(unknown, [])
        self.assertEqual(missing_source_icons(), {})
        # BUG-621/662: no literal ICON_MAP size; the two checks above are the guarantee
        # (every control's icon is mapped, every mapping resolves to a stock FoamCAD file).

    def test_techdraw_icons_ship_without_a_source_checkout(self):
        # BUG-3529: TechDrawGui's Qt resource is not loaded at start-up, so a build with no source tree drew the
        # Drawing buttons blank; each TechDraw SVG the map uses ships, unchanged, as a listed plain file.
        root = MODULE.parents[2]
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for key, relative in ICON_MAP.items():
            if not relative.startswith("src/Mod/TechDraw/"):
                continue
            name = Path(relative).name
            shipped = MODULE / "Resources" / "techdraw-icons" / name
            self.assertTrue(shipped.is_file(), key)
            self.assertEqual(shipped.read_bytes().replace(b"\r\n", b"\n"),  # checkout line endings may differ
                             (root / relative).read_bytes().replace(b"\r\n", b"\n"), key)
            self.assertIn("Resources/techdraw-icons/" + name, cmake, key)

    def test_no_tab_shows_one_image_for_two_commands(self):
        """Within a tab, different commands never resolve to one SVG (item 6).

        Stock FoamCAD also ships a few different files with the same drawing
        (view-isometric.svg / DrawStyleShaded.svg); those need rendered pixels
        and are covered by the live probe G-verify-round2/p6_icons.py.
        """
        from Gui.icon_map import icon_path

        clashes = []
        for tab in RIBBON_SPEC:
            seen = {}
            for _tab, _group, button in iter_buttons():
                if _tab is not tab:
                    continue
                owner = seen.setdefault(icon_path(button.icon), button.action)
                if owner != button.action:
                    clashes.append((tab.label, owner, button.action, button.icon))
        self.assertEqual(clashes, [])

    def test_foamcad_actions_are_registered_by_a_command_family(self):
        registered = set()
        for path in MODULE.joinpath("Gui").glob("commands*.py"):
            registered.update(
                re.findall(r'[\"\'](FoamCAD_[A-Za-z0-9_]+)[\"\']\s*:', path.read_text(encoding="utf-8"))
            )
        referenced = {
            button.action
            for _tab, _group, button in iter_buttons()
            if button.action.startswith("FoamCAD_")
        }
        self.assertEqual(sorted(referenced - registered), [])

    def test_no_gp7_scope_remains_proposed(self):
        proposed = [button for _tab, _group, button in iter_buttons() if button.status == "proposed"]
        self.assertEqual(proposed, [])
        self.assertFalse(any(button.status == "backend-ready" for _tab, _group, button in iter_buttons()))

    def test_structure_and_context_contracts_are_exact(self):
        self.assertEqual(
            GROUP_ORDER,
            (
                "Source", "Construction", "Domains", "Direct Edit Stack",
                "Named Regions", "Parameters", "Publications",
            ),
        )
        self.assertEqual(
            STRUCTURE_TABS,
            ("Structure", "Layers", "Selection", "Groups", "Views"),
        )
        self.assertEqual(
            tuple(TOOL_SCHEMAS),
            (
                "Select", "Pull", "Move", "Fill", "Combine", "Enclosure",
                "Volume Extract", "Name Surface", "Name Volume", "Stitch", "Measure",
            ),
        )

    def test_structure_hosts_native_tree_without_heuristic_copy(self):
        structure_source = MODULE.joinpath("Gui", "structure.py").read_text(encoding="utf-8")
        provider_source = MODULE.joinpath("Gui", "viewprovider.py").read_text(encoding="utf-8")
        self.assertNotIn("QtWidgets.QTreeWidget(", structure_source)
        self.assertNotIn("def _category(", structure_source)
        self.assertNotIn("document.Objects", structure_source)
        self.assertIn('NATIVE_MODEL_DOCK_NAME = "Model"', structure_source)
        self.assertIn("native_panel.setParent(page)", structure_source)
        self.assertIn("def claimChildren(self):", provider_source)

    def test_gp2_every_planned_command_defers_seeded_values_until_apply(self):
        """GP2 defaults pre-fill Options; opening a command mutates nothing."""
        self.assertEqual(len(_GP2_EXACT_ENTRY), 23)
        for label, path, owner, expected_fields, _flow in _GP2_EXACT_ENTRY:
            with self.subTest(command=label):
                method = _form_node(path, owner)
                actual_fields = _option_fields(method)
                self.assertTrue(set(expected_fields) <= set(actual_fields), actual_fields)
                self.assertTrue(
                    all(actual_fields[name] for name in expected_fields),
                    "every editable field must carry an explicit pre-filled seed",
                )
                _show_options_call(method)

                eager = _EagerFacadeCalls()
                for statement in method.body:
                    if label == "Sketch" and isinstance(statement, ast.If) and ast.unparse(statement.test) == "pick is not None":
                        # Explicitly choosing a planar face starts drawing now;
                        # the no-selection plane picker still defers creation.
                        self.assertTrue(any(isinstance(node, ast.Return) for node in statement.body))
                        continue
                    eager.visit(statement)
                self.assertEqual(
                    eager.names,
                    [],
                    "opening Options must not silently invoke a default-valued operation",
                )

        porous = _class_node("Gui/commands.py", "PorousRegion")
        self.assertTrue(
            any(isinstance(base, ast.Name) and base.id == "RotatingRegion" for base in porous.bases)
        )
        self.assertFalse(
            any(isinstance(member, ast.FunctionDef) and member.name == "Activated" for member in porous.body),
            "Porous Region must inherit the same exact-entry path audited above",
        )

    def test_gp2_apply_callbacks_forward_the_live_values_to_the_facade(self):
        """GP2 Apply uses the host's live ``values`` mapping, never constants."""
        for label, path, owner, _expected_fields, flow in _GP2_EXACT_ENTRY:
            with self.subTest(command=label):
                method = _form_node(path, owner)
                show = _show_options_call(method)
                self.assertGreaterEqual(len(show.args), 4)
                apply = show.args[3]
                if isinstance(apply, ast.Name):
                    # BUG-2349: a named apply(values) whose `start` lambda invokes once the centroid is in
                    named = next(node for node in ast.walk(method)
                                 if isinstance(node, ast.FunctionDef) and node.name == apply.id)
                    start = next(node for node in ast.walk(named) if isinstance(node, ast.Lambda))
                    apply = ast.Lambda(args=named.args, body=start.body)
                self.assertIsInstance(apply, ast.Lambda)
                self.assertEqual([arg.arg for arg in apply.args.args], ["values"])
                self.assertTrue(_contains_name(apply.body, "values"))

                helpers = {
                    member.name: member
                    for member in method.body
                    if isinstance(member, ast.FunctionDef)
                }
                body = apply.body
                self.assertIsInstance(body, ast.Call)
                if _call_name(body) == "create_and_draw":
                    creator = helpers["create_and_draw"]
                    calls = [node for node in ast.walk(creator)
                             if isinstance(node, ast.Call) and _call_name(node) in ("invoke", "invoke_then")]
                    self.assertEqual(len(calls), 1)
                    body = calls[0]

                if _call_name(body) == "request":
                    # SM-61: Fillet picks its operation (constant or variable
                    # radius) from the live values, then calls invoke with them.
                    self.assertTrue(isinstance(body.args[0], ast.Name) and body.args[0].id == "invoke")
                    self.assertTrue(_contains_name(body.args[1], "values"))
                    helper = next(node for node in ast.walk(method)
                                  if isinstance(node, ast.FunctionDef) and node.name == "request")
                    built = next(node for node in ast.walk(helper)
                                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call))
                    self.assertTrue(_contains_name(built.value, "values"))
                    sent = next(node for node in ast.walk(helper)
                                if isinstance(node, ast.Call) and _call_name(node) == "call")
                    self.assertTrue(any(keyword.arg is None and _contains_name(keyword.value, "params")
                                        for keyword in sent.keywords),
                                    "Apply must unpack the params built from the live form mapping")
                    continue

                if flow == "direct":
                    # PLAN-019 P3: a call site that used the result goes through invoke_then(op, then, **params);
                    # W3: a pass-through apply goes through invoke_scheduled / scheduled(invoke, op, **params).
                    self.assertIn(_call_name(body), ("invoke", "invoke_then", "invoke_scheduled", "scheduled"))
                    forwarded = [
                        keyword.value for keyword in body.keywords
                        if keyword.arg is None
                    ]
                    self.assertTrue(
                        any(_contains_name(value, "values") for value in forwarded),
                        "Apply must unpack the live form mapping into invoke",
                    )
                    continue

                if flow == "transform":
                    self.assertIn(_call_name(body), ("invoke", "invoke_then", "invoke_scheduled", "scheduled"))
                    forwarded = [
                        keyword.value for keyword in body.keywords
                        if keyword.arg is None
                    ]
                    transform_calls = [
                        value for value in forwarded
                        if isinstance(value, ast.Call) and _call_name(value) == "params"
                    ]
                    self.assertEqual(len(transform_calls), 1)
                    self.assertTrue(_contains_name(transform_calls[0], "values"))
                    transform = helpers.get("params")
                    self.assertIsNotNone(transform)
                    self.assertTrue(_contains_name(transform, "values"))
                    returns = [node.value for node in ast.walk(transform) if isinstance(node, ast.Return)]
                    self.assertTrue(
                        any(value is not None and _contains_name(value, "values") for value in returns),
                        "the transform must return data derived from the form mapping",
                    )
                    continue

                self.assertEqual(flow, "router")
                self.assertEqual(_call_name(body), "run")
                self.assertTrue(
                    any(isinstance(arg, ast.Name) and arg.id == "values" for arg in body.args)
                )
                self.assertTrue(
                    any(isinstance(arg, ast.Name) and arg.id == "invoke" for arg in body.args)
                )
                router = helpers.get("run")
                transform = helpers.get("params")
                self.assertIsNotNone(router)
                self.assertIsNotNone(transform)
                routed_dispatches = [
                    node for node in ast.walk(router)
                    if isinstance(node, ast.Call) and _call_name(node) == "dispatcher"
                ]
                self.assertTrue(routed_dispatches)
                self.assertTrue(
                    any(
                        isinstance(node, ast.Call)
                        and _call_name(node) == "params"
                        and _contains_name(node, "values")
                        for node in ast.walk(router)
                    ),
                    "the router must build its Facade payload from live values",
                )
                self.assertTrue(
                    any(
                        keyword.arg is None
                        for call in routed_dispatches for keyword in call.keywords
                    ),
                    "the routed Facade call must unpack the derived payload",
                )
                self.assertTrue(_contains_name(transform, "values"))

    def test_gp3_read_only_results_use_persistent_gui_surfaces(self):
        """GP3: a Report-view echo must never be the only readable result."""
        inspect_methods = (
            ("Gui/commands.py", "Measure", "show_result_in_inspect"),
            ("Gui/commands.py", "Select", "show_result_in_inspect"),
            ("Gui/commands.py", "_SelectByIntent", "show_result_in_inspect"),
            ("Gui/commands.py", "ShowStack", "show_inspect_payload"),
            ("Gui/commands.py", "_TargetCommand", "show_result_in_inspect"),
            # A6-06: the named-region checks show an issue list (Gui/panel_checks.py).
            ("Gui/commands.py", "DetectOverlap", "_show_check"),
            ("Gui/commands.py", "FindUnassigned", "_show_check"),
            ("Gui/commands.py", "ValidateNames", "_show_check"),
            ("Gui/commands.py", "ReviewQueue", "_show_check"),
            ("Gui/commands_regions.py", "SuggestNames", "show_result_in_inspect"),
            ("Gui/commands_regions.py", "EvaluateRule", "show_result_in_inspect"),
        )
        for path, class_name, surface in inspect_methods:
            with self.subTest(command=class_name):
                body = _class_method_source(path, class_name, "Activated")
                self.assertIn(surface, body)
                self.assertNotIn("PrintMessage", body)

        validate = _class_method_source(
            "Gui/commands_publish.py", "ValidatePackage", "Activated"
        )
        self.assertIn("show_publish_panel", validate)
        self.assertIn("validate_package", validate)
        self.assertNotIn("PrintMessage", validate)

        operation_journal = next(
            button
            for _tab, _group, button in iter_buttons()
            if button.label == "Job Status"
        )
        self.assertEqual(operation_journal.action, "FoamCAD_QueryJobStatus")
        query = _class_method_source("Gui/commands_query.py", "_QueryCommand", "Activated")
        self.assertIn("show_query_panel", query)


class _Item:
    """A QTreeWidgetItem stand-in: label, children, hidden flag and one data slot per role."""

    def __init__(self, label, *children, hidden=False):
        self.label, self.children, self.hidden, self.roles = label, list(children), hidden, {}

    def text(self, _column):
        return self.label

    def childCount(self):  # noqa: N802 - Qt API
        return len(self.children)

    def child(self, index):
        return self.children[index]

    def isHidden(self):  # noqa: N802 - Qt API
        return self.hidden

    def setHidden(self, hidden):  # noqa: N802 - Qt API
        self.hidden = hidden

    def data(self, _column, role):
        return self.roles.get(role)

    def setData(self, _column, role, value):  # noqa: N802 - Qt API
        self.roles[role] = value


class StructureTabsAreListsTests(unittest.TestCase):
    """A6-27: the side tabs list regions, views, layers and related selections; the tree filters live."""

    @classmethod
    def setUpClass(cls):
        from Gui import structure

        cls.structure = structure

    def test_side_tabs_are_found_by_key_not_by_translated_text(self):
        """BUG-2527: in German the tab text is "Gruppen", so a tabText lookup never filled the lists."""
        import inspect

        source = inspect.getsource(self.structure)
        self.assertNotIn("tabText(", source)
        self.assertIn("tabs.tabBar().setTabData(index, key)", source)
        for key in ("Layers", "Selection", "Groups", "Views"):
            self.assertIn('_add_action_page(tabs, "%s", tr("%s"), (' % (key, key), source)

    def tree(self):
        self.box = _Item("Box")
        self.pad = _Item("Pad")
        self.body = _Item("Body", self.pad, _Item("Sketch"))
        self.origin = _Item("Origin", hidden=True)  # hidden by the native tree itself
        return _Item("", _Item("Doc", self.box, self.body, self.origin))

    def test_the_filter_keeps_matches_and_their_ancestors(self):
        root = self.tree()
        self.assertEqual(self.structure.filter_tree(root, "pa"), 1)
        doc = root.child(0)
        self.assertFalse(doc.hidden)
        self.assertFalse(self.body.hidden, "an ancestor of a match stays")
        self.assertFalse(self.pad.hidden)
        self.assertTrue(self.box.hidden)
        self.assertTrue(self.body.child(1).hidden)

    def test_clearing_shows_only_what_the_filter_hid(self):
        root = self.tree()
        self.structure.filter_tree(root, "pad")
        self.assertEqual(self.structure.filter_tree(root, ""), 0)
        self.assertFalse(self.box.hidden)
        self.assertFalse(self.body.child(1).hidden)
        self.assertTrue(self.origin.hidden, "an item the native tree hid stays hidden")

    def test_regions_then_saved_selections_are_the_groups_list(self):
        rows = self.structure.group_rows(
            [{"display_name": "Inlet", "role": "inlet", "member_count": 1, "members": ["D#Box.Face1"]},
             {"display_name": "Walls", "role": "wall", "member_count": 3}],
            [{"display_name": "picked", "member_count": 2}])
        self.assertEqual([text for text, _row in rows],
                         ["Inlet  (inlet, 1 face)", "Walls  (wall, 3 faces)", "Saved selection: picked  (2)"])
        self.assertEqual(rows[0][1]["members"], ["D#Box.Face1"])

    def test_a_layer_is_the_stock_draft_layer(self):
        class Proxy:
            Type = "Layer"

        class Obj:
            pass

        layer, body = Obj(), Obj()
        layer.Proxy = Proxy()
        self.assertTrue(self.structure.is_layer(layer))
        self.assertFalse(self.structure.is_layer(body))

    def test_each_side_tab_gets_a_list_and_the_search_filters(self):
        source = MODULE.joinpath("Gui", "structure.py").read_text(encoding="utf-8")
        for label in ("Layers", "Selection", "Groups", "Views"):
            self.assertIn('"%s": _add_list(' % label, source)
        self.assertIn('invoke("CAD.VISIBILITY.SET"', source)  # layer visibility through the facade
        self.assertIn("panel_suggest.counts_for(obj, seed, counted)", source)  # DIRECT.SELECT, then=
        self.assertIn("filter_tree(tree.invisibleRootItem(), search.text())", source)

    def test_the_views_list_follows_the_camera_store(self):
        """BUG-2889: a saved view lands in the camera store object, so the Views list refreshes on it."""
        from foamcad.cad import camera_ops

        class Obj:
            pass

        store, body, layer = Obj(), Obj(), Obj()
        store.Name, body.Name, layer.Name = camera_ops.STORE_OBJECT, "Box", "Layer"
        layer.Proxy = type("P", (), {"Type": "Layer"})()
        follow = self.structure.lists_follow
        self.assertEqual(self.structure.CAMERA_STORE, camera_ops.STORE_OBJECT)
        self.assertTrue(follow(store))
        self.assertTrue(follow(store, camera_ops.STORE_PROPERTY))
        self.assertFalse(follow(store, "Label"))
        self.assertFalse(follow(body))
        self.assertFalse(follow(body, "Label"))
        self.assertTrue(follow(layer))
        self.assertTrue(follow(layer, "Group"))
        self.assertFalse(follow(layer, "Placement"))

    def test_a_layers_row_edit_is_a_rename_or_a_tick(self):
        """BUG-2888: the in-place rename and the visibility tick arrive on the same itemChanged signal."""
        change = self.structure.layer_change
        self.assertEqual(change(True, "Layer", " Walls ", True, True), ("rename", "Walls"))
        self.assertIsNone(change(True, "Layer", "Layer", True, True), "the same label renames nothing")
        self.assertIsNone(change(True, "Layer", "  ", True, True), "an empty label renames nothing")
        self.assertEqual(change(False, "Layer", "Layer  (2)", True, False), ("visible", False))
        self.assertEqual(change(False, "Layer", "Layer  (2)", False, True), ("visible", True))
        self.assertIsNone(change(False, "Layer", "Layer  (2)", True, True), "a refill is not a tick")
        self.assertEqual(self.structure.layer_row_text("Walls", 3), "Walls  (3)")

    def test_the_layers_tab_manages_layers_through_the_facade(self):
        """BUG-2888/2862/2889: Layers holds layer controls, Views the view ones (grid, axes, Isometric, Save)."""
        source = MODULE.joinpath("Gui", "structure.py").read_text(encoding="utf-8")
        layers = source[source.index('_add_action_page(tabs, "Layers"'):source.index('selection_page =')]
        views = source[source.index('_add_action_page(tabs, "Views"'):source.index("layout.addWidget(tabs)")]
        for text in ("New layer", "Add selection", "Rename", "Delete layer"):
            self.assertIn('("%s", ' % text, layers)
        self.assertNotIn("Toggle grid", layers)
        for text in ("Save view", "Isometric", "Toggle grid", "Toggle axes"):
            self.assertIn('("%s", ' % text, views)
        self.assertNotIn("Axonometric", views)
        for op in ('invoke("DRAFT.LAYER"', 'invoke("CAD.OBJECT.RENAME"', 'invoke("CAD.DELETE"'):
            self.assertIn(op, source)
        self.assertNotIn("View > Named Views > Save View keeps", source)

    def test_the_theme_tree_font_is_handed_back_once(self):
        """BUG-2887: the dark theme pack's 11 pt tree font (interface 9 pt) follows the interface, once."""
        from Gui import dock_style

        self.assertTrue(dock_style.tree_font_reset(11, False))
        self.assertFalse(dock_style.tree_font_reset(11, True), "once only")
        self.assertFalse(dock_style.tree_font_reset(12, False), "a size the user chose stays")
        self.assertFalse(dock_style.tree_font_reset(0, False))


if __name__ == "__main__":
    unittest.main()
