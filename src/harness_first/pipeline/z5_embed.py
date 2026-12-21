"""z5_embed.py — Z5 frozen-encoder embedding cache (nomic-embed-text via local Ollama).

Cache-first law (spec §2.1 + pre-flight reminder #3): every text used by training,
calibration, or evaluation is embedded ONCE, L2-normalized, and stored in a
SHA-pinned artifact BEFORE any weight update, so training runs reproducibly with
Ollama stopped (VRAM released for the training run).

Requires numpy (`.venv-train`); talks to localhost:11434 (pure urllib — stdlib).
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from pathlib import Path

import numpy as np

OLLAMA_URL = "http://localhost:11434/api/embed"
EMBED_MODEL = "nomic-embed-text"
E_DIM = 768
Z5_DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "z5_adapter"


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def embed_batch(texts, batch_size=32, timeout=120):
    """Embed texts via Ollama; returns (N, E) float32 L2-normalized matrix (deterministic)."""
    out = np.empty((len(texts), E_DIM), dtype=np.float32)
    done = 0
    t0 = time.perf_counter()
    for i in range(0, len(texts), batch_size):
        chunk = list(texts[i:i + batch_size])
        payload = json.dumps({"model": EMBED_MODEL, "input": chunk}).encode()
        req = urllib.request.Request(OLLAMA_URL, data=payload,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read())
        vecs = body["embeddings"]
        assert len(vecs) == len(chunk), f"embed batch size mismatch {len(vecs)} != {len(chunk)}"
        arr = np.asarray(vecs, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        out[i:i + len(chunk)] = arr / norms
        done += len(chunk)
        if (i // batch_size) % 10 == 0:
            print(f"  embedded {done}/{len(texts)} ({time.perf_counter()-t0:.0f}s)", flush=True)
    return out


def build_cache(texts, out_dir=None):
    """Embed all texts, write embeddings_cache.npz + manifest with SHA pins. Returns manifest."""
    out = Path(out_dir) if out_dir else Z5_DATA_DIR
    out.mkdir(parents=True, exist_ok=True)
    uniq = sorted(set(texts))
    print(f"embedding {len(uniq)} unique texts via {EMBED_MODEL}...", flush=True)
    vecs = embed_batch(uniq)
    cache_path = out / "embeddings_cache.npz"
    np.savez_compressed(cache_path, texts=np.array(uniq, dtype=np.object_), vecs=vecs)
    cache_bytes = cache_path.read_bytes()
    manifest = {
        "model": EMBED_MODEL,
        "e_dim": E_DIM,
        "n_unique_texts": len(uniq),
        "normalized": "L2",
        "embeddings_cache_sha256": _sha_bytes(cache_bytes),
        "texts_list_sha256": _sha_bytes(json.dumps(uniq).encode()),
        "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (out / "embeddings_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"cache written: {cache_path} sha={manifest['embeddings_cache_sha256'][:16]}...", flush=True)
    return manifest


class EmbedLookup:
    """Loads the cache; lookup(text) -> np.float32[E] with Ollama NOT required."""

    def __init__(self, out_dir=None):
        out = Path(out_dir) if out_dir else Z5_DATA_DIR
        data = np.load(out / "embeddings_cache.npz", allow_pickle=True)
        self.texts = list(data["texts"])
        self.vecs = data["vecs"]
        self.index = {t: i for i, t in enumerate(self.texts)}
        # sanity: rows are L2-normalized
        norms = np.linalg.norm(self.vecs, axis=1)
        assert np.allclose(norms, 1.0, atol=1e-5), "cache rows not L2-normalized"

    def lookup(self, text):
        return self.vecs[self.index[text]]


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from harness_first.pipeline.z5_data import build_taxonomy_splits, load_zeroneg_rows

    splits = build_taxonomy_splits()
    rows, val = load_zeroneg_rows()
    texts = []
    for r in splits["train"] + splits["cal"] + splits["blind"]:
        texts += [r.get("child_text", r.get("a_text")), r.get("parent_text", r.get("b_text"))]
    for r in rows + val["cal"] + val["blind"]:
        texts += [r["input"], r["heard"], r["meant"]]
    manifest = build_cache([t for t in texts if t])
    print(json.dumps(manifest, indent=2))
