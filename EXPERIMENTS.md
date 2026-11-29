# Milestones and experiments

Track changes that materially advance the always-on agent, the evidence behind them, and what remains before the objective is achieved. This is an outcome log, not a list of every commit.

## Final OKR — proposed

The user has not yet specified a final OKR. The objective and targets below are a working proposal, not an agreed commitment.

**Objective:** Operate a dependable always-on agent that completes useful coding work and monitors services with minimal manual intervention.

| Key result | Proposed acceptance target | Current evidence / gap |
| --- | --- | --- |
| KR1: Reliable operation | Complete a 7-day supervised run on an always-awake host; recover from 3 injected worker crashes within 60 seconds each, with no lost queued jobs. | launchd service installed; restart and stage-recovery trials pass. Seven-day target remains unmet; heartbeat history contains gaps. |
| KR2: Useful coding outcomes | Complete 5 real coding tasks; each produces a reviewable change and passes its relevant checks. Record human interventions and failures. | Ten self-repository tasks evaluated: eight model executions/checks passed, two quota-limited runs needed local completion. Integrated checks pass; human productivity and billing are unmeasured. |
| KR3: Actionable monitoring | Monitor 2 endpoints for 24 hours; detect 3 injected outages within the configured check interval plus retry budget and timeout; record recovery. | The controlled 24-hour two-endpoint run passed with 3,370 checks; external service availability remains unvalidated. |
| KR4: Controlled execution | Demonstrate retry exhaustion, timeout, graceful stop, and crash recovery; document duplicate-execution behavior and permission boundaries. | 112 tests pass, including verification-only recovery after an actual worker kill, uncertain-effect review, job controls, isolated patches, and monitoring under a busy work lane. |

## Milestone scoreboard

“Implemented” means code exists. “Validated” requires the milestone's acceptance evidence. Completing a milestone advances a key result; it does not automatically complete that key result.

| ID | Milestone | Contributes to | Status | Acceptance evidence needed |
| --- | --- | --- | --- | --- |
| M01 | Durable local worker foundation | KR1, KR4 | Validated locally | Unit/integration suite plus supervised restart evidence; long-run reliability remains separate. |
| M02 | AI coding task adapter | KR2 | Initial real-repository trials recorded | Eight checked model completions and two local recoveries, with preserved failures and patches; broader workloads remain open. |
| M03 | Recurring HTTP monitoring | KR3 | Controlled 24-hour validation passed | Two localhost endpoints and three injected outages; external network/services are outside this result. |
| M04 | Supervised always-on operation | KR1 | Deployed; observation running | launchd installed and 3 restarts verified; 7-day target remains pending and requires an awake host. |
| M05 | Operational controls and visibility | KR3, KR4 | Local validation passed | Shutdown/cleanup and durable transition events verified; desktop notification UI not verified. |
| M06 | Final OKR evaluation | KR1–KR4 | Partial evaluation recorded | Synthetic benchmark and local probes recorded; long runs and real workload outcomes remain open. |

## 2026-11-23 — Foundation implemented

**Milestones:** M01, M02, M03
**Contribution:** Establishes execution, persistence, scheduling, coding integration, and monitoring primitives required for the final objective.

**Changes**

- Added a dependency-free Python worker with a persistent SQLite queue and a single-worker process lock.
- Added queued commands, recurring jobs, bounded retries, timeouts, and interrupted-job recovery.
- Added coding tasks via `codex exec`, using the CLI's configured permissions.
- Added recurring HTTP checks, status inspection, and recent output/error storage.
- Documented local usage, at-least-once execution, and a macOS launchd configuration.

**Evidence:** Eight unit tests passed during implementation. See [tests/test_worker.py](tests/test_worker.py) and reproduce with `python3 -m unittest discover -s tests -v`.

**What this proves:** Queue persistence and exclusive claiming, command completion, retry exhaustion, recurring rescheduling, timeout handling, startup recovery, HTTP handling with mocks, and the expected Codex command construction.

