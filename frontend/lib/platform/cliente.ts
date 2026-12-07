/**

 * Funciones del cliente API, un objeto por módulo del backend (v1.1).

 *

 * Se importa entero para no colisionar con los nombres de las pantallas:

 *

 * ```ts

 * import * as Api from "@/lib/platform/cliente";

 * const pagina = await Api.contratos.listar({ page_size: 100 });

 * const filas  = await Api.lista(Api.contratos.listar());   // solo los items

 * ```

 *

 * Convenciones:

 * - Todo listado devuelve `Pagina<T>`; los conjuntos cerrados, `Conjunto<T>`.

 * - Los `editar*` van por `patch()`, que no emite la petición si no hay cambios

 *   (el backend responde 400 `SIN_CAMBIOS`).

 * - Los módulos que el frontend todavía no cubre con pantallas (cargos,

 *   personas, calendario, reportes, integraciones, plataformas, credenciales)

 *   están igualmente aquí, con sus tipos, para que quien haga esas pantallas no

 *   tenga que escribir el cliente.

 */

import { api, descargarBlob, patch, subirBlob, type Query } from "./api";

import type {

  AcreditacionesEstado, ActividadFila, AdminStats, AgentesContrato, Alerta, AlertaPatch,
  RespuestaRequisitosTerreno, UnidadNegocioDetalle, UnidadNegocioNivel, RespuestaUnidadNegocio,
  AlertasIaDetalle, AlertasIaPayload,

  Ambito, ArchivoConfirmado, CategoriaEvento, ChecklistSujeto, Conjunto,

  Contrato, ContratoCreado, ContratoIn, ContratoPatch, Credencial,

  CumplimientoContrato, Documento, DocumentoFila, DownloadUrl, Ejemplo, Empresa,

  EmpresaDetalle, EquipoIn, EquipoPatch, EstadoAcceso, Eventos, Faena,

  FaenaAdmin, FaenaAgrupada, FaenaDetalle, MandanteAgrupado, Integracion, JobEncolado, Kpis, LicenciaInterna,

  Matriz, OlvidoPassword, Pagina, ParamsAlertas, ParamsDocumentos, ParamsEquipos,

  ParamsPagina, ParamsPersonal, PerfilActualizado, Persona, PlantillaAdmin,

  PlantillaRequisito, PlataformaContrato, PlataformaFaena, ProximoVencimiento,

  Proveedor, Cargo, CargoIn, CargoPatch, Reporte, ReporteProgramado, ReportesResumen,

  RequisitoFila, RequisitoTerreno, RequisitosCargo, ResetDemo, ResumenAlertas,

  Revision, RecursoExport, Sesion, Sujeto, SujetoCreado, SujetoDetalle,

  SyncLog, Tendencia, TipoRequisito, TipoReporte, Tokens, TrabajadorIn, TrabajadorPatch, WebhookEstado,

  Rol, Usuario, UsuarioEmpresa, Exportacion, Periodo, UploadUrl,  PeriodoLaboral, PeriodoDocumentoRequerido, PeriodoDocumento, AuditoriaDocumento, ContratoCertificacionLaboral, ContratoRequisitoLaboral, NominaPeriodoRespuesta, TrazabilidadEvento, PeriodoDocumentoVersionItem, MisPendientesRrhhRespuesta,

  EstadoPeriodoDoc, MatrizCumplimientoData, MatrizSujeto, MatrizRequisito,
  HojaCalculoRespuesta, HojaCalculoTab, EventoCalendario,

  CumplimientoDashboardData, LimContrato, ArbolExportacion, EstructuraExport,

  SeccionExport,

} from "./tipos";



export * from "./api";

export type * from "./tipos";



/** Los `ParamsPagina` y los filtros viajan tal cual como query. */

const q = (p?: object): Query => (p ?? {}) as Query;



// ============================================================================

// §1 — auth

// ============================================================================

const olvidoPassword = (email: string) =>
  api<OlvidoPassword>("/auth/password/forgot", { body: { email } });

export const auth = {

  login: (email: string, password: string) =>

    api<Sesion>("/auth/login", { body: { email, password } }),



  register: (body: { empresa: string; rut: string; email: string; password: string }) =>

    api<{ ok: boolean; company_id: string; message?: string }>(

      "/auth/register", { body }),



  refresh: (refresh_token: string) =>

    api<Tokens>("/auth/refresh", { body: { refresh_token } }),



  logout: (refresh_token?: string) =>

    api<{ ok: boolean }>("/auth/logout", { body: refresh_token ? { refresh_token } : {} }),



  me: () => api<Usuario>("/auth/me"),



  /** Cambiar `password` exige `password_actual`; `refresh_token` salva la sesión. */

  editarMe: (cambios: {

    nombre?: string; email?: string; password?: string;

    password_actual?: string; refresh_token?: string;

  }) => patch<PerfilActualizado>("/auth/me", cambios),



  /** Responde siempre 200, exista o no la cuenta. */

  olvidoPassword,
  olvidePassword: olvidoPassword,



  /** Revoca todos los refresh tokens: después hay que volver a hacer login. */

  resetPassword: (token: string, password: string) =>

    api<{ ok: boolean; sesiones_cerradas: number; message: string }>(

      "/auth/password/reset", { body: { token, password } }),

};



// ============================================================================

// §2 — admin (back-office de la plataforma)

// ============================================================================

export const admin = {

  empresas: (params?: ParamsPagina & { status?: string; es_demo?: boolean }) =>

    api<Pagina<Empresa>>("/admin/companies", { query: q(params) }),



  empresa: (id: string) => api<EmpresaDetalle>(`/admin/companies/${id}`),



  aprobar: (id: string) =>

    api<Empresa>(`/admin/companies/${id}/approve`, { method: "POST", body: {} }),



  rechazar: (id: string, reason: string) =>

    api<Empresa>(`/admin/companies/${id}/reject`, { body: { reason } }),



  /** 409 `NO_ES_DEMO` si la empresa no lo es. La actividad NO se borra. */

  resetDemo: (id: string) =>

    api<ResetDemo>(`/admin/companies/${id}/reset-demo`, { method: "POST", body: {} }),



  stats: () => api<AdminStats>("/admin/stats"),



  crearFaena: (body: Partial<FaenaAdmin> & { nombre: string; mandante: string }) =>

    api<FaenaAdmin>("/admin/faenas", { body }),



  editarFaena: (id: string, cambios: Partial<FaenaAdmin>) =>

    patch<FaenaAdmin>(`/admin/faenas/${id}`, cambios),



  crearPlataformaFaena: (faenaId: string, body: {

    nombre: string; descripcion?: string | null; url?: string | null;

    nota?: string | null; orden?: number;

  }) => api<PlataformaFaena>(`/admin/faenas/${faenaId}/plataformas`, { body }),



  /** A diferencia de `/requisitos/templates`, incluye las inactivas. */

  plantillas: (params?: ParamsPagina & {

    ambito?: Ambito; faena_id?: string; activo?: boolean;

  }) => api<Pagina<PlantillaAdmin>>("/admin/requisitos/templates", { query: q(params) }),



  crearPlantilla: (body: Partial<PlantillaAdmin> & { ambito: Ambito; titulo: string }) =>

    api<PlantillaAdmin>("/admin/requisitos/templates", { body }),



  editarPlantilla: (id: string, cambios: Partial<PlantillaAdmin>) =>

    patch<PlantillaAdmin>(`/admin/requisitos/templates/${id}`, cambios),



  /** Borrado en blando (`activo=false`): no toca los documentos instanciados. */

  eliminarPlantilla: (id: string) =>

    api<PlantillaAdmin & { ok: boolean }>(

      `/admin/requisitos/templates/${id}`, { method: "DELETE" }),



  cargosBase: (params?: ParamsPagina & {

    categoria?: string; requiere_emsipor?: boolean; activo?: boolean;

  }) => api<Pagina<Cargo>>("/admin/cargos", { query: q(params) }),



  crearCargoBase: (body: CargoIn) => api<Cargo>("/admin/cargos", { body }),



  editarCargoBase: (id: string, cambios: CargoPatch) =>

    patch<Cargo>(`/admin/cargos/${id}`, cambios),



  eliminarCargoBase: (id: string) =>

    api<{ ok: boolean }>(`/admin/cargos/${id}`, { method: "DELETE" }),



  planes: (params?: ParamsPagina & { activo?: boolean }) =>

    api<Pagina<Record<string, unknown>>>("/admin/planes", { query: q(params) }),

};



