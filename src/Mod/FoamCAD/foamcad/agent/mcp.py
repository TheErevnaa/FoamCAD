# SPDX-License-Identifier: LGPL-2.1-or-later
"""MCP 2025-06-18 newline-delimited stdio adapter, no Python execution tool.

Embed ``serve(WorkflowService(facade))`` on the CAD owner thread. Protocol
stdout is reserved; operation diagnostics go to stderr.
"""
import contextlib
import json
import math
import os
import queue
import sys
import threading
import time

from . import show_steps, tool_hooks
from .input_tools import INPUT_TOOLS, TOOLS as _INPUT_TOOLS
from .view_tools import TOOLS as _VIEW_TOOLS, VIEW_TOOLS
from .capture_headless import HEADLESS_SCENE_TOOLS

#: JobStep v1 (`JobStep.to_dict`); per-op parameters are the
#: `foamcad://operations/<ID>` resources.
STEP_SCHEMA = {"type": "object", "required": ["command_id", "schema_version", "params"], "properties": {
    "command_id": {"type": "string"}, "schema_version": {"const": 1}, "params": {"type": "object"},
    "step_id": {"type": "string"}, "note": {"type": "string"}, "confirmed": {"type": "boolean"},
    # BUG-2821 (lane 4-H): every key WorkflowService accepts is advertised (workflow.STEP_KEYS); others are refused
    "group": {"type": "string"}, "fixed_reference": {"type": "boolean"}}}
_STEPS = {"type": "array", "items": STEP_SCHEMA}
#: BUG-2909: optimistic lock on the recipe store (workflow_state's workflow_version); a stale one is STALE_REVISION.
_VERSION = {"type": "integer", "description": "workflow_version read from workflow_state; refused with STALE_REVISION "
                                             "if the saved recipes changed since"}

#: Camera presets for `view_capture`; "current" keeps the user's camera.
_VIEWS = ("iso", "front", "back", "top", "bottom", "left", "right", "current")

#: SM-34 `view_capture` display -> stock Std_DrawStyle override mode; "current"
#: leaves the user's draw style alone; "transparent" is "Flat Lines" with the
#: visible objects made see-through for the capture.
DISPLAY_MODES = {"current": None, "shaded": "Flat Lines", "shaded_no_edges": "Shaded", "no_shading": "No Shading",
                 "wireframe": "Wireframe", "hidden_line": "Hidden Line", "points": "Point", "transparent": "Flat Lines",
                 # SM-31: shaded without edges, under reflection / isophote stripes (`zebra` options).
                 "zebra": "Shaded",
                 # SM-32: shaded with edges, coloured by curvature, optional combs (`curvature` options).
                 "curvature": "Flat Lines"}

#: Accepted names with no stock upstream 1.1 view mechanism for B-rep shapes yet.
_PLANNED_DISPLAY: dict[str, str] = {}

#: Longest named document camera (`camera`, `save_camera`).
_CAMERA_NAME_MAX = 60  # the document camera store's limit (camera_ops.MAX_NAME): save_camera writes there

