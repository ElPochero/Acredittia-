"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import * as Api from "@/lib/platform/cliente";
import type { Integracion, SyncLog, TipoIntegracion, WebhookEstado } from "@/lib/platform/tipos";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

type CatalogoConector = {
  tipo: Exclude<TipoIntegracion, "buk">;
  nombre: string;
  desc: string;
  sigla: string;
  bg: string;
  fg: string;
  icono?: PlatformIconName;
  endpointEjemplo: string;
};

const CATALOGO_ECOSISTEMA: CatalogoConector[] = [
  {
    tipo: "siga",
    nombre: "SIGA",
    desc: "Sincroniza requisitos y estados de acreditación con la plataforma SIGA (Codelco / Antofagasta Minerals).",
    sigla: "SG",
    bg: "#DCFCE7",
    fg: "#166534",
    endpointEjemplo: "https://siga.mandante.cl/api/v1",
  },
  {
    tipo: "workmate",
    nombre: "WorkMate",
    desc: "Conexión directa con WorkMate para sincronización de personal y documentación de gran minería.",
    sigla: "WM",
    bg: "#DBEAFE",
    fg: "#1E40AF",
    endpointEjemplo: "https://api.workmate.cl/v1",
  },
  {
    tipo: "metacontratas",
    nombre: "MetaContratas",
    desc: "Sincroniza trabajadores, equipos y documentos con la plataforma MetaContratas (BHP / Collahuasi).",
    sigla: "MC",
    bg: "#F3E8FF",
    fg: "#6B21A8",
    endpointEjemplo: "https://api.metacontratas.com/v1",
  },
  {
    tipo: "webcontrol",
    nombre: "Webcontrol",
    desc: "Conector para la plataforma Webcontrol — acreditación en faenas mineras, energía y construcción.",
    sigla: "WC",
    bg: "#FFEDD5",
    fg: "#9A3412",
    endpointEjemplo: "https://api.webcontrolcorp.com/v1",
  },
  {
    tipo: "whatsapp",
    nombre: "WhatsApp Business API",
    desc: "Envío automático de notificaciones y alertas vía WhatsApp a los contactos de tu empresa.",
    sigla: "WA",
    bg: "#DCFCE7",
    fg: "#15803D",
    icono: "msg",
    endpointEjemplo: "https://graph.facebook.com/v20.0",
  },
  {
    tipo: "gdrive",
    nombre: "Google Drive",
    desc: "Almacenamiento y respaldo automático de expedientes acreditados en carpetas corporativas.",
    sigla: "GD",
    bg: "#FCE7F3",
    fg: "#9D174D",
    icono: "folder",
    endpointEjemplo: "https://www.googleapis.com/drive/v3",
  },
];

const FRECUENCIA_OPCIONES = [
  { value: "manual", label: "Manual" },
  { value: "diaria", label: "Diaria" },
  { value: "cada_6h", label: "Cada 6 horas" },
  { value: "tiempo_real", label: "Tiempo real" },
] as const;

const FRECUENCIA_LBL: Record<string, string> = {
  manual: "Manual",
  diaria: "Diaria",
  cada_6h: "Cada 6 horas",
  tiempo_real: "Tiempo real",
  daily: "Diaria",
  hourly: "Cada hora",
};

function normalizarFrecuencia(f?: string | null): string {
  if (!f) return "diaria";
  if (f === "daily") return "diaria";
  if (f === "hourly") return "cada_6h";
  return FRECUENCIA_OPCIONES.some((o) => o.value === f) ? f : "diaria";
}

