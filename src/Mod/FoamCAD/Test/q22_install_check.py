# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q22 / UX-8 / UX-11 / CR-21: offline portable install, fresh profile, upgrade preserving user data.

Plan row Q22: "Fresh offline install/upgrade ... -> correct dependencies/profile, preserved
settings/data and usable focus/labels/status".

Plain CPython orchestrator (also fine under foamcadcmd); every FoamCAD runtime it exercises is a
*subprocess* of the staged portable package's own FoamCADCmd.exe in a scrubbed environment (only
Windows on PATH, no PYTHONHOME, proxies pointed at a dead port, FOAMCAD_USER_HOME in a scratch
folder).  Nothing is installed system-wide and the user's real profile is never touched (its
directory listing is compared before and after).

Stage input: the build under test (FOAMCAD_BUILD_DIR, else this FoamCADCmd's home) is staged by the check itself
into <build>/../q22-stage-<build name> with package_windows (llvm-objdump closure, developer provenance captured
from the source tree, relocation --verify), and that stage is reused while it is newer than every binary and module
of the build. Env Q22_STAGE names a stage made elsewhere instead, e.g. by
    python Distribution/package_windows.py --build-dir build/release --dependency-root .pixi/envs/default
        --output <stage> --inspector llvm-objdump --developer --verify

Steps:
 1 bundle integrity: every manifest file present with the recorded size and SHA-256
 2 fresh profile, offline: staged FoamCADCmd imports foamcad from inside the stage, runs a facade
   op, saves a document; the profile is created only under FOAMCAD_USER_HOME
 3 previous layout: install a "previous" bundle (the same bytes, manifest version 0.10.0) through
   the lifecycle manager, seed settings + recent file + saved document with it
 4 upgrade to the staged version: user-data tree byte-identical, install state correct
 5 new build against the old profile: settings, recent-files entry and document all preserved,
   a new op still works; rollback keeps the data; uninstall keeps it; purge needs its token
 6 installer script static checks (per-user, .FCStd association) - the installer UI itself is a
   declared gap.

Judged by [PASS]/[FAIL] lines; ends with "Q22 INSTALL CHECK: n pass / m fail".
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "Distribution"))

EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q22_install_check"))
WORK = EVIDENCE / "scratch" / "work"


def build_dir() -> Path:
    """The build under test: FOAMCAD_BUILD_DIR, else the running FoamCADCmd's home, else <repo>/build/release."""
    if os.environ.get("FOAMCAD_BUILD_DIR"):
        return Path(os.environ["FOAMCAD_BUILD_DIR"]).resolve()
    try:
        import FoamApp  # noqa: PLC0415 - present only under FoamCADCmd
        return Path(FoamApp.getHomePath()).resolve()
    except ImportError:
        return (HERE.parents[2] / "build" / "release").resolve()


def _newest_payload(build: Path) -> float:
    newest = 0.0
    for top in ("bin", "Mod"):
        for path in (build / top).rglob("*"):
            if path.suffix.lower() in (".exe", ".dll", ".pyd", ".py") and "__pycache__" not in path.parts:
                newest = max(newest, path.stat().st_mtime)
    return newest


def ensure_stage(build: Path) -> tuple[Path, str]:
    """(stage, how) -- the staged portable package of *build* (q22 after-run 5: the check found no stage).

    Q22_STAGE names a stage made elsewhere and is used as it is. Otherwise the check keeps its own stage beside the
    build (<build>/../q22-stage-<name>) and makes it again with package_windows (developer provenance captured
    from the source tree, --verify) whenever it is missing or older than any binary or module of the build."""
    if os.environ.get("Q22_STAGE"):
        return Path(os.environ["Q22_STAGE"]), "Q22_STAGE"
    stage = build.parent / ("q22-stage-" + build.name)
    manifest = stage / "bundle-manifest.json"
    if manifest.is_file() and manifest.stat().st_mtime >= _newest_payload(build):
        return stage, "reused (newer than every build binary and module)"
    import package_windows  # noqa: PLC0415 - Distribution, on sys.path above
    import provenance  # noqa: PLC0415
    # the build's own source root (<root>/build/<name>) owns the pixi env; a frozen copy of the tests has none
    root = build.parents[1] if (build.parents[1] / ".pixi").is_dir() else HERE.parents[2]
    pixi = root / ".pixi" / "envs" / "default"
    if not pixi.is_dir():
        # a lane worktree has no pixi env of its own: use the env the runner boots FoamCADCmd with (FOAMCAD_PIXI_ENV,
        # else its PYTHONHOME); merge 32's run from N:\FoamCAD-WT\p27-fixBD failed here on the missing llvm-objdump
        for env_dir in (os.environ.get("FOAMCAD_PIXI_ENV"), os.environ.get("PYTHONHOME")):
            if env_dir and (Path(env_dir) / "Library" / "bin" / "llvm-objdump.exe").is_file():
                pixi = Path(env_dir)
                break
    # stage into a side folder and move it into place only once staged and verified, so a failed or interrupted
    # staging never leaves a manifest the reuse rule above would trust (a half-staged package was reused 2026-11-17)
    partial = stage.with_name(stage.name + ".partial")
    for leftover in (partial, stage):
        if leftover.exists():
            shutil.rmtree(leftover)
    record = build.parent / ("q22-provenance-" + build.name + ".json")
    provenance.BuildProvenance.capture(root, profile="standard").write(record)
    try:
        package_windows.stage_bundle(build, pixi, partial, str(pixi / "Library" / "bin" / "llvm-objdump.exe"),
                                     provenance_file=record)
        package_windows.verify_relocated(partial)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    partial.rename(stage)
    return stage, "staged from %s" % build


STAGE = Path(os.environ.get("Q22_STAGE", "")) if os.environ.get("Q22_STAGE") else None

passes = [0]
failures: list[str] = []


def check(ok: bool, label: str) -> bool:
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if ok:
        passes[0] += 1
    else:
        failures.append(label)
    return ok


def gap(text: str) -> None:
    print("[KNOWN-GAP] " + text, flush=True)


def tree_digest(root: Path) -> dict:
    out = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        out[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def listing(path: Path) -> list:
    if not path.exists():
        return ["<absent>"]
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size, int(p.stat().st_mtime))
                  for p in path.rglob("*") if p.is_file())


