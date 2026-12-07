-- ============================================================================
-- ACREDITTIA — 26_remediacion_seguridad_y_esquema.sql
-- Migración 25 -> 26:
--   1. Valor 'matriz_cumplimiento' en reporte_tipo (autocommit)
--   2. sujetos.contrato_id nullable + índices únicos parciales sin contrato
--   3. Índice único case-insensitive en faenas(lower(nombre))
--   4. RLS (ENABLE + FORCE + p_tenant con app_is_admin() OR) en 7 tablas de
--      Certificación Laboral + plantilla_requisitos
--   5. fn_crear_faena_catalogo SECURITY DEFINER (sin fuga de app.is_admin)
--   6. Bypass seguro de DELETE en triggers v21 solo para reset de empresa demo
-- ============================================================================

ALTER TYPE reporte_tipo ADD VALUE IF NOT EXISTS 'matriz_cumplimiento';

ALTER TABLE public.sujetos ALTER COLUMN contrato_id DROP NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_sujetos_sin_contrato_rut
  ON public.sujetos (company_id, rut)
  WHERE contrato_id IS NULL AND tipo = 'trabajador' AND rut IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_sujetos_sin_contrato_patente
  ON public.sujetos (company_id, patente)
  WHERE contrato_id IS NULL AND tipo = 'equipo' AND patente IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_faenas_nombre_lower
  ON public.faenas (lower(nombre));

-- Las FK usadas a continuación ya están cubiertas por las PK e índices
-- de 01_esquema.sql, 09_certificacion_laboral.sql y 11_rag_pgvector.sql.
DO $rls$
DECLARE
  r record;
  predicado text;
