"""Pruebas T2 — Integración HTTP real BUK RR.HH. (MockTransport, sin red externa).

Cubre:
- Paginación de 2 páginas, filtrado de inactivos, matching por RUT normalizado
  dentro de la misma empresa, baja de ausentes, descarte de campos sensibles
  (sueldo, salud, direccion, banco) y preservación de `PeriodoDocumento`.
- Errores 401/403 -> `Integracion.estado == 'con_error'` + `Alerta` con
  `CREDENCIAL_EXPIRADA` sin filtrar el token.
- Timeout y 502 -> fallo limpio sin 500 y tope estricto de 2 reintentos (3 intentos).
- Anti-SSRF: IPs privadas/loopback/link-local/CGNAT/IPv4-mapped IPv6, puerto != 443,
  `http://`, host externo, ciclo de paginación (`next` repetido), redirecciones 3xx,
  respuesta >5 MiB y Content-Type no JSON.
- Ley 21.719 (ARCO+): trabajador anonimizado no reaparece y su fila `anonimizado_at`
  nunca se muta.
- Producción / RBAC / Talana: `simular_exito=true` -> 403 `SIMULACION_NO_PERMITIDA`
  en producción y 200 en desarrollo; roles `adc` y `visor` -> 403 `ROL_INSUFICIENTE`;
  `talana` no simulado -> `manual_fallback`.
- Aislamiento multi-tenant: Tenant A no puede leer ni disparar secretos de Tenant B.
"""
from __future__ import annotations

import socket
import uuid
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app import main as _app_main  # noqa: F401
from app import security
from app.config import settings
from app.database import worker_session
from app.models import (
    Actividad,
    Alerta,
    Integracion,
    PeriodoDocumento,
    PeriodoLaboral,
    Sujeto,
    SyncLog,
    User,
)
from app.services.platform.buk_client import (
    BukApiError,
    BukClient,
    BukEmpleado,
    BukSsrfError,
    PinnedPublicIPBackend,
    extraer_subdominio_buk,
    normalizar_rut_clave,
    set_buk_transport_factory,
    validar_ip_publica,
    validar_subdominio_buk,
)
from app.services.platform.integraciones import get_secret_writer, ref_de_integracion
from tests.conftest import API, CLAVE, rut_valido


@pytest.fixture(autouse=True)
def _limpiar_transport_y_sleep(monkeypatch):
    monkeypatch.setattr("app.services.platform.buk_client.time.sleep", lambda _s: None)
    yield
    set_buk_transport_factory(None)


def _crear_periodo_con_doc(sesion_db, contrato_id: uuid.UUID, nombre: str = "Octubre 2026"):
    per = PeriodoLaboral(
        contrato_id=contrato_id,
        nombre=nombre,
        mes_anio="2026-10",
        fecha_inicio=date(2026, 10, 1),
        fecha_fin=date(2026, 10, 31),
        estado="abierto",
    )
    sesion_db.add(per)
    sesion_db.flush()
    pdoc = PeriodoDocumento(
        periodo_id=per.id,
        nombre="Liquidaciones de Sueldo",
        ambito="contrato",
        estado="pendiente",
        archivo_url=None,
    )
    sesion_db.add(pdoc)
    sesion_db.commit()
    return per, pdoc


def _conectar_buk(app_cliente, empresa, *, subdominio: str = "acme", api_key: str = "buk-secret-token-999"):
    r = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa["headers"],
        json={
            "tipo": "buk",
            "config": {"subdominio": subdominio},
            "credenciales": {"api_key": api_key},
        },
    )
    assert r.status_code in (200, 201), r.text
    integ = r.json()
    r_act = app_cliente.patch(
        f"{API}/integraciones/{integ['id']}",
        headers=empresa["headers"],
        json={"estado": "activa"},
    )
    assert r_act.status_code == 200, r_act.text
    return r_act.json()


def _crear_usuario_rol(app_cliente, company_id: str, role: str, email: str, contrato_id: str | None = None) -> dict:
    with worker_session(is_admin=True) as db:
        u = User(
            email=email,
            nombre=f"Usuario {role}",
            password_hash=security.hash_password(CLAVE),
            role=role,
            company_id=uuid.UUID(company_id),
            contrato_id=uuid.UUID(contrato_id) if contrato_id else None,
            status="approved",
            activo=True,
        )
        db.add(u)
        db.commit()
        uid = str(u.id)
    r = app_cliente.post(f"{API}/auth/login", json={"email": email, "password": CLAVE})
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    return {"user_id": uid, "token": tok, "headers": {"Authorization": f"Bearer {tok}"}}


