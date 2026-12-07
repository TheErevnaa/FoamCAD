# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parity/attestation infrastructure tests: staleness, scheduling, fail-closed.

Plain CPython. No FoamCAD, no display, no Task Scheduler write, no build.

Three behaviours carry the weight here, and each is a *refusal* rather than a
capability:

  * `clear_stale_records` must remove every parity record before a cycle, so a
    comparison can never pair records from different runs or revisions. This
    exact stale pairing produced 67 phantom divergences once already.
  * `schtasks_*_args` must build the scheduler command correctly *without*
    registering anything, so the argument construction is reviewable and
    testable rather than discovered at 02:30.
  * `compare_profile` must never manufacture a pass: one build root is OPEN,
    two revisions is FAIL, a dirty tree is FAIL.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))
if str(_MODULE / "Distribution") not in sys.path:
    sys.path.insert(0, str(_MODULE / "Distribution"))
if str(_MODULE / "Test") not in sys.path:
    sys.path.insert(0, str(_MODULE / "Test"))  # test_provenance, when run as Test.test_parity_infra

from foamcad.release.model import Decision  # noqa: E402
from foamcad.release.profiles import BuildArtifact, BuildAttestation  # noqa: E402

import gui_evidence  # noqa: E402
import nightly_parity  # noqa: E402
import profile_attestation  # noqa: E402
from gui_evidence import (  # noqa: E402
    GuiEvidenceError,
    GuiSessionResult,
    evidence_document,
    find_foamcad_gui,
    run_gui_session,
)
from nightly_parity import (  # noqa: E402
    DEFAULT_TASK_NAME,
    NightlyError,
    clear_stale_records,
    pairing_findings,
    read_records,
    run_cycle,
    schtasks_create_args,
    schtasks_delete_args,
    schtasks_query_args,
    task_command,
)
from profile_attestation import (  # noqa: E402
    AttestationError,
    attest,
    campaign,
    compare_profile,
    default_root_id,
    inventory_profile,
    load_attestation,
    profile_invariants,
    select_artifacts,
)
from test_provenance import git_available, make_repo  # noqa: E402

ZERO = "0" * 64
ONE = "1" * 64
REV_A = "a" * 40
REV_B = "b" * 40


def write_record(directory: Path, environment: str, **overrides) -> Path:
    """A parity record shaped like the one rg5_parity_check.py writes."""
    record = {
        "gate": "RG5",
        "environment": environment,
        "runtime": {"exe": "FoamCAD", "core": "0.1.0", "build_revision": "deadbee"},
        "recorded_at": "2026-07-18T00:00:00",
        "outcomes": [
            {"seq": 1, "command_id": "CAD.CREATE_BOX", "status": "COMMITTED", "artifact_kinds": ["solid"]},
            {"seq": 2, "command_id": "CAD.FILLET", "status": "COMMITTED", "artifact_kinds": ["solid"]},
        ],
        "semantic_digest": ZERO,
        "exercised": ["CAD.CREATE_BOX", "CAD.FILLET"],
    }
    record.update(overrides)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"record-{environment}.json"
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


# ==========================================================================
# stale-record hygiene -- the phantom-divergence guard


