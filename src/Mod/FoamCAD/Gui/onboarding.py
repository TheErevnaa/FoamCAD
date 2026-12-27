# SPDX-License-Identifier: LGPL-2.1-or-later
"""First-run help: quick tour, samples, first-run window, never-blank open.

D-07: the tour and samples use stock Qt widgets and FoamCAD's own example files.
D-06: a model saved with every shape hidden opens showing its result shapes,
fitted, instead of an empty viewport that looks like a failed load.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

from foamcad.support.project_files import SAMPLES, sample_title, samples
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


@dataclass(frozen=True)
class Step:
    title: str
    text: str
    command: str = ""


TOUR = (
    Step("Open a model",
         "Open a STEP, IGES, STL or FoamCAD file, or pick a sample below. "
         "Everything else works on what is selected in the 3D view.", "Std_Open"),
    Step("Pull a face (P)",
         "Select a face and press P, or Design ▸ Pull. Drag the arrow or type a "
         "distance; Enter commits, Esc cancels. Pull extrudes, offsets and thickens.",
         "FoamCAD_Pull"),
    Step("Move faces or bodies (M)",
         "Select faces or a body and press M. Drag an axis of the handle or type a value.",
         "FoamCAD_MoveFace"),
    Step("Combine and split (C)",
         "Select two bodies and press C to merge them, or use Combine's menu to "
         "subtract or intersect.", "FoamCAD_DirectCombineMerge"),
    Step("Sketch (K)",
         "Press K to start a sketch on a selected face or plane; Pull the closed "
         "region to make a solid.", "FoamCAD_CreateSketch"),
    Step("Measure (Q) and section (X)",
         "Q measures the selection; X opens a section plane through the model.",
         "FoamCAD_Measure"),
    Step("Find any command (S)",
         "Press S in the 3D view and type what you want: extrude, fillet, boolean, "
         "export stl. Right-click the 3D view for selection tools.",
         "FoamCAD_CommandSearch"),
    Step("Export",
         "File ▸ Export writes STL, STEP and other formats of the selection.",
         "Std_Export"),
)

WHATS_NEW = (
    # 1.1.8: the repairs after the rule sweep of all tools
    "Pull joins the new material to the bodies it meets and cuts when it goes into a body. Only the area you pull is "
    "used up; the other areas of the sketch stay. An area can be pulled again to fill up, and a flow enclosure is never "
    "cut.",
    "Pulling an edge: choose the direction along the face, X, Y or Z, or click another edge, line or flat face as "
    "Reference.",
    "Squares, circles and other shapes that share sides each keep an area of their own, in whatever order they are drawn.",
    "Tools work on patterns and mirrored pairs: pick the whole group, or a face or edge of it.",
    "A number typed right after a tool opens sets the tool's value; the panel and the preview follow every digit.",
    "Pulls and offsets that would make a face run far away get straight side walls or are refused, with the reason.",
    "A negative Thicken offset thickens the other side of the face.",
    # 1.1.7: the PLAN-037 and PLAN-038 repairs
    "Click an edge and pull it: the edge makes a surface of its own, separate from the body.",
    "Names of faces (inlets, outlets, walls) follow their own faces through edits, cuts, splits and Cut and Paste.",
    "Fluid domains, refinement boxes and midsurfaces that are out of date are refused at the hand-over to FoamMesh, "
    "with the reason.",
    "Offsets, axes and base points of bodies in moved parts are always model numbers; moving things between parts "
    "keeps them where they stand.",
    "Typed numbers: 12,5 is 12.5 and 1,250 is 1250; a number that can be read two ways is refused.",
    "Drawings: sections and details follow the model; dimensions of turned views and between two edges measure as "
    "drawn. Use Refresh Drawing once on older drawings.",
    "Imprint and Split Face make edges only: the body stays one solid. Imprint replaces the original body.",
    "Undo while a command runs cancels that command first. Saving over a file that another program changed asks first.",
    "Files of 1.1.6 with wrong face names are repaired when they open. Add-ons must be approved once more.",
    # 1.1.6: the M7 fix round
    "Single click on a tool: Done applies and closes it. Double click: the tool stays open for the next use "
    "until Esc or another tool.",
    "Pulling an open line, curve or sketch makes a surface up to the pulled height; clicking a box edge shows "
    "the fillet arrow.",
    "Drafting tools work through the same operations as the rest of FoamCAD; Annotation styles set font, size, "
    "colour, arrows and units for texts and dimensions.",
    "Display: a point size control for the Points style. Path Array has a panel for copies and alignment.",
    "Sew, Fill, Boundary, Insert part and Component pattern use the values their panels show.",
    "Inside Erevnaa.AI FoamCAD starts in its tab and has no minimise button.",
    "Over 400 fixes found while writing the manual.",
    # M7 D-B028-4: the changes the 1.1.5 manual batch found
    "Every tool has one icon of its own, the same in the ribbon, the menus and the panels.",
    "Assembly: Ctrl+C and Ctrl+V copy and paste occurrences; Del on an occurrence removes it with its joints.",
    "Select All in the Structure tree selects the bodies, not the datum planes and axes inside them.",
    "The Fillet chip in the 3D view shows its whole title and value.",
    "A tool's purpose is in the hover tip of its ribbon button and panel header; F1 opens its manual entry.",
    "Preferences ▸ FoamCAD ▸ Ribbon tabs chooses the tabs shown (Drafting and BIM are hidden by default); "
    "Add-ons installs, enables and removes add-ons.",
    "Material tab: search the material library, assign a material to bodies and set the domain fluid.",
    "Assembly tab: fewer buttons, other tools in drop-downs; Insert part creates the assembly when there is none.",
    "FoamCAD opens on the File tab with no document; File lists recent files and the files of the open project. "
    "New documents are named Design_00, Design_01, ...",
    "Finishing a closed sketch makes a surface of every closed area; a Design or Surface tool finishes the open "
    "sketch by itself.",
    "Sketch Fillet and Chamfer trim both lines at the corner and keep the sizes; Spline and Polyline are drawn by "
    "clicking.",
    "Find command (S or Ctrl+Shift+P) understands synonyms: extrude, fillet, boolean, export stl.",
    "Single-key tools in the 3D view: P Pull, M Move, F Fill, C Combine, K Sketch, "
    "Q Measure, X Section, H Hide, I Isolate, S Find.",
    "Right-click the 3D view for Pull/Move/Fill/Combine, Hide, Isolate, Show all, "
    "views and Repeat last tool.",
    "File ▸ Help: Quick Start tour, samples and a keyboard cheat sheet "
    "(edit keys with Customize... in Keyboard Shortcuts, or Advanced ▸ Governance ▸ Customize).",
    "Models saved with everything hidden now open showing their shapes.",
)


def objects_to_show(records) -> list[str]:
    """Names to make visible when a document opened with no shape visible.

    *records* are ``(name, is_shape, visible, consumed, parents)``: *consumed*
    is True when another shape object is built from this one, *parents* are
    the containers holding it. Returns nothing if any shape is visible; else
    the unconsumed shapes plus their hidden containers.
    """
    records = list(records)
    shapes = [r for r in records if r[1]]
    if not shapes or any(r[2] for r in shapes):
        return []
    hidden = {r[0] for r in records if not r[2]}
    show = []
    for name, _is_shape, _visible, consumed, parents in shapes:
        if not consumed:
            show += [p for p in parents if p in hidden and p not in show]
            show.append(name)
    return show


# ---------------------------------------------------------------- runtime


def _records(doc):  # pragma: no cover - GUI
    result = []
    builds_shape = {}  # BUG-750: hasattr(o, "Shape") builds the shape; a shared definition's InList repeats each parent

    def is_builder(o):
        name = o.Name
        if name not in builds_shape:
            builds_shape[name] = hasattr(o, "Shape") and not o.hasExtension("App::GroupExtension")
        return builds_shape[name]

    for obj in doc.Objects:
        view = getattr(obj, "ViewObject", None)
        shape = getattr(obj, "Shape", None)
        is_shape = view is not None and shape is not None and not shape.isNull()
        consumed = any(is_builder(o) for o in obj.InList)
        parents = tuple(o.Name for o in obj.InListRecursive
                        if o.hasExtension("App::GroupExtension"))
        result.append((obj.Name, is_shape, bool(view and view.Visibility), consumed, parents))
    return result


def _has_visible_shape(doc) -> bool:  # pragma: no cover - GUI
    """True as soon as one object shows a shape; the usual case, found without `_records`."""
    for obj in doc.Objects:
        view = getattr(obj, "ViewObject", None)
        if view is not None and view.Visibility:
            shape = getattr(obj, "Shape", None)
            if shape is not None and not shape.isNull():
                return True
    return False


def saved_with_view_state(path) -> bool:
    """M7 D-B070-7: True when the file at *path* holds a GuiDocument.xml, i.e. it was saved from the GUI with each
    object's shown/hidden state. D-06 reveals only files saved without one (headless saves)."""
    import zipfile

    from foamcad.publish.foammesh_container import FoamCadFileError, open_document_zip  # noqa: PLC0415 - F10

    try:
        with open_document_zip(path) as archive:  # an encrypted .foamcad or a plain zip
            return "GuiDocument.xml" in archive.namelist()
    except (OSError, ValueError, zipfile.BadZipFile, FoamCadFileError):
        return False


