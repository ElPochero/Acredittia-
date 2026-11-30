"""Tests para Cargos y Planillas Reutilizables de Contratos (Día 9, H-33, H-41, Puntos 16 y 17)."""
from __future__ import annotations

import uuid
from datetime import date
import pytest

from app.database import worker_session
from app.models import Cargo, Contrato, ContratoPlantillaOverride, ContratoRequisito, Documento, RequisitoTemplate
from tests.conftest import API, crear_contrato


def test_catalogo_cargos_base_solo_lectura(app_cliente, empresa_a):
    """Los cargos base de Acredittia (company_id IS NULL) no se pueden editar ni borrar por una empresa."""
    with worker_session(is_admin=True) as s:
        cargo_global = s.query(Cargo).filter(Cargo.company_id.is_(None)).first()
        if not cargo_global:
            cargo_global = Cargo(
                company_id=None,
                nombre=f"Conductor Minería Base {uuid.uuid4().hex[:6]}",
                nombre_normalizado=f"conductor mineria base {uuid.uuid4().hex[:6]}",
                categoria="conduccion",
                requiere_emsipor=True,
                activo=True
            )
            s.add(cargo_global)
            s.commit()
            cargo_id = str(cargo_global.id)
        else:
            cargo_id = str(cargo_global.id)

    # 1. Obtener lista de cargos
    r = app_cliente.get(f"{API}/cargos", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    encontrado = next((c for c in items if c["id"] == cargo_id), None)
    assert encontrado is not None
    assert encontrado["es_global"] is True

    # 2. Intentar editar el cargo base con el usuario empresa -> Debe rechazar con 403 CARGO_GLOBAL
    r_edit = app_cliente.patch(
        f"{API}/cargos/{cargo_id}",
        headers=empresa_a["headers"],
        json={"nombre": "Nombre Alterado"}
    )
    assert r_edit.status_code == 403
    assert r_edit.json().get("error", {}).get("code") == "CARGO_GLOBAL"

    # 3. Intentar borrar el cargo base con el usuario empresa -> 403
    r_del = app_cliente.delete(
        f"{API}/cargos/{cargo_id}",
        headers=empresa_a["headers"]
    )
    assert r_del.status_code == 403


def test_crear_y_editar_cargo_propio(app_cliente, empresa_a):
    """Una empresa puede crear su propio cargo, editarlo y alternar su estado activo."""
    nombre = f"Operador Especializado {uuid.uuid4().hex[:6]}"
    r_crear = app_cliente.post(
        f"{API}/cargos",
        headers=empresa_a["headers"],
        json={
            "nombre": nombre,
            "categoria": "operacion",
            "requiere_emsipor": True,
            "requisitos": []
        }
    )
    assert r_crear.status_code == 201, r_crear.text
    cargo = r_crear.json()
    assert cargo["nombre"] == nombre
    assert cargo["categoria"] == "operacion"
    assert cargo["requiere_emsipor"] is True
    assert cargo["es_global"] is False

    # Editar el cargo propio
    nuevo_nombre = f"{nombre} Modificado"
    r_patch = app_cliente.patch(
        f"{API}/cargos/{cargo['id']}",
        headers=empresa_a["headers"],
        json={"nombre": nuevo_nombre, "categoria": "mantencion"}
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["nombre"] == nuevo_nombre
    assert r_patch.json()["categoria"] == "mantencion"


def test_instanciar_contrato_desde_planilla(app_cliente, empresa_a, faena_pelambres):
    """Crear un contrato indicando plantilla_contrato_id clona overrides y custom requisitos y crea docs."""
    # 1. Crear contrato fuente (que servirá de planilla)
    c_fuente = crear_contrato(app_cliente, empresa_a, faena_pelambres["id"],
                              nombre="Contrato Matriz Planilla", codigo=f"MATRIZ-{uuid.uuid4().hex[:4]}")
    cid_fuente = c_fuente["id"]

    # Añadir un requisito custom al contrato fuente
    r_req = app_cliente.post(
        f"{API}/contratos/{cid_fuente}/requisitos",
        headers=empresa_a["headers"],
        json={
            "ambito": "empresa",
            "titulo": "Certificado Especial de Faena",
            "obligatorio": True,
            "vinculo_tipo": "otro"
        }
    )
    assert r_req.status_code == 201, r_req.text

    # 2. Consultar plantillas disponibles
    r_plantillas = app_cliente.get(
        f"{API}/contratos/plantillas-disponibles",
        headers=empresa_a["headers"]
    )
    assert r_plantillas.status_code == 200
    items_p = r_plantillas.json()["items"]
    encontrado = next((p for p in items_p if p["id"] == cid_fuente), None)
    assert encontrado is not None
    assert encontrado["total_requisitos"] > 0

    # 3. Consultar resumen de la planilla
    r_resumen = app_cliente.get(
        f"{API}/contratos/{cid_fuente}/plantilla-resumen",
        headers=empresa_a["headers"]
    )
    assert r_resumen.status_code == 200
    res_json = r_resumen.json()
    assert "requisitos_por_ambito" in res_json

    # 4. Crear nuevo contrato desde la planilla
    codigo_nuevo = f"CLON-{uuid.uuid4().hex[:4]}"
    r_clon = app_cliente.post(
        f"{API}/contratos",
        headers=empresa_a["headers"],
        json={
            "nombre": "Contrato Derivado de Planilla",
            "codigo": codigo_nuevo,
            "faena_id": faena_pelambres["id"],
            "plantilla_contrato_id": cid_fuente
        }
    )
    assert r_clon.status_code == 201, r_clon.text
    clon = r_clon.json()
    cid_clon = clon["id"]
    assert clon["documentos_creados"] > 0

    # 5. Verificar que el clon heredó el requisito custom vía API
    r_reqs_clon = app_cliente.get(
        f"{API}/contratos/{cid_clon}/requisitos?page_size=100",
        headers=empresa_a["headers"]
    )
    assert r_reqs_clon.status_code == 200
    titulos = [item["titulo"] for item in r_reqs_clon.json()["items"]]
    assert "Certificado Especial de Faena" in titulos


def test_crear_plantilla_reutilizable_y_instanciar_contrato(app_cliente, empresa_a, faena_pelambres):
    """[Fase 5 - Tarea 5.2] Crear una plantilla personalizada con requisitos por ámbito,
    previsualizar su resumen, instanciar un contrato desde ella y luego eliminarla."""
    r_t = app_cliente.get(f"{API}/requisitos/templates?page_size=100", headers=empresa_a["headers"])
    assert r_t.status_code == 200, r_t.text
    templates = r_t.json()["items"]
    emp_ids = [t["template_id"] for t in templates if t["ambito"] == "empresa"][:2]
    per_ids = [t["template_id"] for t in templates if t["ambito"] == "personal"][:2]
    eq_ids = [t["template_id"] for t in templates if t["ambito"] == "equipo"][:1]
    assert emp_ids and per_ids

    # 1. Crear plantilla personalizada
    nombre_pl = f"Plantilla Minera {uuid.uuid4().hex[:6]}"
    r_cre = app_cliente.post(
        f"{API}/contratos/plantillas",
        headers=empresa_a["headers"],
        json={
            "nombre": nombre_pl,
            "descripcion": "Configuración estándar de prueba",
            "faena_id": faena_pelambres["id"],
            "requisitos_por_ambito": {
                "empresa": emp_ids,
                "personal": per_ids,
                "equipo": eq_ids,
            },
        },
    )
    assert r_cre.status_code == 201, r_cre.text
    pl = r_cre.json()
    assert pl["es_plantilla_custom"] is True
    assert pl["total_requisitos"] == len(emp_ids) + len(per_ids) + len(eq_ids)
    pl_id = pl["id"]

    # 2. Aparece en plantillas-disponibles
    r_disp = app_cliente.get(f"{API}/contratos/plantillas-disponibles", headers=empresa_a["headers"])
    assert r_disp.status_code == 200
    assert any(item["id"] == pl_id and item["es_plantilla_custom"] is True for item in r_disp.json()["items"])

    # 3. Resumen devuelve el desglose exacto
    r_res = app_cliente.get(f"{API}/contratos/{pl_id}/plantilla-resumen", headers=empresa_a["headers"])
    assert r_res.status_code == 200, r_res.text
    res = r_res.json()
    assert res["origen"] == "plantilla"
    assert len(res["requisitos_por_ambito"]["empresa"]) == len(emp_ids)
    assert len(res["requisitos_por_ambito"]["personal"]) == len(per_ids)

    # 4. Instanciar un contrato usando la plantilla personalizada
    r_ct = app_cliente.post(
        f"{API}/contratos",
        headers=empresa_a["headers"],
        json={
            "nombre": "Contrato Desde Plantilla Custom",
            "codigo": f"PLC-{uuid.uuid4().hex[:5]}",
            "faena_id": faena_pelambres["id"],
            "plantilla_contrato_id": pl_id,
        },
    )
    assert r_ct.status_code == 201, r_ct.text
    assert r_ct.json()["documentos_creados"] == len(emp_ids)

    # 5. Eliminar la plantilla personalizada
    r_del = app_cliente.delete(f"{API}/contratos/plantillas/{pl_id}", headers=empresa_a["headers"])
    assert r_del.status_code == 200, r_del.text
    assert r_del.json()["ok"] is True

