# SPDX-License-Identifier: LGPL-2.1-or-later
"""The public ribbon extension hook and its GUI adapter (ADR-EXT-001)."""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad import ribbon  # noqa: E402
from foamcad.capability.modes import (WORKER_INTERACTIVE_REFUSAL, BuildProfile,  # noqa: E402
                                      ExtensionTrust, OperatingMode, resolve)
from foamcad.ribbon import (ButtonSpec, Contribution, GroupSpec,  # noqa: E402
                            RibbonExtensionError, TabSpec)


def sample(ext="acme.tools", version="1.0", label="Acme", tab_id="main", **tab):
    return Contribution(ext, version, (
        TabSpec(tab_id, label, (GroupSpec("Build", (
            ButtonSpec("Block", "Acme_Block", operation="ACME.BLOCK"),
            ButtonSpec("Variants", "Acme_Variants", menu=(ButtonSpec("Tall", "Acme_Tall"),)),
        )),), **tab),
    ))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        ribbon._reset_for_tests()

    tearDown = setUp

    def test_imports_without_gui_or_kernel(self):
        code = ("import sys; import foamcad.ribbon; "
                "bad = [m for m in sys.modules if m.split('.')[0] in "
                "('FoamCAD', 'FoamGui', 'PySide', 'PySide2', 'PySide6', 'PyQt5', 'Gui', 'Part')]; "
                "print(bad); sys.exit(1 if bad else 0)")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_register_enumerate_unregister(self):
        before = ribbon.revision()
        self.assertTrue(ribbon.register(sample()))
        self.assertGreater(ribbon.revision(), before)
        self.assertEqual([c.extension_id for c in ribbon.contributions()], ["acme.tools"])
        self.assertTrue(ribbon.unregister("acme.tools"))
        self.assertFalse(ribbon.unregister("acme.tools"))
        self.assertEqual(ribbon.contributions(), ())

    def test_identical_repeat_is_idempotent(self):
        ribbon.register(sample())
        revision = ribbon.revision()
        self.assertFalse(ribbon.register(sample()))
        self.assertEqual(ribbon.revision(), revision)

    def test_conflicting_registration_is_rejected_atomically(self):
        ribbon.register(sample())
        revision = ribbon.revision()
        with self.assertRaises(RibbonExtensionError):
            ribbon.register(sample(version="2.0"))
        self.assertEqual(ribbon.contributions(), (sample(),))
        self.assertEqual(ribbon.revision(), revision)

    def test_label_collisions_across_extensions_and_builtins(self):
        ribbon.register(sample())
        with self.assertRaisesRegex(RibbonExtensionError, "already in use"):
            ribbon.register(sample(ext="other.ext"))
        ribbon.reserve_labels({"Design"})
        with self.assertRaisesRegex(RibbonExtensionError, "already in use"):
            ribbon.register(sample(ext="other.ext", label="Design"))
        self.assertEqual(len(ribbon.contributions()), 1)

    def test_invalid_contributions(self):
        group = GroupSpec("G", (ButtonSpec("B", "Cmd"),))
        cases = {
            "invalid extension_id": Contribution("Bad Id", "1", (TabSpec("t", "T", (group,)),)),
            "not supported": Contribution("a.b", "1", (TabSpec("t", "T", (group,)),), api_version="2"),
            "version is required": Contribution("a.b", "", (TabSpec("t", "T", (group,)),)),
            "at least one tab": Contribution("a.b", "1", ()),
            "duplicate tab_id": Contribution("a.b", "1", (TabSpec("t", "T", (group,)),
                                                          TabSpec("t", "U", (group,)))),
            "invalid tab_id": Contribution("a.b", "1", (TabSpec("T!", "T", (group,)),)),
            "at least one group": Contribution("a.b", "1", (TabSpec("t", "T", ()),)),
            "duplicate command": Contribution("a.b", "1", (TabSpec("t", "T", (GroupSpec(
                "G", (ButtonSpec("B", "Cmd"), ButtonSpec("C", "Cmd"))),)),)),
            "one level deep": Contribution("a.b", "1", (TabSpec("t", "T", (GroupSpec("G", (
                ButtonSpec("B", "Cmd", menu=(ButtonSpec("C", "C2", menu=(ButtonSpec("D", "D"),)),)),)),)),)),
            "stock icon key or an absolute": Contribution("a.b", "1", (TabSpec("t", "T", (GroupSpec(
                "G", (ButtonSpec("B", "Cmd", icon="icons/box.svg"),)),)),)),
            "expected Contribution": {"extension_id": "a.b"},
        }
        for message, contribution in cases.items():
            with self.subTest(message), self.assertRaisesRegex(RibbonExtensionError, message):
                ribbon.register(contribution)
        self.assertEqual(ribbon.contributions(), ())

    def test_extension_icons_must_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            icon = os.path.join(folder, "block.svg")
            spec = lambda path: Contribution("a.b", "1", (TabSpec("t", "T", (GroupSpec(  # noqa: E731
                "G", (ButtonSpec("B", "Cmd", icon=path),)),)),))
            with self.assertRaisesRegex(RibbonExtensionError, "not found"):
                ribbon.register(spec(icon))
            Path(icon).write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
            self.assertTrue(ribbon.register(spec(icon)))


