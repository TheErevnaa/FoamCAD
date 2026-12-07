# SPDX-License-Identifier: LGPL-2.1-or-later
"""Execute the locally automatable FC11 install lifecycle matrix."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from lifecycle_windows import (
        PURGE_CONFIRMATION,
        InjectedFailure,
        LifecycleError,
        LifecycleManager,
        verify_bundle,
    )
except ImportError:  # imported as a package in tests
    from .lifecycle_windows import (
        PURGE_CONFIRMATION,
        InjectedFailure,
        LifecycleError,
        LifecycleManager,
        verify_bundle,
    )


@dataclass(frozen=True)
class MatrixCase:
    identifier: str
    category: str
    description: str
    status: str
    duration_s: float
    observations: tuple[str, ...]
    error: str = ""


class MatrixAssertion(RuntimeError):
    pass


def _check(condition: bool, message: str, observations: list[str]) -> None:
    if not condition:
        raise MatrixAssertion(message)
    observations.append(message)


def create_fixture_bundle(root: Path, version: str, marker: bytes, *, provenance: bool = True) -> Path:
    root.mkdir(parents=True)
    files = {
        "bin/FoamCADCmd.exe": marker,
        "Mod/FoamCAD/version.txt": version.encode("utf-8"),
        "NOTICE.txt": b"FoamCAD FreeCAD LGPL Open CASCADE exception Qt Python PSF Microsoft\n",
    }
    entries = []
    for relative, content in sorted(files.items()):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        entries.append({
            "path": relative,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        })
    manifest = {
        "product": "FoamCAD",
        "version": version,
        "files": entries,
        "build_provenance": {
            "record_digest": hashlib.sha256(marker).hexdigest() if provenance else "",
            "production": True,
            "dirty": False,
        },
    }
    (root / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", "utf-8")
    return root


def _case(identifier, category, description, function) -> MatrixCase:
    started = time.monotonic()
    observations = []
    try:
        function(observations)
        status = "pass"
        error = ""
    except Exception as exc:  # matrix records every cell
        status = "fail"
        error = f"{type(exc).__name__}: {exc}"
    return MatrixCase(identifier, category, description, status, time.monotonic() - started, tuple(observations), error)


def run_matrix(root: Path) -> dict:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    media = root / "media"
    v1 = create_fixture_bundle(media / "v1", "1.0.0", b"one")
    v2 = create_fixture_bundle(media / "v2", "1.1.0", b"two")
    v3 = create_fixture_bundle(media / "v3", "1.2.0", b"three")
    cases = []

    def fresh(name):
        location = root / "cases" / name
        return LifecycleManager(location / "app", location / "user")

    def clean_install(observations):
        manager = fresh("clean-install")
        result = manager.install(v1)
        _check(result.after.active_version == "1.0.0", "version 1.0.0 activated", observations)
        _check(manager.verify_installation()["ok"], "installed bytes verify", observations)
    cases.append(_case("L01", "install", "clean install activates verified media", clean_install))

    def duplicate_install(observations):
        manager = fresh("duplicate-install")
        manager.install(v1)
        try:
            manager.install(v2)
        except LifecycleError:
            observations.append("second clean install refused")
        else:
            raise MatrixAssertion("second clean install was accepted")
        _check(manager.state().active_version == "1.0.0", "original install remains active", observations)
    cases.append(_case("L02", "install", "duplicate clean install is refused", duplicate_install))

    def upgrade(observations):
        manager = fresh("upgrade")
        manager.install(v1)
        result = manager.upgrade(v2)
        _check(result.after.active_version == "1.1.0", "candidate activated", observations)
        _check(bool(result.after.previous_slots), "rollback slot retained", observations)
        _check(manager.verify_installation()["ok"], "upgraded bytes verify", observations)
    cases.append(_case("L03", "upgrade", "verified upgrade retains rollback", upgrade))

    def rollback(observations):
        manager = fresh("rollback")
        manager.install(v1)
        manager.upgrade(v2)
        result = manager.rollback()
        _check(result.after.active_version == "1.0.0", "previous version reactivated", observations)
        _check(manager.verify_installation()["ok"], "rolled-back bytes verify", observations)
    cases.append(_case("L04", "rollback", "rollback returns to exact previous bytes", rollback))

    def multi_rollback(observations):
        manager = fresh("multi-rollback")
        manager.install(v1)
        manager.upgrade(v2)
        manager.upgrade(v3)
        manager.rollback()
        _check(manager.state().active_version == "1.1.0", "first rollback reaches 1.1.0", observations)
        manager.rollback()
        _check(manager.state().active_version == "1.2.0", "rollback history remains coherent and reversible", observations)
    cases.append(_case("L05", "rollback", "successive rollbacks preserve coherent history", multi_rollback))

    def tamper(observations):
        manager = fresh("tamper")
        manager.install(v1)
        tampered = root / "cases" / "tamper-media"
        shutil.copytree(v2, tampered)
        (tampered / "bin/FoamCADCmd.exe").write_bytes(b"evil")
        try:
            manager.upgrade(tampered)
        except LifecycleError:
            observations.append("tampered media refused")
        else:
            raise MatrixAssertion("tampered candidate was activated")
        _check(manager.state().active_version == "1.0.0", "installed version unchanged", observations)
    cases.append(_case("L06", "integrity", "tampered upgrade is refused before mutation", tamper))

    def user_data(observations):
        manager = fresh("user-data")
        manager.layout.user_data_root.mkdir(parents=True)
        document = manager.layout.user_data_root / "design.FCStd"
        document.write_bytes(b"user-owned")
        original = hashlib.sha256(document.read_bytes()).hexdigest()
        manager.install(v1)
        manager.upgrade(v2)
        manager.rollback()
        manager.uninstall()
        _check(document.is_file(), "user document remains after uninstall", observations)
        _check(hashlib.sha256(document.read_bytes()).hexdigest() == original, "user document bytes are unchanged", observations)
    cases.append(_case("L07", "user-data", "lifecycle preserves user data byte-for-byte", user_data))

    def purge_guard(observations):
        manager = fresh("purge-guard")
        manager.layout.user_data_root.mkdir(parents=True)
        (manager.layout.user_data_root / "keep.txt").write_text("keep", "utf-8")
        manager.install(v1)
        try:
            manager.uninstall(purge_user_data=True, confirmation="yes")
        except LifecycleError:
            observations.append("incorrect purge confirmation refused")
        else:
            raise MatrixAssertion("user-data purge accepted a weak confirmation")
        _check((manager.layout.user_data_root / "keep.txt").is_file(), "user data survived refused purge", observations)
    cases.append(_case("L08", "user-data", "purge requires exact destructive token", purge_guard))

    def explicit_purge(observations):
        manager = fresh("explicit-purge")
        manager.layout.user_data_root.mkdir(parents=True)
        (manager.layout.user_data_root / "delete.txt").write_text("delete", "utf-8")
        manager.install(v1)
        manager.uninstall(purge_user_data=True, confirmation=PURGE_CONFIRMATION)
        _check(not manager.layout.user_data_root.exists(), "explicitly confirmed user data was purged", observations)
    cases.append(_case("L09", "user-data", "explicit purge removes only disjoint user-data root", explicit_purge))

    for position, checkpoint in enumerate(LifecycleManager.CHECKPOINTS[:-1], start=10):
        def fault_case(observations, checkpoint=checkpoint):
            location = root / "cases" / f"fault-{checkpoint}"
            stable = LifecycleManager(location / "app", location / "user")
            stable.install(v1)
            failing = LifecycleManager(location / "app", location / "user", fault_at=checkpoint)
            try:
                failing.upgrade(v2)
            except InjectedFailure:
                observations.append(f"failure injected at {checkpoint}")
            else:
                raise MatrixAssertion(f"fault at {checkpoint} did not fire")
            recovered = LifecycleManager(location / "app", location / "user")
            recovered_ids = recovered.recover()
            verification = recovered.verify_installation()
            _check(verification["ok"], "installation verifies after recovery", observations)
            _check(recovered.state().active_version in {"1.0.0", "1.1.0"}, "recovery selected a complete version", observations)
            observations.append(f"recovered journals={len(recovered_ids)}")
        cases.append(_case(f"L{position:02d}", "crash-recovery", f"recover interruption at {checkpoint}", fault_case))

    def lock_contention(observations):
        manager = fresh("lock")
        manager.layout.application_root.mkdir(parents=True)
        manager.layout.lock_path.write_text("owned", "utf-8")
        try:
            manager.install(v1)
        except LifecycleError:
            observations.append("concurrent writer refused")
        else:
            raise MatrixAssertion("concurrent lifecycle writer was accepted")
        finally:
            manager.layout.lock_path.unlink(missing_ok=True)
    cases.append(_case("L15", "concurrency", "single-writer lifecycle lock is enforced", lock_contention))

    def path_separation(observations):
        location = root / "cases" / "path-separation"
        try:
            LifecycleManager(location, location / "user")
        except LifecycleError:
            observations.append("nested user-data root refused")
        else:
            raise MatrixAssertion("nested user data was accepted")
    cases.append(_case("L16", "user-data", "application and user data roots are disjoint", path_separation))

    result = {
        "format": "foamcad.lifecycle-matrix",
        "version": 1,
        "created_ns": time.time_ns(),
        "platform": os.name,
        "cases": [asdict(item) for item in cases],
        "summary": {
            "total": len(cases),
            "passed": sum(item.status == "pass" for item in cases),
            "failed": sum(item.status != "pass" for item in cases),
            "categories": sorted({item.category for item in cases}),
        },
        "status": "pass" if all(item.status == "pass" for item in cases) else "fail",
        "external_matrix_remaining": (
            "supported Windows versions", "admin and per-user privilege modes",
            "compiled NSIS UI/silent modes", "Authenticode trust on clean machine",
        ),
    }
    (root / "lifecycle-matrix.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite matrix output: {args.output}")
    result = run_matrix(args.output)
    print(f"lifecycle matrix: {result['summary']['passed']}/{result['summary']['total']} passed")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
