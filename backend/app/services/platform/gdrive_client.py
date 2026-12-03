"""Cliente HTTP síncrono para Google Drive API v3 (respaldo y lectura de carpetas).

Usa la API oficial de Google Drive v3 (`googleapis.com`) con transporte fijado a IP
pública (defensa anti-SSRF). Soporta:
  - OAuth2 `refresh_token` + `client_id` + `client_secret` (renovación automática).
  - `access_token` Bearer directo (por ejemplo, generado externamente o pruebas).
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Callable

import httpx

from .buk_client import _build_pinned_transport

GDRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
GDRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"

_FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{5,128}$")
_transport_factory: Callable[[], httpx.BaseTransport] | None = None


class GdriveApiError(Exception):
    """Error HTTP o de autenticación contra Google Drive API v3."""

    def __init__(self, message: str, *, status_code: int | None = None, es_credencial: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.es_credencial = es_credencial


def set_gdrive_transport_factory(factory: Callable[[], httpx.BaseTransport] | None) -> None:
    global _transport_factory
    _transport_factory = factory


def get_gdrive_transport_factory() -> Callable[[], httpx.BaseTransport] | None:
    return _transport_factory


def validar_folder_id(folder_id: str | None) -> str:
    raw = (folder_id or "").strip()
    if not raw or not _FOLDER_ID_RE.fullmatch(raw):
        raise ValueError("config.folder_id de Google Drive debe ser un ID de carpeta válido")
    return raw


class GdriveClient:
    """Cliente minimalista Google Drive API v3."""

    def __init__(
        self,
        *,
        access_token: str | None = None,
        refresh_token: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self._access_token = (access_token or "").strip()
        self._refresh_token = (refresh_token or "").strip()
        self._client_id = (client_id or "").strip()
        self._client_secret = (client_secret or "").strip()
        self.timeout = timeout
        self._transport = transport

    def _obtener_access_token(self, client: httpx.Client) -> str:
        if self._access_token:
            return self._access_token
        if not (self._refresh_token and self._client_id and self._client_secret):
            raise GdriveApiError(
                "CREDENCIAL_EXPIRADA: proporcione access_token o (refresh_token, client_id, client_secret)",
                es_credencial=True,
            )
        try:
            resp = client.post(
                GOOGLE_OAUTH_TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": self._refresh_token,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                },
                headers={"Accept": "application/json"},
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise GdriveApiError(f"Error de red renovando token OAuth de Google: {exc}") from exc
        if resp.status_code in (400, 401, 403):
            raise GdriveApiError(
                "CREDENCIAL_EXPIRADA: Google OAuth rechazó las credenciales",
                status_code=resp.status_code,
                es_credencial=True,
            )
        if resp.status_code >= 400:
            raise GdriveApiError(f"Google OAuth respondió HTTP {resp.status_code}", status_code=resp.status_code)
        data = resp.json()
        tok = str(data.get("access_token") or "").strip()
        if not tok:
            raise GdriveApiError("CREDENCIAL_EXPIRADA: Google OAuth no devolvió access_token", es_credencial=True)
        self._access_token = tok
        return tok

    def _headers(self, token: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if extra:
            h.update(extra)
        return h

    def _check_resp(self, resp: httpx.Response, contexto: str) -> dict:
        if resp.status_code in (401, 403):
            raise GdriveApiError(
                f"CREDENCIAL_EXPIRADA: Google Drive rechazó el acceso en {contexto} (HTTP {resp.status_code})",
                status_code=resp.status_code,
                es_credencial=True,
            )
        if resp.status_code >= 400:
            raise GdriveApiError(
                f"Google Drive respondió HTTP {resp.status_code} en {contexto}",
                status_code=resp.status_code,
            )
        return resp.json()

    def sincronizar_carpeta(
        self,
        folder_id: str,
        *,
        nombre_manifiesto: str,
        contenido_manifiesto: bytes,
    ) -> dict:
        """Verifica carpeta destino, lista archivos actuales y sube respaldo JSON del expediente."""
        fid = validar_folder_id(folder_id)
        transport = self._transport or _build_pinned_transport()

        with httpx.Client(transport=transport, timeout=self.timeout) as client:
            token = self._obtener_access_token(client)

            # 1. Verificar carpeta destino
            r_folder = client.get(
                f"{GDRIVE_API_BASE}/files/{fid}",
                params={"fields": "id,name,mimeType", "supportsAllDrives": "true"},
                headers=self._headers(token),
                follow_redirects=False,
            )
            folder_meta = self._check_resp(r_folder, "verificación de carpeta")

            # 2. Listar archivos en carpeta
            r_list = client.get(
                f"{GDRIVE_API_BASE}/files",
                params={
                    "q": f"'{fid}' in parents and trashed = false",
                    "fields": "files(id,name,mimeType,modifiedTime)",
                    "pageSize": "100",
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                },
                headers=self._headers(token),
                follow_redirects=False,
            )
            list_data = self._check_resp(r_list, "listado de archivos")
            archivos = list_data.get("files") or []

            # 3. Subir manifiesto actualizado vía multipart/related (Drive API v3)
            boundary = f"acredittia_{uuid.uuid4().hex}"
            metadata = json.dumps(
                {
                    "name": nombre_manifiesto,
                    "parents": [fid],
                    "mimeType": "application/json",
                },
                ensure_ascii=False,
            ).encode("utf-8")
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            ).encode("utf-8") + metadata + (
                f"\r\n--{boundary}\r\n"
                "Content-Type: application/json\r\n\r\n"
            ).encode("utf-8") + contenido_manifiesto + f"\r\n--{boundary}--\r\n".encode("utf-8")

            r_upload = client.post(
                f"{GDRIVE_UPLOAD_BASE}/files",
                params={"uploadType": "multipart", "supportsAllDrives": "true", "fields": "id,name"},
                content=body,
                headers=self._headers(
                    token,
                    {"Content-Type": f"multipart/related; boundary={boundary}"},
                ),
                follow_redirects=False,
            )
            subido = self._check_resp(r_upload, "carga de manifiesto")

            return {
                "carpeta_nombre": folder_meta.get("name") or fid,
                "archivos_existentes": len(archivos),
                "manifiesto_id": subido.get("id"),
                "manifiesto_nombre": subido.get("name") or nombre_manifiesto,
            }