**What remains unproven:** Real Codex task completion, live monitoring, supervisor restart behavior, sustained uptime, graceful shutdown integration, and external alert delivery. The background service has not been installed as part of this milestone.

**Decision:** Keep the first version local and single-worker. Use an external supervisor for process restart. Treat execution as at least once, so side-effecting tasks must tolerate repeats.

**Next experiment:** E01, then E02 and E03.

## 2026-11-23 — Execution memory and outcome evaluation

**Milestones:** M01, M05 (partial progress)
**Contribution:** Adds evidence needed to measure reliability and distinguish execution completion from accepted task outcomes across KR1–KR4.

**Changes:** Added append-only attempt starts, outcomes, and evidence-backed evaluations. Saved acceptance criteria with each attempt; preserved retries and interruptions. Added `history`, `evaluations`, and `metrics` commands. Existing databases receive an additive migration without fabricated historical results.

**Evidence:** All 13 unit tests pass, including migration preservation, append-only enforcement, retry history, interruption recording, and review corrections. Reproduce with `python3 -m unittest discover -s tests -v`.

**Decision:** Use latest reviews for attempt-level metrics while preserving earlier reviews. Keep acceptance assessment explicit; a successful exit does not automatically count as an accepted outcome.

**Limits / next step:** No reusable-lesson retrieval, automatic acceptance checker, API cost collection, or benchmark results yet. Run E02 using predefined criteria and review the resulting attempts. This entry does not complete M05 or any final key result.

## 2026-11-23 — Memory, verification, and supervised operation

**Milestones:** M01–M06 (see scoreboard for limits)
**Contribution:** Provides scoped reusable memory, predeclared acceptance checks, usage receipts, reproducible comparisons, operational events, and a running supervised worker.

**Implemented**

- Candidate lessons with explicit approval, evidence, source-attempt review gating, TTL, repository scope/revision checks, invalidation, and forgetting.
- Bounded keyword retrieval plus optional PROJECT.md context; saved context provenance/digests and a memory-off control.
- Independent predeclared check commands and append-only verdicts; token receipts and explicit measured-cost records.
- Failure/recovery events, optional desktop notifications, rotating logs, worker-run and heartbeat records.
- Private database/backup permissions, common-pattern secret redaction, output limits, full backups, and archive-before-pruning retention.
- Process containment that terminates ordinary children after worker crashes, plus CLI benchmark/probe/soak tools.

**Evidence**

- All **25 tests pass**, including live HTTP/process integration and retention/migration tests.
- [Supervised restart report](reports/supervisor.json): 3/3 launchd restarts completed queued work in 0.33–5.38 seconds.
- [Bounded operational report](reports/operations.json): 3 crash recoveries, 3 outage/recovery transitions on 2 endpoints, and graceful child cleanup passed.
- [Short duration-run report](reports/short-monitor-soak.json): controlled duration-run machinery passed; this was a two-second smoke test, not 24-hour evidence.
- [Benchmark comparison](reports/benchmark-comparison.json): **12/12 accepted without memory and 12/12 with memory**. Execution totals were 327.0 and 338.9 seconds respectively. Lessons were retrieved in all 12 memory-on attempts and none in the control. Billing cost remains unknown.
- Reviewable changes are retained in [benchmark diffs](reports/diffs); local raw attempt databases and incremental reports remain under `.agent/benchmarks/`.
- [Configuration failures](reports/benchmark-configuration-failures.json) preserve earlier unsuccessful experiments: the configured model was rejected by the account, then a read-only configuration prevented edits. Successful reruns explicitly selected a locally advertised model and workspace-write for isolated fixtures; global configuration was not changed.

