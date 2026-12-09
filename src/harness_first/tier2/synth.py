"""Tool synthesizer (Tier 2) — model-agnostic extension creation.

Per HarnessDev/HER-Bench, self-evolved harnesses overfit and co-adapt;
so this module does NOT talk to any model. `generator` is any callable
that turns a ToolSpec into source code — an LLM wrapper, a template, a
human. Whatever it returns passes through the same hygiene + egress gates
before it can ever run.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol

from .registry import Extension, ExtensionRegistry


class ToolSpec:
    def __init__(self, name: str, description: str, body: str):
        self.name = name
        self.description = description
        self.body = body


Generator = Callable[[ToolSpec], str]

_TEMPLATE = '''"""{description}

Synthesized by the two-tier harness. Runs only inside the Tier-2 sandbox;
all host access goes through ctx capability invocations (default deny).
"""


def run(ctx, arg):
{body}
'''


def template_generator(spec: ToolSpec) -> str:
    body = "\n".join("    " + ln for ln in spec.body.splitlines()) or "    pass"
    return _TEMPLATE.format(description=spec.description, body=body)


class ToolSynthesizer:
    def __init__(self, registry: ExtensionRegistry):
        self.registry = registry

    def synthesize(
        self,
        spec: ToolSpec,
        generator: Generator | None = None,
        meta: dict | None = None,
    ) -> Extension:
        gen = generator or template_generator
        code = gen(spec)
        return self.registry.stage(
            spec.name, code, meta={"description": spec.description, **(meta or {})}
        )
