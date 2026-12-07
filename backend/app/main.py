"""Arranque de la API.

El esquema NO se aplica aquí: lo hace el job de migración (`python -m migrate.run`)
bajo `pg_advisory_lock`, de modo que varias réplicas de Container Apps arrancando
a la vez no compitan por el DDL. La API solo verifica la versión y falla rápido
si no coincide, para que un despliegue con esquema desfasado se detecte en el
health check y no a mitad de un request.

El cron tampoco vive aquí cuando hay Celery: `celery beat` lo ejecuta. Con
`QUEUE_BACKEND=inproc` (desarrollo) se mantiene APScheduler dentro del proceso.
"""
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy import select, text
from starlette.concurrency import run_in_threadpool

from .config import settings
from .database import (SessionLocal, apply_schema, assert_schema_version,
                       auth_session, engine, reset_ctx, schema_version, set_ctx, wait_for_db)
from .deps import oauth2, require_admin
from .models import User
from .observabilidad import (
    configurar_logging_observabilidad,
    emit_otlp_span,
    prometheus_metrics,
    record_http_request,
    reset_trace_context,
    set_trace_context,
    snapshot_metrics,
)
from .security import decode_access_token
from .routers.platform import (actividad, admin, alertas, auth, blobs, calendario, cargos,
                               company, contrato_requisitos, contratos, dashboard,
                               documentos, exportar, faenas, ia, integraciones, licencia_interna,
                               notificaciones, periodos_laborales, personas, plataformas, reportes,
                               requisitos, sujetos, suscripcion, emails, webhooks)
# Importar los módulos de tareas registra las entradas de TAREAS que usa la cola.
from .services.platform import integraciones as _svc_integraciones  # noqa: F401
from .services.platform import tasks as _svc_tasks  # noqa: F401
from .services.platform import email as _svc_email  # noqa: F401
from .services.platform import whatsapp as _svc_whatsapp  # noqa: F401
from .services.platform.vencimientos import recalcular_documentos, alertar_vencimiento_contratos

log = logging.getLogger("acredittia")
configurar_logging_observabilidad()


def _job_vencimientos() -> None:
    """Cron de desarrollo. En producción lo dispara celery beat."""
    from .database import worker_session
    with worker_session(is_admin=True) as db:
        recalcular_documentos(db)
        alertar_vencimiento_contratos(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    wait_for_db()

    if settings.db_apply_schema_on_start:
        # Solo desarrollo y tests. En Azure lo hace el Container Apps Job.
        v = apply_schema()
        log.info("Esquema aplicado, versión %s", v)
        from . import seeds
        with SessionLocal() as db:
            set_ctx(is_admin=True)          # las semillas tocan catálogos globales
            try:
                seeds.run_catalogos(db)
                if settings.seed_demo_enabled and settings.app_env != "production":
                    seeds.run_demo(db)
                recalcular_documentos(db)
                alertar_vencimiento_contratos(db)
            finally:
                reset_ctx()
    assert_schema_version(settings.schema_version_esperada)

    scheduler = None
    if settings.queue_backend != "celery":
        from apscheduler.schedulers.background import BackgroundScheduler
        scheduler = BackgroundScheduler(timezone="America/Santiago")
        scheduler.add_job(_job_vencimientos, "cron", hour=0, minute=30)
        scheduler.start()
        log.info("Cron en proceso activo (QUEUE_BACKEND=%s)", settings.queue_backend)

    yield

    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="Acredittia API",
    version="1.1.0",
    lifespan=lifespan,
    docs_url=None if settings.app_env == "production" else "/docs",
    redoc_url=None if settings.app_env == "production" else "/redoc",
    openapi_url=None if settings.app_env == "production" else "/openapi.json",
)

def _error_interno() -> JSONResponse:
    log.exception("Error interno al procesar la solicitud")
    return JSONResponse(
        status_code=500,
        content={"error": {
            "code": "INTERNAL_ERROR",
            "message": "Error interno del servidor",
        }},
    )


async def observabilidad_y_trazas(request: Request, call_next):
    """Propaga W3C traceparent / X-Request-ID, mide RED y emite spans OTLP."""
    _tid, _sid, tp, rid = set_trace_context(
        request.headers.get("traceparent"),
        request.headers.get("x-request-id"),
    )
    t0 = time.perf_counter()
    start_ns = time.time_ns()
    status_code = 500
    try:
        try:
            resp = await call_next(request)
        except Exception:
            resp = _error_interno()
        status_code = resp.status_code
        resp.headers.setdefault("traceparent", tp)
        resp.headers.setdefault("X-Request-ID", rid)
        return resp
    finally:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        route = request.scope.get("route")
        route_tpl = getattr(route, "path", None) or "__unmatched__"
        record_http_request(request.method, route_tpl, status_code, elapsed_ms)
        emit_otlp_span(
            f"{request.method} {route_tpl}",
            start_ns,
            time.time_ns(),
            attributes={
                "http.method": request.method,
                "http.route": route_tpl,
                "http.status_code": status_code,
            },
            status_code=2 if status_code >= 500 else 1,
        )
        reset_trace_context()


