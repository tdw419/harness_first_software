# How to Build Geometry OS Apps with the FlashX → `.rts.png` Method

- **Date:** 2026-12-18
- **Status:** ACTIVE — verified end-to-end across 4 compiled tiles (`geos_cockpit`, `pixelcalc_fx`, `sysmon_fx`, `deck_fx`)
- **Companions:**
  - `docs/FLASHX_GEOS_APPS_ROADMAP.md` — phased roadmap & runtime milestones
  - `docs/SYSMON_FX_UI_SPEC.md` — worked multi-page host-monitor spec + build receipt
  - `docs/DECK_FX_UI_SPEC.md` — worked HyperCard-style card-stack spec + build receipt

---

## 1. What the FlashX → `.rts.png` Method Is

In Geometry OS, a native `pixel_page` application is a self-contained **`4096×4096` RGBA `.rts.png` image** that packs:
1. The assembled GPU glyph runtime (`pixel_page.glyph`),
2. The compiled binary widget/action/API/string/clear-rect/d-table data regions (Hilbert-mapped into RGBA pixels), and
3. A companion `*_manifest.json` carrying deterministic SHA-256 hashes and exact widget rectangles.

The authoring pipeline keeps **authoring**, **spatial verification**, **compilation**, and **execution** cleanly decoupled:

```text
FlashX IR (Document / Keyframes / Symbols)
   │   [or optional Flash MX .swf via programs/swf_to_pixel_page.py]
   ▼
Gate A: Pre-compile 5-Law Spatial Oracle (containment + per-page disjointness)
   ▼
flashx_ir.export_pixel_page.export_pixel_page_spec()
   │   emits deterministic pixel_page_spec.json
   ▼
flashx_ir.export_pixel_page.compile_rts()
   │   1) glyph_assemble_words pixel_page.glyph -> *_base_words.json
   │   2) pixel_page_compile.py -> *.rts.png + *_manifest.json
   ▼
Gate B: pixel_page_compile.py --verify  (separate run)  +  --census  (separate run)
Gate C: Wire-cap + CLR-table + fail-closed api:* whitelist checks
   ▼
Live Mount on Geometry OS Infinite Map (0 ms in-PNG page:* swaps + fail-closed api:* host pump)
```

Because `export_pixel_page_spec` emits only pure layout geometry (`x, y, w, h`), ASCII strings, semantic widget types, and whitelisted `page:*` / `api:*` routes, **there is no bitmap or binary asset import path**—keeping apps lightweight, inspectable, deterministic, and clean-room by construction.

---

## 2. Hard Wire Envelope (Measured Compiler Constants)

Every constant below comes directly from `geometry_os_glyph/programs/pixel_page_compile.py`. Size your UI against these **before** authoring:

