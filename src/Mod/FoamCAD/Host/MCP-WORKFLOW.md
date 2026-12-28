# FoamCAD model workflow MCP

Start the local source/runtime server from a prompt:

```powershell
powershell.exe -NoProfile -File D:\FoamCAD\foamcad-src\Launch-FoamCAD-MCP.ps1 -Document D:\Models\model.foamcad -Checkpoints D:\Models\model.workflow\checkpoints
```

Omit `-Document` to create a model. Supply a checkpoint directory to enable native save/restore. This launches the FoamCAD Python kernel, not the GUI executable. The launcher changes environment variables only for its process and child. Standard output contains MCP JSON-RPC messages; native diagnostics go to standard error.

For an MCP client, use command `powershell.exe` and arguments `-NoProfile`, `-File`, the absolute launcher path, and the document/checkpoint options above. Initialize with protocol version `2025-06-18`; the server exposes workflow state, examples, recipe save, preview, run, checkpoint and restore.

1. Call `workflow_state` and retain `revision`.
2. Call `workflow_examples` and choose an example's `steps`. For a house to be used in CFD, start from `House with pitched roof`: walls and roof are one closed solid. To find a single operation, call `capabilities` with `search`.
3. Call `workflow_put` with `name`, `steps`, and `expected_revision`.
4. Call `workflow_preview` with the recipe name and same revision. This executes dependent geometry operations in a disposable native document.
5. Call `workflow_run`. With a checkpoint directory configured, every step gets a native checkpoint before it executes, plus a final checkpoint. `workflow_checkpoint` also captures a human-named milestone. Every result includes status, created object references and committed revision.

Recipe parameters use the versioned data codec, for example:

```json
{"command_id":"CAD.PRIMITIVE.CREATE","schema_version":1,"step_id":"body","note":"Car body","params":{"$type":"mapping","items":{"kind":"box","length":{"$type":"quantity","value":40,"unit":"mm"},"width":{"$type":"quantity","value":20,"unit":"mm"},"height":{"$type":"quantity","value":20,"unit":"mm"}}}}
```

A later parameter `{"$type":"output","step":"body","index":0}` resolves to the first object created by that step. Booleans, numbers, lists, tuples, units and references retain their types. Unknown types and missing outputs are errors. Confirmation authorizations are not replayed from saved recipes; capability policy remains authoritative.

Humans can open **Model workflow**, load examples, edit dimensions, preview/run, save checkpoints, restore them as separate documents, and export a portable bundle. Editing an executed recipe branches from its pre-run checkpoint automatically. Ordinary native features remain editable in the model tree. Recorded native events are history/checkpoint evidence, not falsely advertised as executable recipes.

## Build a model with Claude Code in an open window

Decision: `Plan/decisions/ADR-AGENT-001-live-agent-recipes.md`. Limits: `KNOWN_ISSUES.md` ISSUE-28.

1. **Open FoamCAD, or let the launcher open it.** Use `Launch-FoamCAD-MCP.ps1 -Gui [-Document <path>]` as the MCP server command. If FoamCAD is already running, the launcher uses its app endpoint and never starts a second copy:
   - with `-Document`, it opens or reuses that file;
   - otherwise, it uses the active document;
   - if no document is open, it creates one.

   If FoamCAD is not running, the launcher starts it, attaches, and leaves the window open when the MCP client disconnects.

   The server answers `initialize` and `tools/list` before any of this happens (BUG-2727): the launcher starts the server first, and the server has the launcher choose or start the window in the background. The first tool call waits for that (60 s at most) and for a FoamCAD that is still starting. A call that comes too early is refused with `BUSY_DOCUMENT`, `retryable: true` ("call again"); `session_list`, `session_attach` and `session_detach` never wait.

   With several FoamCAD windows open, the launcher does not guess. It refuses and lists their process ids; pass `-ProcessId <pid>` to choose one. `session_list` shows each session's `pid`. It no longer shows the session's auth token, because `session_attach` reads the token itself.
2. **Ask for the model.** Every successful `session_execute` in `execute` mode runs in the window as one Undo step. It is also recorded as a step of the recipe `Agent session <date time>`, which starts from a base checkpoint.
3. **Watch it build.** Objects appear in the model tree as each step runs.
4. **Edit it in Model workflow.** The panel shows recipe → group → steps. Change a value and press Run. The rebuild happens on a branch document, and the original is left unchanged. Parametric objects, such as a box or a pad, can also be edited directly in the model tree.

Agent rules:

