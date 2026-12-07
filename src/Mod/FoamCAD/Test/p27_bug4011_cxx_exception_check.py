# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4011: a non-Python C++ exception in a PyCXX method must surface as a Python exception.

PyCXX's method and slot handlers caught only Py::BaseException. A Base::Exception or
std::exception thrown inside a PyCXX method unwound through the interpreter's C frames
(the BUG-3911 mechanism). The handlers now end with catch( ... ) ->
Py::setPythonErrorFromCxxException(), and Base installs a hook that maps Base::Exception
to its own Python type (as PY_CATCH does).

Trigger: ParameterGrpPy (a Py::PythonExtension, so the ExtensionOldType varargs handler)
``CopyTo`` has no catch of its own. A source subgroup renamed to "/" makes
ParameterGrp::insertTo call GetGroup("/"), which throws Base::ValueError("Empty group name").
Before the fix that C++ exception left the PyCFunction; after it, Python sees ValueError and
the interpreter keeps working.

Needs the C++ build (FreeCADBase + every module, as PyCXX headers changed).
Judged by [PASS]/[FAIL] lines.  Run:  FoamCADCmd Test/p27_bug4011_cxx_exception_check.py
"""

from __future__ import annotations

import sys

import FoamApp  # noqa: E402

_ROOT = "User parameter:BaseApp"
_GROUP = "FoamCADBug4011Check"
_failures: list = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


def _copy_once(src, dst):
    """Return the exception CopyTo raised (None when it returned)."""
    try:
        src.CopyTo(dst)
    except Exception as exc:  # noqa: BLE001 - the type is what is checked
        return exc
    return None


def scenario():
    base = FoamApp.ParamGet(_ROOT + "/" + _GROUP)
    src = base.GetGroup("src")
    dst = base.GetGroup("dst")
    src.GetGroup("child").SetInt("value", 7)
    check(src.RenameGroup("child", "/") is True, "a subgroup can be renamed to '/' (the trigger)")

    for attempt in (1, 2):
        exc = _copy_once(src, dst)
        check(isinstance(exc, ValueError),
              f"attempt {attempt}: CopyTo raises a Python ValueError, got {type(exc).__name__}: {exc}")
        check("Empty group name" in str(exc), f"attempt {attempt}: the Base::ValueError message is kept")
        check(sys.exc_info() == (None, None, None), f"attempt {attempt}: no exception is left pending")

    # The interpreter is still usable: plain Python, a PyCXX object, and a PyObjectBase call.
    check(sum(range(5)) == 10, "plain Python runs after the failure")
    check(sorted(src.GetGroups()) == ["/"], "a further PyCXX method call works")
    dst.SetString("probe", "ok")
    check(dst.GetString("probe") == "ok", "PyCXX set/get round-trip works")
    vec = FoamApp.Vector(1, 2, 3) + FoamApp.Vector(1, 1, 1)
    check((vec.x, vec.y, vec.z) == (2, 3, 4), "a PyObjectBase type works")
    try:
        int("x")
    except ValueError:
        check(True, "an ordinary Python exception is raised and caught normally")


def finish() -> int:
    print("")
    print("BUG-4011 CXX EXCEPTION CHECK: %s" % (
        "ALL CHECKS PASSED" if not _failures else "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


def main() -> int:
    try:
        scenario()
    finally:
        FoamApp.ParamGet(_ROOT).RemGroup(_GROUP)
    return finish()


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    try:
        _code = main()
    except Exception:  # noqa: BLE001 - a crash is a failed check, with its traceback
        import traceback
        traceback.print_exc()
        check(False, "p27_bug4011_cxx_exception_check ran to the end")
        _code = finish()
    sys.stdout.flush()
    sys.exit(_code)