class StockIconKeyTests(unittest.TestCase):
    """BUG-2285: ButtonSpec.icon accepts a stock icon key, so an add-on can follow the stock-icons-only rule."""

    def setUp(self):
        ribbon._reset_for_tests()

    def test_a_stock_icon_key_registers_and_reaches_the_ribbon_record(self):
        from Gui import ribbon_extensions  # noqa: PLC0415

        spec = Contribution("a.b", "1", (TabSpec("t", "T", (GroupSpec(
            "G", (ButtonSpec("B", "Cmd", icon="bindsketch"), ButtonSpec("U", "Cmd2", icon="no_such_key"))),)),))
        self.assertTrue(ribbon.register(spec))
        tab = ribbon_extensions.to_ribbon_tab(spec.tabs[0])
        self.assertEqual([b.icon for b in tab.groups[0].buttons], ["bindsketch", ""])


class ApprovalStoreTests(unittest.TestCase):
    """BUG-2286: a signed approvals file lets the host approve an add-on version."""

    def setUp(self):
        ribbon._reset_for_tests()
        self.addCleanup(ribbon._reset_for_tests)

    def _contribution(self):
        return Contribution("foam.scan", "1.2", (TabSpec("t", "FoamScan", (GroupSpec(
            "G", (ButtonSpec("B", "Cmd"),)),)),))

    def test_approve_marks_the_tab_verified(self):
        from Gui import ribbon_extensions  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as folder:
            os.environ["FOAMCAD_APPROVALS_FILE"] = os.path.join(folder, "ext-approvals.json")
            self.addCleanup(os.environ.pop, "FOAMCAD_APPROVALS_FILE", None)
            ribbon.register(self._contribution())
            tabs, _ = ribbon_extensions.admitted_tabs(None, frozenset())
            self.assertTrue(tabs[0].tab.label.endswith("(unverified)"))
            ribbon.approve("foam.scan", "1.2")
            tabs, _ = ribbon_extensions.admitted_tabs(None, frozenset())
            self.assertEqual(tabs[0].tab.label, "FoamScan")
            self.assertTrue(tabs[0].approved)

    def test_a_hand_edited_file_is_not_honoured(self):
        with tempfile.TemporaryDirectory() as folder:
            store = os.path.join(folder, "ext-approvals.json")
            ribbon.approve("foam.scan", "1.2", store)
            self.assertEqual(ribbon.read_approvals(store), {"foam.scan": "1.2"})
            Path(store).write_text(Path(store).read_text(encoding="utf-8").replace("1.2", "9.9"), encoding="utf-8")
            self.assertEqual(ribbon.read_approvals(store), {})

    def test_a_new_version_needs_a_new_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            store = os.path.join(folder, "ext-approvals.json")
            ribbon.approve("foam.scan", "1.1", store)
            ribbon.refresh_approvals(store)
            self.assertFalse(ribbon.is_approved(self._contribution()))


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        ribbon._reset_for_tests()

    tearDown = setUp

    def test_trust_comes_from_host_approvals_only(self):
        contribution = sample()
        policy = resolve(BuildProfile.STANDARD, OperatingMode.STANDARD)
        admitted, _, extension = ribbon.admit(contribution, policy)
        self.assertTrue(admitted)
        self.assertEqual(extension.trust, ExtensionTrust.DECLARED)
        ribbon.set_approvals({"acme.tools": "0.9"})  # another version is not approval
        self.assertEqual(ribbon.admit(contribution, policy)[2].trust, ExtensionTrust.DECLARED)
        ribbon.set_approvals({"acme.tools": "1.0"})
        self.assertEqual(ribbon.admit(contribution, policy)[2].trust, ExtensionTrust.APPROVED)
        self.assertFalse(policy.marks_externally_modified)

    def test_provenance_recorded_once_per_trust_and_version(self):
        policy = resolve(BuildProfile.STANDARD, OperatingMode.ADVANCED)
        for _ in range(3):
            ribbon.admit(sample(), policy)
        self.assertEqual([(e.name, e.trust.value, e.origin) for e in policy.extensions],
                         [("acme.tools", "declared", "ribbon")])

    def test_mode_matrix(self):
        checked = 0
        for profile in BuildProfile:
            for mode in OperatingMode:
                try:
                    policy = resolve(profile, mode)
                except ValueError:  # e.g. Standard profile in Developer mode
                    continue
                checked += 1
                for approved in (False, True):
                    ribbon.set_approvals({"acme.tools": "1.0"} if approved else {})
                    with self.subTest(profile=profile.value, mode=mode.value, approved=approved):
                        admitted, reason, _ = ribbon.admit(sample(), policy)
                        # ISSUE-27: Worker loads no interactive extension, approved
                        # or not -- the same rule as the release registry audit.
                        expected = profile != BuildProfile.WORKER
                        self.assertEqual(admitted, expected, reason)
                        if profile == BuildProfile.WORKER:
                            self.assertIn(WORKER_INTERACTIVE_REFUSAL, reason)
        self.assertGreaterEqual(checked, 5)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        ribbon._reset_for_tests()

    tearDown = setUp

    def test_conversion_to_ribbon_records(self):
        from Gui.ribbon_extensions import to_ribbon_tab
        from Gui.ribbon_spec import RibbonButton, RibbonTab
        tab = to_ribbon_tab(sample().tabs[0])
        self.assertIsInstance(tab, RibbonTab)
        self.assertEqual((tab.label, tab.workbench), ("Acme", ""))
        block, variants = tab.groups[0].buttons
        self.assertEqual(block, RibbonButton("Block", "Acme_Block", "", "wired", "ACME.BLOCK"))
        self.assertEqual(variants.menu[0].action, "Acme_Tall")

    def test_admitted_tabs_label_unverified_and_keys_are_stable(self):
        from Gui.ribbon_extensions import UNVERIFIED, admitted_tabs
        ribbon.register(sample())
        ribbon.register(sample(ext="beta.ext", label="Beta", workbench="PartWorkbench"))
        ribbon.set_approvals({"beta.ext": "1.0"})
        tabs, refusals = admitted_tabs(resolve(BuildProfile.STANDARD, OperatingMode.STANDARD))
        self.assertEqual(refusals, ())
        self.assertEqual([(t.key, t.tab.label, t.tab.workbench) for t in tabs], [
            ("ext:acme.tools/main", "Acme" + UNVERIFIED, ""),
            ("ext:beta.ext/main", "Beta", "PartWorkbench"),
        ])

    def test_worker_refusal_and_builtin_clash_produce_no_tabs(self):
        from Gui.ribbon_extensions import admitted_tabs
        ribbon.register(sample())
        tabs, refusals = admitted_tabs(resolve(BuildProfile.WORKER, OperatingMode.STANDARD))
        self.assertEqual(tabs, ())
        self.assertEqual(refusals[0][0], "acme.tools")
        ribbon._reset_for_tests()
        ribbon.register(sample(label="Design"))  # registered before the GUI reserved labels
        tabs, refusals = admitted_tabs(None)
        self.assertEqual(tabs, ())
        self.assertIn("built-in", refusals[0][1])

    def test_live_catalogs_follow_the_registry(self):
        from Gui.command_search import catalog
        from Gui.layout_context import command_catalog
        policy = resolve(BuildProfile.STANDARD, OperatingMode.STANDARD)
        builtin_search, builtin_layout = len(catalog(policy)), len(command_catalog(policy))
        ribbon.register(sample())
        actions = {e.action for e in catalog(policy)}
        self.assertTrue({"Acme_Block", "Acme_Variants", "Acme_Tall"} <= actions)
        self.assertEqual(len(command_catalog(policy)), builtin_layout + 3)
        ribbon.unregister("acme.tools")
        self.assertEqual(len(catalog(policy)), builtin_search)
        self.assertEqual(len(command_catalog(policy)), builtin_layout)
        ribbon.register(sample())
        worker = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        self.assertNotIn("Acme_Block", {e.action for e in catalog(worker)})

    def test_builtin_spec_is_unchanged(self):
        """Registering an extension leaves the built-in spec alone.

        BUG-621/662: compared against a snapshot taken before registration, not
        literal counts that every concurrent ribbon addition broke.
        """
        from Gui.ribbon_spec import RIBBON_SPEC, iter_buttons

        def shape():
            return (
                len(RIBBON_SPEC),
                sum(len(g.buttons) for t in RIBBON_SPEC for g in t.groups),
                tuple((t.label, g.label, b.action) for t, g, b in iter_buttons()),
            )

        before = shape()
        ribbon.register(sample())
        self.assertEqual(shape(), before)
        self.assertNotIn("Acme_Block", {b.action for _, _, b in iter_buttons()})


