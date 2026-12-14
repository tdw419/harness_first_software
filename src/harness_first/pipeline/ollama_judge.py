"""Ollama-backed judge adapter for the Front Door Separation Loop.

Bridges a validated spatial_action IR to a locally served geos-reasoner-v0
(Ollama /api/generate). Stdlib only. The model's verdict is advisory: the
Front Door still records it as the judge output and the deterministic oracle
owns ground truth. Any transport or parse failure raises, which the Front
Door maps to status="judge_error".

Prompts reuse the spatial_oracle canonical phrasing family the model was
trained on (with a default background distractor when the IR omits one);
a generic renderer is the fallback for any law/oracle-shape mismatch.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

from harness_first.pipeline.spatial_oracle import render_prompt as oracle_render_prompt

_TRUE = frozenset({"true", "yes", "valid", "allowed"})
_FALSE = frozenset({"false", "no", "invalid", "denied"})
SYSTEM_PROMPT = (
    "You are a geometric reasoning judge for the Geometry OS spatial "
    "compositor. Apply the five spatial laws exactly as stated in the prompt. "
    "First write one CHECK line showing each sub-test with OK or FAIL, then "
    "answer with ONLY the word True or the word False on the final line."
)
_DEFAULT_DISTRACTOR = {
    "name": "Unused",
    "rect": {"x1": 1700, "y1": 980, "x2": 1800, "y2": 1060},
}
_DEFAULT_WORKSPACE = {
    "name": "Screen",
    "rect": {"x1": 0, "y1": 0, "x2": 1920, "y2": 1080},
}


def _fmt_rect(named: dict[str, Any]) -> str:
    r = named["rect"]
    out = f"{named['name']}=[{r['x1']},{r['y1']},{r['x2']},{r['y2']}]"
    if "pinned" in named:
        out += " pinned" if named["pinned"] else " unpinned"
    if "mem_base" in named and "mem_limit" in named:
        out += f" mem=[{named['mem_base']},{named['mem_limit']})"
    return out


def _generic_prompt(ir: dict[str, Any]) -> str:
    """Fallback renderer: emits every present IR key, nothing invented."""
    parts = [f"LAW {ir['law']}."]
    for key in ("workspace", "target", "peer", "distractor"):
        if key in ir:
            parts.append(f"{key.upper()} {_fmt_rect(ir[key])}.")
    if "action" in ir and ir["action"]:
        fields = " ".join(f"{k}={v}" for k, v in sorted(ir["action"].items()))
        parts.append(f"ACTION {fields}.")
    if "camera" in ir:
        fields = " ".join(f"{k}={v}" for k, v in sorted(ir["camera"].items()))
        parts.append(f"CAMERA {fields}.")
    parts.append("Does the action satisfy the law? Answer True or False.")
    return " ".join(parts)


def ir_to_state(ir: dict[str, Any]) -> dict[str, Any]:
    """Convert a validated spatial_action IR into an oracle-render state."""
    state: dict[str, Any] = {
        "law": ir["law"],
        "distractor": ir.get("distractor", dict(_DEFAULT_DISTRACTOR)),
    }
    for key in ("workspace", "target", "peer", "action", "camera"):
        if key in ir:
            state[key] = ir[key]
    state.setdefault("workspace", dict(_DEFAULT_WORKSPACE))
    return state


def render_prompt(ir: dict[str, Any]) -> str:
    """Render a validated IR in the trained canonical phrasing (fallback: generic)."""
    try:
        return oracle_render_prompt(ir_to_state(ir), "canonical")
    except KeyError:
        return _generic_prompt(ir)


def parse_verdict(text: str) -> str:
    """Strict last-line verdict: 'True' or 'False' only."""
    last = text.strip().rsplit("\n", 1)[-1].strip().rstrip(".")
    low = last.lower()
    if low in _TRUE:
        return "True"
    if low in _FALSE:
        return "False"
    raise ValueError(f"no parseable boolean verdict on last line: {last!r}")


def make_ollama_judge(
    model: str = "geos-reasoner-v0",
    host: str = "http://127.0.0.1:11434",
    timeout_s: float = 30.0,
) -> Callable[[dict[str, Any]], str]:
    """Return a judge_fn(ir) -> 'True' | 'False' backed by a local Ollama model."""
    if not (host.startswith("http://") or host.startswith("https://")):
        raise ValueError(f"host must use http:// or https:// scheme, got {host!r}")

    def judge_fn(ir: dict[str, Any]) -> str:
        body = json.dumps(
            {
                "model": model,
                "prompt": render_prompt(ir),
                "system": SYSTEM_PROMPT,
                "stream": False,
                "options": {"temperature": 0, "num_predict": 160},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{host.rstrip('/')}/api/generate",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"ollama transport failed: {exc}") from exc
        response = payload.get("response")
        if not isinstance(response, str):
            raise RuntimeError("ollama response missing 'response' string field")
        return parse_verdict(response)

    return judge_fn
