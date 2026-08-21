"""1A exit criterion: models round-trip through the store.

Runs against the in-memory backend by default and against the Firestore
emulator when `FIRESTORE_EMULATOR_HOST` is set — same assertions either way.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from provenance.ids import utc_now
from provenance.models.assets import Asset, AssetLifecycleState
from provenance.models.contracts import Contract
from provenance.models.entitlements import EffectiveLicensePosition, Entitlement, LicenseMetric
from provenance.models.facts import SourceSystem, SubjectType
from provenance.models.people import Person, Seat
from provenance.models.proposals import Proposal
from provenance.models.software import RawInstall, SoftwareTitle
from provenance.store import Stores


async def test_asset_round_trips(stores: Stores, asset: Asset) -> None:
    await stores.assets.put(asset)
    loaded = await stores.assets.get(asset.asset_id)

    assert loaded == asset


async def test_mac_addresses_normalize_across_source_punctuation(asset: Asset) -> None:
    # Four sources punctuate MACs four ways; the model settles it once so the
    # Resolver's overlap term compares like with like.
    assert asset.mac_addresses == ["A483E72B1109", "A483E72B110A"]


async def test_fact_round_trips_under_its_subject(
    stores: Stores, asset: Asset, fact_factory
) -> None:
    await stores.assets.put(asset)
    fact = fact_factory(asset.asset_id)
    await stores.assets.append_fact(fact)

    facts = await stores.assets.get_facts(asset.asset_id)

    assert [f.fact_id for f in facts] == [fact.fact_id]
    assert facts[0].value == "C02XL0GTJGH5"
    assert facts[0].is_current


async def test_person_seat_contract_entitlement_and_elp_round_trip(stores: Stores) -> None:
    now = utc_now()
    person = Person(
        email="Dana.Okoro@acme.example",
        display_name="Dana Okoro",
        employment_status="active",
        worker_type="employee",
        hire_date=now - timedelta(days=900),
    )
    title = SoftwareTitle(publisher="Figma", product="Figma Organization")
    seat = Seat(
        title_id=title.title_id,
        person_id=person.person_id,
        assigned_at=now - timedelta(days=400),
        last_active_at=now - timedelta(days=95),
        activity_source=SourceSystem.OKTA,
        monthly_cost_usd=45.0,
    )
    contract = Contract(
        vendor="Figma",
        title_ids=[title.title_id],
        start_date=now - timedelta(days=300),
        end_date=now + timedelta(days=65),
        auto_renews=True,
        notice_period_days=30,
        annual_value_usd=54_000.0,
        seat_count=100,
    )
    entitlement = Entitlement(
        title_id=title.title_id,
        metric=LicenseMetric.SUBSCRIPTION_SEAT,
        quantity=100,
        effective_from=contract.start_date,
        effective_to=contract.end_date,
        contract_id=contract.contract_id,
    )
    elp = EffectiveLicensePosition(
        publisher="Figma",
        title_id=title.title_id,
        metric=LicenseMetric.SUBSCRIPTION_SEAT,
        entitled_quantity=100,
        effective_consumption=84,
        raw_install_count=91,
        position=16,
        assumptions=["Viewer seats excluded: not entitlement-bearing under the Org plan."],
        confidence=0.88,
    )

    await stores.people.put(person)
    await stores.titles.put(title)
    await stores.seats.put(seat)
    await stores.contracts.put(contract)
    await stores.entitlements.put(entitlement)
    await stores.elp.put(elp)

    assert (await stores.people.get(person.person_id)) == person
    assert (await stores.seats.get(seat.seat_id)) == seat
    assert (await stores.contracts.get(contract.contract_id)) == contract
    assert (await stores.entitlements.get(entitlement.entitlement_id)) == entitlement
    assert (await stores.elp.get(elp.elp_id)) == elp
    # Email is lowercased at the model boundary, so lookup does not depend on
    # which source's casing happened to win.
    assert await stores.people.by_email("dana.okoro@acme.example") == [person]


async def test_proposal_round_trips(stores: Stores, proposal: Proposal) -> None:
    await stores.proposals.put(proposal)

    assert (await stores.proposals.get(proposal.proposal_id)) == proposal


async def test_unrecognized_installs_come_back_oldest_first(stores: Stores) -> None:
    now = utc_now()
    old = RawInstall(
        device_source_id="intune-441",
        source=SourceSystem.INTUNE,
        raw_name="Trimble Connect 5.2 (x64) en-us",
        observed_at=now - timedelta(days=9),
    )
    recent = RawInstall(
        device_source_id="intune-442",
        source=SourceSystem.INTUNE,
        raw_name="Bluebeam Revu 21",
        observed_at=now - timedelta(days=1),
    )
    normalized = RawInstall(
        device_source_id="intune-443",
        source=SourceSystem.INTUNE,
        raw_name="Microsoft Office 16.0.1234",
        observed_at=now - timedelta(days=30),
        normalization_status="normalized",
        normalized_title_id="ttl_office",
    )
    await stores.raw_installs.put_many([recent, normalized, old])

    backlog = await stores.raw_installs.unrecognized()

    assert [r.raw_install_id for r in backlog] == [old.raw_install_id, recent.raw_install_id]


async def test_asset_lookup_by_serial_uuid_and_mac(stores: Stores, asset: Asset) -> None:
    await stores.assets.put(asset)

    assert await stores.assets.by_serial("C02XL0GTJGH5") == [asset]
    assert await stores.assets.by_hardware_uuid(asset.hardware_uuid or "") == [asset]
    # Queried with colons; stored without. The repository normalizes on the way in.
    assert await stores.assets.by_mac("a4:83:e7:2b:11:09") == [asset]


async def test_source_record_keeps_the_raw_payload(stores: Stores) -> None:
    payload = {
        "id": "8f2c-441",
        "serialNumber": "C02XL0GTJGH5",
        "azureADDeviceId": "0d9b-77ac",
        "wiFiMacAddress": "A483E72B1109",
    }
    await stores.source_records.put(SourceSystem.INTUNE, "8f2c-441", payload)

    assert await stores.source_records.get(SourceSystem.INTUNE, "8f2c-441") == payload


async def test_naive_datetimes_are_rejected() -> None:
    from datetime import datetime

    with pytest.raises(ValueError):
        Asset(
            lifecycle_state=AssetLifecycleState.DEPLOYED,
            last_seen_at=datetime(2026, 8, 21, 12, 0, 0),  # noqa: DTZ001 - the point of the test
        )


async def test_subject_type_mismatch_is_refused(stores: Stores, fact_factory) -> None:
    person_fact = fact_factory("per_01").model_copy(
        update={"subject_type": SubjectType.PERSON}
    )

    from provenance.store.repositories import InvariantViolation

    with pytest.raises(InvariantViolation):
        await stores.assets.append_fact(person_fact)
