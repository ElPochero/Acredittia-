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


def test_redaccion_pii_ampliada_y_preservacion_ids():
    uid = "550e8400-e29b-41d4-a716-446655440000"
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    meta_id = "109876543210123"
    texto = (
        f'id={uid} traceparent={tp} phone_number_id={meta_id} '
        '{"auth_token": "buk-tok-111", "api_key": "key-222", '
        '"whatsapp_token": "EAAG-333", "whatsapp_app_secret": "appsec-444", '
        '"verify_token": "ver-555"} '
        'auth_token=kv-111 api_key="quoted-222" auth_token=\'sq-333\' '
        "whatsapp_app_secret=kv-444 jwt_secret=jwt-555 arco_hmac_secret=arco-666 "
        "postgresql+psycopg://worker:DbPass999@db:5432/acredittia Basic dXNlcjpwYXNz "
        "rut=12345678-K rut2=9876543-0 tel=+56912345678 tel2=+56 9 8765-4321 "
        "https://files.example.com/a.pdf?X-Amz-Signature=amzsig999&X-Goog-Signature=googsig888&Signature=s777&sig=s666&token=t555&key=gem444"
    )
    limpio = redactar_pii(texto)

    # Secretos, RUTs sin puntos, teléfonos con '+' y query strings firmadas redactados
    for secreto in (
        "buk-tok-111",
        "key-222",
        "EAAG-333",
        "appsec-444",
        "ver-555",
        "kv-111",
        "quoted-222",
        "sq-333",
        "kv-444",
        "jwt-555",
        "arco-666",
        "DbPass999",
        "dXNlcjpwYXNz",
        "12345678-K",
        "9876543-0",
        "+56912345678",
        "+56 9 8765-4321",
        "amzsig999",
        "googsig888",
        "s777",
        "s666",
        "t555",
        "gem444",
    ):
        assert secreto not in limpio, f"Se filtró {secreto!r} en: {limpio}"

    # UUID, traceparent e ID de Meta de 15 dígitos sobreviven intactos
    assert uid in limpio
    assert tp in limpio
    assert meta_id in limpio


