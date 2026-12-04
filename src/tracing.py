import base64
import logging
from os import getenv

from livekit.agents.telemetry import set_tracer_provider
from opentelemetry import context as otel_context
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

logger = logging.getLogger(__name__)


# External: Inside a job, LiveKit's metadata span processor ignores set_tracer_provider's caller metadata.
class _SessionIdSpanProcessor(SpanProcessor):
    def __init__(self, session_id: str) -> None:
        self._session_id = session_id

    def on_start(
        self, span: Span, parent_context: otel_context.Context | None = None
    ) -> None:
        span.set_attribute("langfuse.session.id", self._session_id)


def setup_langfuse(session_id: str) -> TracerProvider | None:
    public_key = getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = getenv("LANGFUSE_SECRET_KEY")
    base_url = getenv("LANGFUSE_BASE_URL")
    if not (public_key and secret_key and base_url):
        logger.info("Langfuse not configured; tracing disabled for this session")
        return None

    if base_url.rstrip("/") != "https://hipaa.cloud.langfuse.com":
        logger.warning(
            "Tracing disabled: destination is not approved for clinical data"
        )
        return None

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    auth = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    exporter = OTLPSpanExporter(
        endpoint="https://hipaa.cloud.langfuse.com/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {auth}", "x-langfuse-ingestion-version": "4"},
    )
    if not session_id:
        logger.warning("Tracing session id is empty; spans will not group by call")
    service_name = (
        getenv("TRACING_SERVICE_NAME", "voice-agent").strip() or "voice-agent"
    )
    provider = TracerProvider(
        sampler=ALWAYS_ON, resource=Resource({SERVICE_NAME: service_name})
    )
    if session_id:
        provider.add_span_processor(_SessionIdSpanProcessor(session_id))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    set_tracer_provider(provider, metadata={"langfuse.session.id": session_id})
    logger.info("Clinical tracing enabled at approved destination")
    return provider
