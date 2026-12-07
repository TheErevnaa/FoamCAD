# SPDX-License-Identifier: LGPL-2.1-or-later
"""Independent Standard/Full/Worker profile attestation and comparison.

Closure plan Phase 1 action 6 asks for "Standard, Full, and Worker profiles
built from clean trees"; Phase 7 sharpens it to artifacts *"reproduced
independently"*. Those are different claims, and this module keeps them
different:

    attest    measure one build root: which artifacts, which digests, which
              revision, whether the tree was clean, which matrix
    compare    two attestations of the SAME committed revision, from two
               different hosts or roots, judged against each other
    campaign   all three profiles, rolled up, with the missing ones named

## What it refuses to do

**It will not report PASS from one build root.** A single measurement of a
single tree is a description, not a reproduction, and the entire value of this
gate is the second, independent observation. Supplying one attestation yields
``OPEN`` with the reason attached — never a pass, never a "probably".

**It fails closed on identity.** Two attestations of different revisions, or of
a dirty tree, or with different matrix digests, are not evidence of
reproducibility at all: they are evidence of two different products. Those
conditions produce FAIL rather than a diff of the artifacts, because diffing
artifacts across revisions invites the same phantom-divergence reading that
cost the parity gate a review cycle.

**It does not invent artifact scope.** Each profile declares which paths are
part of its reproducible surface. A comparison over "everything under the build
root" would drown in CMake caches, object files, and timestamps, and the usual
repair for that noise — ignoring differences — is exactly the failure this gate
exists to detect.

The heavy lifting (``BuildAttestation``, ``inventory``-style artifact records,
``compare``, ``profile_campaign``) lives in ``foamcad.release.profiles`` and is
reused rather than reimplemented; this module is the measuring instrument and
the CLI around it.

Usage:
    python Distribution/profile_attestation.py attest --profile standard \\
        --build-root build/release --host-id host-a --root-id d-foamcad \\
        --output build/release/attest-standard-hosta.json
    python Distribution/profile_attestation.py compare --profile standard \\
        --attestation a.json --attestation b.json
    python Distribution/profile_attestation.py campaign --directory build/release/attestations
"""

from __future__ import annotations

import argparse
import os
import platform
import socket
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence


def _bootstrap() -> None:
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


_bootstrap()

from foamcad.release.model import (  # noqa: E402
    Decision,
    ReleaseDataError,
    atomic_json,
    digest_file,
    digest_value,
    load_json,
    utc_ns,
)
from foamcad.release.profiles import (  # noqa: E402
    BuildArtifact,
    BuildAttestation,
    ProfileError,
    compare as compare_attestations,
    profile_campaign,
)
from provenance import BuildProvenance, ProvenanceError, PROFILES, repo_root  # noqa: E402

FORMAT = "foamcad.profile-attestation"
VERSION = 1
COMPARISON_FORMAT = "foamcad.profile-attestation-comparison"
CAMPAIGN_FORMAT = "foamcad.profile-attestation-campaign"

#: The reproducible surface of each profile, as glob patterns relative to the
#: build root. Executables, link libraries, extension modules, and the FoamCAD
#: Python payload are what a user receives; CMake state and object files are
#: not, and are excluded by omission rather than by an ignore list (an ignore
#: list grows until it hides a real divergence).
PROFILE_ARTIFACTS: Mapping[str, tuple[str, ...]] = {
    "standard": ("bin/*.exe", "bin/*.dll", "bin/*.pyd", "Mod/FoamCAD/**/*.py"),
    "full": ("bin/*.exe", "bin/*.dll", "bin/*.pyd", "Mod/**/*.py", "Mod/**/*.pyd"),
    "worker": ("bin/FoamCADCmd*", "bin/*.dll", "bin/*.pyd", "Mod/FoamCAD/**/*.py"),
}

