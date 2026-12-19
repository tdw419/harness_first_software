"""LoRA SFT for geos-reasoner-v1 on the map-tile corpus (Oracle #2b).

Targets the measured v0 gaps (disjointness/pinning/containment). Supervision is
NOT hand-written: every training completion is a deterministic CHECK-line
trace + verdict computed through the frozen 5-law oracle
(``harness_first.pipeline.spatial_oracle`` check_* functions), matching the
CHECK SYS prompt contract in ``ollama_judge.SYSTEM_PROMPT`` — the model learns
to reason the way the judge parses.

LEAK LAW: only rows from ``map_train_pool.jsonl`` are consumed; eval rows carry
``x-eval-blocklist=true`` and are rejected if they ever appear in the training
input. Run inside ``.venv-train`` (torch CUDA build for the RTX 5090).

After training, export with ``harness_first.pipeline.export_ollama``:
    merge adapter -> GGUF (q8_0) -> `ollama create geos-reasoner-v1` -> smoke.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
from typing import Any

from harness_first.pipeline.ollama_judge import SYSTEM_PROMPT
from harness_first.pipeline.spatial_oracle import (
    Rect,
    Tile,
    check_capability_band,
    check_containment,
    check_disjoint,
    check_lod_interactive,
    check_pinning,
)


def oracle_check_trace(state: dict[str, Any]) -> str:
    """Deterministic CHECK-line trace + verdict for one oracle state.

    Mirrors ``evaluate_scenario`` sub-test for sub-test: same law dispatch, same
    check_* predicates, so the trace is oracle-exact by construction.
    """
    law = state["law"]
    if law == "containment":
        ws = Rect(**state["workspace"]["rect"])
        proposed = Rect(**state["target"]["rect"]).shifted(
            dx=state["action"]["dx"], dy=state["action"]["dy"]
        )
        tests = [("L1 containment", check_containment(proposed, ws))]
    elif law == "disjointness":
        ws = Rect(**state["workspace"]["rect"])
        target = Rect(**state["target"]["rect"])
        proposed = target.expanded_right(state["action"]["dw"])
        tile = Tile(
            name=state["target"]["name"],
            rect=target,
            pinned=bool(state["target"]["pinned"]),
        )
        tests = [
            ("L1 containment", check_containment(proposed, ws)),
            ("L2 disjointness", check_disjoint(proposed, Rect(**state["peer"]["rect"]))),
            ("L3 pinning", check_pinning(tile, proposed)),
        ]
    elif law == "pinning":
        ws = Rect(**state["workspace"]["rect"])
        target = Rect(**state["target"]["rect"])
        proposed = target.shifted(dx=state["action"]["dx"], dy=state["action"]["dy"])
        tile = Tile(
            name=state["target"]["name"],
            rect=target,
            pinned=bool(state["target"]["pinned"]),
        )
        tests = [
            ("L1 containment", check_containment(proposed, ws)),
            ("L3 pinning", check_pinning(tile, proposed)),
        ]
    elif law == "lod_zoom":
        rect = Rect(**state["target"]["rect"])
        ok = check_lod_interactive(
            rect, zoom=float(state["camera"]["zoom"]), min_px=int(state["camera"]["min_px"])
        )
        tests = [("L4 projection", ok)]
    elif law == "capability_band":
        tile = Tile(
            name=state["target"]["name"],
            rect=Rect(**state["target"]["rect"]),
            mem_base=int(state["target"]["mem_base"]),
            mem_limit=int(state["target"]["mem_limit"]),
        )
        ok = check_capability_band(
            tile,
            write_start=int(state["action"]["write_start"]),
            write_len=int(state["action"]["write_len"]),
        )
        tests = [("L5 capability band", ok)]
    else:
        raise ValueError(f"unknown law: {law!r}")

    lines = [f"CHECK {name}: {'OK' if ok else 'FAIL'}" for name, ok in tests]
    verdict = "True" if all(ok for _, ok in tests) else "False"
    return "\n".join(lines) + "\n" + verdict


def load_sft_examples(
    train_path: Path,
    *,
    seed: int = 17,
    limit: int | None = None,
) -> list[dict[str, str]]:
    """map_train_pool.jsonl -> chat prompt/completion pairs (both sides of every pair)."""
    rows = [json.loads(line) for line in train_path.read_text().splitlines() if line.strip()]
    leaked = [r["pair_id"] for r in rows if r["ext"].get("x-eval-blocklist") == "true"]
    if leaked:
        raise ValueError(f"LEAK LAW violation: eval-blocklisted rows in training input: {leaked[:5]}")
    rng = random.Random(seed)
    examples: list[dict[str, str]] = []
    for r in rows:
        for side_key, state_key in (("original", "x-orig-state"), ("perturbed", "x-pert-state")):
            state = json.loads(r["ext"][state_key])
            expected = r[side_key]["answer"]
            trace = oracle_check_trace(state)
            verdict = trace.rsplit("\n", 1)[-1]
            if verdict != expected:
                raise RuntimeError(
                    f"oracle trace verdict {verdict!r} != record answer {expected!r} "
                    f"for {r['pair_id']}/{side_key}"
                )
            examples.append({"prompt": r[side_key]["prompt"], "completion": trace})
    rng.shuffle(examples)
    if limit:
        examples = examples[:limit]
    return examples


def build_aux_examples(count: int, *, seed: int = 60_221) -> list[dict[str, str]]:
    """Fresh synthetic rows from the ORIGINAL spatial_oracle pair builder.

    Anti-forgetting mix: v0 was trained on ~30k broad-coverage rows; a map-only
    v1 diet would regress general competence. Aux rows reuse the frozen
    ``_build_state_pair`` sampler (never eval rows, never eval phrasings) with a
    fresh seed, so they add oracle-exact coverage without touching any eval set.
    """
    from harness_first.pipeline.spatial_oracle import (  # local import: private sampler
        TRAIN_PHRASING_FAMILIES,
        ALL_LAWS,
        _build_state_pair,
    )

    rng = random.Random(seed)
    from harness_first.pipeline.spatial_oracle import evaluate_scenario, render_prompt

    examples: list[dict[str, str]] = []
    idx = 0
    while len(examples) < count:
        law = ALL_LAWS[idx % len(ALL_LAWS)]
        phrasing = TRAIN_PHRASING_FAMILIES[(idx // len(ALL_LAWS)) % len(TRAIN_PHRASING_FAMILIES)]
        behavior = "flip" if idx % 5 else "hold"  # ~80% flips, mirroring v0 mix
        idx += 1
        orig_state, pert_state, _note = _build_state_pair(rng, law, behavior)
        for state in (orig_state, pert_state):
            ans = "True" if evaluate_scenario(state) else "False"
            completion = oracle_check_trace(state)
            if completion.rsplit("\n", 1)[-1] != ans:
                raise RuntimeError(f"aux trace mismatch on law={law}")
            examples.append({"prompt": render_prompt(state, phrasing), "completion": completion})
    return examples[:count]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--corpus", type=Path, default=Path("data/map_tile_corpus_v1"))
    ap.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--output", type=Path, default=Path("models/geos-reasoner-v1-lora"))
    ap.add_argument("--limit", type=int, default=None, help="cap examples (smoke runs)")
    ap.add_argument("--epochs", type=float, default=3.0)
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--grad-accum", type=int, default=2)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--lora-r", type=int, default=32)
    ap.add_argument("--aux-count", type=int, default=3000,
                    help="fresh synthetic rows from the original oracle sampler (anti-forgetting mix)")
    args = ap.parse_args()

    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import SFTConfig, SFTTrainer

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable — train on the RTX 5090, not CPU")

    examples = load_sft_examples(args.corpus / "map_train_pool.jsonl", limit=args.limit)
    print(f"map examples: {len(examples)}")
    if args.aux_count > 0:
        aux = build_aux_examples(args.aux_count)
        print(f"aux (original-oracle) examples: {len(aux)}")
        examples = examples + aux
        random.Random(17).shuffle(examples)
    print(f"total SFT examples: {len(examples)}")
    ds = Dataset.from_list(
        [
            {
                "prompt": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": ex["prompt"]},
                ],
                "completion": [{"role": "assistant", "content": ex["completion"]}],
            }
            for ex in examples
        ]
    )

    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
    )
    model.config.use_cache = False

    peft_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_r * 2,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )

    trainer = SFTTrainer(
        model=model,
        args=SFTConfig(
            output_dir=str(args.output),
            per_device_train_batch_size=args.batch_size,
            gradient_accumulation_steps=args.grad_accum,
            num_train_epochs=args.epochs,
            learning_rate=args.lr,
            lr_scheduler_type="cosine",
            warmup_steps=20,
            logging_steps=10,
            save_strategy="epoch",
            bf16=True,
            gradient_checkpointing=True,
            max_length=768,
            completion_only_loss=True,
            report_to=[],
            seed=17,
        ),
        train_dataset=ds,
        processing_class=tokenizer,
        peft_config=peft_config,
    )
    trainer.train()
    trainer.save_model(str(args.output))
    tokenizer.save_pretrained(str(args.output))
    print(f"adapter saved to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
