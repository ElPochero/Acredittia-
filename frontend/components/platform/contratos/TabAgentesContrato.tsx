"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import type {
  AgentesContrato,
  Contrato,
  DocumentoFila,
  Sujeto,
} from "@/lib/platform/tipos";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import SubjectDetail from "@/components/platform/SubjectDetail";

interface TabAgentesProps {
  contrato: Contrato;
}

type EstadoConversacion = "nuevo" | "espera" | "aldia" | "pausado";
type FiltroConversacion = "todos" | EstadoConversacion;

type MensajeHilo = {
  id: string;
  from: "w" | "a" | "h"; // w = trabajador, a = agente IA, h = humano (equipo)
  autor?: string;
  texto: string;
  archivo?: string;
  veredicto?: "ok" | "warn";
  veredictoTexto?: string;
  ts: number;
  dayKey: string;
  dayLabel: string;
  hh: string;
};

type HiloTrabajador = {
  sujeto: Sujeto;
  estadoBase: Exclude<EstadoConversacion, "pausado">;
  docsRecibidos: number;
  mensajes: MensajeHilo[];
};

const AVATAR_COLORS = [
  "#3D62F5",
  "#059669",
  "#7C3AED",
  "#D97706",
  "#0F766E",
  "#DB2777",
  "#475569",
];

const ESTADO_META: Record<
  EstadoConversacion,
  { label: string; bg: string; color: string }
> = {
  nuevo: { label: "Respondió", bg: "#dbeafe", color: "#1d4ed8" },
  espera: { label: "Esperando respuesta", bg: "#fef3c7", color: "#b45309" },
  aldia: { label: "Al día", bg: "#dcfce7", color: "#15803d" },
  pausado: { label: "Pausado", bg: "#f3e8ff", color: "#7e22ce" },
};

function iniciales(nombre: string): string {
  return (nombre || "?")
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0] || "")
    .join("")
    .toUpperCase();
}

function primerNombre(nombre: string): string {
  return (nombre || "trabajador").trim().split(/\s+/)[0] || "trabajador";
}

function colorPorId(id: string): string {
  let acc = 0;
  for (let i = 0; i < id.length; i++) acc = (acc * 31 + id.charCodeAt(i)) | 0;
  return AVATAR_COLORS[Math.abs(acc) % AVATAR_COLORS.length];
}

