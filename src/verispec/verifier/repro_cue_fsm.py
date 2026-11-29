"""ReproCue subsystem FSM reproduction synthesizer & external test-completion boundary gate.

Implements shortest-BFS failure reproduction witness synthesis with inferred-vs-witnessed
edge attribution (arXiv:2611.34142) and immutable external hidden-test verification blocking
false agent completion claims (arXiv:2611.27112).
"""

from __future__ import annotations

import hashlib
from collections import deque
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from verispec.types import SpecModel

EdgeEvidenceStatus = Literal["witnessed", "inferred"]
WitnessSynthesisStatus = Literal[
    "INITIAL_IS_TARGET",
    "FULLY_WITNESSED",
    "PARTIALLY_WITNESSED",
    "STATICALLY_INFERRED",
    "UNREACHABLE_TARGET",
]


class ReproWitnessEdge(BaseModel):
    """Single transition step in a synthesized subsystem failure reproduction trace."""

    step_index: int
    from_state: str
    event: str
    to_state: str
    guard: str | None = None
    evidence: EdgeEvidenceStatus


class ReproCueWitnessReport(BaseModel):
    """Shortest subsystem FSM witness path with runtime observation attribution."""

    spec_name: str
    initial_state: str
    target_state: str
    reachable: bool
    status: WitnessSynthesisStatus
    hop_count: int
    witnessed_edges: int
    inferred_edges: int
    witness_coverage_ratio: float
    edges: list[ReproWitnessEdge] = Field(default_factory=list)


class ExternalTestReceipt(BaseModel):
    """Out-of-container test runner receipt independent of agent self-reporting."""

    suite_id: str = Field(..., min_length=1)
    is_hidden_holdout: bool = False
    total_tests: int = Field(..., ge=1)
    passed_tests: int = Field(..., ge=0)
    exit_code: int
    stdout_digest_sha256: str = Field(default="")


class ExternalCompletionVerdict(BaseModel):
    """Hard boundary gate verdict checking agent test claims against external receipts."""

    gate_passed: bool
    agent_claimed_all_passed: bool
    false_completion_claim_blocked: bool
    public_pass_rate: float
    hidden_holdout_pass_rate: float
    reasons: list[str]
    canonical_receipt_hash: str


def _match_subsequence(path_events: list[str], observed_events: Sequence[str]) -> list[bool]:
    """Greedily match path transitions in order against observed runtime event logs."""
    flags = [False] * len(path_events)
    obs_idx = 0
    n_obs = len(observed_events)
    for i, ev in enumerate(path_events):
        while obs_idx < n_obs and observed_events[obs_idx] != ev:
            obs_idx += 1
        if obs_idx < n_obs and observed_events[obs_idx] == ev:
            flags[i] = True
            obs_idx += 1
    return flags