def reveal_if_blank(doc) -> list[str]:  # pragma: no cover - GUI
    """D-06: show the result shapes of a document that opened fully hidden."""
    import FoamApp
    import FoamGui
    if doc is None or doc.Name not in FoamApp.listDocuments():
        return []
    if doc.Name not in _READ:
        return []  # BUG-5089: a new document; what a client or a script hid in it stays hidden
    # Restore callbacks may pump timers before saved view state is ready.
    # Never read/rewrite visibility or fit a half-restored document.
    if getattr(doc, "Restoring", False):
        return []
    # BUG-750: `_records` walks every object's InList (a shared definition has one entry per occurrence), 20 s
    # for 1,000 occurrences. A document that already shows a shape needs none of it.
    if _has_visible_shape(doc):
        return []
    if saved_with_view_state(getattr(doc, "FileName", "") or ""):
        return []  # M7 D-B070-7: hidden in the GUI and saved so; the file's view state is kept
    names = objects_to_show(_records(doc))
    if not names:
        return names
    gui_doc = FoamGui.getDocument(doc.Name)
    clean = gui_doc is not None and not gui_doc.Modified
    from .history_observer import suspend

    # BUG-5074: nor a step of its own in the history: this runs 300 ms after the document came, and an MCP client that
    # had asked for the revision before it was refused as stale. An edit made before it is still recorded.
    with suspend(doc):
        for name in names:
            doc.getObject(name).ViewObject.Visibility = True
    if clean:
        gui_doc.Modified = False  # BUG-2816: showing what the file holds is not an edit of it
    FoamApp.Console.PrintMessage(
        f"[FoamCAD] {doc.Label} was saved with every shape hidden; showing {len(names)} shape(s)\n")
    # BUG-2816: the shapes just shown are meshed and drawn later; a fit now saw nothing and left the default camera
    from .native_calls import frame

    frame(doc.Name, always=True)
    return names


