"""Script de humo controlado para Camino B (Buk RR.HH. + WhatsApp Cloud API).

Excluido de pytest (`backend/pytest.ini` fija `testpaths = tests`).

Reglas de seguridad:
- Requiere `SMOKE_ALLOW_LIVE=1` en el entorno; si falta o faltan variables
  obligatorias del paso solicitado, sale con código `2`.
- Nunca imprime tokens, API keys, secretos ni RUTs.
- Exige HTTPS en `SMOKE_BASE_URL` (salvo `localhost`/`127.0.0.1` o pruebas con
  `MockTransport`), valida UUIDs y codifica segmentos de ruta.
- Los pasos `wa-live` y `buk-live` los ejecuta la empresa cuando ya cargó sus
  credenciales reales; todas las funciones aceptan `transport` para pruebas
  unitarias con `httpx.MockTransport`.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from typing import Mapping
from urllib.parse import quote, urlsplit

import httpx

STEPS = ("readiness", "wa-webhook", "wa-live", "buk-live")


class SmokeConfigError(RuntimeError):
    """Faltan variables requeridas o `SMOKE_ALLOW_LIVE=1`."""


class SmokeCheckError(RuntimeError):
    """Una verificación del smoke falló."""


def _req_env(env: Mapping[str, str], *names: str) -> dict[str, str]:
    faltantes = [n for n in names if not (env.get(n) or "").strip()]
    if faltantes:
        raise SmokeConfigError(
            f"Faltan variables de entorno requeridas: {', '.join(faltantes)}"
        )
    return {n: env[n].strip() for n in names}


def _validar_uuid_env(nombre: str, valor: str) -> str:
    try:
        return str(uuid.UUID(valor))
    except ValueError:
        raise SmokeConfigError(f"La variable {nombre} debe ser un UUID válido") from None


def _build_client(
    base_url: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    partes = urlsplit(base_url.strip())
    host = (partes.hostname or "").lower()
    if (
        not host
        or partes.username
        or partes.password
        or partes.query
        or partes.fragment
    ):
        raise SmokeConfigError("SMOKE_BASE_URL inválida (sin credenciales, query ni fragmento)")
    if partes.scheme != "https":
        if not (
            partes.scheme == "http"
            and (transport is not None or host in ("localhost", "127.0.0.1"))
        ):
            raise SmokeConfigError("SMOKE_BASE_URL debe usar https:// en entornos remotos")

    return httpx.Client(
        base_url=base_url.strip().rstrip("/"),
        timeout=httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0),
        follow_redirects=False,
        trust_env=False,
        transport=transport,
    )


def paso_readiness(
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Verifica /health/ready, /health/esquema (24) y bloqueo 403 SIMULACION_NO_PERMITIDA."""
    cfg = _req_env(env, "SMOKE_BASE_URL")
    auth_token = (env.get("SMOKE_AUTH_TOKEN") or "").strip()
    contrato_raw = (env.get("SMOKE_CONTRATO_ID") or "").strip()
    periodo_raw = (env.get("SMOKE_PERIODO_ID") or "").strip()

    provistos = [bool(auth_token), bool(contrato_raw), bool(periodo_raw)]
    if any(provistos) and not all(provistos):
        raise SmokeConfigError(
            "Para validar 403 en readiness define juntas SMOKE_AUTH_TOKEN, SMOKE_CONTRATO_ID y SMOKE_PERIODO_ID"
        )

    contrato_id = _validar_uuid_env("SMOKE_CONTRATO_ID", contrato_raw) if contrato_raw else ""
    periodo_id = _validar_uuid_env("SMOKE_PERIODO_ID", periodo_raw) if periodo_raw else ""

    with _build_client(cfg["SMOKE_BASE_URL"], transport=transport) as client:
        r_ready = client.get("/health/ready")
        if r_ready.status_code != 200:
            raise SmokeCheckError(f"/health/ready respondió HTTP {r_ready.status_code}")

        r_esq = client.get("/health/esquema")
        if r_esq.status_code != 200:
            raise SmokeCheckError(f"/health/esquema respondió HTTP {r_esq.status_code}")
        datos_esq = r_esq.json()
        if int(datos_esq.get("schema_version") or 0) != 24:
            raise SmokeCheckError(
                f"schema_version inesperada: {datos_esq.get('schema_version')} (esperada 24)"
            )

        sim_verificada = False
        if auth_token and contrato_id and periodo_id:
            r_sim = client.post(
                f"/api/v1/contratos/{quote(contrato_id, safe='')}/periodos/{quote(periodo_id, safe='')}/sincronizar-buk",
                params={"simular_exito": "true"},
                headers={"Authorization": f"Bearer {auth_token}"},
            )
            if r_sim.status_code != 403:
                raise SmokeCheckError(
                    f"simular_exito=true debía responder 403 en producción (HTTP {r_sim.status_code})"
                )
            cuerpo_sim = r_sim.json() if r_sim.content else {}
            code = (
                (cuerpo_sim.get("error") or {}).get("code")
                if isinstance(cuerpo_sim, dict) and isinstance(cuerpo_sim.get("error"), dict)
                else (cuerpo_sim.get("code") if isinstance(cuerpo_sim, dict) else None)
            )
            if code != "SIMULACION_NO_PERMITIDA":
                raise SmokeCheckError(
                    f"simular_exito=true devolvió código 403 inesperado ({code or 'sin_codigo'})"
                )
            sim_verificada = True

    return {
        "step": "readiness",
        "ok": True,
        "schema_version": 24,
        "simulacion_bloqueada_403": sim_verificada,
    }