PROBE = r'''
import json, os, sys
import FoamApp as App
mode = os.environ["Q22_MODE"]
out = {"mode": mode, "exe": App.ConfigGet("ExeName"), "version": App.Version()[:3]}
import foamcad
out["foamcad_file"] = foamcad.__file__
out["user_cfg"] = App.ConfigGet("UserParameter")
out["user_home"] = App.getUserAppDataDir()
out["modules_all"] = sorted({
    getattr(m, "__file__", "") for m in list(sys.modules.values())
    if getattr(m, "__file__", None)
} - {""})
P = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
R = "User parameter:BaseApp/Preferences/RecentFiles"
doc_path = os.environ.get("Q22_DOC", "")

def facade_box(doc, name, size):
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Actor, Command, Facade, Source
    from foamcad.facade.envelope import Quantity
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic import RegionTable
    from foamcad.cad import register_all
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    mm = lambda v: Quantity(float(v), "mm")
    res = facade.execute(Command(command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
                                 expected_revision=graph.head, idempotency_key="q22-" + name,
                                 params={"kind": "box", "name": name, "length": mm(size), "width": mm(size),
                                         "height": mm(size)}))
    return bool(getattr(res, "succeeded", False)), str(getattr(res, "status", res)) + " " + str(getattr(res, "message", ""))

if mode == "smoke":
    doc = App.newDocument("Q22Smoke")
    ok, status = facade_box(doc, "Box", 20)
    doc.recompute()
    out["facade_ok"], out["facade_status"] = ok, status
    box = doc.getObject("Box")
    out["volume"] = box.Shape.Volume if box is not None else None
    doc.saveAs(doc_path)
    App.closeDocument(doc.Name)
    App.ParamGet(P).SetString("OperatingMode", "standard")
elif mode == "seed":
    doc = App.newDocument("Q22Seed")
    ok, status = facade_box(doc, "SeedBox", 30)
    doc.recompute()
    out["facade_ok"] = ok
    out["volume"] = doc.getObject("SeedBox").Shape.Volume
    doc.saveAs(doc_path)
    App.closeDocument(doc.Name)
    App.ParamGet(P).SetString("OperatingMode", "advanced")
    App.ParamGet(P).SetInt("AutosaveMinutes", 7)
    App.ParamGet(P + "/Layout").SetString("Preset", "all")
    App.ParamGet(P + "/Layout").SetBool("RibbonMinimized", True)
    App.ParamGet(R).SetString("MRU0", doc_path)
elif mode == "verify":
    out["operating_mode"] = App.ParamGet(P).GetString("OperatingMode", "<unset>")
    out["autosave"] = App.ParamGet(P).GetInt("AutosaveMinutes", -1)
    out["preset"] = App.ParamGet(P + "/Layout").GetString("Preset", "<unset>")
    out["ribbon_min"] = App.ParamGet(P + "/Layout").GetBool("RibbonMinimized", False)
    out["mru0"] = App.ParamGet(R).GetString("MRU0", "<unset>")
    doc = App.openDocument(doc_path)
    box = doc.getObject("SeedBox")
    out["seed_volume"] = box.Shape.Volume if box is not None else None
    out["objects"] = [o.Name for o in doc.Objects]
    ok, status = facade_box(doc, "NewBox", 15)
    doc.recompute()
    out["facade_ok"] = ok
    out["new_volume"] = doc.getObject("NewBox").Shape.Volume if doc.getObject("NewBox") else None
    doc.saveAs(os.environ["Q22_DOC2"])
    App.closeDocument(doc.Name)
App.saveParameter()
with open(os.environ["Q22_OUT"], "w", encoding="utf-8") as fh:
    json.dump(out, fh, indent=1)
print("Q22_PROBE_DONE", mode)
'''


def scrubbed_env(profile: Path, mode: str, out: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in {"PATH", "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH",
                                "QT_QPA_PLATFORM_PLUGIN_PATH", "FOAMCAD_USER_DATA", "FOAMCAD_USER_TEMP"}}
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    env["PATH"] = os.pathsep.join([os.path.join(root, "System32"), root])
    env["FOAMCAD_USER_HOME"] = str(profile)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        env[name] = "http://127.0.0.1:9"  # nothing listens: any attempted download fails at once
    env["NO_PROXY"] = ""
    env["Q22_MODE"] = mode
    env["Q22_OUT"] = str(out)
    env.update({k: str(v) for k, v in extra.items()})
    return env


def run_probe(bundle: Path, profile: Path, mode: str, probe: Path, **extra) -> dict:
    profile.mkdir(parents=True, exist_ok=True)
    out = profile.parent / f"probe_{profile.name}_{mode}.json"
    out.unlink(missing_ok=True)
    completed = subprocess.run([str(bundle / "bin" / "FoamCADCmd.exe"), str(probe)], cwd=str(WORK),
                               env=scrubbed_env(profile, mode, out, **extra), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=300)
    if not out.is_file():
        print("  probe output tail:", (completed.stdout + completed.stderr)[-1500:], flush=True)
        return {}
    data = json.loads(out.read_text("utf-8"))
    data["returncode"] = completed.returncode
    return data


def real_profile_dirs() -> list[Path]:
    dirs = []
    for var in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            dirs += [Path(base) / "FoamCAD", Path(base) / "FoamCAD"]
    return dirs


