# SBOM, Notices, and Corresponding Source

## Objective

Every shipped byte belongs to a reviewed component, every component has a
pinned version and identified license, required notices ship, and copyleft
components include usable corresponding-source instructions.

## Inventory scope

Inventory the final staged installer and ZIP roots, including:

- FoamCAD Python and resources;
- FoamCAD executables and libraries;
- OCCT libraries;
- Qt libraries and plugins;
- Python runtime and extension modules;
- translators and import/export libraries;
- image, compression, SSL, and database libraries;
- plugins and workbenches;
- launchers and scripts;
- installer/uninstaller;
- notices, licenses, and source instructions.

Do not infer inventory from dependency declarations alone. Hash the files that
actually ship.

## Component catalog

Each component records:

- canonical name;
- exact version;
- supplier;
- SPDX license expression;
- homepage;
- source/corresponding-source location;
- file ownership globs;
- required notice paths.

`latest`, `unknown`, and ambiguous license labels block. Case-fold duplicate
component names are refused.

## File classification

Files are classified as native, script, archive, license, data, or asset.
Unowned native files, scripts, and archives are high-severity findings.
Unowned data/assets are findings that require disposition; they cannot be
silently dropped from the report.

## Procedure

1. Stage the final unsigned runtime.
2. Freeze its inventory digest.
3. Load the reviewed component catalog.
4. Assign each file using ordered ownership rules.
5. Investigate every unowned or multiply claimed file.
6. Verify versions against binary metadata and upstream source.
7. Verify license expressions.
8. Verify required notices exist in the stage.
9. Verify corresponding-source instructions for copyleft components.
10. Emit native inventory and CycloneDX 1.5 output.
11. Sign native artifacts.
12. Re-inventory signed bytes and link unsigned/signed digests.
13. Repeat for installer and ZIP containers.

## Corresponding source

Instructions must let a recipient obtain the exact source corresponding to the
binary, including:

- upstream FoamCAD revision;
- FoamCAD changes and patches;
- build scripts and profile configuration;
- dependency lockfiles;
- generated-file instructions;
- license texts;
- any required written offer process.

A repository homepage without revision binding is insufficient.

## Translators and optional modules

Translator availability may vary by profile and license. The catalog and
capability matrix must agree about what ships. A translator present in Full but
absent in Standard is represented as two exact inventories, not one union.

Worker inventory must prove GUI plugins and unrestricted extension paths are
absent.

## Findings

Blocking examples:

- unowned DLL, EXE, PYD, script, or archive;
- unpinned component version;
- unknown or policy-forbidden license;
- missing required notice;
- missing corresponding-source instructions;
- binary version inconsistent with catalog;
- shipped file absent from SBOM;
- SBOM component absent from stage without explanation;
- case-fold collision.

## Formal licensing approval

The automated audit checks consistency; licensing authority decides legal
acceptability. Approval binds the final inventory and candidate digest. Any
changed staged file invalidates it.
