# SPDX-License-Identifier: LGPL-2.1-or-later
"""Small explicit assembly pickers and task cards for the native tree route."""

from __future__ import annotations

import FoamApp
import FoamGui

from .assembly_context import (assemblies, display_name, identity, is_assembly,
                               is_occurrence, parent_assembly)
from . import assembly_card_host as card_host
from .options_host import stays_open
from .assembly_guidance import GuideOverlay, _quantity_value
from foamcad.cad import joint_data
from foamcad.cad.assembly_operations import (JOINT_VALUE_FIELDS, KEEP_POSITION_TYPES,
                                             apply_appearance,
                                             joint_value_fields, repair_joint_views)
from foamcad.facade.envelope import Quantity
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from .number_box import number_spin_box
    from . import tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]


def _title_name(obj):
    """A card title names the object by its label (M7: no [document:object] ids; the body rows keep them)."""
    return getattr(obj, "Label", "") or display_name(obj)


def qt():
    try:
        from PySide import QtCore, QtWidgets
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui as QtWidgets
    return QtCore, QtWidgets


def side_position(area, size, margin=12):
    """M7 D-B052-6/D-B055-1: the top-left point that puts a card of *size* (w, h) at the top left of the 3D view
    *area* (x, y, w, h, global; the navigation cube holds the top right), so it does not cover the model it moves
    or scrubs; None when it does not fit."""
    x, y, width, height = area
    w, h = size
    if w + 2 * margin > width or h + 2 * margin > height:
        return None
    return x + margin, y + margin


def left_of_view_position(area, size, window_left, margin=12):
    """M7 D-B051-4: the top-left point that puts a card of *size* left of the 3D view *area*, over the panels on its
    left (from *window_left*), so the whole view stays clear for a ghost that follows the cursor; else the top left
    of the view (``side_position``)."""
    x, y, _width, _height = area
    w, _h = size
    if x - w >= window_left:
        return x - w, y + margin
    return side_position(area, size, margin)


def beside_view(dialog, outside=False):  # pragma: no cover - GUI
    """Open *dialog* at the top left of the 3D view (once: where the user then drags it is theirs); *outside*: left
    of the view, over the panels, when there is room (M7 D-B051-4)."""
    if dialog.property("foamcad_placed"):
        return
    dialog.setProperty("foamcad_placed", True)
    try:
        area = FoamGui.getMainWindow().centralWidget()
        dialog.adjustSize()
        corner = area.mapToGlobal(area.rect().topLeft())
        frame = dialog.frameGeometry().size() - dialog.geometry().size()  # the title bar the desktop adds
        box = (corner.x(), corner.y(), area.width(), area.height())
        size = (dialog.width() + frame.width(), dialog.height() + frame.height())
        if outside:
            window = FoamGui.getMainWindow()
            point = left_of_view_position(box, size, window.mapToGlobal(window.rect().topLeft()).x())
        else:
            point = side_position(box, size)
        if point is not None:
            dialog.move(*point)
    except (AttributeError, RuntimeError):  # no main window or view: Qt's own placement stays
        pass


def _exec(dialog):
    """Open a card (PLAN-021 A5-06: non-modal, the view stays usable). Live checks replace this seam."""
    beside_view(dialog)
    dialog.show()
    dialog.raise_()
    front(dialog)
    return dialog


def front(dialog):  # pragma: no cover - GUI
    """PLAN-024 W3-E: the card a menu item opened takes the keyboard (D9: one Esc closes it, Enter commits).

    A card opened from a ribbon drop-down is shown while the menu still holds the input; when the menu closes the
    activation goes back to the main window, so the card stayed inactive and its Esc and Enter went to the main
    window (live, W3/E/probe). Once the menu has closed the card is activated, during its first second only and
    only while the main window (or nothing) is active, so a click elsewhere meanwhile keeps its focus. When the
    desktop does not hand over the activation (FoamCAD behind another window) Qt is told the card is its active
    window, as the desktop does for the window in front; the desktop focus is not taken from anyone."""
    QtCore, QtWidgets = qt()
    app = QtWidgets.QApplication.instance()
    main = FoamGui.getMainWindow()

    def activate():
        try:
            if app is None or not dialog.isVisible() or app.activePopupWidget() is not None:
                return
            if app.activeWindow() not in (None, main):
                return
            dialog.activateWindow()
            if app.activeWindow() is not dialog and hasattr(QtWidgets.QApplication, "setActiveWindow"):
                QtWidgets.QApplication.setActiveWindow(dialog)
        except RuntimeError:  # the card closed meanwhile
            pass

    connected = [False]

    def stop(*_args):
        # BUG-3449: stop runs from the hand-back count and from the 1 s timer; a second disconnect made libpyside
        # warn "Failed to disconnect ... focusWindowChanged", so it disconnects once, only what it connected
        if not connected[0]:
            return
        connected[0] = False
        try:
            app.focusWindowChanged.disconnect(changed)
        except (RuntimeError, TypeError):  # the application is going away
            pass

    claims = [3]  # a few hand-backs only: past that it is the desktop's (or the user's) choice, not a contest

    def changed(window=None):  # the desktop handing the activation back to the main window, after the menu
        try:
            if window is None or window is dialog.windowHandle():
                return
        except RuntimeError:  # the card closed meanwhile
            return
        claims[0] -= 1
        if claims[0] <= 0:
            stop()
        QtCore.QTimer.singleShot(0, activate)

    activate()
    for delay in (0, 60, 250, 700):
        QtCore.QTimer.singleShot(delay, activate)
    if app is not None:
        app.focusWindowChanged.connect(changed)
        connected[0] = True
        QtCore.QTimer.singleShot(1000, stop)


def warn(message):
    """A refusal the user sees in the status bar, not only in the Report view."""
    try:
        from .statusbar import user_warning
    except ImportError:  # pragma: no cover - standalone adapter audits
        from statusbar import user_warning
    user_warning("[FoamCAD] " + message + "\n")


def note(message):
    """A success or a default the user sees in the status bar (PLAN-021 A5-16: not the warning channel)."""
    try:
        from .statusbar import user_message
    except ImportError:  # pragma: no cover - standalone adapter audits
        from statusbar import user_message
    user_message("[FoamCAD] " + message + "\n")


def choose_assembly(document, *, prompt="", exclude=None):
    """Require an affirmative choice; never silently use document order."""
    _QtCore, QtWidgets = qt()
    choices = [obj for obj in assemblies(document) if obj is not exclude]
    if not choices:
        warn(tr("Create an assembly or select an assembly node first."))
        return None
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument  # BUG-5047
    labels = [display_name(obj) for obj in choices]
    label, accepted = QtWidgets.QInputDialog.getItem(
        FoamGui.getMainWindow(), tr("FoamCAD assembly"), prompt or tr("Destination assembly"), labels, 0, False)
    if not accepted or label not in labels or document_left(before):
        return None
    return choices[labels.index(label)]


