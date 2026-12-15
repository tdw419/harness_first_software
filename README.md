# harness_first — Two-Tier Agentic Harness

A two-tier agent harness implementing the architecture lessons from
`docs/Two-Tier Agentic Harness Architecture.md` and the Phase-Q
self-patching pattern in
`docs/2026-12-09-self-diagnosing-self-patching-software.md`
(malleable software, execution feedback, sandboxed live extensibility,
prompt-injection containment).

```
                +---------------------------------------------+
                |  TIER 1 — frozen core (human-engineered)    |
                |  model-agnostic: zero LLM-specific logic    |
                |                                             |
   task ------->|  Harness.run(task)                          |
                |    loop: executor(task, feedback)           |
                |      -> Verifier -> Verdict(passed X/Y)     |
                |      -> feedback = "passed X/Y checks;      |
                |             failed: [...]"   (retry signal) |
                |                                             |
                |  CapabilityBroker  EventLog (JSONL audit)   |
                +------------------|--------------------------+
                                   | capability tokens ONLY
                                   | (default deny across the
                                   |  process boundary)
                +------------------|--------------------------+
                |  TIER 2 — live extension layer             |
                |                                            |
   agent ------>| ToolSynthesizer -> hygiene + egress scan   |
                |   -> stage (sha256 pinned, INERT)          |
                |   -> activate (explicit GO, journaled)     |
                |   -> invoke -> SubprocessSandbox           |
                |        rlimits + timeout-kill +            |
                |        broker-mediated host calls          |
                |                                            |
                | Journal (undo/revert) — reversible state   |
                +--------------------------------------------+
```

## The five research findings baked into the design

1. **Execution feedback > one-shot** (Databricks: +8-23% solve rate by
   attempt 5). `Harness.run` feeds structured `"passed X/Y checks; failed:
   [...]"` back to the executor on every retry. See
   `tests/test_core_feedback_loop.py`.
2. **Model-agnostic core** (HarnessDev: model-harness co-adaptation makes
   self-edited harnesss non-transferable). Tier 1 never mentions a model;
   the executor is any callable. Swap models freely.
3. **Capability-scoped sandboxing, not ambient authority** (OWASP LLM01
   containment layer 1). Tier-2 code has NO host access except
   `ctx.invoke(token, method, **params)` over a socketpair; the broker
   checks token liveness, method coverage, scope (e.g. fs paths under the
   scratch root), rate limit, TTL. Denials are audited events.
4. **Explicit activation + reversible state** (containment layer 4).
   Staged extensions are inert. `activate()` requires explicit GO and
   re-verifies the sha256 pin. Every activation is journaled with undo.
5. **Input and artifact hygiene** (containment layer 3). Zero-width / bidi
   control chars are stripped with report; homoglyphs flagged;
   `fence_untrusted()` demarcates external data; `scan_extension_source()`
   statically rejects ambient-authority constructs (subprocess, socket,
   urllib, pickle, eval/exec, os/sys, open/Path...) BEFORE disk write.

## Isolation boundary — honest statement

`SubprocessSandbox` probes an isolation ladder and reports what it
ACHIEVED in every result (`SandboxResult.isolation`):

| level             | mechanism                                            |
|-------------------|------------------------------------------------------|
| `landlock_fs_tcp` | kernel Landlock: fs rw/ro allowlists + tcp connect/bind deny (+ scopes, ABI >= 6); on x86_64 a seccomp-BPF filter additionally denies udp/raw/mptcp (r18) |
| `bwrap`           | full namespace confinement (bubblewrap)              |
| `unshare_net`     | user + network namespace confinement                 |
| `plain`           | stripped env + rlimits + timeout-kill + capability-only API |

Measured on this host (2026-12-10, r4b): `landlock_fs_tcp` in `full`
mode. Landlock enforcement is **live-probed, never assumed**: before
advertising the level, a child shim (`common/_landlock_exec.py`) runs
`/bin/true` under `PR_SET_NO_NEW_PRIVS` + `landlock_restrict_self` and
only a successful enforcement run promotes the ladder. What the kernel
accepted is reported verbatim in every proof card:

```
net_isolation: landlock_fs_tcp (full fs rw/ro allowlists + tcp
connect/bind denied)
```

