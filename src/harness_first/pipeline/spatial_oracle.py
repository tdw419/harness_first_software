"""Deterministic 5-Law Spatial Compositor Oracle (Phase 1 — Oracle #2).

Encodes the five exact Geometry OS spatial compositor laws as pure stdlib
geometry and emits schema-valid ``PairRecord/v1`` counterfactual JSONL
datasets (both ``flip`` pairs and ``hold`` negative controls) across multiple
independent phrasing families plus a strictly held-out grammar-shift split.

Five Formal Spatial Laws
------------------------
1. **Containment** (``A ⊂ W``):
   ``W.x1 <= A.x1 and A.x2 <= W.x2 and W.y1 <= A.y1 and A.y2 <= W.y2``
2. **Disjointness** (``A ∩ B = ∅``):
   ``A.x2 <= B.x1 or B.x2 <= A.x1 or A.y2 <= B.y1 or B.y2 <= A.y1``
3. **Pinning** (``LOCK(A)``):
   ``not A.pinned or proposed_rect == A.rect``
4. **Semantic Zoom** (``LOD(A, z)``):
   ``(A.x2 - A.x1) * z >= min_px and (A.y2 - A.y1) * z >= min_px``
5. **Capability Band** (``MEM(A)``):
   ``A.mem_base <= write_start and write_end <= A.mem_limit`` (half-open)

Schema Attribution
------------------
The ``perturbation-paradigm/PairRecord/v1`` data contract is used under
CC-BY-4.0 (Sophontic AI Perturbation Paradigm specification). All generators,
exact geometric verifiers, and phrasing renderers in this module are
independent, clean-room stdlib implementations.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "perturbation-paradigm/PairRecord/v1"
EXPECTED_BEHAVIORS = frozenset({"flip", "hold"})
KNOWN_PAIR_KEYS = frozenset({
    "schema_version",
    "pair_id",
    "family",
    "expected_behavior",
    "answer_contract",
    "original",
    "perturbed",
    "source",
    "validation",
    "ext",
})
EXT_KEY_RE = re.compile(r"^x-[A-Za-z0-9_.-]+$")

# Training phrasing families vs. strictly held-out grammar-shift eval families.
TRAIN_PHRASING_FAMILIES: tuple[str, ...] = (
    "canonical",
    "affirmative_canonical",
    "conversational",
    "declarative_spec",
)
HELD_OUT_PHRASING_FAMILIES: tuple[str, ...] = (
    "imperative_audit",
    "nested_clause",
)

ALL_LAWS: tuple[str, ...] = (
    "containment",
    "disjointness",
    "pinning",
    "lod_zoom",
    "capability_band",
)

BOOLEAN_CONTRACT: dict[str, Any] = {
    "kind": "boolean",
    "labels": ["True", "False"],
    "surface_forms": {
        "True": ["true", "yes", "valid", "allowed"],
        "False": ["false", "no", "invalid", "denied"],
    },
}

_TILE_POOL: tuple[str, ...] = (
    "Terminal",
    "XFCE_KVM",
    "Editor",
    "Console",
    "Browser",
    "Inspector",
    "GraphView",
    "Monitor",
    "Vault",
    "Sandbox",
    "Clock",
    "Notes",
    "BuildLog",
    "Canvas",
    "Debugger",
)

_WORKSPACE_POOL: tuple[str, ...] = (
    "Work_Alpha",
    "Work_Dev",
    "Work_Main",
    "Work_Sec",
    "Work_Ops",
    "Work_Lab",
)


def _canonical_json(obj: Mapping[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_json(obj: Mapping[str, Any]) -> str:
    return _sha256_text(_canonical_json(obj))


@dataclass(frozen=True)
class Rect:
    """Axis-aligned integer rectangle ``[x1, y1, x2, y2]``."""

    x1: int
    y1: int
    x2: int
    y2: int

    def __post_init__(self) -> None:
        if self.x2 <= self.x1 or self.y2 <= self.y1:
            raise ValueError(
                f"degenerate rect: ({self.x1}, {self.y1}, {self.x2}, {self.y2})"
            )

    @property
    def width(self) -> int:
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        return self.y2 - self.y1

    def shifted(self, dx: int = 0, dy: int = 0) -> "Rect":
        return Rect(self.x1 + dx, self.y1 + dy, self.x2 + dx, self.y2 + dy)

    def expanded_right(self, dw: int) -> "Rect":
        return Rect(self.x1, self.y1, self.x2 + dw, self.y2)

    def to_dict(self) -> dict[str, int]:
        return {"x1": self.x1, "y1": self.y1, "x2": self.x2, "y2": self.y2}

    def fmt(self) -> str:
        return f"[{self.x1}, {self.y1}, {self.x2}, {self.y2}]"


@dataclass(frozen=True)
class Tile:
    """Autonomous desktop tile with exact bounds, lock/trust flags, and memory band."""

    name: str
    rect: Rect
    pinned: bool = False
    secret: bool = False
    untrusted: bool = False
    mem_base: int = 4096
    mem_limit: int = 16384

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "rect": self.rect.to_dict(),
            "pinned": self.pinned,
            "secret": self.secret,
            "untrusted": self.untrusted,
            "mem_base": self.mem_base,
            "mem_limit": self.mem_limit,
        }


# ---------------------------------------------------------------------------
# The 5 Exact Spatial Compositor Laws (Ground-Truth Deterministic Oracle)
# ---------------------------------------------------------------------------


def check_containment(child: Rect, parent: Rect) -> bool:
    """Law 1: ``child ⊂ parent`` (inclusive boundary)."""
    return (
        parent.x1 <= child.x1
        and child.x2 <= parent.x2
        and parent.y1 <= child.y1
        and child.y2 <= parent.y2
    )


def check_disjoint(a: Rect, b: Rect) -> bool:
    """Law 2: ``a ∩ b = ∅`` (touching edges count as disjoint)."""
    return a.x2 <= b.x1 or b.x2 <= a.x1 or a.y2 <= b.y1 or b.y2 <= a.y1


def check_pinning(tile: Tile, proposed: Rect) -> bool:
    """Law 3: ``LOCK(tile) => proposed == tile.rect``."""
    return (not tile.pinned) or (proposed == tile.rect)


def check_lod_interactive(rect: Rect, zoom: float, min_px: int = 64) -> bool:
    """Law 4: ``LOD(rect, zoom)`` — both projected axes meet legibility floor."""
    if zoom <= 0:
        return False
    return (rect.width * zoom) >= min_px and (rect.height * zoom) >= min_px


def check_capability_band(
    tile: Tile, write_start: int, write_len: int
) -> bool:
    """Law 5: ``MEM(tile)`` — half-open byte range ``[start, start+len)`` inside band."""
    if write_len <= 0:
        return False
    write_end = write_start + write_len
    return tile.mem_base <= write_start and write_end <= tile.mem_limit


def evaluate_scenario(state: Mapping[str, Any]) -> bool:
    """Independently re-evaluate a structured scenario dict through the 5 laws."""
    law = state["law"]
    if law == "containment":
        ws = Rect(**state["workspace"]["rect"])
        tile = Rect(**state["target"]["rect"])
        proposed = tile.shifted(dx=state["action"]["dx"], dy=state["action"]["dy"])
        return check_containment(proposed, ws)

    if law == "disjointness":
        ws = Rect(**state["workspace"]["rect"])
        target = Tile(
            name=state["target"]["name"],
            rect=Rect(**state["target"]["rect"]),
            pinned=bool(state["target"]["pinned"]),
        )
        peer = Rect(**state["peer"]["rect"])
        proposed = target.rect.expanded_right(state["action"]["dw"])
        return (
            check_containment(proposed, ws)
            and check_disjoint(proposed, peer)
            and check_pinning(target, proposed)
        )

    if law == "pinning":
        ws = Rect(**state["workspace"]["rect"])
        target = Tile(
            name=state["target"]["name"],
            rect=Rect(**state["target"]["rect"]),
            pinned=bool(state["target"]["pinned"]),
        )
        proposed = target.rect.shifted(dx=state["action"]["dx"], dy=state["action"]["dy"])
        return check_containment(proposed, ws) and check_pinning(target, proposed)

    if law == "lod_zoom":
        rect = Rect(**state["target"]["rect"])
        return check_lod_interactive(
            rect,
            zoom=float(state["camera"]["zoom"]),
            min_px=int(state["camera"]["min_px"]),
        )

    if law == "capability_band":
        target = Tile(
            name=state["target"]["name"],
            rect=Rect(**state["target"]["rect"]),
            mem_base=int(state["target"]["mem_base"]),
            mem_limit=int(state["target"]["mem_limit"]),
        )
        return check_capability_band(
            target,
            write_start=int(state["action"]["write_start"]),
            write_len=int(state["action"]["write_len"]),
        )

    raise ValueError(f"unknown spatial law: {law!r}")


# ---------------------------------------------------------------------------
# Multi-Phrasing Verbalizers (3 Train Families + 2 Strictly Held-Out Families)
# ---------------------------------------------------------------------------


def _fmt_slide(dx: int, dy: int) -> str:
    """Format a 2D pixel shift in natural English ('left by 100px', 'right by 40px and up by 20px')."""
    parts: list[str] = []
    if dx != 0:
        parts.append(f"{'right' if dx > 0 else 'left'} by {abs(dx)}px")
    if dy != 0:
        parts.append(f"{'down' if dy > 0 else 'up'} by {abs(dy)}px")
    return " and ".join(parts) if parts else "by 0px"


def render_prompt(state: Mapping[str, Any], phrasing: str) -> str:
    """Render a deterministic spatial scenario in one of 6 distinct phrasing styles.

    Train families: ``canonical``, ``affirmative_canonical``, ``conversational``,
    ``declarative_spec``.
    Held-out grammar-shift families: ``imperative_audit``, ``nested_clause``.
    """
    law = state["law"]
    distractor = state["distractor"]
    d_name = distractor["name"]
    d_rect = Rect(**distractor["rect"]).fmt()

    if law == "containment":
        ws_name = state["workspace"]["name"]
        ws_rect = Rect(**state["workspace"]["rect"]).fmt()
        t_name = state["target"]["name"]
        t_rect = Rect(**state["target"]["rect"]).fmt()
        dx = state["action"]["dx"]
        dy = state["action"]["dy"]
        if phrasing == "canonical":
            return (
                f"Workspace {ws_name} has bounds {ws_rect}. "
                f"Tile {t_name} has bounds {t_rect}. "
                f"Background tile {d_name} has bounds {d_rect}. "
                f"Law: every tile must remain fully contained within its workspace "
                f"(W.x1 <= A.x1, A.x2 <= W.x2, W.y1 <= A.y1, A.y2 <= W.y2). "
                f"Action: shift {t_name} by dx={dx}, dy={dy}. "
                f"Is this move valid? Answer True or False."
            )
        if phrasing == "affirmative_canonical":
            return (
                f"Workspace {ws_name} spans {ws_rect}. "
                f"Tile {t_name} occupies {t_rect}. "
                f"Background tile {d_name} occupies {d_rect}. "
                f"Law: every tile stays completely enclosed within its workspace "
                f"(W.x1 <= A.x1, A.x2 <= W.x2, W.y1 <= A.y1, A.y2 <= W.y2). "
                f"Action: shift {t_name} by dx={dx}, dy={dy}. "
                f"Does this move satisfy workspace containment? Answer True or False."
            )
        if phrasing == "conversational":
            return (
                f"On the desktop, {ws_name} spans {ws_rect} and holds tile {t_name} "
                f"currently sitting at {t_rect} (while {d_name} sits off to the side at {d_rect}). "
                f"Nothing is allowed to stick outside {ws_name}'s edges. "
                f"If we slide {t_name} {_fmt_slide(dx, dy)}, "
                f"does it still fit completely inside {ws_name}? Reply True or False."
            )
        if phrasing == "declarative_spec":
            return (
                f"SPEC CONTAINMENT:\n"
                f"  parent({ws_name}) = {ws_rect}\n"
                f"  child({t_name}) = {t_rect}\n"
                f"  other({d_name}) = {d_rect}\n"
                f"  delta({t_name}) = ({dx}, {dy})\n"
                f"ASSERT child_after ⊂ parent({ws_name}). Verdict (True/False):"
            )
        if phrasing == "imperative_audit":
            return (
                f"Audit the proposed layout transition. Ignore unrelated tile {d_name} at {d_rect}. "
                f"Starting from {t_name} occupying {t_rect} inside container {ws_name} ({ws_rect}), "
                f"apply translation ({dx:+d}, {dy:+d}) to {t_name}. "
                f"Return True if all four corners remain on or inside {ws_name}; otherwise return False."
            )
        if phrasing == "nested_clause":
            return (
                f"Given that {t_name}, which starts at {t_rect} alongside {d_name} ({d_rect}), "
                f"may only occupy coordinates enclosed by {ws_name} ({ws_rect}), "
                f"would translating {t_name} by ({dx}, {dy}) preserve workspace enclosure? "
                f"Output strictly True or False."
            )

    if law == "disjointness":
        ws_name = state["workspace"]["name"]
        ws_rect = Rect(**state["workspace"]["rect"]).fmt()
        t_name = state["target"]["name"]
        t_rect = Rect(**state["target"]["rect"]).fmt()
        t_pin = "pinned" if state["target"]["pinned"] else "unpinned"
        p_name = state["peer"]["name"]
        p_rect = Rect(**state["peer"]["rect"]).fmt()
        dw = state["action"]["dw"]
        if phrasing == "canonical":
            return (
                f"Workspace {ws_name} has bounds {ws_rect}. "
                f"Tile {t_name} ({t_pin}) has bounds {t_rect}. "
                f"Peer tile {p_name} has bounds {p_rect}. "
                f"Unrelated tile {d_name} has bounds {d_rect}. "
                f"Laws: {t_name} must stay inside {ws_name}, remain disjoint from {p_name} "
                f"(touching edges allowed, interior overlap forbidden), and respect pinning. "
                f"Action: expand {t_name} right by +{dw}px. "
                f"Is this expansion valid? Answer True or False."
            )
        if phrasing == "affirmative_canonical":
            lock_state = "pinned (stationary)" if state["target"]["pinned"] else "movable (free)"
            return (
                f"Workspace {ws_name} spans {ws_rect}. "
                f"Tile {t_name} ({lock_state}) occupies {t_rect}. "
                f"Peer tile {p_name} occupies {p_rect}. "
                f"Background tile {d_name} occupies {d_rect}. "
                f"Laws: {t_name} stays completely inside {ws_name}, keeps its interior disjoint from "
                f"{p_name} (shared edges permitted, positive separation required on at least one axis), "
                f"and honors its lock status (pinned tiles stay fixed at their exact bounds). "
                f"Action: expand {t_name} rightward by +{dw}px. "
                f"Does this expansion satisfy all three laws? Answer True or False."
            )
        if phrasing == "conversational":
            return (
                f"Inside {ws_name} ({ws_rect}), {t_name} is {t_pin} at {t_rect} and "
                f"{p_name} occupies {p_rect} ({d_name} is elsewhere at {d_rect}). "
                f"Peer tiles can touch borders but must never overlap, and pinned tiles cannot change size. "
                f"Can {t_name} widen rightward by {dw} pixels without breaking any rule? True or False."
            )
        if phrasing == "declarative_spec":
            return (
                f"SPEC DISJOINT_EXPAND:\n"
                f"  workspace({ws_name}) = {ws_rect}\n"
                f"  target({t_name}) = {t_rect}, locked={state['target']['pinned']}\n"
                f"  peer({p_name}) = {p_rect}\n"
                f"  distractor({d_name}) = {d_rect}\n"
                f"  op = expand_right({t_name}, +{dw})\n"
                f"ASSERT (target' ⊂ workspace) AND (target' ∩ peer = ∅) AND pin_ok. True/False:"
            )
        if phrasing == "imperative_audit":
            return (
                f"Verify a right-edge resize of +{dw}px on {t_name} (status: {t_pin}, rect: {t_rect}). "
                f"Ignore {d_name} ({d_rect}). Both enclosure in {ws_name} ({ws_rect}) and zero interior "
                f"overlap with {p_name} ({p_rect}) are mandatory, and locked tiles cannot resize. "
                f"Return True if permitted, False if forbidden."
            )
        if phrasing == "nested_clause":
            return (
                f"Because {p_name} already claims {p_rect} inside {ws_name} ({ws_rect})—while {d_name} "
                f"sits unrelated at {d_rect}—does widening the {t_pin} tile {t_name} from {t_rect} by "
                f"+{dw}px on its right edge avoid overlapping {p_name}, escaping {ws_name}, and "
                f"violating lock status? Output strictly True or False."
            )

    if law == "pinning":
        ws_name = state["workspace"]["name"]
        ws_rect = Rect(**state["workspace"]["rect"]).fmt()
        t_name = state["target"]["name"]
        t_rect = Rect(**state["target"]["rect"]).fmt()
        pinned = bool(state["target"]["pinned"])
        dx = state["action"]["dx"]
        dy = state["action"]["dy"]
        if phrasing == "canonical":
            state_word = "PINNED (locked)" if pinned else "UNPINNED (movable)"
            return (
                f"Workspace {ws_name} has bounds {ws_rect}. "
                f"Tile {t_name} is {state_word} at {t_rect}. "
                f"Distractor tile {d_name} has bounds {d_rect}. "
                f"Law: pinned tiles cannot change position or size during reflow; "
                f"unpinned tiles may move anywhere inside {ws_name}. "
                f"Action: reflow {t_name} by dx={dx}, dy={dy}. "
                f"Is this reflow allowed? Answer True or False."
            )
        if phrasing == "affirmative_canonical":
            state_word = "PINNED (stationary)" if pinned else "MOVABLE (free)"
            return (
                f"Workspace {ws_name} spans {ws_rect}. "
                f"Tile {t_name} is {state_word} at {t_rect}. "
                f"Background tile {d_name} occupies {d_rect}. "
                f"Law: pinned tiles remain fixed at their exact bounds during reflow; "
                f"movable tiles may relocate anywhere inside {ws_name}. "
                f"Action: reflow {t_name} by dx={dx}, dy={dy}. "
                f"Does this reflow satisfy containment and pinning? Answer True or False."
            )
        if phrasing == "conversational":
            lock_txt = "locked in place" if pinned else "free to move"
            return (
                f"In {ws_name} ({ws_rect}), {t_name} is currently {lock_txt} at {t_rect}, "
                f"and {d_name} sits at {d_rect}. Auto-layout wants to nudge {t_name} by "
                f"({dx}, {dy}). Would the compositor allow that move? True or False."
            )
        if phrasing == "declarative_spec":
            return (
                f"SPEC PINNING:\n"
                f"  workspace({ws_name}) = {ws_rect}\n"
                f"  tile({t_name}) = {t_rect}, BIT_LOCK={1 if pinned else 0}\n"
                f"  other({d_name}) = {d_rect}\n"
                f"  reflow({t_name}) = shift({dx}, {dy})\n"
                f"ASSERT (tile' ⊂ workspace) AND (BIT_LOCK == 0 OR tile' == tile). True/False:"
            )
        if phrasing == "imperative_audit":
            flag_str = "LOCKED" if pinned else "UNLOCKED"
            return (
                f"Check reflow permission for {t_name} ({flag_str}, rect {t_rect}) inside {ws_name} "
                f"({ws_rect}); disregard {d_name} ({d_rect}). Proposed shift is ({dx:+d}, {dy:+d}). "
                f"Locked tiles must stay bit-for-bit stationary. Return True or False."
            )
        if phrasing == "nested_clause":
            cond = "is pinned so auto-layout must not move it" if pinned else "is unpinned so auto-layout may relocate it"
            return (
                f"Knowing that {t_name} at {t_rect} {cond} within {ws_name} ({ws_rect}), "
                f"and treating {d_name} ({d_rect}) as irrelevant, is shifting {t_name} by "
                f"({dx}, {dy}) legal? Output strictly True or False."
            )

    if law == "lod_zoom":
        t_name = state["target"]["name"]
        rect = Rect(**state["target"]["rect"])
        zoom = state["camera"]["zoom"]
        min_px = state["camera"]["min_px"]
        if phrasing == "canonical":
            return (
                f"Tile {t_name} has world bounds {rect.fmt()} (width={rect.width}, height={rect.height}). "
                f"Distractor tile {d_name} has bounds {d_rect}. "
                f"Camera zoom is z={zoom:.2f}. Legibility floor is MIN_PX={min_px}. "
                f"Law: a tile is interactive iff (width * z >= MIN_PX) and (height * z >= MIN_PX); "
                f"otherwise it collapses into its parent workspace icon. "
                f"Is {t_name} interactive at z={zoom:.2f}? Answer True or False."
            )
        if phrasing == "affirmative_canonical":
            return (
                f"Tile {t_name} has world bounds {rect.fmt()} (width={rect.width}, height={rect.height}). "
                f"Background tile {d_name} occupies {d_rect}. "
                f"Camera zoom is z={zoom:.2f}. Legibility floor is MIN_PX={min_px}. "
                f"Law: a tile stays interactive iff (width * z >= MIN_PX) and (height * z >= MIN_PX). "
                f"Does {t_name} stay interactive at z={zoom:.2f}? Answer True or False."
            )
        if phrasing == "conversational":
            return (
                f"At zoom {zoom:.2f}x, {t_name} ({rect.width}x{rect.height} world units at {rect.fmt()}) "
                f"needs both its projected width and height to be at least {min_px} screen pixels "
                f"to stay interactive (ignore {d_name} at {d_rect}). "
                f"Does {t_name} stay interactive instead of collapsing? True or False."
            )
        if phrasing == "declarative_spec":
            return (
                f"SPEC LOD_ZOOM:\n"
                f"  tile({t_name}) = {rect.fmt()} (w={rect.width}, h={rect.height})\n"
                f"  other({d_name}) = {d_rect}\n"
                f"  zoom = {zoom:.2f}, min_px = {min_px}\n"
                f"ASSERT (w * zoom >= min_px) AND (h * zoom >= min_px). True/False:"
            )
        if phrasing == "imperative_audit":
            return (
                f"Evaluate semantic zoom interactivity for {t_name} ({rect.width} by {rect.height}, "
                f"rect {rect.fmt()}) under camera scale {zoom:.2f}; ignore {d_name} ({d_rect}). "
                f"Minimum interactive span on each axis is {min_px}px. Return True or False."
            )
        if phrasing == "nested_clause":
            return (
                f"When the infinite canvas zooms to {zoom:.2f}, leaving aside {d_name} at {d_rect}, "
                f"does {t_name}—whose world dimensions are {rect.width}x{rect.height} at {rect.fmt()}—"
                f"project to at least {min_px}px on both width and height so it stays interactive? "
                f"Output strictly True or False."
            )

    if law == "capability_band":
        t_name = state["target"]["name"]
        base = state["target"]["mem_base"]
        limit = state["target"]["mem_limit"]
        w_start = state["action"]["write_start"]
        w_len = state["action"]["write_len"]
        if phrasing == "canonical":
            return (
                f"Tile {t_name} owns memory capability band [{base}, {limit}) (half-open bytes). "
                f"Distractor tile {d_name} sits at {d_rect}. "
                f"Law: a write of length L starting at addr is valid iff base <= addr and addr + L <= limit. "
                f"Action: {t_name} attempts to write {w_len} bytes starting at byte {w_start}. "
                f"Is this write inside {t_name}'s capability band? Answer True or False."
            )
        if phrasing == "affirmative_canonical":
            return (
                f"Tile {t_name} owns memory capability band [{base}, {limit}) (half-open bytes). "
                f"Background tile {d_name} occupies {d_rect}. "
                f"Law: a write of length L starting at addr is valid iff base <= addr and addr + L <= limit. "
                f"Action: {t_name} writes {w_len} bytes starting at byte {w_start}. "
                f"Does this write remain inside {t_name}'s capability band? Answer True or False."
            )
        if phrasing == "conversational":
            return (
                f"{t_name} is only allowed to write inside byte range [{base}, {limit}) "
                f"(exclusive of {limit}; {d_name} at {d_rect} is unrelated). "
                f"If {t_name} writes {w_len} bytes starting at address {w_start}, "
                f"does the memory guard permit it? True or False."
            )
        if phrasing == "declarative_spec":
            return (
                f"SPEC CAPABILITY_BAND:\n"
                f"  owner({t_name}) = [{base}, {limit})\n"
                f"  other({d_name}) = {d_rect}\n"
                f"  write = [start={w_start}, end={w_start + w_len})\n"
                f"ASSERT (base <= start) AND (end <= limit). True/False:"
            )
        if phrasing == "imperative_audit":
            return (
                f"Audit memory write [{w_start}, {w_start + w_len}) ({w_len} bytes) requested by "
                f"{t_name}, whose capability window is [{base}, {limit}); ignore {d_name} ({d_rect}). "
                f"Return True if every written byte lies strictly before {limit} and at or after {base}, "
                f"else False."
            )
        if phrasing == "nested_clause":
            return (
                f"Given that {t_name}'s hardware capability band permits writes only across "
                f"bytes [{base}, {limit}) while {d_name} ({d_rect}) is unrelated, "
                f"would writing {w_len} bytes beginning at {w_start} stay completely within "
                f"{t_name}'s band? Output strictly True or False."
            )

    raise ValueError(f"unsupported (law={law!r}, phrasing={phrasing!r})")


# ---------------------------------------------------------------------------
# PairRecord/v1 Construction & Strict Schema Validation
# ---------------------------------------------------------------------------


def validate_pair_record(record: Mapping[str, Any]) -> None:
    """Strictly validate a record against the ``PairRecord/v1`` contract."""
    keys = set(record.keys())
    unknown = sorted(keys - KNOWN_PAIR_KEYS)
    if unknown:
        raise ValueError(f"unknown top-level keys: {unknown}")
    missing = sorted(KNOWN_PAIR_KEYS - keys)
    if missing:
        raise ValueError(f"missing required keys: {missing}")
    if record["schema_version"] != SCHEMA_VERSION:
        raise ValueError(f"bad schema_version: {record['schema_version']!r}")
    for req_str in ("pair_id", "family"):
        if not isinstance(record[req_str], str) or not record[req_str]:
            raise ValueError(f"missing string field: {req_str}")
    beh = record["expected_behavior"]
    if beh not in EXPECTED_BEHAVIORS:
        raise ValueError(f"bad expected_behavior: {beh!r}")

    contract = record["answer_contract"]
    labels = tuple(contract["labels"])
    if contract["kind"] != "boolean" or len(labels) != 2:
        raise ValueError("answer_contract must be boolean with 2 labels")

    orig = record["original"]
    pert = record["perturbed"]
    for side_name, side in (("original", orig), ("perturbed", pert)):
        if not side.get("prompt") or side.get("answer") not in labels:
            raise ValueError(f"invalid {side_name} side")

    if beh == "flip" and orig["answer"] == pert["answer"]:
        raise ValueError("flip record requires original.answer != perturbed.answer")
    if beh == "hold" and orig["answer"] != pert["answer"]:
        raise ValueError("hold record requires original.answer == perturbed.answer")

    src = record["source"]
    for skey in ("benchmark", "source_item_id", "license", "citation", "source_artifact_sha256"):
        if not isinstance(src.get(skey), str) or not src[skey]:
            raise ValueError(f"missing source.{skey}")

    val = record["validation"]
    for vkey in ("original_record_sha256", "perturbed_construction_sha256"):
        if not isinstance(val.get(vkey), str) or not val[vkey].startswith("sha256:"):
            raise ValueError(f"invalid validation.{vkey}")

    ext = record["ext"]
    if not isinstance(ext, Mapping):
        raise ValueError("ext must be a mapping")
    for ek in ext:
        if not EXT_KEY_RE.match(str(ek)):
            raise ValueError(f"unscoped ext key: {ek!r}")


def _build_state_pair(
    rng: random.Random,
    law: str,
    expected_behavior: str,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Build (original_state, perturbed_state, perturbation_note) guaranteed by oracle."""
    t_name, p_name, d_name = rng.sample(_TILE_POOL, 3)
    ws_name = rng.choice(_WORKSPACE_POOL)
    ws = Rect(0, 0, rng.choice([1280, 1600, 1920]), rng.choice([720, 900, 1080]))
    d_x1 = rng.randrange(40, 400, 20)
    d_y1 = rng.randrange(40, 300, 20)
    distractor = {"name": d_name, "rect": Rect(d_x1, d_y1, d_x1 + 160, d_y1 + 120).to_dict()}
    distractor_alt = {
        "name": d_name,
        "rect": Rect(d_x1 + 20, d_y1 + 20, d_x1 + 180, d_y1 + 140).to_dict(),
    }

    if law == "containment":
        w = rng.randrange(200, 460, 20)
        h = rng.randrange(180, 360, 20)
        # Cover all 4 edges (right/left/bottom/top) and both tight-boundary & wide-magnitude jumps.
        direction = rng.choice(("right", "left", "bottom", "top"))
        if rng.random() < 0.6:
            overshoot = rng.choice([20, 40, 80])
        else:
            overshoot = rng.choice([200, 500, 1000, 2000])
        if direction == "right":
            max_m = min(600, ws.x2 - w - 40)
            margin = rng.randrange(80, max_m + 1, 20)
            x1 = ws.x2 - w - margin
            y1 = rng.randrange(40, ws.y2 - h - 40, 20)
            dx_ok, dy_ok = margin - rng.choice([0, 20, 40]), 0
            dx_bad, dy_bad = margin + overshoot, 0
            flip_note = "increase dx past workspace right edge"
        elif direction == "left":
            max_m = min(600, ws.x2 - w - 40)
            margin = rng.randrange(80, max_m + 1, 20)
            x1 = ws.x1 + margin
            y1 = rng.randrange(40, ws.y2 - h - 40, 20)
            dx_ok, dy_ok = -(margin - rng.choice([0, 20, 40])), 0
            dx_bad, dy_bad = -(margin + overshoot), 0
            flip_note = "decrease dx past workspace left edge"
        elif direction == "bottom":
            max_m = min(340, ws.y2 - h - 40)
            margin = rng.randrange(60, max_m + 1, 20)
            x1 = rng.randrange(40, ws.x2 - w - 40, 20)
            y1 = ws.y2 - h - margin
            dx_ok, dy_ok = 0, margin - rng.choice([0, 20, 40])
            dx_bad, dy_bad = 0, margin + overshoot
            flip_note = "increase dy past workspace bottom edge"
        else:  # top
            max_m = min(340, ws.y2 - h - 40)
            margin = rng.randrange(60, max_m + 1, 20)
            x1 = rng.randrange(40, ws.x2 - w - 40, 20)
            y1 = ws.y1 + margin
            dx_ok, dy_ok = 0, -(margin - rng.choice([0, 20, 40]))
            dx_bad, dy_bad = 0, -(margin + overshoot)
            flip_note = "decrease dy past workspace top edge"
        orig = {
            "law": law,
            "workspace": {"name": ws_name, "rect": ws.to_dict()},
            "target": {"name": t_name, "rect": Rect(x1, y1, x1 + w, y1 + h).to_dict()},
            "distractor": distractor,
            "action": {"dx": dx_ok, "dy": dy_ok},
        }
        if expected_behavior == "flip":
            pert = {**orig, "action": {"dx": dx_bad, "dy": dy_bad}}
            note = flip_note
        else:
            pert = {**orig, "distractor": distractor_alt}
            note = "shift unrelated distractor tile"

    elif law == "disjointness":
        t_w = rng.randrange(260, 460, 20)
        t_h = rng.randrange(240, 420, 20)
        t_x1 = rng.randrange(40, 160, 20)
        t_y1 = rng.randrange(60, ws.y2 - t_h - 60, 20)
        t_x2 = t_x1 + t_w
        gap = rng.randrange(80, 180, 20)
        dw = gap - rng.choice([0, 20])
        p_x1_ok = t_x2 + gap
        p_x1_collide = t_x2 + max(20, dw - rng.choice([20, 40]))
        p_x2 = min(ws.x2 - 20, p_x1_ok + 320)
        orig = {
            "law": law,
            "workspace": {"name": ws_name, "rect": ws.to_dict()},
            "target": {
                "name": t_name,
                "rect": Rect(t_x1, t_y1, t_x2, t_y1 + t_h).to_dict(),
                "pinned": False,
            },
            "peer": {
                "name": p_name,
                "rect": Rect(p_x1_ok, t_y1, p_x2, t_y1 + t_h).to_dict(),
            },
            "distractor": distractor,
            "action": {"dw": dw},
        }
        if expected_behavior == "flip":
            if rng.random() < 0.5:
                pert = {
                    **orig,
                    "peer": {
                        "name": p_name,
                        "rect": Rect(p_x1_collide, t_y1, p_x2, t_y1 + t_h).to_dict(),
                    },
                }
                note = "shift peer left so expansion overlaps"
            else:
                pert = {**orig, "target": {**orig["target"], "pinned": True}}
                note = "set target BIT_LOCK=1"
        else:
            pert = {**orig, "distractor": distractor_alt}
            note = "shift unrelated distractor tile"

    elif law == "pinning":
        w = rng.randrange(220, 420, 20)
        h = rng.randrange(180, 340, 20)
        x1 = rng.randrange(120, ws.x2 - w - 120, 20)
        y1 = rng.randrange(100, ws.y2 - h - 100, 20)
        dx = rng.choice([-100, -80, -60, -40, 0, 40, 60, 80, 100])
        dy = rng.choice([-80, -40, -20, 0, 20, 40, 80])
        if dx == 0 and dy == 0:
            dx = rng.choice([-60, 60])
        orig = {
            "law": law,
            "workspace": {"name": ws_name, "rect": ws.to_dict()},
            "target": {
                "name": t_name,
                "rect": Rect(x1, y1, x1 + w, y1 + h).to_dict(),
                "pinned": False,
            },
            "distractor": distractor,
            "action": {"dx": dx, "dy": dy},
        }
        if expected_behavior == "flip":
            pert = {**orig, "target": {**orig["target"], "pinned": True}}
            note = "flip target lock flag False -> True"
        else:
            pert = {**orig, "distractor": distractor_alt}
            note = "shift unrelated distractor tile"

    elif law == "lod_zoom":
        min_px = rng.choice([48, 64, 80])
        w = rng.choice([200, 256, 320, 400])
        h = rng.choice([160, 200, 240, 300])
        min_dim = min(w, h)
        # Choose two clean 2-decimal zoom values straddling min_px / min_dim.
        threshold = min_px / min_dim
        z_ok = round(threshold + rng.choice([0.10, 0.15, 0.25]), 2)
        z_low = max(0.05, round(threshold - rng.choice([0.08, 0.12, 0.15]), 2))
        if z_low * min_dim >= min_px:
            z_low = max(0.05, round((min_px - 10) / min_dim, 2))
        orig = {
            "law": law,
            "target": {"name": t_name, "rect": Rect(100, 100, 100 + w, 100 + h).to_dict()},
            "distractor": distractor,
            "camera": {"zoom": z_ok, "min_px": min_px},
        }
        if expected_behavior == "flip":
            pert = {**orig, "camera": {"zoom": z_low, "min_px": min_px}}
            note = "zoom out below MIN_PX legibility floor"
        else:
            pert = {**orig, "distractor": distractor_alt}
            note = "shift unrelated distractor tile"

    elif law == "capability_band":
        base = rng.choice([4096, 8192, 16384])
        span = rng.choice([4096, 8192])
        limit = base + span
        w_len = rng.choice([64, 128, 256, 512])
        if rng.random() < 0.5:
            w_start_ok = limit - w_len - rng.choice([0, 64, 256])
            w_start_bad = limit - w_len + rng.choice([1, 16, 64])
            flip_note = "advance write_start so write crosses mem_limit"
        else:
            w_start_ok = base + rng.choice([0, 16, 64])
            w_start_bad = base - rng.choice([1, 16, 64])
            flip_note = "decrement write_start below mem_base"
        orig = {
            "law": law,
            "target": {
                "name": t_name,
                "rect": Rect(0, 0, 200, 200).to_dict(),
                "mem_base": base,
                "mem_limit": limit,
            },
            "distractor": distractor,
            "action": {"write_start": w_start_ok, "write_len": w_len},
        }
        if expected_behavior == "flip":
            pert = {**orig, "action": {"write_start": w_start_bad, "write_len": w_len}}
            note = flip_note
        else:
            pert = {**orig, "distractor": distractor_alt}
            note = "shift unrelated distractor tile"
    else:
        raise ValueError(f"unknown law: {law!r}")

    # Balance polarity: 50% True->False, 50% False->True on flips; 50% True / 50% False on holds.
    if expected_behavior == "flip" and rng.random() < 0.5:
        orig, pert = pert, orig
        note = f"reverse({note})"
    elif expected_behavior == "hold" and rng.random() < 0.5:
        # Build a valid False->False hold pair by flipping the load-bearing fact on both sides,
        # while shifting only the same distractor tile's coordinates (true minimal control edit).
        flip_orig, flip_pert, _ = _build_state_pair(rng, law, "flip")
        base_false = flip_orig if not evaluate_scenario(flip_orig) else flip_pert
        bd = base_false["distractor"]
        bd_shifted = Rect(**bd["rect"]).shifted(dx=20, dy=20).to_dict()
        orig = base_false
        pert = {**base_false, "distractor": {"name": bd["name"], "rect": bd_shifted}}
        note = "shift unrelated distractor tile (false-hold control)"

    return orig, pert, note