#: (name, description, properties[, required]); without `required` every
#: property is required.
TOOLS = [
    ("capabilities", "Read registered operations, declared limitations and the installed add-ons with their state; per-op parameters are the foamcad://operations/<ID> resources",
     {"family": {"type": "string"}, "automation_safe_only": {"type": "boolean"},
      "search": {"type": "string", "description": "only operations whose id, summary or everyday words hold all "
                                                  "these words, e.g. 'hip roof', 'house', 'wind tunnel'"},
      "compact": {"type": "boolean", "description": "BUG-3540: only id, availability and a one-line summary per op"}},
     ()),
    ("workflow_suppress", "Suppress a recipe step; unresolved dependents are rejected", {"name": {"type": "string"}, "step_id": {"type": "string"}, "expected_revision": {"type": "string"},
      "expected_version": _VERSION}, ("name", "step_id", "expected_revision")),
    ("document_inspect", "Inspect native geometry and dependencies; geometry.bbox is the loose BoundBox (encloses, "
     "may be large on splines), geometry.bbox_tight the tight optimal box", {}),
    ("workflow_export", "Export native model, recipe and checkpoint bundle", {"directory": {"type": "string"}}),
    ("workflow_open_bundle", "Verify and open an editable bundle branch", {"directory": {"type": "string"}}),
    ("workflow_edit", "Version a recipe and branch executed work before rebuilding", {"name": {"type": "string"}, "steps": _STEPS, "expected_revision": {"type": "string"},
      "expected_version": _VERSION}, ("name", "steps", "expected_revision")),
    ("execution_begin", "Begin durable one-step execution", {"name": {"type": "string"}, "expected_revision": {"type": "string"}}),
    ("execution_step", "Commit one step; retries return the durable receipt", {"request_id": {"type": "string"}, "expected_revision": {"type": "string"}}),
    ("execution_status", "Read execution cursor, receipts and stop state", {}),
    ("execution_resume", "Resume the last durable model after a server restart", {}),
    ("execution_control", "Pause, continue or cancel between CAD steps", {"action": {"type": "string", "enum": ["pause", "continue", "cancel"]}}),
    ("workflow_examples", "Read editable example model recipes", {}),
    ("workflow_checkpoint", "Save a native editable model checkpoint", {"label": {"type": "string"}}),
    ("workflow_restore", "Open a checkpoint as a separate editable document", {"checkpoint_id": {"type": "string"}}),
    ("workflow_state", "Read model revision, saved recipes and operation history", {}),
    ("workflow_put", "Save or replace an editable versioned recipe (JobStep v1 steps; any registered cad/direct/prep/cfd/naming/param/publish operation)", {"name": {"type": "string"}, "steps": _STEPS, "expected_revision": {"type": "string"},
      "expected_version": _VERSION}, ("name", "steps", "expected_revision")),
    ("workflow_run", "Execute a saved recipe through governed CAD commands. undo_group=true makes the whole run ONE undo step and all-or-nothing. "
     "A failed step carries an `error` block {code, step_id, step_index, kind, object, inputs, parameters, message, kernel, hint}; "
     "later steps are reported skipped. dry_run=true evaluates the recipe on a disposable copy (document, revision and "
     "checkpoints unchanged): per step {step_id, kind, object, status ok|failed|skipped, error?, seconds}, would_build, "
     "and a `deviation` block per loft step; values={parameter: number} checks it at other parameter values",
     {"name": {"type": "string"}, "expected_revision": {"type": "string"}, "undo_group": {"type": "boolean"},
      "dry_run": {"type": "boolean"}, "values": {"type": "object"}, show_steps.ARGUMENT: show_steps.SCHEMA},
     ("name", "expected_revision")),
    ("workflow_preview", "Execute dependent geometry steps in a disposable document", {"name": {"type": "string"}, "expected_revision": {"type": "string"}}),
    ("reference_resolve", "Resolve a face/edge/vertex reference by query; ambiguity is refused. body is an object, "
     "an assembly member path (Asm.Sub.Part) or a drawing view (its edges/vertices, numbered from 0 as on the sheet)",
     {"body": {"type": "string"}, "type": {"type": "string", "enum": ["face", "edge", "vertex"]},
      "near": {"type": "array", "items": {"type": "number"}}, "expected_revision": {"type": "string"},
      "surface": {"type": "string"}, "normal": {"type": ["string", "array"]}, "radius": {"type": "number"},
      "min_area": {"type": "number"}, "max_area": {"type": "number"}, "curve": {"type": "string"},
      "min_length": {"type": "number"}, "max_length": {"type": "number"}}, ("body",)),
    ("query", "Answer a read-only QUERY.* read model (see the capabilities tool, family 'query')",
     {"query_id": {"type": "string"}, "params": {"type": "object"}, "as_of": {"type": "string"}}, ("query_id",)),
    ("session_list", "List active live FoamCAD document sessions discoverable via IPC", {}),
    ("session_status", "Read active session ownership and connection status", {}),
    ("session_attach", "Attach to a live FoamCAD GUI session (see session_list); session_execute, document_inspect "
     "and reference_resolve then act on that open document. `pid` names the session's FoamCAD window; it is needed "
     "when several FoamCAD windows have live sessions and this server is not bound to one (FOAMCAD_MCP_BIND_PID)",
     {"session_id": {"type": "string"}, "pid": {"type": "integer"}}, ("session_id",)),
    ("session_detach", "Detach from the live GUI session", {}),
    ("app_quit", "Close a FoamCAD window and every document in it WITHOUT saving (unsaved changes are discarded; "
     "no Save prompt). `pid` names the window (see session_list); default is the attached session's window",
     {"discard_unsaved": {"type": "boolean", "description": "Must be true: confirms unsaved changes are thrown away"},
      "pid": {"type": "integer"}}, ("discard_unsaved",)),
    ("document_create", "Create a new document in a FoamCAD window (`pid`, default the attached session's window); "
     "`name` names it. Returns its live session_id to session_attach",
     {"name": {"type": "string"}, "pid": {"type": "integer"}}, ()),
    ("document_open", "Open a saved .foamcad (or .FCStd) in a FoamCAD window (`pid`, default the attached session's window), or "
     "find it already open. Returns its live session_id to session_attach",
     {"path": {"type": "string"}, "pid": {"type": "integer"}}, ("path",)),
    ("document_list", "List the FoamCAD files that can be opened with document_open, newest first, as the File tab "
     "does: `scope` \"project\" (the models in the project's design folder), \"all\" (the files used last, from any "
     "folder, also other projects) or \"samples\". Without `scope`: the project's files when a project is known, else "
     "all. Each has path, name, opened_with (document_open, or the import operation for a STEP sample), changed, "
     "size, exists and open (now). Needs no attached document",
     {"scope": {"type": "string", "enum": ["project", "all", "samples"]}, "pid": {"type": "integer"}}, ()),
    ("project_folder", "Tell which project a FoamCAD window uses and the folder its models are in; with `path` (a "
     "project's folder) the window's file dialogs and project list move to that project. Needs no attached document",
     {"path": {"type": "string"}, "pid": {"type": "integer"}}, ()),
    ("document_save", "Save an open document (default the attached one, else the window's active one); `path` (absolute .foamcad) saves it there",
     {"document": {"type": "string"}, "path": {"type": "string"}, "pid": {"type": "integer"}}, ()),
    ("document_close", "Close an open document (default the attached one, else the window's active one) with no "
     "prompt. A document that was "
     "saved and has no change since closes as it is; otherwise say save=true to save it first or "
     "discard_unsaved=true to throw unsaved changes away",
     {"document": {"type": "string"}, "save": {"type": "boolean"}, "discard_unsaved": {"type": "boolean"},
      "pid": {"type": "integer"}}, ()),
    ("session_execute", "Run one governed operation in the attached live GUI document; it joins that document's "
     "journal and undo history. Parameters are the foamcad://operations/<ID> resource's, values in the workflow codec; "
     "a length or angle may also be text with its unit (\"12 mm\", \"30 deg\"), also inside point lists, but a bare "
     "number is refused (Contract A.3, BUG-3535). The view_* tools' pixel sizes are plain numbers",
     {"operation_id": {"type": "string"}, "params": {"type": "object"}, "expected_revision": {"type": "string"},
      "request_id": {"type": "string", "description": "Receipt id; also what notifications/cancelled stops "
                     "(a running CAD.BATCH stops between children and rolls back)"},
      "mode": {"type": "string", "enum": ["execute", "dry_run", "preview_only"]},
      "note": {"type": "string", "description": "Label for the recorded recipe step"},
      "group": {"type": "string", "description": "Named part of the model the step belongs to, e.g. Walls"},
      "wait": {"type": "boolean", "description": "Default true: an operation FoamCAD computes in a background worker "
               "(CAD.BOOLEAN.CUT/FUSE/COMMON, CAD.BATCH of them) is waited for here and answers like any other. "
               "false answers at once with status PENDING and the job id (artifacts[0].payload.job_id); poll "
               "session_job_status, stop it with session_cancel. Retrying the same request_id joins the running job"},
      show_steps.ARGUMENT: show_steps.SCHEMA},
     ("operation_id", "expected_revision")),
    ("session_job_status", "State (queued, running, cancelling, finished), outcome and timings of an operation running "
     "in a background worker, by job_id or request_id; a finished one carries the request's final response. With "
     "neither id, lists this session's running and recent jobs", {"job_id": {"type": "string"}, "request_id": {"type": "string"}}, ()),
    ("session_cancel", "Terminate the background worker of a running session_execute, by job_id or request_id; "
     "nothing is applied and the request answers CANCELLATION_COMPLETE. A finished job is reported unchanged "
     "(undo is a separate step)", {"job_id": {"type": "string"}, "request_id": {"type": "string"}}, ()),
    ("view_capture", "Save a PNG of the attached live document's 3D view: camera `view` (default iso), fit to the "
     "visible bodies, optional section `clip` plane {point, normal} in mm that hides the side the normal points to. "
     "target=window grabs the whole FoamCAD window (tree, panels, ribbon) as the user sees it (camera default current, "
     "no fit; width/height are the window's) with the tool's in-canvas boxes and labels, open menus, popups and "
     "dialogs on top; target=view renders the scene alone, without them (ui_state `pill` gives the value pill's "
     "place; the reply's popups_left_out names visible popups it does not show). The user's camera, draw style and transparency are restored afterwards. "
     "The reply's pick_space maps image pixels onto input_pointer's view pixels (origin, scale)",
     {"path": {"type": "string"}, "target": {"type": "string", "enum": ["view", "window"]},
      "view": {"type": "string", "enum": [*_VIEWS]},
      "width": {"type": "integer", "description": "Image width 16..16384 px (default 1280), as Capture Image; "
                                                 "a plain number: pixels are the exception to Contract A.3 (BUG-3535)"},
      "height": {"type": "integer", "description": "Image height 16..16384 px (default 960)"},
      "fit": {"type": "boolean"},
      "background": {"type": "string", "enum": ["current", "white", "black", "transparent"],
                     "description": "Image background, as Capture Image offers (default current: the view's "
                                    "own); transparent writes an alpha channel. Not with target=window"},
      "clip": {"type": "object"},
      "display": {"type": "string", "enum": [*DISPLAY_MODES, *_PLANNED_DISPLAY],
                  "description": "Draw style for the capture: shaded (with edges), shaded_no_edges, no_shading, "
                                 "wireframe, hidden_line, points, transparent, zebra (reflection or isophote stripes "
                                 "from the normals, for surface continuity; see `zebra`), curvature (a colour map "
                                 "of surface curvature, optionally with edge combs; see `curvature`); default current"},
      "zebra": {"type": "object", "description": "Options for display=zebra: style zebra|isophote (default zebra), "
                                                 "direction screen_x|screen_y|view|x|y|z (default screen_x; x/y/z are "
                                                 "world axes), stripes 1..100 (default 10), width = dark fraction "
                                                 "0.05..0.95 (default 0.5)"},
      "curvature": {"type": "object", "description": "Options for display=curvature: quantity mean|gaussian|max|min "
                                                     "(default mean; convex positive, 1/mm), range [low, high] for "
                                                     "blue..red (default null = 2nd..98th percentile), combs true|false "
                                                     "(default false; on every edge of the visible bodies), "
                                                     "comb_samples 2..500 (default 40), comb_scale mm per 1/mm "
                                                     "(default null = auto)"},
      "direction": {"type": "array", "description": "Custom camera: view direction [x,y,z], eye towards the model "
                                                    "(e.g. [0,1,0] looks along +Y); replaces `view`"},
      "up": {"type": "array", "description": "Screen-up [x,y,z] for `direction`; default +Z (+Y when looking along Z)"},
      "fit_target": {"type": ["string", "array"], "description": "Object name(s) to fit instead of every visible body"},
      "camera": {"type": ["string", "object"],
                 "description": "A camera saved on this document (save_camera, or CAD.CAMERA.SET), or an exact "
                                "camera object {eye, target [, up, projection perspective|orthographic, fov | "
                                "focal_length (+ sensor_height), ortho_height | scale, width, height]} in world mm; "
                                "plain numbers are mm (lengths) and degrees (fov), a Quantity is read in its unit; "
                                "an exact camera is drawn as given (no fit unless fit=true) and, with no live GUI "
                                "attached, by the headless renderer"},
      "scale": {"type": "number", "description": "Model-to-pixel scale: image pixels per model mm at the camera "
                                                 "target (exact in orthographic views); overrides the camera's "
                                                 "own zoom. The reply reports pixels_per_mm"},
      "scale_bar": {"type": ["boolean", "number"], "description": "Draw a scale bar with its length labelled in "
                                                                  "mm: true picks a round length, a number is the "
                                                                  "length in mm"},
      "save_camera": {"type": "string", "description": "Store this capture's exact camera on the document under "
                                                      "this name (CAD.CAMERA.SET, one undo step; the named-view "
                                                      "store view_named lists), e.g. side, front, rear, top"},
      "setup": {"type": "object", "description": "Apply view tools first, e.g. {\"view_style\": {\"style\": "
                                                "\"wireframe\"}}; keys view_set, "
                                                "view_style, view_overlay, view_regions, view_section, view_focus, "
                                                "view_select with those tools' arguments. They stay applied after the capture; with "
                                                "view_set the capture keeps that camera (view current, no fit) "
                                                "unless view/direction/camera is given"}},
     ("path",)),
    *_VIEW_TOOLS,
    *_INPUT_TOOLS,
    ("proposal_submit", "Propose a human_review_required operation (DIRECT.SECTION_EDIT, SEM.AUTO_GROUP) in the "
     "attached live GUI document. It is dry-run as the agent and queued in FoamCAD's Agent Proposals panel; nothing "
     "commits until a FoamCAD user presses Confirm there, which runs it once against expected_revision. Poll "
     "proposal_status. SEM.REVIEW.RESOLVE is a human decision and is never proposed",
     {"operation_id": {"type": "string", "enum": ["DIRECT.SECTION_EDIT", "SEM.AUTO_GROUP"]},
      "params": {"type": "object", "description": "The operation's parameters (foamcad://operations/<ID>), values "
                                                  "in the workflow codec, as for session_execute"},
      "expected_revision": {"type": "string"},
      "rationale": {"type": "string", "description": "Why: shown to the user beside Confirm/Reject"}},
     ("operation_id", "expected_revision")),
    ("proposal_status", "State of one proposal (pending, confirming, committed, failed, rejected, stale) or, with no "
     "proposal_id, of every proposal in the attached session. A committed one names its new revision",
     {"proposal_id": {"type": "string"}}, ()),
    ("geometry_export_step", "Export validated CAD solids to STEP with sidecar and manifest. objects names the "
     "bodies to export (default: every top-level solid); filename names the .step file (default model.step)",
     {"directory": {"type": "string"}, "objects": {"type": "array", "items": {"type": "string"}},
      "filename": {"type": "string"}}, ("directory",)),
    ("model_rebuild", "Set parameter values (plain numbers in mm / deg), rebuild and check the model in one call, "
     "optionally exporting STL/STEP. Only features that depend on a changed parameter recompute; `recomputed` lists "
     "the ones that did. Returns revision, valid, per_object {name, valid, closed, volume, bbox}, failed_features, "
     "export_paths and timing {set_s, recompute_s, inspect_s, export_s}. With no values the model is checked (and "
     "exported) as it is: unchanged=true and no new revision. No checkpoint unless checkpoint=true. "
     "variants=[{values}] builds each in turn (a failed one is rolled back and the batch goes on), then leaves the "
     "document at variant leave_at or rebuilt at the start values",
     {"values": {"type": "object"}, "expected_revision": {"type": "string"},
      "export": {"type": "object", "description": "{format: stl|step|both (default stl), path: absolute file path "
                                                 "(the extension is set per format; variants add _v<index>), "
                                                 "objects?: [names]}; files are overwritten"},
      "inspect": {"type": "boolean"}, "checkpoint": {"type": "boolean"},
      "variants": {"type": "array", "items": {"type": "object"}},
      "leave_at": {"type": "integer"}, show_steps.ARGUMENT: show_steps.SCHEMA},
     ("expected_revision",)),
    ("geometry_render_outline", "Read-only: render the built model's outline (silhouette) from calibrated pinhole "
     "cameras, headless. Convention x = K (R X + t), X world mm; the camera looks along +z of its frame (x right, "
     "y down); image y down, pixel (i, j) centred at (u, v) = (i, j). Per camera: binary mask PNG and/or contour "
     "polylines, area_px, bbox_px [xmin, ymin, xmax, ymax], optional depth (camera z, mm) and normals, and the "
     "revision rendered. The model is tessellated once per call and cached per revision; values renders at other "
     "parameter values on a disposable copy without changing the document",
     {"objects": {"type": "array", "items": {"type": "string"},
                  "description": "Objects to draw (default: every visible top-level solid)"},
      "cameras": {"type": "array", "items": {"type": "object"},
                  "description": "[{K: 3x3 intrinsics, R: 3x3 rotation, t: [x, y, z] mm, width, height}]"},
      "output": {"type": "string", "enum": ["mask", "contours", "both"], "description": "Default both"},
      "depth": {"type": "boolean", "description": "Per-pixel camera z in mm (float32, NaN off the model)"},
      "normals": {"type": "boolean", "description": "Per-pixel unit normal in the camera frame, facing the camera"},
      "tessellation": {"type": "object", "description": "{linear: mm, angular: radians}; default linear = "
                                                        "bounding-box diagonal / 2000, angular 0.1"},
      "values": {"type": "object", "description": "{parameter: number} in the parameter's unit (mm, deg); "
                                                  "rendered on a disposable copy"},
      "directory": {"type": "string", "description": "Absolute folder: write camera<i>_mask.png / _depth.npy / "
                                                     "_normals.npy there and return paths instead of base64"}},
     ("cameras",)),
    *tool_hooks.tools(),  # PLAN-028: tools contributed by modules (tool_hooks.MODULES)
]


#: Tools routed to the attached session's `workflow` message (tool -> WorkflowService method).
#: BUG-1492: tools that need no attached window. When the launcher refused (several FoamCAD windows, a hung
#: one) they still run, so session_list shows the choices and app_quit/document_*/session_attach act on a
#: window the caller names (`pid` or `session_id`). Everything else keeps saying why there is no session.
_SESSIONLESS = frozenset({"session_list", "session_attach", "app_quit", "document_create", "document_open",
                          "document_save", "document_close", "document_list", "project_folder"})

#: PLAN-032: in a window with no model open, the tools that run without making a document.
_NO_DOCUMENT = _SESSIONLESS | {"session_detach", "capabilities"}

#: BUG-3999: the FoamCAD window (process id) this server serves. A replay packet's bridge sets it to the window it
#: launched and the gui_evidence driver to its own session, so with several FoamCAD windows open a server never
#: attaches to, opens in, or quits another one's window.
BIND_PID_ENV = "FOAMCAD_MCP_BIND_PID"


def bound_pid(environ=None):
    """The process id in FOAMCAD_MCP_BIND_PID, or None when the server is not bound to a window."""
    value = (os.environ if environ is None else environ).get(BIND_PID_ENV, "").strip()
    return int(value) if value else None


_LIVE_WORKFLOW = {"workflow_state": "state", "workflow_put": "put", "workflow_run": "run", "workflow_preview": "run",
                  "workflow_checkpoint": "checkpoint", "workflow_restore": "restore_checkpoint", "workflow_edit": "edit",
                  "workflow_suppress": "suppress", "workflow_export": "export_bundle", "workflow_open_bundle": "open_bundle",
                  "model_rebuild": "rebuild"}