That honesty is a law, not a disclaimer. r4 initially misread a shim
struct-packing bug as a kernel limitation and degraded to a
`read_only` tier; r4b fixed the packed
`landlock_path_beneath_attr` (`<Qi`), the `VERSION` (not `ERRATA`)
probe flag, the ABI-gated `landlock_ruleset_attr` sizing (fs + net +
scopes compose in one ruleset), and the `full` tier's net handling —
so `full` now enforces writes, TCP denial, and scopes on mainline
kernels. `landlock_add_rule` needs no particular fd slots; the
`read_only` fallback tier remains only as an honest escape hatch for
exotic kernels (its proof cards still say `writes NOT confined`).
TCP blocking needs zero rules: handled `BIND_TCP|CONNECT_TCP` with an
empty net ruleset denies connect() at the kernel level. The verifier
gates run under this tier with read-only `/`, read-write only the
throwaway worktree + temp HOME (+ X11 socket when display passthrough
is on).

### Egress proxy + NET_PORT allowlist (r17, opt-in Tier 2 / Generators)

When a Generator legitimately needs an HTTP endpoint (e.g. a local
Ollama), `isolation.wrap_cmd(..., allow_tcp_ports=(port, ...))` adds
`LANDLOCK_RULE_NET_PORT` rules (ABI >= 4) that grant **CONNECT_TCP
only** — never `bind()` — on exactly the listed ports. The intended
pairing is the stdlib plain-HTTP forward proxy
`common/egress_proxy.py`:

```python
with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"}) as proxy:
    cmd = wrap_cmd(level, cmd, allow_net=False,
                   allow_tcp_ports=(proxy.port,))
    # child connects ONLY to proxy.port; every other TCP destination
    # (including the upstream's own port) is kernel-denied EACCES, and
    # only allowlisted hosts get a 200 — the rest get 403, CONNECT 405.
```

The proxy is deliberately MVP: plain HTTP only (no TLS MITM, no CA
ceremony — HTTPS tunneling is refused `405`), hop-by-hop headers
stripped, 1 MiB response cap, and per-request audit records
(`ts/method/host/port/decision/status`) that never contain request
paths or headers. **The load-bearing invariant holds: `WorktreeVerifier`
gates always wrap with `allow_tcp_ports=()` — strictly zero-network,
zero NET_PORT rules — and that is pinned by test.**

### Seccomp-BPF network closure — layered confinement (r18)

