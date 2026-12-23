# Self-Hosting & Boot Master Charter (authoring mirror — canonical copy in geometry_os_glyph lane)

- **Status:** TRANSFERRED 2026-12-22 (operator GO) — canonical copy now
  lives at `geometry_os_glyph/.factory/SELF_HOSTING_BOOT_CHARTER.md`
  (lane commit `208593c7`); this harness copy is the authoring mirror.
  Rung creation deferred to the lane's machinery per HC#27 (rung462 was in
  flight at transfer; queue_state and decision_log untouched).
- **Verified premises** (checked against the lane's own receipts on
  2026-12-22): rung449 LANDED (`fa367569`, WM nested-app KEY routing),
  rung450 LANDED (`dc739266`, `verify_tile` headless boot+input+readback
  CLI, contract frozen in receipt, "flashx Stage 2 unblocked"), rung445
  (MAX_WIDGETS 44→60), rung402 multi-tile restart-surviving persistence.
- **UNVERIFIED dependencies** (census REQUIRED before Stage 2a adoption):
  exact location and interface of the host assembler the relay calls
  `glyph_assemble_words`; whether `compile_glyph.py`'s rung91 COMPILE_MD5_PIN
  (`18874efc…`, "compiler_v0 is consumed, not extended") conflicts with any
  planned host-assembler work — rung435's LEG7 STOP finding suggests new
  assembler code must live in a NEW host module, never extend the pinned one.

## Stage 1 — Live Native IDE Loop (final wire)

- **Remaining work:** wire `api:glyph.assemble` on the host pump whitelist
  (fail-closed `api:*` contract) and run the end-to-end silicon proof:
  type `.glyph` in `text_editor.rts.png` (EDIT slot) → click ASSEMBLE →
  output executes live in the RUN slot (`user_prog.rts.png`), INSPECT slot
  shows state.
- **Exit gate (falsifiable):** `tools/verify_tile.py --json` verdict PASS on
  a scripted session that (a) boots glyph_studio, (b) delivers N routed KEY
  events into the EDIT child, (c) delivers the ASSEMBLE click, (d) asserts
  the RUN child's census changed per the assembled program's expected
  writes. RED-first: run the script against the un-wired pump and bank the
  FAIL (unknown `api:` label → 400-class refusal) before wiring.
- **Rungs:** 1 (wire) + 1 (silicon proof) + receipt battery.

## Stage 2 — GPU-Native Assembler (asm_v0.glyph → asm_v1.glyph)

- **asm_v0:** minimal GPU-native assembler in `.glyph` v3 (LDI, ADD, SUB,
  STORE, HALT), verified **bit-for-bit** against the host assembler on a
  frozen corpus (≥ 100 programs, corpus SHA-pinned).
- **asm_v1:** two-pass `:label` resolution, JMP/JZ/JGT, LOAD_B byte lanes,
  `.equ` constants, `.assert_end_below` guard.
- **Cutover:** glyph_studio's ASSEMBLE button calls `glyph_asm.rts.png`
  instead of the host — host assembler becomes oracle-only.
- **Exit gate:** byte-identity on the full frozen corpus, `sim==silicon`,
  RED-first mutation probes (one opcode flip → loud mismatch).
- **Lanes law compliance:** new host oracle module (NOT an extension of the
  rung91-pinned `compile_glyph.py`); census the UNVERIFIED dependencies
  above before the first rung claim.

## Stage 3 — Fixed-Point Self-Hosting Proof (the real milestone)

- Open `glyph_asm.glyph` inside glyph_studio on Geometry OS:
  1. Assemble `glyph_asm.glyph` with `glyph_asm.rts.png` → gen1
  2. Assemble `glyph_asm.glyph` with gen1 → gen2
- **Exit gate:** `sha256(gen1) == sha256(gen2) == sha256(host_assembled)`,
  receipted with the three hashes verbatim.
- **Companion UI self-hosting (parallel track):** `geos_studio_mini.rts.png`
  unpack → 5-law validate → edit → repack `.rts.png` UI tiles, retiring
  FlashX Python as a RUNTIME dependency (authoring stays host-side).

## Stage 4 — Cold Boot (GPU-first minimal Linux)

