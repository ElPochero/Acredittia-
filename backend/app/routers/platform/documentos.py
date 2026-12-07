"""Documentos y archivos: listado transversal y ciclo de subida por SAS (§10).



**Los archivos no pasan por la API.** El flujo es de tres pasos y es el mismo en

Azure y en desarrollo:



1. `POST /documentos/{id}/upload-url` → la API valida extensión y tamaño y emite

   una SAS de escritura con el `blob_path` ya calculado.

2. El navegador hace `PUT` del archivo contra `upload_url` (en Azure va directo

   al blob; con `STORAGE_BACKEND=local` va a `PUT /blobs/upload`, que es el mismo

   contrato).

3. `POST /documentos/{id}/archivos` con `{blob_path, filename}` → la API

   comprueba que el blob existe, lee su tamaño, registra el archivo, crea el job

   de revisión IA en `queued` y responde 201.



De ahí que la revisión IA sea **asíncrona**: el endpoint de confirmación no lee

el archivo ni espera al modelo. El documento sigue en `falta` hasta que la tarea

`revisar_documento` aplica el veredicto; el frontend hace polling en

`GET /ia/revisiones/{job_id}`.



`GET /documentos` es el listado transversal de la empresa: es lo que consumen el

calendario, los reportes y las vistas de vencimientos, y por eso resuelve el

dueño de cada documento (sujeto o contrato) en la propia fila.

"""

from __future__ import annotations



import hashlib

import logging

import mimetypes

import os

import uuid

from datetime import date, datetime, timezone



from fastapi import APIRouter, Depends, HTTPException, Query

from pydantic import BaseModel, Field

from sqlalchemy import and_, func, or_, select

from sqlalchemy.exc import IntegrityError

from sqlalchemy.orm import Session, joinedload



from ...config import ALLOWED_EXTENSIONS, settings

from ...database import get_db

from ...deps import (Page, aplicar_orden, contrato_scope,
                    contratos_autorizados_ids, err, get_company_id,
                    get_current_user, paginacion, require_contrato, sobre)

from ...models import (Contrato, Documento, DocumentoArchivo, IaReview,
                       RequisitoTemplate, Sujeto, User)

from ...services.platform import actividad

from ...services.platform.checklist import calc_estado_doc, vencimiento_por_plantilla

from ...services.platform.jobs import enqueue

from ...services.platform.storage import (EXT_CONTENT_TYPES, get_storage,
                                          make_blob_path, validar_blob_path,
                                          validar_magic_bytes)

from ...services.platform.tasks import contexto_de_documento

from ...services.platform.validador_documental import ROLES_SALUD_AUTORIZADOS, inferir_clasificacion_documento

from ...services.platform.vencimientos import recalcular_sujeto



logger = logging.getLogger("acredittia.documentos")



router = APIRouter(prefix="/documentos", tags=["documentos"])



ESTADOS_CALC: tuple[str, ...] = ("ok", "porvenc", "venc", "falta")
AMBITOS_DOC: tuple[str, ...] = ("empresa", "personal", "equipo")
TIPOS_REQUISITO: tuple[str, ...] = (
    "legal", "medico", "capacitacion", "certificacion", "tecnico", "medioambiental",
)
VALIDACIONES_IA: tuple[str, ...] = (
    "validado", "con_observaciones", "con_errores", "sin_validar",
)



ORDEN_DOCUMENTOS = {"titulo", "estado", "estado_calc", "vence", "obligatorio",

                    "created_at", "updated_at"}



MAX_BYTES = settings.max_upload_mb * 1024 * 1024





class DocPatch(BaseModel):

    estado: str | None = None      # ok | falta

    vence: date | None = None

    estado_plataforma: str | None = None  # sin_subir | subido





class UploadUrlIn(BaseModel):

    filename: str

    content_type: str | None = None

    size_bytes: int | None = None





class ConfirmarArchivoIn(BaseModel):

    blob_path: str

    filename: str

    expected_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")





# ============================================================================

# Serializadores

# ============================================================================

def resolver_mapa_plataformas(db: Session, cid: uuid.UUID, contrato_id: uuid.UUID | None) -> dict:

    """Resuelve el mapa de plataformas y requisitos del contrato para doc_out.

    Permite asociar a cada documento su plataforma asignada real y plataforma_id.

    """

    if not contrato_id:

        return {}



    from ...models import Contrato, ContratoPlataforma, ContratoRequisito, FaenaPlataforma



    id_a_nombre: dict[str, str] = {}

    slug_a_id: dict[str, str] = {}



    plats = list(db.scalars(

        select(ContratoPlataforma).where(

            ContratoPlataforma.company_id == cid,

            ContratoPlataforma.contrato_id == contrato_id,

        )

    ))

    for p in plats:

        id_a_nombre[str(p.id)] = p.nombre

        slug_a_id[p.nombre.strip().lower()] = str(p.id)



    contrato = db.get(Contrato, contrato_id)

    if contrato and contrato.faena_id:

        faena_plats = list(db.scalars(

            select(FaenaPlataforma).where(FaenaPlataforma.faena_id == contrato.faena_id)

        ))

        for fp in faena_plats:

            if str(fp.id) not in id_a_nombre:

                id_a_nombre[str(fp.id)] = fp.nombre

            slug_a_id.setdefault(fp.nombre.strip().lower(), str(fp.id))



    reqs = list(db.scalars(

        select(ContratoRequisito).where(

            ContratoRequisito.company_id == cid,

            ContratoRequisito.contrato_id == contrato_id,

            ContratoRequisito.activo.is_(True),

        )

    ))



    por_template: dict[str, tuple[str, str | None]] = {}

    por_titulo: dict[str, tuple[str, str | None]] = {}



    for r in reqs:

        if r.vinculo_tipo == "plataforma" and r.vinculo_ref:

            ref_str = str(r.vinculo_ref)

            nom = id_a_nombre.get(ref_str)

            if not nom:

                cp = db.get(ContratoPlataforma, r.vinculo_ref)

                if cp:

                    nom = cp.nombre

                    id_a_nombre[ref_str] = nom

            if nom:

                if r.requisito_template_id:

                    por_template[str(r.requisito_template_id)] = (nom, ref_str)

                por_titulo[r.titulo.strip().lower()] = (nom, ref_str)



    return {

        "id_a_nombre": id_a_nombre,

        "slug_a_id": slug_a_id,

        "por_template": por_template,

        "por_titulo": por_titulo,

    }





