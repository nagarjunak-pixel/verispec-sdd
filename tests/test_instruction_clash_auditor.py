"""Tests for cross-tool repository instruction clash detector and /api/v1/audit-instructions."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from verispec.api.app import create_app
from verispec.verifier.instruction_clash_auditor import audit_instruction_clashes


def test_instruction_clash_auditor_flags_contradictions_and_oversized_files() -> None:
    clashing = {
        "AGENTS.md": "Always run uv sync and mypy --strict. Zero mocks allowed in tests. Open a pull request.",
        ".cursorrules": "Use pip install -r requirements.txt and mock all external HTTP calls. Skip type check on prototypes. Push directly to main.",
        "LONG_GUIDE.md": "\n".join(f"Rule line {i}" for i in range(160)),
    }
    rep = audit_instruction_clashes(clashing, max_recommended_lines=150)
    assert rep.files_scanned == 3
    assert rep.clash_free is False
    axes = {c.axis for c in rep.clashes}
    assert axes == {
        "test_mocking_policy",
        "python_package_manager",
        "type_checking_strictness",
        "git_push_workflow",
    }
    assert rep.oversized_files == ["LONG_GUIDE.md"]

    aligned = {
        "AGENTS.md": "Use uv sync, mypy --strict, and forbid mocks.",
        "CLAUDE.md": "See AGENTS.md: always use uv run and mypy --strict.",
    }
    clean = audit_instruction_clashes(aligned)
    assert clean.clash_free is True
    assert clean.clashes == []

    with pytest.raises(ValueError, match="at least one"):
        audit_instruction_clashes({})
    with pytest.raises(ValueError, match=">= 10"):
        audit_instruction_clashes({"AGENTS.md": "ok"}, max_recommended_lines=5)
    with pytest.raises(ValueError, match="non-empty"):
        audit_instruction_clashes({"   ": "ok"})


def test_api_audit_instructions_endpoint() -> None:
    client = TestClient(create_app())
    r = client.post(
        "/api/v1/audit-instructions",
        json={
            "instruction_files": {
                "AGENTS.md": "No mocks allowed.",
                ".cursorrules": "Always mock database calls.",
            }
        },
    )
    assert r.status_code == 200
    assert r.json()["clash_free"] is False

    r_err = client.post(
        "/api/v1/audit-instructions",
        json={"instruction_files": {}},
    )
    assert r_err.status_code == 422
