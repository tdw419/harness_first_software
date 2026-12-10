import time

import pytest

from harness_first.gui.app import HarnessGui
from types import SimpleNamespace

from conftest import GOOD_PROPOSAL

pytestmark = pytest.mark.usefixtures("reap_tk")


def make_app(tk_root, complete_fn=None):
    app = HarnessGui(master=tk_root, complete_fn=complete_fn)
    return app


def test_construction_widgets_and_gate_disabled(tk_root):
    app = make_app(tk_root)
    try:
        assert app.diagnose_btn is not None
        assert str(app.apply_btn["state"]) == "disabled"
        assert str(app.discard_btn["state"]) == "disabled"
        assert app.status_var.get() == "ready"
        assert "LLM:" in str(app.llm_banner["text"]) and "@" in str(app.llm_banner["text"])
        assert app._after_jobs  # polling is live
    finally:
        app.close()


def test_status_event_drains_to_label_and_log(tk_root):
    app = make_app(tk_root)
    try:
        app._events.put(("status", "hello from the worker"))
        app._drain_events()
        assert app.status_var.get() == "hello from the worker"
        assert "hello from the worker" in app.log.get("1.0", "end")
    finally:
        app.close()


def fake_outcome(ok=True, failed_gate="red"):
    verification = SimpleNamespace(ok=ok, failed_gate=failed_gate)
    proposal = SimpleNamespace(patch_diff="--- a/x\n+++ b/x\n")
    card = SimpleNamespace(
        verification=verification,
        proposal=proposal,
        scope=SimpleNamespace(value="core"),
        summary=lambda: "=== DIFF CARD (inert — nothing landed) ===",
    )
    return SimpleNamespace(repo="r", card=card, error=None, cancelled=False)


def test_done_ok_enables_human_gate(tk_root):
    app = make_app(tk_root)
    try:
        assert str(app.apply_btn["state"]) == "disabled"  # live before
        app._events.put(("done", fake_outcome(ok=True)))
        app._drain_events()
        assert str(app.apply_btn["state"]) == "normal"
        assert str(app.discard_btn["state"]) == "normal"
        assert "DIFF CARD" in app.proof.get("1.0", "end")
    finally:
        app.close()


def test_done_failed_keeps_gate_locked(tk_root):
    app = make_app(tk_root)
    try:
        app._events.put(("done", fake_outcome(ok=False, failed_gate="red")))
        app._drain_events()
        assert str(app.apply_btn["state"]) == "disabled"
        assert "red" in app.status_var.get()
        assert "nothing is landable" in app.diff.get("1.0", "end")
    finally:
        app.close()


def test_error_surfaces_inline_not_dialog(tk_root):
    app = make_app(tk_root)
    try:
        outcome = SimpleNamespace(repo="r", card=None, error="ValueError: bad",
                                  cancelled=False)
        app._events.put(("done", outcome))
        app._drain_events()
        assert "ValueError: bad" in app.status_var.get()
        assert str(app.apply_btn["state"]) == "disabled"
    finally:
        app.close()


def test_cancelled_outcome_lands_nothing(tk_root):
    app = make_app(tk_root)
    try:
        outcome = SimpleNamespace(repo="r", card=None, error=None, cancelled=True)
        app._events.put(("done", outcome))
        app._drain_events()
        assert "nothing" in app.status_var.get()
        assert str(app.apply_btn["state"]) == "disabled"
    finally:
        app.close()


def test_close_is_idempotent_and_cancels_polling(tk_root):
    app = make_app(tk_root)
    assert app._after_jobs  # non-zero activity before teardown (anti-tautology)
    app.close()
    assert not app._after_jobs
    app.close()  # second close must be a no-op, not an error
    assert app._closed


def test_repo_validation_blocks_diagnose_without_worker(tk_root):
    app = make_app(tk_root)
    try:
        import tempfile, pathlib
        app.repo_var.set(str(pathlib.Path(tempfile.mkdtemp())))  # no .git
        app.symptom.insert("1.0", "a bug")
        app._on_diagnose()
        assert "not a git repository" in app.status_var.get()
        assert app._worker is None
    finally:
        app.close()


def test_real_thread_worker_end_to_end(tk_root, repo):
    app = make_app(tk_root, complete_fn=lambda cfg, prompt, key=None: GOOD_PROPOSAL)
    try:
        app.repo_var.set(str(repo))
        app.symptom.insert("1.0", "add() subtracts instead of adding")
        app._on_diagnose()
        assert app._worker is not None and app._worker.is_alive()
        deadline = time.time() + 120
        while time.time() < deadline:
            app.root.update()
            time.sleep(0.02)
            if str(app.apply_btn["state"]) == "normal":
                break
        assert str(app.apply_btn["state"]) == "normal"
        assert app._card is not None and app._card.verification.ok
    finally:
        app.close()


