"""Deterministic identity resolution. PRD §6.1.

No model call anywhere in this module. Two stages:

1. `block_candidates()` groups raw per-source device records by a coarse key so
   the pairwise stage never has to compare all-against-all.
2. `deterministic_match()` and `score_pair()` decide, per candidate pair,
   whether the two records describe the same device -- confidently enough to
   skip inference, confidently *not* enough to bother with it, or genuinely
   contested. Only the contested middle band ever reaches the LLM (`agent.py`),
   which is the whole point of the NFR §14 cost budget: at most 15% of blocked
   pairs may reach the model.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import jellyfish

from provenance.ids import ensure_utc
from provenance.models.facts import SourceSystem

#: Fellegi-Sunter-style term weights. Sum to 1.0 so `score_pair` returns a
#: value directly comparable to the auto-merge / discard thresholds.
WEIGHT_SERIAL = 0.40
WEIGHT_HARDWARE_UUID = 0.25
WEIGHT_MAC_OVERLAP = 0.15
WEIGHT_HOSTNAME = 0.08
WEIGHT_ASSIGNED_USER = 0.07
WEIGHT_PURCHASE_PROXIMITY = 0.05

PURCHASE_PROXIMITY_WINDOW_DAYS = 30.0

#: A strong-key match that contradicts another strong key (matching
#: hardware_uuid but conflicting serial_number, say -- an RMA replacement or a
#: cloned VM) is never confidently discarded. It is floored into the residual
#: band regardless of the weighted total, because a contradiction between two
#: supposedly-authoritative identifiers is exactly the kind of case that needs
#: a reasoning pass, not a statistic.
CONTRADICTION_SCORE_FLOOR = 0.50


def _norm_mac(mac: str) -> str:
    return mac.replace(":", "").replace("-", "").replace(".", "").strip().upper()


@dataclass(frozen=True)
class SourceRecord:
    """One raw per-source device row, exactly as `source_records` stores it.

    Normalises field access over the untyped dict Firestore actually holds
    (`SourceRecordRepository` deliberately keeps the raw payload rather than
    forcing it through a strict model -- see its docstring) so the matching
    functions below never touch a raw dict.
    """

    source: SourceSystem
    record_id: str
    hostname: str | None = None
    serial_number: str | None = None
    hardware_uuid: str | None = None
    azure_ad_device_id: str | None = None
    mac_addresses: tuple[str, ...] = ()
    manufacturer: str | None = None
    model: str | None = None
    assigned_user_email: str | None = None
    cost_center: str | None = None
    asset_tag: str | None = None
    purchase_date: datetime | None = None
    last_seen_at: datetime | None = None

    @classmethod
    def from_payload(
        cls, source: SourceSystem, record_id: str, payload: dict[str, Any]
    ) -> SourceRecord:
        def _dt(value: Any) -> datetime | None:
            if not value:
                return None
            return ensure_utc(datetime.fromisoformat(value)) if isinstance(value, str) else value

        macs = payload.get("mac_addresses") or []
        return cls(
            source=source,
            record_id=record_id,
            hostname=payload.get("hostname"),
            serial_number=payload.get("serial_number"),
            hardware_uuid=payload.get("hardware_uuid"),
            azure_ad_device_id=payload.get("azure_ad_device_id"),
            mac_addresses=tuple(_norm_mac(m) for m in macs),
            manufacturer=payload.get("manufacturer"),
            model=payload.get("model"),
            assigned_user_email=payload.get("assigned_user_email"),
            cost_center=payload.get("cost_center"),
            asset_tag=payload.get("asset_tag"),
            purchase_date=_dt(payload.get("purchase_date")),
            last_seen_at=_dt(payload.get("last_seen_at")),
        )

    @property
    def key(self) -> tuple[SourceSystem, str]:
        return (self.source, self.record_id)


@dataclass(frozen=True)
class CandidateBlock:
    """Records that share one coarse blocking key."""

    blocking_key: str
    records: tuple[SourceRecord, ...]


#: Blocking keys, in the order PRD §6.1 specifies. A purchase-window bucket is
#: computed by floor-dividing days-since-epoch by the window, which is coarser
#: than the proximity score `score_pair` computes later but cheap to group by.
def block_candidates(records: list[SourceRecord]) -> list[CandidateBlock]:
    """Group by coarse key before pairwise comparison.

    A record can appear in more than one block (a serial match and a MAC
    match are not mutually exclusive); `candidate_pairs()` is what dedupes the
    resulting pairs before scoring.
    """
    by_serial: dict[str, list[SourceRecord]] = {}
    by_uuid: dict[str, list[SourceRecord]] = {}
    by_mac: dict[str, list[SourceRecord]] = {}
    by_purchase: dict[tuple[str, str, int], list[SourceRecord]] = {}

    for r in records:
        if r.serial_number:
            by_serial.setdefault(r.serial_number, []).append(r)
        if r.hardware_uuid:
            by_uuid.setdefault(r.hardware_uuid, []).append(r)
        for mac in r.mac_addresses:
            by_mac.setdefault(mac, []).append(r)
        if r.manufacturer and r.model and r.purchase_date:
            bucket = int(r.purchase_date.timestamp() // (PURCHASE_PROXIMITY_WINDOW_DAYS * 86_400))
            by_purchase.setdefault((r.manufacturer, r.model, bucket), []).append(r)

    blocks: list[CandidateBlock] = []
    for prefix, grouping in (
        ("serial", by_serial),
        ("hardware_uuid", by_uuid),
        ("mac", by_mac),
        ("manufacturer_model_purchase_window", by_purchase),
    ):
        for key, group in grouping.items():
            if len(group) >= 2:
                blocks.append(CandidateBlock(f"{prefix}:{key}", tuple(group)))
    return blocks


def candidate_pairs(blocks: list[CandidateBlock]) -> list[tuple[SourceRecord, SourceRecord]]:
    """Every distinct pair implied by the blocks, deduplicated.

    A pair that shares both a serial *and* a MAC address would otherwise be
    scored twice; `seen` collapses it to one comparison.
    """
    seen: set[frozenset[tuple[SourceSystem, str]]] = set()
    pairs: list[tuple[SourceRecord, SourceRecord]] = []
    for block in blocks:
        for a, b in itertools.combinations(block.records, 2):
            if a.key == b.key:
                continue
            pair_id = frozenset((a.key, b.key))
            if pair_id in seen:
                continue
            seen.add(pair_id)
            pairs.append((a, b))
    return pairs


@dataclass(frozen=True)
class MatchResult:
    is_match: bool
    confidence: float
    matched_keys: tuple[str, ...] = ()
    conflicting_keys: tuple[str, ...] = ()


def deterministic_match(a: SourceRecord, b: SourceRecord) -> MatchResult:
    """Exact-key match on serial_number, hardware_uuid or azureADDeviceId.

    A match on one strong key is confidence 1.0 -- *unless* another strong key
    both records report is present and disagrees. That distinction is what
    keeps an RMA replacement (new serial, same hardware_uuid, same asset tag)
    and a cloned VM (same hardware_uuid, distinct serial) out of a silent
    auto-merge: a contradiction between two identifiers that are each
    individually strong is not a case inference-free code should settle.
    """
    strong_keys = (
        ("serial_number", a.serial_number, b.serial_number),
        ("hardware_uuid", a.hardware_uuid, b.hardware_uuid),
        ("azure_ad_device_id", a.azure_ad_device_id, b.azure_ad_device_id),
    )
    matched: list[str] = []
    conflicting: list[str] = []
    for name, va, vb in strong_keys:
        if va and vb:
            (matched if va == vb else conflicting).append(name)

    if matched and not conflicting:
        return MatchResult(is_match=True, confidence=1.0, matched_keys=tuple(matched))
    return MatchResult(
        is_match=False,
        confidence=0.0,
        matched_keys=tuple(matched),
        conflicting_keys=tuple(conflicting),
    )


def score_pair(a: SourceRecord, b: SourceRecord) -> float:
    """Fellegi-Sunter style weighted score across six terms. Returns 0.0-1.0.

    Terms: serial (0.40), hardware_uuid (0.25), MAC overlap (0.15), hostname
    similarity via Jaro-Winkler (0.08), assigned-user match (0.07), purchase-
    date proximity (0.05). A field missing on either side contributes nothing
    -- absence is not evidence either way.
    """
    score = 0.0

    if a.serial_number and b.serial_number:
        score += WEIGHT_SERIAL if a.serial_number == b.serial_number else 0.0

    if a.hardware_uuid and b.hardware_uuid:
        score += WEIGHT_HARDWARE_UUID if a.hardware_uuid == b.hardware_uuid else 0.0

    if a.mac_addresses and b.mac_addresses:
        set_a, set_b = set(a.mac_addresses), set(b.mac_addresses)
        overlap = len(set_a & set_b) / len(set_a | set_b)
        score += WEIGHT_MAC_OVERLAP * overlap

    if a.hostname and b.hostname:
        score += WEIGHT_HOSTNAME * jellyfish.jaro_winkler_similarity(a.hostname, b.hostname)

    if a.assigned_user_email and b.assigned_user_email:
        if a.assigned_user_email.strip().lower() == b.assigned_user_email.strip().lower():
            score += WEIGHT_ASSIGNED_USER

    if a.purchase_date and b.purchase_date:
        delta_days = abs((a.purchase_date - b.purchase_date).days)
        proximity = max(0.0, 1.0 - delta_days / PURCHASE_PROXIMITY_WINDOW_DAYS)
        score += WEIGHT_PURCHASE_PROXIMITY * proximity

    det = deterministic_match(a, b)
    if det.matched_keys and det.conflicting_keys:
        score = max(score, CONTRADICTION_SCORE_FLOOR)

    return min(score, 1.0)


__all__ = [
    "CONTRADICTION_SCORE_FLOOR",
    "PURCHASE_PROXIMITY_WINDOW_DAYS",
    "CandidateBlock",
    "MatchResult",
    "SourceRecord",
    "block_candidates",
    "candidate_pairs",
    "deterministic_match",
    "score_pair",
]
