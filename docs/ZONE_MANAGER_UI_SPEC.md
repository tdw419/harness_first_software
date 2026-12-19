# zone_manager — Clean-Room UI Spec (Execution-Zone Adjudicator `.rts.png` tile)

- **Date:** 2026-12-19
- **Status:** SPEC ONLY (v0 authoring/build not yet run; paired with Z2 reset-vs-scold repair in `front_door.py` and FlashX RGB emitter forwarding)
- **Target:** `zone_manager.rts.png` — FlashX IR → `pixel_page_spec.json` → `compile_rts` → `.rts.png`
- **Methodology:** `xdreamweaver/docs/CLONE_METHODOLOGY.md` §0a / §4 / §3, matching the pinned contracts of `docs/SYSMON_FX_UI_SPEC.md` and `docs/DECK_FX_UI_SPEC.md`
- **Companions:**
  - `docs/FLASHX_GEOS_APPS_ROADMAP.md` (Phase 2 item 2)
  - `docs/FLASHX_RTS_APP_GUIDE.md`
  - `docs/2026-12-12-geometric-reasoning-separation-architecture.md`
  - `docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md`
- **Purpose:** First crown-jewel `.rts.png` tile fusing all three Geometry OS pillars — **FlashX → `.rts.png` visual UI**, the **99.3% Separation Loop + ZeroNeg Z1/Z2 gates**, and **`wm.glyph` Laws #1–#4 + `spatial_oracle`** — into a single fail-closed visual execution-zone panel for Tier-1 Glyph / Tier-2 Landlock+Seccomp / Tier-3 KVM XFCE zones.

---

## 1. PROVENANCE — §0a Pre-Flight Legal Gate Record

1. **PURPOSE:** First-party Geometry OS system control tile on the operator's own machine; no external distribution or market substitute.
2. **EULA/CONTRACT:** N/A — zero third-party binary, ROM, or external UI observed. Every data source is first-party Geometry OS runtime state (`MountedTileRegistry`, `FrontDoorRouter` `RouteMetrics`, `spatial_oracle`, and `wm.glyph` law invariants).
3. **ACCESS CONTROLS:** None circumvented. All inspection endpoints are loopback-bound (`127.0.0.1`) and read-only; the single state-mutating endpoint (`api:zone_carve_apply`) is strictly fail-closed behind an operator `tick.lock` grant and a fresh deterministic oracle `ALLOW` receipt.
4. **PATENTS:** Tabbed inspection panels, dry-run validation before apply, and rectangular window/zone layout tables are decades-old functional OS mechanics — no active utility or design patent identified; re-run FTO screen before any external distribution.
5. **TRADE DRESS:** Original Geometry OS visual design (`[ZONES]` / `[CARVE]` / `[LAWS]`) in a diverged obsidian + emerald/cobalt/amber palette (see §6). `export_pixel_page_spec` structurally blocks bitmap/asset copying (layout geometry + pure ASCII + whitelisted routes only).

**AI-agent separation note:** Reference state is 100% first-party Geometry OS architecture; single-context specification and authoring are clean here.

---

## 2. §4 SCOPE FILTER — Feature Surface vs. Measured Wire Envelope

Measured wire budget (`geometry_os_glyph/programs/pixel_page_compile.py`):
- `WIN_W, WIN_H = 256, 200` (working stage `240×200`, every coord/dim `<= 255`)
- `MAX_WIDGETS = 32` total across all pages (`:56`) → **7 widgets/page × 3 pages = 21/32** (11 widgets headroom; leaves room for a 4th page in v1 without hitting the cap)
- `MAX_ACTIONS = 16` (`:57`) → **7/16 used** (`3 page:* + 4 api:*`)
- `MAX_APIS = 8` (`:58`) → **4/8 used** (`zone_list`, `zone_carve_check`, `zone_carve_apply`, `zone_laws`)
- `POOL_CAP = 1024 B` (`:59`)
- `MAX_CLR = 8` damage-region clear rects/page (`:66–70`, NOT a color cap — widget colors are raw 24-bit RGB) → **identical 7-widget footprints across all 3 keyframes guarantee `clr_counts == [0, 0, 0]`**

