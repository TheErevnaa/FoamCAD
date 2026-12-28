# SPDX-License-Identifier: LGPL-2.1-or-later
"""Interactive FoamCAD status zones and publication-state chip (GUI plan §9)."""

from __future__ import annotations

import bisect
import math
import time
import types

import FoamApp
import FoamGui
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


BAR_NAME = "FoamCADStatusZones"
_BODY = [None]
_OBSERVER = [None]
#: A1-12: the explicit Select state (no tool armed; Esc from a tool lands here).
IDLE_PROMPT = "Select — pick faces, edges or bodies, or choose a tool (P Pull · M Move · F Fill); S searches commands"
_TOOL_CONTEXT = ["", IDLE_PROMPT]
_SELECTION_HISTORY = []
_RESTORING = [False]
_SELECTION_FILTER = ["Smart"]  # i18n-ok: filter code
_FILTER_REMOVING = [False]
_GESTURE_DEPTH = [0]
_SELF_HIDING = {}
_SELECTION_EVENTS = [0]
#: BUG-2611: the Revert history's record, coalesced to one snapshot per event-loop turn (a coalesce.Coalescer, set
#: by install_statusbar). Every native add notified the observer, and each record re-read the whole selection: 2172
#: faces added natively (a box selection, a C++ command) took 5.2-7.4 s of GUI time, O(n^2).
_RECORD = [None]


def selection_filter() -> str:
    """The active GP7 selection filter (presentation state only)."""
    return _SELECTION_FILTER[0]


_PARSED_FILTER = {}


def _filter_accepts(subelement: str, obj=None) -> bool:
    from .selection_tools import filter_accepts, parse_filter
    from .toolmode import kind_of_pick

    value = _SELECTION_FILTER[0]
    modes = _PARSED_FILTER.get(value)
    if modes is None:  # BUG-3163: parsed once per filter value, not once per native add
        modes = _PARSED_FILTER[value] = parse_filter(value)
    subelement = str(subelement or "")
    if (not subelement and "Component" in modes
            and getattr(obj, "TypeId", "") == "App::Part"):
        return True  # §3.3: a component the filter promotes a pick to must itself pass it
    return filter_accepts(modes, subelement, "" if subelement or "Smart" in modes
                          else kind_of_pick(obj))


def _promotion_for(leaf, subelement):
    """The Body/Component promotion of a rejected sub-element pick, or None (§3.3).

    The selection observer names the *leaf* object that was hit (``Lnk``, not the
    ``Comp`` part holding it), so the owning components are found by walking up
    through the geometry groups. The rule itself is `filter_promotion.promote_pick`.
    """
    if leaf is None or not subelement:
        return None
    from .filter_promotion import COMPONENT_TYPES, promote_pick
    from .selection_tools import parse_filter

    chain = [leaf]  # leaf first, outermost owner last
    while len(chain) < 16:
        try:
            owner = chain[-1].getParentGeoFeatureGroup()
        except Exception:  # noqa: BLE001 - object without a geometry group
            owner = None
        if owner is None or owner in chain:
            break
        chain.append(owner)
    chain.reverse()
    names = [o.Name for o in chain]
    by_path = {tuple(names[1:i + 1]): o for i, o in enumerate(chain)}

    def kind_at(path):
        target = by_path.get(tuple(path))
        return "Component" if getattr(target, "TypeId", "") in COMPONENT_TYPES else "Body"

    full = ".".join(names[1:] + [subelement])
    return promote_pick(parse_filter(_SELECTION_FILTER[0]), names[0], full, kind_at)


def set_selection_filter(mode: str, body=None):  # pragma: no cover - GUI
    """Change the live filter; future non-matching picks are rejected.

    *mode* is one choice or several joined by ``+`` (``"Face+Edge"``, D8).
    """
    from .selection_tools import format_filter, parse_filter

    choices = ("Smart", "Body", "Component", "Face", "Edge", "Vertex")  # i18n-ok: filter codes
    try:
        mode = format_filter(parse_filter(mode))
    except ValueError:
        raise ValueError(tr("unknown selection filter {mode!r}; expected {choices}").format(
                             mode=mode, choices=choices)) from None  # i18n-ok: codes in a programming-error message
    _SELECTION_FILTER[0] = mode
    # PLAN-038 F-14-7: with an element filter the box (Std_BoxElementSelection) takes these elements; it offered whole
    # bodies, which the filter refused
    kinds = mode.split("+")
    FoamGui.getMainWindow().setProperty(
        "foamcadElementFilter", kinds if set(kinds) <= {"Face", "Edge", "Vertex"} else [])
    if "Face" in mode:
        _warm_self_hiding()
    body = body or _BODY[0]
    if body is not None and hasattr(body, "_foamcad_filter"):
        body._foamcad_filter.setText(mode)
        kinds = (tr("native Smart behavior") if mode == "Smart"
                 else tr("{kinds} selections").format(kinds=tr(" or ").join(mode.split("+"))))
        body._foamcad_filter.setToolTip(
            tr("New viewport picks are restricted to {kinds}. Tick several kinds to allow each of them.").format(
                kinds=kinds))
        for item in getattr(body._foamcad_filter, "_foamcad_actions", ()):
            item.setChecked(item.text() in mode.split("+"))
    return mode


def _qt():
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


#: the chip word shown for each publication state token (BUG-2459: the token is the value, the word is translated)
_STATE_LABEL = {"CURRENT": "CURRENT", "STALE": "STALE", "INVALID": "INVALID", "REQUIRES_REVIEW": "REQUIRES_REVIEW",
                "PUBLISHABLE": "PUBLISHABLE", "PUBLISHED": "PUBLISHED"}


def publication_state(payload) -> str:
    """Map the read model's explicit evidence to the frozen chip vocabulary."""
    readiness = (payload or {}).get("readiness", {}) or {}
    latest = (payload or {}).get("latest_publication") or {}
    revision = str(readiness.get("revision", ""))

    # QUERY.PUBLICATION_STATUS is a JSON read model: RevisionStatus values in
    # it are lower-case (``published``), while its authoritative
    # ArtifactStatus values use the normative upper-case vocabulary.  Do not
    # guess casing at this presentation boundary; normalising also keeps the
    # function safe for a direct in-process caller that supplies an Enum.
    def state_token(value) -> str:
        return str(getattr(value, "value", value) or "").strip().upper()

    if (
        str(latest.get("revision", "")) == revision
        and state_token(latest.get("status")) == "PUBLISHED"
    ):
        return "PUBLISHED"

    validation_status = state_token(readiness.get("validation_status"))
    if validation_status in {
        "CURRENT", "STALE", "INVALID", "REQUIRES_REVIEW", "PUBLISHABLE", "PUBLISHED",
    }:
        return validation_status

    # Compatibility fallbacks for an older or partially populated provider.
    # They are intentionally below validation_status: the explicit artifact
    # state is stronger evidence than a boolean inferred by the client.
    if readiness.get("externally_modified"):
        return "INVALID"
    blocking = list(readiness.get("blocking", ()) or ())
    if any("REVIEW" in str(item).upper() for item in blocking):
        return "REQUIRES_REVIEW"
    if blocking:
        return "INVALID"
    if readiness.get("publishable"):
        return "PUBLISHABLE"
    revision_status = state_token(readiness.get("revision_status"))
    if revision_status in ("STALE", "EXTERNALLY_MODIFIED"):
        return "STALE"
    if revision_status == "PUBLISHED":
        return "PUBLISHED"
    return "CURRENT"


def _snapshot():  # pragma: no cover - GUI
    refs = []
    for item in FoamGui.Selection.getSelectionEx():
        document = getattr(getattr(item, "Object", None), "Document", None)
        document_name = getattr(document, "Name", "")
        object_name = getattr(getattr(item, "Object", None), "Name", "")
        subnames = tuple(item.SubElementNames) or ("",)
        refs.extend((document_name, object_name, str(subname)) for subname in subnames)
    return tuple(refs)


def _record_selection():  # pragma: no cover - GUI
    if _RESTORING[0] or _GESTURE_DEPTH[0]:
        return
    current = _snapshot()
    if not _SELECTION_HISTORY or _SELECTION_HISTORY[-1] != current:
        _SELECTION_HISTORY.append(current)
        del _SELECTION_HISTORY[:-32]


def _note_selection_change():
    """A selection notification: record the Revert step once this turn's notifications are in (BUG-2611)."""
    if _RESTORING[0] or _GESTURE_DEPTH[0]:
        return
    if _RECORD[0] is None:
        _record_selection()
    else:
        _RECORD[0].request()


def _flush_record():
    """Record a pending step now, before code that reads or extends the history."""
    if _RECORD[0] is not None:
        _RECORD[0].flush()


def begin_selection_gesture():  # pragma: no cover - GUI
    """Coalesce all native add/remove notifications into one Revert step."""
    _flush_record()
    if _GESTURE_DEPTH[0] == 0:
        _record_selection()
    _GESTURE_DEPTH[0] += 1


def end_selection_gesture():  # pragma: no cover - GUI
    if _GESTURE_DEPTH[0] == 0:
        return
    _GESTURE_DEPTH[0] -= 1
    if _GESTURE_DEPTH[0] == 0:
        _record_selection()


def _restore(refs):  # pragma: no cover - GUI
    _flush_record()
    _RESTORING[0] = True
    try:
        FoamGui.Selection.clearSelection()
        for document, obj, subname in refs:
            if subname:
                FoamGui.Selection.addSelection(document, obj, subname)
            else:
                FoamGui.Selection.addSelection(document, obj)
    finally:
        _RESTORING[0] = False


def _revert_selection():  # pragma: no cover - GUI
    _flush_record()
    current = _snapshot()
    while _SELECTION_HISTORY and _SELECTION_HISTORY[-1] == current:
        _SELECTION_HISTORY.pop()
    if _SELECTION_HISTORY:
        previous = _SELECTION_HISTORY.pop()
        _restore(previous)
        _SELECTION_HISTORY.append(previous)
    _refresh_selection(_BODY[0])


def _selection_text() -> str:  # pragma: no cover - GUI
    """The mockup's `2 faces` register rather than a sentence.

    It read `Selection: 0 object(s), 0 subelement(s)` -- the same fact at four
    times the width, and at that width the bar clipped it to "bject(s), 0 s" on
    a 1900px window. The chip carries a tooltip, so the noun does not have to
    be repeated in the text.
    """
    try:
        selected = FoamGui.Selection.getSelectionEx()
        from .toolmode import kind_of_pick, selection_summary
        kinds = [kind_of_pick(item.Object, name)
                 for item in selected
                 for name in (tuple(item.SubElementNames) or ("",))]
    except Exception:  # noqa: BLE001
        return "—"
    return selection_summary(kinds)


def _measurement_text() -> str:  # pragma: no cover - GUI
    """The measurement zone's text, phrased by `measure_zone` (R5 P15).

    The phrasing lives there rather than here so it can be tested: this module
    imports FoamCAD at module scope, so the rules about what a pick reads as --
    including P15's radius, which a status bar can get wrong quietly -- had no
    coverage while they lived in this function.
    """
    try:
        from .measure_zone import measurement_text  # noqa: PLC0415
        from .measure_zone import as_picked  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from measure_zone import as_picked, measurement_text  # type: ignore[no-redef]  # noqa: PLC0415
    return as_picked(measurement_text(), _TOOL_CONTEXT[0])  # BUG-3565


MEASURE_TIP = "Quick measurement of the current selection"


def measure_tip(detail: str) -> str:
    """The quick-measure chip's tooltip: the reading's detail (minimum distance, deltas, angle) when there is one
    (A4-05). The reading is `measure_zone`'s, bounded by lane 3C's ``quick_reading`` budget; nothing in the status
    bar computes on the model itself."""
    return detail or tr(MEASURE_TIP)


def _measurement_tooltip() -> str:  # pragma: no cover - GUI
    try:
        from .measure_zone import measurement_tooltip  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from measure_zone import measurement_tooltip  # type: ignore[no-redef]  # noqa: PLC0415
    return measure_tip(measurement_tooltip())


def _select_relative(children=False):  # pragma: no cover - GUI
    selected = FoamGui.Selection.getSelection()
    if len(selected) != 1:
        return
    obj = selected[0]
    candidates = list(getattr(obj, "Group", ())) if children else []
    if children and not candidates:
        candidates = list(getattr(obj, "OutList", ()))
    if not children:
        group = getattr(obj, "getParentGeoFeatureGroup", lambda: None)()
        candidates = ([group] if group is not None else []) + list(getattr(obj, "InList", ()))
    if candidates:
        _flush_record()
        _RESTORING[0] = True
        try:
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(candidates[0])
        finally:
            _RESTORING[0] = False
        _record_selection()
        _refresh_selection(_BODY[0])


