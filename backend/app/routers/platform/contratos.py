"""Contratos: alta, ficha, dotación, alertas, historial y matriz (§8).



El contrato es la unidad de acreditación: la empresa se acredita ANTE UNA FAENA

POR UN CONTRATO, y de él cuelgan las plataformas del mandante, los requisitos

efectivos, el personal y los equipos. Por eso este módulo agrega vistas que

técnicamente viven en otras tablas (`/personal`, `/equipos`, `/alertas`,

`/historial`): son la misma información acotada al contrato, y se delegan en los

helpers de sus módulos en vez de duplicar los filtros.



La **matriz de cumplimiento** (§8.4) es la vista que justifica el diseño disperso

del checklist: cada sujeto tiene solo los documentos que le aplican, así que la

cuadrícula sujeto × requisito tiene huecos. Los huecos se omiten (no se emiten

celdas nulas) y significan «este requisito no aplica a este sujeto», que no es lo

mismo que «falta».

"""

from __future__ import annotations



import hashlib
import json
import logging

import re

import uuid

import unicodedata

from datetime import date, datetime, timedelta, timezone
from typing import Literal



from fastapi import APIRouter, Depends, Query

from pydantic import BaseModel, Field, field_validator

from sqlalchemy import func, or_, select

from sqlalchemy.exc import IntegrityError

from sqlalchemy.orm import Session, joinedload



from ...config import settings

from ...database import get_db

from ...deps import (Page, aplicar_orden, contrato_permitido, contrato_scope,
                    contratos_autorizados_ids, err, get_company_id,
                    get_current_user, paginacion, require_company, sobre)

from ...models import (

    Actividad, Alerta, Company, Contrato, ContratoPlantillaOverride, ContratoRequisito, Documento, DocumentoArchivo, Faena, IaReview,

    LicenciaInterna, RequisitoTemplate, Sujeto, User,

)

from ...services.platform import actividad

from ...services.platform.checklist import instanciar_docs, normalizar, stats_sujeto

from ...services.platform.storage import get_storage



logger = logging.getLogger("acredittia.contratos")



router = APIRouter(prefix="/contratos", tags=["contratos"])



ESTADOS: tuple[str, ...] = ("vigente", "en_evaluacion", "terminado")



# Unidad de negocio: eje transversal a la faena que agrupa los contratos de una

# empresa (Transporte de Personal, Mantención, Obras Civiles…). Es un conjunto

# cerrado y corto, así que vive en el código y no en una tabla.

UNIDADES_NEGOCIO: tuple[str, ...] = (

    "Transporte de Personal",

    "Mantención",

    "Obras Civiles",

    "Servicios Generales",

    "Minería Subterránea",

    "Explosivos",

    "Servicios Industriales",

)

DEFAULT_BU_COLORS: tuple[str, ...] = (
    "#3D62F5", "#059669", "#7C3AED", "#D97706", "#0F766E", "#DB2777", "#B91C1C"
)


def niveles_unidad_base() -> list[dict]:
    return [
        {
            "id": "n1",
            "nombre": "Gerente de Unidad",
            "orden": 1,
            "rol": "editor",
            "acceso_automatico": True,
            "personas": [],
        },
        {
            "id": "n2",
            "nombre": "Administrador de Contrato",
            "orden": 2,
            "rol": "editor",
            "acceso_automatico": False,
            "personas": [],
        },
        {
            "id": "n3",
            "nombre": "Supervisor",
            "orden": 3,
            "rol": "visor",
            "acceso_automatico": True,
            "personas": [],
        },
    ]


def unidades_base_iniciales() -> list[dict]:
    return [
        {
            "id": f"base-{i}",
            "nombre": nombre,
            "color": DEFAULT_BU_COLORS[i % len(DEFAULT_BU_COLORS)],
            "es_base": True,
            "niveles": niveles_unidad_base(),
        }
        for i, nombre in enumerate(UNIDADES_NEGOCIO)
    ]


def unidades_config_raw(db: Session, cid: uuid.UUID) -> list[dict]:
    """Devuelve la configuración de unidades de la empresa o el catálogo base."""
    c = db.get(Company, cid)
    cfg = getattr(c, "unidades_negocio_config", None) if c else None
    if isinstance(cfg, list) and len(cfg) > 0:
        out: list[dict] = []
        for idx, item in enumerate(cfg):
            if not isinstance(item, dict) or not str(item.get("nombre") or "").strip():
                continue
            niveles_raw = item.get("niveles") if isinstance(item.get("niveles"), list) else []
            niveles = []
            for j, lv in enumerate(niveles_raw):
                if not isinstance(lv, dict):
                    continue
                rol = lv.get("rol") if lv.get("rol") in ("editor", "visor") else "visor"
                personas_raw = lv.get("personas") if isinstance(lv.get("personas"), list) else []
                personas = [
                    {
                        "user_id": str(p["user_id"]) if p.get("user_id") else None,
                        "nombre": str(p.get("nombre") or "").strip(),
                        "email": str(p.get("email") or "").strip().lower(),
                    }
                    for p in personas_raw
                    if isinstance(p, dict) and str(p.get("email") or "").strip()
                ]
                niveles.append({
                    "id": str(lv.get("id") or f"n{j + 1}"),
                    "nombre": str(lv.get("nombre") or f"Nivel {j + 1}").strip(),
                    "orden": j + 1,
                    "rol": rol,
                    "acceso_automatico": bool(lv.get("acceso_automatico", True)),
                    "personas": personas,
                })
            out.append({
                "id": str(item.get("id") or f"u-{idx}"),
                "nombre": str(item["nombre"]).strip(),
                "color": str(item.get("color") or DEFAULT_BU_COLORS[idx % len(DEFAULT_BU_COLORS)]),
                "es_base": bool(item.get("es_base", False)),
                "niveles": niveles,
            })
        if out:
            return out
    return unidades_base_iniciales()


def nombres_unidades_validas(db: Session, cid: uuid.UUID) -> list[str]:
    vistos: dict[str, str] = {u: u for u in UNIDADES_NEGOCIO}
    for item in unidades_config_raw(db, cid):
        vistos[item["nombre"]] = item["nombre"]
    return list(vistos.values())


def unidades_empresa_enriquecidas(db: Session, cid: uuid.UUID) -> list[dict]:
    """Unidades de negocio con contratos vinculados y usuarios sincronizados."""
    unidades = unidades_config_raw(db, cid)
    contratos_rows = list(
        db.scalars(
            select(Contrato)
            .where(Contrato.company_id == cid, Contrato.unidad_negocio.is_not(None))
            .order_by(Contrato.nombre)
        )
    )
    contratos_por_unidad: dict[str, list[dict]] = {}
    for ct in contratos_rows:
        if ct.unidad_negocio:
            contratos_por_unidad.setdefault(ct.unidad_negocio, []).append({
                "id": str(ct.id),
                "nombre": ct.nombre,
                "codigo": ct.codigo,
            })

    usuarios_rows = list(
        db.scalars(
            select(User)
            .where(
                User.company_id == cid,
                User.activo.is_(True),
                User.role != "admin",
                User.unidad_negocio.is_not(None),
            )
            .order_by(User.nombre)
        )
    )
    users_por_unidad: dict[str, list[User]] = {}
    for usr in usuarios_rows:
        if usr.unidad_negocio:
            users_por_unidad.setdefault(usr.unidad_negocio, []).append(usr)

    resultado: list[dict] = []
    for u in unidades:
        copia = {
            **u,
            "niveles": [
                {**lv, "personas": [dict(p) for p in lv.get("personas", [])]}
                for lv in u.get("niveles", [])
            ],
            "contratos": contratos_por_unidad.get(u["nombre"], []),
        }
        # Incorporar usuarios ya marcados con `users.unidad_negocio` si no están en ningún nivel
        emails_presentes = {
            p["email"].lower()
            for lv in copia["niveles"]
            for p in lv["personas"]
            if p.get("email")
        }
        primer_auto = next((lv for lv in copia["niveles"] if lv.get("acceso_automatico")), None)
        if primer_auto is not None:
            for usr in users_por_unidad.get(u["nombre"], []):
                em = (usr.email or "").lower()
                if em and em not in emails_presentes:
                    primer_auto["personas"].append({
                        "user_id": str(usr.id),
                        "nombre": usr.nombre or usr.email,
                        "email": em,
                    })
                    emails_presentes.add(em)
        resultado.append(copia)
    return resultado



ORDEN_CONTRATOS = {"nombre", "codigo", "estado", "fecha_inicio", "fecha_termino",

                   "created_at", "updated_at"}



# Configuración de alertas IA (v15): anticipación en días y cada cuántos días

# se repite el recordatorio. Se valida aquí porque el cron confía en lo que hay

# en la base. Las frecuencias son un conjunto cerrado para que la UI y el cron

# no puedan divergir.

ALERTAS_ANTICIPACION = (1, 180)

ALERTAS_FRECUENCIAS: tuple[int, ...] = (1, 3, 5, 7)





# ============================================================================

# Entradas

# ============================================================================

class ContratoIn(BaseModel):

    nombre: str

    codigo: str | None = None

    faena_id: uuid.UUID

    fecha_inicio: date | None = None

    fecha_termino: date | None = None

    renovacion_automatica: bool = False

    # Unidad de negocio a la que pertenece el contrato (agrupa y da acceso).

    unidad_negocio: str | None = None

    # Mandante libre por contrato (H-19, Punto 15). Fallback a faenas.mandante.

    mandante: str | None = None

    # Trazabilidad del alta asistida por IA (§12.1): el job de extracción que

    # pre-llenó el formulario. No obliga a nada; solo deja el rastro.

    ia_review_id: uuid.UUID | None = None

    requisitos_custom: dict[str, list[str]] | None = None

    plantilla_contrato_id: uuid.UUID | None = None





class ContratoPatch(BaseModel):

    nombre: str | None = None

    codigo: str | None = None

    fecha_inicio: date | None = None

    fecha_termino: date | None = None

    renovacion_automatica: bool | None = None

    estado: str | None = None

    unidad_negocio: str | None = None

    mandante: str | None = None

    # Configuración de alertas IA (v15). Ver `ALERTAS_ANTICIPACION`.

    alerta_anticipacion_dias: int | None = None

    alerta_frecuencia_dias: int | None = None

    alerta_faltantes_dias: int | None = None





AREAS_BASE_DEFAULT = [
    {"id": "seg", "nombre": "Seguridad", "color": "#b91c1c", "bg": "#fee2e2", "encargados": []},
    {"id": "cap", "nombre": "Capacitaciones", "color": "#7c3aed", "bg": "#ede9fe", "encargados": []},
    {"id": "rrhh", "nombre": "Recursos Humanos", "color": "#0369a1", "bg": "#e0f2fe", "encargados": []},
    {"id": "flota", "nombre": "Mantención y Flota", "color": "#b45309", "bg": "#fef3c7", "encargados": []},
    {"id": "prev", "nombre": "Prevención de Riesgos", "color": "#15803d", "bg": "#dcfce7", "encargados": []},
    {"id": "acr", "nombre": "Acreditaciones", "color": "#1d4ed8", "bg": "#dbeafe", "encargados": []},
]

GRUPOS_REQUISITOS = [
    {"id": "exam", "nombre": "Exámenes de Salud y Ocupacionales", "area_default": "seg", "rx": re.compile(r"examen|salud|altura|psicosens|alcohol y drogas|audiometr|espirometr", re.I)},
    {"id": "curso", "nombre": "Cursos y Capacitaciones", "area_default": "cap", "rx": re.compile(r"curso|capacitaci|inducci|manejo defensivo|\birl\b|\bodi\b|charla|licencia interna", re.I)},
    {"id": "lab", "nombre": "Documentación Laboral y RRHH", "area_default": "rrhh", "rx": re.compile(r"contrato de trabajo|anexo|finiquito|reglamento|estudios|residencia|c[eé]dula|liquidaci|previred|f30", re.I)},
    {"id": "veh", "nombre": "Vehículos y Equipos", "area_default": "flota", "rx": re.compile(r"circulaci|soap|revisi[oó]n t[eé]cnica|gps|multiflota|l[aá]minas|inspecci[oó]n|mantenci|operatividad|antivuelco|padr[oó]n|tac[oó]grafo", re.I)},
    {"id": "sso", "nombre": "Documentos de Empresa / Arranque", "area_default": "prev", "rx": re.compile(r".*")}
]

def resolver_grupo_doc(titulo: str, origen: str) -> str:
    if origen == "Empresa":
        return "sso"
    norm = normalizar_req(titulo)
    for g in GRUPOS_REQUISITOS[:-1]:
        if g["rx"].search(titulo) or g["rx"].search(norm):
            return g["id"]
    return "sso"

def resolver_area_para_doc(cfg: dict, titulo: str, origen: str) -> str:
    asig = cfg.get("asignaciones", {})
    if titulo in asig:
        return asig[titulo]
    norm = normalizar_req(titulo)
    if norm in asig:
        return asig[norm]
    g_id = resolver_grupo_doc(titulo, origen)
    if g_id in asig:
        return asig[g_id]
    grupo = next((g for g in GRUPOS_REQUISITOS if g["id"] == g_id), None)
    return grupo["area_default"] if grupo else "acr"


class AlertasIaPayloadIn(BaseModel):
    anticipacion_dias: int = Field(30, ge=1, le=180)
    faltantes_dias: int = Field(5, ge=1, le=60)
    mail: bool = True
    wa: bool = False
    cc_acreditaciones: bool = True
    areas: list[dict] = []
    asignaciones: dict[str, str] = {}

class AlertasIaConfigIn(BaseModel):

    """Configuración editable de recordatorios. Validación cerrada por diseño."""

    alerta_anticipacion_dias: int = Field(ge=ALERTAS_ANTICIPACION[0],

                                          le=ALERTAS_ANTICIPACION[1])

    alerta_frecuencia_dias: int

    alerta_faltantes_dias: int



    @field_validator("alerta_frecuencia_dias", "alerta_faltantes_dias")

    @classmethod

    def _frecuencia_permitida(cls, valor: int) -> int:

        if valor not in ALERTAS_FRECUENCIAS:

            permitidos = ", ".join(str(v) for v in ALERTAS_FRECUENCIAS)

            raise ValueError(f"Frecuencia debe ser una de: {permitidos} días")

        return valor





class AnalizarIn(BaseModel):

    blob_path: str

    filename: str





# ============================================================================

# Helpers

# ============================================================================

def _get_contrato(db: Session, cid: uuid.UUID, contrato_id: uuid.UUID,

                  user: User | None = None) -> Contrato:

    """Contrato de la empresa, o 404. Acota al contract_admin a su contrato

    o a los de su unidad de negocio (encargado jerárquico)."""

    c = db.get(Contrato, contrato_id)

    if not c or c.company_id != cid:

        raise err(404, "NO_ENCONTRADO", "Contrato no existe")

    if user is not None and not contrato_permitido(user, c):

        raise err(404, "NO_ENCONTRADO", "Recurso inexistente")

    return c