Landlock ABI v8 governs classic TCP connect/bind (ABI >= 4) and
abstract UNIX socket / signal scopes (ABI >= 6) but does NOT see UDP
(`SOCK_DGRAM`), raw IP sockets (`SOCK_RAW`) or Multipath TCP
(`IPPROTO_MPTCP = 262`, kernel issue landlock-lsm/linux#54). When
network confinement is active (`allow_net=False` on x86_64 Linux), the
child shim installs a minimal classic-BPF seccomp filter alongside the
Landlock ruleset — pure stdlib `ctypes` + `struct`, no libseccomp, no
`CAP_SYS_ADMIN`, no user namespaces (works on hosts with
`apparmor_restrict_unprivileged_userns=1`):

- `socket(AF_INET/AF_INET6, SOCK_DGRAM|SOCK_RAW|...)` -> `EACCES`
  (the BPF compares `type & 0xf`, so `SOCK_NONBLOCK|SOCK_CLOEXEC`
  flag-ORed creation paths are caught too)
- `socket(AF_INET, SOCK_STREAM, 262)` (MPTCP) -> `EACCES`
- everything else -> `SECCOMP_RET_ALLOW`

Layering: **seccomp denies UDP/RAW/MPTCP at socket() creation while
Landlock continues to govern classic TCP `connect()`/`bind()` and the
filesystem allowlists** — each layer answers what the other cannot.
`AF_UNIX` sockets stay open (local pytest/IPC plumbing); pathname
`AF_UNIX` connect confinement remains Landlock-fs territory (dedicated
UNIX connect rules need ABI v9+). Whether the filter actually
installed is reported truthfully as `caps["seccomp_net"]` in the proof
card — on non-x86_64 hosts the shim degrades cleanly and reports
`seccomp_net=False` rather than claiming closure it cannot enforce.

The extension sandbox ladder (`SubprocessSandbox`) reports the same
truth: on hosts where bubblewrap/unshare probes fail (AppArmor blocks
unprivileged user namespaces here,
`apparmor_restrict_unprivileged_userns=1`), it still gives:

- `RLIMIT_AS` (default 256 MB), `RLIMIT_CPU`, `RLIMIT_NPROC=16`,
  `RLIMIT_FSIZE=1 MB`, `RLIMIT_NOFILE=64` — enforced in-child
- SIGKILL at timeout (default 10 s)
- cwd = scratch dir, environment stripped to PATH/HOME/PYTHONDONTWRITEBYTECODE
- the ONLY host surface is the broker, which is default-deny

This is **containment-by-construction, not a hard security boundary
against actively malicious code**: an extension's source is egress-scanned
at staging, but the Python runtime in `plain` mode could still reach OS
resources if it evaded the static scan. To upgrade the boundary, run on a
host where the bwrap/unshare probes succeed — no code changes needed, the
ladder picks it up and reports it.

## Usage

```python
from harness_first import (
    CapabilityBroker, EventLog, Harness, Task, Verdict,
    Journal, SubprocessSandbox, ExtensionRegistry,
    ToolSpec, ToolSynthesizer,
)

log = EventLog("runs/trace.jsonl")
broker = CapabilityBroker(log=log)
broker.register_method("fs.read_text", my_scoped_reader)

sandbox = SubprocessSandbox(broker, scratch_dir="./scratch", log=log)
registry = ExtensionRegistry(sandbox, journal=Journal(), log=log)

# Tier 2: agent synthesizes a tool (generator is ANY callable — LLM or template)
synth = ToolSynthesizer(registry)
ext = synth.synthesize(ToolSpec(
    name="word_count",
    description="Count words in a scratch file via fs.read_text.",
    body="text = ctx.invoke(arg['token'], 'fs.read_text', path=arg['path'])\n"
         "return {'words': len(text.split())}",
))
registry.activate("word_count")            # explicit GO
cap = broker.grant("wc-read", methods=["fs.read_text"],
                   scopes={"root": "./scratch"})

# Tier 1: feedback loop drives attempts; executor is your LLM wrapper
def executor(task, feedback):
    if feedback:                            # learn from "passed X/Y checks"
        pass
    res = registry.invoke("word_count", arg={"path": doc, "token": cap.token})
    return res.value

def verifier(task, output):
    ok = output.get("words") == 9
    return Verdict(ok=ok, passed=2 if ok else 1, total=2,
                   failures=[] if ok else ["word count mismatch"])

outcome = Harness(executor, verifier, broker=broker, log=log).run(
    Task(id="t1", description="count words", max_attempts=5))
```

## Layout

```
src/harness_first/
  tier1/            frozen core — do not let agents edit this
    core.py           Harness: execution-feedback loop
    capabilities.py   CapabilityBroker: default-deny host API gate
    events.py         EventLog: structured JSONL audit trail
  tier2/            live extension layer — agent-writable surface
    synth.py          ToolSynthesizer (model-agnostic)
    hygiene.py        invisibles/bidi scan, untrusted fencing, egress scan
    registry.py       stage/activate/invoke/revoke lifecycle, sha-pinned
    journal.py        reversible mutation journal
    sandbox.py        subprocess sandbox + honest isolation ladder
    runner_stub.py    standalone child runner (rlimits + ctx)
  common/
    isolation.py      shared isolation ladder probe + wrapper (single truth)
    _landlock_exec.py child-side Landlock shim (r4): NNP + restrict + exec
    egress_proxy.py   plain-HTTP allowlisted forward proxy (r17, opt-in)
  pipeline/          self-diagnosing / self-patching (Phase-Q pattern)
    receipt.py        deny-by-default BugReceipt + recursive redaction
    proposal.py       two-block contract + AST reward-hacking ban
    verifier.py       git-worktree 3-gate proof ladder (RED/GREEN/SUITE)
    pipeline.py       boundary router (plugin vs core) + human Apply gate
    llm.py            OPTIONAL thin dual-mode LLM adapter (env-configured)
    export_ollama.py  adapter -> GGUF -> Ollama + five-law live smoke
    box_handoff.py    hash/source/metric pins for Track-B2 mount artifacts
    corpus.py         JSONL training capture (accepted + rejected, 0600)
    discovery.py      bounded installed-harness scan + absolute-path binding
tests/              89 tests incl. end-to-end two-tier pipeline + gates
```

## The self-patching pipeline (Phase 2)

From `docs/2026-12-09-self-diagnosing-self-patching-software.md` (x28-x32):

```
receipt (redacted, deny-by-default)
   -> proposal:  ```test FIRST, ```patch second (regex parse, no eval)
   -> AST ban:   skip/exit/quit tricks rejected BEFORE execution
   -> verifier:  git worktree prune (prior-crash sweep) + add --detach
        Gate 1 RED:    repro alone, pytest rc MUST be exactly 1
                       (rc 0 = vacuous, rc 5 = no evidence, rc 2 = collection error)
        Gate 2 GREEN:  patch applied (--recount fallback), repro rc 0
        Gate 3 SUITE:  full regression suite rc 0
   -> DiffCard (inert): proof summary + net_isolation + diff preview
   -> apply(card)  <- THE HUMAN GATE
        plugin scope -> validated write under plugins dir (hot-load path)
        core scope   -> git apply --check + atomic fix(ai-apply) commit
                        (undo = git revert; never importlib.reload)
```

Hardening from the empirical audit (§9 of the research doc), all implemented:
strict rc==1 RED gate; AST ban on test-suppression; **env ALLOWLIST** (temp
HOME — no inherited secrets, tested); pre-run `git worktree prune`;
`git apply --recount` fallback; honest `net_isolation` in every result card.

```python
from harness_first.pipeline import (
    make_receipt, parse_solution, WorktreeVerifier, PatchPipeline,
)

verifier = WorktreeVerifier(repo_path=".", timeout_s=120)
pipeline = PatchPipeline(verifier, plugins_dir="plugins")

receipt = make_receipt(
    "stars missing after XML import",
    {"cache_path_is_set": False, "rated_count": 0},
    ["import_itunes_xml", "render_table"],
)

card = pipeline.diagnose(proposal_text_from_any_model)   # judge, nothing lands
if card.verification.ok:
    print(card.summary())        # human reviews proof + diff
    result = pipeline.apply(card, message="default cache path")
    # result.detail -> "atomic commit abc123 — undo with git revert abc123"
```

## GUI: prompt an LLM to start the build

`harness-first-gui` (or `uv run python -m harness_first.gui.app`) opens a
Tk console that drives the whole Phase-Q pipeline:

1. Pick a target git repo.
2. Describe the bug (this becomes a redacted BugReceipt; add suspect
   module paths to scope what the model sees).
3. **Diagnose with LLM** — receipt → scoped prompt → LLM → two-block
   proposal → 3-gate worktree verification, all on a background thread
   (never the Tk mainloop; Cancel is cooperative).
4. The proof pane shows gate results + honest net-isolation; Apply stays
   locked until all three gates pass.
5. **Apply** is the human gate — core scope lands as one atomic
   `fix(ai-apply)` commit (undo = `git revert`); Discard never lands.

No LLM? Paste any model's two-block proposal directly and hit
**Verify pasted proposal** — the judge is model-agnostic. Config stays in
env vars (`HFS_LLM_URL` / `HFS_LLM_KEY` / `HFS_LLM_MODEL`, default local
Ollama); the key is never displayed or stored.

### Connection tab

The **Connection** tab now speaks three generator kinds:

**HTTP (OpenAI-compatible)** — provider presets: Ollama (local),
LM Studio, llama.cpp-server, vLLM, OpenRouter, OpenAI, Groq, DeepSeek,
Mistral, Together, or a custom URL. **Test** probes `<base-url>/models`;
**Save** stores provider, URL and model in a JSON settings file
(`chmod 0600`). The API key is persisted only if you explicitly opt in to
"remember key on disk" — it is never echoed back into the UI and never
logged. Live-verified end to end with `qwen2.5-coder:14b-64k` on local
Ollama: the model's raw output goes through parse-time diff
normalization and a `git apply → --recount → patch(1) --fuzz=3` ladder,
so real-model diffs (unprefixed headers, dropped context lines) apply
cleanly, and the three-gate judge still refuses anything that doesn't
reproduce.

**Installed harness (CLI)** — point the generator at a stateful agent
you already have: Hermes (`hermes -z {prompt}`), Codex
(`codex exec {prompt}`), Claude Code (`claude -p {prompt}`), Gemini,
agy-ask, or any custom command template. For CLI generators the GUI adds
a **Scan for installed harnesses** button (bounded discovery: PATH,
well-known bin dirs, `HFS_HARNESS_PATHS` override — no filesystem crawl)
that binds the absolute binary path into your saved command, so a
desktop-launched GUI without `~/.local/bin` on PATH still works.
**Test** is a zero-token `shutil.which` probe. Live-verified end to end:
Hermes generated a gate-passing fix for a seeded bug through the same
RED/GREEN/SUITE ladder.

**ACP (stdio JSON-RPC 2.0)** — for installed agents that expose an
Agent Client Protocol server on stdio (`<agent> acp`): Antigravity
(`agy acp`), OpenCode (`opencode acp`), or a custom command template.
The stdlib `pipeline.acp` client runs the JSON-RPC handshake
(`initialize` → `session/new` → `session/prompt`), accumulates the
streamed `session/update` text chunks, and returns them as the
proposal — inside the same throwaway detached worktree as the CLI
transport, judged by the same three gates. Prompts travel inside the
`session/prompt` JSON (never as a `{prompt}` argv token), unsupported
agent-to-client requests are denied (never deadlock), and cooperative
Cancel plus the per-gate timeout kill the subprocess, not just the
wait. **Test** is a zero-token probe that both resolves the executable
and — by default — speaks a real `initialize` JSON-RPC 2.0 handshake to
the server (`probe_acp_handshake`), reporting the negotiated
`protocolVersion` and `agentInfo`; `handshake=False` keeps the instant
PATH-only check. The probe never sends `session/prompt` (zero API
tokens) and always kills + reaps the child. Settings persist
`kind: "acp"` and named connections with it, fully backward-compatible
with existing `http`/`cli` files. Wire conformance is verified against
local stdlib mock ACP servers (no tokens, no network) across distinct
failure shapes — plain-text stdout, immediate non-zero exit, stalled
server, missing `protocolVersion`, string `protocolVersion`, and
notification interleaving during `initialize` — plus a live gate
against any locally installed ACP binary that skips cleanly when none
is present.

### Named connections + Projects tab

**Named connections** (Connection tab) store reusable generator
routings — kind, URL, model or CLI command — in the same settings file
(`chmod 0600`). They never carry an API key; key opt-in stays on the
active settings alone. Save current as… / Apply / Delete manage them.

**Projects** (`~/.config/harness_first/projects.json`, `chmod 0600`,
never in this public repo) hold per-target-repo profiles: repo path,
suspect modules, Gate-3 suite targets, python override, DISPLAY
pass-in, launch command, per-gate timeout, and a **bound connection**
by name. "Use for Diagnose" fills the Diagnose tab and switches to the
bound generator automatically — moving between projects never resets
any other project's connection. The gates auto-use
`<repo>/.venv/bin/python` and shadow the worktree over editable
installs via `PYTHONPATH`, so foreign repos (Tk GUI apps with their own
dependency trees included) verify exactly as they run. Live-verified
end to end against a real private repo: RED/GREEN/SUITE all PASS with
the real repo untouched.

**Verifier runners** (r14) — each profile picks how the gates execute:

- `pytest` (default): strict `rc == 1` RED, `rc == 0` GREEN/SUITE,
  Python-AST reward-hacking scan on every repro block — plus (r16) an
  out-of-band session sentinel: a standalone host plugin
  (`pipeline/_sentinel_plugin.py`, staged per-run into a host temp dir
  so foreign `.venv` interpreters load it via `-p hfs_sentinel_plugin`)
  pops a per-run random nonce out of the environment before any repo
  code imports, and writes it from `pytest_sessionfinish` only when
  pytest actually collected >= 1 test and reached its verdict (RED:
  testsfailed > 0; GREEN/SUITE: testsfailed == 0). The host demands
  that nonce alongside the exit code, so a patch that smuggles
  `os._exit(0)` into the module under test (or kills the repro early
  for a forged rc 1) is rejected with "sentinel missing (premature
  exit / os._exit cheat suspected)" even when the OS exit code looks
  exactly like a pass.
