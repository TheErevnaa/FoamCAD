# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 wave V: what the viewport right-click menu contains.

The pure half (above the runtime divider) imports no FoamCAD and no Qt, so the
rules are unit-tested in plain CPython (`Test/test_viewport_menu.py`):

* `context_target(selection, hit, filter_name, armed)` -- section 3.1. Which
  selection the right-click acts on. Order: filter first (promote or reject),
  then containment, then replace-or-keep. Returns
  ``(new_selection, scope, prompt)``.
* `menu_model(selection, scope, state)` -- sections 3.2 / 3.4 / 3.5 / 3.6 / 4.3.
  The ordered rows of the menu as `Row` tuples.

Selection model: a tuple of `Pick(document, object, subname, typeid, label)`.
``subname`` is FoamCAD's sub-name path: ``""`` (whole object), ``"Face3"``,
``"Link.Face3"`` (a face inside a link/component) or ``"Link."`` (the
component itself). `picks_from_entries` converts a `getSelectionEx()` result.

Rows: ``Row(label, key, enabled, reason, children)``.
``key`` is a registered command name (``"FoamCAD_Pull"``, ``"Std_ViewFitSelection"``)
or ``"@name"`` for a viewport action handled by `activate` below. Special keys:
``"title"`` (disabled heading), ``"-"`` (separator), ``"submenu"`` (see
``children``), ``"@select_through"`` (the caller replaces it with its own
candidates submenu). The runtime half renders a model (`populate_menu`) and
runs a key (`activate`) so the caller needs no per-row code.

``state`` (a dict, every key optional) describes the session:
``workflow`` ("model"/"cfd"), ``active`` (set of command names whose
IsActive() is true; ``None`` means all), ``any_hidden``, ``isolated``,
``assembly_isolated``, ``candidates`` (picks stacked under the cursor),
``repeat`` ((command, text) of the last tool), ``multisel`` (set of
multi-selection rows the commands support, see `MULTISEL_KEYS`),
``planar_face``, ``can_edit_feature``, ``features`` (set of optional feature
flags such as "transparency", "hide_faces", "focus").
"""

from __future__ import annotations

from typing import NamedTuple

try:
    from .minibar import (_TABLES, MULTI_EDGE_ACTIONS, MULTI_FACE_ACTIONS, SHARED_DEFINITION, actions_for, link_path,
                          linked_on_path, refine_kind)
    from .selection_tools import parse_filter
    from .toolmode import kind_of
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from minibar import (_TABLES, MULTI_EDGE_ACTIONS, MULTI_FACE_ACTIONS, SHARED_DEFINITION,  # type: ignore[no-redef]
                         actions_for, link_path, linked_on_path, refine_kind)
    from selection_tools import parse_filter  # type: ignore[no-redef]
    from toolmode import kind_of  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


class Pick(NamedTuple):
    document: str
    object: str
    subname: str = ""
    typeid: str = ""
    label: str = ""
    #: BUG-3776: whether the sub-name passes through a link occurrence, resolved on the document
    #: (`minibar.linked_on_path`); None (a pick built without its document) falls back to the sub-name alone.
    linked: object = None


class Row(NamedTuple):
    label: str
    key: str
    enabled: bool = True
    reason: str = ""
    children: tuple = ()


SEPARATOR = Row("", "-")
SELECT_THROUGH = Row("Select through", "@select_through")

#: Multi-selection rows a command module may report as supported (V5).
MULTISEL_KEYS = ("faces_offset", "faces_fill", "edges_round", "edges_chamfer", "merge_n", "subtract_n")

_LINK_TYPES = ("App::Link", "Assembly::AssemblyLink")
_SUBELEMENT_KINDS = ("Face", "Edge", "Vertex")
#: BUG-2806/2807: the refined scopes of a datum, a whole sketch and a sketch edge (`minibar.refine_kind`).
_REFINED_SCOPES = ("Datum", "Sketch", "SketchEdge")
_PLANE_TYPES = ("App::Plane", "PartDesign::Plane", "Part::DatumPlane")
#: BUG-2881: the row that hands the 3D view's right button back to the standard view menu.
STANDARD_MENU_ROW = "Use the standard view menu"

#: BUG-2879: no menu taller than 768 px. About 24 px a row and 9 px a separator (Windows, 100 %);
#: 28 rows + 8 separators = 744 px, under 768 with the frame.
ROW_PX = 24
SEPARATOR_PX = 9
MAX_TOP_ROWS = 28
MAX_MENU_PX = 768

VIEW_ACTIONS = (("Isometric", "Std_ViewIsometric"), ("Front", "Std_ViewFront"),
                ("Top", "Std_ViewTop"), ("Right", "Std_ViewRight"),
                ("Fit all", "Std_ViewFitAll"))
DRAW_STYLES = (("As is", "Std_DrawStyleAsIs"), ("Shaded", "Std_DrawStyleShaded"),
               ("Flat lines", "Std_DrawStyleFlatLines"), ("Wireframe", "Std_DrawStyleWireframe"),
               ("Hidden line", "Std_DrawStyleHiddenLine"), ("No shading", "Std_DrawStyleNoShading"),
               ("Points", "Std_DrawStylePoints"))


def draw_style_action(actions, name):
    """The Std_DrawStyle action named ``name``: one of the group's own actions (what Command.getAction()
    returns for an action group), or a child of an action's submenu; None if neither has it (P24-W4CELLS-010)."""
    for action in actions:
        if action.objectName() == name:
            return action
        for child in action.menu().actions() if action.menu() else ():
            if child.objectName() == name:
                return child
    return None


# ------------------------------------------------------------- pick helpers

def path_of(subname: str) -> str:
    """The link path of a sub-name: ``"Link.Face3"`` -> ``"Link."``; ``"Face3"`` -> ``""``.

    A mapped element name (``";g1;SKT.Edge1"``) is not a path (BUG-2807: a sketch edge).
    """
    return link_path(subname)


