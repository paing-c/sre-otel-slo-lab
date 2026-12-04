import httpx
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def test_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "gateway-api"}


def test_metrics():
    client.get("/orders?fail=true")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    labels = 'method="GET",path="/orders",service="gateway-api"'
    assert f'http_requests_total{{{labels},status="500"}}' in response.text
    assert f"http_request_duration_seconds_count{{{labels}}}" in response.text


def test_orders_propagates_trace_context(monkeypatch):
    inventory_url = "http://mock-inventory/inventory/check"
    payload = {"in_stock": True, "sku": "cloud-node-01"}
    trace_id = "1234567890abcdef1234567890abcdef"
    parent_span_id = "1234567890abcdef"
    monkeypatch.setenv("INVENTORY_URL", inventory_url)

    def inventory(request):
        assert request.method == "GET"
        assert str(request.url) == inventory_url
        _, propagated_trace_id, client_span_id, _ = request.headers["traceparent"].split("-")
        assert propagated_trace_id == trace_id
        assert client_span_id != parent_span_id
        return httpx.Response(200, json=payload)

    async_client = httpx.AsyncClient

    def mock_client(**kwargs):
        return async_client(transport=httpx.MockTransport(inventory), **kwargs)

    monkeypatch.setattr(main.httpx, "AsyncClient", mock_client)
    response = client.get(
        "/orders",
        headers={"traceparent": f"00-{trace_id}-{parent_span_id}-01"},
    )
    assert response.status_code == 200
    assert response.json() == payload


def test_orders_fail(monkeypatch):
    def unexpected_client(**kwargs):
        raise AssertionError("Simulated failures should skip inventory")

    monkeypatch.setattr(main.httpx, "AsyncClient", unexpected_client)
    response = client.get("/orders?fail=true")
    assert response.status_code == 500
