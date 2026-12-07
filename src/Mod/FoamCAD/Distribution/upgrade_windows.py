# SPDX-License-Identifier: LGPL-2.1-or-later
"""Transactional portable-install upgrade and rollback support for FC11."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path


class UpgradeError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_bundle(root: Path) -> dict:
    manifest_path = root / "bundle-manifest.json"
    if not manifest_path.is_file():
        raise UpgradeError(f"bundle manifest missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text("utf-8"))
    for entry in manifest.get("files", []):
        path = root / entry["path"]
        if not path.is_file() or path.stat().st_size != entry["size"] or _sha256(path) != entry["sha256"]:
            raise UpgradeError(f"bundle file failed verification: {entry['path']}")
    return manifest


def upgrade(current: Path, candidate: Path, rollback: Path) -> tuple[str, str]:
    current = current.resolve()
    candidate = candidate.resolve()
    rollback = rollback.resolve()
    if rollback.exists():
        raise UpgradeError(f"rollback location already exists: {rollback}")
    old = verify_bundle(current)
    new = verify_bundle(candidate)
    if old.get("product") != new.get("product"):
        raise UpgradeError("candidate product does not match installed product")
    temporary = current.parent / f".{current.name}.upgrade-new"
    if temporary.exists():
        raise UpgradeError(f"stale upgrade directory exists: {temporary}")
    shutil.copytree(candidate, temporary)
    verify_bundle(temporary)
    os.replace(current, rollback)
    try:
        os.replace(temporary, current)
    except Exception:
        os.replace(rollback, current)
        raise
    return str(old["version"]), str(new["version"])


def rollback(current: Path, snapshot: Path, failed: Path) -> tuple[str, str]:
    current = current.resolve()
    snapshot = snapshot.resolve()
    failed = failed.resolve()
    if failed.exists():
        raise UpgradeError(f"failed-version location already exists: {failed}")
    new = verify_bundle(current)
    old = verify_bundle(snapshot)
    os.replace(current, failed)
    try:
        os.replace(snapshot, current)
    except Exception:
        os.replace(failed, current)
        raise
    return str(new["version"]), str(old["version"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    up = sub.add_parser("upgrade")
    up.add_argument("--current", type=Path, required=True)
    up.add_argument("--candidate", type=Path, required=True)
    up.add_argument("--rollback", type=Path, required=True)
    down = sub.add_parser("rollback")
    down.add_argument("--current", type=Path, required=True)
    down.add_argument("--snapshot", type=Path, required=True)
    down.add_argument("--failed", type=Path, required=True)
    args = parser.parse_args(argv)
    versions = (
        upgrade(args.current, args.candidate, args.rollback)
        if args.action == "upgrade"
        else rollback(args.current, args.snapshot, args.failed)
    )
    print(f"{args.action}: {versions[0]} -> {versions[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
