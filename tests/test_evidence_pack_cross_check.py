"""BS-002: the Analyst checks each Evidence Pack claim against the Trace and records claim/Trace
mismatches, which are available as a Metric. Driven through the core public API: a Harness Adapter
hands over the Trace and Evidence Pack and ends the Task, the Analyst runs, and the test inspects
the mismatches the core exposes.

The Trace records a command run as a tool call whose arguments hold the `command` and whose result
holds its `exit_code` (decided in #19)."""

from dataclasses import replace

import pytest

from experience_factory import (
    Claim,
    ClaimStatus,
    EvidenceItem,
    EvidencePack,
    Goal,
    Manifest,
    Metric,
    MetricKind,
    MismatchReason,
    PlanLedger,
    Prompt,
    Rationale,
    RisksAndAssumptions,
    Task,
    ToolCall,
    TraceSegment,
)
from tests.support import (
    ArrangeableExperienceBase,
    FakeHarnessAdapter,
    define_project_goal,
    open_started_task,
)

RUN_TESTS = "uv run pytest"


def _run(command: str, exit_code: int) -> ToolCall:
    """A command run as the Trace records it."""
    return ToolCall(
        tool="bash", arguments={"command": command}, result={"exit_code": exit_code, "stdout": ""}
    )


def _evidence(
    evidence_id: str,
    command: str | None,
    *,
    expected_exit_code: int = 0,
    exit_code: int | None = None,
) -> EvidenceItem:
    return EvidenceItem(
        id=evidence_id,
        category="test",
        status=ClaimStatus.PASS,
        claim_ids=("CLM-001",),
        command=command,
        exit_code=exit_code,
        expected_exit_code=expected_exit_code,
    )


def _pack(status: ClaimStatus, *evidence: EvidenceItem) -> EvidencePack:
    """An Evidence Pack with one claim, CLM-001, of `status`, citing every item of `evidence`."""
    return EvidencePack(
        claims=(
            Claim(
                id="CLM-001",
                requirement="The flaky test passes",
                status=status,
                evidence_ids=tuple(item.id for item in evidence),
            ),
        ),
        plan=PlanLedger(conceptual_plan="Fix the race", executed_approach="Fixed the race"),
        rationale=Rationale(approach_taken="Fix the race"),
        exploration_archive=(),
        risks=RisksAndAssumptions(),
        manifest=Manifest(overall_status=status, producer="claude-code", evidence=evidence),
    )


def _analysed_task(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    *,
    pack: EvidencePack,
    runs: tuple[ToolCall, ...],
) -> Task:
    """A started Task whose Trace holds `runs` and whose Evidence Pack is `pack`, ended and
    analysed."""
    goal = define_project_goal(experience_base)
    task = open_started_task(experience_base, goal_ids=[goal.id])
    adapter.hand_over(task, TraceSegment(events=(Prompt("Fix the flaky test"), *runs)))
    adapter.submit(task, pack)
    adapter.end_task(task)
    experience_base.run_analyst(task.id)
    return task


def _mismatch_metric(experience_base: ArrangeableExperienceBase) -> tuple[Goal, Metric]:
    """The Objective Metric "claims mismatching the Trace", and the Goal it measures."""
    goal = define_project_goal(experience_base, issue="unverified claims")
    question = experience_base.add_question(
        goal.id, text="How often do the Project Agent's claims mismatch the Trace?"
    )
    metric = experience_base.add_metric(
        question.id,
        name="claims mismatching the Trace",
        definition="Number of Evidence Pack claims with at least one claim/Trace mismatch.",
        kind=MetricKind.OBJECTIVE,
        computation="evidence_pack.claim_trace_mismatches",
    )
    return goal, metric


# BS-002: Claims are checked against the Trace


def test_a_pass_claim_whose_cited_command_failed_in_the_trace_is_a_mismatch(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.PASS, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=1),),
    )

    [mismatch] = experience_base.claim_trace_mismatches(task.id)
    assert (mismatch.claim_id, mismatch.evidence_id) == ("CLM-001", "EVD-001")
    assert mismatch.reasons == (MismatchReason.STATUS_CONTRADICTED,)


def test_a_pass_claim_whose_cited_command_succeeded_in_the_trace_is_consistent(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.PASS, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=0),),
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


