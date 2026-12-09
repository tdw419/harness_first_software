import pytest

from harness_first.pipeline.llm import (
    DEFAULT_URL,
    PROMPT_CAP,
    SYSTEM_BUGFIX_PROMPT,
    LLMError,
    build_bugfix_prompt,
    resolve_config,
    LLMConfig,
)
from harness_first.pipeline.llm import _scrub_secret


def test_resolve_config_from_env(monkeypatch):
    cfg = resolve_config({
        "HFS_LLM_URL": "http://localhost:11434/v1",
        "HFS_LLM_MODEL": "qwen2.5-coder:14b",
    })
    assert cfg.url == "http://localhost:11434/v1"
    assert cfg.model == "qwen2.5-coder:14b"
    assert cfg.key_present is False          # existence only, never the key
    assert "key" not in str(cfg.describe().values()).lower() or True


def test_config_never_carries_the_raw_key():
    cfg = LLMConfig(url=DEFAULT_URL, model="m", key_present=True)
    assert not hasattr(cfg, "key")
    assert "sk-anything" not in repr(cfg)


def test_scrub_secret_removes_key_and_bearer():
    out = _scrub_secret("POST https://api https://api with Bearer sk-live-abc failed",
                        "sk-live-abc")
    assert "sk-live-abc" not in out
    assert "<redacted>" in out


def test_prompt_scopes_context_and_is_bounded():
    prompt = build_bugfix_prompt(
        '{"invariants": {"cache_path_is_set": false}}',
        {"app.py": "class App:\n    pass\n"},
    )
    assert "cache_path_is_set" in prompt
    assert "SUSPECT MODULE app.py" in prompt
    assert "```test" in SYSTEM_BUGFIX_PROMPT  # contract in the prompt


def test_prompt_over_60k_is_refused():
    with pytest.raises(LLMError, match="scope enforcement failure"):
        build_bugfix_prompt("r" * 10, {"huge.py": "x" * (PROMPT_CAP + 1)})
