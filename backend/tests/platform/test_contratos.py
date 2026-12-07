"""Contratos: alta, herencia de plataformas, requisitos y matriz (§8).

Tres reglas de negocio concentran casi todo el riesgo de este módulo:

* **La herencia de plataformas es destructiva si se implementa mal.** Insertar la
  primera fila propia en `contrato_plataformas` convierte esa lista en la
  efectiva; si no se materializan antes las de la faena, añadir una plataforma
  manual borraría silenciosamente las del mandante.
* **Los requisitos base son de solo lectura.** Se proyectan desde
  `requisito_templates` y no tienen fila propia; editarlos desde el contrato
  rompería el catálogo maestro.
* **La matriz es dispersa.** Una celda ausente significa «no aplica», que no es
  lo mismo que `falta`; emitir celdas nulas convertiría huecos en incumplimientos.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest

from app.database import worker_session
from app.models import ContratoRequisito, RequisitoTemplate
from app.services.checklist import normalizar

from tests.conftest import API, crear_contrato, patente_valida, rut_valido

PLATAFORMAS_PELAMBRES = {"SIGA", "DIRECTIC", "SGES", "Academia MLP", "EMSIPOR"}


# ============================================================================
# CRUD
# ============================================================================
def test_alta_instancia_el_checklist_de_empresa(app_cliente, empresa_a,
                                                faena_pelambres):
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Servicio de Transporte", "codigo": "MLP-2026-01",
        "faena_id": faena_pelambres["id"],
        "fecha_inicio": date.today().isoformat()})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["documentos_creados"] > 0
    assert c["faena"]["nombre"] == "Los Pelambres"
    assert c["faena"]["region"] == "Coquimbo"
    assert c["origen_ia_review_id"] is None

    r = app_cliente.get(f"{API}/contratos/{c['id']}/documentos?page_size=100",
                        headers=empresa_a["headers"])
    assert r.json()["total"] == c["documentos_creados"]


def test_listado_valida_el_estado(app_cliente, empresa_a, contrato_a):
    r = app_cliente.get(f"{API}/contratos?estado=inventado",
                        headers=empresa_a["headers"])
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "ESTADO_INVALIDO"


def test_ia_review_de_otra_empresa_no_se_puede_referenciar(
        app_cliente, empresa_a, faena_pelambres):
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Con IA", "faena_id": faena_pelambres["id"],
        "ia_review_id": str(uuid.uuid4())})
    assert r.status_code == 404


# ============================================================================
# Unidad de negocio (v14): agrupación del listado y acceso del encargado
# ============================================================================
def test_la_unidad_de_negocio_se_registra_y_filtra(app_cliente, empresa_a,
                                                   faena_pelambres):
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Transporte de personal", "faena_id": faena_pelambres["id"],
        "unidad_negocio": "Transporte de Personal"})
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["unidad_negocio"] == "Transporte de Personal"

    r = app_cliente.get(f"{API}/contratos?unidad_negocio=Transporte%20de%20Personal",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()["items"]] == [c["id"]]

    r = app_cliente.get(f"{API}/contratos/unidades-negocio",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert "Transporte de Personal" in [i["nombre"] for i in r.json()["items"]]


def test_una_unidad_de_negocio_inventada_se_rechaza(app_cliente, empresa_a,
                                                    faena_pelambres):
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Sin catálogo", "faena_id": faena_pelambres["id"],
        "unidad_negocio": "Inventada"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "UNIDAD_NEGOCIO_INVALIDA"


# ============================================================================
# Alertas IA por contrato (v15)
# ============================================================================
def test_la_configuracion_de_alertas_ia_se_guarda_y_valida(
        app_cliente, empresa_a, contrato_a):
    """Persiste en el contrato y el cron la lee: el default es 30/1/3."""
    assert contrato_a["alerta_anticipacion_dias"] == 30
    assert contrato_a["alerta_frecuencia_dias"] == 1
    assert contrato_a["alerta_faltantes_dias"] == 3

    r = app_cliente.patch(
        f"{API}/contratos/{contrato_a['id']}", headers=empresa_a["headers"],
        json={"alerta_anticipacion_dias": 30, "alerta_frecuencia_dias": 3,
              "alerta_faltantes_dias": 5})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["alerta_anticipacion_dias"] == 30
    assert c["alerta_frecuencia_dias"] == 3
    assert c["alerta_faltantes_dias"] == 5

    # Releído de la base: la configuración no vive solo en la respuesta.
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}",
                        headers=empresa_a["headers"])
    assert r.json()["alerta_frecuencia_dias"] == 3

    for campo in ("alerta_anticipacion_dias", "alerta_frecuencia_dias",
                  "alerta_faltantes_dias"):
        r = app_cliente.patch(f"{API}/contratos/{contrato_a['id']}",
                              headers=empresa_a["headers"], json={campo: 0})
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "ALERTAS_CONFIG_INVALIDA"


def test_los_endpoints_de_configuracion_de_alertas_ia_validan_y_persisten(
        app_cliente, empresa_a, contrato_a):
    """GET devuelve la config vigente y PUT la reemplaza con rangos cerrados."""
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/alertas-ia/config",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert r.json() == {"alerta_anticipacion_dias": 30,
                        "alerta_frecuencia_dias": 1,
                        "alerta_faltantes_dias": 3}

    r = app_cliente.put(f"{API}/contratos/{contrato_a['id']}/alertas-ia/config",
                        headers=empresa_a["headers"],
                        json={"alerta_anticipacion_dias": 30,
                              "alerta_frecuencia_dias": 1,
                              "alerta_faltantes_dias": 3})
    assert r.status_code == 200, r.text
    assert r.json()["alerta_anticipacion_dias"] == 30

    for cuerpo in (
        {"alerta_anticipacion_dias": 0, "alerta_frecuencia_dias": 1,
         "alerta_faltantes_dias": 3},
        {"alerta_anticipacion_dias": 181, "alerta_frecuencia_dias": 1,
         "alerta_faltantes_dias": 3},
        {"alerta_anticipacion_dias": 30, "alerta_frecuencia_dias": 2,
         "alerta_faltantes_dias": 3},
    ):
        r = app_cliente.put(
            f"{API}/contratos/{contrato_a['id']}/alertas-ia/config",
            headers=empresa_a["headers"], json=cuerpo)
        assert r.status_code == 422, r.text


def test_el_cron_usa_la_anticipacion_del_contrato(
        app_cliente, empresa_a, contrato_a, sesion_db, monkeypatch):
    """Un documento a 20 días es «por vencer» con anticipación 30 y «ok» con 10."""
    import sqlalchemy as sa

    from app.models import Documento
    from app.services import jobs
    from app.services.vencimientos import recalcular_documentos
    from tests.conftest import primer_documento

    monkeypatch.setattr(jobs, "enqueue", lambda nombre, **kw: None)

    doc = primer_documento(app_cliente, empresa_a, contrato_id=contrato_a["id"])
    r = app_cliente.patch(
        f"{API}/documentos/{doc['id']}", headers=empresa_a["headers"],
        json={"estado": "ok",
              "vence": (date.today() + timedelta(days=20)).isoformat()})
    assert r.status_code == 200, r.text

    def estado_calc() -> str:
        sesion_db.expire_all()
        return sesion_db.scalar(sa.select(Documento.estado_calc).where(
            Documento.id == uuid.UUID(doc["id"])))

    recalcular_documentos(sesion_db)
    assert estado_calc() == "porvenc"

    r = app_cliente.patch(f"{API}/contratos/{contrato_a['id']}",
                          headers=empresa_a["headers"],
                          json={"alerta_anticipacion_dias": 10})
    assert r.status_code == 200, r.text

    recalcular_documentos(sesion_db)
    assert estado_calc() == "ok"


def test_el_cron_no_duplica_ni_reenvia_antes_de_la_frecuencia(
        app_cliente, empresa_a, contrato_a, sesion_db, monkeypatch):
    """La alerta de faltantes se reutiliza y no se reenvía dentro de la ventana."""
    import sqlalchemy as sa

    from app.models import Alerta
    from app.services import jobs
    from app.services.vencimientos import recalcular_documentos

    envios = []
    monkeypatch.setattr(jobs, "enqueue", lambda nombre, **kw: envios.append(nombre))

    titulo = f"Documentos faltantes: {contrato_a['nombre']}"

    def alertas() -> list[Alerta]:
        sesion_db.expire_all()
        return list(sesion_db.scalars(sa.select(Alerta).where(
            Alerta.titulo == titulo)).all())

    recalcular_documentos(sesion_db)
    primera = alertas()
    assert len(primera) == 1
    ultimo_aviso = primera[0].updated_at
    envios_antes = len(envios)

    # Frecuencia de faltantes por defecto = 3 días: el segundo barrido no repite.
    recalcular_documentos(sesion_db)
    segunda = alertas()
    assert len(segunda) == 1
    assert segunda[0].updated_at == ultimo_aviso
    assert len(envios) == envios_antes


def test_el_encargado_de_la_unidad_accede_a_sus_contratos(        app_cliente, empresa_a, faena_pelambres):
    """El encargado jerárquico ve su contrato y los de su unidad, no los demás."""
    from tests.conftest import crear_contract_admin

    suyo = crear_contrato(app_cliente, empresa_a, faena_pelambres["id"],
                          nombre="Suyo")
    mismo = crear_contrato(app_cliente, empresa_a, faena_pelambres["id"],
                           nombre="Otro de la unidad")
    otro = crear_contrato(app_cliente, empresa_a, faena_pelambres["id"],
                          nombre="De otra unidad")
    app_cliente.patch(f"{API}/contratos/{suyo['id']}", headers=empresa_a["headers"],
                      json={"unidad_negocio": "Mantención"})
    app_cliente.patch(f"{API}/contratos/{mismo['id']}", headers=empresa_a["headers"],
                      json={"unidad_negocio": "Mantención"})
    app_cliente.patch(f"{API}/contratos/{otro['id']}", headers=empresa_a["headers"],
                      json={"unidad_negocio": "Obras Civiles"})

    jefe = crear_contract_admin(app_cliente, empresa_a, suyo["id"],
                                email="jefe.mantencion@empresa.cl",
                                nombre="Jefe de Mantención",
                                unidad_negocio="Mantención")

    r = app_cliente.get(f"{API}/contratos", headers=jefe["headers"])
    assert r.status_code == 200, r.text
    ids = {i["id"] for i in r.json()["items"]}
    assert suyo["id"] in ids and mismo["id"] in ids
    assert otro["id"] not in ids

    # Y el detalle de un contrato de su unidad abre; el de otra unidad, 404.
    r = app_cliente.get(f"{API}/contratos/{mismo['id']}", headers=jefe["headers"])
    assert r.status_code == 200, r.text
    r = app_cliente.get(f"{API}/contratos/{otro['id']}", headers=jefe["headers"])
    assert r.status_code == 404


# ============================================================================
# Pestañas del detalle: agentes (chat del asistente) e historial del chat
# ============================================================================
def test_los_agentes_devuelven_el_chat_del_contrato(app_cliente, empresa_a,
                                                    contrato_a):
    """La pestaña Agentes lee `chat_historial` del contexto del contrato."""
    from app.models import ChatHistorial
    from app.database import worker_session

    ctx = f"contrato_{contrato_a['id']}"
    with worker_session(is_admin=True) as db:
        db.add(ChatHistorial(company_id=empresa_a["company_id"], user_id=None,
                             contexto=ctx, mensaje_usuario="¿Qué vence?",
                             respuesta_ia='{"respuesta": "Nada"}'))
        db.commit()

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/agentes",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["totales"]["conversaciones"] == 1
    assert d["conversaciones"][0]["mensaje_usuario"] == "¿Qué vence?"
    assert d["avisos_whatsapp"] == []

    # El historial del chat se lee por contexto: no se rompe al pedirlo.
    r = app_cliente.get(f"{API}/ia/chat/{ctx}", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1


def test_licencia_interna_del_contrato_trae_conductores_y_contadores(
        app_cliente, empresa_a, contrato_a):
    """La LIM del contrato responde con los conductores y sus cinco contadores."""
    app_cliente.post(f"{API}/personal", headers=empresa_a["headers"], json={
        "contrato_id": contrato_a["id"], "nombre": "Ana Conduce",
        "rut": rut_valido(31), "es_conductor": True})
    # Un trabajador que no conduce no entra en la LIM.
    app_cliente.post(f"{API}/personal", headers=empresa_a["headers"], json={
        "contrato_id": contrato_a["id"], "nombre": "Beto Comun",
        "rut": rut_valido(32)})

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/licencia-interna",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["contadores"]["total"] == 1
    # Sin documentos cargados el expediente está pendiente: bloqueado.
    assert d["contadores"]["bloqueados"] == 1
    assert d["contadores"]["acreditados"] == 0
    c = d["conductores"][0]
    assert c["sujeto"]["nombre"] == "Ana Conduce"
    assert c["contador"] == "bloqueados"
    assert len(c["checklist"]) == 9          # los nueve requisitos EMSIPOR
    assert c["resumen"]["total"] == 9


def test_borrar_el_contrato_purga_sujetos_y_archivos(app_cliente, empresa_a,
                                                    contrato_a):
    from tests.conftest import subir_archivo
    app_cliente.post(f"{API}/personal", headers=empresa_a["headers"], json={
        "contrato_id": contrato_a["id"], "nombre": "Juan Soto",
        "rut": rut_valido(21)})
    doc = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/documentos",
                          headers=empresa_a["headers"]).json()["items"][0]
    subir_archivo(app_cliente, empresa_a, doc["id"])

    r = app_cliente.delete(f"{API}/contratos/{contrato_a['id']}",
                           headers=empresa_a["headers"])
    assert r.status_code == 400, "borrar exige confirmación"
    r = app_cliente.delete(f"{API}/contratos/{contrato_a['id']}?confirm=true",
                           headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["sujetos_eliminados"] == 1
    assert r.json()["archivos_eliminados"] >= 1
    assert app_cliente.get(f"{API}/contratos/{contrato_a['id']}",
                           headers=empresa_a["headers"]).status_code == 404


# ============================================================================
# Herencia de plataformas (§8.1)
# ============================================================================
def test_contrato_nuevo_hereda_las_plataformas_de_la_faena(app_cliente,
                                                           empresa_a,
                                                           contrato_a):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert {i["nombre"] for i in items} == PLATAFORMAS_PELAMBRES
    for i in items:
        assert i["id"] is None, "una heredada sin materializar no tiene fila propia"
        assert i["heredada"] is True and i["materializada"] is False
        assert i["es_custom"] is False
        assert i["faena_plataforma_id"]
        assert i["estado"] == "sin_acceso"


def test_la_primera_manual_materializa_las_heredadas(app_cliente, empresa_a,
                                                     contrato_a):
    """El riesgo real: insertar la primera fila propia no debe borrar la herencia."""
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/plataformas",
                         headers=empresa_a["headers"],
                         json={"nombre": "PORTAL INTERNO", "url": "https://x.cl"})
    assert r.status_code == 201, r.text
    assert r.json()["heredadas_materializadas"] == len(PLATAFORMAS_PELAMBRES)
    assert r.json()["es_custom"] is True

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                        headers=empresa_a["headers"])
    items = r.json()["items"]
    assert {i["nombre"] for i in items} == PLATAFORMAS_PELAMBRES | {"PORTAL INTERNO"}
    for i in items:
        assert i["id"] is not None
        assert i["materializada"] is True
    # La herencia se conserva en el origen de cada fila.
    heredadas = [i for i in items if i["nombre"] in PLATAFORMAS_PELAMBRES]
    assert all(i["faena_plataforma_id"] and not i["es_custom"] for i in heredadas)

    # Y una segunda manual ya no materializa nada.
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/plataformas",
                         headers=empresa_a["headers"], json={"nombre": "OTRO PORTAL"})
    assert r.status_code == 201, r.text
    assert r.json()["heredadas_materializadas"] == 0


def test_nombre_duplicado_de_plataforma(app_cliente, empresa_a, contrato_a):
    """El choque se detecta contra la lista EFECTIVA, incluidas las heredadas."""
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/plataformas",
                         headers=empresa_a["headers"], json={"nombre": "siga"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PLATAFORMA_DUPLICADA"


def test_no_se_borra_una_plataforma_heredada(app_cliente, empresa_a, contrato_a):
    """Una plataforma del mandante no desaparece: se pone en `sin_acceso`."""
    heredada = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                               headers=empresa_a["headers"]).json()["items"][0]
    fp_id = heredada["faena_plataforma_id"]

    # Sin materializar todavía: se responde 409 y no 404, porque existe.
    r = app_cliente.delete(
        f"{API}/contratos/{contrato_a['id']}/plataformas/{fp_id}?confirm=true",
        headers=empresa_a["headers"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PLATAFORMA_HEREDADA"

    # Y tampoco después de materializarla.
    app_cliente.post(f"{API}/contratos/{contrato_a['id']}/plataformas",
                     headers=empresa_a["headers"], json={"nombre": "PORTAL INTERNO"})
    materializada = next(
        i for i in app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                                   headers=empresa_a["headers"]).json()["items"]
        if i["faena_plataforma_id"] == fp_id)
    r = app_cliente.delete(
        f"{API}/contratos/{contrato_a['id']}/plataformas/{materializada['id']}"
        f"?confirm=true", headers=empresa_a["headers"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PLATAFORMA_HEREDADA"


def test_se_borra_una_plataforma_manual_con_confirmacion(app_cliente, empresa_a,
                                                        contrato_a):
    pid = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/plataformas",
                           headers=empresa_a["headers"],
                           json={"nombre": "PORTAL INTERNO"}).json()["id"]

    r = app_cliente.delete(f"{API}/contratos/{contrato_a['id']}/plataformas/{pid}",
                           headers=empresa_a["headers"])
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "REQUIERE_CONFIRMACION"

    r = app_cliente.delete(
        f"{API}/contratos/{contrato_a['id']}/plataformas/{pid}?confirm=true",
        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["nombre"] == "PORTAL INTERNO"

    nombres = {i["nombre"] for i in app_cliente.get(
        f"{API}/contratos/{contrato_a['id']}/plataformas",
        headers=empresa_a["headers"]).json()["items"]}
    assert "PORTAL INTERNO" not in nombres
    assert nombres == PLATAFORMAS_PELAMBRES, "las heredadas siguen ahí"


def test_solicitar_acceso_fija_las_marcas_que_exige_el_check(app_cliente,
                                                             empresa_a,
                                                             contrato_a):
    """`estado='solicitada'` exige `solicitado_at` (CHECK ck_cplat_solicitud)."""
    heredada = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                               headers=empresa_a["headers"]).json()["items"][0]
    r = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/plataformas/"
        f"{heredada['faena_plataforma_id']}/solicitar-acceso",
        headers=empresa_a["headers"], json={"nota": "pedido por correo"})
    assert r.status_code == 200, r.text
    salida = r.json()
    assert salida["estado"] == "solicitada"
    assert salida["solicitado_at"] is not None
    assert salida["heredadas_materializadas"] == len(PLATAFORMAS_PELAMBRES)

    r = app_cliente.patch(
        f"{API}/contratos/{contrato_a['id']}/plataformas/{salida['id']}",
        headers=empresa_a["headers"], json={"estado": "activa"})
    assert r.status_code == 200, r.text
    assert r.json()["habilitado_at"] is not None
    assert r.json()["solicitado_at"] is not None, "las marcas no se borran"

    r = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/plataformas/{salida['id']}"
        f"/solicitar-acceso", headers=empresa_a["headers"], json={})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "PLATAFORMA_ACTIVA"


# ============================================================================
# Requisitos del contrato (§8.3)
# ============================================================================
def test_los_vinculos_incluyen_plataformas_y_los_fijos(app_cliente, empresa_a,
                                                      contrato_a):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/vinculos",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    tipos = {i["tipo"] for i in items}
    assert tipos == {"plataforma", "arranque", "faena", "otro"}
    plataformas = {i["nombre"] for i in items if i["tipo"] == "plataforma"}
    assert plataformas == PLATAFORMAS_PELAMBRES
    # Los conteos incluyen los base proyectados: EMSIPOR tiene requisitos.
    emsipor = next(i for i in items if i["nombre"] == "EMSIPOR")
    assert emsipor["requisitos"]["emsipor"] > 0


def test_el_listado_mezcla_base_proyectados_y_personalizados(app_cliente,
                                                             empresa_a,
                                                             contrato_a):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/requisitos"
                        f"?page_size=100", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["kpis"]["base"] > 0
    assert cuerpo["kpis"]["personalizados"] == 0
    base = [i for i in cuerpo["items"] if i["origen"] == "base"]
    assert base and all(i["id"] is None and i["editable"] is False for i in base)

    app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                     headers=empresa_a["headers"],
                     json={"titulo": "Plan de Izaje", "ambito": "equipo"})
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/requisitos"
                        f"?page_size=100", headers=empresa_a["headers"])
    propio = next(i for i in r.json()["items"] if i["titulo"] == "Plan de Izaje")
    assert propio["origen"] == "custom"
    assert propio["editable"] is True
    assert propio["id"] is not None


def test_requisito_duplicado_por_titulo_sin_distinguir_mayusculas(
        app_cliente, empresa_a, contrato_a):
    """El índice único usa `lower(titulo)` con NULLS NOT DISTINCT."""
    cuerpo = {"titulo": "Plan de Izaje", "ambito": "equipo",
              "vinculo_tipo": "otro"}
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"], json=cuerpo)
    assert r.status_code == 201, r.text

    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={**cuerpo, "titulo": "  plan DE izaje  "})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "REQUISITO_DUPLICADO"

    # Mismo título en OTRO ámbito sí se admite: el índice incluye el ámbito.
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={**cuerpo, "ambito": "personal"})
    assert r.status_code == 201, r.text


def test_bulk_omite_los_duplicados_en_vez_de_fallar(app_cliente, empresa_a,
                                                    contrato_a):
    """La confirmación de la Carpeta de Arranque repropone lo que ya existe."""
    app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                     headers=empresa_a["headers"],
                     json={"titulo": "Plan de Izaje", "ambito": "equipo"})
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"], json=[
                             {"titulo": "Plan de Izaje", "ambito": "equipo"},
                             {"titulo": "Plan de Rescate", "ambito": "equipo"}])
    assert r.status_code == 201, r.text
    assert r.json()["creados"] == 1
    assert r.json()["omitidos"] == ["Plan de Izaje"]


def test_cargo_id_solo_aplica_a_ambito_personal(app_cliente, empresa_a,
                                                contrato_a):
    cargo = app_cliente.post(f"{API}/cargos", headers=empresa_a["headers"],
                             json={"nombre": "Rigger"}).json()["id"]
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={"titulo": "Curso de Izaje", "ambito": "equipo",
                               "cargo_id": cargo})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "CARGO_FUERA_DE_AMBITO"

    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={"titulo": "Curso de Izaje", "ambito": "personal",
                               "cargo_id": cargo})
    assert r.status_code == 201, r.text
    assert r.json()["cargo_id"] == cargo


def test_vinculo_de_plataforma_exige_la_referencia(app_cliente, empresa_a,
                                                   contrato_a):
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={"titulo": "X", "ambito": "empresa",
                               "vinculo_tipo": "plataforma"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "VINCULO_INVALIDO"

    heredada = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                               headers=empresa_a["headers"]).json()["items"][0]
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={"titulo": "X", "ambito": "empresa",
                               "vinculo_tipo": "plataforma",
                               "vinculo_ref": heredada["faena_plataforma_id"]})
    assert r.status_code == 201, r.text
    assert r.json()["heredadas_materializadas"] == len(PLATAFORMAS_PELAMBRES)
    assert r.json()["vinculo_ref"] is not None


@pytest.fixture
def requisito_base(app_cliente, empresa_a, contrato_a) -> str:
    """Fila persistida con `origen='base'`.

    La API no crea filas base (las proyecta desde las plantillas), pero el modelo
    las admite —`origen='base'` exige `requisito_template_id`— y los endpoints
    tienen la guarda de solo lectura. Se inserta por la base con el tenant fijado
    para poder ejercitarla.
    """
    with worker_session(company_id=empresa_a["company_id"]) as db:
        template_id = db.scalars(
            db.query(RequisitoTemplate.id).filter(
                RequisitoTemplate.ambito == "empresa").limit(1).statement).first()
        r = ContratoRequisito(
            company_id=uuid.UUID(empresa_a["company_id"]),
            contrato_id=uuid.UUID(contrato_a["id"]),
            vinculo_tipo="otro", ambito="empresa", titulo="Requisito maestro",
            origen="base", requisito_template_id=template_id, activo=True)
        db.add(r)
        db.commit()
        return str(r.id)


def test_un_requisito_base_no_se_edita(app_cliente, empresa_a, contrato_a,
                                      requisito_base):
    r = app_cliente.patch(
        f"{API}/contratos/{contrato_a['id']}/requisitos/{requisito_base}",
        headers=empresa_a["headers"], json={"titulo": "Otro"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "REQUISITO_BASE"


def test_un_requisito_base_no_se_borra(app_cliente, empresa_a, contrato_a,
                                      requisito_base):
    r = app_cliente.delete(
        f"{API}/contratos/{contrato_a['id']}/requisitos/{requisito_base}",
        headers=empresa_a["headers"])
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "REQUISITO_BASE"


def test_un_requisito_custom_se_edita_y_se_borra(app_cliente, empresa_a,
                                                 contrato_a):
    rid = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                           headers=empresa_a["headers"],
                           json={"titulo": "Plan de Izaje",
                                 "ambito": "equipo"}).json()["id"]
    r = app_cliente.patch(
        f"{API}/contratos/{contrato_a['id']}/requisitos/{rid}",
        headers=empresa_a["headers"], json={"titulo": "Plan de Izaje v2",
                                            "vigencia_meses": 12})
    assert r.status_code == 200, r.text
    assert r.json()["titulo"] == "Plan de Izaje v2"
    assert r.json()["vigencia_meses"] == 12

    r = app_cliente.delete(
        f"{API}/contratos/{contrato_a['id']}/requisitos/{rid}",
        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text


def test_requisito_retroactivo_instancia_documentos(app_cliente, empresa_a,
                                                    contrato_a):
    """Por defecto un requisito nuevo no toca a los sujetos ya creados."""
    app_cliente.post(f"{API}/equipos", headers=empresa_a["headers"], json={
        "contrato_id": contrato_a["id"], "patente": patente_valida(5),
        "tipo_equipo": "Camión"})

    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         json={"titulo": "Plan de Izaje", "ambito": "equipo"})
    assert r.json()["documentos_creados"] == 0

    r = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/requisitos?aplicar_retroactivo=true",
        headers=empresa_a["headers"],
        json={"titulo": "Plan de Rescate", "ambito": "equipo"})
    assert r.status_code == 201, r.text
    assert r.json()["documentos_creados"] == 1

    r = app_cliente.get(f"{API}/documentos?search=Plan de Rescate",
                        headers=empresa_a["headers"])
    assert r.json()["total"] == 1


# ============================================================================
# Matriz de cumplimiento (§8.4)
# ============================================================================
@pytest.fixture
def contrato_con_dotacion(app_cliente, empresa_a, contrato_a) -> dict:
    """Dos trabajadores con cargos distintos y un equipo."""
    conductor = app_cliente.post(f"{API}/personal", headers=empresa_a["headers"],
                                 json={"contrato_id": contrato_a["id"],
                                       "nombre": "Juan Soto", "rut": rut_valido(31),
                                       "cargo": "Conductor", "es_conductor": True})
    assert conductor.status_code == 201, conductor.text
    admin = app_cliente.post(f"{API}/personal", headers=empresa_a["headers"],
                             json={"contrato_id": contrato_a["id"],
                                   "nombre": "Ana Díaz", "rut": rut_valido(32),
                                   "cargo": "Prevencionista"})
    assert admin.status_code == 201, admin.text
    equipo = app_cliente.post(f"{API}/equipos", headers=empresa_a["headers"],
                              json={"contrato_id": contrato_a["id"],
                                    "patente": patente_valida(9),
                                    "tipo_equipo": "Camión", "marca": "Volvo"})
    assert equipo.status_code == 201, equipo.text
    return {"conductor": conductor.json(), "admin": admin.json(),
            "equipo": equipo.json()}


def test_la_matriz_ordena_columnas_y_es_dispersa(app_cliente, empresa_a,
                                                contrato_a,
                                                contrato_con_dotacion):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/matriz",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["tipo"] == "personal"
    assert m["incluir_opcionales"] is False
    assert m["total_filas"] == 2
    assert m["page"] == 1 and m["total_pages"] == 1

    # Orden determinista: ámbito, obligatorios primero, título alfabético. Se
    # compara con `normalizar` (minúsculas y sin tildes) porque «alfabético» en
    # español no es el orden de code points: con el título crudo, «IRL Mina»
    # quedaría antes de «Inducción» y «Cédula» después de «Certificado».
    orden_ambito = {"empresa": 0, "personal": 1, "equipo": 2, "emsipor": 3}
    claves = [(orden_ambito[c["ambito"]], 0 if c["obligatorio"] else 1,
               normalizar(c["titulo"])) for c in m["columnas"]]
    assert claves == sorted(claves), m["columnas"]

    n = len(m["columnas"])
    for fila in m["filas"]:
        assert 0 <= fila["cumplimiento_pct"] <= 100
        cols = [c["col"] for c in fila["celdas"]]
        assert cols == sorted(cols), "las celdas vienen ordenadas por col"
        assert all(0 <= c < n for c in cols)
        assert len(cols) == len(set(cols))
        for celda in fila["celdas"]:
            assert celda["estado_calc"] is not None, (
                "una celda emitida siempre tiene estado; el hueco se omite")
            assert celda["estado_calc"] in ("ok", "porvenc", "venc", "falta")

    # Dispersa de verdad: el conductor tiene columnas EMSIPOR que la otra no.
    por_sujeto = {f["sujeto_id"]: {c["col"] for c in f["celdas"]}
                  for f in m["filas"]}
    conductor = contrato_con_dotacion["conductor"]["id"]
    otra = contrato_con_dotacion["admin"]["id"]
    assert por_sujeto[conductor] != por_sujeto[otra]
    assert por_sujeto[conductor] > por_sujeto[otra]


def test_la_columna_n_de_la_matriz_es_la_columna_n_del_excel(
        app_cliente, empresa_a, contrato_a, contrato_con_dotacion):
    """Contrato explícito de §8.4: pantalla y exportación comparten el orden."""
    m = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/matriz"
                        f"?page_size=100", headers=empresa_a["headers"]).json()

    r = app_cliente.post(f"{API}/exportaciones", headers=empresa_a["headers"],
                         json={"recurso": "matriz", "formato": "csv",
                               "filtros": {"contrato_id": contrato_a["id"],
                                           "tipo": "personal"}})
    assert r.status_code == 200, r.text
    csv_texto = app_cliente.get(
        r.json()["download_url"][len("http://test"):]).content.decode("utf-8-sig")
    cabecera = csv_texto.splitlines()[0].split(";")

    # Las cuatro primeras columnas del fichero son la identidad del sujeto.
    assert cabecera[:4] == ["Sujeto", "RUT / Patente", "Cargo", "Cumplimiento %"]
    assert cabecera[4:] == [c["titulo"] for c in m["columnas"]]


def test_la_matriz_de_equipos_solo_lleva_equipos(app_cliente, empresa_a,
                                                 contrato_a,
                                                 contrato_con_dotacion):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/matriz?tipo=equipo",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["total_filas"] == 1
    assert m["filas"][0]["sujeto_id"] == contrato_con_dotacion["equipo"]["id"]
    assert {c["ambito"] for c in m["columnas"]} <= {"empresa", "equipo"}


def test_la_matriz_rechaza_cargo_id_con_equipos(app_cliente, empresa_a,
                                                contrato_a):
    cargo = app_cliente.post(f"{API}/cargos", headers=empresa_a["headers"],
                             json={"nombre": "Rigger"}).json()["id"]
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/matriz"
                        f"?tipo=equipo&cargo_id={cargo}",
                        headers=empresa_a["headers"])
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "CARGO_SOLO_PERSONAL"


def test_la_matriz_pagina_por_filas(app_cliente, empresa_a, contrato_a,
                                    contrato_con_dotacion):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/matriz?page_size=1",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    m = r.json()
    assert len(m["filas"]) == 1
    assert m["total_filas"] == 2
    assert m["total_pages"] == 2


def test_la_matriz_refleja_un_documento_aprobado(app_cliente, empresa_a,
                                                 contrato_a,
                                                 contrato_con_dotacion):
    sid = contrato_con_dotacion["admin"]["id"]
    doc = app_cliente.get(f"{API}/documentos?sujeto_id={sid}&es_emsipor=false"
                          f"&page_size=100", headers=empresa_a["headers"]
                          ).json()["items"][0]
    vence = (date.today() + timedelta(days=200)).isoformat()
    app_cliente.patch(f"{API}/documentos/{doc['id']}", headers=empresa_a["headers"],
                      json={"estado": "ok", "vence": vence})

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/matriz",
                        headers=empresa_a["headers"])
    fila = next(f for f in r.json()["filas"] if f["sujeto_id"] == sid)
    columnas = r.json()["columnas"]
    celda = next(c for c in fila["celdas"]
                 if columnas[c["col"]]["titulo"] == doc["titulo"])
    assert celda["estado_calc"] == "ok"
    assert celda["vence"] == vence
    assert fila["cumplimiento_pct"] > 0


# ============================================================================
# Vistas agregadas del contrato
# ============================================================================
@pytest.mark.parametrize("sufijo", ["documentos", "personal", "equipos",
                                    "alertas", "historial"])
def test_las_vistas_del_contrato_usan_la_envoltura_estandar(
        app_cliente, empresa_a, contrato_a, contrato_con_dotacion, sufijo):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/{sufijo}",
                        headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    assert set(r.json()) >= {"items", "page", "page_size", "total", "total_pages"}


def test_stats_del_contrato(app_cliente, empresa_a, contrato_a,
                            contrato_con_dotacion):
    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}",
                        headers=empresa_a["headers"])
    stats = r.json()["stats"]
    assert stats["personal"] == {"total": 2, "acreditados": 0}
    assert stats["equipos"] == {"total": 1, "acreditados": 0}
    assert stats["docs_empresa"]["total"] > 0
    assert stats["cumplimiento_pct"] == 0
    assert stats["alertas_activas"] == 0


# ============================================================================
# Importación de equipos al contrato
# ============================================================================
def test_importar_equipos_copia_la_flota_y_es_idempotente(
        app_cliente, empresa_a, contrato_a, faena_pelambres):
    eq = app_cliente.post(f"{API}/equipos", headers=empresa_a["headers"], json={
        "contrato_id": contrato_a["id"], "patente": patente_valida(91),
        "tipo_equipo": "Camión", "marca": "Volvo", "modelo": "FH"}).json()
    otro = crear_contrato(app_cliente, empresa_a, faena_pelambres["id"],
                          nombre="Contrato Flota", codigo="FLOTA-01")

    r = app_cliente.post(f"{API}/contratos/{otro['id']}/equipos/importar",
                         headers=empresa_a["headers"],
                         json={"sujetos_ids": [eq["id"]]})
    assert r.status_code == 200, r.text
    assert r.json()["importados"] == 1
    assert r.json()["documentos_creados"] > 0

    r = app_cliente.post(f"{API}/contratos/{otro['id']}/equipos/importar",
                         headers=empresa_a["headers"],
                         json={"sujetos_ids": [eq["id"]]})
    assert r.json()["importados"] == 0, "la patente ya activa no se duplica"


# ============================================================================
# Vínculo 'faena' (Documentos de Faena, C8)
# ============================================================================
def test_requisito_faena_se_crea_filtra_y_aparece_en_vinculos(
        app_cliente, empresa_a, contrato_a):
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/requisitos",
                         headers=empresa_a["headers"],
                         params={"aplicar_retroactivo": "true"},
                         json={"vinculo_tipo": "faena", "ambito": "empresa",
                               "titulo": "Estándar de vehículos livianos",
                               "obligatorio": True})
    assert r.status_code == 201, r.text
    assert r.json()["vinculo_tipo"] == "faena"
    assert r.json()["documentos_creados"] >= 1

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/requisitos",
                        headers=empresa_a["headers"],
                        params={"vinculo_tipo": "faena", "page_size": 100})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1 and items[0]["titulo"] == "Estándar de vehículos livianos"

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/vinculos",
                        headers=empresa_a["headers"])
    tipos = {v["tipo"] for v in r.json()["items"]}
    assert "faena" in tipos, "el selector debe ofrecer Documentos de Faena"


# ============================================================================
# Correos del contrato (C22)
# ============================================================================
def _espiar_envios(monkeypatch):
    import app.services.jobs as jobs
    envios = []
    monkeypatch.setattr(
        jobs, "enqueue", lambda nombre, **kw: envios.append((nombre, kw)))
    return envios


def test_mails_envio_directo_y_valida_entradas(
        app_cliente, empresa_a, contrato_a, monkeypatch):
    envios = _espiar_envios(monkeypatch)
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/mails",
                         headers=empresa_a["headers"],
                         json={"plantilla": "resumen", "para": "jefe@faena.cl"})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["modo"] == "directo" and cuerpo["enviados"] == 1
    assert contrato_a["nombre"] in cuerpo["asunto"]
    assert envios == [("enviar_email", {"to_email": "jefe@faena.cl",
                                       "subject": cuerpo["asunto"],
                                       "html_body": envios[0][1]["html_body"]})]

    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/mails",
                         headers=empresa_a["headers"],
                         json={"plantilla": "inexistente", "para": "jefe@faena.cl"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "PLANTILLA_INVALIDA"

    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/mails",
                         headers=empresa_a["headers"],
                         json={"plantilla": "resumen", "para": "no-es-correo"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "CORREO_INVALIDO"

    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/mails",
                         headers=empresa_a["headers"],
                         json={"plantilla": "invitacion"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "FALTA_DESTINATARIO"


def test_mails_difusion_llega_a_responsables(
        app_cliente, empresa_a, contrato_a, monkeypatch):
    envios = _espiar_envios(monkeypatch)
    r = app_cliente.post(f"{API}/contratos/{contrato_a['id']}/mails",
                         headers=empresa_a["headers"],
                         json={"plantilla": "semanal"})
    assert r.status_code == 200, r.text
    cuerpo = r.json()
    assert cuerpo["modo"] == "difusion" and cuerpo["enviados"] >= 1
    destinos = {kw["to_email"] for _, kw in envios}
    assert "alfa@empresa.cl" in destinos


# ============================================================================
# Marcar documentos como subidos a la plataforma (C21)
# ============================================================================
def test_marcar_subida_registra_en_historial(app_cliente, empresa_a, contrato_a):
    plat = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/plataformas",
                           headers=empresa_a["headers"]).json()["items"][0]
    # Sin materializar el id propio es nulo: se usa la ref de faena.
    pid = plat["faena_plataforma_id"] or plat["id"]

    r = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/plataformas/{pid}/subida",
        headers=empresa_a["headers"], json={})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["plataforma"] == plat["nombre"]

    r = app_cliente.get(f"{API}/contratos/{contrato_a['id']}/historial",
                        headers=empresa_a["headers"],
                        params={"modulo": "plataformas", "page_size": 5})
    assert r.status_code == 200, r.text
    descripciones = [h["descripcion"] for h in r.json()["items"]]
    assert any(plat["nombre"] in d and "ubido" in d for d in descripciones)

    r = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/plataformas/"
        "00000000-0000-0000-0000-000000000000/subida",
        headers=empresa_a["headers"], json={})
    assert r.status_code == 404


# ============================================================================
# Pruebas Día 8 (Slice 2): Mandante libre, Autocompletado y Vistas Agrupadas
# ============================================================================
def test_contrato_mandante_propio_y_fallback(app_cliente, empresa_a, faena_pelambres):
    # 1. Contrato con mandante libre
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Contrato Candelaria", "codigo": "LUNDIN-01",
        "faena_id": faena_pelambres["id"],
        "mandante": "Lundin Mining",
        "fecha_inicio": date.today().isoformat()})
    assert r.status_code == 201, r.text
    c1 = r.json()
    assert c1["mandante"] == "Lundin Mining"

    # Verificar en detalle
    r = app_cliente.get(f"{API}/contratos/{c1['id']}", headers=empresa_a["headers"])
    assert r.status_code == 200
    assert r.json()["mandante"] == "Lundin Mining"

    # 2. Contrato sin mandante (fallback a faena)
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Contrato Pelambres Base", "codigo": "PEL-BASE-01",
        "faena_id": faena_pelambres["id"],
        "fecha_inicio": date.today().isoformat()})
    assert r.status_code == 201, r.text
    c2 = r.json()
    assert c2["mandante"] == faena_pelambres["mandante"]

    # 3. Modificar mandante con patch
    r = app_cliente.patch(f"{API}/contratos/{c2['id']}", headers=empresa_a["headers"], json={
        "mandante": "Antofagasta Minerals"
    })
    assert r.status_code == 200, r.text
    assert r.json()["mandante"] == "Antofagasta Minerals"


def test_listar_mandantes_autocompletado(app_cliente, empresa_a, faena_pelambres):
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Contrato Prueba Mandante", "codigo": "AUTO-MAND-01",
        "faena_id": faena_pelambres["id"],
        "mandante": "BHP Billiton",
        "fecha_inicio": date.today().isoformat()})
    assert r.status_code == 201

    r = app_cliente.get(f"{API}/contratos/mandantes", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert "BHP Billiton" in items


def test_contratos_agrupado_por_mandante(app_cliente, empresa_a, contrato_a, faena_pelambres):
    # Crear un contrato con mandante explícito
    r = app_cliente.post(f"{API}/contratos", headers=empresa_a["headers"], json={
        "nombre": "Contrato Agrupado Test", "codigo": "AGR-TEST-01",
        "faena_id": faena_pelambres["id"],
        "mandante": "Anglo American",
        "fecha_inicio": date.today().isoformat()})
    assert r.status_code == 201

    r = app_cliente.get(f"{API}/contratos/agrupado?por=mandante", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    grupos = r.json()
    assert isinstance(grupos, list)
    mandantes_encontrados = [g["mandante"] for g in grupos]
    assert "Anglo American" in mandantes_encontrados
    anglo = next(g for g in grupos if g["mandante"] == "Anglo American")
    assert anglo["contratos_total"] >= 1
    assert "personal" in anglo
    assert "equipos" in anglo
    assert "faenas" in anglo
    assert len(anglo["contratos"]) >= 1


def test_faenas_agrupado(app_cliente, empresa_a, contrato_a):
    r = app_cliente.get(f"{API}/faenas/agrupado", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    faenas = r.json()
    assert isinstance(faenas, list)
    assert len(faenas) > 0
    f = faenas[0]
    assert "faena_id" in f
    assert "nombre" in f
    assert "contratos_total" in f
    assert "cumplimiento_pct" in f
    assert "personal" in f
    assert "equipos" in f
    assert "contratos" in f


def test_crear_faena_no_integrada_y_asociar_contrato(app_cliente, empresa_a):
    """[Req 4] Creación de faena no integrada y asociación directa a nuevo contrato."""
    r_faena = app_cliente.post(
        f"{API}/faenas",
        headers=empresa_a["headers"],
        json={"nombre": "Planta Coronel Test QA", "mandante": "Mandante QA Test"}
    )
    assert r_faena.status_code == 201, r_faena.text
    faena_data = r_faena.json()
    faena_id = faena_data["id"]
    assert faena_data["nombre"] == "Planta Coronel Test QA"
    assert faena_data["mandante"] == "Mandante QA Test"

    r_contrato = app_cliente.post(
        f"{API}/contratos",
        headers=empresa_a["headers"],
        json={
            "nombre": "Contrato Planta Coronel QA",
            "faena_id": faena_id,
            "mandante": "Mandante QA Test",
            "renovacion_automatica": False,
        }
    )
    assert r_contrato.status_code == 201, r_contrato.text
    contrato_data = r_contrato.json()
    assert contrato_data["faena"]["id"] == faena_id
    assert contrato_data["faena"]["nombre"] == "Planta Coronel Test QA"



# ============================================================================
# Requisitos en plataforma heredada (Día 3 - Req 13)
# ============================================================================
def test_requisitos_en_plataforma_heredada_materializa_y_crea(app_cliente, empresa_a, faena_pelambres):
    c = crear_contrato(app_cliente, empresa_a, faena_pelambres['id'])
    r = app_cliente.get(f"{API}/contratos/{c['id']}/plataformas", headers=empresa_a["headers"])
    assert r.status_code == 200
    plat_heredada = r.json()["items"][0]
    assert plat_heredada["id"] is None
    fp_id = plat_heredada["faena_plataforma_id"]
    assert fp_id is not None

    r_add = app_cliente.post(
        f"{API}/contratos/{c['id']}/plataformas/{fp_id}/requisitos",
        headers=empresa_a["headers"],
        json={"ambito": "personal", "titulo": "Requisito Plataforma Heredada", "obligatorio": True}
    )
    assert r_add.status_code == 201, r_add.text
    res = r_add.json()
    assert res["titulo"] == "Requisito Plataforma Heredada"
    assert res["heredadas_materializadas"] > 0


# ============================================================================
# Alertas IA por área y segmentación (Día 4 - Req 5 y Req 6)
# ============================================================================
def test_alertas_ia_nuevos_endpoints_config_y_areas(app_cliente, empresa_a, contrato_a):
    cid = contrato_a["id"]
    # 1. GET inicial: default 30 días anticipación, 5 días faltantes, 6 áreas base
    r = app_cliente.get(f"{API}/contratos/{cid}/alertas-ia", headers=empresa_a["headers"])
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["anticipacion_dias"] == 30
    assert data["faltantes_dias"] == 5
    assert len(data["areas"]) == 6
    assert any(a["id"] == "seg" and a["nombre"] == "Seguridad" for a in data["areas"])
    assert len(data["grupos"]) >= 5
    assert len(data["requisitos"]) > 0

    # 2. PUT: Modificar anticipación a 45d, faltantes a 7d, agregar nueva área y asignaciones
    nueva_area = {
        "id": "medio_ambiente",
        "nombre": "Medio Ambiente",
        "color": "#059669",
        "bg": "#d1fae5",
        "encargados": [{"nombre": "Claudio Bravo", "email": "claudio.bravo@empresa.cl"}]
    }
    payload = {
        "anticipacion_dias": 45,
        "faltantes_dias": 7,
        "mail": True,
        "wa": False,
        "cc_acreditaciones": True,
        "areas": data["areas"] + [nueva_area],
        "asignaciones": {"Cédula de Identidad": "rrhh", "Programa de Trabajo SSO": "medio_ambiente"}
    }
    r = app_cliente.put(f"{API}/contratos/{cid}/alertas-ia", headers=empresa_a["headers"], json=payload)
    assert r.status_code == 200, r.text
    actualizado = r.json()
    assert actualizado["anticipacion_dias"] == 45
    assert actualizado["faltantes_dias"] == 7
    assert len(actualizado["areas"]) == 7
    assert any(a["id"] == "medio_ambiente" for a in actualizado["areas"])
    assert actualizado["asignaciones"]["Cédula de Identidad"] == "rrhh"

    # Verificar sincronización con alerta_anticipacion_dias en contrato
    r_c = app_cliente.get(f"{API}/contratos/{cid}", headers=empresa_a["headers"])
    assert r_c.json()["alerta_anticipacion_dias"] == 45

    # 3. POST /alertas-ia/enviar: disparo de alertas segmentadas por área
    r_envio = app_cliente.post(f"{API}/contratos/{cid}/alertas-ia/enviar", headers=empresa_a["headers"])
    assert r_envio.status_code == 200, r_envio.text
    envio_res = r_envio.json()
    assert envio_res["ok"] is True
    assert "envios_por_area" in envio_res
    assert len(envio_res["envios_por_area"]) >= 6


def test_compartir_contrato_invita_y_notifica(
    app_cliente, empresa_a, contrato_a, monkeypatch
):
    """POST /contratos/{id}/compartir crea o asigna usuario y encola correo sin errores."""
    from app.services.platform import jobs

    enviados = []
    monkeypatch.setattr(jobs, "enqueue", lambda nombre, **kw: enviados.append((nombre, kw)))

    r = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/compartir",
        headers=empresa_a["headers"],
        json={"email": "nuevo.rrhh@empresa.cl", "nombre": "Nuevo RRHH", "role": "rrhh"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["rol_contrato"] == "rrhh"
    assert len(enviados) == 1
    assert enviados[0][0] == "enviar_email"
    assert enviados[0][1]["to_email"] == "nuevo.rrhh@empresa.cl"

    # Re-asignar usuario existente usa el canal de notificación sin KeyError/TypeError.
    r2 = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/compartir",
        headers=empresa_a["headers"],
        json={"email": "nuevo.rrhh@empresa.cl", "role": "adc"},
    )
    assert r2.status_code == 200, r2.text
    assert len(enviados) == 2


def test_compartir_rechaza_role_admin_y_no_expone_dev_clave(
    app_cliente, empresa_a, empresa_b, contrato_a, monkeypatch
):
    from app.services.platform import jobs
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **kw: None)

    for rol_invalido in ("admin", "company", "superadmin"):
        r_bad = app_cliente.post(
            f"{API}/contratos/{contrato_a['id']}/compartir",
            headers=empresa_a["headers"],
            json={"email": f"escalar.{rol_invalido}@empresa.cl", "role": rol_invalido},
        )
        assert r_bad.status_code == 400, r_bad.text
        assert r_bad.json()["error"]["code"] == "ROL_INVALIDO"

    r_ok = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/compartir",
        headers=empresa_a["headers"],
        json={"email": "sin.clave@empresa.cl", "nombre": "Sin Clave", "role": "rrhh"},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert "_dev_clave" not in r_ok.json()

    r_cross = app_cliente.post(
        f"{API}/contratos/{contrato_a['id']}/compartir",
        headers=empresa_a["headers"],
        json={"email": empresa_b["email"], "role": "rrhh"},
    )
    assert r_cross.status_code == 409, r_cross.text
    assert r_cross.json()["error"]["code"] == "EMAIL_EN_USO"


def test_faenas_rls_usa_is_local_sin_fuga_de_pool(app_cliente, empresa_a):
    import sqlalchemy as sa
    from app.database import engine

    r = app_cliente.post(
        f"{API}/faenas",
        headers=empresa_a["headers"],
        json={"nombre": "Faena Segura R04", "mandante": "Mandante R04", "grupo": "Otra"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["nombre"] == "Faena Segura R04"

    with engine.connect() as conn:
        valor = conn.scalar(sa.text("SELECT current_setting('app.is_admin', true)"))
        assert valor in (None, "", "false")


def test_titulos_tabulares_xlsx_multihoja():
    """Planillas multihoja omiten la portada Campo/Valor y combinan hojas con encabezado."""
    import io
    from openpyxl import Workbook
    from app.services.platform.tasks import _titulos_tabulares

    wb = Workbook()
    ws0 = wb.active
    ws0.title = "Resumen_Contrato"
    ws0.append(["Campo", "Valor"])
    ws0.append(["Mandante", "Minera Los Andes S.A."])

    ws1 = wb.create_sheet("Requisitos_Empresa")
    ws1.append(["Código", "Documento", "Obligatorio"])
    ws1.append(["EMP-01", "Certificado F30 DT", "Sí"])

    ws2 = wb.create_sheet("Requisitos_Equipos")
    ws2.append(["Código", "Documento", "Obligatorio"])
    ws2.append(["EQP-01", "Seguro Obligatorio SOAP", "Sí"])

    buf = io.BytesIO()
    wb.save(buf)
    res = _titulos_tabulares(buf.getvalue(), "matriz_multihoja.xlsx")
    assert res == ["Certificado F30 DT", "Seguro Obligatorio SOAP"]


def test_requisitos_terreno_crud_y_alerta_antiguedad(app_cliente, empresa_a,
                                                     contrato_a):
    """CRUD de requisitos de terreno por contrato, alertas maxAge y persistencia con Alertas IA."""
    cid = contrato_a["id"]
    hdrs = empresa_a["headers"]

    # 1. GET inicial siembra catálogo y sin reglas maxAge no dispara alertas
    r0 = app_cliente.get(f"{API}/contratos/{cid}/requisitos-terreno", headers=hdrs)
    assert r0.status_code == 200, r0.text
    inicial = r0.json()
    assert isinstance(inicial["items"], list)
    assert inicial["total_alertas"] == 0

    # Crear equipo antiguo en el contrato
    pat = patente_valida(77)
    r_eq = app_cliente.post(f"{API}/equipos", headers=hdrs, json={
        "contrato_id": cid,
        "patente": pat,
        "tipo_equipo": "Camioneta",
        "anio": date.today().year - 10,
    })
    assert r_eq.status_code == 201, r_eq.text

    # 2. POST regla general (txt) -> informativo, 0 alertas
    r_txt = app_cliente.post(f"{API}/contratos/{cid}/requisitos-terreno", headers=hdrs, json={
        "tipo": "txt",
        "texto": "Baliza estroboscópica obligatoria",
        "ambito": "equipo",
    })
    assert r_txt.status_code == 201, r_txt.text
    regla_txt = r_txt.json()["item"]
    assert regla_txt["impacto"] == "informativo"
    assert r_txt.json()["total_alertas"] == 0

    # 3. POST regla maxAge=5 -> detecta el equipo de 10 años
    r_age = app_cliente.post(f"{API}/contratos/{cid}/requisitos-terreno", headers=hdrs, json={
        "tipo": "maxAge",
        "max_anios": 5,
    })
    assert r_age.status_code == 201, r_age.text
    age_data = r_age.json()
    regla_age = age_data["item"]
    assert regla_age["impacto"] == "genera_alertas"
    assert age_data["total_alertas"] == 1
    assert age_data["alertas_antiguedad"][0]["patente"] == pat
    assert age_data["alertas_antiguedad"][0]["edad"] == 10

    # 4. PATCH maxAge=15 -> desaparece la alerta; PATCH txt actualiza texto
    r_p1 = app_cliente.patch(
        f"{API}/contratos/{cid}/requisitos-terreno/{regla_age['id']}",
        headers=hdrs,
        json={"max_anios": 15},
    )
    assert r_p1.status_code == 200, r_p1.text
    assert r_p1.json()["item"]["max_anios"] == 15
    assert r_p1.json()["total_alertas"] == 0

    r_p2 = app_cliente.patch(
        f"{API}/contratos/{cid}/requisitos-terreno/{regla_txt['id']}",
        headers=hdrs,
        json={"texto": "Baliza LED ámbar obligatoria"},
    )
    assert r_p2.status_code == 200, r_p2.text
    assert r_p2.json()["item"]["texto"] == "Baliza LED ámbar obligatoria"

    # 5. PUT /alertas-ia conserva requisitos_terreno en alertas_config
    cfg_ia = app_cliente.get(f"{API}/contratos/{cid}/alertas-ia", headers=hdrs).json()
    r_ia = app_cliente.put(f"{API}/contratos/{cid}/alertas-ia", headers=hdrs, json={
        "anticipacion_dias": 20,
        "faltantes_dias": 4,
        "mail": True,
        "wa": True,
        "cc_acreditaciones": False,
        "areas": cfg_ia["areas"],
        "asignaciones": cfg_ia["asignaciones"],
    })
    assert r_ia.status_code == 200, r_ia.text

    r_after = app_cliente.get(f"{API}/contratos/{cid}/requisitos-terreno", headers=hdrs)
    assert r_after.status_code == 200, r_after.text
    ids_after = {r["id"] for r in r_after.json()["items"]}
    assert regla_txt["id"] in ids_after
    assert regla_age["id"] in ids_after

    # 6. DELETE de todas las reglas deja lista vacía sin volver a sembrar
    for r_item in r_after.json()["items"]:
        r_del = app_cliente.delete(
            f"{API}/contratos/{cid}/requisitos-terreno/{r_item['id']}",
            headers=hdrs,
        )
        assert r_del.status_code == 200, r_del.text

    r_vacio = app_cliente.get(f"{API}/contratos/{cid}/requisitos-terreno", headers=hdrs)
    assert r_vacio.status_code == 200, r_vacio.text
    assert r_vacio.json()["items"] == []
    assert r_vacio.json()["total_alertas"] == 0


def test_unidades_negocio_crud_jerarquia_y_sync_usuarios(
    app_cliente, empresa_a, contrato_a, monkeypatch
):
    """CRUD de unidades de negocio (Fase 4.1): niveles, cascada de nombre y sync con users.unidad_negocio."""
    from app.services.platform import email as email_mod

    monkeypatch.setattr(email_mod, "enviar_invitacion", lambda **kw: None)
    hdrs = empresa_a["headers"]

    # 1. GET inicial devuelve las 7 unidades base con 3 niveles por defecto
    r0 = app_cliente.get(f"{API}/company/unidades-negocio", headers=hdrs)
    assert r0.status_code == 200, r0.text
    base = r0.json()["items"]
    assert len(base) >= 7
    assert len(base[0]["niveles"]) == 3

    # 2. POST crea unidad personalizada y permite asignarla a un contrato
    r_new = app_cliente.post(
        f"{API}/company/unidades-negocio",
        headers=hdrs,
        json={"nombre": "Logística Norte", "color": "#059669"},
    )
    assert r_new.status_code == 201, r_new.text
    uid = r_new.json()["item"]["id"]
    assert r_new.json()["item"]["es_base"] is False

    r_asig = app_cliente.patch(
        f"{API}/contratos/{contrato_a['id']}",
        headers=hdrs,
        json={"unidad_negocio": "Logística Norte"},
    )
    assert r_asig.status_code == 200, r_asig.text
    assert r_asig.json()["unidad_negocio"] == "Logística Norte"

    # 3. PUT renombra, reordena niveles y agrega persona (crea usuario con unidad_negocio)
    niveles = r_new.json()["item"]["niveles"]
    niveles_edit = [
        {
            "id": niveles[1]["id"],
            "nombre": "Gerencia Operaciones",
            "rol": "editor",
            "acceso_automatico": True,
            "personas": [
                {"nombre": "Sofía Gerente", "email": "sofia.gerente@logistica.cl"}
            ],
        },
        {
            "id": niveles[0]["id"],
            "nombre": "Supervisión Terreno",
            "rol": "visor",
            "acceso_automatico": False,
            "personas": [],
        },
    ]
    r_put = app_cliente.put(
        f"{API}/company/unidades-negocio/{uid}",
        headers=hdrs,
        json={"nombre": "Logística Atacama", "niveles": niveles_edit},
    )
    assert r_put.status_code == 200, r_put.text
    put_data = r_put.json()
    assert put_data["item"]["nombre"] == "Logística Atacama"
    assert [n["orden"] for n in put_data["item"]["niveles"]] == [1, 2]
    assert put_data["item"]["contratos"][0]["id"] == contrato_a["id"]
    assert any(inv["email"] == "sofia.gerente@logistica.cl" for inv in put_data["invitados"])

    # Verificar cascada en contrato y sync en usuarios
    r_ct = app_cliente.get(f"{API}/contratos/{contrato_a['id']}", headers=hdrs)
    assert r_ct.json()["unidad_negocio"] == "Logística Atacama"
    r_us = app_cliente.get(f"{API}/company/usuarios?page_size=100", headers=hdrs)
    sofia = next(
        (u for u in r_us.json()["items"] if u["email"] == "sofia.gerente@logistica.cl"),
        None,
    )
    assert sofia is not None
    assert sofia["unidad_negocio"] == "Logística Atacama"

    # 4. DELETE bloqueado en unidad base, permitido en personalizada con limpieza de contratos
    r_del_base = app_cliente.delete(
        f"{API}/company/unidades-negocio/{base[0]['id']}",
        headers=hdrs,
    )
    assert r_del_base.status_code == 400
    assert r_del_base.json()["error"]["code"] == "UNIDAD_BASE_PROTEGIDA"

    r_del = app_cliente.delete(
        f"{API}/company/unidades-negocio/{uid}",
        headers=hdrs,
    )
    assert r_del.status_code == 200, r_del.text
    r_ct2 = app_cliente.get(f"{API}/contratos/{contrato_a['id']}", headers=hdrs)
    assert r_ct2.json()["unidad_negocio"] is None


def test_agentes_enviar_mensaje_y_listar(app_cliente, empresa_a, contrato_a):
    """POST /contratos/{id}/agentes/mensaje registra intervención y GET /agentes la devuelve."""
    hdrs = empresa_a["headers"]
    cid = contrato_a["id"]

    r_per = app_cliente.post(
        f"{API}/personal",
        headers=hdrs,
        json={
            "contrato_id": cid,
            "nombre": "Pedro Operador",
            "rut": rut_valido(88),
            "cargo": "Operador",
        },
    )
    assert r_per.status_code == 201, r_per.text
    sid = r_per.json()["id"]

    r_msg = app_cliente.post(
        f"{API}/contratos/{cid}/agentes/mensaje",
        headers=hdrs,
        json={"sujeto_id": sid, "mensaje": "Por favor envía tu examen psicosensotécnico."},
    )
    assert r_msg.status_code == 201, r_msg.text
    assert r_msg.json()["sujeto_id"] == sid

    r_get = app_cliente.get(f"{API}/contratos/{cid}/agentes", headers=hdrs)
    assert r_get.status_code == 200, r_get.text
    assert any(
        "examen psicosensotécnico" in c["mensaje_usuario"]
        for c in r_get.json()["conversaciones"]
    )


def test_unidades_negocio_sincroniza_rol_y_materializa_al_crear_contrato(
    app_cliente, empresa_a, faena_pelambres, monkeypatch
):
    """Materializa encargados al crear el primer contrato de la unidad y sincroniza su rol al editar niveles."""
    from app.routers.platform import company as company_mod
    from app.services.platform import email as email_mod

    enviados = []
    monkeypatch.setattr(email_mod, "enviar_invitacion", lambda **kw: enviados.append(kw))
    monkeypatch.setattr(company_mod, "enviar_invitacion", lambda **kw: enviados.append(kw))
    hdrs = empresa_a["headers"]

    r_new = app_cliente.post(
        f"{API}/company/unidades-negocio",
        headers=hdrs,
        json={"nombre": "Unidad Diferida", "color": "#7C3AED"},
    )
    assert r_new.status_code == 201, r_new.text
    uid = r_new.json()["item"]["id"]
    lv0 = r_new.json()["item"]["niveles"][0]

    # Asignar persona cuando la unidad aún no tiene contratos
    r_put1 = app_cliente.put(
        f"{API}/company/unidades-negocio/{uid}",
        headers=hdrs,
        json={
            "niveles": [
                {
                    "id": lv0["id"],
                    "nombre": lv0["nombre"],
                    "rol": "editor",
                    "acceso_automatico": True,
                    "personas": [
                        {"nombre": "Carlos Encargado", "email": "carlos.diferido@empresa.cl"}
                    ],
                }
            ]
        },
    )
    assert r_put1.status_code == 200, r_put1.text
    assert r_put1.json()["invitados"] == []

    # Al crear el contrato en esa unidad se materializa la cuenta como contract_admin
    r_ct = app_cliente.post(
        f"{API}/contratos",
        headers=hdrs,
        json={
            "nombre": "Contrato Unidad Diferida",
            "faena_id": faena_pelambres["id"],
            "unidad_negocio": "Unidad Diferida",
        },
    )
    assert r_ct.status_code == 201, r_ct.text
    assert any(e["to_email"] == "carlos.diferido@empresa.cl" for e in enviados)

    r_us1 = app_cliente.get(f"{API}/company/usuarios?page_size=100", headers=hdrs)
    carlos = next(u for u in r_us1.json()["items"] if u["email"] == "carlos.diferido@empresa.cl")
    assert carlos["role"] == "contract_admin"
    assert carlos["unidad_negocio"] == "Unidad Diferida"

    # Cambiar nivel de editor a visor sincroniza el rol del usuario existente
    r_put2 = app_cliente.put(
        f"{API}/company/unidades-negocio/{uid}",
        headers=hdrs,
        json={
            "niveles": [
                {
                    "id": lv0["id"],
                    "nombre": lv0["nombre"],
                    "rol": "visor",
                    "acceso_automatico": True,
                    "personas": [
                        {"nombre": "Carlos Encargado", "email": "carlos.diferido@empresa.cl"}
                    ],
                }
            ]
        },
    )
    assert r_put2.status_code == 200, r_put2.text
    r_us2 = app_cliente.get(f"{API}/company/usuarios?page_size=100", headers=hdrs)
    carlos2 = next(u for u in r_us2.json()["items"] if u["email"] == "carlos.diferido@empresa.cl")
    assert carlos2["role"] == "visor"





