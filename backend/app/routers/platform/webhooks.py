"""Webhooks entrantes: WhatsApp Business y pasarela de pagos (§16 y §17).

Estos endpoints son **públicos pero firmados**. No usan `get_current_user` ni
`get_company_id`, y eso es correcto: son un canal servidor-a-servidor. Quien
llama es Meta o la pasarela, no una persona con sesión, así que no hay token de
usuario que presentar ni empresa en el contexto del request. La autenticación es
la **firma HMAC-SHA256 del cuerpo exacto** con el secreto compartido; sin firma
válida no se lee el contenido ni se toca la base.

Por eso la sesión se abre con `worker_session(is_admin=True)`: la empresa se
deduce del contenido del webhook (el `phone_number_id` de WhatsApp, el
`gateway_ref` de la factura) y para poder deducirla hay que poder consultar
antes de saber de quién es la fila. Es el mismo razonamiento que `auth_session()`
en el login: sin tenant no hay forma de resolver el tenant. El alcance se acota
de inmediato —una vez identificada la empresa se filtra por su `company_id`— y
no se acepta ningún `company_id` que venga en el cuerpo.

Tres reglas de comportamiento:

* **La firma se compara con `hmac.compare_digest`**, nunca con `==`.
* **Sin secreto configurado se responde 503**, no se acepta el webhook. Un
  secreto vacío haría que cualquiera pudiera firmar.
* **Un error de negocio no es un 5xx.** Con la firma válida se responde 200
  aunque el contenido no aplique: la pasarela y Meta reintentan ante cualquier
  respuesta que no sea 2xx, y un reintento infinito por un evento que nunca va a
  poder procesarse es peor que registrarlo y seguir. La única excepción es la
  factura inexistente, que devuelve 404 (sin excepción hacia el cliente) porque
  ahí el reintento sí puede tener sentido para la pasarela.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import date, datetime, timezone

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ...config import settings
from ...database import worker_session
from ...models import Actividad, Alerta, Factura, Integracion, Suscripcion
from .suscripcion import sumar_mes

logger = logging.getLogger("acredittia.webhooks")

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

# Claves donde cada pasarela suele poner su identificador de transacción. Se
# aceptan varias porque el nombre cambia entre Transbank (buy_order) y Stripe
# (payment_intent), y la factura se localiza por `facturas.gateway_ref`.
CLAVES_REF = ("gateway_ref", "reference", "referencia", "buy_order",
              "payment_intent", "transaction_id", "token_ws", "id")

# Valores que indican pago rechazado. Un webhook de fallo no debe marcar la
# factura pagada.
ESTADOS_FALLIDOS = ("fallida", "failed", "rejected", "rechazado", "rechazada",
                    "declined", "canceled", "cancelled", "error")

# Valores que indican pago conciliado.
ESTADOS_PAGADOS = ("pagada", "paid", "succeeded", "success", "aprobado",
                   "aprobada", "authorized", "completed", "captured")


# ============================================================================
# Verificación de firma
# ============================================================================
def firma_hmac(secreto: str, cuerpo: bytes) -> str:
    """HMAC-SHA256 hexadecimal del cuerpo tal como llegó (sin reserializar)."""
    return hmac.new(secreto.encode("utf-8"), cuerpo, hashlib.sha256).hexdigest()


def firma_valida(secreto: str, cuerpo: bytes, recibida: str | None) -> bool:
    """Compara la firma recibida con la calculada, en tiempo constante.

    Se admite tanto `sha256=<hex>` (formato de Meta) como el hex a secas, que es
    lo que envían algunas pasarelas. La comparación es siempre
    `hmac.compare_digest`: un `==` sobre la firma filtra información por el
    tiempo de respuesta.
    """
    if not recibida:
        return False
    valor = recibida.strip()
    if "=" in valor:
        esquema, _, resto = valor.partition("=")
        if esquema.strip().lower() != "sha256":
            return False
        valor = resto.strip()
    return hmac.compare_digest(
        firma_hmac(secreto, cuerpo).encode("utf-8"),
        valor.lower().encode("utf-8"),
    )


def _exigir_firma(nombre_secreto: str, secreto: str, cuerpo: bytes,
                  recibida: str | None) -> None:
    """503 si no hay secreto configurado, 401 si la firma no valida."""
    if not secreto:
        logger.error("webhook rechazado: %s no está configurado", nombre_secreto)
        raise _respuesta_error(
            503, "WEBHOOK_NO_CONFIGURADO",
            "El canal de webhooks no está configurado en este entorno")
    if not firma_valida(secreto, cuerpo, recibida):
        logger.warning("webhook rechazado: firma inválida (%s bytes)", len(cuerpo))
        raise _respuesta_error(401, "FIRMA_INVALIDA",
                              "La firma del webhook no es válida")


class _ErrorWebhook(Exception):
    """Error con respuesta ya formada. Se traduce en el propio endpoint."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def respuesta(self) -> JSONResponse:
        return JSONResponse(
            status_code=self.status,
            content={"error": {"code": self.code, "message": self.message}})


