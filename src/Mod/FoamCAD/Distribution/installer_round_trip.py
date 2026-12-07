# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-900: per-user installer round trip. Install silently into a scratch folder, start the installed
FoamCADCmd once, uninstall silently, and prove nothing is left behind.

This installs and uninstalls software for the current user (HKCU, Start menu, desktop), so run it only on the test
machine (ERE-3), never on a shared workstation. It refuses to start when this user already has a FoamCAD per-user
install or its shortcuts, because the uninstall would remove them. Plain Python, no FoamCAD runtime needed:

    python Distribution/installer_round_trip.py --installer <FoamCAD-x-Windows-x86_64.exe> --scratch <new folder>
    python Distribution/installer_round_trip.py --stage <package_windows output> --makensis <makensis.exe> --scratch <new folder>

The second form compiles the installer from a staged bundle first (installer_audit.compile_installer). Evidence:
<scratch>/round-trip.json (or --evidence). Exit 0 only when every check passed.

Checks: both installer audits pass; the installer asks for asInvoker (no UAC, BUG-1203); `/S /D=<scratch>\\install`
exits 0 and installs there (BUG-1202), with the HKCU uninstall entry, InstallDir, Start-menu and desktop shortcuts,
and nothing written to HKLM; the installed FoamCADCmd builds a valid box with only Windows on PATH and user data
redirected into the scratch folder; `Uninstall.exe /S` removes the install folder, every HKCU key and value the
installer wrote and both shortcuts, leaving the registry and shell folders as they were before, and the user's own
%APPDATA%\\FoamCAD untouched. BUG-4469: when this user has no .FCStd key of their own, a stand-in earlier
association (default FoamCADRoundTrip.Earlier plus its Open-with entry) is put in first and removed at the end; the
install must remember it and the uninstall must put it back with its Open-with entry. An earlier association the user
already has is used as it is (never changed by this script).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\FoamCAD"
#: Every key the installer writes (FoamCAD-installer.nsi); each is read in both hives.
KEYS = ("Software\\FoamCAD", UNINSTALL, "Software\\Classes\\.foamcad", "Software\\Classes\\.foamcad\\OpenWithProgids",
        "Software\\Classes\\.FCStd", "Software\\Classes\\.FCStd\\OpenWithProgids", "Software\\Classes\\FoamCAD.Document")
FCSTD = "Software\\Classes\\.FCStd"
FCSTD_OPEN_WITH = FCSTD + "\\OpenWithProgids"
OURS = "FoamCAD.Document"
#: BUG-4469: the stand-in earlier .FCStd association seeded when this user has none.
EARLIER = "FoamCADRoundTrip.Earlier"
PROBE = ("import FoamApp, Part\n"
         "d = FoamApp.newDocument('installed')\n"
         "o = d.addObject('Part::Box', 'Box'); d.recompute()\n"
         "print('FOAMCAD_INSTALLED', FoamApp.ConfigGet('ExeName'), o.Shape.isValid())\n")


def read_key(hive, path):
    """{"values": {name: value}, "subkeys": [...]} of a key in the 64-bit view, or None when it does not exist."""
    import winreg
    try:
        key = winreg.OpenKey(hive, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except OSError:
        return None
    with key:
        subkeys, values, index = [], {}, 0
        while True:
            try:
                subkeys.append(winreg.EnumKey(key, index))
            except OSError:
                break
            index += 1
        index = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(key, index)
            except OSError:
                break
            values[name] = value
            index += 1
    return {"values": values, "subkeys": sorted(subkeys)}


def shell_folder(csidl):
    import ctypes
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer)
    return buffer.value


def shortcuts():
    """The two shortcut paths the per-user installer creates ($SMPROGRAMS and $DESKTOP in the current-user context)."""
    return {"start_menu": os.path.join(shell_folder(0x02), "FoamCAD"),
            "desktop": os.path.join(shell_folder(0x10), "FoamCAD.lnk")}


