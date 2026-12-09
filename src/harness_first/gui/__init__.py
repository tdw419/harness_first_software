"""GUI support layer — headless controller + Tk app.

The controller holds ALL the logic (receipt -> LLM -> judge) so it is
testable without a display; the Tk app only wires widgets to it. LLM
calls never run on the Tk mainloop (skill law) — the app runs the
controller in a background thread with a cooperative cancel flag.
"""
from .controller import DiagnosisOutcome, diagnose_from_proposal, diagnose_from_symptom
from .app import HarnessGui, main
from .settings import PRESETS, LLMSettings, SettingsStore

__all__ = [
    "DiagnosisOutcome",
    "diagnose_from_proposal",
    "diagnose_from_symptom",
    "HarnessGui",
    "main",
    "LLMSettings",
    "PRESETS",
    "SettingsStore",
]
