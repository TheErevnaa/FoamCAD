# FoamCAD module

FoamCAD-owned code. Master Plan §3.2 keeps the FoamCAD core patch thin; product
logic lives here.

**Stage:** FC2 (document model, facade, revisions, semantic identity) · **Baseline:** upstream 1.1.1 ([ADR-001](../../../../Plan/decisions/ADR-001-foamcad-baseline.md))

## Layout

```
App/                    document-side, headless-safe
  semantic/             Contract C -- stable IDs, names, regions, validation gates
  revision/             Contract D -- revisions, journal, persistence
  facade/               Contract A -- command lifecycle, the one mutation path
  observer/             Contract B -- document observation, dependency graph
  publication/          Contract E -- runtime package manifest
  capability/           runtime capability registry + operating modes
InitGui.py              six curated workspaces (5.1-5.6)
Distribution/           branding.xml, build + upstream-sync scripts
Test/                   unit tests and per-stage runtime checks
```

Contracts are specified in [`Plan/artifacts/04-ARCHITECTURE_CONTRACTS.md`](../../../../Plan/artifacts/04-ARCHITECTURE_CONTRACTS.md).

## The layering rule

**`App/` must never import from `Gui/`.**

The Worker build (§19.5) loads `App/` alone, and headless parity (§15.4, RG5) depends on
that separation holding. `App/` currently imports nothing from FoamCAD either, which is
why its tests run on plain CPython.

## Running

Unit tests — no FoamCAD needed:

```bash
cd src/Mod/FoamCAD
python -m unittest discover -s Test -p "test_*.py"
```

FC0 vertical slice — needs a FoamCAD runtime:

```bash
FoamCADCmd Test/fc0_vertical_slice.py
```

Note `FoamCADCmd` executes a script as a module named after the file, **not** as
`__main__`. A bare `if __name__ == "__main__":` guard silently never fires and the run
exits 0 having done nothing. See the entry point in `fc0_vertical_slice.py`.

## Build environment

The pixi env (`pixi.toml`, `pixi.lock`) is the S10 dependency set of
[ADR-DEP-001](../../../../Plan/decisions/ADR-DEP-001-dependency-baseline.md):
OCCT 8.0.1, Python 3.14, NumPy 2.5, Qt/PySide6 6.11.3, VTK 9.6, Boost 1.90, TBB 2023.0,
HDF5 1.14.6, Eigen 5.0.1, IfcOpenShell 0.8.5, Coin 4.0.10, pivy 0.6.11. SMESH
(`3rdParty/salomesmesh`), NETGEN, CalculiX, the FEM workbench build and
`pythonocc-core` are gone: FoamMesh meshes, FoamCAD is the CAD preprocessor.
`Test/test_dependency_matrix.py` checks the lock against that baseline.

The OCCT 8 port builds in the `foamcad-occt8` worktree (branch `foamcad/occt8`)
with its own env (`.pixi/envs/default`) and build dir `build/occt8`; the older
OCCT 7.8 tree keeps `build/release`. Build any target with
`python src/Mod/FoamCAD/Distribution/locked_build.py --build-dir build/occt8 FoamCAD`
(add `--keep-going` to collect every compile error). FoamCAD imports `foamcad`
from the build dir, not `src/`, so rebuild before a runtime check.

## Runtime checks

| Check | Proves |
|---|---|
| `Test/fc0_vertical_slice.py` | STEP -> named -> published -> consumed end-to-end |
| `Test/fc1_distribution_check.py` | branding, modes, native access, document compat |
| `Test/fc2_persistence_check.py` | semantic entities survive a real .FCStd round-trip |

## Ribbon extensions

Separately installed add-ons add their own ribbon tabs through the pure
`foamcad.ribbon` module (`register` / `unregister`). The tabs come after the
12 built-in tabs, and trust and admission are decided by the host. The add-on
keeps its operations in its own facade, which calls FoamCAD's facade, so the
same backend also runs headless. Interface: `Documentation/RIBBON_EXTENSIONS.md`.
Decision: ADR-EXT-001.

## Building a model with an agent

With **Allow agent sessions automatically** on (the default), every open
document has a live session. An agent connected through
`Launch-FoamCAD-MCP.ps1 -Gui` builds the model in the window, one Undo step
per operation. Its steps are recorded as an editable recipe with named groups,
which a person later changes and re-runs from **Model workflow**. Guide:
`Host/MCP-WORKFLOW.md`. Decision: ADR-AGENT-001. Limits: `KNOWN_ISSUES.md`
ISSUE-28.

## What FC0 proves

The slice runs against real OCCT geometry, not mocks:

1. STEP round-trips; volume preserved to 1e-6.
2. A face group and a volume get stable semantic IDs.
3. A `Part::Cut` renumbers topology 6 → 10 faces — and the semantic IDs survive. The wall
   region absorbs the new slot faces (4 → 8); the inlet's ID and area are untouched.
4. Validation gates pass, and the negative control confirms an empty published region
   actually blocks.
5. The manifest carries semantic IDs and **zero** `FaceN` tokens (§12.18).

Step 3 is the point. If identity only held for untouched geometry, none of this would mean
anything.

## What FC0 does not prove

Honest disclosure, per §3.14:

- **No reconciliation engine.** The slice remaps by a hand-rolled geometric predicate. The
  real ladder (§12.13) and confidence gates (§12.15) are WP-E4, behind **RG2**.
- **No corpus.** 109 reference models are WP-I1.
- **Facade reconciliation is a stub.** The lifecycle runs the
  `SEMANTIC_RECONCILIATION` state and warns; the real 12.13 ladder and 12.15
  confidence gates are WP-E4, behind **RG2**.
- **Observer is the fallback strategy only.** Snapshot diff plus broad
  invalidation. Always correct, never precise. Precision awaits **RG3**.
- **No geometry handlers.** The Facade has one mutation path and no CAD
  operations behind it yet; those are FC3/FC4.
- **Runtime skew.** Slice runs on installed upstream 1.0.0; baseline is 1.1.1. See ADR-001.
  No result here may be cited as evidence for a 1.1.1 release gate.

## Status

| Component | Contract | State |
|---|---|---|
| `semantic/*` | C | FC0 prototype |
| `publication/manifest.py` | E | FC0 prototype |
| `capability/*` | — | FC1 |
| `revision/model.py` | D | FC2 |
| `revision/journal.py` | — | FC2 |
| `revision/persistence.py` | D.4 | FC2 |
| `facade/*` | A | FC2; reconciliation stubbed pending WP-E4 |
| `observer/*` | B | FC2; RG3 fallback strategy only |
| `Gui/` panels | — | not started (FC3+) |

184 unit tests, no FoamCAD runtime required.
