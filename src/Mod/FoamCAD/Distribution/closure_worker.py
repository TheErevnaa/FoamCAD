# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offline worker for a leased FoamCAD production-closure request bundle."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from control_executor import execute_recipe  # noqa: E402
from foamcad.release.control import ControlError  # noqa: E402
from foamcad.release.control_bundle import extract_request, inspect_bundle  # noqa: E402
from foamcad.release.control_codec import lease_from_dict, spec_from_dict  # noqa: E402
from foamcad.release.control_recipe import recipe_from_dict  # noqa: E402
from foamcad.release.model import atomic_json, load_json  # noqa: E402


def _tools(values: list[str]) -> dict[str, str]:
    result = {}
    for value in values:
        if "=" not in value:
            raise ControlError(f"tool must be ALIAS=PATH: {value}")
        alias, path = value.split("=", 1)
        if not alias or not path or alias in result:
            raise ControlError(f"tool alias is empty or duplicated: {alias}")
        result[alias] = path
    return result


def command_inspect(args) -> int:
    print(json.dumps(inspect_bundle(args.bundle, expected_direction="request"), indent=2, sort_keys=True))
    return 0


def command_run(args) -> int:
    bundle = args.bundle.resolve()
    output = args.output.resolve()
    if output.exists():
        raise ControlError(f"worker output already exists: {output}")
    output.mkdir(parents=True)
    workspace = output / "workspace"
    workspace.mkdir()
    extracted = output / "request"
    audit = extract_request(bundle, extracted)
    request = load_json(extracted / "request.json")
    if not isinstance(request, dict):
        raise ControlError("worker request must be an object")
    if request.get("format") != "foamcad.closure-worker-request" or request.get("version") != 1:
        raise ControlError("unsupported closure worker request")
    spec = spec_from_dict(request.get("campaign"))
    lease = lease_from_dict(request.get("lease"))
    recipe = recipe_from_dict(request.get("recipe"))
    if audit.get("lease_sha256") != lease.lease_sha256:
        raise ControlError("bundle manifest lease differs from request")
    for name in ("input", "work", "output", "logs"):
        (workspace / name).mkdir()
    request_input = extracted / "input"
    if request_input.is_dir():
        for source in sorted(request_input.rglob("*")):
            if source.is_symlink():
                raise ControlError(f"request input contains symlink: {source}")
            if not source.is_file():
                continue
            relative = source.relative_to(request_input)
            destination = workspace / "input" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
    execution = execute_recipe(
        spec,
        lease,
        recipe,
        workspace=workspace,
        allowed_tools=_tools(args.tool),
    )
    atomic_json(output / "execution.json", execution)
    result = {
        "format": "foamcad.closure-worker-run",
        "version": 1,
        "bundle": audit,
        "execution": execution,
        "output": str(output),
        "decision": execution["decision"],
    }
    atomic_json(output / "worker-run.json", result)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if execution["decision"] == "pass" else 2


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="verify and describe a request bundle")
    inspect.add_argument("--bundle", type=Path, required=True)
    inspect.set_defaults(handler=command_inspect)
    run = sub.add_parser("run", help="extract and execute a request bundle")
    run.add_argument("--bundle", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--tool", action="append", default=[], help="allow executable alias as ALIAS=PATH")
    run.set_defaults(handler=command_run)
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.handler(args)
    except (ControlError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"closure worker error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

