"""Tests for Shadow-to-AST Invariant Promoter (v1.3.0)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from verispec.api.app import create_app
from verispec.verifier.invariant_promoter import (
    ShadowInvariantPromoter,
    ShadowObservation,
    ShadowRuleCandidate,
    evaluate_python_ast_candidate,
    wilson_lower_bound,
)


def test_ast_candidates_detect_all_four_defect_classes() -> None:
    bad_client = """
import httpx

async def handle_order(order_id: str) -> dict[str, str]:
    async with httpx.AsyncClient() as client:
        await client.get(f"https://example.com/{order_id}")
    return {"id": order_id}

async def lifespan() -> httpx.AsyncClient:
    return httpx.AsyncClient()
"""
    res_client = evaluate_python_ast_candidate("no_per_request_async_client", bad_client)
    assert res_client.syntax_valid is True
    assert res_client.flagged is True
    assert len(res_client.violations) == 1
    assert res_client.violations[0].symbol == "handle_order"

    clean_client = "async def lifespan() -> None:\n    return None\n"
    assert (
        evaluate_python_ast_candidate("no_per_request_async_client", clean_client).flagged is False
    )

    bad_except = """
def parse_payload(raw: str) -> dict[str, str]:
    try:
        return {"raw": raw}
    except Exception:
        return {}
"""
    res_exc = evaluate_python_ast_candidate("no_silent_broad_except", bad_except)
    assert res_exc.flagged is True
    assert res_exc.violations[0].symbol == "Exception"

    logged_except = """
import logging
logger = logging.getLogger(__name__)

def parse_payload(raw: str) -> dict[str, str]:
    try:
        return {"raw": raw}
    except Exception as exc:
        logger.error("failed: %s", exc)
        return {}
"""
    assert evaluate_python_ast_candidate("no_silent_broad_except", logged_except).flagged is False

    reraised_except = """
def parse_payload(raw: str) -> dict[str, str]:
    try:
        return {"raw": raw}
    except:
        raise
