# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-07 / Q06: master layout and published geometry, the facade adapter.

A master document publishes named interfaces; parts in other documents consume
them. The consumer keeps a copy of the geometry (a datum, a curve set, a
spreadsheet alias) plus a link record, so a source that disappears never takes
the part's geometry with it. Updating re-reads the master and applies it
according to the link's mode (automatic / manual / frozen); a consume that
would make a reference cycle is refused before anything is created.

    CAD.LAYOUT.PUBLISH      master: publish an object (or Object.Property) under a name
    CAD.LAYOUT.UNPUBLISH    master: withdraw an interface
    CAD.LAYOUT.CONSUME      part: take an interface from a master file
    CAD.LAYOUT.UPDATE       part: re-read the sources, honouring each link's mode
    CAD.LAYOUT.UPDATE_MODE  part: automatic / manual / frozen for one or more links
    CAD.LAYOUT.WHERE_USED   either: the links this document holds, and who uses its interfaces
    CAD.LAYOUT.REPAIR       part: locate a moved source, re-point a link, or break it

Storage is two hidden string properties (``layout_model.MASTER_PROPERTY`` on the
``MasterLayout`` group, ``LINKS_PROPERTY`` on the ``LayoutReferences`` group),
so it survives save and reopen and can be read from the file without opening it.
Associative in-context editing of the consumer's features (AS-10) is not part
of this; a consumed object is independent geometry that is refreshed on demand.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..facade.envelope import EntityRef, OperationArtifact
from . import layout_model as M
from .containers import take_out
from .layout_model import LayoutRefusal

_ALIAS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PARAM_UNITS = {"Length": "mm", "Angle": "deg", "": ""}


class _Gone(Exception):
    """The source of a link (file, interface or object) cannot be read; the message says which."""


# ------------------------------------------------------------------ small helpers

#: BUG-3402: the refusal names the next step, the consume that creates what Update and Update Mode act on.
NO_LINKS = ("this document consumes no layout interfaces -- consume one first with Use Master... "
            "(CAD.LAYOUT.CONSUME), then update")


def _guard(op, fn):
    def run(ctx):
        try:
            fn(ctx)
        except LayoutRefusal as exc:
            from .handlers import GeometryError  # noqa: PLC0415
            raise GeometryError(f"{op}: {exc}") from None
    run.__name__ = fn.__name__
    run.__doc__ = fn.__doc__
    return run


def _fc():
    from .handlers import _foamcad  # noqa: PLC0415
    return _foamcad()


def _params(ctx):
    return ctx.command.params


def _require(ctx, key):
    value = _params(ctx).get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise LayoutRefusal(f"{key} is required")
    return value


def _doc(ctx):
    from .handlers import _doc as doc  # noqa: PLC0415
    return doc(ctx)


def _record(ctx, obj, created):
    from .handlers import _record as record  # noqa: PLC0415
    record(ctx, obj, created=created)


def _as_list(value):
    if value is None:
        return None
    return [str(value)] if isinstance(value, str) else [str(v) for v in value]


def _holder(doc, name, prop, label):
    """The hidden-property holder group, created on first use. Returns (object, created)."""
    obj = doc.getObject(name)
    created = obj is None
    if obj is None:
        obj = doc.addObject("App::DocumentObjectGroup", name)
        obj.Label = label
    if prop not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", prop, "FoamCAD", "CR-07 master layout record")
        try:
            obj.setPropertyStatus(prop, "Hidden")
        except Exception:  # noqa: BLE001 - hiding is cosmetic
            pass
    return obj, created


def _read_store(doc, prop) -> dict:
    rows = {}
    for obj in getattr(doc, "Objects", ()):
        if prop in getattr(obj, "PropertiesList", ()):
            rows.update(M.loads_store(getattr(obj, prop, "")))
    return rows


def _write_store(ctx, doc, name, prop, label, rows):
    obj, created = _holder(doc, name, prop, label)
    setattr(obj, prop, M.dumps_store(rows))
    _record(ctx, obj, created)
    return obj


def _live_doc(path):
    """The open FoamCAD document whose file is *path*, or None."""
    FoamApp = _fc()
    target = M.norm_path(path)
    for doc in FoamApp.listDocuments().values():
        if doc.FileName and M.norm_path(doc.FileName) == target:
            return doc
    return None


