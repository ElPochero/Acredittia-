"use client";

import React, { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import type { Ambito, Faena, PlantillaRequisito } from "@/lib/platform/tipos";
import { Modal, Spinner } from "@/components/shared/ui";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

export interface CrearPlantillaModalProps {
  abierto: boolean;
  onCerrar: () => void;
  onCreada: (plantilla: any) => void;
  faenas: Faena[];
}

type TemplateItem = PlantillaRequisito & { template_id?: string };

const AMBITOS_CONFIG: { key: Ambito; label: string; icon: PlatformIconName }[] = [
  { key: "empresa", label: "Empresa", icon: "building" },
  { key: "personal", label: "Personal", icon: "users" },
  { key: "equipo", label: "Equipos", icon: "truck" },
  { key: "emsipor", label: "Licencia Interna", icon: "idcard" },
];

function getTemplateId(t: TemplateItem): string {
  return String(t.template_id || t.id || "");
}

export function CrearPlantillaModal({
  abierto,
  onCerrar,
  onCreada,
  faenas,
}: CrearPlantillaModalProps) {
  const [nombre, setNombre] = useState("");
  const [descripcion, setDescripcion] = useState("");
  const [faenaId, setFaenaId] = useState("");
  const [ambitoTab, setAmbitoTab] = useState<Ambito>("empresa");
  const [busquedaReq, setBusquedaReq] = useState("");
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [cargandoReqs, setCargandoReqs] = useState(false);
  const [seleccionados, setSeleccionados] = useState<Record<Ambito, string[]>>({
    empresa: [],
    personal: [],
    equipo: [],
    emsipor: [],
  });
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!abierto) return;
    setError(null);
    setCargandoReqs(true);
    Api.requisitos
      .templates({ page_size: 100 })
      .then((res) => {
        const items = (res.items || []) as TemplateItem[];
        setTemplates(items);
        // Preseleccionar los obligatorios por defecto si aún no hay selección
        const inicial: Record<Ambito, string[]> = {
          empresa: [],
          personal: [],
          equipo: [],
          emsipor: [],
        };
        items.forEach((t) => {
          const id = getTemplateId(t);
          if (id && t.obligatorio && t.ambito in inicial) {
            inicial[t.ambito].push(id);
          }
        });
        setSeleccionados(inicial);
      })
      .catch((err) => {
        setError(Api.mensajeError(err));
      })
      .finally(() => setCargandoReqs(false));
  }, [abierto]);

  const templatesPorId = useMemo(() => {
    const map = new Map<string, TemplateItem>();
    templates.forEach((t) => {
      const id = getTemplateId(t);
      if (id) map.set(id, t);
    });
    return map;
  }, [templates]);

  const templatesDelAmbito = useMemo(() => {
    const q = busquedaReq.trim().toLowerCase();
    return templates.filter((t) => {
      if (t.ambito !== ambitoTab) return false;
      if (!q) return true;
      return (
        t.titulo.toLowerCase().includes(q) ||
        (t.codigo || "").toLowerCase().includes(q) ||
        (t.tipo || "").toLowerCase().includes(q)
      );
    });
  }, [templates, ambitoTab, busquedaReq]);

  const resumenConteos = useMemo(() => {
    let total = 0;
    let obligatorios = 0;
    const porAmbito: Record<Ambito, number> = {
      empresa: seleccionados.empresa.length,
      personal: seleccionados.personal.length,
      equipo: seleccionados.equipo.length,
      emsipor: seleccionados.emsipor.length,
    };
    (Object.values(seleccionados) as string[][]).forEach((ids) => {
      ids.forEach((id) => {
        total += 1;
        if (templatesPorId.get(id)?.obligatorio) obligatorios += 1;
      });
    });
    return { total, obligatorios, opcionales: total - obligatorios, porAmbito };
  }, [seleccionados, templatesPorId]);

  const toggleReq = (ambito: Ambito, id: string) => {
    setSeleccionados((prev) => {
      const actual = prev[ambito];
      const existe = actual.includes(id);
      return {
        ...prev,
        [ambito]: existe ? actual.filter((x) => x !== id) : [...actual, id],
      };
    });
  };

  const seleccionarTodosAmbito = (ambito: Ambito) => {
    const ids = templatesDelAmbito.map(getTemplateId).filter(Boolean);
    setSeleccionados((prev) => {
      const merged = Array.from(new Set([...prev[ambito], ...ids]));
      return { ...prev, [ambito]: merged };
    });
  };

  const limpiarAmbito = (ambito: Ambito) => {
    setSeleccionados((prev) => ({ ...prev, [ambito]: [] }));
  };

  const resetForm = () => {
    setNombre("");
    setDescripcion("");
    setFaenaId("");
    setBusquedaReq("");
    setAmbitoTab("empresa");
    setError(null);
  };

  const handleClose = () => {
    if (guardando) return;
    resetForm();
    onCerrar();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!nombre.trim()) {
      setError("Ingresa un nombre para la plantilla.");
      return;
    }
    if (resumenConteos.total === 0) {
      setError("Selecciona al menos un requisito en cualquiera de los ámbitos.");
      return;
    }

    const faenaSel = faenas.find((f) => String(f.id) === faenaId);
    setGuardando(true);
    try {
      const creada = await Api.contratos.crearPlantilla({
        nombre: nombre.trim(),
        descripcion: descripcion.trim() || null,
        faena_id: faenaId || null,
        mandante: faenaSel?.mandante || null,
        requisitos_por_ambito: seleccionados,
      });
      toast.success(`Plantilla «${creada.nombre}» guardada (${resumenConteos.total} requisitos)`);
      resetForm();
      onCreada(creada);
    } catch (err) {
      setError(Api.mensajeError(err));
    } finally {
      setGuardando(false);
    }
  };

  return (
    <Modal
      abierto={abierto}
      titulo="Crear plantilla de requisitos"
      onCerrar={handleClose}
      ancho="max-w-3xl"
    >
      <form onSubmit={handleSubmit} className="space-y-4 text-xs">
        {error && (
          <div
            role="alert"
            className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 flex items-center gap-2 font-medium"
          >
            <PlatformIcon name="alert" className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* Datos generales */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label htmlFor="pl-nombre" className="block font-semibold text-slate-700 mb-1">
              Nombre de la plantilla *
            </label>
            <input
              id="pl-nombre"
              type="text"
              required
              value={nombre}
              onChange={(e) => setNombre(e.target.value)}
              placeholder="Ej. Estándar Minería Zona Norte 2026"
              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
            />
          </div>

          <div>
            <label htmlFor="pl-faena" className="block font-semibold text-slate-700 mb-1">
              Faena de referencia (opcional)
            </label>
            <select
              id="pl-faena"
              value={faenaId}
              onChange={(e) => setFaenaId(e.target.value)}
              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
            >
              <option value="">Cualquier faena (plantilla transversal)</option>
              {faenas.map((f) => (
                <option key={f.id} value={String(f.id)}>
                  {f.nombre} — {f.mandante}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <label htmlFor="pl-desc" className="block font-semibold text-slate-700 mb-1">
            Descripción (opcional)
          </label>
          <input
            id="pl-desc"
            type="text"
            value={descripcion}
            onChange={(e) => setDescripcion(e.target.value)}
            placeholder="Ej. Requisitos base exigidos para servicios de transporte y mantención en faena"
            className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
          />
        </div>

        {/* Resumen en vivo */}
        <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="chip por-iniciar">
              {resumenConteos.total} requisitos seleccionados
            </span>
            <span className="chip vencido">
              {resumenConteos.obligatorios} obligatorios
            </span>
            <span className="chip inactivo">
              {resumenConteos.opcionales} opcionales
            </span>
          </div>
          <span className="text-[11px] text-slate-500">
            Reutilizable al crear nuevos contratos
          </span>
        </div>

        {/* Selector de ámbitos */}
        <div className="border border-slate-200 rounded-xl overflow-hidden">
          <div className="flex flex-wrap border-b border-slate-200 bg-slate-50">
            {AMBITOS_CONFIG.map((a) => {
              const active = ambitoTab === a.key;
              return (
                <button
                  key={a.key}
                  type="button"
                  onClick={() => {
                    setAmbitoTab(a.key);
                    setBusquedaReq("");
                  }}
                  className={`px-3.5 py-2.5 text-xs font-semibold flex items-center gap-1.5 border-b-2 transition-colors ${
                    active
                      ? "border-blue-600 text-blue-700 bg-white"
                      : "border-transparent text-slate-500 hover:text-slate-700"
                  }`}
                >
                  <PlatformIcon name={a.icon} className="w-3.5 h-3.5" />
                  <span>{a.label}</span>
                  <span
                    className={`ml-1 px-1.5 py-0.5 rounded-full text-[10px] font-bold ${
                      active ? "bg-blue-100 text-blue-700" : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {resumenConteos.porAmbito[a.key]}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Barra interna de búsqueda y selección rápida */}
          <div className="p-2.5 bg-white border-b border-slate-100 flex flex-wrap items-center justify-between gap-2">
            <div className="relative flex-1 min-w-[180px]">
              <span className="absolute inset-y-0 left-2.5 flex items-center pointer-events-none text-slate-400">
                <PlatformIcon name="search" className="w-3.5 h-3.5" />
              </span>
              <input
                type="text"
                value={busquedaReq}
                onChange={(e) => setBusquedaReq(e.target.value)}
                placeholder="Filtrar requisitos en este ámbito..."
                className="w-full pl-8 pr-3 py-1.5 bg-slate-50 border border-slate-200 rounded-lg text-xs focus:bg-white focus:outline-none focus:border-blue-500"
              />
            </div>
            <div className="flex items-center gap-2 text-[11px]">
              <button
                type="button"
                onClick={() => seleccionarTodosAmbito(ambitoTab)}
                className="font-semibold text-blue-600 hover:text-blue-800 px-2 py-1 rounded hover:bg-blue-50"
              >
                Seleccionar todos
              </button>
              <span className="text-slate-300">|</span>
              <button
                type="button"
                onClick={() => limpiarAmbito(ambitoTab)}
                className="font-semibold text-slate-500 hover:text-slate-700 px-2 py-1 rounded hover:bg-slate-100"
              >
                Limpiar
              </button>
            </div>
          </div>

          {/* Lista de requisitos del ámbito */}
          <div className="max-h-60 overflow-y-auto divide-y divide-slate-100 bg-white">
            {cargandoReqs ? (
              <div className="p-8 text-center text-slate-400">
                <Spinner />
                <p className="mt-2">Cargando catálogo de requisitos...</p>
              </div>
            ) : templatesDelAmbito.length === 0 ? (
              <div className="p-6 text-center text-slate-400">
                No hay requisitos disponibles en este ámbito para tu búsqueda.
              </div>
            ) : (
              templatesDelAmbito.map((t) => {
                const tid = getTemplateId(t);
                const checked = seleccionados[ambitoTab].includes(tid);
                return (
                  <label
                    key={tid}
                    className={`flex items-center justify-between gap-3 px-3.5 py-2.5 cursor-pointer transition-colors ${
                      checked ? "bg-blue-50/40" : "hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleReq(ambitoTab, tid)}
                        className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                      />
                      <div className="min-w-0">
                        <div className="font-semibold text-slate-800 truncate">{t.titulo}</div>
                        <div className="text-[11px] text-slate-400">
                          {t.codigo ? `${t.codigo} · ` : ""}
                          {t.tipo ? `${t.tipo} · ` : ""}
                          {t.vigencia_meses ? `Vigencia ${t.vigencia_meses} meses` : "Vigencia permanente"}
                        </div>
                      </div>
                    </div>
                    <span
                      className={`shrink-0 chip ${t.obligatorio ? "vencido" : "inactivo"}`}
                      style={{ fontSize: "0.65rem" }}
                    >
                      {t.obligatorio ? "Obligatorio" : "Opcional"}
                    </span>
                  </label>
                );
              })
            )}
          </div>
        </div>

        <div className="pt-3 border-t border-slate-100 flex items-center justify-end gap-2.5">
          <button
            type="button"
            onClick={handleClose}
            disabled={guardando}
            className="btn-outline"
          >
            Cancelar
          </button>
          <button
            type="submit"
            disabled={guardando || !nombre.trim() || resumenConteos.total === 0}
            className="btn-primary disabled:opacity-50"
          >
            <PlatformIcon name="plus" className="w-3.5 h-3.5" />
            {guardando ? "Guardando plantilla..." : `Guardar plantilla (${resumenConteos.total})`}
          </button>
        </div>
      </form>
    </Modal>
  );
}