// ============================================================================

// Empresa (autogestión) y sus usuarios

// ============================================================================

export const empresa = {

  perfil: () => api<Record<string, unknown>>("/company"),



  editar: (cambios: { nombre?: string; email?: string }) =>

    patch<Record<string, unknown>>("/company", cambios),



  usuarios: (params?: ParamsPagina & { role?: string; activo?: boolean }) =>

    api<Pagina<UsuarioEmpresa>>("/company/usuarios", { query: q(params) }),



  invitar: (body: {

    nombre: string; email: string; role?: "company" | "contract_admin" | "visor" | "adc" | "rrhh";

    contrato_id?: string | null; unidad_negocio?: string | null;

  }) => api<UsuarioEmpresa & { activacion?: Record<string, unknown> }>(

    "/company/usuarios", { body }),



  editarUsuario: (id: string, cambios: {

    nombre?: string; role?: string; contrato_id?: string | null; activo?: boolean;

  }) => patch<UsuarioEmpresa>(`/company/usuarios/${id}`, cambios),



  desactivarUsuario: (id: string) =>

    api<{ ok: boolean }>(`/company/usuarios/${id}`, { method: "DELETE" }),

  unidadesNegocio: () =>
    api<{ items: UnidadNegocioDetalle[] }>("/company/unidades-negocio"),

  crearUnidadNegocio: (body: {
    nombre: string;
    color?: string | null;
    niveles?: Partial<UnidadNegocioNivel>[];
  }) => api<RespuestaUnidadNegocio>("/company/unidades-negocio", { body }),

  actualizarUnidadNegocio: (
    unidadId: string,
    body: {
      nombre?: string;
      color?: string;
      niveles?: UnidadNegocioNivel[];
    },
  ) =>
    api<RespuestaUnidadNegocio>(`/company/unidades-negocio/${unidadId}`, {
      method: "PUT",
      body,
    }),

  eliminarUnidadNegocio: (unidadId: string) =>
    api<{ ok: boolean; items: UnidadNegocioDetalle[] }>(
      `/company/unidades-negocio/${unidadId}`,
      { method: "DELETE" },
    ),

};



// ============================================================================

// §3 — faenas y catálogos

// ============================================================================

export const faenas = {

  listar: (params?: ParamsPagina & {

    grupo?: string; region?: string; sector?: string; activa?: boolean;

    mandante?: string;

  }) => api<Pagina<Faena>>("/faenas", { query: q(params) }),



  crear: (body: { nombre: string; mandante: string; grupo?: string; region?: string; sector?: string }) =>

    api<Faena>("/faenas", { body }),



  agrupado: (params?: { unidad_negocio?: string }) =>

    api<FaenaAgrupada[]>("/faenas/agrupado", { query: q(params) }),



  detalle: (id: string) => api<FaenaDetalle>(`/faenas/${id}`),



  plataformas: (id: string, params?: ParamsPagina) =>

    api<Pagina<PlataformaFaena>>(`/faenas/${id}/plataformas`, { query: q(params) }),



  /** Upsert del acceso de la empresa. Requiere rol `company` o `admin`. */

  editarAcceso: (faenaId: string, plataformaId: string,

                 cambios: { estado: EstadoAcceso; nota?: string | null }) =>

    patch<PlataformaFaena>(

      `/faenas/${faenaId}/plataformas/${plataformaId}/acceso`, cambios),

};



export const catalogo = {

  /** Conjunto cerrado: `{items, total}`, no pagina. */

  tiposEquipo: () => api<Conjunto<string>>("/catalogo/tipos-equipo"),



  plantillas: (params?: ParamsPagina & { ambito?: Ambito; faena_id?: string }) =>

    api<Pagina<PlantillaRequisito>>("/catalogo/requisitos-templates",

      { query: q(params) }),



  /** El listado no trae `campos_clave` ni `notas`: hay que abrir el detalle. */

  ejemplos: (params?: ParamsPagina) =>

    api<Pagina<Ejemplo>>("/catalogo/ejemplos", { query: q(params) }),



  ejemplo: (clave: string) => api<Ejemplo>(`/catalogo/ejemplos/${clave}`),



  /** Conjunto cerrado: `{items, total}`, no pagina. */

  requisitosTerreno: (params?: { ambito?: "conductor" | "equipo"; nivel?: string }) =>

    api<Conjunto<RequisitoTerreno>>("/catalogo/requisitos-terreno",

      { query: q(params) }),



  laboratorios: (params?: ParamsPagina & { faena_id?: string }) =>

    api<Pagina<Proveedor>>("/catalogo/laboratorios", { query: q(params) }),



  talleres: (params?: ParamsPagina & { faena_id?: string }) =>

    api<Pagina<Proveedor>>("/catalogo/talleres", { query: q(params) }),



  proveedoresGps: (params?: ParamsPagina & { faena_id?: string }) =>

    api<Pagina<Proveedor>>("/catalogo/proveedores-gps", { query: q(params) }),

};



// ============================================================================

// Requisitos (catálogo con el estado real de la empresa)

// ============================================================================

export const requisitos = {

  listar: (params?: ParamsPagina & {

    ambito?: Ambito; tipo?: string; obligatorio?: boolean; estado?: string;

  }) => api<Pagina<RequisitoFila> & { kpis: Record<string, number> }>(

    "/requisitos", { query: q(params) }),



  /** Solo las plantillas activas. La clave del id es `template_id`. */

  plantillas: (params?: ParamsPagina & { ambito?: Ambito; faena_id?: string }) =>

    api<Pagina<PlantillaRequisito>>("/requisitos/templates", { query: q(params) }),

  /** Alias de `plantillas` para compatibilidad con callers de catálogo de templates. */
  templates: (params?: ParamsPagina & { ambito?: Ambito; faena_id?: string }) =>

    api<Pagina<PlantillaRequisito>>("/requisitos/templates", { query: q(params) }),



  /** SAS de escritura para el archivo de ejemplo de una plantilla. */

  subirEjemplo: (body: {

    filename: string; content_type?: string; size_bytes?: number;

  }) => api<UploadUrl>("/requisitos/templates/upload-url", { body }),



  crearPlantilla: (body: {

    ambito: Ambito; titulo: string; codigo?: string; tipo?: TipoRequisito;

    obligatorio?: boolean; faena_id?: string; vigencia_meses?: number;

    plataforma?: string; aplica_a?: string; archivo_ejemplo?: string;

  }) => api<PlantillaRequisito>("/requisitos/templates", { body }),



  editarPlantilla: (id: string, cambios: {

    ambito?: Ambito; titulo?: string; codigo?: string; tipo?: TipoRequisito;

    obligatorio?: boolean; faena_id?: string; vigencia_meses?: number;

    plataforma?: string; aplica_a?: string; activo?: boolean; archivo_ejemplo?: string;

  }) => patch<PlantillaRequisito>(`/requisitos/templates/${id}`, cambios),



  eliminarPlantilla: (id: string) =>

    api<{ ok: boolean; message?: string }>(`/requisitos/templates/${id}`, { method: "DELETE" }),

};



