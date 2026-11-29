# Always-on agent

A durable local worker for commands, AI coding tasks, and HTTP monitoring. Python 3.11+ on macOS/Linux, with no third-party runtime dependencies. [EXPERIMENTS.md](EXPERIMENTS.md) tracks the proposed OKR, milestones, and measured results; [PROJECT.md](PROJECT.md) supplies project context.

[Operations](OPERATIONS.md) · [Memory policy](MEMORY.md) · [Harness design](HARNESS.md) · [Milestones](EXPERIMENTS.md) · [HTML presentation](docs/presentation/index.html)

## Repository presentation

[Open the standalone HTML slide deck](docs/presentation/index.html) for a walkthrough of the goals, highlights, workflow, architecture, and 23 component deep dives. It opens as an 18-slide briefing on both desktop and portrait screens, with grouped component deep dives and one complete slide fitted to the viewport. A continuous reading view retains all 23 full component references. Open `docs/presentation/index.html` in a browser; no build or external assets are required. [Controls, validation, and preview instructions](docs/presentation/README.md).

## Workflow

![Always-on agent workflow: a durable queue feeds isolated coding and command execution with verification and bounded repair, alongside a dedicated HTTP monitoring lane.](docs/diagrams/agent-workflow.svg)

[Open full-size SVG](docs/diagrams/agent-workflow.svg) · [PNG preview](docs/diagrams/agent-workflow.png) · [Editable Excalidraw scene](docs/diagrams/agent-workflow.excalidraw)

A submission key prevents duplicate queue entries. Coding work runs in its own Git worktree, and fixed checks decide acceptance. Checkpoints resume verification without repeating completed execution; uncertain effects require an explicit safe-replay policy or operator review. HTTP monitoring has dedicated capacity. Memory promotion and patch integration remain reviewed decisions.

## Start and enqueue work

Run from this repository:

```sh
python3 -m always_on_agent exec -- python3 -c 'print("hello")'
python3 -m always_on_agent run
```

In another terminal:

```sh
python3 -m always_on_agent exec --interval 300 -- /usr/bin/uptime
python3 -m always_on_agent watch --interval 60 https://example.com
python3 -m always_on_agent task --cwd /absolute/path/to/repo --timeout 1800 \
  --sandbox workspace-write --acceptance 'Existing tests pass with a reviewable fix' \
  --check '["python3","-m","unittest","discover","-s","tests"]' \
  'Fix the failing tests without weakening the acceptance suite'
python3 -m always_on_agent list
```

An authenticated Codex CLI is required for coding tasks. Jobs invoke `codex exec --json`; permissions and model come from CLI configuration unless `--sandbox` or `--model` is explicitly supplied. Supported sandbox overrides are `read-only` and `workspace-write`. No permission-bypass flags are used. `--model` can address an unavailable configured model without changing global configuration.

Each enqueue prints a job ID. Pass global `--db /absolute/path/to/jobs.sqlite3` **before** the subcommand on every invocation to select another database. The default is `.agent/jobs.sqlite3` relative to the current directory. Optional installation: `python3 -m pip install -e .` exposes `always-on-agent`.

## Evaluate effectiveness

```sh
python3 -m always_on_agent history --job 1
python3 -m always_on_agent checks
# Review the attempt ID from history, which can differ from the job ID.
python3 -m always_on_agent evaluate 1 --verdict accepted --reviewer human \
  --evidence 'Commit or test report location and reviewed result' --intervention-minutes 5
python3 -m always_on_agent evaluations --attempt 1
python3 -m always_on_agent metrics
```

Every attempt snapshots its task specification and acceptance criteria. Outcomes, checks, and reviews are append-only during normal operation. `--acceptance` describes success; `--check` declares a command that verifies it. Check commands run without a shell, with a separate `--check-timeout` (default 60 seconds). New coding tasks default to an isolated Git worktree; reviewable patches are retained without modifying the source checkout. Execution-only completion is labeled `completed_unverified`. A zero check exit appends an accepted evaluation; failure appends a rejected one. Shutdown during a check produces an inconclusive evaluation when it can be recorded. An interrupted worker may leave a check unreviewed; inspect coverage and review it explicitly.

