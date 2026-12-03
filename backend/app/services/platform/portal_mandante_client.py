"""Cliente HTTP REST configurable para portales de mandante (SIGA, WorkMate, MetaContratas, Webcontrol).

Permite dejar los 4 conectores operativos por configuración (endpoint HTTPS, método
de autenticación, rutas `push_path` / `pull_path` y credenciales en bóveda) sin
requerir cambios de código cuando la empresa recibe las credenciales del mandante.
"""
from __future__ import annotations

import base64
import ipaddress
import re
from typing import Callable
from urllib.parse import urlsplit

import httpx

from .buk_client import _build_pinned_transport

AUTH_TYPES: tuple[str, ...] = ("bearer", "token", "api_key_header", "basic")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{2,64}$")
_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%-]{0,256}$")
MAX_BYTES_RESPUESTA = 5 * 1024 * 1024

_transport_factory: Callable[[], httpx.BaseTransport] | None = None


class PortalMandanteSsrfError(ValueError):
    """Endpoint o parámetro rechazado por política anti-SSRF."""


class PortalMandanteApiError(Exception):
    """Error HTTP o de red al comunicarse con un portal del mandante."""

    def __init__(self, message: str, *, status_code: int | None = None, es_credencial: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.es_credencial = es_credencial


def set_portal_transport_factory(factory: Callable[[], httpx.BaseTransport] | None) -> None:
    global _transport_factory
    _transport_factory = factory


def get_portal_transport_factory() -> Callable[[], httpx.BaseTransport] | None:
    return _transport_factory


def validar_endpoint_portal(endpoint: str | None) -> str:
    raw = (endpoint or "").strip()
    if not raw:
        raise PortalMandanteSsrfError("config.endpoint HTTPS es obligatorio para sincronizar")
    partes = urlsplit(raw)
    if partes.scheme != "https":
        raise PortalMandanteSsrfError("config.endpoint solo admite conexiones HTTPS")
    if partes.username or partes.password:
        raise PortalMandanteSsrfError("config.endpoint no puede incluir credenciales en la URL")
    if partes.port not in (None, 443):
        raise PortalMandanteSsrfError("config.endpoint solo admite puerto estándar 443")
    host = (partes.hostname or "").lower()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".localhost")):
        raise PortalMandanteSsrfError("config.endpoint debe apuntar a un dominio público")
    es_ip = False
    try:
        ipaddress.ip_address(host)
        es_ip = True
    except ValueError:
        es_ip = False
    if es_ip:
        raise PortalMandanteSsrfError("config.endpoint no admite direcciones IP literales")
    if "." not in host:
        raise PortalMandanteSsrfError("config.endpoint debe ser un FQDN válido")
    return raw.rstrip("/")


def validar_ruta_portal(ruta: str | None, nombre_campo: str) -> str | None:
    if ruta is None:
        return None
    val = ruta.strip()
    if not val:
        return None
    if not val.startswith("/"):
        val = "/" + val
    if ".." in val or not _PATH_RE.fullmatch(val):
        raise PortalMandanteSsrfError(f"config.{nombre_campo} contiene caracteres no permitidos")
    return val


def _construir_headers_auth(
    auth_type: str,
    secreto: dict,
    *,
    auth_header: str | None = None,
) -> dict[str, str]:
    tipo = (auth_type or "bearer").strip().lower()
    if tipo not in AUTH_TYPES:
        raise ValueError(f"auth_type debe ser uno de: {', '.join(AUTH_TYPES)}")

    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if tipo == "basic":
        user = str(secreto.get("username") or secreto.get("usuario") or "").strip()
        pwd = str(secreto.get("password") or secreto.get("api_key") or "").strip()
        if not user or not pwd:
            raise PortalMandanteApiError(
                "CREDENCIAL_EXPIRADA: auth_type=basic requiere username y password en bóveda",
                es_credencial=True,
            )
        b64 = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {b64}"
        return headers

    token = str(
        secreto.get("api_key")
        or secreto.get("access_token")
        or secreto.get("api_token")
        or secreto.get("token")
        or ""
    ).strip()
    if not token:
        raise PortalMandanteApiError(
            "CREDENCIAL_EXPIRADA: no se encontró api_key/token en bóveda",
            es_credencial=True,
        )

    if tipo == "bearer":
        headers["Authorization"] = f"Bearer {token}"
    elif tipo == "token":
        headers["Authorization"] = f"Token {token}"
    elif tipo == "api_key_header":
        hdr = (auth_header or "X-API-Key").strip()
        if not _HEADER_NAME_RE.fullmatch(hdr):
            raise ValueError("config.auth_header inválido")
        headers[hdr] = token
    return headers


