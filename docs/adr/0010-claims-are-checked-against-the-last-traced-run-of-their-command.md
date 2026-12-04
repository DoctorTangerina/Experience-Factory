# Claims are checked against the last traced run of their cited command

The Analyst checks each Evidence Pack claim against the Trace by comparing the commands the claim's evidence items cite with what the Trace recorded. The harness-neutral Trace schema has no event type for running a command. Instead, it records a command run as a tool call whose arguments hold the command as text under `command` and whose result is an object holding its integer `exit_code`. Every Harness Adapter converts its harness's command runs into that shape. A cited command is matched with the Trace's runs of the same command after scrubbing, and only its last run is compared. Each evidence item may state an `expected_exit_code`: the exit code that means its check passed, 0 if left out.

From that comparison:
- A PASS claim is contradicted when the command exited with any other code.
- A FAIL claim is contradicted when the command exited with the expected code.
- A PASS, FAIL, PARTIAL or UNKNOWN claim is a mismatch when the Trace never ran its command.
- A NOT_RUN or NOT_APPLICABLE claim is a mismatch in neither case.
- For any status, an evidence item that reports an exit code other than the last run's is a mismatch.

A mismatch is recorded per claim and evidence item, with its reasons. The Objective Metric computation `evidence_pack.claim_trace_mismatches` counts the claims with at least one mismatch (#19).

We chose a convention on tool calls because it costs Harness Adapters, the Trace encoding, scrubbing and retention nothing, and the shape is the one adapters already produced. Comparing the last run fits how agents work: they run a check, fix the code and run it again, and the claim reports on the final state. The expected exit code exists because not every check passes with 0: a search for leaked keys passes when it finds nothing, and such a check would otherwise make FAIL and PASS claims about it read backwards. NOT_RUN is taken at its word: a harness-neutral Trace cannot tell whether a run came before or after the change it would verify, so flagging every NOT_RUN claim whose command ran earlier would record false mismatches.

## Considered Options

- **A dedicated command-run event in the Trace schema**: explicit, but it changes the encoding, scrubbing, retention and every Harness Adapter. Rejected for now. It can be revisited if the convention proves too loose.
- **Compare any run, or every run**: comparing any run hides a final failure behind an earlier success. Comparing every run flags a check that failed before the fix it verifies. Rejected.
- **Exit code 0 always means the check passed**: simpler, but it misreads inverted checks. Rejected in favour of an optional expected exit code.
- **One finding per claim**: coarser. It loses which cited command did not match. Rejected. The Metric counts claims, not findings.

## Consequences

- A tool call with no integer `exit_code` in an object result is not a command run for the cross-check. A claim citing only such a run counts as citing a command the Trace never ran.
- The Evidence Pack's stored form gained `expected_exit_code` (version 2). Version 1 packs decode with 0.
- A Task is cross-checked once, by the first analysis that has its Evidence Pack and its whole Trace. A Task with no Evidence Pack, or whose Trace retention has reduced, is not cross-checked, and the mismatch Metric records no value for it.
- Comparing cited outputs, and how a NOT_RUN claim could be checked once the Trace marks changes, are left open (`docs/pending-decisions.md`).
- Amended in #78 (spec #3 code review follow-up): a claim citing an evidence id that names no evidence item in the Evidence Pack's manifest is a mismatch for that evidence id, whatever the claim's status, with its own reason (evidence not found). It counts toward the Metric like any other mismatch. Submitting the Evidence Pack still does not check the ids.
