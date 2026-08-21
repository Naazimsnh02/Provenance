"""Executors for the CMDB action kinds the Resolver emits.

Every one of these is idempotent. The Resolver runs on a 6-hour sweep and on
Pub/Sub deltas, so the same merge can plausibly be proposed twice; re-executing
must be a no-op rather than a second write.
"""

from __future__ import annotations

from typing import Any

from provenance.broker.executor import BaseExecutor, ExecutionResult, ExecutorError
from provenance.ids import new_id, utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.facts import ProvenancedFact, SourceSystem, SubjectType
from provenance.models.proposals import Proposal


class FieldCorrectionExecutor(BaseExecutor):
    """`cmdb.field.correct` (T0) — append a correcting fact.

    The correction wins by being appended and superseding, never by overwriting.
    The fact the source got wrong stays readable and still names the source,
    which is what lets a bad correction be argued about later.
    """

    action_kind = "cmdb.field.correct"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        asset_id = p.subject_ids[0]
        attribute = p.payload.get("attribute")
        if not attribute:
            return None
        current = await self._stores.assets.resolve(asset_id, attribute)
        return {
            "asset_id": asset_id,
            "attribute": attribute,
            "value": current.value if current else None,
            "fact_id": current.fact_id if current else None,
            "source": str(current.source) if current else None,
        }

    async def _apply(self, p: Proposal) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        attribute = p.payload.get("attribute")
        if not attribute:
            raise ExecutorError("cmdb.field.correct requires payload.attribute")
        value = p.payload.get("value")

        if await self._stores.assets.get(asset_id) is None:
            # Firestore will happily create a facts subcollection under a
            # document that does not exist, leaving orphan facts that no
            # resolution read will ever reach. Refuse instead.
            raise ExecutorError(f"cmdb.field.correct cannot resolve asset {asset_id}")

        current = await self._stores.assets.resolve(asset_id, attribute)
        if current is not None and current.value == value and current.source is SourceSystem.AGENT:
            # Already corrected to this value by the fleet. Re-running the sweep
            # must not stack a second identical fact on top.
            return ExecutionResult(
                ok=True,
                detail=f"{attribute} already reads {value!r}; no new fact appended",
                extra={"idempotent_skip": True},
            )

        correction = ProvenancedFact(
            subject_type=SubjectType.ASSET,
            subject_id=asset_id,
            attribute=attribute,
            value=value,
            source=SourceSystem.AGENT,
            observed_at=utc_now(),
            confidence=p.confidence,
            asserted_by=p.agent_identity,
            rationale_id=p.proposal_id,
        )
        await self._stores.assets.correct_attribute(correction)
        return ExecutionResult(
            ok=True,
            detail=f"{attribute} corrected to {value!r}",
            after_state={
                "asset_id": asset_id,
                "attribute": attribute,
                "value": value,
                "fact_id": correction.fact_id,
                "source": str(SourceSystem.AGENT),
            },
        )


