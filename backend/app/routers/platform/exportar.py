"""Exportación documental en ZIP por plataforma de destino (H-20, H-29).

Un único constructor (`_plan`) alimenta la vista previa (`GET /exportar/arbol`) y
la descarga (`GET /exportar/zip`): lo que el usuario ve antes de confirmar es
exactamente lo que recibe. La plataforma elegida solo nombra el archivo raíz
(`CT-XXX_SIGA.zip`); no filtra documentos: únicamente las plantillas EMSIPOR
llevan `plataforma`, así que filtrar por ella dejaría vacía la exportación de
Personal y Equipos.

Estructuras por sección (`estructura=empresa:sueltos,personal:carpetas,...`):

* `sueltos`  — los archivos van directo a la carpeta de la sección.
* `carpetas` — una carpeta por ficha (documento de empresa, trabajador o equipo).
* `pdf`      — un PDF unido por ficha. Si la unión falla o la ficha no tiene
  PDFs, se degrada a los archivos originales dentro de su carpeta.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...database import worker_session
from ...deps import (contrato_scope, err, get_company_id, get_current_user,
                    get_db, require_contrato)
from ...models import Contrato, Documento, DocumentoArchivo, Sujeto, User
from ...services.platform import actividad
from ...services.platform.firma_evidencia import empaquetar_bagit_zip, firmar_manifiesto_obj
from ...services.platform.storage import get_storage
from ...services.platform.tasks import contexto_de_documento
from ...services.platform.validador_documental import (
    ROLES_SALUD_AUTORIZADOS,
    inferir_clasificacion_documento,
)

logger = logging.getLogger("acredittia.exportar")

router = APIRouter(prefix="/exportar", tags=["exportar"])

SECCIONES: dict[str, str] = {
    "empresa": "Empresa",
    "personal": "Personal",
    "equipos": "Equipos",
    "licencia": "Licencia Interna",
}
SECCION_DIR = {
    "empresa": "01_Empresa",
    "personal": "02_Personal",
    "equipos": "03_Equipos",
    "licencia": "04_Licencia_Interna",
}
MODOS = ("sueltos", "carpetas", "pdf")
PLATAFORMAS = ("SIGA", "DIRECTIC", "SGES", "Academia MLP", "EMSIPOR")


# --------------------------------------------------------------------- utilidades
def _limpio(texto: str | None, limite: int = 90) -> str:
    """Nombre seguro para ZIP: sin tildes, saltos de línea, traversal ni caracteres reservados."""
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.replace("\x00", "").replace("\r", " ").replace("\n", " ").replace("..", "-")
    t = re.sub(r'[\\/:*?"<>|]+', "-", t).strip(" .")
    return t[:limite] or "sin-nombre"


def sanitizar_ruta_zip(ruta: str) -> str:
    """Normaliza una ruta relativa dentro de un ZIP evitando Zip Slip y saltos de línea."""
    limpia = (ruta or "").replace("\x00", "").replace("\r", "").replace("\n", "").replace("\\", "/")
    partes = [_limpio(p, 90) for p in limpia.split("/") if p not in ("", ".", "..")]
    return "/".join(partes) or "archivo"


def registrar_alerta_integridad(
    cid: uuid.UUID,
    user_id: uuid.UUID,
    modulo: str,
    descripcion: str,
    entidad_tipo: str,
    entidad_id: uuid.UUID,
) -> None:
    """Persiste alerta de integridad en una transacción independiente (sobrevive al HTTP 409)."""
    with worker_session(company_id=cid, user_id=user_id) as db_alerta:
        actividad.log(
            db_alerta,
            cid,
            "alerta_ia",
            modulo,
            descripcion,
            user_id=user_id,
            entidad_tipo=entidad_tipo,
            entidad_id=entidad_id,
        )
        db_alerta.commit()


def generar_sha256sums(entradas: list[tuple[str, str]]) -> bytes:
    """Formato estándar `sha256sum -c`: `<64-hex>  <ruta_zip>\\n`."""
    lineas = [f"{digest}  {ruta}" for digest, ruta in entradas]
    return ("\n".join(lineas) + ("\n" if lineas else "")).encode("utf-8")


def _codigo(contrato: Contrato | None) -> str:
    if contrato is None:
        return "EMPRESA"
    return contrato.codigo or f"CT-{str(contrato.id)[:8].upper()}"


def _nombre_zip(contrato: Contrato | None, plataforma: str) -> str:
    return f"{_codigo(contrato)}_{_limpio(plataforma, 40).replace(' ', '-')}.zip"


def _parse_incluir(valor: str | None) -> list[str]:
    claves = [p.strip() for p in (valor or "").split(",") if p.strip()]
    if not claves:
        return ["empresa", "personal", "equipos"]
    invalidas = [c for c in claves if c not in SECCIONES]
    if invalidas:
        raise err(400, "SECCION_INVALIDA",
                  f"Secciones válidas: {', '.join(SECCIONES)}")
    return [c for c in SECCIONES if c in claves]      # orden fijo del árbol


def _parse_estructura(valor: str | None) -> dict[str, str]:
    modos = {k: "carpetas" for k in SECCIONES}
    for parte in (valor or "").split(","):
        if not parte.strip():
            continue
        clave, _, modo = parte.partition(":")
        clave, modo = clave.strip(), (modo or "carpetas").strip()
        if clave not in SECCIONES or modo not in MODOS:
            raise err(400, "ESTRUCTURA_INVALIDA",
                      f"Use 'seccion:modo' con modo en {', '.join(MODOS)}")
        modos[clave] = modo
    return modos


def _contrato(db: Session, cid: uuid.UUID, contrato_id: uuid.UUID | None,
              user: User) -> Contrato | None:
    """Contrato efectivo: el pedido o el del usuario acotado (§3.3)."""
    efectivo = contrato_id or contrato_scope(user)
    if efectivo is None:
        return None
    if contrato_id:
        require_contrato(contrato_id, user)
    c = db.get(Contrato, efectivo)
    if c is None or c.company_id != cid:
        raise err(404, "NO_ENCONTRADO", "Contrato no existe")
    return c


def _es_pdf(a: DocumentoArchivo) -> bool:
    return (a.content_type or "").lower() == "application/pdf" \
        or (a.filename or "").lower().endswith(".pdf")


def _archivos(db: Session, cid: uuid.UUID,
              ids: list[uuid.UUID]) -> dict[uuid.UUID, list[DocumentoArchivo]]:
    salida: dict[uuid.UUID, list[DocumentoArchivo]] = {}
    if not ids:
        return salida
    for a in db.scalars(select(DocumentoArchivo).where(
            DocumentoArchivo.company_id == cid,
            DocumentoArchivo.documento_id.in_(ids),
            DocumentoArchivo.deleted_at.is_(None)).order_by(
                DocumentoArchivo.created_at)):
        salida.setdefault(a.documento_id, []).append(a)
    return salida


def _sujetos(db: Session, cid: uuid.UUID, contrato: Contrato | None,
             tipo: str) -> list[Sujeto]:
    q = select(Sujeto).where(Sujeto.company_id == cid, Sujeto.tipo == tipo)
    if contrato is not None:
        q = q.where(Sujeto.contrato_id == contrato.id)
    return list(db.scalars(q.order_by(Sujeto.nombre)))


def _docs_sujetos(db: Session, cid: uuid.UUID,
                  ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Documento]]:
    salida: dict[uuid.UUID, list[Documento]] = {}
    if not ids:
        return salida
    for d in db.scalars(select(Documento).where(
            Documento.company_id == cid,
            Documento.sujeto_id.in_(ids)).order_by(Documento.titulo)):
        salida.setdefault(d.sujeto_id, []).append(d)
    return salida


def _nombre_grupo(s: Sujeto) -> str:
    return _limpio(" ".join(p for p in (s.rut or s.patente, s.nombre) if p), 80)


def _unico(ruta: str, usadas: set[str]) -> str:
    if ruta not in usadas:
        usadas.add(ruta)
        return ruta
    base, punto, ext = ruta.rpartition(".")
    i = 2
    while True:
        cand = f"{base} ({i}).{ext}" if punto else f"{ruta} ({i})"
        if cand not in usadas:
            usadas.add(cand)
            return cand
        i += 1


def _carpetas(rutas: list[str]) -> set[str]:
    carpetas: set[str] = set()
    for ruta in rutas:
        partes = ruta.split("/")[:-1]
        for i in range(1, len(partes) + 1):
            carpetas.add("/".join(partes[:i]))
    return carpetas


def _es_examen_medico_doc(d: Documento) -> bool:
    fam, _ = inferir_clasificacion_documento(
        d.titulo,
        contexto=contexto_de_documento(d),
        ejemplo_clave=d.template.ejemplo_clave if d.template else None,
        familia_override=getattr(d.template, "familia_validacion", None) if d.template else None,
        tipo_override=getattr(d.template, "tipo_documento_ia", None) if d.template else None,
    )
    return fam == "TRABAJADORES_EXAMENES"


# ------------------------------------------------------------------- plan
def _plan(db: Session, cid: uuid.UUID, contrato: Contrato | None,
          incluir: list[str], modos: dict[str, str], solo_vigentes: bool,
          user: User | None = None,
          reservar: set[str] | None = None,
          ) -> tuple[list[dict], dict]:
    """Entradas del ZIP + contadores de lo que quedó fuera.

    Cada entrada es `{seccion, ruta, archivos, meta, unir}`: `unir=True` significa que
    los `archivos` (blob_paths) se fusionan en un PDF antes de escribirse.
    """
    grupos: list[tuple[str, str, list[Documento]]] = []
    vencidos = 0
    puede_ver_medicos = user is not None and user.role in ROLES_SALUD_AUTORIZADOS

    def agregar(clave: str, grupo: str, docs: list[Documento]) -> None:
        nonlocal vencidos
        if not puede_ver_medicos:
            docs = [d for d in docs if not _es_examen_medico_doc(d)]
        if solo_vigentes:
            antes = len(docs)
            docs = [d for d in docs if d.estado_calc != "venc"]
            vencidos += antes - len(docs)
        if docs:
            grupos.append((clave, grupo, docs))

    if "empresa" in incluir:
        q = select(Documento).where(Documento.company_id == cid,
                                    Documento.sujeto_id.is_(None))
        if contrato is not None:
            q = q.where(Documento.contrato_id == contrato.id)
        for d in db.scalars(q.order_by(Documento.titulo)):
            agregar("empresa", _limpio(d.titulo), [d])

    needs_workers = "personal" in incluir or "licencia" in incluir
    needs_equipos = "equipos" in incluir
    sujetos_worker = _sujetos(db, cid, contrato, "trabajador") \
        if needs_workers else []
    sujetos_equipo = _sujetos(db, cid, contrato, "equipo") \
        if needs_equipos else []
    docs_sujeto = _docs_sujetos(
        db, cid, [s.id for s in sujetos_worker + sujetos_equipo])

    if needs_workers:
        for s in sujetos_worker:
            if "personal" in incluir:
                agregar("personal", _nombre_grupo(s),
                        [d for d in docs_sujeto.get(s.id, []) if not d.es_emsipor])
            if "licencia" in incluir:
                agregar("licencia", _nombre_grupo(s),
                        [d for d in docs_sujeto.get(s.id, []) if d.es_emsipor])
    if needs_equipos:
        for s in sujetos_equipo:
            agregar("equipos", _nombre_grupo(s), docs_sujeto.get(s.id, []))

    bienes = _archivos(db, cid, [d.id for _, _, docs in grupos for d in docs])
    storage = get_storage()
    plan: list[dict] = []
    usadas: set[str] = set(reservar or ())
    sin_archivo = 0

    def _meta_archivo(d: Documento, a: DocumentoArchivo) -> dict:
        return {
            "archivo_id": str(a.id),
            "documento_id": str(d.id),
            "titulo": d.titulo,
            "filename": a.filename,
            "blob_path": a.blob_path,
            "stored_sha256": a.sha256,
            "size_bytes": a.size_bytes,
            "estado": d.estado,
            "estado_calc": d.estado_calc,
            "vence": d.vence.isoformat() if d.vence else None,
            "estado_plataforma": getattr(d, "estado_plataforma", "sin_subir"),
            "uploaded_by": str(a.uploaded_by) if a.uploaded_by else None,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "ia_review_id": str(a.ia_review_id) if a.ia_review_id else None,
        }

    for clave, grupo, docs in grupos:
        # La vista previa promete lo que el ZIP entrega: se descartan los blobs
        # que ya no existen en el almacenamiento.
        pares = [
            (d, a) for d in docs for a in bienes.get(d.id, [])
            if storage.exists(a.blob_path)
        ]
        if not pares:
            sin_archivo += 1
            continue
        directorio = SECCION_DIR[clave]
        modo = modos[clave]

        if modo == "pdf":
            pdfs = [(d, a) for d, a in pares if _es_pdf(a)]
            if pdfs:
                plan.append({
                    "seccion": clave, "unir": True,
                    "ruta": _unico(f"{directorio}/{grupo}.pdf", usadas),
                    "archivos": [a.blob_path for _, a in pdfs],
                    "meta": [_meta_archivo(d, a) for d, a in pdfs],
                })
            for d, a in pares:
                if (d, a) in pdfs:
                    continue
                plan.append({
                    "seccion": clave, "unir": False,
                    "ruta": _unico(
                        f"{directorio}/{grupo}/{_limpio(a.filename)}", usadas),
                    "archivos": [a.blob_path],
                    "meta": [_meta_archivo(d, a)],
                })
            continue

        for d, a in pares:
            nombre = _limpio(a.filename)
            if modo == "sueltos":
                prefijo = "" if clave == "empresa" else f"{grupo}__"
                ruta = f"{directorio}/{prefijo}{nombre}"
            else:
                ruta = f"{directorio}/{grupo}/{nombre}"
            plan.append({"seccion": clave, "unir": False,
                         "ruta": _unico(ruta, usadas),
                         "archivos": [a.blob_path],
                         "meta": [_meta_archivo(d, a)]})

    return plan, {"vencidos": vencidos, "sin_archivo": sin_archivo}


# ---------------------------------------------------------------- ZIP/PDF
def _unir_pdfs(datos: list[bytes]) -> bytes | None:
    """Une PDFs con PyMuPDF; `None` si alguno no es un PDF válido.

    Con un solo archivo se devuelven los bytes intactos para preservar
    firmas electrónicas (PAdES) y hash SHA-256 originales.
    """
    if not datos:
        return None
    if len(datos) == 1:
        return datos[0]
    try:
        import fitz

        salida = fitz.open()
        try:
            for d in datos:
                with fitz.open(stream=d, filetype="pdf") as doc:
                    salida.insert_pdf(doc)
            return salida.tobytes()
        finally:
            salida.close()
    except Exception as e:      # PDF corrupto o pymupdf ausente
        logger.warning("no se pudo unir PDF (%s); se envían archivos sueltos",
                       type(e).__name__)
        return None


def _escribir_zip(
    plan: list[dict],
    *,
    incluir_manifiesto: bool = False,
    formato: str = "dip",
    cid: uuid.UUID | None = None,
    user: User | None = None,
    contrato: Contrato | None = None,
    plataforma: str = "SIGA",
) -> tempfile.SpooledTemporaryFile:
    """Escribe el ZIP en formato DIP o BagIt (RFC 8493) con manifiesto firmado."""
    storage = get_storage()
    manifiesto_activo = incluir_manifiesto or formato == "bagit"
    entries_manifest: list[dict] = []
    payload_items: list[tuple[str, bytes]] = []
    sums: list[tuple[str, str]] = []
    verified_count = 0
    legacy_count = 0

    for entrada in plan:
        datos: list[bytes] = []
        metas = entrada.get("meta") or []
        fuentes_verificadas: list[dict] = []
        for idx, blob in enumerate(entrada["archivos"]):
            meta = metas[idx] if idx < len(metas) else {}
            try:
                raw = storage.read(blob)
            except Exception:
                if manifiesto_activo and cid and user:
                    doc_uuid = uuid.UUID(meta["documento_id"]) if meta.get("documento_id") else cid
                    registrar_alerta_integridad(
                        cid, user.id, "documentos",
                        f"Blob faltante al generar paquete DIP: {blob}",
                        "documento", doc_uuid,
                    )
                    raise err(409, "INTEGRITY_MISMATCH", f"Archivo ausente en almacenamiento: {blob}")
                logger.warning("blob ausente al exportar: %s", blob)
                continue

            if manifiesto_activo:
                calc_sha = hashlib.sha256(raw).hexdigest()
                stored_sha = meta.get("stored_sha256")
                if stored_sha is None:
                    fixity_status = "unverified_legacy"
                    legacy_count += 1
                elif stored_sha == calc_sha:
                    fixity_status = "verified"
                    verified_count += 1
                else:
                    if cid and user:
                        doc_uuid = uuid.UUID(meta["documento_id"]) if meta.get("documento_id") else cid
                        registrar_alerta_integridad(
                            cid, user.id, "documentos",
                            f"Discrepancia SHA-256 en archivo {meta.get('archivo_id')} ({meta.get('filename')})",
                            "documento", doc_uuid,
                        )
                    raise err(
                        409,
                        "INTEGRITY_MISMATCH",
                        f"El archivo '{meta.get('filename') or blob}' falló verificación SHA-256",
                    )
                fuentes_verificadas.append({
                    "archivo_id": meta.get("archivo_id"),
                    "documento_id": meta.get("documento_id"),
                    "titulo": meta.get("titulo"),
                    "filename": meta.get("filename"),
                    "stored_sha256": stored_sha,
                    "calculated_sha256": calc_sha,
                    "size_bytes": len(raw),
                    "fixity_status": fixity_status,
                    "estado": meta.get("estado"),
                    "vence": meta.get("vence"),
                    "estado_plataforma": meta.get("estado_plataforma"),
                    "uploaded_by": meta.get("uploaded_by"),
                    "created_at": meta.get("created_at"),
                    "ia_review_id": meta.get("ia_review_id"),
                })
            datos.append(raw)

        if not datos:
            continue

        if entrada["unir"]:
            pdf = _unir_pdfs(datos)
            if pdf is not None:
                payload_items.append((entrada["ruta"], pdf))
                if manifiesto_activo:
                    entry_sha = hashlib.sha256(pdf).hexdigest()
                    sums.append((entry_sha, entrada["ruta"]))
                    entries_manifest.append({
                        "zip_path": entrada["ruta"],
                        "zip_entry_sha256": entry_sha,
                        "size_bytes": len(pdf),
                        "merged_pdf": len(datos) > 1,
                        "source_files": fuentes_verificadas,
                    })
                continue
            base = entrada["ruta"][:-4] if entrada["ruta"].endswith(".pdf") else entrada["ruta"]
            for i, d in enumerate(datos, start=1):
                ruta_parte = f"{base}-{i}.pdf"
                payload_items.append((ruta_parte, d))
                if manifiesto_activo:
                    entry_sha = hashlib.sha256(d).hexdigest()
                    sums.append((entry_sha, ruta_parte))
                    src = fuentes_verificadas[i - 1:i]
                    entries_manifest.append({
                        "zip_path": ruta_parte,
                        "zip_entry_sha256": entry_sha,
                        "size_bytes": len(d),
                        "merged_pdf": False,
                        "source_files": src,
                    })
            continue

        payload_items.append((entrada["ruta"], datos[0]))
        if manifiesto_activo:
            entry_sha = hashlib.sha256(datos[0]).hexdigest()
            sums.append((entry_sha, entrada["ruta"]))
            entries_manifest.append({
                "zip_path": entrada["ruta"],
                "zip_entry_sha256": entry_sha,
                "size_bytes": len(datos[0]),
                "merged_pdf": False,
                "source_files": fuentes_verificadas,
            })

    manifest_obj = None
    if manifiesto_activo:
        manifest_obj = {
            "schema_version": "1.0",
            "package_type": "DIP_ACREDITACION",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "generated_by": str(user.id) if user else None,
            "company_id": str(cid) if cid else None,
            "contrato_id": str(contrato.id) if contrato else None,
            "plataforma": plataforma,
            "summary": {
                "total_zip_entries": len(entries_manifest),
                "verified_source_files": verified_count,
                "unverified_legacy_files": legacy_count,
            },
            "entries": entries_manifest,
        }
        firmar_manifiesto_obj(manifest_obj)

    if formato == "bagit":
        assert manifest_obj is not None
        ext_id = f"contrato:{contrato.id}" if contrato else f"company:{cid}"
        return empaquetar_bagit_zip(payload_items, manifest_obj, ext_id)

    buf = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ruta_zip, contenido_zip in payload_items:
            z.writestr(ruta_zip, contenido_zip)
        if manifest_obj is not None:
            manifest_bytes = json.dumps(manifest_obj, indent=2, ensure_ascii=False).encode("utf-8")
            z.writestr("MANIFEST.json", manifest_bytes)
            sums.append((hashlib.sha256(manifest_bytes).hexdigest(), "MANIFEST.json"))
            z.writestr("SHA256SUMS.txt", generar_sha256sums(sums))

    buf.seek(0)
    return buf


def _stream(buf: tempfile.SpooledTemporaryFile):
    try:
        while True:
            chunk = buf.read(1024 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        buf.close()


# ------------------------------------------------------------------ endpoints
@router.get("/plataformas")
def plataformas_exportar(contrato_id: uuid.UUID | None = Query(None),
                         db: Session = Depends(get_db),
                         cid: uuid.UUID = Depends(get_company_id),
                         user: User = Depends(get_current_user)):
    """Plataformas disponibles para exportar: efectivas del contrato o lista por defecto."""
    if contrato_id:
        c = _contrato(db, cid, contrato_id, user)
        if c:
            from .plataformas import plataformas_efectivas
            efectivas = plataformas_efectivas(db, cid, c)
            if efectivas:
                return {"items": [e["nombre"] for e in efectivas if e.get("nombre")]}
    return {"items": list(PLATAFORMAS)}


@router.get("/arbol")
def arbol(contrato_id: uuid.UUID | None = Query(None),
          plataforma: str = Query("SIGA"),
          incluir: str | None = Query(None),
          estructura: str | None = Query(None),
          solo_vigentes: bool = Query(True),
          incluir_manifiesto: bool = Query(False),
          db: Session = Depends(get_db),
          cid: uuid.UUID = Depends(get_company_id),
          user: User = Depends(get_current_user)):
    """Árbol y contadores de la exportación, sin leer los archivos."""
    contrato = _contrato(db, cid, contrato_id, user)
    secciones = _parse_incluir(incluir)
    reservados = {"MANIFEST.json", "SHA256SUMS.txt"} if incluir_manifiesto else None
    plan, excluidos = _plan(db, cid, contrato, secciones,
                            _parse_estructura(estructura), solo_vigentes, user,
                            reservar=reservados)
    rutas = [e["ruta"] for e in plan]
    if incluir_manifiesto and plan:
        rutas.extend(["MANIFEST.json", "SHA256SUMS.txt"])
    return {
        "nombre_zip": _nombre_zip(contrato, plataforma),
        "plataforma": plataforma,
        "total_archivos": len(rutas),
        "total_carpetas": len(_carpetas(rutas)),
        "secciones": [{"clave": k, "titulo": SECCIONES[k],
                       "archivos": sum(1 for e in plan if e["seccion"] == k)}
                      for k in secciones],
        "rutas": rutas[:300],
        "truncado": len(rutas) > 300,
        "excluidos": excluidos,
    }


@router.get("/zip")
def zip_documentos(contrato_id: uuid.UUID | None = Query(None),
                   plataforma: str = Query("SIGA"),
                   incluir: str | None = Query(None),
                   estructura: str | None = Query(None),
                   solo_vigentes: bool = Query(True),
                   incluir_manifiesto: bool = Query(False),
                   formato: Literal["dip", "bagit"] = Query("dip"),
                   db: Session = Depends(get_db),
                   cid: uuid.UUID = Depends(get_company_id),
                   user: User = Depends(get_current_user)):
    """Descarga el ZIP con las secciones, carpetas y PDFs pedidos."""
    contrato = _contrato(db, cid, contrato_id, user)
    secciones = _parse_incluir(incluir)
    manifiesto_ef = incluir_manifiesto or formato == "bagit"
    reservados = {"MANIFEST.json", "SHA256SUMS.txt"} if manifiesto_ef else None
    plan, _ = _plan(db, cid, contrato, secciones,
                    _parse_estructura(estructura), solo_vigentes, user,
                    reservar=reservados)
    if not plan:
        raise err(404, "SIN_DOCUMENTOS",
                  "No hay documentos con archivos para los filtros elegidos")
    nombre = _nombre_zip(contrato, plataforma)
    buf = _escribir_zip(
        plan,
        incluir_manifiesto=manifiesto_ef,
        formato=formato,
        cid=cid,
        user=user,
        contrato=contrato,
        plataforma=plataforma,
    )
    actividad.log(
        db,
        cid,
        "visualizacion",
        "exportar",
        f"Exportación ZIP '{nombre}'",
        user_id=user.id,
        entidad_tipo="contrato",
        entidad_id=contrato.id if contrato else None,
        plataforma=plataforma,
        metadata={
            "secciones": secciones,
            "incluye_medicos": user.role in ROLES_SALUD_AUTORIZADOS,
            "incluir_manifiesto": manifiesto_ef,
            "formato": formato,
        },
    )
    db.commit()
    return StreamingResponse(
        _stream(buf), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )
