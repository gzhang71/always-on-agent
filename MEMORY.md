# Memory policy

Memory exists to improve a future decision. More stored text is not itself progress.

## Write decisions

Execution outcomes, checks, usage and lifecycle traces are automatically recorded as evidence. They are not automatically trusted lessons.

Store a reusable candidate only when all of these are explicit:

1. A specific claim, not a transcript or vague success summary.
2. Evidence supporting that exact claim. A passed task does not verify every statement made during it.
3. Expected reuse: what recurring decision or task would benefit?
4. Scope and invalidators: repository, relevant files, and expiration.
5. A verification plan or reviewer who can judge the claim.

`memory add` requires a reuse rationale and evidence, and always creates a candidate. A linked source attempt must have an accepted latest evaluation before approval. An explicit reviewer still needs to assess the lesson itself. Candidates without a source attempt require direct verification of their cited evidence. No model output, reflection suggestion, or passing pilot automatically approves a lesson.

Use project documents for agreed goals and architectural decisions. Use tested scripts or skills for repeatable procedures. Keep transient state and failures in the task cycle and attempt history. Do not duplicate secrets, large logs, authoritative instructions, or easily rediscovered facts into lesson memory.

## Read decisions

Read a bounded set of relevant lessons when preparing a coding task. After a rejected check or execution failure, a new attempt may retrieve again using the task plus a capped failure excerpt. Record the trigger, selected IDs, query digest, limit, and context snapshot. Each new attempt is a new Codex process, so relevant lessons may need to be supplied again; do not accumulate entire prior transcripts.

Eligibility requires explicit approval, exact scope, unexpired TTL, current evidence, and matching dependency fingerprints (or the legacy repository revision). Rank eligible lessons by keyword overlap and load at most the pinned harness limit/budget. No eligible match means no lesson injection. `--no-memory` disables lessons; project context and task-specific failure feedback remain available.

This worker sees failures between Codex executions. It cannot intercept an opaque Codex process at every internal uncertainty or tool call. Manual `memory search` remains available, but automatic mid-call retrieval is not implemented.

## Freshness and revalidation

Prefer `--depends relative/file.py` (repeat as needed). Unrelated repository edits then have no effect on the lesson. Changing, adding, or deleting a declared dependency excludes it. Dependency paths stay inside scope and the combined file size is bounded. Selecting the correct dependencies is a review responsibility.

Without declared files, the conservative whole-repository fingerprint remains in use for compatibility. Non-Git scopes without dependencies rely on scope and expiration.

`memory revalidate` requires fresh evidence and refreshes fingerprints/TTL, but returns the lesson to **candidate**. Approval is required again. Invalidated or forgotten lessons need a new candidate instead. A later rejection of a linked source attempt also excludes the lesson.

## Feedback on memory effectiveness

Compare matched real tasks with memory on/off, including failures and human intervention. Count the costs of extracting, reviewing, retrieving, and maintaining memory. Keep knowledge that improves accepted outcomes or reduces total effort without adding regressions.

The first synthetic memory comparison had 12/12 accepted tasks in both conditions and showed no quality gain. That result does not justify automatic memory expansion.

## Inspection and deletion

Use `memory list`, `memory-events`, `contexts`, and `trace` to inspect what was stored and supplied. Forgetting clears the active lesson text/evidence and removes its attempt reference; prior contexts and backups retain their historical copies. Retention maintenance archives before pruning. This is a local evidence system, not a tamper-proof or complete-erasure system.

## Reviewer feedback

Record usefulness only for lessons actually retrieved for an attempt using `memory feedback`; inspect `memory report` for retrieval counts and feedback coverage. Judgments are evidence, not automatic causal attribution. A misleading judgment excludes the lesson until a fresh validation/approval or explicit feedback correction. Independent real-task comparisons are still needed to establish utility. Oversized claims should be rejected rather than silently losing their qualifiers.
