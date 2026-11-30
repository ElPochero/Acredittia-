"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import type {
  ActividadFila, Alerta, Contrato, Documento, Matriz, Pagina, Revision, Sujeto, PlataformaContrato
} from "@/lib/platform/tipos";
import { Chip, Modal, Paginador, SEVERIDAD_LABEL, Spinner } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import { AgregarPlataformaModal, GestionarUsuariosModal } from "@/components/platform/PlataformaModals";
import { TabRequisitosContrato } from "@/components/platform/contratos/TabRequisitosContrato";
import { TabPersonalContrato } from "@/components/platform/contratos/TabPersonalContrato";
import { TabEquiposContrato } from "@/components/platform/contratos/TabEquiposContrato";
import { TabDocumentosContrato } from "@/components/platform/contratos/TabDocumentosContrato";
import { TabDocumentosFaena } from "@/components/platform/contratos/TabDocumentosFaena";
import { TabCarpetaArranque } from "@/components/platform/contratos/TabCarpetaArranque";
import { TabEmpresaContrato } from "@/components/platform/contratos/TabEmpresaContrato";
import { TabLicenciaInternaContrato } from "@/components/platform/contratos/TabLicenciaInternaContrato";
import { CorreosContratoModal } from "@/components/platform/contratos/CorreosContratoModal";
import { ContratoLayout } from "@/components/platform/contratos/ContratoLayout";
import { TabResumen } from "@/components/platform/contratos/TabResumen";
import { TabChatContrato } from "@/components/platform/contratos/TabChatContrato";
import { TabAgentesContrato } from "@/components/platform/contratos/TabAgentesContrato";
import TabAlertasIAContrato from "@/components/platform/contratos/TabAlertasIAContrato";
import ValidationResultPanel from "@/components/platform/ValidationResultPanel";

import { Tab, TABS, slugTab, tabDesdeSlug } from "@/components/platform/contratos/ContratoTabs";


