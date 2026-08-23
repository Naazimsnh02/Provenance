"""Publish the agent registry: `python -m provenance.gateway.publish`.

The API publishes on startup too. This exists for the case where you want the
registry in Firestore *before* the service is up -- seeding a fresh project,
or refreshing after an agent's declared scope changed -- without booting the
whole app to get a side effect.

Prints what it published, including which agents are stubs, because a silent
success here is indistinguishable from a silent no-op.
"""

from __future__ import annotations

import asyncio
import sys

from provenance.agents.registry import registry_entries
from provenance.config import get_settings
from provenance.store import Stores


async def main() -> int:
    settings = get_settings()
    stores = Stores.build(settings)
    try:
        entries = registry_entries()
        for entry in entries:
            await stores.registry.put(entry)

        built = [e["agent_id"] for e in entries if e["build_state"] == "built"]
        stubs = [e["agent_id"] for e in entries if e["build_state"] == "stub"]
        print(f"published {len(entries)} agents to agent_registry/")
        print(f"  built ({len(built)}): {', '.join(built)}")
        print(f"  stub  ({len(stubs)}): {', '.join(stubs)}")
        return 0
    finally:
        await stores.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