#: BUG-2895: new documents whose first solid is still to come; it is framed when it appears.
_AWAITING_FIRST = set()


#: BUG-5089: documents read from a file, by any route.
_READ = set()


def _is_solid_feature(obj) -> bool:
    """A visible shape with faces, or a mesh with facets: a sketch, a wire or a datum is not a first feature."""
    view = getattr(obj, "ViewObject", None)
    if view is None or not getattr(view, "Visibility", False):
        return False
    try:
        shape = getattr(obj, "Shape", None)
        if shape is not None and not shape.isNull():
            return shape.countElement("Face") > 0
        mesh = getattr(obj, "Mesh", None)
        return mesh is not None and mesh.CountFacets > 0
    except Exception:  # noqa: BLE001 - an object that cannot say is not counted
        return False


def first_feature(obj, frame_fn=None, gui=None) -> bool:
    """Frame a new document's first solid (BUG-2895). True when a framing was asked for."""
    doc = getattr(obj, "Document", None)
    name = getattr(doc, "Name", None)
    if name not in _AWAITING_FIRST:
        return False
    if getattr(doc, "Restoring", False) or getattr(doc, "FileName", ""):
        _AWAITING_FIRST.discard(name)  # an opened document: the open frames it (`_check`)
        return False
    if not _is_solid_feature(obj):
        return False
    if gui is None:
        import FoamGui
        gui = FoamGui.getDocument(name)
    if gui is None or gui.getInEdit() is not None:
        return False  # never move the camera under an edit in progress; the next solid is framed instead
    _AWAITING_FIRST.discard(name)
    if frame_fn is None:
        from .native_calls import frame as frame_fn
    frame_fn(name, always=True)
    return True