def _respuesta_error(status: int, code: str, message: str) -> _ErrorWebhook:
    return _ErrorWebhook(status, code, message)


def _payload(cuerpo: bytes) -> dict:
    """Cuerpo como dict. Un JSON ilegible no es motivo para fallar el webhook."""
    try:
        datos = json.loads(cuerpo or b"{}")
    except ValueError:
        logger.warning("webhook con cuerpo no JSON (%s bytes)", len(cuerpo))
        return {}
    return datos if isinstance(datos, dict) else {}


# ============================================================================
# §16 — WhatsApp Business
# ============================================================================
_WA_SIG_RE = re.compile(r"^sha256=[0-9a-fA-F]{64}$", re.ASCII)
_MAX_WA_BODY_BYTES = 1024 * 1024  # 1 MiB
_WA_STATUS_PERMITIDOS = frozenset({"sent", "delivered", "read", "failed"})
_WA_MAX_TS_DESFASE_SEG = 24 * 3600


def _lock_key_wa_status(company_id, wamid: str, status: str) -> int:
    digest = hashlib.sha256(
        f"acredittia:wa_st:{company_id}:{wamid}:{status}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _integracion_whatsapp(
    db: Session,
    *,
    waba_id: str | None,
    phone_number_id: str | None,
) -> Integracion | None:
    """Resuelve una única integración activa o en error para `(waba_id, phone_number_id)`.

    Solo retorna una integración cuando existe exactamente una coincidencia
    (`len(matches) == 1`). Si vienen tanto `waba_id` como `config.waba_id`, se
    exige igualdad.
    """
    if phone_number_id and waba_id:
        matches = list(
            db.scalars(
                select(Integracion).where(
                    Integracion.tipo == "whatsapp",
                    Integracion.estado.in_(("activa", "con_error")),
                    Integracion.config["phone_number_id"].astext == phone_number_id,
                    Integracion.config["waba_id"].astext == waba_id,
                )
            )
        )
    elif phone_number_id:
        matches = list(
            db.scalars(
                select(Integracion).where(
                    Integracion.tipo == "whatsapp",
                    Integracion.estado.in_(("activa", "con_error")),
                    Integracion.config["phone_number_id"].astext == phone_number_id,
                )
            )
        )
    elif waba_id:
        matches = list(
            db.scalars(
                select(Integracion).where(
                    Integracion.tipo == "whatsapp",
                    Integracion.estado.in_(("activa", "con_error")),
                    Integracion.config["waba_id"].astext == waba_id,
                )
            )
        )
    else:
        return None
    if len(matches) != 1:
        return None
    return matches[0]


def _extraer_timestamp_wa(raw_ts: object) -> int | None:
    if raw_ts is None:
        return None
    try:
        ts_int = int(str(raw_ts).strip())
    except (ValueError, TypeError):
        return None
    ahora = int(datetime.now(timezone.utc).timestamp())
    if abs(ahora - ts_int) <= _WA_MAX_TS_DESFASE_SEG:
        return ts_int
    return None


def _extraer_error_codes_wa(errors: object) -> list[int]:
    codes: list[int] = []
    if not isinstance(errors, list):
        return codes
    for item in errors:
        if isinstance(item, dict) and item.get("code") is not None:
            try:
                codes.append(int(item["code"]))
            except (ValueError, TypeError):
                continue
    return codes