// ============================================================================

// §5 — cargos

// ============================================================================

export const cargos = {

  /** Cargos de la empresa más los globales de Acredittia. */

  listar: (params?: ParamsPagina & {

    categoria?: string; requiere_emsipor?: boolean; activo?: boolean;

  }) => api<Pagina<Cargo>>("/cargos", { query: q(params) }),



  crear: (body: CargoIn) => api<Cargo>("/cargos", { body }),



  /** `aplicar_retroactivo` propaga los requisitos nuevos a los trabajadores. */

  editar: (id: string, cambios: CargoPatch, aplicarRetroactivo = false) =>

    api<Cargo & { documentos_creados?: number; trabajadores_afectados?: number }>(

      `/cargos/${id}`, {

        method: "PATCH",

        body: cambios,

        query: aplicarRetroactivo ? { aplicar_retroactivo: true } : undefined,

      }),



  /** Borrado en blando: `activo=false`. */

  eliminar: (id: string) =>

    api<{ ok: boolean; id: string; activo: boolean }>(`/cargos/${id}`,

      { method: "DELETE" }),



  /** Plantilla efectiva: lo que se instanciará a un trabajador nuevo. */

  requisitos: (id: string) => api<RequisitosCargo>(`/cargos/${id}/requisitos`),

};



// ============================================================================

// §4 — contratos

// ============================================================================

export const contratos = {

  listar: (params?: ParamsPagina & {

    faena_id?: string; estado?: string; unidad_negocio?: string;

  }) => api<Pagina<Contrato>>("/contratos", { query: q(params) }),



  /** Catálogo y jerarquía de unidades de negocio de la empresa. */

  unidadesNegocio: () =>

    api<Conjunto<UnidadNegocioDetalle>>("/contratos/unidades-negocio"),



  plantillasDisponibles: () =>

    api<{ items: any[]; total: number }>("/contratos/plantillas-disponibles"),

  crearPlantilla: (body: {
    nombre: string;
    descripcion?: string | null;
    faena_id?: string | null;
    mandante?: string | null;
    unidad_negocio?: string | null;
    requisitos_por_ambito: Record<string, string[]>;
  }) => api<any>("/contratos/plantillas", { body }),

  eliminarPlantilla: (id: string) =>
    api<{ ok: boolean }>(`/contratos/plantillas/${id}`, { method: "DELETE" }),

  plantillaResumen: (id: string) =>

    api<any>(`/contratos/${id}/plantilla-resumen`),



  mandantes: () => api<Conjunto<string>>("/contratos/mandantes"),



  agrupadoPorMandante: (params?: { unidad_negocio?: string }) =>

    api<MandanteAgrupado[]>("/contratos/agrupado", { query: q({ por: "mandante", ...params }) }),



  detalle: (id: string) => api<Contrato>(`/contratos/${id}`),



  reporteEstado: (id: string) => api<any>(`/contratos/${id}/reporte-estado`),

  hojaCalculo: (contratoId: string, tab: HojaCalculoTab = "personal") =>
    api<HojaCalculoRespuesta>(`/contratos/${contratoId}/hoja-calculo`, { query: { tab } }),

  crear: (body: ContratoIn) => api<ContratoCreado>("/contratos", { body }),



  editar: (id: string, cambios: ContratoPatch) =>

    patch<Contrato>(`/contratos/${id}`, cambios),



  /** Configuración de alertas IA del contrato (v15). */

  alertasIa: (id: string) =>
    api<AlertasIaDetalle>(`/contratos/${id}/alertas-ia`),

  guardarAlertasIaDetalle: (id: string, body: AlertasIaPayload) =>
    api<AlertasIaDetalle>(`/contratos/${id}/alertas-ia`, { method: "PUT", body }),

  enviarAlertasIaSegmentadas: (id: string) =>
    api<{ ok: boolean; contrato_id: string; total_alertas: number; envios_por_area: any[] }>(
      `/contratos/${id}/alertas-ia/enviar`, { method: "POST", body: {} }),

  alertasIaConfig: (id: string) =>

    api<{

      alerta_anticipacion_dias: number;

      alerta_frecuencia_dias: number;

      alerta_faltantes_dias: number;

    }>(`/contratos/${id}/alertas-ia/config`),



  guardarAlertasIa: (id: string, body: {

    alerta_anticipacion_dias: number;

    alerta_frecuencia_dias: number;

    alerta_faltantes_dias: number;

  }) => api<{

    alerta_anticipacion_dias: number;

    alerta_frecuencia_dias: number;

    alerta_faltantes_dias: number;

  }>(`/contratos/${id}/alertas-ia/config`, { method: "PUT", body }),



  eliminar: (id: string) =>

    api<{ ok: boolean; sujetos_eliminados: number; archivos_eliminados: number }>(

      `/contratos/${id}`, { method: "DELETE", query: { confirm: true } }),



  documentos: (id: string, params?: ParamsPagina) =>

    api<Pagina<Documento>>(`/contratos/${id}/documentos`, { query: q(params) }),



  personal: (id: string, params?: Omit<ParamsPersonal, "contrato_id">) =>

    api<Pagina<Sujeto>>(`/contratos/${id}/personal`, { query: q(params) }),



  equipos: (id: string, params?: Omit<ParamsEquipos, "contrato_id">) =>

    api<Pagina<Sujeto>>(`/contratos/${id}/equipos`, { query: q(params) }),



  importarEquipos: (id: string, sujetos_ids: string[]) =>

    api<{ importados: number; documentos_creados: number }>(

      `/contratos/${id}/equipos/importar`, { body: { sujetos_ids } }),



  /** Reasigna personal de la empresa a este contrato; reutiliza documentos vigentes. */

  importarPersonal: (id: string, sujetos_ids: string[]) =>

    api<{ importados: number; documentos_creados: number; documentos_reutilizados: number }>(

      `/contratos/${id}/personal/importar`, { body: { sujetos_ids } }),



  alertas: (id: string, params?: ParamsPagina & {

    severidad?: string; origen?: string; solo_activas?: boolean;

  }) => api<Pagina<Alerta>>(`/contratos/${id}/alertas`, { query: q(params) }),



  historial: (id: string, params?: ParamsPagina & { modulo?: string; tipo?: string }) =>

    api<Pagina<ActividadFila>>(`/contratos/${id}/historial`, { query: q(params) }),



  /** Pestaña Agentes: interacciones del chatbot y avisos del canal WhatsApp. */

  agentes: (id: string) => api<AgentesContrato>(`/contratos/${id}/agentes`),

  enviarMensajeAgente: (id: string, body: { sujeto_id?: string | null; mensaje: string }) =>
    api<{
      id: string;
      user_id: string | null;
      sujeto_id: string | null;
      mensaje_usuario: string;
      respuesta_ia: string;
      created_at: string | null;
    }>(`/contratos/${id}/agentes/mensaje`, { body }),



  /** Despacha una plantilla de correo del contrato (C22). */

  enviarMail: (id: string, body: { plantilla: string; para?: string; asunto?: string }) =>

    api<{ plantilla: string; asunto: string; modo: string; enviados: number }>(

      `/contratos/${id}/mails`, { body }),



  /**

   * Encola la extracción IA de un contrato ya subido. **No crea el contrato**:

   * el `job_id` se pasa después como `ia_review_id` en `crear()`.

   */

  analizar: (blob_path: string, filename: string) =>

    api<JobEncolado>("/contratos/analizar", { body: { blob_path, filename } }),



  /**

   * Matriz **dispersa** sujeto × requisito. Una celda ausente significa «el

   * requisito no aplica» y se pinta como hueco (`—`), no como incumplimiento.

   */

  matriz: (id: string, params?: {

    tipo?: "personal" | "equipo"; incluir_opcionales?: boolean;

    cargo_id?: string; page?: number; page_size?: number;

  }) => api<Matriz>(`/contratos/${id}/matriz`, { query: q(params) }),



  // --- requisitos personalizados del contrato ------------------------------

  vinculos: (id: string) =>

    api<Record<string, unknown>>(`/contratos/${id}/vinculos`),



  requisitos: (id: string, params?: ParamsPagina & {

    vinculo_tipo?: string; vinculo_ref?: string; ambito?: Ambito;

    cargo_id?: string; origen?: string;

  }) => api<Pagina<Record<string, unknown>>>(`/contratos/${id}/requisitos`,

    { query: q(params) }),

  requisitosTerreno: (id: string) =>
    api<RespuestaRequisitosTerreno>(`/contratos/${id}/requisitos-terreno`),

  crearRequisitoTerreno: (
    id: string,
    body: {
      tipo: "txt" | "maxAge";
      texto?: string;
      max_anios?: number;
      ambito?: "conductor" | "equipo" | "general";
      fuente?: string;
    }
  ) => api<RespuestaRequisitosTerreno>(`/contratos/${id}/requisitos-terreno`, { body }),

  editarRequisitoTerreno: (
    id: string,
    reglaId: string,
    cambios: { texto?: string; max_anios?: number }
  ) =>
    patch<RespuestaRequisitosTerreno>(
      `/contratos/${id}/requisitos-terreno/${reglaId}`,
      cambios
    ),

  eliminarRequisitoTerreno: (id: string, reglaId: string) =>
    api<RespuestaRequisitosTerreno>(`/contratos/${id}/requisitos-terreno/${reglaId}`, {
      method: "DELETE",
    }),



  crearRequisitos: (id: string, body: object | object[],

                    opciones?: { bulk?: boolean; aplicar_retroactivo?: boolean }) =>

    api<Record<string, unknown>>(`/contratos/${id}/requisitos`,

      { body, query: q(opciones) }),



  /** Requisito anclado a una plataforma (`contrato_requisitos.py:537`). */

  crearRequisitoPlataforma: (id: string, platId: string, body: {

    ambito: string; titulo: string; obligatorio?: boolean;

    vigencia_meses?: number | null;

  } | Array<{

    ambito: string; titulo: string; obligatorio?: boolean;

    vigencia_meses?: number | null;

  }>, opciones?: { bulk?: boolean; aplicar_retroactivo?: boolean }) => api<Record<string, unknown>>(

    `/contratos/${id}/plataformas/${platId}/requisitos`, { body, query: q(opciones) }),



  editarRequisito: (id: string, rid: string, cambios: object) =>

    patch<Record<string, unknown>>(`/contratos/${id}/requisitos/${rid}`, cambios),



  eliminarRequisito: (id: string, rid: string) =>

    api<{ ok: boolean }>(`/contratos/${id}/requisitos/${rid}`, { method: "DELETE" }),



  definirPlantilla: (id: string, ambito: Ambito, requisito_template_ids: string[]) =>

    api<Record<string, unknown>>(`/contratos/${id}/plantillas/${ambito}`,

      { method: "PUT", body: { requisito_template_ids } }),



  carpetaArranque: (id: string, blob_path: string, filename: string) =>

    api<JobEncolado>(`/contratos/${id}/carpeta-arranque`,

      { body: { blob_path, filename } }),

};



