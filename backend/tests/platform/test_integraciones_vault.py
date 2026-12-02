"""Pruebas de T1 — Bóveda de integraciones (`SecretWriter.read`, router y RBAC)."""
from __future__ import annotations

import logging
import uuid

import pytest
import sqlalchemy as sa

from app.services.platform import integraciones as svc_integ
from tests.conftest import API, crear_contract_admin


def _dump_db_texto(motor_admin) -> str:
    """Serializa todas las filas de tablas de negocio para verificar ausencia de secretos."""
    partes: list[str] = []
    with motor_admin.connect() as conn:
        tablas = (
            conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public' AND table_type='BASE TABLE'"
                )
            )
            .scalars()
            .all()
        )
        for tabla in sorted(tablas):
            filas = conn.execute(sa.text(f'SELECT * FROM "{tabla}"')).mappings().all()
            for fila in filas:
                partes.append(f"{tabla}:{dict(fila)}")
    return "\n".join(partes)


def test_post_buk_escribe_vault_normaliza_y_no_deja_secreto_en_bd_ni_logs(
    app_cliente, empresa_a, motor_admin, caplog
):
    secreto_buk = "buk-super-secret-token-T1-998877"
    with caplog.at_level(logging.DEBUG):
        r = app_cliente.post(
            f"{API}/integraciones",
            headers=empresa_a["headers"],
            json={
                "tipo": "buk",
                "config": {
                    "endpoint": "https://MiEmpresa.buk.cl/api/v1/chile",
                    "frecuencia": "diaria",
                    "_interno_malicioso": "no-guardar",
                },
                "credenciales": {"auth_token": secreto_buk},
            },
        )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["credenciales_pendientes"] is False
    assert body["credenciales_configuradas"] is True
    assert "azure" not in (body.get("nota") or "").lower()
    assert body["config"].get("subdominio") == "miempresa"
    assert "_interno_malicioso" not in body["config"]
    assert secreto_buk not in r.text

    # Verifica que el secreto quedó en el vault con _meta y api_key normalizado
    writer = svc_integ.get_secret_writer()
    leido = writer.read(
        body["credenciales_ref"],
        expected_cid=empresa_a["company_id"],
        expected_tipo="buk",
    )
    assert leido == {
        "_meta": {"company_id": empresa_a["company_id"], "tipo": "buk"},
        "api_key": secreto_buk,
    }

    # Verifica que ningún secreto quedó en PostgreSQL ni en logs
    assert secreto_buk not in _dump_db_texto(motor_admin)
    assert secreto_buk not in caplog.text


def test_post_whatsapp_escribe_vault_y_valida_config(app_cliente, empresa_a, motor_admin, caplog):
    secreto_wa = "EAAG-whatsapp-secret-T1-445566"
    with caplog.at_level(logging.DEBUG):
        r = app_cliente.post(
            f"{API}/integraciones",
            headers=empresa_a["headers"],
            json={
                "tipo": "whatsapp",
                "config": {
                    "phone_number_id": "123456789012345",
                    "waba_id": "987654321098765",
                    "template_alerta": "",
                    "destinatarios": ["+56912345678"],
                },
                "credenciales": {"access_token": secreto_wa},
            },
        )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["credenciales_pendientes"] is False
    assert body["config"]["template_alerta"] is None
    assert body["config"]["template_lang"] == "es_CL"
    assert body["config"]["template_params"] == ["empresa", "evento", "resumen"]
    assert secreto_wa not in r.text

    leido = svc_integ.get_secret_writer().read(
        body["credenciales_ref"],
        expected_cid=empresa_a["company_id"],
        expected_tipo="whatsapp",
    )
    assert leido == {
        "_meta": {"company_id": empresa_a["company_id"], "tipo": "whatsapp"},
        "access_token": secreto_wa,
    }
    assert secreto_wa not in _dump_db_texto(motor_admin)
    assert secreto_wa not in caplog.text


