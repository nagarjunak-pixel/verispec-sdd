"""VeriSpec-SDD: Executable SPEC.md State-Machine Compiler, C++20 Prover & Test Synthesizer."""

from __future__ import annotations

from verispec.verifier.instruction_clash_auditor import (
    InstructionClash,
    InstructionClashReport,
    audit_instruction_clashes,
)
from verispec.verifier.invariant_promoter import (
    AstCheckKind,
    AstCheckResult,
    AstViolation,
    InvariantPromotionPortfolioReport,
    RulePromotionVerdict,
    ShadowInvariantPromoter,
    ShadowObservation,
    ShadowRuleCandidate,
    evaluate_python_ast_candidate,
    wilson_lower_bound,
)
from verispec.verifier.repro_cue_fsm import (
    ExternalCompletionVerdict,
    ExternalTestReceipt,
    ReproCueWitnessReport,
    ReproWitnessEdge,
    synthesize_repro_cue_witness,
    verify_external_test_completion,
)

__version__ = "1.3.0"

__all__ = [
    "AstCheckKind",
    "AstCheckResult",
    "AstViolation",
    "ExternalCompletionVerdict",
    "ExternalTestReceipt",
    "InstructionClash",
    "InstructionClashReport",
    "InvariantPromotionPortfolioReport",
    "ReproCueWitnessReport",
    "ReproWitnessEdge",
    "RulePromotionVerdict",
    "ShadowInvariantPromoter",
    "ShadowObservation",
    "ShadowRuleCandidate",
    "__version__",
    "audit_instruction_clashes",
    "evaluate_python_ast_candidate",
    "synthesize_repro_cue_witness",
    "verify_external_test_completion",
    "wilson_lower_bound",
]