// ============================================================================

// Plataformas del contrato y credenciales

// ============================================================================

export const plataformas = {

  /** Conjunto cerrado; `heredado` indica que aún son las de la faena. */

  listar: (contratoId: string) =>

    api<Conjunto<PlataformaContrato> & { heredado: boolean }>(

      `/contratos/${contratoId}/plataformas`),



  crear: (contratoId: string, body: {

    nombre: string; descripcion?: string | null; url?: string | null;

    color?: string | null; nota?: string | null;

  }) => api<PlataformaContrato>(`/contratos/${contratoId}/plataformas`, { body }),



  editar: (contratoId: string, pid: string, cambios: {

    nombre?: string; descripcion?: string | null; url?: string | null;

    color?: string | null; nota?: string | null; orden?: number;

    estado?: EstadoAcceso;

  }) => patch<PlataformaContrato>(

    `/contratos/${contratoId}/plataformas/${pid}`, cambios),



  eliminar: (contratoId: string, pid: string) =>

    api<{ ok: boolean; requisitos_eliminados: number; credenciales_eliminadas: number }>(

      `/contratos/${contratoId}/plataformas/${pid}`, { method: "DELETE", query: { confirm: true } }),



  solicitarAcceso: (contratoId: string, pid: string, nota?: string) =>

    api<PlataformaContrato>(

      `/contratos/${contratoId}/plataformas/${pid}/solicitar-acceso`,

      { body: { nota: nota ?? null } }),



  /** Marca los documentos como subidos a la plataforma (C21). */

  marcarSubida: (contratoId: string, pid: string) =>

    api<{ ok: boolean; plataforma: string; subida_at: string }>(

      `/contratos/${contratoId}/plataformas/${pid}/subida`, { body: {} }),



  revelarPassword: (contratoId: string, pid: string, uid: string) =>

    api<{ password: string }>(

      `/contratos/${contratoId}/plataformas/${pid}/usuarios/${uid}/password`),

};



/** Cuentas de acceso a una plataforma. El secreto nunca vuelve del backend. */

export const credenciales = {

  listar: (contratoId: string, pid: string, params?: ParamsPagina & { estado?: string }) =>

    api<Pagina<Credencial>>(

      `/contratos/${contratoId}/plataformas/${pid}/usuarios`, { query: q(params) }),



  crear: (contratoId: string, pid: string,

          body: { nombre: string; usuario: string; password: string; asignado_user_id?: string | null }) =>

    api<Credencial>(`/contratos/${contratoId}/plataformas/${pid}/usuarios`, { body }),



  revelarPassword: (contratoId: string, pid: string, uid: string) =>

    api<{ password: string }>(

      `/contratos/${contratoId}/plataformas/${pid}/usuarios/${uid}/password`),



  editar: (contratoId: string, pid: string, uid: string, cambios: {

    nombre?: string; usuario?: string; password?: string; estado?: "revocada"; asignado_user_id?: string | null;

  }) => patch<Credencial>(

    `/contratos/${contratoId}/plataformas/${pid}/usuarios/${uid}`, cambios),



  rotar: (contratoId: string, pid: string, uid: string, password: string) =>

    api<Credencial>(

      `/contratos/${contratoId}/plataformas/${pid}/usuarios/${uid}/rotar`,

      { body: { password } }),



  eliminar: (contratoId: string, pid: string, uid: string) =>

    api<{ ok: boolean; versiones_eliminadas: number }>(

      `/contratos/${contratoId}/plataformas/${pid}/usuarios/${uid}`,

      { method: "DELETE" }),



  usos: (contratoId: string, pid: string, uid: string, limite = 100) =>

    api<Record<string, unknown>>(

      `/contratos/${contratoId}/plataformas/${pid}/usuarios/${uid}/usos`,

      { query: { limite } }),

};



// ============================================================================