**Decision:** Keep the memory mechanism, but make no effectiveness claim from this result. This small suite shows no quality benefit and approximately 12 seconds more execution time with hints. Repeat on real recurring tasks and counterbalance run order before expanding memory usage. The unchanged-fixture negative control failed all 12 acceptance checks as expected; it is not a skilled human baseline.

**Running / remaining:** The user launchd worker is installed and collecting heartbeat evidence. A separate one-shot launchd job is running a 24-hour controlled two-endpoint monitor test; [launch record and stop command](reports/ongoing-experiments.json). Both long-run targets remain pending. Laptop sleep/logout may interrupt or invalidate them. Five real project coding outcomes, real-service monitoring, externally measured billing, and desktop notification UI verification remain unmeasured. No final OKR is marked achieved.

## 2026-11-23 — Bounded lifecycle and offline harness refinement

**Milestones:** M01, M02, M05, M06 (incremental progress; final OKR still open)

**Implemented:** Explicit prepare/execute/verify/repair transitions; separate execution-retry and coding-repair counts; persistent cycle deadlines and reported-token thresholds; failure classification using an explicit checker exit-code contract; optional acceptance-file fingerprint protection; structured memory/model/tool/verification traces; immutable harness versions pinned to jobs; diagnostic failure reflection; bounded offline development/held-out comparisons with adoption and rollback. Memory candidates require a reuse rationale at the CLI, support relevant-file dependencies, and require reapproval after revalidation.

**Evidence:** All **41 tests pass**, including real process/HTTP integration, repair to acceptance with an unchanged checker, checker mutation/error refusal, budget exhaustion and unknown-usage handling, active-cycle retention, dependency freshness, and adoption/rollback gates. The deterministic fake-Codex tests verify lifecycle behavior, not model reasoning quality.

**Pilot:** [Eight real Codex rollouts](reports/harness-pilot-v1.json) compared baseline and candidate on two development and two locally held-out fixtures. Both passed 4/4; the candidate used 442,778 reported tokens versus 418,186 for baseline. [Candidate configuration](reports/harness-candidate-v1.json), [trace/check summary](reports/harness-pilot-v1-traces.json), and [diffs](reports/harness-diffs/v1) are retained. Fixtures came from the earlier synthetic suite, so this is not unseen-workload generalization evidence. The initial run also preceded runtime-engine binding and cannot serve as reusable adoption evidence under the new gate.

**Decision:** Retain baseline harness 1. No demonstrated quality gain or token-efficiency improvement justifies candidate adoption. This is a Harness²-inspired offline pilot, not installation or reproduction of the upstream recursive framework. Full automatic lesson extraction and in-call Codex memory retrieval remain unimplemented; memory promotion and deployment remain explicit.

**Operational limits:** Token enforcement occurs between opaque CLI executions and cannot cap tokens during an internal generation. Checker classification relies on its declared exit-code contract. Protect acceptance logic outside the writable workspace or declare its file dependencies. Long-run monitoring/uptime and real-workload targets remain separate from these local results. See [memory policy](MEMORY.md) and [harness operations](HARNESS.md).

## 2026-11-28 — Isolated real work, stage recovery, and workflow documentation

**Milestones:** M01–M06; this does not complete the final OKR.

**Implemented:** Default Git worktrees and retained patch artifacts for coding tasks; committed-input pinning; durable execution/verification checkpoints and verification receipts; submission-key deduplication; stable downstream operation keys; explicit safe-replay policies; pause/resume/cancel and acknowledged retry/verification controls; distinct `completed_unverified` and `needs_review` states; dedicated HTTP capacity; bounded head/tail diagnostics with independent usage capture; memory usefulness feedback; kind-filtered metrics; and real-task manifests/reports.

**Validation:** All **89 tests pass**. A real worker kill during verification resumes the checker on the same attempt while the execution-effect counter remains exactly one. A live HTTP check progresses while the general lane is occupied. Existing migrations, budgets, process cleanup, acceptance guards and retention checks pass. The updated background service also passes a bounded deployment smoke check.

