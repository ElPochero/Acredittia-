"use client";

import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { Modal } from "@/components/shared/ui";
import type { Contrato, ContratoPatch, EstadoContrato } from "@/lib/platform/tipos";

interface EditarContratoModalProps {
  abierto: boolean;
  onCerrar: () => void;
  contrato: Contrato | null;
  onGuardado: (actualizado: Contrato) => void;
}

const ESTADOS_OPCIONES: { value: EstadoContrato; label: string }[] = [
  { value: "vigente", label: "Vigente" },
  { value: "en_evaluacion", label: "En evaluación" },
  { value: "terminado", label: "Terminado" },
];

export function EditarContratoModal({
  abierto,
  onCerrar,
  contrato,
  onGuardado,
}: EditarContratoModalProps) {
  const [nombre, setNombre] = useState("");
  const [codigo, setCodigo] = useState("");
  const [mandante, setMandante] = useState("");
  const [unidadNegocio, setUnidadNegocio] = useState("");
  const [unidades, setUnidades] = useState<string[]>([]);
  const [fechaInicio, setFechaInicio] = useState("");
  const [fechaTermino, setFechaTermino] = useState("");
  const [sinVigencia, setSinVigencia] = useState(false);
  const [renovacionAuto, setRenovacionAuto] = useState(false);
  const [estado, setEstado] = useState<EstadoContrato>("vigente");
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!abierto || !contrato) return;
    setNombre(contrato.nombre || "");
    setCodigo(contrato.codigo || "");
    setMandante(contrato.mandante || contrato.faena?.mandante || "");
    setUnidadNegocio(contrato.unidad_negocio || "");
    setFechaInicio(contrato.fecha_inicio ? contrato.fecha_inicio.slice(0, 10) : "");
    setFechaTermino(contrato.fecha_termino ? contrato.fecha_termino.slice(0, 10) : "");
    setSinVigencia(!contrato.fecha_termino);
    setRenovacionAuto(Boolean(contrato.renovacion_automatica));
    setEstado((contrato.estado as EstadoContrato) || "vigente");
    setError(null);

    Api.contratos
      .unidadesNegocio()
      .then((res) => setUnidades((res.items || []).map((u) => u.nombre)))
      .catch(() => setUnidades([]));
  }, [abierto, contrato]);

  if (!contrato) return null;

  const esTerminado = contrato.estado === "terminado";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!nombre.trim()) {
      setError("El nombre del contrato es obligatorio.");
      return;
    }
    if (!sinVigencia && fechaInicio && fechaTermino && fechaTermino < fechaInicio) {
      setError("La fecha de término no puede ser anterior a la fecha de inicio.");
      return;
    }

    const patch: ContratoPatch = {};
    if (nombre.trim() !== (contrato.nombre || "")) patch.nombre = nombre.trim();
    const codNorm = codigo.trim() || null;
    if (codNorm !== (contrato.codigo || null)) patch.codigo = codNorm;
    const mandNorm = mandante.trim() || null;
    if (mandNorm !== (contrato.mandante || null)) patch.mandante = mandNorm;
    const uniNorm = unidadNegocio.trim() || null;
    if (uniNorm !== (contrato.unidad_negocio || null)) patch.unidad_negocio = uniNorm;

    const iniNorm = fechaInicio || null;
    if (iniNorm !== (contrato.fecha_inicio ? contrato.fecha_inicio.slice(0, 10) : null)) {
      patch.fecha_inicio = iniNorm;
    }
    const finNorm = sinVigencia ? null : fechaTermino || null;
    if (finNorm !== (contrato.fecha_termino ? contrato.fecha_termino.slice(0, 10) : null)) {
      patch.fecha_termino = finNorm;
    }
    if (renovacionAuto !== Boolean(contrato.renovacion_automatica)) {
      patch.renovacion_automatica = renovacionAuto;
    }
    if (estado !== contrato.estado) {
      patch.estado = estado;
    }

    if (Object.keys(patch).length === 0) {
      toast.info("No se realizaron cambios en el contrato.");
      onCerrar();
      return;
    }

    setGuardando(true);
    try {
      const actualizado = await Api.contratos.editar(contrato.id, patch);
      toast.success("Contrato actualizado correctamente.");
      onGuardado(actualizado);
      onCerrar();
    } catch (err) {
      setError(Api.mensajeError(err));
    } finally {
      setGuardando(false);
    }
  };

  return (
    <Modal
      abierto={abierto}
      onCerrar={() => (!guardando ? onCerrar() : null)}
      titulo="Editar contrato"
      ancho="max-w-lg"
    >
      {esTerminado ? (
        <div className="space-y-4 text-sm text-slate-600">
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
            Este contrato se encuentra en estado <strong>Terminado</strong> y no admite modificaciones.
          </div>
          <div className="flex justify-end">
            <button type="button" onClick={onCerrar} className="btn-outline">
              Cerrar
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4 text-xs">
          {error && (
            <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-red-700 font-medium">
              {error}
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="sm:col-span-2">
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-nombre">
                Nombre del contrato *
              </label>
              <input
                id="edit-ct-nombre"
                type="text"
                required
                value={nombre}
                onChange={(e) => setNombre(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-codigo">
                Código / N° contrato
              </label>
              <input
                id="edit-ct-codigo"
                type="text"
                value={codigo}
                onChange={(e) => setCodigo(e.target.value)}
                placeholder="Ej: CT-2026-01"
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-estado">
                Estado
              </label>
              <select
                id="edit-ct-estado"
                value={estado}
                onChange={(e) => setEstado(e.target.value as EstadoContrato)}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500"
              >
                {ESTADOS_OPCIONES.map((op) => (
                  <option key={op.value} value={op.value}>
                    {op.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-mandante">
                Mandante
              </label>
              <input
                id="edit-ct-mandante"
                type="text"
                value={mandante}
                onChange={(e) => setMandante(e.target.value)}
                placeholder="Ej: Codelco"
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-unidad">
                Unidad de negocio
              </label>
              <select
                id="edit-ct-unidad"
                value={unidadNegocio}
                onChange={(e) => setUnidadNegocio(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500"
              >
                <option value="">Sin unidad asignada</option>
                {unidades.map((u) => (
                  <option key={u} value={u}>
                    {u}
                  </option>
                ))}
                {unidadNegocio && !unidades.includes(unidadNegocio) && (
                  <option value={unidadNegocio}>{unidadNegocio}</option>
                )}
              </select>
            </div>

            <div>
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-inicio">
                Fecha de inicio
              </label>
              <input
                id="edit-ct-inicio"
                type="date"
                value={fechaInicio}
                onChange={(e) => setFechaInicio(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block font-bold text-slate-700 mb-1" htmlFor="edit-ct-fin">
                Fecha de término
              </label>
              <input
                id="edit-ct-fin"
                type="date"
                disabled={sinVigencia}
                value={sinVigencia ? "" : fechaTermino}
                onChange={(e) => setFechaTermino(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-blue-500 disabled:bg-slate-100 disabled:text-slate-400"
              />
            </div>
          </div>

          <div className="flex flex-col gap-2 pt-1">
            <label className="inline-flex items-center gap-2 text-slate-700 font-medium cursor-pointer">
              <input
                type="checkbox"
                checked={sinVigencia}
                onChange={(e) => setSinVigencia(e.target.checked)}
                className="rounded border-slate-300"
              />
              Contrato indefinido (sin fecha de término)
            </label>
            <label className="inline-flex items-center gap-2 text-slate-700 font-medium cursor-pointer">
              <input
                type="checkbox"
                checked={renovacionAuto}
                onChange={(e) => setRenovacionAuto(e.target.checked)}
                className="rounded border-slate-300"
              />
              Renovación automática habilitada
            </label>
          </div>

          <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
            <button
              type="button"
              onClick={onCerrar}
              disabled={guardando}
              className="btn-outline"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={guardando}
              className="btn-primary disabled:opacity-50"
            >
              {guardando ? "Guardando..." : "Guardar cambios"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
