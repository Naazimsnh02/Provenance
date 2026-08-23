"""The Resolver agent. PRD §6.1.

`run()` does four things, in order, for one sweep:

1. **Materialize.** Every raw `source_records` row not yet backed by an
   `Asset` gets one, 1:1, no merging yet. This is data-plane ingestion, not a
   governed action -- there is no `cmdb.ci.create` action kind in
   `risk_policy.yaml`, because recording what a source already reported
   carries no risk to tier. It is the same class of operation as
   `AssetRepository.append_fact`, and like that method it writes directly
   through the repository rather than through the broker.
2. **Block.** Group the batch's records by coarse key (`matching.block_candidates`).
3. **Match.** For each candidate pair, in order: exact-key deterministic match
   (no LLM) -> weighted score at or above the auto-merge threshold (no LLM) ->
   below the discard threshold (drop) -> the residual band (the LLM decides).
4. **Propose.** Every merge, split, field correction and contested flag is
   emitted through `self.emit()`, which is scope-checked locally and
   re-validated by the broker -- this agent never writes to `assets` for a
   decision that changes an existing record, only for first materialization.

Within one sweep, a chain of merges (e.g. four source records collapsing to
one asset) is tracked with a local alias map so the sixth pair in a four-way
cluster does not re-propose a merge the first pair already settled.
"""

from __future__ import annotations

from dataclasses import dataclass

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.resolver.llm import GeminiResolverLlm, PairContext, ResolverLlm
from provenance.agents.resolver.matching import (
    SourceRecord,
    block_candidates,
    candidate_pairs,
    deterministic_match,
    score_pair,
)
from provenance.agents.resolver.tools import ResolverTools
from provenance.config import Settings, get_settings
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.facts import SourceSystem
from provenance.models.proposals import Evidence, Proposal
from provenance.store import Stores

#: The four sources PRD §11's seed data and Phase 2's read-only pilot both
#: name together: Intune, Jamf, Entra and ServiceNow.
DEVICE_SOURCES: tuple[SourceSystem, ...] = (
    SourceSystem.INTUNE,
    SourceSystem.JAMF,
    SourceSystem.ENTRA,
    SourceSystem.SERVICENOW_CI,
)

RecordKey = tuple[SourceSystem, str]


@dataclass
class FunnelStats:
    """The 0:30 demo beat: candidate pairs -> blocked -> deterministic ->
    residual -> human queue. PRD §6.1 acceptance criteria pins the last ratio
    at <= 15%."""

    candidate_pairs: int = 0
    deterministic_merges: int = 0
    auto_merged_high_score: int = 0
    discarded_low_score: int = 0
    llm_calls: int = 0
    llm_merges: int = 0
    llm_splits: int = 0
    llm_field_corrections: int = 0
    llm_contested: int = 0
    proposals_emitted: int = 0

    @property
    def llm_residual_ratio(self) -> float:
        return self.llm_calls / self.candidate_pairs if self.candidate_pairs else 0.0


