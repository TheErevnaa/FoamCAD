# SPDX-License-Identifier: LGPL-2.1-or-later
"""Folders for the features inside a PartDesign Body (BUG-1074).

A Body's ``Group`` is the Tip chain: the features are linked one after another, so a folder cannot be a member of
it and a feature cannot be moved into one (CAD.GROUP.ASSIGN refuses both). The folders here are therefore *labels*:
each feature carries a path in a hidden ``FoamCADFeatureFolder`` string property ("Mounting/Holes"), and the
Feature Browser groups its rows by that path. The feature chain, the order and the Tip are untouched, so the model
rebuilds exactly as before; the folder only changes how the features are listed and addressed.

``CAD.BODY.FEATURE_FOLDER`` assigns features to a folder (``folder`` empty or "/" takes them out), or renames a
folder across the Body (``rename_to``). Folders may nest to `MAX_DEPTH` levels.
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, _object, _record, _require

PROPERTY = "FoamCADFeatureFolder"
MAX_DEPTH = 4
#: Characters a folder label may not contain ('/' separates levels).
BAD = ("\\", "\n", "\r", "\t")


def normalize(path) -> str:
    """The canonical folder path: segments stripped, empty ones dropped, '' for no folder; ValueError if invalid."""
    text = "" if path is None else str(path)
    if any(c in text for c in BAD):
        raise ValueError("a folder name cannot contain a backslash, tab or line break")
    parts = [s.strip() for s in text.split("/") if s.strip()]
    if len(parts) > MAX_DEPTH:
        raise ValueError(f"folders nest at most {MAX_DEPTH} levels deep; {text!r} has {len(parts)}")
    return "/".join(parts)


def folder_of(obj) -> str:
    """The folder path of `obj` ('' when it is in none)."""
    return str(getattr(obj, PROPERTY, "") or "") if PROPERTY in getattr(obj, "PropertiesList", ()) else ""


def set_folder(obj, path: str) -> None:
    if PROPERTY not in getattr(obj, "PropertiesList", ()):
        obj.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "Folder of this feature in the Feature Browser")
        obj.setEditorMode(PROPERTY, 2)  # hidden: set through CAD.BODY.FEATURE_FOLDER
    setattr(obj, PROPERTY, path)


def body_of(obj):
    """The PartDesign Body whose feature chain holds `obj`, or None."""
    for parent in getattr(obj, "InList", ()) or ():
        if parent.TypeId == "PartDesign::Body" and obj in (parent.Group or ()):
            return parent
    return None


def ancestors(path: str) -> list[str]:
    """['A', 'A/B', 'A/B/C'] for 'A/B/C'."""
    parts = path.split("/") if path else []
    return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]


def tree(rows) -> dict:
    """{folder path: [feature names]} from (name, path) rows, every ancestor folder present."""
    out: dict[str, list] = {}
    for name, path in rows:
        for folder in ancestors(path):
            out.setdefault(folder, [])
        if path:
            out[path].append(name)
    return out


def assign_feature_folder(ctx: HandlerContext) -> None:
    """CAD.BODY.FEATURE_FOLDER: file features of a Body into a folder, take them out, or rename a folder."""
    params = ctx.command.params
    try:
        folder = normalize(params.get("folder", ""))
        rename_to = normalize(params["rename_to"]) if params.get("rename_to") is not None else None
    except ValueError as exc:
        raise GeometryError(f"CAD.BODY.FEATURE_FOLDER: {exc}") from None
    names = params.get("features")
    if isinstance(names, str):
        names = [names]
    if rename_to is not None:
        _rename(ctx, folder, rename_to)
        return
    names = names or []
    if not names:
        raise GeometryError("CAD.BODY.FEATURE_FOLDER: name the features to file (or give folder and rename_to)")
    features = [_object(ctx, str(n)) for n in names]
    body_name = params.get("body")
    owner = _object(ctx, str(body_name)) if body_name else None
    for feature in features:
        home = body_of(feature)
        if home is None:
            raise GeometryError(f"CAD.BODY.FEATURE_FOLDER: {feature.Name} is not a feature of a PartDesign Body; "
                                f"use CAD.GROUP.ASSIGN for bodies, components and assemblies")
        if owner is not None and home is not owner:
            raise GeometryError(f"CAD.BODY.FEATURE_FOLDER: {feature.Name} belongs to {home.Name}, not {owner.Name}")
    for feature in features:
        set_folder(feature, folder)
        _record(ctx, feature, created=False)
    ctx.artifacts.append(OperationArtifact(kind="feature_folder", path="", payload={
        "folder": folder, "features": [f.Name for f in features], "cleared": not folder}))


def _rename(ctx: HandlerContext, old: str, new: str) -> None:
    if not old:
        raise GeometryError("CAD.BODY.FEATURE_FOLDER: rename_to needs the folder to rename in `folder`")
    body = _object(ctx, str(_require(ctx, "body")))
    moved = []
    for feature in body.Group or ():
        path = folder_of(feature)
        if path == old or path.startswith(old + "/"):
            set_folder(feature, new + path[len(old):] if new else path[len(old) + 1:])
            _record(ctx, feature, created=False)
            moved.append(feature.Name)
    if not moved:
        raise GeometryError(f"CAD.BODY.FEATURE_FOLDER: {body.Name} has no folder {old!r}")
    ctx.artifacts.append(OperationArtifact(kind="feature_folder", path="", payload={
        "folder": new, "renamed_from": old, "features": moved, "cleared": not new}))


HANDLERS = {"CAD.BODY.FEATURE_FOLDER": assign_feature_folder}
