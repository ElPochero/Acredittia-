-- ============================================================================
-- ACREDITTIA — 23_unidades_asignacion_terreno.sql
-- Fase 4:
--   1. `plataforma_credenciales.asignado_user_id`: responsable asignado a cada
--      credencial de plataforma del contrato (FK con índice y GRANT explícito).
--   2. `companies.unidades_negocio_config`: catálogo editable y jerarquía de
--      niveles de acceso automático por unidad de negocio de la empresa.
--   (Las reglas `requisitos_terreno` por contrato continúan en el JSONB
--    `contratos.alertas_config["requisitos_terreno"]` introducido en Fase 3.)
-- ============================================================================

ALTER TABLE plataforma_credenciales
  ADD COLUMN IF NOT EXISTS asignado_user_id UUID NULL REFERENCES users(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS ix_cred_asignado_user
  ON plataforma_credenciales (asignado_user_id);

-- Separación de privilegios (§10.2 de 06_migracion_v11.sql): `acredittia_app`
-- tiene SELECT por columnas sobre `plataforma_credenciales` para excluir
-- `credencial_jwe` y `kid`, por lo que se concede SELECT sobre la columna nueva.
GRANT SELECT (asignado_user_id)
  ON plataforma_credenciales TO acredittia_app;

CREATE OR REPLACE VIEW v_plataforma_credenciales
  WITH (security_invoker = true) AS
  SELECT id, company_id, contrato_plataforma_id, nombre, usuario, version,
         estado, expira_at, rotada_at, last_used_at, created_by,
         created_at, updated_at,
         true AS password_set,
         asignado_user_id
    FROM plataforma_credenciales;

GRANT SELECT ON v_plataforma_credenciales TO acredittia_app, acredittia_worker;

ALTER TABLE companies
  ADD COLUMN IF NOT EXISTS unidades_negocio_config JSONB NOT NULL DEFAULT '[]'::jsonb;

INSERT INTO app_schema_migrations (version) VALUES (23) ON CONFLICT DO NOTHING;

-- ============================================================================
-- ROLLBACK MANUAL (solo si se revierte v23 explícitamente):
--   CREATE OR REPLACE VIEW v_plataforma_credenciales
--     WITH (security_invoker = true) AS
--     SELECT id, company_id, contrato_plataforma_id, nombre, usuario, version,
--            estado, expira_at, rotada_at, last_used_at, created_by,
--            created_at, updated_at,
--            true AS password_set
--       FROM plataforma_credenciales;
--   DROP INDEX IF EXISTS ix_cred_asignado_user;
--   ALTER TABLE plataforma_credenciales
--     DROP COLUMN IF EXISTS asignado_user_id;
--   ALTER TABLE companies
--     DROP COLUMN IF EXISTS unidades_negocio_config;
--   DELETE FROM app_schema_migrations WHERE version = 23;
-- ============================================================================
