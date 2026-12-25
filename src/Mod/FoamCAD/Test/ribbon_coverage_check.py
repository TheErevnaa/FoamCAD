# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every registered command must be reachable, and every control must be honest.

`gui_coverage_check.py` asks whether every declared GUI capability has a
command. It never asked the opposite question -- whether a user can reach every
command that exists -- and for a long time the answer was no: 146 commands were
registered and the ribbon dispatched 115. The other 31 had a matrix row, a
Facade handler, an icon and a `GetResources` entry, and no control anywhere in
the product. They passed every check in the tree while being invisible.

That is the same defect class the programme keeps finding, wearing yet another
mask. Not a broken feature -- an unchecked claim. A registered command is a
statement that the capability is available; a command no control reaches makes
that statement false, and nothing was looking.

This closes the loop in both directions, and adds the third question neither
check asked: does a control do what its label says? Two buttons in one group
that dispatch the same action under different labels cannot both be truthful,
and 3.10 forbids presenting capability the product does not have. "Wireframe"
and "Shaded" both opened the generic draw-style dropdown; "Small Edges" ran a
handler that only removes faces.

WHY THIS IS A STATIC CHECK
--------------------------
Same reasoning as its sibling: it reads the source with `ast`, so it guards
every headless run rather than only the ones someone remembers to do with a
display, and it answers a question about the *product* rather than about
whichever commands this machine's session happened to register.