**Real work:** [Ten self-repository tasks](reports/real-task-results.json) covered billing deduplication, backup cleanup, memory budget/fidelity, query indexes, pilot/benchmark validation and public API guards. Eight model executions passed fixed independent checks. Provider quota interrupted task 9 after a partial patch and blocked task 10 at startup; local review/completion recovered those changes. Execution failures remain recorded. All [ten integrated oracles](reports/real-task-integrated-checks.json) pass. One generated validator received a compatibility refinement during review. Reviewer `codex-review` is agent review, not a claim of human review or zero intervention cost.

**Long run:** The [24-hour controlled monitoring report](reports/monitor-24h.json) passed with 3,370 checks. This measures localhost experiment behavior, not external service uptime. The seven-day heartbeat target remains unmet and the observed history has gaps.

**Documentation:** README now contains a visually inspected [workflow SVG](docs/diagrams/agent-workflow.svg), [PNG preview](docs/diagrams/agent-workflow.png), and [editable Excalidraw scene](docs/diagrams/agent-workflow.excalidraw). [OPERATIONS.md](OPERATIONS.md) explains the new guarantees and boundaries.

**Decision:** Keep explicit operator review for uncertain effects and partial-provider failures. Do not turn ten accepted final changes into a claim of ten autonomous successes. Keep the baseline harness: there is still no measured general benefit from automatic harness expansion or additional memory.


## 2026-11-28 — P0/P1 provider controls and reproducible delivery

**Milestones:** M02, M05; contributes to KR2 and KR4, while preserving KR3's dedicated monitor lane.

**Status:** Implemented and locally validated. No new live-model evaluation was run.

| Priority | Change | Local evidence |
| --- | --- | --- |
| P0 | Persist account-scoped quota/authentication gates and transient-provider cooldowns; skip gated coding admission without consuming attempts. | Typed-error tests, unaffected command admission, verification-only admission, cooldown expiry, and safe-retry cap tests. |
| P0 | Replay the SHA-256-verified saved patch on a fresh checkout before accepting isolated coding. | Hidden ignored state fails; new deliverables replay; missing/tampered artifacts supersede primary acceptance; explicit verification reruns get separate receipts. |
| P1 | Pin interpreter, lockfile hashes, setup/smoke/regression commands, and change policy from a committed repository contract. | Contract validation and lockfile cache-key tests; execution and verification use distinct virtualenvs with a shared download cache. |
| P1 | Gate changed-file count, protected existing tests, allowed paths, and declared regression suite. | Policy rejection and explicit test-exception tests, plus an actual regression failure. |
| P1 | Produce review-ready patch, JSON, and Markdown bundles with commands, results, base commit, and limitations. | Full fake-CLI lifecycle generates both acceptance receipts and a bundle; exports refuse overwrite and verify artifact hashes. |

**Evidence:** `python3 -m unittest discover -s tests -q` passes 112 tests.
[Smoke report](reports/p0-p1-validation.json) records a deterministic fake-Codex task,
unchanged source checkout, fresh regression/acceptance, generated bundle, and checked
command plus localhost HTTP work through the restarted launchd service. Database backup
was taken before restart. README, operations guide, example contract, and SVG/PNG/editable
workflow were updated and visually inspected.

**Decision / limits:** Share download caches, not mutable installed environments, so
verification cannot inherit execution package changes. Repeated environment installation
is an intentional cost. No external-service or live-provider performance claim follows
from these tests; the prior quota-limited runs remain in the record. Optional draft PR
publication remains an explicitly authorized reviewer action using the exported bundle;
the worker does not publish automatically. Semantic scope and checker independence still
need human review, especially without an `allowed_paths` or regression declaration.



## 2026-11-28 — Standalone architecture presentation

**Milestones:** M02, M05; supports review and onboarding for KR2/KR4. Documentation does not independently validate a key result.

