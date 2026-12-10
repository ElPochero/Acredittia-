"use client";
import React, { useState, useEffect } from "react";
import * as Api from "@/lib/platform/cliente";
import { Contrato, DocumentoFila, Matriz, PlataformaContrato, Sujeto } from "@/lib/platform/tipos";
import { Paginador, Modal } from "@/components/shared/ui";
import { toast } from "sonner";
import SubjectDetail from "@/components/platform/SubjectDetail";
import { AgregarSujetosModal } from "@/components/platform/AgregarSujetosModal";
import { GoogleSheetsModal } from "./GoogleSheetsModal";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

interface TabEquiposContratoProps {
  contrato: Contrato;
  plataformas: PlataformaContrato[];
}

export function TabEquiposContrato({ contrato, plataformas }: TabEquiposContratoProps) {
  const [equipos, setEquipos] = useState<Api.Pagina<Sujeto> | null>(null);
  const [selectedEquipoId, setSelectedEquipoId] = useState<string | null>(null);
  const [showGSheets, setShowGSheets] = useState(false);
  const [page, setPage] = useState(1);
  const [cargando, setCargando] = useState(false);
  const [vista, setVista] = useState<"lista" | "cuadricula">("lista");
  const [matriz, setMatriz] = useState<Matriz | null>(null);
  const [cargandoMatriz, setCargandoMatriz] = useState(false);
  const [showAddEquipo, setShowAddEquipo] = useState(false);
  const [showPicker, setShowPicker] = useState(false);
  const [showFiltros, setShowFiltros] = useState(true);
  const [qFlota, setQFlota] = useState("");
  const [flota, setFlota] = useState<Sujeto[]>([]);
  const [buscando, setBuscando] = useState(false);
  const [selIds, setSelIds] = useState<string[]>([]);
  const [importando, setImportando] = useState(false);
  const [docsAmbito, setDocsAmbito] = useState<DocumentoFila[]>([]);
  const [qFiltro, setQFiltro] = useState("");
  const [filtroTipo, setFiltroTipo] = useState("Todos");
  const [filtroEstado, setFiltroEstado] = useState("Todos");

  const cargar = async () => {
    try {
      setCargando(true);
      const [res, resDocs] = await Promise.all([
        Api.contratos.equipos(contrato.id, { page, page_size: 50 }),
        Api.documentos
          .listar({ contrato_id: contrato.id, ambito: "equipo", page_size: 100 })
          .catch(() => ({ items: [] as DocumentoFila[] })),
      ]);
      setEquipos(res);
      setDocsAmbito(resDocs.items || []);
    } catch (e) {
      console.error("Error al cargar equipos", e);
    } finally {
      setCargando(false);
    }
  };

  const cargarMatriz = async () => {
    try {
      setCargandoMatriz(true);
      const res = await Api.contratos.matriz(contrato.id, {
        tipo: "equipo",
        incluir_opcionales: true,
        page,
        page_size: 50,
      });
      setMatriz(res);
    } catch (e) {
      console.error("Error al cargar matriz de equipos", e);
    } finally {
      setCargandoMatriz(false);
    }
  };

  useEffect(() => {
    cargar();
  }, [page, contrato.id]);

  useEffect(() => {
    if (vista === "cuadricula") {
      cargarMatriz();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vista, page, contrato.id]);

  const buscarFlota = async () => {
    setBuscando(true);
    try {
      const res = await Api.equipos.listar({ search: qFlota.trim() || undefined, page_size: 50 });
      setFlota(res.items || []);
      setSelIds([]);
    } catch (e: any) {
      toast.error(e.message || "Error al buscar en la flota");
    } finally {
      setBuscando(false);
    }
  };

  const patentesEnContrato = new Set(
    (equipos?.items || []).filter((s) => s.estado !== "baja").map((s) => (s.patente || "").toUpperCase()),
  );

  const handleImportar = async () => {
    if (selIds.length === 0) {
      toast.error("Selecciona al menos un equipo");
      return;
    }
    setImportando(true);
    try {
      const res = await Api.contratos.importarEquipos(contrato.id, selIds);
      toast.success(`${res.importados} equipo(s) agregados al contrato`);
      setShowPicker(false);
      setSelIds([]);
      cargar();
    } catch (e: any) {
      toast.error(e.message || "Error al importar equipos");
    } finally {
      setImportando(false);
    }
  };

  const list = equipos ? equipos.items : [];
  const tiposDisponibles = React.useMemo(
    () => Array.from(new Set(list.map((s) => s.tipo_equipo).filter(Boolean) as string[])).sort(),
    [list]
  );
  const normalizar = (v?: string | null) =>
    (v || "").trim().toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");

  const filteredList = React.useMemo(() => {
    const term = normalizar(qFiltro);
    return list.filter((s) => {
      if (filtroTipo !== "Todos" && normalizar(s.tipo_equipo) !== normalizar(filtroTipo)) return false;
      if (filtroEstado !== "Todos") {
        if (filtroEstado === "proc" && s.estado !== "proc" && s.estado !== "falta") return false;
        if (filtroEstado !== "proc" && s.estado !== filtroEstado) return false;
      }
      if (term) {
        const hay = normalizar(`${s.patente || ""} ${s.tipo_equipo || ""} ${s.marca || ""} ${s.modelo || ""}`);
        if (!hay.includes(term)) return false;
      }
      return true;
    });
  }, [list, qFiltro, filtroTipo, filtroEstado]);

  const total = contrato.stats?.equipos?.total || 0;
  const acred = contrato.stats?.equipos?.acreditados || 0;

  const mant = list.filter((s) => s.estado === "proc" || s.estado === "falta").length;
  const fueraSvc = list.filter((s) => s.estado === "venc").length;
  const baja = list.filter((s) => s.estado === "baja").length;

  const kpis = [
    { ic: <PlatformIcon name="truck" className="w-5 h-5 text-slate-600" />, lbl: "Total equipos", n: total, sub: "unidades", c: "#64748B" },
    { ic: <PlatformIcon name="checkCircle" className="w-5 h-5 text-emerald-600" />, lbl: "Operativos", n: acred, sub: `${Math.round((acred / (total || 1)) * 100)}% del total`, c: "#15803d" },
    { ic: <PlatformIcon name="wrench" className="w-5 h-5 text-amber-600" />, lbl: "En proceso", n: mant, sub: "En página actual", c: "#b45309" },
    { ic: <PlatformIcon name="xcircle" className="w-5 h-5 text-red-600" />, lbl: "Fuera de servicio", n: fueraSvc, sub: "En página actual", c: "#b91c1c" },
    { ic: "⊖", lbl: "Dados de baja", n: baja, sub: "En página actual", c: "#64748b" },
  ];

  // Estadísticas reales de documentos del ámbito equipos del contrato
  const ok = docsAmbito.filter((d) => d.estado_calc === "ok").length;
  const pv = docsAmbito.filter((d) => d.estado_calc === "porvenc").length;
  const vc = docsAmbito.filter((d) => d.estado_calc === "venc").length;
  const totDocs = docsAmbito.length;
  const pct = totDocs > 0 ? Math.round((ok / totDocs) * 100) : 0;

  const requisitosCriticos = React.useMemo(() => {
    const mapa = new Map<string, { venc: number; porvenc: number }>();
    for (const d of docsAmbito) {
      if (d.estado_calc !== "venc" && d.estado_calc !== "porvenc") continue;
      const cur = mapa.get(d.titulo) || { venc: 0, porvenc: 0 };
      if (d.estado_calc === "venc") cur.venc += 1;
      else cur.porvenc += 1;
      mapa.set(d.titulo, cur);
    }
    return Array.from(mapa.entries())
      .map(([titulo, c]) => ({
        titulo,
        venc: c.venc,
        porvenc: c.porvenc,
        total: c.venc + c.porvenc,
        esVencido: c.venc > 0,
      }))
      .sort((a, b) => b.venc - a.venc || b.total - a.total)
      .slice(0, 5);
  }, [docsAmbito]);

  const r = 52, C = 2 * Math.PI * r;
  const segs: [string, number][] = [["#3f8f5b", ok], ["#d68a2e", pv], ["#c0392b", vc]];
  let off = 0;

  if (selectedEquipoId) {
    return (
      <div className="w-full">
        <SubjectDetail
          tipo="equipos"
          id={selectedEquipoId}
          contratoIdContext={contrato.id}
          onBack={() => {
            setSelectedEquipoId(null);
            cargar();
            if (vista === "cuadricula") cargarMatriz();
          }}
        />
      </div>
    );
  }

  return (
    <div className="flex flex-col xl:flex-row gap-5 items-start">
      <div className="flex-1 min-w-0 w-full">
        <div className="flex items-start justify-between flex-wrap mb-3.5 gap-3">
          <div className="min-w-[220px] flex-1">
            <h3 className="text-[#1E293B] text-[0.95rem] font-bold">Equipos y vehículos del contrato</h3>
            <p className="text-[0.78rem] text-slate-500 m-0 mt-0.5">Consulta y gestiona todos los equipos y vehículos asociados a este contrato.</p>
          </div>
          <div className="flex gap-2 items-center flex-wrap justify-end">
            <div className="flex items-center bg-white border border-slate-200 rounded-lg p-0.5 shadow-sm h-[32px]">
              <button
                type="button"
                onClick={() => setVista("lista")}
                className={`px-2.5 h-full font-bold text-[0.74rem] rounded-md flex items-center gap-1 transition-colors ${
                  vista === "lista"
                    ? "bg-white text-slate-800 shadow-[0_1px_2px_rgba(0,0,0,0.05)] border border-slate-200"
                    : "bg-transparent text-slate-500 hover:text-slate-700"
                }`}
              >
                <span>≡</span> Lista
              </button>
              <button
                type="button"
                onClick={() => setVista("cuadricula")}
                className={`px-2.5 h-full font-bold text-[0.74rem] rounded-md flex items-center gap-1 transition-colors ${
                  vista === "cuadricula"
                    ? "bg-white text-slate-800 shadow-[0_1px_2px_rgba(0,0,0,0.05)] border border-slate-200"
                    : "bg-transparent text-slate-500 hover:text-slate-700"
                }`}
              >
                <span>⊞</span> Cuadrícula
              </button>
            </div>
            <button
              onClick={() => setShowGSheets(true)}
              className="px-3 py-1.5 bg-white border border-slate-300 text-emerald-700 rounded text-[0.78rem] font-medium hover:bg-slate-50 transition-colors shadow-sm flex items-center gap-1.5"
            >
              <PlatformIcon name="chart" className="w-4 h-4 text-emerald-600" /> Hoja de cálculo
            </button>
            <button onClick={() => setShowAddEquipo(true)} className="px-3 py-1.5 bg-blue-600 text-white rounded text-[0.78rem] font-medium hover:bg-blue-700 transition-colors shadow-sm">
              + Agregar equipo
            </button>
            <button onClick={() => { setShowPicker(true); setFlota([]); setQFlota(""); setSelIds([]); }} className="px-3 py-1.5 bg-white border border-slate-300 text-slate-700 rounded text-[0.78rem] font-medium hover:bg-slate-50 transition-colors shadow-sm">
              ⧉ Desde flota
            </button>
            <button onClick={() => setShowFiltros(v => !v)} className="px-3 py-1.5 border border-slate-300 text-slate-700 rounded text-[0.78rem] font-medium hover:bg-slate-50 transition-colors shadow-sm bg-white inline-flex items-center gap-1.5">
              <PlatformIcon name="filter" className="w-3.5 h-3.5" /> Filtros
            </button>
          </div>
        </div>

        <div className="flex gap-4 mb-4 flex-wrap">
          {kpis.map((k, i) => (
            <div key={i} className="bg-[#F8FAFC] rounded-xl px-4 py-3 flex items-center gap-2.5 border border-slate-200 min-w-[140px] shadow-sm flex-1">
              <span className="text-[1.1rem]">{k.ic}</span>
              <div>
                <div className="text-[0.72rem] text-slate-500">{k.lbl}</div>
                <div className="text-[1.3rem] font-extrabold text-[#0F172A] leading-tight">{k.n}</div>
                <div className="text-[0.7rem]" style={{ color: k.c }}>{k.sub}</div>
              </div>
            </div>
          ))}
        </div>

        <div className={`flex flex-wrap gap-2.5 mb-4 items-center ${showFiltros ? "" : "hidden"}`}>
          <input
            aria-label="Buscar equipos por patente, tipo o marca"
            value={qFiltro}
            onChange={(e) => setQFiltro(e.target.value)}
            className="flex-1 min-w-[200px] max-w-[360px] bg-white border border-slate-200 rounded-[10px] px-3.5 py-2.5 text-[0.88rem] text-slate-800 placeholder-slate-400 outline-none shadow-sm"
            placeholder="Buscar por patente, tipo o marca..."
          />
          <select
            aria-label="Filtrar por tipo de equipo"
            value={filtroTipo}
            onChange={(e) => setFiltroTipo(e.target.value)}
            className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-600 cursor-pointer outline-none shadow-sm"
          >
            <option value="Todos">Tipo: Todos</option>
            {tiposDisponibles.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>
          <select
            aria-label="Filtrar por estado"
            value={filtroEstado}
            onChange={(e) => setFiltroEstado(e.target.value)}
            className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-600 cursor-pointer outline-none shadow-sm"
          >
            <option value="Todos">Estado: Todos</option>
            <option value="ok">Operativo</option>
            <option value="proc">En proceso</option>
            <option value="venc">Vencidos / Fuera de servicio</option>
            <option value="baja">Dado de baja</option>
          </select>
          {(qFiltro || filtroTipo !== "Todos" || filtroEstado !== "Todos") && (
            <button
              type="button"
              onClick={() => {
                setQFiltro("");
                setFiltroTipo("Todos");
                setFiltroEstado("Todos");
              }}
              className="px-3 py-2 text-xs font-semibold text-blue-600 hover:underline bg-transparent border-0 cursor-pointer"
            >
              Limpiar filtros
            </button>
          )}
        </div>

        {vista === "cuadricula" ? (
          <div className="mb-4">
            {cargandoMatriz && !matriz ? (
              <div className="p-8 text-center text-slate-500 text-sm bg-white rounded-xl border border-slate-200">
                Cargando matriz de cumplimiento de equipos...
              </div>
            ) : (() => {
              const hayFiltroLocal = Boolean(
                qFiltro.trim() || filtroTipo !== "Todos" || filtroEstado !== "Todos"
              );
              const visiblesIds = new Set(filteredList.map((v) => v.id));
              const filasMatriz = (matriz?.filas || []).filter(
                (f) => !hayFiltroLocal || visiblesIds.has(f.sujeto_id)
              );
              const columnas = matriz?.columnas || [];

              if (filasMatriz.length === 0) {
                return (
                  <div className="p-8 text-center text-slate-500 text-sm bg-white rounded-xl border border-slate-200">
                    {list.length === 0 ? "Sin equipos registrados" : "Sin resultados para los filtros aplicados"}
                  </div>
                );
              }

              return (
                <>
                  <div className="cuad-wrap">
                    <table className="cuad-table">
                      <thead>
                        <tr>
                          <th style={{ minWidth: "200px" }}>Equipo / Vehículo</th>
                          {columnas.length === 0 ? (
                            <th style={{ textAlign: "left", paddingLeft: "14px", color: "#475569", fontSize: "0.7rem" }}>
                              Requisitos documentales
                            </th>
                          ) : (
                            columnas.map((col, idx) => (
                              <th
                                key={`${col.titulo}-${idx}`}
                                style={{
                                  width: "102px",
                                  maxWidth: "110px",
                                  whiteSpace: "normal",
                                  overflowWrap: "break-word",
                                  lineHeight: 1.2,
                                  fontSize: "0.66rem",
                                  fontWeight: 700,
                                  color: "#334155",
                                }}
                                title={`${col.titulo}${col.obligatorio ? " (Obligatorio)" : " (Opcional)"}`}
                              >
                                <span>{col.titulo}</span>
                                {col.obligatorio && (
                                  <span className="text-red-500 ml-0.5" aria-label="obligatorio">*</span>
                                )}
                              </th>
                            ))
                          )}
                        </tr>
                      </thead>
                      <tbody>
                        {filasMatriz.map((f) => {
                          const porCol = new Map(f.celdas.map((c) => [c.col, c]));
                          return (
                            <tr key={f.sujeto_id}>
                              <td>
                                <button
                                  type="button"
                                  onClick={() => setSelectedEquipoId(f.sujeto_id)}
                                  className="text-[0.78rem] font-bold text-blue-700 hover:underline text-left block cursor-pointer bg-transparent border-0 p-0"
                                >
                                  {f.nombre}
                                </button>
                                <div className="text-[0.65rem] text-slate-500 font-normal">
                                  {f.cargo || "Equipo"} · {f.cumplimiento_pct}%
                                </div>
                              </td>
                              {columnas.length === 0 ? (
                                <td style={{ textAlign: "left", paddingLeft: "14px" }}>
                                  <div className="flex items-center justify-between gap-3 text-xs text-slate-500">
                                    <span>Sin documentos registrados aún</span>
                                    <button
                                      type="button"
                                      onClick={() => setSelectedEquipoId(f.sujeto_id)}
                                      className="text-[0.74rem] font-semibold text-blue-600 hover:text-blue-700 hover:underline bg-transparent border-0 p-0 cursor-pointer shrink-0"
                                    >
                                      Abrir ficha →
                                    </button>
                                  </div>
                                </td>
                              ) : (
                                columnas.map((col, idx) => {
                                  const celda = porCol.get(idx);
                                  if (!celda) {
                                    return (
                                      <td key={idx}>
                                        <span className="text-slate-300 text-xs select-none" title="No aplica">—</span>
                                      </td>
                                    );
                                  }
                                  const est = celda.estado_calc;
                                  const cellCls =
                                    est === "ok"
                                      ? "cuad-ok"
                                      : est === "porvenc"
                                      ? "cuad-porvenc"
                                      : est === "venc"
                                      ? "cuad-venc"
                                      : "cuad-falta";
                                  const tooltip = `${col.titulo}: ${
                                    est === "ok" ? "Al día" : est === "porvenc" ? "Por vencer" : est === "venc" ? "Vencido" : "Falta"
                                  }${celda.vence ? ` (vence ${celda.vence})` : ""}`;
                                  return (
                                    <td key={idx} className={cellCls}>
                                      <button
                                        type="button"
                                        onClick={() => setSelectedEquipoId(f.sujeto_id)}
                                        title={tooltip}
                                        aria-label={`${f.nombre} — ${tooltip}`}
                                        className="w-full flex flex-col items-center justify-center gap-0.5 py-0.5 rounded transition-opacity hover:opacity-80 cursor-pointer bg-transparent border-0"
                                      >
                                        {est === "ok" ? (
                                          <>
                                            <PlatformIcon name="checkCircle" className="w-4 h-4 text-emerald-600" />
                                            <span className="text-[0.6rem] font-medium text-emerald-700 leading-tight whitespace-nowrap">
                                              {celda.vence || "Vigente"}
                                            </span>
                                          </>
                                        ) : est === "porvenc" ? (
                                          <>
                                            <PlatformIcon name="clock" className="w-4 h-4 text-amber-500" />
                                            <span className="text-[0.6rem] font-medium text-amber-700 leading-tight whitespace-nowrap">
                                              {celda.vence || "Por vencer"}
                                            </span>
                                          </>
                                        ) : est === "venc" ? (
                                          <>
                                            <PlatformIcon name="xcircle" className="w-4 h-4 text-red-600" />
                                            <span className="text-[0.6rem] font-medium text-red-700 leading-tight whitespace-nowrap">
                                              {celda.vence || "Vencido"}
                                            </span>
                                          </>
                                        ) : (
                                          <span className="text-slate-400 text-sm font-medium leading-none select-none">×</span>
                                        )}
                                      </button>
                                    </td>
                                  );
                                })
                              )}
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  {columnas.length === 0 ? (
                    <div className="text-[0.74rem] text-slate-500 mt-2.5 px-1">
                      Las columnas de la cuadrícula aparecen automáticamente al registrar requisitos o documentos en los equipos del contrato.
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-4 text-[0.72rem] text-slate-500 mt-2.5 px-1">
                      <span className="inline-flex items-center gap-1.5">
                        <PlatformIcon name="checkCircle" className="w-3.5 h-3.5 text-emerald-600" /> Al día
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <PlatformIcon name="clock" className="w-3.5 h-3.5 text-amber-500" /> Por vencer
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <PlatformIcon name="xcircle" className="w-3.5 h-3.5 text-red-600" /> Vencido
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="text-slate-400 font-semibold">×</span> Falta
                      </span>
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-slate-400 font-bold">—</span> No aplica
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="text-red-500 font-bold">*</span> obligatorio
                      </span>
                      <span className="text-slate-400">
                        · {columnas.length} {columnas.length === 1 ? "requisito" : "requisitos"} · {filasMatriz.length} {filasMatriz.length === 1 ? "equipo" : "equipos"}
                      </span>
                    </div>
                  )}
                </>
              );
            })()}
          </div>
        ) : (
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm mb-4">
          {cargando ? (
            <div className="p-8 text-center text-slate-500 text-sm">Cargando equipos...</div>
          ) : (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-[0.75rem] text-slate-500 font-bold uppercase tracking-wider">
                  <th className="p-3 font-semibold">Patente</th>
                  <th className="p-3 font-semibold">Tipo</th>
                  <th className="p-3 font-semibold">Marca / Modelo</th>
                  <th className="p-3 font-semibold">Faena</th>
                  <th className="p-3 font-semibold">Plataformas</th>
                  <th className="p-3 font-semibold">Estado</th>
                  <th className="p-3 font-semibold">Acreditación</th>
                  <th className="p-3 font-semibold">Últ. act.</th>
                  <th className="p-3 font-semibold text-right">Acciones</th>
                </tr>
              </thead>
              <tbody>
                {filteredList.map((s, i) => {
                  const pct = s.stats.cumplimiento_pct || 0;
                  const acredLbl = pct >= 70 ? 'Acreditado' : pct >= 40 ? 'Por acreditar' : 'No acreditado';
                  const estLbl = s.estado === 'ok' ? 'Operativo' : s.estado === 'venc' ? 'Fuera de servicio' : s.estado === 'baja' ? 'Dado de baja' : 'En mantención';
                  
                  return (
                    <tr key={s.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50 transition-colors">
                      <td className="p-3 text-[0.78rem] font-semibold text-cyan-700">
                        <button type="button" onClick={() => setSelectedEquipoId(s.id)} className="hover:underline text-left cursor-pointer">{s.patente || `EQ-${String(i+1).padStart(3,'0')}`}</button>
                      </td>
                      <td className="p-3 text-[0.8rem] text-slate-500">{s.tipo_equipo || 'Equipo'}</td>
                      <td className="p-3 text-[0.8rem]">{s.marca || '—'} {s.modelo || ''}</td>
                      <td className="p-3 text-[0.8rem]">{contrato.faena?.nombre || "Faena"}</td>
                      <td className="p-3 text-[0.75rem]">
                        {plataformas.map((p) => (
                          <span key={p.id ?? p.faena_plataforma_id ?? p.nombre} className="font-bold text-slate-700 bg-slate-100 px-1.5 py-0.5 rounded mr-1">{p.nombre}</span>
                        ))}
                      </td>
                      <td className="p-3">
                        <span className={`px-2 py-0.5 rounded-full text-[0.68rem] font-bold ${
                          s.estado === 'ok' ? 'bg-emerald-100 text-emerald-700' :
                          s.estado === 'venc' ? 'bg-red-100 text-red-700' :
                          s.estado === 'baja' ? 'bg-slate-100 text-slate-700' : 'bg-amber-100 text-amber-700'
                        }`}>
                          {estLbl}
                        </span>
                      </td>
                      <td className="p-3">
                        <span className={`px-2 py-0.5 rounded text-[0.68rem] font-bold ${
                          pct >= 70 ? 'bg-emerald-50 text-emerald-700' : 'bg-red-50 text-red-700'
                        }`}>
                          {acredLbl} ({pct}%)
                        </span>
                      </td>
                      <td className="p-3 text-[0.72rem] text-slate-500">—</td>
                      <td className="p-3 text-[0.8rem] text-right">
                        <button type="button" onClick={() => setSelectedEquipoId(s.id)} className="text-blue-600 font-semibold hover:underline cursor-pointer">Ver detalle</button>
                      </td>
                    </tr>
                  );
                })}
                {filteredList.length === 0 && !cargando && (
                  <tr>
                    <td colSpan={9} className="p-6 text-center text-slate-500 text-sm">
                      {list.length === 0 ? "Sin equipos registrados" : "Ningún equipo coincide con los filtros actuales"}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </div>
        )}
        
        {equipos && equipos.total_pages > 1 && (
          <div className="flex justify-between items-center bg-white border border-slate-200 rounded-xl px-4 py-2 shadow-sm text-[0.8rem]">
            <span className="text-slate-500">Mostrando {(page - 1) * 50 + 1} a {Math.min(page * 50, equipos.total)} de {equipos.total} equipos</span>
            <Paginador page={page} totalPaginas={equipos.total_pages} total={equipos.total} etiqueta="equipos" onPagina={setPage} />
          </div>
        )}
      </div>

      <div className="w-full xl:w-[260px] shrink-0 flex flex-col gap-4">
        {/* Cumplimiento Card */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex justify-between items-center mb-5">
            <h3 className="font-bold text-[0.85rem] text-slate-800 leading-tight">Cumplimiento<br/>equipos</h3>
            <span className="text-[0.68rem] font-semibold bg-slate-100 text-slate-600 rounded px-2 py-0.5">
              {totDocs} docs
            </span>
          </div>
          {totDocs === 0 ? (
            <div className="py-6 text-center text-xs text-slate-400">Sin documentos de equipos registrados</div>
          ) : (
            <div className="flex flex-col items-center">
              <div className="relative w-[130px] h-[130px] mb-5">
                <svg width="130" height="130" viewBox="0 0 170 170" className="rotate-[-90deg]">
                  <circle cx="85" cy="85" r={r} fill="none" stroke="#eee5da" strokeWidth="18" />
                  {segs.map(([col, val], i) => {
                    const len = (val / totDocs) * C;
                    const el = <circle key={i} cx="85" cy="85" r={r} fill="none" stroke={col} strokeWidth="18" strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-off} />;
                    off += len;
                    return el;
                  })}
                </svg>
                <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
                  <span className="text-3xl font-extrabold text-[#0F172A] leading-none mb-0.5">{pct}%</span>
                  <span className="text-[0.55rem] text-slate-500 font-semibold leading-tight uppercase tracking-wide">Cumplimiento<br/>real</span>
                </div>
              </div>
              <div className="w-full space-y-2.5 text-[0.75rem]">
                <div className="flex justify-between items-center"><div className="flex items-center gap-2"><div className="w-2.5 h-2.5 rounded-full bg-[#3f8f5b]"></div><span className="text-slate-600 font-medium">Vigentes</span></div><span className="font-bold text-slate-800">{ok} <span className="text-slate-400 font-normal">({Math.round((ok / totDocs) * 100)}%)</span></span></div>
                <div className="flex justify-between items-center"><div className="flex items-center gap-2"><div className="w-2.5 h-2.5 rounded-full bg-[#d68a2e]"></div><span className="text-slate-600 font-medium">Por vencer</span></div><span className="font-bold text-slate-800">{pv} <span className="text-slate-400 font-normal">({Math.round((pv / totDocs) * 100)}%)</span></span></div>
                <div className="flex justify-between items-center"><div className="flex items-center gap-2"><div className="w-2.5 h-2.5 rounded-full bg-[#c0392b]"></div><span className="text-slate-600 font-medium">Vencidas</span></div><span className="font-bold text-slate-800">{vc} <span className="text-slate-400 font-normal">({Math.round((vc / totDocs) * 100)}%)</span></span></div>
              </div>
            </div>
          )}
        </div>

        {/* Requisitos Críticos */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex justify-between items-center mb-4">
            <h3 className="font-bold text-[0.85rem] text-slate-800">Requisitos<br/>críticos</h3>
            <button
              type="button"
              onClick={() => {
                setShowFiltros(true);
                setFiltroEstado("venc");
              }}
              className="text-[0.7rem] text-blue-600 font-bold cursor-pointer hover:underline bg-transparent border-0 p-0 leading-tight"
            >
              Ver<br/>todos
            </button>
          </div>
          {requisitosCriticos.length === 0 ? (
            <div className="rounded-lg border border-emerald-100 bg-emerald-50/50 p-3 text-center text-xs text-emerald-700 font-medium">
              Sin requisitos vencidos ni por vencer
            </div>
          ) : (
            <div className="flex flex-col gap-3">
              {requisitosCriticos.map((rc) => (
                <div key={rc.titulo} className={`flex gap-2.5 items-start p-2.5 rounded-lg border ${rc.esVencido ? "bg-red-50/50 border-red-100" : "bg-amber-50/50 border-amber-100"}`}>
                  <PlatformIcon name="alert" className={`w-4 h-4 mt-0.5 shrink-0 ${rc.esVencido ? "text-red-500" : "text-amber-500"}`} />
                  <div className="flex-1 min-w-0">
                    <div className="text-[0.75rem] font-bold text-slate-800 truncate">{rc.titulo}</div>
                    <div className="text-[0.65rem] text-slate-500">
                      {rc.venc > 0 ? `${rc.venc} vencido(s)` : ""}{rc.venc > 0 && rc.porvenc > 0 ? " · " : ""}{rc.porvenc > 0 ? `${rc.porvenc} por vencer` : ""}
                    </div>
                  </div>
                  <span className={`text-[0.6rem] font-bold px-1.5 py-0.5 rounded border shrink-0 ${rc.esVencido ? "text-red-600 bg-red-100 border-red-200" : "text-amber-700 bg-amber-100 border-amber-200"}`}>
                    {rc.esVencido ? "Vencido" : "Por vencer"}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <AgregarSujetosModal
        cat="equipo"
        abierto={showAddEquipo}
        onCerrar={() => setShowAddEquipo(false)}
        onGuardado={() => {
          cargar();
          if (vista === "cuadricula") cargarMatriz();
        }}
        contratoIdInicial={contrato.id}
      />

      <Modal abierto={showPicker} titulo="Agregar desde la flota" onCerrar={() => setShowPicker(false)} ancho="max-w-lg">
        <div className="flex flex-col gap-3">
          <div className="flex gap-2">
            <input
              aria-label="Buscar en la flota"
              className="flex-1 bg-white border border-slate-200 rounded-lg px-3 py-2 text-[0.85rem] text-slate-800 outline-none"
              placeholder="Buscar por patente, marca o modelo..."
              value={qFlota}
              onChange={(e) => setQFlota(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") buscarFlota(); }}
            />
            <button
              onClick={buscarFlota}
              disabled={buscando}
              className="px-4 py-2 bg-slate-800 text-white font-bold text-[0.85rem] rounded-lg hover:bg-slate-700 disabled:opacity-50"
            >
              {buscando ? "Buscando..." : "Buscar"}
            </button>
          </div>
          {flota.length > 0 && (
            <ul className="flex flex-col gap-1.5 m-0 p-0 list-none max-h-[300px] overflow-y-auto">
              {flota.map((s) => {
                const yaEsta = patentesEnContrato.has((s.patente || "").toUpperCase());
                const marcado = selIds.includes(s.id);
                return (
                  <li key={s.id}>
                    <label className={`flex items-center gap-3 rounded-lg border px-3 py-2 text-[0.82rem] ${yaEsta ? "border-slate-100 bg-slate-50 text-slate-400" : "border-slate-200 bg-white cursor-pointer hover:bg-slate-50"}`}>
                      <input
                        type="checkbox"
                        disabled={yaEsta}
                        checked={marcado}
                        onChange={() => setSelIds(prev => marcado ? prev.filter(id => id !== s.id) : [...prev, s.id])}
                        className="w-4 h-4 accent-blue-600"
                      />
                      <span className="font-bold">{s.patente}</span>
                      <span className="text-slate-500 truncate">{s.tipo_equipo} {s.marca} {s.modelo}</span>
                      {yaEsta && <span className="ml-auto text-[0.7rem] font-bold">En este contrato</span>}
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
          <div className="flex justify-end gap-2 mt-1">
            <button
              onClick={() => setShowPicker(false)}
              className="px-4 py-2 border border-slate-200 text-slate-600 font-bold text-[0.85rem] rounded-lg hover:bg-slate-50"
            >
              Cerrar
            </button>
            <button
              onClick={handleImportar}
              disabled={importando || selIds.length === 0}
              className="px-4 py-2 bg-blue-600 text-white font-bold text-[0.85rem] rounded-lg hover:bg-blue-700 disabled:opacity-50"
            >
              {importando ? "Agregando..." : `Agregar ${selIds.length} equipo(s)`}
            </button>
          </div>
        </div>
      </Modal>

      <GoogleSheetsModal
        abierto={showGSheets}
        onCerrar={() => setShowGSheets(false)}
        contratoId={contrato.id}
        contratoNombre={contrato.nombre}
        contratoCodigo={contrato.codigo}
        tabInicial="equipos"
      />
    </div>
  );
}
