"""Perfil de la empresa del token y gestión de sus usuarios.

La empresa administra sus propias cuentas: invita usuarios `company` (alcance
empresa completa) y `contract_admin` / `visor` (acotados a un contrato, el
segundo de solo lectura). Dos invariantes
gobiernan todo el módulo:

1. `users` exige `(role IN ('contract_admin', 'visor')) = (contrato_id IS NOT NULL)`; se valida
   antes de tocar la BD para devolver 400 con un mensaje útil.
2. Toda empresa debe conservar al menos un usuario `company` activo, o se
   quedaría sin nadie que pueda administrarla.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
import string
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...config import settings
from ...deps import (Page, aplicar_orden, contrato_scope, err, get_company_id,
                    get_current_user, get_db, paginacion, require_company, sobre)
from ...models import (Company, Contrato, Documento, PasswordResetToken,
                      RefreshToken, Sujeto, User)
from ...security import hash_password
from ...services.platform import actividad
from ...services.platform.email import enviar_invitacion
from .contratos import (DEFAULT_BU_COLORS, UNIDADES_NEGOCIO,
                        niveles_unidad_base, nombres_unidades_validas,
                        unidades_config_raw, unidades_empresa_enriquecidas)

logger = logging.getLogger("acredittia.company")

router = APIRouter(prefix="/company", tags=["company"])

# Ventana de la invitación. Es más larga que el reset de contraseña normal
# (settings.reset_ttl_min = 60) porque quien invita no está delante del invitado
# para reenviarle el enlace si caduca.
ACTIVACION_TTL_HORAS = 72

ROLES_INVITABLES = ("company", "contract_admin", "visor", "adc", "rrhh")
ORDEN_USUARIOS = {"nombre", "email", "role", "created_at", "last_login_at", "activo"}

# Cómo se le explica el permiso al invitado (va en el correo).
_ROL_ETIQUETA = {
    "company": "Administrador — acceso a toda la empresa",
    "contract_admin": "Editor — puede ver y modificar este contrato",
    "visor": "Visor — solo lectura",
    "adc": "Auditor de Cumplimiento (ADC)",
    "rrhh": "RR.HH. — solo Control Laboral",
}


# ------------------------------------------------------------------ entradas
class CompanyPatch(BaseModel):
    """El RUT y el status son inmutables para la empresa: el primero identifica
    fiscalmente a la cuenta y el segundo solo lo mueve el admin de plataforma."""
    model_config = ConfigDict(extra="forbid")
    nombre: str | None = None
    email: EmailStr | None = None


class UsuarioIn(BaseModel):
    nombre: str
    email: EmailStr
    role: str = "company"
    contrato_id: uuid.UUID | None = None
    # Unidad de negocio que lidera (encargado jerárquico). Da acceso automático
    # a todos los contratos de esa unidad.
    unidad_negocio: str | None = None


class UsuarioPatch(BaseModel):
    nombre: str | None = None
    role: str | None = None
    contrato_id: uuid.UUID | None = None
    activo: bool | None = None
    unidad_negocio: str | None = None


# ------------------------------------------------------------------ helpers
def _nuevo_token_activacion() -> tuple[str, str, datetime]:
    """Token de activación: (claro, hash, expiración).

    `security.py` no expone helper de reset —solo de refresh—, así que se genera
    aquí con el mismo esquema: aleatorio en claro para el enlace del email y solo
    su sha256 persistido, de modo que una fuga de la tabla no permita activar
    cuentas ajenas.
    """
    raw = secrets.token_urlsafe(48)
    h = hashlib.sha256(raw.encode()).hexdigest()
    exp = datetime.now(timezone.utc) + timedelta(hours=ACTIVACION_TTL_HORAS)
    return raw, h, exp


def _clave_temporal() -> str:
    """Contraseña temporal legible que cumple la política de `auth` (8+, A-Z, 0-9).

    Se manda por correo y el invitado la cambia al primer ingreso; nunca se
    guarda en claro ni se devuelve en la respuesta (salvo en desarrollo, para
    poder probarlo sin SMTP).
    """
    return (secrets.choice(string.ascii_uppercase)
            + secrets.choice(string.ascii_lowercase)
            + secrets.choice(string.digits)
            + secrets.token_urlsafe(9))


def _cumplimiento_empresa(db: Session, cid: uuid.UUID,
                          scope: uuid.UUID | None) -> dict:
    """Cumplimiento global: documentos obligatorios de la empresa en estado ok.

    Se cuenta sobre TODOS los documentos obligatorios no EMSIPOR de la empresa
    (los de ámbito empresa que cuelgan del contrato y los de personal y equipos
    que cuelgan del sujeto). Los EMSIPOR quedan fuera por coherencia con
    `checklist.stats_sujeto`, que los trata como expediente aparte.
    """
    stmt = (
        select(func.count().label("total"),
               func.count().filter(Documento.estado_calc == "ok").label("ok"))
        .select_from(Documento)
        .outerjoin(Sujeto, Sujeto.id == Documento.sujeto_id)
        .where(Documento.company_id == cid,
               Documento.obligatorio.is_(True),
               Documento.es_emsipor.is_(False))
    )
    if scope:
        stmt = stmt.where(or_(Documento.contrato_id == scope,
                             Sujeto.contrato_id == scope))
    fila = db.execute(stmt).one()
    total, ok = int(fila.total or 0), int(fila.ok or 0)
    return {"docs_total": total, "docs_ok": ok,
            "cumplimiento_pct": round(100 * ok / total) if total else 0}


def _company_out(db: Session, c: Company, scope: uuid.UUID | None) -> dict:
    m = _cumplimiento_empresa(db, c.id, scope)
    return {
        "id": str(c.id), "nombre": c.nombre, "rut": c.rut, "email": c.email,
        "status": c.status, "es_demo": c.es_demo,
        "created_at": c.created_at.isoformat(),
        "cumplimiento_pct": m["cumplimiento_pct"],
        "docs_ok": m["docs_ok"], "docs_total": m["docs_total"],
    }


def _usuario_out(u: User, contrato_nombre: str | None = None) -> dict:
    return {
        "id": str(u.id), "nombre": u.nombre, "email": u.email, "role": u.role,
        "contrato_id": str(u.contrato_id) if u.contrato_id else None,
        "contrato_nombre": contrato_nombre,
        "unidad_negocio": u.unidad_negocio,
        "activo": u.activo, "status": u.status,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        "created_at": u.created_at.isoformat(),
    }


def _valida_unidad(
    unidad: str | None,
    db: Session | None = None,
    cid: uuid.UUID | None = None,
) -> str | None:
    """Normaliza la unidad de negocio del usuario; 400 si no está en catálogo/empresa."""
    if unidad is None:
        return None
    u = unidad.strip()
    if not u:
        return None
    validas = nombres_unidades_validas(db, cid) if (db is not None and cid is not None) else list(UNIDADES_NEGOCIO)
    if u not in validas:
        raise err(400, "UNIDAD_NEGOCIO_INVALIDA",
                  f"Unidad de negocio debe ser una de: {', '.join(validas)}")
    return u


def _get_company(db: Session, cid: uuid.UUID) -> Company:
    c = db.get(Company, cid)
    if not c or c.id != cid:
        raise err(404, "NO_ENCONTRADO", "Empresa no existe")
    return c


def _get_usuario(db: Session, cid: uuid.UUID, uid: uuid.UUID) -> User:
    """Un usuario de otra empresa devuelve 404, no 403 (§3.3)."""
    u = db.get(User, uid)
    if not u or u.company_id != cid or u.role == "admin":
        raise err(404, "NO_ENCONTRADO", "Usuario no existe")
    return u


def _valida_contrato(db: Session, cid: uuid.UUID,
                     contrato_id: uuid.UUID) -> Contrato:
    """El contrato del contract_admin tiene que ser de la propia empresa."""
    c = db.get(Contrato, contrato_id)
    if not c or c.company_id != cid:
        raise err(400, "CONTRATO_INVALIDO",
                  "El contrato indicado no pertenece a la empresa")
    return c


def _valida_rol(role: str, contrato_id: uuid.UUID | None) -> None:
    """Refleja el CHECK de `users`: el contrato es obligatorio y exclusivo de
    los roles acotados (contract_admin, visor, rrhh)."""
    if role not in ROLES_INVITABLES:
        raise err(400, "ROL_INVALIDO",
                  "role debe ser 'company', 'contract_admin', 'visor', 'adc' o 'rrhh'")
    if role in ("contract_admin", "visor", "rrhh") and not contrato_id:
        raise err(400, "CONTRATO_REQUERIDO",
                  "Un usuario acotado a contrato necesita contrato_id")
    if role == "company" and contrato_id:
        raise err(400, "CONTRATO_NO_APLICA",
                  "Un usuario de empresa no puede estar acotado a un contrato")


def _otros_admins_activos(db: Session, cid: uuid.UUID,
                          excluir: uuid.UUID) -> int:
    """Cuántos usuarios `company` activos quedarían aparte del indicado."""
    return db.scalar(
        select(func.count()).select_from(User).where(
            User.company_id == cid, User.role == "company",
            User.activo.is_(True), User.id != excluir)
    ) or 0


def _proteger_ultimo_admin(db: Session, cid: uuid.UUID, u: User) -> None:
    if u.role != "company" or not u.activo:
        return
    if _otros_admins_activos(db, cid, u.id) == 0:
        raise err(400, "ULTIMO_ADMINISTRADOR",
                  "La empresa debe conservar al menos un usuario 'company' "
                  "activo; asigna otro administrador antes de este cambio")


# ------------------------------------------------------------------- perfil
@router.get("")
def perfil(db: Session = Depends(get_db),
           cid: uuid.UUID = Depends(get_company_id),
           user: User = Depends(get_current_user)):
    """Perfil de la empresa del token con su cumplimiento global.

    Para un contract_admin el porcentaje se calcula solo con los documentos de
    su contrato: no debe ver el estado consolidado de la empresa.
    """
    c = _get_company(db, cid)
    return _company_out(db, c, contrato_scope(user))


@router.patch("")
def editar_perfil(body: CompanyPatch, db: Session = Depends(get_db),
                  cid: uuid.UUID = Depends(get_company_id),
                  user: User = Depends(require_company)):
    """Actualiza los datos de contacto. RUT y status no son editables aquí."""
    c = _get_company(db, cid)
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a actualizar")
    for k, v in data.items():
        setattr(c, k, v)
    c.updated_at = datetime.now(timezone.utc)
    actividad.log(db, cid, "actualizacion", "empresa",
                  f"Perfil de empresa actualizado ({', '.join(sorted(data))})",
                  user_id=user.id, entidad_tipo="empresa", entidad_id=c.id)
    db.commit()
    return _company_out(db, c, contrato_scope(user))


# ----------------------------------------------------------------- usuarios
@router.get("/usuarios")
def listar_usuarios(role: str | None = Query(None),
                    activo: bool | None = Query(None),
                    p: Page = Depends(paginacion),
                    db: Session = Depends(get_db),
                    cid: uuid.UUID = Depends(get_company_id),
                    user: User = Depends(get_current_user)):
    """Usuarios de la empresa. Un contract_admin solo ve los de su contrato."""
    q = (select(User, Contrato.nombre.label("contrato_nombre"))
         .outerjoin(Contrato, Contrato.id == User.contrato_id)
         .where(User.company_id == cid, User.role != "admin"))
    scope = contrato_scope(user)
    if scope:
        q = q.where(User.contrato_id == scope)
    if role:
        q = q.where(User.role == role)
    if activo is not None:
        q = q.where(User.activo.is_(activo))
    if p.search:
        like = f"%{p.search}%"
        q = q.where(or_(User.nombre.ilike(like), User.email.ilike(like)))

    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    q = aplicar_orden(q, User, p.sort, ORDEN_USUARIOS, "nombre")
    filas = db.execute(q.offset(p.offset).limit(p.page_size)).all()
    items = [_usuario_out(f[0], f.contrato_nombre) for f in filas]
    return sobre(items, total, p)


@router.post("/usuarios", status_code=201)
def invitar_usuario(body: UsuarioIn, db: Session = Depends(get_db),
                    cid: uuid.UUID = Depends(get_company_id),
                    user: User = Depends(require_company)):
    """Invita un usuario a la empresa.

    Se genera una contraseña temporal que se envía por correo junto con el
    enlace al contrato (o a la empresa). El invitado la cambia al primer
    ingreso. También se emite un token de activación de un solo uso, por si
    pierde el correo: el enlace de restablecimiento lo genera `auth`.

    El usuario hereda el `status` de la empresa para que la aprobación de la
    cuenta siga siendo una decisión única del admin de plataforma.
    """
    c = _get_company(db, cid)
    if c.status != "approved":
        raise err(403, "EMPRESA_NO_APROBADA",
                  "La empresa debe estar aprobada para invitar usuarios")
    _valida_rol(body.role, body.contrato_id)
    if body.contrato_id:
        _valida_contrato(db, cid, body.contrato_id)
    unidad = _valida_unidad(body.unidad_negocio, db, cid)
    # El email es único a nivel de plataforma. La comprobación previa solo
    # alcanza a los usuarios visibles por RLS (la propia empresa); para el resto
    # el 409 lo produce el IntegrityError de más abajo.
    if db.scalar(select(User).where(User.email == body.email)):
        raise err(409, "USUARIO_DUPLICADO", "El email ya está registrado")

    clave_temporal = _clave_temporal()
    u = User(
        email=str(body.email), nombre=body.nombre, role=body.role,
        company_id=cid, contrato_id=body.contrato_id,
        unidad_negocio=unidad,
        # Contraseña temporal: se envía por correo y el invitado la cambia al
        # entrar. Antes era un secreto aleatorio inservible, que dejaba al
        # invitado sin forma de entrar (y sin correo que lo avisara).
        password_hash=hash_password(clave_temporal),
        activo=True, status=c.status,
    )
    db.add(u)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise err(409, "USUARIO_DUPLICADO", "El email ya está registrado")

    _, token_hash, expira = _nuevo_token_activacion()
    db.add(PasswordResetToken(user_id=u.id, token_hash=token_hash,
                              expires_at=expira))
    actividad.log(db, cid, "creacion", "usuarios",
                  f"Usuario {u.email} invitado con rol {u.role}",
                  user_id=user.id, entidad_tipo="usuario", entidad_id=u.id)
    db.commit()

    # Correo de invitación con las credenciales temporales. El enlace lo arma
    # el servidor (`settings.app_url`), nunca el cliente.
    contrato_nombre = None
    enlace = None
    if body.contrato_id:
        cto = db.get(Contrato, body.contrato_id)
        contrato_nombre = cto.nombre if cto else None
        enlace = f"{settings.app_url.rstrip('/')}/contratos/{body.contrato_id}"
    else:
        enlace = f"{settings.app_url.rstrip('/')}/login"
    enviar_invitacion(to_email=u.email, nombre=u.nombre, clave=clave_temporal,
                      rol=_ROL_ETIQUETA.get(body.role, body.role),
                      contrato_nombre=contrato_nombre, enlace=enlace,
                      empresa=c.nombre)

    logger.info("usuario invitado id=%s role=%s", u.id, u.role)
    salida = {"id": str(u.id), "email": u.email, "role": u.role,
              "activacion_expira_at": expira.isoformat()}
    if settings.jwt_secret.startswith("dev-"):
        # Solo con el secreto de desarrollo por defecto: en producción la
        # clave viaja únicamente por el correo.
        salida["_dev_clave"] = clave_temporal
    return salida


@router.patch("/usuarios/{uid}")
def editar_usuario(uid: uuid.UUID, body: UsuarioPatch,
                   db: Session = Depends(get_db),
                   cid: uuid.UUID = Depends(get_company_id),
                   user: User = Depends(require_company)):
    """Cambia nombre, rol, contrato o actividad de un usuario.

    Pasar a `company` libera el contrato; pasar a `contract_admin` lo exige. Se
    rechaza cualquier cambio que deje a la empresa sin administrador activo.
    """
    u = _get_usuario(db, cid, uid)
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise err(400, "SIN_CAMBIOS", "No se indicó ningún campo a actualizar")

    role = data.get("role", u.role)
    contrato_id = data.get("contrato_id", u.contrato_id)
    if role == "company":
        contrato_id = None          # el ámbito empresa no se acota a contratos
    _valida_rol(role, contrato_id)
    if contrato_id and contrato_id != u.contrato_id:
        _valida_contrato(db, cid, contrato_id)

    degrada = role != "company"
    desactiva = data.get("activo") is False
    if degrada or desactiva:
        _proteger_ultimo_admin(db, cid, u)

    if "nombre" in data:
        u.nombre = data["nombre"]
    if "activo" in data:
        u.activo = data["activo"]
    if "unidad_negocio" in data:
        u.unidad_negocio = _valida_unidad(data["unidad_negocio"], db, cid)
    u.role = role
    u.contrato_id = contrato_id
    u.updated_at = datetime.now(timezone.utc)

    actividad.log(db, cid, "actualizacion", "usuarios",
                  f"Usuario {u.email} actualizado ({', '.join(sorted(data))})",
                  user_id=user.id, entidad_tipo="usuario", entidad_id=u.id)
    db.commit()
    nombre_contrato = None
    if u.contrato_id:
        c = db.get(Contrato, u.contrato_id)
        nombre_contrato = c.nombre if c else None
    return _usuario_out(u, nombre_contrato)


@router.delete("/usuarios/{uid}")
def desactivar_usuario(uid: uuid.UUID, db: Session = Depends(get_db),
                       cid: uuid.UUID = Depends(get_company_id),
                       user: User = Depends(require_company)):
    """Baja lógica: el usuario nunca se borra para no perder la trazabilidad de
    `actividad`, que referencia su id. Se revocan sus refresh tokens para que la
    sesión abierta muera en el siguiente refresco."""
    u = _get_usuario(db, cid, uid)
    _proteger_ultimo_admin(db, cid, u)
    ahora = datetime.now(timezone.utc)
    u.activo = False
    u.updated_at = ahora
    revocados = 0
    for rt in db.scalars(select(RefreshToken).where(
            RefreshToken.user_id == u.id, RefreshToken.revoked_at.is_(None))):
        rt.revoked_at = ahora
        revocados += 1
    actividad.log(db, cid, "actualizacion", "usuarios",
                  f"Usuario {u.email} desactivado", user_id=user.id,
                  entidad_tipo="usuario", entidad_id=u.id)
    db.commit()
    return {"ok": True, "id": str(u.id), "activo": False,
            "tokens_revocados": revocados}


# ------------------------------------------------------- unidades de negocio
_EMAIL_SIMPLE_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class UnidadPersonaIn(BaseModel):
    nombre: str
    email: str
    user_id: str | None = None


class UnidadNivelIn(BaseModel):
    id: str | None = None
    nombre: str
    orden: int | None = None
    rol: Literal["editor", "visor"] = "visor"
    acceso_automatico: bool = True
    personas: list[UnidadPersonaIn] = []


class UnidadNegocioIn(BaseModel):
    nombre: str
    color: str | None = None
    niveles: list[UnidadNivelIn] | None = None


class UnidadNegocioPut(BaseModel):
    nombre: str | None = None
    color: str | None = None
    niveles: list[UnidadNivelIn] | None = None


def _normalizar_niveles(niveles_in: list[UnidadNivelIn]) -> list[dict]:
    salida: list[dict] = []
    for idx, lv in enumerate(niveles_in):
        nom = (lv.nombre or "").strip()
        if not nom:
            raise err(400, "NIVEL_INVALIDO", "Cada nivel jerárquico requiere un nombre")
        vistos: set[str] = set()
        personas: list[dict] = []
        for p in lv.personas:
            em = (p.email or "").strip().lower()
            pn = (p.nombre or "").strip()
            if not pn or not _EMAIL_SIMPLE_RE.match(em):
                raise err(400, "PERSONA_INVALIDA", f"Correo o nombre inválido para '{p.email}'")
            if em in vistos:
                continue
            vistos.add(em)
            personas.append({
                "user_id": p.user_id,
                "nombre": pn,
                "email": em,
            })
        salida.append({
            "id": (lv.id or "").strip() or f"n-{uuid.uuid4().hex[:8]}",
            "nombre": nom,
            "orden": idx + 1,
            "rol": lv.rol,
            "acceso_automatico": bool(lv.acceso_automatico),
            "personas": personas,
        })
    return salida


@router.get("/unidades-negocio")
def listar_unidades_negocio(
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(get_current_user),
):
    """Listado completo de unidades de negocio de la empresa con su jerarquía."""
    return {"items": unidades_empresa_enriquecidas(db, cid)}


@router.post("/unidades-negocio", status_code=201)
def crear_unidad_negocio(
    body: UnidadNegocioIn,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(require_company),
):
    """Crea una nueva unidad de negocio con sus niveles jerárquicos base."""
    c = _get_company(db, cid)
    nombre = (body.nombre or "").strip()
    if not nombre:
        raise err(400, "NOMBRE_REQUERIDO", "Escribe el nombre de la unidad de negocio")

    unidades = unidades_config_raw(db, cid)
    if any(u["nombre"].lower() == nombre.lower() for u in unidades):
        raise err(409, "UNIDAD_DUPLICADA", f"Ya existe una unidad llamada '{nombre}'")

    niveles = (
        _normalizar_niveles(body.niveles)
        if body.niveles is not None
        else niveles_unidad_base()
    )
    color = (body.color or "").strip() or DEFAULT_BU_COLORS[len(unidades) % len(DEFAULT_BU_COLORS)]
    nueva = {
        "id": str(uuid.uuid4()),
        "nombre": nombre,
        "color": color,
        "es_base": False,
        "niveles": niveles,
    }
    unidades.append(nueva)
    c.unidades_negocio_config = list(unidades)
    c.updated_at = datetime.now(timezone.utc)
    actividad.log(
        db, cid, "creacion", "empresa",
        f"Unidad de negocio '{nombre}' creada con {len(niveles)} niveles",
        user_id=user.id, entidad_tipo="empresa", entidad_id=c.id,
    )
    db.commit()
    enriquecidas = unidades_empresa_enriquecidas(db, cid)
    item = next((u for u in enriquecidas if u["id"] == nueva["id"]), nueva)
    return {"item": item, "items": enriquecidas}


def _despachar_invitaciones(correos: list[dict]) -> None:
    """Envía invitaciones pendientes después de confirmar la transacción en BD."""
    for correo in correos:
        try:
            enviar_invitacion(**correo)
        except Exception:
            logger.warning("No se pudo enviar invitación a %s", correo.get("to_email"), exc_info=True)


def _crear_cuentas_unidad(
    db: Session,
    c: Company,
    unidad_nombre: str,
    niveles: list[dict],
    primer_contrato: Contrato | None,
    por_email: dict[str, User],
) -> tuple[list[dict], list[dict]]:
    """Crea cuentas `User` faltantes para niveles con acceso automático y retorna invitados y correos pendientes."""
    invitados: list[dict] = []
    correos_pendientes: list[dict] = []
    if not (primer_contrato and c.status == "approved"):
        return invitados, correos_pendientes

    auto_map: dict[str, tuple[str, str]] = {}
    for lv in niveles:
        if lv.get("acceso_automatico"):
            for p in lv.get("personas", []):
                em = (p.get("email") or "").strip().lower()
                if em and em not in auto_map:
                    auto_map[em] = (lv.get("rol", "visor"), p.get("nombre") or em)

    for em, (rol_lv, nom_p) in auto_map.items():
        if em in por_email:
            continue
        if db.scalar(select(User.id).where(func.lower(User.email) == em)):
            continue
        clave_tmp = _clave_temporal()
        rol_db = "contract_admin" if rol_lv == "editor" else "visor"
        nuevo_u = User(
            email=em,
            nombre=nom_p,
            role=rol_db,
            company_id=c.id,
            contrato_id=primer_contrato.id,
            unidad_negocio=unidad_nombre,
            password_hash=hash_password(clave_tmp),
            activo=True,
            status=c.status,
        )
        try:
            with db.begin_nested():
                db.add(nuevo_u)
                db.flush()
        except IntegrityError:
            continue
        _, tok_hash, expira = _nuevo_token_activacion()
        db.add(PasswordResetToken(user_id=nuevo_u.id, token_hash=tok_hash, expires_at=expira))
        por_email[em] = nuevo_u
        enlace = f"{settings.app_url.rstrip('/')}/contratos/{primer_contrato.id}"
        correos_pendientes.append({
            "to_email": nuevo_u.email,
            "nombre": nuevo_u.nombre or nom_p,
            "clave": clave_tmp,
            "rol": _ROL_ETIQUETA.get(rol_db, rol_db),
            "contrato_nombre": primer_contrato.nombre,
            "enlace": enlace,
            "empresa": c.nombre,
        })
        info_inv = {"email": em, "nombre": nom_p, "role": rol_db}
        if settings.jwt_secret.startswith("dev-"):
            info_inv["_dev_clave"] = clave_tmp
        invitados.append(info_inv)

    return invitados, correos_pendientes


def materializar_encargados_unidad(
    db: Session,
    cid: uuid.UUID,
    unidad_nombre: str | None,
    contrato: Contrato,
) -> tuple[list[dict], list[dict]]:
    """Materializa cuentas de encargados con acceso automático al vincular un contrato a una unidad."""
    if not unidad_nombre:
        return [], []
    c = db.get(Company, cid)
    if not c or c.status != "approved":
        return [], []

    unidades = unidades_config_raw(db, cid)
    idx = next((i for i, u in enumerate(unidades) if u["nombre"] == unidad_nombre), None)
    if idx is None:
        return [], []

    niveles = [dict(lv, personas=[dict(p) for p in lv.get("personas", [])]) for lv in unidades[idx].get("niveles", [])]
    usuarios_emp = list(db.scalars(select(User).where(User.company_id == cid, User.role != "admin")))
    por_email = {u.email.lower(): u for u in usuarios_emp}

    invitados, correos = _crear_cuentas_unidad(db, c, unidad_nombre, niveles, contrato, por_email)
    if invitados:
        for lv in niveles:
            for p in lv.get("personas", []):
                u_match = por_email.get((p.get("email") or "").lower())
                if u_match:
                    p["user_id"] = str(u_match.id)
        unidades[idx] = {**unidades[idx], "niveles": niveles}
        c.unidades_negocio_config = list(unidades)
        c.updated_at = datetime.now(timezone.utc)
    return invitados, correos


@router.put("/unidades-negocio/{unidad_id}")
def actualizar_unidad_negocio(
    unidad_id: str,
    body: UnidadNegocioPut,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(require_company),
):
    """Actualiza nombre, color, jerarquía y personas de una unidad de negocio,
    sincronizando `contratos.unidad_negocio` y `users.unidad_negocio`."""
    c = _get_company(db, cid)
    unidades = unidades_config_raw(db, cid)
    idx = next((i for i, u in enumerate(unidades) if u["id"] == unidad_id), None)
    if idx is None:
        raise err(404, "NO_ENCONTRADO", "Unidad de negocio no existe")

    actual = unidades[idx]
    nombre_anterior = actual["nombre"]
    nombre_nuevo = (body.nombre.strip() if body.nombre is not None else nombre_anterior)
    if not nombre_nuevo:
        raise err(400, "NOMBRE_REQUERIDO", "El nombre de la unidad no puede quedar vacío")
    if any(
        i != idx and u["nombre"].lower() == nombre_nuevo.lower()
        for i, u in enumerate(unidades)
    ):
        raise err(409, "UNIDAD_DUPLICADA", f"Ya existe una unidad llamada '{nombre_nuevo}'")

    prev_auto_emails = {
        p["email"].lower()
        for lv in actual.get("niveles", [])
        if lv.get("acceso_automatico")
        for p in lv.get("personas", [])
        if p.get("email")
    }
    niveles_nuevos = (
        _normalizar_niveles(body.niveles)
        if body.niveles is not None
        else actual.get("niveles", [])
    )
    color_nuevo = (body.color or "").strip() or actual.get("color") or DEFAULT_BU_COLORS[0]

    # Cascada de renombrado en contratos y usuarios existentes
    if nombre_nuevo != nombre_anterior:
        db.execute(
            update(Contrato)
            .where(Contrato.company_id == cid, Contrato.unidad_negocio == nombre_anterior)
            .values(unidad_negocio=nombre_nuevo)
        )
        db.execute(
            update(User)
            .where(User.company_id == cid, User.unidad_negocio == nombre_anterior)
            .values(unidad_negocio=nombre_nuevo)
        )

    # Sincronización de personas con acceso automático -> users.unidad_negocio y rol
    new_auto_map: dict[str, tuple[str, str]] = {}
    for lv in niveles_nuevos:
        if lv.get("acceso_automatico"):
            for p in lv.get("personas", []):
                em = p["email"].lower()
                if em not in new_auto_map:
                    new_auto_map[em] = (lv["rol"], p["nombre"])

    usuarios_emp = list(
        db.scalars(select(User).where(User.company_id == cid, User.role != "admin"))
    )
    por_email = {u.email.lower(): u for u in usuarios_emp}

    for u in usuarios_emp:
        em = u.email.lower()
        if em in new_auto_map:
            rol_lv, _ = new_auto_map[em]
            u.unidad_negocio = nombre_nuevo
            if u.role in ("contract_admin", "visor"):
                u.role = "contract_admin" if rol_lv == "editor" else "visor"
            u.updated_at = datetime.now(timezone.utc)
        elif em in prev_auto_emails and u.unidad_negocio in (nombre_anterior, nombre_nuevo):
            u.unidad_negocio = None
            u.updated_at = datetime.now(timezone.utc)

    # Si hay personas nuevas con acceso automático y la unidad ya tiene contratos,
    # se crea su cuenta vinculada al primer contrato y con unidad_negocio asignada.
    primer_contrato = db.scalar(
        select(Contrato)
        .where(Contrato.company_id == cid, Contrato.unidad_negocio == nombre_nuevo)
        .order_by(Contrato.created_at)
        .limit(1)
    )
    invitados, correos_pendientes = _crear_cuentas_unidad(
        db, c, nombre_nuevo, niveles_nuevos, primer_contrato, por_email
    )

    # Enriquecer user_id en las personas persistidas
    for lv in niveles_nuevos:
        for p in lv["personas"]:
            u_match = por_email.get(p["email"].lower())
            if u_match:
                p["user_id"] = str(u_match.id)

    unidades[idx] = {
        "id": actual["id"],
        "nombre": nombre_nuevo,
        "color": color_nuevo,
        "es_base": bool(actual.get("es_base", False)),
        "niveles": niveles_nuevos,
    }
    c.unidades_negocio_config = list(unidades)
    c.updated_at = datetime.now(timezone.utc)
    actividad.log(
        db, cid, "actualizacion", "empresa",
        f"Unidad de negocio '{nombre_nuevo}' actualizada ({len(niveles_nuevos)} niveles)",
        user_id=user.id, entidad_tipo="empresa", entidad_id=c.id,
    )
    db.commit()
    _despachar_invitaciones(correos_pendientes)
    enriquecidas = unidades_empresa_enriquecidas(db, cid)
    item = next((u for u in enriquecidas if u["id"] == unidad_id), unidades[idx])
    return {"item": item, "items": enriquecidas, "invitados": invitados}


@router.delete("/unidades-negocio/{unidad_id}")
def eliminar_unidad_negocio(
    unidad_id: str,
    db: Session = Depends(get_db),
    cid: uuid.UUID = Depends(get_company_id),
    user: User = Depends(require_company),
):
    """Elimina una unidad de negocio personalizada y desvincula contratos/usuarios."""
    c = _get_company(db, cid)
    unidades = unidades_config_raw(db, cid)
    objetivo = next((u for u in unidades if u["id"] == unidad_id), None)
    if objetivo is None:
        raise err(404, "NO_ENCONTRADO", "Unidad de negocio no existe")
    if objetivo.get("es_base"):
        raise err(
            400,
            "UNIDAD_BASE_PROTEGIDA",
            "Las unidades base del catálogo no se eliminan; puedes renombrarlas o editar sus niveles",
        )

    restantes = [u for u in unidades if u["id"] != unidad_id]
    nombre = objetivo["nombre"]
    db.execute(
        update(Contrato)
        .where(Contrato.company_id == cid, Contrato.unidad_negocio == nombre)
        .values(unidad_negocio=None)
    )
    db.execute(
        update(User)
        .where(User.company_id == cid, User.unidad_negocio == nombre)
        .values(unidad_negocio=None)
    )
    c.unidades_negocio_config = list(restantes)
    c.updated_at = datetime.now(timezone.utc)
    actividad.log(
        db, cid, "actualizacion", "empresa",
        f"Unidad de negocio '{nombre}' eliminada",
        user_id=user.id, entidad_tipo="empresa", entidad_id=c.id,
    )
    db.commit()
    return {"ok": True, "items": unidades_empresa_enriquecidas(db, cid)}