def element_of(subname: str) -> str:
    """The sub-element at the end of a sub-name, ``""`` for an object/component path."""
    return subname[subname.rfind(".") + 1:] if subname else ""


def old_style(subname: str) -> str:
    """BUG-4583: a sub-name with its mapped element names left out: ``";#7:1;FIL.Face26"`` -> ``"Face26"``.

    The live selection keeps the new-style name of a face of a filleted or fused body; a 3D view pick names it
    the old way.
    """
    return path_of(subname) + element_of(subname)


def kind_of_item(pick: Pick) -> str:
    """Face / Edge / Vertex / Component / Folder / Body, the pick vocabulary of `toolmode`."""
    element = element_of(pick.subname)
    if element:
        return kind_of(element)
    if pick.subname:  # a path such as "Link." names a component occurrence
        return "Component"
    if pick.typeid in _LINK_TYPES:
        return "Component"
    if pick.typeid == "App::DocumentObjectGroup":
        return "Folder"
    return "Body"


def menu_kind(pick: Pick) -> str:
    """`kind_of_item` made specific for a datum, a whole sketch and a sketch edge (BUG-2806/2807).

    A pick inside a link path keeps its kind: the type id is the root's, not the picked object's.
    """
    kind = kind_of_item(pick)
    return kind if path_of(pick.subname) else refine_kind(kind, pick.typeid)


def owner_key(pick: Pick) -> tuple:
    """The whole object/occurrence a pick belongs to: ``(document, object, link path)``."""
    return (pick.document, pick.object, path_of(pick.subname))


def display_name(pick: Pick) -> str:
    return pick.label or pick.object


def scope_of(selection) -> str:
    """``"Empty"``, one kind (``"Face"``...), or ``"Mixed"``."""
    kinds = {menu_kind(p) for p in selection}
    if not kinds:
        return "Empty"  # i18n-ok: scope code
    return kinds.pop() if len(kinds) == 1 else "Mixed"  # i18n-ok: scope code


def picks_from_entries(entries) -> tuple:
    """`Selection.getSelectionEx()` -> picks (duck-typed; one pick per sub-element)."""
    picks = []
    for entry in entries or ():
        obj = getattr(entry, "Object", None)
        if obj is None:
            continue
        document = getattr(getattr(obj, "Document", None), "Name", getattr(entry, "DocumentName", ""))
        typeid = str(getattr(obj, "TypeId", ""))
        label = str(getattr(obj, "Label", "") or obj.Name)
        names = list(getattr(entry, "SubElementNames", ()) or ())
        for name in names or [""]:
            picks.append(Pick(document, obj.Name, name, typeid, label, bool(name) and linked_on_path(obj, name)))
    return tuple(picks)


# ------------------------------------------------------ the target rule (3.1)

def contained(hit: Pick, selected: Pick) -> bool:
    """Whether *hit* lies inside *selected*: same sub-element, its whole object, or a path ancestor.

    Compared on ``(document, object, sub-name path)``, never on the object name
    alone, so a face of one link occurrence is not inside another occurrence.
    """
    if hit.document != selected.document or hit.object != selected.object:
        return False
    sub, prefix = old_style(hit.subname), old_style(selected.subname)  # BUG-4583
    if sub == prefix:
        return True
    return prefix == "" or (prefix.endswith(".") and sub.startswith(prefix))


def _filter_hit(hit: Pick, modes) -> tuple:
    """Apply the selection filter to *hit*: ``(pick or None, note)``; None means rejected."""
    if "Smart" in modes:
        return hit, ""
    kind = kind_of_item(hit)
    if kind in modes:
        return hit, ""
    if kind in _SUBELEMENT_KINDS and element_of(hit.subname):
        prefix = path_of(hit.subname)
        promoted = Pick(hit.document, hit.object, prefix, hit.typeid, hit.label)
        if "Body" in modes:
            return promoted, tr("Body filter: selected {display_name}").format(display_name=display_name(hit))
        if "Component" in modes and prefix:
            return promoted, tr("Component filter: selected {display_name}").format(display_name=display_name(hit))
    return None, ""


def _same(a: Pick, b: Pick) -> bool:
    return (a.document, a.object, old_style(a.subname)) == (b.document, b.object, old_style(b.subname))


def in_reach(hit: Pick, candidates) -> list:
    """BUG-3260: the picks under the cursor at the hit's own depth: *candidates* (front to back) up to the first
    face that is not the hit. On a face's boundary its edges and vertices are in reach; what lies behind it is not."""
    reach = []
    for pick in candidates or ():
        if pick is None:
            continue
        if kind_of_item(pick) == "Face" and not _same(pick, hit):
            break
        reach.append(pick)
    return reach


def context_target(selection, hit, filter_name="Smart", armed=False, candidates=(), preselected=None) -> tuple:
    """PLAN-016 3.1 / Q1 / Q9: ``(new_selection, scope, prompt)`` for a right-click.

    * a tool is armed: nothing changes (scope ``"Armed"``);
    * no hit: the selection is kept;
    * hit rejected by the filter (Q9): selection kept, prompt says so;
    * hit contained in the (filtered) selection: the whole selection is kept;
    * BUG-3260: an edge or vertex of the selection in reach of the hit (*candidates*, front to back; on a
      silhouette line the face and its edge tie and the pick returns the face): the selection is kept;
    * BUG-3260: the pre-selected (highlighted) element is in reach: it is the hit;
    * otherwise: the selection is replaced by the (filtered) hit.
    """
    selection = tuple(selection or ())
    if armed:
        return selection, "Armed", ""  # i18n-ok: scope code
    if hit is None:
        return selection, scope_of(selection), ""
    modes = parse_filter(filter_name)
    reach = in_reach(hit, candidates)
    if not any(contained(hit, item) for item in selection):
        for pick in reach:
            near, _note = _filter_hit(pick, modes)
            if (near is not None and kind_of_item(pick) in ("Edge", "Vertex")
                    and any(contained(near, item) for item in selection)):
                return selection, scope_of(selection), ""
        if preselected is not None and any(_same(preselected, pick) for pick in reach):
            hit = preselected
    accepted, note = _filter_hit(hit, modes)
    if accepted is None:
        text = hit.object + ("." + hit.subname if hit.subname else "")
        return selection, scope_of(selection), tr("Selection filter %s rejected %s") % (filter_name, text)
    if any(contained(accepted, item) for item in selection):
        return selection, scope_of(selection), note
    new = (accepted,)
    return new, scope_of(new), note


