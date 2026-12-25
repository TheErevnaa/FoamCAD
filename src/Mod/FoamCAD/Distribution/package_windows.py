# SPDX-License-Identifier: LGPL-2.1-or-later
"""Build a relocatable FoamCAD Windows bundle and optional NSIS installer.

This is the WP-A5 prototype.  It does not copy the pixi environment wholesale:
the build payload is staged first, PE imports are resolved transitively from
the runtime dependency roots, Qt's dynamically loaded plugins are added
explicitly, and only the Python runtime packages FoamCAD loads are
included.  A manifest records every copied file and its SHA-256.

The resulting directory is already a portable distribution.  ``--zip`` emits
the useful no-installer fallback; ``--nsis`` compiles the sibling NSIS script
when makensis is installed.  Packaging tooling being absent no longer blocks
producing or verifying the relocatable payload.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

PAYLOAD_DIRS = ("bin", "Mod", "lib", "data", "Ext")
MCP_LAUNCHER = "Launch-FoamCAD-MCP.ps1"
PYTHON_PACKAGES = (
    "PySide6",
    "shiboken6",
    "numpy",
    "pivy",
    "yaml",
    # BUG-4579: imported by shipped modules but missing from the 1.1.0 zip: BIM ("No module named 'packaging'"),
    # IFC import/export (ifcopenshell, which needs typing_extensions) and the surface deform tools (scipy).
    "packaging",
    "typing_extensions",
    "ifcopenshell",
    "scipy",
    # BUG-4593: ifcopenshell.util.element (IFC import's properties, material, storey) imports shapely.
    "shapely",
)
# Packages whose extension modules join the PE closure (numpy's core imports libcblas.dll from Library/bin, which
# nothing else pulls in). PySide6 is left out: its module per Qt library would pull in Qt DLLs FoamCAD never loads.
CLOSURE_PACKAGES = ("shiboken6", "numpy", "pivy", "yaml", "ifcopenshell", "scipy", "shapely")
# BUG-4578: the PySide6 modules FoamCAD imports join the closure, so the Qt DLL each one loads is staged. QtTest
# (Gui/input_tools.py: MCP input and window capture) failed with "DLL load failed" in the 1.1.0 zip: no Qt6Test.dll.
PYSIDE_CLOSURE_MODULES = ("QtCore", "QtGui", "QtWidgets", "QtTest", "QtPrintSupport", "QtSvg", "QtSvgWidgets",
                          "QtOpenGLWidgets", "QtUiTools", "QtNetwork")
# DLLs loaded with LoadLibrary, which no import table names: the BLAS/LAPACK shims numpy links (libcblas.dll...) load
# mkl_rt.3.dll, which loads its threading layer and the kernel for the CPU it runs on (q22: "_multiarray_umath: The
# specified module could not be found" with libcblas staged). BUG-4592: conda-forge's libiomp5md.dll is a shim whose
# every export is forwarded to libomp.dll; forwarders are in no import table, so the 1.1.0 bundle lacked libomp.dll
# and the first threaded MKL call (numpy.linalg.inv, assembly solve, camera render) died with 0xC06D007F.
RUNTIME_LOADED_DLLS = ("mkl_rt.3.dll", "mkl_core.3.dll", "mkl_intel_thread.3.dll", "mkl_sequential.3.dll",
                       "libiomp5md.dll", "libomp.dll", "mkl_def.3.dll", "mkl_mc3.3.dll", "mkl_avx*.3.dll",
                       "mkl_vml_*.3.dll")
# BUG-4598: tls holds Qt's TLS backends (qschannelbackend.dll); without it QSslSocket has no backend and the Help
# update check over https:// failed with "TLS initialization failed".
QT_PLUGIN_GROUPS = ("platforms", "imageformats", "iconengines", "styles", "tls")
SYSTEM_DLLS = {
    "advapi32.dll", "bcrypt.dll", "comdlg32.dll", "crypt32.dll",
    "dwmapi.dll", "gdi32.dll", "imm32.dll", "kernel32.dll",
    "msvcrt.dll", "netapi32.dll", "ntdll.dll", "ole32.dll",
    "oleaut32.dll", "rpcrt4.dll", "secur32.dll", "shell32.dll",
    "shlwapi.dll", "user32.dll", "userenv.dll", "version.dll",
    "winmm.dll", "winspool.drv", "ws2_32.dll",
    # Imported by the Qt 6 / pixi runtime; part of Windows, not redistributable (BUG-196).
    "authz.dll", "d3d11.dll", "d3d12.dll", "dbghelp.dll", "dnsapi.dll",
    "dwrite.dll", "dxgi.dll", "hid.dll", "iphlpapi.dll", "mpr.dll",
    "opengl32.dll", "psapi.dll", "uxtheme.dll", "winhttp.dll", "wsock32.dll",
    "cabinet.dll", "comctl32.dll", "msi.dll",
    # BUG-4579: libcurl (ifcopenshell) imports the Windows LDAP client.
    "wldap32.dll",
    # Python 3.14 _wmi.pyd imports the Windows shell property system.
    "propsys.dll",
    # The Explorer thumbnail provider (bin/FoamCADThumbnail.dll) draws through the Windows Imaging Component.
    "windowscodecs.dll",
    # BUG-4600: imported by the Qt plugins (qwindows.dll, qdirect2d.dll), which now join the closure.
    "d2d1.dll", "d3d9.dll", "setupapi.dll", "uiautomationcore.dll", "wtsapi32.dll",
    # BUG-4598: the Schannel TLS backend (bin/plugins/tls/qschannelbackend.dll) imports Windows CNG.
    "ncrypt.dll",
    # BUG-5088: saving replaces the file in one Windows transaction (src/App/BackupPolicy.cpp).
    "ktmw32.dll",
}
_DLL = re.compile(r"^\s*([A-Za-z0-9_.+-]+\.dll)\s*$", re.IGNORECASE)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_tree(source: Path, target: Path, *, ignore=None) -> None:
    if source.exists():
        shutil.copytree(source, target, dirs_exist_ok=True, ignore=ignore)


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def _repository_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "LICENSES" / "LGPL-2.1.txt").is_file() and (parent / "src").is_dir():
            return parent
    return None


#: BUG-4575: documents, backups and logs that runs leave in build/release/bin; never part of a bundle.
RUN_LEFTOVERS = (".foamcad", ".bak", ".fcstd", ".fcbak", ".log")


def _payload_ignore(directory, names):
    # locked_build.py --move-locked renames DLLs held by a running process to
    # <name>.stale-zombie[-N]; they are dead copies, never part of a bundle.
    ignored = {name for name in names if ".stale-zombie" in name}
    if Path(directory).name == "bin":
        ignored |= {name for name in names if name.lower().endswith(RUN_LEFTOVERS)}
    return ignored


def product_version(build_dir: Path) -> str:
    """BUG-4574: the product version is branding.xml's ExeVersion (the build's copy, else the source one)."""
    for branding in (build_dir / "bin" / "branding.xml", Path(__file__).with_name("branding.xml")):
        if branding.is_file():
            node = ElementTree.parse(branding).getroot().find("ExeVersion")
            if node is not None and (node.text or "").strip():
                return node.text.strip()
    raise RuntimeError("no ExeVersion in branding.xml: the bundle's version is unknown")


def _python_ignore(_directory, names):
    return {
        name for name in names
        if name in {"site-packages", "test", "tests", "__pycache__"}
    }


def pe_dependencies(binary: Path, inspector: str) -> set[str]:
    """Read direct PE imports using dumpbin or llvm-objdump."""
    tool = Path(inspector).name.lower()
    command = [inspector, "/dependents", str(binary)] if "dumpbin" in tool else [
        inspector, "-p", str(binary)
    ]
    completed = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if completed.returncode:
        raise RuntimeError(f"dependency inspection failed for {binary}: {completed.stderr}")
    found = set()
    for line in completed.stdout.splitlines():
        match = _DLL.match(line)
        if match:
            found.add(match.group(1))
            continue
        if "DLL Name:" in line:  # llvm-objdump format
            found.add(line.split("DLL Name:", 1)[1].strip())
    return found


def _index_dlls(roots: list[Path]) -> dict[str, Path]:
    index: dict[str, Path] = {}
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.dll"):
            index.setdefault(path.name.lower(), path)
    return index


def copy_dependency_closure(stage_bin: Path, search_roots: list[Path], inspector: str,
                            modules: list[Path] = ()) -> list[str]:
    """Copy the non-system transitive DLL closure beside the executables.

    ``modules`` are staged binaries outside ``stage_bin`` (the workbench
    ``Mod/*/*.pyd``); their imports are copied too, and imports of one
    another resolve to the staged file (BUG-197).
    """
    index = _index_dlls([stage_bin] + search_roots)
    staged = {module.name.lower(): module for module in modules}
    queue = list(stage_bin.glob("*.exe")) + list(stage_bin.glob("*.dll")) + list(stage_bin.glob("*.pyd"))
    queue += list(modules)
    inspected: set[str] = set()
    missing: set[str] = set()
    while queue:
        binary = queue.pop()
        key = str(binary.resolve()).lower()
        if key in inspected:
            continue
        inspected.add(key)
        for name in pe_dependencies(binary, inspector):
            lower = name.lower()
            if lower in SYSTEM_DLLS or lower.startswith("api-ms-win-") or lower.startswith("ext-ms-"):
                continue
            destination = stage_bin / name
            if destination.exists():
                queue.append(destination)
                continue
            if lower in staged:
                queue.append(staged[lower])
                continue
            source = index.get(lower)
            if source is None:
                missing.add(name)
                continue
            _copy_file(source, destination)
            queue.append(destination)
    if missing:
        raise RuntimeError("unresolved runtime DLLs: " + ", ".join(sorted(missing)))
    return sorted(Path(item).name for item in inspected)


#: BUG-4957: the folders of a bundle that modules are imported from.
BYTECODE_DIRS = ("Mod", "Ext", "Lib")
#: Shipped as source only: 45 MB of bytecode that no start reads.
NO_BYTECODE = "Mod/FoamCAD/Test/"


def _bytecode_sources(stage: Path):
    for folder in BYTECODE_DIRS:
        for source in sorted((stage / folder).rglob("*.py")):
            relative = source.relative_to(stage).as_posix()
            if not relative.startswith(NO_BYTECODE):
                yield source, relative


def compile_bytecode(stage: Path) -> list[str]:
    """BUG-4957: replace the bundle's .pyc files by ones that stay valid; return the sources that do not compile.

    A normal .pyc names its source's time and size. Unpacking shifts the times, and the library had no .pyc at all,
    so an install in a read-only folder compiled everything again at every start (window after 6.5 s, not 3.6 s).
    These are hash-based and unchecked: Python loads them without looking at the source. So a .py changed after
    this step has no effect until its .pyc is gone; ``bytecode_problems`` finds such a file.
    """
    for folder in BYTECODE_DIRS:
        for cache in list((stage / folder).rglob("__pycache__")):
            shutil.rmtree(cache)
    skipped = []
    for source, relative in _bytecode_sources(stage):
        try:
            py_compile.compile(str(source), dfile=relative, doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        except Exception:  # noqa: BLE001 - three stock schema files are too large for the compiler; they ship as source
            skipped.append(relative)
    return skipped


def bytecode_problems(stage: Path) -> list[str]:
    """The sources whose .pyc is not the unchecked hash-based one of their present content (BUG-4957)."""
    problems = []
    for source, relative in _bytecode_sources(stage):
        data = source.read_bytes()
        cached = Path(importlib.util.cache_from_source(str(source)))
        if cached.is_file():
            header = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little") + importlib.util.source_hash(data)
            if cached.read_bytes()[:16] != header:
                problems.append(relative)
            continue
        try:
            compile(data, relative, "exec", dont_inherit=True)
        except Exception:  # noqa: BLE001 - as in compile_bytecode
            continue
        problems.append(relative)
    return problems


def _in_bundle_python(stage: Path, function: str) -> list[str]:
    """Run ``function(stage)`` of this file in the bundle's own Python: bytecode belongs to one Python version."""
    code = ("import json, pathlib, sys; sys.path.insert(0, sys.argv[1]); import package_windows; "
            f"print(json.dumps(package_windows.{function}(pathlib.Path(sys.argv[2]))))")
    completed = subprocess.run(
        [str(stage / "bin" / "python.exe"), "-I", "-B", "-W", "ignore", "-c", code,
         str(Path(__file__).resolve().parent), str(stage.resolve())],
        env=_clean_environment(), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if completed.returncode:
        raise RuntimeError(f"{function} failed in the bundle's Python:\n" + completed.stderr[-4000:])
    return json.loads(completed.stdout)


def stage_bundle(
    build_dir: Path,
    dependency_root: Path,
    output: Path,
    inspector: str | None,
    *,
    require_provenance: bool = False,
    provenance_file: Path | None = None,
) -> dict:
    if not (build_dir / "bin" / "FoamCADCmd.exe").exists():
        raise FileNotFoundError(f"not a FoamCAD build tree: {build_dir}")
    output.mkdir(parents=True, exist_ok=True)
    for directory in PAYLOAD_DIRS:
        _copy_tree(build_dir / directory, output / directory, ignore=_payload_ignore)

    # verify_build.py and `provenance.py capture` stamp build/<type>/build-provenance.json; older trees had bin/.
    provenance_path = Path(provenance_file) if provenance_file else next(
        (p for p in (build_dir / "build-provenance.json", build_dir / "bin" / "build-provenance.json") if p.is_file()),
        build_dir / "build-provenance.json")
    provenance = None
    if provenance_path.is_file():
        try:
            provenance = json.loads(provenance_path.read_text("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"invalid build provenance {provenance_path}: {exc}") from exc
        if provenance.get("format") != "foamcad.build-provenance":
            raise RuntimeError("build provenance has an unsupported format")
        if require_provenance and (not provenance.get("production") or provenance.get("dirty")):
            raise RuntimeError(
                "release packaging requires clean production provenance; "
                "rebuild with FOAMCAD_DEVELOPER_BUILD=OFF"
            )
        _copy_file(provenance_path, output / "build-provenance.json")
    elif require_provenance:
        raise RuntimeError(
            f"release packaging requires {provenance_path}; build through the FoamCAD profile target"
        )

    notice = Path(__file__).with_name("NOTICE.txt")
    if notice.is_file():
        _copy_file(notice, output / "NOTICE.txt")
    repository = _repository_root()
    if repository is not None:
        for licence in ("LGPL-2.1.txt", "MIT-DisplayTools.txt"):  # PLAN-028: Display Tools MIT notice
            _copy_file(repository / "LICENSES" / licence, output / "LICENSES" / licence)
        # BUG-4576: the MCP launcher, so an agent can drive the release's own window (-Gui) from the unpacked folder.
        _copy_file(repository / MCP_LAUNCHER, output / MCP_LAUNCHER)

    env_root = dependency_root
    library = env_root / "Library"
    # Interpreter DLL name carries the version (python314.dll) -- glob it rather
    # than hard-coding one; python3.dll is the stable-ABI forwarder.
    python_dlls = sorted(env_root.glob("python3*.dll"))
    for candidate in (*python_dlls, env_root / "python.exe"):
        if candidate.exists():
            _copy_file(candidate, output / "bin" / candidate.name)
    _copy_tree(env_root / "Lib", output / "Lib", ignore=_python_ignore)
    # Standard-library extension modules (unicodedata, _ssl, ...); bin is on
    # the bundled sys.path and the closure below resolves their DLLs (BUG-197).
    for module in (env_root / "DLLs").glob("*.pyd"):
        if not module.name.startswith(("_test", "_ctypes_test", "xxlimited")):
            _copy_file(module, output / "bin" / module.name)

    site = env_root / "Lib" / "site-packages"
    for package in PYTHON_PACKAGES:
        _copy_tree(site / package, output / "Lib" / "site-packages" / package)
        if (site / f"{package}.py").is_file():  # a single-module distribution (typing_extensions)
            _copy_file(site / f"{package}.py", output / "Lib" / "site-packages" / f"{package}.py")
        for dist_info in site.glob(package.replace("_", "-") + "-*.dist-info"):
            _copy_tree(dist_info, output / "Lib" / "site-packages" / dist_info.name)

    # BUG-4577: Qt 6 keeps its plugins in Library/lib/qt6/plugins (Qt 5 used Library/plugins); a missing source was
    # skipped without a word, and the 1.1.0 zip shipped no platform plugin, so its window could not start.
    plugin_root = next((root for root in (library / "lib" / "qt6" / "plugins", library / "plugins")
                        if (root / "platforms").is_dir()), None)
    if plugin_root is None:
        raise RuntimeError(f"no Qt platform plugins under {library}: the bundle's window could not start")
    for group in QT_PLUGIN_GROUPS:
        _copy_tree(plugin_root / group, output / "bin" / "plugins" / group)
    if not (output / "bin" / "plugins" / "platforms" / "qwindows.dll").is_file():
        raise RuntimeError("the bundle has no qwindows.dll: its window could not start")
    # The runtime's own qt6.conf names absolute paths on the build machine; the bundle's names its own plugins.
    (output / "bin" / "qt.conf").write_text("[Paths]\nPrefix = .\nPlugins = plugins\n", encoding="ascii")

    for pattern in RUNTIME_LOADED_DLLS:
        for candidate in (library / "bin").glob(pattern):
            _copy_file(candidate, output / "bin" / candidate.name)

    inspected = []
    if inspector:
        inspected = copy_dependency_closure(
            output / "bin",
            [library / "bin", env_root / "DLLs", env_root],
            inspector,
            [p for p in (output / "Mod").rglob("*") if p.suffix.lower() in (".pyd", ".dll")]
            + [p for package in CLOSURE_PACKAGES   # q22: numpy failed to import in the staged package
               for p in (output / "Lib" / "site-packages" / package).rglob("*") if p.suffix.lower() in (".pyd", ".dll")]
            + [p for module in PYSIDE_CLOSURE_MODULES
               for p in (output / "Lib" / "site-packages" / "PySide6").glob(module + ".*.pyd")]
            # BUG-4600: Qt loads its plugins at run time; qwebp.dll's libwebpdemux.dll was never staged, so a WebP
            # texture read as None.
            + sorted((output / "bin" / "plugins").rglob("*.dll")),
        )

    if (output / "bin" / "python.exe").is_file():
        for relative in _in_bundle_python(output, "compile_bytecode"):
            print(f"no bytecode, does not compile: {relative}")
    refresh_build_manifest(output)
    files = []
    for path in sorted(p for p in output.rglob("*") if p.is_file()):
        files.append({
            "path": path.relative_to(output).as_posix(),
            "size": path.stat().st_size,
            "sha256": sha256(path),
        })
    manifest = {
        "product": "FoamCAD",
        "version": product_version(build_dir),
        "source_build": str(build_dir.resolve()),
        "files": files,
        "pe_files_inspected": inspected,
        "build_provenance": {
            "record_digest": provenance.get("record_digest", ""),
            "source_revision": provenance.get("source_revision", ""),
            "profile": provenance.get("profile", ""),
            "production": provenance.get("production", False),
            "dirty": provenance.get("dirty", True),
        } if provenance else None,
    }
    (output / "bundle-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


BUILD_MANIFEST = Path("Mod") / "FoamCAD" / ".build_manifest.json"


def refresh_build_manifest(stage: Path, *, check_only: bool = False) -> list[str]:
    """BUG-4616: make Mod/FoamCAD/.build_manifest.json describe the staged bytes; return the paths that differed.

    build_integrity.py hashed the build tree's copies; a file that differs in the bundle (the 1.1.0 zip carried one
    replaced with its committed content) left a nested digest that matched neither. ``check_only`` reports and
    leaves the file alone. The tree digest is build_integrity.tree_digest over the refreshed hashes.
    """
    target = stage / BUILD_MANIFEST
    if not target.is_file():
        return []
    record = json.loads(target.read_text("utf-8"))
    hashes = record.get("files", {})
    stale = sorted(rel for rel in hashes
                   if (stage / BUILD_MANIFEST.parent / rel).is_file()
                   and sha256(stage / BUILD_MANIFEST.parent / rel) != hashes[rel])
    if stale and not check_only:
        for rel in stale:
            hashes[rel] = sha256(stage / BUILD_MANIFEST.parent / rel)
        digest = hashlib.sha256()
        for rel in sorted(hashes):
            digest.update(("%s=%s\n" % (rel, hashes[rel])).encode())
        record["tree_digest"] = digest.hexdigest()
        target.write_text(json.dumps(record, indent=0, sort_keys=True), encoding="utf-8")
    return stale


def _clean_environment() -> dict[str, str]:
    """The probe's environment without the build's runtime: only Windows on PATH."""
    environment = {key: value for key, value in os.environ.items()
                   if key.upper() not in {"PATH", "PYTHONHOME", "PYTHONPATH",
                                          "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"}}
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    environment["PATH"] = os.pathsep.join([os.path.join(root, "System32"), root])
    return environment


def verify_relocated(stage: Path) -> None:
    """Copy the bundle to a different path and prove the runtime starts there."""
    manifest = json.loads((stage / "bundle-manifest.json").read_text("utf-8"))
    expected = {item["path"]: item for item in manifest.get("files", [])}
    for relative, record in expected.items():
        path = stage / Path(relative)
        if not path.is_file():
            raise RuntimeError(f"bundle manifest file is missing before relocation: {relative}")
        if path.stat().st_size != record["size"] or sha256(path) != record["sha256"]:
            raise RuntimeError(f"bundle manifest integrity mismatch before relocation: {relative}")
    stale = refresh_build_manifest(stage, check_only=True)
    if stale:
        raise RuntimeError(f"{BUILD_MANIFEST.as_posix()} does not match the staged files: {', '.join(stale)}")
    problems = _in_bundle_python(stage, "bytecode_problems")
    if problems:
        raise RuntimeError(f"bytecode missing or not of the staged sources: {', '.join(problems[:20])}")
    with tempfile.TemporaryDirectory(prefix="foamcad_relocate_") as temporary:
        moved = Path(temporary) / "FoamCAD"
        shutil.copytree(stage, moved)
        probe = moved / "relocation_probe.py"
        probe.write_text(
            "import FoamApp, Part, unicodedata, foamcad.facade\n"
            # BUG-4578/4579: what shipped modules import at run time, so a gap fails here and not for a user.
            "import packaging.version, typing_extensions, ifcopenshell, scipy.sparse.linalg, PySide6.QtTest\n"
            "import numpy; numpy.linalg.inv(numpy.eye(4))\n"  # BUG-4592: threaded MKL loads libomp.dll
            "import ifcopenshell.util.element\n"  # BUG-4593: needs shapely (and its geos_c.dll)
            "d=FoamApp.newDocument('relocation')\n"
            "o=d.addObject('Part::Box','Box'); d.recompute()\n"
            "print('FOAMCAD_RELOCATED', FoamApp.ConfigGet('ExeName'), o.Shape.isValid())\n",
            encoding="utf-8",
        )
        completed = subprocess.run(
            [str(moved / "bin" / "FoamCADCmd.exe"), str(probe)],
            cwd=moved,
            env=_clean_environment(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        output = completed.stdout + completed.stderr
        if completed.returncode or "FOAMCAD_RELOCATED FoamCAD True" not in output:
            raise RuntimeError("relocated runtime failed:\n" + output[-4000:])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--dependency-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inspector", help="dumpbin.exe or llvm-objdump.exe")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--zip", action="store_true", dest="make_zip")
    parser.add_argument("--nsis", action="store_true")
    parser.add_argument("--makensis", default="", help="makensis.exe when it is not on PATH")
    parser.add_argument(
        "--developer",
        action="store_true",
        help="allow missing/dirty developer provenance (artifact cannot be released)",
    )
    parser.add_argument("--provenance", type=Path, default=None,
                        help="build-provenance.json to record (default: the build tree's own)")
    args = parser.parse_args(argv)

    if args.output.exists():
        raise FileExistsError(f"refusing to overwrite existing output: {args.output}")
    manifest = stage_bundle(
        args.build_dir,
        args.dependency_root,
        args.output,
        args.inspector,
        require_provenance=not args.developer,
        provenance_file=args.provenance,
    )
    print(f"staged {len(manifest['files'])} files in {args.output}")
    if args.verify:
        verify_relocated(args.output)
        print("relocation smoke check passed")
    if args.make_zip:
        archive = shutil.make_archive(str(args.output), "zip", args.output.parent, args.output.name)
        print(f"wrote {archive}")
    if args.nsis:
        compiler = args.makensis or shutil.which("makensis")
        if not compiler:
            raise RuntimeError("--nsis requested but makensis is not installed")
        script = Path(__file__).with_name("FoamCAD-installer.nsi")
        subprocess.run(
            [compiler, f"/DSTAGE_DIR={args.output.resolve()}",
             f"/DOUTPUT_DIR={args.output.resolve().parent}", str(script)], check=True
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
