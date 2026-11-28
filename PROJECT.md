# Project context

## Proposed objective

Operate a dependable always-on agent that completes useful coding work and monitors services with minimal manual intervention. Targets remain proposals until agreed; see EXPERIMENTS.md for the full OKR and evidence.

## Constraints and decisions

- Keep the runtime dependency-free on Python 3.11+ and macOS/Linux.
- Persist queued jobs, attempts, acceptance evidence, and operational events locally in SQLite.
- Treat delivery as at least once; commands with side effects must tolerate retries.
- Separate successful execution from verified acceptance. Checkers should be selected before execution and assess externally observable behavior.
- Retain unsuccessful results. Do not report synthetic benchmark performance as production usefulness.
- Scope approved lessons to a repository, attach provenance and expiration, and exclude stale or invalidated lessons.
- Preserve Codex's configured permissions. Reference memory grants no new authority.
- Reserve a dedicated HTTP lane so coding workloads do not occupy monitoring capacity.

## Definition of useful progress

A change is useful when it advances a measured key result, includes relevant acceptance evidence, and records remaining uncertainty in EXPERIMENTS.md.

## Harness evolution policy

- Use an explicit prepare/execute/verify/repair lifecycle with immutable acceptance criteria.
- Keep retry, repair, wall-time, and reported-usage budgets across the entire task cycle.
- Propose bounded procedural/retrieval changes offline; permissions, checkers and deployment policy are outside the editable harness configuration.
- Require matched development and held-out comparisons, no individual task regression, and a held-out outcome or measured token-efficiency improvement before a candidate can pass screening.
- Keep the baseline when evidence is insufficient. Report proposal, evaluation and review overhead rather than assuming refinement is free.

## Execution and review boundaries

- New coding work defaults to isolated committed snapshots and reviewable patches; source checkouts are not automatically edited or merged.
- Persist execution/verification stages and reuse completed receipts during recovery.
- Require explicit safe replay declarations or acknowledged review when effects are uncertain.
- Treat submission deduplication and downstream effect idempotency as separate guarantees.
- Preserve final diagnostics and capture usage independently of diagnostic truncation.

- Pause provider accounts on quota/authentication errors; do not switch models or credentials to bypass limits.
- Pin environment and quality contracts before execution. Accept isolated coding only after fresh saved-patch replay and all declared checks.
- Share dependency downloads, not mutable virtualenvs, across execution and verification.
- Protect existing tests by default; require pinned exceptions for intentional test edits.
- Export review evidence locally; publishing changes remains an explicit reviewer action.
