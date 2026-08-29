"""The LLM residual stage. PRD §6.2.

Only raw installs that survive both deterministic stages in `rules.py` --
exact alias, then normalized-string -- ever reach this module. Same design
note as `agents/resolver/llm.py`: one structured decision per raw install
rather than a live multi-turn tool-calling loop, which keeps this trivially
unit-testable via the `NormalizerLlm` protocol without a live API key.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from provenance.agents.normalizer.prompts import SYSTEM_PROMPT, format_install_prompt
from provenance.config import Settings, get_settings
from provenance.models.software import RawInstall, SoftwareTitle

NormalizerAction = Literal["MAP_EXISTING", "NEW_TITLE", "NON_COMMERCIAL"]


class NormalizerDecision(BaseModel):
    """The model's answer for one raw install. Used as `response_schema` for
    structured output, and as the return type of every `NormalizerLlm`."""

    action: NormalizerAction
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    cited_evidence: list[str] = Field(default_factory=list)
    existing_title_id: str | None = None
    """Set only when action == MAP_EXISTING."""
    publisher: str | None = None
    product: str | None = None
    edition: str | None = None
    version_family: str | None = None


@dataclass(frozen=True)
class InstallContext:
    install: RawInstall
    candidate_titles: list[SoftwareTitle]


def _titles_json(titles: list[SoftwareTitle]) -> str:
    return json.dumps(
        [
            {
                "title_id": t.title_id,
                "publisher": t.publisher,
                "product": t.product,
                "edition": t.edition,
                "is_commercial": t.is_commercial,
            }
            for t in titles
        ],
        sort_keys=True,
    )


def build_prompt(ctx: InstallContext) -> str:
    return format_install_prompt(
        raw_name=ctx.install.raw_name,
        raw_publisher=ctx.install.raw_publisher,
        raw_version=ctx.install.raw_version,
        candidate_titles_json=_titles_json(ctx.candidate_titles),
    )


class NormalizerLlm(Protocol):
    async def decide(self, ctx: InstallContext) -> NormalizerDecision: ...


class GeminiNormalizerLlm:
    """The real implementation, over `google.genai`.

    Gemini Flash for volume (PRD §13/§16) -- the long tail is high-cardinality
    but low-stakes-per-item, so there is no escalated-model pass here the way
    Resolver escalates a CONTESTED pair; a low-confidence Normalizer answer is
    handled downstream by the review flag, not by spending more inference.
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

    async def decide(self, ctx: InstallContext) -> NormalizerDecision:
        from google.genai import types

        client = self._client_or_build()
        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self._settings.gemini_model,
                    contents=build_prompt(ctx),
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=NormalizerDecision,
                        temperature=0.0,
                    ),
                ),
                timeout=self._settings.normalizer_llm_timeout_seconds,
            )
        except TimeoutError as exc:
            raise TimeoutError(
                f"Gemini residual call for install {ctx.install.raw_install_id!r} exceeded "
                f"{self._settings.normalizer_llm_timeout_seconds}s"
            ) from exc
        return NormalizerDecision.model_validate_json(response.text)


__all__ = [
    "GeminiNormalizerLlm",
    "InstallContext",
    "NormalizerAction",
    "NormalizerDecision",
    "NormalizerLlm",
    "build_prompt",
]
