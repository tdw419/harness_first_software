"""Tab Organ Mount API (r3): tabs are mountable organs with tracked
after()-teardown — nothing ticks on a dead tab.

Laws:
  * mount_tab registers and returns the frame; duplicate keys raise.
  * unmount_tab cancels every after() job scheduled through
    mounted_after(), removes the tab, destroys the widgets; unknown
    keys are an idempotent no-op.
  * The RAG tab is itself a mounted organ ("rag").
"""
import pytest

from harness_first.gui.app import HarnessGui

from test_gui_app import make_app_tmp


def test_mount_and_unmount_round_trip(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        assert "rag" in app._mounted_tabs          # RAG is an organ
        assert len(app.notebook.tabs()) == 5       # + mounted Factory organ

        frame = app.mount_tab("lab", "Lab")
        assert len(app.notebook.tabs()) == 6
        assert app.notebook.tab(5, "text") == "Lab"
        assert app._mounted_tabs["lab"]["frame"] is frame

        app.unmount_tab("lab")
        assert len(app.notebook.tabs()) == 5
        assert "lab" not in app._mounted_tabs
    finally:
        app.close()


def test_mount_duplicate_key_raises(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        with pytest.raises(ValueError, match="already mounted"):
            app.mount_tab("rag", "Again")
    finally:
        app.close()


def test_unmount_unknown_key_is_noop(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.unmount_tab("does-not-exist")          # must not raise
        assert len(app.notebook.tabs()) == 5
    finally:
        app.close()


def test_unmount_cancels_tracked_after_jobs(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        fired = []
        app.mount_tab("lab", "Lab")
        app.mounted_after("lab", 50_000, lambda: fired.append(1))
        assert len(app._mounted_tabs["lab"]["afters"]) == 1
        app.unmount_tab("lab")
        # pump the event loop past the deadline — nothing may fire
        for _ in range(3):
            tk_root.update()
        assert fired == []
    finally:
        app.close()


def test_unmounted_tab_widget_destroyed(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        frame = app.mount_tab("lab", "Lab")
        import tkinter
        label = tkinter.Label(frame, text="organ")
        label.pack()
        app.unmount_tab("lab")
        assert int(label.winfo_exists()) == 0
        with pytest.raises(tkinter.TclError):
            label.cget("text")     # any real method call on a dead widget
    finally:
        app.close()