# ------------------------------------------------------------ the model (3.2+)

def _plural(count, word):
    return "%d %s" % (count, word if count == 1 else (word[:-1] + "ies" if word.endswith("y") else word + "s"))


def _owners(selection) -> list:
    seen = []
    for item in selection:
        key = owner_key(item)
        if key not in seen:
            seen.append(key)
    return seen


#: BUG-2459: a selection kind in the plural (the menu heading); the kinds stay codes.
_PLURAL_WORDS = {"Face": "faces", "Edge": "edges", "Vertex": "vertices", "Body": "bodies", "Component": "components",
                 "Folder": "folders", "Datum": "datums", "Sketch": "sketches", "SketchEdge": "sketch edges"}
_SCOPE_WORDS = {"SketchEdge": "Sketch edge"}


def title_of(selection, scope) -> str:
    """The heading: ``Face: Box``, ``3 faces — Box``, ``Faces on 2 bodies``..."""
    items = tuple(selection)
    if not items:
        return ""
    owners = _owners(items)
    kinds = [menu_kind(i) for i in items]
    if scope == "Mixed":
        return tr("%d selected — Mixed selection") % len(items)
    plural = tr(_PLURAL_WORDS.get(scope, scope.lower() + "s"))
    if len(items) == 1:
        return "%s: %s" % (tr(_SCOPE_WORDS.get(scope, scope)), display_name(items[0]))  # i18n-ok: layout
    if scope in _SUBELEMENT_KINDS + ("SketchEdge",):
        if len(owners) == 1:
            return "%d %s — %s" % (len(items), plural, display_name(items[0]))  # i18n-ok: layout
        return tr("%s on %d bodies") % (plural.capitalize(), len(owners))
    return "%d %s" % (len(kinds), plural)  # i18n-ok: layout


def _active(state, command) -> bool:
    """Commands must be registered and active; ``@`` viewport actions are always available."""
    active = state.get("active")
    return active is None or command.startswith("@") or command in active


def _commands(state, rows):
    """Rows of (label, command[, icon]) -> Row, dropping commands that are not active."""
    return [Row(row[0], row[1]) for row in rows if _active(state, row[1])]


def _ops_rows(items, scope, state) -> list:
    workflow = state.get("workflow", "model")
    multisel = set(state.get("multisel") or ())
    owners = _owners(items)
    count = len(items)
    rows = []
    if scope in ("Face", "Edge", "Vertex", "Body", "Component") + _REFINED_SCOPES and count == 1:
        rows = [Row(r[0], r[1]) for r in actions_for((scope,), workflow)]
    elif scope == "Face":
        if len(owners) == 1:
            rows = [Row(r[0], r[1]) for r in MULTI_FACE_ACTIONS]
        else:
            rows = [Row(*r) for r in (("Offset", "FoamCAD_OffsetFace"), ("Fill", "FoamCAD_Fill"))
                    if {"Offset": "faces_offset", "Fill": "faces_fill"}[r[0]] in multisel]
            rows.append(Row("Measure", "FoamCAD_Measure"))
    elif scope == "Edge":
        if len(owners) == 1:
            rows = [Row(r[0], r[1]) for r in MULTI_EDGE_ACTIONS]
        else:
            rows = [Row(*r) for r in (("Round", "FoamCAD_Fillet"), ("Chamfer", "FoamCAD_Chamfer"))
                    if {"Round": "edges_round", "Chamfer": "edges_chamfer"}[r[0]] in multisel]
            rows.append(Row("Measure", "FoamCAD_Measure"))
    elif scope == "Body" and count == 2:
        rows = [Row("Combine", "FoamCAD_DirectCombineMerge")]
    elif scope == "Body" and count >= 3:
        if "merge_n" in multisel:
            rows.append(Row("Combine", "FoamCAD_DirectCombineMerge"))
        if "subtract_n" in multisel:
            rows.append(Row("Subtract", "FoamCAD_DirectCombineSubtract"))
    elif scope in ("Vertex", "Mixed", "Body", "Component") + _REFINED_SCOPES:
        rows = [Row("Measure", "FoamCAD_Measure")] if scope in ("Vertex", "Mixed", "SketchEdge") else []
    if scope == "Mixed" and not any(r.key == "FoamCAD_Measure" for r in rows):
        rows.append(Row("Measure", "FoamCAD_Measure"))
    return [r for r in rows if _active(state, r.key)]


def _face_rows(items, state) -> list:
    rows = []
    if _active(state, "FoamCAD_AlignToSelection"):
        rows.append(Row("Look at", "FoamCAD_AlignToSelection"))
    if len(items) == 1:
        if state.get("planar_face", True) and _active(state, "FoamCAD_CreateSketch"):
            rows.append(Row("Sketch on face", "FoamCAD_CreateSketch"))
        if _active(state, "FoamCAD_CreateDatum"):
            rows.append(Row("Plane from face", "@plane_from_face"))
        if _active(state, "FoamCAD_SectionPanel"):
            rows.append(Row("Section view", "FoamCAD_SectionPanel"))
    return rows


#: A6-30: region and prepare tools on a right-click, by what is picked (command, label).
_REGION_ROWS = {
    "Face": (("Name Surface", "FoamCAD_NameSurface"), ("Protect Faces", "FoamCAD_PrepProtect"),
             ("Regions list", "FoamCAD_NamedRegionsPanel")),
    "Body": (("Name Volume", "FoamCAD_NameVolume"), ("Auto-Prep", "FoamCAD_PrepAuto"),
             ("Cap Openings", "FoamCAD_PrepCapOpening"), ("Regions list", "FoamCAD_NamedRegionsPanel")),
}