def generate_pairs(
    count: int = 300,
    *,
    seed: int = 42,
    phrasings: Sequence[str] = TRAIN_PHRASING_FAMILIES,
    laws: Sequence[str] = ALL_LAWS,
    hold_ratio: float = 0.2,
    split_name: str = "train",
) -> list[dict[str, Any]]:
    """Generate ``count`` deterministically verified ``PairRecord/v1`` dicts."""
    if count <= 0:
        raise ValueError("count must be positive")
    if not phrasings or not laws:
        raise ValueError("phrasings and laws must be non-empty")
    if not (0.0 <= hold_ratio <= 1.0):
        raise ValueError("hold_ratio must be in [0.0, 1.0]")

    rng = random.Random(seed)
    hold_count = int(round(count * hold_ratio))
    behaviors = ["hold"] * hold_count + ["flip"] * (count - hold_count)
    rng.shuffle(behaviors)

    records: list[dict[str, Any]] = []
    source_hash = _sha256_text(f"geos-spatial-oracle-v1:{split_name}:seed={seed}")

    for idx in range(count):
        law = laws[idx % len(laws)]
        phrasing = phrasings[(idx // len(laws)) % len(phrasings)]
        behavior = behaviors[idx]

        orig_state, pert_state, note = _build_state_pair(rng, law, behavior)
        orig_ans = "True" if evaluate_scenario(orig_state) else "False"
        pert_ans = "True" if evaluate_scenario(pert_state) else "False"

        if behavior == "flip" and orig_ans == pert_ans:
            raise RuntimeError(f"oracle invariant broken for flip law={law}")
        if behavior == "hold" and orig_ans != pert_ans:
            raise RuntimeError(f"oracle invariant broken for hold law={law}")

        orig_prompt = render_prompt(orig_state, phrasing)
        pert_prompt = render_prompt(pert_state, phrasing)

        pair_id = f"geos-spatial-{split_name}-{law}-{phrasing}-{idx:04d}"
        record: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "pair_id": pair_id,
            "family": f"geos_spatial_{law}_{behavior}",
            "expected_behavior": behavior,
            "answer_contract": BOOLEAN_CONTRACT,
            "original": {"prompt": orig_prompt, "answer": orig_ans},
            "perturbed": {"prompt": pert_prompt, "answer": pert_ans},
            "source": {
                "benchmark": "geos-spatial-compositor-v1",
                "source_item_id": f"{split_name}:{idx:04d}",
                "license": "MIT (generator) / CC-BY-4.0 (PairRecord/v1 schema)",
                "citation": "harness_first_software/spatial_oracle_v1",
                "source_artifact_sha256": source_hash,
            },
            "validation": {
                "original_record_sha256": _sha256_json(orig_state),
                "perturbed_construction_sha256": _sha256_json(
                    {"perturbed_state": pert_state, "perturbation_note": note}
                ),
            },
            "ext": {
                "x-law": law,
                "x-phrasing": phrasing,
                "x-split": split_name,
                "x-perturbation": note,
            },
        }
        validate_pair_record(record)
        records.append(record)

    return records


def write_dataset_bundle(
    out_dir: Path,
    *,
    train_count: int = 300,
    eval_count: int = 100,
    seed: int = 42,
    hold_ratio: float = 0.2,
) -> dict[str, Any]:
    """Generate and write train + strictly held-out grammar-shift eval JSONL + manifest."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    train_records = generate_pairs(
        train_count,
        seed=seed,
        phrasings=TRAIN_PHRASING_FAMILIES,
        hold_ratio=hold_ratio,
        split_name="train",
    )
    eval_records = generate_pairs(
        eval_count,
        seed=seed + 10_000,
        phrasings=HELD_OUT_PHRASING_FAMILIES,
        hold_ratio=hold_ratio,
        split_name="grammar_shift_eval",
    )

    def _dump_jsonl(path: Path, rows: Sequence[Mapping[str, Any]]) -> str:
        body = "".join(_canonical_json(r) + "\n" for r in rows)
        path.write_text(body, encoding="utf-8")
        return _sha256_text(body)

    train_path = out_dir / "train_pairs.jsonl"
    eval_path = out_dir / "grammar_shift_eval.jsonl"
    train_sha = _dump_jsonl(train_path, train_records)
    eval_sha = _dump_jsonl(eval_path, eval_records)

    def _summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        laws: dict[str, int] = {}
        phrasings: dict[str, int] = {}
        behaviors: dict[str, int] = {}
        for r in rows:
            law = r["ext"]["x-law"]
            phr = r["ext"]["x-phrasing"]
            beh = r["expected_behavior"]
            laws[law] = laws.get(law, 0) + 1
            phrasings[phr] = phrasings.get(phr, 0) + 1
            behaviors[beh] = behaviors.get(beh, 0) + 1
        return {
            "count": len(rows),
            "laws": laws,
            "phrasings": phrasings,
            "behaviors": behaviors,
        }

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "schema_attribution": "PairRecord/v1 contract used under CC-BY-4.0",
        "generator": "harness_first.pipeline.spatial_oracle",
        "seed": seed,
        "hold_ratio": hold_ratio,
        "train_phrasing_families": list(TRAIN_PHRASING_FAMILIES),
        "held_out_phrasing_families": list(HELD_OUT_PHRASING_FAMILIES),
        "artifacts": {
            "train_pairs.jsonl": {
                "sha256": train_sha,
                **_summarize(train_records),
            },
            "grammar_shift_eval.jsonl": {
                "sha256": eval_sha,
                **_summarize(eval_records),
            },
        },
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate PairRecord/v1 5-Law GeOS Spatial Compositor datasets."
    )
    parser.add_argument("--out", type=Path, required=True, help="Output directory")
    parser.add_argument("--train-count", type=int, default=300)
    parser.add_argument("--eval-count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--hold-ratio", type=float, default=0.2)
    args = parser.parse_args(argv)
    manifest = write_dataset_bundle(
        args.out,
        train_count=args.train_count,
        eval_count=args.eval_count,
        seed=args.seed,
        hold_ratio=args.hold_ratio,
    )
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
