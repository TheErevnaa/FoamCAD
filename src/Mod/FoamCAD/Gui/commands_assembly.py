# SPDX-License-Identifier: LGPL-2.1-or-later
"""Explicit GUI routes for native assembly operations."""

from __future__ import annotations

import FoamApp
import FoamGui
from foamcad.facade.envelope import Quantity
from foamcad.cad import assembly_joint_repair

try:
    from .commands import _FoamCADCommand, invoke
    from .assembly_context import (display_name, identity, is_assembly, is_joint, is_occurrence, loose_root,
                                   parent_assembly, selected_destination)
    from . import assembly_ui, temp_display
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands import _FoamCADCommand, invoke
    from assembly_context import (display_name, identity, is_assembly, is_joint, is_occurrence, loose_root,
                                  parent_assembly, selected_destination)
    import assembly_ui
    import temp_display
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def invoke_then(command_id, then, **params):
    """`invoke` with the follow-up in `then(result)`, run once the command committed (PLAN-019 P3).

    Goes through `family_async.call` with this module's own `invoke`, so a test that replaces it still takes effect.
    """
    try:
        from .family_async import call
    except ImportError:  # pragma: no cover - flat import path
        from family_async import call  # type: ignore[no-redef]
    return call(invoke, command_id, then, **params)



_CLIPBOARD = []  # document/object identities, rather than stale object proxies
_ISOLATION = {}  # live document identity -> previous visibility mask


def capability(operation_id):
    if not operation_id:
        return None  # Clipboard/view controls have no modeling capability row.
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    return registry.get(operation_id) if registry is not None else None


def _selection():
    return list(FoamGui.Selection.getSelection())


def _picked_path_objects():
    """The resolved selection plus every object each pick passes through (BUG-3686, BUG-4228).

    A component or joint picked in the Structure tree is selected as the assembly with a sub-path ("Shaft.",
    "Joints.J2."); the resolved selection is the object at the end of the path, for a component its part's Body
    in the part file, which no assembly member list holds. The path names the component itself."""
    objects = _selection()
    try:
        rows = FoamGui.Selection.getSelectionEx("", 0)
    except TypeError:
        rows = []
    try:
        from .open_part import chain
    except ImportError:  # pragma: no cover - flat import path
        from open_part import chain  # type: ignore[no-redef]
    for row in rows:
        for sub in tuple(getattr(row, "SubElementNames", None) or ()) or ("",):
            objects.extend(obj for obj in chain(row.Object, sub) if obj not in objects)
    return objects


def flexible_member_reason():
    """PLAN-038 F-6-35: why Fix / Float and Drag cannot act on the picked part of a flexible sub-assembly, or ""."""
    for part in _picked_path_objects():
        for owner in getattr(part, "InList", ()):
            if getattr(owner, "TypeId", "") == "Assembly::AssemblyLink" and not owner.Rigid and part in owner.Group:
                return tr("{part} belongs to the flexible sub-assembly {owner}. Fix or drag it in the sub-assembly's own "
                          "assembly").format(part=part.Label, owner=owner.Label)
    return ""


#: PLAN-021 A5-16: the assembly the last command acted on, the default when the choice is otherwise ambiguous
_LAST_ASSEMBLY = {"name": None}


def default_assembly(candidates, last_name):
    """The remembered assembly among ``candidates`` (pure); None when there is none to remember."""
    return next((obj for obj in candidates if obj.Name == last_name), None) if last_name else None


def resolve_assembly(selection=None, *, prompt=""):
    """Selected/native-active assembly or an affirmative destination choice."""
    prompt = prompt or tr("Destination assembly")
    doc = FoamApp.ActiveDocument
    if doc is None:
        assembly_ui.warn(tr("Open a document and choose an assembly."))
        return None
    chosen = [obj for obj in (selection if selection is not None else _selection())
              if getattr(obj, "Document", doc) is doc]
    result = selected_destination(chosen)
    if result is not None:
        _LAST_ASSEMBLY["name"] = result.Name
        return result
    try:
        active = FoamGui.activeDocument().activeView().getActiveObject("assembly")
    except (AttributeError, RuntimeError):
        active = None
    if is_assembly(active) and getattr(active, "Document", None) is doc:
        _LAST_ASSEMBLY["name"] = active.Name
        return active
    # One assembly in the document is not a choice (BUG-752): a modal chooser here blocks automation.
    only = assembly_ui.assemblies(doc)
    if len(only) == 1:
        return only[0]
    # A5-16: nothing chosen in the selection: the last one used, said in the status bar; two picked: ask
    remembered = default_assembly(only, _LAST_ASSEMBLY["name"])
    if remembered is not None and not any(is_assembly(obj) for obj in chosen):
        assembly_ui.note(tr("%s: %s (the last assembly used; select another assembly node to change it)")
                         % (prompt, display_name(remembered)))
        return remembered
    chosen = assembly_ui.choose_assembly(doc, prompt=prompt)
    if chosen is not None:
        _LAST_ASSEMBLY["name"] = chosen.Name
    return chosen


def pending(value):
    """`commands.pending`, kept local: the contract tests load this module over a stub of `commands`."""
    return hasattr(value, "add_done_callback") and not getattr(value, "done", True)


def when_done(value, then):
    """`commands.when_done`, kept local (see `pending`): `then(result)` once it ended, None if it did not succeed
    (`_execute` / `_run` already warned)."""
    if hasattr(value, "add_done_callback"):
        value.add_done_callback(lambda done: then(
            done.result if done.result is not None and getattr(done.result, "succeeded", False) else None))
    else:
        then(value)


def refusal(receipt) -> str:
    """BUG-4976: why the command of a finished Receipt was not carried out, in the words a card shows; "" if it was."""
    try:
        from .commands import receipt_result
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import receipt_result
    result = receipt_result(receipt)
    return "" if result.succeeded else _user_words(result.message or "operation did not complete")


def _execute(operation_id, **params):
    result = invoke(operation_id, **params)
    if pending(result):
        # 2D.2: running in a worker; `invoke` reports a refusal when it ends (BUG-4399: not warned a second time),
        # and the caller gets the pending Receipt.
        return result
    if result is None or not getattr(result, "succeeded", False):
        # BUG-4171: the cards show this text; the operation id and kernel words stay in the Report view
        raise _Reported(_user_words(getattr(result, "message", "") or "operation did not complete"))
    return result


class _Reported(RuntimeError):
    """BUG-4399: a refusal `invoke` has already put in the status bar and Notices; the form shows it, `_run` does
    not warn it again."""


def _user_words(message) -> str:
    try:
        from .result_text import facade_text, user_words
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from result_text import facade_text, user_words  # type: ignore[no-redef]
    return user_words(facade_text(str(message)))


def _run(operation_id, **params):
    doc = FoamApp.ActiveDocument
    try:
        result = _execute(operation_id, **params)
    except _Reported:
        return None
    except Exception as exc:
        assembly_ui.warn(kernel_words(exc))
        return None
    if pending(result):
        if operation_id.startswith(("CAD.ASSEMBLY.JOINT.", "CAD.ASSEMBLY.GROUND")):
            result.add_done_callback(lambda done: done.result is not None and done.result.succeeded
                                     and _run_panel(doc, params))
        return result
    if operation_id.startswith(("CAD.ASSEMBLY.JOINT.", "CAD.ASSEMBLY.GROUND")):
        _run_panel(doc, params)
    return result


def _run_panel(doc, params):
    owner = doc.getObject(params["assembly"]) if params.get("assembly") else None
    if owner is not None and doc is FoamApp.ActiveDocument:   # F-17-1: the user may be in another one by now
        _show_panel(owner)


def _run_async(operation_id, **params):
    """`_run` for a caller that does nothing with the result (PLAN-019 P3): the command goes to the scheduler and
    the warning / joint panel that `_run` shows afterwards run in `then`, on the GUI thread, once it committed."""
    doc = FoamApp.ActiveDocument

    def done(result):
        if result is None or not getattr(result, "succeeded", False):
            return  # BUG-4399: `invoke` has reported the refusal (one Notices entry)
        if operation_id.startswith(("CAD.ASSEMBLY.JOINT.", "CAD.ASSEMBLY.GROUND")):
            _run_panel(doc, params)

    return invoke_then(operation_id, done, **params)


def _owned(selection, assembly):
    return [obj for obj in selection if selected_destination([obj]) is assembly]


