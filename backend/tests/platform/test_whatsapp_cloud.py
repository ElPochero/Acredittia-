"""Pruebas de T3 — WhatsApp Business Cloud API: webhook seguro, conector y envío.

Todas las llamadas HTTP a Meta Graph API usan `httpx.MockTransport` (cero red
externa). La base de datos es PostgreSQL real con RLS y triggers activos.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.config import Settings, settings
from app.database import worker_session
from app.models import (
    Actividad,
    Alerta,
    Contrato,
    Documento,
    Integracion,
    NotificacionPreferencia,
    Sujeto,
    SyncLog,
    User,
)
from app.services.platform import jobs as jobs_mod
from app.services.platform.crypto import CredencialError
from app.services.platform.integraciones import get_secret_writer, ref_de_integracion
from app.services.platform.vencimientos import (
    _emitir_alerta_vencimiento,
    notificar_evento_certificacion_laboral,
)
from app.services.platform.whatsapp import (
    WhatsappTransientError,
    despachar_alerta_whatsapp,
    enviar_whatsapp,
    normalizar_e164,
    normalizar_evento_notificable,
    set_whatsapp_transport_factory,
    verificar_conexion_whatsapp,
)
from tests.conftest import API, crear_contract_admin, rut_valido


def _firmar(secreto: str, cuerpo: bytes) -> str:
    digest = hmac.new(secreto.encode("utf-8"), cuerpo, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _crear_integracion_wa(
    app_cliente,
    empresa: dict,
    *,
    phone_number_id: str = "10987654321",
    waba_id: str = "98765432101",
    access_token: str = "EAAG-wa-token-secreto-999",
    template_alerta: str | None = "alerta_acredittia",
    template_lang: str = "es_CL",
    template_params: list[str] | None = None,
    destinatarios: list[str] | None = None,
    activar: bool = True,
) -> dict:
    cfg: dict = {
        "phone_number_id": phone_number_id,
        "waba_id": waba_id,
        "template_alerta": template_alerta,
        "template_lang": template_lang,
        "destinatarios": destinatarios if destinatarios is not None else ["+56912345678"],
    }
    if template_params is not None:
        cfg["template_params"] = template_params

    r = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa["headers"],
        json={
            "tipo": "whatsapp",
            "config": cfg,
            "credenciales": {"access_token": access_token},
        },
    )
    assert r.status_code == 201, r.text
    integ = r.json()
    if activar:
        r2 = app_cliente.patch(
            f"{API}/integraciones/{integ['id']}",
            headers=empresa["headers"],
            json={"estado": "activa"},
        )
        assert r2.status_code == 200, r2.text
        integ = r2.json()
    return integ


# ============================================================================
# 1. GET /webhooks/whatsapp — Handshake de verificación
# ============================================================================
def test_webhook_get_verificacion_503_403_non_ascii_y_200(app_cliente, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_verify_token", "")
    r = app_cliente.get(
        f"{API}/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "123"},
    )
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "WEBHOOK_NO_CONFIGURADO"

    monkeypatch.setattr(settings, "whatsapp_verify_token", "verify-secreto-ok")
    r_bad = app_cliente.get(
        f"{API}/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "incorrecto", "hub.challenge": "123"},
    )
    assert r_bad.status_code == 403
    assert r_bad.json()["error"]["code"] == "VERIFICACION_INVALIDA"

    # Non-ASCII token no debe provocar TypeError/500 en compare_digest.
    r_non_ascii = app_cliente.get(
        f"{API}/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "tökén-ñ-🚀", "hub.challenge": "123"},
    )
    assert r_non_ascii.status_code == 403

    r_ok = app_cliente.get(
        f"{API}/webhooks/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-secreto-ok",
            "hub.challenge": "challenge-98765",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.text == "challenge-98765"


# ============================================================================
# 2. POST /webhooks/whatsapp — Firma App Secret, límite 1 MiB, non-ASCII
# ============================================================================
def test_webhook_post_firma_app_secret_tamper_tamano_y_non_ascii(
    app_cliente, empresa_a, monkeypatch
):
    _crear_integracion_wa(app_cliente, empresa_a)
    body = json.dumps({"object": "whatsapp_business_account", "entry": []}).encode("utf-8")

    # Sin WHATSAPP_APP_SECRET -> 503 aunque WHATSAPP_TOKEN exista.
    monkeypatch.setattr(settings, "whatsapp_app_secret", "")
    monkeypatch.setattr(settings, "whatsapp_token", "token-de-acceso-no-es-app-secret")
    r503 = app_cliente.post(
        f"{API}/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": _firmar("token-de-acceso-no-es-app-secret", body)},
    )
    assert r503.status_code == 503
    assert r503.json()["error"]["code"] == "WEBHOOK_NO_CONFIGURADO"

    monkeypatch.setattr(settings, "whatsapp_app_secret", "app-secret-real-meta")

    # Firmado con WHATSAPP_TOKEN -> 401
    r_tok = app_cliente.post(
        f"{API}/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": _firmar("token-de-acceso-no-es-app-secret", body)},
    )
    assert r_tok.status_code == 401
    assert r_tok.json()["error"]["code"] == "FIRMA_INVALIDA"

    # Firmado con WHATSAPP_APP_SECRET -> 200
    r_ok = app_cliente.post(
        f"{API}/webhooks/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": _firmar("app-secret-real-meta", body)},
    )
    assert r_ok.status_code == 200, r_ok.text

    # Cuerpo alterado -> 401
    r_tamper = app_cliente.post(
        f"{API}/webhooks/whatsapp",
        content=body + b" ",
        headers={"X-Hub-Signature-256": _firmar("app-secret-real-meta", body)},
    )
    assert r_tamper.status_code == 401

    # Cabecera con bytes no-ASCII (latin-1) -> 401 (no 500)
    r_non_ascii = app_cliente.post(
        f"{API}/webhooks/whatsapp",
        content=body,
        headers=httpx.Headers([(b"X-Hub-Signature-256", b"sha256=" + (b"\xf1" * 64))]),
    )
    assert r_non_ascii.status_code == 401

    # > 1 MiB -> 413 PAYLOAD_MUY_GRANDE
    grande = b"x" * (1024 * 1024 + 64)
    r_413 = app_cliente.post(
        f"{API}/webhooks/whatsapp",
        content=grande,
        headers={"X-Hub-Signature-256": _firmar("app-secret-real-meta", grande)},
    )
    assert r_413.status_code == 413
    assert r_413.json()["error"]["code"] == "PAYLOAD_MUY_GRANDE"


# ============================================================================
# 3. Estados de entrega append-only, sin PII, idempotencia, error 190
# ============================================================================
def test_webhook_estados_entrega_append_only_idempotente_y_error_190(
    app_cliente, empresa_a, monkeypatch
):
    integ = _crear_integracion_wa(
        app_cliente, empresa_a, phone_number_id="55500011122", waba_id="88800011122"
    )
    secret = "app-secret-estados-wa"
    monkeypatch.setattr(settings, "whatsapp_app_secret", secret)

    ahora = int(datetime.now(timezone.utc).timestamp())
    antiguo = ahora - (48 * 3600)  # > 24 h: debe omitirse del metadata

    def _post(payload: dict):
        raw = json.dumps(payload).encode("utf-8")
        return app_cliente.post(
            f"{API}/webhooks/whatsapp",
            content=raw,
            headers={"X-Hub-Signature-256": _firmar(secret, raw)},
        )

    # 1) Ciclo sent -> delivered -> read + mensaje entrante (ignorado) + failed(131026)
    payload_1 = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "88800011122",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "55500011122"},
                            "messages": [
                                {
                                    "id": "wamid.INCOMING.1",
                                    "from": "56999887766",
                                    "type": "text",
                                    "text": {"body": "Hola este texto es PII y no se guarda"},
                                }
                            ],
                            "statuses": [
                                {
                                    "id": "wamid.OUT.1",
                                    "status": "sent",
                                    "timestamp": str(ahora),
                                    "recipient_id": "56999887766",
                                },
                                {
                                    "id": "wamid.OUT.1",
                                    "status": "delivered",
                                    "timestamp": str(ahora + 2),
                                    "recipient_id": "56999887766",
                                },
                                {
                                    "id": "wamid.OUT.1",
                                    "status": "read",
                                    "timestamp": str(antiguo),
                                    "recipient_id": "56999887766",
                                },
                                {
                                    "id": "wamid.OUT.2",
                                    "status": "failed",
                                    "timestamp": str(ahora + 5),
                                    "recipient_id": "56911223344",
                                    "errors": [
                                        {
                                            "code": 131026,
                                            "title": "Message undeliverable",
                                            "error_data": {"details": "PII teléfono 56911223344"},
                                        }
                                    ],
                                },
                            ],
                        },
                    }
                ],
            }
        ],
    }
    r1 = _post(payload_1)
    assert r1.status_code == 200, r1.text
    assert r1.json()["registrados"] == 4

    # Reenvío idéntico: 100% idempotente (0 nuevos, 4 duplicados)
    r_dup = _post(payload_1)
    assert r_dup.status_code == 200, r_dup.text
    assert r_dup.json()["registrados"] == 0
    assert r_dup.json()["duplicados"] == 4

    cid = uuid.UUID(empresa_a["company_id"])
    iid = uuid.UUID(integ["id"])
    with worker_session(company_id=cid) as db:
        filas = list(
            db.scalars(
                select(Actividad)
                .where(
                    Actividad.company_id == cid,
                    Actividad.entidad_tipo == "integracion",
                    Actividad.entidad_id == iid,
                    Actividad.plataforma == "whatsapp",
                )
                .order_by(Actividad.id.asc())
            )
        )
        # Filtrar filas de estados de entrega (excluir creación/actualización del router)
        estados_filas = [f for f in filas if (f.meta or {}).get("wamid")]
        assert len(estados_filas) == 4
        assert [(f.meta["wamid"], f.meta["status"]) for f in estados_filas] == [
            ("wamid.OUT.1", "sent"),
            ("wamid.OUT.1", "delivered"),
            ("wamid.OUT.1", "read"),
            ("wamid.OUT.2", "failed"),
        ]
        # Sin PII ni texto ni error_data en ninguna fila de actividad
        for f in filas:
            serializado = json.dumps(f.meta or {}) + (f.descripcion or "")
            assert "56999887766" not in serializado
            assert "56911223344" not in serializado
            assert "Hola este texto es PII" not in serializado
            assert "error_data" not in serializado
            assert "wamid.INCOMING.1" not in serializado
        # Timestamp < 24 h se guarda como int; > 24 h se omite
        assert estados_filas[0].meta["timestamp"] == ahora
        assert "timestamp" not in estados_filas[2].meta
        assert estados_filas[3].meta["error_codes"] == [131026]

    # 2) Error 190 -> marca integración con_error + alerta CREDENCIAL_EXPIRADA deduplicada
    for suffix in ("A", "B"):
        payload_190 = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "88800011122",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "55500011122"},
                                "statuses": [
                                    {
                                        "id": f"wamid.ERR190.{suffix}",
                                        "status": "failed",
                                        "timestamp": str(ahora + 10),
                                        "errors": [{"code": 190, "title": "Invalid OAuth"}],
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }
        r190 = _post(payload_190)
        assert r190.status_code == 200, r190.text

    with worker_session(company_id=cid) as db:
        integ_db = db.get(Integracion, iid)
        assert integ_db is not None
        assert integ_db.estado == "con_error"
        alertas = list(
            db.scalars(
                select(Alerta).where(
                    Alerta.company_id == cid,
                    Alerta.plataforma == "whatsapp",
                    Alerta.resuelta_at.is_(None),
                    Alerta.titulo.like("CREDENCIAL_EXPIRADA%"),
                )
            )
        )
        assert len(alertas) == 1
        assert alertas[0].severidad == "alta"
        assert alertas[0].origen == "integracion"


# ============================================================================
# 4. Unicidad cross-company + _webhooks_estado
# ============================================================================
def test_unicidad_phone_number_id_entre_empresas_y_estado_webhook(
    app_cliente, empresa_a, empresa_b, monkeypatch
):
    _crear_integracion_wa(
        app_cliente, empresa_a, phone_number_id="77711122233", waba_id="66611122233"
    )
    r_dup = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_b["headers"],
        json={
            "tipo": "whatsapp",
            "config": {"phone_number_id": "77711122233", "waba_id": "66699988877"},
            "credenciales": {"access_token": "EAAG-otra-empresa"},
        },
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "IDENTIFICADOR_WA_EN_USO"

    # _webhooks_estado exige verify_token + app_secret + integración activa + phone_number_id/waba_id
    monkeypatch.setattr(settings, "whatsapp_verify_token", "vt-ok")
    monkeypatch.setattr(settings, "whatsapp_app_secret", "")
    r_logs_off = app_cliente.get(f"{API}/integraciones/logs", headers=empresa_a["headers"])
    assert r_logs_off.status_code == 200
    wa_wh_off = next(w for w in r_logs_off.json()["webhooks"] if w["canal"] == "whatsapp")
    assert wa_wh_off["activo"] is False

    monkeypatch.setattr(settings, "whatsapp_app_secret", "app-sec-ok")
    r_logs_on = app_cliente.get(f"{API}/integraciones/logs", headers=empresa_a["headers"])
    assert r_logs_on.status_code == 200
    wa_wh_on = next(w for w in r_logs_on.json()["webhooks"] if w["canal"] == "whatsapp")
    assert wa_wh_on["activo"] is True


# ============================================================================
# 5. verificar_conexion_whatsapp (MockTransport)
# ============================================================================
def test_verificar_conexion_whatsapp_ok_sin_plantilla_y_errores(caplog):
    secreto = "EAAG-TOKEN-SUPER-SECRETO-NO-FILTRAR"

    def _handler_ok(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v23.0/98765432101/message_templates"
        assert request.headers["Authorization"] == f"Bearer {secreto}"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"name": "alerta_acredittia", "status": "APPROVED", "language": "es_CL"},
                    {"name": "borrador_pendiente", "status": "PENDING", "language": "es_CL"},
                ]
            },
        )

    tr_ok = httpx.MockTransport(_handler_ok)

    # Sin template_alerta configurada -> listo para conectar
    n, msg = verificar_conexion_whatsapp("98765432101", secreto, None, transport=tr_ok)
    assert n == 2
    assert msg == "Conexión válida, sin plantilla configurada"

    # Con template_alerta aprobada
    n2, msg2 = verificar_conexion_whatsapp(
        "98765432101", secreto, "alerta_acredittia", transport=tr_ok
    )
    assert n2 == 2
    assert "alerta_acredittia" in msg2

    # Con template_alerta pendiente -> RuntimeError
    with pytest.raises(RuntimeError, match="no está aprobada"):
        verificar_conexion_whatsapp(
            "98765432101", secreto, "borrador_pendiente", transport=tr_ok
        )

    # HTTP 401 -> CredencialError CREDENCIAL_EXPIRADA sin filtrar token
    tr_401 = httpx.MockTransport(lambda req: httpx.Response(401, json={"error": {"message": "bad"}}))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(CredencialError) as exc401:
            verificar_conexion_whatsapp("98765432101", secreto, None, transport=tr_401)
    assert "CREDENCIAL_EXPIRADA" in str(exc401.value)
    assert secreto not in str(exc401.value)
    assert secreto not in caplog.text

    # HTTP 400 con Meta code 190 -> CredencialError CREDENCIAL_EXPIRADA sin filtrar token
    tr_400_190 = httpx.MockTransport(
        lambda req: httpx.Response(400, json={"error": {"code": 190, "message": "Expired"}})
    )
    with pytest.raises(CredencialError) as exc190:
        verificar_conexion_whatsapp("98765432101", secreto, None, transport=tr_400_190)
    assert "CREDENCIAL_EXPIRADA" in str(exc190.value)
    assert secreto not in str(exc190.value)


# ============================================================================
# 6. enviar_whatsapp — payload, orden params, sin plantilla, permanentes vs transitorios
# ============================================================================
def test_enviar_whatsapp_payload_y_sin_plantilla(app_cliente, empresa_a):
    # Sin template_alerta: NO hace HTTP y retorna limpio
    llamadas: list[httpx.Request] = []
    tr_no_call = httpx.MockTransport(lambda req: (llamadas.append(req), httpx.Response(200))[1])
    _crear_integracion_wa(app_cliente, empresa_a, template_alerta=None)
    res_sin = enviar_whatsapp(
        empresa_a["company_id"],
        "alerta_critica",
        "+56912345678",
        titulo="Documento vencido",
        resumen="Licencia venció ayer",
        transport=tr_no_call,
    )
    assert res_sin == {"ok": False, "motivo": "sin_plantilla_configurada"}
    assert llamadas == []

    # Configurar template_alerta y template_params en orden personalizado
    r_list = app_cliente.get(f"{API}/integraciones", headers=empresa_a["headers"])
    iid = r_list.json()["items"][0]["id"]
    r_patch = app_cliente.patch(
        f"{API}/integraciones/{iid}",
        headers=empresa_a["headers"],
        json={
            "config": {
                "template_alerta": "aviso_vencimiento_v1",
                "template_lang": "es_CL",
                "template_params": ["resumen", "empresa", "evento"],
            }
        },
    )
    assert r_patch.status_code == 200, r_patch.text

    capturado: dict = {}

    def _handler_send(request: httpx.Request) -> httpx.Response:
        capturado["url"] = str(request.url)
        capturado["auth"] = request.headers["Authorization"]
        capturado["json"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"messages": [{"id": "wamid.SENT.OK.1"}]})

    res_ok = enviar_whatsapp(
        empresa_a["company_id"],
        "vencimiento_7",
        "+56 9 1234-5678",
        titulo="Licencia por vencer",
        resumen="Vence en 5 días",
        transport=httpx.MockTransport(_handler_send),
    )
    assert res_ok == {"ok": True, "wamid": "wamid.SENT.OK.1"}
    assert capturado["url"] == "https://graph.facebook.com/v23.0/10987654321/messages"
    assert capturado["auth"] == "Bearer EAAG-wa-token-secreto-999"
    body = capturado["json"]
    assert body["messaging_product"] == "whatsapp"
    assert body["to"] == "56912345678"  # sin '+'
    assert body["template"]["name"] == "aviso_vencimiento_v1"
    assert body["template"]["language"] == {"code": "es_CL"}
    params = body["template"]["components"][0]["parameters"]
    assert [p["text"] for p in params] == [
        "Vence en 5 días",
        "Transportes Alfa SpA",
        "Licencia por vencer",
    ]


def test_enviar_whatsapp_errores_permanentes_y_transitorios(app_cliente, empresa_a):
    integ = _crear_integracion_wa(app_cliente, empresa_a)
    cid = uuid.UUID(empresa_a["company_id"])
    iid = uuid.UUID(integ["id"])

    # Errores permanentes NO lanzan excepción
    for http_code, meta_code in [(400, 131026), (400, 132000), (403, None)]:
        body = {"error": {"code": meta_code}} if meta_code else {"error": {"message": "forbidden"}}
        tr = httpx.MockTransport(lambda req, sc=http_code, b=body: httpx.Response(sc, json=b))
        res = enviar_whatsapp(
            empresa_a["company_id"], "alerta_critica", "+56912345678", titulo="T", transport=tr
        )
        assert res["ok"] is False

    # Error 190 (en 400) NO lanza, marca con_error y crea alerta CREDENCIAL_EXPIRADA
    tr_190 = httpx.MockTransport(
        lambda req: httpx.Response(400, json={"error": {"code": 190, "message": "Invalid token"}})
    )
    res_190 = enviar_whatsapp(
        empresa_a["company_id"], "alerta_critica", "+56912345678", titulo="T", transport=tr_190
    )
    assert res_190["ok"] is False
    assert res_190["motivo"] == "credencial_expirada"

    with worker_session(company_id=cid) as db:
        integ_db = db.get(Integracion, iid)
        assert integ_db is not None and integ_db.estado == "con_error"
        # Reactivar para probar 401 y errores transitorios
        integ_db.estado = "activa"
        db.commit()

    # HTTP 401 tampoco lanza y no duplica la alerta abierta CREDENCIAL_EXPIRADA
    tr_401 = httpx.MockTransport(lambda req: httpx.Response(401, json={"error": {"message": "unauth"}}))
    res_401 = enviar_whatsapp(
        empresa_a["company_id"], "alerta_critica", "+56912345678", titulo="T", transport=tr_401
    )
    assert res_401["ok"] is False
    assert res_401["motivo"] == "credencial_expirada"

    with worker_session(company_id=cid) as db:
        alertas = list(
            db.scalars(
                select(Alerta).where(
                    Alerta.company_id == cid,
                    Alerta.plataforma == "whatsapp",
                    Alerta.resuelta_at.is_(None),
                    Alerta.titulo.like("CREDENCIAL_EXPIRADA%"),
                )
            )
        )
        assert len(alertas) == 1
        integ_db = db.get(Integracion, iid)
        integ_db.estado = "activa"
        db.commit()

    # Errores transitorios SÍ lanzan WhatsappTransientError
    for http_code, meta_code in [(429, None), (400, 130429), (400, 80007), (503, None)]:
        body = {"error": {"code": meta_code}} if meta_code else {"error": {"message": "retry"}}
        tr = httpx.MockTransport(lambda req, sc=http_code, b=body: httpx.Response(sc, json=b))
        with pytest.raises(WhatsappTransientError):
            enviar_whatsapp(
                empresa_a["company_id"], "alerta_critica", "+56912345678", titulo="T", transport=tr
            )

    def _timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout simulado")

    with pytest.raises(WhatsappTransientError):
        enviar_whatsapp(
            empresa_a["company_id"],
            "alerta_critica",
            "+56912345678",
            titulo="T",
            transport=httpx.MockTransport(_timeout),
        )


# ============================================================================
# 7. despachar_alerta_whatsapp + vencimientos + certificación laboral
# ============================================================================
def test_despachar_alerta_whatsapp_preferencias_arco_dedup_y_sync_fallida(
    app_cliente, empresa_a, contrato_a, monkeypatch, caplog
):
    _crear_integracion_wa(
        app_cliente,
        empresa_a,
        destinatarios=["+56911112222"],
    )
    cid = uuid.UUID(empresa_a["company_id"])
    contrato_id = uuid.UUID(contrato_a["id"])

    cola: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        jobs_mod, "enqueue", lambda nombre, **kw: cola.append((nombre, kw))
    )

    jefe = crear_contract_admin(
        app_cliente, empresa_a, contrato_a["id"], email="jefe.wa@empresa.cl"
    )
    cola.clear()

    # Crear 4 trabajadores: activo válido, teléfono inválido, anonimizado, baja
    with worker_session(company_id=cid) as db:
        s_ok = Sujeto(
            company_id=cid,
            contrato_id=contrato_id,
            tipo="trabajador",
            estado="ok",
            nombre="Juan Activo",
            rut=rut_valido(101),
            telefono="+56 9 3333-4444",
        )
        s_bad = Sujeto(
            company_id=cid,
            contrato_id=contrato_id,
            tipo="trabajador",
            estado="ok",
            nombre="Pedro Tel Malo",
            rut=rut_valido(102),
            telefono="no-es-telefono",
        )
        s_anon = Sujeto(
            company_id=cid,
            contrato_id=contrato_id,
            tipo="trabajador",
            estado="ok",
            nombre="Anonimizado",
            rut=rut_valido(103),
            telefono="+56955556666",
            anonimizado_at=datetime.now(timezone.utc),
        )
        s_baja = Sujeto(
            company_id=cid,
            contrato_id=contrato_id,
            tipo="trabajador",
            estado="baja",
            nombre="De Baja",
            rut=rut_valido(104),
            telefono="+56977778888",
        )
        db.add_all([s_ok, s_bad, s_anon, s_baja])
        db.commit()
        sids = [s_ok.id, s_bad.id, s_anon.id, s_baja.id]

        # 1) Por defecto canal_whatsapp es False -> 0 envíos
        n0 = despachar_alerta_whatsapp(
            db, cid, "alerta_critica", "Título", "Desc", contrato_id=contrato_id, sujeto_ids=sids
        )
        assert n0 == 0
        assert cola == []

        # 2) Override por usuario (jefe de contrato) habilita canal_whatsapp para su contrato
        db.add(
            NotificacionPreferencia(
                company_id=cid,
                user_id=uuid.UUID(jefe["user_id"]),
                evento="alerta_critica",
                canal_email=True,
                canal_whatsapp=True,
            )
        )
        db.commit()

        # Sin contrato_id no aplica el override de contract_admin
        assert (
            despachar_alerta_whatsapp(
                db, cid, "alerta_critica", "Sin contrato", "Desc", sujeto_ids=sids
            )
            == 0
        )

        # Con contrato_id sí aplica: envía a destinatario empresa + s_ok; omite s_bad (con log), s_anon y s_baja
        with caplog.at_level(logging.WARNING):
            n1 = despachar_alerta_whatsapp(
                db,
                cid,
                "alerta_critica",
                "Doc vencido",
                "Detalle",
                contrato_id=contrato_id,
                sujeto_ids=sids,
            )
        assert n1 == 2
        assert all("destino_e164" not in kw for _, kw in cola)
        assert cola[0][1].get("destinatario_idx") == 0
        assert cola[1][1].get("sujeto_id") == str(s_ok.id)
        assert "Teléfono WhatsApp inválido omitido" in caplog.text

        # 3) sync_fallida con plataforma_origen="whatsapp" se omite siempre (evita bucle)
        db.add(
            NotificacionPreferencia(
                company_id=cid,
                user_id=None,
                evento="sync_fallida",
                canal_email=True,
                canal_whatsapp=True,
            )
        )
        db.commit()
        assert (
            despachar_alerta_whatsapp(
                db,
                cid,
                "sync_fallida",
                "Fallo sync WA",
                "Error",
                plataforma_origen="whatsapp",
            )
            == 0
        )

        # 4) Deduplicación en _emitir_alerta_vencimiento con área de 3 encargados (cero triple fan-out)
        cola.clear()
        contrato_db = db.get(Contrato, contrato_id)
        contrato_db.alertas_config = {
            "areas": [
                {
                    "id": "acr",
                    "nombre": "Acreditación",
                    "keywords": ["licencia"],
                    "encargados": [
                        {"nombre": "E1", "email": "e1@empresa.cl"},
                        {"nombre": "E2", "email": "e2@empresa.cl"},
                        {"nombre": "E3", "email": "e3@empresa.cl"},
                    ],
                }
            ]
        }
        doc = Documento(
            company_id=cid,
            contrato_id=contrato_id,
            sujeto_id=None,
            titulo="Licencia de conducir",
            estado_calc="venc",
            vence=date.today() - timedelta(days=2),
            obligatorio=True,
        )
        db.add(doc)
        db.commit()

        cache_wa: set = set()
        _emitir_alerta_vencimiento(db, doc, contrato_db, enviados_wa=cache_wa)
        wa_calls = [kw for nombre, kw in cola if nombre == "enviar_whatsapp"]
        assert len(wa_calls) == 1
        assert "destino_e164" not in wa_calls[0]
        assert wa_calls[0].get("destinatario_idx") == 0

        # 5) notificar_evento_certificacion_laboral encola enviar_email y despacha WhatsApp con evento mapeado
        cola.clear()
        db.add(
            NotificacionPreferencia(
                company_id=cid,
                user_id=None,
                evento="doc_rechazado",
                canal_email=True,
                canal_whatsapp=True,
            )
        )
        db.commit()
        notificar_evento_certificacion_laboral(
            db,
            contrato_id,
            "Marzo 2026",
            "F30-1",
            "observar",
            detalle="Falta timbre",
            destinatario_email="rrhh@empresa.cl",
        )
        email_calls = [kw for nombre, kw in cola if nombre == "enviar_email"]
        wa_cert_calls = [kw for nombre, kw in cola if nombre == "enviar_whatsapp"]
        assert len(email_calls) == 1
        assert email_calls[0]["to_email"] == "rrhh@empresa.cl"
        assert len(wa_cert_calls) == 1
        assert wa_cert_calls[0]["evento"] == "doc_rechazado"


# ============================================================================
# 8. config.py — Validación de WHATSAPP_APP_SECRET en producción y helpers
# ============================================================================
def test_config_produccion_whatsapp_secret_vs_token(monkeypatch):
    for k in (
        "APP_ENV",
        "CLOUD_PROVIDER",
        "STORAGE_BACKEND",
        "JWE_BACKEND",
        "SECRET_BACKEND",
        "SEED_DEMO_ENABLED",
        "AUTH_DEV_RESET_TOKEN_ENABLED",
        "DB_RLS_ENABLED",
        "DB_APPLY_SCHEMA_ON_START",
        "WHATSAPP_TOKEN",
        "WHATSAPP_APP_SECRET",
    ):
        monkeypatch.delenv(k, raising=False)
    base = dict(
        app_env="production",
        cloud_provider="azure",
        azure_storage_account="acredittiablobs",
        azure_keyvault_url="https://acredittia-kv.vault.azure.net/",
        jwt_secret="clave-produccion-segura-con-mas-de-32-bytes!",
        arco_hmac_secret="clave-arco-produccion-distinta-y-32-bytes!",
        evidence_signing_key="clave-evidencia-independiente-de-prueba-32-bytes",
        payment_provider="none",
        ia_backend="gemini",
        gemini_api_key="clave-gemini-prod-test",
        seed_demo_enabled=False,
        auth_dev_reset_token_enabled=False,
        db_rls_enabled=True,
        db_apply_schema_on_start=False,
    )
    # Producción sin variables WhatsApp -> válido (canal opcional)
    ok_sin_wa = Settings(_env_file=None, **base)
    assert ok_sin_wa.whatsapp_app_secret == ""

    # Producción con valores distintos -> válido
    ok_distintos = Settings(
        _env_file=None,
        **base,
        whatsapp_token="EAAG-access-token",
        whatsapp_app_secret="meta-app-secret-diferente",
    )
    assert ok_distintos.whatsapp_app_secret == "meta-app-secret-diferente"

    # Producción con whatsapp_app_secret == whatsapp_token -> ValidationError
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            **base,
            whatsapp_token="mismo-valor",
            whatsapp_app_secret="mismo-valor",
        )


def test_helpers_e164_y_mapeo_eventos():
    assert normalizar_e164("+56 9 1234-5678") == "+56912345678"
    assert normalizar_e164("(+56) 9 8765 4321") == "+56987654321"
    assert normalizar_e164("56912345678") is None
    assert normalizar_e164("+012345678") is None
    assert normalizar_evento_notificable("alerta_por_area") == "alerta_critica"
    assert normalizar_evento_notificable("observar") == "doc_rechazado"
    assert normalizar_evento_notificable("cierre") == "estado_semanal"
    assert normalizar_evento_notificable("vencimiento_documento") == "vencimiento_30"
    assert normalizar_evento_notificable("reporte_programado") == "estado_semanal"
    assert normalizar_evento_notificable("vencimiento_7") == "vencimiento_7"
    set_whatsapp_transport_factory(None)


# ============================================================================
# 8. WhatsappConector vía POST /integraciones/{id}/sync
# ============================================================================
def test_whatsapp_conector_sync_endpoint_ok_401_y_error_190(app_cliente, empresa_a):
    cid = uuid.UUID(empresa_a["company_id"])
    token_wa = "EAAG-wa-conector-secreto-777"
    integ = _crear_integracion_wa(
        app_cliente,
        empresa_a,
        phone_number_id="55500011122",
        waba_id="77700011122",
        access_token=token_wa,
        template_alerta="alerta_acredittia",
    )
    iid = uuid.UUID(integ["id"])

    try:
        # 1. 200 con plantilla aprobada configurada
        def handler_ok(req: httpx.Request) -> httpx.Response:
            assert req.headers.get("Authorization") == f"Bearer {token_wa}"
            return httpx.Response(
                200,
                json={"data": [{"name": "alerta_acredittia", "status": "APPROVED"}]},
            )

        set_whatsapp_transport_factory(lambda: httpx.MockTransport(handler_ok))
        r1 = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
        assert r1.status_code in (200, 202), r1.text
        with worker_session(company_id=cid) as db:
            assert db.get(Integracion, iid).estado == "activa"
            log1 = db.scalars(
                select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
            ).first()
            assert log1 is not None and log1.status == "exito" and log1.registros_procesados == 1

        # 2. 200 sin template_alerta configurado -> listo para conectar, sin error
        r_patch = app_cliente.patch(
            f"{API}/integraciones/{iid}",
            headers=empresa_a["headers"],
            json={"config": {"phone_number_id": "55500011122", "waba_id": "77700011122", "template_alerta": None}},
        )
        assert r_patch.status_code == 200, r_patch.text
        set_whatsapp_transport_factory(
            lambda: httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    json={
                        "data": [
                            {"name": "tpl_uno", "status": "APPROVED"},
                            {"name": "tpl_dos", "status": "APPROVED"},
                        ]
                    },
                )
            )
        )
        r2 = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
        assert r2.status_code in (200, 202), r2.text
        with worker_session(company_id=cid) as db:
            assert db.get(Integracion, iid).estado == "activa"
            log2 = db.scalars(
                select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
            ).first()
            assert log2 is not None and log2.status == "exito" and log2.registros_procesados == 2

        # 3. HTTP 400 con error Meta 190 -> con_error + Alerta CREDENCIAL_EXPIRADA sin filtrar token
        set_whatsapp_transport_factory(
            lambda: httpx.MockTransport(
                lambda _req: httpx.Response(
                    400,
                    json={"error": {"message": "Invalid OAuth access token", "type": "OAuthException", "code": 190}},
                )
            )
        )
        r3 = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
        assert r3.status_code in (200, 202), r3.text
        with worker_session(company_id=cid) as db:
            assert db.get(Integracion, iid).estado == "con_error"
            log3 = db.scalars(
                select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
            ).first()
            assert log3 is not None and log3.status == "error"
            assert token_wa not in (log3.mensaje or "")
            alertas = db.scalars(
                select(Alerta).where(Alerta.company_id == cid, Alerta.plataforma == "whatsapp")
            ).all()
            assert any("CREDENCIAL_EXPIRADA" in a.titulo for a in alertas)
            assert all(token_wa not in (a.descripcion or "") for a in alertas)

        # 4. HTTP 401 -> con_error + Alerta CREDENCIAL_EXPIRADA sin filtrar token
        r_act = app_cliente.patch(
            f"{API}/integraciones/{iid}",
            headers=empresa_a["headers"],
            json={"estado": "activa"},
        )
        assert r_act.status_code == 200, r_act.text
        set_whatsapp_transport_factory(
            lambda: httpx.MockTransport(lambda _req: httpx.Response(401, json={"error": {"message": "Unauthorized"}}))
        )
        r4 = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
        assert r4.status_code in (200, 202), r4.text
        with worker_session(company_id=cid) as db:
            assert db.get(Integracion, iid).estado == "con_error"
            log4 = db.scalars(
                select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
            ).first()
            assert log4 is not None and log4.status == "error"
            assert token_wa not in (log4.mensaje or "")
            alertas = db.scalars(
                select(Alerta).where(Alerta.company_id == cid, Alerta.plataforma == "whatsapp")
            ).all()
            assert sum(1 for a in alertas if "CREDENCIAL_EXPIRADA" in a.titulo) >= 2
            assert all(token_wa not in (a.descripcion or "") for a in alertas)
    finally:
        set_whatsapp_transport_factory(None)

    # Sanitización de parámetros (saltos de línea -> Meta 132018 y redacción de RUT)
    from app.services.platform.whatsapp import _sanitizar_parametro_wa

    assert "\n" not in _sanitizar_parametro_wa("Linea 1\n\tLinea 2   12.345.678-5", 100, "-")
    assert "12.345.678-5" not in _sanitizar_parametro_wa("Trabajador 12.345.678-5 alerta", 100, "-")

    # Clave desconocida en config de WhatsApp -> 400 CONFIG_INVALIDA
    r_bad_cfg = app_cliente.patch(
        f"{API}/integraciones/{iid}",
        headers=empresa_a["headers"],
        json={"config": {"access_token": "no-permitido"}},
    )
    assert r_bad_cfg.status_code == 400, r_bad_cfg.text


def test_whatsapp_template_params_vacio_y_sujeto_id_toctou_y_privacidad_areas(
    app_cliente, empresa_a, contrato_a, monkeypatch
):
    """Regresión: template_params=[] envía 0 params, sujeto anonimizado tras encolar se omite y áreas no filtran datos médicos."""
    from datetime import date, datetime, timedelta, timezone
    from app.models import Documento, NotificacionPreferencia, Sujeto
    from app.services.platform import jobs as jobs_mod
    from app.services.platform.whatsapp import enviar_whatsapp

    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])
    integ = _crear_integracion_wa(
        app_cliente,
        empresa_a,
        phone_number_id="55599900011",
        waba_id="88899900011",
        template_alerta="hello_world",
        template_params=[],
        destinatarios=["+56944445555"],
    )
    assert app_cliente.patch(
        f"{API}/integraciones/{integ['id']}",
        headers=empresa_a["headers"],
        json={"estado": "activa"},
    ).status_code == 200

    # 1) template_params=[] -> components=[] (no sobrescrito a 3 params)
    enviados_http: list[dict] = []

    def _cap(req: httpx.Request) -> httpx.Response:
        enviados_http.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"messages": [{"id": "wamid.ZERO_PARAMS"}]})

    r0 = enviar_whatsapp(
        company_id=str(cid),
        evento="alerta_critica",
        destinatario_idx=0,
        titulo="Alerta",
        resumen="Resumen",
        transport=httpx.MockTransport(_cap),
    )
    assert r0["ok"] is True
    assert enviados_http[0]["to"] == "56944445555"
    assert enviados_http[0]["template"]["components"] == []

    # 2) TOCTOU ARCO+: sujeto anonimizado antes de ejecutar enviar_whatsapp no envía
    with worker_session(company_id=cid) as db:
        s_anon = Sujeto(
            company_id=cid,
            contrato_id=c_id,
            tipo="trabajador",
            nombre="Anónimo",
            rut="91.222.333-4",
            telefono="+56977778888",
            estado="ok",
            anonimizado_at=datetime.now(timezone.utc),
        )
        db.add(s_anon)
        db.commit()
        s_anon_id = str(s_anon.id)

    enviados_http.clear()
    r_skip = enviar_whatsapp(
        company_id=str(cid),
        evento="alerta_critica",
        sujeto_id=s_anon_id,
        transport=httpx.MockTransport(_cap),
    )
    assert r_skip == {"ok": False, "motivo": "sujeto_omitido"}
    assert enviados_http == []

    # 3) Alertas segmentadas por área en contratos.py NO envían títulos médicos ni nombres a WhatsApp
    with worker_session(company_id=cid) as db:
        db.add(
            NotificacionPreferencia(
                company_id=cid,
                user_id=None,
                evento="alerta_critica",
                canal_email=True,
                canal_whatsapp=True,
            )
        )
        s_trab = Sujeto(
            company_id=cid,
            contrato_id=c_id,
            tipo="trabajador",
            nombre="Juan Perez Privado",
            rut="12.345.678-5",
            estado="ok",
        )
        db.add(s_trab)
        db.flush()
        db.add(
            Documento(
                company_id=cid,
                contrato_id=None,
                sujeto_id=s_trab.id,
                titulo="Examen Preocupacional Audiometria",
                estado_calc="venc",
                vence=date.today() - timedelta(days=1),
                obligatorio=True,
            )
        )
        db.commit()

    cola: list[tuple[str, dict]] = []
    monkeypatch.setattr(jobs_mod, "enqueue", lambda nombre, **kw: cola.append((nombre, kw)))
    r_seg = app_cliente.post(
        f"{API}/contratos/{c_id}/alertas-ia/enviar",
        headers=empresa_a["headers"],
    )
    assert r_seg.status_code == 200, r_seg.text
    wa_calls = [kw for nombre, kw in cola if nombre == "enviar_whatsapp"]
    assert len(wa_calls) >= 1
    for kw in wa_calls:
        blob_txt = f"{kw.get('titulo', '')} {kw.get('resumen', '')}"
        assert "Audiometria" not in blob_txt
        assert "Preocupacional" not in blob_txt
        assert "Juan Perez Privado" not in blob_txt
        assert "destino_e164" not in kw
