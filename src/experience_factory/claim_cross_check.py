"""The claim/Trace cross-check: the Analyst's check of each Evidence Pack claim against what the
Trace recorded (#3, BS-002). Claims are assertions; the Trace shows what happened.

The Trace records a command run as a tool call whose arguments hold the command as text under
`command` and whose result is an object holding its integer `exit_code` (ADR-0010). A claim's
cited commands are the commands of the evidence items it cites, and each is compared with its last
run in the Trace. A claim citing an evidence item its Evidence Pack does not have is a mismatch too,
whatever its status. A mismatch is recorded per claim and evidence item, with every reason found.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from experience_factory.evidence_packs import ClaimStatus
from experience_factory.scrubbing import scrub_text
from experience_factory.traces import ToolCall

if TYPE_CHECKING:
    from experience_factory.evidence_packs import Claim, EvidenceItem, EvidencePack
    from experience_factory.traces import Trace


class MismatchReason(StrEnum):
    """Why an evidence item a claim cites does not match the Trace."""

    COMMAND_NOT_IN_TRACE = "command_not_in_trace"
    """The claim's status says a check ran (PASS, FAIL, PARTIAL or UNKNOWN), but the Trace records
    no run of the cited command."""

    STATUS_CONTRADICTED = "status_contradicted"
    """The cited command's last run contradicts the claim's status: a PASS claim's command exited
    with a code other than the expected one, or a FAIL claim's command exited with the expected
    one."""

    EXIT_CODE_MISREPORTED = "exit_code_misreported"
    """The evidence item reports an exit code other than the one its command's last run exited
    with, whatever the claim's status."""

    EVIDENCE_NOT_FOUND = "evidence_not_found"
    """The Evidence Pack has no evidence item with the id the claim cites, whatever the claim's
    status."""


@dataclass(frozen=True)
class ClaimTraceMismatch:
    """A claim/Trace mismatch: a recorded finding that evidence item `evidence_id`, cited by claim
    `claim_id`, does not match the Trace, for each of `reasons`.

    `command` is the cited command as the Trace would record it (scrubbed), None if the Evidence
    Pack has no such evidence item. `span` is the reference of the command's last run in the Trace
    and `traced_exit_code` its exit code, both None if there is no command or the Trace records no
    run of it.
    """

    claim_id: str
    evidence_id: str
    command: str | None
    reasons: tuple[MismatchReason, ...]
    span: str | None
    traced_exit_code: int | None


@dataclass(frozen=True)
class _Run:
    span: str
    exit_code: int


def cross_check(pack: EvidencePack, trace: Trace) -> tuple[ClaimTraceMismatch, ...]:
    """Every claim/Trace mismatch between `pack` and `trace`, in the order of the pack's claims and
    of the evidence each claim cites."""
    last_runs = _last_runs(trace)
    evidence = {item.id: item for item in pack.manifest.evidence}
    mismatches: list[ClaimTraceMismatch] = []
    for claim in pack.claims:
        for evidence_id in dict.fromkeys(claim.evidence_ids):
            item = evidence.get(evidence_id)
            if item is None:
                mismatches.append(
                    ClaimTraceMismatch(
                        claim_id=claim.id,
                        evidence_id=evidence_id,
                        command=None,
                        reasons=(MismatchReason.EVIDENCE_NOT_FOUND,),
                        span=None,
                        traced_exit_code=None,
                    )
                )
                continue
            if item.command is None:
                continue
            command = scrub_text(item.command)
            run = last_runs.get(command)
            reasons = _reasons(claim, item, run)
            if reasons:
                mismatches.append(
                    ClaimTraceMismatch(
                        claim_id=claim.id,
                        evidence_id=item.id,
                        command=command,
                        reasons=reasons,
                        span=None if run is None else run.span,
                        traced_exit_code=None if run is None else run.exit_code,
                    )
                )
    return tuple(mismatches)


_CLAIMS_A_CHECK_RAN = frozenset(
    {ClaimStatus.PASS, ClaimStatus.FAIL, ClaimStatus.PARTIAL, ClaimStatus.UNKNOWN}
)
"""The statuses that say a check ran. A NOT_RUN claim is taken at its word even if its command ran,
since a harness-neutral Trace cannot tell whether it ran after the change it would verify (#19)."""


def _reasons(claim: Claim, item: EvidenceItem, run: _Run | None) -> tuple[MismatchReason, ...]:
    if run is None:
        if claim.status in _CLAIMS_A_CHECK_RAN:
            return (MismatchReason.COMMAND_NOT_IN_TRACE,)
        return ()
    reasons: list[MismatchReason] = []
    passed = run.exit_code == item.expected_exit_code
    if (claim.status is ClaimStatus.PASS and not passed) or (
        claim.status is ClaimStatus.FAIL and passed
    ):
        reasons.append(MismatchReason.STATUS_CONTRADICTED)
    if item.exit_code is not None and item.exit_code != run.exit_code:
        reasons.append(MismatchReason.EXIT_CODE_MISREPORTED)
    return tuple(reasons)


def _last_runs(trace: Trace) -> dict[str, _Run]:
    """The last run of each command the Trace records, by command."""
    runs: dict[str, _Run] = {}
    for span in trace.spans:
        event = span.event
        if not isinstance(event, ToolCall):
            continue
        command = event.arguments.get("command")
        result = event.result
        if not isinstance(command, str) or not isinstance(result, dict):
            continue
        exit_code = result.get("exit_code")
        if isinstance(exit_code, int) and not isinstance(exit_code, bool):
            runs[command] = _Run(span=span.reference, exit_code=exit_code)
    return runs
