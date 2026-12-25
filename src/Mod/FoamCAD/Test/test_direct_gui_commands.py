# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the Direct Edit family's GUI commands (Gui/commands_direct.py).

Runs without FoamCAD. `Gui/commands.py` imports FoamCAD and FoamGui at module
scope, so both are stubbed here -- deliberately as *empty* modules rather than
mocks that answer everything, because a command that reaches into FoamCAD at
import time should fail this suite loudly rather than pass against a mock.

What these assert is the join between the matrix and the toolbar: every command
names a committed row, every row it names has a registered handler behind the
Facade, and the fourteen DIRECT rows that had no GUI command now have exactly
one each. That is the §3.10 property -- a declaration of `gui=required` must
correspond to something a user can actually press.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.cad import HANDLERS as CAD_HANDLERS  # noqa: E402
    from foamcad.direct import HANDLERS  # noqa: E402

    from Gui import commands as curated  # noqa: E402
    from Gui import commands_direct  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

#: The rows this module exists to close: every V1 direct_edit row that declares
#: gui=required and had no command in the curated set.
EXPECTED_OPERATIONS = frozenset(
    {
        "CAD.DRAFT",
        "DIRECT.COMBINE.INTERSECT",
        "DIRECT.COMBINE.MERGE",
        "DIRECT.COMBINE.SUBTRACT",
        "DIRECT.FILL.LOOP_PATCH",
        "DIRECT.IMPRINT",
        "DIRECT.MOVE.BODY",
        "DIRECT.MOVE.COMPONENT",
        "DIRECT.MOVE.FACE",  # Move with Relations (CR-05)
        "DIRECT.PULL.CONICAL",
        "DIRECT.PULL.EDGE_ROUND",
        "DIRECT.PULL.REVOLVE",
        "DIRECT.PULL.SKETCH_REGION",
        "DIRECT.PULL.SWEEP",
        "DIRECT.REPLACE_FACE.ANALYTIC",
        "DIRECT.REPLACE_FACE.NURBS",
        "DIRECT.SELECT.RULE",
        "DIRECT.SHELL",
        "DIRECT.SPLIT.BODY",
        "DIRECT.SPLIT.FACE",
    }
)


class ReferenceListTests(unittest.TestCase):
    def test_hidden_internals_are_not_offered(self):
        # BUG-3563: Move's Reference list opened on FuseS0 and held every helper curve of the document
        def item(name, shown, **more):
            return types.SimpleNamespace(Name=name, ViewObject=types.SimpleNamespace(Visibility=shown), **more)

        moved = item("Body", True, Placement=1)
        document = types.SimpleNamespace(Objects=[moved, item("FuseS0", False, Placement=1),
                                                  item("Arm", True, Placement=1), item("Group", True)])
        self.assertEqual(commands_direct.shown_names(document, moved, "Placement"), ("Arm",))


class TestCommandSet(unittest.TestCase):
    def setUp(self):
        self.commands = commands_direct.COMMANDS
        self.registry = CapabilityRegistry.from_csv()

    def test_every_expected_operation_has_exactly_one_command(self):
        operations = [cls.operation_id for cls in self.commands.values()]
        self.assertEqual(sorted(operations), sorted(EXPECTED_OPERATIONS))

    def test_names_are_foamcad_prefixed(self):
        """3.3: native FoamCAD commands stay registered, so ours must not clash."""
        for name in self.commands:
            with self.subTest(command=name):
                self.assertTrue(name.startswith("FoamCAD_"), name)

    def test_no_name_shadows_a_curated_command(self):
        """`discover_family_commands` keeps the first and reports a collision."""
        clashing = sorted(set(self.commands) & set(curated.COMMANDS))
        self.assertEqual(clashing, [], f"names already used by commands.py: {clashing}")

    def test_every_command_names_a_committed_facade_row(self):
        """3.5: a button routes to the Facade, so the row must declare one."""
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertIn(cls.operation_id, self.registry)
                self.assertTrue(
                    self.registry.get(cls.operation_id).has_facade_command,
                    f"{cls.operation_id} has a GUI command but facade != required",
                )

    def test_every_command_names_a_row_that_asks_for_a_gui(self):
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertTrue(
                    self.registry.get(cls.operation_id).is_available_in_gui,
                    f"{cls.operation_id} is not offered in the GUI by the matrix",
                )

    def test_every_command_has_a_registered_handler(self):
        """A button whose handler is unregistered fails at runtime, not here."""
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertIn(cls.operation_id, {**HANDLERS, **CAD_HANDLERS})

    def test_every_command_carries_menu_text_and_a_tooltip(self):
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertTrue(cls.menu_text.strip())
                self.assertTrue(cls.tool_tip.strip())

    def test_every_command_implements_activated(self):
        """The base raises NotImplementedError; a dead button is worse than none."""
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertIsNot(
                    cls.Activated, commands_direct._FoamCADCommand.Activated
                )

    def test_no_tooltip_claims_automation_safety(self):
        """3.10: six of these rows are review_required, not automation_safe.

        The tooltip is the one place a user reads about an operation before
        running it, and none of them may imply an automation guarantee the
        matrix does not give.
        """
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertNotIn("automation", cls.tool_tip.lower())

    def test_no_tooltip_names_the_interaction_benchmark(self):
        """2.4: the SpaceClaim comparison must not appear in a user-visible string."""
        for name, cls in self.commands.items():
            with self.subTest(command=name):
                self.assertNotIn("spaceclaim", cls.tool_tip.lower())
                self.assertNotIn("spaceclaim", cls.menu_text.lower())