class PortalMandanteClient:
    """Cliente REST genérico configurable para portales de acreditación de mandantes."""

    def __init__(
        self,
        endpoint: str,
        secreto: dict,
        *,
        auth_type: str = "bearer",
        auth_header: str | None = None,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = validar_endpoint_portal(endpoint)
        self._headers = _construir_headers_auth(auth_type, secreto, auth_header=auth_header)
        self.timeout = timeout
        self._transport = transport

    def _tratar_respuesta(self, resp: httpx.Response, operacion: str) -> object:
        if resp.status_code in (401, 403):
            raise PortalMandanteApiError(
                f"CREDENCIAL_EXPIRADA: el portal rechazó las credenciales en {operacion} (HTTP {resp.status_code})",
                status_code=resp.status_code,
                es_credencial=True,
            )
        if resp.status_code >= 400:
            raise PortalMandanteApiError(
                f"El portal respondió HTTP {resp.status_code} en {operacion}",
                status_code=resp.status_code,
            )
        if len(resp.content) > MAX_BYTES_RESPUESTA:
            raise PortalMandanteApiError(f"Respuesta del portal excede el tamaño máximo en {operacion}")
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text[:500]}

    def push_estado(self, push_path: str, payload: dict) -> object:
        ruta = validar_ruta_portal(push_path, "push_path")
        assert ruta is not None
        transport = self._transport or _build_pinned_transport()
        with httpx.Client(transport=transport, timeout=self.timeout) as client:
            try:
                resp = client.post(
                    f"{self.base_url}{ruta}",
                    json=payload,
                    headers=self._headers,
                    follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise PortalMandanteApiError(f"Error de red enviando estado al portal: {exc}") from exc
            return self._tratar_respuesta(resp, f"POST {ruta}")

    def pull_observaciones(self, pull_path: str) -> list[dict]:
        ruta = validar_ruta_portal(pull_path, "pull_path")
        assert ruta is not None
        transport = self._transport or _build_pinned_transport()
        with httpx.Client(transport=transport, timeout=self.timeout) as client:
            try:
                resp = client.get(
                    f"{self.base_url}{ruta}",
                    headers=self._headers,
                    follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise PortalMandanteApiError(f"Error de red consultando observaciones del portal: {exc}") from exc
            data = self._tratar_respuesta(resp, f"GET {ruta}")
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)]
            if isinstance(data, dict):
                raw = data.get("observaciones") or data.get("items") or data.get("results") or data.get("data") or []
                if isinstance(raw, list):
                    return [x for x in raw if isinstance(x, dict)]
            return []

    def verificar_conexion(self, health_path: str | None = None) -> object:
        ruta = validar_ruta_portal(health_path, "health_path") or ""
        transport = self._transport or _build_pinned_transport()
        with httpx.Client(transport=transport, timeout=self.timeout) as client:
            try:
                resp = client.get(
                    f"{self.base_url}{ruta}",
                    headers=self._headers,
                    follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise PortalMandanteApiError(f"Error de red verificando conexión con portal: {exc}") from exc
            return self._tratar_respuesta(resp, f"GET {ruta or '/'}")
