# SPDX-License-Identifier: LGPL-2.1-or-later
"""Read-only region presentation controls for the FoamCAD viewport.

These controls deliberately live on the read side of the Facade.  They ask the
active document session for ``named_regions()`` and ``unassigned_faces()`` and
change only ``ViewObject`` properties.  No document transaction, recompute,
command execution, or semantic-table write is performed here.

All four overlays share one baseline snapshot.  Rebuilding an overlay first
restores that baseline and then reapplies every active overlay in a fixed order;
therefore disabling one overlay cannot bake another overlay's colours,
transparency, or visibility into the document's normal presentation.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import math
import re
from typing import Any, Iterable

import FoamApp
import FoamGui

from foamcad.cad import appearance_style

try:
    from . import face_hide as _fh
    from . import temp_display
except ImportError:  # pragma: no cover - flat import path
    import face_hide as _fh  # type: ignore[no-redef]
    import temp_display  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


COLOR_BY_REGION = "color-by-region"
SHOW_UNASSIGNED = "show-unassigned"
ISOLATE_DOMAIN = "isolate-domain"
INTERFACE_XRAY = "interface-xray"

_ACTIONS = (
    COLOR_BY_REGION,
    SHOW_UNASSIGNED,
    ISOLATE_DOMAIN,
    INTERFACE_XRAY,
)
_APPLY_ORDER = _ACTIONS
_UNASSIGNED_COLOR = (1.0, 0.25, 0.0)
_XRAY_TRANSPARENCY = 80
_FACE_TOKEN = re.compile(r"^Face([1-9][0-9]*)$")


@dataclass(frozen=True)
class EntityReference:
    """A parsed read-model reference, never a persistent semantic identity."""

    object_name: str
    subelement: str = ""
    document_name: str = ""

    @property
    def face_index(self) -> int | None:
        match = _FACE_TOKEN.match(self.subelement)
        return int(match.group(1)) if match else None

    def __str__(self) -> str:
        prefix = f"{self.document_name}#" if self.document_name else ""
        suffix = f".{self.subelement}" if self.subelement else ""
        return f"{prefix}{self.object_name}{suffix}"


@dataclass(frozen=True)
class DisplayResult:
    """Outcome returned to ribbon dispatchers and live evidence tests."""

    action: str
    active: bool
    applied: bool
    object_count: int = 0
    face_count: int = 0
    message: str = ""
    missing_references: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.applied


@dataclass
class _ViewSnapshot:
    visibility: Any
    transparency: Any
    shape_color: Any
    diffuse_color: Any
    appearance: Any = ()


def _clone(value):
    try:
        return deepcopy(value)
    except Exception:  # noqa: BLE001 - several FoamCAD proxy values are not copyable
        try:
            return tuple(value)
        except Exception:  # noqa: BLE001
            return value


def parse_reference(value: Any) -> EntityReference | None:
    """Parse Facade member shapes without guessing from a display label.

    Accepted forms are ``doc#Object.Face1``, ``Object.Face1``, whole-object
    references, ``TopologicalEntityRef``-like objects, and dictionaries with
    the corresponding field names.  Malformed/empty values return ``None``.
    """
    if isinstance(value, EntityReference):
        return value
    if isinstance(value, dict):
        obj = str(value.get("object_name", value.get("object", ""))).strip()
        sub = str(value.get("subelement", value.get("subelement_name", ""))).strip()
        doc = str(value.get("document_name", value.get("document", ""))).strip()
        return EntityReference(obj, sub, doc) if obj else None
    if not isinstance(value, str) and hasattr(value, "object_name"):
        obj = str(getattr(value, "object_name", "")).strip()
        sub = str(getattr(value, "subelement", "")).strip()
        doc = str(getattr(value, "document_name", "")).strip()
        return EntityReference(obj, sub, doc) if obj else None

    text = str(value or "").strip()
    if not text:
        return None
    document, separator, tail = text.partition("#")
    if not separator:
        tail = document
        document = ""
    if "." in tail:
        obj, candidate = tail.rsplit(".", 1)
        if re.match(r"^(?:Face|Edge|Vertex|Solid|Shell|Wire)[1-9][0-9]*$", candidate):
            return EntityReference(obj.strip(), candidate, document.strip()) if obj.strip() else None
    return EntityReference(tail, "", document.strip()) if tail else None


def normalise_color(value: Any) -> tuple[float, float, float] | None:
    """Return a FoamCAD RGB triple or ``None`` for absent/invalid evidence."""
    if value is None:
        return None
    if hasattr(value, "getRgbF"):
        value = value.getRgbF()
    try:
        channels = [float(channel) for channel in list(value)[:3]]
    except (TypeError, ValueError):
        return None
    if len(channels) != 3 or not all(math.isfinite(channel) for channel in channels):
        return None
    if all(0.0 <= channel <= 1.0 for channel in channels):
        return tuple(channels)
    if all(0.0 <= channel <= 255.0 for channel in channels):
        return tuple(channel / 255.0 for channel in channels)
    return None


def with_display_colors(rows: Iterable[dict]) -> tuple[dict, ...]:
    """Give every row without a usable stored colour one from the palette.

    A region gets its colour when it is created (ISSUE-26); this covers only a
    row that still has none. Presentation only: nothing is written back.
    Deterministic: the read model's row order is stable (kind, then name), so
    the same document shows the same colours every time.
    """
    from foamcad.semantic.region import palette_color  # noqa: PLC0415

    out = []
    for index, row in enumerate(rows):
        if normalise_color(row.get("color")) is None:
            row = {**row, "color": palette_color(index)}
        out.append(row)
    return tuple(out)


def row_references(row: dict) -> tuple[EntityReference, ...]:
    """Extract current-revision members from a ``named_regions`` row."""
    values = row.get("members", ()) or ()
    if isinstance(values, (str, dict)):
        values = (values,)
    references = (parse_reference(value) for value in values)
    return tuple(reference for reference in references if reference is not None)


def _normalise_action(action: str) -> str:
    key = str(action).strip().lower().replace("_", "-")
    if key.startswith("ui:"):
        key = key.partition(":")[2]
    if key not in _ACTIONS:
        raise ValueError(
            tr("unknown region-display action {action!r}; expected one of {items}").format(
                action=action, items=', '.join(_ACTIONS))
        )
    return key


def _has_shape(obj) -> bool:
    shape = getattr(obj, "Shape", None)
    if shape is None:
        return False
    try:
        return not shape.isNull()
    except Exception:  # noqa: BLE001
        return bool(getattr(shape, "Faces", ()))


def _geometry_objects(document) -> tuple[Any, ...]:
    return tuple(
        obj for obj in getattr(document, "Objects", ())
        if getattr(obj, "ViewObject", None) is not None and _has_shape(obj)
    )


def _title(action: str) -> str:
    """D-B071-1: an overlay id in words for the status bar (show-unassigned -> Show Unassigned)."""
    return action.replace("-", " ").title()


def _gui_document(document):
    try:
        return FoamGui.getDocument(document.Name) if document is not None else None
    except Exception:  # noqa: BLE001 - closed meanwhile
        return None


def _safe_set(view, name: str, value) -> bool:
    try:
        setattr(view, name, _clone(value))
        return True
    except Exception:  # noqa: BLE001 - a custom ViewProvider may make a field read-only
        return False


def _set_face_colors(view, colors, transparencies=None) -> bool:
    try:
        appearance_style.apply_face_colours(view, colors, transparencies)
        return True
    except Exception:  # noqa: BLE001 - a custom ViewProvider may make a field read-only
        return False


def _snapshot(obj) -> _ViewSnapshot:
    view = obj.ViewObject
    return _ViewSnapshot(
        visibility=_clone(getattr(view, "Visibility", True)),
        transparency=_clone(getattr(view, "Transparency", 0)),
        shape_color=_clone(getattr(view, "ShapeColor", (0.8, 0.8, 0.8))),
        diffuse_color=_clone(getattr(view, "DiffuseColor", ())),
        appearance=_clone(getattr(view, "ShapeAppearance", ())),
    )


def _looks(snapshot: _ViewSnapshot) -> dict:
    """{view property: value} of *snapshot*, for temp_display."""
    look = {"Visibility": snapshot.visibility, "Transparency": snapshot.transparency}
    if snapshot.appearance:
        return {**look, "ShapeAppearance": snapshot.appearance}
    return {**look, "ShapeColor": snapshot.shape_color, "DiffuseColor": snapshot.diffuse_color}


def _with_own(snapshot: _ViewSnapshot, own: dict) -> _ViewSnapshot:
    """*snapshot* with what the user changed while an overlay was on (F-20-4)."""
    fields = {"Visibility": "visibility", "Transparency": "transparency", "ShapeAppearance": "appearance",
              "ShapeColor": "shape_color", "DiffuseColor": "diffuse_color"}
    return replace(snapshot, **{fields[name]: value for name, value in own.items()})


def _restore(obj, snapshot: _ViewSnapshot) -> None:
    view = getattr(obj, "ViewObject", None)
    if view is None:
        return
    _safe_set(view, "Visibility", snapshot.visibility)
    _safe_set(view, "Transparency", snapshot.transparency)
    if snapshot.appearance:  # the whole look of every face, the shape colour with it
        _safe_set(view, "ShapeAppearance", snapshot.appearance)
        return
    _safe_set(view, "ShapeColor", snapshot.shape_color)
    if hasattr(view, "DiffuseColor"):
        _safe_set(view, "DiffuseColor", snapshot.diffuse_color)


def _current_face_colors(obj, snapshot: _ViewSnapshot) -> list[tuple[float, float, float]]:
    """Read the current layer, falling back to the saved baseline.

    A later overlay must preserve colours laid down by an earlier active
    overlay.  At the beginning of every rebuild the current layer *is* the
    baseline because ``_restore_all`` has just run.
    """
    count = len(getattr(getattr(obj, "Shape", None), "Faces", ()))
    view = obj.ViewObject
    shape_color = (
        normalise_color(getattr(view, "ShapeColor", None))
        or normalise_color(snapshot.shape_color)
        or (0.8, 0.8, 0.8)
    )
    diffuse = appearance_style.face_colours(view) or snapshot.diffuse_color or ()
    try:
        colors = [normalise_color(item) for item in diffuse]
    except TypeError:
        colors = []
    if len(colors) == count and all(color is not None for color in colors):
        return [color for color in colors if color is not None]
    return [shape_color] * count


def _find_object(document, reference: EntityReference):
    # The document prefix is not checked: region rows belong to the document
    # being displayed, and a file opened as a copy carries the name it was
    # saved under (TD-L3-001).
    try:
        return document.getObject(reference.object_name)
    except Exception:  # noqa: BLE001
        return None


def _interface_rows(rows: Iterable[dict]) -> tuple[dict, ...]:
    rows = tuple(rows)
    side_ids = {
        str(row.get(field))
        for row in rows if str(row.get("kind", "")).lower() == "interface"
        for field in ("side_a", "side_b") if row.get(field)
    }
    return tuple(
        row for row in rows
        if str(row.get("kind", "")).lower() == "interface"
        or str(row.get("role", "")).lower() == "interface_side"
        or str(row.get("intent", "")).lower() == "publish_as_interface"
        or str(row.get("sem_id", "")) in side_ids
    )


def _domain_rows(rows: Iterable[dict]) -> tuple[dict, ...]:
    return tuple(
        row for row in rows
        if str(row.get("kind", "")).lower() in ("volume_region", "volreg")
        and bool(row.get("published"))
    )


def _document_name(document):
    """The document's name, or None once it was closed (BUG-3407: a closed document's Name raises ReferenceError,
    which getattr's default does not catch)."""
    try:
        return getattr(document, "Name", None)
    except ReferenceError:
        return None


