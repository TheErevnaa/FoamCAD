# SPDX-License-Identifier: LGPL-2.1-or-later
"""Architecture Contract 7: the foamcad package must never import the Gui side.

The Worker build (19.5) installs no Gui sources and loads `foamcad` alone, so
this rule is what makes headless execution structurally possible rather than
aspirational (15.4, RG5). If it is ever broken, the Worker build is what breaks
-- and it breaks at a customer, not here. So it is asserted here instead.

Also enforces 3.5's other half: the GUI must not contain a second independent
implementation of FoamCAD business logic.

Runs without FoamCAD.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

_PACKAGE = _MODULE / "foamcad"
_GUI = _MODULE / "Gui"


def _imports(path: Path) -> set[str]:
    """Every module name imported by `path`, statically."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


class TestAppNeverImportsGui(unittest.TestCase):
    """Contract 7, the load-bearing layering rule."""

    def test_package_exists(self):
        self.assertTrue(_PACKAGE.is_dir(), f"no foamcad package at {_PACKAGE}")

    def test_no_gui_imports(self):
        offenders: list[str] = []
        for path in sorted(_PACKAGE.rglob("*.py")):
            for name in _imports(path):
                root = name.split(".")[0]
                if root in ("FoamGui", "Gui", "PySide", "PySide2", "PySide6", "PyQt5"):
                    offenders.append(f"{path.relative_to(_MODULE)} imports {name}")
        self.assertEqual(
            offenders,
            [],
            "foamcad must never import the GUI side (Contract 7). The Worker "
            f"build loads foamcad alone and would break: {offenders}",
        )

    #: The geometry adapter (3.2): the only packages permitted to touch the
    #: kernel. Each is a thin binding between FoamCAD's governed model and Open
    #: CASCADE:
    #:
    #:   cad     Model workspace operations (FC3)
    #:   direct  direct edit tools (FC4)
    #:   prep    import, repair, defeaturing (FC5)
    #:   cfd     fluid and auxiliary domains (FC6)
    #:
    #: Everything else stays pure Python so it is testable on a bare interpreter
    #: and loadable in a Worker (19.5).
    #:
    #: `cfd` was added for FC6 and is the narrowest of the four on purpose: only
    #: cfd/handlers.py touches the kernel, while cfd/domain.py holds the
    #: enclosure arithmetic and stays pure. That split is not tidiness. An
    #: enclosure sized wrongly produces geometry that is perfectly valid and
    #: physically meaningless -- no kernel check catches it -- so the sizing has
    #: to be testable without one.
    #:
    #: Widening this set is an architectural decision, not a convenience: each
    #: entry is a place where a FoamCAD API change can reach FoamCAD, and each
    #: is code that cannot be unit-tested without a runtime. Note what stays
    #: out: prep/policy.py holds the tolerance rules and prep/diagnose.py holds
    #: the finding vocabulary, and both are pure -- only the handlers touch the
    #: kernel.
    #:   publish fluid-domain publication (FC9): exports exact geometry and
    #:           tessellates, both kernel calls
    #:
    #: `naming` (FC7) is deliberately *not* here. It reads faces off a document
    #: duck-typed and imports nothing, so the Worker can load it and a bare
    #: interpreter can test it. That is the line this set is drawn on: not
    #: "touches a document", but "needs the kernel's API".
    ADAPTER_PACKAGES = {"cad", "direct", "prep", "cfd", "publish"}

    #: Single-file adapters inside otherwise-pure packages. Narrower than
    #: adding the package: `agent/` must stay loadable on a bare interpreter
    #: (a scheduler plans jobs without a kernel), and only the working-copy
    #: worker (§3.12) needs to open documents. A file-level exemption keeps
    #: the boundary auditable one entry at a time.
    # Native workflow adapters added with durable MCP/checkpoint support:
    # mcp boots the native host, workflow opens/restores branches, and preview
    # creates disposable native documents. Do not exempt their whole packages.
    ADAPTER_FILES = {("agent", "worker.py"), ("agent", "mcp.py"),
                     ("agent", "workflow.py"), ("facade", "preview.py"),
                     ("drawing", "handlers.py"), ("drawing", "observer.py"),
                     ("drawing", "assembly_handlers.py"),
                     ("drawing", "dims_ext.py"), ("drawing", "export_ext.py"), ("drawing", "notes.py"),
                     ("drawing", "views_ext.py"), ("drawing", "view_place.py"),
                     # PLAN-015 W1: the recovery oracle opens a saved file to snapshot it
                     # (snapshot_file, lazy import); snapshot() itself stays duck-typed.
                     ("support", "recovery_oracle.py"),
                     # PLAN-028 SR-1: the scene defaults are user preferences (preference_defaults, lazy import).
                     ("scene", "handlers.py")}

    def test_native_workflow_adapters_defer_kernel_imports(self):
        for package, filename in self.ADAPTER_FILES - {('agent', 'worker.py')}:
            tree = ast.parse((_PACKAGE / package / filename).read_text(encoding='utf-8'))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    self.assertFalse({'FoamApp', 'Part', 'Sketcher'} & {a.name for a in node.names})
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, ('FoamApp', 'Part', 'Sketcher'))

    def test_only_the_adapter_imports_foamcad(self):
        """3.2: keep the kernel boundary thin and in known places."""
        offenders: list[str] = []
        for path in sorted(_PACKAGE.rglob("*.py")):
            if path.parent.name in self.ADAPTER_PACKAGES:
                continue
            if (path.parent.name, path.name) in self.ADAPTER_FILES:
                continue
            for name in _imports(path):
                if name.split(".")[0] in ("FoamApp", "Part", "Sketcher", "Mesh"):
                    offenders.append(f"{path.relative_to(_MODULE)} imports {name}")
        self.assertEqual(
            offenders,
            [],
            f"only {sorted(self.ADAPTER_PACKAGES)} may import FoamApp "
            f"(3.2 adapter boundary): {offenders}",
        )

    def test_the_cfd_sizing_layer_is_pure_python(self):
        """`cfd` is an adapter package, and the rule above exempts adapters by
        *directory* -- which silently exempts cfd/domain.py too.

        Its purity is the whole reason the package is split: an enclosure sized
        wrongly is valid geometry and a meaningless case, and no kernel check
        catches that, so the arithmetic must be checkable on a bare
        interpreter. Only cfd/handlers.py may reach the kernel. Without this
        the exemption erodes the guarantee it was granted for.
        """
        for name in ("domain.py",):
            path = _PACKAGE / "cfd" / name
            if not path.exists():
                continue
            for imported in _imports(path):
                with self.subTest(module=name, imported=imported):
                    self.assertNotIn(
                        imported.split(".")[0],
                        ("FoamApp", "FoamGui", "Part"),
                        f"cfd/{name} imports {imported}; the sizing arithmetic "
                        f"must stay testable without a kernel",
                    )

    def test_semantic_layer_is_pure_python(self):
        """The identity model must run with no FoamCAD at all.

        This is what let WS-E develop in parallel with the WP-A1 build, and
        what makes 184 unit tests runnable on plain CPython.
        """
        for path in sorted((_PACKAGE / "semantic").rglob("*.py")):
            for name in _imports(path):
                with self.subTest(module=path.name, imported=name):
                    self.assertNotIn(
                        name.split(".")[0],
                        ("FoamApp", "FoamGui", "Part"),
                        f"{path.name} imports {name}; the semantic layer must stay pure",
                    )