_TYPES = {"string": str, "array": list, "object": dict, "boolean": bool, "number": (int, float), "integer": int}


def _required(row):
    return tuple(row[3]) if len(row) > 3 else tuple(row[2])


def _matches(value, spec):
    return _schema_problem(value, spec, "") is None


def _json_type(value):
    """The JSON type name of a decoded value, for a refusal that says what was given."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    return {float: "number", str: "string", list: "array", dict: "object", type(None): "null"}.get(
        type(value), type(value).__name__)


def _schema_problem(value, spec, path):
    """BUG-2817: None when `value` fits `spec`, else (path, expected, problem). Array items and object
    properties are checked too, so objects=[1] names objects[0] instead of being coerced downstream."""
    if "const" in spec:
        if value != spec["const"] or isinstance(value, bool) != isinstance(spec["const"], bool):
            return path, json.dumps(spec["const"]), f"must be {json.dumps(spec['const'])}"
        return None
    kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
    if not any(isinstance(value, _TYPES[kind]) and not (kind in ("number", "integer") and isinstance(value, bool))
               for kind in kinds):
        expected = " or ".join(kinds)
        return path, expected, f"must be {expected}, not {_json_type(value)}"
    if "enum" in spec and value not in spec["enum"]:
        expected = "one of " + ", ".join(json.dumps(v) for v in spec["enum"])
        return path, expected, f"must be {expected}, not {json.dumps(value, default=str)}"
    if isinstance(value, list) and "items" in spec:
        for index, item in enumerate(value):
            found = _schema_problem(item, spec["items"], f"{path}[{index}]")
            if found:
                return found
    if isinstance(value, dict) and "properties" in spec:
        for key in spec.get("required", ()):
            if key not in value:
                return f"{path}.{key}", _expected(spec["properties"][key]), "is required"
        for key, item in value.items():
            if key in spec["properties"]:
                found = _schema_problem(item, spec["properties"][key], f"{path}.{key}")
                if found:
                    return found
    return None


def _expected(spec):
    if "const" in spec:
        return json.dumps(spec["const"])
    kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
    return " or ".join(kinds) + (" (one of " + ", ".join(json.dumps(v) for v in spec["enum"]) + ")"
                                 if "enum" in spec else "")


def argument_problem(row, args):
    """BUG-2817: why `args` do not fit tool `row`'s input schema, naming the argument and the expected type,
    as (message, data) for the -32602 error; None when they fit."""
    name, properties = row[0], row[2]
    if not isinstance(args, dict):
        return f"{name}: arguments must be an object, not {_json_type(args)}", {"tool": name, "expected": "object"}
    unknown = sorted(set(args) - set(properties))
    if unknown:
        return (f"{name}: unknown argument {', '.join(repr(k) for k in unknown)}; it takes "
                f"{', '.join(properties) or 'no arguments'}",
                {"tool": name, "parameter": unknown[0], "unknown": unknown, "accepted": list(properties)})
    missing = [key for key in _required(row) if key not in args]
    if missing:
        key = missing[0]
        closed = ("; nothing was closed: the window and its documents are still open"
                  if name == "app_quit" else "")  # BUG-3629: the schema refusal comes before quit_app's own
        return (f"{name}: missing required argument {key!r} ({_expected(properties[key])}){closed}",
                {"tool": name, "parameter": key, "expected": _expected(properties[key]), "missing": missing})
    for key, value in args.items():
        found = _schema_problem(value, properties[key], key)
        if found:
            path, expected, problem = found
            return f"{name}: argument {path!r} {problem}", {"tool": name, "parameter": path, "expected": expected}
    return None


def _finite(value):
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    return True


def _reject_constant(name):
    raise ValueError(f"Non-finite JSON number {name} is not accepted")


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite JSON number {text} is not accepted")
    return value


def _loads(line):
    """`json.loads` without NaN/Infinity: they are not JSON, and a CAD length
    of NaN must never reach a handler. A line that is not UTF-8 arrives with lone surrogates (`main`): no JSON either."""
    line.encode("utf-8")
    return json.loads(line, parse_constant=_reject_constant, parse_float=_finite_float)


def _capture_vector(value, key, direction=True):
    """`value` as three finite numbers -- with a length when it is a `direction` -- or a clear error."""
    from .errors import CadApiError, ErrorCode
    if not (isinstance(value, list) and len(value) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)):
        raise CadApiError(ErrorCode.INVALID_INPUT, f"{key} must be three numbers [x, y, z]")
    if direction and math.hypot(*value) < 1e-9:
        raise CadApiError(ErrorCode.INVALID_INPUT, f"{key} must not be the zero vector")
    return value


def validate_view_capture(args):
    """SM-34: refuse a `view_capture` the GUI could only half-honour, with the reason.

    The MCP layer calls it before the request leaves for the GUI, and the GUI
    host again for any other client. Types and enums are already checked
    against the tool schema; this checks values and combinations.
    """
    from .errors import CadApiError, ErrorCode
    display = args.get("display", "current")
    if display in _PLANNED_DISPLAY:
        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                          f"display {display!r} is not available yet ({_PLANNED_DISPLAY[display]}); "
                          f"use one of {sorted(DISPLAY_MODES)}")
    if display not in DISPLAY_MODES:
        raise CadApiError(ErrorCode.INVALID_INPUT, f"display must be one of {sorted(DISPLAY_MODES)}")
    from ..cad import curvature_map, zebra
    for key, check in (("zebra", zebra.options), ("curvature", curvature_map.options)):
        if key in args:
            if display != key:
                raise CadApiError(ErrorCode.INVALID_INPUT, f"{key} options need display='{key}'")
            try:
                check(args[key])
            except (TypeError, ValueError) as exc:
                raise CadApiError(ErrorCode.INVALID_INPUT, str(exc)) from None
    from .view_tools import BACKGROUNDS, MAX_SIDE, MIN_SIDE
    for key in ("width", "height"):
        if key in args and (isinstance(args[key], bool) or not isinstance(args[key], int)
                            or not MIN_SIDE <= args[key] <= MAX_SIDE):
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"width and height must be whole numbers {MIN_SIDE}..{MAX_SIDE} pixels (BUG-2784: "
                              "the Capture Image dialog's range)")
    if "background" in args:
        if args["background"] not in BACKGROUNDS:
            raise CadApiError(ErrorCode.INVALID_INPUT, f"background must be one of {', '.join(BACKGROUNDS)}")
        if args.get("target", "view") == "window":
            raise CadApiError(ErrorCode.INVALID_INPUT, "background is for a view capture; target=window grabs "
                              "the window as it is drawn")
    if "save_camera" in args and not (args["save_camera"].strip() and len(args["save_camera"]) <= _CAMERA_NAME_MAX):
        raise CadApiError(ErrorCode.INVALID_INPUT,
                          f"save_camera must be a non-blank name of at most {_CAMERA_NAME_MAX} characters")
    if isinstance(args.get("camera"), dict):
        from ..cad import camera as exact
        try:
            exact.Camera.from_dict(args["camera"])
        except exact.CameraError as exc:
            raise CadApiError(ErrorCode.INVALID_INPUT, f"camera: {exc}") from None
    elif "camera" in args and not (args["camera"].strip() and len(args["camera"]) <= _CAMERA_NAME_MAX):
        raise CadApiError(ErrorCode.INVALID_INPUT,
                          f"camera must be a non-blank name of at most {_CAMERA_NAME_MAX} characters")
    if "scale" in args and not args["scale"] > 0:
        raise CadApiError(ErrorCode.INVALID_INPUT, "scale (pixels per mm) must be positive")
    if "scale_bar" in args and not isinstance(args["scale_bar"], bool) and not args["scale_bar"] > 0:
        raise CadApiError(ErrorCode.INVALID_INPUT, "scale_bar must be true, false or a positive length in mm")
    if "camera" in args:
        clash = [key for key in ("view", "direction", "up", "fit_target") if key in args]
        if clash:
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"camera recalls a saved camera; do not also pass {', '.join(clash)}")
    if "direction" in args:
        direction = _capture_vector(args["direction"], "direction")
        if "view" in args:
            raise CadApiError(ErrorCode.INVALID_INPUT, "Pass view (a preset) or direction (a custom camera), not both")
        if "up" in args:
            up = _capture_vector(args["up"], "up")
            cross = (direction[1] * up[2] - direction[2] * up[1], direction[2] * up[0] - direction[0] * up[2],
                     direction[0] * up[1] - direction[1] * up[0])
            if math.hypot(*cross) <= 1e-6 * math.hypot(*direction) * math.hypot(*up):
                raise CadApiError(ErrorCode.INVALID_INPUT, "up must not be parallel to direction")
    elif "up" in args:
        raise CadApiError(ErrorCode.INVALID_INPUT, "up needs a direction (custom camera)")
    if "fit_target" in args:
        names = [args["fit_target"]] if isinstance(args["fit_target"], str) else args["fit_target"]
        if not names or not all(isinstance(n, str) and n.strip() for n in names):
            raise CadApiError(ErrorCode.INVALID_INPUT, "fit_target must name one or more objects")
        if args.get("fit") is False:
            raise CadApiError(ErrorCode.INVALID_INPUT, "fit_target fits the camera; it cannot be used with fit=false")
    clip = args.get("clip")
    if clip is not None:
        if set(clip) != {"point", "normal"}:
            raise CadApiError(ErrorCode.INVALID_INPUT, "clip needs exactly point [x,y,z] and normal [x,y,z] in mm")
        _capture_vector(clip["point"], "clip.point", direction=False)
        _capture_vector(clip["normal"], "clip.normal")


def _error_payload(exc, args=None):
    from .errors import CadApiError, ErrorCode
    from .step_errors import call_error
    from .workflow import WorkflowConflict
    if isinstance(exc, CadApiError):
        payload = exc.to_dict()
    elif isinstance(exc, WorkflowConflict):  # BUG-2905: as the attached route codes it (session.workflow_call)
        payload = {"code": ErrorCode.STALE_REVISION.value, "message": str(exc), "retryable": False}
    else:
        code = (ErrorCode.INVALID_INPUT if isinstance(exc, (ValueError, KeyError, TypeError))
                else ErrorCode.INTERNAL_FAILURE)
        payload = {"code": code.value, "message": str(exc), "retryable": False}
    # PLAN-022 R4: the structured block, step fields null when none; BUG-2818: parameters/inputs from the call
    payload["error"] = call_error(payload, exc, args)
    return payload


#: BUG-2819: statuses of a command, step or query that did not do what was asked.
_FAILED_STATUSES = frozenset({"FAILED", "ROLLED_BACK", "CANCELLED", "REFUSED", "failed", "cancelled"})

#: Tools whose reply reports an action's outcome (not a read of some state that may name a failure).
_ACTION_TOOLS = frozenset({"session_execute", "workflow_run", "workflow_preview", "execution_step", "query",
                           "proposal_submit", "model_rebuild", *tool_hooks.names()})


#: BUG-2910: the path arguments of each tool ("export.path" is a key inside an object argument).
PATH_ARGUMENTS = {"document_open": ("path",), "project_folder": ("path",), "document_save": ("path",), "view_capture": ("path",),
                  "workflow_export": ("directory",), "workflow_open_bundle": ("directory",),
                  "geometry_export_step": ("directory",), "geometry_render_outline": ("directory",),
                  "ui_state": ("screenshot",), "model_rebuild": ("export.path",), "param_slider": ("directory",),
                  # BUG-4590: list's folder; texture is a gallery name, a folder label or a path, so not checked.
                  "scene_textures": ("folder",)}


def refuse_relative_paths(name, args):
    """BUG-2910: every path a tool takes must be absolute, refused with the words a path-taking operation uses
    (`value_types.path_problem`); operation parameters (DOC.EXPORT.* path, ...) are refused by the facade itself."""
    from ..facade.value_types import path_problem
    from .errors import CadApiError, ErrorCode
    for key in PATH_ARGUMENTS.get(name, ()):
        holder, _dot, leaf = key.rpartition(".")
        where = args.get(holder) if holder else args
        if isinstance(where, dict) and where.get(leaf) is not None:
            problem = path_problem(name, key, where[leaf])
            if problem:
                raise CadApiError(ErrorCode.INVALID_INPUT, problem)


#: BUG-5246: tools that never wait for the person's own change: they read, or stop what runs already.
_NEVER_WAIT = frozenset({
    "capabilities", "document_inspect", "document_list", "execution_control", "execution_status",
    "geometry_export_step", "geometry_render_outline", "input_probe", "proposal_status", "query", "reference_resolve",
    "session_attach", "session_cancel", "session_detach", "session_job_status", "session_list", "session_status",
    "ui_state", "view_capture", "workflow_examples", "workflow_preview", "workflow_state"})
#: Tools that read the present settings when a call gives none.
_READ_WITHOUT_ARGUMENTS = frozenset({"project_folder", "scene_grid", "scene_populate", "show_steps"})
_READ_ACTIONS = ("list", "get", "state", "_state", "_status")

HOLD_WAIT, HOLD_LOOK = 20.0, 0.2  # seconds
HOLD_ENDED = ("Not done: the person has just changed this program. Read its state again, then make this change if it "
              "is still right.")
HOLD_LASTS = ("Not done: the person is changing this program now. Go on with other work and try again later.")
HOLD_CANCELLED = "Cancelled while it waited for the person's own change; nothing was changed."


def waits_for_person(name, args):
    """BUG-5246: whether this call changes something (the model, the view, the window, a setting)."""
    if name in _NEVER_WAIT:
        return False
    if name == "session_execute":
        return not str(args.get("operation_id")).startswith("QUERY.")
    if name in _READ_WITHOUT_ARGUMENTS and not set(args) - {"pid", "list"}:
        return False
    return not str(args.get("action") or "").endswith(_READ_ACTIONS)


def _no_session(name):
    """BUG-2905: "no live session" is one condition with one code, UNSUPPORTED_OPERATION, in every tool that needs
    an attached FoamCAD window (session_execute, session_job_status/cancel, view_*, input_*, proposal_*)."""
    from .errors import CadApiError, ErrorCode
    return CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                       f"{name} needs a live FoamCAD GUI session and none is attached; call session_list, then "
                       "session_attach")


def failed_result(name, value):
    """BUG-2819: whether a tool's normal reply is a failure, so the MCP result says isError=true.

    A client that only reads isError must not take a ROLLED_BACK command, a failed recipe (ok=false) or a REFUSED
    query for a success. A PENDING (wait=false) or PLANNED (dry run) reply is not a failure; nor is a status read
    (session_job_status, proposal_status) that reports a failed job: the read itself worked. BUG-5055: nor is a
    preview, which commits nothing and so ends CANCELLED with ok=true."""
    if name not in _ACTION_TOOLS or not isinstance(value, dict):
        return False
    if name == "model_rebuild":  # one build that did not land; a variants batch reports each variant instead
        return "variants" not in value and value.get("error") is not None and not value.get("committed")
    if value.get("status") == "CANCELLED" and value.get("ok") is True:
        return False
    return value.get("ok") is False or value.get("status") in _FAILED_STATUSES


def _queries(facade):
    from ..query import query_facade
    return query_facade(facade)


#: BUG-3424: the error code of a REFUSED query, by refusal reason, as every other failing call carries one.
_QUERY_REFUSAL_CODES = {"unknown_query": "UNSUPPORTED_OPERATION", "not_permitted": "UNSUPPORTED_OPERATION",
                        "no_provider": "UNSUPPORTED_OPERATION", "no_document": "MISSING_REFERENCE",
                        "not_found": "MISSING_REFERENCE", "bad_request": "INVALID_INPUT"}


def _query_code(value):
    """*value* (a query envelope) with a top-level ``code`` when it is REFUSED or FAILED (BUG-3424)."""
    if not isinstance(value, dict) or value.get("status") not in ("REFUSED", "FAILED") or "code" in value:
        return value
    reason = (value.get("refusal") or {}).get("reason")
    code = _QUERY_REFUSAL_CODES.get(reason, "INVALID_INPUT") if value["status"] == "REFUSED" else "INTERNAL_FAILURE"
    return {**value, "code": code}


def _examples():
    from .examples import (corpus, qualification_corpus, direct_manipulation_corpus, surfacing_corpus,
                           operation_examples)
    return {**corpus(), **qualification_corpus(), **direct_manipulation_corpus(), **surfacing_corpus(),
            **operation_examples()}


def _example_workflow(operation_id, examples):
    """SM-53: the shortest recipe up to the operation's first use, runnable as-is with workflow_put."""
    prefixes = []
    for name, steps in examples.items():
        ids = [step.command_id for step in steps]
        if operation_id in ids:
            prefixes.append((name, steps[:ids.index(operation_id) + 1]))
    if not prefixes:
        return None
    name, steps = min(prefixes, key=lambda item: len(item[1]))
    return {"name": name, "steps": [step.to_dict() for step in steps]}


