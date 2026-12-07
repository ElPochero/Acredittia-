"use client";

import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { abrirDescarga, api, currentUser, mensajeError } from "@/lib/platform/api";
import { Modal, Paginador, Stepper } from "@/components/shared/ui";
import type { RequisitoFila, Ambito, TipoRequisito, EstadoCalc, DownloadUrl } from "@/lib/platform/tipos";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

type RequisitoFilaExt = RequisitoFila & {
  codigo?: string | null;
  aplica_a?: string | null;
  proximo_vencimiento?: string | null;
  vencimiento?: string | null;
};

function escaparCsv(v: string | number | null | undefined): string {
  const s = String(v ?? "");
  if (/[",\n\r;]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

function formatoFechaCL(iso?: string | null): string {
  if (!iso) return "—";
  const [y, m, d] = iso.slice(0, 10).split("-");
  if (!y || !m || !d) return iso;
  return `${d}-${m}-${y}`;
}

function diasHasta(iso?: string | null): number | null {
  if (!iso) return null;
  const target = new Date(`${iso.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(target.getTime())) return null;
  const hoy = new Date();
  hoy.setHours(0, 0, 0, 0);
  return Math.round((target.getTime() - hoy.getTime()) / 86_400_000);
}

export default function RequisitosPage() {
  const [esAdmin, setEsAdmin] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setEsAdmin(currentUser()?.role === "admin");
  }, []);
  const [requisitosList, setRequisitosList] = useState<RequisitoFilaExt[]>([]);
  const [kpis, setKpis] = useState<{
    total: number;
    activos: number;
    por_vencer_30d: number;
    vencidos: number;
    inactivos?: number;
  } | null>(null);

  // Filtros
  const [search, setSearch] = useState("");
  const [tipoFilter, setTipoFilter] = useState("todos");
  const [ambitoFilter, setAmbitoFilter] = useState("todos");
  const [estadoFilter, setEstadoFilter] = useState("todos");
  const [sortFilter, setSortFilter] = useState("ambito");
  const [pageSize, setPageSize] = useState(10);
  const [currentPage, setCurrentPage] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [totalPages, setTotalPages] = useState(1);

  // Modal de Detalle / Nuevo / Editar Requisito
  const [selectedReq, setSelectedReq] = useState<RequisitoFilaExt | null>(null);
  const [showNuevoModal, setShowNuevoModal] = useState(false);
  const [nuevoTitulo, setNuevoTitulo] = useState("");
  const [nuevoTipo, setNuevoTipo] = useState<TipoRequisito>("legal");
  const [nuevoAmbito, setNuevoAmbito] = useState<Ambito>("personal");
  const [nuevoObligatorio, setNuevoObligatorio] = useState(true);
  const [nuevoArchivoEjemplo, setNuevoArchivoEjemplo] = useState<File | null>(null);
  const [nuevoCodigo, setNuevoCodigo] = useState("");
  const [nuevoVigencia, setNuevoVigencia] = useState(0);
  const [nuevoPlataforma, setNuevoPlataforma] = useState("");
  const [nuevoAplicaA, setNuevoAplicaA] = useState("");

  // Edición
  const [editingReq, setEditingReq] = useState<RequisitoFilaExt | null>(null);
  const [editTitulo, setEditTitulo] = useState("");
  const [editTipo, setEditTipo] = useState<TipoRequisito>("legal");
  const [editAmbito, setEditAmbito] = useState<Ambito>("personal");
  const [editObligatorio, setEditObligatorio] = useState(true);
  const [editArchivoEjemplo, setEditArchivoEjemplo] = useState<File | null>(null);
  const [editArchivoEjemploRuta, setEditArchivoEjemploRuta] = useState<string | null>(null);
  const [editCodigo, setEditCodigo] = useState("");
  const [editVigencia, setEditVigencia] = useState(0);
  const [editPlataforma, setEditPlataforma] = useState("");
  const [editAplicaA, setEditAplicaA] = useState("");

  const fetchRequisitos = async () => {
    setLoading(true);
    try {
      const params: any = {
        page_size: pageSize,
        page: currentPage,
      };

      if (search.trim()) params.search = search.trim();
      if (tipoFilter !== "todos") params.tipo = tipoFilter;
      if (ambitoFilter !== "todos") params.ambito = ambitoFilter;
      if (estadoFilter !== "todos") params.estado = estadoFilter;
      if (sortFilter) params.sort = sortFilter;

      const res = await Api.requisitos.listar(params);
      setRequisitosList(res.items || []);
      setTotalCount(res.total || (res.items || []).length);
      setTotalPages(res.total_pages || 1);
      if (res.kpis) {
        setKpis({
          total: Number(res.kpis.total || 0),
          activos: Number(res.kpis.activos || 0),
          por_vencer_30d: Number(res.kpis.por_vencer_30d || 0),
          vencidos: Number(res.kpis.vencidos || 0),
          inactivos:
            res.kpis.inactivos !== undefined
              ? Number(res.kpis.inactivos || 0)
              : undefined,
        });
      }
    } catch (err) {
      console.error("Error al cargar requisitos:", err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchRequisitos();
  }, [search, tipoFilter, ambitoFilter, estadoFilter, sortFilter, pageSize, currentPage]);

  // Cálculos KPI
  const kpiTotal = kpis?.total ?? totalCount ?? 0;
  const kpiActivos = kpis?.activos ?? 0;
  const kpiPorVencer = kpis?.por_vencer_30d ?? 0;
  const kpiVencidos = kpis?.vencidos ?? 0;
  const kpiInactivos =
    kpis?.inactivos ?? Math.max(0, kpiTotal - (kpiActivos + kpiPorVencer + kpiVencidos));

  const pctActivos = kpiTotal > 0 ? Math.round((kpiActivos / kpiTotal) * 100) : 0;
  const pctPorVencer = kpiTotal > 0 ? Math.round((kpiPorVencer / kpiTotal) * 100) : 0;
  const pctVencidos = kpiTotal > 0 ? Math.round((kpiVencidos / kpiTotal) * 100) : 0;
  const pctInactivos = kpiTotal > 0 ? Math.round((kpiInactivos / kpiTotal) * 100) : 0;

  // Mapeo visual de tipos
  const formatearTipoBadge = (tipo: string | null) => {
    const val = (tipo || "legal").toLowerCase();
    switch (val) {
      case "legal":
        return { label: "Legal", cls: "bg-emerald-100 text-emerald-800 border border-emerald-200" };
      case "medico":
        return { label: "Médico", cls: "bg-emerald-100 text-emerald-800 border border-emerald-200" };
      case "capacitacion":
        return { label: "Capacitación", cls: "bg-emerald-100 text-emerald-800 border border-emerald-200" };
      case "certificacion":
        return { label: "Certificación", cls: "bg-emerald-100 text-emerald-800 border border-emerald-200" };
      case "tecnico":
        return { label: "Técnico", cls: "bg-emerald-100 text-emerald-800 border border-emerald-200" };
      case "medioambiental":
        return { label: "Medioambiental", cls: "bg-emerald-100 text-emerald-800 border border-emerald-200" };
      default:
        return { label: tipo || "General", cls: "bg-slate-100 text-slate-700 border border-slate-200" };
    }
  };

  // Mapeo visual de ámbitos
  const formatearAmbitoLabel = (ambito: string) => {
    switch (ambito) {
      case "personal":
        return "Personal";
      case "equipo":
        return "Equipos / Vehículos";
      case "empresa":
        return "Empresa";
      case "emsipor":
        return "Licencia Interna";
      default:
        return ambito;
    }
  };

  // Mapeo visual de Aplicable A
  const formatearAplicableA = (r: RequisitoFilaExt) => {
    if (r.aplica_a) return r.aplica_a;
    if (r.ambito === "personal") return "Todos los cargos";
    if (r.ambito === "equipo") return "Vehículos y Equipos";
    if (r.ambito === "empresa") return "Empresa";
    return "Todos";
  };

  // Mapeo visual de estado
  const formatearEstadoBadge = (estado: EstadoCalc) => {
    switch (estado) {
      case "ok":
        return { label: "Activo", cls: "bg-emerald-100 text-emerald-800 font-bold" };
      case "porvenc":
        return { label: "Por vencer", cls: "bg-amber-100 text-amber-800 font-bold" };
      case "venc":
        return { label: "Vencido", cls: "bg-red-100 text-red-800 font-bold" };
      case "falta":
        return { label: "Inactivo / Pendiente", cls: "bg-amber-50 text-amber-900 border border-amber-200 font-bold" };
      default:
        return { label: "Activo", cls: "bg-emerald-100 text-emerald-800 font-bold" };
    }
  };

  // Código formateado
  const formatearCodigo = (r: RequisitoFilaExt, index: number) => {
    if (r.codigo) return r.codigo;
    const num = String(index + 1).padStart(3, "0");
    return `REQ-${num}`;
  };

  const uploadEjemplo = async (file: File): Promise<string> => {
    // 1. SAS con el cliente (lleva el token de sesión; antes se leía una clave
    //    que no existe en localStorage y la petición salía sin autenticar).
    const sas = await Api.requisitos.subirEjemplo({
      filename: file.name,
      size_bytes: file.size,
      content_type: file.type || undefined,
    });

    // 2. Subida del binario contra la URL firmada (sin Authorization).
    const putRes = await fetch(sas.upload_url, {
      method: "PUT",
      headers: sas.headers,
      body: file,
    });
    if (!putRes.ok) throw new Error("No se pudo subir el archivo de ejemplo");
    return sas.blob_path;
  };

  const handleCrearRequisito = async () => {
    if (!nuevoTitulo.trim()) return;
    try {
      let archivo_ejemplo;
      if (nuevoArchivoEjemplo) {
        archivo_ejemplo = await uploadEjemplo(nuevoArchivoEjemplo);
      }

      if (Api.requisitos.crearPlantilla) {
        await Api.requisitos.crearPlantilla({
          titulo: nuevoTitulo.trim(),
          tipo: nuevoTipo,
          ambito: nuevoAmbito,
          obligatorio: nuevoObligatorio,
          archivo_ejemplo,
          codigo: nuevoCodigo.trim() || undefined,
          vigencia_meses: nuevoVigencia > 0 ? nuevoVigencia : undefined,
          plataforma: nuevoPlataforma.trim() || undefined,
          aplica_a: nuevoAplicaA.trim() || undefined,
        });
      } else {
        await Api.admin.crearPlantilla({
          titulo: nuevoTitulo.trim(),
          tipo: nuevoTipo,
          ambito: nuevoAmbito,
          obligatorio: nuevoObligatorio,
          archivo_ejemplo,
          codigo: nuevoCodigo.trim() || undefined,
          vigencia_meses: nuevoVigencia > 0 ? nuevoVigencia : undefined,
          plataforma: nuevoPlataforma.trim() || undefined,
          aplica_a: nuevoAplicaA.trim() || undefined,
        });
      }
      setShowNuevoModal(false);
      setNuevoTitulo("");
      setNuevoArchivoEjemplo(null);
      setNuevoCodigo("");
      setNuevoVigencia(0);
      setNuevoPlataforma("");
      setNuevoAplicaA("");
      fetchRequisitos();
      toast.success("Requisito creado exitosamente para tu empresa");
    } catch (err: any) {
      toast.error("No se pudo crear el requisito", {
        description: err.message || "Error al crear plantilla de requisito",
      });
    }
  };

  const handleAbrirEditar = (r: RequisitoFilaExt) => {
    setEditingReq(r);
    setEditTitulo(r.titulo);
    setEditTipo((r.tipo as TipoRequisito) || "legal");
    setEditAmbito(r.ambito);
    setEditObligatorio(r.obligatorio);
    setEditArchivoEjemplo(null);
    setEditArchivoEjemploRuta(r.archivo_ejemplo || null);
    setEditCodigo(r.codigo || "");
    setEditVigencia(r.vigencia_meses || 0);
    setEditPlataforma(r.plataforma || "");
    setEditAplicaA(r.aplica_a || "");
  };

  const handleEditarRequisito = async () => {
    if (!editingReq || !editTitulo.trim()) return;
    try {
      let archivo_ejemplo = editArchivoEjemploRuta;
      if (editArchivoEjemplo) {
        archivo_ejemplo = await uploadEjemplo(editArchivoEjemplo);
      }

      if (Api.requisitos.editarPlantilla) {
        await Api.requisitos.editarPlantilla(editingReq.template_id, {
          titulo: editTitulo.trim(),
          tipo: editTipo,
          ambito: editAmbito,
          obligatorio: editObligatorio,
          archivo_ejemplo: archivo_ejemplo || undefined,
          codigo: editCodigo.trim() || undefined,
          vigencia_meses: editVigencia > 0 ? editVigencia : undefined,
          plataforma: editPlataforma.trim() || undefined,
          aplica_a: editAplicaA.trim() || undefined,
        });
      } else {
        await Api.admin.editarPlantilla(editingReq.template_id, {
          titulo: editTitulo.trim(),
          tipo: editTipo,
          ambito: editAmbito,
          obligatorio: editObligatorio,
          archivo_ejemplo: archivo_ejemplo || undefined,
          codigo: editCodigo.trim() || undefined,
          vigencia_meses: editVigencia > 0 ? editVigencia : undefined,
          plataforma: editPlataforma.trim() || undefined,
          aplica_a: editAplicaA.trim() || undefined,
        });
      }
      setEditingReq(null);
      fetchRequisitos();
      toast.success("Requisito actualizado exitosamente");
    } catch (err: any) {
      toast.error("No se pudo actualizar el requisito", {
        description: err.message || "Error al actualizar el requisito",
      });
    }
  };

  const handleEliminarRequisito = async (r: RequisitoFilaExt) => {
    if (confirm(`¿Estás seguro de eliminar el requisito "${r.titulo}" de tu catálogo de empresa?`)) {
      try {
        if (Api.requisitos.eliminarPlantilla) {
          await Api.requisitos.eliminarPlantilla(r.template_id);
        } else {
          await Api.admin.eliminarPlantilla(r.template_id);
        }
        fetchRequisitos();
        toast.success("Requisito eliminado exitosamente");
      } catch (err: any) {
        toast.error("No se pudo eliminar el requisito", {
          description: err.message || "Error al eliminar el requisito",
        });
      }
    }
  };

  const handleDescargarEjemplo = async (templateId: string) => {
    try {
      const dl = await api<DownloadUrl>(
        `/requisitos/templates/${encodeURIComponent(templateId)}/download-url`,
      );
      abrirDescarga(dl.download_url, dl.filename);
    } catch (err) {
      toast.error(mensajeError(err, "No se pudo descargar el archivo de ejemplo"));
    }
  };

  const handleExportar = async () => {
    const descargarCsvLocal = () => {
      const cabeceras = [
        "Requisito",
        "Código",
        "Tipo",
        "Ámbito",
        "Obligatorio",
        "Aplicable a",
        "Estado",
        "Próximo vencimiento",
        "Documentos asociados",
      ];
      const filas = requisitosList.map((r, idx) => [
        r.titulo,
        formatearCodigo(r, idx),
        formatearTipoBadge(r.tipo).label,
        formatearAmbitoLabel(r.ambito),
        r.obligatorio ? "Sí" : "No",
        formatearAplicableA(r),
        formatearEstadoBadge(r.estado).label,
        r.proximo_vencimiento || r.vencimiento || "—",
        r.docs || 0,
      ]);
      const csv = "\uFEFF" + [cabeceras, ...filas].map((fila) => fila.map(escaparCsv).join(",")).join("\r\n");
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      abrirDescarga(url, `requisitos_${new Date().toISOString().slice(0, 10)}.csv`);
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast.success(`Exportados ${requisitosList.length} requisitos a CSV`);
    };

    try {
      const filtros: Record<string, string> = {};
      if (tipoFilter !== "todos") filtros.tipo = tipoFilter;
      if (ambitoFilter !== "todos") filtros.ambito = ambitoFilter;
      if (estadoFilter !== "todos") filtros.estado = estadoFilter;
      if (search.trim()) filtros.search = search.trim();

      const r = await Api.exportaciones.crear({
        recurso: "requisitos",
        formato: "csv",
        filtros,
      });
      if (!r.download_url) {
        toast.info("Exportación en proceso. Te avisaremos cuando esté lista.");
        return;
      }
      const res = await fetch(r.download_url);
      if (!res.ok) throw new Error("No se pudo generar el archivo (" + res.status + ")");
      const url = URL.createObjectURL(await res.blob());
      abrirDescarga(url, r.filename);
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast.success("Exportación de requisitos descargada");
    } catch {
      descargarCsvLocal();
    }
  };

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5 text-slate-800">
      {/* 1. Cabecera Principal (.view-head) */}
      <div className="view-head">
        <div>
          <h2>Requisitos</h2>
          <p>Administra y controla los requisitos exigidos en contratos y faenas.</p>
        </div>
        <div className="view-head-actions">
          <button type="button" onClick={handleExportar} className="btn-outline">
            <PlatformIcon name="download" className="w-3.5 h-3.5" />
            Exportar
          </button>
          {esAdmin && (
            <button
              type="button"
              onClick={() => setShowNuevoModal(true)}
              className="btn-primary"
            >
              <PlatformIcon name="plus" className="w-3.5 h-3.5" />
              Nuevo requisito
            </button>
          )}
        </div>
      </div>

      {/* 2. Dashboard 5 KPIs (.dkpis5) */}
      <div className="dkpis5">
        <div className="dkpi5">
          <div className="ic5 text-indigo-600">
            <PlatformIcon name="clipboard" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Total requisitos</div>
            <div className="kn">{loading ? "..." : kpiTotal}</div>
            <div className="ks">en tu empresa</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="checkCircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Vigentes / Activos</div>
            <div className="kn">{loading ? "..." : kpiActivos}</div>
            <div className="ks ok">{pctActivos}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-amber-600" style={{ background: "rgba(245,158,11,.15)" }}>
            <PlatformIcon name="hourglass" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Por vencer (próx. 30 días)</div>
            <div className="kn">{loading ? "..." : kpiPorVencer}</div>
            <div className="ks warn">{pctPorVencer}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-red-600" style={{ background: "rgba(239,68,68,.15)" }}>
            <PlatformIcon name="xcircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Vencidos</div>
            <div className="kn">{loading ? "..." : kpiVencidos}</div>
            <div className="ks bad">{pctVencidos}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-slate-500" style={{ background: "rgba(148,163,184,.15)" }}>
            <PlatformIcon name="pause" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Pendientes / Inactivos</div>
            <div className="kn">{loading ? "..." : kpiInactivos}</div>
            <div className="ks">{pctInactivos}% del total</div>
          </div>
        </div>
      </div>

      {/* 3. Barra de Filtros (.view-filters) */}
      <div className="view-filters">
        <input
          type="text"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setCurrentPage(1);
          }}
          placeholder="Buscar requisito por nombre, código o tipo..."
          aria-label="Buscar requisito"
          className="view-search"
        />

        <select
          value={tipoFilter}
          onChange={(e) => {
            setTipoFilter(e.target.value);
            setCurrentPage(1);
          }}
          aria-label="Filtrar por tipo"
          className="view-select"
        >
          <option value="todos">Tipo: Todos</option>
          <option value="legal">Legal</option>
          <option value="medico">Médico</option>
          <option value="capacitacion">Capacitación</option>
          <option value="certificacion">Certificación</option>
          <option value="tecnico">Técnico</option>
          <option value="medioambiental">Medioambiental</option>
        </select>

        <select
          value={ambitoFilter}
          onChange={(e) => {
            setAmbitoFilter(e.target.value);
            setCurrentPage(1);
          }}
          aria-label="Filtrar por ámbito"
          className="view-select"
        >
          <option value="todos">Ámbito: Todos</option>
          <option value="personal">Personal</option>
          <option value="equipo">Equipos / Vehículos</option>
          <option value="empresa">Empresa</option>
          <option value="emsipor">Licencia Interna</option>
        </select>

        <select
          value={estadoFilter}
          onChange={(e) => {
            setEstadoFilter(e.target.value);
            setCurrentPage(1);
          }}
          aria-label="Filtrar por estado"
          className="view-select"
        >
          <option value="todos">Estado: Todos</option>
          <option value="ok">Activo</option>
          <option value="porvenc">Por vencer</option>
          <option value="venc">Vencido</option>
          <option value="falta">Pendiente</option>
        </select>

        <select
          value={sortFilter}
          onChange={(e) => {
            setSortFilter(e.target.value);
            setCurrentPage(1);
          }}
          aria-label="Ordenar requisitos"
          className="view-select ml-auto"
        >
          <option value="ambito">Ordenar: Por defecto</option>
          <option value="estado">Estado (urgencia)</option>
          <option value="-created_at">Más recientes primero</option>
          <option value="created_at">Más antiguos primero</option>
          <option value="titulo">Nombre (A-Z)</option>
          <option value="-titulo">Nombre (Z-A)</option>
        </select>
      </div>

      {/* 4. Tabla Principal de Requisitos (.vtable-wrap / .vtable) */}
      <div className="vtable-wrap">
        <div className="overflow-x-auto">
          <table className="vtable">
            <thead>
              <tr>
                <th>Requisito</th>
                <th>Código</th>
                <th>Tipo</th>
                <th>Ámbito</th>
                <th>Obligatorio</th>
                <th>Aplicable a</th>
                <th>Estado</th>
                <th>Próximo vencimiento</th>
                <th className="text-center">Documentos asociados</th>
                <th className="text-right">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={10} className="p-12 text-center text-slate-400 text-xs">
                    Cargando catálogo de requisitos...
                  </td>
                </tr>
              ) : requisitosList.length === 0 ? (
                <tr>
                  <td colSpan={10} className="p-12 text-center text-slate-400 text-xs space-y-2">
                    <div>No se encontraron requisitos que coincidan con los filtros.</div>
                  </td>
                </tr>
              ) : (
                requisitosList.map((r, index) => {
                  const tipoBadge = formatearTipoBadge(r.tipo);
                  const estadoBadge = formatearEstadoBadge(r.estado);
                  const codigo = formatearCodigo(r, (currentPage - 1) * pageSize + index);
                  const aplicableA = formatearAplicableA(r);
                  const proxIso = r.proximo_vencimiento || r.vencimiento || null;
                  const dias = diasHasta(proxIso);
                  const chipEstadoCls =
                    r.estado === "ok"
                      ? "activo"
                      : r.estado === "porvenc"
                      ? "por-vencer"
                      : r.estado === "venc"
                      ? "vencido"
                      : "inactivo";

                  return (
                    <tr key={r.template_id}>
                      {/* Requisito */}
                      <td className="min-w-[210px]">
                        <div className="flex items-center gap-2.5">
                          <div className="w-8 h-8 rounded-lg bg-indigo-50 text-indigo-600 grid place-items-center shrink-0">
                            <PlatformIcon name="clipboard" className="w-4 h-4" />
                          </div>
                          <div>
                            <div className="font-semibold text-slate-900">{r.titulo}</div>
                            {r.plataforma && <div className="sub">{r.plataforma}</div>}
                          </div>
                        </div>
                      </td>

                      {/* Código */}
                      <td className="font-semibold font-mono text-xs text-slate-600 whitespace-nowrap">
                        {codigo}
                      </td>

                      {/* Tipo */}
                      <td className="whitespace-nowrap">
                        <span className={`px-2 py-0.5 text-[10px] font-bold rounded-md ${tipoBadge.cls}`}>
                          {tipoBadge.label}
                        </span>
                      </td>

                      {/* Ámbito */}
                      <td className="text-slate-600 whitespace-nowrap">
                        {formatearAmbitoLabel(r.ambito)}
                      </td>

                      {/* Obligatorio */}
                      <td className="font-medium text-slate-700 whitespace-nowrap">
                        {r.obligatorio ? "Sí" : "No"}
                      </td>

                      {/* Aplicable a */}
                      <td className="text-slate-600 whitespace-nowrap">{aplicableA}</td>

                      {/* Estado */}
                      <td className="whitespace-nowrap">
                        <span className={`chip ${chipEstadoCls}`}>{estadoBadge.label}</span>
                      </td>

                      {/* Próximo vencimiento */}
                      <td className="whitespace-nowrap">
                        {proxIso ? (
                          <div>
                            <div
                              className={`text-xs font-semibold ${
                                dias !== null && dias < 0
                                  ? "text-red-600"
                                  : dias !== null && dias <= 30
                                  ? "text-amber-600"
                                  : "text-slate-700"
                              }`}
                            >
                              {formatoFechaCL(proxIso)}
                            </div>
                            {dias !== null && (
                              <div className="sub">
                                {dias < 0 ? `hace ${Math.abs(dias)} días` : `en ${dias} días`}
                              </div>
                            )}
                          </div>
                        ) : (
                          <span className="text-slate-400">
                            {r.vigencia_meses ? `Cada ${r.vigencia_meses}m` : "—"}
                          </span>
                        )}
                      </td>

                      {/* Documentos Asociados */}
                      <td className="text-center font-bold text-blue-600 whitespace-nowrap">
                        {r.docs || 0}
                      </td>

                      {/* Acciones */}
                      <td className="text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setSelectedReq(r)}
                            title="Ver detalle"
                            aria-label={`Ver detalle de ${r.titulo}`}
                            className="act-ico"
                          >
                            <PlatformIcon name="eye" className="w-4 h-4" />
                          </button>
                          {esAdmin && (
                            <>
                              <button
                                type="button"
                                onClick={() => handleAbrirEditar(r)}
                                title="Editar requisito"
                                aria-label={`Editar ${r.titulo}`}
                                className="act-ico"
                              >
                                <PlatformIcon name="pencil" className="w-4 h-4" />
                              </button>
                              <button
                                type="button"
                                onClick={() => handleEliminarRequisito(r)}
                                title="Eliminar requisito"
                                aria-label={`Eliminar ${r.titulo}`}
                                className="act-ico hover:!text-red-600 hover:!bg-red-50"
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

        {/* 5. Pie de Tabla / Paginación (.tfoot) */}
        <div className="tfoot flex-col sm:flex-row gap-3">
          <Paginador
            page={currentPage}
            totalPaginas={totalPages}
            total={totalCount}
            etiqueta="requisitos"
            onPagina={setCurrentPage}
          />
          <div className="flex items-center gap-3">
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setCurrentPage(1);
              }}
              className="px-2.5 py-1 text-xs border border-slate-200 rounded-md bg-white font-medium text-slate-700"
            >
              <option value={10}>10 por página</option>
              <option value={25}>25 por página</option>
              <option value={50}>50 por página</option>
            </select>
          </div>
        </div>
      </div>

      {/* Modal de Detalle Requisito */}
      {selectedReq && (
      <Modal
        abierto={!!selectedReq}
        titulo={selectedReq.titulo}
        onCerrar={() => setSelectedReq(null)}
        ancho="max-w-md"
      >
        <div className="space-y-2 text-xs text-slate-600">
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Ámbito:</span>
                <span className="font-bold text-slate-800">{formatearAmbitoLabel(selectedReq.ambito)}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Tipo:</span>
                <span className="font-bold text-slate-800">{selectedReq.tipo || "General"}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Obligatorio:</span>
                <span className="font-bold text-slate-800">{selectedReq.obligatorio ? "Sí" : "No"}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Vigencia recomendada:</span>
                <span className="font-bold text-slate-800">
                  {selectedReq.vigencia_meses ? `${selectedReq.vigencia_meses} meses` : "Sin vencimiento fijo"}
                </span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Documentos Totales:</span>
                <span className="font-bold text-slate-800">{selectedReq.docs || 0}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Acreditados OK:</span>
                <span className="font-bold text-emerald-600">{selectedReq.ok || 0}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Por vencer:</span>
                <span className="font-bold text-amber-600">{selectedReq.porvenc || 0}</span>
              </div>
              <div className="flex justify-between py-1 border-b border-slate-50">
                <span className="font-medium text-slate-400">Vencidos:</span>
                <span className="font-bold text-red-600">{selectedReq.venc || 0}</span>
              </div>
              {selectedReq.archivo_ejemplo && (
                <div className="flex justify-between py-1">
                  <span className="font-medium text-slate-400">Archivo de Ejemplo:</span>
                  <button
                    type="button"
                    onClick={() => handleDescargarEjemplo(selectedReq.template_id)}
                    className="text-blue-600 font-bold hover:underline"
                  >
                    Ver Archivo
                  </button>
                </div>
              )}
            </div>

            <div className="pt-2 text-right">
              <button
                onClick={() => setSelectedReq(null)}
                className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-lg text-xs"
              >
                Cerrar
              </button>
            </div>
      </Modal>
      )}

      {/* Modal Nuevo Requisito: el `Modal` común da botón X, Escape y foco. */}
      <Modal
        abierto={esAdmin && showNuevoModal}
        titulo="+ Nuevo Requisito"
        onCerrar={() => setShowNuevoModal(false)}
        ancho="max-w-md"
      >
        <div className="space-y-3 text-xs">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Nombre del Requisito</label>
                <input
                  type="text"
                  value={nuevoTitulo}
                  onChange={(e) => setNuevoTitulo(e.target.value)}
                  placeholder="Ej: Licencia de Conducir A4"
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Tipo</label>
                <select
                  value={nuevoTipo}
                  onChange={(e) => setNuevoTipo(e.target.value as TipoRequisito)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                >
                  <option value="legal">Legal</option>
                  <option value="medico">Médico</option>
                  <option value="capacitacion">Capacitación</option>
                  <option value="certificacion">Certificación</option>
                  <option value="tecnico">Técnico</option>
                  <option value="medioambiental">Medioambiental</option>
                </select>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Ámbito</label>
                <select
                  value={nuevoAmbito}
                  onChange={(e) => setNuevoAmbito(e.target.value as Ambito)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                >
                  <option value="personal">Personal</option>
                  <option value="equipo">Equipos / Vehículos</option>
                  <option value="empresa">Empresa</option>
                </select>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Código (Opcional)</label>
                  <input
                    type="text"
                    value={nuevoCodigo}
                    onChange={(e) => setNuevoCodigo(e.target.value)}
                    placeholder="Ej: R-01"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Vigencia (Meses)</label>
                  <Stepper
                    valor={nuevoVigencia}
                    onChange={setNuevoVigencia}
                    min={0}
                    etiqueta="Vigencia en meses"
                  />
                  <p className="text-[10px] text-slate-400 mt-1">
                    0 = sin vencimiento fijo.
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Plataforma (Opcional)</label>
                  <input
                    type="text"
                    value={nuevoPlataforma}
                    onChange={(e) => setNuevoPlataforma(e.target.value)}
                    placeholder="Ej: Autocontrol"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Aplica A (Opcional)</label>
                  <input
                    type="text"
                    value={nuevoAplicaA}
                    onChange={(e) => setNuevoAplicaA(e.target.value)}
                    placeholder="Ej: Conductores"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>
              </div>

              <div className="flex items-center gap-2 pt-1">
                <input
                  type="checkbox"
                  id="oblig"
                  checked={nuevoObligatorio}
                  onChange={(e) => setNuevoObligatorio(e.target.checked)}
                  className="rounded text-blue-600 focus:ring-blue-500"
                />
                <label htmlFor="oblig" className="font-semibold text-slate-700">
                  Obligatorio para la acreditación
                </label>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Archivo de Ejemplo (Opcional)</label>
                <input
                  type="file"
                  onChange={(e) => setNuevoArchivoEjemplo(e.target.files?.[0] || null)}
                  className="w-full px-3 py-2 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                />
              </div>
            </div>

            <div className="pt-3 flex items-center justify-end gap-2 border-t border-slate-100">
              <button
                onClick={() => setShowNuevoModal(false)}
                className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-lg text-xs"
              >
                Cancelar
              </button>
              <button
                onClick={handleCrearRequisito}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-lg text-xs"
              >
                Guardar Requisito
              </button>
            </div>
      </Modal>

      {/* Modal Editar Requisito */}
      <Modal
        abierto={esAdmin && !!editingReq}
        titulo={
          <span className="inline-flex items-center gap-1.5">
            <PlatformIcon name="pencil" className="pi text-amber-600" />
            <span>Editar Requisito</span>
          </span>
        }
        onCerrar={() => setEditingReq(null)}
        ancho="max-w-md"
      >
        <div className="space-y-3 text-xs">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Nombre del Requisito</label>
                <input
                  type="text"
                  value={editTitulo}
                  onChange={(e) => setEditTitulo(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20 font-bold"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Tipo</label>
                <select
                  value={editTipo}
                  onChange={(e) => setEditTipo(e.target.value as TipoRequisito)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                >
                  <option value="legal">Legal</option>
                  <option value="medico">Médico</option>
                  <option value="capacitacion">Capacitación</option>
                  <option value="certificacion">Certificación</option>
                  <option value="tecnico">Técnico</option>
                  <option value="medioambiental">Medioambiental</option>
                </select>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Ámbito</label>
                <select
                  value={editAmbito}
                  onChange={(e) => setEditAmbito(e.target.value as Ambito)}
                  className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                >
                  <option value="personal">Personal</option>
                  <option value="equipo">Equipos / Vehículos</option>
                  <option value="empresa">Empresa</option>
                </select>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Código (Opcional)</label>
                  <input
                    type="text"
                    value={editCodigo}
                    onChange={(e) => setEditCodigo(e.target.value)}
                    placeholder="Ej: R-01"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Vigencia (Meses)</label>
                  <Stepper
                    valor={editVigencia}
                    onChange={setEditVigencia}
                    min={0}
                    etiqueta="Vigencia en meses"
                  />
                  <p className="text-[10px] text-slate-400 mt-1">
                    0 = sin vencimiento fijo.
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Plataforma (Opcional)</label>
                  <input
                    type="text"
                    value={editPlataforma}
                    onChange={(e) => setEditPlataforma(e.target.value)}
                    placeholder="Ej: Autocontrol"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Aplica A (Opcional)</label>
                  <input
                    type="text"
                    value={editAplicaA}
                    onChange={(e) => setEditAplicaA(e.target.value)}
                    placeholder="Ej: Conductores"
                    className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                  />
                </div>
              </div>

              <div className="flex items-center gap-2 pt-1">
                <input
                  type="checkbox"
                  id="editOblig"
                  checked={editObligatorio}
                  onChange={(e) => setEditObligatorio(e.target.checked)}
                  className="rounded text-blue-600 focus:ring-blue-500"
                />
                <label htmlFor="editOblig" className="font-semibold text-slate-700">
                  Obligatorio para la acreditación
                </label>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Archivo de Ejemplo (Opcional)</label>
                <input
                  type="file"
                  onChange={(e) => setEditArchivoEjemplo(e.target.files?.[0] || null)}
                  className="w-full px-3 py-2 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/20"
                />
                {editingReq && editArchivoEjemploRuta && !editArchivoEjemplo && (
                  <div className="mt-1 text-xs text-slate-500">
                    Archivo actual:{" "}
                    <button
                      type="button"
                      onClick={() => handleDescargarEjemplo(editingReq.template_id)}
                      className="text-blue-600 underline"
                    >
                      Descargar
                    </button>
                  </div>
                )}
              </div>
            </div>

            <div className="pt-3 flex items-center justify-end gap-2 border-t border-slate-100">
              <button
                onClick={() => setEditingReq(null)}
                className="px-4 py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-lg text-xs"
              >
                Cancelar
              </button>
              <button
                onClick={handleEditarRequisito}
                className="px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-lg text-xs"
              >
                Guardar Cambios
              </button>
            </div>
      </Modal>
    </div>
  );
}

