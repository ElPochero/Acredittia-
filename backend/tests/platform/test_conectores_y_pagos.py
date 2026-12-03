"""Pruebas offline de Google Drive v3, PortalMandanteClient, pasarela de pagos y /contacto."""
from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routers.platform import emails as emails_router
from app.services.platform.gdrive_client import (
    GdriveApiError,
    GdriveClient,
    validar_folder_id,
)
from app.services.platform.pagos_gateway import (
    PaymentGatewayError,
    crear_sesion_pago,
    limpiar_cache_uf,
    obtener_valor_uf_clp,
    set_payment_transport_factory,
)
from app.services.platform.portal_mandante_client import (
    PortalMandanteApiError,
    PortalMandanteClient,
    PortalMandanteSsrfError,
    validar_endpoint_portal,
)


# ---------------------------------------------------------------------------
# Google Drive API v3
# ---------------------------------------------------------------------------
def test_gdrive_sincronizar_con_refresh_token_y_multipart():
    llamadas: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append((request.method, str(request.url)))
        url = str(request.url)
        if url.startswith("https://oauth2.googleapis.com/token"):
            return httpx.Response(200, json={"access_token": "ya29.fresh-token"})
        if "/drive/v3/files/1FolderXYZ" in url and request.method == "GET":
            assert request.headers["Authorization"] == "Bearer ya29.fresh-token"
            return httpx.Response(
                200,
                json={"id": "1FolderXYZ", "name": "Acreditacion", "mimeType": "application/vnd.google-apps.folder"},
            )
        if "/drive/v3/files?" in url and request.method == "GET":
            return httpx.Response(200, json={"files": [{"id": "f1", "name": "cedula.pdf"}]})
        if "upload/drive/v3/files" in url and request.method == "POST":
            return httpx.Response(200, json={"id": "manifest-1", "name": "resumen.json"})
        return httpx.Response(404)

    cliente = GdriveClient(
        refresh_token="1//ref-tok",
        client_id="cid-123",
        client_secret="csec-456",
        transport=httpx.MockTransport(handler),
    )
    res = cliente.sincronizar_carpeta(
        "1FolderXYZ",
        nombre_manifiesto="resumen.json",
        contenido_manifiesto=b'{"documentos": 1}',
    )
    assert res["carpeta_nombre"] == "Acreditacion"
    assert res["archivos_existentes"] == 1
    assert res["manifiesto_id"] == "manifest-1"
    assert len(llamadas) == 4


def test_gdrive_401_marca_credencial_expirada():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_credentials"})

    cliente = GdriveClient(
        access_token="ya29.expired",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(GdriveApiError) as exc_info:
        cliente.sincronizar_carpeta(
            "1FolderXYZ",
            nombre_manifiesto="resumen.json",
            contenido_manifiesto=b"{}",
        )
    assert exc_info.value.es_credencial is True
    assert exc_info.value.status_code == 401


def test_gdrive_validar_folder_id_rechaza_inyeccion():
    assert validar_folder_id("1AbCdEf_123-xyz") == "1AbCdEf_123-xyz"
    with pytest.raises(ValueError):
        validar_folder_id("folder' or 1=1")


# ---------------------------------------------------------------------------
# PortalMandanteClient (SIGA, WorkMate, MetaContratas, Webcontrol)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://api.siga.cl/v1",
        "https://localhost/api",
        "https://127.0.0.1/api",
        "https://169.254.169.254/latest",
        "https://user:pass@api.siga.cl",
    ],
)
def test_portal_mandante_ssrf_bloquea_url_invalida(bad_url: str):
    with pytest.raises(PortalMandanteSsrfError):
        validar_endpoint_portal(bad_url)


def test_portal_mandante_push_y_pull_api_key_header():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-SIGA-Key") == "secret-key-99"
        if request.method == "POST" and request.url.path == "/v1/push":
            body = json.loads(request.content.decode("utf-8"))
            assert body["evento"] == "sync"
            return httpx.Response(200, json={"recibidos": 2})
        if request.method == "GET" and request.url.path == "/v1/obs":
            return httpx.Response(
                200,
                json={"observaciones": [{"titulo": "Falta examen", "descripcion": "Subir PDF"}]},
            )
        return httpx.Response(404)

    cliente = PortalMandanteClient(
        endpoint="https://api.mandante.example.cl",
        secreto={"api_key": "secret-key-99"},
        auth_type="api_key_header",
        auth_header="X-SIGA-Key",
        transport=httpx.MockTransport(handler),
    )
    push_res = cliente.push_estado("/v1/push", {"evento": "sync"})
    assert push_res == {"recibidos": 2}
    obs = cliente.pull_observaciones("/v1/obs")
    assert len(obs) == 1
    assert obs[0]["titulo"] == "Falta examen"