def operation_resource(facade, operation_id, queries=None):
    """IE-03: one operation's discovery row, parameters and example steps."""
    from .discovery import declared_parameters, discover
    queries = queries if queries is not None else _queries(facade)
    bound = set(facade._handlers) | set(queries.query_ids())
    row = next((v.to_dict() for v in discover(facade.capabilities(), facade._policy, bound=bound)
                if v.operation_id == operation_id), None)
    if operation_id in queries:
        spec = queries.spec(operation_id)
        return {**(row or {"operation_id": operation_id}), "summary": spec.summary, "tool": "query",
                "parameters": {"required": [n for n, r in spec.params if r], "optional": [n for n, r in spec.params if not r]},
                "parameters_source": "declared by the query spec"}
    if operation_id not in facade._handlers:
        raise KeyError(f"Unknown or unregistered operation {operation_id!r}")
    recipes = _examples()
    examples = [step.to_dict() for steps in recipes.values() for step in steps if step.command_id == operation_id][:2]
    return {**row, "tool": "workflow_put", "step_schema": STEP_SCHEMA,
            "parameters": declared_parameters(operation_id, facade._handlers[operation_id]),
            "parameters_source": "declared by foamcad.facade.params.DECLARED; required keys read from the handler",
            "examples": examples, "example_workflow": _example_workflow(operation_id, recipes)}



def _loaded_app():
    """The FoamApp of this process, or None. BUG-4912: never imported here. A server that only relays to a window
    must stay without a CAD kernel; one with a document of its own has loaded it by the time it answers."""
    return sys.modules.get("FoamApp")


def _product_version() -> str:
    """BUG-4624: the product version (branding ExeVersion), not the foamcad package's ``__version__`` (0.0.1).
    A relay reads it from the branding.xml of its own release (BUG-4912)."""
    app = _loaded_app()
    if app is not None:
        try:
            version = str(app.ConfigGet("ExeVersion") or "").strip()
        except Exception:  # noqa: BLE001 - no application config
            version = ""
        if version:
            return version
    from pathlib import Path  # noqa: PLC0415
    from xml.etree import ElementTree  # noqa: PLC0415

    module = Path(__file__).resolve().parents[2]
    for branding in (module.parents[1] / "bin" / "branding.xml", module / "Distribution" / "branding.xml"):
        try:
            version = (ElementTree.parse(branding).getroot().findtext("ExeVersion") or "").strip()
        except (OSError, ElementTree.ParseError):
            continue
        if version:
            return version
    from .. import __version__  # noqa: PLC0415

    return __version__


