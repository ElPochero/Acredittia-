-- ============================================================================
-- ACREDITTIA — 24_plantillas_contrato.sql
-- Fase 5:
--   `companies.plantillas_config`: plantillas reutilizables de requisitos
--   creadas por la empresa para instanciar contratos (empresa/personal/equipo/emsipor).
-- ============================================================================

ALTER TABLE companies
  ADD COLUMN IF NOT EXISTS plantillas_config JSONB NOT NULL DEFAULT '[]'::jsonb;

INSERT INTO app_schema_migrations (version) VALUES (24) ON CONFLICT DO NOTHING;

-- ============================================================================
-- ROLLBACK MANUAL (solo si se revierte v24 explícitamente):
--   ALTER TABLE companies
--     DROP COLUMN IF EXISTS plantillas_config;
--   DELETE FROM app_schema_migrations WHERE version = 24;
-- ============================================================================
