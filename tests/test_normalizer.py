"""Normalizer acceptance criteria. PRD §6.2, plan §1E.

`rules.py` is tested directly with no store. The full-agent tests exercise
`NormalizerAgent.run()` against the in-memory backend with `live_broker`
(DRY_RUN=false) so the resulting `RawInstall`/`SoftwareTitle` documents can be
asserted on. The LLM residual stage is exercised through a fake
`NormalizerLlm` -- no test in this file makes a network call.
"""

from __future__ import annotations

import pytest

from provenance.agents.base import Trigger
from provenance.agents.normalizer.agent import NormalizerAgent
from provenance.agents.normalizer.llm import InstallContext, NormalizerDecision
from provenance.agents.normalizer.rules import exact_alias_match, normalize_string, normalized_match
from provenance.ids import utc_now
from provenance.models.software import RawInstall, SoftwareTitle

NOW = utc_now()

OFFICE = SoftwareTitle(
    title_id="ttl_office",
    publisher="Microsoft",
    product="Office",
    edition="365 E3",
    is_commercial=True,
    aliases=["Microsoft Office 365 E3", "Office 365 E3"],
)
DOTNET = SoftwareTitle(
    title_id="ttl_dotnet",
    publisher="Microsoft",
    product=".NET Runtime",
    is_commercial=False,
    aliases=["Microsoft .NET Runtime", ".NET Runtime"],
)
TITLES = [OFFICE, DOTNET]


def install(raw_name: str, raw_publisher: str | None = None, raw_id: str = "rin_1") -> RawInstall:
    return RawInstall(
        raw_install_id=raw_id,
        device_source_id="dev_1",
        source="intune",
        raw_name=raw_name,
        raw_publisher=raw_publisher,
        observed_at=NOW,
    )


# --------------------------------------------------------------------------- #
# Deterministic stage -- no store, no broker
# --------------------------------------------------------------------------- #


def test_exact_alias_match_bypasses_the_model():
    match = exact_alias_match("Office 365 E3", TITLES)
    assert match is not None
    assert match.title_id == "ttl_office"


def test_no_alias_hit_returns_none():
    assert exact_alias_match("Totally Unknown App 9", TITLES) is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("microsoft office 365 e3 x64 en-us", "microsoft office e3"),
        ("Adobe Acrobat Pro DC 24.001.20629", "adobe acrobat pro dc"),
        ("Realtek Audio Driver 6.0.9200.1", "realtek audio driver"),
    ],
)
def test_normalize_string_strips_version_arch_and_locale(raw: str, expected: str):
    assert normalize_string(raw) == expected


def test_normalized_match_hits_after_stripping_architecture_and_locale():
    match = normalized_match("Microsoft Office 365 E3 x64 en-US", TITLES)
    assert match is not None
    assert match.title_id == "ttl_office"


def test_normalized_match_none_when_nothing_survives_normalization():
    assert normalized_match("   ", TITLES) is None


# --------------------------------------------------------------------------- #
# Full agent -- live broker, fake LLM for the residual
# --------------------------------------------------------------------------- #


class FakeLlm:
    def __init__(self, decision: NormalizerDecision) -> None:
        self.decision = decision
        self.calls: list[InstallContext] = []

    async def decide(self, ctx: InstallContext) -> NormalizerDecision:
        self.calls.append(ctx)
        return self.decision


async def _seed_titles(stores) -> None:
    for t in TITLES:
        await stores.titles.put(t)


async def _run(agent: NormalizerAgent, installs: list[RawInstall]):
    return await agent.run(Trigger(kind="manual", payload={"installs": installs}))


async def test_exact_alias_install_maps_without_reaching_the_model(stores, live_broker):
    await _seed_titles(stores)
    rin = install("Office 365 E3", raw_id="rin_exact")
    await stores.raw_installs.put(rin)
    llm = FakeLlm(NormalizerDecision(action="NON_COMMERCIAL", confidence=0.9, rationale="unused"))
    agent = NormalizerAgent(stores, live_broker, llm=llm)

    proposals = await _run(agent, [rin])

    assert len(proposals) == 1
    assert proposals[0].action_kind == "software.normalize.map"
    assert not llm.calls, "exact alias match must never reach the model"

    updated = await stores.raw_installs.get("rin_exact")
    assert updated.normalized_title_id == "ttl_office"
    assert updated.normalization_status == "normalized"


