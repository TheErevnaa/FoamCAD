# SPDX-License-Identifier: LGPL-2.1-or-later
"""Distribution staging, ZIP, NSIS, native closure, and notice tests."""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import time
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from foamcad.release.native import NativeBinary, NativeDependencyError, compare_architectures, evaluate_closure, inventory_native, parse_dumpbin_dependencies
from foamcad.release.notices import NoticeComponent, NoticeError, audit as audit_notices, render_notices
from foamcad.release.nsis import InstallerMetadata, NsisError, render_installer, source_attestation
from foamcad.release.staging import StagePlan, StageRule, StagingError, build_stage, build_zip, reproducibility, verify_stage, verify_zip


ZERO = "0" * 64
ONE = "1" * 64


MODULE = Path(__file__).resolve().parents[1]
RUNNER_SPEC = importlib.util.spec_from_file_location(
    "foamcad_distribution_run_checks", MODULE / "Distribution" / "run_checks.py"
)
run_checks = importlib.util.module_from_spec(RUNNER_SPEC)
assert RUNNER_SPEC.loader is not None
with mock.patch.dict(os.environ):  # BUG-2452: run_checks sets FOAMCAD_VERIFY_INCREMENTAL as it imports
    RUNNER_SPEC.loader.exec_module(run_checks)


