"use client";
import React, { useState, useEffect } from "react";
import Link from "next/link";
import * as Api from "@/lib/platform/cliente";
import { Contrato, DocumentoFila, Matriz, PlataformaContrato, Sujeto, TrabajadorIn } from "@/lib/platform/tipos";
import { Paginador, Modal } from "@/components/shared/ui";
import { toast } from "sonner";
import { normalizarRut, validarRut } from "@/lib/platform/rut";
import SubjectDetail from "@/components/platform/SubjectDetail";
import { GoogleSheetsModal } from "./GoogleSheetsModal";
import { AgendarExamenModal } from "@/components/platform/AgendarExamenModal";
import { SincronizarRrhhModal } from "@/components/platform/SincronizarRrhhModal";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

const AVATAR_COLORS = ["#3D62F5", "#059669", "#7C3AED", "#D97706", "#0F766E", "#DB2777"];

function inicialesNombre(nombre?: string | null): string {
  const parts = (nombre || "").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0] || ""}${parts[1][0] || ""}`.toUpperCase();
}

function colorAvatar(nombre?: string | null): string {
  const s = (nombre || "").trim();
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}

interface TabPersonalContratoProps {
  contrato: Contrato;
  plataformas: PlataformaContrato[];
  onConductoresChange?: () => void;
}

export function TabPersonalContrato({ contrato, plataformas, onConductoresChange }: TabPersonalContratoProps) {
  const [personal, setPersonal] = useState<Api.Pagina<Sujeto> | null>(null);
  const [selectedWorkerId, setSelectedWorkerId] = useState<string | null>(null);
  const [showGSheets, setShowGSheets] = useState(false);
  const [agendarTrabajador, setAgendarTrabajador] = useState<Sujeto | null>(null);
  const [page, setPage] = useState(1);
  const [cargando, setCargando] = useState(false);
  const [vista, setVista] = useState<'lista' | 'cuadricula' | 'hoja'>('lista');
  const [matriz, setMatriz] = useState<Matriz | null>(null);
  const [cargandoMatriz, setCargandoMatriz] = useState(false);
  const [showAddWorker, setShowAddWorker] = useState(false);
  const [newWorker, setNewWorker] = useState<TrabajadorIn>({
    nombre: "",
    rut: "",
    cargo: "",
    telefono: "",
    email: "",
    es_conductor: false,
    contrato_id: contrato.id
  });
  const [creando, setCreando] = useState(false);
  // Errores de validación inline bajo cada campo (reemplazan alertas nativas).
  const [errorRut, setErrorRut] = useState<string | null>(null);
  const [errorForm, setErrorForm] = useState<string | null>(null);

  // Re-asignación desde el listado maestro de la empresa (Feedback punto 2).
  const [showImportar, setShowImportar] = useState(false);
  const [maestro, setMaestro] = useState<Sujeto[]>([]);
  const [selImportar, setSelImportar] = useState<Set<string>>(new Set());
  const [importando, setImportando] = useState(false);

  const abrirImportar = async () => {
    setShowImportar(true);
    try {
      const res = await Api.personal.listar({ page_size: 100 });
      const enContrato = new Set(list.map(s => s.rut));
      setMaestro((res.items || []).map(s => s.rut && enContrato.has(s.rut) ? null : s)
        .filter(Boolean) as Sujeto[]);
    } catch (e: any) {
      toast.error(e.message || "Error al cargar el listado general");
    }
  };

  const aplicarImportar = async () => {
    if (!selImportar.size || importando) return;
    setImportando(true);
    try {
      const out = await Api.contratos.importarPersonal(contrato.id, Array.from(selImportar));
      toast.success(`Importados ${out.importados} trabajadores · ${out.documentos_reutilizados} documentos reutilizados`);
      setShowImportar(false);
      setSelImportar(new Set());
      cargar();
      onConductoresChange?.();
    } catch (e: any) {
      toast.error(e.message || "Error al importar");
    } finally {
      setImportando(false);
    }
  };

  // Filtros de la tabla (en memoria sobre la página cargada).
  const [busqueda, setBusqueda] = useState("");
  const [filtroPlataforma, setFiltroPlataforma] = useState("Todas");
  const [filtroEstado, setFiltroEstado] = useState("Todos");
  const [filtroAcreditacion, setFiltroAcreditacion] = useState("Todas");
  const [filtroFaena, setFiltroFaena] = useState("Todas");
  const [filtroCargo, setFiltroCargo] = useState("Todos");
  const [docsAmbito, setDocsAmbito] = useState<DocumentoFila[]>([]);
  const [showRrhhSync, setShowRrhhSync] = useState(false);

  const toggleConduce = async (id: string, actual: boolean) => {
    try {
      // Optimistic update
      setPersonal(prev => prev ? {
        ...prev,
        items: prev.items.map(s => s.id === id ? { ...s, es_conductor: !actual } : s)
      } : null);
      
      await Api.personal.editar(id, { es_conductor: !actual });
      onConductoresChange?.();
      toast.success("Trabajador actualizado");
    } catch (e: any) {
      toast.error(e.message || "Error al actualizar trabajador");
      cargar(); // revert
    }
  };

  const handleAddWorker = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorRut(null);
    setErrorForm(null);
    if (!newWorker.nombre || !newWorker.rut || !newWorker.cargo) {
      if (!newWorker.rut) setErrorRut("Ingrese el RUT del trabajador");
      if (!newWorker.nombre || !newWorker.cargo) {
        setErrorForm("Complete nombre y cargo");
      }
      return;
    }
    if (!validarRut(newWorker.rut)) {
      setErrorRut("RUT inválido. Puede escribir «19.112.466-9», «19112466-9» o «191124669»");
      return;
    }
    setCreando(true);
    try {
      await Api.personal.crear(newWorker);
      toast.success("Trabajador agregado correctamente");
      setShowAddWorker(false);
      setNewWorker({ nombre: "", rut: "", cargo: "", telefono: "", email: "", es_conductor: false, contrato_id: contrato.id });
      cargar();
      onConductoresChange?.();
    } catch (e: any) {
      const cod = e.code || "";
      if (cod === "RUT_INVALIDO" || cod === "RUT_DUPLICADO") {
        setErrorRut(cod === "RUT_DUPLICADO"
          ? "Ese RUT ya está registrado en este contrato"
          : e.message || "RUT inválido");
      } else {
        toast.error(e.message || "Error al agregar trabajador");
      }
    } finally {
      setCreando(false);
    }
  };

  const descargarExcel = () => {
    if (!list.length) {
      toast.error("No hay personal para descargar");
      return;
    }
    const header = "Nombre,RUT,Cargo,Conduce,Faena,Estado,Cumplimiento\n";
    const csv = list.map(s => {
      const pct = s.stats?.cumplimiento_pct || 0;
      const estadoStr = s.estado === 'ok' ? 'Acreditado' : s.estado === 'venc' ? 'Vencido' : s.estado === 'baja' ? 'Suspendido' : 'Por acreditar';
      return `"${s.nombre}","${s.rut || ''}","${s.cargo || ''}",${s.es_conductor ? 'Si' : 'No'},"${contrato.faena?.nombre}","${estadoStr}","${pct}%"`;
    }).join("\n");
    
    const blob = new Blob([new Uint8Array([0xEF, 0xBB, 0xBF]), header + csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.setAttribute("download", `Personal_${contrato.nombre || 'contrato'}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    toast.success("Planilla generada correctamente");
  };

  const cargar = async () => {
    try {
      setCargando(true);
      const [res, resDocs] = await Promise.all([
        Api.contratos.personal(contrato.id, { page, page_size: 50 }),
        Api.documentos
          .listar({ contrato_id: contrato.id, ambito: "personal", page_size: 100 })
          .catch(() => ({ items: [] as DocumentoFila[] })),
      ]);
      setPersonal(res);
      setDocsAmbito(resDocs.items || []);
    } catch (e) {
      console.error("Error al cargar personal", e);
    } finally {
      setCargando(false);
    }
  };

  const cargarMatriz = async () => {
    try {
      setCargandoMatriz(true);
      const res = await Api.contratos.matriz(contrato.id, {
        tipo: "personal",
        incluir_opcionales: true,
        page,
        page_size: 50,
      });
      setMatriz(res);
    } catch (e) {
      console.error("Error al cargar matriz de personal", e);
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

  const list = personal ? personal.items : [];

  const ESTADO_LBL: Record<string, string> = { ok: "Acreditado", venc: "Vencido", baja: "Suspendido", proc: "Por acreditar", falta: "Por acreditar" };
  const acredLblDe = (pct: number) => (pct >= 70 ? "Completa" : pct >= 40 ? "Incompleta" : "Sin acreditar");
  const plataformasFila = plataformas.map((p) => p.nombre).filter(Boolean);
  const chipsFila = plataformasFila.slice(0, 2);

  // Opciones derivadas de la propia lista de trabajadores.
  const opcionesEstado = Array.from(new Set(list.map((s) => s.estado))).filter(Boolean);
  const opcionesCargo = Array.from(new Set(list.map((s) => s.cargo).filter(Boolean))) as string[];
  const opcionesFaena = Array.from(new Set(list.map((s) => s.contrato?.faena).filter(Boolean))) as string[];

  const visibles = list.filter((s) => {
    if (busqueda.trim()) {
      const q = busqueda.toLowerCase();
      if (!`${s.nombre} ${s.rut || ""} ${s.cargo || ""}`.toLowerCase().includes(q)) return false;
    }
    if (filtroEstado !== "Todos" && (ESTADO_LBL[s.estado] || s.estado) !== filtroEstado) return false;
    if (filtroAcreditacion !== "Todas" && acredLblDe(s.stats?.cumplimiento_pct || 0) !== filtroAcreditacion) return false;
    if (filtroCargo !== "Todos" && (s.cargo || "") !== filtroCargo) return false;
    if (filtroFaena !== "Todas" && (s.contrato?.faena || "") !== filtroFaena) return false;
    if (filtroPlataforma !== "Todas" && !chipsFila.includes(filtroPlataforma)) return false;
    return true;
  });
  
  // En lugar de globales precisas (que requerirían un endpoint de stats de personal), 
  // usamos las stats del contrato para lo básico y el resto aproximado o en 0.
  const total = contrato.stats?.personal?.total || 0;
  const acred = contrato.stats?.personal?.acreditados || 0;
  
  // Calculamos la proporción basada en la página actual para los otros KPIs (solo visual referencial)
  const porAcred = list.filter(s => s.estado === 'proc' || s.estado === 'falta').length;
  const venc = list.filter(s => s.estado === 'venc').length;
  const suspend = list.filter(s => s.estado === 'baja').length;

  const kpis = [
    { ic: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-slate-700"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"></path><circle cx="9" cy="7" r="4"></circle><path d="M23 21v-2a4 4 0 0 0-3-3.87"></path><path d="M16 3.13a4 4 0 0 1 0 7.75"></path></svg>
    ), lbl: 'Total personal', n: total, sub: 'personas', c: '#64748B', border: 'border-slate-300' },
    { ic: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-emerald-600"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>
    ), lbl: 'Acreditados', n: acred, sub: `${Math.round((acred / (total || 1)) * 100)}% del total`, c: '#15803d', border: 'border-emerald-500' },
    { ic: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-red-600"><circle cx="12" cy="12" r="10"></circle><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"></line></svg>
    ), lbl: 'Vencidos', n: venc, sub: `${Math.round((venc / (total || 1)) * 100)}% del total`, c: '#b91c1c', border: 'border-red-500' },
    { ic: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-amber-600"><path d="M21.21 15.89A10 10 0 1 1 8 2.83"></path><path d="M22 12A10 10 0 0 0 12 2v10z"></path></svg>
    ), lbl: 'En proceso', n: porAcred, sub: `${Math.round((porAcred / (total || 1)) * 100)}% del total`, c: '#b45309', border: 'border-amber-500' },
    { ic: (
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-slate-500"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect><path d="M7 11V7a5 5 0 0 1 10 0v4"></path></svg>
    ), lbl: 'Bloqueados', n: suspend, sub: `${Math.round((suspend / (total || 1)) * 100)}% del total`, c: '#64748b', border: 'border-slate-500' }
  ];

  // Estadísticas reales de documentos del ámbito personal del contrato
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

  if (selectedWorkerId) {
    return (
      <div className="w-full">
        <SubjectDetail
          tipo="personal"
          id={selectedWorkerId}
          contratoIdContext={contrato.id}
          onBack={() => {
            setSelectedWorkerId(null);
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
        <div className="flex items-start justify-between flex-wrap mb-4 gap-3">
          <div className="min-w-[220px] flex-1">
            <h3 className="text-[#1E293B] text-[0.95rem] font-bold">Personal del contrato</h3>
            <p className="text-[0.78rem] text-slate-500 m-0 mt-0.5">Consulta y gestiona todo el personal asociado a este contrato.</p>
          </div>
          <div className="flex gap-2 items-center flex-wrap justify-end">
            <div className="flex items-center bg-white border border-slate-200 rounded-lg p-0.5 shadow-sm mr-2 h-[34px]">
              <button 
                onClick={() => setVista('lista')}
                className={`px-3 h-full font-bold text-[0.75rem] rounded-md flex items-center justify-center gap-1.5 transition-colors ${vista === 'lista' ? 'bg-white text-slate-800 shadow-[0_1px_2px_rgba(0,0,0,0.05)] border border-slate-200' : 'bg-transparent text-slate-500 hover:text-slate-700'}`}
              >
                <span className="text-sm">≡</span> Lista
              </button>
              <button 
                onClick={() => setVista('cuadricula')}
                className={`px-3 h-full font-bold text-[0.75rem] rounded-md flex items-center justify-center gap-1.5 transition-colors ${vista === 'cuadricula' ? 'bg-white text-slate-800 shadow-[0_1px_2px_rgba(0,0,0,0.05)] border border-slate-200' : 'bg-transparent text-slate-500 hover:text-slate-700'}`}
              >
                <span className="text-sm">⊞</span> Cuadrícula
              </button>
            </div>
            <button
              onClick={() => setShowGSheets(true)}
              className="h-[34px] px-3 bg-white border border-slate-200 text-emerald-700 rounded-lg text-[0.75rem] font-bold hover:bg-slate-50 transition-colors shadow-sm flex items-center justify-center gap-1.5"
            >
              <PlatformIcon name="chart" className="w-4 h-4 text-emerald-600" />
              Hoja de cálculo
            </button>
            <button onClick={() => setShowAddWorker(true)} className="h-[34px] px-3 bg-blue-600 text-white rounded-lg text-[0.75rem] font-bold hover:bg-blue-700 transition-colors shadow-sm flex items-center justify-center gap-1.5">
              + Agregar trabajador
            </button>
            <button onClick={abrirImportar} className="h-[34px] px-3 bg-white border border-slate-200 text-slate-700 rounded-lg text-[0.75rem] font-bold hover:bg-slate-50 transition-colors shadow-sm flex items-center justify-center gap-1.5">
              ↓ Desde listado general
            </button>
            <button
              type="button"
              onClick={() => setShowRrhhSync(true)}
              className="h-[34px] px-3 bg-white border border-slate-200 text-teal-700 rounded-lg text-[0.75rem] font-bold hover:bg-teal-50 transition-colors shadow-sm flex items-center justify-center gap-1.5 cursor-pointer"
            >
              <PlatformIcon name="plug" className="w-3.5 h-3.5" /> BUK / Talana
            </button>
          </div>
        </div>

        <div className="flex gap-4 mb-5 flex-wrap">
          {kpis.map((k, i) => (
            <div key={i} className={`bg-white rounded-xl px-4 py-3 flex flex-col min-w-[130px] flex-1 shadow-sm border border-slate-200 border-t-[3px] ${k.border}`}>
              <div className="text-[0.72rem] font-semibold text-slate-500 mb-1 flex items-center gap-1.5 w-full">
                {k.ic} <span className="mt-0.5">{k.lbl}</span>
              </div>
              <div className="flex items-end gap-2 mb-1 mt-1">
                <span className="text-[1.3rem] font-extrabold text-[#0F172A] leading-none">{k.n}</span>
              </div>
              <div className="text-[0.7rem] font-medium mt-1" style={{ color: k.c }}>{k.sub}</div>
            </div>
          ))}
        </div>

        <div className="flex flex-wrap gap-2.5 mb-4 items-center">
          <input value={busqueda} onChange={(e) => setBusqueda(e.target.value)} className="flex-1 min-w-[200px] max-w-[360px] bg-white border border-slate-200 rounded-[10px] px-3.5 py-2.5 text-[0.88rem] text-slate-800 placeholder-slate-400 outline-none shadow-sm" placeholder="Buscar por nombre, RUT o cargo..." />
          <select value={filtroPlataforma} onChange={(e) => setFiltroPlataforma(e.target.value)} className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-500 cursor-pointer outline-none shadow-sm">
            <option value="Todas">Plataforma: Todas</option>
            {plataformasFila.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <select value={filtroEstado} onChange={(e) => setFiltroEstado(e.target.value)} className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-500 cursor-pointer outline-none shadow-sm">
            <option value="Todos">Estado: Todos</option>
            {Array.from(new Set(opcionesEstado.map((e) => ESTADO_LBL[e] || e))).map((lbl) => <option key={lbl} value={lbl}>{lbl}</option>)}
          </select>
          <select value={filtroAcreditacion} onChange={(e) => setFiltroAcreditacion(e.target.value)} className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-500 cursor-pointer outline-none shadow-sm">
            <option value="Todas">Acreditación: Todas</option>
            {["Completa", "Incompleta", "Sin acreditar"].map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
          <select value={filtroFaena} onChange={(e) => setFiltroFaena(e.target.value)} className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-500 cursor-pointer outline-none shadow-sm">
            <option value="Todas">Faena: Todas</option>
            {opcionesFaena.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
          <select value={filtroCargo} onChange={(e) => setFiltroCargo(e.target.value)} className="bg-white border border-slate-200 rounded-[10px] px-3 py-2.5 text-[0.82rem] text-slate-500 cursor-pointer outline-none shadow-sm">
            <option value="Todos">Cargo: Todos</option>
            {opcionesCargo.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>

          {cargando ? (
            <div className="p-8 text-center text-slate-500 text-sm">Cargando personal...</div>
          ) : vista === 'hoja' ? (
            <div className="overflow-x-auto overflow-y-auto max-h-[520px] rounded-xl border border-slate-200 bg-white shadow-sm mb-4">
              <table className="w-full min-w-[860px] text-left border-collapse border border-slate-300">
                <thead>
                  <tr className="bg-slate-100 border-b border-slate-300 text-[0.62rem] text-slate-600 font-bold uppercase tracking-wider">
                    <th className="p-1.5 border-r border-slate-300 text-center w-7">#</th>
                    <th className="p-1.5 pl-2 border-r border-slate-300 whitespace-nowrap">Nombre</th>
                    <th className="p-1.5 border-r border-slate-300 whitespace-nowrap">RUT</th>
                    <th className="p-1.5 border-r border-slate-300 whitespace-nowrap">Cargo</th>
                    <th className="p-1.5 border-r border-slate-300 whitespace-nowrap">Conduce</th>
                    <th className="p-1.5 border-r border-slate-300 whitespace-nowrap">Faena</th>
                    <th className="p-1.5 border-r border-slate-300 whitespace-nowrap">Estado</th>
                    <th className="p-1.5 border-r border-slate-300 whitespace-nowrap">Acreditación</th>
                    <th className="p-1.5 whitespace-nowrap">Ficha</th>
                  </tr>
                </thead>
                <tbody>
                  {visibles.map((s, i) => {
                    const pctNum = s.stats?.cumplimiento_pct || 0;
                    const estLbl = s.estado === 'ok' ? 'Acreditado' : s.estado === 'venc' ? 'Vencido' : s.estado === 'baja' ? 'Suspendido' : 'Por acreditar';
                    return (
                      <tr key={s.id} className={`border-b border-slate-200 text-[0.7rem] ${i % 2 ? 'bg-slate-50/50' : 'bg-white'} hover:bg-amber-50/60 transition-colors`}>
                        <td className="p-1.5 border-r border-slate-200 text-center text-slate-400">{i + 1}</td>
                        <td className="p-1.5 pl-2 border-r border-slate-200">
                          <button type="button" onClick={() => setSelectedWorkerId(s.id)} className="font-bold text-blue-700 hover:underline text-left cursor-pointer">{s.nombre}</button>
                        </td>
                        <td className="p-1.5 border-r border-slate-200 text-slate-600 whitespace-nowrap">{s.rut}</td>
                        <td className="p-1.5 border-r border-slate-200 text-slate-700 whitespace-nowrap">{s.cargo}</td>
                        <td className="p-1.5 border-r border-slate-200 text-center">{s.es_conductor ? 'Sí' : 'No'}</td>
                        <td className="p-1.5 border-r border-slate-200 text-slate-700 whitespace-nowrap">{contrato.faena?.nombre}</td>
                        <td className="p-1.5 border-r border-slate-200 whitespace-nowrap">{estLbl}</td>
                        <td className="p-1.5 border-r border-slate-200 whitespace-nowrap">{acredLblDe(pctNum)} ({pctNum}%)</td>
                        <td className="p-1.5 whitespace-nowrap flex items-center gap-2">
                          <button type="button" onClick={() => setSelectedWorkerId(s.id)} className="text-blue-600 font-bold hover:underline cursor-pointer">Ver ficha</button>
                          <button type="button" onClick={() => setAgendarTrabajador(s)} className="text-slate-600 hover:text-blue-700 font-medium cursor-pointer inline-flex items-center gap-1" title="Agendar examen o curso">
                            <PlatformIcon name="calendar" className="w-3.5 h-3.5" /> Agendar
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {visibles.length === 0 && !cargando && (
                    <tr>
                      <td colSpan={9} className="p-6 text-center text-slate-500 text-sm border border-slate-300">
                        {list.length === 0 ? "Sin personal registrado" : "Sin resultados para los filtros aplicados"}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          ) : vista === 'lista' ? (
            <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm mb-4">
              <table className="w-full min-w-[1100px] text-left border-collapse">
                <thead>
                  <tr className="bg-white border-b border-slate-200 text-[0.65rem] text-slate-400 font-bold uppercase tracking-wider text-left">
                    <th className="p-4 pl-5 whitespace-nowrap">Nombre</th>
                    <th className="p-4 whitespace-nowrap">RUT</th>
                    <th className="p-4 whitespace-nowrap">Cargo</th>
                    <th className="p-4 whitespace-nowrap">Conduce</th>
                    <th className="p-4 whitespace-nowrap">Faena</th>
                    <th className="p-4 whitespace-nowrap">Plataformas</th>
                    <th className="p-4 whitespace-nowrap">Estado</th>
                    <th className="p-4 whitespace-nowrap">Acreditación</th>
                    <th className="p-4 text-center pr-5 whitespace-nowrap">Acciones</th>
                  </tr>
                </thead>
                <tbody>
                  {visibles.map(s => {
                    const pct = s.stats?.cumplimiento_pct || 0;
                    const acredLbl = pct >= 70 ? 'Completa' : pct >= 40 ? 'Incompleta' : 'Sin acreditar';
                    const estLbl = s.estado === 'ok' ? 'Acreditado' : s.estado === 'venc' ? 'Vencido' : s.estado === 'baja' ? 'Suspendido' : 'Por acreditar';
                    
                    return (
                      <tr key={s.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50 transition-colors bg-white">
                        <td className="p-4 pl-5 align-top">
                          <div className="flex items-start gap-3">
                            <div
                              className="w-8 h-8 rounded-full flex items-center justify-center text-[0.72rem] font-bold text-white shrink-0 mt-1 shadow-sm select-none"
                              style={{ backgroundColor: colorAvatar(s.nombre) }}
                              aria-hidden="true"
                            >
                              {inicialesNombre(s.nombre)}
                            </div>
                            <div className="flex flex-col">
                              <button type="button" onClick={() => setSelectedWorkerId(s.id)} className="text-[0.75rem] font-bold text-blue-700 hover:text-blue-800 leading-tight bg-[#EEF2FF] px-2.5 py-1.5 rounded-lg inline-block break-words text-left cursor-pointer">
                                {s.nombre}
                              </button>
                            </div>
                          </div>
                        </td>
                        <td className="p-4 text-[0.75rem] text-slate-500 font-medium align-top pt-5 whitespace-nowrap">{s.rut}</td>
                        <td className="p-4 text-[0.75rem] font-medium text-slate-700 leading-tight align-top pt-5 min-w-[100px] whitespace-nowrap">{s.cargo}</td>
                        <td className="p-4 align-top pt-5">
                          <div className="flex items-center gap-1.5">
                            <button 
                              type="button"
                              onClick={() => toggleConduce(s.id, s.es_conductor)}
                              className={`w-8 h-[18px] rounded-full relative shadow-inner flex items-center cursor-pointer transition-colors ${s.es_conductor ? 'bg-[#3B82F6]' : 'bg-slate-300'}`}
                            >
                              <div className={`w-[14px] h-[14px] bg-white rounded-full absolute shadow-sm transition-transform ${s.es_conductor ? 'right-[2px]' : 'left-[2px]'}`}></div>
                            </button>
                            <span className={`text-[0.7rem] font-bold ${s.es_conductor ? 'text-slate-700' : 'text-slate-400'}`}>
                              {s.es_conductor ? 'Sí' : 'No'}
                            </span>
                          </div>
                        </td>
                        <td className="p-4 text-[0.75rem] font-medium text-slate-700 leading-tight align-top pt-5 min-w-[90px] whitespace-nowrap">{contrato.faena?.nombre}</td>
                        <td className="p-4 align-top pt-5">
                          <div className="flex items-center gap-1">
                            {chipsFila.map((p) => (
                              <span key={p} className="text-[0.65rem] font-bold text-emerald-700 bg-emerald-50 px-1.5 py-0.5 rounded whitespace-nowrap">{p}</span>
                            ))}
                          </div>
                        </td>
                        <td className="p-4 align-top pt-4">
                          <span className={`px-2.5 py-1 rounded-md text-[0.7rem] font-bold whitespace-nowrap ${
                            s.estado === 'ok' ? 'bg-emerald-50 text-emerald-600' :
                            s.estado === 'venc' ? 'bg-red-50 text-red-600' :
                            s.estado === 'baja' ? 'bg-slate-100 text-slate-600' : 'bg-amber-50 text-amber-600'
                          }`}>
                            {estLbl}
                          </span>
                        </td>
                        <td className="p-4 align-top pt-4">
                          <span className={`px-2.5 py-1 rounded-md border text-[0.7rem] font-bold bg-white whitespace-nowrap ${
                            pct >= 70 ? 'border-emerald-200 text-emerald-600' :
                            pct >= 40 ? 'border-amber-200 text-amber-600' : 'border-red-200 text-red-600'
                          }`}>
                            {acredLbl}
                          </span>
                        </td>
                        <td className="p-4 align-top pt-4 pr-5">
                          <button type="button" onClick={() => setSelectedWorkerId(s.id)} className="text-[0.7rem] text-blue-600 font-bold hover:bg-[#E0E7FF] bg-[#EEF2FF] w-full text-center py-1.5 rounded-lg leading-tight transition-colors block cursor-pointer">
                            Ver perfil
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {visibles.length === 0 && !cargando && (
                    <tr>
                      <td colSpan={9} className="p-6 text-center text-slate-500 text-sm">
                        {list.length === 0 ? "Sin personal registrado" : "Sin resultados para los filtros aplicados"}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          ) : vista === 'cuadricula' ? (
            <div className="mb-4">
              {cargandoMatriz && !matriz ? (
                <div className="p-8 text-center text-slate-500 text-sm bg-white rounded-xl border border-slate-200">
                  Cargando matriz de cumplimiento...
                </div>
              ) : (() => {
                const hayFiltroLocal = Boolean(
                  busqueda.trim() ||
                  filtroEstado !== "Todos" ||
                  filtroAcreditacion !== "Todas" ||
                  filtroCargo !== "Todos" ||
                  filtroFaena !== "Todas" ||
                  filtroPlataforma !== "Todas"
                );
                const visiblesIds = new Set(visibles.map((v) => v.id));
                const filasMatriz = (matriz?.filas || []).filter(
                  (f) => !hayFiltroLocal || visiblesIds.has(f.sujeto_id)
                );
                const columnas = matriz?.columnas || [];

                if (filasMatriz.length === 0) {
                  return (
                    <div className="p-8 text-center text-slate-500 text-sm bg-white rounded-xl border border-slate-200">
                      {list.length === 0 ? "Sin personal registrado" : "Sin resultados para los filtros aplicados"}
                    </div>
                  );
                }

                return (
                  <>
                    <div className="cuad-wrap">
                      <table className="cuad-table">
                        <thead>
                          <tr>
                            <th style={{ minWidth: "200px" }}>Trabajador</th>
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
                                  <div className="flex items-center gap-2.5 min-w-[180px]">
                                    <span
                                      className="w-7 h-7 rounded-full flex items-center justify-center text-[0.68rem] font-bold text-white shrink-0 select-none"
                                      style={{ backgroundColor: colorAvatar(f.nombre) }}
                                      aria-hidden="true"
                                    >
                                      {inicialesNombre(f.nombre)}
                                    </span>
                                    <div className="min-w-0">
                                      <button
                                        type="button"
                                        onClick={() => setSelectedWorkerId(f.sujeto_id)}
                                        className="text-[0.78rem] font-bold text-blue-700 hover:underline text-left block truncate max-w-[155px] cursor-pointer bg-transparent border-0 p-0"
                                        title={f.nombre}
                                      >
                                        {f.nombre}
                                      </button>
                                      <div className="text-[0.65rem] text-slate-500 font-normal truncate max-w-[155px]">
                                        {f.cargo || "Sin cargo"} · {f.cumplimiento_pct}%
                                      </div>
                                    </div>
                                  </div>
                                </td>
                                {columnas.length === 0 ? (
                                  <td style={{ textAlign: "left", paddingLeft: "14px" }}>
                                    <div className="flex items-center justify-between gap-3 text-xs text-slate-500">
                                      <span>Sin documentos registrados aún</span>
                                      <button
                                        type="button"
                                        onClick={() => setSelectedWorkerId(f.sujeto_id)}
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
                                        <span className="text-slate-300 text-xs select-none" title="No aplica">
                                          —
                                        </span>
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
                                    est === "ok"
                                      ? "Al día"
                                      : est === "porvenc"
                                      ? "Por vencer"
                                      : est === "venc"
                                      ? "Vencido"
                                      : "Falta"
                                  }${celda.vence ? ` (vence ${celda.vence})` : ""}`;
                                  return (
                                    <td key={idx} className={cellCls}>
                                      <button
                                        type="button"
                                        onClick={() => setSelectedWorkerId(f.sujeto_id)}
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
                        Las columnas de la cuadrícula aparecen automáticamente al registrar requisitos o documentos en los trabajadores del contrato.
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
                        · {columnas.length} {columnas.length === 1 ? "requisito" : "requisitos"} · {filasMatriz.length} {filasMatriz.length === 1 ? "persona" : "personas"}
                      </span>
                    </div>
                    )}
                  </>
                );
              })()}
            </div>
          ) : null}
        
        {personal && personal.total_pages > 1 && (
          <div className="flex justify-between items-center bg-white border border-slate-200 rounded-xl px-4 py-2 shadow-sm text-[0.8rem]">
            <span className="text-slate-500">Mostrando {(page - 1) * 50 + 1} a {Math.min(page * 50, personal.total)} de {personal.total} personas</span>
            <Paginador page={page} totalPaginas={personal.total_pages} total={personal.total} etiqueta="trabajadores" onPagina={setPage} />
          </div>
        )}
      </div>

      <div className="w-full xl:w-[260px] shrink-0 flex flex-col gap-4">
        {/* Cumplimiento Card */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm">
          <div className="flex justify-between items-center mb-5">
            <h3 className="font-bold text-[0.85rem] text-slate-800 leading-tight">Cumplimiento<br/>personal</h3>
            <span className="text-[0.68rem] font-semibold bg-slate-100 text-slate-600 rounded px-2 py-0.5">
              {totDocs} docs
            </span>
          </div>
          {totDocs === 0 ? (
            <div className="py-6 text-center text-xs text-slate-400">Sin documentos de personal registrados</div>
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
            <button type="button" onClick={() => setFiltroEstado("Vencido")} className="text-[0.7rem] text-blue-600 font-bold cursor-pointer hover:underline bg-transparent border-0 p-0 leading-tight">Ver<br/>todos</button>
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

      <Modal abierto={showAddWorker} titulo="Agregar Trabajador" onCerrar={() => setShowAddWorker(false)} ancho="max-w-md">
        <form onSubmit={handleAddWorker} className="flex flex-col gap-4">
          <div>
            <label htmlFor="rut_trabajador" className="block text-[0.75rem] font-bold text-slate-700 mb-1">RUT *</label>
            <input
              id="rut_trabajador"
              type="text"
              aria-invalid={!!errorRut || undefined}
              aria-describedby={errorRut ? "rut_trabajador_error" : undefined}
              className={`w-full bg-white border rounded-lg px-3 py-2 text-[0.85rem] text-slate-800 outline-none ${errorRut ? 'border-red-400 ring-1 ring-red-200' : 'border-slate-200 focus:ring-1 focus:ring-blue-300'}`}
              placeholder="Ej. 19.112.466-9, 19112466-9 o 191124669"
              value={newWorker.rut || ''}
              onChange={e => {
                setErrorRut(null);
                setNewWorker({...newWorker, rut: e.target.value});
              }}
              onBlur={() => {
                if (newWorker.rut && !validarRut(newWorker.rut)) {
                  setErrorRut("RUT inválido. Puede escribir «19.112.466-9», «19112466-9» o «191124669»");
                }
              }}
            />
            {errorRut && (
              <p id="rut_trabajador_error" role="alert" className="mt-1.5 text-[0.72rem] font-semibold text-red-600 flex items-center gap-1">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" /> {errorRut}
              </p>
            )}
            {errorForm && (
              <p role="alert" className="mt-1.5 text-[0.72rem] font-semibold text-red-600 flex items-center gap-1">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" /> {errorForm}
              </p>
            )}
          </div>
          <div>
            <label className="block text-[0.75rem] font-bold text-slate-700 mb-1">Nombre Completo *</label>
            <input 
              type="text" 
              className="w-full bg-white border border-slate-200 rounded-lg px-3 py-2 text-[0.85rem] text-slate-800 outline-none" 
              placeholder="Ej. Juan Pérez" 
              value={newWorker.nombre}
              onChange={e => setNewWorker({...newWorker, nombre: e.target.value})}
            />
          </div>
          <div>
            <label className="block text-[0.75rem] font-bold text-slate-700 mb-1">Cargo *</label>
            <input 
              type="text" 
              className="w-full bg-white border border-slate-200 rounded-lg px-3 py-2 text-[0.85rem] text-slate-800 outline-none" 
              placeholder="Ej. Conductor de Bus" 
              value={newWorker.cargo || ''}
              onChange={e => setNewWorker({...newWorker, cargo: e.target.value})}
            />
          </div>
          <div className="flex gap-4">
            <div className="flex-1">
              <label className="block text-[0.75rem] font-bold text-slate-700 mb-1">Teléfono</label>
              <input 
                type="text" 
                className="w-full bg-white border border-slate-200 rounded-lg px-3 py-2 text-[0.85rem] text-slate-800 outline-none" 
                placeholder="Ej. +56912345678" 
                value={newWorker.telefono || ''}
                onChange={e => setNewWorker({...newWorker, telefono: e.target.value})}
              />
            </div>
            <div className="flex-1">
              <label className="block text-[0.75rem] font-bold text-slate-700 mb-1">Email</label>
              <input 
                type="email" 
                className="w-full bg-white border border-slate-200 rounded-lg px-3 py-2 text-[0.85rem] text-slate-800 outline-none" 
                placeholder="correo@ejemplo.com" 
                value={newWorker.email || ''}
                onChange={e => setNewWorker({...newWorker, email: e.target.value})}
              />
            </div>
          </div>
          <div className="flex items-center gap-2 mt-2">
            <input 
              type="checkbox" 
              id="es_conductor_check"
              className="w-4 h-4 cursor-pointer"
              checked={newWorker.es_conductor || false}
              onChange={e => setNewWorker({...newWorker, es_conductor: e.target.checked})}
            />
            <label htmlFor="es_conductor_check" className="text-[0.85rem] text-slate-700 font-medium cursor-pointer">
              Este trabajador es conductor (requiere requisitos adicionales)
            </label>
          </div>
          
          <div className="flex justify-end gap-2 mt-4">
            <button 
              type="button" 
              onClick={() => setShowAddWorker(false)}
              className="px-4 py-2 border border-slate-200 text-slate-600 font-bold text-[0.85rem] rounded-lg hover:bg-slate-50"
            >
              Cancelar
            </button>
            <button 
              type="submit" 
              disabled={creando}
              className="px-4 py-2 bg-blue-600 text-white font-bold text-[0.85rem] rounded-lg hover:bg-blue-700 disabled:opacity-50"
            >
              {creando ? "Guardando..." : "Agregar trabajador"}
            </button>
          </div>
        </form>
      </Modal>

      <Modal abierto={showImportar} titulo="Re-asignar desde el listado general" onCerrar={() => setShowImportar(false)} ancho="max-w-lg">
        <div className="flex flex-col gap-3">
          <p className="text-[0.78rem] text-slate-500">
            Trabajadores de la empresa todavía no asignados a este contrato. Al
            reasignarlos se reutilizan sus documentos vigentes ya cargados en
            otros contratos, sin volver a subir los archivos.
          </p>
          <div className="max-h-[320px] overflow-y-auto border border-slate-200 rounded-lg divide-y divide-slate-100">
            {maestro.length === 0 && (
              <div className="p-4 text-center text-slate-400 text-xs">
                No hay trabajadores pendientes de asignar a este contrato.
              </div>
            )}
            {maestro.map(s => (
              <label key={s.id} className="flex items-center gap-3 p-2.5 hover:bg-slate-50 cursor-pointer">
                <input
                  type="checkbox"
                  className="w-4 h-4"
                  checked={selImportar.has(s.id)}
                  onChange={e => {
                    const n = new Set(selImportar);
                    if (e.target.checked) n.add(s.id); else n.delete(s.id);
                    setSelImportar(n);
                  }}
                />
                <span
                  className="w-7 h-7 rounded-full flex items-center justify-center text-[0.68rem] font-bold text-white shrink-0 select-none"
                  style={{ backgroundColor: colorAvatar(s.nombre) }}
                  aria-hidden="true"
                >
                  {inicialesNombre(s.nombre)}
                </span>
                <span className="text-[0.8rem] font-semibold text-slate-800">{s.nombre}</span>
                <span className="text-[0.7rem] text-slate-400">{s.rut}</span>
                <span className="ml-auto text-[0.7rem] text-slate-500 truncate max-w-[140px]">{s.contrato?.faena || "— Sin asignar"}</span>
              </label>
            ))}
          </div>
          <div className="flex justify-end gap-2 mt-2">
            <button
              type="button"
              onClick={() => setShowImportar(false)}
              className="px-4 py-2 border border-slate-200 text-slate-600 font-bold text-[0.85rem] rounded-lg hover:bg-slate-50"
            >
              Cancelar
            </button>
            <button
              type="button"
              onClick={aplicarImportar}
              disabled={importando || selImportar.size === 0}
              className="px-4 py-2 bg-blue-600 text-white font-bold text-[0.85rem] rounded-lg hover:bg-blue-700 disabled:opacity-50"
            >
              {importando ? "Importando..." : `Asignar ${selImportar.size || ""}`}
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
        tabInicial="personal"
      />

      {agendarTrabajador && (
        <AgendarExamenModal
          sujeto={agendarTrabajador}
          contratoId={contrato.id}
          abierto={!!agendarTrabajador}
          onCerrar={() => setAgendarTrabajador(null)}
          onSaved={() => cargar()}
        />
      )}

      <SincronizarRrhhModal
        abierto={showRrhhSync}
        onCerrar={() => setShowRrhhSync(false)}
        contratoIdInicial={contrato.id}
        contratoNombre={contrato.nombre}
        onImportado={() => {
          cargar();
          if (vista === "cuadricula") cargarMatriz();
        }}
      />
    </div>
  );
}