def _links_of(path) -> dict:
    live = _live_doc(path)
    if live is not None:
        return _read_store(live, M.LINKS_PROPERTY)
    return M.links_of_path(path)


def _relative_hint(doc, path) -> str:
    """The source's path relative to the saved document ('' when unsaved or on another drive)."""
    if not doc.FileName:
        return ""
    try:
        return os.path.relpath(path, os.path.dirname(os.path.abspath(doc.FileName))).replace("\\", "/")
    except ValueError:
        return ""


def _heal_relocated(doc, links) -> list[str]:
    """N9-17: a link whose source file is gone follows its relative hint when the file found there carries the
    same document uid (a moved folder, a Pack-and-Go copy). Anything else is left missing: a name match alone
    never re-points a link. Mutates *links*; returns the names healed."""
    healed = []
    if not doc.FileName:
        return healed
    base = os.path.dirname(os.path.abspath(doc.FileName))
    for local, link in links.items():
        rel = link.get("source_rel")
        if not rel or not link.get("source_uid") or os.path.isfile(link.get("source", "")):
            continue
        candidate = os.path.normpath(os.path.join(base, rel))
        if not os.path.isfile(candidate):
            continue
        info = _info_of(candidate)
        if info is not None and info["uid"] == link["source_uid"]:
            link["source"] = candidate
            healed.append(local)
    return healed


def _info_of(path):
    """{"uid", "interfaces", "links"} of a document file, from the open document when there is one."""
    live = _live_doc(path)
    if live is not None:
        return {"uid": str(live.Uid), "interfaces": _read_store(live, M.MASTER_PROPERTY),
                "links": _read_store(live, M.LINKS_PROPERTY)}
    return M.read_fcstd(path)


class _Sources:
    """Opens each source document once per operation and closes the ones it opened."""

    def __init__(self):
        self._docs = {}

    def __enter__(self):
        return self

    def get(self, path):
        key = M.norm_path(path)
        if key in self._docs:
            return self._docs[key][0]
        live = _live_doc(path)
        if live is not None:
            self._docs[key] = (live, False)
            return live
        FoamApp = _fc()
        active = FoamApp.ActiveDocument.Name if FoamApp.ActiveDocument is not None else None
        try:
            try:
                doc = FoamApp.openDocument(str(path), True)
            except TypeError:
                doc = FoamApp.openDocument(str(path))
        except Exception as exc:  # noqa: BLE001
            raise _Gone(f"cannot open source document {Path(str(path)).name}: {exc}") from None
        finally:
            if active is not None and active in FoamApp.listDocuments():
                FoamApp.setActiveDocument(active)
        self._docs[key] = (doc, True)
        return doc

    def __exit__(self, *exc):
        FoamApp = _fc()
        for doc, opened in self._docs.values():
            if opened:
                try:
                    FoamApp.closeDocument(doc.Name)
                except Exception:  # noqa: BLE001
                    pass
        return False


# ------------------------------------------------------------------ reading a published interface


