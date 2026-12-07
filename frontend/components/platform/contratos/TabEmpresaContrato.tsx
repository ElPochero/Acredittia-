import React, { useState, useEffect, useRef } from 'react';
import { toast } from "sonner";
import { Contrato, Documento } from '@/lib/platform/tipos';
import * as Api from '@/lib/platform/cliente';
import { Barra } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import { GoogleSheetsModal } from "./GoogleSheetsModal";

function abrirDescarga(url: string, filename: string) {
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.click();
}

export function VisorArchivoContrato({
  doc,
  contexto,
  onCerrar,
  children,
}: {
  doc: Documento;
  contexto: string;
  onCerrar: () => void;
  children?: React.ReactNode;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const tituloId = React.useId();
  const archivo = doc.archivos?.[0];
  const [enlace, setEnlace] = useState<Api.DownloadUrl | null>(null);
  const [vista, setVista] = useState<{ url: string; mime: string } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);

  useEffect(() => {
    if (!archivo?.id) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;

    const cargarVista = async () => {
      try {
        const res = await Api.documentos.downloadUrl(doc.id, archivo.id);
        if (controller.signal.aborted) return;
        setEnlace(res);
        const mimeDeclarado = (res.content_type || archivo.content_type || "").split(";")[0].toLowerCase();
        const nombreArchivo = res.filename || archivo.filename;
        const mime = mimeDeclarado && mimeDeclarado !== "application/octet-stream"
          ? mimeDeclarado
          : /\.pdf$/i.test(nombreArchivo)
            ? "application/pdf"
            : /\.(png|jpe?g|gif|webp|bmp|avif)$/i.test(nombreArchivo)
              ? "image/*"
              : "";
        if (mime !== "application/pdf" && !mime.startsWith("image/")) {
          setError("Este formato no tiene vista previa.");
          return;
        }

        const respuesta = await fetch(res.download_url, { signal: controller.signal });
        if (!respuesta.ok) throw new Error("No se pudo cargar la vista previa.");
        const blob = await respuesta.blob();
        if (controller.signal.aborted) return;
        objectUrl = URL.createObjectURL(mime === "application/pdf" ? blob.slice(0, blob.size, mime) : blob);
        setVista({ url: objectUrl, mime });
      } catch (e) {
        if (!controller.signal.aborted) setError(Api.mensajeError(e));
      }
    };

    void cargarVista();
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [doc.id, archivo]);

  const nombre = enlace?.filename || archivo?.filename || doc.titulo;

  return (
    <dialog
      ref={dialogRef}
      onClose={onCerrar}
      aria-labelledby={tituloId}
      className="m-auto h-[90vh] max-h-[800px] w-[calc(100%-2rem)] max-w-[800px] overflow-hidden rounded-xl bg-white p-0 shadow-2xl backdrop:bg-black/70"
    >
      <div className="flex h-full flex-col">
        <header className="flex items-start justify-between gap-4 border-b border-slate-200 p-4">
          <div className="min-w-0">
            <h2 id={tituloId} className="font-bold text-slate-800">{doc.titulo}</h2>
            <p className="break-words text-sm text-slate-600">{contexto} · {nombre}</p>
          </div>
          <button type="button" aria-label="Cerrar vista previa" onClick={() => dialogRef.current?.close()} className="rounded-lg border border-slate-200 px-3 py-1">
            ×
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-auto bg-slate-100">
          {error ? (
            <p role="status" className="p-4 text-sm text-slate-700">{error}</p>
          ) : !vista ? (
            <p role="status" className="p-4 text-sm text-slate-700">Cargando documento…</p>
          ) : vista.mime === "application/pdf" ? (
            <iframe src={vista.url} title={nombre} className="h-full w-full border-0" />
          ) : (
            <img src={vista.url} alt={nombre} className="mx-auto max-w-full" onError={() => setError("No se pudo mostrar la imagen.")} />
          )}
        </div>
        <footer className="flex flex-wrap gap-2 border-t border-slate-200 p-4 text-sm font-bold">
          <button
            type="button"
            disabled={!enlace}
            onClick={() => enlace && abrirDescarga(vista?.url ?? enlace.download_url, nombre)}
            className="rounded-lg border border-slate-300 px-4 py-2 text-slate-700 disabled:opacity-50"
          >
            Descargar
          </button>
          {children}
        </footer>
      </div>
    </dialog>
  );
}

export function TabEmpresaContrato({ 
  contrato, 
  onSubir,
  subiendo,
  analizandoId
}: { 
  contrato: Contrato, 
  onSubir?: (docId: string, file: File) => void,
  subiendo?: { docId: string; pct: number; texto: string } | null,
  analizandoId?: string | null
}) {
  const [cargando, setCargando] = useState(false);
  const [docs, setDocs] = useState<Documento[]>([]);
  const [showGSheets, setShowGSheets] = useState(false);

  const cargar = async () => {
    try {
      setCargando(true);
      const res = await Api.contratos.documentos(contrato.id, { page_size: 50 });
      setDocs(res.items || []);
    } catch (e) {
      console.error("Error al cargar docs empresa", e);
    } finally {
      setCargando(false);
    }
  };

  useEffect(() => {
    cargar();
  }, [contrato.id]);

  const okN = docs.filter(d => d.estado_calc === 'ok').length;
  const pct = docs.length > 0 ? Math.round((okN / docs.length) * 100) : 100;
  
  const textColor = pct >= 80 ? 'text-[#16a34a]' : pct >= 50 ? 'text-[#d97706]' : 'text-[#dc2626]';

  const vencidos = docs.filter(d => d.estado_calc === 'venc');
  const porVencer = docs.filter(d => d.estado_calc === 'porvenc');
  const faltan = docs.filter(d => d.estado_calc === 'falta' && d.obligatorio);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [visorDoc, setVisorDoc] = useState<Documento | null>(null);

  const handleSubirClick = (docId: string) => {
    setSelectedDocId(docId);
    fileInputRef.current?.click();
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0 && selectedDocId && onSubir) {
      onSubir(selectedDocId, e.target.files[0]);
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
    setSelectedDocId(null);
  };

  const handleQuitar = async (docId: string, archivoId: string) => {
    if (!confirm("¿Seguro que deseas eliminar este archivo?")) return;
    try {
      await Api.documentos.eliminarArchivo(docId, archivoId);
      cargar(); // Recargar la lista local
    } catch (e) {
      console.error("Error al quitar archivo", e);
      alert(Api.mensajeError(e));
    }
  };

  return (
    <div className="max-w-[960px]">
      <input type="file" ref={fileInputRef} className="hidden" onChange={handleFileChange} />
      {/* Header */}
      <div className="flex items-center gap-4 mb-8">
        <div className="w-[56px] h-[56px] bg-[#f1f5f9] border border-slate-200 text-slate-600 rounded-[14px] flex items-center justify-center shrink-0">
          <PlatformIcon name="building" className="w-6 h-6" />
        </div>
        <div className="flex-1">
          <h3 className="text-[1.05rem] text-[#1E293B] font-bold m-0 mb-1 leading-tight">Acreditación de Empresa — {contrato.nombre}</h3>
          <div className="text-[0.8rem] text-slate-500 font-medium">
            Tiex SpA · {contrato.faena?.nombre} · {contrato.faena?.mandante}
          </div>
        </div>
        <div className="text-right">
          <div className={`text-[1.8rem] font-black leading-none mb-1 ${textColor}`}>{pct}%</div>
          <div className="text-[0.72rem] text-slate-500 font-medium">{okN} de {docs.length} al día</div>
        </div>
      </div>

      {/* AI Box */}
      <div className="bg-gradient-to-r from-[#0F172A] to-[#1e293b] rounded-[16px] p-5 mb-8 shadow-md">
        <div className="flex items-center gap-3 mb-4">
          <div className="bg-blue-600 text-white rounded-full w-8 h-8 flex items-center justify-center font-black text-[0.75rem] shadow-sm">
            IA
          </div>
          <div>
            <div className="text-[0.95rem] text-white font-bold leading-tight">Diagnóstico de acreditación de empresa</div>
            <div className="text-[0.75rem] text-slate-400 font-medium mt-0.5">Revisado contra el estándar {contrato.faena?.nombre}</div>
          </div>
        </div>
        
        <div className="flex flex-col gap-2.5">
          {vencidos.map(d => (
            <div key={d.id} className="flex gap-3 items-center p-3 bg-[#1e293b]/80 border border-slate-700/50 rounded-[10px]">
              <PlatformIcon name="ban" className="w-4 h-4 text-red-400 shrink-0" />
              <div className="text-[0.82rem] text-slate-200 leading-snug">
                <span className="font-bold text-white">{d.titulo}</span> venció el {d.vence || 'desconocido'}.
              </div>
            </div>
          ))}
          {porVencer.map(d => (
            <div key={d.id} className="flex gap-3 items-center p-3 bg-[#1e293b]/80 border border-slate-700/50 rounded-[10px]">
              <PlatformIcon name="clock" className="w-4 h-4 text-amber-400 shrink-0" />
              <div className="text-[0.82rem] text-slate-200 leading-snug">
                <span className="font-bold text-white">{d.titulo}</span> vence en pocos días ({d.vence}).
              </div>
            </div>
          ))}
          {faltan.length > 0 && (
            <div className="flex gap-3 items-center p-3 bg-[#1e293b]/80 border border-slate-700/50 rounded-[10px]">
              <PlatformIcon name="clipboard" className="w-4 h-4 text-slate-300 shrink-0" />
              <div className="text-[0.82rem] text-slate-200 leading-snug">
                Faltan <span className="font-bold text-white">{faltan.length} documentos obligatorios</span>: {faltan.map(d => d.titulo).join(', ')}.
              </div>
            </div>
          )}
          {vencidos.length === 0 && porVencer.length === 0 && faltan.length === 0 && (
            <div className="flex gap-3 items-center p-3 bg-[#1e293b]/80 border border-slate-700/50 rounded-[10px]">
              <PlatformIcon name="checkCircle" className="w-4 h-4 text-emerald-400 shrink-0" />
              <div className="text-[0.82rem] text-slate-200 leading-snug">
                La documentación de empresa está al día. Contrato en condiciones de acreditar.
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Title List */}
      <div className="flex items-center justify-between mb-4 border-b border-slate-200 pb-3">
        <h3 className="text-[0.95rem] text-[#1E293B] font-bold m-0">Documentos requeridos ({docs.length})</h3>
        <div className="flex items-center gap-4">
          <span className="text-[0.78rem] text-slate-500 font-medium">
            {docs.filter(d => d.obligatorio).length} obligatorios · {docs.filter(d => !d.obligatorio).length} opcionales
          </span>
          <button
            onClick={() => setShowGSheets(true)}
            className="h-[30px] px-3.5 bg-white border border-slate-200 hover:bg-slate-50 rounded-[6px] text-[0.75rem] font-semibold text-emerald-700 flex items-center gap-1.5 transition-colors shadow-sm"
          >
            <PlatformIcon name="chart" className="w-4 h-4 text-emerald-600" /> Hoja de cálculo
          </button>
        </div>
      </div>

      {/* Docs List */}
      <div className="flex flex-col gap-3">
        {cargando ? (
          <div className="p-8 text-center text-slate-400 text-[0.85rem]">Cargando documentos...</div>
        ) : docs.length === 0 ? (
          <div className="p-8 text-center text-slate-400 text-[0.85rem]">No hay documentos requeridos.</div>
        ) : (
          docs.map((d, i) => {
            const estado = d.estado_calc || 'falta';
            const isOk = estado === 'ok';
            const isVenc = estado === 'venc';
            const isPorVenc = estado === 'porvenc';
            
            const isSubiendo = subiendo?.docId === d.id;
            const isAnalizando = analizandoId === d.id;
            
            return (
              <div key={d.id || i} className="relative flex gap-3.5 p-4 rounded-[12px] bg-white border border-slate-200 shadow-sm transition-shadow hover:shadow-md overflow-hidden">
                {/* Overlay de Subida y Análisis */}
                {(isSubiendo || isAnalizando) && (
                  <div className="absolute inset-0 z-10 flex flex-col items-center justify-center bg-white/90 backdrop-blur-sm rounded-lg border-2 border-indigo-200">
                    {isSubiendo ? (
                      <div className="w-64 max-w-full">
                        <Barra pct={subiendo.pct} texto={subiendo.texto} />
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 text-sm font-medium text-indigo-700 animate-pulse">
                        <PlatformIcon name="bot" className="w-5 h-5" /> Analizando documento con IA...
                      </div>
                    )}
                  </div>
                )}

                {/* Icon Checkbox */}
                <div className={`w-[20px] h-[20px] mt-0.5 rounded-[4px] flex items-center justify-center shrink-0 border transition-colors ${
                  isOk || isPorVenc ? 'bg-[#10B981] border-[#10B981] text-white text-[0.7rem] font-bold' : 
                  'bg-white border-slate-300 text-transparent'
                }`}>
                  {isOk || isPorVenc ? <PlatformIcon name="check" className="w-3.5 h-3.5" /> : null}
                </div>

                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 mb-1.5">
                    <h4 className="text-[0.88rem] font-bold text-[#1E293B] m-0 mr-1">{d.titulo}</h4>
                    {d.obligatorio ? (
                      <span className="text-[0.55rem] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded-[4px] bg-red-50 text-red-600 border border-red-100">Obligatorio</span>
                    ) : (
                      <span className="text-[0.55rem] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded-[4px] bg-slate-100 text-slate-600 border border-slate-200">Opcional</span>
                    )}
                    <span className="text-[0.55rem] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded-[4px] bg-blue-50 text-blue-600 border border-blue-100">SIGA</span>
                  </div>

                  {/* Vence info */}
                  <div className={`text-[0.75rem] font-semibold mb-3.5 flex items-center gap-1.5 ${
                    isOk ? 'text-[#10B981]' : 
                    isPorVenc ? 'text-amber-500' :
                    isVenc ? 'text-red-500' : 'text-[#b45309]'
                  }`}>
                    {isOk ? (
                      <>
                        <PlatformIcon name="check" className="w-3.5 h-3.5 shrink-0" /> Vigente hasta {d.vence || 'indefinido'}
                      </>
                    ) : isPorVenc ? (
                      <>
                        <PlatformIcon name="clock" className="w-3.5 h-3.5 shrink-0" /> DOCUMENTO VA A VENCER - {d.vence || ''}
                      </>
                    ) : isVenc ? (
                      <>
                        <PlatformIcon name="ban" className="w-3.5 h-3.5 shrink-0" /> DOCUMENTO VENCIDO - {d.vence || ''}
                      </>
                    ) : (
                      <>
                        <PlatformIcon name="hourglass" className="w-3.5 h-3.5 shrink-0" /> Pendiente de carga
                      </>
                    )}
                  </div>

                  {/* Actions */}
                  <div className="flex items-center flex-wrap gap-2">
                    <label className="h-[28px] px-3 bg-blue-50/50 border border-blue-200 hover:bg-blue-50 rounded-[6px] text-[0.72rem] font-semibold text-blue-600 cursor-pointer flex items-center gap-1.5 transition-colors">
                      <span className="text-[0.8rem] font-normal leading-none">↑</span> Subir documento
                      <input type="file" className="hidden" onChange={(e) => {
                        if (e.target.files && e.target.files.length > 0 && onSubir) {
                          onSubir(d.id, e.target.files[0]);
                          e.target.value = "";
                        }
                      }} />
                    </label>
                    
                    {isOk || isPorVenc || isVenc ? (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => d.archivos?.[0]?.id && setVisorDoc(d)}
                          disabled={!d.archivos?.[0]?.id}
                          className="h-[28px] px-2.5 bg-white border border-slate-200 hover:bg-slate-50 rounded-[6px] text-[0.72rem] font-medium text-slate-600 transition-colors flex items-center gap-1.5 disabled:opacity-50"
                        >
                          <PlatformIcon name="file" className="w-3.5 h-3.5 shrink-0" /> {d.archivos?.[0]?.filename || "documento.pdf"}
                        </button>
                        <button 
                          type="button"
                          onClick={() => setVisorDoc(d)}
                          disabled={!d.archivos?.[0]?.id}
                          className="h-[28px] px-3 bg-[#EEF2FF] hover:bg-[#E0E7FF] text-[#4338CA] rounded-[6px] text-[0.72rem] font-bold transition-colors disabled:opacity-50">
                          Ver documento
                        </button>
                        <button 
                          type="button"
                          onClick={() => {
                            if (d.archivos?.[0]?.id) handleQuitar(d.id, d.archivos[0].id);
                          }}
                          disabled={!d.archivos?.[0]?.id}
                          className="h-[28px] px-3 bg-red-50 hover:bg-red-100 text-red-600 rounded-[6px] text-[0.72rem] font-bold transition-colors disabled:opacity-50">
                          Quitar
                        </button>
                      </div>
                    ) : null}

                    <div className="ml-auto flex items-center gap-2">
                      <span className="text-[0.7rem] font-semibold text-slate-400">
                        {d.plataforma || "Plataforma"}:
                      </span>
                      <select
                        aria-label={`Estado en ${d.plataforma || "plataforma"} para ${d.titulo}`}
                        value={d.estado_plataforma || "sin_subir"}
                        onChange={async (e) => {
                          const nuevo = e.target.value as "sin_subir" | "subido";
                          try {
                            await Api.documentos.actualizar(d.id, { estado_plataforma: nuevo });
                            setDocs((prev) =>
                              prev.map((x) => (x.id === d.id ? { ...x, estado_plataforma: nuevo } : x))
                            );
                            toast.success("Estado de plataforma actualizado.");
                          } catch (err) {
                            toast.error(Api.mensajeError(err));
                          }
                        }}
                        className="h-[28px] px-2 bg-slate-50 border border-slate-200 rounded-[6px] text-[0.7rem] text-slate-600 outline-none cursor-pointer"
                      >
                        <option value="sin_subir">Sin subir</option>
                        <option value="subido">Subido</option>
                      </select>
                    </div>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {visorDoc?.archivos?.[0] && (
        <VisorArchivoContrato
          key={visorDoc.archivos[0].id}
          doc={visorDoc}
          contexto={`Empresa · ${contrato.nombre}`}
          onCerrar={() => setVisorDoc(null)}
        >
          <button
            type="button"
            onClick={(e) => {
              e.currentTarget.closest("dialog")?.close();
              setVisorDoc(null);
              handleSubirClick(visorDoc.id);
            }}
            className="rounded-lg border border-slate-300 px-4 py-2 text-slate-700"
          >
            Reemplazar
          </button>
          <button
            type="button"
            onClick={() => {
              const archivoId = visorDoc.archivos?.[0]?.id;
              if (archivoId) void handleQuitar(visorDoc.id, archivoId);
              setVisorDoc(null);
            }}
            className="rounded-lg border border-red-200 px-4 py-2 text-red-600"
          >
            Quitar documento
          </button>
        </VisorArchivoContrato>
      )}

      <GoogleSheetsModal
        abierto={showGSheets}
        onCerrar={() => setShowGSheets(false)}
        contratoId={contrato.id}
        contratoNombre={contrato.nombre}
        contratoCodigo={contrato.codigo}
        tabInicial="empresa"
      />
    </div>
  );
}