def resolver_plataforma_doc(d: Documento, mapa: dict | None) -> tuple[str | None, str | None]:

    """Devuelve (plataforma_nombre, plataforma_id) para un documento."""

    if not mapa:

        plat = d.template.plataforma if d.template else None

        return plat, None



    if d.template_id and str(d.template_id) in mapa.get("por_template", {}):

        return mapa["por_template"][str(d.template_id)]



    tit = (d.titulo or "").strip().lower()

    if tit in mapa.get("por_titulo", {}):

        return mapa["por_titulo"][tit]



    if d.template and d.template.plataforma:

        nom = d.template.plataforma

        ref = mapa.get("slug_a_id", {}).get(nom.strip().lower())

        return nom, ref



    return None, None





def doc_out(

    d: Documento,

    archivos: int | None = None,

    plataforma: str | None = None,

    plataforma_id: str | None = None,

    ia_resultado: str | None = None,

) -> dict:

    """Documento con su checklist. Lo importan `sujetos.py` y `contratos.py`.



    Con `archivos` se informa solo el conteo y no la lista: en los listados

    transversales cargar los archivos de cada fila sería un N+1 por documento.

    """

    dias = (d.vence - date.today()).days if d.vence else None

    if plataforma is None:

        plataforma = getattr(d, "_plataforma", None)

    if plataforma_id is None:

        plataforma_id = getattr(d, "_plataforma_id", None)

    plat = plataforma if plataforma is not None else (d.template.plataforma if d.template else None)

    ia_res = ia_resultado if ia_resultado is not None else getattr(d, "_ia_resultado", None)

    salida = {

        "id": str(d.id), "titulo": d.titulo, "obligatorio": d.obligatorio,

        "estado": d.estado, "estado_calc": d.estado_calc,

        "vence": d.vence.isoformat() if d.vence else None,

        "dias_para_vencer": dias, "es_emsipor": d.es_emsipor,

        "template_id": str(d.template_id) if d.template_id else None,

        "ejemplo_clave": d.template.ejemplo_clave if d.template else None,

        "tipo_requisito": d.template.tipo if d.template else None,

        "codigo": d.template.codigo if d.template else None,

        "plataforma": plat,

        "plataforma_id": plataforma_id,

        "ia_resultado": ia_res,

        "reutilizado_de": d.reutilizado_de,

        "estado_plataforma": getattr(d, "estado_plataforma", None) or "sin_subir",

    }

    if archivos is None:

        salida["archivos"] = [{

            "id": str(a.id), "filename": a.filename, "size_bytes": a.size_bytes,

            "content_type": a.content_type,

            "sha256": a.sha256,

            "hash_alg": getattr(a, "hash_alg", "sha256"),

            "created_at": a.created_at.isoformat() if a.created_at else None,

            "ia_review_id": str(a.ia_review_id) if a.ia_review_id else None,

        } for a in d.archivos]

        salida["archivos_count"] = len(salida["archivos"])

    else:

        salida["archivos_count"] = archivos

    return salida





def _dueno_out(d: Documento, s: Sujeto | None, c: Contrato | None) -> dict | None:

    """Dueño resuelto del documento. `sujeto_id` XOR `contrato_id` en la BD."""

    if s is not None:

        return {"tipo": s.tipo, "id": str(s.id),

                "nombre": s.nombre or s.patente or "",

                "rut": s.rut, "patente": s.patente}

    if c is not None:

        return {"tipo": "contrato", "id": str(c.id), "nombre": c.nombre,

                "codigo": c.codigo}

    return None





def _fila_out(d: Documento, s: Sujeto | None, c: Contrato | None,

              archivos: int, plataforma: str | None = None,

              plataforma_id: str | None = None,

              ia_resultado: str | None = None) -> dict:

    salida = doc_out(
        d,
        archivos=archivos,
        plataforma=plataforma,
        plataforma_id=plataforma_id,
        ia_resultado=ia_resultado,
    )

    salida["dueno"] = _dueno_out(d, s, c)

    salida["contrato_id"] = str(d.contrato_id or (s.contrato_id if s else "")) or None

    return salida