def _global_placement(obj):
    getter = getattr(obj, "getGlobalPlacement", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # noqa: BLE001
            pass
    return obj.Placement


def _placement_data(obj):
    p = _global_placement(obj)
    return {"origin": M.rounded([p.Base.x, p.Base.y, p.Base.z]), "rotation": M.canonical_quaternion(p.Rotation.Q)}


def _edge_basis(edge):
    lo, hi = edge.ParameterRange
    return [edge.Length, list(edge.valueAt(lo)), list(edge.valueAt(0.5 * (lo + hi))), list(edge.valueAt(hi))]


def _quantity_text(value, source):
    """(number, unit string, text) for a numeric property; refuses a unit this foundation cannot carry."""
    if hasattr(value, "Unit") and hasattr(value, "Value"):
        kind = str(value.Unit.Type)
        if kind not in _PARAM_UNITS:
            raise LayoutRefusal(f"{source} has the unit type {kind!r}; only lengths, angles and plain numbers "
                                f"can be published as a parameter")
        unit = _PARAM_UNITS[kind]
        number = float(value.Value)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        unit, number = "", float(value)
    else:
        raise LayoutRefusal(f"{source} is not a number or a length/angle quantity (got {type(value).__name__})")
    text = "%.12g %s" % (number, unit) if unit else "%.12g" % number
    return number, unit, text.strip()


def _parameter_value(doc, source):
    name, prop = M.split_parameter_source(source)
    obj = doc.getObject(name)
    if obj is None:
        raise _Gone(f"parameter source object {name!r} is not in {doc.Name!r}")
    if obj.TypeId == "Spreadsheet::Sheet":
        cell = obj.getCellFromAlias(prop)
        if not cell:
            raise _Gone(f"spreadsheet {name!r} has no alias {prop!r}")
        value = obj.get(cell)
    else:
        if prop not in obj.PropertiesList:
            raise _Gone(f"{name!r} has no property {prop!r}")
        value = getattr(obj, prop)
    try:
        number, unit, text = _quantity_text(value, source)
    except LayoutRefusal as exc:
        raise _Gone(str(exc)) from None
    return {"value": number, "unit": unit, "text": text}


def _content(doc, row) -> dict:
    """{"version", "data"} of a published interface as it is now. Raises _Gone with the reason."""
    kind, source = row["kind"], row["source"]
    if kind == "parameter":
        data = _parameter_value(doc, source)
        return {"version": M.digest({"value": data["value"], "unit": data["unit"]}), "data": data}
    obj = doc.getObject(source)
    if obj is None:
        raise _Gone(f"published object {source!r} no longer exists in {doc.Name!r}")
    if kind in ("datum_plane", "datum_point"):
        data = _placement_data(obj)
        basis = data if kind == "datum_plane" else {"origin": data["origin"]}
        return {"version": M.digest(basis), "data": data}
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Edges:
        raise _Gone(f"published object {source!r} has no curves")
    shape = shape.copy()
    shape.Placement = _global_placement(obj)
    basis = sorted(_edge_basis(e) for e in shape.Edges)
    return {"version": M.digest(basis), "data": {"brep": shape.exportBrepToString(), "edges": len(shape.Edges)}}


def _check_publishable(doc, kind, source):
    """Refuse a source that does not fit the kind; returns nothing."""
    if kind == "parameter":
        try:
            _parameter_value(doc, source)
        except _Gone as exc:
            raise LayoutRefusal(str(exc)) from None
        return
    obj = doc.getObject(source)
    if obj is None:
        raise LayoutRefusal(f"no object named {source!r} in {doc.Name!r}")
    from .support_reference import DATUM_PLANE_TYPES  # noqa: PLC0415
    if kind == "datum_plane" and obj.TypeId not in DATUM_PLANE_TYPES:
        raise LayoutRefusal(f"{source!r} is a {obj.TypeId}, not a datum plane; create one with CAD.DATUM.CREATE "
                            f"or publish it as a curve_set")
    if kind == "datum_point" and obj.TypeId not in ("Part::DatumPoint", "PartDesign::Point"):
        raise LayoutRefusal(f"{source!r} is a {obj.TypeId}, not a datum point; create one with CAD.DATUM.CREATE")
    if kind == "curve_set":
        try:
            _content(doc, {"kind": kind, "source": source})
        except _Gone as exc:
            raise LayoutRefusal(str(exc)) from None


# ------------------------------------------------------------------ writing a consumer's copy


def _apply(ctx, doc, link, data, create: bool):
    """Create (create=True) or refresh the local geometry for *link*. Returns the object touched."""
    FoamApp = _fc()
    kind, name = link["kind"], link["object"]
    if kind == "parameter":
        import Spreadsheet  # noqa: F401, PLC0415 - registers Spreadsheet::Sheet in a headless session
        sheet, sheet_created = _holder_sheet(doc)
        cell = link.get("cell") or _free_cell(sheet)
        sheet.set(cell, data["text"])
        if create:
            sheet.setAlias(cell, link["local"])
        link["cell"] = cell
        doc.recompute()
        if sheet_created:
            ctx.created.append(EntityRef("object", sheet.Name))
        return sheet
    obj = doc.getObject(name)
    if kind in ("datum_plane", "datum_point"):
        if obj is None:
            obj = doc.addObject("Part::DatumPlane" if kind == "datum_plane" else "Part::DatumPoint", name)
            obj.MapMode = "Deactivated"
        obj.Placement = FoamApp.Placement(FoamApp.Vector(*data["origin"]), FoamApp.Rotation(*data["rotation"])) \
            if kind == "datum_plane" else FoamApp.Placement(FoamApp.Vector(*data["origin"]), FoamApp.Rotation())
    else:
        import Part  # noqa: PLC0415
        shape = Part.Shape()
        shape.importBrepFromString(data["brep"])
        if obj is None:
            obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
    return obj


def _holder_sheet(doc):
    sheet = doc.getObject(M.SHEET_OBJECT)
    if sheet is not None:
        return sheet, False
    sheet = doc.addObject("Spreadsheet::Sheet", M.SHEET_OBJECT)
    sheet.Label = "Layout parameters"
    return sheet, True


def _free_cell(sheet):
    for row in range(1, 1000):
        cell = "A%d" % row
        if not sheet.getContents(cell):
            return cell
    raise LayoutRefusal("the layout parameter sheet is full")


# ------------------------------------------------------------------ cycles


def _cycle_for(doc, source_path):
    """The chain that would close a cycle if *doc* depended on *source_path*, or None."""
    if not doc.FileName:
        return None
    return M.find_cycle(os.path.abspath(str(source_path)), os.path.abspath(doc.FileName),
                        lambda node: M.edges_of_path(node, _links_of), key=M.norm_path)


def _probe(sources, link):
    """(version, content, reason) of a link's source now. version None when it is gone."""
    path = link.get("source", "")
    if not path or not os.path.isfile(path):
        return None, None, f"source document not found: {path}"
    info = _info_of(path)
    if info is None:
        return None, None, f"source document cannot be read: {path}"
    row = info["interfaces"].get(link["interface"])
    if row is None:
        have = ", ".join(sorted(info["interfaces"])) or "none"
        return None, None, f"{Path(path).name} no longer publishes {link['interface']!r} (published: {have})"
    try:
        content = _content(sources.get(path), row)
    except _Gone as exc:
        return None, None, str(exc)
    return content["version"], content, ""


# ------------------------------------------------------------------ master side


def publish(ctx) -> None:
    """CAD.LAYOUT.PUBLISH: publish *source* under *name* so other documents can consume it."""
    doc = _doc(ctx)
    params = _params(ctx)
    name = M.check_interface_name(_require(ctx, "name"))
    kind = M.check_kind(_require(ctx, "kind"))
    source = str(_require(ctx, "source")).strip()
    rows = _read_store(doc, M.MASTER_PROPERTY)
    if name in rows and not params.get("replace", False):
        raise LayoutRefusal(f"interface {name!r} is already published (from {rows[name]['source']!r}); "
                            f"pass replace=true to point it at {source!r}, or pick another name")
    _check_publishable(doc, kind, source)
    rows[name] = {"name": name, "kind": kind, "source": source, "description": str(params.get("description", ""))}
    _write_store(ctx, doc, M.MASTER_OBJECT, M.MASTER_PROPERTY, "Master layout", rows)
    content = _content(doc, rows[name])
    ctx.artifacts.append(OperationArtifact(kind="layout_publish", payload={
        "interface": name, "kind": kind, "source": source, "version": content["version"],
        "interfaces": sorted(rows)}))


def unpublish(ctx) -> None:
    """CAD.LAYOUT.UNPUBLISH: withdraw an interface. Consumers keep their geometry and are flagged missing."""
    doc = _doc(ctx)
    name = str(_require(ctx, "name")).strip()
    rows = _read_store(doc, M.MASTER_PROPERTY)
    if name not in rows:
        have = ", ".join(sorted(rows)) or "none"
        raise LayoutRefusal(f"no interface {name!r} is published (published: {have})")
    del rows[name]
    _write_store(ctx, doc, M.MASTER_OBJECT, M.MASTER_PROPERTY, "Master layout", rows)
    users = _consumers(doc, None)
    hit = [u for u in users if u["interface"] == name]
    if hit:
        ctx.warnings.append(f"{len(hit)} link(s) still consume {name!r} ("
                            + ", ".join(f"{Path(u['document']).name}:{u['local']}" for u in hit)
                            + "); they keep their last geometry and are flagged missing until re-pointed or broken")
    ctx.artifacts.append(OperationArtifact(kind="layout_unpublish", payload={
        "interface": name, "consumers": hit, "interfaces": sorted(rows)}))


# ------------------------------------------------------------------ consumer side


def consume(ctx) -> None:
    """CAD.LAYOUT.CONSUME: take interface *interface* of the master file *source* into this document."""
    doc = _doc(ctx)
    params = _params(ctx)
    interface = str(_require(ctx, "interface")).strip()
    path = os.path.abspath(str(_require(ctx, "source")))
    mode = M.check_mode(params.get("mode", "automatic"))
    if not os.path.isfile(path):
        raise LayoutRefusal(f"source document not found: {path}. Save the master first, then pass its path")
    info = _info_of(path)
    if info is None:
        raise LayoutRefusal(f"{path} is not a readable FoamCAD document")
    row = info["interfaces"].get(interface)
    if row is None:
        have = ", ".join(sorted(info["interfaces"])) or "none"
        raise LayoutRefusal(f"{Path(path).name} does not publish {interface!r} (published: {have}). "
                            f"Publish it there first with CAD.LAYOUT.PUBLISH")
    if doc.FileName and M.norm_path(doc.FileName) == M.norm_path(path):
        raise LayoutRefusal(M.cycle_message(doc.FileName, [doc.FileName], interface))
    chain = _cycle_for(doc, path)
    if chain:
        raise LayoutRefusal(M.cycle_message(doc.FileName, chain, interface))
    local = str(params.get("name") or interface).strip()
    links = _read_store(doc, M.LINKS_PROPERTY)
    kind = row["kind"]
    if kind == "parameter":
        if not _ALIAS.match(local):
            raise LayoutRefusal(f"{local!r} cannot be a spreadsheet alias; use letters, digits and '_' "
                                f"(pass name=)")
        sheet = doc.getObject(M.SHEET_OBJECT)
        if sheet is not None and sheet.getCellFromAlias(local):
            raise LayoutRefusal(f"alias {local!r} is already used in {M.SHEET_OBJECT}; pass another name")
        object_name = M.SHEET_OBJECT
    else:
        object_name = M.safe_object_name(local)
        if doc.getObject(object_name) is not None:
            raise LayoutRefusal(f"the document already has an object named {object_name!r}; pass another name")
    if local in links:
        raise LayoutRefusal(f"{local!r} is already a layout link; pass another name")
    with _Sources() as sources:
        try:
            content = _content(sources.get(path), row)
        except _Gone as exc:
            raise LayoutRefusal(str(exc)) from None
    link = {"local": local, "object": object_name, "interface": interface, "kind": kind, "source": path,
            "source_rel": _relative_hint(doc, path),
            "source_uid": info["uid"], "version": content["version"], "mode": mode, "state": "current", "note": ""}
    obj = _apply(ctx, doc, link, content["data"], create=True)
    links[local] = link
    holder = _write_store(ctx, doc, M.LINKS_OBJECT, M.LINKS_PROPERTY, "Layout references", links)
    if kind != "parameter":
        holder.addObject(obj)
        _record(ctx, obj, True)
    from .handlers import _recompute  # noqa: PLC0415
    _recompute(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="layout_consume", payload={"link": dict(link), "object": obj.Name}))