def region_rows(scope, state) -> list:
    """A6-30: the "Regions and Prepare" submenu for a face or body pick; empty when none of its commands is active."""
    rows = [Row(label, command) for label, command in _REGION_ROWS.get(scope, ()) if _active(state, command)]
    # "and", not "&": a QMenu title reads "&" as a mnemonic marker (seen live as "Regions  Prepare").
    return [Row("Regions and Prepare", "submenu", children=tuple(rows))] if rows else []


def _focus_rows(items, state) -> list:
    """F2 / F4 (V7's `face_focus`): focus on the picked faces, or hide the rest of their part."""
    rows = []
    if _active(state, "FoamCAD_FocusFaces"):
        rows.append(Row("Focus on faces", "FoamCAD_FocusFaces"))
    if _active(state, "FoamCAD_FocusFacesTransparent"):
        rows.append(Row("Focus on faces (ghost others)", "FoamCAD_FocusFacesTransparent"))
    if len(_owners(items)) == 1 and _active(state, "FoamCAD_FocusOtherFaces"):
        rows.append(Row("Hide other faces of this part", "FoamCAD_FocusOtherFaces"))
    return rows


def hide_targets(items) -> list:
    """``targets`` of CAD.VISIBILITY.FACES hiding the picked faces: one ``{object, faces}`` per body.

    Faces inside a link path, or of a link occurrence itself (BUG-4617/4618), are skipped (the facade hides faces
    of bodies, not of occurrences).
    """
    by_object: dict = {}
    for item in items:
        if kind_of_item(item) != "Face" or path_of(item.subname) or item.linked or item.typeid in _LINK_TYPES:
            continue
        faces = by_object.setdefault(item.object, [])
        number = int(element_of(item.subname)[4:])
        if number not in faces:
            faces.append(number)
    return [{"object": name, "faces": sorted(faces)} for name, faces in by_object.items()]


def show_targets(items, hidden_owners) -> list:
    """``targets`` showing every hidden face of each picked body that has some (``hidden_owners``: names)."""
    names: list = []
    for item in items:
        if item.object in hidden_owners and not path_of(item.subname) and item.object not in names:
            names.append(item.object)
    return [{"object": name} for name in names]


def _hide_face_rows(items, scope, state) -> list:
    """F3 (G-FH passed, state feature "hide_faces"): hide the picked faces; show what is hidden on their bodies."""
    if "hide_faces" not in set(state.get("features") or ()):
        return []
    rows = []
    if scope == "Face" and hide_targets(items):
        rows.append(Row("Hide faces", "@hide_faces"))
    if show_targets(items, set(state.get("hidden_face_owners") or ())):
        rows.append(Row("Show hidden faces", "@show_faces"))
    return rows


def _body_rows(items, scope, state) -> list:
    rows = []
    if scope == "Body" and len(items) > 1:  # only Copy acts on several selected objects
        rows.append(Row("Copy", "FoamCAD_Copy"))
    elif scope == "Body":
        rows += [Row("Copy", "FoamCAD_Copy"), Row("Rename…", "FoamCAD_RenameObject"),
                 Row("Make Component", "FoamCAD_MakeComponent")]
        if state.get("can_edit_feature", True):
            rows.append(Row("Edit feature", "@edit_feature"))
        rows.append(Row("Suppress", "FoamCAD_SuppressFeature"))
        rows.append(Row("Go to tree", "Std_TreeSelection"))
    elif scope == "Component" and len(items) == 1:
        rows += [Row("Rename…", "FoamCAD_RenameObject"), Row("Go to tree", "Std_TreeSelection")]
    return [r for r in rows if _active(state, r.key)]


def _datum_sketch_rows(items, scope, state) -> list:
    """BUG-2806/2807: the rows of a datum, a whole sketch and a sketch edge (no body or solid-edge operations)."""
    rows = []
    if scope == "Datum" and len(items) == 1:
        if items[0].typeid in _PLANE_TYPES:
            rows += [Row("Sketch on plane", "FoamCAD_CreateSketch"), Row("Look at", "FoamCAD_AlignToSelection")]
        if state.get("can_edit_feature", True):
            rows.append(Row("Edit feature", "@edit_feature"))
        rows += [Row("Rename…", "FoamCAD_RenameObject"), Row("Go to tree", "Std_TreeSelection")]
    elif scope == "Sketch" and len(items) == 1:
        rows += [Row("Edit sketch", "FoamCAD_CreateSketch"), Row("Look at", "FoamCAD_AlignToSelection"),
                 Row("Copy", "FoamCAD_Copy"), Row("Rename…", "FoamCAD_RenameObject"),
                 Row("Go to tree", "Std_TreeSelection")]
    elif scope == "Sketch":
        rows.append(Row("Copy", "FoamCAD_Copy"))
    elif scope == "SketchEdge" and len(_owners(items)) == 1:
        rows.append(Row("Edit sketch", "FoamCAD_CreateSketch"))
    return [r for r in rows if _active(state, r.key)]


_SKETCH_TYPE = "Sketcher::SketchObject"


