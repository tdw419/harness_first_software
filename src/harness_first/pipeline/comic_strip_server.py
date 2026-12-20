"""Stdlib loopback HTTP server & 4-panel visual UI for the Comic-Strip Reasoner.

Zero third-party dependencies. Runs strictly against the live Separation Loop
(FrontDoorRouter + Z1 negation gate + spatial_oracle + Z2 affirmative repair
+ optional local Ollama 14B Front Door & advisory geos-reasoner-v0 Judge).

Run:
    .venv/bin/python -m harness_first.pipeline.comic_strip_server --port 8787
"""
from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from harness_first.pipeline.comic_strip import (
    DEFAULT_FRONT_DOOR_MODEL,
    DEFAULT_JUDGE_MODEL,
    DEFAULT_OLLAMA_HOST,
    PRESET_SCENARIOS,
    NormalizedStripStore,
    run_comic_strip,
)

DEFAULT_STORE_PATH = Path("data/comic_strips/strips.jsonl")


_INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Geometry OS - 4-Panel Geometric Comic-Strip Reasoner</title>
<style>
  :root {
    --bg: #0c1016;
    --panel: #141a23;
    --card: #1b2430;
    --border: #2a3748;
    --text: #e6e2d8;
    --muted: #8ea0b5;
    --allow: #2fa36b;
    --deny: #d94b5a;
    --warn: #d89b32;
    --accent: #3d86d6;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: radial-gradient(circle at top, #17202d 0%, var(--bg) 65%);
    color: var(--text); font-family: var(--sans); min-height: 100vh;
  }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding: 14px 20px; border-bottom: 1px solid var(--border);
    background: rgba(14, 18, 25, 0.92);
  }
  header h1 { margin: 0; font-size: 18px; letter-spacing: 0.4px; }
  .pill {
    display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px;
    font-family: var(--mono); border: 1px solid var(--border); color: var(--muted);
  }
  .pill.allow { border-color: var(--allow); color: var(--allow); }
  .pill.deny { border-color: var(--deny); color: var(--deny); }
  .pill.warn { border-color: var(--warn); color: var(--warn); }
  .pill.accent { border-color: var(--accent); color: var(--accent); }
  main { max-width: 1440px; margin: 0 auto; padding: 16px 20px 32px; }
  .composer {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 14px; margin-bottom: 16px;
  }
  .presets { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
  .presets button {
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer;
  }
  .presets button:hover { border-color: var(--accent); }
  .input-row { display: grid; grid-template-columns: 1fr auto; gap: 10px; align-items: start; }
  textarea {
    width: 100%; min-height: 58px; resize: vertical; background: #0e141c; color: var(--text);
    border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-family: var(--mono); font-size: 13px;
  }
  .controls { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; margin-top: 10px; font-size: 12px; color: var(--muted); }
  .controls label { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
  .btn-primary {
    background: var(--accent); color: #fff; border: none; border-radius: 8px;
    padding: 12px 18px; font-weight: 600; cursor: pointer; font-size: 13px;
  }
  .btn-primary:disabled { opacity: 0.55; cursor: wait; }
  .strip-grid {
    display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px;
    margin-bottom: 18px;
  }
  @media (max-width: 1120px) { .strip-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (max-width: 680px) { .strip-grid { grid-template-columns: 1fr; } }
  .panel {
    background: var(--panel); border: 2px solid var(--border); border-radius: 10px;
    padding: 12px; display: flex; flex-direction: column; gap: 8px; position: relative;
  }
  .panel.tone-allow, .panel.tone-ok { border-color: var(--allow); }
  .panel.tone-deny { border-color: var(--deny); }
  .panel.tone-warn { border-color: var(--warn); }
  .panel-head {
    display: flex; justify-content: space-between; align-items: center; gap: 6px;
    border-bottom: 1px solid var(--border); padding-bottom: 6px;
  }
  .panel-num { font-family: var(--mono); font-size: 11px; color: var(--accent); font-weight: 700; }
  .panel-title { font-size: 13px; font-weight: 700; }
  .caption {
    background: #0e141c; border: 1px solid var(--border); border-radius: 6px;
    padding: 8px; font-size: 12px; font-family: var(--mono); white-space: pre-wrap; word-break: break-word;
  }
  .svg-box {
    background: #0a0f15; border: 1px solid var(--border); border-radius: 6px;
    padding: 6px; min-height: 170px; display: flex; align-items: center; justify-content: center;
  }
  svg { width: 100%; height: 175px; display: block; }
  .check-list { display: flex; flex-direction: column; gap: 4px; font-family: var(--mono); font-size: 11px; }
  .check-row { padding: 4px 6px; border-radius: 4px; background: #0e141c; border-left: 3px solid var(--border); }
  .check-row.ok { border-left-color: var(--allow); }
  .check-row.fail { border-left-color: var(--deny); }
  .lower { display: grid; grid-template-columns: 1.3fr 1fr; gap: 14px; }
  @media (max-width: 960px) { .lower { grid-template-columns: 1fr; } }
  .box {
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 12px;
  }
  .box h2 { margin: 0 0 10px; font-size: 14px; display: flex; justify-content: space-between; align-items: center; }
  .deck-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .deck-card {
    background: #0a0f15; border: 1px solid var(--border); border-radius: 6px; padding: 8px;
    font-family: var(--mono); font-size: 11px; line-height: 1.35;
  }
  .deck-card .hdr { color: var(--warn); font-weight: 700; border-bottom: 1px solid var(--border); margin-bottom: 4px; padding-bottom: 2px; }
  .history-list { display: flex; flex-direction: column; gap: 6px; max-height: 290px; overflow-y: auto; }
  .hist-item {
    background: #0e141c; border: 1px solid var(--border); border-radius: 6px; padding: 8px;
    cursor: pointer; display: flex; justify-content: space-between; gap: 8px; align-items: center;
    font-size: 12px;
  }
  .hist-item:hover { border-color: var(--accent); }
  .hist-sha { font-family: var(--mono); font-size: 11px; color: var(--muted); }
  #errBanner { display: none; background: #2c1419; border: 1px solid var(--deny); color: #ffd4d9; padding: 8px 12px; border-radius: 6px; margin-bottom: 12px; font-family: var(--mono); font-size: 12px; }
</style>
</head>
<body>
<header>
  <div>
    <h1>GEOMETRY OS // 4-PANEL COMIC-STRIP REASONER</h1>
  </div>
  <div style="display:flex; gap:8px; flex-wrap:wrap;">
    <span class="pill accent">REAL PIPELINE (ZERO MOCKS)</span>
    <span class="pill allow">ORACLE OWNS TRUTH</span>
    <span class="pill warn">EVAL-ONLY STORE (LEAK LAW)</span>
    <span class="pill" id="storeCount">0 STRIPS</span>
  </div>
</header>
<main>
  <div id="errBanner"></div>
  <section class="composer">
    <div class="presets" id="presetBar"></div>
    <div class="input-row">
      <textarea id="promptInput" placeholder="Enter a spatial layout prompt (uses local 14B Front Door) OR click a preset scenario above..."></textarea>
      <button class="btn-primary" id="runBtn">Render Strip</button>
    </div>
    <div class="controls">
      <label><input type="checkbox" id="useJudge" checked /> Advisory Judge (geos-reasoner-v0)</label>
      <label><input type="checkbox" id="evalBlocklist" /> Tag x-eval-blocklist=true</label>
      <span id="modeNote" style="font-family:var(--mono);">Mode: live Ollama Front Door (14B) on free-text, direct FrontDoorRouter on preset/JSON</span>
    </div>
  </section>

  <section class="strip-grid" id="stripGrid">
    <div class="panel"><div class="panel-head"><span class="panel-num">PANEL 1</span><span class="panel-title">Prompt &amp; Z1 Gate</span></div><div class="caption">Click a preset or type a prompt to generate a 4-panel strip.</div></div>
    <div class="panel"><div class="panel-head"><span class="panel-num">PANEL 2</span><span class="panel-title">Oracle CHECK &amp; Geometry</span></div><div class="svg-box"><span class="pill">Awaiting geometry</span></div></div>
    <div class="panel"><div class="panel-head"><span class="panel-num">PANEL 3</span><span class="panel-title">Z2 Affirmative Repair</span></div><div class="caption">Single-turn affirmative repair appears here on denial/rejection.</div></div>
    <div class="panel"><div class="panel-head"><span class="panel-num">PANEL 4</span><span class="panel-title">Verdict &amp; Receipt</span></div><div class="caption">Deterministic strip_sha256 receipt will appear here.</div></div>
  </section>

  <section class="lower">
    <div class="box">
      <h2><span>DECK_FX 4-Card ASCII View (32/32 widgets, clr_counts=[0,0,0,0])</span><span class="pill">38x10 ASCII</span></h2>
      <div class="deck-grid" id="deckGrid"></div>
    </div>
    <div class="box">
      <h2><span>Normalized Replay Store (content-addressed)</span><span class="pill">DEDUPED JSONL</span></h2>
      <div class="history-list" id="historyList"></div>
    </div>
  </section>
</main>
<script>
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
let presets = [];
let activePreset = null;

function showError(msg) {
  const b = document.getElementById("errBanner");
  if (!msg) { b.style.display = "none"; b.textContent = ""; return; }
  b.style.display = "block"; b.textContent = msg;
}

function renderGeometrySvg(geom, showRepaired) {
  if (!geom) return '<span class="pill">No spatial geometry</span>';
  if (geom.kind === "lod_zoom") {
    const cam = showRepaired && geom.camera_repaired ? geom.camera_repaired : geom.camera;
    if (!cam) return '<span class="pill">No repaired zoom</span>';
    const maxV = Math.max(cam.min_px * 1.6, cam.proj_w, cam.proj_h, 80);
    const s = 130 / maxV;
    const ok = cam.proj_w >= cam.min_px && cam.proj_h >= cam.min_px;
    const col = ok ? "#2fa36b" : "#d94b5a";
    const fx = 20, fy = 20;
    return `<svg viewBox="0 0 280 175">
      <rect x="${fx}" y="${fy}" width="${(cam.min_px*s).toFixed(1)}" height="${(cam.min_px*s).toFixed(1)}" fill="none" stroke="#d89b32" stroke-dasharray="4 3" stroke-width="1.5"/>
      <rect x="${fx}" y="${fy}" width="${(cam.proj_w*s).toFixed(1)}" height="${(cam.proj_h*s).toFixed(1)}" fill="${col}33" stroke="${col}" stroke-width="2"/>
      <text x="165" y="42" fill="#e6e2d8" font-size="11" font-family="monospace">zoom=${cam.zoom}</text>
      <text x="165" y="60" fill="${col}" font-size="11" font-family="monospace">${cam.proj_w}x${cam.proj_h}px</text>
      <text x="165" y="78" fill="#d89b32" font-size="11" font-family="monospace">floor=${cam.min_px}px</text>
    </svg>`;
  }
  if (geom.kind === "capability_band") {
    const mb = showRepaired && geom.memory_band_repaired ? geom.memory_band_repaired : geom.memory_band;
    if (!mb) return '<span class="pill">No repaired band</span>';
    const lo = Math.min(mb.base, mb.write_start) - 64;
    const hi = Math.max(mb.limit, mb.write_end) + 64;
    const span = Math.max(1, hi - lo);
    const sx = (v) => 16 + ((v - lo) / span) * 248;
    const ok = mb.base <= mb.write_start && mb.write_end <= mb.limit;
    const col = ok ? "#2fa36b" : "#d94b5a";
    return `<svg viewBox="0 0 280 175">
      <line x1="16" y1="88" x2="264" y2="88" stroke="#2a3748" stroke-width="3"/>
      <rect x="${sx(mb.base).toFixed(1)}" y="64" width="${Math.max(4, sx(mb.limit)-sx(mb.base)).toFixed(1)}" height="48" fill="#3d86d622" stroke="#3d86d6" stroke-width="1.5"/>
      <rect x="${sx(mb.write_start).toFixed(1)}" y="76" width="${Math.max(4, sx(mb.write_end)-sx(mb.write_start)).toFixed(1)}" height="24" fill="${col}55" stroke="${col}" stroke-width="2"/>
      <text x="16" y="34" fill="#3d86d6" font-size="11" font-family="monospace">band=[${mb.base}, ${mb.limit})</text>
      <text x="16" y="52" fill="${col}" font-size="11" font-family="monospace">write=[${mb.write_start}, ${mb.write_end})</text>
    </svg>`;
  }
  const boxes = [geom.workspace, geom.target_before, geom.target_proposed, geom.peer, geom.target_repaired].filter(Boolean);
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const b of boxes) { minX = Math.min(minX, b.x1); minY = Math.min(minY, b.y1); maxX = Math.max(maxX, b.x2); maxY = Math.max(maxY, b.y2); }
  const pad = 20;
  const w = Math.max(1, maxX - minX), h = Math.max(1, maxY - minY);
  const scale = Math.min((280 - 2*pad) / w, (175 - 2*pad) / h);
  const mx = (x) => pad + (x - minX) * scale;
  const my = (y) => pad + (y - minY) * scale;
  const rectEl = (b, fill, stroke, dash="") => `<rect x="${mx(b.x1).toFixed(1)}" y="${my(b.y1).toFixed(1)}" width="${Math.max(2,(b.x2-b.x1)*scale).toFixed(1)}" height="${Math.max(2,(b.y2-b.y1)*scale).toFixed(1)}" fill="${fill}" stroke="${stroke}" stroke-width="1.6" ${dash ? 'stroke-dasharray="'+dash+'"' : ""}/>`;
  let out = "";
  if (geom.workspace) out += rectEl(geom.workspace, "#16202e", "#5b7391", "5 3");
  if (geom.peer) out += rectEl(geom.peer, "#3d86d633", "#3d86d6");
  if (geom.target_before) out += rectEl(geom.target_before, "#8ea0b522", "#8ea0b5", "3 2");
  if (showRepaired) {
    if (geom.target_repaired) out += rectEl(geom.target_repaired, "#2fa36b44", "#2fa36b");
    else return '<span class="pill">No repaired geometry</span>';
  } else {
    const col = geom.collision_rect ? "#d94b5a" : "#d89b32";
    if (geom.target_proposed) out += rectEl(geom.target_proposed, col + "33", col);
    if (geom.collision_rect) out += rectEl(geom.collision_rect, "#d94b5a99", "#ff6b7a");
  }
  return `<svg viewBox="0 0 280 175">${out}</svg>`;
}

function renderStrip(strip) {
  const { p1_framing: p1, p2_oracle_check: p2, p3_z2_repair: p3, p4_verdict: p4 } = strip.panels;
  const checksHtml = (p2.checks || []).map(c => `<div class="check-row ${c.ok ? 'ok':'fail'}">CHECK ${esc(c.law)}: <b>${c.ok ? 'OK':'FAIL'}</b><br/>${esc(c.detail)}</div>`).join("");
  const constraintsHtml = (p3.constraints || []).slice(0, 6).map(c => `- ${esc(c)}`).join("\\n");
  document.getElementById("stripGrid").innerHTML = `
    <div class="panel tone-${esc(p1.tone)}">
      <div class="panel-head"><span class="panel-num">PANEL 1</span><span class="panel-title">${esc(p1.title)}</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="pill ${p1.status==='ok'?'allow':'deny'}">${esc(p1.status.toUpperCase())}</span>
        <span class="pill ${p1.z1_clean?'allow':'warn'}">Z1: ${p1.z1_clean?'CLEAN':'NEG DETECTED'}</span>
      </div>
      <div class="caption">${esc(p1.prompt)}</div>
      <div class="caption" style="color:var(--muted);max-height:140px;overflow:auto;">${esc(p1.ir ? JSON.stringify(p1.ir, null, 2) : (p1.detail || p1.raw_output))}</div>
    </div>
    <div class="panel tone-${esc(p2.tone)}">
      <div class="panel-head"><span class="panel-num">PANEL 2</span><span class="panel-title">${esc(p2.title)}</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="pill ${p2.tone==='allow'?'allow':'deny'}">ORACLE: ${esc(p2.oracle_label)}</span>
        <span class="pill">ADVISORY JUDGE: ${esc(p2.advisory_label)}</span>
      </div>
      <div class="svg-box">${renderGeometrySvg(p2.geometry, false)}</div>
      <div class="check-list">${checksHtml || '<span class="pill">No checks run</span>'}</div>
    </div>
    <div class="panel tone-${esc(p3.tone)}">
      <div class="panel-head"><span class="panel-num">PANEL 3</span><span class="panel-title">${esc(p3.title)}</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="pill ${p3.triggered?'accent':''}">${p3.triggered ? esc(p3.mode.toUpperCase()) : 'NOT NEEDED'}</span>
        <span class="pill ${p3.all_affirmative?'allow':'deny'}">Z2 AFFIRM: ${p3.all_affirmative?'PASS':'FAIL'}</span>
      </div>
      ${p3.triggered && p2.geometry ? `<div class="svg-box">${renderGeometrySvg(p2.geometry, true)}</div>` : ''}
      <div class="caption" style="max-height:160px;overflow:auto;">${p3.triggered ? constraintsHtml : esc(p3.summary)}</div>
    </div>
    <div class="panel tone-${esc(p4.tone)}">
      <div class="panel-head"><span class="panel-num">PANEL 4</span><span class="panel-title">${esc(p4.title)}</span></div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="pill ${p4.tone==='allow'?'allow':(p4.tone==='warn'?'warn':'deny')}">${esc(p4.verdict_label)}</span>
        ${p4.eval_blocklist ? '<span class="pill warn">x-eval-blocklist</span>' : ''}
      </div>
      <div class="caption">${esc(p4.summary)}</div>
      <div class="caption" style="color:var(--muted);">TRUTH: ${esc(p4.truth_owner)}\\nSHA256:\\n${esc(p4.strip_sha256)}\\nSTORE: ${esc(p4.store_role)}</div>
    </div>`;
  document.getElementById("deckGrid").innerHTML = (strip.deck_fx.cards || []).map(card => `
    <div class="deck-card">
      <div class="hdr">[${esc(card.tab_label)}] ${esc(card.header)} (${esc(card.endpoint)})</div>
      <pre style="margin:0;white-space:pre-wrap;">${esc((card.lines || []).join("\\n"))}</pre>
    </div>`).join("");
}

async function refreshHistory() {
  const res = await fetch("/api/strips");
  const data = await res.json();
  document.getElementById("storeCount").textContent = `${data.count} STRIPS`;
  const list = document.getElementById("historyList");
  list.innerHTML = (data.strips || []).map(item => `
    <div class="hist-item" data-sha="${esc(item.strip_sha256)}">
      <div style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
        <span class="pill ${item.tone==='allow'?'allow':'deny'}">${esc(item.verdict_label)}</span>
        <span style="margin-left:6px;">${esc(item.prompt)}</span>
      </div>
      <span class="hist-sha">${esc(item.strip_sha256.slice(7, 17))}</span>
    </div>`).join("") || '<span class="pill">Store empty</span>';
  for (const el of list.querySelectorAll(".hist-item")) {
    el.onclick = async () => {
      const r = await fetch(`/api/strips/${encodeURIComponent(el.dataset.sha)}`);
      if (r.ok) renderStrip(await r.json());
    };
  }
}

async function runStrip(payload) {
  showError("");
  const btn = document.getElementById("runBtn");
  btn.disabled = true;
  try {
    const res = await fetch("/api/strip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) { showError(data.error || "Request failed"); return; }
    renderStrip(data);
    await refreshHistory();
  } catch (err) {
    showError(String(err));
  } finally {
    btn.disabled = false;
  }
}

async function init() {
  const res = await fetch("/api/presets");
  presets = (await res.json()).presets || [];
  const bar = document.getElementById("presetBar");
  bar.innerHTML = presets.map(p => `<button data-id="${esc(p.id)}">${esc(p.label)}</button>`).join("");
  for (const btn of bar.querySelectorAll("button")) {
    btn.onclick = () => {
      activePreset = presets.find(p => p.id === btn.dataset.id);
      document.getElementById("promptInput").value = activePreset.prompt;
      runStrip({
        prompt: activePreset.prompt,
        raw_front_door_output: activePreset.raw_front_door_output,
        allowed_witness_ids: activePreset.allowed_witness_ids || [],
        use_ollama_front_door: false,
        use_judge: document.getElementById("useJudge").checked,
        eval_blocklist: document.getElementById("evalBlocklist").checked,
        source_tag: "preset",
      });
    };
  }
  document.getElementById("runBtn").onclick = () => {
    const text = document.getElementById("promptInput").value.trim();
    if (!text) return;
    const isJson = text.startsWith("{");
    runStrip({
      prompt: text,
      raw_front_door_output: isJson ? text : null,
      use_ollama_front_door: !isJson,
      use_judge: document.getElementById("useJudge").checked,
      eval_blocklist: document.getElementById("evalBlocklist").checked,
      source_tag: "interactive",
    });
  };
  await refreshHistory();
}
init();
</script>
</body>
</html>
"""


def make_handler(
    *,
    store: NormalizedStripStore,
    front_door_model: str = DEFAULT_FRONT_DOOR_MODEL,
    judge_model: str = DEFAULT_JUDGE_MODEL,
    ollama_host: str = DEFAULT_OLLAMA_HOST,
) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to a specific NormalizedStripStore."""

    class ComicStripHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # quiet by default for clean tests & CLI

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html: str, status: int = HTTPStatus.OK) -> None:
            raw = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send_html(_INDEX_HTML)
                return
            if path == "/api/health":
                self._send_json(
                    {
                        "status": "ok",
                        "store_path": str(store.path),
                        "strip_count": store.count(),
                        "front_door_model": front_door_model,
                        "judge_model": judge_model,
                        "store_role": "eval_only_never_train",
                    }
                )
                return
            if path == "/api/presets":
                self._send_json({"presets": list(PRESET_SCENARIOS)})
                return
            if path == "/api/strips":
                strips = store.list_summaries(limit=50)
                self._send_json({"count": store.count(), "strips": strips})
                return
            if path.startswith("/api/strips/"):
                tail = unquote(path[len("/api/strips/"):])
                want_deck = False
                if tail.endswith("/deck_fx"):
                    tail = tail[: -len("/deck_fx")]
                    want_deck = True
                rec = store.get(tail)
                if rec is None:
                    self._send_json({"error": f"strip not found: {tail}"}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json(rec["deck_fx"] if want_deck else rec)
                return
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/api/strip":
                self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 262_144:
                    raise ValueError("request body empty or exceeds 256 KiB")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("JSON body must be an object")
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": f"invalid request: {exc}"}, status=HTTPStatus.BAD_REQUEST)
                return

            prompt = str(body.get("prompt", "")).strip()
            raw_out = body.get("raw_front_door_output")
            if raw_out is not None and not isinstance(raw_out, str):
                raw_out = json.dumps(raw_out)
            if not prompt and not raw_out:
                self._send_json({"error": "prompt or raw_front_door_output required"}, status=HTTPStatus.BAD_REQUEST)
                return
            use_fd = bool(body.get("use_ollama_front_door", raw_out is None))
            use_judge = bool(body.get("use_judge", True))
            allowed_ids = body.get("allowed_witness_ids") or ()
            eval_blocklist = bool(body.get("eval_blocklist", False))
            source_tag = str(body.get("source_tag", "interactive"))

            try:
                strip = run_comic_strip(
                    prompt=prompt or "Direct JSON IR",
                    raw_front_door_output=raw_out,
                    use_ollama_front_door=use_fd,
                    front_door_model=str(body.get("front_door_model") or front_door_model),
                    use_judge=use_judge,
                    judge_model=str(body.get("judge_model") or judge_model),
                    ollama_host=ollama_host,
                    allowed_witness_ids=allowed_ids,
                    eval_blocklist=eval_blocklist,
                    source_tag=source_tag,
                )
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": f"pipeline error: {exc}"}, status=HTTPStatus.BAD_GATEWAY)
                return

            _, inserted = store.save(strip)
            resp = {**strip, "store_inserted": inserted}
            self._send_json(resp)

    return ComicStripHandler


def start_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    store_path: Path = DEFAULT_STORE_PATH,
    front_door_model: str = DEFAULT_FRONT_DOOR_MODEL,
    judge_model: str = DEFAULT_JUDGE_MODEL,
    ollama_host: str = DEFAULT_OLLAMA_HOST,
) -> ThreadingHTTPServer:
    store = NormalizedStripStore(store_path)
    handler = make_handler(
        store=store,
        front_door_model=front_door_model,
        judge_model=judge_model,
        ollama_host=ollama_host,
    )
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Geometry OS 4-Panel Comic-Strip Reasoner Server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--store", type=Path, default=DEFAULT_STORE_PATH)
    ap.add_argument("--front-door-model", default=DEFAULT_FRONT_DOOR_MODEL)
    ap.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    ap.add_argument("--ollama-host", default=DEFAULT_OLLAMA_HOST)
    args = ap.parse_args(argv)
    srv = start_server(
        host=args.host,
        port=args.port,
        store_path=args.store,
        front_door_model=args.front_door_model,
        judge_model=args.judge_model,
        ollama_host=args.ollama_host,
    )
    actual_host, actual_port = srv.server_address[:2]
    print(f"Comic-Strip Reasoner listening on http://{actual_host}:{actual_port} (store={args.store})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