def test_portal_mandante_403_marca_credencial_expirada():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden")

    cliente = PortalMandanteClient(
        endpoint="https://api.webcontrol.example.cl",
        secreto={"token": "bad-tok"},
        auth_type="bearer",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PortalMandanteApiError) as exc_info:
        cliente.push_estado("/sync", {"ok": True})
    assert exc_info.value.es_credencial is True
    assert exc_info.value.status_code == 403


# ---------------------------------------------------------------------------
# Pasarela de pagos (none / transbank / stripe)
# ---------------------------------------------------------------------------
def test_pagos_none_devuelve_sin_redireccion(monkeypatch):
    monkeypatch.setattr(settings, "payment_provider", "none")
    res = crear_sesion_pago(
        company_id=uuid.uuid4(),
        suscripcion_id=uuid.uuid4(),
        plan_nombre="Pro",
        monto_clp=99000,
        return_url="https://app.acredittia.cl/ok",
    )
    assert res["requiere_accion"] is False
    assert res["redirect_url"] is None


def test_pagos_transbank_crea_transaccion(monkeypatch):
    monkeypatch.setattr(settings, "payment_provider", "transbank")
    monkeypatch.setattr(settings, "transbank_env", "integration")
    monkeypatch.setattr(settings, "transbank_commerce_code", "597055555532")
    monkeypatch.setattr(settings, "transbank_api_key", "tbk-secret")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Tbk-Api-Key-Id"] == "597055555532"
        assert request.headers["Tbk-Api-Key-Secret"] == "tbk-secret"
        body = json.loads(request.content.decode("utf-8"))
        assert body["amount"] == 150000
        return httpx.Response(
            200,
            json={
                "token": "tbk_tok_abc",
                "url": "https://webpay3gint.transbank.cl/webpayserver/initTransaction",
            },
        )

    set_payment_transport_factory(lambda: httpx.MockTransport(handler))
    try:
        res = crear_sesion_pago(
            company_id=uuid.uuid4(),
            suscripcion_id=uuid.uuid4(),
            plan_nombre="Empresa",
            monto_clp=150000,
            return_url="https://app.acredittia.cl/configuracion?pago=ok",
        )
    finally:
        set_payment_transport_factory(None)

    assert res["provider"] == "transbank"
    assert res["gateway_ref"] == "tbk_tok_abc"
    assert res["redirect_url"].endswith("?token_ws=tbk_tok_abc")


def test_pagos_stripe_crea_checkout_session(monkeypatch):
    monkeypatch.setattr(settings, "payment_provider", "stripe")
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test_123")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk_test_123"
        return httpx.Response(
            200,
            json={"id": "cs_test_999", "url": "https://checkout.stripe.com/c/pay/cs_test_999"},
        )

    set_payment_transport_factory(lambda: httpx.MockTransport(handler))
    try:
        res = crear_sesion_pago(
            company_id=uuid.uuid4(),
            suscripcion_id=uuid.uuid4(),
            plan_nombre="Pro",
            monto_clp=77000,
            return_url="https://app.acredittia.cl/configuracion?pago=ok",
        )
    finally:
        set_payment_transport_factory(None)

    assert res["provider"] == "stripe"
    assert res["gateway_ref"] == "cs_test_999"
    assert res["redirect_url"] == "https://checkout.stripe.com/c/pay/cs_test_999"


def test_pagos_transbank_sin_llaves_falla(monkeypatch):
    monkeypatch.setattr(settings, "payment_provider", "transbank")
    monkeypatch.setattr(settings, "transbank_commerce_code", "")
    monkeypatch.setattr(settings, "transbank_api_key", "")
    with pytest.raises(PaymentGatewayError):
        crear_sesion_pago(
            company_id=uuid.uuid4(),
            suscripcion_id=uuid.uuid4(),
            plan_nombre="Pro",
            monto_clp=50000,
            return_url="https://app.acredittia.cl/ok",
        )


