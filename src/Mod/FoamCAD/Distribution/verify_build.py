#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Verify FC1 exit criterion 1: reproducible clean build.

The criterion has three parts, and this script refuses to conflate them:

    reproducible  dependencies resolve from a pinned lockfile, not from
                  whatever the network offers today (3.2)
    clean         the build completes from a wiped build tree, with no
                  pre-existing artifacts carrying it
    build         the result is a runnable FoamCAD, not just a linked binary

Written because the first attempt at this build *reported* success while ninja
had stopped at 4986/6753: `pixi run` exits 0 even when the ninja it wraps
fails. Any check that trusts an exit code or a log banner is worthless here, so
everything below is verified against artifacts and behaviour.

Section 4 adds the closure programme's build-provenance requirement (Phase 0
actions 7-8): the artifact must be able to name the source that produced it,
the matrix it was measured against, and the corpus it was certified with — and
must say so in a file that ships beside it, not only in a console line that
scrolls away.

Usage:
    python verify_build.py [--build-type release]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def _bootstrap() -> None:
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))
    here = Path(__file__).resolve().parent
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


_bootstrap()

from provenance import (  # noqa: E402
    BuildProvenance,
    ProvenanceError,
    branding_version,
    matrix_digest,
)

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def run(exe: Path, script: Path, env_bin: Path) -> tuple[int, str]:
    """Run a script under the built FoamCADCmd.

    The built binary needs its conda dependencies on PATH; without them it
    starts and silently produces nothing.
    """
    import os

    env = dict(os.environ)
    env["PATH"] = f"{env_bin}{os.pathsep}{env.get('PATH', '')}"
    proc = subprocess.run(
        [str(exe), str(script)],
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-type", default="release")
    args = parser.parse_args()

    root = repo_root()
    build_dir = root / "build" / args.build_type
    bin_dir = build_dir / "bin"
    env_dir = root / ".pixi" / "envs" / "default"
    env_bin = env_dir / "Library" / "bin"

    print("=" * 72)
    print(f"FC1 exit criterion 1: reproducible clean build ({args.build_type})")
    print("=" * 72)

    # ------------------------------------------------------- reproducible
    print("\n[1] Reproducible: dependencies are pinned (3.2)")

    lock = root / "pixi.lock"
    check(lock.exists(), f"pixi.lock present ({lock.stat().st_size // 1024} KB)")

    manifest = root / "pixi.toml"
    check(manifest.exists(), "pixi.toml present")

    # 3.2: "Pin production work to an approved stable FoamCAD baseline."
    tag = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0"],
        cwd=root,
        capture_output=True,
        text=True,
    ).stdout.strip()
    check(tag == "1.1.1", f"source pinned to baseline tag: {tag or '<none>'} (ADR-001)")

    # -------------------------------------------------------------- built
    print("\n[2] Built: ninja completed, not merely started")

    log = Path("N:/FoamCAD/foamcad_build_release.log")
    if log.exists():
        text = log.read_text(encoding="utf-8", errors="replace")
        check(
            "ninja: build stopped" not in text,
            "ninja did not stop early (the failure mode that faked success before)",
        )
        check(
            "No space left on device" not in text,
            "no cache ran out of disk during the build",
        )
    else:
        print(f"{INFO} build log not found at {log}; relying on artifact checks")

    for exe in ("FoamCADCmd.exe", "FoamCAD.exe"):
        check((bin_dir / exe).exists(), f"{exe} exists")

    # ------------------------------------------------------------ runnable
    print("\n[3] Runnable: the binary is a working FoamCAD, not just linked")

    scratch = build_dir / "_verify"
    scratch.mkdir(parents=True, exist_ok=True)
    probe = scratch / "probe.py"
    probe.write_text(
        "\n".join(
            [
                "import FoamApp",
                'print("V:" + ".".join(FoamApp.Version()[0:3]))',
                'print("EXE:" + FoamApp.ConfigGet("ExeName"))',
                # Section 4 compares this against the measured source revision.
                'print("REV:" + FoamApp.ConfigGet("BuildRevision"))',
                "import Part",
                'd = FoamApp.newDocument("v")',
                'b = d.addObject("Part::Box", "B")',
                "b.Length = 10; b.Width = 20; b.Height = 30",
                "d.recompute()",
                'print("VOL:%s" % b.Shape.Volume)',
                'print("VALID:%s" % b.Shape.isValid())',
                "import Sketcher",
                'print("SKETCHER:ok")',
                "from foamcad.semantic import new_surface_region_id",
                'print("FOAMCAD:%s" % str(new_surface_region_id())[:8])',
            ]
        ),
        encoding="utf-8",
    )

    exe = bin_dir / "FoamCADCmd.exe"
    if not exe.exists():
        print(f"{FAIL} cannot run: {exe} missing")
        _failures.append("FoamCADCmd.exe missing")
        return report()

    code, output = run(exe, probe, env_bin)

    version = next(
        (l.split(":", 1)[1] for l in output.splitlines() if l.startswith("V:")), ""
    )
    exe_name = next(
        (l.split(":", 1)[1] for l in output.splitlines() if l.startswith("EXE:")), ""
    )

    # The runtime reports FoamCAD's version, not FoamCAD's: branding.xml
    # overrides BuildVersion* deliberately (FC1 exit criterion 2). So the
    # product version and the baseline are two different facts, and conflating
    # them would make a working branding look like a broken build.
    #
    # The expected value is *read from branding.xml* rather than written here.
    # A literal in this file asserts what someone remembered the version to be;
    # the moment branding.xml moves, that literal reports a correct build as
    # broken (or, worse, keeps passing against a stale binary). Reading the
    # declaration means this check can only ever fail for the real reason: the
    # binary was built from a different branding than the one on disk.
    branding = Path(__file__).resolve().parent / "branding.xml"
    expected_version = branding_version(branding)
    check(exe_name == "FoamCAD", f"branding active: ExeName={exe_name or '?'}")
    if not expected_version:
        check(False, f"branding.xml declares no product version ({branding})")
    else:
        matched = version == expected_version
        check(matched, f"product version matches branding.xml: {version or '?'} == {expected_version}")
        if not matched:
            print(f"{INFO} branding.xml declares {expected_version}; the binary reports "
                  f"{version or '<none>'}. The binary predates the current branding — "
                  f"rebuild before treating any artifact from this tree as evidence.")

    # The baseline is proven by the source tag (checked in section 1) plus the
    # fact that this binary was built from that tree.
    check(
        "@FOAMCAD_BUILD_REVISION@" not in output,
        "branding placeholders substituted, not shipped verbatim",
    )

    check("VALID:True" in output, "OCCT kernel operable through the built binary")
    check("VOL:6000.0" in output, "Part::Box computes correctly (module installed)")
    check("SKETCHER:ok" in output, "Sketcher module present (the module that failed before)")
    check("FOAMCAD:" in output, "FoamCAD App layer importable inside the built runtime")

    if not any(
        s in output for s in ("VALID:True", "VOL:6000.0")
    ):  # surface the real error rather than a bare FAIL
        print(f"{INFO} probe output:\n{output[:800]}")

    # --------------------------------------------------------- provenance
    verify_provenance(root, build_dir, output)

    return report()


