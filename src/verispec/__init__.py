"""VeriSpec-SDD: Executable SPEC.md State-Machine Compiler, C++20 Prover & Test Synthesizer."""

from __future__ import annotations

from verispec.verifier.instruction_clash_auditor import (
    InstructionClash,
    InstructionClashReport,
    audit_instruction_clashes,
)
from verispec.verifier.repro_cue_fsm import (
    ExternalCompletionVerdict,
    ExternalTestReceipt,
    ReproCueWitnessReport,
    ReproWitnessEdge,
    synthesize_repro_cue_witness,
    verify_external_test_completion,
)

__version__ = "1.2.0"

__all__ = [
    "ExternalCompletionVerdict",
    "ExternalTestReceipt",
    "InstructionClash",
    "InstructionClashReport",
    "ReproCueWitnessReport",
    "ReproWitnessEdge",
    "__version__",
    "audit_instruction_clashes",
    "synthesize_repro_cue_witness",
    "verify_external_test_completion",
]