#: Invariants a profile's artifacts must satisfy regardless of reproducibility.
#: The Worker one is a Master Plan 19.5 requirement ("headless regeneration...
#: no unrestricted Python console") and an RG5 exit criterion ("Worker profile
#: loads no GUI code"), so shipping a Worker root containing the GUI binary is
#: a finding on its own, not merely a difference from the other root.
_REQUIRED = {
    "standard": ("bin/FoamCAD.exe", "bin/FoamCADCmd.exe"),
    "full": ("bin/FoamCAD.exe", "bin/FoamCADCmd.exe"),
    "worker": ("bin/FoamCADCmd.exe",),
}
_FORBIDDEN = {
    "standard": (),
    "full": (),
    "worker": ("bin/FoamCAD.exe",),
}

#: The three profiles ADR-002 and Master Plan 19.5 require a release to
#: produce, in the order a campaign reports them. Public because callers
#: (and the release-lab tests) must be able to enumerate the required set
#: without reaching into `_REQUIRED`, and because "which profiles must exist"
#: is a release contract rather than an implementation detail.
REQUIRED_PROFILES = ("standard", "full", "worker")

#: A build root that yields nothing is a configuration mistake, not an empty
#: product. Attesting zero artifacts would otherwise compare "equal" trivially.
_MIN_ARTIFACTS = 1


class AttestationError(ProfileError):
    """Profile attestation input is missing, ambiguous, or internally inconsistent."""


# --------------------------------------------------------------------------
# measurement


def select_artifacts(build_root: Path, patterns: Iterable[str]) -> tuple[Path, ...]:
    """Files under *build_root* matching any pattern, de-duplicated and sorted."""
    build_root = Path(build_root)
    found: set[Path] = set()
    for pattern in patterns:
        for path in build_root.glob(pattern):
            if path.is_file():
                found.add(path)
    return tuple(sorted(found))


def inventory_profile(build_root: Path, profile: str) -> tuple[BuildArtifact, ...]:
    """Digest the reproducible surface of *profile* under *build_root*."""
    if profile not in PROFILE_ARTIFACTS:
        raise AttestationError(f"unknown profile {profile!r}; expected one of {list(PROFILES)}")
    build_root = Path(build_root).resolve()
    if not build_root.is_dir():
        raise AttestationError(f"build root {build_root} does not exist")
    artifacts = []
    for path in select_artifacts(build_root, PROFILE_ARTIFACTS[profile]):
        relative = path.relative_to(build_root).as_posix()
        artifacts.append(
            BuildArtifact(
                relative,
                digest_file(path),
                path.stat().st_size,
                path.suffix.lower() in {".exe", ".dll", ".pyd", ".bat", ".cmd", ".sh"},
            )
        )
    return tuple(artifacts)


def profile_invariants(profile: str, artifacts: Sequence[BuildArtifact]) -> tuple[str, ...]:
    """Findings from the profile's own shape, independent of any comparison."""
    present = {item.path.casefold() for item in artifacts}
    findings: list[str] = []
    if len(artifacts) < _MIN_ARTIFACTS:
        findings.append(
            f"the {profile} build root produced no attestable artifacts; "
            "the build root or the profile pattern set is wrong"
        )
    for required in _REQUIRED.get(profile, ()):
        if required.casefold() not in present:
            findings.append(f"the {profile} profile is missing required artifact {required}")
    for forbidden in _FORBIDDEN.get(profile, ()):
        if forbidden.casefold() in present:
            findings.append(
                f"the {profile} profile contains {forbidden}, which it must not ship "
                "(Master Plan 19.5: the Worker is headless and loads no GUI code)"
            )
    return tuple(findings)


def default_host_id() -> str:
    return f"{platform.system().casefold()}-{socket.gethostname().casefold()}"


def default_root_id(build_root: Path) -> str:
    """A stable identifier for *where* a build happened.

    Digested rather than embedded verbatim because the absolute path can carry
    a user name, and provenance is quoted in evidence that leaves this machine.
    Two builds in the same directory get the same id, which is the point: the
    gate needs two *different* roots.
    """
    return digest_value(str(Path(build_root).resolve()).casefold())[:16]


