# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1052: the Assembly tab's mate-reference commands (name a connector on a part, list/delete, mate on references).

* **Mate Reference...** (``CAD.ASSEMBLY.MATEREF.SET``): select a face, edge or vertex of a part, give it a name, a
  role and a mate type. Parts that carry the same name mate on it when one is inserted or on Apply.
* **Apply Mate References** (``CAD.ASSEMBLY.MATEREF.APPLY``): select an occurrence; it is mated to the occurrences
  that share a reference name with it.
* **Mate References...** (``CAD.ASSEMBLY.MATEREF.LIST`` / ``.DELETE``): lists the references of the selected part,
  re-resolved against its shape (a renumbered face reads "moved", a vanished one "lost"), and deletes one.
"""

from __future__ import annotations

import FoamGui

try:  # pragma: no cover - whichever layout the runtime uses
    from .commands import _FoamCADCommand, invoke
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand, invoke  # type: ignore[no-redef]
    from statusbar import user_error, user_message  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

ROLES = ("primary", "secondary", "tertiary")
MATE_TYPES = ("Auto", "Coincident", "Concentric", "Tangent", "Parallel", "Perpendicular", "Distance", "Angle", "Lock")


def set_params(part, element, name, role="primary", mate_type="Auto") -> dict:
    """Parameters for ``CAD.ASSEMBLY.MATEREF.SET`` (pure; raises ValueError for what a dialog can tell alone)."""
    name = str(name or "").strip()
    if not name or "." in name:
        raise ValueError(tr("give the reference a name without '.'"))
    if not element:
        raise ValueError(tr("select a face, edge or vertex of the part first"))
    return {"part": part, "name": name, "element": element, "role": role, "mate_type": mate_type}


def split_ref(ref) -> tuple:
    """A picked reference -> (part, element): the object that owns the element and the element on the last
    segment. ``Shaft.Face3`` -> (``Shaft``, ``Face3``); a pick through an assembly names the component, not the
    assembly (M7 D-B053-3): ``Assembly.BaseLink.Face6`` -> (``BaseLink``, ``Face6``). Mapped element names
    (``;#14:1;...``) are skipped; a whole object (``Assembly.BaseLink.``) has no element."""
    names = [name for name in str(ref or "").split(".") if name and not name.startswith(";")]
    if not names:
        return "", ""
    if len(names) > 1 and names[-1].startswith(("Face", "Edge", "Vertex")):
        return names[-2], names[-1]
    return names[-1], ""


def picked_part(name, subnames) -> str:
    """M7 D-B053-4: the part List mate references reads for a selection (pure): a face or a tree row of a component
    reached through an assembly (``Assembly`` + ``BaseLink.Face6`` / ``BaseLink.``) names the component, whose
    definition the operation reads; it named the assembly. A plain selection names its own object."""
    sub = next((s for s in subnames or () if s), "")
    return split_ref("%s.%s" % (name, sub))[0] if sub else name


def form_params(values) -> dict:
    """PLAN-021 A5-09: the Mate Reference form's values -> ``CAD.ASSEMBLY.MATEREF.SET`` parameters (pure)."""
    part, element = split_ref(values.get("element", ""))
    return set_params(part, element, values.get("name", ""), values.get("role", "primary"),
                      values.get("mate_type", "Auto"))


def listing_text(payload) -> str:
    """One line per reference for the message area."""
    rows = payload["references"]
    if not rows:
        return tr("no mate references on %s") % payload["part"]
    lines = []
    for row in rows:
        where = (row["stored_element"] if row["status"] == "ok"
                 else "%s -> %s" % (row["stored_element"], row["element"] or "-"))
        lines.append("%s: %s (%s, %s)" % (row["name"], row["status"], row["kind"], where))
    return "; ".join(lines)


def _selection():  # pragma: no cover - GUI
    try:
        return FoamGui.Selection.getSelectionEx("", 0)
    except TypeError:
        return FoamGui.Selection.getSelectionEx()


def _qt_widgets():  # pragma: no cover - GUI
    try:
        from PySide import QtWidgets  # noqa: PLC0415
    except ImportError:
        from PySide6 import QtWidgets  # type: ignore[no-redef]  # noqa: PLC0415
    return QtWidgets


class MateReference(_FoamCADCommand):
    operation_id = "CAD.ASSEMBLY.MATEREF.SET"
    icon_key = "jfixed"
    menu_text = "Mate Reference…"
    tool_tip = ("Name the selected face, edge or point of a part as a mate reference. Parts that carry the same "
                "name mate on it when inserted. The reference follows the geometry if the face is renumbered.")

    def Activated(self):  # pragma: no cover - requires a GUI session
        from .options_host import OptionField, show_options  # noqa: PLC0415

        rows = _selection()
        first = ""  # A5-09: the element picked before the tool opens fills the form; else the form picks
        if rows and rows[0].SubElementNames:
            first = "%s.%s" % (rows[0].Object.Name, rows[0].SubElementNames[0])  # M7 D-B053-3: keep the component
        fields = (
            OptionField("element", "Face, edge or point", "pick", first, kinds=("Face", "Edge", "Vertex"), limit=1,
                        help="Pick the element of the part the reference names", reset=True),
            OptionField("name", "Name", "text", "", help="e.g. shaft, seat; parts with the same name mate on it",
                        reset=True),
            OptionField("role", "Mate order", "choice", "primary", ROLES, remember=False),
            OptionField("mate_type", "Mate type", "choice", "Auto", MATE_TYPES, remember=False),
        )

        def apply(values):
            try:
                params = form_params(values)
            except ValueError as exc:
                from types import SimpleNamespace  # noqa: PLC0415
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                       artifacts=())

            def done(result):
                if result is not None and result.succeeded:
                    user_message(tr("[FoamCAD] mate reference %s set on %s.%s\n")
                                 % (params["name"], params["part"], params["element"]))

            return invoke(self.operation_id, then=done, **params)

        show_options("MateReference", "Mate Reference", fields, apply,
                     instructions=tr("Pick an element, name it, Enter sets it (one undo step) and picks the next. "
                                  "Esc closes."),
                     prompt=tr("Pick a face, edge or point, name it, then Enter."))


