"""Conexión, contexto multi-tenant para RLS y aplicación del esquema.

Modelo de aislamiento (doble barrera, §7 del modelo de datos):

1. **RLS en el motor.** La API se conecta con `acredittia_app` (NOBYPASSRLS) y
   fija por transacción `app.company_id`, `app.is_admin` y `app.user_id`. Las
   políticas `p_tenant` filtran cada tabla por `company_id`.
2. **Filtros explícitos en las consultas.** No se eliminan: si un endpoint
   nuevo olvida el `WHERE company_id`, el motor lo tapa; si RLS se desactivara
   por un error de despliegue, el filtro sigue en pie.

El contexto viaja en un `ContextVar`, de modo que cada request (incluidos los
endpoints síncronos que corren en el threadpool de anyio) tiene su propia
copia. El listener `after_begin` lo materializa con `set_config(..., true)`,
que es local a la transacción: al terminarla el ajuste desaparece solo.
"""

from __future__ import annotations

import contextlib
import os
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .config import settings

# Normalización del dialecto para SQLAlchemy 2.0 + psycopg 3
_db_url = str(settings.database_url)
if _db_url.startswith("postgres://"):
    _db_url = _db_url.replace("postgres://", "postgresql+psycopg://", 1)
elif _db_url.startswith("postgresql://") and "+psycopg" not in _db_url:
    _db_url = _db_url.replace("postgresql://", "postgresql+psycopg://", 1)

