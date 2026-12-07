"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type {
  Alerta,
  AlertaPatch,
  Contrato,
  OrigenAlerta,
  ParamsAlertas,
  ResumenAlertas,
} from "@/lib/platform/tipos";
import { Chip, Modal, SEVERIDAD_LABEL } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

type AmbitoFiltro = "" | "personal" | "equipo" | "empresa";
type LecturaFiltro = "" | "no_leidas" | "en_gestion";

const ORIGEN_LBL: Record<string, string> = {
  vencimiento: "Vencimiento",
  ia: "IA",
  integracion: "Integración",
  sistema: "Sistema",
};

const AMBITO_LBL: Record<string, string> = {
  personal: "Personal",
  equipo: "Equipos",
  empresa: "Empresa",
};

const TABS = ["Todas", "Críticas", "Advertencias", "Informativas", "Resueltas"] as const;

const AVATAR_COLORS = [
  "#3D62F5",
  "#0284C7",
  "#059669",
  "#D97706",
  "#7C3AED",
  "#0D9488",
  "#475569",
];

function colorAvatar(nombre: string): string {
  let sum = 0;
  for (let i = 0; i < nombre.length; i++) sum += nombre.charCodeAt(i);
  return AVATAR_COLORS[sum % AVATAR_COLORS.length];
}

function iniciales(nombre: string): string {
  const parts = (nombre || "?").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
}

