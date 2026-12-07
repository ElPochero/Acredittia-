"use client";
import React, { useState, useRef } from "react";
import { toast } from "sonner";
import { abrirDescarga, certificacion, mensajeError } from "@/lib/platform/api";
import type { MatrizCumplimientoData, MatrizRequisito, MatrizSujeto, PeriodoDocumento } from "@/lib/platform/tipos";
import { Chip } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

export function requisitosDeContrato(data: MatrizCumplimientoData) {
  return data.requisitos_contrato ?? data.requisitos.filter((r) => r.ambito === "contrato");
}

export function documentosDeContrato(data: MatrizCumplimientoData) {
  const documentos = new Map<string, PeriodoDocumento>();

  if (data.documentos_contrato) {
    for (const doc of data.documentos_contrato) {
      documentos.set(doc.requisito_id, {
        ...doc,
        periodo_id: data.periodo.id,
        sujeto_id: "",
        sujeto_nombre: "Contrato",
        sujeto_rut: "",
        requisito_template_id: doc.requisito_id,
        requisito_nombre: doc.nombre,
        fecha_carga: doc.cargado_en,
      });
    }
  } else {
    const ids = new Set(requisitosDeContrato(data).map((r) => r.id));
    for (const doc of Object.values(data.celdas)) {
      if (!ids.has(doc.requisito_template_id)) continue;
      const anterior = documentos.get(doc.requisito_template_id);
      const anteriorTieneArchivo = anterior?.archivo_url || anterior?.blob_path;
      if (!anterior || (!anteriorTieneArchivo && (doc.archivo_url || doc.blob_path))) {
        documentos.set(doc.requisito_template_id, {
          ...doc,
          sujeto_id: "",
          sujeto_nombre: "Contrato",
          sujeto_rut: "",
        });
      }
    }
  }

  return documentos;
}

interface MatrizDocumentalProps {
  data: MatrizCumplimientoData;
  periodoId?: string;
  periodoCerrado?: boolean;
  onSelectCelda: (sujetoId: string, requisitoId: string, doc?: PeriodoDocumento) => void;
  onSubirDirecto?: (docId: string, file: File) => Promise<void>;
  esAdminOAdc?: boolean;
}