def _generated_origin_item(obj):
    if getattr(obj, "TypeId", "") == "App::Origin":
        return True
    pending = list(getattr(obj, "InList", ()) or ())
    seen = set()
    while pending:
        parent = pending.pop()
        if id(parent) in seen:
            continue
        seen.add(id(parent))
        if getattr(parent, "TypeId", "") == "App::Origin":
            return True
        pending.extend(getattr(parent, "InList", ()) or ())
    return False


def _cyclic_assembly_source(obj, destination):
    ancestor = destination
    while ancestor is not None:
        if ancestor is obj:
            return True
        ancestor = parent_assembly(ancestor)
    return False


# Parents that hold an object without consuming its geometry.
_CONTAINER_TYPES = ("App::Origin", "App::DocumentObjectGroup", "App::Part",
                    "Assembly::AssemblyObject", "Assembly::JointGroup")


def _derived(obj, *kinds):
    test = getattr(obj, "isDerivedFrom", lambda *_: False)
    return any(test(kind) for kind in kinds)


def _attachment_refs(parent):
    refs = set()
    for name in ("AttachmentSupport", "Support"):
        for entry in getattr(parent, name, None) or ():
            target = entry[0] if isinstance(entry, (list, tuple)) and entry else entry
            refs.add(id(target))
    return refs


def _consumed(obj, _seen=None):
    """True when another feature builds its own shape from ``obj``.

    A Fuse input, a PartDesign feature inside its Body, or a body merged by
    a Boolean is not a part in its own right; placing it would duplicate the
    geometry its consumer already shows (TD-L4-005).
    """
    seen = _seen if _seen is not None else set()
    if id(obj) in seen:
        return False
    seen.add(id(obj))
    for parent in getattr(obj, "InList", ()) or ():
        if getattr(parent, "TypeId", "") in _CONTAINER_TYPES or is_assembly(parent):
            continue
        if _derived(parent, "Part::Part2DObject", "Part::Datum"):
            continue
        if id(obj) in _attachment_refs(parent):
            continue
        if is_occurrence(parent):
            # An assembly occurrence places the source; a plain link consumes
            # it only if something consumes the link.
            if parent_assembly(parent) is None and _consumed(parent, seen):
                return True
            continue
        shape = getattr(parent, "Shape", None)
        if shape is None or (callable(getattr(shape, "isNull", None)) and shape.isNull()):
            continue
        return True
    return False


def _holds_bodies(group):
    """A group (App::Part) with a placeable body somewhere inside it."""
    return any(_derived(child, "Part::Feature") or (_derived(child, "App::Part") and _holds_bodies(child))
               for child in getattr(group, "Group", ()))


def _source_objects(destination):
    """Top-level part definitions, excluding coordinate furniture and features
    another shape consumes.  Hidden objects stay listed: an imported STEP body
    is hidden on purpose once its placed link shows it."""
    result = []
    for document in getattr(FoamApp, "listDocuments", lambda: {})().values():
        for obj in getattr(document, "Objects", ()):
            if _generated_origin_item(obj):
                continue
            if is_occurrence(obj) or getattr(obj, "TypeId", "") == "Assembly::JointGroup":
                continue
            if is_assembly(obj):
                if _cyclic_assembly_source(obj, destination):
                    continue
            elif _derived(obj, "App::Part"):
                # A STEP imported with its structure is a group of bodies, placed whole (BUG-444).
                if not _holds_bodies(obj):
                    continue
            else:
                if getattr(obj, "TypeId", "") in ("App::Line", "App::Plane", "App::Point"):
                    continue
                if _derived(obj, "Part::Part2DObject", "Part::Datum"):
                    continue
                shape = getattr(obj, "Shape", None)
                if shape is None or (callable(getattr(shape, "isNull", None)) and shape.isNull()):
                    continue
                if hasattr(shape, "Faces") and not shape.Faces:
                    continue  # wires and points are not placeable parts
                if _consumed(obj):
                    continue
            result.append(obj)
    return result


class _JointViewRepair:
    """Rebind native joint view providers when a document finishes loading.

    A file saved headless (FoamCADCmd, the facade, an agent) has no GUI data,
    so its joints restore with view proxy ``1`` and native Solve, Duplicate or
    a recompute crash on ``redrawJointPlacements`` (TD-L4-001).
    """

    def slotCreatedDocument(self, document):
        self.slotActivateDocument(document)

    def slotActivateDocument(self, document):
        # Python observers get no restore-finished signal; an opened document
        # is activated while it restores, so wait until it has finished.
        name = document.Name

        def later():
            document = FoamApp.listDocuments().get(name)
            if document is None:
                return
            if getattr(document, "Restoring", False):
                qt()[0].QTimer.singleShot(250, later)
            else:
                self.repair(document)
        qt()[0].QTimer.singleShot(0, later)

    #: Documents whose stored colours are already on their view providers.
    _coloured = set()

    def slotDeletedDocument(self, document):
        self._coloured.discard(document.Name)

    @classmethod
    def repair(cls, document):
        if getattr(document, "Restoring", False):
            return []
        try:
            # BUG-3566: rebinding views and showing the stored colours shows what the file holds, not an edit of it;
            # an older file (Mavic3_trials) got its shown-colour marks added here, and the document read modified
            # whenever this deferred pass ran before the title was read (2 of 4 opens).
            get_document = getattr(FoamGui, "getDocument", None)  # absent without a GUI document layer
            gui_doc = get_document(document.Name) if get_document is not None else None
            clean = gui_doc is not None and not gui_doc.Modified
            objects = list(getattr(document, "Objects", ()))
            repaired = repair_joint_views(objects)
            # Colours set headless by CAD.APPEARANCE.SET (BUG-043), once per
            # opened document: in session the operation shows its own colour,
            # and re-applying on every activation undid a later native
            # Std_SetAppearance change whenever the user switched tabs.
            if document.Name not in cls._coloured:
                apply_appearance(objects)
                cls._coloured.add(document.Name)
            if clean:
                gui_doc.Modified = False
        except Exception as exc:  # noqa: BLE001 - a closed document or a foreign proxy
            FoamApp.Console.PrintWarning(f"[FoamCAD] joint view repair: {exc}\n")
            return []
        if repaired:
            FoamApp.Console.PrintLog(
                f"[FoamCAD] rebound native joint views in {document.Name}: {repaired}\n")
        return repaired