def consumed_sketches(objects, limit=50) -> list:
    """BUG-3776: ``[(name, label, visible), ...]`` -- the sketches the picked features were built from.

    A Pad, Revolve, Extrude or Pull of a sketch region hides the sketch it uses (stock PartDesign, kept by the
    lead ruling of 2026-11-30); SolidWorks and SpaceClaim still reach it from the part in the view. Walks each
    object's dependencies (a PartDesign Body starts at its Tip): a sketch is collected (its own supports are not
    followed); a hidden feature is followed further, since it is a consumed step of the same part (a Pocket's
    base Pad, a Join's hidden target); a shown object is another body and is not. Duck-typed, pure.
    """
    found, seen = [], set()
    stack = []
    for obj in objects or ():
        tip = getattr(obj, "Tip", None) if getattr(obj, "TypeId", "") == "PartDesign::Body" else None
        stack.append(tip if tip is not None else obj)
    while stack and len(seen) < 10000:
        node = stack.pop(0)
        for dep in getattr(node, "OutList", ()) or ():
            name = getattr(dep, "Name", "")
            if not name or name in seen:
                continue
            seen.add(name)
            if getattr(dep, "TypeId", "") == _SKETCH_TYPE:
                found.append((name, str(getattr(dep, "Label", "") or name), bool(getattr(dep, "Visibility", False))))
                if len(found) >= limit:
                    return found
            elif not getattr(dep, "Visibility", True):
                stack.append(dep)
    return found


def _sketch_reach_rows(items, scope, state) -> list:
    """BUG-3776: Show sketch / Edit sketch for the sketch a picked face's or body's feature was built from."""
    sketches = state.get("consumed_sketches") or ()
    if scope not in ("Face", "Edge", "Body") or len(_owners(items)) != 1 or not sketches or shared_pick(items):
        return []
    rows = []
    if any(not visible for _name, _label, visible in sketches):
        rows.append(Row("Show sketch" if len(sketches) == 1 else "Show sketches", "@show_used_sketches"))
    if len(sketches) == 1 and _active(state, "FoamCAD_CreateSketch"):
        rows.append(Row("Edit sketch", "@edit_used_sketch"))
    return rows


def select_rows(items, scope) -> list:
    """3.4: the Select submenu entries (selection only, no undo step)."""
    rows = []
    if scope == "Face":
        rows = [Row("Body", "@select_whole_body"), Row("Tangent", "FoamCAD_SelectTangent"),
                Row("Adjacent", "FoamCAD_SelectAdjacent"), Row("Coplanar", "FoamCAD_SelectCoplanar"),
                Row("Same Radius", "FoamCAD_SelectSameRadius"), Row("Holes", "FoamCAD_SelectHoles"),
                Row("By Size", "FoamCAD_SelectBySize"), Row("By Colour", "FoamCAD_SelectByColour")]
    elif scope == "Edge":
        rows = [Row("Body", "@select_whole_body"), Row("Edge Loop", "FoamCAD_SelectEdgeLoop"),
                Row("Edge Ring", "FoamCAD_SelectEdgeRing"), Row("Tangent", "FoamCAD_SelectTangent")]
    elif scope == "SketchEdge":
        rows = [Row("Sketch", "@select_whole_body")]
    rows += [Row("Select All", "FoamCAD_SelectAll"), Row("Clear", "@clear_selection")]
    return rows


def deletable_row(items, scope):
    """3.6: the Delete row, or None. Only shown when every selected item can be deleted."""
    if scope in ("Edge", "Vertex", "Mixed", "Empty", "SketchEdge"):
        return None
    if scope == "Face":
        if len(_owners(items)) == 1:
            return Row("Delete face (heal)", "FoamCAD_Delete")
        return None
    return Row("Delete", "FoamCAD_Delete")


def display_rows(items, scope, state) -> list:
    """3.5 / 3.6: Hide / Isolate / Show / Appearance / Delete on a selection, honestly labelled."""
    sub = any(kind_of_item(i) in _SUBELEMENT_KINDS for i in items)
    rows = []
    if sub:
        rows += [Row("Hide body", "FoamCAD_HideSelection"), Row("Isolate body", "FoamCAD_IsolateSelection"),
                 Row("Show body", "FoamCAD_ShowSelection")]
    else:
        rows += [Row("Hide", "FoamCAD_HideSelection"), Row("Isolate", "FoamCAD_IsolateSelection")]
    rows.append(Row("Appearance…", "FoamCAD_Appearance"))
    delete = deletable_row(items, scope)
    if delete is not None:
        rows.append(delete)
    return [r for r in rows if _active(state, r.key)]


def _empty_rows(state) -> list:
    rows = [Row("Select All", "FoamCAD_SelectAll"), Row("Select visible", "Std_SelectVisibleObjects"),
            Row("Invert selection", "@invert_selection")]
    rows = [r for r in rows if _active(state, r.key)]
    styles = tuple(Row(label, "@drawstyle:" + command) for label, command in DRAW_STYLES)
    rows.append(Row("Display style", "submenu", children=styles))
    for label, command in (("Section view", "FoamCAD_SectionPanel"), ("Named views…", "FoamCAD_NamedViews")):
        if _active(state, command):
            rows.append(Row(label, command))
    return rows


def _tail_rows(items, state) -> list:
    rows = []
    if items:
        rows.append(Row("Properties", "@properties"))
    rows.append(Row("View", "submenu", children=tuple(Row(label, command) for label, command in VIEW_ACTIONS)))
    repeat = state.get("repeat")
    if repeat:
        rows.append(Row("Repeat " + repeat[1], repeat[0]))
    # BUG-2879: the help rows share one submenu (gestures adds the pointer help and the standard-menu switch)
    rows.append(Row("Help and search", "submenu", children=(
        Row("Find command…", "FoamCAD_CommandSearch"),
        Row("Keyboard shortcuts…", "FoamCAD_KeyboardShortcuts"))))
    return rows


#: BUG-2900: rows that edit the picked geometry, whose definition every occurrence of a component shares.
_EDITS = frozenset({"FoamCAD_Pull", "FoamCAD_MoveFace", "FoamCAD_OffsetFace", "FoamCAD_Fill", "FoamCAD_Delete",
                    "FoamCAD_DirectPullEdgeRound", "FoamCAD_Fillet", "FoamCAD_Chamfer"})


def shared_pick(items) -> bool:
    """True when a picked sub-element lies inside a link/component occurrence (BUG-2900)."""
    return any(element_of(i.subname) and (i.linked if i.linked is not None
                                          else bool(path_of(i.subname) or i.typeid in _LINK_TYPES)) for i in items)


