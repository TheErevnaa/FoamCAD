# SPDX-License-Identifier: LGPL-2.1-or-later
"""The recent files and the project's files, for the File tab and the agent tools alike (PLAN-032 E and F).

FOAMCAD_PROJECT_DIR names the project FoamCAD was started from (Erevnaa.AI sets it): the project's main folder or
its ``design`` folder, where the models are. Without it there is no project and nothing here changes a dialog.
"""

from __future__ import annotations

import os
from datetime import datetime

PROJECT_ENV = "FOAMCAD_PROJECT_DIR"  # src/Gui/FileDialog.cpp reads it too
DESIGN = "design"
MODEL_SUFFIXES = (".foamcad", ".fcstd")
SCOPES = ("project", "all", "samples")
#: FoamCAD's own example files, in the order a new user should meet them.
SAMPLES = ("Schenkel.stp", "PartDesignExample.FCStd", "AssemblyExample.FCStd", "EngineBlock.FCStd")
SHOWN = 10  # entries of a list in the File tab
#: D-B027-1: what the Quick Start and the start page call each sample (the files keep their names).
SAMPLE_TITLES = {"Schenkel.stp": "Bracket arm (STEP)", "PartDesignExample.FCStd": "Feature-built part",
                 "AssemblyExample.FCStd": "Assembly", "EngineBlock.FCStd": "Engine block"}


def models_folder() -> str:
    """The project's ``design`` folder, or "" without a project."""
    folder = os.environ.get(PROJECT_ENV, "").strip()
    return folder if folder and os.path.isdir(folder) else ""


def project_folder() -> str:
    """The project's main folder, or "" without a project."""
    folder = models_folder()
    return os.path.dirname(folder) if os.path.basename(folder).lower() == DESIGN else folder


def design_file(name: str) -> str:
    """Where a new model *name* saves in the project (owner 2026-12-12), or "" without a project: it is then a
    temporary model until Save As."""
    folder = models_folder()
    return os.path.join(folder, name + ".foamcad") if folder else ""


def set_project(path: str) -> str:
    """Use the project at *path* (its main or its ``design`` folder); ``design`` is made when missing (D4)."""
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise FileNotFoundError(f"No such folder: {path}")
    if os.path.basename(path).lower() != DESIGN:
        path = os.path.join(path, DESIGN)
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:  # a read-only project: its main folder
            path = os.path.dirname(path)
    os.environ[PROJECT_ENV] = path
    return path


def start() -> str:
    """Take the project FoamCAD was started with; "" when there is none (or its folder is gone)."""
    folder = models_folder()
    return set_project(folder) if folder else ""


def inside_project(path: str) -> bool:
    folder = models_folder()
    if not folder:
        return False
    base, full = os.path.normcase(os.path.abspath(folder)), os.path.normcase(os.path.abspath(path))
    return full == base or full.startswith(base + os.sep)


def project_models() -> list[str]:
    """The FoamCAD models in the project's ``design`` folder and its subfolders, last changed first (D8)."""
    folder = models_folder()
    if not folder:
        return []
    found = []
    for at, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if not name.startswith(".")]
        for name in names:
            if name.lower().endswith(MODEL_SUFFIXES):
                path = os.path.join(at, name)
                try:
                    found.append((os.path.getmtime(path), path))
                except OSError:  # removed while the folder was read
                    continue
    return [path for _changed, path in sorted(found, reverse=True)]


def recent_files(app) -> list[str]:
    """The files FoamCAD (*app*: the FoamApp module) last opened or saved, from any folder, newest first."""
    group = app.ParamGet("User parameter:BaseApp/Preferences/RecentFiles")
    count = group.GetInt("RecentFiles", 10)  # BUG-3860: the core default (Gui/Action.cpp)
    found = {}  # one file can be stored twice, with either slash
    for path in (group.GetString(f"MRU{i}", "") for i in range(max(count, 0))):
        if path:
            found.setdefault(os.path.normcase(os.path.abspath(path)), path)
    return list(found.values())


def samples(directory: str) -> list[str]:
    """Existing sample paths under *directory*, in SAMPLES order."""
    return [path for path in (os.path.join(directory, name) for name in SAMPLES) if os.path.isfile(path)]


def sample_title(path: str) -> str:
    """D-B027-1: a sample's name as FoamCAD shows it; its file name when it has none."""
    name = os.path.basename(path)
    return SAMPLE_TITLES.get(name, name)


#: M7 D-B028-9: a file document_open refuses is opened with its import operation (Schenkel.stp, a sample).
IMPORT_OPERATIONS = {".step": "DOC.IMPORT.STEP", ".stp": "DOC.IMPORT.STEP", ".iges": "DOC.IMPORT.IGES",
                     ".igs": "DOC.IMPORT.IGES", ".brep": "DOC.IMPORT.BREP", ".brp": "DOC.IMPORT.BREP",
                     ".stl": "DOC.IMPORT.STL"}


def opened_with(path: str) -> "str | None":
    """``document_open`` for a FoamCAD model, else the import operation that reads the file (None: neither)."""
    suffix = os.path.splitext(path)[1].lower()
    return "document_open" if suffix in MODEL_SUFFIXES else IMPORT_OPERATIONS.get(suffix)


def entry(path: str, open_paths=()) -> dict:
    """What a list says of one file."""
    row = {"path": path, "name": os.path.basename(path), "opened_with": opened_with(path),
           "changed": None, "size": None, "exists": False,
           "open": os.path.normcase(os.path.abspath(path)) in {os.path.normcase(os.path.abspath(p))
                                                              for p in open_paths if p}}
    try:
        info = os.stat(path)
        row.update(exists=True, size=info.st_size,
                   changed=datetime.fromtimestamp(info.st_mtime).astimezone().isoformat(timespec="seconds"))
    except OSError:
        pass
    return row


def paths(scope: str, app) -> list[str]:
    if scope == "project":
        return project_models()
    if scope == "all":
        return recent_files(app)
    if scope == "samples":
        return samples(os.path.join(app.getResourceDir(), "examples"))
    raise ValueError(f"scope must be one of {', '.join(SCOPES)}; got {scope!r}")


def listing(app, scope: str | None = None, open_paths=()) -> dict:
    """``document_list``: without *scope* the project's files when a project is known, else all recent ones."""
    scope = scope or ("project" if models_folder() else "all")
    return {"scope": scope, **where(), "files": [entry(path, open_paths) for path in paths(scope, app)]}


def where() -> dict:
    """``project_folder``: the project and the folder its models are in (None without a project)."""
    return {"project": project_folder() or None, "folder": models_folder() or None}


__all__ = ["IMPORT_OPERATIONS", "opened_with", "PROJECT_ENV", "SAMPLES", "SCOPES", "SHOWN", "design_file", "entry", "inside_project", "listing", "models_folder",
           "paths", "project_folder", "project_models", "recent_files", "samples", "set_project", "start", "where"]
