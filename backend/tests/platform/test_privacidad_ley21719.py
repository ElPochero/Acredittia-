"""Controles Ley 21.719 (privacidad médica, auditoría visualizacion, RAG RBAC, purga RLS y ARCO+)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from app.models import (
    Actividad,
    ChatHistorial,
    DocumentoChunk,
    PeriodoDocumento,
    PeriodoLaboral,
)
from app.services.platform.tasks import purgar_chat_historial
from tests.conftest import API, crear_contract_admin, crear_contrato, rut_valido, subir_archivo


def test_reutilizacion_medica_y_cambio_titular_bloqueados(
    app_cliente, empresa_a, faenas
):
    f = faenas[0]
    c1 = crear_contrato(app_cliente, empresa_a, f["id"], nombre="Ct Medico 1")
    c2 = crear_contrato(app_cliente, empresa_a, f["id"], nombre="Ct Medico 2")
    ca2 = crear_contract_admin(app_cliente, empresa_a, c2["id"], email="ca2@empresa.cl")

    # Crear requisito médico explícito en c1 y c2 antes de dar de alta a los trabajadores
    for ct in (c1, c2):
        ex = app_cliente.post(
            f"{API}/contratos/{ct['id']}/requisitos",
            headers=empresa_a["headers"],
            json={"titulo": "Examen Preocupacional", "ambito": "personal", "obligatorio": True},
        )
        assert ex.status_code in (200, 201), ex.text

    rut1 = rut_valido(701)
    rut2 = rut_valido(702)
    t1 = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": c1["id"], "nombre": "Ana Med", "rut": rut1, "cargo": "Operador"},
    ).json()["id"]
    t2 = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": c2["id"], "nombre": "Ana Med", "rut": rut1, "cargo": "Operador"},
    ).json()["id"]
    t3 = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": c2["id"], "nombre": "Pedro Otro", "rut": rut2, "cargo": "Operador"},
    ).json()["id"]

    docs1 = app_cliente.get(f"{API}/personal/{t1}", headers=empresa_a["headers"]).json()["documentos"]
    docs2 = app_cliente.get(f"{API}/personal/{t2}", headers=empresa_a["headers"]).json()["documentos"]
    docs3 = app_cliente.get(f"{API}/personal/{t3}", headers=empresa_a["headers"]).json()["documentos"]

    ced1 = next(d for d in docs1 if "cédula" in d["titulo"].lower() or "cedula" in d["titulo"].lower())
    subir_archivo(app_cliente, empresa_a, ced1["id"], filename="ced.pdf")

    # contract_admin de c2 no puede reutilizar un documento de c1 al que no tiene acceso
    ced2 = next(d for d in docs2 if "cédula" in d["titulo"].lower() or "cedula" in d["titulo"].lower())
    r_cross_ct = app_cliente.post(
        f"{API}/documentos/{ced2['id']}/reutilizar",
        headers=ca2["headers"],
        json={"doc_origen_id": ced1["id"]},
    )
    assert r_cross_ct.status_code == 404

    # Tampoco company puede reutilizar documento de otro titular (RUT distinto)
    ced3 = next(d for d in docs3 if "cédula" in d["titulo"].lower() or "cedula" in d["titulo"].lower())
    r_diff_holder = app_cliente.post(
        f"{API}/documentos/{ced3['id']}/reutilizar",
        headers=empresa_a["headers"],
        json={"doc_origen_id": ced1["id"]},
    )
    assert r_diff_holder.status_code == 400
    assert r_diff_holder.json()["error"]["code"] == "TITULAR_NO_COINCIDE"

    # Examen médico explícito en c2: verificar bloqueo a contract_admin en DELETE y reutilización
    doc_med = next(d for d in docs2 if "preocupacional" in d["titulo"].lower())
    sub_med = subir_archivo(app_cliente, empresa_a, doc_med["id"], filename="examen.pdf")

    # No se puede reutilizar un examen médico sobre documento no médico ni por rol sin permiso salud
    r_reut_med_cross = app_cliente.post(
        f"{API}/documentos/{ced2['id']}/reutilizar",
        headers=ca2["headers"],
        json={"doc_origen_id": doc_med["id"]},
    )
    assert r_reut_med_cross.status_code == 403
    assert r_reut_med_cross.json()["error"]["code"] == "PRIVACIDAD_MEDICA"

    # DELETE con contract_admin debe devolver PRIVACIDAD_MEDICA con verbo "eliminar"
    r_del = app_cliente.delete(
        f"{API}/documentos/{doc_med['id']}/archivos/{sub_med['archivo']['id']}",
        headers=ca2["headers"],
    )
    assert r_del.status_code == 403
    assert r_del.json()["error"]["code"] == "PRIVACIDAD_MEDICA"
    assert "eliminar" in r_del.json()["error"]["message"]


def test_auditoria_visualizacion_descarga_y_export_zip(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    r_p = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": contrato_a["id"], "nombre": "Luis Salud", "rut": rut_valido(705), "cargo": "Operador"},
    )
    sid = r_p.json()["id"]
    app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/requisitos",
        headers=empresa_a["headers"],
        json={"titulo": "Examen Altura Física", "ambito": "personal", "obligatorio": True},
    )
    docs = app_cliente.get(f"{API}/personal/{sid}", headers=empresa_a["headers"]).json()["documentos"]
    doc_med = next(d for d in docs if "examen" in d["titulo"].lower())
    sub = subir_archivo(app_cliente, empresa_a, doc_med["id"], filename="med.pdf")

    r_dl = app_cliente.get(
        f"{API}/documentos/{doc_med['id']}/archivos/{sub['archivo']['id']}/download-url",
        headers=empresa_a["headers"],
    )
    assert r_dl.status_code == 200

    r_zip = app_cliente.get(
        f"{API}/exportar/zip?contrato_id={contrato_a['id']}",
        headers=empresa_a["headers"],
    )
    assert r_zip.status_code == 200

    eventos = sesion_db.query(Actividad).filter(
        Actividad.company_id == uuid.UUID(empresa_a["company_id"]),
        Actividad.tipo == "visualizacion",
    ).all()
    modulos = {e.modulo for e in eventos}
    assert "documentos" in modulos
    assert "exportar" in modulos


def test_rag_filtra_chunks_medicos_por_rol_en_consulta(
    app_cliente, empresa_a, contrato_a, sesion_db, monkeypatch
):
    import app.services.embeddings as embeddings

    vec = [0.0] * 768
    vec[0] = 1.0
    monkeypatch.setattr(embeddings, "embed_texts", lambda texts: [vec for _ in texts])

    # Obtener documento_id real para asociar chunk médico
    r_p = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={"contrato_id": contrato_a["id"], "nombre": "Carla Rag", "rut": rut_valido(709)},
    )
    sid = r_p.json()["id"]
    docs = app_cliente.get(f"{API}/personal/{sid}", headers=empresa_a["headers"]).json()["documentos"]
    doc_id = uuid.UUID(docs[0]["id"])

    sesion_db.add(
        DocumentoChunk(
            company_id=uuid.UUID(empresa_a["company_id"]),
            contrato_id=uuid.UUID(contrato_a["id"]),
            documento_id=doc_id,
            titulo="Examen Alcohol y Drogas",
            ambito="personal",
            texto="Informe médico preocupacional reservado",
            embedding=vec,
        )
    )
    sesion_db.commit()

    ca = crear_contract_admin(app_cliente, empresa_a, contrato_a["id"], email="ca_rag@empresa.cl")
    r_ca = app_cliente.get(
        f"{API}/ia/rag/buscar?q=examen&contrato_id={contrato_a['id']}",
        headers=ca["headers"],
    )
    assert r_ca.status_code == 200
    assert r_ca.json()["total"] == 0

    r_co = app_cliente.get(
        f"{API}/ia/rag/buscar?q=examen&contrato_id={contrato_a['id']}",
        headers=empresa_a["headers"],
    )
    assert r_co.status_code == 200
    assert r_co.json()["total"] == 1


def test_purgar_chat_historial_funciona_bajo_rls_y_arco_en_periodo_cerrado(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    cid = uuid.UUID(empresa_a["company_id"])
    uid = uuid.UUID(empresa_a["user_id"])

    # Chat antiguo > 3 meses debe purgarse incluso corriendo bajo RLS vía worker_session(is_admin=True)
    ch_viejo = ChatHistorial(
        company_id=cid,
        user_id=uid,
        contexto="general",
        mensaje_usuario="antiguo",
        respuesta_ia="resp",
        created_at=datetime.now(timezone.utc) - timedelta(days=120),
    )
    sesion_db.add(ch_viejo)
    sesion_db.commit()
    borrados = purgar_chat_historial(meses=3)
    assert borrados >= 1

    # Trabajador en período laboral cerrado: DELETE sigue 409, pero ARCO+ /portabilidad y /anonimizar funcionan
    r_p = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={
            "contrato_id": contrato_a["id"],
            "nombre": "Roberto Arco",
            "rut": rut_valido(715),
            "email": "roberto@empresa.cl",
            "telefono": "+56912345678",
        },
    )
    sid = r_p.json()["id"]
    p_cer = PeriodoLaboral(
        contrato_id=uuid.UUID(contrato_a["id"]),
        nombre="Mes Cerrado ARCO",
        tipo="mensual",
        fecha_inicio=date(2026, 1, 1),
        fecha_fin=date(2026, 1, 31),
        estado="cerrado",
        porcentaje_cumplimiento=100.0,
        nomina_snapshot={"vigentes": [{"id": sid, "nombre": "Roberto Arco"}]},
    )
    sesion_db.add(p_cer)
    sesion_db.flush()
    sesion_db.add(
        PeriodoDocumento(
            periodo_id=p_cer.id,
            sujeto_id=uuid.UUID(sid),
            ambito="trabajador",
            nombre="Liquidación Enero",
            estado="aprobado",
        )
    )
    sesion_db.commit()

    # Portabilidad ARCO+
    r_port = app_cliente.get(f"{API}/personal/{sid}/portabilidad", headers=empresa_a["headers"])
    assert r_port.status_code == 200, r_port.text
    assert r_port.json()["estandar"] == "Ley 21.719 Art. 9"
    assert r_port.json()["titular"]["nombre"] == "Roberto Arco"
    assert len(r_port.json()["periodos_laborales"]) == 1

    # Anonimización compatible con período cerrado
    r_anon = app_cliente.post(
        f"{API}/personal/{sid}/anonimizar",
        headers=empresa_a["headers"],
        json={"motivo": "Solicitud titular Ley 21.719 tras término"},
    )
    assert r_anon.status_code == 200, r_anon.text
    body_anon = r_anon.json()
    assert body_anon["estado"] == "baja"
    assert body_anon["rut_seudonimo"].startswith("9")

    det = app_cliente.get(f"{API}/personal/{sid}", headers=empresa_a["headers"]).json()
    assert det["nombre"].startswith("TRABAJADOR ANONIMIZADO")
    assert det["email"] is None
    assert det["telefono"] is None
    assert det["anonimizado_at"] is not None
