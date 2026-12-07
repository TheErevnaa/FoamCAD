# SPDX-License-Identifier: LGPL-2.1-or-later
"""Keep first-time imports off the first agent command (BUG-114).

PySide6 (6.8, PYSIDE-2029) replaces ``builtins.__import__``. After every
import statement it looks the returned module's name up in its feature table,
and when the name is not there it reads the module's whole source file
(``inspect.getsource``) to see whether it mentions "PySide6". A module is
entered only through that hook, so every FoamCAD module imported before
PySide6 loaded -- everything ``Init.py`` pulls in, and what that pulls in --
is read again from source the first time any import statement names it. The
live agent path names several of those only inside a command (function-local
imports), so the first commands paid the reads: milliseconds on a warm disk,
seconds when the file close stalled (BUG-114).

``mark_foamcad_modules`` enters every FoamCAD module name up front with the
value 0, "uses no PySide feature", which is true of all of them: FoamCAD never
imports ``__feature__``. A module that later did would still set its own
entry, since the feature import overwrites it. ``warm_agent_path`` imports the
modules the live agent command path otherwise first imports inside a command,
after startup, so what is left of that cost is paid while the app is idle.
"""

from __future__ import annotations

import os
import sys

#: Imported by every live agent command, function-locally (BUG-114 profile).
AGENT_PATH_MODULES = (
    "foamcad.agent.recording",      # SessionService: recorder on first command
    "foamcad.cad.partdesign",       # cad.handlers._recompute
    "foamcad.semantic.reconcile",   # Facade._reconcile
    "Gui.sketch_surface",           # LiveAgentSession._dispatch
    # Loaded before PySide6, but first named inside a command; read from
    # source once here, by PySide's own hook, instead.
    "Sketcher",                     # cad.handlers (sketch operations)
    "dataclasses",                  # cfd.handlers.refresh_* after every edit
    # Gui.commands.session registers every handler family the first time a
    # document needs a Facade, and the first Save (checkpoint, preview
    # snapshot) is what asks: 37 imports inside saveCopy, 9.2 s on the GUI
    # thread once under CPU load (autosave stall audit, fix round 4).
    "foamcad.cfd", "foamcad.cfd.domain", "foamcad.cfd.handlers",
    "foamcad.cfd.broadphase", "foamcad.cfd.internal",
    "foamcad.direct", "foamcad.direct.handlers", "foamcad.direct.stack",
    "foamcad.direct.selection",
    "foamcad.naming", "foamcad.naming.handlers",
    "foamcad.param", "foamcad.param.formula", "foamcad.param.handlers",
    "foamcad.param.lineage", "foamcad.param.registry",
    "foamcad.prep", "foamcad.prep.diagnose", "foamcad.prep.handlers",
    "foamcad.prep.import_record", "foamcad.prep.surface_quality", "foamcad.prep.policy",
    "foamcad.publish", "foamcad.publish.handlers", "foamcad.publish.patches",
    "foamcad.publication", "foamcad.publication.manifest",
    "foamcad.facade.history", "foamcad.facade.batch",
    "foamcad.cad.curves", "foamcad.cad.network", "foamcad.cad.blend", "foamcad.cad.sew",
    "foamcad.cad.match", "foamcad.cad.reference_image", "foamcad.cad.surface_edit",
    "foamcad.cad.surface_create", "foamcad.cad.surface_rework", "foamcad.cad.surface_fit",
    "foamcad.cad.symmetric",
)

_PACKAGES = ("foamcad", "Gui")


def _feature_table(modules=None):
    """PySide's per-module feature table, or None when PySide6 has not loaded it."""
    loaded = sys.modules if modules is None else modules
    feature = loaded.get("shibokensupport.feature") or loaded.get("PySide6.support.feature")
    table = getattr(feature, "pyside_feature_dict", None)
    return table if isinstance(table, dict) else None


def foamcad_module_names(root: str) -> list[str]:
    """Dotted names of every module in the FoamCAD packages under *root*."""
    names = []
    for package in _PACKAGES:
        top = os.path.join(root, package)
        for folder, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            prefix = os.path.relpath(folder, root).replace(os.sep, ".")
            for file in files:
                if file.endswith(".py"):
                    stem = file[:-3]
                    names.append(prefix if stem == "__init__" else f"{prefix}.{stem}")
    return names


def mark_foamcad_modules(root: str | None = None, modules=None) -> int:
    """Spare FoamCAD modules PySide's import-time source scan; returns how many were entered."""
    table = _feature_table(modules)
    if table is None:
        return 0
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    added = 0
    for name in foamcad_module_names(root):
        if name not in table:
            table[name] = 0
            added += 1
    return added


#: PySide's own modules keep whatever PySide enters for them.
_PYSIDE_OWN = ("PySide6", "shiboken6", "shibokensupport", "__feature__", "signature_bootstrap")


class FeatureTableMarker:
    """``sys.meta_path`` entry that enters each module name in PySide's feature table as it is first found (BUG-4411).

    BUG-114 enters the FoamCAD packages; every other module (Draft, Part, Sketcher, the standard library...) was
    still read whole from source by PySide's hook the first time it was imported after PySide6, on the GUI thread
    (the ERE-3 start-up block hang-3408/31900: ``feature_imported -> _mod_uses_pyside -> inspect.getsource ->
    tokenize.open``, a file open per module next to the one the import itself made). Entering the name before the
    module loads spares that read; the value is 0 for the reason ``mark_foamcad_modules`` gives. It finds nothing
    itself (returns None), so the import goes on to the real finders unchanged."""

    def __init__(self, modules=None):
        self._modules = modules

    def find_spec(self, name, path=None, target=None):
        table = _feature_table(self._modules)
        if table is not None and name not in table and not name.startswith(_PYSIDE_OWN):
            table[name] = 0
        return None


