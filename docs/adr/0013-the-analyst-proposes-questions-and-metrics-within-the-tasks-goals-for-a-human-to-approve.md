# The Analyst proposes Questions and Metrics within the Task's Goals, for a human to approve

When the Analyst finds a pattern in a finished Task that no Metric in force can measure, it may propose a Question or a Metric for it. It asks in one bounded, structured LLM call per analysis, made through the foundation-model boundary. The model is the Organization's setting for the GQM proposal step (ADR-0005). While none is set, nothing is proposed to the GQM plan and the analysis still completes. The call gets what the Lesson Learned step gets (ADR-0012), plus each selected Goal's Questions and Metrics in force and the built-in computations an Objective Metric may name (ADR-0009).

The model only suggests. The Analyst's code decides what is proposed. A proposal is either one Metric for a Question in force of the Task's selected Goals in force, or a new Question for one of those Goals with at least one Metric. Any other target drops the proposal. Each proposal states the pattern it found and cites Trace spans (`<task id>#span-<n>`) or Evidence Pack claims (`<task id>#claim-<claim id>`). Citations that name nothing in the Task are dropped, and a proposal left with none is not proposed. A Judged Metric with a blank rubric is dropped, and a Question left with no Metric is not proposed. A Metric that repeats the name of a Metric of the same Question, or a Question that repeats the text of a Question of the same Goal, is dropped. That holds whatever the earlier element's approval state, rejected included, and whether it came from the plan or from earlier in the same answer. Names and texts are compared ignoring case and surrounding whitespace.

A proposed Judged Metric's judge is the GQM proposal step's model. A human who wants another judge redefines the Metric before approving it, and the new version stays proposed. An Objective Metric names one of the built-in computations or none. The output schema lists the known computations, so an unknown one is invalid model output, and like any invalid output it fails the analysis.

The proposed Questions and Metrics enter the GQM plan as proposed and stay out of force until a human approves them. Each proposal records its Task, its rationale, its citations, the model that made it and when. The core lists a Task's proposals (`gqm_proposals`) and tells any element's approval state (`approval_state`). Proposals are written with the Outcome's next revision and the Lesson Learned proposals, after everything else and in one transaction, so a failed analysis proposes nothing. Every completed analysis makes its own proposals, and earlier ones are kept. Trace retention does not keep spans for them.

The plan is how the Experience Factory decides what to learn, so the Analyst may only propose to it (the GQM plan spec, #1). Keeping proposals within the Task's own Goals in force is the GQM version of "no Goal, no Lesson" (ADR-0012): the Analyst has evidence about those Goals only, and a proposal for any other Goal would rest on nothing it saw. Rules are enforced in code because an instruction to a model is a request, not a guarantee. Repeats are dropped, rejected ones included, because the human's attention is the scarce resource here: without the check, every re-analysis would ask again about a Metric the human already turned down. The judge comes from the Organization's setting rather than from the model's answer, because the judge is part of the Metric's definition and a measurement instrument (ADR-0006). An LLM choosing its own instrument would make Judged values incomparable across proposals.

## Considered Options

- **Metrics only, no new Questions**: simpler, but a pattern that none of a Goal's Questions asks about could never be proposed. Rejected.
- **The model names the judge**: flexible, but it lets the proposing model pick measurement instruments, and a provider or model name would have to be checked against what the Organization can call. Rejected.
- **Only Objective Metrics can be proposed**: avoids choosing a judge, but most patterns an LLM notices need judgment to measure. Rejected.
- **Allow repeats, and let the human reject them**: no comparison rule needed, but rejected proposals return after every revert or reopened Task. Rejected.
- **Propose once per Task**, from the first analysis with the whole Trace: no repeats, but ignores what a revert shows. Rejected.
- **Keep the spans proposals cite through Trace retention**, as Lesson Learned proposals do: the citations would always resolve, but they are there for the human's decision, not for reuse, and keeping spans for every proposal the human never answers would let retention grow without bound. Rejected.

## Consequences

- Each analysis costs one more model call when the step has a model. Its tokens count towards the Analyst run.
- An approved Objective Metric that names no computation is in force but not extracted until someone adds a computation for it and redefines the Metric to name it (ADR-0009).
- The human-facing interface for approvals is still deferred (docs/pending-decisions.md). Until then a human finds the Analyst's proposals per Task through the core public API.
- Name comparison is textual. Two Metrics that measure the same thing under different names both reach the human.
