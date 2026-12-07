"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type { Faena, Sujeto } from "@/lib/platform/tipos";
import { AgregarSujetosModal } from "@/components/platform/AgregarSujetosModal";
import { Modal } from "@/components/shared/ui";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

type EstadoEquipoFiltro = "" | "ok" | "por_vencer" | "venc" | "proc" | "sin_faena";

interface EquipoAgrupado {
  key: string;
  primary: Sujeto;
  faenas: string[];
  estadoClave: Exclude<EstadoEquipoFiltro, "">;
  chipCls: string;
  chipLabel: string;
  proximoVenc: { titulo: string; vence: string; dias: number } | null;
  certificaciones: string[];
}

function escaparCsv(v: string | number | null | undefined): string {
  const s = String(v ?? "");
  if (/[",\n\r;]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

function formatoFechaCL(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-");
  if (!y || !m || !d) return iso;
  return `${d}-${m}-${y}`;
}

function normalizarBusqueda(valor?: string | null): string {
  return (valor ?? "").trim().toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
}

function nombreTipoEquipo(tipo: string): string {
  return normalizarBusqueda(tipo) === "minibus" ? "Minibús" : tipo;
}

function iconoTipoEquipo(tipo?: string | null): PlatformIconName {
  const t = normalizarBusqueda(tipo);
  if (t.includes("camioneta") || t.includes("furg") || t.includes("bus")) return "car";
  if (t.includes("camion") || t.includes("tracto") || t.includes("remolque")) return "truck";
  if (t.includes("grua") || t.includes("excav") || t.includes("moto")) return "construction";
  return "wrench";
}

export default function EquiposPage() {
  const { puedeEditar } = getPermisos(typeof window !== "undefined" ? Api.currentUser() : null);
  const [loading, setLoading] = useState(true);
  const [equiposList, setEquiposList] = useState<Sujeto[]>([]);
  const [faenasCatalogo, setFaenasCatalogo] = useState<Faena[]>([]);
  const [search, setSearch] = useState("");
  const [estadoFilter, setEstadoFilter] = useState<EstadoEquipoFiltro>("");
  const [faenaFilter, setFaenaFilter] = useState("");
  const [tipoFilter, setTipoFilter] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [showAgregarModal, setShowAgregarModal] = useState(false);
  const [equipoEditando, setEquipoEditando] = useState<Sujeto | null>(null);
  const [tiposCatalogo, setTiposCatalogo] = useState<string[]>([]);
  const [guardando, setGuardando] = useState(false);

  const cargaActual = useRef(0);

  async function fetchEquipos() {
    const carga = ++cargaActual.current;
    setLoading(true);
    try {
      const items = await Api.paginarTodo((page, page_size) => Api.equipos.listar({ page, page_size }));
      if (carga === cargaActual.current) setEquiposList(items);
    } catch (err) {
      if (carga === cargaActual.current) {
        console.error("Error al cargar equipos:", err);
        toast.error(Api.mensajeError(err));
      }
    } finally {
      if (carga === cargaActual.current) setLoading(false);
    }
  }

  useEffect(() => {
    void fetchEquipos();
    let cancelada = false;
    void Api.paginarTodo((page, page_size) => Api.faenas.listar({ page, page_size }))
      .then((items) => {
        if (!cancelada) setFaenasCatalogo(items);
      })
      .catch(() => {});
    return () => {
      cancelada = true;
      cargaActual.current += 1;
    };
  }, []);

  useEffect(() => {
    const est = new URLSearchParams(window.location.search).get("estado");
    if (est === "ok" || est === "venc" || est === "por_vencer" || est === "proc" || est === "sin_faena") {
      setEstadoFilter(est);
    }
  }, []);

  // Agrupar por patente (o id si no tiene patente) para consolidar faenas asignadas
  const equiposAgrupados = useMemo<EquipoAgrupado[]>(() => {
    const mapa = new Map<string, Sujeto[]>();
    equiposList.forEach((eq) => {
      const k = (eq.patente || "").trim().toUpperCase() || eq.id;
      const arr = mapa.get(k) || [];
      arr.push(eq);
      mapa.set(k, arr);
    });

    return Array.from(mapa.entries()).map(([key, recs]) => {
      const primary = recs.find((r) => r.contrato && r.estado !== "baja") || recs[0];
      const faenasSet = new Set<string>();
      let tieneFaena = false;
      let vencidos = 0;
      let porVencer = 0;
      const certsSet = new Set<string>();
      let proxMin: { titulo: string; vence: string; dias: number } | null = null;

      recs.forEach((r) => {
        if (r.contrato?.faena_id || r.contrato?.faena) tieneFaena = true;
        if (r.contrato?.faena) faenasSet.add(r.contrato.faena);
        if (r.estado === "venc" || (r.stats?.vencidos ?? 0) > 0) vencidos += 1;
        if ((r.stats?.por_vencer ?? 0) > 0) porVencer += 1;
        (r.certificaciones_principales || []).forEach((c) => certsSet.add(c));
        if (r.proximo_vencimiento) {
          if (!proxMin || r.proximo_vencimiento.dias < proxMin.dias) {
            proxMin = r.proximo_vencimiento;
          }
        }
      });

      let estadoClave: Exclude<EstadoEquipoFiltro, "">;
      let chipCls: string;
      let chipLabel: string;

      if (!tieneFaena) {
        estadoClave = "sin_faena";
        chipCls = "inactivo";
        chipLabel = "Sin faena";
      } else if (vencidos > 0) {
        estadoClave = "venc";
        chipCls = "vencido";
        chipLabel = "Doc. vencida";
      } else if (porVencer > 0) {
        estadoClave = "por_vencer";
        chipCls = "por-vencer";
        chipLabel = "Por vencer";
      } else if (recs.some((r) => r.estado === "ok")) {
        estadoClave = "ok";
        chipCls = "activo";
        chipLabel = "Acreditado";
      } else {
        estadoClave = "proc";
        chipCls = "inactivo";
        chipLabel = primary.estado === "baja" ? "Inactivo" : "En proceso";
      }

      return {
        key,
        primary,
        faenas: Array.from(faenasSet),
        estadoClave,
        chipCls,
        chipLabel,
        proximoVenc: proxMin,
        certificaciones: Array.from(certsSet).slice(0, 3),
      };
    });
  }, [equiposList]);

  // KPIs (5 tarjetas .dkpis5)
  const kpis = useMemo(() => {
    const total = equiposAgrupados.length;
    const acreditados = equiposAgrupados.filter((e) => e.estadoClave === "ok").length;
    const porVencer = equiposAgrupados.filter((e) => e.estadoClave === "por_vencer").length;
    const vencidos = equiposAgrupados.filter((e) => e.estadoClave === "venc").length;
    const sinFaena = equiposAgrupados.filter((e) => e.estadoClave === "sin_faena").length;
    const pct = (n: number) => (total > 0 ? Math.round((n / total) * 100) : 0);
    return { total, acreditados, porVencer, vencidos, sinFaena, pct };
  }, [equiposAgrupados]);

  // Opciones dinámicas de filtros
  const faenasOpciones = useMemo(() => {
    const s = new Set<string>();
    equiposAgrupados.forEach((e) => e.faenas.forEach((f) => s.add(f)));
    faenasCatalogo.forEach((f) => {
      if (f.nombre) s.add(f.nombre);
    });
    return Array.from(s).sort((a, b) => a.localeCompare(b, "es"));
  }, [equiposAgrupados, faenasCatalogo]);

  const tiposOpciones = useMemo(() => {
    const s = new Set<string>();
    equiposAgrupados.forEach((e) => {
      if (e.primary.tipo_equipo) s.add(nombreTipoEquipo(e.primary.tipo_equipo));
    });
    return Array.from(s).sort((a, b) => a.localeCompare(b, "es"));
  }, [equiposAgrupados]);

  // Filtrado
  const filtered = useMemo(() => {
    const q = normalizarBusqueda(search);
    return equiposAgrupados.filter((item) => {
      if (estadoFilter && item.estadoClave !== estadoFilter) return false;
      if (faenaFilter) {
        if (faenaFilter === "__sin_faena__") {
          if (item.estadoClave !== "sin_faena") return false;
        } else if (!item.faenas.includes(faenaFilter)) {
          return false;
        }
      }
      if (tipoFilter && normalizarBusqueda(item.primary.tipo_equipo) !== normalizarBusqueda(tipoFilter)) return false;
      if (!q) return true;
      const eq = item.primary;
      return [eq.nombre, eq.patente, eq.tipo_equipo, eq.marca, eq.modelo, ...item.faenas]
        .some((valor) => normalizarBusqueda(valor).includes(q));
    });
  }, [equiposAgrupados, search, estadoFilter, faenaFilter, tipoFilter]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const paginados = useMemo(() => {
    const inicio = (safePage - 1) * pageSize;
    return filtered.slice(inicio, inicio + pageSize);
  }, [filtered, safePage, pageSize]);

  const tiposEdicion = Array.from(new Set([
    ...tiposCatalogo,
    ...(equipoEditando?.tipo_equipo ? [equipoEditando.tipo_equipo] : []),
  ].map(nombreTipoEquipo))).sort((a, b) => a.localeCompare(b, "es"));

  const abrirEditar = (equipo: Sujeto) => {
    setEquipoEditando(equipo);
    if (tiposCatalogo.length === 0) {
      void Api.catalogo.tiposEquipo()
        .then(({ items }) => setTiposCatalogo(items))
        .catch((err) => toast.error(Api.mensajeError(err)));
    }
  };

  const guardarEquipo = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!equipoEditando || guardando) return;

    const form = new FormData(event.currentTarget);
    const tipo = String(form.get("tipo_equipo") ?? "");
    const anio = String(form.get("anio") ?? "");

    setGuardando(true);
    try {
      await Api.equipos.editar(equipoEditando.id, {
        ...(tipo ? { tipo_equipo: tipo } : {}),
        marca: String(form.get("marca") ?? "").trim() || null,
        modelo: String(form.get("modelo") ?? "").trim() || null,
        anio: anio ? Number(anio) : null,
      });
      setEquipoEditando(null);
      toast.success("Equipo actualizado");
      void fetchEquipos();
    } catch (err) {
      toast.error(Api.mensajeError(err));
    } finally {
      setGuardando(false);
    }
  };

  const handleEliminar = async (eq: Sujeto) => {
    if (!confirm(`¿Estás seguro de eliminar el equipo «${eq.nombre}» (${eq.patente || "sin patente"})?`)) {
      return;
    }
    try {
      await Api.equipos.eliminar(eq.id);
      toast.success("Equipo eliminado correctamente");
      fetchEquipos();
    } catch (err) {
      toast.error(Api.mensajeError(err));
    }
  };

  const exportarCsv = () => {
    const cabeceras = [
      "Equipo / Vehículo",
      "Patente / ID",
      "Tipo",
      "Marca",
      "Modelo",
      "Año",
      "Faenas asignadas",
      "Estado",
      "Próximo vencimiento",
      "Certificaciones",
    ];
    const filas = filtered.map((item) => {
      const eq = item.primary;
      return [
        eq.nombre,
        eq.patente || "",
        eq.tipo_equipo || "",
        eq.marca || "",
        eq.modelo || "",
        eq.anio ?? "",
        item.faenas.join(" | ") || "Sin faena",
        item.chipLabel,
        item.proximoVenc ? `${item.proximoVenc.vence} (${item.proximoVenc.titulo})` : "—",
        item.certificaciones.join(" | ") || "—",
      ];
    });
    const csv = "\uFEFF" + [cabeceras, ...filas].map((r) => r.map(escaparCsv).join(",")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `equipos_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast.success(`Exportados ${filtered.length} equipos a CSV`);
  };

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* Header (.view-head) */}
      <div className="view-head">
        <div>
          <h2>Equipos / Vehículos</h2>
          <p>Administra todos los equipos y vehículos acreditados de tu empresa en sus diferentes faenas.</p>
        </div>
        <div className="view-head-actions">
          <button type="button" onClick={exportarCsv} className="btn-outline">
            <PlatformIcon name="download" className="w-3.5 h-3.5" />
            Exportar
          </button>
          {puedeEditar && (
            <button
              type="button"
              onClick={() => setShowAgregarModal(true)}
              className="btn-primary"
            >
              <PlatformIcon name="plus" className="w-3.5 h-3.5" />
              Agregar equipo / vehículo
            </button>
          )}
        </div>
      </div>

      {/* Dashboard 5 KPIs (.dkpis5) */}
      <div className="dkpis5">
        <div className="dkpi5">
          <div className="ic5 text-blue-600">
            <PlatformIcon name="truck" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Total equipos / vehículos</div>
            <div className="kn">{loading ? "..." : kpis.total}</div>
            <div className="ks">en tu empresa</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="checkCircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Acreditados</div>
            <div className="kn">{loading ? "..." : kpis.acreditados}</div>
            <div className="ks ok">{kpis.pct(kpis.acreditados)}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-amber-600" style={{ background: "rgba(245,158,11,.15)" }}>
            <PlatformIcon name="hourglass" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Por vencer (próx. 30 días)</div>
            <div className="kn">{loading ? "..." : kpis.porVencer}</div>
            <div className="ks warn">{kpis.pct(kpis.porVencer)}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-red-600" style={{ background: "rgba(239,68,68,.15)" }}>
            <PlatformIcon name="xcircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Doc. vencida</div>
            <div className="kn">{loading ? "..." : kpis.vencidos}</div>
            <div className="ks bad">{kpis.pct(kpis.vencidos)}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-slate-500" style={{ background: "rgba(148,163,184,.15)" }}>
            <PlatformIcon name="clipboard" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Sin faena</div>
            <div className="kn">{loading ? "..." : kpis.sinFaena}</div>
            <div className="ks">{kpis.pct(kpis.sinFaena)}% del total</div>
          </div>
        </div>
      </div>

      {/* Filtros (.view-filters) */}
      <div className="view-filters">
        <input
          type="text"
          placeholder="Buscar por patente, código, marca o tipo..."
          aria-label="Buscar equipos"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
          className="view-search"
        />

        <select
          value={estadoFilter}
          onChange={(e) => {
            setEstadoFilter(e.target.value as EstadoEquipoFiltro);
            setPage(1);
          }}
          aria-label="Filtrar por estado"
          className="view-select"
        >
          <option value="">Estado: Todos</option>
          <option value="ok">Acreditado</option>
          <option value="por_vencer">Por vencer</option>
          <option value="venc">Doc. vencida</option>
          <option value="proc">En proceso</option>
          <option value="sin_faena">Sin faena</option>
        </select>

        <select
          value={faenaFilter}
          onChange={(e) => {
            setFaenaFilter(e.target.value);
            setPage(1);
          }}
          aria-label="Filtrar por faena"
          className="view-select"
        >
          <option value="">Faena: Todas</option>
          <option value="__sin_faena__">Sin faena asignada</option>
          {faenasOpciones.map((f) => (
            <option key={f} value={f}>
              {f}
            </option>
          ))}
        </select>

        <select
          value={tipoFilter}
          onChange={(e) => {
            setTipoFilter(e.target.value);
            setPage(1);
          }}
          aria-label="Filtrar por tipo de equipo"
          className="view-select"
        >
          <option value="">Tipo: Todos</option>
          {tiposOpciones.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>

        {(search || estadoFilter || faenaFilter || tipoFilter) && (
          <button
            type="button"
            onClick={() => {
              setSearch("");
              setEstadoFilter("");
              setFaenaFilter("");
              setTipoFilter("");
              setPage(1);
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
                <th>Equipo / Vehículo</th>
                <th>Patente / ID</th>
                <th>Tipo</th>
                <th>Modelo / Marca</th>
                <th>Faenas asignadas</th>
                <th>Estado</th>
                <th>Próximo vencimiento</th>
                <th>Certificaciones</th>
                <th className="text-right">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={9} className="p-10 text-center text-slate-400">
                    Cargando registros de equipos y vehículos...
                  </td>
                </tr>
              ) : paginados.length === 0 ? (
                <tr>
                  <td colSpan={9} className="p-10 text-center text-slate-400">
                    {equiposList.length === 0
                      ? "No se encontraron equipos o vehículos registrados. Haz clic en «+ Agregar equipo / vehículo» para comenzar."
                      : "Ningún equipo coincide con los filtros seleccionados."}
                  </td>
                </tr>
              ) : (
                paginados.map((item) => {
                  const eq = item.primary;
                  const modeloMarca = [eq.marca, eq.modelo].filter(Boolean).join(" ") || "—";
                  const pv = item.proximoVenc;
                  return (
                    <tr key={item.key}>
                      <td>
                        <div className="flex items-center gap-2.5">
                          <div className="w-9 h-9 rounded-xl bg-indigo-50 text-indigo-600 grid place-items-center shrink-0">
                            <PlatformIcon name={iconoTipoEquipo(eq.tipo_equipo)} className="w-4 h-4" />
                          </div>
                          <div>
                            <Link href={`/equipos/${eq.id}`} className="ct-link">
                              {eq.nombre}
                            </Link>
                            <div className="sub">
                              {eq.anio ? `Año ${eq.anio}` : `ID ${eq.id.slice(0, 6).toUpperCase()}`}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="font-semibold font-mono text-xs text-blue-700 whitespace-nowrap">
                        {eq.patente || "Sin patente"}
                      </td>
                      <td className="text-slate-600 whitespace-nowrap">
                        {eq.tipo_equipo ? nombreTipoEquipo(eq.tipo_equipo) : "—"}
                      </td>
                      <td className="text-slate-700">{modeloMarca}</td>
                      <td>
                        {item.faenas.length > 0 ? (
                          <div>
                            <div className="font-semibold text-xs text-slate-700">
                              {item.faenas.length} {item.faenas.length === 1 ? "faena" : "faenas"}
                            </div>
                            <div
                              className="sub max-w-[150px] truncate"
                              title={item.faenas.join(", ")}
                            >
                              {item.faenas.join(", ")}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400 text-xs">Sin faena</span>
                        )}
                      </td>
                      <td>
                        <span className={`chip ${item.chipCls}`}>{item.chipLabel}</span>
                      </td>
                      <td className="whitespace-nowrap">
                        {pv ? (
                          <div>
                            <div
                              className={`text-xs font-semibold ${
                                pv.dias < 0
                                  ? "text-red-600"
                                  : pv.dias <= 30
                                  ? "text-amber-600"
                                  : "text-slate-700"
                              }`}
                            >
                              {formatoFechaCL(pv.vence)}
                            </div>
                            <div className="sub">
                              {pv.dias < 0
                                ? `hace ${Math.abs(pv.dias)} días`
                                : `en ${pv.dias} días`}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td>
                        {item.certificaciones.length > 0 ? (
                          <div className="flex flex-wrap gap-1 max-w-[190px]">
                            {item.certificaciones.slice(0, 2).map((c) => (
                              <span key={c} className="cert-tag" title={c}>
                                {c.length > 16 ? `${c.slice(0, 16)}…` : c}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-slate-400 text-xs">—</span>
                        )}
                      </td>
                      <td className="text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <Link
                            href={`/equipos/${eq.id}`}
                            className="act-ico"
                            title="Ver ficha del equipo"
                            aria-label={`Ver ficha de ${eq.nombre}`}
                          >
                            <PlatformIcon name="eye" className="w-4 h-4" />
                          </Link>
                          {puedeEditar && (
                            <>
                              <button
                                type="button"
                                onClick={() => abrirEditar(eq)}
                                className="act-ico"
                                title="Editar equipo"
                                aria-label={`Editar ${eq.nombre}`}
                              >
                                Editar
                              </button>
                              <button
                                type="button"
                                onClick={() => handleEliminar(eq)}
                                className="act-ico hover:!text-red-600 hover:!bg-red-50"
                                title="Eliminar equipo"
                                aria-label={`Eliminar ${eq.nombre}`}
                              >
                                <PlatformIcon name="trash" className="w-4 h-4" />
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Footer de tabla (.tfoot) */}
        <div className="tfoot flex-wrap gap-3">
          <span>
            {filtered.length === 0
              ? "Mostrando 0 equipos"
              : `Mostrando ${(safePage - 1) * pageSize + 1} a ${Math.min(
                  safePage * pageSize,
                  filtered.length
                )} de ${filtered.length} equipos`}
          </span>
          <div className="flex items-center gap-2">
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
              aria-label="Equipos por página"
              className="px-2 py-1 text-xs border border-slate-200 rounded-md bg-white text-slate-700"
            >
              <option value={10}>10 por página</option>
              <option value={20}>20 por página</option>
              <option value={50}>50 por página</option>
            </select>
            {totalPages > 1 && (
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={safePage <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 text-xs border border-slate-200 rounded-md bg-white disabled:opacity-40"
                >
                  Anterior
                </button>
                <span className="px-2 text-xs font-semibold text-slate-700">
                  {safePage} / {totalPages}
                </span>
                <button
                  type="button"
                  disabled={safePage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="px-2.5 py-1 text-xs border border-slate-200 rounded-md bg-white disabled:opacity-40"
                >
                  Siguiente
                </button>
              </div>
            )}
          </div>
        </div>
      </div>

      <Modal
        abierto={!!equipoEditando}
        titulo="Editar equipo"
        onCerrar={() => { if (!guardando) setEquipoEditando(null); }}
      >
        {equipoEditando && (
          <form key={equipoEditando.id} onSubmit={guardarEquipo} className="space-y-4">
            <dl className="grid gap-3 text-xs sm:grid-cols-3">
              <div><dt className="font-semibold">Patente</dt><dd>{equipoEditando.patente || "—"}</dd></div>
              <div><dt className="font-semibold">Contrato</dt><dd>{equipoEditando.contrato?.nombre || "Sin contrato"}</dd></div>
              <div><dt className="font-semibold">Estado</dt><dd>{{
                ok: "Acreditado", proc: "En proceso", venc: "Vencido", falta: "Pendiente", baja: "Inactivo",
              }[equipoEditando.estado]}</dd></div>
            </dl>
            <p className="text-xs text-slate-500">Patente, contrato y estado son de solo lectura.</p>
            <fieldset disabled={guardando} className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs font-semibold text-slate-700">
                Tipo de equipo
                <select
                  name="tipo_equipo"
                  defaultValue={nombreTipoEquipo(equipoEditando.tipo_equipo ?? "")}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white p-2.5 text-xs"
                >
                  <option value="" disabled>Selecciona un tipo</option>
                  {tiposEdicion.map((tipo) => <option key={tipo} value={tipo}>{tipo}</option>)}
                </select>
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Marca
                <input name="marca" defaultValue={equipoEditando.marca ?? ""} className="mt-1 w-full rounded-lg border border-slate-300 p-2.5 text-xs" />
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Modelo
                <input name="modelo" defaultValue={equipoEditando.modelo ?? ""} className="mt-1 w-full rounded-lg border border-slate-300 p-2.5 text-xs" />
              </label>
              <label className="block text-xs font-semibold text-slate-700">
                Año
                <input name="anio" type="number" step="1" defaultValue={equipoEditando.anio ?? ""} className="mt-1 w-full rounded-lg border border-slate-300 p-2.5 text-xs" />
              </label>
            </fieldset>
            <div className="flex justify-end gap-3">
              <button type="button" disabled={guardando} onClick={() => setEquipoEditando(null)} className="btn-outline">
                Cancelar
              </button>
              <button type="submit" disabled={guardando} className="btn-primary disabled:opacity-50">
                {guardando ? "Guardando..." : "Guardar"}
              </button>
            </div>
          </form>
        )}
      </Modal>

      <AgregarSujetosModal
        cat="equipo"
        abierto={showAgregarModal}
        onCerrar={() => setShowAgregarModal(false)}
        onGuardado={fetchEquipos}
      />
    </div>
  );
}
