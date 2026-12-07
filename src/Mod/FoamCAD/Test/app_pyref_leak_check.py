# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2475: FoamApp functions the q19 cycle calls must leave no Python object behind.

App/ApplicationPy.cpp leaked a reference to every value string of FoamApp.ConfigDump() (~46 strings
per call) and to every key of FoamApp.listDocuments() (one per open document per call). gc cannot see
such objects; each one lands in a pymalloc arena made during the cycle's transient peak and keeps that
1 MiB arena committed, which is how q19's private bytes grew ~4 MiB per cycle.

Measured with sys.getallocatedblocks() after gc over 200 calls each; bar: under 0.5 block per call.

Second cause: CPython's type attribute cache keeps a reference to each attribute name it looks up. Names that
C++ builds (PyObject_GetAttrString, PropertiesList entries) are new strings on every call, so the cache kept
~60 of them per q19 cycle, and they pinned the arenas. App::Application::closeDocument now clears that cache
(PyType_ClearCache). Check: a name built at run time and looked up on a Python type is released by a
closeDocument.
Run with FoamCADCmd (run_checks.py).
"""
import gc
import sys

import FoamApp

N = 200
_failures = []


def per_call(fn):
    for _ in range(5):
        fn()
    gc.collect()
    before = sys.getallocatedblocks()
    for _ in range(N):
        fn()
    gc.collect()
    return (sys.getallocatedblocks() - before) / N


def check(name, value):
    ok = value < 0.5
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {value:+.2f} Python blocks per call (bar 0.5)", flush=True)
    if not ok:
        _failures.append(name)


doc = FoamApp.newDocument("PyrefLeak")
try:
    check("FoamApp.ConfigDump()", per_call(lambda: FoamApp.ConfigDump().get("OCC_VERSION")))
    check("FoamApp.listDocuments() with one document", per_call(lambda: list(FoamApp.listDocuments())))
    holder = doc.addObject("App::FeaturePython", "IntSet")
    holder.addProperty("App::PropertyIntegerSet", "Values")
    holder.Values = list(range(1000, 1010))
    # App/PropertyStandard.cpp: PropertyIntegerSet::getPyObject leaked every element (PySet_Add does not steal)
    check("reading a 10-element App::PropertyIntegerSet", per_call(lambda: holder.Values))
finally:
    FoamApp.closeDocument(doc.Name)


class _Probe:
    pass


name = "".join(["Place", "ment"])  # built at run time: not interned, like a name C++ makes
base = sys.getrefcount(name)
getattr(_Probe(), name, None)
cached = sys.getrefcount(name) - base
FoamApp.closeDocument(FoamApp.newDocument("PyrefLeakCache").Name)
kept = sys.getrefcount(name) - base
ok = kept == 0
print(f"  [{'PASS' if ok else 'FAIL'}] closeDocument releases attribute names the type cache holds: "
      f"{cached} reference(s) after the lookup, {kept} after closeDocument (bar 0)", flush=True)
if not ok:
    _failures.append("type cache")
print(f"app_pyref_leak: {4 - len(_failures)} passed, {len(_failures)} failed", flush=True)
if _failures:
    sys.exit(1)