def paso_wa_webhook(
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Verifica handshake GET 200 y rechazo POST 401 con firma inválida."""
    cfg = _req_env(env, "SMOKE_BASE_URL", "SMOKE_WA_VERIFY_TOKEN")
    challenge = "smoke-challenge-24"

    with _build_client(cfg["SMOKE_BASE_URL"], transport=transport) as client:
        r_get = client.get(
            "/api/v1/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": cfg["SMOKE_WA_VERIFY_TOKEN"],
                "hub.challenge": challenge,
            },
        )
        if r_get.status_code != 200 or r_get.text != challenge:
            raise SmokeCheckError(
                f"GET /webhooks/whatsapp falló (HTTP {r_get.status_code})"
            )

        r_post = client.post(
            "/api/v1/webhooks/whatsapp",
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=" + ("0" * 64),
            },
            content=b'{"object":"whatsapp_business_account","entry":[]}',
        )
        if r_post.status_code != 401:
            raise SmokeCheckError(
                f"POST /webhooks/whatsapp con firma mala debía responder 401 (HTTP {r_post.status_code})"
            )

    return {
        "step": "wa-webhook",
        "ok": True,
        "handshake_200": True,
        "firma_invalida_401": True,
    }


def paso_wa_live(
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Ejecuta sync de verificación de WhatsApp y exige último log en `exito`."""
    cfg = _req_env(env, "SMOKE_BASE_URL", "SMOKE_AUTH_TOKEN", "SMOKE_WA_INTEGRACION_ID")
    iid = _validar_uuid_env("SMOKE_WA_INTEGRACION_ID", cfg["SMOKE_WA_INTEGRACION_ID"])
    headers = {"Authorization": f"Bearer {cfg['SMOKE_AUTH_TOKEN']}"}
    iid_q = quote(iid, safe="")

    with _build_client(cfg["SMOKE_BASE_URL"], transport=transport) as client:
        r_sync = client.post(f"/api/v1/integraciones/{iid_q}/sync", headers=headers, json={})
        if r_sync.status_code not in (200, 202):
            raise SmokeCheckError(
                f"POST /integraciones/<wa>/sync falló (HTTP {r_sync.status_code})"
            )

        intentos = 1 if transport is not None else 5
        ultimo_estado = "sin_logs"
        for i in range(intentos):
            r_logs = client.get(
                f"/api/v1/integraciones/{iid_q}/logs",
                params={"page_size": 5},
                headers=headers,
            )
            if r_logs.status_code != 200:
                raise SmokeCheckError(
                    f"GET /integraciones/<wa>/logs falló (HTTP {r_logs.status_code})"
                )
            datos = r_logs.json()
            items = datos.get("items") or []
            ultimo_estado = (
                str(items[0].get("status") or "")
                if items and isinstance(items[0], dict)
                else "sin_logs"
            )
            if ultimo_estado == "exito" or i + 1 >= intentos:
                break
            time.sleep(2.0)

        if ultimo_estado != "exito":
            raise SmokeCheckError(
                f"Último log de sincronización WhatsApp no fue exitoso (status={ultimo_estado})"
            )

    return {
        "step": "wa-live",
        "ok": True,
        "sync_http": r_sync.status_code,
        "ultimo_log_status": ultimo_estado,
    }


def paso_buk_live(
    env: Mapping[str, str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Ejecuta importación de trabajadores BUK del tenant piloto y devuelve solo el conteo."""
    cfg = _req_env(
        env,
        "SMOKE_BASE_URL",
        "SMOKE_AUTH_TOKEN",
        "SMOKE_CONTRATO_ID",
        "SMOKE_PERIODO_ID",
    )
    contrato_id = _validar_uuid_env("SMOKE_CONTRATO_ID", cfg["SMOKE_CONTRATO_ID"])
    periodo_id = _validar_uuid_env("SMOKE_PERIODO_ID", cfg["SMOKE_PERIODO_ID"])
    headers = {"Authorization": f"Bearer {cfg['SMOKE_AUTH_TOKEN']}"}

    with _build_client(cfg["SMOKE_BASE_URL"], transport=transport) as client:
        r = client.post(
            f"/api/v1/contratos/{quote(contrato_id, safe='')}/periodos/{quote(periodo_id, safe='')}/sincronizar-buk",
            params={"proveedor": "buk"},
            headers=headers,
        )
        if r.status_code != 200:
            raise SmokeCheckError(f"sincronizar-buk respondió HTTP {r.status_code}")
        body = r.json()
        if not body.get("ok") or body.get("modo") != "buk_api":
            raise SmokeCheckError(
                f"sincronizar-buk no completó en modo buk_api (modo={body.get('modo')})"
            )

    return {
        "step": "buk-live",
        "ok": True,
        "modo": body.get("modo"),
        "trabajadores_sincronizados": int(body.get("trabajadores_sincronizados") or 0),
    }


_STEP_RUNNERS = {
    "readiness": paso_readiness,
    "wa-webhook": paso_wa_webhook,
    "wa-live": paso_wa_live,
    "buk-live": paso_buk_live,
}


def run_smoke(
    step: str,
    env: Mapping[str, str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[dict]:
    """Ejecuta uno o todos los pasos exigiendo `SMOKE_ALLOW_LIVE=1`."""
    datos_env = os.environ if env is None else env
    if (datos_env.get("SMOKE_ALLOW_LIVE") or "").strip() != "1":
        raise SmokeConfigError(
            "SMOKE_ALLOW_LIVE=1 es obligatorio para ejecutar smoke_camino_b.py"
        )

    seleccionados = list(STEPS) if step == "all" else [step]
    resultados: list[dict] = []
    for nombre in seleccionados:
        runner = _STEP_RUNNERS.get(nombre)
        if runner is None:
            raise SmokeConfigError(f"Paso desconocido: {nombre}")
        resultados.append(runner(datos_env, transport=transport))
    return resultados


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Smoke controlado de Camino B (Buk + WhatsApp Cloud API)."
    )
    parser.add_argument(
        "--step",
        choices=("all", *STEPS),
        default="readiness",
        help="Paso a ejecutar (por defecto: readiness).",
    )
    args = parser.parse_args(argv)

    try:
        resultados = run_smoke(args.step, env=env)
    except SmokeConfigError as exc:
        print(f"[CONFIG] {exc}", file=sys.stderr)
        return 2
    except SmokeCheckError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] Fallo inesperado ({type(exc).__name__})", file=sys.stderr)
        return 1

    for res in resultados:
        resumen = " ".join(f"{k}={v}" for k, v in res.items())
        print(f"[OK] {resumen}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