// §5 — personal y equipos

// ============================================================================

export const personal = {

  listar: (params?: ParamsPersonal) =>

    api<Pagina<Sujeto>>("/personal", { query: q(params) }),



  detalle: (id: string) => api<SujetoDetalle>(`/personal/${id}`),



  /** Acepta `cargo_id` o `cargo` como texto; el texto puede crear el cargo. */

  crear: (body: TrabajadorIn) => api<SujetoCreado>("/personal", { body }),



  bulk: (items: TrabajadorIn[]) =>

    api<{ creados: number; omitidos: number; items: SujetoCreado[] }>(

      "/personal/bulk",

      { body: items }

    ),



  /** Solo campos de personal: los de equipo se ignorarían en silencio. */

  editar: (id: string, cambios: TrabajadorPatch) =>

    patch<SujetoDetalle & { cargo_creado?: boolean; expediente_emsipor_creado?: boolean }>(

      `/personal/${id}`, cambios),



  /** Checklist completo del trabajador (conjunto cerrado, no pagina). */

  documentos: (id: string) => api<ChecklistSujeto>(`/personal/${id}/documentos`),



  baja: (id: string) =>

    api<{ ok: boolean; id: string; estado: "baja" }>(`/personal/${id}/baja`,

      { method: "POST", body: {} }),



  reutilizarVigentes: (id: string) =>

    api<{ ok: boolean; reutilizados: number; sujeto: SujetoDetalle }>(

      `/personal/${id}/reutilizar-vigentes`, { method: "POST", body: {} }),



  eliminar: (id: string) =>

    api<{ ok: boolean; archivos_eliminados: number }>(`/personal/${id}`,

      { method: "DELETE" }),

};



export const equipos = {

  listar: (params?: ParamsEquipos) =>

    api<Pagina<Sujeto>>("/equipos", { query: q(params) }),



  detalle: (id: string) => api<SujetoDetalle>(`/equipos/${id}`),



  crear: (body: EquipoIn) => api<SujetoCreado>("/equipos", { body }),



  bulk: (items: EquipoIn[]) =>

    api<{ creados: number; omitidos: number; items: SujetoCreado[] }>(

      "/equipos/bulk",

      { body: items }

    ),



  /** Solo campos de equipo: los de personal se ignorarían en silencio. */

  editar: (id: string, cambios: EquipoPatch) =>

    patch<SujetoDetalle>(`/equipos/${id}`, cambios),



  documentos: (id: string) => api<ChecklistSujeto>(`/equipos/${id}/documentos`),



  baja: (id: string) =>

    api<{ ok: boolean; id: string; estado: "baja" }>(`/equipos/${id}/baja`,

      { method: "POST", body: {} }),



  reutilizarVigentes: (id: string) =>

    api<{ ok: boolean; reutilizados: number; sujeto: SujetoDetalle }>(

      `/equipos/${id}/reutilizar-vigentes`, { method: "POST", body: {} }),



  eliminar: (id: string) =>

    api<{ ok: boolean; archivos_eliminados: number }>(`/equipos/${id}`,

      { method: "DELETE" }),

};



/** Licencia interna de mina. 409 `NO_REQUIERE_EMSIPOR` si el cargo no la exige. */

export const licencia = {

  detalle: (sujetoId: string) =>

    api<LicenciaInterna>(`/personal/${sujetoId}/licencia-interna`),



  /** Conductores del contrato con su expediente y los contadores de la LIM. */

  contrato: (contratoId: string) =>

    api<LimContrato>(`/contratos/${contratoId}/licencia-interna`),



  /** `estado` no se acepta: lo deriva el backend de `numero` y `vence`. */

  editar: (sujetoId: string, cambios: { numero?: string | null; vence?: string | null }) =>

    patch<LicenciaInterna>(`/personal/${sujetoId}/licencia-interna`, cambios),



  /** Irreversible: borra los documentos EMSIPOR con sus archivos y blobs. */

  reset: (sujetoId: string) =>

    api<LicenciaInterna>(`/personal/${sujetoId}/licencia-interna/reset`,

      { method: "POST", body: {} }),

};



// ============================================================================

// Personas y flota (vistas consolidadas por RUT / patente)

// ============================================================================

export const personas = {

  listar: (params?: ParamsPagina & {

    cargo_id?: string; estado?: string; faena_id?: string; sin_asignacion?: boolean;

  }) => api<Pagina<Persona>>("/personas", { query: q(params) }),



  ficha: (rut: string) => api<Persona>(`/personas/${encodeURIComponent(rut)}`),

};



export const flota = {

  listar: (params?: ParamsPagina & {

    tipo_equipo?: string; estado?: string; faena_id?: string;

  }) => api<Pagina<Persona>>("/flota", { query: q(params) }),



  ficha: (patente: string) => api<Persona>(`/flota/${encodeURIComponent(patente)}`),

};



// ============================================================================

// §6 — documentos

// ============================================================================

const downloadUrlDocumento = (id: string, archivoId: string) =>
  api<DownloadUrl>(`/documentos/${id}/archivos/${archivoId}/download-url`);

export const documentos = {

  /** Listado transversal con el dueño resuelto y el conteo de archivos. */

  listar: (params?: ParamsDocumentos) =>

    api<Pagina<DocumentoFila>>("/documentos", { query: q(params) }),



  detalle: (id: string) => api<Documento>(`/documentos/${id}`),



  /** Al fijar `ok` sin `vence` el backend lo deriva (`vence_derivado`). */

  editar: (id: string, cambios: { estado?: "ok" | "falta"; vence?: string | null; estado_plataforma?: "sin_subir" | "subido" }) =>

    patch<Documento>(`/documentos/${id}`, cambios),



  actualizar: (id: string, cambios: { estado?: "ok" | "falta"; vence?: string | null; estado_plataforma?: "sin_subir" | "subido" }) =>

    patch<Documento>(`/documentos/${id}`, cambios),



  bulkEstadoPlataforma: (body: {

    documento_ids: string[];

    estado_plataforma: "subido" | "sin_subir";

    plataforma?: string | null;

    usuario_plataforma?: string | null;

  }) =>

    patch<{ actualizados: number; documento_ids: string[] }>("/documentos/bulk-estado-plataforma", body),



  /** Paso 1 de la subida. Normalmente se usa `subirDocumento()`. */

  urlSubida: (id: string, body: {

    filename: string; content_type?: string; size_bytes?: number;

  }) => api<Record<string, unknown>>(`/documentos/${id}/upload-url`, { body }),



  /** Paso 3 de la subida. Normalmente se usa `subirDocumento()`. */

  confirmarArchivo: (id: string, blob_path: string, filename: string) =>

    api<ArchivoConfirmado>(`/documentos/${id}/archivos`,

      { body: { blob_path, filename } }),



  downloadUrl: downloadUrlDocumento,
  urlDescarga: downloadUrlDocumento,



  eliminarArchivo: (id: string, archivoId: string) =>

    api<{ ok: boolean; documento: Documento }>(

      `/documentos/${id}/archivos/${archivoId}`, { method: "DELETE" }),



  reutilizar: (docDestinoId: string, docOrigenId: string) =>

    api<Documento>(`/documentos/${docDestinoId}/reutilizar`,

      { method: "POST", body: { doc_origen_id: docOrigenId } }),



  desvincular: (docDestinoId: string) =>

    api<{ ok: boolean; documento: Documento }>(

      `/documentos/${docDestinoId}/desvincular-reutilizado`,

      { method: "POST", body: {} }),



  reutilizarTodos: (docDestinoId: string) =>

    api<{ ok: boolean; reutilizados: number; documento: Documento }>(

      `/documentos/${docDestinoId}/reutilizar-todos`,

      { method: "POST", body: {} }),

};