**IN (v0, native tile):**
- **3 pages** (one FlashX keyframe per page, own tab at `depth=1` per page-naming law):
  1. `zones` (`page:zones`): active execution-zone census across Tier-1 Glyph / Tier-2 Landlock+Seccomp / Tier-3 KVM XFCE with coordinates, tier tag, and lock state (`LOCK` / `FREE`).
  2. `carve` (`page:carve`): two-phase zone-carve adjudicator wired to the **99.3% Separation Loop** (`14B Front Door → FrontDoorRouter [Z1 negation gate + Z2 single-turn affirmative reset repair] → canonical spatial_oracle render → geos-reasoner-v0 [advisory] → spatial_oracle + wm.glyph Laws #1–#4 [ground truth]`):
     - `CHECK` (`api:zone_carve_check`): **read-only dry-run** over the pending carve proposal staged in the host request slot; returns `ALLOW` (+ short receipt hash) or `DENY <LAW>` + Z2 single-turn affirmative repair hint. Zero pixels move.
     - `APPLY` (`api:zone_carve_apply`): **fail-closed commit** — executes only when BOTH (a) operator `tick.lock` mutation grant is active AND (b) the exact staged proposal holds a fresh matching `ALLOW` receipt from `spatial_oracle` + `wm.glyph`. Ships **locked/refused by default** in v0 (`ERR zone_carve_apply MUTATION_LOCKED`, RED-first).
  3. `laws` (`page:laws`): live 5-law invariant & router audit (`Containment`, `Disjointness`, `Pinning`, `LOD`, `Capability Band` + `RouteMetrics` coverage/rejections/abstentions + Z1 negation-gate hits + Z2 reset-repair count).
- Identical 7-widget disjoint layout across all 3 pages (`21/32` widgets, `clr_counts == [0, 0, 0]`).

**OUT (route elsewhere, never into v0 tile):**
- Free-text prompt typing inside the tile — `pixel_page` v0 has no keyboard primitive; natural-language carve memos enter via the host Front Door slot (or a future friction-gated `pixel_page` v1 keyboard rung).
- Unconfirmed direct mutation on a single click — standing boundary: `CHECK` never mutates, and `APPLY` refuses without `tick.lock` + deterministic oracle `ALLOW` receipt.
- Arbitrary process termination, raw shell commands, or direct Landlock/KVM config file editing — mutations stay human-gated behind typed zone-carve IR only.
- Bypassing `spatial_oracle` or `wm.glyph` using advisory LLM verdicts — `geos-reasoner-v0` is strictly advisory; deterministic `spatial_oracle` + `tile_mount.rs` + `wm.glyph` own truth.

**GRAY ZONE (explicit future rungs):**
- **4th tab `[AUDIT]` (`28/32` widgets):** dedicated per-request trace viewer showing the raw `CHECK` lines and Z2 reset-vs-scold diff once `Z2` receipts land (fits easily inside the 11-widget headroom).
- **Click `(x, y)` zone selection (`rung398`):** clicking a row in `BODY` on `[ZONES]` selects that zone as the target for `[CARVE]` without adding extra widgets or API slots.
- **Direct keyboard carve input:** deferred until live-mounted `zone_manager` records concrete friction motivating a `pixel_page` v1 keyboard upgrade.

---

## 3. INTERACTION GRAMMAR (Layer 1 — The Feel)