- **Group every part.** Pass `group` on each `session_execute`, and put the bodies in a tree folder with `CAD.GROUP.ASSIGN` (`group`, `objects`, optional `parent`, `label`). To make a body a unit that can be isolated, use `CAD.COMPONENT.CREATE` (`label`, `objects`). This files the bodies, and the operands they consume, in an `App::Part`.
- **Show, hide and isolate with `CAD.VISIBILITY.SET`** (`objects`, `visible`, `isolate`). Showing never shows a boolean's consumed operands. `isolate` hides every other body.
- **Colour with `CAD.APPEARANCE.SET`** (`objects`, `color` as `'#RRGGBB'` or `[r, g, b]`, `transparency` 0-100; with `faces=[...]` a `transparency` applies to those faces only, and a face entry may be `N:#RRGGBBTT`; a whole-body value covers every face). A folder or component colours every body below it. The colour is stored on the body, so it survives a headless save and shows when the GUI opens the file.
- **Tag parts for the BOM with `CAD.PART.METADATA.SET`** (`objects`, `part_number`, `revision`, `description`, `material`, `fidelity` as `DESIGNED_REFERENCE`/`SUPPLIER_VERIFIED`/`PACKAGING_ENVELOPE`, `mass_source`). An occurrence writes to the part it links, so every copy reports the same row. GUI: Assembly > Part Properties.
- **Export an assembly with `CAD.ASSEMBLY.EXPORT`** (`assembly`, `path` ending `.step`, `overwrite`). It writes the STEP plus `<stem>.assembly.json` (every occurrence and its world placement) and `<stem>.bom.csv` (one row per part with its quantity and metadata), and warns about rows with no part number. GUI: Assembly > Export STEP / BOM.
- **Save display states with `CAD.ASSEMBLY.CONFIG.SAVE`** (`assembly`, `name`, optional `description`, `visible` = the members to show with everything else in the assembly hidden (omit it to capture what is shown now), `placements=true` to also store positions, `metadata` = any JSON dict such as rotor axis/origin/sign records, `overwrite`). `CAD.ASSEMBLY.CONFIG.APPLY` (`assembly`, `name`) restores it; consumed boolean operands stay hidden, and joints are never edited or solved. `CAD.ASSEMBLY.CONFIG.LIST` reports them (artifact `assembly_configurations`, including each one's `metadata`); `CAD.ASSEMBLY.CONFIG.DELETE` (`assembly`, `name`) forgets one. They are stored on the assembly, so they survive save/reopen and undo. GUI: Assembly > Configurations.
- **Explode with `CAD.ASSEMBLY.EXPLODE`** (`assembly`, `name`, `moves` = `[{objects, offset: [x, y, z]}]` and/or `factor` (dimensionless Quantity, unit `ratio`) = radial spread about `center` (default: the members' common box centre) for `objects` (default: all), `apply`). It saves the exploded positions as a configuration without solving and, unless `apply=true`, leaves the model assembled. Applying any configuration without stored positions, or `CAD.ASSEMBLY.CONFIG.APPLY` with no `name`, puts every component back on its exact assembled placement. GUI: Assembly > Explode…
- **Delete bodies with `CAD.DELETE`** (`objects`). The operands the bodies were built from stay and are shown again; pass `operands=true` to delete the operands only those bodies use as well (the warning names them). It refuses while anything else links a target, and retires regions whose faces were all on the deleted bodies.
- **Close a window with `app_quit`** (`discard_unsaved=true`, optional `pid`, default the attached session's window). It closes every document in that FoamCAD window **without saving** (no Save prompt), then closes the window. Use it before a relaunch so no stale window is left behind. A call without `discard_unsaved=true` is refused with "Nothing was closed". The list of documents it reports leaves out ones that are saved and unchanged. It needs the window's app endpoint (Allow agent sessions automatically).
- **Take screenshots with `view_capture`** (`path` to an absolute `.png`, optional `view` preset, `width`, `height`, `fit`, and a section `clip` of `{point, normal}` in mm). It sets the window's camera and saves the image; it does not change the model. The result's `pick_space` `{width, height, origin, scale, note}` maps image pixels onto the view pixels `input_pointer` takes (subtract `origin`, divide by `scale`); `scale` is null when the image's aspect differs from the view's, and the note says which `width`/`height` match.
- **Reads wait for the window's own jobs.** `query` waits up to 30 s for background applies the window is still running, so it reads the model they leave. If work remains after that, the answer carries `pending_jobs`: it is the model before those jobs finish.
- **A Move or Pull that changes nothing is not an error.** It returns `ok=true`, status `COMMITTED`, a `no_change` artifact and no new revision (`after_revision` equals `before_revision`); it no longer comes back `ROLLED_BACK`. A Python error that escapes an operation handler comes back as `INTERNAL_FAILURE` with a plain message (the raw text is in `failure_detail["internal"]`), and refusal texts carry no leading operation id or bug number.
- **Quantity parameters take text with a unit.** `"40 mm"` and `{"value": 40, "unit": "mm"}` both work; a bare number is still refused.
- **Find faces with `reference_resolve`.** A face found this way is recorded as a query, and it is found again after an edit. A face named directly is marked as a **fixed reference**.
- **Give each step a `note`.** It becomes the step's label in the panel.
- **Workflow tools act on the window.** While attached, the `workflow_*` tools act on the window's document, and the `execution_*` tools are refused. `workflow_edit` opens a branch with its own `session_id`. The attached session stays on the original until the agent calls `session_attach` for the branch.
- **Outside changes start a new part.** If a person changes the model between agent steps, recording continues in a new recipe part, `… (part 2)`.

The preference **Allow agent sessions automatically** is on by default. With it off, nothing is published until **Start Agent Session** is clicked.

## Durable step mode and recovery

### Direct Pull result choices

`DIRECT.PULL.PLANAR` and `DIRECT.PULL.SKETCH_REGION` accept the optional
`result_policy`: `modify` (legacy behavior), `new_body`, `join`, `cut`, or
`new_component`. Join/Cut require an explicit `target_body` object reference.
`component_name` names the container for `new_component`. Distance still uses an
explicit quantity and sign controls the extrusion direction. New bodies preserve
the source; a cut with no intersection is refused. The explicit policies currently
require a planar bounded region and one resulting solid. Curved-face radius edits
retain their separate operation. Native Pull results retain editable Distance,
Source, face signatures, target and policy properties after save/reopen.

`workflow_examples` includes four `Direct Pull ...` recipes. Use the existing
preview, execution and retry APIs; there is no separate pointer-event API or
second geometry path. These are additive parameters in recipe schema version 1;
old recipes without them retain their old interpretation.

Move tools send `relative_rotation: true` with their optional rotation quantity
to mean "Rotate by" about the chosen parent-frame axis. `CAD.ASSEMBLY.PLACE`
and its Direct Move wrappers preserve legacy absolute rotation when the flag is
absent. Translation remains an explicit placement. The new component uses global
dependency links, so its source is not silently moved into the result container.

For workflows that must survive a lost response or server restart, use `execution_begin` after `workflow_put`, then call `execution_step` once per step. Supply a unique `request_id` and the last returned `revision` as `expected_revision`. The result is acknowledged only after the native model, execution cursor, output bindings and receipt have been written together and an atomic head manifest has been published. Retrying the same request and revision returns the original receipt. Reusing its ID with changed inputs is rejected.

`execution_status` returns the cursor and stop state. `execution_control` accepts `pause`, `continue` and `cancel`; these operate between commands. This owner-thread stdio host does not interrupt an in-flight kernel call. After restarting with the same checkpoint directory, call `execution_resume` before continuing. It verifies the durable file's digest and opens a separate editable branch. A failed checkpoint publication restores the last durable model rather than leaving the server eligible to retry against an unacknowledged in-memory edit. One MCP host may own a checkpoint directory at a time; its OS file lock is released if it exits or crashes.

`workflow_edit` versions a changed recipe and, for an already executed recipe, opens its original base checkpoint as a new branch. **Save changes** in the GUI uses this same operation. `workflow_suppress` removes a step in a new version; unresolved consumers are rejected, so retarget them explicitly first. Native model history is not rewritten. `workflow_export` includes native checkpoints, execution receipts and checksums; `workflow_open_bundle` verifies a bundle before opening it. `document_inspect` returns IDs, native dependency parents, validity, solid count and volume. `capabilities` reports registered operations and declared limitations. `workflow_examples` includes the four small examples and six qualification recipes.

The ordinary `workflow_run` remains a synchronous batch API. Use durable step mode when retry/resume is required. Keep this headless server's working document separate from an open GUI working file; bring a result into the GUI as a bundle/branch. No unrestricted Python or terminal tool is exposed.

## Automated qualification without desktop control

From the repository root:

```powershell
.\Run-FoamCAD-QA.ps1 -OutputDirectory D:\FoamCAD-QA\new-run -Models
```

Choose a new output directory. The command runs native and isolated offscreen Qt tests, then the six-model native repeatability and MCP campaigns. It does not control the desktop, create a CFD mesh or run a solver. The native campaign repeats B01–B03 ten times and B04–B06 three times. The MCP campaign retries every step and checks there are no duplicate history entries. Per-step checkpoints, transcripts, native files and STEP round-trip evidence are retained. The project-owned housing is an explicit B06 substitute for a licensed/imported pump asset. These cases cover selected geometry intents, not every possible variant of each tool or commercial-product parity.

Bundles contain `model.foamcad`, typed `workflow.json`, checkpoint models and a SHA-256 manifest. Preserve the bundle directory when sharing. Saved native files contain graph, journal and recipe versions; historical checkpoints are separate files included by Export. The audit tests verify model solids/volumes and save/reopen, not meshing or solving.

Protocol reference: https://modelcontextprotocol.io/specification/2025-06-18/basic/transports

## Tool reference

Sections per tool: what it does, then one example request and response (abridged where marked). Every result carries
the document `revision`; every mutating call takes `expected_revision` and answers a stale one with
`STALE_REVISION`.

### Tool index

Every tool the server advertises (BUG-3421), with its arguments (`?` = optional). The full schema of each is in the
server's `tools/list`; the operations a workflow step or `session_execute` runs are the `foamcad://operations/<ID>`
resources. A failing call answers with a top-level `code` (see Errors below); so does a `query` that is REFUSED
(`UNSUPPORTED_OPERATION` for an unknown or unavailable query, `MISSING_REFERENCE` when its subject or the document is
missing, `INVALID_INPUT` for a bad parameter) or FAILED (`INTERNAL_FAILURE`), beside its `refusal` block.

| Tool | What it does | Arguments |
|---|---|---|
| `capabilities` | Read registered operations and declared limitations; `compact`: only id, availability and a one-line summary per operation; `search`: only operations whose id, summary or everyday words hold all the given words (`house`, `hip roof`, `wind tunnel`) | `family`?, `automation_safe_only`?, `search`?, `compact`? |
| `workflow_suppress` | Suppress a recipe step | `name`, `step_id`, `expected_revision`, `expected_version`? |
| `document_inspect` | Inspect native geometry and dependencies | none |
| `workflow_export` | Export native model, recipe and checkpoint bundle | `directory` |
| `workflow_open_bundle` | Verify and open an editable bundle branch | `directory` |
| `workflow_edit` | Version a recipe and branch executed work before rebuilding | `name`, `steps`, `expected_revision`, `expected_version`? |
| `execution_begin` | Begin durable one-step execution | `name`, `expected_revision` |
| `execution_step` | Commit one step | `request_id`, `expected_revision` |
| `execution_status` | Read execution cursor, receipts and stop state | none |
| `execution_resume` | Resume the last durable model after a server restart | none |
| `execution_control` | Pause, continue or cancel between CAD steps | `action` |
| `workflow_examples` | Read editable example model recipes | none |
| `workflow_checkpoint` | Save a native editable model checkpoint | `label` |
| `workflow_restore` | Open a checkpoint as a separate editable document | `checkpoint_id` |
| `workflow_state` | Read model revision, saved recipes and operation history | none |
| `workflow_put` | Save or replace an editable versioned recipe (JobStep v1 steps; any registered cad/direct/prep/cfd/naming/param/publish operation) | `name`, `steps`, `expected_revision`, `expected_version`? |
| `workflow_run` | Execute a saved recipe through governed CAD commands | `name`, `expected_revision`, `undo_group`?, `dry_run`?, `values`?, `show_steps_seconds`? |
| `workflow_preview` | Execute dependent geometry steps in a disposable document | `name`, `expected_revision` |
| `reference_resolve` | Resolve a face/edge/vertex reference by query | `body`, `type`?, `near`?, `expected_revision`?, `surface`?, `normal`?, `radius`?, `min_area`?, `max_area`?, `curve`?, `min_length`?, `max_length`? |
| `query` | Answer a read-only QUERY.* read model (see the capabilities tool, family 'query') | `query_id`, `params`?, `as_of`? |
| `session_list` | List active live FoamCAD document sessions discoverable via IPC | none |
| `session_status` | Read active session ownership and connection status | none |
| `session_attach` | Attach to a live FoamCAD GUI session (see session_list); `pid` names the window when several have sessions | `session_id`, `pid`? |
| `session_detach` | Detach from the live GUI session | none |
| `app_quit` | Close a FoamCAD window and every document in it WITHOUT saving (unsaved changes are discarded; no Save prompt) | `discard_unsaved`, `pid`? |
| `document_create` | Create a new document in a FoamCAD window (`pid`, default the attached session's window) | `name`?, `pid`? |
| `document_open` | Open a saved .foamcad (or .FCStd) in a FoamCAD window (`pid`, default the attached session's window), or find it already open (an open document is brought to the front). When the window already holds other documents, `document_create` and `document_open` return a `shared_window` note | `path`, `pid`? |
| `document_list` | List the files `document_open` can open, newest first, as the File tab does. `scope`: `project` (models in the project's `design` folder), `all` (files used last, any folder), `samples`. Without it: the project's files when a project is known, else all. Each entry: path, name, changed, size, exists, open. Needs no attached document | `scope`?, `pid`? |
| `project_folder` | Tell which project a FoamCAD window uses and the folder its models are in; `path` moves the window's file dialogs and project list to another project (its `design` folder is made when missing). Needs no attached document | `path`?, `pid`? |
| `document_save` | Save an open document (default the attached one) | `document`?, `path`?, `pid`? |
| `document_close` | Close an open document (default the attached one) with no prompt | `document`?, `save`?, `discard_unsaved`?, `pid`? |
| `session_execute` | Run one governed operation in the attached live GUI document | `operation_id`, `params`?, `expected_revision`, `request_id`?, `mode`?, `note`?, `group`?, `wait`?, `show_steps_seconds`? |
| `session_job_status` | State (queued, running, cancelling, finished), outcome and timings of an operation running in a background worker, by job_id or request_id | `job_id`?, `request_id`? |
| `session_cancel` | Terminate the background worker of a running session_execute, by job_id or request_id | `job_id`?, `request_id`? |
| `view_capture` | Save a PNG of the attached live document's 3D view: camera `view` (default iso), fit to the visible bodies, optional section `clip` plane {point, normal} in mm that hides the side the normal points to | `path`, `target`?, `view`?, `width`?, `height`?, `fit`?, `background`?, `clip`?, `display`?, `zebra`?, `curvature`?, `direction`?, `up`?, `fit_target`?, `camera`?, `scale`?, `scale_bar`?, `save_camera`?, `setup`? |
| `view_set` | Set the attached live document's 3D camera (Display › Orient); `fit` frames the shapes that are shown | `projection`?, `camera`?, `align_to`?, `rotate`?, `fit`?, `objects`?, `region`?, `zoom`? |
| `view_style` | Set the attached live document's draw style (Display › Style), make objects translucent (Translucent) and/or give them random colours (Random Color); switch the shadows, shadow catcher and ambient occlusion of Display › Scene | `style`?, `translucent`?, `random_color`?, `objects`?, `shadows`?, `shadow_catcher`?, `ambient_occlusion`? |
| `view_overlay` | Show or hide 3D view overlays (Display › Show): the Draft grid, the axis cross, and per-object bounding boxes; and drawing sheets' Screen Mode | `grid`?, `axes`?, `bounding_box`?, `objects`?, `drawing_screen_mode`? |
| `view_regions` | Turn the region display modes on or off (Display › Region Display) | `color_by_region`?, `show_unassigned`?, `isolate_domain`?, `interface_xray`?, `restore`? |
| `view_section` | Section the 3D view with a clipping plane (Display › Section View, Sketch › View Section) | `enabled`, `point`?, `normal`?, `at`?, `offset`?, `flip`?, `cap`? |
| `view_focus` | Focus on faces (Display › Focus): show only the faces given and hide, outline or ghost every other face, as the Focus buttons do | `faces`?, `mode`?, `scope`?, `exit`? |
| `view_named` | Named views of the attached live document (Display › Named Views / Save View, Structure › Views) | `action`, `name`?, `new_name`? |
| `view_turntable` | Turntable capture (Display › Turntable): orbit the camera about the vertical axis through the point looked at and write one PNG per step, turntable_001.png..., into directory, then optionally an animated GIF or an MP4 (ffmpeg, encoded in the background) | `directory`, `frames`?, `degrees`?, `width`?, `height`?, `background`?, `video`?, `fps`? |
| `scene_set` | Scene settings of the attached live document (Display › Scene › Scene Settings): shadows, shadow catcher, ambient occlusion, navigation pause, turntable speed; one CAD.SCENE.SET (one undo step), or `reset` to the preference or factory defaults | `shadows`?, `shadow_darkness`?, `shadow_softness`?, `shadow_quality`?, `shadow_catcher`?, `ambient_occlusion`?, `ao_intensity`?, `ao_radius`?, `ao_quality`?, `while_navigating`?, `navigation_resume_delay`?, `turntable_period`?, `reset`? |
| `scene_light` | Scene lights (Display › Scene › Lights): add a Sun, Spot or Point light placed round the model, set or delete one, or add a Three-point / Studio rig for the current view; `from_view` places it for the camera; one CAD.SCENE.* step each | `action`, `light`?, `lights`?, `kind`?, `label`?, `on`?, `intensity`?, `color`?, `location`?, `target`?, `direction`?, `azimuth`?, `elevation`?, `cut_off_angle`?, `drop_off_rate`?, `cast_shadows`?, `show_manipulator`?, `rig`?, `from_view`?, `sun_preset`? (set: the light card's Morning / Noon / Evening) |
| `view_select` | Select in the attached live document as Select All (Ctrl+A, no datums), Select visible or Clear do, and/or set the selection filter of the status bar | `select`?, `filter`? |
| `input_pointer` | Simulated mouse input to the attached live FoamCAD window (Qt events, not the OS mouse; off unless FoamCAD and the server were started with FOAMCAD_MCP_INPUT=1) | `action`, `button`?, `modifiers`?, `point`?, `path`?, `steps`?, `delta`?, `widget`?, `item`?, `wait_ms`? |
| `input_keys` | Simulated key input to the attached live FoamCAD window (Qt events, not the OS keyboard; off unless enabled as input_pointer) | `keys`?, `text`?, `target`?, `widget`?, `wait_ms`? |
| `input_probe` | Read what is under a point of the attached live FoamCAD window, without input: for a 3D view `point` the object, sub-element (FaceN/EdgeN/VertexN) and 3D point picked there, and the view pixel | `point`?, `window_point`?, `widget`? |
| `ui_state` | Read the attached live FoamCAD window: active workbench, armed tool and edit mode, the open tool panel (or `panel`) with every field (objectName, label, kind, value, enabled, visible, and rect [x, y, w, h] in panel pixels: click it with input_pointer widget=<panel objectName>) and its `messages` (a refused value's note per field and the panel's status line: objectName, text), visible docks, open popup menus with their entries (text, enabled, checked), open dialogs (title, class, text, buttons; `blocked` when it is a human review), status-bar text, focus, undo/redo, active document, the 3D view size, and `handles`: every live in-canvas handle of the open tool (id, `option` = the panel field it drives, role linear/angle, value, `pixel` [x, y] in view pixels to press, `grabbable` = a press there takes it, `inside`, `edge_on`, and `drag_path`: an input_pointer drag path that grows the value; linear handles add `increase` (screen direction) and `pixels_per_mm`); `windows`: the main window's tabs (title, objectName, class, `front`), and `activate_window` brings one (a drawing page) to the front first | `panel`?, `activate_window`?, `screenshot`?, `screenshot_widget`? |
| `proposal_submit` | Propose a human_review_required operation (DIRECT.SECTION_EDIT, SEM.AUTO_GROUP) in the attached live GUI document | `operation_id`, `params`?, `expected_revision`, `rationale`? |
| `proposal_status` | State of one proposal (pending, confirming, committed, failed, rejected, stale) or, with no proposal_id, of every proposal in the attached session | `proposal_id`? |
| `geometry_export_step` | Export validated CAD solids to STEP with sidecar and manifest | `directory`, `objects`?, `filename`? |
| `model_rebuild` | Set parameter values (plain numbers in mm / deg), rebuild and check the model in one call, optionally exporting STL/STEP | `values`?, `expected_revision`, `export`?, `inspect`?, `checkpoint`?, `variants`?, `leave_at`?, `show_steps_seconds`? |
| `geometry_render_outline` | Read-only: render the built model's outline (silhouette) from calibrated pinhole cameras, headless | `objects`?, `cameras`, `output`?, `depth`?, `normals`?, `tessellation`?, `values`?, `directory`? |
| `param_slider` | The Parameters panel's sliders (PLAN-028): `list` each parameter's control (slider / spin box / none and why), range, step and stops; `begin` a live edit (PARAM.EDIT.BEGIN, returns `token`); `set` values (with `token` one coalesced tick, the model follows; without, one PARAM.REGENERATE = one undo step), snapped to the slider's stops unless `snap` false; `commit` = ONE undo step; `cancel` restores the values and the model, no step; `preview` (GUI) range preview through the background worker, a PNG per frame into `directory`, model and undo stack unchanged; `preview_status`, `preview_stop` (Esc) | `action`, `parameters`?, `label`?, `token`?, `values`?, `snap`?, `steps`?, `directory`?, `wait`?, `timeout_s`? |
| `scene_grid` | Dynamic grid (Display › Scene › Dynamic Grid): its fields, `fit` (Fit to model), `remove` (Remove grid, alone); one CAD.SCENE.GRID.SET (one undo step); also headless. Several grids (PLAN-028 PC): `add` makes another (fitted to the model), `grid` names the one to change or remove, `list` (alone) shows them; `placement` places a grid that does not follow the model | `size`?, `spacing`?, `color`?, `style`?, `dynamic`?, `z_offset`?, `center_on_scene`?, `ground_plane`?, `ground_color`?, `placement`?, `fit`?, `remove`?, `grid`?, `add`?, `list`? |
| `scene_preferences` | Scene preferences (Preferences › FoamCAD › Scene), GUI session only: `get`; `set` `values` (FloatingLightCard, ShowGizmos, GizmoSize S/M/L, SnapTarget, TextureTileSize, and the default scene by property name: ShadowDarkness ...); `use_current` (Use the current scene) and `factory` (Factory defaults) fill the default scene and save it; user preferences, no undo step | `action`, `values`? |
| `scene_gui` | GUI-only scene controls, GUI session only: `turntable_start` / `turntable_stop` / `turntable_status` (Turntable (live); nothing stored), `select_light` (its gizmo and floating light card show), `card_pin` / `card_unpin` (the card's Pin), `card_state` | `action`, `light`? |
| `scene_light_action` | A light's quick action, as the light card's and light panel's buttons: spot `aim_at_model` / `from_view`, sun `from_view` / `morning` / `noon` / `evening`, point `above_model` / `at_camera` (the view actions need a GUI session; the presets work headless), or a spot's `aim_azimuth` + `aim_elevation`; one CAD.SCENE.LIGHT.SET (one undo step) | `light`, `action`?, `aim_azimuth`?, `aim_elevation`? |
| `scene_light_card` | The light card, GUI session only: `open_panel` (double-click on the light's badge or All options: the light panel), `close` (the card's Close), `state` (what the card shows); no undo step | `action`, `light`? |
| `scene_populate` | The scene a new document starts with (Preferences › FoamCAD › New documents get a scene): the scene settings with shadows and AO on, the StartRig lights and the dynamic grid; one CAD.SCENE.ENSURE (one undo step) | `populate`?, `rig`?, `grid`?, `ground_plane`?, `grid_style`?, `switches`? |
| `appearance_view_style` | View style of bodies (Appearance: Shininess, Display mode, Lighting, Lines and points), with the form's colour swatches by number; one CAD.APPEARANCE.SET | `objects`, `shininess`?, `display_mode`?, `lighting`?, `draw_style`?, `point_color`?, `point_size`?, `color`?, `edge_color`?, `shape_preset`?, `line_preset`?, `point_preset`? |
| `scene_pb_preferences` | The new-document scene, panel and floating property view rows of Preferences › FoamCAD, GUI session only: `get`, `set` `values`, `factory` | `action`, `values`? |
| `scene_pb_gui` | GUI-only panel controls, GUI session only: the floating property view (`floating_on` / `floating_off` / `floating_mode` / `floating_state`), Scene Settings (`scene_panel_open` / `scene_panel_state` / `scene_panel_close`) and `import_reference` | `action`, `mode`? |
| `scene_textures` | Textures of the Appearance form (PLAN-028 PC): `list` the gallery (None, the generated pictures, Your texture folder's pictures by label); `apply` one to `objects` (a gallery name, a folder picture's label or an image path; `tile_size`, `rotation`, `fit`); `default_look` (a new body's colour, lines and points, no texture); one CAD.APPEARANCE.SET (one undo step) | `action`, `objects`?, `texture`?, `tile_size`?, `rotation`?, `fit`?, `folder`? |
| `scene_spacemouse` | SpaceMouse switches (PLAN-028 PC), GUI session only: `get`; `set` `values` (lock_rotation, lock_translation, lock_horizon, orbit_selection, center_selection, lock_pan, sketch_no_rotation: true / false), as Display › Orient › Lock SpaceMouse Rotation and its menu and the SpaceMouse preferences; device settings, no undo step | `action`, `values`? |
| `show_steps` | The person's settings for watching a connected program (GUI session only), see *Shown steps* below | `seconds`?, `follow`? |

### Shown steps and the view that follows (1.1.8)

In a FoamCAD window, *Show steps made by a connected program* (Preferences > FoamCAD, default 1 s, 0 = off) announces
each changing operation of an MCP client with its values, runs it, and outlines what it made for that long. A recipe
run (`workflow_run`), a rebuild and the children of a CAD.BATCH are shown one after another. Nothing is edited or
held: the window answers, and undo has only the model's own steps.

- `show_steps` reads and sets the person's settings: `seconds` (0 to 30) and `follow` (*Follow the agent*: the view
  brings in what a step made, unless the person has just moved the camera; on by default inside Erevnaa.AI).
- For one call without pauses pass `show_steps_seconds: 0` to `session_execute`, `workflow_run` or `model_rebuild`,
  or `"_meta": {"X-Show-Steps-Seconds": 0}` in that `tools/call`. The setting stays as it is.

### The person's own change comes first (1.1.8, inside Erevnaa.AI)

`agent-work.json`, beside the file named by `FOAMCAD_HOST_WINDOW_FILE`, says until when (`holds.foamcad`, milliseconds
since 1970) the person's own Assistant is changing FoamCAD. A call that changes something (the model, the view, a
setting, a document) is then not made. It answers `BUSY_DOCUMENT` as soon as the person is done, or after 20 s:

- "Not done: the person has just changed this program. ...": read the state again, then ask again if it is still right.
- "Not done: the person is changing this program now. ...": go on with other work and try again later.

Reads never wait, also when they are asked for while a change waits: `query`, `session_execute` with a `QUERY.*` id,
`view_capture`, `workflow_preview`, exports, status calls and `session_cancel`. `notifications/cancelled` ends a wait.
With `showSteps` false in that file (the person does not watch) shown steps take no time, unless the call sets its own
`show_steps_seconds`. Without the variable or the file nothing waits.

### PLAN-028 tools: param_slider, scene_grid, scene_preferences, scene_gui, scene_light_action, scene_light_card, scene_textures, scene_spacemouse

These come from modules listed in `foamcad/agent/tool_hooks.py` (`MODULES`); a module there adds tools with its own
`TOOLS` rows and `run(ctx, tool, args)`, without editing `mcp.py`, `session.py` or the GUI host. In an attached GUI
session a call runs in FoamCAD (session message `tool`): its commands as the agent on the document's owner thread,
its GUI-only actions through the GUI bridge (`Gui/agent_session.py` -> `Gui/agent_scene_tools.py`, `Gui/agent_scene_pa_tools.py`), which calls the
same code the GUI's button runs. Headless, the commands run on the server's own document and a GUI-only action is
refused with `UNSUPPORTED_OPERATION`.

A slider drag as one undo step:

```json
{"name": "param_slider", "arguments": {"action": "begin", "parameters": ["span"]}}
-> {"action": "begin", "token": "3f27...", "edit": {...}}
{"name": "param_slider", "arguments": {"action": "set", "token": "3f27...", "values": {"span": 25.3}}}
-> {"values": {"span": 25.4}, "accepted": true, "coalesced": true, "tick": {...}, "refused": null}
{"name": "param_slider", "arguments": {"action": "commit", "token": "3f27..."}}
-> {"message": "edit committed: 1 tick(s), 0 refused, one undo step", "committed": true}
```

`cancel` instead puts the values at `begin` and the model back and leaves no undo step. A refused tick (out of
range with `snap` false, a rebuild that fails) answers `accepted: false` with `refused` naming the last good value;
the edit stays open. `preview` with `wait` (default) returns when the range preview has run (`frames`, `saved`
PNG paths) or after `timeout_s`; the preview itself never changes the model or the undo stack.

### model_rebuild

Set parameter values, rebuild, check and (optionally) export in one call, on the open document, through the governed
operations (`PARAM.REGENERATE`, `DOC.EXPORT.STL`, `DOC.EXPORT.STEP`). Values are plain numbers in the parameter's
unit (mm, deg, mm^2, mm^3); a parameter may be named by its export name or display name. Values that did not change
are not written, so only the features that depend on a changed parameter recompute; `recomputed` is measured (the
objects the recompute ran), not predicted. `per_object` covers `export.objects`, else every top-level body (what an
export writes by default). No checkpoint is written unless `checkpoint: true` (one, after the call). Export files
are overwritten; `path` is absolute and its extension is set per format.

A build that does not rebuild is not a tool error: its block has `valid: false`, `failed_features` and an `error`
{code, message, operation, object}, and the Facade has rolled it back (same revision as before). Tool errors are for
the call itself: `STALE_REVISION`, or `INVALID_INPUT` for an unknown parameter or a malformed argument.

Batch: `variants: [{values}, ...]` builds each in turn as *start values + `values` + the variant's values*, so a
variant does not depend on the ones before it. Each returns the block below (plus `index`; export files get
`_v<index>`). A failed variant is rolled back and the batch goes on. Afterwards the document is left at variant
`leave_at`, or rebuilt at the start values (`left_at: "start"`; a new revision with the start geometry, reported
under `restore`). The batch result is `{revision, start_revision, variants: [...], left_at, valid (every variant
valid), timing {total_s, restore_s}}`.

`workflow_run` reports `timing` too: per step `seconds`, the Facade's phases (`handler_s`, `commit_s`, ...) and
`checkpoint_s` (the checkpoint written before the step); per run `total_s`, `steps_s`, `checkpoint_s`,
`final_checkpoint_s`, `record_s` and `call_s`.

Request (a 10-feature model; `hole_radius` drives Hole, which Cut1, Cut2 and Fuse2 depend on):

```json
{"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "model_rebuild", "arguments": {
  "values": {"hole_radius": 6.0}, "expected_revision": "rev_01M7J7N9Q1V4ZB3C0Y2Q6N8D4R",
  "export": {"format": "stl", "path": "D:/runs/part.stl"}}}}
```

Response (`structuredContent`; Plate, Boss, Fuse1, Slot, Rib and Pin were not recomputed):

```json
{"values": {"hole_radius": 6.0}, "committed": true, "recomputed": ["Hole", "Cut1", "Cut2", "Fuse2"],
 "revision": "rev_01M7J7NE1N0N0PVD60VPQ06TMG", "valid": true,
 "per_object": [
  {"name": "Fuse2", "label": "Fuse2", "valid": true, "closed": true, "solids": 1, "volume": 64290.265241,
   "bbox": {"xmin": 0.0, "ymin": 0.0, "zmin": 0.0, "xmax": 100.0, "ymax": 60.0, "zmax": 30.0,
            "lengths": [100.0, 60.0, 30.0]}},
  {"name": "Pin", "label": "Pin", "valid": true, "closed": true, "solids": 1, "volume": 848.230016,
   "bbox": {"xmin": 147.0, "ymin": -3.0, "zmin": 0.0, "xmax": 153.0, "ymax": 3.0, "zmax": 30.0,
            "lengths": [6.0, 6.0, 30.0]}}],
 "failed_features": [], "export_paths": {"stl": "D:/runs/part.stl"},
 "timing": {"set_s": 0.0526, "recompute_s": 0.0235, "inspect_s": 0.0099, "export_s": 0.0533, "total_s": 0.147}}
```

### geometry_render_outline

Read-only, headless: the built model's outline (silhouette) from one or more calibrated pinhole cameras, for
comparing the model with photos. It never changes the document; every camera result carries the `revision` it shows.

Camera convention: `x = K (R X + t)` with X in world mm. In the camera frame x points right, y down and the camera
looks along **+z** (a point is in front when its camera z is positive). Image pixels count from the top-left with
**y down**, and the centre of pixel (i, j) is at (u, v) = (i, j) (OpenCV), so `K = [[fx, s, cx], [0, fy, cy],
[0, 0, 1]]` with `cx = (width - 1) / 2` puts the axis at the image centre. `R` must be a rotation (orthonormal,
determinant +1). Triangles that cross the camera plane are not drawn.

Arguments: `cameras` (required, up to 32, each `{K, R, t, width, height}`, up to 8192 px a side); `objects` (default:
every visible top-level solid); `output` `mask` | `contours` | `both` (default `both`); `depth`, `normals`
(booleans); `tessellation` `{linear: mm, angular: radians}` (default linear = bounding-box diagonal / 2000, angular
0.1); `values` `{parameter: number}` in the parameter's unit (mm, deg); `directory` (absolute folder: files instead
of base64).

Per camera: `mask` (8-bit greyscale PNG, 255 on the model, base64 or `path`), `contours` (closed polylines in pixel
coordinates, traced at the 0.5 level between pixel centres; walking the points the model is on the right, so outer
outlines run clockwise on screen and `hole: true` marks a hole), `area_px` (mask pixels), `bbox_px` `[xmin, ymin,
xmax, ymax]` (inclusive mask pixels; null when nothing is seen), `depth` (camera z in mm, float32 row-major, NaN off
the model: `{unit, encoding: "float32le", shape, data}` or a `.npy` path), `normals` (unit normals in the camera
frame, turned toward the camera, shape `[height, width, 3]`), and `revision`. A mask pixel is set when the model
covers its centre.

The model is tessellated once per call for all cameras and the tessellation is cached per (document, revision,
objects, deflection, values), so later calls on the same revision only rasterise (`tessellation.cached`). With
`values`, the parameters are applied on a disposable hidden copy of the document (as `workflow_preview` stages a
recipe); the document and its revision are unchanged. An unknown object or parameter is `MISSING_REFERENCE`, a bad
camera `INVALID_INPUT`.

Request (the 100 x 60 x 40 mm box at the origin, one camera looking along +z from below; the real call had six):

```json
{"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "geometry_render_outline", "arguments": {
  "objects": ["Box"], "output": "both",
  "cameras": [{"K": [[1800.0, 0.0, 511.5], [0.0, 1800.0, 511.5], [0.0, 0.0, 1.0]],
               "R": [[-1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 1.0]], "t": [50.0, 30.0, 380.0],
               "width": 1024, "height": 1024}]}}}
```

Response (`structuredContent`, base64 abridged; the values are this camera's in the real six-camera call of
`Test/render_outline_mcp_check.py`, `timing` that whole call's; the analytic projection of the box is
u 274.66..748.34, v 369.39..653.61):

```json
{"revision": "rev_01M7J7QAC8HWQKTV5P25NGE4F4", "objects": ["Box"], "values": {},
 "tessellation": {"linear": 0.0616, "angular": 0.1, "triangles": 12, "cached": false},
 "convention": "x = K (R X + t), X world mm; camera looks along +z (x right, y down); pixel (i, j) centred at (u, v) = (i, j), image y down",
 "cameras": [{"camera": 0, "width": 1024, "height": 1024, "area_px": 134616, "bbox_px": [275, 370, 748, 653],
   "mask": {"format": "png", "encoding": "base64", "data": "iVBORw0KGgoAAAANSUhEUgAABAAAAAQACAAAAABa..."},
   "contours": [{"points": [[748.5, 653.0], [748.0, 653.5], [275.0, 653.5], [274.5, 653.0], [274.5, 370.0],
                            [275.0, 369.5], [748.0, 369.5], [748.5, 370.0]], "closed": true, "hole": false}],
   "revision": "rev_01M7J7QAC8HWQKTV5P25NGE4F4"}],
 "timing": {"tessellate_s": 0.0167, "render_s": 0.3712, "total_s": 0.3879}}
```

### Errors: the `error` block (workflow_run and every failing call)

Every failed workflow step, and every failing tool result, carries an `error` block that names the failing step and
feature, next to the fields that were already there (a step keeps `status`, `committed`, `error_code`, `message`; a
refused call keeps `structuredContent` `{code, message, retryable, details}`):

`{code, step_id, step_index, kind, object, inputs, parameters, message, kernel, hint}`

- `code`: one of the codes below, never empty. A recognised failure gets its domain code; otherwise the Facade's
  code, else `KERNEL_FAILURE` when the kernel gave a message, else `INVALID_GEOMETRY`.
- `step_id`: the recipe step's `step_id` (else its 1-based position); `step_index` is the 1-based position;
  `kind` is the operation (`CAD.LOFT`). For a refused call that is not about one recipe step (a stale revision, a
  bad argument) these are `null`; a recipe step that `workflow_put` refuses is named.
- `object`: the feature being built or changed (`Lft001`; for `PARAM.*` the parameter); `inputs`: the objects it
  consumes (sections, base, tool...); `parameters`: registered parameters bound to the feature or its inputs.
- `kernel`: the geometry kernel's own message when there is one; `hint`: what would build (for a fillet: the edges
  that fail and the radius the same selection builds at).

A failed run reports the steps after the failed one as `status: "skipped"` (message `not run: step <id> failed`);
the run result has `error` (the failed step's block) and `skipped` (their count). A stale `expected_revision` on
`workflow_run` or `workflow_put` is `STALE_REVISION`, with `details` `{expected_revision, current_revision}`
(`recipe_base_revision` too for a run).

CAD.LOFT checks its sections before the kernel is called, in a real run and in a dry run alike, and refuses: a
section of no size or with a zero-length edge (`LOFT_SECTION_DEGENERATE`), neighbouring sections at the same station
or listed out of order along the loft (`LOFT_STATION_SPACING`), open and closed sections mixed, or a point section
between others (`LOFT_SECTIONS_INCOMPATIBLE`), a closed section that crosses itself (`LOFT_SECTION_SELF_INTERSECTING`).
Neighbouring sections with different edge counts are not refused (the kernel lofts a rectangle into a triangle
correctly); the dry run reports them as `compatible: false`. A sketch line of zero length (what a corner radius of
half the side leaves between two arcs) is refused at its sketch step: `INVALID_INPUT`, with a hint.
Spacing is measured along the loft's path, off each section's own plane, so an elbow (sections that turn 90 deg or
more from one to the next) is not a spacing fault; sections side by side in one plane, or a path that turns back
through a section, are. A guided loft (`guides`) and CAD.SURFACE.NETWORK are checked the same way before the Gordon
surface is built: a section or guide of no size (`LOFT_SECTION_DEGENERATE`), one that crosses itself
(`LOFT_SECTION_SELF_INTERSECTING`), two sections or two guides that touch or cross each other
(`LOFT_STATION_SPACING`). A loft over sound sections that OpenCascade's wire compatibility step builds folded
through itself (polygon sections that turn about 70 deg or more per step) is built again with the step off, with a
warning; with `check_compatibility: true` it is refused as `LOFT_FAILED`, and `document_inspect` reports a loft
already folded in the document as `degenerate_loft` with that code.

`document_inspect` reports, per body, `failed_checks` (`[]` for a sound one) from `not_closed`, `self_intersecting`,
`zero_volume`, `tolerance_above_limit`, `invalid_topology` (refused for none of those), `recompute_failed` and
`degenerate_loft` (a loft or guided loft, however it was made, whose sections the loft pre-check refuses, and everything built on
it: `valid` is false and `loft_fault` gives `{loft, code, message, station}`; `model_rebuild` reports the same), and,
on an invalid feature, `invalid_since`: the earliest feature in its own dependency chain that is invalid (itself when
its inputs are sound; for a feature that was never rebuilt because an input failed, that input).

Codes (`foamcad/agent/errors.py` `DOMAIN_CODES`):

| code | meaning |
|---|---|
| `INVALID_INPUT` | A parameter is malformed, missing, of the wrong unit or refused by the operation |
| `UNSUPPORTED_OPERATION` | The operation is not registered, not allowed here, or outside FoamCAD's CAD scope |
| `AMBIGUOUS_REFERENCE` | A face/edge/body query matches more than one candidate |
| `MISSING_REFERENCE` | A named object, face, edge, parameter or step output does not exist |
| `STALE_REVISION` | expected_revision (or the recipe's workflow version) is not the document's current one |
| `INVALID_GEOMETRY` | The operation produced, or was refused for, invalid geometry (no more specific code applies) |
| `SEMANTIC_REVIEW_PENDING` | The command committed, but the revision has blocking semantic findings to review |
| `BUSY_DOCUMENT` | Another mutation is running on the document; retry |
| `CANCELLATION_REQUESTED` | Cancellation was requested; retry |
| `CANCELLATION_COMPLETE` | The operation was cancelled at a safe boundary; nothing was applied |
| `EXPORT_FAILURE` | An export, its validation or a document save failed |
| `INTERNAL_FAILURE` | An unexpected runtime failure |
| `LOFT_SECTIONS_INCOMPATIBLE` | Loft sections cannot be lofted together: open and closed sections mixed, or a point section between other sections |
| `LOFT_SECTION_DEGENERATE` | A loft section has a zero-length edge or no size (e.g. a corner radius of half the side leaves a zero-length straight edge) |
| `LOFT_SECTION_SELF_INTERSECTING` | A closed loft section crosses itself |
| `LOFT_STATION_SPACING` | Neighbouring loft sections lie at the same station or out of order (zero or negative spacing along the loft's path), or two curves of a guided loft touch or cross |
| `LOFT_FAILED` | The kernel could not build the loft from sections that passed the pre-checks, or built it folded through itself |
| `BOOLEAN_EMPTY_RESULT` | A fuse or common produced no solid; the operands do not overlap as expected |
| `BOOLEAN_REMOVES_BODY` | A cut removed the whole base body (the tool encloses it) |
| `BOOLEAN_VOLUME_LOSS` | A boolean result lost an operand's volume and could not be repaired |
| `FILLET_RADIUS_TOO_LARGE` | A fillet radius is too large for the selected edges and their faces |
| `CHAMFER_SIZE_TOO_LARGE` | A chamfer size is too large for the selected edges and their faces |
| `PARAM_OUT_OF_RANGE` | A parameter value is below its minimum or above its maximum |
| `KERNEL_FAILURE` | The geometry kernel refused the operation; `kernel` carries its message |
| `KERNEL_CRASH` | The kernel process of the headless MCP server crashed in this call and was restarted; the document is back at the state before the call (see `details`); retry |

Request (a recipe whose third loft section sits at the second one's station, then a fillet on the loft):

```json
{"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "workflow_run", "arguments": {
  "name": "bad", "expected_revision": "rev_01M7J8XYCF1A2ZD1WF0R649PSG"}}}
```

Response (`structuredContent`, abridged to the last three steps):

```json
{"ok": false, "skipped": 1,
 "error": {"code": "LOFT_STATION_SPACING", "step_id": "body", "step_index": 16, "kind": "CAD.LOFT", "object": "Body",
           "inputs": ["root", "mid", "tip"], "parameters": [],
           "message": "CAD.LOFT: sections mid and tip (stations 1 and 2) lie at the same station (spacing -3.85e-31 mm); the loft was not built",
           "kernel": null, "hint": "move one section along the loft, or drop it"},
 "steps": [
  {"index": 15, "step_id": "tip_l3", "kind": "CAD.SKETCH.GEOMETRY.CREATE", "object": "tip", "status": "COMMITTED",
   "committed": true, "error_code": "", "message": "committed"},
  {"index": 16, "step_id": "body", "kind": "CAD.LOFT", "object": "Body", "status": "ROLLED_BACK", "committed": false,
   "error_code": "INVALID_INPUT", "message": "CAD.LOFT: sections mid and tip ... the loft was not built",
   "error": {"code": "LOFT_STATION_SPACING", "step_id": "body", "...": "as above"}},
  {"index": 17, "step_id": "round", "kind": "CAD.FILLET", "object": null, "status": "skipped", "committed": false,
   "error_code": "", "message": "not run: step body failed"}]}
```

A stale revision (`isError: true`):

```json
{"code": "STALE_REVISION", "message": "Recipe base revision changed; explicitly update the recipe before running",
 "retryable": false, "details": {"expected_revision": "rev_stale", "current_revision": "rev_01M7J8XZETDDHKT6W2HXDC498B",
 "recipe_base_revision": "rev_01M7J8XYCF1A2ZD1WF0R649PSG"},
 "error": {"code": "STALE_REVISION", "step_id": null, "step_index": null, "kind": null, "object": null, "inputs": [],
           "parameters": [], "message": "Recipe base revision changed; explicitly update the recipe before running",
           "kernel": null, "hint": null}}
```

### workflow_run dry run (`dry_run: true`, `values`)

`workflow_run {name, expected_revision, dry_run: true, values?}` runs the saved recipe through the same operations
on a disposable hidden copy of the document (the `workflow_preview` path) and returns its verdict. The document, its
revision, undo stack, recipes and checkpoints are unchanged (`parent_unchanged: true`; `document_inspect` is the same
before and after). The CAD.LOFT pre-checks run in both, so a recipe that fails in the dry run fails at the same step,
with the same code, in the real build.

Result: `{dry_run: true, name, revision, parent_unchanged, would_build, steps, seconds, error?, values?,
not_evaluated?}`. Per step `{step_id, kind, object, status: "ok" | "failed" | "skipped", error?, seconds}`
(`seconds`: the step's wall time on the copy). `would_build` is true when every step built, false when one failed
(`error` is its block, the later steps are `skipped`), and null when the recipe holds a step the copy cannot run (an
export, a publish, a checkpoint...): that step and the ones after it are `skipped` with `not_evaluated: true`, and
`not_evaluated` lists their operations. The copy runs geometry, sketch, `CAD.BATCH` and in-document `PARAM.*`
operations.

Every CAD.LOFT step gets a `deviation` block: how far the built loft's side surface strays from the rule surface of
its sections (straight lines between neighbouring sections), measured on the built surface, with the end caps left
out:

`{max_mm, max_rel, per_span: [{from_station, to_station, max_mm}], sections: [{station, name, edges, closed,
self_intersecting, offset_mm}], compatible}`

`max_rel` is `max_mm` over the loft's bounding-box diagonal; `offset_mm` is each section's distance along the loft
from the first; `compatible` is false when neighbouring sections have different edge counts or start points turned
more than 30 degrees about their centres. A loft that was not built has the section report with `max_mm: null`. A
ruled loft, and a loft of two sections, lies on its rule surface (`max_mm` 0).

`values` `{parameter: value}` (a quantity for a dimensional parameter, as in a recipe step) is applied after the
recipe's steps, as one `PARAM.REGENERATE` on the copy reported as step `values`: the verdict is the recipe's model
at those values, what `model_rebuild` would build. A value out of range fails that step with `PARAM_OUT_OF_RANGE`,
an unknown parameter with `MISSING_REFERENCE`. `values` without `dry_run` is refused (`INVALID_INPUT`). Measured
headless: a 5-station loft recipe dry-runs in about 0.3 s (`Test/plan022_r1_dry_run_check.py`).

Request:

```json
{"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "workflow_run", "arguments": {
  "name": "taper", "expected_revision": "rev_01M7J8XYCF1A2ZD1WF0R649PSG", "dry_run": true}}}
```

Response (`structuredContent`; the twelve sketch-line steps abridged to one):

```json
{"dry_run": true, "name": "taper", "revision": "rev_01M7J8XYCF1A2ZD1WF0R649PSG", "parent_unchanged": true,
 "would_build": true, "seconds": 0.591,
 "steps": [
  {"step_id": "root", "kind": "CAD.SKETCH.CREATE", "object": "root", "status": "ok", "seconds": 0.3334},
  {"step_id": "root_l0", "kind": "CAD.SKETCH.GEOMETRY.CREATE", "object": "root", "status": "ok", "seconds": 0.0017},
  {"step_id": "mid", "kind": "CAD.SKETCH.CREATE", "object": "mid", "status": "ok", "seconds": 0.0038},
  {"step_id": "tip", "kind": "CAD.SKETCH.CREATE", "object": "tip", "status": "ok", "seconds": 0.0019},
  {"step_id": "body", "kind": "CAD.LOFT", "object": "Body", "status": "ok", "seconds": 0.0234,
   "deviation": {"max_mm": 0.634597, "max_rel": 0.00647683,
     "per_span": [{"from_station": 0, "to_station": 1, "max_mm": 0.634597},
                  {"from_station": 1, "to_station": 2, "max_mm": 0.610686}],
     "sections": [{"station": 0, "name": "root", "edges": 4, "closed": true, "self_intersecting": false, "offset_mm": 0.0},
                  {"station": 1, "name": "mid", "edges": 4, "closed": true, "self_intersecting": false, "offset_mm": 40.0},
                  {"station": 2, "name": "tip", "edges": 4, "closed": true, "self_intersecting": false, "offset_mm": 80.0}],
     "compatible": true}}]}
```

### GUI input: input_pointer, input_keys, input_probe, ui_state

Drive and read an attached live FoamCAD window the way a person does, for GUI audits (PLAN-023A). Events are
simulated Qt events sent to FoamCAD's own widgets (mouse events for the 3D view go to its viewport, as Coin expects),
not operating-system input: the desktop cursor and keyboard focus are untouched, and other windows are unaffected.
Native OS dialogs (file Open/Save, the system colour picker) are separate processes' windows and cannot be reached.
In a window started with input enabled, FoamCAD's own file dialogs (Import DXF, Mesh to Solid, assembly and CSV
export, every Browse button) are Qt dialogs instead (objectName `FoamCADFileDialog`): type a full path into its
`fileNameEdit` and press Enter, or Esc to cancel. The selection minibar appears at the point of the last simulated
pointer event while the real cursor has not moved since.

**Off by default.** Both the FoamCAD window and the MCP server must be started with `FOAMCAD_MCP_INPUT=1`;
`Launch-FoamCAD-MCP.ps1 -Gui -AllowInput` sets it for the server and for a FoamCAD it starts (a window already
running keeps the setting it started with). Otherwise the tools are listed but every call fails with
`UNSUPPORTED_OPERATION` and `details: {"reason": "input_disabled", "where": ...}`; `capabilities` reports
`input_tools: {"enabled", "server", "window"}`.

**Refused targets.** Controls where a person approves or reviews: the Agent Proposals panel, the named-region review
decisions (Accept all, Accept/Reject Mapping, the reviewer note, the row menu's Accept/Reject mapping) and the
agent-access preference. Pointer and key events aimed at them, or sent while such a dialog is the active modal window,
fail with `details.reason: "blocked_target"`; `ui_state` still reports them (`blocked`). Targets outside an open modal
dialog fail with `reason: "outside_modal"`.

- `input_pointer` — `action` move | click | double_click | press | release | drag | scroll; `button` left | right |
  middle; `modifiers` [ctrl, shift, alt]. Target: 3D view `point` [x, y] (view pixels, origin top-left) or [x, y, z]
  (mm, projected), or `widget` (objectName) with optional `point` inside it or `item` (row, menu entry, tab or button
  text); `item` alone picks from the open popup. `drag` takes `path` (2–50 points) and `steps`; `scroll` takes `delta`
  notches. press/release alone hold a button across calls. An `item` matching several distinct buttons is refused
  (`AMBIGUOUS_REFERENCE`, each named: click one by `widget`=<its objectName>, BUG-4240). The reply's `pressed.at` is
  in the frame of `point` and `path` (the named `widget`, or view pixels), so a drag aimed from a click's reply lands
  where it clicked; `pressed.receiver_at` is in the widget that took the press (a tree's viewport) (BUG-4426;
  `pressed.widget_at`, BUG-4211, is the same as `at`). While the session document's drawing page is the tab in front
  (`ui_state` `activate_window`), an [x, y] `point` is in that sheet's pixels (`windows[].view_size`) and goes to the
  sheet, so a scroll zooms the sheet and the tab stays; the reply's `drawing_page` names it (BUG-4425). An [x, y, z]
  point, or `ui_state` `activate_window` of the 3D view's tab, targets the 3D view. A drag in an item view (the Structure tree) is delivered as drag-and-drop events,
  never the system drag loop: `drag_and_drop` names the view, `dropped` says the drop was delivered where the view
  accepted it (`drop_accepted` is the event's own flag; whether the model changed shows in the undo history) (BUG-4211).
  **Modal dialogs** (BUG-4429; Preferences, `Gui__Dialog__DlgPreferences`): `item` alone picks a control of the open
  modal dialog when no menu is open: a page in the Preferences page tree (`item: "FoamCAD"`; a group shows its first
  page), a check box or button by its text (`item: "Save recovery copies"`, `item: "OK"`), or a field by the label
  beside it (`item: "Recovery interval (minutes)"`). `widget` (a control's objectName) without `point` clicks the part
  that takes the click (a check box's box and text, not the middle of its form row). A control of the modal named
  either way is scrolled into view first, as a person scrolls a long page. A bare `point` is refused while a modal
  dialog is open (`outside_modal`, with `dialog_objectName`); `widget: <the dialog's objectName>` with `point` takes
  the dialog's own pixels (`ui_state` `modal.fields[].rect`).
- `input_keys` — `text` typed first, then `keys` chords (`Escape`, `Enter`, `Shift+Tab`, `Ctrl+Z`, `A`); to the
  focused widget (an open menu or dialog first), `target: "view"`, `target: "modal"` (the open modal dialog's focused
  control; refused with `reason: "no_modal"` when none is open, so keys meant for a dialog never reach the main
  window, BUG-4429), or a `widget`. Shortcuts fire as for real keys.
- `input_probe` — `point` (3D view): object, `sub_element` (FaceN/EdgeN/VertexN) and 3D point picked, and
  `handle`: the id of the open tool's handle a press there would take (else null);
  `blocked_by` (BUG-4337): a dragger in front that a click takes instead (`name` `section_plane` for the Section
  View jack, else the dragger class), or a light gizmo's badge or grip (BUG-4421: `name` `light_gizmo`, `light`,
  `handle`); then `hit` is null and the object seen through it is in `behind`;
  in sketch edit (BUG-4338) `hit` names the sketch element a click takes, as the Sketcher's selection does
  (`EdgeN`, `VertexN`, `ExternalEdgeN`, `ConstraintN`, `RootPoint`, `H_Axis`/`V_Axis`), with `hit.sketch_edit`
  (`kind`, and a `note` when the node under the point is one the probe cannot name);
  `window_point`: the widget there; `widget`: its class, text and geometry. Always the preselection and selection.
- `ui_state` — workbench, `active_tool` (armed tool / edit mode / task dialog), the open tool panel (or `panel`; `options_title` is its title) with every field
  (objectName, label, kind, value, enabled, visible, `rect` in panel pixels, and the tool's field name), docks, open
  menus (entries with enabled/checked), dialogs (title, class, text, buttons), `modal` (BUG-4429: the open modal
  dialog or null: objectName, title, `window_rect` in main-window pixels (the frame of a window screenshot and of
  input_probe `window_point`), `global_rect`, buttons, every field shown with `rect` in the dialog's own pixels as
  its `frame` says and `in_view`, and for Preferences `pages`: each group's pages and the `current` [group, page]),
  status bar, focus, undo/redo, active document, 3D view size and camera; `screenshot` (absolute `.png`) of the window as seen, or of `screenshot_widget`.
  `windows` lists the main window's tabs (3D views, drawing pages: title, objectName, class, `front`);
  `activate_window` (a title or objectName from that list) brings that tab to the front before the read, as clicking
  it does (BUG-4336: the way to raise a drawing page so its sheet can be picked).
  `handles` lists the open tool's live in-canvas handles (PLAN-024 W7-X1), one row each: `id` (the option, `_other`
  for the far side of a two-sided size, `rotation_X|Y|Z` for a Move ring), `option` (the panel field it drives),
  `role` linear | angle, `value`, `unit`, `pixel` [x, y] (view pixels: press here), `grabbable` (a pick test as the
  viewer makes it: a press at `pixel` takes this handle), `inside`, `edge_on` (it points at the camera; turn the view
  first), `drag_path` (pass it to `input_pointer action=drag path=...`; it grows the value), and for linear handles
  `increase` (unit screen direction) and `pixels_per_mm`. A Pull/Fillet/Shell/Revolve size handle drives one field at
  a time: the panel's `FoamCADHandleChooser` combo moves it to another dimension. A drag updates the panel field
  and the canvas label (`canvas_label`) live; the release applies it in one undo step as leaving the tool does (a
  Done-only tool keeps the dragged value pending).

Pointer and key events are delivered after the call has left FoamCAD's request handling; the call waits up to
`wait_ms` (default 2000) for them. An event that opens a menu or a modal dialog returns `completed: false` with
`popup` / `modal` named; answer it with the next call. Open a menu with a short `wait_ms` (300) and pick its entry
in the very next call: a Qt menu closes on any real click on the desktop and whenever another window (another
FoamCAD, a console) takes the foreground; `item` alone then fails with `MISSING_REFERENCE`, or a click on a menu entry
reports `triggered: false`, and the menu must be opened again. A menu the tools open appears at the point they clicked, not at
the desktop cursor, and ignores the real mouse, so a person's click elsewhere never picks one of its entries. The tools make no revision of their own; what a driven tool
commits is its own GUI undo step. Each call is an `INPUT` session event.

Request and response (illustrative, not captured from a run):

```json
{"name": "input_pointer", "arguments": {"action": "click", "point": [20, 10, 10]}}
{"action": "click", "receiver": {"objectName": "", "class": "QWidget", "text": ""}, "view": true,
 "view_pixels": [[412.3, 288.1]], "completed": true, "events_sent": 5, "events": 5, "error": null, "note": null,
 "popup": null, "modal": null, "focus": {"objectName": "", "class": "...", "text": ""}, "tool": "input_pointer"}
```

## Crash isolation

The launcher's headless server (no `-Gui`) is two processes: the one the MCP client talks to
(`Host/mcp_supervisor.py`) passes every protocol line to and from a child that holds the CAD kernel. Tools, results
and errors are the same as from the server alone; a `session_status` round trip costs about 0.1 ms more.

A native kernel crash in a tool call ends the child only. The call is answered with `isError: true` and

```json
{"code": "KERNEL_CRASH", "retryable": true,
 "message": "The FoamCAD kernel process ended with exit code 0x00000003 in tool workflow_run, step loft (CAD.LOFT, object Hull). It was restarted and document 'AgentModel' is back at revision rev_01M7..., its state after the last answered call; what this call had done is lost",
 "details": {"exit_code": 3, "tool": "workflow_run", "restarted": true,
             "restored": {"document": "AgentModel", "revision": "rev_01M7...", "from": "recovery point"},
             "lost": "the changes of this call", "live_session_dropped": false},
 "error": {"code": "KERNEL_CRASH", "step_id": "loft", "step_index": 2, "kind": "CAD.LOFT", "object": "Hull",
           "inputs": [], "parameters": [], "message": "...", "kernel": "process exit code 0x00000003", "hint": "..."}}
```

- `error.step_id`, `step_index`, `kind` and `object` name the recipe step that was running (`workflow_run`, dry run
  and preview included, `execution_step`); they are `null` for a call that runs no recipe step (`model_rebuild`).
- By the time the error arrives a new kernel process is serving. The document, its revision, recipes, history and
  execution state are those after the last answered call: the server saves a recovery point (a native copy in a
  temporary folder, removed when the server ends) after the first tool call and after every call that changed the
  document, before it answers. Nothing an answered call did is lost. What the crashed call had done is lost, also
  the steps of a `workflow_run` that had finished before the crashing one; checkpoints it wrote stay in the
  checkpoint folder. On a small model the recovery point adds about 15 ms to a call that changes the document.
- `retryable` means the server is ready again, and calls queued behind the crashed one are run. The same step with
  the same inputs will most likely crash again: change its inputs.
- `restarted: false` (and `restored: null`) means the new kernel process did not start; the next call tries again.
- A live session attached from a headless server with `session_attach` is not attached again
  (`live_session_dropped: true`): call `session_attach` again. A server started with `-Gui` is not supervised: it
  holds no kernel, the operations run in the FoamCAD window.
- A crash outside `tools/call` (e.g. `resources/read`) is the JSON-RPC error -32603 with the same object in `data`.
