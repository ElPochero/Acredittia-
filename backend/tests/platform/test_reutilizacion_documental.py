"""Día 2, Slice 2: multi-asignación a contratos y reutilización documental.



Feedback 17-10 puntos 1 y 2: una persona (mismo RUT normalizado) puede estar



activa en varios contratos y —al importarla— los documentos obligatorios



VIGENTES que ya tiene en otros contratos quedan ligados y validados en el



nuevo registro sin volver a subir el archivo.



"""



import pytest



from datetime import date, timedelta



from tests.conftest import API, crear_contrato, subir_archivo



CONTENIDO = b"%PDF-1.4 cedula de prueba "



@pytest.fixture



def dos_contratos(app_cliente, empresa_a, faenas):



    f = next(f for f in faenas if f["nombre"] == "Los Pelambres")



    c1 = crear_contrato(app_cliente, empresa_a, f["id"], nombre="Contrato Uno")



    c2 = crear_contrato(app_cliente, empresa_a, f["id"], nombre="Contrato Dos")



    return c1, c2



def _alta(app_cliente, empresa, contrato_id, nombre="Ana Torres",



          rut="19.112.466-9") -> dict:



    r = app_cliente.post(f"{API}/personal", headers=empresa["headers"], json={



        "contrato_id": contrato_id, "nombre": nombre, "rut": rut})



    assert r.status_code == 201, r.text



    return r.json()



def _docs(app_cliente, empresa, sujeto_id) -> list[dict]:



    r = app_cliente.get(f"{API}/personal/{sujeto_id}", headers=empresa["headers"])



    assert r.status_code == 200, r.text



    return r.json()["documentos"]



def _sdc(titulo: str) -> str:



    return titulo.lower().replace("é", "e").replace("ú", "u")



def _cedula_vigente(app_cliente, empresa, sujeto_id) -> dict:



    """Sube la cédula (u otro obligatorio si no existe) y la marca vigente.



    El revisor IA simulado es determinista por (contenido, nombre) y borra el



    archivo ante `con_errores`: se iteran variantes hasta un veredicto limpio,



    igual que hacen las bases del suite para forzar veredictos.



    """



    docs = _docs(app_cliente, empresa, sujeto_id)



    ced = next((d for d in docs if "cedula" in _sdc(d["titulo"])



                and d["obligatorio"]), None)



    if ced is None:



        ced = next(d for d in docs if d["obligatorio"])



    for i in range(30):



        salida = subir_archivo(app_cliente, empresa, ced["id"],



                               filename=f"cedula-{i}.pdf",



                               contenido=CONTENIDO + bytes([i]))



        job = salida["ia_review"]["job_id"]



        review = app_cliente.get(f"{API}/ia/revisiones/{job}",



                                 headers=empresa["headers"]).json()



        if review["resultado"] != "con_errores":



            break



    else:



        pytest.fail("la IA simulada rechazó todas las variantes del archivo")



    r = app_cliente.patch(f"{API}/documentos/{ced['id']}",



                          headers=empresa["headers"],



                          json={"estado": "ok",



                                "vence": (date.today() + timedelta(days=365)).isoformat()})



    assert r.status_code == 200, r.text



    salida = r.json()



    assert salida["archivos_count"] == 1,  "el documento vigente debe conservar su archivo tras la revisión IA"



    return salida



def test_importar_reutiliza_la_cedula_vigente_en_el_segundo_contrato(



        app_cliente, empresa_a, dos_contratos):



    c1, c2 = dos_contratos



    s1 = _alta(app_cliente, empresa_a, c1["id"])["id"]



    ced1 = _cedula_vigente(app_cliente, empresa_a, s1)



    r = app_cliente.post(f"{API}/contratos/{c2['id']}/personal/importar",



                         headers=empresa_a["headers"],



                         json={"sujetos_ids": [s1]})



    assert r.status_code == 200, r.text



    cuerpo = r.json()



    assert cuerpo["importados"] == 1



    assert cuerpo["documentos_reutilizados"] >= 1



    # La persona en el contrato nuevo



    r = app_cliente.get(f"{API}/contratos/{c2['id']}/personal",



                        headers=empresa_a["headers"],



                        params={"search": "1911246"})



    filas = [x for x in r.json()["items"] if _sdc(x["nombre"]).startswith("ana")]



    assert len(filas) == 1, r.text



    s2 = filas[0]["id"]



    # La cédula del contrato 2 queda ligada y validada, SIN nueva subida



    ced2 = next(d for d in _docs(app_cliente, empresa_a, s2)



                if _sdc(d["titulo"]) == _sdc(ced1["titulo"]))



    assert ced2["estado"] == "ok"



    assert ced2["estado_calc"] in ("ok", "porvenc", "venc")



    assert ced2["vence"] == ced1["vence"]



    assert ced2["archivos_count"] == 1



    assert ced2["archivos"][0]["size_bytes"] == ced1["archivos"][0]["size_bytes"]



    # El archivo vive con otro blob_path: una copia server-side, no una subida.



    assert ced2["archivos"][0]["id"] != ced1["archivos"][0]["id"]