# ============================================================================
# 1. Flujo HTTP real: paginación 2 páginas, filtrado inactivos, matching RUT,
#    descarte de campos extra y PeriodoDocumento intacto (CA 13)
# ============================================================================
def test_buk_sync_dos_paginas_matching_rut_descarte_campos_y_docs_intactos(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])
    per, pdoc = _crear_periodo_con_doc(sesion_db, c_id)
    _conectar_buk(app_cliente, empresa_a, subdominio="acme", api_key="tok-real-acme-01")

    rut_existente = rut_valido(10)
    rut_nuevo = rut_valido(11)
    rut_inactivo = rut_valido(12)
    rut_ausente = rut_valido(13)

    # Trabajador preexistente en BD (con cargo antiguo) y otro que ya no está en Buk
    s_exist = Sujeto(
        company_id=cid,
        contrato_id=c_id,
        tipo="trabajador",
        nombre="Nombre Viejo",
        rut=security.normalizar_rut(rut_existente),
        cargo="Ayudante",
        estado="ok",
    )
    s_ausente = Sujeto(
        company_id=cid,
        contrato_id=c_id,
        tipo="trabajador",
        nombre="Trabajador Retirado",
        rut=security.normalizar_rut(rut_ausente),
        cargo="Soldador",
        estado="ok",
    )
    sesion_db.add_all([s_exist, s_ausente])
    sesion_db.commit()

    rut_existente_sin_puntos = normalizar_rut_clave(rut_existente)
    rut_nuevo_con_guion = rut_nuevo.replace(".", "").lower()

    urls_pedidas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("auth_token") == "tok-real-acme-01"
        urls_pedidas.append(str(request.url))
        page = request.url.params.get("page", "1")
        if page == "1":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json; charset=utf-8"},
                json={
                    "data": [
                        {
                            "id": 101,
                            "rut": rut_existente_sin_puntos,
                            "full_name": "Juan Pérez Actualizado",
                            "current_job": {"role": {"name": "Operador Grúa"}},
                            "status": "activo",
                            # Campos sensibles que deben descartarse
                            "sueldo": 2500000,
                            "salary": 2500000,
                            "salud": "Isapre Colmena",
                            "direccion": "Av. Providencia 1234",
                            "banco": "BancoEstado",
                            "email": "privado@buk.cl",
                            "phone": "+56999999999",
                        },
                        {
                            "id": 102,
                            "rut": rut_inactivo,
                            "full_name": "Inactivo Buk",
                            "cargo": "Chofer",
                            "status": "inactivo",
                            "active": False,
                        },
                    ],
                    "pagination": {
                        "next": "https://acme.buk.cl/api/v1/chile/employees/active?page=2&page_size=100"
                    },
                },
            )
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={
                "data": [
                    {
                        "id": 103,
                        "rut": rut_nuevo_con_guion,
                        "first_name": "Camila",
                        "surname": "Soto",
                        "current_job": {"name": "Prevencionista"},
                        "active": True,
                        "sueldo": 1900000,
                        "salud": "Fonasa",
                        "direccion": "Calle Falsa 123",
                        "banco": "BCI",
                    }
                ],
                "pagination": {"next": None},
            },
        )

    set_buk_transport_factory(lambda: httpx.MockTransport(handler))

    r = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["modo"] == "buk_api"
    assert body["trabajadores_sincronizados"] == 2
    assert body["trabajadores_creados"] == 1
    assert body["trabajadores_actualizados"] == 1
    assert body["trabajadores_bajas"] == 1
    assert body["documentos_sincronizados"] == 0
    assert body["documentos_importados"] == 0
    assert len(urls_pedidas) == 2

    # Verificar BD: existente actualizado, nuevo creado con checklist, inactivo ignorado, ausente en baja
    sesion_db.expire_all()
    sujetos = list(
        sesion_db.scalars(
            select(Sujeto).where(Sujeto.company_id == cid, Sujeto.contrato_id == c_id)
        ).all()
    )
    por_rut = {normalizar_rut_clave(s.rut): s for s in sujetos}
    assert normalizar_rut_clave(rut_inactivo) not in por_rut

    s_upd = por_rut[normalizar_rut_clave(rut_existente)]
    assert s_upd.nombre == "Juan Pérez Actualizado"
    assert s_upd.cargo == "Operador Grúa"
    assert s_upd.email is None
    assert s_upd.telefono is None
    assert s_upd.datos_verificados == {}

    s_new = por_rut[normalizar_rut_clave(rut_nuevo)]
    assert s_new.nombre == "Camila Soto"
    assert s_new.cargo == "Prevencionista"
    assert s_new.estado == "proc"
    assert s_new.email is None
    assert s_new.telefono is None

    s_baja = por_rut[normalizar_rut_clave(rut_ausente)]
    assert s_baja.estado == "baja"

    # PeriodoDocumento totalmente intacto (CA 13: no URL falsa ni cambio de estado)
    pdoc_after = sesion_db.get(PeriodoDocumento, pdoc.id)
    assert pdoc_after.estado == "pendiente"
    assert pdoc_after.archivo_url is None