class RegionDisplayController:
    """Own reversible presentation state for one active document at a time."""

    def __init__(self):
        self._document = None
        self._snapshots: dict[str, _ViewSnapshot] = {}
        self._active: set[str] = set()
        self._last_result = DisplayResult("", False, False, message=tr("Not used"))

    @property
    def active_modes(self) -> tuple[str, ...]:
        return tuple(action for action in _APPLY_ORDER if action in self._active)

    @property
    def last_result(self) -> DisplayResult:
        return self._last_result

    def is_active(self, action: str) -> bool:
        return _normalise_action(action) in self._active

    def state(self) -> dict:
        """Return a serialisable state view for evidence scripts."""
        return {
            "document": _document_name(self._document) or "",
            "active": list(self.active_modes),
            "snapshot_count": len(self._snapshots),
            "last_action": self._last_result.action,
            "last_message": self._last_result.message,
        }

    def _switch_document(self, document) -> None:
        if self._document is document:
            return
        if self._document is not None and _document_name(self._document) is None:
            self._document = None  # closed meanwhile (BUG-3407): nothing of it is left to restore
        self._restore_all()
        self._active.clear()
        self._snapshots.clear()
        self._watch(False)
        self._document = document

    def _watch(self, on: bool) -> None:
        """Follow mesh swaps of the displayed document while an overlay is on (PLAN-019 P4)."""
        _fh.unwatch_mesh("region_display")
        name = _document_name(self._document)
        if on and name:
            _fh.watch_mesh_objects("region_display", name, self._mesh_rebuilt)

    def _mesh_rebuilt(self, obj) -> bool:
        """The view provider swapped in a new mesh for *obj* (PLAN-019 P4).

        The overlays are view properties (colours, visibility, transparency), which the swap re-applies by itself and
        which may be written while the mesh is stale. What can go wrong is a swap to a different number of faces:
        the per-face colours then no longer match the faces, and the overlays are rebuilt from the read models.
        """
        view = getattr(obj, "ViewObject", None)
        if not self._active or obj.Name not in self._snapshots or view is None or _fh.mesh_stale(view):
            return False
        faces = len(getattr(getattr(obj, "Shape", None), "Faces", ()))
        colours = appearance_style.face_colours(view)
        if not colours or len(colours) in (1, faces):
            return False
        self.refresh()
        return True

    def _capture_missing(self) -> None:
        if self._document is None:
            return
        for obj in _geometry_objects(self._document):
            if obj.Name not in self._snapshots:
                self._snapshots[obj.Name] = _snapshot(obj)

    def _restore_all(self) -> int:
        restored = 0
        document = self._document
        if document is None or _document_name(document) is None:
            return restored
        for name, snapshot in tuple(self._snapshots.items()):
            try:
                obj = document.getObject(name)
            except Exception:  # noqa: BLE001
                obj = None
            if obj is not None:
                own = temp_display.take("region_display", obj.ViewObject)
                snapshot = self._snapshots[name] = _with_own(snapshot, own)
                _restore(obj, snapshot)
                restored += 1
        self._redraw()
        return restored

    @staticmethod
    def _redraw() -> None:
        try:
            gui_document = FoamGui.activeDocument()
            if gui_document is not None:
                gui_document.activeView().redraw()
        except Exception:  # noqa: BLE001 - safe in a closing/headless GUI document
            pass

    @staticmethod
    def _read(document) -> tuple[tuple[dict, ...], tuple[str, ...]]:
        from .commands import session  # noqa: PLC0415

        facade = session(document)
        return with_display_colors(facade.named_regions()), tuple(facade.unassigned_faces())

    def _availability(
        self, action: str, rows: tuple[dict, ...], unassigned: tuple[str, ...]
    ) -> tuple[bool, str]:
        if action == SHOW_UNASSIGNED:
            return (bool(unassigned), tr("No unassigned external faces were reported"))
        if action == COLOR_BY_REGION:
            eligible = [row for row in rows if normalise_color(row.get("color")) and row_references(row)]
            return (bool(eligible), tr("No current region members with stored colours were reported"))
        if action == ISOLATE_DOMAIN:
            eligible = [row for row in _domain_rows(rows) if row_references(row)]
            return (bool(eligible), tr("No published volume-region membership was reported"))
        eligible = [row for row in _interface_rows(rows) if row_references(row)]
        return (bool(eligible), tr("No current interface membership was reported"))

    def _apply_face_colors(
        self,
        assignments: Iterable[tuple[EntityReference, tuple[float, float, float]]],
        see_through_others: bool = False,
    ) -> tuple[set[str], int, list[str]]:
        document = self._document
        per_object: dict[str, dict[int, tuple[float, float, float]]] = {}
        whole_object: dict[str, tuple[float, float, float]] = {}
        missing = []
        for reference, color in assignments:
            obj = _find_object(document, reference)
            if obj is None or obj.Name not in self._snapshots or not _has_shape(obj):
                missing.append(str(reference))
                continue
            index = reference.face_index
            face_count = len(getattr(obj.Shape, "Faces", ()))
            if not reference.subelement:
                whole_object[obj.Name] = color
            elif index is not None and 1 <= index <= face_count:
                per_object.setdefault(obj.Name, {})[index - 1] = color
            else:
                missing.append(str(reference))

        changed: set[str] = set()
        faces = 0
        for name in set(per_object) | set(whole_object):
            obj = document.getObject(name)
            if obj is None:
                continue
            base = self._snapshots[name]
            colors = _current_face_colors(obj, base)
            if name in whole_object:
                colors = [whole_object[name]] * len(colors)
                _safe_set(obj.ViewObject, "ShapeColor", whole_object[name])
                faces += len(colors)
            for index, color in per_object.get(name, {}).items():
                colors[index] = color
                faces += 1
            transparencies = None
            if see_through_others and name in per_object and name not in whole_object:
                # M7 D-B071-3: an interface face lies on the face of the body it touches, which hid it; the other
                # faces of its body go see-through so the coloured interface face shows.
                transparencies = [0 if index in per_object[name] else _XRAY_TRANSPARENCY
                                  for index in range(len(colors))]
            if colors and _set_face_colors(obj.ViewObject, colors, transparencies):
                changed.add(name)
        return changed, faces, missing

    def _apply_color_by_region(self, rows) -> tuple[set[str], int, list[str]]:
        assignments = []
        for row in rows:
            color = normalise_color(row.get("color"))
            if color is not None:
                assignments.extend((reference, color) for reference in row_references(row))
        return self._apply_face_colors(assignments)

    def _apply_unassigned(self, references) -> tuple[set[str], int, list[str]]:
        assignments = []
        missing = []
        for value in references:
            reference = parse_reference(value)
            if reference is None:
                missing.append(str(value))
            else:
                assignments.append((reference, _UNASSIGNED_COLOR))
        changed, faces, unresolved = self._apply_face_colors(assignments)
        return changed, faces, missing + unresolved

    def _apply_isolate(self, rows) -> tuple[set[str], int, list[str]]:
        references = [reference for row in _domain_rows(rows) for reference in row_references(row)]
        keep = set()
        missing = []
        for reference in references:
            obj = _find_object(self._document, reference)
            if obj is None:
                missing.append(str(reference))
            else:
                keep.add(obj.Name)
        changed = set()
        if not keep:
            return changed, 0, missing
        for obj in _geometry_objects(self._document):
            visible = obj.Name in keep
            if bool(getattr(obj.ViewObject, "Visibility", True)) != visible:
                _safe_set(obj.ViewObject, "Visibility", visible)
                changed.add(obj.Name)
        return changed, 0, missing

    def _apply_xray(self, rows) -> tuple[set[str], int, list[str]]:
        interface = _interface_rows(rows)
        references = [reference for row in interface for reference in row_references(row)]
        foreground = set()
        missing = []
        for reference in references:
            obj = _find_object(self._document, reference)
            if obj is None:
                missing.append(str(reference))
            else:
                foreground.add(obj.Name)
        changed = set()
        if not foreground:
            return changed, 0, missing
        for obj in _geometry_objects(self._document):
            transparency = 0 if obj.Name in foreground else max(
                int(getattr(obj.ViewObject, "Transparency", 0)), _XRAY_TRANSPARENCY
            )
            if int(getattr(obj.ViewObject, "Transparency", 0)) != transparency:
                _safe_set(obj.ViewObject, "Transparency", transparency)
                changed.add(obj.Name)

        color_assignments = []
        for row in interface:
            color = normalise_color(row.get("color"))
            if color is not None:
                color_assignments.extend((reference, color) for reference in row_references(row))
        colored, faces, unresolved = self._apply_face_colors(color_assignments, see_through_others=True)
        return changed | colored, faces, missing + unresolved

    def _rebuild(
        self, rows: tuple[dict, ...], unassigned: tuple[str, ...], action: str
    ) -> DisplayResult:
        self._restore_all()
        self._capture_missing()
        changed: set[str] = set()
        faces = 0
        missing: list[str] = []
        try:
            for mode in _APPLY_ORDER:
                if mode not in self._active:
                    continue
                if mode == COLOR_BY_REGION:
                    objects, count, unresolved = self._apply_color_by_region(rows)
                elif mode == SHOW_UNASSIGNED:
                    objects, count, unresolved = self._apply_unassigned(unassigned)
                elif mode == ISOLATE_DOMAIN:
                    objects, count, unresolved = self._apply_isolate(rows)
                else:
                    objects, count, unresolved = self._apply_xray(rows)
                changed.update(objects)
                faces += count
                missing.extend(unresolved)
        except Exception as exc:  # noqa: BLE001 - presentation failure must restore the viewport
            self._restore_all()
            self._active.clear()
            self._snapshots.clear()
            return DisplayResult(
                action, False, False, message=tr("Region display was restored after an error: {exc}").format(
                    exc=kernel_words(exc))
            )
        for obj in _geometry_objects(self._document):
            if obj.Name in self._snapshots:
                temp_display.hold("region_display", obj.ViewObject, _looks(self._snapshots[obj.Name]))
        self._redraw()
        missing = sorted(set(missing))
        suffix = f"; {len(missing)} unresolved reference(s) skipped" if missing else ""
        return DisplayResult(
            action,
            action in self._active,
            True,
            len(changed),
            faces,
            f"{action.replace('-', ' ').title()} {'on' if action in self._active else 'off'}{suffix}",
            tuple(missing),
        )

    def set_enabled(self, action: str, enabled: bool) -> DisplayResult:
        """Set one overlay explicitly; repeated calls are idempotent."""
        action = _normalise_action(action)
        document = FoamApp.ActiveDocument
        self._switch_document(document)
        if document is None:
            result = DisplayResult(action, False, False, message=tr("No active document"))
            return self._finish(result)
        if not enabled and action not in self._active:
            return self._finish(DisplayResult(action, False, True, message=tr("{action} already off").format(
                                                                               action=_title(action))))
        if enabled and action in self._active:
            return self._finish(DisplayResult(action, True, True, message=tr("{action} already on").format(
                                                                              action=_title(action))))

        try:
            rows, unassigned = self._read(document)
        except Exception as exc:  # noqa: BLE001
            result = DisplayResult(action, False, False, message=tr("Region read model unavailable: {exc}").format(
                                                                     exc=kernel_words(exc)))
            return self._finish(result)

        if enabled:
            available, refusal = self._availability(action, rows, unassigned)
            if not available:
                return self._finish(DisplayResult(action, False, False, message=refusal))
            if not self._active:
                self._capture_missing()
            self._active.add(action)
            self._watch(True)
        else:
            self._active.discard(action)
            if not self._active:
                self._watch(False)
                restored = self._restore_all()
                self._snapshots.clear()
                return self._finish(
                    DisplayResult(action, False, True, restored, message=tr("{action} off").format(
                                                                             action=action.replace('-', ' ').title()))
                )
        return self._finish(self._rebuild(rows, unassigned, action))

    def toggle(self, action: str) -> DisplayResult:
        action = _normalise_action(action)
        document = FoamApp.ActiveDocument
        # D-B071-1: on and off are decided for the active document, not for the one that held the overlay before
        self._switch_document(document)
        gui = _gui_document(document)
        modified = getattr(gui, "Modified", True)
        try:
            return self.set_enabled(action, action not in self._active)
        finally:  # D-B070-5 / D-B071-2: an overlay is a view setting; it does not mark the document as changed
            if not modified and getattr(gui, "Modified", False):
                gui.Modified = False

    def refresh(self) -> DisplayResult:
        """Refresh active overlays from the current Facade read models."""
        document = FoamApp.ActiveDocument
        self._switch_document(document)
        if document is None or not self._active:
            return self._finish(DisplayResult("refresh", False, False, message=tr("No active region display")))
        try:
            rows, unassigned = self._read(document)
        except Exception as exc:  # noqa: BLE001
            return self._finish(DisplayResult("refresh", True, False, message=tr(
                "Region read model unavailable: {exc}").format(exc=kernel_words(exc))))
        return self._finish(self._rebuild(rows, unassigned, "refresh"))

    def restore(self) -> DisplayResult:
        """Disable every overlay and restore the complete baseline snapshot."""
        self._watch(False)
        restored = self._restore_all()
        self._active.clear()
        self._snapshots.clear()
        return self._finish(DisplayResult("restore", False, True, restored, message=tr("Region display restored")))

    def _finish(self, result: DisplayResult) -> DisplayResult:
        self._last_result = result
        line = f"[FoamCAD] {result.message}\n"
        try:
            # Status bar too: a mode that refuses must say why where the user
            # is looking, not only in the Report view (TI-D-009).
            from .statusbar import user_message, user_warning

            (user_message if result.applied else user_warning)(line)
        except Exception:  # noqa: BLE001
            try:
                printer = FoamApp.Console.PrintMessage if result.applied else FoamApp.Console.PrintWarning
                printer(line)
            except Exception:  # noqa: BLE001
                pass
        return result


_CONTROLLER = RegionDisplayController()


def controller() -> RegionDisplayController:
    return _CONTROLLER


def color_by_region() -> DisplayResult:
    return _CONTROLLER.toggle(COLOR_BY_REGION)


def show_unassigned() -> DisplayResult:
    return _CONTROLLER.toggle(SHOW_UNASSIGNED)


def isolate_domain() -> DisplayResult:
    return _CONTROLLER.toggle(ISOLATE_DOMAIN)


def interface_xray() -> DisplayResult:
    return _CONTROLLER.toggle(INTERFACE_XRAY)


def dispatch(action: str) -> DisplayResult:
    """Dispatch a ribbon ``ui:`` action to the presentation controller."""
    return _CONTROLLER.toggle(action)


run = dispatch


__all__ = [
    "COLOR_BY_REGION",
    "SHOW_UNASSIGNED",
    "ISOLATE_DOMAIN",
    "INTERFACE_XRAY",
    "DisplayResult",
    "EntityReference",
    "RegionDisplayController",
    "color_by_region",
    "controller",
    "dispatch",
    "interface_xray",
    "isolate_domain",
    "normalise_color",
    "parse_reference",
    "row_references",
    "run",
    "show_unassigned",
]