def test_a_pass_claim_whose_cited_command_exited_with_its_expected_non_zero_code_is_consistent(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    find_leaked_keys = "rg --quiet 'sk-ant-' src"
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.PASS, _evidence("EVD-001", find_leaked_keys, expected_exit_code=1)),
        runs=(_run(find_leaked_keys, exit_code=1),),
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


def test_a_fail_claim_whose_cited_command_exited_with_its_expected_code_is_a_mismatch(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.FAIL, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=0),),
    )

    [mismatch] = experience_base.claim_trace_mismatches(task.id)
    assert (mismatch.claim_id, mismatch.evidence_id) == ("CLM-001", "EVD-001")
    assert mismatch.reasons == (MismatchReason.STATUS_CONTRADICTED,)


def test_a_fail_claim_whose_cited_command_exited_with_another_code_is_consistent(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.FAIL, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=1),),
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


def test_only_the_last_run_of_a_cited_command_is_compared(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.PASS, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=1), _run(RUN_TESTS, exit_code=0)),
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


@pytest.mark.parametrize(
    "status", [ClaimStatus.PASS, ClaimStatus.FAIL, ClaimStatus.PARTIAL, ClaimStatus.UNKNOWN]
)
def test_a_claim_citing_a_command_the_trace_never_ran_is_a_mismatch(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter, status: ClaimStatus
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(status, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run("uv run ruff check", exit_code=0),),
    )

    [mismatch] = experience_base.claim_trace_mismatches(task.id)
    assert (mismatch.claim_id, mismatch.evidence_id) == ("CLM-001", "EVD-001")
    assert mismatch.reasons == (MismatchReason.COMMAND_NOT_IN_TRACE,)
    assert (mismatch.span, mismatch.traced_exit_code) == (None, None)


@pytest.mark.parametrize(
    ("status", "exit_code"),
    [
        (ClaimStatus.PARTIAL, 0),
        (ClaimStatus.PARTIAL, 1),
        (ClaimStatus.UNKNOWN, 0),
        (ClaimStatus.UNKNOWN, 1),
    ],
)
def test_a_partial_or_unknown_claim_is_not_contradicted_by_its_commands_exit_code(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    status: ClaimStatus,
    exit_code: int,
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(status, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=exit_code),),
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


@pytest.mark.parametrize(
    ("status", "runs"),
    [
        (ClaimStatus.NOT_RUN, (_run(RUN_TESTS, exit_code=0),)),
        (ClaimStatus.NOT_RUN, ()),
        (ClaimStatus.NOT_APPLICABLE, (_run(RUN_TESTS, exit_code=1),)),
        (ClaimStatus.NOT_APPLICABLE, ()),
    ],
    ids=["not-run-ran", "not-run-never-ran", "not-applicable-ran", "not-applicable-never-ran"],
)
def test_a_not_run_or_not_applicable_claim_is_not_contradicted_by_whether_its_command_ran(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    status: ClaimStatus,
    runs: tuple[ToolCall, ...],
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(status, _evidence("EVD-001", RUN_TESTS)),
        runs=runs,
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


def test_an_evidence_item_that_misreports_its_commands_exit_code_is_a_mismatch(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.UNKNOWN, _evidence("EVD-001", RUN_TESTS, exit_code=0)),
        runs=(_run(RUN_TESTS, exit_code=2),),
    )

    [mismatch] = experience_base.claim_trace_mismatches(task.id)
    assert (mismatch.claim_id, mismatch.evidence_id) == ("CLM-001", "EVD-001")
    assert mismatch.reasons == (MismatchReason.EXIT_CODE_MISREPORTED,)
    assert mismatch.traced_exit_code == 2


def test_a_mismatch_names_the_evidence_item_it_was_found_in(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    run_linter = "uv run ruff check"
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(
            ClaimStatus.PASS, _evidence("EVD-001", RUN_TESTS), _evidence("EVD-002", run_linter)
        ),
        runs=(_run(RUN_TESTS, exit_code=0), _run(run_linter, exit_code=1)),
    )

    [mismatch] = experience_base.claim_trace_mismatches(task.id)
    assert (mismatch.claim_id, mismatch.evidence_id) == ("CLM-001", "EVD-002")
    assert mismatch.command == run_linter
    assert (mismatch.span, mismatch.traced_exit_code) == (f"{task.id}#span-3", 1)