// ============================================================================

// Revisión y extracción IA (todo asíncrono: se consulta con polling)

// ============================================================================

export const ia = {

  chat: (body: { contexto: string; mensaje: string; historial: { role: string; content: string }[], file_name?: string, file_b64?: string }) =>

    api<any>('/ia/chat', { body }),



  historial: (contexto: string) =>

    api<any>(`/ia/chat/${contexto}`),



  /** Vuelve a revisar un archivo ya subido. */

  revisar: (archivo_id: string) =>

    api<JobEncolado>("/ia/revisiones", { body: { archivo_id } }),



  /** SAS temporal para subir un archivo de extracción (pantallazo, Excel, carpeta de arranque). */

  uploadTmp: (body: {

    filename: string; content_type?: string; size_bytes?: number;

    proposito: "contrato" | "cedula" | "padron" | "carpeta_arranque";

  }) => api<UploadUrl>("/ia/upload-url", { body }),



  revision: (jobId: string) => api<Revision>(`/ia/revisiones/${jobId}`),



  revisiones: (params?: ParamsPagina & {

    documento_id?: string; sujeto_id?: string; resultado?: string;

    context?: string; status?: string;

  }) => api<Pagina<Revision>>("/ia/revisiones", { query: q(params) }),



  extraerSujeto: (blob_path: string, filename: string, tipo: "cedula" | "padron") =>

    api<JobEncolado>("/ia/extraer-sujeto", { body: { blob_path, filename, tipo } }),



  extraerContrato: (blob_path: string, filename: string) =>

    api<JobEncolado>("/ia/extraer-contrato", { body: { blob_path, filename } }),



  extraerCarpetaArranque: (blob_path: string, filename: string, contrato_id: string) =>

    api<JobEncolado>("/ia/extraer-carpeta-arranque",

      { body: { blob_path, filename, contrato_id } }),



  extraerListado: (body: {

    tipo: "personal" | "equipo" | "requisitos";

    texto?: string;

    file_b64?: string;

    file_name?: string;

  }) => api<{ items: any[]; total: number }>("/ia/extraer-listado", { body }),

};



// ============================================================================

// §7 — alertas

// ============================================================================

export const alertas = {

  listar: (params?: ParamsAlertas) =>

    api<Pagina<Alerta>>("/alertas", { query: q(params) }),



  resumen: () => api<ResumenAlertas>("/alertas/resumen"),



  /** `estado='resuelta'` fija `resuelta_at`; cualquier otro estado la limpia. */

  editar: (id: string, cambios: AlertaPatch) =>

    patch<Alerta>(`/alertas/${id}`, cambios),



  marcarLeidas: (ids?: string[]) =>

    api<{ marcadas: number }>("/alertas/marcar-leidas",

      { body: { ids: ids ?? null } }),



  /** Alias masivo: permite marcar leídas y resolver en la misma llamada. */

  marcar: (body: { ids?: string[] | null; leida?: boolean; resuelta?: boolean }) =>

    api<{ marcadas: number; resueltas: number }>("/alertas/marcar", { body }),

};



// ============================================================================

// §8 — dashboard y actividad

// ============================================================================

export const dashboard = {

  kpis: () => api<Kpis>("/dashboard/kpis"),



  cumplimientoContratos: (params?: ParamsPagina) =>

    api<Pagina<CumplimientoContrato>>("/dashboard/cumplimiento-contratos",

      { query: q(params) }),



  acreditacionesEstado: () =>

    api<AcreditacionesEstado>("/dashboard/acreditaciones-estado"),



  /** `limit` ya no existe: se pagina con `page` / `page_size`. */

  actividad: (params?: ParamsPagina) =>

    api<Pagina<ActividadFila>>("/dashboard/actividad", { query: q(params) }),



  proximosVencimientos: (params?: ParamsPagina & { dias?: number }) =>

    api<Pagina<ProximoVencimiento>>("/dashboard/proximos-vencimientos",

      { query: q(params) }),



  /** `anterior` y `delta_pct` pueden NO venir: hay que comprobar las claves. */

  tendencia: (params?: {

    periodo?: Periodo; desde?: string; hasta?: string; contrato_id?: string;

    faena_id?: string;

  }) => api<Tendencia>("/dashboard/tendencia", { query: q(params) }),

};



export const actividad = {

  listar: (params?: ParamsPagina & {

    modulo?: string; tipo?: string; user_id?: string; contrato_id?: string;

    desde?: string; hasta?: string;

  }) => api<Pagina<ActividadFila>>("/actividad", { query: q(params) }),

};



// ============================================================================

// Calendario

// ============================================================================

export const calendario = {
  /** `desde` y `hasta` son obligatorios; el rango máximo es de 366 días. */
  eventos: (desde: string, hasta: string, categoria?: CategoriaEvento, contrato_id?: string) =>
    api<Eventos>("/calendario/eventos", { query: { desde, hasta, categoria, contrato_id } }),

  activoDeSujeto: (sujetoId: string) =>
    api<{ activo: EventoCalendario | null }>(`/calendario/sujetos/${sujetoId}/activo`),

  crear: (body: {
    titulo: string;
    fecha: string;
    categoria?: Exclude<CategoriaEvento, "vencimiento">;
    descripcion?: string | null;
    sujeto_id?: string | null;
    contrato_id?: string | null;
    centro_atencion?: string | null;
    enviar_notificacion?: boolean;
  }) => api<Eventos["items"][number]>("/calendario/eventos", { body }),

  editar: (id: string, cambios: {
    titulo?: string;
    fecha?: string;
    categoria?: Exclude<CategoriaEvento, "vencimiento">;
    descripcion?: string | null;
    completado?: boolean;
    sujeto_id?: string | null;
    contrato_id?: string | null;
    centro_atencion?: string | null;
    enviar_notificacion?: boolean;
  }) => patch<Eventos["items"][number]>(`/calendario/eventos/${id}`, cambios),

  eliminar: (id: string) =>
    api<{ ok: boolean; id: string; titulo: string }>(`/calendario/eventos/${id}`,
      { method: "DELETE" }),
};



// ============================================================================

// Reportes y exportaciones

// ============================================================================

export const reportes = {

  resumen: () => api<ReportesResumen>("/reportes/resumen"),

  listar: (params?: ParamsPagina & {

    tipo?: TipoReporte; formato?: string; status?: string; desde?: string;

    hasta?: string;

  }) => api<Pagina<Reporte>>("/reportes", { query: q(params) }),



  /** Siempre asíncrono: se consulta con `detalle()` y se baja con `urlDescarga()`. */

  crear: (body: {

    tipo: TipoReporte; formato: "pdf" | "excel";

    params?: Record<string, unknown>; nombre?: string;

  }) => api<{ id: string; status: string }>("/reportes", { body }),



  detalle: (id: string) => api<Reporte>(`/reportes/${id}`),



  /** 409 `REPORTE_NO_LISTO` mientras el job no haya terminado. */

  urlDescarga: (id: string) => api<DownloadUrl>(`/reportes/${id}/download-url`),



  /**

   * Sondea un reporte asíncrono hasta `done` y devuelve la URL de descarga.

   * Lanza con el mensaje del backend si falla o demora demasiado.

   */

  esperarDescarga: async (id: string, intentos = 40, intervaloMs = 3000): Promise<string> => {

    for (let i = 0; i < intentos; i++) {

      await new Promise((r) => setTimeout(r, intervaloMs));

      const rep = await reportes.detalle(id);

      if (rep.status === "done") {

        const dl = await reportes.urlDescarga(id);

        return dl.download_url;

      }

      if (rep.status === "failed") throw new Error(rep.error || "La generación falló en el servidor.");

    }

    throw new Error("La generación demoró demasiado. Inténtalo de nuevo.");

  },



  programados: (params?: ParamsPagina & { activo?: boolean; tipo?: TipoReporte }) =>

    api<Pagina<ReporteProgramado>>("/reportes/programados", { query: q(params) }),



  crearProgramado: (body: {

    nombre: string; tipo: TipoReporte; formato: "pdf" | "excel";

    cron_expr: string; params?: Record<string, unknown>; activo?: boolean;

  }) => api<ReporteProgramado>("/reportes/programados", { body }),



  editarProgramado: (id: string, cambios: Partial<{

    nombre: string; tipo: TipoReporte; formato: "pdf" | "excel";

    params: Record<string, unknown>; cron_expr: string; activo: boolean;

  }>) => patch<ReporteProgramado>(`/reportes/programados/${id}`, cambios),



  eliminarProgramado: (id: string) =>

    api<{ ok: boolean }>(`/reportes/programados/${id}`, { method: "DELETE" }),

};



