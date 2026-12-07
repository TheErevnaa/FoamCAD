# SPDX-License-Identifier: LGPL-2.1-or-later

# FoamCAD legacy names.
#
# This is the only file in the tree that may spell the names FoamCAD inherited
# from its upstream project. It maps them onto the FoamCAD names, so macros,
# scripts and stored settings written before the rename keep working:
#
#   import FreeCAD       -> FoamApp
#   import FreeCADGui    -> FoamGui
#   import freecad.<x>   -> foamext.<x>
#   Base.FreeCADError    -> Base.FoamCADError   (and FreeCADAbort)
#   QtStyle "FreeCAD"    -> "FoamCAD"           (saved preference value)
#
# It runs once at start-up, before FoamAppInit.py, and is embedded into
# FoamCADApp (see src/App/CMakeLists.txt). Nothing else may keep an old name
# for compatibility.

import importlib
import importlib.abc
import importlib.machinery
import sys

import FoamApp

_LEGACY_MODULES = {
    "FreeCAD": "FoamApp",
    "FreeCADGui": "FoamGui",
    "freecad": "foamext",
}


class _AliasLoader(importlib.abc.Loader):
    """Hand out the already-imported FoamCAD module under its old name."""

    def __init__(self, target):
        self._target = target
        self._saved = None

    def create_module(self, spec):
        module = importlib.import_module(self._target)
        self._saved = getattr(module, "__spec__", None)
        return module

    def exec_module(self, module):
        # the import machinery stamps the alias spec onto the module; put the real one back
        module.__spec__ = self._saved


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        head, _, rest = fullname.partition(".")
        real_head = _LEGACY_MODULES.get(head)
        if real_head is None:
            return None
        if rest and head != "freecad":
            # FreeCAD.Base and friends are attributes of the module, not importable files
            return None
        real_name = real_head + ("." + rest if rest else "")
        return importlib.machinery.ModuleSpec(
            fullname, _AliasLoader(real_name), is_package=(fullname == "freecad")
        )


def _install_module_aliases():
    if not any(isinstance(f, _AliasFinder) for f in sys.meta_path):
        # first, so the path finder never loads a second copy of a submodule
        # (freecad.x) from the shared package folder
        sys.meta_path.insert(0, _AliasFinder())
    # FoamApp is already imported, so give it its old name right away
    sys.modules.setdefault("FreeCAD", FoamApp)


def _install_exception_aliases():
    base = FoamApp.Base
    for old, new in (("FreeCADError", "FoamCADError"), ("FreeCADAbort", "FoamCADAbort")):
        if hasattr(base, new) and not hasattr(base, old):
            setattr(base, old, getattr(base, new))


_STYLE_GROUP = "User parameter:BaseApp/Preferences/MainWindow"
_OLD_STYLE = "FreeCAD"
_NEW_STYLE = "FoamCAD"


class _StyleNameObserver:
    """Preference packs written before the rename set QtStyle to the old name."""

    def onChange(self, group, reason):
        if reason == "QtStyle" and group.GetString("QtStyle") == _OLD_STYLE:
            group.SetString("QtStyle", _NEW_STYLE)


_style_observer = _StyleNameObserver()


def _install_style_migration():
    group = FoamApp.ParamGet(_STYLE_GROUP)
    if group.GetString("QtStyle") == _OLD_STYLE:
        group.SetString("QtStyle", _NEW_STYLE)
    group.Attach(_style_observer)


# Boolean preferences whose key spelled the old name: (group, old key, new key).
_RENAMED_BOOL_PREFS = (
    ("User parameter:BaseApp/Preferences/Mod/Arch",
     "IfcExportFreeCADProperties", "IfcExportFoamCADProperties"),
    ("User parameter:BaseApp/Preferences/Mod/Arch",
     "IfcImportFreeCADProperties", "IfcImportFoamCADProperties"),
    ("User parameter:BaseApp/Preferences/Mod/Start",
     "ShowOnlyFCStd", "ShowOnlyFoamCADFiles"),
)


def _install_pref_migration():
    """Carry a saved old-key setting over to its new key once."""
    for path, old, new in _RENAMED_BOOL_PREFS:
        group = FoamApp.ParamGet(path)
        names = group.GetBools()
        if old in names and new not in names:
            group.SetBool(new, group.GetBool(old))


_install_module_aliases()
_install_exception_aliases()
_install_style_migration()
_install_pref_migration()