class StaleRecordTests(unittest.TestCase):
    def test_every_record_is_removed_before_a_cycle(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            write_record(evidence, "gui")
            removed = clear_stale_records(evidence)
            self.assertEqual(sorted(removed), ["record-gui.json", "record-headless.json"])
            self.assertEqual(list(evidence.glob("record-*.json")), [])

    def test_unrelated_files_survive(self):
        """The cycle clears parity records, not the operator's evidence directory."""
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            keep = evidence / "coverage-notes.json"
            keep.write_text("{}", encoding="utf-8")
            other = evidence / "summary.txt"
            other.write_text("notes", encoding="utf-8")
            removed = clear_stale_records(evidence)
            self.assertEqual(removed, ("record-headless.json",))
            self.assertTrue(keep.is_file())
            self.assertTrue(other.is_file())

    def test_clearing_a_missing_directory_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(clear_stale_records(Path(temporary) / "absent"), ())

    def test_clearing_an_empty_directory_returns_nothing(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            evidence.mkdir()
            self.assertEqual(clear_stale_records(evidence), ())

    def test_a_record_that_cannot_be_removed_aborts_the_cycle(self):
        """Better to refuse the cycle than to run it with a survivor present."""
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "gui")
            original = Path.unlink

            def refuse(self, *args, **kwargs):
                if self.name.startswith("record-"):
                    raise OSError(13, "permission denied")
                return original(self, *args, **kwargs)

            Path.unlink = refuse
            try:
                with self.assertRaises(NightlyError) as context:
                    clear_stale_records(evidence)
            finally:
                Path.unlink = original
            self.assertIn("stale parity record", str(context.exception))


class RecordPairingTests(unittest.TestCase):
    def test_matching_records_produce_no_findings(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            write_record(evidence, "gui")
            records = read_records(evidence)
            self.assertEqual(sorted(records), ["gui", "headless"])
            self.assertEqual(pairing_findings(records), ())

    def test_a_missing_half_is_reported_not_assumed(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            findings = pairing_findings(read_records(evidence))
            self.assertTrue(any("no gui record" in item for item in findings))

    def test_different_binaries_are_reported(self):
        """The independent lock on stale pairing: same run, same binary."""
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            write_record(evidence, "gui", runtime={"build_revision": "cafe123"})
            findings = pairing_findings(read_records(evidence))
            self.assertTrue(any("different binaries" in item for item in findings))

    def test_different_corpus_lengths_are_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            write_record(
                evidence, "gui",
                outcomes=[{"seq": 1, "command_id": "CAD.CREATE_BOX", "status": "COMMITTED",
                           "artifact_kinds": ["solid"]}],
            )
            findings = pairing_findings(read_records(evidence))
            self.assertTrue(any("different corpus lengths" in item for item in findings))

    def test_different_operations_are_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            write_record(evidence, "gui", exercised=["CAD.CREATE_BOX", "CAD.CHAMFER"])
            findings = pairing_findings(read_records(evidence))
            self.assertTrue(any("different operations" in item for item in findings))

    def test_divergent_semantic_digests_are_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            write_record(evidence, "headless")
            write_record(evidence, "gui", semantic_digest=ONE)
            findings = pairing_findings(read_records(evidence))
            self.assertTrue(any("semantic digests differ" in item for item in findings))

    def test_unreadable_records_are_skipped_not_credited(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            evidence.mkdir()
            (evidence / "record-gui.json").write_text("{not json", encoding="utf-8")
            write_record(evidence, "headless")
            records = read_records(evidence)
            self.assertEqual(sorted(records), ["headless"])
            self.assertTrue(any("no gui record" in item for item in pairing_findings(records)))


class CycleTests(unittest.TestCase):
    def test_a_missing_harness_aborts_before_anything_runs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "corpus").mkdir()
            (root / "src").mkdir()
            with self.assertRaises(NightlyError) as context:
                run_cycle(root)
            self.assertIn("parity harness", str(context.exception))


# ==========================================================================
# Task Scheduler argument construction (no scheduler is touched)


class SchtasksArgumentTests(unittest.TestCase):
    def test_create_arguments_are_a_daily_unelevated_job(self):
        args = schtasks_create_args(Path("N:/FoamCAD/foamcad-src"), at="02:30")
        self.assertEqual(args[0], "schtasks")
        self.assertEqual(args[1], "/Create")
        self.assertIn("/SC", args)
        self.assertEqual(args[args.index("/SC") + 1], "DAILY")
        self.assertEqual(args[args.index("/ST") + 1], "02:30")
        self.assertEqual(args[args.index("/TN") + 1], DEFAULT_TASK_NAME)
        self.assertEqual(args[args.index("/RL") + 1], "LIMITED")
        self.assertIn("/F", args)

    def test_the_task_runs_this_module_with_run(self):
        args = schtasks_create_args(Path("N:/FoamCAD/foamcad-src"))
        command = args[args.index("/TR") + 1]
        self.assertIn("nightly_parity.py", command)
        self.assertIn("--run", command)
        self.assertIn("--root", command)

    def test_every_path_in_the_command_is_quoted(self):
        """A task registered from an unquoted path breaks the day the tree moves.

        Verified by re-parsing the command the way a shell would: every token
        that contains a space must have arrived inside quotes, and no bare
        fragment of a path may survive as its own argument.
        """
        import shlex

        command = task_command(Path("C:/my src/foamcad"), python="C:/py 3.11/python.exe")
        self.assertEqual(command.count('"') % 2, 0)
        tokens = shlex.split(command, posix=False)
        self.assertNotIn("src", tokens)   # "my src" must not have split
        self.assertNotIn("3.11/python.exe", tokens)
        spaced = [item for item in tokens if " " in item]
        self.assertTrue(spaced, "no multi-word path survived; the fixture is wrong")
        for token in spaced:
            self.assertTrue(
                token.startswith('"') and token.endswith('"'),
                f"path token was not quoted: {token}",
            )
        self.assertIn("--run", tokens)

    def test_extra_flags_are_carried_into_the_scheduled_command(self):
        args = schtasks_create_args(Path("D:/x"), extra=("--skip-gui",))
        self.assertIn("--skip-gui", args[args.index("/TR") + 1])

    def test_a_custom_task_name_and_time_are_honoured(self):
        args = schtasks_create_args(Path("D:/x"), task_name="Custom-Job", at="23:59")
        self.assertEqual(args[args.index("/TN") + 1], "Custom-Job")
        self.assertEqual(args[args.index("/ST") + 1], "23:59")

    def test_malformed_times_are_refused(self):
        for value in ("2:30", "24:00", "02:60", "0230", "", "02:30:00", "noon"):
            with self.subTest(value=value):
                with self.assertRaises(NightlyError):
                    schtasks_create_args(Path("D:/x"), at=value)

    def test_an_empty_task_name_is_refused(self):
        with self.assertRaises(NightlyError):
            schtasks_create_args(Path("D:/x"), task_name="   ")
        with self.assertRaises(NightlyError):
            schtasks_delete_args(task_name="")

    def test_delete_and_query_arguments(self):
        self.assertEqual(
            schtasks_delete_args(task_name="Job-1"),
            ["schtasks", "/Delete", "/TN", "Job-1", "/F"],
        )
        query = schtasks_query_args(task_name="Job-1")
        self.assertEqual(query[:4], ["schtasks", "/Query", "/TN", "Job-1"])
        self.assertIn("LIST", query)

    def test_show_task_prints_without_registering(self):
        """--show-task must be inert: no schtasks process, no scheduler write."""
        called: list = []
        original = nightly_parity._schtasks
        nightly_parity._schtasks = lambda args: called.append(args) or (0, "")
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                code = nightly_parity.main(["--show-task", "--root", str(_MODULE)])
        finally:
            nightly_parity._schtasks = original
        self.assertEqual(code, 0)
        self.assertEqual(called, [])
        self.assertIn("/Create", buffer.getvalue())
        self.assertIn("/Delete", buffer.getvalue())


# ==========================================================================
# GUI evidence host


RUNNER_SOURCE = """\
import sys
source = open(sys.argv[1], encoding='utf-8').read()
exec(compile(source, 'InitGui.py', 'exec'),
     {'__name__': 'FoamCADGuiEvidenceDriver'}, {})
"""


class GuiEvidenceTests(unittest.TestCase):
    def test_the_driver_source_compiles(self):
        """It runs inside FoamCAD's interpreter, where a syntax error is silent."""
        compile(gui_evidence._DRIVER, "<driver>", "exec")

    def test_the_driver_writes_a_record_and_self_closes(self):
        source = gui_evidence._DRIVER
        self.assertIn("QTimer.singleShot", source)
        self.assertIn("_shutdown", source)
        self.assertIn("application.quit()", source)
        self.assertIn("run_token", source)

    def test_the_driver_is_injected_as_a_module_directory(self):
        """`-M` names the module directory itself; a parent is silently ignored."""
        with tempfile.TemporaryDirectory() as temporary:
            module_dir = gui_evidence.write_driver_module(Path(temporary))
            self.assertEqual(module_dir.name, gui_evidence.DRIVER_MODULE)
            self.assertTrue((module_dir / "Init.py").is_file())
            self.assertTrue((module_dir / "InitGui.py").is_file())
            body = (module_dir / "InitGui.py").read_text(encoding="utf-8")
            self.assertEqual(body, gui_evidence._DRIVER)
            compile(body, "InitGui.py", "exec")

    def test_the_driver_survives_foamcads_split_globals_and_locals(self):
        """Compiling the driver is not running it, and the difference cost a
        working GUI runner.

        FoamCAD executes a module's ``InitGui.py`` with *separate* globals and
        locals mappings. Under that split a top-level ``import time`` binds into
        locals while a top-level ``def`` resolves free names against globals, so
        the driver raised ``name 'time' is not defined`` before it could
        schedule anything. The session then produced no record and hung until
        the host's timeout -- which is indistinguishable from "startup hangs
        before the event loop", and was misdiagnosed as exactly that.

        Every test above this one passed throughout, because they all compile
        the driver and none of them execute it. This one executes it the way
        FoamCAD does.
        """
        import subprocess

        # Run in a child interpreter rather than in this one. The assertion
        # below needs a process with no QApplication, and this process cannot
        # promise that: `test_manipulator_offscreen` imports
        # `options_offscreen_check`, which builds a real QApplication at import
        # time, and under `unittest discover` that has already happened by the
        # time this runs. With one alive the driver schedules instead of
        # refusing, writes no record, and this test failed -- while passing
        # standalone, which read as flakiness rather than as a leaked fixture.
        # A QApplication cannot be reliably torn down, so the precondition is
        # established by starting a clean process instead of assumed.
        with tempfile.TemporaryDirectory() as temporary:
            session = Path(temporary) / "session.json"
            driver = Path(temporary) / "driver_source.py"
            driver.write_text(gui_evidence._DRIVER, encoding="utf-8")
            runner = Path(temporary) / "runner.py"
            runner.write_text(
                # Two distinct mappings, as FoamCAD supplies them. With one
                # mapping this passes even against the broken driver.
                RUNNER_SOURCE,
                encoding="utf-8",
            )
            environment = dict(os.environ)
            environment.update({
                "FOAMCAD_GUI_SESSION_JSON": str(session),
                "FOAMCAD_GUI_SCRIPTS": "",
                "FOAMCAD_GUI_RUN_TOKEN": "token",
            })
            completed = subprocess.run(
                [sys.executable, str(runner), str(driver)],
                env=environment, capture_output=True, text=True, timeout=120,
            )
            # No QApplication in that process, so the driver must record that it
            # could not schedule -- and recording it is the behaviour under test.
            # A driver that died on a NameError writes nothing at all.
            self.assertTrue(
                session.is_file(),
                "the driver wrote no record; child stderr: %s" % completed.stderr[-2000:],
            )
            record = json.loads(session.read_text(encoding="utf-8"))
            self.assertIn("could not schedule GUI work", record["driver_error"])
            self.assertFalse(record["overall_ok"])

    def test_the_driver_runs_a_check_under_its_own_module_name(self):
        """Every check in Test/ guards its entry point on the file stem:

            if __name__ in ("__main__", "gui_workflows_check"): main()

        because ``foamcadcmd <script>`` runs a script as a module named after
        its file. A driver that invented its own ``__name__`` executed the
        definitions and never the ``main()``, and reported 0 pass / 0 fail with
        no error -- a check that silently did nothing.
        """
        self.assertIn("os.path.splitext(os.path.basename(path))[0]",
                      gui_evidence._DRIVER)
        self.assertNotIn('"__name__": "__foamcad_gui_evidence__"',
                         gui_evidence._DRIVER)

    def test_the_driver_ends_its_own_process(self):
        """`quit()` alone did not always unwind this build, and a host timeout
        reads the same as a session that hung before writing anything."""
        self.assertIn("os._exit(0)", gui_evidence._DRIVER)

    def test_the_driver_refuses_to_run_without_a_qapplication(self):
        """Running inline before the GUI exists would interrogate a half-built app."""
        self.assertIn("no QApplication at driver load", gui_evidence._DRIVER)

    def test_qt_plugin_path_requires_a_populated_platforms_directory(self):
        """An empty platforms/ is the failure this discovery exists to avoid."""
        with tempfile.TemporaryDirectory() as temporary:
            pixi = Path(temporary)
            empty = pixi / "Library" / "lib" / "qt6" / "plugins" / "platforms"
            empty.mkdir(parents=True)
            self.assertIsNone(gui_evidence.qt_plugin_path(pixi))
            (empty / "qwindows.dll").write_bytes(b"plugin")
            self.assertEqual(gui_evidence.qt_plugin_path(pixi), empty.parent)

    def test_qt_plugin_path_without_a_pixi_env_is_none(self):
        self.assertIsNone(gui_evidence.qt_plugin_path(None))

    def test_no_scripts_is_an_error_not_an_empty_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(GuiEvidenceError):
                run_gui_session(Path(temporary), [])

    def test_missing_scripts_are_an_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(GuiEvidenceError):
                run_gui_session(Path(temporary), [Path(temporary) / "absent.py"])

    def test_a_missing_gui_binary_fails_with_a_reason(self):
        import os
        from unittest import mock

        # BUG-2572: with FOAMCAD_BUILD_DIR set (every run_checks run) discovery found the real build, the test
        # launched a live GUI and the GUI's hold on the temporary directory failed the cleanup; an override that
        # names an absent binary makes discovery find nothing, which is this test's subject
        absent = {"FOAMCAD_GUI_EXE": str(Path("Z:/definitely/absent/FoamCAD.exe"))}
        with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(os.environ, absent):
            os.environ.pop("FOAMCAD_BUILD_DIR", None)
            root = Path(temporary)
            script = root / "check.py"
            script.write_text("print('[PASS] nothing')\n", encoding="utf-8")
            result = run_gui_session(root, [script], foamcad=None)
            self.assertFalse(result.ok)
            self.assertTrue(result.reason)

    def test_find_gui_honours_an_override_and_rejects_a_missing_path(self):
        import os

        previous = os.environ.get("FOAMCAD_GUI_EXE")
        os.environ["FOAMCAD_GUI_EXE"] = str(Path("Z:/definitely/absent/FoamCAD.exe"))
        try:
            self.assertIsNone(find_foamcad_gui(Path.cwd()))
        finally:
            if previous is None:
                os.environ.pop("FOAMCAD_GUI_EXE", None)
            else:
                os.environ["FOAMCAD_GUI_EXE"] = previous

    def test_session_result_totals_pass_and_fail_counts(self):
        result = GuiSessionResult(
            ok=False, returncode=0, timed_out=False,
            session={"records": [{"passes": 4, "failures": 1}, {"passes": 6, "failures": 0}]},
        )
        self.assertEqual(result.passes, 10)
        self.assertEqual(result.failures, 1)
        self.assertFalse(result.to_dict()["ok"])

    @unittest.skipUnless(git_available(), "git is required to stamp provenance")
    def test_evidence_document_is_provenance_stamped(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            result = GuiSessionResult(ok=False, returncode=None, timed_out=True, reason="timeout")
            document = evidence_document(root, result)
            self.assertEqual(document["format"], gui_evidence.FORMAT)
            self.assertFalse(document["overall_ok"])
            self.assertEqual(len(document["provenance"]["source_revision"]), 40)
            self.assertIn("record_digest", document["provenance"])


# ==========================================================================
# profile attestation -- fail closed


def artifact(path: str, digest: str = ZERO, size: int = 10) -> BuildArtifact:
    return BuildArtifact(path, digest, size, path.endswith((".exe", ".dll")))


def attestation(**overrides) -> BuildAttestation:
    values = dict(
        profile="standard",
        source_revision=REV_A,
        source_dirty=False,
        host_id="host-a",
        root_id="root-a",
        toolchain_sha256=ZERO,
        configure_sha256=ZERO,
        matrix_sha256=ZERO,
        artifacts=(artifact("bin/FoamCAD.exe"), artifact("bin/FoamCADCmd.exe", ONE)),
        checks_passed=29,
        checks_total=29,
        created_ns=1,
    )
    values.update(overrides)
    return BuildAttestation(**values)


def make_build_root(root: Path, profile: str = "standard") -> Path:
    build = root / "build" / "release"
    (build / "bin").mkdir(parents=True, exist_ok=True)
    (build / "Mod" / "FoamCAD").mkdir(parents=True, exist_ok=True)
    (build / "bin" / "FoamCADCmd.exe").write_bytes(b"console")
    if profile != "worker":
        (build / "bin" / "FoamCAD.exe").write_bytes(b"gui")
    (build / "bin" / "runtime.dll").write_bytes(b"dll")
    (build / "Mod" / "FoamCAD" / "Init.py").write_text("# init\n", encoding="utf-8")
    (build / "CMakeCache.txt").write_text(
        "//comment\nCMAKE_BUILD_TYPE:STRING=Release\nCMAKE_HOME_DIRECTORY:INTERNAL=/anywhere\n",
        encoding="utf-8",
    )
    (build / "CMakeFiles").mkdir(exist_ok=True)
    (build / "CMakeFiles" / "noise.o").write_bytes(b"object file, not an artifact")
    return build


class InventoryTests(unittest.TestCase):
    def test_the_reproducible_surface_excludes_build_scratch(self):
        with tempfile.TemporaryDirectory() as temporary:
            build = make_build_root(Path(temporary))
            artifacts = inventory_profile(build, "standard")
            paths = {item.path for item in artifacts}
            self.assertIn("bin/FoamCAD.exe", paths)
            self.assertIn("bin/FoamCADCmd.exe", paths)
            self.assertIn("bin/runtime.dll", paths)
            self.assertIn("Mod/FoamCAD/Init.py", paths)
            self.assertNotIn("CMakeCache.txt", paths)
            self.assertFalse(any(item.endswith(".o") for item in paths))

    def test_select_artifacts_deduplicates_across_patterns(self):
        with tempfile.TemporaryDirectory() as temporary:
            build = make_build_root(Path(temporary))
            selected = select_artifacts(build, ("bin/*.exe", "bin/*.exe", "bin/*"))
            self.assertEqual(len(selected), len(set(selected)))

    def test_a_missing_build_root_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(AttestationError):
                inventory_profile(Path(temporary) / "absent", "standard")

    def test_an_unknown_profile_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            build = make_build_root(Path(temporary))
            with self.assertRaises(AttestationError):
                inventory_profile(build, "experimental")

    def test_root_id_is_stable_and_does_not_leak_the_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            build = make_build_root(Path(temporary))
            first = default_root_id(build)
            self.assertEqual(first, default_root_id(build))
            self.assertNotIn(temporary.replace("\\", "/").split("/")[-1], first)


class InvariantTests(unittest.TestCase):
    def test_worker_must_not_ship_the_gui_binary(self):
        findings = profile_invariants(
            "worker", (artifact("bin/FoamCADCmd.exe"), artifact("bin/FoamCAD.exe")),
        )
        self.assertTrue(any("must not ship" in item for item in findings))

    def test_worker_without_the_gui_binary_is_clean(self):
        self.assertEqual(profile_invariants("worker", (artifact("bin/FoamCADCmd.exe"),)), ())

    def test_a_missing_required_artifact_is_reported(self):
        findings = profile_invariants("standard", (artifact("bin/FoamCADCmd.exe"),))
        self.assertTrue(any("missing required artifact bin/FoamCAD.exe" in item for item in findings))

    def test_an_empty_build_root_is_reported(self):
        findings = profile_invariants("standard", ())
        self.assertTrue(any("no attestable artifacts" in item for item in findings))


class ComparisonTests(unittest.TestCase):
    def test_one_attestation_is_open_never_a_pass(self):
        document = compare_profile([attestation()])
        self.assertEqual(document["status"], "OPEN")
        self.assertEqual(document["decision"], Decision.INCOMPLETE.value)
        self.assertTrue(any("only one attestation" in item for item in document["findings"]))

    def test_no_attestations_is_an_error(self):
        with self.assertRaises(AttestationError):
            compare_profile([])

    def test_mixed_profiles_are_refused(self):
        with self.assertRaises(AttestationError):
            compare_profile([attestation(), attestation(profile="worker", artifacts=(
                artifact("bin/FoamCADCmd.exe"),))])

    def test_two_independent_identical_clean_builds_reproduce(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(host_id="host-b", root_id="root-b"),
        ])
        self.assertEqual(document["decision"], Decision.PASS.value)
        self.assertEqual(document["status"], "REPRODUCED")
        self.assertTrue(document["independent"])
        self.assertEqual(document["blocking_findings"], [])

    def test_different_revisions_fail_closed(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(host_id="host-b", root_id="root-b", source_revision=REV_B),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)
        self.assertEqual(document["status"], "FAILED")
        self.assertTrue(any("different source revisions" in item for item in document["findings"]))

    def test_a_dirty_tree_fails_closed(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a", source_dirty=True),
            attestation(host_id="host-b", root_id="root-b"),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)
        self.assertTrue(any("dirty worktree" in item for item in document["findings"]))

    def test_diverging_artifacts_fail_closed(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(
                host_id="host-b", root_id="root-b",
                artifacts=(artifact("bin/FoamCAD.exe", ONE), artifact("bin/FoamCADCmd.exe", ONE)),
            ),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)
        self.assertEqual(document["differing_paths"], ["bin/FoamCAD.exe"])

    def test_an_artifact_present_in_only_one_build_fails_closed(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(
                host_id="host-b", root_id="root-b",
                artifacts=(
                    artifact("bin/FoamCAD.exe"), artifact("bin/FoamCADCmd.exe", ONE),
                    artifact("bin/extra.dll", ONE),
                ),
            ),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)
        self.assertEqual(document["missing_paths"], ["bin/extra.dll"])

    def test_different_matrices_fail_closed(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(host_id="host-b", root_id="root-b", matrix_sha256=ONE),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)

    def test_different_configuration_fails_closed(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(host_id="host-b", root_id="root-b", configure_sha256=ONE),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)
        self.assertTrue(any("configured differently" in item for item in document["findings"]))

    def test_the_same_root_measured_twice_is_open_not_reproduced(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a"),
            attestation(host_id="host-a", root_id="root-a"),
        ])
        self.assertEqual(document["status"], "OPEN")
        self.assertNotEqual(document["decision"], Decision.PASS.value)
        self.assertFalse(document["independent"])

    def test_a_worker_pair_shipping_the_gui_binary_fails(self):
        worker = dict(
            profile="worker",
            artifacts=(artifact("bin/FoamCADCmd.exe"), artifact("bin/FoamCAD.exe", ONE)),
        )
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a", **worker),
            attestation(host_id="host-b", root_id="root-b", **worker),
        ])
        self.assertEqual(document["decision"], Decision.FAIL.value)
        self.assertTrue(any("must not ship" in item for item in document["findings"]))

    def test_failing_build_checks_are_not_a_pass(self):
        document = compare_profile([
            attestation(host_id="host-a", root_id="root-a", checks_passed=27, checks_total=29),
            attestation(host_id="host-b", root_id="root-b", checks_passed=27, checks_total=29),
        ])
        self.assertNotEqual(document["decision"], Decision.PASS.value)


