# SPDX-License-Identifier: LGPL-2.1-or-later
"""Configure, build, install, and verify Standard/Full/Worker profiles.

Unlike the historical batch file, this orchestration has no machine-specific
Visual Studio, SDK, cache, or drive paths.  It accepts a prepared environment,
records every command and log, fails on the first non-zero result, captures
profile-specific provenance, and proves that Worker contains no GUI payload.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from provenance import BuildProvenance, ProvenanceError, sha256


class ProfileBuildError(RuntimeError):
    pass


PROFILES = ("standard", "full", "worker")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class CommandRecord:
    name: str
    command: tuple[str, ...]
    returncode: int
    duration_s: float
    log: str

    def to_dict(self):
        return {
            "name": self.name,
            "command": list(self.command),
            "returncode": self.returncode,
            "duration_s": self.duration_s,
            "log": self.log,
        }


def _repo_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "CMakeLists.txt").is_file() and (candidate / "src" / "Mod" / "FoamCAD").is_dir():
            return candidate
    raise ProfileBuildError(f"could not locate repository from {start}")


def _tool(name: str, override: str = "") -> str:
    if override:
        path = shutil.which(override) or (override if Path(override).is_file() else "")
    else:
        path = shutil.which(name) or ""
    if not path:
        raise ProfileBuildError(f"required build tool not found: {override or name}")
    return str(Path(path).resolve())


def _build_environment(root: Path) -> dict[str, str]:
    """Return a deterministic dependency environment when the pixi lock is present."""
    environment = dict(os.environ)
    pixi = root / ".pixi" / "envs" / "default"
    if pixi.is_dir():
        roots = (
            pixi / "Library" / "bin",
            pixi / "Library" / "mingw-w64" / "bin",
            pixi,
            pixi / "DLLs",
        )
        existing = environment.get("PATH", "").split(os.pathsep)
        ordered = [str(path) for path in roots if path.is_dir()] + existing
        environment["PATH"] = os.pathsep.join(dict.fromkeys(ordered))
        environment["PYTHONHOME"] = str(pixi)
        environment["PYTHONNOUSERSITE"] = "1"
    return environment


def _run(name: str, command: list[str], *, cwd: Path, env: dict, log: Path) -> CommandRecord:
    started = time.monotonic()
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("COMMAND: " + json.dumps(command) + "\n")
        handle.flush()
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
    record = CommandRecord(
        name=name,
        command=tuple(command),
        returncode=completed.returncode,
        duration_s=time.monotonic() - started,
        log=str(log),
    )
    if completed.returncode:
        tail = "\n".join(log.read_text("utf-8", errors="replace").splitlines()[-80:])
        raise ProfileBuildError(f"{name} failed with {completed.returncode}:\n{tail}")
    return record


def _cache_value(cache: Path, key: str) -> str:
    prefix = key + ":"
    for line in cache.read_text("utf-8", errors="replace").splitlines():
        if line.startswith(prefix):
            return line.split("=", 1)[1] if "=" in line else ""
    return ""


def verify_profile(build: Path, install: Path, profile: str) -> dict:
    cache = build / "CMakeCache.txt"
    if not cache.is_file():
        raise ProfileBuildError(f"CMake cache is missing: {cache}")
    configured = _cache_value(cache, "FOAMCAD_PROFILE")
    if configured != profile:
        raise ProfileBuildError(f"build cache profile is {configured!r}, expected {profile!r}")
    command = install / "bin" / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
    if not command.is_file():
        raise ProfileBuildError(f"installed command binary is missing: {command}")
    gui_candidates = (
        install / "bin" / "FoamCAD.exe",
        install / "bin" / "FoamCAD",
        install / "Mod" / "FoamCAD" / "InitGui.py",
        install / "Mod" / "FoamCAD" / "Gui",
    )
    if profile == "worker":
        forbidden = [str(path) for path in gui_candidates if path.exists()]
        present = [str(path) for path in gui_candidates if path.exists()]
        if present:
            raise ProfileBuildError(f"Worker install contains GUI payload: {present}")
    else:
        if not (install / "Mod" / "FoamCAD" / "InitGui.py").is_file():
            raise ProfileBuildError(f"{profile} install is missing FoamCAD GUI registration")
        forbidden = []
    return {
        "profile": profile,
        "cache_profile": configured,
        "command_binary": str(command),
        "command_sha256": sha256(command),
        "foamcad_gui_present": (install / "Mod" / "FoamCAD" / "Gui").is_dir(),
        "observed_gui_candidates": [str(path) for path in gui_candidates if path.exists()],
        "forbidden": forbidden,
    }


def build_profile(
    root: Path,
    profile: str,
    *,
    build_root: Path,
    install_root: Path,
    evidence_root: Path,
    cmake: str,
    generator: str,
    config: str,
    jobs: int,
    production: bool,
    clean: bool,
    env: dict,
    extra_cmake: list[str],
) -> dict:
    if profile not in PROFILES:
        raise ProfileBuildError(f"unknown profile {profile!r}")
    build = build_root / profile
    install = install_root / profile
    evidence = evidence_root / profile
    if clean:
        for target, broad_root in ((build, build_root), (install, install_root)):
            resolved = target.resolve()
            if resolved.parent != broad_root.resolve():
                raise ProfileBuildError(f"refusing to clean unexpected path: {resolved}")
            if resolved.exists():
                shutil.rmtree(resolved)
    build.mkdir(parents=True, exist_ok=True)
    install.mkdir(parents=True, exist_ok=True)
    evidence.mkdir(parents=True, exist_ok=True)
    provenance = BuildProvenance.capture(
        root,
        profile=profile,
        production=production,
    )
    provenance.write(evidence / "build-provenance.json")
    commands = []
    configure = [
        cmake,
        "-S",
        str(root),
        "-B",
        str(build),
        "-G",
        generator,
        f"-DCMAKE_BUILD_TYPE={config}",
        f"-DCMAKE_INSTALL_PREFIX={install}",
        f"-DFOAMCAD_PROFILE={profile}",
        f"-DFOAMCAD_DEVELOPER_BUILD={'OFF' if production else 'ON'}",
        "-DBUILD_TESTING=ON",
        *(["-DBUILD_GUI=OFF"] if profile == "worker" else []),
        *extra_cmake,
    ]
    commands.append(_run("configure", configure, cwd=root, env=env, log=evidence / "configure.log"))
    commands.append(
        _run(
            "build",
            [cmake, "--build", str(build), "--config", config, "--parallel", str(jobs)],
            cwd=root,
            env=env,
            log=evidence / "build.log",
        )
    )
    commands.append(
        _run(
            "install",
            [cmake, "--install", str(build), "--config", config],
            cwd=root,
            env=env,
            log=evidence / "install.log",
        )
    )
    verification = verify_profile(build, install, profile)
    result = {
        "format": "foamcad.profile-build-evidence",
        "version": 1,
        "created_at": _now(),
        "profile": profile,
        "production": production,
        "build": str(build),
        "install": str(install),
        "provenance": provenance.to_dict(),
        "commands": [item.to_dict() for item in commands],
        "verification": verification,
        "ok": True,
    }
    (evidence / "result.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--profile", action="append", choices=PROFILES)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--install-root", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--cmake", default="cmake")
    parser.add_argument("--generator", default="Ninja")
    parser.add_argument("--config", default="Release")
    parser.add_argument("--jobs", type=int, default=max(1, os.cpu_count() or 1))
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--cmake-option", action="append", default=[])
    args = parser.parse_args(argv)
    root = _repo_root((args.root or Path(__file__)).resolve())
    profiles = args.profile or list(PROFILES)
    try:
        cmake = _tool("cmake", args.cmake)
        results = [
            build_profile(
                root,
                profile,
                build_root=args.build_root.resolve(),
                install_root=args.install_root.resolve(),
                evidence_root=args.evidence_root.resolve(),
                cmake=cmake,
                generator=args.generator,
                config=args.config,
                jobs=max(1, args.jobs),
                production=args.production,
                clean=args.clean,
                env=_build_environment(root),
                extra_cmake=args.cmake_option,
            )
            for profile in profiles
        ]
    except (ProfileBuildError, ProvenanceError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    summary = {
        "format": "foamcad.profile-build-matrix",
        "version": 1,
        "created_at": _now(),
        "profiles": results,
        "overall_ok": all(item["ok"] for item in results),
    }
    args.evidence_root.mkdir(parents=True, exist_ok=True)
    (args.evidence_root / "profile-build-matrix.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    print(f"profile builds: {len(results)}/{len(profiles)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