class TestToolbar(unittest.TestCase):
    def test_toolbar_is_exactly_the_command_set(self):
        self.assertEqual(
            sorted(commands_direct.TOOLBAR), sorted(commands_direct.COMMANDS)
        )

    def test_toolbar_has_no_duplicates(self):
        self.assertEqual(
            len(commands_direct.TOOLBAR), len(set(commands_direct.TOOLBAR))
        )


class TestTwoBodyCommit(unittest.TestCase):
    def test_subtract_intersect_split_and_imprint_wait_for_done(self):
        targets = (
            commands_direct.SplitBody, commands_direct.SplitFace,
            commands_direct.Imprint,
        )
        for command_type in targets:
            with self.subTest(command=command_type.operation_id):
                command = command_type()
                # PLAN-021 3A (A2-06): the picks fill the Body / Cutter boxes; the request reads the boxes.
                command._picked_objects = lambda: [types.SimpleNamespace(Name="Base"),
                                                   types.SimpleNamespace(Name="Tool")]
                with patch("Gui.options_host.show_options") as options, \
                     patch.object(commands_direct, "invoke") as invoke, \
                     patch.object(commands_direct, "preview") as preview:
                    command.Activated()
                    invoke.assert_not_called()
                    preview.assert_not_called()
                    args, kwargs = options.call_args
                    values = {f.name: f.default for f in args[2]}
                    self.assertEqual((values["base"], values["tool"]), ("Base", "Tool"))
                    # A2-06 (2A declared): Extend and, on Split Body, Keep default to the plain cut and send nothing;
                    # so do Cutter face and Name (PLAN-024 3-A, BUG-2759), empty by default.
                    common = {"extend", "tool_face", "name"}
                    self.assertEqual(set(values) - {"base", "tool"},
                                     common | {"keep"} if command_type is commands_direct.SplitBody else common)
                    kwargs["preview"](values)
                    preview.assert_called_once_with(command.operation_id,
                                                    base="Base", tool="Tool")
                    args[3](values)
                    invoke.assert_called_once_with(command.operation_id,
                                                   base="Base", tool="Tool")

    def test_combine_entries_open_the_combine_panel_preset_and_wait_for_done(self):
        """Fix round 6 row 36: Subtract and Intersect open Combine's one panel."""
        for command_type, preset in ((commands_direct.CombineSubtract, "Subtract"),
                                     (commands_direct.CombineIntersect, "Intersect"),
                                     (commands_direct.CombineMerge, "Merge")):
            with self.subTest(command=command_type.operation_id):
                command = command_type()
                part = dict(TypeId="Part::Feature", getParentGeoFeatureGroup=lambda: None)
                command._selected = lambda: [types.SimpleNamespace(Name="Base", **part),
                                             types.SimpleNamespace(Name="Tool", **part)]
                prefs = types.SimpleNamespace(GetBool=lambda _key, default: default)
                with patch("Gui.options_host.show_options") as options,                      patch.object(commands_direct.FoamApp, "ParamGet", create=True,
                                  new=lambda _path: prefs),                      patch.object(commands_direct, "invoke") as invoke,                      patch.object(commands_direct, "preview") as preview:
                    command.Activated()
                    invoke.assert_not_called()
                    preview.assert_not_called()
                    args, kwargs = options.call_args
                    self.assertEqual(args[:2], ("Combine", "Combine"))
                    fields = {field.name: field for field in args[2]}
                    self.assertEqual(fields["operation"].default, preset)
                    values = {name: field.default for name, field in fields.items()}
                    kwargs["preview"](values)
                    preview.assert_called_once_with(command_type.operation_id,
                                                    base="Base", tool="Tool", refine=True)
                    args[3](values)
                    invoke.assert_called_once_with(command_type.operation_id,
                                                   base="Base", tool="Tool", refine=True)


