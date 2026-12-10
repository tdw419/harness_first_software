"""Knowledge (RAG) tab backend: read-only db access, argv-clean search,
scrubbed/fenced/capped prior art.

Laws under test (per review guardrails):
1. SQLite strictly mode=ro, short timeout — never writes, never blocks
   WAL writers.
2. Attach = receipt-scrub + fence_untrusted + prior-art header + 12k cap.
3. query.py runs as shlex.split'd argv (never a shell), stdout/stderr
   kept separate, cooperative cancel kills the child.
"""
import json
import os
import sqlite3
import stat
import sys
import threading
import time

import pytest

from harness_first.gui.rag import (
    ATTACH_CAP,
    PRIOR_ART_HEADER,
    RagConfig,
    RagConfigStore,
    RagError,
    connect_ro,
    curated_facts,
    format_prior_art,
    search,
    status,
)


# -- config store ---------------------------------------------------------------

def test_rag_config_round_trip_and_0600(tmp_path):
    path = tmp_path / "rag.json"
    store = RagConfigStore(path)
    store.save(RagConfig(db_path="~/zion/rag/rag.db",
                         query_cmd="/usr/bin/python3.12 q.py",
                         update_cmd="", cpu_only=True))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    loaded = RagConfigStore(path)
    cfg = loaded.load()
    assert cfg.db_path == "~/zion/rag/rag.db"
    assert cfg.cpu_only is True


def test_rag_config_missing_or_malformed_file_yields_defaults(tmp_path):
    assert RagConfigStore(tmp_path / "absent.json").load() == RagConfig()
    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2, 3]")
    assert RagConfigStore(bad).load() == RagConfig()


# -- read-only sqlite -------------------------------------------------------

@pytest.fixture
def rag_db(tmp_path):
    path = tmp_path / "rag.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE knowledge_vectors (id INTEGER PRIMARY KEY, domain TEXT,"
        " concept TEXT, explanation TEXT, maturity TEXT, quality_score REAL)")
    conn.execute(
        "CREATE TABLE curated_facts (id INTEGER PRIMARY KEY, category TEXT,"
        " subject TEXT, statement TEXT, importance REAL, maturity TEXT)")
    conn.executemany(
        "INSERT INTO knowledge_vectors (domain, concept, explanation,"
        " maturity, quality_score) VALUES (?, ?, ?, ?, ?)",
        [("research_library", "GPU boot", "how the GPU boots", "core", 0.9),
         ("factory_receipts", "rcu stall", "receipt of a stall", "draft", 0.4)])
    conn.commit()
    conn.close()
    return path


def test_connect_ro_is_read_only(rag_db):
    conn = connect_ro(rag_db)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO knowledge_vectors (domain) VALUES ('x')")
    conn.close()


def test_connect_ro_missing_db_raises(tmp_path):
    with pytest.raises(RagError, match="not found"):
        connect_ro(tmp_path / "absent.db")


def test_status_counts_domains_and_maturities(rag_db):
    info = status(rag_db)
    assert info["total"] == 2
    assert info["domains"] == {"factory_receipts": 1, "research_library": 1}
    assert info["maturities"] == {"core": 1, "draft": 1}
    assert info["curated_facts"] == 0


def test_curated_facts_returns_rows(rag_db):
    conn = sqlite3.connect(rag_db)
    conn.execute(
        "INSERT INTO curated_facts (category, subject, statement, importance,"
        " maturity) VALUES ('rule', 'gates', 'tests decide', 0.99, 'core')")
    conn.commit()
    conn.close()
    facts = curated_facts(rag_db)
    assert facts[0]["subject"] == "gates"
    assert facts[0]["statement"] == "tests decide"


# -- search subprocess ----------------------------------------------------------

def _fake_query(tmp_path, body: str, shebang: str | None = None) -> str:
    script = tmp_path / "fake_query.py"
    script.write_text((shebang or f"#!{sys.executable}") + "\n" + body)
    return f"{sys.executable} {script}"


def test_search_parses_json_and_ignores_stderr_noise(tmp_path):
    body = (
        "import sys, json\n"
        "print('torch warning noise', file=sys.stderr)\n"
        "print(json.dumps([{'concept': 'GPU boot', 'preview': 'how boots',"
        " 'similarity': 0.91, 'maturity': 'core'}]))\n"
    )
    docs = search(_fake_query(tmp_path, body), "gpu boot process")
    assert len(docs) == 1
    assert docs[0]["concept"] == "GPU boot"
    assert docs[0]["similarity"] == 0.91