@pytest.mark.parametrize(
    "payload",
    [
        {"tipo": "buk", "config": {"endpoint": "http://miempresa.buk.cl/api/v1/chile"}},
        {"tipo": "buk", "config": {"endpoint": "https://evil.com/api/v1/chile?x=1"}},
        {"tipo": "buk", "config": {"subdominio": "INVALIDO_SUB"}},
        {"tipo": "buk", "config": {"subdominio": "miempresa"}, "credenciales": {"otro": "x"}},
        {"tipo": "whatsapp", "config": {"phone_number_id": "123"}},
        {"tipo": "whatsapp", "config": {"waba_id": "abc12345"}},
        {"tipo": "whatsapp", "config": {"template_alerta": "Plantilla Invalida"}},
        {"tipo": "whatsapp", "config": {"template_params": ["empresa", "rut"]}},
        {"tipo": "whatsapp", "config": {"destinatarios": ["56912345678"]}},
        {"tipo": "whatsapp", "config": {"phone_number_id": "1234567"}, "credenciales": {"api_key": "mal"}},
    ],
)
def test_validacion_config_y_credenciales_por_tipo(app_cliente, empresa_a, payload):
    r = app_cliente.post(f"{API}/integraciones", headers=empresa_a["headers"], json=payload)
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "CONFIG_INVALIDA"


def test_post_fallo_vault_devuelve_503_y_no_crea_fila(app_cliente, empresa_a, monkeypatch):
    writer = svc_integ.get_secret_writer()
    monkeypatch.setattr(writer, "write", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("vault down")))

    r = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "buk",
            "config": {"subdominio": "miempresa"},
            "credenciales": {"api_key": "secreto-no-persistir"},
        },
    )
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "VAULT_NO_DISPONIBLE"

    r_list = app_cliente.get(f"{API}/integraciones", headers=empresa_a["headers"])
    assert r_list.status_code == 200
    assert r_list.json()["items"] == []


def test_post_duplicado_no_pisa_secreto_vivo(app_cliente, empresa_a):
    r1 = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "buk",
            "config": {"subdominio": "alfa"},
            "credenciales": {"api_key": "secreto-original-vivo"},
        },
    )
    assert r1.status_code == 201, r1.text
    ref = r1.json()["credenciales_ref"]

    r2 = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "buk",
            "config": {"subdominio": "alfa"},
            "credenciales": {"api_key": "secreto-intruso"},
        },
    )
    assert r2.status_code == 409, r2.text
    assert r2.json()["error"]["code"] == "INTEGRACION_DUPLICADA"

    leido = svc_integ.get_secret_writer().read(ref)
    assert leido["api_key"] == "secreto-original-vivo"


def test_patch_estado_y_credenciales_juntos_y_rollback_si_falla_vault(
    app_cliente, empresa_a, motor_admin, monkeypatch
):
    r_crear = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={"tipo": "buk", "config": {"subdominio": "alfa"}},
    )
    assert r_crear.status_code == 201, r_crear.text
    integ_id = r_crear.json()["id"]
    ref = r_crear.json()["credenciales_ref"]

    # Dejar credenciales_ref NULL en BD para probar que PATCH procesa credenciales ANTES de validar estado=='activa'
    with motor_admin.begin() as conn:
        conn.execute(
            sa.text("UPDATE integraciones SET credenciales_ref = NULL WHERE id = :id"),
            {"id": uuid.UUID(integ_id)},
        )

    r_patch = app_cliente.patch(
        f"{API}/integraciones/{integ_id}",
        headers=empresa_a["headers"],
        json={"estado": "activa", "credenciales": {"api_key": "rotado-1"}},
    )
    assert r_patch.status_code == 200, r_patch.text
    body = r_patch.json()
    assert body["estado"] == "activa"
    assert body["credenciales_pendientes"] is False
    assert body["credenciales_ref"] == ref
    assert svc_integ.get_secret_writer().read(ref)["api_key"] == "rotado-1"

    # Fallo de vault en PATCH -> 503 y rollback sin cambiar estado ni config ni secreto
    writer = svc_integ.get_secret_writer()
    monkeypatch.setattr(writer, "write", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("vault timeout")))
    r_fail = app_cliente.patch(
        f"{API}/integraciones/{integ_id}",
        headers=empresa_a["headers"],
        json={
            "estado": "desconectada",
            "config": {"subdominio": "cambiado"},
            "credenciales": {"api_key": "rotado-2"},
        },
    )
    assert r_fail.status_code == 503, r_fail.text
    assert r_fail.json()["error"]["code"] == "VAULT_NO_DISPONIBLE"

    monkeypatch.undo()
    r_list = app_cliente.get(f"{API}/integraciones", headers=empresa_a["headers"])
    item = r_list.json()["items"][0]
    assert item["estado"] == "activa"
    assert item["config"]["subdominio"] == "alfa"
    assert svc_integ.get_secret_writer().read(ref)["api_key"] == "rotado-1"

    # PATCH con credenciales vacías -> 400 CREDENCIALES_VACIAS
    r_vacio = app_cliente.patch(
        f"{API}/integraciones/{integ_id}",
        headers=empresa_a["headers"],
        json={"credenciales": {}},
    )
    assert r_vacio.status_code == 400
    assert r_vacio.json()["error"]["code"] == "CREDENCIALES_VACIAS"


