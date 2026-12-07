"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { toast } from "sonner";

import * as Api from "@/lib/platform/cliente";

import type {

  Archivo,

  Documento,

  Ejemplo,

  EstadoJob,

  Revision,

  SujetoDetalle,
  EventoCalendario,
} from "@/lib/platform/tipos";

import { Barra, Chip, Modal, Spinner } from "@/components/shared/ui";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";
import { ExportarDocumentosModal } from "./ExportarDocumentosModal";
import { AgendarExamenModal } from "./AgendarExamenModal";
import ValidationResultPanel from "./ValidationResultPanel";



/**

 * Expediente de un trabajador o de un equipo.

 *

 * Concentra el flujo nuevo de archivos (§6 de RUPTURAS): la subida son tres

 * pasos con SAS y la revisión IA es asíncrona, así que tras subir el documento

 * sigue en `falta` y hay que sondear el job antes de saber el veredicto. La

 * pantalla lo refleja con dos estados distintos: «Subiendo» y «Analizando».

 */

const ICONO_HALLAZGO: Record<string, PlatformIconName> = {
  error: "ban",
  warning: "alert",
  info: "checkCircle",
};



type Subiendo = { docId: string; pct: number; texto: string };

type Analizando = { docId: string; titulo: string; status: EstadoJob };