**Change:** Added a self-contained [HTML presentation](docs/presentation/index.html) with 11 chapters, four illustrative workflow scenarios, clickable architecture, and 23 deep dives covering all 23 Python modules. Included goal/OKR context, memory decisions, recovery semantics, harness screening, measured evidence and limitations, source links pinned to `da9b0ce`, presentation controls, responsive layouts, and print styles.

**Evidence:** Browser checks exercised all component panels, all four scenarios, architecture links, compact/mobile selection, presentation mode, Escape, chapter navigation, and keyboard navigation. Desktop 1440 × 960 and mobile 390 × 844 layouts were inspected. JavaScript syntax, unique IDs, internal links, source-module coverage, and absence of external page assets passed structural checks. A [desktop screenshot](docs/presentation/preview.jpg) is retained.

**Limits:** Browser QA used localhost because the in-app browser disallows `file://` navigation. Direct offline loading and printed pagination were not browser-verified. Runtime behavior and measured results are unchanged; the presentation is a static evidence snapshot, not a live dashboard.



## 2026-11-28 — Fitted slide deck and visual refresh

**Milestone:** M05; documentation/review support for KR2/KR4, not additional runtime-effectiveness evidence.

**Problem:** The original presentation mode retained a long scrolling document, and dense chapters extended beyond a single viewport.

**Change:** Added a true one-slide-at-a-time engine. Split dense topics and component deep dives into 42 landscape slides or 81 shorter portrait slides, then scale a bounded canvas to the available viewport. Preserve a separate reading view. Added a dark stage, forest/lime palette, stronger typography, framed slides, architecture routing diagrams, contents navigation, keyboard controls, responsive continuity, reduced-motion-aware transitions, and optional browser fullscreen with graceful fallback.

**Evidence:** [Archived validation report](reports/presentation-validation-42-slides.json) records 369 slide/viewport checks over six sizes with zero overflow or page-scroll failures and exactly one visible slide. All four workflow states fit both desktop and portrait layouts. Navigation, component links, contents, reading view, and responsive transitions passed interaction checks. Retained [desktop](docs/presentation/preview.jpg), [workflow](docs/presentation/workflow-preview.jpg), and [portrait](docs/presentation/mobile-preview.jpg) screenshots. JavaScript syntax and structural checks passed.

**Limits:** QA used localhost; direct file navigation is blocked by the in-app preview policy. That environment denied browser fullscreen, and the fitted-deck fallback worked. Printed pagination and touch gestures were not browser-verified. Runtime behavior and previous model/monitoring results are unchanged.



## 2026-11-28 — Presentation condensed below 20 slides

**Milestone:** M05; onboarding/review support, not new runtime-effectiveness evidence.

**Change:** Reduced the 42-slide landscape / 81-slide portrait deck to **18 slides in both layouts**. Consolidated 23 individual component pages into eight themed deep dives covering control/persistence, execution/providers, isolation/capture, verification/delivery, memory, harness, evaluation, and experiments. Merged overlapping overview and evidence pages. Full component references remain in the reading document, accessible from grouped slides.

**Evidence:** [Archived validation](reports/presentation-validation-18-slides.json) confirms 18 slides in six viewport sizes and 108 passing slide/viewport checks without overflow or page scrolling. All four workflow states fit on desktop and portrait screens. Architecture links, grouped-to-full-reference navigation, contents, keyboard navigation, and legacy component bookmarks passed. [Grouped slide preview](docs/presentation/grouped-preview.jpg).

**Decision:** Keep a concise briefing under 20 pages; retain detailed documentation outside the deck. The [previous validation report](reports/presentation-validation-42-slides.json) is preserved. Runtime code and historical effectiveness claims are unchanged.



## 2026-11-29 — Final slide: where to use the agent

**Change:** Added a concluding practical-applications page covering bounded repository maintenance, recurring local command workflows, and dedicated HTTP health monitoring. Included the same page in Reading view and chapter navigation. The deck now has 19 slides in both layouts, preserving the under-20-page constraint.

