"""The Normalizer agent. PRD §6.2.

`run()` does three things, in order, for one batch of raw installs:

1. **Exact alias.** Byte-for-byte against `SoftwareTitle.aliases`. Confidence
   1.0, no model call.
2. **Normalized string.** Lowercase / strip version+arch+locale / collapse
   whitespace, on both sides. Confidence 1.0, no model call.
3. **LLM residual.** Only what neither deterministic stage settles -- the
   genuine long tail PRD §6.2 budgets at ~15% of the seeded titles -- reaches
   the model, which names a publisher/product/edition, decides whether the
   title is commercial, and is required to flag (not silently assert) any
   answer it is not confident in.

Every mapping, however it was reached, is emitted through `self.emit()` as one
`software.normalize.map` proposal -- the deterministic stages never write to
`raw_installs` directly, so a bug in blocking-fast-path logic shows up as a
refused/failed proposal, not a silent corruption.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from provenance.agents.base import BaseAgent, Trigger
from provenance.agents.normalizer.llm import (
    GeminiNormalizerLlm,
    InstallContext,
    NormalizerLlm,
)
from provenance.agents.normalizer.rules import exact_alias_match, normalized_match
from provenance.agents.normalizer.tools import NormalizerTools
from provenance.config import Settings, get_settings
from provenance.models.proposals import Evidence, Proposal
from provenance.models.software import RawInstall, SoftwareTitle
from provenance.store import Stores

#: How many existing titles to hand the model as candidates -- a small,
#: relevant slice (matched loosely on the raw publisher field when present)
#: rather than the whole catalogue, so the prompt stays bounded regardless of
#: how large the software estate grows.
_CANDIDATE_LIMIT = 15


@dataclass
class FunnelStats:
    """Mirrors `resolver.agent.FunnelStats` for the same demo-beat reason:
    candidates -> exact -> normalized -> residual -> review-flagged."""

    total: int = 0
    exact_alias_matches: int = 0
    normalized_matches: int = 0
    llm_calls: int = 0
    llm_non_commercial: int = 0
    llm_timeouts: int = 0
    review_flagged: int = 0
    proposals_emitted: int = 0

    @property
    def llm_residual_ratio(self) -> float:
        return self.llm_calls / self.total if self.total else 0.0


class NormalizerAgent(BaseAgent):
    agent_id = "normalizer"

    def __init__(
        self,
        stores: Stores,
        broker,
        llm: NormalizerLlm | None = None,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(stores, broker)
        self._settings = settings or get_settings()
        self._llm = llm or GeminiNormalizerLlm(self._settings)
        self._tools = NormalizerTools(
            stores=stores,
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            emit=self.emit,
        )
        self.last_run_stats: FunnelStats | None = None
        # Bounds how many residual installs are in flight against Gemini at
        # once. Only the model call in `_resolve_via_llm` waits on this --
        # the deterministic stages never touch it, so they aren't slowed down
        # queuing behind a limit that exists for the model call alone.
        self._llm_semaphore = asyncio.Semaphore(self._settings.normalizer_llm_concurrency)

    # ------------------------------------------------------------------ run

    async def run(self, trigger: Trigger) -> list[Proposal]:
        installs = await self._load_installs(trigger)
        titles = await self.stores.titles.all()
        titles.sort(key=lambda t: t.title_id)  # stable order for deterministic ties

        stats = FunnelStats(total=len(installs))
        # Run every install concurrently rather than one `await` at a time --
        # sequentially, a few hundred unrecognized installs each taking
        # several seconds against Gemini turns one run into many minutes,
        # which is what reads as "hanging" from the console. `gather`
        # preserves result order to match `installs`, so proposal order and
        # the stable title-tie-break above are unaffected; `_llm_semaphore`
        # caps how many of these are actually hitting the model at once.
        results = await asyncio.gather(
            *(self._resolve_one(install, titles, stats) for install in installs)
        )

        proposals = [p for p in results if p is not None]
        for proposal in proposals:
            if proposal.confidence < self._settings.normalizer_min_confidence:
                stats.review_flagged += 1

        stats.proposals_emitted = len(proposals)
        self.last_run_stats = stats
        return proposals

    # ------------------------------------------------------------- loading

    async def _load_installs(self, trigger: Trigger) -> list[RawInstall]:
        """Tests and a Pub/Sub delta hand a specific batch in
        `trigger.payload["installs"]`; a nightly backlog sweep pulls every
        `unrecognized` install."""
        given = trigger.payload.get("installs")
        if given is not None:
            return list(given)
        return await self.stores.raw_installs.unrecognized()

    # --------------------------------------------------------------- stages

    async def _resolve_one(
        self, install: RawInstall, titles: list[SoftwareTitle], stats: FunnelStats
    ) -> Proposal | None:
        exact = exact_alias_match(install.raw_name, titles)
        if exact is not None:
            stats.exact_alias_matches += 1
            return await self._tools.propose_mapping(
                install.raw_install_id,
                exact.title_id,
                None,
                rationale=(
                    f"raw_name={install.raw_name!r} is an exact alias of "
                    f"{exact.publisher} {exact.product}."
                ),
                evidence=[
                    Evidence(
                        kind="fact",
                        ref=f"raw_install:{install.raw_install_id}",
                        summary=f"raw_name {install.raw_name!r} exactly matches a known alias",
                    )
                ],
                confidence=1.0,
            )

        normalized = normalized_match(install.raw_name, titles)
        if normalized is not None:
            stats.normalized_matches += 1
            return await self._tools.propose_mapping(
                install.raw_install_id,
                normalized.title_id,
                None,
                rationale=(
                    f"raw_name={install.raw_name!r} normalizes to the same string as an "
                    f"alias of {normalized.publisher} {normalized.product} after stripping "
                    "version/architecture/locale markers."
                ),
                evidence=[
                    Evidence(
                        kind="computation",
                        ref="normalizer.normalized_match",
                        summary=f"raw_name {install.raw_name!r} normalizes to a known alias",
                    )
                ],
                confidence=1.0,
            )

        stats.llm_calls += 1
        return await self._resolve_via_llm(install, titles, stats)

    # ---------------------------------------------------------------- LLM

    async def _resolve_via_llm(
        self, install: RawInstall, titles: list[SoftwareTitle], stats: FunnelStats
    ) -> Proposal | None:
        candidates = await self._tools.search_titles(
            install.raw_publisher or install.raw_name.split()[0], limit=_CANDIDATE_LIMIT
        )
        ctx = InstallContext(
            install=install, candidate_titles=candidates or titles[:_CANDIDATE_LIMIT]
        )
        async with self._llm_semaphore:
            try:
                decision = await self._llm.decide(ctx)
            except TimeoutError:
                # Left unresolved rather than raised: one stuck Vertex call
                # must not fail every other install in the same run, and
                # `raw_installs.unrecognized()` will hand this one back to a
                # future run since its status was never touched.
                stats.llm_timeouts += 1
                return None

        evidence = [
            Evidence(kind="computation", ref="normalizer_llm", summary=item)
            for item in decision.cited_evidence
        ]
        if not evidence:
            evidence.append(
                Evidence(kind="computation", ref="normalizer_llm", summary=decision.rationale)
            )

        if decision.action == "NON_COMMERCIAL":
            stats.llm_non_commercial += 1
            return await self._tools.mark_non_commercial(
                install.raw_install_id,
                decision.rationale,
                publisher=decision.publisher,
                product=decision.product,
            )

        if decision.action == "MAP_EXISTING":
            if not decision.existing_title_id:
                # A correct answer expressed inconsistently -- treat like a
                # low-confidence new title rather than dropping it silently.
                decision = decision.model_copy(update={"action": "NEW_TITLE"})
            else:
                return await self._tools.propose_mapping(
                    install.raw_install_id,
                    decision.existing_title_id,
                    None,
                    decision.rationale,
                    evidence,
                    decision.confidence,
                )

        # NEW_TITLE
        new_title = SoftwareTitle(
            publisher=decision.publisher or install.raw_publisher or "Unknown",
            product=decision.product or install.raw_name,
            edition=decision.edition,
            version_family=decision.version_family,
            is_commercial=True,
            aliases=[install.raw_name],
            mapping_confidence=decision.confidence,
        )
        return await self._tools.propose_mapping(
            install.raw_install_id,
            None,
            new_title,
            decision.rationale,
            evidence,
            decision.confidence,
        )


__all__ = ["FunnelStats", "NormalizerAgent"]