def occurrence_name(ref, is_occurrence=None) -> str:
    """BUG-2752: the occurrence a pick or a tree selection names: ``AsmM.LB.`` / ``AsmM.LB.Face3`` / ``LB`` -> ``LB``.
    With ``is_occurrence(name)`` the first segment of the path that is an occurrence (a pick inside a linked part,
    ``AsmM.LB.Box.Face3``, names LB); without it, or when none is, the last object segment."""
    path = [part for part in str(ref or "").strip().split(".") if part]
    if len(path) > 1 and path[-1].rstrip("0123456789") in ("Face", "Edge", "Vertex"):
        path = path[:-1]
    if is_occurrence is not None:
        found = next((part for part in path if is_occurrence(part)), None)
        if found is not None:
            return found
    return path[-1] if path else ""


def _refs(value, is_occurrence=None) -> list:
    if isinstance(value, str):
        value = [value] if value else []
    return list(dict.fromkeys(occurrence_name(v, is_occurrence) for v in (value or ()) if str(v).strip()))


def apply_params(values, assembly_of) -> dict:
    """BUG-2752: the Apply Mate References form -> ``CAD.ASSEMBLY.MATEREF.APPLY`` parameters (pure).

    ``assembly_of(occurrence)`` names the assembly an occurrence belongs to (None when it is not a component). Every
    facade key is on the form: ``targets``, ``others`` (empty: every other occurrence), ``names`` (empty: every shared
    name) and ``all_matches``. Raises ValueError with the reason a form can show."""
    def is_occurrence(name):
        return assembly_of(name) is not None

    targets = _refs(values.get("targets"), is_occurrence)
    if not targets:
        raise ValueError(tr("pick the component(s) to mate"))
    owners = {assembly_of(name) for name in targets}
    if None in owners:
        bad = next(name for name in targets if assembly_of(name) is None)
        raise ValueError(tr("%s is not a component of an assembly") % bad)
    if len(owners) != 1:
        raise ValueError(tr("pick components of one assembly"))
    assembly = owners.pop()
    params = {"assembly": assembly, "targets": targets}
    others = _refs(values.get("others"), is_occurrence)
    if others:
        stray = next((name for name in others if assembly_of(name) != assembly), None)
        if stray is not None:
            raise ValueError(tr("%s is not a component of %s") % (stray, assembly))
        if set(others) & set(targets):
            raise ValueError(tr("a component cannot be both mated and mated to"))
        params["others"] = others
    names = [n for n in str(values.get("names") or "").replace(";", ",").replace(" ", ",").split(",") if n]
    if any("." in n for n in names):
        raise ValueError(tr("reference names contain no '.'"))
    if names:
        params["names"] = list(dict.fromkeys(names))
    if values.get("all_matches"):
        params["all_matches"] = True
    return params


