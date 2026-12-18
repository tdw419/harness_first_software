# deck_fx — Clean-Room UI Spec (Card-Stack Deck `.rts.png` tile)

- **Date:** 2026-12-18
- **Target:** `deck_fx.rts.png` — FlashX IR → `pixel_page_spec.json` → `compile_rts` → `.rts.png`
- **Methodology:** `xdreamweaver/docs/CLONE_METHODOLOGY.md` §0a / §4 / §3
- **Selected as Target #2 (Phase-3 Precursor):** HyperCard-style card stack
  mapping cards directly onto FlashX keyframes (`page:*`) for 0 ms GPU-native
  card flipping, backed by a local first-party JSON card deck fixture. Zero
  third-party binaries, zero Mac ROMs, zero licensing surface. Bridges
  directly into Phase 3 (`geos_studio_mini.rts.png`) where the same 4-page
  index+card grammar inspects compiled `.rts.png` widget tables.

---

## 1. PROVENANCE — §0a Pre-Flight Legal Gate Record

1. **PURPOSE:** Personal GeOS visual card-stack utility and Phase-3
   `geos_studio_mini` architectural precursor on the operator's own machine;
   no commercial distribution or market substitute.
2. **EULA/CONTRACT:** N/A — zero third-party binary or ROM observed. The
   reference fixture is a first-party JSON card deck authored locally by the
   operator.
3. **ACCESS CONTROLS:** None circumvented. Read-only local file fixture
   (deterministic 3-card JSON deck); no DRM, no external network calls.
4. **PATENTS:** Card-stack navigation ergonomics (index card + sequential
   `NEXT` flip + random-access card jump + fixed background chrome) date to
   1987–1998 (HyperCard 1.x–2.4) — well past 20-year utility and 14-year
   design patent windows. Re-run FTO before any external distribution.
5. **TRADE DRESS:** Deliberately diverged from classic monochrome Macintosh
   chrome. No Mac menu bar, no classic HyperCard icons, no Venetian-blind
   dissolves, no brand strings. Palette is a diverged GeOS-native dark-ink
   and teal/copper family (see §6). Compiler structurally prohibits asset or
   bitmap import (`export_pixel_page_spec` emits geometry + ASCII + routes
   only).

