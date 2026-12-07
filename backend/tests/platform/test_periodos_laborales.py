"""Pruebas para el módulo de Certificación Laboral (Períodos Laborales)."""
from __future__ import annotations

import uuid
from datetime import date

from tests.conftest import API


def test_crud_periodos_laborales(app_cliente, empresa_a, contrato_a):
    headers = empresa_a["headers"]
    contrato_id = contrato_a["id"]

    # 1. Crear un periodo laboral
    payload = {
        "nombre": "Septiembre 2026",
        "tipo": "mensual",
        "fecha_inicio": "2026-09-01",
        "fecha_fin": "2026-09-30",
    }
    resp = app_cliente.post(
        f"{API}/contratos/{contrato_id}/periodos",
        json=payload,
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    datos = resp.json()
    periodo_id = datos["id"]
    assert datos["nombre"] == "Septiembre 2026"
    assert datos["estado"] == "abierto"

    # 2. Listar periodos
    resp = app_cliente.get(
        f"{API}/contratos/{contrato_id}/periodos",
        headers=headers,
    )
    assert resp.status_code == 200
    assert len(resp.json()["items"]) >= 1

    # 3. Obtener detalle
    resp = app_cliente.get(
        f"{API}/periodos/{periodo_id}",
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["id"] == periodo_id

    # 4. Patch periodo
    patch_payload = {
        "estado": "en_revision",
    }
    resp = app_cliente.patch(
        f"{API}/periodos/{periodo_id}",
        json=patch_payload,
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["estado"] == "en_revision"

    # 5. Delete periodo
    resp = app_cliente.delete(
        f"{API}/periodos/{periodo_id}",
        headers=headers,
    )
    assert resp.status_code == 204

    # 6. Verificar que fue borrado
    resp = app_cliente.get(
        f"{API}/periodos/{periodo_id}",
        headers=headers,
    )
    assert resp.status_code == 404


def test_marcar_visto_en_periodo_cerrado_retorna_409(app_cliente, empresa_a, contrato_a):
    """Un período cerrado rechaza marcar-visto con 409 PERIODO_CERRADO."""
    headers = empresa_a["headers"]
    contrato_id = contrato_a["id"]

    r_per = app_cliente.post(
        f"{API}/contratos/{contrato_id}/periodos",
        headers=headers,
        json={
            "nombre": "Octubre 2026",
            "mes_anio": "2026-10",
            "fecha_inicio": "2026-10-01",
            "fecha_fin": "2026-10-31",
        },
    )
    assert r_per.status_code in (200, 201), r_per.text
    periodo_id = r_per.json()["id"]

    r_mat = app_cliente.get(
        f"{API}/periodos/{periodo_id}/matriz",
        headers=headers,
    )
    assert r_mat.status_code == 200, r_mat.text
    docs_contrato = r_mat.json().get("documentos_contrato") or []
    assert docs_contrato, "Debe instanciar al menos un documento de contrato"
    doc_id = docs_contrato[0]["id"]

    r_cerrar = app_cliente.patch(
        f"{API}/periodos/{periodo_id}",
        headers=headers,
        json={"estado": "cerrado"},
    )
    assert r_cerrar.status_code == 409
    assert r_cerrar.json()["error"]["code"] == "USAR_ENDPOINT_CERRAR"

    import uuid
    from app.database import worker_session
    from app.models.platform import PeriodoLaboral

    with worker_session(company_id=uuid.UUID(empresa_a["company_id"])) as s:
        p_db = s.get(PeriodoLaboral, uuid.UUID(periodo_id))
        assert p_db is not None
        p_db.estado = "cerrado"
        s.commit()

    r_visto = app_cliente.post(
        f"{API}/periodos/{periodo_id}/documentos/{doc_id}/marcar-visto",
        headers=headers,
    )
    assert r_visto.status_code == 409, r_visto.text
    assert r_visto.json()["error"]["code"] == "PERIODO_CERRADO"
