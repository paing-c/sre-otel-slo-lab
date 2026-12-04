import os
from time import perf_counter

from fastapi import FastAPI, Request, Response
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

SERVICE = "inventory-api"
app = FastAPI(title=SERVICE)
tracer_provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
FastAPIInstrumentor.instrument_app(app, tracer_provider=tracer_provider)

registry = CollectorRegistry()
requests = Counter(
    "http_requests_total",
    "HTTP requests",
    ("service", "method", "path", "status"),
    registry=registry,
)
duration = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ("service", "method", "path"),
    registry=registry,
)


@app.middleware("http")
async def record_request(request: Request, call_next):
    start = perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = route.path if route is not None else "__unmatched__"
        if path != "/metrics":
            labels = (SERVICE, request.method, path)
            requests.labels(*labels, status).inc()
            duration.labels(*labels).observe(perf_counter() - start)


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)


@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": SERVICE}


@app.get("/inventory/check")
def check_inventory():
    return {"in_stock": True, "sku": "cloud-node-01"}
