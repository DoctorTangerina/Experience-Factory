# Objective Metrics name a built-in computation, whose meaning never changes

An Objective Metric is computed by deterministic code, and its definition says which code by naming a built-in computation by its id, such as `trace.tool_calls` (the number of tool calls in the Task's Trace). The computation is part of the Metric's definition alongside its text, kind, rubric and judge. Changing it therefore creates a new Metric version, and a definition that names an id the core has no code for is refused. An Objective Metric that names no computation is kept in the GQM plan but not extracted. Once an id is in use, its meaning is frozen: the code behind it may be fixed to do what the id always said it does, but never changed to measure something else. A different measurement gets a new id. A human moves Metrics to it by redefining them, which creates new versions as with any other definition change.

We chose this because the Analyst needs to know what code to run for each Objective Metric, and recorded values must never be silently reinterpreted (#1). Naming the computation in the definition puts what is measured into the same versioning as everything else that defines a Metric. Freezing each id's meaning closes the gap that remains: the id is versioned with the Metric, but the code behind it is not. If that code could change meaning, every Metric naming the id would quietly measure something new, and Data Packages would mix values from two instruments under one Metric version. This is the same reasoning ADR-0005 applies to a Judged Metric's judge.

## Considered Options

- **Look the computation up by the Metric's name**: no change to the definition, but the name is not part of the definition, so a redefinition would not track what is actually computed. Rejected.
- **Look the computation up by the definition text**: a change to the text does create a new version, but any rewording breaks the match. Rejected.
- **Versioned ids** (`trace.tool_calls@1`, then `@2`): explicit, but every old version's code must stay in the codebase indefinitely. Rejected in favour of new ids, which achieve the same with less ceremony.
- **Record the code version with each value**: ids stay simple, and values from different code can be told apart, but the change happens silently and has to be caught in analysis. It also changes the Data Package schema. Rejected.

## Consequences

- Computations are part of the core (`objective_metrics.py`), each documented with what its id measures. Adding one is a code change, reviewed like any other.
- Changing what an existing computation measures is a review failure, not a configuration change. The new measurement goes under a new id, and the old id keeps its code.
- A fix that makes a computation do what its id always said it does is allowed. Values recorded before the fix stay as they were recorded.
- Data Package exports carry the computation of each value's Metric version (`metric_computation`), so analysis outside the system can see what code measured it.
