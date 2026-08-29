"""One-off backfill for the live Firestore project: writes `seats` and
`usage_signals`, which `seed.generate.generate()` gained (PRD §11) after the
initial `provenance-itam-0823` estate was seeded, so Steward has never had
data to scan there.

Does not touch any other collection. `generate_people()` is deterministic
(fixed RNG seed), so this reproduces the exact same `person_id`s already in
Firestore without re-writing `people` -- `generate_seats()` only needs the
in-memory list to pick its demonstrable cases in the same order.

Safe to re-run: `Repository.put` is an upsert keyed by `seat_id`/the
UsageSignal's own id, so a second run overwrites with identical data rather
than duplicating.
"""

from __future__ import annotations

import asyncio

from provenance.config import get_settings
from provenance.seed.generate import _gather_limited, generate_people, generate_seats
from provenance.store import Stores


async def main() -> None:
    settings = get_settings()
    stores = Stores.build(settings)
    try:
        people = generate_people()
        seats = generate_seats(people)

        await _gather_limited([stores.titles.put(t) for t in seats.extra_titles])
        await _gather_limited([stores.seats.put(s) for s in seats.seats])
        await _gather_limited([stores.usage_signals.put(s) for s in seats.signals])

        print(f"seats: {len(seats.seats)}")
        print(f"usage_signals: {len(seats.signals)}")
        print(f"extra_titles: {len(seats.extra_titles)}")
    finally:
        await stores.close()


if __name__ == "__main__":
    asyncio.run(main())