class Server:
    def __init__(self, service):
        self.service = service
        self.initialized = False
        self.live = None  # IE-04: SessionClient of an attached GUI session
        self.pending = None  # BUG-125: (session_id, deadline, pid) of a FoamCAD still starting
        self.pending_process = None  # BUG-2347: a handle on that pid, held from launch (a pid is reused)
        self.unavailable = None  # launcher found no usable FoamCAD: every tool call says why
        self.launch = None  # BUG-2727: (thread, box) of the launcher still choosing or starting a FoamCAD window
        self.empty_window = None  # PLAN-032: the launcher's window (pid) while no model is open in it
        self.launch_wait = 60.0  # seconds one tool call waits for it before it answers "call again"
        # Erevnaa.AI hosting: the launcher, run at a tool call while attached to nothing (not at the handshake)
        self.resolve = None
        self.hand_detached = False  # session_detach by the agent: no window is chosen for it again
        self.host_window = None  # BUG-4907: (pid, choose) the host's file named last
        self.inflight = None  # plan 4.1: (JSON-RPC id, request_id) of the running session_execute
        self.cancelled = set()  # BUG-5246: JSON-RPC ids cancelled while not in the window
        self.later = None  # BUG-5246: serve's: runs a waiting call's answer beside the other calls
        self.bound_pid = bound_pid()  # BUG-3999: the only FoamCAD window this server acts on (None: any named one)

    def input_state(self):
        """PLAN-023A: whether the GUI input tools work here; both this server and the window must opt in."""
        from .input_tools import ENV, INPUT_TOOLS, enabled
        server = enabled()
        try:  # a window that has gone away must not fail capabilities
            window = bool(self.live.status().get("input_enabled")) if self.live is not None else None
        except Exception:  # noqa: BLE001
            window = None
        return {"tools": list(INPUT_TOOLS), "enabled": bool(server and window), "server": server,
                "window": window, "opt_in": f"{ENV}=1 for FoamCAD and the MCP server"}

    def cancel(self, rpc_id):
        """notifications/cancelled: ask the live session to stop the running session_execute.

        Called from the stdin reader while the main thread waits on the session.
        A separate connection carries it, as the main one is blocked on the reply.
        The cancelled call still answers (CANCELLED and rolled back, or its normal
        result if it had passed its last checkpoint), so the outcome is never unknown.
        """
        inflight, live = self.inflight, self.live
        if inflight is None or inflight[0] != rpc_id or live is None or not inflight[1]:
            self.cancelled.add(rpc_id)
            return None
        from .session import SessionClient
        client = SessionClient(live.session_id, live.auth_token)
        try:
            return client.cancel(inflight[1])
        finally:
            client.close()

    def start_launch(self, resolve):
        """BUG-2727: choose or start the FoamCAD window in the background, after the MCP handshake.

        ``resolve()`` gives the launcher's answer as server arguments: ``--unavailable`` (why there is no
        window), ``--session`` (attach to it) or ``--session`` with ``--session-wait`` and
        ``--session-pid`` (a FoamCAD it started). The first tool call that needs it applies the answer.
        """
        box = {}

        def work():
            try:
                box["found"] = resolve()
            except Exception as exc:  # noqa: BLE001 - a tool call must be able to say why
                box["found"] = {"--unavailable": f"The FoamCAD launcher failed ({type(exc).__name__}: {exc})"}

        thread = threading.Thread(target=work, daemon=True, name="FoamCAD-MCP-launch")
        self.launch = (thread, box)
        thread.start()

    def finish_launch(self):
        """Apply the launcher's answer, waiting ``launch_wait`` for it; not there yet is a retryable refusal."""
        import time
        from .errors import CadApiError, ErrorCode
        thread, box = self.launch
        thread.join(self.launch_wait)
        if thread.is_alive():
            raise CadApiError(ErrorCode.BUSY_DOCUMENT,
                              "The FoamCAD launcher is still choosing or starting a FoamCAD window; call again",
                              retryable=True)
        self.launch = None
        found = box["found"]
        if self.live is not None:  # attached by hand (session_attach) in the meantime
            return
        if found.get("--unavailable"):
            self.unavailable = found["--unavailable"]
        elif found.get("--session-wait"):
            pid = int(found["--session-pid"]) if found.get("--session-pid") else None
            self.pending = (found["--session"], time.monotonic() + float(found["--session-wait"]), pid)
            self.pending_process = _hold_process(pid)
        elif found.get("--window-pid"):
            # document_* calls go to that window (closed_in); a tool that needs a model: attach_window
            self.empty_window = self.closed_in = self.window_pid(int(found["--window-pid"]))
        else:
            self.attach(found["--session"], self.bound_pid)

    def follow_host(self):
        """BUG-4907: the host's file names the tab the agent works in and is read at every call. When it names another
        one since the last call (or says that one must be chosen), this window is let go, so the choice runs again."""
        from .app_endpoint import host_window
        now = host_window()
        if now == (None, False):  # no file, half written, or no tab: a window that is gone is noticed as before
            return
        before, self.host_window = self.host_window, now
        if before in (None, now) or now[0] is not None and now[0] == getattr(self, "live_pid", None):
            return
        self.detach()
        self.launch = None

    def attach_window(self):
        """PLAN-032: a tool needs a document in the window that had none: the one in front by now, else a new one."""
        from .app_endpoint import AppClient, active_session, find_app_endpoint
        from .errors import CadApiError, ErrorCode
        pid, self.empty_window = self.empty_window, None
        endpoint = find_app_endpoint(pid)
        if endpoint is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"The FoamCAD window (process {pid}) is gone; call "
                              "session_list, then session_attach")
        client = AppClient(endpoint)
        try:
            chosen = active_session(client) or client.call("create")
        finally:
            client.close()
        self.attach(chosen["session_id"], pid)

    def attach_pending(self):
        """BUG-125: attach to the launcher's FoamCAD once it publishes its session.

        The launcher no longer holds the MCP handshake until the window is up (a
        cold start takes minutes, the client's connect timeout seconds); the
        first tool call waits for the discovery file instead.
        """
        import time
        from .errors import CadApiError, ErrorCode
        from .session import _get_discovery_dir
        session_id, deadline, pid = self.pending
        discovery = _get_discovery_dir() / f"{session_id}.json"
        dialog_since, checked = None, 0.0
        failed = discovery.with_suffix(".failed")
        while not discovery.is_file():
            if failed.is_file():  # BUG-2347: the window said why its session did not start
                self.pending = None
                try:
                    reason = failed.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:  # BUG-5110
                    reason = f"the reason it wrote could not be read ({exc})"
                with contextlib.suppress(OSError):  # BUG-5110: Windows may refuse for a moment
                    failed.unlink(missing_ok=True)
                raise CadApiError(ErrorCode.INTERNAL_FAILURE,
                                  f"FoamCAD (pid {pid}) could not start agent session {session_id}: {reason}; "
                                  "call session_list, then session_attach")
            if pid and not _process_running(pid, self.pending_process):
                self.pending = None
                raise CadApiError(ErrorCode.INTERNAL_FAILURE,
                                  f"FoamCAD (pid {pid}) exited before publishing agent session {session_id}")
            now = time.monotonic()
            if now - checked >= 2:  # BUG-246: a dialog held for 20 s is reported, not waited out
                checked = now
                dialog_since = (dialog_since or now) if _dialog_titles(pid) else None
            if now > deadline or (dialog_since is not None and now - dialog_since >= 20):
                dialogs = _dialog_titles(pid)
                if now > deadline and not dialogs:
                    # BUG-2347: given up, said once; later calls run without this launch.
                    self.pending = None
                    raise CadApiError(ErrorCode.MISSING_REFERENCE,
                                      f"FoamCAD (pid {pid}) did not publish agent session {session_id} within the "
                                      "launch wait; call session_list, then session_attach")
                hint = (f"; the FoamCAD window shows {', '.join(repr(t) for t in dialogs)}, "
                        "which blocks startup until it is closed" if dialogs else "")
                raise CadApiError(ErrorCode.BUSY_DOCUMENT,
                                  f"FoamCAD has not published agent session {session_id} yet ({discovery}); "
                                  f"it is still starting, call again{hint}", retryable=True)
            time.sleep(0.25)
        self.pending = None
        self.attach(session_id, self.bound_pid)

    def window_pid(self, pid):
        """BUG-3999: the window a call names, checked against the bound one (the bound one when none is named)."""
        from .errors import CadApiError, ErrorCode
        bound = getattr(self, "bound_pid", None)
        if bound is not None and pid is not None and pid != bound:
            raise CadApiError(ErrorCode.INVALID_INPUT, f"This MCP server is bound to FoamCAD process {bound} "
                              f"({BIND_PID_ENV}); it does not act on process {pid}")
        return bound if pid is None else pid

    def attach_pid(self, session_id, pid):
        """BUG-3999: session_attach's window. Unbound and unnamed, a GUI session is refused while several FoamCAD
        windows have live sessions: the caller names its window (pid), so it never lands on someone else's."""
        from .errors import CadApiError, ErrorCode
        from .session import _get_discovery_dir, list_active_sessions
        pid = self.window_pid(pid)
        if pid is not None:
            return pid
        try:
            meta = json.loads((_get_discovery_dir() / f"{session_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None  # attach() says the session is unknown
        if meta.get("owner_mode") != "live_gui":
            return None
        windows = sorted({m.get("pid") for m in list_active_sessions() if m.get("owner_mode") == "live_gui"},
                         key=str)
        if len(windows) > 1:
            raise CadApiError(ErrorCode.INVALID_INPUT, (
                f"Several FoamCAD windows have live sessions (processes {', '.join(str(w) for w in windows)}); "
                f"name yours: session_attach with pid, or start this server with {BIND_PID_ENV}=<pid>. "
                "Nothing was attached"), details={"pids": windows})
        return None

    def attach(self, session_id, pid=None):
        from .errors import CadApiError, ErrorCode
        from .session import SessionClient, _get_discovery_dir
        # BUG-176: an unknown ID is a missing reference, not a pipe error, and
        # it leaves the current attachment in place.
        discovery = _get_discovery_dir() / f"{session_id}.json"
        if not discovery.is_file():
            raise CadApiError(ErrorCode.MISSING_REFERENCE,
                              f"No live FoamCAD session {session_id!r}; call session_list for the open ones")
        owner = self._session_owner(session_id)
        if pid is not None and owner != pid:  # BUG-3999: the session must belong to the named (or bound) window
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"Session {session_id!r} belongs to FoamCAD process {owner}, not {pid}; "
                              "nothing was attached")
        self.detach()
        self.live = SessionClient(session_id)
        self.live_pid = owner  # BUG-3999: every later call checks the session still belongs to this window
        self.tell_window_project(owner)
        return {**self.live.status(), "attached": True}

    @staticmethod
    def tell_window_project(pid):
        """PLAN-032 E: the attached window follows the project this server was started from."""
        from .app_endpoint import AppClient, find_app_endpoint, tell_project
        from ..support.project_files import models_folder
        endpoint = find_app_endpoint(pid) if pid is not None and models_folder() else None
        if endpoint is not None:
            client = AppClient(endpoint)
            try:
                tell_project(client)
            finally:
                client.close()

    @staticmethod
    def _session_owner(session_id):
        """The pid in *session_id*'s discovery record (None when it is unreadable)."""
        from .session import _get_discovery_dir
        try:
            return json.loads((_get_discovery_dir() / f"{session_id}.json").read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError):
            return None

    def _live_record(self):
        """The attached session's discovery record. BUG-5110: Windows may refuse to open it for a moment; without it
        the call is refused, because it would go to the document in front instead of the attached one."""
        from .errors import CadApiError, ErrorCode
        from .session import _get_discovery_dir
        record = _get_discovery_dir() / f"{self.live.session_id}.json"
        for attempt in range(5):
            try:
                return json.loads(record.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                error = exc
            if attempt < 4:
                time.sleep(0.1)
        raise CadApiError(ErrorCode.BUSY_DOCUMENT, f"The record of the attached session could not be read ({error}); "
                          "nothing was sent, call again", retryable=True)

    def check_live_owner(self):
        """BUG-3999: before every call routed to the attached session, its window must still be the one attached to
        (and the bound one). A session record that now names another process (a reused session id, another window's
        session) detaches and refuses: no click, key or operation reaches someone else's window."""
        from .errors import CadApiError, ErrorCode
        if self.live is None:
            return
        expected = getattr(self, "live_pid", None)
        bound = getattr(self, "bound_pid", None)
        owner = self._session_owner(self.live.session_id)
        if owner is None or (expected is None or owner == expected) and (bound is None or owner == bound):
            return  # an unreadable record is drop_gone_live's business
        session_id = self.live.session_id
        self.detach()
        raise CadApiError(ErrorCode.INVALID_INPUT,
                          f"The attached session {session_id!r} now belongs to FoamCAD process {owner}, not "
                          f"{bound if bound is not None else expected}; detached, nothing was sent. "
                          "session_attach your own window's session again (with pid)")

    def detach(self):
        self.empty_window = None
        self.pending = None  # BUG-2347: detach (or attach elsewhere) also ends the wait for a launch
        self.live_pid = None  # BUG-3999: the attached window
        self.closed_in = None  # BUG-4414: set again by document_close right after it detaches
        if self.live is not None:
            self.live.close()
            self.live = None
        return {"attached": False}

    def drop_gone_live(self):
        """BUG-2347: detach from a session whose window is gone, and remove the record it left."""
        from .session import _get_discovery_dir, pipe_alive
        if self.live is None:
            return
        # BUG-3114: one missed listing (between pipe instances, or an OSError under load) is not a gone window;
        # detach only after the pipe stays missing for about a second.
        for attempt in range(5):
            if pipe_alive(self.live.pipe_name):
                return
            if attempt < 4:
                time.sleep(0.25)
        session_id = self.live.session_id
        pid = getattr(self, "live_pid", None)
        self.detach()
        with contextlib.suppress(OSError):  # BUG-5110: Windows may refuse for a moment; list_active_sessions removes it
            (_get_discovery_dir() / f"{session_id}.json").unlink(missing_ok=True)
        from .app_endpoint import find_app_endpoint
        if pid is not None and find_app_endpoint(pid) is not None:
            # D-B025-6: the document went (replaced by one opened from a ribbon list, closed in the window) but its
            # window is still there: the next tool follows the window's document in front (follow_window)
            self.closed_in = pid

    def follow_window(self):
        """D-B025-6: unattached after the attached document closed (document_close, or closed in the window), attach
        to the session of the document now in front in that window. Nothing when it has none; never makes one."""
        from .app_endpoint import AppClient, active_session, find_app_endpoint
        pid = getattr(self, "closed_in", None)
        endpoint = find_app_endpoint(pid) if pid is not None else None
        if endpoint is None:
            return
        client = AppClient(endpoint)
        try:
            chosen = active_session(client)
        finally:
            client.close()
        if chosen and self._session_owner(chosen["session_id"]) == pid:  # BUG-3999: only that window's session
            self.attach(chosen["session_id"], pid)

    def quit_app(self, args):
        """app_quit: ask the owning FoamCAD's app endpoint to close without saving."""
        from .app_endpoint import AppClient, find_app_endpoint
        from .errors import CadApiError, ErrorCode
        if args.get("discard_unsaved") is not True:
            raise CadApiError(ErrorCode.INVALID_INPUT, "app_quit discards unsaved changes; pass discard_unsaved=true. "
                              "Nothing was closed: the window and its documents are still open")  # BUG-3629
        pid = args.get("pid")
        pid = self.window_pid(pid) if pid is not None else None  # BUG-3999: a bound server quits only its window
        if pid is None:
            if self.live is None:
                raise CadApiError(ErrorCode.INVALID_INPUT, "Name the FoamCAD window with pid, or session_attach first")
            meta = self._live_record()
            pid = meta.get("pid")
        endpoint = find_app_endpoint(pid) if pid is not None else None
        if endpoint is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No FoamCAD app endpoint for process {pid}; turn on "
                              "Edit > Preferences > FoamCAD > Allow agent sessions automatically, or close it by hand")
        self.detach()
        client = AppClient(endpoint)
        try:
            return client.call("quit")
        finally:
            client.close()

    def document_call(self, method, args):
        """document_create/open/save/close: the owning FoamCAD's app endpoint, by pid or the attached session."""
        from .app_endpoint import AppClient, find_app_endpoint
        from .errors import CadApiError, ErrorCode
        args = dict(args)
        # BUG-3999: a bound server opens only in its window. BUG-4414: the bound window also when none is named
        pid = self.window_pid(args.pop("pid", None))
        meta = {}
        if self.live is not None:
            meta = self._live_record()
        if pid is None:
            pid = meta.get("pid")
        if pid is None and self.live is None:
            pid = getattr(self, "closed_in", None)  # BUG-4414: the window whose attached document was just closed
        if pid is None and self.live is None:
            return self.headless_document(method, args)
        if pid is None:
            raise CadApiError(ErrorCode.INVALID_INPUT, "Name the FoamCAD window with pid, or session_attach first")
        endpoint = find_app_endpoint(pid)
        if endpoint is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No FoamCAD app endpoint for process {pid}; turn on "
                              "Edit > Preferences > FoamCAD > Allow agent sessions automatically")
        client = AppClient(endpoint)
        try:
            if method in ("save", "close") and "document" not in args:
                args["document"] = meta.get("document_id") or self._active_document(client, pid)
            result = client.call(method, **args)
        finally:
            client.close()
        if method == "close" and args["document"] == meta.get("document_id"):
            self.detach()  # BUG-148: only once it closed; a refused close keeps the session
            self.closed_in = pid  # BUG-4414: later unattached document calls stay in this window
        return result

    def addons(self):
        """PLAN-034 R3b: the installed add-ons and their state for ``capabilities``. BUG-4912: a relay asks its window
        (the bound or attached one, else the only one open); without an answer the list is empty and a note says why."""
        from .app_endpoint import AppClient, addon_list, find_app_endpoint, find_app_endpoints
        try:
            app = _loaded_app()
            if app is not None:
                return addon_list(app)
            pid = self.window_pid(None)
            if pid is None and self.live is not None:
                pid = self._session_owner(self.live.session_id)
            if pid is None:
                windows = find_app_endpoints()
                endpoint = windows[0] if len(windows) == 1 else None
            else:
                endpoint = find_app_endpoint(pid)
            if endpoint is None:
                return {"addons": [], "addons_note": "Not known: this server is connected to no FoamCAD window, and the "
                                                     "window keeps the add-ons."}
            client = AppClient(endpoint)
            try:
                return client.call("addons")
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001 - an older or busy window: capabilities must still answer
            return {"addons": [], "addons_note": f"Not known: the FoamCAD window did not tell its add-ons ({exc})."}

    def files_call(self, name, args):
        """PLAN-032 F2: document_list / project_folder, answered by the window named, bound or attached to, else by
        the only FoamCAD window; with no window, here."""
        from .app_endpoint import AppClient, file_list, find_app_endpoint, find_app_endpoints, project_folder
        from .errors import CadApiError, ErrorCode
        from ..support.closed_window import ClosedWindow
        args = dict(args)
        pid = self.window_pid(args.pop("pid", None))
        if pid is None and self.live is not None:
            pid = self._session_owner(self.live.session_id)
        if pid is None and self.live is None:
            pid = getattr(self, "closed_in", None)  # the window connected to, or last closed in
        if pid is None:
            windows = find_app_endpoints()
            endpoint = windows[0] if len(windows) == 1 else None
        else:
            endpoint = find_app_endpoint(pid)
            if endpoint is None:
                raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No FoamCAD app endpoint for process {pid}; turn on "
                                  "Edit > Preferences > FoamCAD > Allow agent sessions automatically")
        if endpoint is None:
            if name == "project_folder":
                return project_folder(args.get("path"))
            # BUG-4912: a relay does not load the kernel to look; it reads the window's files
            app = _loaded_app() or ClosedWindow(_product_version())
            result = file_list(app, args.get("scope"))
            if getattr(app, "note", ""):
                result["note"] = app.note
            return result
        client = AppClient(endpoint)
        try:
            return client.call("files" if name == "document_list" else "project", **args)
        finally:
            client.close()

    @staticmethod
    def _active_document(client, pid):
        """BUG-4414: with no document attached, document_save/close default to the window's active document."""
        from .errors import CadApiError, ErrorCode
        rows = client.call("list")["documents"]
        if not rows:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"FoamCAD process {pid} has no open document")
        return next((row for row in rows if row.get("active")), rows[0])["document"]

    def window_state(self, args):
        """BUG-4415: ui_state with no session attached reads the server's window (the bound one, else the one whose
        attached document was just closed) through one of its live document sessions, the active document's first,
        without attaching, so ``documents`` lists every open document. None when there is no such window."""
        from .app_endpoint import AppClient, find_app_endpoint
        from .session import SessionClient
        pid = self.window_pid(None)
        pid = getattr(self, "closed_in", None) if pid is None else pid
        endpoint = find_app_endpoint(pid) if pid is not None else None
        if endpoint is None:
            return None
        client = AppClient(endpoint)
        try:
            rows = client.call("list")["documents"]
        finally:
            client.close()
        for row in sorted(rows, key=lambda row: not row.get("active")):
            if row.get("session_id") and self._session_owner(row["session_id"]) == pid:  # BUG-3999: this window's
                live = SessionClient(row["session_id"])
                try:
                    return {**live.input("ui_state", args), "attached": False}
                finally:
                    live.close()
        return None

    def headless_document(self, method, args):
        """BUG-2826: document_* with no window (no pid, not attached). This server's own document saves through
        DOC.SAVE / DOC.SAVE_AS; create, open and close are refused saying why and what to do instead."""
        import uuid
        from ..facade import Actor, Command, Source
        from .app_endpoint import _same_path
        from .errors import CadApiError, ErrorCode
        facade = self.service.facade
        document = facade.document
        name = str(getattr(document, "Name", "") or "")
        if method in ("create", "open"):
            held = f" and works on its own document {name!r}" if name else ""
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              f"document_{method} opens a document in a FoamCAD window; this headless server has no "
                              f"window{held}. Pass pid (session_list names the windows) or session_attach first")
        if document is None:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              f"document_{method}: this headless server holds no document (--metadata-only)")
        wanted = args.get("document")
        if wanted is not None and wanted not in (name, getattr(document, "Label", "")):
            raise CadApiError(ErrorCode.MISSING_REFERENCE,
                              f"No open document named {wanted!r}; this headless server holds only {name!r}")
        if method == "close":
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              f"This headless server works on {name!r} and cannot close it (it would hold no "
                              "document); save it with document_save and stop the server, or session_attach to a "
                              "FoamCAD window to close documents there")
        path, current = args.get("path"), str(getattr(document, "FileName", "") or "")
        if path is not None and current and _same_path(path, current):
            path = None  # BUG-2261: saving to the current file is a plain Save
        if path is None:
            if not current:
                raise CadApiError(ErrorCode.INVALID_INPUT,
                                  f"{name!r} has never been saved; give an absolute .foamcad path")
            operation, params = "DOC.SAVE", {}
        else:
            if not path.lower().endswith((".foamcad", ".fcstd")):
                raise CadApiError(ErrorCode.INVALID_INPUT, "save path must be an absolute .foamcad path")
            if not os.path.isdir(os.path.dirname(path)):
                raise CadApiError(ErrorCode.MISSING_REFERENCE, f"No such folder: {os.path.dirname(path)}")
            operation, params = "DOC.SAVE_AS", {"path": path, "overwrite": True}  # as document_save in a window
        outcome = facade.execute(Command(command_id=operation, actor=Actor.AGENT, source=Source.API,
                                         expected_revision=facade.head, idempotency_key=str(uuid.uuid4()),
                                         params=params))
        if not outcome.succeeded:
            raise CadApiError(ErrorCode.EXPORT_FAILURE,
                              f"Saving {name!r} failed: {outcome.message or outcome.status.value}",
                              details={"document": name, "path": path or current})
        from .app_endpoint import foammesh_check
        app = sys.modules.get("FoamApp")
        return {"document": name, "file_path": str(document.FileName), "saved": True, "revision": str(facade.head),
                **foammesh_check(app, name, str(document.FileName))}

    def step_hold(self, row, args, meta):
        """BUG-5244: *args* with this call's own hold for shown steps, which a client may also send in `_meta`; it is
        checked here. Without one, none while the person does not watch (Erevnaa.AI)."""
        from .app_endpoint import agent_work
        if show_steps.ARGUMENT not in row[2]:
            return args
        given = args.get(show_steps.ARGUMENT)
        if given is None and isinstance(meta, dict):
            given = meta.get(show_steps.META)
        if given is None and not agent_work()[1]:
            given = 0  # BUG-5246: the person chose not to watch
        return args if given is None else {**args, show_steps.ARGUMENT: show_steps.checked_seconds(given)}

    def after_person(self, request_id):
        """BUG-5246: the answer to a change asked for while the person's own Assistant is changing FoamCAD: the change
        is never made, as the model is no longer what the agent read. Waits for the person to finish, 20 s at most."""
        from .app_endpoint import agent_work
        from .errors import CadApiError, ErrorCode
        end = time.monotonic() + HOLD_WAIT
        code, text = ErrorCode.BUSY_DOCUMENT, HOLD_LASTS
        while time.monotonic() < end:
            if request_id in self.cancelled:
                code, text = ErrorCode.CANCELLATION_COMPLETE, HOLD_CANCELLED
                break
            if not agent_work()[0]:
                text = HOLD_ENDED
                break
            time.sleep(HOLD_LOOK)
        payload = _error_payload(CadApiError(code, text, retryable=code is ErrorCode.BUSY_DOCUMENT))
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "content": [{"type": "text", "text": json.dumps(payload, default=str)}], "structuredContent": payload,
            "isError": True}}

    def dispatch(self, message):
        request_id = message.get("id") if isinstance(message, dict) else None
        def error(code, text):
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": text}}
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return error(-32600, "Invalid JSON-RPC request")
        method = message["method"]
        if not isinstance(message.get("params", {}), dict):
            return error(-32602, "Parameters must be an object")
        if request_id is None:
            return None
        if method == "initialize":
            self.initialized = True
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}},
                      "serverInfo": {"name": "FoamCAD", "version": _product_version()}}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return error(-32002, "Initialize the MCP connection first")
        elif method == "tools/list":
            result = {"tools": [{"name": name, "description": description,
                                  "inputSchema": {"type": "object", "properties": row[2], "required": list(_required(row)), "additionalProperties": False}}
                                 for row in TOOLS for name, description in [row[:2]]]}
        elif method == "resources/list":
            facade = self.service.facade
            ids = sorted(set(facade._handlers) | set(_queries(facade).query_ids()))
            result = {"resources": [{"uri": "foamcad://operations/" + op, "name": op, "mimeType": "application/json"} for op in ids]}
        elif method == "resources/read":
            uri = message.get("params", {}).get("uri")
            if not isinstance(uri, str) or not uri.startswith("foamcad://operations/"):
                return error(-32602, "Unknown resource")
            try:
                value = operation_resource(self.service.facade, uri.removeprefix("foamcad://operations/"))
            except KeyError:
                return error(-32002, "Resource not found")
            result = {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(value, allow_nan=False)}]}
        elif method == "tools/call":
            params = message.get("params", {})
            name, args = params.get("name"), params.get("arguments", {})
            if name not in {row[0] for row in TOOLS}:
                return error(-32602, "Unknown tool")
            row = next(row for row in TOOLS if row[0] == name)
            problem = argument_problem(row, args)
            if problem is not None:
                reply = error(-32602, problem[0])
                reply["error"]["data"] = problem[1]
                return reply
            if not _finite(args):
                return error(-32602, "Tool arguments must not contain NaN or Infinity")
            if waits_for_person(name, args):
                from .app_endpoint import agent_work
                if agent_work()[0]:
                    if self.later is None:
                        return self.after_person(request_id)
                    self.later(lambda: self.after_person(request_id))  # a read asked for meanwhile does not wait
                    return None
            try:
                args = self.step_hold(row, args, params.get("_meta"))
                if (self.resolve is not None and not self.hand_detached and self.bound_pid is None
                        and name not in ("session_list", "session_attach", "session_detach")):
                    self.follow_host()
                if (self.resolve is not None and not self.hand_detached and self.launch is None
                        and self.live is None and self.pending is None and not getattr(self, "empty_window", None)
                        and name not in ("session_list", "session_attach", "session_detach")):
                    self.unavailable = None  # hosted: choose again, so a FoamCAD tab opened since is found
                    self.start_launch(self.resolve)
                if self.launch is not None and name not in ("session_list", "session_attach", "session_detach"):
                    self.finish_launch()
                if self.unavailable and self.live is None and (
                        name not in _SESSIONLESS
                        or (name.startswith(("app_", "document_")) and args.get("pid") is None)):
                    from .errors import CadApiError, ErrorCode
                    raise CadApiError(ErrorCode.INTERNAL_FAILURE, self.unavailable)
                self.drop_gone_live()
                self.check_live_owner()
                refuse_relative_paths(name, args)  # BUG-2910: before any route, attached or headless
                if self.pending is not None and name not in ("session_list", "session_attach", "session_detach"):
                    self.attach_pending()
                    self.check_live_owner()
                if getattr(self, "empty_window", None) and self.live is None and name not in _NO_DOCUMENT:
                    self.attach_window()
                elif self.live is None and getattr(self, "closed_in", None) and name not in _NO_DOCUMENT:
                    self.follow_window()  # D-B025-6
                if self.live is not None and name in _LIVE_WORKFLOW:
                    # Attached: recipes live in the GUI document, on its owner thread.
                    value = self.live.workflow(_LIVE_WORKFLOW[name],
                                               {**args, "preview": True} if name == "workflow_preview" else args)
                elif self.live is not None and name.startswith('execution_'):
                    from .errors import CadApiError, ErrorCode
                    raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                                      "execution_* is not available while attached to a live session: session_execute "
                                      "is recorded as it runs; call session_detach to use durable execution")
                elif name == 'capabilities':
                    from .discovery import discover, summary
                    facade = self.service.facade
                    bound = set(facade._handlers) | set(_queries(facade).query_ids())
                    views = discover(facade.capabilities(), facade._policy, bound=bound, family=args.get('family'),
                                     automation_safe_only=bool(args.get('automation_safe_only')))
                    asked = str(args.get('search') or '').strip()
                    if asked:
                        from .discovery import search
                        queries = _queries(facade)
                        views = search(views, asked, facade._handlers,
                                       {i: queries.spec(i).summary for i in queries.query_ids()})
                    if args.get('compact'):  # BUG-3540: the full list is ~94 KB for one family
                        from .discovery import compact
                        value = {'operations': compact(views, facade._handlers), 'summary': summary(views)}
                    else:
                        value = {'operations': [v.to_dict() for v in views], 'summary': summary(views),
                                 'input_tools': self.input_state()}
                    if asked and not views:
                        value['hint'] = (f"No operation matches all the words of {asked!r}. Try fewer or other words "
                                         "(roof, wall, hole, join, wind tunnel), leave out family and "
                                         "automation_safe_only, or read workflow_examples for whole models.")
                    value.update(self.addons())  # PLAN-034 R3b: read only; installing is a GUI action
                elif name.startswith('execution_'):
                    method = {'execution_status': 'state'}.get(name, name.removeprefix('execution_'))
                    value = getattr(self.service.execution(), method)(**args)
                elif name == 'session_attach':
                    value = self.attach(args["session_id"], self.attach_pid(args["session_id"], args.get("pid")))
                elif name == 'session_detach':
                    self.hand_detached = True
                    value = self.detach()
                elif name == 'app_quit':
                    value = self.quit_app(args)
                elif name in ('document_create', 'document_open', 'document_save', 'document_close'):
                    value = self.document_call(name.removeprefix('document_'), args)
                elif name in ('document_list', 'project_folder'):
                    value = self.files_call(name, args)
                elif name == 'session_execute':
                    from .errors import CadApiError, ErrorCode
                    from .protocol import ApiRequest
                    from ..query import QUERIES
                    if self.live is None:
                        raise _no_session(name)
                    self.inflight = (request_id, args.get("request_id", ""))
                    try:
                        if args.get("operation_id") in QUERIES:
                            # W7-R-H-001: a QUERY.* id names a read model, not an operation; it is answered the
                            # way the query tool answers it (read-only, never through the mutation path).
                            value = self.live.query({"query_id": args["operation_id"],
                                                     "params": args.get("params") or {}})
                        else:
                            value = self.live.execute(ApiRequest.from_dict({**args, "session_id": self.live.session_id}),
                                                      wait=args.get("wait", True)).to_dict()
                    finally:
                        self.inflight = None
                elif name in ('session_job_status', 'session_cancel'):
                    from .errors import CadApiError, ErrorCode
                    if self.live is None:
                        raise _no_session(name)
                    ids = {key: str(args.get(key, "")) for key in ("job_id", "request_id")}
                    if name == 'session_job_status':
                        value = self.live.job_status(**ids)
                    elif not any(ids.values()):
                        raise CadApiError(ErrorCode.INVALID_INPUT, "session_cancel needs a job_id or request_id")
                    else:
                        value = self.live.cancel_job(**ids)
                elif name == 'view_capture':
                    from .errors import CadApiError, ErrorCode
                    validate_view_capture(args)
                    if self.live is None:
                        # No window: an exact camera (or a fitted preset) is drawn by the headless renderer
                        # through CAD.CAMERA.RENDER; anything that needs the live viewer is refused with why.
                        import uuid
                        from ..facade import Actor, Command, Source
                        from .capture_headless import can_render_headless, render_params
                        if not can_render_headless(args):
                            if "setup" not in args and args.get("target", "view") != "window":
                                render_params(args)  # raises with the specific reason
                            raise _no_session(name)
                        # BUG-2300: the workflow service has no single-command call; the render goes to the facade
                        facade = self.service.facade
                        outcome = facade.execute(Command(
                            command_id="CAD.CAMERA.RENDER", actor=Actor.AGENT, source=Source.API,
                            expected_revision=facade.head, idempotency_key=str(uuid.uuid4()),
                            params=render_params(args)))
                        if not outcome.succeeded:
                            raise CadApiError(ErrorCode.INVALID_INPUT, outcome.message or outcome.status.value)
                        value = next((a.payload for a in outcome.artifacts if a.kind == "camera_render"),
                                     {"path": args["path"]})
                    else:
                        if "setup" in args:
                            from .view_tools import validate_setup
                            validate_setup(args["setup"])
                        value = self.live.capture(args)
                elif name in tool_hooks.names():  # PLAN-028: one module's tool, in the GUI session or headless
                    tool_hooks.validate(name, args)
                    value = (self.live.extension_tool(name, args) if self.live is not None
                             else tool_hooks.run(tool_hooks.HeadlessContext(self.service.facade), name, args))
                elif name in VIEW_TOOLS and self.live is None and name in HEADLESS_SCENE_TOOLS:
                    # BUG-4303: a scene setting or light is a document command; headless runs it on its facade
                    from .capture_headless import scene_call
                    from .view_tools import validate
                    value = scene_call(name, validate(name, args), lambda operation_id, params:
                                       tool_hooks.HeadlessContext(self.service.facade).command(operation_id, params))
                elif name in VIEW_TOOLS:
                    from .errors import CadApiError, ErrorCode
                    from .view_tools import validate
                    if self.live is None:
                        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                                          f"{name} changes a live FoamCAD 3D view; no GUI session is attached "
                                          "(call session_list, then session_attach). A headless server has no view")
                    value = self.live.view(name, validate(name, args))
                elif name in INPUT_TOOLS:
                    from .errors import CadApiError, ErrorCode
                    from .input_tools import disabled_error, enabled, validate
                    if not enabled():
                        raise disabled_error("this MCP server")
                    if self.live is None:
                        value = self.window_state(validate(name, args)) if name == "ui_state" else None  # BUG-4415
                        if value is None:
                            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                                              f"{name} drives a live FoamCAD window; no GUI session is attached "
                                              "(call session_list, then session_attach). A headless server has no GUI")
                    else:
                        value = self.live.input(name, validate(name, args))
                elif name in ("proposal_submit", "proposal_status"):
                    from .errors import CadApiError, ErrorCode
                    from .protocol import ApiRequest
                    if self.live is None:
                        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                                          f"{name} needs a live FoamCAD GUI session, where a user confirms the "
                                          "proposal (call session_list, then session_attach)")
                    if name == "proposal_status":
                        value = self.live.proposals(str(args.get("proposal_id", "")))
                    else:
                        request = ApiRequest.from_dict({k: v for k, v in args.items() if k != "rationale"}
                                                       | {"session_id": self.live.session_id})
                        value = self.live.propose(request, str(args.get("rationale", "")))
                elif name == 'document_inspect' and self.live is not None:
                    value = self.live.inspect()
                elif name == 'document_inspect':
                    value = self.service.inspect()
                elif name in ('workflow_export', 'workflow_open_bundle', 'workflow_edit', 'workflow_suppress'):
                    method = {'workflow_export': 'export_bundle', 'workflow_open_bundle': 'open_bundle', 'workflow_edit': 'edit', 'workflow_suppress': 'suppress'}[name]
                    before = self.service.facade
                    value = getattr(self.service, method)(**args)
                    if self.service.facade is not before:
                        # BUG-2822: the server now works on a branch document; the reply says which, as attached
                        value = {**value, "document": self.service.facade.document.Name,
                                 "session_id": getattr(self.service, "session_id", "standalone"),
                                 "previous_document": getattr(before.document, "Name", ""),
                                 "previous_document_preserved": True}
                elif name == "workflow_state":
                    value = self.service.state()
                elif name == "workflow_examples":
                    value = {"recipes": {key: [step.to_dict() for step in steps] for key, steps in _examples().items()}}
                elif name == "workflow_checkpoint":
                    value = self.service.located(self.service.checkpoint(**args))
                elif name == "workflow_restore":
                    value = self.service.restore_checkpoint(**args)
                elif name == "workflow_put":
                    value = self.service.put(**args)
                elif name == "reference_resolve" and self.live is not None:
                    query = dict(args)
                    value = self.live.resolve(query, query.pop("expected_revision", ""))
                elif name == "reference_resolve":
                    from .references import resolve_reference
                    query = dict(args)
                    value = resolve_reference(self.service.facade.document, query, facade=self.service.facade,
                                              expected_revision=query.pop("expected_revision", None))
                elif name == "query" and self.live is not None:
                    value = _query_code(self.live.query(args))
                elif name == "query":
                    from ..facade import Actor, Source
                    from ..query import Query
                    from ..semantic.ids import SemanticId
                    as_of = SemanticId.parse(args["as_of"]) if args.get("as_of") else None
                    value = _query_code(_queries(self.service.facade).execute(
                        Query(args["query_id"], Actor.AGENT, Source.API, params=args.get("params", {}),
                              as_of=as_of)).to_dict())
                elif name == "session_list":
                    from .session import list_active_sessions
                    # BUG-072: session_attach reads the token from the discovery file itself.
                    # BUG-4369: a bound server lists only its window's sessions, the ones session_attach accepts.
                    bound = getattr(self, "bound_pid", None)
                    value = {"sessions": [{k: v for k, v in meta.items() if k != "auth_token"}
                                          for meta in list_active_sessions()
                                          if bound is None or meta.get("pid") == bound]}
                elif name == "session_status" and self.live is not None:
                    value = {**self.live.status(), "attached": True}
                elif name == "session_status":
                    value = {
                        "session_id": getattr(self.service, "session_id", "standalone"),
                        "owner_mode": getattr(self.service, "owner_mode", "headless"),
                        "revision": str(self.service.facade.head),
                    }
                elif name == "model_rebuild":
                    args.pop(show_steps.ARGUMENT, None)  # headless: no window shows anything
                    value = self.service.rebuild(**args)
                elif name == "geometry_export_step" and self.live is not None:
                    value = self.live.export_step(args)  # BUG-035: the attached document, not this process's
                elif name == "geometry_export_step":
                    from .handoff import export_document_step
                    extra = {k: args[j] for k, j in (("names", "objects"), ("filename", "filename")) if args.get(j)}  # BUG-2308
                    value = export_document_step(self.service.facade.document, args["directory"],
                                                 str(self.service.facade.head), **extra)
                elif name == "geometry_render_outline":
                    from .render_outline import render_outline, validate as validate_outline
                    validate_outline(args)
                    value = (self.live.render_outline(args) if self.live is not None
                             else render_outline(self.service.facade, args))
                else:
                    args.pop(show_steps.ARGUMENT, None)
                    value = self.service.run(**args, preview=name == "workflow_preview")
                result = {"content": [{"type": "text", "text": json.dumps(value, allow_nan=False)}],
                          "structuredContent": value, "isError": failed_result(name, value)}
            except Exception as exc:
                payload = _error_payload(exc, args)
                result = {"content": [{"type": "text", "text": json.dumps(payload, default=str)}], "structuredContent": payload, "isError": True}
        else:
            return error(-32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _dialog_titles(pid):
    """Visible top-level window titles of *pid* other than its main window (BUG-246).

    A modal dialog at startup (Document Recovery, a migration prompt) holds the
    window until a human answers it; naming it tells the user what to close.
    """
    if not pid or sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    titles = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            text = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, text, 256)
            owned = bool(user32.GetWindow(hwnd, 4))  # GW_OWNER
            style, ex_style = user32.GetWindowLongW(hwnd, -16), user32.GetWindowLongW(hwnd, -20)
            if _is_dialog(text.value, owned, style, ex_style):  # GWL_STYLE, GWL_EXSTYLE
                titles.append(text.value)
        return True

    user32.EnumWindows(visit, 0)
    return titles


