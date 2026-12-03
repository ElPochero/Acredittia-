from __future__ import annotations

import re
import time
import uuid
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...config import settings
from ...deps import err, get_company_id, get_current_user, get_db, require_company
from ...models import Contrato, User
from ...services.platform import email as svc

router = APIRouter(prefix="/emails", tags=["emails"])
router_contacto = APIRouter(tags=["contacto"])
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

_LIMITE = defaultdict(lambda: deque())
_LIMITE_MAX = 5
_LIMITE_VENTANA = 60.0


def _rate_limit(clave: str) -> None:
    ahora = time.time()
    cola = _LIMITE[clave]
    while cola and ahora - cola[0] > _LIMITE_VENTANA:
        cola.popleft()
    if len(cola) >= _LIMITE_MAX:
        raise err(429, "LIMITE_CORREOS", "Demasiadas solicitudes de envío")
    cola.append(ahora)


class TestMailIn(BaseModel):
    plantilla: str
    para: str | None = None


@router.get("/preview/{plantilla}")
def preview(plantilla: str, contrato_id: uuid.UUID = Query(...),
            db: Session = Depends(get_db),
            cid: uuid.UUID = Depends(get_company_id),
            _user: User = Depends(require_company)):
    c = db.get(Contrato, contrato_id)
    if not c or c.company_id != cid:
        raise err(404, "CONTRATO_NO_ENCONTRADO", "Contrato no encontrado")
    if plantilla not in ("resumen", "porvencer", "observado", "semanal", "invitacion"):
        raise err(400, "PLANTILLA_INVALIDA", "Plantilla desconocida")
    asunto, html_body, texto = svc.construir_correo(db, plantilla, c)
    return {"plantilla": plantilla, "asunto": asunto, "html": html_body,
            "text": texto}


@router.post("/test")
def test_email(body: TestMailIn, request: Request,
               db: Session = Depends(get_db),
               cid: uuid.UUID = Depends(get_company_id),
               user: User = Depends(require_company)):
    clave = f"{cid}:{user.id}:{request.client.host if request.client else ''}"
    _rate_limit(clave)
    if body.plantilla not in ("resumen", "porvencer", "observado", "semanal", "invitacion"):
        raise err(400, "PLANTILLA_INVALIDA", "Plantilla desconocida")
    if body.plantilla == "invitacion" and not body.para:
        raise err(400, "FALTA_DESTINATARIO", "Invitación necesita destinatario")
    contrato = db.scalars(__import__("sqlalchemy").select(Contrato).where(
        Contrato.company_id == cid).order_by(Contrato.created_at.asc())).first()
    if not contrato:
        raise err(404, "CONTRATO_NO_ENCONTRADO", "No hay contrato para previsualizar")
    if body.plantilla == "invitacion":
        asunto, html_body, texto = svc.correo_invitacion(
            empresa=svc._contexto(db, contrato)["empresa"],
            nombre="Colaborador del contrato",
            correo=body.para or "",
            clave="Acr7k2qp!",
            rol="Colaborador del contrato",
            contrato=contrato.nombre,
            enlace=settings.app_url.rstrip('/') + "/login",
        )
    elif body.plantilla == "resumen":
        asunto, html_body, texto = svc.datos_resumen(db, contrato)
    elif body.plantilla == "porvencer":
        asunto, html_body, texto = svc.datos_porvencer(db, contrato)
    elif body.plantilla == "observado":
        asunto, html_body, texto = svc.datos_observado(db, contrato)
    else:
        asunto, html_body, texto = svc.datos_semanal(db, contrato)
    from ...services.platform.jobs import enqueue
    destinos = []
    if body.plantilla == "invitacion":
        destinos = [body.para] if body.para else []
    else:
        for u in db.scalars(__import__("sqlalchemy").select(User).where(
                User.company_id == cid, User.activo == True, User.status == "approved")):
            if u.email:
                destinos.append(u.email)
        if not destinos and body.para:
            destinos = [body.para]
    for d in destinos:
        enqueue("enviar_email", to_email=d, subject=asunto,
                html_body=html_body, text_body=texto)
    return {"enviados": len(destinos), "asunto": asunto}


class ContactoIn(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=120)
    apellido: str = Field("", max_length=120)
    email: str = Field(..., min_length=3, max_length=254)
    empresa: str = Field("", max_length=160)
    mensaje: str = Field(..., min_length=1, max_length=4000)
    honey: str = Field("", alias="_honey", max_length=120)

    model_config = {"populate_by_name": True}


@router_contacto.post("/contacto")
def enviar_contacto(body: ContactoIn, request: Request):
    """Recibe el formulario público de contacto/soporte y lo despacha por SMTP propio."""
    if body.honey.strip():
        return {
            "ok": True,
            "message": "¡Gracias! Recibimos tu mensaje y te contactaremos pronto.",
        }

    ip = (
        request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    _rate_limit(f"contacto:{ip}")

    nombre = body.nombre.strip()
    apellido = body.apellido.strip()
    email = body.email.strip()
    empresa = body.empresa.strip()
    mensaje = body.mensaje.strip()
    if not nombre or not email or not mensaje:
        raise err(400, "CAMPOS_REQUERIDOS", "Completa tu nombre, email y mensaje.")
    if not _EMAIL_RE.match(email):
        raise err(400, "EMAIL_INVALIDO", "Revisa que tu email esté bien escrito.")

    nombre_completo = f"{nombre} {apellido}".strip()
    destino = (settings.contact_destination_email or settings.email_from).strip()
    asunto = f"Nuevo contacto ACREDITTIA: {nombre_completo}" + (
        f" ({empresa})" if empresa else ""
    )
    contenido = (
        svc._parrafo(f"<strong>Nombre:</strong> {svc._e(nombre_completo)}")
        + svc._parrafo(f"<strong>Email:</strong> {svc._e(email)}")
        + (svc._parrafo(f"<strong>Empresa:</strong> {svc._e(empresa)}") if empresa else "")
        + svc._parrafo(
            f"<strong>Mensaje:</strong><br>{svc._e(mensaje).replace(chr(10), '<br>')}"
        )
    )
    html_body = svc._layout(
        titulo="Nuevo mensaje de contacto",
        preheader=f"Mensaje de {nombre_completo}",
        contenido=contenido,
    )
    text_body = (
        f"Nombre: {nombre_completo}\nEmail: {email}\n"
        + (f"Empresa: {empresa}\n" if empresa else "")
        + f"\nMensaje:\n{mensaje}\n"
    )
    try:
        svc.enviar_email(destino, asunto, html_body, text_body)
    except Exception as exc:  # noqa: BLE001
        raise err(502, "SMTP_ERROR", "No se pudo enviar el mensaje en este momento.") from exc

    return {
        "ok": True,
        "message": "¡Gracias! Recibimos tu mensaje y te contactaremos pronto.",
    }