def make_source(root: Path):
    for relative, content in (
        ("source/bin/FoamCAD.exe", b"exe"),
        ("source/bin/runtime.dll", b"dll"),
        ("source/Mod/FoamCAD/Init.py", b"# module"),
        ("source/data/LICENSE.txt", b"license"),
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return root / "source"


def plan(**changes):
    values = dict(
        candidate_id="rc-1",
        source_revision="abcdef0",
        profile="standard",
        rules=(
            StageRule("bin/FoamCAD.exe", "bin/FoamCAD.exe", True),
            StageRule("bin/runtime.dll", "bin/runtime.dll"),
            StageRule("Mod/FoamCAD/Init.py", "Mod/FoamCAD/Init.py"),
            StageRule("data/LICENSE.txt", "data/LICENSE.txt"),
        ),
    )
    values.update(changes)
    return StagePlan(**values)


class StagingTests(unittest.TestCase):
    def test_build_stage_copies_and_hashes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            result = build_stage(plan(), source, stage)
            self.assertEqual(result["profile"], "standard")
            self.assertEqual(len(result["entries"]), 4)
            self.assertEqual(verify_stage(stage), ())

    def test_stage_requires_empty_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            stage.mkdir()
            (stage / "old.txt").write_text("old", "utf-8")
            with self.assertRaises(StagingError):
                build_stage(plan(), source, stage)

    def test_missing_required_source_removes_failed_stage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            broken = plan(rules=plan().rules + (StageRule("missing", "bin/missing"),))
            with self.assertRaises(StagingError):
                build_stage(broken, source, stage)
            self.assertFalse(stage.exists())

    def test_optional_missing_source_is_skipped(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            optional = plan(rules=plan().rules + (StageRule("missing", "data/optional", optional=True),))
            result = build_stage(optional, source, stage)
            self.assertEqual(len(result["entries"]), 4)

    def test_duplicate_casefolded_destination_rejected(self):
        with self.assertRaises(StagingError):
            plan(rules=(StageRule("a", "bin/File"), StageRule("b", "BIN/file")))

    def test_stage_must_not_be_inside_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            with self.assertRaises(StagingError):
                build_stage(plan(), source, source / "stage")

    def test_changed_file_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            build_stage(plan(), source, stage)
            (stage / "bin/FoamCAD.exe").write_bytes(b"changed")
            self.assertIn("changed: bin/FoamCAD.exe", verify_stage(stage))

    def test_untracked_file_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            build_stage(plan(), source, stage)
            (stage / "late.txt").write_text("late", "utf-8")
            self.assertIn("untracked: late.txt", verify_stage(stage))

    def test_reproducibility_ignores_creation_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            left = build_stage(plan(), source, root.parent / f"{root.name}-left")
            right = build_stage(plan(), source, root.parent / f"{root.name}-right")
            self.assertEqual(reproducibility(left, right), ())

    def test_reproducibility_reports_changed_artifact(self):
        left = {"candidate_id": "rc", "source_revision": "a", "profile": "standard", "content_root_sha256": ZERO, "entries": [{"path": "a", "sha256": ZERO}]}
        right = {"candidate_id": "rc", "source_revision": "a", "profile": "standard", "content_root_sha256": ONE, "entries": [{"path": "a", "sha256": ONE}]}
        result = reproducibility(left, right)
        self.assertIn("content_root_sha256 differs", result)
        self.assertIn("artifact differs: a", result)


class ZipTests(unittest.TestCase):
    def test_deterministic_zip_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            build_stage(plan(), source, stage)
            left = root / "left.zip"
            right = root / "right.zip"
            first = build_zip(stage, left)
            second = build_zip(stage, right)
            self.assertEqual(first["sha256"], second["sha256"])
            self.assertEqual(verify_zip(left), ())

    def test_zip_output_must_not_exist(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            build_stage(plan(), source, stage)
            output = root / "bundle.zip"
            output.write_bytes(b"existing")
            with self.assertRaises(StagingError):
                build_zip(stage, output)

    def test_invalid_stage_not_packaged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = make_source(root)
            stage = root.parent / f"{root.name}-stage"
            build_stage(plan(), source, stage)
            (stage / "untracked").write_text("x", "utf-8")
            with self.assertRaises(StagingError):
                build_zip(stage, root / "bad.zip")

    def test_zip_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("../escape.txt", b"bad")
            self.assertTrue(any("unsafe ZIP member" in item for item in verify_zip(path)))

    def test_zip_case_collision_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("A.txt", b"a")
                archive.writestr("a.txt", b"b")
            self.assertTrue(any("case-folded" in item for item in verify_zip(path)))


class NsisTests(unittest.TestCase):
    def metadata(self, **changes):
        values = dict(product_name="FoamCAD", version="1.2.3", publisher="FoamCAD Contributors", executable="bin/FoamCAD.exe", license_file="data/LICENSE.txt")
        values.update(changes)
        return InstallerMetadata(**values)

    def manifest(self):
        return {"manifest_sha256": ZERO, "entries": [
            {"path": "bin/FoamCAD.exe"}, {"path": "bin/runtime.dll"},
            {"path": "data/LICENSE.txt"}, {"path": "Mod/FoamCAD/Init.py"},
        ]}

    def test_render_contains_safety_markers(self):
        source = render_installer(self.metadata(), self.manifest())
        self.assertIn("RequestExecutionLevel admin", source)
        self.assertIn("SetRegView 64", source)
        self.assertIn('Section "Uninstall"', source)
        self.assertNotIn("RMDir /r", source)
        self.assertIn("User documents", source)

    def test_uninstall_deletes_only_manifest_files(self):
        source = render_installer(self.metadata(), self.manifest())
        self.assertIn('Delete "$INSTDIR\\bin\\FoamCAD.exe"', source)
        self.assertNotIn("$APPDATA", source)
        self.assertNotIn("$PROFILE", source)

    def test_missing_executable_rejected(self):
        with self.assertRaises(NsisError):
            render_installer(self.metadata(executable="bin/missing.exe"), self.manifest())

    def test_unsafe_product_name_rejected(self):
        with self.assertRaises(NsisError):
            self.metadata(product_name='FoamCAD" $INSTDIR')

    def test_invalid_version_rejected(self):
        with self.assertRaises(NsisError):
            self.metadata(version="latest")

    def test_source_attestation_is_stable(self):
        source = render_installer(self.metadata(), self.manifest())
        first = source_attestation(self.metadata(), self.manifest(), source)
        second = source_attestation(self.metadata(), self.manifest(), source)
        self.assertEqual(first["attestation_sha256"], second["attestation_sha256"])


class NativeTests(unittest.TestCase):
    def binary(self, **changes):
        values = dict(path="bin/FoamCAD.exe", sha256=ZERO, machine="x64", imports=("kernel32.dll", "runtime.dll"))
        values.update(changes)
        return NativeBinary(**values)

    def test_parse_dumpbin_dependencies(self):
        text = "Image has the following dependencies:\n\n KERNEL32.dll\n runtime.dll\n\n Summary"
        self.assertEqual(parse_dumpbin_dependencies(text), ("kernel32.dll", "runtime.dll"))

    def test_system_and_staged_dependencies_pass(self):
        exe = self.binary()
        dll = NativeBinary("bin/runtime.dll", ONE, "x64", ("kernel32.dll",))
        result = evaluate_closure((exe, dll))
        self.assertEqual(result["decision"], "pass")

    def test_missing_dependency_blocks(self):
        result = evaluate_closure((self.binary(imports=("missing.dll",)),))
        self.assertEqual(result["decision"], "fail")
        self.assertEqual(result["findings"][0]["code"], "NATIVE-MISSING-DEPENDENCY")

    def test_api_set_is_system_dependency(self):
        result = evaluate_closure((self.binary(imports=("api-ms-win-core-file-l1-1-0.dll",)),))
        self.assertEqual(result["decision"], "pass")

    def test_duplicate_name_with_different_bytes_blocks(self):
        left = self.binary(path="bin/runtime.dll", sha256=ZERO, imports=())
        right = self.binary(path="plugins/runtime.dll", sha256=ONE, imports=())
        self.assertEqual(evaluate_closure((left, right))["decision"], "fail")

    def test_architecture_mismatch_reported(self):
        self.assertTrue(compare_architectures((self.binary(machine="arm64"),), "x64"))

    def test_invalid_dll_name_rejected(self):
        with self.assertRaises(NativeDependencyError):
            self.binary(imports=("../bad.dll",))

    def test_inventory_requires_every_native_capture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "app.exe").write_bytes(b"app")
            with self.assertRaises(NativeDependencyError):
                inventory_native(root, {})

    def test_inventory_rejects_extra_capture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(NativeDependencyError):
                inventory_native(root, {"ghost.dll": {"machine": "x64", "imports": []}})


class NoticeTests(unittest.TestCase):
    def component(self, **changes):
        values = dict(component_id="foamcad", name="FoamCAD", version="1.0.0", license_expression="LGPL-2.1-or-later", copyright_text="Copyright FoamCAD contributors", license_path="licenses/FoamCAD.txt", source_path="source/FoamCAD.zip")
        values.update(changes)
        return NoticeComponent(**values)

    def test_complete_copyleft_component_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in ("licenses/FoamCAD.txt", "source/FoamCAD.zip"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("material", "utf-8")
            self.assertEqual(audit_notices(root, (self.component(),))["decision"], "pass")

    def test_missing_copyleft_source_blocks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "licenses/FoamCAD.txt"
            path.parent.mkdir()
            path.write_text("license", "utf-8")
            result = audit_notices(root, (self.component(source_path=""),))
            self.assertTrue(any(item["code"] == "NOTICE-MISSING-SOURCE" for item in result["findings"]))

    def test_missing_license_blocks(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = audit_notices(Path(temporary), (self.component(),))
            self.assertEqual(result["decision"], "fail")

    def test_invalid_spdx_rejected(self):
        with self.assertRaises(NoticeError):
            self.component(license_expression="custom license text")

    def test_render_is_sorted_and_complete(self):
        first = self.component(component_id="z", name="Zulu")
        second = self.component(component_id="a", name="Alpha", license_expression="MIT", source_path="")
        result = render_notices((first, second))
        self.assertLess(result.index("Alpha"), result.index("Zulu"))
        self.assertIn("Corresponding source", result)

    def test_duplicate_component_rejected(self):
        with self.assertRaises(ValueError):
            render_notices((self.component(), self.component()))


class CMakeInventoryTests(unittest.TestCase):
    """A clean copied build must contain every product-owned runtime asset."""

    MODULE = Path(__file__).resolve().parents[1]
    CMAKE = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")

    @classmethod
    def listed(cls, variable: str) -> set[str]:
        start = cls.CMAKE.index(f"set({variable}")
        block = cls.CMAKE[start:cls.CMAKE.index(")", start)]
        return {
            line.strip()
            for line in block.splitlines()
            if "/" in line and not line.lstrip().startswith("#")
        }

    def relative(self, paths) -> set[str]:
        return {path.relative_to(self.MODULE).as_posix() for path in paths}

    def test_core_python_inventory_is_complete(self):
        # the package's .py files and the data files beside them (the FoamMesh hand-off schema)
        expected = self.relative(p for pattern in ("*.py", "*.json") for p in (self.MODULE / "foamcad").rglob(pattern))
        self.assertEqual(expected, self.listed("FoamCAD_Core_SRCS"))

    def test_root_disclosures_are_packaged(self):
        for name in ("CMakeLists.txt", "Init.py", "KNOWN_ISSUES.md", "README.md"):
            self.assertIn(name, self.CMAKE)

    def test_gui_python_inventory_is_complete(self):
        expected = {"InitGui.py"} | self.relative((self.MODULE / "Gui").rglob("*.py"))
        listed = self.listed("FoamCAD_Gui_SRCS") | {"InitGui.py"}
        self.assertEqual(expected, listed)

    def test_host_inventory_is_complete(self):
        # Not only "*.py". Host/ also owns MCP-WORKFLOW.md, which the module
        # packages and which a .py-only expectation reported as a spurious extra
        # entry in the CMake list. Covering both suffixes keeps the real
        # guarantee -- every product-owned Host asset is packaged -- and makes
        # the test stricter, because an *unpackaged* Host document now fails it
        # too, where before only a packaged one did.
        expected = self.relative(
            path for path in (self.MODULE / "Host").glob("*")
            if path.suffix in (".py", ".md")
        )
        self.assertEqual(expected, self.listed("FoamCAD_Host_SRCS"))

    def test_test_python_inventory_is_complete(self):
        expected = self.relative((self.MODULE / "Test").glob("*.py"))
        self.assertEqual(expected, self.listed("FoamCAD_Test_SRCS"))

    def test_distribution_inventory_is_complete(self):
        expected = self.relative((self.MODULE / "Distribution").glob("*.py"))
        expected |= {
            "Distribution/NOTICE.txt",
            "Distribution/FoamCAD-installer.nsi",
            "Distribution/build_windows.bat",
        }
        # BUG-4060: the versioned preferences every GUI evidence session starts from
        expected |= self.relative((self.MODULE / "Distribution" / "gui_profile").glob("*.cfg"))
        self.assertEqual(expected, self.listed("FoamCAD_Distribution_SRCS"))

    def test_resource_inventory_is_complete(self):
        expected = self.relative((self.MODULE / "Resources").glob("*.json"))
        expected.add("Resources/capability-assurance-matrix.csv")
        self.assertEqual(expected, self.listed("FoamCAD_Resources"))
        schemas = self.relative((self.MODULE / "Resources" / "schemas").glob("*.json"))
        self.assertEqual(schemas, self.listed("FoamCAD_Schema_SRCS"))

    def test_documentation_inventory_is_complete(self):
        expected = self.relative((self.MODULE / "Documentation").glob("*.md"))
        # the PLAN-026 wave 6 / PLAN-025 reference-model corpus: recipe.json + spec.json per model
        expected |= self.relative((self.MODULE / "Documentation" / "tutorials").glob("*/*.json"))
        self.assertEqual(expected, self.listed("FoamCAD_Documentation_SRCS"))

    def test_release_environment_declares_schema_validator(self):
        repository = next(
            candidate
            for candidate in (self.MODULE, *self.MODULE.parents)
            if (candidate / "pixi.toml").is_file() and (candidate / "corpus").is_dir()
        )
        manifest = tomllib.loads((repository / "pixi.toml").read_text("utf-8"))
        self.assertIn("jsonschema", manifest["dependencies"])
        self.assertIn("jsonschema", (repository / "pixi.lock").read_text("utf-8"))

    def test_release_runner_keeps_copied_module_separate_from_source_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary)
            (repository / "corpus").mkdir()
            (repository / "src").mkdir()
            module = repository / "build" / "release" / "Mod" / "FoamCAD"
            for child in ("Distribution", "Test", "foamcad"):
                (module / child).mkdir(parents=True, exist_ok=True)
            runner = module / "Distribution" / "run_checks.py"
            runner.write_text("# copied runner\n", "utf-8")
            self.assertEqual(run_checks.repo_root(runner), repository)
            self.assertEqual(run_checks.module_root(runner), module)

    def test_release_runner_executes_a_raising_check_exactly_once(self):
        repository = next(
            candidate
            for candidate in (self.MODULE, *self.MODULE.parents)
            if (candidate / "pixi.toml").is_file() and (candidate / "corpus").is_dir()
        )
        foamcadcmd = run_checks.find_foamcadcmd(repository)
        if foamcadcmd is None:
            self.skipTest("a built FoamCADCmd is required for the loader regression")
        environment = run_checks.build_env(run_checks.find_pixi_env(repository), foamcadcmd)
        environment["PYTHONNOUSERSITE"] = "1"
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "raises_before_verdict.py"
            script.write_text(
                "from pathlib import Path\n"
                "counter = Path(__file__).with_suffix('.count')\n"
                "try:\n"
                "    run = int(counter.read_text(encoding='utf-8')) + 1\n"
                "except (OSError, ValueError):\n"
                "    run = 1\n"
                "counter.write_text(str(run), encoding='utf-8')\n"
                "print('  [PASS] first execution reached the target', flush=True)\n"
                "raise RuntimeError('fail before the target verdict')\n",
                encoding="utf-8",
            )
            # BUG-1319 / BUG-1402: FoamCADCmd imports from build/release, and a concurrent build rewrites
            # that tree. A start-up ImportError then means the target script never ran, which says nothing
            # about "exactly once"; retry that case (bounded) and fail with the output if it persists.
            counter = script.with_suffix(".count")
            for _attempt in range(3):
                result = run_checks.run_check(foamcadcmd, environment, script, 30)
                if counter.is_file() or not any(
                        marker in result.get("output_tail", "")
                        for marker in ("ModuleNotFoundError", "ImportError")):
                    break
                time.sleep(2)
            self.assertTrue(counter.is_file(),
                            "the target never executed (no .count file): %s" % result.get("output_tail", ""))
            self.assertEqual(counter.read_text("utf-8"), "1")
            self.assertFalse(result["ok"])
            self.assertTrue(result["aborted"])
            self.assertEqual(result["passes"], 1)
            self.assertEqual(result["fails"], 0)


def _alive(pid: int) -> bool:
    """Process liveness without signalling it (os.kill on Windows terminates)."""
    import os
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    k32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259  # STILL_ACTIVE


class RunnerWatchdogTests(unittest.TestCase):
    """BUG-258/319: whole-tree timeouts and exit-hang watchdogs in run_checks."""

    def spawn(self, body: str, temporary: str) -> list:
        import sys
        script = Path(temporary) / "child.py"
        script.write_text(body, encoding="utf-8")
        return [sys.executable, str(script)]

    GRANDCHILD = (
        "import subprocess, sys, time\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print('GRANDCHILD', g.pid, flush=True)\n"
    )

    def grandchild(self, text: str) -> int:
        return int(text.split("GRANDCHILD", 1)[1].split()[0])

    def test_timeout_kills_the_whole_tree(self):
        import subprocess
        import time
        with tempfile.TemporaryDirectory() as temporary:
            argv = self.spawn(self.GRANDCHILD + "time.sleep(60)\n", temporary)
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                run_checks.run_tree(argv, None, timeout=3, step=0.5)
            self.assertLess(time.monotonic() - started, 30)
            pid = self.grandchild(caught.exception.output)
            time.sleep(0.5)
            self.assertFalse(_alive(pid), "the grandchild outlived the timeout")

    def test_descendant_holding_the_pipes_is_ended(self):
        import time
        with tempfile.TemporaryDirectory() as temporary:
            argv = self.spawn(self.GRANDCHILD, temporary)  # child exits at once
            started = time.monotonic()
            proc, notes = run_checks.run_tree(argv, None, timeout=60, grace=1, step=0.5)
            self.assertLess(time.monotonic() - started, 30)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("descendants", notes[0])
            time.sleep(0.5)
            self.assertFalse(_alive(self.grandchild(proc.stdout)))

    def test_exit_hang_after_complete_results_is_cut_short(self):
        import time
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / "done.json"
            argv = self.spawn(
                f"import time, pathlib\npathlib.Path({str(marker)!r}).write_text('{{}}')\ntime.sleep(60)\n",
                temporary)
            started = time.monotonic()
            proc, notes = run_checks.run_tree(argv, None, timeout=60, done=marker.exists, grace=1, step=0.5)
            self.assertLess(time.monotonic() - started, 30)
            self.assertIsNone(proc.returncode)
            self.assertIn("exit hang", notes[0])

    def test_clean_exit_has_no_notes(self):
        with tempfile.TemporaryDirectory() as temporary:
            proc, notes = run_checks.run_tree(self.spawn("print('hi')\n", temporary), None, timeout=60)
            self.assertEqual((proc.returncode, proc.stdout.strip(), notes), (0, "hi", []))


class BaselineProvenanceTests(unittest.TestCase):
    """BUG-269: only a clean, full, build-verified run may be the committed evidence."""

    CLEAN = {"source_revision": "a" * 40, "dirty": False}

    def args(self, **flags):
        from types import SimpleNamespace
        return SimpleNamespace(**({"filter": None, "no_units": False, "no_native": False} | flags))

    def test_clean_full_verified_run_is_eligible(self):
        self.assertEqual(run_checks.baseline_refusals(self.CLEAN, self.CLEAN, self.args(), "identical to src"), [])

    def test_each_disqualifier_is_named(self):
        dirty = self.CLEAN | {"dirty": True}
        moved = self.CLEAN | {"source_revision": "b" * 40}
        cases = (
            ((dirty, dirty, self.args(), "identical to src"), "dirty"),
            ((self.CLEAN, moved, self.args(), "identical to src"), "changed during the run"),
            ((self.CLEAN, self.CLEAN, self.args(), "skipped (--skip-build-check)"), "build not verified"),
            ((self.CLEAN, self.CLEAN, self.args(filter="fc5"), "identical to src"), "--filter"),
            ((self.CLEAN, self.CLEAN, self.args(no_native=True), "identical to src"), "--no-native"),
            ((self.CLEAN, self.CLEAN, self.args(exclude=["q22_install_check.py"]), "identical to src"), "--exclude"),
            (({"source_revision": "", "dirty": False},) * 2 + (self.args(), "identical to src"), "unknown"),
        )
        for arguments, expected in cases:
            with self.subTest(expected=expected):
                self.assertTrue(any(expected in r for r in run_checks.baseline_refusals(*arguments)))


if __name__ == "__main__":
    unittest.main()
