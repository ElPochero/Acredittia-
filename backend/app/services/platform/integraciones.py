"""Conectores con plataformas del mandante y servicios externos (§16).

Tres piezas y una tarea:

* `SecretWriter` — escritura, lectura y borrado de secretos. La API **nunca**
  guarda las credenciales de una integración en la base:
  `integraciones.credenciales_ref` solo contiene una referencia lógica
  (`kv://<company_id>/<tipo>`) y el secreto vive en la bóveda externa según
  `SECRET_BACKEND` / `JWE_BACKEND` (`keyvault`/`azure` | `aws` | `gcp` | `local`).
* `Conector` — interfaz común de sincronización. Cada corrida devuelve
  `(registros_procesados, mensaje)`.
* `resolver_credencial_plataforma` — la lectura del vault de §8.2 desde el
  worker. Es la única función del proyecto que descifra un JWE de credencial.
* `sincronizar_integracion` — la tarea que ejecuta el conector, escribe el
  `SyncLog` y actualiza el estado de la integración.

Regla transversal: ni el secreto de una integración ni el payload de un JWE
entran nunca en `logging`, en una excepción o en una respuesta. De las
credenciales solo se registran la referencia (`credenciales_ref`) y el `jti`.
"""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ...config import settings
from ...database import worker_session
from ...models import (Actividad, Alerta, ContratoPlataforma, Integracion,
                      PlataformaCredencial, SyncLog)
from ...observabilidad import redactar_pii
from . import actividad
from .crypto import CredencialError, descifrar_credencial
from .jobs import tarea

logger = logging.getLogger("acredittia.integraciones")

# Tipos del enum `integracion_tipo`. El orden es el de la pantalla de
# integraciones; `routers/plataformas.py` usa su propia lista para portales de mandante.
INTEGRACION_TIPOS: tuple[str, ...] = ("buk", "talana", "siga", "workmate", "metacontratas",
                                      "webcontrol", "whatsapp", "gdrive")

# Nombre visible de cada plataforma o servicio. Se usa en mensajes de error y en
# los títulos de las alertas: 'metacontratas' no es lo que el usuario reconoce.
NOMBRE_PLATAFORMA: dict[str, str] = {
    "buk": "BUK RR.HH.",
    "talana": "Talana RR.HH.",
    "siga": "SIGA",
    "workmate": "WorkMate",
    "metacontratas": "MetaContratas",
    "webcontrol": "Webcontrol",
    "whatsapp": "WhatsApp Business API",
    "gdrive": "Google Drive",
}

# Frecuencias admitidas en `config.frecuencia` para la sync programada (§16).
FRECUENCIAS: tuple[str, ...] = (
    "manual", "diaria", "cada_6h", "tiempo_real", "hourly", "daily",
)

# Código de alerta cuando el fallo apunta a la credencial y no al conector. Se
# distingue porque la acción del usuario es distinta: rotar la clave, no
# reintentar.
CODIGO_CREDENCIAL_EXPIRADA = "CREDENCIAL_EXPIRADA"

# Pistas de que el fallo es de credencial. Se buscan en el mensaje del conector,
# que es texto libre venido de un sistema ajeno.
PISTAS_CREDENCIAL = ("token expirado", "token expirada", "expired token",
                     "token has expired", "credencial expirada",
                     "credencial_expirada", "credential expired",
                     "sesión expirada", "sesion expirada",
                     "401", "unauthorized", "no autorizado", "invalid_grant",
                     "invalid grant", "authentication failed",
                     "autenticación fallida", "autenticacion fallida",
                     "code 190", "oauthexception", "invalid oauth access token")


# ============================================================================
# Escritura de secretos
# ============================================================================
def nombre_secreto(ref: str) -> str:
    """Convierte una referencia lógica en un nombre de secreto válido.

    Key Vault solo admite `[0-9a-zA-Z-]` de hasta 127 caracteres en el nombre
    del secreto, así que `kv://<uuid>/<tipo>` se traduce reemplazando todo lo
    que no sea alfanumérico por `-`. El guion sí se conserva porque los UUID lo
    llevan y son la parte que identifica a la empresa.
    """
    limpio = re.sub(r"[^0-9a-zA-Z-]", "-", ref or "").strip("-")
    return (limpio or "secreto")[:127]


def _validar_meta_secreto(
    datos: dict,
    *,
    expected_cid=None,
    expected_tipo: str | None = None,
) -> None:
    """Verifica `_meta` cuando está presente en el secreto leído del vault."""
    if "_meta" not in datos:
        return
    meta = datos["_meta"]
    if not isinstance(meta, dict):
        raise CredencialError("Metadatos de secreto inválidos en la bóveda")
    if expected_cid is not None and str(meta.get("company_id") or "") != str(expected_cid):
        raise CredencialError("El secreto no pertenece a la empresa esperada")
    if expected_tipo is not None and str(meta.get("tipo") or "") != str(expected_tipo):
        raise CredencialError("El secreto no corresponde al tipo de integración esperado")


def _parsear_secreto(
    raw: str | bytes | None,
    *,
    expected_cid=None,
    expected_tipo: str | None = None,
) -> dict | None:
    """Parsea JSON de un secreto sin encadenar ni exponer el contenido."""
    if raw is None:
        return None
    datos = None
    invalido = False
    try:
        texto = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
        datos = json.loads(texto)
    except (UnicodeDecodeError, ValueError, TypeError):
        invalido = True
    if invalido or not isinstance(datos, dict):
        raise CredencialError("Formato de secreto inválido en la bóveda")
    _validar_meta_secreto(datos, expected_cid=expected_cid, expected_tipo=expected_tipo)
    return datos


def _aws_error_code(exc: Exception) -> str:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        err = resp.get("Error")
        if isinstance(err, dict):
            return str(err.get("Code") or "")
    return ""


def _es_no_encontrado(exc: Exception) -> bool:
    """Detecta respuestas de ausencia o soft-delete sin exponer payloads."""
    status = getattr(exc, "status_code", None)
    if status == 404:
        return True
    err_code = str(getattr(exc, "error_code", "") or "").lower()
    resp_code = _aws_error_code(exc).lower()
    nombre = type(exc).__name__.lower()
    msg = str(exc).lower()
    if err_code in ("secretnotfound", "secretdisabled", "resourcenotfound"):
        return True
    if resp_code == "resourcenotfoundexception":
        return True
    if resp_code == "invalidrequestexception" and any(
        k in msg for k in ("scheduled for deletion", "marked for deletion", "deleted")
    ):
        return True
    if "notfound" in nombre or isinstance(exc, KeyError):
        return True
    return any(
        k in msg
        for k in (
            "secretnotfound",
            "resourcenotfound",
            "secret not found",
            "secret is disabled",
            "secret version is in destroyed state",
            "secret version is disabled",
            "scheduled for deletion",
            "marked for deletion",
            "currently deleted",
        )
    )