- Tab click (`ZONES` / `CARVE` / `LAWS`) → instant 0 ms `page:<name>` swap via in-PNG `BTAB`, zero repaint ghosting (`clr_counts == [0, 0, 0]`).
- `ZONES` → `REFRESH` (`api:zone_list`) refreshes the mounted execution-zone table from host state.
- `CARVE` → `CHECK` (`api:zone_carve_check`) runs read-only Separation Loop adjudication + Z1/Z2 gates on the staged carve proposal and renders the verdict + affirmative repair constraint (if denied).
- `CARVE` → `APPLY` (`api:zone_carve_apply`) checks `tick.lock` + matching `ALLOW` receipt; if either is missing/stale, fails closed with pinned `ERR` line and moves zero pixels.
- `LAWS` → `AUDIT` (`api:zone_laws`) refreshes 5-law health, `RouteMetrics`, Z1 negation rejections, and Z2 affirmative-reset telemetry.
- Click while a host request is in flight: last-write-wins, no client queue. No hover, no drag, no keyboard in v0.

---

## 4. PER-CONTEXT FIELD SETS & PINNED ENDPOINT MAP (Layer 2)

- **`zones` page:**
  - Header: `ZONE_MGR: ZONES (T1/T2/T3)`
  - Body: up to 10 lines, `ID TIER NAME RECT STATE` (e.g. `Z1 T1 cockpit 0,0,256,200 LOCK`), pure ASCII ≤ 38 cols.
  - Footer-left (`txt`): `TIER1/2/3 READY` (`page:zones`)
  - Footer-right (`btn`): `REFRESH` (**`api:zone_list`**)
- **`carve` page:**
  - Header: `ZONE_MGR: CARVE ADJUDICATOR`
  - Body: staged proposal summary + verdict block:
    - Line 1: `VERDICT ALLOW <sha8>` or `VERDICT DENY <LAW>` or `VERDICT ABSTAIN`
    - Line 2: `ORACLE <OK|FAIL> JUDGE <T|F|OFF>` (explicitly distinguishes oracle truth from advisory judge)
    - Line 3: `Z1_GATE <OK|NEG_REJ> Z2_RESET <N>`
    - Lines 4..10: `CHECK <law>: OK|FAIL` lines + (on deny) deterministic Z2 affirmative repair hint (zero banned negation tokens, verified by `front_door.has_negation == False`)
  - Footer-left (`btn`): `CHECK` (**`api:zone_carve_check`**, read-only dry-run)
  - Footer-right (`btn`): `APPLY` (**`api:zone_carve_apply`**, fail-closed human-gated mutation)
- **`laws` page:**
  - Header: `ZONE_MGR: 5-LAW + Z1/Z2 AUDIT`
  - Body: per-law status lines (`L1 CONTAIN`, `L2 DISJOINT`, `L3 PINNING`, `L4 LOD_ZOOM`, `L5 CAP_BAND`) + `FrontDoorRouter` `RouteMetrics` (`COV`, `REJ`, `ABS`, `JERR`) + ZeroNeg Z1/Z2 counters.
  - Footer-left (`txt`): `ORACLE OWNS TRUTH` (`page:laws`)
  - Footer-right (`btn`): `AUDIT` (**`api:zone_laws`**)

**Pinned endpoint map (4 of 8 `MAX_APIS` slots, all 4 names final):**
`ZONES:REFRESH → api:zone_list` · `CARVE:CHECK → api:zone_carve_check` · `CARVE:APPLY → api:zone_carve_apply` · `LAWS:AUDIT → api:zone_laws`.

---

## 5. OUTPUT SHAPES (Layer 3 — Pinned Byte-Exact)

