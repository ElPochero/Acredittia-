-- ============================================================================
-- ACREDITTIA — 22_arco_y_sesiones.sql
-- Tier 3: invalidación temporal de sesiones tras cambio de contraseña y
-- trazabilidad de anonimización ARCO+ (Ley 21.719).
-- ============================================================================

ALTER TABLE users
  ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ NULL;

ALTER TABLE sujetos
  ADD COLUMN IF NOT EXISTS anonimizado_at TIMESTAMPTZ NULL,
  ADD COLUMN IF NOT EXISTS anonimizado_por UUID NULL REFERENCES users(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS anonimizacion_motivo TEXT NULL;

CREATE INDEX IF NOT EXISTS ix_sujetos_anonimizado_por
  ON sujetos (anonimizado_por);

INSERT INTO app_schema_migrations (version) VALUES (22) ON CONFLICT DO NOTHING;

-- ============================================================================
-- ROLLBACK MANUAL (solo si se revierte v22 explícitamente):
--   DROP INDEX IF EXISTS ix_sujetos_anonimizado_por;
--   ALTER TABLE sujetos
--     DROP COLUMN IF EXISTS anonimizacion_motivo,
--     DROP COLUMN IF EXISTS anonimizado_por,
--     DROP COLUMN IF EXISTS anonimizado_at;
--   ALTER TABLE users
--     DROP COLUMN IF EXISTS password_changed_at;
--   DELETE FROM app_schema_migrations WHERE version = 22;
-- ============================================================================
