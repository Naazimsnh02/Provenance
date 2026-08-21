"""OpenTelemetry wiring. One span per proposal; the trace id lands on the ledger."""

from provenance.observability.tracing import ProposalSpan, proposal_span

__all__ = ["ProposalSpan", "proposal_span"]
