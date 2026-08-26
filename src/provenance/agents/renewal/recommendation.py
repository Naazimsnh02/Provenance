"""Renewal's one deterministic function. PRD §6.6.

Pure: no store, no broker, no LLM -- the same split `steward/dormancy.py`
and `position/metrics.py` use. `RenewalTools`/`RenewalAgent` do the
fetching; this module only reasons over a `Contract`, the `ElpPosition`s
Position already computed, and a `UtilisationSummary` Renewal built from
seat data, all already in hand.

Threshold choices (documented here because nothing else documents them):

- `LOW_UTILISATION_RATIO = 0.5` -- fewer than half the entitled seats are
  active. Reclaiming the gap is a defensible recommendation; below this the
  contract is materially over-provisioned.
- `HIGH_UTILISATION_RATIO = 0.95` -- seats are nearly exhausted. Renewing
  as-is risks running out mid-term, so Renewal recommends buying headroom
  ahead of the renewal rather than after a shortfall.
- `MATERIAL_SHORTFALL_RATIO = 0.25` -- an ELP shows the estate consuming
  more than a quarter of its entitled quantity beyond what is licensed.
  That is a compliance exposure worth a vendor conversation
  (`renegotiate`), not just a bigger order (`increase_seats`).

Priority when more than one signal fires in the same pass: a real
compliance shortfall (negative ELP position) outranks a utilisation-based
seat-count adjustment, because under-licensing carries audit risk that
low utilisation does not. Low utilisation is checked first only because it
is mutually exclusive with a shortfall in practice (an over-consumed title
is not simultaneously under-utilised) -- the two are not expected to
compete in the same call, but the ordering below is explicit so a future
reader does not have to infer it.
"""

from __future__ import annotations

from provenance.models.contracts import Contract
from provenance.models.entitlements import EffectiveLicensePosition
from provenance.models.renewal import Recommendation, UtilisationSummary

LOW_UTILISATION_RATIO = 0.5
HIGH_UTILISATION_RATIO = 0.95
MATERIAL_SHORTFALL_RATIO = 0.25


def renewal_recommendation(
    contract: Contract, elps: list[EffectiveLicensePosition], utilisation: UtilisationSummary
) -> Recommendation:
    ratio = utilisation.utilisation_ratio

    if utilisation.seats_entitled > 0 and ratio < LOW_UTILISATION_RATIO:
        savings = contract.annual_value_usd * (1 - ratio)
        return Recommendation(
            contract_id=contract.contract_id,
            outcome="reduce_seats",
            delta_usd=-round(savings, 2),
            rationale=(
                f"utilisation ratio {ratio:.2f} ({utilisation.seats_active}/"
                f"{utilisation.seats_entitled} seats active) is below the "
                f"{LOW_UTILISATION_RATIO:.0%} floor; reducing entitled seats to match actual "
                f"usage saves an estimated ${savings:,.2f}/yr"
            ),
        )

    shortfall_elp = min(
        (e for e in elps if e.position < 0), key=lambda e: e.position, default=None
    )
    if shortfall_elp is not None:
        shortfall = abs(shortfall_elp.position)
        entitled = shortfall_elp.entitled_quantity
        shortfall_ratio = shortfall / entitled if entitled > 0 else 1.0
        per_unit = (
            contract.annual_value_usd / entitled if entitled > 0 else contract.annual_value_usd
        )
        delta = round(per_unit * shortfall, 2)
        outcome = "renegotiate" if shortfall_ratio > MATERIAL_SHORTFALL_RATIO else "increase_seats"
        verdict = (
            "material enough to renegotiate terms"
            if outcome == "renegotiate"
            else "covered by adding seats"
        )
        return Recommendation(
            contract_id=contract.contract_id,
            outcome=outcome,
            delta_usd=delta,
            rationale=(
                f"{shortfall_elp.publisher}/{shortfall_elp.title_id} shows a shortfall of "
                f"{shortfall:.1f} against {entitled:.1f} entitled ({shortfall_ratio:.0%} over) "
                f"-- {verdict}, estimated ${delta:,.2f}/yr"
            ),
        )

    if utilisation.seats_entitled > 0 and ratio > HIGH_UTILISATION_RATIO:
        additional_seats = max(1, round(0.1 * utilisation.seats_entitled))
        per_seat = contract.annual_value_usd / utilisation.seats_entitled
        delta = round(per_seat * additional_seats, 2)
        return Recommendation(
            contract_id=contract.contract_id,
            outcome="increase_seats",
            delta_usd=delta,
            rationale=(
                f"utilisation ratio {ratio:.2f} ({utilisation.seats_active}/"
                f"{utilisation.seats_entitled} seats active) exceeds the "
                f"{HIGH_UTILISATION_RATIO:.0%} ceiling; adding {additional_seats} seat(s) ahead "
                f"of renewal avoids a mid-term shortfall, estimated ${delta:,.2f}/yr"
            ),
        )

    return Recommendation(
        contract_id=contract.contract_id,
        outcome="renew_as_is",
        delta_usd=0.0,
        rationale=(
            f"utilisation ratio {ratio:.2f} ({utilisation.seats_active}/"
            f"{utilisation.seats_entitled} seats active) is within the normal "
            f"{LOW_UTILISATION_RATIO:.0%}-{HIGH_UTILISATION_RATIO:.0%} band and no ELP shows a "
            "shortfall; no change is recommended"
        ),
    )


__all__ = [
    "HIGH_UTILISATION_RATIO",
    "LOW_UTILISATION_RATIO",
    "MATERIAL_SHORTFALL_RATIO",
    "renewal_recommendation",
]
