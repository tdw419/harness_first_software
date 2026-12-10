"""Knowledge (RAG) tab backend — read-only access to a local RAG DB.

Laws (baked in, per review):
- the GUI NEVER writes: SQLite is opened strictly ``file:...?mode=ro``
  with a short lock timeout, so browsing cannot contend with WAL
  writers or mutate the knowledge base.
- prior art attached to Diagnose is scrubbed (receipt redaction),
  fenced as untrusted, capped, and headed by the prior-art law:
  "RAG supplies PRIOR ART, never VERDICTS — tests decide."
- semantic search shells out to the RAG repo's own ``query.py --json``
  via shlex.split'd argv (never a shell), keeps stdout/stderr separate
  (torch warnings never corrupt json), supports cooperative cancel and
  a CPU-only toggle so queries never collide with GPU workloads.
"""
from __future__ import annotations

import json
import os
import shlex
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..pipeline.receipt import scrub_text
from ..tier2.hygiene import fence_untrusted

RAG_ENV = "HFS_RAG_PATH"
ATTACH_CAP = 12_000
PRIOR_ART_HEADER = (
    "RAG supplies PRIOR ART, never VERDICTS — a retrieval hit tells you "
    "what was designed or believed before; it never substitutes for "
    "measuring. Sources inform, measurements (the tests) decide."
)


class RagError(RuntimeError):
    pass


@dataclass
class RagConfig:
    db_path: str = ""
    query_cmd: str = ""
    update_cmd: str = ""
    cpu_only: bool = False

    def expanded_db(self) -> Path:
        return Path(os.path.expanduser(self.db_path))

    def to_dict(self) -> dict:
        return {"db_path": self.db_path, "query_cmd": self.query_cmd,
                "update_cmd": self.update_cmd, "cpu_only": self.cpu_only}


def default_config_path() -> Path:
    env = os.environ.get(RAG_ENV)
    if env:
        return Path(env)
    return Path.home() / ".config" / "harness_first" / "rag.json"


class RagConfigStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_config_path()
        self.config = RagConfig()

    def load(self) -> RagConfig:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.config = RagConfig()
            return self.config
        if not isinstance(raw, dict):
            raw = {}
        self.config = RagConfig(
            db_path=str(raw.get("db_path", "")).strip(),
            query_cmd=str(raw.get("query_cmd", "")).strip(),
            update_cmd=str(raw.get("update_cmd", "")).strip(),
            cpu_only=bool(raw.get("cpu_only", False)),
        )
        return self.config

    def save(self, config: RagConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(config.to_dict(), indent=2), encoding="utf-8")
        os.chmod(self.path, 0o600)
        self.config = config


def connect_ro(db_path: str | Path) -> sqlite3.Connection:
    """Read-only SQLite handle: the GUI never writes or locks out writers."""
    p = Path(os.path.expanduser(str(db_path)))
    if not p.exists():
        raise RagError(f"RAG db not found: {p}")
    try:
        return sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error as exc:
        raise RagError(f"cannot open RAG db read-only: {exc}") from exc


def status(db_path: str | Path) -> dict:
    """Doc counts by domain and maturity plus curated-fact count."""
    conn = connect_ro(db_path)
    try:
        domains = dict(conn.execute(
            "SELECT domain, COUNT(*) FROM knowledge_vectors "
            "GROUP BY domain ORDER BY domain").fetchall())
        maturities = dict(conn.execute(
            "SELECT maturity, COUNT(*) FROM knowledge_vectors "
            "GROUP BY maturity ORDER BY maturity").fetchall())
        total = sum(domains.values())
        facts = conn.execute(
            "SELECT COUNT(*) FROM curated_facts").fetchone()[0]
    except sqlite3.Error as exc:
        raise RagError(f"RAG db read failed: {exc}") from exc
    finally:
        conn.close()
    return {"total": total, "domains": domains,
            "maturities": maturities, "curated_facts": facts}


def curated_facts(db_path: str | Path, limit: int = 50) -> list[dict]:
    conn = connect_ro(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, category, subject, statement, importance, maturity "
            "FROM curated_facts ORDER BY importance DESC "
            "LIMIT ?", (max(1, int(limit)),)).fetchall()
    except sqlite3.Error as exc:
        raise RagError(f"RAG db read failed: {exc}") from exc
    finally:
        conn.close()
    return [dict(r) for r in rows]