def _version_num(ver_name: str) -> int | None:
    _, _, sufijo = (ver_name or "").rpartition("/versions/")
    return int(sufijo) if sufijo.isdigit() else None


class SecretWriter(ABC):
    """Escribe, lee y borra el secreto de una integración fuera de la base."""

    @abstractmethod
    def write(self, ref: str, secreto: dict) -> None:
        """Guarda `secreto` bajo `ref`. Sobrescribe si ya existía (rotación)."""

    @abstractmethod
    def read(
        self,
        ref: str,
        *,
        expected_cid=None,
        expected_tipo: str | None = None,
    ) -> dict | None:
        """Lee el secreto de `ref`. Retorna `None` si no existe o fue borrado."""

    @abstractmethod
    def delete(self, ref: str) -> bool:
        """Borra el secreto de `ref`. True si borró o no existía; False si falló."""

    def _run_read(
        self,
        op,
        proveedor: str,
        *,
        expected_cid=None,
        expected_tipo: str | None = None,
    ) -> dict | None:
        raw = None
        err_cls: str | None = None
        try:
            raw = op()
        except Exception as exc:      # noqa: BLE001
            if _es_no_encontrado(exc):
                return None
            err_cls = _aws_error_code(exc) or type(exc).__name__
        if err_cls is not None:
            raise CredencialError(f"Error al leer secreto en {proveedor} ({err_cls})")
        return _parsear_secreto(
            raw, expected_cid=expected_cid, expected_tipo=expected_tipo
        )

    def _run_delete(self, ref: str, op, proveedor: str) -> bool:
        try:
            op()
            logger.info("secreto borrado de %s (ref=%s)", proveedor, ref)
            return True
        except Exception as e:      # noqa: BLE001
            if _es_no_encontrado(e):
                return True
            logger.warning("no se pudo borrar el secreto %s: %s", ref, type(e).__name__)
            return False


class KeyVaultSecretWriter(SecretWriter):
    """Azure Key Vault con `DefaultAzureCredential` (producción).

    El import del SDK es perezoso para que la API arranque sin las librerías de
    Azure cuando `SECRET_BACKEND=local`, igual que en `services/crypto.py`.
    """

    def __init__(self, vault_url: str):
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient

        self._cliente = SecretClient(
            vault_url=vault_url,
            credential=DefaultAzureCredential(),
            connection_timeout=3,
            read_timeout=5,
        )

    def write(self, ref: str, secreto: dict) -> None:
        nombre = nombre_secreto(ref)
        payload = json.dumps(secreto, separators=(",", ":"))
        try:
            self._cliente.set_secret(nombre, payload, timeout=5)
        except Exception as exc:
            msg = str(exc).lower()
            if "deleted" in msg or "conflict" in msg:
                self._cliente.begin_recover_deleted_secret(nombre, timeout=5).wait(timeout=5)
                self._cliente.set_secret(nombre, payload, timeout=5)
            else:
                raise
        logger.info("secreto escrito en Key Vault (ref=%s)", ref)

    def read(
        self,
        ref: str,
        *,
        expected_cid=None,
        expected_tipo: str | None = None,
    ) -> dict | None:
        nombre = nombre_secreto(ref)
        return self._run_read(
            lambda: getattr(self._cliente.get_secret(nombre, timeout=5), "value", None),
            "Key Vault",
            expected_cid=expected_cid,
            expected_tipo=expected_tipo,
        )

    def delete(self, ref: str) -> bool:
        return self._run_delete(
            ref,
            lambda: self._cliente.begin_delete_secret(
                nombre_secreto(ref), timeout=5
            ).wait(timeout=5),
            "Key Vault",
        )


class AwsSecretsManagerWriter(SecretWriter):
    """AWS Secrets Manager con upsert y recuperación de secretos borrados."""

    def __init__(self, region: str = "", prefix: str = "acredittia"):
        import boto3
        from botocore.config import Config

        kw = {"region_name": region} if region else {}
        kw["config"] = Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2})
        self._sm = boto3.client("secretsmanager", **kw)
        self._prefix = (prefix or "").strip("/")

    def _sid(self, ref: str) -> str:
        base = nombre_secreto(ref)
        return f"{self._prefix}/{base}" if self._prefix else base

    def write(self, ref: str, secreto: dict) -> None:
        sid = self._sid(ref)
        payload = json.dumps(secreto, separators=(",", ":"))
        try:
            self._sm.put_secret_value(SecretId=sid, SecretString=payload)
        except Exception as exc:
            code = _aws_error_code(exc)
            msg = str(exc).lower()
            if code == "ResourceNotFoundException" or "not found" in msg:
                self._sm.create_secret(Name=sid, SecretString=payload)
            elif code == "InvalidRequestException" or "scheduled for deletion" in msg:
                self._sm.restore_secret(SecretId=sid)
                self._sm.put_secret_value(SecretId=sid, SecretString=payload)
            else:
                raise
        logger.info("secreto escrito en AWS Secrets Manager (ref=%s)", ref)

    def read(
        self,
        ref: str,
        *,
        expected_cid=None,
        expected_tipo: str | None = None,
    ) -> dict | None:
        sid = self._sid(ref)

        def _fetch():
            res = self._sm.get_secret_value(SecretId=sid) or {}
            raw = res.get("SecretString")
            return res.get("SecretBinary") if raw is None else raw

        return self._run_read(
            _fetch,
            "AWS Secrets Manager",
            expected_cid=expected_cid,
            expected_tipo=expected_tipo,
        )

    def delete(self, ref: str) -> bool:
        return self._run_delete(
            ref,
            lambda: self._sm.delete_secret(
                SecretId=self._sid(ref), RecoveryWindowInDays=7
            ),
            "AWS Secrets Manager",
        )


