"""Self-diagnosing / self-patching pipeline (Phase-Q pattern).

LLM proposes -> isolated headless pytest judges (3-gate ladder) ->
explicit human Apply gate lands. Composes on top of the frozen Tier-1
core; never mutates live core code in-process.
"""
from .llm import LLMConfig, LLMError, build_bugfix_prompt, complete, resolve_config
from .pipeline import (
    ApplyResult,
    DiffCard,
    PatchPipeline,
    PipelineError,
    Scope,
)
from .proposal import (
    Proposal,
    ProposalFormatError,
    ScanViolation,
    parse_solution,
    scan_test_code,
)
from .receipt import BugReceipt, ReceiptError, make_receipt, redact
from .verifier import GateResult, VerificationError, VerificationResult, WorktreeVerifier

__all__ = [
    "BugReceipt", "ReceiptError", "make_receipt", "redact",
    "Proposal", "ProposalFormatError", "ScanViolation",
    "parse_solution", "scan_test_code",
    "GateResult", "VerificationError", "VerificationResult", "WorktreeVerifier",
    "ApplyResult", "DiffCard", "PatchPipeline", "PipelineError", "Scope",
    "LLMConfig", "LLMError", "build_bugfix_prompt", "complete", "resolve_config",
]
