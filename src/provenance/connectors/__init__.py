"""Phase 2 source connectors. PRD §8.

See `base.py` for the contract and why it has two layers: `SourceConnector`
(PRD §8's literal `fetch`/`to_facts` protocol) plus the narrower shape each
connector actually feeds into the Resolver (`to_device_record`) or the
Normalizer (`to_raw_installs`).
"""

from __future__ import annotations

from provenance.connectors.base import IngestStats, RetryPolicy, SourceConnector, ingest

__all__ = ["IngestStats", "RetryPolicy", "SourceConnector", "ingest"]