def fit_rows(rows, limit) -> list:
    """BUG-2879: at most *limit* rows (separators not counted) at the top level; the rest go in "More"."""
    rows = list(rows)
    if sum(1 for r in rows if r.key != "-") <= limit:
        return rows
    kept, count, index = [], 0, 0
    while index < len(rows) and count < limit - 1:
        kept.append(rows[index])
        count += rows[index].key != "-"
        index += 1
    rest = rows[index:]
    while rest and rest[0].key == "-":
        rest = rest[1:]
    while kept and kept[-1].key == "-":
        kept.pop()
    return kept + [Row("More", "submenu", children=tuple(rest))]


def unique_candidates(picks) -> list:
    """BUG-2880: the Select-through candidates, each once (a mapped and a plain name of one element are one)."""
    seen, out = set(), []
    for pick in picks:
        key = (pick.document, pick.object, path_of(pick.subname), element_of(pick.subname))
        if key not in seen:
            seen.add(key)
            out.append(pick)
    return out


#: BUG-2878: rows of the model tree's (stock) menu left out: a variant beside its plain row, and the developer
#: rows (kept when ``developer`` is set).
_TREE_VARIANTS = {"rename/comment": "rename", "copy selected": "copy"}
_TREE_DEVELOPER = frozenset({"send to python console", "mark to recompute", "toggle freeze", "expression actions",
                             "link actions"})


def _menu_word(text) -> str:
    text = str(text or "").replace("&", "").replace("…", "").replace("...", "")
    return " ".join(text.split()).casefold()


def tree_menu_drops(texts, developer=False) -> list:
    """Indices of the tree-menu rows to hide: later duplicates, variants of a present row, developer rows."""
    words = [_menu_word(t) for t in texts]
    present = set(words)
    drops, seen = [], set()
    for index, word in enumerate(words):
        if word and (word in seen or _TREE_VARIANTS.get(word) in present
                     or (not developer and word in _TREE_DEVELOPER)):
            drops.append(index)
        seen.add(word)
    return drops


def menu_model(selection, scope, state=None, max_rows=MAX_TOP_ROWS - 2) -> list:
    """The ordered rows of the viewport menu for *selection* (see the module docstring).

    The armed-tool menu and the pointer-help / native-menu rows are the
    caller's; this is everything between.
    """
    state = state or {}
    items = tuple(selection or ())
    shared = shared_pick(items)
    rows: list = []
    if scope == "Armed":
        return rows
    if items:
        rows.append(Row(title_of(items, scope), "title", False))
        if shared:  # BUG-2900
            rows.append(Row(SHARED_DEFINITION, "title", False, SHARED_DEFINITION))
        rows += _ops_rows(items, scope, state)
        rows += _datum_sketch_rows(items, scope, state)
        if scope == "Face":
            rows += _face_rows(items, state)
            focus = _hide_face_rows(items, scope, state) + _focus_rows(items, state)
            if focus:  # BUG-2879: one row, not five
                rows.append(Row("Focus and hide faces", "submenu", children=tuple(focus)))
        elif scope in ("Body", "Component"):
            rows += _hide_face_rows(items, scope, state)
        rows += _sketch_reach_rows(items, scope, state)
        rows += _body_rows(items, scope, state)
        rows += region_rows(scope, state)
        rows.append(Row("Select", "submenu", children=tuple(select_rows(items, scope))))
        rows.append(SEPARATOR)
        rows.append(Row("Fit selection", "Std_ViewFitSelection"))
        if len(items) == 1 and scope == "Vertex":
            rows.append(Row("Set rotation centre", "@set_rotation_centre"))
        if len(items) == 1 and scope == "Component":
            rows.append(Row("Isolate occurrence", "FoamCAD_AssemblyIsolate"))
        if len(items) == 1 and (shared or scope == "Component") and _active(state, "FoamCAD_OpenPart"):
            rows.append(Row("Open Part", "FoamCAD_OpenPart"))  # PLAN-027 D17
        if len(items) == 1 and items[0].typeid in _LINK_TYPES and items[0].subname == "":
            rows.append(Row("Select component", "@select_whole_body"))
        if int(state.get("candidates", 0) or 0) > 1:
            rows.append(SELECT_THROUGH)
        rows.append(Row("Clear selection", "@clear_selection"))
    else:
        rows += _empty_rows(state)
        if int(state.get("candidates", 0) or 0) > 1:
            rows.append(SELECT_THROUGH)
    rows.append(SEPARATOR)
    rows += display_rows(items, scope, state) if items else []
    if state.get("any_hidden", True):
        rows.append(Row("Show all", "FoamCAD_ShowAll"))
        if _active(state, "FoamCAD_ShowHidden"):
            rows.append(Row("Show hidden…", "FoamCAD_ShowHidden"))
    if not items and _active(state, "FoamCAD_InvertVisibility"):
        rows.append(Row("Invert visibility", "FoamCAD_InvertVisibility"))
    if state.get("rotation_pinned"):
        rows.append(Row("Reset rotation centre", "@reset_rotation_centre"))
    if state.get("focus_active") and _active(state, "FoamCAD_ExitFocus"):
        rows.append(Row("Exit focus", "FoamCAD_ExitFocus"))
    if state.get("isolated"):
        rows.append(Row("Exit isolation", "FoamCAD_ExitIsolation"))
    if state.get("assembly_isolated"):
        rows.append(Row("Exit assembly isolation", "FoamCAD_AssemblyExitIsolation"))
    rows += _tail_rows(items, state)
    if shared:
        rows = [r._replace(reason=SHARED_DEFINITION) if r.key in _EDITS else r for r in rows]
    return fit_rows(rows, max_rows)


def labels(rows) -> list:
    """Flat list of the visible labels (titles included, separators dropped), for tests and logs."""
    out = []
    for row in rows:
        if row.key == "-":
            continue
        out.append(row.label)
        out.extend(labels(row.children))
    return out


