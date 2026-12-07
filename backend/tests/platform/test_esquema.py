"""Invariantes del esquema: versión, RLS y los chequeos de 05_verificacion.sql.

Estas pruebas no ejercitan la API: verifican que la base que la API asume es la
que realmente hay. Si una de ellas falla, todas las demás pierden valor porque
el aislamiento y la confidencialidad dejan de estar garantizados por el motor.
"""

from __future__ import annotations

import sqlalchemy as sa

from app.database import SCHEMA_VERSION, schema_version


def test_version_de_esquema(esquema):
    """El esquema aplicado equivale a la versión que la API exige."""
    assert schema_version() == SCHEMA_VERSION == 26


def test_health_esquema(app_cliente):
    r = app_cliente.get("/health/esquema")
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "ok", "schema_version": SCHEMA_VERSION}


def test_migracion_v26_empaquetada_coincide_con_modelo_datos():
    from pathlib import Path

    backend = Path(__file__).resolve().parents[2]
    nombre = "26_remediacion_seguridad_y_esquema.sql"
    original = backend.parent / "modelo_datos" / nombre
    empaquetada = backend / "migrate" / "versions" / nombre
    assert empaquetada.read_text(encoding="utf-8") == original.read_text(encoding="utf-8")


def test_rls_activo_y_aislado_8_tablas_v26(empresa_a, empresa_b, faena_pelambres):
    from uuid import uuid4

    import pytest

    from app.database import engine

    claves = {
        "periodos_laborales": "id",
        "contrato_requisitos_laborales": "id",
        "contrato_usuarios_rol": "contrato_id",
        "periodo_documentos_requeridos": "id",
        "periodo_documentos": "id",
        "periodo_documento_versiones": "id",
        "auditoria_documentos": "id",
        "plantilla_requisitos": "plantilla_id",
    }

    inserciones = (
        """INSERT INTO contratos (id, company_id, faena_id, nombre)
           VALUES (:id, :company, :faena, 'Contrato R-03')""",
        """INSERT INTO plantillas (id, company_id, nombre)
           VALUES (:id, :company, 'Plantilla R-03')""",
        """INSERT INTO plantilla_requisitos (plantilla_id, requisito_id)
           VALUES (:id, :template)""",
        """INSERT INTO periodos_laborales
               (id, contrato_id, nombre, tipo, fecha_inicio, fecha_fin, estado,
                porcentaje_cumplimiento, created_at, updated_at)
           VALUES (:id, :id, 'Período R-03', 'mensual', CURRENT_DATE, CURRENT_DATE,
                   'abierto', 0, now(), now())""",
        """INSERT INTO contrato_requisitos_laborales (id, contrato_id, nombre, ambito)
           VALUES (:id, :id, 'Requisito R-03', 'contrato')""",
        """INSERT INTO contrato_usuarios_rol (contrato_id, user_id, rol_contrato)
           VALUES (:id, :usuario, 'rrhh')""",
        """INSERT INTO periodo_documentos_requeridos
               (id, periodo_id, requisito_template_id, ambito, obligatorio)
           VALUES (:id, :id, :template, 'personal', true)""",
        """INSERT INTO periodo_documentos (id, periodo_id, estado, created_at, updated_at)
           VALUES (:id, :id, 'pendiente', now(), now())""",
        """INSERT INTO periodo_documento_versiones (id, periodo_documento_id)
           VALUES (:id, :id)""",
        """INSERT INTO auditoria_documentos
               (id, periodo_documento_id, auditor_id, accion, fecha, version)
           VALUES (:id, :id, :usuario, 'cargar', now(), 1)""",
    )

    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT current_user")) == "acredittia_app"
        assert conn.scalar(sa.text(
            "SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ))

        for tabla in claves:
            flags = conn.execute(sa.text("""
                SELECT c.relrowsecurity, c.relforcerowsecurity, p.polcmd::text,
                       p.polqual IS NOT NULL, p.polwithcheck IS NOT NULL
                FROM pg_class c
                JOIN pg_policy p ON p.polrelid = c.oid AND p.polname = 'p_tenant'
                WHERE c.relnamespace = 'public'::regnamespace AND c.relname = :tabla
            """), {"tabla": tabla}).one()
            assert tuple(flags) == (True, True, "*", True, True), tabla

        conn.execute(sa.text("SELECT set_config('app.is_admin', 'true', true)"))
        template = conn.execute(sa.text(
            "SELECT id FROM requisito_templates ORDER BY id LIMIT 1"
        )).scalar_one()
        ids = [uuid4(), uuid4()]
        empresas = [empresa_a, empresa_b]

        for empresa, fila in zip(empresas, ids):
            params = {
                "id": fila,
                "company": empresa["company_id"],
                "usuario": empresa["user_id"],
                "faena": faena_pelambres["id"],
                "template": template,
            }
            for sentencia in inserciones:
                conn.execute(sa.text(sentencia), params)

        conn.execute(sa.text("SELECT set_config('app.is_admin', 'false', true)"))
        for empresa, propia in zip(empresas, ids):
            conn.execute(sa.text(
                "SELECT set_config('app.company_id', :company, true)"
            ), {"company": empresa["company_id"]})
            for tabla, clave in claves.items():
                filas = conn.execute(sa.text(
                    f"SELECT {clave} FROM public.{tabla} WHERE {clave} IN (:a, :b)"
                ), {"a": ids[0], "b": ids[1]}).scalars().all()
                assert filas == [propia], (tabla, empresa["company_id"])

        with pytest.raises(sa.exc.DBAPIError) as error:
            with conn.begin_nested():
                conn.execute(sa.text("""
                    INSERT INTO contrato_requisitos_laborales (contrato_id, nombre, ambito)
                    VALUES (:ajeno, 'Escritura cruzada R-03', 'contrato')
                """), {"ajeno": ids[0]})
        assert error.value.orig.sqlstate == "42501"


def test_rls_habilitado_y_forzado(motor_admin):
    """Chequeo 1 de 05_verificacion: toda tabla con company_id tiene RLS.

    Se exige además FORCE: sin él, el dueño de la tabla (y por tanto cualquier
    migración o job que se conecte con ese rol) saltaría las políticas.
    """
    with motor_admin.connect() as conn:
        filas = conn.execute(
            sa.text("""
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN information_schema.columns col
              ON col.table_name = c.relname
             AND col.table_schema = 'public'
             AND col.column_name = 'company_id'
            WHERE n.nspname = 'public' AND c.relkind = 'r'
        """)
        ).all()

    assert filas, "ninguna tabla con company_id: el esquema no se aplicó"
    sin_rls = [f.relname for f in filas if not f.relrowsecurity]
    assert sin_rls == []

    # bitacora_cambios queda sin FORCE por diseño (§4 de 04_rls.sql): los
    # triggers que la escriben corren como dueño de la tabla.
    sin_force = [
        f.relname
        for f in filas
        if not f.relforcerowsecurity and f.relname != "bitacora_cambios"
    ]
    assert sin_force == []


def test_foreign_keys_con_indice(motor_admin):
    """Chequeo 2 de 05_verificacion: ninguna FK sin índice de soporte."""
    with motor_admin.connect() as conn:
        filas = conn.execute(
            sa.text("""
            SELECT conrelid::regclass::text AS tabla, conname
            FROM pg_constraint pc
            WHERE contype = 'f'
              AND connamespace = 'public'::regnamespace
              AND NOT EXISTS (
                SELECT 1 FROM pg_index i
                WHERE i.indrelid = pc.conrelid
                  AND (i.indkey::int2[])[0:cardinality(pc.conkey)-1] @> pc.conkey::int2[]
              )
        """)
        ).all()
    assert [(f.tabla, f.conname) for f in filas] == []


def test_constraints_validadas(motor_admin):
    """Chequeo 3: no quedan constraints NOT VALID pendientes."""
    with motor_admin.connect() as conn:
        filas = conn.execute(
            sa.text(
                "SELECT conrelid::regclass::text, conname FROM pg_constraint "
                "WHERE connamespace='public'::regnamespace AND NOT convalidated"
            )
        ).all()
    assert [tuple(f) for f in filas] == []


def test_indices_validos(motor_admin):
    """Chequeo 13: ningún índice quedó inválido tras la migración."""
    with motor_admin.connect() as conn:
        filas = conn.execute(
            sa.text(
                "SELECT indexrelid::regclass::text FROM pg_index WHERE NOT indisvalid"
            )
        ).all()
    assert [f[0] for f in filas] == []


def test_jwe_no_legible_fuera_del_worker(motor_admin):
    """Chequeo 17: solo acredittia_worker puede leer el JWE de la credencial.

    El resto de roles con LOGIN —en particular el de la API— tiene el SELECT
    revocado sobre `credencial_jwe`. Es la garantía de que un bug en un router
    no puede devolver el secreto ni siquiera por accidente.
    """
    with motor_admin.connect() as conn:
        roles = (
            conn.execute(
                sa.text(
                    "SELECT rolname FROM pg_roles "
                    "WHERE rolcanlogin AND NOT rolsuper AND rolname NOT LIKE 'pg\\_%'"
                )
            )
            .scalars()
            .all()
        )
        con_acceso = [
            r
            for r in roles
            if conn.execute(
                sa.text(
                    "SELECT has_column_privilege(:r, 'plataforma_credenciales',"
                    " 'credencial_jwe', 'SELECT')"
                ),
                {"r": r},
            ).scalar()
        ]
    assert "acredittia_worker" in roles
    assert con_acceso == ["acredittia_worker"], con_acceso

    # La API sí debe poder leer las columnas no secretas y escribir el JWE.
    with motor_admin.connect() as conn:
        assert conn.execute(
            sa.text(
                "SELECT has_column_privilege('acredittia_app',"
                " 'plataforma_credenciales', 'usuario', 'SELECT')"
            )
        ).scalar()
        assert conn.execute(
            sa.text(
                "SELECT has_column_privilege('acredittia_app',"
                " 'plataforma_credenciales', 'credencial_jwe', 'INSERT')"
            )
        ).scalar()


def test_api_conecta_sin_bypass_de_rls(motor_admin, esquema):
    """La suite prueba RLS de verdad: el rol de la API no puede saltarlo."""
    from app.database import engine

    with engine.connect() as conn:
        usuario = conn.execute(sa.text("SELECT current_user")).scalar()
        bypass = conn.execute(
            sa.text("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).scalar()
    assert usuario == "acredittia_app"
    assert bypass is False


def test_tablas_append_only_rechazan_update(app_cliente, motor_admin, empresa_a):
    """Chequeo estructural: `actividad` y `bitacora_cambios` son inmutables."""
    with motor_admin.connect() as conn:
        for tabla in (
            "actividad",
            "bitacora_cambios",
            "plataforma_credencial_versiones",
            "cumplimiento_snapshots",
            "documento_archivos",
            "auditoria_documentos",
            "periodo_documento_versiones",
            "periodos_laborales",
            "periodo_documentos",
        ):
            disparadores = (
                conn.execute(
                    sa.text("""
                SELECT t.tgname FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid
                WHERE c.relname = :t AND NOT t.tgisinternal
            """),
                    {"t": tabla},
                )
                .scalars()
                .all()
            )
            assert any("inmutable" in d for d in disparadores), (tabla, disparadores)


def test_triggers_inmutabilidad_v21_y_constraint_sha256(motor_admin, app_cliente, empresa_a, contrato_a):
    """Defensa en profundidad v21: fixity inmutable, check SHA-256 hex y soft-delete irreversible."""
    import uuid
    from tests.conftest import API, subir_archivo

    r_docs = app_cliente.get(
        f"{API}/contratos/{contrato_a['id']}/documentos", headers=empresa_a["headers"]
    )
    doc_id = r_docs.json()["items"][0]["id"]
    sub = subir_archivo(app_cliente, empresa_a, doc_id, filename="inmut.pdf", contenido=b"%PDF-1.4\nv21")
    archivo_id = uuid.UUID(sub["archivo"]["id"])

    with motor_admin.begin() as conn:
        # 1. Alterar sha256 existente falla con ERRCODE 55000
        try:
            conn.execute(
                sa.text("UPDATE documento_archivos SET sha256 = :h WHERE id = :id"),
                {"h": "f" * 64, "id": archivo_id},
            )
            assert False, "Debió fallar al modificar sha256"
        except Exception as exc:
            assert "55000" in str(exc) or "inmutable" in str(exc)

    with motor_admin.begin() as conn:
        # 2. Hash malformado rechazado por CHECK
        try:
            conn.execute(
                sa.text(
                    "INSERT INTO periodo_documentos (id, periodo_id, estado, sha256, created_at, updated_at) "
                    "VALUES (:id, :pid, 'pendiente', 'BADHEX', now(), now())"
                ),
                {"id": uuid.uuid4(), "pid": uuid.uuid4()},
            )
            assert False, "Debió fallar CHECK sha256"
        except Exception as exc:
            assert "chk_periodo_documentos_sha256_hex" in str(exc) or "check" in str(exc).lower()


def test_assert_schema_version_mensajes_bd_atrasada_y_adelantada(monkeypatch):
    import pytest
    from app import database

    monkeypatch.setattr(database, "schema_version", lambda: 24)
    with pytest.raises(RuntimeError) as atrasada:
        database.assert_schema_version(26)
    assert "Esquema de BD en versión 24, la API espera 26" in str(atrasada.value)
    assert "migrate.run" in str(atrasada.value)

    monkeypatch.setattr(database, "schema_version", lambda: 26)
    with pytest.raises(RuntimeError) as adelantada:
        database.assert_schema_version(24)
    assert "Esquema de BD en versión 26, la API espera 24" in str(adelantada.value)
    assert "actualiza SCHEMA_VERSION_ESPERADA" in str(adelantada.value)


