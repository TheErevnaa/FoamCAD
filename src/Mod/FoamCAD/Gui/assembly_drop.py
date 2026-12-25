# SPDX-License-Identifier: LGPL-2.1-or-later
"""Drop model files from the file manager into an assembly (BUG-1042).

Dropping a STEP/IGES/BREP/mesh file (or a FoamCAD document) on the main window while the active document has an
assembly inserts it as a *component* of that assembly instead of importing loose bodies, as SolidWorks, Fusion and
Onshape do. The drop is three facade steps on the same path as the buttons:

1. ``DOC.IMPORT.*`` reads the file (skipped for a FoamCAD document, whose objects are linked from the other file);
2. ``CAD.ASSEMBLY.INSERT`` links the new bodies into the assembly at the drop point, with
   ``mate_references`` when a part carries mate references (mate on drop) and ``configuration`` when the part has
   configurations and the user picks one (a list appears; Cancel keeps the part's own state);
3. nothing else: the insert is one undo step, so one Ctrl+Z removes the component and its mates.

Hold Shift while dropping to import loose bodies as before. ``plan_drop`` is pure and covered by
``Test/test_assembly_drop.py``; the Qt/facade half is ``drop_into_assembly``.
"""

from __future__ import annotations

import os
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

#: file suffixes inserted as components (the open router's foreign formats; a native document links by name)
MODEL_SUFFIXES = (".step", ".stp", ".iges", ".igs", ".brep", ".brp")
NATIVE_SUFFIXES = (".foamcad", ".fcstd")
#: the mesh formats import as meshes/shells, which cannot be linked as parts; they keep the plain import
LOOSE_SUFFIXES = (".stl", ".obj", ".glb", ".gltf")


def plan_drop(paths, assemblies, selected=None, shift=False, saved=True) -> dict:
    """What a drop of ``paths`` does.

    ``assemblies`` are the names of the assemblies of the active document, ``selected`` the one selected (or
    active), ``shift`` whether Shift was held, ``saved`` whether the active document has a file (a link into
    another document needs both saved). Returns ``{action, assembly, items, skipped, reason}``; action is
    ``insert`` or ``import`` (the open router's normal route).
    """
    plan = {"action": "import", "assembly": None, "items": [], "skipped": [], "reason": ""}
    if shift:
        plan["reason"] = "Shift held: import as loose bodies"
        return plan
    assemblies = list(assemblies)
    if not assemblies:
        plan["reason"] = "the document has no assembly"
        return plan
    if selected in assemblies:
        target = selected
    elif len(assemblies) == 1:
        target = assemblies[0]
    else:
        plan["reason"] = "several assemblies and none selected: select one first"
        return plan
    for path in paths:
        suffix = os.path.splitext(path)[1].lower()
        if suffix in MODEL_SUFFIXES:
            plan["items"].append({"path": path, "kind": "import"})
        elif suffix in NATIVE_SUFFIXES:
            if saved:
                plan["items"].append({"path": path, "kind": "document"})
            else:
                plan["skipped"].append((path, tr(
                    "save this document first: a link into another document needs both saved")))
        else:
            plan["skipped"].append((path, tr("not a part format an assembly can link")))
    if plan["items"]:
        plan.update(action="insert", assembly=target)
    else:
        plan["reason"] = "no droppable part file"
    return plan


def insert_params(assembly, sources, position=None, mate_references=False, configuration="", source_document=None):
    """The ``CAD.ASSEMBLY.INSERT`` parameters for dropped parts."""
    params = {"assembly": assembly, "fix_first": True}  # PLAN-021 A5-04: the first part of an empty assembly is fixed
    if source_document:
        params["sources"] = [{"object": name, "document": source_document} for name in sources]
    elif len(sources) == 1:
        params["source"] = sources[0]
    else:
        params["sources"] = list(sources)
    if position is not None:
        params["position"] = list(position)
    if mate_references:
        params["mate_references"] = True
    if configuration:
        params["configuration"] = configuration
    return params


# -- Qt / facade half -----------------------------------------------------------------------------------------


def _assemblies(document):  # pragma: no cover - needs a document
    return [o.Name for o in document.Objects if o.TypeId == "Assembly::AssemblyObject"]


def _selected_assembly():  # pragma: no cover - needs a GUI session
    import FoamGui  # noqa: PLC0415

    for obj in FoamGui.Selection.getSelection():
        if obj.TypeId == "Assembly::AssemblyObject":
            return obj.Name
    return None


def wants(paths, shift=False) -> bool:  # pragma: no cover - needs a document
    """Whether the drop is an insert into an assembly (the open router asks before it consumes the drop)."""
    import FoamApp  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        return False
    plan = plan_drop(paths, _assemblies(document), _selected_assembly(), shift, bool(document.FileName))
    return plan["action"] == "insert"