def snapshot():
    import winreg
    return {"HKCU": {k: read_key(winreg.HKEY_CURRENT_USER, k) for k in KEYS},
            "HKLM": {k: read_key(winreg.HKEY_LOCAL_MACHINE, k) for k in KEYS},
            "shortcuts": {name: os.path.exists(path) for name, path in shortcuts().items()},
            "appdata_foamcad": os.path.isdir(os.path.join(os.environ.get("APPDATA", ""), "FoamCAD"))}


def differences(before, after):
    """Dotted paths whose state differs between two snapshots."""
    out = []
    for group in sorted(set(before) | set(after)):
        a, b = before.get(group), after.get(group)
        if isinstance(a, dict) and isinstance(b, dict):
            out.extend("%s.%s" % (group, key) for key in sorted(set(a) | set(b)) if a.get(key) != b.get(key))
        elif a != b:
            out.append(group)
    return out


def state_at(snap, name):
    """The entry a `differences` path names."""
    group, _, key = name.partition(".")
    return snap[group].get(key) if key else snap[group]


def refusals(state, scratch):
    """Why the round trip must not run here (an existing install the uninstall would remove), or []."""
    out = []
    if state["HKCU"].get(UNINSTALL) is not None:
        out.append("this user already has a FoamCAD per-user install (HKCU uninstall entry)")
    if "InstallDir" in ((state["HKCU"].get("Software\\FoamCAD") or {}).get("values") or {}):
        out.append("HKCU Software\\FoamCAD has an InstallDir value")
    out.extend("the %s shortcut already exists" % name for name, exists in sorted(state["shortcuts"].items()) if exists)
    if Path(scratch).exists() and any(Path(scratch).iterdir()):
        out.append("the scratch folder is not empty: %s" % scratch)
    return out


def earlier_default(state):
    """BUG-4469: the .FCStd default another program set for this user (the class the uninstall must put back), or ""."""
    value = ((state["HKCU"].get(FCSTD) or {}).get("values") or {}).get("", "")
    return "" if not value or value.lower() == OURS.lower() else value


def seed_earlier_association(state, winreg=None):
    """BUG-4469: give HKCU .FCStd a stand-in earlier association when this user has no .FCStd key at all. True when
    it was seeded (`remove_seeded_association` takes it out again); a key the user has is never touched."""
    if state["HKCU"].get(FCSTD) is not None:
        return False
    if winreg is None:
        import winreg
    access = winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, FCSTD, 0, access) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, EARLIER)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, FCSTD_OPEN_WITH, 0, access) as key:
        winreg.SetValueEx(key, EARLIER, 0, winreg.REG_SZ, "")
    return True


def remove_seeded_association(winreg=None):
    """Take out what `seed_earlier_association` wrote: its two values, then each key only when nothing else is left
    in it (the subkey first)."""
    if winreg is None:
        import winreg
    access = winreg.KEY_ALL_ACCESS | winreg.KEY_WOW64_64KEY
    for path, name, expected in ((FCSTD_OPEN_WITH, EARLIER, ""), (FCSTD, "", EARLIER)):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, access) as key:
                try:
                    if winreg.QueryValueEx(key, name)[0] == expected:
                        winreg.DeleteValue(key, name)
                except OSError:
                    pass
                subkeys, values, _modified = winreg.QueryInfoKey(key)
            if not subkeys and not values:
                winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, path, winreg.KEY_WOW64_64KEY, 0)
        except OSError:
            pass


def _values(snap, key):
    return (snap["HKCU"].get(key) or {}).get("values") or {}


def association_checks(record, earlier, seeded, installed, after):
    """BUG-4469: the install remembers the earlier .FCStd default and the uninstall puts it back."""
    if not earlier:
        record.check("no earlier .FCStd default to restore", True,
                     "this user's .FCStd key has no other default; the before/after comparison covers it")
        return
    remembered = _values(installed, "Software\\FoamCAD").get("PreviousFCStdClass")
    record.check("the install makes FoamCAD the .FCStd default and remembers the earlier one",
                 _values(installed, FCSTD).get("") == OURS and remembered == earlier,
                 {"default": _values(installed, FCSTD).get(""), "remembered": remembered})
    open_with = _values(after, FCSTD_OPEN_WITH)
    record.check("the uninstall puts the earlier .FCStd default back and keeps its Open-with entry",
                 _values(after, FCSTD).get("") == earlier and (not seeded or EARLIER in open_with),
                 {"default": _values(after, FCSTD).get(""), "open_with": sorted(open_with)})