"""
    assert evaluate_python_ast_candidate("no_silent_broad_except", reraised_except).flagged is False

    bad_eval = "import builtins\ndef calc(expr: str) -> int:\n    return int(builtins.eval(expr))\n"
    res_eval = evaluate_python_ast_candidate("no_dynamic_eval_exec", bad_eval)
    assert res_eval.flagged is True
    assert res_eval.violations[0].symbol == "builtins.eval"

    bad_annot = "def public_fn(x: int):\n    return x\n\ndef _private_helper(x):\n    return x\n"
    res_annot = evaluate_python_ast_candidate("strict_public_return_annotations", bad_annot)
    assert res_annot.flagged is True
    assert len(res_annot.violations) == 1
    assert res_annot.violations[0].symbol == "public_fn"

    syntax_err = evaluate_python_ast_candidate("no_dynamic_eval_exec", "def broken(:\n    pass")
    assert syntax_err.syntax_valid is False
    assert syntax_err.flagged is True


def test_wilson_lower_bound_validation_and_monotonicity() -> None:
    assert wilson_lower_bound(0, 0) == 0.0
    with pytest.raises(ValueError, match="successes"):
        wilson_lower_bound(5, 4)
    with pytest.raises(ValueError, match="successes"):
        wilson_lower_bound(-1, 4)
    assert wilson_lower_bound(29, 30) < wilson_lower_bound(290, 300)


@given(
    total=st.integers(min_value=1, max_value=500),
    frac=st.floats(min_value=0.0, max_value=1.0),
)
def test_wilson_lb_never_exceeds_empirical_proportion(total: int, frac: float) -> None:
    succ = int(round(total * frac))
    lb = wilson_lower_bound(succ, total)
    assert 0.0 <= lb <= (succ / total) + 1e-6


def test_shadow_promoter_stages_and_validation() -> None:
    with pytest.raises(ValueError, match="min_shadow_samples"):
        ShadowInvariantPromoter(min_shadow_samples=0)
    with pytest.raises(ValueError, match="min_wilson_agreement_lb"):
        ShadowInvariantPromoter(min_wilson_agreement_lb=0.0)
    with pytest.raises(ValueError, match="max_false_positive_rate"):
        ShadowInvariantPromoter(max_false_positive_rate=1.5)
    with pytest.raises(ValueError, match="max_false_negative_rate"):
        ShadowInvariantPromoter(max_false_negative_rate=-0.1)
    with pytest.raises(ValueError, match="weekly_pr_volume"):
        ShadowInvariantPromoter(weekly_pr_volume=0)

    promoter = ShadowInvariantPromoter(min_shadow_samples=25, weekly_pr_volume=400)
    with pytest.raises(ValueError, match="at least one"):
        promoter.evaluate_portfolio([])

    promoted_obs = [
        ShadowObservation(
            pr_id=f"PR-{i}",
            llm_flagged=(i < 10),
            ast_flagged=(i < 10),
            human_confirmed_defect=(i < 10),
            llm_tokens_spent=2000,
        )
        for i in range(40)
    ]
    rule_promoted = ShadowRuleCandidate(
        rule_id="INV-001",
        owner="platform-arch",
        description="Forbid per-request httpx.AsyncClient inside FastAPI route handlers",
        ast_check_kind="no_per_request_async_client",
        observations=promoted_obs,
    )

    rule_collecting = ShadowRuleCandidate(
        rule_id="INV-002",
        owner="sec-eng",
        description="Forbid dynamic eval/exec",
        ast_check_kind="no_dynamic_eval_exec",
        observations=promoted_obs[:8],
    )

    rule_zero_obs = ShadowRuleCandidate(
        rule_id="INV-003",
        owner="sec-eng",
        description="New rule with zero observations",
        ast_check_kind="no_silent_broad_except",
        observations=[],
    )

    noisy_obs = [
        ShadowObservation(
            pr_id=f"PR-N-{i}",
            llm_flagged=(i % 2 == 0),
            ast_flagged=True,
            llm_tokens_spent=1500,
        )
        for i in range(30)
    ]
    rule_noisy = ShadowRuleCandidate(
        rule_id="INV-004",
        owner="core-api",
        description="Overly broad AST heuristic with high false positive rate",
        ast_check_kind="strict_public_return_annotations",
        observations=noisy_obs,
    )

    rule_architectural = ShadowRuleCandidate(
        rule_id="INV-005",
        owner="principal-council",
        description="Bounded context boundaries must avoid synchronous cross-domain RPCs",
        ast_check_kind=None,
        observations=[],
    )

    report = promoter.evaluate_portfolio(
        [rule_promoted, rule_collecting, rule_zero_obs, rule_noisy, rule_architectural]
    )
    assert report.total_rules == 5
    assert report.promoted_count == 1
    assert report.shadow_collecting_count == 2
    assert report.advisory_retained_count == 2
    assert report.total_weekly_tokens_saved == 800_000
    assert report.verdicts[0].stage == "PROMOTE_TO_ZERO_TOKEN_AST_CI"
    assert report.verdicts[3].false_positive_rate == 1.0


def test_fastapi_invariant_endpoints() -> None:
    client = TestClient(create_app())

    r_ast = client.post(
        "/api/v1/ast-invariant-check",
        json={
            "rule_kind": "no_dynamic_eval_exec",
            "source_code": "def f(s: str) -> object:\n    return eval(s)\n",
        },
    )
    assert r_ast.status_code == 200
    assert r_ast.json()["flagged"] is True

    obs = [
        {"pr_id": f"p-{i}", "llm_flagged": False, "ast_flagged": False, "llm_tokens_spent": 1500}
        for i in range(30)
    ]
    r_prom = client.post(
        "/api/v1/promote-invariants",
        json={
            "rules": [
                {
                    "rule_id": "INV-10",
                    "owner": "platform",
                    "description": "No eval",
                    "ast_check_kind": "no_dynamic_eval_exec",
                    "observations": obs,
                }
            ],
            "min_shadow_samples": 20,
            "weekly_pr_volume": 400,
        },
    )
    assert r_prom.status_code == 200
    body = r_prom.json()
    assert body["promoted_count"] == 1
    assert body["total_weekly_tokens_saved"] == 600_000

    r_empty = client.post("/api/v1/promote-invariants", json={"rules": []})
    assert r_empty.status_code == 422
