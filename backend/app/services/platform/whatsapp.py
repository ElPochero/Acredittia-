"""Conector y despacho de notificaciones por WhatsApp Business Cloud API (§16).

Principios operativos:
- Los secretos (`access_token`) se leen únicamente desde la bóveda (`SecretWriter`),
  nunca desde PostgreSQL, argumentos de Celery ni variables globales mezcladas
  con `config.phone_number_id` de una empresa.
- Canal "listo para conectar": sin `template_alerta` configurada en la integración,
  `enviar_whatsapp` registra el motivo y retorna limpio sin enviar ni fallar.
- Los errores permanentes de Meta (incluyendo 190/401) no se re-lanzan para no
  reintentar en bucle; solo los fallos transitorios (429, 130429, 80007, 5xx,
  timeout/red) lanzan `WhatsappTransientError`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

import httpx
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from ...database import worker_session
from ...models import (
    Alerta,
    Company,
    Integracion,
    NotificacionPreferencia,
    Sujeto,
    User,
)
from ...observabilidad import record_external_call, redactar_pii
from . import jobs
from .crypto import CredencialError
from .integraciones import get_secret_writer, ref_de_integracion
from .jobs import tarea

logger = logging.getLogger("acredittia.whatsapp")

GRAPH_API_VERSION = "v21.0"
GRAPH_API_BASE = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
META_ID_RE = re.compile(r"^[0-9]{5,25}$")
_ASCII_TOKEN_RE = re.compile(r"^[\x21-\x7e]+$")
_RUT_TEXTO_RE = re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b")
_MAX_GRAPH_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB

PERMANENT_ERROR_CODES: frozenset[int] = frozenset(
    {190, 131026, 132000, 132001, 131009, 131047, 131049, 131051, 133010}
)
TRANSIENT_ERROR_CODES: frozenset[int] = frozenset({130429, 80007})

_HTTP_TIMEOUT = httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=5.0)
_DEFAULT_TEMPLATE_PARAMS: tuple[str, ...] = ("empresa", "evento", "resumen")

_EVENTOS_VALIDOS: frozenset[str] = frozenset(
    {
        "vencimiento_30",
        "vencimiento_15",
        "vencimiento_7",
        "doc_rechazado",
        "alerta_critica",
        "documentos_faltantes",
        "sync_fallida",
        "credencial_por_expirar",
        "resumen_mensual",
        "estado_semanal",
    }
)

_ALIAS_EVENTOS: dict[str, str] = {
    "alerta_por_area": "alerta_critica",
    "alerta_bloqueante": "alerta_critica",
    "vencimiento_documento": "vencimiento_30",
    "reporte_programado": "estado_semanal",
    "observar": "doc_rechazado",
    "rechazar": "doc_rechazado",
    "cargar": "estado_semanal",
    "aprobar": "estado_semanal",
    "cierre": "estado_semanal",
}

_transport_factory: Callable[[], httpx.BaseTransport | None] | None = None


class WhatsappTransientError(RuntimeError):
    """Fallo transitorio en Meta Graph API elegible para reintento en worker."""


def set_whatsapp_transport_factory(
    factory: Callable[[], httpx.BaseTransport | None] | None,
) -> None:
    """Inyecta una fábrica de `httpx.BaseTransport` para pruebas sin red."""
    global _transport_factory
    _transport_factory = factory


def get_whatsapp_transport_factory() -> (
    Callable[[], httpx.BaseTransport | None] | None
):
    return _transport_factory


def _resolver_transport(
    transport: httpx.BaseTransport | None,
) -> httpx.BaseTransport | None:
    if transport is not None:
        return transport
    if _transport_factory is not None:
        return _transport_factory()
    return None


def normalizar_e164(telefono: str | None) -> str | None:
    """Limpia espacios, guiones y paréntesis y valida formato E.164."""
    if not telefono or not isinstance(telefono, str):
        return None
    limpio = re.sub(r"[\s\-()]", "", telefono)
    if not E164_RE.fullmatch(limpio):
        return None
    return limpio


def normalizar_evento_notificable(evento: str) -> str:
    """Mapea eventos heredados o de certificación a claves de `EVENTOS_NOTIFICABLES`."""
    clave = (evento or "").strip().lower()
    if clave in _EVENTOS_VALIDOS:
        return clave
    if clave in _ALIAS_EVENTOS:
        return _ALIAS_EVENTOS[clave]
    return "alerta_critica"


def _sanitizar_parametro_wa(texto: str | None, limite: int, default: str) -> str:
    """Colapsa saltos/tabs/espacios múltiples (Meta 132018) y redacta PII/RUTs."""
    limpio = redactar_pii(texto or "")
    limpio = _RUT_TEXTO_RE.sub("[RUT]", limpio)
    limpio = " ".join(limpio.split())[:limite].strip()
    return limpio or default


def _extraer_meta_error_code_datos(datos) -> int | None:
    if not isinstance(datos, dict):
        return None
    err = datos.get("error")
    if isinstance(err, dict) and err.get("code") is not None:
        try:
            return int(err["code"])
        except (ValueError, TypeError):
            return None
    return None


def _leer_body_acotado(resp: httpx.Response) -> bytes:
    cl_raw = resp.headers.get("content-length")
    if cl_raw and cl_raw.strip().isdigit() and int(cl_raw.strip()) > _MAX_GRAPH_RESPONSE_BYTES:
        raise RuntimeError("Respuesta de Meta Graph API excede el límite permitido")
    buf = bytearray()
    for chunk in resp.iter_bytes():
        if len(buf) + len(chunk) > _MAX_GRAPH_RESPONSE_BYTES:
            raise RuntimeError("Respuesta de Meta Graph API excede el límite permitido")
        buf.extend(chunk)
    return bytes(buf)


def _lock_key_wa_cred(company_id) -> int:
    digest = hashlib.sha256(f"wa_cred_190:{company_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def marcar_credencial_expirada_whatsapp(
    db: Session,
    integ: Integracion,
    descripcion: str,
) -> bool:
    """Marca la integración `con_error` e inserta alerta `CREDENCIAL_EXPIRADA` única."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(:k)"),
        {"k": _lock_key_wa_cred(integ.company_id)},
    )
    integ.estado = "con_error"
    integ.updated_at = datetime.now(timezone.utc)
    abierta = db.scalar(
        select(Alerta.id)
        .where(
            Alerta.company_id == integ.company_id,
            Alerta.plataforma == "whatsapp",
            Alerta.resuelta_at.is_(None),
            Alerta.titulo.like("CREDENCIAL_EXPIRADA%"),
        )
        .limit(1)
    )
    if abierta is not None:
        return False
    db.add(
        Alerta(
            company_id=integ.company_id,
            severidad="alta",
            estado="nueva",
            origen="integracion",
            titulo="CREDENCIAL_EXPIRADA: credencial de WhatsApp Business API rechazada",
            descripcion=redactar_pii(descripcion),
            plataforma="whatsapp",
        )
    )
    db.flush()
    return True