def test_idle_event_releases_buttons(tk_root):
    app = make_app(tk_root)
    try:
        app._set_running(True)
        assert str(app.diagnose_btn["state"]) == "disabled"
        app._events.put(("idle", None))
        app._drain_events()
        assert str(app.diagnose_btn["state"]) == "normal"
        assert str(app.cancel_btn["state"]) == "disabled"
    finally:
        app.close()


# --- Connection tab ---------------------------------------------------------

def make_app_tmp(tk_root, tmp_path, complete_fn=None):
    return HarnessGui(master=tk_root, complete_fn=complete_fn,
                      settings_path=tmp_path / "llm_settings.json",
                      projects_path=tmp_path / "projects.json")


def test_connection_tab_widgets_exist(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        assert app.notebook.tabs() and len(app.notebook.tabs()) == 5
        assert app.notebook.tab(1, "text") == "Connection"
        assert app.notebook.tab(2, "text") == "Projects"
        assert app.notebook.tab(3, "text") == "Knowledge (RAG)"
        assert app.notebook.tab(4, "text") == "Factory"
        assert app.provider_combo.get() == "Ollama (local)"  # default preset
        assert "11434" in app.url_var.get()
        assert str(app.key_entry["show"])  # masked
    finally:
        app.close()


def test_preset_selection_fills_url_and_model(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.provider_combo.set("OpenAI")
        app._on_preset()
        assert app.url_var.get() == "https://api.openai.com/v1"
        assert app.model_var.get() == "gpt-4o-mini"
        app.provider_combo.set("Ollama (local)")
        app._on_preset()
        assert "11434" in app.url_var.get()
    finally:
        app.close()


def test_save_without_remember_never_persists_key(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.key_entry.insert("0", "sk-typed-secret")
        app._on_save_settings()
        raw = (tmp_path / "llm_settings.json").read_text()
        assert "sk-typed-secret" not in raw          # opt-out = no key on disk
        assert app.store.settings.url == app.url_var.get()
    finally:
        app.close()


def test_save_with_remember_persists_key_0600(tk_root, tmp_path):
    import stat as stat_module
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.remember_var.set(True)
        app.key_entry.insert("0", "sk-typed-secret")
        app._on_save_settings()
        path = tmp_path / "llm_settings.json"
        assert "sk-typed-secret" in path.read_text()
        assert stat_module.S_IMODE(path.stat().st_mode) == 0o600
        # key is never echoed back into the entry on reload
        app2 = make_app_tmp(tk_root, tmp_path)
        try:
            assert app2.key_entry.get() == ""
            assert app2._session_key() == "sk-typed-secret"  # but it works
            assert "saved on disk" in str(app2.key_state_label["text"])
        finally:
            app2.close()
    finally:
        app.close()


def test_typed_key_wins_over_saved_key(tk_root, tmp_path):
    path = tmp_path / "llm_settings.json"
    from harness_first.gui.settings import SettingsStore, LLMSettings
    SettingsStore(path).save(LLMSettings(remember_key=True, saved_key="sk-saved"))
    app = make_app_tmp(tk_root, tmp_path)
    try:
        assert app._session_key() == "sk-saved"
        app.key_entry.insert("0", "sk-session")
        assert app._session_key() == "sk-session"
    finally:
        app.close()


def test_banner_reflects_connection_fields(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.provider_combo.set("Groq")
        app._on_preset()
        app.model_var.set("llama-3.1-8b-instant")
        app.key_entry.insert("0", "sk-groq")
        app._set_llm_banner()
        banner = str(app.llm_banner["text"])
        assert "llama-3.1-8b-instant" in banner
        assert "key set (session)" in banner
        assert "sk-groq" not in banner     # never leak the key into the UI
    finally:
        app.close()


def test_diagnose_uses_connection_tab_settings(tk_root, tmp_path, repo):
    seen = {}

    def spy(config, prompt, key=None):
        seen["url"] = config.url
        seen["model"] = config.model
        seen["key"] = key
        return GOOD_PROPOSAL

    app = make_app_tmp(tk_root, tmp_path, complete_fn=spy)
    try:
        app.repo_var.set(str(repo))
        app.symptom.insert("1.0", "add() subtracts instead of adding")
        app.provider_combo.set("OpenAI")
        app._on_preset()
        app.key_entry.insert("0", "sk-openai-test")
        app._on_diagnose()
        deadline = __import__("time").time() + 120
        while __import__("time").time() < deadline:
            app.root.update()
            __import__("time").sleep(0.02)
            if "url" in seen:
                break
        assert seen["url"] == "https://api.openai.com/v1"
        assert seen["model"] == "gpt-4o-mini"
        assert seen["key"] == "sk-openai-test"
    finally:
        app.close()


def test_test_connection_button_reports_to_status(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.url_var.set("http://127.0.0.1:1/v1")   # nothing listens there
        app._on_test_connection()
        deadline = __import__("time").time() + 30
        while __import__("time").time() < deadline:
            app.root.update()
            __import__("time").sleep(0.02)
            if "connection" in app.status_var.get():
                break
        assert "connection FAILED" in app.status_var.get()
    finally:
        app.close()


# -- Generator–Gate: kind toggle, CLI presets, discovery binding --------------

def test_cli_preset_fills_command_and_toggles_fields(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.provider_combo.set("Hermes (CLI)")
        app._on_preset()
        assert app.command_var.get() == "hermes -z {prompt}"
        assert str(app.url_entry.cget("state")) == "disabled"
        assert str(app.key_entry.cget("state")) == "disabled"
        assert str(app.command_entry.cget("state")) == "normal"
        cfg = app._current_config()
        assert cfg.command == "hermes -z {prompt}"
        assert cfg.model == "hermes"
        app.provider_combo.set("Ollama (local)")
        app._on_preset()
        assert str(app.url_entry.cget("state")) == "normal"
        assert str(app.command_entry.cget("state")) == "disabled"
    finally:
        app.close()


def test_save_settings_persists_cli_kind_and_command(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.provider_combo.set("Codex (CLI)")
        app._on_preset()
        app._on_save_settings()
        loaded = app.store.load()
        assert loaded.kind == "cli"
        assert loaded.command == "codex exec {prompt}"
    finally:
        app.close()


def test_cli_test_connection_is_zero_token_probe(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.provider_combo.set("Hermes (CLI)")
        app._on_preset()
        app._on_test_connection()
        deadline = __import__("time").time() + 30
        while __import__("time").time() < deadline:
            app.root.update()
            __import__("time").sleep(0.02)
            if "connection" in app.status_var.get():
                break
        # hermes is installed on this machine; probe must NOT say FAILED
        assert "connection OK" in app.status_var.get()
        assert "hermes available" in app.status_var.get()
        assert "LLM: hermes (CLI" in app.llm_banner.cget("text")
    finally:
        app.close()


def test_cli_test_connection_reports_missing_binary(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.provider_combo.set("Custom CLI")
        app._on_preset()
        app.command_var.set("definitely-not-a-real-binary-xyz {prompt}")
        app._on_test_connection()
        deadline = __import__("time").time() + 30
        while __import__("time").time() < deadline:
            app.root.update()
            __import__("time").sleep(0.02)
            if "connection" in app.status_var.get():
                break
        assert "connection FAILED" in app.status_var.get()
        assert "not found on PATH" in app.status_var.get()
    finally:
        app.close()


def test_bind_discovered_rewrites_preset_commands_with_absolute_paths(
        tk_root, tmp_path, monkeypatch):
    import harness_first.gui.app as app_mod
    fake_hermes = "/opt/fakebin/hermes"
    fake = [{"name": "hermes", "path": fake_hermes, "version": "v9"}]
    monkeypatch.setitem(app_mod.PRESETS, "Hermes (CLI)",
                        dict(app_mod.PRESETS["Hermes (CLI)"]))
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app._bind_discovered(fake)
        assert (app_mod.PRESETS["Hermes (CLI)"]["command"]
                == f"{fake_hermes} -z {{prompt}}")
        assert "installed:" in app.discovered_label.cget("text")
    finally:
        app.close()


def test_bind_discovered_empty_results_shows_not_found_note(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app._bind_discovered([])
        assert "no installed harnesses found" in app.discovered_label.cget("text")
    finally:
        app.close()


# -- Projects tab -----------------------------------------------------------------

def _seed_profile(tmp_path):
    from harness_first.gui.projects import ProjectProfile, ProjectsStore
    store = ProjectsStore(tmp_path / "projects.json")
    profile = ProjectProfile(
        name="xTunes", repo=str(tmp_path / "itunes_for_linux"),
        suspects=["src/itunes_for_linux/library.py"],
        test_args=["tests"], pass_display=True,
        launch_cmd="sleep 0")
    store.save([profile])
    return profile


def test_projects_tab_save_use_and_knobs(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.pf_name_var.set("xTunes")
        app.pf_repo_var.set(str(tmp_path / "itunes_for_linux"))
        app.pf_suspects_var.set("src/itunes_for_linux/library.py, src/itunes_for_linux/store.py")
        app.pf_test_args_var.set("tests")
        app.pf_launch_var.set("sleep 0")
        app.pf_display_var.set(True)
        app._on_profile_save()
        assert "saved profile 'xTunes'" in app.status_var.get()
        assert app.projects_list.size() == 1

        app.projects_list.selection_set(0)
        app._on_profile_use()
        assert app._active_profile is not None
        assert app._active_profile.name == "xTunes"
        assert app.repo_var.get() == str(tmp_path / "itunes_for_linux")
        assert "src/itunes_for_linux/library.py" in app.modules_var.get()
        assert app.notebook.select() == str(app.tab_diagnose)
        assert app._profile_knobs() == {
            "test_args": ["tests"], "python": "", "pass_display": True,
            "timeout_s": 120.0,
            "runner": "pytest", "verify_cmd": "", "cargo_target_dir": ""}

        app.projects_list.selection_set(0)
        app._on_profile_delete()
        assert app.projects_list.size() == 0
        assert app._active_profile is None        # dropped with its profile
    finally:
        app.close()


def test_named_connections_save_apply_and_project_binding(
        tk_root, tmp_path, monkeypatch):
    _seed_profile(tmp_path)
    app = make_app_tmp(tk_root, tmp_path)
    try:
        # save the current CLI form as a named connection
        monkeypatch.setattr(
            "harness_first.gui.app.simpledialog.askstring",
            lambda *a, **k: "Hermes CLI")
        app.provider_combo.set("Hermes (CLI)")
        app._on_preset()
        app._on_connection_save_as()
        assert "named connection 'Hermes CLI' saved" in app.status_var.get()
        assert "Hermes CLI" in app.store.connections
        assert app.store.connections["Hermes CLI"]["kind"] == "cli"
        # the Projects binding picker now offers it (plus the "" default)
        assert "Hermes CLI" in list(app.pf_conn_combo.cget("values"))

        # apply selected: routing fields + banner switch, nothing else
        app.provider_combo.set("Ollama (local)")
        app._on_preset()
        app.conn_combo.set("Hermes CLI")
        app._on_connection_apply()
        expected_cmd = app.store.connection("Hermes CLI")["command"]
        assert app.command_var.get() == expected_cmd
        assert app.provider_combo.get() == "Custom CLI"
        assert "[named: Hermes CLI]" in app.llm_banner.cget("text")

        # project binding: Use for Diagnose re-applies the bound connection
        app.pf_name_var.set("xTunes")
        app.pf_repo_var.set(str(tmp_path / "itunes_for_linux"))
        app.pf_conn_var.set("Hermes CLI")
        app._on_profile_save()
        app.provider_combo.set("Ollama (local)")
        app._on_preset()
        app.projects_list.selection_set(0)
        app._on_profile_use()
        assert app.command_var.get() == expected_cmd
        assert app._active_connection_name == "Hermes CLI"
        assert "bound to 'Hermes CLI'" in app.status_var.get()

        # a missing binding warns instead of crashing or silently ignoring
        app.pf_conn_var.set("Nope")
        app._on_profile_save()
        app.projects_list.selection_set(0)
        app._on_profile_use()
        assert "not found" in app.status_var.get()

        # delete keeps the namespace honest
        app.conn_combo.set("Hermes CLI")
        app._on_connection_delete()
        assert "Hermes CLI" not in app.store.connections
        assert app._active_connection_name is None
    finally:
        app.close()


def test_projects_tab_launch_does_not_block(tk_root, tmp_path, monkeypatch):
    _seed_profile(tmp_path)
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.projects_list.selection_set(0)
        calls = {}

        def fake_popen(cmd, cwd, stdin, stdout, stderr, start_new_session):
            calls["cmd"] = cmd
            calls["cwd"] = cwd
            calls["start_new_session"] = start_new_session
            return None

        monkeypatch.setattr("harness_first.gui.app.subprocess.Popen",
                            fake_popen)
        app._on_profile_launch()
        assert "launched: sleep 0" in app.status_var.get()
        assert calls["start_new_session"] is True
        assert calls["cwd"] == str(tmp_path / "itunes_for_linux")
    finally:
        app.close()


def test_projects_tab_rejects_profile_without_name_or_repo(tk_root, tmp_path):
    app = make_app_tmp(tk_root, tmp_path)
    try:
        app.pf_name_var.set("")
        app.pf_repo_var.set("")
        app._on_profile_save()
        assert "needs at least a name and repo" in app.status_var.get()
        assert app.projects_list.size() == 0
    finally:
        app.close()
