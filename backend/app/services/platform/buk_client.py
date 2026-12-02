"""Cliente HTTP seguro para BUK RR.HH. Chile (anti-SSRF, DNS pinning y DTO estricto).

Reglas de seguridad:
- Solo permite subdominios válidos de `*.buk.cl` sobre HTTPS puerto 443.
- Resuelve DNS una sola vez en `PinnedPublicIPBackend.connect_tcp`, rechaza
  cualquier IP privada/loopback/link-local/CGNAT/reservada (incluyendo IPv4
  mapeado en IPv6 `::ffff:...`) y conecta TCP directo a la IP validada mientras
  `httpcore` conserva SNI y verificación TLS contra el hostname original.
- Nunca sigue redirecciones (`3xx`), limita respuestas a 5 MiB y exige
  `Content-Type: application/json`.
- Nunca expone `api_key`, URLs completas ni query strings en excepciones o logs.
- Descarta todo campo sensible/extra de Buk y proyecta estrictamente 4 campos
  en `BukEmpleado` (`buk_id`, `rut`, `nombre`, `cargo`).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qsl, urlsplit

import httpcore
import httpx

from ...observabilidad import record_external_call
from ...security import normalizar_rut

logger = logging.getLogger("acredittia.buk_client")

BUK_SUBDOMINIO_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_BUK_ENDPOINT_RE = re.compile(
    r"^https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.buk\.cl(?:/api/v1/chile/?|/?)$",
    re.IGNORECASE,
)

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_LINK_LOCAL_V4 = ipaddress.ip_network("169.254.0.0/16")
_BENCHMARK_V4 = ipaddress.ip_network("198.18.0.0/15")
_NAT64_WKP_V6 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_V6 = ipaddress.ip_network("64:ff9b:1::/48")
_ASCII_TOKEN_RE = re.compile(r"^[\x21-\x7e]+$")

MAX_PAGES = 50
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_RETRIES = 2
RETRYABLE_STATUSES = frozenset({502, 503, 504})

_ESTADOS_INACTIVOS = frozenset({
    "inactivo",
    "inactive",
    "baja",
    "finiquitado",
    "terminated",
    "desvinculado",
    "retired",
    "dismissed",
    "suspended",
    "suspendido",
})


class BukSsrfError(ValueError):
    """Error lanzado cuando un host, esquema, puerto, IP o redirección viola anti-SSRF."""


class BukApiError(Exception):
    """Error seguro de la API de Buk. Nunca incluye URL completa, query ni token."""

    def __init__(self, status: int, host: str, message: str | None = None) -> None:
        self.status = int(status)
        self.host = str(host)
        if self.status in (401, 403):
            base = message or f"CREDENCIAL_EXPIRADA: Buk rechazó la credencial (HTTP {self.status}) en {self.host}"
            if "CREDENCIAL_EXPIRADA" not in base:
                base = f"CREDENCIAL_EXPIRADA: {base}"
            msg = base
        else:
            msg = message or f"Error HTTP {self.status} desde Buk ({self.host})"
        super().__init__(msg)


@dataclass(frozen=True)
class BukEmpleado:
    """Proyección mínima de un trabajador activo desde Buk (solo 4 campos)."""

    buk_id: str
    rut: str
    nombre: str
    cargo: str


def normalizar_rut_clave(rut: str | None) -> str | None:
    """RUT compacto sin puntos ni guion con DV en mayúscula (ej: '70000001K')."""
    canon = normalizar_rut(rut or "")
    if not canon:
        return None
    return canon.replace(".", "").replace("-", "").upper()


def validar_subdominio_buk(subdominio: str) -> str:
    """Valida y normaliza un subdominio de Buk. Lanza `BukSsrfError` si es inválido."""
    if not isinstance(subdominio, str):
        raise BukSsrfError("Subdominio de Buk inválido")
    limpio = subdominio.strip().lower()
    if not limpio or not BUK_SUBDOMINIO_RE.fullmatch(limpio):
        raise BukSsrfError("Subdominio de Buk inválido o bloqueado por política anti-SSRF")
    return limpio


def extraer_subdominio_buk(config: dict | None) -> str | None:
    """Extrae y valida el subdominio de Buk desde `config['subdominio']` o `config['endpoint']`."""
    if config is None:
        return None
    if not isinstance(config, dict):
        raise BukSsrfError("Configuración de Buk inválida")

    sub_from_endpoint: str | None = None
    if "endpoint" in config and config["endpoint"] is not None:
        endpoint = config["endpoint"]
        if not isinstance(endpoint, str):
            raise BukSsrfError("Endpoint de Buk inválido")
        ep = endpoint.strip()
        if ep:
            m = _BUK_ENDPOINT_RE.fullmatch(ep)
            if not m:
                raise BukSsrfError("Endpoint de Buk bloqueado por política anti-SSRF")
            sub_from_endpoint = validar_subdominio_buk(m.group(1))

    sub_from_field: str | None = None
    if "subdominio" in config and config["subdominio"] is not None:
        raw_sub = config["subdominio"]
        if not isinstance(raw_sub, str):
            raise BukSsrfError("Subdominio de Buk inválido")
        if raw_sub.strip():
            sub_from_field = validar_subdominio_buk(raw_sub)

    if sub_from_endpoint and sub_from_field and sub_from_endpoint != sub_from_field:
        raise BukSsrfError("subdominio y endpoint de Buk no coinciden")

    return sub_from_field or sub_from_endpoint


def validar_ip_publica(ip_str: str) -> str:
    """Verifica que una IP sea estrictamente pública (desenvuelve IPv4-mapped IPv6)."""
    if not isinstance(ip_str, str) or not ip_str.strip():
        raise BukSsrfError("Dirección IP vacía bloqueada por política anti-SSRF")
    raw = ip_str.strip()
    if "%" in raw:
        raise BukSsrfError("Dirección IP con zona bloqueada por política anti-SSRF")
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError as exc:
        raise BukSsrfError("Dirección IP inválida bloqueada por política anti-SSRF") from exc

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    bloqueada = (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )
    if isinstance(ip, ipaddress.IPv4Address) and (
        ip in _CGNAT_NET or ip in _LINK_LOCAL_V4 or ip in _BENCHMARK_V4
    ):
        bloqueada = True
    if isinstance(ip, ipaddress.IPv6Address) and (
        ip in _NAT64_WKP_V6
        or ip in _NAT64_LOCAL_V6
        or ip.sixtofour is not None
        or ip.teredo is not None
    ):
        bloqueada = True

    if bloqueada:
        raise BukSsrfError("Dirección IP no pública bloqueada por política anti-SSRF")
    return str(ip)


class PinnedPublicIPBackend(httpcore.SyncBackend):
    """Backend TCP anti-SSRF que resuelve DNS una sola vez y pinea la IP pública."""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ) -> httpcore.NetworkStream:
        if port != 443:
            raise BukSsrfError(f"Puerto {port} bloqueado por política anti-SSRF (solo 443)")
        if not host or not isinstance(host, str):
            raise BukSsrfError("Host vacío bloqueado por política anti-SSRF")

        # Si el host es ya un literal IP, validarlo inmediatamente antes de resolver.
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            pass
        else:
            validar_ip_publica(host.strip("[]"))

        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpcore.ConnectError(f"Error resolviendo DNS para {host}") from exc

        if not infos:
            raise BukSsrfError(f"Resolución DNS vacía para {host}")

        validated_ips: list[str] = []
        seen: set[str] = set()
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            ip_raw = str(sockaddr[0])
            ip_ok = validar_ip_publica(ip_raw)
            if ip_ok not in seen:
                seen.add(ip_ok)
                validated_ips.append(ip_ok)

        if not validated_ips:
            raise BukSsrfError(f"Sin IPs públicas válidas para {host}")

        # Conectar TCP directo a cada IP validada en orden (soporta fallback
        # IPv6->IPv4); httpcore mantiene el hostname original para SNI y TLS.
        ultimo_error: Exception | None = None
        for ip_dest in validated_ips:
            try:
                return super().connect_tcp(
                    host=ip_dest,
                    port=port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, OSError) as exc:
                ultimo_error = exc
        raise httpcore.ConnectError(f"No se pudo conectar a {host}") from ultimo_error


class _PinnedHTTPTransport(httpx.HTTPTransport):
    """Transport httpx que inyecta `PinnedPublicIPBackend` en `httpcore.ConnectionPool`."""

    def __init__(self, network_backend: httpcore.NetworkBackend | None = None) -> None:
        ssl_context = httpx.create_ssl_context(verify=True, trust_env=False)
        self._pool = httpcore.ConnectionPool(
            ssl_context=ssl_context,
            network_backend=network_backend or PinnedPublicIPBackend(),
            max_connections=10,
            max_keepalive_connections=5,
            retries=0,
        )


def _build_pinned_transport() -> httpx.HTTPTransport:
    return _PinnedHTTPTransport()


_buk_transport_factory: Callable[[], httpx.BaseTransport] | None = None


def set_buk_transport_factory(
    factory: Callable[[], httpx.BaseTransport] | None,
) -> None:
    """Inyección limpia de transport para pruebas (p. ej. `httpx.MockTransport`)."""
    global _buk_transport_factory
    _buk_transport_factory = factory


def get_buk_transport_factory() -> Callable[[], httpx.BaseTransport] | None:
    return _buk_transport_factory


def _validar_url_buk(url: str, *, expected_host: str) -> tuple:
    """Valida una URL contra política estricta de Buk y retorna tupla normalizada para detectar ciclos."""
    if not isinstance(url, str) or not url.strip():
        raise BukSsrfError("URL de Buk vacía o inválida")
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() != "https":
        raise BukSsrfError("Esquema no HTTPS bloqueado por política anti-SSRF")
    if parsed.username is not None or parsed.password is not None:
        raise BukSsrfError("URL con credenciales embebidas bloqueada por política anti-SSRF")
    hostname = (parsed.hostname or "").lower()
    if hostname != expected_host.lower():
        raise BukSsrfError("Host distinto al subdominio de Buk bloqueado por política anti-SSRF")
    try:
        port = parsed.port
    except ValueError as exc:
        raise BukSsrfError("Puerto inválido en URL de Buk") from exc
    if port not in (None, 443):
        raise BukSsrfError(f"Puerto {port} bloqueado por política anti-SSRF")

    query_norm = tuple(sorted(parse_qsl(parsed.query, keep_blank_values=True)))
    return (parsed.scheme.lower(), hostname, port or 443, parsed.path or "/", query_norm)


def _es_registro_inactivo(item: dict) -> bool:
    if item.get("active") is False or item.get("is_active") is False:
        return True
    for key in ("status", "estado"):
        val = item.get(key)
        if isinstance(val, str) and val.strip().lower() in _ESTADOS_INACTIVOS:
            return True
    return False


def _extraer_nombre(item: dict) -> str:
    for key in ("full_name", "nombre_completo", "nombre"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    partes = [
        str(item.get(k)).strip()
        for k in ("first_name", "surname", "second_surname", "last_name")
        if isinstance(item.get(k), str) and item.get(k).strip()
    ]
    return " ".join(partes)


def _extraer_cargo(item: dict) -> str:
    current_job = item.get("current_job")
    if isinstance(current_job, dict):
        role = current_job.get("role")
        if isinstance(role, dict) and isinstance(role.get("name"), str) and role["name"].strip():
            return role["name"].strip()
        for key in ("name", "title", "cargo"):
            val = current_job.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    role = item.get("role")
    if isinstance(role, dict) and isinstance(role.get("name"), str) and role["name"].strip():
        return role["name"].strip()
    if isinstance(role, str) and role.strip():
        return role.strip()
    for key in ("cargo", "position", "job_title"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _parsear_empleado(item: object) -> BukEmpleado | None:
    if not isinstance(item, dict):
        return None
    if _es_registro_inactivo(item):
        return None
    rut_raw = item.get("rut") or item.get("document_number") or ""
    rut = str(rut_raw).strip() if rut_raw is not None else ""
    nombre = _extraer_nombre(item)
    if not rut or not nombre:
        return None
    buk_id_raw = item.get("id") if item.get("id") is not None else item.get("person_id")
    buk_id = str(buk_id_raw).strip() if buk_id_raw is not None else ""
    cargo = _extraer_cargo(item)
    return BukEmpleado(buk_id=buk_id, rut=rut, nombre=nombre, cargo=cargo)


class BukClient:
    """Cliente HTTP síncrono para listar empleados activos desde BUK Chile."""

    def __init__(
        self,
        subdominio: str,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.subdominio = validar_subdominio_buk(subdominio)
        if not isinstance(api_key, str) or not _ASCII_TOKEN_RE.fullmatch(api_key.strip()):
            raise ValueError("Credencial de Buk inválida")
        self.host = f"{self.subdominio}.buk.cl"
        self.base_url = f"https://{self.host}/api/v1/chile"
        self._api_key = api_key.strip()
        self._transport = transport
        self._sleep_fn = sleep_fn or time.sleep
        self.paginacion_incompleta: bool = False

    def _fetch_json_page(self, client: httpx.Client, url: str) -> dict | list:
        _validar_url_buk(url, expected_host=self.host)

        for intento in range(MAX_RETRIES + 1):
            t0 = time.perf_counter()
            status_class = "error"
            retry_wait: float | None = None
            try:
                with client.stream("GET", url) as resp:
                    status = resp.status_code
                    status_class = f"{status // 100}xx" if 100 <= status <= 599 else "error"

                    if 300 <= status < 400:
                        raise BukSsrfError(
                            f"Redirección HTTP {status} bloqueada por política anti-SSRF"
                        )
                    if status in (401, 403):
                        raise BukApiError(
                            status,
                            self.host,
                            f"CREDENCIAL_EXPIRADA: Buk rechazó la credencial (HTTP {status})",
                        )
                    if status in RETRYABLE_STATUSES:
                        if intento < MAX_RETRIES:
                            retry_wait = 0.5 * (2**intento)
                        else:
                            raise BukApiError(
                                status,
                                self.host,
                                f"Error temporal HTTP {status} desde Buk ({self.host})",
                            )
                    elif status >= 400:
                        raise BukApiError(
                            status,
                            self.host,
                            f"Buk respondió HTTP {status} ({self.host})",
                        )
                    else:
                        ct_raw = resp.headers.get("content-type") or ""
                        ct = ct_raw.split(";", 1)[0].strip().lower()
                        if ct != "application/json":
                            status_class = "4xx"
                            raise BukApiError(
                                415,
                                self.host,
                                f"Respuesta de Buk con Content-Type inválido en {self.host}",
                            )

                        cl_raw = resp.headers.get("content-length")
                        if cl_raw and cl_raw.strip().isdigit() and int(cl_raw.strip()) > MAX_RESPONSE_BYTES:
                            status_class = "4xx"
                            raise BukApiError(413, self.host, "Respuesta de Buk excede 5 MiB")

                        buf = bytearray()
                        for chunk in resp.iter_bytes():
                            if len(buf) + len(chunk) > MAX_RESPONSE_BYTES:
                                status_class = "4xx"
                                raise BukApiError(413, self.host, "Respuesta de Buk excede 5 MiB")
                            buf.extend(chunk)

                if retry_wait is None:
                    try:
                        return json.loads(buf.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        status_class = "5xx"
                        raise BukApiError(
                            502, self.host, f"Respuesta JSON inválida desde Buk ({self.host})"
                        ) from None

            except BukSsrfError:
                status_class = "ssrf"
                raise
            except BukApiError:
                raise
            except httpx.TimeoutException:
                status_class = "timeout"
                if intento < MAX_RETRIES:
                    retry_wait = 0.5 * (2**intento)
                else:
                    raise BukApiError(
                        504, self.host, f"Timeout consultando Buk ({self.host})"
                    ) from None
            except httpx.NetworkError:
                status_class = "network"
                if intento < MAX_RETRIES:
                    retry_wait = 0.5 * (2**intento)
                else:
                    raise BukApiError(
                        503, self.host, f"Error de red consultando Buk ({self.host})"
                    ) from None
            except (httpx.HTTPError, UnicodeEncodeError):
                status_class = "error"
                raise BukApiError(
                    502, self.host, f"Error HTTP consultando Buk ({self.host})"
                ) from None
            finally:
                record_external_call(
                    "buk",
                    "list_employees",
                    status_class,
                    (time.perf_counter() - t0) * 1000.0,
                )

            if retry_wait is not None:
                self._sleep_fn(retry_wait)

        raise BukApiError(503, self.host, f"Error consultando Buk ({self.host})")

    def listar_empleados_activos(
        self,
        page_size: int = 100,
        *,
        path: str = "/employees/active",
    ) -> list[BukEmpleado]:
        """Lista empleados activos paginando con protección anti-SSRF y detección de ciclos."""
        ps = max(1, min(int(page_size), 500))
        ruta = path if path.startswith("/") else f"/{path}"
        url = f"{self.base_url}{ruta}?page=1&page_size={ps}"
        norm_url = _validar_url_buk(url, expected_host=self.host)

        empleados: list[BukEmpleado] = []
        seen_urls: set[tuple] = set()
        self.paginacion_incompleta = False

        transport = self._transport or _build_pinned_transport()
        with httpx.Client(
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0),
            transport=transport,
            headers={
                "auth_token": self._api_key,
                "Accept": "application/json",
            },
        ) as client:
            for pagina_idx in range(MAX_PAGES):
                if norm_url in seen_urls:
                    self.paginacion_incompleta = True
                    logger.warning("Ciclo de paginación detectado en Buk (%s); deteniendo", self.host)
                    break
                seen_urls.add(norm_url)

                payload = self._fetch_json_page(client, url)
                if isinstance(payload, dict):
                    raw_items = payload.get("data")
                    pag = payload.get("pagination")
                elif isinstance(payload, list):
                    raw_items = payload
                    pag = None
                else:
                    raise BukApiError(
                        502, self.host, f"Estructura de respuesta inválida desde Buk ({self.host})"
                    )

                if not isinstance(raw_items, list):
                    raise BukApiError(
                        502, self.host, f"Campo 'data' inválido en respuesta de Buk ({self.host})"
                    )

                for item in raw_items:
                    emp = _parsear_empleado(item)
                    if emp is not None:
                        empleados.append(emp)

                next_url = pag.get("next") if isinstance(pag, dict) else None
                if not next_url:
                    break
                if pagina_idx + 1 >= MAX_PAGES:
                    self.paginacion_incompleta = True
                    logger.warning("Tope de %s páginas alcanzado en Buk (%s); bajas omitidas", MAX_PAGES, self.host)
                    break
                norm_next = _validar_url_buk(next_url, expected_host=self.host)
                if norm_next in seen_urls:
                    self.paginacion_incompleta = True
                    logger.warning("Ciclo de paginación detectado en Buk (%s); deteniendo", self.host)
                    break
                url = next_url
                norm_url = norm_next

        return empleados