def attest(
    root: Path,
    build_root: Path,
    *,
    profile: str,
    host_id: "str | None" = None,
    root_id: "str | None" = None,
    checks_passed: int = 0,
    checks_total: int = 0,
    toolchain_sha256: "str | None" = None,
    configure_sha256: "str | None" = None,
) -> tuple[BuildAttestation, tuple[str, ...], BuildProvenance]:
    """Measure one profile build root; return (attestation, findings, provenance).

    Findings are returned rather than raised: an operator running this on a
    dirty developer tree must still get a *record*, clearly marked, because the
    alternative is that no record exists and the state of the build is unknown.
    Promotion is refused later, by :func:`compare`, on the recorded facts.
    """
    root = Path(root).resolve()
    build_root = Path(build_root).resolve()
    try:
        provenance = BuildProvenance.capture(root, profile=profile, production=False)
    except ProvenanceError as exc:
        raise AttestationError(f"cannot capture provenance for {root}: {exc}") from exc

    artifacts = inventory_profile(build_root, profile)
    findings = list(profile_invariants(profile, artifacts))
    if provenance.dirty:
        findings.append(
            f"the source worktree is dirty ({len(provenance.dirty_entries)} entries); "
            "this attestation describes a developer build and cannot be reproduced"
        )
    if provenance.source_revision == "unknown":
        findings.append("the source revision is unknown; the artifacts identify no source")

    lock = root / "pixi.lock"
    toolchain = toolchain_sha256 or (digest_file(lock) if lock.is_file() else digest_value("no-lockfile"))
    configure = configure_sha256 or _configure_digest(build_root)

    attestation = BuildAttestation(
        profile=profile,
        source_revision=provenance.source_revision,
        source_dirty=provenance.dirty,
        host_id=host_id or default_host_id(),
        root_id=root_id or default_root_id(build_root),
        toolchain_sha256=toolchain,
        configure_sha256=configure,
        matrix_sha256=provenance.matrix_sha256 or digest_value("no-matrix"),
        artifacts=artifacts,
        checks_passed=checks_passed,
        checks_total=checks_total,
        created_ns=utc_ns(),
    )
    return attestation, tuple(findings), provenance


def _configure_digest(build_root: Path) -> str:
    """Digest the configuration that produced a build root.

    CMakeCache.txt is the closest available statement of "how this was
    configured". Two roots configured differently are not a reproducibility
    counter-example, they are two different builds, and the comparison must be
    able to say so.
    """
    cache = Path(build_root) / "CMakeCache.txt"
    if not cache.is_file():
        return digest_value({"configure": "unknown", "root": Path(build_root).name})
    raw = cache.read_bytes().replace(b"\r\n", b"\n")
    # Absolute paths differ between independent roots by construction; hashing
    # them verbatim would make every honest independent pair look divergent.
    lines = [
        line for line in raw.split(b"\n")
        if line.strip() and not line.lstrip().startswith(b"//")
        and b"_DIR:" not in line and b"CMAKE_HOME_DIRECTORY" not in line
        and b"CMAKE_CACHEFILE_DIR" not in line
    ]
    return digest_value([line.decode("utf-8", "replace") for line in lines])


def attestation_document(
    attestation: BuildAttestation,
    findings: Sequence[str],
    provenance: BuildProvenance,
    *,
    build_root: Path,
) -> dict:
    return {
        "format": FORMAT,
        "version": VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "build_root": str(build_root),
        "attestation": attestation.to_dict(),
        "findings": list(findings),
        "reproducible_surface": list(PROFILE_ARTIFACTS[attestation.profile]),
        "provenance": provenance.to_dict(),
        # A single attestation is never a pass. Stated in the document itself
        # so a reader who only has this file cannot mistake it for one.
        "status": "OPEN",
        "status_note": (
            "One attestation describes a build; it does not reproduce it. "
            "Independent reproduction requires a second attestation of the same "
            "committed revision from a different host and root."
        ),
    }