engine = create_engine(
    _db_url,
    pool_pre_ping=True,
    future=True,
    connect_args={"application_name": "acredittia-api"},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

# Registro del tipo `vector` de pgvector en cada conexión psycopg.
# Sin esto, leer un embedding devuelve string y escribir una lista falla.
# Fuente: https://github.com/pgvector/pgvector-python?tab=readme-ov-file#sqlalchemy
from pgvector.psycopg import register_vector  # noqa: E402


@event.listens_for(engine, "connect")
def _registrar_vector(dbapi_connection, connection_record) -> None:
    try:
        register_vector(dbapi_connection)
    except Exception:
        # El tipo 'vector' de pgvector solo existe tras aplicar la migración 11
        # (11_rag_pgvector.sql). Si el esquema aún no lo tiene, ignoramos el fallo
        # para permitir que las migraciones o conexiones iniciales funcionen.
        pass



# Scripts del modelo de datos en orden y versión de esquema que representan.
SCHEMA_SCRIPTS = [
    "01_esquema.sql",
    "02_indices.sql",
    "03_triggers.sql",
    "04_rls.sql",
    "06_migracion_v11.sql",
    "07_migracion_v12.sql",
    "08_migracion_v13.sql",
    "09_certificacion_laboral.sql",
    "10_add_telefono_email.sql",
    "11_rag_pgvector.sql",
    "12_vinculo_faena.sql",
    "13_rol_visor.sql",
    "14_cascadas_integridad.sql",
    "15_unidad_negocio.sql",
    "16_alertas_ia.sql",
    "17_gemini_embeddings.sql",
    "18_contratos_mandante.sql",
    "19_eventos_calendario_sujeto_contrato.sql",
    "20_motor_validacion_ia_v2.sql",
    "21_integridad_inmutabilidad.sql",
    "22_arco_y_sesiones.sql",
    "23_unidades_asignacion_terreno.sql",
    "24_plantillas_contrato.sql",
    "25_integracion_talana.sql",
    "26_remediacion_seguridad_y_esquema.sql",
]
SCHEMA_VERSION = 26
MIGRATION_LOCK_ID = 918273  # clave del pg_advisory_lock de migración


# ---------------------------------------------------------------- contexto
@dataclass
class TenantCtx:
    company_id: str | None = None
    is_admin: bool = False
    user_id: str | None = None

    def instantanea(self) -> tuple:
        return (self.company_id, self.is_admin, self.user_id)

    def restaurar(self, instantanea: tuple) -> None:
        self.company_id, self.is_admin, self.user_id = instantanea


_ctx: ContextVar[TenantCtx] = ContextVar("tenant_ctx")


def _contenedor() -> TenantCtx:
    """Contenedor del contexto actual, creándolo si el request no pasó por el
    middleware (jobs de Celery, scripts, pruebas)."""
    try:
        return _ctx.get()
    except LookupError:
        nuevo = TenantCtx()
        _ctx.set(nuevo)
        return nuevo


def set_ctx(company_id=None, is_admin: bool = False, user_id=None) -> None:
    ctx = _contenedor()
    ctx.company_id = str(company_id) if company_id else None
    ctx.is_admin = is_admin
    ctx.user_id = str(user_id) if user_id else None


def get_ctx() -> TenantCtx:
    return _contenedor()


def reset_ctx() -> None:
    """Instala un contenedor nuevo: aísla el request de cualquier anterior."""
    _ctx.set(TenantCtx())


@event.listens_for(Session, "after_begin")
def _apply_tenant(session: Session, transaction, connection) -> None:
    """Materializa el contexto del request en GUCs locales a la transacción."""
    if not settings.db_rls_enabled:
        return
    ctx = _contenedor()
    connection.exec_driver_sql(
        "SELECT set_config('app.company_id', %s, true),"
        "       set_config('app.is_admin',   %s, true),"
        "       set_config('app.user_id',    %s, true)",
        (ctx.company_id or "", "true" if ctx.is_admin else "false", ctx.user_id or ""),
    )


def get_db():
    """Sesión de request.

    El tenant se aplica al ABRIR la transacción, no al crear la sesión, así que
    basta con que la dependencia de autenticación haya fijado el contexto antes
    de la primera consulta. Crear la sesión no abre transacción.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextlib.contextmanager
def auth_session():
    """Sesión para consultas de autenticación (login, refresh, reset de clave)."""
    ctx = _contenedor()
    previo = ctx.instantanea()
    set_ctx(is_admin=True)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        ctx.restaurar(previo)


@contextlib.contextmanager
def worker_session(company_id=None, is_admin: bool = False, user_id=None):
    """Sesión para jobs de Celery, que no tienen request asociado."""
    ctx = _contenedor()
    previo = ctx.instantanea()
    set_ctx(company_id=company_id, is_admin=is_admin, user_id=user_id)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        ctx.restaurar(previo)


# ---------------------------------------------------------------- esquema
def wait_for_db(retries: int = 30) -> None:
    last_err = None
    for _ in range(retries):
        try:
            with engine.connect() as c:
                c.execute(text("SELECT 1"))
            return
        except Exception as e:
            last_err = e
            time.sleep(1)
    raise RuntimeError(f"Base de datos no disponible: {last_err}")



def _tabla_existe(conn, nombre: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema='public' AND table_name=:t"
            ),
            {"t": nombre},
        ).first()
        is not None
    )


def _columna_existe(conn, tabla: str, columna: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=:t AND column_name=:c"
            ),
            {"t": tabla, "c": columna},
        ).first()
        is not None
    )


def _enum_tiene(conn, tipo: str, valor: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = :t AND e.enumlabel = :v"
            ),
            {"t": tipo, "v": valor},
        ).first()
        is not None
    )


def _indice_existe(conn, tabla: str, indice: str) -> bool:
    return (
        conn.execute(
            text(
                "SELECT 1 FROM pg_indexes "
                "WHERE tablename = :t AND indexname = :i"
            ),
            {"t": tabla, "i": indice},
        ).first()
        is not None
    )


def _rls_habilitado(conn, tabla: str) -> bool:
    return bool(conn.execute(
        text("""
            SELECT c.relrowsecurity AND c.relforcerowsecurity
                   AND EXISTS (
                       SELECT 1 FROM pg_policy p
                       WHERE p.polrelid = c.oid AND p.polname = 'p_tenant'
                         AND p.polcmd = '*' AND p.polqual IS NOT NULL
                         AND p.polwithcheck IS NOT NULL
                   )
            FROM pg_class c
            WHERE c.relnamespace = 'public'::regnamespace AND c.relname = :tabla
        """),
        {"tabla": tabla},
    ).scalar())


def schema_version() -> int:
    """0 = vacía · 3 = baseline sin RLS · ... · 23 = unidades/credenciales · 24 = plantillas de contrato."""
    with engine.connect() as c:
        if not _tabla_existe(c, "companies"):
            return 0
        if _tabla_existe(c, "app_schema_migrations"):
            v = c.execute(text("SELECT max(version) FROM app_schema_migrations")).scalar()
            if v is not None:
                if int(v) >= 26 and not (
                    _rls_habilitado(c, "periodos_laborales")
                    and (
                        not _tabla_existe(c, "plantilla_requisitos")
                        or _rls_habilitado(c, "plantilla_requisitos")
                    )
                ):
                    return 25
                if int(v) >= 25 and not _enum_tiene(c, "integracion_tipo", "talana"):
                    return 24
                if int(v) >= 24 and not _columna_existe(c, "companies", "plantillas_config"):
                    return 23
                if int(v) >= 23 and not (
                    _columna_existe(c, "plataforma_credenciales", "asignado_user_id")
                    and _columna_existe(c, "companies", "unidades_negocio_config")
                ):
                    return 22
                if int(v) >= 22 and not _columna_existe(c, "sujetos", "anonimizado_at"):
                    return 21
                if int(v) >= 21 and not _columna_existe(c, "documento_archivos", "sha256"):
                    return 20
                if int(v) >= 20 and not _tabla_existe(c, "faena_reglas_validacion"):
                    return 19
                if int(v) >= 19 and not _columna_existe(c, "eventos_calendario", "sujeto_id"):
                    return 18
                return 17 if int(v) >= 18 and not (_columna_existe(c, "users", "auth_version") and _tabla_existe(c, "contrato_requisitos_laborales") and _columna_existe(c, "documentos", "estado_plataforma") and _enum_tiene(c, "user_role", "adc")) else int(v)
        if _tabla_existe(c, "documento_chunk"):
            if _enum_tiene(c, "integracion_tipo", "talana") and _columna_existe(c, "companies", "plantillas_config"):
                if (
                    _rls_habilitado(c, "periodos_laborales")
                    and (
                        not _tabla_existe(c, "plantilla_requisitos")
                        or _rls_habilitado(c, "plantilla_requisitos")
                    )
                ):
                    return 26
                return 25
            if _columna_existe(c, "companies", "plantillas_config"):
                return 24
            if (
                _columna_existe(c, "plataforma_credenciales", "asignado_user_id")
                and _columna_existe(c, "companies", "unidades_negocio_config")
            ):
                return 23
            if _columna_existe(c, "sujetos", "anonimizado_at"):
                return 22
            if _columna_existe(c, "documento_archivos", "sha256") and _columna_existe(c, "periodo_documento_versiones", "sha256"):
                return 21
            if _tabla_existe(c, "faena_reglas_validacion"):
                return 20
            if _columna_existe(c, "eventos_calendario", "sujeto_id"):
                return 19
            if _columna_existe(c, "contratos", "mandante") and _columna_existe(c, "users", "auth_version") and _tabla_existe(c, "contrato_requisitos_laborales") and _columna_existe(c, "documentos", "estado_plataforma") and _enum_tiene(c, "user_role", "adc"):
                return 18
            if _indice_existe(c, "documento_chunk", "ix_chunk_embedding_hnsw"):
                return 17
            if _columna_existe(c, "contratos", "alerta_anticipacion_dias"):
                return 16
            if _columna_existe(c, "contratos", "unidad_negocio"):
                return 15
            if c.execute(
                text(
                    "SELECT 1 FROM pg_constraint "
                    "WHERE conname = 'periodo_documentos_sujeto_id_fkey' AND confdeltype = 'c'"
                )
            ).first() is not None:
                return 14
            if _enum_tiene(c, "user_role", "visor"):
                return 13
            if _enum_tiene(c, "vinculo_tipo", "faena"):
                return 12
            return 11
        if _tabla_existe(c, "periodos_laborales"):
            if _columna_existe(c, "sujetos", "telefono"):
                return 10
            return 9
        if _columna_existe(c, "contratos", "hereda_plataformas"):
            return 8
        if _columna_existe(c, "requisito_templates", "archivo_ejemplo"):
            return 7
        if _tabla_existe(c, "plataforma_credenciales") and _tabla_existe(
            c, "cumplimiento_snapshots"
        ):
            return 6
        rls = c.execute(
            text("SELECT relrowsecurity FROM pg_class WHERE relname='contratos'")
        ).scalar()
        return 4 if rls else 3


def assert_schema_version(esperada: int = SCHEMA_VERSION) -> None:
    actual = schema_version()
    if actual != esperada:
        if actual < esperada:
            accion = (
                "Ejecuta el job de migración (python -m migrate.run) antes de arrancar la API."
            )
        else:
            accion = (
                f"La BD está más adelantada que SCHEMA_VERSION_ESPERADA ({esperada}); "
                "actualiza SCHEMA_VERSION_ESPERADA o despliega la versión compatible de la API."
            )
        raise RuntimeError(
            f"Esquema de BD en versión {actual}, la API espera {esperada} "
            f"(SCHEMA_VERSION_ESPERADA). {accion}"
        )


_ADD_VALUE = re.compile(
    r"^\s*ALTER\s+TYPE\s+\w+\s+ADD\s+VALUE\b.*;\s*$",
    re.IGNORECASE,
)


def _preparar_script(sql: str) -> tuple[list[str], str]:
    add_values: list[str] = []
    resto: list[str] = []
    for linea in sql.splitlines():
        if linea.strip().startswith("\\echo"):
            continue  # metacomando de psql; psycopg no lo entiende
        if _ADD_VALUE.match(linea):
            add_values.append(linea.strip())
        else:
            resto.append(linea)
    return add_values, "\n".join(resto)


def _ensure_fn_credencial_jwe(cur) -> None:
    """Repara BD creadas antes de que 06_migracion_v11 añadiera fn_obtener_credencial_jwe."""
    cur.execute(
        "SELECT 1 FROM pg_proc WHERE proname = 'fn_obtener_credencial_jwe'"
    )
    if cur.fetchone() is not None:
        return
    cur.execute("""
        CREATE OR REPLACE FUNCTION fn_obtener_credencial_jwe(p_credencial_id uuid)
        RETURNS text
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public
        AS $$
        DECLARE
            v_jwe text;
            v_company_id uuid;
        BEGIN
            v_company_id := COALESCE(
                nullif(current_setting('app.company_id', true), ''),
                nullif(current_setting('app.current_company_id', true), '')
            )::uuid;
            IF v_company_id IS NULL AND NOT COALESCE(current_setting('app.is_admin', true), 'false')::boolean THEN
                RAISE EXCEPTION 'Tenant no establecido' USING ERRCODE = '28000';
            END IF;

            IF v_company_id IS NOT NULL THEN
                SELECT credencial_jwe INTO v_jwe
                FROM plataforma_credenciales
                WHERE id = p_credencial_id AND company_id = v_company_id;
            ELSE
                SELECT credencial_jwe INTO v_jwe
                FROM plataforma_credenciales
                WHERE id = p_credencial_id;
            END IF;

            RETURN v_jwe;
        END;
        $$;
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acredittia_app') THEN
                GRANT EXECUTE ON FUNCTION fn_obtener_credencial_jwe(uuid) TO acredittia_app;
            END IF;
        END $$;
    """)


def apply_schema(schema_dir: str | None = None) -> int:
    """Aplica los scripts pendientes bajo pg_advisory_lock."""
    sdir = schema_dir or settings.schema_dir
    sin_scripts = not os.path.isdir(sdir) or not os.listdir(sdir)
    if sin_scripts:
        # La imagen de backend puede tener /schema vacío. La copia empaquetada
        # aplica todo el DDL v26 mediante el mismo lock y el mismo ejecutor.
        sdir = os.path.abspath(os.path.join(
            os.path.dirname(__file__), "..", "migrate", "versions"
        ))
        if not os.path.isfile(os.path.join(sdir, "26_remediacion_seguridad_y_esquema.sql")):
            raise RuntimeError("Falta la migración v26 empaquetada en migrate/versions")

    if sin_scripts and schema_version() < 25:
        from .models import Base, _ENUM_VALUES

        raw = engine.raw_connection()
        try:
            raw.driver_connection.autocommit = True
            cur = raw.cursor()
            for enum_name, enum_vals in _ENUM_VALUES.items():
                vals_str = ", ".join(f"'{v}'" for v in enum_vals)
                cur.execute(f"""
                    DO $$ BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = '{enum_name}') THEN
                            CREATE TYPE {enum_name} AS ENUM ({vals_str});
                        END IF;
                    END $$;
                """)
            cur.execute("""
                ALTER TABLE contratos ADD COLUMN IF NOT EXISTS unidad_negocio TEXT;
                ALTER TABLE users ADD COLUMN IF NOT EXISTS unidad_negocio TEXT;
                ALTER TABLE contratos ADD COLUMN IF NOT EXISTS alerta_anticipacion_dias INTEGER NOT NULL DEFAULT 30;
                ALTER TABLE contratos ADD COLUMN IF NOT EXISTS alerta_frecuencia_dias   INTEGER NOT NULL DEFAULT 1;
                ALTER TABLE contratos ADD COLUMN IF NOT EXISTS alerta_faltantes_dias    INTEGER NOT NULL DEFAULT 3;
                CREATE INDEX IF NOT EXISTS ix_contratos_unidad_negocio ON contratos (unidad_negocio);
                CREATE INDEX IF NOT EXISTS ix_users_unidad_negocio ON users (unidad_negocio);
                ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_version integer NOT NULL DEFAULT 0;
                ALTER TABLE contratos
                  ADD COLUMN IF NOT EXISTS ciclo_estado text NOT NULL DEFAULT 'activo',
                  ADD COLUMN IF NOT EXISTS ciclo_actualizado_at timestamptz,
                  ADD COLUMN IF NOT EXISTS ciclo_motivo text,
                  ADD COLUMN IF NOT EXISTS ciclo_actor_id uuid REFERENCES users(id) ON DELETE SET NULL;
                CREATE INDEX IF NOT EXISTS ix_contratos_company_ciclo ON contratos (company_id, ciclo_estado, nombre);
                CREATE INDEX IF NOT EXISTS ix_contratos_ciclo_actor ON contratos (ciclo_actor_id);
                ALTER TABLE eventos_calendario
                  ADD COLUMN IF NOT EXISTS sujeto_id UUID REFERENCES sujetos(id) ON DELETE CASCADE,
                  ADD COLUMN IF NOT EXISTS contrato_id UUID REFERENCES contratos(id) ON DELETE CASCADE,
                  ADD COLUMN IF NOT EXISTS centro_atencion TEXT,
                  ADD COLUMN IF NOT EXISTS enviar_notificacion BOOLEAN NOT NULL DEFAULT FALSE;
                CREATE INDEX IF NOT EXISTS ix_eventos_calendario_sujeto ON eventos_calendario (sujeto_id);
                CREATE INDEX IF NOT EXISTS ix_eventos_calendario_contrato ON eventos_calendario (contrato_id);
                ALTER TABLE requisito_templates
                  ADD COLUMN IF NOT EXISTS familia_validacion TEXT,
                  ADD COLUMN IF NOT EXISTS tipo_documento_ia TEXT,
                  ADD COLUMN IF NOT EXISTS pauta_reglas JSONB NOT NULL DEFAULT '[]'::jsonb;
                ALTER TABLE sujetos
                  ADD COLUMN IF NOT EXISTS datos_verificados JSONB NOT NULL DEFAULT '{}'::jsonb;
                ALTER TABLE ia_reviews
                  ADD COLUMN IF NOT EXISTS validation_status TEXT,
                  ADD COLUMN IF NOT EXISTS rules_result JSONB NOT NULL DEFAULT '[]'::jsonb,
                  ADD COLUMN IF NOT EXISTS summary_result JSONB NOT NULL DEFAULT '{}'::jsonb,
                  ADD COLUMN IF NOT EXISTS motivo TEXT;
                ALTER TABLE documento_archivos
                  ADD COLUMN IF NOT EXISTS sha256 VARCHAR(64),
                  ADD COLUMN IF NOT EXISTS hash_alg VARCHAR(16) NOT NULL DEFAULT 'sha256',
                  ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
                  ADD COLUMN IF NOT EXISTS deleted_by UUID REFERENCES users(id) ON DELETE SET NULL;
                CREATE INDEX IF NOT EXISTS ix_documento_archivos_deleted_by ON documento_archivos (deleted_by);
                CREATE INDEX IF NOT EXISTS ix_documento_archivos_company_sha256 ON documento_archivos (company_id, sha256);
                ALTER TABLE periodo_documentos
                  ADD COLUMN IF NOT EXISTS blob_path TEXT,
                  ADD COLUMN IF NOT EXISTS sha256 VARCHAR(64),
                  ADD COLUMN IF NOT EXISTS hash_alg VARCHAR(16) NOT NULL DEFAULT 'sha256',
                  ADD COLUMN IF NOT EXISTS size_bytes BIGINT;
                ALTER TABLE periodo_documento_versiones
                  ADD COLUMN IF NOT EXISTS blob_path TEXT,
                  ADD COLUMN IF NOT EXISTS sha256 VARCHAR(64),
                  ADD COLUMN IF NOT EXISTS hash_alg VARCHAR(16) NOT NULL DEFAULT 'sha256',
                  ADD COLUMN IF NOT EXISTS size_bytes BIGINT;
                ALTER TABLE users
                  ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ;
                ALTER TABLE sujetos
                  ADD COLUMN IF NOT EXISTS anonimizado_at TIMESTAMPTZ,
                  ADD COLUMN IF NOT EXISTS anonimizado_por UUID REFERENCES users(id) ON DELETE SET NULL,
                  ADD COLUMN IF NOT EXISTS anonimizacion_motivo TEXT;
                CREATE INDEX IF NOT EXISTS ix_sujetos_anonimizado_por ON sujetos (anonimizado_por);
                ALTER TABLE plataforma_credenciales
                  ADD COLUMN IF NOT EXISTS asignado_user_id UUID REFERENCES users(id) ON DELETE SET NULL;
                CREATE INDEX IF NOT EXISTS ix_cred_asignado_user ON plataforma_credenciales (asignado_user_id);
                CREATE OR REPLACE VIEW v_plataforma_credenciales
                  WITH (security_invoker = true) AS
                  SELECT id, company_id, contrato_plataforma_id, nombre, usuario, version,
                         estado, expira_at, rotada_at, last_used_at, created_by,
                         created_at, updated_at,
                         true AS password_set,
                         asignado_user_id
                    FROM plataforma_credenciales;
                DO $$
                BEGIN
                  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acredittia_app') THEN
                    GRANT SELECT (asignado_user_id) ON plataforma_credenciales TO acredittia_app;
                    GRANT SELECT ON v_plataforma_credenciales TO acredittia_app;
                  END IF;
                  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acredittia_worker') THEN
                    GRANT SELECT ON v_plataforma_credenciales TO acredittia_worker;
                  END IF;
                END $$;
                ALTER TABLE companies
                  ADD COLUMN IF NOT EXISTS unidades_negocio_config JSONB NOT NULL DEFAULT '[]'::jsonb,
                  ADD COLUMN IF NOT EXISTS plantillas_config JSONB NOT NULL DEFAULT '[]'::jsonb;
                ALTER TYPE integracion_tipo ADD VALUE IF NOT EXISTS 'talana';
            """)
        finally:
            raw.close()
        Base.metadata.create_all(engine)
        actual = schema_version()
        if actual < 25:
            raise RuntimeError(
                f"El fallback alcanzó la versión {actual}. "
                "Monte modelo_datos en SCHEMA_DIR para aplicar las migraciones previas a v26."
            )

    raw = engine.raw_connection()
    autocommit_previo = getattr(raw.driver_connection, "autocommit", False)
    try:
        raw.driver_connection.autocommit = True
        cur = raw.cursor()
        cur.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_ID,))
        try:
            actual = schema_version()
            if actual >= SCHEMA_VERSION:
                _ensure_fn_credencial_jwe(cur)
                return actual
            scripts_por_version = {
                0: SCHEMA_SCRIPTS,
                3: SCHEMA_SCRIPTS[3:],
                4: SCHEMA_SCRIPTS[4:],
                6: SCHEMA_SCRIPTS[5:],
                7: SCHEMA_SCRIPTS[6:],
                8: SCHEMA_SCRIPTS[7:],
                9: SCHEMA_SCRIPTS[8:],
                10: SCHEMA_SCRIPTS[9:],
                11: SCHEMA_SCRIPTS[10:],
                12: SCHEMA_SCRIPTS[11:],
                13: SCHEMA_SCRIPTS[12:],
                14: SCHEMA_SCRIPTS[13:],
                15: SCHEMA_SCRIPTS[14:],
                16: SCHEMA_SCRIPTS[15:],
                17: [
                    "09_certificacion_laboral.sql",
                    "13_rol_visor.sql",
                    "16_alertas_ia.sql",
                    *SCHEMA_SCRIPTS[16:],
                ],
                18: SCHEMA_SCRIPTS[17:],
                19: SCHEMA_SCRIPTS[18:],
                20: SCHEMA_SCRIPTS[19:],
                21: SCHEMA_SCRIPTS[20:],
                22: SCHEMA_SCRIPTS[21:],
                23: SCHEMA_SCRIPTS[22:],
                24: SCHEMA_SCRIPTS[23:],
                25: ["26_remediacion_seguridad_y_esquema.sql"],
            }
            pendientes = scripts_por_version.get(actual, [])
            cur.execute("CREATE TABLE IF NOT EXISTS app_schema_migrations (version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")

            for nombre in pendientes:
                ruta = os.path.join(sdir, nombre)
                if not os.path.exists(ruta):
                    raise RuntimeError(f"Falta el script {nombre} en {sdir}")
                with open(ruta, encoding="utf-8") as f:
                    add_values, resto = _preparar_script(f.read())
                for sentencia in add_values:
                    cur.execute(sentencia)  # confirmada al instante
                if resto.strip():
                    cur.execute(resto)
            return schema_version()
        finally:
            cur.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_ID,))
    finally:
        try:
            raw.driver_connection.autocommit = autocommit_previo
        except Exception:
            pass
        raw.close()
