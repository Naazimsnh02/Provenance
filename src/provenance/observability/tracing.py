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

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from opentelemetry import trace

from provenance.ids import new_id

logger = logging.getLogger(__name__)

TRACER_NAME = "provenance.broker"
_INVALID_TRACE_ID = 0

tracer = trace.get_tracer(TRACER_NAME)

_configured = False


def configure_tracing(project_id: str = "", service_name: str = "provenance") -> bool:
    """Install a Cloud Trace exporter, so ledger trace ids are real trace ids.

    Without this the OTel API hands back non-recording spans, the trace id is
    all zeros, and the ledger falls back to a ULID. A ULID still correlates the
    entries of one proposal to each other, which is why the fallback exists --
    but it correlates them to *nothing in Cloud Trace*, and the audit
    deliverable is the reasoning chain being followable months later from the
    ledger entry alone. That only works if the id is the one Cloud Trace knows.

    Returns whether an exporter was installed. Never raises: losing telemetry
    must not lose the action, so a missing dependency or a bad credential
    degrades to the ULID path rather than taking the process down.
    """
    global _configured
    if _configured or not project_id:
        return _configured

    try:
        from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(
            resource=Resource.create({"service.name": service_name})
        )
        provider.add_span_processor(
            BatchSpanProcessor(CloudTraceSpanExporter(project_id=project_id))
        )
        trace.set_tracer_provider(provider)

        # Rebind: the module-level tracer was taken from the no-op provider at
        # import time and would keep handing out non-recording spans otherwise.
        global tracer
        tracer = trace.get_tracer(TRACER_NAME)
        _configured = True
        logger.info("Cloud Trace exporter installed for project %s", project_id)
    except Exception:  # noqa: BLE001
        logger.warning(
            "could not install the Cloud Trace exporter; ledger trace ids will "
            "be ULIDs and will not join to Cloud Trace",
            exc_info=True,
        )
    return _configured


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
