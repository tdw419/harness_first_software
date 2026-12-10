"""r11 — Declarative UI Organ Gallery & Live Hot-Swap Editor in the GUI.

Gates (all via the real GUI controls — var set + button invoke, the same
code path an operator's click runs):
  1. Built-in gallery: >=3 DISTINCT valid starter specs, each passing
     validate_spec() against the GUI's own allowlisted organ actions
     (distinct-input gate: identical specs for every gallery entry would
     be a broken gallery, not a pass).
  2. Live zero-restart mount from the GUI controls: template selected,
     key "demo_organ", Mount pressed -> notebook tabs +1 and the
     rendered widgets are live (winfo_exists() == 1).
  3. Live zero-restart hot-swap: different template loaded into the
     editor, Mount pressed again -> tab count UNCHANGED, previous
     surface's widgets destroyed (winfo_exists() == 0), new widgets
     alive (two-state gate: the old surface must exist and be live
     BEFORE the swap, else the destruction assert is a tautology).
  4. Invalid JSON / disallowed widget type surfaces an inline status
     error, never raises, keeps the mounted organ intact, creates zero
     orphan tabs/widgets.
  5. Unmount removes the tab and destroys its widgets cleanly.

The panel lives under the Projects tab, so the default notebook layout
(4 tabs in test_gui_app.py) is unchanged.
"""
import json

import pytest

from harness_first.gui.app import HarnessGui
from harness_first.gui.declarative import STARTER_SPECS, validate_spec

pytestmark = pytest.mark.usefixtures("reap_tk")

TEMPLATE_A = "File / Edit Toolbar"
TEMPLATE_B = "Quick Notes Surface"


def make_app(tk_root):
    return HarnessGui(master=tk_root)


def _load_template_into_editor(app, name):
    """Drive the GUI's own template->editor path."""
    app.organ_template_var.set(name)
    app._organ_load_template()


def _mount(app, key="demo_organ"):
    app.organ_key_var.set(key)
    app.organ_mount_btn.invoke()


# --- 1. gallery contents -----------------------------------------------------


def test_gallery_has_at_least_three_distinct_valid_starters(tk_root):
    app = make_app(tk_root)
    assert len(STARTER_SPECS) >= 3
    blobs = {json.dumps(spec, sort_keys=True)
             for spec in STARTER_SPECS.values()}
    assert len(blobs) == len(STARTER_SPECS), (
        "gallery entries must be distinct specs, not copies")
    actions = app.organ_actions("probe")
    for name, spec in STARTER_SPECS.items():
        nodes = validate_spec(spec, actions)   # must not raise
        assert nodes >= 1


def test_template_selector_loads_distinct_json_into_editor(tk_root):
    app = make_app(tk_root)
    _load_template_into_editor(app, TEMPLATE_A)
    text_a = app.organ_spec_text.get("1.0", "end").strip()
    _load_template_into_editor(app, TEMPLATE_B)
    text_b = app.organ_spec_text.get("1.0", "end").strip()
    assert text_a and text_b and text_a != text_b
    assert json.loads(text_a)["version"] == "1.0"


# --- 2. live zero-restart mount ----------------------------------------------


def test_gui_mount_adds_tab_and_renders_live_widgets(tk_root):
    app = make_app(tk_root)
    before = len(app.notebook.tabs())
    _load_template_into_editor(app, TEMPLATE_A)
    _mount(app, "demo_organ")
    assert len(app.notebook.tabs()) == before + 1
    surface = app._mounted_tabs["demo_organ"]["surface"]
    assert surface.widgets
    assert all(w.winfo_exists() == 1 for w in surface.widgets)
    app.close()


# --- 3. live zero-restart hot-swap ---------------------------------------------


def test_gui_hot_swap_keeps_tab_count_and_replaces_widgets(tk_root):
    app = make_app(tk_root)
    before = len(app.notebook.tabs())
    _load_template_into_editor(app, TEMPLATE_A)
    _mount(app, "demo_organ")
    old_surface = app._mounted_tabs["demo_organ"]["surface"]
    assert old_surface.alive           # NON-ZERO state BEFORE teardown
    old_widgets = list(old_surface.widgets)

    _load_template_into_editor(app, TEMPLATE_B)
    app.organ_mount_btn.invoke()       # second Mount == hot-swap
    assert len(app.notebook.tabs()) == before + 1, (
        "hot-swap must not add a second tab")
    assert all(w.winfo_exists() == 0 for w in old_widgets)
    new_surface = app._mounted_tabs["demo_organ"]["surface"]
    assert new_surface is not old_surface
    assert new_surface.alive
    assert all(w.winfo_exists() == 1 for w in new_surface.widgets)
    app.close()


# --- 4. invalid specs surface inline errors, zero orphans -----------------------


def test_invalid_spec_shows_error_and_keeps_organ_intact(tk_root):
    app = make_app(tk_root)
    before = len(app.notebook.tabs())
    _load_template_into_editor(app, TEMPLATE_A)
    _mount(app, "demo_organ")
    surface = app._mounted_tabs["demo_organ"]["surface"]
    assert surface.alive

    for bad in ('{"type": "exec", "version": "1.0"}',   # disallowed type
                '{"version": "1.0", ',                  # malformed JSON
                '{"type": "button", "version": "1.0", '
                '"props": {"action": "rm_rf"}}'):       # unregistered action
        app.organ_spec_text.delete("1.0", "end")
        app.organ_spec_text.insert("1.0", bad)
        app.organ_mount_btn.invoke()      # must never raise
        assert "error" in app.organ_status_var.get().lower()
        assert len(app.notebook.tabs()) == before + 1, (
            "failed mount must create zero orphan tabs")
        assert surface.alive, (
            "failed mount must leave the mounted organ intact")
    app.close()


# --- 5. clean unmount ------------------------------------------------------------


def test_gui_unmount_removes_tab_and_destroys_widgets(tk_root):
    app = make_app(tk_root)
    before = len(app.notebook.tabs())
    _load_template_into_editor(app, TEMPLATE_A)
    _mount(app, "demo_organ")
    surface = app._mounted_tabs["demo_organ"]["surface"]
    widgets = list(surface.widgets)
    assert len(app.notebook.tabs()) == before + 1

    app.organ_unmount_btn.invoke()
    assert "demo_organ" not in app._mounted_tabs
    assert len(app.notebook.tabs()) == before
    assert all(w.winfo_exists() == 0 for w in widgets)
    app.close()