def test_buk_client_dto_descarta_campos_extra():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={
                "data": [
                    {
                        "id": "42",
                        "rut": rut_valido(20),
                        "full_name": "Elena Díaz",
                        "current_job": {"role": {"name": "Ingeniera"}},
                        "sueldo": 9999999,
                        "salud": "Isapre",
                        "direccion": "Secreta 99",
                        "banco": "Santander",
                    }
                ],
                "pagination": {"next": None},
            },
        )

    cli = BukClient("miempresa", "tok-test", transport=httpx.MockTransport(handler))
    res = cli.listar_empleados_activos()
    assert len(res) == 1
    emp = res[0]
    assert isinstance(emp, BukEmpleado)
    assert set(emp.__dataclass_fields__.keys()) == {"buk_id", "rut", "nombre", "cargo"}
    assert emp.buk_id == "42"
    assert emp.nombre == "Elena Díaz"
    assert emp.cargo == "Ingeniera"


# ============================================================================
# 2. 401/403 -> con_error + Alerta CREDENCIAL_EXPIRADA; Timeout y 502 -> sin 500
#    y máximo 2 reintentos
# ============================================================================
def test_buk_401_marca_con_error_crea_alerta_y_no_filtra_secreto(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])
    per, _ = _crear_periodo_con_doc(sesion_db, c_id)
    secreto_unico = "SUPER-SECRETO-BUK-NO-FILTRAR-XYZ"
    _conectar_buk(app_cliente, empresa_a, subdominio="acme", api_key=secreto_unico)

    llamadas = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        return httpx.Response(
            401,
            headers={"Content-Type": "application/json"},
            json={"error": "Unauthorized"},
        )

    set_buk_transport_factory(lambda: httpx.MockTransport(handler))

    r = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["modo"] == "error_credencial"
    assert body["error_code"] == "CREDENCIAL_EXPIRADA"
    assert secreto_unico not in r.text
    # 401 no se reintenta
    assert llamadas == 1

    sesion_db.expire_all()
    integ = sesion_db.scalar(
        select(Integracion).where(Integracion.company_id == cid, Integracion.tipo == "buk")
    )
    assert integ is not None
    assert integ.estado == "con_error"

    alerta = sesion_db.scalar(
        select(Alerta).where(
            Alerta.company_id == cid,
            Alerta.origen == "integracion",
            Alerta.plataforma == "buk",
        )
    )
    assert alerta is not None
    assert "CREDENCIAL_EXPIRADA" in alerta.titulo
    assert alerta.severidad == "alta"
    assert secreto_unico not in (alerta.titulo or "")
    assert secreto_unico not in (alerta.descripcion or "")


