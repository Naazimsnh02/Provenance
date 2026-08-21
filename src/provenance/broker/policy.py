"""Deterministic tier classification.

Nothing in this module calls a model, and nothing in it can. The base tier is a
table lookup; the four escalation rules are code predicates; the thresholds come
out of `config/risk_policy.yaml`. That combination is what makes the tier a
*decision the organisation made*, rather than an opinion the system formed at
request time.

Three properties the tests pin, because the whole governance claim rests on them:

* escalation **composes** — two rules firing move a T0 to T2;
* escalation **caps at T3** and never wraps or overflows;
* escalation **never de-escalates** — there is no configurable effect that
  lowers a tier, so the final tier is always >= the base tier.

On evaluating the YAML `condition` strings: they are *not* evaluated. Passing a
config string to `eval()` would turn a reviewed governance file into a code
execution path. Each rule is implemented as a named predicate here, and the
loader refuses to start if the config names a rule with no implementation. The
numeric threshold *is* read out of the condition string, so editing `1000` in the
YAML genuinely changes behaviour and the file is not decorative.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from provenance.config import RiskPolicy, get_risk_policy
from provenance.ids import age_days, utc_now
from provenance.models.proposals import Proposal

MAX_TIER = 3


@dataclass(frozen=True)
class EscalationContext:
    """Everything a rule is allowed to look at.

    Deliberately small. A rule that needs a wider view of the world is a rule
    whose outcome is hard to predict from the config file, which defeats the
    purpose of having the config file.
    """

    proposal: Proposal
    subject_identity_confidence: float | None = None
    now: datetime = field(default_factory=utc_now)


RulePredicate = Callable[[EscalationContext, float], bool]


def _monetary(ctx: EscalationContext, threshold: float) -> bool:
    value = ctx.proposal.payload.get("monetary_value_usd")
    try:
        return float(value) > threshold  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def _blast_radius(ctx: EscalationContext, threshold: float) -> bool:
    return len(ctx.proposal.subject_ids) > threshold


def _contested_identity(ctx: EscalationContext, threshold: float) -> bool:
    # Unknown confidence is not low confidence. Subjects with no identity score
    # at all (a contract, a software title) must not be escalated by accident.
    if ctx.subject_identity_confidence is None:
        return False
    return ctx.subject_identity_confidence < threshold


def _stale_evidence(ctx: EscalationContext, threshold: float) -> bool:
    ages = [
        age_days(item.observed_at, ctx.now)
        for item in ctx.proposal.evidence
        if item.observed_at is not None
    ]
    # Undated evidence has unknown age, not infinite age, so it does not fire
    # this rule. Whether an entirely undated evidence set should escalate is a
    # Phase 2 tuning question against real data (PRD §16).
    return bool(ages) and max(ages) > threshold


#: name -> (predicate, pattern that extracts the threshold from `condition`)
RULE_IMPLEMENTATIONS: dict[str, tuple[RulePredicate, re.Pattern[str]]] = {
    "monetary": (
        _monetary,
        re.compile(r"payload\.monetary_value_usd\s*>\s*(-?[\d.]+)"),
    ),
    "blast_radius": (
        _blast_radius,
        re.compile(r"len\(payload\.subject_ids\)\s*>\s*(-?[\d.]+)"),
    ),
    "contested_identity": (
        _contested_identity,
        re.compile(r"subject\.identity_confidence\s*<\s*(-?[\d.]+)"),
    ),
    "stale_evidence": (
        _stale_evidence,
        re.compile(r"max_evidence_age_days\s*>\s*(-?[\d.]+)"),
    ),
}


class PolicyConfigurationError(RuntimeError):
    """The tier table and the code disagree.

    Raised at load time rather than at classification time: a broker that starts
    with a rule it cannot evaluate would silently under-classify every proposal
    that rule was written to catch.
    """


@dataclass(frozen=True)
class CompiledRule:
    name: str
    condition: str
    threshold: float
    predicate: RulePredicate

    def fires(self, ctx: EscalationContext) -> bool:
        return self.predicate(ctx, self.threshold)


@dataclass(frozen=True)
class TierDecision:
    """The classification, with its whole derivation attached.

    The derivation goes onto the ledger. "This was T2" is an assertion; "this
    was T0, escalated by monetary (>1000) and blast_radius (>25), capped at T2"
    is a reconstruction.
    """

    action_kind: str
    base_tier: int
    final_tier: int
    applied_rules: tuple[str, ...] = ()
    hard_blocked: bool = False
    capped: bool = False

    @property
    def escalated(self) -> bool:
        return self.final_tier > self.base_tier

    def explain(self) -> str:
        if self.hard_blocked:
            return (
                f"{self.action_kind} is hard-blocked in config/risk_policy.yaml: "
                "refused at T3 with no execution path."
            )
        if not self.applied_rules:
            return f"{self.action_kind} classified T{self.final_tier} from the tier table."
        rules = ", ".join(self.applied_rules)
        capped = " (capped at T3)" if self.capped else ""
        return (
            f"{self.action_kind} base T{self.base_tier}, escalated to "
            f"T{self.final_tier}{capped} by: {rules}."
        )


def compile_rules(policy: RiskPolicy | None = None) -> tuple[CompiledRule, ...]:
    """Bind each configured rule to its implementation, or refuse to start."""
    policy = policy or get_risk_policy()
    compiled: list[CompiledRule] = []
    for rule in policy.escalation_rules:
        impl = RULE_IMPLEMENTATIONS.get(rule.name)
        if impl is None:
            raise PolicyConfigurationError(
                f"escalation rule {rule.name!r} has no implementation in "
                "broker/policy.py; refusing to classify with a rule that cannot "
                "be evaluated"
            )
        predicate, pattern = impl
        match = pattern.search(rule.condition)
        if match is None:
            raise PolicyConfigurationError(
                f"escalation rule {rule.name!r} has condition {rule.condition!r}, "
                f"which does not match the expected form {pattern.pattern!r}; the "
                "threshold could not be read"
            )
        compiled.append(
            CompiledRule(
                name=rule.name,
                condition=rule.condition,
                threshold=float(match.group(1)),
                predicate=predicate,
            )
        )
    return tuple(compiled)


class TierClassifier:
    """Holds the compiled tier table. Constructed once, at broker start."""

    def __init__(self, policy: RiskPolicy | None = None) -> None:
        self.policy = policy or get_risk_policy()
        self.rules = compile_rules(self.policy)

    def classify(
        self,
        proposal: Proposal,
        subject_identity_confidence: float | None = None,
        now: datetime | None = None,
    ) -> TierDecision:
        """Base tier from the table, then escalation. Deterministic throughout.

        Raises `UnknownActionKindError` for an action with no row. An action with
        no tier has no governance, so it cannot be defaulted into one.
        """
        action_kind = proposal.action_kind

        if self.policy.is_hard_blocked(action_kind):
            # Reached before anything else, so no ordering of rules or payloads
            # can produce a path to a lower tier.
            return TierDecision(
                action_kind=action_kind,
                base_tier=MAX_TIER,
                final_tier=MAX_TIER,
                hard_blocked=True,
            )

        base_tier = self.policy.base_tier(action_kind)
        ctx = EscalationContext(
            proposal=proposal,
            subject_identity_confidence=subject_identity_confidence,
            now=now or utc_now(),
        )

        tier = base_tier
        applied: list[str] = []
        for rule in self.rules:
            if rule.fires(ctx):
                # Every configurable effect is `escalate_one_tier`. There is no
                # de-escalating effect to write, which is why this is `+= 1` and
                # not a lookup.
                tier += 1
                applied.append(f"{rule.name} ({rule.condition})")

        capped = tier > MAX_TIER
        tier = min(tier, MAX_TIER)

        assert tier >= base_tier, "escalation may never de-escalate"

        return TierDecision(
            action_kind=action_kind,
            base_tier=base_tier,
            final_tier=tier,
            applied_rules=tuple(applied),
            capped=capped,
        )

    def grace_hours(self, action_kind: str, default: int) -> int:
        return self.policy.grace_hours(action_kind, default)

    @property
    def action_plane_min_identity_confidence(self) -> float:
        return self.policy.action_plane_min_identity_confidence