def _assembly_of(doc):  # pragma: no cover - GUI (the pure part is apply_params)
    def find(name):
        obj = doc.getObject(name) if doc is not None else None
        if obj is None or getattr(obj, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink"):
            return None
        owner = next((p for p in obj.InList if p.TypeId == "Assembly::AssemblyObject"), None)
        return owner.Name if owner is not None else None
    return find


def _selected_occurrences():  # pragma: no cover - GUI
    """The occurrences the selection names: a tree row ``Asm`` + ``LB.`` or a view pick ``Asm`` + ``LB.Face3`` name
    LB (BUG-2752: the first row's object alone was the assembly, so the tool refused every occurrence)."""
    picked = []
    for row in _selection():
        subs = [s for s in (row.SubElementNames or ()) if s]
        if not subs:
            picked.append(row.Object.Name)
        for sub in subs:
            picked.append("%s.%s" % (row.Object.Name, sub))
    return list(dict.fromkeys(picked))


class MateReferenceApply(_FoamCADCommand):
    operation_id = "CAD.ASSEMBLY.MATEREF.APPLY"
    icon_key = "jsolve"
    menu_text = "Apply Mate References"
    tool_tip = ("Mate the selected component to the components that carry mate references of the same names. "
                "One undo step.")

    def Activated(self):  # pragma: no cover - requires a GUI session
        import FoamApp  # noqa: PLC0415
        from .options_host import OptionField, show_options  # noqa: PLC0415

        assembly_of = _assembly_of(FoamApp.ActiveDocument)
        chosen = tuple(dict.fromkeys(
            n for n in (occurrence_name(r, lambda x: assembly_of(x) is not None) for r in _selected_occurrences())
            if assembly_of(n) is not None))
        fields = (
            OptionField("targets", "Components to mate", "pick", chosen, kinds=("Body",),
                        help="The component(s) mated to the components that share a mate reference name",
                        remember=False),
            OptionField("others", "Mate to", "pick", (), kinds=("Body",), takes_unarmed_pick=False,
                        help="Only these components (empty: every other component of the assembly)",
                        remember=False),
            OptionField("names", "Reference names", "text", "",
                        help="Only these reference names, separated by commas (empty: every shared name)",
                        remember=False),
            OptionField("all_matches", "Mate to every match", "bool", False,
                        help="Mate each component to every component that shares a name, not just the first"),
        )

        def apply(values):
            try:
                params = apply_params(values, assembly_of)
            except ValueError as exc:
                from types import SimpleNamespace  # noqa: PLC0415
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                       artifacts=())

            def done(result):
                if result is not None and not result.succeeded:
                    user_error(tr("[FoamCAD] Apply Mate References refused: %s\n")
                               % kernel_words(result.message or result.status))

            return invoke(self.operation_id, then=done, **params)

        show_options("MateReferenceApply", "Apply Mate References", fields, apply,
                     instructions=tr("Pick the component(s) to mate; optionally the components to mate to and the "
                                  "reference names. Enter or Done applies (one undo step); Esc closes."),
                     prompt=tr("Pick the components to mate, then Enter."))


class MateReferenceList(_FoamCADCommand):
    operation_id = "CAD.ASSEMBLY.MATEREF.LIST"
    icon_key = "matereflist"
    menu_text = "List mate references…"
    tool_tip = "List the mate references of the selected part, checked against its shape, and delete one."

    def Activated(self):  # pragma: no cover - requires a GUI session
        rows = _selection()
        if not rows:
            user_error(tr("[FoamCAD] Mate References: select a part first\n"))
            return
        part = picked_part(rows[0].Object.Name, rows[0].SubElementNames)
        def done(result):
            if result is None or not result.succeeded:
                user_error(tr("[FoamCAD] Mate References: %s\n") % (
                    kernel_words(getattr(result, "message", "")) or tr("refused")))
                return
            payload = next(a.payload for a in result.artifacts if a.kind == "mate_reference")
            user_message("[FoamCAD] %s\n" % listing_text(payload))
            if payload["references"]:
                _list_card(part, payload)

        invoke(self.operation_id, then=done, part=part)


def _list_card(part, payload):  # pragma: no cover - requires a GUI session
    """A5-09: the references of a part in one options form: the checked list above, a Delete choice below."""
    from .options_host import OptionField, show_options  # noqa: PLC0415

    names = tuple(r["name"] for r in payload["references"])

    def header(body):
        QtWidgets = _qt_widgets()
        label = QtWidgets.QLabel("\n".join(listing_text(payload).split("; ")), body)
        label.setObjectName("FoamCADMateRefListing")
        label.setWordWrap(True)
        return label

    def apply(values):
        return invoke("CAD.ASSEMBLY.MATEREF.DELETE", part=part, name=values["name"])

    show_options("MateReferenceList", tr("Mate References of %s") % part,
                 (OptionField("name", "Delete", "choice", names[0], names, help="The reference Done deletes",
                              remember=False),),
                 apply, header=header,
                 instructions=tr("Done deletes the chosen reference (one undo step); Esc keeps them all."),
                 prompt=tr("Choose a reference to delete, then Done."))


COMMANDS: dict[str, type] = {
    "FoamCAD_MateReference": MateReference,
    "FoamCAD_MateReferenceApply": MateReferenceApply,
    "FoamCAD_MateReferenceList": MateReferenceList,
}
