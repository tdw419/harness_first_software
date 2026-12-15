"""Repository-safe r20 Ollama export helper gates."""

from __future__ import annotations

import json

import pytest

from harness_first.pipeline.export_ollama import (
    ExportConfig,
    build_modelfile,
    export_model,
    smoke_payloads,
)
from harness_first.pipeline.ollama_judge import SYSTEM_PROMPT


def test_modelfile_reuses_trained_system_prompt_and_exact_gguf(tmp_path):
    gguf = tmp_path / "model q8.gguf"
    text = build_modelfile(gguf)
    assert f'FROM "{gguf}"' in text
    assert f'SYSTEM """{SYSTEM_PROMPT}"""' in text
    assert "PARAMETER temperature 0" in text
    assert "<|im_start|>assistant" in text


def test_smoke_matrix_is_schema_valid_and_covers_all_five_laws():
    from harness_first.pipeline.front_door import validate_spatial_action

    payloads = smoke_payloads()
    assert set(payloads) == {
        "containment",
        "disjointness",
        "pinning",
        "lod_zoom",
        "capability_band",
    }
    for law, payload in payloads.items():
        assert validate_spatial_action(payload)["law"] == law


def test_export_uses_adapter_fingerprint_and_runs_live_wiring_gate(tmp_path):
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text("{}")
    (adapter / "adapter_model.safetensors").write_bytes(b"weights")
    merge_python = tmp_path / "python"
    converter = tmp_path / "convert_hf_to_gguf.py"
    merge_python.write_text("")
    converter.write_text("")
    out = tmp_path / "out"
    calls: list[list[str]] = []

    def runner(argv, **kwargs):
        calls.append([str(x) for x in argv])
        if "--merge-output" in argv:
            merged = out / "merged"
            merged.mkdir(parents=True, exist_ok=True)
            (merged / "model.safetensors").write_bytes(b"merged")
        if str(converter) in [str(x) for x in argv]:
            (out / "geos-reasoner-v0-q8_0.gguf").write_bytes(b"gguf")
        return type("Result", (), {"stdout": "", "returncode": 0})()

    results = export_model(
        ExportConfig(
            adapter=adapter,
            output_dir=out,
            merge_python=merge_python,
            converter=converter,
        ),
        runner=runner,
        judge_factory=lambda **_: (lambda ir: "True"),
    )

    metadata = json.loads((out / "export.json").read_text())
    assert metadata["adapter_sha256"]
    assert len(results) == 5
    assert all(row["status"] == "ok" for row in results)
    assert any(call[:2] == ["ollama", "create"] for call in calls)
    assert (out / "Modelfile").is_file()


def test_export_rejects_missing_adapter_before_external_commands(tmp_path):
    calls = []

    with pytest.raises(FileNotFoundError, match="adapter directory"):
        export_model(
            ExportConfig(
                adapter=tmp_path / "missing",
                output_dir=tmp_path / "out",
                merge_python=tmp_path / "python",
                converter=tmp_path / "converter",
            ),
            runner=lambda *a, **k: calls.append(a),
        )
    assert calls == []