def _drop_position(point):  # pragma: no cover - GUI
    from foamcad.facade.envelope import Quantity  # noqa: PLC0415

    return None if point is None else [Quantity(float(c), "mm") for c in point]


def _choose_configuration(part):  # pragma: no cover - GUI
    """Ask which configuration to pin when the part has some; '' when it has none or the user cancels, None when the
    document went meanwhile."""
    from foamcad.cad import occurrence_config  # noqa: PLC0415

    try:
        names = sorted(row["name"] for row in occurrence_config.configurations_of(part)["configurations"])
    except Exception:  # noqa: BLE001 - a part without a configuration table
        names = []
    if not names:
        return ""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    try:
        from PySide import QtWidgets  # noqa: PLC0415
    except ImportError:
        from PySide6 import QtWidgets  # type: ignore[no-redef]  # noqa: PLC0415
    from .options_host import document_left  # noqa: PLC0415

    before = FoamApp.ActiveDocument
    choice, ok = QtWidgets.QInputDialog.getItem(
        FoamGui.getMainWindow(), tr("Configuration"), tr("%s has configurations. Insert as:") % part.Label,
        ["(as modelled)"] + names, 0, False)
    if document_left(before):  # BUG-5047
        return None
    return choice if ok and choice != "(as modelled)" else ""


def drop_into_assembly(paths, point=None, shift=False):  # pragma: no cover - GUI
    """Run the drop. Returns the number of files handled."""
    import FoamApp  # noqa: PLC0415

    try:
        from .commands import invoke_then  # noqa: PLC0415
        from .open_router import IMPORT_OPS  # noqa: PLC0415
        from .statusbar import user_error, user_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat module path
        from commands import invoke_then  # type: ignore  # noqa: PLC0415
        from open_router import IMPORT_OPS  # type: ignore  # noqa: PLC0415
        from statusbar import user_error, user_message  # type: ignore  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    plan = plan_drop(paths, _assemblies(document), _selected_assembly(), shift, bool(document.FileName))
    for path, why in plan["skipped"]:
        user_error("[FoamCAD] %s: %s\n" % (os.path.basename(path), why))
    assembly = plan["assembly"]
    position = _drop_position(point)

    def insert(sources, source_document=None):
        parts = [document.getObject(n) if source_document is None else FoamApp.getDocument(source_document).getObject(n)
                 for n in sources]
        part = parts[0] if parts else None
        refs = any(getattr(p, "FoamCADMateRefs", "") for p in parts if p is not None)
        configuration = _choose_configuration(part) if len(parts) == 1 and part is not None else ""
        if configuration is None:
            return

        def done(result):
            if result is None:
                return
            if not result.succeeded:
                user_error(tr("[FoamCAD] Insert refused: %s\n") % kernel_words(result.message or result.status))
            else:
                user_message(tr("[FoamCAD] inserted %s into %s\n") % (", ".join(sources), assembly))

        invoke_then("CAD.ASSEMBLY.INSERT", done, **insert_params(
            assembly, sources, position, refs, configuration, source_document))

    handled = 0
    for item in plan["items"]:
        path = item["path"]
        handled += 1
        if item["kind"] == "document":
            other = FoamApp.openDocument(path)
            FoamApp.setActiveDocument(document.Name)  # opening a file makes it the active one; the part goes in here
            bodies = [o.Name for o in other.RootObjects if hasattr(o, "Shape") and not o.Shape.isNull()]
            if not bodies:
                user_error(tr("[FoamCAD] %s has no body to insert\n") % os.path.basename(path))
                continue
            insert(bodies, other.Name)
            continue
        op = IMPORT_OPS[os.path.splitext(path)[1].lower()]

        def imported(result, path=path):
            if result is None or not (result.succeeded or result.needs_review):
                user_error(tr("[FoamCAD] import of %s did not succeed\n") % os.path.basename(path))
                return
            names = [ref.identifier for ref in result.created if document.getObject(ref.identifier) is not None]
            if names:
                insert(names)

        invoke_then(op, imported, path=path)
    return handled


def drop_point(widget, event):  # pragma: no cover - GUI
    """The model point under the drop on the active 3D view's focal plane, or None."""
    import FoamGui  # noqa: PLC0415

    try:
        from .statusbar import _to_coin  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from statusbar import _to_coin  # type: ignore[no-redef]  # noqa: PLC0415
    try:
        view = FoamGui.ActiveDocument.ActiveView
        pos = event.position().toPoint()
        target = view.graphicsView() if hasattr(view, "graphicsView") else None
        if target is not None:
            pos = target.mapFromGlobal(widget.mapToGlobal(pos))
        x, y = _to_coin(view, target, pos.x(), pos.y())  # BUG-3048: Coin pixels, y up
        point = view.getPointOnFocalPlane(int(x), int(y))
        return (point.x, point.y, point.z)
    except Exception:  # noqa: BLE001 - no 3D view under the drop: the origin
        return None
