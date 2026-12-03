"""Servicio de sincronización de trabajadores con BUK RR.HH. y fallback manual resiliente.

Reglas de diseño:
- Credenciales exclusivamente en bóveda (`SecretWriter`), nunca en variables de
  entorno ni en PostgreSQL ni en logs.
- Tráfico HTTP ejecutado fuera de transacciones abiertas de PostgreSQL para no
  retener conexiones ni locks.
- En modo real, solo importa trabajadores activos (proyección mínima de 4 campos)
  y nunca muta `PeriodoDocumento` ni inventa URLs falsas.
- Respeta supresión ARCO+ (Ley 21.719): ningún trabajador anonimizado vuelve a
  crearse ni se modifica en importaciones posteriores.
- Talana (no simulado) responde siempre `manual_fallback`.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import Text, cast, select
from sqlalchemy.orm import Session

from ...config import settings
from ...deps import err
from ...models import (
    Actividad,
    Alerta,
    AuditoriaDocumento,
    Contrato,
    Integracion,
    PeriodoDocumento,
    PeriodoDocumentoVersion,
    PeriodoLaboral,
    Sujeto,
    User,
)
from ...observabilidad import redactar_pii
from ...security import hmac_rut_suprimido, normalizar_rut
from . import actividad, checklist
from .buk_client import (
    BukApiError,
    BukClient,
    BukEmpleado,
    BukSsrfError,
    extraer_subdominio_buk,
    get_buk_transport_factory,
    normalizar_rut_clave,
)
from .crypto import CredencialError
from .integraciones import get_secret_writer

logger = logging.getLogger("acredittia.buk_sync")

DOCUMENTOS_BUK_COMPATIBLES = (
    "liquidaciones de sueldo",
    "libro de remuneraciones electrónico",
    "libro de remuneraciones",
    "contratos y anexos del período",
    "certificado de vacaciones",
    "finiquitos del período",
)


def ruts_suprimidos_empresa(db: Session, company_id: uuid.UUID) -> set[str]:
    """Devuelve los HMAC de RUTs anonimizados bajo Ley 21.719 para la empresa."""
    filas = db.scalars(
        select(Actividad.meta["rut_hmac"].astext).where(
            Actividad.company_id == company_id,
            Actividad.modulo == "arco",
            Actividad.meta["derecho"].astext == "anonimizar",
            Actividad.meta["rut_hmac"].astext.is_not(None),
        )
    ).all()
    return {h for h in filas if h}


def importar_trabajadores_buk_en_db(
    db: Session,
    company_id: uuid.UUID,
    empleados: list[BukEmpleado],
    *,
    contrato_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    marcar_bajas: bool = True,
    proveedor: Literal["buk", "talana"] = "buk",
) -> dict:
    """Importa trabajadores activos desde Buk en la sesión actual sin hacer `commit()`.

    - Solo usa `db.flush()`.
    - Nunca escribe `AuditoriaDocumento` (registra resumen en `Actividad` con `user_id` nullable).
    - Omite trabajadores cuyo RUT figure suprimido vía ARCO+ (Ley 21.719).
    - Nunca modifica filas con `anonimizado_at is not None`.
    """
    ahora = datetime.now(timezone.utc)
    suprimidos = ruts_suprimidos_empresa(db, company_id)

    contrato: Contrato | None = None
    if contrato_id is not None:
        c = db.get(Contrato, contrato_id)
        if c is None or c.company_id != company_id:
            raise ValueError("contrato_id inválido o fuera de la empresa")
        contrato = c

    q = select(Sujeto).where(
        Sujeto.company_id == company_id,
        Sujeto.tipo == "trabajador",
    )
    if contrato_id is not None:
        q = q.where(Sujeto.contrato_id == contrato_id)
    existentes = list(db.scalars(q).all())

    # Agrupar solo filas no anonimizadas por clave de RUT compacta.
    por_rut_clave: dict[str, list[Sujeto]] = {}
    for s in existentes:
        if s.anonimizado_at is not None:
            continue
        clave = normalizar_rut_clave(s.rut)
        if clave:
            por_rut_clave.setdefault(clave, []).append(s)

    creados = 0
    actualizados = 0
    reactivados = 0
    bajas = 0
    omitidos_suprimidos = 0
    omitidos_invalidos = 0
    ruts_buk_vistos: set[str] = set()

    for emp in empleados:
        rut_canon = normalizar_rut(emp.rut)
        rut_clave = normalizar_rut_clave(rut_canon)
        nombre = (emp.nombre or "").strip()
        if not rut_canon or not rut_clave or not nombre:
            omitidos_invalidos += 1
            continue

        if rut_clave in ruts_buk_vistos:
            continue
        ruts_buk_vistos.add(rut_clave)

        rut_hash = hmac_rut_suprimido(company_id, rut_canon)
        if rut_hash and rut_hash in suprimidos:
            omitidos_suprimidos += 1
            continue

        cargo_txt = (emp.cargo or "").strip() or None
        coincidencias = [
            s for s in por_rut_clave.get(rut_clave, [])
            if s.anonimizado_at is None
        ]

        if coincidencias:
            # Agrupar por contrato_id para no reactivar una baja si ya existe
            # una fila activa en el mismo contrato (índice ux_sujetos_rut_activo).
            por_ct: dict[uuid.UUID | None, list[Sujeto]] = {}
            for s in coincidencias:
                por_ct.setdefault(s.contrato_id, []).append(s)

            for grupo in por_ct.values():
                activos = [s for s in grupo if s.estado != "baja"]
                objetivos = activos if activos else [grupo[0]]
                for obj in objetivos:
                    obj.nombre = nombre
                    if cargo_txt is not None:
                        obj.cargo = cargo_txt
                    if obj.estado == "baja":
                        obj.estado = "proc"
                        reactivados += 1
                    obj.updated_at = ahora
                    actualizados += 1
        else:
            nuevo = Sujeto(
                company_id=company_id,
                contrato_id=contrato_id,
                tipo="trabajador",
                nombre=nombre,
                rut=rut_canon,
                cargo=cargo_txt,
                estado="proc",
            )
            db.add(nuevo)
            db.flush()
            if contrato_id is not None:
                checklist.instanciar_docs(
                    db,
                    company_id,
                    "personal",
                    sujeto_id=nuevo.id,
                    faena_id=contrato.faena_id if contrato else None,
                    cargo_id=nuevo.cargo_id,
                    contrato_plantilla_id=contrato_id,
                )
            por_rut_clave.setdefault(rut_clave, []).append(nuevo)
            creados += 1

    if marcar_bajas and ruts_buk_vistos:
        for s in existentes:
            if s.anonimizado_at is not None or s.estado == "baja":
                continue
            clave = normalizar_rut_clave(s.rut)
            if not clave:
                continue
            if clave not in ruts_buk_vistos:
                s.estado = "baja"
                s.updated_at = ahora
                bajas += 1
    elif marcar_bajas and not ruts_buk_vistos:
        logger.warning(
            "Importación BUK sin trabajadores activos válidos (company=%s, contrato=%s); "
            "se omiten bajas automáticas para prevenir desactivación masiva",
            company_id,
            contrato_id,
        )

    db.flush()

    etiqueta_prov = "Talana RR.HH." if proveedor == "talana" else "BUK RR.HH."
    actividad.log(
        db,
        company_id,
        "actualizacion",
        "integraciones",
        (
            f"Importación {etiqueta_prov}: {creados} creados, {actualizados} actualizados, "
            f"{bajas} bajas, {omitidos_suprimidos} omitidos ARCO+"
        ),
        user_id=user_id,
        entidad_tipo="contrato" if contrato_id else None,
        entidad_id=contrato_id,
        plataforma=proveedor,
        metadata={
            "origen": proveedor,
            "creados": creados,
            "actualizados": actualizados,
            "reactivados": reactivados,
            "bajas": bajas,
            "omitidos_suprimidos": omitidos_suprimidos,
            "omitidos_invalidos": omitidos_invalidos,
            "procesados": creados + actualizados,
        },
    )

    return {
        "creados": creados,
        "actualizados": actualizados,
        "reactivados": reactivados,
        "bajas": bajas,
        "omitidos_suprimidos": omitidos_suprimidos,
        "omitidos_invalidos": omitidos_invalidos,
        "total_sincronizados": creados + actualizados,
    }


def _respuesta_fallback(proveedor: str, *, ok: bool = True, mensaje: str | None = None, logs: list[str] | None = None) -> dict:
    prov_nombre = "Talana" if proveedor == "talana" else "Buk"
    return {
        "ok": ok,
        "proveedor": proveedor,
        "modo": "manual_fallback",
        "mensaje": mensaje or (
            f"No hay credenciales activas de {prov_nombre} configuradas. "
            "Modo de fallback manual activo al 100%."
        ),
        "trabajadores_sincronizados": 0,
        "documentos_sincronizados": 0,
        "logs": logs or [
            f"Iniciando intento de sincronización con {prov_nombre} API...",
            f"No hay integración activa de {prov_nombre} configurada en bóveda.",
            "Activando modo de contingencia: Fallback manual 100% garantizado (Sección 8).",
            "La carga manual por requisito y la nómina local se mantienen operativas sin bloqueos.",
        ],
    }


def _simular_sync_dev(
    db: Session,
    contrato: Contrato,
    periodo: PeriodoLaboral,
    user: User,
    proveedor: Literal["buk", "talana"],
) -> dict:
    """Simulación exclusiva para desarrollo/pruebas (bloqueada en producción)."""
    prov_nombre = "Talana" if proveedor == "talana" else "Buk"
    ahora = datetime.now(timezone.utc)

    sujetos = db.execute(
        select(Sujeto).where(
            Sujeto.contrato_id == contrato.id,
            Sujeto.tipo == "trabajador",
            Sujeto.estado != "baja",
        )
    ).scalars().all()

    if periodo.estado != "cerrado":
        periodo.nomina_snapshot = [
            {
                "id": str(s.id),
                "nombre": s.nombre,
                "rut": s.rut,
                "cargo": s.cargo or "Trabajador",
                "estado": "vigente",
            }
            for s in sujetos
        ]

    docs_importados = 0
    if proveedor == "buk":
        docs_periodo = db.execute(
            select(PeriodoDocumento).where(PeriodoDocumento.periodo_id == periodo.id)
        ).scalars().all()
        for doc in docs_periodo:
            nombre_doc = (doc.nombre or "").lower().strip()
            es_compatible = any(pat in nombre_doc for pat in DOCUMENTOS_BUK_COMPATIBLES)
            if es_compatible and doc.estado in ("pendiente", "cargado"):
                doc.archivo_url = f"simulado://buk/export_{doc.id}.pdf"
                doc.estado = "en_revision"
                doc.fecha_carga = ahora
                doc.cargado_por = user.id
                doc.updated_at = ahora

                db.add(PeriodoDocumentoVersion(
                    periodo_documento_id=doc.id,
                    version=1,
                    archivo_url=doc.archivo_url,
                    archivo_nombre=f"{prov_nombre}_Sync_{doc.nombre or 'Doc'}.pdf",
                    subido_por=user.id,
                    estado="en_revision",
                    abierto_por_adc=False,
                ))
                db.add(AuditoriaDocumento(
                    periodo_documento_id=doc.id,
                    auditor_id=user.id,
                    accion="cargar",
                    observacion=f"Documento importado en simulación de {prov_nombre} en estado 'en_revision'",
                    version=1,
                ))
                docs_importados += 1

    from ...routers.platform.periodos_laborales import calcular_kpis_periodo
    calcular_kpis_periodo(db, periodo)
    db.commit()

    return {
        "ok": True,
        "proveedor": proveedor,
        "modo": f"{proveedor}_api",
        "mensaje": f"Sincronización simulada con {prov_nombre} exitosa: {len(sujetos)} trabajadores y {docs_importados} documentos importados.",
        "fecha_sincronizacion": ahora.isoformat(),
        "trabajadores_sincronizados": len(sujetos),
        "documentos_sincronizados": docs_importados,
        "documentos_importados": docs_importados,
        "logs": [
            f"Simulación de {prov_nombre} ejecutada en entorno no productivo.",
            f"Nómina de contrato validada: {len(sujetos)} trabajadores sincronizados.",
            f"Documentos laborales simulados: {docs_importados} en estado 'en_revision'.",
        ],
    }


def sincronizar_buk_periodo(
    db: Session,
    contrato: Contrato,
    periodo: PeriodoLaboral,
    user: User,
    simular_exito: bool = False,
    proveedor: Literal["buk", "talana"] = "buk",
    transport=None,
) -> dict:
    """Ejecuta la sincronización de nómina de trabajadores desde Buk (o fallback manual)."""
    if simular_exito and settings.app_env not in ("development", "test"):
        raise err(
            403,
            "SIMULACION_NO_PERMITIDA",
            "La simulación no está permitida en este entorno",
        )

    if proveedor == "talana":
        if simular_exito:
            return _simular_sync_dev(db, contrato, periodo, user, "talana")
        return _sincronizar_talana_periodo(db, contrato, periodo, user, transport=transport)

    if simular_exito:
        return _simular_sync_dev(db, contrato, periodo, user, "buk")

    # Flujo real BUK: leer integración activa y secreto desde bóveda (sin os.getenv).
    cid = contrato.company_id
    contrato_id = contrato.id
    periodo_id = periodo.id
    user_id = user.id

    int_obj = db.execute(
        select(Integracion).where(
            Integracion.company_id == cid,
            cast(Integracion.tipo, Text) == "buk",
            Integracion.estado == "activa",
        )
    ).scalars().first()

    if int_obj is None or not int_obj.credenciales_ref:
        logger.info("Buk no configurado para empresa %s; activando fallback manual", cid)
        return _respuesta_fallback("buk", ok=True)

    integ_id = int_obj.id
    cred_ref = int_obj.credenciales_ref

    try:
        subdominio = extraer_subdominio_buk(int_obj.config)
    except BukSsrfError:
        logger.warning("Configuración de subdominio Buk rechazada para empresa %s", cid)
        return _respuesta_fallback(
            "buk",
            ok=False,
            mensaje="Configuración de subdominio Buk bloqueada por política anti-SSRF. Modo de fallback manual disponible.",
            logs=[
                "Configuración de subdominio Buk rechazada por política anti-SSRF.",
                "Fallback manual activo sin bloquear el período.",
            ],
        )

    if not subdominio:
        logger.info("Integración Buk sin subdominio para empresa %s; fallback manual", cid)
        return _respuesta_fallback("buk", ok=True)

    # Cerrar transacción antes de ejecutar I/O externo (bóveda y API HTTP).
    db.rollback()

    from .integraciones import ref_de_integracion

    try:
        if cred_ref != ref_de_integracion(cid, "buk"):
            raise CredencialError("Referencia de secreto no corresponde a la empresa")
        secreto = get_secret_writer().read(
            cred_ref,
            expected_cid=cid,
            expected_tipo="buk",
        )
    except CredencialError:
        logger.warning("Error leyendo secreto Buk en bóveda para empresa %s", cid)
        return _respuesta_fallback(
            "buk",
            ok=False,
            mensaje="No se pudo leer la credencial de Buk desde la bóveda. Modo de fallback manual disponible.",
            logs=[
                "Error al consultar credencial de Buk en la bóveda.",
                "Fallback manual activo sin bloquear el período.",
            ],
        )

    api_key = (
        (secreto or {}).get("api_key") or (secreto or {}).get("auth_token")
        if isinstance(secreto, dict)
        else None
    )
    if isinstance(secreto, dict):
        secreto.clear()
    if not isinstance(api_key, str) or not api_key.strip():
        logger.info("Secreto Buk ausente en bóveda para empresa %s; fallback manual", cid)
        return _respuesta_fallback("buk", ok=True)

    factory = get_buk_transport_factory()
    effective_transport = transport if transport is not None else (factory() if factory else None)

    try:
        client = BukClient(subdominio, api_key.strip(), transport=effective_transport)
        empleados = client.listar_empleados_activos()
    except BukApiError as exc:
        if exc.status in (401, 403):
            ahora = datetime.now(timezone.utc)
            integ_err = db.get(Integracion, integ_id)
            if integ_err is not None and integ_err.company_id == cid:
                integ_err.estado = "con_error"
                integ_err.updated_at = ahora
            abierta = db.scalar(
                select(Alerta.id)
                .where(
                    Alerta.company_id == cid,
                    Alerta.plataforma == "buk",
                    Alerta.resuelta_at.is_(None),
                    Alerta.titulo.like("CREDENCIAL_EXPIRADA%"),
                )
                .limit(1)
            )
            if abierta is None:
                db.add(Alerta(
                    company_id=cid,
                    severidad="alta",
                    estado="nueva",
                    origen="integracion",
                    titulo="CREDENCIAL_EXPIRADA: credencial de BUK RR.HH. rechazada",
                    descripcion=redactar_pii(
                        f"BUK RR.HH. rechazó la credencial configurada (HTTP {exc.status}). "
                        "Rota la clave en Integraciones para reanudar la sincronización."
                    ),
                    plataforma="buk",
                ))
            actividad.log(
                db,
                cid,
                "actualizacion",
                "integraciones",
                redactar_pii(
                    f"CREDENCIAL_EXPIRADA: BUK RR.HH. rechazó la credencial (HTTP {exc.status})"
                ),
                user_id=user_id,
                entidad_tipo="integracion",
                entidad_id=integ_id,
                plataforma="buk",
            )
            db.commit()
            return {
                "ok": False,
                "proveedor": "buk",
                "modo": "error_credencial",
                "error_code": "CREDENCIAL_EXPIRADA",
                "mensaje": (
                    "CREDENCIAL_EXPIRADA: BUK RR.HH. rechazó la credencial. "
                    "Rota la clave en Integraciones."
                ),
                "trabajadores_sincronizados": 0,
                "documentos_sincronizados": 0,
                "logs": [
                    f"BUK RR.HH. rechazó la autenticación (HTTP {exc.status}).",
                    "Integración marcada como 'con_error' y alerta CREDENCIAL_EXPIRADA emitida.",
                ],
            }

        logger.warning("Sincronización Buk falló con HTTP %s para empresa %s", exc.status, cid)
        return _respuesta_fallback(
            "buk",
            ok=False,
            mensaje=f"Error temporal consultando Buk (HTTP {exc.status}). Carga manual disponible sin bloqueos.",
            logs=[
                f"Error consultando API de Buk (HTTP {exc.status}).",
                "Fallback manual activo sin bloquear el período.",
            ],
        )
    except (BukSsrfError, ValueError):
        logger.warning("Solicitud o credencial Buk rechazada para empresa %s", cid)
        return _respuesta_fallback(
            "buk",
            ok=False,
            mensaje="Solicitud a Buk bloqueada por política de seguridad o credencial inválida. Carga manual disponible.",
            logs=[
                "Solicitud a Buk bloqueada por política de seguridad o credencial inválida.",
                "Fallback manual activo sin bloquear el período.",
            ],
        )

    # Transacción corta de escritura post-HTTP (nunca muta PeriodoDocumento).
    ahora = datetime.now(timezone.utc)
    resumen = importar_trabajadores_buk_en_db(
        db,
        cid,
        empleados,
        contrato_id=contrato_id,
        user_id=user_id,
        marcar_bajas=not client.paginacion_incompleta,
    )

    periodo_db = db.get(PeriodoLaboral, periodo_id)
    if periodo_db is not None and periodo_db.estado != "cerrado":
        sujetos_activos = list(db.scalars(
            select(Sujeto).where(
                Sujeto.company_id == cid,
                Sujeto.contrato_id == contrato_id,
                Sujeto.tipo == "trabajador",
                Sujeto.estado != "baja",
            ).order_by(Sujeto.nombre.asc())
        ).all())
        periodo_db.nomina_snapshot = [
            {
                "id": str(s.id),
                "nombre": s.nombre,
                "rut": s.rut,
                "cargo": s.cargo or "Trabajador",
                "estado": "vigente",
            }
            for s in sujetos_activos
        ]
        from ...routers.platform.periodos_laborales import calcular_kpis_periodo
        calcular_kpis_periodo(db, periodo_db)

    integ_db = db.get(Integracion, integ_id)
    if integ_db is not None and integ_db.company_id == cid:
        integ_db.ultima_sync_at = ahora
        integ_db.updated_at = ahora

    db.commit()

    total_sync = resumen["total_sincronizados"]
    return {
        "ok": True,
        "proveedor": "buk",
        "modo": "buk_api",
        "mensaje": (
            f"Sincronización con Buk exitosa: {total_sync} trabajador(es) sincronizados "
            f"({resumen['creados']} nuevos, {resumen['actualizados']} actualizados, "
            f"{resumen['bajas']} bajas)."
        ),
        "fecha_sincronizacion": ahora.isoformat(),
        "trabajadores_sincronizados": total_sync,
        "trabajadores_creados": resumen["creados"],
        "trabajadores_actualizados": resumen["actualizados"],
        "trabajadores_bajas": resumen["bajas"],
        "trabajadores_omitidos_arco": resumen["omitidos_suprimidos"],
        "documentos_sincronizados": 0,
        "documentos_importados": 0,
        "logs": [
            "Conexión con Buk API establecida con éxito (canal seguro).",
            (
                f"Nómina sincronizada: {resumen['creados']} creados, "
                f"{resumen['actualizados']} actualizados, {resumen['bajas']} bajas."
            ),
            "Documentos del período conservados sin mutaciones automáticas.",
        ],
    }


def _sincronizar_talana_periodo(
    db: Session,
    contrato: Contrato,
    periodo: PeriodoLaboral,
    user: User,
    *,
    transport=None,
) -> dict:
    """Sincroniza nómina del período laboral desde Talana RR.HH. con fallback manual."""
    from .integraciones import get_secret_writer, ref_de_integracion
    from .talana_client import (
        TalanaApiError,
        TalanaClient,
        TalanaSsrfError,
        get_talana_transport_factory,
        normalizar_endpoint_talana,
    )

    cid = contrato.company_id
    contrato_id = contrato.id
    periodo_id = periodo.id
    fecha_inicio = periodo.fecha_inicio
    fecha_fin = periodo.fecha_fin
    user_id = user.id

    int_obj = db.execute(
        select(Integracion).where(
            Integracion.company_id == cid,
            cast(Integracion.tipo, Text) == "talana",
            Integracion.estado == "activa",
        )
    ).scalars().first()

    if int_obj is None or not int_obj.credenciales_ref:
        logger.info("Talana no configurado para empresa %s; activando fallback manual", cid)
        return _respuesta_fallback("talana", ok=True)

    integ_id = int_obj.id
    cred_ref = int_obj.credenciales_ref
    try:
        endpoint = normalizar_endpoint_talana((int_obj.config or {}).get("endpoint"))
    except TalanaSsrfError:
        return _respuesta_fallback(
            "talana",
            ok=False,
            mensaje="Endpoint de Talana bloqueado por política anti-SSRF. Modo manual disponible.",
        )

    if cred_ref != ref_de_integracion(cid, "talana"):
        return _respuesta_fallback(
            "talana",
            ok=False,
            mensaje="Referencia de credenciales de Talana inválida. Modo manual disponible.",
        )

    db.rollback()
    try:
        secreto = get_secret_writer().read(cred_ref, expected_cid=cid, expected_tipo="talana")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Error leyendo credenciales Talana en bóveda para empresa %s: %s", cid, exc)
        return _respuesta_fallback(
            "talana",
            ok=False,
            mensaje="No fue posible leer las credenciales de Talana en bóveda. Modo manual disponible.",
        )

    api_token = ""
    if isinstance(secreto, dict):
        api_token = str(
            secreto.get("api_token") or secreto.get("api_key") or secreto.get("token") or ""
        ).strip()
        secreto.clear()
    if not api_token:
        return _respuesta_fallback("talana", ok=True)

    tr = transport
    if tr is None:
        factory = get_talana_transport_factory()
        tr = factory() if factory else None

    try:
        client = TalanaClient(api_token, endpoint=endpoint, transport=tr)
        empleados = client.listar_empleados_activos(
            search_since=fecha_inicio,
            search_to=fecha_fin,
        )
    except TalanaApiError as exc:
        if exc.es_credencial or exc.status_code in (401, 403):
            ahora = datetime.now(timezone.utc)
            integ_err = db.get(Integracion, integ_id)
            if integ_err is not None and integ_err.company_id == cid:
                integ_err.estado = "con_error"
                integ_err.updated_at = ahora
            abierta = db.scalar(
                select(Alerta.id)
                .where(
                    Alerta.company_id == cid,
                    Alerta.plataforma == "talana",
                    Alerta.resuelta_at.is_(None),
                    Alerta.titulo.like("CREDENCIAL_EXPIRADA%"),
                )
                .limit(1)
            )
            if abierta is None:
                db.add(Alerta(
                    company_id=cid,
                    severidad="alta",
                    estado="nueva",
                    origen="integracion",
                    titulo="CREDENCIAL_EXPIRADA: credencial de Talana RR.HH. rechazada",
                    descripcion=redactar_pii(
                        f"Talana RR.HH. rechazó el token configurado (HTTP {exc.status_code}). "
                        "Rota el API Token en Integraciones para reanudar la sincronización."
                    ),
                    plataforma="talana",
                ))
            actividad.log(
                db,
                cid,
                "actualizacion",
                "integraciones",
                redactar_pii(
                    f"CREDENCIAL_EXPIRADA: Talana RR.HH. rechazó la credencial (HTTP {exc.status_code})"
                ),
                user_id=user_id,
                entidad_tipo="integracion",
                entidad_id=integ_id,
                plataforma="talana",
            )
            db.commit()
            return {
                "ok": False,
                "proveedor": "talana",
                "modo": "error_credencial",
                "error_code": "CREDENCIAL_EXPIRADA",
                "mensaje": (
                    "CREDENCIAL_EXPIRADA: Talana RR.HH. rechazó la credencial. "
                    "Rota el API Token en Integraciones."
                ),
                "trabajadores_sincronizados": 0,
                "documentos_sincronizados": 0,
                "logs": [
                    f"Talana RR.HH. rechazó la autenticación (HTTP {exc.status_code}).",
                    "Integración marcada como 'con_error' y alerta CREDENCIAL_EXPIRADA emitida.",
                ],
            }
        logger.warning("Fallo consultando Talana API para empresa %s (status=%s)", cid, exc.status_code)
        return _respuesta_fallback(
            "talana",
            ok=False,
            mensaje=f"Error temporal consultando Talana API (HTTP {exc.status_code or 'red'}). Carga manual disponible sin bloqueos.",
        )
    except TalanaSsrfError:
        logger.warning("Solicitud a Talana bloqueada por SSRF para empresa %s", cid)
        return _respuesta_fallback(
            "talana",
            ok=False,
            mensaje="Solicitud a Talana bloqueada por política de seguridad. Carga manual disponible.",
        )

    resumen = importar_trabajadores_buk_en_db(
        db,
        cid,
        empleados,
        contrato_id=contrato_id,
        user_id=user_id,
        marcar_bajas=not client.paginacion_incompleta,
        proveedor="talana",
    )

    ahora = datetime.now(timezone.utc)
    periodo_db = db.get(PeriodoLaboral, periodo_id)
    if periodo_db is not None and periodo_db.estado != "cerrado":
        sujetos_activos = db.execute(
            select(Sujeto).where(
                Sujeto.company_id == cid,
                Sujeto.contrato_id == contrato_id,
                Sujeto.tipo == "trabajador",
                Sujeto.estado != "baja",
                Sujeto.anonimizado_at.is_(None),
            )
        ).scalars().all()
        periodo_db.nomina_snapshot = [
            {
                "id": str(s.id),
                "nombre": s.nombre,
                "rut": s.rut,
                "cargo": s.cargo or "Trabajador",
                "estado": "vigente",
            }
            for s in sujetos_activos
        ]
        from ...routers.platform.periodos_laborales import calcular_kpis_periodo
        calcular_kpis_periodo(db, periodo_db)

    integ_db = db.get(Integracion, integ_id)
    if integ_db is not None and integ_db.company_id == cid:
        integ_db.ultima_sync_at = ahora
        integ_db.updated_at = ahora

    db.commit()

    total_sync = resumen["total_sincronizados"]
    return {
        "ok": True,
        "proveedor": "talana",
        "modo": "talana_api",
        "mensaje": (
            f"Sincronización con Talana exitosa: {total_sync} trabajador(es) sincronizados "
            f"({resumen['creados']} nuevos, {resumen['actualizados']} actualizados, "
            f"{resumen['bajas']} bajas)."
        ),
        "fecha_sincronizacion": ahora.isoformat(),
        "trabajadores_sincronizados": total_sync,
        "trabajadores_creados": resumen["creados"],
        "trabajadores_actualizados": resumen["actualizados"],
        "trabajadores_bajas": resumen["bajas"],
        "trabajadores_omitidos_arco": resumen["omitidos_suprimidos"],
        "documentos_sincronizados": 0,
        "documentos_importados": 0,
        "logs": [
            "Conexión con Talana API establecida con éxito (canal seguro).",
            (
                f"Nómina sincronizada: {resumen['creados']} creados, "
                f"{resumen['actualizados']} actualizados, {resumen['bajas']} bajas."
            ),
            "Documentos del período conservados sin mutaciones automáticas.",
        ],
    }