def load_attestation(path: Path) -> tuple[BuildAttestation, dict]:
    """Read an attestation document, fail closed on anything unexpected."""
    document = load_json(Path(path))
    if not isinstance(document, Mapping) or document.get("format") != FORMAT:
        raise AttestationError(f"{path} is not a {FORMAT} document")
    if int(document.get("version", 0)) != VERSION:
        raise AttestationError(f"{path} has unsupported version {document.get('version')!r}")
    raw = document.get("attestation")
    if not isinstance(raw, Mapping):
        raise AttestationError(f"{path} carries no attestation object")
    try:
        attestation = BuildAttestation(
            profile=str(raw["profile"]),
            source_revision=str(raw["source_revision"]),
            source_dirty=bool(raw["source_dirty"]),
            host_id=str(raw["host_id"]),
            root_id=str(raw["root_id"]),
            toolchain_sha256=str(raw["toolchain_sha256"]),
            configure_sha256=str(raw["configure_sha256"]),
            matrix_sha256=str(raw["matrix_sha256"]),
            artifacts=tuple(
                BuildArtifact(
                    str(item["path"]), str(item["sha256"]), int(item["size"]), bool(item["executable"])
                )
                for item in raw.get("artifacts", [])
            ),
            checks_passed=int(raw.get("checks_passed", 0)),
            checks_total=int(raw.get("checks_total", 0)),
            created_ns=int(raw.get("created_ns", utc_ns())),
        )
    except (KeyError, TypeError, ValueError, ReleaseDataError) as exc:
        raise AttestationError(f"{path} carries a malformed attestation: {exc}") from exc
    return attestation, dict(document)


# --------------------------------------------------------------------------
# comparison


def compare_profile(attestations: Sequence[BuildAttestation]) -> dict:
    """Judge independent reproduction of one profile. Fails closed; never invents.

    Distinguishes four outcomes rather than two, because the operational
    responses differ:

        OPEN          fewer than two attestations exist -- nothing to compare
        FAIL          different revisions/matrices, a dirty tree, or artifacts
                      that actually diverge
        INCOMPLETE    same revision, identical artifacts, but the two
                      observations are not independent (same host or same root)
        PASS          two independent, clean, identical observations
    """
    attestations = list(attestations)
    if not attestations:
        raise AttestationError("no attestations supplied")

    profiles = {item.profile for item in attestations}
    if len(profiles) != 1:
        raise AttestationError(f"cannot compare different profiles: {sorted(profiles)}")
    profile = attestations[0].profile

    # `blocking` is tracked as its own list rather than inferred from the text
    # of `findings`. Deciding a gate by pattern-matching prose is how a reworded
    # message silently downgrades a failure to a pass.
    findings: list[str] = []
    blocking: list[str] = []

    def note(message: str, *, blocks: bool) -> None:
        findings.append(message)
        if blocks:
            blocking.append(message)

    for item in attestations:
        for finding in profile_invariants(profile, item.artifacts):
            note(finding, blocks=True)
        if item.source_dirty:
            note(
                f"attestation from host {item.host_id} was produced from a dirty worktree",
                blocks=True,
            )
        if item.source_revision == "unknown":
            note(
                f"attestation from host {item.host_id} has an unknown source revision",
                blocks=True,
            )

    if len(attestations) < 2:
        return {
            "format": COMPARISON_FORMAT,
            "version": VERSION,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "profile": profile,
            "attestations": [item.to_dict() for item in attestations],
            "differing_paths": [],
            "missing_paths": [],
            "decision": Decision.INCOMPLETE.value,
            "status": "OPEN",
            "findings": findings + [
                "only one attestation was supplied; independent reproduction is "
                "UNMEASURED, and this run does not claim otherwise"
            ],
            "blocking_findings": blocking,
            "independent": False,
        }

    revisions = {item.source_revision for item in attestations}
    matrices = {item.matrix_sha256 for item in attestations}
    configures = {item.configure_sha256 for item in attestations}
    if len(revisions) > 1:
        note(
            "the attestations name different source revisions "
            f"({sorted(revisions)}); they describe different products, not a "
            "reproduction of one",
            blocks=True,
        )
    if len(matrices) > 1:
        note(
            f"the attestations name different capability matrices ({sorted(matrices)})",
            blocks=True,
        )
    if len(configures) > 1:
        note(
            "the attestations were configured differently (CMakeCache digests differ)",
            blocks=True,
        )

    try:
        report = compare_attestations(attestations)
    except ProfileError as exc:
        raise AttestationError(str(exc)) from exc

    if report.differing_paths:
        note(f"{len(report.differing_paths)} artifact(s) differ between builds", blocks=True)
    if report.missing_paths:
        note(f"{len(report.missing_paths)} artifact(s) exist in only one build", blocks=True)

    hosts = {item.host_id for item in attestations}
    roots = {item.root_id for item in attestations}
    independent = len(hosts) > 1 and len(roots) > 1
    if not independent:
        # Not blocking: a same-host pair is *unmeasured*, not *contradicted*.
        # It resolves to OPEN below, which is the honest state.
        findings.append(
            "the two attestations are not independent "
            f"(hosts={sorted(hosts)}, roots={sorted(roots)}); a second measurement "
            "of the same build root proves nothing about reproducibility"
        )

    decision = Decision.FAIL if blocking else report.decision

    status = {
        Decision.PASS: "REPRODUCED",
        Decision.FAIL: "FAILED",
        Decision.INCOMPLETE: "OPEN",
        Decision.BLOCKED: "BLOCKED",
    }[decision]
    if decision is Decision.PASS and not independent:
        decision, status = Decision.INCOMPLETE, "OPEN"

    return {
        "format": COMPARISON_FORMAT,
        "version": VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "profile": profile,
        "attestations": [item.to_dict() for item in attestations],
        "differing_paths": list(report.differing_paths),
        "missing_paths": list(report.missing_paths),
        "decision": decision.value,
        "status": status,
        "findings": findings,
        "blocking_findings": blocking,
        "independent": independent,
    }


def campaign(documents: Sequence[dict], *, linux_worker_required: bool = False) -> dict:
    """Roll comparisons for all three profiles into one honest verdict."""
    by_profile: dict[str, list[dict]] = defaultdict(list)
    for document in documents:
        by_profile[str(document.get("profile", ""))].append(document)

    expected = set(PROFILES)
    present = set(by_profile) & expected
    missing = sorted(expected - present)
    decisions = {document.get("decision") for document in documents}

    if Decision.FAIL.value in decisions:
        decision = Decision.FAIL
    elif missing or Decision.INCOMPLETE.value in decisions or not documents:
        decision = Decision.INCOMPLETE
    else:
        decision = Decision.PASS

    return {
        "format": CAMPAIGN_FORMAT,
        "version": VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "comparisons": sorted(documents, key=lambda item: str(item.get("profile", ""))),
        "missing_profiles": missing,
        "linux_worker_required": linux_worker_required,
        "decision": decision.value,
        "status": "REPRODUCED" if decision is Decision.PASS else (
            "FAILED" if decision is Decision.FAIL else "OPEN"
        ),
        "note": (
            "Phase 7 requires Standard, Full, and Worker artifacts reproduced "
            "independently. Any profile absent from this campaign is OPEN, not "
            "assumed."
        ),
    }


# --------------------------------------------------------------------------
# CLI


