"""Pruebas unitarias offline del conector Talana RR.HH. y su cliente HTTP anti-SSRF."""
from __future__ import annotations

import json
import httpx
import pytest

from app.services.platform.talana_client import (
    TALANA_DEFAULT_ENDPOINT,
    TalanaApiError,
    TalanaClient,
    TalanaSsrfError,
    normalizar_endpoint_talana,
)


def test_normalizar_endpoint_talana_valida_allowlist():
    assert normalizar_endpoint_talana(None) == TALANA_DEFAULT_ENDPOINT
    assert TALANA_DEFAULT_ENDPOINT == "https://talana.com/es/api"
    assert normalizar_endpoint_talana("https://talana.com/es/api/") == TALANA_DEFAULT_ENDPOINT
    assert normalizar_endpoint_talana("https://remuneraciones.talana.com/es/api/") == "https://remuneraciones.talana.com/es/api"
    assert normalizar_endpoint_talana("https://peru.talana.com/es/api") == "https://peru.talana.com/es/api"

    for malo in (
        "http://remuneraciones.talana.com/es/api",
        "https://evil.example.com/es/api",
        "https://talana.com.evil.cl/es/api",
        "https://169.254.169.254/latest/meta-data",
    ):
        with pytest.raises(TalanaSsrfError):
            normalizar_endpoint_talana(malo)


def test_talana_client_pagina_y_normaliza_trabajadores():
    llamadas: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append((str(request.url), request.headers.get("Authorization", "")))
        if request.url.path.endswith("/contrato-paginado/") and not request.url.query:
            return httpx.Response(
                200,
                json={
                    "next": "https://talana.com/es/api/contrato-paginado/?page=2",
                    "results": [
                        {
                            "vigente": True,
                            "cargo": {"nombre": "Operador Caex"},
                            "empleado": {
                                "rut": "12.345.678-5",
                                "nombre": "Juan",
                                "apellidoPaterno": "Pérez",
                                "apellidoMaterno": "Soto",
                                "email": "juan@empresa.cl",
                            },
                        },
                        {
                            "vigente": False,
                            "empleado": {"rut": "11.111.111-1", "nombre": "Inactivo"},
                        },
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "next": None,
                "results": [
                    {
                        "vigente": True,
                        "cargo": "Prevencionista",
                        "persona": {
                            "rut": "19.112.466-9",
                            "nombreCompleto": "María Rojas",
                            "telefono": "+56912345678",
                        },
                    }
                ],
            },
        )

    client = TalanaClient("tok-talana-123", transport=httpx.MockTransport(handler))
    emps = client.listar_empleados_activos()

    assert len(emps) == 2
    assert all(auth == "Token tok-talana-123" for _, auth in llamadas)
    nombres = {e.rut: (e.nombre, e.cargo) for e in emps}
    assert nombres["12.345.678-5"] == ("Juan Pérez Soto", "Operador Caex")
    assert nombres["19.112.466-9"] == ("María Rojas", "Prevencionista")


def test_talana_client_rechaza_401_y_ssrf_en_next():
    def h401(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=json.dumps({"detail": "Invalid token"}))

    client_401 = TalanaClient("bad-tok", transport=httpx.MockTransport(h401))
    with pytest.raises(TalanaApiError) as exc_info:
        client_401.listar_empleados_activos()
    assert exc_info.value.es_credencial is True

    def h_ssrf(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"next": "https://127.0.0.1/es/api/contrato-paginado/?page=2", "results": []},
        )

    client_ssrf = TalanaClient("tok-ok", transport=httpx.MockTransport(h_ssrf))
    with pytest.raises(TalanaSsrfError):
        client_ssrf.listar_empleados_activos()


def test_talana_contrato_no_vigente_descripcion_cargo_ciclo_y_429_http_date(monkeypatch):
    """Cubre campos oficiales Talana (contrato_no_vigente, descripcionDelCargo), corte de ciclo y Retry-After fecha."""
    monkeypatch.setattr("app.services.platform.talana_client.time.sleep", lambda _s: None)

    # 1) contrato_no_vigente=True se excluye; descripcionDelCargo se usa; ciclo en next corta limpio
    def h_ciclo(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/contrato-paginado/") and not req.url.query:
            return httpx.Response(
                200,
                json={
                    "next": "https://talana.com/es/api/contrato-paginado/",
                    "results": [
                        {
                            "contrato_no_vigente": True,
                            "empleado": 9001,
                            "empleadoDetails": {"rut": "12.345.678-5", "nombre": "Finiquitado", "apellidoPaterno": "Uno"},
                        },
                        {
                            "id": 77,
                            "empleado": 4821,
                            "activo": "true",
                            "contrato_no_vigente": False,
                            "cargo": "Supervisor Faena",
                            "empleadoDetails": {
                                "id": 4821,
                                "rut": "19.112.466-9",
                                "nombre": "Carla",
                                "apellidoPaterno": "Díaz",
                                "apellidoMaterno": "Mora",
                            },
                        },
                    ],
                },
            )
        return httpx.Response(404)

    c1 = TalanaClient("tok-ok", transport=httpx.MockTransport(h_ciclo))
    emps = c1.listar_empleados_activos()
    assert c1.paginacion_incompleta is True
    assert len(emps) == 1
    assert emps[0].rut == "19.112.466-9"
    assert emps[0].nombre == "Carla Díaz Mora"
    assert emps[0].cargo == "Supervisor Faena"
    assert emps[0].buk_id == "talana:4821"

    # 1b) Filtro de cierre de período envía search_since, search_to y type_status_search=actives
    from datetime import date

    urls_periodo: list[str] = []

    def h_periodo(req: httpx.Request) -> httpx.Response:
        urls_periodo.append(str(req.url))
        return httpx.Response(200, json={"next": None, "results": []})

    c_per = TalanaClient("tok-ok", transport=httpx.MockTransport(h_periodo))
    c_per.listar_empleados_activos(search_since=date(2026, 3, 1), search_to=date(2026, 3, 31))
    assert urls_periodo == [
        "https://talana.com/es/api/contrato-paginado/?type_status_search=actives&search_since=20260301&search_to=20260331"
    ]

    # 2) HTTP 429 con Retry-After en formato fecha HTTP no lanza ValueError y reintenta
    intentos = {"n": 0}

    def h_429(_req: httpx.Request) -> httpx.Response:
        intentos["n"] += 1
        if intentos["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"})
        return httpx.Response(200, json={"next": None, "results": []})

    c2 = TalanaClient("tok-ok", transport=httpx.MockTransport(h_429))
    assert c2.listar_empleados_activos() == []
    assert intentos["n"] == 2

    # 3) Content-Type HTML rechazado
    c3 = TalanaClient(
        "tok-ok",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, text="<html>login</html>", headers={"Content-Type": "text/html"})
        ),
    )
    with pytest.raises(TalanaApiError, match="Content-Type"):
        c3.listar_empleados_activos()


