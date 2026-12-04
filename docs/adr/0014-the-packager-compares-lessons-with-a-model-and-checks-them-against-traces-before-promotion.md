# The Packager compares lessons with a model and checks them against Traces before promotion

On its periodic run, the Packager asks a model which Lessons Learned of one Project say the same, and which repeat a Candidate or Validated Package the Project already has. Code does the counting: a lesson recurs in as many distinct Tasks as its Lessons Learned came from. Once a lesson reaches the recurrence threshold, the Packager checks it against the Trace of every ended Task in the Project, one model call per Trace, or against what retention kept of it. One contradiction keeps it a Lesson Learned. The spans that contradict it are recorded, so it still counts after retention removes them.

Promotion writes a new Candidate Package that combines the lessons' evidence, Goals and Tasks, and the lessons become Superseded by it. A lesson that repeats an existing Package becomes Superseded by that Package. A lesson that no other Task has repeated within the expiry window becomes Retired with the reason "did not recur", whether it never recurred or recurred without being promoted.

The comparison and the Trace check each have their own Step Model. The recurrence threshold and the expiry window are Organization-wide settings with no default. A rule with a missing setting does not run (#24).

We compare with a model because Tasks word the same lesson differently, so matching text would almost never find a recurrence. Counting stays in code because the foundation model never computes numbers (#4).

## Considered Options

- **The Analyst checks each Task's Trace against the Project's lessons**: one call per analysis, usually on a whole Trace, but it adds a step to every analysis and misses Traces analysed before the lesson was admitted. Rejected.
- **Check only the Traces the lesson came from**: cheaper, but contradictions are likeliest in other Tasks. Rejected.
- **Let opposing lessons stand in for contradiction**: no extra calls, but it reads no Traces and misses what was never proposed as a lesson. Rejected.
- **Turn one of the lessons into the Candidate Package**: fewer Packages, but a stored Package would have to be rewritten with the others' evidence. Rejected.

## Consequences

- A promotion costs one model call per ended Task in the Project that still has spans. Each periodic run also costs one comparison call per Project with lessons to compare.
- A contradiction in spans that retention removed before the check is missed.
- A lesson of type Product or Management is not promoted, because those Packages come in a later milestone (ADR-0003). The Packager may retype it as Process or Tool.
- A failure in one Project does not hold up the others. The run reports it at the end, and the next run tries again.
