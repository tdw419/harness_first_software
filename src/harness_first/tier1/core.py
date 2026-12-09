"""Execution-feedback task loop (Tier 1 core).

The frozen, model-agnostic heart of the harness. Research finding baked in
here: iterative execution feedback ("passed X/Y checks") measurably beats
one-shot generation, so the loop feeds structured pass/fail counts back to
the executor on every retry. The executor is ANY callable — typically
LLM-backed — supplied by the caller; this module contains zero
model-specific logic (per HarnessDev's model-harness co-adaptation finding,
the core must never couple to one model's quirks).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .capabilities import CapabilityBroker
from .events import EventLog

Executor = Callable[[Any, str | None], Any]
# Verifier: (task, output) -> Verdict


@dataclass(frozen=True)
class Verdict:
    ok: bool
    passed: int
    total: int
    failures: list[str] = field(default_factory=list)

    def feedback(self) -> str:
        if self.ok:
            return f"all {self.total} checks passed"
        return (
            f"passed {self.passed}/{self.total} checks; "
            f"failed: {'; '.join(self.failures)}"
        )


@dataclass(frozen=True)
class Task:
    id: str
    description: str
    input: Any = None
    max_attempts: int = 5


@dataclass
class TaskOutcome:
    task_id: str
    ok: bool
    attempts: int
    output: Any = None
    verdicts: list[Verdict] = field(default_factory=list)
    feedback_last: str | None = None


class Harness:
    def __init__(
        self,
        executor: Executor,
        verifier: Callable[[Any, Any], Verdict],
        broker: CapabilityBroker | None = None,
        log: EventLog | None = None,
    ):
        self.executor = executor
        self.verifier = verifier
        # NB: identity checks, not `or` — EventLog/CapabilityBroker define
        # __len__/truthiness and an EMPTY log is falsy, so `log or EventLog()`
        # would silently discard the caller's log and break the audit trail.
        self.log = log if log is not None else EventLog()
        self.broker = broker if broker is not None else CapabilityBroker(log=self.log)

    def run(self, task: Task) -> TaskOutcome:
        outcome = TaskOutcome(task_id=task.id, ok=False, attempts=0)
        feedback: str | None = None
        self.log.emit("task.start", task_id=task.id, description=task.description)
        error: str | None = None
        try:
            for attempt in range(1, task.max_attempts + 1):
                outcome.attempts = attempt
                self.log.emit("attempt.start", task_id=task.id, attempt=attempt)
                output = self.executor(task, feedback)
                verdict = self.verifier(task, output)
                outcome.verdicts.append(verdict)
                self.log.emit(
                    "attempt.verdict",
                    task_id=task.id,
                    attempt=attempt,
                    ok=verdict.ok,
                    passed=verdict.passed,
                    total=verdict.total,
                )
                if verdict.ok:
                    outcome.ok = True
                    outcome.output = output
                    outcome.feedback_last = verdict.feedback()
                    break
                feedback = verdict.feedback()
                outcome.output = output
            outcome.feedback_last = feedback if not outcome.ok else outcome.feedback_last
            return outcome
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            final_payload: dict[str, Any] = {
                "task_id": task.id,
                "ok": outcome.ok,
                "attempts": outcome.attempts,
            }
            if error is not None:
                final_payload["error"] = error
            self.log.emit("task.final", **final_payload)
