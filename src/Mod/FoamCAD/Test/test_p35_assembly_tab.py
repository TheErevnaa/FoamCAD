# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-035: the Assembly ribbon tab layout (section 2), Insert part without an assembly (section 5b), and the icons
of the Assembly tools (section 5a, owner rule 2026-12-12). Runs without FoamCAD."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(MODULE / "Test"))

from Gui import icon_map, ribbon_spec  # noqa: E402
from foamcad.agent.codec import OutputRef  # noqa: E402
from foamcad.facade import EntityRef, params  # noqa: E402
from foamcad.facade import batch  # noqa: E402
from foamcad.sched import scheduler as sched  # noqa: E402

import test_batch  # noqa: E402

#: Section 2: group -> [(button label, action, large, [(entry label, action)])].
LAYOUT = {
    "Components": [
        ("Insert part…", "FoamCAD_AssemblyInsert", True, [
            ("Replace component…", "FoamCAD_AssemblyReplace"),
            ("Paste linked", "FoamCAD_AssemblyPasteLinked"),
            ("Paste independent", "FoamCAD_AssemblyPasteIndependent")]),
        ("New Assembly", "FoamCAD_AssemblyCreate", False, [("Make Component", "FoamCAD_MakeComponent")]),
        ("Duplicate instance", "FoamCAD_AssemblyDuplicate", False, [
            ("Make independent copy…", "FoamCAD_AssemblyIndependentCopy")]),
        ("Component pattern…", "FoamCAD_AssemblyPattern", False, []),
    ],
    "Position": [
        ("Move", "FoamCAD_DirectMoveComponent", False, [
            ("Place Component", "FoamCAD_AssemblyPlace"),
            ("Drag component…", "FoamCAD_AssemblyDrag"),
            ("Move to assembly…", "FoamCAD_AssemblyReparent")]),
        ("Fix / Float", "FoamCAD_AssemblyGround", False, []),
        ("Flexible / Rigid", "FoamCAD_AssemblyFlexible", False, []),
    ],
    "Connect": [
        ("Mate…", "FoamCAD_AssemblyMate", True, []),
        ("Create joint", "FoamCAD_AssemblyJointCreate", False, [
            ("Edit joint", "FoamCAD_AssemblyJointEdit"),
            ("Repair joint references…", "FoamCAD_AssemblyJointRepair"),
            ("Remove joint", "FoamCAD_AssemblyJointRemove"),
            ("Joint diagnostics", "FoamCAD_AssemblyJointQuery"),
            ("Solve", "FoamCAD_AssemblySolve")]),
        ("Mate Reference…", "FoamCAD_MateReference", False, [
            ("Apply Mate References", "FoamCAD_MateReferenceApply"),
            ("List mate references…", "FoamCAD_MateReferenceList")]),
    ],
    "Check": [
        ("Assembly interference…", "FoamCAD_AssemblyInterference", False, []),
        ("Assembly mass…", "FoamCAD_AssemblyMass", False, []),
        ("Bill of Materials…", "FoamCAD_AssemblyBom", False, [
            ("Part properties…", "FoamCAD_PartProperties"),
            ("Export STEP / BOM…", "FoamCAD_AssemblyExport")]),
    ],
    "Present": [
        ("Explode…", "FoamCAD_AssemblyExplode", False, [
            ("Explode steps…", "FoamCAD_AssemblyExplodeSteps"),
            ("Explode lines", "FoamCAD_AssemblyExplodeLines")]),
        ("Apply configuration…", "FoamCAD_AssemblyConfigApply", False, [
            ("Save configuration…", "FoamCAD_AssemblyConfigSave"),
            ("Delete configuration…", "FoamCAD_AssemblyConfigDelete"),
            ("Occurrence configuration…", "FoamCAD_AssemblyOccurrenceConfig")]),
        ("Motion…", "FoamCAD_AssemblyMotion", False, []),
        ("Isolate", "FoamCAD_AssemblyIsolate", False, [
            ("Isolate, others see-through", "FoamCAD_AssemblyIsolateTransparent"),
            ("Exit isolation", "FoamCAD_AssemblyExitIsolation")]),
    ],
    "In context": [
        ("Edit in Context", "FoamCAD_ContextEdit", True, [
            ("Open Part", "FoamCAD_OpenPart"),
            ("Exit context", "FoamCAD_ContextExit")]),
        ("Reference sibling face…", "FoamCAD_ContextReference", False, [
            ("Update references", "FoamCAD_ContextUpdate"),
            ("Context references", "FoamCAD_ContextPanel")]),
    ],
    "Large assemblies": [  # M7 D-B054-9: three buttons, no menu
        ("Large-assembly mode…", "FoamCAD_AssemblyLargeMode", False, []),
        ("Lightweight…", "FoamCAD_AssemblyLightweight", False, []),
        ("Suppress component…", "FoamCAD_AssemblySuppressComponent", False, []),
    ],
}

