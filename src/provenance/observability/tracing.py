"""One OpenTelemetry span per proposal.

The reasoning chain is the audit deliverable, not debug telemetry — so the trace
id goes onto the ledger entry, where it survives log retention and can be joined
back to Cloud Trace months later.

Works with or without an SDK configured. With no exporter installed the OTel API
hands back a non-recording span whose trace id is all zeros; rather than write a
useless id to the ledger, this module falls back to a ULID. Either way every
proposal gets a correlatable identifier.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from opentelemetry import trace

from provenance.ids import new_id

TRACER_NAME = "provenance.broker"
_INVALID_TRACE_ID = 0

tracer = trace.get_tracer(TRACER_NAME)


@dataclass
class ProposalSpan:
    """Handle for the span covering one proposal's whole broker journey."""

    trace_id: str
    span: trace.Span

    def set(self, key: str, value: object) -> None:
        if value is None:
            return
        self.span.set_attribute(f"provenance.{key}", value)  # type: ignore[arg-type]

    def event(self, name: str, **attributes: object) -> None:
        self.span.add_event(name, {f"provenance.{k}": v for k, v in attributes.items()})  # type: ignore[arg-type]


@contextmanager
def proposal_span(
    proposal_id: str, agent_id: str, action_kind: str
) -> Iterator[ProposalSpan]:
    """Open the span for one proposal. Never raises on a telemetry failure —
    losing a trace must not lose the action."""
    with tracer.start_as_current_span("proposal.submit") as span:
        context = span.get_span_context()
        trace_id = (
            format(context.trace_id, "032x")
            if context.trace_id != _INVALID_TRACE_ID
            else new_id("trc")
        )
        handle = ProposalSpan(trace_id=trace_id, span=span)
        handle.set("proposal_id", proposal_id)
        handle.set("agent_id", agent_id)
        handle.set("action_kind", action_kind)
        handle.set("trace_id", trace_id)
        yield handle
