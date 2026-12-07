"""Cliente HTTP síncrono para Talana RR.HH. con defensa anti-SSRF.

Reutiliza `BukEmpleado`, `normalizar_rut_clave` y `_build_pinned_transport` de
`buk_client.py` para compartir el modelo de trabajador y el pinning de IP pública.
Autenticación oficial de Talana REST API: cabecera `Authorization: Token <token>`.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date
from typing import Callable
from urllib.parse import urlsplit

import httpx

from ...observabilidad import record_external_call
from ...security import normalizar_rut
from .buk_client import (
    BukEmpleado,
    _build_pinned_transport,
    normalizar_rut_clave,
)

logger = logging.getLogger("acredittia.talana_client")

TALANA_DEFAULT_ENDPOINT = "https://talana.com/es/api"
_TALANA_ENDPOINT_RE = re.compile(
    r"^https://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*talana\.com(?:/[a-z]{2})?/api/?$",
    re.IGNORECASE,
)

MAX_PAGINAS_TALANA = 50
MAX_BYTES_RESPUESTA = 5 * 1024 * 1024
MAX_REINTENTOS = 2

_transport_factory: Callable[[], httpx.BaseTransport] | None = None


class TalanaSsrfError(ValueError):
    """Configuración o URL de Talana rechazada por política anti-SSRF."""


class TalanaApiError(Exception):
    """Error HTTP o de red al consultar la API REST de Talana."""

    def __init__(self, message: str, *, status_code: int | None = None, es_credencial: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.es_credencial = es_credencial


def set_talana_transport_factory(factory: Callable[[], httpx.BaseTransport] | None) -> None:
    """Inyecta transporte httpx para pruebas unitarias offline."""
    global _transport_factory
    _transport_factory = factory


def get_talana_transport_factory() -> Callable[[], httpx.BaseTransport] | None:
    return _transport_factory


def normalizar_endpoint_talana(endpoint: str | None) -> str:
    """Valida y normaliza la URL base de Talana contra la allowlist `*.talana.com`."""
    raw = (endpoint or "").strip()
    if not raw:
        return TALANA_DEFAULT_ENDPOINT
    if not _TALANA_ENDPOINT_RE.fullmatch(raw):
        raise TalanaSsrfError(
            "config.endpoint de Talana debe ser https://<host>.talana.com/es/api"
        )
    return raw.rstrip("/")


def _validar_url_talana(url: str, *, expected_host: str) -> str:
    partes = urlsplit(url)
    if partes.scheme != "https":
        raise TalanaSsrfError("Talana solo admite conexiones HTTPS")
    if partes.username or partes.password:
        raise TalanaSsrfError("URL de Talana con credenciales embebidas prohibida")
    if partes.port not in (None, 443):
        raise TalanaSsrfError("Puerto no permitido en URL de Talana")
    host = (partes.hostname or "").lower()
    if host != expected_host.lower():
        raise TalanaSsrfError(f"Redirección o paginación fuera de {expected_host}")
    return url


def _es_inactivo(item: dict) -> bool:
    for campo in ("contrato_no_vigente", "contratoNoVigente", "finiquitado"):
        if campo in item and item[campo] is not None:
            val = item[campo]
            if isinstance(val, bool) and val:
                return True
            if str(val).strip().lower() in ("true", "1", "si", "sí", "yes"):
                return True
    for campo in ("vigente", "activo", "active", "is_active"):
        if campo in item and item[campo] is not None:
            val = item[campo]
            if isinstance(val, bool) and not val:
                return True
            if str(val).strip().lower() in ("false", "0", "no", "inactivo", "inactive"):
                return True
    estado = str(item.get("estado") or item.get("status") or "").strip().lower()
    if estado in ("inactivo", "inactive", "finiquitado", "desvinculado", "baja", "terminated"):
        return True
    return False


def _texto_campo(valor: object) -> str:
    if isinstance(valor, dict):
        for k in ("nombre", "name", "descripcion", "title", "glosa"):
            if valor.get(k):
                return str(valor[k]).strip()
        return ""
    if valor is None:
        return ""
    return str(valor).strip()


def _parsear_registro_talana(item: object) -> BukEmpleado | None:
    """Normaliza un ítem de `/contrato-paginado/` o `/persona/` de Talana a `BukEmpleado`."""
    if not isinstance(item, dict):
        return None
    if _es_inactivo(item):
        return None

    # En el OpenAPI oficial de /contrato-paginado/, `empleado` es un int (ID)
    # y el objeto Persona viene en `empleadoDetails`.
    persona = next(
        (
            cand
            for cand in (
                item.get("empleadoDetails"),
                item.get("empleado_details"),
                item.get("personaDetails"),
                item.get("empleado"),
                item.get("persona"),
                item.get("employee"),
            )
            if isinstance(cand, dict)
        ),
        item,
    )
    if persona is not item and _es_inactivo(persona):
        return None

    rut_raw = (
        persona.get("rut")
        or persona.get("documento")
        or persona.get("numeroDocumento")
        or item.get("rut")
        or item.get("empleadoRut")
    )
    rut_canon = normalizar_rut(str(rut_raw) if rut_raw is not None else "")
    rut_clave = normalizar_rut_clave(rut_canon)
    if not rut_canon or not rut_clave:
        return None

    nombre_completo = str(
        persona.get("nombreCompleto")
        or persona.get("nombre_completo")
        or persona.get("full_name")
        or ""
    ).strip()
    if not nombre_completo:
        partes = [
            str(persona.get("nombre") or persona.get("nombres") or persona.get("first_name") or "").strip(),
            str(persona.get("apellidoPaterno") or persona.get("apellido_paterno") or persona.get("surname") or "").strip(),
            str(persona.get("apellidoMaterno") or persona.get("apellido_materno") or persona.get("second_surname") or "").strip(),
        ]
        nombre_completo = " ".join(p for p in partes if p).strip() or f"Trabajador {rut_canon}"

    cargo = (
        _texto_campo(item.get("cargo"))
        or _texto_campo(item.get("descripcionDelCargo"))
        or _texto_campo(item.get("descripcion_del_cargo"))
        or _texto_campo(persona.get("cargo"))
        or _texto_campo(item.get("cargoNormalizado"))
        or "Trabajador"
    )
    emp_id_raw = item.get("empleado") if isinstance(item.get("empleado"), (int, str)) else None
    ext_id = str(persona.get("id") or emp_id_raw or item.get("id") or rut_clave)

    return BukEmpleado(
        buk_id=f"talana:{ext_id}",
        rut=rut_canon,
        nombre=nombre_completo,
        cargo=cargo,
    )


class TalanaClient:
    """Cliente REST de lectura para Talana RR.HH. (paginado y anti-SSRF)."""

    def __init__(
        self,
        api_token: str,
        *,
        endpoint: str | None = None,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        token = (api_token or "").strip()
        if not token:
            raise TalanaApiError("CREDENCIAL_EXPIRADA: token de Talana vacío", es_credencial=True)
        self.base_url = normalizar_endpoint_talana(endpoint)
        self.expected_host = (urlsplit(self.base_url).hostname or "").lower()
        self.timeout = timeout
        self._headers = {
            "Authorization": f"Token {token}",
            "Accept": "application/json",
        }
        self._transport = transport
        self.paginacion_incompleta = False

    def _get_json(self, client: httpx.Client, url: str) -> tuple[int, object]:
        _validar_url_talana(url, expected_host=self.expected_host)
        for intento in range(MAX_REINTENTOS + 1):
            t0 = time.perf_counter()
            try:
                with client.stream("GET", url, headers=self._headers, follow_redirects=False) as resp:
                    status = resp.status_code
                    if 300 <= status < 400:
                        record_external_call("talana", "listar_empleados", "3xx", (time.perf_counter() - t0) * 1000)
                        raise TalanaSsrfError("Redirección HTTP bloqueada por política anti-SSRF")
                    if status in (401, 403):
                        record_external_call("talana", "listar_empleados", "4xx", (time.perf_counter() - t0) * 1000)
                        raise TalanaApiError(
                            "CREDENCIAL_EXPIRADA: Talana rechazó el token (401/403)",
                            status_code=status,
                            es_credencial=True,
                        )
                    if status == 429:
                        record_external_call("talana", "listar_empleados", "4xx", (time.perf_counter() - t0) * 1000)
                        if intento < MAX_REINTENTOS:
                            try:
                                retry_after = min(max(float(resp.headers.get("Retry-After", "2") or 2), 0.1), 10.0)
                            except ValueError:
                                retry_after = 2.0
                            time.sleep(retry_after)
                            continue
                        raise TalanaApiError("Talana limitó la tasa de peticiones (HTTP 429)", status_code=429)
                    if status == 404:
                        record_external_call("talana", "listar_empleados", "4xx", (time.perf_counter() - t0) * 1000)
                        return 404, None
                    if status in (502, 503, 504):
                        record_external_call("talana", "listar_empleados", "5xx", (time.perf_counter() - t0) * 1000)
                        if intento < MAX_REINTENTOS:
                            time.sleep(0.5 * (intento + 1))
                            continue
                        raise TalanaApiError(f"Talana respondió HTTP {status}", status_code=status)
                    if status >= 400:
                        record_external_call(
                            "talana",
                            "listar_empleados",
                            "5xx" if status >= 500 else "4xx",
                            (time.perf_counter() - t0) * 1000,
                        )
                        raise TalanaApiError(f"Talana respondió HTTP {status}", status_code=status)

                    ct = (resp.headers.get("content-type") or "").lower()
                    if ct and "json" not in ct:
                        record_external_call("talana", "listar_empleados", "4xx", (time.perf_counter() - t0) * 1000)
                        raise TalanaApiError("Talana devolvió un Content-Type no JSON")

                    buf = bytearray()
                    for chunk in resp.iter_bytes():
                        if not chunk:
                            continue
                        if len(buf) + len(chunk) > MAX_BYTES_RESPUESTA:
                            raise TalanaApiError("Respuesta de Talana excede el tamaño máximo permitido")
                        buf.extend(chunk)
                    raw_bytes = bytes(buf)
                    record_external_call("talana", "listar_empleados", "2xx", (time.perf_counter() - t0) * 1000)
            except TalanaSsrfError:
                raise
            except TalanaApiError:
                raise
            except httpx.TimeoutException:
                record_external_call("talana", "listar_empleados", "timeout", (time.perf_counter() - t0) * 1000)
                if intento < MAX_REINTENTOS:
                    time.sleep(0.5 * (intento + 1))
                    continue
                raise TalanaApiError(f"Timeout consultando Talana ({self.expected_host})") from None
            except httpx.HTTPError:
                record_external_call("talana", "listar_empleados", "error", (time.perf_counter() - t0) * 1000)
                raise TalanaApiError(f"Error de red consultando Talana ({self.expected_host})") from None

            try:
                return status, httpx.Response(status, content=raw_bytes).json()
            except ValueError:
                raise TalanaApiError("Talana devolvió JSON inválido") from None
        raise TalanaApiError("No se pudo completar la consulta a Talana")

    def listar_empleados_activos(
        self,
        *,
        search_since: date | None = None,
        search_to: date | None = None,
    ) -> list[BukEmpleado]:
        """Obtiene trabajadores activos vía `/contrato-paginado/` (fallback `/persona/`)."""
        transport = self._transport or _build_pinned_transport()
        qs_periodo = ""
        if search_since is not None and search_to is not None:
            qs_periodo = (
                f"?type_status_search=actives"
                f"&search_since={search_since.strftime('%Y%m%d')}"
                f"&search_to={search_to.strftime('%Y%m%d')}"
            )
        candidatos = [
            f"{self.base_url}/contrato-paginado/{qs_periodo}",
            f"{self.base_url}/personas-paginadas/",
            f"{self.base_url}/persona/",
        ]
        por_rut: dict[str, BukEmpleado] = {}
        self.paginacion_incompleta = False
        urls_vistas: set[str] = set()
        timeout_cfg = httpx.Timeout(connect=5.0, read=self.timeout, write=5.0, pool=5.0)

        with httpx.Client(
            transport=transport,
            timeout=timeout_cfg,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            url_inicial: str | None = None
            primer_payload: object = None
            for cand in candidatos:
                status, payload = self._get_json(client, cand)
                if status != 404:
                    url_inicial = cand
                    primer_payload = payload
                    urls_vistas.add(cand)
                    break
            if url_inicial is None:
                raise TalanaApiError(
                    "No se encontró endpoint de empleados en Talana (/contrato-paginado/ ni /persona/)",
                    status_code=404,
                )

            pagina = 0
            payload_actual = primer_payload
            while True:
                pagina += 1
                items: list[object] = []
                next_url: str | None = None
                if isinstance(payload_actual, list):
                    items = payload_actual
                elif isinstance(payload_actual, dict):
                    raw_items = (
                        payload_actual.get("results")
                        or payload_actual.get("data")
                        or payload_actual.get("items")
                        or []
                    )
                    if isinstance(raw_items, list):
                        items = raw_items
                    nxt = payload_actual.get("next")
                    if isinstance(nxt, str) and nxt.strip():
                        next_url = nxt.strip()

                for it in items:
                    emp = _parsear_registro_talana(it)
                    if emp is not None:
                        clave = normalizar_rut_clave(emp.rut)
                        if clave:
                            por_rut[clave] = emp

                if not next_url:
                    break
                _validar_url_talana(next_url, expected_host=self.expected_host)
                if next_url in urls_vistas:
                    self.paginacion_incompleta = True
                    logger.warning("Talana: ciclo detectado en paginación (%s)", self.expected_host)
                    break
                if pagina >= MAX_PAGINAS_TALANA:
                    self.paginacion_incompleta = True
                    logger.warning("Talana: paginación truncada en %s páginas", MAX_PAGINAS_TALANA)
                    break

                urls_vistas.add(next_url)
                _, payload_actual = self._get_json(client, next_url)

        return list(por_rut.values())