export default function ContratoDetalle() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [c, setC] = useState<Contrato | null>(null);
  const [tab, setTab] = useState<Tab>("Resumen");
  /** Pestañas ya visitadas: se quedan montadas (ocultas) para no perder su estado. */
  const [vistas, setVistas] = useState<Tab[]>(["Resumen"]);
  const [pageDocs, setPageDocs] = useState(1);
  const [pageAlertas, setPageAlertas] = useState(1);
  const [pageHist, setPageHist] = useState(1);
  const [docs, setDocs] = useState<Pagina<Documento> | null>(null);
  const [plataformas, setPlataformas] = useState<PlataformaContrato[]>([]);
  const [alertas, setAlertas] = useState<Pagina<Alerta> | null>(null);
  const [hist, setHist] = useState<Pagina<ActividadFila> | null>(null);
  const [matriz, setMatriz] = useState<Matriz | null>(null);
  const [tipoMatriz, setTipoMatriz] = useState<"personal" | "equipo">("personal");
  const [review, setReview] = useState<Revision | null>(null);
  const [subiendo, setSubiendo] = useState<{ docId: string; pct: number; texto: string } | null>(null);
  const [analizandoId, setAnalizandoId] = useState<string | null>(null);
  const [conductoresVersion, setConductoresVersion] = useState(0);
  const [showCorreosAlertas, setShowCorreosAlertas] = useState(false);
  const [cfgAlertas, setCfgAlertas] = useState<{
    anticipacion: number; frecuencia: number; faltantes: number;
  } | null>(null);
  const [guardandoCfg, setGuardandoCfg] = useState(false);
  const [recordando, setRecordando] = useState<string | null>(null);
  const reintentoRef = useRef<HTMLInputElement>(null);

  const [showAddPlataforma, setShowAddPlataforma] = useState(false);
  const [plataformaToManage, setPlataformaToManage] = useState<PlataformaContrato | null>(null);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");

  const cargar = useCallback(() => {
    Api.contratos.detalle(id).then(setC).catch((e) => setError(Api.mensajeError(e)));
  }, [id]);
  useEffect(cargar, [cargar]);

  const cargarDocs = useCallback(() => {
    Api.contratos.documentos(id, { page: pageDocs, page_size: 50 })
      .then(setDocs).catch((e) => setError(Api.mensajeError(e)));
  }, [id, pageDocs]);

  const HIST_PAGE_SIZE = 20;
  const [tipoHist, setTipoHist] = useState("");
  const [moduloHist, setModuloHist] = useState("");
  const [qHist, setQHist] = useState("");
  const [qHistDebounced, setQHistDebounced] = useState("");
  const [cargandoHist, setCargandoHist] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => {
      const next = qHist.trim();
      setQHistDebounced((prev) => {
        if (prev !== next) setPageHist(1);
        return next;
      });
    }, 300);
    return () => clearTimeout(t);
  }, [qHist]);

  // La pestaña se refleja en la URL (`?tab=…`): el enlace es compartible y un
  // recargado vuelve a la misma sección. Se lee del `window` porque la página es
  // cliente y `useSearchParams` obligaría a envolverla en un `Suspense`.
  useEffect(() => {
    const t = tabDesdeSlug(new URLSearchParams(window.location.search).get("tab"));
    if (t && t !== tab) {
      setTab(t);
      setVistas((v) => (v.includes(t) ? v : [...v, t]));
    }
    // Solo al montar: después manda el estado.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // La configuración se relee del endpoint dedicado al abrir la pestaña: la
  // ficha del contrato pudo quedar cacheada de una visita anterior.
  useEffect(() => {
    if (tab !== "Alertas IA") return;
    Api.contratos.alertasIaConfig(id)
      .then((cfg) => setCfgAlertas({
        anticipacion: cfg.alerta_anticipacion_dias,
        frecuencia: cfg.alerta_frecuencia_dias,
        faltantes: cfg.alerta_faltantes_dias,
      }))
      .catch((e) => setError(Api.mensajeError(e)));
  }, [id, tab]);

  // Cada pestaña consume su propio endpoint del contrato (§4): ya no hace falta
  // pedir /alertas o /dashboard/actividad y filtrar en el navegador.
  useEffect(() => {
    setError("");
    const fallo = (e: unknown) => setError(Api.mensajeError(e));
    Api.plataformas.listar(id).then(res => setPlataformas(res.items || [])).catch(fallo);
    if (tab === "Documentos") cargarDocs();
    if (tab === "Alertas IA") Api.contratos.alertas(id, { page: pageAlertas, page_size: 50 }).then(setAlertas).catch(fallo);
  }, [tab, id, pageAlertas, tipoMatriz, cargarDocs]);

  // Tab Historial: paginación en servidor a máximo 20 movimientos por página
  // con búsqueda (debounce), módulo y tipo.
  useEffect(() => {
    if (tab !== "Historial") return;
    let activo = true;
    setCargandoHist(true);
    Api.contratos
      .historial(id, {
        page: pageHist,
        page_size: HIST_PAGE_SIZE,
        ...(qHistDebounced ? { search: qHistDebounced } : {}),
        ...(tipoHist ? { tipo: tipoHist } : {}),
        ...(moduloHist ? { modulo: moduloHist } : {}),
      })
      .then((res) => {
        if (activo) setHist(res);
      })
      .catch((e) => {
        if (activo) setError(Api.mensajeError(e));
      })
      .finally(() => {
        if (activo) setCargandoHist(false);
      });
    return () => {
      activo = false;
    };
  }, [tab, id, pageHist, qHistDebounced, tipoHist, moduloHist]);

  /**
   * Cambio de pestaña. Las visitadas quedan montadas para no perder su estado
   * (la conversación del chat, el conductor seleccionado en Licencia Interna…)
   * y la URL se actualiza con `replaceState`: el router de Next sincroniza
   * `usePathname`/`useSearchParams` sin volver a pedir la página al servidor.
   */
  const cambiarTab = (t: Tab) => {
    setTab(t);
    setVistas((v) => (v.includes(t) ? v : [...v, t]));
    const url = new URL(window.location.href);
    url.searchParams.set("tab", slugTab(t));
    window.history.replaceState({}, "", url.toString());
  };

  /** Contenido de una pestaña ya visitada: se oculta en vez de desmontarse. */
  const panel = (t: Tab, contenido: React.ReactNode) =>
    vistas.includes(t) ? (
      <div id={`panel-${slugTab(t)}`} role="tabpanel" aria-label={t} className={tab === t ? "" : "hidden"}>
        {contenido}
      </div>
    ) : null;

  /** Subida por SAS + espera del veredicto de la IA (el doc queda `falta`). */
  const subir = async (docId: string, file: File) => {
    setError(""); setAviso("");
    setSubiendo({ docId, pct: 0, texto: "Preparando la subida…" });
    let jobId = "";
    try {
      const res = await Api.subirDocumento(docId, file, (pct, etapa) => {
        const texto = etapa === "subiendo" ? "Subiendo el archivo…"
          : etapa === "confirmando" ? "Registrando el archivo…"
          : etapa === "firmando" ? "Preparando la subida…" : "Listo";
        setSubiendo({ docId, pct, texto });
      });
      jobId = res.job_id;
      cargarDocs();
    } catch (e) {
      setError(Api.mensajeError(e));
      return;
    } finally { setSubiendo(null); }

    setAnalizandoId(docId);
    try {
      const result = await Api.esperarRevision(jobId);
      setReview(result);
      cargarDocs();
      cargar();
      
      if (result.validation_status === "RECHAZADO" || result.resultado === "con_errores") {
        toast.error("El documento fue rechazado", {
          description: result.motivo || result.hallazgos?.[0]?.mensaje || "El archivo contiene errores y ha sido descartado.",
          duration: 8000,
        });
      } else if (result.validation_status === "REQUIERE_REVISION") {
        toast.warning("El documento requiere revisión humana", {
          description: result.motivo || "Revisa las reglas marcadas en revisión.",
          duration: 7000,
        });
      } else if (result.resultado === "con_observaciones") {
        toast.warning("El documento tiene observaciones", {
          description: result.motivo || result.hallazgos?.[0]?.mensaje || "Se han detectado advertencias menores.",
          duration: 6000,
        });
      } else if (result.resultado === "validado") {
        toast.success("Documento aprobado", {
          description: "La IA ha verificado el documento exitosamente.",
        });
      }

    } catch (e) {
      if (Api.esApiError(e) && e.code === "REVISION_TIMEOUT") setAviso(e.message);
      else setError(Api.mensajeError(e));
    } finally { setAnalizandoId(null); }
  };

  const descargar = async (docId: string, archivoId: string) => {
    setError("");
    try { await Api.descargarArchivo(docId, archivoId); }
    catch (e) { setError(Api.mensajeError(e)); }
  };

  const cargarAlertas = useCallback(() => {
    Api.contratos.alertas(id, { page: pageAlertas, page_size: 50 })
      .then(setAlertas).catch((e) => setError(Api.mensajeError(e)));
  }, [id, pageAlertas]);

  /** Navega al sujeto: resuelve su tipo a demanda (personal o equipo). */
  const verSujeto = async (sujetoId: string) => {
    setError("");
    try {
      await Api.personal.detalle(sujetoId);
      router.push(`/personal/${sujetoId}`);
      return;
    } catch { /* no es trabajador, probar equipo */ }
    try {
      await Api.equipos.detalle(sujetoId);
      router.push(`/equipos/${sujetoId}`);
    } catch (e) { setError(Api.mensajeError(e)); }
  };

  const recordar = async (a: Alerta) => {
    setRecordando(a.id);
    try {
      const res = await Api.contratos.enviarMail(id as string, { plantilla: "porvencer" });
      toast.success("Recordatorio enviado", {
        description: `${res.enviados} destinatario(s) · ${a.titulo}`,
      });
    } catch (e) {
      setError(Api.mensajeError(e));
      toast.error("No se pudo enviar", { description: Api.mensajeError(e) });
    } finally {
      setRecordando(null);
    }
  };

  const marcarLeida = async (a: Alerta) => {
    try {
      await Api.alertas.editar(a.id, { leida: true });
      cargarAlertas();
    } catch (e) { setError(Api.mensajeError(e)); }
  };

  /**
   * Guarda la configuración de alertas IA del contrato (v15). El cron la lee:
   * días de anticipación del aviso, frecuencia del recordatorio y frecuencia
   * del recordatorio de documentación faltante.
   */
  const guardarCfgAlertas = async () => {
    if (!c) return;
    const cfg = cfgAlertas ?? {
      anticipacion: c.alerta_anticipacion_dias,
      frecuencia: c.alerta_frecuencia_dias,
      faltantes: c.alerta_faltantes_dias,
    };
    if (cfg.anticipacion < 1 || cfg.anticipacion > 180) {
      toast.error("Anticipación inválida", {
        description: "Debe estar entre 1 y 180 días.",
      });
      return;
    }
    setGuardandoCfg(true);
    try {
      const guardado = await Api.contratos.guardarAlertasIa(id as string, {
        alerta_anticipacion_dias: cfg.anticipacion,
        alerta_frecuencia_dias: cfg.frecuencia,
        alerta_faltantes_dias: cfg.faltantes,
      });
      setC((prev) => (prev ? { ...prev, ...guardado } : prev));
      setCfgAlertas(null);
      toast.success("Configuración de alertas guardada");
    } catch (e) {
      toast.error("No se pudo guardar", { description: Api.mensajeError(e) });
    } finally {
      setGuardandoCfg(false);
    }
  };

  const handleDeletePlataforma = async (pid: string) => {
    if (!confirm('¿Estás seguro de que deseas desvincular esta plataforma de este contrato?')) return;
    try {
      await Api.plataformas.eliminar(id as string, pid);
      setPlataformas(prev => prev.filter(p => p.id !== pid));
    } catch (e: any) {
      alert('Error al eliminar plataforma: ' + e.message);
    }
  };

  if (!c) return error ? <p className="p-6 text-red-600">{error}</p> : <Spinner />;

  const pct = c.stats?.cumplimiento_pct || 0;
  const vigente = pct >= 70;
  const cfgA = cfgAlertas ?? {
    anticipacion: c.alerta_anticipacion_dias,
    frecuencia: c.alerta_frecuencia_dias,
    faltantes: c.alerta_faltantes_dias,
  };
  const cfgInvalida = cfgA.anticipacion < 1 || cfgA.anticipacion > 180;
  const cfgSinGuardar = !!cfgAlertas && (
    cfgA.anticipacion !== c.alerta_anticipacion_dias ||
    cfgA.frecuencia !== c.alerta_frecuencia_dias ||
    cfgA.faltantes !== c.alerta_faltantes_dias
  );

  return (
    <ContratoLayout
      contrato={c}
      plataformas={plataformas}
      vigente={vigente}
      onDeletePlataforma={handleDeletePlataforma}
      onAddPlataforma={() => setShowAddPlataforma(true)}
      onManagePlataforma={setPlataformaToManage}
      onRefreshPlataformas={() => Api.plataformas.listar(id).then(res => setPlataformas(res.items || []))}
      onContratoActualizado={(nuevo) => setC(nuevo)}
      tabActual={tab}
      onTabChange={cambiarTab}
    >
      {error && <p className="rounded-lg bg-red-50 px-4 py-2 text-sm text-red-700 mb-4">{error}</p>}
      {aviso && (
        <p className="rounded-lg bg-sky-50 px-4 py-2 text-sm text-sky-800 mb-4 flex items-center gap-2">
          <PlatformIcon name="info" className="pi text-sky-600 shrink-0" />
          <span>{aviso}</span>
        </p>
      )}

      {panel("Resumen", (
        <TabResumen
          contrato={c}
          cambiarTab={cambiarTab}
          plataformas={plataformas}
          onRefreshPlataformas={() => Api.plataformas.listar(id).then(res => setPlataformas(res.items || []))}
        />
      ))}

      {panel("Chat", (
        <TabChatContrato contrato={c} />
      ))}

      {panel("Documentos", (
        <TabDocumentosContrato
          contrato={c}
          plataformas={plataformas}
          onSubir={subir}
          subiendo={subiendo}
          analizandoId={analizandoId}
        />
      ))}

      {panel("Empresa", (
        <TabEmpresaContrato contrato={c} onSubir={subir} subiendo={subiendo} analizandoId={analizandoId} />
      ))}

      {panel("Personal", (
        <TabPersonalContrato
          contrato={c}
          plataformas={plataformas}
          onConductoresChange={() => setConductoresVersion((v) => v + 1)}
        />
      ))}
      {panel("Vehículos / Equipos", (
        <TabEquiposContrato contrato={c} plataformas={plataformas} />
      ))}

      {panel("Agentes", (
        <TabAgentesContrato contrato={c} />
      ))}

      {panel("Alertas IA", c ? (
        <TabAlertasIAContrato
          contrato={c}
          onContratoActualizado={(nuevo) => setC(nuevo)}
          onVerCorreos={() => setShowCorreosAlertas(true)}
          alertasActivasNode={
            <div className="space-y-2">
              {Api.items(alertas).length === 0 && (
                <p className="text-sm text-slate-500">Sin alertas para este contrato.</p>
              )}
              {Api.items(alertas).map((a) => (
                <div key={a.id} className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm flex-wrap">
                  <Chip estado={a.severidad} texto={SEVERIDAD_LABEL[a.severidad]} />
                  <div className="text-sm flex-1 min-w-[200px]"><b>{a.titulo}</b><div className="text-slate-500">{a.descripcion}</div></div>
                  <Chip estado={a.estado} />
                  <div className="flex items-center gap-1.5 ml-auto">
                    {a.documento_id && (
                      <button onClick={() => cambiarTab("Documentos")} className="h-7 px-2.5 rounded-lg border border-slate-200 text-[0.72rem] font-bold text-blue-700 hover:bg-blue-50 inline-flex items-center gap-1" title="Ver el documento en el tab Documentos">
                        <PlatformIcon name="file" className="w-3.5 h-3.5" /> Documento
                      </button>
                    )}
                    {a.sujeto_id && (
                      <button onClick={() => verSujeto(a.sujeto_id!)} className="h-7 px-2.5 rounded-lg border border-slate-200 text-[0.72rem] font-bold text-blue-700 hover:bg-blue-50 inline-flex items-center gap-1" title="Abrir la ficha del trabajador o equipo">
                        <PlatformIcon name="user" className="w-3.5 h-3.5" /> Sujeto
                      </button>
                    )}
                    <button
                      onClick={() => recordar(a)}
                      disabled={recordando === a.id}
                      className="h-7 px-2.5 rounded-lg border border-slate-200 text-[0.72rem] font-bold text-slate-600 hover:bg-slate-50 disabled:opacity-50 inline-flex items-center gap-1"
                      title="Enviar recordatorio por correo a los responsables"
                    >
                      {recordando === a.id ? "Enviando..." : (
                        <>
                          <PlatformIcon name="clock" className="w-3.5 h-3.5 text-amber-600" /> Recordar
                        </>
                      )}
                    </button>
                    {!a.leida && (
                      <button onClick={() => marcarLeida(a)} className="h-7 px-2.5 rounded-lg border border-slate-200 text-[0.72rem] font-bold text-slate-600 hover:bg-slate-50 inline-flex items-center gap-1" title="Marcar como leída">
                        <PlatformIcon name="check" className="w-3.5 h-3.5 text-emerald-600" /> Leída
                      </button>
                    )}
                  </div>
                </div>
              ))}
              {alertas && <Paginador page={alertas.page} totalPaginas={alertas.total_pages} total={alertas.total} etiqueta="alertas" onPagina={setPageAlertas} />}
              <CorreosContratoModal abierto={showCorreosAlertas} onCerrar={() => setShowCorreosAlertas(false)} contrato={c} />
            </div>
          }
        />
      ) : null)}
      {panel("Requisitos", (
        <TabRequisitosContrato contrato={c} plataformas={plataformas} onCambio={cargar} />
      ))}

      {panel("Licencia Interna", (
        <TabLicenciaInternaContrato
          contrato={c}
          cambiarTab={cambiarTab}
          onSubir={subir}
          subiendo={subiendo}
          analizandoId={analizandoId}
          refreshKey={conductoresVersion}
        />
      ))}

      {panel("Historial", (
        <div>
          <div className="mb-3.5">
            <h3 className="text-[#1E293B] text-[0.95rem] font-bold m-0">Historial del contrato</h3>
            <p className="text-[0.78rem] text-slate-500 mt-0.5 mb-0">Registro de todas las actividades y cambios realizados en este contrato.</p>
          </div>
          <div className="view-filters">
            <input
              aria-label="Buscar en historial del contrato"
              className="view-search"
              placeholder="Buscar por actividad, usuario o detalle..."
              value={qHist}
              onChange={(e) => setQHist(e.target.value)}
            />
            <select
              className="view-select"
              aria-label="Tipo de actividad"
              value={tipoHist}
              onChange={(e) => { setTipoHist(e.target.value); setPageHist(1); }}
            >
              <option value="">Tipo de actividad: Todas</option>
              <option value="creacion">Creación</option>
              <option value="actualizacion">Actualización</option>
              <option value="subida_documento">Subida de documento</option>
              <option value="asignacion">Asignación</option>
              <option value="alerta_ia">Alerta IA</option>
              <option value="visualizacion">Visualización</option>
              <option value="comentario">Comentario</option>
            </select>
            <select
              className="view-select"
              aria-label="Módulo"
              value={moduloHist}
              onChange={(e) => { setModuloHist(e.target.value); setPageHist(1); }}
            >
              <option value="">Módulo: Todos</option>
              <option value="contrato">Contrato</option>
              <option value="documentos">Documentos</option>
              <option value="personal">Personal</option>
              <option value="equipos">Equipos</option>
              <option value="alertas">Alertas</option>
              <option value="requisitos">Requisitos</option>
              <option value="reportes">Reportes</option>
            </select>
            {(qHist.trim() || tipoHist || moduloHist) && (
              <button
                type="button"
                onClick={() => {
                  setQHist("");
                  setQHistDebounced("");
                  setTipoHist("");
                  setModuloHist("");
                  setPageHist(1);
                }}
                className="px-3 py-2 rounded-[10px] border border-slate-200 bg-slate-50 text-[0.78rem] font-semibold text-slate-600 hover:bg-slate-100 transition-colors"
              >
                Limpiar
              </button>
            )}
          </div>
          <TablaHistorial
            filas={Api.items(hist)}
            cargando={cargandoHist && !hist}
            page={hist?.page ?? pageHist}
            pageSize={HIST_PAGE_SIZE}
            total={hist?.total ?? 0}
            totalPages={hist?.total_pages ?? 1}
            actualizando={cargandoHist}
            onPagina={setPageHist}
          />
        </div>
      ))}

      {panel("Documentos Faena", (
        <TabDocumentosFaena
          contrato={c}
          onVerEquipo={() => cambiarTab("Vehículos / Equipos")}
          onSubir={subir}
          subiendo={subiendo}
          analizandoId={analizandoId}
        />
      ))}

      {panel("Carpeta de Arranque", (
        <TabCarpetaArranque
          contrato={c}
          onSubir={subir}
          subiendo={subiendo}
          analizandoId={analizandoId}
        />
      ))}

      <Modal abierto={!!review} titulo="Revisión IA" onCerrar={() => setReview(null)} ancho="max-w-2xl">
        <input
          ref={reintentoRef}
          type="file"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            const docId = review?.documento_id;
            e.target.value = "";
            if (!file || !docId) return;
            setReview(null);
            subir(docId, file);
          }}
        />
        {review && (
          <div className="space-y-4">
            {review.status === "failed" ? (
              <div className="space-y-2">
                <Chip estado="failed" texto="La revisión falló" />
                {review.error && (
                  <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-600 border border-red-200 font-medium">
                    Detalle del error: {review.error}
                  </p>
                )}
              </div>
            ) : (
              <ValidationResultPanel review={review} />
            )}
            {review.accion_aplicada && (
              <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">
                Acción aplicada: {review.accion_aplicada}
              </p>
            )}
            <div className="flex gap-2">
              <button className="btn-outline flex-1 justify-center" onClick={() => setReview(null)}>Entendido</button>
              {(review.resultado === "con_errores" || review.validation_status === "RECHAZADO") && review.documento_id && (
                <button className="btn-primary flex-1 justify-center" onClick={() => reintentoRef.current?.click()}>
                  Subir documento corregido
                </button>
              )}
            </div>
          </div>
        )}
      </Modal>

      <AgregarPlataformaModal
        abierto={showAddPlataforma}
        onCerrar={() => setShowAddPlataforma(false)}
        contratoId={id}
        onAgregada={() => Api.plataformas.listar(id).then(res => setPlataformas(res.items || []))}
      />
      
      <GestionarUsuariosModal
        plataforma={plataformaToManage}
        contratoId={id}
        onCerrar={() => {
          setPlataformaToManage(null);
          Api.plataformas.listar(id).then(res => setPlataformas(res.items || []));
        }}
      />
    </ContratoLayout>
  );
}