def scale_start_camera(view) -> bool:
    """BUG-3790: a new document made by any path but File > New (MCP, the project command, an import) kept the
    camera a new view starts with, 4.14 mm high, so a first sketch opened tiny. Such a view gets what File > New
    gives it (`viewDefaultOrientation`: the preference's orientation and camera scale). True if it changed."""
    from .native_calls import is_unframed_camera
    try:
        camera = view.getCameraNode()
        height = camera.height.getValue() if hasattr(camera, "height") else None
        if not is_unframed_camera(camera.position.getValue().getValue(), camera.orientation.getValue().getValue(),
                                  height):
            return False
        view.viewDefaultOrientation()
    except Exception:  # noqa: BLE001 - no 3D view (or it closed): nothing to scale
        return False
    return True


class _OpenObserver:  # pragma: no cover - GUI
    """Created fires before restore; the check waits for the event loop."""

    def slotCreatedDocument(self, doc):  # noqa: N802 - FoamCAD API
        from PySide import QtCore
        name = doc.Name
        if name.startswith("FoamCADPreview"):  # BUG-3504: a hidden preview clone is never shown, framed or revealed
            return
        _AWAITING_FIRST.add(name)
        QtCore.QTimer.singleShot(300, lambda: _check(name, expected_doc=doc))

    def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD API
        _AWAITING_FIRST.discard(doc.Name)
        _READ.discard(doc.Name)

    def slotChangedDocument(self, doc, _prop):  # noqa: N802 - FoamCAD API
        # A file brings the document's own properties (its Uid at least), and only reading one sets them while the
        # document is restoring. FileName does not tell: the recovery of a document never saved leaves it empty.
        if getattr(doc, "Restoring", False):
            _READ.add(doc.Name)

    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
        if _AWAITING_FIRST and prop in ("Shape", "Mesh"):
            try:
                first_feature(obj)
            except Exception:  # noqa: BLE001 - framing is a courtesy; it must never break a model change
                pass


class _SampleObserver:  # pragma: no cover - GUI
    """F-1-13: tells `_sample_opened` of each document."""

    def slotCreatedDocument(self, doc):  # noqa: N802 - FoamCAD API
        from PySide import QtCore
        name = doc.Name
        QtCore.QTimer.singleShot(0, lambda: _sample_opened(name, doc))

    def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD API
        SAMPLE_OF.pop(doc.Name, None)


#: BUG-1657: how often a check is put off while its document is still being read.
_RESTORE_RETRIES = 40


def _check(name, attempt=0, expected_doc=None):  # pragma: no cover - GUI
    import FoamApp
    doc = FoamApp.listDocuments().get(name)
    if doc is None or (expected_doc is not None and doc is not expected_doc):
        return
    # A large file pumps the event loop while it loads, so this 300 ms timer fires with the objects half read and
    # their view providers not yet showing: every shape then looks hidden, and the "blank" fix showed them all and
    # fitted the view (1.4 s of a 400-body open, 14 s of a real model) for a document that was never blank.
    if getattr(doc, "Restoring", False):
        from PySide import QtCore
        # Python observers do not receive finish-restore (NEW-1). Keep one
        # slower check after the initial budget so long opens still recover.
        delay = 300 if attempt < _RESTORE_RETRIES else 1000
        QtCore.QTimer.singleShot(delay, lambda: _check(name, attempt + 1, doc))
        return
    revealed = reveal_if_blank(doc)
    if getattr(doc, "FileName", ""):
        # An opened document (BUG-2894, 2896, both routes: File > Open and MCP document_open): keep a saved camera
        # that shows the model, fit when there is none or it misses (L7 R-001); a revealed one is fitted already.
        _AWAITING_FIRST.discard(name)
        if not revealed:
            from .native_calls import frame

            frame(name)
    elif name in _AWAITING_FIRST and _has_visible_shape(doc) and any(_is_solid_feature(o) for o in doc.Objects):
        first_feature(next(o for o in doc.Objects if _is_solid_feature(o)))  # it came before this check (BUG-2895)
    else:
        try:  # BUG-3790: no GUI module (headless) or no GUI document: nothing to scale
            import FoamGui
            gui = FoamGui.getDocument(name)
        except Exception:  # noqa: BLE001
            gui = None
        scale_start_camera(getattr(gui, "ActiveView", None) if gui is not None else None)


_OBSERVER = []