function fecha(iso: string) {
  return new Date(iso).toLocaleDateString("es-CL", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

/** Aplica un cambio del usuario antes de que responda el backend. */
function aplicar(a: Alerta, cambios: AlertaPatch): Alerta {
  const ahora = new Date().toISOString();
  const resuelta = cambios.resuelta ?? a.resuelta;
  return {
    ...a,
    leida: cambios.leida ?? a.leida,
    resuelta,
    estado:
      cambios.estado ??
      (cambios.resuelta === true ? "resuelta" : cambios.resuelta === false ? "nueva" : a.estado),
    leida_at: cambios.leida === undefined ? a.leida_at : cambios.leida ? ahora : null,
    resuelta_at: cambios.resuelta === undefined ? a.resuelta_at : resuelta ? ahora : null,
  };
}

export default function AlertasPage() {
  const { puedeEditar } = getPermisos(typeof window !== "undefined" ? Api.currentUser() : null);
  const [loading, setLoading] = useState(true);
  const [lista, setLista] = useState<Alerta[]>([]);
  const [resumen, setResumen] = useState<ResumenAlertas | null>(null);
  const [contratos, setContratos] = useState<Contrato[]>([]);

  // Pestaña superior (controla severidad y estado resuelto; no se duplica en select)
  const [tab, setTab] = useState<string>("Todas");

  // Filtros ortogonales (.view-filters)
  const [q, setQ] = useState("");
  const [ambito, setAmbito] = useState<AmbitoFiltro>("");
  const [origen, setOrigen] = useState("");
  const [faenaContrato, setFaenaContrato] = useState("");
  const [lectura, setLectura] = useState<LecturaFiltro>("");

  // Paginación y detalle
  const [pagina, setPagina] = useState(1);
  const [total, setTotal] = useState(0);
  const [totalPaginas, setTotalPaginas] = useState(1);
  const [detalle, setDetalle] = useState<Alerta | null>(null);
  const [abrirId, setAbrirId] = useState<string | null>(null);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");

  useEffect(() => {
    Api.contratos
      .listar({ page_size: 100 })
      .then((res) => setContratos(res.items || []))
      .catch(() => setContratos([]));
  }, []);

  const opcionesFaenas = useMemo(() => {
    const mapa = new Map<string, string>();
    contratos.forEach((c) => {
      if (c.faena?.id && c.faena?.nombre) {
        mapa.set(c.faena.id, c.faena.nombre);
      }
    });
    return Array.from(mapa.entries())
      .map(([id, nombre]) => ({ id, nombre }))
      .sort((a, b) => a.nombre.localeCompare(b.nombre, "es"));
  }, [contratos]);

  /** Filtros de la pestaña activa + filtros ortogonales, resueltos por el backend. */
  function filtros(): ParamsAlertas {
    const base: ParamsAlertas = {
      page: pagina,
      page_size: 20,
      search: q.trim() || undefined,
      ambito: ambito || undefined,
      origen: origen ? (origen as OrigenAlerta) : undefined,
    };

    if (faenaContrato.startsWith("faena:")) {
      base.faena_id = faenaContrato.slice(6);
    } else if (faenaContrato.startsWith("contrato:")) {
      base.contrato_id = faenaContrato.slice(9);
    }

    if (lectura === "no_leidas") {
      base.leida = false;
    } else if (lectura === "en_gestion" && tab !== "Resueltas") {
      base.estado = "en_progreso";
    }

    if (tab === "Resueltas") return { ...base, estado: "resuelta", solo_activas: false };
    if (tab === "Críticas") return { ...base, severidad: "critica" };
    if (tab === "Advertencias") return { ...base, severidad: "advertencia,alta" };
    if (tab === "Informativas") return { ...base, severidad: "informativa,media,baja" };
    return base;
  }

  function cambiarTab(t: string) {
    setTab(t);
    setPagina(1);
    if (t === "Resueltas" && lectura === "en_gestion") {
      setLectura("");
    }
  }

  function notificarCampana(noLeidas?: number) {
    if (typeof window === "undefined") return;
    window.dispatchEvent(
      new CustomEvent("alertas:actualizadas", {
        detail: {
          ...(typeof noLeidas === "number" ? { no_leidas: noLeidas } : {}),
          source: "alertas-page",
        },
      })
    );
  }

  async function cargar() {
    if (!getPermisos(Api.currentUser()).puedeVerAlertas) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const [pag, res] = await Promise.all([
        Api.alertas.listar(filtros()),
        Api.alertas.resumen(),
      ]);
      setLista(pag.items || []);
      setTotal(pag.total || 0);
      setTotalPaginas(pag.total_pages || 1);
      setResumen(res);
      notificarCampana(res?.no_leidas);
    } catch (e) {
      setError(Api.mensajeError(e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    const sp = new URLSearchParams(window.location.search);
    const f = sp.get("filtro");
    const est = sp.get("estado");
    const inicial =
      f === "criticas" || est === "criticas"
        ? "Críticas"
        : f === "resueltas" || est === "resueltas" || est === "resuelta"
        ? "Resueltas"
        : f === "advertencias" || est === "advertencias"
        ? "Advertencias"
        : f === "informativas" || est === "informativas"
        ? "Informativas"
        : "Todas";
    setTab(inicial);
    if (est === "no_leidas") setLectura("no_leidas");
    else if (est === "en_progreso" || est === "en_gestion") setLectura("en_gestion");
    setAbrirId(sp.get("alerta"));
  }, []);

  useEffect(() => {
    const onExterno = (e: Event) => {
      const detail = (e as CustomEvent<{ source?: string }>).detail;
      if (detail?.source === "alertas-page") return;
      void cargar();
    };
    window.addEventListener("alertas:actualizadas", onExterno);
    return () => window.removeEventListener("alertas:actualizadas", onExterno);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, ambito, origen, faenaContrato, lectura, pagina, q]);

  useEffect(() => {
    const t = setTimeout(cargar, q ? 300 : 0);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, ambito, origen, faenaContrato, lectura, pagina, q]);

  function reemplazar(a: Alerta) {
    setLista((prev) => prev.map((x) => (x.id === a.id ? a : x)));
    setDetalle((d) => (d?.id === a.id ? a : d));
  }

  async function marcarLeida(a: Alerta) {
    if (a.leida) return;
    reemplazar(aplicar(a, { leida: true }));
    try {
      reemplazar(await Api.alertas.editar(a.id, { leida: true }));
      const res = await Api.alertas.resumen();
      setResumen(res);
      notificarCampana(res?.no_leidas);
    } catch (e) {
      reemplazar(a);
      setError(Api.mensajeError(e));
    }
  }

  async function cambiar(a: Alerta, cambios: AlertaPatch) {
    setGuardando(true);
    setError("");
    reemplazar(aplicar(a, cambios));
    try {
      const r = await Api.alertas.editar(a.id, cambios);
      reemplazar(r);
      setAviso(
        r.resuelta ? `Alerta resuelta: ${r.titulo}` : `Alerta actualizada: ${r.titulo}`
      );
      if (r.resuelta) setDetalle(null);
      await cargar();
    } catch (e) {
      reemplazar(a);
      setError(Api.mensajeError(e));
    } finally {
      setGuardando(false);
    }
  }

  async function marcarTodas() {
    setError("");
    try {
      const { marcadas } = await Api.alertas.marcarLeidas();
      setAviso(`${marcadas} alerta(s) marcadas como leídas`);
      await cargar();
    } catch (e) {
      setError(Api.mensajeError(e));
    }
  }

  useEffect(() => {
    if (!abrirId || loading) return;
    const a = lista.find((x) => x.id === abrirId);
    setAbrirId(null);
    if (!a) return;
    setDetalle(a);
    marcarLeida(a);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [abrirId, loading, lista]);

  const hayFiltros = Boolean(q || ambito || origen || faenaContrato || lectura);
  const inicioRango = total === 0 ? 0 : (pagina - 1) * 20 + 1;
  const finRango = Math.min(pagina * 20, total);

  function rutaSujeto(a: Alerta): string | null {
    if (!a.sujeto_id) return null;
    return a.sujeto_tipo === "equipo"
      ? `/equipos/${a.sujeto_id}`
      : `/personal/${a.sujeto_id}`;
  }

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* Header (.view-head) */}
      <div className="view-head">
        <div>
          <h2>Alertas</h2>
          <p>Supervisa y gestiona las alertas críticas y preventivas que requieren atención.</p>
        </div>
        <div className="view-head-actions">
          {puedeEditar && (
            <button
              type="button"
              onClick={marcarTodas}
              disabled={loading || (resumen?.no_leidas ?? 0) === 0}
              className="btn-outline disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <PlatformIcon name="check" className="w-3.5 h-3.5" />
              Marcar todas como leídas
              {resumen?.no_leidas ? (
                <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-blue-100 text-blue-700">
                  {resumen.no_leidas}
                </span>
              ) : null}
            </button>
          )}
          <Link href="/config" className="btn-outline">
            <PlatformIcon name="settings" className="w-3.5 h-3.5" />
            Configurar notificaciones
          </Link>
        </div>
      </div>

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-800 rounded-xl p-3.5 text-xs font-medium" role="alert">
          {error}
        </div>
      )}
      {aviso && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl p-3.5 text-xs font-medium flex items-center justify-between" role="status">
          <span>{aviso}</span>
          <button
            type="button"
            onClick={() => setAviso("")}
            className="text-emerald-700 hover:text-emerald-900 font-bold ml-3"
            aria-label="Cerrar aviso"
          >
            <PlatformIcon name="x" className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* 4 KPIs (.dkpis5 en 4 columnas, clicables por pestaña) */}
      <div className="dkpis5" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}>
        <button
          type="button"
          onClick={() => cambiarTab("Críticas")}
          aria-pressed={tab === "Críticas"}
          className={`dkpi5 text-left cursor-pointer transition-all ${
            tab === "Críticas" ? "!border-red-400 ring-1 ring-red-200" : ""
          }`}
        >
          <div className="ic5 text-red-600" style={{ background: "rgba(239,68,68,.15)" }}>
            <PlatformIcon name="xcircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Críticas</div>
            <div className="kn text-red-600">{resumen?.criticas ?? 0}</div>
            <div className="ks bad">requieren atención</div>
          </div>
        </button>

        <button
          type="button"
          onClick={() => cambiarTab("Advertencias")}
          aria-pressed={tab === "Advertencias"}
          className={`dkpi5 text-left cursor-pointer transition-all ${
            tab === "Advertencias" ? "!border-amber-400 ring-1 ring-amber-200" : ""
          }`}
        >
          <div className="ic5 text-amber-600" style={{ background: "rgba(245,158,11,.15)" }}>
            <PlatformIcon name="alert" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Advertencias</div>
            <div className="kn text-amber-600">{resumen?.advertencias ?? 0}</div>
            <div className="ks warn">por vencer o altas</div>
          </div>
        </button>

        <button
          type="button"
          onClick={() => cambiarTab("Informativas")}
          aria-pressed={tab === "Informativas"}
          className={`dkpi5 text-left cursor-pointer transition-all ${
            tab === "Informativas" ? "!border-blue-400 ring-1 ring-blue-200" : ""
          }`}
        >
          <div className="ic5 text-blue-600" style={{ background: "rgba(61,98,245,.15)" }}>
            <PlatformIcon name="info" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Informativas</div>
            <div className="kn">{resumen?.informativas ?? 0}</div>
            <div className="ks">{resumen?.no_leidas ?? 0} sin leer</div>
          </div>
        </button>

        <button
          type="button"
          onClick={() => cambiarTab("Resueltas")}
          aria-pressed={tab === "Resueltas"}
          className={`dkpi5 text-left cursor-pointer transition-all ${
            tab === "Resueltas" ? "!border-emerald-400 ring-1 ring-emerald-200" : ""
          }`}
        >
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="checkCircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Resueltas (30 días)</div>
            <div className="kn text-emerald-600">{resumen?.resueltas_30d ?? 0}</div>
            <div className="ks ok">en los últimos 30 días</div>
          </div>
        </button>
      </div>

      {/* Pestañas superiores (controlan severidad y estado resuelto) */}
      <div className="flex items-center gap-2 border-b border-slate-200 pb-2.5 overflow-x-auto">
        {TABS.map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => cambiarTab(t)}
            aria-pressed={tab === t}
            className={`px-3.5 py-1.5 rounded-full text-xs font-semibold transition-colors whitespace-nowrap cursor-pointer ${
              tab === t
                ? "bg-blue-600 text-white shadow-xs"
                : "text-slate-600 bg-white border border-slate-200 hover:bg-slate-50"
            }`}
          >
            {t}
            {t === "Todas" && resumen?.activas ? (
              <span
                className={`ml-1.5 px-1.5 py-0.5 rounded-full text-[10px] ${
                  tab === t ? "bg-blue-500 text-white" : "bg-slate-100 text-slate-600"
                }`}
              >
                {resumen.activas}
              </span>
            ) : null}
            {t === "Críticas" && resumen?.criticas ? (
              <span
                className={`ml-1.5 px-1.5 py-0.5 rounded-full text-[10px] ${
                  tab === t ? "bg-red-500 text-white" : "bg-red-100 text-red-700"
                }`}
              >
                {resumen.criticas}
              </span>
            ) : null}
          </button>
        ))}
      </div>

      {/* Filtros ortogonales (.view-filters — sin select redundante de Prioridad/Severidad) */}
      <div className="view-filters">
        <input
          type="text"
          placeholder="Buscar alerta por palabra clave, sujeto o faena..."
          aria-label="Buscar alerta"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setPagina(1);
          }}
          className="view-search"
        />

        <select
          value={ambito}
          onChange={(e) => {
            setAmbito(e.target.value as AmbitoFiltro);
            setPagina(1);
          }}
          aria-label="Filtrar por ámbito"
          className="view-select"
        >
          <option value="">Ámbito: Todos</option>
          <option value="personal">Personal</option>
          <option value="equipo">Equipos</option>
          <option value="empresa">Empresa</option>
        </select>

        <select
          value={origen}
          onChange={(e) => {
            setOrigen(e.target.value);
            setPagina(1);
          }}
          aria-label="Filtrar por tipo u origen"
          className="view-select"
        >
          <option value="">Tipo / Origen: Todos</option>
          {Object.entries(ORIGEN_LBL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>

        <select
          value={faenaContrato}
          onChange={(e) => {
            setFaenaContrato(e.target.value);
            setPagina(1);
          }}
          aria-label="Filtrar por faena o contrato"
          className="view-select"
        >
          <option value="">Faena / Contrato: Todos</option>
          {opcionesFaenas.length > 0 && (
            <optgroup label="Por Faena">
              {opcionesFaenas.map((f) => (
                <option key={`faena:${f.id}`} value={`faena:${f.id}`}>
                  Faena: {f.nombre}
                </option>
              ))}
            </optgroup>
          )}
          {contratos.length > 0 && (
            <optgroup label="Por Contrato">
              {contratos.map((c) => (
                <option key={`contrato:${c.id}`} value={`contrato:${c.id}`}>
                  {c.faena?.nombre ? `${c.faena.nombre} · ${c.nombre}` : c.nombre}
                </option>
              ))}
            </optgroup>
          )}
        </select>

        <select
          value={lectura}
          onChange={(e) => {
            setLectura(e.target.value as LecturaFiltro);
            setPagina(1);
          }}
          aria-label="Filtrar por estado de lectura"
          className="view-select"
        >
          <option value="">Lectura: Todas</option>
          <option value="no_leidas">No leídas</option>
          {tab !== "Resueltas" && <option value="en_gestion">En gestión</option>}
        </select>

        {hayFiltros && (
          <button
            type="button"
            onClick={() => {
              setQ("");
              setAmbito("");
              setOrigen("");
              setFaenaContrato("");
              setLectura("");
              setPagina(1);
            }}
            className="text-xs font-semibold text-blue-600 hover:text-blue-800 px-2 py-1"
          >
            Limpiar filtros
          </button>
        )}
      </div>

      {/* Tabla (.vtable-wrap / .vtable) */}
      <div className="vtable-wrap">
        <div className="overflow-x-auto">
          <table className="vtable">
            <thead>
              <tr>
                <th>Prioridad</th>
                <th>Alerta</th>
                <th>Tipo</th>
                <th>Ámbito</th>
                <th>Sujeto afectado</th>
                <th>Faena / Contrato</th>
                <th>Fecha</th>
                <th>Estado</th>
                <th className="text-right">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={9} className="p-10 text-center text-slate-400">
                    Cargando alertas...
                  </td>
                </tr>
              ) : lista.length === 0 ? (
                <tr>
                  <td colSpan={9} className="p-10 text-center text-slate-500">
                    No hay alertas que coincidan con los filtros seleccionados.
                  </td>
                </tr>
              ) : (
                lista.map((a) => {
                  const ambitoKey = a.ambito || "empresa";
                  const sujetoHref = rutaSujeto(a);
                  const sujetoLabel =
                    a.sujeto_nombre ||
                    (a.origen === "sistema" || a.origen === "integracion"
                      ? "Sistema"
                      : "Empresa");

                  return (
                    <tr key={a.id}>
                      <td className="whitespace-nowrap">
                        <Chip estado={a.severidad} texto={SEVERIDAD_LABEL[a.severidad]} />
                      </td>

                      <td className="min-w-[230px]">
                        <button
                          type="button"
                          onClick={() => {
                            setDetalle(a);
                            marcarLeida(a);
                          }}
                          className="text-left"
                        >
                          <div className="font-semibold text-slate-900 hover:text-blue-700">
                            {a.titulo}
                          </div>
                          <div className="sub line-clamp-1">
                            {a.descripcion || "Sin descripción"}
                          </div>
                        </button>
                      </td>

                      <td className="whitespace-nowrap text-xs text-slate-600">
                        {ORIGEN_LBL[a.origen] || a.origen}
                      </td>

                      <td className="whitespace-nowrap">
                        <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold bg-slate-100 text-slate-700">
                          {AMBITO_LBL[ambitoKey] || ambitoKey}
                        </span>
                      </td>

                      <td className="whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <div
                            className="p-row-av !w-7 !h-7 !text-[10px]"
                            style={{ background: colorAvatar(sujetoLabel) }}
                          >
                            {a.sujeto_tipo === "equipo" ? (
                              <PlatformIcon name="truck" className="w-3.5 h-3.5" />
                            ) : (
                              iniciales(sujetoLabel)
                            )}
                          </div>
                          {sujetoHref && a.sujeto_nombre ? (
                            <Link href={sujetoHref} className="ct-link text-xs">
                              {a.sujeto_nombre}
                            </Link>
                          ) : (
                            <span className="text-xs font-medium text-slate-600">
                              {sujetoLabel}
                            </span>
                          )}
                        </div>
                      </td>

                      <td className="min-w-[165px]">
                        {a.faena_nombre || a.contrato_id ? (
                          <div>
                            {a.faena_nombre && (
                              <div className="text-xs font-semibold text-slate-800">
                                {a.faena_nombre}
                              </div>
                            )}
                            {a.contrato_id ? (
                              <Link
                                href={`/contratos/${a.contrato_id}?tab=alertas-ia`}
                                className="ct-link text-xs"
                              >
                                {a.contrato_nombre || "Ver contrato"}
                              </Link>
                            ) : null}
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">General</span>
                        )}
                      </td>

                      <td className="whitespace-nowrap text-xs text-slate-500">
                        {fecha(a.created_at)}
                      </td>

                      <td className="whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <Chip estado={a.estado} />
                          {!a.leida && (
                            <span
                              className="inline-block w-2 h-2 rounded-full bg-blue-500"
                              title="No leída"
                              aria-label="No leída"
                            />
                          )}
                        </div>
                      </td>

                      <td className="text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setDetalle(a);
                              if (puedeEditar) marcarLeida(a);
                            }}
                            className="act-ico"
                            title="Ver detalle"
                            aria-label={`Ver alerta ${a.titulo}`}
                          >
                            <PlatformIcon name="eye" className="w-4 h-4" />
                          </button>
                          {puedeEditar && (a.resuelta ? (
                            <button
                              type="button"
                              onClick={() => cambiar(a, { resuelta: false })}
                              disabled={guardando}
                              className="px-2.5 py-1 text-[11px] font-bold text-emerald-700 bg-emerald-50 hover:bg-emerald-100 rounded-md disabled:opacity-50"
                            >
                              Reabrir
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => cambiar(a, { resuelta: true })}
                              disabled={guardando}
                              className="px-2.5 py-1 text-[11px] font-bold text-white bg-emerald-600 hover:bg-emerald-700 rounded-md disabled:opacity-50"
                            >
                              Resolver
                            </button>
                          ))}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pie de tabla / Paginación (.tfoot) */}
        <div className="tfoot flex-wrap gap-3">
          <span>
            {total === 0
              ? "Mostrando 0 alertas"
              : `Mostrando ${inicioRango} a ${finRango} de ${total} alertas`}
          </span>
          {totalPaginas > 1 && (
            <nav aria-label="Paginación de alertas" className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setPagina((p) => Math.max(1, p - 1))}
                disabled={pagina <= 1 || loading}
                className="px-2.5 py-1 text-xs font-semibold bg-white border border-slate-200 rounded-md hover:bg-slate-50 disabled:opacity-40"
              >
                Anterior
              </button>
              <span className="text-xs font-semibold text-slate-700">
                {pagina} / {totalPaginas}
              </span>
              <button
                type="button"
                onClick={() => setPagina((p) => Math.min(totalPaginas, p + 1))}
                disabled={pagina >= totalPaginas || loading}
                className="px-2.5 py-1 text-xs font-semibold bg-white border border-slate-200 rounded-md hover:bg-slate-50 disabled:opacity-40"
              >
                Siguiente
              </button>
            </nav>
          )}
        </div>
      </div>

      {/* Modal de detalle */}
      <Modal
        abierto={!!detalle}
        titulo={detalle?.titulo ?? "Alerta"}
        onCerrar={() => setDetalle(null)}
        ancho="max-w-2xl"
      >
        {detalle && (
          <div className="space-y-4 text-sm">
            <div className="flex flex-wrap gap-2">
              <Chip estado={detalle.severidad} texto={SEVERIDAD_LABEL[detalle.severidad]} />
              <Chip estado={detalle.estado} />
              <Chip estado="informativa" texto={ORIGEN_LBL[detalle.origen] || detalle.origen} />
              <span className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-semibold bg-slate-100 text-slate-700">
                {AMBITO_LBL[detalle.ambito || "empresa"] || "Empresa"}
              </span>
            </div>
            <p className="text-slate-600 whitespace-pre-line">
              {detalle.descripcion || "Sin descripción."}
            </p>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs text-slate-500 border-t border-slate-100 pt-3">
              <div>
                <dt className="inline font-semibold">Creada: </dt>
                <dd className="inline">{fecha(detalle.created_at)}</dd>
              </div>
              <div>
                <dt className="inline font-semibold">Leída: </dt>
                <dd className="inline">{detalle.leida_at ? fecha(detalle.leida_at) : "No"}</dd>
              </div>
              <div>
                <dt className="inline font-semibold">Sujeto: </dt>
                <dd className="inline">
                  {rutaSujeto(detalle) && detalle.sujeto_nombre ? (
                    <Link
                      href={rutaSujeto(detalle)!}
                      className="font-semibold text-blue-600 hover:text-blue-800"
                    >
                      {detalle.sujeto_nombre}
                    </Link>
                  ) : (
                    detalle.sujeto_nombre || "General / Empresa"
                  )}
                </dd>
              </div>
              <div>
                <dt className="inline font-semibold">Faena / Contrato: </dt>
                <dd className="inline">
                  {detalle.faena_nombre ? `${detalle.faena_nombre} · ` : ""}
                  {detalle.contrato_id ? (
                    <Link
                      href={`/contratos/${detalle.contrato_id}?tab=alertas-ia`}
                      className="font-semibold text-blue-600 hover:text-blue-800"
                    >
                      {detalle.contrato_nombre || "Ver contrato"}
                    </Link>
                  ) : (
                    "General"
                  )}
                </dd>
              </div>
              <div>
                <dt className="inline font-semibold">Resuelta: </dt>
                <dd className="inline">
                  {detalle.resuelta_at ? fecha(detalle.resuelta_at) : "No"}
                </dd>
              </div>
            </dl>
            {puedeEditar && (
            <div className="flex flex-wrap justify-end gap-2 border-t border-slate-100 pt-3">
              {!detalle.leida && (
                <button
                  type="button"
                  onClick={() => marcarLeida(detalle)}
                  disabled={guardando}
                  className="px-3 py-1.5 text-xs font-bold text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg disabled:opacity-50"
                >
                  Marcar como leída
                </button>
              )}
              {!detalle.resuelta && detalle.estado !== "en_progreso" && (
                <button
                  type="button"
                  onClick={() => cambiar(detalle, { estado: "en_progreso" })}
                  disabled={guardando}
                  className="px-3 py-1.5 text-xs font-bold text-indigo-700 bg-indigo-50 hover:bg-indigo-100 rounded-lg disabled:opacity-50"
                >
                  En gestión
                </button>
              )}
              {detalle.resuelta ? (
                <button
                  type="button"
                  onClick={() => cambiar(detalle, { resuelta: false })}
                  disabled={guardando}
                  className="px-3 py-1.5 text-xs font-bold text-emerald-700 bg-emerald-50 hover:bg-emerald-100 rounded-lg disabled:opacity-50"
                >
                  Reabrir alerta
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => cambiar(detalle, { resuelta: true })}
                  disabled={guardando}
                  className="px-3 py-1.5 text-xs font-bold text-white bg-emerald-600 hover:bg-emerald-700 rounded-lg disabled:opacity-50"
                >
                  {guardando ? "Guardando..." : "Marcar como resuelta"}
                </button>
              )}
            </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
