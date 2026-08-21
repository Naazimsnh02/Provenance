"""The deregistration invariant, enforced at the repository.

PRD §4.2 and §6.7. Deregistration is the point at which an asset leaves the
books. Doing that without destruction proof is how a drive with data on it
becomes someone else's problem and nobody's record.

The invariant lives in `AssetRepository`, not in the Custody agent, so it holds
against a future agent, an API call and a seed script equally. These tests are
the 1A slice of `test_custody_invariants.py` (phase 1F); chain-gap detection
lands with the agent.
"""

from __future__ import annotations

import pytest

from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.custody import SanitizationMethod
from provenance.store import Stores
from provenance.store.repositories import InvariantViolation


async def _disposed_asset(stores: Stores) -> Asset:
    asset = Asset(
        asset_tag="ACME-009117",
        serial_number="5CD9284QK1",
        lifecycle_state=AssetLifecycleState.DISPOSED,
    )
    return await stores.assets.put(asset)


async def test_deregistration_refused_without_certificate(stores: Stores, custody_factory) -> None:
    asset = await _disposed_asset(stores)
    # A plausible-looking chain that stops short of certified destruction.
    for kind, days in (("collected", 21), ("in_transit", 19), ("received_by_vendor", 16)):
        await stores.custody.put(custody_factory(asset.asset_id, kind, days_ago=days))

    with pytest.raises(InvariantViolation, match="destruction_certified"):
        await stores.assets.transition_lifecycle(
            asset.asset_id, AssetLifecycleState.DEREGISTERED
        )

    unchanged = await stores.assets.get(asset.asset_id)
    assert unchanged is not None
    assert unchanged.lifecycle_state is AssetLifecycleState.DISPOSED


async def test_a_destruction_event_without_a_certificate_ref_is_not_enough(
    stores: Stores, custody_factory
) -> None:
    """The event kind alone proves nothing; the certificate is the evidence."""
    asset = await _disposed_asset(stores)
    await stores.custody.put(
        custody_factory(
            asset.asset_id,
            "destruction_certified",
            vendor="SecureCycle ITAD",
            sanitization_method=SanitizationMethod.DESTROY,
            certificate_ref=None,
        )
    )

    with pytest.raises(InvariantViolation):
        await stores.assets.assert_deregistration_allowed(asset.asset_id)


async def test_deregistration_allowed_with_certificate(
    stores: Stores, custody_factory, certified_destruction
) -> None:
    asset = await _disposed_asset(stores)
    for kind, days in (("collected", 21), ("in_transit", 19), ("received_by_vendor", 16)):
        await stores.custody.put(custody_factory(asset.asset_id, kind, days_ago=days))
    await stores.custody.put(certified_destruction(asset.asset_id))

    updated = await stores.assets.transition_lifecycle(
        asset.asset_id, AssetLifecycleState.DEREGISTERED
    )

    assert updated.lifecycle_state is AssetLifecycleState.DEREGISTERED


async def test_the_invariant_is_scoped_to_the_asset_being_deregistered(
    stores: Stores, certified_destruction
) -> None:
    """Another asset's certificate must not unlock this one."""
    asset = await _disposed_asset(stores)
    other = await stores.assets.put(
        Asset(asset_tag="ACME-009118", lifecycle_state=AssetLifecycleState.DISPOSED)
    )
    await stores.custody.put(certified_destruction(other.asset_id))

    with pytest.raises(InvariantViolation):
        await stores.assets.transition_lifecycle(
            asset.asset_id, AssetLifecycleState.DEREGISTERED
        )


async def test_other_lifecycle_transitions_are_unaffected(stores: Stores) -> None:
    asset = await stores.assets.put(
        Asset(asset_tag="ACME-009119", lifecycle_state=AssetLifecycleState.RETIRED)
    )

    moved = await stores.assets.transition_lifecycle(
        asset.asset_id, AssetLifecycleState.AWAITING_DISPOSAL
    )

    assert moved.lifecycle_state is AssetLifecycleState.AWAITING_DISPOSAL


async def test_custody_chain_reads_in_the_order_it_happened(
    stores: Stores, custody_factory, certified_destruction
) -> None:
    asset = await _disposed_asset(stores)
    await stores.custody.put(custody_factory(asset.asset_id, "received_by_vendor", days_ago=16))
    await stores.custody.put(custody_factory(asset.asset_id, "collected", days_ago=21))
    await stores.custody.put(custody_factory(asset.asset_id, "in_transit", days_ago=19))
    await stores.custody.put(certified_destruction(asset.asset_id))

    chain = await stores.custody.for_asset(asset.asset_id)

    assert [e.kind for e in chain] == [
        "collected",
        "in_transit",
        "received_by_vendor",
        "destruction_certified",
    ]


async def test_deregistering_an_unknown_asset_is_refused(stores: Stores) -> None:
    with pytest.raises(InvariantViolation, match="unknown asset"):
        await stores.assets.transition_lifecycle("ast_nonexistent", AssetLifecycleState.RETIRED)
