# FlashX → `.rts.png` Native Geometry OS Apps Roadmap (Decision-Gated)

- **Date:** 2026-12-18
- **Status:** ACTIVE — FlashX `rung013` (`a95254f`) + GeOS `rung393–396` (`pixel_page` + live `api:` pump) LANDED
- **Companions:**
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
- **Verified Reasoning & Box Cores:**
  - Separation Loop (`14B Front Door → FrontDoorRouter → geos-reasoner-v0`): **`99.3%`** on blind Eval B.
  - Track B2 Box Substrate (`geos_boxes.rts.png` + `box_query.wgsl`): **`710/710`** parity (`7.9e-06`), **`0.42 ms` / 10k** GPU batch, live HTTP `GET /api/box-identity` (`2.5 ms` single query) on `:1`, with **724-concept empty pixel headroom** inside the `256×256` atlas.

---

## Phase 0 — Stage Wiring & Arc-2 Visual Boot Proof *(In Flight)*

- **Scope:**
  1. Land `flashx` `rung014` (stage wiring + watch `rung012` write-back so `rung013` stays `LANDED`).
  2. Author **`geos_cockpit.rts.png`** in FlashX — 3 tabs (`[STATUS]`, `[BOXES]`, `[FACTORY]`) + body card + `[REFRESH]` (`api:host_status`).
  3. Boot `geos_cockpit.rts.png` inside a real Geometry OS tenant on `:1`.
- **Exit Gate:**
  - Deterministic round-trip SHA on `geos_cockpit.rts.png`
  - `xdotool`-verified window identity + non-black present-buffer pixel receipt on `:1`
  - Live tab click (`page:status` → `page:boxes` → `page:factory`) + live `api:host_status` bytes rendered in the body widget

---

## Phase 1 — Pre-Compile 5-Law Validation & Fail-Closed API Expansion

- **Scope:**
  1. **Pre-compile 5-Law Gate in FlashX (`export_pixel_page_spec`):** run `spatial_oracle` containment & disjointness checks over every page's widget bboxes before compiling `.rts.png` — reject overlapping buttons or out-of-stage widgets with exact law citations.
  2. **Additive Fail-Closed `api:*` Whitelist (`geometry_os_glyph`):** gate three read-only loopback endpoints behind `rung396`'s whitelist while keeping unknown actions fail-closed:
     - `api:box_identity` → loopback `127.0.0.1:11435/api/box-identity`
     - `api:factory_observe` → read-only lane queue summary (`geometry_os_glyph`, `harness_first`, `flashx`)
     - `api:rag_query` → read-only SQLite/FTS query returning witness-lettered passages (`[A]`, `[B]`)
- **Exit Gate:**
  - Overlapping FlashX fixture fails export (`RED` → `GREEN` gate)
  - `geos_cockpit.rts.png` renders live `box_identity` and `factory_observe` output on `:1`; unwhitelisted `api:*` endpoints still fail closed

---

## Phase 2 — Native App Wave & Track B2 UI Hierarchies

- **Scope:**
  1. **`zone_manager.rts.png`** (`[ZONES]`, `[CARVE]`, `[LAWS]`): visual execution-zone panel wired to the **`99.3%` Separation Loop** (`14B Front Door → FrontDoorRouter → geos-reasoner-v0 → wm.glyph Laws #1–#4`) for carving Tier-1 Glyph / Tier-2 Landlock+Seccomp / Tier-3 KVM XFCE zones.
  2. **`rag_reader.rts.png`** (`[SEARCH]`, `[FACTS]`, `[CITATIONS]`): zero-browser knowledge/Sefaria tile backed by read-only RAG + passage-letter attribution (`front_door.py` `witness_claim` law).
  3. **Track B2 UI Containment Harvest:** extract nested FlashX IR trees (`Widget ⊂ Panel ⊂ Page`) into incremental `+64px` box appends inside `geos_boxes.rts.png`'s 724-concept headroom — proving zero-forgetting (bit-identical existing 300 boxes).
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

---

## Standing Boundaries

- **Zero `.fla` reverse-engineering:** Flash MX remains an optional human drawing surface via `.swf`; FlashX IR is the native machine/visual authoring path; JSON/IR owns machine authoring.
- **Fail-closed host bridge:** Every new `api:*` endpoint is explicitly whitelisted, loopback-bound (`127.0.0.1`), and read-only by default; human-gated mutations respect `tick.lock`.
- **Single-lane ownership:** Tickets for `flashx` live in `flashx/.factory/`; tickets for `geometry_os_glyph` live in `geometry_os_glyph/.factory/`. No cross-repo queue mutation.
- **Public repo hygiene:** Zero `/home/<user>` paths, secrets, or unverified metrics in tracked files.