def search(query_cmd: str, query: str, *, domain: str = "",
           maturity: str = "", limit: int = 5, cpu_only: bool = False,
           cancel=None, timeout_s: float = 180.0) -> list[dict]:
    """Run ``query.py --json`` as plain argv (never a shell). stdout and
    stderr are captured separately — import/torch warnings land on
    stderr and never corrupt the JSON. ``cancel`` is a cooperative
    threading.Event checked while waiting; on cancel the child is killed.
    Output goes to temp FILES, not pipes — a chatty query.py filling a
    pipe buffer (>64 KB) would otherwise deadlock the poll loop. The
    timeout_s deadline is enforced whether or not cancel is provided."""
    if not query_cmd.strip():
        raise RagError("no query command configured")
    if not query.strip():
        raise RagError("empty query")
    argv = shlex.split(query_cmd)          # split BEFORE substitution
    argv += ["--json", "--limit", str(max(1, int(limit)))]
    if domain.strip():
        argv += ["--domain", domain.strip()]
    if maturity.strip():
        argv += ["--maturity", maturity.strip()]
    # query LAST, after -- — argparse can never misread a leading-dash
    # query like "-p flag broken" as a flag
    argv += ["--", query]
    env = dict(os.environ)
    if cpu_only:
        env["CUDA_VISIBLE_DEVICES"] = ""
    with tempfile.TemporaryFile() as out_f, \
         tempfile.TemporaryFile() as err_f:
        try:
            proc = subprocess.Popen(
                argv, stdout=out_f, stderr=err_f,
                env=env, stdin=subprocess.DEVNULL)
        except OSError as exc:
            raise RagError(f"query command failed to start: {exc}") from exc
        deadline = time.monotonic() + timeout_s
        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    raise RagError("search cancelled")
                if time.monotonic() > deadline:
                    proc.kill()
                    raise RagError(
                        f"query timed out after {timeout_s:.0f}s")
                time.sleep(0.1)
        finally:
            if proc.poll() is None:
                proc.kill()
        out_f.seek(0)
        raw = out_f.read()
        err_f.seek(0)
        err = err_f.read().decode("utf-8", "replace").strip()
    if rc != 0:
        raise RagError(f"query exited rc={rc}: {err[-300:]}")
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise RagError(
            "query output was not valid JSON (stdout/stderr crossed?)"
        ) from exc
    if not isinstance(data, list):
        raise RagError("query JSON was not a result list")
    return data


def format_prior_art(docs: list[dict], *, cap: int = ATTACH_CAP) -> str:
    """Scrub → fence → header → cap. The exact payload Attach-to-Diagnose
    injects: redacted content, untrusted fences, prior-art law on top,
    hard 12k cap inside PROMPT_CAP."""
    if not docs:
        return ""
    blocks: list[str] = [f"[{PRIOR_ART_HEADER}]", ""]
    budget = cap - len("\n".join(blocks)) - 200
    used = 0
    kept = 0
    for i, doc in enumerate(docs, 1):
        concept = scrub_text(str(doc.get(
            "concept", doc.get("file", doc.get("subject", "")))))
        content = scrub_text(str(
            doc.get("preview", doc.get("content", doc.get("statement", "")))))
        source = scrub_text(str(doc.get("source", doc.get("source_uri", ""))))
        maturity = str(doc.get("maturity", ""))
        body = concept
        if content:
            body = f"{concept}\n{content}" if concept else content
        if source:
            body += f"\nsource: {source}"
        if maturity:
            body += f" (maturity: {maturity})"
        fenced = fence_untrusted(body, f"prior-art-{i}")
        if used + len(fenced) > budget:
            blocks.append(f"[… truncated: attachment cap {cap} chars, "
                          f"showing {kept}/{len(docs)} docs]")
            break
        blocks.append(fenced)
        blocks.append("")
        used += len(fenced) + 1
        kept += 1
    text = "\n".join(blocks).rstrip()
    return text[:cap]