class TestResources(unittest.TestCase):
    """`_FoamCADCommand` owns availability and disclosure; these inherit it."""

    def test_get_resources_reports_menu_text_and_tooltip(self):
        for name, cls in commands_direct.COMMANDS.items():
            with self.subTest(command=name):
                resources = cls().GetResources()
                self.assertEqual(resources["MenuText"], cls.menu_text)
                self.assertIn(cls.tool_tip, resources["ToolTip"])

    def test_inactive_without_a_document(self):
        """No document, no button. The stub's ActiveDocument is None."""
        for name, cls in commands_direct.COMMANDS.items():
            with self.subTest(command=name):
                self.assertFalse(cls().IsActive())


class TestPullOptionParams(unittest.TestCase):
    """TI-A-23: the Pull dock's option fields map to facade parameters."""

    def test_defaults_add_nothing(self):
        self.assertEqual(curated._pull_option_params(
            {"symmetric": False, "through_all": False, "thickness": 0.0,
             "direction": "Face normal", "direction_ref": ""}), {})
        self.assertEqual(curated._pull_option_params({}), {})

    def test_each_option_maps(self):
        from foamcad.facade import Quantity
        wall = Quantity(1.5, "mm")
        self.assertEqual(curated._pull_option_params(
            {"symmetric": True, "through_all": True, "thickness": wall, "direction": "Y"}),
            {"symmetric": True, "through_all": True, "thickness": wall, "direction": "Y"})
        self.assertEqual(curated._pull_option_params(
            {"direction": "Reference", "direction_ref": " Box.Edge3 "}), {"direction": "Box.Edge3"})

    def test_cleared_reference_returns_to_the_face_normal(self):
        # PLAN-021 3A (lead decision): clearing the Direction reference pick goes back to the face normal.
        self.assertEqual(curated._pull_option_params({"direction": "Reference", "direction_ref": ""}), {})

    def test_reverse_direction_flips_the_distance(self):
        from foamcad.facade import Quantity
        values = curated.pull_flipped({"distance": Quantity(5.0, "mm"), "direction_flip": True})
        self.assertEqual(values, {"distance": Quantity(-5.0, "mm")})
        self.assertEqual(curated.pull_flipped({"distance": Quantity(5.0, "mm")}),
                         {"distance": Quantity(5.0, "mm")})
        # PLAN-037: the box is hidden for Face normal, so a tick left in it turns nothing round
        hidden = {"distance": Quantity(5.0, "mm"), "direction_flip": True, "direction": "Face normal"}
        self.assertEqual(curated.pull_flipped(hidden)["distance"], Quantity(5.0, "mm"))

    def test_facade_recognises_every_mapped_key(self):
        from foamcad.direct.pull_result import OPTION_KEYS, has_options
        self.assertEqual(set(OPTION_KEYS), {"symmetric", "through_all", "thickness", "direction", "taper"})
        self.assertFalse(has_options({"distance": 1}))
        self.assertTrue(has_options({"direction": "X"}))


class TestNurbsReplaceParams(unittest.TestCase):
    """BUG-391: option fields arrive as Quantity; float() on one raised TypeError."""

    def test_quantity_values_become_mm_quantities(self):
        from foamcad.facade import Quantity
        params = commands_direct.nurbs_replace_params("Box", 6, {
            "replacement_ref": "Patch.Face1",
            "boundary_tolerance": Quantity(0.001, "mm"),
            "max_deviation": Quantity(0.5, "cm")})
        self.assertEqual(params["boundary_tolerance"], Quantity(0.001, "mm"))
        self.assertEqual(params["max_deviation"], Quantity(5.0, "mm"))
        self.assertEqual((params["base"], params["face"], params["replacement"],
                          params["replacement_face"]), ("Box", 6, "Patch", 1))

    def test_zero_deviation_is_no_limit_and_bare_numbers_are_mm(self):
        from foamcad.facade import Quantity
        params = commands_direct.nurbs_replace_params("Box", 6, {
            "replacement_ref": "Patch.Face1", "boundary_tolerance": 0.002,
            "max_deviation": Quantity(0.0, "mm")})
        self.assertNotIn("max_deviation", params)
        self.assertEqual(params["boundary_tolerance"], Quantity(0.002, "mm"))