def _targets(links, names, op_name):
    if names is None:
        return sorted(links)
    unknown = [n for n in names if n not in links]
    if unknown:
        raise LayoutRefusal(f"no layout link named {', '.join(map(repr, unknown))} "
                            f"(links: {', '.join(sorted(links)) or 'none'})")
    return list(dict.fromkeys(names))


def update(ctx) -> None:
    """CAD.LAYOUT.UPDATE: re-read the sources; apply per mode. Naming links makes the update explicit."""
    doc = _doc(ctx)
    params = _params(ctx)
    names = _as_list(params.get("names"))
    force = bool(params.get("force", False))
    links = _read_store(doc, M.LINKS_PROPERTY)
    if not links:
        raise LayoutRefusal(NO_LINKS)
    healed = _heal_relocated(doc, links)
    report, touched = [], []
    with _Sources() as sources:
        for local in _targets(links, names, "update"):
            link = links[local]
            chain = _cycle_for(doc, link["source"]) if os.path.isfile(link.get("source", "")) else None
            if chain:
                version, content, reason = None, None, M.cycle_message(doc.FileName, chain, link["interface"])
                action, state = "keep", "cycle"
            else:
                version, content, reason = _probe(sources, link)
                action, state = M.decide(link["mode"], link["version"], version, explicit=names is not None,
                                         force=force)
            if action == "apply":
                obj = _apply(ctx, doc, link, content["data"], create=False)
                link["version"] = version
                touched.append(obj)
            elif state == "frozen" and version is not None and version != link["version"]:
                reason = "frozen: the source has changed; unfreeze it (UPDATE_MODE) or update it with force=true"
            elif state == "stale":
                reason = "the source has changed; update this link explicitly"
            if state in ("missing", "cycle"):
                ctx.warnings.append(f"{local}: {reason}; the last good geometry is kept")
            link["state"], link["note"] = state, reason
            if local in healed:
                link["note"] = (link["note"] + " " if link["note"] else "") + "source found by its relative path"
            report.append({"link": local, "mode": link["mode"], "state": state, "applied": action == "apply",
                           "held_version": link["version"], "source_version": version, "note": reason})
    _write_store(ctx, doc, M.LINKS_OBJECT, M.LINKS_PROPERTY, "Layout references", links)
    skipped = [row["link"] for row in report if row["state"] == "stale"]
    if skipped:  # D-B060-5: "done" and "0 stale" while a manual link still waits read as if all were current
        ctx.warnings.append(f"{len(skipped)} manual link(s) skipped ({', '.join(skipped)}): "
                            f"Update Selected applies one")
    if touched:
        from .handlers import _recompute  # noqa: PLC0415
        for obj in touched:
            _record(ctx, obj, False)
        _recompute(ctx, touched[-1])
    ctx.artifacts.append(OperationArtifact(kind="layout_update", payload={"report": report}))