def _show_selection_menu(button):  # pragma: no cover - GUI
    _, _, QtWidgets = _qt()
    menu = QtWidgets.QMenu(button)
    for document, obj, subname in _snapshot():
        label = f"{obj}.{subname}" if subname else obj
        action = menu.addAction(label)
        action.triggered.connect(
            lambda _checked=False, ref=(document, obj, subname): _restore((ref,))
        )
    if menu.isEmpty():
        action = menu.addAction(tr("No selection"))
        action.setEnabled(False)
    menu.exec(button.mapToGlobal(button.rect().bottomLeft()))


def _rule_colour():  # pragma: no cover - GUI
    """A hairline that works on whatever the active theme paints.

    Translucent rather than a palette role, for the reason the ribbon records:
    the main window reports Window and Base as the same colour, so there is no
    contrasting role to read, and a docked child reports colours the
    application is not painted in.
    """
    _, QtGui, _ = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return "rgba(0,0,0,0.18)"
    dark = window.palette().color(QtGui.QPalette.WindowText).lightness() > 127
    return "rgba(255,255,255,0.20)" if dark else "rgba(0,0,0,0.18)"


def _divider(parent):  # pragma: no cover - GUI
    """The mockup's `sdiv`: ``width:1px; height:16px``.

    A painted widget rather than a ``QFrame`` VLine, and for a measured reason
    -- under an application stylesheet Qt stops honouring the frame shape, and
    the ribbon's six separators sampled invisible when built that way. Short,
    not full height: the drawing sets 16px against a taller bar, so the rule
    separates the chips instead of slicing the whole strip in two.
    """
    _, _, QtWidgets = _qt()
    line = QtWidgets.QFrame(parent)
    line.setObjectName("FoamCADStatusDivider")
    line.setFrameShape(QtWidgets.QFrame.NoFrame)
    line.setFixedSize(1, 16)
    line.setStyleSheet(
        "QFrame#FoamCADStatusDivider { border: 0; background: " + _rule_colour() + "; }"
    )
    return line


#: BUG-3650: short chip names by the schema numbers of Base/UnitsSchemasData.h (2 is US customary, not
#: "SI mm/kg").
UNIT_SCHEMA_NAMES = {
    0: "Standard mm/kg",
    1: "MKS m/kg",
    2: "US customary in/lb",
    3: "Imperial decimal in/lb",
    4: "Building Euro cm",
    5: "Building US ft-in",
    6: "Metric small mm",
    7: "Imperial civil ft/lb",
    8: "FEM mm/N",
    9: "Meter decimal m",
}


def units_label(schema: int) -> str:
    return tr(UNIT_SCHEMA_NAMES[schema]) if schema in UNIT_SCHEMA_NAMES else tr("schema {schema}").format(
        schema=schema)


#: BUG-3628 (PLAN-027 NS4): the units chip opens Preferences on the page that holds the unit system (group, page
#: index, combo objectName): Std_DlgPreferences opened on the last page used and the combo was reachable by Tab only.
UNITS_PREFERENCES_PAGE = ("General", 0, "comboBox_UnitSystem")


def open_units_preferences():  # pragma: no cover - GUI
    """Open Preferences > General with the unit-system combo focused (the dialog is modal: the focus is queued)."""
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    group, index, combo = UNITS_PREFERENCES_PAGE

    def focus(tries=40):
        # BUG-3628: building the dialog runs queued events, so the first tick can come before the dialog is up
        # (the page tree then kept the focus); wait for the shown combo
        dialog = QtWidgets.QApplication.activeModalWidget()
        box = dialog.findChild(QtWidgets.QComboBox, combo) if dialog is not None else None
        if box is not None and box.isVisible():
            box.setFocus(QtCore.Qt.OtherFocusReason)
        elif tries > 0:
            QtCore.QTimer.singleShot(50, lambda: focus(tries - 1))

    QtCore.QTimer.singleShot(0, focus)
    FoamGui.showPreferences(group, index)


def _units_text():  # pragma: no cover - GUI
    # BUG-3650: the schema in force (a document's own unit system wins unless the preferences ignore it),
    # not only the preference.
    try:
        schema = FoamApp.Units.getSchema()
    except Exception:  # noqa: BLE001 - no Units API: the preference
        schema = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Units").GetInt("UserSchema", 0)
    return units_label(schema)


def activity_stamp():  # pragma: no cover - GUI
    """D-08: what idle refresh ticks react to, cheap enough to read every tick.

    An unchanged stamp means nothing they show can have changed, so the tick is
    skipped instead of re-reading the selection or every ribbon QAction. None
    (in edit, or state that cannot be read) means always refresh: sketch
    solving changes state without undo.
    """
    try:
        gui = FoamGui.activeDocument()
        if gui is not None and gui.getInEdit() is not None:
            return None
        document = FoamApp.ActiveDocument
        workbench = FoamGui.activeWorkbench()
        return (
            getattr(document, "Name", None), getattr(document, "UndoCount", 0),
            getattr(document, "RedoCount", 0), _SELECTION_EVENTS[0],
            getattr(workbench, "__class__", None), _units_text(),
        )
    except Exception:
        return None


def _crossings(points, y):
    """Sorted x where the horizontal line at ``y`` crosses the polygon's edges."""
    xs = []
    px, py = points[-1]
    for cx, cy in points:
        if (cy > y) != (py > y):
            xs.append((px - cx) * (y - cy) / (py - cy) + cx)
        px, py = cx, cy
    xs.sort()
    return xs


def _point_in_polygon(x, y, points):
    return bisect.bisect(_crossings(points, y), x) % 2 == 1


def _to_coin(view, widget, x, y):  # pragma: no cover - GUI
    """A Qt widget point in Coin viewport pixels (origin bottom-left, device pixels).

    ``getObjectInfo`` reads Coin coordinates; handing it Qt's y-down point
    picked the vertically mirrored spot.
    """
    ratio = widget.devicePixelRatioF() if widget is not None else 1.0
    return x * ratio, view.getSize()[1] - round(y * ratio) - 1


def _pick_ref(view, x, y, radius=4.0):  # pragma: no cover - GUI
    """``(document, object, component)`` under a Coin viewport point, or None."""
    try:
        info = view.getObjectInfo((int(x), int(y)), radius)
    except Exception:  # noqa: BLE001 - empty ray picks are normal
        return None
    if not info:
        return None
    return (str(info.get("Document", "")), str(info.get("Object", "")),
            str(info.get("Component", "")))


def _add_pick(point):  # pragma: no cover - GUI
    try:
        ref = _pick_ref(FoamGui.activeDocument().activeView(), point.x(), point.y())
        if ref is None:
            return
        document, obj, component = ref
        if component:
            FoamGui.Selection.addSelection(document, obj, component)
        else:
            FoamGui.Selection.addSelection(document, obj)
    except Exception:  # noqa: BLE001 - empty ray picks are normal
        pass


def lasso_samples(points, step=12):
    """Grid points ``step`` apart inside the lasso polygon of ``(x, y)`` points (D-01)."""
    left, top = int(min(x for x, _ in points)), int(min(y for _, y in points))
    bottom = int(max(y for _, y in points))
    samples = []
    for y in range(top, bottom + 1, step):
        xs = _crossings(points, y)
        for x0, x1 in zip(xs[::2], xs[1::2]):
            first = left + math.ceil((x0 - left) / step) * step
            samples.extend((x, y) for x in range(first, int(x1) + 1, step) if x0 < x <= x1)
    return samples


