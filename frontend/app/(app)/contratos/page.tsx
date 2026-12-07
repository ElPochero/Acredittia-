"use client";

import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import { NuevaModalContrato } from "@/components/platform/contratos/NuevaModalContrato";
import { EditarContratoModal } from "@/components/platform/contratos/EditarContratoModal";
import { ContratosTable, estadoVigencia, type EstadoVig } from "@/components/platform/contratos/ContratosTable";
import { UnidadesNegocioModal } from "@/components/platform/contratos/UnidadesNegocioModal";
import { Modal } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import type { Contrato } from "@/lib/platform/tipos";

export default function ContratosPage() {
  const { puedeEditar } = getPermisos(typeof window !== "undefined" ? Api.currentUser() : null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [contratosList, setContratosList] = useState<Contrato[]>([]);
  const [search, setSearch] = useState("");
  const [estadoFilter, setEstadoFilter] = useState<"Todos" | EstadoVig>("Todos");
  const [faenaFilter, setFaenaFilter] = useState("Todas");
  const [unidadFilter, setUnidadFilter] = useState("Todas");
  const [unidades, setUnidades] = useState<string[]>([]);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [isUnidadesOpen, setIsUnidadesOpen] = useState(false);
  const [userRole, setUserRole] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"table" | "grid">("table");
  const [deleteTarget, setDeleteTarget] = useState<Contrato | null>(null);
  const [editTarget, setEditTarget] = useState<Contrato | null>(null);
  const [deleting, setDeleting] = useState(false);

  const fetchUnidades = () => {
    Api.contratos.unidadesNegocio()
      .then((r) => setUnidades((r.items || []).map((u) => u.nombre)))
      .catch(() => setUnidades([]));
  };

  const fetchContratos = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await Api.contratos.listar({ page_size: 50 });
      setContratosList(res.items || []);
    } catch (err) {
      console.error("Error al cargar contratos:", err);
      setError(Api.mensajeError(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setUserRole(Api.currentUser()?.role ?? null);
    fetchContratos();
    fetchUnidades();
  }, []);

  const handleDelete = (id: string, nombre: string) => {
    const target = contratosList.find((c) => c.id === id);
    if (target) setDeleteTarget(target);
  };

  const confirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await Api.contratos.eliminar(deleteTarget.id);
      setDeleteTarget(null);
      fetchContratos();
    } catch (e) {
      alert(Api.mensajeError(e));
    } finally {
      setDeleting(false);
    }
  };

  const filtered = contratosList.filter((c) => {
    if (search) {
      const term = search.toLowerCase();
      const match =
        c.nombre?.toLowerCase().includes(term) ||
        c.codigo?.toLowerCase().includes(term) ||
        c.faena?.nombre?.toLowerCase().includes(term) ||
        c.unidad_negocio?.toLowerCase().includes(term);
      if (!match) return false;
    }
    if (estadoFilter !== "Todos" && estadoVigencia(c) !== estadoFilter) return false;
    if (faenaFilter !== "Todas" && c.faena?.nombre !== faenaFilter) return false;
    if (unidadFilter !== "Todas" && (c.unidad_negocio || "Sin unidad") !== unidadFilter) return false;
    return true;
  });

  /** Listado agrupado por unidad de negocio (Punto 3 del feedback 17-10). */
  const grupos = Array.from(
    filtered.reduce((m, c) => {
      const k = c.unidad_negocio || "Sin unidad";
      const arr = m.get(k) || [];
      arr.push(c);
      m.set(k, arr);
      return m;
    }, new Map<string, Contrato[]>())
  ).sort((a, b) => a[0].localeCompare(b[0], "es"));

  const total = contratosList.length;
  const vig = contratosList.map((c) => estadoVigencia(c));
  const activos = vig.filter((v) => v === "Vigente").length;
  const porVencer = vig.filter((v) => v === "Por vencer").length;
  const vencidos = vig.filter((v) => v === "Vencido").length;

  const faenasDistintas = Array.from(new Set(contratosList.map((c) => c.faena?.nombre).filter(Boolean)));

  const kpis = [
    { titulo: "Total contratos", valor: total, icono: <PlatformIcon name="clipboard" className="w-5 h-5 text-slate-600" />, fondo: "bg-slate-100/80", sub: "de todos los contratos" },
    { titulo: "Contratos activos", valor: activos, icono: <PlatformIcon name="checkCircle" className="w-5 h-5 text-emerald-600" />, fondo: "bg-emerald-500/15", sub: `${total ? Math.round((activos / total) * 100) : 0}% del total`, subClase: "text-emerald-600" },
    { titulo: "Por vencer (próx. 90 días)", valor: porVencer, icono: <PlatformIcon name="hourglass" className="w-5 h-5 text-amber-600" />, fondo: "bg-amber-500/15", sub: `${total ? Math.round((porVencer / total) * 100) : 0}% del total`, subClase: "text-amber-600" },
    { titulo: "Vencidos", valor: vencidos, icono: <PlatformIcon name="xcircle" className="w-5 h-5 text-red-600" />, fondo: "bg-red-500/15", sub: `${total ? Math.round((vencidos / total) * 100) : 0}% del total`, subClase: "text-red-600" },
  ];

  return (
    <div className="p-6 max-w-[1400px] mx-auto pb-20">
      {/* Encabezado de la vista */}
      <div className="view-head" style={{ justifyContent: "flex-end" }}>
        <div className="view-head-actions">
          <div className="flex bg-slate-100 p-1 rounded-[10px] mr-1">
            <button
              onClick={() => setViewMode("table")}
              aria-pressed={viewMode === "table"}
              className={`px-3 py-1.5 rounded-lg text-[0.8rem] font-bold transition-all ${viewMode === "table" ? "bg-white text-slate-800 shadow-sm" : "text-slate-500 hover:text-slate-700"}`}
            >
              Tabla
            </button>
            <button
              onClick={() => setViewMode("grid")}
              aria-pressed={viewMode === "grid"}
              className={`px-3 py-1.5 rounded-lg text-[0.8rem] font-bold transition-all ${viewMode === "grid" ? "bg-white text-slate-800 shadow-sm" : "text-slate-500 hover:text-slate-700"}`}
            >
              Tarjetas
            </button>
          </div>
          {userRole !== "adc" && userRole !== "rrhh" && (
            <button
              type="button"
              className="btn-outline inline-flex items-center justify-center gap-2"
              onClick={() => setIsUnidadesOpen(true)}
            >
              <PlatformIcon name="building" className="w-4 h-4" /> Unidades de negocio
            </button>
          )}
          <button
            type="button"
            className="btn-outline inline-flex items-center justify-center gap-2"
            onClick={() => {
              if (!filtered.length) {
                toast.error("No hay contratos para exportar con los filtros actuales.");
                return;
              }
              const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
              const cabecera = "Código,Nombre,Mandante,Faena,Unidad de negocio,Inicio,Término,Estado,Vigencia,Cumplimiento %\n";
              const filas = filtered
                .map((c) =>
                  [
                    c.codigo || `CT-${c.id.slice(0, 8).toUpperCase()}`,
                    c.nombre,
                    c.mandante || c.faena?.mandante || "",
                    c.faena?.nombre || "",
                    c.unidad_negocio || "Sin unidad",
                    c.fecha_inicio || "",
                    c.fecha_termino || "Indefinido",
                    c.estado,
                    estadoVigencia(c),
                    c.stats?.cumplimiento_pct ?? 0,
                  ]
                    .map(esc)
                    .join(",")
                )
                .join("\n");
              const blob = new Blob([new Uint8Array([0xef, 0xbb, 0xbf]), cabecera + filas], {
                type: "text/csv;charset=utf-8;",
              });
              const url = URL.createObjectURL(blob);
              const a = document.createElement("a");
              a.href = url;
              a.download = `ACREDITTIA_Contratos_${new Date().toISOString().slice(0, 10)}.csv`;
              document.body.appendChild(a);
              a.click();
              document.body.removeChild(a);
              setTimeout(() => URL.revokeObjectURL(url), 5000);
              toast.success(`Exportados ${filtered.length} contrato(s) a CSV.`);
            }}
          >
            <span aria-hidden="true">↓</span> Exportar
          </button>
          {puedeEditar && (
            <button className="btn-primary inline-flex items-center justify-center gap-2" onClick={() => setIsModalOpen(true)}>
              <span aria-hidden="true">+</span> Nuevo contrato
            </button>
          )}
        </div>
      </div>

      {/* KPIs */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5 mb-8">
        {kpis.map((k) => (
          <div key={k.titulo} className="bg-white border border-slate-200 rounded-[14px] px-5 py-[18px] flex gap-4 shadow-sm items-center">
            <div className={`w-[46px] h-[46px] rounded-[12px] flex items-center justify-center text-[1.3rem] flex-shrink-0 ${k.fondo}`} aria-hidden="true">
              {k.icono}
            </div>
            <div className="min-w-0">
              <div className="text-[0.75rem] text-slate-500 font-medium mb-0.5">{k.titulo}</div>
              <div className="text-[1.7rem] font-black text-[#0F172A] leading-none mb-1">{k.valor}</div>
              <div className={`text-[0.7rem] font-medium ${k.subClase ?? "text-slate-400"}`}>{k.sub}</div>
            </div>
          </div>
        ))}
      </div>

      {/* Filtros */}
      <div className="view-filters">
        <input
          type="text"
          className="view-search"
          placeholder="Buscar contrato, faena o estado..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          className="view-select"
          value={estadoFilter}
          onChange={(e) => setEstadoFilter(e.target.value as "Todos" | EstadoVig)}
        >
          <option value="Todos">Estado: Todos</option>
          <option value="Vigente">Vigente</option>
          <option value="Por iniciar">Por iniciar</option>
          <option value="Por vencer">Por vencer</option>
          <option value="Vencido">Vencido</option>
        </select>
        <select className="view-select" value={faenaFilter} onChange={(e) => setFaenaFilter(e.target.value)}>
          <option value="Todas">Faena: Todas</option>
          {faenasDistintas.map((f) => (
            <option key={f} value={f}>{f}</option>
          ))}
        </select>
        <select className="view-select" value={unidadFilter} onChange={(e) => setUnidadFilter(e.target.value)} aria-label="Unidad de negocio">
          <option value="Todas">Unidad: Todas</option>
          {unidades.map((u) => (
            <option key={u} value={u}>{u}</option>
          ))}
          {filtered.some((c) => !c.unidad_negocio) && (
            <option value="Sin unidad">Sin unidad</option>
          )}
        </select>
      </div>

      {error && (
        <div role="alert" className="mb-4 flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">
          <PlatformIcon name="alert" className="pi text-red-600 mt-0.5" />
          <div className="text-[0.85rem]">
            <b className="block">No se pudieron cargar los contratos.</b>
            <span>{error}</span>
          </div>
          <button onClick={fetchContratos} className="ml-auto rounded-lg border border-red-300 px-3 py-1 text-[0.8rem] font-semibold hover:bg-red-100">
            Reintentar
          </button>
        </div>
      )}

      {/* Listado agrupado por unidad de negocio */}
      <div className="mb-3 text-[0.78rem] font-medium text-slate-500">
        {filtered.length} contrato{filtered.length === 1 ? "" : "s"} en {grupos.length} unidad{grupos.length === 1 ? "" : "es"} de negocio
      </div>
      {grupos.map(([unidad, lista]) => (
        <section key={unidad} className="mb-7">
          <div className="flex items-center gap-2.5 mb-2.5">
            <h2 className="m-0 text-[0.92rem] font-bold text-[#1E293B]">{unidad}</h2>
            <span className="rounded-full bg-indigo-50 text-indigo-700 px-2 py-[2px] text-[0.7rem] font-bold">
              {lista.length} contrato{lista.length === 1 ? "" : "s"}
            </span>
          </div>
          <ContratosTable
            contratos={lista}
            loading={loading}
            total={filtered.length}
            onDelete={handleDelete}
            onEdit={(c) => setEditTarget(c)}
            viewMode={viewMode}
            pie={false}
          />
        </section>
      ))}
      {!loading && filtered.length === 0 && (
        <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-10 text-center text-slate-500 text-[0.85rem]">
          No se encontraron contratos con los filtros actuales.
        </div>
      )}

      <NuevaModalContrato abierto={isModalOpen} onCerrar={() => setIsModalOpen(false)} onCreado={fetchContratos} />

      <EditarContratoModal
        abierto={!!editTarget}
        onCerrar={() => setEditTarget(null)}
        contrato={editTarget}
        onGuardado={() => {
          setEditTarget(null);
          fetchContratos();
        }}
      />

      <UnidadesNegocioModal
        abierto={isUnidadesOpen}
        onCerrar={() => setIsUnidadesOpen(false)}
        soloLectura={userRole !== null && userRole !== "company" && userRole !== "admin"}
        onCambio={() => {
          fetchUnidades();
          fetchContratos();
        }}
      />

      {/* Modal de eliminación (C3) */}
      <Modal
        abierto={!!deleteTarget}
        titulo={
          <span className="flex items-center gap-2.5 text-red-600">
            <span className="w-9 h-9 bg-red-100 rounded-[10px] grid place-items-center text-red-600" aria-hidden="true">
              <PlatformIcon name="trash" className="w-5 h-5" />
            </span>
            Eliminar contrato
          </span>
        }
        onCerrar={() => setDeleteTarget(null)}
        ancho="max-w-[480px]"
      >
        {deleteTarget && (
          <div>
            <div className="text-[0.85rem] text-slate-500">
              ¿Estás seguro de que deseas eliminar el contrato{" "}
              <strong className="text-[#1E293B]">{deleteTarget.nombre}</strong>?
            </div>

            {(() => {
              const perCt = deleteTarget.stats?.personal?.total || 0;
              const eqCt = deleteTarget.stats?.equipos?.total || 0;
              if (!perCt && !eqCt) {
                return <div className="text-[0.82rem] text-slate-500 my-3.5">Este contrato no tiene personal ni equipos asociados.</div>;
              }
              return (
                <div className="bg-amber-50 border border-amber-300 rounded-[10px] p-3 my-3.5 text-[0.8rem] text-amber-800 leading-relaxed">
                  <strong className="inline-flex items-center gap-1.5">
                    <PlatformIcon name="alert" className="w-4 h-4 text-amber-600" /> Este contrato tiene datos asociados:
                  </strong>
                  {perCt > 0 && <div>• {perCt} trabajador(es) en el roster</div>}
                  {eqCt > 0 && <div>• {eqCt} equipo(s)/vehículo(s) en el roster</div>}
                  <div>Al eliminar el contrato se eliminarán también estos registros.</div>
                </div>
              );
            })()}

            <div className="flex gap-3 mt-4">
              <button
                className="flex-1 rounded-[10px] border border-slate-200 bg-white py-2.5 text-[0.88rem] font-semibold text-slate-700 hover:bg-slate-50"
                onClick={() => setDeleteTarget(null)}
              >
                Cancelar
              </button>
              <button
                className="flex-1 rounded-[10px] bg-red-600 py-2.5 text-[0.88rem] font-bold text-white hover:bg-red-700 disabled:opacity-50"
                onClick={confirmDelete}
                disabled={deleting}
              >
                {deleting ? "Eliminando..." : "Sí, eliminar contrato"}
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