def stale_links(doc) -> list[str]:
    """Names of the automatic links of *doc* whose master has changed since they were last applied (read-only).

    The open-document check (BUG-701): a part opened after its master was edited elsewhere is refreshed by the
    GUI when this is not empty. Manual and frozen links, and links whose source is missing, never count.
    """
    links = _read_store(doc, M.LINKS_PROPERTY)
    _heal_relocated(doc, links)
    stale: list[str] = []
    if not any(link.get("mode") == "automatic" for link in links.values()):
        return stale
    with _Sources() as sources:
        for local, link in sorted(links.items()):
            if link.get("mode") != "automatic":
                continue
            if os.path.isfile(link.get("source", "")) and _cycle_for(doc, link["source"]):
                continue
            version, _content_, _reason = _probe(sources, link)
            if version is not None and version != link.get("version"):
                stale.append(local)
    return stale


def update_mode(ctx) -> None:
    """CAD.LAYOUT.UPDATE_MODE: set automatic / manual / frozen on the named links (all when none are named)."""
    doc = _doc(ctx)
    params = _params(ctx)
    mode = M.check_mode(_require(ctx, "mode"))
    links = _read_store(doc, M.LINKS_PROPERTY)
    if not links:
        raise LayoutRefusal(NO_LINKS)
    names = _targets(links, _as_list(params.get("names")), "update_mode")
    for local in names:
        links[local]["mode"] = mode
        if mode == "frozen":
            links[local]["state"] = "frozen"
    _write_store(ctx, doc, M.LINKS_OBJECT, M.LINKS_PROPERTY, "Layout references", links)
    ctx.artifacts.append(OperationArtifact(kind="layout_update_mode", payload={"links": names, "mode": mode}))