def _registrar_whatsapp(payload: dict) -> dict:
    """Registra estados de entrega de WhatsApp de forma append-only e idempotente.

    - Los mensajes entrantes de usuarios se ignoran (D5: nunca se persisten).
    - Solo se guardan `wamid`, `status`, `timestamp` (si está dentro de 24 h) y
      `error_codes` (`list[int]`). Nunca se guarda teléfono, texto ni `error_data`.
    - Deduplica `(wamid, status)` por `(company_id, integracion_id)` con
      `pg_advisory_xact_lock` + consulta de existencia.
    - Error `190` marca la integración `con_error` y crea alerta `CREDENCIAL_EXPIRADA`
      si no existe una abierta.
    """
    entradas = payload.get("entry")
    if not isinstance(entradas, list):
        return {"empresa_resuelta": False, "registrados": 0, "duplicados": 0}

    empresas_resueltas: set[str] = set()
    registrados = 0
    duplicados = 0

    # Fase 1 (solo lectura): resolver (company_id, integracion_id) por cada cambio.
    lotes: list[tuple[uuid.UUID, uuid.UUID, list[tuple[int, str, str, int | None, list[int]]]]] = []
    with worker_session(is_admin=True) as db:
        for entrada in entradas:
            if not isinstance(entrada, dict):
                continue
            raw_waba = entrada.get("id")
            waba_id = str(raw_waba).strip() if raw_waba is not None else ""
            waba_id = waba_id or None

            cambios = entrada.get("changes")
            if not isinstance(cambios, list):
                continue
            for cambio in cambios:
                if not isinstance(cambio, dict):
                    continue
                valor = cambio.get("value")
                if not isinstance(valor, dict):
                    continue
                # Mensajes entrantes se ignoran deliberadamente (D5).
                statuses = valor.get("statuses")
                if not isinstance(statuses, list) or not statuses:
                    continue

                meta_val = valor.get("metadata")
                raw_pid = (
                    meta_val.get("phone_number_id")
                    if isinstance(meta_val, dict)
                    else None
                )
                phone_number_id = str(raw_pid).strip() if raw_pid is not None else ""
                phone_number_id = phone_number_id or None

                integ = _integracion_whatsapp(
                    db, waba_id=waba_id, phone_number_id=phone_number_id
                )
                if integ is None:
                    logger.info(
                        "webhook whatsapp sin integración única asociada "
                        "(waba_id=%s, phone_number_id=%s, %s estados)",
                        waba_id,
                        phone_number_id,
                        len(statuses),
                    )
                    continue

                pendientes: list[tuple[int, str, str, int | None, list[int]]] = []
                for st in statuses:
                    if not isinstance(st, dict):
                        continue
                    wamid = str(st.get("id") or "").strip()
                    status = str(st.get("status") or "").strip().lower()
                    if not wamid or len(wamid) > 256 or status not in _WA_STATUS_PERMITIDOS:
                        continue
                    ts_val = _extraer_timestamp_wa(st.get("timestamp"))
                    error_codes = _extraer_error_codes_wa(st.get("errors"))
                    lock_key = _lock_key_wa_status(integ.company_id, wamid, status)
                    pendientes.append((lock_key, wamid, status, ts_val, error_codes))
                lotes.append((integ.company_id, integ.id, pendientes))

    # Fase 2: transacción y RLS aislados por empresa/cambio (sin rollback ni deadlocks cruzados).
    for cid, integ_id, pendientes in lotes:
        empresas_resueltas.add(str(cid))
        with worker_session(company_id=cid) as db:
            try:
                # Adquirir locks en orden ascendente dentro de esta empresa.
                for lock_key in sorted({item[0] for item in pendientes}):
                    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})

                hubo_error_190 = False
                reg_lote = 0
                dup_lote = 0
                for _lock_key, wamid, status, ts_val, error_codes in pendientes:
                    ya_existe = db.scalar(
                        text(
                            "SELECT 1 FROM actividad "
                            "WHERE company_id = :cid "
                            "AND entidad_tipo = 'integracion' "
                            "AND entidad_id = :iid "
                            "AND plataforma = 'whatsapp' "
                            "AND metadata->>'wamid' = :wamid "
                            "AND metadata->>'status' = :status "
                            "LIMIT 1"
                        ),
                        {
                            "cid": cid,
                            "iid": integ_id,
                            "wamid": wamid,
                            "status": status,
                        },
                    )
                    if ya_existe is not None:
                        dup_lote += 1
                        continue

                    meta_evento: dict = {
                        "wamid": wamid,
                        "status": status,
                        "error_codes": error_codes,
                    }
                    if ts_val is not None:
                        meta_evento["timestamp"] = ts_val

                    db.add(
                        Actividad(
                            company_id=cid,
                            user_id=None,
                            tipo="actualizacion",
                            modulo="integraciones",
                            descripcion=f"Estado de entrega WhatsApp: {status}",
                            entidad_tipo="integracion",
                            entidad_id=integ_id,
                            plataforma="whatsapp",
                            meta=meta_evento,
                        )
                    )
                    db.flush()
                    reg_lote += 1
                    if 190 in error_codes:
                        hubo_error_190 = True

                if hubo_error_190:
                    integ_tx = db.get(Integracion, integ_id)
                    if integ_tx is not None:
                        from ...services.platform.whatsapp import marcar_credencial_expirada_whatsapp
                        marcar_credencial_expirada_whatsapp(
                            db,
                            integ_tx,
                            "Meta reportó error 190 (token inválido o expirado).",
                        )
                db.commit()
                registrados += reg_lote
                duplicados += dup_lote
            except Exception:  # noqa: BLE001
                logger.exception("no se pudo registrar el evento de WhatsApp (company_id=%s)", cid)
                db.rollback()

    return {
        "empresa_resuelta": bool(empresas_resueltas),
        "registrado": registrados > 0,
        "registrados": registrados,
        "duplicados": duplicados,
    }