Run:  foamcadcmd Test/ribbon_coverage_check.py
"""

from __future__ import annotations

import ast
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
#: A detail line, not a marker: the release runner counts `[FAIL]`, so using it
#: for an explanatory line makes the runner report more failures than the check
#: recorded.
DETAIL = "     ->"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _section(label: str, fn) -> None:
    """An aborting section fails itself, not the sections after it."""
    print("")
    print(label)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


#: Commands that are deliberately not on the ribbon, each with the reason it is
#: reached another way. An entry without a reason is a failure, not an excuse:
#: the point of the exemption list is to make the decision visible, and a blank
#: reason hides exactly what it was meant to expose.
RIBBON_EXEMPT: dict[str, str] = {
    # R6: the FoamCAD Assembly, Isolate and Exit Isolation commands are on the
    # ribbon (Assembly tab, View tab), so they need no exemption.  The native
    # Assembly buttons that used to cover them are hidden.
    "FoamCAD_Fuse": "Superseded by Combine (STALE-TOOLS row 36): the Combine panel carries Refine, Merge gap, Swap and PartDesign merge; still registered for MCP and search.",
    "FoamCAD_Cut": "Superseded by Combine > Subtract (STALE-TOOLS row 36); still registered for MCP and search.",
    "FoamCAD_Common": "Superseded by Combine > Intersect (STALE-TOOLS row 36); still registered for MCP and search.",
    "FoamCAD_MoveToTopLevel": "Shown in the model tree's RMB menu on objects inside a folder (not on the ribbon).",
    "FoamCAD_AssemblyJointSuppress": "PLAN-021 A5-06: in the assembly tree's RMB menu on joints (Gui/assembly_tree.py), like a feature suppress; the same CAD.ASSEMBLY.JOINT.EDIT is on the ribbon as Edit joint.",
    "FoamCAD_DirectShell": "Merged into Dress-Up Shell (FoamCAD_Shell, FT-9): that tool runs DIRECT.SHELL itself when faces are opened; the command stays registered for the Shell tool mode, MCP and search.",
    "FoamCAD_SelectAllInstances": "BUG-2953: replaces Std_TreeSelectAllInstances in the model tree's RMB menu (Gui/commands_display.py), where the stock entry was; a tree action, not on the ribbon.",
    "FoamCAD_ToggleVisibility": "BUG-2950: replaces Std_ToggleVisibility in the model tree's RMB menu and on Space (Gui/commands_display.py); a tree action and a shortcut, not on the ribbon.",
    "FoamCAD_ToggleSelectability": "BUG-2951: replaces Std_ToggleSelectability in the model tree's RMB menu (Gui/commands_display.py), where the stock entry was; a tree action, not on the ribbon.",
    "FoamCAD_SetMaterial": "BUG-3251: replaces Std_SetMaterial in the model tree's RMB menu (Gui/commands_display.py), where the stock entry was; a tree action, not on the ribbon.",
    "FoamCAD_AssemblyCopy": "PLAN-035 A1: occurrence edit, off the Assembly tab; in the model tree's Assembly actions menu (Gui/assembly_tree.py) and on Ctrl+C with occurrences selected (Ctrl+V pastes them linked).",
    "FoamCAD_AssemblyRename": "PLAN-035 A1: occurrence edit, off the Assembly tab; in the model tree's Assembly actions menu (Gui/assembly_tree.py); F2 renames one row in the tree.",
    "FoamCAD_AssemblyDeleteOccurrence": "PLAN-035 A1: occurrence edit, off the Assembly tab; in the model tree's Assembly actions menu (Gui/assembly_tree.py).",
    "FoamCAD_ExtractInternal": "Superseded by Volume Extract (FoamCAD_VolumeExtract, CR-12): same CFD.EXTRACT_INTERNAL operation with opening review; still registered for MCP and macros (BUG-460 row note).",
}


def registered_commands() -> dict[str, str]:
    """Every key of a module-level COMMANDS dict in Gui/commands*.py.

    This mirrors what `Gui.commands.register()` does at runtime -- it merges
    `COMMANDS` with every `commands_<family>` module `discover_family_commands`
    finds -- without needing a running FoamCAD to answer.
    """
    found: dict[str, str] = {}
    for path in sorted((_HERE / "Gui").glob("commands*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in tree.body:
            targets = getattr(node, "targets", None) or (
                [node.target] if isinstance(node, ast.AnnAssign) else []
            )
            if not any(isinstance(t, ast.Name) and t.id == "COMMANDS" for t in targets):
                continue
            if isinstance(node.value, ast.Dict):
                for key in node.value.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        found[key.value] = path.name
    return found


def _spec():
    from Gui.ribbon_spec import RIBBON_SPEC, iter_buttons  # noqa: PLC0415

    return RIBBON_SPEC, iter_buttons


def certify_no_orphaned_commands() -> None:
    """A registered command a user cannot reach is capability that is not there."""
    _, iter_buttons = _spec()
    registered = registered_commands()
    reachable = {button.action for _tab, _group, button in iter_buttons()}

    print(f"{INFO} {len(registered)} commands registered; {len(reachable)} ribbon actions")

    orphans = sorted(set(registered) - reachable - set(RIBBON_EXEMPT))
    for name in orphans:
        print(f"{DETAIL} {name} is registered in {registered[name]} and no control reaches it")
    check(
        not orphans,
        f"every registered command is reachable from the ribbon "
        f"({len(registered) - len(orphans)}/{len(registered)})",
    )

    # An exemption is a decision, and a decision has to be written down.
    unreasoned = sorted(name for name, why in RIBBON_EXEMPT.items() if not str(why).strip())
    for name in unreasoned:
        print(f"{DETAIL} {name} is exempt from the ribbon with no reason recorded")
    check(not unreasoned, f"every ribbon exemption records a reason ({len(unreasoned)} do not)")

    stale = sorted(name for name in RIBBON_EXEMPT if name not in registered)
    for name in stale:
        print(f"{DETAIL} {name} is exempt but is not a registered command")
    check(not stale, f"no exemption names a command that no longer exists ({len(stale)})")


def certify_no_phantom_actions() -> None:
    """Every ribbon action resolves to something that exists.

    Four legal shapes: a registered FoamCAD command, a `ui:` key the ribbon's
    own dispatcher handles, a `wb:` workbench, or a stock command name present
    in the FoamCAD sources. Anything else is a button that will warn at click
    time -- and the user finds out by clicking it.
    """
    _, iter_buttons = _spec()
    registered = set(registered_commands())

    # The three shapes `_custom` dispatches on: `key == "x"`, `key in (...)`,
    # and `key.startswith("x-")`.  Prefixes are kept separate from exact keys so
    # a `startswith` branch cannot be mistaken for whole-key coverage.
    ribbon_source = (_HERE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
    handled_ui = set(re.findall(r'key\s*==\s*"([a-z0-9-]+)"', ribbon_source))
    for block in re.findall(r"key in \(([^)]*)\)", ribbon_source, re.S):
        handled_ui |= set(re.findall(r'"([a-z0-9-]+)"', block))
    ui_prefixes = set(re.findall(r'key\.startswith\(\s*"([a-z0-9-]+)"', ribbon_source))

    stock = _stock_command_names()
    print(f"{INFO} {len(stock)} stock command names found in the FoamCAD sources")

    unknown: list[str] = []
    for _tab, _group, button in iter_buttons():
        action = button.action
        if action.startswith("wb:"):
            continue
        if action.startswith("ui:"):
            key = action.partition(":")[2]
            if key not in handled_ui and not any(
                key.startswith(prefix) for prefix in ui_prefixes
            ):
                unknown.append(f"{action} (no branch in ribbon._custom)")
            continue
        if action.startswith("FoamCAD_"):
            if action not in registered:
                unknown.append(f"{action} (not registered)")
            continue
        if action not in stock:
            unknown.append(f"{action} (no such stock command)")
    for item in sorted(set(unknown)):
        print(f"{DETAIL} {item}")
    check(not unknown, f"every ribbon action resolves ({len(set(unknown))} do not)")


def _stock_command_names() -> set[str]:
    """Command names FoamCAD's own sources define, read from the checkout."""
    root = _HERE
    for parent in _HERE.parents:
        # `src/Gui` alone is not enough to identify the checkout. The build tree
        # has one too -- `build/release/src/Gui`, holding only generated `*Py.cpp`
        # binding stubs -- and it sits *below* the checkout in this walk, so a
        # bare `is_dir()` test stops there and reads sixteen files that define no
        # command names at all. That produced an empty name set and reported all
        # 122 stock commands, `Std_ViewTop` included, as nonexistent.
        # `src/Gui/Command.cpp` is the file FoamCAD's own `Std_` commands are
        # defined in; it exists only in a real checkout, and `src/Mod` confirms
        # the module sources this function then globs are present too.
        if (parent / "src" / "Gui" / "Command.cpp").is_file() and (parent / "src" / "Mod").is_dir():
            root = parent
            break
    else:  # pragma: no cover - installed layout has no C++ sources
        return set()

    # Deliberately a broad string match, and deliberately NOT the authority on
    # whether a control works.
    #
    # Being precise here is not possible from source alone. FoamCAD registers
    # controls four different ways -- `: Command("Std_About")`,
    # `: GroupCommand("Std_TreeViewActions")`, `Gui.addCommand("Assembly_...")`,
    # and bare QAction object names such as `Std_DrawStyleShaded`, which the
    # ribbon resolves through its findChildren fallback and which are perfectly
    # clickable. A regex tuned to constructors called all seven draw styles
    # nonexistent; one tuned wider accepts a Pixmap name as proof of a command.
    #
    # So this stays broad, and catches what it can: a typo, or a name nothing in
    # the tree has ever heard of. Proving a control actually resolves in a built
    # application is `Test/live_wiring_probe.py`'s job -- it loads every retained
    # workbench and asks the running FoamCAD, which is the only place that
    # question has a truthful answer.
    pattern = re.compile(r'"([A-Z][A-Za-z0-9]*_[A-Za-z0-9_]+)"')
    names: set[str] = set()

    # Every module's Gui sources, not a hand-kept list.  `Std_SetAppearance` is
    # defined in Mod/Material, not src/Gui, and a curated folder list reported
    # it as nonexistent -- a false positive that argued for deleting a button
    # that works. Breadth is cheaper than being wrong.
    sources = list((root / "src" / "Gui").glob("*.cpp"))
    for module in sorted((root / "src" / "Mod").iterdir()):
        gui = module / "Gui"
        if gui.is_dir():
            sources.extend(gui.glob("*.cpp"))
    for folder in ("Draft", "Assembly", "BIM", "Start"):
        base = root / "src" / "Mod" / folder
        if base.is_dir():
            sources.extend(base.rglob("*.py"))

    for path in sources:
        names.update(pattern.findall(path.read_text(encoding="utf-8", errors="replace")))
    return names


