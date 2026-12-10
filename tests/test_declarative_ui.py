"""Declarative UI organ (r8): a locked-catalog JSON spec renders onto a
mounted tab with zero restarts, zero eval/exec.

Laws:
  * validate_spec() rejects unknown widget types, unknown action names,
    over-deep trees, and malformed specs with DeclarativeSchemaError —
    and on ANY rejection zero widgets exist (validate-then-render).
  * mount_declarative_tab() creates real Tk widgets via the r3 organ
    API; allowlisted actions dispatch to registered Python callbacks.
  * update_declarative_tab() hot-swaps contents in place: old widgets
    destroyed, new widgets live, tab count unchanged (two-state gate).
  * unmount_tab() destroys every widget and leaves zero after() jobs
    ticking (two-state gate: the timer must fire BEFORE teardown).
"""
import json
import time

import pytest
import tkinter as tk
from tkinter import ttk

from harness_first.gui.app import HarnessGui
from harness_first.gui.declarative import (
    DeclarativeSchemaError,
    load_spec,
    render_surface,
    validate_spec,
)

from test_gui_app import make_app_tmp


def _toolbar_spec(label_text="decl toolbar"):
    """File/Edit-style toolbar: buttons + entry + text area."""
    return {
        "version": "1.0",
        "type": "frame",
        "props": {"title": "Decl Lab"},
        "children": [
            {"type": "label", "props": {"text": label_text}},
            {"type": "separator", "props": {"orient": "horizontal"}},
            {"type": "button", "props": {"text": "Copy", "action": "copy"}},
            {"type": "button", "props": {"text": "Cut", "action": "cut"}},
            {"type": "button", "props": {"text": "Paste", "action": "paste"}},
            {"type": "entry", "props": {"width": 24}},
            {"type": "text", "props": {"width": 30, "height": 4}},
            {"type": "menubutton", "props": {"text": "File", "action": "menu"}},
        ],
    }


def _toolbar_actions(log):
    return {
        "copy": lambda: log.append("copy"),
        "cut": lambda: log.append("cut"),
        "paste": lambda: log.append("paste"),
        "menu": lambda: log.append("menu"),
    }


ALLOWED = {"copy", "cut", "paste", "menu"}


# --- stage 1: schema rejection — zero widgets on failure ---------------------


@pytest.mark.parametrize("bad_type", ["exec", "shell", "eval", "tcl"])
def test_unknown_widget_type_rejected_zero_widgets(tk_root, bad_type):
    parent = ttk.Frame(tk_root)
    spec = {"version": "1.0", "type": "frame",
            "children": [{"type": bad_type, "props": {"text": "x"}}]}
    with pytest.raises(DeclarativeSchemaError):
        validate_spec(spec, ALLOWED)
    with pytest.raises(DeclarativeSchemaError):
        render_surface(parent, spec, {})
    assert parent.winfo_children() == []          # zero widgets created


def test_unknown_action_name_rejected(tk_root):
    spec = {"version": "1.0", "type": "frame",
            "children": [{"type": "button",
                          "props": {"text": "run", "action": "rm_rf"}}]}
    with pytest.raises(DeclarativeSchemaError, match="action"):
        validate_spec(spec, ALLOWED)


def test_excessive_depth_rejected():
    deep = {"version": "1.0", "type": "frame"}
    node = deep
    for _ in range(9):                # 9 nested frames under the root
        child = {"version": "1.0", "type": "frame", "children": []}
        node["children"] = [child]
        node = child
    with pytest.raises(DeclarativeSchemaError, match="MAX_DEPTH"):
        validate_spec(deep, ALLOWED)


def test_malformed_json_rejected():
    with pytest.raises(DeclarativeSchemaError):
        load_spec("{not json at all")


def test_missing_version_or_type_rejected():
    for bad in [{"type": "frame"},
                {"version": "1.0"},
                {"version": "2.0", "type": "frame"},
                "a string",
                [1, 2, 3]]:
        with pytest.raises(DeclarativeSchemaError):
            validate_spec(bad, ALLOWED)


def test_unknown_prop_key_rejected():
    spec = {"version": "1.0", "type": "label",
            "props": {"text": "ok", "command": "dangerous"}}
    with pytest.raises(DeclarativeSchemaError, match="prop"):
        validate_spec(spec, ALLOWED)


def test_too_many_nodes_rejected():
    spec = {"version": "1.0", "type": "frame",
            "children": [{"type": "label", "props": {"text": str(i)}}
                         for i in range(200)]}
    with pytest.raises(DeclarativeSchemaError, match="MAX_NODES"):
        validate_spec(spec, ALLOWED)