function metaFecha(iso: string | null | undefined): {
  ts: number;
  dayKey: string;
  dayLabel: string;
  hh: string;
} {
  const d = iso ? new Date(iso) : new Date();
  const valid = !Number.isNaN(d.getTime()) ? d : new Date();
  const hoy = new Date();
  hoy.setHours(0, 0, 0, 0);
  const dia = new Date(valid);
  dia.setHours(0, 0, 0, 0);
  const diffDias = Math.round((dia.getTime() - hoy.getTime()) / 86_400_000);

  let dayLabel: string;
  if (diffDias >= 0) dayLabel = "Hoy";
  else if (diffDias === -1) dayLabel = "Ayer";
  else if (diffDias > -7) dayLabel = `Hace ${-diffDias} días`;
  else
    dayLabel = valid.toLocaleDateString("es-CL", {
      day: "2-digit",
      month: "short",
    });

  const hh = valid.toLocaleTimeString("es-CL", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  const dayKey = `${valid.getFullYear()}-${valid.getMonth() + 1}-${valid.getDate()}`;
  return { ts: valid.getTime(), dayKey, dayLabel, hh };
}

function parseMetaRespuesta(raw: string): {
  origen?: string;
  sujeto_id?: string | null;
  autor?: string;
  respuesta: string;
} {
  try {
    const obj = JSON.parse(raw);
    if (obj && typeof obj === "object") {
      const rec = obj as Record<string, unknown>;
      return {
        origen: typeof rec.origen === "string" ? rec.origen : undefined,
        sujeto_id: typeof rec.sujeto_id === "string" ? rec.sujeto_id : null,
        autor: typeof rec.autor === "string" ? rec.autor : undefined,
        respuesta:
          typeof rec.respuesta === "string" ? rec.respuesta : raw,
      };
    }
  } catch {
    // Texto plano
  }
  return { respuesta: raw };
}

export function TabAgentesContrato({ contrato }: TabAgentesProps) {
  const [personal, setPersonal] = useState<Sujeto[]>([]);
  const [docs, setDocs] = useState<DocumentoFila[]>([]);
  const [agentes, setAgentes] = useState<AgentesContrato | null>(null);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState("");

  const [busqueda, setBusqueda] = useState("");
  const [filtro, setFiltro] = useState<FiltroConversacion>("todos");
  const [seleccionadoId, setSeleccionadoId] = useState<string | null>(null);
  const [humanControl, setHumanControl] = useState<Record<string, boolean>>({});
  const [fichaWorkerId, setFichaWorkerId] = useState<string | null>(null);
  const [soloLectura] = useState(() => Api.esVisor(Api.currentUser()));

  const [borrador, setBorrador] = useState("");
  const [enviando, setEnviando] = useState(false);
  const msgsEndRef = useRef<HTMLDivElement>(null);

  const cargar = async () => {
    setCargando(true);
    setError("");
    try {
      const [resPer, resAg, resDocs] = await Promise.all([
        Api.contratos.personal(contrato.id, { page_size: 100 }),
        Api.contratos.agentes(contrato.id),
        Api.documentos
          .listar({
            contrato_id: contrato.id,
            ambito: "personal",
            page_size: 100,
          })
          .catch(() => ({ items: [] as DocumentoFila[] })),
      ]);
      setPersonal(resPer.items || []);
      setAgentes({
        contrato_id: resAg.contrato_id,
        conversaciones: resAg.conversaciones || [],
        avisos_whatsapp: resAg.avisos_whatsapp || [],
        totales: resAg.totales || { conversaciones: 0, avisos_whatsapp: 0 },
      });
      setDocs(resDocs.items || []);
    } catch (e) {
      setError(Api.mensajeError(e));
    } finally {
      setCargando(false);
    }
  };

  useEffect(() => {
    setSeleccionadoId(null);
    setFiltro("todos");
    setBusqueda("");
    setFichaWorkerId(null);
    cargar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contrato.id]);

  // Construye hilos cronológicos por trabajador combinando documentos, avisos WhatsApp y chat persistido
  const hilos: HiloTrabajador[] = useMemo(() => {
    const avisos = agentes?.avisos_whatsapp || [];
    const convs = agentes?.conversaciones || [];

    return personal.map((s) => {
      const msgs: MensajeHilo[] = [];
      const docsSujeto = docs.filter((d) => d.dueno?.id === s.id);
      let docsRecibidos = 0;

      // 1. Documentos del trabajador: solicitudes del agente + entregas del trabajador con veredicto IA
      const pendientes: DocumentoFila[] = [];
      for (const d of docsSujeto) {
        const subido =
          d.archivos_count > 0 ||
          d.estado_calc === "ok" ||
          d.estado_calc === "porvenc" ||
          Boolean(d.ia_resultado);
        if (subido) {
          docsRecibidos += 1;
          const f = metaFecha(contrato.fecha_inicio);
          const iaRes = (d.ia_resultado || "").toLowerCase();
          const veredictoOk =
            d.estado_calc === "ok" || iaRes === "aprobado";
          const veredictoWarn =
            d.estado_calc === "venc" ||
            d.estado_calc === "porvenc" ||
            iaRes === "rechazado" ||
            iaRes === "observado";
          msgs.push({
            id: `doc-${d.id}`,
            from: "w",
            texto: `Documento enviado: ${d.titulo}`,
            archivo: `${d.titulo}.pdf`,
            veredicto: veredictoWarn ? "warn" : veredictoOk ? "ok" : undefined,
            veredictoTexto: veredictoWarn
              ? "Requiere acción del trabajador"
              : veredictoOk
                ? "Documento validado y cargado"
                : undefined,
            ...f,
          });
        } else if (d.obligatorio) {
          pendientes.push(d);
        }
      }

      if (pendientes.length > 0) {
        const nombres = pendientes
          .slice(0, 3)
          .map((p) => p.titulo)
          .join(", ");
        const extra =
          pendientes.length > 3 ? ` y ${pendientes.length - 3} más` : "";
        const f = metaFecha(contrato.fecha_inicio);
        msgs.push({
          id: `req-${s.id}`,
          from: "a",
          texto: `Hola ${primerNombre(s.nombre)}, para acreditar en ${contrato.nombre} necesitamos: ${nombres}${extra}. Puedes enviarme foto o PDF por aquí.`,
          veredicto: "warn",
          veredictoTexto: "Requiere acción del trabajador",
          ...f,
        });
      }

      // 2. Avisos reales de WhatsApp ligados a este trabajador
      for (const av of avisos) {
        if (av.sujeto_id && av.sujeto_id !== s.id) continue;
        if (!av.sujeto_id && personal.length > 1) continue;
        const f = metaFecha(av.created_at);
        msgs.push({
          id: `av-${av.id}`,
          from: "a",
          texto: av.descripcion ? `${av.titulo}: ${av.descripcion}` : av.titulo,
          veredicto:
            av.severidad === "critica" || av.severidad === "alta"
              ? "warn"
              : undefined,
          veredictoTexto:
            av.severidad === "critica" || av.severidad === "alta"
              ? "Requiere acción del trabajador"
              : undefined,
          ...f,
        });
      }

      // 3. Mensajes persistidos en chat_historial (intervención humana o chat)
      for (const cv of convs) {
        const meta = parseMetaRespuesta(cv.respuesta_ia);
        if (meta.sujeto_id && meta.sujeto_id !== s.id) continue;
        if (!meta.sujeto_id && personal.length > 1) continue;
        const f = metaFecha(cv.created_at);
        if (meta.origen === "humano") {
          msgs.push({
            id: `h-${cv.id}`,
            from: "h",
            autor: meta.autor || "Equipo de acreditación",
            texto: cv.mensaje_usuario,
            ...f,
          });
        } else {
          msgs.push({
            id: `u-${cv.id}`,
            from: "w",
            texto: cv.mensaje_usuario,
            ...f,
          });
          msgs.push({
            id: `a-${cv.id}`,
            from: "a",
            texto: meta.respuesta,
            ...f,
          });
        }
      }

      // Mensaje inicial de bienvenida si aún no hay historial para este trabajador
      if (msgs.length === 0) {
        const f = metaFecha(contrato.fecha_inicio);
        const pct = s.stats?.cumplimiento_pct ?? 0;
        msgs.push({
          id: `init-${s.id}`,
          from: "a",
          texto:
            pct >= 100
              ? `¡Hola ${primerNombre(s.nombre)}! Tu expediente en ${contrato.nombre} está 100% al día.`
              : `Hola ${primerNombre(s.nombre)}, soy el agente de acreditación de ACREDITTIA para ${contrato.nombre}. Te avisaré por WhatsApp cuando falte o esté por vencer un documento.`,
          veredicto: pct >= 100 ? "ok" : undefined,
          veredictoTexto: pct >= 100 ? "Documentación al día" : undefined,
          ...f,
        });
      }

      msgs.sort((a, b) => a.ts - b.ts);

      const pct = s.stats?.cumplimiento_pct ?? 0;
      const tienePend =
        pendientes.length > 0 ||
        (s.stats?.total || 0) > (s.stats?.ok || 0) ||
        s.estado === "venc";
      const ultimo = msgs[msgs.length - 1];
      let estadoBase: Exclude<EstadoConversacion, "pausado">;
      if (!tienePend && (pct >= 100 || s.estado === "ok")) {
        estadoBase = "aldia";
      } else if (ultimo?.from === "w" || docsRecibidos > 0) {
        estadoBase = tienePend ? "nuevo" : "aldia";
      } else {
        estadoBase = "espera";
      }

      return {
        sujeto: s,
        estadoBase,
        docsRecibidos,
        mensajes: msgs,
      };
    });
  }, [personal, docs, agentes, contrato.nombre, contrato.fecha_inicio]);

  const estadoDe = (h: HiloTrabajador): EstadoConversacion =>
    humanControl[h.sujeto.id] ? "pausado" : h.estadoBase;

  const hilosFiltrados = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return hilos.filter((h) => {
      const est = estadoDe(h);
      if (filtro !== "todos" && est !== filtro) return false;
      if (q) {
        const txt = `${h.sujeto.nombre} ${h.sujeto.rut || ""} ${h.sujeto.cargo || ""}`.toLowerCase();
        if (!txt.includes(q)) return false;
      }
      return true;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hilos, busqueda, filtro, humanControl]);

  const seleccionado =
    hilos.find((h) => h.sujeto.id === seleccionadoId) ||
    hilosFiltrados[0] ||
    hilos[0] ||
    null;

  useEffect(() => {
    if (seleccionado && seleccionado.sujeto.id !== seleccionadoId) {
      setSeleccionadoId(seleccionado.sujeto.id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seleccionado?.sujeto.id]);

  useEffect(() => {
    msgsEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [seleccionado?.sujeto.id, seleccionado?.mensajes.length]);

  // 4 KPIs (Tarea 4.3)
  const totalConversaciones = hilos.length;
  const totalDocsRecibidos = hilos.reduce((acc, h) => acc + h.docsRecibidos, 0);
  const totalEsperando = hilos.filter((h) => estadoDe(h) === "espera").length;
  const totalIntervencion = hilos.filter(
    (h) =>
      humanControl[h.sujeto.id] ||
      h.mensajes.some((m) => m.from === "h"),
  ).length;

  const enviarMensaje = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!seleccionado || soloLectura) return;
    const texto = borrador.trim();
    if (!texto || enviando) return;
    setEnviando(true);
    try {
      const creado = await Api.contratos.enviarMensajeAgente(contrato.id, {
        sujeto_id: seleccionado.sujeto.id,
        mensaje: texto,
      });
      setBorrador("");
      setAgentes((prev) => ({
        contrato_id: contrato.id,
        conversaciones: [
          {
            id: creado.id,
            user_id: creado.user_id,
            mensaje_usuario: creado.mensaje_usuario,
            respuesta_ia: creado.respuesta_ia,
            created_at: creado.created_at,
          },
          ...(prev?.conversaciones || []),
        ],
        avisos_whatsapp: prev?.avisos_whatsapp || [],
        totales: {
          conversaciones: (prev?.conversaciones.length || 0) + 1,
          avisos_whatsapp: prev?.avisos_whatsapp.length || 0,
        },
      }));
      toast.success("Mensaje enviado y registrado");
    } catch (err) {
      toast.error(Api.mensajeError(err));
    } finally {
      setEnviando(false);
    }
  };

  if (fichaWorkerId) {
    return (
      <div className="w-full">
        <SubjectDetail
          tipo="personal"
          id={fichaWorkerId}
          contratoIdContext={contrato.id}
          onBack={() => {
            setFichaWorkerId(null);
            cargar();
          }}
        />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Cabecera */}
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h3 className="text-[#1E293B] text-[0.98rem] font-bold m-0">
            Agentes de WhatsApp
          </h3>
          <p className="text-[0.78rem] text-slate-500 mt-0.5 mb-0">
            Conversaciones del agente IA con cada trabajador del contrato: qué pidió, qué recibió y
            qué quedó pendiente.
          </p>
        </div>
        <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-700 text-[0.72rem] font-bold">
          <span className="w-2 h-2 rounded-full bg-emerald-500" aria-hidden="true" />
          Módulo Agentes WhatsApp · activo
        </span>
      </div>

      {error && (
        <p
          role="alert"
          className="rounded-lg bg-red-50 px-4 py-2 text-sm text-red-700 border border-red-200"
        >
          {error}
        </p>
      )}

      {/* 4 KPIs */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {[
          { label: "Conversaciones", valor: totalConversaciones, color: "#64748B" },
          {
            label: "Documentos recibidos por WhatsApp",
            valor: totalDocsRecibidos,
            color: "#15803d",
          },
          { label: "Esperando respuesta", valor: totalEsperando, color: "#b45309" },
          { label: "Intervención humana", valor: totalIntervencion, color: "#1d4ed8" },
        ].map((k) => (
          <div
            key={k.label}
            className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm border-t-[3px]"
            style={{ borderTopColor: k.color }}
          >
            <div className="text-[0.72rem] font-medium text-slate-500 leading-snug">
              {k.label}
            </div>
            <div className="text-[1.4rem] font-extrabold text-[#0F172A] mt-1 leading-none">
              {cargando ? "…" : k.valor}
            </div>
          </div>
        ))}
      </div>

      {/* Bandeja dividida .ag-wrap */}
      {cargando ? (
        <div className="rounded-[14px] border border-slate-200 bg-white p-10 text-center text-sm text-slate-400">
          Cargando bandeja de conversaciones...
        </div>
      ) : hilos.length === 0 ? (
        <div className="rounded-[14px] border border-slate-200 bg-white p-10 text-center text-sm text-slate-500">
          Este contrato aún no tiene trabajadores asignados. Agrega personal en la pestaña Personal
          para iniciar el seguimiento por WhatsApp.
        </div>
      ) : (
        <div className="ag-wrap grid grid-cols-1 lg:grid-cols-[320px_1fr] border border-slate-200 rounded-[14px] overflow-hidden bg-white lg:h-[640px] shadow-sm">
          {/* Panel izquierdo: buscador, filtros y lista */}
          <aside className="flex flex-col border-b lg:border-b-0 lg:border-r border-slate-200 min-h-0 max-h-[340px] lg:max-h-none">
            <div className="p-2.5 border-b border-slate-200 space-y-2 bg-white">
              <div className="relative">
                <input
                  type="text"
                  aria-label="Buscar trabajador"
                  value={busqueda}
                  onChange={(e) => setBusqueda(e.target.value)}
                  placeholder="Buscar trabajador…"
                  className="w-full h-9 pl-3 pr-8 rounded-lg border border-slate-200 bg-slate-50/70 text-[0.8rem] text-slate-800 outline-none focus:bg-white focus:border-blue-500"
                />
                {busqueda && (
                  <button
                    type="button"
                    aria-label="Limpiar búsqueda"
                    onClick={() => setBusqueda("")}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 cursor-pointer"
                  >
                    <PlatformIcon name="x" className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    ["todos", "Todos"],
                    ["nuevo", "Respondió"],
                    ["espera", "Esperando"],
                    ["aldia", "Al día"],
                    ["pausado", "Pausado"],
                  ] as [FiltroConversacion, string][]
                ).map(([k, lbl]) => {
                  const activo = filtro === k;
                  return (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setFiltro(k)}
                      className={`px-2.5 py-1 rounded-full text-[0.7rem] font-semibold transition-colors cursor-pointer ${
                        activo
                          ? "bg-[#3D62F5] text-white"
                          : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                      }`}
                    >
                      {lbl}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex-1 overflow-y-auto divide-y divide-slate-100">
              {hilosFiltrados.length === 0 ? (
                <div className="p-5 text-center text-xs text-slate-400">
                  Sin conversaciones para este filtro
                </div>
              ) : (
                hilosFiltrados.map((h) => {
                  const est = estadoDe(h);
                  const meta = ESTADO_META[est];
                  const ultimo = h.mensajes[h.mensajes.length - 1];
                  const activo = seleccionado?.sujeto.id === h.sujeto.id;
                  const prefijo =
                    ultimo?.from === "a"
                      ? "Agente: "
                      : ultimo?.from === "h"
                        ? "Tú: "
                        : "";
                  const preview = ultimo?.archivo
                    ? `Archivo ${ultimo.archivo}`
                    : ultimo?.texto || "Sin mensajes";

                  return (
                    <button
                      key={h.sujeto.id}
                      type="button"
                      onClick={() => setSeleccionadoId(h.sujeto.id)}
                      className={`w-full text-left flex items-start gap-2.5 px-3 py-2.5 transition-colors cursor-pointer ${
                        activo ? "bg-blue-50/80" : "bg-white hover:bg-slate-50"
                      }`}
                    >
                      <span
                        aria-hidden="true"
                        className="w-9 h-9 rounded-full text-white text-xs font-bold grid place-items-center shrink-0 mt-0.5"
                        style={{ backgroundColor: colorPorId(h.sujeto.id) }}
                      >
                        {iniciales(h.sujeto.nombre)}
                      </span>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[0.82rem] font-bold text-slate-900 truncate">
                            {h.sujeto.nombre}
                          </span>
                          <span className="text-[0.68rem] text-slate-400 whitespace-nowrap shrink-0">
                            {ultimo?.dayLabel === "Hoy"
                              ? ultimo.hh
                              : ultimo?.dayLabel || "—"}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 mt-0.5">
                          <span className="text-[0.74rem] text-slate-500 truncate">
                            {prefijo}
                            {preview}
                          </span>
                          {est === "nuevo" && (
                            <span
                              className="w-2 h-2 rounded-full bg-blue-600 shrink-0"
                              aria-label="Respuesta nueva"
                            />
                          )}
                        </div>
                        <span
                          className="inline-block mt-1.5 px-2 py-0.5 rounded-full text-[0.64rem] font-bold"
                          style={{ backgroundColor: meta.bg, color: meta.color }}
                        >
                          {meta.label}
                        </span>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          {/* Panel derecho: cabecera trabajador + hilo cronológico + barra de envío */}
          {seleccionado && (
            <section className="flex flex-col min-h-0 min-w-0">
              {/* Cabecera del trabajador */}
              <div className="px-4 py-3 border-b border-slate-200 bg-white flex flex-wrap items-center gap-3">
                <span
                  aria-hidden="true"
                  className="w-10 h-10 rounded-full text-white text-sm font-bold grid place-items-center shrink-0"
                  style={{ backgroundColor: colorPorId(seleccionado.sujeto.id) }}
                >
                  {iniciales(seleccionado.sujeto.nombre)}
                </span>
                <div className="flex-1 min-w-[160px]">
                  <div className="font-bold text-[0.9rem] text-[#0F172A] truncate">
                    {seleccionado.sujeto.nombre}
                  </div>
                  <div className="text-[0.74rem] text-slate-500 truncate">
                    {seleccionado.sujeto.telefono || "Sin teléfono"} ·{" "}
                    {seleccionado.sujeto.cargo || "Sin cargo"} ·{" "}
                    <span
                      className={`font-bold ${
                        (seleccionado.sujeto.stats?.cumplimiento_pct ?? 0) >= 70
                          ? "text-emerald-700"
                          : (seleccionado.sujeto.stats?.cumplimiento_pct ?? 0) >= 40
                            ? "text-amber-700"
                            : "text-red-700"
                      }`}
                    >
                      {seleccionado.sujeto.stats?.cumplimiento_pct ?? 0}% acreditado
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-2 flex-wrap">
                  <button
                    type="button"
                    onClick={() => setFichaWorkerId(seleccionado.sujeto.id)}
                    className="h-8 px-3 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-bold text-slate-700 cursor-pointer"
                  >
                    Ver ficha
                  </button>
                  {!soloLectura && (
                    <button
                      type="button"
                      onClick={() => {
                        const sid = seleccionado.sujeto.id;
                        const next = !humanControl[sid];
                        setHumanControl((prev) => ({ ...prev, [sid]: next }));
                        toast.info(
                          next
                            ? `IA pausada para ${seleccionado.sujeto.nombre}. Tienes el control.`
                            : `Conversación de ${seleccionado.sujeto.nombre} devuelta al agente IA.`,
                        );
                      }}
                      className={`h-8 px-3 rounded-lg text-xs font-bold transition-colors cursor-pointer ${
                        humanControl[seleccionado.sujeto.id]
                          ? "bg-[#3D62F5] hover:bg-[#2448E0] text-white"
                          : "border border-slate-300 bg-white hover:bg-slate-50 text-slate-700"
                      }`}
                    >
                      {humanControl[seleccionado.sujeto.id]
                        ? "Devolver al agente"
                        : "Pausar IA / Tomar control"}
                    </button>
                  )}
                </div>
              </div>

              {/* Hilo de mensajes */}
              <div className="flex-1 overflow-y-auto px-4 py-4 bg-[#f4f6f9] space-y-2.5 min-h-[300px]">
                {seleccionado.mensajes.map((m, idx) => {
                  const prev = idx > 0 ? seleccionado.mensajes[idx - 1] : null;
                  const mostrarSep = !prev || prev.dayKey !== m.dayKey;
                  const esSalida = m.from !== "w";

                  return (
                    <React.Fragment key={m.id}>
                      {mostrarSep && (
                        <div className="flex justify-center my-2">
                          <span className="px-2.5 py-0.5 rounded-full bg-slate-200/80 text-slate-600 text-[0.68rem] font-semibold">
                            {m.dayLabel}
                          </span>
                        </div>
                      )}
                      <div
                        className={`flex ${esSalida ? "justify-end" : "justify-start"}`}
                      >
                        <div
                          className={`max-w-[78%] rounded-xl px-3 py-2 text-[0.8rem] leading-relaxed border shadow-xs ${
                            esSalida
                              ? "bg-[#e7f0ff] border-[#cddcfb] text-slate-900"
                              : "bg-white border-slate-200 text-slate-900"
                          }`}
                        >
                          {m.from === "a" && (
                            <div className="text-[0.68rem] font-bold text-blue-700 mb-0.5">
                              Agente ACREDITTIA
                            </div>
                          )}
                          {m.from === "h" && (
                            <div className="text-[0.68rem] font-bold text-purple-700 mb-0.5">
                              Tú ({m.autor || "equipo de acreditación"})
                            </div>
                          )}

                          {m.archivo ? (
                            <div className="flex items-center gap-2 rounded-lg bg-slate-50 border border-slate-200 px-2.5 py-2 my-1">
                              <PlatformIcon
                                name="file"
                                className="w-4 h-4 text-blue-600 shrink-0"
                              />
                              <span className="font-semibold text-slate-800 text-xs break-all">
                                {m.archivo}
                              </span>
                            </div>
                          ) : (
                            <div className="whitespace-pre-wrap">{m.texto}</div>
                          )}

                          {m.veredicto && m.veredictoTexto && (
                            <div
                              className={`mt-1.5 inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.68rem] font-bold ${
                                m.veredicto === "ok"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-amber-100 text-amber-800"
                              }`}
                            >
                              <PlatformIcon
                                name={m.veredicto === "ok" ? "checkCircle" : "alert"}
                                className="w-3 h-3"
                              />
                              {m.veredictoTexto}
                            </div>
                          )}

                          <div className="mt-1 text-[0.65rem] text-slate-400 text-right">
                            {m.hh}
                            {esSalida ? " · enviado" : ""}
                          </div>
                        </div>
                      </div>
                    </React.Fragment>
                  );
                })}
                <div ref={msgsEndRef} />
              </div>

              {/* Barra inferior de envío / nota */}
              <div className="p-3 border-t border-slate-200 bg-white space-y-2">
                <div
                  className={`text-[0.72rem] font-medium px-2.5 py-1.5 rounded-lg ${
                    humanControl[seleccionado.sujeto.id]
                      ? "bg-purple-50 text-purple-800 border border-purple-100"
                      : "bg-slate-50 text-slate-500 border border-slate-100"
                  }`}
                >
                  {humanControl[seleccionado.sujeto.id]
                    ? "Intervención humana activa: el agente IA está pausado para este trabajador."
                    : "El agente está respondiendo automáticamente. Puedes escribir para intervenir o dejar una nota."}
                </div>
                {!soloLectura && (
                  <form onSubmit={enviarMensaje} className="flex items-center gap-2">
                    <input
                      type="text"
                      aria-label={`Mensaje para ${seleccionado.sujeto.nombre}`}
                      value={borrador}
                      onChange={(e) => setBorrador(e.target.value)}
                      placeholder={`Escribe un mensaje a ${primerNombre(seleccionado.sujeto.nombre)}…`}
                      className="flex-1 h-9 px-3 rounded-lg border border-slate-300 text-xs text-slate-800 outline-none focus:border-blue-500"
                    />
                    <button
                      type="submit"
                      disabled={enviando || !borrador.trim()}
                      className="h-9 px-4 rounded-lg bg-[#3D62F5] hover:bg-[#2448E0] text-white text-xs font-bold inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                    >
                      <PlatformIcon name="send" className="w-3.5 h-3.5" />
                      {enviando ? "Enviando..." : "Enviar"}
                    </button>
                  </form>
                )}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
