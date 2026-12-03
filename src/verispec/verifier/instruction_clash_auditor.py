"""Cross-tool repository instruction clash detector (Context Clash, arXiv:2612.00485).

Audits ``AGENTS.md``, ``CLAUDE.md``, ``.cursorrules``, ``copilot-instructions.md``, and custom
repository rule files to surface contradictory build, mocking, type-checking, package-manager,
and branch/merge directives before coding agents silently pick conflicting shortcuts.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, Field


class InstructionClash(BaseModel):
    """Contradictory engineering directive detected across two or more instruction files."""

    axis: str
    stance_a: str
    files_a: list[str] = Field(default_factory=list)
    stance_b: str
    files_b: list[str] = Field(default_factory=list)
    remediation: str


class InstructionClashReport(BaseModel):
    """Summary of multi-file coding-agent instruction consistency."""

    files_scanned: int
    directives_extracted: int
    clash_free: bool
    clashes: list[InstructionClash] = Field(default_factory=list)
    oversized_files: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _AxisRule:
    axis: str
    positive_label: str
    positive_re: re.Pattern[str]
    negative_label: str
    negative_re: re.Pattern[str]
    remediation: str


_AXIS_RULES: tuple[_AxisRule, ...] = (
    _AxisRule(
        axis="test_mocking_policy",
        positive_label="forbid_mocks",
        positive_re=re.compile(
            r"\b(?:no mocks|zero mocks|forbid mocks|never use unittest\.mock|avoid mocks)\b", re.I
        ),
        negative_label="require_mocks",
        negative_re=re.compile(
            r"\b(?:mock all external|use unittest\.mock|always mock|pytest-mock required)\b", re.I
        ),
        remediation="Consolidate mocking policy into a single canonical AGENTS.md and enforce via pytest lint hooks.",
    ),
    _AxisRule(
        axis="python_package_manager",
        positive_label="uv_only",
        positive_re=re.compile(r"\b(?:use uv run|uv sync|always use uv|never use pip)\b", re.I),
        negative_label="pip_or_poetry",
        negative_re=re.compile(
            r"\b(?:pip install -r|poetry install|use poetry run|conda install)\b", re.I
        ),
        remediation="Standardize on one Python environment manager across all agent instruction files and CI.",
    ),
    _AxisRule(
        axis="type_checking_strictness",
        positive_label="mypy_strict_required",
        positive_re=re.compile(
            r"\b(?:mypy --strict|disallow_untyped_defs|strict typing required)\b", re.I
        ),
        negative_label="skip_or_ignore_types",
        negative_re=re.compile(
            r"\b(?:skip type check|type annotations optional|ignore mypy)\b", re.I
        ),
        remediation="Align static typing expectations with the repository CI gate (e.g. mypy --strict).",
    ),
    _AxisRule(
        axis="git_push_workflow",
        positive_label="pr_branch_only",
        positive_re=re.compile(
            r"\b(?:never push directly to main|feature branch only|open a pull request)\b", re.I
        ),
        negative_label="direct_to_main",
        negative_re=re.compile(
            r"\b(?:push directly to main|commit straight to main|trunk-based direct push)\b", re.I
        ),
        remediation="Declare a single branch protection expectation and enforce it on the Git remote.",
    ),
)


def audit_instruction_clashes(
    instruction_files: Mapping[str, str],
    *,
    max_recommended_lines: int = 150,
) -> InstructionClashReport:
    """Detect contradictory engineering rules and bloated prose across repo instruction files."""
    if not instruction_files:
        raise ValueError("instruction_files must contain at least one file")
    if max_recommended_lines < 10:
        raise ValueError("max_recommended_lines must be >= 10")

    cleaned: dict[str, str] = {}
    oversized: list[str] = []
    for path, text in sorted(instruction_files.items()):
        p = path.strip()
        if not p:
            raise ValueError("instruction file path must be non-empty")
        cleaned[p] = text
        if len(text.splitlines()) > max_recommended_lines:
            oversized.append(p)

    directives_count = 0
    clashes: list[InstructionClash] = []

    for rule in _AXIS_RULES:
        pos_files: list[str] = []
        neg_files: list[str] = []
        for path, body in cleaned.items():
            if rule.positive_re.search(body):
                pos_files.append(path)
                directives_count += 1
            if rule.negative_re.search(body):
                neg_files.append(path)
                directives_count += 1
        if pos_files and neg_files:
            clashes.append(
                InstructionClash(
                    axis=rule.axis,
                    stance_a=rule.positive_label,
                    files_a=pos_files,
                    stance_b=rule.negative_label,
                    files_b=neg_files,
                    remediation=rule.remediation,
                )
            )

    return InstructionClashReport(
        files_scanned=len(cleaned),
        directives_extracted=directives_count,
        clash_free=len(clashes) == 0,
        clashes=clashes,
        oversized_files=oversized,
    )
