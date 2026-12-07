# SPDX-License-Identifier: LGPL-2.1-or-later
"""Prove that every corpus case has an authoring script that emits it.

A certification golden is only worth something if it can be regenerated from
construction arithmetic, because that is what shows it was not copied from the
implementation it is meant to judge. A case that no script emits has no such
provenance: it is a number of unknown origin sitting in a file named
`expected/truth.json`, and it will be believed.

This has already cost the programme real work. Twenty-five orphan cases were
found by hand and quarantined, then six more in `corpus/publish` that the first
sweep missed because that check happened to word its skip message differently.
Both times the orphans were found by grepping for prose. Prose is not a
mechanism.

WHY THE OBVIOUS TEST DOES NOT WORK
----------------------------------
"Run the authoring script three times and check the corpus is unchanged" is the
test that suggests itself, and it is worthless: a script that does nothing at
all passes it perfectly. That is not hypothetical. `corpus/semantic/authoring/
author_cases.py` guards its entry with `if __name__ == "__main__"`, and
`foamcadcmd` runs a script as a module named after the file -- so invoked that
way it silently authors nothing, and three runs produce three identical
corpora. The mistake is invisible in exactly the direction that matters.

WHAT THIS DOES INSTEAD
----------------------
It watches the writes. Each authoring script runs in a subprocess whose file
writes are recorded, so "which script emits which case" is OBSERVED rather than
inferred from a filename or a grep. A case nothing wrote is an orphan; a script
that wrote nothing is dead, and is reported too, because that is the failure
mode above.

Nothing is deleted and no verdict is passed on the cases themselves. This
reports provenance; deciding what to do about a case that lacks it is a
judgement about coverage, and belongs to whoever is making that call.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

#: Recording preamble. It replaces the write paths BEFORE the target script is
#: read, then execs the script as `__main__` so a `if __name__ == "__main__"`
#: guard fires -- the whole point being to run the script the way its author
#: meant it to run, not the way a particular launcher happens to name it.
_RECORDER = r'''
import builtins, io, json, os, runpy, sys
from pathlib import Path

_WRITES = set()
_LOG = os.environ["FOAMCAD_PROVENANCE_LOG"]


def _note(path, mode=""):
    try:
        if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
            _WRITES.add(str(Path(path).resolve()))
    except Exception:
        pass


_real_open, _real_io_open = builtins.open, io.open


def _open(file, mode="r", *a, **k):
    _note(file, mode)
    return _real_open(file, mode, *a, **k)


def _io_open(file, mode="r", *a, **k):
    _note(file, mode)
    return _real_io_open(file, mode, *a, **k)


builtins.open, io.open = _open, _io_open

for _name in ("write_text", "write_bytes"):
    _orig = getattr(Path, _name)

    def _make(orig):
        def _wrapped(self, *a, **k):
            _WRITES.add(str(self.resolve()))
            return orig(self, *a, **k)
        return _wrapped

    setattr(Path, _name, _make(_orig))

# The target arrives by environment, NOT by argv position.
#
# The two interpreters number argv differently: `python recorder.py target.py`
# puts the target at argv[1], while `FoamCADCmd.exe recorder.py target.py` puts
# the EXE at argv[0] and the recorder at argv[1], so the target is at argv[2].
# Reading argv[1] therefore made the recorder re-exec itself under FoamCADCmd.
# The inner pass did the real work and wrote its log; the outer pass then
# overwrote that log with its own empty write-set -- so every kernel-requiring
# script reported writing nothing, and 55 perfectly well-authored cases were
# reported as orphans. A provenance tool that manufactures orphans is worse
# than no provenance tool, because it costs exactly the attention it exists to
# direct.
_target = os.environ["FOAMCAD_PROVENANCE_TARGET"]
sys.argv = [_target]
try:
    runpy.run_path(_target, run_name="__main__")
except SystemExit:
    pass
finally:
    Path(_LOG).write_text(json.dumps(sorted(_WRITES)), encoding="utf-8")
'''


def find_authoring_scripts(corpus_root: Path) -> list[Path]:
    return sorted(
        path for path in corpus_root.rglob("authoring/*.py")
        if path.name != "__init__.py" and "_quarantine" not in path.parts
    )


def find_cases(corpus_root: Path) -> list[Path]:
    return sorted(
        path.parent.parent for path in corpus_root.rglob("expected/truth.json")
        if "_quarantine" not in path.parts
    )


def needs_kernel(script: Path) -> bool:
    """Whether the script imports the CAD kernel and so needs FoamCADCmd."""
    text = script.read_text(encoding="utf-8", errors="replace")
    return any(
        marker in text
        for marker in ("import FoamApp", "import Part", "from FoamCAD", "import Mesh")
    )


def _kernel_env(foamcadcmd: Path) -> dict:
    """The environment FoamCADCmd needs to start at all.

    Launched with a bare inherited PATH it dies with 0xC0000135
    (STATUS_DLL_NOT_FOUND) before executing a line, having printed nothing. The
    first version of this tool did exactly that and reported 55 well-authored
    cases as orphans -- the failure was total and completely silent, which is
    the shape this whole file exists to catch. `run_checks` already solves it,
    so its solution is reused rather than reimplemented and left to drift.
    """
    # The pixi environment is found by SEARCHING UPWARD rather than by counting
    # directories. Counting is how the first attempt failed twice over: the
    # helper was named `find_pixi_env`, not `find_pixi`, so the import raised
    # and the fallback ran -- and the fallback's fixed `.parent.parent.parent`
    # landed on `build/` instead of the repository root. Two guesses, both
    # silent, both producing the same 0xC0000135.
    sys.path.insert(0, str(_HERE))
    try:
        from run_checks import build_env, find_pixi_env  # noqa: PLC0415
    except Exception:
        build_env = find_pixi_env = None

    pixi = None
    for parent in [foamcadcmd, *foamcadcmd.parents]:
        candidate = parent / ".pixi" / "envs" / "default"
        if candidate.is_dir():
            pixi = candidate
            break

    if build_env is not None:
        return build_env(pixi, foamcadcmd)

    env = dict(os.environ)
    parts = [str(foamcadcmd.parent)]
    if pixi is not None:
        parts.append(str(pixi / "Library" / "bin"))
    env["PATH"] = os.pathsep.join(parts + [env.get("PATH", "")])
    return env


def run_script(script: Path, *, foamcadcmd: Path | None, timeout: int = 900) -> dict:
    """Run one authoring script and return the set of files it wrote."""
    handle, log_path = tempfile.mkstemp(suffix=".json", prefix="prov_")
    os.close(handle)
    runner = Path(tempfile.mkdtemp(prefix="provrun_")) / "recorder.py"
    runner.write_text(_RECORDER, encoding="utf-8")

    kernel = needs_kernel(script)
    if kernel and foamcadcmd is None:
        return {"script": str(script), "ran": False, "writes": [],
                "reason": "needs the kernel but no FoamCADCmd was given"}

    executable = [str(foamcadcmd)] if kernel else [sys.executable]
    environment = dict(_kernel_env(foamcadcmd) if kernel else os.environ,
                       FOAMCAD_PROVENANCE_LOG=log_path,
                       FOAMCAD_PROVENANCE_TARGET=str(script))
    try:
        completed = subprocess.run(
            executable + [str(runner)],
            capture_output=True, text=True, timeout=timeout,
            env=environment, cwd=str(script.parent),
        )
        returncode = completed.returncode
        tail = (completed.stdout or "")[-400:]
    except subprocess.TimeoutExpired:
        returncode, tail = -1, "timed out"

    try:
        writes = json.loads(Path(log_path).read_text(encoding="utf-8"))
    except Exception:
        writes = []
    finally:
        Path(log_path).unlink(missing_ok=True)

    return {"script": str(script), "ran": True, "returncode": returncode,
            "writes": writes, "output_tail": tail}


def audit(corpus_root: Path, foamcadcmd: Path | None) -> dict:
    scripts = find_authoring_scripts(corpus_root)
    cases = find_cases(corpus_root)

    emitted: dict[str, list[str]] = {}
    results = []
    for script in scripts:
        result = run_script(script, foamcadcmd=foamcadcmd)
        results.append(result)
        for written in result["writes"]:
            emitted.setdefault(written, []).append(script.name)

    orphans, covered = [], []
    for case in cases:
        truth = str((case / "expected" / "truth.json").resolve())
        (covered if truth in emitted else orphans).append(
            str(case.relative_to(corpus_root)).replace(os.sep, "/")
        )

    # A module another authoring script IMPORTS is a library, and a library
    # that writes nothing is behaving correctly. `corpus/perf/authoring/
    # generate.py` is the case in point: it exists to be imported from a
    # FoamCAD runtime and says so in its first line. Reporting it as dead would
    # train the reader to ignore this warning, which costs the warning its
    # entire value -- and the warning is the one that catches the real failure,
    # a script that silently authors nothing.
    # Two ways to be a library: something here imports you, or you have no
    # entry point at all. The second catches `generate.py`, whose importer
    # lives outside corpus/ -- so scanning only these scripts for the import
    # would still have called it dead.
    libraries = set()
    for script in scripts:
        text = script.read_text(encoding="utf-8", errors="replace")
        if "def main(" not in text and "__name__" not in text:
            libraries.add(script.name)
        for other in scripts:
            stem = other.stem
            if other != script and (f"import {stem}" in text or f"from {stem} " in text):
                libraries.add(other.name)

    dead = [
        Path(r["script"]).name for r in results
        if r.get("ran")
        and Path(r["script"]).name not in libraries
        and not any(str(corpus_root).lower() in w.lower() for w in r["writes"])
    ]
    return {
        "format": "foamcad.corpus-provenance", "version": 1,
        "corpus_root": str(corpus_root),
        "scripts": len(scripts), "cases": len(cases),
        "cases_with_provenance": len(covered), "orphans": sorted(orphans),
        "scripts_that_emitted_nothing": sorted(dead),
        "script_results": [
            {k: v for k, v in r.items() if k != "writes"} | {"write_count": len(r["writes"])}
            for r in results
        ],
    }


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", default=None, help="corpus root (default: discovered)")
    parser.add_argument("--foamcadcmd", default=None, help="FoamCADCmd for kernel scripts")
    parser.add_argument("--json", default=None, help="write the report here")
    args = parser.parse_args(argv)

    corpus_root = Path(args.corpus).resolve() if args.corpus else (
        _HERE.parent.parent.parent.parent / "corpus"
    )
    if not corpus_root.is_dir():
        print(f"  [FAIL] corpus root not found: {corpus_root}")
        return 1

    foamcadcmd = Path(args.foamcadcmd).resolve() if args.foamcadcmd else None
    report = audit(corpus_root, foamcadcmd)

    print("=" * 72)
    print("FoamCAD corpus provenance audit")
    print(f"corpus : {report['corpus_root']}")
    print("=" * 72)
    print(f"  [INFO] {report['scripts']} authoring script(s), {report['cases']} case(s)")
    print(f"  [INFO] {report['cases_with_provenance']}/{report['cases']} cases have an emitter")

    for name in report["scripts_that_emitted_nothing"]:
        # Reported loudly and separately: a script that emits nothing is how
        # "three identical runs" turns into false assurance.
        print(f"  [FAIL] {name} wrote nothing into the corpus")
    for case in report["orphans"]:
        print(f"  [FAIL] no authoring script emits {case}")

    if not report["orphans"] and not report["scripts_that_emitted_nothing"]:
        print("  [PASS] every corpus case has a script that demonstrably emits it")

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                                   encoding="utf-8")
        print(f"\nreport written: {args.json}")

    return 1 if (report["orphans"] or report["scripts_that_emitted_nothing"]) else 0


if __name__ in ("__main__", "corpus_provenance"):
    _code = main()
    if __name__ == "__main__":
        sys.exit(_code)