# ------------------------------------------------------------------ where used


def _candidate_files(doc, search) -> list:
    out, seen = [], set()

    def add(path):
        key = M.norm_path(path)
        if key not in seen:
            seen.add(key)
            out.append(str(path))

    for other in _fc().listDocuments().values():
        if other.FileName and other.Name != doc.Name:
            add(other.FileName)
    folders = list(search or [])
    if doc.FileName:
        folders.append(os.path.dirname(doc.FileName))
    for entry in folders:
        entry = Path(str(entry))
        if entry.is_dir():
            for path in sorted([*entry.glob("*.foamcad"), *entry.glob("*.FCStd")]):
                add(path)
        elif entry.is_file():
            add(entry)
    return out


def _consumers(doc, search) -> list:
    if not doc.FileName:
        return []
    return M.consumers_of(doc.FileName, str(doc.Uid), _candidate_files(doc, search), _links_of)


def where_used_report(doc, search=None) -> dict:
    """What the layout panel and CAD.LAYOUT.WHERE_USED show: this document's links with their live state,
    and who consumes its interfaces. Read-only."""
    links = _read_store(doc, M.LINKS_PROPERTY)
    _heal_relocated(doc, links)
    interfaces = _read_store(doc, M.MASTER_PROPERTY)
    consumes, publishes = [], []
    with _Sources() as sources:
        for local in sorted(links):
            link = links[local]
            chain = _cycle_for(doc, link["source"]) if os.path.isfile(link.get("source", "")) else None
            version, _content_, reason = (None, None, M.cycle_message(doc.FileName, chain, link["interface"]))                 if chain else _probe(sources, link)
            if chain:
                state = "cycle"
            elif version is None:
                state = "missing"
            elif link["mode"] == "frozen":
                state = "frozen"
            else:
                state = "current" if version == link["version"] else "stale"
            consumes.append({"link": local, "object": link["object"], "interface": link["interface"],
                             "kind": link["kind"], "source": link["source"], "mode": link["mode"],
                             "state": state, "held_version": link["version"], "source_version": version,
                             "note": reason})
        users = _consumers(doc, search)
        for name in sorted(interfaces):
            row = interfaces[name]
            try:
                version = _content(doc, row)["version"]
                reason = ""
            except _Gone as exc:
                version, reason = None, str(exc)
            used = [dict(u, up_to_date=u["version"] == version) for u in users if u["interface"] == name]
            publishes.append({"interface": name, "kind": row["kind"], "source": row["source"], "version": version,
                              "note": reason, "used_by": used})
    return {"document": doc.Name, "path": doc.FileName, "consumes": consumes, "publishes": publishes}


