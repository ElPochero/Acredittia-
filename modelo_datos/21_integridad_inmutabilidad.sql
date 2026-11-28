-- ============================================================================
-- ACREDITTIA — 21_integridad_inmutabilidad.sql
-- Fixity SHA-256 server-side y soft-delete de archivos para trazabilidad
-- e inmutabilidad post-aprobación/cierre.
-- ============================================================================

-- 1. documento_archivos: hash SHA-256 y soft-delete con trazabilidad de actor
ALTER TABLE documento_archivos
  ADD COLUMN IF NOT EXISTS sha256     VARCHAR(64) NULL,
  ADD COLUMN IF NOT EXISTS hash_alg   VARCHAR(16) NOT NULL DEFAULT 'sha256',
  ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ NULL,
  ADD COLUMN IF NOT EXISTS deleted_by UUID NULL REFERENCES users(id) ON DELETE SET NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_documento_archivos_sha256_hex'
      AND conrelid = 'documento_archivos'::regclass
  ) THEN
    ALTER TABLE documento_archivos
      ADD CONSTRAINT chk_documento_archivos_sha256_hex
      CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$');
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_documento_archivos_deleted_by
  ON documento_archivos (deleted_by);
CREATE INDEX IF NOT EXISTS ix_documento_archivos_company_sha256
  ON documento_archivos (company_id, sha256);
CREATE INDEX IF NOT EXISTS ix_documento_archivos_activos
  ON documento_archivos (documento_id) WHERE deleted_at IS NULL;

-- 2. periodo_documentos: referencia a blob real, hash SHA-256 y tamaño
ALTER TABLE periodo_documentos
  ADD COLUMN IF NOT EXISTS blob_path  TEXT NULL,
  ADD COLUMN IF NOT EXISTS sha256     VARCHAR(64) NULL,
  ADD COLUMN IF NOT EXISTS hash_alg   VARCHAR(16) NOT NULL DEFAULT 'sha256',
  ADD COLUMN IF NOT EXISTS size_bytes BIGINT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_periodo_documentos_sha256_hex'
      AND conrelid = 'periodo_documentos'::regclass
  ) THEN
    ALTER TABLE periodo_documentos
      ADD CONSTRAINT chk_periodo_documentos_sha256_hex
      CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$');
  END IF;
END $$;

-- 3. periodo_documento_versiones: referencia a blob real, hash SHA-256 y tamaño
ALTER TABLE periodo_documento_versiones
  ADD COLUMN IF NOT EXISTS blob_path  TEXT NULL,
  ADD COLUMN IF NOT EXISTS sha256     VARCHAR(64) NULL,
  ADD COLUMN IF NOT EXISTS hash_alg   VARCHAR(16) NOT NULL DEFAULT 'sha256',
  ADD COLUMN IF NOT EXISTS size_bytes BIGINT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_periodo_doc_versiones_sha256_hex'
      AND conrelid = 'periodo_documento_versiones'::regclass
  ) THEN
    ALTER TABLE periodo_documento_versiones
      ADD CONSTRAINT chk_periodo_doc_versiones_sha256_hex
      CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$');
  END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_periodo_doc_versiones_blob_path
  ON periodo_documento_versiones (blob_path) WHERE blob_path IS NOT NULL;

-- 4. Triggers de inmutabilidad (defensa en profundidad)
CREATE OR REPLACE FUNCTION fn_documento_archivos_fixity_inmutable() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_estado_plat TEXT;
  v_contrato_estado contrato_estado;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF OLD.sha256 IS NOT NULL AND NEW.sha256 IS DISTINCT FROM OLD.sha256 THEN
      RAISE EXCEPTION 'sha256 de documento_archivos es inmutable' USING ERRCODE = '55000';
    END IF;
    IF NEW.blob_path IS DISTINCT FROM OLD.blob_path THEN
      RAISE EXCEPTION 'blob_path de documento_archivos es inmutable' USING ERRCODE = '55000';
    END IF;
    IF OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS NULL THEN
      RAISE EXCEPTION 'No se puede revertir soft-delete de documento_archivos' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
  END IF;

  IF TG_OP = 'DELETE' THEN
    SELECT d.estado_plataforma, c.estado
      INTO v_estado_plat, v_contrato_estado
    FROM documentos d
    LEFT JOIN sujetos s ON s.id = d.sujeto_id
    LEFT JOIN contratos c ON c.id = COALESCE(d.contrato_id, s.contrato_id)
    WHERE d.id = OLD.documento_id;

    IF v_estado_plat = 'subido' OR v_contrato_estado = 'terminado' THEN
      RAISE EXCEPTION 'Archivo bloqueado por estado_plataforma subido o contrato terminado' USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
  END IF;
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS trg_documento_archivos_fixity_inmutable ON documento_archivos;
CREATE TRIGGER trg_documento_archivos_fixity_inmutable
  BEFORE UPDATE OR DELETE ON documento_archivos
  FOR EACH ROW EXECUTE FUNCTION fn_documento_archivos_fixity_inmutable();