def install_command(installer, target):
    """NSIS silent install; /D must be last and unquoted, even with spaces."""
    return [str(installer), "/S", "/D=%s" % target]


def execution_level(installer_bytes):
    """requestedExecutionLevel of the installer's embedded manifest, or None."""
    match = re.search(rb'requestedExecutionLevel\s+level="(\w+)"', installer_bytes)
    return match.group(1).decode() if match else None


def clean_environment(user_data):
    environment = {k: v for k, v in os.environ.items()
                   if k.upper() not in {"PATH", "PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"}}
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    environment["PATH"] = os.pathsep.join([os.path.join(root, "System32"), root])
    for name in ("FOAMCAD_USER_HOME", "FOAMCAD_USER_DATA", "FOAMCAD_USER_TEMP"):
        environment[name] = str(user_data)
    return environment


def same_path(a, b):
    return os.path.normcase(os.path.normpath(str(a or ""))) == os.path.normcase(os.path.normpath(str(b or "")))


class Record:
    def __init__(self):
        self.checks, self.data = [], {}

    def check(self, label, condition, detail=""):
        self.checks.append({"check": label, "pass": bool(condition), "detail": detail})
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (": %s" % (detail,)) if detail else ""), flush=True)
        return bool(condition)

    @property
    def failed(self):
        return [c["check"] for c in self.checks if not c["pass"]]


def audits(record, script):
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(HERE.parent))
    import installer_audit
    from foamcad.release.installer import audit_nsis
    nsis = audit_nsis(script)
    structural = installer_audit.audit_script(script)
    record.check("audit_nsis passes the installer script", nsis["decision"] == "pass", nsis["findings"])
    record.check("installer_audit passes the installer script", structural["status"] == "pass", structural["failures"])
    return installer_audit