def test_importar_esta_persona_en_dos_contratos_es_idempotente(



        app_cliente, empresa_a, dos_contratos):



    c1, c2 = dos_contratos



    s1 = _alta(app_cliente, empresa_a, c1["id"])["id"]



    _cedula_vigente(app_cliente, empresa_a, s1)



    r = app_cliente.post(f"{API}/contratos/{c2['id']}/personal/importar",



                         headers=empresa_a["headers"], json={"sujetos_ids": [s1]})



    assert r.json()["importados"] == 1



    r = app_cliente.post(f"{API}/contratos/{c2['id']}/personal/importar",



                         headers=empresa_a["headers"], json={"sujetos_ids": [s1]})



    assert r.json()["importados"] == 0



    assert r.status_code == 200, r.text



def test_importar_con_blob_fuente_inexistente_no_rompe_la_importacion(



        app_cliente, empresa_a, dos_contratos, monkeypatch):



    """Los datos semilla pueden marcar documentos `ok` con un blob_path sin



    archivo real: la importación los ignora (500 sería un bug) y esos



    documentos siguen `falta` en el contrato destino hasta subirse de nuevo."""



    from app.services.storage import LocalStorage



    c1, c2 = dos_contratos



    s1 = _alta(app_cliente, empresa_a, c1["id"])["id"]



    ced1 = _cedula_vigente(app_cliente, empresa_a, s1)



    monkeypatch.setattr(LocalStorage, "read",



                        lambda self, p: (_ for _ in ()).throw(



                            FileNotFoundError(2, "sin archivo", p)))



    monkeypatch.setattr(LocalStorage, "exists", lambda self, p: False)



    r = app_cliente.post(f"{API}/contratos/{c2['id']}/personal/importar",



                         headers=empresa_a["headers"], json={"sujetos_ids": [s1]})



    assert r.status_code == 200, r.text



    assert r.json()["documentos_reutilizados"] == 0



    r = app_cliente.get(f"{API}/contratos/{c2['id']}/personal",



                        headers=empresa_a["headers"], params={"search": "1911246"})



    s2 = r.json()["items"][0]["id"]



    ced2 = next(d for d in _docs(app_cliente, empresa_a, s2)



                if _sdc(d["titulo"]) == _sdc(ced1["titulo"]))



    assert ced2["estado"] == "falta"



    assert ced2["archivos_count"] == 0