def test_otlp_redacta_atributos_loggers_celery_y_metricas_externas(monkeypatch):
    from app.observabilidad import (
        configurar_logging_observabilidad,
        prometheus_metrics,
        record_external_call,
        reset_trace_context,
        set_trace_context,
        snapshot_metrics,
    )
    from app.services.platform import whatsapp as _wa  # noqa: F401
    from worker import celery_app

    configurar_logging_observabilidad()
    assert any(isinstance(f, PiiRedactingFilter) for f in logging.getLogger().filters)
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING

    # Señales de Celery instalan PiiRedactingFilter en loggers de worker y tareas
    cel_log = logging.getLogger("celery.test.worker")
    cel_task_log = logging.getLogger("celery.test.task")
    celery_app._instalar_pii_logger_celery(logger=cel_log)
    celery_app._instalar_pii_task_logger_celery(logger=cel_task_log)
    assert any(isinstance(f, PiiRedactingFilter) for f in cel_log.filters)
    assert any(isinstance(f, PiiRedactingFilter) for f in cel_task_log.filters)
    assert jobs.TAREAS_OPCIONES.get("enviar_whatsapp", {}).get("ignore_result") is True

    # Verificar que CeleryQueue envía ignore_result=True para enviar_whatsapp
    enviadas_celery: list[tuple] = []

    class _StubCelery:
        def send_task(self, name, args=None, ignore_result=False):
            enviadas_celery.append((name, args, ignore_result))

    cq = object.__new__(jobs.CeleryQueue)
    cq._celery = _StubCelery()
    cq.enqueue("enviar_whatsapp", company_id="c1")
    cq.enqueue("enviar_email", to_email="x@y.cl")
    assert enviadas_celery[0][2] is True
    assert enviadas_celery[1][2] is False

    # Verificar que un logger hijo redacta mensaje y traceback en handler raíz
    import io

    stream = io.StringIO()
    cap_handler = logging.StreamHandler(stream)
    cap_handler.addFilter(PiiRedactingFilter())
    child_log = logging.getLogger("acredittia.test_child_exc")
    child_log.addHandler(cap_handler)
    try:
        try:
            raise RuntimeError("Fallo con api_key=secreto-tb-777 rut=12345678-K")
        except RuntimeError:
            child_log.exception("Error procesando tel=+56912345678")
    finally:
        child_log.removeHandler(cap_handler)
    salida_log = stream.getvalue()
    assert "secreto-tb-777" not in salida_log
    assert "12345678-K" not in salida_log
    assert "+56912345678" not in salida_log

    # Atributos OTLP redactan PII, secretos, nombre de span y claves sensibles
    capturados = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=None: (capturados.append(json.loads(req.data.decode("utf-8"))), _Resp())[1],
    )
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "http://collector.local:4318")
    set_trace_context("00-33333333333333333333333333333333-4444444444444444-01", "req-pii")
    try:
        emit_otlp_span(
            "GET /buscar/12345678-K",
            1000,
            2000,
            attributes={
                "error.detail": "api_key=secreto-otlp-999 rut=12345678-K tel=+56911112222",
                "api_key": "raw-valor-secreto",
            },
        )
        flush_otlp_spans()
    finally:
        reset_trace_context()

    span = capturados[-1]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert "12345678-K" not in span["name"]
    mapa_attrs = {a["key"]: a["value"]["stringValue"] for a in span["attributes"]}
    assert "secreto-otlp-999" not in mapa_attrs["error.detail"]
    assert "12345678-K" not in mapa_attrs["error.detail"]
    assert "+56911112222" not in mapa_attrs["error.detail"]
    assert mapa_attrs["api_key"] == "[REDACTED]"

    # Métricas externas contador + histograma manteniendo http e ia
    reset_metrics()
    record_external_call("buk", "list_employees", "2xx", 120.0)
    record_external_call("whatsapp", "send_template", "4xx", 45.0)
    record_external_call("https://url-alta-cardinalidad.invalid/123", "op", "2xx", 10.0)

    snap = snapshot_metrics()
    assert "http" in snap and "ia" in snap and "external" in snap
    providers = {row["provider"] for row in snap["external"]}
    assert {"buk", "whatsapp", "unknown"} <= providers
    assert "https://url-alta-cardinalidad.invalid/123" not in providers

    prom = prometheus_metrics()
    assert "# TYPE acredittia_external_calls_total counter" in prom
    assert 'acredittia_external_calls_total{provider="buk",operation="list_employees",status_class="2xx"} 1' in prom
    assert "# TYPE acredittia_external_call_duration_seconds histogram" in prom
    assert 'acredittia_external_call_duration_seconds_bucket{provider="buk",operation="list_employees",status_class="2xx",le="0.25"} 1' in prom
    assert 'acredittia_external_call_duration_seconds_count{provider="whatsapp",operation="send_template",status_class="4xx"} 1' in prom


