# sysmon_fx — Clean-Room UI Spec (Tabbed System Monitor `.rts.png` tile)

- **Date:** 2026-12-18
- **Target:** `sysmon_fx.rts.png` — FlashX IR → `pixel_page_spec.json` → `compile_rts` → `.rts.png`
- **Methodology:** `xdreamweaver/docs/CLONE_METHODOLOGY.md` §0a / §4 / §3, with
  `clean-room-cloning` skill `references/geos-pixel-page-target.md` applied first.
- **Selected as Target #3 (Option A)** per the target-selection heuristic: the
  reference is our own host — zero third-party binaries, zero licensing
  surface, observation context runs without Wine. (Target #1 pixelcalc_fx
  stays gated on the owner naming a licensed Windows image.)

---

## 1. PROVENANCE — §0a Pre-Flight Legal Gate Record

Answers written down BEFORE any reference touch, per legal-gate.md:

1. **PURPOSE:** Personal GeOS utility on the operator's own machine; no
   distribution, no market substitute. Fair-use posture irrelevant anyway —
   see #2: there is no third-party work being observed.
2. **EULA/CONTRACT:** N/A — the "reference" is the operator's own host state
   (`/proc`, factory queue JSON in repos under the operator's home, local
   loopback HTTP). Every source is first-party or AGPL/private operator data.
   No anti-reverse-engineering clause applies to reading your own machine.
3. **ACCESS CONTROLS:** None circumvented. All data sources are unprivileged
   reads (`/proc/*/stat`, `ps`, `jq` on `.factory/queue_state.json`) or
   loopback HTTP the operator's own stack serves. No DRM, no auth bypass.
4. **PATENTS:** Process/table monitoring ergonomics (tabbed panes, top-N CPU
   list, status bars) are decades-old functional UI — no active utility or
   design patent identified; FTO screen trivially clear for a non-shipped
   personal tile. Re-run the screen before any external distribution.
5. **TRADE DRESS:** We deliberately do NOT clone Win95 TaskMgr's chrome. The
   era reference informs ONLY interaction grammar (tab switch = instant pane
   swap; top-N sort refresh; per-pane status line). Palette is a diverged
   GeOS-native family (see §6); name, labels, and any glyphs are original.
   The compiler structurally blocks asset copying (no bitmap/font import
   path in `export_pixel_page_spec`), so the no-bytes law is enforced by
   construction, not discipline.

**AI-agent separation note:** because the reference is first-party host
state with no expressive content to copy, a single context may observe and
author here without collapsing dirty/clean teams. The separation protocol
still applies in full to Targets #1/#2 (90s-era binaries) when those start.

---

## 2. §4 SCOPE FILTER — feature surface vs. the wire envelope

Measured wire budget (pixel_page_compile.py: WIN_W/H=256,200 — stage 240×200
working area; MAX_WIDGETS = 32 total across all pages at :56 [8 widgets ×
4 pages = 32/32 exact ceiling]; ACTION_TABLE ≤ 16 dedup'd actions at :57;
MAX_APIS = 8 at :58; POOL_CAP = 1024 B at :59;
widget color = raw 24-bit RGB per widget at record bytes [14..16], NO
palette cap; ASCII font5x7 via string pool; click payload = endpoint name +
click (x,y) once rung398's pump extension lands — before that, name-only,
one API slot per distinguishable button):

**IN (v1, native tile):**
- 4 tabs: `PROCESSES` / `TILES` / `BOXES` / `FACTORY` — one keyframe per
  page, page's OWN tab lowest-depth in its keyframe (page-law).
- Per-page `REFRESH` button hitting that page's api endpoint (4 distinct
  endpoints, 4 of 8 slots — room for 4 more future endpoints).
- Top-N fixed rows per page (N sized to fit 240×200 minus header/tabs —
  measured at authoring time, pinned in the ticket).
- Status line per page rendering the last api response or refusal string.
- Sort-by-CPU (PROCESSES) and count-by-status (FACTORY) computed HOST-SIDE;
  the tile is a view only.

**OUT (route elsewhere, never into the tile):**
- Process kill / signal / renice — standing boundary: fail-closed read-only
  endpoints only; mutations are human-gated and never ride a pixel tile.
- Live-scrolling process list (no scroll primitive in pixel_page v0) —
  fixed top-N only; "see more" is a host-side concern.