def wait_until(condition, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(1.0)
    return condition()


def round_trip(args):
    record = Record()
    scratch = Path(args.scratch).resolve()
    target, user_data = scratch / "install", scratch / "userdata"
    installer_audit = audits(record, HERE / "FoamCAD-installer.nsi")
    first = snapshot()
    blocked = refusals(first, scratch)
    if blocked:
        record.data["before"] = first
        record.check("this account has no FoamCAD per-user install to lose", False, blocked)
        return record
    seeded = seed_earlier_association(first)
    record.data["seeded_earlier_association"] = seeded
    try:
        return _installed_round_trip(args, record, installer_audit, scratch, target, user_data, seeded)
    finally:
        if seeded:
            remove_seeded_association()


def _installed_round_trip(args, record, installer_audit, scratch, target, user_data, seeded):
    before = snapshot()
    record.data["before"] = before
    earlier = earlier_default(before)
    scratch.mkdir(parents=True, exist_ok=True)
    installer = Path(args.installer) if args.installer else None
    if installer is None:
        compiled = installer_audit.compile_installer(HERE / "FoamCAD-installer.nsi", Path(args.stage), scratch / "out",
                                                     args.makensis)
        record.data["compilation"] = {k: v for k, v in compiled.items() if k != "output_tail"}
        if not record.check("makensis compiles the per-user installer", compiled["status"] == "pass",
                            compiled.get("reason") or compiled.get("output_tail", "")[-1500:]):
            return record
        installer = Path(compiled["installer"])
    level = execution_level(installer.read_bytes())
    record.check("the installer asks for asInvoker (no UAC prompt)", level == "asInvoker", level)

    started = time.perf_counter()
    run = subprocess.run(install_command(installer, target), timeout=1800)
    record.data["install_seconds"] = round(time.perf_counter() - started, 1)
    record.check("silent per-user install exits 0", run.returncode == 0, run.returncode)
    installed = snapshot()
    record.data["installed"] = installed
    entry = installed["HKCU"].get(UNINSTALL) or {"values": {}}
    install_dir = ((installed["HKCU"].get("Software\\FoamCAD") or {}).get("values") or {}).get("InstallDir")
    record.check("files land in the /D folder", all((target / p).is_file() for p in (
        "bin/FoamCADCmd.exe", "Uninstall.exe", "FoamCAD-Setup.exe", "bundle-manifest.json")), str(target))
    record.check("HKCU InstallDir names the /D folder", same_path(install_dir, target), install_dir)
    record.check("the HKCU uninstall entry points at the folder's Uninstall.exe",
                 same_path(str(entry["values"].get("UninstallString", "")).strip('"'), target / "Uninstall.exe"),
                 entry["values"].get("UninstallString"))
    record.check("the Start-menu folder and desktop shortcut exist", all(installed["shortcuts"].values()),
                 installed["shortcuts"])
    record.check("nothing was written to HKLM", installed["HKLM"] == before["HKLM"],
                 differences({"HKLM": before["HKLM"]}, {"HKLM": installed["HKLM"]}))

    probe = scratch / "installed_probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    user_data.mkdir(exist_ok=True)
    launch = subprocess.run([str(target / "bin" / "FoamCADCmd.exe"), str(probe)], cwd=str(scratch),
                            env=clean_environment(user_data), capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=300)
    output = (launch.stdout or "") + (launch.stderr or "")
    record.data["launch_tail"] = output[-3000:]
    record.check("the installed FoamCADCmd starts and builds a valid box",
                 launch.returncode == 0 and "FOAMCAD_INSTALLED FoamCAD True" in output, output[-800:])

    started = time.perf_counter()
    subprocess.run([str(target / "Uninstall.exe"), "/S"], timeout=600)  # it re-runs itself from %TEMP% and returns
    gone = wait_until(lambda: not target.exists() and snapshot()["HKCU"].get(UNINSTALL) is None, args.uninstall_wait)
    record.data["uninstall_seconds"] = round(time.perf_counter() - started, 1)
    after = snapshot()
    record.data["after"] = after
    record.check("silent uninstall removes the install folder and its entry", gone,
                 sorted(str(p.relative_to(target)) for p in target.rglob("*"))[:40] if target.exists() else "")
    association_checks(record, earlier, seeded, installed, after)
    changed = differences(before, after)
    record.check("registry, shortcuts and %APPDATA%\\FoamCAD are as they were before", not changed,
                 {name: (state_at(before, name), state_at(after, name)) for name in changed})
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--installer", help="a compiled FoamCAD-*-Windows-x86_64.exe")
    source.add_argument("--stage", help="a package_windows.py output folder to compile first")
    parser.add_argument("--makensis", default="", help="makensis.exe when it is not on PATH (with --stage)")
    parser.add_argument("--scratch", required=True, help="a new or empty folder; the install goes to <scratch>\\install")
    parser.add_argument("--evidence", help="evidence JSON (default <scratch>\\round-trip.json)")
    parser.add_argument("--uninstall-wait", type=float, default=300.0, help="seconds to wait for the uninstaller")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("installer round trip: Windows only")
        return 2
    record = round_trip(args)
    status = "PASS" if record.checks and not record.failed else "FAIL"
    evidence = Path(args.evidence) if args.evidence else Path(args.scratch).resolve() / "round-trip.json"
    if evidence.parent.is_dir():
        evidence.write_text(json.dumps({"format": "foamcad.installer-round-trip", "version": 1, "status": status,
                                        "checks": record.checks, "failed": record.failed, **record.data},
                                       indent=1, default=str), encoding="utf-8")
    print("BUG-900 INSTALLER ROUND TRIP: %s%s; %s" % (status, (" %s" % record.failed) if record.failed else "", evidence),
          flush=True)
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
