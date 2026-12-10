"use client";

import React, { useEffect, useState, useCallback, useMemo } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { certificacion as certificacionDescargas, mensajeError } from "@/lib/platform/api";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type {
  Contrato,
  ContratoCertificacionLaboral,
  PeriodoLaboral,
  MatrizCumplimientoData,
  PeriodoDocumento,
  CumplimientoDashboardData,
  AuditoriaDocumento,
  TrazabilidadEvento,
} from "@/lib/platform/tipos";
import PeriodoCard from "@/components/platform/PeriodoCard";
import TabNominaPeriodo from "@/components/platform/certificacion/TabNominaPeriodo";
import MatrizDocumental, { documentosDeContrato, requisitosDeContrato } from "@/components/platform/MatrizDocumental";
import AuditoriaModal from "@/components/platform/AuditoriaModal";
import CumplimientoDashboard from "@/components/platform/CumplimientoDashboard";
import { CompartirContratoModal } from "@/components/platform/contratos/CompartirContratoModal";
import { Chip, Spinner, Donut, Modal } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

type TabTipo = "dashboard" | "documentos" | "nomina" | "auditoria" | "trazabilidad";
type FiltroAuditoriaTipo = "por_revisar" | "todos" | "observados_rechazados" | "aprobados";

export default function ContratoCertificacionDetallePage() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const contratoId = (params?.id as string) || "";

  // Estados principales
  const [cargandoContrato, setCargandoContrato] = useState(true);
  const [contrato, setContrato] = useState<ContratoCertificacionLaboral | null>(null);
  const [contratoRaw, setContratoRaw] = useState<Contrato | null>(null);
  const [periodos, setPeriodos] = useState<PeriodoLaboral[]>([]);
  const [periodoActivo, setPeriodoActivo] = useState<PeriodoLaboral | null>(null);

  // Pestañas
  const [tabActiva, setTabActiva] = useState<TabTipo>("dashboard");

  // Modal Compartir / Asignar RR.HH.
  const [compartirModalAbierto, setCompartirModalAbierto] = useState(false);

  // Estados de datos por período seleccionado
  const [cargandoPeriodo, setCargandoPeriodo] = useState(false);
  const [matrizData, setMatrizData] = useState<MatrizCumplimientoData | null>(null);
  const [dashboardData, setDashboardData] = useState<CumplimientoDashboardData | null>(null);

  // Modal de Auditoría Completo
  const [modalAuditoriaAbierto, setModalAuditoriaAbierto] = useState(false);
  const [docSeleccionado, setDocSeleccionado] = useState<PeriodoDocumento | null>(null);
  const [celdaSeleccionada, setCeldaSeleccionada] = useState<{
    periodoId: string;
    sujetoId: string;
    requisitoId: string;
  } | null>(null);
  const [periodoIdParaCerrar, setPeriodoIdParaCerrar] = useState<string | null>(null);
  const [cerrandoPeriodo, setCerrandoPeriodo] = useState(false);
  const [sujetoSelNombre, setSujetoSelNombre] = useState("");
  const [sujetoSelRut, setSujetoSelRut] = useState("");
  const [reqSelNombre, setReqSelNombre] = useState("");
  const [historialAuditoria, setHistorialAuditoria] = useState<AuditoriaDocumento[]>([]);
  const [trazabilidadEventos, setTrazabilidadEventos] = useState<TrazabilidadEvento[]>([]);
  const [cargandoTrazabilidad, setCargandoTrazabilidad] = useState(false);

  // Estado para la Bandeja de Auditoría (Día 4, CA 10 & 11)
  const [filtroAuditoria, setFiltroAuditoria] = useState<FiltroAuditoriaTipo>("por_revisar");
  const [busquedaAuditoria, setBusquedaAuditoria] = useState("");

  // Modal rápido de observación (#cl-obs)
  const [modalObsAbierto, setModalObsAbierto] = useState(false);
  const [docParaObservar, setDocParaObservar] = useState<PeriodoDocumento | null>(null);
  const [accionObs, setAccionObs] = useState<"observar" | "rechazar">("observar");
  const [comentarioObs, setComentarioObs] = useState("");
  const [cargandoAccionObs, setCargandoAccionObs] = useState(false);
  const [errorObs, setErrorObs] = useState<string | null>(null);

  // Estados para Buk / Talana Sync (Día 5, CA 13)
  const entorno = process.env.NEXT_PUBLIC_APP_ENV || process.env.NODE_ENV;
  const appEnv = (entorno ?? "").toLowerCase().trim();
  const permitirSimulacion = appEnv === "development" || appEnv === "test";
  const [proveedorRrhh, setProveedorRrhh] = useState<"buk" | "talana">("buk");
  const [sincronizandoBuk, setSincronizandoBuk] = useState(false);
  const [avisoBuk, setAvisoBuk] = useState<{
    tipo: "exito" | "advertencia" | "error";
    titulo: string;
    detalle: string;
    logs?: string[];
    mostrarLinkIntegraciones?: boolean;
  } | null>(null);

  const handleSincronizarBuk = async (
    simularExito: boolean = false,
    proveedor: "buk" | "talana" = proveedorRrhh
  ) => {
    if (!periodoActivo) return;
    setSincronizandoBuk(true);
    setAvisoBuk(null);
    try {
      const res = await Api.certificacion.sincronizarBuk(
        contratoId,
        periodoActivo.id,
        Boolean(simularExito) && permitirSimulacion,
        proveedor
      );
      if (res.modo === "error_credencial") {
        setAvisoBuk({
          tipo: "error",
          titulo:
            res.error_code === "CREDENCIAL_EXPIRADA"
              ? "Credencial rechazada (CREDENCIAL_EXPIRADA)"
              : "Error de credencial RR.HH.",
          detalle: res.mensaje,
          logs: res.logs,
          mostrarLinkIntegraciones: true,
        });
      } else if (res.modo === "manual_fallback") {
        setAvisoBuk({
          tipo: "advertencia",
          titulo: "Respaldo manual activo",
          detalle: res.mensaje,
          logs: res.logs,
        });
      } else {
        setAvisoBuk({
          tipo: "exito",
          titulo: `Sincronización con ${proveedor === "buk" ? "Buk" : "Talana"} completada`,
          detalle: `${res.mensaje} (${res.trabajadores_sincronizados} trabajador(es) sincronizado(s)).`,
          logs: res.logs,
        });
      }
      await recargarDetallesPeriodo();
      if (tabActiva === "trazabilidad") {
        cargarTrazabilidad();
      }
    } catch (err: unknown) {
      const status =
        typeof err === "object" && err !== null && "status" in err
          ? (err as { status?: number }).status
          : undefined;
      const detalle = Api.mensajeError(err);
      setAvisoBuk({
        tipo: "error",
        titulo:
          status === 403
            ? "Acción no permitida"
            : `Error al sincronizar con ${proveedor === "buk" ? "Buk" : "Talana"}`,
        detalle,
      });
    } finally {
      setSincronizandoBuk(false);
    }
  };

  // 1. Cargar Contrato y sus Períodos Mensuales generados (CA 2)
  const cargarContratoYPeriodos = useCallback(async () => {
    if (!contratoId) return;
    setCargandoContrato(true);
    try {
      const [cCert, cRaw, persRes] = await Promise.all([
        Api.certificacion.obtenerContrato(contratoId),
        Api.contratos.detalle(contratoId).catch(() => null),
        Api.certificacion.listarPeriodosContrato(contratoId, { orden: "-fecha_inicio" }),
      ]);

      setContrato(cCert);
      setContratoRaw(cRaw);
      const listaPeriodos = persRes.items || [];
      setPeriodos(listaPeriodos);

      // Determinar período activo inicial
      const queryPerId = searchParams.get("periodo");
      if (queryPerId) {
        const encontrado = listaPeriodos.find((p) => p.id === queryPerId);
        if (encontrado) {
          setPeriodoActivo(encontrado);
          return;
        }
      }

      if (cCert.periodo_vigente_id) {
        const vigente = listaPeriodos.find((p) => p.id === cCert.periodo_vigente_id);
        if (vigente) {
          setPeriodoActivo(vigente);
          return;
        }
      }

      if (listaPeriodos.length > 0) {
        setPeriodoActivo(listaPeriodos[0]);
      }
    } catch (err) {
      console.error("Error al cargar contrato y períodos:", err);
    } finally {
      setCargandoContrato(false);
    }
  }, [contratoId, searchParams]);

  useEffect(() => {
    cargarContratoYPeriodos();
  }, [cargarContratoYPeriodos]);

  // Cargar eventos de trazabilidad
  const cargarTrazabilidad = useCallback(async () => {
    if (!periodoActivo?.id) return;
    setCargandoTrazabilidad(true);
    try {
      const eventos = await Api.certificacion.listarTrazabilidad(periodoActivo.id);
      setTrazabilidadEventos(eventos);
    } catch (err) {
      console.error("Error al cargar trazabilidad:", err);
    } finally {
      setCargandoTrazabilidad(false);
    }
  }, [periodoActivo?.id]);

  useEffect(() => {
    if (tabActiva === "trazabilidad") {
      cargarTrazabilidad();
    }
  }, [tabActiva, cargarTrazabilidad]);

  // Recargar datos del período activo
  const recargarDetallesPeriodo = useCallback(async () => {
    if (!periodoActivo?.id) return;
    try {
      const [mat, dash, pActualizado] = await Promise.all([
        Api.certificacion.matrizDocumental(periodoActivo.id).catch(() => null),
        Api.certificacion.dashboardCumplimiento(periodoActivo.id).catch(() => null),
        Api.certificacion.obtenerPeriodo(periodoActivo.id).catch(() => null),
      ]);
      setMatrizData(mat);
      setDashboardData(dash);
      if (pActualizado) {
        setPeriodoActivo(pActualizado);
      }
    } catch (err) {
      console.error("Error al recargar datos del período:", err);
    }
  }, [periodoActivo?.id]);

  // 2. Cargar datos del período activo (Matriz y Dashboard)
  useEffect(() => {
    setAvisoBuk(null);
    if (!periodoActivo?.id) return;
    let activo = true;

    async function cargarDetalles() {
      setCargandoPeriodo(true);
      try {
        const [mat, dash] = await Promise.all([
          Api.certificacion.matrizDocumental(periodoActivo!.id).catch(() => null),
          Api.certificacion.dashboardCumplimiento(periodoActivo!.id).catch(() => null),
        ]);
        if (activo) {
          setMatrizData(mat);
          setDashboardData(dash);
        }
      } catch (err) {
        console.error("Error al cargar datos del período:", err);
      } finally {
        if (activo) setCargandoPeriodo(false);
      }
    }

    cargarDetalles();
    return () => {
      activo = false;
    };
  }, [periodoActivo?.id]);

  const volverAContratos = () => {
    if (typeof (window as any).setAppRoute === "function") {
      (window as any).setAppRoute("/certificacion-laboral");
    } else {
      router.push("/certificacion-laboral");
    }
  };

  const abrirModalParaCelda = async (
    sujetoId: string,
    requisitoId: string,
    doc?: PeriodoDocumento
  ) => {
    if (!periodoActivo) return;
    const sujeto = matrizData?.sujetos.find((s) => s.id === sujetoId);
    const requisito = matrizData?.requisitos.find((r) => r.id === requisitoId);

    setSujetoSelNombre(sujeto?.nombre || (sujetoId ? "Trabajador" : "Contrato"));
    setSujetoSelRut(sujeto?.rut || "");
    setReqSelNombre(requisito?.nombre || "Requisito");
    setCeldaSeleccionada({ periodoId: periodoActivo.id, sujetoId, requisitoId });
    setDocSeleccionado(doc ?? null);
    setHistorialAuditoria([]);
    setModalAuditoriaAbierto(true);

    if (doc) {
      try {
        const hist = await Api.certificacion.historialAuditoria(doc.id);
        setHistorialAuditoria(hist);
      } catch {
        setHistorialAuditoria([]);
      }
    }
  };

  const handleSubirDirecto = async (docId: string, file: File) => {
    if (!periodoActivo || periodoActivo.estado === "cerrado") return;
    try {
      await Api.certificacion.subirArchivoPeriodo(periodoActivo.id, docId, file);
      await recargarDetallesPeriodo();
      if (tabActiva === "trazabilidad") {
        cargarTrazabilidad();
      }
    } catch (err) {
      toast.error(mensajeError(err, "Error en subida directa"));
    }
  };

  const exportarTrazabilidadCSV = () => {
    if (!trazabilidadEventos.length) return;
    const encabezados = "Fecha,Usuario,Rol,Accion,Documento,Detalle\n";
    const filas = trazabilidadEventos
      .map(
        (e) =>
          `"${e.fecha}","${e.usuario_nombre}","${e.rol}","${e.accion}","${e.documento_nombre || ""}","${e.detalle}"`
      )
      .join("\n");
    const blob = new Blob(["\uFEFF", encabezados, filas], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `trazabilidad_${periodoActivo?.nombre.replace(/\s+/g, "_") || "periodo"}.csv`;
    a.click();
  };

  const descargarPaqueteAuditoria = async () => {
    if (!periodoActivo) return;
    try {
      const { blob, filename } = await Api.certificacion.paqueteAuditoria(periodoActivo.id);
      const url = URL.createObjectURL(blob);
      Api.abrirDescarga(url, filename);
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (err) {
      toast.error(mensajeError(err, "No se pudo descargar el paquete de auditoría"));
    }
  };

  const handleSubirDocumento = async (file: File) => {
    if (!periodoActivo || periodoActivo.estado === "cerrado" || celdaSeleccionada?.periodoId !== periodoActivo.id) {
      throw new Error("El período seleccionado no admite cargas.");
    }

    const { sujetoId, requisitoId } = celdaSeleccionada;
    if (sujetoId) {
      const docActualizado = await Api.certificacion.subirArchivoMatrizPeriodo(
        periodoActivo.id,
        { sujeto_id: sujetoId, requisito_template_id: requisitoId },
        file
      );
      const celdaKey = `${sujetoId}_${requisitoId}`;
      setMatrizData((actual) => actual && actual.periodo.id === periodoActivo.id
        ? { ...actual, celdas: { ...actual.celdas, [celdaKey]: docActualizado } }
        : actual
      );
      setDocSeleccionado(docActualizado);
    } else if (docSeleccionado) {
      await Api.certificacion.subirArchivoPeriodo(periodoActivo.id, docSeleccionado.id, file);
    } else {
      throw new Error("El requisito aún no tiene un documento asociado.");
    }

    await recargarDetallesPeriodo();
  };

  const handleAuditarDocumento = async (
    accion: "aprobar" | "observar" | "rechazar" | "no_aplica",
    observacion?: string
  ) => {
    if (
      !docSeleccionado || !periodoActivo ||
      periodoActivo.estado === "cerrado" || celdaSeleccionada?.periodoId !== periodoActivo.id
    ) {
      throw new Error("El documento seleccionado no está disponible para revisión.");
    }

    await Api.certificacion.revisarDocumento(periodoActivo.id, docSeleccionado.id, {
      accion,
      comentario: observacion,
    });
    await recargarDetallesPeriodo();
    if (tabActiva === "trazabilidad") {
      cargarTrazabilidad();
    }
  };

  // Acción rápida desde la tabla de auditoría: Aprobar / No aplica
  const handleAccionRapidaAuditoria = async (
    doc: PeriodoDocumento,
    accion: "aprobar" | "no_aplica"
  ) => {
    if (!periodoActivo) return;
    try {
      await Api.certificacion.revisarDocumento(periodoActivo.id, doc.id, {
        accion,
      });
      await recargarDetallesPeriodo();
      if (tabActiva === "trazabilidad") {
        cargarTrazabilidad();
      }
    } catch (err) {
      toast.error(mensajeError(err, `Error al ejecutar acción ${accion}`));
    }
  };

  // Abrir modal de observación (#cl-obs) desde la tabla de auditoría
  const abrirModalObservacionRapida = (
    doc: PeriodoDocumento,
    accion: "observar" | "rechazar"
  ) => {
    setDocParaObservar(doc);
    setAccionObs(accion);
    setComentarioObs("");
    setErrorObs(null);
    setModalObsAbierto(true);
  };

  // Confirmar observación/rechazo en modal #cl-obs
  const confirmarObservacionRapida = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!docParaObservar || !periodoActivo) return;
    if (!comentarioObs.trim()) {
      setErrorObs("El comentario es obligatorio para dictaminar observación o rechazo.");
      return;
    }

    setCargandoAccionObs(true);
    setErrorObs(null);
    try {
      await Api.certificacion.revisarDocumento(periodoActivo.id, docParaObservar.id, {
        accion: accionObs,
        comentario: comentarioObs.trim(),
      });
      setModalObsAbierto(false);
      setDocParaObservar(null);
      setComentarioObs("");
      await recargarDetallesPeriodo();
      if (tabActiva === "trazabilidad") {
        cargarTrazabilidad();
      }
    } catch (err: any) {
      setErrorObs(err?.message || "Error al dictaminar documento");
    } finally {
      setCargandoAccionObs(false);
    }
  };

  // Ver archivo y marcar visto por ADC
  const handleVerArchivoYMarcarVisto = async (doc: PeriodoDocumento) => {
    if (!periodoActivo || !doc.id) return;
    try {
      const { download_url, filename } = await certificacionDescargas.downloadUrlPeriodoDoc(
        periodoActivo.id, doc.id, doc.version
      );
      Api.abrirDescarga(download_url, filename);
    } catch (err) {
      toast.error(mensajeError(err, "No se pudo abrir el archivo"));
      return;
    }

    if (periodoActivo.estado !== "cerrado") {
      try {
        await Api.certificacion.marcarDocumentoVisto(periodoActivo.id, doc.id);
      } catch (err) {
        console.warn("No se pudo marcar visto por ADC:", err);
      }
    }
  };

  // Regla de Cierre al 100% (Sección 10, CA 12)
  const handleCerrarPeriodo = () => {
    if (!periodoActivo || periodoActivo.estado === "cerrado") return;
    const pct = periodoActivo.porcentaje_cumplimiento ?? 0;

    if (pct < 100) {
      toast.error(`El cumplimiento debe llegar al 100% para cerrar el período. Cumplimiento actual ${pct}%.`);
      return;
    }

    setPeriodoIdParaCerrar(periodoActivo.id);
  };

  const confirmarCierrePeriodo = async () => {
    if (!periodoActivo || periodoActivo.id !== periodoIdParaCerrar || cerrandoPeriodo) return;
    setCerrandoPeriodo(true);
    try {
      const cerrado = await Api.certificacion.cerrarPeriodo(periodoActivo.id);
      setPeriodoIdParaCerrar(null);
      toast.success(`Período "${cerrado.nombre}" cerrado formalmente con 100% de cumplimiento.`);
      await cargarContratoYPeriodos();
      setPeriodoActivo(cerrado);
      await recargarDetallesPeriodo();
    } catch (err) {
      toast.error(mensajeError(err, "Error al cerrar el período"));
    } finally {
      setCerrandoPeriodo(false);
    }
  };

  // Lista plana de documentos del período para la bandeja de auditoría
  const documentosAuditoria = useMemo(() => {
    if (!matrizData) return [];
    const requisitosContrato = new Set(requisitosDeContrato(matrizData).map((r) => r.id));
    return [
      ...Array.from(documentosDeContrato(matrizData).values()),
      ...Object.values(matrizData.celdas).filter((doc) => !requisitosContrato.has(doc.requisito_template_id)),
    ];
  }, [matrizData]);

  // Conteos para los filtros de la bandeja
  const conteosAuditoria = useMemo(() => {
    const porRevisar = documentosAuditoria.filter((d) => d.estado === "en_revision").length;
    const obsRech = documentosAuditoria.filter(
      (d) => d.estado === "observado" || d.estado === "rechazado"
    ).length;
    const aprobados = documentosAuditoria.filter((d) => d.estado === "aprobado").length;
    const todos = documentosAuditoria.length;

    return { porRevisar, obsRech, aprobados, todos };
  }, [documentosAuditoria]);

  // Documentos filtrados en la bandeja
  const documentosAuditoriaFiltrados = useMemo(() => {
    return documentosAuditoria.filter((d) => {
      // 1. Filtro rápido superior
      if (filtroAuditoria === "por_revisar" && d.estado !== "en_revision") return false;
      if (
        filtroAuditoria === "observados_rechazados" &&
        d.estado !== "observado" &&
        d.estado !== "rechazado"
      )
        return false;
      if (filtroAuditoria === "aprobados" && d.estado !== "aprobado") return false;

      // 2. Buscador por texto
      if (busquedaAuditoria.trim()) {
        const term = (busquedaAuditoria ?? "").toLowerCase().trim();
        const matchSujeto = (d.sujeto_nombre ?? "").toLowerCase().includes(term);
        const matchRut = (d.sujeto_rut ?? "").toLowerCase().includes(term);
        const matchReq = (d.requisito_nombre ?? "").toLowerCase().includes(term);
        if (!matchSujeto && !matchRut && !matchReq) return false;
      }

      return true;
    });
  }, [documentosAuditoria, filtroAuditoria, busquedaAuditoria]);

  if (cargandoContrato) {
    return (
      <div className="flex min-h-[50vh] flex-col items-center justify-center p-12 text-slate-500">
        <Spinner texto="Cargando contrato y períodos de certificación..." />
      </div>
    );
  }

  if (!contrato) {
    return (
      <div className="p-8 text-center text-slate-500">
        <p className="font-semibold text-slate-700">Contrato no encontrado</p>
        <button
          onClick={volverAContratos}
          className="mt-4 rounded-xl bg-blue-600 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-blue-700"
        >
          ← Volver a Contratos
        </button>
      </div>
    );
  }

  const userActual = typeof window !== "undefined" ? Api.currentUser() : null;
  const { esRrhh, puedeEditar, puedeSubirCertLab } = getPermisos(userActual);
  const periodoCerrado = periodoActivo?.estado === "cerrado";

  return (
    <div className="space-y-6 pb-12">
      {/* 1. Barra Superior con Retorno */}
      <div className="flex items-center justify-between">
        <button
          onClick={volverAContratos}
          className="flex items-center gap-1.5 text-xs font-semibold text-blue-600 hover:text-blue-800 transition"
        >
          <span>←</span> Volver a Contratos de Certificación Laboral
        </button>
        <span className="font-mono text-xs text-slate-400">
          ID: {contrato.id.slice(0, 8)}...
        </span>
      </div>

      {/* 2. Cabecera del Contrato (Pantalla 2 - CA 2) */}
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-6 pb-6 border-b border-slate-100">
          <div>
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <span className="font-mono text-xs font-bold text-blue-700 bg-blue-50 px-2.5 py-1 rounded-lg border border-blue-200">
                {contrato.codigo || "S/C"}
              </span>
              <Chip
                estado={contrato.estado_contractual || contrato.estado}
                texto={contrato.estado_contractual || contrato.estado}
              />
            </div>
            <h1 className="text-2xl font-black text-slate-900 tracking-tight">
              {contrato.nombre}
            </h1>
            <p className="text-xs text-slate-500 mt-1">
              Contrato registrado para acreditación y certificación laboral mensual en faena.
            </p>
          </div>

          {puedeEditar && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setCompartirModalAbierto(true)}
                className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-xs font-bold text-slate-700 shadow-sm hover:border-blue-500 hover:text-blue-700 hover:bg-blue-50/30 transition"
              >
                <span className="inline-flex items-center gap-1.5">
                  <PlatformIcon name="users" className="pi" /> Compartir / Asignar RR.HH.
                </span>
              </button>
            </div>
          )}
        </div>

        {/* Metadatos y Roles en la Cabecera */}
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-4 pt-5 text-xs">
          <div>
            <span className="flex items-center gap-1 text-slate-400 font-medium">
              <PlatformIcon name="building" className="w-3.5 h-3.5" /> Empresa Proveedora
            </span>
            <span className="font-bold text-slate-800">{contrato.empresa_proveedora}</span>
          </div>
          <div>
            <span className="flex items-center gap-1 text-slate-400 font-medium">
              <PlatformIcon name="building" className="w-3.5 h-3.5" /> Mandante
            </span>
            <span className="font-bold text-slate-800">
              {contrato.mandante_nombre || contrato.mandante || "Mandante"}
            </span>
          </div>
          <div>
            <span className="flex items-center gap-1 text-slate-400 font-medium">
              <PlatformIcon name="mountain" className="w-3.5 h-3.5" /> Faena
            </span>
            <span className="font-bold text-slate-800">{contrato.faena_nombre}</span>
          </div>
          <div>
            <span className="flex items-center gap-1 text-slate-400 font-medium">
              <PlatformIcon name="user" className="w-3.5 h-3.5" /> ADC Asignado
            </span>
            <span className="font-bold text-emerald-700">
              {contrato.adc_asignado || "Sin asignar"}
            </span>
          </div>
          <div>
            <span className="flex items-center gap-1 text-slate-400 font-medium">
              <PlatformIcon name="user" className="w-3.5 h-3.5" /> Encargado RR.HH.
            </span>
            <span className="font-bold text-blue-700">
              {contrato.rrhh_asignado || "Sin asignar"}
            </span>
          </div>
        </div>
      </div>

      {/* 3. Tira de Tarjetas Mensuales (.cl-pers / .cl-per) */}
      <div>
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-3">
          <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
            <PlatformIcon name="calendar" className="pi text-slate-600" /> Períodos Mensuales del Contrato
            <span className="text-xs font-normal text-slate-500">
              ({periodos.length} períodos generados según vigencia)
            </span>
          </h2>

          {/* Botón de Cierre de Período al 100% (CA 12, Sección 10) */}
          {periodoActivo && (
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-blue-600 bg-blue-50 px-2.5 py-1 rounded-lg border border-blue-200">
                Seleccionado: {periodoActivo.nombre}
              </span>

              {periodoCerrado ? (
                <span className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-slate-100 px-3.5 py-1 text-xs font-bold text-slate-700 shadow-sm">
                  <PlatformIcon name="lock" className="w-3.5 h-3.5 text-slate-600" /> Período Cerrado e Inmutable
                </span>
              ) : puedeEditar ? (
                <button
                  type="button"
                  onClick={handleCerrarPeriodo}
                  className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1 text-xs font-bold shadow-sm transition ${
                    (periodoActivo.porcentaje_cumplimiento || 0) >= 100
                      ? "bg-emerald-600 text-white hover:bg-emerald-700"
                      : "bg-slate-100 text-slate-400 border border-slate-200 cursor-not-allowed hover:bg-slate-200 hover:text-slate-600"
                  }`}
                  title={
                    (periodoActivo.porcentaje_cumplimiento || 0) >= 100
                      ? "Cerrar período formalmente (100% de cumplimiento alcanzado)"
                      : `Requiere 100% de cumplimiento para cerrar (actual: ${Math.round(
                          periodoActivo.porcentaje_cumplimiento || 0
                        )}%)`
                  }
                >
                  <span className="inline-flex items-center gap-1">
                    <PlatformIcon name="check" className="w-3.5 h-3.5" /> Cerrar período
                  </span>
                  {(periodoActivo.porcentaje_cumplimiento || 0) >= 100 && (
                    <span className="rounded-full bg-emerald-500 px-1.5 py-0.2 text-[10px] text-white">
                      100%
                    </span>
                  )}
                </button>
              ) : null}
            </div>
          )}
        </div>

        {periodos.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center text-slate-500">
            <p className="text-sm font-semibold">
              No hay períodos mensuales generados para este contrato.
            </p>
            <p className="text-xs text-slate-400 mt-1">
              Verifique las fechas de inicio y término del contrato.
            </p>
          </div>
        ) : (
          <div className="cl-pers overflow-x-auto pb-2 flex gap-3">
            {periodos.map((p) => (
              <PeriodoCard
                key={p.id}
                periodo={p}
                activa={periodoActivo?.id === p.id}
                onSelect={(sel) => setPeriodoActivo(sel)}
                variante="strip"
              />
            ))}
          </div>
        )}
      </div>

      {/* 4. Barra de Pestañas Operativas (.cl-tabs) */}
      <div className="cl-tabs flex gap-2 border-b border-slate-200 pb-2">
        <button
          type="button"
          onClick={() => setTabActiva("dashboard")}
          className={`cl-tab ${tabActiva === "dashboard" ? "on !bg-blue-600 !border-blue-600 !text-white" : ""}`}
        >
          <span className="inline-flex items-center gap-1.5"><PlatformIcon name="chart" className="pi" /> Dashboard</span>
        </button>
        <button
          type="button"
          onClick={() => setTabActiva("documentos")}
          className={`cl-tab ${tabActiva === "documentos" ? "on !bg-blue-600 !border-blue-600 !text-white" : ""}`}
        >
          <span className="inline-flex items-center gap-1.5"><PlatformIcon name="file" className="pi" /> Documentos requeridos</span>
        </button>
        <button
          type="button"
          onClick={() => setTabActiva("nomina")}
          className={`cl-tab ${tabActiva === "nomina" ? "on !bg-blue-600 !border-blue-600 !text-white" : ""}`}
        >
          <span className="inline-flex items-center gap-1.5"><PlatformIcon name="users" className="pi" /> Nómina e historial</span>
        </button>
        <button
          type="button"
          onClick={() => setTabActiva("auditoria")}
          className={`cl-tab ${tabActiva === "auditoria" ? "on !bg-blue-600 !border-blue-600 !text-white" : ""}`}
        >
          <span className="inline-flex items-center gap-1.5"><PlatformIcon name="search" className="pi" /> Auditoría {conteosAuditoria.porRevisar > 0 && `(${conteosAuditoria.porRevisar})`}</span>
        </button>
        <button
          type="button"
          onClick={() => setTabActiva("trazabilidad")}
          className={`cl-tab ${tabActiva === "trazabilidad" ? "on !bg-blue-600 !border-blue-600 !text-white" : ""}`}
        >
          <span className="inline-flex items-center gap-1.5"><PlatformIcon name="clock" className="pi" /> Trazabilidad</span>
        </button>
      </div>

      {/* 5. Contenido de la Pestaña Activa */}
      {!periodoActivo ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-slate-500">
          Seleccione un período mensual arriba para ver sus detalles.
        </div>
      ) : cargandoPeriodo ? (
        <div className="flex min-h-[30vh] flex-col items-center justify-center p-12 text-slate-500">
          <Spinner texto={`Cargando datos del período ${periodoActivo.nombre}...`} />
        </div>
      ) : (
        <div>
          {/* Pestaña: Dashboard */}
          {tabActiva === "dashboard" && (
            dashboardData ? (
              <CumplimientoDashboard data={dashboardData} />
            ) : (
              <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm flex flex-col md:flex-row items-center justify-between gap-6">
                <div className="flex items-center gap-6">
                  <Donut pct={periodoActivo.porcentaje_cumplimiento || 0} size={110} />
                  <div>
                    <h3 className="text-lg font-bold text-slate-900">{periodoActivo.nombre}</h3>
                    <p className="text-xs text-slate-500 mt-1">
                      Período mensual desde {periodoActivo.fecha_inicio} hasta {periodoActivo.fecha_fin}
                    </p>
                    <div className="mt-2 flex items-center gap-2 text-xs">
                      <Chip estado={periodoActivo.estado} texto={periodoActivo.estado} />
                      <span className="font-semibold text-slate-700">
                        {Math.round(periodoActivo.porcentaje_cumplimiento || 0)}% cumplimiento
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            )
          )}

          {/* Pestaña: Documentos requeridos */}
          {tabActiva === "documentos" && (
            <div className="space-y-4">
              {/* Panel de Sincronización Buk / Talana (.dpanel.hr-cl / #clhr-log, plataforma.html L13974–L14003) */}
              <div className="dpanel hr-cl rounded-2xl border border-indigo-200 bg-gradient-to-r from-indigo-50/80 via-white to-blue-50/50 p-5 shadow-sm space-y-4">
                <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
                  <div className="flex items-start gap-3">
                    <span className="p-2 rounded-xl bg-indigo-100 text-indigo-600 inline-flex items-center justify-center shrink-0">
                      <PlatformIcon name="link" className="w-6 h-6" />
                    </span>
                    <div>
                      <div className="flex items-center gap-2">
                        <h4 className="text-sm font-bold text-slate-900">
                          Sincronización de Nómina de Trabajadores (RR.HH.)
                        </h4>
                        <span className="rounded-md bg-indigo-100 px-2 py-0.5 text-[10px] font-bold text-indigo-700">
                          Conector Resiliente
                        </span>
                      </div>
                      <p className="text-xs text-slate-600 mt-0.5">
                        {proveedorRrhh === "buk" ? "Buk" : "Talana"} importa trabajadores activos hacia la nómina del período (no descarga liquidaciones ni documentos PDF).
                        Si la API no está configurada o no responde, la carga manual sigue disponible.
                      </p>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={sincronizandoBuk || periodoCerrado}
                      onClick={() => handleSincronizarBuk(false, proveedorRrhh)}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-bold text-white shadow-sm hover:bg-indigo-700 transition active:scale-95 disabled:opacity-50 cursor-pointer"
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <PlatformIcon name={sincronizandoBuk ? "hourglass" : "refresh"} className={`pi ${sincronizandoBuk ? "animate-pulse" : ""}`} />
                        {sincronizandoBuk ? "Sincronizando..." : `Sincronizar con ${proveedorRrhh === "buk" ? "Buk" : "Talana"}`}
                      </span>
                    </button>
                    {permitirSimulacion && (
                      <button
                        type="button"
                        disabled={sincronizandoBuk || periodoCerrado}
                        onClick={() => handleSincronizarBuk(true, proveedorRrhh)}
                        className="inline-flex items-center gap-1 rounded-xl border border-indigo-200 bg-white px-3 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-50 transition cursor-pointer disabled:opacity-50"
                        title="Simular respuesta exitosa para validación"
                      >
                        <span className="inline-flex items-center gap-1.5">
                          <PlatformIcon name="flask" className="pi" /> Probar Sync
                        </span>
                      </button>
                    )}
                  </div>
                </div>

                {avisoBuk && (
                  <div
                    role={avisoBuk.tipo === "error" ? "alert" : "status"}
                    className={`rounded-xl border px-4 py-3 text-xs flex items-start justify-between gap-3 ${
                      avisoBuk.tipo === "error"
                        ? "border-rose-200 bg-rose-50 text-rose-900"
                        : avisoBuk.tipo === "advertencia"
                        ? "border-amber-200 bg-amber-50 text-amber-900"
                        : "border-emerald-200 bg-emerald-50 text-emerald-900"
                    }`}
                  >
                    <div className="flex items-start gap-2.5 min-w-0">
                      <PlatformIcon
                        name={avisoBuk.tipo === "exito" ? "checkCircle" : "alert"}
                        className={`w-4 h-4 shrink-0 mt-0.5 ${
                          avisoBuk.tipo === "error"
                            ? "text-rose-600"
                            : avisoBuk.tipo === "advertencia"
                            ? "text-amber-600"
                            : "text-emerald-600"
                        }`}
                      />
                      <div className="space-y-1 min-w-0">
                        <div className="font-bold">{avisoBuk.titulo}</div>
                        <p className="leading-relaxed">{avisoBuk.detalle}</p>
                        {avisoBuk.logs && avisoBuk.logs.length > 0 && (
                          <ul className="list-disc pl-4 space-y-0.5 text-[11px] opacity-90">
                            {avisoBuk.logs.map((linea, idx) => (
                              <li key={idx}>{linea}</li>
                            ))}
                          </ul>
                        )}
                        {avisoBuk.mostrarLinkIntegraciones && (
                          <div className="pt-1">
                            <Link
                              href="/integraciones"
                              className="inline-flex items-center gap-1 font-bold underline hover:opacity-80"
                            >
                              Revisar credenciales en Integraciones
                            </Link>
                          </div>
                        )}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setAvisoBuk(null)}
                      aria-label="Cerrar aviso de sincronización"
                      className="text-current opacity-60 hover:opacity-100 p-0.5 shrink-0"
                    >
                      <PlatformIcon name="x" className="w-4 h-4" />
                    </button>
                  </div>
                )}

                {/* Selector Dual Buk / Talana estilo hrChooser (plataforma.html L13929-14009) */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-indigo-100/80">
                  <div
                    className={`p-3 rounded-xl border transition-all flex items-center justify-between gap-2 ${
                      proveedorRrhh === "buk"
                        ? "bg-white border-indigo-500 shadow-xs ring-1 ring-indigo-500"
                        : "bg-white/60 border-slate-200 hover:bg-white hover:border-slate-300"
                    }`}
                  >
                    <button
                      type="button"
                      aria-pressed={proveedorRrhh === "buk"}
                      onClick={() => setProveedorRrhh("buk")}
                      className="flex items-center gap-3 text-left flex-1 min-w-0 cursor-pointer"
                    >
                      <div className="w-9 h-9 rounded-lg bg-indigo-50 border border-indigo-100 flex items-center justify-center font-black text-indigo-600 text-sm shrink-0">
                        BUK
                      </div>
                      <div className="min-w-0">
                        <div className="text-xs font-bold text-slate-800 flex items-center gap-1.5 flex-wrap">
                          Buk · Recursos Humanos
                          {proveedorRrhh === "buk" && (
                            <span className="text-[10px] text-emerald-700 bg-emerald-100 font-bold px-1.5 py-0.2 rounded-full">
                              Seleccionado
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          Importa trabajadores activos (nómina)
                        </div>
                      </div>
                    </button>
                    <button
                      type="button"
                      disabled={sincronizandoBuk || periodoCerrado}
                      onClick={() => {
                        setProveedorRrhh("buk");
                        handleSincronizarBuk(false, "buk");
                      }}
                      className="text-xs font-semibold text-indigo-600 hover:text-indigo-800 underline shrink-0 disabled:opacity-50"
                    >
                      Traer desde Buk
                    </button>
                  </div>

                  <div
                    className={`p-3 rounded-xl border transition-all flex items-center justify-between gap-2 ${
                      proveedorRrhh === "talana"
                        ? "bg-white border-indigo-500 shadow-xs ring-1 ring-indigo-500"
                        : "bg-white/60 border-slate-200 hover:bg-white hover:border-slate-300"
                    }`}
                  >
                    <button
                      type="button"
                      aria-pressed={proveedorRrhh === "talana"}
                      onClick={() => setProveedorRrhh("talana")}
                      className="flex items-center gap-3 text-left flex-1 min-w-0 cursor-pointer"
                    >
                      <div className="w-9 h-9 rounded-lg bg-emerald-50 border border-emerald-100 flex items-center justify-center font-black text-emerald-600 text-xs shrink-0">
                        TLN
                      </div>
                      <div className="min-w-0">
                        <div className="text-xs font-bold text-slate-800 flex items-center gap-1.5 flex-wrap">
                          Talana · Recursos Humanos
                          {proveedorRrhh === "talana" && (
                            <span className="text-[10px] text-emerald-700 bg-emerald-100 font-bold px-1.5 py-0.2 rounded-full">
                              Seleccionado
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          Respaldo manual disponible sin bloqueos
                        </div>
                      </div>
                    </button>
                    <button
                      type="button"
                      disabled={sincronizandoBuk || periodoCerrado}
                      onClick={() => {
                        setProveedorRrhh("talana");
                        handleSincronizarBuk(false, "talana");
                      }}
                      className="text-xs font-semibold text-indigo-600 hover:text-indigo-800 underline shrink-0 disabled:opacity-50"
                    >
                      Traer desde Talana
                    </button>
                  </div>
                </div>
              </div>

              {matrizData ? (
                <MatrizDocumental
                  data={matrizData}
                  periodoId={periodoActivo.id}
                  periodoCerrado={periodoCerrado || !puedeSubirCertLab}
                  onSelectCelda={abrirModalParaCelda}
                  onSubirDirecto={puedeSubirCertLab ? handleSubirDirecto : undefined}
                />
              ) : (
                <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-slate-500">
                  No hay matriz documental disponible para este período.
                </div>
              )}
            </div>
          )}

          {/* Pestaña: Nómina e historial (CA 6) */}
          {tabActiva === "nomina" && (
            <TabNominaPeriodo
              contratoId={contratoId}
              periodoId={periodoActivo.id}
              periodoNombre={periodoActivo.nombre}
              periodoEstado={periodoActivo.estado}
            />
          )}

          {/* Pestaña: Auditoría (Día 4, CA 10 & 11) */}
          {tabActiva === "auditoria" && (
            <div className="space-y-4">
              {/* Cabecera y Filtros Rápidos de la Bandeja */}
              <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-slate-100 pb-4">
                  <div>
                    <h3 className="text-base font-bold text-slate-900 flex items-center gap-2">
                      <PlatformIcon name="search" className="pi text-slate-600" /> Bandeja de Auditoría ADC — Período {periodoActivo.nombre}
                    </h3>
                    <p className="text-xs text-slate-500 mt-0.5">
                      Evaluación interactiva de entregas. Toda observación exige comentario y notifica a RR.HH.
                    </p>
                  </div>

                  {/* Buscador */}
                  <div className="relative min-w-[260px]">
                    <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 inline-flex items-center">
                      <PlatformIcon name="search" className="w-3.5 h-3.5" />
                    </span>
                    <input
                      type="text"
                      placeholder="Buscar por trabajador, RUT o documento..."
                      value={busquedaAuditoria}
                      onChange={(e) => setBusquedaAuditoria(e.target.value)}
                      className="w-full rounded-xl border border-slate-200 py-1.5 pl-8 pr-8 text-xs text-slate-800 placeholder-slate-400 transition focus:border-blue-500 focus:outline-none"
                    />
                    {busquedaAuditoria && (
                      <button
                        type="button"
                        onClick={() => setBusquedaAuditoria("")}
                        aria-label="Limpiar búsqueda"
                        className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                      >
                        <PlatformIcon name="x" className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Filtros de la Bandeja */}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setFiltroAuditoria("por_revisar")}
                    className={`rounded-xl px-3.5 py-1.5 text-xs font-bold transition flex items-center gap-1.5 ${
                      filtroAuditoria === "por_revisar"
                        ? "bg-blue-600 text-white shadow-sm"
                        : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <PlatformIcon name="download" className="w-3.5 h-3.5" /> Bandeja Por revisar
                    </span>
                    <span
                      className={`rounded-full px-1.5 py-0.2 text-[10px] ${
                        filtroAuditoria === "por_revisar"
                          ? "bg-white text-blue-700 font-extrabold"
                          : "bg-blue-100 text-blue-700 font-bold"
                      }`}
                    >
                      {conteosAuditoria.porRevisar}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setFiltroAuditoria("todos")}
                    className={`rounded-xl px-3.5 py-1.5 text-xs font-semibold transition flex items-center gap-1.5 ${
                      filtroAuditoria === "todos"
                        ? "bg-blue-600 text-white shadow-sm"
                        : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    <span>Todos</span>
                    <span className="text-[10px] opacity-75">({conteosAuditoria.todos})</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setFiltroAuditoria("observados_rechazados")}
                    className={`rounded-xl px-3.5 py-1.5 text-xs font-semibold transition flex items-center gap-1.5 ${
                      filtroAuditoria === "observados_rechazados"
                        ? "bg-blue-600 text-white shadow-sm"
                        : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    <span>Observados / Rechazados</span>
                    <span className="text-[10px] opacity-75">({conteosAuditoria.obsRech})</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setFiltroAuditoria("aprobados")}
                    className={`rounded-xl px-3.5 py-1.5 text-xs font-semibold transition flex items-center gap-1.5 ${
                      filtroAuditoria === "aprobados"
                        ? "bg-blue-600 text-white shadow-sm"
                        : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    <span>Aprobados</span>
                    <span className="text-[10px] opacity-75">({conteosAuditoria.aprobados})</span>
                  </button>
                </div>
              </div>

              {/* Tabla de Entregas para Auditoría ADC */}
              <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-sm">
                {documentosAuditoriaFiltrados.length === 0 ? (
                  <div className="p-12 text-center text-slate-400 text-xs italic">
                    {filtroAuditoria === "por_revisar" ? (
                      <span className="inline-flex items-center justify-center gap-1.5 not-italic text-slate-600 font-medium">
                        <PlatformIcon name="sparkles" className="pi text-emerald-600" /> ¡Al día! No hay entregas pendientes de revisión en este período.
                      </span>
                    ) : (
                      "No se encontraron documentos con los filtros seleccionados."
                    )}
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs text-slate-600">
                      <thead className="bg-slate-50 border-b border-slate-200 text-slate-700 font-bold uppercase text-[11px]">
                        <tr>
                          <th className="px-4 py-3">Documento Requerido</th>
                          <th className="px-4 py-3">Trabajador / Ámbito</th>
                          <th className="px-4 py-3">Versión</th>
                          <th className="px-4 py-3">Estado</th>
                          <th className="px-4 py-3">Archivo / Apertura</th>
                          <th className="px-4 py-3 text-right">Acciones Rápidas (ADC)</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {documentosAuditoriaFiltrados.map((doc) => {
                          const tieneArchivo = Boolean(doc.archivo_url || doc.blob_path);

                          return (
                            <tr
                              key={doc.id}
                              className={`transition-colors ${
                                doc.estado === "en_revision"
                                  ? "bg-blue-50/20 hover:bg-blue-50/40"
                                  : "hover:bg-slate-50/70"
                              }`}
                            >
                              {/* Documento */}
                              <td className="px-4 py-3">
                                <div className="font-bold text-slate-900">{doc.requisito_nombre}</div>
                                {doc.observaciones && (
                                  <div className="mt-1 text-[11px] text-amber-800 line-clamp-1 italic">
                                    Obs: "{doc.observaciones}"
                                  </div>
                                )}
                              </td>

                              {/* Trabajador / Ámbito */}
                              <td className="px-4 py-3">
                                <div className="font-semibold text-slate-800">{doc.sujeto_nombre}</div>
                                {doc.sujeto_rut && (
                                  <div className="font-mono text-[10px] text-slate-400">
                                    RUT: {doc.sujeto_rut}
                                  </div>
                                )}
                              </td>

                              {/* Versión */}
                              <td className="px-4 py-3">
                                <span className="rounded-md bg-slate-100 px-2 py-0.5 font-bold font-mono text-[10px] text-slate-700 border border-slate-200">
                                  v{doc.version || 1}
                                </span>
                              </td>

                              {/* Estado */}
                              <td className="px-4 py-3">
                                <Chip estado={doc.estado} texto={doc.estado} />
                              </td>

                              {/* Archivo / Apertura */}
                              <td className="px-4 py-3">
                                {tieneArchivo ? (
                                  <div className="flex flex-col gap-1">
                                    <button
                                      type="button"
                                      onClick={() => handleVerArchivoYMarcarVisto(doc)}
                                      className="inline-flex items-center gap-1 font-bold text-blue-600 hover:text-blue-800 text-[11px]"
                                    >
                                      <span className="inline-flex items-center gap-1">
                                        <PlatformIcon name="eye" className="w-3.5 h-3.5" /> Ver archivo
                                      </span>
                                    </button>
                                    <span className="text-[10px] text-slate-400 inline-flex items-center gap-1">
                                      {doc.abierto_por_adc ? "Visto por ADC" : (
                                        <>
                                          <PlatformIcon name="hourglass" className="w-3 h-3 text-amber-600" /> No abierto
                                        </>
                                      )}
                                    </span>
                                  </div>
                                ) : (
                                  <span className="text-slate-400 italic text-[11px]">Sin archivo</span>
                                )}
                              </td>

                              {/* Acciones Rápidas */}
                              <td className="px-4 py-3 text-right">
                                <div className="inline-flex items-center gap-1.5">
                                  {!periodoCerrado ? (
                                    puedeEditar ? (
                                      <>
                                        <button
                                          type="button"
                                          onClick={() => handleAccionRapidaAuditoria(doc, "aprobar")}
                                          className="cl-b ok !py-1 !px-2 !text-[11px] inline-flex items-center gap-1"
                                          title="Aprobar requisito"
                                        >
                                          <PlatformIcon name="check" className="w-3 h-3" /> Aprobar
                                        </button>
                                        <button
                                          type="button"
                                          onClick={() => abrirModalObservacionRapida(doc, "observar")}
                                          className="cl-b ob !py-1 !px-2 !text-[11px] inline-flex items-center gap-1"
                                          title="Observar entrega (comentario obligatorio)"
                                        >
                                          <PlatformIcon name="clipboard" className="w-3 h-3" /> Observar
                                        </button>
                                        <button
                                          type="button"
                                          onClick={() => abrirModalObservacionRapida(doc, "rechazar")}
                                          className="cl-b re !py-1 !px-2 !text-[11px] inline-flex items-center gap-1"
                                          title="Rechazar entrega (comentario obligatorio)"
                                        >
                                          <PlatformIcon name="ban" className="w-3 h-3" /> Rechazar
                                        </button>
                                        <button
                                          type="button"
                                          onClick={() => handleAccionRapidaAuditoria(doc, "no_aplica")}
                                          className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-100"
                                          title="Marcar No aplica"
                                        >
                                          No aplica
                                        </button>
                                      </>
                                    ) : (
                                      <span className="text-[11px] text-slate-400 italic">Solo lectura (RR.HH.)</span>
                                    )
                                  ) : (
                                    <span className="text-[11px] text-slate-400 italic">Cerrado</span>
                                  )}

                                  {/* Botón Ver Historial / Modal Completo */}
                                  <button
                                    type="button"
                                    onClick={() => abrirModalParaCelda(doc.sujeto_id, doc.requisito_template_id, doc)}
                                    className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 shadow-sm inline-flex items-center gap-1"
                                    title="Ver historial de versiones y auditoría"
                                  >
                                    <PlatformIcon name="book" className="w-3 h-3" /> Historial
                                  </button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Pestaña: Trazabilidad */}
          {tabActiva === "trazabilidad" && (
            <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-b border-slate-100 pb-4">
                <div>
                  <h3 className="text-base font-bold text-slate-900 flex items-center gap-2">
                    <PlatformIcon name="clock" className="pi text-slate-600" /> Registro Cronológico de Trazabilidad ({periodoActivo.nombre})
                  </h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Historial de auditoría con el responsable, la fecha y el resultado de cada entrega.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={cargarTrazabilidad}
                    className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 shadow-sm inline-flex items-center gap-1.5"
                  >
                    <PlatformIcon name="refresh" className="w-3.5 h-3.5" /> Actualizar
                  </button>
                  <button
                    type="button"
                    onClick={exportarTrazabilidadCSV}
                    className="rounded-xl bg-blue-600 px-3 py-1.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700 transition inline-flex items-center gap-1.5"
                  >
                    <PlatformIcon name="download" className="w-3.5 h-3.5" /> Exportar CSV
                  </button>
                  <button
                    type="button"
                    onClick={descargarPaqueteAuditoria}
                    className="rounded-xl bg-slate-800 px-3 py-1.5 text-xs font-bold text-white shadow-sm hover:bg-slate-900 transition inline-flex items-center gap-1.5"
                  >
                    <PlatformIcon name="package" className="w-3.5 h-3.5" /> Paquete auditoría (ZIP)
                  </button>
                </div>
              </div>

              {cargandoTrazabilidad ? (
                <div className="flex flex-col items-center justify-center p-12 text-slate-500">
                  <Spinner texto="Cargando bitácora de trazabilidad..." />
                </div>
              ) : trazabilidadEventos.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-200 p-8 text-center text-xs text-slate-400 italic">
                  No hay eventos registrados aún para este período.
                </div>
              ) : (
                <div className="rounded-xl border border-slate-200 overflow-hidden">
                  <table className="w-full text-left text-xs text-slate-600">
                    <thead className="bg-slate-50 border-b border-slate-200 text-slate-700 font-bold uppercase text-[11px]">
                      <tr>
                        <th className="px-4 py-3">Fecha y Hora</th>
                        <th className="px-4 py-3">Actor / Rol</th>
                        <th className="px-4 py-3">Acción</th>
                        <th className="px-4 py-3">Documento</th>
                        <th className="px-4 py-3">Detalle</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {trazabilidadEventos.map((ev) => (
                        <tr key={ev.id} className="hover:bg-slate-50/70 transition-colors">
                          <td className="px-4 py-3 font-mono text-[11px] text-slate-500 whitespace-nowrap">
                            {ev.fecha ? ev.fecha.replace("T", " ").slice(0, 19) : "—"}
                          </td>
                          <td className="px-4 py-3">
                            <div className="font-semibold text-slate-800">{ev.usuario_nombre}</div>
                            <div className="text-[10px] text-slate-400 font-medium">{ev.rol}</div>
                          </td>
                          <td className="px-4 py-3">
                            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-700 border border-slate-200 capitalize">
                              <span>{ev.icono}</span> {ev.accion}
                            </span>
                          </td>
                          <td className="px-4 py-3 font-medium text-slate-800">
                            {ev.documento_nombre || "—"}
                          </td>
                          <td className="px-4 py-3 text-slate-600">{ev.detalle}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Modal Compartir / Asignar RR.HH. */}
      {compartirModalAbierto && (
        <CompartirContratoModal
          abierto={compartirModalAbierto}
          onCerrar={() => setCompartirModalAbierto(false)}
          contrato={contratoRaw}
          puedeGestionar={true}
        />
      )}

      {periodoActivo && periodoActivo.id === periodoIdParaCerrar && (
        <Modal
          abierto
          titulo="Confirmar cierre del período"
          onCerrar={() => { if (!cerrandoPeriodo) setPeriodoIdParaCerrar(null); }}
          ancho="max-w-md"
        >
          <div className="space-y-4 text-sm text-slate-700">
            <p>
              El cierre de <strong>{periodoActivo.nombre}</strong> es definitivo. La nómina y los
              documentos quedarán archivados. El cierre quedará registrado en la bitácora.
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setPeriodoIdParaCerrar(null)}
                disabled={cerrandoPeriodo}
                className="rounded-xl border border-slate-200 px-3 py-2 text-xs font-semibold disabled:opacity-50"
              >
                Cancelar
              </button>
              <button
                type="button"
                onClick={confirmarCierrePeriodo}
                disabled={cerrandoPeriodo}
                className="rounded-xl bg-emerald-600 px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                {cerrandoPeriodo ? "Cerrando..." : "Confirmar cierre"}
              </button>
            </div>
          </div>
        </Modal>
      )}

      {/* Modal Rápido de Observación Obligatoria (#cl-obs, CA 11) */}
      {modalObsAbierto && docParaObservar && (
        <Modal
          abierto={modalObsAbierto}
          titulo={
            <span className="inline-flex items-center gap-1.5">
              <span>Dictamen ADC:</span>
              <PlatformIcon
                name={accionObs === "observar" ? "clipboard" : "ban"}
                className={accionObs === "observar" ? "pi text-amber-600" : "pi text-red-600"}
              />
              <span>{accionObs === "observar" ? "Observar Entrega" : "Rechazar Entrega"}</span>
            </span>
          }
          onCerrar={() => setModalObsAbierto(false)}
          ancho="max-w-lg"
        >
          <form onSubmit={confirmarObservacionRapida} className="space-y-4 text-xs">
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <span className="text-[11px] font-bold text-blue-700 uppercase">
                {docParaObservar.requisito_nombre}
              </span>
              <h4 className="text-sm font-bold text-slate-900">{docParaObservar.sujeto_nombre}</h4>
              <p className="font-mono text-slate-500">v{docParaObservar.version || 1}</p>
            </div>

            {errorObs && (
              <div className="rounded-xl border border-rose-200 bg-rose-50 p-2.5 font-medium text-rose-700 flex items-center gap-1.5">
                <PlatformIcon name="alert" className="pi text-rose-600 shrink-0" />
                <span>{errorObs}</span>
              </div>
            )}

            <div>
              <label htmlFor="cl-obs-rapido" className="block font-bold text-slate-800 mb-1">
                Motivo / Comentario Obligatorio para RR.HH. <span className="text-rose-600">*</span>
              </label>
              <textarea
                id="cl-obs-rapido"
                rows={4}
                required
                value={comentarioObs}
                onChange={(e) => setComentarioObs(e.target.value)}
                placeholder="Indique con claridad las correcciones requeridas para que el Encargado de RR.HH. subsane la entrega..."
                className="w-full rounded-xl border border-slate-300 p-3 text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-500 flex items-start gap-1">
                <PlatformIcon name="info" className="w-3.5 h-3.5 text-sky-600 shrink-0 mt-0.5" />
                <span>Esta observación será enviada de inmediato al Encargado de RR.HH. y aparecerá en su bandeja <strong>Mis pendientes</strong>.</span>
              </p>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
              <button
                type="button"
                onClick={() => setModalObsAbierto(false)}
                className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 font-semibold text-slate-700 hover:bg-slate-50 transition"
              >
                Cancelar
              </button>
              <button
                type="submit"
                disabled={cargandoAccionObs}
                className={`rounded-xl px-4 py-2 font-bold text-white shadow-sm transition disabled:opacity-50 ${
                  accionObs === "observar" ? "bg-amber-600 hover:bg-amber-700" : "bg-rose-600 hover:bg-rose-700"
                }`}
              >
                {cargandoAccionObs ? "Dictaminando..." : `Confirmar ${accionObs === "observar" ? "Observación" : "Rechazo"}`}
              </button>
            </div>
          </form>
        </Modal>
      )}

      {/* Modal Completo de Auditoría y Versiones */}
      {periodoActivo && (
        <AuditoriaModal
          abierto={modalAuditoriaAbierto && celdaSeleccionada?.periodoId === periodoActivo.id}
          onCerrar={() => setModalAuditoriaAbierto(false)}
          periodoId={periodoActivo.id}
          doc={docSeleccionado}
          sujetoNombre={sujetoSelNombre}
          sujetoRut={sujetoSelRut}
          requisitoNombre={reqSelNombre}
          onSubirDocumento={
            puedeSubirCertLab && (celdaSeleccionada?.sujetoId || docSeleccionado)
              ? handleSubirDocumento
              : undefined
          }
          onAuditar={puedeEditar && docSeleccionado ? handleAuditarDocumento : undefined}
          historial={historialAuditoria}
          periodoCerrado={periodoCerrado || !puedeSubirCertLab}
        />
      )}
    </div>
  );
}
