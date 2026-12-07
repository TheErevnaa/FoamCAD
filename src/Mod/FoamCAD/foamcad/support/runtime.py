# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reading the running process, for diagnostics (FC1 / WP-A5).

The App-side glue between FoamCAD and `diagnostics`. It lives here rather than
in `Init.py` for a mechanical reason: FoamCAD execs `Init.py` with separate
globals and locals, so a function defined there cannot see anything else
defined there, and a closure written there does not work. `Init.py` therefore
calls one function with plain values, and every closure is built here where
Python's scoping behaves normally.

Nothing in this module imports FoamCAD. The caller passes `FoamApp.ConfigDump()`
in as a plain dict, which keeps the layering rule (`Test/test_layering.py`) and
lets the whole thing be tested on a bare interpreter.
"""

from __future__ import annotations

import os
import platform
import sys

from .diagnostics import Environment, Library, make_excepthook

#: Libraries worth naming in a report, and the FoamCAD config key holding the
#: version the binary was *built* against. This list is short on purpose: it is
#: the set whose runtime/build disagreement has actually broken this
#: distribution, not an inventory.
TRACKED: tuple[tuple[str, str], ...] = (
    ("PySide6", "PYSIDE_VERSION"),
    ("Qt", "QT_VERSION"),
    ("Python", "PYTHON_VERSION"),
)


def _module_version(module) -> str:
    for attribute in ("__version__", "version"):
        value = getattr(module, attribute, None)
        if isinstance(value, str):
            return value
    return ""


def _module_location(module) -> str:
    path = getattr(module, "__file__", None)
    return os.path.dirname(path) if path else ""


def probe_libraries(config: dict, modules=None) -> tuple[Library, ...]:
    """Report what actually loaded -- without loading anything.

    Reads `sys.modules`; never imports. Importing PySide6 to discover which
    PySide6 would load is self-defeating (the answer becomes "the one this
    function just imported") and, from `Init.py`, actively harmful: that file
    runs on every console startup and must not drag Qt in.

    A library that has not been imported is reported with its build version and
    an empty runtime, which reads as "not loaded" rather than as agreement.
    """
    loaded = sys.modules if modules is None else modules
    found: list[Library] = []

    for name, config_key in TRACKED:
        build = str(config.get(config_key, "") or "")

        if name == "Python":
            found.append(
                Library(
                    name="Python",
                    runtime_version=platform.python_version(),
                    build_version=build,
                    location=os.path.dirname(sys.executable or ""),
                )
            )
            continue

        if name == "Qt":
            core = loaded.get("PySide6.QtCore")
            runtime = ""
            if core is not None:
                probe = getattr(core, "qVersion", None)
                if callable(probe):
                    try:
                        runtime = str(probe())
                    except Exception:  # noqa: BLE001 - a probe must not crash a crash
                        runtime = ""
            found.append(
                Library(name="Qt", runtime_version=runtime, build_version=build)
            )
            continue

        module = loaded.get(name)
        if module is None:
            found.append(Library(name=name, build_version=build))
            continue
        found.append(
            Library(
                name=name,
                runtime_version=_module_version(module),
                build_version=build,
                location=_module_location(module),
            )
        )

    return tuple(found)


def default_install_roots(extra=()) -> tuple[str, ...]:
    """Every directory that legitimately belongs to this installation.

    The caller supplies FoamCAD's home (where the executable lives). This adds
    the Python prefix and the site-packages directory underneath it, because
    that is where a bundled PySide6 actually sits -- and in a build tree it is
    nowhere near the binary. Omitting them reports the bundled library as
    foreign on every developer run.

    Deduplicated but order-preserving, so a report reads in the order a human
    would check.
    """
    candidates = list(extra) + [sys.prefix, sys.exec_prefix]
    try:
        import sysconfig  # noqa: PLC0415 - stdlib, cheap, only used here

        candidates.append(sysconfig.get_paths().get("purelib") or "")
    except Exception:  # noqa: BLE001 - a missing path is not a crash
        pass

    seen: set[str] = set()
    roots: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        key = os.path.normcase(os.path.normpath(candidate))
        if key in seen:
            continue
        seen.add(key)
        roots.append(candidate)
    return tuple(roots)


def build_environment(
    config: dict,
    *,
    install_roots=(),
    user_dir: str = "",
    log_file: str = "",
    profile: str = "",
    mode: str = "",
    notes=(),
) -> Environment:
    """Assemble a report from FoamCAD's config and the running process."""
    version = ".".join(
        str(config.get(key, "") or "")
        for key in ("BuildVersionMajor", "BuildVersionMinor", "BuildVersionPoint")
    )
    suffix = str(config.get("BuildVersionSuffix", "") or "")
    return Environment(
        product=str(config.get("ExeName", "FoamCAD") or "FoamCAD"),
        version=f"{version}{('-' + suffix) if suffix else ''}",
        build_revision=str(config.get("BuildRevision", "") or ""),
        build_date=str(config.get("BuildRevisionDate", "") or ""),
        python=platform.python_version(),
        platform=platform.platform(),
        executable=sys.executable or "",
        install_roots=default_install_roots(install_roots),
        user_dir=user_dir,
        log_file=log_file,
        profile=profile,
        mode=mode,
        libraries=probe_libraries(config),
        path_entries=tuple(sys.path),
        notes=tuple(notes),
    )


def install_excepthook(
    config: dict,
    directory: str,
    *,
    install_roots=(),
    user_dir: str = "",
    log_file: str = "",
    profile: str = "",
    mode: str = "",
    announce=None,
    hooks=None,
    clock=None,
) -> None:
    """Install the crash reporter, chaining whatever was there before.

    Idempotent: FoamCAD may exec `Init.py` more than once in a session, and a
    reporter that chained to itself would write one report per re-exec and
    recurse. The marker is on the hook object rather than in a module global
    because the module can be reimported while `sys.excepthook` survives.
    """
    import datetime  # noqa: PLC0415 - only needed to stamp a report

    holder = sys if hooks is None else hooks
    previous = getattr(holder, "excepthook", None)
    if previous is None:
        return
    if getattr(previous, "__foamcad_crash_reporter__", False):
        return  # already installed; do not chain to ourselves

    hook = make_excepthook(
        lambda: build_environment(
            config,
            install_roots=install_roots,
            user_dir=user_dir,
            log_file=log_file,
            profile=profile,
            mode=mode,
        ),
        directory,
        chain=previous,
        clock=clock
        or (lambda: datetime.datetime.now().strftime("%Y-%m-%dT%H-%M-%S")),
        announce=announce,
    )
    hook.__foamcad_crash_reporter__ = True
    holder.excepthook = hook
