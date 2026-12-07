"""Controles OWASP ASVS Nivel 2 y cookies HttpOnly dual-mode + CSRF."""
from __future__ import annotations

import pathlib
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.database import worker_session
from app.models import User
from app.services.platform.rate_limit import reset_rate_limit_store
from tests.conftest import API, CLAVE


def test_backdoor_login_removido(app_cliente):
    for email in ("maria.fernandez@acredittia.cl", "andrea.castillo@acredittia.cl"):
        r = app_cliente.post(f"{API}/auth/login", json={"email": email, "password": CLAVE})
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "CREDENCIALES_INVALIDAS"


def test_reuso_refresh_revoca_toda_la_familia(app_cliente, empresa_a):
    r_login2 = app_cliente.post(
        f"{API}/auth/login",
        json={"email": empresa_a["email"], "password": CLAVE},
    )
    assert r_login2.status_code == 200
    rt_extra = r_login2.json()["refresh_token"]

    viejo = empresa_a["refresh_token"]
    r_rot = app_cliente.post(f"{API}/auth/refresh", json={"refresh_token": viejo})
    assert r_rot.status_code == 200
    nuevo_rt = r_rot.json()["refresh_token"]

    # Reutilizar un refresh ya rotado revoca también sesiones/hermanos activos del usuario.
    r_reuse = app_cliente.post(f"{API}/auth/refresh", json={"refresh_token": viejo})
    assert r_reuse.status_code == 401
    assert r_reuse.json()["error"]["code"] == "REFRESH_INVALIDO"

    assert app_cliente.post(f"{API}/auth/refresh", json={"refresh_token": nuevo_rt}).status_code == 401
    assert app_cliente.post(f"{API}/auth/refresh", json={"refresh_token": rt_extra}).status_code == 401


def test_cookie_httponly_y_csrf_double_submit(app_cliente, empresa_a):
    from fastapi.testclient import TestClient
    from app.main import app

    # Cliente aislado con cookie jar limpio para modo cookie.
    with TestClient(app) as c:
        r_in = c.post(
            f"{API}/auth/login",
            headers={"X-Auth-Mode": "cookie"},
            json={"email": empresa_a["email"], "password": CLAVE},
        )
        assert r_in.status_code == 200, r_in.text
        set_cookie_hdr = " ".join(r_in.headers.get_list("set-cookie"))
        assert "HttpOnly" in set_cookie_hdr
        assert "acredittia_access" in c.cookies
        assert "acredittia_refresh" in c.cookies
        assert "acredittia_csrf" in c.cookies

        # Lectura funciona usando solo cookie HttpOnly.
        r_me = c.get(f"{API}/auth/me")
        assert r_me.status_code == 200, r_me.text

        # Mutación con cookie pero sin X-CSRF-Token falla 403 CSRF_INVALIDO.
        r_no_csrf = c.patch(f"{API}/auth/me", json={"nombre": "Sin CSRF"})
        assert r_no_csrf.status_code == 403
        assert r_no_csrf.json()["error"]["code"] == "CSRF_INVALIDO"

        # Con X-CSRF-Token correcto pasa.
        csrf = c.cookies.get("acredittia_csrf")
        r_ok = c.patch(
            f"{API}/auth/me",
            headers={"X-CSRF-Token": csrf},
            json={"nombre": "Con CSRF"},
        )
        assert r_ok.status_code == 200, r_ok.text

        # Refresh en modo cookie sin body usa cookie acredittia_refresh y rota cookies.
        r_ref = c.post(f"{API}/auth/refresh", headers={"X-Auth-Mode": "cookie"})
        assert r_ref.status_code == 200, r_ref.text

        # Logout revoca y limpia cookies.
        r_out = c.post(
            f"{API}/auth/logout",
            headers={"X-Auth-Mode": "cookie", "X-CSRF-Token": c.cookies.get("acredittia_csrf")},
        )
        assert r_out.status_code == 200
        assert c.get(f"{API}/auth/me").status_code == 401


