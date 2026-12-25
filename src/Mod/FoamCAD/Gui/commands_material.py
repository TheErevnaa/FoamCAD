# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Material tab (PLAN-034 R4b, D8): FoamCAD's own material library in the GUI.

Library browses and searches the solids and fluids, each value with its source. Assign gives the selected
bodies a material (CAD.MATERIAL.SET: name, library id and density on the part, one undo step). Domain Fluid
records the fluid of the flow domain for the FoamMesh / FoamFlow hand-off (CAD.MATERIAL.FLUID.SET). User
Material adds or edits a material in the user's own folder (user data ``materials/``; never the shipped
library). The texts and the search are ``foamcad.cad.material_library``'s; nothing here holds material data.
Discovered by ``Gui.commands.discover_family_commands``.
"""

from __future__ import annotations

from types import SimpleNamespace

import FoamApp
import FoamGui

from foamcad.cad import material_library, material_names

try:
    from .commands_display import _DisplayCommand, _invoke_then, selected_objects
    from .statusbar import notify, user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from commands_display import _DisplayCommand, _invoke_then, selected_objects  # type: ignore[no-redef]
    from statusbar import notify, user_error, user_message  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr, trn  # type: ignore[no-redef]

#: Rows a list shows at once; the search narrows the rest.
LIST_ROWS = 300
KIND_CHOICES = {"All": None, "Solids": "solid", "Fluids": "fluid"}
NEW_MATERIAL = "New material"


def _report_mapping(summary, text):  # pragma: no cover - application integration
    """An opened file's earlier material names were mapped, or its element names computed again (BUG-5054): the Report
    view has every line, the status bar the first."""
    FoamApp.Console.PrintWarning("".join(kernel_words(line) for line in text.splitlines(keepends=True)))
    notify("[FoamCAD] %s" % kernel_words(summary), "warning")


material_names.REPORTER[0] = _report_mapping


def _hide_store(doc):  # pragma: no cover - application integration
    store = doc.getObject(material_names.STORE_OBJECT)
    view = getattr(store, "ViewObject", None)
    if view is not None and view.ShowInTree:
        view.ShowInTree = False


class _StoreObserver:  # pragma: no cover - application integration
    """BUG-4716: the domain fluid's store object never shows in the model tree. The operation that makes it
    runs in a worker process, where the object has no view object to hide; here it is hidden whenever it
    appears in a document: made by the operation, brought back by Redo, or read from a file."""

    def slotCreatedObject(self, obj):  # noqa: N802 - observer API
        if getattr(obj, "Name", "") != material_names.STORE_OBJECT:
            return
        from PySide import QtCore  # noqa: PLC0415

        from .scene_fx import nodes  # noqa: PLC0415

        name = obj.Document.Name  # once the view object exists, and the file (if any) has been read
        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, _hide_store))


_STORE_OBSERVER = _StoreObserver()
FoamApp.addDocumentObserver(_STORE_OBSERVER)


def _refused(message):
    return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=message, artifacts=())


def _done(message):
    return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, message=message, artifacts=(),
                           warnings=())


def _dock():  # pragma: no cover - GUI
    from PySide import QtWidgets  # noqa: PLC0415

    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")


def _set_text(box, text):  # pragma: no cover - GUI
    """Fill a text field as a typed edit does (preview, pending value, error line)."""
    box.setText(text)  # i18n-ok: the field's value
    box.textEdited.emit(box.text())


def _browser(state, field, kinds, current=""):  # pragma: no cover - GUI
    """``header(body)`` of a panel that picks a library material: search box, list, and the picked material's
    values with their sources. ``field`` is the text field that holds the picked id; ``kinds()`` gives the
    kind shown ("solid", "fluid" or None for both)."""
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    def header(body):
        box = QtWidgets.QWidget(body)
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        state.search = QtWidgets.QLineEdit(box)
        state.search.setObjectName("FoamCADMaterialSearch")
        state.search.setPlaceholderText(tr("Search by name, id or class (steel, r134a, polymer...)"))
        state.search.setClearButtonEnabled(True)
        layout.addWidget(state.search)
        state.list = QtWidgets.QListWidget(box)
        state.list.setObjectName("FoamCADMaterialList")
        state.list.setMinimumHeight(140)
        state.list.setMaximumHeight(160)  # D-B091-5
        layout.addWidget(state.list)
        state.count = QtWidgets.QLabel("", box)
        state.count.setObjectName("FoamCADMaterialCount")
        layout.addWidget(state.count)
        # D-B091-5: the values and their sources scroll in a box of their own; at full length they pushed Show,
        # Material id and the report after Done below the panel's fold
        detail_box = QtWidgets.QScrollArea(box)
        detail_box.setObjectName("FoamCADMaterialDetailBox")
        detail_box.setWidgetResizable(True)
        detail_box.setFrameShape(QtWidgets.QFrame.NoFrame)
        detail_box.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        detail_box.setMaximumHeight(84)
        state.detail = QtWidgets.QLabel("", detail_box)
        state.detail.setObjectName("FoamCADMaterialDetail")
        state.detail.setWordWrap(True)
        state.detail.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        state.detail.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        detail_box.setWidget(state.detail)
        layout.addWidget(detail_box)

        def refill(*_):
            library = material_library.library()
            found = library.search(state.search.text(), kinds())
            state.list.blockSignals(True)
            state.list.clear()
            for entry in found[:LIST_ROWS]:
                item = QtWidgets.QListWidgetItem(material_library.row_text(entry))  # i18n-ok: material data
                item.setData(QtCore.Qt.UserRole, entry.id)
                item.setToolTip("\n".join(material_library.detail_lines(entry)))  # i18n-ok: material data
                state.list.addItem(item)
            state.list.blockSignals(False)
            shown = min(len(found), LIST_ROWS)
            state.count.setText(
                tr("{shown} of {found} materials shown; type to narrow the list.").format(shown=shown,
                                                                                         found=len(found))
                # D-B091-2: one match read "1 materials."
                if len(found) > shown else trn("{found} material.", "{found} materials.", len(found)).format(
                    found=len(found)))

        def show(ident):
            entry = material_library.library().get(ident)
            state.detail.setText("\n".join(material_library.detail_lines(entry)) if entry is not None
                                 else "")  # i18n-ok: material data

        def picked(item, _previous=None):
            if item is None:
                return
            ident = item.data(QtCore.Qt.UserRole)
            show(ident)
            dock = _dock()
            if dock is not None and field in dock._foamcad_fields:
                _set_text(dock._foamcad_fields[field][0], ident)

        state.refill, state.show = refill, show
        state.search.textChanged.connect(refill)
        state.list.currentItemChanged.connect(picked)
        state.list.itemClicked.connect(picked)
        refill()
        show(current)
        return box

    return header


def _bind(dock, state, field, kind_field=None):  # pragma: no cover - GUI
    """After the form is up: the id field shows the values of what is typed into it, and the Show choice
    refills the list."""
    if dock is None:
        return
    dock._foamcad_material_state = state
    enter = getattr(dock, "_foamcad_enter", None)
    if enter is not None:  # D-B091-1/-7: Enter (or a double click) on a list row applies, as the prompt says
        from PySide import QtCore  # noqa: PLC0415
        state.list.itemActivated.connect(lambda *_: QtCore.QTimer.singleShot(0, enter))
    widgets = dock._foamcad_fields
    widgets[field][0].textChanged.connect(lambda text: state.show(str(text).strip()))
    if kind_field and kind_field in widgets:
        widgets[kind_field][0].currentIndexChanged.connect(state.refill)
        state.refill()
    from PySide import QtCore as _QtCore  # noqa: PLC0415
    _QtCore.QTimer.singleShot(0, lambda: _show_report(dock, widgets[field][0]))


def _show_report(dock, box):  # pragma: no cover - GUI
    """D-B091-5: the panel's report line (what Done applied, when the tool stays open) and the id box in view."""
    from PySide import QtWidgets  # noqa: PLC0415

    status = getattr(dock, "_foamcad_status", None)
    if status is None:
        return
    try:
        for scroll in dock.findChildren(QtWidgets.QScrollArea):
            inner = scroll.widget()
            if inner is not None and inner.isAncestorOf(status):
                scroll.ensureWidgetVisible(status, 0, 8)
                scroll.ensureWidgetVisible(box, 0, 8)
                return
    except RuntimeError:  # the form was retired in the meantime
        pass


