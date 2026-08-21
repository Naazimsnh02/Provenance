"""The resolution rule: confidence x source weight x recency decay.

The cases below are the ones that distinguish this from ServiceNow's IRE, which
settles conflicts by static numeric precedence alone.
"""

from __future__ import annotations

import math

import pytest

from provenance.config import SourceWeights, get_source_weights
from provenance.models.facts import SourceSystem
from provenance.store import Stores
from provenance.store.resolution import fact_score, recency_decay, resolve_all, resolve_attribute


def test_recency_decay_halves_every_half_life() -> None:
    from datetime import timedelta

    from provenance.ids import utc_now

    now = utc_now()
    assert recency_decay(now, 30.0, now) == pytest.approx(1.0)
    assert recency_decay(now - timedelta(days=30), 30.0, now) == pytest.approx(0.5)
    assert recency_decay(now - timedelta(days=60), 30.0, now) == pytest.approx(0.25)


def test_score_is_the_product_of_all_three_terms(fact_factory) -> None:
    weights = get_source_weights()
    fact = fact_factory("ast_01", source=SourceSystem.JAMF, confidence=0.8, age_days=30)

    expected = 0.8 * weights.weight_for(SourceSystem.JAMF) * 0.5
    assert fact_score(fact) == pytest.approx(expected, rel=1e-3)


def test_a_fresh_low_precedence_source_beats_a_stale_high_precedence_one(fact_factory) -> None:
    """The ghost-asset case, and the whole reason recency is a term.

    ServiceNow's IRE would keep the ServiceNow CI value because precedence is
    static. Provenance prefers the source that actually saw the device recently.
    """
    stale_jamf = fact_factory(
        "ast_01", value="prod-web-03", source=SourceSystem.JAMF, age_days=420
    )
    fresh_servicenow = fact_factory(
        "ast_01", value="PROD-WEB-03.acme.com", source=SourceSystem.SERVICENOW_CI, age_days=1
    )

    winner = resolve_attribute([stale_jamf, fresh_servicenow])

    assert winner is fresh_servicenow


def test_precedence_still_decides_when_recency_is_equal(fact_factory) -> None:
    servicenow = fact_factory("ast_01", value="wrong", source=SourceSystem.SERVICENOW_CI)
    jamf = fact_factory("ast_01", value="right", source=SourceSystem.JAMF)

    assert resolve_attribute([servicenow, jamf]) is jamf


def test_low_confidence_loses_to_high_confidence_from_a_weaker_source(fact_factory) -> None:
    hedged_jamf = fact_factory("ast_01", source=SourceSystem.JAMF, confidence=0.30)
    certain_snow = fact_factory("ast_01", source=SourceSystem.SERVICENOW_CI, confidence=1.0)

    assert resolve_attribute([hedged_jamf, certain_snow]) is certain_snow


def test_superseded_facts_are_excluded_but_not_destroyed(fact_factory) -> None:
    original = fact_factory("ast_01", value="C02XL0GTJGH5")
    correction = fact_factory("ast_01", value="C02XL0GTJGH9")
    superseded = original.supersede(correction.fact_id)

    winner = resolve_attribute([superseded, correction])

    assert winner is correction
    # The original still carries what the source actually asserted.
    assert original.value == "C02XL0GTJGH5"
    assert original.superseded_by is None  # supersede() never mutates in place
    assert superseded.superseded_by == correction.fact_id


def test_a_fact_cannot_supersede_itself(fact_factory) -> None:
    fact = fact_factory("ast_01")
    with pytest.raises(ValueError):
        fact.supersede(fact.fact_id)


def test_unknown_source_falls_back_to_the_default_weight() -> None:
    weights = SourceWeights(weights={"jamf": 0.95}, default_weight=0.4)

    assert weights.weight_for("lansweeper") == 0.4
    assert weights.weight_for(SourceSystem.JAMF) == 0.95


def test_per_subject_half_life_override_is_honoured(fact_factory) -> None:
    """PRD §16 anticipates longer half-lives for servers and network gear."""
    weights = SourceWeights(
        weights={"jamf": 1.0},
        recency={"half_life_days": 30.0, "by_subject_type": {"asset": 120.0}},
    )
    fact = fact_factory("ast_01", source=SourceSystem.JAMF, confidence=1.0, age_days=120)

    assert fact_score(fact, weights) == pytest.approx(0.5, rel=1e-3)


def test_resolve_all_returns_one_winner_per_attribute(fact_factory) -> None:
    facts = [
        fact_factory("ast_01", attribute="hardware.serial_number", value="A", age_days=200),
        fact_factory("ast_01", attribute="hardware.serial_number", value="B", age_days=1),
        fact_factory("ast_01", attribute="network.hostname", value="prod-web-03"),
    ]

    resolved = resolve_all(facts)

    assert set(resolved) == {"hardware.serial_number", "network.hostname"}
    assert resolved["hardware.serial_number"].value == "B"


def test_resolution_is_deterministic_under_a_tie(fact_factory) -> None:
    """Two replicas must never disagree about the current value."""
    a = fact_factory("ast_01", value="A")
    b = a.model_copy(update={"fact_id": "fact_zzz", "value": "B"})

    assert resolve_attribute([a, b]) is resolve_attribute([b, a])


def test_empty_input_resolves_to_nothing() -> None:
    assert resolve_attribute([]) is None
    assert resolve_all([]) == {}


def test_zero_half_life_is_rejected_rather_than_dividing_by_zero(fact_factory) -> None:
    from provenance.ids import utc_now

    with pytest.raises(ValueError):
        recency_decay(utc_now(), 0.0)


async def test_correction_supersedes_through_the_repository(
    stores: Stores, asset, fact_factory
) -> None:
    await stores.assets.put(asset)
    original = fact_factory(asset.asset_id, value="C02XL0GTJGH5", age_days=5)
    await stores.assets.append_fact(original)

    correction = fact_factory(asset.asset_id, value="C02XL0GTJGH9", age_days=0)
    await stores.assets.correct_attribute(correction)

    current = await stores.assets.resolve(asset.asset_id, "hardware.serial_number")
    assert current is not None and current.value == "C02XL0GTJGH9"

    # Both facts are still on record; only one is current.
    everything = await stores.assets.get_facts(asset.asset_id)
    assert len(everything) == 2
    superseded = next(f for f in everything if f.fact_id == original.fact_id)
    assert superseded.superseded_by == correction.fact_id
    assert superseded.value == "C02XL0GTJGH5"


def test_source_weights_config_is_loadable_and_ordered_as_documented() -> None:
    weights = get_source_weights()

    # An agent-asserted fact carries a rationale into the ledger, so it outranks
    # any single raw source; the CMDB CI is the record under correction and sits
    # last. If this ordering ever changes it should change deliberately.
    assert weights.weight_for(SourceSystem.AGENT) > weights.weight_for(SourceSystem.JAMF)
    assert weights.weight_for(SourceSystem.JAMF) > weights.weight_for(SourceSystem.ENTRA)
    assert weights.weight_for(SourceSystem.SERVICENOW_ASSET) > weights.weight_for(
        SourceSystem.SERVICENOW_CI
    )
    assert all(0.0 < w <= 1.0 for w in weights.weights.values())
    assert not math.isnan(weights.default_weight)
