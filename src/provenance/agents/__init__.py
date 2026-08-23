"""The agent fleet. PRD §6."""

from provenance.agents.base import AgentScopeError, BaseAgent, Trigger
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
    "AgentScopeError",
    "BaseAgent",
    "Trigger",
    "UnknownAgentError",
    "get_agent",
    "registry_entries",
]
