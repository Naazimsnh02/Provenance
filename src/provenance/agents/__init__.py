"""The agent fleet. PRD §6."""

from provenance.agents.registry import (
    FLEET,
    AgentDescriptor,
    UnknownAgentError,
    get_agent,
    registry_entries,
)

__all__ = [
    "FLEET",
    "AgentDescriptor",
    "UnknownAgentError",
    "get_agent",
    "registry_entries",
]