- `cargo`: gates run `cargo test` (or a custom `verify_cmd` argv) in
  the worktree; RED accepts any non-zero, non-timeout rc (cargo's own
  failure vocabulary), `rc == 0` on HEAD stays a vacuous repro. Set a
  shared `cargo_target_dir` per profile: it is forwarded as
  `CARGO_TARGET_DIR` and added to Landlock's rw allowlist so the three
  gates share one build cache instead of recompiling the world.
- `custom`: gates run `shlex.split(verify_cmd)` — never a shell,
  still Landlock-wrapped with the same env allowlist. Perfect for
  `make check`, `just test`, or any project-specific harness.

Non-pytest runners skip the Python `ast.parse` scan (a Rust/shell
repro block is not Python), but the gates themselves still judge —
nothing lands without a RED failure on HEAD and a GREEN fix.

**Tick coordination** (r14): before Apply lands anything,
`PatchPipeline.apply()` probes `<repo>/.factory/tick.lock` with a
non-blocking `flock`. If a software_factory tick holds it, Apply
refuses (`tick.lock` named in the error) and the repo stays
byte-identical; once the tick releases, the same card applies cleanly.
No more racing `git add -A` / `git commit` against a live factory run.

### Knowledge (RAG) tab

A fourth tab binds a local RAG knowledge base through
`~/.config/harness_first/rag.json` (`chmod 0600`, private paths never
in this repo): db path, query command, optional update command, and a
CPU-only toggle. The GUI opens the db **strictly read-only**
(`file:...?mode=ro`, 2s lock timeout) for status, domain browsing and
curated facts — it never writes or contends with WAL writers. Semantic
search shells out to the RAG repo's own `query.py --json` as
shlex.split'd argv (never a shell), keeps stdout/stderr separate so
torch warnings can't corrupt the JSON, runs on a background thread
with cooperative Stop, and can force `CUDA_VISIBLE_DEVICES=""` so
queries never collide with GPU workloads. **Attach to Diagnose** ships
selected hits into the Diagnose prompt scrubbed (receipt redaction),
fenced as untrusted, capped at 12k chars, and headed by the prior-art
law: RAG supplies PRIOR ART, never VERDICTS — the tests decide. A
visible "attached prior art: N docs" bar on Diagnose shows what is
riding along. Live-verified against a real 5k-doc RAG db.