**Evidence:** [Validation report](docs/presentation/slide-validation.json) records 114 passing slide/viewport checks across six sizes, final-page navigation, and disabled Next at slide 19. [Desktop preview](docs/presentation/use-cases-preview.jpg) and [portrait preview](docs/presentation/use-cases-mobile-preview.jpg). JavaScript syntax, unique IDs, anchors, and source coverage passed static checks. Previous 18-slide interaction evidence is retained separately.

**Limits:** Use cases describe existing capabilities, not additional live-workload validation. Runtime behavior and historical effectiveness claims are unchanged.


## Experiment backlog

| ID | Hypothesis | Procedure and measurement | Pass criterion | Status |
| --- | --- | --- | --- | --- |
| E01 | The supervisor restores useful work after a worker crash. | On a selected always-awake host, queue harmless idempotent jobs, kill the worker 3 times, record restart latency and every job outcome. Then run for 7 days. | Meets KR1; report duplicate attempts explicitly. | Partial: 3 supervised restarts passed; heartbeat observation running |
| E02 | The coding adapter produces useful, reviewable results. | Run 5 bounded tasks in a test repository; save prompts, diffs, check results, duration, and intervention count. | Meets KR2; failures remain in the record. | Ten real self-repository tasks recorded; eight checked model completions, two local recoveries |
| E03 | Recurring checks detect and recover from outages. | Monitor 2 controlled HTTP endpoints for 24 hours; inject 3 outages; record outage, detection, and recovery timestamps. | Meets KR3; account for the single-worker queue and long coding jobs when evaluating latency. | Controlled 24-hour run passed; external-service evaluation remains open |
| E04 | Shutdown contains running commands and preserves queued work. | Interrupt an active command with child processes; verify all processes stop and untouched jobs remain queued. Restart and inspect interrupted-job handling. | No surviving job processes; queued jobs retained; duplicate risk documented. | Passed for ordinary process groups, including a SIGTERM-resistant child |
| E05 | Relevant memory improves coding outcomes or reduces effort. | Run matched tasks with memory off/on; retain contexts, checks, usage, and diffs. | Higher accepted outcomes or lower measured effort without more errors. | First synthetic comparison: no quality gain; broader effectiveness inconclusive |
| E06 | A bounded harness change improves outcomes or token efficiency on held-out tasks without regressions. | Run fixed fixtures under pinned baseline/candidate versions, retain traces and compare independent checks. | Held-out acceptance gain or >=10% total and held-out token reduction, no task-level regression, then explicit review. | Initial 8-rollout synthetic pilot: no gain; baseline retained |
| E07 | Recovery can resume verification without repeating completed execution. | Kill a worker during a blocking checker; restart and inspect effect count, attempt identity and verification receipt. | Effect count remains one and the same attempt reaches a checked result. | Passed in actual process integration test |
| E08 | Useful real repository changes can be produced and reviewed. | Execute fixed manifests in isolated worktrees; preserve failures, patches, check results and review interventions. | Record all outcomes and integrate only validated changes. | Ten final changes validated; eight automatic model/check completions and two local recoveries |

## Entry template

Append a dated entry when a meaningful experiment finishes or a milestone changes status. Preserve failed results as evidence. Link commits, logs, diffs, or reports when available; never mark unrun work as validated.

```markdown
## YYYY-MM-DD — Outcome title

**Milestone / experiment:** Mxx / Exx
**Contributes to:** KRx
**Status:** Planned / Running / Passed / Failed / Inconclusive
**Hypothesis or intended outcome:**
**Change or procedure:**
**Acceptance criterion:**
**Observed result:** Include measurements, failures, and human interventions.
**Evidence:** Commit, test command/results, logs, diff, or report.
**Decision:** Keep, revise, or abandon; explain why.
**Next step:**
```
