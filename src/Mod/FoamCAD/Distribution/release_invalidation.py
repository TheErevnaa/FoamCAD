# SPDX-License-Identifier: LGPL-2.1-or-later
"""Determine which release evidence must be repeated after candidate inputs change."""

from __future__ import annotations

import argparse
import fnmatch
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures


class InvalidationError(RuntimeError):
    pass


DEFAULT_RULES = {
    "binary": ("package", "profiles", "corpus", "soak", "windows", "migration", "integration", "security", "licenses", "extensions", "confidentiality", "approvals"),
    "installer": ("package", "windows", "migration", "security", "licenses", "confidentiality", "approvals"),
    "source": ("profiles", "corpus", "soak", "integration", "security", "licenses", "confidentiality", "approvals"),
    "documentation": ("documentation", "licenses", "confidentiality", "approvals"),
    "policy": ("package", "profiles", "corpus", "soak", "windows", "migration", "integration", "security", "licenses", "extensions", "confidentiality", "documentation", "approvals"),
    "fixtures": ("corpus", "soak", "migration", "integration", "recovery", "approvals"),
    "extension-registry": ("extensions", "security", "licenses", "approvals"),
}


@dataclass(frozen=True)
class InputRecord:
    identifier: str
    category: str
    path: str
    size: int
    sha256: str


def _validate_specs(specs: list[dict]) -> list[dict]:
    if not specs or len(specs) > 100000:
        raise InvalidationError("input specs must contain between 1 and 100000 entries")
    result = []
    identifiers = set()
    paths = set()
    for index, item in enumerate(specs):
        if not isinstance(item, dict):
            raise InvalidationError(f"input spec {index} must be an object")
        identifier = str(item.get("identifier", "")).strip()
        category = str(item.get("category", "")).strip()
        path = str(item.get("path", "")).strip()
        if not identifier or identifier in identifiers:
            raise InvalidationError(f"missing or duplicate input identifier: {identifier!r}")
        if category not in DEFAULT_RULES:
            raise InvalidationError(f"unknown input category: {category!r}")
        if not path or path.casefold() in paths:
            raise InvalidationError(f"missing or duplicate input path: {path!r}")
        identifiers.add(identifier)
        paths.add(path.casefold())
        result.append({"identifier": identifier, "category": category, "path": path})
    return result


def capture(root: str | Path, specs: list[dict], *, revision: str) -> dict:
    root = Path(root).resolve()
    records = []
    for spec in _validate_specs(specs):
        relative = Path(spec["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise InvalidationError(f"unsafe input path: {relative}")
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise InvalidationError(f"input must be a regular non-symlink file: {relative}")
        records.append(InputRecord(
            spec["identifier"], spec["category"], relative.as_posix(),
            path.stat().st_size, digest_file(path),
        ))
    records.sort(key=lambda item: item.identifier.casefold())
    content = {
        "format": "foamcad.release-input-manifest", "version": 1,
        "revision": revision, "inputs": [asdict(item) for item in records],
    }
    return {
        **content, "created_ns": time.time_ns(), "input_count": len(records),
        "manifest_sha256": digest_value(content), "status": "captured",
    }


def _rule_map(policy: dict | None) -> dict[str, tuple[str, ...]]:
    if not policy:
        return DEFAULT_RULES
    raw_rules = policy.get("rules")
    if not isinstance(raw_rules, dict):
        raise InvalidationError("invalidation policy rules must be an object")
    rules = {}
    for category in DEFAULT_RULES:
        raw = raw_rules.get(category)
        if not isinstance(raw, list) or not raw or not all(isinstance(item, str) and item for item in raw):
            raise InvalidationError(f"invalid or missing invalidation rule: {category}")
        rules[category] = tuple(dict.fromkeys(raw))
    return rules


def compare(baseline_path: str | Path, current_path: str | Path, policy_path: str | Path | None = None) -> dict:
    baseline_path = Path(baseline_path).resolve()
    current_path = Path(current_path).resolve()
    baseline = load_json(baseline_path, expected_format="foamcad.release-input-manifest")
    current = load_json(current_path, expected_format="foamcad.release-input-manifest")
    policy = load_json(policy_path, expected_format="foamcad.release-invalidation-policy") if policy_path else None
    rules = _rule_map(policy)
    failures = []
    old = {str(item.get("identifier", "")): item for item in baseline.get("inputs", []) if isinstance(item, dict)}
    new = {str(item.get("identifier", "")): item for item in current.get("inputs", []) if isinstance(item, dict)}
    if len(old) != len(baseline.get("inputs", [])):
        failures.append("baseline contains duplicate or invalid input identifiers")
    if len(new) != len(current.get("inputs", [])):
        failures.append("current manifest contains duplicate or invalid input identifiers")
    changes = []
    invalidated = set()
    for identifier in sorted(set(old) | set(new), key=str.casefold):
        before = old.get(identifier)
        after = new.get(identifier)
        if before is None:
            change = "added"
            category = str(after.get("category", ""))
        elif after is None:
            change = "removed"
            category = str(before.get("category", ""))
        elif before.get("category") != after.get("category") or before.get("path") != after.get("path"):
            change = "identity-changed"
            category = str(after.get("category", ""))
            previous_category = str(before.get("category", ""))
            invalidated.update(rules.get(previous_category, ()))
        elif before.get("sha256") != after.get("sha256") or before.get("size") != after.get("size"):
            change = "content-changed"
            category = str(after.get("category", ""))
        else:
            continue
        affected = rules.get(category)
        if not affected:
            failures.append(f"changed input has no invalidation rule: {identifier} ({category})")
            affected = ()
        invalidated.update(affected)
        changes.append({
            "identifier": identifier, "change": change, "category": category,
            "before_sha256": str(before.get("sha256", "")) if before else "",
            "after_sha256": str(after.get("sha256", "")) if after else "",
            "invalidates": list(affected),
        })
    result = {
        "format": "foamcad.release-invalidation", "version": 1,
        "created_ns": time.time_ns(),
        "baseline": str(baseline_path), "baseline_sha256": digest_file(baseline_path),
        "current": str(current_path), "current_sha256": digest_file(current_path),
        "revision_changed": baseline.get("revision") != current.get("revision"),
        "changes": changes, "invalidated_evidence": sorted(invalidated),
        "requires_requalification": bool(changes),
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["invalidation_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    snapshot = sub.add_parser("capture")
    snapshot.add_argument("--root", type=Path, required=True)
    snapshot.add_argument("--spec", type=Path, required=True)
    snapshot.add_argument("--revision", required=True)
    snapshot.add_argument("--output", type=Path, required=True)
    diff = sub.add_parser("compare")
    diff.add_argument("--baseline", type=Path, required=True)
    diff.add_argument("--current", type=Path, required=True)
    diff.add_argument("--policy", type=Path)
    diff.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "capture":
        spec = load_json(args.spec)
        result = capture(args.root, spec.get("inputs", []), revision=args.revision)
    else:
        result = compare(args.baseline, args.current, args.policy)
    atomic_json(args.output, result)
    print(f"release invalidation {args.command}: {result['status']}")
    return 0 if result["status"] in {"captured", "pass"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
