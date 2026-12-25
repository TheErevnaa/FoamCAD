# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI commands for the document family (DOC.*), plus four stragglers.

The Capability Assurance Matrix declares `gui=required` for every row below,
and until now not one of them had a button. A matrix that promises a GUI which
does not exist is the 3.10 failure pointing the wrong way -- the product
understating nothing and overstating everything -- so these eleven rows get the
commands the matrix says they have:

    DOC.CREATE               DOC.REVISION.CREATE    CAD.ASSEMBLY.PLACE
    DOC.IMPORT.STEP          DOC.REVISION.COMPARE   CAD.SKETCH.CONSTRAIN
    DOC.IMPORT.IGES                                 PREP.ORIENT_FIX
    DOC.IMPORT.BREP                                 PREP.DEFEATURE.RULE
    DOC.IMPORT.STL

The last four are not document operations. They are here because they were the
only remaining gaps in their own families, and a `commands_assembly.py` holding
one button is worse organisation than one honest paragraph explaining why it is
not there.

Same rule as `commands.py`, and it is the whole reason this file is thin: 3.5
puts every workflow through the Facade, so nothing here computes geometry, reads
a CAD file, or decides what a repair should do. `invoke` is the single door.
`preview` is the same door in DRY_RUN, which the dispatcher already supports and
which 10.3 requires for rule-driven defeaturing.

Two disclosures this family owes the user, both structural rather than
decorative:

* **Format limits.** The matrix records that IGES "frequently produces open
  shells" and that STL carries "no exact geometry; tessellation only". An
  import UI that hides those hands the user a shell they believe is a solid,
  and they find out at publication. `_ImportCommand` reads the limitation off
  the matrix row -- not off a copy in this file that can drift -- and the
  import report panel states what actually arrived, in the handler's own words.

* **Units.** Nothing here scales anything, and nothing here asks the user what
  the units are, because no importer accepts a units parameter: `Part.insert`
  honours what the file declares, and STL declares nothing. A units combo box
  would be a control that does not control, which is worse than none. So the
  panel says which of those two it was, and shows the size that resulted.
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error  # type: ignore[no-redef]

from foamcad.cad import appearance_style as style
from foamcad.facade import Actor, Command, ExecutionMode, LifecycleState, Source

try:
    # `discover_family_commands` imports this module as `Gui.commands_document`
    # where the package is importable and as a bare `commands_document` where it
    # is not, so both spellings of the sibling import have to work.
    from .commands import (
        _FoamCADCommand,
        _SelectionCommand,
        invoke,
        preview as _shared_preview,
        session,
    )
except ImportError:  # pragma: no cover - depends on FoamCAD's sys.path
    from commands import (
        _FoamCADCommand,
        _SelectionCommand,
        invoke,
        preview as _shared_preview,
        session,
    )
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



def capability(operation_id: str):
    """The matrix row for `operation_id`, or None if the registry is absent.

    None is a real answer, not a failure: a session without the matrix cannot
    prove anything about a capability, and callers here fail closed on it.
    """
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    if registry is None or operation_id not in registry:
        return None
    return registry.get(operation_id)


class _MatrixDisclosingCommand(_FoamCADCommand):
    """A command whose tooltip carries its row's recorded limitations.

    `_FoamCADCommand` already appends the uncertified disclosure; this appends
    the two columns that matter to a user about to act -- `known_limitations`
    and `fallback` -- straight from the CSV. Read rather than restated, because
    a limitation copied into a Python string is a limitation that will one day
    disagree with the matrix, and the matrix is the authority (6.8).
    """

    def GetResources(self):
        resources = super().GetResources()
        row = capability(self.operation_id)
        if row is None:
            return resources

        notes = []
        if row.known_limitations:
            notes.append(tr("Known limitation: {limitation}.").format(limitation=row.known_limitations))
        if row.fallback and row.fallback != "none":
            notes.append(tr("Fallback: {fallback}.").format(fallback=row.fallback))
        if notes:
            resources["ToolTip"] = resources["ToolTip"] + "\n\n" + " ".join(notes)
        return resources


class _DisclosingSelectionCommand(_MatrixDisclosingCommand, _SelectionCommand):
    """Both mixins: the matrix disclosure and the selection guard.

    Written out rather than folded into one class because the two concerns are
    genuinely separate -- `commands.py` has selection commands that need no
    extra disclosure, and this file has disclosing commands that take no
    selection.
    """


# ------------------------------------------------------------------ preview
#
# 3.8 requires a preview for operations that modify or delete, and 10.3 names
# it outright for rule-driven defeaturing. The dispatcher implements it -- a
# DRY_RUN runs the handler inside a transaction it then aborts, so the plan is
# produced by the same code that would do the work and the document is left
# alone -- but `commands.invoke` builds an EXECUTE command and has no way to ask
# for it.
#
# So this is `invoke` with one field changed. It is deliberately not a second
# entry point: it reuses `commands.session`, so the Facade, the revision graph
# and the journal are the same ones every button already uses, and a preview
# that reached a different Facade would be previewing a different document.

_PREVIEW_COUNTER = [0]


def preview(command_id: str, **params):
    """Run a Facade command in DRY_RUN and return the plan it would execute.

    Delegates to `commands.preview`, which is now the one place the GUI reaches
    §15.2's dry run. This was written here first because `invoke` hardcoded
    EXECUTE and could not be changed from a family module; keeping the local
    copy afterwards would mean two GUI preview paths free to diverge, which is
    the second-implementation problem §3.5 exists to prevent -- at one remove.
    """
    return _shared_preview(command_id, **params)

