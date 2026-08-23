"""The Normalizer's tool surface. PRD §6.2.

`propose_mapping` is the one write tool that reaches the broker (the single
action kind `software.normalize.map`, T0). Creating a brand-new `SoftwareTitle`
when none of the catalogue fits is a direct repository write, not a governed
action -- exactly the same reasoning as the Resolver's asset materialization
step (see `agents/resolver/agent.py`'s module docstring): recording a new
software identity carries no risk to tier, only the mapping of an install onto
one does. `mark_non_commercial` is `propose_mapping` under the hood, aimed at
a title with `is_commercial=False`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from provenance.models.facts import SubjectType
from provenance.models.proposals import Evidence, Proposal
from provenance.models.software import SoftwareTitle
from provenance.store import Stores

EmitFn = Callable[[Proposal], Awaitable[Proposal]]


@dataclass
class NormalizerTools:
    stores: Stores
    agent_id: str
    agent_version: str
    emit: EmitFn

    # -- read tools -----------------------------------------------------------

    async def search_titles(self, query: str, limit: int = 10) -> list[SoftwareTitle]:
        q = query.strip().lower()
        if not q:
            return []
        titles = await self.stores.titles.all()
        matches = [
            t
            for t in titles
            if q in t.publisher.lower()
            or q in t.product.lower()
            or any(q in alias.lower() for alias in t.aliases)
        ]
        return matches[:limit]

    async def get_publisher_aliases(self, publisher: str) -> list[str]:
        titles = await self.stores.titles.query(filters=[("publisher", "==", publisher)])
        aliases: set[str] = set()
        for title in titles:
            aliases.update(title.aliases)
        return sorted(aliases)

    # -- write tools ------------------------------------------------------------

    async def propose_mapping(
        self,
        raw_install_id: str,
        title_id: str | None,
        new_title: SoftwareTitle | None,
        rationale: str,
        evidence: list[Evidence],
        confidence: float,
    ) -> Proposal:
        if title_id is None and new_title is None:
            raise ValueError("propose_mapping needs either an existing title_id or a new_title")

        if new_title is not None:
            # A new software identity, materialized directly -- see module
            # docstring. It is not itself the governed action.
            await self.stores.titles.put(new_title)
            title_id = new_title.title_id

        proposal = Proposal(
            agent_id=self.agent_id,
            agent_version=self.agent_version,
            action_kind="software.normalize.map",
            subject_type=SubjectType.SOFTWARE_TITLE,
            subject_ids=[raw_install_id],
            payload={"title_id": title_id},
            evidence=evidence,
            confidence=confidence,
            rationale=rationale,
        )
        return await self.emit(proposal)

    async def mark_non_commercial(
        self,
        raw_install_id: str,
        rationale: str,
        publisher: str | None = None,
        product: str | None = None,
    ) -> Proposal:
        """Map a raw install onto a new `is_commercial=False` title.

        OS components, drivers, runtimes and freeware get identified the same
        way commercial software does -- they simply never enter entitlement
        scope once mapped.
        """
        install = await self.stores.raw_installs.get(raw_install_id)
        if install is None:
            raise ValueError(f"unknown raw install {raw_install_id}")

        title = SoftwareTitle(
            publisher=publisher or install.raw_publisher or "Unknown",
            product=product or install.raw_name,
            is_commercial=False,
            aliases=[install.raw_name],
            mapping_rationale_id=None,
            mapping_confidence=1.0,
        )
        evidence = [
            Evidence(
                kind="fact",
                ref=f"raw_install:{raw_install_id}",
                summary=f"raw_name={install.raw_name!r} identified as non-commercial",
            )
        ]
        return await self.propose_mapping(
            raw_install_id, None, title, rationale, evidence, confidence=1.0
        )


__all__ = ["EmitFn", "NormalizerTools"]