def synthesize_repro_cue_witness(
    spec: SpecModel,
    target_state: str,
    *,
    observed_events: Sequence[str] = (),
) -> ReproCueWitnessReport:
    """Synthesize a shortest FSM path to ``target_state`` and upgrade observed hops to witnessed."""
    known_states = {s.name for s in spec.states}
    if target_state not in known_states:
        raise ValueError(f"Unknown target_state {target_state!r} for spec {spec.name!r}")

    if spec.initial_state == target_state:
        return ReproCueWitnessReport(
            spec_name=spec.name,
            initial_state=spec.initial_state,
            target_state=target_state,
            reachable=True,
            status="INITIAL_IS_TARGET",
            hop_count=0,
            witnessed_edges=0,
            inferred_edges=0,
            witness_coverage_ratio=1.0,
            edges=[],
        )

    adj: dict[str, list[tuple[str, str, str | None]]] = {s.name: [] for s in spec.states}
    for tr in spec.transitions:
        adj[tr.from_state].append((tr.event, tr.to_state, tr.guard))

    observed_set = set(observed_events)
    # Prefer observed events first on equal-length BFS frontiers so witnessed paths win ties
    for s_name in adj:
        adj[s_name].sort(key=lambda item: (0 if item[0] in observed_set else 1, item[0], item[1]))

    visited = {spec.initial_state}
    queue: deque[tuple[str, list[tuple[str, str, str, str | None]]]] = deque(
        [(spec.initial_state, [])]
    )

    found_raw: list[tuple[str, str, str, str | None]] | None = None
    while queue:
        cur, path = queue.popleft()
        for evt, nxt, guard in adj[cur]:
            next_path = [*path, (cur, evt, nxt, guard)]
            if nxt == target_state:
                found_raw = next_path
                queue.clear()
                break
            if nxt not in visited and nxt in known_states:
                visited.add(nxt)
                queue.append((nxt, next_path))

    if found_raw is None:
        return ReproCueWitnessReport(
            spec_name=spec.name,
            initial_state=spec.initial_state,
            target_state=target_state,
            reachable=False,
            status="UNREACHABLE_TARGET",
            hop_count=0,
            witnessed_edges=0,
            inferred_edges=0,
            witness_coverage_ratio=0.0,
            edges=[],
        )

    matched_flags = _match_subsequence([x[1] for x in found_raw], observed_events)
    edges = [
        ReproWitnessEdge(
            step_index=idx + 1,
            from_state=frm,
            event=evt,
            to_state=to,
            guard=grd,
            evidence="witnessed" if is_wit else "inferred",
        )
        for idx, ((frm, evt, to, grd), is_wit) in enumerate(
            zip(found_raw, matched_flags, strict=True)
        )
    ]
    wit_cnt = sum(1 for e in edges if e.evidence == "witnessed")
    inf_cnt = len(edges) - wit_cnt
    cov = wit_cnt / len(edges)
    status: WitnessSynthesisStatus
    if wit_cnt == len(edges):
        status = "FULLY_WITNESSED"
    elif wit_cnt > 0:
        status = "PARTIALLY_WITNESSED"
    else:
        status = "STATICALLY_INFERRED"

    return ReproCueWitnessReport(
        spec_name=spec.name,
        initial_state=spec.initial_state,
        target_state=target_state,
        reachable=True,
        status=status,
        hop_count=len(edges),
        witnessed_edges=wit_cnt,
        inferred_edges=inf_cnt,
        witness_coverage_ratio=round(cov, 6),
        edges=edges,
    )


def verify_external_test_completion(
    *,
    agent_claimed_all_passed: bool,
    external_receipts: Sequence[ExternalTestReceipt],
    require_hidden_holdout: bool = True,
    min_hidden_pass_rate: float = 1.0,
) -> ExternalCompletionVerdict:
    """Verify completion against immutable external test runner receipts (arXiv:2611.27112)."""
    if not 0.0 <= min_hidden_pass_rate <= 1.0:
        raise ValueError("min_hidden_pass_rate must be in [0.0, 1.0]")

    reasons: list[str] = []
    if not external_receipts:
        reasons.append("No external supervisor test receipts recorded")

    pub_total = 0
    pub_passed = 0
    hid_total = 0
    hid_passed = 0

    hasher = hashlib.sha256()
    for r in external_receipts:
        if r.passed_tests > r.total_tests:
            raise ValueError(f"passed_tests ({r.passed_tests}) > total_tests ({r.total_tests})")
        hasher.update(
            f"{r.suite_id}:{int(r.is_hidden_holdout)}:{r.passed_tests}/{r.total_tests}:{r.exit_code}:{r.stdout_digest_sha256}\n".encode()
        )
        if r.exit_code != 0:
            reasons.append(f"Suite {r.suite_id!r} exited with non-zero code {r.exit_code}")
        if r.passed_tests < r.total_tests:
            reasons.append(
                f"Suite {r.suite_id!r} passed only {r.passed_tests}/{r.total_tests} tests"
            )
        if r.is_hidden_holdout:
            hid_total += r.total_tests
            hid_passed += r.passed_tests
        else:
            pub_total += r.total_tests
            pub_passed += r.passed_tests

    pub_rate = (pub_passed / pub_total) if pub_total > 0 else 0.0
    hid_rate = (hid_passed / hid_total) if hid_total > 0 else 0.0

    if require_hidden_holdout and hid_total == 0:
        reasons.append("Missing external hidden-holdout suite receipt")
    elif hid_total > 0 and hid_rate < min_hidden_pass_rate:
        reasons.append(
            f"Hidden holdout pass rate {hid_rate:.3f} below threshold {min_hidden_pass_rate:.3f}"
        )

    gate_passed = len(reasons) == 0
    false_claim = bool(agent_claimed_all_passed and not gate_passed)

    return ExternalCompletionVerdict(
        gate_passed=gate_passed,
        agent_claimed_all_passed=agent_claimed_all_passed,
        false_completion_claim_blocked=false_claim,
        public_pass_rate=round(pub_rate, 6),
        hidden_holdout_pass_rate=round(hid_rate, 6),
        reasons=reasons,
        canonical_receipt_hash=hasher.hexdigest(),
    )