def _stats(db: Session, c: Contrato) -> dict:

    """Cumplimiento del contrato: media de los tres frentes que lo componen.



    Documentos de empresa, personal acreditado y equipos acreditados pesan igual,

    y los frentes vacíos no cuentan: un contrato sin equipos no debe quedar al

    66 % por no tener flota. Lo reutilizan `dashboard.py` y `reportes.py`.

    """

    def contar(tipo: str, estado: str | None = None) -> int:

        q = select(func.count()).select_from(Sujeto).where(

            Sujeto.company_id == c.company_id,

            Sujeto.contrato_id == c.id, Sujeto.tipo == tipo,

            Sujeto.estado != "baja")

        if estado:

            q = q.where(Sujeto.estado == estado)

        return db.scalar(q) or 0



    docs_emp = list(db.scalars(select(Documento).where(

        Documento.company_id == c.company_id, Documento.contrato_id == c.id)))

    oblig = [d for d in docs_emp if d.obligatorio]

    ok_emp = sum(1 for d in oblig if d.estado_calc == "ok")

    alertas = db.scalar(select(func.count()).select_from(Alerta).where(

        Alerta.company_id == c.company_id, Alerta.contrato_id == c.id,

        Alerta.resuelta_at.is_(None))) or 0



    p_tot, p_ok = contar("trabajador"), contar("trabajador", "ok")

    e_tot, e_ok = contar("equipo"), contar("equipo", "ok")

    partes = []

    if oblig:

        partes.append(ok_emp / len(oblig))

    if p_tot:

        partes.append(p_ok / p_tot)

    if e_tot:

        partes.append(e_ok / e_tot)

    pct = round(100 * sum(partes) / len(partes)) if partes else 0

    return {

        "cumplimiento_pct": pct,

        "personal": {"total": p_tot, "acreditados": p_ok},

        "equipos": {"total": e_tot, "acreditados": e_ok},

        "docs_empresa": {"total": len(docs_emp), "ok": ok_emp},

        "alertas_activas": alertas,

    }





def _out(db: Session, c: Contrato, con_stats: bool = True) -> dict:

    f = c.faena

    m_efectivo = (c.mandante.strip() if c.mandante and c.mandante.strip() else None) or (f.mandante if f else None)

    d = {

        "id": str(c.id), "nombre": c.nombre, "codigo": c.codigo,

        "mandante": m_efectivo,

        "mandante_propio": c.mandante,

        "estado": c.estado,

        "fecha_inicio": c.fecha_inicio.isoformat() if c.fecha_inicio else None,

        "fecha_termino": c.fecha_termino.isoformat() if c.fecha_termino else None,

        "renovacion_automatica": c.renovacion_automatica,

        "unidad_negocio": c.unidad_negocio,

        "alerta_anticipacion_dias": c.alerta_anticipacion_dias,

        "alerta_frecuencia_dias": c.alerta_frecuencia_dias,

        "alerta_faltantes_dias": c.alerta_faltantes_dias,

        "origen_ia_review_id": (str(c.origen_ia_review_id)

                                if c.origen_ia_review_id else None),

        "faena": {"id": str(f.id), "nombre": f.nombre, "mandante": f.mandante,

                  "grupo": f.grupo, "region": f.region, "color": f.color},

    }

    if con_stats:

        d["stats"] = _stats(db, c)

    return d





# ============================================================================

# §8.1 — CRUD

# ============================================================================

@router.get("/mandantes")

def listar_mandantes(

    db: Session = Depends(get_db),

    cid: uuid.UUID = Depends(get_company_id),

    user: User = Depends(get_current_user),

):

    """Lista los mandantes existentes en contratos y faenas para autocompletado (§8.1, H-19)."""

    mandantes_faenas = db.scalars(

        select(Faena.mandante).where(

            Faena.mandante.isnot(None),

            Faena.mandante != ""

        ).distinct()

    ).all()



    mandantes_contratos = db.scalars(

        select(Contrato.mandante).where(

            Contrato.company_id == cid,

            Contrato.mandante.isnot(None),

            Contrato.mandante != ""

        ).distinct()

    ).all()



    todos = set()

    for m in list(mandantes_faenas) + list(mandantes_contratos):

        if m and m.strip():

            todos.add(m.strip())



    return {"items": sorted(list(todos), key=lambda x: x.lower())}





@router.get("/agrupado")

def contratos_agrupado(

    por: str = Query("mandante"),

    unidad_negocio: str | None = Query(None),

    db: Session = Depends(get_db),

    cid: uuid.UUID = Depends(get_company_id),

    user: User = Depends(get_current_user),

):

    """Contratos y dotación agrupados por mandante efectivo (§8.1, H-19, Punto 15)."""

    permitidos = contratos_autorizados_ids(db, cid, user)

    q_c = select(Contrato).options(joinedload(Contrato.faena)).where(Contrato.company_id == cid)

    if permitidos is not None:

        q_c = q_c.where(Contrato.id.in_(permitidos))

    if unidad_negocio:

        q_c = q_c.where(Contrato.unidad_negocio == unidad_negocio)

    contratos = list(db.scalars(q_c.order_by(Contrato.nombre)).unique().all())

    contrato_ids = [c.id for c in contratos]



    stats_personal: dict[uuid.UUID, dict] = {cid_c: {"total": 0, "acreditados": 0} for cid_c in contrato_ids}

    stats_equipos: dict[uuid.UUID, dict] = {cid_c: {"total": 0, "acreditados": 0} for cid_c in contrato_ids}



    if contrato_ids:

        rows_sujetos = db.execute(

            select(

                Sujeto.contrato_id,

                Sujeto.tipo,

                func.count().label("total"),

                func.count().filter(Sujeto.estado == "ok").label("acreditados")

            ).where(

                Sujeto.company_id == cid,

                Sujeto.estado != "baja",

                Sujeto.contrato_id.in_(contrato_ids)

            ).group_by(Sujeto.contrato_id, Sujeto.tipo)

        ).all()



        for cid_c, tipo, tot, ok in rows_sujetos:

            if tipo == "trabajador":

                stats_personal[cid_c] = {"total": tot, "acreditados": ok}

            elif tipo == "equipo":

                stats_equipos[cid_c] = {"total": tot, "acreditados": ok}



    grupos: dict[str, list] = {}

    faenas_por_mandante: dict[str, dict[uuid.UUID, dict]] = {}



    for c in contratos:

        f = c.faena

        mandante_norm = (c.mandante.strip() if c.mandante and c.mandante.strip() else None) or (f.mandante.strip() if f and f.mandante else None) or "Sin Mandante"

        clave = mandante_norm



        if clave not in grupos:

            grupos[clave] = []

            faenas_por_mandante[clave] = {}



        p = stats_personal.get(c.id, {"total": 0, "acreditados": 0})

        e = stats_equipos.get(c.id, {"total": 0, "acreditados": 0})

        partes = []

        if p["total"]: partes.append(p["acreditados"] / p["total"])

        if e["total"]: partes.append(e["acreditados"] / e["total"])

        cump_pct = round(100 * sum(partes) / len(partes)) if partes else 100



        if f and f.id not in faenas_por_mandante[clave]:

            faenas_por_mandante[clave][f.id] = {

                "id": str(f.id),

                "nombre": f.nombre,

                "region": f.region,

                "color": f.color,

            }



        grupos[clave].append({

            "id": str(c.id),

            "nombre": c.nombre,

            "codigo": c.codigo,

            "estado": c.estado,

            "mandante": mandante_norm,

            "unidad_negocio": c.unidad_negocio,

            "faena": {"id": str(f.id), "nombre": f.nombre, "color": f.color} if f else None,

            "cumplimiento_pct": cump_pct,

            "personal": p,

            "equipos": e,

        })



    salida = []

    for m_nombre, conts in grupos.items():

        p_tot = sum(item["personal"]["total"] for item in conts)

        p_ok = sum(item["personal"]["acreditados"] for item in conts)

        e_tot = sum(item["equipos"]["total"] for item in conts)

        e_ok = sum(item["equipos"]["acreditados"] for item in conts)

        cump_prom = round(sum(item["cumplimiento_pct"] for item in conts) / len(conts)) if conts else 100



        salida.append({

            "mandante": m_nombre,

            "contratos_total": len(conts),

            "cumplimiento_pct": cump_prom,

            "personal": {"total": p_tot, "acreditados": p_ok},

            "equipos": {"total": e_tot, "acreditados": e_ok},

            "faenas": list(faenas_por_mandante[m_nombre].values()),

            "contratos": conts,

        })



    salida.sort(key=lambda x: (-x["contratos_total"], x["mandante"].lower()))

    return salida