CREATE OR REPLACE FUNCTION fn_auditoria_documentos_inmutable() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_per_estado periodo_estado;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    RAISE EXCEPTION 'auditoria_documentos es de sólo inserción (append-only)' USING ERRCODE = '55000';
  END IF;
  IF TG_OP = 'DELETE' THEN
    SELECT pl.estado INTO v_per_estado
    FROM periodo_documentos pd
    JOIN periodos_laborales pl ON pl.id = pd.periodo_id
    WHERE pd.id = OLD.periodo_documento_id;
    IF v_per_estado = 'cerrado' THEN
      RAISE EXCEPTION 'No se puede eliminar auditoria_documentos de un período cerrado' USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
  END IF;
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS trg_auditoria_documentos_inmutable ON auditoria_documentos;
CREATE TRIGGER trg_auditoria_documentos_inmutable
  BEFORE UPDATE OR DELETE ON auditoria_documentos
  FOR EACH ROW EXECUTE FUNCTION fn_auditoria_documentos_inmutable();

CREATE OR REPLACE FUNCTION fn_periodo_doc_versiones_inmutable() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_doc_estado periodo_doc_estado;
  v_per_estado periodo_estado;
BEGIN
  SELECT pd.estado, pl.estado INTO v_doc_estado, v_per_estado
  FROM periodo_documentos pd
  JOIN periodos_laborales pl ON pl.id = pd.periodo_id
  WHERE pd.id = OLD.periodo_documento_id;

  IF TG_OP = 'DELETE' THEN
    IF v_per_estado = 'cerrado' OR v_doc_estado = 'aprobado' THEN
      RAISE EXCEPTION 'Versión bloqueada en período cerrado o documento aprobado' USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
  END IF;

  IF TG_OP = 'UPDATE' THEN
    -- Permitir FK ON DELETE SET NULL sobre subido_por / revisado_por
    IF (NEW.subido_por IS NULL OR NEW.revisado_por IS NULL)
       AND NEW.periodo_documento_id = OLD.periodo_documento_id
       AND NEW.version = OLD.version
       AND NEW.archivo_url IS NOT DISTINCT FROM OLD.archivo_url
       AND NEW.blob_path IS NOT DISTINCT FROM OLD.blob_path
       AND NEW.sha256 IS NOT DISTINCT FROM OLD.sha256
       AND NEW.size_bytes IS NOT DISTINCT FROM OLD.size_bytes
       AND NEW.estado = OLD.estado
       AND NEW.observacion IS NOT DISTINCT FROM OLD.observacion
       AND NEW.abierto_por_adc = OLD.abierto_por_adc THEN
      RETURN NEW;
    END IF;

    IF v_per_estado = 'cerrado' THEN
      RAISE EXCEPTION 'periodo_documento_versiones es inmutable en período cerrado' USING ERRCODE = '55000';
    END IF;

    IF (OLD.abierto_por_adc = TRUE OR OLD.estado = 'aprobado') AND (
         NEW.archivo_url IS DISTINCT FROM OLD.archivo_url
      OR NEW.blob_path IS DISTINCT FROM OLD.blob_path
      OR NEW.sha256 IS DISTINCT FROM OLD.sha256
      OR NEW.size_bytes IS DISTINCT FROM OLD.size_bytes
      OR NEW.version IS DISTINCT FROM OLD.version
    ) THEN
      RAISE EXCEPTION 'Contenido binario de versión abierta por ADC o aprobada es inmutable' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
  END IF;
  RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS trg_periodo_doc_versiones_inmutable ON periodo_documento_versiones;
CREATE TRIGGER trg_periodo_doc_versiones_inmutable
  BEFORE UPDATE OR DELETE ON periodo_documento_versiones
  FOR EACH ROW EXECUTE FUNCTION fn_periodo_doc_versiones_inmutable();

CREATE OR REPLACE FUNCTION fn_periodos_laborales_cerrados_inmutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.estado = 'cerrado' THEN
    IF TG_OP = 'UPDATE' AND NEW.cerrado_por IS NULL AND OLD.cerrado_por IS NOT NULL
       AND NEW.nombre = OLD.nombre AND NEW.estado = OLD.estado
       AND NEW.nomina_snapshot IS NOT DISTINCT FROM OLD.nomina_snapshot THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Un período laboral cerrado es inmutable' USING ERRCODE = '55000';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;