def install(window=None):  # pragma: no cover - GUI
    """Install the open observer once and maximise the window on first run."""
    import FoamApp
    if not _OBSERVER:
        _OBSERVER.extend((_OpenObserver(), _SampleObserver()))
        for observer in _OBSERVER:
            FoamApp.addDocumentObserver(observer)
    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    # M7: shown in another program's tab (EREVNAA_HOSTED), the host sizes the window: never maximise it there,
    # and leave the first run on its own to maximise
    hosted = bool(os.environ.get("EREVNAA_HOSTED", "").strip())
    if window is not None and not hosted and not group.GetBool("FirstRunDone", False):
        group.SetBool("FirstRunDone", True)
        window.showMaximized()


def examples_dir() -> str:  # pragma: no cover - GUI
    import FoamApp
    return os.path.join(FoamApp.getResourceDir(), "examples")


#: F-1-13: {document name: the shipped sample it was opened from}
SAMPLE_OF: dict = {}
_SAMPLE_RETRY_MS = 50
#: F-1-13: the models of data/examples/CMakeLists.txt and the SHA-256 of each
SHIPPED_SAMPLES = {
    "ArchDetail.FCStd": "343c8776c6b648eaf0c655c5ced5cbc505431b6b08eec8e61495c46a9530f4c2",
    "AssemblyExample.FCStd": "24107dbcdf34f0983432e6d720aeb11b1e88e8b8a17c01a2e0039b970a261b82",
    "BIMExample.FCStd": "04eac7e61464cffabb7890fb62b2ea05a446c831656a74d81966bc8330c295a1",
    "draft_test_objects.FCStd": "3919b3b68bed0b75dc95969eb36a80e59f8f1265a4e7347002849f7a2008a6b0",
    "EngineBlock.FCStd": "54b11cc1880f947bcc0542ca387c560c620942b5d9ac25ec6ebb0ed39a0e6122",
    "PartDesignExample.FCStd": "4304a06b1230c05b976f4f11ce2d0a9cf66439929e90cc621470be59f59eb2ed",
}