# --- stage 2: live zero-restart mount ----------------------------------------


def test_mount_declarative_tab_live_zero_restart(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        tabs_before = len(app.notebook.tabs())
        log: list[str] = []
        surface = app.mount_declarative_tab(
            "decl", _toolbar_spec(), _toolbar_actions(log))
        assert len(app.notebook.tabs()) == tabs_before + 1
        assert len(surface.widgets) == 9              # root frame + label+sep+3btn+entry+text+menu
        assert set(surface.named) == set()            # nothing named in this spec
        for w in surface.widgets:
            assert int(w.winfo_exists()) == 1

        # allowlisted dispatch: invoke the real Tk buttons
        buttons = [w for w in surface.widgets if isinstance(w, ttk.Button)]
        assert len(buttons) == 3
        texts = sorted(b.cget("text") for b in buttons)
        assert texts == ["Copy", "Cut", "Paste"]
        for b in buttons:
            b.invoke()
        assert sorted(log) == ["copy", "cut", "paste"]

        # non-allowlisted action name can never be attached, even later
        with pytest.raises(DeclarativeSchemaError):
            app.mount_declarative_tab(
                "decl2", _toolbar_spec(), {"copy": lambda: None})
    finally:
        app.close()


def test_hot_swap_in_place_two_state(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        tabs_before = len(app.notebook.tabs())
        log: list[str] = []
        old = app.mount_declarative_tab(
            "swap", _toolbar_spec("before"), _toolbar_actions(log))
        old_labels = [w for w in old.widgets if isinstance(w, ttk.Label)]
        assert len(old_labels) == 1 and old_labels[0].cget("text") == "before"

        new = app.update_declarative_tab(
            "swap", _toolbar_spec("after"), _toolbar_actions(log))
        assert int(old_labels[0].winfo_exists()) == 0   # old destroyed
        new_labels = [w for w in new.widgets if isinstance(w, ttk.Label)]
        assert len(new_labels) == 1 and new_labels[0].cget("text") == "after"
        assert int(new_labels[0].winfo_exists()) == 1   # new live
        assert len(app.notebook.tabs()) == tabs_before + 1  # mount happened, swap did not add
    finally:
        app.close()


def test_hot_swap_invalid_spec_leaves_old_surface_intact(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        log: list[str] = []
        old = app.mount_declarative_tab(
            "keep", _toolbar_spec("kept"), _toolbar_actions(log))
        bad = {"version": "1.0", "type": "frame",
               "children": [{"type": "exec"}]}
        with pytest.raises(DeclarativeSchemaError):
            app.update_declarative_tab("keep", bad, {})
        assert len(app.notebook.tabs()) == 5
        assert all(int(w.winfo_exists()) == 1 for w in old.widgets)
    finally:
        app.close()


# --- stage 3: clean teardown — zero leaked widgets or timers ------------------


def test_unmount_destroys_widgets_and_timers(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        fired = []
        actions = _toolbar_actions(fired)
        # one allowlisted action schedules a tab-scoped timer — the
        # organ must cancel it on unmount
        actions["copy"] = lambda: app.mounted_after("timer", 20,
                                                    lambda: fired.append("tick"))
        surface = app.mount_declarative_tab("timer", _toolbar_spec(), actions)
        btn = next(w for w in surface.widgets if isinstance(w, ttk.Button)
                   and w.cget("text") == "Copy")
        btn.invoke()                                  # schedules the after()
        assert len(app._mounted_tabs["timer"]["afters"]) == 1
        deadline = time.time() + 2
        while not fired and time.time() < deadline:
            tk_root.update()
        assert fired == ["tick"]                      # NON-ZERO before teardown
        n_widgets = len(surface.widgets)
        assert n_widgets == 9
        app.unmount_tab("timer")
        for w in surface.widgets:
            assert int(w.winfo_exists()) == 0
        for _ in range(3):
            tk_root.update()
        assert fired == ["tick"]                      # timer never re-fired
    finally:
        app.close()


def test_named_refs_and_json_load_roundtrip(tk_root, tmp_path):
    text = json.dumps({
        "version": "1.0", "type": "frame",
        "children": [{"type": "entry", "props": {"name": "q", "width": 12}},
                     {"type": "label", "props": {"text": "ready"}}],
    })
    spec = load_spec(text)                            # JSON string -> spec
    parent = ttk.Frame(tk_root)
    surface = render_surface(parent, spec, {})
    assert isinstance(surface.named["q"], ttk.Entry)
    assert int(surface.named["q"].winfo_exists()) == 1
    labels = [w for w in surface.widgets if isinstance(w, ttk.Label)]
    assert labels[0].cget("text") == "ready"
    parent.destroy()