function FilaDoc({

  doc,

  subiendo,

  analizando,

  reusableSource,

  onSubir,

  onQuitarArchivo,

  onEjemplo,

  onDescargar,

  onReutilizar,

  onDesvincular,

  onCambiarEstadoPlataforma,

  onVerRevision,

}: {

  doc: Documento;

  subiendo: Subiendo | null;

  analizando: boolean;

  reusableSource?: {

    doc_origen_id: string;

    doc_destino_id: string | null;

    titulo: string;

    contrato_origen_nombre: string;

    vence: string | null;

  };

  onSubir: (d: Documento, f: File) => void;

  onQuitarArchivo: (d: Documento, a: Archivo) => void;

  onEjemplo: (clave: string) => void;

  onDescargar: (d: Documento, a: Archivo) => void;

  onReutilizar: (d: Documento, origenDocId: string) => void;

  onDesvincular: (d: Documento) => void;

  onCambiarEstadoPlataforma?: (d: Documento, estado: "sin_subir" | "subido") => void;

  onVerRevision?: (d: Documento, reviewId: string) => void;

}) {

  const inputRef = useRef<HTMLInputElement>(null);

  const ocupado = !!subiendo || analizando;

  

  const isOk = doc.estado_calc === 'ok';

  const borderColor = isOk ? 'border-emerald-400' : 'border-red-400';

  const iconBg = isOk ? 'bg-emerald-500' : 'bg-red-500';

  const iconColor = isOk ? 'text-emerald-500' : 'text-slate-400';

  

  return (

    <div className={`flex flex-col bg-white border border-slate-200 rounded-lg shadow-sm overflow-hidden border-l-4 ${borderColor}`}>

      <div className="p-4 pl-3 pb-3">

        <div className="flex items-start gap-3">

          <div className={`mt-0.5 w-4 h-4 rounded-full ${iconBg} text-white flex items-center justify-center shrink-0`}>

            {isOk ? (

              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>

            ) : (

              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>

            )}

          </div>

          

          <div className="flex-1 min-w-0">

            <div className="flex items-center gap-2 mb-1 flex-wrap">

              <span className="text-[0.75rem] font-bold text-slate-800">

                {doc.titulo}

              </span>

              {doc.obligatorio ? (

                <span className="px-1.5 py-0.5 rounded text-[0.55rem] font-bold bg-red-50 text-red-600 border border-red-100 uppercase tracking-wider">Obligatorio</span>

              ) : (

                <span className="px-1.5 py-0.5 rounded text-[0.55rem] font-bold bg-slate-100 text-slate-500 border border-slate-200 uppercase tracking-wider">Opcional</span>

              )}

              {doc.plataforma && (

                <span className="text-[0.55rem] font-bold text-blue-600 bg-blue-50 border border-blue-100 px-1.5 py-0.5 rounded italic uppercase tracking-wider">

                  {doc.plataforma.toUpperCase() === 'SIGA' ? (

                    <span className="flex items-center gap-0.5"><span className="text-blue-400">((•))</span> SIGA</span>

                  ) : doc.plataforma}

                </span>

              )}

            </div>

            

            {doc.vence ? (

              <div className="text-[0.65rem] flex items-center gap-1 mt-1 mb-3">

                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={iconColor}><polyline points="20 6 9 17 4 12"></polyline></svg>

                <span className={iconColor}>Vigente hasta {doc.vence}</span>

              </div>

            ) : (

              <div className="text-[0.65rem] flex items-center gap-1 mt-1 mb-3 text-slate-400">

                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>

                <span>Sin fecha de vencimiento registrada</span>

              </div>

            )}

            

            <div className="flex flex-wrap items-center gap-2 mt-1">

              <button 

                onClick={() => inputRef.current?.click()}

                disabled={ocupado}

                className="h-[26px] px-3 bg-[#EEF2FF] text-blue-700 rounded-md text-[0.65rem] font-bold hover:bg-[#E0E7FF] transition-colors flex items-center justify-center gap-1.5 shadow-sm"

              >

                <PlatformIcon name="clip" className="w-3.5 h-3.5" /> Subir documento

              </button>

              

              {doc.archivos?.map((archivo) => (
                <div key={archivo.id} className="flex flex-wrap items-center gap-2">
                  <div title={archivo.filename} className="h-[26px] max-w-full px-2.5 bg-slate-100 border border-slate-200 text-slate-600 rounded-md text-[0.65rem] font-medium flex items-center gap-1.5">
                    <PlatformIcon name="file" className="w-3.5 h-3.5 text-slate-500 shrink-0" />
                    <span className="max-w-[12rem] truncate">{archivo.filename}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => onDescargar(doc, archivo)}
                    aria-label={`Ver documento ${archivo.filename}`}
                    className="h-[26px] px-2.5 border border-blue-200 text-blue-600 rounded-md text-[0.65rem] font-bold hover:bg-blue-50 transition-colors flex items-center justify-center"
                  >
                    Ver documento
                  </button>
                  {archivo.ia_review_id && onVerRevision && (
                    <button
                      type="button"
                      onClick={() => onVerRevision(doc, archivo.ia_review_id!)}
                      aria-label={`Revisión IA de ${archivo.filename}`}
                      className="h-[26px] px-2.5 border border-indigo-200 bg-indigo-50 text-indigo-700 rounded-md text-[0.65rem] font-bold hover:bg-indigo-100 transition-colors flex items-center justify-center gap-1"
                    >
                      <PlatformIcon name="bot" className="w-3.5 h-3.5" /> Revisión IA
                    </button>
                  )}
                  {!doc.reutilizado_de && (
                    <button
                      type="button"
                      onClick={() => onQuitarArchivo(doc, archivo)}
                      aria-label={`Quitar ${archivo.filename}`}
                      className="text-[0.65rem] font-bold text-red-500 hover:text-red-600 px-1 cursor-pointer"
                    >
                      Quitar
                    </button>
                  )}
                </div>
              ))}
              {doc.reutilizado_de && !!doc.archivos?.length && (
                <button
                  type="button"
                  onClick={() => onDesvincular(doc)}
                  className="text-[0.65rem] font-bold text-red-500 hover:text-red-600 px-1 cursor-pointer"
                >
                  Desvincular documento
                </button>
              )}

              

              <div
                className={`h-[26px] border rounded-md text-[0.6rem] font-medium flex items-center overflow-hidden ml-auto transition-colors ${
                  doc.estado_plataforma === "subido"
                    ? "border-[#86efac] bg-[#f0fdf4]"
                    : "border-slate-200 bg-white"
                }`}
              >
                <span
                  className={`px-2 h-full flex items-center border-r uppercase tracking-wide text-[0.55rem] font-bold ${
                    doc.estado_plataforma === "subido"
                      ? "bg-[#dcfce7] text-[#166534] border-[#86efac]"
                      : "bg-slate-100 text-slate-500 border-slate-200"
                  }`}
                >
                  {doc.plataforma || "Plataforma"}:
                </span>
                <select
                  value={doc.estado_plataforma === "subido" ? "subido" : "sin_subir"}
                  onChange={(e) =>
                    onCambiarEstadoPlataforma?.(
                      doc,
                      e.target.value as "sin_subir" | "subido"
                    )
                  }
                  className={`h-full px-2 outline-none font-semibold cursor-pointer appearance-none pr-6 relative bg-[length:12px] bg-no-repeat bg-[right_6px_center] ${
                    doc.estado_plataforma === "subido"
                      ? "text-[#166534] bg-[#f0fdf4] hover:bg-[#dcfce7]"
                      : "text-slate-600 bg-white hover:bg-slate-50"
                  }`}
                  style={{
                    backgroundImage: `url('data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIyNCIgaGVpZ2h0PSIyNCIgdmlld0JveD0iMCAwIDI0IDI0IiBmaWxsPSJub25lIiBzdHJva2U9IiM5NDkzYjgiIHN0cm9rZS13aWR0aD0iMiIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48cG9seWxpbmUgcG9pbnRzPSI2IDkgMTIgMTUgMTggOSI+PC9wb2x5bGluZT48L3N2Zz4=')`,
                  }}
                >
                  <option value="sin_subir">Sin subir</option>
                  <option value="subido">Subido</option>
                </select>
              </div>

            </div>



            {doc.reutilizado_de ? (

              <div className="mt-2 text-[0.72rem] text-[#166534] bg-[#f0fdf4] border border-dashed border-[#86efac] rounded-lg px-2.5 py-1.5 flex items-center justify-between gap-2 flex-wrap">

                <span className="flex items-center gap-1.5 font-medium">

                  <PlatformIcon name="recycle" className="w-3.5 h-3.5 text-emerald-700 shrink-0" />

                  <span>

                    Reutilizado de <b>{doc.reutilizado_de.contrato_nombre || "otra acreditación"}</b>

                    {doc.reutilizado_de.vence ? ` (vence ${doc.reutilizado_de.vence})` : ""}

                  </span>

                </span>

                <button

                  type="button"

                  onClick={() => onDesvincular(doc)}

                  className="text-[0.7rem] font-bold text-red-600 hover:text-red-700 underline cursor-pointer"

                >

                  Quitar

                </button>

              </div>

            ) : !isOk && reusableSource ? (

              <div className="mt-2 text-[0.72rem] text-emerald-800 bg-emerald-50/70 border border-emerald-200 rounded-lg px-2.5 py-1.5 flex items-center justify-between gap-2 flex-wrap">

                <span className="flex items-center gap-1.5">

                  <PlatformIcon name="recycle" className="w-3.5 h-3.5 text-emerald-700 shrink-0" />

                  <span>

                    Ya subido en <b>{reusableSource.contrato_origen_nombre}</b>

                    {reusableSource.vence ? ` · Vence ${reusableSource.vence}` : " · Sin vencimiento"}

                  </span>

                </span>

                <button

                  type="button"

                  onClick={() => onReutilizar(doc, reusableSource.doc_origen_id)}

                  className="h-[22px] px-2.5 bg-[#16A34A] hover:bg-[#15803d] text-white rounded text-[0.65rem] font-bold transition-colors cursor-pointer flex items-center gap-1 shadow-sm"

                >

                  Usar de {reusableSource.contrato_origen_nombre}

                </button>

              </div>

            ) : null}

            

            {subiendo && (

              <div className="mt-3 max-w-xs">

                <Barra pct={subiendo.pct} texto={subiendo.texto} />

              </div>

            )}

            {analizando && (

              <div className="mt-2 text-xs font-medium text-sky-700 bg-sky-50 p-2 rounded-md border border-sky-100 flex items-center gap-2">

                <PlatformIcon name="bot" className="w-4 h-4 text-sky-600 shrink-0" /> Analizando el documento con IA…

              </div>

            )}

          </div>

        </div>

      </div>

      <input

        ref={inputRef}

        type="file"

        accept=".pdf,.jpg,.jpeg,.png"

        className="hidden"

        onChange={(e) => {

          const f = e.target.files?.[0];

          if (f) onSubir(doc, f);

          e.target.value = "";

        }}

      />

    </div>
  );

}