# ---------------------------------------------------------------- runtime


def _qt():  # pragma: no cover - GUI
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


def _hidden_face_owners() -> set:  # pragma: no cover - GUI
    """Names of the objects of the active document that have hidden faces."""
    import FoamApp  # noqa: PLC0415
    from foamcad.cad.face_visibility import hidden_faces  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    return {o.Name for o in (doc.Objects if doc else ()) if hidden_faces(o)}


def wanted_commands(candidates=0) -> set:
    """Every command a menu row can run, on any ribbon tab: `runtime_state` asks these whether they are usable.
    BUG-4749: only the model tab's rows were collected, so the Surface and CFD rows never counted as usable."""
    wanted = set()

    def collect(rows):
        for row in rows:
            if row.key not in ("-", "title", "submenu") and not row.key.startswith("@"):
                wanted.add(row.key)
            collect(row.children)

    probe = {"candidates": candidates, "focus_active": True,
             "features": {"hide_faces"}, "multisel": set(MULTISEL_KEYS)}
    for workflow in _TABLES:
        for scope in ("Face", "Edge", "Vertex", "Body", "Component", "Mixed", "Empty") + _REFINED_SCOPES:
            for sel in ((), (Pick("", "x", "Face1", "App::Plane"),),
                        (Pick("", "x", "Face1"), Pick("", "y", "Face1"))):
                collect(menu_model(sel, scope, dict(probe, workflow=workflow), max_rows=999))
    # "@" rows run a command too: Plane from face needs FoamCAD_CreateDatum probed, or it is never offered.
    return wanted | {"FoamCAD_CreateSketch", "FoamCAD_ShowHidden", "FoamCAD_InvertVisibility", "FoamCAD_CreateDatum"}