class GcpSecretManagerWriter(SecretWriter):
    """Google Cloud Secret Manager con limpieza de versiones previas al rotar."""

    def __init__(self, project_id: str):
        from google.cloud import secretmanager

        self._project_id = project_id
        self._client = secretmanager.SecretManagerServiceClient()

    def _parent(self) -> str:
        return f"projects/{self._project_id}"

    def _secret_path(self, ref: str) -> str:
        return f"projects/{self._project_id}/secrets/{nombre_secreto(ref)}"

    def write(self, ref: str, secreto: dict) -> None:
        sid = nombre_secreto(ref)
        secret_path = self._secret_path(ref)
        try:
            self._client.get_secret(request={"name": secret_path}, timeout=5.0)
        except Exception as exc:
            if not _es_no_encontrado(exc):
                raise
            try:
                self._client.create_secret(
                    request={
                        "parent": self._parent(),
                        "secret_id": sid,
                        "secret": {"replication": {"automatic": {}}},
                    },
                    timeout=5.0,
                )
            except Exception as create_exc:
                if "alreadyexists" not in type(create_exc).__name__.lower() and "already exists" not in str(create_exc).lower():
                    raise
        payload = json.dumps(secreto, separators=(",", ":")).encode("utf-8")
        nueva = self._client.add_secret_version(
            request={"parent": secret_path, "payload": {"data": payload}},
            timeout=5.0,
        )
        nueva_num = _version_num(getattr(nueva, "name", ""))
        for ver in self._client.list_secret_versions(
            request={"parent": secret_path}, timeout=5.0
        ):
            estado = getattr(ver.state, "name", ver.state)
            if estado not in ("ENABLED", 1) or ver.name == nueva.name:
                continue
            ver_num = _version_num(getattr(ver, "name", ""))
            # Destruye solo versiones estrictamente anteriores para no dejar un
            # read/write concurrente sin una versión ENABLED legible.
            if nueva_num is None or ver_num is None or ver_num >= nueva_num:
                continue
            try:
                self._client.destroy_secret_version(
                    request={"name": ver.name}, timeout=5.0
                )
            except Exception:  # noqa: BLE001
                pass
        logger.info("secreto escrito en GCP Secret Manager (ref=%s)", ref)

    def read(
        self,
        ref: str,
        *,
        expected_cid=None,
        expected_tipo: str | None = None,
    ) -> dict | None:
        version_path = f"{self._secret_path(ref)}/versions/latest"

        def _fetch():
            res = self._client.access_secret_version(
                request={"name": version_path}, timeout=5.0
            )
            payload = getattr(res, "payload", None)
            return getattr(payload, "data", None) if payload is not None else None

        return self._run_read(
            _fetch,
            "GCP Secret Manager",
            expected_cid=expected_cid,
            expected_tipo=expected_tipo,
        )

    def delete(self, ref: str) -> bool:
        return self._run_delete(
            ref,
            lambda: self._client.delete_secret(
                request={"name": self._secret_path(ref)}, timeout=5.0
            ),
            "GCP Secret Manager",
        )