def test_buk_timeout_y_502_reintentos_tope_2_sin_500(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    c_id = uuid.UUID(contrato_a["id"])
    per, pdoc = _crear_periodo_con_doc(sesion_db, c_id)
    _conectar_buk(app_cliente, empresa_a, subdominio="acme", api_key="tok-retry-test")

    # Caso 1: Timeout -> 1 intento inicial + 2 reintentos = 3 llamadas, respuesta limpia sin 500
    calls_timeout = 0

    def handler_timeout(req: httpx.Request) -> httpx.Response:
        nonlocal calls_timeout
        calls_timeout += 1
        raise httpx.ReadTimeout("timeout simulado", request=req)

    set_buk_transport_factory(lambda: httpx.MockTransport(handler_timeout))
    r1 = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["ok"] is False
    assert r1.json()["modo"] == "manual_fallback"
    assert calls_timeout == 3

    # Caso 2: 502 Bad Gateway -> 1 intento inicial + 2 reintentos = 3 llamadas, sin 500
    calls_502 = 0

    def handler_502(_req: httpx.Request) -> httpx.Response:
        nonlocal calls_502
        calls_502 += 1
        return httpx.Response(502, headers={"Content-Type": "application/json"}, json={"err": "bad gw"})

    set_buk_transport_factory(lambda: httpx.MockTransport(handler_502))
    r2 = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["ok"] is False
    assert r2.json()["modo"] == "manual_fallback"
    assert calls_502 == 3

    # PeriodoDocumento sigue sin tocarse
    sesion_db.expire_all()
    assert sesion_db.get(PeriodoDocumento, pdoc.id).estado == "pendiente"


# ============================================================================
# 3. Anti-SSRF, ciclos de paginación, 3xx, >5 MiB y Content-Type no JSON
# ============================================================================
@pytest.mark.parametrize(
    "ip_maliciosa",
    [
        "169.254.169.254",
        "127.0.0.1",
        "100.64.0.1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "10.0.0.5",
        "192.168.1.1",
        "::1",
    ],
)
def test_anti_ssrf_rechaza_ips_no_publicas_en_backend(monkeypatch, ip_maliciosa):
    with pytest.raises(BukSsrfError):
        validar_ip_publica(ip_maliciosa)

    # Verificar que PinnedPublicIPBackend.connect_tcp rechaza ANTES de abrir socket TCP
    tcp_llamado = False

    def fake_super_connect(self, *args, **kwargs):
        nonlocal tcp_llamado
        tcp_llamado = True
        raise AssertionError("No debía abrir conexión TCP hacia IP bloqueada")

    monkeypatch.setattr("httpcore.SyncBackend.connect_tcp", fake_super_connect)
    family = socket.AF_INET6 if ":" in ip_maliciosa else socket.AF_INET
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(family, socket.SOCK_STREAM, 6, "", (ip_maliciosa, port))],
    )

    backend = PinnedPublicIPBackend()
    with pytest.raises(BukSsrfError):
        backend.connect_tcp("acme.buk.cl", 443)
    assert tcp_llamado is False

    # También rechaza puerto != 443
    with pytest.raises(BukSsrfError):
        backend.connect_tcp("acme.buk.cl", 80)


def test_anti_ssrf_rechaza_esquema_http_y_dominios_externos_sin_enviar_http():
    enviado = False

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal enviado
        enviado = True
        return httpx.Response(200, json={"data": []})

    for bad_sub in (
        "http://acme.buk.cl",
        "127.0.0.1",
        "169.254.169.254",
        "evil.com",
        "acme.evil.com",
        "user:pass@acme",
    ):
        with pytest.raises(BukSsrfError):
            validar_subdominio_buk(bad_sub)
        with pytest.raises(BukSsrfError):
            BukClient(bad_sub, "tok", transport=httpx.MockTransport(handler))

    for bad_cfg in (
        {"endpoint": "http://acme.buk.cl/api/v1/chile"},
        {"endpoint": "https://evil.com/api/v1/chile"},
        {"endpoint": "https://169.254.169.254/latest/meta-data"},
        {"endpoint": "https://user:pass@acme.buk.cl/api/v1/chile"},
        {"endpoint": "https://acme.buk.cl/api/v1/chile?foo=bar"},
    ):
        with pytest.raises(BukSsrfError):
            extraer_subdominio_buk(bad_cfg)

    assert enviado is False