def artifact(result, kind: str) -> dict:
    """The payload of the first artifact of `kind`, or {}."""
    if result is None:
        return {}
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


# ------------------------------------------------------- document lifecycle


class DocCreate(_MatrixDisclosingCommand):
    """DOC.CREATE (15.3).

    The handler records the document as a governed project; it does not create
    the FoamCAD document, because it is handed one. So this creates the
    document -- application state, which the GUI is allowed to own -- and then
    runs DOC.CREATE against it so the project has a revision, a journal entry
    and a software stamp from its first moment rather than from its first edit.
    """

    operation_id = "DOC.CREATE"
    menu_text = "New Project"
    tool_tip = (
        "Create a new FoamCAD project document and record its first revision"
    )

    def IsActive(self):
        """Available with no document open -- this is the command that opens one.

        The base class requires an active document, which is right for every
        other command and exactly wrong for this one: greying out "New Project"
        until a project exists is a door that only opens from the inside. The
        registry check is kept, so availability still comes from recorded
        evidence rather than from this override.
        """
        row = capability(self.operation_id)
        return row is not None and row.is_available_in_gui

    def Activated(self):  # pragma: no cover - requires a GUI session
        document = FoamApp.newDocument()  # PLAN-032 D6: no question; the name comes from the first save
        FoamApp.setActiveDocument(document.Name)
        try:
            from . import file_tab
        except ImportError:  # pragma: no cover - flat import path
            import file_tab  # type: ignore[no-redef]
        file_tab.place_in_project(document)  # owner 2026-12-12: in a project it saves into the design folder
        def created(result):
            if result is not None and result.succeeded:
                FoamApp.Console.PrintMessage(
                    "[FoamCAD] project %s created at revision %s\n"
                    % (document.Name, result.new_revision)
                )

        try:
            from .untouched import own_step
        except ImportError:  # pragma: no cover - flat import path
            from untouched import own_step  # type: ignore[no-redef]
        with own_step(document.Name):  # D-B024-3: its project record is no edit (an instant command: done here)
            invoke_then(self.operation_id, created, name=document.Label)


class RevisionCreate(_MatrixDisclosingCommand):
    """DOC.REVISION.CREATE (15.3, 16.5).

    The label is asked for rather than generated. Every command already
    branches a revision (16.5); what this command adds is a name a human chose,
    and "Revision 7" is not one -- an auto-labelled checkpoint is indexable and
    not findable, which defeats the only reason to make one explicitly.
    """

    operation_id = "DOC.REVISION.CREATE"
    menu_text = "Mark Revision"
    tool_tip = "Record a named checkpoint in this document's revision history"

    def Activated(self):  # pragma: no cover - requires a GUI session
        from .options_host import document_left  # noqa: PLC0415

        _, QtGui = _qt()
        before = FoamApp.ActiveDocument  # BUG-5047
        label, accepted = QtGui.QInputDialog.getText(
            FoamGui.getMainWindow(),
            tr("Mark revision"),
            tr("Name of this revision:"),  # M7 D-B027-2: no specification number
        )
        if not accepted or document_left(before):
            return
        text = str(label).strip()
        if not text:
            user_error(
                tr("[FoamCAD] a revision checkpoint needs a label to be worth making\n")
            )
            return
        invoke(self.operation_id, label=text)


class RevisionCompare(_MatrixDisclosingCommand):
    """DOC.REVISION.COMPARE (15.3, 16.2). Read-only.

    Opens the comparison panel rather than printing. 16.2 records inventories
    and measurements per revision so a user can see what a change did; a console
    dump of two lists side by side leaves the diff to the reader's eyes, which
    is precisely the work the read model already did.
    """

    operation_id = "DOC.REVISION.COMPARE"
    menu_text = "Compare Revisions"
    tool_tip = "Show what changed between two revisions of this document"

    def Activated(self):  # pragma: no cover - requires a GUI session
        _panels().show_revision_compare_panel()


# ------------------------------------------------------------------ import


#: Qt file-dialog filters per operation. The extensions are the handler's
#: (`foamcad.prep.handlers._IMPORT_FORMATS`) and it rejects anything else, so a
#: filter that offered more would only produce a refusal one dialog later.
_IMPORT_FILTERS = {
    "DOC.IMPORT.STEP": "STEP files (*.step *.stp)",
    "DOC.IMPORT.IGES": "IGES files (*.iges *.igs)",
    "DOC.IMPORT.BREP": "BREP files (*.brep *.brp)",
    "DOC.IMPORT.STL": "STL files (*.stl)",
    "DOC.IMPORT.OBJ": "OBJ files (*.obj)",
    "DOC.IMPORT.GLTF": "glTF files (*.glb *.gltf)",
    "DOC.IMPORT.MESH": "Mesh files (*.ply *.3mf)",
}