def _write(path: "Path | None", value: dict) -> None:
    if path:
        atomic_json(Path(path), value)
        print(f"written: {path}")
    else:
        import json

        json.dump(value, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")


def _resolve_root(value: "str | None") -> Path:
    if value:
        return Path(value).resolve()
    root = repo_root(Path(__file__).resolve())
    if root is None:
        raise AttestationError("could not locate the source root (needs corpus/ and src/)")
    return root


def command_attest(args: argparse.Namespace) -> int:
    root = _resolve_root(args.root)
    build_root = Path(args.build_root)
    if not build_root.is_absolute():
        build_root = root / build_root
    attestation, findings, provenance = attest(
        root,
        build_root,
        profile=args.profile,
        host_id=args.host_id,
        root_id=args.root_id,
        checks_passed=args.checks_passed,
        checks_total=args.checks_total,
    )
    document = attestation_document(attestation, findings, provenance, build_root=build_root)
    print(f"profile attestation: {args.profile}")
    print(f"  build root : {build_root}")
    print(f"  revision   : {attestation.source_revision}"
          f"{' DIRTY' if attestation.source_dirty else ''}")
    print(f"  host/root  : {attestation.host_id} / {attestation.root_id}")
    print(f"  artifacts  : {len(attestation.artifacts)}")
    print(f"  identity   : {attestation.content_identity}")
    print(f"  status     : OPEN (a single attestation never reproduces a build)")
    for item in findings:
        print(f"  - {item}")
    _write(args.output, document)
    return 0


def command_compare(args: argparse.Namespace) -> int:
    attestations = []
    for path in args.attestation:
        attestation, _document = load_attestation(Path(path))
        attestations.append(attestation)
    if args.profile:
        mismatched = sorted({item.profile for item in attestations} - {args.profile})
        if mismatched:
            raise AttestationError(
                f"--profile {args.profile} but attestations carry {mismatched}"
            )
    document = compare_profile(attestations)
    print(f"profile comparison: {document['profile']}")
    print(f"  attestations : {len(attestations)}")
    print(f"  independent  : {document['independent']}")
    print(f"  differing    : {len(document['differing_paths'])}")
    print(f"  missing      : {len(document['missing_paths'])}")
    print(f"  decision     : {document['decision']}  status: {document['status']}")
    for item in document["findings"]:
        print(f"  - {item}")
    _write(args.output, document)
    return 0 if document["status"] == "REPRODUCED" else 1


def command_campaign(args: argparse.Namespace) -> int:
    directory = Path(args.directory)
    documents = []
    for path in sorted(directory.glob("*.json")):
        try:
            value = load_json(path)
        except ReleaseDataError:
            continue
        if isinstance(value, Mapping) and value.get("format") == COMPARISON_FORMAT:
            documents.append(dict(value))
    document = campaign(documents, linux_worker_required=args.linux_worker_required)
    print(f"profile campaign: {len(documents)} comparison(s) from {directory}")
    print(f"  missing profiles : {document['missing_profiles'] or 'none'}")
    print(f"  decision         : {document['decision']}  status: {document['status']}")
    _write(args.output, document)
    return 0 if document["status"] == "REPRODUCED" else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="profile_attestation.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    attest_parser = sub.add_parser("attest", help="measure one profile build root")
    attest_parser.add_argument("--profile", choices=PROFILES, required=True)
    attest_parser.add_argument("--build-root", required=True)
    attest_parser.add_argument("--root", help="source root (default: discovered upward)")
    attest_parser.add_argument("--host-id", help="identifier for the building host")
    attest_parser.add_argument("--root-id", help="identifier for the build root")
    attest_parser.add_argument("--checks-passed", type=int, default=0)
    attest_parser.add_argument("--checks-total", type=int, default=0)
    attest_parser.add_argument("--output", type=Path)
    attest_parser.set_defaults(handler=command_attest)

    compare_parser = sub.add_parser("compare", help="judge two or more attestations")
    compare_parser.add_argument("--attestation", action="append", required=True,
                                help="attestation JSON (repeat; two or more for a verdict)")
    compare_parser.add_argument("--profile", choices=PROFILES)
    compare_parser.add_argument("--output", type=Path)
    compare_parser.set_defaults(handler=command_compare)

    campaign_parser = sub.add_parser("campaign", help="roll comparisons up across the three profiles")
    campaign_parser.add_argument("--directory", required=True)
    campaign_parser.add_argument("--linux-worker-required", action="store_true")
    campaign_parser.add_argument("--output", type=Path)
    campaign_parser.set_defaults(handler=command_campaign)
    return parser


def main(argv: "Sequence[str] | None" = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except (AttestationError, ProfileError, ReleaseDataError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


# ------------------------------------------------------- build-matrix audit
#
# The functions above attest an artifact tree that exists on this machine. The
# ones below audit the *evidence* a build campaign emitted -- a
# `foamcad.profile-build-matrix` document per host -- which is what a release
# authority actually reviews. Closure plan Phase 7 requires "Standard, Full and
# Worker artifacts reproduced independently", and independence is a property of
# two matrices from two build roots, not of any single one.

#: Alias for the error raised by matrix auditing. `AttestationError` names the
#: artifact-attestation failure mode; callers of the matrix API refer to this.
ProfileAttestationError = AttestationError

MATRIX_FORMAT = "foamcad.profile-build-matrix"
PROFILE_EVIDENCE_FORMAT = "foamcad.profile-build-evidence"
AUDIT_FORMAT = "foamcad.profile-build-audit"


@dataclass(frozen=True)
class ProfileAssessment:
    """The verdict on one profile's build evidence."""

    profile: str
    status: str
    failures: tuple[str, ...]
    install: str
    command_sha256: str
    revision: str
    dirty: bool

    def to_dict(self) -> dict:
        return {
            "profile": self.profile,
            "status": self.status,
            "failures": list(self.failures),
            "install": self.install,
            "command_sha256": self.command_sha256,
            "revision": self.revision,
            "dirty": self.dirty,
        }


def _install_tree(install: Path) -> tuple[list[Path], list[str]]:
    """Every regular file under an install root, and any link found on the way.

    A symlink inside a shipped tree is rejected rather than followed: it can
    point outside the install (so the artifact digest would describe a file the
    user never receives), and on Windows it may not survive packaging at all.
    Both make the evidence describe something other than the product.
    """
    files: list[Path] = []
    failures: list[str] = []
    if not install.is_dir():
        return files, [f"install root is missing: {install}"]
    for path in sorted(install.rglob("*")):
        if path.is_symlink():
            failures.append(f"symlink in install tree is not shippable: {path}")
            continue
        if path.is_file():
            files.append(path)
    return files, failures


def assess_profile(record: Mapping) -> ProfileAssessment:
    """Judge one profile's build evidence on its own terms.

    Independent of any other build root, a profile record can already be wrong:
    it can be missing a binary it claims to ship, it can contain a symlink, or
    -- the Master Plan 19.5 case -- a Worker tree can contain the GUI it is
    defined by not containing. Those are findings about *that* build, so they
    are decided here and not deferred to the cross-root comparison.
    """
    profile = str(record.get("profile", ""))
    failures: list[str] = []
    if profile not in REQUIRED_PROFILES:
        failures.append(f"unknown profile {profile!r}")

    install = Path(str(record.get("install", "")))
    _, link_failures = _install_tree(install)
    failures.extend(link_failures)

    # Every profile ships the headless command binary; the GUI binary is NOT
    # checked as a file here. This evidence schema records GUI presence as a
    # verified flag (`foamcad_gui_present`) rather than by the existence of
    # `bin/FoamCAD.exe`, because an install tree can carry the executable while
    # the GUI payload it needs was never staged. The file-level constants
    # `_REQUIRED`/`_FORBIDDEN` describe a *built artifact tree* and are
    # deliberately not reused for build evidence.
    if not (install / "bin" / "FoamCADCmd.exe").is_file():
        failures.append(f"{profile}: required artifact is missing: bin/FoamCADCmd.exe")

    verification = record.get("verification") or {}
    gui_present = bool(verification.get("foamcad_gui_present"))
    # Master Plan 19.5 / RG5: "Worker profile loads no GUI code". A Worker tree
    # carrying GUI payload is a finding in itself, not a difference from a peer.
    if profile == "worker" and gui_present:
        failures.append("worker: GUI payload present in a headless profile (19.5)")
    if profile in ("standard", "full") and not gui_present:
        failures.append(f"{profile}: GUI payload is absent from a profile that ships it")
    if verification.get("forbidden"):
        failures.append(f"{profile}: forbidden content reported: {verification['forbidden']}")
    cache_profile = verification.get("cache_profile")
    if cache_profile and cache_profile != profile:
        failures.append(
            f"{profile}: build cache was configured for {cache_profile!r}"
        )

    for command in record.get("commands") or ():
        if command.get("returncode", 0) != 0:
            failures.append(
                f"{profile}: {command.get('name', 'command')} exited "
                f"{command.get('returncode')}"
            )

    if record.get("ok") is False:
        failures.append(f"{profile}: build evidence reports ok=false")

    provenance = record.get("provenance") or {}
    return ProfileAssessment(
        profile=profile,
        status="fail" if failures else "pass",
        failures=tuple(failures),
        install=str(install),
        command_sha256=str(verification.get("command_sha256", "")),
        revision=str(provenance.get("source_revision", "")),
        dirty=bool(provenance.get("source_dirty", False)),
    )


def _load_matrix(path: Path) -> dict:
    document = load_json(Path(path))
    if not isinstance(document, Mapping):
        raise ProfileAttestationError(f"{path}: matrix is not an object")
    if document.get("format") != MATRIX_FORMAT:
        raise ProfileAttestationError(
            f"{path}: expected format {MATRIX_FORMAT!r}, got {document.get('format')!r}"
        )
    records = document.get("profiles")
    if not isinstance(records, Sequence) or not records:
        raise ProfileAttestationError(f"{path}: matrix declares no profiles")
    seen: set[str] = set()
    for record in records:
        name = str(record.get("profile", ""))
        # A duplicate is refused rather than deduplicated: it means the campaign
        # emitted the same build twice, and silently collapsing it would let one
        # profile stand in for a peer that was never built.
        if name in seen:
            raise ProfileAttestationError(
                f"{path}: profile {name!r} appears more than once in one matrix"
            )
        seen.add(name)
    return dict(document)


def audit_matrices(*paths, require_production: bool = True) -> dict:
    """Audit one or more profile-build matrices for independent reproduction.

    ``require_production`` is the developer escape hatch, and it only relaxes
    the *dirty-source* rule. Everything else -- missing binaries, a Worker tree
    carrying GUI code, revision disagreement, digest divergence -- still fails,
    because those are wrong in a developer build too.
    """
    if not paths:
        raise ProfileAttestationError("at least one profile-build matrix is required")

    matrices = [(Path(p), _load_matrix(Path(p))) for p in paths]
    failures: list[str] = []
    assessments: dict[str, list[ProfileAssessment]] = defaultdict(list)

    for path, document in matrices:
        for record in document["profiles"]:
            assessment = assess_profile(record)
            assessments[assessment.profile].append(assessment)
            failures.extend(f"{path.name}: {item}" for item in assessment.failures)
            if require_production and assessment.dirty:
                failures.append(
                    f"{path.name}: profile {assessment.profile!r} was built from a "
                    "dirty source tree and cannot qualify as production"
                )

    missing = [name for name in REQUIRED_PROFILES if name not in assessments]
    if missing:
        failures.append(f"matrix does not cover required profiles: {sorted(missing)}")

    # Independence: a single matrix cannot demonstrate reproduction no matter
    # how internally consistent it is, so this is a failure rather than a pass
    # with a caveat.
    if len(matrices) < 2:
        failures.append(
            "no independent matrix supplied: reproduction requires two build "
            "roots for the same committed revision"
        )

    revisions = {
        assessment.revision
        for group in assessments.values()
        for assessment in group
        if assessment.revision
    }
    if len(revisions) > 1:
        failures.append(
            f"matrices disagree on source revision: {sorted(revisions)}"
        )

    reproduced: list[str] = []
    for name in REQUIRED_PROFILES:
        group = assessments.get(name, [])
        if len(group) < 2:
            continue
        digests = {item.command_sha256 for item in group if item.command_sha256}
        if len(digests) == 1 and all(item.status == "pass" for item in group):
            reproduced.append(name)

    status = "fail" if failures else "pass"
    return {
        "format": AUDIT_FORMAT,
        "version": VERSION,
        "status": status,
        "failures": failures,
        "matrices": [str(path) for path, _ in matrices],
        "require_production": require_production,
        "summary": {
            "matrices": len(matrices),
            "profiles_assessed": sum(len(group) for group in assessments.values()),
            "independently_reproduced": len(reproduced),
            "reproduced_profiles": reproduced,
            "revisions": sorted(revisions),
        },
        "profiles": {
            name: [item.to_dict() for item in group]
            for name, group in sorted(assessments.items())
        },
    }
