# Operating isolated, resumable agent jobs

## Coding workspaces

New `task` submissions use a separate Git worktree and `codex/agent-…` branch for each task cycle. The source checkout is not edited or merged automatically. Worktrees persist through retries and verification recovery. Changes, including nonignored new files, are staged inside the owned worktree and saved as private binary-capable patch artifacts. Different task cycles get different branches.

```sh
python3 -m always_on_agent task --cwd /absolute/path/to/repo \
  --key issue-123-v1 --base-ref HEAD --sandbox workspace-write \
  --check '["python3","-m","unittest","discover","-s","tests"]' \
  'Fix issue 123 without weakening its tests'
python3 -m always_on_agent workspace list
# Explicitly archive current changes and remove a finished cycle's directory:
python3 -m always_on_agent workspace archive-and-remove --cycle 1
```

Without `--base-ref`, the source must be clean and the current committed HEAD is pinned. `--base-ref HEAD` explicitly chooses the committed snapshot even when the source has uncommitted edits; those edits are excluded and left untouched. Referenced acceptance-file hashes come from the pinned commit. Use `--in-place` only when editing the source checkout is intentional. Legacy queued jobs retain their original in-place behavior.

The standalone runtime uses Git directly; it does not require Codex desktop APIs. Worktrees isolate source changes, not OS privileges, network access, or Git object storage. Existing Codex sandbox/approval settings remain relevant. No automatic commits, pushes, merges, or external messages are performed.

Patch artifacts are retained locally. Rechecks append a new artifact revision if an operator changed the code. `archive-and-remove` refuses active cycles, saves a fresh patch before removing the directory, and retains the branch reference. Retention does not automatically delete patch files; back up the artifact directory as well as SQLite. A database backup alone contains references, not copies of external patches.

## Submission keys and execution retries

```sh
python3 -m always_on_agent exec --key report-2026-11-28 \
  --retry-policy safe --retries 2 -- python3 create_idempotent_report.py
```

A key is scoped to a database. Repeating the same enqueue inputs returns the original job; different inputs with the same key are rejected. Keys remain recorded through history pruning. Use a new key for a new intent or source revision. This prevents duplicate queue submissions, not duplicate external effects.

Commands receive `ALWAYS_ON_AGENT_OPERATION_KEY`, stable across execution attempts within a cycle and different for subsequent recurring cycles. Pass it to a downstream API's idempotency-key facility when supported. The agent cannot make an arbitrary shell command exactly once.

Execution replay defaults to `never` for commands and coding jobs. Declare `--retry-policy safe` only when repeating execution is acceptable. HTTP GET monitoring defaults to safe replay. Coding repair rounds remain a separate explicit `--repairs` setting. A crash or timeout with uncertain effects and no safe-replay declaration enters `needs_review` rather than automatically repeating work.

## Resumable execution and verification

Execution completion and its next stage are committed atomically. After a worker crash, a completed execution resumes verification on the **same attempt**, without rerunning the command or creating another usage receipt. Completed checker runs are also reused. A checker may run again if its completion was never recorded; keep acceptance checks read-only or idempotent.

A crash before execution completion is recorded still leaves an uncertainty window. Downstream idempotency or explicit operator review handles that window; process recovery cannot prove whether an external effect happened.

The original deadline, harness, workspace, retry count and token accounting survive recovery. A paused job's deadline is not extended. Reported token thresholds prevent more model executions, but local verification may still run under the wall-time budget to assess already-produced artifacts. Missing/incomplete receipts block additional model work rather than assuming zero usage.

## Inspect, pause, cancel and review

```sh
python3 -m always_on_agent job inspect 1
python3 -m always_on_agent job pause 1
python3 -m always_on_agent job resume 1
python3 -m always_on_agent job cancel 1
# After reviewing possible effects, repeat the appropriate stage:
python3 -m always_on_agent job retry 1 --acknowledge-effects
# Verify partial artifacts without another coding/command execution:
python3 -m always_on_agent job verify 1 --acknowledge-effects
```

`pause`/`cancel` requests are persisted. Running commands observe them during polling and terminate their process group. HTTP cancellation waits for the current bounded request. Pausing interrupted work with uncertain side effects may require review instead of ordinary resume. Pausing cannot be used to bypass the acknowledgment required by `needs_review`.

`retry` is allowed only from `needs_review`; it resumes verification if that is the saved stage, otherwise it authorizes another execution under the existing deadline. `verify` requires a saved checkpoint and predeclared checker, and never reruns the completed/partial command. Expired deadlines are not reset: review the result manually or enqueue a deliberately new request.

| Job state | Meaning |
| --- | --- |
| pending / running | Scheduled or active work |
| paused | Explicitly held; deadline continues |
| needs_review | Uncertain effects, incomplete verification, or artifact/checker issue |
| succeeded | Accepted by the declared checker |
| completed_unverified | Execution completed without an acceptance checker |
| failed | Definitive failure or exhausted execution/repair budget |
| cancelled | Explicitly stopped; not automatically resumed |