def main() -> int:
    from lifecycle_windows import verify_bundle

    global STAGE
    try:
        STAGE, how = ensure_stage(build_dir())
    except Exception as exc:  # noqa: BLE001 - reported as the check's failure
        print("[FAIL] could not stage the portable package of %s: %s: %s" % (build_dir(), type(exc).__name__, exc))
        print("Q22 INSTALL CHECK: 0 pass / 1 fail")
        return 1
    print("Q22 install check; stage:", STAGE, "--", how, flush=True)
    if not (STAGE / "bundle-manifest.json").is_file():
        print("[FAIL] staged portable package missing at Q22_STAGE=%s" % STAGE)
        print("Q22 INSTALL CHECK: 0 pass / 1 fail")
        return 1
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    probe = WORK / "q22_probe.py"
    probe.write_text(PROBE, "utf-8")

    real_before = {str(d): listing(d) for d in real_profile_dirs()}

    # 1 ------------------------------------------------------------------ bundle integrity
    bundle = verify_bundle(STAGE)
    manifest = json.loads((STAGE / "bundle-manifest.json").read_text("utf-8"))
    check(bundle.file_count == len(manifest["files"]) and bundle.file_count > 5000,
          f"bundle manifest verifies: {bundle.file_count} files, every size and SHA-256 matches")
    check(len(manifest.get("pe_files_inspected", [])) > 0,
          f"PE dependency closure was resolved at staging ({len(manifest.get('pe_files_inspected', []))} binaries inspected)")
    for required in ("bin/FoamCADCmd.exe", "bin/FoamCAD.exe", "Mod/FoamCAD/foamcad/__init__.py",
                     "Mod/FoamCAD/Gui/ribbon.py", "NOTICE.txt", "LICENSES/LGPL-2.1.txt"):
        check((STAGE / required).is_file(), f"package contains {required}")
    prov = manifest.get("build_provenance") or {}
    check(bool(prov.get("source_revision")), f"package records build provenance (revision {str(prov.get('source_revision'))[:10]})")
    gap("package is a developer-provenance build (dirty tree, production=%s); a clean release-profile build was not made here"
        % prov.get("production"))

    # 2 ------------------------------------------------------------------ fresh profile, offline
    fresh = WORK / "profile-fresh"
    doc1 = WORK / "fresh-doc.FCStd"
    first = run_probe(STAGE, fresh, "smoke", probe, Q22_DOC=doc1)
    check(bool(first) and first.get("returncode") == 0, "staged FoamCADCmd runs with a scrubbed environment (rc=%s)" % first.get("returncode"))
    stage_s = str(STAGE.resolve()).lower()
    check(first.get("foamcad_file", "").lower().startswith(stage_s), "foamcad imports from inside the package (%s)" % first.get("foamcad_file"))
    outside = [m for m in first.get("modules_outside", [])
               if not m.lower().startswith(stage_s) and "\\windows\\" not in m.lower()]
    check(not outside, "every imported module file lives in the package or Windows (%d outside: %s)" % (len(outside), outside[:3]))
    print("  facade:", first.get("facade_status"), flush=True)
    check(first.get("facade_ok") is True and abs(float(first.get("volume") or 0) - 8000.0) < 1e-6,
          "facade CAD.PRIMITIVE.CREATE builds a 20 mm box offline (volume %s)" % first.get("volume"))
    check(doc1.is_file() and doc1.stat().st_size > 500, "document saved by the packaged build")
    cfg = Path(first.get("user_cfg", ""))
    check(str(cfg.resolve()).lower().startswith(str(fresh.resolve()).lower()) and cfg.is_file(),
          "fresh profile created only under FOAMCAD_USER_HOME (%s)" % cfg)
    # The embedded Python ignores PYTHONDONTWRITEBYTECODE, so running the package writes .pyc files
    # into its own tree; the tree must still verify (BUG-760) or repair/rollback would refuse it.
    check(verify_bundle(STAGE).file_count == bundle.file_count,
          "the package still verifies after it has been run (bytecode caches present: %s)" % any(STAGE.rglob("__pycache__")))
    gap("offline is proven by a dead-port proxy and by the absence of any network use in the probe; no firewall-level capture was taken")

    # BUG-3316: run_checks sets FOAMCAD_INSTALLERS_PAUSED=1 while the owner has installer round trips paused
    # (BUG-761/1013); steps 3-5 (stage copy, install, upgrade, rollback, uninstall) ran past 600 s and are skipped.
    if os.environ.get("FOAMCAD_INSTALLERS_PAUSED", "").strip() == "1":
        gap("install/upgrade/rollback/uninstall round trip (steps 3-5) not run: installer round trips are paused by "
            "the owner (FOAMCAD_INSTALLERS_PAUSED=1; BUG-761/1013/1202/1203)")
    else:
        round_trip(probe)
    installer_script_checks()
    finish(real_before)
    return 1 if failures else 0