- **Honest hardware law:** NVIDIA Vulkan compute requires the Linux kernel
  + NVIDIA DRM/Vulkan driver. The bootable target is a minimal kernel +
  initramfs launching the Geometry OS WGPU/Vulkan binary as PID-1
  full-screen on DRM/KMS — zero X11, zero Wayland, zero desktop
  environment, zero Python in the boot path.
- **Cartridge root:** auto-mount the `.rts.png` app set (desktop,
  glyph_studio, glyph_asm, geos_boxes_v2, zone_manager) from a single
  cartridge partition with fsync persistence (rung402 law).
- **Exit gate:** boot VM/USB image → land in Geometry OS → glyph_studio →
  edit & self-assemble `glyph_asm.glyph` on GPU → run user program →
  reboot → verify persistence. Receipt = scripted boot log + census dumps.
- **Prerequisite census:** existing minimal-kernel/initramfs/cartridge
  scaffolding in the geos-boot repo (relay claims it exists — VERIFY at
  Stage 4 chartering, do not build on faith).

## Standing laws across all stages

- RED-first on every rung; battery + receipts; no threshold moved to pass.
- GPU flock `/tmp/geos_gpu.lock` shared with all lanes; training legs wait.
- Push/publish of anything produced here is the operator's external line.
- Every stage's failure lands verbatim as a measured boundary (the Z5
  pattern), never as a silent scope cut.

## Amendment A — Framebuffer Primary (adjudicated 2026-12-22, relay verified)

Premises verified against the live tree (Hermes adjudication pass):

- `glyph_vm_desktop.rs:796-825`: every frame is CPU-composed —
  `compose_frame()` builds the RGBA buffer in host RAM, then
  `queue.write_texture()` uploads it over PCIe before the GPU blit to the
  swapchain. Confirmed in the 6,410-line file.
- Overlays receipted and live: rung386 `box_tile_present` (:613/:880),
  rung414 `mounted_tile_present` (:624/:913), rung402
  `MountedTileRegistry`, rung275 `texture_2d_array` (3 files).
- `compositor_rung33_drm.rs` exists (DRM lineage for Step 2).
- Hilbert square-2^k requirement confirmed (`box_substrate.pack_atlas`
  power-of-2 assert + `d2xy`; `box_query.wgsl` `hilbert_offset`).
- MEASURED (RTX 5090 Laptop / Vulkan 595.112.07 / wgpu 0.28):
  `max-texture-dimension-2d = 32768` (4 GiB per single 2D texture),
  `max-texture-array-layers = 2048`. NOTE: the relay's "16384 ceiling" is
  wrong for this hardware — but its conclusion stands: no single 2D image
  holds VRAM; working memory stays on texture arrays / storage buffers.

Laws:

- **FB1 — GPU owns 100% of framebuffer pixels.** CPU keeps only HID input
  → GPU mailbox, command-buffer kick, and vsync/page-flip. The per-frame
  `compose_frame()`/`write_texture()` path is REMOVED, not extended
  (rung435 LEG7 law: compositor lives in a new module).
- **FB2 — container naming law.** Cartridges stay power-of-2 Hilbert
  `.rts.png` (code+state truth). The display framebuffer is linear at
  native screen aspect and is named `framebuffer.png` — NEVER
  `framebuffer.rts.png` (`.rts.png` is reserved for Hilbert-mapped
  executable cartridges).
- **FB3 — monolith snapshots gated.** A `vram.rts.png`-class whole-VRAM
  image is allowed only as an explicit cold-boot / hibernate pack with a
  pinned layout spec + SHA + gate (matches Stage 4). Live OS stays modular
  (per-app SHA, Capability-Band isolation, hot-swap).
- **FB4 — evidence law survives the port.** The WGSL compositor must emit
  readback parity evidence against the legacy CPU-composed frame BEFORE
  the CPU path is deleted (RED-first; canvas-dump style census). The
  current CPU compose path is also the OS's visual-census surface — the
  receipt culture moves into the shader, it is not dropped.

Steps (rung creation deferred to lane machinery per HC#27; rung462 in
flight at amendment time):

- **A1 — zero-copy WGSL compositor** (new module): tenant VRAM canvases →
  single compositor pass → swapchain, with FB4 parity vs legacy frame.
- **A2 — direct scanout**: DRM-KMS/GBM (or VK_KHR_display) presentation
  inside the Stage 4 boot image; exit gate = scripted boot log + census
  dumps, no X11/Wayland.