### SEARCH/REPLACE patches (count == 1)

Alongside unified diffs, the ```patch block may carry per-file
sections: `FILE: <path>`, `SEARCH:` (the exact existing text — it must
occur EXACTLY once in the file), `REPLACE:` (the new text). Match
counts of 0 or >1 are hard failures that name the file and the count,
so ambiguous SEARCH text can never silently patch the wrong site. A
section with no SEARCH: marker is a full-file rewrite — legal only for
short files (≤60 lines) or new files. This format directly boosts
local-model solve rates: small models that mangle hunk context can
still copy two exact snippets. The apply ladder dispatches on the
format before diff-header canonicalization (REPLACE bodies may contain
`--- ` lines), and both verifier worktree and pipeline landing accept
it. The generator prompt teaches both formats.

### Tab Organ Mount API

Tabs are mountable organs: `mount_tab(key, title)` creates and
registers a notebook tab and returns its frame; `unmount_tab(key)`
cancels every after() job scheduled through `mounted_after()`, drops
the tab, and destroys its widgets (nothing is left ticking on a dead
tab). The Knowledge (RAG) tab is itself a mounted organ, so future
organs (extra knowledge bases, per-project consoles) can come and go
at runtime. Plugin landing now routes through the shared patch
applier, so SEARCH/REPLACE plugin cards — new files and edits alike —
hot-load correctly after Scope.PLUGIN classification.

### Factory tab (`.factory/` inspector + human promotion authority)

The fifth tab is a mounted organ that watches the active repo's
`.factory/` lane and writes only where a human explicitly clicks.

- **Read-only inspection** — Refresh renders the lane summary (rung
  counts by status, pending `asks/`, unstaged `esc_*.md` escalations,
  decision-log tail) plus a live `tick.lock` indicator. Selecting a
  rung previews its ticket or receipt. `inspect_lane()` opens files
  read-only; nothing on disk is touched, renamed, or rewritten.
- **Human promotion authority** — unstaged escalation tickets (as
  emitted by `stage_ticket()`) can be **Register as DRAFT**ed; a rung
  can then be **Promote (DRAFT → OPEN)** or **Demote (OPEN → DRAFT)**
  — and that is the entire state machine the GUI may write. Nothing
  auto-promotes: DRAFT stays DRAFT until a human clicks Promote, and
  `IN_PROGRESS`/`LANDED` rungs are machine-owned and never editable
  here. Writes are atomic (`tmp` + `os.replace`) and preserve every
  pre-existing rung and rule.
- **`tick.lock` refusal** — every action, backend and button,
  probes `<repo>/.factory/tick.lock` with a non-blocking `flock`
  (the same shape as r14's Apply guard). While a software_factory
  tick holds the lock, register/promote/demote/run-tick all refuse
  with an inline `tick.lock` reason and the queue stays
  byte-identical; once released, the same action succeeds.
- **Optional tick runner** — `~/.config/harness_first/factory.json`
  (`chmod 0600`, secret/key fields dropped on load) stores a tick
  command. **Dry-run** prints the argv without spawning; **Run tick**
  executes it as `shlex.split`'d argv (never a shell) in temp FILES
  (no pipe deadlock), under a hard `timeout_s`, with cooperative
  cancel, and scrubs secrets/home paths from all output.

## Generator–Gate: any harness proposes, the gate decides

The CLI generator support formalizes the split this whole repo is built
around:

- **Generator** = any model endpoint or installed stateful agent CLI.
  It is untrusted: it sees a redacted BugReceipt plus scoped source,
  running inside a throwaway **detached git worktree** (full read, test
  and `git log` powers; zero contact with the real repo until Apply).
  The prompt is never passed through a shell: the command template is
  `shlex.split` first, `{prompt}` substituted after (over the arg-size
  limit it falls back to stdin), and Cancel kills the live process.
- **Gate** = the three-gate judge (RED rc==1 → GREEN rc==0 → SUITE
  rc==0) plus the human Apply button. Nothing a generator says lands
  without proof.

Every judged run is persisted as training data: gate-passed records to
`~/.config/harness_first/corpus.jsonl`, gate-failed ones to sibling
`rejected.jsonl` (the rejected half is what makes DPO preference pairs
possible later). Each record holds the redacted receipt, suspect
modules, generated test, patch diff, scope, per-gate verdicts and the
full `proof_summary` — `chmod 0600`, append-only, and an `applied`
event is stamped when you click Apply. Capture failures never break
judging. Disable with `HFS_CORPUS=0`, redirect with `HFS_CORPUS_PATH`.

## Distillation export: `harness-first-export`

Turn the corpus into audited fine-tuning datasets (stdlib-only):

```
harness-first-export --out-dir ./distill [--applied-only]
```

Produces `sft.jsonl` (one deduplicated `(prompt, completion, applied,
generator, scope)` row per unique accepted proposal, `applied` events
joined back onto their referenced proposal), `dpo.jsonl` (one
`(prompt, chosen, rejected, failed_gate)` preference triple per task
where gate-passed and gate-failed attempts share the same receipt;
unpaired tasks are omitted) and `summary.json` (counts, dedup
removals, `scrubbed_count` from the redaction audit,
`parse_warnings` for malformed/blank lines). Every exported field is
run through the receipt redactor (home paths, Bearer tokens, URL
credentials, API-key prefixes) and all three outputs are `chmod 0600`:
prompts embed scoped repo source, so the split stays private like the
corpus itself. `--applied-only` restricts the SFT split to patches you
actually applied.

Prefer not to touch the terminal? The GUI's Projects tab has a
**training corpus export** panel: it shows the live corpus paths, takes
an output directory (with a Browse picker), an `applied only` checkbox,
and an **Export SFT/DPO** button. The export runs on the GUI's
background worker thread (the mainloop stays responsive) and reports
`sft_records` / `dpo_pairs` / `scrubbed_count` / `parse_warnings` plus
the `0600` output paths inline when it finishes — the exact dataset the
CLI above produces.

## Geometric judge export: `harness-first-ollama-export`

Promote a gated LoRA adapter into a repeatable local Ollama model:

```bash
harness-first-ollama-export \
  --adapter /path/to/final_adapter \
  --output-dir /path/to/export-cache \
  --merge-python /path/to/ml-environment/bin/python \
  --converter /path/to/llama.cpp/convert_hf_to_gguf.py
