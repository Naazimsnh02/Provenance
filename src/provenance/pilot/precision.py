"""Precision measurement harness. PRD's Phase 2 exit criteria: "measured
precision on a reviewed sample" before `RESOLVER_AUTO_MERGE_THRESHOLD` (0.92,
a starting guess) or `FACT_RECENCY_HALF_LIFE_DAYS` (30, a starting guess) get
tuned against real data, and before any tier graduates in Phase 3.

Two commands, run against whatever `STORE_BACKEND` the pilot points at:

    python -m provenance.pilot.precision sample  --out sample.csv --per-stratum 20
    python -m provenance.pilot.precision score   --in  sample_reviewed.csv

`sample` stratifies by `(action_kind, tier)` -- not a flat random draw --
because a flat draw over a fleet where Resolver emits far more proposals than
Custody would hand a reviewer 200 merges and three disposals, and precision
on the three would be statistically worthless. A human fills in `verdict`
(`correct` / `incorrect`) and optional `notes` in the exported CSV; `score`
reads it back and reports precision per stratum and overall, plus a threshold
recommendation when Resolver's own auto-merge stratum has enough reviewed
rows to say something.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import random
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from provenance.config import get_settings
from provenance.models.proposals import Proposal, ProposalStatus
from provenance.store import Stores

#: Proposal statuses that represent something actually having happened (or
#: having been withheld only by DRY_RUN) -- a REFUSED or FAILED proposal was
#: never a candidate for precision measurement in the first place; the broker
#: already had a deterministic reason to say no.
_SAMPLED_STATUSES = (
    ProposalStatus.EXECUTED,
    ProposalStatus.AUTO_EXECUTED,
    ProposalStatus.AWAITING_APPROVAL,
    ProposalStatus.APPROVED,
)

_FIELDNAMES = [
    "proposal_id",
    "agent_id",
    "action_kind",
    "tier",
    "confidence",
    "subject_ids",
    "rationale",
    "verdict",  # blank on export; the reviewer fills in "correct" / "incorrect"
    "notes",
]


@dataclass
class StratumResult:
    action_kind: str
    tier: int
    reviewed: int
    correct: int

    @property
    def precision(self) -> float | None:
        return self.correct / self.reviewed if self.reviewed else None


async def _load_candidates(stores: Stores) -> list[Proposal]:
    candidates: list[Proposal] = []
    for status in _SAMPLED_STATUSES:
        candidates.extend(await stores.proposals.by_status(status, limit=None))
    return candidates


def _stratify(proposals: list[Proposal]) -> dict[tuple[str, int], list[Proposal]]:
    strata: dict[tuple[str, int], list[Proposal]] = defaultdict(list)
    for p in proposals:
        tier = p.assigned_tier if p.assigned_tier is not None else -1
        strata[(p.action_kind, tier)].append(p)
    return strata


async def sample(
    out_path: Path, per_stratum: int, seed: int = 0, stores: Stores | None = None
) -> int:
    """`stores` is injectable so tests can sample against a fixture-populated
    in-memory backend instead of whatever `STORE_BACKEND` names; the CLI path
    (`main()`) always leaves it `None` and builds from settings."""
    owns_stores = stores is None
    stores = stores or Stores.build(get_settings())
    try:
        candidates = await _load_candidates(stores)
    finally:
        if owns_stores:
            await stores.close()

    rng = random.Random(seed)
    strata = _stratify(candidates)

    rows: list[dict[str, str]] = []
    for (action_kind, tier), members in sorted(strata.items()):
        chosen = members if len(members) <= per_stratum else rng.sample(members, per_stratum)
        for p in chosen:
            rows.append(
                {
                    "proposal_id": p.proposal_id,
                    "agent_id": p.agent_id,
                    "action_kind": action_kind,
                    "tier": str(tier),
                    "confidence": f"{p.confidence:.3f}",
                    "subject_ids": ";".join(p.subject_ids),
                    "rationale": p.rationale,
                    "verdict": "",
                    "notes": "",
                }
            )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)

    print(f"sampled {len(rows)} proposals across {len(strata)} strata -> {out_path}")
    print("fill in the 'verdict' column ('correct' / 'incorrect') and re-run `score`")
    return len(rows)


def score(in_path: Path) -> list[StratumResult]:
    tallies: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0])  # [reviewed, correct]
    with in_path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            verdict = (row.get("verdict") or "").strip().lower()
            if verdict not in ("correct", "incorrect"):
                continue  # not yet reviewed; excluded rather than counted as a failure
            key = (row["action_kind"], int(row["tier"]))
            tallies[key][0] += 1
            if verdict == "correct":
                tallies[key][1] += 1

    results = [
        StratumResult(action_kind=k[0], tier=k[1], reviewed=v[0], correct=v[1])
        for k, v in sorted(tallies.items())
    ]

    total_reviewed = sum(r.reviewed for r in results)
    total_correct = sum(r.correct for r in results)
    print(f"{'action_kind':30s} {'tier':>4s} {'reviewed':>8s} {'correct':>7s} {'precision':>9s}")
    for r in results:
        precision = f"{r.precision:.1%}" if r.precision is not None else "n/a"
        print(f"{r.action_kind:30s} {r.tier:>4d} {r.reviewed:>8d} {r.correct:>7d} {precision:>9s}")
    overall = total_correct / total_reviewed if total_reviewed else None
    print("-" * 62)
    print(f"{'overall':30s} {'':>4s} {total_reviewed:>8d} {total_correct:>7d} "
          f"{f'{overall:.1%}' if overall is not None else 'n/a':>9s}")

    merge_key = next((k for k in tallies if k[0] == "cmdb.ci.merge"), None)
    if merge_key is not None:
        reviewed, correct = tallies[merge_key]
        if reviewed >= 20:
            precision = correct / reviewed
            verdict = (
                "holds" if precision >= 0.95 else "does not hold at 0.92 -- raise the threshold"
            )
            print(
                f"\nRESOLVER_AUTO_MERGE_THRESHOLD (currently 0.92): {precision:.1%} precision "
                f"over {reviewed} reviewed merges -- {verdict}"
            )
        else:
            print(
                f"\nRESOLVER_AUTO_MERGE_THRESHOLD: only {reviewed} reviewed merges "
                "(need >= 20 for a threshold recommendation)"
            )

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sample_p = sub.add_parser("sample", help="draw a stratified sample of proposals for review")
    sample_p.add_argument("--out", type=Path, default=Path("pilot_sample.csv"))
    sample_p.add_argument("--per-stratum", type=int, default=20)
    sample_p.add_argument("--seed", type=int, default=0)

    score_p = sub.add_parser("score", help="compute precision from a reviewed sample")
    score_p.add_argument("--in", dest="in_path", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "sample":
        asyncio.run(sample(args.out, args.per_stratum, args.seed))
    elif args.command == "score":
        score(args.in_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