Historical states are not rewritten. Attempt execution outcomes and acceptance evaluations remain separate; a timed-out execution can have useful artifacts that an acknowledged verification later accepts.

## Dedicated monitoring capacity

`run` and the background service automatically start a command/coding lane and an HTTP lane, sharing SQLite with separate connections. One database owner lock prevents a second service from taking over the same queue. Claim and recovery transitions remain serialized. Coding jobs cannot occupy the HTTP lane; monitoring endpoints are still checked serially within their lane, so choose appropriate per-endpoint timeouts.

```sh
python3 -m always_on_agent status
python3 -m always_on_agent metrics --kind codex
python3 -m always_on_agent metrics --kind http
```

Status includes lane heartbeat ages. Kind-filtered metrics avoid mixing unreviewed periodic checks with accepted coding outcomes.

## Bounded output and usage evidence

The runner retains the first 1 MB and last 7 MB of diagnostics and adds a truncation marker when needed. The database stores a 16 KB tail excerpt. A separate bounded channel records Codex usage receipts, so diagnostic truncation does not normally lose final token events. Overlong receipt lines, receipt-channel overflow or a missing completion marker make coverage explicitly incomplete; token-budgeted work then cannot start another model execution. Token reporting still occurs at CLI execution boundaries, not during an opaque model generation.

## Memory usefulness feedback

```sh
python3 -m always_on_agent memory feedback --attempt 1 --lesson 2 \
  --verdict helpful --actor reviewer --evidence 'Avoided the previously reproduced failure'
python3 -m always_on_agent memory report
```

Feedback must refer to a lesson actually retrieved for that attempt. Supported judgments are helpful, confirmed, irrelevant and misleading; corrections append a new judgment. Reports expose retrieval counts and missing review coverage. A misleading judgment excludes a lesson from future reads until it is revalidated and approved again, or the judgment is corrected. Feedback is reviewer evidence, not causal proof that memory improved the outcome.

## Real repository trials

```sh
python3 -m always_on_agent --db .agent/my-trials.sqlite3 real-trials enqueue \
  --manifest experiments/real-repository-tasks-v1.json --model YOUR_MODEL
python3 -m always_on_agent --db .agent/my-trials.sqlite3 run
python3 -m always_on_agent --db .agent/my-trials.sqlite3 real-trials report \
  --manifest experiments/real-repository-tasks-v1.json
```

Manifests pin a committed repository baseline, protect its existing tests, and specify independent acceptance commands before execution. Submissions are deduplicated by manifest digest and task ID. The initial two batches target ten actual defects/hardening tasks in this agent, not seeded toy functions. Each result has an isolated patch and checker evidence; review and selective integration are separate steps. Reviewer names are explicit: automated or agent review is not represented as human review. Human effort and billing remain unknown unless measured separately.

## Provider admission, setup, and fresh replay

Use `provider status` to inspect persistent account gates and `provider resume --key
codex:default` after resolving a quota/authentication issue. The key represents an account,
not a model; do not invent a new key to circumvent a limit. Affected coding submissions
stay queued. The failed active turn requires review unless safe replay was predeclared;
safe transient retries still obey the attempt cap and original task deadline. Provider
cooldowns persist across worker restarts. No model call is needed to resume local checks.

`agent-contract.toml` is read from the pinned Git commit, never from model-modified files.
Commands are shell-free argv arrays. Repository setup/smoke/regression run at the root;
acceptance runs at the original relative scope. `{python}` selects the contract interpreter
or its fresh virtualenv. `{workspace}` points to the current checkout root. Cache keys
include the interpreter/platform, contract digest, and current lockfile hashes. Only
package downloads are shared; each stage installs into its own environment. Completed
execution environments are removed after terminal decisions or a new repair/retry round;
review/paused checkpoints retain their environment for resumption. Abandoned environments
and package caches can be removed during planned maintenance with the worker stopped,
after backing up the database and resolving active verification checkpoints.

Fresh replay clones committed Git objects, checks out the pinned base with hooks disabled,
and applies the exact recorded binary patch. It does not copy ignored or untracked
execution state. Untracked nonignored deliverables are included when the artifact is
captured. Existing tests, the pinned contract, declared acceptance files, file counts, and
optional `allowed_paths` are checked before running fresh commands. Policy/setup errors
need review; definitive functional rejection can use the bounded coding repair budget.
No configured regression suite is reported as a coverage limitation, not as a suite pass.

Review bundles are generated locally and traced; an export failure does not rewrite the
job outcome. Re-export with `review JOB --output NEW_DIRECTORY`. Inspect status and the
latest receipts, including the fresh-patch receipt, before integrating. Publication remains
an explicit reviewer action; there is no automatic merge, push, or draft PR creation.