def _kind_of(state, default):  # pragma: no cover - GUI
    dock = _dock()
    pair = getattr(dock, "_foamcad_fields", {}).get("kind") if dock is not None else None
    return KIND_CHOICES.get(pair[0].currentText(), default) if pair is not None else default


def open_library():  # pragma: no cover - GUI
    from .options_host import OptionField, show_options  # noqa: PLC0415

    state = SimpleNamespace()
    fields = (
        OptionField("kind", "Show", "choice", "All", choices=tuple(KIND_CHOICES),
                    help="List solids, fluids or both"),
        OptionField("id", "Material id", "text", "", remember=False,
                    help="The library id of the material shown; click a row or type an id"),
    )

    def apply(values):
        ident = str(values.get("id") or "").strip()
        if not ident:
            return _refused(tr("Click a material in the list first."))

        def then(result):
            if result is None or not result.succeeded:
                return
            entry = material_library.library().get(ident)
            if entry is not None:
                user_message("".join("[FoamCAD] %s\n" % line for line in material_library.detail_lines(entry)))

        return _invoke_then("CAD.MATERIAL.LIST", then, id=ident)

    dock = show_options(
        "MaterialLibrary", "Material Library", fields, apply,
        header=_browser(state, "id", lambda: _kind_of(state, None)),
        instructions=(tr("Search the library and click a material to read its values, each with its source. Fluid "
                      "values are at 20 °C and 1 atm; a solid's density is its source's design value. Done writes "
                      "the shown material's values to the Report view; nothing in the model changes. Esc closes.")),
        prompt=tr("Search, click a material to read its values; Esc closes."))
    _bind(dock, state, "id", "kind")
    return dock