export default function MatrizDocumental({
  data,
  periodoId = data.periodo.id,
  periodoCerrado = data.periodo.estado === "cerrado",
  onSelectCelda,
  onSubirDirecto,
  esAdminOAdc = true,
}: MatrizDocumentalProps) {
  const [vista, setVista] = useState<"tabla" | "matriz">("tabla");
  const [busqueda, setBusqueda] = useState("");
  const [filtroEstado, setFiltroEstado] = useState<string>("todos");
  const [subiendoDocId, setSubiendoDocId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const { celdas, periodo } = data;
  const { sujetos, requisitosContrato, requisitosTrabajador, documentosContrato } = React.useMemo(() => ({
    sujetos: data.sujetos.filter((s) =>
      s.id && ![s.id, s.nombre].some((v) =>
        ["none", "desconocido"].includes((v ?? "").toLowerCase().trim())
      )
    ),
    requisitosContrato: requisitosDeContrato(data),
    requisitosTrabajador: data.requisitos_trabajador ?? data.requisitos.filter((r) => r.ambito !== "contrato"),
    documentosContrato: documentosDeContrato(data),
  }), [data]);

  const handleTriggerSubir = (docId: string) => {
    if (periodoCerrado) return;
    setSubiendoDocId(docId);
    fileInputRef.current?.click();
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file && subiendoDocId && onSubirDirecto && !periodoCerrado) {
      await onSubirDirecto(subiendoDocId, file);
    }
    // Limpiar input
    if (fileInputRef.current) fileInputRef.current.value = "";
    setSubiendoDocId(null);
  };

  const handleVerArchivo = async (doc: PeriodoDocumento) => {
    try {
      const { download_url, filename } = await certificacion.downloadUrlPeriodoDoc(periodoId, doc.id, doc.version);
      abrirDescarga(download_url, filename);
    } catch (err) {
      toast.error(mensajeError(err, "No se pudo abrir el archivo"));
    }
  };

  // 1. Armar lista aplanada de todos los requisitos requeridos (.vtable)
  const itemsTabla = React.useMemo(() => {
    const crearFila = (r: MatrizRequisito, s?: MatrizSujeto) => {
      const key = s ? `${s.id}_${r.id}` : `contrato_${r.id}`;
      const doc = s ? celdas[key] : documentosContrato.get(r.id);
      const nombre = r.nombre ?? "";

      return {
        key,
        sujetoId: s?.id ?? "",
        requisitoId: r.id,
        requisitoNombre: nombre,
        ambito: r.ambito,
        obligatorio: r.obligatorio,
        asociadoA: s ? (s.nombre ?? "") : "Contrato",
        rutAsociado: s?.rut ?? "",
        estado: doc?.estado ?? "pendiente",
        fechaLimite: periodo.fecha_fin || "10 de mes",
        fuente: nombre.includes("Buk") || nombre.includes("Previred") ? "Buk / Previred" : "Manual",
        doc,
      };
    };

    // Por cada sujeto y por cada requisito
    return [
      ...requisitosContrato.map((r) => crearFila(r)),
      ...sujetos.flatMap((s) => requisitosTrabajador.map((r) => crearFila(r, s))),
    ];
  }, [sujetos, requisitosContrato, requisitosTrabajador, documentosContrato, celdas, periodo]);

  // Filtros aplicados
  const itemsFiltrados = React.useMemo(() => {
    return itemsTabla.filter((it) => {
      if (filtroEstado !== "todos" && it.estado !== filtroEstado) return false;
      if (busqueda.trim()) {
        const term = (busqueda ?? "").toLowerCase().trim();
        const coincide =
          (it.requisitoNombre ?? "").toLowerCase().includes(term) ||
          (it.asociadoA ?? "").toLowerCase().includes(term) ||
          (it.rutAsociado ?? "").toLowerCase().includes(term);
        if (!coincide) return false;
      }
      return true;
    });
  }, [itemsTabla, filtroEstado, busqueda]);

  const itemsContrato = itemsFiltrados.filter((it) => !it.sujetoId);
  const itemsTrabajadores = itemsFiltrados.filter((it) => it.sujetoId);

  const exportarCSV = () => {
    const encabezados = "Documento,Ambito,Asociado_A,RUT,Estado,Obligatorio\n";
    const filas = itemsFiltrados
      .map(
        (i) =>
          `"${i.requisitoNombre}","${i.ambito}","${i.asociadoA}","${i.rutAsociado}","${i.estado}","${i.obligatorio ? "SI" : "NO"}"`
      )
      .join("\n");
    const blob = new Blob(["\uFEFF", encabezados, filas], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `documentos_requeridos_${periodo.nombre.replace(/\s+/g, "_")}.csv`;
    a.click();
  };

  const getBadgeStyle = (estado?: string) => {
    switch (estado) {
      case "aprobado":
        return "bg-emerald-50 text-emerald-700 border-emerald-200 hover:bg-emerald-100";
      case "observado":
        return "bg-amber-50 text-amber-800 border-amber-300 hover:bg-amber-100 animate-pulse";
      case "rechazado":
        return "bg-rose-50 text-rose-700 border-rose-200 hover:bg-rose-100";
      case "cargado":
      case "en_revision":
        return "bg-sky-50 text-sky-700 border-sky-200 hover:bg-sky-100";
      default:
        return "bg-slate-50 text-slate-400 border-slate-200 hover:bg-slate-100 hover:text-slate-600";
    }
  };

  const renderAcciones = (it: (typeof itemsTabla)[number]) => {
    const { doc, sujetoId, requisitoId } = it;
    const tieneArchivo = Boolean(doc?.archivo_url || doc?.blob_path);
    const abrirDetalles = () => onSelectCelda(sujetoId, requisitoId, doc);

    return (
      <div className="flex flex-wrap items-center justify-end gap-2">
        {doc && tieneArchivo && (
          <button
            type="button"
            onClick={() => handleVerArchivo(doc)}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 shadow-sm hover:bg-slate-50"
          >
            <PlatformIcon name="eye" className="w-3.5 h-3.5" /> Ver
          </button>
        )}
        {!periodoCerrado && ((doc && onSubirDirecto) || (!doc && sujetoId)) && (
          <button
            type="button"
            onClick={() => doc ? handleTriggerSubir(doc.id) : abrirDetalles()}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-bold text-blue-700 shadow-sm hover:bg-blue-50"
          >
            {tieneArchivo ? "↻ Reemplazar" : "↑ Subir archivo"}
          </button>
        )}
        <button
          type="button"
          onClick={abrirDetalles}
          className="inline-flex items-center justify-center rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-100"
          aria-label={`Abrir detalles de ${it.requisitoNombre}`}
          title="Abrir detalles de auditoría"
        >
          <PlatformIcon name="search" className="w-3.5 h-3.5" />
        </button>
      </div>
    );
  };

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-5">
      {/* Input de archivo oculto para carga directa */}
      <input
        type="file"
        ref={fileInputRef}
        onChange={handleFileChange}
        className="hidden"
        accept=".pdf,.png,.jpg,.jpeg,.zip"
      />

      {/* Barra Superior con Selector de Vistas y Filtros */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 border-b border-slate-100 pb-4">
        <div>
          <div className="flex items-center gap-3">
            <h3 className="text-base font-bold text-slate-900 flex items-center gap-2">
              <PlatformIcon name="file" className="w-4 h-4 text-slate-700" /> Documentos Requeridos del Período
            </h3>
            <span className="text-xs text-slate-400 font-mono">
              ({itemsFiltrados.length} obligaciones)
            </span>
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            Carga y revisión directa de obligaciones documentales de faena.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Selector de Vista: Tabla Requisitos vs Matriz Trabajadores */}
          <div className="flex items-center rounded-xl bg-slate-100 p-1 border border-slate-200 text-xs font-semibold">
            <button
              type="button"
              onClick={() => setVista("tabla")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${
                vista === "tabla"
                  ? "bg-white text-blue-700 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <PlatformIcon name="clipboard" className="w-3.5 h-3.5" /> Vista Lista
            </button>
            <button
              type="button"
              onClick={() => setVista("matriz")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${
                vista === "matriz"
                  ? "bg-white text-blue-700 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <PlatformIcon name="grid" className="w-3.5 h-3.5" /> Vista Matriz
            </button>
          </div>

          {/* Buscador */}
          <input
            type="text"
            placeholder="Buscar documento o RUT..."
            value={busqueda}
            onChange={(e) => setBusqueda(e.target.value)}
            className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-800 placeholder-slate-400 focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
          />

          {/* Filtro de Estado */}
          <select
            value={filtroEstado}
            onChange={(e) => setFiltroEstado(e.target.value)}
            className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-700 focus:border-blue-500 focus:outline-none"
          >
            <option value="todos">Todos los Estados</option>
            <option value="pendiente">Pendientes</option>
            <option value="en_revision">En revisión</option>
            <option value="observado">Observados</option>
            <option value="aprobado">Aprobados</option>
            <option value="rechazado">Rechazados</option>
          </select>

          {/* Exportar */}
          <button
            type="button"
            onClick={exportarCSV}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 shadow-sm transition"
          >
            <PlatformIcon name="download" className="w-3.5 h-3.5" /> Exportar CSV
          </button>
        </div>
      </div>

      {requisitosContrato.length > 0 && (
        <section aria-label="Documentos del contrato" className="space-y-2">
          <h4 className="text-sm font-bold text-slate-900">Documentos del contrato</h4>
          {itemsContrato.length > 0 ? (
            <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200">
              {itemsContrato.map((it) => (
                <li key={it.key} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs">
                  <div>
                    <p className="font-semibold text-slate-900">{it.requisitoNombre}</p>
                    <p className="text-slate-500">{it.obligatorio ? "Obligatorio" : "Opcional"}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Chip estado={it.estado} texto={it.estado} />
                    {renderAcciones(it)}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-slate-500">No se encontraron documentos del contrato con los filtros seleccionados.</p>
          )}
        </section>
      )}

      {/* =====================================================================
          1. VISTA TABLA DE REQUISITOS (.vtable)
          plataforma.html L6900–L6903 y L14258–L14262
          ===================================================================== */}
      {vista === "tabla" ? (
        <div className="overflow-hidden rounded-xl border border-slate-200">
          <table className="w-full text-left text-xs text-slate-600">
            <thead className="border-b border-slate-200 bg-slate-50 font-bold uppercase tracking-wider text-[11px] text-slate-700">
              <tr>
                <th className="px-4 py-3">Documento Requerido</th>
                <th className="px-4 py-3 text-center">Obligatorio</th>
                <th className="px-4 py-3">Fuente</th>
                <th className="px-4 py-3">Asociado a</th>
                <th className="px-4 py-3">Fecha Límite</th>
                <th className="px-4 py-3">Estado</th>
                <th className="px-4 py-3 text-right">Archivo / Acción</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {itemsTrabajadores.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-slate-400">
                    No se encontraron documentos con los filtros seleccionados.
                  </td>
                </tr>
              ) : (
                itemsTrabajadores.map((it) => (
                  <tr
                    key={it.key}
                    className="hover:bg-slate-50/70 transition-colors cursor-pointer"
                    onClick={() => onSelectCelda(it.sujetoId, it.requisitoId, it.doc)}
                  >
                    {/* Documento */}
                    <td className="px-4 py-3 font-semibold text-slate-900">
                      <div className="flex items-center gap-2">
                        <PlatformIcon name="file" className="w-4 h-4 text-slate-500 shrink-0" />
                        <div>
                          <div>{it.requisitoNombre}</div>
                          <div className="text-[10px] font-normal text-slate-400 capitalize">
                            Ámbito: {it.ambito}
                          </div>
                        </div>
                      </div>
                    </td>

                    {/* Switch / Requerido */}
                    <td className="px-4 py-3 text-center" onClick={(e) => e.stopPropagation()}>
                      {esAdminOAdc ? (
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded text-[10px] font-bold ${
                            it.obligatorio
                              ? "bg-blue-50 text-blue-700 border border-blue-200"
                              : "bg-slate-100 text-slate-500"
                          }`}
                        >
                          {it.obligatorio ? "Obligatorio" : "Opcional"}
                        </span>
                      ) : (
                        <span className="text-[11px] font-semibold text-slate-600">
                          {it.obligatorio ? "Obligatorio" : "Opcional"}
                        </span>
                      )}
                    </td>

                    {/* Fuente */}
                    <td className="px-4 py-3">
                      <span className="inline-flex items-center gap-1 font-mono text-[11px] text-slate-600">
                        {it.fuente.includes("Buk") ? (
                          <>
                            <PlatformIcon name="link" className="w-3.5 h-3.5 text-blue-600" /> Buk
                          </>
                        ) : (
                          <>
                            <PlatformIcon name="folder" className="w-3.5 h-3.5 text-slate-500" /> Manual
                          </>
                        )}
                      </span>
                    </td>

                    {/* Asociado a */}
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-800">{it.asociadoA}</div>
                      <div className="font-mono text-[10px] text-slate-400">{it.rutAsociado}</div>
                    </td>

                    {/* Fecha Límite */}
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-500">
                      {it.fechaLimite}
                    </td>

                    {/* Estado */}
                    <td className="px-4 py-3">
                      <Chip estado={it.estado} texto={it.estado} />
                    </td>

                    {/* Archivo / Acción */}
                    <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                      {renderAcciones(it)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      ) : (
        /* =====================================================================
           2. VISTA MATRIZ DE CELDAS (TRABAJADOR VS REQUISITOS)
           ===================================================================== */
        <div className="overflow-x-auto rounded-xl border border-slate-200">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="bg-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-600 border-b border-slate-200">
                <th className="p-3 sticky left-0 bg-slate-100 z-10 min-w-[200px] border-r border-slate-200">
                  Trabajador
                </th>
                <th className="p-3 min-w-[120px] border-r border-slate-200">RUT</th>
                {requisitosTrabajador.map((req) => (
                  <th
                    key={req.id}
                    className="p-3 text-center min-w-[150px] border-r border-slate-200 last:border-r-0"
                  >
                    <div className="truncate font-semibold text-slate-800" title={req.nombre}>
                      {req.nombre}
                    </div>
                    <div className="text-[9px] font-normal lowercase text-slate-500">
                      {req.ambito} {req.obligatorio ? "• obligatorio" : ""}
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {sujetos.length === 0 ? (
                <tr>
                  <td colSpan={requisitosTrabajador.length + 2} className="p-8 text-center text-slate-400">
                    No hay trabajadores en la nómina de este período.
                  </td>
                </tr>
              ) : (
                sujetos.map((sujeto) => (
                  <tr key={sujeto.id} className="hover:bg-slate-50/80 transition-colors">
                    <td className="p-3 sticky left-0 bg-white font-semibold text-slate-900 border-r border-slate-100 shadow-[2px_0_5px_-2px_rgba(0,0,0,0.05)]">
                      <div>{sujeto.nombre}</div>
                      <div className="text-[10px] font-normal text-slate-400">
                        {sujeto.cargo || "Sin cargo"}
                      </div>
                    </td>
                    <td className="p-3 font-mono text-slate-600 border-r border-slate-100">
                      {sujeto.rut}
                    </td>
                    {requisitosTrabajador.map((req) => {
                      const cellKey = `${sujeto.id}_${req.id}`;
                      const doc = celdas[cellKey];
                      const estado = doc?.estado || "pendiente";

                      return (
                        <td
                          key={req.id}
                          className="p-2 text-center border-r border-slate-100 last:border-r-0"
                        >
                          <button
                            type="button"
                            onClick={() => onSelectCelda(sujeto.id, req.id, doc)}
                            aria-label={`${req.nombre}, ${sujeto.nombre}, ${estado}`}
                            className={`flex w-full items-center justify-center gap-1.5 rounded-lg border px-2 py-1.5 text-[11px] font-semibold transition ${getBadgeStyle(
                              estado
                            )}`}
                          >
                            <span>
                              {estado === "aprobado" ? (
                                <PlatformIcon name="checkCircle" className="w-3.5 h-3.5 text-emerald-600" />
                              ) : estado === "observado" ? (
                                <PlatformIcon name="clipboard" className="w-3.5 h-3.5 text-amber-600" />
                              ) : estado === "rechazado" ? (
                                <PlatformIcon name="ban" className="w-3.5 h-3.5 text-rose-600" />
                              ) : estado === "en_revision" || estado === "cargado" ? (
                                <PlatformIcon name="upload" className="w-3.5 h-3.5 text-blue-600" />
                              ) : (
                                <PlatformIcon name="hourglass" className="w-3.5 h-3.5 text-slate-500" />
                              )}
                            </span>
                            <span className="capitalize">{estado}</span>
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