DROP TRIGGER IF EXISTS trg_periodos_laborales_cerrados_inmutable ON periodos_laborales;
CREATE TRIGGER trg_periodos_laborales_cerrados_inmutable
  BEFORE UPDATE OR DELETE ON periodos_laborales
  FOR EACH ROW EXECUTE FUNCTION fn_periodos_laborales_cerrados_inmutable();

CREATE OR REPLACE FUNCTION fn_periodo_documentos_cerrados_inmutable() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  v_per_estado periodo_estado;
BEGIN
  SELECT estado INTO v_per_estado FROM periodos_laborales WHERE id = OLD.periodo_id;
  IF v_per_estado = 'cerrado' THEN
    IF TG_OP = 'UPDATE' AND NEW.cargado_por IS NULL AND OLD.cargado_por IS NOT NULL
       AND NEW.estado = OLD.estado AND NEW.archivo_url IS NOT DISTINCT FROM OLD.archivo_url
       AND NEW.blob_path IS NOT DISTINCT FROM OLD.blob_path AND NEW.sha256 IS NOT DISTINCT FROM OLD.sha256 THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'periodo_documentos es inmutable en período cerrado' USING ERRCODE = '55000';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;

DROP TRIGGER IF EXISTS trg_periodo_documentos_cerrados_inmutable ON periodo_documentos;
CREATE TRIGGER trg_periodo_documentos_cerrados_inmutable
  BEFORE UPDATE OR DELETE ON periodo_documentos
  FOR EACH ROW EXECUTE FUNCTION fn_periodo_documentos_cerrados_inmutable();

INSERT INTO app_schema_migrations (version) VALUES (21) ON CONFLICT DO NOTHING;

-- ============================================================================
-- ROLLBACK MANUAL (solo si se revierte v21 explícitamente):
--   DROP TRIGGER IF EXISTS trg_periodo_documentos_cerrados_inmutable ON periodo_documentos;
--   DROP FUNCTION IF EXISTS fn_periodo_documentos_cerrados_inmutable();
--   DROP TRIGGER IF EXISTS trg_periodos_laborales_cerrados_inmutable ON periodos_laborales;
--   DROP FUNCTION IF EXISTS fn_periodos_laborales_cerrados_inmutable();
--   DROP TRIGGER IF EXISTS trg_periodo_doc_versiones_inmutable ON periodo_documento_versiones;
--   DROP FUNCTION IF EXISTS fn_periodo_doc_versiones_inmutable();
--   DROP TRIGGER IF EXISTS trg_auditoria_documentos_inmutable ON auditoria_documentos;
--   DROP FUNCTION IF EXISTS fn_auditoria_documentos_inmutable();
--   DROP TRIGGER IF EXISTS trg_documento_archivos_fixity_inmutable ON documento_archivos;
--   DROP FUNCTION IF EXISTS fn_documento_archivos_fixity_inmutable();
--   DROP INDEX IF EXISTS uq_periodo_doc_versiones_blob_path;
--   ALTER TABLE periodo_documento_versiones
--     DROP CONSTRAINT IF EXISTS chk_periodo_doc_versiones_sha256_hex,
--     DROP COLUMN IF EXISTS size_bytes,
--     DROP COLUMN IF EXISTS hash_alg,
--     DROP COLUMN IF EXISTS sha256,
--     DROP COLUMN IF EXISTS blob_path;
--   ALTER TABLE periodo_documentos
--     DROP CONSTRAINT IF EXISTS chk_periodo_documentos_sha256_hex,
--     DROP COLUMN IF EXISTS size_bytes,
--     DROP COLUMN IF EXISTS hash_alg,
--     DROP COLUMN IF EXISTS sha256,
--     DROP COLUMN IF EXISTS blob_path;
--   DROP INDEX IF EXISTS ix_documento_archivos_activos;
--   DROP INDEX IF EXISTS ix_documento_archivos_company_sha256;
--   DROP INDEX IF EXISTS ix_documento_archivos_deleted_by;
--   ALTER TABLE documento_archivos
--     DROP CONSTRAINT IF EXISTS chk_documento_archivos_sha256_hex,
--     DROP COLUMN IF EXISTS deleted_by,
--     DROP COLUMN IF EXISTS deleted_at,
--     DROP COLUMN IF EXISTS hash_alg,
--     DROP COLUMN IF EXISTS sha256;
--   DELETE FROM app_schema_migrations WHERE version = 21;
-- ============================================================================