export const exportaciones = {

  /**

   * Exporta una vista. Hasta `EXPORT_FILAS_MAX` responde 200 con `download_url`;

   * por encima devuelve 202 con el `id` del reporte que hay que sondear.

   */

  crear: (body: {

    recurso: RecursoExport; filtros?: Record<string, unknown>;

    formato?: "excel" | "csv";

  }) => api<Exportacion>("/exportaciones", { body }),

};



export type ParamsExportar = {

  contrato_id?: string;

  plataforma?: string;

  incluir?: string;

  estructura?: string;

  solo_vigentes?: boolean;

  incluir_manifiesto?: boolean;

};



/**

 * Exportación documental en ZIP por plataforma de destino (H-20, H-29).

 *

 * `arbol()` alimenta la vista previa y `zip()` descarga exactamente ese mismo

 * plan: ambos endpoints comparten el constructor en el backend.

 */

export const exportar = {

  arbol: (params: ParamsExportar) =>

    api<ArbolExportacion>("/exportar/arbol", { query: q(params) }),



  zip: (params: ParamsExportar) => descargarBlob("/exportar/zip", q(params)),

};



// ============================================================================

// Integraciones

// ============================================================================

export const integraciones = {

  listar: (params?: ParamsPagina & { tipo?: string; estado?: string }) =>

    api<Pagina<Integracion> & {

      kpis: {
        activas?: number;
        con_error?: number;
        desconectadas?: number;
        syncs_exitosas?: number;
        registros_procesados?: number;
        ultima_sincronizacion?: string | null;
      };

      tipos_disponibles: { tipo: string; nombre: string }[];

    }>("/integraciones", { query: q(params) }),



  /** El secreto no se guarda en la base: solo su referencia en la bóveda. */

  crear: (body: {

    tipo: string; credenciales?: Record<string, unknown>;

    config?: Record<string, unknown>;

  }) => api<Integracion>("/integraciones", { body }),



  editar: (id: string, cambios: {

    estado?: "activa" | "desconectada"; config?: Record<string, unknown>;

    credenciales?: Record<string, unknown>;

  }) => patch<Integracion>(`/integraciones/${encodeURIComponent(id)}`, cambios),



  eliminar: (id: string) =>

    api<{ ok: boolean; logs_eliminados: number; secreto_pendiente_de_borrado?: boolean }>(`/integraciones/${encodeURIComponent(id)}`,

      { method: "DELETE" }),



  /** 409 si está `desconectada`. El resultado real aparece en `logs()`. */

  sincronizar: (id: string) =>

    api<{ job_id: string; status: string; integracion_id: string; corrida: string }>(

      `/integraciones/${encodeURIComponent(id)}/sync`, { method: "POST", body: {} }),

  importarTrabajadores: (
    id: string,
    body?: { contrato_id?: string | null; marcar_bajas?: boolean }
  ) =>
    api<{
      ok: boolean;
      proveedor: "buk" | "talana";
      contrato_id: string | null;
      total_remotos: number;
      creados: number;
      actualizados: number;
      reactivados: number;
      bajas: number;
      omitidos_suprimidos: number;
      mensaje: string;
    }>(`/integraciones/${encodeURIComponent(id)}/importar-trabajadores`, {
      method: "POST",
      body: body || {},
    }),



  logsRecientes: (params?: ParamsPagina & { status?: "exito" | "error" }) =>

    api<Pagina<SyncLog> & { webhooks: WebhookEstado[] }>(

      "/integraciones/logs", { query: q(params) }),



  logs: (id: string, params?: ParamsPagina & {

    status?: "exito" | "error"; desde?: string; hasta?: string;

  }) => api<Pagina<SyncLog> & { integracion: Integracion }>(

    `/integraciones/${encodeURIComponent(id)}/logs`, { query: q(params) }),

};



// ============================================================================

// Notificaciones y suscripción

// ============================================================================

export const notificaciones = {

  preferencias: () => api<Record<string, unknown>>("/notificaciones/preferencias"),



  editarPreferencias: (preferencias: {

    evento: string; canal_email?: boolean; canal_whatsapp?: boolean;

    user_id?: string | null;

  }[]) => patch<Record<string, unknown>>("/notificaciones/preferencias",

    { preferencias }),

};



export const suscripcion = {

  planes: () => api<Pagina<Record<string, unknown>>>("/planes"),



  detalle: () => api<Record<string, unknown>>("/suscripcion"),



  contratar: (plan_id: string) =>

    api<Record<string, unknown>>("/suscripcion", { body: { plan_id } }),



  cancelar: () => api<{ ok: boolean }>("/suscripcion", { method: "DELETE" }),



  facturas: (params?: ParamsPagina & {

    estado?: string; desde?: string; hasta?: string;

  }) => api<Pagina<Record<string, unknown>>>("/facturas", { query: q(params) }),



  urlFactura: (id: string) => api<DownloadUrl>(`/facturas/${id}/download-url`),

};



// ============================================================================

// §16 — Certificación Laboral (Dev 4)

// ============================================================================

