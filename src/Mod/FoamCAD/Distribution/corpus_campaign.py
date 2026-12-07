# SPDX-License-Identifier: LGPL-2.1-or-later
"""Execute and attest the complete FoamCAD certification corpus three times."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, clean_environment, digest_file, digest_value,
        load_json, run_command, summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, clean_environment, digest_file, digest_value,
        load_json, run_command, summarize_failures,
    )


class CorpusCampaignError(RuntimeError):
    pass


MINIMUM_REPETITIONS = 3
REQUIRED_CHECKS = frozenset({
    "assembly_corpus_check.py", "cad_corpus_check.py", "cfd_corpus_check.py",
    "complex_corpus_check.py", "direct_corpus_check.py", "doc_corpus_check.py",
    "param_corpus_check.py", "prep_corpus_check.py", "publish_corpus_check.py",
    "semantic_corpus_check.py", "unit_corpus_check.py",
})


def _temporary_root_outside_repositories(root: Path, campaign_name: str, pid: int) -> Path:
    """Return a campaign temp root outside every enclosing Git repository."""
    repositories = [
        candidate for candidate in (root, *root.parents)
        if (candidate / ".git").exists()
    ]
    boundary = repositories[-1] if repositories else root
    parent = boundary.parent
    if parent == boundary:
        raise CorpusCampaignError(
            f"cannot place isolated temporary files outside repository {boundary}"
        )
    return parent / ".foamcad-release-temp" / f"{campaign_name}-{pid}"


@dataclass(frozen=True)
class CheckObservation:
    check: str
    passes: int
    fails: int
    returncode: int
    timed_out: bool
    ok: bool


@dataclass(frozen=True)
class Repetition:
    index: int
    evidence: str
    evidence_sha256: str
    foamcadcmd: str
    foamcadcmd_sha256: str
    revision: str
    branch: str
    dirty: bool
    check_count: int
    unit_summary: str
    observations_sha256: str
    overall_ok: bool
    command_returncode: int | None
    command_timed_out: bool
    wall_time_s: float
    failures: tuple[str, ...]
    checks: tuple[CheckObservation, ...]


def _normalise_unit_summary(value: object) -> str:
    text = str(value or "")
    match = re.search(r"Ran\s+(\d+)\s+tests", text)
    return f"Ran {match.group(1)} tests" if match else text.strip()


def _parse_evidence(path: Path, index: int, command_result=None) -> Repetition:
    value = load_json(path)
    failures = []
    if value.get("overall_ok") is not True:
        failures.append("consolidated evidence overall_ok is not true")
    checks_value = value.get("checks")
    if not isinstance(checks_value, list):
        raise CorpusCampaignError(f"checks must be an array: {path}")
    checks = []
    names = set()
    for position, item in enumerate(checks_value):
        if not isinstance(item, dict):
            failures.append(f"check {position} is not an object")
            continue
        name = str(item.get("check", ""))
        if not name or name in names:
            failures.append(f"missing or duplicate check name: {name!r}")
            continue
        names.add(name)
        observation = CheckObservation(
            name, int(item.get("passes", 0)), int(item.get("fails", 0)),
            int(item.get("returncode", -1)), bool(item.get("timed_out", False)),
            bool(item.get("ok", False)),
        )
        if not observation.ok or observation.fails or observation.returncode or observation.timed_out:
            failures.append(f"{name} did not pass cleanly")
        checks.append(observation)
    missing = REQUIRED_CHECKS - names
    if missing:
        failures.append(f"required corpus checks missing: {sorted(missing)}")
    if value.get("checks_total") != len(checks_value):
        failures.append("checks_total disagrees with checks array")
    if value.get("checks_passed") != sum(item.ok for item in checks):
        failures.append("checks_passed disagrees with check observations")
    units = value.get("units")
    if not isinstance(units, dict) or units.get("ok") is not True or units.get("returncode") != 0:
        failures.append("unit suite did not pass cleanly")
    foamcadcmd = Path(str(value.get("foamcadcmd", ""))).resolve()
    if not foamcadcmd.is_file():
        failures.append(f"FoamCADCmd recorded by evidence is missing: {foamcadcmd}")
        foamcadcmd_sha = ""
    else:
        foamcadcmd_sha = digest_file(foamcadcmd)
    provenance = value.get("provenance") if isinstance(value.get("provenance"), dict) else {}
    revision = str(provenance.get("source_revision", ""))
    branch = str(provenance.get("branch", ""))
    dirty = provenance.get("dirty") is True
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", revision):
        failures.append("source revision is missing or invalid")
    command_returncode = command_result.returncode if command_result else None
    command_timed_out = command_result.timed_out if command_result else False
    wall_time_s = (
        (command_result.finished_ns - command_result.started_ns) / 1_000_000_000
        if command_result else 0.0
    )
    if command_result and not command_result.ok:
        failures.append(
            f"runner command failed: returncode={command_result.returncode}, timeout={command_result.timed_out}"
        )
    observation_value = [asdict(item) for item in sorted(checks, key=lambda item: item.check)]
    return Repetition(
        index, str(path.resolve()), digest_file(path), str(foamcadcmd), foamcadcmd_sha,
        revision.lower(), branch, dirty, len(checks),
        _normalise_unit_summary(units.get("summary") if isinstance(units, dict) else ""),
        digest_value(observation_value), not failures, command_returncode,
        command_timed_out, wall_time_s, tuple(summarize_failures(failures)), tuple(checks),
    )


def _runner_command(python: Path, runner: Path, evidence: Path, timeout_s: int) -> list[str]:
    return [
        str(python), str(runner), "--timeout", str(timeout_s), "--json", str(evidence)
    ]


def run_campaign(
    *, root: str | Path, output: str | Path, repetitions: int = MINIMUM_REPETITIONS,
    python: str | Path = sys.executable, runner: str | Path | None = None,
    timeout_s: int = 900, environment: dict[str, str] | None = None,
) -> dict:
    if repetitions < MINIMUM_REPETITIONS or repetitions > 100:
        raise CorpusCampaignError("repetitions must be between 3 and 100")
    root = Path(root).resolve()
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise CorpusCampaignError(f"campaign output must be new or empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    runner = Path(runner or root / "src" / "Mod" / "FoamCAD" / "Distribution" / "run_checks.py").resolve()
    python = Path(python).resolve()
    if not runner.is_file() or not python.is_file():
        raise CorpusCampaignError(f"runner or Python is missing: {runner}, {python}")
    environment = clean_environment(environment)
    # A clean campaign must not inherit the operator's profile, credentials,
    # caches, or Git configuration.  It still needs a valid writable profile:
    # several Windows and FoamCAD APIs fail (or silently consult the host) when
    # USERPROFILE/APPDATA/HOME are simply absent.
    isolated_profile = output / "isolated-profile"
    roaming = isolated_profile / "AppData" / "Roaming"
    local = isolated_profile / "AppData" / "Local"
    # TEMP cannot be below *any enclosing repository*: provenance tests
    # deliberately walk parents.  FoamCAD itself may be nested inside an outer
    # orchestration repository, so merely placing TEMP beside the source root
    # still lets those tests discover the outer revision.
    temporary = _temporary_root_outside_repositories(root, output.name, os.getpid())
    for directory in (isolated_profile, roaming, local, temporary):
        directory.mkdir(parents=True, exist_ok=True)
    environment.update({
        "HOME": str(isolated_profile),
        "USERPROFILE": str(isolated_profile),
        "APPDATA": str(roaming),
        "LOCALAPPDATA": str(local),
        "TEMP": str(temporary),
        "TMP": str(temporary),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        # CI/sandbox accounts may differ from the checkout owner.  Trust only
        # the exact repository whose bytes this campaign is attesting; do not
        # mutate global Git configuration or use the unsafe wildcard form.
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "safe.directory",
        "GIT_CONFIG_VALUE_0": str(root),
    })
    if os.name == "nt":
        environment["HOMEDRIVE"] = isolated_profile.drive
        environment["HOMEPATH"] = str(isolated_profile)[len(isolated_profile.drive):]
    started_ns = time.time_ns()
    results = []
    for index in range(1, repetitions + 1):
        repetition_root = output / f"repetition-{index:03d}"
        repetition_root.mkdir()
        evidence = repetition_root / "release-evidence.json"
        result = run_command(
            _runner_command(python, runner, evidence, timeout_s), cwd=root,
            environment=environment, timeout_s=timeout_s + 60, output_limit=8 * 1024 * 1024,
        )
        command_path = repetition_root / "command.json"
        atomic_json(command_path, asdict(result))
        if not evidence.is_file():
            raise CorpusCampaignError(
                f"repetition {index} produced no evidence; stdout={result.stdout_tail[-1000:]!r}"
            )
        results.append(_parse_evidence(evidence, index, result))
    campaign = assess_repetitions(results, started_ns=started_ns)
    atomic_json(output / "corpus-campaign.json", campaign)
    return campaign


def assess_existing(paths: list[str | Path]) -> dict:
    if len(paths) < MINIMUM_REPETITIONS:
        raise CorpusCampaignError("at least three evidence paths are required")
    results = [_parse_evidence(Path(path).resolve(), index) for index, path in enumerate(paths, 1)]
    return assess_repetitions(results)


def assess_repetitions(results: list[Repetition], *, started_ns: int | None = None) -> dict:
    failures = []
    if len(results) < MINIMUM_REPETITIONS:
        failures.append("fewer than three repetitions were supplied")
    revisions = {item.revision for item in results}
    branches = {item.branch for item in results}
    executables = {item.foamcadcmd_sha256 for item in results}
    observation_digests = {item.observations_sha256 for item in results}
    unit_summaries = {item.unit_summary for item in results}
    check_counts = {item.check_count for item in results}
    if len(revisions) != 1:
        failures.append(f"source revision differs between repetitions: {sorted(revisions)}")
    if len(branches) != 1:
        failures.append(f"branch differs between repetitions: {sorted(branches)}")
    if len(executables) != 1 or "" in executables:
        failures.append("FoamCADCmd bytes differ or are unavailable between repetitions")
    if len(observation_digests) != 1:
        failures.append("check observations differ between repetitions")
    if len(unit_summaries) != 1:
        failures.append("unit-test counts differ between repetitions")
    if len(check_counts) != 1:
        failures.append("check counts differ between repetitions")
    for item in results:
        failures.extend(f"repetition {item.index}: {failure}" for failure in item.failures)
    dirty = any(item.dirty for item in results)
    if dirty:
        failures.append("campaign source provenance is dirty")
    by_check = {}
    for result in results:
        for check in result.checks:
            by_check.setdefault(check.check, []).append(asdict(check))
    flaky = []
    for name, observations in by_check.items():
        identities = {digest_value(item) for item in observations}
        if len(identities) != 1:
            flaky.append(name)
    if flaky:
        failures.append(f"flaky check observations: {sorted(flaky)}")
    started_ns = started_ns or time.time_ns()
    result = {
        "format": "foamcad.corpus-campaign",
        "version": 1,
        "started_ns": started_ns,
        "finished_ns": time.time_ns(),
        "minimum_repetitions": MINIMUM_REPETITIONS,
        "repetitions": [asdict(item) for item in results],
        "check_stability": {
            "required_checks": sorted(REQUIRED_CHECKS),
            "observed_checks": sorted(by_check),
            "flaky_checks": sorted(flaky),
            "observation_sha256": sorted(observation_digests),
        },
        "identity": {
            "source_revision": next(iter(revisions)) if len(revisions) == 1 else "",
            "branch": next(iter(branches)) if len(branches) == 1 else "",
            "foamcadcmd_sha256": next(iter(executables)) if len(executables) == 1 else "",
            "dirty": dirty,
        },
        "summary": {
            "required_repetitions": MINIMUM_REPETITIONS,
            "completed_repetitions": len(results),
            "passed_repetitions": sum(item.overall_ok for item in results),
            "check_count": next(iter(check_counts)) if len(check_counts) == 1 else 0,
            "failure_count": len(failures),
            "wall_time_s": sum(item.wall_time_s for item in results),
        },
        "failures": summarize_failures(failures),
        "status": "pass" if not failures else "fail",
    }
    result["campaign_sha256"] = digest_value({key: value for key, value in result.items() if key not in {"started_ns", "finished_ns"}})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--evidence", type=Path, action="append")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=MINIMUM_REPETITIONS)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)
    if args.run:
        result = run_campaign(
            root=args.root, output=args.output, repetitions=args.repetitions,
            python=args.python, runner=args.runner, timeout_s=args.timeout,
        )
    else:
        result = assess_existing(args.evidence)
        atomic_json(args.output, result)
    print(
        f"corpus campaign: {result['status']} "
        f"({result['summary']['passed_repetitions']}/{result['summary']['completed_repetitions']})"
    )
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
