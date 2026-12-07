"""Alertas de la empresa: vencimientos, IA, integraciones y sistema (§13).

Las alertas no se crean desde la API: las emiten el job de vencimientos
(`services/vencimientos.py`), la revisión IA (`services/tasks.py`) y las
sincronizaciones. Aquí solo se consultan y se cierran, que es lo que hace un
usuario: leer, atender y resolver.

`leida` y `resuelta` son marcas de tiempo y no banderas: `leida_at` y
`resuelta_at`. Se exponen como booleanos porque es lo que necesita la UI, pero la
BD conserva el cuándo, que es lo que permite medir el tiempo de respuesta.

Un contract_admin ve solo las alertas de su contrato.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ...database import get_db
from ...deps import (Page, aplicar_orden, contrato_scope,
                    contratos_autorizados_ids, err, get_company_id,
                    get_current_user, paginacion, require_contrato, sobre)
from ...models import Alerta, Contrato, Faena, Sujeto, User
from ...services.platform import actividad

logger = logging.getLogger("acredittia.alertas")

router = APIRouter(prefix="/alertas", tags=["alertas"])

SEVERIDADES: tuple[str, ...] = ("critica", "alta", "media", "baja",
                                "advertencia", "informativa")
ORIGENES: tuple[str, ...] = ("vencimiento", "ia", "integracion", "sistema")
ESTADOS: tuple[str, ...] = ("nueva", "en_progreso", "bloqueante", "informativa",
                            "resuelta")
AMBITOS: tuple[str, ...] = ("personal", "equipo", "empresa")

ORDEN_ALERTAS = {"created_at", "updated_at", "severidad", "estado", "titulo",
                 "leida_at", "resuelta_at"}


class AlertaPatch(BaseModel):
    leida: bool | None = None
    resuelta: bool | None = None
    estado: str | None = None


class MarcarIn(BaseModel):
    ids: list[uuid.UUID] | None = None
    leida: bool = True
    resuelta: bool | None = None


def _ambito_de_sujeto(sujeto_tipo: str | None) -> str:
    if sujeto_tipo == "trabajador":
        return "personal"
    if sujeto_tipo == "equipo":
        return "equipo"
    return "empresa"


def _out(a: Alerta, *, sujeto_nombre: str | None = None,
         sujeto_tipo: str | None = None,
         contrato_nombre: str | None = None,
         faena_id: uuid.UUID | None = None,
         faena_nombre: str | None = None) -> dict:
    """Serializador de alerta. Lo importa `contratos.py` para su vista filtrada."""
    return {
        "id": str(a.id), "severidad": a.severidad, "estado": a.estado,
        "origen": a.origen, "titulo": a.titulo, "descripcion": a.descripcion,
        "plataforma": a.plataforma,
        "ambito": _ambito_de_sujeto(sujeto_tipo),
        "documento_id": str(a.documento_id) if a.documento_id else None,
        "sujeto_id": str(a.sujeto_id) if a.sujeto_id else None,
        "sujeto_nombre": sujeto_nombre,
        "sujeto_tipo": sujeto_tipo,
        "contrato_id": str(a.contrato_id) if a.contrato_id else None,
        "contrato_nombre": contrato_nombre,
        "faena_id": str(faena_id) if faena_id else None,
        "faena_nombre": faena_nombre,
        "leida": a.leida_at is not None, "resuelta": a.resuelta_at is not None,
        "leida_at": a.leida_at.isoformat() if a.leida_at else None,
        "resuelta_at": a.resuelta_at.isoformat() if a.resuelta_at else None,
        "created_at": a.created_at.isoformat(),
    }


def _enriquecer(db: Session, filas: list[Alerta]) -> list[dict]:
    """Resuelve sujeto, contrato y faena en 2 consultas batch sin N+1."""
    if not filas:
        return []
    sujeto_ids = {a.sujeto_id for a in filas if a.sujeto_id}
    sujetos: dict[uuid.UUID, tuple[str, str, uuid.UUID | None]] = {}
    if sujeto_ids:
        for row in db.execute(
            select(Sujeto.id, Sujeto.nombre, Sujeto.tipo, Sujeto.contrato_id)
            .where(Sujeto.id.in_(sujeto_ids))
        ).all():
            sujetos[row.id] = (row.nombre, row.tipo, row.contrato_id)

    contrato_ids = {a.contrato_id for a in filas if a.contrato_id}
    for _, _, s_cid in sujetos.values():
        if s_cid:
            contrato_ids.add(s_cid)
    contratos: dict[uuid.UUID, tuple[str, uuid.UUID | None, str | None]] = {}
    if contrato_ids:
        for row in db.execute(
            select(Contrato.id, Contrato.nombre, Contrato.faena_id,
                   Faena.nombre.label("faena_nombre"))
            .outerjoin(Faena, Faena.id == Contrato.faena_id)
            .where(Contrato.id.in_(contrato_ids))
        ).all():
            contratos[row.id] = (row.nombre, row.faena_id, row.faena_nombre)

    salida: list[dict] = []
    for a in filas:
        s_info = sujetos.get(a.sujeto_id) if a.sujeto_id else None
        cid_eff = a.contrato_id or (s_info[2] if s_info else None)
        c_info = contratos.get(cid_eff) if cid_eff else None
        salida.append(_out(
            a,
            sujeto_nombre=s_info[0] if s_info else None,
            sujeto_tipo=s_info[1] if s_info else None,
            contrato_nombre=c_info[0] if c_info else None,
            faena_id=c_info[1] if c_info else None,
            faena_nombre=c_info[2] if c_info else None,
        ))
    return salida


def _get_alerta(db: Session, cid: uuid.UUID, alerta_id: uuid.UUID,
                user: User) -> Alerta:
    a = db.get(Alerta, alerta_id)
    if not a or a.company_id != cid:
        raise err(404, "NO_ENCONTRADO", "Alerta no existe")
    permitidos = contratos_autorizados_ids(db, cid, user)
    if permitidos is not None:
        if not a.contrato_id or a.contrato_id not in permitidos:
            raise err(404, "NO_ENCONTRADO", "Alerta no existe")
    return a


def _base(cid: uuid.UUID, scope_ids: list[uuid.UUID] | None,
          contrato_id: uuid.UUID | None = None):
    q = select(Alerta).where(Alerta.company_id == cid)
    if scope_ids is not None:
        if contrato_id:
            if contrato_id not in scope_ids:
                raise err(404, "NO_ENCONTRADO", "Recurso inexistente")
            return q.where(Alerta.contrato_id == contrato_id)
        return q.where(Alerta.contrato_id.in_(scope_ids))
    return q.where(Alerta.contrato_id == contrato_id) if contrato_id else q


@router.get("")
def listar(severidad: str | None = Query(None),
           origen: str | None = Query(None),
           estado: str | None = Query(None),
           ambito: str | None = Query(None),
           contrato_id: uuid.UUID | None = Query(None),
           faena_id: uuid.UUID | None = Query(None),
           sujeto_id: uuid.UUID | None = Query(None),
           leida: bool | None = Query(None),
           solo_activas: bool = Query(True),
           p: Page = Depends(paginacion),
           db: Session = Depends(get_db),
           cid: uuid.UUID = Depends(get_company_id),
           user: User = Depends(get_current_user)):
    """Alertas de la empresa, la más reciente primero."""
    # `severidad` acepta varias separadas por coma: la pestaña "Advertencias"
    # agrupa advertencia y alta, y así el filtro y la paginación quedan en el
    # backend en vez de recortar solo la página visible.
    severidades = ([s.strip() for s in severidad.split(",") if s.strip()]
                   if severidad else [])
    for valor, permitidos, code in ((origen, ORIGENES, "ORIGEN_INVALIDO"),
                                    (estado, ESTADOS, "ESTADO_INVALIDO"),
                                    (ambito, AMBITOS, "AMBITO_INVALIDO")):
        if valor and valor not in permitidos:
            raise err(400, code, f"Valor debe ser uno de: {', '.join(permitidos)}")
    invalidas = [s for s in severidades if s not in SEVERIDADES]
    if invalidas:
        raise err(400, "SEVERIDAD_INVALIDA",
                  f"Valor debe ser uno de: {', '.join(SEVERIDADES)}")
    permitidos = contratos_autorizados_ids(db, cid, user)
    q = _base(cid, permitidos, contrato_id)
    necesita_sujeto = bool(ambito in ("personal", "equipo") or faena_id or p.search)
    necesita_contrato = bool(faena_id or p.search)
    if necesita_sujeto:
        q = q.outerjoin(Sujeto, Sujeto.id == Alerta.sujeto_id)
    if necesita_contrato:
        q = q.outerjoin(
            Contrato,
            Contrato.id == func.coalesce(Alerta.contrato_id, Sujeto.contrato_id),
        )
        if p.search:
            q = q.outerjoin(Faena, Faena.id == Contrato.faena_id)

    if solo_activas:
        q = q.where(Alerta.resuelta_at.is_(None))
    if severidades:
        q = q.where(Alerta.severidad.in_(severidades))
    if origen:
        q = q.where(Alerta.origen == origen)
    if estado:
        q = q.where(Alerta.estado == estado)
    if ambito == "personal":
        q = q.where(Sujeto.tipo == "trabajador")
    elif ambito == "equipo":
        q = q.where(Sujeto.tipo == "equipo")
    elif ambito == "empresa":
        q = q.where(Alerta.sujeto_id.is_(None))
    if faena_id:
        q = q.where(Contrato.faena_id == faena_id)
    if sujeto_id:
        q = q.where(Alerta.sujeto_id == sujeto_id)
    if leida is not None:
        q = q.where(Alerta.leida_at.is_not(None) if leida
                    else Alerta.leida_at.is_(None))
    if p.search:
        like = f"%{p.search}%"
        q = q.where(or_(
            Alerta.titulo.ilike(like),
            Alerta.descripcion.ilike(like),
            Sujeto.nombre.ilike(like),
            Contrato.nombre.ilike(like),
            Faena.nombre.ilike(like),
        ))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    q = aplicar_orden(q, Alerta, p.sort, ORDEN_ALERTAS, "-created_at")
    filas = list(db.scalars(q.offset(p.offset).limit(p.page_size)))
    return sobre(_enriquecer(db, filas), total, p)


@router.get("/resumen")
def resumen(db: Session = Depends(get_db),
            cid: uuid.UUID = Depends(get_company_id),
            user: User = Depends(get_current_user)):
    """Contadores de la campana de notificaciones."""
    permitidos = contratos_autorizados_ids(db, cid, user)
    base = select(func.count()).select_from(Alerta).where(Alerta.company_id == cid)
    if permitidos is not None:
        base = base.where(Alerta.contrato_id.in_(permitidos))
    hace30 = datetime.now(timezone.utc) - timedelta(days=30)
    return {
        "criticas": db.scalar(base.where(Alerta.severidad == "critica",
                                         Alerta.resuelta_at.is_(None))) or 0,
        "advertencias": db.scalar(base.where(
            Alerta.severidad.in_(("advertencia", "alta")),
            Alerta.resuelta_at.is_(None))) or 0,
        "informativas": db.scalar(base.where(
            Alerta.severidad.in_(("informativa", "media", "baja")),
            Alerta.resuelta_at.is_(None))) or 0,
        "resueltas_30d": db.scalar(base.where(Alerta.resuelta_at >= hace30)) or 0,
        "no_leidas": db.scalar(base.where(Alerta.leida_at.is_(None),
                                          Alerta.resuelta_at.is_(None))) or 0,
        "activas": db.scalar(base.where(Alerta.resuelta_at.is_(None))) or 0,
    }


@router.get("/resumen-contratos")
def resumen_contratos(db: Session = Depends(get_db),
                      cid: uuid.UUID = Depends(get_company_id),
                      user: User = Depends(get_current_user)):
    """Resumen de alertas agrupadas por contrato para vista enriquecida."""
    from ...models import Contrato

    permitidos = contratos_autorizados_ids(db, cid, user)
    q = select(Contrato.id, Contrato.nombre).where(
        Contrato.company_id == cid, Contrato.estado == "vigente"
    )
    if permitidos is not None:
        q = q.where(Contrato.id.in_(permitidos))
    
    contratos = list(db.execute(q).all())
    items = []
    
    for c_id, c_nombre in contratos:
        alertas = list(db.scalars(
            select(Alerta).where(
                Alerta.company_id == cid,
                Alerta.contrato_id == c_id,
                Alerta.resuelta_at.is_(None)
            )
        ))
        if not alertas:
            continue
            
        severidades = {"critica": 0, "alta": 0, "media": 0, "baja": 0, "advertencia": 0, "informativa": 0}
        for a in alertas:
            if a.severidad in severidades:
                severidades[a.severidad] += 1
                
        items.append({
            "contrato_id": str(c_id),
            "contrato_nombre": c_nombre,
            "total_activas": len(alertas),
            "severidades": severidades,
            "documentos_vencidos": sum(1 for a in alertas if a.origen == "vencimiento"),
            "contrato_por_vencer": any("vencer" in (a.titulo or "").lower() for a in alertas)
        })
        
    return {"items": items}


@router.patch("/{alerta_id}")
def editar(alerta_id: uuid.UUID, body: AlertaPatch,
           db: Session = Depends(get_db),
           cid: uuid.UUID = Depends(get_company_id),
           user: User = Depends(get_current_user)):
    """Marca la alerta como leída, en progreso o resuelta.

    Resolver pone `resuelta_at` y `estado='resuelta'`; reabrir los limpia y
    devuelve la alerta a `nueva`. `estado` permite además dejarla `en_progreso`
    sin cerrarla, que es cómo se reparte el trabajo en un equipo.
    """
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a modificar")
    if data.get("estado") and data["estado"] not in ESTADOS:
        raise err(400, "ESTADO_INVALIDO",
                  f"Estado debe ser uno de: {', '.join(ESTADOS)}")

    a = _get_alerta(db, cid, alerta_id, user)
    now = datetime.now(timezone.utc)
    cambios: list[str] = []
    if body.leida is not None:
        a.leida_at = now if body.leida else None
        cambios.append("leída" if body.leida else "no leída")
    if body.resuelta is not None:
        a.resuelta_at = now if body.resuelta else None
        a.estado = "resuelta" if body.resuelta else "nueva"
        cambios.append("resuelta" if body.resuelta else "reabierta")
    if data.get("estado"):
        a.estado = data["estado"]
        # Coherencia: el estado 'resuelta' arrastra la marca de tiempo, y
        # cualquier otro la limpia. Si no, quedarían filas resueltas sin cuándo.
        if data["estado"] == "resuelta" and a.resuelta_at is None:
            a.resuelta_at = now
        elif data["estado"] != "resuelta":
            a.resuelta_at = None
        cambios.append(f"estado={data['estado']}")
    a.updated_at = now

    actividad.log(db, cid, "actualizacion", "alertas",
                  f"Alerta '{a.titulo}' → {', '.join(cambios)}", user_id=user.id,
                  entidad_tipo="alerta", entidad_id=a.id,
                  plataforma=a.plataforma)
    db.commit()
    return _enriquecer(db, [a])[0]


@router.post("/marcar")
@router.post("/marcar-leidas")
def marcar_leidas(body: MarcarIn, db: Session = Depends(get_db),
                  cid: uuid.UUID = Depends(get_company_id),
                  user: User = Depends(get_current_user)):
    """Marca en bloque: leídas por defecto y, si se pide, resueltas o reabiertas."""
    q = _base(cid, contratos_autorizados_ids(db, cid, user))
    if body.leida:
        q = q.where(Alerta.leida_at.is_(None))
    if body.ids:
        q = q.where(Alerta.id.in_(body.ids))
    now = datetime.now(timezone.utc)
    n = m = 0
    for a in db.scalars(q):
        if body.leida:
            a.leida_at = now
            n += 1
        if body.resuelta is not None:
            a.resuelta_at = now if body.resuelta else None
            a.estado = "resuelta" if body.resuelta else "nueva"
            m += 1
        a.updated_at = now
    if n:
        actividad.log(db, cid, "visualizacion", "alertas",
                      f"{n} alertas marcadas como leídas", user_id=user.id)
    if m:
        actividad.log(db, cid, "actualizacion", "alertas",
                      f"{m} alertas {'resueltas' if body.resuelta else 'reabiertas'} en bloque",
                      user_id=user.id)
    db.commit()
    return {"marcadas": n, "resueltas": m}