def _is_dialog(title, owned, style, ex_style):
    """BUG-2347: a dialog is told from the main window by its window kind, not its title.

    A dialog has an owner window (a parented Qt dialog) or no minimize box (a parentless message
    box); the main window is unowned with one. Tool windows (floating docks) never block.
    """
    return bool(title) and not ex_style & 0x80 and (owned or not style & 0x20000)


def _hold_process(pid):
    """BUG-2347: a SYNCHRONIZE handle on *pid*, so its exit is seen even after Windows reuses the pid."""
    if not pid or sys.platform != "win32":
        return None
    import ctypes
    return ctypes.WinDLL("kernel32", use_last_error=True).OpenProcess(0x00100000, False, pid) or None


def _process_running(pid, handle=None):
    """Whether process *pid* (or the one *handle* holds) is alive; never signals it (os.kill would terminate it on Windows)."""
    if handle is not None:
        import ctypes
        return ctypes.WinDLL("kernel32", use_last_error=True).WaitForSingleObject(handle, 0) == 0x102
    if sys.platform != "win32":
        import os
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running
    finally:
        kernel32.CloseHandle(handle)


def serve(service, input_stream=None, output_stream=None):
    source, target = input_stream or sys.stdin, output_stream or sys.stdout
    server = Server(service)
    server.unavailable = getattr(service, "unavailable", None)
    if getattr(service, "attach_session", None):
        wait = getattr(service, "session_wait", 0)
        if wait:  # BUG-125: answer the handshake now, attach on the first tool call
            import time
            server.pending = (service.attach_session, time.monotonic() + wait, getattr(service, "session_pid", None))
            server.pending_process = _hold_process(server.pending[2])
        else:
            server.attach(service.attach_session, server.bound_pid)
    if getattr(service, "launcher", None):  # BUG-2727: the handshake is answered before any FoamCAD is looked for
        from .app_endpoint import HOST_WINDOW_FILE_ENV, HOSTED_ENV
        if os.environ.get(HOSTED_ENV) == "1" or os.environ.get(HOST_WINDOW_FILE_ENV):
            server.resolve = service.launcher  # Erevnaa.AI: the agent connects long before its FoamCAD tab opens
        else:
            server.start_launch(service.launcher)
    recovery = getattr(service, "recovery", None)  # BUG-2721: only in a supervised kernel child
    if recovery is not None:
        recovery.start(service, target)
    # Plan 4.1: a reader thread, so notifications/cancelled reaches a running call.
    lines = queue.Queue()

    def read():
        try:
            for line in source:
                if '"notifications/cancelled"' in line:
                    try:
                        message = _loads(line)
                        if message.get("method") == "notifications/cancelled" and "id" not in message:
                            server.cancel(message.get("params", {}).get("requestId"))
                            continue
                    except Exception as exc:  # a notification has no reply; log it
                        print(f"notifications/cancelled not applied: {exc}", file=sys.stderr)
                        continue
                lines.put(line)
        finally:
            lines.put(None)

    writing, waiting = threading.Lock(), []

    def write(response):
        with writing:
            target.write(json.dumps(response, allow_nan=False) + "\n")
            target.flush()

    def later(answer):
        waiting[:] = [thread for thread in waiting if thread.is_alive()]
        waiting.append(threading.Thread(target=lambda: write(answer()), daemon=True, name="FoamCAD-MCP-person-first"))
        waiting[-1].start()

    server.later = later
    threading.Thread(target=read, daemon=True, name="FoamCAD-MCP-stdin").start()
    for line in iter(lines.get, None):
        try:
            message = _loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                response = server.dispatch(message)
                if recovery is not None:
                    recovery.after(message, service)
        except (ValueError, TypeError) as exc:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error", "data": str(exc)}}
        if response is not None:
            write(response)
    for thread in waiting:  # as a running call, it is answered before the server ends
        thread.join()