class LocalSecretWriter(SecretWriter):
    """Archivo JSON en `KEYS_DIR/secrets.json`.

    **SOLO desarrollo y tests.** Los secretos quedan en claro en el disco del
    contenedor; no hay rotación, ni auditoría, ni borrado seguro. En cualquier
    entorno compartido hay que usar un vault gestionado (`azure`, `aws`, `gcp`).
    """

    def __init__(self, keys_dir: str):
        self.dir = keys_dir
        os.makedirs(keys_dir, exist_ok=True)
        logger.warning("LocalSecretWriter activo: los secretos de integración "
                       "quedan en claro en %s. Solo para desarrollo.", self.ruta)

    @property
    def ruta(self) -> str:
        return os.path.join(self.dir, "secrets.json")

    def _cargar(self) -> dict:
        if not os.path.exists(self.ruta):
            return {}
        try:
            with open(self.ruta, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            logger.warning("secrets.json ilegible; se reinicia vacío")
            return {}

    def _guardar(self, datos: dict) -> None:
        fd = os.open(self.ruta, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)

    def write(self, ref: str, secreto: dict) -> None:
        datos = self._cargar()
        datos[ref] = secreto
        self._guardar(datos)

    def read(
        self,
        ref: str,
        *,
        expected_cid=None,
        expected_tipo: str | None = None,
    ) -> dict | None:
        if not os.path.exists(self.ruta):
            return None
        mapa = None
        fallo = False
        try:
            with open(self.ruta, encoding="utf-8") as f:
                mapa = json.load(f)
        except (OSError, ValueError):
            fallo = True
        if fallo or not isinstance(mapa, dict):
            raise CredencialError("No se pudo leer la bóveda local")
        if ref not in mapa or mapa[ref] is None:
            return None
        entrada = mapa[ref]
        if isinstance(entrada, str):
            return _parsear_secreto(
                entrada, expected_cid=expected_cid, expected_tipo=expected_tipo
            )
        if not isinstance(entrada, dict):
            raise CredencialError("Formato de secreto inválido en la bóveda")
        _validar_meta_secreto(
            entrada, expected_cid=expected_cid, expected_tipo=expected_tipo
        )
        return dict(entrada)

    def delete(self, ref: str) -> bool:
        try:
            if not os.path.exists(self.ruta):
                return True
            with open(self.ruta, encoding="utf-8") as f:
                datos = json.load(f)
            if not isinstance(datos, dict):
                raise ValueError("secrets.json inválido")
            if datos.pop(ref, None) is not None:
                self._guardar(datos)
            return True
        except Exception as e:      # noqa: BLE001
            logger.warning("no se pudo borrar el secreto %s: %s", ref, type(e).__name__)
            return False


_writer: SecretWriter | None = None


def get_secret_writer() -> SecretWriter:
    """Backend de secretos según `SECRET_BACKEND` (o `JWE_BACKEND`)."""
    global _writer
    if _writer is None:
        backend = (settings.secret_backend or settings.jwe_backend).lower()
        if backend in ("keyvault", "azure"):
            if not settings.azure_keyvault_url:
                raise CredencialError("AZURE_KEYVAULT_URL no configurada")
            _writer = KeyVaultSecretWriter(settings.azure_keyvault_url)
        elif backend == "aws":
            _writer = AwsSecretsManagerWriter(
                settings.aws_region, settings.aws_secrets_prefix
            )
        elif backend == "gcp":
            if not settings.gcp_project_id:
                raise CredencialError("GCP_PROJECT_ID no configurado")
            _writer = GcpSecretManagerWriter(settings.gcp_project_id)
        elif backend == "local":
            _writer = LocalSecretWriter(settings.keys_dir)
        else:
            raise CredencialError(f"SECRET_BACKEND no soportado: {backend}")
    return _writer


def reset_secret_writer() -> None:
    """Para tests: fuerza la reconstrucción del writer."""
    global _writer
    _writer = None


def ref_de_integracion(company_id, tipo: str) -> str:
    """Referencia lógica del secreto de una integración.

    Es determinista sobre `(company_id, tipo)` —la misma clave única que tiene
    la tabla—, así que una rotación reescribe el mismo secreto y no deja huérfano
    el anterior.
    """
    return f"kv://{company_id}/{tipo}"


# ============================================================================
# Conectores
# ============================================================================
class ConectorNoImplementado(RuntimeError):
    """El conector existe como interfaz pero todavía no habla con el sistema."""


class Conector(ABC):
    """Interfaz común de sincronización (§16).

    Una corrida hace dos cosas: **empuja** hacia la plataforma del mandante el
    estado de acreditación de la empresa (personal y equipos con sus documentos
    vigentes) y **trae** de vuelta las observaciones que el mandante haya
    registrado, para convertirlas en alertas y en documentos rechazados.

    `sincronizar` devuelve `(registros_procesados, mensaje)`. Puede escribir en
    `db` —es la sesión del worker, con el tenant ya fijado— pero **no** debe
    hacer `commit`: quien lo hace es la tarea, después de escribir el `SyncLog`,
    para que el resultado de la corrida y su registro entren en la misma
    transacción.
    """

    #: clave del enum `integracion_tipo` que atiende este conector
    TIPO: str = ""

    @abstractmethod
    def sincronizar(self, db: Session, integracion: Integracion) -> tuple[int, str]:
        """Ejecuta una corrida. Devuelve (registros_procesados, mensaje)."""

    def _pendiente(self, detalle: str) -> ConectorNoImplementado:
        """Excepción con el nombre de la plataforma, no con el del enum."""
        nombre = NOMBRE_PLATAFORMA.get(self.TIPO, self.TIPO or "la plataforma")
        return ConectorNoImplementado(
            f"El conector de {nombre} todavía no está implementado: {detalle}")


class _PortalMandanteConector(Conector):
    """Conector REST configurable para portales de mandantes (SIGA, WorkMate, MetaContratas, Webcontrol).

    Lee `endpoint`, `auth_type`, `auth_header`, `push_path`, `pull_path`, `health_path` y
    `contrato_id` desde `integracion.config` y las credenciales desde bóveda.
    """

    def sincronizar(self, db: Session, integracion: Integracion) -> tuple[int, str]:
        from ...models import Contrato, Documento, Sujeto
        from .portal_mandante_client import (
            PortalMandanteClient,
            get_portal_transport_factory,
        )

        cid = integracion.company_id
        cfg = dict(integracion.config or {})
        ref = integracion.credenciales_ref
        nombre = NOMBRE_PLATAFORMA.get(self.TIPO, self.TIPO)

        endpoint = str(cfg.get("endpoint") or "").strip()
        if not endpoint:
            raise ValueError(f"Configure config.endpoint HTTPS de {nombre} antes de sincronizar")

        contrato_id_cfg: uuid.UUID | None = None
        if cfg.get("contrato_id"):
            try:
                contrato_id_cfg = uuid.UUID(str(cfg["contrato_id"]))
            except ValueError as exc:
                raise ValueError(f"contrato_id inválido en configuración de {nombre}") from exc

        push_path = str(cfg.get("push_path") or "").strip() or None
        pull_path = str(cfg.get("pull_path") or "").strip() or None
        health_path = str(cfg.get("health_path") or "").strip() or None
        auth_type = str(cfg.get("auth_type") or "bearer").strip().lower()
        auth_header = str(cfg.get("auth_header") or "").strip() or None

        # Preparar snapshot a empujar ANTES de liberar transacción para I/O externo.
        payload_push: dict | None = None
        total_enviados = 0
        if push_path:
            q_ct = select(Contrato).where(Contrato.company_id == cid)
            if contrato_id_cfg is not None:
                q_ct = q_ct.where(Contrato.id == contrato_id_cfg)
            contratos = list(db.scalars(q_ct))
            ct_ids = [c.id for c in contratos]

            q_suj = select(Sujeto).where(
                Sujeto.company_id == cid,
                Sujeto.estado != "baja",
                Sujeto.anonimizado_at.is_(None),
            )
            if ct_ids:
                q_suj = q_suj.where(Sujeto.contrato_id.in_(ct_ids))
            sujetos = list(db.scalars(q_suj))

            q_doc = select(Documento).where(Documento.company_id == cid)
            if ct_ids:
                q_doc = q_doc.where(Documento.contrato_id.in_(ct_ids))
            docs = list(db.scalars(q_doc))

            payload_push = {
                "plataforma": self.TIPO,
                "company_id": str(cid),
                "generado_en": datetime.now(timezone.utc).isoformat(),
                "contratos": [
                    {
                        "id": str(c.id),
                        "codigo": c.codigo,
                        "nombre": c.nombre,
                        "estado": c.estado,
                    }
                    for c in contratos
                ],
                "sujetos": [
                    {
                        "id": str(s.id),
                        "contrato_id": str(s.contrato_id) if s.contrato_id else None,
                        "tipo": s.tipo,
                        "nombre": s.nombre,
                        "rut": s.rut,
                        "patente": s.patente,
                        "cargo": s.cargo,
                        "estado": s.estado,
                    }
                    for s in sujetos
                ],
                "documentos": [
                    {
                        "id": str(d.id),
                        "contrato_id": str(d.contrato_id) if d.contrato_id else None,
                        "sujeto_id": str(d.sujeto_id) if d.sujeto_id else None,
                        "titulo": d.titulo,
                        "estado": d.estado,
                        "vence": d.vence.isoformat() if d.vence else None,
                        "estado_plataforma": d.estado_plataforma,
                    }
                    for d in docs
                ],
            }
            total_enviados = len(docs)

        db.rollback()

        if not ref or ref != ref_de_integracion(cid, self.TIPO):
            raise CredencialError(
                f"CREDENCIAL_EXPIRADA: referencia de credenciales de {nombre} inválida"
            )
        secreto = get_secret_writer().read(ref, expected_cid=cid, expected_tipo=self.TIPO)
        if not isinstance(secreto, dict) or not secreto:
            raise CredencialError(
                f"CREDENCIAL_EXPIRADA: credenciales de {nombre} no configuradas en bóveda"
            )

        factory = get_portal_transport_factory()
        transport = factory() if factory else None
        try:
            client = PortalMandanteClient(
                endpoint,
                secreto,
                auth_type=auth_type,
                auth_header=auth_header,
                transport=transport,
            )
        finally:
            secreto.clear()

        observaciones: list[dict] = []
        if push_path and payload_push is not None:
            client.push_estado(push_path, payload_push)
        if pull_path:
            observaciones = client.pull_observaciones(pull_path)
        if not push_path and not pull_path:
            client.verificar_conexion(health_path)

        alertas_creadas = 0
        for obs in observaciones:
            motivo = str(
                obs.get("motivo")
                or obs.get("mensaje")
                or obs.get("descripcion")
                or obs.get("observation")
                or ""
            ).strip()
            if not motivo:
                continue
            ref_suj = str(obs.get("rut") or obs.get("patente") or obs.get("documento") or "").strip()
            titulo_alerta = f"Observación {nombre}: {ref_suj}" if ref_suj else f"Observación {nombre}"
            existe = db.scalar(
                select(Alerta.id).where(
                    Alerta.company_id == cid,
                    Alerta.estado != "resuelta",
                    Alerta.titulo == titulo_alerta[:200],
                    Alerta.descripcion == motivo[:1000],
                )
            )
            if existe is None:
                db.add(
                    Alerta(
                        company_id=cid,
                        contrato_id=contrato_id_cfg,
                        severidad="alta",
                        estado="nueva",
                        origen="integracion",
                        plataforma=self.TIPO,
                        titulo=titulo_alerta[:200],
                        descripcion=motivo[:1000],
                    )
                )
                alertas_creadas += 1

        procesados = total_enviados + len(observaciones)
        partes_msg: list[str] = []
        if push_path:
            partes_msg.append(f"{total_enviados} documento(s) enviados")
        if pull_path:
            partes_msg.append(f"{len(observaciones)} observación(es) leídas ({alertas_creadas} alerta(s) nueva(s))")
        if not partes_msg:
            partes_msg.append("conexión verificada correctamente")
        return (
            procesados,
            f"Sincronización {nombre} completada: {', '.join(partes_msg)}.",
        )


class SigaConector(_PortalMandanteConector):
    """SIGA (portal de contratistas de faenas mineras, REST configurable)."""

    TIPO = "siga"


class WorkmateConector(_PortalMandanteConector):
    """WorkMate (gestión documental de contratistas, REST configurable)."""

    TIPO = "workmate"


class MetacontratasConector(_PortalMandanteConector):
    """MetaContratas (control de acceso y documentación, REST configurable)."""

    TIPO = "metacontratas"


class WebcontrolConector(_PortalMandanteConector):
    """Webcontrol (control documental y acceso vehicular, REST configurable)."""

    TIPO = "webcontrol"


class WhatsappConector(Conector):
    """WhatsApp Business API (verificación de token y plantilla aprobada)."""

    TIPO = "whatsapp"

    def sincronizar(self, db: Session, integracion: Integracion) -> tuple[int, str]:
        from .whatsapp import verificar_conexion_whatsapp

        cid = integracion.company_id
        cfg = dict(integracion.config or {})
        ref = integracion.credenciales_ref

        waba_id = str(cfg.get("waba_id") or "").strip()
        if not waba_id and settings.app_env != "production" and not cfg.get("phone_number_id"):
            waba_id = (settings.whatsapp_waba_id or "").strip()
        if not waba_id:
            raise ValueError("waba_id no configurado en la integración de WhatsApp")

        # Liberar transacción de lectura antes de ejecutar I/O externo (bóveda + Meta Graph API).
        db.rollback()
        if not ref or ref != ref_de_integracion(cid, "whatsapp"):
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: referencia de credenciales de WhatsApp inválida"
            )
        secreto = get_secret_writer().read(ref, expected_cid=cid, expected_tipo="whatsapp")
        access_token = str((secreto or {}).get("access_token") or "").strip()
        if isinstance(secreto, dict):
            secreto.clear()
        if not access_token:
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: access_token de WhatsApp no configurado en bóveda"
            )

        template_alerta = cfg.get("template_alerta")
        return verificar_conexion_whatsapp(
            waba_id,
            access_token,
            template_alerta=template_alerta,
        )