class TestShellThicknessDefault(unittest.TestCase):
    """G: Shell's 2 mm default shrinks to fit a small part, as Thickness does."""

    @staticmethod
    def _shape(*lengths):
        return types.SimpleNamespace(Edges=[types.SimpleNamespace(Length=v) for v in lengths])

    def test_a_large_part_keeps_two_millimetres(self):
        self.assertEqual(commands_direct.shell_thickness_default(self._shape(50.0, 20.0)), 2.0)

    def test_a_small_part_gets_a_smaller_default(self):
        self.assertEqual(commands_direct.shell_thickness_default(self._shape(3.0, 1.0)), 0.5)
        self.assertEqual(commands_direct.shell_thickness_default(self._shape(0.3)), 0.1)

    def test_an_unmeasurable_shape_keeps_the_nominal(self):
        self.assertEqual(commands_direct.shell_thickness_default(self._shape()), 2.0)


class TestFilletRadiusMode(unittest.TestCase):
    """SM-61: the Fillet panel sends a constant radius to CAD.FILLET and a
    varying one, with its stations, to CAD.FILLET.VARIABLE."""

    VALUES = {"radius_mode": "Constant", "radius": 2.0, "radius_start": 2.0,
              "radius_end": 4.0, "stations": ""}

    def test_constant_is_the_plain_fillet(self):
        op, params = curated.fillet_request(dict(self.VALUES), "Block", [3])
        self.assertEqual(op, "CAD.FILLET")
        self.assertEqual(params, {"base": "Block", "edges": [3], "radius": 2.0})
        self.assertIn(op, CAD_HANDLERS)

    def test_variable_sends_its_ends_and_stations(self):
        values = dict(self.VALUES, radius_mode="Variable", stations=" 0.25:8 ; 0.6:5.5 ;")
        op, params = curated.fillet_request(values, "Block", [3, 7])
        self.assertEqual(op, "CAD.FILLET.VARIABLE")
        self.assertIn(op, CAD_HANDLERS)
        self.assertEqual((params["radius_start"], params["radius_end"]), (2.0, 4.0))
        self.assertEqual([(s["at"], s["radius"].value, s["radius"].unit) for s in params["stations"]],
                         [(0.25, 8.0, "mm"), (0.6, 5.5, "mm")])
        self.assertNotIn("radius", params)

    def test_variable_without_stations_sends_none(self):
        _op, params = curated.fillet_request(dict(self.VALUES, radius_mode="Variable"), "Block", [3])
        self.assertNotIn("stations", params)

    def test_a_malformed_station_says_how_to_write_one(self):
        for text in ("0.25", "0.25:8:1", "a:8"):
            with self.assertRaisesRegex(ValueError, "at:radius"):
                curated.fillet_stations(text)


