"use client";

import React, { useEffect, useState, useMemo } from "react";
import Link from "next/link";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type { FaenaAgrupada } from "@/lib/platform/tipos";
import { Spinner, Vacio } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import { NuevaModalContrato } from "@/components/platform/contratos/NuevaModalContrato";

type EstadoFaena = "todos" | "al_dia" | "atencion" | "critico" | "sin_contratos";

function clasificarFaena(f: FaenaAgrupada): Exclude<EstadoFaena, "todos"> {
  if (f.contratos_total === 0) return "sin_contratos";
  if (f.cumplimiento_pct >= 75) return "al_dia";
  if (f.cumplimiento_pct >= 50) return "atencion";
  return "critico";
}

export default function FaenasPage() {
  const { puedeEditar } = getPermisos(typeof window !== "undefined" ? Api.currentUser() : null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [faenasList, setFaenasList] = useState<FaenaAgrupada[]>([]);
  const [busqueda, setBusqueda] = useState("");
  const [estadoFiltro, setEstadoFiltro] = useState<EstadoFaena>("todos");
  const [unidadFiltro, setUnidadFiltro] = useState("");
  const [unidades, setUnidades] = useState<string[]>([]);
  const [expandidos, setExpandidos] = useState<Record<string, boolean>>({});
  const [modalNuevoAbierto, setModalNuevoAbierto] = useState(false);

  const cargarDatos = async () => {
    setLoading(true);
    setError(null);
    try {
      const [agrupados, resUnidades] = await Promise.all([
        Api.faenas.agrupado(unidadFiltro ? { unidad_negocio: unidadFiltro } : undefined),
        Api.contratos.unidadesNegocio().catch(() => ({ items: [], total: 0 })),
      ]);
      setFaenasList(agrupados || []);
      setUnidades((resUnidades.items || []).map((u) => u.nombre));
      
      // Auto expandir las faenas que tienen contratos
      const inicial: Record<string, boolean> = {};
      (agrupados || []).forEach((f) => {
        if (f.contratos_total > 0) {
          inicial[f.faena_id] = true;
        }
      });
      setExpandidos(inicial);
    } catch (err) {
      console.error("Error al cargar faenas agrupadas:", err);
      setError(Api.mensajeError(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    cargarDatos();
  }, [unidadFiltro]);

  const toggleExpand = (id: string) => {
    setExpandidos((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const expandirTodos = () => {
    const todos: Record<string, boolean> = {};
    faenasList.forEach((f) => {
      todos[f.faena_id] = true;
    });
    setExpandidos(todos);
  };

  const colapsarTodos = () => {
    setExpandidos({});
  };

  // Filtrado en memoria por búsqueda y estado
  const faenasFiltradas = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return faenasList.filter((f) => {
      if (estadoFiltro !== "todos" && clasificarFaena(f) !== estadoFiltro) {
        return false;
      }
      if (!q) return true;
      const matchNombre = f.nombre.toLowerCase().includes(q);
      const matchMandante = (f.mandante_defecto || "").toLowerCase().includes(q);
      const matchRegion = (f.region || "").toLowerCase().includes(q);
      const matchContratos = f.contratos.some(
        (c) =>
          c.nombre.toLowerCase().includes(q) ||
          (c.codigo || "").toLowerCase().includes(q) ||
          c.mandante.toLowerCase().includes(q)
      );
      return matchNombre || matchMandante || matchRegion || matchContratos;
    });
  }, [faenasList, busqueda, estadoFiltro]);

  // Totales para KPIs
  const totales = useMemo(() => {
    let contratos = 0;
    let personalTotal = 0;
    let personalAcreditado = 0;
    let sumaCumplimiento = 0;
    let conContratos = 0;

    faenasList.forEach((f) => {
      contratos += f.contratos_total;
      personalTotal += f.personal.total;
      personalAcreditado += f.personal.acreditados;
      if (f.contratos_total > 0) {
        sumaCumplimiento += f.cumplimiento_pct;
        conContratos++;
      }
    });

    const promCumplimiento = conContratos > 0 ? Math.round((sumaCumplimiento / conContratos) * 10) / 10 : 0;
    return {
      faenasTotal: faenasList.length,
      faenasConContratos: conContratos,
      contratos,
      personalTotal,
      personalAcreditado,
      promCumplimiento,
    };
  }, [faenasList]);

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* Encabezado y Acciones (alineado con vista Mandantes) */}
      <div className="view-head">
        <div>
          <h2 className="flex items-center gap-2">
            <PlatformIcon name="mountain" className="w-5 h-5 text-slate-700" />
            Faenas
          </h2>
          <p>
            Contratos, dotación de personal y cumplimiento organizados por faena operativa.
          </p>
        </div>
        <div className="view-head-actions">
          <Link href="/mandantes" className="btn-outline">
            <PlatformIcon name="building" className="w-3.5 h-3.5" />
            Ver por Mandantes
          </Link>
          {puedeEditar && (
            <button
              type="button"
              onClick={() => setModalNuevoAbierto(true)}
              className="btn-primary"
            >
              <PlatformIcon name="plus" className="w-3.5 h-3.5" />
              Nuevo contrato
            </button>
          )}
        </div>
      </div>

      {/* KPIs superiores (.dkpis5 en 4 columnas igual que Mandantes) */}
      <div className="dkpis5" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}>
        <div className="dkpi5">
          <div className="ic5 text-indigo-600">
            <PlatformIcon name="mountain" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Faenas operativas</div>
            <div className="kn">
              {loading ? "-" : `${totales.faenasConContratos} / ${totales.faenasTotal}`}
            </div>
            <div className="ks">faenas con contratos activos</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-blue-600" style={{ background: "rgba(61,98,245,.15)" }}>
            <PlatformIcon name="clipboard" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Contratos vigentes</div>
            <div className="kn">{loading ? "-" : totales.contratos}</div>
            <div className="ks">en todas las faenas</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-blue-600">
            <PlatformIcon name="users" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Personal acreditado</div>
            <div className="kn">
              {loading ? "-" : `${totales.personalAcreditado} / ${totales.personalTotal}`}
            </div>
            <div className="ks">
              {totales.personalTotal > 0
                ? `${Math.round((totales.personalAcreditado / totales.personalTotal) * 100)}% de dotación activa`
                : "sin personal asignado"}
            </div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="checkCircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Cumplimiento promedio</div>
            <div className="kn">{loading ? "-" : `${totales.promCumplimiento}%`}</div>
            <div className="ks ok">promedio entre faenas activas</div>
          </div>
        </div>
      </div>

      {/* Barra de Filtros y Búsqueda */}
      <div className="view-filters justify-between">
        <div className="flex flex-wrap items-center gap-2.5 flex-1">
          <input
            type="text"
            placeholder="Buscar faena, mandante o contrato..."
            aria-label="Buscar faena, mandante o contrato"
            value={busqueda}
            onChange={(e) => setBusqueda(e.target.value)}
            className="view-search"
          />

          <select
            value={estadoFiltro}
            onChange={(e) => setEstadoFiltro(e.target.value as EstadoFaena)}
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
          <p className="text-xs text-slate-500 mt-3 font-medium">Cargando contratos agrupados por faena...</p>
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
      {!loading && !error && faenasFiltradas.length === 0 && (
        <Vacio
          mensaje={
            busqueda || estadoFiltro !== "todos"
              ? "No se encontraron faenas ni contratos con los filtros aplicados."
              : "No hay faenas registradas en la plataforma."
          }
          cta={puedeEditar ? "+ Nuevo contrato" : undefined}
          onCta={puedeEditar ? () => setModalNuevoAbierto(true) : undefined}
        />
      )}

      {/* Lista de Faenas con Acordeón */}
      {!loading && !error && faenasFiltradas.length > 0 && (
        <div className="space-y-4">
          {faenasFiltradas.map((f) => {
            const expandido = !!expandidos[f.faena_id];
            const tieneContratos = f.contratos_total > 0;
            const est = clasificarFaena(f);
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
                key={f.faena_id}
                className="bg-white border border-slate-200 rounded-xl overflow-hidden shadow-sm hover:border-slate-300 transition-all"
              >
                {/* Cabecera de Faena */}
                <button
                  type="button"
                  onClick={() => toggleExpand(f.faena_id)}
                  aria-expanded={expandido}
                  className="w-full text-left p-4 sm:p-5 flex flex-col md:flex-row md:items-center justify-between gap-4 hover:bg-slate-50/70 transition-colors"
                >
                  <div className="flex items-center gap-3.5">
                    <span
                      className="w-9 h-9 rounded-lg flex items-center justify-center font-bold text-xs uppercase tracking-wider flex-shrink-0 shadow-sm text-white"
                      style={{ backgroundColor: f.color || "#3D62F5" }}
                      aria-hidden="true"
                    >
                      {f.nombre.substring(0, 2)}
                    </span>
                    <div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <h3 className="text-sm sm:text-base font-bold text-slate-900">{f.nombre}</h3>
                        {f.grupo && (
                          <span className="text-[10px] font-semibold bg-slate-100 text-slate-600 px-2 py-0.5 rounded-md">
                            {f.grupo}
                          </span>
                        )}
                        <span className={`chip ${chipEst.cls}`} style={{ fontSize: "0.68rem" }}>
                          {chipEst.lbl}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 mt-1 flex-wrap text-xs text-slate-500">
                        <span>
                          Mandante: <span className="font-semibold text-slate-700">{f.mandante_defecto}</span>
                        </span>
                        {f.region && (
                          <span className="inline-flex items-center gap-1 text-[10px] bg-slate-50 text-slate-600 border border-slate-200 px-2 py-0.5 rounded-full font-medium">
                            <PlatformIcon name="pin" className="w-3 h-3" /> {f.region}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Métricas resumidas */}
                  <div className="flex items-center gap-4 sm:gap-6 flex-wrap md:flex-nowrap justify-between md:justify-end">
                    <div className="text-right">
                      <div className="text-[10px] font-medium text-slate-400 uppercase">Contratos</div>
                      <div className="text-xs font-bold text-slate-800">
                        {f.contratos_total === 1 ? "1 contrato" : `${f.contratos_total} contratos`}
                      </div>
                    </div>

                    <div className="text-right">
                      <div className="text-[10px] font-medium text-slate-400 uppercase">Personal</div>
                      <div className="text-xs font-bold text-slate-800">
                        {f.personal.acreditados} / {f.personal.total}
                      </div>
                    </div>

                    <div className="text-right min-w-[84px]">
                      <div className="text-[10px] font-medium text-slate-400 uppercase">Cumplimiento</div>
                      <div className="text-xs font-bold text-slate-800 mt-0.5">
                        {tieneContratos ? `${f.cumplimiento_pct}%` : "—"}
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

                {/* Contenido Expandido: Contratos de la Faena */}
                {expandido && (
                  <div className="border-t border-slate-100 bg-slate-50/50 p-4 sm:p-5">
                    {!tieneContratos ? (
                      <div className="bg-white border border-slate-200 rounded-lg p-4 text-xs text-slate-500 flex flex-wrap items-center justify-between gap-2">
                        <span>
                          Tu empresa no tiene contratos asociados a esta faena actualmente.
                        </span>
                        {puedeEditar && (
                          <button
                            type="button"
                            onClick={() => setModalNuevoAbierto(true)}
                            className="text-blue-600 hover:text-blue-700 font-semibold inline-flex items-center gap-1"
                          >
                            <PlatformIcon name="plus" className="w-3.5 h-3.5" /> Asociar contrato →
                          </button>
                        )}
                      </div>
                    ) : (
                      <div className="vtable-wrap">
                        <div className="overflow-x-auto">
                          <table className="vtable">
                            <thead>
                              <tr>
                                <th>Contrato</th>
                                <th>Mandante efectivo</th>
                                <th>Unidad</th>
                                <th className="text-center">Personal</th>
                                <th className="text-center">Equipos</th>
                                <th className="text-center">Cumplimiento</th>
                                <th className="text-center">Estado</th>
                                <th className="text-right">Acción</th>
                              </tr>
                            </thead>
                            <tbody>
                              {f.contratos.map((c) => {
                                const mandanteDiferente =
                                  c.mandante.toLowerCase().trim() !== f.mandante_defecto.toLowerCase().trim();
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
                                    <td className="text-slate-700 font-medium">
                                      <div className="flex items-center gap-1.5">
                                        <span>{c.mandante}</span>
                                        {mandanteDiferente && (
                                          <span
                                            className="text-[9px] bg-indigo-50 text-indigo-700 font-semibold px-1.5 py-0.5 rounded border border-indigo-100"
                                            title="Mandante personalizado en este contrato"
                                          >
                                            Personalizado
                                          </span>
                                        )}
                                      </div>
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

      {/* Modal para Crear Contrato */}
      {puedeEditar && modalNuevoAbierto && (
        <NuevaModalContrato
          abierto={modalNuevoAbierto}
          onCerrar={() => setModalNuevoAbierto(false)}
          onCreado={() => {
            setModalNuevoAbierto(false);
            cargarDatos();
          }}
        />
      )}
    </div>
  );
}
