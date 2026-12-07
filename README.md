<img src="/src/Mod/FoamCAD/Resources/branding/foamcad.svg" height="100px" width="100px">

### FoamCAD: a parametric 3D CAD preprocessor for CFD

[Git repository](https://github.com/foamcad/foamcad) •
[Privacy policy](PRIVACY_POLICY.md) •
[Licences](LICENSES/) •
[Local documentation](src/Mod/FoamCAD/Documentation)


## Overview

* **Direct modelling.** Pull, move, fill and combine faces, edges and regions
  on solid and surface bodies, with live preview, typed dimensions and one
  undo step per operation.

* **Parametric history.** Sketch geometry-constrained 2D profiles and build
  features from them; change a parameter and the model rebuilds.

* **Made for simulation preparation.** FoamCAD cleans up and prepares
  geometry for CFD: defeaturing, fluid-volume extraction, named regions and
  surfaces, and a validated, publishable package for the mesher. FoamCAD is
  not a mesher and does not set up or run solvers.

* **Drawings and exchange.** 2D drawings, and import and export of STEP,
  IGES, BREP, STL, OBJ, DXF, IFC and other common formats.

* **Cross platform source.** The code builds on Windows, macOS and Linux;
  Windows is the platform that is built and tested.

* **Underlying technology**
    * **OpenCASCADE** the geometry kernel
    * **Coin3D** Open Inventor-compliant 3D scene representation
    * **Python** a broad scripting API
    * **Qt** the graphical user interface

Documents are saved as `.foamcad` (a zip container). Older `.FCStd`
documents open directly and are never overwritten silently: saving one
proposes the `.foamcad` name.


## Installing

Windows installers are built from this repository with
`src/Mod/FoamCAD/Distribution/package_windows.py` and
`src/Mod/FoamCAD/Distribution/FoamCAD-installer.nsi`. Release builds are
published on the project's [releases page](https://github.com/foamcad/foamcad/releases).


## Compiling

The dependency set is pinned in `pixi.toml` and `pixi.lock`. From a Visual
Studio developer shell on Windows:

```
pixi install
pwsh Build-FoamCAD.ps1 -Configure
```

Build every target through `src/Mod/FoamCAD/Distribution/locked_build.py`
(for example `python src/Mod/FoamCAD/Distribution/locked_build.py FoamCAD`);
it serialises builds so that concurrent runs do not corrupt the build
database. See `src/Mod/FoamCAD/README.md` for the test and check runners.


## Reporting issues

Please open an issue in the
[FoamCAD repository](https://github.com/foamcad/foamcad/issues) and include:

- the version shown in `Help > About FoamCAD`;
- a step-by-step description of how to reproduce the problem;
- an example `.foamcad` file (or the macro that recorded the steps) that
  shows it.

Known limitations are tracked in `src/Mod/FoamCAD/KNOWN_ISSUES.md`.


## Origins and licence

FoamCAD is a fork of [FreeCAD](https://www.freecad.org) 1.1.1, independently
developed and not affiliated with or endorsed by the FreeCAD project. It builds
on the work of the many FreeCAD contributors, whose copyright and licence
notices are preserved in the source files and in `src/Mod/FoamCAD/Distribution/NOTICE.txt`.
FoamCAD does not track upstream FreeCAD development; changes there are not
merged automatically.

FoamCAD is free software, licensed under the GNU Lesser General Public
License, version 2.1 or later. The licence text is in
[`LICENSES/LGPL-2.1.txt`](LICENSES/LGPL-2.1.txt). Third-party components
(Open CASCADE Technology, Qt, Python and others) keep their own licences, listed
in `src/Mod/FoamCAD/Distribution/NOTICE.txt` and, for code bundled in this
tree, next to the code under `src/3rdParty`. Corresponding source for any
distributed binary is this repository at the tagged revision.
