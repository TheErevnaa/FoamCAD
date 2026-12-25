# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2453: stand-in modules (FoamApp, FoamGui, Part, PySide ...) only while one test module imports and runs.

`unittest discover` imports every test module before it runs any test, so a stub put into sys.modules at import
stays for the whole run and hides the real module, or another test's richer stub, from every other module.

    _STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp")})
    with _STUBS:                      # the product module under test imports against the stub
        from Gui import ribbon
    setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

Like ``sys.modules.setdefault``, a name that is already loaded when the module imports (the real module under
FoamCADCmd) is used as it is. A name this object did put in then is its own again whenever it runs: whatever an
earlier test left under that name is set aside and put back by ``remove``.
``remove`` takes out exactly the names ``install`` added, and also every product module (a file under
foamcad/, Gui/ or Host/, whatever name it was imported by) loaded meanwhile that holds one of these stubs as a
global, or a module, class or function of a module dropped so: the next test module must import its own copy,
not one bound to a stub that is gone. ``install`` puts
those copies back, so this module's tests (and its ``mock.patch("Gui.x.y")`` targets) see the same modules they
imported.
"""
import importlib.machinery
import os
import sys
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRODUCT = tuple(os.path.normcase(os.path.join(_ROOT, d)) + os.sep for d in ("foamcad", "Gui", "Host"))


def _is_product(module):
    path = getattr(module, "__file__", None)
    return bool(path) and os.path.normcase(os.path.abspath(path)).startswith(PRODUCT)


def _module_of(value):
    """The module a class or function was defined in (None for anything else)."""
    if isinstance(value, type) or callable(value) and hasattr(value, "__code__"):
        return getattr(value, "__module__", None)
    return None


class ModuleStubs:
    def __init__(self, stubs):
        self.stubs = dict(stubs)
        self._ours = {}       # product modules bound to a stub, kept out of sys.modules between runs
        self._added = {}      # name -> module this object put into sys.modules
        self._parents = {}    # (parent name, attribute) -> (parent module, previous value or _MISSING)
        self._before = set()
        self._owned = None    # stub names that were not loaded at the first install (the import)
        self._displaced = {}  # name -> what was in sys.modules when install put this object's module there

    def install(self):
        self._before = set(sys.modules)
        if self._owned is None:
            self._owned = {name for name in self.stubs if name not in sys.modules}
        owned = [(name, module) for name, module in self.stubs.items() if name in self._owned]
        for name, module in owned + sorted(self._ours.items(), key=lambda item: item[0]):
            current = sys.modules.get(name, _MISSING)
            if current is module:
                continue
            if current is not _MISSING:
                # Left by a test that ran earlier: these tests patch sys.modules["FoamGui"] and their product
                # modules hold this object's stub, so it is this one while they run.
                self._displaced[name] = current
            sys.modules[name] = module
            self._added[name] = module
            if name in self._ours:
                self._attach(name, module)
        return self

    def remove(self):
        # Bound to a stub, or (to a fixed point) to a module or an object of a module dropped here: solid_options
        # holds options_host's FieldError, and a fresh options_host next to a stale solid_options makes two
        # FieldError classes that `except` / assertRaises cannot tell apart.
        # The copies kept from an earlier `with` count too (they leave sys.modules below): solid_options, imported
        # in a second `with` against the options_host of the first, stayed behind alone (PLAN-037).
        gone = {id(m) for m in (*self.stubs.values(), *self._ours.values())}
        names = set(self._ours)
        fresh = [n for n in set(sys.modules) - self._before
                 if n not in self.stubs and sys.modules.get(n) is not None and _is_product(sys.modules[n])]
        grew = True
        while grew:
            grew = False
            for name in fresh:
                if name not in names and any(id(v) in gone or _module_of(v) in names
                                             for v in list(vars(sys.modules[name]).values())):
                    names.add(name)
                    gone.add(id(sys.modules[name]))
                    grew = True
        for name in sorted(names - set(self._ours)):
            module = sys.modules[name]
            self._ours[name] = module
            self._added[name] = module
            self._attach(name, module, record_only=True)
        for name, module in self._added.items():
            if sys.modules.get(name) is module:
                del sys.modules[name]
        self._added = {}
        for name, previous in self._displaced.items():
            sys.modules.setdefault(name, previous)
        self._displaced = {}
        for (_parent, attr), (holder, previous) in self._parents.items():
            # BUG-4514: on the module the attribute was set on. Looked up by name here, after the names above were
            # put back, a package this object had swapped in (Gui) is already the other one again, which then kept
            # a submodule bound to these stubs as an attribute (``from Gui import x`` reads it without importing),
            # and whether it did depended on the set order of the names, i.e. on PYTHONHASHSEED.
            if previous is _MISSING:
                if attr in vars(holder):
                    delattr(holder, attr)
            else:
                setattr(holder, attr, previous)
        self._parents = {}

    def _attach(self, name, module, record_only=False):
        parent, _, attr = name.rpartition(".")
        holder = sys.modules.get(parent) if parent else None
        if holder is None or (parent, attr) in self._parents:
            return
        current = vars(holder).get(attr, _MISSING)
        if record_only:
            # imported just now: the attribute is ours; what was there before the import is unknown, so none
            self._parents[(parent, attr)] = (holder, _MISSING if current is module else current)
            return
        self._parents[(parent, attr)] = (holder, current)
        setattr(holder, attr, module)

    def __enter__(self):
        return self.install()

    def __exit__(self, *exc):
        self.remove()


_MISSING = object()


def _extension(module):
    """A compiled module (Part, Materials, _PartDesign ...): its init runs again if it is imported a second time."""
    loader = getattr(getattr(module, "__spec__", None), "loader", None)
    return isinstance(loader, importlib.machinery.ExtensionFileLoader)


class _ModulePatch(mock._patch_dict):
    """``mock.patch.dict(sys.modules, ...)`` that keeps the compiled modules first imported while it was active.

    BUG-2590: patch.dict puts back the whole old dict, so it also drops every module imported meanwhile. For a
    product module bound to a stand-in that is the point; for a compiled module it is not: under FoamCADCmd the
    next import of Part runs its native init again and PartDesign's Body then refuses a PartDesign::Plane
    ("Body: object is not allowed"). Those stay; everything else is restored exactly as patch.dict does.
    BUG-4958: a Qt resource module (Draft_rc) stays too. Qt keeps plain pointers into its bytes, so once the module
    is dropped and collected, the next resource Qt opens ends the process (access violation in Qt6Core).
    A dropped module is taken off its package too (BUG-4982): ``from foamcad.cad import assembly_scale`` read it from
    there without importing, next to a fresh ``assembly_export``, and a test that patched the one missed the other.
    """

    def _unpatch_dict(self):
        loaded = dict(sys.modules)
        super()._unpatch_dict()
        for name, module in loaded.items():
            if name not in sys.modules and (_extension(module) or "qt_resource_data" in getattr(module, "__dict__", ())):
                sys.modules[name] = module
        for name, module in loaded.items():
            now = sys.modules.get(name)
            parent, _, attr = name.rpartition(".")
            holder = sys.modules.get(parent) if parent else None
            if now is module or holder is None or getattr(holder, "__dict__", {}).get(attr) is not module:
                continue
            if now is None:
                delattr(holder, attr)
            else:
                setattr(holder, attr, now)

    def decorate_class(self, klass):
        for attr in dir(klass):
            value = getattr(klass, attr)
            if attr.startswith(mock.patch.TEST_PREFIX) and callable(value):
                setattr(klass, attr, type(self)(self.in_dict, self.values, self.clear)(value))
        return klass


def patch_modules(values=(), clear=False, **kwargs):
    """Use in place of ``mock.patch.dict(sys.modules, values, ...)`` (Test/test_test_hygiene enforces it)."""
    return _ModulePatch(sys.modules, values, clear, **kwargs)
