"""Integraciones con plataformas del mandante y servicios externos (§16).

Una integración es el canal automático de la empresa con un sistema ajeno: BUK,
SIGA, WorkMate, MetaContratas y Webcontrol son portales; WhatsApp Business y
Google Drive son servicios. La tabla admite **una integración por tipo y
empresa** (UNIQUE (company_id, tipo)), así que conectar dos veces el mismo tipo
es 409 y no una segunda fila.

Las credenciales **no se guardan en la base**. `integraciones.credenciales_ref`
contiene solo una referencia lógica al secreto (`kv://<company_id>/<tipo>`) y el
secreto vive en la bóveda externa (`SecretWriter` de `services/platform/integraciones.py`).
Si la escritura o rotación en la bóveda falla, la API responde `503 VAULT_NO_DISPONIBLE`
y revierte la transacción sin persistir ningún secreto en claro.

El estado lo mueve el resultado de las corridas, no el usuario: `activa` cuando
una sync termina bien, `con_error` cuando falla (con su `Alerta`), y
`desconectada` cuando la empresa la apaga. Por eso el PATCH solo admite
`activa` y `desconectada`.
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...config import settings
from ...deps import (Page, aplicar_orden, err, get_company_id, get_current_user,
                    get_db, paginacion, require_company, sobre)
from ...models import Contrato, Integracion, SyncLog, User
from ...services.platform import actividad
from ...services.platform.integraciones import (CONECTORES, FRECUENCIAS,
                                      INTEGRACION_TIPOS, NOMBRE_PLATAFORMA,
                                      get_secret_writer, ref_de_integracion)
from ...services.platform.jobs import enqueue

logger = logging.getLogger("acredittia.integraciones")

router = APIRouter(prefix="/integraciones", tags=["integraciones"])

IntegracionEstado = Literal["activa", "desconectada"]

ESTADOS = ("activa", "con_error", "desconectada")
SYNC_STATUS = ("exito", "error")

ORDEN_INTEGRACIONES = {"tipo", "estado", "ultima_sync_at", "created_at",
                       "updated_at"}
ORDEN_LOGS = {"started_at", "finished_at", "status", "registros_procesados"}

# Clave interna de `config` donde se guarda el uuid de la última corrida
# disparada a mano. Va dentro de config y no en una columna nueva porque el
# modelo de datos no tiene dónde ponerla y el dato solo sirve para correlacionar
# la respuesta 202 con el `SyncLog` que escribirá el worker.
CLAVE_CORRIDA = "_ultima_corrida"


# ------------------------------------------------------------------ entradas
class IntegracionIn(BaseModel):
    tipo: str
    credenciales: dict = Field(default_factory=dict)
    config: dict = Field(default_factory=dict)


class IntegracionPatch(BaseModel):
    estado: IntegracionEstado | None = None
    config: dict | None = None
    credenciales: dict | None = None


# ------------------------------------------------------------------- helpers
def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _solo_empresa(user: User) -> None:
    """Las integraciones son de alcance empresa (§16: roles company y admin)."""
    if user.role not in ("company", "admin"):
        raise err(403, "ROL_INSUFICIENTE",
                  "Tu rol no accede a integraciones")


def _config_publica(config: dict | None) -> dict:
    """`config` sin las claves internas (las que empiezan por `_`).

    Se filtran para que la interfaz no tenga que conocer ni conservar los
    apuntes del backend al reenviar el objeto en un PATCH.
    """
    return {k: v for k, v in (config or {}).items() if not k.startswith("_")}


def _valida_tipo(tipo: str) -> str:
    t = (tipo or "").strip().lower()
    if t not in INTEGRACION_TIPOS:
        raise err(400, "TIPO_INVALIDO",
                  f"Tipo debe ser uno de: {', '.join(INTEGRACION_TIPOS)}")
    return t


_BUK_SUBDOMINIO_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_BUK_ENDPOINT_RE = re.compile(
    r"^https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.buk\.cl(?:/api/v1/chile/?|/?)$",
    re.IGNORECASE,
)
_WA_ID_RE = re.compile(r"^[0-9]{5,25}$")
_WA_TEMPLATE_RE = re.compile(r"^[a-z0-9_]{1,512}$")
_WA_LANG_RE = re.compile(r"^[a-z]{2}(?:_[A-Z]{2})?$")
_WA_PARAMS_PERMITIDOS = ("empresa", "evento", "resumen")
_E164_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
_ASCII_TOKEN_RE = re.compile(r"^[\x21-\x7e]+$")
_BUK_CONFIG_KEYS = frozenset({"subdominio", "endpoint", "frecuencia", "contrato_id"})
_TALANA_CONFIG_KEYS = frozenset({"endpoint", "frecuencia", "contrato_id"})
_WA_CONFIG_KEYS = frozenset({
    "phone_number_id",
    "waba_id",
    "template_alerta",
    "template_lang",
    "template_params",
    "destinatarios",
    "frecuencia",
})
_MSG_VAULT = "La bóveda de credenciales no está disponible en este momento"


def _limpiar_texto_secreto(valor: object, campo: str, *, ascii_header: bool = False) -> str:
    if not isinstance(valor, str):
        raise err(400, "CONFIG_INVALIDA", f"El campo '{campo}' debe ser texto")
    limpio = valor.strip()
    if not limpio or any(ord(c) < 0x20 or ord(c) == 0x7F for c in limpio):
        raise err(400, "CONFIG_INVALIDA", f"El campo '{campo}' no puede estar vacío ni contener caracteres de control")
    if ascii_header and not _ASCII_TOKEN_RE.fullmatch(limpio):
        raise err(400, "CONFIG_INVALIDA", f"El campo '{campo}' solo admite caracteres ASCII imprimibles sin espacios")
    return limpio


def _valida_config(tipo: str, config: dict | None, *, parcial: bool = False) -> dict:
    """Valida y normaliza `config` por tipo de integración (§1), ignorando claves `_*`."""
    if config is not None and not isinstance(config, dict):
        raise err(400, "CONFIG_INVALIDA", "config debe ser un objeto JSON")
    cfg = {k: v for k, v in (config or {}).items() if not str(k).startswith("_")}

    if "frecuencia" in cfg and cfg["frecuencia"] is not None:
        if cfg["frecuencia"] not in FRECUENCIAS:
            raise err(400, "CONFIG_INVALIDA",
                      f"config.frecuencia debe ser una de: {', '.join(FRECUENCIAS)}")

    if tipo == "buk":
        desconocidas = sorted(k for k in cfg if k not in _BUK_CONFIG_KEYS)
        if desconocidas:
            raise err(400, "CONFIG_INVALIDA", f"Claves no permitidas en config de Buk: {', '.join(desconocidas)}")
        sub = cfg.get("subdominio")
        endpoint = cfg.pop("endpoint", None) if "endpoint" in cfg else None
        sub_norm: str | None = None
        if endpoint is not None:
            if not isinstance(endpoint, str):
                raise err(400, "CONFIG_INVALIDA", "config.endpoint debe ser texto")
            m = _BUK_ENDPOINT_RE.fullmatch(endpoint.strip())
            if not m:
                raise err(400, "CONFIG_INVALIDA",
                          "config.endpoint debe tener la forma https://<subdominio>.buk.cl/api/v1/chile")
            sub_norm = m.group(1).lower()
        if "subdominio" in cfg:
            if not isinstance(sub, str) or not _BUK_SUBDOMINIO_RE.fullmatch(sub.strip().lower()):
                raise err(400, "CONFIG_INVALIDA",
                          "config.subdominio debe ser un slug alfanumérico válido")
            sub_norm_campo = sub.strip().lower()
            if sub_norm is not None and sub_norm != sub_norm_campo:
                raise err(400, "CONFIG_INVALIDA",
                          "config.subdominio no coincide con config.endpoint")
            sub_norm = sub_norm_campo
        if sub_norm is not None:
            cfg["subdominio"] = sub_norm
        if "contrato_id" in cfg and cfg["contrato_id"] is not None:
            raw_ct = cfg["contrato_id"]
            if not isinstance(raw_ct, str):
                raise err(400, "CONFIG_INVALIDA", "config.contrato_id debe ser un UUID válido")
            try:
                cfg["contrato_id"] = str(uuid.UUID(raw_ct.strip()))
            except ValueError:
                raise err(400, "CONFIG_INVALIDA", "config.contrato_id debe ser un UUID válido")
        return cfg

    if tipo == "talana":
        from ...services.platform.talana_client import (
            TalanaSsrfError,
            normalizar_endpoint_talana,
        )
        desconocidas = sorted(k for k in cfg if k not in _TALANA_CONFIG_KEYS)
        if desconocidas:
            raise err(400, "CONFIG_INVALIDA", f"Claves no permitidas en config de Talana: {', '.join(desconocidas)}")
        if "endpoint" in cfg and cfg["endpoint"] is not None:
            if not isinstance(cfg["endpoint"], str):
                raise err(400, "CONFIG_INVALIDA", "config.endpoint debe ser texto")
            try:
                cfg["endpoint"] = normalizar_endpoint_talana(cfg["endpoint"])
            except TalanaSsrfError as exc:
                raise err(400, "CONFIG_INVALIDA", str(exc))
        elif not parcial:
            cfg["endpoint"] = normalizar_endpoint_talana(None)
        if "contrato_id" in cfg and cfg["contrato_id"] is not None:
            raw_ct = cfg["contrato_id"]
            if not isinstance(raw_ct, str):
                raise err(400, "CONFIG_INVALIDA", "config.contrato_id debe ser un UUID válido")
            try:
                cfg["contrato_id"] = str(uuid.UUID(raw_ct.strip()))
            except ValueError:
                raise err(400, "CONFIG_INVALIDA", "config.contrato_id debe ser un UUID válido")
        return cfg

    if tipo == "whatsapp":
        desconocidas = sorted(k for k in cfg if k not in _WA_CONFIG_KEYS)
        if desconocidas:
            raise err(400, "CONFIG_INVALIDA", f"Claves no permitidas en config de WhatsApp: {', '.join(desconocidas)}")
        for campo in ("phone_number_id", "waba_id"):
            if campo in cfg and cfg[campo] is not None:
                val = cfg[campo]
                if not isinstance(val, str) or not _WA_ID_RE.fullmatch(val.strip()):
                    raise err(400, "CONFIG_INVALIDA",
                              f"config.{campo} debe contener entre 5 y 25 dígitos")
                cfg[campo] = val.strip()

        if "template_alerta" in cfg:
            tpl = cfg["template_alerta"]
            if tpl is None or (isinstance(tpl, str) and not tpl.strip()):
                cfg["template_alerta"] = None
            elif not isinstance(tpl, str) or not _WA_TEMPLATE_RE.fullmatch(tpl.strip()):
                raise err(400, "CONFIG_INVALIDA",
                          "config.template_alerta solo admite minúsculas, dígitos y guion bajo")
            else:
                cfg["template_alerta"] = tpl.strip()
        elif not parcial:
            cfg["template_alerta"] = None

        if "template_lang" in cfg:
            if cfg["template_lang"] is None:
                cfg["template_lang"] = "es_CL"
            else:
                lang = cfg["template_lang"]
                if not isinstance(lang, str) or not _WA_LANG_RE.fullmatch(lang.strip()):
                    raise err(400, "CONFIG_INVALIDA", "config.template_lang inválido")
                cfg["template_lang"] = lang.strip()
        elif not parcial:
            cfg["template_lang"] = "es_CL"

        if "template_params" in cfg:
            if cfg["template_params"] is None:
                cfg["template_params"] = list(_WA_PARAMS_PERMITIDOS)
            else:
                params = cfg["template_params"]
                if (
                    not isinstance(params, list)
                    or any(not isinstance(p, str) or p not in _WA_PARAMS_PERMITIDOS for p in params)
                    or len(set(params)) != len(params)
                ):
                    raise err(400, "CONFIG_INVALIDA",
                              "config.template_params solo admite empresa, evento y resumen sin duplicados")
        elif not parcial:
            cfg["template_params"] = list(_WA_PARAMS_PERMITIDOS)

        if "destinatarios" in cfg:
            if cfg["destinatarios"] is None:
                cfg["destinatarios"] = []
            else:
                dests = cfg["destinatarios"]
                if not isinstance(dests, list) or any(
                    not isinstance(d, str) or not _E164_RE.fullmatch(d.strip()) for d in dests
                ):
                    raise err(400, "CONFIG_INVALIDA",
                              "config.destinatarios debe contener teléfonos en formato E.164")
                cfg["destinatarios"] = [d.strip() for d in dests]
        elif not parcial:
            cfg["destinatarios"] = []
        return cfg

    if tipo == "gdrive":
        from ...services.platform.gdrive_client import validar_folder_id
        if "folder_id" in cfg and cfg["folder_id"] is not None:
            if not isinstance(cfg["folder_id"], str):
                raise err(400, "CONFIG_INVALIDA", "config.folder_id debe ser texto")
            try:
                cfg["folder_id"] = validar_folder_id(cfg["folder_id"])
            except ValueError as exc:
                raise err(400, "CONFIG_INVALIDA", str(exc))
        return cfg

    if tipo in ("siga", "workmate", "metacontratas", "webcontrol"):
        from ...services.platform.portal_mandante_client import (
            AUTH_TYPES,
            PortalMandanteSsrfError,
            validar_endpoint_portal,
            validar_ruta_portal,
        )
        if "endpoint" in cfg and cfg["endpoint"] is not None:
            if not isinstance(cfg["endpoint"], str):
                raise err(400, "CONFIG_INVALIDA", "config.endpoint debe ser texto")
            try:
                cfg["endpoint"] = validar_endpoint_portal(cfg["endpoint"])
            except PortalMandanteSsrfError as exc:
                raise err(400, "CONFIG_INVALIDA", str(exc))
        if "auth_type" in cfg and cfg["auth_type"] is not None:
            at = str(cfg["auth_type"]).strip().lower()
            if at not in AUTH_TYPES:
                raise err(400, "CONFIG_INVALIDA", f"config.auth_type debe ser uno de: {', '.join(AUTH_TYPES)}")
            cfg["auth_type"] = at
        for campo_ruta in ("push_path", "pull_path", "health_path"):
            if campo_ruta in cfg and cfg[campo_ruta] is not None:
                if not isinstance(cfg[campo_ruta], str):
                    raise err(400, "CONFIG_INVALIDA", f"config.{campo_ruta} debe ser texto")
                try:
                    cfg[campo_ruta] = validar_ruta_portal(cfg[campo_ruta], campo_ruta)
                except PortalMandanteSsrfError as exc:
                    raise err(400, "CONFIG_INVALIDA", str(exc))
        if "contrato_id" in cfg and cfg["contrato_id"] is not None:
            try:
                cfg["contrato_id"] = str(uuid.UUID(str(cfg["contrato_id"]).strip()))
            except ValueError:
                raise err(400, "CONFIG_INVALIDA", "config.contrato_id debe ser un UUID válido")
        return cfg

    if "endpoint" in cfg and cfg["endpoint"] is not None:
        if not isinstance(cfg["endpoint"], str):
            raise err(400, "CONFIG_INVALIDA", "config.endpoint debe ser texto")
    return cfg


def _normalizar_credenciales(tipo: str, cid: uuid.UUID, raw: dict) -> dict:
    """Valida credenciales por tipo (§1) y adjunta `_meta` para verificación en lectura."""
    if not isinstance(raw, dict):
        raise err(400, "CONFIG_INVALIDA", "credenciales debe ser un objeto JSON")
    limpias = {k: v for k, v in raw.items() if not str(k).startswith("_")}
    meta = {"company_id": str(cid), "tipo": tipo}

    if tipo == "buk":
        token = limpias.get("api_key") if "api_key" in limpias else limpias.get("auth_token")
        if token is None:
            raise err(400, "CONFIG_INVALIDA", "Buk requiere api_key o auth_token en credenciales")
        return {"_meta": meta, "api_key": _limpiar_texto_secreto(token, "api_key", ascii_header=True)}

    if tipo == "talana":
        token = (
            limpias.get("api_token")
            if "api_token" in limpias
            else limpias.get("api_key")
            if "api_key" in limpias
            else limpias.get("token")
        )
        if token is None:
            raise err(400, "CONFIG_INVALIDA", "Talana requiere api_token o api_key en credenciales")
        return {"_meta": meta, "api_token": _limpiar_texto_secreto(token, "api_token", ascii_header=True)}

    if tipo == "whatsapp":
        token = limpias.get("access_token")
        if token is None:
            raise err(400, "CONFIG_INVALIDA", "WhatsApp requiere access_token en credenciales")
        return {"_meta": meta, "access_token": _limpiar_texto_secreto(token, "access_token", ascii_header=True)}

    if not limpias:
        raise err(400, "CREDENCIALES_VACIAS", "Debe indicar al menos una credencial")
    salida: dict = {"_meta": meta}
    for k, v in limpias.items():
        if not isinstance(k, str) or not k.strip():
            raise err(400, "CONFIG_INVALIDA", "Nombre de campo de credencial inválido")
        salida[k.strip()] = _limpiar_texto_secreto(v, k.strip())
    return salida


def _advisory_lock_key(campo: str, valor: str) -> int:
    digest = hashlib.sha256(f"acredittia:wa:{campo}:{valor}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _asegurar_identificadores_wa_libres(
    db: Session,
    cid: uuid.UUID,
    cfg: dict,
) -> None:
    """Impide que dos empresas reclamen el mismo `phone_number_id` o `waba_id`."""
    pares = [(c, str(cfg[c])) for c in ("phone_number_id", "waba_id") if cfg.get(c)]
    if not pares:
        return
    for key in sorted({_advisory_lock_key(c, v) for c, v in pares}):
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})
    prev_admin = db.scalar(
        text("SELECT COALESCE(current_setting('app.is_admin', true), 'false')")
    ) or "false"
    conflicto = None
    sql_ok = False
    try:
        db.execute(text("SELECT set_config('app.is_admin', 'true', true)"))
        for campo, valor in pares:
            existe = db.scalar(
                select(Integracion.id)
                .where(
                    Integracion.tipo == "whatsapp",
                    Integracion.company_id != cid,
                    Integracion.config[campo].astext == valor,
                )
                .limit(1)
            )
            if existe is not None:
                conflicto = campo
                break
        sql_ok = True
    finally:
        if sql_ok:
            db.execute(
                text("SELECT set_config('app.is_admin', :val, true)"),
                {"val": prev_admin},
            )
    if conflicto is not None:
        db.rollback()
        raise err(
            409,
            "IDENTIFICADOR_WA_EN_USO",
            f"El identificador '{conflicto}' de WhatsApp ya está en uso por otra empresa",
        )


def _get_integracion(db: Session, cid: uuid.UUID,
                     iid: uuid.UUID) -> Integracion:
    i = db.get(Integracion, iid)
    if not i or i.company_id != cid:
        raise err(404, "NO_ENCONTRADO", "La integración no existe")
    return i


def _agregados(db: Session, cid: uuid.UUID,
               ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """Conteos de `sync_logs` por integración: éxitos, fallos y registros."""
    if not ids:
        return {}
    filas = db.execute(
        select(SyncLog.integracion_id,
               func.count(SyncLog.id).filter(SyncLog.status == "exito"),
               func.count(SyncLog.id).filter(SyncLog.status == "error"),
               func.coalesce(func.sum(SyncLog.registros_procesados), 0))
        .where(SyncLog.company_id == cid, SyncLog.integracion_id.in_(ids))
        .group_by(SyncLog.integracion_id)).all()
    return {f[0]: {"syncs_exitosas": int(f[1]), "syncs_fallidas": int(f[2]),
                   "registros_sincronizados": int(f[3])} for f in filas}


def _ultimos_errores(db: Session, cid: uuid.UUID,
                     ids: list[uuid.UUID]) -> dict[uuid.UUID, str | None]:
    """Mensaje del último `SyncLog` con status='error' por integración.

    Se resuelve con `DISTINCT ON` de PostgreSQL en vez de traer todos los logs
    de error y quedarse con el primero en Python: el historial de una integración
    activa crece sin techo.
    """
    if not ids:
        return {}
    filas = db.execute(
        select(SyncLog.integracion_id, SyncLog.mensaje)
        .where(SyncLog.company_id == cid, SyncLog.integracion_id.in_(ids),
               SyncLog.status == "error")
        .order_by(SyncLog.integracion_id, SyncLog.started_at.desc())
        .distinct(SyncLog.integracion_id)).all()
    return {f[0]: f[1] for f in filas}


def _out(i: Integracion, agregados: dict | None = None,
         ultimo_error: str | None = None) -> dict:
    """Serializador de una integración. Nunca incluye el secreto ni su valor."""
    ag = agregados or {"syncs_exitosas": 0, "syncs_fallidas": 0,
                       "registros_sincronizados": 0}
    pendientes = bool((i.config or {}).get("_credenciales_pendientes", False))
    return {
        "id": str(i.id), "tipo": i.tipo,
        "nombre": NOMBRE_PLATAFORMA.get(i.tipo, i.tipo),
        "estado": i.estado,
        # Solo la referencia lógica: el secreto vive en la bóveda.
        "credenciales_ref": i.credenciales_ref,
        "credenciales_configuradas": bool(i.credenciales_ref) and not pendientes,
        "credenciales_pendientes": pendientes,
        "config": _config_publica(i.config),
        "frecuencia": (i.config or {}).get("frecuencia"),
        "ultima_sync_at": _iso(i.ultima_sync_at),
        "syncs_exitosas": ag["syncs_exitosas"],
        "syncs_fallidas": ag["syncs_fallidas"],
        "registros_sincronizados": ag["registros_sincronizados"],
        "ultimo_error": ultimo_error,
        "conector_disponible": i.tipo in CONECTORES,
        "created_at": _iso(i.created_at),
        "updated_at": _iso(i.updated_at),
    }


def _log_out(s: SyncLog) -> dict:
    """Una corrida. `duracion_seg` es None mientras no haya `finished_at`."""
    duracion = None
    if s.finished_at and s.started_at:
        duracion = round((s.finished_at - s.started_at).total_seconds(), 3)
    return {
        "id": s.id, "integracion_id": str(s.integracion_id),
        "status": s.status, "mensaje": s.mensaje,
        "registros_procesados": s.registros_procesados,
        "started_at": _iso(s.started_at), "finished_at": _iso(s.finished_at),
        "duracion_seg": duracion,
    }


def _kpis(db: Session, cid: uuid.UUID) -> dict:
    """Resumen de la cabecera. Cuenta TODAS las integraciones, no la página."""
    base = select(func.count()).select_from(Integracion).where(
        Integracion.company_id == cid)
    syncs_ok, regs_tot = db.execute(
        select(
            func.count(SyncLog.id).filter(SyncLog.status == "exito"),
            func.coalesce(func.sum(SyncLog.registros_procesados), 0),
        ).where(SyncLog.company_id == cid)
    ).one()
    return {
        "activas": db.scalar(base.where(Integracion.estado == "activa")) or 0,
        "con_error": db.scalar(base.where(Integracion.estado == "con_error")) or 0,
        "desconectadas": db.scalar(
            base.where(Integracion.estado == "desconectada")) or 0,
        "syncs_exitosas": int(syncs_ok or 0),
        "registros_procesados": int(regs_tot or 0),
        "ultima_sincronizacion": _iso(db.scalar(
            select(func.max(Integracion.ultima_sync_at))
            .where(Integracion.company_id == cid))),
    }


def _webhooks_estado(db: Session, cid: uuid.UUID) -> list[dict]:
    """Estado de canales de webhook entrantes sin exponer secretos."""
    wa_integ = db.scalar(
        select(Integracion).where(
            Integracion.company_id == cid,
            Integracion.tipo == "whatsapp",
        )
    )
    wa_cfg = (wa_integ.config or {}) if wa_integ is not None else {}
    wa_id_ok = bool(wa_cfg.get("phone_number_id") or wa_cfg.get("waba_id"))
    wa_secret_ok = bool(settings.whatsapp_verify_token.strip() and settings.whatsapp_app_secret.strip())
    wa_activo = (
        wa_secret_ok
        and wa_integ is not None
        and wa_integ.estado == "activa"
        and wa_id_ok
    )
    pagos_secret_ok = bool(settings.pagos_webhook_secret)
    return [
        {
            "canal": "whatsapp",
            "nombre": "WhatsApp Business API",
            "endpoint": "/api/v1/webhooks/whatsapp",
            "activo": wa_activo,
            "firma": "HMAC-SHA256 (X-Hub-Signature-256)",
            "detalle": (
                "Canal verificado y recibiendo estados de entrega"
                if wa_activo
                else "Requiere activar WhatsApp Business, configurar phone_number_id/waba_id y secreto webhook"
            ),
        },
        {
            "canal": "pagos",
            "nombre": "Conciliación de Pagos",
            "endpoint": "/api/v1/webhooks/pagos",
            "activo": pagos_secret_ok,
            "firma": "HMAC-SHA256 (X-Signature)",
            "detalle": (
                "Firma HMAC configurada para conciliación automática"
                if pagos_secret_ok
                else "Secreto de webhook de pagos pendiente en entorno"
            ),
        },
    ]


def _desde_hasta(q, columna, desde: date | None, hasta: date | None):
    """Filtro de rango sobre una columna timestamptz a partir de fechas ISO.

    `hasta` es inclusivo: se compara contra el día siguiente a medianoche, que
    es lo que espera quien pide «hasta el 31 de marzo».
    """
    if desde:
        q = q.where(columna >= datetime.combine(desde, datetime.min.time(),
                                                tzinfo=timezone.utc))
    if hasta:
        q = q.where(columna < datetime.combine(hasta + timedelta(days=1),
                                               datetime.min.time(),
                                               tzinfo=timezone.utc))
    return q


# =============================================================================
# Listado y alta
# =============================================================================
@router.get("")
def listar(tipo: str | None = Query(None), estado: str | None = Query(None),
           p: Page = Depends(paginacion), db: Session = Depends(get_db),
           cid: uuid.UUID = Depends(get_company_id),
           user: User = Depends(get_current_user)):
    """Integraciones de la empresa con su estado y el volumen sincronizado.

    Los agregados (`syncs_exitosas`, `syncs_fallidas`,
    `registros_sincronizados`, `ultimo_error`) se calculan sobre `sync_logs` de
    toda la historia, no de la última corrida: es lo que permite ver que una
    integración «activa» viene fallando la mitad de las veces.

    Los `kpis` se cuentan sobre todas las integraciones de la empresa, con
    independencia de los filtros y de la página.
    """
    _solo_empresa(user)
    if tipo:
        tipo = _valida_tipo(tipo)
    if estado and estado not in ESTADOS:
        raise err(400, "ESTADO_INVALIDO",
                  f"Estado debe ser uno de: {', '.join(ESTADOS)}")

    q = select(Integracion).where(Integracion.company_id == cid)
    if tipo:
        q = q.where(Integracion.tipo == tipo)
    if estado:
        q = q.where(Integracion.estado == estado)

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    q = aplicar_orden(q, Integracion, p.sort, ORDEN_INTEGRACIONES, "tipo")
    filas = list(db.scalars(q.offset(p.offset).limit(p.page_size)))

    ids = [f.id for f in filas]
    ag = _agregados(db, cid, ids)
    errores = _ultimos_errores(db, cid, ids)
    salida = sobre([_out(f, ag.get(f.id), errores.get(f.id)) for f in filas],
                   total, p)
    salida["kpis"] = _kpis(db, cid)
    # Tipos que la empresa todavía no ha conectado: la UI ofrece el alta. Se
    # consultan aparte porque la página filtrada no basta para saberlo.
    conectados = set(db.scalars(select(Integracion.tipo).where(
        Integracion.company_id == cid)))
    salida["tipos_disponibles"] = [
        {"tipo": t, "nombre": NOMBRE_PLATAFORMA.get(t, t)}
        for t in INTEGRACION_TIPOS if t not in conectados
    ]
    return salida


@router.post("", status_code=201)
def crear(body: IntegracionIn, db: Session = Depends(get_db),
          cid: uuid.UUID = Depends(get_company_id),
          user: User = Depends(require_company)):
    """Conecta una integración. El secreto se escribe en la bóveda y NO en la BD."""
    _solo_empresa(user)
    raw_creds = dict(body.credenciales or {})
    body.credenciales = {}
    tipo = _valida_tipo(body.tipo)
    cfg = _valida_config(tipo, body.config, parcial=False)
    secreto = _normalizar_credenciales(tipo, cid, raw_creds) if raw_creds else None
    raw_creds.clear()

    if tipo == "whatsapp":
        _asegurar_identificadores_wa_libres(db, cid, cfg)
    if tipo == "buk" and cfg.get("contrato_id"):
        ct = db.get(Contrato, uuid.UUID(cfg["contrato_id"]))
        if ct is None or ct.company_id != cid:
            raise err(400, "CONFIG_INVALIDA", "config.contrato_id no corresponde a la empresa")

    existente = db.scalar(select(Integracion).where(
        Integracion.company_id == cid, Integracion.tipo == tipo))
    if existente is not None:
        raise err(409, "INTEGRACION_DUPLICADA",
                  f"La empresa ya tiene una integración de tipo '{tipo}'; "
                  "modifíquela con PATCH /integraciones/{id}")

    ref = ref_de_integracion(cid, tipo)
    cfg_guardar = {**cfg, "_credenciales_pendientes": secreto is None}
    integ = Integracion(company_id=cid, tipo=tipo, estado="desconectada",
                        credenciales_ref=ref, config=cfg_guardar)
    db.add(integ)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise err(409, "INTEGRACION_DUPLICADA",
                  f"La empresa ya tiene una integración de tipo '{tipo}'")

    if secreto is not None:
        try:
            get_secret_writer().write(ref, secreto)
        except Exception as e:      # noqa: BLE001
            db.rollback()
            logger.error("fallo al escribir secreto en bóveda (ref=%s): %s",
                         ref, type(e).__name__)
            raise err(503, "VAULT_NO_DISPONIBLE", _MSG_VAULT)
        finally:
            secreto.clear()

    actividad.log(db, cid, "creacion", "integraciones",
                  f"Integración con {NOMBRE_PLATAFORMA.get(tipo, tipo)} creada",
                  user_id=user.id, entidad_tipo="integracion",
                  entidad_id=integ.id, plataforma=tipo)
    db.commit()
    logger.info("empresa %s: integración %s creada (ref=%s)", cid, tipo, ref)

    salida = _out(integ)
    salida["credenciales_pendientes"] = secreto is None
    salida["nota"] = (
        "Las credenciales quedaron resguardadas en la bóveda criptográfica; "
        "la integración nace desconectada hasta verificar la primera sincronización."
        if secreto is not None
        else "La integración quedó registrada y desconectada sin credenciales cargadas."
    )
    return salida


@router.get("/logs")
def listar_logs_recientes(status: str | None = Query(None),
                          p: Page = Depends(paginacion),
                          db: Session = Depends(get_db),
                          cid: uuid.UUID = Depends(get_company_id),
                          user: User = Depends(get_current_user)):
    """Últimas corridas de sincronización de toda la empresa + estado de webhooks."""
    _solo_empresa(user)
    if status and status not in SYNC_STATUS:
        raise err(400, "STATUS_INVALIDO",
                  f"Status debe ser uno de: {', '.join(SYNC_STATUS)}")
    q = (
        select(SyncLog, Integracion.tipo)
        .join(Integracion, Integracion.id == SyncLog.integracion_id)
        .where(SyncLog.company_id == cid)
    )
    if status:
        q = q.where(SyncLog.status == status)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    filas = db.execute(
        q.order_by(SyncLog.started_at.desc()).offset(p.offset).limit(p.page_size)
    ).all()
    items = [
        {
            **_log_out(log),
            "integracion_tipo": tipo,
            "integracion_nombre": NOMBRE_PLATAFORMA.get(tipo, tipo),
        }
        for log, tipo in filas
    ]
    salida = sobre(items, total, p)
    salida["webhooks"] = _webhooks_estado(db, cid)
    return salida


# =============================================================================
# Edición, desconexión y sincronización
# =============================================================================
@router.patch("/{integracion_id}")
def editar(integracion_id: uuid.UUID, body: IntegracionPatch,
           db: Session = Depends(get_db),
           cid: uuid.UUID = Depends(get_company_id),
           user: User = Depends(require_company)):
    """Activa o desactiva la integración, actualiza `config` o rota el secreto.

    Pasar a `activa` **no** toca `ultima_sync_at`: la fecha dice cuándo se
    sincronizó por última vez, no cuándo se encendió el interruptor. Quien
    quiera una corrida usa `POST /integraciones/{id}/sync`.

    `con_error` no se puede fijar a mano: lo pone la corrida que falla. Reactivar
    una integración en error es pasarla a `activa`.

    `config` se mezcla con la existente en lugar de reemplazarla, para que un
    PATCH parcial no borre parámetros que el cliente no envió.
    """
    _solo_empresa(user)
    integ = _get_integracion(db, cid, integracion_id)
    data = body.model_dump(exclude_unset=True)
    body.credenciales = None
    if not data:
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a actualizar")

    cambios: list[str] = []
    if "config" in data and data["config"] is not None:
        nueva = _valida_config(integ.tipo, data["config"], parcial=True)
        internas = {k: v for k, v in (integ.config or {}).items() if str(k).startswith("_")}
        publica = {**_config_publica(integ.config), **nueva}
        if integ.tipo == "buk" and "subdominio" in nueva:
            publica.pop("endpoint", None)
        if integ.tipo == "whatsapp":
            _asegurar_identificadores_wa_libres(db, cid, publica)
        if integ.tipo == "buk" and publica.get("contrato_id"):
            ct = db.get(Contrato, uuid.UUID(publica["contrato_id"]))
            if ct is None or ct.company_id != cid:
                raise err(400, "CONFIG_INVALIDA", "config.contrato_id no corresponde a la empresa")
        # Reasignación completa del dict: JSONB no rastrea mutaciones in-place.
        integ.config = {**internas, **publica}
        cambios.append("config")

    secreto_nuevo: dict | None = None
    if "credenciales" in data and data["credenciales"] is not None:
        if not data["credenciales"]:
            raise err(400, "CREDENCIALES_VACIAS",
                      "Para rotar el secreto envíe las credenciales nuevas")
        secreto_nuevo = _normalizar_credenciales(integ.tipo, cid, data["credenciales"])
        data["credenciales"] = {}
        # La referencia es determinista sobre (company_id, tipo): una rotación
        # reescribe el mismo secreto y no deja versiones huérfanas.
        integ.credenciales_ref = ref_de_integracion(cid, integ.tipo)
        integ.config = {**(integ.config or {}), "_credenciales_pendientes": False}
        cambios.append("credenciales")

    if data.get("estado"):
        if data["estado"] == "activa" and not integ.credenciales_ref:
            if secreto_nuevo is not None:
                secreto_nuevo.clear()
            raise err(400, "CREDENCIALES_AUSENTES",
                      "La integración no tiene credenciales asociadas; "
                      "envíelas en el mismo PATCH antes de activarla")
        if data["estado"] == "activa" and integ.tipo == "whatsapp":
            cfg_eff = integ.config or {}
            if not cfg_eff.get("phone_number_id") or not cfg_eff.get("waba_id"):
                if secreto_nuevo is not None:
                    secreto_nuevo.clear()
                raise err(
                    400,
                    "CONFIG_INVALIDA",
                    "WhatsApp requiere config.phone_number_id y config.waba_id para activarse",
                )
        integ.estado = data["estado"]
        cambios.append(f"estado={data['estado']}")

    if not cambios:
        if secreto_nuevo is not None:
            secreto_nuevo.clear()
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a actualizar")

    integ.updated_at = datetime.now(timezone.utc)
    db.flush()

    if secreto_nuevo is not None:
        try:
            get_secret_writer().write(integ.credenciales_ref, secreto_nuevo)
        except Exception as e:      # noqa: BLE001
            db.rollback()
            logger.error("fallo al rotar secreto en bóveda (ref=%s): %s",
                         integ.credenciales_ref, type(e).__name__)
            raise err(503, "VAULT_NO_DISPONIBLE", _MSG_VAULT)
        finally:
            secreto_nuevo.clear()

    actividad.log(db, cid, "actualizacion", "integraciones",
                  f"Integración con {NOMBRE_PLATAFORMA.get(integ.tipo, integ.tipo)} "
                  f"actualizada ({', '.join(cambios)})", user_id=user.id,
                  entidad_tipo="integracion", entidad_id=integ.id,
                  plataforma=integ.tipo)
    db.commit()

    ag = _agregados(db, cid, [integ.id])
    salida = _out(integ, ag.get(integ.id),
                  _ultimos_errores(db, cid, [integ.id]).get(integ.id))
    if "credenciales" in cambios:
        salida["credenciales_pendientes"] = False
    return salida


@router.delete("/{integracion_id}")
def eliminar(integracion_id: uuid.UUID, db: Session = Depends(get_db),
             cid: uuid.UUID = Depends(get_company_id),
             user: User = Depends(require_company)):
    """Desconecta la integración y borra la referencia a su secreto.

    Se elimina la fila: es lo que hace caer en cascada `sync_logs`
    (ON DELETE CASCADE) y lo que libera la clave única `(company_id, tipo)` para
    volver a conectar el mismo tipo más adelante. El historial de corridas se va
    con ella, así que el conteo se informa en la respuesta.

    Las alertas y la actividad generadas por sus fallos **no** se borran: son el
    rastro de lo que pasó y no cuelgan de la integración.
    """
    _solo_empresa(user)
    integ = _get_integracion(db, cid, integracion_id)
    tipo, ref = integ.tipo, integ.credenciales_ref

    n_logs = db.scalar(select(func.count(SyncLog.id)).where(
        SyncLog.company_id == cid,
        SyncLog.integracion_id == integ.id)) or 0

    borrado_ok = True
    if ref:
        try:
            borrado_ok = bool(get_secret_writer().delete(ref))
        except Exception as e:      # noqa: BLE001
            logger.warning("no se pudo borrar el secreto %s al desconectar: %s",
                           ref, type(e).__name__)
            borrado_ok = False
    integ.credenciales_ref = None
    db.delete(integ)

    actividad.log(db, cid, "actualizacion", "integraciones",
                  f"Integración con {NOMBRE_PLATAFORMA.get(tipo, tipo)} "
                  f"desconectada ({n_logs} corridas eliminadas)",
                  user_id=user.id, entidad_tipo="integracion",
                  entidad_id=integracion_id, plataforma=tipo)
    db.commit()
    logger.info("empresa %s: integración %s eliminada (ref=%s, %s logs)",
                cid, tipo, ref, n_logs)
    return {
        "ok": True,
        "id": str(integracion_id),
        "tipo": tipo,
        "logs_eliminados": n_logs,
        "secreto_pendiente_de_borrado": bool(ref) and not borrado_ok,
    }


@router.post("/{integracion_id}/sync", status_code=202)
def sincronizar(integracion_id: uuid.UUID, db: Session = Depends(get_db),
                cid: uuid.UUID = Depends(get_company_id),
                user: User = Depends(require_company)):
    """Dispara una sincronización manual (job asíncrono).

    El `SyncLog` lo escribe la tarea al terminar, con el resultado real: aquí no
    se crea ningún log provisional, porque una corrida abandonada dejaría una
    fila en un estado que el enum `sync_status` (exito | error) no sabe
    representar.

    `job_id` es `<id de la integración>:<uuid de corrida>`. El uuid queda en
    `config['_ultima_corrida']` para poder correlacionar esta respuesta con la
    corrida que el worker registrará en `GET /integraciones/{id}/logs`.
    """
    _solo_empresa(user)
    integ = _get_integracion(db, cid, integracion_id)
    if integ.estado == "desconectada":
        raise err(409, "INTEGRACION_DESCONECTADA",
                  "La integración está desconectada; actívela antes de "
                  "sincronizar")

    corrida = str(uuid.uuid4())
    integ.config = {**(integ.config or {}), CLAVE_CORRIDA: corrida}
    integ.updated_at = datetime.now(timezone.utc)
    actividad.log(db, cid, "actualizacion", "integraciones",
                  f"Sincronización manual de "
                  f"{NOMBRE_PLATAFORMA.get(integ.tipo, integ.tipo)} solicitada",
                  user_id=user.id, entidad_tipo="integracion",
                  entidad_id=integ.id, plataforma=integ.tipo)
    db.commit()

    # Después del commit: con QUEUE_BACKEND=inproc la tarea corre en el acto y
    # abre su propia sesión, que solo ve lo ya confirmado. En ese backend la
    # corrida ya habrá terminado cuando el cliente lea esta respuesta; el estado
    # real se consulta en /logs.
    enqueue("sincronizar_integracion", integracion_id=str(integ.id),
            company_id=str(cid), corrida=corrida)
    logger.info("integración %s: corrida %s encolada", integ.id, corrida)

    return {"job_id": f"{integ.id}:{corrida}", "status": "queued",
            "integracion_id": str(integ.id), "corrida": corrida}


@router.get("/{integracion_id}/logs")
def listar_logs(integracion_id: uuid.UUID, status: str | None = Query(None),
                desde: date | None = Query(None), hasta: date | None = Query(None),
                p: Page = Depends(paginacion), db: Session = Depends(get_db),
                cid: uuid.UUID = Depends(get_company_id),
                user: User = Depends(get_current_user)):
    """Historial de sincronizaciones de la integración, la más reciente primero.

    `duracion_seg` se calcula sobre `started_at`/`finished_at` y no se persiste:
    derivarla evita que una fila quede con una duración incoherente si el worker
    muere entre las dos marcas.
    """
    _solo_empresa(user)
    integ = _get_integracion(db, cid, integracion_id)
    if status and status not in SYNC_STATUS:
        raise err(400, "STATUS_INVALIDO",
                  f"Status debe ser uno de: {', '.join(SYNC_STATUS)}")
    if desde and hasta and hasta < desde:
        raise err(400, "RANGO_INVALIDO", "'hasta' no puede ser anterior a 'desde'")

    q = select(SyncLog).where(SyncLog.company_id == cid,
                              SyncLog.integracion_id == integ.id)
    if status:
        q = q.where(SyncLog.status == status)
    q = _desde_hasta(q, SyncLog.started_at, desde, hasta)
    if p.search:
        q = q.where(SyncLog.mensaje.ilike(f"%{p.search}%"))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    q = aplicar_orden(q, SyncLog, p.sort, ORDEN_LOGS, "-started_at")
    filas = list(db.scalars(q.offset(p.offset).limit(p.page_size)))

    salida = sobre([_log_out(f) for f in filas], total, p)
    ag = _agregados(db, cid, [integ.id])
    salida["integracion"] = _out(
        integ, ag.get(integ.id),
        _ultimos_errores(db, cid, [integ.id]).get(integ.id))
    return salida


class ImportarTrabajadoresIn(BaseModel):
    contrato_id: uuid.UUID | None = None
    marcar_bajas: bool = False


@router.post("/{integracion_id}/importar-trabajadores")
def importar_trabajadores(
    integracion_id: uuid.UUID,
    body: ImportarTrabajadoresIn | None = None,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(require_company),
):
    """Importa trabajadores activos desde BUK o Talana hacia un contrato o listado general."""
    _solo_empresa(user)
    integ = _get_integracion(db, cid, integracion_id)
    if integ.tipo not in ("buk", "talana"):
        raise err(
            400,
            "TIPO_NO_SOPORTADO",
            "La importación directa de trabajadores solo aplica a integraciones BUK o Talana",
        )
    if integ.estado == "desconectada":
        raise err(
            409,
            "INTEGRACION_DESCONECTADA",
            "La integración está desconectada; actívela antes de importar trabajadores",
        )

    payload = body or ImportarTrabajadoresIn()
    cfg = dict(integ.config or {})
    contrato_id = payload.contrato_id
    if contrato_id is None and cfg.get("contrato_id"):
        try:
            contrato_id = uuid.UUID(str(cfg["contrato_id"]))
        except ValueError:
            contrato_id = None

    ref = integ.credenciales_ref
    if not ref or ref != ref_de_integracion(cid, integ.tipo):
        raise err(409, "CREDENCIAL_EXPIRADA", "Credenciales no configuradas en bóveda")

    integ_id = integ.id
    tipo_integ = integ.tipo
    iniciado = datetime.now(timezone.utc)
    db.rollback()

    try:
        secreto = get_secret_writer().read(ref, expected_cid=cid, expected_tipo=tipo_integ)
    except Exception as exc:  # noqa: BLE001
        logger.error("fallo al leer secreto en bóveda (ref=%s): %s", ref, type(exc).__name__)
        raise err(503, "VAULT_NO_DISPONIBLE", _MSG_VAULT)

    if tipo_integ == "buk":
        from ...services.platform.buk_client import (
            BukApiError,
            BukClient,
            BukSsrfError,
            extraer_subdominio_buk,
            get_buk_transport_factory,
        )
        token = str((secreto or {}).get("api_key") or (secreto or {}).get("auth_token") or "").strip()
        if isinstance(secreto, dict):
            secreto.clear()
        if not token:
            raise err(409, "CREDENCIAL_EXPIRADA", "API Key de BUK vacía en bóveda")
        try:
            subdominio = extraer_subdominio_buk(cfg)
            if not subdominio:
                raise err(400, "CONFIG_INVALIDA", "Falta configurar el subdominio de BUK")
            factory = get_buk_transport_factory()
            client = BukClient(subdominio, token, transport=factory() if factory else None)
            empleados = client.listar_empleados_activos()
            incompleta = client.paginacion_incompleta
        except BukApiError as exc:
            if exc.status in (401, 403):
                integ_err = db.get(Integracion, integ_id)
                if integ_err is not None and integ_err.company_id == cid:
                    integ_err.estado = "con_error"
                    integ_err.updated_at = datetime.now(timezone.utc)
                    db.commit()
                raise err(409, "CREDENCIAL_EXPIRADA", "BUK RR.HH. rechazó la credencial")
            raise err(502, "ERROR_CONECTOR_EXTERNO", str(exc))
        except BukSsrfError as exc:
            raise err(502, "ERROR_CONECTOR_EXTERNO", str(exc))
    else:
        from ...services.platform.talana_client import (
            TalanaApiError,
            TalanaClient,
            TalanaSsrfError,
            get_talana_transport_factory,
            normalizar_endpoint_talana,
        )
        token = str(
            (secreto or {}).get("api_token")
            or (secreto or {}).get("api_key")
            or (secreto or {}).get("token")
            or ""
        ).strip()
        if isinstance(secreto, dict):
            secreto.clear()
        if not token:
            raise err(409, "CREDENCIAL_EXPIRADA", "API Token de Talana vacío en bóveda")
        try:
            endpoint = normalizar_endpoint_talana(cfg.get("endpoint"))
            factory = get_talana_transport_factory()
            client = TalanaClient(token, endpoint=endpoint, transport=factory() if factory else None)
            empleados = client.listar_empleados_activos()
            incompleta = client.paginacion_incompleta
        except TalanaApiError as exc:
            if exc.es_credencial or exc.status_code in (401, 403):
                integ_err = db.get(Integracion, integ_id)
                if integ_err is not None and integ_err.company_id == cid:
                    integ_err.estado = "con_error"
                    integ_err.updated_at = datetime.now(timezone.utc)
                    db.commit()
                raise err(409, "CREDENCIAL_EXPIRADA", "Talana RR.HH. rechazó el token")
            raise err(502, "ERROR_CONECTOR_EXTERNO", str(exc))
        except TalanaSsrfError as exc:
            raise err(502, "ERROR_CONECTOR_EXTERNO", str(exc))

    from ...services.platform.buk_sync import importar_trabajadores_buk_en_db

    try:
        resumen = importar_trabajadores_buk_en_db(
            db,
            cid,
            empleados,
            contrato_id=contrato_id,
            user_id=user.id,
            marcar_bajas=bool(payload.marcar_bajas and not incompleta),
            proveedor=tipo_integ,
        )
    except ValueError as exc:
        raise err(400, "CONTRATO_INVALIDO", str(exc))

    terminado = datetime.now(timezone.utc)
    nombre_prov = NOMBRE_PLATAFORMA.get(tipo_integ, tipo_integ)
    msg_log = (
        f"Importación {nombre_prov}: {resumen['creados']} nuevos, "
        f"{resumen['actualizados']} actualizados, {resumen['reactivados']} reactivados"
    )
    db.add(
        SyncLog(
            company_id=cid,
            integracion_id=integ_id,
            status="exito",
            registros_procesados=resumen["total_sincronizados"],
            mensaje=msg_log,
            started_at=iniciado,
            finished_at=terminado,
        )
    )
    integ_db = db.get(Integracion, integ_id)
    if integ_db is not None and integ_db.company_id == cid:
        integ_db.ultima_sync_at = terminado
        integ_db.updated_at = terminado
        integ_db.estado = "activa"
    db.commit()

    return {
        "ok": True,
        "proveedor": tipo_integ,
        "contrato_id": str(contrato_id) if contrato_id else None,
        "total_remotos": len(empleados),
        "creados": resumen["creados"],
        "actualizados": resumen["actualizados"],
        "reactivados": resumen["reactivados"],
        "bajas": resumen["bajas"],
        "omitidos_suprimidos": resumen["omitidos_suprimidos"],
        "mensaje": msg_log,
    }