- Plain ASCII (`0x20..0x7E`), `\n`-joined lines, max width = **38 chars** (`232px // 6px` `font5x7` advance), max **10 lines** (`142px` body card). Non-ASCII/control bytes sanitized to `?` host-side; never truncates mid-UTF-8.
- **ZeroNeg output invariant on Z2 repair hints:** Every affirmative repair line rendered in `CARVE` body MUST satisfy `front_door.has_negation(line) is False` (e.g., `FIX: KEEP X2 <= 640 IN WORK_MAIN`, never `DO NOT OVERLAP PEER`).
- **Pinned refusal shapes (first body line):**
  - Unwhitelisted endpoint → `ERR <endpoint> UNWHITELISTED`
  - No staged carve proposal → `ERR zone_carve_check NO_PROPOSAL`
  - Front Door parse/schema failure (incl. Z1 negation reject) → `ERR zone_carve_check <ERROR_CODE>`
  - Apply attempted without `tick.lock` → `ERR zone_carve_apply MUTATION_LOCKED`
  - Apply attempted without matching fresh `ALLOW` receipt → `ERR zone_carve_apply NO_ALLOW_RECEIPT`
  - Apply blocked by restore/runtime `wm.glyph` Law #1–#4 → `ERR zone_carve_apply LAW_DENIED`
  - Backend/judge unreachable on dry-run → oracle still runs; judge renders `JUDGE OFF` (never fails open; never fakes a judge verdict)
  - Handler exception → `ERR <endpoint> HANDLER` (never a traceback or raw JSON)

---

## 6. GEOMETRY + PALETTE (Layer 4 — Disjoint, Identical Footprints)

- Stage: `240×200` working area inside `(256, 200)` window law; every coord/dim `<= 255`.
- Strictly disjoint **7-widget layout** shared identically across all 3 keyframes (`MAX_WIDGETS = 21/32`, `clr_counts == [0, 0, 0]`):
  - **TABS (`y = 0..16`, 3 × 80px):**
    - `ZONES`: `(0, 0, 80, 16)`
    - `CARVE`: `(80, 0, 160, 16)`
    - `LAWS`: `(160, 0, 240, 16)`
  - **HDR:** `(0, 16, 240, 34)` — full-width header strip (touches tabs at `y=16`, 4px gutter above `BODY`).
  - **BODY:** `(4, 38, 236, 180)` — main pane (`232×142`, 4px gutter above footers).
  - **FOOTER_LEFT:** `(4, 184, 116, 196)` — status text on `zones`/`laws`, `CHECK` button on `carve` (`112×12`, 18 chars max).
  - **FOOTER_RIGHT:** `(124, 184, 236, 196)` — `REFRESH` / `APPLY` / `AUDIT` button (`112×12`, 8px gutter from `FOOTER_LEFT`, 4px gutter from `BODY`).
- **Diverged GeOS Palette (24-bit RGB, pending FlashX Phase 1 RGB emitter forwarding):**
  - Stage background: deep obsidian `#12161b`
  - Inactive tabs / header fill: slate steel `#26323d`
  - Active tab accent: signal emerald `#2fa36b`
  - `CHECK` / `REFRESH` / `AUDIT` action buttons: cobalt `#3b78c4`
  - `APPLY` guarded mutation button: caution amber `#d18a2e`
  - Body card surface: charcoal `#181d23`, primary text warm parchment `#e4e0d5`

*(Note: Until FlashX's emitter-only RGB forwarding lands in the `flashx` lane, compiled widgets will inherit `pixel_page_compile.py`'s `#ffffff` default without affecting layout, Gates A–C, or runtime behavior.)*

---

## 7. EDGE / REFUSAL RULES (Layer 5)

- **Oracle-owns-truth rule:** If `geos-reasoner-v0` disagrees with `spatial_oracle.evaluate_scenario(ir)`, the verdict follows the deterministic oracle and logs `JUDGE_MISMATCH` on the audit line; an advisory judge can never promote an illegal carve to `ALLOW`.
- **Two-phase mutation lock:** `api:zone_carve_apply` refuses unless (1) `tick.lock` is held by the operator, (2) the staged proposal's `sha256` matches the most recent `ALLOW` receipt, and (3) `wm.glyph` Laws #1–#4 pass at commit time. Any mismatch returns a pinned `ERR` line with zero state mutation.
- **Z1/Z2 fail-closed coupling:** An affirmative `witness_claim` carrying a banned negation token is rejected at `FrontDoorRouter` (`schema_rejected`) before any judge call; any Z2 repair retry executes single-turn with a clean affirmative constraint (zero multi-turn negative scolding).
- **Overflow truncation:** Body output exceeding 10 lines truncates host-side to 9 lines + `... +K MORE`.
- **Empty zone registry:** Literal `NO ZONES MOUNTED` line (never blank).