class CampaignTests(unittest.TestCase):
    def _comparison(self, profile: str, decision: Decision) -> dict:
        return {"format": profile_attestation.COMPARISON_FORMAT, "profile": profile,
                "decision": decision.value}

    def test_all_three_profiles_reproduced(self):
        document = campaign([
            self._comparison(profile, Decision.PASS)
            for profile in ("standard", "full", "worker")
        ])
        self.assertEqual(document["status"], "REPRODUCED")

    def test_a_missing_profile_keeps_the_campaign_open(self):
        document = campaign([
            self._comparison("standard", Decision.PASS),
            self._comparison("full", Decision.PASS),
        ])
        self.assertEqual(document["status"], "OPEN")
        self.assertEqual(document["missing_profiles"], ["worker"])

    def test_any_failure_fails_the_campaign(self):
        document = campaign([
            self._comparison("standard", Decision.PASS),
            self._comparison("full", Decision.FAIL),
            self._comparison("worker", Decision.PASS),
        ])
        self.assertEqual(document["status"], "FAILED")

    def test_an_empty_campaign_is_open_not_a_pass(self):
        document = campaign([])
        self.assertEqual(document["status"], "OPEN")
        self.assertEqual(sorted(document["missing_profiles"]), ["full", "standard", "worker"])