def runtime_state(selection, candidates=0) -> dict:  # pragma: no cover - GUI
    """The `state` dict read from the live session."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    active = set()
    for name in wanted_commands(candidates):
        try:
            command = FoamGui.Command.get(name)
            if command is not None and (not hasattr(command, "isActive") or command.isActive()):
                active.add(name)
        except Exception:  # noqa: BLE001 - an unregistered command is simply absent
            pass
    doc = FoamApp.ActiveDocument
    # V5 built every row in MULTISEL_KEYS (waveV/V5/rows.md); Intersect for N>=3 is absent by design.
    state = {"active": active, "candidates": candidates, "workflow": "model", "multisel": set(MULTISEL_KEYS)}
    try:
        from .minibar import _active_workflow  # noqa: PLC0415
        state["workflow"] = _active_workflow()
    except Exception:  # noqa: BLE001
        pass
    try:
        from .commands_assembly import _ISOLATION  # noqa: PLC0415
        from .commands_ux import is_isolated  # noqa: PLC0415
        from .toolmode import last_tool  # noqa: PLC0415
        state["isolated"] = bool(is_isolated(doc))
        state["assembly_isolated"] = doc is not None and id(doc) in _ISOLATION
        repeat = last_tool()
        if repeat:
            from .gestures import _menu_text  # noqa: PLC0415
            state["repeat"] = (repeat, _menu_text(repeat))
    except Exception:  # noqa: BLE001
        pass
    if doc is not None:
        # the cheap Visibility test first: reading a shape of every object cost 250 ms per popup at 2,000 bodies
        state["any_hidden"] = any(
            getattr(o, "Visibility", True) is False and getattr(o, "Shape", None) is not None
            and not o.Shape.isNull() for o in doc.Objects)
    state["features"] = {"hide_faces"}  # G-FH passed; per-face transparency failed G-FT and has no row
    try:
        state["hidden_face_owners"] = _hidden_face_owners()
    except Exception:  # noqa: BLE001
        state["hidden_face_owners"] = set()
    try:
        view = FoamGui.activeView()
        state["rotation_pinned"] = bool(view is not None and hasattr(view, "getRotationCenter")
                                        and view.getRotationCenter() is not None)
    except Exception:  # noqa: BLE001
        state["rotation_pinned"] = False
    entries = FoamGui.Selection.getSelectionEx()
    try:
        from . import face_focus  # noqa: PLC0415
        state["focus_active"] = bool(face_focus.active())
    except Exception:  # noqa: BLE001
        state["focus_active"] = False
    try:
        from .commands import planar_face_pick  # noqa: PLC0415
        state["planar_face"] = planar_face_pick(entries) is not None
    except Exception:  # noqa: BLE001
        state["planar_face"] = True
    try:
        from .feature_edit import editor_of  # noqa: PLC0415
        state["can_edit_feature"] = len(entries) == 1 and editor_of(entries[0].Object) is not None
    except Exception:  # noqa: BLE001
        state["can_edit_feature"] = False
    try:  # BUG-3776: the sketches the picked feature was built from (hidden by the feature)
        state["consumed_sketches"] = consumed_sketches([e.Object for e in entries]) if len(entries) == 1 else []
    except Exception:  # noqa: BLE001
        state["consumed_sketches"] = []
    return state


def populate_menu(menu, rows, on_special=None):  # pragma: no cover - GUI
    """Render *rows* into a QMenu; each action calls `activate(key)`.

    ``on_special(menu, row)`` may return True to say it rendered a row itself
    (used for "@select_through").
    """
    QtCore, QtGui, QtWidgets = _qt()
    pending_separator = False
    for row in rows:
        if row.key == "-":
            pending_separator = True
            continue
        if pending_separator and menu.actions():
            menu.addSeparator()
        pending_separator = False
        if on_special is not None and on_special(menu, row):
            continue
        if row.key == "submenu":
            sub = menu.addMenu(tr(row.label))  # BUG-2459: row labels are translated here, where shown
            populate_menu(sub, row.children, on_special)
            continue
        action = menu.addAction(tr(row.label))
        action.setEnabled(row.enabled)
        if row.reason:
            action.setToolTip(tr(row.reason))
        if row.key != "title":
            action.triggered.connect(lambda _checked=False, key=row.key: activate(key))
    return menu


def cap_height(menu, limit=MAX_MENU_PX):  # pragma: no cover - GUI
    """BUG-2879: move the last top-level actions into a "More" submenu until *menu* is no taller than *limit*."""
    actions = list(menu.actions())
    if menu.sizeHint().height() <= limit or len(actions) < 3:
        return menu
    more = menu.addMenu(tr("More"))
    index = len(actions) - 1
    while menu.sizeHint().height() > limit and index > 0:
        action = actions[index]
        menu.removeAction(action)
        more.insertAction(more.actions()[0] if more.actions() else None, action)
        index -= 1
    menu.removeAction(more.menuAction())
    menu.addAction(more.menuAction())
    return menu


def seed_plane_from_face(window):  # pragma: no cover - GUI
    """Set the open Datum options dock to Kind=Plane, attached to the picked face."""
    from PySide6 import QtWidgets  # noqa: PLC0415
    for dock in window.findChildren(QtWidgets.QDockWidget):
        if getattr(dock, "_foamcad_tool_id", "") != "Datum" or not dock.isVisible():
            continue
        fields = dock._foamcad_fields
        fields["kind"][0].setCurrentText("Plane")
        reference = fields["reference"][0]
        if reference.currentText() == "World" and reference.count() > 1:
            reference.setCurrentIndex(0 if reference.itemText(0) != "World" else 1)
        return dock
    return None


def activate(key):  # pragma: no cover - GUI
    """Run a row key: a command name or an ``@action``. BUG-4782: a tool is started for one use (`run_once`)."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from .options_host import run_once  # noqa: PLC0415

    if not key.startswith("@"):
        return run_once(key)
    name, _, arg = key[1:].partition(":")
    if name == "clear_selection":
        return FoamGui.Selection.clearSelection()
    if name == "select_whole_body":
        from .gestures import select_whole_body  # noqa: PLC0415
        entries = FoamGui.Selection.getSelectionEx()
        if entries:
            obj = entries[0].Object
            return select_whole_body(obj.Document.Name, obj.Name)
    elif name == "invert_selection":
        doc = FoamApp.ActiveDocument
        chosen = {(o.Document.Name, o.Name) for o in FoamGui.Selection.getSelection()}
        FoamGui.Selection.clearSelection()
        for obj in doc.Objects if doc else ():
            shape = getattr(obj, "Shape", None)
            if (shape is not None and not shape.isNull() and getattr(obj, "Visibility", False)
                    and (doc.Name, obj.Name) not in chosen):
                FoamGui.Selection.addSelection(doc.Name, obj.Name)
    elif name == "drawstyle":
        action = draw_style_action(FoamGui.Command.get("Std_DrawStyle").getAction(), arg)
        if action is not None:
            return action.trigger()
        return FoamGui.runCommand(arg)
    elif name in ("hide_faces", "show_faces"):
        from .commands import invoke  # noqa: PLC0415
        picks = picks_from_entries(FoamGui.Selection.getSelectionEx("", 0))
        targets = hide_targets(picks) if name == "hide_faces" else show_targets(picks, _hidden_face_owners())
        if targets:
            return invoke("CAD.VISIBILITY.FACES", targets=targets, visible=(name == "show_faces"))
    elif name == "plane_from_face":
        # BUG-1252: the Datum tool seeded as a Plane attached to the picked face
        # (never an Axis/Point left over from the last use, never World).
        result = run_once("FoamCAD_CreateDatum")
        seed_plane_from_face(FoamGui.getMainWindow())
        return result
    elif name in ("show_used_sketches", "edit_used_sketch"):
        entries = FoamGui.Selection.getSelectionEx()
        sketches = consumed_sketches([e.Object for e in entries]) if len(entries) == 1 else []
        if not sketches:
            return None
        doc_name = entries[0].Object.Document.Name
        if name == "edit_used_sketch":
            # the stock edit shows a hidden sketch while it is open and hides it again on leaving
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc_name, sketches[0][0])
            return run_once("FoamCAD_CreateSketch")
        from .commands import invoke  # noqa: PLC0415
        hidden = [sketch for sketch, _label, visible in sketches if not visible]
        if hidden:
            return invoke("CAD.VISIBILITY.SET", objects=hidden, visible=True)
    elif name == "edit_feature":
        from .feature_edit import open_feature_edit  # noqa: PLC0415
        entries = FoamGui.Selection.getSelectionEx()
        if entries:
            return open_feature_edit(entries[0].Object)
    elif name in ("set_rotation_centre", "reset_rotation_centre"):
        view = FoamGui.activeView()
        if view is None or not hasattr(view, "setRotationCenter"):
            return None
        if name == "reset_rotation_centre":
            return view.setRotationCenter()
        for entry in FoamGui.Selection.getSelectionEx("", 0):
            for sub in entry.SubObjects:
                if getattr(sub, "ShapeType", "") == "Vertex":
                    point = sub.Point
                    return view.setRotationCenter(point.x, point.y, point.z)
    elif name == "properties":
        from .ribbon import _run  # noqa: PLC0415
        return _run("ui:properties")
    return None


__all__ = [
    "DRAW_STYLES", "MULTISEL_KEYS", "hide_targets", "show_targets", "Pick", "Row", "SELECT_THROUGH", "SEPARATOR", "VIEW_ACTIONS", "activate",
    "contained", "context_target", "in_reach", "deletable_row", "display_rows", "element_of", "kind_of_item", "labels",
    "menu_model", "owner_key", "path_of", "picks_from_entries", "populate_menu", "runtime_state", "scope_of",
    "select_rows", "title_of", "MAX_TOP_ROWS", "ROW_PX", "SEPARATOR_PX", "MAX_MENU_PX", "STANDARD_MENU_ROW",
    "cap_height", "fit_rows", "menu_kind", "shared_pick", "tree_menu_drops", "unique_candidates",
    "consumed_sketches",
]