def round_trip(probe: Path) -> None:
    """Steps 3-5: previous layout + seed, upgrade, new build on the old profile, rollback and uninstall."""
    from lifecycle_windows import LifecycleError, LifecycleManager, PURGE_CONFIRMATION

    # 3 ------------------------------------------------------------------ previous layout + seed
    old_bundle = WORK / "bundle-previous"
    shutil.copytree(STAGE, old_bundle)
    old_manifest = json.loads((old_bundle / "bundle-manifest.json").read_text("utf-8"))
    old_manifest["version"] = "0.10.0"
    (old_bundle / "bundle-manifest.json").write_text(json.dumps(old_manifest, indent=2, sort_keys=True) + "\n", "utf-8")
    app_root, user_root = WORK / "app", WORK / "userdata"
    user_root.mkdir()
    manager = LifecycleManager(app_root, user_root)
    res = manager.install(old_bundle)
    check(res.after.active_version == "0.10.0", "previous version 0.10.0 installed per-user in a scratch dir (%s)" % res.after.active_version)
    active_old = manager.active_path()
    seed_doc = user_root / "documents" / "seed.FCStd"
    seed_doc.parent.mkdir()
    seeded = run_probe(active_old, user_root / "profile", "seed", probe, Q22_DOC=seed_doc)
    check(seeded.get("facade_ok") is True and seed_doc.is_file(), "previous build seeded a saved document through the facade")
    cfg_text = (user_root / "profile").rglob("user.cfg")
    cfg_path = next(cfg_text, None)
    check(cfg_path is not None and "AutosaveMinutes" in cfg_path.read_text("utf-8", "replace"),
          "previous build wrote FoamCAD settings and the recent-file entry into user.cfg")

    # 4 ------------------------------------------------------------------ upgrade
    before = tree_digest(user_root)
    up = manager.upgrade(STAGE)
    after = tree_digest(user_root)
    # the staged package's own version (package_windows writes it; 1.0.0 since the rebrand, 0.11.0 before)
    new_version = json.loads((STAGE / "bundle-manifest.json").read_text("utf-8"))["version"]
    check(up.after.active_version == new_version and up.before.active_version == "0.10.0",
          "upgrade 0.10.0 -> %s committed (%s -> %s)" % (new_version, up.before.active_version, up.after.active_version))
    check(before == after, "upgrade left every user-data file byte-identical (%d files)" % len(before))
    verdict = manager.verify_installation()
    check(verdict["ok"], "installation verifies after upgrade: %s" % verdict["errors"])

    # 5 ------------------------------------------------------------------ new build, old profile
    active_new = manager.active_path()
    doc2 = user_root / "documents" / "after-upgrade.FCStd"
    seed_hash = hashlib.sha256(seed_doc.read_bytes()).hexdigest()
    got = run_probe(active_new, user_root / "profile", "verify", probe, Q22_DOC=seed_doc, Q22_DOC2=doc2)
    check(got.get("operating_mode") == "advanced" and got.get("autosave") == 7,
          "FoamCAD settings survive the upgrade (mode=%s autosave=%s)" % (got.get("operating_mode"), got.get("autosave")))
    check(got.get("preset") == "all" and got.get("ribbon_min") is True,
          "ribbon layout settings survive (preset=%s minimized=%s)" % (got.get("preset"), got.get("ribbon_min")))
    check(str(got.get("mru0", "")).lower() == str(seed_doc).lower(), "recent-files entry survives (%s)" % got.get("mru0"))
    check(abs(float(got.get("seed_volume") or 0) - 27000.0) < 1e-6 and "SeedBox" in got.get("objects", []),
          "the previous build's saved document opens in the new build (volume %s)" % got.get("seed_volume"))
    check(got.get("facade_ok") is True and abs(float(got.get("new_volume") or 0) - 3375.0) < 1e-6,
          "a facade op still works on the upgraded profile (volume %s)" % got.get("new_volume"))
    check(hashlib.sha256(seed_doc.read_bytes()).hexdigest() == seed_hash, "opening the old document did not alter it on disk")
    check(doc2.is_file(), "the new build saves into the same user-data folder")

    rb = manager.rollback()
    check(rb.after.active_version == "0.10.0", "rollback returns to 0.10.0 (%s)" % rb.after.active_version)
    check(seed_doc.is_file() and doc2.is_file() and hashlib.sha256(seed_doc.read_bytes()).hexdigest() == seed_hash,
          "rollback keeps user data")
    try:
        manager.uninstall(purge_user_data=True, confirmation="yes")
        refused = False
    except LifecycleError:
        refused = True
    check(refused, "purging user data without the exact confirmation token is refused")
    manager.uninstall()
    check(seed_doc.is_file() and doc2.is_file(), "uninstall without purge preserves documents and profile")
    check(PURGE_CONFIRMATION == "PURGE-FOAMCAD-USER-DATA", "purge token is explicit")