def mark_every_import(modules=None, meta_path=None) -> int:
    """Enter every loaded module now and every later import as it is found (BUG-4411); returns how many now."""
    table = _feature_table(modules)
    if table is None:
        return 0
    loaded = sys.modules if modules is None else modules
    added = 0
    for name in list(loaded):
        if name not in table and not name.startswith(_PYSIDE_OWN):
            table[name] = 0
            added += 1
    finders = sys.meta_path if meta_path is None else meta_path
    if not any(isinstance(finder, FeatureTableMarker) for finder in finders):
        finders.insert(0, FeatureTableMarker(modules))
    return added


def warm_agent_path() -> list[str]:
    """Import the live agent command path's modules now; returns the ones that failed.

    Through ``builtins.__import__``, which is PySide's hook, so a module that
    still lacks a feature-table entry gets it here rather than in a command.
    """
    failed = []
    for name in AGENT_PATH_MODULES:
        try:
            __import__(name, fromlist=["__name__"])
        except Exception:  # noqa: BLE001 - the command imports it again and reports
            failed.append(name)
    return failed


#: Imported by the GUI thread the first time a document is shown or an assembly is opened; each cost 0.6-1.4 s
#: there (11.5 s on a cold build): ``pivy.coin`` by the first scene-graph query, ``JointObject`` (the native
#: Assembly module) by ``repair_joint_views`` when a document is activated (BUG-369, stall monitor record).
#: BUG-2566: the first sketch edit (Create Sketch) imports the Show package's TempoVis, its scene details and
#: Sketcher's Profiles inside setEdit: 426 ms for that turn against 176 ms once they are loaded (live probe, b7).
#: BUG-2645: what a tool session first imports inside its turns (PERF r11 audit-hook log, b8): the warmer's priming
#: copy, the first commit and landing, and the first Create Enclosure card (templates, unit overrides, pick
#: anchors). Each is a small pure module, but its first import reads files on the GUI thread: the first EnclosureBox
#: open took 3750.5 ms (r11 p1) and 5150.7 ms (r10 h3) in FileLoader.get_data on a 97-99 % busy disk, 82-310 ms
#: once they are loaded.
#: BUG-4495/BUG-4497: the first open's after-open note (result_text -> facade.messages: 46 regexes, 173 ms) and the
#: Proxy of a Draft-array feature (fused_array -> draftobjects.array: 425-531 ms inside its object's restore slice).
FIRST_USE_MODULES = ("pivy.coin", "JointObject", "Show.mTempoVis", "Show.SceneDetails.Camera",
                     "Show.SceneDetails.ClipPlane", "Show.SceneDetails.VProperty", "Show.SceneDetails.Workbench",
                     "Profiles",
                     "foamcad.replica.sliced_snapshot", "Gui.model_state", "foamcad.facade.footprint",
                     "foamcad.agent.macro", "Gui.viewprovider", "foamcad.cfd.enclosure_templates",
                     "Gui.unit_override", "foamcad.cad.pick_anchor",
                     "Gui.result_text", "foamcad.facade.messages", "foamcad.cad.fused_array")


def warm_first_use(modules=FIRST_USE_MODULES, schedule=None, start_ms: int = 1500, gap_ms: int = 300) -> None:
    """Import *modules* one per idle timer slice after startup, so the first use finds them loaded (BUG-369).

    The imports happen on the GUI thread either way; here they are cut into separate slices while the user is
    not interacting yet, instead of landing inside the first document open or the first 3D query. A module that
    fails to import is skipped; its first real use reports the error itself.
    """
    if schedule is None:
        from PySide import QtCore  # noqa: PLC0415

        def schedule(delay_ms, function):
            QtCore.QTimer.singleShot(delay_ms, function)

    pending = list(modules)

    def step():
        if not pending:
            return
        name = pending.pop(0)
        try:
            __import__(name)
        except Exception:  # noqa: BLE001 - the first use imports it again and reports
            pass
        if pending:
            schedule(gap_ms, step)

    schedule(start_ms, step)


#: BUG-4485: the first Part feature of a session builds the material manager (Part::Feature::copyMaterial ->
#: MaterialManager::defaultMaterial -> initManagers scans and parses every material and model library): 183-409 ms
#: inside the first "create" slice of the first open. Built here once start-up is idle instead.
MATERIALS_WARM_MS = 2000


def warm_material_manager() -> None:
    """Build the material and model managers now, so the first open's first Part feature finds them built."""
    try:
        import Materials  # noqa: PLC0415

        Materials.MaterialManager()
    except Exception:  # noqa: BLE001 - the first Part feature builds them itself
        pass


__all__ = ["AGENT_PATH_MODULES", "FIRST_USE_MODULES", "MATERIALS_WARM_MS", "FeatureTableMarker",
           "foamcad_module_names", "mark_every_import", "mark_foamcad_modules", "warm_agent_path", "warm_first_use",
           "warm_material_manager"]