export const certificacion = {
  compartir: async (
    contratoId: string,
    body: { nombre: string; email: string; role?: Rol; unidad_negocio?: string | null }
  ) => {
    return await api<{
      ok: boolean;
      contrato_id: string;
      user_id: string;
      email: string;
      role: string;
      _dev_clave?: string;
    }>(`/contratos/${contratoId}/compartir`, { method: "POST", body });
  },

  listarPeriodosContrato: async (
    contratoId: string,
    params?: ParamsPagina & { estado?: string; orden?: string }
  ) => {
    return await api<Pagina<PeriodoLaboral>>(`/contratos/${contratoId}/periodos`, { query: q(params) });
  },

  obtenerNominaPeriodo: async (contratoId: string, periodoId: string) => {
    return await api<NominaPeriodoRespuesta>(`/contratos/${contratoId}/periodos/${periodoId}/nomina`);
  },

  obtenerContrato: async (contratoId: string) => {
    return await api<ContratoCertificacionLaboral>(`/certificacion-laboral/contratos/${contratoId}`);
  },

  listarContratos: async (params?: ParamsPagina & { busqueda?: string; estado?: string }) => {
    return await api<Pagina<ContratoCertificacionLaboral>>("/certificacion-laboral/contratos", { query: q(params) });
  },

  listarRequisitosContrato: async (contratoId: string) => {
    return await api<ContratoRequisitoLaboral[]>(`/contratos/${contratoId}/requisitos-laborales`);
  },

  actualizarRequisitoContrato: async (
    contratoId: string,
    reqId: string,
    cambios: { obligatorio?: boolean; regla_no_aplica?: string; fuente?: string }
  ) => {
    return await patch<ContratoRequisitoLaboral>(
      `/contratos/${contratoId}/requisitos-laborales/${reqId}`,
      cambios
    );
  },

  listarPeriodos: async (params?: ParamsPagina & { estado?: string; contrato_id?: string; search?: string }) => {
    return await api<Pagina<PeriodoLaboral>>("/periodos", { query: q(params) });
  },

  obtenerPeriodo: async (id: string) => {
    return await api<PeriodoLaboral>(`/periodos/${id}`);
  },

  crearPeriodo: async (body: {
    contrato_id: string;
    nombre: string;
    tipo: string;
    fecha_inicio: string;
    fecha_fin: string;
  }) => {
    return await api<PeriodoLaboral>(`/contratos/${body.contrato_id}/periodos`, { method: "POST", body });
  },

  actualizarPeriodo: async (id: string, cambios: Partial<PeriodoLaboral>) => {
    return await patch<PeriodoLaboral>(`/periodos/${id}`, cambios);
  },

  eliminarPeriodo: async (id: string) => {
    return await api<{ ok: boolean }>(`/periodos/${id}`, { method: "DELETE" });
  },

  matrizDocumental: async (periodoId: string): Promise<MatrizCumplimientoData> => {
    return await api<MatrizCumplimientoData>(`/periodos/${periodoId}/matriz`);
  },

  subirDocumento: async (
    periodoId: string,
    body: { sujeto_id: string; requisito_template_id: string; archivo_url?: string; archivo_nombre?: string; blob_path?: string }
  ) => {
    return await api<PeriodoDocumento>(`/periodos/${periodoId}/documentos`, {
      method: "POST",
      body,
    });
  },

  uploadUrlPeriodo: async (
    periodoId: string,
    body: { filename: string; content_type?: string; size_bytes?: number }
  ) => {
    return await api<UploadUrl>(`/periodos/${periodoId}/upload-url`, {
      method: "POST",
      body,
    });
  },

  uploadUrlPeriodoDoc: async (
    periodoId: string,
    docId: string,
    body: { filename: string; content_type?: string; size_bytes?: number }
  ) => {
    return await api<UploadUrl>(`/periodos/${periodoId}/documentos/${docId}/upload-url`, {
      method: "POST",
      body,
    });
  },

  downloadUrlPeriodoDoc: async (periodoId: string, docId: string, version?: number) => {
    return await api<DownloadUrl>(`/periodos/${periodoId}/documentos/${docId}/download-url`, {
      query: q(version !== undefined ? { version } : undefined),
    });
  },

  subirArchivoPeriodo: async (periodoId: string, docId: string, file: File) => {
    const sas = await certificacion.uploadUrlPeriodoDoc(periodoId, docId, {
      filename: file.name,
      content_type: file.type || undefined,
      size_bytes: file.size,
    });
    await subirBlob(sas.upload_url, file, sas.headers);
    return await certificacion.subirDocumentoDirecto(periodoId, docId, {
      blob_path: sas.blob_path,
      archivo_nombre: file.name,
    });
  },

  subirArchivoMatrizPeriodo: async (
    periodoId: string,
    body: { sujeto_id: string; requisito_template_id: string },
    file: File
  ) => {
    const sas = await certificacion.uploadUrlPeriodo(periodoId, {
      filename: file.name,
      content_type: file.type || undefined,
      size_bytes: file.size,
    });
    await subirBlob(sas.upload_url, file, sas.headers);
    return await certificacion.subirDocumento(periodoId, {
      ...body,
      blob_path: sas.blob_path,
      archivo_nombre: file.name,
    });
  },

  auditarDocumento: async (
    documentoId: string,
    body: { accion: "aprobar" | "observar" | "rechazar"; observacion?: string }
  ) => {
    return await api<PeriodoDocumento>(`/periodos/documentos/${documentoId}/auditar`, {
      method: "POST",
      body,
    });
  },

  historialAuditoria: async (documentoId: string): Promise<AuditoriaDocumento[]> => {
    return await api<AuditoriaDocumento[]>(`/periodos/documentos/${documentoId}/historial`);
  },

  subirDocumentoDirecto: async (
    periodoId: string,
    docId: string,
    body: { archivo_url?: string; archivo_nombre?: string; blob_path?: string }
  ) => {
    return await api<PeriodoDocumento>(`/periodos/${periodoId}/documentos/${docId}/subir`, {
      method: "POST",
      body,
    });
  },

  listarTrazabilidad: async (periodoId: string) => {
    return await api<TrazabilidadEvento[]>(`/periodos/${periodoId}/trazabilidad`);
  },

  dashboardCumplimiento: async (periodoId: string): Promise<CumplimientoDashboardData> => {
    return await api<CumplimientoDashboardData>(`/periodos/${periodoId}/dashboard`);
  },

  revisarDocumento: async (
    periodoId: string,
    docId: string,
    body: { accion: "aprobar" | "observar" | "rechazar" | "no_aplica"; comentario?: string }
  ) => {
    return await api<PeriodoDocumento>(`/periodos/${periodoId}/documentos/${docId}/revisar`, {
      method: "POST",
      body,
    });
  },

  marcarDocumentoVisto: async (periodoId: string, docId: string) => {
    return await api<{ ok: boolean }>(`/periodos/${periodoId}/documentos/${docId}/marcar-visto`, {
      method: "POST",
    });
  },

  listarVersiones: async (periodoId: string, docId: string): Promise<PeriodoDocumentoVersionItem[]> => {
    return await api<PeriodoDocumentoVersionItem[]>(`/periodos/${periodoId}/documentos/${docId}/versiones`);
  },

  cerrarPeriodo: async (periodoId: string): Promise<PeriodoLaboral> => {
    return await api<PeriodoLaboral>(`/periodos/${periodoId}/cerrar`, {
      method: "POST",
    });
  },

  paqueteAuditoria: async (periodoId: string) => {
    return await descargarBlob(`/periodos/${periodoId}/paquete-auditoria`);
  },

  obtenerMisPendientes: async (): Promise<MisPendientesRrhhRespuesta> => {
    return await api<MisPendientesRrhhRespuesta>("/certificacion-laboral/mis-pendientes");
  },

  sincronizarBuk: async (
    contratoId: string,
    periodoId: string,
    simularExito = false,
    proveedor: "buk" | "talana" = "buk"
  ) => {
    const params = new URLSearchParams();
    if (simularExito) params.set("simular_exito", "true");
    if (proveedor) params.set("proveedor", proveedor);
    const qs = params.toString() ? `?${params.toString()}` : "";
    return await api<{
      ok: boolean;
      modo: "buk_api" | "talana_api" | "manual_fallback" | "error_credencial";
      proveedor?: string;
      error_code?: string;
      mensaje: string;
      trabajadores_sincronizados: number;
      documentos_sincronizados: number;
      logs: string[];
    }>(
      `/contratos/${encodeURIComponent(contratoId)}/periodos/${encodeURIComponent(periodoId)}/sincronizar-buk${qs}`,
      { method: "POST" }
    );
  },
};

export const emails = {

  preview: (contrato_id: string, plantilla: string) =>

    api<{ plantilla: string; asunto: string; html: string; text: string }>(

      `/emails/preview/${plantilla}`, { query: { contrato_id } }),

  test: (body: { plantilla: string; para?: string }) =>

    api<{ enviados: number; asunto: string }>("/emails/test", { body }),

};