class TestPullFamilyOptionParams(unittest.TestCase):
    """P2 #20(a) / P3: Conical, Revolve and Sweep expose direction and add/cut."""

    def test_revolve_defaults_send_angle_and_axis_only(self):
        from foamcad.facade import Quantity
        angle = Quantity(90.0, "deg")
        self.assertEqual(commands_direct.revolve_params(
            {"angle": angle, "axis": "Edge3", "direction": "Forward",
             "symmetric": False, "operation": "Add"}),
            {"angle": angle, "axis": "Edge3"})

    def test_revolve_reverse_symmetric_cut(self):
        from foamcad.facade import Quantity
        params = commands_direct.revolve_params(
            {"angle": Quantity(90.0, "deg"), "axis": "X", "direction": "Reverse",
             "symmetric": True, "operation": "Cut"})
        self.assertEqual(params["angle"], Quantity(-90.0, "deg"))
        self.assertTrue(params["symmetric"])
        self.assertTrue(params["cut"])

    def test_conical_cut_is_a_negative_distance(self):
        from foamcad.facade import Quantity
        params = commands_direct.conical_params(
            {"distance": Quantity(5.0, "mm"), "operation": "Cut", "taper": Quantity(2.0, "deg")})
        self.assertEqual(params["distance"], Quantity(-5.0, "mm"))
        self.assertNotIn("operation", params)

    def test_sweep_cut(self):
        self.assertEqual(commands_direct.sweep_params({"frenet": False, "operation": "Cut"}),
                         {"frenet": False, "cut": True})
        self.assertEqual(commands_direct.sweep_params({"frenet": True, "operation": "Add"}),
                         {"frenet": True})

    def test_facade_declares_the_new_keys(self):
        from foamcad.facade.params import DECLARED
        self.assertLessEqual({"axis", "angle", "cut", "symmetric"},
                             set(DECLARED["DIRECT.PULL.REVOLVE"]))
        self.assertIn("cut", DECLARED["DIRECT.PULL.SWEEP"])

    def test_straight_face_edges_are_offered_as_axes(self):
        line = types.SimpleNamespace(Curve=type("Line", (), {})())
        arc = types.SimpleNamespace(Curve=type("Circle", (), {})())
        for edge in (line, arc):
            edge.isSame = lambda other, me=edge: other is me
        shape = types.SimpleNamespace(
            Faces=[types.SimpleNamespace(Edges=[arc, line])], Edges=[arc, line])
        self.assertEqual(commands_direct._straight_face_edges(shape, [1]), ["Edge2"])


class TestPullUpToPicks(unittest.TestCase):
    """TI-A-27: source and target faces may lie on the same body."""

    @staticmethod
    def _entry(name, *subs):
        return types.SimpleNamespace(Object=types.SimpleNamespace(Name=name),
                                     SubElementNames=subs)

    def test_same_body_last_face_is_target(self):
        from Gui.commands_gp7 import up_to_picks
        self.assertEqual(up_to_picks([self._entry("Box", "Face6", "Face3")]),
                         {"base": "Box", "faces": [6], "target": "Box", "target_face": 3})

    def test_two_bodies(self):
        from Gui.commands_gp7 import up_to_picks
        self.assertEqual(up_to_picks([self._entry("A", "Face1", "Face2"), self._entry("B", "Face4")]),
                         {"base": "A", "faces": [1, 2], "target": "B", "target_face": 4})

    def test_one_face_is_not_enough(self):
        from Gui.commands_gp7 import up_to_picks
        self.assertIsNone(up_to_picks([self._entry("Box", "Face6", "Edge1")]))


class TestMoveOptions(unittest.TestCase):
    """TI-A-24: Move Body exposes pivot, copy/count and up-to, and sends them."""

    def _open(self, sub_on_other):
        from foamcad.facade import Quantity
        body = types.SimpleNamespace(Name="Box", Placement=types.SimpleNamespace(
            Base=types.SimpleNamespace(x=0.0, y=0.0, z=0.0)))
        tool = types.SimpleNamespace(Name="Tool", Shape=object(), Placement=object())
        body.Document = types.SimpleNamespace(Objects=[body, tool])
        entries = [types.SimpleNamespace(Object=body, SubElementNames=("Vertex7",)),
                   types.SimpleNamespace(Object=tool, SubElementNames=(sub_on_other,))]
        selection = types.SimpleNamespace(getSelectionEx=lambda: entries)
        command = commands_direct.MoveBody()
        command._selected = lambda: [body, tool]
        pivots = {"Origin": None, "Centre": None, "Selected Vertex7": None}
        with patch.object(commands_direct.FoamGui, "Selection", selection, create=True),              patch.object(commands_direct, "_pivot_points", return_value=pivots),              patch("Gui.options_host.show_options", return_value=None) as options:
            command.Activated()
        args, kwargs = options.call_args
        fields = {f.name: f for f in args[2]}
        values = {name: f.default for name, f in fields.items()}
        values["rotation"] = Quantity(0, "deg")
        return fields, values, args[3], kwargs["preview"]

    def test_fields_and_defaults(self):
        fields, _values, _done, _preview = self._open("Face2")
        self.assertLessEqual({"pivot", "copy", "count", "up_to", "up_to_axis"}, set(fields))
        self.assertEqual(fields["pivot"].default, "Selected Vertex7")
        self.assertIs(fields["copy"].default, False)
        self.assertEqual(fields["count"].default, 1)
        self.assertEqual(fields["up_to"].default, "Tool.Face2")
        for name in ("count", "up_to", "up_to_axis"):
            self.assertEqual(fields[name].group, "Advanced")

    def test_payload_carries_copy_and_up_to(self):
        _fields, values, done, preview = self._open("Vertex3")
        values.update(copy=True, count=3, up_to_axis="X")
        with patch.object(commands_direct, "invoke") as invoke,              patch.object(commands_direct, "preview") as previewer:
            preview(values)
            done(values)
        for mock in (invoke, previewer):
            kwargs = mock.call_args.kwargs
            self.assertEqual(kwargs["base"], "Box")
            self.assertEqual((kwargs["copy"], kwargs["count"]), (True, 3))
            self.assertEqual((kwargs["up_to"], kwargs["up_to_sub"], kwargs["up_to_axis"]),
                             ("Tool", "Vertex3", "X"))

    def test_defaults_send_no_copy_or_up_to(self):
        _fields, values, done, _preview = self._open("Face2")
        values.update(up_to=commands_direct._NO_UP_TO)
        with patch.object(commands_direct, "invoke") as invoke:
            done(values)
        self.assertFalse({"copy", "count", "up_to"} & set(invoke.call_args.kwargs))