class MergeExecutor(BaseExecutor):
    """`cmdb.ci.merge` (T0) — fold a duplicate asset into a primary.

    The duplicate is not deleted. It is marked merged and keeps pointing at the
    primary, so a merge that turns out to be wrong is visible and reversible
    rather than a hole where a record used to be.
    """

    action_kind = "cmdb.ci.merge"

    def _ids(self, p: Proposal) -> tuple[str, str]:
        primary = p.payload.get("primary_asset_id")
        duplicate = p.payload.get("duplicate_asset_id")
        if not primary or not duplicate:
            raise ExecutorError(
                "cmdb.ci.merge requires payload.primary_asset_id and payload.duplicate_asset_id"
            )
        if primary == duplicate:
            raise ExecutorError("cmdb.ci.merge refuses to merge an asset into itself")
        return primary, duplicate

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        primary_id, duplicate_id = self._ids(p)
        primary = await self._stores.assets.get(primary_id)
        duplicate = await self._stores.assets.get(duplicate_id)
        return {
            "primary": primary.model_dump(mode="json") if primary else None,
            "duplicate": duplicate.model_dump(mode="json") if duplicate else None,
        }

    async def _apply(self, p: Proposal) -> ExecutionResult:
        primary_id, duplicate_id = self._ids(p)
        primary = await self._stores.assets.get(primary_id)
        duplicate = await self._stores.assets.get(duplicate_id)
        if primary is None or duplicate is None:
            raise ExecutorError(
                f"cmdb.ci.merge cannot resolve both assets "
                f"({primary_id}, {duplicate_id})"
            )

        if duplicate.lifecycle_state is AssetLifecycleState.DEREGISTERED:
            return ExecutionResult(
                ok=True,
                detail=f"{duplicate_id} already merged into {primary_id}",
                extra={"idempotent_skip": True},
            )

        merged = self._union(primary, duplicate)
        await self._stores.assets.put(merged)
        retired_duplicate = duplicate.model_copy(
            update={"lifecycle_state": AssetLifecycleState.DEREGISTERED}
        )
        await self._stores.assets.put(retired_duplicate)

        return ExecutionResult(
            ok=True,
            detail=f"merged {duplicate_id} into {primary_id}",
            after_state={
                "primary": merged.model_dump(mode="json"),
                "duplicate": retired_duplicate.model_dump(mode="json"),
            },
        )

    @staticmethod
    def _union(primary: Asset, duplicate: Asset) -> Asset:
        """Take the union of identifiers, preferring the primary's scalars.

        A merge should never lose an identifier: the duplicate's MACs, hostnames
        and source record ids are exactly what will let a future sweep recognise
        the same device arriving from a fifth source.
        """

        def merge_list(a: list[str], b: list[str]) -> list[str]:
            return list(dict.fromkeys([*a, *b]))

        return primary.model_copy(
            update={
                "mac_addresses": merge_list(primary.mac_addresses, duplicate.mac_addresses),
                "hostnames": merge_list(primary.hostnames, duplicate.hostnames),
                "serial_number": primary.serial_number or duplicate.serial_number,
                "hardware_uuid": primary.hardware_uuid or duplicate.hardware_uuid,
                "asset_tag": primary.asset_tag or duplicate.asset_tag,
                "manufacturer": primary.manufacturer or duplicate.manufacturer,
                "model": primary.model or duplicate.model,
                "assigned_person_id": primary.assigned_person_id
                or duplicate.assigned_person_id,
                "cost_center": primary.cost_center or duplicate.cost_center,
                "purchase_order_id": primary.purchase_order_id or duplicate.purchase_order_id,
                "servicenow_asset_sys_id": primary.servicenow_asset_sys_id
                or duplicate.servicenow_asset_sys_id,
                "servicenow_ci_sys_id": primary.servicenow_ci_sys_id
                or duplicate.servicenow_ci_sys_id,
                "source_record_ids": {
                    **duplicate.source_record_ids,
                    **primary.source_record_ids,
                },
                "last_seen_at": max(
                    filter(None, [primary.last_seen_at, duplicate.last_seen_at]),
                    default=None,
                ),
            }
        )


class SplitExecutor(BaseExecutor):
    """`cmdb.ci.split` (T0) — separate two devices wrongly held as one.

    The classic cause is a cloned VM inheriting a template's hardware UUID.
    """

    action_kind = "cmdb.ci.split"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        asset = await self._stores.assets.get(p.subject_ids[0])
        return {"asset": asset.model_dump(mode="json") if asset else None}

    async def _apply(self, p: Proposal) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        spec = p.payload.get("split_spec") or {}
        asset = await self._stores.assets.get(asset_id)
        if asset is None:
            raise ExecutorError(f"cmdb.ci.split cannot resolve asset {asset_id}")

        new_asset_id = spec.get("new_asset_id") or new_id("ast")
        if await self._stores.assets.get(new_asset_id) is not None:
            return ExecutionResult(
                ok=True,
                detail=f"{asset_id} already split into {new_asset_id}",
                extra={"idempotent_skip": True},
            )

        moved_macs = [m for m in asset.mac_addresses if m in set(spec.get("mac_addresses", []))]
        moved_hostnames = [h for h in asset.hostnames if h in set(spec.get("hostnames", []))]

        offshoot = Asset(
            asset_id=new_asset_id,
            serial_number=spec.get("serial_number"),
            hardware_uuid=spec.get("hardware_uuid"),
            mac_addresses=moved_macs,
            hostnames=moved_hostnames,
            manufacturer=asset.manufacturer,
            model=asset.model,
            lifecycle_state=asset.lifecycle_state,
            # A freshly split record is by definition not yet well identified.
            identity_confidence=min(asset.identity_confidence, p.confidence),
        )
        remainder = asset.model_copy(
            update={
                "mac_addresses": [m for m in asset.mac_addresses if m not in set(moved_macs)],
                "hostnames": [h for h in asset.hostnames if h not in set(moved_hostnames)],
            }
        )
        await self._stores.assets.put(offshoot)
        await self._stores.assets.put(remainder)

        return ExecutionResult(
            ok=True,
            detail=f"split {asset_id}; created {new_asset_id}",
            after_state={
                "asset": remainder.model_dump(mode="json"),
                "new_asset": offshoot.model_dump(mode="json"),
            },
        )