#: What each format says about units, and who says it. Not a policy this file
#: applies -- nothing is scaled unless the user picks a units correction in the
#: Import options (TI-D-005), and the report then says so.
#: It is the difference between "the file declared its units and the translator
#: honoured them" and "the format has no units at all", which is the whole
#: millimetre/metre question and cannot be answered from the geometry.
IMPORT_UNITS = {
    "DOC.IMPORT.STEP": (
        "STEP files declare their own unit; the translator honours it and "
        "FoamCAD applies no scaling. Check the measured size below against the "
        "part you expected; if it is wrong, import again with a Units correction "
        "in the Import options."
    ),
    "DOC.IMPORT.IGES": (
        "IGES files declare a unit in their global section; the translator "
        "honours it and FoamCAD applies no scaling. Check the measured size "
        "below."
    ),
    "DOC.IMPORT.BREP": (
        "BREP is OCCT's own format and is always in millimetres. No scaling is "
        "applied or needed."
    ),
    "DOC.IMPORT.STL": (
        "STL carries NO units. The numbers in the file were read as "
        "millimetres because something had to be assumed and millimetres is "
        "FoamCAD's internal unit. If the exporter wrote metres or inches, the "
        "model below is the wrong size and nothing downstream will notice. "
        "Check the measured size."
    ),
    "DOC.IMPORT.OBJ": (
        "OBJ carries NO units. The numbers in the file were read as millimetres because "
        "something had to be assumed and millimetres is FoamCAD's internal unit. If the exporter "
        "wrote metres or inches, the model below is the wrong size and nothing downstream will "
        "notice. Check the measured size."
    ),
    "DOC.IMPORT.GLTF": (
        "glTF is always in metres; the reader converts it to millimetres, so no "
        "correction is needed. Check the measured size below."
    ),
    "DOC.IMPORT.MESH": (
        "PLY carries NO units: its numbers were read as millimetres. A 3MF file is scaled from "
        "its declared unit (millimetres by default) to millimetres. If a PLY exporter wrote "
        "metres or inches, pick a units correction. Check the measured size below."
    ),
}


#: Import options units corrections (TI-D-005): label -> scale factor about
#: the origin. The first entry is the default and changes nothing.
_IMPORT_SCALES = {
    "None (x1)": 1.0,
    "Inches to mm (x25.4)": 25.4,
    "Metres to mm (x1000)": 1000.0,
    "Centimetres to mm (x10)": 10.0,
    "Millimetres to metres (x0.001)": 0.001,
}

#: The formats whose file carries per-face colours ImportGui can read.
_COLOURED_FORMATS = ("DOC.IMPORT.STEP", "DOC.IMPORT.IGES")


#: A mesh import is always sewn into a shell; DOC.IMPORT.* sew is refused for
#: them (BUG-264 NEW-9), so the dock offers it only for the exact formats.
_MESH_IMPORTS = ("DOC.IMPORT.STL", "DOC.IMPORT.OBJ", "DOC.IMPORT.GLTF", "DOC.IMPORT.MESH")


#: ISSUE-22: a merge makes one body, so there is no tree left to keep. BUG-2459: translated where it is used:
#: tr() of it alone (the tooltip under Merge), and tr() of the whole joined Keep-structure help (options_host).
_STRUCTURE_OFF_WITH_MERGE = ("Not available with Merge into one body: merging "  # i18n-ok: tr() where used
                             "leaves one body, so there is no assembly to keep.")


#: BUG-393: the options dock commits with Done / Cancel; there is no Apply button.
IMPORT_INSTRUCTIONS = "Choose how the file is read, then Done."
#: D-B026-2: the line the glTF panel shows; its reader already converts metres to millimetres.
GLTF_PROMPT = "glTF is in metres and is converted to mm as it is read: keep Units correction at None. Then Done."


def import_option_fields(operation_id: str) -> tuple:
    """The Import options dock's fields for one DOC.IMPORT.* row (TI-D-005)."""
    try:
        from .options_host import OptionField
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import OptionField  # type: ignore[no-redef]

    fields = [OptionField(
        "scale", "Units correction", "choice", next(iter(_IMPORT_SCALES)),
        tuple(_IMPORT_SCALES),
        help=("glTF is always in metres and is converted to millimetres when it is read; a correction "
              "scales on top of that conversion, only for a file whose exporter wrote another unit. "
              "Keep None for a normal file." if operation_id == "DOC.IMPORT.GLTF" else  # D-B026-2
              "Scale every imported shape about the origin, for a file whose "
              "numbers are not in the unit it was read in."),
    )]
    if operation_id not in _MESH_IMPORTS:
        fields.append(OptionField(
            "sew", "Sew faces into solids", "bool",
            operation_id == "DOC.IMPORT.IGES",
            help="Sew loose faces into solids where every sewn shell closes.",
        ))
    if operation_id == "DOC.IMPORT.STL":
        # D8: PREP.MESH_TO_SOLID has no other route in the GUI.
        fields.append(OptionField(
            "to_solid", "Convert to solid (repair holes)", "bool", False,
            help="Repair the mesh (duplicates, small holes, orientation) and build a "
                 "solid from it, instead of a sewn shell. The result is tessellated, "
                 "not exact geometry: one face per triangle, and a mesh that is still "
                 "open is refused. The units correction does not apply.",
        ))
    if operation_id != "DOC.IMPORT.STL":  # D-B026-1: glTF holds several meshes too; an STL is one body
        fields.append(OptionField(
            "merge", "Merge into one body", "bool", False,
            help="Replace the imported objects with one body holding all of them.",
        ))
    # D-B026-1: every DOC.IMPORT.* takes prepare, the mesh imports too
    fields.append(OptionField(
        "prepare", "Prepare after import", "bool", False,
        help="Heal each imported body in the same step (sew gaps, drop tiny edges and faces) "
             "when that leaves it valid, no worse and within 0.1 mm; the import report "
             "lists what was done to each body.",
    ))
    if operation_id in _COLOURED_FORMATS:
        fields.append(OptionField(
            "structure", "Keep assembly structure", "bool", True,
            help="Group the bodies under the file's assemblies (IGES groups), "
                 "labelled with its names; repeated parts become links. "
                 + _STRUCTURE_OFF_WITH_MERGE,
        ))
    if operation_id in _COLOURED_FORMATS:
        fields.append(OptionField(
            "colours", "Keep file colours", "bool", True,
            help="Read the file's face colours and apply them to the imported bodies.",
        ))
    return tuple(fields)


