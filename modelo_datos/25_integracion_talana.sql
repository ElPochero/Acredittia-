-- ============================================================================
-- ACREDITTIA — 25_integracion_talana.sql
-- Agrega el valor 'talana' al enum integracion_tipo para el conector Talana RR.HH.
-- Idempotente y compatible con ejecuciones repetidas.
-- ============================================================================

ALTER TYPE integracion_tipo ADD VALUE IF NOT EXISTS 'talana';

INSERT INTO app_schema_migrations (version) VALUES (25) ON CONFLICT DO NOTHING;

-- ============================================================================
-- ROLLBACK MANUAL (PostgreSQL no permite DROP VALUE directo de un enum):
-- 1. Eliminar integraciones de tipo 'talana':
--    DELETE FROM integraciones WHERE tipo = 'talana';
-- 2. Eliminar registro de migración:
--    DELETE FROM app_schema_migrations WHERE version = 25;
-- 3. (Opcional) Recrear el tipo integracion_tipo sin 'talana' y reasignar columna.
-- ============================================================================