def test_a_claim_citing_no_command_is_not_checked(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.PASS, _evidence("EVD-001", command=None)),
        runs=(),
    )

    assert experience_base.claim_trace_mismatches(task.id) == []


@pytest.mark.parametrize("status", list(ClaimStatus))
def test_a_claim_citing_an_evidence_item_the_evidence_pack_does_not_have_is_a_mismatch(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter, status: ClaimStatus
) -> None:
    claim = Claim(
        id="CLM-001",
        requirement="The flaky test passes",
        status=status,
        evidence_ids=("EVD-404", "EVD-404"),
    )
    task = _analysed_task(
        experience_base,
        adapter,
        pack=replace(_pack(status), claims=(claim,)),
        runs=(_run(RUN_TESTS, exit_code=0),),
    )

    [mismatch] = experience_base.claim_trace_mismatches(task.id)
    assert (mismatch.claim_id, mismatch.evidence_id) == ("CLM-001", "EVD-404")
    assert mismatch.reasons == (MismatchReason.EVIDENCE_NOT_FOUND,)
    assert (mismatch.command, mismatch.span, mismatch.traced_exit_code) == (None, None, None)


def test_claim_trace_mismatches_are_available_as_a_metric(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal, metric = _mismatch_metric(experience_base)
    task = open_started_task(experience_base, goal_ids=[goal.id])
    adapter.hand_over(
        task,
        TraceSegment(events=(_run(RUN_TESTS, exit_code=1), _run("uv run ruff check", 0))),
    )
    consistent = _evidence("EVD-001", "uv run ruff check")
    failed_twice = (_evidence("EVD-002", RUN_TESTS), _evidence("EVD-003", RUN_TESTS))
    never_ran = _evidence("EVD-004", "uv run pyright")
    adapter.submit(
        task,
        replace(
            _pack(ClaimStatus.PASS, consistent, *failed_twice, never_ran),
            claims=(
                Claim(
                    id="CLM-001",
                    requirement="Lint is clean",
                    status=ClaimStatus.PASS,
                    evidence_ids=("EVD-001",),
                ),
                Claim(
                    id="CLM-002",
                    requirement="Tests pass",
                    status=ClaimStatus.PASS,
                    evidence_ids=("EVD-002", "EVD-003"),
                ),
                Claim(
                    id="CLM-003",
                    requirement="Types check",
                    status=ClaimStatus.PASS,
                    evidence_ids=("EVD-004",),
                ),
            ),
        ),
    )
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert (record.task_id, record.metric.id, record.value) == (task.id, metric.id, 2)


def test_a_claim_citing_several_missing_evidence_items_counts_once_in_the_metric(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal, _ = _mismatch_metric(experience_base)
    task = open_started_task(experience_base, goal_ids=[goal.id])
    claim = Claim(
        id="CLM-001",
        requirement="The flaky test passes",
        status=ClaimStatus.NOT_RUN,
        evidence_ids=("EVD-404", "EVD-405"),
    )
    adapter.submit(task, replace(_pack(ClaimStatus.NOT_RUN), claims=(claim,)))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert len(experience_base.claim_trace_mismatches(task.id)) == 2
    assert [record.value for record in experience_base.data_package_records()] == [1]


def test_a_task_with_no_evidence_pack_gets_no_value_for_claim_trace_mismatches(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal, _ = _mismatch_metric(experience_base)
    task = open_started_task(experience_base, goal_ids=[goal.id])
    adapter.hand_over(task, TraceSegment(events=(_run(RUN_TESTS, exit_code=0),)))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert [run.completed for run in experience_base.analyst_runs()] == [True]
    assert experience_base.data_package_records() == []


# A Task ended again after a reopening (interim rule; docs/pending-decisions.md)


def test_a_task_analysed_again_keeps_the_mismatches_its_first_cross_check_recorded(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = _analysed_task(
        experience_base,
        adapter,
        pack=_pack(ClaimStatus.PASS, _evidence("EVD-001", RUN_TESTS)),
        runs=(_run(RUN_TESTS, exit_code=1),),
    )
    first = experience_base.claim_trace_mismatches(task.id)
    adapter.start_session(continues=task)
    adapter.hand_over(task, TraceSegment(events=(_run(RUN_TESTS, exit_code=0),)))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert experience_base.claim_trace_mismatches(task.id) == first
