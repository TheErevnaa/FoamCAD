#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Build any target of a build tree, one build at a time.

Ninja has no lock of its own: two builds of one tree at once write
`.ninja_log`/`.ninja_deps` together and leave them truncated ("premature end
of file"), which recompiles Base/App/Gui (BUG-110). Every build -- FoamCAD,
FoamGui, AssemblyApp, all -- goes through this script, which holds an OS
file lock on `<build>/.foamcad_build.lock` for the whole build. The OS drops
the lock when the process ends, so a killed build never leaves it stale.

Before a build that compiles or links (any target but the copy-only FoamCAD
target) it also checks, so the failure is not a late LNK1104 (BUG-247):

* no output image (`bin/*.exe|dll|pyd`, `Mod/**/*.pyd`) is held open by a
  running process -- it refuses and names the files and PIDs. A process stuck
  in the kernel can hold them after it was terminated (BUG-258);
  `--move-locked` then renames each held file to `<name>.stale-zombie` (never
  deletes), copies it back to its own name, reports both and builds;
* (also for the FoamCAD target, and every build that copies it) no program runs
  from the build's bin: copying Python files under a running FoamCAD broke that
  session (BUG-2165) -- it refuses and names the PIDs;
* the MSVC environment is set up: if `cl` is not on PATH (or INCLUDE/LIB are
  unset) it loads `vcvars64.bat` from the Visual Studio found by vswhere, as
  `Build-FoamCAD.ps1` does, and refuses if there is none.

    python Distribution/locked_build.py [--build-dir build/release] [target ...]
    python Distribution/locked_build.py --move-locked FoamGui
    python Distribution/locked_build.py --repair   # rewrite a damaged log/deps
    python Distribution/locked_build.py --repair-copies   # drop divergent FoamCAD copies, rebuild

Copy integrity (BUG-272/414): before a build that copies FoamCAD it deletes
build copies whose content differs from src (so ninja re-copies them whatever
their mtime); after it, it verifies every file CMakeLists copies, writes
`<build>/Mod/FoamCAD/.build_manifest.json` (path -> sha256) and exits 3 naming
the files that still differ. See build_integrity.py.

Programme lock (BUG-700): it also takes SHARED.lock itself (dirlock.py), reentrant when the caller
already holds it (`FOAMCAD_LOCK_OWNER=<name>` matching owner.txt, or a hand-made lock), so a build
never runs beside another agent's build or headless check even if the caller forgot the lock.

Complete builds (BUG-2505, 2400, 2405): a build that names a C++ target also builds `all`, so every module and
`*_tests_run` binary that links a changed library is relinked; a link that fails with LNK1104 (a process opened
an output after the check) is checked again and retried; and every compiling build ends with an import probe of
every shipped module (FoamCADCmd) and `--gtest_list_tests` of every test binary, exiting 4 when one fails to load.

Run it from `foamcad-src`. Exits with cmake's code, 2 when it refuses, 3 when the copies differ, 4 when the
import probe fails.
"""
import argparse
import csv
import io
import msvcrt
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_integrity  # noqa: E402
import dirlock  # noqa: E402

LOCK_NAME = ".foamcad_build.lock"
COPY_ONLY_TARGETS = {"FoamCAD"}  # fc_copy_sources only: compiles and links nothing
STALE_SUFFIX = ".stale-zombie"
LINK_RETRIES = 2  # BUG-2505: another process may load a held file again between the move and the link
EXIT_PROBE = 4

# BUG-2505: imports every App module and loads (LoadLibrary, no init) every Gui module of the build in FoamCADCmd.
# A module linked against an older library fails here with "The specified procedure could not be found".
_PROBE = r'''
import ctypes, importlib, os, sys
mods = [p for p in os.environ["FOAMCAD_PROBE_MODULES"].split(os.pathsep) if p]
for d in sorted({os.path.dirname(p) for p in mods}):
    os.add_dll_directory(d)
lines = []
for path in sorted(mods, key=lambda p: ("Gui" in os.path.basename(p), p)):
    name = os.path.splitext(os.path.basename(path))[0]
    try:
        if "Gui" in name:
            ctypes.WinDLL(path)
        else:
            importlib.import_module(name)
        lines.append("OK   " + name)
    except Exception as exc:
        lines.append("FAIL %s: %s" % (name, str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__))
with open(os.environ["FOAMCAD_PROBE_RESULT"], "w", encoding="utf-8") as handle:
    handle.write("\n".join(lines) + "\n")
'''


@contextmanager
def build_lock(build_dir, poll=2.0, report=print):
    """Hold the build tree's lock; waits while another build holds it."""
    handle = open(Path(build_dir) / LOCK_NAME, "a+b")
    try:
        waited = False
        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if not waited:
                    report("locked_build: another build holds %s; waiting" % LOCK_NAME)
                    waited = True
                time.sleep(poll)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


def output_images(build_dir):
    root = Path(build_dir)
    images = [p for p in (root / "bin").glob("*") if p.suffix.lower() in (".exe", ".dll", ".pyd")]
    return sorted(images + list((root / "Mod").rglob("*.pyd")))


def is_held(path):
    """A mapped exe/dll/pyd cannot be opened for writing while a process runs it."""
    try:
        open(path, "r+b").close()
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def held_images(build_dir, probe=is_held):
    return [p for p in output_images(build_dir) if probe(p)]


def _run(command):
    return subprocess.run(command, capture_output=True, text=True, errors="replace").stdout


def processes_holding(build_dir, held, run=_run):
    """{pid: image name} for processes started from the build's bin or with a held module loaded."""
    found = {}
    bin_dir = str((Path(build_dir) / "bin").resolve()).lower()
    listing = run(["powershell", "-NoProfile", "-Command",
                   "Get-CimInstance Win32_Process | ForEach-Object "
                   "{ '{0}|{1}|{2}' -f $_.ProcessId, $_.Name, $_.ExecutablePath }"])
    for line in listing.splitlines():
        pid, _, rest = line.strip().partition("|")
        name, _, exe = rest.partition("|")
        if pid.isdigit() and exe and os.path.dirname(exe).lower() == bin_dir:
            found[int(pid)] = name
    paths = {os.path.normcase(os.path.abspath(p)) for p in held if p.suffix.lower() in (".dll", ".pyd")}
    candidates = {}
    for module in sorted({os.path.basename(p) for p in paths}):
        rows = csv.reader(io.StringIO(run(["tasklist", "/m", module, "/fo", "csv", "/nh"])))
        for row in rows:
            if len(row) >= 2 and row[1].isdigit():
                candidates[int(row[1])] = row[0]
    if candidates:
        # BUG-2392: `tasklist /m` matches the module NAME, so a process that loaded a same-named module
        # from another folder (a copy of the build) was named. Keep only those holding one of these paths;
        # a process whose modules cannot be read stays named, since refusing a build is the safe side.
        listing = run(["powershell", "-NoProfile", "-Command",
                       "foreach ($i in @(%s)) { try { (Get-Process -Id $i -ErrorAction Stop).Modules | "
                       "ForEach-Object { '{0}|{1}' -f $i, $_.FileName } } catch { '{0}|?' -f $i } }"
                       % ",".join(str(pid) for pid in sorted(candidates))])
        for line in listing.splitlines():
            pid, _, path = line.strip().partition("|")
            if pid.isdigit() and int(pid) in candidates and (
                    path == "?" or os.path.normcase(os.path.abspath(path)) in paths):
                found[int(pid)] = candidates[int(pid)]
    return found


def move_aside(path, report=print):
    """Rename a held file out of the way (never delete) and put a copy back under its name."""
    target = Path(str(path) + STALE_SUFFIX)
    n = 2
    while target.exists():
        target = Path("%s%s-%d" % (path, STALE_SUFFIX, n))
        n += 1
    os.replace(path, target)
    shutil.copy2(target, path)
    report("locked_build: moved held %s -> %s and copied it back" % (path, target.name))
    return target


def _vcvars64():
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                   "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not vswhere.is_file():
        return None
    root = _run([str(vswhere), "-latest", "-prerelease", "-products", "*", "-requires",
                 "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                 "-property", "installationPath"]).strip().splitlines()
    bat = Path(root[0], "VC", "Auxiliary", "Build", "vcvars64.bat") if root else None
    return bat if bat and bat.is_file() else None


def _vcvars_env(bat, environ):
    out = subprocess.run('cmd /d /s /c ""%s" >nul && set"' % bat, capture_output=True,
                         text=True, errors="replace", env=environ).stdout
    env = dict(environ)
    for line in out.splitlines():
        key, sep, value = line.partition("=")
        if sep and key:
            env[key] = value
    return env


def has_msvc(environ):
    return bool(shutil.which("cl", path=environ.get("PATH", ""))
                and environ.get("INCLUDE") and environ.get("LIB"))


def msvc_env(environ, find_vcvars=_vcvars64, load=_vcvars_env, report=print):
    """The environment to build with, or None when no MSVC toolchain can be set up."""
    if has_msvc(environ):
        return environ
    bat = find_vcvars()
    if bat is None:
        return None
    report("locked_build: cl.exe not set up; loading %s" % bat)
    env = load(bat, environ)
    return env if has_msvc(env) else None


def preflight(build_dir, targets, move_locked=False, environ=None, probe=is_held,
              holders=processes_holding, setup_msvc=msvc_env, report=print):
    """(environment, None) to build with, or (None, reason) to refuse."""
    environ = dict(os.environ if environ is None else environ)
    if copies_cover_foamcad(targets):
        running = holders(build_dir, [])
        if running:
            # BUG-2165: swapping the .py files under a running FoamCAD left it on mixed
            # bytecode ("SystemError: unknown opcode") and looping on caught faults.
            return None, (
                "FoamCAD is running from this build; replacing its Python files under it "
                "breaks the running session.\n  processes: %s\nSave and close them, then build."
                % ", ".join("%s (PID %d)" % (name, pid) for pid, name in sorted(running.items())))
    if targets and set(targets) <= COPY_ONLY_TARGETS:
        return environ, None
    held = held_images(build_dir, probe)
    if held:
        if not move_locked:
            pids = holders(build_dir, held)
            return None, (
                "build outputs are held open by a running process; the link would fail "
                "with LNK1104.\n  held: %s\n  processes: %s\n"
                "Close those processes, or pass --move-locked to rename the held files to "
                "*%s (kept, not deleted) and build anyway."
                % (", ".join(str(p) for p in held),
                   ", ".join("%s (PID %d)" % (name, pid) for pid, name in sorted(pids.items()))
                   or "none found by image path or loaded module",
                   STALE_SUFFIX))
        for path in held:
            move_aside(path, report)
    env = setup_msvc(environ, report=report)
    if env is None:
        return None, ("cl.exe/link.exe are not set up (no cl on PATH, or INCLUDE/LIB unset) "
                      "and no Visual Studio with the C++ x64 tools was found by vswhere. "
                      "Run from a VS x64 developer shell, or install the VS Build Tools.")
    return env, None


def copies_cover_foamcad(targets):
    return not targets or "FoamCAD" in targets or "all" in targets


def compiles(targets):
    return not targets or not set(targets) <= COPY_ONLY_TARGETS


def build_targets(targets):
    """The targets to build: a named C++ target is followed by `all` (BUG-2505, 2400, 2405).

    A header or exported-symbol change in a named library leaves every unnamed module that links it (and the
    `*_tests_run` binaries) on the old symbols; `all` relinks whatever depends on what changed."""
    if compiles(targets) and targets and "all" not in targets:
        return list(targets) + ["all"]
    return list(targets)


def run_build(command, env):
    """Run cmake, echoing its output; (exit code, True when a link failed with LNK1104)."""
    proc = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    held = False
    sys.stdout.flush()
    for line in proc.stdout:  # bytes, passed through as they are
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
        held = held or b"LNK1104" in line
    return proc.wait(), held


def import_probe(build_dir, env, run=subprocess.run):
    """Failure lines ([] when every shipped module and test binary loads) -- BUG-2505, 2400, 2405."""
    root = Path(build_dir).resolve()
    modules = [str(p) for p in output_images(root) if p.suffix.lower() == ".pyd"]
    failures = []
    with tempfile.TemporaryDirectory(prefix="foamcad-import-probe-") as tmp:
        script, result = Path(tmp) / "import_probe.py", Path(tmp) / "result.txt"
        script.write_text(_PROBE, encoding="utf-8")
        probe_env = dict(env, FOAMCAD_PROBE_MODULES=os.pathsep.join(modules), FOAMCAD_PROBE_RESULT=str(result))
        try:
            proc = run([str(root / "bin" / "FoamCADCmd.exe"), str(script)], env=probe_env,
                       capture_output=True, text=True, errors="replace", timeout=300)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
        lines = result.read_text(encoding="utf-8").splitlines() if result.is_file() else []
        failures += [line for line in lines if not line.startswith("OK ")]
        if len(lines) != len(modules):
            failures.append("FAIL FoamCADCmd probe: %d of %d modules reported (rc=%s)" % (len(lines), len(modules), rc))
    dirs = [str(root / "bin")] + sorted({os.path.dirname(p) for p in modules})  # the Mod libraries they link
    test_env = dict(env, PATH=os.pathsep.join(dirs + [env.get("PATH", "")]))
    for exe in sorted((root / "bin").glob("*_tests_run.exe")):
        try:
            rc = run([str(exe), "--gtest_list_tests"], env=test_env, capture_output=True, timeout=120).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
        if rc != 0:
            failures.append("FAIL %s --gtest_list_tests: rc=%s" % (exe.name, rc))
    return failures


def _module_dirs(build_dir):
    src = Path("src") / "Mod" / "FoamCAD"
    if not (src / "CMakeLists.txt").is_file():
        src = Path(__file__).resolve().parents[1]
    return src, Path(build_dir) / "Mod" / "FoamCAD"


def verify_copies(build_dir, report=print, write=True):
    """Check (and record) that the build copies equal src; True when they do."""
    src, bld = _module_dirs(build_dir)
    if not bld.is_dir():
        return True
    if write:
        manifest, result = build_integrity.write_manifest(src, bld, build_tree=build_dir)
        report("locked_build: manifest %s (%d files, tree %s)" % (
            build_integrity.MANIFEST_NAME, len(manifest["files"]), manifest["tree_digest"][:16]))
    else:
        result = build_integrity.compare(src, bld, build_tree=build_dir)
    if build_integrity.is_fresh(result):
        return True
    report("locked_build: build copy differs from src after the build\n"
           + build_integrity.describe(result))
    return False


def main(argv=None):
    try:
        with dirlock.acquire(dirlock.shared_lock_path(), script="locked_build.py"):
            return _main(argv)
    except dirlock.LockTimeout as exc:
        print("locked_build: refusing to build: %s" % exc, file=sys.stderr)
        return 2


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--build-dir", default=os.path.join("build", "release"))
    parser.add_argument("--repair", action="store_true",
                        help="rewrite .ninja_log and .ninja_deps (ninja -t recompact)")
    parser.add_argument("--move-locked", action="store_true",
                        help="rename held output images to *%s (never deleted), copy them "
                             "back and build" % STALE_SUFFIX)
    parser.add_argument("--repair-copies", action="store_true",
                        help="delete build copies of FoamCAD files that differ from src "
                             "(whatever their mtime), then build the FoamCAD target")
    parser.add_argument("--keep-going", action="store_true",
                        help="pass -k 0 to ninja: compile every file and report all errors")
    parser.add_argument("targets", nargs="*")
    args = parser.parse_args(argv)
    if not Path(args.build_dir).is_dir():
        parser.error("no build tree at %s" % args.build_dir)
    if args.repair:
        with build_lock(args.build_dir):
            return subprocess.call(["ninja", "-C", args.build_dir, "-t", "recompact"])
    if args.repair_copies and not args.targets:
        args.targets = ["FoamCAD"]
    targets = build_targets(args.targets)
    command = ["cmake", "--build", args.build_dir] + (["--target"] + targets if targets else [])
    if args.keep_going:
        command += ["--", "-k", "0"]
    if targets != args.targets:
        print("locked_build: building %s, then all: a C++ change reaches every module that links it (BUG-2505)"
              % " ".join(args.targets), flush=True)
    with build_lock(args.build_dir):
        env, refusal = preflight(args.build_dir, args.targets, args.move_locked)
        if refusal:
            print("locked_build: refusing to build: " + refusal, file=sys.stderr)
            return 2
        covers = copies_cover_foamcad(args.targets)
        if covers:
            src, bld = _module_dirs(args.build_dir)
            if bld.is_dir():
                build_integrity.repair_copies(src, bld, build_tree=args.build_dir)
        for attempt in range(LINK_RETRIES + 1):
            code, held = run_build(command, env)
            if code == 0 or not held or attempt == LINK_RETRIES:
                break
            # BUG-2505: a process (another project's host) loaded an output after the preflight; check again
            # (refuse, or move it aside again with --move-locked) and link once more.
            print("locked_build: LNK1104: an output was opened after the check; checking again (retry %d of %d)"
                  % (attempt + 1, LINK_RETRIES), flush=True)
            env, refusal = preflight(args.build_dir, args.targets, args.move_locked, environ=env)
            if refusal:
                print("locked_build: refusing to build: " + refusal, file=sys.stderr)
                return 2
        if code == 0 and covers and not verify_copies(args.build_dir):
            # BUG-1743: a file edited between the copy step and the check is a race, not a broken build. Build
            # once more (the copies catch up with src) and judge again; a second difference is real.
            print("locked_build: build copy differs from src; rebuilding once to rule out an edit made during the build")
            build_integrity.repair_copies(src, bld, build_tree=args.build_dir)
            code, _held = run_build(command, env)
            if code == 0 and not verify_copies(args.build_dir):
                return 3
        if code == 0 and compiles(args.targets):
            failures = import_probe(args.build_dir, env)
            if failures:
                print("locked_build: import probe FAILED (the build is not usable):\n  " + "\n  ".join(failures),
                      file=sys.stderr)
                return EXIT_PROBE
            print("locked_build: import probe: every shipped module and *_tests_run binary loads", flush=True)
        return code


if __name__ == "__main__":
    sys.exit(main())