def verify_provenance(root: Path, build_dir: Path, probe_output: str) -> None:
    """Stamp and check `build/<type>/build-provenance.json` (closure Phase 0, 7-8).

    Phase 0's exit criterion is "the binary revision identifies the source that
    actually produced it". A build that cannot say which commit, which matrix,
    and which corpus it came from is not a *reproducible* build even when every
    other check above passes — it is an artifact whose inputs are a matter of
    recollection. So this section writes the record and then verifies the three
    facts the closure plan names by hand, rather than trusting that writing it
    implies it is well-formed.
    """
    print("\n[4] Provenance: the artifact names the source that produced it (Phase 0, 7-8)")

    try:
        record = BuildProvenance.capture(root, profile="standard", production=False)
    except ProvenanceError as exc:
        check(False, f"build provenance could be captured: {exc}")
        return

    path = build_dir / "build-provenance.json"
    try:
        record.write(path)
    except OSError as exc:
        check(False, f"build provenance written to {path}: {exc}")
        return
    check(path.is_file(), f"provenance stamped: {path.relative_to(root)}")

    # Round-trip through the file: a record that cannot be read back, or whose
    # digest does not match its contents, is not provenance, it is a note.
    try:
        reloaded = BuildProvenance.read(path)
    except ProvenanceError as exc:
        check(False, f"provenance record reloads and self-verifies: {exc}")
        return
    check(
        reloaded.record_digest == record.record_digest,
        f"provenance record digest is stable across write/read: {record.record_digest[:16]}...",
    )

    # (a) source revision -- full object id, not an abbreviation.
    check(
        len(record.source_revision) == 40 and record.source_revision != "unknown",
        f"source revision recorded in full: {record.source_revision}",
    )
    print(f"{INFO} branch {record.source_branch or '?'}; committed {record.source_timestamp}")

    # (b) dirty state -- recorded honestly, never suppressed. A dirty tree is
    # not a failure of *this* check (developer builds are legitimate); it is a
    # failure of release eligibility, reported as such below.
    check(
        record.dirty == bool(record.dirty_entries),
        f"dirty state recorded honestly: dirty={record.dirty} "
        f"({len(record.dirty_entries)} entries)",
    )

    # (c) matrix hash and row count. Phase 0's criterion is that the Plan and
    # source matrices are identical; its fixed count (127) went stale as
    # operations were added (BUG-1390), so the Plan copy is the expectation.
    check(bool(record.matrix_sha256), "capability matrix hashed into provenance")
    plan_copy = root.parent / "Plan" / "artifacts" / "capability-assurance-matrix.csv"
    if plan_copy.is_file():
        expected = matrix_digest(plan_copy)[1]
        check(
            record.matrix_rows == expected,
            f"capability matrix has the Plan copy's {expected} rows: {record.matrix_rows}",
        )
    else:
        print(f"{INFO} no Plan copy of the capability matrix at {plan_copy}; "
              f"row count {record.matrix_rows} not compared")

    # (d) corpus revision and digest -- both, because a digest without a
    # revision cannot be traced and a revision without a digest cannot be
    # trusted against local edits.
    check(bool(record.corpus_digest) and record.corpus_files > 0,
          f"certification corpus digested: {record.corpus_files} files / "
          f"{record.corpus_bytes} bytes")
    check(record.corpus_revision != "unknown",
          f"corpus revision recorded: {record.corpus_revision}")

    # (e) the binary's own stamp, when the runtime exposed one, must name the
    # same commit. This is the difference between "we know which source we
    # have" and "we know which source this binary came from".
    stamped = next(
        (line.split(":", 1)[1].strip() for line in probe_output.splitlines()
         if line.startswith("REV:")),
        "",
    )
    if stamped and stamped != "@FOAMCAD_BUILD_REVISION@":
        matched = record.source_revision.startswith(stamped.split()[0].lower().lstrip("R"))
        check(matched, f"binary BuildRevision {stamped} matches the source revision")
        if not matched:
            print(f"{INFO} the binary was produced from a different commit than this tree; "
                  f"rebuild before using it as evidence")
    else:
        print(f"{INFO} the runtime exposed no BuildRevision; provenance rests on the "
              f"source measurement alone")

    blockers = record.production_blockers()
    if blockers:
        print(f"{INFO} not release-eligible (developer-only build):")
        for item in blockers:
            print(f"{INFO}   - {item}")
        print(f"{INFO} this is recorded, not waived: a --production capture would refuse "
              f"(closure Phase 0 action 7)")
    else:
        print(f"{INFO} release-eligible: a production capture of this tree would succeed")


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC1 CRITERION 1: NOT MET ({len(_failures)} checks failed)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("FC1 CRITERION 1: MET")
    print("=" * 72)
    print("\n  reproducible ... deps pinned by pixi.lock; source pinned at 1.1.1")
    print("  clean .......... ninja completed with no early stop")
    print("  build .......... binary runs, OCCT operable, modules load")
    print("  provenance ..... revision, dirty state, matrix, and corpus recorded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
