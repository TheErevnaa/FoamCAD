# SPDX-License-Identifier: LGPL-2.1-or-later
"""Compare independently produced release artifacts with explicit normalization."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, summarize_failures


@dataclass(frozen=True)
class Member:
    path: str
    size: int
    sha256: str
    compression: int
    mode: int


def inventory(path: str | Path) -> tuple[Member, ...]:
    path = Path(path).resolve()
    if zipfile.is_zipfile(path):
        records = []
        aliases = set()
        with zipfile.ZipFile(path, "r") as archive:
            for info in archive.infolist():
                name = info.filename
                alias = name.casefold()
                if alias in aliases:
                    raise ValueError(f"archive has duplicate case-insensitive member: {name}")
                aliases.add(alias)
                data = archive.read(info)
                records.append(Member(name, len(data), hashlib.sha256(data).hexdigest(), info.compress_type, info.external_attr >> 16))
        return tuple(sorted(records, key=lambda item: item.path.casefold()))
    if path.is_dir():
        records = []
        aliases = set()
        for member in sorted(path.rglob("*"), key=lambda item: item.as_posix().casefold()):
            if member.is_symlink():
                raise ValueError(f"artifact directory contains symbolic link: {member}")
            if not member.is_file():
                continue
            relative = member.relative_to(path).as_posix()
            if relative.casefold() in aliases:
                raise ValueError(f"directory has case-colliding member: {relative}")
            aliases.add(relative.casefold())
            records.append(Member(relative, member.stat().st_size, digest_file(member), 0, member.stat().st_mode & 0o777))
        return tuple(records)
    return (Member(path.name, path.stat().st_size, digest_file(path), 0, path.stat().st_mode & 0o777),)


def compare(primary: str | Path, independent: str | Path) -> dict:
    primary, independent = Path(primary).resolve(), Path(independent).resolve()
    left, right = inventory(primary), inventory(independent)
    left_map = {item.path: item for item in left}
    right_map = {item.path: item for item in right}
    missing = set(left_map) - set(right_map)
    extra = set(right_map) - set(left_map)
    differences = []
    for path in sorted(set(left_map) & set(right_map)):
        a, b = left_map[path], right_map[path]
        fields = [field for field in ("size", "sha256", "compression", "mode") if getattr(a, field) != getattr(b, field)]
        if fields:
            differences.append({"path": path, "fields": fields, "primary": asdict(a), "independent": asdict(b)})
    failures = []
    if missing:
        failures.append(f"independent artifact misses members: {sorted(missing)}")
    if extra:
        failures.append(f"independent artifact adds members: {sorted(extra)}")
    if differences:
        failures.append(f"{len(differences)} shared members differ")
    result = {
        "format": "foamcad.artifact-reproducibility", "version": 1,
        "created_ns": time.time_ns(), "primary": str(primary), "independent": str(independent),
        "primary_sha256": digest_file(primary) if primary.is_file() else digest_value([asdict(item) for item in left]),
        "independent_sha256": digest_file(independent) if independent.is_file() else digest_value([asdict(item) for item in right]),
        "primary_members": len(left), "independent_members": len(right),
        "inventory_sha256": {
            "primary": digest_value([asdict(item) for item in left]),
            "independent": digest_value([asdict(item) for item in right]),
        },
        "missing": sorted(missing), "extra": sorted(extra), "differences": differences,
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["comparison_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--independent", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = compare(args.primary, args.independent)
    atomic_json(args.output, result)
    print(f"artifact reproducibility: {result['status']} ({len(result['differences'])} differences)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