def test_search_appends_flags_as_separate_argv(tmp_path):
    body = (
        "import sys, json\n"
        "print(json.dumps(sys.argv[1:]))\n"
    )
    argv = search(_fake_query(tmp_path, body), "my query with spaces",
                  domain="research_library", maturity="core", limit=3)
    # flags appended as separate argv items; query LAST, after --
    assert argv[0] == "--json"
    assert argv[1:3] == ["--limit", "3"]
    assert argv[3:5] == ["--domain", "research_library"]
    assert argv[5:7] == ["--maturity", "core"]
    assert argv[7] == "--"
    assert argv[8] == "my query with spaces"


def test_search_leading_dash_query_not_parsed_as_flag(tmp_path):
    body = (
        "import sys, json\n"
        "print(json.dumps(sys.argv[1:]))\n"
    )
    argv = search(_fake_query(tmp_path, body), "-p flag broken")
    assert argv[-1] == "-p flag broken"
    assert "-p" not in argv[:-1]


def test_search_never_spawns_a_shell(tmp_path):
    marker = tmp_path / "pwned"
    body = "import sys, json\nprint(json.dumps([]))\n"
    search(_fake_query(tmp_path, body), f"$(touch {marker})")
    assert not marker.exists()


def test_search_cpu_only_sets_cuda_env(tmp_path):
    body = (
        "import os, sys, json\n"
        "print(json.dumps([{'cuda': os.environ.get('CUDA_VISIBLE_DEVICES',"
        " None)}]))\n"
    )
    docs = search(_fake_query(tmp_path, body), "env probe", cpu_only=True)
    assert docs[0]["cuda"] == ""


def test_search_nonzero_rc_surfaces_stderr_tail(tmp_path):
    body = ("import sys\n"
            "print('CUDA out of memory', file=sys.stderr)\n"
            "sys.exit(1)\n")
    with pytest.raises(RagError, match="CUDA out of memory"):
        search(_fake_query(tmp_path, body), "q")


def test_search_non_json_stdout_is_an_error(tmp_path):
    body = "print('hello')\n"
    with pytest.raises(RagError, match="not valid JSON"):
        search(_fake_query(tmp_path, body), "q")


def test_search_cooperative_cancel_kills_child(tmp_path):
    body = "import time\ntime.sleep(5)\n"
    cmd = _fake_query(tmp_path, body)
    cancel = threading.Event()
    result: list = []

    def run():
        try:
            search(cmd, "slow query", cancel=cancel)
            result.append("finished")
        except RagError as exc:
            result.append(str(exc))

    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.5)
    cancel.set()
    t.join(timeout=5)
    assert result == ["search cancelled"]


def test_search_empty_inputs_rejected(tmp_path):
    with pytest.raises(RagError, match="no query command"):
        search("", "q")
    with pytest.raises(RagError, match="empty query"):
        search(_fake_query(tmp_path, "print(1)"), "   ")


def test_search_large_output_cannot_deadlock(tmp_path):
    # >64 KB of stdout with a cancel event provided — PIPE buffers would
    # deadlock the poll loop; temp files must not
    body = (
        "import sys, json\n"
        "print(json.dumps([{'file': 'big.txt', 'content': 'x' * 200000,"
        " 'similarity': 0.5}]))\n"
    )
    docs = search(_fake_query(tmp_path, body), "big output",
                  cancel=threading.Event())
    assert len(docs) == 1
    assert len(docs[0]["content"]) == 200000


def test_search_timeout_enforced_even_with_cancel_event(tmp_path):
    body = "import time\ntime.sleep(10)\n"
    with pytest.raises(RagError, match="timed out after 1s"):
        search(_fake_query(tmp_path, body), "hung query",
               cancel=threading.Event(), timeout_s=1.0)


# -- prior art formatting --------------------------------------------------------

def test_format_prior_art_headers_fences_and_scrubs():
    docs = [{"concept": "GPU boot",
             "content": "Authorization: Bearer secrettoken99",
             "source": "file:///home/jericho/zion/x.md",
             "maturity": "core"}]
    art = format_prior_art(docs)
    assert PRIOR_ART_HEADER in art
    assert "<<<UNTRUSTED" in art or "<<< END UNTRUSTED" in art or \
        "prior-art-1" in art
    assert "secrettoken99" not in art
    assert "Bearer [REDACTED]" in art
    assert "/home/jericho" not in art


def test_format_prior_art_caps_at_attach_cap():
    docs = [{"concept": f"doc {i}", "content": "x" * 2000}
            for i in range(20)]
    art = format_prior_art(docs, cap=ATTACH_CAP)
    assert len(art) <= ATTACH_CAP
    assert "truncated" in art


def test_format_prior_art_empty_docs_is_empty():
    assert format_prior_art([]) == ""
