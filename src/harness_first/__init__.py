"""harness_first — two-tier agentic harness.

Tier 1 (tier1.*): frozen, human-engineered, model-agnostic core —
execution-feedback task loop, capability broker, structured event log.

Tier 2 (tier2.*): live extension layer — tool synthesis, hygiene/egress
scanning, explicit activation, reversible journal, subprocess sandbox.
"""
from .tier1.capabilities import Capability, CapabilityBroker, CapabilityDenied
from .tier1.core import Harness, Task, TaskOutcome, Verdict
from .tier1.events import Event, EventLog
from .tier2.hygiene import (
    EgressViolation,
    HygieneReport,
    fence_untrusted,
    scan_extension_source,
    scan_text,
)
from .tier2.journal import Journal, JournalEntry
from .tier2.registry import Extension, ExtensionError, ExtensionRegistry, ExtensionStatus
from .tier2.sandbox import IsolationLevel, SandboxResult, SubprocessSandbox
from .tier2.synth import ToolSpec, ToolSynthesizer, template_generator

__version__ = "0.1.0"

__all__ = [
    "Capability", "CapabilityBroker", "CapabilityDenied",
    "Harness", "Task", "TaskOutcome", "Verdict",
    "Event", "EventLog",
    "EgressViolation", "HygieneReport", "fence_untrusted",
    "scan_extension_source", "scan_text",
    "Journal", "JournalEntry",
    "Extension", "ExtensionError", "ExtensionRegistry", "ExtensionStatus",
    "IsolationLevel", "SandboxResult", "SubprocessSandbox",
    "ToolSpec", "ToolSynthesizer", "template_generator",
]