def test_rate_limit_login_fallback_memoria(app_cliente, empresa_a, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "redis_url", "")
    reset_rate_limit_store()
    try:
        for _ in range(10):
            r = app_cliente.post(
                f"{API}/auth/login",
                json={"email": empresa_a["email"], "password": "Mal12345"},
            )
            assert r.status_code == 401
        r_lim = app_cliente.post(
            f"{API}/auth/login",
            json={"email": empresa_a["email"], "password": "Mal12345"},
        )
        assert r_lim.status_code == 429
        assert r_lim.json()["error"]["code"] == "RATE_LIMITED"
        assert int(r_lim.headers["retry-after"]) >= 1
    finally:
        reset_rate_limit_store()


def test_magic_bytes_rechaza_contenido_falsificado(app_cliente, empresa_a, contrato_a):
    r_docs = app_cliente.get(
        f"{API}/contratos/{contrato_a['id']}/documentos", headers=empresa_a["headers"]
    )
    doc_id = r_docs.json()["items"][0]["id"]
    r_sas = app_cliente.post(
        f"{API}/documentos/{doc_id}/upload-url",
        headers=empresa_a["headers"],
        json={"filename": "falso.pdf", "content_type": "text/html"},
    )
    assert r_sas.status_code == 200
    sas = r_sas.json()
    # content_type derivado de extensión, ignorando text/html del cliente
    assert sas["headers"]["Content-Type"] == "application/pdf"

    ruta_local = sas["upload_url"].removeprefix("http://test")
    r_put = app_cliente.put(ruta_local, content=b"<script>alert(1)</script>", headers=sas["headers"])
    assert r_put.status_code == 400
    assert r_put.json()["error"]["code"] == "CONTENIDO_ARCHIVO_INVALIDO"


def test_cors_headers_presentes_en_403_y_500(app_cliente, empresa_a, contrato_a, monkeypatch):
    from app import main
    from tests.conftest import crear_contract_admin

    origen = "http://test"
    visor = crear_contract_admin(app_cliente, empresa_a, contrato_a["id"], role="visor")
    denegada = app_cliente.post(
        f"{API}/contratos", headers={**visor["headers"], "Origin": origen}, json={},
    )
    assert denegada.status_code == 403
    assert denegada.json()["error"]["code"] == "SOLO_LECTURA"

    def fallo():
        raise RuntimeError("detalle privado de prueba")

    monkeypatch.setattr(main, "schema_version", fallo)
    interna = app_cliente.get("/health/esquema", headers={"Origin": origen})
    assert interna.status_code == 500
    assert interna.json() == {
        "error": {"code": "INTERNAL_ERROR", "message": "Error interno del servidor"},
    }
    for respuesta in (denegada, interna):
        assert respuesta.headers["access-control-allow-origin"] == origen
        assert respuesta.headers["x-content-type-options"] == "nosniff"
        assert respuesta.headers["x-request-id"]


def test_cabeceras_seguridad_cors_y_lockfile(app_cliente):
    r = app_cliente.get("/health")
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

    r_opt = app_cliente.options(
        f"{API}/contratos",
        headers={
            "Origin": "http://test",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, X-Company-Id, traceparent, X-Request-ID, X-CSRF-Token",
        },
    )
    assert r_opt.status_code in (200, 204)
    allow_hdrs = (r_opt.headers.get("access-control-allow-headers") or "").lower()
    for h in ("authorization", "x-company-id", "traceparent", "x-request-id"):
        assert h in allow_hdrs

    lock_path = pathlib.Path(__file__).resolve().parents[2] / "requirements.lock"
    assert lock_path.is_file()
    lines = [l.strip() for l in lock_path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    assert len(lines) >= 10
    assert all("==" in l for l in lines)


def test_token_emitido_antes_de_password_changed_at_es_rechazado(app_cliente, empresa_a):
    # Simula password_changed_at posterior al iat del access token.
    with worker_session(is_admin=True) as db:
        import uuid
        u = db.get(User, uuid.UUID(empresa_a["user_id"]))
        u.password_changed_at = datetime.now(timezone.utc) + timedelta(seconds=10)
        db.commit()
    r = app_cliente.get(f"{API}/auth/me", headers=empresa_a["headers"])
    assert r.status_code == 401