def certify_labels_are_distinguishable() -> None:
    """Two labels in one group may not mean the same click.

    Cross-*group* reuse is deliberate and stays -- Imprint belongs to both
    Design and Prepare, Publish to both File and Publish. Within one group it
    is a promise the product cannot keep: whichever label is more specific is
    describing behaviour the shared action does not have.
    """
    RIBBON_SPEC, _ = _spec()
    collisions: list[str] = []
    for tab in RIBBON_SPEC:
        for group in tab.groups:
            seen: dict[str, list[str]] = defaultdict(list)
            for button in group.buttons:
                seen[button.action].append(button.label)
            for action, labels in seen.items():
                if len(labels) > 1:
                    collisions.append(f"{tab.label} > {group.label}: {action} -> {labels}")
    for item in collisions:
        print(f"{DETAIL} {item}")
    check(not collisions, f"no two labels in a group share an action ({len(collisions)})")


def certify_every_icon_key_is_mapped() -> None:
    """Asserted against the spec, where `gui_coverage_check` asserts the map.

    A key in the spec that the map does not have raises at construction time
    and takes the whole ribbon with it, so it is worth catching headlessly.
    """
    from Gui.icon_map import ICON_MAP, missing_source_icons  # noqa: PLC0415

    _, iter_buttons = _spec()
    used = {button.icon for _tab, _group, button in iter_buttons()}
    unmapped = sorted(used - set(ICON_MAP))
    for key in unmapped:
        print(f"{DETAIL} icon key {key!r} is used by the ribbon and is not in ICON_MAP")
    check(not unmapped, f"every ribbon icon key is mapped ({len(used)} keys in use)")

    missing = missing_source_icons()
    for key, path in sorted(missing.items()):
        print(f"{DETAIL} icon key {key!r} does not resolve: {path}")
    check(not missing, f"every mapped stock SVG exists ({len(ICON_MAP)} keys)")

    # Reuse-only: nothing in the map may point outside FoamCAD's own resources.
    foreign = sorted(
        f"{key} -> {path}" for key, path in ICON_MAP.items()
        if not path.startswith(("src/Gui/Icons", "src/Mod/"))
    )
    for item in foreign:
        print(f"{DETAIL} {item}")
    check(not foreign, f"no icon comes from outside the FoamCAD tree ({len(foreign)})")


