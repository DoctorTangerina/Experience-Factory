# Lessons that recur are promoted unless the Analyst found a Trace to contradict them

On its periodic run, the Packager asks a model which Lessons Learned of one Project say the same, and which repeat a Candidate or Validated Package the Project already has. Code does the counting: a lesson recurs in as many distinct Tasks as its Lessons Learned came from.

Contradictions come from the Analyst. Each time it analyses a Task, it asks a model which of the Project's Lessons Learned the Task's Trace contradicts, in one call of its own. Code keeps a contradiction only if it names one of those lessons and cites a span of that Trace. Contradictions are the Analyst's findings and stay out of the Experience Base (ADR-0001). The Packager reads them, and one is enough to keep a lesson from being promoted. It still counts after retention removes the spans.

Promotion writes a new Candidate Package that combines the lessons' evidence, Goals and Tasks, and the lessons become Superseded by it. A lesson that repeats an existing Package becomes Superseded by that Package. A lesson that no other Task has repeated within the expiry window becomes Retired with the reason "did not recur", whether it never recurred or recurred without being promoted.

The comparison and the Trace check each have their own Step Model. The recurrence threshold and the expiry window are Organization-wide settings with no default. A rule with a missing setting does not run, and nothing is promoted while the Trace check has no model (#24).

We compare with a model because Tasks word the same lesson differently, so matching text would almost never find a recurrence. Counting stays in code because the foundation model never computes numbers (#4). The Trace check is separate from the Lesson Learned proposal because showing the proposal step the Project's lessons would make it repeat them, and a recurrence must be independent.

## Considered Options

- **The Packager checks every Trace of the Project when a lesson is about to be promoted**: also covers Traces older than the lesson, but costs one call per Trace for each promotion and misses what retention has removed. Built first, then replaced before it was merged.
- **Check only the Traces the lesson came from**: cheaper, but contradictions are likeliest in other Tasks. Rejected.
- **Let opposing lessons stand in for contradiction**: no extra calls, but it reads no Traces and misses what was never proposed as a lesson. Rejected.
- **Turn one of the lessons into the Candidate Package**: fewer Packages, but a stored Package would have to be rewritten with the others' evidence. Rejected.

## Consequences

- Each analysis costs one more model call when the Project has Lessons Learned, and its tokens count towards the Analyst run. Each periodic Packager run costs one comparison call per Project with lessons to compare.
- A Trace is checked only against the lessons admitted before its Task was analysed. Earlier Traces are checked only if their Task is analysed again.
- Retiring a Package because the Analyst's evidence keeps contradicting it (#36) can extend the same check to Candidate and Validated Packages.
- A lesson of type Product or Management is not promoted, because those Packages come in a later milestone (ADR-0003). The Packager may retype it as Process or Tool.
- A failure in one Project does not hold up the others. The run reports it at the end, and the next run tries again.