def import_params(operation_id: str, values: dict) -> dict:
    """Facade parameters for the Import options values; defaults are omitted."""
    from foamcad.facade import Quantity  # noqa: PLC0415

    params = {}
    scale = _IMPORT_SCALES.get(values.get("scale"), 1.0)
    if scale != 1.0:
        params["scale"] = Quantity(scale, "")
    if "sew" in values and operation_id not in _MESH_IMPORTS:
        params["sew"] = bool(values["sew"])
    if values.get("merge"):
        params["merge"] = True
    if values.get("prepare"):
        params["prepare"] = True
    if operation_id in _COLOURED_FORMATS and not values.get("merge"):
        # STEP keeps the structure unless told not to (G1), IGES only when asked.
        if bool(values.get("structure")) != (operation_id == "DOC.IMPORT.STEP"):
            params["structure"] = bool(values.get("structure"))
    return params


def import_call(operation_id: str, path: str, values: dict) -> tuple:
    """(operation id, facade params) for the Import options values.

    "Convert to solid" sends the picked STL to PREP.MESH_TO_SOLID, which takes
    no units correction, so none is passed.
    """
    if operation_id == "DOC.IMPORT.STL" and values.get("to_solid"):
        return "PREP.MESH_TO_SOLID", {"path": path}
    return operation_id, {"path": path, **import_params(operation_id, values)}


def apply_structure_colours(doc, colours: dict) -> list:  # pragma: no cover - GUI session
    """Apply the face colours a structured STEP import read (TI-D-005).

    *colours* maps each imported body to its colour list from the file: one
    colour per face, or one colour for the whole body. Returns the names whose
    faces no longer line up with the file's (sewing split or joined them), for
    the centroid-matching pass.
    """
    unmatched = []
    for name, cols in colours.items():
        obj = doc.getObject(name) if doc is not None else None
        view = getattr(obj, "ViewObject", None)
        if obj is not None and view is not None and cols and obj.isDerivedFrom("App::Link"):
            # A link's own colour overrides its part's (ISSUE-22).
            shape = getattr(obj.getLinkedObject(True), "Shape", None)
            if len(cols) == 1:
                view.setElementColors({"Face": tuple(cols[0])})
            elif shape is not None and len(cols) == len(shape.Faces):
                view.setElementColors({"Face%d" % (i + 1): tuple(c) for i, c in enumerate(cols)})
            continue
        if obj is None or view is None or not _has_face_colours(view) or not cols:
            continue
        faces = len(obj.Shape.Faces)
        if len(cols) == faces:
            style.apply_face_colours(view, [tuple(c) for c in cols])
        elif len(cols) == 1:
            style.apply_face_colours(view, [tuple(cols[0])] * faces)
        else:
            unmatched.append(name)
    return unmatched


def apply_edge_colours(doc, colours: dict) -> int:  # pragma: no cover - GUI session
    """Colour the imported bodies' edges as the file colours them (ISSUE-22).

    *colours* maps each body to one colour per edge (`FileEdgeColours`). Links
    show their part's edges, so only bodies are coloured. Returns the count.
    """
    coloured = 0
    for name, cols in colours.items():
        obj = doc.getObject(name) if doc is not None else None
        view = getattr(obj, "ViewObject", None)
        if (obj is None or view is None or not hasattr(view, "LineColorArray")
                or len(cols) != len(obj.Shape.Edges)):
            continue
        view.LineColorArray = [tuple(c) for c in cols]
        coloured += 1
    return coloured


def _face_key(face, scale: float = 1.0) -> tuple:
    """A face's identity across two reads of one file: centroid and area."""
    c = face.CenterOfMass
    return (round(c.x * scale, 3), round(c.y * scale, 3), round(c.z * scale, 3),
            round(face.Area * scale * scale, 2))


def _has_face_colours(view) -> bool:
    """Per-face colour lives in DiffuseColor, or ShapeAppearance in upstream 1.1 (BUG-1290)."""
    return hasattr(view, "DiffuseColor") or hasattr(view, "ShapeAppearance")


def match_face_colours(keys: list, colours: dict):
    """Per-face colours for faces with these keys, or None when none matched.

    Faces the file gave no colour keep the first matched colour, so a body is
    never left half-coloured by the default grey.
    """
    found = [colours.get(key) for key in keys]
    known = [colour for colour in found if colour is not None]
    if not known:
        return None
    return [colour if colour is not None else known[0] for colour in found]