_JOINT_VIEW_REPAIR = [None]


def install_joint_view_repair():
    if _JOINT_VIEW_REPAIR[0] is None:
        _JOINT_VIEW_REPAIR[0] = _JointViewRepair()
        FoamApp.addDocumentObserver(_JOINT_VIEW_REPAIR[0])
        for document in FoamApp.listDocuments().values():  # opened before install
            _JOINT_VIEW_REPAIR[0].slotActivateDocument(document)
    return _JOINT_VIEW_REPAIR[0]


def activate_destination(assembly):
    """Restore both model and visible GUI document after a source file opens."""
    name = assembly.Document.Name
    if FoamApp.ActiveDocument is not assembly.Document:
        FoamApp.setActiveDocument(name)
    active = FoamGui.activeDocument()
    if active is None or getattr(getattr(active, "Document", None), "Name", None) != name:
        FoamGui.setActiveDocument(name)


def _open_source_file(parent, assembly, import_step, keep_structure=False, then=None):
    """Open a part source; return the object names a STEP import created.

    With *keep_structure* the STEP keeps its assembly tree (App::Part groups, repeats as
    links), and only the top-level groups are returned: placing one inserts the whole
    tree as a nested sub-assembly (BUG-444).

    Round B (live): a scheduled import returns a pending Receipt with no ``created``; then the names
    reach ``then(names)`` when it ends, and this returns None (nothing to show yet).
    """
    try:
        from .options_host import file_dialog
    except ImportError:  # pragma: no cover - standalone adapter audits
        from options_host import file_dialog
    path = file_dialog("open", parent, tr("Open part source"),
                       "FoamCAD document (*.foamcad);;FCStd document (*.FCStd);;STEP (*.step *.stp)", key="cad")
    if not path:
        return None
    if path.lower().endswith((".foamcad", ".fcstd")):
        FoamApp.openDocument(path)
        return []
    # A STEP file opened as its own document is unsaved, and a native
    # cross-document link needs both files saved.  Import it into the
    # destination's document instead: the component then links locally.
    activate_destination(assembly)
    result = import_step(path, structure=True) if keep_structure else import_step(path)
    if hasattr(result, "add_done_callback"):
        def finished(done):
            ended = getattr(done, "result", None)
            if then is not None and ended is not None and getattr(ended, "succeeded", False):
                then(_import_roots(assembly, ended, keep_structure))

        result.add_done_callback(finished)
        return None
    return _import_roots(assembly, result, keep_structure)


def _import_roots(assembly, result, keep_structure):
    """The names to select after a STEP import (top-level groups when the structure is kept); hides them."""
    names = [entity.identifier for entity in getattr(result, "created", ())]
    if keep_structure:
        made = {assembly.Document.getObject(name) for name in names}
        roots = [name for name in names if not any(
            parent in made for parent in assembly.Document.getObject(name).InList)]
    else:
        roots = names
    # The placed links show the geometry, not the bodies. A structured import hides only its
    # top-level groups: a link to a group shows the children that are visible (BUG-444).
    for name in roots:
        view = getattr(assembly.Document.getObject(name), "ViewObject", None)
        if view is not None:
            view.Visibility = False
    return roots


#: Ghosts drawn at once; selecting a 2000-part import must not block the GUI.
PREVIEW_LIMIT = 24


def local_point(assembly, point):
    """A world point in *assembly*'s local coordinates (what ``CAD.ASSEMBLY.INSERT position`` takes)."""
    try:
        world = assembly.getGlobalPlacement()
    except Exception:  # noqa: BLE001 - an assembly with no global placement uses its own
        world = assembly.Placement
    local = world.inverse().multVec(FoamApp.Vector(*point))
    return (local.x, local.y, local.z)