class GdriveConector(Conector):
    """Google Drive API v3: verifica carpeta destino y respalda índice JSON del expediente."""

    TIPO = "gdrive"

    def sincronizar(self, db: Session, integracion: Integracion) -> tuple[int, str]:
        from ...models import Contrato, Documento
        from .gdrive_client import (
            GdriveClient,
            get_gdrive_transport_factory,
            validar_folder_id,
        )

        cid = integracion.company_id
        cfg = dict(integracion.config or {})
        ref = integracion.credenciales_ref
        folder_id = validar_folder_id(cfg.get("folder_id"))

        contratos = list(db.scalars(select(Contrato).where(Contrato.company_id == cid)))
        docs = list(db.scalars(select(Documento).where(Documento.company_id == cid)))
        ahora = datetime.now(timezone.utc)
        manifiesto = {
            "generado_en": ahora.isoformat(),
            "company_id": str(cid),
            "contratos_total": len(contratos),
            "documentos_total": len(docs),
            "contratos": [
                {"id": str(c.id), "codigo": c.codigo, "nombre": c.nombre, "estado": c.estado}
                for c in contratos
            ],
            "documentos": [
                {
                    "id": str(d.id),
                    "contrato_id": str(d.contrato_id) if d.contrato_id else None,
                    "titulo": d.titulo,
                    "estado": d.estado,
                    "vence": d.vence.isoformat() if d.vence else None,
                }
                for d in docs
            ],
        }
        contenido = json.dumps(manifiesto, ensure_ascii=False, indent=2).encode("utf-8")
        nombre_archivo = f"acredittia_respaldo_{ahora.strftime('%Y%m%d_%H%M%S')}.json"

        db.rollback()

        if not ref or ref != ref_de_integracion(cid, "gdrive"):
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: referencia de credenciales de Google Drive inválida"
            )
        secreto = get_secret_writer().read(ref, expected_cid=cid, expected_tipo="gdrive")
        if not isinstance(secreto, dict) or not secreto:
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: credenciales de Google Drive no configuradas en bóveda"
            )

        access_token = str(secreto.get("access_token") or secreto.get("api_key") or "").strip()
        refresh_token = str(secreto.get("refresh_token") or "").strip()
        client_id = str(secreto.get("client_id") or "").strip()
        client_secret = str(secreto.get("client_secret") or "").strip()
        secreto.clear()

        factory = get_gdrive_transport_factory()
        transport = factory() if factory else None
        client = GdriveClient(
            access_token=access_token or None,
            refresh_token=refresh_token or None,
            client_id=client_id or None,
            client_secret=client_secret or None,
            transport=transport,
        )
        res = client.sincronizar_carpeta(
            folder_id,
            nombre_manifiesto=nombre_archivo,
            contenido_manifiesto=contenido,
        )
        return (
            len(docs),
            f"Google Drive sincronizado en '{res['carpeta_nombre']}': "
            f"{res['archivos_existentes']} archivo(s) existentes y manifiesto "
            f"{res['manifiesto_nombre']} respaldado ({len(docs)} documento(s)).",
        )


