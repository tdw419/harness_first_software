# RECEIPT — r19: Land hardened Ollama judge adapter

## What PASS proves
The stdlib-only Ollama adapter converts schema-validated Front Door IRs for all
five spatial laws into the trained canonical prompt family, sends deterministic
`/api/generate` requests, and accepts only a boolean verdict on the response's
last line. The regression gate covers the two previously fragile shapes:
`lod_zoom` works without a supplied workspace, and `capability_band` preserves
its memory bounds. Host schemes other than HTTP(S), malformed responses,
transport failures, and non-boolean final lines are rejected. A mocked
end-to-end request passes through `FrontDoorRouter` with status `ok`. The fresh
repository suite passes 512 tests with no failures.

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_ollama_judge.py -q
........                                                                 [100%]
8 passed in 0.01s

timeout 160s uv run pytest -q
........................................................................ [ 14%]
........................................................................ [ 28%]
........................................................................ [ 42%]
........................................................................ [ 56%]
........................................................................ [ 70%]
........................................................................ [ 84%]
........................................................................ [ 98%]
........                                                                 [100%]
512 passed in 75.83s (0:01:15)

uv run python -c "from harness_first.pipeline.front_door import validate_spatial_action; from harness_first.pipeline.ollama_judge import render_prompt; print(render_prompt(validate_spatial_action({'route':'spatial_action','law':'lod_zoom','target':{'name':'T','rect':{'x1':0,'y1':0,'x2':320,'y2':200}},'camera':{'zoom':0.5,'min_px':64}}))[-60:])"
pace icon. Is T interactive at z=0.50? Answer True or False.
```

## What this does NOT prove (proof-limiting section — required)
- No live `geos-reasoner-v0` model answered through this path; transport is
  mocked. The live export and five-law smoke gate remain r20 scope.
- PASS proves wiring, validation, prompt coverage, and strict parsing, not the
  neural judge's accuracy. The deterministic spatial oracle remains the source
  of truth.
- No latency, throughput, VRAM, GGUF reproducibility, or Ollama deployment
  claim is made by this receipt.