def apply_file_colours(doc, path: str, names: list, scale: float = 1.0) -> int:  # pragma: no cover - GUI session
    """Colour the imported bodies' faces as the file colours them (TI-D-005).

    The Facade import keeps its `Part.insert` objects, which carry no colour.
    The file is read a second time through ImportGui into a hidden scratch
    document; each face's colour there is matched to our faces by centroid and
    area. Colour is view state, not model state, so it does not go through the
    Facade and makes no revision. Returns the number of bodies coloured.
    """
    try:
        from .statusbar import user_warning
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from statusbar import user_warning  # type: ignore[no-redef]
    colours = {}
    scratch = None
    try:
        import ImportGui  # noqa: PLC0415

        scratch = FoamApp.newDocument("FoamCADImportColours", hidden=True, temp=True)
        ImportGui.insert(str(path), scratch.Name, merge=False, useLinkGroup=False, mode=0)
        for obj in scratch.Objects:
            shape = getattr(obj, "Shape", None)
            view = getattr(obj, "ViewObject", None)
            if shape is None or shape.isNull() or view is None:
                continue
            shape = shape.copy()
            shape.Placement = obj.getGlobalPlacement()
            per_face = style.face_colours(view)
            if len(per_face) == 1:
                per_face = per_face * len(shape.Faces)
            if len(per_face) != len(shape.Faces):
                continue
            for face, colour in zip(shape.Faces, per_face):
                colours[_face_key(face, scale)] = tuple(colour)
    except Exception as exc:  # noqa: BLE001 - colour is supplementary to the import
        user_warning(tr("[FoamCAD] Import: the file's colours could not be read (%s)\n") % kernel_words(exc))
        return 0
    finally:
        if scratch is not None:
            FoamApp.closeDocument(scratch.Name)
        if doc is not None and doc.Name in FoamApp.listDocuments():
            FoamApp.setActiveDocument(doc.Name)
    coloured = 0
    for name in names:
        obj = doc.getObject(name) if doc is not None else None
        view = getattr(obj, "ViewObject", None)
        if obj is None or view is None or not _has_face_colours(view):
            continue
        matched = match_face_colours([_face_key(f) for f in obj.Shape.Faces], colours)
        if matched is not None:
            style.apply_face_colours(view, matched)
            coloured += 1
    if names and colours and not coloured:
        user_warning(tr("[FoamCAD] Import: the file's colours did not match the imported faces\n"))
    return coloured


def link_to_solid_and_scale(dock) -> None:  # pragma: no cover - GUI session
    """Disable "Units correction" and "Prepare after import" (BUG-4798) while "Convert to solid" is on: `import_call`
    sends neither."""
    fields = getattr(dock, "_foamcad_fields", {})
    if "to_solid" not in fields or "scale" not in fields:
        return
    to_solid = fields["to_solid"][0]
    others = [(fields[name][0], fields[name][0].toolTip()) for name in ("scale", "prepare") if name in fields]

    def update(converting):
        for widget, help_text in others:
            widget.setEnabled(not converting)
            widget.setToolTip(tr("Not available with Convert to solid.") if converting else help_text)

    to_solid.toggled.connect(update)
    update(to_solid.isChecked())


def link_merge_and_structure(dock) -> None:  # pragma: no cover - GUI session
    """Disable "Keep assembly structure" while "Merge into one body" is on (ISSUE-22)."""
    fields = getattr(dock, "_foamcad_fields", {})
    if "merge" not in fields or "structure" not in fields:
        return
    merge, structure = fields["merge"][0], fields["structure"][0]
    help_text = structure.toolTip()

    def update(merging):
        structure.setEnabled(not merging)
        structure.setToolTip(tr(_STRUCTURE_OFF_WITH_MERGE) if merging else help_text)

    merge.toggled.connect(update)
    update(merge.isChecked())


def import_document_name(path) -> str:
    """A6-25: the document an import opens when none is open, named after the file."""
    return os.path.splitext(os.path.basename(str(path)))[0] or "Unnamed"


class _ImportCommand(_MatrixDisclosingCommand):
    """One DOC.IMPORT.* row.

    The GUI's whole job is choosing the file. It does not sniff the format, does
    not read a byte of geometry, and does not heal anything: 8.2 makes the
    healing proposal an offer the importer records, and an import that quietly
    repaired what it read would be the most silent modification in the product.
    """

    def IsActive(self):
        # A6-25: an import needs no open document; with none, it opens one named after the file
        # (as dropping a file on the window does, open_router).
        if FoamApp.ActiveDocument is not None:
            return super().IsActive()
        registry = getattr(FoamApp, "__foamcad_capabilities__", None)
        return bool(registry is not None and self.operation_id in registry
                    and registry.get(self.operation_id).is_available_in_gui)

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .options_host import file_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        path = file_dialog("open", FoamGui.getMainWindow(), tr(self.menu_text), _IMPORT_FILTERS[self.operation_id],
                           key="cad")
        if not path:
            return
        if FoamApp.ActiveDocument is None:
            FoamApp.newDocument(import_document_name(path))
        # TI-D-005: the file is chosen; the Import options say how to read it.
        try:
            from .options_host import show_options
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import show_options  # type: ignore[no-redef]
        dock = show_options(
            "Import",
            "%s: %s" % (tr(self.menu_text), os.path.basename(str(path))),
            import_option_fields(self.operation_id),
            lambda values: self._import(str(path), values),
            instructions=tr(IMPORT_INSTRUCTIONS),
            prompt=tr(GLTF_PROMPT if self.operation_id == "DOC.IMPORT.GLTF" else
                      "Choose how the file is read, then Done."),
        )
        link_merge_and_structure(dock)
        link_to_solid_and_scale(dock)

    def _import(self, path, values):  # pragma: no cover - requires a GUI session
        operation_id, params = import_call(self.operation_id, path, values)
        if operation_id != self.operation_id:
            return invoke(operation_id, **params)  # a solid conversion has no import report or file colours

        def imported(result):
            _panels().show_import_report(self.operation_id, path, result)
            if result is not None and (result.succeeded or result.needs_review):
                # BUG-2760 (L7 R-001): every import ends with the model in view, once its meshes are drawn
                from .native_calls import frame

                frame(FoamApp.ActiveDocument.Name, always=True)
            if values.get("colours") and result is not None and (result.succeeded or result.needs_review):
                report = artifact(result, "import_report")
                names = list(report.get("objects", []))
                apply_edge_colours(FoamApp.ActiveDocument, report.get("edge_colours", {}))
                if "colours" in report:
                    # The structured read already carries the file's colours.
                    names = apply_structure_colours(FoamApp.ActiveDocument, report["colours"])
                    if not names:
                        return
                scale = _IMPORT_SCALES.get(values.get("scale"), 1.0)
                doc = FoamApp.ActiveDocument
                # After the options dock has finished with this Apply: the colour
                # pass briefly opens a hidden scratch document.
                _qt()[0].QTimer.singleShot(0, lambda: apply_file_colours(doc, path, names, scale))

        return invoke_then(operation_id, imported, **params)


