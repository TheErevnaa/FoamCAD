# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R3b: the Add-on Manager core (`foamcad.addons`) and the pure parts of its page.

Every test works in a temporary user Mod folder with a temporary approvals file; nothing touches the
real profile. The sample add-on of ``Test/fixtures/sample_addon`` is packaged as a ``.zip`` here.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad import addons, ribbon  # noqa: E402
from foamcad.ribbon import ButtonSpec, Contribution, GroupSpec, TabSpec  # noqa: E402

SAMPLE = ROOT / "Test" / "fixtures" / "sample_addon"
BUILT_IN = ("File", "Design", "Sketch")


class Params:
    """Stand-in for the application's parameter group of the "Disabled extensions" setting."""

    def __init__(self, text=""):
        self.text = text

    def GetString(self, _key, default=""):  # noqa: N802 - the application's API
        return self.text or default

    def SetString(self, _key, value):  # noqa: N802 - the application's API
        self.text = value


class Base(unittest.TestCase):
    def setUp(self):
        ribbon._reset_for_tests()
        self.tmp = Path(tempfile.mkdtemp(prefix="addon-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(ribbon._reset_for_tests)
        self.mod = self.tmp / "profile" / "Mod"
        self.approvals = str(self.tmp / "profile" / "ext-approvals.json")
        patch = mock.patch.dict(os.environ, {"FOAMCAD_APPROVALS_FILE": self.approvals})
        patch.start()
        self.addCleanup(patch.stop)
        self.params = Params()
        self.zip = self.tmp / "sample.blocks.zip"
        addons.pack(SAMPLE, self.zip)

    def unpacked(self, name="pkg", **changes):
        """The sample package as a folder, with manifest fields replaced by `changes`."""
        folder = self.tmp / name
        with zipfile.ZipFile(self.zip) as archive:
            archive.extractall(folder)
        if changes:
            path = folder / addons.MANIFEST_NAME
            data = json.loads(path.read_text(encoding="utf-8")) | changes
            path.write_text(json.dumps(data), encoding="utf-8")
        return folder

    def listed(self):
        return addons.list_installed(self.mod, params=self.params, reserved_labels=BUILT_IN)


class PackageChecks(Base):
    def test_the_sample_package_is_good(self):
        folder = self.unpacked()
        self.assertEqual(addons.check_package(folder, reserved_labels=BUILT_IN), [])
        manifest = addons.read_manifest(folder)
        self.assertEqual((manifest.extension_id, manifest.name, manifest.definition.version,
                          manifest.definition.publisher), ("sample.blocks", "Sample Blocks", "0.1.0", "FoamCAD"))
        self.assertEqual(manifest.tabs, (("blocks", "Sample Blocks"),))
        self.assertEqual(sorted(dict(manifest.definition.files)), ["InitGui.py", "sample_blocks_addon.py"])

    def test_the_manifest_tabs_are_the_tabs_the_sample_registers(self):
        sys.path.insert(0, str(SAMPLE))
        self.addCleanup(sys.path.remove, str(SAMPLE))
        import sample_blocks_addon

        contribution = sample_blocks_addon.contribution()
        manifest = addons.read_manifest(self.unpacked())
        self.assertEqual((contribution.extension_id, contribution.version),
                         (manifest.extension_id, manifest.definition.version))
        self.assertEqual(tuple((tab.tab_id, tab.label) for tab in contribution.tabs), manifest.tabs)

    def test_digest_mismatch(self):
        folder = self.unpacked()
        (folder / "sample_blocks_addon.py").write_text("print('changed')\n", encoding="utf-8")
        self.assertEqual(addons.check_package(folder),
                         ["extension file digest mismatch: sample_blocks_addon.py"])

    def test_untracked_and_missing_files(self):
        folder = self.unpacked()
        (folder / "extra.py").write_text("", encoding="utf-8")
        (folder / "sample_blocks_addon.py").unlink()
        self.assertEqual(addons.check_package(folder),
                         ["declared extension file is missing: sample_blocks_addon.py",
                          "untracked extension file: extra.py"])

    def test_missing_entry_point(self):
        folder = self.unpacked()
        (folder / "InitGui.py").unlink()
        findings = addons.check_package(folder)
        self.assertIn("extension entry point is missing: InitGui.py", findings)
        other = self.unpacked("other", entry_points=["Init.py"])
        self.assertIn("extension entry point is missing: Init.py", addons.check_package(other))
        wrong = self.unpacked("wrong", entry_points=["sample_blocks_addon.py"])
        self.assertIn("entry points must be Init.py and/or InitGui.py", addons.check_package(wrong))

    def test_forbidden_and_unknown_permissions(self):
        folder = self.unpacked(permissions=[{"permission": "shell", "rationale": "runs commands"},
                                            {"permission": "telepathy", "rationale": "reads minds"}])
        self.assertEqual(addons.check_package(folder),
                         ["permission is forbidden: shell", "permission is not allowlisted: telepathy"])

    def test_permission_lists_are_the_policy_template(self):
        template = json.loads((ROOT / "Resources" / "extension-policy.template.json").read_text(encoding="utf-8"))
        self.assertEqual(list(addons.ALLOWED_PERMISSIONS), template["allowed_permissions"])
        self.assertEqual(list(addons.FORBIDDEN_PERMISSIONS), template["forbidden_permissions"])

    def test_duplicate_id(self):
        addons.install(self.zip, self.mod)
        findings = addons.check_package(self.unpacked(), others=addons.installed_manifests(self.mod).values())
        self.assertEqual(findings, ["add-on 'sample.blocks' is already installed (version 0.1.0)"])

    def test_tab_label_clash_with_a_built_in_tab(self):
        folder = self.unpacked(tabs=[{"id": "blocks", "label": "Design"}])
        self.assertEqual(addons.check_package(folder, reserved_labels=BUILT_IN),
                         ["tab label 'Design' is already used by a built-in tab"])

    def test_tab_label_clash_with_another_add_on(self):
        addons.install(self.zip, self.mod)
        folder = self.unpacked(id="other.blocks")
        self.assertEqual(
            addons.check_package(folder, others=addons.installed_manifests(self.mod).values()),
            ["tab label 'Sample Blocks' is already used by add-on 'sample.blocks'"])
        ribbon.register(Contribution("live.tools", "1.0", (TabSpec("main", "Live", (GroupSpec("G", (
            ButtonSpec("B", "Live_B"),)),)),)))
        live = self.unpacked("live", id="third.blocks", tabs=[{"id": "t", "label": "Live"}])
        self.assertEqual(addons.check_package(live), ["tab label 'Live' is already used by add-on 'live.tools'"])

    def test_bad_manifests(self):
        for index, (changes, reason) in enumerate((
            ({"id": "Sample Blocks"}, "invalid add-on id"),
            ({"id": "foamcad"}, "invalid add-on id"),
            ({"format": "something"}, "format must be"),
            ({"tabs": []}, "at least one ribbon tab"),
            ({"version": " "}, "version and publisher are required"),
            ({"files": {"../evil.py": "0" * 64}}, "unsafe segment"),
            ({"ribbon_api": "2"}, "ribbon API version '2' is not supported"),
        )):
            with self.subTest(changes=changes):
                folder = self.unpacked(f"bad{index}", **changes)
                findings = addons.check_package(folder)
                self.assertTrue(any(reason in item for item in findings), findings)
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertEqual(addons.check_package(empty), ["foamcad-addon.json is missing"])
        (empty / addons.MANIFEST_NAME).write_text("{", encoding="utf-8")
        self.assertIn("not valid JSON", addons.check_package(empty)[0])

    def test_checking_runs_no_add_on_code(self):
        folder = self.unpacked()
        marker = self.tmp / "ran.txt"
        (folder / "InitGui.py").write_text(f"open({str(marker)!r}, 'w').close()\n", encoding="utf-8")
        addons.check_package(folder)
        with self.assertRaises(addons.AddonError):
            addons.install(folder, self.mod)
        self.assertFalse(marker.exists())

    def test_imports_without_gui_or_kernel(self):
        code = ("import sys; import foamcad.addons; "
                "bad = [m for m in sys.modules if m.split('.')[0] in "
                "('FoamApp', 'FoamGui', 'PySide', 'PySide6', 'Gui', 'Part')]; "
                "print(bad); sys.exit(1 if bad else 0)")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class InstallRemove(Base):
    def test_install_from_zip_lists_the_add_on(self):
        state = addons.install(self.zip, self.mod, reserved_labels=BUILT_IN)
        self.assertEqual(Path(state.path), self.mod / "sample.blocks")
        self.assertTrue((self.mod / "sample.blocks" / "InitGui.py").is_file())
        self.assertEqual((state.name, state.version, state.publisher, state.tabs, state.trust, state.enabled,
                          state.loaded, state.has_manifest, state.problems),
                         ("Sample Blocks", "0.1.0", "FoamCAD", ("Sample Blocks",), "unverified", True, False,
                          True, ()))
        self.assertEqual([item.extension_id for item in self.listed()], ["sample.blocks"])

    def test_install_from_a_folder_and_from_a_zip_with_one_top_folder(self):
        addons.install(self.unpacked(), self.mod)
        self.assertEqual(addons.remove("sample.blocks", self.mod), "removed")
        nested = self.tmp / "nested.zip"
        with zipfile.ZipFile(self.zip) as source, zipfile.ZipFile(nested, "w") as target:
            for info in source.infolist():
                target.writestr("SampleBlocks-0.1.0/" + info.filename, source.read(info))
        self.assertEqual(addons.install(nested, self.mod).extension_id, "sample.blocks")
        self.assertEqual(addons.report(self.tmp / "no-such-profile" / "Mod"), [])

    def test_a_failing_package_is_refused_with_the_reason_and_nothing_is_copied(self):
        folder = self.unpacked()
        (folder / "sample_blocks_addon.py").write_text("changed\n", encoding="utf-8")
        with self.assertRaises(addons.AddonError) as raised:
            addons.install(folder, self.mod)
        self.assertEqual(str(raised.exception), "extension file digest mismatch: sample_blocks_addon.py")
        self.assertFalse((self.mod / "sample.blocks").exists())
        clash = self.unpacked("clash", tabs=[{"id": "blocks", "label": "Design"}])
        with self.assertRaises(addons.AddonError) as raised:
            addons.install(clash, self.mod, reserved_labels=BUILT_IN)
        self.assertIn("already used by a built-in tab", str(raised.exception))
        self.assertEqual(self.listed(), [])

    def test_unsafe_and_broken_zips_are_refused(self):
        evil = self.tmp / "evil.zip"
        with zipfile.ZipFile(evil, "w") as archive:
            archive.writestr("../outside.py", "x")
        with self.assertRaises(addons.AddonError) as raised:
            addons.install(evil, self.mod)
        self.assertIn("unsafe path", str(raised.exception))
        self.assertFalse((self.tmp / "outside.py").exists())
        broken = self.tmp / "broken.zip"
        broken.write_bytes(b"not a zip")
        with self.assertRaises(addons.AddonError):
            addons.install(broken, self.mod)
        with self.assertRaises(addons.AddonError):
            addons.install(self.tmp / "nothing.zip", self.mod)

    def test_a_second_install_is_refused_and_replace_keeps_the_add_ons_own_files(self):
        addons.install(self.zip, self.mod)
        (self.mod / "sample.blocks" / "licence.key").write_text("kept", encoding="utf-8")
        with self.assertRaises(addons.AddonError) as raised:
            addons.install(self.zip, self.mod)
        self.assertIn("already installed", str(raised.exception))
        newer = self.unpacked("newer", version="0.2.0")
        state = addons.install(newer, self.mod, replace=True)
        self.assertEqual((state.version, state.problems), ("0.2.0", ()))
        self.assertEqual((self.mod / "sample.blocks" / "licence.key").read_text(encoding="utf-8"), "kept")

    def test_a_folder_without_a_manifest_is_listed_and_blocks_its_id(self):
        legacy = self.mod / "Sample.Blocks"
        legacy.mkdir(parents=True)
        (legacy / "InitGui.py").write_text("", encoding="utf-8")
        state = self.listed()[0]
        self.assertEqual((state.folder, state.extension_id, state.has_manifest, state.version, state.problems),
                         ("Sample.Blocks", "sample.blocks", False, "", ("foamcad-addon.json is missing",)))
        with self.assertRaises(addons.AddonError) as raised:
            addons.install(self.zip, self.mod)
        self.assertIn("already installed", str(raised.exception))

    def test_files_changed_after_install_are_a_problem_files_it_wrote_are_not(self):
        addons.install(self.zip, self.mod)
        (self.mod / "sample.blocks" / "state.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.listed()[0].problems, ())
        (self.mod / "sample.blocks" / "InitGui.py").write_text("changed\n", encoding="utf-8")
        self.assertEqual(self.listed()[0].problems, ("extension file digest mismatch: InitGui.py",))

    def test_remove(self):
        addons.install(self.zip, self.mod)
        self.assertEqual(addons.remove("Sample.Blocks", self.mod), "removed")
        self.assertFalse((self.mod / "sample.blocks").exists())
        self.assertFalse((self.mod.parent / addons.TRASH_NAME).exists())
        self.assertEqual(self.listed(), [])
        with self.assertRaises(addons.AddonError):
            addons.remove("sample.blocks", self.mod)

    def test_remove_with_files_in_use_is_scheduled_for_the_next_start(self):
        addons.install(self.zip, self.mod)
        with mock.patch.object(addons.os, "rename", side_effect=PermissionError("in use")):
            self.assertEqual(addons.remove("sample.blocks", self.mod), "scheduled")
            self.assertTrue((self.mod / "sample.blocks" / "InitGui.py").is_file())  # untouched, not half deleted
            self.assertEqual(addons.pending_removals(self.mod), ("sample.blocks",))
            self.assertTrue(self.listed()[0].pending_removal)
            self.assertEqual(addons.apply_pending(self.mod), ("sample.blocks",))  # still in use: stays scheduled
        self.assertEqual(addons.apply_pending(self.mod), ())
        self.assertFalse((self.mod / "sample.blocks").exists())
        self.assertEqual(addons.pending_removals(self.mod), ())
        self.assertEqual(addons.apply_pending(self.mod), ())

    def test_installing_again_cancels_a_scheduled_removal(self):
        addons.install(self.zip, self.mod)
        with mock.patch.object(addons.os, "rename", side_effect=PermissionError("in use")):
            addons.remove("sample.blocks", self.mod)
        addons.install(self.zip, self.mod, replace=True)
        self.assertEqual(addons.pending_removals(self.mod), ())


class EnableApprove(Base):
    def test_enable_disable_round_trip_in_the_setting_init_reads(self):
        addons.install(self.zip, self.mod)
        self.params.text = "Other.Addon; foamscan"
        self.assertTrue(self.listed()[0].enabled)
        addons.set_enabled("sample.blocks", False, self.params)
        self.assertEqual(self.params.text, "foamscan;other.addon;sample.blocks")
        self.assertFalse(self.listed()[0].enabled)
        self.assertEqual(addons.disabled_names(self.params), {"foamscan", "other.addon", "sample.blocks"})
        addons.set_enabled({"sample.blocks", "Sample.Blocks"}, True, self.params)
        self.assertEqual(self.params.text, "foamscan;other.addon")
        self.assertTrue(self.listed()[0].enabled)

    def test_the_setting_is_the_one_init_and_the_ribbon_read(self):
        init = (ROOT / "Init.py").read_text(encoding="utf-8")
        self.assertIn(f'"{addons.DISABLED_GROUP}"', init)
        self.assertIn("apply_pending", init)
        from Gui import ribbon_extensions

        self.assertEqual(ribbon_extensions.DISABLED_GROUP, addons.DISABLED_GROUP)
        self.assertEqual(ribbon_extensions.parse_disabled("B; a,C"), addons.disabled_names(Params("B; a,C")))

    def test_approve_writes_the_signed_approvals_file(self):
        addons.install(self.zip, self.mod)
        self.assertEqual(self.listed()[0].trust, "unverified")
        state = addons.approve("sample.blocks", self.mod)
        self.assertEqual(state.trust, "approved")
        self.assertEqual(ribbon.read_approvals(self.approvals), {"sample.blocks": "0.1.0"})
        self.assertEqual(self.listed()[0].trust, "approved")
        sys.path.insert(0, str(SAMPLE))
        self.addCleanup(sys.path.remove, str(SAMPLE))
        import sample_blocks_addon

        self.assertTrue(ribbon.is_approved(sample_blocks_addon.contribution()))

    def test_an_approval_is_for_one_version(self):
        addons.install(self.zip, self.mod)
        addons.approve("sample.blocks", self.mod)
        addons.install(self.unpacked("newer", version="0.2.0"), self.mod, replace=True)
        self.assertEqual(self.listed()[0].trust, "unverified")

    def test_an_add_on_with_changed_files_or_no_version_is_not_approved(self):
        addons.install(self.zip, self.mod)
        (self.mod / "sample.blocks" / "InitGui.py").write_text("changed\n", encoding="utf-8")
        with self.assertRaises(addons.AddonError) as raised:
            addons.approve("sample.blocks", self.mod)
        self.assertIn("digest mismatch", str(raised.exception))
        self.assertEqual(ribbon.read_approvals(self.approvals), {})
        with self.assertRaises(addons.AddonError):
            addons.approve("not.there", self.mod)

    def test_a_contribution_registered_from_elsewhere_is_listed(self):
        ribbon.register(Contribution("live.tools", "1.0", (TabSpec("main", "Live", (GroupSpec("G", (
            ButtonSpec("B", "Live_B"),)),)),)))
        state = self.listed()[0]
        self.assertEqual((state.folder, state.extension_id, state.version, state.tabs, state.loaded),
                         ("", "live.tools", "1.0", ("Live",), True))

    def test_report_is_plain_data(self):
        addons.install(self.zip, self.mod)
        rows = addons.report(self.mod, self.params)
        self.assertEqual(json.loads(json.dumps(rows)), rows)
        self.assertEqual((rows[0]["extension_id"], rows[0]["tabs"], rows[0]["trust"], rows[0]["enabled"]),
                         ("sample.blocks", ["Sample Blocks"], "unverified", True))
        self.assertNotIn("loaded", rows[0])

    def test_mcp_capabilities_lists_the_installed_add_ons_and_has_no_install_tool(self):
        from foamcad.agent import mcp
        with mock.patch.object(sys, "path", [str(ROOT / "Test"), *sys.path]):  # `Test` may be the core's module
            from test_mcp_parity import call, server

        addons.install(self.zip, self.mod)
        self.params.text = "sample.blocks"
        app = types.SimpleNamespace(getUserAppDataDir=lambda: str(self.mod.parent) + os.sep,
                                    ParamGet=lambda _group: self.params)
        target = server()
        # Only this key: patch.dict would also drop the modules first imported meanwhile (numpy loads once).
        before = sys.modules.pop("FoamApp", None)
        self.addCleanup(lambda: sys.modules.update(FoamApp=before) if before is not None
                        else sys.modules.pop("FoamApp", None))
        self.assertEqual(call(target, "capabilities", {"family": "cfd_domain"})
                         ["result"]["structuredContent"]["addons"], [])  # no application to ask: nothing listed
        sys.modules["FoamApp"] = app
        for arguments in ({"family": "cfd_domain"}, {"family": "cfd_domain", "compact": True}):
            listed = call(target, "capabilities", arguments)["result"]["structuredContent"]["addons"]
            self.assertEqual([(row["extension_id"], row["version"], row["trust"], row["enabled"])
                              for row in listed], [("sample.blocks", "0.1.0", "unverified", False)])
        self.assertEqual([tool[0] for tool in mcp.TOOLS if "addon" in tool[0].lower()], [])


class NothingIsLost(Base):
    """F-19-1 / F-19-4: an install that is refused or fails leaves every file, the author's folder too, as it was."""

    def package(self, folder, version="0.1.0", publisher="FoamCAD", **files):
        """A package folder with InitGui.py and tool.pyd; returns it."""
        folder.mkdir(parents=True, exist_ok=True)
        names = {"InitGui.py": "# %s\n" % version, "tool.pyd": "binary %s" % version, **files}
        for name, text in names.items():
            (folder / name).write_text(text, encoding="utf-8")
        (folder / addons.MANIFEST_NAME).write_text(json.dumps({
            "format": "foamcad.addon", "format_version": 1, "id": "gear.tool", "version": version,
            "publisher": publisher, "entry_points": ["InitGui.py"], "tabs": [{"id": "gear", "label": "Gears"}],
            "files": {name: addons.digest_file(folder / name) for name in names}}), encoding="utf-8")
        return folder

    @staticmethod
    def tree(folder):
        return {path.relative_to(folder).as_posix(): path.read_bytes()
                for path in folder.rglob("*") if path.is_file()} if folder.exists() else {}

    def install_again(self, source):
        """Install over the installed one; the refusal, or "" when it was installed."""
        try:
            addons.install(source, self.mod, replace=True)
        except addons.AddonError as exc:
            return str(exc)
        return ""

    def test_control_a_replace_from_elsewhere_leaves_the_source_whole(self):
        self.package(self.mod / "gear.tool")
        source = self.package(self.tmp / "work", "0.2.0")
        before = self.tree(source)
        self.assertEqual(self.install_again(source), "")
        self.assertEqual(self.tree(source), before)
        self.assertEqual([(s.version, s.problems) for s in self.listed()], [("0.2.0", ())])

    def test_a_source_folder_inside_mod_is_not_emptied(self):
        source = self.package(self.mod / "GearToolDev")
        before = self.tree(source)
        self.install_again(source)
        self.assertEqual(self.tree(source), before)

    def test_the_installed_folder_as_the_source_is_not_emptied(self):
        source = self.package(self.mod / "gear.tool")
        before = self.tree(source)
        self.install_again(source)
        self.assertEqual(self.tree(source), before)

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows thing")
    def test_the_folder_behind_a_junction_is_not_emptied(self):
        import _winapi

        source = self.package(self.tmp / "work")
        before = self.tree(source)
        self.mod.mkdir(parents=True)
        _winapi.CreateJunction(str(source), str(self.mod / "gear.tool"))
        self.install_again(source)
        self.assertEqual(self.tree(source), before)
        self.install_again(self.package(self.tmp / "newer", "0.2.0"))
        self.assertEqual(self.tree(source), before)

    @unittest.skipUnless(os.name == "nt", "an open file blocks its removal on Windows only")
    def test_an_update_while_a_file_is_in_use_leaves_the_old_add_on_whole(self):
        installed = self.package(self.mod / "gear.tool")
        before = self.tree(installed)
        with open(installed / "tool.pyd", "rb"):  # as a loaded .pyd
            self.install_again(self.package(self.tmp / "newer", "0.2.0"))
            self.assertEqual(self.tree(installed), before)
        self.assertEqual([s.problems for s in self.listed()], [()])

    def test_an_update_of_a_copy_in_a_folder_of_another_name_leaves_one_entry(self):
        old = self.package(self.mod / "GearToolDev")
        (old / "settings.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.install_again(self.package(self.tmp / "newer", "0.2.0")), "")
        self.assertEqual([(s.version, s.problems) for s in self.listed()], [("0.2.0", ())])
        self.assertEqual([p.read_text() for p in self.mod.rglob("settings.json")], ["{}"])
        self.assertEqual([p for p in self.left_over() if p.endswith("GearToolDev/InitGui.py")], self.left_over()[:1])

    def left_over(self):
        """What lies beside the Mod folder."""
        return sorted(p.relative_to(self.mod.parent).as_posix() for p in self.mod.parent.rglob("*")
                      if p.is_file() and self.mod not in p.parents)

    def test_nothing_is_left_beside_mod_after_a_replace_and_after_a_refusal(self):
        self.package(self.mod / "gear.tool")
        self.assertEqual(self.install_again(self.package(self.tmp / "newer", "0.2.0")), "")
        bad = self.package(self.tmp / "bad", "0.3.0")
        (bad / "tool.pyd").write_text("changed", encoding="utf-8")
        self.assertIn("digest mismatch", self.install_again(bad))
        self.assertEqual([p.name for p in self.mod.parent.iterdir()], ["Mod"])
        self.assertEqual([s.version for s in self.listed()], ["0.2.0"])

    def test_the_installed_folder_as_the_source_is_refused_with_the_reason(self):
        source = self.package(self.mod / "gear.tool")
        self.assertIn("choose a copy outside", self.install_again(source))
        inner = self.package(source / "build", "0.2.0")
        self.assertIn("choose a copy outside", self.install_again(inner))
        self.package(self.mod.parent, "0.2.0")  # a folder that holds the Mod folder
        self.assertIn("choose a copy outside", self.install_again(self.mod.parent))

    def test_a_folder_with_changed_files_is_kept(self):
        installed = self.package(self.mod / "gear.tool")
        (installed / "InitGui.py").write_text("# the user's own change", encoding="utf-8")
        (installed / "licence.key").write_text("key", encoding="utf-8")
        before = self.tree(installed)
        state = addons.install(self.package(self.tmp / "newer", "0.2.0"), self.mod, replace=True)
        self.assertEqual(self.tree(Path(state.kept)), before)
        self.assertEqual((self.mod / "gear.tool" / "licence.key").read_text(), "key")
        self.assertEqual((state.version, state.problems), ("0.2.0", ()))

    def test_a_failure_in_the_last_step_puts_the_old_add_on_back(self):
        installed = self.package(self.mod / "gear.tool")
        (installed / "settings.json").write_text("{}", encoding="utf-8")
        before, rename = self.tree(installed), os.rename

        def failing(source, target):
            if Path(target) == installed and "new-" in str(source):
                raise OSError("disk trouble")
            rename(source, target)
        with mock.patch.object(addons.os, "rename", side_effect=failing):
            self.assertIn("disk trouble", self.install_again(self.package(self.tmp / "newer", "0.2.0")))
        self.assertEqual(self.tree(installed), before)
        self.assertEqual(self.left_over(), [])

    @unittest.skipUnless(os.name == "nt", "an open file blocks its removal on Windows only")
    def test_an_update_of_files_in_use_is_done_at_the_next_start(self):
        from Gui import addons_page

        installed = self.package(self.mod / "gear.tool")
        with open(installed / "tool.pyd", "rb"):
            state = addons.install(self.package(self.tmp / "newer", "0.2.0"), self.mod, replace=True)
            self.assertEqual((state.version, state.pending_update), ("0.1.0", "0.2.0"))
            self.assertEqual(addons_page.status_text(state), "Updated to 0.2.0 at the next start")
            (installed / "settings.json").write_text("later", encoding="utf-8")
            self.assertEqual(addons.apply_pending(self.mod), ())  # still in use: waits on, and the old one loads
            self.assertEqual(self.listed()[0].pending_update, "0.2.0")
        self.assertEqual(addons.apply_pending(self.mod), ())
        self.assertEqual([(s.version, s.problems, s.pending_update) for s in self.listed()], [("0.2.0", (), "")])
        self.assertEqual((installed / "settings.json").read_text(), "later")
        self.assertEqual(self.left_over(), [])

    @unittest.skipUnless(os.name == "nt", "an open file blocks its removal on Windows only")
    def test_remove_and_a_later_install_drop_an_update_that_waits(self):
        installed = self.package(self.mod / "gear.tool")
        for last in (lambda: addons.remove("gear.tool", self.mod),
                     lambda: addons.install(self.package(self.tmp / "third", "0.3.0"), self.mod, replace=True)):
            with open(installed / "tool.pyd", "rb"):
                addons.install(self.package(self.tmp / "newer", "0.2.0"), self.mod, replace=True)
            last()
            self.assertEqual(self.left_over(), [])
            self.package(installed)

    def test_enter_removes_and_replaces_nothing(self):
        """The questions of the page: No is the default button where something would go."""
        import ast

        tree = ast.parse((Path(addons.__file__).resolve().parents[1] / "Gui" / "addons_page.py").read_text("utf-8"))
        defaults = {next(text for text in ("Install this", "Replace the", "Remove this") if text in ast.unparse(call)):
                    ast.unparse(call.args[-1]) for call in ast.walk(tree)
                    if isinstance(call, ast.Call) and ast.unparse(call.func) == "box.question"}
        self.assertEqual(defaults, {"Install this": "box.Yes", "Replace the": "box.No", "Remove this": "box.No"})

    def test_an_add_on_that_registers_nothing_has_failed(self):
        """F-19-12"""
        from Gui import addons_page

        self.addCleanup(addons._AT_START.clear)
        self.package(self.mod / "gear.tool")
        at_start = [str(self.mod / "gear.tool")]
        addons.note_start(self.mod, at_start, {"gear.tool"})
        self.assertFalse(self.listed()[0].failed)  # unticked at the start
        addons.note_start(self.mod, at_start)
        self.assertEqual(addons_page.status_text(self.listed()[0]), "Failed to load; see the Report view")
        addons.install(self.package(self.tmp / "newer", "0.2.0"), self.mod, replace=True)
        self.assertEqual(addons_page.status_text(self.listed()[0]), "Loads at the next start")

    def test_the_compiled_files_of_a_source_folder_are_left_out(self):
        """F-19-5"""
        source = self.package(self.tmp / "work")
        (source / "__pycache__").mkdir()
        (source / "__pycache__" / "InitGui.cpython-314.pyc").write_bytes(b"x")
        self.assertEqual(self.install_again(source), "")
        self.assertEqual([(s.version, s.problems) for s in self.listed()], [("0.1.0", ())])
        self.assertEqual(list(self.mod.rglob("*.pyc")), [])


class ApprovalOfTheContent(Base):
    """F-19-2: an approval is for the files that were approved, not for any package of the same id and version."""

    package = NothingIsLost.package

    def setUp(self):
        super().setUp()
        addons.install(self.package(self.tmp / "first"), self.mod)
        self.assertEqual(addons.approve("gear.tool", self.mod).trust, "approved")

    def trust(self):
        return [s.trust for s in self.listed()]

    def test_control_the_same_files_installed_again_stay_approved(self):
        addons.install(self.package(self.tmp / "same"), self.mod, replace=True)
        self.assertEqual(self.trust(), ["approved"])

    def test_remove_takes_the_approval_back(self):
        addons.remove("gear.tool", self.mod)
        addons.install(self.package(self.tmp / "other", publisher="Other", **{"InitGui.py": "# other\n"}), self.mod)
        self.assertEqual(self.trust(), ["unverified"])

    def test_other_files_of_the_same_version_are_not_approved(self):
        addons.install(self.package(self.tmp / "other", publisher="Other", **{"InitGui.py": "# other\n"}), self.mod,
                       replace=True)
        self.assertEqual(self.trust(), ["unverified"])

    def test_files_and_manifest_changed_in_place_are_not_approved(self):
        self.package(self.mod / "gear.tool", **{"InitGui.py": "# changed\n"})
        self.assertEqual(self.trust(), ["unverified"])

    def test_a_changed_file_is_not_approved(self):
        (self.mod / "gear.tool" / "tool.pyd").write_text("changed", encoding="utf-8")
        self.assertEqual(self.trust(), ["unverified"])

    def test_the_ribbon_drops_and_takes_the_approval_with_the_files(self):
        tab = TabSpec("gear", "Gears", (GroupSpec("G", (ButtonSpec("B", "Gear_B"),)),))
        contribution = Contribution("gear.tool", "0.1.0", (tab,))
        addons.refresh_trust(self.mod)
        self.assertTrue(ribbon.is_approved(contribution))
        addons.install(self.package(self.tmp / "other", **{"InitGui.py": "# other\n"}), self.mod, replace=True)
        addons.refresh_trust(self.mod)
        self.assertFalse(ribbon.is_approved(contribution))
        addons.approve("gear.tool", self.mod)
        addons.refresh_trust(self.mod)
        self.assertTrue(ribbon.is_approved(contribution))
        before = ribbon.revision()
        addons.refresh_trust(self.mod)
        self.assertEqual(ribbon.revision(), before)  # nothing new: the ribbon is not built again

    def test_the_signed_digests_cannot_be_edited(self):
        path = Path(self.approvals)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.package(self.mod / "gear.tool", **{"InitGui.py": "# changed\n"})
        data["contents"]["gear.tool"] = addons.digest_file(self.mod / "gear.tool" / addons.MANIFEST_NAME)
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.trust(), ["unverified"])

    def test_an_approval_of_1_1_6_names_no_content_and_is_not_shown(self):
        """Lead's decision, 2026-12-24: unverified until it is approved again."""
        ribbon.write_approvals({"gear.tool": "0.1.0"})
        self.assertEqual(self.trust(), ["unverified"])

    def test_an_emptied_approvals_file_is_taken_over(self):
        ribbon.refresh_approvals()
        ribbon.write_approvals({})
        ribbon.refresh_approvals()
        self.assertEqual(dict(ribbon._APPROVALS), {})


class PageRows(Base):
    """The page's cells (`Gui/addons_page.py`), without Qt."""

    def test_row_texts_and_status(self):
        from Gui import addons_page as page

        self.assertEqual([label for label, _tip in page.columns()],
                         ["Enabled", "Add-on", "Version", "Publisher", "Ribbon tabs", "Trust", "Status"])
        self.assertTrue(all(tip for _label, tip in page.columns()))
        state = addons.install(self.zip, self.mod)
        self.assertEqual(page.row_texts(state),
                         ("", "Sample Blocks", "0.1.0", "FoamCAD", "Sample Blocks", "Unverified",
                          "Loads at the next start"))
        loaded = replace(state, loaded=True)
        self.assertEqual(page.status_text(loaded), "")
        self.assertEqual(page.status_text(loaded, "tab label 'X' belongs to a built-in tab"),
                         "tab label 'X' belongs to a built-in tab")
        off = replace(loaded, enabled=False)
        self.assertEqual(page.status_text(off), "Disabled; unloaded at the next start")
        bad = replace(loaded, problems=("a", "b"))
        self.assertEqual(page.status_text(bad), "a; b")
        going = replace(bad, pending_removal=True)
        self.assertEqual(page.status_text(going), "Removed at the next start")

    def test_the_page_is_listed_in_the_build_and_holds_no_application_import_at_module_level(self):
        cmake = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        for name in ("foamcad/addons.py", "Gui/addons_page.py", "Test/test_addon_manager.py",
                     "Test/p34_r3b_addons_gui_check.py", "Test/fixtures/sample_addon/foamcad-addon.json",
                     "Test/fixtures/sample_addon/InitGui.py", "Test/fixtures/sample_addon/sample_blocks_addon.py"):
            self.assertIn(name, cmake)
        code = ("import sys; from Gui import addons_page; "
                "bad = [m for m in sys.modules if m.split('.')[0] in ('FoamApp', 'FoamGui', 'PySide', 'PySide6')]; "
                "print(bad); sys.exit(1 if bad else 0)")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
