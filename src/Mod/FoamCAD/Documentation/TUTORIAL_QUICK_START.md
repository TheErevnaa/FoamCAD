# Tutorial: model to governed package

1. Start FoamCAD and create a new document in **FoamCAD Model**.
2. Use **Create Box** or **Create Cylinder**. Enter dimensions explicitly;
   FoamCAD dimensions carry units and mutations run through the Facade.
3. Inspect the result in **Feature Browser**. Parameters and recompute state
   come from the Facade read model.
4. For imported geometry, switch to **FoamCAD Direct Edit**, select a supported
   analytic face, and use Pull or Move. Failed edits retain the previous valid
   revision.
5. In **Named Regions**, create surface and volume regions, use stable export
   names, and resolve every visible review item.
6. Run validation. Duplicate names, empty published regions, overlaps,
   unassigned required faces, or invalid critical interfaces must be fixed;
   they are not warnings that publication may ignore.
7. Export from **Validate and Export Package**. The package addresses regions by
   semantic ID and revision, never by a raw `FaceN` token.
8. Preserve the package manifest with the study. It carries the revision and
   region identities that downstream tools use to trace results to geometry.

For unattended work, discover supported command IDs through the capability
registry and submit typed parameters. Supported workflows do not require an
arbitrary Python or shell endpoint.

This tutorial assumes FoamCAD has been installed from a verified package and
that the Model, Direct Edit, Named Regions, and Validate and Publish workspaces
are available in the selected build profile. Installation and profile
qualification are covered by the release-lab operator checklist; a source-tree
run is developer evidence, not proof of a clean installed workflow.