class ImportStep(_ImportCommand):
    operation_id = "DOC.IMPORT.STEP"
    menu_text = "Import STEP"
    tool_tip = "Import a STEP file, then report what arrived and at what size"


class ImportIges(_ImportCommand):
    operation_id = "DOC.IMPORT.IGES"
    menu_text = "Import IGES"
    tool_tip = (
        "Import an IGES file. IGES carries surfaces rather than solids, so the "
        "report states whether what arrived is closed"
    )


class ImportBrep(_ImportCommand):
    operation_id = "DOC.IMPORT.BREP"
    menu_text = "Import BREP"
    tool_tip = "Import an OCCT BREP file"


class ImportStl(_ImportCommand):
    operation_id = "DOC.IMPORT.STL"
    menu_text = "Import STL"
    tool_tip = (
        "Import an STL mesh. STL is tessellation, not exact geometry: the "
        "result is a sewn shell and cannot be the basis of a published package"
    )


class ImportObj(_ImportCommand):
    operation_id = "DOC.IMPORT.OBJ"
    menu_text = "Import OBJ"
    tool_tip = (
        "Import an OBJ mesh as a sewn shell. OBJ is tessellation, not exact geometry, and cannot "
        "be the basis of a published package. To repair a mesh into a solid use Repair > "
        "Advanced > Mesh to Solid."
    )


class ImportGltf(_ImportCommand):
    operation_id = "DOC.IMPORT.GLTF"
    menu_text = "Import glTF"
    tool_tip = (
        "Import a glTF (.glb/.gltf) mesh, one body per mesh node. glTF is "
        "tessellation, not exact geometry, and cannot be the basis of a published package"
    )


class ImportMesh(_ImportCommand):
    """BUG-3752: PLY and 3MF meshes (scans, 3D-print files) as a sewn shell."""
    operation_id = "DOC.IMPORT.MESH"
    menu_text = "Import PLY / 3MF"
    tool_tip = (
        "Import a PLY or 3MF mesh as a sewn shell. A mesh is tessellation, not exact geometry, "
        "and cannot be the basis of a published package. To repair it into a solid use Repair > "
        "Advanced > Mesh to Solid."
    )


# --------------------------------------------------------------- stragglers


class AssemblyPlace(_MatrixDisclosingCommand):
    """CAD.ASSEMBLY.PLACE (6.6).

    A panel rather than a button with defaults. Placement is the one operation
    where a default is never a starting point -- moving a component to (10, 10,
    10) because that is what the toolbar does is not a first approximation of
    anywhere.
    """

    operation_id = "CAD.ASSEMBLY.PLACE"
    menu_text = "Place Component"
    tool_tip = "Position the selected component by exact coordinates and rotation"

    def Activated(self):  # pragma: no cover - requires a GUI session
        _panels().show_assembly_place_panel()


class SketchConstrain(_MatrixDisclosingCommand):
    """CAD.SKETCH.CONSTRAIN.

    The handler builds a fully-constrained rectangle and warns when it is not
    fully constrained afterwards. Both halves reach the user: the dimensions are
    entered exactly in the panel, and the warning arrives through `invoke`'s
    report like any other.
    """

    operation_id = "CAD.SKETCH.CONSTRAIN"
    menu_text = "Sized Rectangle"
    tool_tip = "Create a fully-constrained rectangular sketch profile"

    def GetResources(self):
        resources = super().GetResources()
        # TI-C-012: usable while a sketch is in edit, where it fills that
        # (empty) sketch instead of creating a new one.
        resources["CmdType"] = "ForEdit"
        return resources

    def Activated(self):  # pragma: no cover - requires a GUI session
        # BUG-2744: the options host form (every key, live preview, Esc closes), not the old dock
        from .sketch_tools import show_sized_rectangle

        show_sized_rectangle()