/**
 * Historial del contrato estilo referencia: tabla con tipo, módulo,
 * descripción, usuario y plataforma.
 */
const TIPO_HIST: Record<string, { lbl: string; fondo: string; color: string }> = {
  creacion: { lbl: "Creación", fondo: "#dcfce7", color: "#166534" },
  actualizacion: { lbl: "Actualización", fondo: "#dbeafe", color: "#1e40af" },
  subida_documento: { lbl: "Subida de documento", fondo: "#f3e8ff", color: "#6b21a8" },
  asignacion: { lbl: "Asignación", fondo: "#fef9c3", color: "#854d0e" },
  alerta_ia: { lbl: "Alerta IA", fondo: "#fee2e2", color: "#b91c1c" },
  visualizacion: { lbl: "Visualización", fondo: "#f0fdf4", color: "#166534" },
  comentario: { lbl: "Comentario", fondo: "#fff7ed", color: "#9a3412" },
};

function paginasVentana(actual: number, totalPaginas: number): (number | "...")[] {
  if (totalPaginas <= 7) return Array.from({ length: totalPaginas }, (_, i) => i + 1);
  const res: (number | "...")[] = [1];
  const ini = Math.max(2, actual - 1);
  const fin = Math.min(totalPaginas - 1, actual + 1);
  if (ini > 2) res.push("...");
  for (let p = ini; p <= fin; p++) res.push(p);
  if (fin < totalPaginas - 1) res.push("...");
  res.push(totalPaginas);
  return res;
}