| Constant | Limit | Source Line | What It Actually Means |
|---|---:|---|---|
| `WIN_W, WIN_H` | `256 × 200` | `:74` | Hard window pixel bounds. All `x, y, w, h` and `x+w, y+h` must be `<= 255` (single-byte click mailbox law). Use a `240×200` working stage inside `(256, 200)`. |
| `MAX_WIDGETS` | `32` | `:56` | Total widgets **summed across ALL pages** (e.g., 4 pages × 8 widgets/page = exact `32/32` ceiling; 4 × 9 = 36 fails compile). |
| `MAX_ACTIONS` | `16` | `:57` | Deduplicated `page:*` + `api:*` actions across the whole spec. |
| `MAX_APIS` | `8` | `:58` | Distinct `api:*` endpoints per tile (isolated per mounted tile). |
| `POOL_CAP` | `1024 B` | `:59` | ASCII string pool holding every widget's text plus every `api:*` endpoint name. |
| `MAX_CLR` | `8 / page` | `:66–70` | **Damage-region clear rects per page — NOT a color limit.** Counts rects from *other* pages not covered by the current page's widgets (must be cleared on `page:*` swap). Reuse identical widget footprints across pages to get `clr_counts == [0, 0, ...]`. |
| Widget Color | `24-bit RGB` | `:233–264` | Raw `[R, G, B]` bytes per widget record — **no 8-color palette cap**. *(Note: `rung013`'s `export_pixel_page_spec` does not yet forward symbol fill RGB into spec JSON; compiler defaults to `#ffffff` unless set in spec JSON.)* |
| `font5x7` Text | `6 px / char` | runtime | Monospace ASCII (`0x20..0x7E`, 5px glyph + 1px gap). A `232px` body fits **38 chars/line**; a `60px` tab fits **9 chars** (`54px`) tightly. |

### Click Payload Law (Pre- vs. Post-`rung398`)
- **Today (name-only pump):** Clicking a `btn__*__api_<ep>` delivers only the whitelisted endpoint name `<ep>`. Every distinguishable host action needs its own `api:*` slot (up to `MAX_APIS = 8`).
- **Post-`rung398` (`click (x, y)` payload):** The pump delivers the endpoint name **plus** single-byte click `(x, y)` coordinates, letting one `api:*` endpoint resolve an entire keypad or button grid against `*_manifest.json` widget rectangles.
- **Best practice today:** If your app needs `<= 4` distinct host actions (like per-page `REFRESH` / `SYNC`), give each page its own `api:*` slot so it works both before and after `rung398`.

---

## 3. FlashX IR Authoring Contracts

### 3.1 Widget Naming Contract (`PlacedInstance.name`)
Every widget is a named `PlacedInstance` following `prefix__TEXT__action` (three non-empty `__`-separated segments):

- **`prefix`** (`TYPE_BY_PREFIX` in `flashx_ir/export_pixel_page.py`):
  - `tab` → `tab`
  - `btn` → `button`
  - `txt` → `text`
  - `hdr` → `header`
  - `card` → `card`
- **`TEXT`**: Pure ASCII label/initial body text (spaces allowed; no `__`).
- **`action`**: The **first `_`** becomes `:`. Only `page:<name>` and `api:<endpoint>` are whitelisted (anything else raises `WhitelistError` fail-closed):
  - `tab__PROCESSES__page_processes` → `type="tab"`, `text="PROCESSES"`, `action="page:processes"`
  - `btn__REFRESH__api_host_status` → `type="button"`, `text="REFRESH"`, `action="api:host_status"`
  - Non-interactive `hdr` / `txt` widgets still require a valid action segment — bind them to their own page (`page_<this_page>`) so clicks are harmless no-ops and consume 0 extra action slots.

### 3.2 Keyframe & Page-Naming Law
- Root timeline frame `1..N` becomes page `0..N-1` (one `Keyframe` per page on a single `"main"` layer).
- **Critical rule:** On page `k`'s keyframe, the **lowest-depth `tab__*` instance (`depth=1`) MUST be that page's OWN self-identifying tab** (`tab__<LABEL>__page_<page_k>`). The emitter names page `k` from the `k`-th distinct first-tab target.

### 3.3 Geometry & Disjointness Laws
- Each widget's bounding box is the axis-aligned hull of its placed `LibrarySymbol`'s frame-0 `QuadraticEdge` outline, placed with `TransformMatrix.identity()`.
- **Containment (Global):** Every widget must fit inside `(256, 200)` (and your `240×200` working stage).
- **Disjointness (Per Page — Law 2):** Every pair of widgets on the same keyframe must be **strictly disjoint** (touching edges are legal; **nesting a button inside a body card FAILS Gate A**).
- **Zero-Ghosting Pattern (`clr_counts == [0, 0, ...]`):** Place the exact same set of widget rectangles on every keyframe and vary only text and actions. Recommended 4-page / 8-widget disjoint layout (`32/32` widgets):
  - `TABS` (`y = 0..16`, 4 × 60px): `(0, 0, 60, 16)`, `(60, 0, 120, 16)`, `(120, 0, 180, 16)`, `(180, 0, 240, 16)`
  - `HDR`: `(0, 16, 240, 34)`
  - `BODY`: `(4, 38, 236, 180)`
  - `FOOTER_LEFT` (`STATUS` or `NEXT >`): `(4, 184, 168, 196)` (or `(4, 184, 116, 196)`)
  - `FOOTER_RIGHT` (`REFRESH` or `SYNC`): `(172, 184, 236, 196)` (or `(124, 184, 236, 196)`)

---

## 4. Step-by-Step Build Recipe

### Step 1 — Authoring Script Skeleton (`author_<app>.py`)

```python
import os
import sys
from pathlib import Path

FLASHX = Path(os.environ["FLASHX_REPO"])       # path to flashx repo
HARNESS = Path(os.environ["HARNESS_REPO"])     # path to harness_first_software repo
sys.path.insert(0, str(FLASHX / "src"))
sys.path.insert(0, str(HARNESS / "src"))

from flashx_ir.export_pixel_page import compile_rts, export_pixel_page_spec, write_spec
from flashx_ir.model import (
    Color, Document, Keyframe, Layer, LibrarySymbol, PlacedInstance,
    QuadraticEdge, Shape, Timeline, TransformMatrix,
)
from harness_first.pipeline.spatial_oracle import Rect, check_containment, check_disjoint

WIN_W, WIN_H = 256, 200
STAGE_W, STAGE_H = 240, 200

PAGES = ["home", "detail"]
TAB_RECTS = {0: (0, 0, 120, 16), 1: (120, 0, 240, 16)}
HDR_RECT = (0, 16, 240, 34)
BODY_RECT = (4, 38, 236, 180)
STATUS_RECT = (4, 184, 168, 196)
BTN_RECT = (172, 184, 236, 196)


def rect_outline(x0, y0, x1, y1):
    return [
        QuadraticEdge(control=(x0, y0), end=(x1, y0)),
        QuadraticEdge(control=(x1, y0), end=(x1, y1)),
        QuadraticEdge(control=(x1, y1), end=(x0, y1)),
        QuadraticEdge(control=(x0, y1), end=(x0, y0)),
    ]


def add_symbol(doc, name, x0, y0, x1, y1, rgb):
    if name not in doc.scene.library:
        doc.scene.library[name] = LibrarySymbol(
            name=name,
            timeline=Timeline(
                frame_count=1,
                keyframes=[Keyframe(index=0, shapes=[
                    Shape(fill=Color(*rgb, 255), outline=rect_outline(x0, y0, x1, y1)),
                ])],
            ),
        )


def place(layer, sym, depth, name):
    layer.timeline.keyframes[-1].placements.append(
        PlacedInstance(symbol_name=sym, transform=TransformMatrix.identity(),
                       depth=depth, name=name)
    )


# 1. Gate A (pre-compile spatial_oracle containment + per-page disjointness)
win_box, stage_box = Rect(0, 0, WIN_W, WIN_H), Rect(0, 0, STAGE_W, STAGE_H)
per_page_rects = [TAB_RECTS[0], TAB_RECTS[1], HDR_RECT, BODY_RECT, STATUS_RECT, BTN_RECT]
for r in per_page_rects:
    assert check_containment(Rect(*r), win_box)
    assert check_containment(Rect(*r), stage_box)
for i in range(len(per_page_rects)):
    for j in range(i + 1, len(per_page_rects)):
        assert check_disjoint(Rect(*per_page_rects[i]), Rect(*per_page_rects[j]))

# 2. Build FlashX IR Document (one keyframe per page, own tab at depth=1)
doc = Document(stage_width=STAGE_W, stage_height=STAGE_H,
               background_color=Color(20, 25, 31, 255))
layer = Layer(name="main")
layer.timeline = Timeline(frame_count=len(PAGES), keyframes=[])
doc.scene.layers.append(layer)

for s, r in TAB_RECTS.items():
    add_symbol(doc, f"sym_tab_{s}", *r, rgb=(58, 71, 80))
add_symbol(doc, "sym_hdr", *HDR_RECT, rgb=(36, 44, 51))
add_symbol(doc, "sym_body", *BODY_RECT, rgb=(21, 24, 28))
add_symbol(doc, "sym_status", *STATUS_RECT, rgb=(26, 29, 33))
add_symbol(doc, "sym_btn", *BTN_RECT, rgb=(200, 155, 60))

for k, page in enumerate(PAGES):
    layer.timeline.keyframes.append(Keyframe(index=k))
    other = 1 - k
    place(layer, f"sym_tab_{k}", 1, f"tab__{page.upper()}__page_{page}")         # own tab MUST be depth=1
    place(layer, f"sym_tab_{other}", 2, f"tab__{PAGES[other].upper()}__page_{PAGES[other]}")
    place(layer, "sym_hdr", 3, f"hdr__DEMO {page.upper()}__page_{page}")
    place(layer, "sym_body", 4, f"txt__READY__page_{page}")
    place(layer, "sym_status", 5, f"txt__STATUS OK__page_{page}")
    place(layer, "sym_btn", 6, "btn__REFRESH__api_host_status")

# 3. Emit deterministic pixel_page_spec.json and compile to .rts.png
out_dir = Path("build/demo_fx")
out_dir.mkdir(parents=True, exist_ok=True)
spec_path = out_dir / "demo_fx_pixel_page_spec.json"
out_png = out_dir / "demo_fx.rts.png"
write_spec(doc, spec_path)
compile_rts(str(spec_path), str(out_png))
```

### Step 2 — Run Mechanical Gates A, B, and C

Every compiled app must pass **three mechanical gates** (plus RED-first negative proofs) before mounting:

#### Gate A — Spatial Oracle (GREEN + RED)
- Verify every widget in `*_manifest.json` passes `check_containment(..., Rect(0, 0, 256, 200))` and per-page `check_disjoint(...)`.
- **RED legs:** prove a nested widget inside `BODY` fails `check_disjoint` and an `x=270` widget fails `check_containment`.

#### Gate B — Compiler Round-Trip, Sentinel Census & Determinism (GREEN + RED)
Run `--verify` and `--census` as **two separate invocations** (`pixel_page_compile.py:700–704` returns immediately after `--verify`, so passing both flags together silently skips `--census`):

```bash
# 1. Bit-identical widget table + string pool + CLR table round-trip
python3 "$FLASHX_GLYPH_REPO/programs/pixel_page_compile.py" \
  --spec build/demo_fx/demo_fx_pixel_page_spec.json \
  --program "$FLASHX_GLYPH_REPO/programs/pixel_page.glyph" \
  --base-words build/demo_fx/demo_fx.rts_base_words.json \
  --out build/demo_fx/demo_fx.rts.png \
  --manifest build/demo_fx/demo_fx.rts_manifest.json \
  --verify

# 2. Zero-collateral-write sentinel census across the 4096x4096 atlas
python3 "$FLASHX_GLYPH_REPO/programs/pixel_page_compile.py" \
  --spec build/demo_fx/demo_fx_pixel_page_spec.json \
  --program "$FLASHX_GLYPH_REPO/programs/pixel_page.glyph" \
  --base-words build/demo_fx/demo_fx.rts_base_words.json \
  --out build/demo_fx/demo_fx.rts.png \
  --manifest build/demo_fx/demo_fx.rts_manifest.json \
  --census
```

- **Determinism leg:** Re-compile to a temporary directory and assert bit-identical `spec_sha256`, `png_sha256`, `widget_table_sha256`, and `pool_sha256`.
- **RED leg:** Flip 1 bit in the compiled PNG at `manifest["layout"]["PAGE_TABLE"] // 4` (via `hilbert_d2xy`) and assert `--verify` exits non-zero.

#### Gate C — Wire Envelope & Fail-Closed Whitelist (GREEN + RED)
Inspect the **real keys** emitted in `*_manifest.json` (`pixel_page_compile.py:422–454`):

```python
manifest = json.loads(manifest_path.read_text())
assert (manifest["win_w"], manifest["win_h"]) == (256, 200)
assert manifest["n_widgets"] <= 32
assert len(manifest["actions"]) <= 16
assert len(manifest["api_endpoints"]) <= 8
assert manifest["pool_len"] <= 1024
assert all(c <= 8 for c in manifest["clr_counts"])  # [0, ...] when footprints match
assert manifest["widget_table_sha256"] and manifest["png_sha256"]
assert set(manifest["api_endpoints"]).issubset(ALLOWED_ENDPOINTS)
```

- **RED legs:** Assert `_parse_widget_name("btn__X__exec_kill")` raises `WhitelistError`, and assert your host router returns `ERR <ep> UNWHITELISTED` for any unknown endpoint.

### Step 3 — Host Handler Formatting & Refusal Contract
When wiring a loopback host handler behind `api:<endpoint>`:
- **Read-only by default**, bound to `127.0.0.1` only. Mutations require explicit human gating and never ride an unguarded tile click.
- **Plain ASCII only (`0x20..0x7E`)**, `\n`-joined lines, host-formatted to `<= body_width // 6` chars per line (e.g., 38 chars for a `232px` body). Replace non-ASCII/control bytes with `?`; truncate overflow lines to `... +K MORE`.
- **Fail-closed pinned refusal strings** (never blank, never raw tracebacks, never raw JSON):
  - `ERR <endpoint> BACKEND_DOWN`
  - `ERR <endpoint> UNWHITELISTED`
  - `ERR <endpoint> HANDLER`

---

## 5. Cloning Existing Software Ergonomics (Clean-Room Path)

When adapting interaction patterns from classic software (per `xdreamweaver/docs/CLONE_METHODOLOGY.md`):
1. **§0a Pre-Flight Legal Gate first:** Record purpose, EULA/access-control status, patent window (pre-2005 functional UI is past 20-year utility / 14-year design windows), and committed trade-dress divergence **before** observing any reference app.
2. **Prefer zero-licensing first-party references** when possible (e.g., own host state for a system monitor, own local JSON fixture for a card stack). Never acquire licensed third-party OS images autonomously.
3. **Strict dirty/clean split for third-party binaries:** If observing a third-party binary (e.g., under Wine/X11), run observation in Context A outside the repo, human-scrub branding/copy/hexes from `UI_SPEC.md`, and author the FlashX IR in Context B from the scrubbed spec alone.
4. **§4 Scope Filter upfront:** Reject anything needing rich text, scrolling viewports, per-pixel graphs, or timers out of v0 `pixel_page` (route those to Tier-2 Landlock or Tier-3 KVM tiles).

---

## 6. Hard-Won Pitfalls (Avoid These Seven Traps)

1. **Passing `--verify --census` in a single command:** `pixel_page_compile.py:700–704` checks `if args.verify: return ...` before `if args.census:`. Passing both silently skips `--census`. Always run them separately.
2. **Confusing `MAX_CLR = 8` with a color cap:** `CLR_TABLE` is the damage-region clear-rect table on `page:*` swaps, not a palette limit. Keep widget footprints identical across pages for `clr_counts == [0, 0, ...]`.
3. **Nesting buttons inside body cards:** Law 2 (`spatial_oracle.check_disjoint`) forbids overlapping widgets on the same page. Place `REFRESH` / `SYNC` / `NEXT >` in a disjoint footer band below `BODY` (4px gutter).
4. **Hitting the `MAX_WIDGETS = 32` ceiling:** With 4 pages, you get at most **8 widgets per page** (`4 × 8 = 32`). Adding a 9th widget to any page fails compilation unless you drop another widget. (Raising the cap is NOT an in-place edit: `PAGE_TABLE`/`ACTION_TABLE`/`STRING_POOL` are fixed `.equ` offsets hardwired into `pixel_page.glyph`'s runtime — a larger cap requires a coordinated layout-v2 + runtime change, not a constant bump.)
5. **Checking containment against `(1600, 1000)`:** The real tenant window law is `(256, 200)` (`<= 255` single-byte click coordinates). Always bind Gate A to `(256, 200)` and your working stage `(240, 200)`.
6. **Checking invented manifest keys:** `*_manifest.json` has **no** `verify_status` or `api_table` keys. Use `widget_table_sha256`, `pool_sha256`, `png_sha256`, `spec_sha256`, `actions`, `api_endpoints`, `clr_counts`, and `--verify` / `--census` exit codes.
7. **Assuming symbol fill colors reach the tile — they do not (measured 2026-12-18):** `export_pixel_page_spec` never emits a per-widget `color` key (spec widget keys are only `action/h/text/type/w/x/y`), so the compiler's default applies and every manifest widget renders `[255, 255, 255]`. All four fleet tiles are default-white on screen today; any spec's diverged-palette section (e.g. SYSMON/DECK §6) is UNIMPLEMENTED on the artifact until the emitter forwards `LibrarySymbol` fill RGB. This is the cheapest, emitter-only pixel_page v1 upgrade — verify it landed by checking `manifest.widgets[*].color != [255,255,255]` after recompile.
   **Policy (adopted 2026-12-18): upgrade the envelope only where a live-mounted tile demonstrably hits friction** — every v1 change above must cite the mounted-tile failure that motivated it.

---

## 7. Proven Reference Fleet

All four tiles below compile deterministically via this exact method and pass round-trip verification:

| Tile | Pages | Widgets | Actions / APIs | `clr_counts` | Spec / Role |
|---|---:|---:|---|---|---|
| `geos_cockpit.rts.png` | 3 | `18 / 32` | `4 / 16` · `1 / 8` (`host_status`) | `[0, 0, 0]` | Phase 0 live boot proof (`rung397`) |
| `pixelcalc_fx.rts.png` | 1 | `11 / 32` | `8 / 16` · `8 / 8` (v0) → `1 / 8` (`rung398`) | `[0]` | Phase 1 click `(x, y)` pump target (`rung398`) |
| `sysmon_fx.rts.png` | 4 | `32 / 32` | `8 / 16` · `4 / 8` (`host_status`, `tile_list`, `box_identity`, `factory_observe`) | `[0, 0, 0, 0]` | `docs/SYSMON_FX_UI_SPEC.md` (Target #3, live `:11435` RED-first refusal verified) |
| `deck_fx.rts.png` | 4 | `32 / 32` | `8 / 16` · `4 / 8` (`deck_index`, `deck_c1`, `deck_c2`, `deck_c3`) | `[0, 0, 0, 0]` | `docs/DECK_FX_UI_SPEC.md` (Target #2, 0 ms `NEXT >` stack cycle, Phase-3 `geos_studio_mini` precursor) |
