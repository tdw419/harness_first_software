"""Declarative UI organ renderer (r8).

A locked-catalog, validate-then-render prototype of the A2UI
principle: a JSON spec describes a widget tree, a strict schema
validator gates it against a LOCKED widget catalog and an action
allowlist, and only then does render_surface() build real Tkinter
widgets onto a mounted tab. The host binary never restarts, and no
spec field ever reaches eval/exec or the Tcl interpreter as a command.

Laws:
  * validate BEFORE render — on any rejection, zero widgets exist.
  * The widget catalog is locked: seven types, fixed prop keys per
    type. Unknown anything is a DeclarativeSchemaError, not a warning.
  * Actions are opaque NAMES resolved against a host-supplied dict of
    registered Python callables, pre-gated by validate_spec against
    the same allowlist. A spec can never name a callable the host
    did not register, and never carries code, only references.
  * Depth is capped at MAX_DEPTH, nodes at MAX_NODES so a hostile or
    buggy spec cannot blow the Tk stack or the frame budget.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import tkinter as tk
from tkinter import ttk

SCHEMA_VERSION = "1.0"
MAX_DEPTH = 8
MAX_NODES = 128

# Locked catalog — adding a type is a schema change, not a rendering
# convenience. Deliberately NO canvas, NO text-with-command, nothing
# that accepts Tcl command strings.
WIDGET_CATALOG = {
    "frame", "label", "button", "entry", "text", "menubutton", "separator",
}

# Locked prop keys per catalog type. "action" only on the two widget
# types that trigger host behavior.
ALLOWED_PROPS: dict[str, set[str]] = {
    "frame": {"title", "padding"},
    "label": {"text", "width", "name"},
    "button": {"text", "width", "name", "action"},
    "entry": {"width", "name"},
    "text": {"width", "height", "name"},
    "menubutton": {"text", "width", "name", "action"},
    "separator": {"orient"},
}

# Built-in starter gallery (r11). Every spec validates against the GUI
# host's allowlisted organ actions (copy/cut/paste/clear/log_event/
# refresh_status — see HarnessGui.organ_actions) and renders through the
# same locked catalog. Nothing here carries code, only action NAMES.
STARTER_SPECS: dict[str, dict] = {
    "File / Edit Toolbar": {
        "version": SCHEMA_VERSION,
        "type": "frame",
        "props": {"title": "File / Edit Toolbar", "padding": 8},
        "children": [
            {"type": "menubutton", "props": {"text": "File",
                                             "action": "log_event"}},
            {"type": "menubutton", "props": {"text": "Edit",
                                             "action": "log_event"}},
            {"type": "separator", "props": {"orient": "horizontal"}},
            {"type": "button", "props": {"text": "Cut",
                                         "action": "cut"}},
            {"type": "button", "props": {"text": "Copy",
                                         "action": "copy"}},
            {"type": "button", "props": {"text": "Paste",
                                         "action": "paste"}},
        ],
    },
    "Quick Notes Surface": {
        "version": SCHEMA_VERSION,
        "type": "frame",
        "props": {"title": "Quick Notes Surface", "padding": 8},
        "children": [
            {"type": "label", "props": {"text": "scratch notes — "
                                             "nothing leaves this organ"}},
            {"type": "text", "props": {"width": 40, "height": 6,
                                       "name": "notes"}},
            {"type": "button", "props": {"text": "Copy notes",
                                         "action": "copy"}},
            {"type": "button", "props": {"text": "Clear notes",
                                         "action": "clear"}},
            {"type": "button", "props": {"text": "Log draft saved",
                                         "action": "log_event"}},
        ],
    },
    "Blank Canvas": {
        "version": SCHEMA_VERSION,
        "type": "frame",
        "props": {"title": "Blank Canvas", "padding": 8},
        "children": [
            {"type": "label", "props": {"text": "empty canvas — edit the "
                                                "JSON spec in the Projects "
                                                "tab and hot-swap live"}},
            {"type": "entry", "props": {"width": 32, "name": "scratch"}},
            {"type": "button", "props": {"text": "Refresh status",
                                         "action": "refresh_status"}},
        ],
    },
}


class DeclarativeSchemaError(ValueError):
    """A spec violated the locked catalog / action allowlist."""


@dataclass
class MountedSurface:
    """Everything one render pass created — hot-swap and teardown eat
    this whole record."""
    widgets: list[tk.Widget] = field(default_factory=list)
    named: dict[str, tk.Widget] = field(default_factory=dict)

    @property
    def alive(self) -> bool:
        return bool(self.widgets) and all(
            int(w.winfo_exists()) == 1 for w in self.widgets)


def load_spec(text: str) -> dict:
    """Parse a JSON spec string. Malformed JSON is a schema error."""
    try:
        spec = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise DeclarativeSchemaError(f"spec is not valid JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise DeclarativeSchemaError("spec must be a JSON object")
    return spec


def _check_props(wtype: str, props) -> None:
    if props is None:
        return
    if not isinstance(props, dict):
        raise DeclarativeSchemaError(f"{wtype}: props must be an object")
    allowed = ALLOWED_PROPS[wtype]
    for key in props:
        if key not in allowed:
            raise DeclarativeSchemaError(
                f"{wtype}: unknown prop '{key}' (allowed: {sorted(allowed)})")


def validate_spec(spec, allowed_actions) -> int:
    """Validate recursively against the locked catalog. Returns the
    node count. Raises DeclarativeSchemaError on any violation —
    callers MUST treat that as zero-widgets-created."""
    if not isinstance(spec, dict):
        raise DeclarativeSchemaError("spec must be an object")
    if spec.get("version") != SCHEMA_VERSION:
        raise DeclarativeSchemaError(
            f"unsupported schema version {spec.get('version')!r} "
            f"(expected {SCHEMA_VERSION!r})")

    def walk(node, depth: int) -> int:
        if not isinstance(node, dict):
            raise DeclarativeSchemaError("widget node must be an object")
        wtype = node.get("type")
        if wtype not in WIDGET_CATALOG:
            raise DeclarativeSchemaError(
                f"unknown widget type {wtype!r} — locked catalog is "
                f"{sorted(WIDGET_CATALOG)}")
        if depth > MAX_DEPTH:
            raise DeclarativeSchemaError(
                f"nesting exceeds MAX_DEPTH={MAX_DEPTH}")
        _check_props(wtype, node.get("props"))
        count = 1
        action = node.get("props", {}).get("action") \
            if isinstance(node.get("props"), dict) else None
        if action is not None:
            if not isinstance(action, str) or action not in allowed_actions:
                raise DeclarativeSchemaError(
                    f"action {action!r} not in host allowlist — a spec "
                    "may only reference registered host callbacks")
        children = node.get("children", [])
        if children:
            if wtype != "frame":
                raise DeclarativeSchemaError(
                    f"{wtype} cannot have children (only frame)")
            if not isinstance(children, list):
                raise DeclarativeSchemaError("children must be a list")
            for child in children:
                count += walk(child, depth + 1)
        if count > MAX_NODES:
            raise DeclarativeSchemaError(
                f"spec exceeds MAX_NODES={MAX_NODES}")
        return count

    total = walk(spec, depth=1)
    if total > MAX_NODES:
        raise DeclarativeSchemaError(f"spec exceeds MAX_NODES={MAX_NODES}")
    return total


def _clean(props: dict, keys: tuple[str, ...]) -> dict:
    """Extract constructor kwargs from a props dict, dropping spec-only
    keys (name, action). Values pass straight to Tk options — Tk itself
    validates option types, and nothing here is ever a command string."""
    out = {}
    for key in keys:
        if key in props:
            out[key] = props[key]
    return out


def render_surface(parent, spec, actions) -> MountedSurface:
    """Validate, then build the widget tree under `parent`. Returns a
    MountedSurface tracking every created widget and named refs. On
    validation failure nothing is created."""
    validate_spec(spec, actions)

    surface = MountedSurface()

    def build(node, holder) -> tk.Widget:
        wtype = node["type"]
        props = node.get("props") or {}
        name = props.get("name")
        action = props.get("action")
        ctor_props = _clean(props, ("text", "width", "height",
                                    "orient", "padding"))
        if wtype == "frame":
            widget = ttk.Frame(holder, **ctor_props)
            widget.pack(fill="both", expand=True, padx=2, pady=2)
        elif wtype == "label":
            widget = ttk.Label(holder, **ctor_props)
            widget.pack(anchor="w", padx=4, pady=2)
        elif wtype == "button":
            callback = actions[action]        # validate_spec gated this
            widget = ttk.Button(holder, **ctor_props, command=callback)
            widget.pack(anchor="w", padx=4, pady=2)
        elif wtype == "entry":
            widget = ttk.Entry(holder, **ctor_props)
            widget.pack(fill="x", padx=4, pady=2)
        elif wtype == "text":
            widget = tk.Text(holder, **ctor_props)
            widget.pack(fill="both", expand=True, padx=4, pady=2)
        elif wtype == "menubutton":
            callback = actions[action]
            widget = ttk.Menubutton(holder, **ctor_props)
            # ttk.Menubutton has no -command option; bind the release
            widget.bind("<ButtonRelease-1>",
                        lambda _e, cb=callback: cb())
            widget.pack(anchor="w", padx=4, pady=2)
        elif wtype == "separator":
            widget = ttk.Separator(holder, **ctor_props)
            widget.pack(fill="x", padx=4, pady=4)
        else:                                  # unreachable: catalog locked
            raise DeclarativeSchemaError(f"unrenderable type {wtype!r}")
        surface.widgets.append(widget)
        if name:
            surface.named[name] = widget
        for child in node.get("children", []) or []:
            build(child, widget)
        return widget

    build(spec, parent)
    return surface