@router.get("/unidades-negocio")
def unidades_negocio(
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Catálogo y jerarquía de unidades de negocio de la empresa. Va antes que
    `/{contrato_id}` porque FastAPI resuelve las rutas en orden de declaración."""
    return {"items": unidades_empresa_enriquecidas(db, cid)}





AMBITOS_PLANTILLA: tuple[str, ...] = ("empresa", "personal", "equipo", "emsipor")


class PlantillaContratoIn(BaseModel):
    nombre: str
    descripcion: str | None = None
    faena_id: uuid.UUID | None = None
    mandante: str | None = None
    unidad_negocio: str | None = None
    requisitos_por_ambito: dict[str, list[str]] = Field(default_factory=dict)


def _plantillas_custom_raw(db: Session, cid: uuid.UUID) -> list[dict]:
    c = db.get(Company, cid)
    cfg = getattr(c, "plantillas_config", None) if c else None
    if not isinstance(cfg, list):
        return []
    return [item for item in cfg if isinstance(item, dict) and item.get("id") and item.get("nombre")]


def _buscar_plantilla_custom(db: Session, cid: uuid.UUID, plantilla_id: uuid.UUID | str) -> dict | None:
    target = str(plantilla_id)
    for item in _plantillas_custom_raw(db, cid):
        if str(item.get("id")) == target:
            return item
    return None


@router.post("/plantillas", status_code=201)
def crear_plantilla_reutilizable(
    body: PlantillaContratoIn,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Crea una plantilla reutilizable de requisitos por empresa (Fase 5, Tarea 5.2)."""
    if user.role in ("visor", "rrhh"):
        raise err(403, "SOLO_LECTURA", "Tu perfil no tiene permisos para crear plantillas")
    nombre = body.nombre.strip()
    if not nombre:
        raise err(400, "NOMBRE_REQUERIDO", "El nombre de la plantilla es obligatorio")

    company = db.get(Company, cid)
    if not company:
        raise err(404, "NO_ENCONTRADO", "Empresa no encontrada")

    existentes = _plantillas_custom_raw(db, cid)
    if any(str(p.get("nombre", "")).strip().lower() == nombre.lower() for p in existentes):
        raise err(409, "PLANTILLA_DUPLICADA", f"Ya existe una plantilla llamada '{nombre}'")

    faena_obj = None
    if body.faena_id:
        faena_obj = db.get(Faena, body.faena_id)
        if not faena_obj:
            raise err(404, "NO_ENCONTRADO", "La faena indicada no existe")

    reqs_limpios: dict[str, list[str]] = {amb: [] for amb in AMBITOS_PLANTILLA}
    todos_uuids: list[uuid.UUID] = []
    for amb, ids_raw in (body.requisitos_por_ambito or {}).items():
        if amb not in AMBITOS_PLANTILLA or not isinstance(ids_raw, list):
            continue
        vistos_amb: set[str] = set()
        for raw_id in ids_raw:
            try:
                uid = uuid.UUID(str(raw_id))
            except (ValueError, TypeError):
                continue
            s_uid = str(uid)
            if s_uid not in vistos_amb:
                vistos_amb.add(s_uid)
                reqs_limpios[amb].append(s_uid)
                todos_uuids.append(uid)

    if not todos_uuids:
        raise err(400, "SIN_REQUISITOS", "Debes seleccionar al menos un requisito para la plantilla")

    templates_db = {
        str(t.id): t
        for t in db.scalars(
            select(RequisitoTemplate).where(
                RequisitoTemplate.id.in_(todos_uuids),
                RequisitoTemplate.activo.is_(True),
            )
        ).all()
    }
    validados: dict[str, list[str]] = {}
    obligatorios_count = 0
    total_reqs = 0
    for amb in AMBITOS_PLANTILLA:
        ids_ok = [rid for rid in reqs_limpios[amb] if rid in templates_db]
        validados[amb] = ids_ok
        total_reqs += len(ids_ok)
        obligatorios_count += sum(1 for rid in ids_ok if templates_db[rid].obligatorio)

    if total_reqs == 0:
        raise err(400, "REQUISITOS_INVALIDOS", "Ninguno de los requisitos seleccionados es válido o está activo")

    mandante_val = (body.mandante or "").strip() or (faena_obj.mandante if faena_obj else None)
    nueva = {
        "id": str(uuid.uuid4()),
        "nombre": nombre,
        "descripcion": (body.descripcion or "").strip() or None,
        "faena_id": str(faena_obj.id) if faena_obj else None,
        "faena_nombre": faena_obj.nombre if faena_obj else "Cualquier faena",
        "mandante": mandante_val or "Sin mandante",
        "unidad_negocio": (body.unidad_negocio or "").strip() or None,
        "requisitos_por_ambito": validados,
        "overrides": {amb: len(ids) for amb, ids in validados.items() if ids},
        "total_requisitos": total_reqs,
        "obligatorios_count": obligatorios_count,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    company.plantillas_config = [nueva, *existentes]
    company.updated_at = datetime.now(timezone.utc)
    actividad.log(
        db, cid, "creacion", "plantillas",
        f"Plantilla '{nombre}' creada ({total_reqs} requisitos, {obligatorios_count} obligatorios)",
        user_id=user.id, entidad_tipo="empresa", entidad_id=company.id,
    )
    db.commit()

    return {
        **nueva,
        "codigo": None,
        "estado": "plantilla",
        "origen": "plantilla",
        "es_plantilla_custom": True,
        "requisitos_custom_total": 0,
        "custom_por_ambito": {},
    }


@router.delete("/plantillas/{plantilla_id}")
def eliminar_plantilla_reutilizable(
    plantilla_id: uuid.UUID,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Elimina una plantilla personalizada de requisitos de la empresa."""
    if user.role in ("visor", "rrhh"):
        raise err(403, "SOLO_LECTURA", "Tu perfil no tiene permisos para eliminar plantillas")
    company = db.get(Company, cid)
    if not company:
        raise err(404, "NO_ENCONTRADO", "Empresa no encontrada")
    existentes = _plantillas_custom_raw(db, cid)
    target = str(plantilla_id)
    objetivo = next((p for p in existentes if str(p.get("id")) == target), None)
    if not objetivo:
        raise err(404, "NO_ENCONTRADO", "La plantilla no existe")

    company.plantillas_config = [p for p in existentes if str(p.get("id")) != target]
    company.updated_at = datetime.now(timezone.utc)
    actividad.log(
        db, cid, "actualizacion", "plantillas",
        f"Plantilla '{objetivo.get('nombre')}' eliminada",
        user_id=user.id, entidad_tipo="empresa", entidad_id=company.id,
    )
    db.commit()
    return {"ok": True}


@router.get("/plantillas-disponibles")

def plantillas_disponibles(db: Session = Depends(get_db),

                           cid: uuid.UUID = Depends(get_company_id),

                           user: User = Depends(get_current_user)):

    """Listado de plantillas personalizadas y contratos utilizables como planillas reutilizables (§8.3, H-41, Punto 17)."""

    salida = []

    for p in _plantillas_custom_raw(db, cid):
        reqs_amb = p.get("requisitos_por_ambito") if isinstance(p.get("requisitos_por_ambito"), dict) else {}
        ov_info = {amb: len(ids) for amb, ids in reqs_amb.items() if isinstance(ids, list) and ids}
        total_r = int(p.get("total_requisitos") or sum(ov_info.values()))
        salida.append({
            "id": str(p["id"]),
            "nombre": p["nombre"],
            "descripcion": p.get("descripcion"),
            "codigo": None,
            "estado": "plantilla",
            "origen": "plantilla",
            "es_plantilla_custom": True,
            "faena_id": p.get("faena_id"),
            "faena_nombre": p.get("faena_nombre") or "Cualquier faena",
            "mandante": p.get("mandante") or "Sin mandante",
            "unidad_negocio": p.get("unidad_negocio"),
            "overrides": ov_info,
            "requisitos_custom_total": 0,
            "custom_por_ambito": {},
            "total_requisitos": total_r,
            "obligatorios_count": int(p.get("obligatorios_count") or 0),
            "created_at": p.get("created_at"),
        })

    q = select(Contrato).options(joinedload(Contrato.faena)).where(

        Contrato.company_id == cid

    ).order_by(Contrato.nombre)

    permitidos = contratos_autorizados_ids(db, cid, user)

    if permitidos is not None:

        q = q.where(Contrato.id.in_(permitidos))

    contratos = list(db.scalars(q).unique().all())

    for c in contratos:

        f = c.faena

        ovs = db.scalars(select(ContratoPlantillaOverride).where(

            ContratoPlantillaOverride.contrato_id == c.id)).all()

        overrides_info = {ov.ambito: len(ov.requisito_template_ids or []) for ov in ovs}

        reqs_custom = db.scalars(select(ContratoRequisito).where(

            ContratoRequisito.contrato_id == c.id,

            ContratoRequisito.activo.is_(True))).all()

        custom_por_ambito: dict[str, int] = {}

        for r in reqs_custom:

            custom_por_ambito[r.ambito] = custom_por_ambito.get(r.ambito, 0) + 1

        docs_empresa = db.scalar(select(func.count(Documento.id)).where(

            Documento.contrato_id == c.id, Documento.sujeto_id.is_(None))) or 0

        total_reqs = sum(overrides_info.values()) + len(reqs_custom) + (docs_empresa if not overrides_info.get("empresa") else 0)

        salida.append({

            "id": str(c.id),

            "nombre": c.nombre,

            "descripcion": None,

            "codigo": c.codigo,

            "estado": c.estado,

            "origen": "contrato",

            "es_plantilla_custom": False,

            "faena_id": str(c.faena_id),

            "faena_nombre": f.nombre if f else "Faena general",

            "mandante": c.mandante or (f.mandante if f else "Sin mandante"),

            "unidad_negocio": c.unidad_negocio,

            "overrides": overrides_info,

            "requisitos_custom_total": len(reqs_custom),

            "custom_por_ambito": custom_por_ambito,

            "total_requisitos": total_reqs,

            "created_at": c.created_at.isoformat() if c.created_at else None,

        })

    return {"items": salida, "total": len(salida)}





@router.get("")

def listar(faena_id: uuid.UUID | None = Query(None),

           estado: str | None = Query(None),

           unidad_negocio: str | None = Query(None),

           p: Page = Depends(paginacion),

           db: Session = Depends(get_db),

           cid: uuid.UUID = Depends(get_company_id),

           user: User = Depends(get_current_user)):

    """Contratos de la empresa. Un contract_admin ve únicamente el suyo o los

    de su unidad de negocio (encargado jerárquico)."""

    if estado and estado not in ESTADOS:

        raise err(400, "ESTADO_INVALIDO",

                  f"Estado debe ser uno de: {', '.join(ESTADOS)}")

    q = select(Contrato).where(Contrato.company_id == cid)

    permitidos = contratos_autorizados_ids(db, cid, user)

    if permitidos is not None:

        q = q.where(Contrato.id.in_(permitidos))

    if faena_id:

        q = q.where(Contrato.faena_id == faena_id)

    if estado:

        q = q.where(Contrato.estado == estado)

    if unidad_negocio:

        q = q.where(Contrato.unidad_negocio == unidad_negocio)

    if p.search:

        like = f"%{p.search}%"

        q = q.where(or_(Contrato.nombre.ilike(like), Contrato.codigo.ilike(like)))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0

    q = aplicar_orden(q, Contrato, p.sort, ORDEN_CONTRATOS, "-created_at")

    filas = list(db.scalars(q.offset(p.offset).limit(p.page_size)))

    return sobre([_out(db, c) for c in filas], total, p)





def _valida_unidad(
    unidad: str | None,
    db: Session | None = None,
    cid: uuid.UUID | None = None,
) -> str | None:
    """Normaliza la unidad de negocio; 400 si no existe en catálogo base ni empresa."""
    if unidad is None:
        return None
    u = unidad.strip()
    if not u:
        return None
    validas = nombres_unidades_validas(db, cid) if (db is not None and cid is not None) else list(UNIDADES_NEGOCIO)
    if u not in validas:
        raise err(
            400,
            "UNIDAD_NEGOCIO_INVALIDA",
            f"Unidad de negocio debe ser una de: {', '.join(validas)}",
        )
    return u





@router.post("", status_code=201)

def crear(body: ContratoIn, db: Session = Depends(get_db),

          cid: uuid.UUID = Depends(get_company_id),

          user: User = Depends(require_company)):

    """Crea el contrato e instancia su checklist de ámbito empresa.



    Con `ia_review_id` se guarda en `origen_ia_review_id` el job de extracción

    que pre-llenó el formulario: la IA nunca crea el contrato, solo propone los

    campos, y este es el rastro de que el alta vino de ahí (§12.1).

    """

    faena = db.get(Faena, body.faena_id)

    if not faena:

        raise err(404, "NO_ENCONTRADO", "Faena no existe")

    if not faena.activa:

        raise err(400, "FAENA_INACTIVA", "La faena aún no está disponible")

    if body.codigo and db.scalar(select(Contrato.id).where(

            Contrato.company_id == cid, Contrato.codigo == body.codigo)):

        raise err(409, "CODIGO_DUPLICADO", "Ya existe un contrato con ese código")

    unidad = _valida_unidad(body.unidad_negocio, db, cid)



    origen = None

    if body.ia_review_id:

        review = db.get(IaReview, body.ia_review_id)

        if not review or review.company_id != cid:

            raise err(404, "NO_ENCONTRADO", "El job de IA no existe")

        origen = review.id



    m_val = body.mandante.strip() if body.mandante and body.mandante.strip() else None

    c = Contrato(company_id=cid, faena_id=body.faena_id, nombre=body.nombre.strip(),

                 codigo=body.codigo, fecha_inicio=body.fecha_inicio,

                 fecha_termino=body.fecha_termino,

                 renovacion_automatica=body.renovacion_automatica,

                 unidad_negocio=unidad,

                 mandante=m_val,

                 origen_ia_review_id=origen)

    db.add(c)

    try:

        db.flush()

    except IntegrityError:

        db.rollback()

        raise err(409, "CODIGO_DUPLICADO", "Ya existe un contrato con ese código")



    if body.plantilla_contrato_id:

        plantilla_custom = _buscar_plantilla_custom(db, cid, body.plantilla_contrato_id)

        if plantilla_custom:

            reqs_amb = plantilla_custom.get("requisitos_por_ambito") or {}

            for amb in AMBITOS_PLANTILLA:

                ids_str = reqs_amb.get(amb) or []

                ids_uuid = []

                for rid in ids_str:

                    try:

                        ids_uuid.append(uuid.UUID(str(rid)))

                    except (ValueError, TypeError):

                        continue

                if ids_uuid:

                    db.add(ContratoPlantillaOverride(

                        company_id=cid,

                        contrato_id=c.id,

                        ambito=amb,

                        requisito_template_ids=ids_uuid,

                    ))

            db.flush()

        else:

            fuente = db.get(Contrato, body.plantilla_contrato_id)

            if not fuente or fuente.company_id != cid:

                raise err(404, "PLANTILLA_NO_ENCONTRADA", "El contrato plantilla no existe")

            ovs_fuente = db.scalars(select(ContratoPlantillaOverride).where(

                ContratoPlantillaOverride.contrato_id == fuente.id)).all()

            for ov in ovs_fuente:

                nuevo_ov = ContratoPlantillaOverride(

                    company_id=cid,

                    contrato_id=c.id,

                    ambito=ov.ambito,

                    requisito_template_ids=list(ov.requisito_template_ids or [])

                )

                db.add(nuevo_ov)

            reqs_fuente = db.scalars(select(ContratoRequisito).where(

                ContratoRequisito.contrato_id == fuente.id,

                ContratoRequisito.activo.is_(True))).all()

            for rf in reqs_fuente:

                cr = ContratoRequisito(

                    company_id=cid,

                    contrato_id=c.id,

                    ambito=rf.ambito,

                    titulo=rf.titulo,

                    obligatorio=rf.obligatorio,

                    cargo_id=rf.cargo_id,

                    origen="custom",

                    requisito_template_id=rf.requisito_template_id,

                    ejemplo_clave=rf.ejemplo_clave,

                    vigencia_meses=rf.vigencia_meses,

                    vinculo_tipo=rf.vinculo_tipo,

                    activo=True

                )

                db.add(cr)

            db.flush()



    if body.requisitos_custom:



        for ambito, reqs in body.requisitos_custom.items():

            if ambito not in ("empresa", "personal", "equipos", "licencia"):

                continue

            db_ambito = "personal" if ambito in ("personal", "licencia") else ("equipo" if ambito == "equipos" else "empresa")

            for req in reqs:

                if not req.strip():

                    continue

                cr = ContratoRequisito(

                    company_id=cid,

                    contrato_id=c.id,

                    ambito=db_ambito,

                    titulo=req.strip(),

                    vinculo_tipo="otro",

                    obligatorio=True

                )

                db.add(cr)

        db.flush()



    n = instanciar_docs(db, cid, "empresa", contrato_id=c.id,

                        faena_id=faena.id, contrato_plantilla_id=c.id)

    actividad.log(db, cid, "creacion", "contrato",

                  f"Contrato '{c.nombre}' creado en {faena.nombre}"

                  + (" a partir de una extracción IA" if origen else ""),

                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)

    correos_unidad: list[dict] = []
    if c.unidad_negocio:
        from .company import materializar_encargados_unidad, _despachar_invitaciones
        _, correos_unidad = materializar_encargados_unidad(db, cid, c.unidad_negocio, c)

    db.commit()

    if correos_unidad:
        from .company import _despachar_invitaciones
        _despachar_invitaciones(correos_unidad)

    out = _out(db, c, con_stats=False)

    out["documentos_creados"] = n

    return out





@router.get("/{contrato_id}")

def detalle(contrato_id: uuid.UUID, db: Session = Depends(get_db),

            cid: uuid.UUID = Depends(get_company_id),

            user: User = Depends(get_current_user)):

    return _out(db, _get_contrato(db, cid, contrato_id, user))





@router.get("/{contrato_id}/plantilla-resumen")

def plantilla_resumen(contrato_id: uuid.UUID,

                      db: Session = Depends(get_db),

                      cid: uuid.UUID = Depends(get_company_id),

                      user: User = Depends(get_current_user)):

    """Resumen completo de requisitos de una planilla (o plantilla custom) para previsualización."""

    plantilla_custom = _buscar_plantilla_custom(db, cid, contrato_id)

    if plantilla_custom:

        reqs_amb = plantilla_custom.get("requisitos_por_ambito") or {}

        todos_uuids: list[uuid.UUID] = []

        for ids in reqs_amb.values():

            for rid in (ids or []):

                try:

                    todos_uuids.append(uuid.UUID(str(rid)))

                except (ValueError, TypeError):

                    continue

        tmap = {

            str(t.id): t

            for t in (

                db.scalars(select(RequisitoTemplate).where(RequisitoTemplate.id.in_(todos_uuids))).all()

                if todos_uuids else []

            )

        }

        ambitos_out = {}

        oblig_total = 0

        for amb in AMBITOS_PLANTILLA:

            items = []

            for rid in (reqs_amb.get(amb) or []):

                t = tmap.get(str(rid))

                if not t:

                    continue

                if t.obligatorio:

                    oblig_total += 1

                items.append({

                    "id": str(t.id),

                    "titulo": t.titulo,

                    "origen": "plantilla",

                    "obligatorio": t.obligatorio,

                    "tipo": t.tipo,

                    "vigencia_meses": t.vigencia_meses,

                })

            ambitos_out[amb] = items

        return {

            "contrato_id": str(plantilla_custom["id"]),

            "nombre": plantilla_custom["nombre"],

            "descripcion": plantilla_custom.get("descripcion"),

            "codigo": None,

            "faena": plantilla_custom.get("faena_nombre"),

            "mandante": plantilla_custom.get("mandante"),

            "origen": "plantilla",

            "requisitos_por_ambito": ambitos_out,

            "total": sum(len(v) for v in ambitos_out.values()),

            "obligatorios": oblig_total,

        }

    c = _get_contrato(db, cid, contrato_id, user)

    ovs = db.scalars(select(ContratoPlantillaOverride).where(

        ContratoPlantillaOverride.contrato_id == c.id)).all()

    overrides_dict = {ov.ambito: list(ov.requisito_template_ids or []) for ov in ovs}



    reqs_custom = db.scalars(select(ContratoRequisito).where(

        ContratoRequisito.contrato_id == c.id,

        ContratoRequisito.activo.is_(True))).all()



    from ...services.platform.checklist import plantilla_efectiva

    ambitos_out = {}

    for amb in ("empresa", "personal", "equipo", "emsipor"):

        templates = plantilla_efectiva(db, amb, contrato_id=c.id, faena_id=c.faena_id)

        custom_amb = [r for r in reqs_custom if r.ambito == amb]

        items = []

        for t in templates:

            items.append({

                "titulo": t.titulo,

                "origen": "override" if amb in overrides_dict else "base",

                "obligatorio": t.obligatorio,

                "tipo": t.tipo,

                "vigencia_meses": t.vigencia_meses,

            })

        for cr in custom_amb:

            items.append({

                "titulo": cr.titulo,

                "origen": "custom",

                "obligatorio": cr.obligatorio,

                "tipo": "documento",

                "vigencia_meses": cr.vigencia_meses,

            })

        ambitos_out[amb] = items



    return {

        "contrato_id": str(c.id),

        "nombre": c.nombre,

        "codigo": c.codigo,

        "faena": c.faena.nombre if c.faena else None,

        "mandante": c.mandante,

        "requisitos_por_ambito": ambitos_out,

        "total": sum(len(v) for v in ambitos_out.values()),

    }





@router.patch("/{contrato_id}")

def editar(contrato_id: uuid.UUID, body: ContratoPatch,

           db: Session = Depends(get_db),

           cid: uuid.UUID = Depends(get_company_id),

           user: User = Depends(get_current_user)):

    c = _get_contrato(db, cid, contrato_id, user)

    if c.estado == "terminado":

        raise err(409, "CONTRATO_TERMINADO", "El contrato está terminado y no admite modificaciones")

    data = body.model_dump(exclude_unset=True)

    if not data:

        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a modificar")

    if data.get("estado") and data["estado"] not in ESTADOS:

        raise err(400, "ESTADO_INVALIDO",

                  f"Estado debe ser uno de: {', '.join(ESTADOS)}")

    if data.get("codigo") and data["codigo"] != c.codigo and db.scalar(

            select(Contrato.id).where(Contrato.company_id == cid,

                                      Contrato.codigo == data["codigo"],

                                      Contrato.id != c.id)):

        raise err(409, "CODIGO_DUPLICADO", "Ya existe un contrato con ese código")

    if "unidad_negocio" in data:

        data["unidad_negocio"] = _valida_unidad(data["unidad_negocio"], db, cid)

    if "mandante" in data:

        data["mandante"] = data["mandante"].strip() if data["mandante"] and data["mandante"].strip() else None

    if "alerta_anticipacion_dias" in data:

        minimo, maximo = ALERTAS_ANTICIPACION

        if (data["alerta_anticipacion_dias"] is None

                or not minimo <= data["alerta_anticipacion_dias"] <= maximo):

            raise err(400, "ALERTAS_CONFIG_INVALIDA",

                      f"alerta_anticipacion_dias debe estar entre {minimo} y {maximo} días")

    for campo in ("alerta_frecuencia_dias", "alerta_faltantes_dias"):

        if campo in data and (data[campo] is None

                              or data[campo] not in ALERTAS_FRECUENCIAS):

            permitidos = ", ".join(str(v) for v in ALERTAS_FRECUENCIAS)

            raise err(400, "ALERTAS_CONFIG_INVALIDA",

                      f"{campo} debe ser uno de: {permitidos} días")

    unidad_previa = c.unidad_negocio
    for k, v in data.items():

        setattr(c, k, v)

    c.updated_at = datetime.now(timezone.utc)

    actividad.log(db, cid, "actualizacion", "contrato",

                  f"Contrato '{c.nombre}' actualizado", user_id=user.id,

                  entidad_tipo="contrato", entidad_id=c.id)

    correos_unidad: list[dict] = []
    if c.unidad_negocio and c.unidad_negocio != unidad_previa:
        from .company import materializar_encargados_unidad
        _, correos_unidad = materializar_encargados_unidad(db, cid, c.unidad_negocio, c)

    db.commit()

    if correos_unidad:
        from .company import _despachar_invitaciones
        _despachar_invitaciones(correos_unidad)

    return _out(db, c)





@router.get("/{contrato_id}/alertas-ia/config")

def alertas_ia_config(contrato_id: uuid.UUID, db: Session = Depends(get_db),

                      cid: uuid.UUID = Depends(get_company_id),

                      user: User = Depends(get_current_user)):

    """Configuración vigente; si la fila es antigua, devuelve los defaults."""

    c = _get_contrato(db, cid, contrato_id, user)

    return {

        "alerta_anticipacion_dias": c.alerta_anticipacion_dias or 30,

        "alerta_frecuencia_dias": c.alerta_frecuencia_dias or 1,

        "alerta_faltantes_dias": c.alerta_faltantes_dias or 3,

    }





@router.put("/{contrato_id}/alertas-ia/config")

def editar_alertas_ia_config(contrato_id: uuid.UUID, body: AlertasIaConfigIn,

                             db: Session = Depends(get_db),

                             cid: uuid.UUID = Depends(get_company_id),

                             user: User = Depends(get_current_user)):

    """Guarda la configuración del contrato. El visor solo consulta."""

    if user.role == "visor":

        raise err(403, "ROL_INSUFICIENTE",

                  "El visor no puede modificar la configuración de alertas")

    c = _get_contrato(db, cid, contrato_id, user)

    c.alerta_anticipacion_dias = body.alerta_anticipacion_dias

    c.alerta_frecuencia_dias = body.alerta_frecuencia_dias

    c.alerta_faltantes_dias = body.alerta_faltantes_dias

    c.updated_at = datetime.now(timezone.utc)

    actividad.log(db, cid, "actualizacion", "contratos",

                  f"Alertas IA de '{c.nombre}': anticipación "

                  f"{body.alerta_anticipacion_dias} días, frecuencia "

                  f"{body.alerta_frecuencia_dias} días y faltantes "

                  f"{body.alerta_faltantes_dias} días",

                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)

    db.commit()

    return {

        "alerta_anticipacion_dias": c.alerta_anticipacion_dias,

        "alerta_frecuencia_dias": c.alerta_frecuencia_dias,

        "alerta_faltantes_dias": c.alerta_faltantes_dias,

    }







@router.get("/{contrato_id}/alertas-ia")
def get_alertas_ia(contrato_id: uuid.UUID,
                   db: Session = Depends(get_db),
                   cid: uuid.UUID = Depends(get_company_id),
                   user: User = Depends(get_current_user)):
    """Req 5 & 6: Configuración de Alertas IA por área, reglas de anticipación/faltantes y asignaciones."""
    c = _get_contrato(db, cid, contrato_id, user)
    cfg = c.alertas_config or {}

    anticipacion = cfg.get("anticipacion_dias", c.alerta_anticipacion_dias or 30)
    faltantes = cfg.get("faltantes_dias", 5)
    mail = cfg.get("mail", True)
    wa = cfg.get("wa", False)
    cc = cfg.get("cc_acreditaciones", True)
    areas = cfg.get("areas") or [dict(a) for a in AREAS_BASE_DEFAULT]
    asignaciones = cfg.get("asignaciones", {})

    docs_empresa = list(db.scalars(
        select(Documento).where(Documento.contrato_id == c.id)
    ).all())
    
    sujetos = list(db.scalars(
        select(Sujeto).where(Sujeto.company_id == cid, Sujeto.contrato_id == c.id, Sujeto.estado != "baja")
    ).all())
    sujetos_ids = [s.id for s in sujetos]
    sujetos_map = {s.id: s for s in sujetos}

    docs_sujetos = list(db.scalars(
        select(Documento).where(Documento.sujeto_id.in_(sujetos_ids))
    ).all()) if sujetos_ids else []

    todos_docs = docs_empresa + docs_sujetos

    vistos_req = set()
    requisitos = []
    for d in todos_docs:
        if d.titulo in vistos_req:
            continue
        vistos_req.add(d.titulo)
        origen = "Empresa" if d.contrato_id else ("Personal" if sujetos_map.get(d.sujeto_id) and sujetos_map[d.sujeto_id].tipo == "trabajador" else "Equipos")
        g_id = resolver_grupo_doc(d.titulo, origen)
        a_id = resolver_area_para_doc(cfg, d.titulo, origen)
        requisitos.append({
            "titulo": d.titulo,
            "origen": origen,
            "grupo_id": g_id,
            "area_id": a_id
        })

    if not requisitos:
        plantilla_reqs = [
            ("Cédula de Identidad", "Personal", "lab"),
            ("Contrato de Trabajo", "Personal", "lab"),
            ("Certificado de Salud y Examen de Altura", "Personal", "exam"),
            ("Inducción Hombre Nuevo", "Personal", "curso"),
            ("Manejo Defensivo", "Personal", "curso"),
            ("Revisión Técnica", "Equipos", "veh"),
            ("SOAP", "Equipos", "veh"),
            ("Permiso de Circulación", "Equipos", "veh"),
            ("Programa de Trabajo SSO", "Empresa", "sso"),
            ("Matriz de Riesgo", "Empresa", "sso"),
        ]
        for t, orig, gid in plantilla_reqs:
            a_id = resolver_area_para_doc(cfg, t, orig)
            requisitos.append({"titulo": t, "origen": orig, "grupo_id": gid, "area_id": a_id})

    hoy = date.today()
    proximos = []
    for d in todos_docs:
        origen = "Empresa" if d.contrato_id else ("Personal" if sujetos_map.get(d.sujeto_id) and sujetos_map[d.sujeto_id].tipo == "trabajador" else "Equipos")
        who = "Empresa" if d.contrato_id else (sujetos_map[d.sujeto_id].nombre if d.sujeto_id in sujetos_map else "Sujeto")
        a_id = resolver_area_para_doc(cfg, d.titulo, origen)
        area_obj = next((a for a in areas if a["id"] == a_id), None)
        area_nombre = area_obj["nombre"] if area_obj else "Acreditaciones"

        if d.estado_calc == "falta":
            proximos.append({
                "tipo": "falta",
                "titulo": d.titulo,
                "destinatario": who,
                "area_id": a_id,
                "area_nombre": area_nombre,
                "fecha_aviso": hoy.isoformat(),
                "detalle": f"Documento faltante · recordatorio cada {faltantes} días"
            })
        elif d.vence:
            dias = (d.vence - hoy).days
            if dias < 0:
                proximos.append({
                    "tipo": "venc",
                    "titulo": d.titulo,
                    "destinatario": who,
                    "area_id": a_id,
                    "area_nombre": area_nombre,
                    "fecha_aviso": hoy.isoformat(),
                    "detalle": f"Vencido hace {-dias} días · aviso diario"
                })
            elif dias <= anticipacion:
                proximos.append({
                    "tipo": "porv",
                    "titulo": d.titulo,
                    "destinatario": who,
                    "area_id": a_id,
                    "area_nombre": area_nombre,
                    "fecha_aviso": hoy.isoformat(),
                    "detalle": f"Vence en {dias} días ({d.vence.isoformat()})"
                })
            elif dias <= anticipacion + 45:
                fecha_prog = d.vence - timedelta(days=anticipacion)
                proximos.append({
                    "tipo": "prog",
                    "titulo": d.titulo,
                    "destinatario": who,
                    "area_id": a_id,
                    "area_nombre": area_nombre,
                    "fecha_aviso": fecha_prog.isoformat(),
                    "detalle": f"Vence el {d.vence.isoformat()} · aviso {anticipacion} días antes"
                })

    grupos_resp = [{"id": g["id"], "nombre": g["nombre"], "area_default": g["area_default"]} for g in GRUPOS_REQUISITOS]

    return {
        "contrato_id": str(c.id),
        "anticipacion_dias": anticipacion,
        "faltantes_dias": faltantes,
        "mail": mail,
        "wa": wa,
        "cc_acreditaciones": cc,
        "areas": areas,
        "asignaciones": asignaciones,
        "grupos": grupos_resp,
        "requisitos": requisitos,
        "proximos_envios": proximos[:50]
    }


@router.put("/{contrato_id}/alertas-ia")
def put_alertas_ia(contrato_id: uuid.UUID,
                   body: AlertasIaPayloadIn,
                   db: Session = Depends(get_db),
                   cid: uuid.UUID = Depends(get_company_id),
                   user: User = Depends(get_current_user)):
    """Req 5 & 6: Actualiza reglas de anticipación, faltantes, áreas y asignaciones."""
    if user.role == "visor":
        raise err(403, "ROL_INSUFICIENTE", "El visor no puede modificar la configuración de alertas")

    c = _get_contrato(db, cid, contrato_id, user)

    c.alerta_anticipacion_dias = body.anticipacion_dias
    c.alertas_config = {
        **(c.alertas_config or {}),
        "anticipacion_dias": body.anticipacion_dias,
        "faltantes_dias": body.faltantes_dias,
        "mail": body.mail,
        "wa": body.wa,
        "cc_acreditaciones": body.cc_acreditaciones,
        "areas": body.areas,
        "asignaciones": body.asignaciones,
    }
    c.updated_at = datetime.now(timezone.utc)
    actividad.log(db, cid, "actualizacion", "contratos",
                  f"Alertas IA de '{c.nombre}' actualizadas: anticipación {body.anticipacion_dias}d, "
                  f"faltantes {body.faltantes_dias}d, {len(body.areas)} áreas",
                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)
    db.commit()
    return get_alertas_ia(contrato_id, db, cid, user)


@router.post("/{contrato_id}/alertas-ia/enviar")
def enviar_alertas_ia_segmentadas(contrato_id: uuid.UUID,
                                  db: Session = Depends(get_db),
                                  cid: uuid.UUID = Depends(get_company_id),
                                  user: User = Depends(get_current_user)):
    """Req 6: Despacha alertas segmentadas por área responsable."""
    from ...services.platform.email import despachar_alerta_email
    from ...services.platform.whatsapp import (
        despachar_alerta_whatsapp,
        normalizar_evento_notificable,
    )

    c = _get_contrato(db, cid, contrato_id, user)
    cfg = c.alertas_config or {}
    areas = cfg.get("areas") or [dict(a) for a in AREAS_BASE_DEFAULT]
    anticipacion = cfg.get("anticipacion_dias", c.alerta_anticipacion_dias or 30)

    docs_empresa = list(db.scalars(
        select(Documento).where(Documento.contrato_id == c.id)
    ).all())
    
    sujetos = list(db.scalars(
        select(Sujeto).where(Sujeto.company_id == cid, Sujeto.contrato_id == c.id, Sujeto.estado != "baja")
    ).all())
    sujetos_ids = [s.id for s in sujetos]
    sujetos_map = {s.id: s for s in sujetos}

    docs_sujetos = list(db.scalars(
        select(Documento).where(Documento.sujeto_id.in_(sujetos_ids))
    ).all()) if sujetos_ids else []

    todos_docs = docs_empresa + docs_sujetos
    hoy = date.today()

    docs_por_area: dict[str, list[dict]] = {a["id"]: [] for a in areas}
    if "acr" not in docs_por_area:
        docs_por_area["acr"] = []

    total_alertas = 0
    for d in todos_docs:
        tiene_alerta = False
        estado_alerta = ""
        dias = (d.vence - hoy).days if d.vence else None

        if d.estado_calc == "venc":
            tiene_alerta = True
            estado_alerta = f"Vencido el {d.vence.isoformat()}"
        elif d.estado_calc == "porvenc" or (dias is not None and dias <= anticipacion):
            tiene_alerta = True
            estado_alerta = f"Vence en {dias} días ({d.vence.isoformat()})"
        elif d.estado_calc == "falta":
            tiene_alerta = True
            estado_alerta = "Documento faltante"

        if tiene_alerta:
            total_alertas += 1
            origen = "Empresa" if d.contrato_id else ("Personal" if sujetos_map.get(d.sujeto_id) and sujetos_map[d.sujeto_id].tipo == "trabajador" else "Equipos")
            who = "Empresa" if d.contrato_id else (sujetos_map[d.sujeto_id].nombre if d.sujeto_id in sujetos_map else "Sujeto")
            a_id = resolver_area_para_doc(cfg, d.titulo, origen)
            if a_id not in docs_por_area:
                docs_por_area[a_id] = []
            docs_por_area[a_id].append({
                "documento_id": str(d.id),
                "titulo": d.titulo,
                "origen": origen,
                "sujeto": who,
                "estado": d.estado_calc,
                "vence": d.vence.isoformat() if d.vence else None,
                "detalle": estado_alerta
            })

    envios = []
    enviados_wa: set = set()
    evento_wa = normalizar_evento_notificable("alerta_por_area")
    for a in areas:
        a_id = a["id"]
        docs_area = docs_por_area.get(a_id, [])
        encargados = a.get("encargados", [])
        correos = [e["email"] for e in encargados if e.get("email")]

        if docs_area:
            asunto = f"[{c.nombre}] Alertas de {a['nombre']} ({len(docs_area)} documentos)"
            cuerpo_txt = f"Contrato: {c.nombre}\nÁrea: {a['nombre']}\n\nDocumentos que requieren atención:\n"
            for item in docs_area:
                cuerpo_txt += f"- {item['titulo']} ({item['sujeto']}): {item['detalle']}\n"

            for email in correos:
                despachar_alerta_email(
                    db, cid, "alerta_por_area", asunto, cuerpo_txt,
                    contrato_id=c.id,
                    sujeto_email=email,
                    severidad="advertencia",
                    contrato_nombre=c.nombre,
                    texto=cuerpo_txt,
                )
            wa_resumen = (
                f"Existen {len(docs_area)} alerta(s) de vigencia en el área {a['nombre']} "
                f"del contrato {c.nombre}. Revisar detalle en Acredittia."
            )
            despachar_alerta_whatsapp(
                db,
                cid,
                evento_wa,
                asunto,
                wa_resumen,
                contrato_id=c.id,
                enviados_cache=enviados_wa,
            )

        envios.append({
            "area_id": a_id,
            "area_nombre": a["nombre"],
            "encargados": correos,
            "documentos_count": len(docs_area),
            "documentos": docs_area
        })

    actividad.log(db, cid, "alerta_ia", "contratos",
                  f"Alertas segmentadas por área enviadas para contrato '{c.nombre}' ({total_alertas} alertas)",
                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)
    db.commit()

    return {
        "ok": True,
        "contrato_id": str(c.id),
        "total_alertas": total_alertas,
        "envios_por_area": envios
    }


@router.delete("/{contrato_id}")

def eliminar(contrato_id: uuid.UUID, confirm: bool = Query(False),

             db: Session = Depends(get_db),

             cid: uuid.UUID = Depends(get_company_id),

             user: User = Depends(require_company)):

    """Borra el contrato y todo lo que cuelga de él. Exige confirm con dotación."""

    from ...models import PeriodoLaboral

    c = _get_contrato(db, cid, contrato_id, user)

    if c.estado == "terminado":

        raise err(409, "CONTRATO_CON_EVIDENCIA_INMUTABLE", "No se puede eliminar un contrato terminado")

    if db.scalar(select(PeriodoLaboral.id).where(

            PeriodoLaboral.contrato_id == c.id,

            PeriodoLaboral.estado == "cerrado")) is not None:

        raise err(409, "CONTRATO_CON_EVIDENCIA_INMUTABLE", "El contrato tiene períodos laborales cerrados")

    if db.scalar(select(Documento.id).where(

            Documento.company_id == cid,

            Documento.estado_plataforma == "subido",

            or_(Documento.contrato_id == c.id,

                Documento.sujeto_id.in_(select(Sujeto.id).where(

                    Sujeto.company_id == cid, Sujeto.contrato_id == c.id))))) is not None:

        raise err(409, "CONTRATO_CON_EVIDENCIA_INMUTABLE", "El contrato tiene documentos marcados como subidos a plataforma")

    n_sujetos = db.scalar(select(func.count()).select_from(Sujeto).where(

        Sujeto.company_id == cid, Sujeto.contrato_id == c.id)) or 0

    if n_sujetos and not confirm:

        raise err(400, "REQUIERE_CONFIRMACION",

                  f"El contrato tiene {n_sujetos} sujetos asociados; "

                  "repita con confirm=true")

    archivos = list(db.scalars(

        select(DocumentoArchivo)

        .join(Documento, Documento.id == DocumentoArchivo.documento_id)

        .where(DocumentoArchivo.company_id == cid,

               or_(Documento.contrato_id == c.id,

                   Documento.sujeto_id.in_(select(Sujeto.id).where(

                       Sujeto.company_id == cid, Sujeto.contrato_id == c.id))))))

    rutas_blobs = [a.blob_path for a in archivos if a.blob_path]

    nombre = c.nombre

    db.delete(c)      # cascadas: sujetos, documentos, archivos, alertas, plataformas

    actividad.log(db, cid, "actualizacion", "contrato",

                  f"Contrato '{nombre}' eliminado", user_id=user.id)

    db.commit()

    storage = get_storage()

    for ruta in rutas_blobs:

        try:

            storage.delete(ruta)

        except Exception:

            pass

    return {"ok": True, "sujetos_eliminados": n_sujetos,

            "archivos_eliminados": len(rutas_blobs)}





# ============================================================================

# §8.2 — Vistas del contrato

# ============================================================================

@router.get("/{contrato_id}/resumen")

def resumen_contrato(contrato_id: uuid.UUID, db: Session = Depends(get_db),

                     cid: uuid.UUID = Depends(get_company_id),

                     user: User = Depends(get_current_user)):

    """Vista enriquecida de contrato como carpeta: incluye plataformas y requisitos por ámbito."""

    from ...models import ContratoPlataforma, ContratoRequisito



    c = _get_contrato(db, cid, contrato_id, user)

    out = _out(db, c, con_stats=True)



    plataformas = list(db.scalars(

        select(ContratoPlataforma).where(

            ContratoPlataforma.company_id == cid,

            ContratoPlataforma.contrato_id == c.id

        ).order_by(ContratoPlataforma.orden)

    ))

    out["plataformas"] = [

        {

            "id": str(p.id),

            "nombre": p.nombre,

            "descripcion": p.descripcion,

            "url": p.url,

            "color": p.color,

            "estado": p.estado,

            "es_custom": p.es_custom

        } for p in plataformas

    ]



    reqs = list(db.execute(

        select(ContratoRequisito.ambito, func.count())

        .where(

            ContratoRequisito.company_id == cid,

            ContratoRequisito.contrato_id == c.id,

            ContratoRequisito.activo == True

        )

        .group_by(ContratoRequisito.ambito)

    ))

    out["requisitos_resumen"] = {r[0]: r[1] for r in reqs}



    return out





@router.get("/{contrato_id}/reporte-estado")

def reporte_estado_contrato(contrato_id: uuid.UUID,

                            db: Session = Depends(get_db),

                            cid: uuid.UUID = Depends(get_company_id),

                            user: User = Depends(get_current_user)):

    """Datos consolidados y vivos para el reporte ejecutivo de contrato (HTML, PDF y Excel)."""

    from ...models import Company, ContratoPlataforma, LicenciaInterna

    from .documentos import resolver_mapa_plataformas, resolver_plataforma_doc

    from .plataformas import plataformas_efectivas



    c = _get_contrato(db, cid, contrato_id, user)

    comp = db.get(Company, cid)

    company_name = comp.nombre if comp else "Mi Empresa"

    mapa = resolver_mapa_plataformas(db, cid, c.id)



    hoy = date.today()

    dias_rest = (c.fecha_termino - hoy).days if c.fecha_termino else None

    vigencia_sin = c.fecha_termino is None

    vig_estado = "Vigente" if (dias_rest is None or dias_rest >= 0) else "Vencido"



    faena_nom = c.faena.nombre if c.faena else "—"

    mandante_nom = c.mandante or (c.faena.mandante if c.faena else "—") or "—"



    efectivas = plataformas_efectivas(db, cid, c)

    plat_str = ", ".join(e["nombre"] for e in efectivas if e.get("nombre")) or "—"



    # 1. Empresa docs

    emp_docs_db = list(db.scalars(

        select(Documento).where(Documento.company_id == cid,

                                Documento.contrato_id == c.id)

        .order_by(Documento.titulo)

    ))

    emp_docs = []

    emp_ok = 0

    for d in emp_docs_db:

        p_nom, _ = resolver_plataforma_doc(d, mapa)

        if d.estado_calc in ("ok", "porvenc"):

            emp_ok += 1

        emp_docs.append({

            "titulo": d.titulo,

            "obligatorio": d.obligatorio,

            "plataforma": p_nom,

            "estado": d.estado_calc,

            "vence": d.vence.isoformat() if d.vence else None,

            "dias_para_vencer": (d.vence - hoy).days if d.vence else None,

        })



    # 2. Personal y Equipos

    sujetos = list(db.scalars(

        select(Sujeto).where(

            Sujeto.company_id == cid,

            Sujeto.contrato_id == c.id,

            Sujeto.estado != "baja",

        ).order_by(Sujeto.nombre)

    ))



    s_ids = [s.id for s in sujetos]

    docs_por_sujeto: dict[uuid.UUID, list[Documento]] = {}

    if s_ids:

        for d in db.scalars(

            select(Documento).where(

                Documento.company_id == cid,

                Documento.sujeto_id.in_(s_ids)

            ).order_by(Documento.created_at)

        ):

            docs_por_sujeto.setdefault(d.sujeto_id, []).append(d)



    licencias_db: dict[uuid.UUID, LicenciaInterna] = {}

    if s_ids:

        for li in db.scalars(

            select(LicenciaInterna).where(

                LicenciaInterna.company_id == cid,

                LicenciaInterna.sujeto_id.in_(s_ids)

            )

        ):

            licencias_db[li.sujeto_id] = li



    def _evaluar_sujeto(s: Sujeto, docs: list[Documento]) -> dict:

        st = stats_sujeto(docs)

        vencidos = [d.titulo for d in docs if d.estado_calc == "venc"]

        faltantes = [d.titulo for d in docs if d.estado_calc == "falta"]

        prox_vence = None

        fechas_futuras = sorted([d.vence for d in docs if d.vence and d.estado_calc in ("ok", "porvenc")])

        if fechas_futuras:

            prox_vence = fechas_futuras[0].isoformat()



        if s.estado in ("baja", "inactivo"):

            estado = "bloqueado"

        elif st["vencidos"] > 0:

            estado = "vencido"

        elif st["docs_total"] > 0 and (st["ok"] + st["por_vencer"]) == st["docs_total"]:

            estado = "acreditado"

        else:

            estado = "enproceso"



        pct = round((st["ok"] + st["por_vencer"]) / max(1, st["docs_total"]) * 100)

        return {

            "id": str(s.id),

            "nombre": s.nombre,

            "rut": s.rut,

            "cargo": s.cargo,

            "patente": s.patente,

            "tipo_equipo": s.tipo_equipo,

            "marca": s.marca,

            "modelo": s.modelo,

            "estado": estado,

            "ok": st["ok"] + st["por_vencer"],

            "total": st["docs_total"],

            "pct": pct,

            "vencidos": vencidos,

            "faltantes": faltantes,

            "prox_vence": prox_vence,

        }



    personal_items = []

    equipos_items = []

    licencias_items = []



    for s in sujetos:

        s_docs = docs_por_sujeto.get(s.id, [])

        if s.tipo == "trabajador":

            core_docs = [d for d in s_docs if not d.es_emsipor]

            p_obj = _evaluar_sujeto(s, core_docs)

            personal_items.append(p_obj)

            if s.es_conductor:

                ems_docs = [d for d in s_docs if d.es_emsipor]

                lim = licencias_db.get(s.id)

                st_lim = stats_sujeto(ems_docs)

                lim_ok = st_lim["ok"] + st_lim["por_vencer"]

                lim_tot = st_lim["docs_total"]

                lim_pct = round(lim_ok / max(1, lim_tot) * 100)

                lim_k = "acreditado" if (lim_tot > 0 and lim_ok == lim_tot and lim and lim.estado == "aprobado") else ("vencido" if st_lim["vencidos"] > 0 else "enproceso")

                licencias_items.append({

                    "id": str(s.id),

                    "nombre": s.nombre,

                    "rut": s.rut,

                    "estado": lim_k,

                    "ok": lim_ok,

                    "total": lim_tot,

                    "pct": lim_pct,

                    "num_lim": lim.numero if lim else None,

                    "faltantes": [d.titulo for d in ems_docs if d.estado_calc == "falta"],

                })

        elif s.tipo == "equipo":

            equipos_items.append(_evaluar_sujeto(s, s_docs))



    # 3. Carpeta de Arranque

    arr_reqs = list(db.scalars(

        select(ContratoRequisito).where(

            ContratoRequisito.company_id == cid,

            ContratoRequisito.contrato_id == c.id,

            or_(ContratoRequisito.vinculo_tipo == "arranque",

                ContratoRequisito.origen == "arranque"),

            ContratoRequisito.activo.is_(True),

        ).order_by(ContratoRequisito.titulo)

    ))

    titulos_arr = {r.titulo.strip().lower() for r in arr_reqs}

    arr_docs = []

    for d in emp_docs_db:

        if d.titulo.strip().lower() in titulos_arr:

            arr_docs.append({

                "titulo": d.titulo,

                "obligatorio": d.obligatorio,

                "estado": d.estado_calc,

                "vence": d.vence.isoformat() if d.vence else None,

            })



    # 4. Vencidos y por vencer

    venc_items = []

    def _agregar_venc(who: str, d: Documento):

        if d.estado_calc in ("venc", "porvenc"):

            dias = (d.vence - hoy).days if d.vence else 0

            venc_items.append({

                "documento": d.titulo,

                "corresponde_a": who,

                "vence": d.vence.isoformat() if d.vence else None,

                "estado": d.estado_calc,

                "dias": dias,

            })



    for d in emp_docs_db:

        _agregar_venc("Empresa", d)

    for s in sujetos:

        s_who = s.nombre + (f" ({s.patente})" if s.patente else (f" ({s.rut})" if s.rut else ""))

        for d in docs_por_sujeto.get(s.id, []):

            _agregar_venc(s_who, d)



    venc_items.sort(key=lambda x: x["vence"] or "9999-99-99")



    # 5. KPIs globales

    total_docs = len(emp_docs_db) + sum(len(docs_por_sujeto.get(s.id, [])) for s in sujetos)

    total_ok = sum(1 for d in emp_docs_db if d.estado_calc in ("ok", "porvenc")) +  + sum(1 for s in sujetos for d in docs_por_sujeto.get(s.id, []) if d.estado_calc in ("ok", "porvenc"))

    pct_global = round(total_ok / max(1, total_docs) * 100)



    p_acred = sum(1 for p in personal_items if p["estado"] == "acreditado")

    e_acred = sum(1 for e in equipos_items if e["estado"] == "acreditado")

    l_acred = sum(1 for l in licencias_items if l["estado"] == "acreditado")

    venc_count = sum(1 for v in venc_items if v["estado"] == "venc")

    porvenc_count = sum(1 for v in venc_items if v["estado"] == "porvenc")



    num_contrato = c.codigo or f"CT-{str(c.id)[:8].upper()}"



    return {

        "contrato": {

            "id": str(c.id),

            "nombre": c.nombre,

            "codigo": c.codigo,

            "num": num_contrato,

            "mandante": mandante_nom,

            "faena": {"id": str(c.faena.id), "nombre": faena_nom} if c.faena else None,

            "fecha_inicio": c.fecha_inicio.isoformat() if c.fecha_inicio else None,

            "fecha_termino": c.fecha_termino.isoformat() if c.fecha_termino else None,

            "vigencia_sin": vigencia_sin,

            "dias_restantes": dias_rest,

            "vigencia_estado": vig_estado,

            "plataformas": plat_str,

        },

        "empresa": {"nombre": company_name},

        "fecha": hoy.strftime("%d/%m/%Y"),

        "kpis": {

            "pct_global": pct_global,

            "personal_acreditados": p_acred,

            "personal_total": len(personal_items),

            "equipos_acreditados": e_acred,

            "equipos_total": len(equipos_items),

            "licencias_acreditadas": l_acred,

            "licencias_total": len(licencias_items),

            "docs_vencidos": venc_count,

            "docs_por_vencer": porvenc_count,

            "empresa_ok": emp_ok,

            "empresa_total": len(emp_docs),

            "arranque_ok": sum(1 for a in arr_docs if a["estado"] in ("ok", "porvenc")),

            "arranque_total": len(arr_docs),

        },

        "secciones": {

            "empresa": emp_docs,

            "personal": personal_items,

            "equipos": equipos_items,

            "licencias": licencias_items,

            "arranque": arr_docs,

            "vencimientos": venc_items,

        }

    }





@router.get("/{contrato_id}/documentos")

def docs_empresa(contrato_id: uuid.UUID, p: Page = Depends(paginacion),

                 db: Session = Depends(get_db),

                 cid: uuid.UUID = Depends(get_company_id),

                 user: User = Depends(get_current_user)):

    """Checklist de ámbito empresa del contrato (los que cuelgan del contrato)."""

    from .documentos import doc_out, resolver_mapa_plataformas, resolver_plataforma_doc



    c = _get_contrato(db, cid, contrato_id, user)

    mapa = resolver_mapa_plataformas(db, cid, c.id)

    q = select(Documento).where(Documento.company_id == cid,

                                Documento.contrato_id == c.id)

    if p.search:

        q = q.where(Documento.titulo.ilike(f"%{p.search}%"))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0

    filas = list(db.scalars(q.order_by(Documento.titulo)

                            .offset(p.offset).limit(p.page_size)))



    def _doc(d: Documento) -> dict:

        p_nom, p_id = resolver_plataforma_doc(d, mapa)

        return doc_out(d, plataforma=p_nom, plataforma_id=p_id)



    return sobre([_doc(d) for d in filas], total, p)





@router.get("/{contrato_id}/personal")

def personal_contrato(contrato_id: uuid.UUID,

                      estado: str | None = Query(None),

                      cargo_id: uuid.UUID | None = Query(None),

                      cargo: str | None = Query(None),

                      es_conductor: bool | None = Query(None),

                      p: Page = Depends(paginacion),

                      db: Session = Depends(get_db),

                      cid: uuid.UUID = Depends(get_company_id),

                      user: User = Depends(get_current_user)):

    """Personal del contrato. Mismos filtros y formato que `GET /personal`."""

    from .sujetos import listar_sujetos



    c = _get_contrato(db, cid, contrato_id, user)

    return listar_sujetos(db, cid, "trabajador", p, contrato_id=c.id,

                          estado=estado, cargo_id=cargo_id, cargo=cargo,

                          es_conductor=es_conductor)





class ImportarPersonalIn(BaseModel):

    sujetos_ids: list[uuid.UUID]





def normalizar_req(texto: str) -> str:

    sin_tilde = "".join(

        c for c in unicodedata.normalize("NFD", texto or "")

        if unicodedata.category(c) != "Mn"

    )

    return " ".join(sin_tilde.lower().split())



RD_KEYS = [

    ("cedula", re.compile(r"c[eé]dula|pasaporte", re.I)),

    ("contrato", re.compile(r"contrato (individual )?de trabajo|contrato individual", re.I)),

    ("anexo", re.compile(r"anexo (de )?(contrato|trabajador)", re.I)),

    ("alcohol", re.compile(r"alcohol y drogas", re.I)),

    ("salud", re.compile(r"salud|pre-?ocupacional|ocupacional del trabajador|examen", re.I)),

    ("induccion", re.compile(r"inducci", re.I)),

    ("reglamento", re.compile(r"reglamento interno|riohs", re.I)),

    ("finiquito", re.compile(r"finiquito", re.I)),

    ("irl", re.compile(r"\birl\b|informaci[oó]n de riesgos", re.I)),

    ("odi", re.compile(r"\bodi\b", re.I)),

    ("manejo", re.compile(r"manejo (a la )?defensiv", re.I)),

    ("psico", re.compile(r"psicosens", re.I)),

    ("licencia", re.compile(r"licencia (municipal )?de conducir", re.I)),

    ("hojavida", re.compile(r"hoja de vida", re.I)),

    ("foto", re.compile(r"foto", re.I)),

    ("estudios", re.compile(r"estudios", re.I)),

    ("residencia", re.compile(r"residencia", re.I)),

    ("datos", re.compile(r"datos personales", re.I)),

    ("epp", re.compile(r"\bepp\b|protecci[oó]n personal", re.I)),

    ("competencia", re.compile(r"competencia", re.I)),

    ("permiso", re.compile(r"permiso de circulaci", re.I)),

    ("soap", re.compile(r"\bsoap\b", re.I)),

    ("revtec", re.compile(r"revisi[oó]n t[eé]cnica", re.I)),

    ("gps", re.compile(r"\bgps\b", re.I)),

    ("mant", re.compile(r"mantenci", re.I)),

    ("padron", re.compile(r"padr[oó]n|inscripci[oó]n", re.I)),

]



def rd_key(titulo: str) -> str:

    norm = normalizar_req(titulo)

    for k, rx in RD_KEYS:

        if rx.search(titulo) or rx.search(norm):

            return k

    return f"norm:{norm}"



def docs_coinciden(d1_titulo: str, d1_tpl: uuid.UUID | None, d2_titulo: str, d2_tpl: uuid.UUID | None) -> bool:

    if d1_tpl and d2_tpl and d1_tpl == d2_tpl:

        return True

    if normalizar_req(d1_titulo) == normalizar_req(d2_titulo):

        return True

    return rd_key(d1_titulo) == rd_key(d2_titulo)





def _reutilizar_documentos(db: Session, cid: uuid.UUID, s_new: Sujeto, user: User | None = None) -> int:

    """Feedback 17-10 punto 2 / Req 12: los documentos obligatorios VIGENTES de la

    persona o equipo en otros contratos quedan ligados y validados en el registro nuevo,

    sin que nadie vuelva a subir el archivo.

    """

    from ...deps import contrato_permitido

    from ...models import DocumentoArchivo

    from ...services.platform.checklist import calc_estado_doc

    from ...services.platform.storage import get_storage, make_blob_path

    from ...services.platform.validador_documental import ROLES_SALUD_AUTORIZADOS, inferir_clasificacion_documento



    db.flush()



    faltantes = list(db.scalars(select(Documento).where(

        Documento.sujeto_id == s_new.id,

        Documento.es_emsipor.is_(False),

        Documento.estado == "falta"

    )).all())

    if not faltantes:

        return 0



    if s_new.tipo == "trabajador" and s_new.rut:

        otros_q = select(Sujeto).where(

            Sujeto.company_id == cid, Sujeto.tipo == "trabajador",

            Sujeto.rut == s_new.rut, Sujeto.id != s_new.id,

            Sujeto.estado != "baja")

    elif s_new.tipo == "equipo" and s_new.patente:

        otros_q = select(Sujeto).where(

            Sujeto.company_id == cid, Sujeto.tipo == "equipo",

            Sujeto.patente == s_new.patente.strip().upper(), Sujeto.id != s_new.id,

            Sujeto.estado != "baja")

    else:

        return 0



    otros_sujetos = list(db.scalars(otros_q).all())

    if user is not None:

        otros_sujetos = [

            o for o in otros_sujetos

            if o.contrato is not None and contrato_permitido(user, o.contrato)

        ]

    if not otros_sujetos:

        return 0

    otros_ids = [o.id for o in otros_sujetos]

    contrato_map = {o.id: o.contrato for o in otros_sujetos if o.contrato}



    fuentes_candidatas = list(db.scalars(

        select(Documento).join(DocumentoArchivo, Documento.id == DocumentoArchivo.documento_id)

        .where(

            Documento.sujeto_id.in_(otros_ids),

            Documento.estado == "ok",

            DocumentoArchivo.deleted_at.is_(None),

        ).order_by(Documento.updated_at.desc())

    ).unique().all())



    if not fuentes_candidatas:

        return 0



    c_dest = db.get(Contrato, s_new.contrato_id) if s_new.contrato_id else None

    if c_dest and c_dest.estado == "terminado":

        return 0

    puede_salud = user is None or user.role in ROLES_SALUD_AUTORIZADOS



    storage = get_storage()

    ahora = datetime.now(timezone.utc)

    usados = 0



    for dest in faltantes:

        if dest.estado_plataforma == "subido":

            continue

        fuente_elegida = None

        for f in fuentes_candidatas:

            fam_f, _ = inferir_clasificacion_documento(
                f.titulo,
                contexto="trabajador" if s_new.tipo == "trabajador" else "equipo",
                familia_override=getattr(f.template, "familia_validacion", None) if f.template else None,
                tipo_override=getattr(f.template, "tipo_documento_ia", None) if f.template else None,
            )

            if fam_f == "TRABAJADORES_EXAMENES":

                continue

            if docs_coinciden(dest.titulo, dest.template_id, f.titulo, f.template_id):

                fuente_elegida = f

                break

        if not fuente_elegida:

            continue



        filas = [(a, make_blob_path(cid, "sujeto", s_new.id, dest.id, a.filename))

                 for a in fuente_elegida.archivos if storage.exists(a.blob_path)]

        if not filas:

            continue



        dest.estado = "ok"

        dest.vence = fuente_elegida.vence

        dest.updated_at = ahora

        dest.estado_calc = calc_estado_doc(dest)



        c_orig = contrato_map.get(fuente_elegida.sujeto_id)

        c_nom = c_orig.nombre if c_orig else "Otro contrato"

        c_faena = (c_orig.faena.nombre if c_orig and c_orig.faena else "")

        dest.reutilizado_de = {

            "contrato_id": str(c_orig.id) if c_orig else None,

            "contrato_nombre": c_nom,

            "faena_nombre": c_faena,

            "doc_origen_id": str(fuente_elegida.id),

            "vence": fuente_elegida.vence.isoformat() if fuente_elegida.vence else None,

            "titulo_origen": fuente_elegida.titulo,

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

                hash_alg="sha256", uploaded_by=a.uploaded_by))

        usados += 1



    return usados





@router.post("/{contrato_id}/personal/importar")

def importar_personal(contrato_id: uuid.UUID, body: ImportarPersonalIn,

                      db: Session = Depends(get_db),

                      cid: uuid.UUID = Depends(get_company_id),

                      user: User = Depends(get_current_user)):

    """Importa personal desde nómina u otro contrato copiando el sujeto."""

    from ...services.platform.checklist import instanciar_docs



    c = _get_contrato(db, cid, contrato_id, user)



    sujetos = db.scalars(select(Sujeto).where(

        Sujeto.company_id == cid,

        Sujeto.id.in_(body.sujetos_ids),

        Sujeto.tipo == "trabajador"

    )).all()



    importados = 0

    docs_creados = 0

    docs_reutilizados = 0

    for s_old in sujetos:

        existe = db.scalar(select(Sujeto.id).where(

            Sujeto.company_id == cid,

            Sujeto.contrato_id == c.id,

            Sujeto.rut == s_old.rut,

            Sujeto.estado != "baja"

        ))

        if existe:

            continue



        s_new = Sujeto(

            company_id=cid,

            contrato_id=c.id,

            tipo="trabajador",

            estado="proc",

            nombre=s_old.nombre,

            rut=s_old.rut,

            cargo=s_old.cargo,

            cargo_id=s_old.cargo_id,

            es_conductor=s_old.es_conductor

        )

        db.add(s_new)

        db.flush()



        n = instanciar_docs(db, cid, "personal", sujeto_id=s_new.id,

                            faena_id=c.faena_id, cargo_id=s_new.cargo_id,

                            contrato_plantilla_id=c.id)

        docs_creados += n

        docs_reutilizados += _reutilizar_documentos(db, cid, s_new)

        importados += 1



    actividad.log(db, cid, "creacion", "personal",

                  f"Importados {importados} trabajadores al contrato '{c.nombre}'",

                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)

    db.commit()

    return {"importados": importados, "documentos_creados": docs_creados,

            "documentos_reutilizados": docs_reutilizados}





def _docs_reutilizables_sujeto(db: Session, cid: uuid.UUID, c: Contrato, s_actual: Sujeto) -> dict:

    docs_actuales = list(db.scalars(

        select(Documento).where(Documento.sujeto_id == s_actual.id)

    ))

    

    reqs_necesitados = [d for d in docs_actuales if d.estado_calc != "ok"]

    if not reqs_necesitados:

        return {"reutilizables": []}



    if s_actual.tipo == "trabajador" and s_actual.rut:

        otros_sujetos = select(Sujeto.id).where(

            Sujeto.company_id == cid,

            Sujeto.tipo == "trabajador",

            Sujeto.rut == s_actual.rut,

            Sujeto.id != s_actual.id,

            Sujeto.estado != "baja"

        )

    elif s_actual.tipo == "equipo" and s_actual.patente:

        otros_sujetos = select(Sujeto.id).where(

            Sujeto.company_id == cid,

            Sujeto.tipo == "equipo",

            Sujeto.patente == s_actual.patente.strip().upper(),

            Sujeto.id != s_actual.id,

            Sujeto.estado != "baja"

        )

    else:

        return {"reutilizables": []}



    reutilizables = list(db.scalars(
        select(Documento)
        .join(DocumentoArchivo, Documento.id == DocumentoArchivo.documento_id)
        .where(
            Documento.sujeto_id.in_(otros_sujetos),
            Documento.estado == "ok",
            Documento.estado_calc.in_(("ok", "porvenc")),
            DocumentoArchivo.deleted_at.is_(None),
        )
        .order_by(Documento.updated_at.desc())
    ).unique().all())

    from .documentos import doc_out
    from ...services.platform.storage import get_storage
    from ...services.platform.validador_documental import inferir_clasificacion_documento

    storage = get_storage()
    out_docs = []
    usados_dest = set()
    for d in reutilizables:
        fam_f, _ = inferir_clasificacion_documento(
            d.titulo,
            contexto="trabajador" if s_actual.tipo == "trabajador" else "equipo",
            ejemplo_clave=d.template.ejemplo_clave if d.template else None,
            familia_override=getattr(d.template, "familia_validacion", None) if d.template else None,
            tipo_override=getattr(d.template, "tipo_documento_ia", None) if d.template else None,
        )
        if fam_f == "TRABAJADORES_EXAMENES":
            continue

        archivos_activos = [a for a in (d.archivos or []) if getattr(a, "deleted_at", None) is None]
        if not any(a.blob_path and storage.exists(a.blob_path) for a in archivos_activos):
            continue

        doc_dest = None
        for req in reqs_necesitados:
            if req.id not in usados_dest and docs_coinciden(req.titulo, req.template_id, d.titulo, d.template_id):
                doc_dest = req
                usados_dest.add(req.id)
                break

        if doc_dest:
            item = doc_out(d)
            item["documento_destino_id"] = str(doc_dest.id)
            out_docs.append(item)

    return {"reutilizables": out_docs}





@router.get("/{contrato_id}/personal/{sujeto_id}/docs-reutilizables")

def docs_reutilizables(contrato_id: uuid.UUID, sujeto_id: uuid.UUID,

                       db: Session = Depends(get_db),

                       cid: uuid.UUID = Depends(get_company_id),

                       user: User = Depends(get_current_user)):

    """Busca documentos vigentes del mismo trabajador en otros contratos."""

    c = _get_contrato(db, cid, contrato_id, user)

    s_actual = db.get(Sujeto, sujeto_id)

    if not s_actual or s_actual.contrato_id != c.id or s_actual.company_id != cid:

        raise err(404, "NO_ENCONTRADO", "Trabajador no pertenece a este contrato")

    return _docs_reutilizables_sujeto(db, cid, c, s_actual)





@router.get("/{contrato_id}/equipos/{sujeto_id}/docs-reutilizables")

def docs_reutilizables_equipos(contrato_id: uuid.UUID, sujeto_id: uuid.UUID,

                               db: Session = Depends(get_db),

                               cid: uuid.UUID = Depends(get_company_id),

                               user: User = Depends(get_current_user)):

    """Busca documentos vigentes del mismo equipo en otros contratos."""

    c = _get_contrato(db, cid, contrato_id, user)

    s_actual = db.get(Sujeto, sujeto_id)

    if not s_actual or s_actual.contrato_id != c.id or s_actual.company_id != cid:

        raise err(404, "NO_ENCONTRADO", "Equipo no pertenece a este contrato")

    return _docs_reutilizables_sujeto(db, cid, c, s_actual)



@router.get("/{contrato_id}/equipos")

def equipos_contrato(contrato_id: uuid.UUID,

                     estado: str | None = Query(None),

                     tipo_equipo: str | None = Query(None),

                     p: Page = Depends(paginacion),

                     db: Session = Depends(get_db),

                     cid: uuid.UUID = Depends(get_company_id),

                     user: User = Depends(get_current_user)):

    """Flota del contrato. Mismos filtros y formato que `GET /equipos`."""

    from .sujetos import listar_sujetos



    c = _get_contrato(db, cid, contrato_id, user)

    return listar_sujetos(db, cid, "equipo", p, contrato_id=c.id,

                          estado=estado, tipo_equipo=tipo_equipo)





@router.post("/{contrato_id}/equipos/importar")

def importar_equipos(contrato_id: uuid.UUID, body: ImportarPersonalIn,

                     db: Session = Depends(get_db),

                     cid: uuid.UUID = Depends(get_company_id),

                     user: User = Depends(get_current_user)):

    """Importa equipos de la flota u otro contrato copiando el sujeto."""

    from ...services.platform.checklist import instanciar_docs



    c = _get_contrato(db, cid, contrato_id, user)



    sujetos = db.scalars(select(Sujeto).where(

        Sujeto.company_id == cid,

        Sujeto.id.in_(body.sujetos_ids),

        Sujeto.tipo == "equipo"

    )).all()



    importados = 0

    docs_creados = 0

    docs_reutilizados = 0

    for s_old in sujetos:

        if not s_old.patente:

            continue

        existe = db.scalar(select(Sujeto.id).where(

            Sujeto.company_id == cid,

            Sujeto.contrato_id == c.id,

            Sujeto.patente == s_old.patente.strip().upper(),

            Sujeto.tipo == "equipo",

            Sujeto.estado != "baja"

        ))

        if existe:

            continue



        s_new = Sujeto(

            company_id=cid,

            contrato_id=c.id,

            tipo="equipo",

            estado="proc",

            nombre=s_old.nombre or s_old.patente,

            patente=s_old.patente.strip().upper(),

            tipo_equipo=s_old.tipo_equipo,

            marca=s_old.marca,

            modelo=s_old.modelo,

            anio=s_old.anio

        )

        db.add(s_new)

        db.flush()



        n = instanciar_docs(db, cid, "equipo", sujeto_id=s_new.id,

                            faena_id=c.faena_id,

                            contrato_plantilla_id=c.id)

        docs_creados += n

        docs_reutilizados += _reutilizar_documentos(db, cid, s_new)

        importados += 1



    actividad.log(db, cid, "creacion", "equipos",

                  f"Importados {importados} equipos al contrato '{c.nombre}'",

                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)

    db.commit()

    return {"importados": importados, "documentos_creados": docs_creados,

            "documentos_reutilizados": docs_reutilizados}





@router.get("/{contrato_id}/alertas")

def alertas_contrato(contrato_id: uuid.UUID,

                     severidad: str | None = Query(None),

                     origen: str | None = Query(None),

                     solo_activas: bool = Query(True),

                     p: Page = Depends(paginacion),

                     db: Session = Depends(get_db),

                     cid: uuid.UUID = Depends(get_company_id),

                     user: User = Depends(get_current_user)):

    """Alertas del contrato, en el mismo formato que `GET /alertas`.



    Solo las que tienen `contrato_id` puesto. Una alerta de un sujeto lo lleva

    porque quien la emite (vencimientos, IA) copia el contrato del documento.

    """

    from .alertas import _out as alerta_out



    c = _get_contrato(db, cid, contrato_id, user)

    q = select(Alerta).where(Alerta.company_id == cid, Alerta.contrato_id == c.id)

    if solo_activas:

        q = q.where(Alerta.resuelta_at.is_(None))

    if severidad:

        q = q.where(Alerta.severidad == severidad)

    if origen:

        q = q.where(Alerta.origen == origen)

    if p.search:

        q = q.where(Alerta.titulo.ilike(f"%{p.search}%"))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0

    filas = list(db.scalars(q.order_by(Alerta.created_at.desc())

                            .offset(p.offset).limit(p.page_size)))

    return sobre([alerta_out(a) for a in filas], total, p)





class MailIn(BaseModel):

    plantilla: str

    para: str | None = None

    asunto: str | None = None





PLANTILLAS_MAIL: tuple[str, ...] = ("resumen", "porvencer", "observado",

                                    "semanal", "invitacion")

_EVENTO_PLANTILLA = {

    "resumen": "vencimiento_documento",

    "porvencer": "vencimiento_documento",

    "observado": "alerta_bloqueante",

    "semanal": "reporte_programado",

}

_SEVERIDAD_PLANTILLA = {

    "resumen": "advertencia",

    "porvencer": "advertencia",

    "observado": "advertencia",

    "semanal": "info",

    "invitacion": "info",

}

_CORREO_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")





def _contenido_mail(db: Session, c: Contrato, plantilla: str

                    ) -> tuple[str | None, str, str, str]:

    """(evento, titulo, descripcion, severidad) con datos reales del contrato."""

    stats = _stats(db, c)

    pct = stats.get("cumplimiento_pct", 0)

    n_alertas = stats.get("alertas_activas", 0)

    top = list(db.scalars(

        select(Alerta)

        .where(Alerta.company_id == c.company_id, Alerta.contrato_id == c.id,

               Alerta.resuelta_at.is_(None))

        .order_by(Alerta.created_at.desc()).limit(5)))



    if plantilla == "resumen":

        return (_EVENTO_PLANTILLA[plantilla],

                f"Resumen de vencimientos — {c.nombre}",

                f"El contrato tiene {n_alertas} alertas activas "

                f"y un cumplimiento documental del {pct}%.",

                _SEVERIDAD_PLANTILLA[plantilla])

    if plantilla == "porvencer":

        if top:

            return (_EVENTO_PLANTILLA[plantilla], top[0].titulo,

                    top[0].descripcion or "", _SEVERIDAD_PLANTILLA[plantilla])

        return (_EVENTO_PLANTILLA[plantilla], "Sin vencimientos activos",

                f"El contrato {c.nombre} no tiene alertas activas.",

                _SEVERIDAD_PLANTILLA[plantilla])

    if plantilla == "observado":

        return (_EVENTO_PLANTILLA[plantilla],

                "Documento observado por la IA",

                f"La IA observó un documento del contrato {c.nombre}: "

                "requiere corrección antes de exportarlo.",

                _SEVERIDAD_PLANTILLA[plantilla])

    if plantilla == "semanal":

        return (_EVENTO_PLANTILLA[plantilla],

                f"Estado semanal — {c.nombre}",

                f"Cumplimiento documental del {pct}% "

                f"con {n_alertas} alertas activas.",

                _SEVERIDAD_PLANTILLA[plantilla])

    return (None, f"Te dieron acceso al contrato {c.nombre} en ACREDITTIA",

            "Te invitaron a colaborar en ACREDITTIA con permiso "

            "de colaborador del contrato.",

            _SEVERIDAD_PLANTILLA[plantilla])





@router.post("/{contrato_id}/mails")

def enviar_mail(contrato_id: uuid.UUID, body: MailIn,

                db: Session = Depends(get_db),

                cid: uuid.UUID = Depends(get_company_id),

                user: User = Depends(get_current_user)):

    """Despacha una plantilla de correo del contrato.



    Con `para` el envío es directo a esa dirección (acción explícita del

    usuario, no pasa por preferencias). Sin `para` se difunde a los

    responsables del contrato respetando `notificacion_preferencias`.

    La plantilla `invitacion` siempre exige destinatario.

    """

    from ...services.platform.email import _html_alerta, despachar_alerta_email

    from ...services.platform.jobs import enqueue



    c = _get_contrato(db, cid, contrato_id, user)

    if body.plantilla not in PLANTILLAS_MAIL:

        raise err(400, "PLANTILLA_INVALIDA",

                  f"Plantilla debe ser una de: {', '.join(PLANTILLAS_MAIL)}")

    para = (body.para or "").strip() or None

    if para is not None and not _CORREO_OK.match(para):

        raise err(400, "CORREO_INVALIDO", "El correo destinatario no es válido")

    if body.plantilla == "invitacion" and para is None:

        raise err(400, "FALTA_DESTINATARIO",

                  "La invitación necesita un correo destinatario")



    evento, titulo, descripcion, severidad = _contenido_mail(

        db, c, body.plantilla)

    asunto = (body.asunto or "").strip() or titulo



    if para is not None:

        enqueue("enviar_email", to_email=para, subject=asunto,

                html_body=_html_alerta(

                    titulo=titulo, descripcion=descripcion,

                    severidad=severidad, contrato_nombre=c.nombre))

        enviados, modo = 1, "directo"

    else:

        enviados = despachar_alerta_email(

            db, cid, evento or "vencimiento_documento", titulo, descripcion,

            contrato_id=c.id, severidad=severidad, contrato_nombre=c.nombre)

        modo = "difusion"



    actividad.log(db, cid, "actualizacion", "contratos",

                  f"Correo '{body.plantilla}' enviado ({modo}, {enviados}) "

                  f"en el contrato '{c.nombre}'",

                  user_id=user.id, entidad_tipo="contrato", entidad_id=c.id)

    db.commit()

    return {"plantilla": body.plantilla, "asunto": asunto,

            "modo": modo, "enviados": enviados}





@router.get("/{contrato_id}/agentes")

def agentes_contrato(contrato_id: uuid.UUID, db: Session = Depends(get_db),

                     cid: uuid.UUID = Depends(get_company_id),

                     user: User = Depends(get_current_user)):

    """Historial de interacciones del chatbot con el contrato (pestaña Agentes).



    Lo que la plataforma guarda de verdad son dos fuentes: las conversaciones

    del asistente (`chat_historial` del contexto del contrato) y los avisos que

    el canal de WhatsApp dejó en las alertas del contrato. Se devuelven

    separadas para que la pantalla no mezcle una conversación con un aviso.

    """

    from ...models import ChatHistorial



    c = _get_contrato(db, cid, contrato_id, user)



    conversaciones = list(db.scalars(

        select(ChatHistorial)

        .where(ChatHistorial.company_id == cid,

               ChatHistorial.contexto == f"contrato_{c.id}")

        .order_by(ChatHistorial.created_at.desc())

        .limit(100)

    ))



    avisos = list(db.scalars(

        select(Alerta)

        .where(Alerta.company_id == cid, Alerta.contrato_id == c.id,

               Alerta.plataforma == "whatsapp")

        .order_by(Alerta.created_at.desc())

        .limit(100)

    ))



    return {

        "contrato_id": str(c.id),

        "conversaciones": [{

            "id": str(h.id),

            "user_id": str(h.user_id) if h.user_id else None,

            "mensaje_usuario": h.mensaje_usuario,

            "respuesta_ia": h.respuesta_ia,

            "created_at": h.created_at.isoformat() if h.created_at else None,

        } for h in conversaciones],

        "avisos_whatsapp": [{

            "id": str(a.id),

            "sujeto_id": str(a.sujeto_id) if a.sujeto_id else None,

            "documento_id": str(a.documento_id) if a.documento_id else None,

            "titulo": a.titulo,

            "descripcion": a.descripcion,

            "severidad": a.severidad,

            "estado": a.estado,

            "created_at": a.created_at.isoformat() if a.created_at else None,

        } for a in avisos],

        "totales": {

            "conversaciones": len(conversaciones),

            "avisos_whatsapp": len(avisos),

        },

    }


class MensajeAgenteIn(BaseModel):
    sujeto_id: uuid.UUID | None = None
    mensaje: str


@router.post("/{contrato_id}/agentes/mensaje", status_code=201)
def enviar_mensaje_agente(
    contrato_id: uuid.UUID,
    body: MensajeAgenteIn,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Registra una intervención o nota humana en la bandeja de Agentes WhatsApp."""
    from ...models import ChatHistorial

    if user.role == "visor":
        raise err(403, "ROL_INSUFICIENTE", "El visor no puede enviar mensajes en la bandeja de agentes")

    c = _get_contrato(db, cid, contrato_id, user)
    texto = (body.mensaje or "").strip()
    if not texto:
        raise err(400, "MENSAJE_REQUERIDO", "Escribe un mensaje antes de enviar")

    sujeto_nombre = None
    if body.sujeto_id:
        s = db.get(Sujeto, body.sujeto_id)
        if not s or s.company_id != cid or s.contrato_id != c.id:
            raise err(404, "NO_ENCONTRADO", "Trabajador no pertenece a este contrato")
        sujeto_nombre = s.nombre

    meta_respuesta = json.dumps(
        {
            "origen": "humano",
            "sujeto_id": str(body.sujeto_id) if body.sujeto_id else None,
            "sujeto_nombre": sujeto_nombre,
            "autor": user.nombre or user.email,
            "respuesta": "Mensaje registrado por el equipo de acreditación.",
        },
        ensure_ascii=False,
    )
    h = ChatHistorial(
        company_id=cid,
        user_id=user.id,
        contexto=f"contrato_{c.id}",
        mensaje_usuario=texto,
        respuesta_ia=meta_respuesta,
    )
    db.add(h)
    db.flush()
    actividad.log(
        db,
        cid,
        "comentario",
        "agentes",
        f"Mensaje enviado en Agentes de '{c.nombre}'"
        + (f" para {sujeto_nombre}" if sujeto_nombre else ""),
        user_id=user.id,
        entidad_tipo="contrato",
        entidad_id=c.id,
        plataforma="whatsapp",
    )
    db.commit()
    return {
        "id": str(h.id),
        "user_id": str(h.user_id) if h.user_id else None,
        "sujeto_id": str(body.sujeto_id) if body.sujeto_id else None,
        "mensaje_usuario": h.mensaje_usuario,
        "respuesta_ia": h.respuesta_ia,
        "created_at": h.created_at.isoformat() if h.created_at else None,
    }





@router.get("/{contrato_id}/historial")

def historial_contrato(contrato_id: uuid.UUID,

                       modulo: str | None = Query(None),

                       tipo: str | None = Query(None),

                       p: Page = Depends(paginacion),

                       db: Session = Depends(get_db),

                       cid: uuid.UUID = Depends(get_company_id),

                       user: User = Depends(get_current_user)):

    """Actividad relacionada con el contrato, la más reciente primero.



    Reutiliza el filtro de `routers/actividad.py`, que resuelve la pertenencia

    por `entidad_id` del propio contrato más la de sus sujetos y documentos, con

    sus mismas limitaciones: una acción sin `entidad_id` no se puede atribuir.

    """

    from .actividad import (ORDEN_ACTIVIDAD, TIPOS, _filtro_contrato,

                            _out as actividad_out)



    c = _get_contrato(db, cid, contrato_id, user)

    if tipo and tipo not in TIPOS:

        raise err(400, "TIPO_INVALIDO", f"Tipo debe ser uno de: {', '.join(TIPOS)}")



    q = (select(Actividad, User.nombre, User.email, User.role)

         .select_from(Actividad)

         .outerjoin(User, User.id == Actividad.user_id)

         .where(Actividad.company_id == cid))

    if modulo:

        q = q.where(Actividad.modulo == modulo)

    if tipo:

        q = q.where(Actividad.tipo == tipo)

    if p.search:

        like = f"%{p.search}%"
        q = q.where(or_(
            Actividad.descripcion.ilike(like),
            User.nombre.ilike(like),
            Actividad.modulo.ilike(like),
            Actividad.plataforma.ilike(like),
        ))

    q = _filtro_contrato(q, cid, c.id)



    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0

    q = aplicar_orden(q, Actividad, p.sort, ORDEN_ACTIVIDAD, "-id")

    filas = db.execute(q.offset(p.offset).limit(p.page_size)).all()

    items = [actividad_out(f[0], f.nombre, f.email, f.role) for f in filas]

    return sobre(items, total, p)





# ============================================================================

# §12.1 — Alta asistida: analizar el contrato firmado

# ============================================================================

@router.post("/analizar", status_code=202)

def analizar(body: AnalizarIn, db: Session = Depends(get_db),

             cid: uuid.UUID = Depends(get_company_id),

             user: User = Depends(get_current_user)):

    """Encola la extracción IA de un contrato ya subido por SAS.



    Alias de `POST /ia/extraer-contrato`: delega en el mismo helper para que la

    validación, el job y el encolado no puedan divergir. No crea el contrato;

    devuelve el `job_id` que luego se pasa a `POST /contratos` como

    `ia_review_id`.

    """

    from .ia import encolar_extraccion_contrato



    return encolar_extraccion_contrato(db, cid, user, body.blob_path,

                                       body.filename)





# ============================================================================

# §8.4 — Matriz de cumplimiento

# ============================================================================

@router.get("/{contrato_id}/matriz")

def matriz(contrato_id: uuid.UUID,

           tipo: str = Query("personal"),

           incluir_opcionales: bool = Query(False),

           cargo_id: uuid.UUID | None = Query(None),

           page: int = Query(1, ge=1),

           page_size: int | None = Query(None, ge=1),

           db: Session = Depends(get_db),

           cid: uuid.UUID = Depends(get_company_id),

           user: User = Depends(get_current_user)):

    """Matriz dispersa sujeto × requisito del contrato (§8.4).



    Las columnas son los requisitos que aparecen en AL MENOS un sujeto de la

    página, no la plantilla teórica: dos trabajadores de cargos distintos tienen

    checklists distintos y la cuadrícula debe reflejarlo. El orden de columnas es

    estable y determinista —ámbito (empresa, personal, equipo, emsipor), luego

    obligatorio primero, luego título alfabético— para que la columna N sea

    siempre la misma entre páginas y coincida con la exportación a Excel.



    Las celdas AUSENTES significan «el requisito no aplica a este sujeto». No se

    emiten celdas nulas: rellenarlas con `null` se confundiría con `falta`, que

    es un incumplimiento y no una exención.

    """

    from .reportes import ORDEN_AMBITO, _ambito_doc, _docs_por_sujeto



    c = _get_contrato(db, cid, contrato_id, user)

    if tipo not in ("personal", "equipo"):

        raise err(400, "TIPO_INVALIDO", "tipo debe ser 'personal' o 'equipo'")

    if cargo_id and tipo != "personal":

        raise err(400, "CARGO_SOLO_PERSONAL",

                  "El filtro por cargo solo aplica a la matriz de personal")



    # El tope de filas es propio de la matriz: cada fila arrastra sus celdas y

    # una página grande se convierte en un payload enorme.

    limite = settings.matriz_filas_max

    tam = min(page_size or min(settings.page_size_default, limite), limite)



    subtipo = "trabajador" if tipo == "personal" else "equipo"

    q = select(Sujeto).where(Sujeto.company_id == cid,

                             Sujeto.contrato_id == c.id,

                             Sujeto.tipo == subtipo,

                             Sujeto.estado != "baja")

    if cargo_id:

        q = q.where(Sujeto.cargo_id == cargo_id)

    total_filas = db.scalar(select(func.count()).select_from(q.subquery())) or 0

    orden = Sujeto.nombre if tipo == "personal" else Sujeto.patente

    sujetos = list(db.scalars(q.order_by(orden, Sujeto.id)

                              .offset((page - 1) * tam).limit(tam)))

    docs = _docs_por_sujeto(db, cid, [s.id for s in sujetos])



    # Columnas: clave -> (peso_ambito, peso_obligatorio, orden_titulo, titulo, ambito)

    # `orden_titulo` es el título normalizado (minúsculas y sin tildes) y no el

    # título crudo: ordenar por el crudo mezcla mayúsculas y acentos con el

    # orden de code points y produce secuencias que no son alfabéticas en

    # español («IRL Mina» antes de «Inducción», «Cédula» después de

    # «Certificado»). `reportes._filas_matriz` usa exactamente la misma clave,

    # que es lo que sostiene la promesa de que la columna N de la pantalla es la

    # columna N del Excel.

    columnas: dict[str, tuple] = {}

    for s in sujetos:

        for d in docs.get(s.id, []):

            if not d.obligatorio and not incluir_opcionales:

                continue

            clave = d.titulo.strip().lower()

            if clave not in columnas:

                ambito = _ambito_doc(d, s)

                columnas[clave] = (ORDEN_AMBITO.get(ambito, 9),

                                   0 if d.obligatorio else 1,

                                   normalizar(d.titulo), d.titulo, ambito)

    ordenadas = sorted(columnas.items(), key=lambda kv: kv[1][:3])

    claves = [k for k, _ in ordenadas]

    indice = {k: i for i, k in enumerate(claves)}

    cols_out = [{"titulo": v[3], "obligatorio": v[1] == 0, "ambito": v[4]}

                for _, v in ordenadas]



    filas = []

    for s in sujetos:

        propios = docs.get(s.id, [])

        celdas = []

        for d in propios:

            i = indice.get(d.titulo.strip().lower())

            if i is None:                      # opcional excluido de las columnas

                continue

            celdas.append({"col": i, "estado_calc": d.estado_calc,

                           "vence": d.vence.isoformat() if d.vence else None})

        celdas.sort(key=lambda x: x["col"])

        filas.append({

            "sujeto_id": str(s.id),

            "nombre": s.nombre if tipo == "personal" else (s.patente or s.nombre),

            "rut": s.rut or s.patente,

            "cargo": s.cargo if tipo == "personal" else s.tipo_equipo,

            "cumplimiento_pct": stats_sujeto(propios)["cumplimiento_pct"],

            "celdas": celdas,

        })



    return {

        "tipo": tipo, "contrato_id": str(c.id),

        "incluir_opcionales": incluir_opcionales,

        "columnas": cols_out, "filas": filas,

        "page": page, "page_size": tam, "total_filas": total_filas,

        "total_pages": (total_filas + tam - 1) // tam if tam else 0,

        "nota": ("Matriz dispersa: una celda ausente significa que el requisito "

                 "no aplica a ese sujeto, no que falte."),

    }



class CompartirContratoIn(BaseModel):
    email: str
    nombre: str | None = None
    role: str = "rrhh"
    unidad_negocio: str | None = None


_ROLES_COMPARTIR_CONTRATO = {"rrhh", "adc", "visor", "contract_admin"}


@router.post("/{contrato_id}/compartir", status_code=200)
def compartir_contrato_endpoint(
    contrato_id: uuid.UUID,
    body: CompartirContratoIn,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(require_company)
):
    """
    Asigna un usuario al contrato con rol especificado ('rrhh', 'adc', 'visor', 'contract_admin').
    Solo usuarios con rol company/admin pueden compartir contratos.
    """
    if body.role not in _ROLES_COMPARTIR_CONTRATO:
        raise err(
            400,
            "ROL_INVALIDO",
            f"Rol debe ser uno de: {', '.join(sorted(_ROLES_COMPARTIR_CONTRATO))}",
        )

    c = _get_contrato(db, cid, contrato_id, user)
    email_limpio = body.email.lower().strip()
    u = db.execute(
        select(User).where(User.company_id == cid, User.email == email_limpio)
    ).scalars().first()
    temp_pass = None

    if not u:
        temp_pass = "Tmp" + uuid.uuid4().hex[:8] + "!"
        from ...security import hash_password
        u = User(
            company_id=cid,
            email=email_limpio,
            nombre=(body.nombre or email_limpio.split("@")[0]).strip(),
            role=body.role,
            contrato_id=c.id if body.role in ("contract_admin", "visor", "rrhh", "adc") else None,
            password_hash=hash_password(temp_pass),
            status="approved",
            activo=True,
            unidad_negocio=body.unidad_negocio
        )
        db.add(u)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise err(409, "EMAIL_EN_USO", "El correo ya está registrado en otra cuenta")
    else:
        if body.role in ("contract_admin", "visor", "rrhh", "adc") and not u.contrato_id:
            u.contrato_id = c.id
        if body.role == "rrhh" and u.role not in ("admin", "company", "contract_admin", "adc"):
            u.role = "rrhh"

    from ...models import ContratoUsuarioRol
    rel = db.execute(
        select(ContratoUsuarioRol).where(
            ContratoUsuarioRol.contrato_id == c.id,
            ContratoUsuarioRol.user_id == u.id,
            ContratoUsuarioRol.rol_contrato == body.role
        )
    ).scalars().first()
    if not rel:
        db.add(ContratoUsuarioRol(
            contrato_id=c.id,
            user_id=u.id,
            rol_contrato=body.role
        ))

    try:
        from ...models import Company
        from ...services.platform.email import _html_alerta, enviar_invitacion
        from ...services.platform.jobs import enqueue

        emp = db.get(Company, cid)
        empresa_nombre = emp.nombre if emp else ""
        enlace = f"{settings.app_url.rstrip('/')}/contratos/{c.id}"
        if temp_pass:
            enviar_invitacion(
                to_email=u.email,
                nombre=u.nombre,
                clave=temp_pass,
                rol=body.role,
                contrato_nombre=c.nombre,
                enlace=enlace,
                empresa=empresa_nombre,
            )
        else:
            asunto = f"Asignación al contrato {c.nombre} (ACREDITTIA)"
            desc = (
                f"Hola {u.nombre}, has sido asignado al contrato '{c.nombre}' "
                f"con el rol '{body.role}'. Accede en {enlace}"
            )
            enqueue(
                "enviar_email",
                to_email=u.email,
                subject=asunto,
                html_body=_html_alerta(
                    titulo=asunto,
                    descripcion=desc,
                    severidad="info",
                    nombre_empresa=empresa_nombre,
                    contrato_nombre=c.nombre,
                ),
                text_body=desc,
            )
    except Exception as e:
        logger.warning(f"No se pudo despachar email de invitación: {e}")

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise err(409, "EMAIL_EN_USO", "El correo ya está registrado en otra cuenta")
    db.refresh(u)

    return {
        "ok": True,
        "contrato_id": str(c.id),
        "user_id": str(u.id),
        "nombre": u.nombre,
        "email": u.email,
        "role": u.role,
        "rol_contrato": body.role
    }


def _gs_doc_cell(d: Documento | None) -> str:
    if not d:
        return ""
    ds = d.estado_calc
    vence = d.vence.isoformat() if d.vence else ""
    if ds == "ok":
        return "✓ Vigente"
    elif ds == "porvenc":
        return f"Por vencer {vence}".strip()
    elif ds == "venc":
        return f"Vencido {vence}".strip()
    return "Falta"


@router.get("/{contrato_id}/hoja-calculo")
def hoja_calculo(
    contrato_id: uuid.UUID,
    tab: Literal["empresa", "personal", "equipos", "licencia"] = Query("personal"),
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Genera la matriz de la Hoja de Cálculo interactiva (estilo Google Sheets).
    Soporta pestañas: 'empresa', 'personal', 'equipos', 'licencia' (§2.1 / plataforma.html:11775-11815).
    """
    from .documentos import resolver_mapa_plataformas, resolver_plataforma_doc
    from ...services.platform.checklist import stats_sujeto

    c = _get_contrato(db, cid, contrato_id, user)
    faena_nombre = ""
    if c.faena_id:
        faena = db.get(Faena, c.faena_id)
        if faena:
            faena_nombre = faena.nombre

    hoy = date.today()

    if tab == "empresa":
        cols = ["Requisito", "Obligatorio", "Plataforma", "Estado", "Vencimiento", "Días para vencer"]
        docs = list(db.scalars(
            select(Documento).where(
                Documento.company_id == cid,
                Documento.contrato_id == c.id,
                Documento.sujeto_id.is_(None),
            ).order_by(Documento.titulo)
        ))
        mapa = resolver_mapa_plataformas(db, cid, c.id)
        rows = []
        for d in docs:
            p_nom, _ = resolver_plataforma_doc(d, mapa)
            ds = d.estado_calc
            estado_str = "Vigente" if ds == "ok" else ("Por vencer" if ds == "porvenc" else ("Vencido" if ds == "venc" else "Falta"))
            vence_str = d.vence.isoformat() if d.vence else ""
            dias_str = str((d.vence - hoy).days) if d.vence else ""
            rows.append([
                d.titulo,
                "Sí" if d.obligatorio else "No",
                p_nom or "",
                estado_str,
                vence_str,
                dias_str,
            ])

    elif tab in ("personal", "equipos"):
        subtipo = "trabajador" if tab == "personal" else "equipo"
        orden = Sujeto.nombre if tab == "personal" else Sujeto.patente
        sujetos = list(db.scalars(
            select(Sujeto).where(
                Sujeto.company_id == cid,
                Sujeto.contrato_id == c.id,
                Sujeto.tipo == subtipo,
                Sujeto.estado != "baja",
            ).order_by(orden, Sujeto.id)
        ))
        s_ids = [s.id for s in sujetos]
        docs_por_sujeto: dict[uuid.UUID, list[Documento]] = {}
        if s_ids:
            for d in db.scalars(
                select(Documento).where(
                    Documento.company_id == cid,
                    Documento.sujeto_id.in_(s_ids),
                ).order_by(Documento.created_at)
            ):
                docs_por_sujeto.setdefault(d.sujeto_id, []).append(d)

        titulos_requisitos = []
        for s in sujetos:
            s_docs = [d for d in docs_por_sujeto.get(s.id, []) if not d.es_emsipor]
            for d in s_docs:
                if d.titulo not in titulos_requisitos:
                    titulos_requisitos.append(d.titulo)

        if tab == "personal":
            cols_head = ["Nombre", "RUT", "Cargo", "Faena", "Estado", "% cumplimiento", "Docs vigentes", "Vencidos"]
        else:
            cols_head = ["Patente", "Tipo", "Marca/Modelo", "Faena", "Estado", "% cumplimiento", "Docs vigentes", "Vencidos"]
        cols = cols_head + titulos_requisitos

        rows = []
        for s in sujetos:
            s_docs = [d for d in docs_por_sujeto.get(s.id, []) if not d.es_emsipor]
            st = stats_sujeto(s_docs)
            if s.estado in ("baja", "inactivo"):
                estado = "Bloqueado"
            elif st["vencidos"] > 0:
                estado = "Vencido"
            elif st["docs_total"] > 0 and (st["ok"] + st["por_vencer"]) == st["docs_total"]:
                estado = "Acreditado"
            else:
                estado = "En proceso"

            by_titulo = {d.titulo: d for d in s_docs}
            if tab == "personal":
                lead = [
                    s.nombre,
                    s.rut or "",
                    s.cargo or "",
                    faena_nombre,
                    estado,
                    f"{st['cumplimiento_pct']}%",
                    str(st["ok"]),
                    str(st["vencidos"]),
                ]
            else:
                marca_modelo = f"{s.marca or ''} {s.modelo or ''}".strip()
                lead = [
                    s.patente or "",
                    s.tipo_equipo or "",
                    marca_modelo,
                    faena_nombre,
                    estado,
                    f"{st['cumplimiento_pct']}%",
                    str(st["ok"]),
                    str(st["vencidos"]),
                ]
            req_cells = [_gs_doc_cell(by_titulo.get(req)) for req in titulos_requisitos]
            rows.append(lead + req_cells)

    else:  # tab == "licencia"
        cols_head = ["Conductor", "RUT", "Cargo", "N° licencia", "Estado LIM", "Vence LIM", "Estado EMSIPOR"]
        conductores = list(db.scalars(
            select(Sujeto).where(
                Sujeto.company_id == cid,
                Sujeto.contrato_id == c.id,
                Sujeto.tipo == "trabajador",
                Sujeto.es_conductor == True,
                Sujeto.estado != "baja",
            ).order_by(Sujeto.nombre, Sujeto.id)
        ))
        c_ids = [c_s.id for c_s in conductores]
        docs_por_sujeto: dict[uuid.UUID, list[Documento]] = {}
        licencias: dict[uuid.UUID, LicenciaInterna] = {}
        if c_ids:
            for d in db.scalars(
                select(Documento).where(
                    Documento.company_id == cid,
                    Documento.sujeto_id.in_(c_ids),
                ).order_by(Documento.created_at)
            ):
                docs_por_sujeto.setdefault(d.sujeto_id, []).append(d)

            for li in db.scalars(
                select(LicenciaInterna).where(
                    LicenciaInterna.company_id == cid,
                    LicenciaInterna.sujeto_id.in_(c_ids),
                )
            ):
                licencias[li.sujeto_id] = li

        titulos_emsipor = []
        for s in conductores:
            ems_docs = [d for d in docs_por_sujeto.get(s.id, []) if d.es_emsipor]
            for d in ems_docs:
                if d.titulo not in titulos_emsipor:
                    titulos_emsipor.append(d.titulo)

        cols = cols_head + titulos_emsipor
        rows = []
        for s in conductores:
            li = licencias.get(s.id)
            num_lic = (li.numero or "") if li else ""
            est_lim = (li.estado or "pendiente") if li else "pendiente"
            if est_lim in ("vigente", "aprobado"):
                lim_str = "Vigente"
            elif est_lim in ("por_vencer", "porvenc"):
                lim_str = "Por vencer"
            else:
                lim_str = "Pendiente"
            vence_lim = li.vence.isoformat() if (li and li.vence) else ""

            ems_docs = [d for d in docs_por_sujeto.get(s.id, []) if d.es_emsipor]
            ems_oblig = [d for d in ems_docs if d.obligatorio]
            lim_ok = sum(1 for d in ems_oblig if d.estado_calc in ("ok", "porvenc"))
            lim_tot = len(ems_oblig)
            lim_venc = sum(1 for d in ems_oblig if d.estado_calc == "venc")
            if lim_tot > 0 and lim_ok == lim_tot and li and li.estado in ("aprobado", "vigente"):
                ems_estado_str = "Acreditado"
            elif lim_venc > 0:
                ems_estado_str = "Vencido"
            elif lim_ok == 0 and lim_tot > 0:
                ems_estado_str = "Bloqueado"
            else:
                ems_estado_str = "En proceso"

            by_ems = {d.titulo: d for d in ems_docs}
            lead = [
                s.nombre,
                s.rut or "",
                s.cargo or "",
                num_lic,
                lim_str,
                vence_lim,
                ems_estado_str,
            ]
            req_cells = [_gs_doc_cell(by_ems.get(req)) for req in titulos_emsipor]
            rows.append(lead + req_cells)

    tsv_lines = []
    for r in [cols] + rows:
        clean_cells = [str(c if c is not None else "").replace("\t", " ").replace("\r", "").replace("\n", " ") for c in r]
        tsv_lines.append("\t".join(clean_cells))
    tsv_string = "\n".join(tsv_lines)

    return {
        "columnas": cols,
        "filas": rows,
        "tsv": tsv_string,
    }
