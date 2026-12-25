# SPDX-License-Identifier: LGPL-2.1-or-later
"""Spare imported modules PySide's whole-source scan (BUG-114, BUG-4411; ``Gui.import_warmup`` has the account).

BUG-4908: here and installed by ``Init.py``, because the stock workbenches' ``InitGui.py`` run before FoamCAD's: PySide
read the 39 MB ``Arch_rc.py`` and the 27 MB ``Draft_rc.py`` from source at every start. No Qt and nothing of the GUI."""

from __future__ import annotations

import sys


def _feature_table(modules=None):
    """PySide's per-module feature table, or None when PySide6 has not loaded it."""
    loaded = sys.modules if modules is None else modules
    feature = loaded.get("shibokensupport.feature") or loaded.get("PySide6.support.feature")
    table = getattr(feature, "pyside_feature_dict", None)
    return table if isinstance(table, dict) else None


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


def install_marker(modules=None, meta_path=None) -> bool:
    """Put one ``FeatureTableMarker`` first on ``sys.meta_path``; False when it was there. It marks nothing until
    PySide has a feature table."""
    finders = sys.meta_path if meta_path is None else meta_path
    if any(isinstance(finder, FeatureTableMarker) for finder in finders):
        return False
    finders.insert(0, FeatureTableMarker(modules))
    return True
