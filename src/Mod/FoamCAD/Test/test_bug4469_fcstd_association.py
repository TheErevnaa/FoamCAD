# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4469: when HKCU Software\\Classes\\.FCStd already had another default (a per-user FreeCAD association), the
install overwrote it with FoamCAD.Document and the uninstall deleted the whole .FCStd key (StrCmp -> DeleteRegKey),
losing the earlier association and its OpenWithProgids. The installer now remembers the earlier default
(Software\\FoamCAD PreviousFCStdClass) and the uninstall puts it back; with none it removes only its own default and
the key only when empty. makensis is not on the lead PC, so the script's registry lines are run here by a small
interpreter of the instructions they use; installer_round_trip.py checks the real installer on ERE-3 (BUG-900).
Plain CPython; nothing here touches the real registry."""
import importlib.util
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
DIST = MODULE / "Distribution"
SCRIPT = DIST / "FoamCAD-installer.nsi"
FCSTD = "Software\\Classes\\.FCStd"
OPEN_WITH = FCSTD + "\\OpenWithProgids"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def section(text, title):
    start = text.index('Section "%s"' % title)
    return text[start:text.index("SectionEnd", start)]


class Registry:
    """One hive: {key path (case-folded): {"name": path, "values": {name: value}}}."""

    def __init__(self, keys=None):
        self.keys = {}
        for path, values in (keys or {}).items():
            self.keys[path.lower()] = {"name": path, "values": dict(values)}

    def state(self):
        return {k["name"]: dict(k["values"]) for k in self.keys.values()}

    def _children(self, path):
        prefix = path.lower() + "\\"
        return [k for k in self.keys if k.startswith(prefix)]

    def read(self, path, name):
        return self.keys.get(path.lower(), {"values": {}})["values"].get(name, "")

    def write(self, path, name, value):
        self.keys.setdefault(path.lower(), {"name": path, "values": {}})["values"][name] = value

    def delete_value(self, path, name):
        self.keys.get(path.lower(), {"values": {}})["values"].pop(name, None)

    def delete_key(self, path, if_empty):
        key = self.keys.get(path.lower())
        if key is None:
            return
        if if_empty and (key["values"] or self._children(path)):
            return
        for child in self._children(path):
            del self.keys[child]
        del self.keys[path.lower()]


def run_nsis(block, registry):
    """The registry instructions of an NSIS block on SHCTX: ReadRegStr, WriteRegStr, DeleteRegValue, DeleteRegKey
    [/ifempty] and LogicLib ${If}/${AndIf}/${Else}/${EndIf} with == / != on strings (case-insensitive, as LogicLib).
    Other instructions are skipped."""
    variables = {}
    stack = []                                   # [taking this branch, a branch was taken]

    def value(token):
        return variables.get(token, token) if token.startswith("$") else token

    def test(tokens):
        a, op, b = value(tokens[1]), tokens[2], value(tokens[3])
        return (a.lower() == b.lower()) if op == "==" else (a.lower() != b.lower())

    for raw in block.splitlines():
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        tokens = shlex.split(line, posix=True)
        word = tokens[0]
        active = all(level[0] for level in stack)
        if word == "${If}":
            take = active and test(tokens)
            stack.append([take, take])
            continue
        if word == "${AndIf}":
            stack[-1][0] = stack[-1][0] and test(tokens)
            stack[-1][1] = stack[-1][0]
            continue
        if word == "${Else}":
            outer = all(level[0] for level in stack[:-1])
            stack[-1][0] = outer and not stack[-1][1]
            continue
        if word == "${EndIf}":
            stack.pop()
            continue
        if not active:
            continue
        if word == "ReadRegStr":
            variables[tokens[1]] = registry.read(tokens[3], tokens[4])
        elif word == "WriteRegStr" and tokens[1] == "SHCTX":
            registry.write(tokens[2], tokens[3], value(tokens[4]))
        elif word == "DeleteRegValue" and tokens[1] == "SHCTX":
            registry.delete_value(tokens[2], tokens[3])
        elif word == "DeleteRegKey":
            if_empty = tokens[1] == "/ifempty"
            registry.delete_key(tokens[3 if if_empty else 2], if_empty)
    assert not stack, "unbalanced ${If}"


class InstallerKeepsTheEarlierAssociation(unittest.TestCase):
    def setUp(self):
        text = SCRIPT.read_text("utf-8").replace("${UNINSTALL_KEY}", "Software\\Microsoft\\Windows\\CurrentVersion"
                                                 "\\Uninstall\\FoamCAD").replace("${APP_ICON}", "icon.ico")
        self.main = section(text, "FoamCAD")
        self.assoc = section(text, "Open .foamcad and .FCStd files with FoamCAD")
        self.uninstall = section(text, "Uninstall")
        self.text = text

    def round_trip(self, registry, installs=1):
        for _ in range(installs):                # a Repair or Modify runs the sections again
            run_nsis(self.main, registry)
            run_nsis(self.assoc, registry)
        installed = registry.state()
        run_nsis(self.uninstall, registry)
        return installed

    def test_an_earlier_freecad_association_comes_back(self):
        before = {FCSTD: {"": "FreeCAD.Document"}, OPEN_WITH: {"FreeCAD.Document": ""}}
        registry = Registry(before)
        installed = self.round_trip(registry)
        self.assertEqual(installed[FCSTD][""], "FoamCAD.Document")
        self.assertEqual(installed["Software\\FoamCAD"]["PreviousFCStdClass"], "FreeCAD.Document")
        self.assertEqual(registry.state(), before)            # nothing of FoamCAD left, the association intact

    def test_a_repair_keeps_the_first_remembered_default(self):
        before = {FCSTD: {"": "FreeCAD.Document"}, OPEN_WITH: {"FreeCAD.Document": ""}}
        registry = Registry(before)
        installed = self.round_trip(registry, installs=2)
        self.assertEqual(installed["Software\\FoamCAD"]["PreviousFCStdClass"], "FreeCAD.Document")
        self.assertEqual(registry.state(), before)

    def test_no_earlier_association_leaves_no_key(self):
        registry = Registry()
        self.round_trip(registry)
        self.assertEqual(registry.state(), {})

    def test_another_programs_open_with_entry_survives_without_a_default(self):
        before = {FCSTD: {}, OPEN_WITH: {"Other.Viewer": ""}}
        registry = Registry(before)
        self.round_trip(registry)
        self.assertEqual(registry.state(), before)

    def test_a_default_the_user_changed_after_the_install_is_left_alone(self):
        registry = Registry({FCSTD: {"": "FreeCAD.Document"}})
        run_nsis(self.main, registry)
        run_nsis(self.assoc, registry)
        registry.write(FCSTD, "", "Viewer.Document")
        run_nsis(self.uninstall, registry)
        self.assertEqual(registry.read(FCSTD, ""), "Viewer.Document")
        self.assertNotIn("software\\foamcad", registry.keys)

    def test_the_old_whole_key_delete_is_gone(self):
        self.assertNotRegex(self.uninstall, r'(?m)^\s*DeleteRegKey\s+SHCTX\s+"Software\\Classes\\\.FCStd"\s*$')
        self.assertIn('!include "LogicLib.nsh"', self.text)

    def test_the_old_script_loses_the_association(self):
        # red check of the interpreter: the script before the fix deletes the whole key
        old = self.uninstall.replace(
            self.uninstall[self.uninstall.index('  ReadRegStr $0 SHCTX "Software\\Classes\\.FCStd" ""'):
                           self.uninstall.index('  DeleteRegKey SHCTX "Software\\Classes\\FoamCAD.Document"')],
            '  ReadRegStr $0 SHCTX "Software\\Classes\\.FCStd" ""\n'
            '  ${If} $0 == "FoamCAD.Document"\n    DeleteRegKey SHCTX "Software\\Classes\\.FCStd"\n  ${EndIf}\n')
        registry = Registry({FCSTD: {"": "FreeCAD.Document"}, OPEN_WITH: {"FreeCAD.Document": ""}})
        run_nsis(self.main, registry)
        run_nsis(self.assoc.replace("PreviousFCStdClass", "Unused"), registry)
        run_nsis(old, registry)
        self.assertNotIn(FCSTD.lower(), registry.keys)


class FakeWinreg:
    """The winreg calls installer_round_trip's seed/remove use, on a `Registry`."""
    HKEY_CURRENT_USER = "HKCU"
    KEY_WRITE = KEY_ALL_ACCESS = KEY_READ = 1
    KEY_WOW64_64KEY = 0x100
    REG_SZ = 1

    def __init__(self, registry):
        self.registry = registry

    class _Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def CreateKeyEx(self, hive, path, reserved, access):  # noqa: N802
        self.registry.keys.setdefault(path.lower(), {"name": path, "values": {}})
        return self._Key(path)

    def OpenKey(self, hive, path, reserved, access):  # noqa: N802
        if path.lower() not in self.registry.keys:
            raise OSError("no key")
        return self._Key(path)

    def SetValueEx(self, key, name, reserved, kind, value):  # noqa: N802
        self.registry.write(key.path, name, value)

    def QueryValueEx(self, key, name):  # noqa: N802
        values = self.registry.keys[key.path.lower()]["values"]
        if name not in values:
            raise OSError("no value")
        return values[name], self.REG_SZ

    def DeleteValue(self, key, name):  # noqa: N802
        self.registry.delete_value(key.path, name)

    def QueryInfoKey(self, key):  # noqa: N802
        return (len(self.registry._children(key.path)), len(self.registry.keys[key.path.lower()]["values"]), 0)

    def DeleteKeyEx(self, hive, path, access, reserved):  # noqa: N802
        if self.registry._children(path):
            raise OSError("has subkeys")
        self.registry.delete_key(path, False)


