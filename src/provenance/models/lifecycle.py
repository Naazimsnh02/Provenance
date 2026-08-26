"""Role bundles for the joiner path. PRD §6.4.

A `RoleBundle` is a lookup result, not a persisted record -- `get_role_bundle`
is a RAG call over a policy corpus in the full PRD design; here it is a small
static table in `agents/lifecycle/tools.py`, so there is nothing here to
repository-back.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class RoleBundle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    department: str | None = None
    title_ids: list[str] = []
    hardware_sku: str | None = None
    notes: str | None = None


__all__ = ["RoleBundle"]