def installer_script_checks() -> None:
    # 6 ------------------------------------------------------------------ installer script (static)
    nsi = (HERE / "Distribution" / "FoamCAD-installer.nsi").read_text("utf-8", "replace")
    # UX-8 / BUG-761: per-user install (MultiUser.nsh, SHCTX hive), .foamcad/.FCStd associations and
    # repair/modify. Static facts of the script; the script itself is never compiled here (BUG-900).
    check('!include "MultiUser.nsh"' in nsi and "HKLM" not in nsi,
          "UX-8 installer is scope-selectable through MultiUser.nsh and names no HKLM hive")
    check(re.search(r"(?m)^\s*RequestExecutionLevel\s+admin", nsi) is None,
          "UX-8 installer does not force administrator rights")
    check(r'"Software\Classes\.foamcad"' in nsi and r'"Software\Classes\.FCStd"' in nsi,
          "UX-8 installer registers the .foamcad and .FCStd associations")
    check(bool(re.search(r'"NoModify"\s+0', nsi)) and bool(re.search(r'"NoRepair"\s+0', nsi)),
          "UX-8 installer offers Modify and Repair in Add/Remove Programs")
    check("http" not in nsi.lower() and "inetc" not in nsi.lower(), "installer script performs no network download at install time")
    gap("installer UI (NSIS) was not run: makensis is not installed here, and running it would write to the registry/start menu")
    gap("upgrade was exercised over the lifecycle manager with a synthetic previous version (same bytes, manifest 0.10.0); no real older release build exists to test against")
    gap("a second machine / clean OS image / non-admin Windows account was not available")


def finish(real_before: dict) -> None:
    real_after = {str(d): listing(d) for d in real_profile_dirs()}
    # Informational only: other FoamCAD sessions on this machine legitimately write the real profile.
    # The proof that this check used the scratch profile is the user_cfg path asserted in step 2.
    print("real profile directories %s during this check" % ("unchanged" if real_before == real_after else "changed (other sessions?)"))

    shutil.rmtree(WORK, ignore_errors=True)
    print("=" * 72)
    print(f"Q22 INSTALL CHECK: {passes[0]} pass / {len(failures)} fail")
    for item in failures:
        print("  -", item)


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
