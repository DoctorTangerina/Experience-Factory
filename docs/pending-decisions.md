# Pending decisions

Questions that are open on purpose. They are implementation-level or later-phase choices, not domain decisions, and nothing in `CONTEXT.md` or `docs/adr/` assumes an answer to them.

How to maintain this file:
- **Deferring a question:** add a section that states the question, the options raised so far, and what it **Blocks**.
- **Deciding a question:** record the answer where it belongs (an ADR in `docs/adr/` if it qualifies, otherwise `CONTEXT.md`, the README or the relevant spec), then delete the section from this file. Only open questions are listed here.
- Resolve each question before the work it blocks starts.

## Human interface for approvals

How a human approves proposed Project Goals, Questions and Metrics, defines and retires Organization Goals, and vetoes or fast-tracks Packages at any stage. It might be a CLI, issues in the tracker, a web page or files in the repo. It also covers how the human finds what is waiting for them: the core lists the Questions and Metrics the Analyst proposed per Task (`gqm_proposals`, #22) and tells any element's approval state, but it does not list everything pending across the Organization (#10).

**Blocks:** Goal lifecycle, package validation fast-track and veto, conflict flags raised to a human.

## Recording a Task against a Goal not in force

Recording a Task's measurement context accepts any Goal, including one that is proposed, rejected or retired (#10). Open question: should recording refuse a Goal that is not in force, or is that left to the Advisor, which selects only from Project Goals in force? A Task that started before its Goal was retired may still need recording, which argues against refusing at record time.

**Blocks:** Advisor Goal selection (Advisor spec).

## Task boundary edge cases

Carried over from #12. The core refuses, rather than resolves, a session that names a work item that already has a Task and also declares it continues a different Task (`ConflictingContinuationError`). That is an interim answer that can be loosened. Continuing a Task that has no work item while naming a work item that has no Task is not a conflict: the work item is bound to that Task (decided in #69, recorded in #2). Still undecided:
- What happens when a second Project Agent tries to join a Task that already has one. Tasks have one Project Agent for now (CONTEXT.md, Task), but whether to reject the join or open a new Task was not agreed. The core does not track Project Agents per session yet.
- How a dependency is detected without an explicit declaration, for example from issue links such as "depends on #11". The core only records Predecessor Tasks a Harness Adapter declares.

**Blocks:** a scenario for concurrent joins; inferred Predecessor Tasks.

## Identifiers scrubbed from Traces

Carried over from #14 (BS-004). The spec says Traces are scrubbed of "secrets and identifiers", but which identifiers was never listed. The core scrubs only credentials so far: API keys and tokens of common formats, private key blocks, Authorization and bearer values, passwords in URLs, and values assigned to or passed under secret names (`password`, `api_key`, `*_token`, ...). Kinds raised so far: email addresses, IP addresses, usernames in home paths (`/home/<user>`), hostnames, people's names. Whatever is chosen must leave Traces useful to the Analyst.

**Blocks:** identifier scrubbing in Traces, and the scrubbing applied when experience crosses a Project boundary (Sharing Policy).

## Evidence Pack edge cases

Carried over from #15 (BS-002). A Harness Adapter submits a Task's Evidence Pack while the Task is open or after it ends, and submitting again replaces the earlier pack (decided in #15 and #69). Still undecided:
- What happens when a Task ends with no Evidence Pack. Ending a Task does not check for one today, and `evidence_pack()` answers None for such a Task. Options are refusing to end the Task, or ending it and flagging the missing pack to the Analyst.
- Whether Evidence Packs are scrubbed of secrets like Traces are. Their commands, pointers and free text could hold a credential. The core stores them as submitted.

The Analyst's side of a missing Evidence Pack is settled (#78, spec #3 BS-002): the Analyst does not cross-check a Task with no Evidence Pack, and the `evidence_pack.claim_trace_mismatches` Metric records no value for it. What is still open is whether ending a Task without one should be refused or flagged. The cross-check compares a pack's commands in scrubbed form, since the Trace it is checked against is scrubbed.

**Blocks:** a Task ingestion scenario for ending a Task with no Evidence Pack; scrubbing beyond Traces.

## Claim/Trace cross-check edge cases

Carried over from #19 (BS-002 Unresolved behavior). ADR-0010 settles how claims are checked against the last run of their cited command. Still undecided:
- Comparing a claim's cited outputs with what the Trace recorded. No rule was agreed, so spec #3 defers it.
- A NOT_RUN claim whose cited command ran after the change it is meant to verify. A harness-neutral Trace cannot tell when a change happened, so NOT_RUN is taken at its word. Revisit if the Trace schema ever marks changes.

**Blocks:** output comparison in the cross-check; checking NOT_RUN claims.

## Analysing a reopened Task

A Task that ended can be reopened (#69), possibly after the Analyst analysed it and the Packager started packaging its Lessons Learned. Proposed direction, not yet decided: the Analyst analyses the whole Task again each time it ends.

Interim rule (#17): every end queues the Task for the Analyst again, a queued Task that is reopened before its analysis waits until it ends again, and a re-analysis records only the Metric values the Task does not have yet, so values from an earlier analysis are kept. Likewise, a Task's claim/Trace cross-check is recorded once, by the first analysis that has its Evidence Pack and its whole Trace (#19). Its Outcome, by contrast, gets a new revision from every completed analysis (ADR-0011, #20), and every completed analysis proposes its own Lessons Learned and its own Questions and Metrics, keeping the earlier proposals (ADR-0012, #21; ADR-0013, #22). The Packager admits each of those proposals as its own Lesson Learned and supersedes none (decided in #23).

A consequence the spec #3 code review found (#78): because a re-analysis keeps the first values, the Outcome a reopened Task's re-analysis revises is assessed from Metric values of the Task's first end, such as a stale tool-call count. Recomputing them means letting a Task record a Metric value once per analysis, which changes the Data Package value rules (spec #1).

**Blocks:** Analyst handling of reopened Tasks (Analyst spec, #3); recording a Metric value per analysis (GQM plan and Data Packages spec, #1).

## Independence of a recurring lesson

Found in #24 (BS-001 Unresolved behavior). A lesson is promoted when it was extracted "independently" from enough Tasks, and the Packager counts distinct Tasks. Once the Advisor delivers Lessons Learned, a Task whose Project Agent was given a lesson and followed it can lead the Analyst to propose that lesson again. Options: leave such a Task out of the count, using the usage records (#32), or count it.

**Blocks:** delivering Lessons Learned to Project Agents (#28) while promotion is on.

## Outcome: human judgment and other downstream signals

Carried over from #20 (BS-003 Unresolved behavior). ADR-0011 settles how the Analyst infers and revises a Task's Outcome per Goal, and the core takes a revert as a downstream signal through `report_downstream_signal`. Still undecided:
- How much more human judgment weighs than inferred assessments when the two disagree. "Weighted higher" was agreed, but not how much. Assessments record their source, which is always `inferred` so far, and the core has no operation for a human's judgment yet.
- Which downstream signals other than a revert count, such as a reopened issue, and how they reach the core. Only the public API takes them, and no Harness Adapter or CLI command reports them yet.

**Blocks:** a scenario for conflicting human and inferred judgments; downstream signal kinds beyond a revert; reporting signals from a Harness Adapter or the CLI.

## Organization Goals in analysis

A Task's start selects only Project Goals (#9), and the Analyst answers the Questions of the Task's selected Goals (#17), so Organization Goals' Metrics are never extracted. Organization Goals "apply to every Project in the Organization" (CONTEXT.md), which suggests every Task should be measured against them. Options raised so far: the Analyst also answers every Organization Goal in force for each Task; or the Advisor may select Organization Goals for a Task.

**Blocks:** extracting Organization Goal Metrics, and with it the default Organization Goals.

## Long-lived processes reading an old snapshot

Found in #17. `SqliteStore` keeps its connection in transaction mode (`autocommit=False`), so Python keeps a transaction open even after a commit. Once an `ExperienceBase` has read from the database, it keeps reading that same snapshot until its next write, and never sees what other processes have written since. If another process has written in the meantime, that next write fails with "database is locked", and only the one after it succeeds (found in #23). Each short-lived CLI invocation or hook is unaffected. A long-lived process is not: the detached-worker test in #17 had to poll through fresh connections to see the worker's result. Options raised so far: end the read transaction after every public operation; open the connection in autocommit mode and wrap only writes in explicit transactions; or open a connection per operation.

The Packager's comparison call (#24) made this likely between its reads and its writes, so its Package writes now drop the old snapshot first. Every other write still has the problem.

**Blocks:** the MCP pull server (ADR-0004: the stdio process the harness spawns, #41), and any other long-lived process that reads what workers or other sessions write.

## Scheduled timer

ADR-0004 decides there is a scheduled timer, a systemd user timer or cron, that runs the periodic Packager and retries failed work. What exists so far: `experience-factory analyst run` analyses every Task still queued, retrying work a detached worker did not finish (#17). It exits non-zero and names each Task whose analysis failed; those Tasks stay queued. Still undecided:
- Who installs the timer: the Harness Adapter's installation (#39), a CLI command, or documentation the user follows.
- How often it runs.
- What it runs. The Packager run and `apply_trace_retention` have no CLI command yet. Options: one combined command (Analyst retries, the Packager, Trace retention), or one timer entry per job.
- Platforms other than Linux (launchd on macOS, Task Scheduler on Windows).
- What happens to a Task whose analysis fails on every run. Today it is retried on every run with no limit and no alert beyond the run's exit status.

**Blocks:** retrying failed analysis, periodic Packager runs, and Trace retention in a real installation.

## Experience Factory cost as Metrics

Token usage and cost are recorded per Analyst run, one analysis of one Task, per model actually used (#18). ADR-0005 also says they are Metrics in the system's own GQM plan, per run, per Task and per role, and that plan does not exist yet. Still undecided: which Goal and Questions they answer, how per-role cost is recorded once the Advisor and Packager make LLM calls, and how prices are kept current (the Anthropic adapter holds a price table; a model it cannot price records an unknown cost).

Recording cost per Task and as Metrics was moved out of the Analyst spec to the Self-evaluation spec (#6) in #78; spec #3 keeps only the per-run recording. The Packager makes model calls since #24 and records none of their usage yet.

**Blocks:** self-evaluation of what the Experience Factory costs (#6).

## Offline replay benchmark

ADR-0002 keeps offline replay as a complement to Holdouts. Open questions: which past Tasks form the benchmark, how a Task is replayed (environment snapshot, frozen repository revision), and how replay Outcomes are compared with live ones.

**Blocks:** controlled experiments beyond Holdouts.

## Excluding a value from a set-valued attribute

`docs/characterization-schema.md` matches set-valued attributes by membership: a scope allows a set of values and matches when any of the Project's or Task's values is allowed. Narrowing a scope to exclude a value (#4, #37: "its Applicability Scope excludes language `go`") is not defined under that rule. If exclusion only removes `go` from the allowed set, a Project with languages `{python, go}` still matches through `python` and keeps receiving the Package that failed in Go Projects. Options raised so far:
- Exclusion as removal from the allowed set (the polyglot Project still matches).
- Exclusion as a separate "none of" constraint: the scope fails if any of the values is excluded.
- Narrowing on the combination instead of the single value, e.g. scoping out Projects whose languages include both `python` and `go`.

**Blocks:** Applicability Scope narrowing (#37).

## Default Organization Goals

The standing Goals shipped by default (examples raised: "understand why Tasks fail", "reduce wasted tool calls"), with their Questions and Metrics.

**Blocks:** Analyst extraction on a fresh install; "no Goal, no Lesson" means nothing can be learned without at least one Goal.

## Numeric parameters

Values the design depends on but did not fix:
- Default Trace retention window (30 days proposed as a starting guess, to be calibrated from how long downstream signals take to arrive). Until one is chosen, a Project that has not set a window keeps its Traces whole (#16).
- Push budget per Task and the size of the slot for Lessons Learned
- Default recurrence threshold for promoting a Lesson Learned to a Candidate Package. Until a human sets one, nothing is promoted (#24).
- Number of Projects needed to promote a Package to Organization scope
- Default expiry window for Lessons Learned that stop recurring. Until a human sets one, none expires (#24).
- Age T after which a Validated Package must be re-validated
- Default Holdout fraction
- Thresholds for "measured effect" counting as positive, neutral or negative
- Timeout for the classify step at Task start (see `docs/characterization-schema.md`)

## Claude Code facts to verify

Before building the Claude Code Harness Adapter, confirm against current Claude Code documentation: the hook names (`SessionStart`, `PreToolUse`, `Stop`, `SessionEnd`), what input each hook receives (including the transcript path), the transcript format, how hooks inject context, and how plugins package hooks, MCP servers and skills.