def open_assign(objects):  # pragma: no cover - GUI
    from .options_host import OptionField, show_options  # noqa: PLC0415
    from foamcad.cad.assembly_scale import definition  # noqa: PLC0415
    from foamcad.cad.part_properties import part_properties  # noqa: PLC0415

    names = [obj.Name for obj in objects]
    part = definition(objects[0]) or objects[0]
    current = part_properties(getattr(part, "getLinkedObject", lambda *_: part)(True))["material_id"]
    state = SimpleNamespace()
    fields = (
        OptionField("kind", "Show", "choice", "Solids", choices=tuple(KIND_CHOICES),
                    help="List solids, fluids or both"),
        OptionField("material", "Material id", "text", current, remember=False,
                    help="The library id given to the selected bodies; click a row or type an id"),
        OptionField("apply_appearance", "Show the library colour", "bool", False,
                    help="Also colour the bodies with the material's library colour (when it has one)"),
    )

    def apply(values):
        ident = str(values.get("material") or "").strip()
        if not ident:
            return _refused(tr("Click a material in the list first."))

        def then(result):
            if result is None or not result.succeeded:
                return
            for artifact in result.artifacts:
                if artifact.kind != "material":
                    continue
                payload = artifact.payload
                for row in payload.get("parts", ()):
                    mass = row.get("mass_kg")
                    user_message("[FoamCAD] %s: %s [%s], %s%s\n" % (  # i18n-ok: material data
                        row["part"], payload["material"], payload["id"], payload["density_text"],
                        ", mass %.6g kg" % mass if mass is not None else ""))

        params = {"objects": list(names), "material": ident}
        if values.get("apply_appearance"):
            params["apply_appearance"] = True
        return _invoke_then("CAD.MATERIAL.SET", then, **params)

    dock = show_options(
        "MaterialAssign", "Assign Material", fields, apply,
        header=_browser(state, "material", lambda: _kind_of(state, "solid"), current),
        instructions=(tr("Click a material: the selected bodies get its name, library id and density (one undo "
                      "step), which the BOM, the mass figures and the FoamMesh hand-off then read. The density "
                      "and its source show under the list. Enter or Done assigns; Esc closes.")),
        prompt=tr("Click a material for the selected bodies, then Enter."))
    _bind(dock, state, "material", "kind")
    return dock


def open_fluid(document):  # pragma: no cover - GUI
    from .options_host import OptionField, show_options  # noqa: PLC0415

    current = material_names.domain_fluid(document)
    state = SimpleNamespace()
    fields = (
        OptionField("fluid", "Domain fluid id", "text", current, remember=False,
                    help="The library id of the fluid in the flow domain; click a row or type an id. "
                         "Empty or 'none' clears it"),
    )

    def apply(values):
        ident = str(values.get("fluid") or "").strip()

        def then(result):
            if result is None or not result.succeeded:
                return
            for artifact in result.artifacts:
                if artifact.kind == "domain_fluid":
                    payload = artifact.payload
                    user_message(tr("[FoamCAD] Domain fluid: {fluid}\n").format(
                        fluid="%s, %s" % (payload["fluid"], payload["density_text"]) if payload["fluid"]
                        else tr("none")))

        return _invoke_then("CAD.MATERIAL.FLUID.SET", then, fluid=ident or "none")

    dock = show_options(
        "MaterialFluid", "Domain Fluid", fields, apply,
        header=_browser(state, "fluid", lambda: "fluid", current),
        instructions=(tr("Click the fluid of the flow domain. Its library id is kept in the document (one undo "
                      "step) and written into the FoamMesh hand-off, where a fluid region with no material of "
                      "its own reads it; FoamMesh and FoamFlow look the fluid up by that id. Values shown are at "
                      "20 °C and 1 atm. Enter or Done records it; an empty id clears it; Esc closes.")),
        prompt=tr("Click the fluid of the flow domain, then Enter."))
    _bind(dock, state, "fluid")
    return dock


