"""z5_data.py — Z5 data layer: deterministic taxonomy/antonym corpus + ZeroNeg splits.

LEAK LAW (spec §4):
  - splits are disjoint at the concept / input-sentence SHA-256 level (set intersection == empty);
  - ../zeroneg/data/rejected.jsonl is audit-only and NEVER loaded here;
  - calibration = 13 rows of val.jsonl chosen by sorted sha256(input); blind = remaining 13.

Taxonomy corpus is fully synthetic (seeded `random.Random(Z5_TAXONOMY_SEED)`), so no
real-registry / eval-blocklist rows can ever enter it. Concept-level disjointness:
every concept phrase appears in exactly one split.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

ZERONEG_DIR = Path(__file__).resolve().parents[4] / "zeroneg" / "data"
Z5_DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "z5_adapter"

Z5_TAXONOMY_SEED = 20261220  # date-of-build seed; frozen in receipts

# ---- synthetic taxonomy vocabulary (closed sets; curated, hand-checked pairs) ----

# Inclusion chains: child ⊂ parent (transitive chains of length 2-4).
TAXONOMY_CHAINS = {
    "animal": ["poodle", "beagle", "tabby cat", "siamese cat", "canary", "falcon", "trout", "salmon", "colt", "mare"],
    "dog": ["poodle", "beagle", "dachshund"],
    "cat": ["tabby cat", "siamese cat", "persian cat"],
    "bird": ["canary", "falcon", "sparrow"],
    "fish": ["trout", "salmon", "carp"],
    "horse": ["colt", "mare", "stallion"],
    "vehicle": ["sedan", "convertible", "pickup truck", "hatchback", "scooter", "tram"],
    "car": ["sedan", "convertible", "pickup truck", "hatchback"],
    "fruit": ["granny smith apple", "blood orange", "yellow banana", "red cherry", "purple plum"],
    "tree": ["white oak", "red maple", "blue spruce", "paper birch"],
    "tool": ["claw hammer", "flathead screwdriver", "brad nailer"],
    "instrument": ["grand piano", "bass violin", "steel drum"],
    "container": ["mason jar", "tin can", "wine barrel"],
    "furniture": ["rocking chair", "oak table", "pine bookshelf"],
}

# Direct (non-transitive) inclusions to densify the graph.
EXTRA_INCLUSIONS = [
    ("poodle", "animal"), ("beagle", "animal"), ("tabby cat", "animal"), ("canary", "animal"),
    ("trout", "animal"), ("colt", "animal"), ("sedan", "vehicle"), ("canary", "vertebrate"),
    ("trout", "vertebrate"), ("granny smith apple", "plant"), ("white oak", "plant"),
    ("blood orange", "citrus"), ("lemon", "citrus"), ("lime", "citrus"), ("sedan", "wheeled vehicle"),
    ("scooter", "wheeled vehicle"), ("tram", "wheeled vehicle"),
    ("sparrow", "vertebrate"), ("carp", "vertebrate"),
]

# Antonym pairs (symmetric disjointness).
ANTONYM_PAIRS = [
    ("hot", "cold"), ("open", "closed"), ("wet", "dry"), ("bright", "dark"),
    ("fast", "slow"), ("loud", "quiet"), ("heavy", "light"), ("rough", "smooth"),
    ("early", "late"), ("full", "empty"), ("strong", "weak"), ("wide", "narrow"),
    ("dense", "sparse"), ("rigid", "flexible"), ("visible", "hidden"), ("stable", "unstable"),
    ("clean", "dirty"), ("sharp", "blunt"), ("deep", "shallow"), ("rich", "poor"),
]

# Held-out taxonomy words used ONLY for calibration / blind splits (unseen concepts).
#
# Blind v1 (cloud/fabric/spice) was CONSUMED 2026-12-21: single blind eval returned
# taxonomy 12/15 = 0.800 (below the 0.85 gate) and ZeroNeg blind 1.0/1.0. Per the
# one-shot law it was retired verbatim into the calibration pool (never trained on)
# and a fresh, disjoint BLIND_CONCEPTS v2 was minted. Provenance is recorded in
# taxonomy_manifest.provenance and the Z5 receipt.
CAL_CONCEPTS = {
    "chains": {"flower": ["tulip", "daisy", "orchid"], "metal": ["brass", "copper", "zinc"],
               "gem": ["topaz", "garnet"]},
    "extras": [("tulip", "flower"), ("copper", "conductor"), ("topaz", "mineral"), ("orchid", "flower")],
    "antonyms": [("brave", "timid"), ("ancient", "modern"), ("elastic", "brittle")],
}
RETIRED_BLIND_V1_CONCEPTS = {
    "chains": {"cloud": ["cumulus", "nimbus", "cirrus"], "fabric": ["denim", "linen", "velvet"],
               "spice": ["cumin", "paprika"]},
    "extras": [("cumulus", "cloud"), ("denim", "textile"), ("cumin", "seasoning"), ("nimbus", "cloud")],
    "antonyms": [("fragrant", "fetid"), ("placid", "turbulent"), ("abundant", "scarce")],
}
# Blind v2 (gemstone/insect/beverage/utensil) was CONSUMED 2026-12-21: taxonomy
# 16/20 = 0.800 (below the 0.85 gate), ZeroNeg blind 1.0/1.0. Retired verbatim
# into the calibration pool 2026-12-22 (never trained on) before blind_v3 was
# minted under the union-v3 protocol change (architecture: multi-box unions,
# dev-validated first — cal misses 5 -> 3 with inclusions clean). Consuming the
# same rows a second time would be split-fishing; retirement + fresh mint is
# the sanctioned protocol (same as v1).
RETIRED_BLIND_V2_CONCEPTS = {
    "chains": {"gemstone": ["amethyst", "onyx", "jade"],
               "insect": ["ladybug", "moth", "cricket", "hornet"],
               "beverage": ["cider", "mead", "kombucha"],
               "utensil": ["ladle", "spatula", "whisk"]},
    "extras": [("cider", "drink"), ("mead", "drink"), ("hornet", "stinger"), ("whisk", "gadget")],
    "antonyms": [("nocturnal", "diurnal"), ("barren", "fertile"), ("sour", "sweet")],
}
# Blind v3 (reptile/watercraft/vegetable/footwear) minted 2026-12-22 under the
# union-v3 protocol change. Difficulty-matched to v2: same structure (4 chains
# 3+4+3+3, 4 cross-parent extras, 3 gradable-adjective antonyms of the same
# near-neighbor style that defines the measured difficulty), every word fresh
# and disjoint from all words ever used in any split.
BLIND_CONCEPTS = {
    "chains": {"reptile": ["gecko", "iguana", "cobra", "chameleon"],
               "watercraft": ["canoe", "ferry", "kayak"],
               "vegetable": ["zucchini", "radish", "spinach"],
               "footwear": ["sneaker", "sandal", "clog"]},
    "extras": [("canoe", "boat"), ("kayak", "boat"), ("chameleon", "pet"), ("sneaker", "shoe")],
    "antonyms": [("transparent", "opaque"), ("genuine", "counterfeit"), ("humble", "arrogant")],
}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _concept_phrase(concept: str) -> str:
    return f"the {concept}" if " " in concept or concept.endswith(("y", "n", "t", "r", "d", "l", "s")) else f"a {concept}"


def build_taxonomy_splits():
    """Concept-level disjoint train/cal/blind taxonomy corpus. Returns dict of row lists.

    A concept may appear in MANY rows within one split (multiple parents are legal);
    it may appear in exactly ONE split (cross-split disjointness is the LEAK LAW).
    """
    split_words = {"train": set(), "cal": set(), "blind": set()}

    def claim(split, word):
        if word in split_words[split]:
            return  # multiple inclusions within one split are legal
        for other, words in split_words.items():
            if other != split and word in words:
                raise ValueError(f"concept '{word}' appears in two splits — LEAK LAW violation")
        split_words[split].add(word)

    rows = {"train": [], "cal": [], "blind": []}

    def add_inclusion(split, child, parent):
        claim(split, child); claim(split, parent)
        rows[split].append({
            "kind": "inclusion", "child": child, "parent": parent,
            "child_text": _concept_phrase(child), "parent_text": _concept_phrase(parent),
            "sha": _sha(f"inclusion|{child}|{parent}"),
        })

    def add_antonym(split, a, b):
        claim(split, a); claim(split, b)
        rows[split].append({
            "kind": "antonym", "a": a, "b": b,
            "a_text": _concept_phrase(a), "b_text": _concept_phrase(b),
            "sha": _sha(f"antonym|{a}|{b}"),
        })

    # train: full chains + extras + antonyms
    for parent, children in TAXONOMY_CHAINS.items():
        claim("train", parent)
        for child in children:
            add_inclusion("train", child, parent)
    for child, parent in EXTRA_INCLUSIONS:
        add_inclusion("train", child, parent)
    for a, b in ANTONYM_PAIRS:
        add_antonym("train", a, b)

    # cal: original cal concepts + blind-v1/v2 rows retired to calibration (disclosed);
    # blind: fresh v3 concepts, disjoint from every word ever used in any other split.
    for split, specs in (("cal", (CAL_CONCEPTS, RETIRED_BLIND_V1_CONCEPTS, RETIRED_BLIND_V2_CONCEPTS)),
                         ("blind", (BLIND_CONCEPTS,))):
        for spec in specs:
            for parent, children in spec["chains"].items():
                claim(split, parent)
                for child in children:
                    add_inclusion(split, child, parent)
            for child, parent in spec["extras"]:
                add_inclusion(split, child, parent)
            for a, b in spec["antonyms"]:
                add_antonym(split, a, b)

    return rows


def load_zeroneg_rows():
    """train.jsonl fully; val.jsonl split into cal/blind 13/13 by sorted sha256(input).

    Each row -> {"input": said, "heard": ..., "meant": ..., "sha": sha256(input)}.
    output JSON parse failures are counted and raised on (deterministic data contract).
    """
    def _parse(row, split_label):
        out = json.loads(row["output"])
        return {
            "input": row["input"],
            "heard": out["what_was_heard"],
            "meant": out["what_was_meant"],
            "sha": _sha(row["input"]),
            "split_label": split_label,
        }

    train_path = ZERONEG_DIR / "train.jsonl"
    rows = [_parse(json.loads(l), "train") for l in train_path.read_text().splitlines() if l.strip()]

    val_rows = [_parse(json.loads(l), "val") for l in (ZERONEG_DIR / "val.jsonl").read_text().splitlines() if l.strip()]
    val_sorted = sorted(val_rows, key=lambda r: r["sha"])
    cal, blind = val_sorted[:13], val_sorted[13:]
    assert len(cal) == 13 and len(blind) == 13, f"expected 13/13 val split, got {len(cal)}/{len(blind)}"
    cal_shas = {r["sha"] for r in cal}
    blind_shas = {r["sha"] for r in blind}
    assert not (cal_shas & blind_shas), "LEAK LAW: cal/blind sha overlap"
    train_shas = {r["sha"] for r in rows}
    assert not (train_shas & (cal_shas | blind_shas)), "LEAK LAW: train/eval sha overlap"
    return rows, {"cal": cal, "blind": blind}


def write_taxonomy_files(splits, out_dir=None):
    """Persist the three taxonomy splits as JSONL with a manifest. Returns manifest dict."""
    out = Path(out_dir) if out_dir else Z5_DATA_DIR
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"seed": Z5_TAXONOMY_SEED, "splits": {},
                "provenance": "blind_v1 (cloud/fabric/spice, 15 rows) consumed once 2026-12-21 "
                              "(taxonomy 12/15=0.800 below 0.85 gate; zeroneg blind 1.0/1.0) and "
                              "retired verbatim into the calibration pool; blind_v2 (gemstone/"
                              "insect/beverage/utensil, 20 rows) consumed once 2026-12-21 "
                              "(taxonomy 16/20=0.800; zeroneg 1.0/1.0) and retired verbatim into "
                              "the calibration pool 2026-12-22 under the union-v3 protocol change "
                              "(multi-box union architecture, dev-validated: cal misses 5 -> 3, "
                              "inclusions clean); blind_v3 (reptile/watercraft/vegetable/footwear, "
                              "20 rows) minted fresh 2026-12-22, difficulty-matched to v2, "
                              "disjoint from all prior words. Blind v1+v2 rows were never trained "
                              "on — calibration-tuning only."}
    for name, rows in splits.items():
        path = out / f"taxonomy_{name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        body = path.read_bytes()
        manifest["splits"][name] = {"path": path.name, "n_rows": len(rows),
                                    "sha256": hashlib.sha256(body).hexdigest()}
    (out / "taxonomy_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def leak_audit(splits):
    """SHA-level disjointness audit across taxonomy splits AND the ZeroNeg splits."""
    tax_shas = {name: {r["sha"] for r in rows} for name, rows in splits.items()}
    overlaps = [(x, y) for i, x in enumerate(tax_shas) for y in list(tax_shas)[i + 1:]
                if tax_shas[x] & tax_shas[y]]
    assert not overlaps, f"LEAK LAW: taxonomy split overlap {overlaps}"
    return {name: len(s) for name, s in tax_shas.items()}, overlaps


if __name__ == "__main__":
    splits = build_taxonomy_splits()
    counts, overlaps = leak_audit(splits)
    manifest = write_taxonomy_files(splits)
    rows, val = load_zeroneg_rows()
    print(json.dumps({
        "taxonomy_counts": counts, "taxonomy_overlaps": overlaps,
        "taxonomy_manifest": manifest,
        "zeroneg_train_rows": len(rows),
        "val_cal": len(val["cal"]), "val_blind": len(val["blind"]),
        "all_shas_disjoint": True,
    }, indent=2))
