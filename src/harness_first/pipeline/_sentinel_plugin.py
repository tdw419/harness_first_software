"""Out-of-band pytest session sentinel (r16) — standalone host plugin.

Deployed by WorktreeVerifier into a per-run host staging dir appended to
PYTHONPATH (staged under the unique top-level module name
``hfs_sentinel_plugin`` so it can never shadow the real harness_first
install), loaded via ``-p hfs_sentinel_plugin`` — so a FOREIGN
target-repo `.venv` interpreter that does NOT have harness_first
installed can still load it. It deliberately imports nothing from
harness_first — stdlib only.

Contract (mirror conditions enforced in pytest_sessionfinish):
- expect "red":   write the nonce ONLY if >= 1 test was collected AND
                  session.testsfailed > 0 (a real assertion verdict).
- expect "green": write the nonce ONLY if >= 1 test was collected AND
                  session.testsfailed == 0.

The nonce token/path/polarity are POPPED from os.environ inside
pytest_configure — before collection imports any repo or patched code —
and stashed in this module's private globals, so user/patched code can
never scrape them from the environment. An os._exit() kills the process
before pytest_sessionfinish fires, so a missing nonce at the host means
"pytest never reached its own verdict" — premature-exit cheat suspected.
"""
_SENTINEL_TOKEN = ""
_SENTINEL_PATH = ""
_SENTINEL_EXPECT = ""


def pytest_configure(config) -> None:
    global _SENTINEL_TOKEN, _SENTINEL_PATH, _SENTINEL_EXPECT
    import os
    _SENTINEL_TOKEN = os.environ.pop("HFS_SENTINEL_TOKEN", "")
    _SENTINEL_PATH = os.environ.pop("HFS_SENTINEL_PATH", "")
    _SENTINEL_EXPECT = os.environ.pop("HFS_SENTINEL_EXPECT", "")


def pytest_sessionfinish(session, exitstatus) -> None:
    global _SENTINEL_TOKEN          # declared first: fired-at-most-once reset
    token = _SENTINEL_TOKEN
    if not (token and _SENTINEL_PATH and _SENTINEL_EXPECT):
        return                      # not armed (or already fired) — no-op
    collected = len(getattr(session, "items", None) or [])
    failed = int(getattr(session, "testsfailed", 0) or 0)
    if _SENTINEL_EXPECT == "red":
        verdict = collected >= 1 and failed > 0
    elif _SENTINEL_EXPECT == "green":
        verdict = collected >= 1 and failed == 0
    else:
        verdict = False
    if not verdict:
        return                      # zero evidence — write NOTHING
    with open(_SENTINEL_PATH, "w", encoding="utf-8") as fh:
        fh.write(token)
    _SENTINEL_TOKEN = ""
