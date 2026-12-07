# SPDX-License-Identifier: LGPL-2.1-or-later
"""RG5 nightly GUI/headless parity orchestrator (closure plan Phase 3 action 5).

Phase 3's remaining actions are 5 ("Add parity execution to nightly CI") and 6
("Close RG5 with an ADR"). This module is action 5. It is *not* action 6, and
nothing here writes CLOSED: it produces dated, provenance-stamped evidence and
says plainly whether that evidence supports closure.

## The bug this design exists to make impossible

`Test/rg5_parity_check.py` writes `corpus/parity/evidence/record-<env>.json` and
compares against whichever record for the *other* environment happens to be on
disk. That is correct for an interactive operator running both halves in one
sitting and catastrophic for a scheduled job: a GUI record from last week pairs
silently with tonight's headless record, and every difference caused by the
intervening commits is reported as a contract divergence. This exact stale
pairing produced **67 phantom divergences** in an earlier run — an entire
review cycle spent on differences that were real between two revisions and
meaningless between two environments.

So the cycle here begins by *deleting* every `record-*.json` before anything
runs. Not renaming, not comparing timestamps, not warning: deleting. A
comparison can then only ever pair records this cycle produced, because no
other record exists to pair with. The orchestrator additionally re-checks, from
the record contents rather than the harness's console output, that both halves
report the same build revision — a second, independent lock on the same door.

## One cycle

    1. clear   corpus/parity/evidence/record-*.json          (stale-proofing)
    2. headless  FoamCADCmd Test/rg5_parity_check.py         -> record-headless
    3. gui       real self-closing Qt session, same script   -> record-gui
    4. headless  again; now both records exist, so the harness performs the
                 paired comparison it could not perform in step 2
    5. write   build/release/rg5-nightly/rg5-nightly-<stamp>.json + latest.json

Step 4 is a re-run rather than a comparison done here on purpose: the harness
owns the comparison semantics (normalized semantic digest, artifact kinds,
status), and a second implementation of that logic in this file would be a
second thing to keep correct. This module verifies the *pairing preconditions*
and records the outcome; the harness judges parity.

## Scheduling

`--register` installs a Windows Task Scheduler daily job through `schtasks`;
`--unregister` removes it; `--show-task` prints the exact command line without
touching the scheduler, so the argument construction can be reviewed (and unit
tested) without a privileged side effect.

Usage:
    python Distribution/nightly_parity.py --run
    python Distribution/nightly_parity.py --run --skip-gui      # honest partial
    python Distribution/nightly_parity.py --show-task
    python Distribution/nightly_parity.py --register --at 02:30
    python Distribution/nightly_parity.py --unregister
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence


def _bootstrap() -> None:
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


_bootstrap()

from foamcad.release.model import ReleaseDataError, atomic_json, load_json  # noqa: E402
from run_checks import build_env, find_foamcadcmd, find_pixi_env, repo_root  # noqa: E402
from provenance import BuildProvenance, ProvenanceError  # noqa: E402
from gui_evidence import GuiEvidenceError, run_gui_session  # noqa: E402

FORMAT = "foamcad.rg5-nightly"
VERSION = 1

#: The harness under orchestration, relative to the FoamCAD module root.
PARITY_SCRIPT = Path("Test") / "rg5_parity_check.py"

#: Where the harness keeps its per-environment records.
EVIDENCE_RELATIVE = Path("corpus") / "parity" / "evidence"
RECORD_GLOB = "record-*.json"

#: Where nightly evidence lands.
OUTPUT_RELATIVE = Path("build") / "release" / "rg5-nightly"

DEFAULT_TASK_NAME = "FoamCAD-RG5-Nightly-Parity"
DEFAULT_TASK_TIME = "02:30"

_TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class NightlyError(ReleaseDataError):
    """The nightly parity cycle could not be run or configured."""


# --------------------------------------------------------------------------
# stale-record hygiene


def clear_stale_records(evidence_dir: Path) -> tuple[str, ...]:
    """Delete every ``record-*.json`` under *evidence_dir*; return what went.

    The single most important function in this module. See the module docstring:
    a parity comparison that can reach a record from another run or another
    revision is not a parity comparison, and no amount of downstream checking
    recovers the distinction once the pairing has happened.

    Returns the names removed so the cycle's evidence can show that the
    clearing occurred — an unobservable safety step is one that eventually gets
    optimized away.
    """
    evidence_dir = Path(evidence_dir)
    removed: list[str] = []
    if not evidence_dir.is_dir():
        return ()
    for path in sorted(evidence_dir.glob(RECORD_GLOB)):
        if not path.is_file():
            continue
        try:
            path.unlink()
        except OSError as exc:
            raise NightlyError(
                f"could not remove the stale parity record {path}: {exc}; "
                "refusing to run a cycle that could pair it with fresh evidence"
            ) from exc
        removed.append(path.name)
    return tuple(removed)


def read_records(evidence_dir: Path) -> dict:
    """Load the per-environment records this cycle produced, keyed by environment."""
    result: dict[str, dict] = {}
    for path in sorted(Path(evidence_dir).glob(RECORD_GLOB)):
        try:
            record = load_json(path)
        except ReleaseDataError:
            continue
        environment = str(record.get("environment", "")) or path.stem
        result[environment] = record
    return result


def pairing_findings(records: dict) -> tuple[str, ...]:
    """Preconditions for a *meaningful* comparison, checked from the records.

    Independent of whatever the harness printed. Each finding names a way the
    pairing could be invalid even though two files exist.
    """
    findings: list[str] = []
    for environment in ("headless", "gui"):
        if environment not in records:
            findings.append(f"no {environment} record was produced by this cycle")
    if len(records) < 2:
        return tuple(findings)

    revisions = {
        environment: str(record.get("runtime", {}).get("build_revision", ""))
        for environment, record in records.items()
    }
    if len(set(revisions.values())) > 1:
        findings.append(
            "the two halves ran different binaries: "
            + ", ".join(f"{env}={rev or '<unset>'}" for env, rev in sorted(revisions.items()))
        )
    lengths = {
        environment: len(record.get("outcomes", []))
        for environment, record in records.items()
    }
    if len(set(lengths.values())) > 1:
        findings.append(
            "the two halves ran different corpus lengths: "
            + ", ".join(f"{env}={count}" for env, count in sorted(lengths.items()))
        )
    exercised = {
        environment: set(record.get("exercised", []))
        for environment, record in records.items()
    }
    if len({frozenset(item) for item in exercised.values()}) > 1:
        only = sorted(set().union(*exercised.values()) - set().intersection(*exercised.values()))
        findings.append(f"the two halves exercised different operations: {only[:12]}")
    digests = {
        environment: str(record.get("semantic_digest", ""))
        for environment, record in records.items()
    }
    if len(set(digests.values())) > 1:
        findings.append(
            "semantic digests differ between environments: "
            + ", ".join(f"{env}={value[:12] or '<empty>'}" for env, value in sorted(digests.items()))
        )
    return tuple(findings)


# --------------------------------------------------------------------------
# legs


@dataclass
class LegResult:
    """One execution of one half of the cycle."""

    name: str
    ok: bool
    returncode: "int | None" = None
    timed_out: bool = False
    passes: int = 0
    failures: int = 0
    comparison_performed: bool = False
    reason: str = ""
    output_tail: str = ""
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "ok": self.ok,
            "returncode": self.returncode,
            "timed_out": self.timed_out,
            "passes": self.passes,
            "failures": self.failures,
            "comparison_performed": self.comparison_performed,
            "reason": self.reason,
            "output_tail": self.output_tail,
            "detail": self.detail,
        }


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join((text or "").splitlines()[-lines:])


def run_headless_leg(
    root: Path, script: Path, *, name: str, timeout: int = 900
) -> LegResult:
    """Run the parity harness under FoamCADCmd.

    Judged by the harness's own ``[FAIL]`` accounting, matching run_checks'
    policy: ``foamcadcmd`` runs a script as a non-``__main__`` module and
    swallows ``sys.exit``, so a return code alone cannot tell a clean pass from
    a crash.
    """
    cmd = find_foamcadcmd(root)
    if cmd is None:
        return LegResult(name=name, ok=False, reason="FoamCADCmd was not found; set FOAMCAD_CMD_EXE")
    env = build_env(find_pixi_env(root), cmd)
    try:
        proc = subprocess.run(
            [str(cmd), str(script)],
            capture_output=True, text=True, env=env, timeout=timeout, cwd=str(root),
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        code, timed_out = proc.returncode, False
    except subprocess.TimeoutExpired as exc:
        raw_out = exc.stdout or b""
        raw_err = exc.stderr or b""
        output = "\n".join(
            item.decode("utf-8", "replace") if isinstance(item, bytes) else str(item)
            for item in (raw_out, raw_err)
        )
        code, timed_out = None, True

    failures = output.count("[FAIL]")
    passes = output.count("[PASS]")
    comparison = "[comparison]" in output
    ok = (not timed_out) and code == 0 and failures == 0 and passes > 0
    reason = ""
    if timed_out:
        reason = f"the headless half exceeded {timeout}s"
    elif not ok:
        reason = f"returncode={code}, {failures} [FAIL] marker(s), {passes} [PASS] marker(s)"
    return LegResult(
        name=name, ok=ok, returncode=code, timed_out=timed_out,
        passes=passes, failures=failures, comparison_performed=comparison,
        reason=reason, output_tail=_tail(output), detail={"binary": str(cmd)},
    )


def run_gui_leg(root: Path, script: Path, *, timeout: int = 1200, settle_ms: int = 2500) -> LegResult:
    """Run the same harness inside a real, self-closing Qt session."""
    try:
        result = run_gui_session(root, [script], timeout=timeout, settle_ms=settle_ms)
    except GuiEvidenceError as exc:
        return LegResult(name="gui", ok=False, reason=str(exc))
    return LegResult(
        name="gui",
        ok=result.ok,
        returncode=result.returncode,
        timed_out=result.timed_out,
        passes=result.passes,
        failures=result.failures,
        reason=result.reason,
        output_tail=result.stdout_tail,
        detail={
            "binary": result.foamcad,
            "qt_version": result.session.get("qt_version", ""),
            "gui_up": bool(result.session.get("gui_up")),
            "build_revision": result.session.get("build_revision", ""),
        },
    )


# --------------------------------------------------------------------------
# the cycle


def run_cycle(
    root: Path,
    *,
    timeout: int = 900,
    gui_timeout: int = 1200,
    skip_gui: bool = False,
    output_dir: "Path | None" = None,
    stamp: "str | None" = None,
) -> dict:
    """Execute one complete nightly parity cycle and return its evidence document."""
    root = Path(root).resolve()
    module = root / "src" / "Mod" / "FoamCAD"
    script = module / PARITY_SCRIPT
    if not script.is_file():
        raise NightlyError(f"the parity harness was not found at {script}")
    evidence_dir = root / EVIDENCE_RELATIVE
    output_dir = Path(output_dir) if output_dir else (root / OUTPUT_RELATIVE)
    stamp = stamp or time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    started = time.time()

    print("=" * 72)
    print("FoamCAD RG5 nightly parity cycle")
    print(f"  root     : {root}")
    print(f"  harness  : {script}")
    print(f"  records  : {evidence_dir}")
    print(f"  stamp    : {stamp}")
    print("=" * 72)

    # (a) stale-proofing, first and unconditionally.
    removed = clear_stale_records(evidence_dir)
    print(f"\n[1] cleared {len(removed)} stale parity record(s): {list(removed) or 'none'}")

    legs: list[LegResult] = []

    # (b) headless half.
    print("\n[2] headless half (FoamCADCmd)")
    first = run_headless_leg(root, script, name="headless-collect", timeout=timeout)
    legs.append(first)
    print(f"  [{'PASS' if first.ok else 'FAIL'}] {first.passes} pass / {first.failures} fail"
          + (f"  ({first.reason})" if first.reason else ""))

    # (c) GUI half, in a real Qt session.
    if skip_gui:
        gui = LegResult(name="gui", ok=False, reason="skipped by --skip-gui; the cycle is incomplete")
        print("\n[3] GUI half: SKIPPED (--skip-gui); parity remains UNMEASURED")
    else:
        print("\n[3] GUI half (real Qt session)")
        gui = run_gui_leg(root, script, timeout=gui_timeout)
        print(f"  [{'PASS' if gui.ok else 'FAIL'}] {gui.passes} pass / {gui.failures} fail"
              + (f"  ({gui.reason})" if gui.reason else ""))
    legs.append(gui)

    # (d) headless again -- both records now exist, so the harness compares.
    print("\n[4] headless half again (performs the paired comparison)")
    second = run_headless_leg(root, script, name="headless-compare", timeout=timeout)
    legs.append(second)
    print(f"  [{'PASS' if second.ok else 'FAIL'}] {second.passes} pass / {second.failures} fail"
          f"  comparison_performed={second.comparison_performed}"
          + (f"  ({second.reason})" if second.reason else ""))

    records = read_records(evidence_dir)
    findings = list(pairing_findings(records))
    if not second.comparison_performed and not skip_gui:
        findings.append(
            "the final headless run did not perform a paired comparison "
            "(no counterpart record was visible to it)"
        )

    legs_ok = all(leg.ok for leg in legs)
    complete = (not skip_gui) and len(records) >= 2
    parity_ok = legs_ok and complete and not findings

    # (e) provenance-stamped, dated evidence.
    try:
        record = BuildProvenance.capture(root, profile="standard", production=False)
        provenance = record.to_dict()
    except ProvenanceError as exc:
        provenance = {"error": str(exc)}
        findings.append(f"build provenance could not be captured: {exc}")
        parity_ok = False

    document = {
        "format": FORMAT,
        "version": VERSION,
        "stamp": stamp,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_seconds": round(time.time() - started, 3),
        "root": str(root),
        "harness": str(script),
        "evidence_dir": str(evidence_dir),
        "stale_records_cleared": list(removed),
        "legs": [leg.to_dict() for leg in legs],
        "environments_recorded": sorted(records),
        "record_summary": {
            environment: {
                "outcomes": len(item.get("outcomes", [])),
                "exercised": len(item.get("exercised", [])),
                "semantic_digest": item.get("semantic_digest", ""),
                "build_revision": item.get("runtime", {}).get("build_revision", ""),
                "recorded_at": item.get("recorded_at", ""),
            }
            for environment, item in sorted(records.items())
        },
        "findings": findings,
        "gui_skipped": bool(skip_gui),
        "complete": complete,
        "parity_ok": parity_ok,
        # RG5 closes through an ADR (Phase 3 action 6), never through a run.
        # This field states what the evidence supports, and no more.
        "gate": "RG5",
        "gate_status": "SUPPORTED_BY_THIS_RUN" if parity_ok else "OPEN",
        "gate_note": (
            "One green nightly cycle is evidence toward RG5, not its closure: "
            "closure requires the ADR of Phase 3 action 6 against a committed, "
            "clean revision."
        ),
        "provenance": provenance,
    }

    dated = Path(output_dir) / f"rg5-nightly-{stamp}.json"
    atomic_json(dated, document)
    atomic_json(Path(output_dir) / "latest.json", document)

    print("\n" + "=" * 72)
    print(f"legs: {sum(1 for leg in legs if leg.ok)}/{len(legs)} ok; "
          f"records: {sorted(records) or 'none'}")
    if findings:
        print("findings:")
        for item in findings:
            print(f"  - {item}")
    print(f"CYCLE: {'PASS' if parity_ok else 'FAIL/INCOMPLETE'} (RG5 remains {document['gate_status']})")
    print(f"evidence written: {dated}")
    print("=" * 72)
    return document


# --------------------------------------------------------------------------
# Windows Task Scheduler


def task_command(root: Path, *, python: "str | None" = None, extra: Sequence[str] = ()) -> str:
    """The command line the scheduled task runs, quoted for ``schtasks /TR``.

    ``schtasks`` takes the whole command as one argument and re-parses it, so
    every path is quoted here even when it currently contains no space: a task
    registered from ``C:\\src`` that breaks after a move to ``C:\\my src`` fails
    at 02:30 with nobody watching.
    """
    script = Path(root) / "src" / "Mod" / "FoamCAD" / "Distribution" / "nightly_parity.py"
    interpreter = python or sys.executable
    parts = [f'"{interpreter}"', f'"{script}"', "--run", "--root", f'"{Path(root)}"', *extra]
    return " ".join(parts)


def schtasks_create_args(
    root: Path,
    *,
    task_name: str = DEFAULT_TASK_NAME,
    at: str = DEFAULT_TASK_TIME,
    python: "str | None" = None,
    extra: Sequence[str] = (),
) -> list[str]:
    """Argument vector for registering the daily job (no side effects here).

    Split out from :func:`register` precisely so it can be asserted in a unit
    test without a scheduler write. ``/RL LIMITED`` is deliberate: a parity run
    needs no elevation, and a nightly job that runs elevated is a standing
    privilege nobody reviews.
    """
    if not _TIME.fullmatch(at):
        raise NightlyError(f"--at must be HH:MM in 24-hour form, got {at!r}")
    if not task_name.strip():
        raise NightlyError("task name must not be empty")
    return [
        "schtasks", "/Create",
        "/TN", task_name,
        "/TR", task_command(root, python=python, extra=extra),
        "/SC", "DAILY",
        "/ST", at,
        "/RL", "LIMITED",
        "/F",
    ]


def schtasks_delete_args(*, task_name: str = DEFAULT_TASK_NAME) -> list[str]:
    if not task_name.strip():
        raise NightlyError("task name must not be empty")
    return ["schtasks", "/Delete", "/TN", task_name, "/F"]


def schtasks_query_args(*, task_name: str = DEFAULT_TASK_NAME) -> list[str]:
    return ["schtasks", "/Query", "/TN", task_name, "/V", "/FO", "LIST"]


def _schtasks(args: Sequence[str]) -> tuple[int, str]:
    if os.name != "nt":
        raise NightlyError(
            "Task Scheduler registration is Windows-only; on other platforms "
            "schedule the --run command with the host's own scheduler"
        )
    try:
        proc = subprocess.run(list(args), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise NightlyError(f"could not invoke schtasks: {exc}") from exc
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def register(root: Path, *, task_name: str = DEFAULT_TASK_NAME, at: str = DEFAULT_TASK_TIME,
             python: "str | None" = None, extra: Sequence[str] = ()) -> int:
    args = schtasks_create_args(root, task_name=task_name, at=at, python=python, extra=extra)
    print("registering the nightly parity task:")
    print(f"  {' '.join(args)}")
    code, output = _schtasks(args)
    print(output or "(no output)")
    if code != 0:
        print(f"ERROR: schtasks returned {code}; the task was NOT registered", file=sys.stderr)
    return code


def unregister(*, task_name: str = DEFAULT_TASK_NAME) -> int:
    args = schtasks_delete_args(task_name=task_name)
    print(f"removing the nightly parity task:\n  {' '.join(args)}")
    code, output = _schtasks(args)
    print(output or "(no output)")
    return code


# --------------------------------------------------------------------------
# CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nightly_parity.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--root", help="source root (default: discovered upward)")
    parser.add_argument("--run", action="store_true", help="execute one parity cycle")
    parser.add_argument("--skip-gui", action="store_true",
                        help="run the headless half only; the cycle reports INCOMPLETE")
    parser.add_argument("--timeout", type=int, default=900, help="per headless leg (s)")
    parser.add_argument("--gui-timeout", type=int, default=1200, help="GUI session (s)")
    parser.add_argument("--output-dir", type=Path, help="override build/release/rg5-nightly")
    parser.add_argument("--register", action="store_true", help="install the daily Task Scheduler job")
    parser.add_argument("--unregister", action="store_true", help="remove the daily Task Scheduler job")
    parser.add_argument("--show-task", action="store_true",
                        help="print the schtasks arguments without touching the scheduler")
    parser.add_argument("--task-name", default=DEFAULT_TASK_NAME)
    parser.add_argument("--at", default=DEFAULT_TASK_TIME, help="daily start time, HH:MM")
    parser.add_argument("--python", help="interpreter for the scheduled task (default: this one)")
    return parser


def main(argv: "Sequence[str] | None" = None) -> int:
    args = build_parser().parse_args(argv)

    root = Path(args.root).resolve() if args.root else repo_root(Path(__file__).resolve())
    if root is None:
        print("ERROR: could not locate the source root (corpus/ + src/).", file=sys.stderr)
        return 2

    try:
        if args.show_task:
            print(" ".join(schtasks_create_args(
                root, task_name=args.task_name, at=args.at, python=args.python,
                extra=("--skip-gui",) if args.skip_gui else (),
            )))
            print(" ".join(schtasks_delete_args(task_name=args.task_name)))
            return 0
        if args.unregister:
            return 0 if unregister(task_name=args.task_name) == 0 else 1
        if args.register:
            return 0 if register(
                root, task_name=args.task_name, at=args.at, python=args.python,
                extra=("--skip-gui",) if args.skip_gui else (),
            ) == 0 else 1
        if not args.run:
            build_parser().print_help()
            return 0
        document = run_cycle(
            root,
            timeout=args.timeout,
            gui_timeout=args.gui_timeout,
            skip_gui=args.skip_gui,
            output_dir=args.output_dir,
        )
        return 0 if document["parity_ok"] else 1
    except NightlyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