**AI-agent separation note:** Reference data is a first-party local JSON
fixture with no third-party expressive assets to observe; single-context
authoring is clean here. Full dirty/clean split remains mandatory whenever a
third-party binary target (e.g., Target #1 `calc.exe`) starts.

---

## 2. §4 SCOPE FILTER — Feature Surface vs. Measured Wire Envelope

Measured wire budget (`pixel_page_compile.py`):
- `WIN_W, WIN_H = 256, 200` (working stage `240×200`, every coord/dim `<= 255`)
- `MAX_WIDGETS = 32` total across all pages (`:56`) → **8 widgets/page × 4 pages = 32/32 exact ceiling**
- `MAX_ACTIONS = 16` (`:57`) → **8/16 used** (`4 page:* + 4 api:*`)
- `MAX_APIS = 8` (`:58`) → **4/8 used** (works under name-only pump pre-`rung398`; `click (x, y)` collapses to 1 `api:deck_read` slot post-`rung398` as an upgrade, not a dependency)
- `POOL_CAP = 1024 B` (`:59`)
- `MAX_CLR = 8` damage-region clear rects/page (`:66-70`, NOT a color cap — widget colors are raw 24-bit RGB) → **identical 8-widget footprints across all 4 keyframes guarantee `clr_counts == [0, 0, 0, 0]`**

**IN (v0, native tile):**
- 4 pages (one FlashX keyframe per page, own tab at `depth=1` per page-naming law):
  - `index` (`page:index`): deck directory (card titles + counts)
  - `card1` (`page:card1`): Card 1 of 3
  - `card2` (`page:card2`): Card 2 of 3
  - `card3` (`page:card3`): Card 3 of 3
- **0 ms in-PNG dual navigation:**
  - Top tab bar (`INDEX`, `CARD1`, `CARD2`, `CARD3`) for instant random access
  - Bottom-left `NEXT >` button (`page:card1` on index, `page:card2` on card1, `page:card3` on card2, `page:card1` wrap on card3) for sequential stack flipping with zero host round-trip
- Bottom-right `SYNC` button hitting that page's pinned read-only endpoint (`api:deck_index`, `api:deck_c1`, `api:deck_c2`, `api:deck_c3`) to re-read the local JSON deck fixture.

**OUT (route elsewhere, never into v0 tile):**
- In-tile card editing / card creation / deletion — read-only v0 boundary; mutations are human-gated and deferred to Phase 3 (`geos_studio_mini`).
- Scripting language (HyperTalk / embedded eval) — never executed inside the tile.
- Freehand bitmap drawing or rich media — `pixel_page` v0 is widget primitives + `font5x7` ASCII only.
- Unbounded card count (>3 cards in one compiled tile) — `MAX_WIDGETS = 32` bounds direct per-card keyframes to 4 pages; pagination over N cards belongs behind a host-side cursor once `rung398` click `(x, y)` lands.

**GRAY ZONE (tracked future rungs):**
- Dedicated `< PREV` button alongside `NEXT >` — would require 9 widgets/page (`36 > MAX_WIDGETS = 32`) or replacing one tab; deferred until `rung398` click `(x, y)` lets a single footer bar multiplex `< PREV | NEXT > | SYNC`.
- Live `.rts.png` manifest inspection cards (Phase 3 bridge: swapping the JSON deck fixture for unpacked `*_manifest.json` widget tables).

---

## 3. INTERACTION GRAMMAR (Layer 1 — The Feel)

- Tab click (`INDEX` / `CARD1` / `CARD2` / `CARD3`) → instant 0 ms `page:<name>` swap via in-PNG `BTAB`, zero cross-page ghosting (`clr_counts == [0, 0, 0, 0]`).
- `NEXT >` click → instant 0 ms sequential `page:<next>` advance (wraps `card3 → card1`; from `index` enters `card1`).
- `SYNC` click → mailbox click → host reads local deck JSON fixture read-only → formats plain ASCII card body (≤ 38 chars/line, ≤ 10 lines) → updates body text or renders pinned refusal string.
- No keyboard, no drag, no hover in v0 — mailbox clicks only.

---

## 4. PER-CONTEXT FIELD SETS & PINNED ENDPOINT MAP (Layer 2)

- **`index` page:** header `DECK_FX: INDEX (3 CARDS)`; body = 1 line per card `ID TITLE (LINES)`; `NEXT >` → `page:card1`. **Endpoint: `api:deck_index`**.
- **`card1` page:** header `DECK_FX: CARD 1/3`; body = card 1 title + tags + body lines; `NEXT >` → `page:card2`. **Endpoint: `api:deck_c1`**.
- **`card2` page:** header `DECK_FX: CARD 2/3`; body = card 2 title + tags + body lines; `NEXT >` → `page:card3`. **Endpoint: `api:deck_c2`**.
- **`card3` page:** header `DECK_FX: CARD 3/3`; body = card 3 title + tags + body lines; `NEXT >` → `page:card1`. **Endpoint: `api:deck_c3`**.

Pinned endpoint map (4 of 8 `MAX_APIS` slots, all 4 names final):
`index→api:deck_index` · `card1→api:deck_c1` · `card2→api:deck_c2` · `card3→api:deck_c3`.

---

## 5. OUTPUT SHAPES (Layer 3 — Pinned Byte-Exact)

- Plain ASCII (`0x20..0x7E`), `\n`-joined lines, max width = **38 chars** (`BODY` width `232px // 6px` `font5x7` advance), max **10 lines** (`BODY` height `142px // 12px` line pitch with padding).
- Non-ASCII / control characters sanitized to `?` host-side before render; never truncates mid-UTF-8.
- Pinned refusal shapes (first line of body):
  - Missing fixture file → `ERR <endpoint> DECK_MISSING`
  - Corrupt / non-JSON fixture → `ERR <endpoint> DECK_CORRUPT`
  - Missing card ID → `ERR <endpoint> CARD_NOT_FOUND`
  - Unwhitelisted endpoint → `ERR <endpoint> UNWHITELISTED`

---

## 6. GEOMETRY + PALETTE (Layer 4 — Disjoint, Identical Footprints)

- Stage: `240×200` working area inside `(256, 200)` window law; every coord/dim `<= 255`.
- Strictly disjoint 8-widget layout shared identically across all 4 keyframes (`MAX_WIDGETS = 32/32`, `clr_counts = [0, 0, 0, 0]`):
  - **TABS (`y = 0..16`, 4 × 60px):** `INDEX` `(0, 0, 60, 16)`, `CARD1` `(60, 0, 120, 16)`, `CARD2` `(120, 0, 180, 16)`, `CARD3` `(180, 0, 240, 16)`.
  - **HDR:** `(0, 16, 240, 34)` — full-width title + card-position strip.
  - **BODY:** `(4, 38, 236, 180)` — card body pane (`232×142`).
  - **NEXT (`y = 184..196`):** `(4, 184, 116, 196)` — bottom-left sequential flip button (disjoint from BODY by 4px gutter).
  - **SYNC (`y = 184..196`):** `(124, 184, 236, 196)` — bottom-right host sync button (disjoint from NEXT by 8px gutter and from BODY by 4px gutter).
- **Diverged GeOS Palette (no era-monochrome Mac chrome):** deep ink `#14191f`, muted steel `#2c3a47` (inactive tabs), warm copper `#c47d3b` (active tab + `NEXT >`), sea-teal `#2f8f83` (`SYNC`), warm paper text `#e2dfd4`.

---

## 7. EDGE / REFUSAL RULES (Layer 5)

- Missing deck JSON → `ERR <endpoint> DECK_MISSING` (never blank, never exception traceback).
- Malformed JSON or schema violation (missing `cards` list) → `ERR <endpoint> DECK_CORRUPT`.
- Deck with fewer than 3 cards when querying `card3` → `ERR deck_c3 CARD_NOT_FOUND`.
- Body exceeding 10 lines → truncate to 9 lines + final `... +K MORE` line.
- Unwhitelisted `api:*` → fail-closed refusal (`ERR <endpoint> UNWHITELISTED`).

---

## 8. VERIFICATION LOOP

- **Gate A (GREEN + RED):** `harness_first.pipeline.spatial_oracle` global containment against `(256, 200)` and `(240, 200)` + per-page pairwise disjointness; RED legs prove nested button overlap and OOB `x=270` are rejected.
- **Gate B (GREEN + RED):** `compile_rts` + **two separate invocations** (`--verify` then `--census`, per `pixel_page_compile.py:700-704`) + deterministic fresh re-compile SHA match + RED 1-bit flip inside `PAGE_TABLE` refused by `--verify`.
- **Gate C (GREEN + RED):** `n_widgets == 32 <= 32`, `len(actions) == 8 <= 16`, `len(api_endpoints) == 4 <= 8`, `pool_len <= 1024`, `clr_counts == [0, 0, 0, 0]`, exact 4-endpoint whitelist; RED legs prove unwhitelisted action class (`WhitelistError`) and unwhitelisted endpoint (`ERR <ep> UNWHITELISTED`) fail closed.
- **Fixture Parity & Refusal Probe:** Deterministic 3-card JSON fixture verifies all 4 formatted views (`<= 38` cols, pure ASCII) plus all 3 error paths (`DECK_MISSING`, `DECK_CORRUPT`, `CARD_NOT_FOUND`).

---

## 9. DEPENDENCY STATE (measured 2026-12-18)

- In-PNG card flipping (`INDEX` ↔ `CARD1` ↔ `CARD2` ↔ `CARD3` + `NEXT >`): **100% host-independent**, works immediately upon mount (`rung399`).
- `api:deck_index`, `api:deck_c1`, `api:deck_c2`, `api:deck_c3`: host whitelist expansion pending after `geometry_os_glyph` drains `rung397–399` (HC#27 respected; no glyph rung enqueued).
- Upgrade path post-`rung398` (click `(x, y)`): collapse the 4 read endpoints into 1 `api:deck_read` slot, freeing 3 `MAX_APIS` slots for Phase 3 (`geos_studio_mini`) inspection.

---

## 10. BUILD RECEIPT — v0 Artifact (2026-12-18)

Built and verified in `~/.hermes/cache/scratch/cockpit_build/` via
`author_deck_fx.py` + `verify_deck_fx.py` (all commands executed live, rc=0):

- **Gate A GREEN + RED:** 32/32 widgets contained in `(256, 200)` & `(240, 200)`;
  4 pages pairwise disjoint; RED nested `SYNC` overlap and `x=270` OOB both
  rejected by `harness_first.pipeline.spatial_oracle`.
- **Gate B GREEN + RED:**
  - `--verify`: `VERIFY GREEN: 32 widgets / 4 pages / pool 312B bit-identical round trip`
  - `--census` (separate invocation per `pixel_page_compile.py:700-704`):
    `CENSUS GREEN: prefix 873 cells bit-identical, sentinel gap [873,16386) clean, data region [16386,16860) = 251 nonzero cells, tail sentinel clean`
  - Deterministic fresh re-compile matched all 4 SHAs bit-for-bit; RED 1-bit
    flip inside `PAGE_TABLE` (`d=16387`) refused by `--verify`.
- **Gate C GREEN + RED:** `n_widgets=32/32`, `actions=8/16`,
  `api_endpoints=4/8` (`deck_index`, `deck_c1`, `deck_c2`, `deck_c3`),
  `pool_len=312/1024`, `clr_counts=[0, 0, 0, 0]`, 0 ms in-PNG `NEXT >` cycle
  verified (`page:card1 → page:card2 → page:card3 → page:card1`); RED
  `btn__EVAL__script_eval` → `WhitelistError`.
- **Fixture & Refusal Harness GREEN:** 4/4 formatted card views verified
  pure ASCII `<= 38` cols against `deck_fx_fixture.json`; all refusal paths
  verified (`UNWHITELISTED`, `DECK_MISSING`, `DECK_CORRUPT`, `CARD_NOT_FOUND`,
  and `... +8 MORE` line-overflow truncation).
- **Pinned SHAs (v0):**
  - `spec_sha256`: `d7dc72001ada8d575b0607684db72dccc7ab4cb3bf515ff51770c82ad066dcb6`
  - `png_sha256`: `d43eb95d165d089f65e89e314fb679c3918f84f6b2fdb1ebea5535ba0b4998d3`
  - `widget_table_sha256`: `dc55428070e276994ce7f01bf514393b92dfe2b979cb72401a40b6fa0d8db1ad`
  - `pool_sha256`: `746922353850082f513b8430d135bb98be32d5beca78bf2f8e39cee12292c662`

**Honest boundaries (not yet proved):** no live boot on `:1` (mounting waits
on `rung399`); no host handlers wired for `api:deck_*` yet (in-PNG 0 ms
`INDEX`/`CARD1`/`CARD2`/`CARD3`/`NEXT >` flipping works with zero host
handler upon mount); no glyph rung enqueued under HC#27 (`rung397`
`IN_PROGRESS`, `rung398`/`rung399` `OPEN`).