class LoadGateTests(unittest.TestCase):
    """ISSUE-27: per-extension disable, Worker reconciliation, incremental sync."""

    def setUp(self):
        ribbon._reset_for_tests()

    tearDown = setUp

    def test_disabled_extension_is_refused_with_the_preference_named(self):
        from Gui.ribbon_extensions import DISABLED_REASON, admitted_tabs, parse_disabled
        self.assertEqual(parse_disabled(" Acme.Tools ; beta.ext,,"), {"acme.tools", "beta.ext"})
        self.assertEqual(parse_disabled(""), frozenset())
        ribbon.register(sample())
        ribbon.register(sample(ext="beta.ext", label="Beta"))
        policy = resolve(BuildProfile.STANDARD, OperatingMode.STANDARD)
        tabs, refusals = admitted_tabs(policy, parse_disabled("ACME.tools"))
        self.assertEqual([t.extension_id for t in tabs], ["beta.ext"])
        self.assertEqual(refusals, (("acme.tools", DISABLED_REASON),))
        self.assertEqual([e.name for e in policy.extensions], ["beta.ext"], "no provenance for a disabled one")
        self.assertEqual(len(admitted_tabs(policy, frozenset())[0]), 2, "default: nothing disabled")

    def test_release_audit_and_mode_policy_share_the_worker_rule(self):
        from foamcad.release import extensions as release
        self.assertIn("WORKER_INTERACTIVE_REFUSAL", vars(release))
        ribbon.set_approvals({"acme.tools": "1.0"})
        admitted, reason, extension = ribbon.admit(sample(), resolve(BuildProfile.WORKER, OperatingMode.STANDARD))
        self.assertEqual(extension.trust, ExtensionTrust.APPROVED)
        self.assertFalse(admitted)
        self.assertIn(WORKER_INTERACTIVE_REFUSAL, reason)

    def test_plan_pages_rebuilds_only_changed_tabs(self):
        from Gui.ribbon_extensions import admitted_tabs, plan_pages
        policy = resolve(BuildProfile.STANDARD, OperatingMode.STANDARD)
        ribbon.register(sample())
        ribbon.register(sample(ext="beta.ext", label="Beta"))
        before, _ = admitted_tabs(policy, frozenset())
        shown = [(t.key, t) for t in before]
        self.assertEqual(plan_pages(shown, before), ([], []))
        ribbon.register(sample(ext="gamma.ext", label="Gamma"))
        after, _ = admitted_tabs(policy, frozenset())
        self.assertEqual(plan_pages(shown, after), ([], [after[2]]))
        ribbon.set_approvals({"beta.ext": "1.0"})  # beta's label loses "(unverified)"
        approved, _ = admitted_tabs(policy, frozenset())
        self.assertEqual(plan_pages(shown, approved), (["ext:beta.ext/main"], list(approved[1:])))
        ribbon.unregister("acme.tools")
        remaining, _ = admitted_tabs(policy, frozenset())
        remove, build = plan_pages(shown, remaining)
        self.assertEqual(remove, ["ext:acme.tools/main", "ext:beta.ext/main"])
        self.assertEqual([t.key for t in build], ["ext:beta.ext/main", "ext:gamma.ext/main"])
        self.assertEqual(plan_pages([("ext:old/main", None)], ()), (["ext:old/main"], []))

    def test_init_gate_disables_only_user_mod_folders_before_initgui(self):
        # Runs the real Init.py block the way FoamCAD runs Init.py: separate
        # globals and locals, so a comprehension scope bug would surface here.
        source = (ROOT / "Init.py").read_text(encoding="utf-8")
        block = source[source.index("# Ribbon extension load gate"):]

        class Params:
            def GetString(self, key, default):
                return "acme.tools; FoamCAD ;Part;missing" if key == "Disabled" else default

        with tempfile.TemporaryDirectory() as home:
            for folder in ("Acme.Tools", "Other"):
                os.makedirs(os.path.join(home, "Mod", folder))
            config = {"DisabledAddons": "Preexisting"}
            fake = type("FoamCAD", (), {
                "ParamGet": staticmethod(lambda path: Params()),
                "getUserAppDataDir": staticmethod(lambda: home + os.sep),
                "ConfigGet": staticmethod(config.get),
                "ConfigSet": staticmethod(config.__setitem__),
                "Console": type("Console", (), {"PrintLog": staticmethod(print),
                                                "PrintWarning": staticmethod(self.fail)}),
            })
            exec(compile(block, "Init.py", "exec"), {"FoamApp": fake, "os": os}, {})
        self.assertEqual(config["DisabledAddons"], "Preexisting;Acme.Tools")


