"""Shadow-to-AST Invariant Promoter (`Argue -> Capture -> Codify -> Prove`).

Teams scaling AI-assisted engineering from 100 to 400+ pull requests per week distill
repeated human review comments into named, owned engineering invariants. Running an LLM
checker on every PR diff is costly and stochastic; promoting an untested regex or AST script
straight to blocking CI causes false-positive merge stalls.

This module implements:
1. Deterministic Python ``ast`` candidate evaluators for common senior-review rules
   (per-request HTTP client construction, silent broad exception swallowing, dynamic code
   execution, and missing public return annotations).
2. A statistical Shadow-Mode Promotion Gate (``ShadowInvariantPromoter``) that compares
   candidate AST verdicts against shadow LLM/human verdicts using exact 95% Wilson score
   lower bounds, false-positive/false-negative ceilings, and weekly token-savings accounting.
"""

from __future__ import annotations

import ast
import math
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

AstCheckKind = Literal[
    "no_per_request_async_client",
    "no_silent_broad_except",
    "no_dynamic_eval_exec",
    "strict_public_return_annotations",
]

PromotionStage = Literal[
    "PROMOTE_TO_ZERO_TOKEN_AST_CI",
    "KEEP_IN_SHADOW_COLLECTING",
    "RETAIN_HUMAN_AND_LLM_ADVISORY",
]


class AstViolation(BaseModel):
    """Single deterministic AST violation located in Python source."""

    rule_kind: AstCheckKind
    line: int
    symbol: str
    detail: str


class AstCheckResult(BaseModel):
    """Outcome of running a candidate Python AST check against a source snippet."""

    rule_kind: AstCheckKind
    syntax_valid: bool
    flagged: bool
    violations: list[AstViolation] = Field(default_factory=list)


class ShadowObservation(BaseModel):
    """Paired LLM and deterministic AST verdicts collected on a single historical PR."""

    pr_id: str = Field(min_length=1)
    llm_flagged: bool
    ast_flagged: bool
    human_confirmed_defect: bool | None = None
    llm_tokens_spent: int = Field(default=1800, ge=0)


class ShadowRuleCandidate(BaseModel):
    """Owned engineering rule evaluated in shadow mode across historical pull requests."""

    rule_id: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    description: str = Field(min_length=1)
    ast_check_kind: AstCheckKind | None = None
    observations: list[ShadowObservation] = Field(default_factory=list)


class RulePromotionVerdict(BaseModel):
    """Statistical evaluation and promotion verdict for one owned review invariant."""

    rule_id: str
    owner: str
    sample_count: int
    agreement_rate: float
    wilson_agreement_lb: float
    false_positive_rate: float
    false_negative_rate: float
    stage: PromotionStage
    rationale: str
    weekly_tokens_saved_at_target_prs: int


class InvariantPromotionPortfolioReport(BaseModel):
    """Portfolio-wide shadow-to-AST invariant promotion summary."""

    total_rules: int
    promoted_count: int
    shadow_collecting_count: int
    advisory_retained_count: int
    promotion_ratio: float
    weekly_pr_volume: int
    total_weekly_tokens_saved: int
    verdicts: list[RulePromotionVerdict] = Field(default_factory=list)


def wilson_lower_bound(successes: int, total: int, z: float = 1.96) -> float:
    """Exact Wilson score confidence-interval lower bound for a binomial proportion."""
    if total <= 0:
        return 0.0
    if successes < 0 or successes > total:
        raise ValueError("successes must satisfy 0 <= successes <= total")
    p_hat = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p_hat + z2 / (2.0 * total)
    margin = z * math.sqrt((p_hat * (1.0 - p_hat) + z2 / (4.0 * total)) / total)
    return round(max(0.0, (center - margin) / denom), 6)


def _dotted_call_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_call_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _handler_reraises_or_logs(body: Sequence[ast.stmt]) -> bool:
    for stmt in body:
        for child in ast.walk(stmt):
            if isinstance(child, ast.Raise):
                return True
            if isinstance(child, ast.Call):
                cname = _dotted_call_name(child.func).lower()
                if any(
                    tok in cname
                    for tok in ("log", "logger", "logging", "warn", "error", "exception", "record")
                ):
                    return True
    return False