class NeutralFaceDefaultTests(unittest.TestCase):
    """BUG-2578: the neutral-face default reads centre and area only where the skew can win; same answer."""

    @staticmethod
    def _shape(rows):
        class V(tuple):
            def dot(self, other):
                return sum(a * b for a, b in zip(self, other))

        faces = []
        for plane, normal, z, area in rows:
            face = types.SimpleNamespace(Surface=types.SimpleNamespace(
                TypeId="Part::GeomPlane" if plane else "Part::GeomCylinder"),
                CenterOfMass=types.SimpleNamespace(z=z), Area=area)
            face.normalAt = (lambda n: lambda u, v: V(n))(normal)
            faces.append(face)
        return types.SimpleNamespace(Faces=faces)

    @staticmethod
    def _reference(shape, faces):  # the pre-BUG-2578 search, every face fully measured
        normals = [shape.Faces[i - 1].normalAt(0, 0) for i in faces]
        best = None
        for index, face in enumerate(shape.Faces, 1):
            if index in faces or face.Surface.TypeId != "Part::GeomPlane":
                continue
            normal = face.normalAt(0, 0)
            key = (round(max((abs(normal.dot(o)) for o in normals), default=0.0), 6), face.CenterOfMass.z, -face.Area)
            if best is None or key < best[0]:
                best = (key, index)
        return best[1] if best else 1

    def test_same_face_as_a_full_search(self):
        import random
        rng = random.Random(7)
        normals = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (0.6, 0.8, 0), (0, 0.6, 0.8)]
        for _ in range(200):
            rows = [(rng.random() < 0.8, rng.choice(normals), rng.choice((0.0, 1.0, 2.0)), rng.choice((1.0, 4.0)))
                    for _ in range(rng.randint(1, 12))]
            shape = self._shape(rows)
            faces = rng.sample(range(1, len(rows) + 1), rng.randint(1, len(rows)))
            self.assertEqual(commands_direct._neutral_face_default(shape, faces), self._reference(shape, faces))

    def test_bottom_is_the_bodys_own_on_a_tilted_body(self):
        """BUG-3843: Draft of K01_box_tilt Face3 took side Face2 (lowest in the world) as the neutral plane,
        24838.5 mm3 against 23580.7 aligned (FoamCADCmd on fixtures/bodies.foamcad); the bottom Face5 now."""
        # drafted Face3 normal x; Face2 (side, normal y) lies lowest in the world, Face5 (bottom) lowest locally
        shape = self._shape([(True, (0, 0, 1), 5.0, 4.0), (True, (0, 1, 0), -14.0, 4.0), (True, (1, 0, 0), 0.0, 4.0),
                             (True, (0, 0, 1), 20.0, 4.0), (True, (0, 0, 1), -6.0, 4.0)])
        local = {5.0: 20.0, -14.0: 10.0, 20.0: 30.0, -6.0: 0.0, 0.0: 15.0}
        shape.Placement = types.SimpleNamespace(inverse=lambda: types.SimpleNamespace(
            multVec=lambda c: types.SimpleNamespace(z=local[c.z])))
        self.assertEqual(commands_direct._neutral_face_default(shape, [3]), 5)
        del shape.Placement
        self.assertEqual(commands_direct._neutral_face_default(shape, [3]), 2)  # what world height gave


if __name__ == "__main__":
    unittest.main()
