# Outcomes are rated per Goal by the Organization's Outcome model, and revised, not overwritten

The Analyst infers a Task's Outcome as one assessment per selected Goal in force. Each assessment rates the Task `positive`, `mixed` or `negative` for that Goal. It gives a brief reasoning, names the Trace spans, Evidence Pack claims and downstream signals it rests on, and records its source (`inferred` for now) and the model that actually produced it. Each assessment is one bounded, structured LLM call through the foundation-model boundary. Its input is the Goal at the version the Task selected, the Task's Metric values for that Goal, the Trace, the Evidence Pack, the claim/Trace mismatches, the downstream signals and the previous assessment for the Goal. The model is the Organization's setting for the Outcome step (ADR-0005). While none is set, no Outcome is assessed and the analysis still completes.

Every completed analysis records the Outcome's next revision, numbered from 1, after everything else and all at once. Earlier revisions are kept. A downstream signal, a revert for now, is reported through the core public API for a Task that has ended at least once. Reporting it queues the Task for the Analyst and starts its worker, so the re-analysis revises the Outcome and names the signals it took into account. Unlike Metric extraction, the Outcome step also runs on a Trace that retention has reduced, from what was kept (#20).

We chose an LLM step because deterministic rules over Trace and downstream signals cannot tell Goals apart: every Goal would get the same verdict, and "per Goal" would mean nothing. A fixed three-level scale is coarse on purpose. The Packager's validation and self-evaluation compare Outcomes across Tasks and models, and three levels are easier to keep consistent than a fine score. The scale mirrors the positive, neutral or negative effect a Package is validated or retired on. The model is an Organization-level setting, not chosen per Harness Adapter, for the reason ADR-0005 gives for judges: an Outcome is a measurement, and choosing its model per harness would confound comparing harnesses with comparing models. Revisions are kept rather than overwritten so the Packager and a human can see what changed an Outcome and when, and so a Package validated on an earlier revision can be traced back to it.

## Considered Options

- **Deterministic rules** (end state, errors and mismatches give the rating, and a revert makes it negative): free and repeatable, but the same verdict for every Goal. Rejected.
- **A score from 0 to 1, or a five-level scale**: finer, but harder to keep calibrated across models and revisions. Rejected for now.
- **The Outcome model passed when opening the Experience Base**: simpler, but not stored with the Organization, and easy to change without anyone noticing. Rejected.
- **A revert forces a negative rating**: simple, but a reverted change may not bear on every Goal, for example a Goal about tool calls. Rejected. The model weighs the signal per Goal.
- **Overwrite the Outcome on revision**: simpler, but it loses the history the Packager and a human audit against. Rejected.

## Consequences

- Each analysis costs one model call per selected Goal in force. The tokens count towards its Analyst run.
- Changing the Outcome model changes the instrument. Every assessment records the model that produced it, so assessments by different models can be told apart.
- A Task with no recorded start, or whose selected Goals are all out of force, gets no Outcome. Organization Goals are not assessed until the Analyst answers them (`docs/pending-decisions.md`).
- The spans an assessment cites are not kept by Trace retention, which keeps only the spans that live Lessons Learned and Packages cite. A revision after retention relies on the previous assessment's reasoning instead.
- Human judgment, which weighs more than inference, and downstream signals other than a revert are left open (`docs/pending-decisions.md`).
- Amended in #78 (spec #3 code review follow-up): the code, not the model, decides which citations an assessment keeps. It keeps those naming a span of the Task's Trace (what retention kept, once reduced), a claim of its Evidence Pack or one of its downstream signals (`<task id>#signal-<n>`, counted from 1 in reporting order), and drops the rest. An assessment left with no citation is still recorded.
