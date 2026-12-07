"use client";

import React, { useEffect, useState, useMemo } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type { PlantillaRequisito, Faena } from "@/lib/platform/tipos";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import { CrearPlantillaModal } from "@/components/platform/CrearPlantillaModal";

function escaparCsv(v: string | number | null | undefined): string {
  const s = String(v ?? "");
  if (/[",\n\r;]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

export default function PlantillasPage() {
  const { puedeEditar } = getPermisos(typeof window !== "undefined" ? Api.currentUser() : null);
  const [confirmEliminarId, setConfirmEliminarId] = useState<string | null>(null);
  const router = useRouter();
  const [tabActiva, setTabActiva] = useState<"planillas" | "catalogo">("planillas");
  const [loading, setLoading] = useState(true);
  const [planillasList, setPlanillasList] = useState<any[]>([]);
  const [catalogoList, setCatalogoList] = useState<(PlantillaRequisito & { template_id?: string })[]>([]);
  const [faenasList, setFaenasList] = useState<Faena[]>([]);
  const [busqueda, setBusqueda] = useState("");
  const [filtroAmbito, setFiltroAmbito] = useState("todos");

  // Modal Crear Plantilla (Tarea 5.2)
  const [modalCrearPlantilla, setModalCrearPlantilla] = useState(false);

  // Modal Crear Contrato desde Planilla
  const [modalCrear, setModalCrear] = useState<any | null>(null);
  const [formNombre, setFormNombre] = useState("");
  const [formCodigo, setFormCodigo] = useState("");
  const [formFaenaId, setFormFaenaId] = useState("");
  const [formMandante, setFormMandante] = useState("");
  const [formUnidad, setFormUnidad] = useState("");
  const [formFechaInicio, setFormFechaInicio] = useState("");
  const [formFechaTermino, setFormFechaTermino] = useState("");
  const [guardandoContrato, setGuardandoContrato] = useState(false);

  // Modal Ver Resumen de Requisitos
  const [modalDetalle, setModalDetalle] = useState<any | null>(null);
  const [resumenDetalle, setResumenDetalle] = useState<any | null>(null);
  const [loadingResumen, setLoadingResumen] = useState(false);

  async function cargarDatos() {
    setLoading(true);
    try {
      const [resPlanillas, resCatalogo, resFaenas] = await Promise.all([
        Api.contratos.plantillasDisponibles().catch(() => ({ items: [] })),
        Api.requisitos.plantillas({ page_size: 100 }).catch(() => ({ items: [] })),
        Api.faenas.listar({ page_size: 100 }).catch(() => ({ items: [] })),
      ]);
      setPlanillasList(resPlanillas.items || []);
      setCatalogoList((resCatalogo.items || []) as any[]);
      setFaenasList(resFaenas.items || []);
    } catch (err: any) {
      toast.error(err?.message || "Error al cargar plantillas");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    cargarDatos();
  }, []);

  const abrirModalCrearDesdePlanilla = (p: any) => {
    setModalCrear(p);
    setFormNombre(p.es_plantilla_custom ? `${p.nombre} — Nuevo contrato` : `${p.nombre} (Copia)`);
    setFormCodigo("");
    setFormFaenaId(p.faena_id || (faenasList[0]?.id ? String(faenasList[0].id) : ""));
    setFormMandante(p.mandante && p.mandante !== "Sin mandante" ? p.mandante : "");
    setFormUnidad(p.unidad_negocio || "");
    setFormFechaInicio("");
    setFormFechaTermino("");
  };

  const abrirModalDetalle = async (p: any) => {
    setModalDetalle(p);
    setLoadingResumen(true);
    try {
      const res = await Api.contratos.plantillaResumen(p.id);
      setResumenDetalle(res);
    } catch (err: any) {
      toast.error(err?.message || "Error al obtener requisitos de la plantilla");
    } finally {
      setLoadingResumen(false);
    }
  };

  const handleEliminarPlantilla = async (p: any) => {
    if (confirmEliminarId !== p.id) {
      setConfirmEliminarId(p.id);
      return;
    }
    setConfirmEliminarId(null);
    try {
      await Api.contratos.eliminarPlantilla(p.id);
      toast.success(`Plantilla «${p.nombre}» eliminada`);
      cargarDatos();
    } catch (err) {
      toast.error(Api.mensajeError(err));
    }
  };

  const handleCrearContrato = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!modalCrear || !formNombre.trim() || !formFaenaId) return;

    setGuardandoContrato(true);
    try {
      const nuevo = await Api.contratos.crear({
        nombre: formNombre.trim(),
        codigo: formCodigo.trim() || null,
        faena_id: formFaenaId,
        mandante: formMandante.trim() || null,
        unidad_negocio: formUnidad.trim() || null,
        fecha_inicio: formFechaInicio || null,
        fecha_termino: formFechaTermino || null,
        plantilla_contrato_id: modalCrear.id,
      });

      toast.success(`Contrato «${nuevo.nombre}» creado con los requisitos de la plantilla.`);
      setModalCrear(null);
      setTimeout(() => {
        router.push(`/contratos/${nuevo.id}`);
      }, 600);
    } catch (err: any) {
      toast.error(err?.message || "Error al crear contrato desde plantilla");
    } finally {
      setGuardandoContrato(false);
    }
  };

  const handleExportarCsv = () => {
    const cabeceras =
      tabActiva === "planillas"
        ? ["Nombre", "Origen", "Faena", "Mandante", "Total Requisitos", "Estado"]
        : ["Título", "Código", "Ámbito", "Tipo", "Obligatorio", "Vigencia (meses)"];
    const filas =
      tabActiva === "planillas"
        ? planillasFiltradas.map((p) => [
            p.nombre,
            p.es_plantilla_custom ? "Plantilla personalizada" : "Contrato reutilizable",
            p.faena_nombre || "",
            p.mandante || "",
            p.total_requisitos || 0,
            p.estado || "",
          ])
        : catalogoFiltrado.map((c) => [
            c.titulo,
            c.codigo || "",
            c.ambito || "",
            c.tipo || "",
            c.obligatorio ? "Sí" : "No",
            c.vigencia_meses ?? "Permanente",
          ]);
    const csv = "\uFEFF" + [cabeceras, ...filas].map((r) => r.map(escaparCsv).join(",")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `plantillas_${tabActiva}_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast.success("Exportación CSV generada");
  };

  const planillasFiltradas = useMemo(() => {
    return planillasList.filter((p) => {
      if (!busqueda.trim()) return true;
      const b = busqueda.toLowerCase().trim();
      return (
        p.nombre?.toLowerCase().includes(b) ||
        p.descripcion?.toLowerCase().includes(b) ||
        p.codigo?.toLowerCase().includes(b) ||
        p.faena_nombre?.toLowerCase().includes(b) ||
        p.mandante?.toLowerCase().includes(b)
      );
    });
  }, [planillasList, busqueda]);

  const catalogoFiltrado = useMemo(() => {
    return catalogoList.filter((c) => {
      const cumpleAmbito = filtroAmbito === "todos" || c.ambito === filtroAmbito;
      const cumpleBusq =
        !busqueda.trim() || c.titulo.toLowerCase().includes(busqueda.toLowerCase().trim());
      return cumpleAmbito && cumpleBusq;
    });
  }, [catalogoList, filtroAmbito, busqueda]);

  const kpis = useMemo(() => {
    const totalPlantillas = planillasList.length;
    const personalizadas = planillasList.filter((p) => p.es_plantilla_custom).length;
    const totalCatalogo = catalogoList.length;
    const obligatorios = catalogoList.filter((c) => c.obligatorio).length;
    const opcionales = Math.max(0, totalCatalogo - obligatorios);
    return { totalPlantillas, personalizadas, totalCatalogo, obligatorios, opcionales };
  }, [planillasList, catalogoList]);

  return (
    <div className="p-4 md:p-6 max-w-7xl mx-auto space-y-5">
      {/* Cabecera con acciones (prototipo: ↓ Exportar y + Crear plantilla) */}
      <div className="view-head">
        <div>
          <h2>Plantillas de requisitos</h2>
          <p>
            Crea y reutiliza configuraciones documentales para pre-cargar e instanciar contratos de forma instantánea.
          </p>
        </div>
        <div className="view-head-actions">
          <button type="button" onClick={handleExportarCsv} className="btn-outline">
            <PlatformIcon name="download" className="w-3.5 h-3.5" />
            ↓ Exportar
          </button>
          {puedeEditar && (
            <button
              type="button"
              onClick={() => setModalCrearPlantilla(true)}
              className="btn-primary"
            >
              <PlatformIcon name="plus" className="w-3.5 h-3.5" />
              + Crear plantilla
            </button>
          )}
        </div>
      </div>

      {/* 4 KPIs estilo prototipo */}
      <div className="dkpis5" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}>
        <div className="dkpi5">
          <div className="ic5 text-blue-600">
            <PlatformIcon name="ruler" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Plantillas disponibles</div>
            <div className="kn">{loading ? "-" : kpis.totalPlantillas}</div>
            <div className="ks">{kpis.personalizadas} personalizadas</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-indigo-600">
            <PlatformIcon name="file" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Catálogo de requisitos</div>
            <div className="kn">{loading ? "-" : kpis.totalCatalogo}</div>
            <div className="ks">en todos los ámbitos</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-red-600" style={{ background: "rgba(239,68,68,.15)" }}>
            <PlatformIcon name="alert" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Obligatorios</div>
            <div className="kn">{loading ? "-" : kpis.obligatorios}</div>
            <div className="ks bad">
              {kpis.totalCatalogo > 0
                ? `${Math.round((kpis.obligatorios / kpis.totalCatalogo) * 100)}% del catálogo`
                : "0%"}
            </div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-slate-600" style={{ background: "rgba(148,163,184,.15)" }}>
            <PlatformIcon name="clipboard" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Opcionales</div>
            <div className="kn">{loading ? "-" : kpis.opcionales}</div>
            <div className="ks">
              {kpis.totalCatalogo > 0
                ? `${Math.round((kpis.opcionales / kpis.totalCatalogo) * 100)}% del catálogo`
                : "0%"}
            </div>
          </div>
        </div>
      </div>

      {/* Pestañas de Alternancia */}
      <div className="flex border-b border-slate-200">
        <button
          type="button"
          onClick={() => {
            setTabActiva("planillas");
            setBusqueda("");
          }}
          className={`px-5 py-3 text-sm font-semibold border-b-2 flex items-center gap-2 transition-colors ${
            tabActiva === "planillas"
              ? "border-blue-600 text-blue-600 bg-white"
              : "border-transparent text-slate-500 hover:text-slate-700"
          }`}
        >
          <PlatformIcon name="copy" className="w-4 h-4" />
          Plantillas Reutilizables ({planillasList.length})
        </button>
        <button
          type="button"
          onClick={() => {
            setTabActiva("catalogo");
            setBusqueda("");
          }}
          className={`px-5 py-3 text-sm font-semibold border-b-2 flex items-center gap-2 transition-colors ${
            tabActiva === "catalogo"
              ? "border-blue-600 text-blue-600 bg-white"
              : "border-transparent text-slate-500 hover:text-slate-700"
          }`}
        >
          <PlatformIcon name="file" className="w-4 h-4" />
          Catálogo Base de Requisitos ({catalogoList.length})
        </button>
      </div>

      {/* Barra de Filtros */}
      <div className="view-filters">
        <input
          type="text"
          placeholder={
            tabActiva === "planillas"
              ? "Buscar plantilla por nombre, faena o mandante..."
              : "Buscar requisito en el catálogo..."
          }
          value={busqueda}
          onChange={(e) => setBusqueda(e.target.value)}
          className="view-search"
        />
        {tabActiva === "catalogo" && (
          <select
            value={filtroAmbito}
            onChange={(e) => setFiltroAmbito(e.target.value)}
            className="view-select"
          >
            <option value="todos">Ámbito: Todos</option>
            <option value="empresa">Empresa</option>
            <option value="personal">Personal</option>
            <option value="equipo">Equipos</option>
            <option value="emsipor">Licencia Interna</option>
          </select>
        )}
      </div>

      {/* CONTENIDO PESTAÑA 1: PLANTILLAS REUTILIZABLES */}
      {tabActiva === "planillas" && (
        <>
          {loading ? (
            <div className="bg-white border border-slate-200 rounded-xl p-12 text-center text-slate-400 shadow-sm">
              <div className="inline-block animate-spin rounded-full h-8 w-8 border-b-2 border-blue-600 mb-3" />
              <p className="text-sm font-medium">Cargando configuraciones de plantillas...</p>
            </div>
          ) : planillasFiltradas.length === 0 ? (
            <div className="bg-white border border-slate-200 rounded-xl p-12 text-center text-slate-500 shadow-sm space-y-3">
              <div className="w-12 h-12 rounded-xl bg-blue-50 text-blue-600 flex items-center justify-center mx-auto">
                <PlatformIcon name="ruler" className="w-6 h-6" />
              </div>
              <p className="text-base font-semibold">No hay plantillas disponibles.</p>
              <p className="text-xs text-slate-400 max-w-md mx-auto">
                Crea una plantilla seleccionando los requisitos por ámbito (Empresa, Personal y Equipos) para reutilizarla al instanciar nuevos contratos.
              </p>
              <button
                type="button"
                onClick={() => setModalCrearPlantilla(true)}
                className="btn-primary mx-auto"
              >
                <PlatformIcon name="plus" className="w-3.5 h-3.5" />
                + Crear plantilla
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
              {planillasFiltradas.map((p) => {
                const totalReqs = p.total_requisitos || 0;
                const esCustom = Boolean(p.es_plantilla_custom);
                const hasOverrides = p.overrides && Object.keys(p.overrides).length > 0;
                const customCount = p.requisitos_custom_total || 0;

                return (
                  <div
                    key={p.id}
                    className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm hover:shadow-md transition-shadow flex flex-col justify-between"
                  >
                    <div>
                      <div className="flex items-start justify-between gap-3">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <div
                            className={`w-9 h-9 rounded-xl flex items-center justify-center shrink-0 border ${
                              esCustom
                                ? "bg-indigo-50 text-indigo-600 border-indigo-100"
                                : "bg-blue-50 text-blue-600 border-blue-100"
                            }`}
                          >
                            <PlatformIcon name={esCustom ? "ruler" : "copy"} className="w-4 h-4" />
                          </div>
                          <div className="min-w-0">
                            <h3 className="font-bold text-slate-800 text-sm leading-tight truncate">
                              {p.nombre}
                            </h3>
                            <span className="text-[11px] font-mono text-slate-400">
                              {esCustom ? "Plantilla personalizada" : p.codigo || "Sin código"}
                            </span>
                          </div>
                        </div>
                        <span
                          className={`chip shrink-0 ${esCustom ? "por-iniciar" : "inactivo"}`}
                          style={{ fontSize: "0.65rem" }}
                        >
                          {esCustom ? "Plantilla" : p.estado}
                        </span>
                      </div>

                      {p.descripcion && (
                        <p className="mt-2.5 text-xs text-slate-500 line-clamp-2">{p.descripcion}</p>
                      )}

                      <div className="mt-4 pt-3 border-t border-slate-100 space-y-2 text-xs text-slate-600">
                        <div className="flex justify-between gap-2">
                          <span className="text-slate-400 font-medium">Faena:</span>
                          <span className="font-semibold text-slate-700 text-right">{p.faena_nombre}</span>
                        </div>
                        <div className="flex justify-between gap-2">
                          <span className="text-slate-400 font-medium">Mandante:</span>
                          <span className="font-semibold text-slate-700 text-right">{p.mandante}</span>
                        </div>
                        {p.unidad_negocio && (
                          <div className="flex justify-between gap-2">
                            <span className="text-slate-400 font-medium">Unidad:</span>
                            <span className="font-semibold text-blue-700 text-right">{p.unidad_negocio}</span>
                          </div>
                        )}
                      </div>

                      {/* Badges de requisitos */}
                      <div className="mt-4 pt-3 border-t border-slate-100 flex flex-wrap gap-1.5">
                        <span className="px-2 py-0.5 rounded text-[11px] font-bold bg-slate-100 text-slate-700">
                          {totalReqs} requisitos
                        </span>
                        {typeof p.obligatorios_count === "number" && (
                          <span className="px-2 py-0.5 rounded text-[11px] font-bold bg-red-50 text-red-700 border border-red-200">
                            {p.obligatorios_count} obligatorios
                          </span>
                        )}
                        {!esCustom && hasOverrides && (
                          <span className="px-2 py-0.5 rounded text-[11px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200">
                            Overrides activos
                          </span>
                        )}
                        {customCount > 0 && (
                          <span className="px-2 py-0.5 rounded text-[11px] font-bold bg-amber-50 text-amber-700 border border-amber-200">
                            {customCount} custom
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Botones de Acción */}
                    <div className="mt-5 pt-4 border-t border-slate-100 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => abrirModalDetalle(p)}
                        className="px-3 py-2 border border-slate-200 hover:bg-slate-50 text-slate-600 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition-colors"
                        title="Ver detalle de requisitos"
                      >
                        <PlatformIcon name="eye" className="w-3.5 h-3.5" />
                        Ver
                      </button>
                      {puedeEditar && (
                        <button
                          type="button"
                          onClick={() => abrirModalCrearDesdePlanilla(p)}
                          className="flex-1 px-3 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 shadow-sm transition-colors"
                        >
                          <PlatformIcon name="plus" className="w-3.5 h-3.5" />
                          Usar en contrato
                        </button>
                      )}
                      {puedeEditar && esCustom && (
                        <button
                          type="button"
                          onClick={() => handleEliminarPlantilla(p)}
                          className={`p-2 border rounded-xl transition-colors text-xs font-semibold ${
                            confirmEliminarId === p.id
                              ? "border-red-500 bg-red-600 text-white px-2.5"
                              : "border-slate-200 hover:bg-red-50 hover:border-red-200 text-slate-400 hover:text-red-600"
                          }`}
                          title={confirmEliminarId === p.id ? "Confirmar eliminación" : "Eliminar plantilla"}
                          aria-label={`Eliminar plantilla ${p.nombre}`}
                        >
                          {confirmEliminarId === p.id ? "Confirmar" : <PlatformIcon name="trash" className="w-3.5 h-3.5" />}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {/* CONTENIDO PESTAÑA 2: CATÁLOGO BASE DE REQUISITOS */}
      {tabActiva === "catalogo" && (
        <div className="vtable-wrap">
          <div className="overflow-x-auto">
            <table className="vtable">
              <thead>
                <tr>
                  <th>Título del Requisito</th>
                  <th>Ámbito</th>
                  <th>Tipo</th>
                  <th className="text-center">Carácter</th>
                  <th className="text-center">Vigencia Estándar</th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr>
                    <td colSpan={5} className="p-8 text-center text-slate-400">
                      Cargando catálogo base...
                    </td>
                  </tr>
                ) : catalogoFiltrado.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="p-8 text-center text-slate-400">
                      No se encontraron requisitos en el catálogo base.
                    </td>
                  </tr>
                ) : (
                  catalogoFiltrado.map((p) => (
                    <tr key={p.template_id || p.id}>
                      <td className="font-semibold text-slate-800">{p.titulo}</td>
                      <td>
                        <span className="chip inactivo capitalize">{p.ambito || "General"}</span>
                      </td>
                      <td className="text-slate-600 capitalize">{p.tipo || "Documento"}</td>
                      <td className="text-center">
                        <span className={`chip ${p.obligatorio ? "vencido" : "inactivo"}`}>
                          {p.obligatorio ? "Obligatorio" : "Opcional"}
                        </span>
                      </td>
                      <td className="text-center text-slate-500">
                        {p.vigencia_meses ? `${p.vigencia_meses} meses` : "Permanente / Faena"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          <div className="tfoot">
            <span>
              Mostrando {catalogoFiltrado.length} de {catalogoList.length} requisitos del catálogo
            </span>
          </div>
        </div>
      )}

      {/* MODAL CREAR PLANTILLA (Tarea 5.2) */}
      <CrearPlantillaModal
        abierto={modalCrearPlantilla}
        onCerrar={() => setModalCrearPlantilla(false)}
        faenas={faenasList}
        onCreada={() => {
          setModalCrearPlantilla(false);
          setTabActiva("planillas");
          cargarDatos();
        }}
      />

      {/* MODAL CREAR CONTRATO DESDE PLANILLA */}
      {modalCrear && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/50 backdrop-blur-sm">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-lg overflow-hidden max-h-[90vh] flex flex-col">
            <div className="p-6 border-b border-slate-100 flex justify-between items-center bg-slate-50">
              <div>
                <h3 className="text-lg font-bold text-slate-800">Crear Contrato desde Plantilla</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Plantilla origen: <strong className="text-slate-700">{modalCrear.nombre}</strong>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setModalCrear(null)}
                aria-label="Cerrar modal"
                className="text-slate-400 hover:text-slate-600 p-1 rounded-md"
              >
                <PlatformIcon name="x" className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleCrearContrato} className="p-6 space-y-4 overflow-y-auto flex-1">
              <div className="p-3.5 bg-blue-50 border border-blue-200 rounded-xl text-xs text-blue-900 leading-relaxed">
                Este nuevo contrato heredará automáticamente todos los requisitos configurados en la plantilla seleccionada e instanciará los documentos de empresa correspondientes.
              </div>

              <div>
                <label className="block text-sm font-semibold text-slate-700 mb-1">
                  Nombre del nuevo contrato *
                </label>
                <input
                  type="text"
                  required
                  value={formNombre}
                  onChange={(e) => setFormNombre(e.target.value)}
                  placeholder="Ej. Servicio Transporte Faena Pelambres 2026"
                  className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-semibold text-slate-700 mb-1">
                    Código del contrato
                  </label>
                  <input
                    type="text"
                    value={formCodigo}
                    onChange={(e) => setFormCodigo(e.target.value)}
                    placeholder="Ej. CT-2026-004"
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                  />
                </div>
                <div>
                  <label className="block text-sm font-semibold text-slate-700 mb-1">
                    Faena de destino *
                  </label>
                  <select
                    required
                    value={formFaenaId}
                    onChange={(e) => setFormFaenaId(e.target.value)}
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                  >
                    {faenasList.map((f) => (
                      <option key={f.id} value={String(f.id)}>
                        {f.nombre}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-semibold text-slate-700 mb-1">Mandante</label>
                  <input
                    type="text"
                    value={formMandante}
                    onChange={(e) => setFormMandante(e.target.value)}
                    placeholder="Ej. AMSA, Lundin Mining"
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                  />
                </div>
                <div>
                  <label className="block text-sm font-semibold text-slate-700 mb-1">
                    Unidad de Negocio
                  </label>
                  <input
                    type="text"
                    value={formUnidad}
                    onChange={(e) => setFormUnidad(e.target.value)}
                    placeholder="Ej. Transporte de Personal"
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-semibold text-slate-700 mb-1">
                    Fecha de Inicio
                  </label>
                  <input
                    type="date"
                    value={formFechaInicio}
                    onChange={(e) => setFormFechaInicio(e.target.value)}
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                  />
                </div>
                <div>
                  <label className="block text-sm font-semibold text-slate-700 mb-1">
                    Fecha de Término
                  </label>
                  <input
                    type="date"
                    value={formFechaTermino}
                    onChange={(e) => setFormFechaTermino(e.target.value)}
                    className="w-full px-3.5 py-2.5 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white"
                  />
                </div>
              </div>

              <div className="pt-4 flex gap-3 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setModalCrear(null)}
                  className="flex-1 px-4 py-2.5 border border-slate-200 text-slate-600 font-semibold rounded-xl hover:bg-slate-50 text-sm"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={guardandoContrato || !formNombre.trim() || !formFaenaId}
                  className="flex-1 px-4 py-2.5 bg-blue-600 hover:bg-blue-700 text-white font-semibold rounded-xl disabled:opacity-50 text-sm"
                >
                  {guardandoContrato ? "Instanciando contrato..." : "Crear e Instanciar Contrato"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* MODAL VER DETALLE DE REQUISITOS DE PLANILLA */}
      {modalDetalle && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/50 backdrop-blur-sm">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-2xl overflow-hidden max-h-[85vh] flex flex-col">
            <div className="p-6 border-b border-slate-100 flex justify-between items-center bg-slate-50">
              <div>
                <h3 className="text-lg font-bold text-slate-800">
                  Requisitos de la Plantilla: {modalDetalle.nombre}
                </h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Desglose de documentación aplicable por cada ámbito.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setModalDetalle(null)}
                aria-label="Cerrar detalle"
                className="text-slate-400 hover:text-slate-600 p-1 rounded-md"
              >
                <PlatformIcon name="x" className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-6 overflow-y-auto flex-1">
              {loadingResumen ? (
                <div className="py-12 text-center text-slate-400">
                  <div className="inline-block animate-spin rounded-full h-7 w-7 border-b-2 border-blue-600 mb-2" />
                  <p className="text-sm">Consultando requisitos de la plantilla...</p>
                </div>
              ) : resumenDetalle ? (
                <div className="space-y-5">
                  {Object.entries(resumenDetalle.requisitos_por_ambito || {}).map(
                    ([ambito, reqs]: [string, any]) => (
                      <div key={ambito}>
                        <h4 className="text-xs font-bold uppercase tracking-wider text-slate-500 mb-2 flex items-center justify-between">
                          <span>Ámbito: {ambito}</span>
                          <span className="text-[11px] font-normal text-slate-400">
                            {reqs.length} requisitos
                          </span>
                        </h4>
                        {reqs.length === 0 ? (
                          <p className="text-xs text-slate-400 italic">
                            Sin requisitos registrados en este ámbito.
                          </p>
                        ) : (
                          <ul className="divide-y divide-slate-100 border border-slate-200 rounded-xl overflow-hidden bg-white">
                            {reqs.map((r: any, idx: number) => (
                              <li key={idx} className="p-3 flex items-center justify-between text-xs">
                                <span className="font-semibold text-slate-800">{r.titulo}</span>
                                <div className="flex items-center gap-2">
                                  <span className="chip inactivo" style={{ fontSize: "0.65rem" }}>
                                    {r.origen}
                                  </span>
                                  <span
                                    className={`chip ${r.obligatorio ? "vencido" : "inactivo"}`}
                                    style={{ fontSize: "0.65rem" }}
                                  >
                                    {r.obligatorio ? "Obligatorio" : "Opcional"}
                                  </span>
                                </div>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )
                  )}
                </div>
              ) : (
                <p className="text-xs text-slate-400">No se encontraron detalles de la plantilla.</p>
              )}
            </div>

            <div className="p-4 border-t border-slate-100 bg-slate-50 flex justify-between items-center">
              <span className="text-xs text-slate-500">
                Total de requisitos: <strong>{resumenDetalle?.total || 0}</strong>
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setModalDetalle(null)}
                  className="btn-outline"
                >
                  Cerrar
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const p = modalDetalle;
                    setModalDetalle(null);
                    abrirModalCrearDesdePlanilla(p);
                  }}
                  className="btn-primary"
                >
                  Crear contrato desde esta plantilla
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