class ApprovalsPathTests(unittest.TestCase):
    """The approvals file follows a custom profile (FOAMCAD_USER_DATA, else FOAMCAD_USER_HOME)."""

    def path_with(self, **env):
        keys = ("FOAMCAD_APPROVALS_FILE", "FOAMCAD_USER_DATA", "FOAMCAD_USER_HOME", "APPDATA")
        with mock.patch.dict(os.environ, {k: v for k, v in env.items()}, clear=False):
            for key in keys:
                if key not in env:
                    os.environ.pop(key, None)
            return ribbon.approvals_path()

    def test_explicit_file_wins(self):
        self.assertEqual(self.path_with(FOAMCAD_APPROVALS_FILE="X.json", FOAMCAD_USER_HOME="H"), "X.json")

    def test_user_home(self):
        self.assertEqual(self.path_with(FOAMCAD_USER_HOME="H", APPDATA="A"),
                         os.path.join("H", "FoamCAD", "ext-approvals.json"))

    def test_user_data_before_user_home(self):
        self.assertEqual(self.path_with(FOAMCAD_USER_DATA="D", FOAMCAD_USER_HOME="H", APPDATA="A"),
                         os.path.join("D", "FoamCAD", "ext-approvals.json"))

    def test_default_unchanged(self):
        self.assertEqual(self.path_with(APPDATA="A"), os.path.join("A", "FoamCAD", "ext-approvals.json"))


if __name__ == "__main__":
    unittest.main()
