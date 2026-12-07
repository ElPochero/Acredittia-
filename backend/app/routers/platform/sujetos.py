"""Personal y equipos: alta, edición, baja y checklist del sujeto (§9).

`sujetos` es una sola tabla con dos caras (`tipo = trabajador | equipo`) y dos
familias de rutas, `/personal` y `/equipos`, porque el formulario, los filtros y
el checklist son distintos aunque el registro sea el mismo.

Tres reglas de negocio que este módulo concentra:

* **El cargo manda sobre el checklist.** Al dar de alta a un trabajador se
  resuelve su `cargo_id` con `checklist.resolver_cargo` (por id, o por texto
  creando el cargo si hace falta) y ese cargo determina qué requisitos se
  instancian: `cargo_requisitos` prevalece sobre la plantilla de la faena (§8.3).
* **El expediente EMSIPOR no depende de `es_conductor` a secas.** Se decide con
  `checklist.requiere_emsipor`, que consulta `cargos.requiere_emsipor` y admite
  `sujetos.es_conductor` como override por trabajador. Cambiar el cargo en un
  PATCH puede crear el expediente que antes no correspondía.
* **Los overrides del contrato se aplican siempre.** `instanciar_docs` recibe
  `contrato_plantilla_id` con el contrato del sujeto, aunque los documentos
  cuelguen del sujeto y no del contrato: es lo que activa
  `contrato_plantilla_overrides` y los `contrato_requisitos` custom.

Un contract_admin solo opera dentro de su contrato: los listados se filtran con
`contrato_scope` y cada sujeto se valida con `require_contrato`.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from ...config import TIPOS_EQUIPO, settings
from ...database import get_db
from ...deps import (Page, aplicar_orden, contrato_permitido, contrato_scope,
                    contratos_autorizados_ids, err, get_company_id,
                    get_current_user, paginacion, require_company,
                    require_contrato, sobre)
from ...models import (Cargo, Contrato, Documento, DocumentoArchivo, DocumentoChunk,
                       IaReview, LicenciaInterna, PeriodoDocumento, PeriodoLaboral,
                       Sujeto, User)
from ...security import hmac_rut_suprimido, normalizar_rut
from ...services.platform import actividad
from ...services.platform.checklist import (crear_expediente_conductor, instanciar_docs,
                                  normalizar, requiere_emsipor, resolver_cargo,
                                  stats_sujeto)
from ...services.platform.validador_documental import (ROLES_SALUD_AUTORIZADOS,
                                             inferir_clasificacion_documento,
                                             sanitizar_privacidad_medica)

logger = logging.getLogger("acredittia.sujetos")

router = APIRouter(tags=["sujetos"])

# `cargo` no se ordena por la columna del sujeto sino por su texto denormalizado,
# que es lo que ve el usuario en la tabla.
ORDEN_SUJETOS = {"nombre", "rut", "patente", "estado", "cargo", "tipo_equipo",
                 "marca", "anio", "created_at", "updated_at"}

TIPO_POR_RUTA = {"personal": "trabajador", "equipos": "equipo"}
TIPOS_EQUIPO_POR_CLAVE = {normalizar(tipo): tipo for tipo in TIPOS_EQUIPO}


# ============================================================================
# Entradas
# ============================================================================
class TrabajadorIn(BaseModel):
    contrato_id: uuid.UUID | None = None
    nombre: str
    rut: str
    # `cargo_id` es la forma recomendada (referencia al catálogo). `cargo` como
    # texto se acepta porque el alta por extracción IA y las importaciones traen
    # el cargo escrito a mano; se resuelve o se crea en el catálogo.
    cargo_id: uuid.UUID | None = None
    cargo: str | None = None
    es_conductor: bool = False
    estado: str | None = None
    telefono: str | None = None
    email: str | None = None


class EquipoIn(BaseModel):
    contrato_id: uuid.UUID | None = None
    patente: str
    tipo_equipo: str | None = None
    marca: str | None = None
    modelo: str | None = None
    anio: int | None = None


class TrabajadorPatch(BaseModel):
    nombre: str | None = None
    cargo_id: uuid.UUID | None = None
    cargo: str | None = None
    es_conductor: bool | None = None
    estado: str | None = None
    telefono: str | None = None
    email: str | None = None


class EquipoPatch(BaseModel):
    nombre: str | None = None
    marca: str | None = None
    modelo: str | None = None
    anio: int | None = None
    tipo_equipo: str | None = None


# ============================================================================
# Helpers reutilizables por otros routers
# ============================================================================
def _get_sujeto(db: Session, cid: uuid.UUID, sid: uuid.UUID, tipo: str,
                user: User | None = None) -> Sujeto:
    s = db.get(Sujeto, sid)
    if not s or s.company_id != cid or s.tipo != tipo:
        raise err(404, "NO_ENCONTRADO", "No existe")
    if user is not None:
        require_contrato(s.contrato_id, user)
    return s


def _validar_contrato(db: Session, cid: uuid.UUID, contrato_id: uuid.UUID,
                      user: User | None = None) -> Contrato:
    if user is not None:
        require_contrato(contrato_id, user)
    c = db.get(Contrato, contrato_id)
    if not c or c.company_id != cid:
        raise err(404, "NO_ENCONTRADO", "Contrato no existe")
    return c


def docs_de_sujeto(db: Session, s: Sujeto) -> list[Documento]:
    return list(db.scalars(
        select(Documento).where(Documento.company_id == s.company_id,
                                Documento.sujeto_id == s.id)
        .order_by(Documento.es_emsipor, Documento.created_at)))


def _proximo_vencimiento_sujeto(docs: list[Documento]) -> dict | None:
    hoy = date.today()
    cand = [x for x in docs if not x.es_emsipor and x.vence is not None and x.estado == "ok"]
    if not cand:
        return None
    d_min = min(cand, key=lambda x: x.vence)
    return {
        "titulo": d_min.titulo,
        "vence": d_min.vence.isoformat(),
        "dias": (d_min.vence - hoy).days,
    }


def _certificaciones_sujeto(docs: list[Documento], n: int = 2) -> list[str]:
    vigentes = [x for x in docs if not x.es_emsipor and x.estado_calc == "ok"]
    vigentes.sort(key=lambda x: (not x.obligatorio, -(x.updated_at.timestamp() if x.updated_at else 0)))
    salida, vistos = [], set()
    for x in vigentes:
        k = (x.titulo or "").strip().lower()
        if not k or k in vistos:
            continue
        vistos.add(k)
        salida.append(x.titulo)
        if len(salida) == n:
            break
    return salida


def _out(db: Session, s: Sujeto, con_docs: bool = False,
         docs: list[Documento] | None = None,
         user: User | None = None) -> dict:
    """Serializador del sujeto. Lo importan `contratos.py` y `personas.py`."""
    docs = docs if docs is not None else docs_de_sujeto(db, s)
    d = {
        "id": str(s.id), "tipo": s.tipo, "estado": s.estado, "nombre": s.nombre,
        "rut": s.rut, "cargo": s.cargo,
        "cargo_id": str(s.cargo_id) if s.cargo_id else None,
        "es_conductor": s.es_conductor,
        "telefono": s.telefono,
        "email": s.email,
        "anonimizado_at": s.anonimizado_at.isoformat() if s.anonimizado_at else None,
        "patente": s.patente, "tipo_equipo": s.tipo_equipo, "marca": s.marca,
        "modelo": s.modelo, "anio": s.anio,
        "contrato": {"id": str(s.contrato.id), "nombre": s.contrato.nombre,
                     "faena_id": str(s.contrato.faena_id),
                     "faena": s.contrato.faena.nombre} if s.contrato else None,
        "stats": stats_sujeto(docs),
        "proximo_vencimiento": _proximo_vencimiento_sujeto(docs),
        "certificaciones_principales": _certificaciones_sujeto(docs),
    }
    if con_docs:
        from .documentos import doc_out, resolver_mapa_plataformas, resolver_plataforma_doc
        mapa = resolver_mapa_plataformas(db, s.company_id, s.contrato_id)

        def _doc(x: Documento) -> dict:
            p_nom, p_id = resolver_plataforma_doc(x, mapa)
            return doc_out(x, plataforma=p_nom, plataforma_id=p_id)

        d["documentos"] = [_doc(x) for x in docs if not x.es_emsipor]
        d["documentos_emsipor"] = [_doc(x) for x in docs if x.es_emsipor]
        lim = db.scalar(select(LicenciaInterna).where(
            LicenciaInterna.company_id == s.company_id,
            LicenciaInterna.sujeto_id == s.id))
        d["licencia_interna"] = {
            "numero": lim.numero, "estado": lim.estado,
            "vence": lim.vence.isoformat() if lim.vence else None,
            "emsipor_estado": lim.emsipor_estado,
        } if lim else None

        from .contratos import docs_coinciden
        otros_contratos = []
        docs_reutilizables = []
        if s.tipo == "trabajador" and s.rut:
            otros_q = select(Sujeto).where(
                Sujeto.company_id == s.company_id,
                Sujeto.tipo == "trabajador",
                Sujeto.rut == s.rut,
                Sujeto.id != s.id,
                Sujeto.estado != "baja",
                Sujeto.contrato_id.is_not(None)
            )
        elif s.tipo == "equipo" and s.patente:
            otros_q = select(Sujeto).where(
                Sujeto.company_id == s.company_id,
                Sujeto.tipo == "equipo",
                Sujeto.patente == s.patente.strip().upper(),
                Sujeto.id != s.id,
                Sujeto.estado != "baja",
                Sujeto.contrato_id.is_not(None)
            )
        else:
            otros_q = None

        puede_salud = user is None or user.role in ROLES_SALUD_AUTORIZADOS
        if otros_q is not None:
            otros_sujetos = list(db.scalars(otros_q).all())
            if user is not None:
                otros_sujetos = [
                    o for o in otros_sujetos
                    if o.contrato is not None and contrato_permitido(user, o.contrato)
                ]
            for o in otros_sujetos:
                c_nom = o.contrato.nombre if o.contrato else "Contrato"
                f_nom = o.contrato.faena.nombre if o.contrato and o.contrato.faena else ""
                otros_contratos.append({
                    "sujeto_id": str(o.id),
                    "contrato_id": str(o.contrato_id),
                    "contrato_nombre": c_nom,
                    "faena_nombre": f_nom,
                })

            if otros_sujetos:
                o_ids = [o.id for o in otros_sujetos]
                cand_docs = list(db.scalars(
                    select(Documento)
                    .join(DocumentoArchivo, Documento.id == DocumentoArchivo.documento_id)
                    .where(
                        Documento.sujeto_id.in_(o_ids),
                        Documento.estado == "ok",
                        Documento.estado_calc.in_(("ok", "porvenc")),
                        DocumentoArchivo.deleted_at.is_(None),
                    ).order_by(Documento.updated_at.desc())
                ).unique().all())

                from ...services.platform.storage import get_storage
                storage = get_storage()
                dest_docs = [x for x in docs if not x.es_emsipor]
                vistos_fuente = set()
                for f_doc in cand_docs:
                    if f_doc.id in vistos_fuente:
                        continue
                    vistos_fuente.add(f_doc.id)
                    fam_f, _ = inferir_clasificacion_documento(
                        f_doc.titulo,
                        contexto="trabajador" if s.tipo == "trabajador" else "equipo",
                        ejemplo_clave=f_doc.template.ejemplo_clave if f_doc.template else None,
                        familia_override=getattr(f_doc.template, "familia_validacion", None) if f_doc.template else None,
                        tipo_override=getattr(f_doc.template, "tipo_documento_ia", None) if f_doc.template else None,
                    )
                    if fam_f == "TRABAJADORES_EXAMENES":
                        continue

                    archivos_activos = [a for a in (f_doc.archivos or []) if getattr(a, "deleted_at", None) is None]
                    archivo_1 = next((a for a in archivos_activos if a.blob_path and storage.exists(a.blob_path)), None)
                    if archivo_1 is None:
                        continue

                    homologo = None
                    for d_cand in dest_docs:
                        if docs_coinciden(d_cand.titulo, d_cand.template_id, f_doc.titulo, f_doc.template_id):
                            homologo = d_cand
                            break

                    o_subj = next((o for o in otros_sujetos if o.id == f_doc.sujeto_id), None)
                    c_orig = o_subj.contrato if o_subj else None

                    docs_reutilizables.append({
                        "doc_origen_id": str(f_doc.id),
                        "doc_destino_id": str(homologo.id) if homologo else None,
                        "titulo": f_doc.titulo,
                        "titulo_destino": homologo.titulo if homologo else f_doc.titulo,
                        "vence": f_doc.vence.isoformat() if f_doc.vence else None,
                        "estado_calc": f_doc.estado_calc,
                        "destino_estado_calc": homologo.estado_calc if homologo else None,
                        "coincide_pendiente": (homologo is not None and homologo.estado_calc != "ok"),
                        "contrato_origen_id": str(c_orig.id) if c_orig else None,
                        "contrato_origen_nombre": c_orig.nombre if c_orig else "Otro contrato",
                        "faena_origen_nombre": c_orig.faena.nombre if c_orig and c_orig.faena else "",
                        "filename": archivo_1.filename if archivo_1 else "documento.pdf",
                    })

        d["otros_contratos"] = otros_contratos
        d["docs_reutilizables"] = docs_reutilizables
    return d


def checklist_out(db: Session, s: Sujeto) -> dict:
    """Checklist del sujeto como recurso propio.

    El detalle del sujeto ya embebe los documentos; este envoltorio existe para
    `GET /personal/{id}/documentos`, que es lo que consulta la pantalla del
    expediente cuando refresca solo la lista tras subir un archivo.
    """
    from .documentos import doc_out, resolver_mapa_plataformas, resolver_plataforma_doc
    mapa = resolver_mapa_plataformas(db, s.company_id, s.contrato_id)

    def _doc(x: Documento) -> dict:
        p_nom, p_id = resolver_plataforma_doc(x, mapa)
        return doc_out(x, plataforma=p_nom, plataforma_id=p_id)

    docs = docs_de_sujeto(db, s)
    core = [d for d in docs if not d.es_emsipor]
    emsipor = [d for d in docs if d.es_emsipor]
    return {
        "sujeto": {"id": str(s.id), "tipo": s.tipo, "nombre": s.nombre,
                   "rut": s.rut, "patente": s.patente, "estado": s.estado,
                   "cargo": s.cargo,
                   "contrato_id": str(s.contrato_id) if s.contrato_id else None},
        "items": [_doc(d) for d in core],
        "documentos_emsipor": [_doc(d) for d in emsipor],
        "total": len(core),
        "stats": stats_sujeto(docs),
    }


def listar_sujetos(db: Session, cid: uuid.UUID, tipo: str, p: Page, *,
                   scope: uuid.UUID | None = None,
                   contrato_id: uuid.UUID | None = None,
                   estado: str | None = None,
                   faena_id: uuid.UUID | None = None,
                   cargo_id: uuid.UUID | None = None,
                   cargo: str | None = None,
                   es_conductor: bool | None = None,
                   tipo_equipo: str | None = None,
                   scope_ids: list[uuid.UUID] | None = None) -> dict:
    """Listado paginado de sujetos de un tipo. Lo reutiliza `contratos.py`.

    `faena_id` obliga a unir con `contratos`: la faena no está denormalizada en
    el sujeto y filtrar en Python rompería la paginación.
    """
    q = (select(Sujeto).outerjoin(Contrato, Contrato.id == Sujeto.contrato_id)
         .where(Sujeto.company_id == cid, Sujeto.tipo == tipo))
    if scope_ids is not None:
        if contrato_id:
            if contrato_id not in scope_ids:
                raise err(404, "NO_ENCONTRADO", "Recurso inexistente")
            q = q.where(Sujeto.contrato_id == contrato_id)
        else:
            q = q.where(Sujeto.contrato_id.in_(scope_ids))
    else:
        efectivo = contrato_id or scope
        if efectivo:
            q = q.where(Sujeto.contrato_id == efectivo)
    if faena_id:
        q = q.where(Contrato.faena_id == faena_id)
    if estado:
        q = q.where(Sujeto.estado == estado)
    if cargo_id:
        q = q.where(Sujeto.cargo_id == cargo_id)
    if cargo:
        q = q.where(Sujeto.cargo.ilike(f"%{cargo}%"))
    if es_conductor is not None:
        q = q.where(Sujeto.es_conductor.is_(es_conductor))
    if tipo_equipo:
        q = q.where(Sujeto.tipo_equipo == tipo_equipo)
    if p.search:
        like = f"%{p.search}%"
        # El RUT se busca exacto o por prefijo (never en medio del número):
        # comparar los dígitos sin separadores permite que «1911246» encuentre
        # a «19.112.466-9».
        digitos = re.sub(r"\D", "", p.search)
        condiciones_rut = [Sujeto.rut.ilike(f"{p.search}%")]
        if digitos:
            condiciones_rut.append(
                func.regexp_replace(Sujeto.rut, "[^0-9Kk]", "", "g")
                .ilike(f"{digitos}%"))
        q = q.where(or_(Sujeto.nombre.ilike(like), Sujeto.patente.ilike(like),
                        *condiciones_rut))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    defecto = "nombre" if tipo == "trabajador" else "patente"
    q = aplicar_orden(q, Sujeto, p.sort, ORDEN_SUJETOS, defecto)
    # El contrato y su faena van en cada fila: sin el eager load serían dos
    # consultas por sujeto solo para rotular la columna «faena».
    q = q.options(joinedload(Sujeto.contrato).joinedload(Contrato.faena))
    filas = list(db.scalars(q.offset(p.offset).limit(p.page_size)).unique())

    # Los documentos de toda la página en una sola consulta: `stats_sujeto` los
    # necesita para cada fila y pedirlos uno a uno es un N+1 por sujeto.
    from .reportes import _docs_por_sujeto
    docs = _docs_por_sujeto(db, cid, [s.id for s in filas])
    return sobre([_out(db, s, docs=docs.get(s.id, [])) for s in filas], total, p)


def _resolver_cargo_entrada(db: Session, cid: uuid.UUID,
                            cargo_id: uuid.UUID | None,
                            cargo_texto: str | None) -> tuple[Cargo | None, bool]:
    """Resuelve el cargo del formulario. 400 si el id no es visible para la empresa."""
    cargo, creado = resolver_cargo(db, cid, cargo_id=cargo_id,
                                   cargo_texto=cargo_texto)
    if cargo_id and cargo is None:
        raise err(400, "CARGO_INEXISTENTE",
                  "El cargo indicado no existe o no pertenece a la empresa")
    return cargo, creado


def _sincronizar_emsipor(db: Session, s: Sujeto) -> int:
    """Crea el expediente EMSIPOR si el cargo (o el override) lo exige.

    Es idempotente: `crear_expediente_conductor` devuelve 0 si ya existe la
    licencia interna. Al revés no actúa: dejar de exigir EMSIPOR NO borra un
    expediente ya iniciado, porque puede tener archivos aprobados por el
    mandante. Para eso está `POST /personal/{id}/licencia-interna/reset`.
    """
    if s.tipo != "trabajador" or not requiere_emsipor(db, s):
        return 0
    return crear_expediente_conductor(db, s)


# ============================================================================
# §9.1 — Personal
# ============================================================================
@router.get("/personal")
def listar_personal(contrato_id: uuid.UUID | None = Query(None),
                    faena_id: uuid.UUID | None = Query(None),
                    estado: str | None = Query(None),
                    cargo_id: uuid.UUID | None = Query(None),
                    cargo: str | None = Query(None),
                    es_conductor: bool | None = Query(None),
                    p: Page = Depends(paginacion),
                    db: Session = Depends(get_db),
                    cid: uuid.UUID = Depends(get_company_id),
                    user: User = Depends(get_current_user)):
    """Dotación de personal de la empresa."""
    permitidos = contratos_autorizados_ids(db, cid, user)
    if contrato_id and permitidos is not None and contrato_id not in permitidos:
        raise err(404, "NO_ENCONTRADO", "Recurso inexistente")
    return listar_sujetos(db, cid, "trabajador", p, scope_ids=permitidos,
                          contrato_id=contrato_id, estado=estado,
                          faena_id=faena_id, cargo_id=cargo_id, cargo=cargo,
                          es_conductor=es_conductor)


@router.post("/personal", status_code=201)
def crear_trabajador(body: TrabajadorIn, db: Session = Depends(get_db),
                     cid: uuid.UUID = Depends(get_company_id),
                     user: User = Depends(get_current_user)):
    """Da de alta un trabajador e instancia su checklist.

    El cargo se acepta como `cargo_id` (recomendado) o como texto libre; con
    texto se busca en el catálogo de la empresa y en el base de Acredittia, y si
    no aparece se crea con categoría `otro` y se avisa con `cargo_creado: true`
    para que alguien lo clasifique. El expediente EMSIPOR se crea si el cargo lo
    exige o si el trabajador viene marcado como conductor.
    """
    c = None
    cid_ef = body.contrato_id or contrato_scope(user)
    if cid_ef:
        c = _validar_contrato(db, cid, cid_ef, user)
        
    # El RUT se guarda SIEMPRE normalizado: así «19.112.466-1», «19112466-1» y
    # «191124661» son la misma persona y la unicidad no se burle con puntos.
    rut = normalizar_rut(body.rut)
    if rut is None:
        raise err(422, "RUT_INVALIDO",
                  "RUT inválido; use 12.345.678-5, 12345678-5 o 123456785")

    query = select(Sujeto.id).where(
            Sujeto.company_id == cid,
            Sujeto.rut == rut, Sujeto.tipo == "trabajador",
            Sujeto.estado != "baja")
    if c:
        query = query.where(Sujeto.contrato_id == c.id)
    else:
        query = query.where(Sujeto.contrato_id == None)

    if db.scalar(query):
        raise err(409, "RUT_DUPLICADO",
                  "El trabajador ya está activo con el mismo rut")

    cargo, cargo_creado = _resolver_cargo_entrada(db, cid, body.cargo_id,
                                                  body.cargo)
    s = Sujeto(company_id=cid, contrato_id=c.id if c else None, tipo="trabajador",
               nombre=body.nombre.strip(), rut=rut,
               cargo=cargo.nombre if cargo else (body.cargo or None),
               cargo_id=cargo.id if cargo else None,
               es_conductor=body.es_conductor,
               telefono=body.telefono, email=body.email)
    if body.estado:
        s.estado = body.estado
    db.add(s)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        if getattr(e.orig, "sqlstate", None) != "23505":
            raise
        raise err(409, "RUT_DUPLICADO", "El trabajador ya existe en este contrato")

    n = instanciar_docs(db, cid, "personal", sujeto_id=s.id,
                        faena_id=c.faena_id if c else None, cargo_id=s.cargo_id,
                        contrato_plantilla_id=c.id if c else None)
    n_emsipor = _sincronizar_emsipor(db, s)
    actividad.log(db, cid, "creacion", "personal",
                  f"Trabajador {s.nombre} agregado" + (f" a '{c.nombre}'" if c else "")
                  + (f" con cargo '{s.cargo}'" if s.cargo else ""),
                  user_id=user.id, entidad_tipo="sujeto", entidad_id=s.id)
    db.commit()
    out = _out(db, s)
    out["documentos_creados"] = n + n_emsipor
    out["expediente_emsipor_creado"] = n_emsipor > 0
    out["cargo_creado"] = cargo_creado
    return out


@router.post("/personal/bulk", status_code=201)
def crear_personal_bulk(body: list[TrabajadorIn], db: Session = Depends(get_db),
                        cid: uuid.UUID = Depends(get_company_id),
                        user: User = Depends(get_current_user)):
    """Alta masiva de trabajadores.

    Valida RUT normalizado, omite duplicados sin abortar el lote,
    y crea checklists si tienen contrato_id asignado.
    """
    if len(body) > 500:
        raise err(400, "LOTE_EXCEDIDO", "Máximo 500 trabajadores por lote")
    scope_ct = contrato_scope(user)
    contratos_cache: dict[uuid.UUID, Contrato] = {}
    creados = []
    omitidos = []
    ruts_vistos = set()

    for item in body:
        rut = normalizar_rut(item.rut)
        if not rut:
            omitidos.append({"item": item.model_dump(), "motivo": "RUT_INVALIDO"})
            continue

        c = None
        item_ct = item.contrato_id or scope_ct
        if item_ct:
            if item_ct not in contratos_cache:
                try:
                    contratos_cache[item_ct] = _validar_contrato(
                        db, cid, item_ct, user
                    )
                except Exception:
                    omitidos.append({"item": item.model_dump(), "motivo": "CONTRATO_INVALIDO"})
                    continue
            c = contratos_cache[item_ct]

        clave_lote = (rut, c.id if c else None)
        if clave_lote in ruts_vistos:
            omitidos.append({"item": item.model_dump(), "motivo": "DUPLICADO_EN_LOTE"})
            continue

        q = select(Sujeto.id).where(
            Sujeto.company_id == cid,
            Sujeto.rut == rut,
            Sujeto.tipo == "trabajador",
            Sujeto.estado != "baja",
        )
        if c:
            q = q.where(Sujeto.contrato_id == c.id)
        else:
            q = q.where(Sujeto.contrato_id == None)

        if db.scalar(q):
            omitidos.append({"item": item.model_dump(), "motivo": "RUT_DUPLICADO"})
            continue

        ruts_vistos.add(clave_lote)

        cargo, _ = _resolver_cargo_entrada(db, cid, item.cargo_id, item.cargo)
        s = Sujeto(
            company_id=cid,
            contrato_id=c.id if c else None,
            tipo="trabajador",
            nombre=item.nombre.strip(),
            rut=rut,
            cargo=cargo.nombre if cargo else (item.cargo or None),
            cargo_id=cargo.id if cargo else None,
            es_conductor=item.es_conductor,
            telefono=item.telefono,
            email=item.email,
        )
        if item.estado:
            s.estado = item.estado
        db.add(s)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            omitidos.append({"item": item.model_dump(), "motivo": "ERROR_INTEGRIDAD"})
            continue

        if c:
            instanciar_docs(
                db, cid, "personal", sujeto_id=s.id,
                faena_id=c.faena_id, cargo_id=s.cargo_id,
                contrato_plantilla_id=c.id,
            )
            _sincronizar_emsipor(db, s)

        actividad.log(
            db, cid, "creacion", "personal",
            f"Trabajador {s.nombre} agregado masivamente" + (f" a '{c.nombre}'" if c else ""),
            user_id=user.id, entidad_tipo="sujeto", entidad_id=s.id,
        )
        creados.append(s)

    db.commit()
    return {
        "creados": len(creados),
        "omitidos": len(omitidos),
        "items": [_out(db, s) for s in creados],
        "detalle_omitidos": omitidos,
    }


@router.get("/personal/{sid}")
def detalle_trabajador(sid: uuid.UUID, db: Session = Depends(get_db),
                       cid: uuid.UUID = Depends(get_company_id),
                       user: User = Depends(get_current_user)):
    return _out(db, _get_sujeto(db, cid, sid, "trabajador", user), con_docs=True, user=user)


@router.get("/personal/{sid}/documentos")
def docs_trabajador(sid: uuid.UUID, db: Session = Depends(get_db),
                    cid: uuid.UUID = Depends(get_company_id),
                    user: User = Depends(get_current_user)):
    """Checklist del trabajador (el detalle del sujeto ya lo embebe)."""
    return checklist_out(db, _get_sujeto(db, cid, sid, "trabajador", user))


@router.patch("/personal/{sid}")
def editar_trabajador(sid: uuid.UUID, body: TrabajadorPatch,
                      db: Session = Depends(get_db),
                      cid: uuid.UUID = Depends(get_company_id),
                      user: User = Depends(get_current_user)):
    """Edita al trabajador y recalcula el expediente EMSIPOR si el cargo cambió.

    Cambiar el cargo NO reinstancia el checklist de personal: los documentos ya
    subidos siguen siendo válidos y borrarlos perdería archivos aprobados. Los
    requisitos del cargo nuevo que falten se añaden desde
    `PATCH /cargos/{id}` o al crear el requisito en el contrato.
    """
    s = _get_sujeto(db, cid, sid, "trabajador", user)
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a modificar")

    cargo_creado = False
    if "cargo_id" in data or "cargo" in data:
        cargo, cargo_creado = _resolver_cargo_entrada(
            db, cid, data.get("cargo_id"), data.get("cargo"))
        s.cargo_id = cargo.id if cargo else None
        s.cargo = cargo.nombre if cargo else (data.get("cargo") or None)
        data.pop("cargo_id", None)
        data.pop("cargo", None)

    for k, v in data.items():
        setattr(s, k, v)
    s.updated_at = datetime.now(timezone.utc)

    n_emsipor = _sincronizar_emsipor(db, s)
    actividad.log(db, cid, "actualizacion", "personal",
                  f"{s.nombre} actualizado", user_id=user.id,
                  entidad_tipo="sujeto", entidad_id=s.id)
    db.commit()
    out = _out(db, s, con_docs=True, user=user)
    out["cargo_creado"] = cargo_creado
    out["expediente_emsipor_creado"] = n_emsipor > 0
    out["documentos_creados"] = n_emsipor
    return out


# ============================================================================
# §9.2 — Equipos
# ============================================================================
@router.get("/equipos")
def listar_equipos(contrato_id: uuid.UUID | None = Query(None),
                   faena_id: uuid.UUID | None = Query(None),
                   estado: str | None = Query(None),
                   tipo_equipo: str | None = Query(None),
                   p: Page = Depends(paginacion),
                   db: Session = Depends(get_db),
                   cid: uuid.UUID = Depends(get_company_id),
                   user: User = Depends(get_current_user)):
    """Flota de la empresa."""
    permitidos = contratos_autorizados_ids(db, cid, user)
    if contrato_id and permitidos is not None and contrato_id not in permitidos:
        raise err(404, "NO_ENCONTRADO", "Recurso inexistente")
    return listar_sujetos(db, cid, "equipo", p, scope_ids=permitidos,
                          contrato_id=contrato_id, estado=estado,
                          faena_id=faena_id, tipo_equipo=tipo_equipo)


@router.post("/equipos", status_code=201)
def crear_equipo(body: EquipoIn, db: Session = Depends(get_db),
                 cid: uuid.UUID = Depends(get_company_id),
                 user: User = Depends(get_current_user)):
    """Da de alta un equipo o vehículo e instancia su checklist."""
    c = None
    cid_ef = body.contrato_id or contrato_scope(user)
    if cid_ef:
        c = _validar_contrato(db, cid, cid_ef, user)
    tipo_equipo = TIPOS_EQUIPO_POR_CLAVE.get(normalizar(body.tipo_equipo or "Otro"))
    if tipo_equipo is None:
        raise err(422, "TIPO_INVALIDO", "Tipo de equipo no reconocido")
    patente = body.patente.strip().upper()
    query = select(Sujeto.id).where(
        Sujeto.company_id == cid,
        Sujeto.patente == patente,
        Sujeto.tipo == "equipo",
        Sujeto.estado != "baja",
    )
    if c:
        query = query.where(Sujeto.contrato_id == c.id)
    else:
        query = query.where(Sujeto.contrato_id == None)

    if db.scalar(query):
        raise err(409, "PATENTE_DUPLICADA",
                  "El equipo ya está activo con esa patente")
    s = Sujeto(company_id=cid, contrato_id=c.id if c else None, tipo="equipo",
               nombre=f"{body.marca or ''} {body.modelo or ''}".strip() or patente,
               patente=patente, tipo_equipo=tipo_equipo,
               marca=body.marca, modelo=body.modelo, anio=body.anio)
    db.add(s)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        if getattr(e.orig, "sqlstate", None) != "23505":
            raise
        raise err(409, "PATENTE_DUPLICADA", "El equipo ya existe en este contrato")

    n = 0
    if c:
        n = instanciar_docs(db, cid, "equipo", sujeto_id=s.id, faena_id=c.faena_id,
                            contrato_plantilla_id=c.id)
    actividad.log(db, cid, "creacion", "equipos",
                  f"Equipo {patente} ({tipo_equipo}) agregado" + (f" a '{c.nombre}'" if c else ""),
                  user_id=user.id, entidad_tipo="sujeto", entidad_id=s.id)
    db.commit()
    out = _out(db, s)
    out["documentos_creados"] = n
    return out


@router.post("/equipos/bulk", status_code=201)
def crear_equipos_bulk(body: list[EquipoIn], db: Session = Depends(get_db),
                       cid: uuid.UUID = Depends(get_company_id),
                       user: User = Depends(get_current_user)):
    """Alta masiva de equipos."""
    if len(body) > 500:
        raise err(400, "LOTE_EXCEDIDO", "Máximo 500 equipos por lote")
    scope_ct = contrato_scope(user)
    contratos_cache: dict[uuid.UUID, Contrato] = {}
    creados = []
    omitidos = []
    patentes_vistas = set()

    for item in body:
        patente = (item.patente or "").strip().upper()
        if not patente:
            omitidos.append({"item": item.model_dump(), "motivo": "PATENTE_REQUERIDA"})
            continue

        tipo_equipo = TIPOS_EQUIPO_POR_CLAVE.get(normalizar(item.tipo_equipo or "Otro"))
        if tipo_equipo is None:
            omitidos.append({"item": item.model_dump(), "motivo": "TIPO_INVALIDO"})
            continue

        c = None
        item_ct = item.contrato_id or scope_ct
        if item_ct:
            if item_ct not in contratos_cache:
                try:
                    contratos_cache[item_ct] = _validar_contrato(
                        db, cid, item_ct, user
                    )
                except Exception:
                    omitidos.append({"item": item.model_dump(), "motivo": "CONTRATO_INVALIDO"})
                    continue
            c = contratos_cache[item_ct]

        clave_lote = (patente, c.id if c else None)
        if clave_lote in patentes_vistas:
            omitidos.append({"item": item.model_dump(), "motivo": "DUPLICADO_EN_LOTE"})
            continue

        q = select(Sujeto.id).where(
            Sujeto.company_id == cid,
            Sujeto.patente == patente,
            Sujeto.tipo == "equipo",
            Sujeto.estado != "baja",
        )
        if c:
            q = q.where(Sujeto.contrato_id == c.id)
        else:
            q = q.where(Sujeto.contrato_id == None)

        if db.scalar(q):
            omitidos.append({"item": item.model_dump(), "motivo": "PATENTE_DUPLICADA"})
            continue

        patentes_vistas.add(clave_lote)

        s = Sujeto(
            company_id=cid,
            contrato_id=c.id if c else None,
            tipo="equipo",
            nombre=f"{item.marca or ''} {item.modelo or ''}".strip() or patente,
            patente=patente,
            tipo_equipo=tipo_equipo,
            marca=item.marca,
            modelo=item.modelo,
            anio=item.anio,
        )
        db.add(s)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            omitidos.append({"item": item.model_dump(), "motivo": "ERROR_INTEGRIDAD"})
            continue

        if c:
            instanciar_docs(
                db, cid, "equipo", sujeto_id=s.id, faena_id=c.faena_id,
                contrato_plantilla_id=c.id,
            )

        actividad.log(
            db, cid, "creacion", "equipos",
            f"Equipo {patente} ({tipo_equipo}) agregado masivamente" + (f" a '{c.nombre}'" if c else ""),
            user_id=user.id, entidad_tipo="sujeto", entidad_id=s.id,
        )
        creados.append(s)

    db.commit()
    return {
        "creados": len(creados),
        "omitidos": len(omitidos),
        "items": [_out(db, s) for s in creados],
        "detalle_omitidos": omitidos,
    }


@router.get("/equipos/{sid}")
def detalle_equipo(sid: uuid.UUID, db: Session = Depends(get_db),
                   cid: uuid.UUID = Depends(get_company_id),
                   user: User = Depends(get_current_user)):
    return _out(db, _get_sujeto(db, cid, sid, "equipo", user), con_docs=True, user=user)


@router.get("/equipos/{sid}/documentos")
def docs_equipo(sid: uuid.UUID, db: Session = Depends(get_db),
                cid: uuid.UUID = Depends(get_company_id),
                user: User = Depends(get_current_user)):
    """Checklist del equipo (el detalle del sujeto ya lo embebe)."""
    return checklist_out(db, _get_sujeto(db, cid, sid, "equipo", user))


@router.patch("/equipos/{sid}")
def editar_equipo(sid: uuid.UUID, body: EquipoPatch,
                  db: Session = Depends(get_db),
                  cid: uuid.UUID = Depends(get_company_id),
                  user: User = Depends(get_current_user)):
    s = _get_sujeto(db, cid, sid, "equipo", user)
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a modificar")
    if data.get("tipo_equipo"):
        tipo_equipo = TIPOS_EQUIPO_POR_CLAVE.get(normalizar(data["tipo_equipo"]))
        if tipo_equipo is None:
            raise err(422, "TIPO_INVALIDO", "Tipo de equipo no reconocido")
        data["tipo_equipo"] = tipo_equipo
    for k, v in data.items():
        setattr(s, k, v)
    s.updated_at = datetime.now(timezone.utc)
    actividad.log(db, cid, "actualizacion", "equipos",
                  f"{s.nombre} ({s.patente}) actualizado", user_id=user.id,
                  entidad_tipo="sujeto", entidad_id=s.id)
    db.commit()
    return _out(db, s, con_docs=True, user=user)


# ============================================================================
# Baja y borrado (comunes a los dos tipos)
# ============================================================================
def _baja(ruta: str, sid: uuid.UUID, db: Session, cid: uuid.UUID, user: User):
    """Baja lógica: el sujeto deja de contar pero conserva su expediente."""
    s = _get_sujeto(db, cid, sid, TIPO_POR_RUTA[ruta], user)
    s.estado = "baja"
    s.updated_at = datetime.now(timezone.utc)
    actividad.log(db, cid, "actualizacion", ruta,
                  f"{s.nombre} dado de baja", user_id=user.id,
                  entidad_tipo="sujeto", entidad_id=s.id)
    db.commit()
    return {"ok": True, "id": str(s.id), "estado": "baja"}


def _eliminar(ruta: str, sid: uuid.UUID, db: Session, cid: uuid.UUID, user: User):
    """Borrado físico. Las cascadas de la BD arrastran documentos y archivos.

    Los blobs se borran antes de la fila: con la fila ya eliminada no quedaría
    forma de saber qué `blob_path` purgar.
    """
    from ...services.platform.storage import get_storage
    from ...models import Contrato, DocumentoArchivo, PeriodoDocumento, PeriodoLaboral

    s = _get_sujeto(db, cid, sid, TIPO_POR_RUTA[ruta], user)
    if s.contrato_id:
        c = db.get(Contrato, s.contrato_id)
        if c and c.estado == "terminado":
            raise err(409, "CONTRATO_TERMINADO", "El contrato está terminado y su dotación es inmutable")
    if db.scalar(select(Documento.id).where(
            Documento.company_id == cid,
            Documento.sujeto_id == s.id,
            Documento.estado_plataforma == "subido")) is not None:
        raise err(409, "DOCUMENTO_BLOQUEADO", "El sujeto tiene documentos marcados como subidos a plataforma")
    if s.tipo == "trabajador" and s.contrato_id:
        periodos_cerrados = list(db.scalars(select(PeriodoLaboral).where(
            PeriodoLaboral.contrato_id == s.contrato_id,
            PeriodoLaboral.estado == "cerrado",
        )))
        sid_str = str(s.id)
        for p_cer in periodos_cerrados:
            if db.scalar(select(PeriodoDocumento.id).where(
                PeriodoDocumento.periodo_id == p_cer.id,
                PeriodoDocumento.sujeto_id == s.id,
            )) is not None:
                raise err(409, "SUJETO_EN_PERIODO_CERRADO", "El trabajador forma parte de un período laboral cerrado")
            snap = p_cer.nomina_snapshot
            if isinstance(snap, dict):
                for grupo in ("vigentes", "incorporaciones", "bajas"):
                    if any(isinstance(it, dict) and str(it.get("id")) == sid_str for it in (snap.get(grupo) or [])):
                        raise err(409, "SUJETO_EN_PERIODO_CERRADO", "El trabajador forma parte de la nómina congelada de un período cerrado")
    nombre = s.nombre
    doc_ids = [d.id for d in docs_de_sujeto(db, s)]
    archivos = list(db.scalars(
        select(DocumentoArchivo)
        .join(Documento, Documento.id == DocumentoArchivo.documento_id)
        .where(DocumentoArchivo.company_id == cid, Documento.sujeto_id == s.id)))
    arch_ids = [a.id for a in archivos]
    rutas_blobs = [a.blob_path for a in archivos if a.blob_path]
    if arch_ids:
        db.execute(delete(IaReview).where(IaReview.company_id == cid, IaReview.archivo_id.in_(arch_ids)))
    if doc_ids:
        db.execute(delete(DocumentoChunk).where(DocumentoChunk.company_id == cid, DocumentoChunk.documento_id.in_(doc_ids)))
    db.delete(s)
    actividad.log(db, cid, "actualizacion", ruta,
                  f"{nombre} eliminado ({len(rutas_blobs)} archivos purgados)",
                  user_id=user.id)
    db.commit()
    storage = get_storage()
    for ruta_b in rutas_blobs:
        try:
            storage.delete(ruta_b)
        except Exception:
            pass
    return {"ok": True, "archivos_eliminados": len(rutas_blobs)}


@router.post("/personal/{sid}/baja")
def baja_trabajador(sid: uuid.UUID, db: Session = Depends(get_db),
                    cid: uuid.UUID = Depends(get_company_id),
                    user: User = Depends(get_current_user)):
    return _baja("personal", sid, db, cid, user)


@router.post("/equipos/{sid}/baja")
def baja_equipo(sid: uuid.UUID, db: Session = Depends(get_db),
                cid: uuid.UUID = Depends(get_company_id),
                user: User = Depends(get_current_user)):
    return _baja("equipos", sid, db, cid, user)


@router.delete("/personal/{sid}")
def eliminar_trabajador(sid: uuid.UUID, db: Session = Depends(get_db),
                        cid: uuid.UUID = Depends(get_company_id),
                        user: User = Depends(get_current_user)):
    return _eliminar("personal", sid, db, cid, user)


@router.delete("/equipos/{sid}")
def eliminar_equipo(sid: uuid.UUID, db: Session = Depends(get_db),
                    cid: uuid.UUID = Depends(get_company_id),
                    user: User = Depends(get_current_user)):
    return _eliminar("equipos", sid, db, cid, user)



@router.post("/personal/{sid}/reutilizar-vigentes")
def reutilizar_vigentes_personal(sid: uuid.UUID, db: Session = Depends(get_db),
                                 cid: uuid.UUID = Depends(get_company_id),
                                 user: User = Depends(get_current_user)):
    """Req 12: Reutiliza en 1 clic todos los documentos vigentes disponibles de otras acreditaciones."""
    s = _get_sujeto(db, cid, sid, "trabajador", user)
    from .contratos import _reutilizar_documentos
    reut = _reutilizar_documentos(db, cid, s, user=user)
    from ...services.platform.vencimientos import recalcular_sujeto
    recalcular_sujeto(db, s.id)
    db.commit()
    return {"ok": True, "reutilizados": reut, "sujeto": _out(db, s, con_docs=True, user=user)}


@router.post("/equipos/{sid}/reutilizar-vigentes")
def reutilizar_vigentes_equipo(sid: uuid.UUID, db: Session = Depends(get_db),
                               cid: uuid.UUID = Depends(get_company_id),
                               user: User = Depends(get_current_user)):
    """Req 12: Reutiliza en 1 clic todos los documentos vigentes disponibles de otras acreditaciones."""
    s = _get_sujeto(db, cid, sid, "equipo", user)
    from .contratos import _reutilizar_documentos
    reut = _reutilizar_documentos(db, cid, s, user=user)
    from ...services.platform.vencimientos import recalcular_sujeto
    recalcular_sujeto(db, s.id)
    db.commit()
    return {"ok": True, "reutilizados": reut, "sujeto": _out(db, s, con_docs=True, user=user)}


# ============================================================================
# Ley 21.719 — Derechos ARCO+ (Portabilidad y Anonimización compatible con cierres)
# ============================================================================
class AnonimizarIn(BaseModel):
    motivo: str = Field(..., min_length=5, max_length=500)


def _rut_seudonimo(sujeto_id: uuid.UUID) -> str:
    clave = (settings.arco_hmac_secret or settings.jwt_secret).encode("utf-8")
    digest = hmac.new(
        clave,
        f"arco-rut:{sujeto_id}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    cuerpo = 90_000_000 + (int.from_bytes(digest[:4], "big") % 9_999_999)
    s_cuerpo = str(cuerpo)
    suma, factor = 0, 2
    for ch in reversed(s_cuerpo):
        suma += int(ch) * factor
        factor = 2 if factor == 7 else factor + 1
    resto = 11 - (suma % 11)
    dv = "0" if resto == 11 else "K" if resto == 10 else str(resto)
    return normalizar_rut(f"{s_cuerpo}-{dv}") or f"{s_cuerpo[:2]}.{s_cuerpo[2:5]}.{s_cuerpo[5:]}-{dv}"


@router.get("/personal/{sid}/portabilidad")
def portabilidad_trabajador(
    sid: uuid.UUID,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Exporta datos personales del trabajador en formato estructurado (Ley 21.719 Art. 9)."""
    if user.role not in ("admin", "company", "rrhh"):
        raise err(403, "ROL_INSUFICIENTE", "Solo empresa, RR.HH. o administrador pueden exportar portabilidad")
    s = _get_sujeto(db, cid, sid, "trabajador", user)
    docs = docs_de_sujeto(db, s)
    docs_export = []
    for doc in docs:
        fam, tipo_ia = inferir_clasificacion_documento(doc.titulo, contexto="trabajador")
        item_doc = {
            "id": str(doc.id),
            "titulo": doc.titulo,
            "familia": fam,
            "estado": doc.estado,
            "estado_calc": doc.estado_calc,
            "vence": doc.vence.isoformat() if doc.vence else None,
            "archivos": [
                {
                    "id": str(a.id),
                    "filename": a.filename,
                    "sha256": a.sha256,
                    "size_bytes": a.size_bytes,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                }
                for a in doc.archivos
            ],
        }
        docs_export.append(sanitizar_privacidad_medica(item_doc, user.role, tipo_documento_ia=tipo_ia))

    periodos_docs = list(db.scalars(
        select(PeriodoDocumento).where(PeriodoDocumento.sujeto_id == s.id)
    ).all())
    actividad.log(
        db, cid, "visualizacion", "arco",
        f"Portabilidad ARCO+ generada para trabajador {s.id}",
        user_id=user.id, entidad_tipo="sujeto", entidad_id=s.id,
        metadata={"derecho": "portabilidad", "documentos_count": len(docs_export)},
    )
    db.commit()
    return {
        "estandar": "Ley 21.719 Art. 9",
        "generado_en": datetime.now(timezone.utc).isoformat(),
        "titular": {
            "id": str(s.id),
            "nombre": s.nombre,
            "rut": s.rut,
            "cargo": s.cargo,
            "email": s.email,
            "telefono": s.telefono,
            "estado": s.estado,
            "contrato_id": str(s.contrato_id) if s.contrato_id else None,
            "anonimizado_at": s.anonimizado_at.isoformat() if s.anonimizado_at else None,
        },
        "documentos": docs_export,
        "periodos_laborales": [
            {
                "periodo_id": str(pd.periodo_id),
                "periodo_documento_id": str(pd.id),
                "nombre": pd.nombre,
                "estado": pd.estado,
            }
            for pd in periodos_docs
        ],
    }