```

The helper hashes `adapter_config.json` plus `adapter_model.safetensors`
before reusing a merged/GGUF cache, writes the Modelfile from the same
`SYSTEM_PROMPT` used by the judge adapter, runs `ollama create`, then sends one
schema-valid IR for each of the five laws through `FrontDoorRouter` and the
live `/api/generate` transport. Completion requires five `status=ok` results.
Judge/oracle agreement is printed and recorded but is deliberately not the
wiring gate: deterministic oracle evaluation remains authoritative. Merge
dependencies (`torch`, `transformers`, and `peft`) live only in the explicitly
supplied external Python environment; the harness runtime remains stdlib-only.

Before handing the trained box atlas to the GeOS lane, verify the artifact
directory against the committed Step-2/3 hashes, source pins, and receipt
metrics:

```bash
harness-first-box-handoff /path/to/box-artifact-directory
```

The canonical manifest is `docs/box_substrate_handoff.json`. A mismatch in any
artifact byte count/hash, Python/WGSL source hash, gate count, NaN count, atlas
name, or latency-query count fails closed before the desktop mount can begin.

## Feedback layer: local rule memory (FTS5)

Gate rejections and human discards are also written to a queryable
SQLite FTS5 store at `~/.config/harness_first/memory.db` — the
searchable half of `rejected.jsonl`. Before each Diagnose, the top-3
lessons matching the symptom and suspect modules are injected into the
prompt inside an untrusted-content fence (capped at 4000 chars,
advisory only — the gates still judge). Every entry is redacted through
the same scrubber as receipts and the database is `chmod 0600`.
Redirect with `HFS_MEMORY_PATH`, disable entirely with `HFS_MEMORY=0`
(best-effort by contract: memory errors never break judging).
`controller.record_discard(...)` records a human Discard reason as a
rule so the same mistake is warned about before the next generator run.
The Diagnose tab surfaces this directly: a **prior failures (FTS5
memory)** panel shows the lesson count (or `memory: off`), a
**Check memory** button previews the top lessons matching the typed
symptom, and an optional discard-reason field on the human gate is
recorded via `record_discard` when you click **Discard** — the preview
refreshes automatically after every diagnose run.

## Retry loop: execution feedback inside the harness

Rejections are not dead ends. `controller.diagnose_with_retry` (used by
the GUI Diagnose button, default 3 attempts) feeds each rejected
attempt's `proof_summary` back into the next prompt as explicit gate
feedback — the Databricks execution-feedback finding (+8-23% solve rate
by attempt 5), applied identically to every generator: local Ollama,
hermes, codex, claude, gemini. The loop lives in the harness, not in
any one agent.

## Escalation: the retry lock and `stage_ticket()`

A generator that fails the same way three times in a row is a loop,
not progress. Passing `retry_guard=RetryGuard(max_strikes=3)` to
`diagnose_with_retry` keys a strike counter on
(repo, normalized symptom hash): three consecutive failures lock the
fault, and the next attempt refuses BEFORE any LLM call, with
`outcome.escalated` set and `"loop suspected — use stage_ticket"` in
`outcome.error`. A successful diagnosis clears the counter;
`RetryGuard.reset`/`record_success` do too.

Two ways a run escalates to the Outer lane:

- **Loop lockout** — the strike lock above (zero cost after the third
  strike).
- **Protected-path confinement** — `protected_prefixes=(...)` refuses
  any verified proposal whose target files fall under an immutable
  prefix (e.g. `src/harness_first/tier1/`): the card is cleared before
  the human gate can land it and `escalated` is set.

`pipeline.escalation.stage_ticket(tickets_dir, symptom=..., failed_gate=...,
proof_summary=..., files_changed=..., reason=...)` writes a redacted,
timestamped Markdown ticket (home paths, Bearer tokens, URL credentials
and key prefixes scrubbed through the same filter as receipts; the
filename is slug-confined so it can never escape `tickets_dir`). In the
GUI, the Diagnose tab's **Stage ticket** button (enabled whenever a run
fails, is refused, or locks out) writes the ticket into the target
repo's `.factory/tickets/` — or a temp directory when `.factory` is
absent — and reports the path in the status line.

## Declarative UI organ: zero-restart tab rendering

GUI features can appear at runtime without restarting the host and
without `eval`/`exec`/`importlib.reload`. A JSON spec describes a
widget tree; `gui.declarative.validate_spec` gates it against a locked
catalog (`frame`, `label`, `button`, `entry`, `text`, `menubutton`,
`separator`) with fixed prop keys per type, max depth 8, max 128
nodes, and an action allowlist — the spec carries only NAMES that
resolve against host-registered Python callables, never code and
never raw Tcl commands. Any violation raises `DeclarativeSchemaError`
BEFORE a single widget exists (validate-then-render).

```python
app.mount_declarative_tab("lab", spec, {"save": save_callback})
app.update_declarative_tab("lab", new_spec, actions)   # in-place hot-swap
app.unmount_tab("lab")                                 # full organ teardown
```

Mounting goes through the r3 Tab Organ Mount API, so declarative tabs
get the same tracked `after()`-job teardown as hand-built organs.
Rejections are total: a bad spec on `mount` creates zero widgets; a
bad spec on `update` leaves the previous surface intact.

### Organ gallery & live hot-swap editor (Projects tab)

The GUI exposes the engine directly: the **Projects** tab has a
"declarative organs" panel with a starter-template gallery
(`STARTER_SPECS` in `gui/declarative.py` — "File / Edit Toolbar",
"Quick Notes Surface", "Blank Canvas"), an organ-key entry, and a JSON
spec editor. Pick a template (its JSON loads into the editor), edit the
spec, set an organ key, and press **Mount / Hot-Swap Live** — the organ
appears as a live notebook tab with zero restart. Press it again after
editing the JSON to hot-swap the tab's contents in place; **Unmount**
tears the organ down cleanly. Specs that fail validation (unknown
widget type, malformed JSON, unregistered action) surface an inline
error and leave the mounted organ untouched.

Organ specs may only reference the allowlisted host actions `copy`,
`cut`, `paste`, `clear`, `log_event`, `refresh_status` — each performs
a harmless GUI-local clipboard or status-log operation. No spec field
ever reaches a shell, `eval`, or the Tcl interpreter as a command.

## Headless gate: `harness-first-judge`

Outer orchestrators (Hermes, Antigravity, cron, CI) sit ABOVE the gate
through a thin stdin/JSON boundary — they keep skills, memory and
scheduling; harness_first keeps the judging:

```
echo '{"repo": "/path/repo", "symptom": "add() subtracts",
       "suspects": ["calc.py"], "max_attempts": 3}' \
  | HFS_LLM_COMMAND="hermes -z {prompt}" harness-first-judge
```

JSON in → three-gate verification → JSON out (`ok`, `attempts`,
`proof_summary`, `patch_diff`, `corpus_ref`, …). Exit 0 only when the
gates passed. Without `HFS_LLM_COMMAND`/`symptom`, paste any model's
proposal as `{"repo": …, "proposal": "```test …``` ```patch …```"}` —
the judge stays model-agnostic. Generator config comes from the same
env vars as the GUI (`HFS_LLM_URL` / `HFS_LLM_MODEL` /
`HFS_LLM_COMMAND`).

## Verify

```
uv run pytest
```

Plan: `docs/plans/2026-12-09-two-tier-harness.md`