def test_buk_paginacion_ciclo_redirect_tamano_y_content_type():
    # a) Ciclo en pagination.next detiene limpiamente
    calls_loop = 0

    def handler_loop(_req: httpx.Request) -> httpx.Response:
        nonlocal calls_loop
        calls_loop += 1
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={
                "data": [{"id": 1, "rut": rut_valido(30), "full_name": "Ana Loop", "cargo": "Dev"}],
                # Mismos parámetros en distinto orden -> normaliza igual -> ciclo detectado
                "pagination": {
                    "next": "https://acme.buk.cl/api/v1/chile/employees/active?page_size=100&page=1"
                },
            },
        )

    cli_loop = BukClient("acme", "tok", transport=httpx.MockTransport(handler_loop))
    res_loop = cli_loop.listar_empleados_activos()
    assert len(res_loop) == 1
    assert calls_loop == 1

    # b) pagination.next hacia dominio extranjero -> BukSsrfError sin llamar al dominio ajeno
    hosts_llamados: list[str] = []

    def handler_evil_next(req: httpx.Request) -> httpx.Response:
        hosts_llamados.append(req.url.host)
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={
                "data": [],
                "pagination": {"next": "https://evil.com/api/v1/chile/employees/active?page=2"},
            },
        )

    cli_evil = BukClient("acme", "tok", transport=httpx.MockTransport(handler_evil_next))
    with pytest.raises(BukSsrfError):
        cli_evil.listar_empleados_activos()
    assert hosts_llamados == ["acme.buk.cl"]

    # c) 3xx redirect bloqueado
    cli_3xx = BukClient(
        "acme",
        "tok",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(302, headers={"Location": "https://evil.com"})
        ),
    )
    with pytest.raises(BukSsrfError):
        cli_3xx.listar_empleados_activos()

    # d) Content-Type no JSON rechazado
    cli_html = BukClient(
        "acme",
        "tok",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, headers={"Content-Type": "text/html"}, text="<html></html>")
        ),
    )
    with pytest.raises(BukApiError) as exc_ct:
        cli_html.listar_empleados_activos()
    assert exc_ct.value.status == 415

    # e) Respuesta > 5 MiB rechazada con 413
    payload_grande = b" " * (5 * 1024 * 1024 + 64)
    cli_big = BukClient(
        "acme",
        "tok",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                content=payload_grande,
            )
        ),
    )
    with pytest.raises(BukApiError) as exc_big:
        cli_big.listar_empleados_activos()
    assert exc_big.value.status == 413


# ============================================================================
# 4. Ley 21.719 (ARCO+): trabajador anonimizado no reaparece ni se muta
# ============================================================================
def test_arco_trabajador_anonimizado_no_reaparece_en_buk_sync(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])
    per, _ = _crear_periodo_con_doc(sesion_db, c_id)
    _conectar_buk(app_cliente, empresa_a, subdominio="acme", api_key="tok-arco")

    rut_suprimido = rut_valido(40)
    rut_activo = rut_valido(41)

    r_alta = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={
            "contrato_id": str(c_id),
            "nombre": "Pedro Privacidad",
            "rut": rut_suprimido,
            "cargo": "Operador",
        },
    )
    assert r_alta.status_code == 201, r_alta.text
    sid_anon = uuid.UUID(r_alta.json()["id"])

    r_anon = app_cliente.post(
        f"{API}/personal/{sid_anon}/anonimizar",
        headers=empresa_a["headers"],
        json={"motivo": "Ejercicio derecho supresión Ley 21.719"},
    )
    assert r_anon.status_code == 200, r_anon.text

    # Confirmar que Actividad guardó rut_hmac
    ev_arco = sesion_db.scalar(
        select(Actividad).where(
            Actividad.company_id == cid,
            Actividad.modulo == "arco",
            Actividad.entidad_id == sid_anon,
        )
    )
    assert ev_arco is not None
    assert ev_arco.meta.get("derecho") == "anonimizar"
    assert isinstance(ev_arco.meta.get("rut_hmac"), str) and len(ev_arco.meta["rut_hmac"]) == 64

    s_antes = sesion_db.get(Sujeto, sid_anon)
    nombre_anon = s_antes.nombre
    rut_seud = s_antes.rut
    anon_at = s_antes.anonimizado_at

    # Buk intenta re-importar el mismo RUT suprimido (en formato distinto) + un activo nuevo
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={
                "data": [
                    {
                        "id": 201,
                        "rut": normalizar_rut_clave(rut_suprimido),
                        "full_name": "Pedro Privacidad Reaparecido",
                        "cargo": "Jefe",
                        "active": True,
                    },
                    {
                        "id": 202,
                        "rut": rut_activo,
                        "full_name": "Laura Vigente",
                        "cargo": "Analista",
                        "active": True,
                    },
                ],
                "pagination": {"next": None},
            },
        )

    set_buk_transport_factory(lambda: httpx.MockTransport(handler))
    r_sync = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r_sync.status_code == 200, r_sync.text
    body = r_sync.json()
    assert body["ok"] is True
    assert body["trabajadores_creados"] == 1
    assert body["trabajadores_omitidos_arco"] == 1

    sesion_db.expire_all()
    todos = list(
        sesion_db.scalars(
            select(Sujeto).where(Sujeto.company_id == cid, Sujeto.contrato_id == c_id)
        ).all()
    )
    assert len(todos) == 2
    assert not any(normalizar_rut_clave(s.rut) == normalizar_rut_clave(rut_suprimido) for s in todos)

    s_despues = sesion_db.get(Sujeto, sid_anon)
    assert s_despues.nombre == nombre_anon
    assert s_despues.rut == rut_seud
    assert s_despues.estado == "baja"
    assert s_despues.anonimizado_at == anon_at


