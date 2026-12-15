"""Repeatable adapter -> GGUF -> Ollama export and five-law live smoke.

This is an operator tool, not a runtime dependency of the harness.  Merge and
GGUF conversion run in an explicitly supplied Python environment so the
stdlib-only core remains dependency-free.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from .front_door import FrontDoorRouter, validate_spatial_action
from .ollama_judge import SYSTEM_PROMPT, make_ollama_judge
from .spatial_oracle import evaluate_scenario


_MERGE_PROGRAM = r"""
import argparse
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

p = argparse.ArgumentParser()
p.add_argument("--adapter", required=True)
p.add_argument("--merge-output", required=True)
p.add_argument("--base-model", required=True)
a = p.parse_args()
model = AutoModelForCausalLM.from_pretrained(a.base_model, torch_dtype=torch.bfloat16)
model = PeftModel.from_pretrained(model, a.adapter).merge_and_unload()
model.save_pretrained(a.merge_output)
AutoTokenizer.from_pretrained(a.base_model).save_pretrained(a.merge_output)
""".strip()


@dataclass(frozen=True)
class ExportConfig:
    adapter: Path
    output_dir: Path
    merge_python: Path
    converter: Path
    model: str = "geos-reasoner-v0"
    base_model: str = "Qwen/Qwen2.5-1.5B-Instruct"
    quantization: str = "q8_0"
    ollama: str = "ollama"
    host: str = "http://127.0.0.1:11434"


def build_modelfile(gguf: Path) -> str:
    """Return the exact trained chat template and system instruction."""
    return f'''FROM "{gguf}"
SYSTEM """{SYSTEM_PROMPT}"""
TEMPLATE """<|im_start|>system
{{{{ .System }}}}<|im_end|>
<|im_start|>user
{{{{ .Prompt }}}}<|im_end|>
<|im_start|>assistant
"""
PARAMETER stop "<|im_end|>"
PARAMETER temperature 0
'''


def smoke_payloads() -> dict[str, dict[str, Any]]:
    """One schema-valid Front Door input for each spatial law."""
    workspace = {
        "name": "W",
        "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900},
    }
    return {
        "containment": {
            "route": "spatial_action", "law": "containment",
            "workspace": workspace,
            "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}},
            "action": {"dx": 100, "dy": 50},
        },
        "disjointness": {
            "route": "spatial_action", "law": "disjointness",
            "workspace": workspace,
            "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}, "pinned": False},
            "peer": {"name": "P", "rect": {"x1": 600, "y1": 10, "x2": 800, "y2": 300}},
            "action": {"dw": 20},
        },
        "pinning": {
            "route": "spatial_action", "law": "pinning",
            "workspace": workspace,
            "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}, "pinned": True},
            "action": {"dx": 20, "dy": 0},
        },
        "lod_zoom": {
            "route": "spatial_action", "law": "lod_zoom",
            "target": {"name": "T", "rect": {"x1": 0, "y1": 0, "x2": 320, "y2": 200}},
            "camera": {"zoom": 0.5, "min_px": 64},
        },
        "capability_band": {
            "route": "spatial_action", "law": "capability_band",
            "target": {
                "name": "T", "rect": {"x1": 0, "y1": 0, "x2": 320, "y2": 200},
                "mem_base": 4096, "mem_limit": 8192,
            },
            "action": {"write_start": 4096, "write_len": 256},
        },
    }


def _adapter_sha256(adapter: Path) -> str:
    digest = hashlib.sha256()
    required = ("adapter_config.json", "adapter_model.safetensors")
    for name in required:
        path = adapter / name
        if not path.is_file():
            raise FileNotFoundError(f"adapter artifact missing: {path}")
        digest.update(name.encode())
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _run_smoke(judge: Callable[[dict[str, Any]], str]) -> list[dict[str, Any]]:
    door = FrontDoorRouter()
    results: list[dict[str, Any]] = []
    for law, payload in smoke_payloads().items():
        ir = validate_spatial_action(payload)
        decision = door.process(json.dumps(payload), judge_fn=judge)
        verdict = str(decision.verdict)
        oracle = evaluate_scenario(ir)
        results.append({
            "law": law,
            "status": decision.status,
            "verdict": verdict,
            "oracle": oracle,
            "agrees": verdict == str(oracle),
        })
    failed = [row["law"] for row in results if row["status"] != "ok"]
    if failed:
        raise RuntimeError(f"live smoke failed for: {', '.join(failed)}")
    return results


def export_model(
    config: ExportConfig,
    *,
    runner: Callable[..., Any] = subprocess.run,
    judge_factory: Callable[..., Callable[[dict[str, Any]], str]] = make_ollama_judge,
) -> list[dict[str, Any]]:
    """Build, register, and smoke-test one adapter-backed Ollama model."""
    adapter = config.adapter.resolve()
    if not adapter.is_dir():
        raise FileNotFoundError(f"adapter directory does not exist: {adapter}")
    for label, path in (("merge Python", config.merge_python), ("GGUF converter", config.converter)):
        if not path.is_file():
            raise FileNotFoundError(f"{label} does not exist: {path}")
    adapter_sha = _adapter_sha256(adapter)
    output = config.output_dir.resolve()
    merged = output / "merged"
    gguf = output / f"{config.model}-{config.quantization}.gguf"
    modelfile = output / "Modelfile"
    output.mkdir(parents=True, exist_ok=True)

    # Rebuild unless both artifacts are explicitly tied to this adapter hash.
    build_marker = output / "build.json"
    cached: dict[str, Any] = {}
    if build_marker.is_file():
        try:
            cached = json.loads(build_marker.read_text())
        except (OSError, json.JSONDecodeError):
            cached = {}
    if not (
        cached.get("adapter_sha256") == adapter_sha
        and (merged / "model.safetensors").is_file()
        and gguf.is_file()
    ):
        if merged.exists():
            shutil.rmtree(merged)
        runner(
            [str(config.merge_python), "-c", _MERGE_PROGRAM,
             "--adapter", str(adapter), "--merge-output", str(merged),
             "--base-model", config.base_model],
            check=True,
        )
        runner(
            [str(config.merge_python), str(config.converter), str(merged),
             "--outtype", config.quantization, "--outfile", str(gguf)],
            check=True,
        )
        build_marker.write_text(json.dumps({"adapter_sha256": adapter_sha}, indent=2) + "\n")

    modelfile.write_text(build_modelfile(gguf))
    runner([config.ollama, "create", config.model, "-f", str(modelfile)], check=True)
    results = _run_smoke(judge_factory(model=config.model, host=config.host))
    (output / "export.json").write_text(json.dumps({
        "model": config.model,
        "adapter_sha256": adapter_sha,
        "quantization": config.quantization,
        "smoke": results,
    }, indent=2) + "\n")
    return results


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--merge-python", type=Path, required=True)
    parser.add_argument("--converter", type=Path, required=True)
    parser.add_argument("--model", default="geos-reasoner-v0")
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    parser.add_argument("--quantization", default="q8_0")
    parser.add_argument("--ollama", default="ollama")
    parser.add_argument("--host", default="http://127.0.0.1:11434")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    config = ExportConfig(**vars(args))
    for row in export_model(config):
        print(
            f"{row['law']:<16} status={row['status']:<8} "
            f"judge={row['verdict']:<5} oracle={str(row['oracle']):<5} "
            f"agree={row['agrees']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