def test_delete_borra_secreto_y_tolera_fallo_del_vault(app_cliente, empresa_a, monkeypatch):
    r1 = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "buk",
            "config": {"subdominio": "alfa"},
            "credenciales": {"api_key": "sec-1"},
        },
    )
    assert r1.status_code == 201
    id1, ref1 = r1.json()["id"], r1.json()["credenciales_ref"]

    r_del1 = app_cliente.delete(f"{API}/integraciones/{id1}", headers=empresa_a["headers"])
    assert r_del1.status_code == 200, r_del1.text
    assert r_del1.json()["secreto_pendiente_de_borrado"] is False
    assert svc_integ.get_secret_writer().read(ref1) is None

    # Reconectar y simular fallo en delete del vault -> desconexión procede con flag True
    r2 = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "buk",
            "config": {"subdominio": "alfa"},
            "credenciales": {"api_key": "sec-2"},
        },
    )
    assert r2.status_code == 201
    id2 = r2.json()["id"]

    writer = svc_integ.get_secret_writer()
    monkeypatch.setattr(writer, "delete", lambda ref: False)
    r_del2 = app_cliente.delete(f"{API}/integraciones/{id2}", headers=empresa_a["headers"])
    assert r_del2.status_code == 200, r_del2.text
    assert r_del2.json()["secreto_pendiente_de_borrado"] is True
    assert app_cliente.get(f"{API}/integraciones", headers=empresa_a["headers"]).json()["items"] == []


def test_whatsapp_identificadores_unicos_entre_empresas(app_cliente, empresa_a, empresa_b):
    r_a = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={
            "tipo": "whatsapp",
            "config": {"phone_number_id": "111222333444555", "waba_id": "999888777666555"},
            "credenciales": {"access_token": "tok-a"},
        },
    )
    assert r_a.status_code == 201, r_a.text
    id_a = r_a.json()["id"]

    # Empresa B no puede tomar ni phone_number_id ni waba_id de Empresa A en POST
    r_b_phone = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_b["headers"],
        json={
            "tipo": "whatsapp",
            "config": {"phone_number_id": "111222333444555", "waba_id": "555555555555555"},
            "credenciales": {"access_token": "tok-b"},
        },
    )
    assert r_b_phone.status_code == 409, r_b_phone.text
    assert r_b_phone.json()["error"]["code"] == "IDENTIFICADOR_WA_EN_USO"

    r_b_waba = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_b["headers"],
        json={
            "tipo": "whatsapp",
            "config": {"phone_number_id": "444444444444444", "waba_id": "999888777666555"},
            "credenciales": {"access_token": "tok-b"},
        },
    )
    assert r_b_waba.status_code == 409, r_b_waba.text
    assert r_b_waba.json()["error"]["code"] == "IDENTIFICADOR_WA_EN_USO"

    # Empresa B crea con identificadores propios y luego intenta robar vía PATCH -> 409
    r_b_ok = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_b["headers"],
        json={
            "tipo": "whatsapp",
            "config": {"phone_number_id": "444444444444444", "waba_id": "555555555555555"},
            "credenciales": {"access_token": "tok-b"},
        },
    )
    assert r_b_ok.status_code == 201
    id_b = r_b_ok.json()["id"]

    r_b_patch = app_cliente.patch(
        f"{API}/integraciones/{id_b}",
        headers=empresa_b["headers"],
        json={"config": {"phone_number_id": "111222333444555"}},
    )
    assert r_b_patch.status_code == 409
    assert r_b_patch.json()["error"]["code"] == "IDENTIFICADOR_WA_EN_USO"

    # Empresa A puede editar su propia integración manteniendo sus IDs
    r_a_patch = app_cliente.patch(
        f"{API}/integraciones/{id_a}",
        headers=empresa_a["headers"],
        json={"config": {"phone_number_id": "111222333444555", "template_alerta": "alerta_v1"}},
    )
    assert r_a_patch.status_code == 200, r_a_patch.text

    # Tras eliminar Empresa A, Empresa B sí puede tomar el identificador
    assert app_cliente.delete(f"{API}/integraciones/{id_a}", headers=empresa_a["headers"]).status_code == 200
    r_b_reclaim = app_cliente.patch(
        f"{API}/integraciones/{id_b}",
        headers=empresa_b["headers"],
        json={"config": {"phone_number_id": "111222333444555"}},
    )
    assert r_b_reclaim.status_code == 200, r_b_reclaim.text


