# FlashX → `.rts.png` Native Geometry OS Apps Roadmap (Decision-Gated)

- **Date:** 2026-12-18 (refreshed 2026-12-18: runtime ladder + fleet staged + friction-gated v0→v1 gate)
- **Status:** ACTIVE — FlashX `rung013`/`rung014` LANDED; GeOS `rung393–396` LANDED (`pixel_page` + live `api:` pump); **4-tile fleet compile+census verified, staged for mounting**; runtime ladder `rung397→398→399` in flight
- **Companions:**
  - `docs/FLASHX_RTS_APP_GUIDE.md` — step-by-step developer guide for building
    and verifying native `.rts.png` apps with the FlashX method
  - `docs/GEOMETRIC_REASONING_ROADMAP.md`
  - `docs/2026-12-12-geometric-reasoning-separation-architecture.md`
  - `docs/SYSMON_FX_UI_SPEC.md` — clean-room §0a/§4/UI_SPEC for the first
    Phase-2-class app tile (Target #3, reference = own host; 2026-12-18)
  - `docs/DECK_FX_UI_SPEC.md` — clean-room §0a/§4/UI_SPEC for the HyperCard-
    style card-stack tile (Target #2, Phase-3 `geos_studio_mini` precursor;
    2026-12-18)

---

## Measured Foundation (Do Not Re-Derive)

- **Visual Authoring Bridge (`flashx` `rung013` @ `a95254f`, `186/186` passed):**
  `export_pixel_page_spec` emits byte-deterministic `pixel_page_spec.json` (mailbox law, action whitelist, `prefix__TEXT__action` contract, fail-closed widget laws) and compiles end-to-end through `pixel_page_compile.py` into a real `4096×4096` RGBA `.rts.png`.
- **Optional Human Drawing Bridge (`geometry_os_glyph`):**
  `programs/swf_to_pixel_page.py` (stdlib SWF6 + `DefineSprite` recursion) converts Flash MX `Ctrl+Enter` `.swf` exports into the exact same `pixel_page_spec.json` contract.
- **Native Runtime (`geometry_os_glyph` `rung393–396`):**
  `pixel_page.glyph` renders multi-page `.rts.png` apps with 0 ms in-PNG `page:*` tab swaps and fail-closed `api:*` host round-trips (`api:host_status` live day one).
- **Stage Wiring (`flashx` `rung014` @ `4b5d2a63`, LANDED):**
  live stage pointer/keyboard wiring; queue_state.json status reconciliation still pending on the flashx lane (stale-tick write-back race, no artifact damage).
- **Verified 4-Tile Fleet (compile + `--verify` + `--census` GREEN, `clr_counts` all zero):**
  `geos_cockpit` (3p/18w) · `pixelcalc_fx` (1p/11w, v0 octal) · `sysmon_fx` (4p/32w, spec: `docs/SYSMON_FX_UI_SPEC.md`) · `deck_fx` (4p/32w, spec: `docs/DECK_FX_UI_SPEC.md`). All artifacts + verify harnesses in the shared scratch build dir; canonical SHAs pinned in each spec's receipt.
- **Measured envelope gap (do not re-derive):** `export_pixel_page_spec` does not emit per-widget `color`, so every fleet widget renders the compiler default `[255,255,255]` — the diverged palettes specified in SYSMON/DECK §6 are UNIMPLEMENTED on-screen until the emitter-only RGB forwarding lands (Phase 1, item 2). Details: `docs/FLASHX_RTS_APP_GUIDE.md` pitfall 7.
- **Verified Reasoning & Box Cores:**
  - Separation Loop (`14B Front Door → FrontDoorRouter → geos-reasoner-v0`): **`99.3%`** on blind Eval B.
  - Track B2 Box Substrate (`geos_boxes.rts.png` + `box_query.wgsl`): **`710/710`** parity (`7.9e-06`), **`0.42 ms` / 10k** GPU batch, live HTTP `GET /api/box-identity` (`2.5 ms` single query) on `:1`, with **724-concept empty pixel headroom** inside the `256×256` atlas.

---

## Phase 0 — Stage Wiring & Arc-2 Visual Boot Proof *(DONE 2026-12-18)*

- **Scope:**
  1. ~~Land `flashx` `rung014`~~ **DONE** (LANDED `4b5d2a63`; queue reconciliation pending).
  2. ~~Author **`geos_cockpit.rts.png`**~~ **DONE** (compiled, round-trip + census GREEN).
  3. ~~Boot `geos_cockpit.rts.png` inside a real Geometry OS tenant on `:1`~~ **DONE** (`rung397` LANDED 11:59, receipt `.factory/receipts/rung397_RECEIPT.md`).
  4. ~~**Universal mounting rails**~~ **DONE** — the full ladder LANDED with receipts: `rung397` (`:1` cockpit boot) → `rung398` (click `(x, y)` pump payload; `api:calc` 1+2=3 proved live) → `rung399` (universal `.rts.png` mounter at `(x, y)`, fail-closed SHA refusal, 7/7 GREEN) → `rung400` (restart survival, registry restored across process death, 3/3 GREEN) → `rung401` (8-tile scale proof: mounted, served, persisted, restored byte-identically with restore-time Law-2 disjointness; VERIFIED-WITH-RESIDUAL — order-derived blame, 2-of-8 draw census documented in receipt) → `rung402` (registry fsync-before-rename durability, RED→GREEN). Staged 4-tile fleet is now mountable side-by-side on `:1`.
- **Exit Gate:** ~~deterministic round-trip SHA~~ **(met)**; live window identity, present-buffer pixels, and live tab clicks + `api:host_status` bytes **met per rung397/398 receipts**.

---

## Phase 1 — Pre-Compile 5-Law Validation & Fail-Closed API Expansion

- **Scope:**
  1. **Pre-compile 5-Law Gate in FlashX (`export_pixel_page_spec`):** run `spatial_oracle` containment & disjointness checks over every page's widget bboxes before compiling `.rts.png` — reject overlapping buttons or out-of-stage widgets with exact law citations. *Status: proven as an external harness step in all four fleet builds (RED legs: nested-widget overlap + OOB both refused); folding it INTO the exporter so every export self-gates is the remaining open work.*
  2. **RGB color forwarding (`export_pixel_page_spec`, emitter-only — LEAPFROG):** forward `LibrarySymbol` fill RGB through the spec so `pixel_page_compile.py`'s `w.get("color", "#ffffff")` reads real values, closing the measured all-white fleet gap (`[255,255,255]` default) and implementing SYSMON/DECK §6's diverged palettes. Zero `.glyph` runtime / `.equ` layout risk; verify via `manifest.widgets[*].color != [255,255,255]` after recompile.
  3. **Additive Fail-Closed `api:*` Whitelist (`geometry_os_glyph`):** gate read-only loopback endpoints behind `rung396`'s whitelist while keeping unknown actions fail-closed. **Endpoint names are FROZEN in the companion specs' §4 pinned maps** — the whitelist rung cites them as source of truth to prevent string-pool churn:
     - `api:host_status` (LIVE day one)
     - `api:tile_list` → booted `.rts.png` tile census (SYSMON §4)
     - `api:box_identity` → loopback `127.0.0.1:11435/api/box-identity` (backend measured DOWN 2026-12-18 — BOXES refusal path ships RED-first)
     - `api:factory_observe` → read-only lane queue summary (`geometry_os_glyph`, `harness_first`, `flashx`)
     - `api:deck_index` / `api:deck_c1..c3` → deck_fx JSON fixture reads (DECK §4; collapses to a single `api:deck_read` post-`rung398` via click `(x, y)`)
     - `api:rag_query` → read-only SQLite/FTS query returning witness-lettered passages (`[A]`, `[B]`) — not consumed by a staged tile yet; schedule with `rag_reader`
  4. **Oracle #2b — Real-geometry reasoner corpus (MEASURED 2026-12-18):** `src/harness_first/pipeline/map_tile_corpus.py` turns the REAL `MountedTileRegistry` snapshots (`rung401`, 8 tiles) into strictly validated PairRecord/v1 counterfactuals — eval built from real scenes (scene-level LEAK LAW: `x-eval-blocklist=true`, train pool is synthetic grid compositions rejection-sampled against eval scene fingerprints). Zero-shot `geos-reasoner-v0` via the trained CHECK SYS (`ollama_judge`): **86.7% in-grammar (52/60), 82.5% grammar-shift (33/40)** — both below the exit gates (≥90% strict flips / ≥95% in-grammar); weakest law = disjointness (75% / 62%, touching-edge boundary). Strict pair-flip gating (both sides of a record correct) added 2026-12-18 evening: v0 = **73% in-grammar / 65% grammar-shift strict** — the honest v1 bar. Frozen corpus + scores: `data/map_tile_corpus_v1/`. The hard gate (`tile_mount.rs` + oracle) is never bypassed either way.
     - **v1 run #1 (MEASURED, honest regression):** LoRA r=32 on the raw Qwen2.5-1.5B-Instruct base, 3k law-weighted map rows + 3k fresh-oracle aux rows, oracle-exact CHECK-line traces. e1 (1 epoch): in-grammar strict **87%** (+14 over v0) but grammar-shift strict **55%** (-10); e3 (3 epochs) 77%/65%. The **100-pair frozen synth-eval probe** (held-out phrasings on synthetic scenes, `map_eval_synth.jsonl`, byte-stable) settled it: v0 85.5% >> e3 74.5% > e1 68.5% — training on the raw base *damaged* phrasing robustness v0 already had. Lesson: do not LoRA a raw base when a domain-trained base exists.
     - **v1 run #2 (MEASURED, failed gate):** LoRA (lr 5e-5, 2 epochs) on v0's full HF weights. synth probe 76.0% < v0's 85.5%; in-grammar strict 70% < 73%; worst regressions lod_zoom/capability_band. Three runs now confirm the v0 card's own measured history (2026-12-17, Eval B): standalone-1.5B SFT ceiling ~71% blind, DPO made it worse, and the **two-tier loop (14B front door → 1.5B judge) = 99.3%** is the architecture that clears open-world phrasing. Conclusion: the map adjudication path is front door → canonical oracle render → v0-class judge (advisory) → `tile_mount.rs` + oracle own truth; standalone v1 SFT is retired as a gate strategy, adapters kept on disk for reference (`models/geos-reasoner-v{1,2}-lora`).
- **Exit Gate:**
  - Overlapping FlashX fixture fails export (`RED` → `GREEN` gate)
  - Recompiled fleet tiles show non-default per-widget colors in the manifest
  - `geos_cockpit.rts.png` renders live `box_identity` and `factory_observe` output on `:1`; unwhitelisted `api:*` endpoints still fail closed

---

## Phase 2 — Native App Wave & Track B2 UI Hierarchies

- **Scope:**
  1. **Staged fleet (awaiting `rung399` mounting):** `geos_cockpit`, `pixelcalc_fx`, `sysmon_fx`, `deck_fx` — all four compile+verify+census GREEN and staged for simultaneous `(x, y)` mounts on `:1` ahead of the items below. Live-click receipts on the mounted fleet are the proof that moves the method from "proven compiler" to "real OS shell."
  2. **`zone_manager.rts.png`** (`[ZONES]`, `[CARVE]`, `[LAWS]`): visual execution-zone panel wired to the **`99.3%` Separation Loop** (`14B Front Door → FrontDoorRouter → geos-reasoner-v0 → wm.glyph Laws #1–#4`) for carving Tier-1 Glyph / Tier-2 Landlock+Seccomp / Tier-3 KVM XFCE zones.
  3. **`rag_reader.rts.png`** (`[SEARCH]`, `[FACTS]`, `[CITATIONS]`): zero-browser knowledge/Sefaria tile backed by read-only RAG + passage-letter attribution (`front_door.py` `witness_claim` law).
  4. **Track B2 UI Containment Harvest:** extract nested FlashX IR trees (`Widget ⊂ Panel ⊂ Page`) into incremental `+64px` box appends inside `geos_boxes.rts.png`'s 724-concept headroom — proving zero-forgetting (bit-identical existing 300 boxes).
- **Exit Gate:**
  - Violating carve request rejected by `wm.glyph` before any pixel moves; valid carve renders visibly on `:1`
  - Incremental `+64px` UI-hierarchy append passes bit-identical prefix SHA + `box_query.wgsl` parity

---

## Phase 3 — Self-Editing HyperCard Loop (`geos_studio_mini.rts.png`)

- **Scope:**
  Author a native Geometry OS `.rts.png` inspector/editor in FlashX that:
  1. Unpacks any compiled `pixel_page` `.rts.png` widget table back into editable boxes,
  2. Lets the operator nudge `(x, y, w, h)` or edit labels/actions with live 5-Law validation, and
  3. Re-packs a deterministic, SHA-verified `.rts.png` directly inside Geometry OS.
- **Exit Gate:**
  - Open `geos_cockpit.rts.png` inside `geos_studio_mini.rts.png` → edit one button → re-pack → verify round-trip SHA & live boot on `:1` with zero external authoring tool.
  - **Graduation gate:** at this point FlashX (Python authoring tooling) has succeeded as the *incubator* — native `.rts.png` tiles can inspect, 5-law validate, and repack other tiles inside Geometry OS itself — rather than becoming a permanent external dependency.

---

## pixel_page v0 → v1 Evolution Gate (Friction-Gated)

Two strictly separated upgrade classes; the governing rule (adopted 2026-12-18): **upgrade only where a live-mounted tile demonstrably hits friction** — every change below must cite the mounted-tile failure that motivates it.

- **Class A — emitter-only (no runtime/layout risk):** RGB color forwarding (already leapfrogged into Phase 1 — closes the measured white-tile gap without any mounted-tile friction, because it is a spec-compliance fix, not a capability upgrade).
- **Class B — coordinated layout-v2 + `.equ` runtime changes (gate hard):**
  - LE16 click coordinates (>255 window law) and/or larger windows
  - `MAX_WIDGETS` > 32 (fixed `PAGE_TABLE`/`ACTION_TABLE`/`STRING_POOL` offsets are hardwired into `pixel_page.glyph` — a cap bump shifts every downstream address and breaks the rung394 additive no-clobber law for landed atlas bytes)
  - larger dynamic text buffer (>1024 B pool), keyboard + scroll events alongside click `(x, y)`
- Heavy apps that outgrow the tile envelope belong in Tier-2 Landlock+Seccomp / Tier-3 KVM XFCE zones carved by `zone_manager` — not in envelope inflation.

---

## Standing Boundaries

- **Zero `.fla` reverse-engineering:** Flash MX remains an optional human drawing surface via `.swf`; FlashX IR is the native machine/visual authoring path; JSON/IR owns machine authoring.
- **Fail-closed host bridge:** Every new `api:*` endpoint is explicitly whitelisted, loopback-bound (`127.0.0.1`), and read-only by default; human-gated mutations respect `tick.lock`.
- **Single-lane ownership:** Tickets for `flashx` live in `flashx/.factory/`; tickets for `geometry_os_glyph` live in `geometry_os_glyph/.factory/`. No cross-repo queue mutation.
- **Public repo hygiene:** Zero `/home/<user>` paths, secrets, or unverified metrics in tracked files.