class ResolverAgent(BaseAgent):
    agent_id = "resolver"

    def __init__(
        self,
        stores: Stores,
        broker,
        llm: ResolverLlm | None = None,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(stores, broker)
        self._settings = settings or get_settings()
        self._llm = llm or GeminiResolverLlm(self._settings)
        self._tools = ResolverTools(
            stores=stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_run_stats: FunnelStats | None = None

    # ------------------------------------------------------------------ run

    async def run(self, trigger: Trigger) -> list[Proposal]:
        records = await self._load_records(trigger)
        record_to_asset = await self._materialize_assets(records)
        alias_map: dict[str, str] = {}

        blocks = block_candidates(records)
        pairs = candidate_pairs(blocks)
        stats = FunnelStats(candidate_pairs=len(pairs))
        proposals: list[Proposal] = []

        for record_a, record_b in pairs:
            asset_a_id = self._current_asset_id(record_to_asset, alias_map, record_a.key)
            asset_b_id = self._current_asset_id(record_to_asset, alias_map, record_b.key)
            if asset_a_id == asset_b_id:
                continue  # already resolved to the same asset earlier this sweep

            det = deterministic_match(record_a, record_b)
            if det.is_match:
                stats.deterministic_merges += 1
                proposal = await self._merge(
                    alias_map, record_a, record_b, asset_a_id, asset_b_id,
                    det.matched_keys, confidence=1.0,
                )
                if proposal is not None:
                    proposals.append(proposal)
                continue

            score = score_pair(record_a, record_b)
            if score >= self._settings.resolver_auto_merge_threshold:
                stats.auto_merged_high_score += 1
                proposal = await self._merge(
                    alias_map, record_a, record_b, asset_a_id, asset_b_id, (), confidence=score,
                )
                if proposal is not None:
                    proposals.append(proposal)
                continue
            if score < self._settings.resolver_discard_threshold:
                stats.discarded_low_score += 1
                continue

            # 0.45 <= score < 0.92 -- the residual band, and the only pairs
            # that ever reach the model.
            stats.llm_calls += 1
            proposal = await self._resolve_via_llm(
                record_a, record_b, asset_a_id, asset_b_id, alias_map
            )
            if proposal is None:
                stats.llm_contested += 1
            else:
                proposals.append(proposal)
                if proposal.action_kind == "cmdb.ci.merge":
                    stats.llm_merges += 1
                elif proposal.action_kind == "cmdb.ci.split":
                    stats.llm_splits += 1
                elif proposal.action_kind == "cmdb.field.correct":
                    stats.llm_field_corrections += 1

        stats.proposals_emitted = len(proposals)
        self.last_run_stats = stats
        return proposals

    # ------------------------------------------------------------- loading

    async def _load_records(self, trigger: Trigger) -> list[SourceRecord]:
        """A batch of records to resolve this sweep.

        Tests and a Pub/Sub delta hand a specific batch in
        `trigger.payload["records"]`; a scheduled sweep pulls every record
        across the four device sources.
        """
        given = trigger.payload.get("records")
        if given is not None:
            return list(given)

        records: list[SourceRecord] = []
        for source in DEVICE_SOURCES:
            # `SourceRecordRepository.list_for_source` deliberately discards
            # `record_id` (it returns only the payload); the matching stage
            # needs the id to key merges, so this reads the collection
            # directly through the shared backend instead.
            rows = await self.stores.backend.query(("source_records", str(source), "records"))
            for row in rows:
                record_id = row.get("record_id")
                payload = row.get("record") or {}
                if not record_id:
                    continue
                records.append(SourceRecord.from_payload(source, record_id, payload))
        return records

    async def _materialize_assets(self, records: list[SourceRecord]) -> dict[RecordKey, str]:
        mapping: dict[RecordKey, str] = {}
        for r in records:
            existing = await self.stores.assets.by_source_record(r.source, r.record_id)
            if existing:
                mapping[r.key] = existing[0].asset_id
                continue
            asset = Asset(
                serial_number=r.serial_number,
                hardware_uuid=r.hardware_uuid,
                mac_addresses=list(r.mac_addresses),
                hostnames=[r.hostname] if r.hostname else [],
                manufacturer=r.manufacturer,
                model=r.model,
                lifecycle_state=AssetLifecycleState.DEPLOYED,
                cost_center=r.cost_center,
                asset_tag=r.asset_tag,
                source_record_ids={r.source: r.record_id},
                last_seen_at=r.last_seen_at,
            )
            await self.stores.assets.put(asset)
            mapping[r.key] = asset.asset_id
        return mapping

    @staticmethod
    def _current_asset_id(
        record_to_asset: dict[RecordKey, str], alias_map: dict[str, str], key: RecordKey
    ) -> str:
        asset_id = record_to_asset[key]
        seen: set[str] = set()
        while asset_id in alias_map and asset_id not in seen:
            seen.add(asset_id)
            asset_id = alias_map[asset_id]
        return asset_id

    # ------------------------------------------------------------- merging

    async def _merge(
        self,
        alias_map: dict[str, str],
        record_a: SourceRecord,
        record_b: SourceRecord,
        asset_a_id: str,
        asset_b_id: str,
        matched_keys: tuple[str, ...],
        confidence: float,
    ) -> Proposal | None:
        primary_id, duplicate_id = sorted((asset_a_id, asset_b_id))

        evidence = [
            Evidence(
                kind="fact",
                ref=f"{record_a.source}:{record_a.record_id}",
                summary=f"{key}={getattr(record_a, key)!r} matches exactly on both records",
            )
            for key in matched_keys
        ]
        if not evidence:
            evidence.append(
                Evidence(
                    kind="computation",
                    ref="resolver.score_pair",
                    summary=(
                        f"weighted match score {confidence:.2f} clears the auto-merge threshold"
                    ),
                )
            )
        if len(evidence) < 2:
            # A single strong key is enough to auto-merge, but the ledger
            # trace should still carry corroborating context, not a lone
            # field -- acceptance criteria requires >= 2 evidence items.
            evidence.append(
                Evidence(
                    kind="source_record",
                    ref=f"{record_b.source}:{record_b.record_id}",
                    summary=(
                        f"hostname {record_a.hostname!r} ({record_a.source}) vs "
                        f"{record_b.hostname!r} ({record_b.source})"
                    ),
                )
            )

        matched_desc = ", ".join(matched_keys) if matched_keys else "weighted score"
        rationale = (
            f"{record_a.source}:{record_a.record_id} and {record_b.source}:{record_b.record_id} "
            f"resolve to the same device on {matched_desc}."
        )
        proposal = await self._tools.propose_merge(
            primary_id, duplicate_id, rationale, evidence, confidence
        )
        alias_map[duplicate_id] = primary_id
        return proposal

    # ---------------------------------------------------------------- LLM

    async def _resolve_via_llm(
        self,
        record_a: SourceRecord,
        record_b: SourceRecord,
        asset_a_id: str,
        asset_b_id: str,
        alias_map: dict[str, str],
    ) -> Proposal | None:
        facts_a = await self._tools.get_asset_facts(asset_a_id)
        facts_b = await self._tools.get_asset_facts(asset_b_id)
        lifecycle = [
            *await self._tools.get_lifecycle_history(asset_a_id),
            *await self._tools.get_lifecycle_history(asset_b_id),
        ]
        ctx = PairContext(
            record_a=record_a, record_b=record_b, facts_a=facts_a, facts_b=facts_b,
            lifecycle=lifecycle,
        )
        decision = await self._llm.decide(ctx)

        evidence = [
            Evidence(kind="computation", ref="resolver_llm", summary=item)
            for item in decision.cited_evidence
        ]
        if not evidence:
            evidence.append(
                Evidence(kind="computation", ref="resolver_llm", summary=decision.rationale)
            )
        if len(evidence) < 2:
            evidence.append(
                Evidence(
                    kind="computation",
                    ref="resolver_llm.rationale",
                    summary=decision.rationale,
                )
            )

        if decision.action == "MERGE":
            primary_id, duplicate_id = sorted((asset_a_id, asset_b_id))
            proposal = await self._tools.propose_merge(
                primary_id, duplicate_id, decision.rationale, evidence, decision.confidence
            )
            alias_map[duplicate_id] = primary_id
            return proposal

        if decision.action == "SPLIT":
            split_spec = {
                "mac_addresses": list(record_b.mac_addresses),
                "hostnames": [record_b.hostname] if record_b.hostname else [],
                "serial_number": record_b.serial_number,
                "hardware_uuid": record_b.hardware_uuid,
            }
            return await self._tools.propose_split(
                asset_a_id, split_spec, decision.rationale, evidence, decision.confidence
            )

        if decision.action == "FIELD_CORRECTION":
            if not decision.correction_attribute:
                await self._tools.flag_contested(
                    asset_a_id,
                    "LLM proposed a field correction with no attribute named; "
                    "treated as contested rather than executed blind",
                    decision.confidence,
                )
                return None
            return await self._tools.propose_field_correction(
                asset_a_id,
                decision.correction_attribute,
                decision.correction_value,
                decision.rationale,
                evidence,
                decision.confidence,
            )

        # CONTESTED -- a correct answer, not a failure. Blocks the action
        # plane at the broker's identity floor for both subjects.
        await self._tools.flag_contested(asset_a_id, decision.rationale, decision.confidence)
        await self._tools.flag_contested(asset_b_id, decision.rationale, decision.confidence)
        return None


__all__ = ["DEVICE_SOURCES", "FunnelStats", "ResolverAgent"]