def test_reutilizacion_manual_y_desvincular(app_cliente, empresa_a, dos_contratos):



    c1, c2 = dos_contratos



    s1 = _alta(app_cliente, empresa_a, c1["id"], nombre="Pedro Ruiz", rut="18.111.222-0")["id"]



    ced1 = _cedula_vigente(app_cliente, empresa_a, s1)



    s2 = _alta(app_cliente, empresa_a, c2["id"], nombre="Pedro Ruiz", rut="18.111.222-0")["id"]



    # Verificar que el detalle del sujeto 2 lista otros_contratos y docs_reutilizables



    r = app_cliente.get(f"{API}/personal/{s2}", headers=empresa_a["headers"])



    assert r.status_code == 200, r.text



    detalle = r.json()



    assert len(detalle.get("otros_contratos", [])) >= 1



    assert any(o["contrato_id"] == c1["id"] for o in detalle["otros_contratos"])



    



    docs_s2 = detalle["documentos"]



    ced2 = next(d for d in docs_s2 if _sdc(d["titulo"]) == _sdc(ced1["titulo"]))



    



    # Reutilización manual via endpoint



    r = app_cliente.post(f"{API}/documentos/{ced2['id']}/reutilizar",



                         headers=empresa_a["headers"],



                         json={"doc_origen_id": ced1["id"]})



    assert r.status_code == 200, r.text



    doc_reut = r.json()



    assert doc_reut["estado"] == "ok"



    assert doc_reut["archivos_count"] == 1



    assert doc_reut.get("reutilizado_de") is not None



    assert doc_reut["reutilizado_de"]["contrato_id"] == c1["id"]



    # Desvincular documento reutilizado sin afectar el original



    r = app_cliente.post(f"{API}/documentos/{ced2['id']}/desvincular-reutilizado",



                         headers=empresa_a["headers"])



    assert r.status_code == 200, r.text



    doc_desv = r.json()["documento"]



    assert doc_desv["estado"] == "falta"



    assert doc_desv["archivos_count"] == 0



    assert doc_desv.get("reutilizado_de") is None



    # El documento original en c1 sigue ok y con su archivo



    r = app_cliente.get(f"{API}/documentos/{ced1['id']}", headers=empresa_a["headers"])



    assert r.status_code == 200



    doc_orig = r.json()



    assert doc_orig["estado"] == "ok"



    assert doc_orig["archivos_count"] == 1



def test_reutilizacion_equipos_por_patente_e_importar(app_cliente, empresa_a, dos_contratos):



    c1, c2 = dos_contratos



    r = app_cliente.post(f"{API}/equipos", headers=empresa_a["headers"], json={



        "contrato_id": c1["id"], "patente": "KKLK-99", "tipo_equipo": "Camioneta"



    })



    assert r.status_code == 201, r.text



    e1 = r.json()["id"]



    # Obtener documentos de e1 y validar uno



    r = app_cliente.get(f"{API}/equipos/{e1}", headers=empresa_a["headers"])



    assert r.status_code == 200



    doc_eq1 = r.json()["documentos"][0]



    



    # Subir archivo



    salida = subir_archivo(app_cliente, empresa_a, doc_eq1["id"],



                           filename="permiso-circulacion.pdf",



                           contenido=CONTENIDO)



    r = app_cliente.patch(f"{API}/documentos/{doc_eq1['id']}",



                          headers=empresa_a["headers"],



                          json={"estado": "ok",



                                "vence": (date.today() + timedelta(days=200)).isoformat()})



    assert r.status_code == 200



    # Importar equipo al contrato 2



    r = app_cliente.post(f"{API}/contratos/{c2['id']}/equipos/importar",



                         headers=empresa_a["headers"],



                         json={"sujetos_ids": [e1]})



    assert r.status_code == 200, r.text



    res = r.json()



    assert res["importados"] == 1



    assert res["documentos_reutilizados"] >= 1



    # Verificar en contrato 2



    r = app_cliente.get(f"{API}/contratos/{c2['id']}/equipos",



                        headers=empresa_a["headers"],



                        params={"search": "KKLK"})



    assert r.status_code == 200



    e2 = r.json()["items"][0]["id"]



    r = app_cliente.get(f"{API}/equipos/{e2}", headers=empresa_a["headers"])



    doc_eq2 = next(d for d in r.json()["documentos"] if _sdc(d["titulo"]) == _sdc(doc_eq1["titulo"]))



    assert doc_eq2["estado"] == "ok"



    assert doc_eq2["archivos_count"] == 1



    assert doc_eq2.get("reutilizado_de") is not None


