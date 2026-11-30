"use client";

import React, { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import type { Faena } from "@/lib/platform/tipos";
import { Modal } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

export interface NuevaFaenaModalProps {
  abierto: boolean;
  onCerrar: () => void;
  onCreada: (faena: Faena) => void;
  mandantesSugeridos?: string[];
}

const MANDANTES_BASE = [
  "Antofagasta Minerals",
  "BHP",
  "Codelco",
  "Anglo American",
  "Lundin Mining",
  "Teck",
  "Collahuasi",
  "SQM",
  "Capstone Copper",
  "Kinross",
];

const GRUPOS_SUGERIDOS = [
  "Antofagasta Minerals",
  "BHP",
  "Codelco",
  "Anglo American",
  "Lundin Mining",
  "Teck",
  "SQM",
  "Otra",
];

const REGIONES_CHILE = [
  "Arica y Parinacota",
  "Tarapacá",
  "Antofagasta",
  "Atacama",
  "Coquimbo",
  "Valparaíso",
  "Metropolitana",
  "O'Higgins",
  "Maule",
  "Ñuble",
  "Biobío",
  "La Araucanía",
  "Los Ríos",
  "Los Lagos",
  "Aysén",
  "Magallanes",
];

const SECTORES = [
  { value: "mineria", label: "Minería" },
  { value: "energia", label: "Energía" },
  { value: "construccion", label: "Construcción" },
  { value: "industrial", label: "Industrial" },
  { value: "otro", label: "Otro" },
];

export function NuevaFaenaModal({
  abierto,
  onCerrar,
  onCreada,
  mandantesSugeridos = [],
}: NuevaFaenaModalProps) {
  const [nombre, setNombre] = useState("");
  const [mandante, setMandante] = useState("");
  const [grupo, setGrupo] = useState("");
  const [region, setRegion] = useState("");
  const [sector, setSector] = useState("mineria");
  const [mandantesApi, setMandantesApi] = useState<string[]>([]);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!abierto) return;
    setError(null);
    Api.contratos
      .mandantes()
      .then((res) => setMandantesApi(res.items || []))
      .catch(() => {});
  }, [abierto]);

  const sugerenciasMandante = useMemo(() => {
    const set = new Set<string>();
    [...mandantesSugeridos, ...mandantesApi, ...MANDANTES_BASE].forEach((m) => {
      const limpio = (m || "").trim();
      if (limpio && limpio.toLowerCase() !== "sin mandante") set.add(limpio);
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b, "es"));
  }, [mandantesSugeridos, mandantesApi]);

  const resetForm = () => {
    setNombre("");
    setMandante("");
    setGrupo("");
    setRegion("");
    setSector("mineria");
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
    const nombreLimpio = nombre.trim();
    const mandanteLimpio = mandante.trim();
    if (!nombreLimpio) {
      setError("El nombre de la faena es obligatorio.");
      return;
    }
    if (!mandanteLimpio) {
      setError("El mandante es obligatorio.");
      return;
    }

    setGuardando(true);
    try {
      const creada = await Api.faenas.crear({
        nombre: nombreLimpio,
        mandante: mandanteLimpio,
        grupo: grupo.trim() || "Otra",
        region: region || undefined,
        sector: sector || "mineria",
      });
      toast.success(`Faena «${creada.nombre}» creada correctamente`);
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
      titulo="Nueva faena"
      onCerrar={handleClose}
      ancho="max-w-lg"
    >
      <form onSubmit={handleSubmit} className="space-y-4 text-xs">
        <p className="text-slate-500 leading-relaxed">
          Registra una nueva faena operacional y asóciala a su empresa mandante para habilitarla en contratos y acreditación.
        </p>

        {error && (
          <div
            role="alert"
            className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 flex items-center gap-2 font-medium"
          >
            <PlatformIcon name="alert" className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div>
          <label htmlFor="faena-nombre" className="block font-semibold text-slate-700 mb-1">
            Nombre de la faena *
          </label>
          <input
            id="faena-nombre"
            type="text"
            required
            value={nombre}
            onChange={(e) => setNombre(e.target.value)}
            placeholder="Ej. Minera Centinela, Proyecto Quebrada Blanca..."
            className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
          />
        </div>

        <div>
          <label htmlFor="faena-mandante" className="block font-semibold text-slate-700 mb-1">
            Empresa mandante *
          </label>
          <input
            id="faena-mandante"
            type="text"
            required
            list="mandantes-sugeridos-list"
            value={mandante}
            onChange={(e) => setMandante(e.target.value)}
            placeholder="Ej. Antofagasta Minerals, Codelco, BHP..."
            className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
          />
          <datalist id="mandantes-sugeridos-list">
            {sugerenciasMandante.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label htmlFor="faena-grupo" className="block font-semibold text-slate-700 mb-1">
              Grupo / Holding
            </label>
            <input
              id="faena-grupo"
              type="text"
              list="grupos-sugeridos-list"
              value={grupo}
              onChange={(e) => setGrupo(e.target.value)}
              placeholder="Ej. Antofagasta Minerals, Otra"
              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
            />
            <datalist id="grupos-sugeridos-list">
              {GRUPOS_SUGERIDOS.map((g) => (
                <option key={g} value={g} />
              ))}
            </datalist>
          </div>

          <div>
            <label htmlFor="faena-sector" className="block font-semibold text-slate-700 mb-1">
              Sector
            </label>
            <select
              id="faena-sector"
              value={sector}
              onChange={(e) => setSector(e.target.value)}
              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
            >
              {SECTORES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <label htmlFor="faena-region" className="block font-semibold text-slate-700 mb-1">
            Región
          </label>
          <select
            id="faena-region"
            value={region}
            onChange={(e) => setRegion(e.target.value)}
            className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-slate-800 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500"
          >
            <option value="">Selecciona una región (opcional)</option>
            {REGIONES_CHILE.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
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
            disabled={guardando || !nombre.trim() || !mandante.trim()}
            className="btn-primary disabled:opacity-50"
          >
            <PlatformIcon name="plus" className="w-3.5 h-3.5" />
            {guardando ? "Creando faena..." : "Crear faena"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