export default function SubjectDetail({

  tipo,

  id,

  contratoIdContext,

  onBack,

}: {

  tipo: "personal" | "equipos";

  id: string;

  contratoIdContext?: string;

  onBack?: () => void;

}) {

  const [data, setData] = useState<SujetoDetalle | null>(null);

  const [subiendo, setSubiendo] = useState<Subiendo | null>(null);

  const [analizando, setAnalizando] = useState<Analizando | null>(null);

  const [review, setReview] = useState<{ doc: string; r: Revision } | null>(

    null,

  );

  const [ejemplo, setEjemplo] = useState<Ejemplo | null>(null);
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const [eventoActivo, setEventoActivo] = useState<EventoCalendario | null>(null);
  const [showAgendarModal, setShowAgendarModal] = useState(false);

  const cambiarEstadoPlataforma = async (
    d: Documento,
    estado: "sin_subir" | "subido"
  ) => {
    try {
      await Api.documentos.editar(d.id, { estado_plataforma: estado });
      toast.success(
        `Documento marcado como ${estado === "subido" ? "Subido" : "Sin subir"}`
      );
      cargar();
    } catch (e: any) {
      toast.error(e.message || "Error al actualizar estado en plataforma");
    }
  };

  const [error, setError] = useState("");

  const [aviso, setAviso] = useState("");

  const [reutilizando, setReutilizando] = useState(false);

  const [verTodosReutilizables, setVerTodosReutilizables] = useState(false);



  const onReutilizar = async (doc: Documento, docOrigenId: string) => {

    try {

      setReutilizando(true);

      await Api.documentos.reutilizar(doc.id, docOrigenId);

      toast.success("Documento reutilizado", {

        description: "Se cargó el archivo vigente desde otra acreditación.",

      });

      cargar();

    } catch (e) {

      toast.error("Error al reutilizar", {

        description: Api.mensajeError(e),

      });

    } finally {

      setReutilizando(false);

    }

  };



  const onDesvincular = async (doc: Documento) => {

    try {

      setReutilizando(true);

      await Api.documentos.desvincular(doc.id);

      toast.success("Documento desvinculado", {

        description: "Se restableció a pendiente sin afectar el contrato origen.",

      });

      cargar();

    } catch (e) {

      toast.error("Error al desvincular", {

        description: Api.mensajeError(e),

      });

    } finally {

      setReutilizando(false);

    }

  };



  const onReutilizarTodos = async () => {

    try {

      setReutilizando(true);

      const fn = tipo === "personal" ? Api.personal.reutilizarVigentes : Api.equipos.reutilizarVigentes;

      const res = await fn(id);

      if (res.reutilizados > 0) {

        toast.success(`Se reutilizaron ${res.reutilizados} documento(s) vigentes`);

      } else {

        toast.info("No hay documentos vigentes adicionales para reutilizar");

      }

      cargar();

    } catch (e) {

      toast.error("Error al reutilizar vigentes", {

        description: Api.mensajeError(e),

      });

    } finally {

      setReutilizando(false);

    }

  };



  const cargar = useCallback(() => {
    const pedir =
      tipo === "personal" ? Api.personal.detalle : Api.equipos.detalle;

    pedir(id)
      .then(setData)
      .catch((e) => setError(Api.mensajeError(e)));

    if (tipo === "personal") {
      Api.calendario
        .activoDeSujeto(id)
        .then((res) => setEventoActivo(res?.activo || null))
        .catch(() => setEventoActivo(null));
    }
  }, [tipo, id]);

  useEffect(cargar, [cargar]);



  /**

   * Sube el archivo y espera el veredicto de la IA.

   *

   * El documento sigue en `falta` en la respuesta de la subida: se recarga el

   * expediente dos veces, una al confirmar el archivo y otra cuando el job

   * termina y ya se aplicó la acción (marcar ok, autocompletar el vencimiento).

   */

  const subir = async (doc: Documento, file: File) => {

    setError("");

    setAviso("");

    setSubiendo({ docId: doc.id, pct: 0, texto: "Preparando la subida…" });

    let jobId = "";

    try {

      const res = await Api.subirDocumento(doc.id, file, (pct, etapa) => {

        const texto =

          etapa === "firmando"

            ? "Preparando la subida…"

            : etapa === "subiendo"

              ? "Subiendo el archivo…"

              : etapa === "confirmando"

                ? "Registrando el archivo…"

                : "Listo";

        setSubiendo({ docId: doc.id, pct, texto });

      });

      jobId = res.job_id;

      toast.success("Documento subido", {

        description: `${file.name} quedó registrado en el expediente.`,

      });

      cargar();

    } catch (e) {

      toast.error("No se pudo subir el documento", {

        description: Api.mensajeError(e),

      });

      setError(Api.mensajeError(e));

      return;

    } finally {

      setSubiendo(null);

    }



    setAnalizando({ docId: doc.id, titulo: doc.titulo, status: "queued" });

    try {

      const r = await Api.esperarRevision(jobId, {

        onEstado: (parcial) =>

          setAnalizando({

            docId: doc.id,

            titulo: doc.titulo,

            status: parcial.status,

          }),

      });

      setReview({ doc: doc.titulo, r });

      cargar();

    } catch (e) {

      // El job sigue vivo en el servidor: no es un fallo de la subida.

      if (Api.esApiError(e) && e.code === "REVISION_TIMEOUT")

        setAviso(e.message);

      else setError(Api.mensajeError(e));

    } finally {

      setAnalizando(null);

    }

  };



  const quitarArchivo = async (doc: Documento, archivo: Archivo) => {

    setError("");

    try {

      await Api.documentos.eliminarArchivo(doc.id, archivo.id);

      toast.success("Archivo quitado", {

        description: `${archivo.filename} se eliminó de ${doc.titulo}.`,

      });

      cargar();

    } catch (e) {

      toast.error("No se pudo quitar el archivo", {

        description: Api.mensajeError(e),

      });

      setError(Api.mensajeError(e));

    }

  };



  const verEjemplo = async (clave: string) => {

    try {

      setEjemplo(await Api.catalogo.ejemplo(clave));

    } catch (e) {

      setError(Api.mensajeError(e));

    }

  };



  const descargar = async (doc: Documento, a: Archivo) => {

    setError("");

    try {

      await Api.descargarArchivo(doc.id, a.id);

    } catch (e) {

      setError(Api.mensajeError(e));

    }

  };



  const verRevisionExistente = async (doc: Documento, reviewId: string) => {
    setError("");
    try {
      const r = await Api.ia.revision(reviewId);
      setReview({ doc: doc.titulo, r });
    } catch (e) {
      setError(Api.mensajeError(e));
    }
  };

  const volver = onBack && (
    <button
      type="button"
      onClick={onBack}
      className="inline-flex items-center gap-1.5 px-4 py-2 bg-white hover:bg-slate-50 border border-slate-200 text-[#0F172A] font-semibold text-[0.82rem] rounded-[9px] mb-4 shadow-2xs transition-colors cursor-pointer"
    >
      <span aria-hidden="true">←</span> Volver a {tipo === "personal" ? "personal" : "equipos"} del contrato
    </button>
  );

  if (!data) {
    return (
      <div className="w-full mx-auto pb-10">
        {volver}
        {error ? <p className="p-6 text-red-600">{error}</p> : <Spinner />}
      </div>
    );
  }

  const esTrabajador = tipo === "personal";
  const licencia = data.licencia_interna;
  const estadoLicencia = licencia?.estado;
  const licenciaVencida = Boolean(licencia?.vence &&
    new Date(`${licencia.vence.slice(0, 10)}T23:59:59.999`) < new Date());
  const etiquetaLicencia = estadoLicencia === "vigente" || estadoLicencia === "por_vencer"
    ? licenciaVencida ? "Vencida" : estadoLicencia === "vigente" ? "Vigente" : "Por vencer"
    : "Sin licencia emitida";
  const estiloLicencia = {
    "Vencida": "bg-red-100 text-red-700 border-red-200",
    "Vigente": "bg-emerald-100 text-emerald-700 border-emerald-200",
    "Por vencer": "bg-amber-100 text-amber-800 border-amber-200",
    "Sin licencia emitida": "bg-slate-100 text-slate-700 border-slate-200",
  }[etiquetaLicencia];

  const totalEmsipor = data.documentos_emsipor.length;
  const okEmsipor = data.documentos_emsipor.filter((d) => d.estado_calc === "ok").length;
  const totalDocs = data.documentos.length + totalEmsipor;
  const okDocs = data.documentos.filter((d) => d.estado_calc === "ok").length + okEmsipor;
  const cumplimientoPct = totalDocs === 0 ? 0
    : okDocs === totalDocs ? 100 : Math.min(99, Math.floor((okDocs / totalDocs) * 100));
  const motivoExportacion = data.contrato?.id == null ? "Asigna un contrato para exportar el paquete." : undefined;

  const fila = (d: Documento) => {

    const reusableSource = data?.docs_reutilizables?.find(

      (r) => r.doc_destino_id === d.id && r.coincide_pendiente

    );

    return (

      <FilaDoc

        key={d.id}

        doc={d}

        reusableSource={reusableSource}

        subiendo={subiendo?.docId === d.id ? subiendo : null}

        analizando={analizando?.docId === d.id}

        onSubir={subir}

        onQuitarArchivo={quitarArchivo}

        onEjemplo={verEjemplo}

        onDescargar={descargar}

        onReutilizar={onReutilizar}

        onDesvincular={onDesvincular}

        onCambiarEstadoPlataforma={cambiarEstadoPlataforma}

        onVerRevision={verRevisionExistente}

      />

    );

  };



  return (

    <div className="w-full mx-auto pb-10">

      {volver}

      <div className="flex flex-wrap items-center justify-between bg-white border border-slate-200 rounded-xl p-5 shadow-sm mb-5">

        <div className="flex items-center gap-4">

          <div className="w-14 h-14 bg-[#3B82F6] rounded-xl flex items-center justify-center text-white font-bold text-xl shadow-sm shrink-0">

            {data.nombre.split(' ').slice(0,2).map(n => n[0]).join('')}

          </div>

          <div>

            <h1 className="text-[1.1rem] font-bold text-slate-800 flex items-center gap-2">

              {data.nombre}

            </h1>

            <div className="text-[0.75rem] text-slate-500 mt-0.5 flex flex-wrap items-center gap-1.5">

              {esTrabajador ? (
                <span>{data.rut}</span>
              ) : (
                <dl className="flex flex-wrap gap-x-3 gap-y-1">
                  <div className="flex gap-1"><dt className="font-semibold">Patente</dt><dd>{data.patente || "—"}</dd></div>
                  <div className="flex gap-1"><dt className="font-semibold">Tipo</dt><dd>{data.tipo_equipo || "—"}</dd></div>
                  <div className="flex gap-1"><dt className="font-semibold">Marca</dt><dd>{data.marca || "—"}</dd></div>
                  <div className="flex gap-1"><dt className="font-semibold">Modelo</dt><dd>{data.modelo || "—"}</dd></div>
                  <div className="flex gap-1"><dt className="font-semibold">Año</dt><dd>{data.anio ?? "—"}</dd></div>
                </dl>
              )}

              {data.email && (

                <>

                  <span className="text-slate-300">•</span>

                  <span>{data.email}</span>

                </>

              )}

              {data.telefono && (

                <>

                  <span className="text-slate-300">•</span>

                  <span>{data.telefono}</span>

                </>

              )}

              {esTrabajador && (

                <>

                  <span className="text-slate-300">•</span>

                  <span>{data.cargo || 'Sin cargo'}</span>

                </>

              )}

              {esTrabajador && (data.licencia_interna || data.cargo?.toLowerCase().includes('conductor')) && (

                <>

                  <span className="text-slate-300">•</span>

                  <span className="flex items-center gap-1 font-bold text-slate-700 bg-slate-100 px-1.5 py-0.5 rounded">

                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-slate-500"><rect x="1" y="3" width="15" height="13"></rect><polygon points="16 8 20 8 23 11 23 16 16 16 16 8"></polygon><circle cx="5.5" cy="18.5" r="2.5"></circle><circle cx="18.5" cy="18.5" r="2.5"></circle></svg>

                    Conductor

                  </span>

                </>

              )}

            </div>

            <div className="text-[0.7rem] mt-1.5 flex flex-wrap items-center gap-1.5">

              <span className="text-blue-700 bg-blue-50 px-1.5 py-0.5 rounded font-bold flex items-center gap-1">

                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path><circle cx="12" cy="10" r="3"></circle></svg>

                {data.contrato?.faena ?? "Sin faena"}

              </span>

              {data.contrato?.nombre && (
                <span className="text-slate-400">· {data.contrato.nombre}</span>
              )}

            </div>

          </div>

        </div>

        <div className="flex flex-col items-end justify-center mr-2">
          <div className="text-[1.8rem] font-black text-emerald-500 leading-none">{cumplimientoPct}%</div>
          <div className="text-[0.65rem] text-slate-400 font-bold mt-1 tracking-wide">{okDocs} de {totalDocs} al día</div>
          {esTrabajador && (
            <button
              type="button"
              onClick={() => setShowAgendarModal(true)}
              className="mt-2.5 px-3 py-1 bg-white border border-slate-300 hover:bg-slate-50 text-slate-700 font-bold text-xs rounded-lg shadow-2xs flex items-center gap-1.5 transition-colors cursor-pointer"
            >
              <PlatformIcon name="calendar" className="w-3.5 h-3.5 text-slate-600" /> Agendar examen/curso
            </button>
          )}
        </div>
      </div>

      {esTrabajador && eventoActivo && (
        <div className="mb-5 bg-amber-50 border border-amber-200 rounded-xl px-4 py-3 flex flex-wrap items-center justify-between gap-3 shadow-xs">
          <div className="flex items-center gap-2.5 text-xs text-amber-900">
            <PlatformIcon name="calendar" className="w-4 h-4 text-amber-700 shrink-0" />
            <div>
              <span className="font-bold">Agendamiento activo:</span> {eventoActivo.titulo} · {eventoActivo.fecha?.replace("T", " a las ")}
              {eventoActivo.centro_atencion ? ` en ${eventoActivo.centro_atencion}` : ""}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setShowAgendarModal(true)}
            className="px-2.5 py-1 bg-white border border-amber-300 hover:bg-amber-100/60 text-amber-900 rounded text-xs font-semibold shadow-2xs transition-colors cursor-pointer"
          >
            Ver / Editar cita
          </button>
        </div>
      )}



      {error && (

        <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700 mb-5 border border-red-200">

          {error}

        </p>

      )}

      {aviso && (

        <p className="flex items-start gap-2 rounded-lg bg-sky-50 px-4 py-3 text-sm text-sky-800 mb-5 border border-sky-200">

          <PlatformIcon name="info" className="w-4 h-4 text-sky-600 shrink-0 mt-0.5" />

          <span className="flex-1">{aviso}</span>

          <button

            className="text-sky-600 underline font-medium"

            onClick={() => setAviso("")}

          >

            cerrar

          </button>

        </p>

      )}



      <div className="bg-gradient-to-r from-slate-900 to-slate-800 rounded-xl overflow-hidden shadow-sm mb-5 border border-slate-700">

        <div className="px-5 py-4">

          <div className="flex items-center gap-3 mb-0.5">

            <div className="w-7 h-7 rounded bg-indigo-500/20 text-indigo-400 font-bold text-[0.65rem] flex items-center justify-center shrink-0 border border-indigo-500/30">

              IA

            </div>

            <h2 className="text-[0.8rem] font-bold text-white">

              Diagnóstico de acreditación · {data.contrato?.faena ?? "Sin faena"}

            </h2>

          </div>

          <p className="text-[0.65rem] text-slate-400 ml-10 mb-3">Documentos exigidos por el estándar de esta faena</p>

          {(() => {
            const sujetoLbl = esTrabajador ? "Este trabajador" : "Este equipo";
            if (totalDocs === 0) {
              return <p className="text-[0.7rem] text-slate-400 ml-10">Sin documentos requeridos.</p>;
            }
            return cumplimientoPct === 100 ? (
              <div className="bg-emerald-950/40 border border-emerald-500/30 rounded-lg px-3 py-2.5 flex items-center gap-2 ml-10">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-emerald-400 shrink-0"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>
                <span className="text-[0.7rem] font-medium text-emerald-100">{sujetoLbl} está completamente al día. No requiere acción.</span>
              </div>
            ) : (
              <div className="bg-amber-950/40 border border-amber-500/30 rounded-lg px-3 py-2.5 flex items-center gap-2 ml-10">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-amber-400 shrink-0"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>
                <span className="text-[0.7rem] font-medium text-amber-100">{sujetoLbl} tiene {totalDocs - okDocs} de {totalDocs} documento(s) pendientes o por regularizar.</span>
              </div>
            );
          })()}

        </div>

      </div>



      {esTrabajador && (data.es_conductor || licencia || totalEmsipor > 0) && (

        <div className="rounded-xl border border-blue-200 bg-[#EEF5FF] shadow-sm mb-5 overflow-hidden">

          <div className="px-5 py-4">

            <div className="flex justify-between items-start mb-4">

              <div className="flex items-center gap-3">

                <div className="w-8 h-8 rounded-lg bg-[#1e3a8a] text-white font-bold text-xs flex items-center justify-center shrink-0 shadow-inner">

                  EM

                </div>

                <div>

                  <h2 className="text-[0.8rem] font-bold text-blue-950 flex items-center gap-2">

                    EMSIPOR · Licencia Interna Mina

                  </h2>

                  <p className="text-[0.65rem] text-blue-600 mt-0.5">Requerido para conductores en {data.contrato?.faena ?? "faena"}</p>

                </div>

              </div>

              <span className={`px-2 py-0.5 rounded text-[0.65rem] font-bold border ${estiloLicencia}`}>
                {etiquetaLicencia}
              </span>

            </div>

            

            <div className="ml-11 flex items-center gap-10 mb-4">

              <div>

                <div className="text-[0.6rem] font-bold text-blue-800 uppercase tracking-wider mb-0.5">N° LIM</div>

                <div className="text-[0.75rem] font-bold text-slate-700">{licencia?.numero?.trim() || "—"}</div>

                <div className="text-[0.65rem] text-slate-500 mt-0.5">Vence: {licencia?.vence || "—"}</div>

              </div>

              <div className="flex-1 max-w-[220px]">

                <div className="flex justify-between items-end mb-1">

                  <div className="text-[0.6rem] font-bold text-blue-800 uppercase tracking-wider">Proceso EMSIPOR</div>

                  <div className="text-[0.65rem] font-bold text-slate-700 text-right">{okEmsipor}/{totalEmsipor} docs</div>

                </div>

                <div className="h-1.5 w-full bg-blue-200 rounded-full overflow-hidden">

                  <div className="h-full bg-blue-700 rounded-full transition-all" style={{width: `${totalEmsipor > 0 ? (okEmsipor / totalEmsipor) * 100 : 0}%`}}></div>

                </div>

              </div>

            </div>

            

            {totalEmsipor > 0 && (
              <details className="ml-11 group cursor-pointer outline-none">
                <summary className="text-[0.7rem] font-bold text-blue-800 flex items-center gap-1 hover:text-blue-600 list-none">
                  <span className="transition-transform group-open:rotate-90 text-[0.6rem]">▶</span> Ver documentos EMSIPOR ({totalEmsipor} requeridos)
                </summary>
                <div className="mt-4 flex flex-col gap-3 pb-2 cursor-default">
                  {data.documentos_emsipor.map(fila)}
                </div>
              </details>
            )}

          </div>

        </div>

      )}



      {/* Panel de Reutilización Documental (§18 plataforma.html) */}

      {data.otros_contratos && data.otros_contratos.length > 0 ? (

        <div className="bg-gradient-to-b from-[#f0fdf4] to-white border border-[#bbf7d0] rounded-xl p-4 mb-5 shadow-sm">

          <div className="flex justify-between gap-3 items-start flex-wrap">

            <div>

              <b className="text-[0.88rem] text-slate-800 flex items-center gap-1.5">

                <PlatformIcon name="recycle" className="w-4 h-4 text-emerald-700" /> Documentos de otras acreditaciones

              </b>

              <div className="text-[0.72rem] text-slate-500 mt-1 mb-2">

                Este {esTrabajador ? "trabajador" : "equipo"} tiene <b>{data.docs_reutilizables?.length || 0} documentos</b> subidos en {data.otros_contratos.length} otro{data.otros_contratos.length === 1 ? "" : "s"} contrato{data.otros_contratos.length === 1 ? "" : "s"}.

                Puedes reutilizarlos aquí o subir uno nuevo.

              </div>

              <div className="flex gap-1.5 flex-wrap">

                {data.otros_contratos.map((c, i) => (

                  <span

                    key={i}

                    className="text-[0.68rem] font-medium bg-white border border-[#bbf7d0] text-[#166534] rounded-full px-2.5 py-0.5"

                  >

                    {c.faena_nombre ? `${c.faena_nombre} · ` : ""}{c.contrato_nombre}

                  </span>

                ))}

              </div>

            </div>



            <div className="flex gap-2 flex-wrap items-center">

              {data.docs_reutilizables && data.docs_reutilizables.filter(d => d.coincide_pendiente).length > 0 && (

                <button

                  type="button"

                  disabled={reutilizando}

                  onClick={onReutilizarTodos}

                  className="bg-[#16A34A] hover:bg-[#15803d] text-white text-[0.75rem] font-bold px-3 py-1.5 rounded-lg transition-colors shadow-sm flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"

                >

                  <PlatformIcon name="recycle" className="w-3.5 h-3.5" /> Reutilizar {data.docs_reutilizables.filter(d => d.coincide_pendiente).length} vigente{data.docs_reutilizables.filter(d => d.coincide_pendiente).length === 1 ? "" : "s"}

                </button>

              )}

            </div>

          </div>



          {/* Lista de coincidencias con requisitos pendientes */}

          {data.docs_reutilizables && data.docs_reutilizables.filter(d => d.coincide_pendiente).length > 0 ? (

            <div className="mt-3.5">

              <div className="text-[0.65rem] font-extrabold uppercase tracking-wider text-slate-500 mb-2">

                Coinciden con requisitos pendientes de este contrato

              </div>

              <div className="bg-white border border-slate-200 rounded-lg overflow-hidden divide-y divide-slate-100">

                {data.docs_reutilizables.filter(d => d.coincide_pendiente).map((m, idx) => (

                  <div key={idx} className="p-2.5 px-3 flex items-center justify-between gap-2 flex-wrap">

                    <div className="min-w-0 flex-1">

                      <div className="text-[0.76rem] font-bold text-slate-800">{m.titulo_destino}</div>

                      <div className="text-[0.68rem] text-slate-500 flex items-center gap-1 flex-wrap">

                        <span>← {m.titulo} · {m.faena_origen_nombre ? `${m.faena_origen_nombre} · ` : ""}{m.contrato_origen_nombre} ·</span>
                        <span className="inline-flex items-center gap-1">
                          <PlatformIcon name="clip" className="w-3 h-3" /> {m.filename}
                        </span>

                      </div>

                    </div>

                    <div className="flex items-center gap-2">

                      <span className={`text-[0.65rem] font-bold px-2 py-0.5 rounded-full ${m.vence ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-700'}`}>

                        {m.vence ? `Vence ${m.vence}` : "Sin vencimiento"}

                      </span>

                      {m.doc_destino_id && (

                        <button

                          type="button"

                          disabled={reutilizando}

                          onClick={() => onReutilizar({ id: m.doc_destino_id! } as Documento, m.doc_origen_id)}

                          className="inline-flex items-center gap-1 bg-[#16A34A] hover:bg-[#15803d] text-white text-[0.7rem] font-bold px-2.5 py-1 rounded transition-colors shadow-sm cursor-pointer"

                        >

                          <PlatformIcon name="recycle" className="w-3.5 h-3.5" /> Reutilizar

                        </button>

                      )}

                    </div>

                  </div>

                ))}

              </div>

            </div>

          ) : (

            <div className="text-[0.72rem] text-slate-500 mt-3 pt-2 border-t border-[#bbf7d0]/60 flex items-center gap-1.5">

              <PlatformIcon name="check" className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
              <span>No hay requisitos pendientes que se puedan cubrir con documentos de otras acreditaciones.</span>

            </div>

          )}



          {data.docs_reutilizables && data.docs_reutilizables.length > 0 && (

            <div className="mt-3">

              <button

                type="button"

                onClick={() => setVerTodosReutilizables(!verTodosReutilizables)}

                className="text-[0.72rem] text-blue-700 hover:text-blue-800 font-semibold cursor-pointer"

              >

                {verTodosReutilizables ? "▾ Ocultar" : "▸ Ver"} todos los documentos subidos en otras acreditaciones ({data.docs_reutilizables.length})

              </button>

              {verTodosReutilizables && (

                <div className="mt-2 bg-white border border-slate-200 rounded-lg overflow-hidden divide-y divide-slate-100">

                  {data.docs_reutilizables.map((x, idx) => (

                    <div key={idx} className="p-2.5 px-3 flex items-center justify-between gap-2 flex-wrap">

                      <div className="min-w-0 flex-1">

                        <div className="text-[0.74rem] font-bold text-slate-800">{x.titulo}</div>

                        <div className="text-[0.68rem] text-slate-500 flex items-center gap-1 flex-wrap">

                          <span>{x.faena_origen_nombre ? `${x.faena_origen_nombre} · ` : ""}{x.contrato_origen_nombre} ·</span>
                          <span className="inline-flex items-center gap-1">
                            <PlatformIcon name="clip" className="w-3 h-3" /> {x.filename}
                          </span>

                        </div>

                      </div>

                      <div className="flex items-center gap-2">

                        <span className="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-slate-100 text-slate-700">

                          {x.vence ? `Vence ${x.vence}` : "Sin vencimiento"}

                        </span>

                        <select

                          className="border border-slate-300 rounded px-2 py-1 text-[0.68rem] bg-white text-slate-700"

                          defaultValue=""

                          onChange={(e) => {

                            const val = e.target.value;

                            if (val) {

                              onReutilizar({ id: val } as Documento, x.doc_origen_id);

                              e.target.value = "";

                            }

                          }}

                        >

                          <option value="">Usar para requisito…</option>

                          {data.documentos.map((d) => (

                            <option key={d.id} value={d.id}>

                              {d.titulo} {d.estado_calc !== 'ok' ? '(pendiente)' : ''}

                            </option>

                          ))}

                        </select>

                      </div>

                    </div>

                  ))}

                </div>

              )}

            </div>

          )}

        </div>

      ) : (

        <div className="flex justify-between items-center gap-3 bg-slate-50 border border-slate-200 rounded-xl p-3 px-4 mb-5 text-[0.72rem] text-slate-500 flex-wrap">

          <div>

            <b className="text-slate-700 inline-flex items-center gap-1.5">
              <PlatformIcon name="recycle" className="w-3.5 h-3.5 text-emerald-700" /> Reutilización de documentos
            </b>

            <div className="mt-0.5">

              Este {esTrabajador ? "trabajador" : "equipo"} solo está en este contrato. Si lo asignas a otro, parte con los documentos que ya tiene subidos aquí.

            </div>

          </div>

        </div>

      )}



      <div>

        {/* Barra CTA de exportación automática/manual por plataforma */}
        <div
          className="mb-4 flex flex-col md:flex-row md:items-center justify-between gap-3 shadow-sm"
          style={{
            background: "linear-gradient(90deg, #EFF6FF, #F0F9FF)",
            border: "1px solid #BFDBFE",
            borderLeft: "4px solid #1D4ED8",
            borderRadius: "12px",
            padding: "12px 16px",
          }}
        >
          <div>
            <div className="font-bold text-[0.88rem] text-slate-900 flex items-center gap-2">
              <PlatformIcon name="zap" className="w-4 h-4 text-blue-600" /> Exportar a las plataformas del mandante
            </div>
            <div className="text-[0.75rem] text-slate-500 mt-0.5">
              Descarga los documentos cargados para subirlos a cada plataforma del mandante y registra el estado de envío
            </div>
          </div>
          <div className="flex flex-col items-start gap-1">
            <span title={motivoExportacion}>
              <button
                type="button"
                disabled={!!motivoExportacion}
                aria-describedby={motivoExportacion ? "motivo-exportacion-sujeto" : undefined}
                onClick={() => setExportModalOpen(true)}
                className="px-3.5 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold enabled:hover:bg-blue-700 shadow-sm flex items-center gap-1.5 enabled:cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
              >
                <PlatformIcon name="package" className="w-3.5 h-3.5" /> Exportar paquete (ZIP / PDF)
              </button>
            </span>
            {motivoExportacion && (
              <p id="motivo-exportacion-sujeto" className="text-xs text-slate-600">{motivoExportacion}</p>
            )}
          </div>
        </div>

        <h2 className="text-[0.8rem] font-bold text-slate-800 mb-3 px-1">

          Documentos requeridos en {data.contrato?.faena ?? "Sin faena"}

        </h2>

        <div className="flex flex-col gap-3">

          {data.documentos.map(fila)}

        </div>

      </div>



      <Modal

        abierto={!!review}

        titulo={`Revisión IA — ${review?.doc}`}

        onCerrar={() => setReview(null)}

        ancho="max-w-2xl"

      >

        {review && (

          <div className="space-y-4">

            {review.r.status === "failed" ? (

              <div className="space-y-2">

                <Chip estado="failed" texto="La revisión falló" />

                {review.r.error && (

                  <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">

                    {review.r.error}

                  </p>

                )}

              </div>

            ) : (

              <ValidationResultPanel

                review={review.r}

                rutEnviado={data?.rut || data?.patente || null}

              />

            )}

            {review.r.accion_aplicada && (

              <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">

                Acción aplicada: {review.r.accion_aplicada}

              </p>

            )}

            <button

              className="btn-primary w-full"

              onClick={() => setReview(null)}

            >

              Entendido

            </button>

          </div>

        )}

      </Modal>



      <Modal

        abierto={!!ejemplo}

        titulo={ejemplo?.nombre ?? ""}

        onCerrar={() => setEjemplo(null)}

      >

        {ejemplo && (

          <div className="space-y-3 text-sm">

            {ejemplo.referencia && (

              <p className="text-slate-500">Referencia: {ejemplo.referencia}</p>

            )}

            {ejemplo.campos_clave && ejemplo.campos_clave.length > 0 && (

              <div className="rounded-lg bg-slate-50 p-3">

                <div className="mb-2 font-semibold text-slate-700">

                  Campos clave que valida la IA:

                </div>

                {ejemplo.campos_clave.map(([k, v], i) => (

                  <div

                    key={i}

                    className="flex justify-between border-b border-slate-200 py-1 last:border-0"

                  >

                    <span className="font-medium">{k}</span>

                    <span className="text-slate-500">{v}</span>

                  </div>

                ))}

              </div>

            )}

            {ejemplo.notas && ejemplo.notas.length > 0 && (

              <ul className="list-inside list-disc text-slate-600">

                {ejemplo.notas.map((n, i) => (

                  <li key={i}>{n}</li>

                ))}

              </ul>

            )}

            {ejemplo.pdf_url && (

              <a

                className="btn-ghost inline-block"

                href={ejemplo.pdf_url}

                target="_blank"

                rel="noopener"

              >

                Ver documento de ejemplo ↗

              </a>

            )}

            {ejemplo.tip && (

              <p className="rounded-lg bg-amber-50 px-3 py-2 text-amber-800 flex items-start gap-2">

                <PlatformIcon name="bulb" className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                <span>{ejemplo.tip}</span>

              </p>

            )}

          </div>

        )}

      </Modal>

      {data?.contrato && (
        <ExportarDocumentosModal
          abierto={exportModalOpen}
          onCerrar={() => setExportModalOpen(false)}
          contrato={{
            id: data.contrato.id,
            nombre: data.contrato.nombre || "",
          } as any}
        />
      )}

      {data && esTrabajador && (
        <AgendarExamenModal
          sujeto={data}
          contratoId={contratoIdContext || data.contrato?.id}
          abierto={showAgendarModal}
          onCerrar={() => setShowAgendarModal(false)}
          onSaved={cargar}
        />
      )}

    </div>
  );

}