def test_uf_diaria_consulta_mindicador_y_cachea_por_dia(monkeypatch):
    from datetime import date

    monkeypatch.setattr(settings, "cmf_api_key", "")
    limpiar_cache_uf()
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        assert "mindicador.cl/api/uf" in str(request.url)
        return httpx.Response(200, json={"serie": [{"fecha": "2026-12-02", "valor": 39125.4}]})

    set_payment_transport_factory(lambda: httpx.MockTransport(handler))
    try:
        v1 = obtener_valor_uf_clp(date(2026, 12, 2))
        v2 = obtener_valor_uf_clp(date(2026, 12, 2))
    finally:
        set_payment_transport_factory(None)
        limpiar_cache_uf()

    assert v1 == pytest.approx(39125.4)
    assert v2 == pytest.approx(39125.4)
    assert llamadas == 1


def test_uf_diaria_prioriza_cmf_y_fallback_a_mindicador(monkeypatch):
    from datetime import date

    monkeypatch.setattr(settings, "cmf_api_key", "cmf-key-123")
    limpiar_cache_uf()

    def handler_cmf(request: httpx.Request) -> httpx.Response:
        assert "api.cmfchile.cl" in str(request.url)
        return httpx.Response(200, json={"UFs": [{"Valor": "39.410,75", "Fecha": "2026-12-02"}]})

    set_payment_transport_factory(lambda: httpx.MockTransport(handler_cmf))
    try:
        val_cmf = obtener_valor_uf_clp(date(2026, 12, 2))
    finally:
        set_payment_transport_factory(None)
        limpiar_cache_uf()
    assert val_cmf == pytest.approx(39410.75)

    # Si CMF devuelve 503, cae automáticamente a mindicador.cl
    def handler_fallback(request: httpx.Request) -> httpx.Response:
        if "api.cmfchile.cl" in str(request.url):
            return httpx.Response(503)
        return httpx.Response(200, json={"serie": [{"valor": 39411.0}]})

    set_payment_transport_factory(lambda: httpx.MockTransport(handler_fallback))
    try:
        val_fb = obtener_valor_uf_clp(date(2026, 12, 3))
    finally:
        set_payment_transport_factory(None)
        limpiar_cache_uf()
    assert val_fb == pytest.approx(39411.0)


def test_uf_diaria_falla_si_ambas_fuentes_caen(monkeypatch):
    from datetime import date

    monkeypatch.setattr(settings, "cmf_api_key", "")
    limpiar_cache_uf()
    set_payment_transport_factory(lambda: httpx.MockTransport(lambda req: httpx.Response(503)))
    try:
        with pytest.raises(PaymentGatewayError):
            obtener_valor_uf_clp(date(2026, 12, 4))
    finally:
        set_payment_transport_factory(None)
        limpiar_cache_uf()


# ---------------------------------------------------------------------------
# Endpoint público POST /api/v1/contacto (SMTP propio)
# ---------------------------------------------------------------------------
def test_contacto_publico_despacha_smtp_y_honra_honeypot(monkeypatch):
    enviados: list[tuple[str, str, str]] = []

    def fake_send(to_email: str, subject: str, html_body: str, text_body: str | None = None):
        enviados.append((to_email, subject, html_body))

    monkeypatch.setattr(emails_router.svc, "enviar_email", fake_send)
    monkeypatch.setattr(settings, "contact_destination_email", "soporte@acredittia.cl")
    emails_router._LIMITE.clear()

    mini_app = FastAPI()
    mini_app.include_router(emails_router.router_contacto, prefix="/api/v1")
    client = TestClient(mini_app)

    # Honeypot lleno: 200 silencioso sin llamar SMTP
    r_bot = client.post(
        "/api/v1/contacto",
        json={
            "nombre": "Bot",
            "email": "bot@example.com",
            "mensaje": "spam",
            "_honey": "http://spam.example",
        },
    )
    assert r_bot.status_code == 200
    assert enviados == []

    # Mensaje válido: escapa HTML y envía al destino configurado
    r_ok = client.post(
        "/api/v1/contacto",
        json={
            "nombre": "Ana",
            "apellido": "Silva",
            "email": "ana@empresa.cl",
            "empresa": "Minera Norte",
            "mensaje": "Necesito activar <script>alert(1)</script> SIGA",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["ok"] is True
    assert len(enviados) == 1
    destino, asunto, html_body = enviados[0]
    assert destino == "soporte@acredittia.cl"
    assert "Ana Silva" in asunto
    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body
