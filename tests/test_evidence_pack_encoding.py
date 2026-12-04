"""The stored form of an Evidence Pack (#19): a pack stored before evidence items carried an
expected exit code still decodes, each item expecting exit code 0.

Driven at the encoding seam, since a stored pack cannot be written in an older form through the
core public API."""

from experience_factory import ClaimStatus, EvidenceItem
from experience_factory.evidence_packs import decode_pack

# A pack exactly as the core stored it before evidence items carried an expected exit code.
STORED_PACK = """{"version": 1,
 "claims": [{"id": "CLM-001", "requirement": "The flaky test passes", "status": "PASS",
             "evidence_ids": ["EVD-001"], "source": null, "verification": null}],
 "plan": {"conceptual_plan": "Fix the race", "executed_approach": "Fixed the race",
          "deviations": []},
 "rationale": {"approach_taken": "Fix the race", "rejected_alternatives": [], "trade_offs": []},
 "exploration_archive": [],
 "risks": {"risks": [], "assumptions": [], "limitations": [], "incomplete_work": [],
           "missing_evidence": [], "follow_up_work": []},
 "manifest": {"overall_status": "PASS", "producer": "claude-code", "generated_at": null,
              "evidence": [{"id": "EVD-001", "category": "test", "status": "PASS",
                            "claim_ids": ["CLM-001"], "pointer": null,
                            "command": "uv run pytest", "exit_code": 0, "sha256": null}]},
 "coding_profile": null}"""


def test_an_evidence_item_stored_before_expected_exit_codes_expects_exit_code_0() -> None:
    assert decode_pack(STORED_PACK).manifest.evidence == (
        EvidenceItem(
            id="EVD-001",
            category="test",
            status=ClaimStatus.PASS,
            claim_ids=("CLM-001",),
            command="uv run pytest",
            exit_code=0,
            expected_exit_code=0,
        ),
    )