#: BUG-2908: JSON-RPC server error for a server that cannot serve at all (implementation-defined range).
SERVER_REFUSED = -32000


def serve_refusal(reason, input_stream=None, output_stream=None):
    """BUG-2908: a server that cannot start (another server owns its checkpoint folder) answers every request,
    initialize included, with a JSON-RPC error naming the reason, until the client closes the connection."""
    source, target = input_stream or sys.stdin, output_stream or sys.stdout
    for line in source:
        try:
            message = _loads(line)
        except (ValueError, TypeError) as exc:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error",
                                                                 "data": str(exc)}}
        else:
            if not isinstance(message, dict) or message.get("id") is None:
                continue  # a notification has no reply
            response = {"jsonrpc": "2.0", "id": message["id"],
                        "error": {"code": SERVER_REFUSED, "message": reason, "data": {"reason": "host_locked"}}}
        target.write(json.dumps(response) + "\n")
        target.flush()


def _service_from_arguments():
    import argparse
    from ..facade import Facade
    from ..capability import CapabilityRegistry
    from ..revision import RevisionGraph, OperationJournal
    from ..revision.persistence import load_from_document as load_regions
    from ..semantic import RegionTable
    from .persistence import load_from_document
    from .workflow import WorkflowService
    parser = argparse.ArgumentParser(description="FoamCAD governed workflow MCP server")
    parser.add_argument("--document")
    parser.add_argument("--checkpoints")
    parser.add_argument("--metadata-only", action="store_true", help="Protocol and semantic commands only; no CAD kernel")
    parser.add_argument("--session", help="Attach to this live GUI session (IE-04); implies --metadata-only locally")
    parser.add_argument("--session-wait", type=float, default=0,
                        help="Seconds the first tool call waits for --session to be published (BUG-125)")
    parser.add_argument("--session-pid", type=int, help="FoamCAD process publishing --session; its exit ends the wait")
    parser.add_argument("--unavailable", metavar="MESSAGE",
                        help="The launcher found no usable FoamCAD: serve the handshake and answer every tool "
                             "call with MESSAGE, so the client shows the cause instead of 'Connection closed'")
    parser.add_argument("--launcher", metavar="SCRIPT",
                        help="Launch-FoamCAD-MCP.ps1: run it with -Gui -Resolve after the handshake to choose or start "
                             "the FoamCAD window (BUG-2727); --document is then the file to open in that window")
    parser.add_argument("--launcher-pid", type=int, help="the FoamCAD window --launcher attaches to (-ProcessId)")
    parser.add_argument("--recovery", help=argparse.SUPPRESS)  # BUG-2721: set by Host/mcp_supervisor.py
    args = parser.parse_args()
    document = recovery = None
    if not args.metadata_only and not args.session and not args.unavailable and not args.launcher:
        import FoamApp
        from ..cad.occt_threads import cap_occt_threads
        cap_occt_threads()  # BUG-315: bounded memory in long sessions
        if args.recovery:
            from .recovery import Recovery
            recovery = Recovery(args.recovery)
            document = recovery.open(FoamApp.openDocument)  # the last recovery point, after a kernel crash
        if document is None:
            document = FoamApp.openDocument(args.document) if args.document else FoamApp.newDocument("AgentModel")
    graph, journal = load_from_document(document)
    facade = Facade(graph=graph if graph is not None else RevisionGraph(root_actor="agent"),
                    journal=journal if journal is not None else OperationJournal(),
                    regions=load_regions(document) if document is not None else RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=document)
    from .discovery import register_families
    register_families(facade)
    service = WorkflowService(facade, args.checkpoints)
    service.attach_session = args.session
    service.session_wait, service.session_pid = args.session_wait, args.session_pid
    service.unavailable = args.unavailable
    service.launcher_arguments = (args.launcher, args.document, args.launcher_pid) if args.launcher else None
    service.recovery = recovery
    if args.checkpoints:
        from .execution import acquire_host_lock
        service._host_lock = acquire_host_lock(args.checkpoints)
    return service