class RoundTripSeedsAndChecks(unittest.TestCase):
    def setUp(self):
        self.trip = _load("bug4469_installer_round_trip", DIST / "installer_round_trip.py")

    def test_seed_only_without_a_key_and_remove_only_what_was_seeded(self):
        registry = Registry()
        fake = FakeWinreg(registry)
        self.assertTrue(self.trip.seed_earlier_association({"HKCU": {FCSTD: None}}, fake))
        self.assertEqual(registry.read(FCSTD, ""), self.trip.EARLIER)
        self.assertIn(self.trip.EARLIER, registry.keys[OPEN_WITH.lower()]["values"])
        self.trip.remove_seeded_association(fake)
        self.assertNotIn(FCSTD.lower(), registry.keys)
        # a user's own key is never seeded over
        self.assertFalse(self.trip.seed_earlier_association({"HKCU": {FCSTD: {"values": {}, "subkeys": []}}}, fake))
        # something else written under the seeded key meanwhile keeps the key
        self.trip.seed_earlier_association({"HKCU": {FCSTD: None}}, fake)
        registry.write(OPEN_WITH, "Other.Viewer", "")
        self.trip.remove_seeded_association(fake)
        self.assertEqual(registry.state().get(OPEN_WITH), {"Other.Viewer": ""})
        self.assertEqual(registry.state().get(FCSTD), {})

    def test_earlier_default(self):
        state = lambda v: {"HKCU": {FCSTD: {"values": v, "subkeys": []}}}  # noqa: E731
        self.assertEqual(self.trip.earlier_default(state({"": "FreeCAD.Document"})), "FreeCAD.Document")
        self.assertEqual(self.trip.earlier_default(state({"": "foamcad.document"})), "")
        self.assertEqual(self.trip.earlier_default({"HKCU": {FCSTD: None}}), "")

    def test_association_checks(self):
        snap = lambda default, remembered=None, open_with=(): {"HKCU": {  # noqa: E731
            FCSTD: {"values": {"": default}}, OPEN_WITH: {"values": {k: "" for k in open_with}},
            "Software\\FoamCAD": {"values": {"PreviousFCStdClass": remembered} if remembered else {}}}}
        earlier = self.trip.EARLIER
        good = self.trip.Record()
        self.trip.association_checks(good, earlier, True, snap("FoamCAD.Document", earlier),
                                     snap(earlier, open_with=[earlier]))
        self.assertEqual(good.failed, [])
        bad = self.trip.Record()                               # the old uninstall: the key is gone
        self.trip.association_checks(bad, earlier, True, snap("FoamCAD.Document"),
                                     {"HKCU": {FCSTD: None, OPEN_WITH: None, "Software\\FoamCAD": None}})
        self.assertEqual(len(bad.failed), 2)

    def test_the_seed_is_removed_when_the_round_trip_fails(self):
        removed = []
        args = mock.Mock(scratch=str(MODULE / "_never_created_4469"))
        state = {"HKCU": {FCSTD: None}, "HKLM": {}, "shortcuts": {}, "appdata_foamcad": False}
        with mock.patch.object(self.trip, "audits", lambda record, script: None), \
                mock.patch.object(self.trip, "snapshot", lambda: state), \
                mock.patch.object(self.trip, "refusals", lambda s, scratch: []), \
                mock.patch.object(self.trip, "seed_earlier_association", lambda s: True), \
                mock.patch.object(self.trip, "remove_seeded_association", lambda: removed.append(1)), \
                mock.patch.object(self.trip, "_installed_round_trip", mock.Mock(side_effect=RuntimeError("boom"))):
            with self.assertRaises(RuntimeError):
                self.trip.round_trip(args)
        self.assertEqual(removed, [1])

    def test_listed(self):
        self.assertIn("Test/test_bug4469_fcstd_association.py", (MODULE / "CMakeLists.txt").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