class TestGuiHasNoBusinessLogic(unittest.TestCase):
    """3.5: the GUI must not reimplement FoamCAD business logic."""

    def _gui_sources(self) -> list[Path]:
        sources = list(_GUI.rglob("*.py")) if _GUI.is_dir() else []
        init_gui = _MODULE / "InitGui.py"
        if init_gui.exists():
            sources.append(init_gui)
        return sorted(sources)

    def test_gui_does_not_touch_the_kernel(self):
        """A GUI command that imports Part is doing geometry, which belongs
        behind the Facade where the CLI and agents can reach it too."""
        offenders: list[str] = []
        for path in self._gui_sources():
            for name in _imports(path):
                if name.split(".")[0] in ("Part", "Sketcher"):
                    offenders.append(f"{path.name} imports {name}")
        self.assertEqual(
            offenders,
            [],
            f"GUI code must not perform geometry directly (3.5): {offenders}",
        )

    def test_gui_commands_route_through_the_facade(self):
        commands = _GUI / "commands.py"
        if not commands.exists():
            self.skipTest("Gui/commands.py not present")
        source = commands.read_text(encoding="utf-8")
        self.assertIn("facade.execute(", source, "GUI commands must call the Facade")
        self.assertIn(
            "from foamcad.facade import",
            source,
            "GUI commands must use the Facade envelope types",
        )

    def test_gui_does_not_construct_geometry_objects(self):
        """`addObject` in GUI code means a second implementation path."""
        offenders: list[str] = []
        for path in self._gui_sources():
            source = path.read_text(encoding="utf-8")
            if ".addObject(" in source:
                offenders.append(path.name)
        self.assertEqual(
            offenders,
            [],
            f"GUI code calls addObject directly, bypassing the Facade (3.5): {offenders}",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