BEGIN
  FOR r IN
    SELECT *
    FROM (VALUES
      ('periodos_laborales',
       'SELECT 1 FROM public.contratos c
         WHERE c.id = periodos_laborales.contrato_id
           AND c.company_id = public.app_company_id()'),

      ('contrato_requisitos_laborales',
       'SELECT 1 FROM public.contratos c
         WHERE c.id = contrato_requisitos_laborales.contrato_id
           AND c.company_id = public.app_company_id()'),

      ('contrato_usuarios_rol',
       'SELECT 1 FROM public.contratos c
         WHERE c.id = contrato_usuarios_rol.contrato_id
           AND c.company_id = public.app_company_id()'),

      ('periodo_documentos_requeridos',
       'SELECT 1 FROM public.periodos_laborales pl
          JOIN public.contratos c ON c.id = pl.contrato_id
         WHERE pl.id = periodo_documentos_requeridos.periodo_id
           AND c.company_id = public.app_company_id()'),

      ('periodo_documentos',
       'SELECT 1 FROM public.periodos_laborales pl
          JOIN public.contratos c ON c.id = pl.contrato_id
         WHERE pl.id = periodo_documentos.periodo_id
           AND c.company_id = public.app_company_id()'),

      ('periodo_documento_versiones',
       'SELECT 1 FROM public.periodo_documentos pd
          JOIN public.periodos_laborales pl ON pl.id = pd.periodo_id
          JOIN public.contratos c ON c.id = pl.contrato_id
         WHERE pd.id = periodo_documento_versiones.periodo_documento_id
           AND c.company_id = public.app_company_id()'),

      ('auditoria_documentos',
       'SELECT 1 FROM public.periodo_documentos pd
          JOIN public.periodos_laborales pl ON pl.id = pd.periodo_id
          JOIN public.contratos c ON c.id = pl.contrato_id
         WHERE pd.id = auditoria_documentos.periodo_documento_id
           AND c.company_id = public.app_company_id()'),

      ('plantilla_requisitos',
       'SELECT 1 FROM public.plantillas p
         WHERE p.id = plantilla_requisitos.plantilla_id
           AND p.company_id = public.app_company_id()')
    ) AS politicas(tabla, consulta)
  LOOP
    IF to_regclass(format('public.%I', r.tabla)) IS NULL THEN
      CONTINUE;
    END IF;
    predicado := format('public.app_is_admin() OR (EXISTS (%s))', r.consulta);
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', r.tabla);
    EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', r.tabla);
    EXECUTE format('DROP POLICY IF EXISTS p_tenant ON public.%I', r.tabla);
    EXECUTE format(
      'CREATE POLICY p_tenant ON public.%I FOR ALL USING (%s) WITH CHECK (%s)',
      r.tabla, predicado, predicado
    );
  END LOOP;
END
$rls$;

-- Crear la función y restringir su ACL en la misma sentencia también en psql.
DO $$
BEGIN
  CREATE OR REPLACE FUNCTION public.fn_crear_faena_catalogo(
    p_nombre text,
    p_mandante text,
    p_grupo text DEFAULT 'Otra',
    p_region text DEFAULT NULL,
    p_sector text DEFAULT 'mineria'
  ) RETURNS uuid
  LANGUAGE plpgsql
  SECURITY DEFINER
  SET search_path = public, pg_temp
  AS $faena$
  DECLARE
    v_id uuid;
    v_prev_admin text;
  BEGIN
    IF NULLIF(trim(p_nombre), '') IS NULL OR NULLIF(trim(p_mandante), '') IS NULL THEN
      RAISE EXCEPTION 'Nombre y mandante son obligatorios' USING ERRCODE = '22023';
    END IF;

    SELECT f.id INTO v_id
    FROM public.faenas f
    WHERE lower(f.nombre) = lower(trim(p_nombre));

    IF FOUND THEN
      RETURN v_id;
    END IF;

    -- p_catalogo_write exige app_is_admin() incluso al dueño con FORCE RLS.
    -- Se usa set_config (en lugar de SET app.is_admin en cabecera) para ser
    -- compatible con PostgreSQL gestionado sin superusuario (Azure/RDS/Cloud SQL).
    v_prev_admin := coalesce(nullif(current_setting('app.is_admin', true), ''), 'false');
    PERFORM set_config('app.is_admin', 'true', true);
    BEGIN
      INSERT INTO public.faenas (nombre, mandante, grupo, region, sector)
      VALUES (
        trim(p_nombre),
        trim(p_mandante),
        coalesce(nullif(trim(p_grupo), ''), 'Otra'),
        nullif(trim(p_region), ''),
        coalesce(nullif(trim(p_sector), ''), 'mineria')
      )
      ON CONFLICT DO NOTHING
      RETURNING id INTO v_id;
    EXCEPTION WHEN OTHERS THEN
      PERFORM set_config('app.is_admin', v_prev_admin, true);
      RAISE;
    END;
    PERFORM set_config('app.is_admin', v_prev_admin, true);

    IF v_id IS NOT NULL THEN
      RETURN v_id;
    END IF;

    SELECT f.id INTO v_id
    FROM public.faenas f
    WHERE lower(f.nombre) = lower(trim(p_nombre));

    IF NOT FOUND THEN
      RAISE EXCEPTION 'El catálogo cambió durante la creación de la faena; reintente la transacción'
        USING ERRCODE = '40001';
    END IF;

    RETURN v_id;
  END
  $faena$;

  REVOKE ALL ON FUNCTION public.fn_crear_faena_catalogo(TEXT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'acredittia_app') THEN
    GRANT EXECUTE ON FUNCTION public.fn_crear_faena_catalogo(TEXT, TEXT, TEXT, TEXT, TEXT) TO acredittia_app;
  END IF;
END
$$;

CREATE OR REPLACE FUNCTION public.fn_demo_reset_permite_delete(v_company_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
  SELECT v_company_id IS NOT NULL
     AND current_setting('app.demo_reset_company_id', true) = v_company_id::text
     AND EXISTS (
       SELECT 1 FROM public.companies
       WHERE id = v_company_id AND es_demo = TRUE
     );
$$;

-- 1/5: documento_archivos (usa OLD.company_id directo; sujetos.contrato_id puede ser NULL)
CREATE OR REPLACE FUNCTION public.fn_documento_archivos_fixity_inmutable()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_estado_plat text;
  v_contrato_estado public.contrato_estado;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF OLD.sha256 IS NOT NULL AND NEW.sha256 IS DISTINCT FROM OLD.sha256 THEN
      RAISE EXCEPTION 'sha256 de documento_archivos es inmutable' USING ERRCODE = '55000';
    END IF;
    IF NEW.blob_path IS DISTINCT FROM OLD.blob_path THEN
      RAISE EXCEPTION 'blob_path de documento_archivos es inmutable' USING ERRCODE = '55000';
    END IF;
    IF OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS NULL THEN
      RAISE EXCEPTION 'No se puede revertir soft-delete de documento_archivos'
        USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
  END IF;

  IF TG_OP = 'DELETE' THEN
    IF public.fn_demo_reset_permite_delete(OLD.company_id) THEN
      RETURN OLD;
    END IF;

    SELECT d.estado_plataforma, c.estado
      INTO v_estado_plat, v_contrato_estado
    FROM public.documentos d
    LEFT JOIN public.sujetos s ON s.id = d.sujeto_id
    LEFT JOIN public.contratos c ON c.id = COALESCE(d.contrato_id, s.contrato_id)
    WHERE d.id = OLD.documento_id;

    IF v_estado_plat = 'subido' OR v_contrato_estado = 'terminado' THEN
      RAISE EXCEPTION 'Archivo bloqueado por estado_plataforma subido o contrato terminado'
        USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
  END IF;
  RETURN NULL;
END
$$;

-- 2/5: auditoria_documentos
CREATE OR REPLACE FUNCTION public.fn_auditoria_documentos_inmutable()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_company_id uuid;
  v_per_estado public.periodo_estado;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    RAISE EXCEPTION 'auditoria_documentos es de sólo inserción (append-only)'
      USING ERRCODE = '55000';
  END IF;

  IF TG_OP = 'DELETE' THEN
    SELECT c.company_id, pl.estado INTO v_company_id, v_per_estado
    FROM public.periodo_documentos pd
    JOIN public.periodos_laborales pl ON pl.id = pd.periodo_id
    JOIN public.contratos c ON c.id = pl.contrato_id
    WHERE pd.id = OLD.periodo_documento_id;

    IF public.fn_demo_reset_permite_delete(v_company_id) THEN
      RETURN OLD;
    END IF;

    IF v_per_estado = 'cerrado' THEN
      RAISE EXCEPTION 'No se puede eliminar auditoria_documentos de un período cerrado'
        USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
  END IF;
  RETURN NULL;
END
$$;

-- 3/5: periodo_documento_versiones
CREATE OR REPLACE FUNCTION public.fn_periodo_doc_versiones_inmutable()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_company_id uuid;
  v_doc_estado public.periodo_doc_estado;
  v_per_estado public.periodo_estado;
BEGIN
  SELECT c.company_id, pd.estado, pl.estado
    INTO v_company_id, v_doc_estado, v_per_estado
  FROM public.periodo_documentos pd
  JOIN public.periodos_laborales pl ON pl.id = pd.periodo_id
  JOIN public.contratos c ON c.id = pl.contrato_id
  WHERE pd.id = OLD.periodo_documento_id;

  IF TG_OP = 'DELETE' THEN
    IF public.fn_demo_reset_permite_delete(v_company_id) THEN
      RETURN OLD;
    END IF;
    IF v_per_estado = 'cerrado' OR v_doc_estado = 'aprobado' THEN
      RAISE EXCEPTION 'Versión bloqueada en período cerrado o documento aprobado'
        USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
  END IF;

  IF TG_OP = 'UPDATE' THEN
    -- Permitir FK ON DELETE SET NULL sobre subido_por / revisado_por.
    IF (NEW.subido_por IS NULL OR NEW.subido_por IS NOT DISTINCT FROM OLD.subido_por)
       AND (NEW.revisado_por IS NULL OR NEW.revisado_por IS NOT DISTINCT FROM OLD.revisado_por)
       AND (NEW.subido_por IS DISTINCT FROM OLD.subido_por
            OR NEW.revisado_por IS DISTINCT FROM OLD.revisado_por)
       AND (to_jsonb(NEW) - 'subido_por' - 'revisado_por')
         = (to_jsonb(OLD) - 'subido_por' - 'revisado_por') THEN
      RETURN NEW;
    END IF;

    IF v_per_estado = 'cerrado' THEN
      RAISE EXCEPTION 'periodo_documento_versiones es inmutable en período cerrado'
        USING ERRCODE = '55000';
    END IF;

    IF (OLD.abierto_por_adc OR OLD.estado = 'aprobado') AND (
         NEW.archivo_url IS DISTINCT FROM OLD.archivo_url
      OR NEW.blob_path IS DISTINCT FROM OLD.blob_path
      OR NEW.sha256 IS DISTINCT FROM OLD.sha256
      OR NEW.hash_alg IS DISTINCT FROM OLD.hash_alg
      OR NEW.size_bytes IS DISTINCT FROM OLD.size_bytes
      OR NEW.version IS DISTINCT FROM OLD.version
    ) THEN
      RAISE EXCEPTION 'Contenido binario de versión abierta por ADC o aprobada es inmutable'
        USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
  END IF;
  RETURN NULL;
END
$$;

-- 4/5: periodos_laborales
CREATE OR REPLACE FUNCTION public.fn_periodos_laborales_cerrados_inmutable()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_company_id uuid;
BEGIN
  IF TG_OP = 'DELETE' THEN
    SELECT c.company_id INTO v_company_id
    FROM public.contratos c WHERE c.id = OLD.contrato_id;

    IF public.fn_demo_reset_permite_delete(v_company_id) THEN
      RETURN OLD;
    END IF;
  END IF;

  IF OLD.estado = 'cerrado' THEN
    IF TG_OP = 'UPDATE' AND OLD.cerrado_por IS NOT NULL AND NEW.cerrado_por IS NULL
       AND (to_jsonb(NEW) - 'cerrado_por') = (to_jsonb(OLD) - 'cerrado_por') THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Un período laboral cerrado es inmutable' USING ERRCODE = '55000';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$$;

-- 5/5: periodo_documentos
CREATE OR REPLACE FUNCTION public.fn_periodo_documentos_cerrados_inmutable()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_company_id uuid;
  v_per_estado public.periodo_estado;
BEGIN
  SELECT c.company_id, pl.estado INTO v_company_id, v_per_estado
  FROM public.periodos_laborales pl
  JOIN public.contratos c ON c.id = pl.contrato_id
  WHERE pl.id = OLD.periodo_id;

  IF TG_OP = 'DELETE' THEN
    IF public.fn_demo_reset_permite_delete(v_company_id) THEN
      RETURN OLD;
    END IF;
  END IF;

  IF v_per_estado = 'cerrado' THEN
    IF TG_OP = 'UPDATE' AND OLD.cargado_por IS NOT NULL AND NEW.cargado_por IS NULL
       AND (to_jsonb(NEW) - 'cargado_por') = (to_jsonb(OLD) - 'cargado_por') THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'periodo_documentos es inmutable en período cerrado'
      USING ERRCODE = '55000';
  END IF;
  RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$$;

DROP TRIGGER IF EXISTS trg_documento_archivos_fixity_inmutable ON public.documento_archivos;
CREATE TRIGGER trg_documento_archivos_fixity_inmutable
  BEFORE UPDATE OR DELETE ON public.documento_archivos
  FOR EACH ROW EXECUTE FUNCTION public.fn_documento_archivos_fixity_inmutable();

DROP TRIGGER IF EXISTS trg_auditoria_documentos_inmutable ON public.auditoria_documentos;
CREATE TRIGGER trg_auditoria_documentos_inmutable
  BEFORE UPDATE OR DELETE ON public.auditoria_documentos
  FOR EACH ROW EXECUTE FUNCTION public.fn_auditoria_documentos_inmutable();

DROP TRIGGER IF EXISTS trg_periodo_doc_versiones_inmutable ON public.periodo_documento_versiones;
CREATE TRIGGER trg_periodo_doc_versiones_inmutable
  BEFORE UPDATE OR DELETE ON public.periodo_documento_versiones
  FOR EACH ROW EXECUTE FUNCTION public.fn_periodo_doc_versiones_inmutable();

DROP TRIGGER IF EXISTS trg_periodos_laborales_cerrados_inmutable ON public.periodos_laborales;
CREATE TRIGGER trg_periodos_laborales_cerrados_inmutable
  BEFORE UPDATE OR DELETE ON public.periodos_laborales
  FOR EACH ROW EXECUTE FUNCTION public.fn_periodos_laborales_cerrados_inmutable();

DROP TRIGGER IF EXISTS trg_periodo_documentos_cerrados_inmutable ON public.periodo_documentos;
CREATE TRIGGER trg_periodo_documentos_cerrados_inmutable
  BEFORE UPDATE OR DELETE ON public.periodo_documentos
  FOR EACH ROW EXECUTE FUNCTION public.fn_periodo_documentos_cerrados_inmutable();

INSERT INTO app_schema_migrations (version) VALUES (26) ON CONFLICT DO NOTHING;

-- ============================================================================
-- ROLLBACK MANUAL. Ejecutar con psql desde modelo_datos, con escritores detenidos.
-- El esquema v25 del repositorio ya admite contrato_id NULL desde 01 y el
-- valor matriz_cumplimiento desde 06. Ambos se conservan junto con sus datos.
--
-- \set ON_ERROR_STOP on
-- BEGIN;
-- \i 21_integridad_inmutabilidad.sql
-- DO $rollback$
-- DECLARE t text;
-- BEGIN
--   FOREACH t IN ARRAY ARRAY[
--     'periodos_laborales', 'contrato_requisitos_laborales', 'contrato_usuarios_rol',
--     'periodo_documentos_requeridos', 'periodo_documentos',
--     'periodo_documento_versiones', 'auditoria_documentos', 'plantilla_requisitos'
--   ] LOOP
--     EXECUTE format('DROP POLICY IF EXISTS p_tenant ON public.%I', t);
--     EXECUTE format('ALTER TABLE public.%I NO FORCE ROW LEVEL SECURITY', t);
--     EXECUTE format('ALTER TABLE public.%I DISABLE ROW LEVEL SECURITY', t);
--   END LOOP;
-- END
-- $rollback$;
-- DROP FUNCTION IF EXISTS public.fn_demo_reset_permite_delete(uuid);
-- DROP FUNCTION IF EXISTS public.fn_crear_faena_catalogo(text, text, text, text, text);
-- DROP INDEX IF EXISTS public.ux_faenas_nombre_lower;
-- DROP INDEX IF EXISTS public.ux_sujetos_sin_contrato_rut;
-- DROP INDEX IF EXISTS public.ux_sujetos_sin_contrato_patente;
-- DELETE FROM public.app_schema_migrations WHERE version = 26;
-- COMMIT;
-- ============================================================================