# ============================================================================
# 5. Producción, RBAC (adc / visor) y Talana
# ============================================================================
def test_produccion_rbac_y_talana_fallback(
    app_cliente, empresa_a, contrato_a, sesion_db, monkeypatch
):
    c_id = uuid.UUID(contrato_a["id"])
    per, pdoc = _crear_periodo_con_doc(sesion_db, c_id)

    # En producción: simular_exito=true -> 403 SIMULACION_NO_PERMITIDA
    monkeypatch.setattr(settings, "app_env", "production")
    r_prod = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk?simular_exito=true",
        headers=empresa_a["headers"],
    )
    assert r_prod.status_code == 403, r_prod.text
    assert r_prod.json()["error"]["code"] == "SIMULACION_NO_PERMITIDA"

    # En desarrollo: simular_exito=true -> 200
    monkeypatch.setattr(settings, "app_env", "development")
    r_dev = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk?simular_exito=true",
        headers=empresa_a["headers"],
    )
    assert r_dev.status_code == 200, r_dev.text

    # Roles adc y visor -> 403 (adc: ROL_INSUFICIENTE en endpoint; visor: bloqueado en middleware y endpoint)
    u_adc = _crear_usuario_rol(
        app_cliente, empresa_a["company_id"], "adc", "adc.buk@empresa.cl"
    )
    u_visor = _crear_usuario_rol(
        app_cliente,
        empresa_a["company_id"],
        "visor",
        "visor.buk@empresa.cl",
        contrato_id=str(c_id),
    )
    r_adc = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-rrhh",
        headers=u_adc["headers"],
    )
    assert r_adc.status_code == 403, r_adc.text
    assert r_adc.json()["error"]["code"] == "ROL_INSUFICIENTE"

    r_visor = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-rrhh",
        headers=u_visor["headers"],
    )
    assert r_visor.status_code == 403, r_visor.text
    assert r_visor.json()["error"]["code"] in ("ROL_INSUFICIENTE", "SOLO_LECTURA")

    # Defensa en profundidad: el endpoint mismo también rechaza visor con 403 ROL_INSUFICIENTE
    from fastapi import HTTPException
    from app.routers.platform.periodos_laborales import sincronizar_buk_endpoint

    visor_obj = sesion_db.get(User, uuid.UUID(u_visor["user_id"]))
    with pytest.raises(HTTPException) as exc_visor:
        sincronizar_buk_endpoint(
            contrato_id=c_id,
            periodo_id=per.id,
            proveedor="buk",
            simular_exito=False,
            cid=uuid.UUID(empresa_a["company_id"]),
            db=sesion_db,
            user=visor_obj,
        )
    assert exc_visor.value.status_code == 403
    assert exc_visor.value.detail["code"] == "ROL_INSUFICIENTE"

    # Talana no simulado -> manual_fallback siempre, sin HTTP externo
    http_llamado = False

    def handler_no_debe_correr(_req: httpx.Request) -> httpx.Response:
        nonlocal http_llamado
        http_llamado = True
        return httpx.Response(200, json={"data": []})

    set_buk_transport_factory(lambda: httpx.MockTransport(handler_no_debe_correr))
    r_tal = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-rrhh?proveedor=talana&simular_exito=false",
        headers=empresa_a["headers"],
    )
    assert r_tal.status_code == 200, r_tal.text
    assert r_tal.json()["modo"] == "manual_fallback"
    assert r_tal.json()["proveedor"] == "talana"
    assert http_llamado is False


# ============================================================================
# 6. Aislamiento multi-tenant
# ============================================================================
def test_aislamiento_multitenant_secreto_y_sync_buk(
    app_cliente, empresa_a, empresa_b, contrato_a, contrato_b, sesion_db
):
    cid_a = uuid.UUID(empresa_a["company_id"])
    cid_b = uuid.UUID(empresa_b["company_id"])
    c_a_id = uuid.UUID(contrato_a["id"])
    c_b_id = uuid.UUID(contrato_b["id"])

    per_a, _ = _crear_periodo_con_doc(sesion_db, c_a_id, nombre="Oct A")
    per_b, _ = _crear_periodo_con_doc(sesion_db, c_b_id, nombre="Oct B")

    # Solo Empresa B conecta Buk
    _conectar_buk(app_cliente, empresa_b, subdominio="empresab", api_key="SECRET-TENANT-B-ONLY")

    tokens_enviados: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        tokens_enviados.append(req.headers.get("auth_token", ""))
        return httpx.Response(200, headers={"Content-Type": "application/json"}, json={"data": []})

    set_buk_transport_factory(lambda: httpx.MockTransport(handler))

    # 1. Tenant A en su propio contrato no ve el secreto de Tenant B -> manual_fallback
    r_a = app_cliente.post(
        f"{API}/contratos/{c_a_id}/periodos/{per_a.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r_a.status_code == 200, r_a.text
    assert r_a.json()["modo"] == "manual_fallback"
    assert tokens_enviados == []

    # 2. Tenant A intentando disparar sync sobre contrato/período de Tenant B -> 404
    r_cross = app_cliente.post(
        f"{API}/contratos/{c_b_id}/periodos/{per_b.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r_cross.status_code == 404
    assert tokens_enviados == []

    # 3. Defensa en profundidad: aunque credenciales_ref de A apuntara al ref de B,
    #    expected_cid bloquea la lectura en vault y jamás llama a Buk con token de B.
    integ_tamper = Integracion(
        company_id=cid_a,
        tipo="buk",
        estado="activa",
        credenciales_ref=ref_de_integracion(cid_b, "buk"),
        config={"subdominio": "empresab"},
    )
    sesion_db.add(integ_tamper)
    sesion_db.commit()

    r_tamper = app_cliente.post(
        f"{API}/contratos/{c_a_id}/periodos/{per_a.id}/sincronizar-buk",
        headers=empresa_a["headers"],
    )
    assert r_tamper.status_code == 200, r_tamper.text
    assert r_tamper.json()["ok"] is False
    assert r_tamper.json()["modo"] == "manual_fallback"
    assert tokens_enviados == []
    assert "SECRET-TENANT-B-ONLY" not in r_tamper.text


# ============================================================================
# 7. BukConector vía POST /integraciones/{id}/sync
# ============================================================================
def test_buk_conector_sync_endpoint_ok_401_y_produccion_sin_credenciales(
    app_cliente, empresa_a, contrato_a, sesion_db, monkeypatch
):
    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])
    _crear_periodo_con_doc(sesion_db, c_id, nombre="Noviembre 2026")
    rut_emp = rut_valido(18222333)
    token_buk = "buk-conector-secreto-xyz-777"

    integ = _conectar_buk(app_cliente, empresa_a, subdominio="acme", api_key=token_buk)
    iid = uuid.UUID(integ["id"])

    r_cfg = app_cliente.patch(
        f"{API}/integraciones/{iid}",
        headers=empresa_a["headers"],
        json={"config": {"subdominio": "acme", "contrato_id": str(c_id)}},
    )
    assert r_cfg.status_code == 200, r_cfg.text

    def handler_ok(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("auth_token") == token_buk
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            json={
                "data": [
                    {
                        "id": 901,
                        "rut": rut_emp,
                        "full_name": "Elena Conector",
                        "status": "activo",
                        "current_job": {"role": {"name": "Analista"}},
                    }
                ],
                "pagination": {"next": None},
            },
        )

    set_buk_transport_factory(lambda: httpx.MockTransport(handler_ok))
    r_ok = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
    assert r_ok.status_code in (200, 202), r_ok.text

    with worker_session(company_id=cid) as db:
        integ_db = db.get(Integracion, iid)
        assert integ_db.estado == "activa"
        log_ok = db.scalars(
            select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
        ).first()
        assert log_ok is not None and log_ok.status == "exito"
        assert log_ok.registros_procesados == 1
        suj = db.scalars(
            select(Sujeto).where(Sujeto.company_id == cid, Sujeto.tipo == "trabajador")
        ).all()
        assert any(s.nombre == "Elena Conector" and s.contrato_id == c_id for s in suj)

    # 401 -> con_error + Alerta CREDENCIAL_EXPIRADA, sin filtrar el token
    set_buk_transport_factory(
        lambda: httpx.MockTransport(lambda _req: httpx.Response(401, json={"error": "invalid"}))
    )
    r_401 = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
    assert r_401.status_code in (200, 202), r_401.text

    with worker_session(company_id=cid) as db:
        integ_db = db.get(Integracion, iid)
        assert integ_db.estado == "con_error"
        log_err = db.scalars(
            select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
        ).first()
        assert log_err is not None and log_err.status == "error"
        assert token_buk not in (log_err.mensaje or "")
        alertas = db.scalars(
            select(Alerta).where(Alerta.company_id == cid, Alerta.plataforma == "buk")
        ).all()
        assert any("CREDENCIAL_EXPIRADA" in a.titulo for a in alertas)
        assert all(token_buk not in (a.descripcion or "") for a in alertas)

    # En producción sin credenciales en bóveda -> fallo explícito con CREDENCIAL_EXPIRADA
    get_secret_writer().delete(ref_de_integracion(cid, "buk"))
    monkeypatch.setattr(settings, "app_env", "production")
    r_prod = app_cliente.post(f"{API}/integraciones/{iid}/sync", headers=empresa_a["headers"])
    assert r_prod.status_code in (200, 202), r_prod.text

    with pytest.raises(BukSsrfError):
        validar_ip_publica("64:ff9b::169.254.169.254")
    with pytest.raises(BukSsrfError):
        validar_ip_publica("64:ff9b::127.0.0.1")

    with worker_session(company_id=cid) as db:
        integ_db = db.get(Integracion, iid)
        assert integ_db.estado == "con_error"
        log_prod = db.scalars(
            select(SyncLog).where(SyncLog.integracion_id == iid).order_by(SyncLog.started_at.desc())
        ).first()
        assert log_prod is not None and log_prod.status == "error"
        assert "CREDENCIAL_EXPIRADA" in (log_prod.mensaje or "")

    # Clave desconocida en config de Buk -> 400 CONFIG_INVALIDA
    r_extra = app_cliente.patch(
        f"{API}/integraciones/{iid}",
        headers=empresa_a["headers"],
        json={"config": {"subdominio": "acme", "api_key": "no-permitido"}},
    )
    assert r_extra.status_code == 400, r_extra.text