async def cabeceras_seguridad_http(request: Request, call_next):
    """Cabeceras defensivas OWASP ASVS V14.4 en todas las respuestas."""
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if settings.app_env == "production":
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    return resp


async def limpiar_contexto(request: Request, call_next):
    """Cada request empieza sin tenant.

    Es la red de seguridad del aislamiento: si un endpoint consultara la base
    sin pasar por la dependencia de autenticación, RLS no encontraría
    `app.company_id` y devolvería vacío en lugar de datos de otra empresa.
    """
    reset_ctx()
    try:
        return await call_next(request)
    finally:
        reset_ctx()


_METODOS_LECTURA = {"GET", "HEAD", "OPTIONS"}
_MUTACIONES = {"POST", "PUT", "PATCH", "DELETE"}
_EXENTOS_SUSCRIPCION = {"auth", "suscripcion", "webhooks", "contacto", "health"}


def _ruta_rrhh_permitida(metodo: str, ruta: str, seccion: str) -> bool:
    if seccion in {"auth", "certificacion-laboral", "periodos", "blobs"}:
        return True
    if re.fullmatch(r"/contratos/[^/]+/periodos(?:/.*)?", ruta):
        return True
    if metodo == "POST":
        return ruta == "/ia/validar-documento"
    if metodo != "GET":
        return False
    if ruta in {"/exportar/zip", "/ia/pautas"}:
        return True
    return bool(re.fullmatch(
        r"/(?:contratos/[^/]+/requisitos-laborales"
        r"|personal/[^/]+/portabilidad"
        r"|documentos/[^/]+/archivos/[^/]+/download-url)",
        ruta,
    ))


def _denegacion_politica(
    usuario_id: uuid.UUID, metodo: str, ruta: str, seccion: str,
) -> tuple[str, str] | None:
    with auth_session() as db:
        usuario = db.execute(
            select(User.role, User.company_id).where(
                User.id == usuario_id, User.activo.is_(True), User.status == "approved",
            )
        ).one_or_none()
        if usuario is None or usuario.role == "admin":
            return None
        if usuario.role == "visor" and metodo not in _METODOS_LECTURA:
            return "SOLO_LECTURA", "El rol visor es de solo lectura"
        if usuario.role == "rrhh" and not _ruta_rrhh_permitida(metodo, ruta, seccion):
            return "ROL_INSUFICIENTE", "Tu rol no accede a este recurso"
        if metodo in _MUTACIONES and seccion not in _EXENTOS_SUSCRIPCION and usuario.company_id:
            actual = suscripcion.suscripcion_de(db, usuario.company_id)
            if actual is not None and suscripcion.acceso_de(actual) == "solo_lectura":
                return "SUSCRIPCION_SOLO_LECTURA", "La suscripción permite solo lectura"
    return None


@app.middleware("http")
async def politica_de_acceso(request: Request, call_next):
    path = request.scope["path"]
    if not path.startswith(API + "/"):
        return await call_next(request)
    ruta = path[len(API):].rstrip("/")
    seccion = ruta.split("/", 2)[1] if ruta else ""
    if seccion == "auth":
        return await call_next(request)

    token = await oauth2(request) or request.cookies.get("acredittia_access")
    if token:
        try:
            usuario_id = uuid.UUID(decode_access_token(token)["sub"])
        except Exception:
            pass  # La dependencia de la ruta resuelve los tokens inválidos.
        else:
            rechazo = await run_in_threadpool(
                _denegacion_politica, usuario_id, request.method, ruta, seccion,
            )
            if rechazo:
                codigo, mensaje = rechazo
                return JSONResponse(
                    status_code=403, content={"error": {"code": codigo, "message": mensaje}},
                )
    return await call_next(request)


app.middleware("http")(observabilidad_y_trazas)
app.middleware("http")(cabeceras_seguridad_http)
app.middleware("http")(limpiar_contexto)


@app.middleware("http")
async def errores_de_middleware(request: Request, call_next):
    try:
        return await call_next(request)
    except Exception:
        return _error_interno()


app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Company-Id",
        "X-CSRF-Token",
        "X-Auth-Mode",
        "traceparent",
        "X-Request-ID",
    ],
    # El nombre del ZIP de exportación viaja en Content-Disposition; sin esto
    # el navegador no puede leerlo en una respuesta cross-origin.
    expose_headers=["Content-Disposition", "X-Request-ID", "traceparent"],
)


@app.exception_handler(HTTPException)
async def http_exc(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {
        "code": "ERROR", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail},
                        headers=getattr(exc, "headers", None))