class OrientFix(_DisclosingSelectionCommand):
    """PREP.ORIENT_FIX (9.2). Modifies.

    The row is `semantic_impact: modifies`, so 3.8 forbids doing it silently --
    but the honest disclosure here is narrower than it looks, and overstating it
    would be its own defect. Orientation carries no geometry: `_orient_shape`
    repairs per-face orientation and reverses a boundary that consistently
    encloses a negative volume, and not one point moves. The handler declares
    STRUCTURAL_ONLY with a zero deviation budget for exactly that reason.

    So the confirmation is built from a real DRY_RUN of the operation rather
    than from a sentence written here. The user sees the operation record the
    run produced -- the deviation, the face count, the volume before and after
    -- and confirms that, which is the only version of this confirmation that
    cannot become a lie.

    BUG-2625: the dry run and the commit ran on the GUI thread (a modal question
    between them), and on a 2000-face body the GUI never came back. Now it is a
    tool like the other repairs: the dry run is the tool's background preview
    (its record replaces the status text when it lands, a refusal blocks Enter),
    Enter commits one undo step on a worker, Esc cancels either.
    """

    operation_id = "PREP.ORIENT_FIX"
    menu_text = "Fix Orientation"
    tool_tip = (
        "Reverse inward-facing solids and repair inconsistent face normals. "
        "Structural only: no point moves"
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        selection = self._selected()
        if not selection:
            return None
        target = selection[0].Name
        from .options_host import show_options
        from . import surface_keys_params as kp  # BUG-2777: name (Advanced)

        def landed(outcome):
            if dock is not None and getattr(outcome, "status", None) is LifecycleState.PLANNED:
                dock._foamcad_status.setText(
                    "%s\n\n%s" % (describe_operation_record(artifact(outcome, "operation_record")),
                                   tr("Enter applies this to %s; the original stays in the document, hidden. "
                                      "Esc cancels.") % target))

        dock = show_options(
            "OrientFix", self.menu_text, kp.option_fields(self.operation_id),
            lambda values: invoke(self.operation_id, target=target, **kp.params(self.operation_id, values)),
            preview=lambda values: preview(self.operation_id, target=target, **kp.params(self.operation_id, values)),
            instructions=tr("Checks the orientation of %s in the background and shows what would change. Enter "
            "applies it as one undo step; Esc cancels.") % target,
            prompt=tr("Check what would change, then Enter."),
        )
        if dock is not None:
            dock._foamcad_preview_done = landed
        return dock


class DefeatureRule(_MatrixDisclosingCommand):
    """PREP.DEFEATURE.RULE (10.2, 10.3). Deletes and modifies.

    The panel exists because of one sentence in 10.3: automatic defeaturing must
    "report failures individually rather than failing the complete batch without
    explanation". The handler already does that -- it emits a `defeature_plan`
    naming each rule, its threshold and the faces it matched, and its failure
    message carries the per-rule match counts -- and a button that ran it and
    printed "failed" would throw all of that away on the way to the user.
    """

    operation_id = "PREP.DEFEATURE.RULE"
    menu_text = "Defeature"
    tool_tip = (
        "Remove rounds, holes, chamfers, steps, bosses, protrusions, logos and thin faces by size rule; "
        "live face count, preview first: this deletes geometry"
    )

    def Activated(self):  # pragma: no cover - requires a GUI session
        _panels().show_defeature_rule_panel()


def describe_operation_record(payload: dict) -> str:
    """Render a 9.3 operation record as the sentences a user can act on.

    Kept here rather than in the panel because two callers need it and neither
    of them should be the one that owns it. It renders; it decides nothing --
    every number in it was measured behind the Facade.
    """
    if not payload:
        return tr("The operation produced no record to preview.")

    topology = payload.get("topology", {}) or {}
    faces = topology.get("faces", ["?", "?"])
    solids = topology.get("solids", ["?", "?"])
    tolerance = payload.get("tolerance", {}) or {}
    lines = [
        tr("Operation: %s") % payload.get("operation", "?"),
        tr("Entities: %s") % ", ".join(payload.get("entities", []) or ["?"]),
        tr("Maximum geometric deviation: %s mm (budget %s mm, within budget: %s)")
        % (
            payload.get("max_deviation_mm", "?"),
            tolerance.get("ceiling_mm", "unbounded"),
            payload.get("within_budget", "?"),
        ),
        tr("Faces: %s -> %s    Solids: %s -> %s    (topology changed: %s)")
        % (faces[0], faces[-1], solids[0], solids[-1],
           topology.get("topology_changed", "?")),
    ]
    before = payload.get("volume_before_mm3")
    after = payload.get("volume_after_mm3")
    if before is not None or after is not None:
        lines.append(
            tr("Volume: %s -> %s mm3 (delta %s)")
            % (before, after, payload.get("volume_delta_mm3"))
        )
    deleted = payload.get("deleted") or []
    if deleted:
        lines.append(tr("Removed: %s") % ", ".join(str(d) for d in deleted))
    for warning in payload.get("warnings", []) or []:
        lines.append(tr("Warning: %s") % warning)
    return "\n".join(lines)


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _panels():
    """The sibling panel module, under whichever name it was imported as."""
    try:
        from . import panel_document  # noqa: PLC0415
    except ImportError:  # pragma: no cover - depends on FoamCAD's sys.path
        import panel_document  # noqa: PLC0415

    return panel_document


#: GUI command name -> class, merged into the curated set by
#: `commands.discover_family_commands`.
COMMANDS: dict[str, type] = {
    "FoamCAD_DocCreate": DocCreate,
    "FoamCAD_ImportStep": ImportStep,
    "FoamCAD_ImportIges": ImportIges,
    "FoamCAD_ImportBrep": ImportBrep,
    "FoamCAD_ImportStl": ImportStl,
    "FoamCAD_ImportObj": ImportObj,
    "FoamCAD_ImportGltf": ImportGltf,
    "FoamCAD_ImportMesh": ImportMesh,
    "FoamCAD_RevisionCreate": RevisionCreate,
    "FoamCAD_RevisionCompare": RevisionCompare,
    "FoamCAD_AssemblyPlace": AssemblyPlace,
    "FoamCAD_SketchConstrain": SketchConstrain,
    "FoamCAD_OrientFix": OrientFix,
    "FoamCAD_DefeatureRule": DefeatureRule,
}

#: The Model workspace's share (5.1): start a project, bring geometry in, check
#: what arrived, mark and compare revisions, place and sketch. This is where a
#: user who has just opened the application is standing, and every one of these
#: is something they do before they have modelled anything.
MODEL_DOCUMENT_TOOLBAR = (
    "FoamCAD_DocCreate",
    "FoamCAD_ImportStep",
    "FoamCAD_ImportIges",
    "FoamCAD_ImportBrep",
    "FoamCAD_ImportStl",
    "FoamCAD_ImportObj",
    "FoamCAD_ImportGltf",
    "FoamCAD_ImportMesh",
    "FoamCAD_RevisionCreate",
    "FoamCAD_RevisionCompare",
    "FoamCAD_AssemblyPlace",
    "FoamCAD_SketchConstrain",
)

#: The Prepare workspace's share (5.3). These two are implemented in this file
#: because they were the last uncovered rows of their families, but they belong
#: beside `Heal`, `Sew` and the other defeaturing tools -- a repair tool in the
#: Model toolbar would be filed where nobody repairing anything is looking.
PREPARE_DOCUMENT_TOOLBAR = (
    "FoamCAD_OrientFix",
    "FoamCAD_DefeatureRule",
)

#: The whole family, in one tuple, for anything asking what this module offers
#: rather than where it offers it.
DOCUMENT_TOOLBAR = MODEL_DOCUMENT_TOOLBAR + PREPARE_DOCUMENT_TOOLBAR


# -- BUG-2209: the Properties editor's recompute leaves the GUI thread -----------------------------------------------

def _qt_single_shot(fn) -> None:
    try:
        from PySide import QtCore  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat import path
        from PySide6 import QtCore  # type: ignore[no-redef]  # noqa: PLC0415
    QtCore.QTimer.singleShot(0, fn)


def property_editor_recompute(doc_name: str) -> bool:
    """`PropertyEditor::recomputeDocument` hook (src/Gui/propertyeditor/PropertyEditor.cpp, BUG-2209).

    Returns True when the whole-document recompute a Data-tab edit asks for was handed to the scheduler as the
    facade op DOC.RECOMPUTE (USER priority, whole-document write), so it runs on a worker and the GUI thread only
    applies the result. Returns False, and the stock recompute runs synchronously, when no scheduler is attached or
    `FOAMCAD_EXECUTION=inline`. The submit is deferred to the next event-loop turn: the editor closes its
    transaction right after calling the hook, and the worker must be synced from the document with the edit in it.
    """
    import os  # noqa: PLC0415

    doc = FoamApp.getDocument(doc_name) if doc_name in FoamApp.listDocuments() else None
    if doc is None:
        return False
    facade = session(doc)
    if getattr(facade, "scheduler", None) is None or os.environ.get("FOAMCAD_EXECUTION", "") == "inline":
        return False

    def said(receipt) -> None:
        """BUG-5121: no form waits for this recompute, so one whose worker ended without a result says so here."""
        if receipt.result is None and receipt.outcome in ("crashed", "failed"):
            from .result_text import facade_text  # noqa: PLC0415
            from .statusbar import user_warning  # noqa: PLC0415

            user_warning("[FoamCAD] %s\n" % facade_text(receipt.detail))

    def submit() -> None:
        from uuid import uuid4  # noqa: PLC0415

        from foamcad.sched import Priority  # noqa: PLC0415

        try:
            if FoamApp.listDocuments().get(doc_name) is not doc:
                return
            try:
                from .history_observer import install as install_history  # noqa: PLC0415
            except ImportError:  # pragma: no cover - flat import path
                from history_observer import install as install_history  # type: ignore[no-redef]  # noqa: PLC0415
            install_history().reconcile(doc, "Native changes before modeling command")
            command = Command(
                command_id="DOC.RECOMPUTE", actor=Actor.USER, source=Source.GUI,
                expected_revision=facade.head, idempotency_key=f"gui-{doc_name}-{uuid4().hex}", params={},
            )
            facade.submit(command, priority=Priority.USER).add_done_callback(said)
        except Exception as exc:  # noqa: BLE001 - never lose the recompute: fall back to the stock call
            FoamApp.Console.PrintWarning(f"[FoamCAD] scheduled recompute failed ({exc}); recomputing here\n")
            doc.recompute()

    _qt_single_shot(submit)
    return True


def property_editor_delegation_enabled() -> bool:
    """On by default (BUG-2209: the stock Properties-editor recompute blocks the GUI for the whole recompute, 41 s
    on the pavilion, the delegated one 196 ms). FOAMCAD_PE_DELEGATE=0 or the preference
    Mod/FoamCAD/Scheduler/DelegatePropertyEditorRecompute=False turns it off; =1 forces it on."""
    flag = os.environ.get("FOAMCAD_PE_DELEGATE")
    if flag in ("0", "1"):
        return flag == "1"
    try:
        return bool(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Scheduler")
                    .GetBool("DelegatePropertyEditorRecompute", True))
    except Exception:  # noqa: BLE001 - no parameter store: take the default
        return True


def install_property_editor_hook() -> None:
    """Install `property_editor_recompute` where the C++ editor looks for it (attribute of the FoamGui module),
    unless delegation is turned off (preference Mod/FoamCAD/Scheduler/DelegatePropertyEditorRecompute or
    FOAMCAD_PE_DELEGATE=0)."""
    if property_editor_delegation_enabled():
        FoamGui.propertyEditorRecomputeHook = property_editor_recompute


def property_editor_transaction(name) -> bool:
    """Whether *name* is the transaction of an open value editor in Properties: "Edit <object>.<property>" or, for a
    view property and several objects, "Edit property <property>", in the interface's language."""
    from PySide6.QtCore import QCoreApplication  # noqa: PLC0415

    word = lambda text: QCoreApplication.translate("Gui::PropertyEditor::PropertyEditor", text)  # noqa: E731
    rest = str(name).removeprefix(word("Edit") + " ")
    return rest != str(name) and ("." in rest.removesuffix("...") or rest.startswith(word("property") + " "))


def keep_property_editor_transaction() -> None:
    """BUG-5057: the property editor closes its transaction by its id, so no read may close and reopen it."""
    from foamcad.facade import history  # noqa: PLC0415

    if property_editor_transaction not in history.HELD_BY_ID:
        history.HELD_BY_ID.append(property_editor_transaction)


install_property_editor_hook()
keep_property_editor_transaction()
