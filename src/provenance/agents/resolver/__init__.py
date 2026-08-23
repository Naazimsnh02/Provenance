"""Cross-source identity resolution. PRD §6.1.

`matching.py` is the deterministic stage -- blocking, exact-key matching and
Fellegi-Sunter scoring -- and is importable with no model dependency at all.
`llm.py` is the residual stage, behind a `ResolverLlm` protocol so tests never
need a live Gemini credential. `tools.py` is the agent's write surface
(`propose_merge`, `propose_split`, `propose_field_correction`,
`flag_contested`) plus its read tools. `agent.py` wires all three to the
broker.
"""

from provenance.agents.resolver.agent import DEVICE_SOURCES, FunnelStats, ResolverAgent
from provenance.agents.resolver.llm import (
    GeminiResolverLlm,
    PairContext,
    ResolverDecision,
    ResolverLlm,
)
from provenance.agents.resolver.matching import (
    CandidateBlock,
    MatchResult,
    SourceRecord,
    block_candidates,
    candidate_pairs,
    deterministic_match,
    score_pair,
)
from provenance.agents.resolver.tools import ResolverTools

__all__ = [
    "DEVICE_SOURCES",
    "CandidateBlock",
    "FunnelStats",
    "GeminiResolverLlm",
    "MatchResult",
    "PairContext",
    "ResolverAgent",
    "ResolverDecision",
    "ResolverLlm",
    "ResolverTools",
    "SourceRecord",
    "block_candidates",
    "candidate_pairs",
    "deterministic_match",
    "score_pair",
]