@router.post("/personal/{sid}/anonimizar")
def anonimizar_trabajador(
    sid: uuid.UUID,
    body: AnonimizarIn,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(require_company),
):
    """Seudonimiza PII del trabajador preservando trazabilidad e inmutabilidad de períodos cerrados."""
    s = _get_sujeto(db, cid, sid, "trabajador", user)
    ahora = datetime.now(timezone.utc)
    motivo = body.motivo.strip()

    rut_original = s.rut
    rut_hmac = hmac_rut_suprimido(cid, rut_original)

    s.nombre = f"TRABAJADOR ANONIMIZADO {str(s.id)[:8].upper()}"
    s.rut = _rut_seudonimo(s.id)
    s.email = None
    s.telefono = None
    s.datos_verificados = {}
    s.estado = "baja"
    s.anonimizado_at = ahora
    s.anonimizado_por = user.id
    s.anonimizacion_motivo = motivo
    s.updated_at = ahora

    docs = docs_de_sujeto(db, s)
    doc_ids = [d.id for d in docs]
    if doc_ids:
        db.execute(delete(DocumentoChunk).where(
            DocumentoChunk.company_id == cid,
            DocumentoChunk.documento_id.in_(doc_ids),
        ))
        arch_ids = list(db.scalars(
            select(DocumentoArchivo.id).where(
                DocumentoArchivo.company_id == cid,
                DocumentoArchivo.documento_id.in_(doc_ids),
            )
        ).all())
        if arch_ids:
            revs = list(db.scalars(
                select(IaReview).where(IaReview.company_id == cid, IaReview.archivo_id.in_(arch_ids))
            ).all())
            for rev in revs:
                if isinstance(rev.campos_extraidos, dict):
                    limpio = dict(rev.campos_extraidos)
                    for k in ("RUN", "rut", "nombre_completo", "nombre", "Nombre", "GlosaConclusion", "Restricciones"):
                        limpio.pop(k, None)
                    rev.campos_extraidos = limpio

    meta_arco: dict = {"derecho": "anonimizar", "motivo": motivo}
    if rut_hmac:
        meta_arco["rut_hmac"] = rut_hmac

    actividad.log(
        db, cid, "actualizacion", "arco",
        f"Trabajador {s.id} seudonimizado (ARCO+)",
        user_id=user.id, entidad_tipo="sujeto", entidad_id=s.id,
        metadata=meta_arco,
    )
    db.commit()
    return {
        "ok": True,
        "id": str(s.id),
        "rut_seudonimo": s.rut,
        "estado": s.estado,
        "anonimizado_at": s.anonimizado_at.isoformat(),
    }
