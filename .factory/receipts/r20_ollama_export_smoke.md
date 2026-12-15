# RECEIPT — r20: Ollama export + live smoke gate

## What PASS proves
The cycle-6 adapter cleared its required precondition at 92.5% strict on the
held-out spatial frame gate (threshold: 90%). A repeatable, public-path-safe
export helper is now packaged as `harness-first-ollama-export`: it requires
explicit adapter, output, merge-Python, and GGUF-converter paths; hashes the
adapter config and weights before cache reuse; merges the adapter; converts to
q8_0 GGUF; writes a Modelfile using the judge adapter's exact system prompt;
runs `ollama create`; and gates completion on five schema-valid Front Door
routes returning `status=ok`. Unit gates exercise the complete orchestration
with isolated external-command doubles. The already-exported live
`geos-reasoner-v0` model then passed the real five-law Front Door transport
smoke 5/5. The fresh full repository suite passes 516 tests.

## Commands and outputs (paired in the same fence)

RED-first evidence before `export_ollama.py` existed:

```bash
uv run pytest tests/test_export_ollama.py -q
E   ModuleNotFoundError: No module named 'harness_first.pipeline.export_ollama'
1 error in 0.07s
```

Targeted export, adapter, and live model evidence:

```bash
uv run pytest tests/test_export_ollama.py tests/test_ollama_judge.py -q
............                                                             [100%]
12 passed in 0.02s

ollama list | rg '^geos-reasoner-v0'
geos-reasoner-v0:latest    3a5e4ba1f3ba    1.6 GB    24 hours ago

nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader
11701 MiB, 12284 MiB

uv run python -c '<run export_ollama._run_smoke(make_ollama_judge())>'
containment      status=ok       judge=True  oracle=True  agree=True
disjointness     status=ok       judge=True  oracle=True  agree=True
pinning          status=ok       judge=False oracle=False agree=True
lod_zoom         status=ok       judge=True  oracle=True  agree=True
capability_band  status=ok       judge=True  oracle=True  agree=True
SMOKE: 5/5 status=ok; 5/5 agreement
```

Full regression gate:

```bash
timeout 160s uv run pytest -q
........................................................................ [ 13%]
........................................................................ [ 27%]
........................................................................ [ 41%]
........................................................................ [ 55%]
........................................................................ [ 69%]
........................................................................ [ 83%]
........................................................................ [ 97%]
............                                                             [100%]
516 passed in 75.48s (0:01:15)
```

## What this does NOT prove (proof-limiting section — required)
- The live smoke proves export and wiring across all five routes. Its 5/5
  agreement is only five canonical examples, not an accuracy benchmark; the
  deterministic oracle and held-out paired gates remain authoritative.
- The repository helper's merge and GGUF command orchestration is isolated in
  unit tests. This receipt does not claim a second expensive byte-for-byte
  rebuild of the already-live cycle-6 model using the newly packaged wrapper.
- The VRAM line is whole-device occupancy at measurement time, not isolated
  per-model consumption or a capacity guarantee.
- q8_0 behavior is proven for this model and host only; other quantizations,
  model families, GPU architectures, and Ollama versions are outside scope.
