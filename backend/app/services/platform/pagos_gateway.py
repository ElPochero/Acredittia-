"""Adaptador de pasarela de pagos configurable por `.env` (Transbank Webpay Plus y Stripe).

Sin dependencias externas adicionales (usa `httpx`). La empresa solo configura
`PAYMENT_PROVIDER=transbank` o `PAYMENT_PROVIDER=stripe` y sus llaves en `.env`.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from ...config import settings

logger = logging.getLogger("acredittia.pagos_gateway")

TRANSBANK_URLS = {
    "integration": "https://webpay3gint.transbank.cl",
    "production": "https://webpay3g.transbank.cl",
}
STRIPE_CHECKOUT_URL = "https://api.stripe.com/v1/checkout/sessions"
CMF_UF_URL = "https://api.cmfchile.cl/api-sbifv3/recursos_api/uf"
MINDICADOR_UF_URL = "https://mindicador.cl/api/uf"
try:
    _TZ_CL = ZoneInfo("America/Santiago")
except ZoneInfoNotFoundError:
    _TZ_CL = timezone(timedelta(hours=-3))

_transport_factory: Callable[[], httpx.BaseTransport] | None = None
_uf_cache: dict[str, float] = {}


class PaymentGatewayError(RuntimeError):
    """Error al iniciar una sesión de pago o consultar el valor diario de la UF."""


def set_payment_transport_factory(factory: Callable[[], httpx.BaseTransport] | None) -> None:
    global _transport_factory
    _transport_factory = factory


def limpiar_cache_uf() -> None:
    _uf_cache.clear()


def _parse_numero_cl(raw: object) -> float:
    if isinstance(raw, (int, float)):
        return float(raw)
    txt = str(raw or "").strip()
    if "," in txt:
        txt = txt.replace(".", "").replace(",", ".")
    return float(txt)


def obtener_valor_uf_clp(fecha: date | None = None) -> float:
    """Obtiene el valor diario oficial de la UF en CLP con caché por día calendario.

    Orden de consulta:
    1) API oficial CMF Chile (si `CMF_API_KEY` está configurado en `.env`).
    2) API pública `mindicador.cl` (datos Banco Central de Chile, sin API key).
    Falla explícitamente con `PaymentGatewayError` si ambas fuentes fallan: nunca
    cobra usando un valor manual desactualizado.
    """
    dia = fecha or datetime.now(_TZ_CL).date()
    clave = dia.isoformat()
    if clave in _uf_cache:
        return _uf_cache[clave]

    errores: list[str] = []
    cmf_key = (settings.cmf_api_key or "").strip()

    with _client(timeout=10.0) as client:
        if cmf_key:
            try:
                resp = client.get(
                    CMF_UF_URL,
                    params={"apikey": cmf_key, "formato": "json"},
                    follow_redirects=False,
                )
                if resp.status_code < 400:
                    ufs = (resp.json() or {}).get("UFs") or []
                    if ufs:
                        val = _parse_numero_cl(ufs[0].get("Valor"))
                        if 1000.0 <= val <= 500000.0:
                            _uf_cache[clave] = val
                            return val
                errores.append(f"CMF HTTP {resp.status_code}")
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                errores.append(f"CMF: {exc}")

        try:
            resp = client.get(MINDICADOR_UF_URL, follow_redirects=False)
            if resp.status_code < 400:
                serie = (resp.json() or {}).get("serie") or []
                if serie:
                    val = _parse_numero_cl(serie[0].get("valor"))
                    if 1000.0 <= val <= 500000.0:
                        _uf_cache[clave] = val
                        return val
            errores.append(f"mindicador HTTP {resp.status_code}")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            errores.append(f"mindicador: {exc}")

    raise PaymentGatewayError(
        "No se pudo obtener el valor diario de la UF en tiempo real ("
        + "; ".join(errores)
        + ")"
    )


def _client(timeout: float = 20.0) -> httpx.Client:
    tr = _transport_factory() if _transport_factory else None
    return httpx.Client(transport=tr, timeout=timeout)


def crear_sesion_pago(
    *,
    company_id: uuid.UUID,
    suscripcion_id: uuid.UUID,
    plan_nombre: str,
    monto_clp: int,
    return_url: str,
    cancel_url: str | None = None,
) -> dict:
    """Crea una intención/sesión de pago según `PAYMENT_PROVIDER` (`none` | `transbank` | `stripe`)."""
    provider = (settings.payment_provider or "none").strip().lower()
    if provider == "none" or monto_clp <= 0:
        return {
            "provider": provider,
            "requiere_accion": False,
            "redirect_url": None,
            "gateway_ref": None,
        }

    if provider == "transbank":
        code = settings.transbank_commerce_code.strip()
        secret = settings.transbank_api_key.strip()
        if not code or not secret:
            raise PaymentGatewayError(
                "Configure TRANSBANK_COMMERCE_CODE y TRANSBANK_API_KEY para PAYMENT_PROVIDER=transbank"
            )
        base = TRANSBANK_URLS.get(
            (settings.transbank_env or "integration").strip().lower(),
            TRANSBANK_URLS["integration"],
        )
        buy_order = f"ACR-{str(suscripcion_id).replace('-', '')[:18]}"
        session_id = f"CID-{str(company_id).replace('-', '')[:18]}"
        with _client() as client:
            try:
                resp = client.post(
                    f"{base}/rswebpaytransaction/api/webpay/v1.2/transactions",
                    headers={
                        "Tbk-Api-Key-Id": code,
                        "Tbk-Api-Key-Secret": secret,
                        "Content-Type": "application/json",
                    },
                    json={
                        "buy_order": buy_order,
                        "session_id": session_id,
                        "amount": int(monto_clp),
                        "return_url": return_url,
                    },
                    follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise PaymentGatewayError(f"Error de red iniciando Webpay Plus: {exc}") from exc
        if resp.status_code >= 400:
            raise PaymentGatewayError(f"Transbank rechazó la transacción (HTTP {resp.status_code})")
        data = resp.json()
        token = str(data.get("token") or "").strip()
        url = str(data.get("url") or "").strip()
        if not token or not url:
            raise PaymentGatewayError("Transbank devolvió una respuesta incompleta sin token/url")
        return {
            "provider": "transbank",
            "requiere_accion": True,
            "redirect_url": f"{url}?token_ws={token}",
            "gateway_ref": token,
        }

    if provider == "stripe":
        sk = settings.stripe_secret_key.strip()
        if not sk:
            raise PaymentGatewayError("Configure STRIPE_SECRET_KEY para PAYMENT_PROVIDER=stripe")
        with _client() as client:
            try:
                resp = client.post(
                    STRIPE_CHECKOUT_URL,
                    headers={"Authorization": f"Bearer {sk}"},
                    data={
                        "mode": "payment",
                        "success_url": return_url,
                        "cancel_url": cancel_url or return_url,
                        "line_items[0][price_data][currency]": "clp",
                        "line_items[0][price_data][unit_amount]": str(int(monto_clp)),
                        "line_items[0][price_data][product_data][name]": f"Suscripción ACREDITTIA · {plan_nombre}",
                        "line_items[0][quantity]": "1",
                        "metadata[company_id]": str(company_id),
                        "metadata[suscripcion_id]": str(suscripcion_id),
                    },
                    follow_redirects=False,
                )
            except httpx.HTTPError as exc:
                raise PaymentGatewayError(f"Error de red iniciando Stripe Checkout: {exc}") from exc
        if resp.status_code >= 400:
            raise PaymentGatewayError(f"Stripe rechazó la sesión de pago (HTTP {resp.status_code})")
        data = resp.json()
        sid = str(data.get("id") or "").strip()
        url = str(data.get("url") or "").strip()
        if not sid or not url:
            raise PaymentGatewayError("Stripe devolvió una sesión incompleta sin id/url")
        return {
            "provider": "stripe",
            "requiere_accion": True,
            "redirect_url": url,
            "gateway_ref": sid,
        }

    raise PaymentGatewayError(f"PAYMENT_PROVIDER no soportado: {provider}")
