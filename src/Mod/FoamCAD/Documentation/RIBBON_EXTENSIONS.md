# Ribbon extensions

A separately installed add-on can add its own ribbon tabs to FoamCAD. The
contract is recorded in
[ADR-EXT-001](../../../../../Plan/decisions/ADR-EXT-001-ribbon-extensions.md);
this page is the interface reference.

The hook is presentation only. An add-on's operations live in **its own
facade**, which calls FoamCAD's public facade for CAD work. The ribbon button
is a thin FoamCAD command over that facade, and the same facade runs headless
with no ribbon at all.

## Public module: `foamcad.ribbon`

Pure Python. It imports nothing from FoamCAD, Qt or `Gui/`, so an add-on's
backend and tests can import it anywhere.

| Name | Purpose |
|---|---|
| `RIBBON_API_VERSION` | `"1"`. A contribution with another `api_version` is rejected. |
| `ButtonSpec(label, command, icon="", large=False, operation="", menu=())` | One button. `command` is a FoamCAD command name. `icon` is empty (no icon), a **stock icon key** (a name from FoamCAD's icon map such as `bindsketch`; an unknown key draws no icon), or an absolute `.svg`/`.png` path that exists. Add-ons should use stock keys. `operation` is descriptive only: it is shown in the status bar and is never dispatched. `menu` holds one level of `ButtonSpec` entries. |
| `GroupSpec(label, buttons)` | A labelled group of buttons. |
| `TabSpec(tab_id, label, groups, workbench="")` | One tab. With `workbench`, selecting the tab activates that workbench, and activating it elsewhere selects the tab, unless a built-in tab owns the workbench. With no workbench, selecting the tab leaves the workbench unchanged. |
| `Contribution(extension_id, version, tabs, api_version="1")` | Everything one add-on contributes. |
| `register(contribution)` | Validates the whole contribution first, so nothing is registered unless all of it is valid. Returns `False` when the same contribution is already registered. Raises `RibbonExtensionError` on a conflict or an invalid field. |
| `unregister(extension_id)` | Removes the add-on's tabs. |
| `contributions()`, `revision()`, `tab_key(ext, tab)` | Read-only views. `revision()` increases on every change. |
| `set_approvals`, `reserve_labels`, `admit`, `is_approved` | **Host only.** Add-ons must not call them. |

### Rules

- `extension_id` and `tab_id` must match `^[a-z][a-z0-9_.-]{0,63}$`. A tab's
  identity is `ext:<extension_id>/<tab_id>`. Pins and the current tab follow
  this identity, never the label.
- A tab label must be unique. It cannot match a built-in label (File, Design,
  and so on) or another add-on's label.
- A command may appear only once within a contribution.
- Registration may happen before or after the ribbon exists. The ribbon
  reconciles on its 350 ms sync timer.

## Rendering

- Extension tabs come after the 12 built-in tabs, in registration order. The
  built-in order is frozen.
- A button stays disabled until its command is registered. Its tooltip then
  says "the add-on that provides this command has not registered it". Once the
  command exists, the button follows the command's own `IsActive`.
- If a tab raises while it is being built, it is logged and skipped. The other
  tabs and the built-in ribbon are not affected.
- When an add-on unregisters while its tab is current, the ribbon falls back
  to Design.
- Command search and the layout catalog include admitted extension buttons and
  drop them when the add-on unregisters.

## Governance

The host decides trust. An add-on cannot declare itself trusted.

- The host calls `set_approvals({extension_id: version})`, or the user approves an add-on version once with `foamcad.ribbon.approve(extension_id, version)`, which writes the signed store `%APPDATA%\FoamCAD\ext-approvals.json` (`FOAMCAD_APPROVALS_FILE` overrides the path; an HMAC with a per-user key file beside it, so a hand-edited file is ignored). The ribbon reloads the file when it changes. An add-on in the user Mod folder is approved in Preferences > FoamCAD > Add-ons, with the files it has: the store keeps their digest, and other files of the same version are not approved (approvals of 1.1.6 name no files and count as not given). A contribution
  whose version matches is **approved**; any other contribution is
  **declared**. A declared tab is labelled `<label> (unverified)`, and its
  tooltip says it is not approved by this installation.
- Admission uses the running mode policy's `may_load`. The Worker profile's
  locked manifest refuses ribbon extensions, and the refusal is logged.
- Each admitted `(extension, version, trust)` is recorded once in
  `FoamCAD.__foamcad_policy__.extensions` with `origin="ribbon"`. Changing the
  UI mode keeps the same list.

**The hook is not a sandbox and not a loader gate.** FoamCAD has already
imported and run the add-on's Python by the time it registers. Hiding a tab
does not stop that code. See `KNOWN_ISSUES.md` ISSUE-27.

## Writing an add-on

The reference implementation is the sample add-on in
`Plan/artifacts/ribbon-extension-hook-20260929/sample_addon/SampleBlocks/`. It
is not part of this module's build. Its parts:

```python
# facade.py -- the add-on's own facade; its operation IDs never enter FoamCAD's matrix
class SampleFacade:
    def __init__(self, foamcad_facade): self._cad = foamcad_facade
    def execute(self, operation_id, params, *, actor="cli", source="cli"):
        ...  # validate, then self._cad.execute(Command("CAD.PRIMITIVE.CREATE", ...))

# gui.py -- a thin FoamCAD command over the same facade
class MakeBlockCommand:
    def Activated(self):
        from Gui.commands import session           # FoamCAD's per-document facade
        SampleFacade(session(FoamApp.ActiveDocument)).execute(
            "SAMPLE.MAKE_BLOCK", {"size_mm": 20.0}, actor="user", source="gui")

def install():
    FoamGui.addCommand("SampleBlocks_MakeBlock", MakeBlockCommand())
    foamcad.ribbon.register(Contribution("sample.blocks", "0.1.0", (
        TabSpec("blocks", "Sample Blocks", (GroupSpec("Create", (
            ButtonSpec("Block", "SampleBlocks_MakeBlock", icon=ICON, large=True,
                       operation="SAMPLE.MAKE_BLOCK"),)),)),)))

# headless.py -- no GUI: build FoamCAD's facade for a console document
facade = Facade(graph=RevisionGraph(root_actor="cli"), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv(),
                journal=OperationJournal(), document=document)
register_families(facade)   # foamcad.agent.discovery
SampleFacade(facade).execute("SAMPLE.MAKE_BLOCK", {"size_mm": 25})
```

Because every CAD change goes through FoamCAD's facade, it gets a FoamCAD
revision and one FoamCAD undo step. The saved file opens normally in the GUI.

## Packaging and installing an add-on

An add-on is a folder, or a `.zip` of it, with a manifest `foamcad-addon.json` beside its `Init.py` /
`InitGui.py` (ADR-EXT-001, amendment 2026-12-15):

```json
{
  "format": "foamcad.addon", "format_version": 1,
  "id": "sample.blocks", "name": "Sample Blocks", "version": "0.1.0", "publisher": "FoamCAD",
  "ribbon_api": "1",
  "entry_points": ["InitGui.py"],
  "tabs": [{"id": "blocks", "label": "Sample Blocks"}],
  "permissions": [{"permission": "document-write", "rationale": "creates a block through the facade"}],
  "files": {"InitGui.py": "<sha256>", "sample_blocks_addon.py": "<sha256>"}
}
```

- `id` is the extension ID the add-on registers with, and the name of its folder once installed
  (`<user data>/Mod/<id>`). `tabs` are the tabs of its `Contribution`, so a label clash is found before any
  code runs. `files` lists every file of the package but the manifest, with its SHA-256.
- `foamcad.addons.pack(folder, zip_path)` writes the package: it fills `files` in and leaves `__pycache__` out.
- The user installs it in **Preferences > FoamCAD > Add-ons** (Install from file…). A package is refused,
  with the reason, when a file does not match its digest, is missing or is not listed; when an entry point is
  missing; when a permission is forbidden or unknown (the lists of `Resources/extension-policy.template.json`);
  when the id is already installed; or when a tab label is in use. The same page enables, disables, approves
  and removes add-ons; a new or disabled add-on takes effect when FoamCAD starts again.
- Installing over an add-on of the same id replaces its folder, whatever its name. Files the package does not list (a
  licence key, settings) go along. A folder whose package files were changed, or that has another name than the id, is kept in `<user data>/AddonsReplaced`.
  When a file is in use, the update waits in `<user data>/AddonUpdates` for the next start. The chosen package is only
  read; the installed folder itself, also through a link, is refused as the source. `__pycache__` is left out.
- The MCP `capabilities` tool lists the installed add-ons and their state. Nothing installs an add-on over MCP.
- A working sample is `Test/fixtures/sample_addon`.

## Evidence

`Plan/artifacts/ribbon-extension-hook-20260929/RESULTS.md` has the evidence:

- unit tests: `Test/test_ribbon_extensions.py`;
- a live-GUI lifecycle check;
- a headless sample check.