class BukConector(Conector):
    """BUK RR.HH.: importa trabajadores activos desde Buk y actualiza nóminas abiertas."""

    TIPO = "buk"

    def sincronizar(self, db: Session, integracion: Integracion) -> tuple[int, str]:
        from ...models import Contrato, PeriodoLaboral, Sujeto
        from .buk_client import (
            BukClient,
            extraer_subdominio_buk,
            get_buk_transport_factory,
        )
        from .buk_sync import importar_trabajadores_buk_en_db

        cid = integracion.company_id
        cfg = dict(integracion.config or {})
        ref = integracion.credenciales_ref
        subdominio = extraer_subdominio_buk(cfg)

        # Liberar transacción antes de consultar bóveda externa o API de Buk.
        db.rollback()

        if ref and ref != ref_de_integracion(cid, "buk"):
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: referencia de credenciales de Buk inválida"
            )
        secreto = (
            get_secret_writer().read(ref, expected_cid=cid, expected_tipo="buk")
            if ref
            else None
        )
        api_key = ""
        if isinstance(secreto, dict):
            api_key = str(secreto.get("api_key") or secreto.get("auth_token") or "").strip()
            secreto.clear()

        def _refrescar_periodos(contrato_filtro: uuid.UUID | None = None) -> tuple[int, int]:
            from ...routers.platform.periodos_laborales import calcular_kpis_periodo

            trabajadores = list(db.scalars(
                select(Sujeto).where(
                    Sujeto.company_id == cid,
                    Sujeto.tipo == "trabajador",
                    Sujeto.estado != "baja",
                    Sujeto.anonimizado_at.is_(None),
                )
            ))
            q_per = (
                select(PeriodoLaboral)
                .join(Contrato, Contrato.id == PeriodoLaboral.contrato_id)
                .where(
                    Contrato.company_id == cid,
                    PeriodoLaboral.estado != "cerrado",
                )
            )
            if contrato_filtro is not None:
                q_per = q_per.where(PeriodoLaboral.contrato_id == contrato_filtro)
            periodos_abiertos = list(db.scalars(q_per))
            por_contrato: dict[uuid.UUID, list[dict]] = {}
            for t in trabajadores:
                if not t.contrato_id:
                    continue
                por_contrato.setdefault(t.contrato_id, []).append({
                    "id": str(t.id),
                    "nombre": t.nombre,
                    "rut": t.rut,
                    "cargo": t.cargo or "Trabajador",
                    "estado": "vigente",
                })
            actualizados_p = 0
            for per in periodos_abiertos:
                per.nomina_snapshot = por_contrato.get(per.contrato_id, [])
                calcular_kpis_periodo(db, per)
                actualizados_p += 1
            return len(trabajadores), actualizados_p

        if not api_key:
            if settings.app_env not in ("development", "test"):
                raise CredencialError(
                    "CREDENCIAL_EXPIRADA: credenciales de Buk no configuradas en bóveda"
                )
            # Respaldo local únicamente en development/test (compuerta §6).
            n_trab, actualizados = _refrescar_periodos()
            return (
                n_trab,
                f"Sincronización respaldo local BUK completada: {n_trab} trabajador(es) "
                f"activos y {actualizados} período(s) laboral(es) actualizados.",
            )

        if not subdominio:
            raise ValueError("subdominio de Buk no configurado en la integración")

        contrato_id_cfg: uuid.UUID | None = None
        if cfg.get("contrato_id"):
            try:
                contrato_id_cfg = uuid.UUID(str(cfg["contrato_id"]))
            except ValueError as exc:
                raise ValueError("contrato_id inválido en configuración de Buk") from exc

        factory = get_buk_transport_factory()
        transport = factory() if factory else None
        client = BukClient(subdominio, api_key, transport=transport)
        empleados = client.listar_empleados_activos()

        resumen = importar_trabajadores_buk_en_db(
            db,
            cid,
            empleados,
            contrato_id=contrato_id_cfg,
            user_id=None,
            marcar_bajas=not client.paginacion_incompleta,
            proveedor="buk",
        )

        _, actualizados_per = _refrescar_periodos(contrato_id_cfg)

        return (
            resumen["total_sincronizados"],
            f"Sincronización API BUK completada: {resumen['creados']} nuevos, "
            f"{resumen['actualizados']} actualizados, {resumen['bajas']} bajas "
            f"y {actualizados_per} período(s) actualizado(s).",
        )


