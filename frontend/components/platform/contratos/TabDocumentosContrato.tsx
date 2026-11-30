import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  Contrato,
  Documento,
  DocumentoFila,
  Ejemplo,
  EstadoCalc,
  PlataformaContrato,
  TipoRequisito,
} from "@/lib/platform/tipos";
import * as Api from "@/lib/platform/cliente";
import { Barra, Modal } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

type Cat = "todos" | "empresa" | "personal" | "equipo";
type ValidacionIaFiltro = "" | "validado" | "con_observaciones" | "con_errores" | "sin_validar";

const PAGE_SIZE = 20;

const TIPO_REQ_LABEL: Record<TipoRequisito, string> = {
  legal: "Legal",
  medico: "Médico",
  capacitacion: "Capacitación",
  certificacion: "Certificación",
  tecnico: "Técnico",
  medioambiental: "Medioambiental",
};

const IA_BADGE: Record<string, { lbl: string; cls: string }> = {
  validado: { lbl: "Validado", cls: "bg-emerald-100 text-emerald-700" },
  con_observaciones: { lbl: "Con observaciones", cls: "bg-amber-100 text-amber-700" },
  con_errores: { lbl: "Con errores", cls: "bg-red-100 text-red-700" },
};

function categoriaDe(f: DocumentoFila): Exclude<Cat, "todos"> {
  const t = f.dueno?.tipo;
  if (t === "trabajador") return "personal";
  if (t === "equipo") return "equipo";
  return "empresa";
}

/** Genera la ventana compacta de páginas (ej. [1, '…', 4, 5, 6, '…', 12]). */
function paginasVisibles(actual: number, totalPaginas: number): (number | "...")[] {
  if (totalPaginas <= 7) {
    return Array.from({ length: totalPaginas }, (_, i) => i + 1);
  }
  const res: (number | "...")[] = [1];
  const ini = Math.max(2, actual - 1);
  const fin = Math.min(totalPaginas - 1, actual + 1);
  if (ini > 2) res.push("...");
  for (let p = ini; p <= fin; p++) res.push(p);
  if (fin < totalPaginas - 1) res.push("...");
  res.push(totalPaginas);
  return res;
}