def is_shipped_sample(path, folder) -> bool:
    """Whether *path* is a sample as it was shipped, in *folder*, the examples of this FoamCAD. A model that the user
    saved there, also over a sample, is the user's."""
    path, folder = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    shipped = {os.path.normcase(name): digest for name, digest in SHIPPED_SAMPLES.items()}.get(os.path.basename(path))
    if shipped is None or os.path.dirname(path) != folder:
        return False
    try:
        with open(path, "rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == shipped
    except OSError:
        return False


def _sample_opened(name, doc):  # pragma: no cover - GUI
    """F-1-13: every way of opening a file makes a document, so this is where a shipped sample is told from a file of
    the user's: it becomes an untitled copy once its open has ended. One without a view is a part that an assembly
    links, and keeps its file."""
    import FoamApp
    import FoamGui
    from PySide import QtCore
    from . import open_session

    if FoamApp.listDocuments().get(name) is not doc:
        return
    opening = open_session.active()
    if getattr(doc, "Restoring", False) or (opening is not None and opening.name == name):
        QtCore.QTimer.singleShot(_SAMPLE_RETRY_MS, lambda: _sample_opened(name, doc))
        return
    gui = FoamGui.getDocument(name) if is_shipped_sample(doc.FileName or "", examples_dir()) else None
    if gui is not None and gui.mdiViewsOfType("Gui::View3DInventor"):
        untitled_copy(doc)


def untitled_copy(doc):  # pragma: no cover - GUI
    """F-1-13: *doc*, just opened from a file, becomes a model of its own that was never saved: Save asks for a place and
    proposes the file's name, and the file stays as it is."""
    from .scene_fx import pb_scene
    from .untouched import own_step

    # Both look at a document once the event loop runs and tell an opened one by its file name: they look now.
    _check(doc.Name, expected_doc=doc)
    pb_scene._new_document(doc.Name)
    _READ.discard(doc.Name)
    SAMPLE_OF[doc.Name] = doc.FileName
    with own_step(doc.Name):
        doc.Label = os.path.splitext(os.path.basename(doc.FileName))[0]
        doc.FileName = ""


def open_sample(path):  # pragma: no cover - GUI
    import FoamApp
    import FoamGui
    if path.lower().endswith((".foamcad", ".fcstd")):
        return FoamApp.openDocument(path)  # `_sample_opened` makes it an untitled copy
    # A STEP sample goes through the facade import, like File > Import STEP.
    from .commands import invoke
    FoamApp.newDocument(os.path.splitext(os.path.basename(path))[0])
    result = invoke("DOC.IMPORT.STEP", path=path)
    view = FoamGui.ActiveDocument.ActiveView if FoamGui.ActiveDocument else None
    if view is not None:
        view.viewIsometric()
        from .native_calls import fit_active  # BUG-1536: serialised native fit

        fit_active()
    return result


def show_whats_new(window=None):  # pragma: no cover - GUI
    from PySide import QtWidgets
    import FoamGui
    QtWidgets.QMessageBox.information(
        window or FoamGui.getMainWindow(), tr("What's new in FoamCAD"),
        whats_new_text(_version()))


def _version():  # pragma: no cover - GUI
    import FoamApp
    try:
        from .update_check import installed_version  # noqa: PLC0415
    except ImportError:
        from update_check import installed_version  # type: ignore[no-redef]  # noqa: PLC0415
    try:
        return installed_version(FoamApp.ConfigGet)
    except Exception:  # noqa: BLE001 - no version: the list without its heading
        return ""


def whats_new_text(version) -> str:
    """M7 D-B028-4: the box names the version it describes."""
    lines = "\n\n".join("• " + tr(line) for line in WHATS_NEW)
    return (tr("New in FoamCAD {version}:").format(version=version) + "\n\n" + lines) if version else lines


def show_tour(window=None):  # pragma: no cover - GUI
    from PySide import QtCore, QtWidgets
    import FoamGui
    window = window or FoamGui.getMainWindow()
    dialog = QtWidgets.QDialog(window)
    dialog.setObjectName("FoamCADQuickStart")
    dialog.setWindowTitle(tr("Quick Start"))
    dialog.resize(640, 440)
    layout = QtWidgets.QHBoxLayout(dialog)
    steps = QtWidgets.QListWidget(dialog)
    steps.setMaximumWidth(220)
    steps.addItems([f"{i}. {step.title}" for i, step in enumerate(TOUR, 1)])
    right = QtWidgets.QVBoxLayout()
    text = QtWidgets.QLabel(dialog)
    text.setWordWrap(True)
    text.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
    try_it = QtWidgets.QPushButton(tr("Try it"), dialog)
    sample_list = QtWidgets.QListWidget(dialog)
    for path in samples(examples_dir()):
        item = QtWidgets.QListWidgetItem(tr(sample_title(path)), sample_list)
        item.setData(QtCore.Qt.UserRole, path)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, dialog)
    keys = buttons.addButton(tr("Keyboard shortcuts…"), QtWidgets.QDialogButtonBox.ActionRole)
    news = buttons.addButton(tr("What's new"), QtWidgets.QDialogButtonBox.ActionRole)
    right.addWidget(text, 1)
    right.addWidget(try_it, 0, QtCore.Qt.AlignLeft)
    right.addWidget(QtWidgets.QLabel(tr("Samples (double-click to open):"), dialog))
    right.addWidget(sample_list)
    right.addWidget(buttons)
    layout.addWidget(steps)
    layout.addLayout(right, 1)

    def select(row):
        if 0 <= row < len(TOUR):
            text.setText(f"<h3>{TOUR[row].title}</h3><p>{TOUR[row].text}</p>")
            try_it.setEnabled(bool(TOUR[row].command))

    def run_step():
        step = TOUR[steps.currentRow()]
        command = step.command
        if command:
            from .ribbon import action_availability
            enabled, why = action_availability(command)
            if not enabled:  # F-19-11: said here, in front, not in the status bar behind a closed window
                text.setText(f"<h3>{step.title}</h3><p>{step.text}</p><p><b>%s</b></p>"
                             % tr("Unavailable: {why}").format(why=why))
                return
        dialog.accept()
        if command:
            from .native_tasks import run_command
            run_command(command)

    def open_item(item):
        dialog.accept()
        open_sample(item.data(QtCore.Qt.UserRole))

    steps.currentRowChanged.connect(select)
    try_it.clicked.connect(run_step)
    sample_list.itemActivated.connect(open_item)
    keys.clicked.connect(lambda: (dialog.accept(), FoamGui.runCommand("FoamCAD_KeyboardShortcuts")))
    news.clicked.connect(lambda: show_whats_new(dialog))
    buttons.rejected.connect(dialog.reject)
    steps.setCurrentRow(0)
    run = getattr(dialog, "exec", None) or dialog.exec_
    run()
    return dialog


__all__ = ["TOUR", "SAMPLES", "WHATS_NEW", "samples", "sample_title", "objects_to_show",
           "reveal_if_blank", "install", "show_tour", "show_whats_new", "open_sample"]