def _ia_resultados_por_documento(
    db: Session, cid: uuid.UUID, doc_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Último resultado de validación IA (sobre archivos activos) por documento."""
    if not doc_ids:
        return {}
    filas = db.execute(
        select(DocumentoArchivo.documento_id, IaReview.resultado)
        .join(IaReview, IaReview.id == DocumentoArchivo.ia_review_id)
        .where(
            DocumentoArchivo.company_id == cid,
            DocumentoArchivo.documento_id.in_(doc_ids),
            DocumentoArchivo.deleted_at.is_(None),
            IaReview.resultado.is_not(None),
        )
        .order_by(DocumentoArchivo.created_at.desc(), IaReview.created_at.desc())
    ).all()
    res: dict[uuid.UUID, str] = {}
    for doc_id, resultado in filas:
        if doc_id not in res and resultado:
            res[doc_id] = resultado
    return res





# ============================================================================

# Helpers

# ============================================================================

def _contrato_del_doc(db: Session, d: Documento) -> uuid.UUID | None:

    """Contrato al que pertenece el documento, sea su dueño o el de su sujeto."""

    if d.contrato_id:

        return d.contrato_id

    if d.sujeto_id:

        s = d.sujeto or db.get(Sujeto, d.sujeto_id)

        return s.contrato_id if s else None

    return None





def _get_doc(db: Session, cid: uuid.UUID, doc_id: uuid.UUID,

             user: User | None = None) -> Documento:

    d = db.get(Documento, doc_id)

    if not d or d.company_id != cid:

        raise err(404, "NO_ENCONTRADO", "Documento no existe")

    if user is not None:

        contrato_id = _contrato_del_doc(db, d)

        if contrato_id:

            require_contrato(contrato_id, user)

    return d





def _get_archivo(db: Session, cid: uuid.UUID, d: Documento,

                 archivo_id: uuid.UUID) -> DocumentoArchivo:

    a = db.get(DocumentoArchivo, archivo_id)

    if not a or a.company_id != cid or a.documento_id != d.id or a.deleted_at is not None:

        raise err(404, "NO_ENCONTRADO", "Archivo no existe")

    return a


def _verificar_doc_mutable(

    db: Session, d: Documento, user: User, *, permitir_desbloqueo_plataforma: bool = False

) -> None:

    cid_contrato = _contrato_del_doc(db, d)

    if cid_contrato:

        c = db.get(Contrato, cid_contrato)

        if c is not None and c.estado == "terminado":

            raise err(409, "CONTRATO_TERMINADO", "El contrato está terminado y su documentación es inmutable")

    if getattr(d, "estado_plataforma", "sin_subir") == "subido" and not permitir_desbloqueo_plataforma:

        raise err(409, "DOCUMENTO_BLOQUEADO", "El documento ya fue subido a plataforma mandante y es inmutable")





def _valida_extension(filename: str) -> str:

    ext = os.path.splitext(filename or "")[1].lower()

    if ext not in ALLOWED_EXTENSIONS:

        raise err(400, "EXTENSION_NO_PERMITIDA",

                  f"Extensiones permitidas: {', '.join(sorted(ALLOWED_EXTENSIONS))}")

    return ext





def _dueno_blob(d: Documento) -> tuple[str, uuid.UUID]:

    return ("sujeto", d.sujeto_id) if d.sujeto_id else ("contrato", d.contrato_id)





# ============================================================================

# §10.1 — Listado transversal

# ============================================================================

@router.get("")

def listar(sujeto_id: uuid.UUID | None = Query(None),

           contrato_id: uuid.UUID | None = Query(None),

           ambito: str | None = Query(None),

           plataforma: str | None = Query(None),

           tipo_requisito: str | None = Query(None),

           validacion_ia: str | None = Query(None),

           estado: str | None = Query(None),

           estado_calc: str | None = Query(None),

           obligatorio: bool | None = Query(None),

           es_emsipor: bool | None = Query(None),

           vence_antes: date | None = Query(None),

           vence_despues: date | None = Query(None),

           p: Page = Depends(paginacion),

           db: Session = Depends(get_db),

           cid: uuid.UUID = Depends(get_company_id),

           user: User = Depends(get_current_user)):

    """Todos los documentos de la empresa, con su dueño resuelto.



    Es el listado que necesitan el dashboard, el calendario y los reportes: sin

    él habría que recorrer sujeto a sujeto para responder «qué vence este mes».

    `vence_antes` y `vence_despues` son inclusivos y descartan los documentos sin

    fecha, que por definición no vencen.



    El filtro por contrato cubre las dos rutas del dueño (`documentos.contrato_id`

    para el ámbito empresa y `sujetos.contrato_id` para personal y equipos).

    """

    if estado and estado not in ("ok", "falta"):

        raise err(400, "ESTADO_INVALIDO", "Estado debe ser 'ok' o 'falta'")

    if estado_calc and estado_calc not in ESTADOS_CALC:

        raise err(400, "ESTADO_CALC_INVALIDO",

                  f"estado_calc debe ser uno de: {', '.join(ESTADOS_CALC)}")

    if ambito and ambito not in AMBITOS_DOC:

        raise err(400, "AMBITO_INVALIDO",

                  f"ambito debe ser uno de: {', '.join(AMBITOS_DOC)}")

    if tipo_requisito and tipo_requisito not in TIPOS_REQUISITO:

        raise err(400, "TIPO_REQUISITO_INVALIDO",

                  f"tipo_requisito debe ser uno de: {', '.join(TIPOS_REQUISITO)}")

    if validacion_ia and validacion_ia not in VALIDACIONES_IA:

        raise err(400, "VALIDACION_IA_INVALIDA",

                  f"validacion_ia debe ser uno de: {', '.join(VALIDACIONES_IA)}")

    if vence_antes and vence_despues and vence_antes < vence_despues:

        raise err(400, "RANGO_INVALIDO",

                  "'vence_antes' no puede ser anterior a 'vence_despues'")

    if contrato_id:

        require_contrato(contrato_id, user)



    q = (select(Documento, Sujeto, Contrato)

         .select_from(Documento)

         .outerjoin(Sujeto, Sujeto.id == Documento.sujeto_id)

         .outerjoin(Contrato, Contrato.id == Documento.contrato_id)

         .outerjoin(RequisitoTemplate, RequisitoTemplate.id == Documento.template_id)

         .options(joinedload(Documento.template))

         .where(Documento.company_id == cid))



    permitidos = contratos_autorizados_ids(db, cid, user)
    if permitidos is not None:
        if contrato_id and contrato_id not in permitidos:
            raise err(404, "NO_ENCONTRADO", "Recurso inexistente")
        efectivo = contrato_id or (permitidos[0] if len(permitidos) == 1 else None)
        mapa = resolver_mapa_plataformas(db, cid, efectivo) if efectivo else None
        if contrato_id:
            q = q.where(or_(Documento.contrato_id == contrato_id,
                            Sujeto.contrato_id == contrato_id))
        else:
            q = q.where(or_(Documento.contrato_id.in_(permitidos),
                            Sujeto.contrato_id.in_(permitidos)))
    else:
        efectivo = contrato_id
        mapa = resolver_mapa_plataformas(db, cid, efectivo) if efectivo else None
        if efectivo:
            q = q.where(or_(Documento.contrato_id == efectivo,
                            Sujeto.contrato_id == efectivo))

    if sujeto_id:

        q = q.where(Documento.sujeto_id == sujeto_id)

    if ambito == "empresa":

        q = q.where(Documento.sujeto_id.is_(None))

    elif ambito == "personal":

        q = q.where(Sujeto.tipo == "trabajador")

    elif ambito == "equipo":

        q = q.where(Sujeto.tipo == "equipo")

    if tipo_requisito:

        q = q.where(RequisitoTemplate.tipo == tipo_requisito)

    if plataforma:

        plat_clean = plataforma.strip()

        plat_norm = plat_clean.lower()

        if mapa:

            matched_tids = [
                uuid.UUID(tid)
                for tid, (pnom, _) in mapa.get("por_template", {}).items()
                if pnom.strip().lower() == plat_norm
            ]
            matched_tits = [
                tit
                for tit, (pnom, _) in mapa.get("por_titulo", {}).items()
                if pnom.strip().lower() == plat_norm
            ]
            other_tids = [
                uuid.UUID(tid)
                for tid, (pnom, _) in mapa.get("por_template", {}).items()
                if pnom.strip().lower() != plat_norm
            ]
            other_tits = [
                tit
                for tit, (pnom, _) in mapa.get("por_titulo", {}).items()
                if pnom.strip().lower() != plat_norm
            ]
            conds = []
            if matched_tids:
                conds.append(Documento.template_id.in_(matched_tids))
            if matched_tits:
                conds.append(func.lower(func.trim(Documento.titulo)).in_(matched_tits))
            fallback = RequisitoTemplate.plataforma.ilike(plat_clean)
            if other_tids:
                fallback = and_(
                    fallback,
                    or_(Documento.template_id.is_(None), ~Documento.template_id.in_(other_tids)),
                )
            if other_tits:
                fallback = and_(
                    fallback, ~func.lower(func.trim(Documento.titulo)).in_(other_tits)
                )
            conds.append(fallback)
            q = q.where(or_(*conds))
        else:
            q = q.where(RequisitoTemplate.plataforma.ilike(plat_clean))

    if validacion_ia:
        ultimo_ia = (
            select(IaReview.resultado)
            .select_from(DocumentoArchivo)
            .join(IaReview, IaReview.id == DocumentoArchivo.ia_review_id)
            .where(
                DocumentoArchivo.documento_id == Documento.id,
                DocumentoArchivo.company_id == cid,
                DocumentoArchivo.deleted_at.is_(None),
                IaReview.resultado.is_not(None),
            )
            .order_by(DocumentoArchivo.created_at.desc(), IaReview.created_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        if validacion_ia == "sin_validar":
            q = q.where(ultimo_ia.is_(None))
        else:
            q = q.where(ultimo_ia == validacion_ia)

    if estado:

        q = q.where(Documento.estado == estado)

    if estado_calc:

        q = q.where(Documento.estado_calc == estado_calc)

    if obligatorio is not None:

        q = q.where(Documento.obligatorio.is_(obligatorio))

    if es_emsipor is not None:

        q = q.where(Documento.es_emsipor.is_(es_emsipor))

    if vence_despues:

        q = q.where(Documento.vence.is_not(None), Documento.vence >= vence_despues)

    if vence_antes:

        q = q.where(Documento.vence.is_not(None), Documento.vence <= vence_antes)

    if p.search:

        like = f"%{p.search}%"
        q = q.where(or_(
            Documento.titulo.ilike(like),
            Sujeto.nombre.ilike(like),
            Sujeto.rut.ilike(like),
            Sujeto.patente.ilike(like),
            Contrato.nombre.ilike(like),
            RequisitoTemplate.codigo.ilike(like),
        ))



    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0

    q = aplicar_orden(q, Documento, p.sort, ORDEN_DOCUMENTOS, "titulo")

    filas = db.execute(q.offset(p.offset).limit(p.page_size)).unique().all()



    from .reportes import _archivos_por_documento      # conteo en una sola query

    doc_ids = [f[0].id for f in filas]
    conteos = _archivos_por_documento(db, cid, doc_ids)
    ia_map = _ia_resultados_por_documento(db, cid, doc_ids)

    items = []
    for f in filas:
        plat_nom, plat_id = resolver_plataforma_doc(f[0], mapa) if mapa else (None, None)
        items.append(_fila_out(
            f[0], f[1], f[2], conteos.get(f[0].id, 0),
            plataforma=plat_nom, plataforma_id=plat_id,
            ia_resultado=ia_map.get(f[0].id),
        ))

    return sobre(items, total, p)





@router.get("/{doc_id}")

def detalle(doc_id: uuid.UUID, db: Session = Depends(get_db),

            cid: uuid.UUID = Depends(get_company_id),

            user: User = Depends(get_current_user)):

    d = _get_doc(db, cid, doc_id, user)

    if _es_medico(d) and user.role in ROLES_SALUD_AUTORIZADOS:

        actividad.log(

            db, cid, "visualizacion", "documentos",

            f"Consulta de expediente médico '{d.titulo}'",

            user_id=user.id, entidad_tipo="documento", entidad_id=d.id,

            metadata={"es_medico": True},

        )

        db.commit()

    return doc_out(d)





class BulkEstadoPlataformaIn(BaseModel):

    documento_ids: list[uuid.UUID]

    estado_plataforma: str  # subido | sin_subir

    plataforma: str | None = None

    usuario_plataforma: str | None = None





@router.patch("/bulk-estado-plataforma")

def bulk_estado_plataforma(

    body: BulkEstadoPlataformaIn,

    db: Session = Depends(get_db),

    cid: uuid.UUID = Depends(get_company_id),

    user: User = Depends(get_current_user),

):

    """Actualiza en bloque el estado_plataforma de los documentos seleccionados."""

    if body.estado_plataforma not in ("subido", "sin_subir"):

        raise err(400, "ESTADO_PLATAFORMA_INVALIDO", "estado_plataforma debe ser 'subido' o 'sin_subir'")



    if not body.documento_ids:

        return {"actualizados": 0, "documento_ids": []}



    docs = list(db.scalars(

        select(Documento).where(

            Documento.id.in_(body.documento_ids),

            Documento.company_id == cid,

        )

    ))



    if len(docs) != len(set(body.documento_ids)):

        raise err(404, "DOCUMENTO_NO_ENCONTRADO", "Uno o más documentos no existen o no pertenecen a la empresa")



    for d in docs:

        ct_doc = d.contrato_id or (d.sujeto.contrato_id if d.sujeto else None)

        if ct_doc:

            require_contrato(ct_doc, user)

        _verificar_doc_mutable(db, d, user, permitir_desbloqueo_plataforma=(body.estado_plataforma == "sin_subir"))

        if d.estado_plataforma == "subido" and body.estado_plataforma == "sin_subir":

            if user.role not in ("admin", "company"):

                raise err(403, "SIN_PERMISO_DESBLOQUEO", "Solo admin o empresa pueden revertir estado_plataforma subido")

        d.estado_plataforma = body.estado_plataforma

        d.updated_at = datetime.now(timezone.utc)



    actividad.log(

        db,

        cid,

        "actualizacion",

        "plataformas",

        f"{len(docs)} documento(s) marcados '{body.estado_plataforma}' para plataforma '{body.plataforma or 'General'}'"

        + (f" con usuario '{body.usuario_plataforma}'" if body.usuario_plataforma else ""),

        user_id=user.id,

        entidad_tipo="documento",

        entidad_id=docs[0].id if docs else None,

    )



    db.commit()



    return {

        "actualizados": len(docs),

        "documento_ids": [str(d.id) for d in docs],

    }





@router.patch("/{doc_id}")

def editar(doc_id: uuid.UUID, body: DocPatch, db: Session = Depends(get_db),

           cid: uuid.UUID = Depends(get_company_id),

           user: User = Depends(get_current_user)):

    """Marca el documento a mano (ok / falta) y fija o deriva su vencimiento.



    Al pasar a `ok` sin `vence` se intenta derivarlo de `vigencia_meses` de la

    plantilla del requisito: sin fecha el documento quedaría `ok` para siempre y

    los estados `porvenc` y `venc` no se activarían nunca. Si se derivó se avisa

    con `vence_derivado: true`, porque es una fecha que el usuario no escribió.

    """

    d = _get_doc(db, cid, doc_id, user)

    data = body.model_dump(exclude_unset=True)

    if not data:

        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a modificar")



    desbloqueando_plataforma = (

        "estado_plataforma" in data

        and data["estado_plataforma"] == "sin_subir"

        and d.estado_plataforma == "subido"

        and "estado" not in data

        and "vence" not in data

    )

    _verificar_doc_mutable(db, d, user, permitir_desbloqueo_plataforma=desbloqueando_plataforma)



    if desbloqueando_plataforma and user.role not in ("admin", "company"):

        raise err(403, "SIN_PERMISO_DESBLOQUEO", "Solo admin o empresa pueden revertir estado_plataforma subido")



    if "estado" in data and data["estado"] is not None:

        if data["estado"] not in ("ok", "falta"):

            raise err(400, "TRANSICION_INVALIDA", "Estado debe ser ok o falta")

        d.estado = data["estado"]

    if "vence" in data and data["vence"] is not None:

        d.vence = data["vence"]

    if "estado_plataforma" in data and data["estado_plataforma"] is not None:

        if data["estado_plataforma"] not in ("sin_subir", "subido"):

            raise err(400, "ESTADO_PLATAFORMA_INVALIDO", "estado_plataforma debe ser 'sin_subir' o 'subido'")

        d.estado_plataforma = data["estado_plataforma"]



    derivado = False

    if d.estado == "ok" and d.vence is None:

        d.vence = vencimiento_por_plantilla(db, d)

        derivado = d.vence is not None



    d.estado_calc = calc_estado_doc(d)

    d.updated_at = datetime.now(timezone.utc)

    if d.sujeto_id:

        recalcular_sujeto(db, d.sujeto_id)

    actividad.log(db, cid, "actualizacion", "documentos",

                  f"'{d.titulo}' marcado {d.estado}"

                  + (f"; vence derivado de la plantilla ({d.vence})" if derivado

                     else ""),

                  user_id=user.id, entidad_tipo="documento", entidad_id=d.id)

    db.commit()

    out = doc_out(d)

    out["vence_derivado"] = derivado

    if derivado:

        out["nota"] = ("El vencimiento se derivó de la vigencia de la plantilla "

                       "del requisito porque no se informó ninguna fecha.")

    return out





# ============================================================================

# §10.2 — Subida por SAS

# ============================================================================

@router.post("/{doc_id}/upload-url")

def upload_url(doc_id: uuid.UUID, body: UploadUrlIn,

               db: Session = Depends(get_db),

               cid: uuid.UUID = Depends(get_company_id),

               user: User = Depends(get_current_user)):

    """Emite la SAS de escritura para subir el archivo sin pasar por la API.



    El `blob_path` lo calcula el servidor y NO es negociable: incluye el

    `company_id`, el tipo y el id del dueño y el id del documento, que es lo que

    permite que la ruta del blob sea auditable y que un cliente no pueda escribir

    en el árbol de otra empresa.



    `size_bytes` se valida aquí para no emitir una SAS que el navegador va a usar

    en vano, pero es un dato declarado por el cliente: el tamaño real se vuelve a

    comprobar al confirmar, leyéndolo del propio storage.

    """

    d = _get_doc(db, cid, doc_id, user)

    _verificar_doc_mutable(db, d, user)

    ext = _valida_extension(body.filename)

    if body.size_bytes is not None:



        if body.size_bytes <= 0:



            raise err(400, "ARCHIVO_VACIO", "El archivo está vacío")



        if body.size_bytes > MAX_BYTES:



            raise err(400, "ARCHIVO_MUY_GRANDE",



                      f"Máximo {settings.max_upload_mb} MB")







    tipo, dueno_id = _dueno_blob(d)

    blob_path = make_blob_path(cid, tipo, dueno_id, d.id, body.filename)

    content_type = EXT_CONTENT_TYPES.get(ext, "application/octet-stream")

    sas = get_storage().upload_url(blob_path, content_type)

    logger.info("SAS de subida emitida documento=%s", d.id)

    return {

        "upload_url": sas.upload_url, "blob_path": sas.blob_path,

        "expires_at": sas.expires_at.isoformat(), "headers": sas.headers,

        "method": "PUT", "max_bytes": MAX_BYTES,

        "confirmar_en": f"/api/v1/documentos/{d.id}/archivos",

    }





@router.post("/{doc_id}/archivos", status_code=201)

def confirmar_archivo(doc_id: uuid.UUID, body: ConfirmarArchivoIn,

                      db: Session = Depends(get_db),

                      cid: uuid.UUID = Depends(get_company_id),

                      user: User = Depends(get_current_user)):

    """Confirma un archivo ya subido por SAS y encola su revisión IA.



    No recibe el contenido: recibe la ruta del blob y comprueba contra el storage

    que existe de verdad (400 si no, porque el `PUT` pudo fallar sin que el

    cliente se enterara) y cuánto pesa. El tamaño se lee del storage y no se

    acepta del cliente.



    La revisión IA queda en `queued` y la aplica la tarea `revisar_documento`: el

    documento sigue en `falta` hasta que el job termina. El frontend hace polling

    con `GET /ia/revisiones/{job_id}`.

    """

    d = _get_doc(db, cid, doc_id, user)

    _verificar_doc_mutable(db, d, user)

    _valida_extension(body.filename)



    blob_path = (body.blob_path or "").strip()

    if not blob_path:

        raise err(400, "BLOB_PATH_REQUERIDO", "Falta la ruta del archivo subido")

    # La ruta la emitió `upload-url` con el prefijo exacto del documento.

    tipo, dueno_id = _dueno_blob(d)

    expected_prefix = f"{cid}/{tipo}/{dueno_id}/{d.id}/"

    try:

        validar_blob_path(blob_path, expected_prefix=expected_prefix)

    except ValueError:

        raise err(400, "BLOB_NO_PERMITIDO",

                  "La ruta del blob no corresponde a este documento; use la que "

                  "devuelve POST /documentos/{id}/upload-url")



    # Verificar unicidad antes de tocar el blob en storage para impedir borrado

    # destructivo de blobs ya registrados por otro documento o contrato.

    if db.scalar(select(DocumentoArchivo.id).where(DocumentoArchivo.blob_path == blob_path)) is not None:

        raise err(409, "BLOB_YA_REGISTRADO",

                  "Ese blob ya está asociado a un documento")



    storage = get_storage()

    if not storage.exists(blob_path):

        raise err(400, "BLOB_NO_ENCONTRADO",

                  "El archivo no está en el almacenamiento; vuelva a subirlo "

                  "con la URL de escritura antes de confirmar")

    size = storage.size(blob_path)

    if size is not None and size <= 0:

        storage.delete(blob_path)

        raise err(400, "ARCHIVO_VACIO", "El archivo está vacío")

    if size is not None and size > MAX_BYTES:

        storage.delete(blob_path)

        raise err(400, "ARCHIVO_MUY_GRANDE",

                  f"Máximo {settings.max_upload_mb} MB")

    try:

        cabecera = storage.read(blob_path)[:4096]

        validar_magic_bytes(cabecera, body.filename)

    except ValueError:

        storage.delete(blob_path)

        raise err(400, "CONTENIDO_ARCHIVO_INVALIDO",

                  "El contenido real del archivo no coincide con su extensión")



    digest = storage.sha256(blob_path)

    if body.expected_sha256 and body.expected_sha256.lower() != digest:

        storage.delete(blob_path)

        raise err(422, "HASH_MISMATCH",

                  "El SHA-256 del archivo almacenado no coincide con el esperado")



    archivo = DocumentoArchivo(

        company_id=cid, documento_id=d.id, filename=body.filename,

        blob_path=blob_path,

        content_type=(mimetypes.guess_type(body.filename)[0]

                      or "application/octet-stream"),

        size_bytes=size, sha256=digest, hash_alg="sha256", uploaded_by=user.id,

    )

    db.add(archivo)

    try:

        db.flush()

    except IntegrityError:

        db.rollback()

        raise err(409, "BLOB_YA_REGISTRADO",

                  "Ese blob ya está asociado a un documento")



    d.reutilizado_de = None

    contexto = contexto_de_documento(d)

    review = IaReview(company_id=cid, archivo_id=archivo.id, context=contexto,

                      status="queued",

                      campos_extraidos={"documento_id": str(d.id),

                                        "blob_path": blob_path,

                                        "filename": body.filename})

    db.add(review)

    db.flush()



    actividad.log(db, cid, "subida_documento", "documentos",

                  f"Archivo '{body.filename}' subido a '{d.titulo}'; "

                  f"revisión IA encolada", user_id=user.id,

                  entidad_tipo="documento", entidad_id=d.id)

    db.commit()



    # Se encola DESPUÉS del commit: con QUEUE_BACKEND=inproc la tarea corre en el

    # acto y abre su propia sesión, que solo ve lo ya confirmado.

    enqueue("revisar_documento", archivo_id=str(archivo.id),

            company_id=str(cid), review_id=str(review.id))

    logger.info("archivo %s confirmado en documento %s; review=%s",

                archivo.id, d.id, review.id)

    return {

        "archivo": {

            "id": str(archivo.id), "filename": archivo.filename,

            "blob_path": archivo.blob_path, "size_bytes": archivo.size_bytes,

            "content_type": archivo.content_type,

            "sha256": archivo.sha256, "hash_alg": archivo.hash_alg,

            "created_at": archivo.created_at.isoformat() if archivo.created_at

            else None,

        },

        "ia_review": {"job_id": str(review.id), "status": review.status,

                      "context": contexto},

        "documento": doc_out(d),

        "nota": ("La revisión IA es asíncrona: consulte "

                 f"GET /api/v1/ia/revisiones/{review.id} para ver el veredicto "

                 "y el estado final del documento."),

    }





def _es_medico(d: Documento) -> bool:
    fam, _ = inferir_clasificacion_documento(
        d.titulo,
        contexto=contexto_de_documento(d),
        ejemplo_clave=d.template.ejemplo_clave if d.template else None,
        familia_override=getattr(d.template, "familia_validacion", None) if d.template else None,
        tipo_override=getattr(d.template, "tipo_documento_ia", None) if d.template else None,
    )
    return fam == "TRABAJADORES_EXAMENES"


def _exigir_acceso_medico(d: Documento, user: User, accion: str) -> None:
    if _es_medico(d) and user.role not in ROLES_SALUD_AUTORIZADOS:
        raise err(403, "PRIVACIDAD_MEDICA", f"No tiene permisos para {accion} informes médicos detallados")


@router.get("/{doc_id}/archivos/{archivo_id}/download-url")

def download_url(doc_id: uuid.UUID, archivo_id: uuid.UUID,

                 db: Session = Depends(get_db),

                 cid: uuid.UUID = Depends(get_company_id),

                 user: User = Depends(get_current_user)):

    """Emite una SAS de lectura de corta vida para descargar el archivo.



    Sustituye a la descarga por streaming: el contenido no pasa por la API, así

    que un PDF de 20 MB no ocupa un worker durante toda la transferencia. La URL

    caduca en `SAS_DOWNLOAD_TTL_MIN` minutos y no debe cachearse.

    """

    d = _get_doc(db, cid, doc_id, user)

    _exigir_acceso_medico(d, user, "descargar")

    a = _get_archivo(db, cid, d, archivo_id)

    es_med = _es_medico(d)

    if es_med or d.sujeto_id is not None:

        actividad.log(

            db, cid, "visualizacion", "documentos",

            f"Descarga autorizada de documento '{d.titulo}'",

            user_id=user.id, entidad_tipo="documento", entidad_id=d.id,

            metadata={

                "archivo_id": str(a.id),

                "es_medico": es_med,

                "sujeto_id": str(d.sujeto_id) if d.sujeto_id else None,

            },

        )

        db.commit()

    dl = get_storage().download_url(a.blob_path, a.filename)

    return {

        "download_url": dl.download_url,

        "expires_at": dl.expires_at.isoformat(),

        "filename": a.filename,

        "content_type": a.content_type,

        "size_bytes": a.size_bytes,

    }





@router.delete("/{doc_id}/archivos/{archivo_id}")

def borrar_archivo(doc_id: uuid.UUID, archivo_id: uuid.UUID,

                   db: Session = Depends(get_db),

                   cid: uuid.UUID = Depends(get_company_id),

                   user: User = Depends(get_current_user)):

    """Borra el archivo y su blob. Sin archivos, el documento vuelve a `falta`."""

    d = _get_doc(db, cid, doc_id, user)

    _verificar_doc_mutable(db, d, user)

    _exigir_acceso_medico(d, user, "eliminar")

    a = _get_archivo(db, cid, d, archivo_id)

    filename = a.filename

    a.deleted_at = datetime.now(timezone.utc)

    a.deleted_by = user.id

    db.flush()

    if not db.scalar(select(func.count()).select_from(DocumentoArchivo).where(

            DocumentoArchivo.company_id == cid,

            DocumentoArchivo.documento_id == d.id,

            DocumentoArchivo.deleted_at.is_(None))):

        d.estado = "falta"

        d.reutilizado_de = None

        d.estado_calc = calc_estado_doc(d)

        if d.sujeto_id:

            recalcular_sujeto(db, d.sujeto_id)

    actividad.log(db, cid, "actualizacion", "documentos",

                  f"Archivo '{filename}' eliminado de '{d.titulo}'",

                  user_id=user.id, entidad_tipo="documento", entidad_id=d.id)

    db.commit()

    db.refresh(d)

    return {"ok": True, "documento": doc_out(d)}







class ReutilizarIn(BaseModel):

    doc_origen_id: uuid.UUID





@router.post("/{doc_destino_id}/reutilizar")

def reutilizar_documento(doc_destino_id: uuid.UUID, body: ReutilizarIn,

                         db: Session = Depends(get_db),

                         cid: uuid.UUID = Depends(get_company_id),

                         user: User = Depends(get_current_user)):

    """Req 12: Reutiliza un documento vigente de otra acreditación en este documento destino."""

    dest = _get_doc(db, cid, doc_destino_id, user)

    _verificar_doc_mutable(db, dest, user)

    _exigir_acceso_medico(dest, user, "reutilizar")

    try:

        fuente = _get_doc(db, cid, body.doc_origen_id, user)

    except HTTPException:

        raise err(404, "DOC_ORIGEN_NO_EXISTE", "Documento de origen no encontrado")

    _exigir_acceso_medico(fuente, user, "reutilizar")

    if dest.sujeto_id or fuente.sujeto_id:

        s_dest = dest.sujeto or (db.get(Sujeto, dest.sujeto_id) if dest.sujeto_id else None)

        s_orig_chk = fuente.sujeto or (db.get(Sujeto, fuente.sujeto_id) if fuente.sujeto_id else None)

        if not s_dest or not s_orig_chk or s_dest.tipo != s_orig_chk.tipo:

            raise err(400, "TITULAR_NO_COINCIDE", "El documento origen pertenece a otro titular")

        clave_dest = s_dest.rut if s_dest.tipo == "trabajador" else (s_dest.patente or "").strip().upper()

        clave_orig = s_orig_chk.rut if s_orig_chk.tipo == "trabajador" else (s_orig_chk.patente or "").strip().upper()

        if not clave_dest or clave_dest != clave_orig:

            raise err(400, "TITULAR_NO_COINCIDE", "El documento origen pertenece a otro titular")

    from .contratos import docs_coinciden

    if not docs_coinciden(dest.titulo, dest.template_id, fuente.titulo, fuente.template_id):

        raise err(400, "REQUISITO_NO_COMPATIBLE", "El documento origen no corresponde al requisito destino")

    if fuente.estado != "ok" and fuente.estado_calc not in ("ok", "porvenc"):

        raise err(400, "DOC_NO_VIGENTE", "El documento origen no está vigente")



    storage = get_storage()

    owner_tipo = "sujeto" if dest.sujeto_id else "contrato"

    owner_id = dest.sujeto_id or dest.contrato_id

    filas = [

        (a, make_blob_path(cid, owner_tipo, owner_id, dest.id, a.filename))

        for a in fuente.archivos if storage.exists(a.blob_path)

    ]

    if not filas:

        raise err(400, "SIN_ARCHIVO", "El documento origen no tiene archivo físico disponible")



    ahora_soft = datetime.now(timezone.utc)

    for a in list(dest.archivos):

        a.deleted_at = ahora_soft

        a.deleted_by = user.id



    ahora = datetime.now(timezone.utc)

    dest.estado = "ok"

    dest.vence = fuente.vence

    dest.updated_at = ahora

    dest.estado_calc = calc_estado_doc(dest)



    s_orig = fuente.sujeto or (db.get(Sujeto, fuente.sujeto_id) if fuente.sujeto_id else None)

    c_orig = s_orig.contrato if s_orig else (fuente.contrato if fuente.contrato_id else None)

    c_nom = c_orig.nombre if c_orig else "Otro contrato"

    c_faena = c_orig.faena.nombre if c_orig and c_orig.faena else ""

    dest.reutilizado_de = {

        "contrato_id": str(c_orig.id) if c_orig else None,

        "contrato_nombre": c_nom,

        "faena_nombre": c_faena,

        "doc_origen_id": str(fuente.id),

        "vence": fuente.vence.isoformat() if fuente.vence else None,

        "titulo_origen": fuente.titulo,

    }



    for a, ruta in filas:

        raw = storage.read(a.blob_path)

        nuevo_sha = hashlib.sha256(raw).hexdigest()

        if a.sha256 and a.sha256 != nuevo_sha:

            raise err(409, "INTEGRITY_MISMATCH",

                      "El archivo origen no coincide con su SHA-256 registrado")

        storage.save(ruta, raw)

        db.add(DocumentoArchivo(

            company_id=cid, documento_id=dest.id, filename=a.filename,

            blob_path=ruta, content_type=a.content_type,

            size_bytes=a.size_bytes or len(raw), sha256=nuevo_sha,

            hash_alg="sha256", uploaded_by=user.id))
    db.flush()
    db.refresh(dest)



    if dest.sujeto_id:

        recalcular_sujeto(db, dest.sujeto_id)

    actividad.log(db, cid, "subida_documento", "documentos",

                  f"Documento '{dest.titulo}' reutilizado desde '{c_nom}'",

                  user_id=user.id, entidad_tipo="documento", entidad_id=dest.id)

    db.commit()

    return doc_out(dest)





@router.post("/{doc_destino_id}/desvincular-reutilizado")

def desvincular_reutilizado(doc_destino_id: uuid.UUID,

                            db: Session = Depends(get_db),

                            cid: uuid.UUID = Depends(get_company_id),

                            user: User = Depends(get_current_user)):

    """Req 12: Quita la vinculación de un documento reutilizado sin alterar el origen."""

    dest = _get_doc(db, cid, doc_destino_id, user)

    _verificar_doc_mutable(db, dest, user)

    _exigir_acceso_medico(dest, user, "modificar")

    ahora_soft = datetime.now(timezone.utc)

    for a in list(dest.archivos):

        a.deleted_at = ahora_soft

        a.deleted_by = user.id



    dest.estado = "falta"

    dest.estado_calc = "falta"

    dest.vence = None

    dest.reutilizado_de = None

    dest.updated_at = datetime.now(timezone.utc)
    db.flush()
    db.refresh(dest)



    if dest.sujeto_id:

        recalcular_sujeto(db, dest.sujeto_id)

    actividad.log(db, cid, "actualizacion", "documentos",

                  f"Documento '{dest.titulo}' desvinculado de reutilización",

                  user_id=user.id, entidad_tipo="documento", entidad_id=dest.id)

    db.commit()

    return {"ok": True, "documento": doc_out(dest)}





@router.post("/{doc_destino_id}/reutilizar-todos")

def reutilizar_todos(doc_destino_id: uuid.UUID,

                     db: Session = Depends(get_db),

                     cid: uuid.UUID = Depends(get_company_id),

                     user: User = Depends(get_current_user)):

    """Req 12: Reutiliza en lote todos los documentos vigentes del sujeto."""

    dest = _get_doc(db, cid, doc_destino_id, user)

    if not dest.sujeto_id:

        raise err(400, "NO_APLICA", "Solo aplica a documentos de sujetos")

    s = db.get(Sujeto, dest.sujeto_id)

    from .contratos import _reutilizar_documentos

    reut = _reutilizar_documentos(db, cid, s)

    if dest.sujeto_id:

        recalcular_sujeto(db, dest.sujeto_id)

    db.commit()

    return {"ok": True, "reutilizados": reut, "documento": doc_out(dest)}