@unittest.skipUnless(git_available(), "git is required for attestation tests")
class AttestFromTreeTests(unittest.TestCase):
    def test_attesting_a_clean_tree_yields_no_findings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            build = make_build_root(root)
            # The build root is untracked output; ignore it so the source stays clean.
            (root / ".gitignore").write_text("build/\n", encoding="utf-8")
            import subprocess

            subprocess.run(["git", "-C", str(root), "add", "-A"], capture_output=True)
            subprocess.run(
                ["git", "-C", str(root), "commit", "-q", "-m", "ignore build"],
                capture_output=True,
            )
            record, findings, provenance = attest(
                root, build, profile="standard", host_id="host-a", root_id="root-a",
                checks_passed=3, checks_total=3,
            )
            self.assertEqual(findings, ())
            self.assertEqual(record.source_revision, provenance.source_revision)
            self.assertFalse(record.source_dirty)
            self.assertTrue(record.promotable)
            self.assertGreaterEqual(len(record.artifacts), 4)

    def test_attesting_a_dirty_tree_records_the_finding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            build = make_build_root(root)
            record, findings, _ = attest(root, build, profile="standard")
            self.assertTrue(record.source_dirty)
            self.assertTrue(any("dirty" in item for item in findings))
            self.assertFalse(record.promotable)

    def test_attesting_a_worker_root_without_the_gui_binary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            build = make_build_root(root, profile="worker")
            record, findings, _ = attest(root, build, profile="worker")
            paths = {item.path for item in record.artifacts}
            self.assertNotIn("bin/FoamCAD.exe", paths)
            self.assertFalse(any("must not ship" in item for item in findings))

    def test_a_missing_build_root_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            with self.assertRaises(AttestationError):
                attest(root, root / "build" / "absent", profile="standard")

    def test_documents_round_trip_and_reject_foreign_formats(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            build = make_build_root(root)
            record, findings, provenance = attest(root, build, profile="standard")
            document = profile_attestation.attestation_document(
                record, findings, provenance, build_root=build
            )
            self.assertEqual(document["status"], "OPEN")
            path = Path(temporary) / "attest.json"
            path.write_text(json.dumps(document, indent=2, sort_keys=True), encoding="utf-8")
            restored, _ = load_attestation(path)
            self.assertEqual(restored.content_identity, record.content_identity)

            foreign = Path(temporary) / "foreign.json"
            foreign.write_text(json.dumps({"format": "something.else"}), encoding="utf-8")
            with self.assertRaises(AttestationError):
                load_attestation(foreign)

    def test_a_malformed_attestation_object_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.json"
            path.write_text(
                json.dumps({
                    "format": profile_attestation.FORMAT, "version": 1,
                    "attestation": {"profile": "standard"},
                }),
                encoding="utf-8",
            )
            with self.assertRaises(AttestationError):
                load_attestation(path)


class GuiEvidenceHarnessFixes(unittest.TestCase):
    """BUG-762 (workbench), BUG-561 (stale build refused), BUG-715 (GUI.lock taken by the runner)."""

    def test_driver_activates_the_product_workbench_and_records_it(self):
        self.assertIn("_activate_workbench", gui_evidence._DRIVER)
        self.assertIn('"FoamCADModel"', gui_evidence._DRIVER)
        self.assertIn('"workbench": _workbench', gui_evidence._DRIVER)

    def test_main_refuses_a_stale_build_and_can_be_told_not_to(self):
        import build_integrity
        from unittest import mock
        environment = {k: v for k, v in os.environ.items() if k != "FOAMCAD_BUILD_DIR"}  # W0-B: a runtime compares itself
        # BUG-3054: never a real GUI session from a unit test, whatever the environment says
        no_session = mock.patch.object(gui_evidence, "run_gui_session", side_effect=AssertionError("session started"))
        with mock.patch.object(build_integrity, "require_fresh", return_value="STALE: rebuild"), no_session,                 mock.patch.dict(os.environ, environment, clear=True), tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "x_check.py"
            script.write_text("pass", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = gui_evidence.main(["--script", str(script), "--root", str(gui_evidence.repo_root(Path(gui_evidence.__file__).resolve()))])
            self.assertEqual(code, 2)
            self.assertIn("stale build", err.getvalue())

    def test_main_takes_the_gui_lock_around_the_session(self):
        from unittest import mock
        seen = []
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "GUI.lock"
            script = Path(temporary) / "x_check.py"
            script.write_text("pass", encoding="utf-8")

            def fake_session(root, scripts, **kw):
                seen.append(lock.is_dir())
                return gui_evidence.GuiSessionResult(ok=True, returncode=0, timed_out=False,
                                                     scripts=(), session={"records": []})

            env = {"FOAMCAD_GUI_LOCK": str(lock)}
            with mock.patch.dict(os.environ, env),                     mock.patch.object(gui_evidence, "run_gui_session", fake_session),                     mock.patch.object(gui_evidence, "evidence_document", lambda r, x: {}),                     mock.patch.object(gui_evidence, "atomic_json", lambda *a, **k: None),                     contextlib.redirect_stdout(io.StringIO()):
                os.environ.pop("FOAMCAD_LOCK_DISABLE", None)
                code = gui_evidence.main(["--script", str(script), "--skip-build-check"])
            self.assertEqual(code, 0)
            self.assertEqual(seen, [True])
            self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main()
