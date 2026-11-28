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
- Keep monitoring on a separate database/worker when coding workloads could delay checks.

## Definition of useful progress

A change is useful when it advances a measured key result, includes relevant acceptance evidence, and records remaining uncertainty in EXPERIMENTS.md.

## Harness evolution policy

- Use an explicit prepare/execute/verify/repair lifecycle with immutable acceptance criteria.
- Keep retry, repair, wall-time, and reported-usage budgets across the entire task cycle.
- Propose bounded procedural/retrieval changes offline; permissions, checkers and deployment policy are outside the editable harness configuration.
- Require matched development and held-out comparisons, no individual task regression, and a held-out outcome or measured token-efficiency improvement before a candidate can pass screening.
- Keep the baseline when evidence is insufficient. Report proposal, evaluation and review overhead rather than assuming refinement is free.