class LinkPurchaseExecutor(BaseExecutor):
    """`asset.link_purchase` (T0) — attach a purchase order to an asset."""

    action_kind = "asset.link_purchase"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        asset = await self._stores.assets.get(p.subject_ids[0])
        return {"purchase_order_id": asset.purchase_order_id} if asset else None

    async def _apply(self, p: Proposal) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        po_id = p.payload.get("purchase_order_id")
        if not po_id:
            raise ExecutorError("asset.link_purchase requires payload.purchase_order_id")

        asset = await self._stores.assets.get(asset_id)
        if asset is None:
            raise ExecutorError(f"asset.link_purchase cannot resolve asset {asset_id}")
        if asset.purchase_order_id == po_id:
            return ExecutionResult(
                ok=True,
                detail=f"{asset_id} already linked to {po_id}",
                extra={"idempotent_skip": True},
            )

        await self._stores.assets.put(asset.model_copy(update={"purchase_order_id": po_id}))
        return ExecutionResult(
            ok=True,
            detail=f"linked {asset_id} to purchase order {po_id}",
            after_state={"purchase_order_id": po_id},
        )


class RetireExecutor(BaseExecutor):
    """`cmdb.ci.retire` (T1) — retire a CI, reversibly, inside a grace window.

    This is the tier the demo turns on: the action happens now, a countdown
    starts, and an objection inside the window puts the previous lifecycle state
    back. The rollback token carries the prior state, so the revert does not
    depend on guessing what "before" was.
    """

    action_kind = "cmdb.ci.retire"

    async def _capture(self, p: Proposal) -> dict[str, Any] | None:
        asset = await self._stores.assets.get(p.subject_ids[0])
        return {"lifecycle_state": str(asset.lifecycle_state)} if asset else None

    async def _apply(self, p: Proposal) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        asset = await self._stores.assets.get(asset_id)
        if asset is None:
            raise ExecutorError(f"cmdb.ci.retire cannot resolve asset {asset_id}")

        if asset.lifecycle_state is AssetLifecycleState.RETIRED:
            return ExecutionResult(
                ok=True,
                detail=f"{asset_id} is already retired",
                rollback_token=p.rollback_token,
                extra={"idempotent_skip": True},
            )

        previous = asset.lifecycle_state
        await self._stores.assets.put(
            asset.model_copy(update={"lifecycle_state": AssetLifecycleState.RETIRED})
        )
        return ExecutionResult(
            ok=True,
            detail=f"retired {asset_id} (was {previous})",
            after_state={"lifecycle_state": str(AssetLifecycleState.RETIRED)},
            rollback_token=str(previous),
        )

    async def _revert(self, p: Proposal, token: str) -> ExecutionResult:
        asset_id = p.subject_ids[0]
        asset = await self._stores.assets.get(asset_id)
        if asset is None:
            raise ExecutorError(f"cmdb.ci.retire rollback cannot resolve asset {asset_id}")

        try:
            previous = AssetLifecycleState(token)
        except ValueError as exc:
            raise ExecutorError(
                f"rollback token {token!r} is not a lifecycle state; refusing to guess"
            ) from exc

        if asset.lifecycle_state is previous:
            return ExecutionResult(
                ok=True,
                detail=f"{asset_id} already back at {previous}",
                extra={"idempotent_skip": True},
            )

        await self._stores.assets.put(asset.model_copy(update={"lifecycle_state": previous}))
        return ExecutionResult(
            ok=True,
            detail=f"rolled {asset_id} back to {previous}",
            after_state={"lifecycle_state": str(previous)},
        )