#: Section 2: off the ribbon, in the model tree's "Assembly actions" menu.
OFF_RIBBON = ("FoamCAD_AssemblyRename", "FoamCAD_AssemblyDeleteOccurrence", "FoamCAD_AssemblyCopy",
              "Assembly_ActivateAssembly")


def _tab():
    return ribbon_spec.TAB_BY_LABEL["Assembly"]


def _tab_entries():
    """Every (button or drop-down entry) of the Assembly tab."""
    return [item for group in _tab().groups for button in group.buttons for item in (button, *button.menu)]


def _tree_actions():
    """`assembly_tree.ASSEMBLY_ACTIONS`, read from the source (the module needs FoamApp to import)."""
    tree = ast.parse((MODULE / "Gui" / "assembly_tree.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") ==
                "ASSEMBLY_ACTIONS")
    return [tuple(e.value for e in row.elts) for row in node.value.elts]


class LayoutTests(unittest.TestCase):
    def test_the_tab_is_laid_out_as_section_2(self):
        tab = _tab()
        got = {group.label: [(b.label, b.action, b.large, [(m.label, m.action) for m in b.menu])
                             for b in group.buttons] for group in tab.groups}
        self.assertEqual(list(got), list(LAYOUT))
        self.assertEqual(got, LAYOUT)

    def test_twenty_two_buttons_twenty_eight_entries_and_four_off_the_ribbon_make_54(self):
        buttons = [b for group in _tab().groups for b in group.buttons]
        entries = [m for b in buttons for m in b.menu]
        self.assertEqual((len(buttons), len(entries)), (22, 28))  # M7 D-B054-9: was 20 + 30
        on_ribbon = [item.action for item in _tab_entries()]
        self.assertEqual(len(set(on_ribbon)), 50, "no command is listed twice")
        everything = set(on_ribbon) | set(OFF_RIBBON)
        self.assertEqual(len(everything), 54)
        self.assertFalse(set(OFF_RIBBON) & set(on_ribbon))

    def test_the_four_off_the_ribbon_are_in_the_tree_menu(self):
        tree = [command for _label, command in _tree_actions()]
        for command in OFF_RIBBON:
            self.assertIn(command, tree)
        self.assertIn(("Activate assembly", "Assembly_ActivateAssembly"), _tree_actions())

    def test_the_registered_three_off_the_ribbon_carry_a_coverage_exemption(self):
        """ribbon_coverage fails a registered FoamCAD command no ribbon control reaches unless it is exempted with a
        reason; the stock Activate is not a FoamCAD command."""
        tree = ast.parse((MODULE / "Test" / "ribbon_coverage_check.py").read_text(encoding="utf-8"))
        exempt = next(ast.literal_eval(n.value) for n in ast.walk(tree)
                      if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "RIBBON_EXEMPT")
        for command in OFF_RIBBON:
            if command.startswith("FoamCAD_"):
                self.assertIn("Assembly actions", exempt.get(command, ""), command)

    def test_no_command_left_the_product(self):
        """Every one of the 54 is still a registered command (no command id is added, removed or renamed)."""
        registered = set()
        for path in (MODULE / "Gui").glob("commands*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Dict):
                    registered |= {k.value for k in node.keys if isinstance(k, ast.Constant)
                                   and isinstance(k.value, str) and k.value.startswith("FoamCAD_")}
        own = {item.action for item in _tab_entries()} | set(OFF_RIBBON)
        self.assertEqual(sorted(c for c in own if c.startswith("FoamCAD_") and c not in registered), [])

    def test_every_split_button_face_is_its_main_action(self):
        """The face of a drop-down button runs the button's own command, which is not one of its entries."""
        for group in _tab().groups:
            for button in group.buttons:
                self.assertNotIn(button.action, [m.action for m in button.menu], button.label)

    def test_mate_comes_before_create_joint(self):
        connect = next(g for g in _tab().groups if g.label == "Connect")
        actions = [b.action for b in connect.buttons]
        self.assertLess(actions.index("FoamCAD_AssemblyMate"), actions.index("FoamCAD_AssemblyJointCreate"))
        mate = connect.buttons[actions.index("FoamCAD_AssemblyMate")]
        self.assertTrue(mate.large)

    def test_hover_lines_say_which_to_use(self):
        from Gui import tool_guidance
        mate = tool_guidance.PURPOSE["FoamCAD_AssemblyMate"]
        joint = tool_guidance.PURPOSE["FoamCAD_AssemblyJointCreate"]
        self.assertIn("Start here", mate)
        for word in ("offsets", "gears", "belts", "rack-pinion", "screws", "Mate"):
            self.assertIn(word, joint)
        self.assertIn("without an assembly", tool_guidance.PURPOSE["FoamCAD_AssemblyInsert"])


class IconTests(unittest.TestCase):
    """Section 5a: different tools never share an icon (owner rule 2026-12-12); one tool keeps one icon."""

    def test_no_assembly_tool_shares_its_icon_with_another_ribbon_tool(self):
        users = {}
        for _tab_, _group, button in ribbon_spec.iter_buttons():
            users.setdefault(icon_map.ICON_MAP[button.icon], set()).add(button.action)
        shared = {item.action: sorted(users[icon_map.ICON_MAP[item.icon]] - {item.action})
                  for item in _tab_entries() if users[icon_map.ICON_MAP[item.icon]] - {item.action}}
        self.assertEqual(shared, {})

    def test_assembly_mass_has_its_own_icon(self):
        mass = next(i for i in _tab_entries() if i.action == "FoamCAD_AssemblyMass")
        self.assertNotEqual(icon_map.ICON_MAP[mass.icon], icon_map.ICON_MAP["mass"])
        self.assertIn("foamcad-icons", icon_map.ICON_MAP[mass.icon])

    def test_each_command_shows_the_icon_of_its_ribbon_button(self):
        """The command's own pixmap (menus, Find Command, toolbars) resolves to the ribbon button's icon."""
        classes, registry = {}, {}
        for path in (MODULE / "Gui").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef):
                    attrs = {s.targets[0].id: s.value.value for s in node.body
                             if isinstance(s, ast.Assign) and len(s.targets) == 1
                             and isinstance(s.targets[0], ast.Name) and isinstance(s.value, ast.Constant)}
                    bases = [b.id for b in node.bases if isinstance(b, ast.Name)]
                    classes.setdefault(node.name, (attrs, bases))
                elif isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values):
                        if (isinstance(key, ast.Constant) and str(key.value).startswith("FoamCAD_")
                                and isinstance(value, ast.Name)):
                            registry.setdefault(key.value, value.id)

        def attribute(name, attr):
            while name in classes:
                attrs, bases = classes[name]
                if attr in attrs:
                    return attrs[attr]
                name = bases[0] if bases else None
            return ""

        def key(name):  # `icon_map.icon_key_for` on the class
            explicit = attribute(name, "icon_key")
            if explicit in icon_map.ICON_MAP:
                return explicit
            if name in icon_map.CLASS_ICON_KEYS:
                return icon_map.CLASS_ICON_KEYS[name]
            operation = attribute(name, "operation_id") or ""
            return icon_map.OPERATION_ICON_KEYS.get(operation, icon_map.FAMILY_ICON_KEYS.get(
                operation.partition(".")[0], "inspectdock"))

        wrong = {item.action: (key(registry[item.action]), item.icon) for item in _tab_entries()
                 if item.action in registry
                 and icon_map.ICON_MAP[key(registry[item.action])] != icon_map.ICON_MAP[item.icon]}
        self.assertEqual(wrong, {})

    def test_every_variant_icon_is_listed_shipped_and_credited(self):
        folder = MODULE / "Resources" / "foamcad-icons"
        files = sorted(p.name for p in folder.glob("*.svg"))
        self.assertGreaterEqual(len(files), 22)
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        notice = (folder / "NOTICE.txt").read_text(encoding="utf-8")
        for name in files + ["NOTICE.txt"]:
            self.assertIn("Resources/foamcad-icons/" + name, cmake)
        for name in files:
            self.assertIn(name, notice)
        mapped = {Path(path).name for path in icon_map.ICON_MAP.values() if "foamcad-icons" in path}
        self.assertEqual(mapped, set(files), "every variant is used and every used variant exists")
        self.assertEqual(icon_map.missing_source_icons(), {})

    def test_the_variants_are_what_the_generator_writes(self):
        """The files are made of stock icons only, by Distribution/make_foamcad_icons.py (no hand edits)."""
        sys.path.insert(0, str(MODULE / "Distribution"))
        import make_foamcad_icons as make  # noqa: PLC0415
        if not (make.ROOT / "src" / "Gui" / "Icons" / "LinkOverlay.svg").is_file():
            self.skipTest("no source checkout with the stock icons")
        self.assertEqual(make.main(["--check"]), 0)
        self.assertEqual(sorted(make.VARIANTS), sorted(p.name for p in make.OUT.glob("*.svg")))