export function TabDocumentosContrato({
  contrato,
  plataformas = [],
  onSubir,
  subiendo,
  analizandoId,
}: {
  contrato: Contrato;
  plataformas?: PlataformaContrato[];
  onSubir: (docId: string, file: File) => void;
  subiendo: { docId: string; pct: number; texto: string } | null;
  analizandoId: string | null;
}) {
  const [cargando, setCargando] = useState(false);
  const [filas, setFilas] = useState<DocumentoFila[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [conteosCat, setConteosCat] = useState<Record<Cat, number>>({
    todos: 0,
    empresa: 0,
    personal: 0,
    equipo: 0,
  });

  // Filtros (Categoría en barra lateral + Estado existente + 3 nuevos sin redundancia)
  const [cat, setCat] = useState<Cat>("todos");
  const [q, setQ] = useState("");
  const [qDebounced, setQDebounced] = useState("");
  const [estado, setEstado] = useState<"" | EstadoCalc>("");
  const [plataforma, setPlataforma] = useState("");
  const [validacionIa, setValidacionIa] = useState<ValidacionIaFiltro>("");
  const [tipoRequisito, setTipoRequisito] = useState<"" | TipoRequisito>("");
  const [plataformasDetectadas, setPlataformasDetectadas] = useState<string[]>([]);

  const [visorId, setVisorId] = useState<string | null>(null);
  const [visorDoc, setVisorDoc] = useState<Documento | null>(null);
  const [ejemplo, setEjemplo] = useState<Ejemplo | null>(null);
  const [editando, setEditando] = useState<string | null>(null);
  const [error, setError] = useState("");
  const analizandoPrevio = useRef<string | null>(null);
  const reqSeqRef = useRef(0);

  // Debounce de búsqueda (300ms) con reseteo de página a 1
  useEffect(() => {
    const t = setTimeout(() => {
      const next = q.trim();
      setQDebounced((prev) => {
        if (prev !== next) setPage(1);
        return next;
      });
    }, 300);
    return () => clearTimeout(t);
  }, [q]);

  // Reset de filtros y página al cambiar de contrato
  useEffect(() => {
    setPage(1);
    setPlataformasDetectadas([]);
  }, [contrato.id]);

  const baseFiltros = useMemo(
    () => ({
      contrato_id: contrato.id,
      ...(estado ? { estado_calc: estado } : {}),
      ...(plataforma ? { plataforma } : {}),
      ...(validacionIa ? { validacion_ia: validacionIa } : {}),
      ...(tipoRequisito ? { tipo_requisito: tipoRequisito } : {}),
      ...(qDebounced ? { search: qDebounced } : {}),
    }),
    [contrato.id, estado, plataforma, validacionIa, tipoRequisito, qDebounced]
  );

  const cargar = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    try {
      setCargando(true);
      setError("");
      const res = await Api.documentos.listar({
        ...baseFiltros,
        ...(cat !== "todos" ? { ambito: cat } : {}),
        page,
        page_size: PAGE_SIZE,
      });
      if (seq !== reqSeqRef.current) return;
      const items = res.items || [];
      setFilas(items);
      setTotal(res.total ?? items.length);
      setTotalPages(Math.max(1, res.total_pages ?? 1));
      const extras = items.map((i) => i.plataforma).filter((p): p is string => Boolean(p));
      if (extras.length > 0) {
        setPlataformasDetectadas((prev) => {
          const merged = new Set([...prev, ...extras]);
          return merged.size === prev.length ? prev : Array.from(merged);
        });
      }
    } catch (e) {
      if (seq === reqSeqRef.current) setError(Api.mensajeError(e));
    } finally {
      if (seq === reqSeqRef.current) setCargando(false);
    }
  }, [baseFiltros, cat, page]);

  // Conteos reales por categoría en servidor (respetando los demás filtros activos)
  const cargarConteos = useCallback(async () => {
    try {
      const [emp, per, eq] = await Promise.all([
        Api.documentos.listar({ ...baseFiltros, ambito: "empresa", page: 1, page_size: 1 }),
        Api.documentos.listar({ ...baseFiltros, ambito: "personal", page: 1, page_size: 1 }),
        Api.documentos.listar({ ...baseFiltros, ambito: "equipo", page: 1, page_size: 1 }),
      ]);
      const nEmp = emp.total ?? 0;
      const nPer = per.total ?? 0;
      const nEq = eq.total ?? 0;
      setConteosCat({
        todos: nEmp + nPer + nEq,
        empresa: nEmp,
        personal: nPer,
        equipo: nEq,
      });
    } catch {
      // Silencioso: el error principal ya se reporta en cargar()
    }
  }, [baseFiltros]);

  useEffect(() => {
    cargar();
  }, [cargar]);

  useEffect(() => {
    cargarConteos();
  }, [cargarConteos]);

  // Recarga cuando termina la revisión IA de una subida hecha desde este tab.
  useEffect(() => {
    if (analizandoPrevio.current && !analizandoId) {
      cargar();
      cargarConteos();
    }
    analizandoPrevio.current = analizandoId;
  }, [analizandoId, cargar, cargarConteos]);

  useEffect(() => {
    if (!visorId) {
      setVisorDoc(null);
      return;
    }
    Api.documentos.detalle(visorId).then(setVisorDoc).catch((e) => setError(Api.mensajeError(e)));
  }, [visorId]);

  const opcionesPlataforma = useMemo(() => {
    const set = new Set<string>();
    plataformas.forEach((p) => {
      if (p.nombre?.trim()) set.add(p.nombre.trim());
    });
    plataformasDetectadas.forEach((n) => {
      if (n.trim()) set.add(n.trim());
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b, "es"));
  }, [plataformas, plataformasDetectadas]);

  const cats: { k: Cat; lbl: string; n: number }[] = [
    { k: "todos", lbl: "Todos los documentos", n: conteosCat.todos },
    { k: "empresa", lbl: "Empresa", n: conteosCat.empresa },
    { k: "personal", lbl: "Personal", n: conteosCat.personal },
    { k: "equipo", lbl: "Equipos / Vehículos", n: conteosCat.equipo },
  ];

  const hayFiltrosActivos = Boolean(
    q.trim() || estado || plataforma || validacionIa || tipoRequisito || cat !== "todos"
  );

  const limpiarFiltros = () => {
    setCat("todos");
    setQ("");
    setQDebounced("");
    setEstado("");
    setPlataforma("");
    setValidacionIa("");
    setTipoRequisito("");
    setPage(1);
  };

  const toggle = async (f: DocumentoFila) => {
    setEditando(f.id);
    try {
      await Api.documentos.editar(f.id, { estado: f.estado === "ok" ? "falta" : "ok" });
      await Promise.all([cargar(), cargarConteos()]);
    } catch (e) {
      setError(Api.mensajeError(e));
    } finally {
      setEditando(null);
    }
  };

  const quitar = async (docId: string, archivoId: string) => {
    if (!confirm("¿Seguro que deseas eliminar este archivo?")) return;
    try {
      await Api.documentos.eliminarArchivo(docId, archivoId);
      if (visorId === docId) {
        const det = await Api.documentos.detalle(docId);
        setVisorDoc(det);
      }
      await Promise.all([cargar(), cargarConteos()]);
    } catch (e) {
      setError(Api.mensajeError(e));
    }
  };

  const descargar = async (docId: string, archivoId: string) => {
    try {
      const res = await Api.documentos.urlDescarga(docId, archivoId);
      window.open(res.download_url, "_blank");
    } catch (e) {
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

  const desde = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const hasta = total === 0 ? 0 : Math.min(total, (page - 1) * PAGE_SIZE + filas.length);
  const paginas = paginasVisibles(page, totalPages);

  return (
    <div className="flex flex-col xl:flex-row gap-5 items-start">
      {/* Sidebar Categorías (selector de Categoría/Ámbito sin duplicarlo en <select>) */}
      <div className="w-full xl:w-[220px] shrink-0 flex flex-col gap-4">
        <div className="bg-white border border-slate-200 rounded-[14px] overflow-hidden shadow-sm">
          <div className="px-3.5 py-3 bg-slate-50 border-b border-slate-200 text-[0.75rem] font-bold text-slate-500 uppercase tracking-wider">
            Categoría
          </div>
          <div className="flex flex-col p-2 gap-1 bg-white" role="tablist" aria-label="Filtrar por categoría">
            {cats.map((c) => (
              <button
                key={c.k}
                type="button"
                role="tab"
                aria-selected={cat === c.k}
                onClick={() => {
                  setCat(c.k);
                  setPage(1);
                }}
                className={`flex justify-between items-center px-3 py-2.5 rounded-[8px] text-[0.82rem] transition-colors ${
                  cat === c.k
                    ? "bg-blue-50/60 text-blue-800 font-bold"
                    : "text-slate-600 hover:bg-slate-50 font-medium"
                }`}
              >
                <span>{c.lbl}</span>
                <span
                  className={`px-2 py-0.5 rounded-[6px] text-[0.68rem] font-bold ${
                    cat === c.k ? "bg-blue-100 text-blue-800" : "bg-slate-100 text-slate-500"
                  }`}
                >
                  {c.n}
                </span>
              </button>
            ))}
          </div>
          <div className="px-3.5 py-3.5 bg-emerald-50 border-t border-slate-200">
            <div className="text-[0.68rem] font-black text-emerald-800 uppercase tracking-wider mb-1 flex items-center gap-1.5">
              <PlatformIcon name="bot" className="w-3.5 h-3.5" /> Vigía IA
            </div>
            <div className="text-[0.72rem] text-emerald-700 leading-snug">
              Revisa cada documento al instante, apenas se sube. Sin cola de validación manual.
            </div>
          </div>
        </div>
      </div>

      {/* Contenido Principal */}
      <div className="flex-1 min-w-0 w-full">
        <div className="flex items-start justify-between mb-3.5 gap-3">
          <div>
            <h3 className="text-[#1E293B] text-[0.95rem] font-bold">Gestor documental</h3>
            <p className="text-[0.78rem] text-slate-500 m-0 mt-0.5">
              Vista consolidada de todos los documentos asociados a este contrato.
            </p>
          </div>
        </div>

        {error && <p className="rounded-lg bg-red-50 px-4 py-2 text-sm text-red-700 mb-4">{error}</p>}

        {/* Filtros funcionales (sin <select> redundante de Categoría) */}
        <div className="view-filters flex flex-wrap gap-2.5 mb-4 items-center">
          <input
            aria-label="Buscar documentos"
            className="flex-1 min-w-[200px] max-w-[320px] bg-white border border-slate-200 rounded-[10px] px-3.5 py-2 text-[0.84rem] text-slate-800 placeholder-slate-400 outline-none shadow-sm focus:border-[#3D62F5]"
            placeholder="Buscar por nombre, código o dueño..."
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <select
            aria-label="Filtrar por tipo de documento"
            className="bg-white border border-slate-200 rounded-[10px] px-3 py-2 text-[0.8rem] text-slate-600 cursor-pointer outline-none shadow-sm focus:border-[#3D62F5]"
            value={tipoRequisito}
            onChange={(e) => {
              setTipoRequisito(e.target.value as "" | TipoRequisito);
              setPage(1);
            }}
          >
            <option value="">Tipo de documento: Todos</option>
            {(Object.keys(TIPO_REQ_LABEL) as TipoRequisito[]).map((k) => (
              <option key={k} value={k}>
                {TIPO_REQ_LABEL[k]}
              </option>
            ))}
          </select>
          <select
            aria-label="Filtrar por plataforma"
            className="bg-white border border-slate-200 rounded-[10px] px-3 py-2 text-[0.8rem] text-slate-600 cursor-pointer outline-none shadow-sm focus:border-[#3D62F5]"
            value={plataforma}
            onChange={(e) => {
              setPlataforma(e.target.value);
              setPage(1);
            }}
          >
            <option value="">Plataforma: Todas</option>
            {opcionesPlataforma.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
          <select
            aria-label="Filtrar por validación IA"
            className="bg-white border border-slate-200 rounded-[10px] px-3 py-2 text-[0.8rem] text-slate-600 cursor-pointer outline-none shadow-sm focus:border-[#3D62F5]"
            value={validacionIa}
            onChange={(e) => {
              setValidacionIa(e.target.value as ValidacionIaFiltro);
              setPage(1);
            }}
          >
            <option value="">Validación IA: Todas</option>
            <option value="validado">Validado</option>
            <option value="con_observaciones">Con observaciones</option>
            <option value="con_errores">Con errores</option>
            <option value="sin_validar">Sin validar</option>
          </select>
          <select
            aria-label="Filtrar por estado"
            className="bg-white border border-slate-200 rounded-[10px] px-3 py-2 text-[0.8rem] text-slate-600 cursor-pointer outline-none shadow-sm focus:border-[#3D62F5]"
            value={estado}
            onChange={(e) => {
              setEstado(e.target.value as "" | EstadoCalc);
              setPage(1);
            }}
          >
            <option value="">Estado: Todos</option>
            <option value="ok">Vigente</option>
            <option value="porvenc">Por vencer</option>
            <option value="venc">Vencido</option>
            <option value="falta">Pendiente</option>
          </select>
          {hayFiltrosActivos && (
            <button
              type="button"
              onClick={limpiarFiltros}
              className="px-3 py-2 rounded-[10px] border border-slate-200 bg-slate-50 text-[0.78rem] font-semibold text-slate-600 hover:bg-slate-100 transition-colors"
            >
              Limpiar
            </button>
          )}
        </div>

        {/* Tabla Documentos */}
        <div className="bg-white border border-slate-200 rounded-[14px] overflow-hidden shadow-sm">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse min-w-[960px]">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200 text-left text-[0.68rem] text-slate-500 font-bold uppercase tracking-wider">
                  <th className="py-3.5 px-4">Cumplido</th>
                  <th className="py-3.5 px-4">Documento</th>
                  <th className="py-3.5 px-4">Plataforma</th>
                  <th className="py-3.5 px-4">Validación IA</th>
                  <th className="py-3.5 px-4">Estado</th>
                  <th className="py-3.5 px-4">Vencimiento</th>
                  <th className="py-3.5 px-4">Archivos</th>
                  <th className="py-3.5 px-4 text-right">Acciones</th>
                </tr>
              </thead>
              <tbody>
                {cargando ? (
                  <tr>
                    <td colSpan={8} className="p-8 text-center text-slate-400 text-[0.85rem]">
                      Cargando documentos...
                    </td>
                  </tr>
                ) : filas.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="p-8 text-center text-slate-400 text-[0.85rem]">
                      No se encontraron documentos para los filtros seleccionados.
                    </td>
                  </tr>
                ) : (
                  filas.map((d) => {
                    const est = d.estado_calc || "falta";
                    const isSubiendo = subiendo?.docId === d.id;
                    const isAnalizando = analizandoId === d.id;
                    const iaInfo = d.ia_resultado ? IA_BADGE[d.ia_resultado] : null;
                    const tipoLbl = d.tipo_requisito ? TIPO_REQ_LABEL[d.tipo_requisito] : null;
                    return (
                      <tr
                        key={d.id}
                        className="border-b border-slate-100 last:border-b-0 hover:bg-slate-50/50 transition-colors"
                      >
                        <td className="py-3 px-4 align-middle">
                          <input
                            type="checkbox"
                            aria-label={`Marcar "${d.titulo}" como cumplido`}
                            checked={d.estado === "ok"}
                            disabled={editando === d.id}
                            onChange={() => toggle(d)}
                            className="w-4 h-4 accent-emerald-600 cursor-pointer disabled:opacity-50"
                          />
                        </td>
                        <td className="py-3 px-4 align-middle">
                          <div className="flex items-center gap-2.5">
                            <PlatformIcon name="file" className="w-4 h-4 text-slate-500 shrink-0" />
                            <div>
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span className="text-[0.82rem] font-bold text-slate-800">{d.titulo}</span>
                                {d.codigo && (
                                  <span className="px-1.5 py-0.5 rounded bg-slate-100 text-[0.62rem] font-mono font-semibold text-slate-500">
                                    {d.codigo}
                                  </span>
                                )}
                              </div>
                              <div className="text-[0.68rem] text-slate-500 mt-0.5">
                                {d.dueno ? `${d.dueno.nombre} · ` : ""}
                                {categoriaDe(d) === "empresa"
                                  ? "Empresa"
                                  : categoriaDe(d) === "personal"
                                  ? "Personal"
                                  : "Equipo"}
                                {tipoLbl ? ` · ${tipoLbl}` : ""}
                                {d.obligatorio ? " · Obligatorio" : ""}
                              </div>
                              {(isSubiendo || isAnalizando) && (
                                <div className="w-48 mt-1.5">
                                  {isSubiendo && subiendo ? (
                                    <Barra pct={subiendo.pct} texto={subiendo.texto} />
                                  ) : (
                                    <span className="text-[0.7rem] font-medium text-indigo-700 animate-pulse inline-flex items-center gap-1">
                                      <PlatformIcon name="bot" className="w-3.5 h-3.5" /> Analizando con IA...
                                    </span>
                                  )}
                                </div>
                              )}
                            </div>
                          </div>
                        </td>
                        <td className="py-3 px-4 align-middle">
                          <div className="h-[22px] min-w-[44px] w-fit px-2 bg-slate-100 rounded-[5px] flex items-center justify-center text-[0.62rem] font-bold text-slate-600">
                            {d.plataforma || "—"}
                          </div>
                        </td>
                        <td className="py-3 px-4 align-middle">
                          {iaInfo ? (
                            <span
                              className={`inline-flex items-center h-5 px-2 rounded-full text-[0.62rem] font-bold whitespace-nowrap ${iaInfo.cls}`}
                            >
                              {iaInfo.lbl}
                            </span>
                          ) : (
                            <span className="inline-flex items-center h-5 px-2 rounded-full text-[0.62rem] font-semibold bg-slate-100 text-slate-500 whitespace-nowrap">
                              Sin validar
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-4 align-middle">
                          <span
                            className={`inline-flex items-center h-5 px-2 rounded-full text-[0.62rem] font-bold uppercase tracking-wider whitespace-nowrap ${
                              est === "ok"
                                ? "bg-emerald-100 text-emerald-700"
                                : est === "porvenc"
                                ? "bg-amber-100 text-amber-700"
                                : est === "venc"
                                ? "bg-red-100 text-red-700"
                                : "bg-slate-100 text-slate-600"
                            }`}
                          >
                            {est === "ok"
                              ? "Vigente"
                              : est === "porvenc"
                              ? "Por vencer"
                              : est === "venc"
                              ? "Vencido"
                              : "Pendiente"}
                          </span>
                        </td>
                        <td className="py-3 px-4 align-middle">
                          <div
                            className={`text-[0.78rem] font-semibold ${
                              est === "venc" ? "text-red-500" : "text-slate-700"
                            }`}
                          >
                            {d.vence || "—"}
                          </div>
                          {d.dias_para_vencer != null && (
                            <div className="text-[0.65rem] text-slate-500 mt-0.5">
                              {d.dias_para_vencer < 0
                                ? `Vencido hace ${-d.dias_para_vencer} días`
                                : `Vence en ${d.dias_para_vencer} días`}
                            </div>
                          )}
                        </td>
                        <td className="py-3 px-4 align-middle">
                          <span className="text-[0.78rem] text-slate-700">{d.archivos_count}</span>
                        </td>
                        <td className="py-3 px-4 align-middle text-right whitespace-nowrap">
                          <label className="inline-flex px-2.5 py-1 border border-blue-200 bg-blue-50/50 rounded-[6px] text-[0.72rem] font-medium text-blue-700 hover:bg-blue-50 transition-colors cursor-pointer mr-1.5">
                            Subir
                            <input
                              type="file"
                              className="hidden"
                              onChange={(e) => {
                                if (e.target.files?.[0]) onSubir(d.id, e.target.files[0]);
                                e.target.value = "";
                              }}
                            />
                          </label>
                          <button
                            type="button"
                            onClick={() => setVisorId(d.id)}
                            className="px-2.5 py-1 border border-slate-200 rounded-[6px] text-[0.72rem] font-medium text-slate-600 hover:bg-slate-50 hover:text-blue-600 transition-colors bg-white mr-1.5"
                          >
                            Ver
                          </button>
                          {d.ejemplo_clave && (
                            <button
                              type="button"
                              onClick={() => verEjemplo(d.ejemplo_clave!)}
                              className="px-2.5 py-1 border border-amber-200 bg-amber-50 rounded-[6px] text-[0.72rem] font-medium text-amber-700 hover:bg-amber-100 transition-colors"
                            >
                              Ejemplo
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {/* Barra inferior .tfoot con paginación de 20 filas */}
          <div className="tfoot flex flex-wrap items-center justify-between gap-3 bg-slate-50 border-t border-slate-200 px-4 py-3 text-[0.78rem] text-slate-600">
            <span>
              {total === 0
                ? "Mostrando 0 de 0 documentos"
                : `Mostrando ${desde}–${hasta} de ${total} documentos`}
            </span>
            {totalPages > 1 && (
              <nav aria-label="Paginación de documentos" className="flex items-center gap-1 flex-wrap">
                <button
                  type="button"
                  disabled={page <= 1 || cargando}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  Anterior
                </button>
                {paginas.map((item, idx) =>
                  item === "..." ? (
                    <span key={`el-${idx}`} className="px-1.5 text-slate-400 select-none">
                      …
                    </span>
                  ) : (
                    <button
                      key={item}
                      type="button"
                      disabled={cargando}
                      aria-current={item === page ? "page" : undefined}
                      onClick={() => setPage(item)}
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
                  disabled={page >= totalPages || cargando}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
                >
                  Siguiente
                </button>
              </nav>
            )}
          </div>
        </div>
      </div>

      {/* Visor con archivos reales */}
      <Modal
        abierto={!!visorId}
        titulo={visorDoc?.titulo ?? "Documento"}
        onCerrar={() => setVisorId(null)}
        ancho="max-w-xl"
      >
        {!visorDoc ? (
          <p className="text-sm text-slate-500">Cargando...</p>
        ) : (
          <div className="flex flex-col gap-3 text-sm">
            <div className="grid grid-cols-2 gap-2 text-[0.8rem]">
              <span className="text-slate-500">Estado</span>
              <b>
                {visorDoc.estado_calc === "ok"
                  ? "Vigente"
                  : visorDoc.estado_calc === "porvenc"
                  ? "Por vencer"
                  : visorDoc.estado_calc === "venc"
                  ? "Vencido"
                  : "Pendiente"}
              </b>
              <span className="text-slate-500">Vence</span>
              <b>{visorDoc.vence || "—"}</b>
              <span className="text-slate-500">Plataforma</span>
              <b>{visorDoc.plataforma || "—"}</b>
              {visorDoc.tipo_requisito && (
                <>
                  <span className="text-slate-500">Tipo de documento</span>
                  <b>{TIPO_REQ_LABEL[visorDoc.tipo_requisito] ?? visorDoc.tipo_requisito}</b>
                </>
              )}
            </div>
            {(visorDoc.archivos || []).length === 0 ? (
              <p className="text-slate-500">
                Sin archivos subidos. Usa «Subir» en la tabla para agregar uno.
              </p>
            ) : (
              <ul className="flex flex-col gap-2 m-0 p-0 list-none">
                {visorDoc.archivos!.map((a) => (
                  <li key={a.id} className="flex items-center gap-2 rounded-lg bg-slate-50 px-3 py-2">
                    <span className="flex-1 truncate font-medium">{a.filename}</span>
                    <button
                      type="button"
                      onClick={() => descargar(visorDoc.id, a.id)}
                      className="text-blue-700 font-semibold hover:underline"
                    >
                      Descargar
                    </button>
                    <button
                      type="button"
                      onClick={() => quitar(visorDoc.id, a.id)}
                      className="text-red-600 font-semibold hover:underline"
                    >
                      Quitar
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <label className="inline-flex w-fit px-3 py-1.5 border border-blue-200 bg-blue-50/50 rounded-lg text-[0.8rem] font-semibold text-blue-700 hover:bg-blue-50 cursor-pointer">
              ↻ Reemplazar / subir nuevo
              <input
                type="file"
                className="hidden"
                onChange={async (e) => {
                  if (e.target.files?.[0] && visorDoc) {
                    onSubir(visorDoc.id, e.target.files[0]);
                    setVisorId(null);
                  }
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        )}
      </Modal>

      {/* Ejemplo del catálogo */}
      <Modal abierto={!!ejemplo} titulo={ejemplo?.nombre ?? ""} onCerrar={() => setEjemplo(null)}>
        {ejemplo && (
          <div className="flex flex-col gap-3 text-sm">
            {ejemplo.referencia && <p className="text-slate-500 m-0">Referencia: {ejemplo.referencia}</p>}
            {ejemplo.campos_clave && ejemplo.campos_clave.length > 0 && (
              <div className="rounded-lg bg-slate-50 p-3">
                <div className="mb-2 font-semibold text-slate-700">Campos clave que valida la IA:</div>
                {ejemplo.campos_clave.map(([k, v], i) => (
                  <div key={i} className="flex justify-between border-b border-slate-200 py-1 last:border-0">
                    <span className="font-medium">{k}</span>
                    <span className="text-slate-500">{v}</span>
                  </div>
                ))}
              </div>
            )}
            {ejemplo.notas && ejemplo.notas.length > 0 && (
              <ul className="list-inside list-disc text-slate-600 m-0 pl-1">
                {ejemplo.notas.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            )}
            {ejemplo.tip && (
              <p className="rounded-lg bg-amber-50 px-3 py-2 text-amber-800 m-0 flex items-start gap-2">
                <PlatformIcon name="bulb" className="w-4 h-4 shrink-0 mt-0.5 text-amber-600" />
                <span>{ejemplo.tip}</span>
              </p>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
