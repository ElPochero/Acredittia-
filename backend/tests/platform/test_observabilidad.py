"""Pruebas de observabilidad: W3C traceparent, logs JSON sin PII, readiness, RED/IA y OTLP."""
from __future__ import annotations

import json
import logging
import urllib.request

from app.config import settings
from app.observabilidad import (
    JsonLogFormatter,
    PiiRedactingFilter,
    emit_otlp_span,
    flush_otlp_spans,
    get_trace_context,
    redactar_pii,
    reset_metrics,
)
from app.services.platform import jobs
from tests.conftest import API


def test_w3c_traceparent_y_request_id(app_cliente):
    trace_valido = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    r1 = app_cliente.get(
        "/health",
        headers={"traceparent": trace_valido, "X-Request-ID": "req-abc-123"},
    )
    assert r1.status_code == 200
    tp_out = r1.headers.get("traceparent", "")
    assert tp_out.startswith("00-4bf92f3577b34da6a3ce929d0e0e4736-")
    assert tp_out != trace_valido  # genera nuevo span_id hijo
    assert r1.headers.get("x-request-id") == "req-abc-123"

    # Traceparent malformado o zeroed se reemplaza por uno válido
    r2 = app_cliente.get(
        "/health",
        headers={"traceparent": "00-" + ("0" * 32) + "-" + ("0" * 16) + "-01"},
    )
    assert r2.status_code == 200
    tp2 = r2.headers.get("traceparent", "")
    assert tp2.startswith("00-")
    assert ("0" * 32) not in tp2


def test_redaccion_pii_y_log_json():
    bruto = "Usuario 12.345.678-K correo juan.perez@empresa.cl Bearer eyJhbGciOiJIUzI1NiJ9.abc password=Secreta123"
    limpio = redactar_pii(bruto)
    assert "12.345.678-K" not in limpio
    assert "juan.perez@empresa.cl" not in limpio
    assert "eyJhbGciOiJIUzI1NiJ9" not in limpio
    assert "Secreta123" not in limpio

    rec = logging.LogRecord("acredittia.test", logging.INFO, __file__, 10, bruto, (), None)
    assert PiiRedactingFilter().filter(rec) is True
    js = json.loads(JsonLogFormatter().format(rec))
    assert "[RUT_REDACTED]" in js["message"]
    assert "[EMAIL_REDACTED]" in js["message"]


def test_propagacion_traza_en_cola_jobs():
    visto = {}

    @jobs.tarea("_test_trace_propagation")
    def _dummy_task(valor: int):
        visto["valor"] = valor
        visto["ctx"] = get_trace_context()

    try:
        from app.observabilidad import reset_trace_context, set_trace_context

        set_trace_context("00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01", "req-job-9")
        jobs.enqueue("_test_trace_propagation", valor=42)
        assert visto["valor"] == 42
        assert visto["ctx"]["trace_id"] == "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        assert visto["ctx"]["request_id"] == "req-job-9"
    finally:
        reset_trace_context()
        jobs.TAREAS.pop("_test_trace_propagation", None)


def test_health_ready_y_esquema_sin_regresion(app_cliente, monkeypatch):
    r_esquema = app_cliente.get("/health/esquema")
    assert r_esquema.status_code == 200
    assert r_esquema.json() == {"status": "ok", "schema_version": settings.schema_version_esperada}

    r_ready = app_cliente.get("/health/ready")
    assert r_ready.status_code == 200
    assert r_ready.json()["status"] == "ready"
    assert r_ready.json()["checks"]["db"]["ok"] is True

    monkeypatch.setattr(settings, "schema_version_esperada", 999)
    r_deg = app_cliente.get("/health/ready")
    assert r_deg.status_code == 503
    assert r_deg.json()["status"] == "degraded"


def test_metricas_admin_y_exportador_otlp(app_cliente, admin, empresa_a, monkeypatch):
    reset_metrics()
    app_cliente.get("/health")
    assert app_cliente.get(f"{API}/admin/metrics", headers=empresa_a["headers"]).status_code == 403

    r_json = app_cliente.get(f"{API}/admin/metrics", headers=admin["headers"])
    assert r_json.status_code == 200
    assert len(r_json.json()["http"]) >= 1

    r_prom = app_cliente.get(
        f"{API}/admin/metrics",
        headers={**admin["headers"], "Accept": "text/plain"},
    )
    assert r_prom.status_code == 200
    assert "acredittia_http_requests_total" in r_prom.text

    # Verificar payload OTLP/HTTP JSON estándar
    enviados = []

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=None):
        enviados.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        return _FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "http://collector.local:4318")
    from app.observabilidad import reset_trace_context, set_trace_context

    set_trace_context("00-11111111111111111111111111111111-2222222222222222-01", "req-otlp")
    try:
        emit_otlp_span("GET /health", 1000, 2000, attributes={"http.status_code": 200})
        flush_otlp_spans()
    finally:
        reset_trace_context()

    assert len(enviados) >= 1
    url, body = enviados[0]
    assert url == "http://collector.local:4318/v1/traces"
    span = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert span["traceId"] == "11111111111111111111111111111111"