def user_materials():
    """The user's own materials, in label order."""
    return sorted((e for e in material_library.library().entries if e.user), key=lambda e: e.label.casefold())


def user_record(values) -> dict:
    """The user-material record of the User Material form's values (MaterialError when they cannot be kept)."""
    fluid = {key: float(values.get(name) or 0.0) or None
             for key, name in (("mu", "viscosity"), ("cp", "specific_heat"), ("kappa", "conductivity"))}
    kind = "fluid" if values.get("kind") == "Fluid" else "solid"
    return material_library.user_material_record(
        values.get("name"), kind, float(values.get("density") or 0.0), values.get("source"),
        fluid=fluid if kind == "fluid" else None)


def open_user():  # pragma: no cover - GUI
    from .options_host import OptionField, _set_raw, show_options  # noqa: PLC0415

    folder = material_library.default_user_folder()
    known = {entry.label: entry for entry in user_materials()}
    fields = (
        OptionField("edit", "Material", "choice", NEW_MATERIAL, choices=(NEW_MATERIAL, *known), remember=False,
                    help="A new material, or one of yours to change"),
        OptionField("name", "Name", "text", "", remember=False,
                    help="The material's name; its id is made from it and starts with user., so it never replaces a library material"),
        OptionField("kind", "Kind", "choice", "Solid", choices=("Solid", "Fluid"), remember=False),
        OptionField("density", "Density (kg/m³)", "number", 0.0, minimum=0.0, maximum=1.0e5, remember=False,
                    help="Density in kg/m³; a fluid's at 20 °C and 1 atm"),
        OptionField("source", "Source of the values", "text", "", remember=False,
                    help="Where the values come from (a data sheet, a standard, a measurement); shown with "
                         "the material everywhere"),
        OptionField("viscosity", "Dynamic viscosity (Pa·s)", "number", 0.0, minimum=0.0, maximum=1.0e6,
                    remember=False, group="Fluid values", help="A fluid's dynamic viscosity; 0 leaves it out"),
        OptionField("specific_heat", "Specific heat (J/(kg·K))", "number", 0.0, minimum=0.0, maximum=1.0e6,
                    remember=False, group="Fluid values", help="A fluid's specific heat; 0 leaves it out"),
        OptionField("conductivity", "Thermal conductivity (W/(m·K))", "number", 0.0, minimum=0.0,
                    maximum=1.0e5, remember=False, group="Fluid values",
                    help="A fluid's thermal conductivity; 0 leaves it out"),
    )
    by_name = {field.name: field for field in fields}

    def saved(ident, path):
        library = material_library.library()
        entry = library.get(ident)
        text = tr("Saved {ident} in {path}.").format(ident=ident, path=str(path))
        user_message("[FoamCAD] %s %s\n" % (text, entry.density_text() if entry is not None else ""))
        for note in library.notes:
            user_message("[FoamCAD] %s\n" % note)
        note = material_library.name_note(entry)
        if note and FoamApp.ActiveDocument is None:  # with a document the operation's warning says it
            user_message("[FoamCAD] %s\n" % kernel_words(note))
        return text

    def apply(values):
        try:
            record = user_record(values)  # the form's own refusals, before anything runs
            edited = known.get(str(values.get("edit") or ""))  # F-10-10: a new name renames the one picked
            if FoamApp.ActiveDocument is None:  # no document, so no facade session: the operation's two calls
                path = material_library.save_user_material(folder, record, edited.id if edited else None)
                return _done(saved(record["id"], path))
        except (material_library.MaterialError, OSError, ValueError) as exc:
            return _refused(str(exc))
        fluid = record.get("fluid") or {}
        params = {name: fluid[key] for key, name in (("mu", "viscosity"), ("cp", "specific_heat"),
                                                     ("kappa", "conductivity")) if key in fluid}

        def then(result):
            if result is None or not result.succeeded:
                return
            for artifact in result.artifacts:
                if artifact.kind == "user_material":
                    saved(artifact.payload["id"], artifact.payload["path"])

        return _invoke_then("CAD.MATERIAL.USER.SET", then, name=record["name"], density=record["density"]["value"],
                            kind="fluid" if "fluid" in record else "solid",
                            source=str(values.get("source") or ""), **({"id": edited.id} if edited else {}), **params)

    def header(body):
        from PySide import QtCore, QtWidgets  # noqa: PLC0415

        label = QtWidgets.QLabel(
            tr("Your materials are kept in {folder}").format(folder=str(folder) if folder else "?"), body)
        label.setObjectName("FoamCADMaterialUserFolder")
        label.setWordWrap(True)
        label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        return label

    dock = show_options(
        "MaterialUser", "User Material", fields, apply, header=header,
        instructions=(tr("Add a material of your own, or pick one of yours to change it. It is saved as a file in "
                      "your user data folder (never in the shipped library), listed with the library's "
                      "materials under an id that starts with user., and its values are yours: give their source. "
                      "Enter or Done saves; Esc closes.")),
        prompt=tr("Type the material's name, density and source, then Enter."), auto_apply=False)
    if dock is None:
        return None
    widgets = dock._foamcad_fields

    def fill(*_):
        entry = known.get(widgets["edit"][0].currentText())
        if entry is None:
            return
        fluid = entry.fluid or {}
        for name, raw in (("name", entry.name), ("kind", "Solid" if entry.kind == "solid" else "Fluid"),
                          ("density", (float(entry.density_kg_m3 or 0.0), None)), ("source", entry.citation),
                          ("viscosity", (float(fluid.get("mu") or 0.0), None)),
                          ("specific_heat", (float(fluid.get("cp") or 0.0), None)),
                          ("conductivity", (float(fluid.get("kappa") or 0.0), None))):
            _set_raw(by_name[name], widgets[name], raw)

    widgets["edit"][0].currentIndexChanged.connect(fill)
    return dock