def _dict_keys_named(path: Path, names: set[str]) -> set[str]:
    """String keys of the module-level dicts in *path* whose name is in *names*."""
    found: set[str] = set()
    if not path.is_file():
        return found
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    # Keys may name a module constant (`OP`) or an entry of a constant dict
    # (`OPS["extend"]`), as the SM surface/curve families do.
    constants: dict[str, str] = {}
    tables: dict[str, dict[str, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                constants[name] = value.value
            elif isinstance(value, ast.Dict):
                tables[name] = {k.value: v.value for k, v in zip(value.keys, value.values)
                                if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                                and isinstance(v.value, str)}

    def resolve(key) -> str | None:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return key.value
        if isinstance(key, ast.Name):
            return constants.get(key.id)
        if (isinstance(key, ast.Subscript) and isinstance(key.value, ast.Name)
                and isinstance(key.slice, ast.Constant)):
            return tables.get(key.value.id, {}).get(key.slice.value)
        return None

    for node in ast.walk(tree):
        targets = getattr(node, "targets", None) or (
            [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        if not {t.id for t in targets if isinstance(t, ast.Name)} & names:
            continue
        if isinstance(node.value, ast.Dict):
            for key in node.value.keys:
                value = resolve(key)
                if value is not None:
                    found.add(value)
    return found


def _merged_module_handlers(path: Path) -> set[str]:
    """Keys of a sibling module's dict that *path* merges at module level.

    Counted only when both the import and the merge are present: a module-level
    dict entry ``**NAME`` with ``from .mod import NAME``, or
    ``HANDLERS.update(alias.NAME)`` with ``from . import mod as alias``
    (SKETCH.IMPORT.DXF, PREP.AUTO / PREP.PROTECT).
    """
    found: set[str] = set()
    if not path.is_file():
        return found
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    names: dict[str, tuple[str, str]] = {}    # NAME -> (module, attribute)
    modules: dict[str, str] = {}              # alias -> module
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            for alias in node.names:
                if node.module:
                    names[alias.asname or alias.name] = (node.module, alias.name)
                else:
                    modules[alias.asname or alias.name] = alias.name
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            for key, value in zip(node.value.keys, node.value.values):
                if key is None and isinstance(value, ast.Name) and value.id in names:
                    module, attribute = names[value.id]
                    found |= _dict_keys_named(path.parent / f"{module}.py", {attribute})
        call = node.value if isinstance(node, ast.Expr) else None
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "update" and len(call.args) == 1
                and isinstance(call.args[0], ast.Attribute)
                and isinstance(call.args[0].value, ast.Name)
                and call.args[0].value.id in modules):
            found |= _dict_keys_named(path.parent / f"{modules[call.args[0].value.id]}.py",
                                      {call.args[0].attr})
    return found


def _live_operations() -> set[str]:
    """Operations a Facade actually has bound after `register_families`.

    Empty when FoamCAD is not importable (plain CPython); the check is run by
    FoamCADCmd, where this is the registry the product executes against, so an
    op that is registered by a helper function rather than a literal dict is
    counted exactly when it is really bound.
    """
    try:
        import FoamApp  # noqa: F401, PLC0415
        from foamcad.agent.discovery import register_families  # noqa: PLC0415
        from foamcad.capability import CapabilityRegistry  # noqa: PLC0415
        from foamcad.facade import Facade  # noqa: PLC0415
        from foamcad.revision import OperationJournal, RevisionGraph  # noqa: F401, PLC0415
        from foamcad.semantic import RegionTable  # noqa: PLC0415
    except ImportError:
        return set()
    # A registration error must surface (it means a handler has no matrix row), not read as "no handlers".
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    register_families(facade)
    return set(getattr(facade, "_handlers", {}))


def backend_operations() -> set[str]:
    """Every operation the product can actually execute.

    BOTH facades. Mutations resolve through the per-family `HANDLERS` dicts
    that `Facade.execute` dispatches on; reads resolve through the `QuerySpec`
    entries the QueryFacade answers `ask()` from. Counting only the first
    reports all eleven QUERY.* buttons as backend-less, which is a false
    positive that argues for deleting working controls -- so both are read.
    """
    ops: set[str] = set()
    families = _HERE / "foamcad"
    for module in sorted(families.iterdir()) if families.is_dir() else []:
        ops |= _dict_keys_named(
            module / "handlers.py",
            {"HANDLERS", "RESEARCH_HANDLERS", "FEATURE_HANDLERS"},
        )
        ops |= _dict_keys_named(module / "features.py", {"FEATURE_HANDLERS"})
        for name in ("handlers.py", "features.py"):
            ops |= _merged_module_handlers(module / name)

    # CAD assembles this registry in operation_handlers() from a dedicated
    # module.  Only count those keys when the actual facade merge is present;
    # a stray HANDLERS dict would otherwise certify an unreachable backend.
    cad_handlers = families / 'cad' / 'handlers.py'
    if cad_handlers.is_file():
        tree = ast.parse(cad_handlers.read_text(encoding='utf-8'))
        for source, alias_name in (('assembly_operations', 'ASSEMBLY_HANDLERS'),
                                   ('assembly_configs', 'CONFIG_HANDLERS')):
            imported = any(isinstance(node, ast.ImportFrom)
                           and node.module == source
                           and any(alias.name == 'HANDLERS' and alias.asname == alias_name
                                   for alias in node.names)
                           for node in ast.walk(tree))
            merged = any(isinstance(node, ast.Dict)
                         and any(key is None and isinstance(value, ast.Name)
                                 and value.id == alias_name
                                 for key, value in zip(node.keys, node.values))
                         for node in ast.walk(tree))
            if imported and merged:
                ops |= _dict_keys_named(families / 'cad' / f'{source}.py', {'HANDLERS'})

        # The SM curve/surface families are imported inside _all_handlers()
        # and merged there (`**CURVE_HANDLERS`); count each only when both.
        for function in ast.walk(tree):
            if not (isinstance(function, ast.FunctionDef) and function.name == '_all_handlers'):
                continue
            merged = {value.id for node in ast.walk(function) if isinstance(node, ast.Dict)
                      for key, value in zip(node.keys, node.values)
                      if key is None and isinstance(value, ast.Name)}
            for node in ast.walk(function):
                if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                    for alias in node.names:
                        if (alias.asname or alias.name) in merged:
                            ops |= _dict_keys_named(families / 'cad' / f'{node.module}.py', {alias.name})

    # Handlers bound by a family's register_all() through helper registration
    # functions (history, assembly tools, drawing, naming identity, param
    # configs) are not visible as a module-level dict; ask the real facade.
    ops |= _live_operations()

    query = families / "query" / "handlers.py"
    if query.is_file():
        tree = ast.parse(query.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if (getattr(node.func, "id", None) or getattr(node.func, "attr", None)) != "QuerySpec":
                continue
            for value in list(node.args) + [keyword.value for keyword in node.keywords]:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    if _OPERATION_ID.fullmatch(value.value):
                        ops.add(value.value)
    return ops


_OPERATION_ID = re.compile(r"[A-Z][A-Z0-9]*(?:\.[A-Z0-9_]+)+")


def _command_operations() -> dict[str, str]:
    """Ribbon action -> the operation its command class binds."""
    classes: dict[str, ast.ClassDef] = {}
    action_to_class: dict[str, str] = {}
    for path in sorted((_HERE / "Gui").glob("commands*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                classes[node.name] = node
        for node in tree.body:
            targets = getattr(node, "targets", None) or (
                [node.target] if isinstance(node, ast.AnnAssign) else []
            )
            if not any(isinstance(t, ast.Name) and t.id == "COMMANDS" for t in targets):
                continue
            if isinstance(node.value, ast.Dict):
                for key, value in zip(node.value.keys, node.value.values):
                    if isinstance(key, ast.Constant) and isinstance(value, ast.Name):
                        action_to_class[key.value] = value.id

    def resolve(name: str, depth: int = 0) -> str:
        if depth > 8 or name not in classes:
            return ""
        node = classes[name]
        for statement in node.body:
            if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant):
                for target in statement.targets:
                    if isinstance(target, ast.Name) and target.id == "operation_id":
                        return str(statement.value.value)
            # `@property def operation_id(self): return "CAD.LOFT"` (Surface from Curves binds its default op so).
            if (isinstance(statement, ast.FunctionDef) and statement.name == "operation_id"
                    and any(getattr(d, "id", "") == "property" for d in statement.decorator_list)):
                for inner in statement.body:
                    if isinstance(inner, ast.Return) and isinstance(inner.value, ast.Constant):
                        return str(inner.value.value)
        for base in node.bases:
            inherited = resolve(getattr(base, "id", None) or getattr(base, "attr", "") or "", depth + 1)
            if inherited:
                return inherited
        return ""

    return {action: resolve(cls) for action, cls in action_to_class.items()}


def _local_assembly_ui_routes() -> dict[str, bool]:
    """Check local UI actions by their actual state changes, not a fake facade ID."""
    path = _HERE / 'Gui' / 'commands_assembly.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    required = {
        # PLAN-035 A1: FoamCAD_AssemblyCopy left the ribbon (tree "Assembly actions" menu), so it is not listed here.
        'FoamCAD_AssemblyIsolate': ('AssemblyIsolate', {'_ISOLATION', 'Visibility'}),
        'FoamCAD_AssemblyExitIsolation': ('AssemblyExitIsolation', {'_ISOLATION', 'put_back'}),  # temp_display (F-20-3)
    }
    result = {}
    for action, (class_name, names) in required.items():
        cls = classes.get(class_name)
        activated = next((node for node in getattr(cls, 'body', ())
                          if isinstance(node, ast.FunctionDef) and node.name == 'Activated'), None)
        seen = ({node.id for node in ast.walk(activated) if isinstance(node, ast.Name)}
                | {node.attr for node in ast.walk(activated) if isinstance(node, ast.Attribute)}) if activated else set()
        result[action] = activated is not None and names <= seen
    return result


def certify_every_button_has_a_backend() -> None:
    """A button whose operation nothing implements is a button that lies.

    This is the end of the chain the other sections walk: control -> registered
    command -> operation id -> a handler that executes it -> a matrix row that
    certifies it. A break anywhere in that chain is capability presented to a
    user that the product cannot deliver (3.10).
    """
    _, iter_buttons = _spec()
    backend = backend_operations()
    operations = _command_operations()
    rows = {
        row["operation_id"]: row
        for row in csv.DictReader(
            (_HERE / "Resources" / "capability-assurance-matrix.csv").open(encoding="utf-8")
        )
    }
    print(f"{INFO} {len(backend)} operations are implemented across both facades")

    no_operation, no_backend, no_row = [], [], []
    # This action opens the local agent connection for the current document.
    # It does not execute a facade operation and has no capability-matrix row.
    # Validate Sketch only reads the solver's verdict (TI-C-012).
    # UI-only help commands (D-03/D-04/D-07) open dialogs, not facade operations.
    # Export dispatches to the DOC.EXPORT.* operation the file dialog picks.
    # Hold Rebuild freezes and releases the document's recompute; it edits no model.
    session_entrypoints = {"FoamCAD_StartAgentSession", "FoamCAD_SketchValidate",
                           "FoamCAD_QuickStart", "FoamCAD_CommandSearch",
                           "FoamCAD_KeyboardShortcuts", "FoamCAD_Export",
                           "FoamCAD_HoldRebuild",
                           # Revert invokes DOC.REVERT itself (BUG-274), disabled without a file (BUG-355).
                           "FoamCAD_Revert",
                           # GUI-only helpers with no facade op; ribbon_routes.csv records each as excluded
                           # (D8): Support Bundle writes a local diagnostics zip, the Edit-group selection
                           # helpers only change the selection, Record/Play Operations replay facade calls
                           # an agent already issues itself.
                           "FoamCAD_SupportBundle", "FoamCAD_SelectEdgeLoop", "FoamCAD_SelectEdgeRing",
                           "FoamCAD_SelectBySize", "FoamCAD_SelectByColour",
                           "FoamCAD_MacroRecord", "FoamCAD_MacroPlay",
                           # Subclass of AssemblyIsolate (a verified local visibility route below) that
                           # only sets transparent_others; route equivalent_op CAD.VISIBILITY.SET.
                           "FoamCAD_AssemblyIsolateTransparent",
                           # Wrappers over stock Copy / Select All / Dependency Graph / selection
                           # bounding box that add feedback or state; no model edit (R6 6, 13, 14).
                           "FoamCAD_Copy", "FoamCAD_SelectAll", "FoamCAD_DependencyGraph",
                           "FoamCAD_BoundingBox",
                           # Std_Paste after the commands still running (PERF r7, BUG-2597); no facade op.
                           "FoamCAD_Paste",
                           # Zebra and Curvature Map toggle a read-only analysis
                           # display (SM-31/32); MCP reaches it via view_capture.
                           "FoamCAD_Zebra", "FoamCAD_CurvatureMap",
                           # Native Sketcher rectangle tool started in its 3-point methods: no facade op
                           # to certify (sketch edits are made by the native tool itself).
                           "FoamCAD_SketchRectangle3", "FoamCAD_SketchRectangle3Center",
                           # PLAN-021 A3-14: the native Sketcher Move/Rotate tool started with Copies raised
                           # (ribbon_routes.csv: equivalent_op CAD.SKETCH.PATTERN.LINEAR / .CIRCULAR); A3-11:
                           # the sketch view's Autoconstraints switch, view state only (csv: excluded).
                           "FoamCAD_SketchLinearPattern", "FoamCAD_SketchCircularPattern",
                           "FoamCAD_SketchAutoConstraints",
                           # PLAN-024 4-I: the Sketcher SnapToGrid preference (a setting, no model edit, no undo
                           # step); 1-I (BUG-2778): turns the camera to the picked face, as MCP view_set align_to.
                           "FoamCAD_SketchSnapToGrid", "FoamCAD_AlignToSelection",
                           # A6-23: FoamCAD_Export (above) with the Options dock first; same DOC.EXPORT.* route.
                           "FoamCAD_ExportWithOptions",
                           # View/launcher commands (mcp_coverage view_tool routes): named cameras live
                           # in document metadata, Capture/Turntable write image files, Check for
                           # Updates is an opt-in network lookup; none edits the model.
                           "FoamCAD_NamedViews", "FoamCAD_SaveNamedView", "FoamCAD_CaptureImage",
                           "FoamCAD_Turntable", "FoamCAD_CheckForUpdates",
                           # BUG-2778/3139: turns the camera to the picked face (MCP view_set align_to); view only.
                           "FoamCAD_AlignToSelection",
                           # In-context edit session (B8): opens/closes an edit session on a component;
                           # the edits inside it go through their own facade ops (CAD.CONTEXT.*).
                           "FoamCAD_ContextEdit", "FoamCAD_ContextExit",
                           # PLAN-027 D17: opens or brings forward a component's file; edits no model.
                           "FoamCAD_OpenPart",
                           # PLAN-016 F2/F4 face focus: display-only session state, no facade op, no
                           # undo step, never saved (ribbon_routes.csv records each as excluded).
                           "FoamCAD_FocusFaces", "FoamCAD_FocusOtherFaces", "FoamCAD_FocusFacesWireframe",
                           "FoamCAD_FocusFacesTransparent",
                           "FoamCAD_ExitFocus",
                           # PLAN-028 PC (SM01-SM04): SpaceMouse switches, Spaceball Motion user parameters with
                           # no model effect and no undo step (MCP scene_spacemouse); PLAN-028 SR-3: the live
                           # turntable turns the camera only (MCP scene_gui turntable_start / turntable_stop).
                           # ribbon_routes.csv records each mcp_tool route.
                           "FoamCAD_SpaceMouseLockRotation", "FoamCAD_SpaceMouseLockTranslation",
                           "FoamCAD_SpaceMouseLockHorizon", "FoamCAD_SpaceMouseOrbitSelection",
                           "FoamCAD_TurntableLive",
                           # PLAN-032: File-tab entries that open a file, a folder or a page; they edit no model
                           # (MCP: document_list, document_open; ribbon_routes.csv records each route).
                           "FoamCAD_RecentFiles", "FoamCAD_ProjectFiles", "FoamCAD_DocumentRecovery",
                           "FoamCAD_WhatsNew", "FoamCAD_Samples"}
    local_ui = _local_assembly_ui_routes()
    local_seen = set()
    audited = 0
    for _tab, _group, button in iter_buttons():
        if not button.action.startswith("FoamCAD_"):
            continue
        operation = operations.get(button.action, "")
        if not operation:
            if button.action in local_ui:
                local_seen.add(button.action)
                continue
            if button.action in session_entrypoints:
                continue
            no_operation.append(f"{button.label} -> {button.action}")
            continue
        audited += 1
        if operation not in backend:
            no_backend.append(f"{button.label} -> {button.action} -> {operation}")
        if operation not in rows:
            no_row.append(f"{button.label} -> {operation}")

    for item in no_operation:
        print(f"{DETAIL} {item} binds no operation_id")
    check(not no_operation, f"every FoamCAD control has a certified route ({len(no_operation)} do not)")
    check(local_seen == set(local_ui) and all(local_ui.values()),
          f"local assembly clipboard, visibility and file-export routes are implemented "
          f"({sum(local_ui.values())}/{len(local_ui)} verified)")

    for item in no_backend:
        print(f"{DETAIL} {item} has no handler in either facade")
    check(not no_backend, f"every control's operation is implemented ({audited} audited)")

    for item in no_row:
        print(f"{DETAIL} {item} is not a capability-matrix row")
    check(not no_row, f"every control's operation is a matrix row ({len(no_row)} are not)")

    # A control shipped as `proposed` is a disabled button promising future
    # capability. None may remain: the product either has the capability or
    # does not show the control.
    proposed = [button.label for _t, _g, button in iter_buttons() if button.status == "proposed"]
    check(not proposed, f"no control ships as proposed ({proposed})")


#: FoamCAD's own default toolbars (`StdWorkbench::setupToolBars`), and what the
#: ribbon does about each entry. Everything is either present or carries a
#: reason -- a curated product has to be able to say what it left out and why,
#: and "we forgot" is not a reason anyone can review.
STD_DEFAULT_TOOLBARS: dict[str, str] = {
    "Std_New": "FoamCAD_DocCreate is the governed entry; a raw new document is not under DOC.CREATE",
    "Std_Workbench": "the ribbon is the workbench selector; Advanced lists the retained ones explicitly",
    "Std_ViewGroup": "a dropdown over the seven individual views, all of which the Display tab exposes",
    "Std_DrawStyle": "replaced by the six specific Std_DrawStyle* commands so each button means one style",
    "Std_Part": "a FoamCAD container that competes with FoamCAD's document model (DOC.*, Domains)",
    "Std_Group": "same: grouping the publish gate does not understand",
    "Std_LinkActions": "same: links duplicate geometry outside the revision model",
    "Std_VarSet": "same: parameters are PARAM.* and bound through the Parameters tab",
    # Reached by the Part workbench's own toolbars rather than a Std one, and
    # found the same way: by asking a live session what those rows carry that
    # the ribbon does not.
    "Std_TreeViewActions": "Tree Options showed nothing in the ribbon audit; the tree's own context menu carries it (r5)",
    "Std_Cut": "FoamCAD_CutToClipboard (copy + CAD.DELETE) replaces it; Std_Cut is never active in the 3D view (BUG-352)",
    "Std_Copy": "FoamCAD_Copy runs it and reports how many objects were copied (R6 row 6)",
    "Std_Paste": "FoamCAD_Paste runs it after the commands still running, so undo keeps the user's order (BUG-2597)",
    "Std_AlignToSelection": "FoamCAD Align to Selection (Display > Orient, viewport Look at) replaces it with the "
                            "camera MCP view_set align_to sets (BUG-2778)",
    "Std_Measure": "FoamCAD Measure (CAD.MEASURE) replaces it; the native one leaves raw Area/Distance objects (r5)",
    "Part_Datums": "a dropdown over datum creation; Design > Create > Datum is the governed entry (CAD.DATUM.CREATE)",
    "Std_AlignToSelection": "FoamCAD_AlignToSelection (Display > Orient) replaces it with the camera MCP view_set align_to sets (BUG-2778)",
    "Part_SelectFilter": "picking filters are the status bar's own control (Smart/Box/Lasso/Paint), not a second toolbar dropdown",
}


def certify_stock_defaults_are_accounted_for() -> None:
    """Nothing FoamCAD offers by default is missing without a reason."""
    _, iter_buttons = _spec()
    on_ribbon = {button.action for _tab, _group, button in iter_buttons()}

    defaults = [
        "Std_New", "Std_Open", "Std_Save",
        "Std_Undo", "Std_Redo", "Std_Refresh",
        "Std_Cut", "Std_Copy", "Std_Paste",
        "Std_Workbench",
        "Std_DlgMacroRecord", "Std_DlgMacroExecute", "Std_DlgMacroExecuteDirect",
        "Std_ViewFitAll", "Std_ViewFitSelection", "Std_ViewGroup", "Std_AlignToSelection",
        "Std_DrawStyle", "Std_TreeViewActions", "Std_Measure",
        "Std_ViewIsometric", "Std_ViewFront", "Std_ViewTop", "Std_ViewRight",
        "Std_ViewRear", "Std_ViewBottom", "Std_ViewLeft",
        "Std_Part", "Std_Group", "Std_LinkActions", "Std_VarSet",
        "Std_WhatsThis",
    ]
    unexplained = [
        name for name in defaults
        if name not in on_ribbon and name not in STD_DEFAULT_TOOLBARS
    ]
    for name in unexplained:
        print(f"{DETAIL} {name} is in a FoamCAD default toolbar, is not on the ribbon, and has no reason")
    covered = sum(1 for name in defaults if name in on_ribbon)
    check(
        not unexplained,
        f"every FoamCAD default-toolbar command is present or explained "
        f"({covered} present, {len(STD_DEFAULT_TOOLBARS)} explained)",
    )

    # An exclusion that is quietly also on the ribbon means the reason is stale.
    contradicted = sorted(name for name in STD_DEFAULT_TOOLBARS if name in on_ribbon)
    for name in contradicted:
        print(f"{DETAIL} {name} is excluded with a reason but is on the ribbon anyway")
    check(not contradicted, f"no exclusion contradicts the ribbon ({len(contradicted)})")


def certify_the_mockup_is_current() -> None:
    """The review drawing must describe the product it claims to describe.

    R3 changed the ribbon and left `Plan/artifacts/gui-mockup/` showing the old
    one, so the design document went on being cited as though it agreed with the
    application. It is generated from this spec now, and this asserts the
    committed page was regenerated after the last spec change -- a stale drawing
    fails here instead of misleading a reviewer.

    Skipped, not failed, when the artifact tree is absent: the module ships
    without `Plan/`, and a packaging layout is not a defect in the ribbon.
    """
    root = None
    for parent in _HERE.parents:
        if (parent / "Plan" / "artifacts" / "gui-mockup").is_dir():
            root = parent / "Plan" / "artifacts" / "gui-mockup"
            break
    if root is None:
        print(f"{INFO} no Plan/artifacts/gui-mockup in this layout; nothing to compare")
        return

    page = root / "foamcad-gui-spaceclaim.html"
    if not page.is_file():
        check(False, "the generated mockup exists")
        return

    RIBBON_SPEC, _ = _spec()
    groups = sum(len(tab.groups) for tab in RIBBON_SPEC)
    buttons = sum(len(group.buttons) for tab in RIBBON_SPEC for group in tab.groups)
    text = page.read_text(encoding="utf-8", errors="replace")

    # Counts the generator writes into the summary chips, and one structural
    # count read from the markup itself so a chip cannot pass on its own.
    drawn_tabs = text.count('class="rtabbtn')
    drawn_groups = text.count('class="rcap"')
    drawn_buttons = text.count('class="tbtn"') + text.count('class="sbtn"')

    for label, drawn, expected in (
        ("tabs", drawn_tabs, len(RIBBON_SPEC)),
        ("groups", drawn_groups, groups),
        ("buttons", drawn_buttons, buttons),
    ):
        if drawn != expected:
            print(f"{DETAIL} the mockup draws {drawn} {label}; the spec has {expected}")
    check(
        (drawn_tabs, drawn_groups, drawn_buttons) == (len(RIBBON_SPEC), groups, buttons),
        f"the committed mockup matches the spec ({drawn_tabs} tabs, {drawn_groups} groups, "
        f"{drawn_buttons} buttons) -- if not, run Plan/artifacts/gui-mockup/build_mockup.py",
    )


def certify_the_check_can_see_its_inputs() -> None:
    """Refuse to pass vacuously.

    Every assertion above is of the form "nothing is wrong", and each one is
    trivially satisfied by finding nothing at all. A moved Gui package or a
    renamed spec would turn this file into a check that reports success while
    inspecting an empty set -- the exact false assurance it exists to prevent.
    """
    registered = registered_commands()
    check(len(registered) > 100, f"the command families loaded ({len(registered)} commands)")

    RIBBON_SPEC, iter_buttons = _spec()
    check(len(RIBBON_SPEC) >= 10, f"the ribbon spec loaded ({len(RIBBON_SPEC)} tabs)")

    controls = sum(1 for _ in iter_buttons())
    check(controls > 150, f"controls were actually walked ({controls} incl. menu entries)")

    menu_entries = sum(
        len(button.menu)
        for tab in RIBBON_SPEC for group in tab.groups for button in group.buttons
    )
    check(
        menu_entries > 0 and controls > sum(
            len(group.buttons) for tab in RIBBON_SPEC for group in tab.groups
        ),
        f"split-button menus are walked, not skipped ({menu_entries} variants)",
    )

    check(len(_stock_command_names()) > 100, "the FoamCAD sources were readable for stock names")

    backend = backend_operations()
    check(len(backend) > 100, f"both facades' registries loaded ({len(backend)} operations)")
    check(
        any(op.startswith("QUERY.") for op in backend),
        "the read facade was read too, not only the mutation handlers",
    )


def main() -> int:
    print("=" * 72)
    print("FoamCAD ribbon coverage check")
    print("=" * 72)

    _section("[0] The check can see its own inputs", certify_the_check_can_see_its_inputs)

    _section("[1] Every registered command is reachable", certify_no_orphaned_commands)
    _section("[2] Every ribbon action resolves", certify_no_phantom_actions)
    _section("[3] No two labels in a group share an action", certify_labels_are_distinguishable)
    _section("[4] Every ribbon icon key is stock and resolves", certify_every_icon_key_is_mapped)
    _section("[5] Every control reaches an implemented operation", certify_every_button_has_a_backend)
    _section("[6] FoamCAD's defaults are present or explained", certify_stock_defaults_are_accounted_for)
    _section("[7] The review mockup matches the specification", certify_the_mockup_is_current)

    print("\n" + "=" * 72)
    if _failures:
        print(f"RIBBON COVERAGE CHECK: FAILED ({len(_failures)})")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("RIBBON COVERAGE CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    # Exit unconditionally, as every other check in this directory does. Under
    # FoamCADCmd -- which is how the release runner executes this file --
    # __name__ is "ribbon_coverage_check", so the old guard computed the failure
    # code and then discarded it: the process returned 0 while printing
    # "RIBBON COVERAGE CHECK: FAILED". Only the runner's [FAIL]-marker count
    # caught the disagreement, and a check must not depend on that to be able to
    # fail.
    sys.exit(main())