class TalanaConector(Conector):
    """Talana RR.HH.: importa trabajadores activos desde Talana y actualiza nóminas abiertas."""

    TIPO = "talana"

    def sincronizar(self, db: Session, integracion: Integracion) -> tuple[int, str]:
        from ...models import Contrato, PeriodoLaboral, Sujeto
        from .buk_sync import importar_trabajadores_buk_en_db
        from .talana_client import (
            TalanaClient,
            get_talana_transport_factory,
            normalizar_endpoint_talana,
        )

        cid = integracion.company_id
        cfg = dict(integracion.config or {})
        ref = integracion.credenciales_ref
        endpoint = normalizar_endpoint_talana(cfg.get("endpoint"))

        # Liberar transacción antes de consultar bóveda externa o API de Talana.
        db.rollback()

        if ref and ref != ref_de_integracion(cid, "talana"):
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: referencia de credenciales de Talana inválida"
            )
        secreto = (
            get_secret_writer().read(ref, expected_cid=cid, expected_tipo="talana")
            if ref
            else None
        )
        api_token = ""
        if isinstance(secreto, dict):
            api_token = str(
                secreto.get("api_token") or secreto.get("api_key") or secreto.get("token") or ""
            ).strip()
            secreto.clear()

        if not api_token:
            raise CredencialError(
                "CREDENCIAL_EXPIRADA: credenciales de Talana no configuradas en bóveda"
            )

        contrato_id_cfg: uuid.UUID | None = None
        if cfg.get("contrato_id"):
            try:
                contrato_id_cfg = uuid.UUID(str(cfg["contrato_id"]))
            except ValueError as exc:
                raise ValueError("contrato_id inválido en configuración de Talana") from exc

        factory = get_talana_transport_factory()
        transport = factory() if factory else None
        client = TalanaClient(api_token, endpoint=endpoint, transport=transport)
        empleados = client.listar_empleados_activos()

        resumen = importar_trabajadores_buk_en_db(
            db,
            cid,
            empleados,
            contrato_id=contrato_id_cfg,
            user_id=None,
            marcar_bajas=not client.paginacion_incompleta,
            proveedor="talana",
        )

        from ...routers.platform.periodos_laborales import calcular_kpis_periodo

        trabajadores = list(db.scalars(
            select(Sujeto).where(
                Sujeto.company_id == cid,
                Sujeto.tipo == "trabajador",
                Sujeto.estado != "baja",
                Sujeto.anonimizado_at.is_(None),
            )
        ))
        q_per = (
            select(PeriodoLaboral)
            .join(Contrato, Contrato.id == PeriodoLaboral.contrato_id)
            .where(
                Contrato.company_id == cid,
                PeriodoLaboral.estado != "cerrado",
            )
        )
        if contrato_id_cfg is not None:
            q_per = q_per.where(PeriodoLaboral.contrato_id == contrato_id_cfg)
        periodos_abiertos = list(db.scalars(q_per))
        por_contrato: dict[uuid.UUID, list[dict]] = {}
        for t in trabajadores:
            if not t.contrato_id:
                continue
            por_contrato.setdefault(t.contrato_id, []).append({
                "id": str(t.id),
                "nombre": t.nombre,
                "rut": t.rut,
                "cargo": t.cargo or "Trabajador",
                "estado": "vigente",
            })
        actualizados_per = 0
        for per in periodos_abiertos:
            per.nomina_snapshot = por_contrato.get(per.contrato_id, [])
            calcular_kpis_periodo(db, per)
            actualizados_per += 1

        return (
            resumen["total_sincronizados"],
            f"Sincronización API Talana completada: {resumen['creados']} nuevos, "
            f"{resumen['actualizados']} actualizados, {resumen['bajas']} bajas "
            f"y {actualizados_per} período(s) actualizado(s).",
        )


#: Registro por `integracion_tipo`. La tarea resuelve el conector aquí, así que
#: implementar uno de verdad es sustituir su clase sin tocar el router.
CONECTORES: dict[str, type[Conector]] = {
    "buk": BukConector,
    "talana": TalanaConector,
    "siga": SigaConector,
    "workmate": WorkmateConector,
    "metacontratas": MetacontratasConector,
    "webcontrol": WebcontrolConector,
    "whatsapp": WhatsappConector,
    "gdrive": GdriveConector,
}


# ============================================================================
# §8.2 — Resolución de credenciales de plataforma (solo worker)
# ============================================================================
def resolver_credencial_plataforma(db: Session, credencial_id) -> dict:
    """Descifra la credencial de una plataforma del mandante para usarla.

    **Solo el worker.** La consulta pide `plataforma_credenciales.credencial_jwe`,
    columna cuyo SELECT está revocado para `acredittia_app`: llamada con el rol
    de la API, PostgreSQL responde `permission denied for column credencial_jwe`
    y eso es el comportamiento correcto, no un error a sortear. El worker se
    conecta con `acredittia_worker`, que sí tiene ese GRANT (§10.2 del modelo de
    datos).

    Se validan `sub`, `cid` y `ctr` contra la fila leída: si no coinciden, el
    JWE fue copiado de otra credencial manipulando la base directamente.

    Cada resolución deja rastro en `actividad` con `tipo='visualizacion'` y el
    `jti` del token —nunca el payload— y actualiza `last_used_at`, de modo que
    una credencial que se usa sin que nadie lo haya pedido sea visible en el
    historial de la cuenta. La transacción se confirma aquí: la auditoría del
    descifrado no debe depender de que la sincronización termine bien.

    Devuelve `{usuario, password}`. El valor devuelto no se guarda, no se
    serializa y no se registra en ningún log.
    """
    cred_id = uuid.UUID(str(credencial_id))

    fila = db.execute(
        select(PlataformaCredencial.company_id,
               PlataformaCredencial.usuario,
               PlataformaCredencial.estado,
               PlataformaCredencial.expira_at,
               PlataformaCredencial.credencial_jwe,
               ContratoPlataforma.contrato_id.label("contrato_id"),
               ContratoPlataforma.nombre.label("plataforma"))
        .join(ContratoPlataforma,
              ContratoPlataforma.id == PlataformaCredencial.contrato_plataforma_id)
        .where(PlataformaCredencial.id == cred_id)).first()
    if fila is None:
        raise CredencialError(f"La credencial {cred_id} no existe")
    if fila.estado != "activa":
        raise CredencialError(
            f"La credencial {cred_id} está '{fila.estado}' y no se puede usar")

    # `descifrar_credencial` valida además iss, aud y exp, y jamás incluye el
    # secreto en el mensaje de sus excepciones.
    payload = descifrar_credencial(
        fila.credencial_jwe, esperado_sub=cred_id, esperado_cid=fila.company_id,
        esperado_ctr=fila.contrato_id)
    jti = payload.get("jti")

    ahora = datetime.now(timezone.utc)
    # UPDATE de Core: la fila no entra en el mapa de identidad de la sesión, así
    # que ningún refresh posterior intentará releer la columna revocada.
    db.execute(
        update(PlataformaCredencial)
        .where(PlataformaCredencial.id == cred_id)
        .values(last_used_at=ahora)
        .execution_options(synchronize_session=False))
    # Se escribe la fila a mano porque `actividad.log` no acepta `metadata`, y
    # aquí lo único que interesa guardar es el jti.
    db.add(Actividad(
        company_id=fila.company_id, user_id=None, tipo="visualizacion",
        modulo="integraciones",
        descripcion=redactar_pii(
            f"Credencial '{fila.usuario}' de '{fila.plataforma}' "
            f"descifrada por el worker de integración"
        ),
        entidad_tipo="plataforma_credencial", entidad_id=cred_id,
        plataforma=fila.plataforma, meta={"jti": jti},
    ))
    db.commit()
    logger.info("credencial %s resuelta (jti=%s)", cred_id, jti)

    return {"usuario": payload.get("usr"), "password": payload.get("pwd")}