class _MaterialCommand(_DisplayCommand):
    """A Material tab command that needs a document, not a selection."""

    needs = "open a document first"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None


class MaterialLibrary(_MaterialCommand):
    menu_text = "Material Library"
    tool_tip = ("Browse and search FoamCAD's material library: solids and fluids, each value with its source "
                "(fluid values at 20 °C and 1 atm)")
    icon_key = "matlibrary"
    operation_id = "CAD.MATERIAL.LIST"

    def Activated(self):  # noqa: N802 - FoamCAD API
        open_library()


class MaterialAssign(_DisplayCommand):
    menu_text = "Assign Material"
    tool_tip = ("Give the selected bodies a material of the library: its name, id and density, which the BOM, "
                "the mass figures and the FoamMesh hand-off read")
    icon_key = "matassign"
    operation_id = "CAD.MATERIAL.SET"
    needs = "select the bodies to give a material first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        objects = selected_objects()
        if FoamApp.ActiveDocument is None or not objects:
            user_error(tr("[FoamCAD] Assign Material: select the bodies to give a material first\n"))
            return
        open_assign(objects)


class MaterialFluid(_MaterialCommand):
    menu_text = "Domain Fluid"
    tool_tip = ("Record the fluid of the flow domain: its library id goes into the FoamMesh / FoamFlow "
                "hand-off")
    icon_key = "matfluid"
    operation_id = "CAD.MATERIAL.FLUID.SET"

    def Activated(self):  # noqa: N802 - FoamCAD API
        if FoamApp.ActiveDocument is not None:
            open_fluid(FoamApp.ActiveDocument)


class MaterialUser(_MaterialCommand):
    menu_text = "User Material"
    tool_tip = ("Add a material of your own, or change one, in your user data folder; the shipped library is "
                "never changed")
    icon_key = "matuser"
    operation_id = "CAD.MATERIAL.USER.SET"
    needs = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return True

    def Activated(self):  # noqa: N802 - FoamCAD API
        open_user()


COMMANDS = {
    "FoamCAD_MaterialLibrary": MaterialLibrary,
    "FoamCAD_MaterialAssign": MaterialAssign,
    "FoamCAD_MaterialFluid": MaterialFluid,
    "FoamCAD_MaterialUser": MaterialUser,
}