def evaluate_python_ast_candidate(rule_kind: AstCheckKind, source_code: str) -> AstCheckResult:
    """Run a deterministic zero-token Python AST invariant detector on ``source_code``."""
    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        return AstCheckResult(
            rule_kind=rule_kind,
            syntax_valid=False,
            flagged=True,
            violations=[
                AstViolation(
                    rule_kind=rule_kind,
                    line=exc.lineno or 1,
                    symbol="<syntax>",
                    detail=f"Python syntax error prevents AST verification: {exc.msg}",
                )
            ],
        )

    violations: list[AstViolation] = []

    if rule_kind == "no_per_request_async_client":
        client_ctors = {
            "AsyncClient",
            "httpx.AsyncClient",
            "ClientSession",
            "aiohttp.ClientSession",
        }
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in {"lifespan", "create_client", "get_http_client"}:
                    continue
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call):
                        cname = _dotted_call_name(sub.func)
                        if cname in client_ctors:
                            violations.append(
                                AstViolation(
                                    rule_kind=rule_kind,
                                    line=sub.lineno,
                                    symbol=node.name,
                                    detail=f"Per-request {cname}() instantiated inside '{node.name}'; inject shared lifespan pool.",
                                )
                            )

    elif rule_kind == "no_silent_broad_except":
        broad_names = {"Exception", "BaseException"}
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                is_bare = node.type is None
                exc_name = _dotted_call_name(node.type) if node.type is not None else "<bare>"
                if is_bare or exc_name in broad_names:
                    if not _handler_reraises_or_logs(node.body):
                        violations.append(
                            AstViolation(
                                rule_kind=rule_kind,
                                line=node.lineno,
                                symbol=exc_name,
                                detail=f"Silent '{exc_name}' handler neither re-raises nor records structured telemetry.",
                            )
                        )

    elif rule_kind == "no_dynamic_eval_exec":
        dangerous = {
            "eval",
            "exec",
            "builtins.eval",
            "builtins.exec",
            "pickle.loads",
            "marshal.loads",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                cname = _dotted_call_name(node.func)
                if cname in dangerous:
                    violations.append(
                        AstViolation(
                            rule_kind=rule_kind,
                            line=node.lineno,
                            symbol=cname,
                            detail=f"Dynamic code/deserialization call '{cname}()' forbidden by deterministic security invariant.",
                        )
                    )

    elif rule_kind == "strict_public_return_annotations":
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not stmt.name.startswith("_") and stmt.returns is None:
                    violations.append(
                        AstViolation(
                            rule_kind=rule_kind,
                            line=stmt.lineno,
                            symbol=stmt.name,
                            detail=f"Public function '{stmt.name}' omits explicit return type annotation.",
                        )
                    )

    return AstCheckResult(
        rule_kind=rule_kind,
        syntax_valid=True,
        flagged=len(violations) > 0,
        violations=violations,
    )


class ShadowInvariantPromoter:
    """Evaluates shadow-mode AST vs LLM rule agreement before promoting zero-token CI gates."""

    def __init__(
        self,
        *,
        min_shadow_samples: int = 20,
        min_wilson_agreement_lb: float = 0.85,
        max_false_positive_rate: float = 0.03,
        max_false_negative_rate: float = 0.06,
        weekly_pr_volume: int = 400,
    ) -> None:
        if min_shadow_samples < 1:
            raise ValueError("min_shadow_samples must be >= 1")
        if not (0.0 < min_wilson_agreement_lb <= 1.0):
            raise ValueError("min_wilson_agreement_lb must be in (0, 1]")
        if not (0.0 <= max_false_positive_rate <= 1.0):
            raise ValueError("max_false_positive_rate must be in [0, 1]")
        if not (0.0 <= max_false_negative_rate <= 1.0):
            raise ValueError("max_false_negative_rate must be in [0, 1]")
        if weekly_pr_volume < 1:
            raise ValueError("weekly_pr_volume must be >= 1")

        self.min_shadow_samples = min_shadow_samples
        self.min_wilson_agreement_lb = min_wilson_agreement_lb
        self.max_false_positive_rate = max_false_positive_rate
        self.max_false_negative_rate = max_false_negative_rate
        self.weekly_pr_volume = weekly_pr_volume

    def evaluate_rule(self, rule: ShadowRuleCandidate) -> RulePromotionVerdict:
        """Compute shadow agreement, FPR/FNR, and deterministic promotion stage for one rule."""
        n = len(rule.observations)
        if rule.ast_check_kind is None:
            return RulePromotionVerdict(
                rule_id=rule.rule_id,
                owner=rule.owner,
                sample_count=n,
                agreement_rate=0.0,
                wilson_agreement_lb=0.0,
                false_positive_rate=0.0,
                false_negative_rate=0.0,
                stage="RETAIN_HUMAN_AND_LLM_ADVISORY",
                rationale="Architectural trade-off rule has no deterministic AST candidate; retain human/LLM advisory review.",
                weekly_tokens_saved_at_target_prs=0,
            )

        if n == 0:
            return RulePromotionVerdict(
                rule_id=rule.rule_id,
                owner=rule.owner,
                sample_count=0,
                agreement_rate=0.0,
                wilson_agreement_lb=0.0,
                false_positive_rate=0.0,
                false_negative_rate=0.0,
                stage="KEEP_IN_SHADOW_COLLECTING",
                rationale=f"0/{self.min_shadow_samples} shadow PR observations collected.",
                weekly_tokens_saved_at_target_prs=0,
            )

        agreements = 0
        fp = tn = fn = tp = 0
        total_tokens = 0

        for obs in rule.observations:
            oracle = (
                obs.human_confirmed_defect
                if obs.human_confirmed_defect is not None
                else obs.llm_flagged
            )
            if obs.ast_flagged == oracle:
                agreements += 1
            if oracle and obs.ast_flagged:
                tp += 1
            elif not oracle and obs.ast_flagged:
                fp += 1
            elif not oracle and not obs.ast_flagged:
                tn += 1
            else:
                fn += 1
            total_tokens += obs.llm_tokens_spent

        agreement_rate = round(agreements / n, 6)
        wilson_lb = wilson_lower_bound(agreements, n)
        neg_denom = fp + tn
        pos_denom = tp + fn
        fpr = round(fp / neg_denom, 6) if neg_denom > 0 else 0.0
        fnr = round(fn / pos_denom, 6) if pos_denom > 0 else 0.0
        avg_tokens = total_tokens / n

        if n < self.min_shadow_samples:
            return RulePromotionVerdict(
                rule_id=rule.rule_id,
                owner=rule.owner,
                sample_count=n,
                agreement_rate=agreement_rate,
                wilson_agreement_lb=wilson_lb,
                false_positive_rate=fpr,
                false_negative_rate=fnr,
                stage="KEEP_IN_SHADOW_COLLECTING",
                rationale=(
                    f"Collected {n}/{self.min_shadow_samples} required shadow PRs "
                    f"(agreement={agreement_rate:.1%}, Wilson LB={wilson_lb:.1%})."
                ),
                weekly_tokens_saved_at_target_prs=0,
            )

        if (
            wilson_lb >= self.min_wilson_agreement_lb
            and fpr <= self.max_false_positive_rate
            and fnr <= self.max_false_negative_rate
        ):
            saved = round(avg_tokens * self.weekly_pr_volume)
            return RulePromotionVerdict(
                rule_id=rule.rule_id,
                owner=rule.owner,
                sample_count=n,
                agreement_rate=agreement_rate,
                wilson_agreement_lb=wilson_lb,
                false_positive_rate=fpr,
                false_negative_rate=fnr,
                stage="PROMOTE_TO_ZERO_TOKEN_AST_CI",
                rationale=(
                    f"Shadow gate passed across {n} PRs "
                    f"(Wilson LB={wilson_lb:.1%} >= {self.min_wilson_agreement_lb:.1%}, "
                    f"FPR={fpr:.1%}, FNR={fnr:.1%})."
                ),
                weekly_tokens_saved_at_target_prs=saved,
            )

        return RulePromotionVerdict(
            rule_id=rule.rule_id,
            owner=rule.owner,
            sample_count=n,
            agreement_rate=agreement_rate,
            wilson_agreement_lb=wilson_lb,
            false_positive_rate=fpr,
            false_negative_rate=fnr,
            stage="RETAIN_HUMAN_AND_LLM_ADVISORY",
            rationale=(
                f"Candidate AST diverged from review oracle "
                f"(Wilson LB={wilson_lb:.1%}, FPR={fpr:.1%}, FNR={fnr:.1%}); "
                "keep nuanced rule in human/LLM advisory review."
            ),
            weekly_tokens_saved_at_target_prs=0,
        )

    def evaluate_portfolio(
        self, rules: Sequence[ShadowRuleCandidate]
    ) -> InvariantPromotionPortfolioReport:
        """Evaluate a full engineering team's owned invariant catalog."""
        if not rules:
            raise ValueError("rules must contain at least one ShadowRuleCandidate")

        verdicts = [self.evaluate_rule(r) for r in rules]
        promoted = sum(1 for v in verdicts if v.stage == "PROMOTE_TO_ZERO_TOKEN_AST_CI")
        collecting = sum(1 for v in verdicts if v.stage == "KEEP_IN_SHADOW_COLLECTING")
        advisory = sum(1 for v in verdicts if v.stage == "RETAIN_HUMAN_AND_LLM_ADVISORY")
        saved = sum(v.weekly_tokens_saved_at_target_prs for v in verdicts)

        return InvariantPromotionPortfolioReport(
            total_rules=len(verdicts),
            promoted_count=promoted,
            shadow_collecting_count=collecting,
            advisory_retained_count=advisory,
            promotion_ratio=round(promoted / len(verdicts), 6),
            weekly_pr_volume=self.weekly_pr_volume,
            total_weekly_tokens_saved=saved,
            verdicts=verdicts,
        )