@app.exception_handler(RequestValidationError)
async def validation_exc(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    msg = "Error de validación"
    if errors:
        msg = f"{errors[0]['loc'][-1]}: {errors[0]['msg']}"
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "VALIDATION_ERROR", "message": msg}}
    )


API = "/api/v1"

# --- Autenticación y administración de la plataforma ---------------------
app.include_router(auth.router, prefix=API)
app.include_router(admin.router, prefix=API)
app.include_router(cargos.router_admin, prefix=API)
app.include_router(suscripcion.router_admin, prefix=API)

# --- Empresa y catálogos --------------------------------------------------
app.include_router(company.router, prefix=API)
app.include_router(faenas.router, prefix=API)
app.include_router(cargos.router, prefix=API)
app.include_router(requisitos.router, prefix=API)

# --- Contratos: el router base primero, para conservar el orden de rutas ---
app.include_router(contratos.router, prefix=API)
app.include_router(plataformas.router, prefix=API)
app.include_router(contrato_requisitos.router, prefix=API)
app.include_router(periodos_laborales.router, prefix=API)

# --- Sujetos e identidad --------------------------------------------------
app.include_router(sujetos.router, prefix=API)
app.include_router(licencia_interna.router, prefix=API)
app.include_router(licencia_interna.router_contrato, prefix=API)
app.include_router(personas.router, prefix=API)
app.include_router(personas.router_flota, prefix=API)

# --- Documentos, IA y almacenamiento -------------------------------------
app.include_router(documentos.router, prefix=API)
app.include_router(ia.router, prefix=API)
app.include_router(blobs.router, prefix=API)     # SAS local; en Azure no se usa

# --- Operación ------------------------------------------------------------
app.include_router(alertas.router, prefix=API)
app.include_router(dashboard.router, prefix=API)
app.include_router(calendario.router, prefix=API)
app.include_router(actividad.router, prefix=API)
app.include_router(notificaciones.router, prefix=API)
app.include_router(reportes.router, prefix=API)
app.include_router(reportes.router_export, prefix=API)
app.include_router(exportar.router, prefix=API)
app.include_router(integraciones.router, prefix=API)

# --- Comercial y webhooks -------------------------------------------------
app.include_router(suscripcion.router_planes, prefix=API)
app.include_router(suscripcion.router, prefix=API)
app.include_router(suscripcion.router_facturas, prefix=API)
app.include_router(webhooks.router, prefix=API)
app.include_router(emails.router, prefix=API)
app.include_router(emails.router_contacto, prefix=API)


@app.get("/health")
def health():
    """Liveness. Container Apps lo usa como probe de arranque."""
    return {"status": "ok", "version": app.version}


@app.get("/health/esquema")
def health_esquema():
    """Readiness estricta: comprueba que la BD esté en la versión esperada."""
    v = schema_version()
    esperada = settings.schema_version_esperada
    if v != esperada:
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "ESQUEMA_DESFASADO",
                               "message": f"Esquema {v}, se esperaba {esperada}"}},
        )
    return {"status": "ok", "schema_version": v}


@app.get("/health/ready")
def health_ready():
    """Readiness extendida: BD, versión de esquema, storage y Redis (cuando Celery está activo)."""
    checks: dict[str, dict] = {}
    ok_total = True

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        v = schema_version()
        ok_schema = v == settings.schema_version_esperada
        checks["db"] = {"ok": True}
        checks["schema"] = {"ok": ok_schema, "version": v, "esperada": settings.schema_version_esperada}
        if not ok_schema:
            ok_total = False
    except Exception as exc:
        ok_total = False
        checks["db"] = {"ok": False, "error": type(exc).__name__}

    if settings.storage_backend == "local":
        st_ok = os.path.isdir(settings.storage_dir)
        checks["storage"] = {"ok": st_ok, "backend": "local"}
        if not st_ok:
            ok_total = False
    else:
        checks["storage"] = {"ok": True, "backend": settings.storage_backend}

    if settings.queue_backend == "celery":
        try:
            import redis
            rcli = redis.from_url(settings.redis_url, socket_connect_timeout=0.5, socket_timeout=0.5)
            rcli.ping()
            checks["redis"] = {"ok": True}
        except Exception as exc:
            ok_total = False
            checks["redis"] = {"ok": False, "error": type(exc).__name__}

    if not ok_total:
        return JSONResponse(status_code=503, content={"status": "degraded", "checks": checks})
    return {"status": "ready", "checks": checks}


@app.get(f"{API}/admin/metrics")
def admin_metrics(request: Request, _admin: User = Depends(require_admin)):
    """Métricas RED y de IA en JSON o formato texto Prometheus."""
    if "text/plain" in (request.headers.get("accept") or ""):
        return Response(content=prometheus_metrics(), media_type="text/plain; version=0.0.4")
    return snapshot_metrics()