@pytest.mark.parametrize("rol", ["contract_admin", "visor", "adc", "rrhh"])
def test_roles_restringidos_reciben_403_en_integraciones(
    app_cliente, empresa_a, contrato_a, rol
):
    r_admin_integ = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={"tipo": "workmate", "config": {"frecuencia": "daily"}},
    )
    assert r_admin_integ.status_code == 201
    integ_id = r_admin_integ.json()["id"]

    usuario = crear_contract_admin(
        app_cliente,
        empresa_a,
        contrato_a["id"],
        email=f"{rol}@empresa.cl",
        role=rol,
        nombre=f"Usuario {rol}",
    )
    h = usuario["headers"]

    for method, url, kw in [
        ("get", f"{API}/integraciones", {}),
        ("get", f"{API}/integraciones/logs", {}),
        ("get", f"{API}/integraciones/{integ_id}/logs", {}),
        ("post", f"{API}/integraciones", {"json": {"tipo": "siga", "config": {}}}),
        ("patch", f"{API}/integraciones/{integ_id}", {"json": {"estado": "activa"}}),
        ("post", f"{API}/integraciones/{integ_id}/sync", {"json": {}}),
        ("delete", f"{API}/integraciones/{integ_id}", {}),
    ]:
        r = getattr(app_cliente, method)(url, headers=h, **kw)
        assert r.status_code == 403, f"rol={rol} {method} {url} -> {r.status_code}: {r.text}"


def test_credenciales_configuradas_refleja_estado_real_en_get(app_cliente, empresa_a):
    """POST sin credenciales marca credenciales_configuradas=False en GET hasta cargar secreto."""
    r = app_cliente.post(
        f"{API}/integraciones",
        headers=empresa_a["headers"],
        json={"tipo": "buk", "config": {"subdominio": "demo-sin-key"}},
    )
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    assert r.json()["credenciales_configuradas"] is False
    assert r.json()["credenciales_pendientes"] is True

    r_list = app_cliente.get(f"{API}/integraciones", headers=empresa_a["headers"])
    assert r_list.status_code == 200
    item = next(i for i in r_list.json()["items"] if i["id"] == iid)
    assert item["credenciales_configuradas"] is False
    assert item["credenciales_pendientes"] is True

    r_rot = app_cliente.patch(
        f"{API}/integraciones/{iid}",
        headers=empresa_a["headers"],
        json={"credenciales": {"api_key": "buk-real-key-123"}},
    )
    assert r_rot.status_code == 200, r_rot.text
    assert r_rot.json()["credenciales_configuradas"] is True
    assert r_rot.json()["credenciales_pendientes"] is False