def test_reutilizar_propaga_sha256_y_detecta_corrupcion(app_cliente, empresa_a, dos_contratos):
    import hashlib
    from app.services.platform.storage import get_storage
    from tests.conftest import rut_valido, subir_archivo

    c1, c2 = dos_contratos
    r_ced = app_cliente.post(f"{API}/personal", headers=empresa_a["headers"], json={
        "contrato_id": c1["id"], "nombre": "Luis Fixity", "rut": rut_valido(18234567), "cargo": "Operador"
    })
    assert r_ced.status_code == 201
    t1 = r_ced.json()["id"]
    r_d1 = app_cliente.get(f"{API}/personal/{t1}", headers=empresa_a["headers"]).json()["documentos"]
    doc1 = r_d1[0]
    payload = b"%PDF-1.4\nReutilizable\n"
    sub = subir_archivo(app_cliente, empresa_a, doc1["id"], filename="orig.pdf", contenido=payload)
    sha_esperado = hashlib.sha256(payload).hexdigest()
    assert sub["archivo"]["sha256"] == sha_esperado

    r_t2 = app_cliente.post(f"{API}/personal", headers=empresa_a["headers"], json={
        "contrato_id": c2["id"], "nombre": "Luis Fixity", "rut": rut_valido(18234567), "cargo": "Operador"
    })
    assert r_t2.status_code == 201
    t2 = r_t2.json()["id"]
    r_d2 = app_cliente.get(f"{API}/personal/{t2}", headers=empresa_a["headers"]).json()["documentos"]
    doc2 = next(d for d in r_d2 if d["titulo"] == doc1["titulo"])

    r_reut = app_cliente.post(
        f"{API}/documentos/{doc2['id']}/reutilizar",
        headers=empresa_a["headers"],
        json={"doc_origen_id": doc1["id"]},
    )
    assert r_reut.status_code == 200, r_reut.text
    arch_dest = r_reut.json()["archivos"][0]
    assert arch_dest["sha256"] == sha_esperado

    # Si el blob origen se corrompe en storage, reutilizar detecta 409 INTEGRITY_MISMATCH
    get_storage().save(sub["archivo"]["blob_path"], b"CORRUPTED")
    r_bad = app_cliente.post(
        f"{API}/documentos/{doc2['id']}/reutilizar",
        headers=empresa_a["headers"],
        json={"doc_origen_id": doc1["id"]},
    )
    assert r_bad.status_code == 409
    assert r_bad.json()["error"]["code"] == "INTEGRITY_MISMATCH"


def test_examenes_medicos_no_se_reutilizan_al_importar_sujeto(app_cliente, empresa_a, dos_contratos):
    """Los documentos de familia TRABAJADORES_EXAMENES nunca se reutilizan entre contratos."""
    from tests.conftest import rut_valido, subir_archivo

    c1, c2 = dos_contratos
    r_t1 = app_cliente.post(
        f"{API}/personal",
        headers=empresa_a["headers"],
        json={
            "contrato_id": c1["id"],
            "nombre": "Carla Examen",
            "rut": rut_valido(18765432),
            "cargo": "Operador",
        },
    )
    assert r_t1.status_code == 201, r_t1.text
    t1 = r_t1.json()["id"]

    docs_t1 = app_cliente.get(f"{API}/personal/{t1}", headers=empresa_a["headers"]).json()["documentos"]
    doc_ex = next(
        (d for d in docs_t1 if any(k in d["titulo"].lower() for k in ("examen", "preocupacional", "ocupacional"))),
        None,
    )
    assert doc_ex is not None, f"No se encontró documento médico en {[d['titulo'] for d in docs_t1]}"
    subir_archivo(
        app_cliente,
        empresa_a,
        doc_ex["id"],
        filename="examen_ocupacional.pdf",
        contenido=b"%PDF-1.4\nExamen medico\n",
    )
    r_ok = app_cliente.patch(
        f"{API}/documentos/{doc_ex['id']}",
        headers=empresa_a["headers"],
        json={"estado": "ok"},
    )
    assert r_ok.status_code == 200, r_ok.text

    r_imp = app_cliente.post(
        f"{API}/contratos/{c2['id']}/personal/importar",
        headers=empresa_a["headers"],
        json={"sujetos_ids": [t1]},
    )
    assert r_imp.status_code == 200, r_imp.text
    assert r_imp.json()["documentos_reutilizados"] == 0

    filas = app_cliente.get(
        f"{API}/contratos/{c2['id']}/personal",
        headers=empresa_a["headers"],
    ).json()["items"]
    t2 = next(x["id"] for x in filas if x["nombre"] == "Carla Examen")
    docs_t2 = app_cliente.get(f"{API}/personal/{t2}", headers=empresa_a["headers"]).json()["documentos"]
    doc_ex_2 = next(d for d in docs_t2 if d["titulo"] == doc_ex["titulo"])
    assert not doc_ex_2["archivos"], "Un examen médico no debe heredarse/reutilizarse al importar"




