# SPDX-License-Identifier: LGPL-2.1-or-later
"""Resolve a real CPython interpreter from inside an embedded host.

A check that spawns a helper process — the stdio MCP server, a worker host —
reaches for ``sys.executable``. Under the CPython unit lane that is correct.
Under ``FoamCADCmd`` it is not: ``sys.executable`` is ``FoamCADCmd.exe``, whose
argument parser owns ``-c`` as ``--console`` and rejects everything after it.
The spawned process therefore dies on its own usage message before reading a
single byte of stdin, and the client blocks until its read timeout with nothing
to report but ``queue.Empty``, whose ``str()`` is the empty string. The failure
presents as "the MCP server hangs" when the server was never started.

``sys.base_prefix`` stays truthful in an embedded host — it names the Python
installation the host embedded, not the host binary — so the interpreter that
belongs to this very build sits beside it.
"""
import sys
from pathlib import Path


def python_interpreter() -> str:
    """Return a path to an executable CPython, never the embedding host.

    Prefers ``sys.executable`` when it really is a Python, so the unit lane and
    any ordinary CPython caller keep the interpreter they were launched with.
    """
    executable = Path(sys.executable) if sys.executable else None
    if executable is not None and executable.stem.lower().startswith("python"):
        return str(executable)
    names = ("python.exe", "python") if sys.platform == "win32" else ("python3", "python")
    for prefix in (sys.base_prefix, sys.prefix, sys.base_exec_prefix, sys.exec_prefix):
        if not prefix:
            continue
        root = Path(prefix)
        for directory in (root, root / "bin", root / "Scripts"):
            for name in names:
                candidate = directory / name
                if candidate.is_file():
                    return str(candidate)
    raise RuntimeError(
        "no CPython interpreter beside sys.base_prefix; "
        f"sys.executable={sys.executable!r} base_prefix={sys.base_prefix!r}"
    )