def where_used(ctx) -> None:
    """CAD.LAYOUT.WHERE_USED: this document's links (with live state) and who consumes its interfaces."""
    params = _params(ctx)
    search = _as_list(params.get("search"))
    # BUG-3145: a folder that does not exist was scanned as nothing, so a typo read as "nobody uses it"
    missing = [entry for entry in search or () if not os.path.exists(entry)]
    if missing:
        raise LayoutRefusal(f"no such folder or file: {'; '.join(missing)}")
    report = where_used_report(_doc(ctx), search)
    ctx.artifacts.append(OperationArtifact(kind="layout_where_used", payload=report))


# ------------------------------------------------------------------ repair


def repair(ctx) -> None:
    """CAD.LAYOUT.REPAIR: locate a moved source, re-point a link at another file / interface, or break it."""
    doc = _doc(ctx)
    params = _params(ctx)
    action = str(_require(ctx, "action")).strip().lower()
    if action not in M.REPAIR_ACTIONS:
        raise LayoutRefusal(f"action {action!r} is not one of {', '.join(M.REPAIR_ACTIONS)}")
    local = str(_require(ctx, "name")).strip()
    links = _read_store(doc, M.LINKS_PROPERTY)
    if local not in links:
        raise LayoutRefusal(f"no layout link named {local!r} (links: {', '.join(sorted(links)) or 'none'})")
    link = links[local]
    search = _as_list(params.get("search")) or []
    directories = [os.path.dirname(link["source"])] + ([os.path.dirname(doc.FileName)] if doc.FileName else []) + search
    candidates = M.locate_candidates(link["source"], link.get("source_uid", ""), directories)

    if action == "locate":
        ctx.artifacts.append(OperationArtifact(kind="layout_repair", payload={
            "link": local, "action": "locate", "source": link["source"],
            "source_found": os.path.isfile(link["source"]), "candidates": candidates}))
        return

    if action == "break":
        del links[local]
        holder = _write_store(ctx, doc, M.LINKS_OBJECT, M.LINKS_PROPERTY, "Layout references", links)
        obj = doc.getObject(link["object"])
        if obj is not None and link["kind"] != "parameter":
            take_out(holder, obj)
            _record(ctx, obj, False)
        ctx.warnings.append(f"{local}: link broken; {link['object']} is now independent geometry and no longer follows "
                            f"{Path(link['source']).name}")
        ctx.artifacts.append(OperationArtifact(kind="layout_repair", payload={
            "link": local, "action": "break", "object": link["object"], "independent": True}))
        return

    # repoint
    new_source = params.get("source")
    if new_source is None:
        exact = [c for c in candidates if c["uid_match"]]
        if len(exact) != 1:
            listing = "; ".join(c["path"] for c in candidates) or "none found"
            raise LayoutRefusal(f"pass source= (the master file to follow); could not pick one automatically "
                                f"(candidates: {listing})")
        new_source = exact[0]["path"]
    path = os.path.abspath(str(new_source))
    interface = str(params.get("interface") or link["interface"]).strip()
    if not os.path.isfile(path):
        raise LayoutRefusal(f"source document not found: {path}")
    info = _info_of(path)
    if info is None:
        raise LayoutRefusal(f"{path} is not a readable FoamCAD document")
    row = info["interfaces"].get(interface)
    if row is None:
        have = ", ".join(sorted(info["interfaces"])) or "none"
        raise LayoutRefusal(f"{Path(path).name} does not publish {interface!r} (published: {have})")
    if row["kind"] != link["kind"]:
        raise LayoutRefusal(f"{interface!r} is a {row['kind']} but {local!r} holds a {link['kind']}; "
                            f"break the link and consume it again")
    if doc.FileName and M.norm_path(doc.FileName) == M.norm_path(path):
        raise LayoutRefusal(M.cycle_message(doc.FileName, [doc.FileName], interface))
    chain = _cycle_for(doc, path)
    if chain:
        raise LayoutRefusal(M.cycle_message(doc.FileName, chain, interface))
    link.update({"source": path, "source_uid": info["uid"], "interface": interface,
                 "source_rel": _relative_hint(doc, path)})
    applied = False
    with _Sources() as sources:
        version, content, reason = _probe(sources, link)
        if version is None:
            raise LayoutRefusal(reason)
        action_, state = M.decide(link["mode"], link["version"], version, explicit=True)
        if action_ == "apply":
            obj = _apply(ctx, doc, link, content["data"], create=False)
            link["version"] = version
            applied = True
            _record(ctx, obj, False)
        link["state"], link["note"] = state, ""
    _write_store(ctx, doc, M.LINKS_OBJECT, M.LINKS_PROPERTY, "Layout references", links)
    if applied:
        from .handlers import _recompute  # noqa: PLC0415
        _recompute(ctx, doc.getObject(link["object"]))
    ctx.artifacts.append(OperationArtifact(kind="layout_repair", payload={
        "link": local, "action": "repoint", "source": path, "interface": interface, "applied": applied,
        "state": link["state"]}))


LAYOUT_HANDLERS = {
    "CAD.LAYOUT.PUBLISH": _guard("CAD.LAYOUT.PUBLISH", publish),
    "CAD.LAYOUT.UNPUBLISH": _guard("CAD.LAYOUT.UNPUBLISH", unpublish),
    "CAD.LAYOUT.CONSUME": _guard("CAD.LAYOUT.CONSUME", consume),
    "CAD.LAYOUT.UPDATE": _guard("CAD.LAYOUT.UPDATE", update),
    "CAD.LAYOUT.UPDATE_MODE": _guard("CAD.LAYOUT.UPDATE_MODE", update_mode),
    "CAD.LAYOUT.WHERE_USED": _guard("CAD.LAYOUT.WHERE_USED", where_used),
    "CAD.LAYOUT.REPAIR": _guard("CAD.LAYOUT.REPAIR", repair),
}

KINDS = M.KINDS
MODES = M.MODES
REPAIR_ACTIONS = M.REPAIR_ACTIONS
