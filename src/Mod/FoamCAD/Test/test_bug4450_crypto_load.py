# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4450: 0xc0000139 at `import _hashlib` in every GUI start. The GUI check names the libcrypto the process
holds; these tests cover its classification and reproduce the mechanism (a foreign libcrypto-3-x64.dll loaded
before _hashlib gives exactly that fault and an ImportError). Plain CPython."""
import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "bug4450_crypto_load_gui_check.py"
GIT_CRYPTO = r"C:\Program Files\Git\mingw64\bin\libcrypto-3-x64.dll"


def _load():
    spec = importlib.util.spec_from_file_location("bug4450_check_under_test", CHECK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not the run name: main() does not run
    return module


class ClassificationTests(unittest.TestCase):
    def test_only_openssl_modules_outside_the_runtime_bin_are_foreign(self):
        check = _load()
        runtime = r"N:\FoamCAD\foamcad-src\.pixi\envs\default\Library\bin"
        paths = [runtime + r"\libcrypto-3-x64.dll", runtime + r"\Qt6Network.dll",
                 r"C:\Program Files\Git\mingw64\bin\libcrypto-3-x64.dll", r"C:\WINDOWS\SYSTEM32\bcrypt.dll",
                 r"C:\other\LIBSSL-3-x64.dll"]
        self.assertEqual(check.crypto_modules(paths), [paths[0], paths[2], paths[4]])
        self.assertEqual(check.foreign(paths, runtime), [paths[2], paths[4]])
        self.assertEqual(check.foreign(paths[:2], runtime.lower() + "\\"), [])

    def test_an_identical_copy_beside_the_exe_is_the_runtime_s_own(self):
        check = _load()
        runtime, exe_dir = r"C:\env\Libraryin", r"C:ppin"
        staged, system = exe_dir + r"\libcrypto-3-x64.dll", r"C:\WINDOWS\SYSTEM32\libcrypto-3-x64.dll"
        compared = []

        def same(left, right):
            compared.append((left, right))
            return left == staged

        self.assertEqual(check.foreign([staged, system], runtime, exe_dir, same=same), [system])
        self.assertEqual(compared, [(staged, runtime + r"\libcrypto-3-x64.dll")])  # System32 is never excused
        self.assertEqual(check.foreign([staged], runtime, exe_dir, same=lambda a, b: False), [staged])
        self.assertEqual(check.foreign([staged], runtime, None, same=lambda a, b: True), [staged])

    def test_the_installed_program_keeps_its_runtime_beside_the_exe(self):
        check = _load()
        prefix, exe_dir = r"C:\FoamCAD", r"C:\FoamCAD\bin"
        self.assertEqual(check.runtime_bin_of(prefix, exe_dir, is_dir=lambda _p: False), exe_dir)
        self.assertEqual(check.foreign([exe_dir + r"\libcrypto-3-x64.dll"], exe_dir, exe_dir), [])
        system = r"C:\WINDOWS\SYSTEM32\libcrypto-3-x64.dll"
        self.assertEqual(check.foreign([system], exe_dir, exe_dir), [system])
        library = os.path.join(prefix, "Library", "bin")   # a build tree: the pixi environment has one
        self.assertEqual(check.runtime_bin_of(prefix, exe_dir, is_dir=lambda _p: True), library)

    @unittest.skipUnless(sys.platform == "win32", "Windows module list")
    def test_the_module_list_reads_this_process(self):
        names = [os.path.basename(p).lower() for p in _load().loaded_modules()]
        self.assertIn("kernel32.dll", names)

    def test_the_check_fails_on_either_symptom(self):
        source = CHECK.read_text(encoding="utf-8")
        self.assertIn('check("_hashlib (OpenSSL) imports in the GUI"', source)
        self.assertIn("every libcrypto/libssl is the runtime's own", source)
        self.assertIn("sys.exit(1 if FAILED else 0)", source)
        self.assertIn("Test/bug4450_crypto_load_gui_check.py",
                      (CHECK.parents[1] / "CMakeLists.txt").read_text(encoding="utf-8"))


class StagingTests(unittest.TestCase):
    """The fix: the runtime's OpenSSL DLLs sit in the exe folder, which the start-up DLL search (Qt6Network's
    libcrypto import) and Python's extension loader both search before System32, the working folder and PATH."""

    def test_the_build_stages_both_openssl_dlls_beside_the_executables(self):
        cmake = (CHECK.parents[3] / "Main" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("add_custom_target(FoamCADRuntimeOpenSSL ALL", cmake)
        self.assertIn('copy_if_different ${_foamcad_openssl_files} "${CMAKE_BINARY_DIR}/bin"', cmake)
        self.assertIn('"${_dir}/libcrypto-3-x64.dll" "${_dir}/libssl-3-x64.dll"', cmake)
        self.assertIn("add_dependencies(FoamCADMain FoamCADRuntimeOpenSSL)", cmake)
        self.assertIn("add_dependencies(FoamCADMainCmd FoamCADRuntimeOpenSSL)", cmake)

    @unittest.skipUnless(sys.platform == "win32", "Windows build tree")
    def test_a_built_tree_holds_copies_identical_to_the_runtime(self):
        import filecmp
        bin_dir = CHECK.parents[4] / "build" / "release" / "bin"
        runtime = Path(sys.base_prefix) / "Library" / "bin"
        if not (bin_dir / "FoamCAD.exe").is_file() or not (runtime / "libcrypto-3-x64.dll").is_file():
            self.skipTest("no build tree or no conda runtime here")
        for name in ("libcrypto-3-x64.dll", "libssl-3-x64.dll"):
            self.assertTrue((bin_dir / name).is_file(), name)
            self.assertTrue(filecmp.cmp(bin_dir / name, runtime / name, shallow=False), name)


@unittest.skipUnless(sys.platform == "win32" and os.path.isfile(GIT_CRYPTO), "needs Git for Windows' libcrypto")
class MechanismTests(unittest.TestCase):
    def test_a_foreign_libcrypto_loaded_first_breaks_hashlib_with_the_logged_code(self):
        code = ("import ctypes, faulthandler, sys; faulthandler.enable(); ctypes.WinDLL(sys.argv[1])\n"
                "try:\n    import _hashlib; print('IMPORTED')\nexcept ImportError as e: print('IMPORTERROR', e)\n")
        run = subprocess.run([sys.executable, "-I", "-c", code, GIT_CRYPTO], capture_output=True, text=True,
                             timeout=60)
        self.assertIn("0xc0000139", run.stderr)
        self.assertIn("IMPORTERROR", run.stdout)


if __name__ == "__main__":
    unittest.main()