Check commands must test observable results. Run a trusted acceptance suite outside the writable task workspace when stronger independence is needed. The worker and checker have the same OS privileges; this is not an adversarial security boundary. A rejected acceptance check can schedule a coding repair when `--repairs N` is explicitly enabled. Repairs preserve the original checker; execution retries and repair budgets are separate. Human reviews can supersede a check's verdict without erasing it.

Metrics count **attempts**, including retries and recurring cycles. Acceptance rate excludes inconclusive and unreviewed attempts; review coverage exposes those gaps. Use `metrics --kind codex` to separate coding outcomes from periodic monitoring. Cost and execution/intervention time per accepted attempt include the recorded effort of unsuccessful attempts. Zero-denominator metrics are `null`. Cycle wall-time metrics include retries, backoff and verification; automatically accepted cycle counts are distinct from later human reviews. Legacy cycles without completion timing are not reconstructed. Intervention minutes on a revised evaluation are the revised total for that attempt, not an increment. Unreported intervention is unknown, even though the numeric default is zero.

Codex JSON usage receipts capture input, cached-input, and output tokens when emitted. No token pricing is guessed. Record measured billing separately:

```sh
python3 -m always_on_agent usage
python3 -m always_on_agent record-cost 1 --usd 0.12 --source 'Invoice line or billing receipt ID'
```

Cost receipts from distinct sources are additive; duplicate measured-cost sources for one attempt are rejected. `cost_coverage` reports how many completed attempts have a receipt. Cost per accepted attempt remains unknown until every completed attempt has a recorded cost.

## Memory

Execution history is the evidence layer. Reusable lessons are a separate, explicitly reviewed store:

```sh
python3 -m always_on_agent memory add 'HTTP retries need a capped backoff' \
  --scope /absolute/path/to/repo --source-attempt 1 --evidence 'Accepted attempt and relevant test report' \
  --reuse 'Recurring HTTP client tasks need this decision' --depends relative/client.py --days 30
python3 -m always_on_agent memory approve 1 --actor human
python3 -m always_on_agent memory search 'HTTP retries' --scope /absolute/path/to/repo
python3 -m always_on_agent memory list
python3 -m always_on_agent memory invalidate 1 --actor human
python3 -m always_on_agent memory forget 1 --actor human
python3 -m always_on_agent memory-events
python3 -m always_on_agent contexts
```

New lessons start as candidates. Approval requires an actor and evidence; if linked to an attempt, its latest evaluation must be accepted. Lessons without an attempt source require explicit human verification of their cited evidence. A later rejected source review excludes the lesson. Invalidated or forgotten lessons cannot be reapproved; create a new candidate with fresh evidence.

Coding jobs retrieve at most five relevant approved lessons, with a 6,000-character serialized lesson budget. Lessons are scoped to the source repository directory and validated against the isolated execution tree when applicable. Expired lessons and lessons with changed dependencies are excluded. Prefer explicit relative `--depends` files so unrelated edits do not invalidate a lesson. Without dependencies, the legacy revision includes HEAD, tracked changes, and untracked file fingerprints; non-Git directories then rely on scope and expiration. `memory revalidate` refreshes evidence and returns a lesson to candidate status for reapproval. Retrieval is keyword-based; no embedding service is needed.

The optional `PROJECT.md` contributes up to 6,000 characters of project goals and constraints. Codex reads repository `AGENTS.md` itself. Each injected context is recorded with its lesson IDs and a digest. Reference material grants no new authority. Use `task --no-memory` for a control run; it disables reusable lessons while retaining project context. Repair/retry attempts can retrieve again using capped failure feedback, with the read trigger and selected lesson IDs recorded in `trace`.

Forgetting clears the lesson's text/evidence and stops retrieval; earlier attempt contexts and archives still contain their historical copies. This is not complete erasure from backups. Retain and protect historical records according to your needs.

## Reliability and monitoring

SQLite preserves jobs across restarts. A process lock permits one queue owner per database. Dedicated HTTP monitoring capacity runs alongside the coding/command lane. A cycle deadline and optional reported-token threshold bound work across retries and repairs; token enforcement happens at CLI execution boundaries, not mid-generation. Each lane is serial, so long coding jobs do not occupy monitoring capacity. There is no network submission API.

Execution retries require an explicit `--retry-policy safe` declaration for command/coding jobs; HTTP GET monitoring is safe by default. `--retries` caps permitted retries and `--timeout` bounds each execution. Recurring jobs schedule their next cycle after execution, checks, or exhausted retries. HTTP checks record status, not response bodies. Initial healthy checks are quiet; failure and recovery transitions create deduplicated local events:

```sh
python3 -m always_on_agent events
python3 -m always_on_agent run --notify  # Optional macOS desktop notifications
python3 -m always_on_agent status
python3 -m always_on_agent worker-runs
python3 -m always_on_agent heartbeats
```

Events are durable local records. Desktop notifications are best effort and require macOS notification permission; no external messages or webhooks are sent. A worker writes heartbeat samples every 30 seconds while idle or executing commands. Long HTTP requests/checks can delay samples. `status` reports observed span, gaps, and freshness; a seven-day target is false until enough continuous evidence exists. Sleep and downtime count as gaps.

SIGINT/SIGTERM stops the worker and its active command group. A containment runner also notices a closed worker pipe after a crash and terminates ordinary child process groups, escalating to SIGKILL. Processes that deliberately escape their group need OS-level containment. On restart, unfinished attempts receive interrupted outcomes. Recorded successful executions resume verification; uncertain executions are replayed only under a safe-retry policy, otherwise they enter `needs_review`. Delivery is **at least once**: use idempotent jobs because a crash after a side effect can repeat it.

Commands run without a shell, with worker privileges and no interactive stdin. Use `sh -c` explicitly for shell syntax. Diagnostic spooling retains a 1 MB head and 7 MB tail; a final 16 KB excerpt is stored. Codex usage receipts have an independent bounded channel, with incomplete capture explicitly recorded. Common credential patterns are redacted in stored output, lessons, reviews, and logs; this is best effort. Executable job payloads and their specification snapshots retain raw arguments/prompts. Supply secrets through the environment, keep them out of prompts/output, and restrict database access. CLI-created databases/backups and service files use private permissions.

## Background service

```sh
python3 -m always_on_agent service install
python3 -m always_on_agent service status
python3 -m always_on_agent service uninstall
```

The installer creates a user launchd service, starts it immediately, and preserves the current Python/repository paths plus the Codex CLI path. It restarts on failure and starts at login. Logs rotate at 2 MB with three backups in the database directory. Installation refuses to overwrite an existing service. After updating code, reload it with `launchctl kickstart -k "gui/$(id -u)/local.always-on-agent"`.

The service runs while this Mac is awake and your login session is active. Use an always-awake host for uninterrupted operation. On Linux, configure systemd with an absolute Python path, repository `WorkingDirectory`, `python -m always_on_agent run`, and `Restart=always`; the built-in service installer currently supports macOS only.

## Backups and retention

```sh
python3 -m always_on_agent backup /absolute/path/to/new-backup.sqlite3
# Stop the worker first. Archive is mandatory and must be a new path.
python3 -m always_on_agent prune --days 30 --archive /absolute/path/to/new-retention-archive.sqlite3
```

Pruning holds the worker lock and database write reservation, creates a consistent full backup, then removes completed attempts older than the retention cutoff with their dependent records and old heartbeat samples. Attempts referenced by lessons, unfinished attempts, and attempts in active task cycles are retained so maintenance cannot reset an active budget. Queued jobs remain. Old recent-output fields are cleared. The maintenance transaction temporarily removes append-only triggers and restores them before committing. Metrics afterward cover retained history. Archives retain original content and need their own retention policy; deletion is explicit, never automatic. SQLite triggers are not a tamper-proof audit mechanism. Existing databases migrate additively; historical attempts are not fabricated.

## Real-task validation

The two manifests in [experiments](experiments) cover ten actual defects and API-hardening tasks in this repository. Eight model executions passed their predeclared checks. A provider usage limit interrupted the last two runs: one partial patch was validated locally, and one task was implemented locally. All ten integrated checks now pass; those local completions are **not** counted as autonomous model successes.