def test_smoke_camino_b_guardas_y_pasos_con_mocks(capsys):
    import importlib.util
    from pathlib import Path
    import httpx

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "smoke_camino_b.py"
    spec = importlib.util.spec_from_file_location("smoke_camino_b", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Sin SMOKE_ALLOW_LIVE=1 -> código 2
    assert mod.main(["--step", "readiness"], env={"SMOKE_BASE_URL": "https://api.example.com"}) == 2
    # Con SMOKE_ALLOW_LIVE=1 pero sin SMOKE_BASE_URL -> código 2
    assert mod.main(["--step", "readiness"], env={"SMOKE_ALLOW_LIVE": "1"}) == 2

    secreto_jwt = "eyJ.super-secret-smoke-token.xyz"
    secreto_verify = "verify-token-smoke-secret-999"
    ct_uuid = "11111111-1111-4111-8111-111111111111"
    per_uuid = "22222222-2222-4222-8222-222222222222"
    wa_uuid = "33333333-3333-4333-8333-333333333333"

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/health/ready":
            return httpx.Response(200, json={"status": "ready"})
        if path == "/health/esquema":
            return httpx.Response(200, json={"status": "ok", "schema_version": 24})
        if path.endswith("/sincronizar-buk"):
            if req.url.params.get("simular_exito") == "true":
                return httpx.Response(403, json={"error": {"code": "SIMULACION_NO_PERMITIDA"}})
            return httpx.Response(
                200,
                json={"ok": True, "modo": "buk_api", "trabajadores_sincronizados": 14},
            )
        if path == "/api/v1/webhooks/whatsapp" and req.method == "GET":
            assert req.url.params.get("hub.verify_token") == secreto_verify
            return httpx.Response(200, text=req.url.params.get("hub.challenge", ""))
        if path == "/api/v1/webhooks/whatsapp" and req.method == "POST":
            return httpx.Response(401, json={"error": {"code": "FIRMA_INVALIDA"}})
        if path == f"/api/v1/integraciones/{wa_uuid}/sync":
            return httpx.Response(202, json={"status": "queued"})
        if path == f"/api/v1/integraciones/{wa_uuid}/logs":
            return httpx.Response(200, json={"items": [{"status": "exito"}]})
        return httpx.Response(404)

    env_ok = {
        "SMOKE_ALLOW_LIVE": "1",
        "SMOKE_BASE_URL": "https://api.acredittia.example",
        "SMOKE_AUTH_TOKEN": secreto_jwt,
        "SMOKE_CONTRATO_ID": ct_uuid,
        "SMOKE_PERIODO_ID": per_uuid,
        "SMOKE_WA_VERIFY_TOKEN": secreto_verify,
        "SMOKE_WA_INTEGRACION_ID": wa_uuid,
    }
    resultados = mod.run_smoke("all", env=env_ok, transport=httpx.MockTransport(handler))
    assert [r["step"] for r in resultados] == ["readiness", "wa-webhook", "wa-live", "buk-live"]
    assert resultados[0]["simulacion_bloqueada_403"] is True
    assert resultados[1]["firma_invalida_401"] is True
    assert resultados[2]["ultimo_log_status"] == "exito"
    assert resultados[3]["trabajadores_sincronizados"] == 14

    # wa-live falla si el último log tiene status="error"
    import pytest

    def handler_wa_err(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/sync"):
            return httpx.Response(202, json={"status": "queued"})
        return httpx.Response(200, json={"items": [{"status": "error"}]})

    with pytest.raises(mod.SmokeCheckError):
        mod.run_smoke("wa-live", env=env_ok, transport=httpx.MockTransport(handler_wa_err))

    out = capsys.readouterr()
    assert secreto_jwt not in out.out and secreto_jwt not in out.err
    assert secreto_verify not in out.out and secreto_verify not in out.err


def test_pii_filter_preserva_tupla_uvicorn_access_y_redacta_sufijos():
    import logging
    from uvicorn.logging import AccessFormatter
    from app.observabilidad import PiiRedactingFilter, redactar_pii

    # Sufijos de claves secretas y cabeceras con guiones quedan redactados
    muestra = '{"secret_key": "SK_LIVE_999", "api_key_buk": "BUK_SECRET_1", "X-Auth-Token": "HDR_TOK_2"}'
    red = redactar_pii(muestra)
    assert "SK_LIVE_999" not in red
    assert "BUK_SECRET_1" not in red
    assert "HDR_TOK_2" not in red

    # uvicorn.access mantiene la tupla de 5 args para AccessFormatter (LOG_JSON=false)
    rec = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:5000", "GET", "/api/v1/webhooks/whatsapp?hub.verify_token=SUPER_VERIFY_123", "1.1", 200),
        exc_info=None,
    )
    assert PiiRedactingFilter().filter(rec) is True
    assert isinstance(rec.args, tuple) and len(rec.args) == 5
    formateado = AccessFormatter("%(client_addr)s %(request_line)s %(status_code)s").format(rec)
    assert "SUPER_VERIFY_123" not in formateado
    assert "200" in formateado
