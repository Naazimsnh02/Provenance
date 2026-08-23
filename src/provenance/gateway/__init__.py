"""GEAP boundaries as code: Agent Gateway, Agent Identity, Model Armor.

The hackathon track scores boundaries that exist in the codebase, not on a
slide, so these are configured for real even though Phase 1 runs against a
synthetic estate. `gateway.py` is the only path from an agent to anything else;
`identity.py` confines each agent's writes to its registry-declared scope;
`model_armor.py` screens untrusted content and nothing else.

Agent Registry lives in `agents/registry.py` (it is the broker's authority, not
a gateway concern) and is *published* from here via
`AgentGateway.publish_registry`. Agent Observability lives in
`observability/tracing.py`.
"""

from __future__ import annotations

from provenance.gateway.gateway import (
    EMPTY_EVIDENCE_HASH,
    AgentGateway,
    ContentBlockedError,
)
from provenance.gateway.identity import (
    ScopedBackend,
    ScopeViolation,
    collection_pattern,
    scoped_stores,
)
from provenance.gateway.model_armor import (
    TRUSTED_TRANSPORTS,
    UNTRUSTED_SOURCES,
    ContentSource,
    HeuristicScreener,
    ModelArmorScreener,
    Screener,
    ScreeningVerdict,
    TrustedTransportError,
    build_screener,
)

__all__ = [
    "EMPTY_EVIDENCE_HASH",
    "TRUSTED_TRANSPORTS",
    "UNTRUSTED_SOURCES",
    "AgentGateway",
    "ContentBlockedError",
    "ContentSource",
    "HeuristicScreener",
    "ModelArmorScreener",
    "ScopeViolation",
    "ScopedBackend",
    "Screener",
    "ScreeningVerdict",
    "TrustedTransportError",
    "build_screener",
    "collection_pattern",
    "scoped_stores",
]
