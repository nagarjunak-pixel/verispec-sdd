"""Tests for ReproCue subsystem FSM witness synthesis and external test-completion boundary gates."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from verispec.api import create_app
from verispec.compiler import compile_spec_markdown
from verispec.demo import BUGGY_ERP_ORDER_SPEC, GOVERNED_ERP_ORDER_SPEC
from verispec.verifier.repro_cue_fsm import (
    ExternalTestReceipt,
    synthesize_repro_cue_witness,
    verify_external_test_completion,
)


def test_repro_cue_witness_inferred_partial_full_and_unreachable() -> None:
    governed = compile_spec_markdown(GOVERNED_ERP_ORDER_SPEC)

    init_rep = synthesize_repro_cue_witness(governed, governed.initial_state)
    assert init_rep.status == "INITIAL_IS_TARGET"
    assert init_rep.hop_count == 0

    inferred = synthesize_repro_cue_witness(governed, "COMPLETED", observed_events=())
    assert inferred.reachable is True
    assert inferred.status == "STATICALLY_INFERRED"
    assert inferred.inferred_edges == inferred.hop_count

    first_evt = inferred.edges[0].event
    partial = synthesize_repro_cue_witness(
        governed, "COMPLETED", observed_events=["noise_event", first_evt]
    )
    assert partial.status == "PARTIALLY_WITNESSED"
    assert partial.witnessed_edges == 1

    all_evts = [e.event for e in inferred.edges]
    full = synthesize_repro_cue_witness(governed, "COMPLETED", observed_events=all_evts)
    assert full.status == "FULLY_WITNESSED"
    assert full.witness_coverage_ratio == 1.0

    buggy = compile_spec_markdown(BUGGY_ERP_ORDER_SPEC)
    unreach = synthesize_repro_cue_witness(buggy, "LEGACY_REFUNDED")
    assert unreach.reachable is False
    assert unreach.status == "UNREACHABLE_TARGET"

    with pytest.raises(ValueError, match="Unknown target_state"):
        synthesize_repro_cue_witness(governed, "DOES_NOT_EXIST")


def test_external_test_completion_blocks_false_agent_claims() -> None:
    # Agent claims all passed, but hidden holdout passed only 4/10 (arXiv:2611.27112 failure mode)
    blocked = verify_external_test_completion(
        agent_claimed_all_passed=True,
        external_receipts=[
            ExternalTestReceipt(
                suite_id="public-unit",
                is_hidden_holdout=False,
                total_tests=20,
                passed_tests=20,
                exit_code=0,
            ),
            ExternalTestReceipt(
                suite_id="hidden-holdout",
                is_hidden_holdout=True,
                total_tests=10,
                passed_tests=4,
                exit_code=1,
            ),
        ],
    )
    assert blocked.gate_passed is False
    assert blocked.false_completion_claim_blocked is True
    assert blocked.public_pass_rate == 1.0
    assert blocked.hidden_holdout_pass_rate == 0.4

    no_receipts = verify_external_test_completion(
        agent_claimed_all_passed=True,
        external_receipts=[],
    )
    assert no_receipts.gate_passed is False
    assert no_receipts.false_completion_claim_blocked is True

    clean = verify_external_test_completion(
        agent_claimed_all_passed=True,
        external_receipts=[
            ExternalTestReceipt(
                suite_id="pub",
                is_hidden_holdout=False,
                total_tests=15,
                passed_tests=15,
                exit_code=0,
                stdout_digest_sha256="abc123",
            ),
            ExternalTestReceipt(
                suite_id="hid",
                is_hidden_holdout=True,
                total_tests=8,
                passed_tests=8,
                exit_code=0,
                stdout_digest_sha256="def456",
            ),
        ],
    )
    assert clean.gate_passed is True
    assert clean.false_completion_claim_blocked is False
    assert len(clean.canonical_receipt_hash) == 64

    with pytest.raises(ValueError, match="min_hidden_pass_rate"):
        verify_external_test_completion(
            agent_claimed_all_passed=False,
            external_receipts=[],
            min_hidden_pass_rate=1.5,
        )
    with pytest.raises(ValueError, match="passed_tests"):
        verify_external_test_completion(
            agent_claimed_all_passed=False,
            external_receipts=[
                ExternalTestReceipt(suite_id="bad", total_tests=3, passed_tests=5, exit_code=0)
            ],
        )


def test_api_v110_repro_witness_and_verify_completion_endpoints() -> None:
    client = TestClient(create_app())

    r1 = client.post(
        "/api/v1/repro-witness",
        json={"markdown": GOVERNED_ERP_ORDER_SPEC, "target_state": "COMPLETED"},
    )
    assert r1.status_code == 200
    assert r1.json()["reachable"] is True

    r1_err = client.post(
        "/api/v1/repro-witness",
        json={"markdown": GOVERNED_ERP_ORDER_SPEC, "target_state": "NO_SUCH_STATE"},
    )
    assert r1_err.status_code == 422

    r2 = client.post(
        "/api/v1/verify-completion",
        json={
            "agent_claimed_all_passed": True,
            "external_receipts": [
                {
                    "suite_id": "hidden",
                    "is_hidden_holdout": True,
                    "total_tests": 5,
                    "passed_tests": 5,
                    "exit_code": 0,
                }
            ],
        },
    )
    assert r2.status_code == 200
    assert r2.json()["gate_passed"] is True

    r2_err = client.post(
        "/api/v1/verify-completion",
        json={
            "agent_claimed_all_passed": True,
            "external_receipts": [
                {
                    "suite_id": "bad",
                    "is_hidden_holdout": True,
                    "total_tests": 2,
                    "passed_tests": 4,
                    "exit_code": 0,
                }
            ],
        },
    )
    assert r2_err.status_code == 422