def verificar_conexion_whatsapp(
    waba_id: str,
    access_token: str,
    template_alerta: str | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[int, str]:
    """Verifica conectividad y token contra Meta Graph API (`message_templates`)."""
    waba_limpio = (waba_id or "").strip()
    if not META_ID_RE.fullmatch(waba_limpio):
        raise ValueError("waba_id inválido: debe contener entre 5 y 25 dígitos")

    token_limpio = (access_token or "").strip()
    if not token_limpio or not _ASCII_TOKEN_RE.fullmatch(token_limpio):
        raise CredencialError("CREDENCIAL_EXPIRADA: token de WhatsApp ausente o inválido")

    url = (
        f"{GRAPH_API_BASE}/{waba_limpio}/message_templates"
        "?fields=name,status,language,category&limit=25"
    )
    t0 = time.perf_counter()
    status_class = "error"
    try:
        with httpx.Client(
            timeout=_HTTP_TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            transport=_resolver_transport(transport),
        ) as client:
            with client.stream(
                "GET",
                url,
                headers={"Authorization": f"Bearer {token_limpio}"},
            ) as resp:
                status_code = resp.status_code
                status_class = f"{status_code // 100}xx" if 100 <= status_code <= 599 else "error"
                if 300 <= status_code < 400:
                    raise RuntimeError(f"Redirección inesperada de Meta Graph API (HTTP {status_code})")
                raw_body = _leer_body_acotado(resp)
    except httpx.TimeoutException as exc:
        status_class = "timeout"
        raise WhatsappTransientError(
            f"Error de red al consultar Meta Graph API ({type(exc).__name__})"
        ) from None
    except httpx.NetworkError as exc:
        status_class = "network"
        raise WhatsappTransientError(
            f"Error de red al consultar Meta Graph API ({type(exc).__name__})"
        ) from None
    except (httpx.HTTPError, UnicodeEncodeError) as exc:
        status_class = "error"
        raise RuntimeError(
            f"Error HTTP al consultar Meta Graph API ({type(exc).__name__})"
        ) from None
    except RuntimeError:
        status_class = "error"
        raise
    finally:
        token_limpio = ""
        record_external_call(
            "whatsapp",
            "verify_templates",
            status_class,
            (time.perf_counter() - t0) * 1000.0,
        )

    cuerpo = None
    try:
        cuerpo = json.loads(raw_body.decode("utf-8")) if raw_body else None
    except (UnicodeDecodeError, ValueError):
        cuerpo = None

    meta_code = _extraer_meta_error_code_datos(cuerpo)
    if status_code == 401 or meta_code == 190:
        raise CredencialError(
            "CREDENCIAL_EXPIRADA: token de WhatsApp inválido o expirado (code 190)"
        )
    if (
        status_code == 429
        or meta_code in TRANSIENT_ERROR_CODES
        or status_code >= 500
    ):
        raise WhatsappTransientError(
            f"Error transitorio de Meta Graph API (HTTP {status_code}, code={meta_code})"
        )
    if status_code >= 400:
        raise RuntimeError(
            f"Meta Graph API rechazó la verificación (HTTP {status_code}, code={meta_code})"
        )
    if cuerpo is None:
        raise RuntimeError("Respuesta JSON inválida de Meta Graph API")

    plantillas = cuerpo.get("data") if isinstance(cuerpo, dict) else []
    if not isinstance(plantillas, list):
        plantillas = []

    tpl_objetivo = (template_alerta or "").strip()
    if not tpl_objetivo:
        return len(plantillas), "Conexión válida, sin plantilla configurada"

    encontrada = next(
        (
            p
            for p in plantillas
            if isinstance(p, dict) and p.get("name") == tpl_objetivo
        ),
        None,
    )
    if encontrada is None:
        raise RuntimeError(
            f"La plantilla '{tpl_objetivo}' no fue encontrada en la cuenta WABA"
        )
    estado_tpl = str(encontrada.get("status") or "").upper()
    if estado_tpl != "APPROVED":
        raise RuntimeError(
            f"La plantilla '{tpl_objetivo}' no está aprobada (estado={estado_tpl or 'desconocido'})"
        )
    return len(plantillas), f"Conexión válida y plantilla '{tpl_objetivo}' aprobada"


@tarea("enviar_whatsapp", ignore_result=True)
def enviar_whatsapp(
    company_id: str,
    evento: str,
    destino_e164: str | None = None,
    titulo: str = "",
    resumen: str = "",
    empresa_nombre: str = "",
    *,
    sujeto_id: str | None = None,
    destinatario_idx: int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Envía una notificación por plantilla aprobada de WhatsApp Cloud API.

    Acepta referencias (`sujeto_id` o `destinatario_idx`) para evitar persistir
    teléfonos personales en el broker de cola (Redis) y re-verifica el estado
    ARCO+/baja del trabajador justo antes de emitir.
    """
    try:
        cid = uuid.UUID(str(company_id))
    except ValueError:
        logger.warning("enviar_whatsapp omitido: company_id inválido")
        return {"ok": False, "motivo": "company_id_invalido"}

    destino_resuelto: str | None = None
    # Leer configuración y resolver destino cerrando sesión antes de cualquier HTTP.
    with worker_session(company_id=cid) as db:
        integ = db.scalar(
            select(Integracion).where(
                Integracion.company_id == cid,
                Integracion.tipo == "whatsapp",
            )
        )
        if integ is None or integ.estado != "activa":
            logger.info(
                "enviar_whatsapp omitido: integración inactiva o inexistente (company_id=%s)",
                cid,
            )
            return {"ok": False, "motivo": "integracion_inactiva"}
        integ_id = integ.id
        cfg = dict(integ.config or {})
        cred_ref = integ.credenciales_ref
        if not empresa_nombre:
            comp = db.get(Company, cid)
            empresa_nombre = comp.nombre if comp else ""

        if sujeto_id is not None:
            try:
                sid = uuid.UUID(str(sujeto_id))
            except ValueError:
                return {"ok": False, "motivo": "sujeto_invalido"}
            sujeto = db.get(Sujeto, sid)
            if (
                sujeto is None
                or sujeto.company_id != cid
                or sujeto.anonimizado_at is not None
                or sujeto.estado == "baja"
                or not sujeto.telefono
            ):
                logger.info(
                    "enviar_whatsapp omitido: sujeto inactivo, anonimizado o sin teléfono (company_id=%s)",
                    cid,
                )
                return {"ok": False, "motivo": "sujeto_omitido"}
            destino_resuelto = normalizar_e164(sujeto.telefono)
        elif destinatario_idx is not None:
            dests = list(cfg.get("destinatarios") or [])
            if 0 <= destinatario_idx < len(dests):
                destino_resuelto = normalizar_e164(dests[destinatario_idx])
        else:
            destino_resuelto = normalizar_e164(destino_e164)

    destino = destino_resuelto
    if destino is None:
        logger.warning(
            "enviar_whatsapp omitido: teléfono destino inválido (company_id=%s)",
            company_id,
        )
        return {"ok": False, "motivo": "telefono_invalido"}

    template_alerta = (cfg.get("template_alerta") or "").strip()
    if not template_alerta:
        logger.info(
            "enviar_whatsapp omitido: sin template_alerta configurado (company_id=%s, evento=%s)",
            cid,
            evento,
        )
        return {"ok": False, "motivo": "sin_plantilla_configurada"}

    phone_number_id = str(cfg.get("phone_number_id") or "").strip()
    if not META_ID_RE.fullmatch(phone_number_id):
        logger.warning(
            "enviar_whatsapp omitido: phone_number_id inválido o ausente (company_id=%s)",
            cid,
        )
        return {"ok": False, "motivo": "phone_number_id_invalido"}

    if not cred_ref or cred_ref != ref_de_integracion(cid, "whatsapp"):
        logger.warning(
            "enviar_whatsapp omitido: integración sin credenciales_ref válida (company_id=%s)",
            cid,
        )
        return {"ok": False, "motivo": "sin_credenciales"}

    try:
        secreto = get_secret_writer().read(
            cred_ref, expected_cid=cid, expected_tipo="whatsapp"
        )
    except CredencialError:
        logger.warning(
            "enviar_whatsapp omitido: error al leer bóveda (company_id=%s, ref=%s)",
            cid,
            cred_ref,
        )
        return {"ok": False, "motivo": "error_vault"}

    access_token = str((secreto or {}).get("access_token") or "").strip()
    if isinstance(secreto, dict):
        secreto.clear()
    if not access_token or not _ASCII_TOKEN_RE.fullmatch(access_token):
        logger.warning(
            "enviar_whatsapp omitido: access_token ausente o inválido en bóveda (company_id=%s)",
            cid,
        )
        return {"ok": False, "motivo": "sin_credenciales"}

    template_lang = str(cfg.get("template_lang") or "es_CL").strip() or "es_CL"
    raw_tp = cfg.get("template_params")
    template_params = list(_DEFAULT_TEMPLATE_PARAMS) if raw_tp is None else list(raw_tp)
    valores_param = {
        "empresa": _sanitizar_parametro_wa(empresa_nombre, 120, "Acredittia"),
        "evento": _sanitizar_parametro_wa(titulo or evento, 120, "Alerta"),
        "resumen": _sanitizar_parametro_wa(resumen or titulo or evento, 300, "Revisar en Acredittia"),
    }
    parametros = [
        {"type": "text", "text": valores_param[p]}
        for p in template_params
        if p in valores_param
    ]
    componentes = [{"type": "body", "parameters": parametros}] if parametros else []

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": destino.lstrip("+"),
        "type": "template",
        "template": {
            "name": template_alerta,
            "language": {"code": template_lang},
            "components": componentes,
        },
    }

    url = f"{GRAPH_API_BASE}/{phone_number_id}/messages"
    t0 = time.perf_counter()
    status_class = "error"
    try:
        with httpx.Client(
            timeout=_HTTP_TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            transport=_resolver_transport(transport),
        ) as client:
            with client.stream(
                "POST",
                url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            ) as resp:
                status_code = resp.status_code
                status_class = f"{status_code // 100}xx" if 100 <= status_code <= 599 else "error"
                if 300 <= status_code < 400:
                    return {
                        "ok": False,
                        "motivo": "error_permanente",
                        "meta_code": None,
                        "http_status": status_code,
                    }
                raw_body = _leer_body_acotado(resp)
    except httpx.TimeoutException as exc:
        status_class = "timeout"
        logger.warning(
            "enviar_whatsapp error transitorio de red (company_id=%s): %s",
            cid,
            type(exc).__name__,
        )
        raise WhatsappTransientError(
            f"Error de red enviando WhatsApp ({type(exc).__name__})"
        ) from None
    except httpx.NetworkError as exc:
        status_class = "network"
        logger.warning(
            "enviar_whatsapp error transitorio de red (company_id=%s): %s",
            cid,
            type(exc).__name__,
        )
        raise WhatsappTransientError(
            f"Error de red enviando WhatsApp ({type(exc).__name__})"
        ) from None
    except (httpx.HTTPError, UnicodeEncodeError, RuntimeError) as exc:
        status_class = "error"
        logger.warning(
            "enviar_whatsapp error HTTP/protocolo (company_id=%s): %s",
            cid,
            type(exc).__name__,
        )
        return {"ok": False, "motivo": "error_permanente", "meta_code": None, "http_status": 0}
    finally:
        access_token = ""
        record_external_call(
            "whatsapp",
            "send_template",
            status_class,
            (time.perf_counter() - t0) * 1000.0,
        )

    cuerpo = None
    try:
        cuerpo = json.loads(raw_body.decode("utf-8")) if raw_body else None
    except (UnicodeDecodeError, ValueError):
        cuerpo = None
    meta_code = _extraer_meta_error_code_datos(cuerpo)

    if 200 <= status_code < 300:
        wamid = None
        msgs = cuerpo.get("messages") if isinstance(cuerpo, dict) else None
        if isinstance(msgs, list) and msgs and isinstance(msgs[0], dict):
            wamid = msgs[0].get("id")
        logger.info(
            "WhatsApp enviado (company_id=%s, evento=%s, wamid=%s)",
            cid,
            evento,
            wamid,
        )
        return {"ok": True, "wamid": wamid}

    if status_code == 401 or meta_code == 190:
        with worker_session(company_id=cid) as db:
            integ_db = db.get(Integracion, integ_id)
            if integ_db is not None and integ_db.company_id == cid:
                marcar_credencial_expirada_whatsapp(
                    db,
                    integ_db,
                    "Meta rechazó el token de WhatsApp al enviar mensaje (error 190 / HTTP 401).",
                )
                db.commit()
        logger.warning(
            "enviar_whatsapp rechazado por credencial expirada (company_id=%s, http=%s, meta_code=%s)",
            cid,
            status_code,
            meta_code,
        )
        return {
            "ok": False,
            "motivo": "credencial_expirada",
            "meta_code": meta_code,
            "http_status": status_code,
        }

    if meta_code in PERMANENT_ERROR_CODES:
        logger.warning(
            "enviar_whatsapp error permanente (company_id=%s, http=%s, meta_code=%s)",
            cid,
            status_code,
            meta_code,
        )
        return {
            "ok": False,
            "motivo": "error_permanente",
            "meta_code": meta_code,
            "http_status": status_code,
        }

    if (
        status_code == 429
        or meta_code in TRANSIENT_ERROR_CODES
        or status_code >= 500
    ):
        logger.warning(
            "enviar_whatsapp error transitorio (company_id=%s, http=%s, meta_code=%s)",
            cid,
            status_code,
            meta_code,
        )
        raise WhatsappTransientError(
            f"Error transitorio de Meta Graph API (HTTP {status_code}, code={meta_code})"
        )

    logger.warning(
        "enviar_whatsapp error permanente (company_id=%s, http=%s, meta_code=%s)",
        cid,
        status_code,
        meta_code,
    )
    return {
        "ok": False,
        "motivo": "error_permanente",
        "meta_code": meta_code,
        "http_status": status_code,
    }


def despachar_alerta_whatsapp(
    db: Session,
    company_id,
    evento_clave: str,
    titulo: str,
    descripcion: str,
    *,
    contrato_id=None,
    sujeto_ids=None,
    plataforma_origen: str | None = None,
    enviados_cache: set | None = None,
) -> int:
    """Evalúa preferencias y encola envíos `enviar_whatsapp` deduplicados."""
    evento_norm = normalizar_evento_notificable(evento_clave)
    if (
        evento_clave == "sync_fallida" or evento_norm == "sync_fallida"
    ) and plataforma_origen == "whatsapp":
        return 0

    cid = (
        company_id
        if isinstance(company_id, uuid.UUID)
        else uuid.UUID(str(company_id))
    )

    prefs = list(
        db.scalars(
            select(NotificacionPreferencia).where(
                NotificacionPreferencia.company_id == cid,
                NotificacionPreferencia.evento == evento_norm,
            )
        )
    )
    empresa_pref = next((p for p in prefs if p.user_id is None), None)
    wa_empresa = bool(empresa_pref.canal_whatsapp) if empresa_pref is not None else False
    excepciones = {p.user_id: bool(p.canal_whatsapp) for p in prefs if p.user_id is not None}

    habilitado = wa_empresa
    if excepciones:
        q_users = select(User.id).where(
            User.company_id == cid,
            User.activo == True,  # noqa: E712
            User.status == "approved",
            User.role != "admin",
        )
        if contrato_id is not None:
            q_users = q_users.where(
                or_(User.role == "company", User.contrato_id == contrato_id)
            )
        else:
            q_users = q_users.where(User.role == "company")
        usuarios_ids = set(db.scalars(q_users))
        if usuarios_ids:
            habilitado = any(excepciones.get(uid, wa_empresa) for uid in usuarios_ids)

    if not habilitado:
        return 0

    integ = db.scalar(
        select(Integracion).where(
            Integracion.company_id == cid,
            Integracion.tipo == "whatsapp",
            Integracion.estado == "activa",
        )
    )
    if integ is None:
        return 0

    cfg = integ.config or {}
    # Cada candidato lleva (tel_raw, referencia_kwargs) para no encolar teléfonos en Redis.
    candidatos: list[tuple[str, dict]] = [
        (tel_raw, {"destinatario_idx": idx})
        for idx, tel_raw in enumerate(cfg.get("destinatarios") or [])
    ]

    if sujeto_ids:
        ids_limpios = [
            sid if isinstance(sid, uuid.UUID) else uuid.UUID(str(sid))
            for sid in sujeto_ids
            if sid is not None
        ]
        if ids_limpios:
            sujetos = db.scalars(
                select(Sujeto).where(
                    Sujeto.company_id == cid,
                    Sujeto.id.in_(ids_limpios),
                )
            ).all()
            for sujeto in sujetos:
                if sujeto.anonimizado_at is not None or sujeto.estado == "baja":
                    continue
                if sujeto.telefono:
                    candidatos.append((sujeto.telefono, {"sujeto_id": str(sujeto.id)}))

    if not candidatos:
        return 0

    empresa = db.get(Company, cid)
    empresa_nombre = _sanitizar_parametro_wa(empresa.nombre if empresa else "", 120, "Acredittia")
    titulo_corto = _sanitizar_parametro_wa(titulo or evento_norm, 120, evento_norm)
    resumen_corto = _sanitizar_parametro_wa(descripcion or titulo or evento_norm, 300, evento_norm)

    vistos_locales: set = set()
    enviados = 0
    for tel_raw, ref_kwargs in candidatos:
        phone = normalizar_e164(tel_raw)
        if phone is None:
            logger.warning(
                "Teléfono WhatsApp inválido omitido (company_id=%s, evento=%s)",
                cid,
                evento_norm,
            )
            continue
        clave_dedup = (str(cid), evento_norm, titulo, phone)
        if clave_dedup in vistos_locales or (
            enviados_cache is not None and clave_dedup in enviados_cache
        ):
            continue
        vistos_locales.add(clave_dedup)
        if enviados_cache is not None:
            enviados_cache.add(clave_dedup)
        jobs.enqueue(
            "enviar_whatsapp",
            company_id=str(cid),
            evento=evento_norm,
            titulo=titulo_corto,
            resumen=resumen_corto,
            empresa_nombre=empresa_nombre,
            **ref_kwargs,
        )
        enviados += 1

    return enviados