class InsertWithoutAssemblyTests(test_batch._BatchFixture):
    """Section 5b: CAD.BATCH carries CAD.ASSEMBLY.CREATE + CAD.ASSEMBLY.INSERT as one revision (one undo step)."""

    def setUp(self):
        super().setUp()
        self.inserted = []

        def create(ctx):
            ctx.created.append(EntityRef("object", "Assembly"))
            ctx.created.append(EntityRef("object", "Joints"))

        def insert(ctx):
            self.inserted.append(dict(ctx.command.params))
            if ctx.command.params.get("sources") == ["refuse"]:
                raise RuntimeError("no such source")
            ctx.created.append(EntityRef("object", "Box_link"))

        self.facade.register("CAD.ASSEMBLY.CREATE", create)
        self.facade.register("CAD.ASSEMBLY.INSERT", insert)
        for op in ("CAD.ASSEMBLY.CREATE", "CAD.ASSEMBLY.INSERT"):
            params.DECLARED.pop(op, None)

    def steps(self, sources):
        return [{"id": "assembly", "operation": "CAD.ASSEMBLY.CREATE", "params": {}},
                {"id": "insert", "operation": "CAD.ASSEMBLY.INSERT",
                 "params": {"assembly": OutputRef("assembly", 0), "sources": sources, "fix_first": True}}]

    def test_the_two_are_admitted_beside_the_preview_operations(self):
        self.assertEqual(batch.BATCH_ASSEMBLY, {"CAD.ASSEMBLY.CREATE", "CAD.ASSEMBLY.INSERT"})
        self.assertFalse(batch.BATCH_ASSEMBLY & batch.admitted(), "kept out of Insert Feature Here")

    def test_create_and_insert_are_one_revision(self):
        head = self.graph.head
        result = self.run_batch(self.steps([{"document": "D", "object": "Box"}]))
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.inserted[0]["assembly"], "Assembly", "the insert names the assembly just made")
        self.assertEqual(len(self.journal), 1)
        self.assertEqual(self.graph.get(self.graph.head).parent, head)

    def test_a_refused_insert_leaves_no_assembly(self):
        head = self.graph.head
        result = self.run_batch(self.steps(["refuse"]))
        self.assertFalse(result.succeeded)
        self.assertEqual(self.graph.head, head, "rolled back: the assembly is not left behind")


class SchedulerTests(unittest.TestCase):
    """A batch whose insert takes a part from another open document runs in the GUI process, like a lone insert."""

    def scheduler(self):
        sch = object.__new__(sched.Scheduler)
        sch.facade = SimpleNamespace(document=SimpleNamespace(Name="D", getDependentDocuments=lambda: []))
        return sch

    def batch(self, document):
        return SimpleNamespace(command_id="CAD.BATCH", params={"steps": [
            {"id": "assembly", "operation": "CAD.ASSEMBLY.CREATE", "params": {}},
            {"id": "insert", "operation": "CAD.ASSEMBLY.INSERT",
             "params": {"assembly": OutputRef("assembly", 0), "sources": [{"document": document, "object": "Box"}]}}]})

    def test_a_step_with_another_document_pins_the_batch(self):
        with mock.patch.object(sched, "_open_documents", return_value=()):
            self.assertTrue(self.scheduler()._other_document(self.batch("Parts")))
            self.assertFalse(self.scheduler()._other_document(self.batch("D")))


if __name__ == "__main__":
    unittest.main()
