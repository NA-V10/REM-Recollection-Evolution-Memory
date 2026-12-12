"""JSON logging, Prometheus metrics and OpenTelemetry tracing.

Langfuse ingests OTLP, so pointing ``REM_OTLP_ENDPOINT`` at it is the whole integration.
"""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from opentelemetry import trace
from prometheus_client import Counter, Histogram

from rem_engine.core.config import Settings

tracer = trace.get_tracer("rem")
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

EXPERIENCES = Counter("rem_experiences_total", "Experiences ingested", ["result"])
RECALL_SECONDS = Histogram("rem_recall_seconds", "Recall latency", ["strategy"])
CYCLES = Counter("rem_sleep_cycles_total", "Sleep cycles finished", ["status"])
STAGE_SECONDS = Histogram("rem_sleep_stage_seconds", "Sleep stage latency", ["stage"])
MUTATIONS = Counter("rem_memory_mutations_total", "Memory mutations", ["change"])
LLM_TOKENS = Counter("rem_llm_tokens_total", "LLM tokens", ["direction"])
HTTP_SECONDS = Histogram("rem_http_request_seconds", "HTTP latency", ["method", "route", "status"])

_STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
        }
        if rid := request_id.get():
            entry["request_id"] = rid
        entry |= {k: v for k, v in record.__dict__.items() if k not in _STANDARD}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure_telemetry(settings: Settings, service: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=settings.log_level.upper(), handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not settings.otlp_endpoint:
        return
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError as exc:
        raise RuntimeError("REM_OTLP_ENDPOINT is set; install rem-engine[otel]") from exc
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint)))
    trace.set_tracer_provider(provider)
