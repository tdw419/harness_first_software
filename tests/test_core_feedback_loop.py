import pytest

from harness_first import EventLog, Harness, Task, Verdict


def _verifier_with(total_checks, pass_on_attempt):
    """Checks pass incrementally; all pass only on the Nth verification."""
    state = {"attempt": 0}

    def verifier(task, output):
        state["attempt"] += 1
        if state["attempt"] >= pass_on_attempt:
            passed = total_checks
        else:
            passed = state["attempt"]
        failures = [f"check_{i}" for i in range(passed, total_checks)]
        return Verdict(ok=passed == total_checks, passed=passed, total=total_checks,
                       failures=failures)

    return verifier


def test_first_attempt_success_single_pass():
    log = EventLog()
    executor_calls = []

    def executor(task, feedback):
        executor_calls.append(feedback)
        return "done"

    verdict = Verdict(ok=True, passed=3, total=3)
    h = Harness(executor, lambda t, o: verdict, log=log)
    outcome = h.run(Task(id="t1", description="simple"))

    assert outcome.ok and outcome.attempts == 1 and outcome.output == "done"
    assert executor_calls == [None]  # no feedback on first attempt


def test_retry_feedback_contains_pass_fail_counts():
    """Databricks finding baked in: 'passed X/Y checks' is the retry signal."""
    log = EventLog()
    feedbacks = []

    def executor(task, feedback):
        feedbacks.append(feedback)
        return f"output-{len(feedbacks)}"

    h = Harness(executor, _verifier_with(total_checks=4, pass_on_attempt=3), log=log)
    outcome = h.run(Task(id="t2", description="retry", max_attempts=5))

    assert outcome.ok and outcome.attempts == 3
    assert feedbacks[0] is None
    assert "passed 1/4 checks" in feedbacks[1]
    assert "failed" in feedbacks[1]
    assert "passed 2/4 checks" in feedbacks[2]
    assert outcome.verdicts[-1].ok


def test_budget_exhaustion_reports_failure():
    def executor(task, feedback):
        return "nope"

    always_fail = Verdict(ok=False, passed=0, total=2, failures=["a", "b"])
    h = Harness(executor, lambda t, o: always_fail)
    outcome = h.run(Task(id="t3", description="hopeless", max_attempts=3))

    assert not outcome.ok and outcome.attempts == 3
    assert len(outcome.verdicts) == 3


def test_event_trace_is_complete_and_ordered():
    log = EventLog()
    h = Harness(lambda t, f: "x", _verifier_with(2, 1), log=log)
    h.run(Task(id="t4", description="trace", max_attempts=2))

    types = [e.type for e in log.events()]
    assert types == ["task.start", "attempt.start", "attempt.verdict", "task.final"]
    seqs = [e.seq for e in log]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    final = log.events("task.final")[0].payload
    assert final["ok"] is True and final["attempts"] == 1


def test_eventlog_jsonl_sink(tmp_path):
    path = tmp_path / "trace.jsonl"
    log = EventLog(path=path)
    log.emit("a", x=1)
    log.emit("b", y="two")

    import json
    lines = path.read_text().strip().splitlines()
    assert [json.loads(l)["type"] for l in lines] == ["a", "b"]
    assert json.loads(lines[1])["y"] == "two"


def test_p1_5_task_final_emitted_when_executor_raises():
    log = EventLog()

    def failing_executor(task, feedback):
        raise RuntimeError("llm down")

    h = Harness(failing_executor, lambda t, o: Verdict(ok=True, passed=1, total=1), log=log)
    with pytest.raises(RuntimeError, match="llm down"):
        h.run(Task(id="t-err", description="boom", max_attempts=2))
    finals = log.events("task.final")
    assert len(finals) == 1
    assert finals[0].payload["ok"] is False
    assert "llm down" in finals[0].payload.get("error", "")
