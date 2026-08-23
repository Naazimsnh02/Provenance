"""Governance configuration loads, and says what the PRD says it says.

The tier table is the one artifact in this system that must never be derived
from a model. These tests pin the shipped values so that a change to a tier is a
visible, deliberate diff rather than a quiet edit.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from provenance.config import (
    ActionPolicy,
    RiskPolicy,
    Settings,
    UnknownActionKindError,
    get_protected_titles,
    get_risk_policy,
)


def test_every_action_kind_in_appendix_a_is_present() -> None:
    policy = get_risk_policy()
    expected = {
        "cmdb.field.correct": 0,
        "cmdb.ci.merge": 0,
        "cmdb.ci.split": 0,
        "software.normalize.map": 0,
        "asset.link_purchase": 0,
        "elp.recompute": 0,
        "evidence.assemble": 0,
        "custody.record_event": 0,
        "cmdb.ci.retire": 1,
        "saas.seat.suspend": 1,
        "hardware.stock.reserve": 1,
        "recovery.chase.open": 1,
        "renewal.draft": 1,
        "provisioning.request.open": 1,
        "saas.seat.revoke": 2,
        "license.reclaim_paid": 2,
        "purchase.order.place": 2,
        "device.wipe": 2,
        "disposal.authorize": 2,
        "vendor.email.send": 2,
        "audit.response.submit": 3,
        "contract.sign": 3,
        "proposal.self_approve": 3,
        "ledger.mutate": 3,
        # Phase 2 addition, not in the PRD's original Appendix A: the
        # ServiceNow write-back executor (broker/executors/servicenow.py).
        # Tiered T1 like cmdb.ci.retire -- a correction to a system outside
        # Provenance's own store, reversible in a grace window.
        "cmdb.servicenow.correct": 1,
    }

    assert {kind: p.tier for kind, p in policy.actions.items()} == expected


def test_hard_blocks_are_exactly_the_two_self_dealing_actions() -> None:
    policy = get_risk_policy()
    hard_blocked = {kind for kind, p in policy.actions.items() if p.hard_block}

    # Approving your own proposal and rewriting the ledger are the two ways an
    # agent could launder its own authority. Neither has an execution path.
    assert hard_blocked == {"proposal.self_approve", "ledger.mutate"}
    assert all(policy.actions[kind].tier == 3 for kind in hard_blocked)


def test_grace_hours_are_declared_for_every_tier_one_action() -> None:
    policy = get_risk_policy()
    t1 = {kind: p for kind, p in policy.actions.items() if p.tier == 1}

    assert t1, "the tier table must contain tier 1 actions"
    assert all(p.grace_hours is not None and p.grace_hours > 0 for p in t1.values())
    assert policy.grace_hours("cmdb.ci.retire", default=168) == 168
    assert policy.grace_hours("provisioning.request.open", default=168) == 24
    # A tier 0 action has no window, so it falls back to the caller's default.
    assert policy.grace_hours("cmdb.ci.merge", default=168) == 168


def test_grace_hours_on_a_non_tier_one_action_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ActionPolicy(tier=2, grace_hours=48)


def test_the_four_escalation_rules_are_loaded_in_order() -> None:
    policy = get_risk_policy()

    assert [r.name for r in policy.escalation_rules] == [
        "monetary",
        "blast_radius",
        "contested_identity",
        "stale_evidence",
    ]
    # Every rule escalates. There is no de-escalating effect to configure.
    assert {r.effect for r in policy.escalation_rules} == {"escalate_one_tier"}


def test_the_action_plane_identity_floor_is_configured() -> None:
    assert get_risk_policy().action_plane_min_identity_confidence == 0.70


def test_an_unknown_action_kind_raises_rather_than_defaulting() -> None:
    """Defaulting an unknown action to T0 is the easiest way to smuggle in an
    ungoverned write, so the loader refuses instead."""
    policy = get_risk_policy()

    assert not policy.known_action("cmdb.ci.obliterate")
    with pytest.raises(UnknownActionKindError):
        policy.base_tier("cmdb.ci.obliterate")
    assert not policy.is_hard_blocked("cmdb.ci.obliterate")


def test_a_tier_outside_zero_to_three_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RiskPolicy.model_validate({"actions": {"x.y": {"tier": 4}}})


def test_dry_run_defaults_on() -> None:
    """The read-only pilot must be safe by default, not by remembering."""
    assert Settings(_env_file=None).dry_run is True


def test_resolver_thresholds_must_leave_a_residual_band() -> None:
    """If discard >= auto-merge there is no band for the model to see, which
    would silently make the whole deterministic-first funnel a no-op."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            resolver_auto_merge_threshold=0.5,
            resolver_discard_threshold=0.9,
        )


def test_settings_defaults_match_the_documented_env_file() -> None:
    settings = Settings(_env_file=None)

    assert settings.resolver_auto_merge_threshold == 0.92
    assert settings.resolver_discard_threshold == 0.45
    assert settings.normalizer_min_confidence == 0.75
    assert settings.action_plane_min_identity_confidence == 0.70
    assert settings.default_grace_hours == 168
    assert settings.gemini_model == "gemini-3.7-flash"
    assert settings.model_armor_enabled is True


def test_protected_titles_guardrail_config_loads() -> None:
    """Steward is not built in Phase 1, but its guardrails are configuration
    from day one rather than a retrofit."""
    protected = get_protected_titles()

    assert "on_leave" in protected.protected_employment_statuses
    assert protected.min_days_since_assignment_when_signal_less == 90
    assert protected.is_protected("ttl_x", product="Okta Break-Glass Admin")
    assert not protected.is_protected("ttl_x", product="Figma Organization")
