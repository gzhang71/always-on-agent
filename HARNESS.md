# Task lifecycle and bounded harness improvement

The worker uses a deterministic outer lifecycle around Codex: **prepare → execute → verify → repair or finish**. It does not replace Codex's internal tool loop.

## Execution policy

```sh
python3 -m always_on_agent task --cwd /absolute/path/to/repo \
  --timeout 180 --task-timeout 600 --max-tokens 250000 --repairs 1 \
  --sandbox workspace-write --model YOUR_MODEL \
  --acceptance 'The fixed behavior passes the trusted acceptance suite' \
  --check '["python3","-m","unittest","discover","-s","tests"]' \
  'Fix the failing behavior without weakening its tests'
python3 -m always_on_agent trace --attempt 1
python3 -m always_on_agent cycles
```

Repairs are opt-in, require a coding task and a predeclared checker, and never change that checker. Use repeated `--check-file relative/test.py` flags to pin relevant acceptance-file hashes at enqueue time. Changed declared files cause inconclusive verification instead of acceptance or repair. Use a trusted checker outside the writable workspace, or declare all relevant checker dependencies; argv preservation alone cannot stop an agent from editing an undeclared test file.

Each repair gets a new attempt record while sharing the cycle deadline, execution-retry budget, repair count and reported-token accounting. Only the most recent failure excerpt is injected, not the complete history. An execution-only job can complete without receiving an acceptance evaluation.

Failure categories have distinct behavior:

| Category | Behavior |
| --- | --- |
| Infrastructure / execution failure / execution timeout | Bounded execution retries with backoff; no instruction to rewrite the checker. |
| Checker rejection | Optional bounded coding repair with fixed acceptance criteria. |
| Checker launch error, unexpected exit code, or timeout | Inconclusive verification and `needs_review`; an acknowledged retry can rerun verification without repeating execution. |
| Interrupted verification | Preserve execution evidence and finish unreviewed/inconclusive rather than rerunning a completed side effect solely to check it. |
| Interrupted execution or worker crash | Resume the recorded stage; repeat uncertain execution only when declared safe, otherwise require review. |
| Exhausted wall-time or token budget | Stop starting more work for that cycle. |

The declared `--check-reject-code` defaults to 1. A checker must reserve that code for a definitive result rejection; other failures must use another nonzero code. The worker cannot distinguish an assertion failure from a broken import if both return 1. Choose a trusted checker with an explicit exit-code contract.

`--task-timeout` starts when a cycle is first claimed and includes retry backoff, preparation, execution and verification. It persists across restarts. Per-command timeouts are capped by the remaining task deadline. Process cleanup and database bookkeeping can add small shutdown overhead. Recurring work starts a fresh cycle after a completed cycle.

`--max-tokens` counts reported input plus output tokens across the cycle. The opaque CLI exposes these receipts at execution completion: the limit prevents further calls after a receipt crosses it; it is **not** a hard mid-generation token cap. If a completed coding execution emits no usable receipt, the cycle cannot start more model work rather than assuming zero usage. Local verification may still run within the original wall-time budget. Billing cost is not inferred.

## Structured traces

Attempt specifications, immutable harness versions/digests, phase changes, failure classifications, memory decisions, verification results and selected Codex tool/model events are retained. Tool events are parsed after the CLI execution completes and include bounded command/output metadata, not private reasoning. Diagnostics use bounded head/tail storage; usage receipts are captured independently, with incomplete receipt coverage explicitly recorded.

Traces participate in archive-before-pruning retention. Attempts belonging to an active cycle are retained to preserve budgets and recovery evidence.

## Immutable harness versions

```sh
python3 -m always_on_agent harness list
python3 -m always_on_agent harness active --scope /absolute/path/to/repo
python3 -m always_on_agent harness reflect
python3 -m always_on_agent harness propose --parent 1 \
  --config '{"instructions":"Validate boundary cases before finishing","memory_limit":3,"memory_budget":4000}' \
  --rationale 'Hypothesis based on reviewed failure traces'
```

A version can change only procedural guidance and bounded lesson-retrieval limits. Permissions, sandbox settings, model, checkers, deployment policy and task budgets are outside the editable configuration. Instructions and reference observations remain subordinate to the task and repository instructions. A job pins its harness at enqueue time; adoption affects new jobs, not queued ones. Legacy queued jobs pin a version when first claimed.

Reflection groups recurring failure categories and suggests investigation. It is diagnostic, not an automatic lesson writer or deployment mechanism. Fix environment or checker problems directly before trying prompt changes.

## Offline improvement pilot

This implements a small [Harness²-inspired](https://github.com/google-research/harness2) comparison process. It does not install or claim to reproduce the upstream Harness² framework, its recursive editor, or its published results.

```sh
python3 -m always_on_agent harness pilot --baseline 1 --candidate 2 \
  --manifest experiments/harness-pilot-v1.json --output .agent/harness-pilots/new-run \
  --model YOUR_MODEL --max-rollouts 8 --timeout 90 --budget-seconds 600
```

The manifest declares development and held-out task fixtures, initial files and fixed checker commands. `{python}` and `{workspace}` placeholders are substituted as individual argv data. Each rollout gets a fresh isolated Git fixture. Optional fixture lessons are approved reference data, not naturally learned evidence. Candidate and baseline use identical tasks, model, sandbox, deadlines and zero repairs, with alternating execution order. There are at most 32 rollouts, with a smaller configurable limit and overall wall-time budget. A rollout is a Codex execution and can contain multiple internal API calls.

The pilot saves attempts, traces, usage, checks and reviewable diffs. Its screening gate requires matched development and held-out cases, no task-level regressions, and either improved held-out acceptance or at least 10% fewer reported tokens both overall and on held-out tasks, with complete usage coverage. Inconclusive checkers or incomplete runs block adoption. A single small run is not statistical evidence of general improvement; repeat on real tasks and review the artifacts.

```sh
python3 -m always_on_agent harness adopt 2 --scope /absolute/path/to/repo \
  --actor human --report /absolute/path/to/pilot/report.json
# Revert new work to the baseline or a previously adopted version:
python3 -m always_on_agent harness rollback 1 --scope /absolute/path/to/repo \
  --actor human --reason 'Observed regression'
```

Adoption verifies the report's candidate and runtime-engine digests and recomputes the held-out screening rule. A runtime source change during a pilot invalidates the comparison; later runtime changes require a fresh pilot. Reports are local review evidence, not authenticated proofs; an actor must verify their provenance. Adoption and rollback are explicit, append-only decisions. Equal scores without a measured efficiency improvement keep the baseline. The full improvement cost includes human proposal/review effort and any additional model executions; the pilot does not infer unreported human time or billing charges.

## Initial measured pilot

The first pilot completed eight real Codex rollouts: four fixtures under both baseline and candidate. Both versions passed all four. Baseline reported 418,186 input-plus-output tokens; the candidate reported 442,778. The candidate was not adopted. These were small synthetic fixtures already used in earlier experiments, so the held-out labels apply only to this local comparison, not to previously unseen production tasks. The initial run preceded runtime-engine binding and is retained as observation-only evidence. See [the report](reports/harness-pilot-v1.json).

See [OPERATIONS.md](OPERATIONS.md) for default worktree isolation, durable checkpoints, safe replay declarations and operator controls.
