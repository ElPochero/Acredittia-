"use client";

import React, { useEffect, useState, useMemo, useCallback } from "react";
import Link from "next/link";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type { Faena, MandanteAgrupado } from "@/lib/platform/tipos";
import { Spinner, Vacio } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import { NuevaFaenaModal } from "@/components/platform/NuevaFaenaModal";

type EstadoMandante = "todos" | "al_dia" | "atencion" | "critico" | "sin_contratos";

function clasificarMandante(m: MandanteAgrupado): Exclude<EstadoMandante, "todos"> {
  if (m.contratos_total === 0) return "sin_contratos";
  if (m.cumplimiento_pct >= 75) return "al_dia";
  if (m.cumplimiento_pct >= 50) return "atencion";
  return "critico";
}

function escaparCsv(v: string | number | null | undefined): string {
  const s = String(v ?? "");
  if (/[",\n\r;]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

export default function MandantesPage() {
  const { puedeEditar } = getPermisos(typeof window !== "undefined" ? Api.currentUser() : null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mandantesList, setMandantesList] = useState<MandanteAgrupado[]>([]);
  const [busqueda, setBusqueda] = useState("");
  const [estadoFiltro, setEstadoFiltro] = useState<EstadoMandante>("todos");
  const [unidadFiltro, setUnidadFiltro] = useState("");
  const [unidades, setUnidades] = useState<string[]>([]);
  const [expandidos, setExpandidos] = useState<Record<string, boolean>>({});
  const [modalNuevaFaenaAbierto, setModalNuevaFaenaAbierto] = useState(false);

  const cargarDatos = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [agrupados, resUnidades, resFaenas] = await Promise.all([
        Api.contratos.agrupadoPorMandante(unidadFiltro ? { unidad_negocio: unidadFiltro } : undefined),
        Api.contratos.unidadesNegocio().catch(() => ({ items: [], total: 0 })),
        !unidadFiltro
          ? Api.faenas.listar({ page_size: 100 }).catch(() => ({ items: [] as Faena[] }))
          : Promise.resolve({ items: [] as Faena[] }),
      ]);

      // Combinar mandantes con contratos + faenas catalogadas (incluyendo faenas recién creadas)
      const mapa = new Map<string, MandanteAgrupado>();
      (agrupados || []).forEach((m) => {
        mapa.set(m.mandante.trim().toLowerCase(), {
          ...m,
          faenas: [...(m.faenas || [])],
          contratos: [...(m.contratos || [])],
        });
      });

      if (!unidadFiltro) {
        (resFaenas.items || []).forEach((f) => {
          const nombreMandante = (f.mandante || "").trim() || "Sin Mandante";
          const key = nombreMandante.toLowerCase();
          const existente = mapa.get(key);
          const faenaChip = {
            id: String(f.id),
            nombre: f.nombre,
            region: f.region ?? null,
            color: f.color ?? null,
          };
          if (existente) {
            if (!existente.faenas.some((x) => x.id === faenaChip.id)) {
              existente.faenas.push(faenaChip);
            }
          } else {
            mapa.set(key, {
              mandante: nombreMandante,
              contratos_total: 0,
              cumplimiento_pct: 0,
              personal: { total: 0, acreditados: 0 },
              equipos: { total: 0, acreditados: 0 },
              faenas: [faenaChip],
              contratos: [],
            });
          }
        });
      }

      const combinados = Array.from(mapa.values()).sort(
        (a, b) => b.contratos_total - a.contratos_total || a.mandante.localeCompare(b.mandante, "es")
      );

      setMandantesList(combinados);
      setUnidades((resUnidades.items || []).map((u) => u.nombre));

      // Auto expandir mandantes con contratos inicialmente
      const inicial: Record<string, boolean> = {};
      combinados.forEach((m) => {
        if (m.contratos_total > 0) inicial[m.mandante] = true;
      });
      setExpandidos(inicial);
    } catch (err) {
      console.error("Error al cargar mandantes agrupados:", err);
      setError(Api.mensajeError(err));
    } finally {
      setLoading(false);
    }
  }, [unidadFiltro]);

  useEffect(() => {
    cargarDatos();
  }, [cargarDatos]);

  const toggleExpand = (nombre: string) => {
    setExpandidos((prev) => ({ ...prev, [nombre]: !prev[nombre] }));
  };

  const expandirTodos = () => {
    const todos: Record<string, boolean> = {};
    mandantesList.forEach((m) => {
      todos[m.mandante] = true;
    });
    setExpandidos(todos);
  };

  const colapsarTodos = () => {
    setExpandidos({});
  };

  const mandantesFiltrados = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return mandantesList.filter((m) => {
      if (unidadFiltro && m.contratos.length === 0) {
        return false;
      }
      if (estadoFiltro !== "todos" && clasificarMandante(m) !== estadoFiltro) {
        return false;
      }
      if (!q) return true;
      const matchMandante = m.mandante.toLowerCase().includes(q);
      const matchFaenas = m.faenas.some((f) => f.nombre.toLowerCase().includes(q));
      const matchContratos = m.contratos.some(
        (c) =>
          c.nombre.toLowerCase().includes(q) ||
          (c.codigo || "").toLowerCase().includes(q) ||
          (c.faena?.nombre || "").toLowerCase().includes(q)
      );
      return matchMandante || matchFaenas || matchContratos;
    });
  }, [mandantesList, busqueda, estadoFiltro]);

  const totales = useMemo(() => {
    let contratos = 0;
    let faenasTotal = 0;
    let personalTotal = 0;
    let personalAcreditado = 0;
    let sumaCumplimiento = 0;
    let conContratos = 0;

    mandantesList.forEach((m) => {
      contratos += m.contratos_total;
      faenasTotal += m.faenas.length;
      personalTotal += m.personal.total;
      personalAcreditado += m.personal.acreditados;
      if (m.contratos_total > 0) {
        sumaCumplimiento += m.cumplimiento_pct;
        conContratos += 1;
      }
    });

    const promCumplimiento =
      conContratos > 0 ? Math.round((sumaCumplimiento / conContratos) * 10) / 10 : 0;

    return {
      totalMandantes: mandantesList.length,
      faenasTotal,
      contratos,
      personalTotal,
      personalAcreditado,
      promCumplimiento,
    };
  }, [mandantesList]);

  const exportarCsv = () => {
    const cabeceras = [
      "Mandante",
      "Faenas",
      "Cantidad Faenas",
      "Contratos",
      "Personal Acreditado",
      "Personal Total",
      "Equipos Acreditados",
      "Equipos Total",
      "Cumplimiento %",
    ];
    const filas = mandantesFiltrados.map((m) => [
      m.mandante,
      m.faenas.map((f) => f.nombre).join(" | "),
      m.faenas.length,
      m.contratos_total,
      m.personal.acreditados,
      m.personal.total,
      m.equipos.acreditados,
      m.equipos.total,
      m.contratos_total > 0 ? `${m.cumplimiento_pct}%` : "Sin contratos",
    ]);
    const contenido =
      "\uFEFF" +
      [cabeceras, ...filas].map((fila) => fila.map(escaparCsv).join(",")).join("\r\n");
    const blob = new Blob([contenido], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `mandantes_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast.success(`Exportados ${mandantesFiltrados.length} mandantes a CSV`);
  };

  const getAvatarColor = (name: string) => {
    const char = name.trim().charAt(0).toUpperCase();
    if (["A", "E", "I", "O", "U"].includes(char)) return "bg-blue-600 text-white";
    if (["L", "M", "N", "C"].includes(char)) return "bg-amber-600 text-white";
    if (["R", "S", "T"].includes(char)) return "bg-teal-600 text-white";
    return "bg-slate-700 text-white";
  };

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* Encabezado y Acciones (prototipo: ↓ Exportar y + Nueva faena) */}
      <div className="view-head">
        <div>
          <h2 className="flex items-center gap-2">
            <PlatformIcon name="building" className="w-5 h-5 text-slate-700" />
            Mandantes
          </h2>
          <p>
            Empresas mandantes y grupos mineros que administran las faenas donde operas.
          </p>
        </div>
        <div className="view-head-actions">
          <Link href="/faenas" className="btn-outline">
            <PlatformIcon name="mountain" className="w-3.5 h-3.5" />
            Ver por Faenas
          </Link>
          <button type="button" onClick={exportarCsv} className="btn-outline">
            <PlatformIcon name="download" className="w-3.5 h-3.5" />
            ↓ Exportar
          </button>
          {puedeEditar && (
            <button
              type="button"
              onClick={() => setModalNuevaFaenaAbierto(true)}
              className="btn-primary"
            >
              <PlatformIcon name="plus" className="w-3.5 h-3.5" />
              + Nueva faena
            </button>
          )}
        </div>
      </div>

      {/* KPIs superiores (.dkpis5 en 4 columnas igual que prototipo) */}
      <div className="dkpis5" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}>
        <div className="dkpi5">
          <div className="ic5 text-blue-600">
            <PlatformIcon name="building" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Mandantes</div>
            <div className="kn">{loading ? "-" : totales.totalMandantes}</div>
            <div className="ks">empresas mandantes</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-indigo-600">
            <PlatformIcon name="mountain" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Faenas asociadas</div>
            <div className="kn">{loading ? "-" : totales.faenasTotal}</div>
            <div className="ks">en todos los mandantes</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-blue-600" style={{ background: "rgba(61,98,245,.15)" }}>
            <PlatformIcon name="clipboard" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Contratos vigentes</div>
            <div className="kn">{loading ? "-" : totales.contratos}</div>
            <div className="ks">asignados a mandantes</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="checkCircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Cumplimiento promedio</div>
            <div className="kn">{loading ? "-" : `${totales.promCumplimiento}%`}</div>
            <div className="ks ok">
              {totales.personalAcreditado} / {totales.personalTotal} personal acreditado
            </div>
          </div>
        </div>
      </div>

      {/* Barra de Filtros y Búsqueda */}
      <div className="view-filters justify-between">
        <div className="flex flex-wrap items-center gap-2.5 flex-1">
          <input
            type="text"
            placeholder="Buscar mandante, faena o contrato..."
            aria-label="Buscar mandante, faena o contrato"
            value={busqueda}
            onChange={(e) => setBusqueda(e.target.value)}
            className="view-search"
          />

          <select
            value={estadoFiltro}
            onChange={(e) => setEstadoFiltro(e.target.value as EstadoMandante)}
            aria-label="Filtrar por estado"
            className="view-select"
          >
            <option value="todos">Estado: Todos</option>
            <option value="al_dia">Al día</option>
            <option value="atencion">Atención</option>
            <option value="critico">Crítico</option>
            <option value="sin_contratos">Sin contratos</option>
          </select>

          {unidades.length > 0 && (
            <select
              value={unidadFiltro}
              onChange={(e) => setUnidadFiltro(e.target.value)}
              aria-label="Filtrar por unidad de negocio"
              className="view-select"
            >
              <option value="">Unidad: Todas</option>
              {unidades.map((u) => (
                <option key={u} value={u}>
                  {u}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={expandirTodos}
            className="text-xs font-medium text-slate-600 hover:text-blue-600 px-2 py-1 rounded transition-colors"
          >
            Expandir todos
          </button>
          <span className="text-slate-300">|</span>
          <button
            type="button"
            onClick={colapsarTodos}
            className="text-xs font-medium text-slate-600 hover:text-blue-600 px-2 py-1 rounded transition-colors"
          >
            Colapsar todos
          </button>
        </div>
      </div>

      {/* Estados de Carga y Error */}
      {loading && (
        <div className="bg-white border border-slate-200 rounded-xl p-12 text-center shadow-sm">
          <Spinner />
          <p className="text-xs text-slate-500 mt-3 font-medium">
            Cargando mandantes y faenas asociadas...
          </p>
        </div>
      )}

      {error && !loading && (
        <div className="bg-red-50 border border-red-200 text-red-800 rounded-xl p-5 shadow-sm flex items-start gap-3">
          <PlatformIcon name="alert" className="w-5 h-5 text-red-600 shrink-0 mt-0.5" />
          <div className="flex-1">
            <h4 className="font-bold text-xs uppercase tracking-wider">Error al cargar datos</h4>
            <p className="text-xs text-red-700 mt-1">{error}</p>
            <button
              type="button"
              onClick={cargarDatos}
              className="mt-3 px-3 py-1.5 bg-red-600 hover:bg-red-700 text-white rounded-lg text-xs font-semibold shadow-sm transition-colors"
            >
              Reintentar
            </button>
          </div>
        </div>
      )}

      {/* Estado Vacío */}
      {!loading && !error && mandantesFiltrados.length === 0 && (
        <Vacio
          mensaje={
            busqueda || estadoFiltro !== "todos"
              ? "No se encontraron mandantes ni faenas con los filtros aplicados."
              : "No hay mandantes ni faenas registradas aún."
          }
          cta={puedeEditar ? "+ Nueva faena" : undefined}
          onCta={puedeEditar ? () => setModalNuevaFaenaAbierto(true) : undefined}
        />
      )}

      {/* Lista de Mandantes con Acordeón */}
      {!loading && !error && mandantesFiltrados.length > 0 && (
        <div className="space-y-4">
          {mandantesFiltrados.map((m) => {
            const expandido = !!expandidos[m.mandante];
            const est = clasificarMandante(m);
            const chipEst =
              est === "sin_contratos"
                ? { cls: "inactivo", lbl: "Sin contratos" }
                : est === "al_dia"
                ? { cls: "activo", lbl: "Al día" }
                : est === "atencion"
                ? { cls: "por-vencer", lbl: "Atención" }
                : { cls: "vencido", lbl: "Crítico" };

            return (
              <div
                key={m.mandante}
                className="bg-white border border-slate-200 rounded-xl overflow-hidden shadow-sm hover:border-slate-300 transition-all"
              >
                {/* Cabecera del Mandante */}
                <button
                  type="button"
                  onClick={() => toggleExpand(m.mandante)}
                  aria-expanded={expandido}
                  className="w-full text-left p-4 sm:p-5 flex flex-col md:flex-row md:items-center justify-between gap-4 hover:bg-slate-50/70 transition-colors"
                >
                  <div className="flex items-center gap-3.5">
                    <span
                      className={`w-9 h-9 rounded-lg flex items-center justify-center font-bold text-xs uppercase tracking-wider flex-shrink-0 shadow-sm ${getAvatarColor(
                        m.mandante
                      )}`}
                    >
                      {m.mandante.substring(0, 2)}
                    </span>
                    <div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <h3 className="text-sm sm:text-base font-bold text-slate-900">{m.mandante}</h3>
                        <span className="text-[10px] font-semibold bg-slate-100 text-slate-600 px-2 py-0.5 rounded-md">
                          {m.faenas.length} {m.faenas.length === 1 ? "faena" : "faenas"}
                        </span>
                        <span className={`chip ${chipEst.cls}`} style={{ fontSize: "0.68rem" }}>
                          {chipEst.lbl}
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5 mt-1.5 flex-wrap">
                        {m.faenas.map((f) => (
                          <span
                            key={f.id}
                            className="inline-flex items-center gap-1 text-[10px] bg-slate-50 text-slate-600 border border-slate-200 px-2 py-0.5 rounded-full font-medium"
                          >
                            <span
                              className="w-1.5 h-1.5 rounded-full"
                              style={{ backgroundColor: f.color || "#3D62F5" }}
                            />
                            {f.nombre}
                            {f.region ? ` · ${f.region}` : ""}
                          </span>
                        ))}
                      </div>
                    </div>
                  </div>

                  {/* Métricas resumidas */}
                  <div className="flex items-center gap-4 sm:gap-6 flex-wrap md:flex-nowrap justify-between md:justify-end">
                    <div className="text-right">
                      <div className="text-[10px] font-medium text-slate-400 uppercase">Contratos</div>
                      <div className="text-xs font-bold text-slate-800">
                        {m.contratos_total === 1 ? "1 contrato" : `${m.contratos_total} contratos`}
                      </div>
                    </div>

                    <div className="text-right">
                      <div className="text-[10px] font-medium text-slate-400 uppercase">Personal</div>
                      <div className="text-xs font-bold text-slate-800">
                        {m.personal.acreditados} / {m.personal.total}
                      </div>
                    </div>

                    <div className="text-right min-w-[84px]">
                      <div className="text-[10px] font-medium text-slate-400 uppercase">Cumplimiento</div>
                      <div className="text-xs font-bold text-slate-800 mt-0.5">
                        {m.contratos_total > 0 ? `${m.cumplimiento_pct}%` : "—"}
                      </div>
                    </div>

                    <div className="text-slate-400 pl-2">
                      <span
                        className="inline-flex items-center justify-center transition-transform duration-200"
                        style={{ transform: expandido ? "rotate(180deg)" : "rotate(0deg)" }}
                      >
                        <PlatformIcon name="chevronDown" className="w-4 h-4" />
                      </span>
                    </div>
                  </div>
                </button>

                {/* Contenido Expandido */}
                {expandido && (
                  <div className="border-t border-slate-100 bg-slate-50/50 p-4 sm:p-5">
                    {m.contratos.length === 0 ? (
                      <div className="bg-white border border-slate-200 rounded-lg p-4 text-xs text-slate-500 flex flex-wrap items-center justify-between gap-2">
                        <span>
                          Este mandante tiene {m.faenas.length}{" "}
                          {m.faenas.length === 1 ? "faena registrada" : "faenas registradas"} y aún no tiene contratos activos.
                        </span>
                        <Link
                          href="/contratos"
                          className="text-blue-600 hover:text-blue-700 font-semibold"
                        >
                          Ir a Contratos →
                        </Link>
                      </div>
                    ) : (
                      <div className="vtable-wrap">
                        <div className="overflow-x-auto">
                          <table className="vtable">
                            <thead>
                              <tr>
                                <th>Contrato</th>
                                <th>Faena de operación</th>
                                <th>Unidad</th>
                                <th className="text-center">Personal</th>
                                <th className="text-center">Equipos</th>
                                <th className="text-center">Cumplimiento</th>
                                <th className="text-center">Estado</th>
                                <th className="text-right">Acción</th>
                              </tr>
                            </thead>
                            <tbody>
                              {m.contratos.map((c) => {
                                const cChip =
                                  c.cumplimiento_pct >= 90
                                    ? "activo"
                                    : c.cumplimiento_pct >= 50
                                    ? "por-vencer"
                                    : "vencido";
                                return (
                                  <tr key={c.id}>
                                    <td>
                                      <Link href={`/contratos/${c.id}`} className="ct-link">
                                        {c.nombre}
                                      </Link>
                                      {c.codigo && <div className="sub font-mono">N° {c.codigo}</div>}
                                    </td>
                                    <td>
                                      {c.faena ? (
                                        <span className="inline-flex items-center gap-1.5 font-medium text-slate-700">
                                          <span
                                            className="w-2 h-2 rounded-full"
                                            style={{ backgroundColor: c.faena.color || "#3D62F5" }}
                                          />
                                          {c.faena.nombre}
                                        </span>
                                      ) : (
                                        <span className="text-slate-400">Sin faena</span>
                                      )}
                                    </td>
                                    <td className="text-slate-500">{c.unidad_negocio || "—"}</td>
                                    <td className="text-center font-medium text-slate-700">
                                      {c.personal.acreditados} / {c.personal.total}
                                    </td>
                                    <td className="text-center font-medium text-slate-700">
                                      {c.equipos.acreditados} / {c.equipos.total}
                                    </td>
                                    <td className="text-center">
                                      <span className={`chip ${cChip}`}>{c.cumplimiento_pct}%</span>
                                    </td>
                                    <td className="text-center">
                                      <span
                                        className={`chip ${
                                          c.estado === "vigente" || c.estado === "activo"
                                            ? "activo"
                                            : "inactivo"
                                        }`}
                                      >
                                        {c.estado}
                                      </span>
                                    </td>
                                    <td className="text-right">
                                      <Link
                                        href={`/contratos/${c.id}`}
                                        className="text-xs font-semibold text-blue-600 hover:text-blue-700 inline-flex items-center gap-1"
                                      >
                                        Ver contrato →
                                      </Link>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Modal para Crear Nueva Faena (Tarea 5.1) */}
      <NuevaFaenaModal
        abierto={modalNuevaFaenaAbierto}
        onCerrar={() => setModalNuevaFaenaAbierto(false)}
        mandantesSugeridos={mandantesList.map((m) => m.mandante)}
        onCreada={() => {
          setModalNuevaFaenaAbierto(false);
          cargarDatos();
        }}
      />
    </div>
  );
}