function formatoFechaHora(iso?: string | null): string {
  if (!iso) return "Sin sincronizaciones";
  return new Date(iso).toLocaleString("es-CL", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function IntegracionesPage() {
  const [loading, setLoading] = useState(true);
  const [integracionesList, setIntegracionesList] = useState<Integracion[]>([]);
  const [kpis, setKpis] = useState<{
    activas?: number;
    con_error?: number;
    desconectadas?: number;
    syncs_exitosas?: number;
    registros_procesados?: number;
    ultima_sincronizacion?: string | null;
  }>({});
  const [tiposDisponibles, setTiposDisponibles] = useState<{ tipo: string; nombre: string }[]>([]);
  const [logsRecientes, setLogsRecientes] = useState<SyncLog[]>([]);
  const [webhooks, setWebhooks] = useState<WebhookEstado[]>([]);

  // Modales
  const [modalConectar, setModalConectar] = useState(false);
  const [editandoInteg, setEditandoInteg] = useState<Integracion | null>(null);
  const [modalLogs, setModalLogs] = useState<Integracion | null>(null);
  const [logsList, setLogsList] = useState<SyncLog[]>([]);
  const [loadingLogs, setLoadingLogs] = useState(false);

  // Formulario Conectar / Editar
  const [formTipo, setFormTipo] = useState("buk");
  const [formUrl, setFormUrl] = useState("");
  const [formApiKey, setFormApiKey] = useState("");
  const [formFrecuencia, setFormFrecuencia] = useState("diaria");
  const [guardandoConexion, setGuardandoConexion] = useState(false);

  // Estados de acción y feedback
  const [accionEnCurso, setAccionEnCurso] = useState<string | null>(null);
  const [mensaje, setMensaje] = useState<{ tipo: "exito" | "error"; texto: string } | null>(null);

  const fetchIntegraciones = async () => {
    setLoading(true);
    try {
      const [res, resLogs] = await Promise.all([
        Api.integraciones.listar({ page_size: 50 }),
        Api.integraciones.logsRecientes({ page_size: 8 }).catch(() => ({
          items: [] as SyncLog[],
          webhooks: [] as WebhookEstado[],
        })),
      ]);
      setIntegracionesList(res.items || []);
      setKpis(res.kpis || {});
      setTiposDisponibles(res.tipos_disponibles || []);
      setLogsRecientes(resLogs.items || []);
      setWebhooks(resLogs.webhooks || []);
    } catch (err: unknown) {
      console.error("Error al cargar integraciones:", err);
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchIntegraciones();
  }, []);

  const porTipo = useMemo(() => {
    const mapa = new Map<string, Integracion>();
    integracionesList.forEach((i) => mapa.set(i.tipo, i));
    return mapa;
  }, [integracionesList]);

  const bukInteg = porTipo.get("buk") || null;

  const totalSyncsExitosas = useMemo(() => {
    if (kpis.syncs_exitosas !== undefined) return kpis.syncs_exitosas;
    return integracionesList.reduce((acc, i) => acc + (i.syncs_exitosas || 0), 0);
  }, [kpis.syncs_exitosas, integracionesList]);

  const totalRegistrosProcesados = useMemo(() => {
    if (kpis.registros_procesados !== undefined) return kpis.registros_procesados;
    return integracionesList.reduce((acc, i) => acc + (i.registros_sincronizados || 0), 0);
  }, [kpis.registros_procesados, integracionesList]);

  const abrirModalCrear = (tipoPreseleccionado?: string) => {
    setEditandoInteg(null);
    const defaultTipo =
      tipoPreseleccionado ||
      tiposDisponibles[0]?.tipo ||
      "buk";
    setFormTipo(defaultTipo);
    setFormUrl(
      defaultTipo === "buk"
        ? "https://app.buk.cl/api/v1/chile"
        : CATALOGO_ECOSISTEMA.find((c) => c.tipo === defaultTipo)?.endpointEjemplo || ""
    );
    setFormApiKey("");
    setFormFrecuencia("diaria");
    setModalConectar(true);
  };

  const abrirModalEditar = (integ: Integracion) => {
    setEditandoInteg(integ);
    setFormTipo(integ.tipo);
    setFormUrl(typeof integ.config?.endpoint === "string" ? integ.config.endpoint : "");
    setFormApiKey("");
    setFormFrecuencia(normalizarFrecuencia(integ.frecuencia));
    setModalConectar(true);
  };

  const handleToggleEstado = async (integ: Integracion) => {
    const nuevoEstado = integ.estado === "activa" ? "desconectada" : "activa";
    setAccionEnCurso(integ.id);
    setMensaje(null);
    try {
      await Api.integraciones.editar(integ.id, { estado: nuevoEstado });
      await fetchIntegraciones();
      setMensaje({
        tipo: "exito",
        texto: `Integración ${integ.nombre || integ.tipo} marcada como ${nuevoEstado}.`,
      });
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleCambiarFrecuencia = async (integ: Integracion, frecuencia: string) => {
    setAccionEnCurso(integ.id);
    setMensaje(null);
    try {
      await Api.integraciones.editar(integ.id, { config: { frecuencia } });
      await fetchIntegraciones();
      setMensaje({
        tipo: "exito",
        texto: `Frecuencia de ${integ.nombre || integ.tipo} actualizada a ${FRECUENCIA_LBL[frecuencia] || frecuencia}.`,
      });
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleSincronizar = async (integ: Integracion) => {
    setAccionEnCurso(integ.id);
    setMensaje(null);
    try {
      const res = await Api.integraciones.sincronizar(integ.id);
      setMensaje({
        tipo: "exito",
        texto: `Sincronización de ${integ.nombre || integ.tipo} ejecutada (Job ID: ${res.job_id.slice(0, 8)}...).`,
      });
      await fetchIntegraciones();
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleAbrirLogs = async (integ: Integracion) => {
    setModalLogs(integ);
    setLoadingLogs(true);
    try {
      const res = await Api.integraciones.logs(integ.id, { page_size: 20 });
      setLogsList(res.items || []);
    } catch (err: unknown) {
      console.error("Error al cargar logs:", err);
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setLoadingLogs(false);
    }
  };

  const handleEliminar = async (integ: Integracion) => {
    if (!confirm(`¿Desconectar y eliminar la integración con ${integ.nombre || integ.tipo}?`)) {
      return;
    }
    setAccionEnCurso(integ.id);
    setMensaje(null);
    try {
      await Api.integraciones.eliminar(integ.id);
      await fetchIntegraciones();
      setMensaje({
        tipo: "exito",
        texto: `Integración con ${integ.nombre || integ.tipo} desconectada y eliminada.`,
      });
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleGuardarIntegracion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formTipo) return;
    setGuardandoConexion(true);
    setMensaje(null);
    try {
      if (editandoInteg) {
        const cambios: {
          config?: Record<string, unknown>;
          credenciales?: Record<string, unknown>;
        } = {
          config: {
            endpoint: formUrl.trim() || undefined,
            frecuencia: formFrecuencia,
          },
        };
        if (formApiKey.trim()) {
          cambios.credenciales = { api_key: formApiKey.trim() };
        }
        await Api.integraciones.editar(editandoInteg.id, cambios);
        setMensaje({
          tipo: "exito",
          texto: `Configuración de ${editandoInteg.nombre || editandoInteg.tipo} actualizada en la bóveda criptográfica segura.`,
        });
      } else {
        await Api.integraciones.crear({
          tipo: formTipo,
          credenciales: formApiKey.trim() ? { api_key: formApiKey.trim() } : {},
          config: {
            endpoint: formUrl.trim() || undefined,
            frecuencia: formFrecuencia,
          },
        });
        setMensaje({
          tipo: "exito",
          texto: "Plataforma conectada exitosamente. Las credenciales se custodian en bóveda criptográfica segura.",
        });
      }
      setModalConectar(false);
      setEditandoInteg(null);
      setFormApiKey("");
      setFormUrl("");
      await fetchIntegraciones();
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setGuardandoConexion(false);
    }
  };

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* 1. Cabecera Principal (.view-head) */}
      <div className="view-head">
        <div>
          <h2>Integraciones</h2>
          <p>Conecta ACREDITTIA con BUK RR.HH., portales mandantes mineros y canales corporativos.</p>
        </div>
        <div className="view-head-actions">
          <button
            type="button"
            onClick={() => abrirModalCrear()}
            disabled={tiposDisponibles.length === 0}
            className="btn-primary disabled:opacity-50"
          >
            <PlatformIcon name="plus" className="w-3.5 h-3.5" />
            Nueva integración
          </button>
        </div>
      </div>

      {/* Feedback */}
      {mensaje && (
        <div
          role={mensaje.tipo === "error" ? "alert" : "status"}
          className={`p-3.5 rounded-xl border text-xs font-semibold flex items-center justify-between shadow-xs ${
            mensaje.tipo === "exito"
              ? "bg-emerald-50 border-emerald-300 text-emerald-900"
              : "bg-rose-50 border-rose-300 text-rose-900"
          }`}
        >
          <div className="flex items-center gap-2">
            <PlatformIcon
              name={mensaje.tipo === "exito" ? "checkCircle" : "alert"}
              className={mensaje.tipo === "exito" ? "w-4 h-4 text-emerald-600" : "w-4 h-4 text-rose-600"}
            />
            <span>{mensaje.texto}</span>
          </div>
          <button
            type="button"
            onClick={() => setMensaje(null)}
            aria-label="Cerrar mensaje"
            className="text-slate-400 hover:text-slate-600 ml-4 inline-flex items-center"
          >
            <PlatformIcon name="x" className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* 2. Tarjeta Destacada BUK · Recursos Humanos (conectada a flujo real buk_sync / Api.integraciones) */}
      <div
        className="rounded-2xl p-5 flex flex-wrap items-center gap-5 border shadow-xs transition-colors"
        style={{
          borderColor: bukInteg?.estado === "activa" ? "#A7F3D0" : "#BFDBFE",
          background: bukInteg?.estado === "activa" ? "#F0FDF4" : "#F5F9FF",
        }}
      >
        <div
          className="w-14 h-14 rounded-2xl font-extrabold text-lg flex items-center justify-center shrink-0 shadow-xs"
          style={{ background: "#1B2B4B", color: "#38E0B5" }}
        >
          buk
        </div>

        <div className="flex-1 min-w-[230px]">
          <div className="flex items-center gap-2 flex-wrap">
            <h3 className="text-base font-bold text-slate-900 m-0">BUK · Recursos Humanos</h3>
            {bukInteg ? (
              <span
                className={`chip ${
                  bukInteg.estado === "activa"
                    ? "activo"
                    : bukInteg.estado === "con_error"
                    ? "vencido"
                    : "inactivo"
                }`}
              >
                {bukInteg.estado === "activa"
                  ? "Conectada"
                  : bukInteg.estado === "con_error"
                  ? "Con error"
                  : "Desconectada"}
              </span>
            ) : (
              <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-blue-100 text-blue-800">
                Conector oficial RR.HH.
              </span>
            )}
          </div>
          <p className="text-xs text-slate-600 mt-1.5 leading-relaxed">
            {bukInteg ? (
              <>
                <strong>{bukInteg.registros_sincronizados}</strong> registros procesados · Última sincronización:{" "}
                <strong>{formatoFechaHora(bukInteg.ultima_sync_at)}</strong> · Frecuencia:{" "}
                <strong>{FRECUENCIA_LBL[bukInteg.frecuencia || "diaria"] || bukInteg.frecuencia}</strong>
              </>
            ) : (
              "Sincroniza la nómina de trabajadores y documentos mensuales directamente desde BUK hacia ACREDITTIA y sus períodos laborales, con respaldo manual garantizado."
            )}
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {bukInteg ? (
            <>
              {bukInteg.estado === "desconectada" ? (
                <button
                  type="button"
                  disabled={accionEnCurso === bukInteg.id}
                  onClick={() => handleToggleEstado(bukInteg)}
                  className="btn-primary disabled:opacity-50"
                >
                  <PlatformIcon name="check" className="w-3.5 h-3.5" />
                  Activar BUK
                </button>
              ) : (
                <button
                  type="button"
                  disabled={accionEnCurso === bukInteg.id}
                  onClick={() => handleSincronizar(bukInteg)}
                  className="btn-primary disabled:opacity-50"
                >
                  <PlatformIcon name="refresh" className="w-3.5 h-3.5" />
                  {accionEnCurso === bukInteg.id ? "Sincronizando..." : "Sincronizar ahora"}
                </button>
              )}
              <Link href="/personal" className="btn-outline">
                <PlatformIcon name="users" className="w-3.5 h-3.5" />
                Ver nómina
              </Link>
              <button
                type="button"
                onClick={() => abrirModalEditar(bukInteg)}
                className="btn-outline"
                title="Configurar frecuencia y credenciales BUK"
              >
                <PlatformIcon name="settings" className="w-3.5 h-3.5" />
                Configurar
              </button>
              <button
                type="button"
                onClick={() => handleAbrirLogs(bukInteg)}
                className="btn-outline"
                title="Ver logs de BUK"
              >
                <PlatformIcon name="clipboard" className="w-3.5 h-3.5" />
                Logs
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={() => abrirModalCrear("buk")}
              className="btn-primary"
            >
              <PlatformIcon name="plug" className="w-3.5 h-3.5" />
              Integrar con BUK
            </button>
          )}
        </div>
      </div>

      {/* 3. Dashboard 4 KPIs (.dkpis5) */}
      <div className="dkpis5" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(215px, 1fr))" }}>
        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="plug" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Integraciones activas</div>
            <div className="kn">{loading ? "..." : kpis.activas ?? 0}</div>
            <div className="ks ok">
              {kpis.con_error ? `${kpis.con_error} con error` : "conectadas en línea"}
            </div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-blue-600" style={{ background: "rgba(61,98,245,.15)" }}>
            <PlatformIcon name="refresh" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Sincronizaciones exitosas</div>
            <div className="kn">{loading ? "..." : totalSyncsExitosas}</div>
            <div className="ks ok">corridas completadas</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-indigo-600" style={{ background: "rgba(99,102,241,.15)" }}>
            <PlatformIcon name="clock" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Última sincronización</div>
            <div className="kn !text-base leading-snug">
              {loading ? "..." : formatoFechaHora(kpis.ultima_sincronizacion)}
            </div>
            <div className="ks">todas las integraciones</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-amber-600" style={{ background: "rgba(245,158,11,.15)" }}>
            <PlatformIcon name="cloud" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Registros procesados</div>
            <div className="kn">{loading ? "..." : totalRegistrosProcesados.toLocaleString("es-CL")}</div>
            <div className="ks">acumulado histórico</div>
          </div>
        </div>
      </div>

      {/* 4. Nota de Seguridad Arquitectónica */}
      <div className="bg-slate-900 text-white rounded-xl p-4 text-xs flex items-start gap-3 shadow-xs border border-slate-800">
        <span className="p-2 rounded-lg bg-slate-800 text-cyan-400 inline-flex items-center justify-center shrink-0">
          <PlatformIcon name="lock" className="w-5 h-5" />
        </span>
        <div className="space-y-1">
          <h4 className="font-bold text-cyan-400">
            Custodia Criptográfica de Credenciales (TLS 1.3 + Bóveda de Secretos)
          </h4>
          <p className="text-slate-300 text-[11px] leading-relaxed">
            Las claves de API, tokens de autenticación y credenciales de mandantes nunca se persisten en texto plano en la
            base de datos. El sistema almacena únicamente la referencia lógica segura (<code>credenciales_ref</code>) y delega
            la custodia criptográfica a nuestra bóveda criptográfica segura bajo estándares de seguridad minera.
          </p>
        </div>
      </div>

      {/* 5. Tabla de Conectores del Ecosistema Minero y Corporativo (.vtable-wrap / .vtable) */}
      <div className="vtable-wrap">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between bg-slate-50/80">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              Conectores del ecosistema minero y servicios externos
            </h3>
            <p className="text-xs text-slate-500">
              Administra conexión, frecuencia automática, sincronizaciones manuales y credenciales cifradas.
            </p>
          </div>
          <span className="text-xs font-bold text-slate-600 bg-white px-3 py-1 rounded-lg border border-slate-200">
            {integracionesList.length} configuradas / {CATALOGO_ECOSISTEMA.length + 1} disponibles
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="vtable">
            <thead>
              <tr>
                <th>Integración</th>
                <th>Descripción</th>
                <th>Estado</th>
                <th>Frecuencia</th>
                <th>Última sincronización</th>
                <th className="text-center">Registros</th>
                <th className="text-right">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={7} className="p-10 text-center text-slate-400">
                    Cargando conectores e integraciones...
                  </td>
                </tr>
              ) : (
                CATALOGO_ECOSISTEMA.map((cat) => {
                  const integ = porTipo.get(cat.tipo) || null;
                  const enAccion = integ ? accionEnCurso === integ.id : false;

                  return (
                    <tr key={cat.tipo}>
                      <td className="whitespace-nowrap">
                        <div className="flex items-center gap-3">
                          <div
                            className="w-9 h-9 rounded-xl font-bold text-xs flex items-center justify-center shrink-0"
                            style={{ background: cat.bg, color: cat.fg }}
                          >
                            {cat.icono ? (
                              <PlatformIcon name={cat.icono} className="w-4 h-4" />
                            ) : (
                              cat.sigla
                            )}
                          </div>
                          <div>
                            <div className="font-semibold text-slate-900">{cat.nombre}</div>
                            <div className="sub font-mono text-[10px]">{cat.tipo}</div>
                          </div>
                        </div>
                      </td>

                      <td className="max-w-[270px] text-xs text-slate-600">
                        <div>{cat.desc}</div>
                        {integ?.ultimo_error && integ.estado === "con_error" && (
                          <div className="text-[11px] text-rose-600 font-medium mt-1 line-clamp-1" title={integ.ultimo_error}>
                            Último error: {integ.ultimo_error}
                          </div>
                        )}
                      </td>

                      <td className="whitespace-nowrap">
                        {integ ? (
                          <span
                            className={`chip ${
                              integ.estado === "activa"
                                ? "activo"
                                : integ.estado === "con_error"
                                ? "vencido"
                                : "inactivo"
                            }`}
                          >
                            {integ.estado === "activa"
                              ? "Activa"
                              : integ.estado === "con_error"
                              ? "Con error"
                              : "Desconectada"}
                          </span>
                        ) : (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-600">
                            No conectada
                          </span>
                        )}
                      </td>

                      <td className="whitespace-nowrap">
                        {integ ? (
                          <select
                            aria-label={`Frecuencia de ${cat.nombre}`}
                            value={normalizarFrecuencia(integ.frecuencia)}
                            disabled={enAccion}
                            onChange={(e) => handleCambiarFrecuencia(integ, e.target.value)}
                            className="px-2 py-1 text-xs border border-slate-200 rounded-md bg-white text-slate-700 font-medium disabled:opacity-50"
                          >
                            {FRECUENCIA_OPCIONES.map((f) => (
                              <option key={f.value} value={f.value}>
                                {f.label}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>

                      <td className="whitespace-nowrap text-xs text-slate-600">
                        {integ ? (
                          <div>
                            <div>{formatoFechaHora(integ.ultima_sync_at)}</div>
                            <div className="sub">
                              {integ.credenciales_configuradas ? "Llave en bóveda" : "Sin credenciales"}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>

                      <td className="text-center font-mono font-bold text-slate-800 whitespace-nowrap">
                        {integ ? integ.registros_sincronizados ?? 0 : "—"}
                      </td>

                      <td className="text-right whitespace-nowrap">
                        {integ ? (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => handleToggleEstado(integ)}
                              disabled={enAccion}
                              className={`px-2.5 py-1 rounded-md text-[11px] font-bold border transition-colors disabled:opacity-50 ${
                                integ.estado === "activa"
                                  ? "bg-amber-50 border-amber-200 text-amber-800 hover:bg-amber-100"
                                  : "bg-emerald-50 border-emerald-200 text-emerald-800 hover:bg-emerald-100"
                              }`}
                            >
                              {integ.estado === "activa" ? "Pausar" : "Activar"}
                            </button>
                            <button
                              type="button"
                              onClick={() => handleSincronizar(integ)}
                              disabled={enAccion || integ.estado === "desconectada"}
                              className="px-2.5 py-1 bg-slate-100 hover:bg-slate-200 border border-slate-200 text-slate-800 rounded-md text-[11px] font-bold inline-flex items-center gap-1 disabled:opacity-40"
                              title="Sincronizar ahora"
                            >
                              <PlatformIcon name="refresh" className="w-3 h-3" />
                              Sincronizar
                            </button>
                            <button
                              type="button"
                              onClick={() => abrirModalEditar(integ)}
                              className="act-ico"
                              title="Configurar conector"
                              aria-label={`Configurar ${cat.nombre}`}
                            >
                              <PlatformIcon name="settings" className="w-4 h-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleAbrirLogs(integ)}
                              className="act-ico"
                              title="Ver logs"
                              aria-label={`Ver logs de ${cat.nombre}`}
                            >
                              <PlatformIcon name="clipboard" className="w-4 h-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleEliminar(integ)}
                              disabled={enAccion}
                              className="act-ico hover:!text-red-600 hover:!bg-red-50"
                              title="Desconectar y eliminar"
                              aria-label={`Eliminar ${cat.nombre}`}
                            >
                              <PlatformIcon name="trash" className="w-4 h-4" />
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            onClick={() => abrirModalCrear(cat.tipo)}
                            className="btn-outline !py-1 !px-3 !text-xs"
                          >
                            <PlatformIcon name="plug" className="w-3.5 h-3.5" />
                            Conectar
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 6. Bloque inferior: Logs de sincronización recientes + Estado de Webhooks */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start">
        {/* Logs recientes (2/3) */}
        <div className="lg:col-span-2 bg-white border border-slate-200 rounded-2xl p-5 shadow-xs">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h3 className="text-sm font-bold text-slate-900">Logs de sincronización recientes</h3>
              <p className="text-xs text-slate-500">Últimas ejecuciones registradas en todos los conectores.</p>
            </div>
            <button
              type="button"
              onClick={fetchIntegraciones}
              className="btn-outline !py-1 !px-2.5 !text-xs"
            >
              <PlatformIcon name="refresh" className="w-3.5 h-3.5" />
              Actualizar
            </button>
          </div>

          {logsRecientes.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
              Aún no hay corridas de sincronización registradas. Conecta un sistema y ejecuta «Sincronizar ahora».
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-[10px] font-bold text-slate-500 uppercase tracking-wider">
                    <th className="py-2 pr-3">Integración</th>
                    <th className="py-2 pr-3">Fecha y hora</th>
                    <th className="py-2 pr-3">Estado</th>
                    <th className="py-2 pr-3 text-right">Reg.</th>
                    <th className="py-2">Mensaje</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {logsRecientes.map((log) => (
                    <tr key={String(log.id)}>
                      <td className="py-2.5 pr-3 font-semibold text-slate-800 whitespace-nowrap">
                        {log.integracion_nombre || log.integracion_tipo || "Conector"}
                      </td>
                      <td className="py-2.5 pr-3 text-slate-500 whitespace-nowrap">
                        {formatoFechaHora(log.started_at)}
                      </td>
                      <td className="py-2.5 pr-3 whitespace-nowrap">
                        <span className={`chip ${log.status === "exito" ? "activo" : "vencido"}`}>
                          {log.status === "exito" ? "Éxito" : "Error"}
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 text-right font-mono font-semibold text-slate-700 whitespace-nowrap">
                        {log.registros_procesados}
                      </td>
                      <td className="py-2.5 text-slate-600 max-w-[300px] truncate" title={log.mensaje || ""}>
                        {log.mensaje || "Sin detalle"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Estado de Webhooks + Ayuda (1/3) */}
        <div className="space-y-4">
          <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs space-y-3">
            <div className="flex items-center gap-2">
              <PlatformIcon name="zap" className="w-4 h-4 text-blue-600" />
              <h3 className="text-sm font-bold text-slate-900">Estado de webhooks</h3>
            </div>
            <div className="space-y-2.5">
              {(webhooks.length > 0
                ? webhooks
                : [
                    {
                      canal: "whatsapp",
                      nombre: "WhatsApp Business API",
                      endpoint: "/api/v1/webhooks/whatsapp",
                      activo: false,
                      firma: "HMAC-SHA256 (X-Hub-Signature-256)",
                      detalle: "Pendiente de configuración de token webhook",
                    },
                    {
                      canal: "pagos",
                      nombre: "Conciliación de Pagos",
                      endpoint: "/api/v1/webhooks/pagos",
                      activo: false,
                      firma: "HMAC-SHA256 (X-Signature)",
                      detalle: "Pendiente de configuración de secreto HMAC",
                    },
                  ]
              ).map((wh) => (
                <div
                  key={wh.canal}
                  className="p-3 rounded-xl border border-slate-200 bg-slate-50/70 space-y-1 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-800">{wh.nombre}</span>
                    <span className={`chip ${wh.activo ? "activo" : "inactivo"}`}>
                      {wh.activo ? "Activo" : "Pendiente"}
                    </span>
                  </div>
                  <div className="font-mono text-[10px] text-slate-500 break-all">{wh.endpoint}</div>
                  <div className="text-[11px] text-slate-600">{wh.detalle}</div>
                </div>
              ))}
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs space-y-2.5">
            <h3 className="text-sm font-bold text-slate-900">¿Necesitas ayuda con integraciones?</h3>
            <p className="text-xs text-slate-500 leading-relaxed">
              Configura notificaciones automáticas o revisa las credenciales de tus plataformas mandantes.
            </p>
            <div className="flex flex-col gap-2 pt-1">
              <Link href="/config" className="btn-outline justify-center w-full">
                <PlatformIcon name="settings" className="w-3.5 h-3.5" />
                Preferencias de notificación
              </Link>
              <Link href="/alertas" className="btn-outline justify-center w-full">
                <PlatformIcon name="alert" className="w-3.5 h-3.5" />
                Revisar alertas de integración
              </Link>
            </div>
          </div>
        </div>
      </div>

      {/* Modal: Conectar / Configurar Plataforma */}
      {modalConectar && (
        <div
          className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950/70 backdrop-blur-sm p-4 overflow-y-auto"
          onClick={() => setModalConectar(false)}
        >
          <div
            className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-lg overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="bg-[#0F172A] text-white px-6 py-5 flex items-center justify-between border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <PlatformIcon name="plug" className="w-5 h-5 text-cyan-400" />
                <h3 className="text-sm font-bold text-white">
                  {editandoInteg
                    ? `Configurar ${editandoInteg.nombre || editandoInteg.tipo}`
                    : "Conectar Nueva Plataforma"}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setModalConectar(false)}
                aria-label="Cerrar"
                className="text-slate-400 hover:text-white p-1 rounded-lg inline-flex items-center"
              >
                <PlatformIcon name="x" className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleGuardarIntegracion} className="p-6 space-y-4">
              <div className="space-y-1.5">
                <label className="text-xs font-bold text-slate-700">Plataforma o Sistema</label>
                <select
                  required
                  disabled={!!editandoInteg}
                  value={formTipo}
                  onChange={(e) => setFormTipo(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 disabled:opacity-60 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                >
                  {editandoInteg ? (
                    <option value={editandoInteg.tipo}>
                      {editandoInteg.nombre || editandoInteg.tipo} ({editandoInteg.tipo})
                    </option>
                  ) : tiposDisponibles.length > 0 ? (
                    tiposDisponibles.map((td) => (
                      <option key={td.tipo} value={td.tipo}>
                        {td.nombre} ({td.tipo})
                      </option>
                    ))
                  ) : (
                    <>
                      <option value="buk">BUK RR.HH. (buk)</option>
                      <option value="siga">SIGA (siga)</option>
                      <option value="workmate">WorkMate (workmate)</option>
                      <option value="metacontratas">MetaContratas (metacontratas)</option>
                      <option value="webcontrol">Webcontrol (webcontrol)</option>
                      <option value="whatsapp">WhatsApp Business API (whatsapp)</option>
                      <option value="gdrive">Google Drive (gdrive)</option>
                    </>
                  )}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-bold text-slate-700">URL o Endpoint de API</label>
                <input
                  type="url"
                  placeholder="https://api.mandante.com/v1"
                  value={formUrl}
                  onChange={(e) => setFormUrl(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                />
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-bold text-slate-700">
                  {editandoInteg ? "Rotar API Key / Token (opcional)" : "API Key / Token de Integración"}
                </label>
                <input
                  type="password"
                  placeholder="••••••••••••••••••••••••"
                  value={formApiKey}
                  onChange={(e) => setFormApiKey(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                />
                <p className="text-[10px] text-slate-400">
                  Las credenciales se transmiten bajo TLS y se custodian en bóveda criptográfica cifrada.
                </p>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-bold text-slate-700">
                  Frecuencia de Sincronización Automática
                </label>
                <select
                  value={formFrecuencia}
                  onChange={(e) => setFormFrecuencia(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                >
                  {FRECUENCIA_OPCIONES.map((f) => (
                    <option key={f.value} value={f.value}>
                      {f.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex justify-end gap-3 pt-3 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setModalConectar(false)}
                  className="btn-outline"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={guardandoConexion}
                  className="btn-primary disabled:opacity-50"
                >
                  {guardandoConexion
                    ? "Guardando..."
                    : editandoInteg
                    ? "Guardar configuración"
                    : "Conectar Plataforma"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Bitácora de Sincronización (SyncLogs) */}
      {modalLogs && (
        <div
          className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950/70 backdrop-blur-sm p-4 overflow-y-auto"
          onClick={() => setModalLogs(null)}
        >
          <div
            className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-2xl overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="bg-[#0F172A] text-white px-6 py-5 flex items-center justify-between border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <PlatformIcon name="clipboard" className="w-5 h-5 text-cyan-400" />
                <div>
                  <h3 className="text-sm font-bold text-white">
                    Bitácora de Sincronización: {modalLogs.nombre || modalLogs.tipo}
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Historial de ejecuciones y registros procesados
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setModalLogs(null)}
                aria-label="Cerrar"
                className="text-slate-400 hover:text-white p-1 rounded-lg inline-flex items-center"
              >
                <PlatformIcon name="x" className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 max-h-[60vh] overflow-y-auto">
              {loadingLogs ? (
                <div className="text-center py-8 text-xs text-slate-400">
                  Cargando registros de bitácora...
                </div>
              ) : logsList.length === 0 ? (
                <div className="text-center py-8 text-xs text-slate-400">
                  No hay corridas de sincronización registradas para esta integración.
                </div>
              ) : (
                <div className="space-y-3">
                  {logsList.map((log) => (
                    <div
                      key={String(log.id)}
                      className="border border-slate-200 rounded-xl p-3.5 bg-slate-50 text-xs flex items-center justify-between gap-4"
                    >
                      <div className="space-y-1">
                        <div className="flex items-center gap-2">
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider ${
                              log.status === "exito"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-rose-100 text-rose-800"
                            }`}
                          >
                            {log.status}
                          </span>
                          <span className="text-slate-500 text-[11px]">
                            {log.started_at ? formatoFechaHora(log.started_at) : "En curso"}
                          </span>
                        </div>
                        {log.mensaje && <div className="text-slate-700 font-medium">{log.mensaje}</div>}
                      </div>

                      <div className="text-right space-y-0.5 shrink-0">
                        <div className="font-bold text-slate-900">
                          {log.registros_procesados} registros
                        </div>
                        {log.duracion_seg != null && (
                          <div className="text-[10px] text-slate-400">{log.duracion_seg}s</div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-slate-50 px-6 py-3 border-t border-slate-200 flex justify-end">
              <button
                type="button"
                onClick={() => setModalLogs(null)}
                className="btn-outline"
              >
                Cerrar
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