def main(launcher=None):
    """*launcher*: Host/mcp_entry.py's ``run_launcher`` (BUG-2727); this package starts no process itself."""
    # OCCT/FoamCAD may print through the C runtime, bypassing Python's redirect.
    # Keep a private protocol descriptor and redirect process stdout to stderr.
    import os
    from ..support import project_files
    project_files.start()  # PLAN-032 E: FOAMCAD_PROJECT_DIR, set by the program this server was started from
    # PLAN-038 F-15-1: JSON-RPC is UTF-8; the code page of the machine garbled letters beyond ASCII
    sys.stdin.reconfigure(encoding="utf-8", errors="surrogateescape")
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    from .execution import HostLocked
    try:
        with contextlib.redirect_stdout(sys.stderr):
            service = _service_from_arguments()
    except HostLocked as exc:  # BUG-2908: say why over JSON-RPC, not only on stderr before the handshake
        print(f"FoamCAD MCP server refused: {exc}", file=sys.stderr)
        try:
            if any(argument.split("=", 1)[0] == "--recovery" for argument in sys.argv[1:]):
                # F-15-3: Host/mcp_supervisor.py waits for this line before it reads the client; without it nothing
                # is answered and neither process ends when the client leaves
                protocol.write(json.dumps({"foamcad/ready": {"refused": True}}) + "\n")
                protocol.flush()
            serve_refusal(str(exc), output_stream=protocol)
        finally:
            protocol.close()
        sys.exit(1)
    if service.launcher_arguments:
        service.launcher = lambda: launcher(*service.launcher_arguments)
    try:
        serve(service, output_stream=protocol)
    finally:
        protocol.close()


if __name__ == "__main__":
    main()
