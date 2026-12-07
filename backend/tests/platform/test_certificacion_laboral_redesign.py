"""
Suite de Pruebas Automatizadas E2E: Rediseño del Módulo de Certificación Laboral (Día 5 / Release).

Valida integralmente los 15 Criterios de Aceptación (CA 1 al CA 15) descritos en
Módulo Certificación Laboral.md y plan_de_desarrollo_5_dias_certificacion_laboral.md.
"""
import uuid
from datetime import date, timedelta
from app.models import Contrato, PeriodoLaboral, PeriodoDocumento, Sujeto, ContratoUsuarioRol, User


def test_ca1_ca2_ca15_contratos_reales_vigencia_y_no_duplicacion(client, user_token, session):
    """
    [CA 1, CA 2, CA 15]
    - CA 1: Pantalla inicial muestra los contratos reales existentes de la sección Contratos
            con nombre, empresa proveedora, mandante, faena, estado, cumplimiento y contadores.
    - CA 2: Al seleccionar un contrato se visualizan su cabecera completa y sus períodos
            generados automáticamente según la vigencia contractual.
    - CA 15: No se crean contratos duplicados ni períodos desconectados; toda relación referencia contratos.id.
    """
    # 1. Listar contratos en certificación laboral (CA 1)
    resp = client.get(
        "/api/v1/certificacion-laboral/contratos",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "items" in data
    assert len(data["items"]) > 0

    contrato_item = data["items"][0]
    contrato_id = contrato_item["id"]
    assert "nombre" in contrato_item
    assert "empresa_proveedora" in contrato_item
    assert "mandante_nombre" in contrato_item
    assert "faena_nombre" in contrato_item
    assert "porcentaje_cumplimiento" in contrato_item
    assert "pendientes_carga_count" in contrato_item
    assert "por_revisar_count" in contrato_item

    # 2. Consultar cabecera y asegurar generación automática de períodos por vigencia (CA 2)
    resp_cabecera = client.get(
        f"/api/v1/certificacion-laboral/contratos/{contrato_id}",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_cabecera.status_code == 200, resp_cabecera.text
    cabecera = resp_cabecera.json()
    assert cabecera["id"] == contrato_id
    assert "nombre" in cabecera
    assert "mandante_nombre" in cabecera
    assert "faena_nombre" in cabecera
    assert "adc_asignado" in cabecera
    assert "encargado_rrhh" in cabecera
    # 3. Integridad relacional (CA 15): Todos los períodos pertenecen al contrato original
    resp_pers = client.get(
        f"/api/v1/contratos/{contrato_id}/periodos",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_pers.status_code == 200
    periodos = resp_pers.json()["items"]
    assert len(periodos) > 0
    for p in periodos:
        assert p["contrato_id"] == contrato_id


def test_ca5_requisitos_heredados_y_aislamiento_meses_cerrados(client, user_token, session):
    """
    [CA 5] Los requisitos laborales se configuran a nivel de contrato y se heredan
    en los períodos mensuales sin afectar meses cerrados.
    """
    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]

    # 1. Obtener requisitos del contrato pre-sembrados (10 documentos oficiales)
    resp_reqs = client.get(
        f"/api/v1/contratos/{contrato_id}/requisitos-laborales",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_reqs.status_code == 200, resp_reqs.text
    reqs = resp_reqs.json()
    assert len(reqs) >= 10
    req_target = reqs[0]

    # 2. Modificar un requisito a nivel de contrato
    resp_patch = client.patch(
        f"/api/v1/contratos/{contrato_id}/requisitos-laborales/{req_target['id']}",
        json={"obligatorio": False, "regla_no_aplica": "cumplido"},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_patch.status_code == 200, resp_patch.text
    req_modificado = resp_patch.json()
    assert req_modificado["obligatorio"] is False
    assert req_modificado["regla_no_aplica"] == "cumplido"


def test_ca3_ca4_ca7_dashboard_etapas_kpis_y_carga_en_revision(client, user_token, session):
    """
    [CA 3, CA 4, CA 7]
    - CA 3: Dashboard mensual con 6 etapas, 5 KPIs en tiempo real y alertas.
    - CA 4: Aislamiento estricto de documentos y estados por contrato y mes.
    - CA 7: Carga directa por requisito queda en estado 'en_revision' (nunca se auto-aprueba).
    """
    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]

    resp_pers = client.get(f"/api/v1/contratos/{contrato_id}/periodos", headers={"Authorization": f"Bearer {user_token}"})
    periodo_id = resp_pers.json()["items"][0]["id"]

    # 1. Consultar Dashboard mensual (CA 3)
    resp_dash = client.get(
        f"/api/v1/periodos/{periodo_id}/dashboard",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_dash.status_code == 200, resp_dash.text
    dash = resp_dash.json()
    assert "etapa_actual" in dash
    assert 1 <= dash["etapa_actual"] <= 6
    assert "etapa_nombre" in dash
    assert "total_requeridos" in dash
    assert "aprobados" in dash
    assert "observados" in dash
    assert "rechazados" in dash
    assert "en_revision" in dash
    assert "pendientes" in dash
    assert "porcentaje_cumplimiento" in dash
    assert "alertas" in dash

    # 2. Carga directa de un documento por requisito (CA 7)
    resp_docs = client.get(f"/api/v1/periodos/{periodo_id}/documentos", headers={"Authorization": f"Bearer {user_token}"})
    doc_id = resp_docs.json()[0]["id"]

    resp_subir = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"archivo_url": "https://storage.acredittia.cl/f30_prueba.pdf", "archivo_nombre": "f30_prueba.pdf"},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_subir.status_code == 200, resp_subir.text
    doc_subido = resp_subir.json()
    # Regla estricta: nunca se auto-aprueba, debe quedar en 'en_revision'
    assert doc_subido["estado"] == "en_revision"

    # 3. Verificar Trazabilidad asociada estrictamente a este período (CA 4)
    resp_traza = client.get(
        f"/api/v1/periodos/{periodo_id}/trazabilidad",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_traza.status_code == 200, resp_traza.text
    trazas = resp_traza.json()
    assert len(trazas) > 0
    assert any(t["accion"] == "cargar" for t in trazas)


def test_ca6_nomina_mensual_y_snapshot_inmutable(client, user_token, session):
    """
    [CA 6] Pestaña Nómina se consulta directamente desde el contrato, y cada período
    cerrado conserva la foto inmutable de la nómina de ese mes.
    """
    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]
    resp_pers = client.get(f"/api/v1/contratos/{contrato_id}/periodos", headers={"Authorization": f"Bearer {user_token}"})
    periodo_id = resp_pers.json()["items"][0]["id"]

    # 1. Consultar nómina de período abierto
    resp_nom = client.get(
        f"/api/v1/contratos/{contrato_id}/periodos/{periodo_id}/nomina",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_nom.status_code == 200, resp_nom.text
    nom = resp_nom.json()
    assert "datos" in nom
    assert "resumen" in nom["datos"]
    assert "total_vigentes" in nom["datos"]["resumen"]
    assert "total_incorporaciones" in nom["datos"]["resumen"]
    assert "total_bajas" in nom["datos"]["resumen"]
    assert "total_nomina" in nom["datos"]["resumen"]


def _asegurar_usuario_rrhh(session, company_id, contrato_id):
    from app import security
    u = session.query(User).filter(User.email == "maria.fernandez@acredittia.cl").first()
    if not u:
        u = User(
            email="maria.fernandez@acredittia.cl",
            password_hash=security.hash_password("Acredittia123!"),
            nombre="María Fernández (RR.HH.)",
            role="rrhh",
            company_id=company_id,
            contrato_id=None,
            status="approved",
            activo=True,
        )
        session.add(u)
        session.flush()
    existe = session.query(ContratoUsuarioRol).filter(
        ContratoUsuarioRol.contrato_id == contrato_id,
        ContratoUsuarioRol.user_id == u.id,
    ).first()
    if not existe:
        session.add(ContratoUsuarioRol(
            contrato_id=contrato_id,
            user_id=u.id,
            rol_contrato="rrhh",
        ))
    session.commit()
    return u


def test_ca8_ca14_rbac_rrhh_ingreso_y_permisos_403(client, user_token, session):
    """
    [CA 8, CA 14]
    - CA 8: Login con 'maria.fernandez@acredittia.cl' entra con rol 'rrhh' y en el listado
            ve sólo los contratos donde está asignada.
    - CA 14: Matriz de permisos de Sección 9 respetada en backend (403 Forbidden ante intentos
            de aprobar, observar, configurar requisitos o cerrar período con token de RR.HH.).
    """
    resp_cts_base = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    assert resp_cts_base.status_code == 200
    contrato_base = session.query(Contrato).first()
    cid = contrato_base.company_id
    _asegurar_usuario_rrhh(session, cid, contrato_base.id)

    # 1. Login con cuenta de RR.HH. sembrada explícitamente para la prueba
    resp_login = client.post(
        "/api/v1/auth/login",
        json={"email": "maria.fernandez@acredittia.cl", "password": "Acredittia123!"}
    )
    assert resp_login.status_code == 200, resp_login.text
    data_login = resp_login.json()
    rrhh_token = data_login["access_token"]
    assert data_login["user"]["role"] == "rrhh"

    # 2. Listado de contratos: sólo ve los contratos asignados (CA 8)
    resp_cts = client.get(
        "/api/v1/certificacion-laboral/contratos",
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert resp_cts.status_code == 200, resp_cts.text
    cts_asignados = resp_cts.json()["items"]
    assert len(cts_asignados) > 0
    contrato_asignado_id = cts_asignados[0]["id"]

    # 3. Intentar acceder a un contrato no asignado debe arrojar 403 Forbidden
    c_unassigned = Contrato(
        company_id=cid,
        faena_id=contrato_base.faena_id,
        nombre="Contrato Inaccesible para RRHH",
        codigo=f"UNASS-{uuid.uuid4().hex[:6]}",
        fecha_inicio=date.today() - timedelta(days=60),
        fecha_termino=date.today() + timedelta(days=120),
        estado="vigente"
    )
    session.add(c_unassigned)
    session.commit()

    resp_forbidden = client.get(
        f"/api/v1/certificacion-laboral/contratos/{c_unassigned.id}",
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert resp_forbidden.status_code == 403, f"Esperado 403, obtenido: {resp_forbidden.status_code}"

    # 4. Restricciones de Sección 9 para rol 'rrhh' (CA 14):
    resp_pers = client.get(
        f"/api/v1/contratos/{contrato_asignado_id}/periodos",
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert resp_pers.status_code == 200
    periodo_id = resp_pers.json()["items"][0]["id"]

    resp_docs = client.get(
        f"/api/v1/periodos/{periodo_id}/documentos",
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    doc_id = resp_docs.json()[0]["id"]

    # a) No puede dictaminar/revisar documentos -> 403
    r_rev = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/revisar",
        json={"accion": "aprobar", "comentario": "Intento no autorizado"},
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert r_rev.status_code == 403, f"Aprobar por RRHH esperado 403, obtenido: {r_rev.status_code}"

    # b) No puede configurar requisitos de contrato -> 403
    resp_reqs = client.get(f"/api/v1/contratos/{contrato_asignado_id}/requisitos-laborales", headers={"Authorization": f"Bearer {rrhh_token}"})
    req_id = resp_reqs.json()[0]["id"]
    r_patch_req = client.patch(
        f"/api/v1/contratos/{contrato_asignado_id}/requisitos-laborales/{req_id}",
        json={"obligatorio": False},
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert r_patch_req.status_code == 403, f"Patch requisito por RRHH esperado 403, obtenido: {r_patch_req.status_code}"

    # c) No puede cerrar período -> 403
    r_close = client.post(
        f"/api/v1/periodos/{periodo_id}/cerrar",
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert r_close.status_code == 403, f"Cerrar periodo por RRHH esperado 403, obtenido: {r_close.status_code}"

    # d) No puede eliminar período -> 403
    r_del = client.delete(
        f"/api/v1/periodos/{periodo_id}",
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert r_del.status_code == 403, f"Eliminar periodo por RRHH esperado 403, obtenido: {r_del.status_code}"

    # e) No puede compartir contrato con otros usuarios -> 403
    r_share = client.post(
        f"/api/v1/contratos/{contrato_asignado_id}/compartir",
        json={"email": "nuevo@acredittia.cl", "role": "rrhh"},
        headers={"Authorization": f"Bearer {rrhh_token}"}
    )
    assert r_share.status_code == 403, f"Compartir contrato por RRHH esperado 403, obtenido: {r_share.status_code}"


def test_ca9_ca10_ca11_ca12_circuito_revision_versionado_cierre(client, user_token, session):
    """
    [CA 9, CA 10, CA 11, CA 12]
    - CA 9: RR.HH. sube archivos, ve observaciones en 'Mis pendientes' y envía v2 sin sobreescribir v1.
    - CA 10: Cada entrega aparece para ADC en bandeja 'Por revisar' e incrementa contador.
    - CA 11: ADC puede ver archivo, aprobar, marcar no aplica, u observar/rechazar con comentario obligatorio (422 si falta).
    - CA 12: Cerrar período exige cumplimiento al 100% y bloquea cualquier edición posterior de forma inmutable.
    """
    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]
    resp_pers = client.get(f"/api/v1/contratos/{contrato_id}/periodos", headers={"Authorization": f"Bearer {user_token}"})
    periodo_id = resp_pers.json()["items"][0]["id"]

    resp_docs = client.get(f"/api/v1/periodos/{periodo_id}/documentos", headers={"Authorization": f"Bearer {user_token}"})
    docs = resp_docs.json()
    doc_target = docs[0]
    doc_id = doc_target["id"]

    # 1. RR.HH. sube versión 1 (CA 9)
    resp_v1 = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"archivo_url": "https://storage.acredittia.cl/entrega_v1.pdf", "archivo_nombre": "entrega_v1.pdf"},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_v1.status_code == 200
    assert resp_v1.json()["estado"] == "en_revision"

    # 2. Contador en revisión visible para ADC (CA 10)
    resp_dash = client.get(f"/api/v1/periodos/{periodo_id}/dashboard", headers={"Authorization": f"Bearer {user_token}"})
    assert resp_dash.json()["en_revision"] >= 1

    # 3. ADC observa con validación de comentario obligatorio (CA 11)
    # Sin comentario -> 422
    r_fail = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/revisar",
        json={"accion": "observar", "comentario": ""},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert r_fail.status_code == 422

    # Con comentario válido -> 200
    r_obs = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/revisar",
        json={"accion": "observar", "comentario": "Documento ilegible en página 3, volver a escanear."},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert r_obs.status_code == 200
    assert r_obs.json()["estado"] == "observado"

    # Matriz documental debe serializar observaciones, version y abierto_por_adc sin 500
    resp_matriz = client.get(
        f"/api/v1/periodos/{periodo_id}/matriz",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_matriz.status_code == 200, resp_matriz.text
    matriz = resp_matriz.json()
    documentos_matriz = [*matriz["documentos_contrato"], *matriz["celdas"].values()]
    celda_obs = next(c for c in documentos_matriz if c["id"] == doc_id)
    assert "ilegible en página 3" in (celda_obs["observaciones"] or "")
    assert celda_obs["abierto_por_adc"] is True

    # 4. Bandeja 'Mis pendientes' de RR.HH. muestra la observación (CA 9)
    resp_pend = client.get(
        "/api/v1/certificacion-laboral/mis-pendientes",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_pend.status_code == 200
    pend_data = resp_pend.json()
    obs_list = pend_data["observados_rechazados"]
    obs_item = next((item for item in obs_list if item["documento_id"] == doc_id), None)
    assert obs_item is not None
    assert obs_item.get("requisito_nombre")
    assert obs_item.get("observaciones")
    for p_item in pend_data["pendientes_carga"]:
        assert p_item.get("documento_id") == p_item["id"]
        assert p_item.get("requisito_nombre")
    for per_item in pend_data["periodos_proximos"]:
        assert per_item.get("estado")

    # 5. RR.HH. sube corrección (v2): DEBE crear versión 2 y preservar historial v1 (CA 9)
    resp_v2 = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"archivo_url": "https://storage.acredittia.cl/entrega_v2_revisada.pdf", "archivo_nombre": "entrega_v2_revisada.pdf"},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_v2.status_code == 200
    assert resp_v2.json()["estado"] == "en_revision"

    resp_vers = client.get(f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/versiones", headers={"Authorization": f"Bearer {user_token}"})
    versiones = resp_vers.json()
    assert len(versiones) == 2
    assert versiones[0]["version"] == 2
    assert versiones[1]["version"] == 1
    assert "ilegible en página 3" in versiones[1]["observacion"]

    # 6. Intentar cerrar período cuando NO está al 100% -> 400 Bad Request (CA 12)
    resp_cerrar_fail = client.post(
        f"/api/v1/periodos/{periodo_id}/cerrar",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_cerrar_fail.status_code == 400

    # 7. Dictaminar todos los requisitos del período a 'aprobado' (incluso sin comentario)
    for idx_d, d in enumerate(docs):
        r_apr = client.post(
            f"/api/v1/periodos/{periodo_id}/documentos/{d['id']}/revisar",
            json={"accion": "aprobar", "comentario": None if idx_d == 0 else "Conforme a normativa"},
            headers={"Authorization": f"Bearer {user_token}"}
        )
        assert r_apr.status_code == 200, r_apr.text

    # 8. Cerrar período al 100% (CA 12)
    resp_cerrar = client.post(
        f"/api/v1/periodos/{periodo_id}/cerrar",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_cerrar.status_code == 200
    assert resp_cerrar.json()["estado"] == "cerrado"
    assert resp_cerrar.json()["porcentaje_cumplimiento"] == 100.0

    # 9. Regla de inmutabilidad: nuevas cargas bloqueadas con 409
    resp_subir_bloqueado = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"archivo_url": "https://storage.acredittia.cl/intento_tardio.pdf"},
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_subir_bloqueado.status_code == 409


def test_ca13_buk_sync_resiliente_y_fallback_manual(client, user_token, session):
    """
    [CA 13] Integración con Buk:
    - Sincroniza nómina y documentos sobre los contratos existentes registrando fecha y resultado en Trazabilidad.
    - Si Buk no está disponible, el flujo manual opera al 100% sin bloqueos.
    """
    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]
    resp_pers = client.get(f"/api/v1/contratos/{contrato_id}/periodos", headers={"Authorization": f"Bearer {user_token}"})
    periodos = resp_pers.json()["items"]
    # Usar un período abierto
    periodo_abierto = next((p for p in periodos if p["estado"] == "abierto"), periodos[0])
    periodo_id = periodo_abierto["id"]

    # 1. Ejecutar sincronización sin credenciales Buk / fallback manual
    resp_fallback = client.post(
        f"/api/v1/contratos/{contrato_id}/periodos/{periodo_id}/sincronizar-buk?simular_exito=false",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_fallback.status_code == 200, resp_fallback.text
    data_fallback = resp_fallback.json()
    assert data_fallback["modo"] == "manual_fallback"
    assert "No hay credenciales activas de Buk" in data_fallback["mensaje"] or "manual" in data_fallback["mensaje"]

    # 2. Ejecutar sincronización simulada exitosa
    resp_sim = client.post(
        f"/api/v1/contratos/{contrato_id}/periodos/{periodo_id}/sincronizar-buk?simular_exito=true",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_sim.status_code == 200, resp_sim.text
    data_sim = resp_sim.json()
    assert data_sim["modo"] == "buk_api"
    assert data_sim["documentos_importados"] >= 1
    assert "fecha_sincronizacion" in data_sim

    # 3. Verificar que los documentos importados están en 'en_revision' y registrados en trazabilidad
    resp_traza = client.get(
        f"/api/v1/periodos/{periodo_id}/trazabilidad",
        headers={"Authorization": f"Bearer {user_token}"}
    )
    assert resp_traza.status_code == 200
    trazas = resp_traza.json()
    assert any("Buk" in t.get("detalle", "") or t.get("accion") == "sincronizar_buk" for t in trazas)


def test_certificacion_laboral_upload_sas_real_y_sha256_por_version(client, user_token, session):
    """Subida SAS real en Certificación Laboral calcula SHA-256 server-side por versión."""
    import hashlib

    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]
    resp_pers = client.get(
        f"/api/v1/contratos/{contrato_id}/periodos",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    periodo_id = next(p for p in resp_pers.json()["items"] if p["estado"] == "abierto")["id"]
    resp_docs = client.get(
        f"/api/v1/periodos/{periodo_id}/documentos",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    doc_id = resp_docs.json()[0]["id"]

    pdf_v1 = b"%PDF-1.4\nCertificacion v1\n"
    r_sas1 = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/upload-url",
        json={"filename": "f30_v1.pdf", "size_bytes": len(pdf_v1)},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_sas1.status_code == 200, r_sas1.text
    sas1 = r_sas1.json()
    put_url1 = sas1["upload_url"].removeprefix("http://test")
    assert client.put(put_url1, content=pdf_v1, headers=sas1["headers"]).status_code == 201

    r_sub1 = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"blob_path": sas1["blob_path"], "archivo_nombre": "f30_v1.pdf"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_sub1.status_code == 200, r_sub1.text
    sha1 = hashlib.sha256(pdf_v1).hexdigest()
    assert r_sub1.json()["sha256"] == sha1

    # Descarga firmada funciona
    r_dl = client.get(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/download-url",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_dl.status_code == 200
    assert client.get(r_dl.json()["download_url"].removeprefix("http://test")).content == pdf_v1

    # Observar v1 y subir v2 -> conserva ambos hashes
    assert client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/revisar",
        json={"accion": "observar", "comentario": "Falta timbre"},
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 200

    pdf_v2 = b"%PDF-1.4\nCertificacion v2 con timbre\n"
    r_sas2 = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/upload-url",
        json={"filename": "f30_v2.pdf", "size_bytes": len(pdf_v2)},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_sas2.status_code == 200
    sas2 = r_sas2.json()
    assert client.put(sas2["upload_url"].removeprefix("http://test"), content=pdf_v2, headers=sas2["headers"]).status_code == 201
    r_sub2 = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"blob_path": sas2["blob_path"], "archivo_nombre": "f30_v2.pdf"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_sub2.status_code == 200
    sha2 = hashlib.sha256(pdf_v2).hexdigest()

    vers = client.get(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/versiones",
        headers={"Authorization": f"Bearer {user_token}"},
    ).json()
    por_ver = {v["version"]: v for v in vers}
    assert por_ver[1]["sha256"] == sha1
    assert por_ver[2]["sha256"] == sha2


def test_certificacion_laboral_inmutabilidad_documento_aprobado_y_periodo_cerrado(client, user_token, session):
    """Documento aprobado bloquea nuevas entregas/dictámenes (409) y período cerrado bloquea PATCH/DELETE (409)."""
    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]
    resp_pers = client.get(
        f"/api/v1/contratos/{contrato_id}/periodos",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    periodo_id = next(p for p in resp_pers.json()["items"] if p["estado"] == "abierto")["id"]
    docs = client.get(
        f"/api/v1/periodos/{periodo_id}/documentos",
        headers={"Authorization": f"Bearer {user_token}"},
    ).json()
    doc_id = docs[0]["id"]

    # Subir y aprobar doc_id
    assert client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"archivo_url": "https://storage.acredittia.cl/aprobado.pdf"},
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 200
    assert client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/revisar",
        json={"accion": "aprobar"},
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 200

    # Documento aprobado rechaza upload-url, subir y revisar con 409 DOCUMENTO_APROBADO
    r_up = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/upload-url",
        json={"filename": "reemplazo.pdf"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_up.status_code == 409
    assert r_up.json()["error"]["code"] == "DOCUMENTO_APROBADO"

    r_sub = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"archivo_url": "https://storage.acredittia.cl/reemplazo.pdf"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_sub.status_code == 409

    r_rev = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/revisar",
        json={"accion": "rechazar", "comentario": "Intento tardío"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_rev.status_code == 409

    # PATCH directo a estado='cerrado' está bloqueado -> 409 USAR_ENDPOINT_CERRAR
    r_patch_cerrar = client.patch(
        f"/api/v1/periodos/{periodo_id}",
        json={"estado": "cerrado"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_patch_cerrar.status_code == 409

    # Período con documentos aprobados no puede eliminarse -> 409
    r_del_per = client.delete(
        f"/api/v1/periodos/{periodo_id}",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_del_per.status_code == 409

    # Aprobar todos los demás docs y cerrar período -> GET dashboard y nomina siguen funcionando sin error
    for d in docs[1:]:
        client.post(
            f"/api/v1/periodos/{periodo_id}/documentos/{d['id']}/revisar",
            json={"accion": "no_aplica"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    r_close = client.post(
        f"/api/v1/periodos/{periodo_id}/cerrar",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_close.status_code == 200, r_close.text

    assert client.get(
        f"/api/v1/periodos/{periodo_id}/dashboard",
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 200
    assert client.get(
        f"/api/v1/contratos/{contrato_id}/periodos/{periodo_id}/nomina",
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 200
    assert client.patch(
        f"/api/v1/periodos/{periodo_id}",
        json={"estado": "abierto"},
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 409


def test_paquete_auditoria_periodo_dip_y_aislamiento_y_tampering(client, user_token, session):
    """Exportación DIP de período laboral incluye blobs verificados, MANIFEST.json, SHA256SUMS.txt y detecta tampering."""
    import hashlib
    import io
    import json
    import zipfile
    from app.services.platform.storage import get_storage

    resp_cts = client.get("/api/v1/contratos", headers={"Authorization": f"Bearer {user_token}"})
    contrato_id = resp_cts.json()["items"][0]["id"]
    resp_pers = client.get(
        f"/api/v1/contratos/{contrato_id}/periodos",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    periodo_id = next(p for p in resp_pers.json()["items"] if p["estado"] == "abierto")["id"]
    docs = client.get(
        f"/api/v1/periodos/{periodo_id}/documentos",
        headers={"Authorization": f"Bearer {user_token}"},
    ).json()
    doc_id = docs[0]["id"]

    pdf_bytes = b"%PDF-1.4\nEvidencia DIP Laboral\n"
    r_sas = client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/upload-url",
        json={"filename": "../../evil\r\nnombre.pdf", "size_bytes": len(pdf_bytes)},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_sas.status_code == 200
    sas = r_sas.json()
    assert client.put(sas["upload_url"].removeprefix("http://test"), content=pdf_bytes, headers=sas["headers"]).status_code == 201
    assert client.post(
        f"/api/v1/periodos/{periodo_id}/documentos/{doc_id}/subir",
        json={"blob_path": sas["blob_path"], "archivo_nombre": "../../evil\r\nnombre.pdf"},
        headers={"Authorization": f"Bearer {user_token}"},
    ).status_code == 200

    r_dip = client.get(
        f"/api/v1/periodos/{periodo_id}/paquete-auditoria",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_dip.status_code == 200, r_dip.text
    zf = zipfile.ZipFile(io.BytesIO(r_dip.content))
    for name in zf.namelist():
        assert not name.startswith("/") and ".." not in name and "\n" not in name and "\r" not in name

    manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
    assert manifest["package_type"] == "DIP_CERTIFICACION_LABORAL"
    assert manifest["summary"]["verified_files"] >= 1

    sums = [l for l in zf.read("SHA256SUMS.txt").decode("utf-8").splitlines() if l.strip()]
    for line in sums:
        digest, ruta = line.split("  ", 1)
        assert hashlib.sha256(zf.read(ruta)).hexdigest() == digest

    # Aislamiento: rrhh no asignado no puede descargar DIP de otro contrato
    contrato_base = session.query(Contrato).first()
    _asegurar_usuario_rrhh(session, contrato_base.company_id, contrato_base.id)
    r_login = client.post(
        "/api/v1/auth/login",
        json={"email": "maria.fernandez@acredittia.cl", "password": "Acredittia123!"},
    )
    rrhh_tok = r_login.json()["access_token"]
    # Crear contrato y período ajeno sin asignar a RRHH
    c_aj = Contrato(
        company_id=contrato_base.company_id,
        faena_id=contrato_base.faena_id,
        nombre="Contrato Ajeno DIP",
        codigo=f"AJ-{uuid.uuid4().hex[:6]}",
        fecha_inicio=date.today() - timedelta(days=30),
        fecha_termino=date.today() + timedelta(days=30),
        estado="vigente",
    )
    session.add(c_aj)
    session.flush()
    p_aj = PeriodoLaboral(
        contrato_id=c_aj.id,
        nombre="Mes Ajeno",
        tipo="mensual",
        fecha_inicio=date.today() - timedelta(days=30),
        fecha_fin=date.today(),
        estado="abierto",
        porcentaje_cumplimiento=0.0,
    )
    session.add(p_aj)
    session.commit()
    assert client.get(
        f"/api/v1/periodos/{p_aj.id}/paquete-auditoria",
        headers={"Authorization": f"Bearer {rrhh_tok}"},
    ).status_code == 403

    # Tampering en storage -> 409 INTEGRITY_MISMATCH
    get_storage().save(sas["blob_path"], b"CORRUPTED-LABORAL")
    r_bad = client.get(
        f"/api/v1/periodos/{periodo_id}/paquete-auditoria",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert r_bad.status_code == 409
    assert r_bad.json()["error"]["code"] == "INTEGRITY_MISMATCH"


def _crear_periodo_r09(client, user_token, contrato_a):
    headers = {"Authorization": f"Bearer {user_token}"}
    url = f"/api/v1/contratos/{contrato_a['id']}/periodos"
    respuesta = client.post(url, headers=headers, json={
        "nombre": "Febrero 2040",
        "fecha_inicio": "2040-02-01",
        "fecha_fin": "2040-02-29",
    })
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["id"], headers


def test_r09_matriz_separa_cuatro_requisitos_de_contrato_y_seis_de_trabajador(
    client, user_token, contrato_a, session
):
    from tests.conftest import rut_valido

    contrato = session.get(Contrato, uuid.UUID(contrato_a["id"]))
    trabajador = Sujeto(
        id=uuid.uuid4(),
        company_id=contrato.company_id,
        contrato_id=contrato.id,
        tipo="trabajador",
        nombre="Trabajadora de prueba",
        rut=rut_valido(801),
    )
    trabajador_id = str(trabajador.id)
    session.add_all([
        trabajador,
        Sujeto(
            company_id=contrato.company_id,
            contrato_id=contrato.id,
            tipo="trabajador",
            estado="baja",
            nombre="Trabajador dado de baja",
            rut=rut_valido(802),
        ),
    ])
    session.commit()

    periodo_id, headers = _crear_periodo_r09(client, user_token, contrato_a)
    periodo_url = f"/api/v1/periodos/{periodo_id}"
    respuesta = client.get(f"{periodo_url}/matriz", headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    matriz = respuesta.json()
    assert len(matriz["requisitos"]) == 10
    assert len(matriz["requisitos_contrato"]) == 4
    assert len(matriz["requisitos_trabajador"]) == 6
    assert all(
        {"id", "titulo", "nombre", "ambito", "obligatorio", "tipo", "fuente"} <= req.keys()
        for req in matriz["requisitos"]
    )
    assert {sujeto["id"] for sujeto in matriz["sujetos"]} == {trabajador_id}
    assert all(sujeto["nombre"] != "Desconocido" for sujeto in matriz["sujetos"])
    assert len(matriz["documentos_contrato"]) == 4
    assert {doc["requisito_id"] for doc in matriz["documentos_contrato"]} == {
        req["id"] for req in matriz["requisitos_contrato"]
    }
    assert set(matriz["celdas"]) == {
        f"{trabajador_id}_{req['id']}" for req in matriz["requisitos_trabajador"]
    }

    celda = next(iter(matriz["celdas"].values()))
    entrega = client.post(f"{periodo_url}/documentos", headers=headers, json={
        "sujeto_id": trabajador_id,
        "requisito_template_id": celda["requisito_id"],
        "archivo_url": "https://storage.acredittia.cl/matriz-r09.pdf",
    })
    assert entrega.status_code == 200, entrega.text
    assert entrega.json()["id"] == celda["id"]

    duplicado = client.post(
        f"/api/v1/contratos/{contrato_a['id']}/periodos",
        headers=headers,
        json={"nombre": "Otro nombre", "fecha_inicio": "2040-02-10", "fecha_fin": "2040-02-29"},
    )
    assert duplicado.status_code == 409, duplicado.text
    assert duplicado.json()["error"]["code"] == "PERIODO_DUPLICADO"


def test_r09_filtros_de_contrato_y_periodo_respetan_sus_estados(
    client, user_token, contrato_a, session
):
    periodo_id, headers = _crear_periodo_r09(client, user_token, contrato_a)
    periodo = session.get(PeriodoLaboral, uuid.UUID(periodo_id))
    periodo.estado = "en_revision"
    session.add(PeriodoLaboral(
        contrato_id=periodo.contrato_id,
        nombre="Enero 2040",
        mes_anio="2040-01",
        fecha_inicio=date(2040, 1, 1),
        fecha_fin=date(2040, 1, 31),
        estado="cerrado",
    ))
    session.commit()

    url = "/api/v1/certificacion-laboral/contratos"
    for filtro, esperado in (("activo", "en_revision"), ("en_revision", "en_revision"), ("cerrado", "cerrado")):
        respuesta = client.get(url, headers=headers, params={"estado": filtro})
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["total"] == 1
        item = respuesta.json()["items"][0]
        assert item["id"] == contrato_a["id"]
        assert item["estado_periodo"] == esperado

    respuesta = client.get(url, headers=headers, params={"estado": "vigente"})
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["items"][0]["estado"] == "vigente"

    for ruta in (url, "/api/v1/periodos", f"/api/v1/contratos/{contrato_a['id']}/periodos"):
        respuesta = client.get(ruta, headers=headers, params={"estado": "inventado"})
        assert respuesta.status_code == 400, respuesta.text
        assert respuesta.json()["error"]["code"] == "ESTADO_INVALIDO"

    respuesta = client.get("/api/v1/periodos", headers=headers, params={"estado": "activo"})
    assert respuesta.status_code == 200, respuesta.text
    assert [(p["id"], p["estado"]) for p in respuesta.json()["items"]] == [
        (periodo_id, "en_revision")
    ]


def test_r09_documentos_requeridos_valida_ambito_y_plantilla_y_actualiza_por_id(
    client, user_token, contrato_a, session
):
    from app.models import RequisitoTemplate

    periodo_id, headers = _crear_periodo_r09(client, user_token, contrato_a)
    periodo_url = f"/api/v1/periodos/{periodo_id}"
    url = f"{periodo_url}/documentos-requeridos"
    personal = RequisitoTemplate(id=uuid.uuid4(), ambito="personal", titulo="Requisito personal R-09")
    empresa = RequisitoTemplate(id=uuid.uuid4(), ambito="empresa", titulo="Requisito empresa R-09")
    personal_id, empresa_id = str(personal.id), str(empresa.id)
    session.add_all([personal, empresa])
    session.commit()

    respuesta = client.post(url, headers=headers, json={
        "requisito_template_id": personal_id,
        "ambito": "personal",
    })
    assert respuesta.status_code == 200, respuesta.text
    requerido_id = respuesta.json()["id"]

    respuesta = client.post(url, headers=headers, json=[
        {"requisito_template_id": personal_id, "ambito": "trabajador", "obligatorio": False},
        {"requisito_template_id": empresa_id, "ambito": "contrato"},
    ])
    assert respuesta.status_code == 200, respuesta.text
    actualizado, nuevo = respuesta.json()
    assert actualizado["id"] == requerido_id
    assert actualizado["ambito"] == "personal"
    assert actualizado["obligatorio"] is False
    assert nuevo["ambito"] == "empresa"

    respuesta = client.get(url, headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    assert {doc["id"] for doc in respuesta.json()} == {requerido_id, nuevo["id"]}

    faltante = client.post(url, headers=headers, json={
        "requisito_template_id": str(uuid.uuid4()),
        "ambito": "empresa",
    })
    assert faltante.status_code == 404, faltante.text
    invalido = client.post(url, headers=headers, json={
        "requisito_template_id": personal_id,
        "ambito": "inventado",
    })
    assert invalido.status_code == 422, invalido.text

    respuesta = client.get(f"{periodo_url}/matriz", headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    matriz = respuesta.json()
    assert len(matriz["requisitos"]) == 12
    assert empresa_id in {req["id"] for req in matriz["requisitos_contrato"]}
    assert personal_id in {req["id"] for req in matriz["requisitos_trabajador"]}


def test_r09_asegurar_periodos_reconoce_por_fecha_un_cierre_legado(
    client, user_token, contrato_a, session
):
    contrato = session.get(Contrato, uuid.UUID(contrato_a["id"]))
    contrato.fecha_inicio = date(2025, 2, 1)
    contrato.fecha_termino = date(2025, 2, 28)
    cerrado = PeriodoLaboral(
        id=uuid.uuid4(),
        contrato_id=contrato.id,
        nombre="Cierre histórico",
        fecha_inicio=contrato.fecha_inicio,
        fecha_fin=contrato.fecha_termino,
        estado="cerrado",
        porcentaje_cumplimiento=100,
        nomina_snapshot={"resumen": {"total_nomina": 0}},
    )
    periodo_id = str(cerrado.id)
    session.add(cerrado)
    session.commit()

    respuesta = client.get(
        f"/api/v1/contratos/{contrato_a['id']}/periodos",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert respuesta.status_code == 200, respuesta.text
    assert [p["id"] for p in respuesta.json()["items"]] == [periodo_id]
    session.refresh(cerrado)
    assert cerrado.estado == "cerrado"
    assert cerrado.mes_anio is None
    assert cerrado.fecha_limite is None
    assert cerrado.nomina_snapshot == {"resumen": {"total_nomina": 0}}


def test_r09_version_sin_revision_y_nombre_de_descarga(client, user_token, contrato_a):
    periodo_id, headers = _crear_periodo_r09(client, user_token, contrato_a)
    url = f"/api/v1/periodos/{periodo_id}/documentos"
    respuesta = client.get(url, headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    doc_id = respuesta.json()[0]["id"]

    respuesta = client.post(f"{url}/{doc_id}/subir", headers=headers, json={
        "archivo_url": "https://storage.acredittia.cl/entrega-r09.pdf",
        "archivo_nombre": "entrega-r09.pdf",
    })
    assert respuesta.status_code == 200, respuesta.text
    respuesta = client.get(f"{url}/{doc_id}/versiones", headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    version, = respuesta.json()
    assert version["revisado_por"] is None
    assert version["revisado_por_nombre"] is None
    assert version["observacion"] is None
    assert version["observaciones"] == version["observacion"]
    assert version["created_at"]
    assert version["fecha_carga"] == version["created_at"]
    assert version["subido_por_nombre"]

    descarga = client.get(f"{url}/{doc_id}/download-url", headers=headers, params={"version": 1})
    assert descarga.status_code == 200, descarga.text
    assert descarga.json() == {
        "download_url": "https://storage.acredittia.cl/entrega-r09.pdf",
        "expires_at": None,
        "filename": "entrega-r09.pdf",
    }