function TablaHistorial({
  filas,
  cargando,
  page,
  pageSize,
  total,
  totalPages,
  actualizando,
  onPagina,
}: {
  filas: ActividadFila[];
  cargando: boolean;
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
  actualizando: boolean;
  onPagina: (p: number) => void;
}) {
  const desde = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const hasta = total === 0 ? 0 : Math.min(total, (page - 1) * pageSize + filas.length);
  const paginas = paginasVentana(page, Math.max(1, totalPages));

  return (
    <div className="bg-white border border-slate-200 rounded-[12px] shadow-sm overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[860px] border-collapse">
          <thead>
            <tr className="bg-slate-50 border-b border-slate-200 text-left text-[0.68rem] text-slate-500 font-bold uppercase tracking-wider">
              <th className="py-3 px-4">Fecha y hora</th>
              <th className="py-3 px-4">Tipo de actividad</th>
              <th className="py-3 px-4">Módulo</th>
              <th className="py-3 px-4">Descripción</th>
              <th className="py-3 px-4">Usuario</th>
              <th className="py-3 px-4">Plataforma</th>
            </tr>
          </thead>
          <tbody>
            {cargando ? (
              <tr><td colSpan={6} className="p-8 text-center text-slate-400 text-[0.85rem]">Cargando historial...</td></tr>
            ) : filas.length === 0 ? (
              <tr><td colSpan={6} className="p-8 text-center text-slate-400 text-[0.85rem]">Sin actividad registrada para estos filtros.</td></tr>
            ) : (
              filas.map((h) => {
                const t = TIPO_HIST[h.tipo] || { lbl: h.tipo, fondo: "#f1f5f9", color: "#475569" };
                return (
                  <tr key={h.id} className="border-b border-slate-100 last:border-b-0 hover:bg-slate-50 transition-colors">
                    <td className="py-3 px-4 text-[0.78rem] text-slate-500 whitespace-nowrap">
                      {new Date(h.created_at).toLocaleString("es-CL")}
                    </td>
                    <td className="py-3 px-4">
                      <span className="inline-block text-[0.68rem] font-bold px-2 py-0.5 rounded-lg whitespace-nowrap" style={{ backgroundColor: t.fondo, color: t.color }}>
                        {t.lbl}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-[0.8rem] text-slate-500 capitalize">{h.modulo}</td>
                    <td className="py-3 px-4 text-[0.8rem] text-slate-800">{h.descripcion}</td>
                    <td className="py-3 px-4 text-[0.78rem] text-slate-700">{h.usuario?.nombre || "—"}</td>
                    <td className="py-3 px-4 text-[0.78rem] text-slate-500">{h.plataforma || "—"}</td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      <div className="tfoot flex flex-wrap items-center justify-between gap-3 bg-slate-50 border-t border-slate-200 px-4 py-3 text-[0.78rem] text-slate-600">
        <span>
          {total === 0
            ? "Mostrando 0 de 0 movimientos"
            : `Mostrando ${desde}–${hasta} de ${total} movimientos`}
        </span>
        {totalPages > 1 && (
          <nav aria-label="Paginación de historial" className="flex items-center gap-1 flex-wrap">
            <button
              type="button"
              disabled={page <= 1 || actualizando}
              onClick={() => onPagina(Math.max(1, page - 1))}
              className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >
              Anterior
            </button>
            {paginas.map((item, idx) =>
              item === "..." ? (
                <span key={`el-${idx}`} className="px-1.5 text-slate-400 select-none">…</span>
              ) : (
                <button
                  key={item}
                  type="button"
                  disabled={actualizando}
                  aria-current={item === page ? "page" : undefined}
                  onClick={() => onPagina(item)}
                  className={`min-w-[30px] px-2 py-1 rounded-lg text-xs font-bold border transition-colors ${
                    item === page
                      ? "bg-[#3D62F5] text-white border-[#3D62F5] shadow-sm"
                      : "bg-white text-slate-600 border-slate-200 hover:bg-slate-100"
                  }`}
                >
                  {item}
                </button>
              )
            )}
            <button
              type="button"
              disabled={page >= totalPages || actualizando}
              onClick={() => onPagina(Math.min(totalPages, page + 1))}
              className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >
              Siguiente
            </button>
          </nav>
        )}
      </div>
    </div>
  );
}

/**
 * Matriz de cumplimiento sujeto × requisito.
 * sujeto, indexadas por `col`. El hueco se pinta «—», que no es lo mismo que
 * `falta`. Las columnas son las de los sujetos de la página, así que pueden
 * cambiar al paginar.
 */
function TablaMatriz({ matriz, onPagina }: { matriz: Matriz; onPagina: (p: number) => void }) {
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
        <table className="tabla">
          <thead>
            <tr>
              <th className="sticky left-0 bg-slate-50">Sujeto</th>
              <th>%</th>
              {matriz.columnas.map((col, i) => (
                <th key={i} className="whitespace-nowrap text-xs">
                  {col.titulo}{col.obligatorio ? "" : " (opc.)"}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {matriz.filas.map((f) => {
              const porCol = new Map(f.celdas.map((c) => [c.col, c]));
              return (
                <tr key={f.sujeto_id}>
                  <td className="sticky left-0 bg-white">
                    <div className="font-medium">{f.nombre}</div>
                    <div className="text-xs text-slate-500">{f.rut ?? ""} {f.cargo ?? ""}</div>
                  </td>
                  <td className="font-bold">{f.cumplimiento_pct}%</td>
                  {matriz.columnas.map((_, i) => {
                    const celda = porCol.get(i);
                    if (!celda) return <td key={i} className="text-center text-slate-300">—</td>;
                    return (
                      <td key={i} className="text-center">
                        <Chip estado={celda.estado_calc} texto={celda.vence ?? undefined} />
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
        {matriz.filas.length === 0 && <p className="p-4 text-sm text-slate-500">Sin sujetos para esta matriz.</p>}
      </div>
      <Paginador page={matriz.page} totalPaginas={matriz.total_pages} total={matriz.total_filas}
        etiqueta="filas" onPagina={onPagina} />
    </div>
  );
}