def plan_lasso(points, boxes, pick_budget, step=12):
    """Split a lasso into ray-pick samples and whole-object picks (D-01).

    ``boxes`` maps a ref to its projected screen box ``(x0, y0, x1, y1, ...)``
    (depth entries after those are ignored), or None where it cannot be
    projected. A pick that hits costs ~0.5 us per
    document object, so ray-picking every grid point took ~1 s at 2,000
    parts. An object narrower than the grid step falls between samples anyway;
    it is chosen when its box centre is inside the lasso. Only samples over a
    wider (or unknown) object are ray-picked, and too many of them coarsen the
    grid, which turns more objects into centre picks.
    """
    left, top = int(min(x for x, _ in points)), int(min(y for _, y in points))
    width, height = int(max(x for x, _ in points)) - left, int(max(y for _, y in points)) - top
    while True:
        samples = lasso_samples(points, step)
        large = [box for box in boxes.values() if box is None or min(box[2] - box[0], box[3] - box[1]) >= step]
        if None not in large:
            # Mark the grid cells within a step of a wide object's box.
            columns, rows = width // step + 2, height // step + 2
            covered = bytearray(columns * rows)
            for x0, y0, x1, y1, *_ in large:
                i0 = max(0, int((x0 - step - left) // step))
                i1 = min(columns - 1, int((x1 + step - left) // step) + 1)
                if i1 < i0:
                    continue
                for j in range(max(0, int((y0 - step - top) // step)),
                               min(rows - 1, int((y1 + step - top) // step) + 1) + 1):
                    covered[j * columns + i0:j * columns + i1 + 1] = b"\x01" * (i1 - i0 + 1)
            samples = [(x, y) for x, y in samples
                       if covered[(y - top) // step * columns + (x - left) // step]]
        if len(samples) <= pick_budget or step > 400:
            break
        step = int(step * 1.25) + 1
    rows = {}
    small = []
    for ref, box in boxes.items():
        if box is None or min(box[2] - box[0], box[3] - box[1]) >= step:
            continue
        x, y = (box[0] + box[2]) / 2, round((box[1] + box[3]) / 2)
        if y not in rows:
            rows[y] = _crossings(points, y)
        if bisect.bisect(rows[y], x) % 2:
            small.append(ref)
    return samples, small


def hidden_candidates(refs, boxes, cell=32):
    """The refs among ``refs`` whose box centre something else may cover (D-01).

    ``boxes`` maps a ref to ``(x0, y0, x1, y1, near, far)``: its Coin-pixel
    screen box and depth range, smaller nearer. A centre-chosen object is only
    visible there if no other box covering that point starts in front of its
    far depth; these are the refs a ray pick must confirm. An unprojectable
    object (None) could cover anything.
    """
    refs = list(refs)
    if not refs or any(box is None for box in boxes.values()):
        return refs
    centres = {ref: ((boxes[ref][0] + boxes[ref][2]) / 2, (boxes[ref][1] + boxes[ref][3]) / 2)
               for ref in refs}
    lo_i = int(min(x for x, _ in centres.values()) // cell)
    hi_i = int(max(x for x, _ in centres.values()) // cell)
    lo_j = int(min(y for _, y in centres.values()) // cell)
    hi_j = int(max(y for _, y in centres.values()) // cell)
    grid = {}
    for ref, (x0, y0, x1, y1, *_rest) in boxes.items():
        for i in range(max(lo_i, int(x0 // cell)), min(hi_i, int(x1 // cell)) + 1):
            for j in range(max(lo_j, int(y0 // cell)), min(hi_j, int(y1 // cell)) + 1):
                grid.setdefault((i, j), []).append(ref)
    out = []
    for ref in refs:
        x, y = centres[ref]
        far = boxes[ref][5]
        for other in grid.get((int(x // cell), int(y // cell)), ()):
            x0, y0, x1, y1, near, _ = boxes[other]
            if other != ref and x0 <= x <= x1 and y0 <= y <= y1 and near < far:
                out.append(ref)
                break
    return out


def filtered_refs(refs, lookup=lambda document, name: None):
    """Distinct refs in first-hit order, mapped through the active filter.

    Body and Component filters select the whole object a face pick hit, so a
    lasso in those modes selects bodies instead of rejecting every face.
    """
    out = {}
    for document, name, component in refs:
        if _SELECTION_FILTER[0] in ("Body", "Component"):
            component = ""
        key = (document, name, component)
        if key in out:
            continue
        out[key] = _filter_accepts(component, lookup(document, name) if not component else None)
    return [key for key, accepted in out.items() if accepted]


def _persistent_observers():  # pragma: no cover - GUI
    """FoamCAD's long-lived selection observers (status bar, minibar, ruler, tool mode)."""
    import sys
    package = __name__.rpartition(".")[0]
    modules = [sys.modules.get(f"{package}.{name}" if package else name)
               for name in ("minibar", "ruler", "toolmode")]
    candidates = [_OBSERVER[0]] + [getattr(module, "_OBSERVER", [None])[0] for module in modules if module]
    return [observer for observer in candidates if observer is not None]


def _add_refs_batched(selection, refs):
    """Add ``refs`` through the core batch ``Selection.addSelections`` (ISSUE-25):
    one ``setSelection`` notification per document instead of one per ref, so
    every observer (tree, 3D view, property view, FoamCAD's) re-reads once.
    False when the running FoamCAD has no batch call; nothing is added then."""
    add = getattr(selection, "addSelections", None)
    if add is None:
        return False
    by_document = {}
    for document, obj, component in refs:
        by_document.setdefault(document, []).append((obj, component or ""))
    for document, pairs in by_document.items():
        add(document, pairs)
    return True


def select_refs(refs):  # pragma: no cover - GUI
    """Add many refs as one change: each FoamCAD observer hears it once (D-01).

    Every native add notifies every observer, and the status bar alone re-reads
    the whole selection each time -- 3,000 grid picks took 9-37 s. The core
    batch call notifies once for a bulk add; without it, and for a small add,
    FoamCAD's observers are detached for the per-ref adds and then told once
    through ``setSelection``.
    """
    refs = list(dict.fromkeys(refs))
    if not refs:
        return 0
    # Measure's QuickMeasure re-reads the whole selection (~130 ms at 1,900
    # objects) only to show nothing past 100 refs. It only measures while its
    # status label is visible, so hide the label for a bulk add. A small add
    # keeps the per-ref path: one SetSelection makes every observer re-read the
    # whole selection, which costs more than a few adds (2 refs: 9 ms vs 1 ms).
    quick = None
    if len(refs) > 100:
        _, _, QtWidgets = _qt()
        quick = FoamGui.getMainWindow().statusBar().findChild(QtWidgets.QLabel, "rightSideLabel")
        if quick is not None and quick.isVisible():
            quick.hide()
        else:
            quick = None
        try:
            batched = _add_refs_batched(FoamGui.Selection, refs)
        except Exception:
            if quick is not None:
                quick.show()
            raise
        if batched:
            if quick is not None:
                quick.show()
            return len(refs)
    observers = _persistent_observers()
    for observer in observers:
        FoamGui.Selection.removeObserver(observer)
    try:
        for document, obj, component in refs:
            try:
                if component:
                    FoamGui.Selection.addSelection(document, obj, component)
                else:
                    FoamGui.Selection.addSelection(document, obj)
            except Exception:  # noqa: BLE001 - object deleted since the pick
                pass
    finally:
        for observer in observers:
            FoamGui.Selection.addObserver(observer)
        if quick is not None:
            quick.show()
    for observer in observers:
        try:
            observer.setSelection(refs[-1][0])
        except Exception:  # noqa: BLE001 - one observer must not starve the rest
            pass
    return len(refs)


def _projected_boxes(view, document):  # pragma: no cover - GUI
    """Coin-pixel screen boxes ``(x0, y0, x1, y1, near, far)`` of the visible
    shapes, keyed ``(doc, name, "")``; near/far are normalised depths.

    None marks a visible object that cannot be projected (mesh, link, points,
    or a point behind a perspective camera): ray picks then cover the lasso.
    """
    import numpy
    keys, corners, boxes = [], [], {}
    for obj in document.Objects:
        key = (document.Name, obj.Name, "")
        parent = obj.getParentGeoFeatureGroup()
        shown = getattr(obj, "Visibility", False)
        while shown and parent is not None:
            shown, parent = getattr(parent, "Visibility", False), parent.getParentGeoFeatureGroup()
        if not shown or getattr(obj, "ViewObject", None) is None:
            continue
        shape = getattr(obj, "Shape", None)
        if shape is None:
            if not obj.hasExtension("App::GroupExtension"):
                boxes[key] = None
            continue
        box = shape.BoundBox
        if shape.isNull() or not box.isValid():
            continue
        parent = obj.getParentGeoFeatureGroup()
        if parent is not None:
            box = box.transformed(parent.getGlobalPlacement().toMatrix())
        keys.append(key)
        corners.extend((x, y, z, 1.0) for x in (box.XMin, box.XMax)
                       for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax))
    if not keys:
        return boxes
    width, height = view.getSize()
    matrix = numpy.array(view.getCameraNode().getViewVolume(width / height).getMatrix().getValue())
    projected = (numpy.array(corners) @ matrix).reshape(len(keys), 8, 4)
    w = projected[:, :, 3]
    behind = (w <= 1.0e-12).any(axis=1)
    xyz = projected[:, :, :3] / numpy.where(w > 1.0e-12, w, 1.0)[:, :, None]
    x = (xyz[:, :, 0] + 1.0) * 0.5 * width
    y = (xyz[:, :, 1] + 1.0) * 0.5 * height
    z = xyz[:, :, 2]
    for key, back, x0, y0, x1, y1, z0, z1 in zip(keys, behind, x.min(1), y.min(1), x.max(1),
                                                   y.max(1), z.min(1), z.max(1)):
        boxes[key] = None if back else (float(x0), float(y0), float(x1), float(y1),
                                        float(z0), float(z1))
    return boxes


def _face_frames(obj, shape, faces=None):
    """``(planes, hiding)`` of ``obj`` (D-01): ``planes`` is each face's name,
    centre and normal at its parameter centre, ``hiding`` the ``FaceN`` names
    its own solid may hide.

    A face is suspect when one of the object's vertices or face centres lies
    in front of its tangent plane at the centre. Nothing of a convex object
    does, so only a non-convex one (an L, a U, a hole) is suspect. Neither
    answer depends on the view, so both are kept per object until its shape
    changes: reading the faces and vertices is the slow part (~0.23 s a Face
    lasso at 2,000 parts). The shape is kept too, so no new shape can reuse
    its hash.
    """
    key = (obj.Document.Name, obj.Name)
    code = shape.hashCode()
    done = _frames_cached(key, code, shape)
    if done is not None:
        return done
    steps = _frames_compute(key, code, shape, faces)
    try:
        while True:
            next(steps)
    except StopIteration as finished:
        return finished.value


#: Faces read, and face rows tested, between two yields of `_frames_compute`; about 5 ms of work.
_FRAME_CHUNK = 48
#: BUG-2226: it also yields once this many ms have passed, because a few BSpline faces take 20+ ms each, so a
#: chunk of 48 can run to 50 ms. The clock is bound here so a test that replaces `time` does not feed it.
_FRAME_MS = 3.0
#: BUG-2243: vertex points per ``PartGui.vertexPoints`` call.
_POINT_CHUNK = 1024
#: BUG-1673: products of the vectorised suspect test per step (faces x points x 3).
_FRAME_PRODUCTS = 1_000_000
_TICK = time.perf_counter


def _frames_cached(key, code, shape):
    """``(planes, hiding)`` when the cache (or a placement change of the cached shape) answers, else None."""
    cached = _SELF_HIDING.get(key)
    if cached is not None and cached[0] == code:
        return cached[2], cached[1]
    if cached is not None:
        moved = _moved_frames(cached, shape)
        if moved is not None:
            _SELF_HIDING[key] = (code, cached[1], moved, shape)
            return moved, cached[1]
    return None


def _frames_compute(key, code, shape, faces=None):
    """Generator behind `_face_frames`: yields every `_FRAME_CHUNK` faces so an idle-slice driver can stop
    between chunks (a 2,353-face shell takes seconds in one piece); returns ``(planes, hiding)``.

    The suspect test is vectorised: each face's normal against every point, in blocks of faces. It is the
    same arithmetic as testing them one by one (point - centre, then the dot product), 100x faster."""
    import numpy  # noqa: PLC0415

    cached = _SELF_HIDING.get(key)
    planes = []
    # BUG-2226: `shape.Faces`, `shape.Vertexes` and `shape.BoundBox` each take 30-65 ms in one call on a
    # 2,353-face shell, a GUI turn over the 50 ms gate. A real shape is read one element at a time instead, so a
    # yield falls every `_FRAME_CHUNK` elements; the bounding box is the union of the face boxes. A subset of faces
    # (`faces`) and the fakes of the unit tests keep the whole-shape reads.
    # BUG-2243: not through countElement/getElement either: each builds a whole-shape index map in one call (17 ms
    # for the faces, 43 ms for the vertices of the pavilion), stalls the idle GUI showed every 0.9 s. `_shape_faces`
    # walks the shape's children instead, in the same order as that map. That still lists a shell's 2,353 faces in
    # one `childShapes()` call (35 ms); a build with `PartGui.faceFrames` reads plain OCCT, `_FRAME_CHUNK` faces a call.
    chunked = faces is None and hasattr(shape, "childShapes")
    reader = _frame_reader() if chunked else None
    if chunked:
        found, loose = [], []
        source = _read_faces(reader, shape) if reader else _shape_faces(shape, found, loose)
        low, high = [math.inf] * 3, [-math.inf] * 3
    else:
        source = shape.Faces if faces is None else faces
    tick = _TICK()
    index = 0
    for face in source:
        if face is _STEP:  # BUG-2243: a budgeted PartGui call was made; it is a step of its own
            yield
            tick = _TICK()
            continue
        index += 1
        try:
            u0, u1, v0, v1 = face.ParameterRange
            u, v = (u0 + u1) / 2, (v0 + v1) / 2
            planes.append((f"Face{index}", face.valueAt(u, v), face.normalAt(u, v)))
            if chunked:
                box = face.BoundBox
                low = [min(low[0], box.XMin), min(low[1], box.YMin), min(low[2], box.ZMin)]
                high = [max(high[0], box.XMax), max(high[1], box.YMax), max(high[2], box.ZMax)]
        except Exception:  # noqa: BLE001 - degenerate face
            continue
        if index % _FRAME_CHUNK == 0 or (_TICK() - tick) * 1000.0 >= _FRAME_MS:
            yield
            tick = _TICK()
    if cached is not None and faces is None and _same_frames(cached, shape, planes):
        _SELF_HIDING[key] = (code, cached[1], planes, shape)
        return planes, cached[1]
    points = [centre for _, centre, _ in planes]
    if chunked:  # a vertex shared by n edges is read n times; kept once, so the cloud stays the size it was
        yield  # the last faces and the first points are each a call: not both in one step
        tick = _TICK()
        seen = set()
        number = 0
        for point in _read_points(reader, shape) if reader else _shape_points(found + loose):
            if point is _STEP:
                yield
                tick = _TICK()
                continue
            number += 1
            xyz = (point[0], point[1], point[2])
            if xyz not in seen:
                seen.add(xyz)
                points.append(xyz)
            if number % _FRAME_CHUNK == 0 or (_TICK() - tick) * 1000.0 >= _FRAME_MS:
                yield
                tick = _TICK()
        diagonal = math.dist(low, high) if planes else 0.0
    else:
        points.extend(vertex.Point for vertex in shape.Vertexes)
        diagonal = shape.BoundBox.DiagonalLength
    yield
    tolerance = 1.0e-6 * max(1.0, diagonal)
    hiding = set()
    if planes and points:
        cloud = numpy.array([(p[0], p[1], p[2]) for p in points], dtype=float)
        yield
        centres = numpy.array([(c[0], c[1], c[2]) for _, c, _ in planes], dtype=float)
        normals = numpy.array([(n[0], n[1], n[2]) for _, _, n in planes], dtype=float)
        # BUG-1673: about 1 M products a step (~4 ms); at 4 M a 2,000-body assembly's compound took 15-20 ms a step
        block = max(1, min(_FRAME_CHUNK, _FRAME_PRODUCTS // (3 * len(cloud))))
        for first in range(0, len(planes), block):
            offsets = cloud[None, :, :] - centres[first:first + block, None, :]
            suspect = (numpy.einsum('fpk,fk->fp', offsets, normals[first:first + block]) > tolerance).any(axis=1)
            hiding.update(planes[first + i][0] for i in numpy.nonzero(suspect)[0])
            yield
    hiding = frozenset(hiding)
    _SELF_HIDING[key] = (code, hiding, planes, shape)
    return planes, hiding


def _frame_reader():
    """BUG-2243: the PartGui module when it has `faceFrames` (and `vertexPoints`), else None."""
    try:
        import PartGui  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - no GUI module (headless, unit tests)
        return None
    return PartGui if hasattr(PartGui, "faceFrames") and hasattr(PartGui, "vertexPoints") else None


class _FaceRow:
    """BUG-2243: one face read by ``PartGui.faceFrames``, answering the calls `_frames_compute` makes on a Part face
    (its centre and normal are already at the middle of the parameter range)."""

    ParameterRange = (0.0, 0.0, 0.0, 0.0)
    _EMPTY = types.SimpleNamespace(XMin=math.inf, YMin=math.inf, ZMin=math.inf,
                                   XMax=-math.inf, YMax=-math.inf, ZMax=-math.inf)

    def __init__(self, row, box=None):
        self.centre, self.normal = FoamApp.Vector(*row[0]), FoamApp.Vector(*row[1])
        box = row[2] if len(row) > 2 else box
        self.BoundBox = self._EMPTY if box is None else types.SimpleNamespace(
            XMin=box[0], YMin=box[1], ZMin=box[2], XMax=box[3], YMax=box[4], ZMax=box[5])

    def valueAt(self, _u, _v):  # noqa: N802 - Part.Face API
        return self.centre

    def normalAt(self, _u, _v):  # noqa: N802 - Part.Face API
        return self.normal


#: BUG-2243 (R31): yielded by `_read_faces` / `_read_points` after each budgeted PartGui call, so that call is a step
#: of `_frames_compute` on its own.
_STEP = object()


def _read_faces(reader, shape):
    """BUG-2243: the faces of ``shape`` in ``FaceN`` order, `_FRAME_CHUNK` per ``faceFrames`` call; None for a face
    without a normal (skipped, its number kept).

    R31: a call mapped the faces again and read up to 48 faces, 25-35 ms when a BSpline face of 1,000 edges was among
    them (each read built its surface adaptor three times, 7-8 ms each). A build with ``faceBoxes`` keeps the map
    across calls and takes a budget: each call stops at `_FRAME_MS`, or before such a face unless it is the first, and
    the boxes are read in calls of their own; `_STEP` follows every call."""
    if hasattr(reader, "faceBoxes"):
        first, count = 1, -1
        while count < 0 or first <= count:
            count, rows = reader.faceFrames(shape, first, first + _FRAME_CHUNK - 1, _FRAME_MS)
            yield _STEP
            boxes = []
            while len(boxes) < len(rows):
                boxes.extend(reader.faceBoxes(shape, first + len(boxes), first + len(rows) - 1, _FRAME_MS)[1])
                yield _STEP
            for row, box in zip(rows, boxes):
                yield None if row is None else _FaceRow(row, box)
            first += len(rows)
        return
    first, count = 1, 1
    while first <= count:
        count, rows = reader.faceFrames(shape, first, first + _FRAME_CHUNK - 1)
        for row in rows:
            yield None if row is None else _FaceRow(row)
        first += _FRAME_CHUNK


def _read_points(reader, shape):
    """BUG-2243: every vertex point of ``shape``, `_POINT_CHUNK` per ``vertexPoints`` call (each call maps the
    vertices again, about 1 ms on the pavilion, so more per call than faces).

    R31: on the pavilion that map took 12 ms a call. A build with ``faceBoxes`` keeps it across calls, grown within
    `_FRAME_MS` a call (count -1 until complete); `_STEP` follows every call."""
    if hasattr(reader, "faceBoxes"):
        first, count = 1, -1
        while count < 0 or first <= count:
            count, points = reader.vertexPoints(shape, first, first + _POINT_CHUNK - 1, _FRAME_MS)
            yield _STEP
            yield from points
            first += len(points)
        return
    first, count = 1, 1
    while first <= count:
        count, points = reader.vertexPoints(shape, first, first + _POINT_CHUNK - 1)
        yield from points
        first += _POINT_CHUNK


_CONTAINERS = ("Compound", "CompSolid", "Solid", "Shell")


def _shape_faces(shape, found, loose):
    """BUG-2243: the faces of ``shape`` one at a time, numbered as ``FaceN`` names them, with no whole-shape map.

    ``FaceN`` is the order of OCCT's face map (TopExp::MapShapes): a depth-first walk of the children with
    orientation and placement carried down, a face seen again (``isSame``, whatever its orientation) kept at its first
    place. ``childShapes`` lists the direct children only, so each step is small. Every face is also added to
    ``found``, and each wire, edge or vertex outside all faces to ``loose``, for `_shape_points`."""
    kind = shape.ShapeType
    if kind == "Face":
        found.append(shape)
        yield shape
        return
    if kind not in _CONTAINERS:
        loose.append(shape)
        return
    seen = {}  # ShapeMapHasher code -> the faces with it (it ignores orientation, as isSame does)
    stack = [iter(shape.childShapes())]
    while stack:
        child = next(stack[-1], None)
        if child is None:
            stack.pop()
            continue
        kind = child.ShapeType
        if kind == "Face":
            same = seen.setdefault(child.hashCode(), [])
            if any(child.isSame(other) for other in same):
                continue
            same.append(child)
            found.append(child)
            yield child
        elif kind in _CONTAINERS:
            stack.append(iter(child.childShapes()))
        else:
            loose.append(child)


def _shape_points(nodes):
    """BUG-2243: the points of every vertex under ``nodes`` (faces and loose wires, edges or vertices), walked through
    ``childShapes``; a vertex shared by several edges comes once per edge."""
    stack = [iter(nodes)]
    while stack:
        node = next(stack[-1], None)
        if node is None:
            stack.pop()
        elif node.ShapeType == "Vertex":
            yield node.Point
        else:
            stack.append(iter(node.childShapes()))


def _moved_frames(cached, shape):
    """The cached planes carried to ``shape`` when it is the cached shape moved
    (ISSUE-25 D-01): same geometry, new placement, so nothing is re-read and
    the self-hiding answer, a property of the solid alone, still holds."""
    old = cached[3]
    try:
        if not old.isPartner(shape) or old.Orientation != shape.Orientation:
            return None
        delta = shape.Placement.multiply(old.Placement.inverse())
        rotation = delta.Rotation
        return [(name, delta.multVec(centre), rotation.multVec(normal))
                for name, centre, normal in cached[2]]
    except Exception:  # noqa: BLE001 - a scaled location: read the faces again
        return None


def _same_frames(cached, shape, planes):
    """Whether freshly read ``planes`` are the cached ones carried by the
    placement change (ISSUE-25): a recompute rebuilds a parametric part (a
    box) as a new, non-partner shape with the same faces. Its self-hiding
    answer then still holds, so its vertices are not read (~40% of a read)."""
    if len(planes) != len(cached[2]):
        return False
    try:
        delta = shape.Placement.multiply(cached[3].Placement.inverse())
        rotation = delta.Rotation
        for (name, centre, normal), (old, old_centre, old_normal) in zip(planes, cached[2]):
            moved = centre - delta.multVec(old_centre)
            turned = normal - rotation.multVec(old_normal)
            if name != old or moved.dot(moved) > 1.0e-12 or turned.dot(turned) > 1.0e-12:
                return False
    except Exception:  # noqa: BLE001 - no placement to compare: read it all
        return False
    return True


def _self_hiding(obj, shape, faces):
    """``FaceN`` names of ``obj`` whose own solid may hide them (D-01)."""
    return _face_frames(obj, shape, faces)[1]


def _warm_self_hiding():  # pragma: no cover - GUI
    """Fill ``_self_hiding`` for the active document in ~15 ms idle slices.

    Reading the vertices of 2,000 parts takes ~0.4 s; done on the first Face
    lasso it would add that to the release. Choosing the Face filter starts it
    instead, and it stops once the filter or the document changes.
    """
    QtCore, _, _ = _qt()
    document = FoamApp.ActiveDocument
    if document is None:
        return
    pending = [obj for obj in document.Objects
               if getattr(obj, "Visibility", False) and getattr(obj, "Shape", None) is not None]
    running = []  # the `_frames_compute` generator of the big shape being read, resumed in the next slice

    def step():
        if _SELECTION_FILTER[0] != "Face" or FoamApp.ActiveDocument is not document:
            return
        end = time.perf_counter() + 0.015
        while (pending or running) and time.perf_counter() < end:
            if running:  # BUG-2226: a 2,353-face shell is read in chunks, not in one 0.5 s turn
                try:
                    next(running[0])
                except Exception:  # noqa: BLE001 - finished (StopIteration) or the shape went away
                    running.clear()
                continue
            obj = pending.pop()
            try:
                shape = obj.Shape
                if not shape.isNull():
                    key, code = (obj.Document.Name, obj.Name), shape.hashCode()
                    if _frames_cached(key, code, shape) is None:
                        running.append(_frames_compute(key, code, shape))
            except Exception:  # noqa: BLE001 - deleted since the filter changed
                pass
        if pending or running:
            QtCore.QTimer.singleShot(0, step)
    QtCore.QTimer.singleShot(0, step)


_FRAME_WARMER = [None]


class _FrameWarmer:
    """Keeps ``_face_frames`` current as documents open and shapes change
    (ISSUE-25 D-01), so the first Face lasso on a new or edited document finds
    them ready instead of reading every face on release.

    Work runs in ~8 ms slices on a 16 ms timer, not a 0 ms chain, so input,
    paint and other timers interleave with it. BUG-1673: at 10 ms the next
    slice came due while a click's highlight frame painted and ran in the same
    event-loop turn (about 20 ms of each click on a 2,000-body assembly).
    """

    SLICE_S = 0.004
    INTERVAL_MS = 16
    #: BUG-4500 (lead, after run 6n-lead on NVIDIA): after the display queue drains, the first slice waits this long, so
    #: the warmer's OCCT reads do not share the drain's turns (last adopt, its redraw, the view fit) and stall the end
    #: of a cold show. Slices are at most `SLICE_S`: a step does not start when the last one would overrun it.
    #: BUG-4505: and the first step still comes within 250 ms of the display going idle (R37 round A: 289-292 ms).
    DRAIN_QUIET_MS = 120
    #: BUG-1673 frame.large: no slice runs until the active view's camera has rested this long. Slices (and an
    #: unsliced shape read of 20-45 ms) ran inside the frames of an orbit: on the 2,000-link assembly the frames
    #: were 28 ms with a 56 ms spike for the first 300 ms after the open, against 16.7 ms with the warmer off.
    CAMERA_REST_S = 0.25
    #: BUG-1673 select: a (pre-)selection change starts the same rest. A slice (8 ms of face reads and numpy) ran in
    #: the event-queue drain after most clicks on the 2,000-body fixtures (lane-K probe 18, run 7).

    def __init__(self, timer):
        self.pending = {}  # (document, object) -> None, in arrival order
        self.running = None  # (key, generator) of a shape whose frames are being computed in chunks
        self.opening = {}  # documents created, queued whole once not Restoring
        self.deferred = False  # BUG-2226: waiting for the display queue to go idle (`_defer_to_display`)
        self.idle_seen = False  # BUG-4505: the display queue said idle (adopt queue included) since work was queued
        self.camera = None  # BUG-1673: the active view's last camera (`_camera_key`) and when it last changed
        self.moved_at = 0.0
        self.after_drain = False  # BUG-4505: the first step after `_resume` takes the camera as it is
        self.timer = timer
        timer.setInterval(self.INTERVAL_MS)
        timer.timeout.connect(self.step)

    def queue(self, document, names):
        if names:
            self.idle_seen = False  # a shown or changed shape is about to be meshed and adopted
        for name in names:
            self.pending[(document, name)] = None
            if self.running is not None and self.running[0] == (document, name):
                self.running = None  # the shape it was reading may have changed: start again
        if self.pending and not self.timer.isActive() and not self.deferred:
            self.timer.start()

    def queue_document(self, document):
        self.queue(document.Name, [obj.Name for obj in document.Objects])

    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API
        # Python observers never get slotFinishRestoreDocument (NEW-1); an
        # opened document is created empty and filled while Restoring, so it
        # is queued whole by step() once the restore has finished.
        self.opening[document.Name] = None
        if not self.timer.isActive() and not self.deferred:
            self.timer.start()

    def slotChangedObject(self, obj, prop, *_args):  # noqa: N802 - FoamCAD API
        if prop in ("Shape", "Placement", "Visibility"):
            try:
                self.queue(obj.Document.Name, [obj.Name])
            except Exception:  # noqa: BLE001 - object being torn down
                pass

    def slotDeletedObject(self, obj, *_args):  # noqa: N802 - FoamCAD API
        try:
            key = (obj.Document.Name, obj.Name)
        except Exception:  # noqa: BLE001
            return
        self.pending.pop(key, None)
        if self.running is not None and self.running[0] == key:
            self.running = None
        _SELF_HIDING.pop(key, None)

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD API
        name = document.Name
        self.opening.pop(name, None)
        if self.running is not None and self.running[0][0] == name:
            self.running = None
        for store in (self.pending, _SELF_HIDING):
            for key in [key for key in store if key[0] == name]:
                del store[key]

    def step(self):
        self.timer.setInterval(self.INTERVAL_MS)  # after the quiet wait of `_resume`
        for name in list(self.opening):
            try:
                document = FoamApp.getDocument(name)
                if document.Restoring:
                    continue
                del self.opening[name]
                self.queue_document(document)
            except Exception:  # noqa: BLE001 - closed since it was created
                self.opening.pop(name, None)
        if (self.pending or self.running is not None) and _defer_to_display(self._resume, self.idle_seen):
            self.deferred = True
            self.timer.stop()
            return
        if self.after_drain:
            # BUG-4505 (R37 round A): the drain's own view fit, or the first camera the warmer ever sees, is not the user
            # moving it. Counted as a move, it started a `CAMERA_REST_S` wait after the quiet one: the first step came
            # 289-292 ms after the display went idle. A user orbit changes the camera again on the next tick.
            self.after_drain = False
            self.camera = _camera_key()
        if self._camera_moving():  # the timer keeps ticking; work resumes once the camera rests
            return
        last = time.perf_counter()
        end = last + self.SLICE_S
        while self.pending or self.running is not None:
            now = time.perf_counter()
            if now + (now - last) >= end:  # BUG-4500: the next step, as long as the last one, would overrun the slice
                break
            last = now
            if self.running is not None:
                key, steps = self.running
                try:
                    next(steps)
                except StopIteration:
                    self.running = None
                except Exception:  # noqa: BLE001 - the shape went away mid-read
                    self.running = None
                continue
            key = next(iter(self.pending))
            del self.pending[key]
            try:
                document = FoamApp.getDocument(key[0])
                if document.Restoring or document.Recomputing:
                    self.pending[key] = None  # finish after the document settles
                    break
                obj = document.getObject(key[1])
                if obj is None or not getattr(obj, "Visibility", False):
                    continue
                shape = getattr(obj, "Shape", None)
                if shape is not None and not shape.isNull():
                    code = shape.hashCode()
                    if _frames_cached(key, code, shape) is None:
                        self.running = (key, _frames_compute(key, code, shape))
            except Exception:  # noqa: BLE001 - closed or deleted since queued
                continue
        if not self.pending and not self.opening and self.running is None:
            self.timer.stop()

    def _user_acted(self, *_args):
        self.moved_at = time.perf_counter()

    addSelection = removeSelection = setSelection = clearSelection = _user_acted  # noqa: N815 - FoamCAD API
    setPreselection = removePreselection = _user_acted  # noqa: N815

    def _camera_moving(self):
        """BUG-1673: True while the active view's camera changed, or the (pre-)selection did, within ``CAMERA_REST_S``
        (orbit, pan, zoom, a click or hover on the model)."""
        key = _camera_key()
        if key is None:
            return False
        now = time.perf_counter()
        if key != self.camera:
            self.camera, self.moved_at = key, now
        return now - self.moved_at < self.CAMERA_REST_S

    def _resume(self):
        self.deferred = False
        self.idle_seen = True
        self.after_drain = True
        if (self.pending or self.opening or self.running is not None) and not self.timer.isActive():
            self.timer.setInterval(self.DRAIN_QUIET_MS)
            self.timer.start()


def _camera_key():
    """BUG-1673: the active 3D view's camera as a comparable tuple, or None without one."""
    try:
        camera = FoamGui.activeDocument().activeView().getCameraNode()
        zoom = camera.height if hasattr(camera, "height") else camera.heightAngle
        return (camera.orientation.getValue().getValue(), camera.position.getValue().getValue(), zoom.getValue())
    except Exception:  # noqa: BLE001 - no document, not a 3D view, or a view being closed
        return None


def _defer_to_display(resume, idle_seen=True):
    """BUG-2226 (W7-X24): True, with `resume` queued on ``PartGui.whenDisplayIdle``, while display meshes are pending.

    BUG-4505: ``displayStats()["pending"]`` counts meshes building and queued, not the adopt queue that hands them to
    the scene afterwards in GUI-thread slices. So until ``whenDisplayIdle`` (which waits for that queue too) has
    answered once since work was queued (``idle_seen``), the warmer waits for it. A show or shape change queues its
    object, which clears ``idle_seen`` again.

    The warmer reads a shape's faces and vertices through OCCT on the GUI thread, and one read can take 20-45 ms on a
    2,336-face shell (the first ``getElement("Vertex1")`` builds the vertex map: 43 ms). Run while the background
    display draws that same shape, those reads doubled the GUI turns the G1 gate measures; the frames are only a head
    start for the next Face lasso, so they wait until the display is idle. False when there is no display queue."""
    try:
        import PartGui  # noqa: PLC0415

        if idle_seen and PartGui.displayStats()["pending"] == 0:
            return False
        PartGui.whenDisplayIdle(resume)
    except Exception:  # noqa: BLE001 - a build without the display queue: never defer
        return False
    return True


def _install_frame_warmer():  # pragma: no cover - GUI
    if _FRAME_WARMER[0] is not None:
        return
    QtCore, _, _ = _qt()
    # BUG-2226: the first `import numpy` takes ~60 ms. A thread pays it in GIL-sized slices, not a GUI turn.
    import threading  # noqa: PLC0415

    threading.Thread(target=lambda: __import__("numpy"), name="FoamCAD-numpy-prefetch", daemon=True).start()
    _FRAME_WARMER[0] = _FrameWarmer(QtCore.QTimer(FoamGui.getMainWindow()))
    FoamApp.addDocumentObserver(_FRAME_WARMER[0])
    FoamGui.Selection.addObserver(_FRAME_WARMER[0])  # BUG-1673 select: rests after a click too
    for document in FoamApp.listDocuments().values():  # opened before the workbench
        _FRAME_WARMER[0].queue_document(document)


def _front_faces(obj, direction, eye=None, ambiguous=None):
    """``FaceN`` names of ``obj`` turned towards the camera (D-01).

    ``direction`` is the view direction; ``eye`` the camera position of a
    perspective view (the direction then runs from it to each face). For a
    convex object these are exactly its visible faces. A centre ray pick on an
    object a few pixels wide often lands on an edge, and cost ~1 ms per object
    at 2,000 parts, so the Face filter reads the normals instead.

    With a list ``ambiguous``, the front faces the object itself may hide
    (``_self_hiding``) are appended to it; those need a ray pick.
    """
    parent = obj.getParentGeoFeatureGroup()
    placement = parent.getGlobalPlacement() if parent is not None else None
    rotation = placement.Rotation if placement is not None else None
    names = []
    planes, hiding = _face_frames(obj, obj.Shape)
    for name, point, normal in planes:
        if rotation is not None:
            normal = rotation.multVec(normal)
        if eye is not None:
            direction = (placement.multVec(point) if placement is not None else point) - eye
        if normal.dot(direction) < 0:
            names.append(name)
    if ambiguous is not None:
        ambiguous.extend(name for name in names if name in hiding)
    return names


def _face_point(face):  # pragma: no cover - GUI
    """A point inside ``face``: its parameter centre, or else (an L-shaped
    face whose centre falls in the notch) the centre of its largest triangle."""
    u0, u1, v0, v1 = face.ParameterRange
    if face.isPartOfDomain((u0 + u1) / 2, (v0 + v1) / 2):
        return face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
    nodes, triangles = face.tessellate(0.1 * max(face.BoundBox.DiagonalLength, 1.0e-6))

    def area(triangle):
        a, b, c = (nodes[i] for i in triangle)
        return (b - a).cross(c - a).Length
    a, b, c = (nodes[i] for i in max(triangles, key=area))
    return (a + b + c) * (1.0 / 3.0)


def _lasso_select(points, widget=None):  # pragma: no cover - GUI
    view = FoamGui.activeDocument().activeView()
    document = FoamGui.activeDocument().Document
    polygon = [_to_coin(view, widget, point.x(), point.y()) for point in points]
    # ~0.3 s of ray picks; each costs about 20 us + 0.55 us per document object.
    budget = int(0.3 / (2.0e-5 + 5.5e-7 * len(document.Objects)))
    boxes = _projected_boxes(view, document)
    samples, small = plan_lasso(polygon, boxes, budget)
    # A 4 px pick prefers vertices; only Edge/Vertex filters want that.
    radius = 4.0 if _SELECTION_FILTER[0] in ("Edge", "Vertex") else 1.0
    hits = [hit for hit in (_pick_ref(view, x, y, radius) for x, y in samples) if hit]
    picked = {hit[:2] for hit in hits}
    small = [ref for ref in small if ref[:2] not in picked]
    # A centre-chosen object is confirmed by a ray pick at its centre when an
    # Edge/Vertex filter needs the element's name, or when something may hide
    # it. The Face filter takes the object's camera-facing faces instead.
    face = _SELECTION_FILTER[0] == "Face"
    element = _SELECTION_FILTER[0] in ("Edge", "Vertex")
    confirm = set(small if element else hidden_candidates(small, boxes))

    direction, eye = view.getViewDirection(), None
    if view.getCameraType() == "Perspective":
        eye = FoamApp.Vector(*view.getCameraNode().position.getValue().getValue())

    def faces_of(ref):
        obj = document.getObject(ref[1])
        if obj is None:
            return []
        ambiguous = []
        names = _front_faces(obj, direction, eye, ambiguous)
        if ambiguous:
            # The object may hide these itself: keep one only if a ray pick
            # at a point inside it does not hit something else first.
            parent = obj.getParentGeoFeatureGroup()
            placement = parent.getGlobalPlacement() if parent is not None else None
            for name in ambiguous:
                try:
                    point = _face_point(obj.Shape.getElement(name))
                    if placement is not None:
                        point = placement.multVec(point)
                    x, y = view.getPointOnViewport(point)
                    hit = _pick_ref(view, x, y, radius)
                except Exception:  # noqa: BLE001 - keep the face on a failed pick
                    continue
                if hit is not None and (hit[:2] != ref[:2] or
                                        (hit[2].startswith("Face") and hit[2] != name)):
                    names.remove(name)
        return [(ref[0], ref[1], name) for name in names]

    for ref in small:
        if ref not in confirm:
            hits.extend(faces_of(ref) if face else [ref])
            continue
        x0, y0, x1, y1 = boxes[ref][:4]
        hit = _pick_ref(view, (x0 + x1) / 2, round((y0 + y1) / 2), radius)
        if hit is not None and hit[:2] == ref[:2]:
            hits.extend(faces_of(ref) if face else [hit if element else ref])
        elif hit is None and not element:
            # The centre misses it (a ring): nothing proves it hidden.
            hits.extend(faces_of(ref) if face else [ref])

    def lookup(document, name):
        try:
            return FoamApp.getDocument(document).getObject(name)
        except Exception:  # noqa: BLE001 - closing document
            return None
    return select_refs(filtered_refs(hits, lookup))


def _lasso_path(canvas):  # pragma: no cover - GUI
    """A dashed outline of the lasso drawn over the canvas while dragging."""
    QtCore, QtGui, QtWidgets = _qt()

    class LassoPath(QtWidgets.QWidget):
        def __init__(self, parent):
            super().__init__(parent)
            self.setObjectName("FoamCADLassoPath")
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            self.setAttribute(QtCore.Qt.WA_NoSystemBackground)
            self.setGeometry(parent.rect())
            self.points = []
            self.show()

        def paintEvent(self, _event):  # noqa: N802 - Qt API
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(self.palette().color(QtGui.QPalette.Highlight), 1.5,
                                      QtCore.Qt.DashLine))
            painter.drawPolygon(QtGui.QPolygon(self.points))
            painter.end()

    return LassoPath(canvas)


def _box_select():  # pragma: no cover - GUI
    """BUG-4584: box selection works in the active window only; when that was another window of the document (its
    spreadsheet, a drawing), the box went there and a drag in the 3D view selected nothing. Its 3D view comes first."""
    try:
        FoamGui.activateView("Gui::View3DInventor", False)
    except Exception:  # noqa: BLE001 - no document or no 3D view: the command does nothing, as before
        pass
    FoamGui.runCommand("Std_BoxElementSelection")


def _selection_gestures(body):  # pragma: no cover - GUI
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()

    class GestureFilter(QtCore.QObject):
        mode = ""
        points = None
        widget = None
        path = None
        painted = None

        def activate(self, mode):
            self.mode = mode
            for name, button in body._foamcad_select_buttons.items():
                button.setChecked(name == mode)

        def finish(self):
            end_selection_gesture()
            if self.path is not None:
                self.path.deleteLater()
            self.mode = ""
            self.points = None
            self.widget = None
            self.path = None
            self.painted = None
            for button in body._foamcad_select_buttons.values():
                button.setChecked(False)

        def eventFilter(self, watched, event, event_type=None):  # noqa: N802 - Qt API
            if not self.mode or not isinstance(watched, QtWidgets.QWidget):
                return False
            if watched is body or body.isAncestorOf(watched):
                return False
            from .input_context import is_model_viewport, native_edit_active

            if not is_model_viewport(watched) or native_edit_active():
                return False
            event_type = event.type() if event_type is None else event_type
            # Ask for a cursor position only from events that carry one. This
            # filter is installed application-wide while a gesture is armed, so
            # it also sees timer, paint and layout events -- and QTimerEvent has
            # neither `position()` nor `pos()`. Reading it unconditionally threw
            # inside `eventFilter`, where an exception cannot propagate to
            # anything that would report it, and left the gesture wedged.
            if event_type not in (
                QtCore.QEvent.MouseButtonPress,
                QtCore.QEvent.MouseMove,
                QtCore.QEvent.MouseButtonRelease,
            ):
                return False
            position = event.position().toPoint() if hasattr(event, "position") else event.pos()
            if event_type == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                begin_selection_gesture()
                self.widget = watched
                self.points = [position]
                if not (event.modifiers() & QtCore.Qt.ControlModifier):
                    FoamGui.Selection.clearSelection()
                if self.mode == "paint":
                    self.painted = set()
                    self.paint(position)
                elif self.mode == "lasso":
                    self.path = _lasso_path(watched)
                    if _SELECTION_FILTER[0] == "Face":
                        _warm_self_hiding()  # the drag hides what the filter change could not
                return True
            if self.points is not None and watched is self.widget and event_type == QtCore.QEvent.MouseMove:
                self.points.append(position)
                if self.mode == "paint":
                    self.paint(position)
                elif self.path is not None:
                    self.path.points = self.points
                    self.path.update()
                return True
            if (
                self.points is not None
                and watched is self.widget
                and event_type == QtCore.QEvent.MouseButtonRelease
                and event.button() == QtCore.Qt.LeftButton
            ):
                self.points.append(position)
                if self.mode == "lasso" and len(self.points) >= 3:
                    _lasso_select(self.points, self.widget)
                self.finish()
                return True
            return False

        def paint(self, position):
            # Paint re-hits the same face on every mouse move; add each once.
            view = FoamGui.activeDocument().activeView()
            ref = _pick_ref(view, *_to_coin(view, self.widget, position.x(), position.y()))
            if ref is not None and ref not in self.painted:
                self.painted.add(ref)
                document, obj, component = ref
                if component:
                    FoamGui.Selection.addSelection(document, obj, component)
                else:
                    FoamGui.Selection.addSelection(document, obj)

    from . import event_dispatch  # noqa: PLC0415

    gesture = GestureFilter(body)
    event_dispatch.install(QtWidgets.QApplication.instance(), gesture, (  # BUG-2662
        QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease))
    return gesture


def _refresh_selection(container):  # pragma: no cover - GUI
    if container is None:
        return
    container._foamcad_selection.setText(_selection_text())
    container._foamcad_measure.setText(_measurement_text())
    container._foamcad_measure.setToolTip(_measurement_tooltip())  # after the text: it reads that reading
    _poll_pending_measurement(container)
    selected = FoamGui.Selection.getSelection()
    container._foamcad_parent.setEnabled(len(selected) == 1)
    container._foamcad_child.setEnabled(len(selected) == 1)
    container._foamcad_revert.setEnabled(bool(_SELECTION_HISTORY))


#: BUG-4518: whether a re-read of a pending measurement (an area thread) is queued.
_MEASURE_POLL = [False]


def _poll_pending_measurement(container):  # pragma: no cover - GUI
    """While the measurement chip waits for its area thread, read it again every 100 ms (one queued re-read)."""
    try:
        from .measure_zone import measurement_pending  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from measure_zone import measurement_pending  # type: ignore[no-redef]  # noqa: PLC0415
    if _MEASURE_POLL[0] or not measurement_pending():
        return
    _MEASURE_POLL[0] = True

    def again():
        _MEASURE_POLL[0] = False
        try:
            _refresh_selection(container)
        except RuntimeError:  # the status bar was deleted
            pass

    _qt()[0].QTimer.singleShot(100, again)


def _refresh(container, publication_requested=False):  # pragma: no cover - GUI
    _refresh_selection(container)
    container._foamcad_units.setText(_units_text())
    if not publication_requested:
        return
    document = FoamApp.ActiveDocument
    if document is None:
        container._foamcad_publication.setText(tr("NO DOCUMENT"))
        return
    try:
        from .commands_query import ask

        # Quiet: this runs on a 1.5s timer, and the user did not ask for it.
        # A refusal or error still prints -- a poll that has started failing is
        # worth knowing about; forty identical successes a minute are not.
        result = ask("QUERY.PUBLICATION_STATUS", quiet=True)
        if result is not None and result.answered:
            state = publication_state(result.payload)
            shown = tr(_STATE_LABEL.get(state, state))
            container._foamcad_publication.setText(shown)
            readiness = result.payload.get("readiness", {}) or {}
            revision = readiness.get("revision", "—")
            # Publication readiness is not the document's saved/modified state.
            # Let FoamCAD own its title and unsaved marker.
            container._foamcad_publication.setToolTip(
                tr("Publication: {state}\nGeometry revision: {revision}").format(state=shown.lower(),
                                                                                  revision=revision)
            )
        else:
            container._foamcad_publication.setText(tr("NOT CHECKED"))
    except Exception as exc:  # noqa: BLE001
        container._foamcad_publication.setText(tr("NOT CHECKED"))
        container._foamcad_publication.setToolTip(str(exc))


def _set_hover(text):  # pragma: no cover - GUI
    label = getattr(_BODY[0], "_foamcad_hover", None)
    if label is not None and label.text() != text:
        label.setText(text)


def keeps_notice(tool_id, hint, notice_showing, level) -> bool:
    """Whether a new tool context leaves a warning or error notice still on show in the prompt (pure).

    A selection hint never covers a refusal (BUG-1212 class). PLAN-027 RP2 (BUG-3727/3938): nor does a tool
    closing: a Mirror that committed with a warning ("... lies exactly on K09 ...") wrote it to the prompt, and
    the form closing on that commit put back "Select - ..." at once, so the warning was seen only in the Report
    view. A tool opening still shows its own instructions."""
    return bool(notice_showing and level in _NOTICE_STYLE and (hint or not tool_id))


def set_tool_context(tool_id="", instructions="", *, hint=False):  # pragma: no cover - GUI
    prompt = instructions.strip() or (
        tr("{tool_id}: use the contextual Options form").format(tool_id=tr(tool_id)) if tool_id else tr(IDLE_PROMPT)
    )
    _TOOL_CONTEXT[:] = [tool_id, prompt]
    try:  # BUG-2890: a tool waiting for picks shows the pick cursor in the 3D view; Select shows the arrow
        from .gestures import apply_pick_cursor
        apply_pick_cursor()
    except Exception:  # noqa: BLE001 - no view yet
        pass
    measure = getattr(_BODY[0], "_foamcad_measure", None)
    if measure is not None:  # BUG-3565: the reading says "(as picked)" while a tool is open, and not after
        from .measure_zone import as_picked  # noqa: PLC0415
        measure.setText(as_picked(measure.text(), tool_id))
    timer = _NOTICE_TIMER[0]
    if keeps_notice(tool_id, hint, timer is not None and timer.isActive(), _NOTICE_LEVEL[0]):
        return  # the restore paints the context
    if _BODY[0] is not None:
        _BODY[0]._foamcad_prompt.setText(prompt if tool_id and not hint else _resting_text())


#: BUG-5006: the line of `say` on show or waiting behind a notice, and whether it may cover a tool's instructions
_SAID = ["", False]
_SAID_TIMER = [None]


def _resting_text() -> str:
    """What the prompt zone shows when no notice covers it: the line of `say`, else the tool's prompt."""
    if _SAID[0] and (_SAID[1] or not _TOOL_CONTEXT[0]):
        return _SAID[0]
    return tr(_TOOL_CONTEXT[1])


def say(text, ms=5000, over_tool=None):  # pragma: no cover - GUI
    """BUG-5006: show a line about work under way ("Saving Plate: ...") for ``ms``; 0 stays until the next line, and an
    empty text ends it. The native message place has no width beside FoamCAD's zone, so the line goes to the prompt
    zone. It covers a plain notice, never a warning or an error, and not a tool's instructions when it stays
    (``over_tool`` decides otherwise). It is no notice: the Notices history does not keep it."""
    import FoamGui  # noqa: PLC0415 - the one of now: a test's stand-in must not outlive it here

    window = FoamGui.getMainWindow()
    if window is None:
        return
    window.statusBar().showMessage(text, ms)
    body = _BODY[0]
    if body is None:
        return
    try:
        QtCore, _, _ = _qt()
        _SAID[:] = [text, ms > 0 if over_tool is None else over_tool]
        timer = _SAID_TIMER[0]
        if timer is None:
            timer = _SAID_TIMER[0] = QtCore.QTimer(body)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: _paint_said(clear=True))
        timer.stop()
        if text and ms:
            timer.start(ms)
        _paint_said()
    except (AttributeError, RuntimeError):  # the bar is being torn down
        _SAID_TIMER[0] = None


def _paint_said(clear=False):  # pragma: no cover - GUI
    """Bring the prompt zone in line with `_SAID`; a notice goes on: a plain one only when no line is said."""
    if clear:
        _SAID[0] = ""
    notice = _NOTICE_TIMER[0]
    if notice is not None and notice.isActive() and (_NOTICE_LEVEL[0] in _NOTICE_STYLE or not _SAID[0]):
        return
    end_notice()
    if _SAID[0] and _resting_text() == _SAID[0]:
        _make_room(_BODY[0], _BODY[0]._foamcad_prompt, _SAID[0])


_NOTICE_MS = 8000
_NOTICE_TIMER = [None]
_NOTICE_LEVEL = [""]
# ISSUE-26: the prompt zone elides a long notice, and the 8 s restore used to
# drop it entirely. The last error/warning stays in the prompt's tooltip, in
# full, until the next one replaces it.
_LAST_NOTICE = [""]
#: BUG-4135: the chips a refusal hid to fit its whole sentence in the prompt zone, shown again when it goes
_ROOM = [[]]
#: the chips that give way, least needed first (the prompt keeps the selection count and the Notices button)
_ROOM_CHIPS = ("_foamcad_hover", "_foamcad_measure", "_foamcad_units", "_foamcad_filter")


def _give_back_room():  # pragma: no cover - GUI
    hidden, _ROOM[0] = _ROOM[0], []
    for widget in hidden:
        try:
            widget.show()
        except RuntimeError:  # deleted with the bar
            pass


def _make_room(body, prompt, text):  # pragma: no cover - GUI
    """BUG-4135: hide the status chips beside the prompt zone, least needed first, until ``text`` fits whole (the
    Sketcher refusal lost its constraint number to the elision at 1280 px: 272 px for a 650 px sentence). Only as
    many as it needs; `_give_back_room` shows them again with the next notice or when this one times out."""
    spacing = body.layout().spacing() if body.layout() is not None else 0
    room = prompt.width()
    need = prompt.fontMetrics().horizontalAdvance(text) + 2 * prompt.margin() + 4
    for name in _ROOM_CHIPS:
        if room >= need:
            break
        widget = getattr(body, name, None)
        if widget is not None and widget.isVisible():
            room += widget.width() + spacing
            widget.hide()
            _ROOM[0].append(widget)


def prompt_tooltip(text):
    """The prompt zone's tooltip: its own full text, then the last notice."""
    last = _LAST_NOTICE[0]
    if not last or last == text:
        return text
    return tr("{text}\n\nLast notice (full text; also in the Report view):\n{last}").format(text=text, last=last)


# D-14: a darker and a lighter shade of each, picked by the theme's text colour.
_NOTICE_STYLE = {"error": ("color: #c62828;", "color: #ef9a9a;"),
                 "warning": ("color: #b26a00;", "color: #ffcc80;")}


def _notice_style(level):  # pragma: no cover - GUI
    shades = _NOTICE_STYLE.get(level)
    if shades is None:
        return ""
    return shades[1] if _rule_colour().startswith("rgba(255") else shades[0]


def notify(text, level="message", whole=False):  # pragma: no cover - GUI
    """Show ``text`` in the prompt zone for a few seconds, then restore it.

    Console output is invisible unless the Report view is open, and FoamCAD's
    own status line drops untranslated Python messages. A refused tool or a
    failed recompute must be seen where the user is looking (TI-B-011).
    Every notice is also kept in the Notices history (PLAN-021 2C.4).
    """
    try:
        from .notices import record  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from notices import record  # type: ignore[no-redef]  # noqa: PLC0415
    record(text, level)
    body = _BODY[0]
    if body is None:
        return
    try:
        QtCore, _, _ = _qt()
        prompt = body._foamcad_prompt
        prompt.setStyleSheet(_notice_style(level))
        _NOTICE_LEVEL[0] = level
        try:  # plain words, not "GEOM.NO_SOLID: ..." (ISSUE-26)
            from .result_text import plain_message  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from result_text import plain_message  # type: ignore[no-redef]  # noqa: PLC0415
        if level in _NOTICE_STYLE:  # set first: setText reads it for the tooltip
            _LAST_NOTICE[0] = plain_message(text)
        _give_back_room()
        # BUG-4384/4388: a refusal said as a warning (assembly_ui.warn) gets room too; M7 D-B052-5/D-B057-1: and
        # a plain message ("Copied 1 occurrence(s); select an assembly ..."), cut off at 1280 px before (this also
        # covers M7 D-B028-8, a message given whole=True)
        if text:
            try:
                _make_room(body, prompt, plain_message(text))
            except (AttributeError, TypeError):  # a bar without the Qt layout API: the text still shows
                pass
        prompt.setText(plain_message(text))
        timer = _NOTICE_TIMER[0]
        if timer is None:
            timer = QtCore.QTimer(body)
            timer.setSingleShot(True)

            def restore():
                current = getattr(_BODY[0], "_foamcad_prompt", None)
                _give_back_room()
                if current is not None:
                    current.setStyleSheet("")
                    current.setText(_resting_text())

            timer.timeout.connect(restore)
            _NOTICE_TIMER[0] = timer
        timer.start(_NOTICE_MS)
    except (AttributeError, RuntimeError):  # the bar is being torn down
        _NOTICE_TIMER[0] = None


def end_notice():  # pragma: no cover - GUI
    """Give the prompt zone its normal text back now, as the notice timer does when it runs out (D-B090-2)."""
    timer = _NOTICE_TIMER[0]
    if timer is not None:
        try:
            timer.stop()
        except RuntimeError:  # the bar is being torn down
            return
    current = getattr(_BODY[0], "_foamcad_prompt", None)
    _give_back_room()
    if current is not None:
        current.setStyleSheet("")
        current.setText(_resting_text())


#: BUG-2628: warnings still to be written to the Report view, and how many to write per event-loop turn
_WARNINGS_PENDING = []
_WARNINGS_PER_TURN = 100


def withdraw_notice(text):  # pragma: no cover - GUI
    """M7 D-B038-3: a notice still showing in the prompt zone goes back to the tool's prompt at once (a tool's
    refusal its next working preview answered); another notice shown since stays. The Notices history keeps it."""
    body = _BODY[0]
    timer = _NOTICE_TIMER[0]
    try:
        from .result_text import plain_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from result_text import plain_message  # type: ignore[no-redef]  # noqa: PLC0415
    if body is None or timer is None or not timer.isActive() or _LAST_NOTICE[0] != plain_message(text):
        return
    try:
        timer.stop()
        _give_back_room()
        body._foamcad_prompt.setStyleSheet("")
        body._foamcad_prompt.setText(_resting_text())
    except (AttributeError, RuntimeError):  # the bar is being torn down
        pass


def console_writer(level, panel_open) -> str:
    """The console call for a tool's warning or error (pure). BUG-4713: the plain calls also raise the stock
    notification bubble along the window's bottom edge; in a narrow window it lies over the Options panel's Done
    and a press on it only closes the bubble, so the first Done did nothing. While a panel is open the line is
    written for the Report view only (the developer channel raises no bubble); the status bar prompt, the
    Notices history and the panel's own status line still say it."""
    plain = {"warning": "PrintWarning", "error": "PrintError"}[level]
    return plain.replace("Print", "PrintDeveloper") if panel_open else plain  # i18n-ok: an API name


def _panel_open() -> bool:
    """BUG-4713: whether an Options panel is on screen."""
    import sys  # noqa: PLC0415

    # not imported here: a session that never loaded the panel host has no panel open
    host = sys.modules.get((__package__ + "." if __package__ else "") + "options_host")
    try:
        dock = host._find() if host is not None else None
        return dock is not None and bool(dock.isVisible())
    except Exception:  # noqa: BLE001 - no GUI session, or the window is closing: the plain call
        return False


def _console(level, text):
    write = getattr(FoamApp.Console, console_writer(level, _panel_open()), None)
    if write is None:  # a console without the developer channel
        write = getattr(FoamApp.Console, console_writer(level, False))
    write(text)


def _write_pending_warnings(limit=None):
    """Write up to `limit` (all when None) of the pending warnings to the Report view, oldest first."""
    batch = _WARNINGS_PENDING[:limit] if limit is not None else _WARNINGS_PENDING[:]
    del _WARNINGS_PENDING[:len(batch)]
    if not batch:
        return
    write = getattr(FoamApp.Console, console_writer("warning", _panel_open()), None) or FoamApp.Console.PrintWarning
    for text in batch:
        write(text)


def _write_warnings_later():  # pragma: no cover - GUI
    _write_pending_warnings(_WARNINGS_PER_TURN)
    if _WARNINGS_PENDING:
        _qt()[0].QTimer.singleShot(0, _write_warnings_later)


def user_error(text):
    """A console error the user also sees in the status bar."""
    _write_pending_warnings()  # BUG-2628: the Report view keeps the order the lines were reported in
    _console("error", text)
    notify(text, "error")


def user_warning(text):
    _write_pending_warnings()
    _console("warning", text)
    notify(text, "warning")


def user_warnings(texts):
    """`user_warning` for each of `texts`, in order, with one prompt update.

    BUG-2628: Validate on the 2172-face pavilion reported 2172 warnings, each a console write and a prompt restyle
    (0.39 ms each, 0.84 s of GUI time; the prompt restyle is most of it), and the Report view then took 0.43 s in one
    turn to show them. The Report view gets the same writes, one per warning and in order, `_WARNINGS_PER_TURN` per
    event-loop turn (a later `user_*` call writes the rest first); the Notices history gets every warning and the
    prompt the last one, as before. One joined write is no shortcut: a 2172-line write cost a 2.8 s native turn.
    """
    texts = list(texts)
    if not texts:
        return
    first = not _WARNINGS_PENDING
    _WARNINGS_PENDING.extend(texts)
    _write_pending_warnings(_WARNINGS_PER_TURN)
    if _WARNINGS_PENDING and first:
        _qt()[0].QTimer.singleShot(0, _write_warnings_later)
    try:
        from .notices import record  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from notices import record  # type: ignore[no-redef]  # noqa: PLC0415
    for text in texts[:-1]:
        record(text, "warning")
    notify(texts[-1], "warning")


def user_message(text, whole=False):
    _write_pending_warnings()
    FoamApp.Console.PrintMessage(text)
    notify(text, "message", whole)


def recompute_failures(doc):
    """``(name, "Label: reason")`` for each feature the last recompute left invalid."""
    from foamcad.cad import history  # noqa: PLC0415
    from foamcad.facade.messages import element_text  # noqa: PLC0415

    failures = []
    for obj in getattr(doc, "Objects", ()) or ():
        try:
            state = obj.State
        except (AttributeError, RuntimeError):
            continue
        if "Invalid" not in state and "Error" not in state:
            continue
        try:
            reason = kernel_words(element_text(obj.getStatusString()))
        except (AttributeError, RuntimeError):
            reason = ""
        text = f"{obj.Label}: {reason or tr('recompute failed')}"
        # F-2-2: the feature that failed is often hidden; the body on screen comes first
        body = None if getattr(obj, "Visibility", True) else next(
            (o for o in getattr(obj, "InListRecursive", ()) if o.Visibility and history.waits_for(o) is not None), None)
        failures.append((obj.Name, f"{kernel_words(history.waiting_text(body, obj))} {text}" if body else text))
    return failures


class RecomputeErrorObserver:
    """Shows a feature that fails to recompute in the status bar (TI-C-003).

    A failed recompute only reached the Report view, so a sketch edit that
    broke a downstream Pull looked like the edit had no effect. Each failure
    is shown once; it is shown again only if it clears and recurs.
    """

    def __init__(self):
        self.shown = {}

    def slotRecomputedDocument(self, doc):  # pragma: no cover - GUI
        failures = recompute_failures(doc)
        key = getattr(doc, "Name", "")
        seen = self.shown.get(key, set())
        fresh = [text for name, text in failures if (name, text) not in seen]
        self.shown[key] = {(name, text) for name, text in failures}
        if fresh:
            more = tr(" (+{value} more; see Report view)").format(value=len(fresh) - 1) if len(fresh) > 1 else ""
            notify(tr("Recompute failed — {fresh}{more}").format(fresh=fresh[0], more=more), "error")

    def slotDeletedDocument(self, doc):  # pragma: no cover - GUI
        self.shown.pop(getattr(doc, "Name", ""), None)


_RECOMPUTE_OBSERVER = [None]


def _observe_recomputes():  # pragma: no cover - GUI
    if _RECOMPUTE_OBSERVER[0] is not None:
        return
    observer = RecomputeErrorObserver()
    try:
        FoamApp.addDocumentObserver(observer)
    except (AttributeError, RuntimeError):
        return
    _RECOMPUTE_OBSERVER[0] = observer


#: Measure's stock QuickMeasure label and the preference its show / hide writes (Gui/StatusBarLabel.cpp).
STOCK_QUICK_MEASURE = "rightSideLabel"
STOCK_QUICK_MEASURE_PARAM = ("User parameter:BaseApp/Preferences/MainWindow", "QuickMeasureEnabled")


def retire_stock_quick_measure(label, group) -> bool:
    """BUG-2599: hide Measure's stock QuickMeasure label; FoamCAD's measurement zone shows the same reading.

    QuickMeasure measures only while that label is visible (QuickMeasure::shouldMeasure), so hidden it never runs
    its native area computation on the GUI thread: on the pavilion that was a 330-830 ms turn after each pick.
    The label's own setVisible stores QuickMeasureEnabled; the user's value (or its absence) is put back, so this is
    a session state, not a preference change. The user can still show it from the status bar's context menu.
    """
    if label is None or label.isHidden():  # isHidden: the window may not be shown yet at install
        return False
    name = STOCK_QUICK_MEASURE_PARAM[1]
    stored = name in group.GetBools()
    value = group.GetBool(name, True)
    label.hide()
    if stored:
        group.SetBool(name, value)
    else:
        group.RemBool(name)
    return True


#: BUG-3587 (R717): a C++ tool sets this main-window property to the text of a value it took back (the Sketcher
#: Line tool's "The length of a line can't be 0."); its stock notification never reached FoamCAD's notice area.
REFUSAL_PROPERTY = "foamcadRefusal"
#: BUG-5047: the same way for a line that is no sketch refusal: the C++ core's FileDialog::say ("Not saved: ...")
SAY_PROPERTY = "foamcadSay"


#: How many REFUSAL_PROPERTY refusals were shown so far; draw_session.solver_feedback_step reads it so a refused
#: dimension is not then reported as "removed" (BUG-4267/4192, R12-B).
_REFUSALS = [0]


def refusal_count():
    """The number of tool refusals shown since start-up."""
    return _REFUSALS[0]


def refusal_notice(value):
    """The notice for a REFUSAL_PROPERTY *value* ("" for a cleared or empty one) (pure)."""
    text = " ".join(str(value or "").split())
    return tr("[FoamCAD] Sketch tool: {why}\n").format(why=text) if text else ""


def _watch_refusals(window):  # pragma: no cover - GUI
    """Show each REFUSAL_PROPERTY the window is given as a refusal (status bar, Notices, the Options value
    boxes), then clear it so the same refusal shows again next time."""
    if getattr(window, "_foamcad_refusal_watch", None) is not None:
        return
    QtCore, _, _ = _qt()
    from .options_host import _event_filter  # noqa: PLC0415

    def changed(watched, event):
        if event.type() != QtCore.QEvent.DynamicPropertyChange:
            return False
        name = bytes(event.propertyName()).decode("latin-1")
        if name == SAY_PROPERTY and watched.property(SAY_PROPERTY):
            text = watched.property(SAY_PROPERTY)
            QtCore.QTimer.singleShot(0, lambda: watched.setProperty(SAY_PROPERTY, None))
            say(text)
        if name != REFUSAL_PROPERTY:
            return False
        value = watched.property(REFUSAL_PROPERTY)
        notice = refusal_notice(value)
        if notice:
            _REFUSALS[0] += 1
            QtCore.QTimer.singleShot(0, lambda: watched.setProperty(REFUSAL_PROPERTY, None))
            user_error(notice)
            from .sketch_values import show_refusal  # noqa: PLC0415

            show_refusal(" ".join(str(value).split()))
        return False

    window._foamcad_refusal_watch = _event_filter(changed, window)
    window.installEventFilter(window._foamcad_refusal_watch)


def install_statusbar():  # pragma: no cover - requires GUI
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    _observe_recomputes()
    _watch_refusals(window)
    bar = window.statusBar()
    retire_stock_quick_measure(bar.findChild(QtWidgets.QLabel, STOCK_QUICK_MEASURE),
                               FoamApp.ParamGet(STOCK_QUICK_MEASURE_PARAM[0]))
    existing = bar.findChild(QtWidgets.QWidget, BAR_NAME)
    if existing is not None:
        _BODY[0] = existing
        return existing

    body = QtWidgets.QWidget(bar)
    body.setObjectName(BAR_NAME)
    layout = QtWidgets.QHBoxLayout(body)
    layout.setContentsMargins(2, 0, 2, 0)
    layout.setSpacing(6)  # .statusbar{gap:8px}, trimmed for a busier bar

    class PromptLabel(QtWidgets.QLabel):
        def setText(self, value):
            self._full_text = value
            self.setToolTip(prompt_tooltip(value))
            super().setText(self.fontMetrics().elidedText(value, QtCore.Qt.ElideRight, max(0, self.width())))

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self.setText(getattr(self, '_full_text', tr(_TOOL_CONTEXT[1])))

    prompt = PromptLabel(body)
    prompt.setMinimumWidth(0)
    prompt.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
    prompt.setText(tr(_TOOL_CONTEXT[1]))
    prompt.setObjectName("FoamCADPromptZone")
    hover = QtWidgets.QLabel("", body)  # BUG-2890: what is under the pointer ("Face 3 of Box")
    hover.setObjectName("FoamCADHoverReadout")
    hover.setToolTip(tr("Under the pointer"))
    measure = QtWidgets.QLabel("Δ —", body)
    measure.setObjectName("FoamCADQuickMeasure")
    selection = QtWidgets.QPushButton(_selection_text(), body)
    selection.setObjectName("FoamCADSelectionChip")
    parent = QtWidgets.QToolButton(body); parent.setText("↑"); parent.setToolTip(tr("Select parent"))
    child = QtWidgets.QToolButton(body); child.setText("↓"); child.setToolTip(tr("Select first child"))
    revert = QtWidgets.QToolButton(body); revert.setText("↶"); revert.setToolTip(tr("Revert selection"))
    filter_chip = QtWidgets.QPushButton(selection_filter(), body)
    filter_chip.setObjectName("FoamCADSelectionFilter")
    from .selection_tools import toggle_filter

    filter_menu = QtWidgets.QMenu(filter_chip)
    filter_chip._foamcad_actions = []
    for mode in ("Smart", "Body", "Component", "Face", "Edge", "Vertex"):
        action = filter_menu.addAction(tr(mode))
        action.setCheckable(True)
        action.setChecked(mode in selection_filter().split("+"))
        action.setToolTip(tr("Tick several kinds to allow each of them; Smart clears the rest"))
        filter_chip._foamcad_actions.append(action)
        # Ticking toggles that kind in the set (D8); the filter label follows.
        action.triggered.connect(
            lambda _checked=False, value=mode: set_selection_filter(
                toggle_filter(selection_filter(), value), body)
        )
    filter_chip.setMenu(filter_menu)

    selection.clicked.connect(lambda: _show_selection_menu(selection))
    parent.clicked.connect(lambda: _select_relative(False))
    child.clicked.connect(lambda: _select_relative(True))
    revert.clicked.connect(_revert_selection)

    select_buttons = {}
    # BUG-4584: they live in the More menu, which shows the tip: say how each is used
    for label, name, tip in (
            ("Box", "box", "Box select: drag a rectangle in the 3D view to select what is inside it"),
            ("Lasso", "lasso", "Lasso select: drag a closed outline in the 3D view to select what is inside it"),
            ("Paint", "paint", "Paint select: drag over the model in the 3D view to select each face you cross")):
        button = QtWidgets.QToolButton(body)
        button.setText(tr(label))
        button.setToolTip(tr(tip))
        button.setCheckable(name != "box")
        button.setObjectName("FoamCADSelect" + label)
        select_buttons[name] = button

    view_iso = QtWidgets.QToolButton(body); view_iso.setText(tr("Iso")); view_iso.setToolTip(tr("Isometric view"))
    view_fit = QtWidgets.QToolButton(body); view_fit.setText(tr("Fit")); view_fit.setToolTip(tr("Fit all"))
    view_selected = QtWidgets.QToolButton(body); view_selected.setText(tr("Fit Sel"))
    view_selected.setToolTip(tr("Fit selection"))
    view_iso.clicked.connect(lambda: FoamGui.runCommand("Std_ViewIsometric"))
    view_fit.clicked.connect(lambda: FoamGui.runCommand("Std_ViewFitAll"))
    view_selected.clicked.connect(lambda: FoamGui.runCommand("Std_ViewFitSelection"))

    units = QtWidgets.QPushButton(_units_text(), body)
    units.setObjectName("FoamCADUnitsChip")
    units.clicked.connect(open_units_preferences)
    publication = QtWidgets.QPushButton(tr("NOT CHECKED"), body)
    publication.setObjectName("FoamCADPublicationState")
    publication.setToolTip(tr("Publication state from QUERY.PUBLICATION_STATUS. NOT CHECKED is not a pass."))
    publication.clicked.connect(lambda: __import__("Gui.panel_publish", fromlist=["show_publish_panel"]).show_publish_panel())

    # The nouns the labels used to spell out live here instead, so the bar reads
    # as chips rather than sentences and still says what each one is.
    measure.setToolTip(tr(MEASURE_TIP))
    measure.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)  # A4-05: the reading can be copied
    selection.setToolTip(tr("Selection list — click to inspect or clear"))
    filter_chip.setToolTip(tr("Selection filter"))
    units.setToolTip(tr("Unit schema — click to change in Preferences"))

    # `.schip` in the drawing carries a border; this was a bare QLabel, so the
    # measurement ran straight on from the prompt sentence as one run of text
    # ("...follow its Options prompt Δ —") with nothing to show where the
    # sentence stopped and the reading began.
    measure.setStyleSheet(
        "QLabel#FoamCADQuickMeasure { border: 1px solid " + _rule_colour()
        + "; border-radius: 3px; padding: 1px 8px; }"
    )

    more = QtWidgets.QToolButton(body)
    more.setText(tr('More'))
    more.setToolTip(tr('Selection, navigation and publication tools'))
    more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
    try:
        from .ribbon import arrow_room  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from ribbon import arrow_room  # type: ignore[no-redef]  # noqa: PLC0415
    arrow_room(more)
    overflow = QtWidgets.QMenu(more)
    for control in (parent, child, revert, select_buttons['box'],
                    select_buttons['lasso'], select_buttons['paint'],
                    view_iso, view_fit, view_selected, publication):
        action = overflow.addAction(control.toolTip() or control.text())
        action.triggered.connect(lambda _checked=False, button=control: button.click())
        control.hide()
        control._foamcad_overflow_action = action
    from .input_context import (show_pointer_help, viewport_context_actions_enabled,
                                set_viewport_context_actions)
    overflow.addSeparator()
    overflow.addAction(tr("Pointer help…"), lambda: show_pointer_help(body))
    context_action = overflow.addAction(tr("Viewport RMB actions"))
    context_action.setCheckable(True)
    context_action.setChecked(viewport_context_actions_enabled())
    context_action.triggered.connect(set_viewport_context_actions)
    def update_overflow():
        context_action.setChecked(viewport_context_actions_enabled())
        _refresh(body, publication_requested=True)
        for control in (parent, child, revert, select_buttons['box'],
                        select_buttons['lasso'], select_buttons['paint'],
                        view_iso, view_fit, view_selected, publication):
            action = control._foamcad_overflow_action
            action.setEnabled(control.isEnabled())
            action.setCheckable(control.isCheckable())
            action.setChecked(control.isChecked())
            if control is publication:
                action.setText(tr("Publication: {text}").format(text=control.text().lower()))
                action.setToolTip(control.toolTip())
    overflow.aboutToShow.connect(update_overflow)
    more.setMenu(overflow)
    notices = QtWidgets.QToolButton(body)  # PLAN-021 2C.4: every refusal and completion, kept
    notices.setObjectName("FoamCADNoticesButton")
    notices.setToolTip(tr("Refusals, warnings and completions of this session"))
    from .notices import attach_button
    attach_button(notices)

    for widget in (
        prompt, hover, measure, selection, filter_chip, units, notices, more,
    ):
        # `.statusbar .prompt{flex:1}` -- the prompt takes the slack so the
        # chips sit together at the right instead of drifting with its length.
        layout.addWidget(widget, 1 if widget is prompt else 0)
    from .frame_sampler import install_status_toggle  # UX-0.8: frame-time chip, off until ticked
    install_status_toggle(body, layout, more, overflow)

    body._foamcad_prompt = prompt
    body._foamcad_hover = hover
    body._foamcad_measure = measure
    body._foamcad_selection = selection
    body._foamcad_parent = parent
    body._foamcad_child = child
    body._foamcad_revert = revert
    body._foamcad_filter = filter_chip
    body._foamcad_units = units
    body._foamcad_publication = publication
    body._foamcad_notices = notices
    body._foamcad_select_buttons = select_buttons
    # BUG-163: at stretch 1, FoamCAD's action label (also stretch 1, mostly
    # empty) took half the slack and the prompt zone fell to 0 px at 1280 px
    # with a tool open. The prompt still elides; it just gets most of the slack.
    bar.addPermanentWidget(body, 3)
    _BODY[0] = body

    gesture = _selection_gestures(body)
    body._foamcad_gesture = gesture
    select_buttons["box"].clicked.connect(_box_select)
    select_buttons["lasso"].clicked.connect(lambda: gesture.activate("lasso"))
    select_buttons["paint"].clicked.connect(lambda: gesture.activate("paint"))

    # BUG-1673: a click is several selection events (clear, add, promotion); the chips are read once per burst.
    from .coalesce import BurstCache, Coalescer

    # BUG-3163: the picked object is resolved once per burst of native adds (Document.getObject per add was a
    # quarter of the GUI time of a 2172-face box selection)
    picked_objects = BurstCache(lambda fn: QtCore.QTimer.singleShot(0, fn))

    def picked_object(document, obj):
        try:
            return FoamApp.getDocument(document).getObject(obj)
        except Exception:  # noqa: BLE001 - deleted or closing document
            return None

    chips = Coalescer(lambda: _refresh_selection(body), lambda fn: QtCore.QTimer.singleShot(0, fn))
    _RECORD[0] = Coalescer(_record_selection, lambda fn: QtCore.QTimer.singleShot(0, fn))  # BUG-2611
    body._foamcad_chips = chips

    class Observer:
        def _changed(self):
            _SELECTION_EVENTS[0] += 1
            _note_selection_change()
            chips.request()

        def addSelection(self, document, obj, subelement, *_args):
            if _FILTER_REMOVING[0]:
                return
            selected_object = picked_objects.get((document, obj), lambda: picked_object(document, obj))
            if not _filter_accepts(subelement, selected_object):
                promotion = _promotion_for(selected_object, subelement)
                if promotion is not None:
                    # PLAN-016 §3.3 (BUG-1233): Body/Component filters promote the
                    # pick to its object or owning component instead of dropping it.
                    from .filter_promotion import promotion_prompt

                    _FILTER_REMOVING[0] = True
                    try:
                        FoamGui.Selection.removeSelection(document, obj, subelement)
                        FoamGui.Selection.addSelection(document, promotion.name)
                    finally:
                        _FILTER_REMOVING[0] = False
                    body._foamcad_prompt.setText(promotion_prompt(promotion))
                    self._changed()
                    return
                _FILTER_REMOVING[0] = True
                try:
                    if subelement:
                        FoamGui.Selection.removeSelection(document, obj, subelement)
                    else:
                        FoamGui.Selection.removeSelection(document, obj)
                finally:
                    _FILTER_REMOVING[0] = False
                body._foamcad_prompt.setText(
                    tr("Selection filter {selection_filter} rejected {obj}{subelement}").format(
                        selection_filter=selection_filter(), obj=obj, subelement='.' + subelement if subelement else '')
                )
                self._changed()
                return
            self._changed()
        def removeSelection(self, *_args): self._changed()
        def clearSelection(self, *_args): self._changed()
        def setSelection(self, *_args): self._changed()

        def setPreselection(self, document, obj, subelement, *_args):  # BUG-2890: the hover readout
            from .selection_tools import hover_text
            try:
                label = FoamApp.getDocument(document).getObject(obj).Label
            except Exception:  # noqa: BLE001 - deleted or closing document
                label = obj
            _set_hover(hover_text(label, subelement))

        def removePreselection(self, *_args):
            _set_hover("")

    if _OBSERVER[0] is None:
        _OBSERVER[0] = Observer()
        FoamGui.Selection.addObserver(_OBSERVER[0])
    _install_frame_warmer()
    _record_selection()

    timer = QtCore.QTimer(body)
    timer.setObjectName("FoamCADStatusRefresh")
    timer.setInterval(1500)
    last = [None]

    def tick():
        # The observer already refreshed the chips for every selection change;
        # re-reading a 1,900-object selection here cost ~30 ms after a lasso.
        stamp = activity_stamp()
        if stamp is not None:
            stamp = stamp[:3] + stamp[4:]
        if stamp is None or stamp != last[0]:
            last[0] = stamp
            _refresh(body)
    timer.timeout.connect(tick)
    timer.start()
    from .idle_gate import manage  # BUG-2525: asleep while idle and out of edit; any activity starts it again
    manage(timer, quiet=lambda: last[0] is not None)
    body._foamcad_timer = timer
    _refresh(body)
    return body


__all__ = [
    "BAR_NAME", "install_statusbar", "publication_state", "set_tool_context",
    "selection_filter", "set_selection_filter",
]