async def test_normalized_string_install_maps_without_reaching_the_model(stores, live_broker):
    await _seed_titles(stores)
    rin = install("MICROSOFT OFFICE 365 E3 X64 EN-US", raw_id="rin_norm")
    await stores.raw_installs.put(rin)
    llm = FakeLlm(NormalizerDecision(action="NON_COMMERCIAL", confidence=0.9, rationale="unused"))
    agent = NormalizerAgent(stores, live_broker, llm=llm)

    proposals = await _run(agent, [rin])

    assert len(proposals) == 1
    assert not llm.calls
    updated = await stores.raw_installs.get("rin_norm")
    assert updated.normalized_title_id == "ttl_office"


async def test_long_tail_install_reaches_the_model_and_creates_a_new_title(stores, live_broker):
    await _seed_titles(stores)
    rin = install("Kingsoft WPS Office 2024", raw_publisher="Kingsoft", raw_id="rin_tail")
    await stores.raw_installs.put(rin)
    llm = FakeLlm(
        NormalizerDecision(
            action="NEW_TITLE",
            confidence=0.85,
            rationale="Kingsoft WPS Office is a commercial office suite.",
            cited_evidence=["publisher token 'Kingsoft'", "product token 'WPS Office'"],
            publisher="Kingsoft",
            product="WPS Office",
            edition="2024",
        )
    )
    agent = NormalizerAgent(stores, live_broker, llm=llm)

    proposals = await _run(agent, [rin])

    assert len(llm.calls) == 1
    assert len(proposals) == 1
    updated = await stores.raw_installs.get("rin_tail")
    assert updated.normalization_status == "normalized"
    new_title = await stores.titles.get(updated.normalized_title_id)
    assert new_title is not None
    assert new_title.publisher == "Kingsoft"
    assert new_title.is_commercial is True


async def test_low_confidence_mapping_is_flagged_for_review_not_asserted_silently(
    stores, live_broker
):
    await _seed_titles(stores)
    rin = install("Some Obscure Regional Tool 3", raw_id="rin_low")
    await stores.raw_installs.put(rin)
    llm = FakeLlm(
        NormalizerDecision(
            action="NEW_TITLE",
            confidence=0.4,  # below NORMALIZER_MIN_CONFIDENCE (0.75)
            rationale="Best guess only; unfamiliar vendor token.",
            publisher="Unknown Co",
            product="Obscure Regional Tool",
        )
    )
    agent = NormalizerAgent(stores, live_broker, llm=llm)

    proposals = await _run(agent, [rin])

    assert len(proposals) == 1
    updated = await stores.raw_installs.get("rin_low")
    # never asserted as `normalized` below the confidence floor
    assert updated.normalization_status == "partial"


async def test_non_commercial_install_excluded_from_entitlement_scope(stores, live_broker):
    await _seed_titles(stores)
    rin = install("Intel Graphics Driver 31.0.101", raw_publisher="Intel", raw_id="rin_driver")
    await stores.raw_installs.put(rin)
    llm = FakeLlm(
        NormalizerDecision(
            action="NON_COMMERCIAL",
            confidence=0.95,
            rationale="Device driver, not licensable software.",
            publisher="Intel",
            product="Graphics Driver",
        )
    )
    agent = NormalizerAgent(stores, live_broker, llm=llm)

    proposals = await _run(agent, [rin])

    assert len(proposals) == 1
    updated = await stores.raw_installs.get("rin_driver")
    new_title = await stores.titles.get(updated.normalized_title_id)
    assert new_title.is_commercial is False


async def test_every_mapping_names_evidence_from_the_raw_string(stores, live_broker):
    await _seed_titles(stores)
    rin = install("Office 365 E3", raw_id="rin_evidence")
    await stores.raw_installs.put(rin)
    agent = NormalizerAgent(
        stores, live_broker,
        llm=FakeLlm(NormalizerDecision(action="NON_COMMERCIAL", confidence=0.9, rationale="x")),
    )

    proposals = await _run(agent, [rin])

    assert proposals[0].evidence
    assert any(
        "Office 365 E3" in e.summary or "raw_name" in e.summary for e in proposals[0].evidence
    )