def _start_move_for_link(document, link_name):
    """Open the existing Move Component preview on a committed occurrence."""
    try:
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(document.Name, link_name)
        FoamGui.runCommand("FoamCAD_DirectMoveComponent")
    except Exception as exc:
        assembly_ui.warn(tr("Occurrence was created; move handle unavailable: {exc}").format(exc=kernel_words(exc)))


def _options():  # pragma: no cover - GUI
    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415
    return OptionField, show_options


def refused(message):
    """The result an options form shows as a refusal in its status line (red), keeping the form open."""
    from types import SimpleNamespace  # noqa: PLC0415
    return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(message),
                           artifacts=())


def form_run(build, values, run):
    """An options form's apply: build(values) -> params (ValueError is a refusal), then run(params)."""
    try:
        params = build(values)
    except ValueError as exc:
        return refused(exc)
    return run(params)  # a receipt: options_host reads it when the worker is done


def parse_joint_references(text):
    """BUG-2866: 'J1=LC.Face2; J2=LC' -> {'J1': 'LC.Face2', 'J2': 'LC'} (pure; DUPLICATE's joint_references)."""
    out = {}
    for entry in str(text or "").replace(",", ";").split(";"):
        if not entry.strip():
            continue
        joint, sep, ref = entry.partition("=")
        if not sep or not joint.strip() or not ref.strip():
            raise ValueError(tr("{entry!r} is not JointName=Occurrence.Face").format(entry=entry.strip()))
        out[joint.strip()] = ref.strip()
    return out


def duplicate_params(values):
    """BUG-2866: the Duplicate form -> with_joints / joint_references (pure)."""
    params = {"with_joints": bool(values.get("with_joints"))}
    refs = parse_joint_references(values.get("joint_references"))
    if refs:
        if not params["with_joints"]:
            raise ValueError(tr("New mate references apply to copied mates: turn on Copy with mates."))
        params["joint_references"] = refs
    return params


def name_params(values, count=1):
    """BUG-2988: an optional typed name (CREATE / COPY.INDEPENDENT); several targets take no name (pure)."""
    name = str(values.get("name") or "").strip()
    if not name:
        return {}
    if count > 1:
        raise ValueError(tr("A name is for one copy; clear it to copy {count} occurrences.").format(count=count))
    if not name.replace("_", "").isalnum() or name[0].isdigit():
        raise ValueError(tr("{name!r} is not a valid name (letters, digits and _; not starting with a digit)")
                         .format(name=name))
    return {"name": name}


ROOT = "(root)"  # i18n-ok: the CREATE form's no-parent choice, shown through tr()


def create_params(values):
    """BUG-2988: the New Assembly form -> CAD.ASSEMBLY.CREATE parameters (pure)."""
    params = name_params(values)
    parent = str(values.get("parent") or ROOT)
    if parent != ROOT:
        params["parent"] = parent
    return params


def reparent_params(values):
    """BUG-2988: the Move to assembly form -> destination / preserve_world (pure)."""
    destination = str(values.get("destination") or "").strip()
    if not destination:
        raise ValueError(tr("Choose the assembly to move the component into."))
    return {"destination": destination, "preserve_world": bool(values.get("preserve_world", True))}


def document_has(document, type_id) -> bool:
    """BUG-2864: whether *document* holds an object derived from *type_id* (an assembly, a drawing sheet)."""
    if document is None:
        return False
    try:
        return bool(document.findObjects(type_id))
    except Exception:  # noqa: BLE001 - a stand-in document: walk its objects
        return any(getattr(obj, "isDerivedFrom", lambda *_: False)(type_id)
                   for obj in getattr(document, "Objects", ()) or ())


class _AssemblyCommand(_FoamCADCommand):
    #: BUG-2864: the command acts on an assembly, so it is off (with this reason) in a document without one
    needs_assembly = True

    def unavailable_reason(self):
        """Why the command cannot run in the active document, or ""."""
        if not self.needs_assembly or FoamApp.ActiveDocument is None:
            return ""
        if document_has(FoamApp.ActiveDocument, "Assembly::AssemblyObject"):
            return ""
        return tr("create an assembly first (New Assembly)")

    def IsActive(self):
        return super().IsActive() and not self.unavailable_reason()

    def GetResources(self):
        resources = super().GetResources()
        row = capability(self.operation_id)
        if row is not None:
            notes = []
            if row.known_limitations:
                notes.append(tr("Known limitation: {limitation}.").format(limitation=row.known_limitations))
            if row.fallback and row.fallback != "none":
                notes.append(tr("Fallback: {fallback}.").format(fallback=row.fallback))
            if notes:
                resources["ToolTip"] = resources["ToolTip"] + "\n\n" + " ".join(notes)
        return resources


class AssemblyCreate(_AssemblyCommand):
    needs_assembly = False
    operation_id = "CAD.ASSEMBLY.CREATE"
    menu_text = "New Assembly"
    tool_tip = "Create a native root or nested assembly"

    def Activated(self):  # pragma: no cover - GUI form
        # BUG-2988: name and parent are on a form; the selected assembly is the parent it opens on
        parent = next((obj for obj in _selection() if is_assembly(obj)), None)
        document = FoamApp.ActiveDocument
        owners = [obj.Name for obj in getattr(document, "Objects", ()) if is_assembly(obj)]
        OptionField, show_options = _options()
        fields = (
            OptionField("name", "Name", "text", "", help="Empty: Assembly, Assembly001, ...", remember=False),
            OptionField("parent", "Nest in", "choice", parent.Name if parent else ROOT, (ROOT, *owners),
                        remember=False, help="(root): a top-level assembly"),
        )
        def create(params):
            result = _execute(self.operation_id, **params)
            when_done(result, lambda done: _next_assembly(document) if done is not None else None)
            return result

        show_options("AssemblyCreate", "New Assembly", fields,
                     lambda values: form_run(create_params, values, create),
                     instructions=tr("Name the assembly and choose where it nests. Enter creates it (one undo "
                                  "step). Esc closes."),
                     prompt=tr("Name the assembly and choose where it nests, then Enter."))


def _next_assembly(document):  # pragma: no cover - GUI form
    """M7 D-B051-3: a New Assembly form kept open offers the assembly just made under Nest in and an empty Name
    for the next one (it kept the list it opened with, and the last name). Runs before the form re-reads its
    values for the next commit."""
    from .options_host import _find  # noqa: PLC0415

    dock = _find()
    widgets = getattr(dock, "_foamcad_fields", None) or {}
    if getattr(dock, "_foamcad_tool_id", "") != "AssemblyCreate" or "parent" not in widgets:
        return
    combo = widgets["parent"][0]
    shown = {combo.itemText(i) for i in range(combo.count())}
    combo.addItems([obj.Name for obj in getattr(document, "Objects", ()) if is_assembly(obj) and obj.Name not in shown])
    if "name" in widgets:
        widgets["name"][0].setText("")


def insert_names(base, count, taken):
    """``count`` occurrence names from a typed ``base`` that are not in ``taken`` (pure, PLAN-021 A5-17): base,
    base_2, base_3, … skipping any already used, as SolidWorks numbers instances."""
    base, out, index = str(base).strip(), [], 1
    while len(out) < count:
        candidate = base if index == 1 else "%s_%d" % (base, index)
        if candidate not in taken and candidate not in out:
            out.append(candidate)
        index += 1
    return out


class PendingAssembly:
    """PLAN-035 A2: the destination Insert part offers in a document that has no assembly yet. Nothing is made while
    the picker is open, so Cancel leaves the document as it was; the first Place makes the assembly and inserts the
    part in one transaction (`make`: CAD.BATCH of CAD.ASSEMBLY.CREATE and CAD.ASSEMBLY.INSERT), so one Undo removes
    both. Until then it stands at the origin of the document, with no parent; once made, every attribute is the
    made assembly's."""

    def __init__(self, document):
        self.__dict__.update(Document=document, created=None, busy=False)

    def __getattr__(self, name):  # only for names not set in __init__
        made = self.__dict__["created"]
        if made is not None:
            return getattr(made, name)
        if name == "Name":
            return ""
        if name == "Label":
            return tr("New assembly (made when the first part is placed)")
        if name == "InList":
            return []
        if name == "Placement":
            return FoamApp.Placement()
        raise AttributeError(name)

    def make(self, insert_params):
        """Make the assembly with the first inserted part(s); returns what `_execute` returns."""
        if self.busy:
            raise ValueError(tr("The assembly is still being made; place the next part when it is done."))
        from foamcad.agent.codec import OutputRef  # noqa: PLC0415
        steps = [{"id": "assembly", "operation": "CAD.ASSEMBLY.CREATE", "params": {}},
                 {"id": "insert", "operation": "CAD.ASSEMBLY.INSERT",
                  "params": {"assembly": OutputRef("assembly", 0), **insert_params}}]
        self.__dict__["busy"] = True
        try:
            result = _execute("CAD.BATCH", steps=steps)
        except Exception:
            self.__dict__["busy"] = False
            raise
        when_done(result, self._made)  # before the picker's own follow-up, which names the made assembly
        return result

    def _made(self, result):
        self.__dict__["busy"] = False
        for artifact in getattr(result, "artifacts", ()) or ():
            payload = getattr(artifact, "payload", None) or {}
            if payload.get("operation") == "create" and payload.get("assembly"):
                made = self.Document.getObject(payload["assembly"])
                if made is not None:
                    self.__dict__["created"] = made
                    _LAST_ASSEMBLY["name"] = made.Name
                return