def test_buk_respuesta_vacia_no_desactiva_trabajadores_y_staging_bloquea_simulacion(
    app_cliente, empresa_a, contrato_a, sesion_db, monkeypatch
):
    """Lista vacía de Buk nunca da de baja masivamente; staging bloquea simular_exito=true."""
    cid = uuid.UUID(empresa_a["company_id"])
    c_id = uuid.UUID(contrato_a["id"])

    # Crear trabajador activo
    r_emp = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": str(c_id), "nombre": "Ana Activa", "rut": rut_valido(711), "cargo": "Ingeniera"},
    )
    assert r_emp.status_code == 201, r_emp.text
    sid = uuid.UUID(r_emp.json()["id"])

    from app.services.platform.buk_sync import importar_trabajadores_buk_en_db

    with worker_session(company_id=cid) as db:
        res = importar_trabajadores_buk_en_db(
            db, cid, [], contrato_id=c_id, marcar_bajas=True
        )
        db.commit()
        assert res["bajas"] == 0
        assert db.get(Sujeto, sid).estado != "baja"

    # En staging, simular_exito=true -> 403 SIMULACION_NO_PERMITIDA
    per, _ = _crear_periodo_con_doc(sesion_db, c_id)
    monkeypatch.setattr(settings, "app_env", "staging")
    r_stg = app_cliente.post(
        f"{API}/contratos/{c_id}/periodos/{per.id}/sincronizar-buk?simular_exito=true",
        headers=empresa_a["headers"],
    )
    assert r_stg.status_code == 403, r_stg.text
    assert r_stg.json()["error"]["code"] == "SIMULACION_NO_PERMITIDA"
