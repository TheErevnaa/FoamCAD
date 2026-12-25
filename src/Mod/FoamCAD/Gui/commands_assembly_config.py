# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly configurations (named display states) and Explode, from the ribbon.

Every change goes through CAD.ASSEMBLY.CONFIG.* / CAD.ASSEMBLY.EXPLODE. The
form helpers are module-level ``_ask_*`` functions so the live GUI check can
answer them at once (PLAN-021 A5-10: Save and the Apply/Delete lists are options forms, not modal dialogs).
"""

from __future__ import annotations

import FoamApp
from foamcad.cad import assembly_configs
from foamcad.facade.envelope import Quantity

try:
    from .commands_assembly import (_AssemblyCommand, _owned, _run, _run_async, _selection, invoke, resolve_assembly,
                                    when_done)
    from .options_host import FieldError, OptionField, show_options
    from . import assembly_ui
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands_assembly import (_AssemblyCommand, _owned, _run, _run_async, _selection, invoke, resolve_assembly,
                                   when_done)
    from options_host import FieldError, OptionField, show_options
    import assembly_ui
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

ASSEMBLED = "Assembled (restore solved positions)"
SHOWN_NOW = "Everything as it is shown now"
SELECTED_ONLY = "Only the selected components"


def save_fields(names):
    """PLAN-021 A5-10: the Save configuration form (an options form, not a modal dialog)."""
    return (
        OptionField("name", "Name", "text", "Configuration %d" % (len(names) + 1)),
        OptionField("description", "Description", "text", ""),
        OptionField("placements", "Also store component positions", "bool", False),
        OptionField("joints", "Also store which joints are suppressed", "bool", False),
        OptionField("appearance", "Also store colours and transparency", "bool", False,
                    help="Each component's colour and transparency"),
        OptionField("visible", "Record as shown", "choice", SHOWN_NOW, (SHOWN_NOW, SELECTED_ONLY),
                    help="Only the selected components: those are shown in the configuration, the rest hidden"),
        OptionField("metadata", "Notes (key=value; …)", "text", "",
                    help="Custom properties stored with the configuration, e.g. 'revision=B; finish=anodised'"),
    )


def parse_notes(text):
    """'key=value; key2=value2' -> {key: value} (pure). An entry without '=' or with no key raises ValueError."""
    out = {}
    for entry in str(text or "").split(";"):
        if not entry.strip():
            continue
        key, sep, value = entry.partition("=")
        if not sep or not key.strip():
            raise ValueError(tr("note %r is not key=value") % entry.strip())
        out[key.strip()] = value.strip()
    return out


def save_answer(values):
    """The form's values -> (name, description, placements, states, selected_only, metadata), as the seam returns
    them (pure; a seam may return only the first four). An empty name is refused beside its field (BUG-3481: the
    form read the silent no-op as "no active document")."""
    states = [key for key in ("joints", "appearance") if values.get(key)]
    if not str(values.get("name") or "").strip():
        raise FieldError("name", tr("a configuration needs a name; type one"))
    return (str(values.get("name") or "").strip(), str(values.get("description") or "").strip(),
            bool(values.get("placements")), states, values.get("visible") == SELECTED_ONLY,
            parse_notes(values.get("metadata")))


def save_refusal(name, names, selected_only, selected, confirm):
    """(field, reason) when Save configuration cannot store *name*, else None (pure; `confirm(name)` asks whether
    an existing configuration of that name is replaced). BUG-3495: these paths returned None, which the form read
    as "no active document"."""
    if selected_only and not selected:
        return ("visible", tr("nothing was selected when Save configuration opened: select the components to show "
                              "and open it again, or record everything as shown now"))
    if name in names and not confirm(name):
        return ("name", tr("a configuration named '%s' already exists and was not replaced; type another name")
                % name)
    return None


def _ask_save(assembly, names, saved):  # pragma: no cover - GUI form
    """Open the Save form; Done calls `saved(answer)`. Returns None (the answer comes later). A live check
    replaces this seam with one that returns the answer at once."""
    def apply(values):
        return saved(save_answer(values))

    show_options("AssemblyConfigSave", tr("Save configuration — {Label}").format(
                                           Label=assembly.Label), save_fields(names), apply,
                 instructions=tr("Captures what is shown and hidden in the assembly now. Done saves; Esc cancels."),
                 prompt=tr("Name the configuration, then Done."))
    return None


def _ask_overwrite(name):  # pragma: no cover - GUI dialog
    _, QtWidgets = assembly_ui.qt()
    import FoamGui

    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    answer = QtWidgets.QMessageBox.question(
        FoamGui.getMainWindow(), tr("Save configuration"),
        tr("A configuration named '%s' already exists. Replace it?") % name,
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)  # F-1-11
    return answer == QtWidgets.QMessageBox.Yes and not document_left(before)


def _ask_choice(title, label, items, chosen):  # pragma: no cover - GUI form
    """A5-10: the configurations as a list form; Done calls `chosen(item)`. Returns None (the choice comes
    later); a live check replaces this seam with one that returns the choice at once."""
    items = tuple(items)
    applying = title == tr("Apply configuration")
    show_options("AssemblyConfigApply" if applying else "AssemblyConfigDelete", title,
                 (OptionField("name", "Configuration", "choice", items[0], items, help=label, remember=False),),
                 lambda values: chosen(str(values["name"])),
                 instructions=(tr("Done applies the chosen configuration; Esc cancels.") if applying
                               else tr("Done deletes the chosen configuration; Esc cancels.")),
                 prompt=tr("Choose a configuration, then Done."))


class AssemblyConfigSave(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.CONFIG.SAVE"
    menu_text = "Save configuration…"
    tool_tip = "Store what is shown and hidden in the assembly as a named configuration"
    icon_key = "asmcfgsave"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Save a configuration of"))
        if assembly is None:
            return
        names = assembly_configs.configuration_names(assembly)
        operation_id = self.operation_id
        selected = [o.Name for o in _selection() if o is not assembly]  # for "Only the selected components"

        def store(answer):
            if not answer or not answer[0]:
                return None
            name, description, placements, *rest = answer
            states = rest[0] if rest else []
            selected_only = bool(rest[1]) if len(rest) > 1 else False
            metadata = rest[2] if len(rest) > 2 else {}
            problem = save_refusal(name, names, selected_only, selected, lambda n: _ask_overwrite(n))
            if problem is not None:  # BUG-3495: refused beside its field, not a silent None ("no active document")
                raise FieldError(*problem)
            overwrite = name in names
            return _run_async(operation_id, assembly=assembly.Name, name=name, description=description,
                              placements=bool(placements), overwrite=overwrite,
                              **({"states": states} if states else {}),
                              **({"visible": selected} if selected_only else {}),
                              **({"metadata": metadata} if metadata else {}))

        answer = _ask_save(assembly, names, store)
        if answer is not None:  # a seam that answered at once
            store(answer)


def _listed(assembly, then):
    """`then(data)` with the stored configurations, read through CAD.ASSEMBLY.CONFIG.LIST (read-only; 2D.2: in a
    worker). Not called, after a warning, when the list cannot be read."""
    def done(result):
        if result is None or not result.succeeded:
            assembly_ui.warn(getattr(result, "message", None) or tr("could not list configurations"))
            return
        then(next(a.payload for a in result.artifacts if a.kind == "assembly_configurations"))

    invoke("CAD.ASSEMBLY.CONFIG.LIST", then=done, assembly=assembly.Name)


class AssemblyConfigApply(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.CONFIG.APPLY"
    menu_text = "Apply configuration…"
    tool_tip = ("Restore a stored configuration's visibility (and positions); "
                "'Assembled' puts exploded components back")
    icon_key = "asmcfgapply"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Apply a configuration of"))
        if assembly is None:
            return
        def listed(data):
            items = [row["name"] for row in data["configurations"]]
            if data["exploded"]:
                items.insert(0, ASSEMBLED)
            if not items:
                assembly_ui.warn(tr("%s has no stored configurations. Use Save configuration… first.")
                                 % assembly.Label)
                return
            def apply(choice):
                if not choice:
                    return None
                params = {} if choice == ASSEMBLED else {"name": choice}
                return _run_async(self.operation_id, assembly=assembly.Name, **params)

            choice = _ask_choice(tr("Apply configuration"), tr("Configuration of ") + assembly.Label, items, apply)
            if choice is not None:
                apply(choice)

        _listed(assembly, listed)


class AssemblyConfigDelete(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.CONFIG.DELETE"
    menu_text = "Delete configuration…"
    tool_tip = "Forget a stored configuration; the model on screen does not change"
    icon_key = "asmcfgdelete"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Delete a configuration of"))
        if assembly is None:
            return
        def listed(data):
            items = [row["name"] for row in data["configurations"]]
            if not items:
                assembly_ui.warn(tr("%s has no stored configurations.") % assembly.Label)
                return
            def delete(choice):
                return _run_async(self.operation_id, assembly=assembly.Name, name=choice) if choice else None

            choice = _ask_choice(tr("Delete configuration"), tr("Configuration of ") + assembly.Label, items, delete)
            if choice is not None:
                delete(choice)

        _listed(assembly, listed)


RADIAL, OFFSET = "Radial from centre", "Offset selected"
# position_* names give the in-canvas drag handle the assembly-frame X/Y/Z axes.
_OFFSET_KEYS = ("position_x", "position_y", "position_z")


def explode_fields(has_selection):
    return (
        OptionField("name", "Configuration", "text", "Exploded",
                    help="Saved under this name; Apply configuration… switches back"),
        OptionField("mode", "Explode", "choice", OFFSET if has_selection else RADIAL,
                    choices=(RADIAL, OFFSET)),
        OptionField("factor", "Spread factor", "number", 0.5, minimum=0.0, maximum=100.0,
                    help="Radial: each component moves this many times its distance from the centre"),
        OptionField("position_x", "Offset X", "length", 0.0),
        OptionField("position_y", "Offset Y", "length", 0.0),
        OptionField("position_z", "Offset Z", "length", 50.0),
        OptionField("show", "Show exploded now", "bool", True,
                    help="Off: only store the configuration; the assembly stays assembled"),
        OptionField("description", "Description", "text", "", group="Advanced",
                    help="Stored with the configuration; empty: 'Exploded presentation state'"),
        # BUG-2866: EXPLODE's metadata key, the same key=value notes as Save configuration
        OptionField("metadata", "Notes", "text", "", group="Advanced",
                    help="Stored with the configuration as key=value pairs, e.g. revision=B; sheet=3"),
        OptionField("custom_center", "Custom radial centre", "bool", False, group="Advanced",
                    help="Off: radial spread from the centre of the exploded components"),
        OptionField("center_x", "Centre X", "length", 0.0, group="Advanced", axis="X"),
        OptionField("center_y", "Centre Y", "length", 0.0, group="Advanced", axis="Y"),
        OptionField("center_z", "Centre Z", "length", 0.0, group="Advanced", axis="Z"),
    )


#: BUG-3842: the fields each Explode mode reads; the other mode's fields are put away (Radial ignores the offset)
_MODE_FIELDS = {RADIAL: ("factor", "custom_center", "center_x", "center_y", "center_z"), OFFSET: _OFFSET_KEYS}


def explode_shown(mode):
    """BUG-3842: {field name: shown} of the mode-dependent Explode fields for `mode`."""
    return {name: chosen == mode for chosen, names in _MODE_FIELDS.items() for name in names}


def _mm(value):
    return value if isinstance(value, Quantity) else Quantity(float(value), "mm")


def explode_params(values, selected):
    """Facade params for CAD.ASSEMBLY.EXPLODE from the Options values."""
    params = {"name": str(values.get("name") or "Exploded")}
    if str(values.get("description") or "").strip():
        params["description"] = str(values["description"]).strip()
    metadata = parse_notes(values.get("metadata"))
    if metadata:
        params["metadata"] = metadata
    if values.get("mode") == OFFSET:
        if not selected:
            raise ValueError(tr("Select the components to move, or use Radial from centre."))
        params["moves"] = [{"objects": list(selected),
                            "offset": [_mm(values[key]) for key in _OFFSET_KEYS]}]
    else:
        params["factor"] = Quantity(float(values.get("factor") or 0.0), "ratio")
        if selected:
            params["objects"] = list(selected)
        if values.get("custom_center"):
            params["center"] = [_mm(values[key]) for key in ("center_x", "center_y", "center_z")]
    return params


class AssemblyExplode(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.EXPLODE"
    menu_text = "Explode…"
    tool_tip = ("Spread components apart (radially or by an offset) without solving; "
                "saved as a configuration, joints untouched")
    icon_key = "asmexplode"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Explode"))
        if assembly is None:
            return
        selected = [obj.Name for obj in _owned(_selection(), assembly)
                    if obj in assembly_configs.movable(assembly)]
        document = assembly.Document
        operation_id = self.operation_id

        def explode_result(values, placements_only=False):
            from foamcad.cad.units import to_mm, to_scalar  # noqa: PLC0415

            params = explode_params(values, selected)
            members = {obj.Name: obj for obj in assembly_configs.movable(assembly)}
            moves = [([members[n] for n in move["objects"]], tuple(to_mm(v) for v in move["offset"]))
                     for move in params.get("moves", ())]
            radial = [members[n] for n in params["objects"]] if "objects" in params else None
            centre = tuple(to_mm(v) for v in params["center"]) if "center" in params else None
            # BUG-348: the factor rides as a 'ratio' Quantity; the preview wants the number.
            factor = to_scalar(params["factor"], bare_ok=True) if "factor" in params else 0.0
            build = (assembly_configs.exploded_placements if placements_only
                     else assembly_configs.explode_preview)
            return build(assembly, moves, factor, centre, radial)

        def preview(values):
            from .preview import display  # noqa: PLC0415

            result = explode_result(values)
            display(document, result,
                    scope={artifact.payload["object"] for artifact in result.artifacts})
            return result

        def apply(values):
            params = explode_params(values, selected)
            overwrite = params["name"] in assembly_configs.configuration_names(assembly)
            return _run(operation_id, assembly=assembly.Name, apply=bool(values.get("show")),
                        overwrite=overwrite, **params)

        defaults = {field.name: field.default for field in explode_fields(bool(selected))}
        try:  # BUG-348: a form whose first preview cannot run is not opened at all
            explode_result(defaults, placements_only=True)
        except Exception as exc:  # noqa: BLE001 - report, do not leave a dead dock
            assembly_ui.warn(tr("Explode: {exc}").format(exc=kernel_words(exc)))
            return
        dock = show_options(
            "Explode", tr("Explode: {Label}").format(Label=assembly.Label), explode_fields(bool(selected)), apply,
            preview=preview,
            instructions=(tr("Cyan shows the exploded positions. Done saves the configuration; "
                          "Apply configuration… → Assembled goes back.")),
            prompt=tr("Set the spread, then Done saves it as a configuration."),
        )
        if dock is not None:
            mode = dock._foamcad_fields["mode"][0]

            def follow_mode(*_):
                for name, shown in explode_shown(mode.currentText()).items():
                    dock._foamcad_show_field(name, shown)

            mode.currentIndexChanged.connect(follow_mode)
            follow_mode()


def collapse_for_edit(doc_name, names):
    """ISSUE-33: collapse exploded assemblies through the facade (one undo step each); returns the names whose
    collapse was started. BUG-2421 A3: a routed CONFIG.APPLY is pending here, so the note waits for its end."""
    document = FoamApp.ActiveDocument
    if document is None or document.Name != doc_name:
        return []
    collapsed = []
    for name in names:
        assembly = document.getObject(name)
        if assembly is None or not assembly_configs.exploded_target(assembly):
            continue  # already collapsed (a second edit signal, or undo)
        result = _run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=name)
        if result is None:  # refused at once (`_run` warned)
            continue
        collapsed.append(name)
        when_done(result, lambda ended, label=assembly.Label: ended is not None and FoamApp.Console.PrintMessage(
            f"[FoamCAD] {label}: exploded state collapsed to the assembled pose, "
            f"because stock Assembly tools move parts outside FoamCAD (undo restores it)\n"))
    return collapsed


class _ExplodeEditGuard:
    """Gui document observer: an exploded assembly collapses when a stock tool
    that moves its parts enters edit mode (see `exploded_for_edit`). Deferred
    one event-loop turn, so the facade transaction never nests in setEdit."""

    @staticmethod
    def _announce(assembly):
        """BUG-354: Assembly > Activate (or a double-click) changes no pixels; say so."""
        try:
            from .statusbar import say  # noqa: PLC0415

            say(
                tr("Assembly {Label} is active: the Joints tools now apply to it. Close its edit to leave it.").format(
                    Label=assembly.Label), 8000)
        except Exception:  # noqa: BLE001 - status furniture is supplementary
            pass

    def slotInEdit(self, view_object):  # noqa: N802 - FoamCAD API
        try:
            obj = getattr(view_object, "Object", None)
            if obj is None:  # AssemblyGui.ViewProviderAssembly's wrapper has no .Object
                obj = next(o for o in FoamApp.ActiveDocument.Objects
                           if getattr(o, "ViewObject", None) is view_object)
            names = [a.Name for a in assembly_configs.exploded_for_edit(obj)]
            doc_name = obj.Document.Name
        except Exception:  # noqa: BLE001 - a foreign or deleted view provider
            return
        if getattr(obj, "TypeId", "") == "Assembly::AssemblyObject":
            self._announce(obj)
        if names:
            from PySide import QtCore

            QtCore.QTimer.singleShot(0, lambda: collapse_for_edit(doc_name, names))


_EDIT_GUARD = []


def install_explode_edit_guard():  # pragma: no cover - GUI
    if not _EDIT_GUARD:
        import FoamGui

        _EDIT_GUARD.append(_ExplodeEditGuard())
        FoamGui.addDocumentObserver(_EDIT_GUARD[0])
    return _EDIT_GUARD[0]


COMMANDS = {
    "FoamCAD_AssemblyConfigSave": AssemblyConfigSave,
    "FoamCAD_AssemblyConfigApply": AssemblyConfigApply,
    "FoamCAD_AssemblyConfigDelete": AssemblyConfigDelete,
    "FoamCAD_AssemblyExplode": AssemblyExplode,
}
