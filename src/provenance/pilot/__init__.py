"""Phase 2 pilot tooling: measure before granting autonomy.

`precision.py` is the harness the Phase 2 exit criteria names directly:
"measured precision on a reviewed sample" before `RESOLVER_AUTO_MERGE_THRESHOLD`
or the recency half-life get tuned against real data, and before any tier
graduates in Phase 3.
"""

from __future__ import annotations