def insert_picker(assembly, on_place, import_step, on_move=None):
    """Select one or more source identities, then Place or click in the view; the card stays for more copies.

    PLAN-021 A5-03: the card is non-modal. With "Click in the view to place" on, the ghost follows the cursor on
    the view's focal plane and each left click places one copy there (Esc in the view stops it). ``on_move(link)``
    runs when the user asks to move the last placed copy. Returns the card.
    """
    QtCore, QtWidgets = qt()
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADAssemblyInsertPicker")
    dialog.setWindowTitle(tr("Insert part into {display_name}").format(display_name=_title_name(assembly)))
    # M7 D-B051-4: a narrow card at the top left of the view (beside_view), with a list several rows high, so the
    # ghost of the part stays in sight; it was about 780 px wide in the middle of the view, with a two-row list.
    dialog.resize(440, 560)
    layout = QtWidgets.QVBoxLayout(dialog)
    destination = QtWidgets.QLabel(tr("Destination: {display_name}").format(
                                       display_name=display_name(assembly)), dialog)
    destination.setWordWrap(True)
    layout.addWidget(destination)
    search = QtWidgets.QLineEdit(dialog)
    search.setPlaceholderText(tr("Search open documents, object names, and labels"))
    search.setAccessibleName("Search part sources")
    layout.addWidget(search)
    sources = QtWidgets.QListWidget(dialog)
    sources.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
    sources.setAccessibleName("Part sources")
    sources.setMinimumHeight(sources.fontMetrics().height() * 8)
    layout.addWidget(sources)
    layout.addWidget(QtWidgets.QLabel(tr("Local position in destination assembly"), dialog))
    placement = QtWidgets.QWidget(dialog)
    placement_row = QtWidgets.QHBoxLayout(placement)
    placement_row.setContentsMargins(0, 0, 0, 0)
    coordinates = []
    for axis in "XYZ":  # i18n-ok: axis letters
        editor = number_spin_box(placement)
        editor.setObjectName("FoamCADAssemblyInsert" + axis)
        editor.setAccessibleName(f"Local {axis} position in millimetres")
        editor.setRange(-1000000.0, 1000000.0)
        editor.setDecimals(3)
        editor.setSuffix(" mm")
        editor.setMaximumWidth(editor.fontMetrics().horizontalAdvance("-000000.000 mm") + 40)  # M7 D-B051-4
        placement_row.addWidget(QtWidgets.QLabel(axis, placement))
        placement_row.addWidget(editor)
        coordinates.append(editor)
    layout.addWidget(placement)
    name_row = QtWidgets.QHBoxLayout()
    name_row.addWidget(QtWidgets.QLabel(tr("Name"), dialog))
    insert_name = QtWidgets.QLineEdit(dialog)
    insert_name.setObjectName("FoamCADAssemblyInsertName")
    insert_name.setAccessibleName("Occurrence name")
    insert_name.setPlaceholderText(tr("Automatic (the part's name)"))
    insert_name.setToolTip(tr("Name of the placed occurrence; more copies are numbered Name_2, Name_3, …"))
    name_row.addWidget(insert_name)
    layout.addLayout(name_row)
    keep_structure = QtWidgets.QCheckBox(tr("Keep a STEP file's assembly structure"), dialog)
    keep_structure.setObjectName("FoamCADAssemblyInsertKeepStructure")
    keep_structure.setToolTip(tr("Off: a STEP file opens as flat bodies. On: it is inserted as a nested sub-assembly; "
                              "its sub-assemblies, "
                              "repeated parts and names are kept, and the top-level group is "
                              "the source to place."))
    layout.addWidget(keep_structure)
    rigid = QtWidgets.QCheckBox(tr("Insert sub-assemblies as rigid"), dialog)
    rigid.setObjectName("FoamCADAssemblyInsertRigid")
    rigid.setToolTip(tr("Rigid: the nested assembly is solved on its own and placed as a single body (moves as one "
                     "body). Off, flexible: its joints are solved together with this assembly (they stay live)."))
    layout.addWidget(rigid)
    # BUG-2988: INSERT's fix_first, mate_references and configuration keys
    fix_first = QtWidgets.QCheckBox(tr("Fix the first component of an empty assembly"), dialog)
    fix_first.setObjectName("FoamCADAssemblyInsertFixFirst")
    fix_first.setChecked(True)
    fix_first.setToolTip(tr("When the assembly holds no component yet, the first one placed is fixed (grounded) "
                            "in the same undo step."))
    layout.addWidget(fix_first)
    mate_refs = QtWidgets.QCheckBox(tr("Mate on shared mate references"), dialog)
    mate_refs.setObjectName("FoamCADAssemblyInsertMateReferences")
    mate_refs.setToolTip(tr("Mate each placed part to a component that carries mate references of the same names "
                            "(Mate Reference…)."))
    layout.addWidget(mate_refs)
    config_row = QtWidgets.QHBoxLayout()
    config_row.addWidget(QtWidgets.QLabel(tr("Configuration"), dialog))
    configuration = QtWidgets.QLineEdit(dialog)
    configuration.setObjectName("FoamCADAssemblyInsertConfiguration")
    configuration.setAccessibleName("Part configuration")
    configuration.setPlaceholderText(tr("The part's own state"))
    configuration.setToolTip(tr("Pin this named configuration of the part on the placed occurrence(s)."))
    config_row.addWidget(configuration)
    layout.addLayout(config_row)
    status = QtWidgets.QLabel(dialog)
    tool_guidance.set_note(
        status, tr("Select parts to preview their placement."),
        tr("Select parts to preview their placement. XYZ is local to the named destination assembly. "
        "A STEP file is imported into this document; a part from another saved document needs both "
        "documents saved first."))
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QtWidgets.QHBoxLayout()
    open_file = QtWidgets.QPushButton(tr("Open source file…"), dialog)
    place = QtWidgets.QPushButton(tr("Place"), dialog)
    move_placed = QtWidgets.QPushButton(tr("Move placed…"), dialog)
    move_placed.setEnabled(False)
    close = QtWidgets.QPushButton(tr("Cancel"), dialog)
    click_place = QtWidgets.QPushButton(tr("Click in the view to place"), dialog)
    click_place.setObjectName("FoamCADAssemblyInsertClickPlace")
    click_place.setCheckable(True)
    click_place.setToolTip(tr("The ghost follows the cursor; each click places one copy. Esc in the view stops."))
    layout.addWidget(click_place)
    for button in (open_file, place, move_placed, close):
        buttons.addWidget(button)
    layout.addLayout(buttons)
    current = []
    last_link = [None]
    move_after = [None]
    overlay = GuideOverlay()
    preview_timer = QtCore.QTimer(dialog)
    preview_timer.setSingleShot(True)
    preview_timer.setInterval(120)

    def selected_sources():
        return [current[sources.row(item)] for item in sources.selectedItems()]

    def position():
        return tuple(editor.value() for editor in coordinates)

    def update_preview():
        chosen = selected_sources()
        if not chosen:
            overlay.clear()
            status.setText(tr("Select a source part to preview its placement before Place."))
            return False
        try:
            activate_destination(assembly)
            overlay.show_insert(assembly, chosen[:PREVIEW_LIMIT], position())
        except Exception as exc:
            overlay.clear()
            dialog._foamcad_set_invalid(tr("Placement preview unavailable: {exc}").format(exc=kernel_words(exc)))
            return False
        shown = (tr("{count} source(s)").format(count=len(chosen)) if len(chosen) <= PREVIEW_LIMIT
                 else tr("the first {PREVIEW_LIMIT} of {count} sources").format(
                          PREVIEW_LIMIT=PREVIEW_LIMIT, count=len(chosen)))
        status.setText(tr("Ghost preview: {shown} at local XYZ {position} mm. Place commits; Cancel leaves the "
                          "assembly unchanged.").format(shown=shown, position=position()))
        return True

    def populate():
        overlay.clear()
        current[:] = _source_objects(assembly)
        sources.clear()
        for obj in current:
            foreign = obj.Document is not assembly.Document
            item = QtWidgets.QListWidgetItem(
                display_name(obj) + (f"   [{obj.Document.Name}]" if foreign else ""), sources)
            item.setToolTip(tr("Source identity: {items}").format(items=":".join(identity(obj))))
        filter_rows(search.text())

    def filter_rows(term):
        term = term.casefold()
        for index in range(sources.count()):
            sources.item(index).setHidden(term not in sources.item(index).text().casefold())

    def show_imported(imported):
        activate_destination(assembly)
        populate()
        for index, obj in enumerate(current):  # select what was just imported
            sources.item(index).setSelected(obj.Name in imported
                                            and obj.Document is assembly.Document)

    def open_clicked():
        try:
            imported = _open_source_file(dialog, assembly, import_step, keep_structure.isChecked(),
                                         then=show_imported)
            if imported is not None:
                show_imported(imported)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Could not open source: {exc}").format(exc=kernel_words(exc)))

    def place_clicked():
        chosen = selected_sources()
        if not chosen:
            dialog._foamcad_set_invalid(tr("Select one or more source parts first."))
            return
        if not update_preview():
            return
        preview_timer.stop()
        overlay.clear()
        status.setText(tr("Placing {count} source(s)…").format(count=len(chosen)))

        def placed(result):  # on the GUI thread, now or when the worker ends (2D.2); nothing waits here
            try:
                if result is None or not getattr(result, "succeeded", True):
                    dialog._foamcad_set_invalid(tr("Insert failed: {message}").format(
                                                    message=str(getattr(result, "message", ""))))
                    return
                created = [entity.identifier for entity in getattr(result, "created", ())
                           if getattr(entity, "identifier", None)]
                # PLAN-035 A2: the batch that made the assembly also lists the assembly and its joint group
                links = [name for name in created if is_occurrence(assembly.Document.getObject(name))]
                if not stays_open():  # OD-1: a single click inserts once
                    dialog.close()
                    return
                last_link[0] = links[0] if len(links) == 1 else None
                move_placed.setEnabled(last_link[0] is not None)
                close.setText(tr("Close"))
                dialog.setWindowTitle(tr("Insert part into {display_name}").format(
                    display_name=_title_name(assembly)))
                destination.setText(tr("Destination: {display_name}").format(display_name=display_name(assembly)))
                update_preview()  # repeat remains available at the same visible local pose
                fixed = (tr(" The first part is fixed (Fix / Float floats it).")
                         if any(name.startswith("GroundedJoint") for name in created) else "")
                status.setText(tr("Placed {count} source(s) into {display_name}.{fixed} Place again, change XYZ, "
                                  "or click in the view for the next copy.").format(
                                   count=len(chosen), display_name=display_name(assembly), fixed=fixed))
            except RuntimeError:  # the card was closed while the worker ran
                pass

        try:
            extra = {"rigid": True} if rigid.isChecked() else {}
            if insert_name.text().strip():
                extra["name"] = insert_name.text().strip()
            extra.update(insert_options(fix_first.isChecked(), mate_refs.isChecked(), configuration.text()))
            result = on_place(chosen, position(), **extra)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Insert failed: {exc}").format(exc=kernel_words(exc)))
            return
        if hasattr(result, "add_done_callback"):
            result.add_done_callback(lambda done: placed(done.result))
        else:
            placed(result)

    def move_clicked():
        move_after[0] = last_link[0]
        dialog.close()

    view_filter = [None, None]  # (viewport, filter) while click-to-place is on

    def view_event(watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.MouseMove:
            try:
                from .assembly_drop import drop_point
            except ImportError:  # pragma: no cover - standalone adapter audits
                from assembly_drop import drop_point
            point = drop_point(watched, event)
            if point is not None:
                for editor, value in zip(coordinates, local_point(assembly, point)):
                    editor.setValue(value)  # the ghost follows (preview timer)
            return False
        if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            return True  # the click places; it is not a selection pick
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
            QtCore.QTimer.singleShot(0, place_clicked)
            return True
        if kind == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
            click_place.setChecked(False)
            return True
        return False

    class _ViewFilter(QtCore.QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            try:
                return view_event(watched, event)
            except Exception:  # noqa: BLE001 - a view without a 3D point leaves the event alone
                return False

    def click_mode(on):
        viewport, flt = view_filter
        if viewport is not None:
            try:
                viewport.removeEventFilter(flt)
            except RuntimeError:  # the view closed first
                pass
            view_filter[:] = [None, None]
        if not on:
            return
        try:
            viewport = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
        except Exception:  # noqa: BLE001 - no 3D view: typed XYZ only
            click_place.setChecked(False)
            dialog._foamcad_set_invalid(tr("Open the assembly's 3D view to place by clicking."))
            return
        flt = _ViewFilter(dialog)
        viewport.setMouseTracking(True)
        viewport.installEventFilter(flt)
        view_filter[:] = [viewport, flt]
        status.setText(tr("Move the cursor in the view: the ghost follows. Click to place a copy; Esc stops."))

    search.textChanged.connect(filter_rows)
    sources.itemSelectionChanged.connect(lambda: preview_timer.start())
    for editor in coordinates:
        editor.valueChanged.connect(lambda _value: preview_timer.start())
    preview_timer.timeout.connect(update_preview)
    open_file.clicked.connect(open_clicked)
    place.clicked.connect(place_clicked)
    move_placed.clicked.connect(move_clicked)
    click_place.toggled.connect(click_mode)
    close.clicked.connect(dialog.reject)
    card_host.adopt(dialog, status, place)
    dialog._foamcad_fields = {"name": insert_name, "position_x": coordinates[0], "position_y": coordinates[1],
                              "position_z": coordinates[2], "rigid": rigid, "fix_first": fix_first,
                              "mate_references": mate_refs, "configuration": configuration, "sources": sources}
    populate()
    search.setFocus()

    def finished(_result=None):
        click_mode(False)
        preview_timer.stop()
        overlay.clear()
        if move_after[0] and on_move is not None:
            on_move(move_after[0])

    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.finished.connect(finished)
    beside_view(dialog, outside=True)  # M7 D-B051-4
    dialog.show()  # A5-03: non-modal, the view stays usable
    dialog.raise_()
    front(dialog)  # W3-E: it takes the keyboard (D9: one Esc closes it)
    return dialog


_JOINT_VALUE_LABELS = {
    "offset": "Offset along axis", "rotation": "Rotation about axis",
    "distance": "Distance", "distance2": "Distance 2", "angle": "Angle",
    "length_min": "Min length", "length_max": "Max length",
    "angle_min": "Min angle", "angle_max": "Max angle", "flip": "Flip",
}


def _joint_value_text(joint, name, unit):
    """Current native value of a joint card field, as ``'<number> <unit>'``."""
    if joint is None:
        return ""
    try:
        if name == "offset":
            value = joint.Offset2.Base.z
        elif name == "rotation":
            value = joint.Offset2.Rotation.getYawPitchRoll()[0]
        else:
            prop = JOINT_VALUE_FIELDS[name][1]
            if name.endswith(("_min", "_max")) and not getattr(joint, "Enable" + prop, False):
                return ""
            value = getattr(joint, prop)
        value = float(getattr(value, "Value", value))
        if name == "angle":  # as it is typed: between the two faces (PLAN-038 F-6-14)
            from foamcad.cad.assembly_operations import angle_of_faces  # noqa: PLC0415
            value = round(angle_of_faces(joint, value), 9)
    except (AttributeError, TypeError, ValueError):
        return ""
    return f"{value:g} {unit}"


def _suggested_joint_type(assembly, references, then=None):
    """(native joint type, explanation) the two picked references suggest, or None.

    MATE.INFER is instant today (instant-ops.json); if it is ever routed, the pending Receipt is not read here:
    the suggestion reaches ``then(suggestion)`` when it ends and this returns None (BUG-2421, instant-only site).
    """
    if len(references) < 2 or not references[0] or not references[1]:
        return None
    try:
        from .commands import invoke, pending, when_done
        result = invoke("CAD.ASSEMBLY.MATE.INFER", assembly=assembly.Name,
                        reference1=references[0], reference2=references[1])
        if pending(result):
            if then is not None:
                when_done(result, lambda ended: then(_suggestion(ended)))
            return None
        return _suggestion(result)
    except Exception:  # noqa: BLE001 - a hint only; the card opens on its default
        return None


def _suggestion(result):
    """The (native type, explanation) of a finished MATE.INFER result, or None."""
    try:
        from foamcad.cad.assembly_mates import NATIVE_TYPE
        payload = result.artifacts[-1].payload
        mate = payload["mate"]
        if not result.succeeded or not payload["supported"] and mate == "Distance":
            return None
        return NATIVE_TYPE[mate], suggestion_text(mate, NATIVE_TYPE[mate], payload["reason"])
    except Exception:  # noqa: BLE001 - a hint only; the card opens on its default
        return None


def suggestion_text(mate, native, reason) -> str:
    """M7 D-B053-5: the Suggested line names the joint type the card is set to when the mate is held by another
    native type ("Coincident (a Distance joint): ...", with Joint type on Distance); it named only the mate."""
    if mate == native:
        return f"{mate}: {reason}"
    return tr("{mate} (a {native} joint): {reason}").format(mate=tr(mate), native=tr(native), reason=reason)


def joint_relation_text(joint) -> str:
    """The joint's stored mate, with its flip (BUG-3690: Tangent and Symmetric are native Distance joints)."""
    mate = joint_data.mate_of(joint)
    return tr("{mate}, flipped").format(mate=tr(mate)) if joint_data.flip_of(joint) else tr(mate)


def joint_card(assembly, *, joint=None, references=(), on_apply, joints=()):
    """Joint type, references, offsets and connector swap in one keyboard card.

    ``joints`` (two or more native joints) opens the multi-edit form: suppression and the
    values every selected joint type accepts, applied to all of them; no type or connectors.
    """
    QtCore, QtWidgets = qt()
    multi = len(joints) > 1
    if multi:
        joint = joints[0]
    try:
        import JointObject  # type: ignore[import-not-found]
        joint_types = list(JointObject.JointTypes)
    except ImportError:
        joint_types = ["Fixed"]  # i18n-ok: joint type value
    dialog = QtWidgets.QDialog(FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADAssemblyJointCard")
    if multi:
        title = tr("Edit {count} joints in {assembly}").format(count=len(joints), assembly=_title_name(assembly))
    else:
        title = (tr("Edit joint in {assembly}") if joint else tr("Create joint in {assembly}")).format(
            assembly=_title_name(assembly))
    dialog.setWindowTitle(title)
    form = QtWidgets.QFormLayout(dialog)
    form.addRow(tr("Assembly"), QtWidgets.QLabel(display_name(assembly), dialog))
    kind = _choice_combo(dialog)
    kind.addItems(joint_types)
    existing_type = joint_data.shown_type(joint) if joint is not None else "Fixed"  # i18n-ok: joint type value
    if existing_type in joint_types:
        kind.setCurrentIndex(joint_types.index(existing_type))
    # A new joint opens on the type the two picks suggest, not on Fixed (A8, AS-1).
    hint = QtWidgets.QLabel("", dialog)
    hint.setObjectName("FoamCADJointSuggestion")
    hint.setWordWrap(True)

    def show_suggestion(found):  # a routed MATE.INFER ended after the card opened
        if not found:
            return
        try:
            if found[0] in joint_types:
                kind.setCurrentIndex(joint_types.index(found[0]))
            hint.setText(found[1])
            hint.setVisible(True)
            form.labelForField(hint).setVisible(True)
        except RuntimeError:  # the card was closed first
            pass

    suggested = _suggested_joint_type(assembly, references, then=show_suggestion) if joint is None else None
    if suggested and suggested[0] in joint_types:
        kind.setCurrentIndex(joint_types.index(suggested[0]))
    form.addRow(tr("Joint type"), kind)
    if joint is not None and not multi:  # D3: the relation chosen when it was made (native types hide Tangent etc.)
        relation = QtWidgets.QLabel(joint_relation_text(joint), dialog)
        relation.setObjectName("FoamCADJointRelation")
        form.addRow(tr("Relation"), relation)
    if multi:
        kind.setEnabled(False)
        kind.setVisible(False)
        form.labelForField(kind).setVisible(False)
        form.addRow(tr("Joints"), QtWidgets.QLabel(", ".join(j.Label for j in joints), dialog))
    form.addRow(tr("Suggested"), hint)
    hint.setText(suggested[1] if suggested else "")
    hint.setVisible(bool(suggested))
    form.labelForField(hint).setVisible(bool(suggested))
    # BUG-2794: each connector has a Pick button; with none armed a view pick fills the first empty connector.
    refs, picks, ref_rows = [], [], []
    for index in (0, 1):
        row = QtWidgets.QWidget(dialog)
        line = QtWidgets.QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        edit = QtWidgets.QLineEdit(row)
        edit.setObjectName(f"FoamCADJointReference{index + 1}")
        edit.setPlaceholderText(tr("OccurrenceName.Face1 or OccurrenceName"))
        edit.setAccessibleName(f"Connector {index + 1} reference")
        edit.setText(references[index] if len(references) > index else "")
        pick = QtWidgets.QPushButton(tr("Pick"), row)
        pick.setObjectName(f"FoamCADJointPick{index + 1}")
        pick.setCheckable(True)
        pick.setToolTip(tr("Pick connector {number} in the 3D view").format(number=index + 1))
        line.addWidget(edit, 1)
        line.addWidget(pick)
        refs.append(edit)
        picks.append(pick)
        ref_rows.append(row)
        form.addRow(tr("Connector {number}").format(number=index + 1), row)
    if multi:
        for row in ref_rows:
            row.setVisible(False)
            form.labelForField(row).setVisible(False)
    pick_state = {"armed": None, "observer": None}

    def arm(index):
        pick_state["armed"] = index
        for slot, button in enumerate(picks):
            button.blockSignals(True)
            button.setChecked(slot == index)
            button.blockSignals(False)

    def arm_next():
        arm(next((i for i, e in enumerate(refs) if not e.text().strip()), None))

    for slot, button in enumerate(picks):
        button.toggled.connect(lambda on, slot=slot: arm(slot if on else None))

    def take_pick(top, sub):
        """A view pick fills the armed connector, else the first empty one; then the next empty one is armed."""
        if multi or _quiet_selection():
            return
        reference = joint_pick_reference(top, sub)
        texts = [edit.text().strip() for edit in refs]
        if reference in texts:
            return
        slot = pick_state["armed"] if pick_state["armed"] is not None else next(
            (i for i, t in enumerate(texts) if not t), None)
        if slot is None:
            return
        refs[slot].setText(reference)
        arm_next()

    class _Picks:  # card-local selection observer (the mate card pattern)
        def addSelection(self, _doc, obj, sub, _point=None):  # noqa: N802 - selection observer API
            try:
                take_pick(obj, sub)
            except RuntimeError:  # the card closed under the event
                pass
    swap = QtWidgets.QPushButton(tr("Swap references"), dialog)
    def swap_references():
        first, second = refs[0].text(), refs[1].text()
        refs[0].setText(second)
        refs[1].setText(first)
    swap.clicked.connect(swap_references)
    form.addRow(tr("Orientation"), swap)
    if multi:
        swap.setVisible(False)
        form.labelForField(swap).setVisible(False)
    # Edit only: the native Suppressed flag keeps the joint in the tree and out of the solve.
    suppress = QtWidgets.QCheckBox(tr("Suppress (keep the joint, leave it out of the solve)"), dialog)
    suppress.setObjectName("FoamCADJointSuppressed")
    suppress.setAccessibleName("Joint suppressed")
    initial_suppressed = bool(joint is not None and all(getattr(j, "Suppressed", False)
                                                        for j in (joints if multi else [joint])))
    suppress.setChecked(initial_suppressed)
    if joint is not None and hasattr(joint, "Suppressed"):
        form.addRow(tr("State"), suppress)
    else:  # M7 D-B053-1: not in the form, it was drawn at the card's top left over the Assembly row
        suppress.setVisible(False)
    # Only the values the chosen native type actually solves with are shown.
    values, initial = {}, {}
    for name, (unit, _prop, _types) in JOINT_VALUE_FIELDS.items():
        if unit == "bool":
            edit = QtWidgets.QCheckBox(tr("Flip the moving part to the other side"), dialog)
        else:
            edit = QtWidgets.QLineEdit(dialog)
            edit.setPlaceholderText((tr("optional limit, e.g. 0 {unit}") if name.endswith(("_min", "_max"))
                                     else tr("e.g. 0 {unit}")).format(unit=unit))
            edit.setText(_joint_value_text(joint, name, unit))
            initial[name] = edit.text()
            if name == "offset":  # M7 D-B053-6: say which way the sign goes
                edit.setToolTip(tr("Distance along the joint axis (Z of the second reference's connector). The "
                                   "sign follows that axis: for a block seated on a plate face, +5 mm presses it "
                                   "5 mm into the plate and -5 mm lifts it 5 mm."))
        edit.setAccessibleName("Joint " + _JOINT_VALUE_LABELS[name])
        values[name] = edit
        form.addRow(tr(_JOINT_VALUE_LABELS[name]), edit)
    # P29-194 (upstream b0479c4b17): one click turns the moving part a quarter turn about the joint axis
    rotate90 = QtWidgets.QPushButton(tr("Rotate 90°"), dialog)
    rotate90.setObjectName("FoamCADJointRotate90")
    rotate90.setAccessibleName("Joint rotate 90 degrees")
    rotate90.setToolTip(tr("Add 90° to Rotation about axis (the moving part turns about the joint axis)"))
    rotate90.clicked.connect(lambda: values["rotation"].setText(rotated_90(values["rotation"].text())))
    form.insertRow(form.getWidgetPosition(values["rotation"])[0] + 1, "", rotate90)
    # Create only: lock the parts in the pose they already have instead of
    # snapping the two connectors together.
    keep = QtWidgets.QCheckBox(tr("Keep parts where they are (do not snap connectors)"), dialog)
    keep.setObjectName("FoamCADJointKeepPosition")
    keep.setAccessibleName("Joint keep position")
    if joint is None:
        form.addRow(tr("Position"), keep)
    else:
        keep.hide()  # BUG-4992: outside the form it is drawn over the first row
    joint_name = QtWidgets.QLineEdit(dialog)  # BUG-2794: the facade name key (create only)
    joint_name.setObjectName("FoamCADJointName")
    joint_name.setAccessibleName("Joint name")
    joint_name.setPlaceholderText(tr("named after its type"))
    if joint is None:
        form.addRow(tr("Name"), joint_name)
    else:
        joint_name.hide()

    def accepted_fields():
        if multi:
            common = set(joint_value_fields(joint_data.shown_type(joints[0])))
            for other in joints[1:]:
                common &= set(joint_value_fields(joint_data.shown_type(other)))
            return tuple(name for name in JOINT_VALUE_FIELDS if name in common)
        return joint_value_fields(kind.currentText())

    def adapt_fields():
        wanted = accepted_fields()
        for name, edit in values.items():
            edit.setVisible(name in wanted)
            label = form.labelForField(edit)
            if label is not None:
                label.setVisible(name in wanted)
        rotate90.setVisible("rotation" in wanted)
        if joint is None:
            shown = kind.currentText() in KEEP_POSITION_TYPES
            keep.setVisible(shown)
            label = form.labelForField(keep)
            if label is not None:
                label.setVisible(shown)

    def typed(name):
        """Visible field text with the field's unit supplied when omitted."""
        text = values[name].text().strip()
        if name not in accepted_fields() or not text:
            return ""
        unit = JOINT_VALUE_FIELDS[name][0]
        return text if any(c.isalpha() or c == "°" for c in text) else f"{text} {unit}"

    error = QtWidgets.QLabel(dialog)
    tool_guidance.set_note(
        error, tr("Previews are guides; Apply joint creates or edits the joint."),
        tr("Connector and offset previews are guides. Apply creates or edits the native joint; "
        "Joint diagnostics reports the degrees of freedom."))
    error.setWordWrap(True)
    try:
        from .commands_assembly_mates import _keep_whole
    except ImportError:  # pragma: no cover - standalone adapter audits
        from commands_assembly_mates import _keep_whole
    _keep_whole(error)  # BUG-4976: the end of a refusal was cut off
    form.addRow(error)
    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr("Apply joint"))
    form.addRow(buttons)
    overlay = GuideOverlay()
    preview_timer = QtCore.QTimer(dialog)
    preview_timer.setSingleShot(True)
    preview_timer.setInterval(120)

    def update_preview():
        if multi:
            return True
        try:
            message = overlay.show_joint(
                assembly, joint_type=kind.currentText(),
                reference1=refs[0].text().strip(), reference2=refs[1].text().strip(),
                distance=typed("offset") or typed("distance"),
                distance2=typed("distance2"), angle=typed("rotation") or typed("angle"))
        except Exception as exc:
            overlay.clear()
            dialog._foamcad_set_invalid(tr("Connector preview unavailable: {exc}").format(exc=kernel_words(exc)))
            return False
        dialog._foamcad_clear_invalid()
        error.setText(message)
        return bool(refs[0].text().strip() and refs[1].text().strip())

    def apply():
        first, second = (edit.text().strip() for edit in refs)
        if multi:
            first = second = "-"
        if not first or not second:
            dialog._foamcad_set_invalid(tr("Both connector references are required. "
                                        "Pick two components or type their object names."))
            return
        if pick_state.get("running") or not update_preview():
            return
        preview_timer.stop()  # BUG-4976: the one still due would write the guide text over a refusal
        params = {} if multi else {"joint_type": kind.currentText(), "reference1": first,
                                   "reference2": second}
        if joint is not None and suppress.isChecked() != initial_suppressed:
            params["suppressed"] = suppress.isChecked()
        if joint is None and keep.isChecked() and kind.currentText() in KEEP_POSITION_TYPES:
            params["keep_position"] = True
        if joint is None and joint_name.text().strip():
            params["name"] = joint_name.text().strip()
        applicable = accepted_fields()
        for name, (unit, _prop, _types) in JOINT_VALUE_FIELDS.items():
            if name not in applicable:
                continue
            if unit == "bool":
                if values[name].isChecked():
                    params[name] = True
                continue
            text = typed(name)
            if joint is not None and values[name].text() == initial[name]:
                continue  # unchanged on edit: leave the native value alone
            if not text:
                if name.endswith(("_min", "_max")) and initial[name]:
                    params[name] = None  # cleared limit
                continue
            try:
                params[name] = Quantity(_quantity_value(text, unit), unit)
            except Exception as exc:
                dialog._foamcad_set_invalid(f"{tr(_JOINT_VALUE_LABELS[name])}: {kernel_words(exc)}")
                return
        try:
            result = on_apply(params)
        except Exception as exc:
            dialog._foamcad_set_invalid(tr("Joint could not be applied: {exc}").format(exc=kernel_words(exc)))
            return
        if not hasattr(result, "add_done_callback"):
            dialog.accept()
            return
        pick_state["running"] = result  # BUG-4976: in a worker; the card waits, as it closed over a refusal

        def applied(receipt):
            try:
                from .commands_assembly import refusal
            except ImportError:  # pragma: no cover - standalone adapter audits
                from commands_assembly import refusal
            pick_state["running"] = None
            why = refusal(receipt)
            try:
                if why:
                    dialog._foamcad_set_invalid(tr("Joint could not be applied: {exc}").format(exc=why))
                else:
                    dialog.accept()
            except RuntimeError:  # the card was closed while the worker ran
                pass
        result.add_done_callback(applied)

    card_host.adopt(dialog, error, buttons.button(QtWidgets.QDialogButtonBox.Ok))
    buttons.accepted.connect(lambda: dialog._foamcad_commit(apply))
    buttons.rejected.connect(dialog.reject)
    dialog._foamcad_fields = {"joint_type": kind, "reference1": refs[0], "reference2": refs[1],
                              **dict(values)}
    if joint is None:
        dialog._foamcad_fields.update(name=joint_name, keep_position=keep)
    else:
        dialog._foamcad_fields["suppressed"] = suppress
    if not multi:
        arm_next()
        try:
            pick_state["observer"] = _Picks()
            # BUG-3465: resolve 0 (the top object and full sub-path, "Asm" + "LC.PartC.Face3"); the default
            # resolved a pick to the leaf ("PartC" + "Face3"), which names no component of the assembly
            FoamGui.Selection.addObserver(pick_state["observer"], 0)
        except Exception:  # noqa: BLE001 - no selection service (adapter audits): typed references only
            pick_state["observer"] = None
    kind.currentIndexChanged.connect(lambda _index: (adapt_fields(), preview_timer.start()))
    adapt_fields()
    for edit in (*refs, *(e for e in values.values() if hasattr(e, "textChanged"))):
        edit.textChanged.connect(lambda _text: preview_timer.start())
    preview_timer.timeout.connect(update_preview)
    preview_timer.start()

    def finished(_result=None):
        preview_timer.stop()
        overlay.clear()
        waiting = pick_state.get("running")
        if waiting is not None:  # Esc or Cancel while the worker computes: nothing is applied, as in the options forms
            try:
                from .options_host import cancelled_apply_text
                from .statusbar import user_warning
            except ImportError:  # pragma: no cover - standalone adapter audits
                from options_host import cancelled_apply_text
                from statusbar import user_warning
            waiting.cancel()
            user_warning(cancelled_apply_text(title))
        observer, pick_state["observer"] = pick_state["observer"], None
        if observer is not None:
            try:
                FoamGui.Selection.removeObserver(observer)
            except Exception:  # noqa: BLE001 - already gone with the document
                pass

    dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
    dialog.finished.connect(finished)
    return _exec(dialog)  # the card (A5-06: the double-click editor reports it opened)


def insert_options(fix_first=True, mate_references=False, configuration=""):
    """BUG-2988: the Insert picker's fix_first / mate_references / configuration as INSERT keys (pure)."""
    out = {"fix_first": bool(fix_first)}
    if mate_references:
        out["mate_references"] = True
    if str(configuration or "").strip():
        out["configuration"] = str(configuration).strip()
    return out


def rotated_90(text):
    """P29-194: the Rotation about axis text a quarter turn further, wrapped into [0, 360) degrees (pure).

    Blank reads as 0 deg; a value that does not parse is returned unchanged so the card's own check reports it.
    """
    import math  # noqa: PLC0415

    text = str(text or "").strip()
    try:
        bare = text and not any(char.isalpha() or char == "°" for char in text)
        current = _quantity_value(text + " deg" if bare else text, "deg") if text else 0.0
    except Exception:  # noqa: BLE001 - the card's Apply names the bad value
        return text
    return f"{math.fmod(float(current) + 90.0, 360.0):g} deg"  # i18n-ok: a quantity the card parses, not display text


def joint_pick_reference(top, sub):
    """A view pick (selection object, sub-path) as the connector text the joint facade resolves (BUG-2794)."""
    sub = str(sub or "").rstrip(".")
    return str(top) + ("." + sub if sub else "")


def _quiet_selection():
    """True while a preview clears and restores the selection (toolmode._FIRING): not a user pick."""
    try:
        from . import toolmode  # noqa: PLC0415
    except ImportError:  # pragma: no cover - standalone adapter audits
        try:
            import toolmode  # type: ignore[no-redef]  # noqa: PLC0415
        except ImportError:
            return False
    return bool(getattr(toolmode, "_FIRING", [False])[0])


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
