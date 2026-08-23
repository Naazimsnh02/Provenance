"""The LLM residual stage. PRD §6.1.

Only pairs in the `0.45 <= score < 0.92` band ever reach this module -- the
deterministic stage in `matching.py` settles everything else without a model
call, which is what keeps the fleet inside the NFR §14 cost budget (at most
15% of blocked pairs).

**Design note on "tools".** The PRD lists `propose_merge`, `propose_split`,
`propose_field_correction` and `flag_contested` as tools exposed to the model,
alongside read tools (`get_asset_facts`, `get_source_record`,
`get_lifecycle_history`, `search_similar_assets`). This module asks the model
for one **structured decision** (`ResolverDecision`) instead of wiring a live
multi-turn function-calling loop: the input PRD §6.1 specifies -- both full
records, all facts for both subjects, lifecycle history, related ticket text
-- is gathered up front by `agent.py` (using exactly those read tools, as
plain async store calls) and handed to the model in one turn; the model's
answer is then dispatched to the matching write tool in `tools.py`. This is
the same reasoning contract the PRD describes (mundane-explanation-first,
cite evidence, contested is a correct answer) with a response shape that is
trivially unit-testable via `ResolverLlm` without a live API key, and without
the extra failure surface of an interactive tool-calling loop for a
single-decision task.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from provenance.agents.resolver.matching import SourceRecord
from provenance.agents.resolver.prompts import SYSTEM_PROMPT, format_pair_prompt
from provenance.config import Settings, get_settings
from provenance.models.facts import ProvenancedFact
from provenance.models.ledger import LedgerEntry

ResolverAction = Literal["MERGE", "SPLIT", "FIELD_CORRECTION", "CONTESTED"]


class ResolverDecision(BaseModel):
    """The model's answer for one contested pair. Used as `response_schema`
    for structured output, and as the return type of every `ResolverLlm`."""

    action: ResolverAction
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    cited_evidence: list[str] = Field(default_factory=list)
    """Specific field/value pairs the model cited, e.g. 'serial_number=SN123'."""
    correction_attribute: str | None = None
    """Set only when action == FIELD_CORRECTION."""
    correction_value: str | None = None


@dataclass(frozen=True)
class PairContext:
    """Everything PRD §6.1 says the model's input must contain."""

    record_a: SourceRecord
    record_b: SourceRecord
    facts_a: list[ProvenancedFact]
    facts_b: list[ProvenancedFact]
    lifecycle: list[LedgerEntry]
    related_ticket_text: str | None = None


def _record_json(r: SourceRecord) -> str:
    return json.dumps(
        {
            "source": str(r.source),
            "record_id": r.record_id,
            "hostname": r.hostname,
            "serial_number": r.serial_number,
            "hardware_uuid": r.hardware_uuid,
            "mac_addresses": list(r.mac_addresses),
            "manufacturer": r.manufacturer,
            "model": r.model,
            "assigned_user_email": r.assigned_user_email,
            "cost_center": r.cost_center,
            "asset_tag": r.asset_tag,
            "purchase_date": r.purchase_date.isoformat() if r.purchase_date else None,
            "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None,
        },
        sort_keys=True,
    )


def _facts_json(facts: list[ProvenancedFact]) -> str:
    return json.dumps(
        [{"attribute": f.attribute, "value": f.value, "source": str(f.source)} for f in facts],
        sort_keys=True,
        default=str,
    )


def _lifecycle_json(entries: list[LedgerEntry]) -> str:
    return json.dumps(
        [
            {"outcome": e.outcome, "action_kind": e.action_kind, "ts": e.ts.isoformat()}
            for e in entries
        ],
        sort_keys=True,
    )


def build_prompt(ctx: PairContext) -> str:
    return format_pair_prompt(
        record_a_json=_record_json(ctx.record_a),
        record_b_json=_record_json(ctx.record_b),
        facts_a_json=_facts_json(ctx.facts_a),
        facts_b_json=_facts_json(ctx.facts_b),
        lifecycle_json=_lifecycle_json(ctx.lifecycle),
        related_ticket_text=ctx.related_ticket_text,
    )


class ResolverLlm(Protocol):
    async def decide(self, ctx: PairContext) -> ResolverDecision: ...


class GeminiResolverLlm:
    """The real implementation, over `google.genai`.

    Flash for the ordinary residual, Pro reserved for contested calls only
    (PRD §13/§16): a first pass runs on `gemini_model`; if it comes back
    CONTESTED, one escalated pass runs on `gemini_model_escalated` before the
    result is accepted, since a contested-by-Flash pair is exactly the kind of
    case worth spending the more expensive model on before giving up on it.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client = None  # constructed lazily; tests never touch this path

    def _client_or_build(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                vertexai=self._settings.google_genai_use_vertexai,
                project=self._settings.google_cloud_project or None,
                location=self._settings.google_cloud_location,
            )
        return self._client

    async def decide(self, ctx: PairContext) -> ResolverDecision:
        decision = await self._call(ctx, self._settings.gemini_model)
        if decision.action == "CONTESTED":
            decision = await self._call(ctx, self._settings.gemini_model_escalated)
        return decision

    async def _call(self, ctx: PairContext, model: str) -> ResolverDecision:
        from google.genai import types

        client = self._client_or_build()
        response = await client.aio.models.generate_content(
            model=model,
            contents=build_prompt(ctx),
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=ResolverDecision,
                temperature=0.0,
            ),
        )
        return ResolverDecision.model_validate_json(response.text)


__all__ = [
    "GeminiResolverLlm",
    "PairContext",
    "ResolverAction",
    "ResolverDecision",
    "ResolverLlm",
    "build_prompt",
]
