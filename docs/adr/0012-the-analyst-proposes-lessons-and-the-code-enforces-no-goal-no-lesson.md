# The Analyst proposes Lessons Learned, and its code enforces "no Goal, no Lesson"

The Analyst asks for candidate lessons in one bounded, structured LLM call per analysis, made through the foundation-model boundary. The model is the Organization's setting for the Lesson Learned proposal step (ADR-0005). While none is set, no lesson is proposed and the analysis still completes. The call gets the selected Goals in force, the Task's Metric values for them, the Trace (or what retention kept of it), the Evidence Pack, the claim/Trace mismatches, the downstream signals, and the Outcome assessments that same analysis just made.

The model only suggests. The Analyst's code decides what is proposed. A candidate keeps only its links to the Task's selected Goals in force, at the versions the Task selected. It keeps only the citations that name a span of the Task's Trace (`<task id>#span-<n>`) or a claim of its Evidence Pack (`<task id>#claim-<claim id>`). A candidate left with no Goal or no citation is not proposed. The tentative type must be Product, Process, Tool or Management. A Relationship type or a Data type is invalid model output, and like any invalid output it fails the analysis.

Every completed analysis records its own proposals, together with the Outcome's next revision, after everything else and all at once. Earlier proposals are kept. A failed analysis records neither. Proposals stay out of the Experience Base until the Packager admits them (ADR-0001). Until then, Trace retention keeps the spans they cite (#21).

We enforce the rule in code rather than trust the prompt, because "no Goal, no Lesson" is how GQM filters what gets captured (ADR-0003), and an instruction to a model is a request, not a guarantee. Citations are checked for the same reason. A lesson that cites a span the Trace never had can't be traced back to anything, and retention would keep nothing for it. Proposal types are limited to the four that are written, because ADR-0003 says Relationship Packages are computed from Data Packages and never written by an LLM, and Data Packages are the Analyst's extraction, not a lesson. Proposing on every analysis matches how the Outcome is revised: a revert or a reopened Task is new material a lesson can come from, and the Packager, which already has to spot the same lesson recurring across Tasks, is the one to merge duplicates. Retention keeps spans cited by proposals awaiting admission, because otherwise a lesson proposed just before its Trace ages out would lose its evidence before the Packager ever saw it.

## Considered Options

- **Trust the model to link Goals and cite evidence**: simpler, but the capture filter would depend on the prompt. Rejected.
- **Drop the whole candidate when any link or citation is invalid**: stricter, but it throws away a lesson because of one bad reference. Rejected: invalid parts are dropped, and the candidate goes only if nothing valid is left.
- **Allow all six package types, and let the Packager retype**: what the spec first said, but it invites the LLM to write Relationship and Data Packages, which ADR-0003 rules out. Rejected.
- **Drop a candidate of a disallowed type instead of failing**: gentler, but the output schema already restricts the type, so such an answer is a broken response, treated like any other invalid output. Rejected.
- **Propose once, from the first analysis with the whole Trace** (as the claim cross-check does): avoids duplicates, but ignores what a revert teaches. Rejected.
- **One call per Goal** (as the Outcome step does): costs more, and a lesson serving two Goals would be proposed twice. Rejected.
- **Leave retention unchanged until the Packager admits proposals**: simpler, but evidence can be lost before admission. Rejected.

## Consequences

- Each analysis costs one more model call when the step has a model. Its tokens count towards the Analyst run.
- A proposal awaits admission until the Packager admits or declines it. Once it is admitted, the Lesson Learned's own citations keep its spans. The Packager declines a proposal whose Goals are all out of force by then, since "no Goal, no Lesson" holds at admission too, and retention stops keeping the spans it cites (#23).
- A Task with no recorded start, or whose selected Goals are all out of force, gets no proposals.
- Re-analyses can propose the same lesson again. The Packager admits each proposal as its own Lesson Learned (#23), and has to count them as one Task, not as a recurrence across Tasks.