See [trial results](reports/real-task-results.json), [integrated checks](reports/real-task-integrated-checks.json), and [operational instructions](OPERATIONS.md#real-repository-trials). Human review effort and billing are unmeasured. These self-repository tasks are an initial workload, not a general productivity benchmark.

## Benchmarks and operational experiments

```sh
python3 -m unittest discover -s tests -v
python3 -m always_on_agent probe --output .agent/probes/new-run
python3 -m always_on_agent benchmark --mode baseline --limit 12 --output .agent/benchmarks/control
python3 -m always_on_agent benchmark --mode agent --memory off --model YOUR_MODEL --output .agent/benchmarks/off
python3 -m always_on_agent benchmark --mode agent --memory on --model YOUR_MODEL --output .agent/benchmarks/on
python3 -m always_on_agent compare-benchmarks .agent/benchmarks/off .agent/benchmarks/on
python3 -m always_on_agent soak --seconds 86400 --interval 60 --output .agent/soak/new-24h-run
```

Output directories must be new. The 12-task suite includes independent assertion commands, isolated Git fixtures, saved diffs, attempt databases, usage, and incremental reports. Agent fixtures explicitly use `workspace-write`. `baseline` leaves broken fixtures unchanged as a negative control; it is not a skilled human baseline. Memory-on uses reviewed fixture-authored hints, not organically learned experience. Repeat with real tasks and counterbalanced run order before concluding memory improves outcomes. Report acceptance over all benchmark tasks, including execution failures, rather than only reviewed successes.

`probe` runs three bounded worker crash/restart trials, outage/recovery transitions on two localhost endpoints, and shutdown with a SIGTERM-resistant child. `soak` monitors two localhost endpoints over the requested duration, injecting three outages and updating `report.json`. It is a controlled reliability experiment, not evidence about external service availability. `scripts/run_soak.py` can run it independently of a terminal. See [reports](reports) for retained result summaries and [EXPERIMENTS.md](EXPERIMENTS.md) for current long-run status.

### Provider controls and reproducible verification

Coding jobs use account-scoped admission control. Typed quota/authentication errors pause
that account until explicit operator action; throttling and provider outages use bounded
cooldowns. Commands, HTTP monitoring, and saved local verification can continue. Jobs
waiting for admission do not consume attempts. Unknown errors retain the normal retry
policy; execution defaults to `never` because a failed provider turn may already have
changed files or called tools. No account or model switching bypasses limits.

```sh
always-on-agent provider status
# After resolving quota/authentication or the provider incident:
always-on-agent provider resume --key codex:default
# An interrupted/failed turn may also need explicit job review and acknowledgement:
always-on-agent job inspect 12
always-on-agent job retry 12 --acknowledge-effects
```

For isolated coding with an acceptance check, acceptance now requires replaying the saved
SHA-256-verified patch onto a fresh checkout of the pinned base, followed by smoke checks,
the declared regression suite, and the acceptance check. Ignored files and execution-only
state do not accompany the patch. Verification receipts bind the attempt, patch, and
contract, and survive restarts. This is checkout reproducibility, not an operating-system
sandbox or proof that a checker cannot access external services or files.

Commit an `agent-contract.toml` at your repository root to declare interpreter, lockfiles,
setup commands, smoke checks, regression commands, changed-file limits, and allowed paths.
See [the example](docs/agent-contract-example.toml). Commands are argv arrays; `{python}`
and `{workspace}` expand without a shell. Setup and contract checks run at the repository
root; the acceptance command runs at the submitted scope. The contract and lockfile hashes
are pinned at enqueue. A task cannot weaken its own contract. Existing tests are frozen
unless the pinned contract explicitly allows their paths; new test files are allowed.
Without `allowed_paths`, file count and test protection still apply, but unrelated edits
need human review. Without `regression`, the bundle explicitly reports missing suite
coverage. This repository declares its full unit suite in [its contract](agent-contract.toml).

With `venv = true`, execution and replay each get a new virtualenv. Download caches are
keyed by interpreter/platform identity, contract, and actual lockfile contents; mutable
installed environments are never reused across these stages. This trades repeated local
installation for independent verification. Setup commands can use network access when
explicitly declared. The total task deadline also covers setup and checks; increase
`--task-timeout` for repositories with costly setup.

### Review delivery

Each concluded attempt produces a private `.agent/reviews/attempt-*/` bundle with
`REVIEW.md`, `result.json`, and `changes.patch` when available. Review export is also explicit:

```sh
always-on-agent review 12 --output /tmp/agent-review-12
```

Exports refuse existing destinations and validate the patch digest. Bundles include the
goal, base, final status, validation commands/results, and missing coverage. They do not
publish, push, or open a PR. After explicit authorization, a reviewer can use the exported
summary and patch to prepare a draft PR on the retained task branch. The worker has no
automatic PR publication path.