def test_talana_integracion_e2e_importacion_sync_401_y_arco(app_cliente, empresa_a, contrato_a):
    """Flujo E2E: bóveda Talana -> importar-trabajadores -> sync conector -> 401 CREDENCIAL_EXPIRADA -> ARCO+."""
    import uuid
    from sqlalchemy import select
    from app.database import worker_session
    from app.models import Actividad, Alerta, Integracion, Sujeto
    from app.services.platform.talana_client import set_talana_transport_factory
    from tests.conftest import API, rut_valido

    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])
    rut_activo = rut_valido(821)
    rut_suprimido = rut_valido(822)

    # Crear y anonimizar trabajador ARCO+ antes de importar desde Talana
    r_suj = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": str(c_id), "nombre": "Borrado Ley", "rut": rut_suprimido, "cargo": "Operador"},
    )
    assert r_suj.status_code == 201, r_suj.text
    r_anon = app_cliente.post(
        f"{API}/personal/{r_suj.json()['id']}/anonimizar",
        headers=empresa_a["headers"],
        json={"motivo": "Solicitud ARCO+ de prueba Talana"},
    )
    assert r_anon.status_code == 200, r_anon.text

    # Crear y activar integración Talana en bóveda
    r_crea = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "talana",
            "config": {"endpoint": "https://remuneraciones.talana.com/es/api", "frecuencia": "diaria", "contrato_id": str(c_id)},
            "credenciales": {"api_token": "tok-talana-e2e-secret"},
        },
    )
    assert r_crea.status_code == 201, r_crea.text
    iid = uuid.UUID(r_crea.json()["id"])
    assert app_cliente.patch(
        f"{API}/integraciones/{iid}",
        headers=empresa_a["headers"],
        json={"estado": "activa"},
    ).status_code == 200

    def _ok_transport() -> httpx.BaseTransport:
        return httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "next": None,
                    "results": [
                        {"vigente": True, "cargo": "Electricista", "empleado": {"rut": rut_activo, "nombre": "Pedro", "apellidoPaterno": "Lagos"}},
                        {"vigente": True, "cargo": "Operador", "empleado": {"rut": rut_suprimido, "nombre": "Borrado Ley"}},
                    ],
                },
            )
        )

    try:
        set_talana_transport_factory(_ok_transport)
        r_imp = app_cliente.post(
            f"{API}/integraciones/{iid}/importar-trabajadores",
            headers=empresa_a["headers"],
            json={"contrato_id": str(c_id)},
        )
        assert r_imp.status_code == 200, r_imp.text
        body = r_imp.json()
        assert body["proveedor"] == "talana"
        assert body["creados"] == 1
        assert body["omitidos_suprimidos"] == 1

        # Verificar que Actividad se registró bajo plataforma="talana" (no "buk")
        with worker_session(company_id=cid) as db:
            act = db.scalars(
                select(Actividad).where(
                    Actividad.company_id == cid,
                    Actividad.plataforma == "talana",
                )
            ).first()
            assert act is not None
            assert "Talana" in (act.descripcion or "")
            assert db.scalar(select(Sujeto).where(Sujeto.company_id == cid, Sujeto.rut == rut_suprimido)) is None

        # Conector TalanaConector vía /sync con 401 -> con_error + Alerta CREDENCIAL_EXPIRADA
        set_talana_transport_factory(
            lambda: httpx.MockTransport(lambda _r: httpx.Response(401, json={"detail": "Invalid token"}))
        )
        r_sync = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
        assert r_sync.status_code in (200, 202), r_sync.text
        with worker_session(company_id=cid) as db:
            assert db.get(Integracion, iid).estado == "con_error"
            alerta = db.scalar(
                select(Alerta).where(
                    Alerta.company_id == cid,
                    Alerta.plataforma == "talana",
                    Alerta.titulo.like("CREDENCIAL_EXPIRADA%"),
                )
            )
            assert alerta is not None
    finally:
        set_talana_transport_factory(None)