@router.get("/whatsapp")
def verificar_whatsapp(
    hub_mode: str | None = Query(None, alias="hub.mode"),
    hub_verify_token: str | None = Query(None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(None, alias="hub.challenge"),
):
    """Handshake de verificación de Meta.

    Meta llama una vez al configurar el webhook y espera el `hub.challenge`
    devuelto **en texto plano** (no JSON) con 200. Si el token no coincide se
    responde 403, que es lo que la plataforma interpreta como «no verificado».
    El token se compara en bytes UTF-8 con `hmac.compare_digest`.
    """
    esperado = settings.whatsapp_verify_token.strip()
    if not esperado:
        return _respuesta_error(
            503,
            "WEBHOOK_NO_CONFIGURADO",
            "WHATSAPP_VERIFY_TOKEN no está configurado",
        ).respuesta()
    if hub_mode != "subscribe" or not hmac.compare_digest(
        esperado.encode("utf-8"), (hub_verify_token or "").encode("utf-8")
    ):
        logger.warning("handshake de WhatsApp rechazado (mode=%s)", hub_mode)
        return _respuesta_error(
            403,
            "VERIFICACION_INVALIDA",
            "El token de verificación no coincide",
        ).respuesta()
    logger.info("handshake de WhatsApp verificado")
    return PlainTextResponse(hub_challenge or "")


@router.post("/whatsapp")
async def whatsapp_entrante(request: Request):
    """Recibe eventos de WhatsApp Business firmados por Meta con App Secret.

    - Verifica exclusivamente con `WHATSAPP_APP_SECRET` (nunca `WHATSAPP_TOKEN`).
    - Valida formato `^sha256=[0-9a-fA-F]{64}$` antes de leer el cuerpo.
    - Lee en streaming hasta 1 MiB (413 si excede).
    - Compara la firma en bytes UTF-8 con `hmac.compare_digest`.
    """
    secreto = settings.whatsapp_app_secret.strip()
    if not secreto:
        logger.error("webhook rechazado: WHATSAPP_APP_SECRET no está configurado")
        return _respuesta_error(
            503,
            "WEBHOOK_NO_CONFIGURADO",
            "El canal de webhooks no está configurado en este entorno",
        ).respuesta()

    firma_header = (request.headers.get("X-Hub-Signature-256") or "").strip()
    if not _WA_SIG_RE.fullmatch(firma_header):
        logger.warning("webhook whatsapp rechazado: cabecera X-Hub-Signature-256 inválida")
        return _respuesta_error(
            401, "FIRMA_INVALIDA", "La firma del webhook no es válida"
        ).respuesta()
    recibida_hex = firma_header.split("=", 1)[1].lower()

    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > _MAX_WA_BODY_BYTES:
            logger.warning(
                "webhook whatsapp rechazado: payload excede %s bytes",
                _MAX_WA_BODY_BYTES,
            )
            return _respuesta_error(
                413,
                "PAYLOAD_MUY_GRANDE",
                "El cuerpo del webhook excede el tamaño máximo permitido",
            ).respuesta()
        buf.extend(chunk)
    cuerpo = bytes(buf)

    esperada = firma_hmac(secreto, cuerpo)
    if not hmac.compare_digest(
        esperada.encode("utf-8"), recibida_hex.encode("utf-8")
    ):
        logger.warning("webhook whatsapp rechazado: firma inválida (%s bytes)", len(cuerpo))
        return _respuesta_error(
            401, "FIRMA_INVALIDA", "La firma del webhook no es válida"
        ).respuesta()

    payload = _payload(cuerpo)
    resultado = await run_in_threadpool(_registrar_whatsapp, payload)
    return {"received": True, **resultado}


# ============================================================================
# §17 — Conciliación de pagos
# ============================================================================
def _ref_de_pago(payload: dict) -> str | None:
    """Identificador de la transacción, buscando en las claves habituales.

    Se mira también dentro de `data`/`data.object`, que es donde Stripe anida el
    objeto del evento.
    """
    candidatos = [payload]
    data = payload.get("data")
    if isinstance(data, dict):
        candidatos.append(data)
        obj = data.get("object")
        if isinstance(obj, dict):
            candidatos.append(obj)
    for fuente in candidatos:
        for clave in CLAVES_REF:
            valor = fuente.get(clave)
            if isinstance(valor, (str, int)) and str(valor).strip():
                return str(valor).strip()
    return None


def _estado_de_pago(payload: dict) -> str:
    """`pagado`, `fallido` o `desconocido` a partir del cuerpo del webhook."""
    for clave in ("status", "estado", "event", "type", "tipo"):
        valor = payload.get(clave)
        if not isinstance(valor, str):
            continue
        v = valor.strip().lower()
        if any(f in v for f in ESTADOS_FALLIDOS):
            return "fallido"
        if any(p in v for p in ESTADOS_PAGADOS):
            return "pagado"
    # Sin estado explícito se asume conciliación: es lo que envía una pasarela
    # que solo notifica pagos exitosos.
    return "desconocido"


def _fecha_pago(payload: dict) -> datetime:
    valor = payload.get("pagada_at") or payload.get("paid_at")
    if isinstance(valor, str):
        try:
            fecha = datetime.fromisoformat(valor.replace("Z", "+00:00"))
            return (fecha if fecha.tzinfo
                    else fecha.replace(tzinfo=timezone.utc))
        except ValueError:
            logger.info("fecha de pago no interpretable: %r", valor)
    return datetime.now(timezone.utc)


def _conciliar(payload: dict) -> tuple[int, dict]:
    """Aplica el pago sobre la factura y su suscripción. Devuelve (status, cuerpo).

    Idempotente: una factura ya `pagada` se responde 200 sin cambios, porque las
    pasarelas reenvían el mismo evento cuando no reciben el 2xx a tiempo.
    """
    ref = _ref_de_pago(payload)
    if not ref:
        logger.warning("webhook de pagos sin referencia de transacción")
        return 200, {"received": True, "conciliado": False,
                     "motivo": "sin_referencia"}

    estado_pago = _estado_de_pago(payload)
    # is_admin=True: la factura se localiza por `gateway_ref`, que no dice de qué
    # empresa es. Ver la cabecera del módulo.
    with worker_session(is_admin=True) as db:
        f = db.scalar(select(Factura).where(Factura.gateway_ref == ref))
        if f is None:
            logger.warning("webhook de pagos: factura con gateway_ref=%s "
                           "no encontrada", ref)
            return 404, {"received": True, "conciliado": False,
                         "motivo": "factura_no_encontrada", "gateway_ref": ref}

        if f.estado == "pagada":
            logger.info("webhook de pagos: factura %s ya estaba pagada", f.id)
            return 200, {"received": True, "conciliado": True,
                         "sin_cambios": True, "factura_id": str(f.id),
                         "estado": f.estado}

        ahora = datetime.now(timezone.utc)
        if estado_pago == "fallido":
            # Un pago rechazado no marca la factura pagada ni reactiva nada. La
            # transición a `morosa` la decide el proceso de cobro, no el webhook:
            # aquí solo se refleja el rechazo en la factura.
            f.estado = "fallida"
            f.updated_at = ahora
            db.add(Actividad(
                company_id=f.company_id, user_id=None, tipo="actualizacion",
                modulo="suscripcion",
                descripcion=f"Pago rechazado de la factura {f.folio or f.id}",
                entidad_tipo="factura", entidad_id=f.id,
                meta={"gateway_ref": ref, "estado_pago": estado_pago}))
            db.commit()
            logger.info("factura %s marcada fallida por webhook", f.id)
            return 200, {"received": True, "conciliado": False,
                         "factura_id": str(f.id), "estado": f.estado}

        f.estado = "pagada"
        f.pagada_at = _fecha_pago(payload)
        f.updated_at = ahora

        s = db.get(Suscripcion, f.suscripcion_id)
        reactivada = False
        if s is not None and s.estado == "morosa":
            # Reactivación: el periodo avanza un mes desde donde terminó el
            # anterior (o desde hoy si ya quedó atrás), para no regalar meses ni
            # cobrar dos veces el mismo tramo.
            hoy = date.today()
            base = s.periodo_actual_hasta or hoy
            if base < hoy:
                base = hoy
            s.estado = "activa"
            s.periodo_actual_desde = base
            s.periodo_actual_hasta = sumar_mes(base)
            s.updated_at = ahora
            reactivada = True

        db.add(Actividad(
            company_id=f.company_id, user_id=None, tipo="actualizacion",
            modulo="suscripcion",
            descripcion=(f"Pago conciliado de la factura {f.folio or f.id}"
                         + (" y suscripción reactivada" if reactivada else "")),
            entidad_tipo="factura", entidad_id=f.id,
            meta={"gateway_ref": ref, "reactivada": reactivada}))
        db.commit()
        logger.info("factura %s pagada por webhook (reactivada=%s)", f.id,
                    reactivada)
        return 200, {
            "received": True, "conciliado": True, "factura_id": str(f.id),
            "estado": f.estado, "pagada_at": f.pagada_at.isoformat(),
            "suscripcion_reactivada": reactivada,
            "periodo_actual_hasta": (s.periodo_actual_hasta.isoformat()
                                     if s and s.periodo_actual_hasta else None),
        }


@router.post("/pagos")
async def pagos_entrante(request: Request):
    """Concilia un pago notificado por la pasarela (§17).

    Firma HMAC-SHA256 del cuerpo crudo en `X-Signature`. Con la firma válida se
    responde 200 salvo que la factura no exista, caso en el que se devuelve 404
    con un cuerpo controlado —sin excepción ni traza hacia la pasarela— para que
    pueda decidir si reintenta.
    """
    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > _MAX_WA_BODY_BYTES:
            logger.warning("webhook pagos rechazado: payload excede %s bytes", _MAX_WA_BODY_BYTES)
            return _respuesta_error(
                413,
                "PAYLOAD_MUY_GRANDE",
                "El cuerpo del webhook excede el tamaño máximo permitido",
            ).respuesta()
        buf.extend(chunk)
    cuerpo = bytes(buf)
    try:
        _exigir_firma("PAGOS_WEBHOOK_SECRET", settings.pagos_webhook_secret,
                      cuerpo, request.headers.get("X-Signature"))
    except _ErrorWebhook as e:
        return e.respuesta()

    payload = _payload(cuerpo)
    status, contenido = await run_in_threadpool(_conciliar, payload)
    if status == 200:
        return contenido
    return JSONResponse(status_code=status, content=contenido)
