"""Phase 2 precision harness (2G): stratified sample -> reviewed CSV -> score."""

from __future__ import annotations

import csv

from provenance.models.facts import SubjectType
from provenance.models.proposals import Evidence, Proposal, ProposalStatus
from provenance.pilot.precision import _stratify, score


def _executed_merge(i: int, confidence: float = 0.97) -> Proposal:
    return Proposal(
        agent_id="resolver",
        agent_version="1.0.0",
        action_kind="cmdb.ci.merge",
        subject_type=SubjectType.ASSET,
        subject_ids=[f"ast_{i}_a", f"ast_{i}_b"],
        payload={},
        evidence=[Evidence(kind="fact", ref=f"f{i}", summary="serial matches")],
        confidence=confidence,
        rationale=f"seeded proposal {i}",
        status=ProposalStatus.EXECUTED,
        assigned_tier=0,
    )


def test_stratify_groups_by_action_kind_and_tier() -> None:
    proposals = [_executed_merge(i) for i in range(3)]
    proposals.append(
        Proposal(
            agent_id="custody",
            agent_version="1.0.0",
            action_kind="custody.record_event",
            subject_type=SubjectType.ASSET,
            subject_ids=["ast_disp_1"],
            confidence=1.0,
            rationale="chain event",
            status=ProposalStatus.EXECUTED,
            assigned_tier=0,
        )
    )
    strata = _stratify(proposals)
    assert set(strata) == {("cmdb.ci.merge", 0), ("custody.record_event", 0)}
    assert len(strata[("cmdb.ci.merge", 0)]) == 3


def test_score_reads_reviewed_csv_and_computes_precision(tmp_path) -> None:
    csv_path = tmp_path / "reviewed.csv"
    rows = [
        {
            "proposal_id": f"prp_{i}",
            "agent_id": "resolver",
            "action_kind": "cmdb.ci.merge",
            "tier": "0",
            "confidence": "0.97",
            "subject_ids": "a;b",
            "rationale": "matches on serial",
            "verdict": "correct" if i < 8 else "incorrect",
            "notes": "",
        }
        for i in range(10)
    ]
    # Two unreviewed rows must not count toward the denominator.
    rows.append(
        {
            "proposal_id": "prp_unreviewed",
            "agent_id": "resolver",
            "action_kind": "cmdb.ci.merge",
            "tier": "0",
            "confidence": "0.6",
            "subject_ids": "c;d",
            "rationale": "residual band",
            "verdict": "",
            "notes": "",
        }
    )
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "proposal_id", "agent_id", "action_kind", "tier", "confidence",
                "subject_ids", "rationale", "verdict", "notes",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)

    results = score(csv_path)
    assert len(results) == 1
    stratum = results[0]
    assert stratum.action_kind == "cmdb.ci.merge"
    assert stratum.reviewed == 10  # the unreviewed row is excluded
    assert stratum.correct == 8
    assert stratum.precision == 0.8


async def test_sample_and_score_round_trip(stores, tmp_path) -> None:
    from provenance.pilot.precision import sample

    for i in range(25):
        await stores.proposals.put(_executed_merge(i, confidence=0.95))

    out = tmp_path / "sample.csv"
    n = await sample(out, per_stratum=10, stores=stores)
    assert n == 10  # capped at per_stratum even though 25 exist

    with out.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 10
    assert all(r["action_kind"] == "cmdb.ci.merge" for r in rows)
    assert all(r["verdict"] == "" for r in rows)  # blank, waiting on a reviewer