# ============================================================================
# §16 — Tarea de sincronización
# ============================================================================
def sugiere_credencial_expirada(mensaje: str) -> bool:
    """¿El fallo apunta a la credencial y no al conector?

    Heurística por palabras clave sobre un mensaje de texto libre. Se usa solo
    para elegir el código del título de la alerta: un falso positivo hace que el
    usuario revise la credencial antes que el conector, no que se pierda nada.
    """
    texto = (mensaje or "").lower()
    return any(p in texto for p in PISTAS_CREDENCIAL)


def _titulo_alerta(tipo: str, mensaje: str) -> str:
    nombre = NOMBRE_PLATAFORMA.get(tipo, tipo)
    if sugiere_credencial_expirada(mensaje):
        return f"{CODIGO_CREDENCIAL_EXPIRADA}: credencial de {nombre} rechazada"
    return f"Falló la sincronización con {nombre}"


@tarea("sincronizar_integracion")
def sincronizar_integracion(integracion_id: str, company_id: str,
                            corrida: str | None = None) -> None:
    """Ejecuta una corrida de sincronización y deja constancia del resultado.

    El `SyncLog` se escribe **al terminar**, con el resultado real: un log
    creado al empezar y corregido después dejaría corridas colgadas en un estado
    provisional cada vez que el worker se reinicie a mitad de trabajo.

    La corrida nunca propaga la excepción: un fallo marca la integración
    `con_error`, escribe el log y genera una `Alerta` de origen `integracion`
    con severidad `alta`. Si el mensaje apunta a la credencial, el título lleva
    el código `CREDENCIAL_EXPIRADA`, porque la acción del usuario es rotar la
    clave y no reintentar.
    """
    cid = uuid.UUID(company_id)
    iid = uuid.UUID(integracion_id)
    inicio = datetime.now(timezone.utc)

    with worker_session(company_id=cid) as db:
        integ = db.get(Integracion, iid)
        if integ is None or integ.company_id != cid:
            logger.error("integración %s inexistente o de otra empresa", iid)
            return
        if integ.estado == "desconectada":
            # Puede pasar con la sync programada: la integración se desconectó
            # entre la planificación y la ejecución. No es un error de corrida.
            logger.info("integración %s desconectada; corrida omitida", iid)
            return

        tipo = integ.tipo
        registros, mensaje, ok = 0, "", False
        try:
            clase = CONECTORES.get(tipo)
            if clase is None:
                raise ConectorNoImplementado(
                    f"No hay conector registrado para el tipo '{tipo}'")
            registros, mensaje = clase().sincronizar(db, integ)
            ok = True
        except ConectorNoImplementado as e:
            mensaje = str(e)
            logger.warning("integración %s (%s): %s", iid, tipo, mensaje)
        except Exception as e:      # noqa: BLE001
            mensaje = f"{type(e).__name__}: {e}"
            logger.exception("integración %s (%s) falló", iid, tipo)

        fin = datetime.now(timezone.utc)
        try:
            if not ok:
                # Se descarta lo que el conector hubiera dejado a medias antes
                # de escribir el log; si no, una corrida fallida podría
                # confirmar cambios parciales junto con su propio SyncLog.
                db.rollback()

            integ = db.get(Integracion, iid)
            if integ is None or integ.company_id != cid or integ.estado == "desconectada":
                db.rollback()
                logger.info(
                    "integración %s eliminada o desconectada durante la corrida; cierre omitido",
                    iid,
                )
                return

            mensaje_seguro = redactar_pii(mensaje) if mensaje else ""
            db.add(SyncLog(
                integracion_id=iid, company_id=cid,
                status="exito" if ok else "error",
                mensaje=mensaje_seguro[:2000] if mensaje_seguro else None,
                registros_procesados=registros, started_at=inicio,
                finished_at=fin,
            ))
            integ.estado = "activa" if ok else "con_error"
            integ.updated_at = fin
            if ok:
                integ.ultima_sync_at = fin

            if ok:
                actividad.log(
                    db, cid, "actualizacion", "integraciones",
                    redactar_pii(
                        f"Sincronización con {NOMBRE_PLATAFORMA.get(tipo, tipo)} "
                        f"completada ({registros} registros)"
                    ), user_id=None,
                    entidad_tipo="integracion", entidad_id=iid, plataforma=tipo)
            else:
                titulo_alerta = _titulo_alerta(tipo, mensaje_seguro)
                db.add(Alerta(
                    company_id=cid, severidad="alta", estado="nueva",
                    origen="integracion", titulo=titulo_alerta,
                    descripcion=mensaje_seguro[:1000], plataforma=tipo,
                ))
                actividad.log(
                    db, cid, "actualizacion", "integraciones",
                    redactar_pii(
                        f"Sincronización con {NOMBRE_PLATAFORMA.get(tipo, tipo)} "
                        f"falló: {mensaje_seguro[:200]}"
                    ), user_id=None,
                    entidad_tipo="integracion", entidad_id=iid, plataforma=tipo)
                try:
                    from .whatsapp import despachar_alerta_whatsapp
                    despachar_alerta_whatsapp(
                        db,
                        cid,
                        "sync_fallida",
                        titulo_alerta,
                        mensaje_seguro[:300],
                        plataforma_origen=tipo,
                    )
                except Exception:  # noqa: BLE001
                    logger.warning("no se pudo despachar sync_fallida por WhatsApp para %s", iid)
            db.commit()
            logger.info("integración %s: corrida %s cerrada como %s "
                        "(%s registros)", iid, corrida or "-",
                        "exito" if ok else "error", registros)
        except Exception:           # noqa: BLE001
            # Si ni el log se puede escribir, queda en logging y nada más: la
            # tarea no propaga para que el worker no la reintente en bucle.
            logger.exception("no se pudo cerrar la corrida de la integración %s",
                             iid)
            db.rollback()