class AssemblyInsert(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.INSERT"
    menu_text = "Insert part…"
    tool_tip = "Search open documents or open a part file; place linked occurrences"
    needs_assembly = False  # PLAN-035 A2: without an assembly, the first Place makes one (`PendingAssembly`)

    def Activated(self):
        document = FoamApp.ActiveDocument
        if document is not None and not assembly_ui.assemblies(document):
            assembly = PendingAssembly(document)
        else:
            assembly = resolve_assembly(prompt=tr("Insert parts into"))
        if assembly is None:
            return

        def place(sources, local_xyz, rigid=None, name=None, fix_first=True, **options):
            made = getattr(assembly, "created", None)
            batch = [{"document": identity(obj)[0], "object": obj.Name}
                     for obj in sources if obj is not assembly and obj is not made]
            if not batch:
                raise ValueError(tr("Choose a source other than the destination assembly."))
            if name:  # A5-17: the typed name, numbered per copy (Bracket, Bracket_2, …)
                doc = assembly.Document
                taken = {o.Name for o in doc.Objects} | {o.Label for o in doc.Objects}
                for entry, unique in zip(batch, insert_names(name, len(batch), taken)):
                    entry["name"] = unique
            extra = {"rigid": True} if rigid else {}
            extra.update({key: options[key] for key in ("mate_references", "configuration") if options.get(key)})
            params = dict(sources=batch, fix_first=bool(fix_first),
                          position=[Quantity(value, "mm") for value in local_xyz], **extra)
            if isinstance(assembly, PendingAssembly) and made is None:
                assembly_ui.activate_destination(assembly)
                return assembly.make(params)
            assembly_ui.activate_destination(assembly)
            return _execute(self.operation_id, assembly=assembly.Name, **params)

        # A5-03: the picker is non-modal; "Move placed…" hands the last copy to the Move tool when it closes.
        assembly_ui.insert_picker(
            assembly, place, lambda path, structure=False: _execute("DOC.IMPORT.STEP", path=path, structure=structure),
            on_move=lambda link: _start_move_for_link(assembly.Document, link))


def loose_position(assembly_placement, part_placement):
    """BUG-4708: where a part that stands at ``part_placement`` goes in the assembly's own frame (x, y, z in mm), so
    that its occurrence takes its place on screen."""
    return tuple((assembly_placement.inverse() * part_placement).Base)


def _global_placement(obj):
    world = getattr(obj, "getGlobalPlacement", None)
    return world() if world is not None else obj.Placement


def insert_loose(assembly, part):
    """BUG-4708: CAD.ASSEMBLY.INSERT of a part of this document that no assembly holds, where it stands (the
    operation hides the part: its occurrence takes its place). The first component of an assembly is fixed, as
    Insert part does. Returns what `_execute` returns."""
    params = {"assembly": assembly.Name, "source": part.Name, "fix_first": True}
    if hasattr(part, "Placement"):
        params["position"] = [Quantity(value, "mm") for value in loose_position(
            _global_placement(assembly), _global_placement(part))]
    return _execute("CAD.ASSEMBLY.INSERT", **params)


def inserted_link(result):
    """The occurrence name a CAD.ASSEMBLY.INSERT result reports, or "" (pure)."""
    for artifact in getattr(result, "artifacts", ()) or ():
        payload = getattr(artifact, "payload", None) or {}
        if payload.get("operation") == "insert" and payload.get("link"):
            return payload["link"]
    return ""


class AssemblyGround(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.GROUND"
    menu_text = "Fix / Float component"
    tool_tip = ("Fix the selected occurrence in its assembly (native GroundedJoint) or float it again "
                "if it is already fixed; the tree row says 'grounded' while it is fixed")

    def unavailable_reason(self):
        return super().unavailable_reason() or flexible_member_reason()

    def Activated(self):
        selection = _selection()
        assembly = resolve_assembly(selection)
        if assembly is None:
            return
        targets = [obj for obj in _owned(selection, assembly) if is_occurrence(obj)]
        if len(targets) != 1:
            # BUG-354: say what the selection held, not only what is needed.
            if targets:
                got = tr("%d occurrences are selected (%s)") % (
                    len(targets), ", ".join(obj.Label for obj in targets[:4]))
            else:
                got = tr("no occurrence is selected")
            assembly_ui.warn(tr("Fix / Float takes exactly one occurrence of {display_name}; {got}.").format(
                                 display_name=display_name(assembly), got=got))
            return
        _run_async(self.operation_id, assembly=assembly.Name, target=targets[0].Name, mode="toggle")


class AssemblySolve(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.SOLVE"
    menu_text = "Solve"
    tool_tip = "Run the native solver for a chosen assembly"

    def Activated(self):
        assembly = resolve_assembly()
        if assembly is None:
            return
        invoke_then(self.operation_id, lambda result: _after_solve(assembly, result), assembly=assembly.Name)


def _joint_picks(rows):
    """(document, top object, sub-path) per pick; one row holds every sub-pick of its object."""
    return [(getattr(row, "Document", None) or FoamApp.ActiveDocument, row.ObjectName,
             str(sub).rstrip("."))
            for row in rows for sub in (tuple(getattr(row, "SubElementNames", ())) or ("",))]


def _joint_assembly(picks):
    """The deepest assembly holding both picks as components (BUG-060).

    A part picked inside a sub-assembly and one in the parent belong to
    different owners, so the owner of each pick is ambiguous; the joint goes
    in the innermost assembly whose components carry both connectors.
    """
    chains = []
    for doc, top, sub in picks:
        names = [top] + (sub.split(".") if sub else [])
        path = [obj for obj in (doc.getObject(n) for n in names if n) if obj is not None]
        if not path:
            return None
        parent = parent_assembly(path[0])
        while parent is not None and parent not in path:
            path.insert(0, parent)
            parent = parent_assembly(parent)
        chains.append([obj for obj in path[:-1] if is_assembly(obj)])
    if len(chains) != 2:
        return None
    common = None
    for first, second in zip(*chains):
        if first != second:
            break
        common = first
    return common


class AssemblyJointCreate(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.JOINT.CREATE"
    menu_text = "Create joint"
    tool_tip = "Create a native joint with two connectors, type and offsets"

    def Activated(self):
        # Unresolved picks keep the full path ("Root.Sub.Link.Face3"), so a part
        # inside a sub-assembly is rooted at that sub-assembly (BUG-060).
        try:
            rows = FoamGui.Selection.getSelectionEx("", 0)
        except TypeError:
            rows = FoamGui.Selection.getSelectionEx()
        picks = _joint_picks(rows)[:2]
        refs = tuple(top + ("." + sub if sub else "") for _doc, top, sub in picks)
        assembly = _joint_assembly(picks) or resolve_assembly()
        if assembly is None:
            return
        assembly_ui.joint_card(assembly, references=refs,
            on_apply=lambda params: _execute(self.operation_id, assembly=assembly.Name, **params))


class AssemblyJointEdit(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.JOINT.EDIT"
    menu_text = "Edit joint"
    tool_tip = "Edit native joint connectors, type and offsets"

    def Activated(self):
        picked = [obj for obj in _picked_path_objects() if is_joint(obj) and hasattr(obj, "JointType")]
        joint = picked[0] if picked else None
        if joint is None:
            assembly_ui.warn(tr("Select a native joint to edit."))
            return
        assembly = resolve_assembly([joint])
        if assembly is None:
            return
        if len(picked) > 1:  # multi-edit: suppression and the values every picked joint accepts
            same = [obj for obj in picked if resolve_assembly([obj]) is assembly]
            assembly_ui.joint_card(assembly, joints=same, on_apply=lambda params: _execute(
                self.operation_id, assembly=assembly.Name, joints=[obj.Name for obj in same], **params))
            return
        edit_joint(assembly, joint)


def shown_sub(sub):
    """BUG-4251: a joint reference whose face was renamed by an edit of its part reads back with the missing-element
    mark ('?Face1'); the card shows the name ('Face1'), which the edit then resolves again, instead of a reference
    Done refuses as an invalid shape name."""
    head, dot, element = str(sub or "").rpartition(".")
    return head + dot + element.lstrip("?")


def edit_joint(assembly, joint):
    """The joint card on one native joint (Edit joint…, and its double-click: PLAN-021 A5-06); returns the card."""
    refs = []
    for name in ("Reference1", "Reference2"):
        ref = getattr(joint, name, None)
        if ref and len(ref) == 2 and ref[0] is not None:
            sub = shown_sub(ref[1][0] if ref[1] and ref[1][0] else "")
            refs.append(ref[0].Name + ("." + sub if sub else ""))
        else:
            refs.append("")
    return assembly_ui.joint_card(assembly, joint=joint, references=refs,
        on_apply=lambda params: _execute("CAD.ASSEMBLY.JOINT.EDIT", assembly=assembly.Name,
                                         joint=joint.Name, **params))


def is_native_joint(obj) -> bool:
    """A native joint (not the Joints group): its double-click opens the FoamCAD joint card (A5-06, BUG-2418)."""
    return hasattr(obj, "JointType") and getattr(obj, "TypeId", "") != "Assembly::JointGroup"


def open_joint_edit(obj, _stored=None):
    """feature_edit panel: the joint card on ``obj``, None when it is in no assembly."""
    assembly = resolve_assembly([obj])
    return edit_joint(assembly, obj) if assembly is not None else None


def _register_joint_editor():  # PLAN-021 A5-06: a joint double-click opens the joint card (3A's matches= hook)
    try:
        from .feature_edit import register_editor
    except ImportError:  # pragma: no cover - standalone adapter audits
        return
    register_editor("CAD.ASSEMBLY.JOINT.EDIT", (), panel=open_joint_edit, matches=is_native_joint)


_register_joint_editor()


def one_step(operation, assembly, key, names):
    """(operation, params) acting on every name at once: the operation itself for one, else one CAD.BATCH,
    which is one facade transaction and one undo step (PLAN-021 A5-11; pure)."""
    items = [(operation, {"assembly": assembly, key: name}) for name in names]
    if len(items) == 1:
        return items[0]
    return "CAD.BATCH", {"steps": [{"id": "s%d" % number, "operation": op, "params": params}
                                   for number, (op, params) in enumerate(items, 1)]}


def delete_question(assembly_label, labels):
    """The one confirmation Delete occurrence asks for all its targets (pure)."""
    what = labels[0] if len(labels) == 1 else tr("%d occurrences (%s)") % (len(labels), ", ".join(labels))
    return (tr("Delete %s from %s? The sources stay. Their groundings and joints go with them. An occurrence "
            "something else is built on is refused, and then nothing is deleted.") % (what, assembly_label))


def suppress_target(states):
    """The state a Suppress toggle sets on the picked joints: suppress unless every one already is (pure)."""
    return not all(bool(state) for state in states)


class AssemblyJointSuppress(_AssemblyCommand):
    """PLAN-021 A5-06: Suppress / unsuppress the picked joints from the tree menu; one JOINT.EDIT, one undo step."""
    operation_id = "CAD.ASSEMBLY.JOINT.EDIT"
    menu_text = "Suppress / unsuppress joint"
    tool_tip = "Suppress the selected joints (or re-enable them when all are suppressed); one undo step"

    def Activated(self):
        picked = [obj for obj in _picked_path_objects() if is_joint(obj) and hasattr(obj, "JointType")]
        assembly = resolve_assembly(picked) if picked else None
        if assembly is None:
            assembly_ui.warn(tr("Select the joints to suppress or re-enable."))
            return
        same = [obj for obj in picked if resolve_assembly([obj]) is assembly]
        _run(self.operation_id, assembly=assembly.Name, joints=[obj.Name for obj in same],
             suppressed=suppress_target(getattr(obj, "Suppressed", False) for obj in same))


class AssemblyJointRepair(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.JOINT.REPAIR"
    menu_text = "Repair joint references…"
    tool_tip = "Inspect recorded connector identities and repair broken native references"

    def Activated(self):
        joint = next((obj for obj in _selection() if is_joint(obj) and
                      hasattr(obj, "Reference1") and hasattr(obj, "Reference2")), None)
        if joint is None:
            assembly_ui.warn(tr("Select one native paired joint to repair."))
            return
        assembly = resolve_assembly([joint])
        if assembly is None:
            return
        _QtCore, QtWidgets = assembly_ui.qt()
        dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
        dialog.setObjectName("FoamCADAssemblyJointRepairCard")
        dialog.setWindowTitle(tr("Repair joint in {display_name}").format(  # M7: label only
            display_name=getattr(assembly, "Label", "") or display_name(assembly)))
        form = QtWidgets.QFormLayout(dialog)
        form.addRow(tr("Joint"), QtWidgets.QLabel(display_name(joint), dialog))
        edits = []
        explicit = []
        for number in (1, 2):
            identity = assembly_joint_repair.saved_identity(joint, number)
            default = (identity["object"] + ("." + identity["subelements"][0]
                       if identity["subelements"] and identity["subelements"][0] else "")
                       if identity else "")
            edit = QtWidgets.QLineEdit(dialog)
            edit.setText(default)
            edit.setPlaceholderText(tr("OccurrenceName.Face1 or OccurrenceName"))
            edit.setAccessibleName(f"Replacement connector {number}")
            edits.append(edit)
            form.addRow(tr("Connector {number}").format(number=number), edit)
            override = QtWidgets.QCheckBox(tr("Use this as an explicit replacement"), dialog)
            override.setObjectName(f"FoamCADJointRepairExplicit{number}")
            override.setAccessibleName(f"Explicit replacement connector {number}")
            explicit.append(override)
            form.addRow("", override)
        impact = QtWidgets.QLabel(dialog)
        impact.setWordWrap(True)
        form.addRow(tr("Repair impact"), impact)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr("Repair and solve"))
        form.addRow(buttons)

        def proposal():
            params = {}
            replacements = {}
            for number, edit in enumerate(edits, 1):
                value = edit.text().strip()
                if not value:
                    raise ValueError(tr("Connector {number} needs an occurrence reference").format(number=number))
                old = assembly_joint_repair.saved_identity(joint, number)
                original = (old["object"] + ("." + old["subelements"][0]
                            if old["subelements"] and old["subelements"][0] else "")
                            if old else "")
                if value != original and not explicit[number - 1].isChecked():
                    raise ValueError(tr(
                            "Connector {number}: mark the typed reference as an explicit replacement").format(
                                         number=number))
                obj_name, _, sub = value.partition(".")
                obj = joint.Document.getObject(obj_name)
                if obj is None:
                    raise ValueError(tr("Connector {number}: {obj_name!r} does not resolve").format(
                                         number=number, obj_name=obj_name))
                if explicit[number - 1].isChecked():
                    replacements[number] = {"document": joint.Document.Name,
                                            "object": obj.Name,
                                            "subelements": [sub, sub] if sub else ["", ""]}
                    params[f"reference{number}"] = value
            plan = assembly_joint_repair.connector_plan(joint.Document, joint, replacements)
            for row in plan["connectors"]:
                if row["unresolved"]:
                    raise ValueError(tr("Connector {connector}: {unresolved}").format(
                                         connector=row['connector'], unresolved=row['unresolved']))
            return params, plan

        def update_preview(*_args):
            try:
                _params, plan = proposal()
                def short(identity):
                    if not identity:
                        return tr("unrecorded")
                    names = identity.get("subelements", [])
                    sub = names[0] if names else ""
                    return identity["object"] + ("." + sub if sub else "")
                lines = []
                for row in plan["connectors"]:
                    mode = (tr("explicit replacement") if
                            explicit[row["connector"] - 1].isChecked() else
                            tr("recorded identity"))
                    lines.append(tr("Connector {connector}: {old} → {new} ({mode})").format(
                        connector=row['connector'], old=short(row['old']), new=short(row['new']), mode=mode))
                impact.setText(tr("{items}\nNative solver will validate the repaired joint. "
                                  "One undo restores it.").format(
                                   items="\n".join(lines)))
                import json
                impact.setToolTip(json.dumps(plan, indent=2, sort_keys=True))
            except ValueError as exc:
                impact.setText(tr("Repair unavailable: {exc}").format(exc=kernel_words(exc)))
                impact.setToolTip("")

        def apply():
            try:
                params, _plan = proposal()
                _execute(self.operation_id, assembly=assembly.Name, joint=joint.Name, **params)
            except Exception as exc:
                impact.setText(tr("Repair refused: {exc}").format(exc=kernel_words(exc)))
                return
            dialog.accept()

        for edit in edits:
            edit.textChanged.connect(update_preview)
        for override in explicit:
            override.toggled.connect(update_preview)
        # BUG-2795: a non-modal card on the C2 host (Enter/Done commits one undo step, one Esc closes).
        assembly_ui.card_host.adopt(dialog, impact, buttons.button(QtWidgets.QDialogButtonBox.Ok))
        buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
        buttons.rejected.connect(dialog.reject)
        dialog._foamcad_fields = {"reference1": edits[0], "reference2": edits[1]}
        update_preview()
        dialog.setAttribute(_QtCore.Qt.WA_DeleteOnClose, True)
        return assembly_ui._exec(dialog)


class AssemblyJointRemove(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.JOINT.REMOVE"
    menu_text = "Remove joint"
    tool_tip = "Remove selected native joints from their assembly"

    def Activated(self):
        selected = [obj for obj in _selection() if is_joint(obj) and hasattr(obj, "JointType")]
        assembly = resolve_assembly(selected)
        if assembly is None:
            return
        if not selected or len(_owned(selected, assembly)) != len(selected):
            assembly_ui.warn(tr("Select joints belonging to {display_name}.").format(
                display_name=display_name(assembly)))
            return
        if len(selected) == 1:
            _run(self.operation_id, assembly=assembly.Name, joint=selected[0].Name)
            return
        operation, params = one_step(self.operation_id, assembly.Name, "joint", [j.Name for j in selected])
        _run(operation, **params)  # A5-11: every picked joint in one CAD.BATCH, one undo step


class AssemblyJointQuery(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.DOF"
    menu_text = "Joint diagnostics"
    tool_tip = ("Degrees of freedom per occurrence and for the mechanism; names redundant "
                "and conflicting joints and paints them red in the tree")

    def Activated(self):
        assembly = resolve_assembly()
        if assembly is None:
            return
        def ran(result):   # 2D.2: once its worker ends
            _show_panel(assembly, force=True)
            if result is not None:
                # The relation list (and the native joint summary) is its own read operation; the
                # Inspect surface shows it next to the DOF numbers the tree now carries.
                when_done(_run("CAD.ASSEMBLY.JOINT.QUERY", assembly=assembly.Name),
                          lambda relations: _show_joint_report(relations, result))

        when_done(_run(self.operation_id, assembly=assembly.Name), ran)


def _show_joint_report(relations, dof):
    """Joint diagnostics' report: the relations in Inspect under the DOF words (the DOF result alone when the
    relation query failed), then the DOF line on the status bar."""
    try:
        from .commands import show_result_in_inspect
        from .result_text import dof_lines, report_line
        # BUG-4371: the DOF and pose words above the relation list (the header showed the title only)
        if relations is not None:
            show_result_in_inspect("Assembly Relations", relations, "\n".join(dof_lines(dof)))
        else:
            show_result_in_inspect("Assembly Relations", dof, "")
        # BUG-4385: the relation query reported last, so the status bar ended on "Assembly joint query: done"
        from .statusbar import notify
        notify("[FoamCAD] %s\n" % report_line(dof), "message")
    except Exception as exc:  # noqa: BLE001 - BUG-4371: a failure here was silent
        FoamApp.Console.PrintWarning("[FoamCAD] Joint diagnostics could not show its report: %s\n" % exc)


def _show_panel(assembly, *, force=False, prefix=""):
    try:
        from . import assembly_tree
        return assembly_tree.refresh_dof(assembly, force=force, prefix=prefix)
    except Exception as exc:  # noqa: BLE001 - the summary is supplementary
        FoamApp.Console.PrintWarning("[FoamCAD] DOF summary unavailable: %s\n" % exc)
        return None


def _after_solve(assembly, result):
    """Show a solve outcome: failure names the mates, and they are painted and selected."""
    from . import assembly_tree
    if result is not None and getattr(result, "succeeded", False):
        _show_panel(assembly, force=True)
        return
    message = getattr(result, "message", "operation did not complete")
    assembly_ui.warn(message)
    names = []
    for artifact in getattr(result, "artifacts", ()) or ():
        names = list(getattr(artifact, "payload", {}).get("conflicting_joints") or names)
    _show_panel(assembly, force=True)
    if names:
        assembly_tree.mark_offenders(names, message)
        try:
            FoamGui.Selection.clearSelection()
            for name in names:
                FoamGui.Selection.addSelection(assembly.Document.Name, name)
        except Exception:  # noqa: BLE001 - highlighting is supplementary
            pass


class _ActivationObserver:
    """Assembly > Activate changes no pixels by itself; keep the result on the panel."""

    def slotInEdit(self, view_object):  # noqa: N802 - FoamCAD API
        try:
            obj = getattr(view_object, "Object", None)
            if obj is None:
                obj = next(o for o in FoamApp.ActiveDocument.Objects
                           if getattr(o, "ViewObject", None) is view_object)
        except Exception:  # noqa: BLE001
            return
        if is_assembly(obj):
            _show_panel(obj, force=True, prefix=tr("Active · "))

    def slotResetEdit(self, view_object):  # noqa: N802 - FoamCAD API
        """BUG-5041: the word Active goes when the assembly is left (only an assembly's view provider has isInEditMode)."""
        if hasattr(view_object, "isInEditMode"):
            self.slotActivateDocument(None)

    def slotActivateDocument(self, gui_document):  # noqa: N802 - FoamCAD API
        """BUG-4227: the DOF header was read only on a tree selection, so "part file missing: Shaft" stayed after
        the file was restored and the assembly reopened. Read it again for the document now in front, once its
        links have restored (next event loop turn)."""
        try:
            from .assembly_ui import qt
            qt()[0].QTimer.singleShot(0, _refresh_front_dof)
        except Exception:  # noqa: BLE001 - the summary is supplementary
            pass


def _refresh_front_dof():
    try:
        from . import assembly_tree
        assembly_tree.refresh_dof()
    except Exception as exc:  # noqa: BLE001 - the summary is supplementary
        FoamApp.Console.PrintWarning("[FoamCAD] DOF summary unavailable: %s\n" % exc)


_ACTIVATION = []


def install_activation_observer():  # pragma: no cover - GUI
    if not _ACTIVATION:
        _ACTIVATION.append(_ActivationObserver())
        FoamGui.addDocumentObserver(_ACTIVATION[0])
    return _ACTIVATION[0]


def _mate_count(assembly, targets):
    """Joints (not grounding) with exactly one side on one of *targets* (read only)."""
    names = {obj.Name for obj in targets}
    count = 0
    for child in getattr(assembly, "Group", ()):
        if getattr(child, "TypeId", "") != "Assembly::JointGroup":
            continue
        for joint in getattr(child, "Group", ()):
            refs = [getattr(joint, "Reference1", None), getattr(joint, "Reference2", None)]
            if None in refs:
                continue
            count += int(sum(1 for r in refs if r and r[0] is not None and r[0].Name in names) == 1)
    return count


class _OccurrenceCommand(_AssemblyCommand):
    def selected_occurrences(self):
        selection = _selection()
        assembly = resolve_assembly(selection)
        if assembly is None:
            return None, []
        targets = [obj for obj in _owned(selection, assembly) if is_occurrence(obj)]
        if not targets or len(targets) != len(selection):
            assembly_ui.warn(tr("Select linked occurrences in {display_name}.").format(
                                 display_name=display_name(assembly)))
            return None, []
        return assembly, targets


class _LocalAssemblyCommand(_AssemblyCommand):
    """A tree UI action that does not claim a facade mutation."""
    operation_id = ""

    def IsActive(self):
        return FoamApp.ActiveDocument is not None and not self.unavailable_reason()


class AssemblyDuplicate(_OccurrenceCommand):
    operation_id = "CAD.ASSEMBLY.DUPLICATE"
    menu_text = "Duplicate instance (linked)"
    tool_tip = "Create another occurrence sharing the same source definition"

    def Activated(self):
        assembly, targets = self.selected_occurrences()
        if assembly is not None:
            def run(params):
                def copied(result):   # 2D.2: once its worker ends
                    if result is not None and len(targets) == 1 and not params.get("with_joints"):
                        for artifact in getattr(result, "artifacts", ()):
                            payload = getattr(artifact, "payload", {})
                            if payload.get("operation") == "duplicate" and payload.get("link"):
                                _start_move_for_link(assembly.Document, payload["link"])
                                break

                result = _run(self.operation_id, assembly=assembly.Name, targets=[obj.Name for obj in targets],
                              **params)
                when_done(result, copied)
                return result

            mated = _mate_count(assembly, targets)
            if mated:
                # BUG-1052 copy with mates; BUG-2866: a form (not a modal question) with joint_references too
                _ask_duplicate(assembly, targets, mated, run)
            else:
                run({})


def _ask_duplicate(assembly, targets, mated, run):  # pragma: no cover - GUI form (checks replace this seam)
    OptionField, show_options = _options()
    fields = (
        OptionField("with_joints", "Copy with mates", "bool", False, remember=False,
                    help="Rebuild each mate of the original on its copy (grounding is not copied)"),
        OptionField("joint_references", "Move copied mates to", "text", "", remember=False,
                    help="MateName=Occurrence.Face; ... : the new reference of the side not on the copy; "
                         "a mate not named keeps its reference"),
    )
    show_options("AssemblyDuplicate", tr("Duplicate {count} in {display_name}").format(
                     count=len(targets), display_name=display_name(assembly)), fields,
                 lambda values: form_run(duplicate_params, values, run),
                 instructions=tr("The selection has {mated} mate(s). Copy with mates rebuilds them on the copy. "
                                 "Enter duplicates (one undo step). Esc closes.").format(mated=mated),
                 prompt=tr("Choose whether the mates are copied, then Enter."))


class AssemblyIndependentCopy(_OccurrenceCommand):
    operation_id = "CAD.ASSEMBLY.COPY.INDEPENDENT"
    menu_text = "Make independent copy…"
    tool_tip = "Copy source definitions into independently editable parts"

    def Activated(self):
        assembly, targets = self.selected_occurrences()
        if assembly is not None:
            _QtCore, QtWidgets = assembly_ui.qt()
            message = (tr("Make {count} independent copy/copies in {display_name}? Supported native Part, "
                          "PartDesign and Sketcher dependency graphs are cloned. A bare Part::Feature becomes a "
                          "shape-only copy. Expressions, external dependency edges, links, joints and nested "
                          "assemblies are refused with a reason.").format(
                           count=len(targets), display_name=display_name(assembly)))
            # BUG-2988: a non-modal form with the name key (one occurrence; empty: automatic), not a question
            # (AS-7). Several occurrences are confirmed by the same form, because each is a full definition copy.
            def run(params):
                def copied(result):   # 2D.2: once its worker ends
                    if result is None:
                        return
                    kinds = [artifact.payload.get("copy_kind")
                             for artifact in getattr(result, "artifacts", ())
                             if getattr(artifact, "kind", "") == "assembly_operation"
                             and artifact.payload.get("operation") == "independent_copy"]
                    if kinds and len(targets) > 1:
                        QtWidgets.QMessageBox.information(
                            FoamGui.getMainWindow(), tr("Independent copy created"),
                            tr("Copy result: {items}. The source and new definitions now edit independently.").format(
                                items=", ".join(kinds)))

                result = _run(self.operation_id, assembly=assembly.Name,
                              targets=[obj.Name for obj in targets], **params)
                when_done(result, copied)
                return result

            _ask_independent(assembly, targets, message, run)


def _ask_independent(assembly, targets, message, run):  # pragma: no cover - GUI form (checks replace this seam)
    OptionField, show_options = _options()
    fields = (OptionField("name", "Name", "text", "", remember=False, reset=True,
                          help="Name of the new occurrence, also its label: letters, digits and _ (no spaces), not "
                               "starting with a digit; empty: <occurrence>Independent (one occurrence only)"),)
    show_options("AssemblyIndependentCopy", "Make independent copy", fields,
                 lambda values: form_run(lambda v: name_params(v, len(targets)), values, run),
                 instructions=message + " " + tr("Enter copies (one undo step). Esc closes."),
                 prompt=tr("Name the copy (letters, digits and _; no spaces), then Enter."))  # M7 D-B051-7


class AssemblyCopy(_OccurrenceCommand, _LocalAssemblyCommand):
    operation_id = ""
    menu_text = "Copy assembly occurrences"
    tool_tip = "Copy occurrence identities for explicit linked or independent paste"

    def Activated(self):
        assembly, targets = self.selected_occurrences()
        if assembly is not None:
            _CLIPBOARD[:] = [identity(obj) for obj in targets]
            try:
                from .commands_display import _LAST_COPY
                from .ribbon import after_command
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                from commands_display import _LAST_COPY  # type: ignore[no-redef]
                from ribbon import after_command  # type: ignore[no-redef]
            _LAST_COPY["occurrences"] = True  # BUG-4750: Paste takes this copy, whichever route made it
            after_command()  # Paste is usable now, and no clipboard signal says so
            assembly_ui.note(tr("Copied {count} occurrence(s); select an assembly and choose a paste mode.").format(
                                 count=len(targets)))


class _Paste(_AssemblyCommand):
    independent = False

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Paste occurrences into"))
        if assembly is None:
            return
        if not _CLIPBOARD:
            assembly_ui.warn(tr("Copy assembly occurrences first."))
            return
        docs = getattr(FoamApp, "listDocuments", lambda: {})()
        names = []
        for doc_name, obj_name in _CLIPBOARD:
            doc = docs.get(doc_name)
            obj = doc.getObject(obj_name) if doc else None
            if obj is None:
                assembly_ui.warn(tr("Copied occurrence {doc_name}:{obj_name} is unavailable; paste cancelled.").format(
                                     doc_name=doc_name, obj_name=obj_name))
                return
            names.append({"document": doc_name, "object": obj.Name})
        operation = "CAD.ASSEMBLY.COPY.INDEPENDENT" if self.independent else "CAD.ASSEMBLY.DUPLICATE"
        _run_async(operation, assembly=assembly.Name, targets=names)


class AssemblyPasteLinked(_Paste):
    operation_id = "CAD.ASSEMBLY.DUPLICATE"
    menu_text = "Paste linked occurrences"
    tool_tip = "Paste occurrences sharing the source definitions"


class AssemblyPasteIndependent(_Paste):
    operation_id = "CAD.ASSEMBLY.COPY.INDEPENDENT"
    menu_text = "Paste independent copies"
    tool_tip = "Paste occurrences with independent source definitions"
    independent = True


class AssemblyReparent(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.REPARENT"
    menu_text = "Move into subassembly…"
    tool_tip = "Reparent one occurrence while preserving world placement"

    def Activated(self):
        selected = _selection()
        loose = loose_root(selected[0]) if len(selected) == 1 else None
        if loose is not None:  # BUG-4708: a body or component no assembly holds is inserted where it stands
            _ask_move_loose(FoamApp.ActiveDocument, loose,
                            lambda destination: _run_loose(FoamApp.ActiveDocument, destination, loose))
            return
        if len(selected) != 1 or not (is_occurrence(selected[0]) or is_assembly(selected[0])):
            assembly_ui.warn(tr("Select exactly one body, component, occurrence or nested assembly to move."))
            return
        target = selected[0]
        assembly = parent_assembly(target)
        if assembly is None or getattr(assembly, "Document", None) is not FoamApp.ActiveDocument:
            assembly_ui.warn(tr("Select a component within an assembly in the active document."))
            return
        def apply(destination):
            return _run(self.operation_id, assembly=assembly.Name,
                        target=target.Name, destination=destination.Name,
                        preserve_world=preserve_world)

        preserve_world = True

        def run(params):
            nonlocal preserve_world
            destination = FoamApp.ActiveDocument.getObject(params["destination"])
            if destination is None:
                return refused(tr("{name} is not in the document").format(name=params["destination"]))
            preserve_world = params["preserve_world"]
            return apply(destination)

        # BUG-3210: the grounded joints that move with it are stated on the form; Enter is the confirmation (was a
        # modal "Repair joint impact" box).
        joints = [joint for _owner, joint in assembly_joint_repair.joints_on(FoamApp.ActiveDocument, target)]
        moving = [joint.Name for joint in joints if getattr(joint, "ObjectToGround", None) is target]
        mates = [joint.Label for joint in joints if joint.Name not in moving]
        impact = " ".join(text for text in (
            tr("Grounded joint(s) {names} move with it; one undo restores both.").format(names=", ".join(moving))
            if moving else "",
            tr("Of the mates {names}, those to a part in the new assembly move with it; the others are suppressed.").format(
                names=", ".join(mates)) if mates else "") if text)
        # BUG-2988: destination and preserve_world are on a non-modal form (was a list question and a modal box)
        _ask_reparent(FoamApp.ActiveDocument, assembly, target, run, impact=impact)


def _run_loose(document, destination, part):
    assembly = document.getObject(destination)
    if assembly is None:
        return refused(tr("{name} is not in the document").format(name=destination))
    try:
        return insert_loose(assembly, part)
    except _Reported as exc:
        return refused(exc)


def _ask_move_loose(document, part, run):  # pragma: no cover - GUI form (checks replace this seam)
    choices = [obj.Name for obj in assembly_ui.assemblies(document)]
    if not choices:
        assembly_ui.warn(tr("There is no assembly to move {display_name} into.").format(
                             display_name=display_name(part)))
        return
    OptionField, show_options = _options()
    fields = (OptionField("destination", "Move into", "choice", choices[0], tuple(choices), remember=False),)
    show_options("AssemblyReparent", tr("Move {display_name} to assembly").format(  # M7 D-B052-9: label only
                     display_name=getattr(part, "Label", "") or display_name(part)), fields,
                 lambda values: run(values["destination"]),
                 instructions=tr("The part joins the assembly as a component where it stands; the original is hidden. "
                              "Enter moves it (one undo step). Esc closes."),
                 prompt=tr("Choose the assembly, then Enter."))


def _ask_reparent(document, assembly, target, run, impact=""):  # pragma: no cover - GUI form (checks replace this seam)
    choices = [obj.Name for obj in getattr(document, "Objects", ())
               if is_assembly(obj) and obj is not target and obj is not assembly]
    if not choices:
        assembly_ui.warn(tr("There is no other assembly to move {display_name} into.").format(
                             display_name=display_name(target)))
        return
    OptionField, show_options = _options()
    fields = (
        OptionField("destination", "Move into", "choice", choices[0], tuple(choices), remember=False),
        OptionField("preserve_world", "Keep world position", "bool", True, remember=False,
                    help="Off: the component keeps its local placement in the new assembly"),
    )
    show_options("AssemblyReparent", tr("Move {display_name} to assembly").format(  # M7 D-B052-9: label only
                     display_name=getattr(target, "Label", "") or display_name(target)), fields,
                 lambda values: form_run(reparent_params, values, run),
                 instructions=((impact + " ") if impact else "")
                 + tr("Enter moves it (one undo step). Esc closes."),
                 prompt=((impact + " ") if impact else "") + tr("Choose the destination assembly, then Enter."))


class AssemblyRename(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.RENAME"
    menu_text = "Rename…"
    tool_tip = "Change the displayed label of an occurrence, nested assembly or joint while retaining stable identity"

    def Activated(self):
        selection = _selection()
        if len(selection) != 1:
            assembly_ui.warn(tr("Select one occurrence, nested assembly or joint to rename."))
            return
        target = selection[0]
        assembly = parent_assembly(target) if is_assembly(target) else resolve_assembly(selection)
        if assembly is None:
            assembly_ui.warn(tr("Select an occurrence, nested assembly or joint with a parent assembly."))
            return
        _QtCore, QtWidgets = assembly_ui.qt()
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        title = tr("Rename joint") if is_joint(target) else tr("Rename occurrence")
        label, ok = QtWidgets.QInputDialog.getText(FoamGui.getMainWindow(), title,
                                                    display_name(target), text=target.Label)
        if ok and label.strip() and not document_left(before):
            _run_async(self.operation_id, assembly=assembly.Name, target=target.Name, label=label.strip())


class AssemblyDeleteOccurrence(_OccurrenceCommand):
    operation_id = "CAD.ASSEMBLY.DELETE.OCCURRENCE"
    menu_text = "Delete occurrence…"
    tool_tip = "Remove an occurrence with its groundings and joints; retain its source"

    def Activated(self):
        assembly, targets = self.selected_occurrences()
        if assembly is None:
            return
        _QtCore, QtWidgets = assembly_ui.qt()
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        answer = QtWidgets.QMessageBox.question(  # A5-11: one confirmation for all, one undo step
            FoamGui.getMainWindow(), tr("Delete occurrence"),
            delete_question(display_name(assembly), [display_name(t) for t in targets]),
            QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel,
            QtWidgets.QMessageBox.Cancel)
        if answer != QtWidgets.QMessageBox.Ok or document_left(before):
            return
        if len(targets) == 1:
            _run(self.operation_id, assembly=assembly.Name, target=targets[0].Name)
            return
        operation, params = one_step(self.operation_id, assembly.Name, "target", [t.Name for t in targets])
        _run(operation, **params)  # one CAD.BATCH, one undo step


def _make_transparent(view, percent):
    if hasattr(view, "Transparency"):
        view.Transparency = percent
    elif hasattr(view, "OverrideMaterial") and hasattr(view, "ShapeMaterial"):
        material = view.ShapeMaterial
        material.Transparency = percent / 100.0
        view.ShapeMaterial = material
        view.OverrideMaterial = True


#: Percent transparency of the occurrences left around an isolated one in "Isolate, others see-through".
ISOLATE_OTHERS_TRANSPARENCY = 85


class AssemblyIsolate(_LocalAssemblyCommand):
    menu_text = "Isolate occurrence (hide others)"
    tool_tip = ("Show the selected occurrence and hide the rest of its assembly; the previous visibility "
                "is saved and 'Exit isolation' restores it")
    transparent_others = False

    def Activated(self):
        selection = _selection()
        assembly = resolve_assembly(selection)
        if assembly is None or len(selection) != 1:
            assembly_ui.warn(tr("Select one occurrence to isolate."))
            return
        doc = FoamApp.ActiveDocument
        key = id(doc)
        if key in _ISOLATION:
            AssemblyExitIsolation().Activated()
        mask = {obj.Name: obj.ViewObject.Visibility for obj in assembly.Group
                if is_occurrence(obj) and hasattr(obj, "ViewObject")}
        if selection[0].Name not in mask:
            assembly_ui.warn(tr("Select a direct occurrence in {display_name}.").format(
                                 display_name=display_name(assembly)))
            return
        # A5-11: isolation is a view state; Exit isolation restores it, Undo never sees it (no transaction)
        for name in mask:
            view = doc.getObject(name).ViewObject
            with temp_display.writing("assembly_isolation", view, "Visibility", "Transparency", "ShapeAppearance",
                                      "ShapeMaterial", "OverrideMaterial"):
                if self.transparent_others:
                    view.Visibility = True
                    if name != selection[0].Name:
                        _make_transparent(view, ISOLATE_OTHERS_TRANSPARENCY)
                else:
                    view.Visibility = name == selection[0].Name
        _ISOLATION[key] = (assembly.Name, mask)


class AssemblyIsolateTransparent(AssemblyIsolate):
    menu_text = "Isolate occurrence (others see-through)"
    tool_tip = ("Keep the selected occurrence solid and make the rest of its assembly "
                "%d%% transparent for context; 'Exit isolation' restores them" % ISOLATE_OTHERS_TRANSPARENCY)
    transparent_others = True


class AssemblyExitIsolation(_LocalAssemblyCommand):
    menu_text = "Exit assembly isolation"
    tool_tip = "Restore every occurrence's previous visibility and transparency"

    def Activated(self):
        doc = FoamApp.ActiveDocument
        saved = _ISOLATION.pop(id(doc), None) if doc else None
        if saved is None:
            assembly_ui.warn(tr("No assembly isolation is active."))
            return
        for name in saved[1]:  # a view state: no undo step (A5-11)
            obj = doc.getObject(name)
            if obj is not None:
                temp_display.put_back("assembly_isolation", obj.ViewObject)


def replace_question_needed(step_exists, sidecars_exist) -> bool:
    """M7 D-B054-12: whether Export STEP / BOM asks "Replace assembly export?" (pure). The save dialog already asked
    about an existing STEP file, so only a BOM or manifest left without its STEP is asked about here."""
    return bool(sidecars_exist) and not step_exists


class AssemblyExport(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.EXPORT"
    menu_text = "Export assembly STEP + BOM…"
    tool_tip = (
        "Export the selected native assembly with an occurrence-aware BOM "
        "(part number, revision, material, fidelity from Part Properties) and "
        "placement manifest. STEP does not preserve native joints or editable "
        "feature history."
    )

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Assembly export scope"))
        if assembly is None:
            return
        _QtCore, QtWidgets = assembly_ui.qt()
        try:
            from .options_host import file_dialog
        except ImportError:  # pragma: no cover - standalone adapter audits
            from options_host import file_dialog
        path = file_dialog("save", FoamGui.getMainWindow(),
                           tr("Export %s (millimetres) as assembly STEP + BOM") % assembly.Label,
                           "STEP assembly (*.step *.stp)", key="export")
        if not path:
            return
        from pathlib import Path

        step = Path(path)
        sidecars = (step.with_suffix(".assembly.json"), step.with_suffix(".bom.csv"))
        overwrite = step.exists() or any(item.exists() for item in sidecars)
        if replace_question_needed(step.exists(), any(item.exists() for item in sidecars)):
            from .options_host import document_left  # noqa: PLC0415

            before = FoamApp.ActiveDocument  # BUG-5047
            answer = QtWidgets.QMessageBox.question(
                FoamGui.getMainWindow(), tr("Replace assembly export?"),
                tr("Replace the existing STEP, BOM, and placement manifest at this path?"),
                QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.Cancel)
            if answer != QtWidgets.QMessageBox.Ok or document_left(before):
                return

        def exported(result):   # 2D.2: once its worker ends
            if result is None:
                return
            payload = next((a.payload for a in result.artifacts if a.kind == "assembly_export"), {})
            missing = payload.get("unassigned", [])
            QtWidgets.QMessageBox.information(
                FoamGui.getMainWindow(), tr("Assembly export complete"),
                tr("%d part occurrence(s), %d BOM row(s) exported from %s in millimetres.\n\n"
                "STEP: %s\nBOM: %s\nNative placement manifest: %s\n\n%s%s") % (
                    payload.get("occurrence_count", 0), len(payload.get("bom_rows", ())),
                    display_name(assembly), payload.get("step"), payload.get("bom"),
                    payload.get("manifest"), payload.get("limitations", ""),
                    (tr("\n\nNo part number yet (set with Part Properties): {items}").format(items=", ".join(missing)))
                    if missing else "",
                ))

        when_done(_run(self.operation_id, assembly=assembly.Name, path=path, overwrite=overwrite), exported)


#: Suggested answers for the BOM "mass source" column (the field stays free text).
MASS_SOURCES = ["Computed from geometry and material", "Measured", "Supplier datasheet", "Estimate", "Not applicable"]


class PartProperties(_AssemblyCommand):
    needs_assembly = False  # BUG-2864: describes parts, which need no assembly
    operation_id = "CAD.PART.METADATA.SET"
    menu_text = "Part properties…"
    tool_tip = ("Set the BOM identity of the selected parts or occurrences: part number, "
                "revision, description, material, fidelity and mass source. An occurrence "
                "sets the part it links, so every copy shares one BOM row.")

    def Activated(self):
        from foamcad.cad.assembly_export import METADATA_FIELDS, part_metadata
        from foamcad.cad.assembly_operations import FIDELITY_TAGS
        from foamcad.cad.assembly_scale import definition

        doc = FoamApp.ActiveDocument
        selection = [obj for obj in _selection() if getattr(obj, "Document", None) is doc
                     and not is_assembly(obj) and not is_joint(obj)]
        if not selection:
            assembly_ui.warn(tr("Select one or more parts or occurrences to describe."))
            return
        parts = [definition(obj) or obj if is_occurrence(obj) else obj for obj in selection]
        current = [part_metadata(part) for part in parts]
        shared = {field: current[0][field] if all(row[field] == current[0][field] for row in current)
                  else None for field in METADATA_FIELDS}

        _QtCore, QtWidgets = assembly_ui.qt()
        dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
        dialog.setObjectName("FoamCADPartProperties")
        dialog.setWindowTitle(tr("Part properties — %d part(s)") % len(dict.fromkeys(parts)))
        form = QtWidgets.QFormLayout(dialog)
        editors = {}
        for field in METADATA_FIELDS:
            label = field.replace("_", " ").capitalize()
            if field == "fidelity":
                editor = QtWidgets.QComboBox(dialog)
                editor.addItem(tr("(not set)") if shared[field] is not None else tr("(varies)"), "")
                for tag in FIDELITY_TAGS:
                    editor.addItem(tag.replace("_", " ").title(), tag)
                if shared[field]:
                    editor.setCurrentIndex(max(0, editor.findData(shared[field])))
                editor.setProperty("initial", editor.currentIndex())
            else:
                editor = QtWidgets.QLineEdit(dialog)
                if shared[field] is None:
                    editor.setPlaceholderText(tr("(varies — leave to keep each part's value)"))
                else:
                    editor.setText(shared[field])
                if field == "material":
                    editor.setToolTip(tr("Material name, or UNASSIGNED"))
                if field == "mass_source":  # BUG-A3: the BOM mass-source column, free text with common answers
                    editor.setToolTip(tr("Where the part's mass comes from (BOM column): pick a common answer or "
                                         "type your own"))
                    editor.setCompleter(QtWidgets.QCompleter(MASS_SOURCES, editor))
            editor.setObjectName("FoamCADPart_" + field)
            editors[field] = editor
            form.addRow(label, editor)
        from . import part_properties_ui  # D6: material library, density, custom property table

        extra = part_properties_ui.add_sections(dialog, form, list(dict.fromkeys(parts)), editors["material"])
        status = QtWidgets.QLabel("", dialog)
        status.setObjectName("FoamCADPartPropertiesStatus")
        status.setWordWrap(True)
        form.addRow(status)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, parent=dialog)
        form.addRow(buttons)
        names = [obj.Name for obj in selection]
        operation_id = self.operation_id

        def apply():
            values = {}
            for field, editor in editors.items():
                if isinstance(editor, QtWidgets.QComboBox):
                    if editor.currentIndex() != editor.property("initial"):
                        values[field] = editor.currentData() or ""
                elif editor.isModified():
                    values[field] = editor.text().strip()
            more = extra.read()
            if more:  # one command, one undo step: the BOM fields travel with the D6 sections
                _run_async("CAD.PART.PROPERTIES.SET", objects=names, **{**values, **more})
            elif values:
                _run_async(operation_id, objects=names, **values)
            dialog.accept()

        # BUG-2795: a non-modal card on the C2 host (Enter/Done commits one undo step, one Esc closes).
        assembly_ui.card_host.adopt(dialog, status, buttons.button(QtWidgets.QDialogButtonBox.Ok))
        buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
        buttons.rejected.connect(dialog.reject)
        dialog._foamcad_fields = dict(editors)
        dialog.setAttribute(_QtCore.Qt.WA_DeleteOnClose, True)
        return assembly_ui._exec(dialog)


COMMANDS = {
    "FoamCAD_AssemblyCreate": AssemblyCreate,
    "FoamCAD_AssemblyInsert": AssemblyInsert,
    "FoamCAD_AssemblyGround": AssemblyGround,
    "FoamCAD_AssemblySolve": AssemblySolve,
    "FoamCAD_AssemblyJointCreate": AssemblyJointCreate,
    "FoamCAD_AssemblyJointEdit": AssemblyJointEdit,
    "FoamCAD_AssemblyJointRepair": AssemblyJointRepair,
    "FoamCAD_AssemblyJointRemove": AssemblyJointRemove,
    "FoamCAD_AssemblyJointSuppress": AssemblyJointSuppress,
    "FoamCAD_AssemblyJointQuery": AssemblyJointQuery,
    "FoamCAD_AssemblyDuplicate": AssemblyDuplicate,
    "FoamCAD_AssemblyIndependentCopy": AssemblyIndependentCopy,
    "FoamCAD_AssemblyCopy": AssemblyCopy,
    "FoamCAD_AssemblyPasteLinked": AssemblyPasteLinked,
    "FoamCAD_AssemblyPasteIndependent": AssemblyPasteIndependent,
    "FoamCAD_AssemblyReparent": AssemblyReparent,
    "FoamCAD_AssemblyRename": AssemblyRename,
    "FoamCAD_AssemblyDeleteOccurrence": AssemblyDeleteOccurrence,
    "FoamCAD_AssemblyIsolate": AssemblyIsolate,
    "FoamCAD_AssemblyIsolateTransparent": AssemblyIsolateTransparent,
    "FoamCAD_AssemblyExitIsolation": AssemblyExitIsolation,
    "FoamCAD_AssemblyExport": AssemblyExport,
    "FoamCAD_PartProperties": PartProperties,
}