---

## 8. VERIFICATION LOOP

- **Gate A (GREEN + RED):** `harness_first.pipeline.spatial_oracle` containment against `(256, 200)` and `(240, 200)` + per-page pairwise disjointness across all 3 pages (`21/21` widgets); RED legs prove a nested button inside `BODY` fails Law 2 (`check_disjoint`) and an `x=270` widget fails Law 1 (`check_containment`).
- **Gate B (GREEN + RED):** `compile_rts` + **two separate invocations** (`--verify` then `--census`, per `pixel_page_compile.py:700–704`) + deterministic fresh re-compile matching `spec_sha256`, `png_sha256`, `widget_table_sha256`, `pool_sha256` + RED 1-bit flip inside `PAGE_TABLE` refused by `--verify`.
- **Gate C (GREEN + RED):** `n_widgets == 21 <= 32`, `len(actions) == 7 <= 16`, `len(api_endpoints) == 4 <= 8`, `pool_len <= 1024`, `clr_counts == [0, 0, 0]`, exact 4-endpoint whitelist; RED legs prove unwhitelisted action class (`btn__KILL__exec_kill` → `WhitelistError`) and unwhitelisted endpoint (`ERR <ep> UNWHITELISTED`) fail closed.
- **Adjudication & Safety Harness (GREEN + RED):**
  - Valid carve proposal → `VERDICT ALLOW <sha8>`, `ORACLE OK`.
  - Violating carve proposal (overlap / OOB / pinned tile) → `VERDICT DENY <LAW>`, affirmative Z2 repair line passes `front_door.has_negation == False`, and `api:zone_carve_apply` refuses with `ERR zone_carve_apply NO_ALLOW_RECEIPT`.
  - Valid `ALLOW` receipt without `tick.lock` → `api:zone_carve_apply` refuses with `ERR zone_carve_apply MUTATION_LOCKED` (zero pixel movement).
  - RGB verification (post-FlashX RGB forwarding): `manifest["widgets"][*]["color"]` contains non-default `[255, 255, 255]` entries matching §6.

---

## 9. DEPENDENCY STATE (measured 2026-12-19)

| Dependency | Lane | Current State | Blocks v0 Compile? | Blocks Live `:1` Parity? |
|---|---|---|---:|---:|
| `spatial_oracle` 5-law engine + `FrontDoorRouter` + Z1 witness gate (`54df0d1`) | `harness_first_software` | **LANDED & CLEARED** | No | No |
| Separation Loop (`14B → FrontDoorRouter → geos-reasoner-v0`) | `harness_first_software` | **MEASURED 99.3% Eval B** | No | No |
| Universal `.rts.png` mounter + `rung398` click `(x, y)` + 8-tile persistence (`rung397–402`) | `geometry_os_glyph` | **LANDED** | No | No |
| **Z2 reset-vs-scold affirmative repair** (`front_door.py`, `n>=20` A/B) | `harness_first_software` | **NEXT (in flight)** | No | Yes (for live Z2 repair lines) |
| **FlashX RGB color forwarding** (`export_pixel_page_spec`) | `flashx` | **OPEN (Phase 1.2)** | No (defaults `#ffffff`) | Visual palette only |
| **Host `api:zone_*` whitelist & handlers** (`zone_list`, `zone_carve_check`, `zone_carve_apply`, `zone_laws`) | `geometry_os_glyph` | **OPEN (Phase 2)** | No (Gates A–C host-independent) | Yes |

---

## 10. BUILD RECEIPT

*(Pending — v0 authoring script, compile + `--verify` + `--census` receipts, and pinned SHAs will be recorded here once `author_zone_manager.py` + `verify_zone_manager.py` run after Z2 and FlashX RGB forwarding land.)*