- Graphs/sparklines/histograms (no per-pixel drawing API for the tile body;
  only widget primitives + font5x7 ASCII).
- Sub-second auto-refresh timers (tile has no timer primitive; refresh is
  click-driven) — pump-side polling is a separate host rung if wanted.
- Non-ASCII process names — font5x7 pool is ASCII; host-side formatter
  transliterates/strips, never truncates mid-UTF-8.

**GRAY ZONE (explicit future rungs, tracked so they don't rot):**
- `api:rag_query` integration (Phase 1 roadmap item — not needed by
  sysmon_fx; stays out of v1 to keep 4 free API slots).
- Color-coded status accents (BLOCKED vs OPEN vs LANDED) — colors are FREE
  (24-bit RGB per widget, no cap); deferred only until v1 parity proves
  the refresh loop.
- Sort-toggle button (CPU% ↔ MEM%) — costs one action; fine under 16, but
  defer until v1 parity proves the refresh loop.

**MAX_CLR is NOT a color cap (adjudication correction):** pixel_page_compile.py:66-70
defines the CLR_TABLE as the DAMAGE-REGION law — per page, the rects of
OTHER pages not covered by any rect of this page (max 8 clear rects per
page:* swap). The real design constraint it imposes: reuse IDENTICAL widget
footprints (tab/hdr/body/status/refresh rects) across all 4 keyframes so
every other-page rect is a subset of the current page's → clr_counts =
[0, 0, 0, 0], zero repaint ghosts. Only text/actions differ per page.

---

## 3. INTERACTION GRAMMAR (layer 1 — the feel)

- Tab click → instant `page:<name>` swap, 0 ms (in-PNG BTAB), no transition
  animation. Previous page state is NOT preserved (keyframes replace
  content); returning to a page shows its last RENDERED data, which the
  host re-renders on next REFRESH click. This is a stated divergence from
  TaskMgr (which keeps live panes alive) — the tile is click-refreshed.
- REFRESH click → mailbox click → pump delivers endpoint name (+ click x,y
  post-rung398) → host handler computes → response bytes → status/body txt
  widgets. Click while a request is in flight: last-write-wins, no queue.
- No keyboard, no hover, no drag in v1 — mailbox clicks only.
- Every clickable affordance is a `btn__*` or `tab__*` widget; nothing else
  responds to clicks.

## 4. PER-CONTEXT FIELD SETS (layer 2)

- **PROCESSES page:** header `SYSMON PROCESSES`; body = top-N lines, one
  process per line, `PID COMM CPU%` padded columns (font5x7 monospace);
  sorted host-side by %CPU desc; N capped at what fits the body card.
  **Endpoint: `api:host_status`** (live day one, rung396).
- **TILES page:** active `.rts.png` tenants on the booted GeOS tenant
  display(s) — one line per tile: `NAME PAGES WIDGETS` from each artifact's
  `_manifest.json` (`n_pages`, `n_widgets`).
  **Endpoint: `api:tile_list`** (NEW — Phase-1 whitelist rung; name pinned
  here now to prevent string-pool churn when that rung opens).
- **BOXES page:** `127.0.0.1:11435/api/box-identity` summary — concept
  count + atlas headroom line. Backend is MEASURED DOWN as of 2026-12-18
  (nothing listening on :11435; HTTP 000) — page must render the refusal
  rule below, not blank.
  **Endpoint: `api:box_identity`** (Phase-1 whitelist rung).
- **FACTORY page:** one line per lane repo: `REPO LANDED OPEN INPROG BLKD`;
  counts parsed read-only from each repo's `.factory/queue_state.json`.
  Measured baseline 2026-12-18: geometry_os_glyph {L:356 O:2 I:1 B:2},
  flashx {L:13 O:2 I:1}, harness_first_software {L:17}.
  **Endpoint: `api:factory_observe`** (Phase-1 whitelist rung).

Pinned endpoint map (4 of 8 slots, all four names final):
`PROCESSES→api:host_status` · `TILES→api:tile_list` ·
`BOXES→api:box_identity` · `FACTORY→api:factory_observe`.

## 5. OUTPUT SHAPES (layer 3 — pinned byte-exact)

- Every api response body rendered into the page's body `txt` widget is
  plain ASCII, `\n`-joined lines, max width = body-card width in font5x7
  cells (host-side formatter owns padding/ellipsis; tile never wraps).
- Refusal shape (pinned): `ERR <ENDPOINT> <REASON>` on the FIRST body line,
  e.g. `ERR box_identity BACKEND_DOWN`. Unknown/whitespace bytes from the
  host are replaced with `?` before render.
- No JSON, no key=value noise inside the tile — the handler formats.

## 6. GEOMETRY + PALETTE (layer 4 — numbers, diverged family)

- Stage: 240×200 working area inside the 256×200 window law; every
  coord/dim ≤ 255; all rects containment-checked globally, disjointness
  checked PER PAGE by the frozen harness_first spatial_oracle (Gate A).
- ALL rects are strictly DISJOINT per page (Law 2: touching edges count as
  disjoint; nesting fails Gate A) — pinned layout, matching the proven
  author_cockpit.py footer-band pattern:
  - TABS: y 0..16, four equal 60px-wide tabs (`0..60`, `60..120`, `120..180`,
    `180..240`); label `PROCESSES` = 9 chars × 6px advance = 54px, fits 60px
    with margin (fallback label `PROCS` if it renders tight).
  - HDR: (0, 16, 240, 34) — full-width header band.
  - BODY: (4, 38, 236, 180) — body card.
  - STATUS: (4, 184, 168, 196) — bottom-left status line.
  - REFRESH: (172, 184, 236, 196) — bottom-right button, disjoint from
    STATUS (4px gutter) and from BODY (4px gutter).
- IDENTICAL footprints on all 4 keyframes (only text + actions differ) →
  clr_counts = [0, 0, 0, 0] under the damage-region law (see §2).
- Palette (DIVERGED family — no era-brand hex): background dark slate
  (#1a1d21 family), text off-white (#d8d5c8 family), accent amber
  (#c89b3c family) for the active tab and REFRESH, muted gray-blue
  (#3a4750 family) for card borders. Exact hexes are pinned at authoring
  time within these families; per-widget 24-bit RGB, no cap.

## 7. EDGE / REFUSAL RULES (layer 5)

- Endpoint backend down → `ERR <endpoint> BACKEND_DOWN` (never blank,
  never stale-silent). Measured case: box_identity today.
- Empty dataset (e.g. zero non-kernel processes above threshold) → literal
  `NO DATA` line.
- Unwhitelisted api:* → host refuses fail-closed (pump behavior unchanged,
  rung396 law); tile keeps last body + `ERR` status line.
- Handler exceptions → `ERR <endpoint> HANDLER` — never a traceback, never
  partial JSON.
- Response larger than the body widget's pool budget → host-side truncate
  to N lines + final `... +K MORE` line.

---

## 8. VERIFICATION LOOP

- **Gate A:** 5-law pre-compile containment (global) + disjointness (per
  page) via harness_first `spatial_oracle` — bound to (256, 200), the REAL
  window law, not any authoring-stage default.
- **Gate B:** `compile_rts` + separate `--verify` and `--census` compiler
  passes (`pixel_page_compile.py:700-704` dispatches them exclusively) with
  `--spec/--program/--base-words/--out/--manifest`;
  GREEN = bit-identical round trip + clean sentinel census; pin
  `widget_table_sha256` + `pool_sha256` + `png_sha256` from the manifest
  (real keys — not invented ones).
- **Gate C:** `n_widgets <= 32` (`32/32`), `actions <= 16`, `api_endpoints <= 8`,
  `pool_len <= 1024`, every `api:*` on the fail-closed whitelist; manifest
  `clr_counts == [0, 0, 0, 0]` (identical footprints); RED-first proof that
  an unwhitelisted endpoint is refused.
- **Behavioral parity:** replay the fixture script (tab clicks + REFRESH on
  each page via mailbox click injection / xdotool on the booted tenant on
  :1) and diff masked body text against the measured reference baselines in
  §4 (queue counts, proc top-N). Mask volatile fields (PIDs, %CPU, counts
  drift) — pin STRUCTURE (column layout, line count, refusal strings), not
  volatile values.

## 9. DEPENDENCY STATE (measured 2026-12-18)

- `api:host_status`: LIVE day one (rung396) — FACTORY/PROCESSES pages can
  ride the pump immediately.
- `api:tile_list`, `api:box_identity`, `api:factory_observe`: Phase-1
  whitelist expansion rung PENDING in geometry_os_glyph — sysmon_fx v1
  authoring can proceed (compile + Gates A–C are host-independent), but live
  BOXES/TILES/FACTORY parity on :1 gates on that rung landing.
- click (x,y) payload: rung398 OPEN (Option (a) adjudicated) — v1 uses one
  REFRESH endpoint per page so it works under name-only delivery EITHER
  WAY; x/y multiplexing is an optimization, not a v1 dependency.
- box-identity backend: DOWN (no listener on 127.0.0.1:11435). The BOXES
  page ships with its refusal path exercised first — a RED-first gift.

## 10. BUILD RECEIPT — v0 artifact (2026-12-18, reconciled dual-lane build)

Two PARALLEL sessions independently authored sysmon_fx v0 the same morning.
Both artifacts verified honest (every manifest SHA re-hashed against the
actual files — MATCH). Canonical build = **cockpit_build** (deeper
verification harness); the second is a valid duplicate kept for provenance.

**CANONICAL — `~/.hermes/cache/scratch/cockpit_build/`** (author script +
`verify_sysmon_fx.py` harness; harness RE-EXECUTED by the adjudicator,
rc=0):
- **Gate A GREEN + RED:** 32/32 contained in (256,200); 4 pages pairwise
  disjoint; nested-REFRESH overlap and x=270 OOB both rejected by Law 2/1.
- **Gate B GREEN + RED:** `VERIFY GREEN: 32 widgets / 4 pages / pool 402B
  bit-identical round trip` · `CENSUS GREEN: prefix 873 cells bit-identical,
  data region [16386,16860) = 274 nonzero cells, sentinels clean` (verify
  and census are SEPARATE invocations — compiler main() dispatches
  --verify XOR --census, pixel_page_compile.py:700-704) · deterministic
  re-compile matched all 4 SHAs · RED 1-bit flip refused by --verify.
- **Gate C GREEN + RED:** n_widgets 32/32 (EXACT CEILING — 8/page × 4
  pages; adding any widget requires dropping one), actions 8/16, endpoints
  4/8 (exact pinned map), pool 402/1024, clr_counts [0,0,0,0]; RED:
  `btn__KILL__exec_kill` → WhitelistError, `kill_proc` →
  `ERR kill_proc UNWHITELISTED` fail-closed route.
- **Live host probes (measured):** PROCESSES top-CPU real /proc rows ·
  TILES `geos_cockpit 3p/18w, pixelcalc_fx 1p/11w, sysmon_fx 4p/32w` ·
  BOXES live `:11435` probe → exact `ERR box_identity BACKEND_DOWN` ·
  FACTORY `glyph L:356 O:2 I:1 B:2 / flashx L:13 O:2 I:1 B:0 / harness
  L:17 O:0 I:0 B:0`. All lines pure ASCII ≤ 38 cols.
- Pinned SHAs (canonical v0): spec `d9c4200f…aa0c6` · png
  `fc21b989…fad68` · widget_table `a17bcade…adf85` · pool
  `5d46b0d4…7e3f0`.

**SECOND BUILD — `~/.hermes/cache/scratch/sysmon_build/`** (independent
authoring pass, same layout/pinned endpoint map, pool 263B):
- Gates A/C GREEN; VERIFY GREEN `32 widgets / 4 pages / pool 263B
  bit-identical`; census GREEN when run as its OWN invocation (prefix 873
  cells, data region 239 nonzero cells). NOTE: the first receipt here
  claimed "--verify --census" in one pass — WRONG, census silently did not
  run (single-dispatch law); corrected by adjudication 2026-12-18.
- SHAs: spec `d8f1a209…dfcad2` · png `75c05a48…c4d2a3` · widget_table
  `e8f2e07c…d00a4` · pool `c4a52b7a…e1678`.

**What neither build proves yet:** no live boot on :1 (mounting waits on
rung399); no host handlers for `api:tile_list` / `api:box_identity` /
`api:factory_observe` (Phase-1 whitelist rung pending — glyph queue at
OPEN 2 + IN_PROGRESS 1, no new rung enqueueable per HC#27); PROCESSES
top-N format is harness-proven but not yet tile-mounted behind the pump;
behavioral parity fixture replay (§8) still pending.
