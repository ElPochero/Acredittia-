"use client";

import React, { useEffect, useState } from "react";
import { toast } from "sonner";
import { Modal, Spinner } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import * as Api from "@/lib/platform/cliente";
import type {
  UnidadNegocioDetalle,
  UnidadNegocioNivel,
} from "@/lib/platform/tipos";

interface UnidadesNegocioModalProps {
  abierto: boolean;
  onCerrar: () => void;
  unidadInicialId?: string | null;
  unidadInicialNombre?: string | null;
  soloLectura?: boolean;
  onCambio?: () => void;
}

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export function UnidadesNegocioModal({
  abierto,
  onCerrar,
  unidadInicialId,
  unidadInicialNombre,
  soloLectura = false,
  onCambio,
}: UnidadesNegocioModalProps) {
  const [unidades, setUnidades] = useState<UnidadNegocioDetalle[]>([]);
  const [selId, setSelId] = useState<string | null>(null);
  const [cargando, setCargando] = useState(false);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nuevaUnidad, setNuevaUnidad] = useState("");
  const [confirmEliminar, setConfirmEliminar] = useState(false);
  const [avisoInvitados, setAvisoInvitados] = useState<string | null>(null);

  // Inputs por nivel para agregar persona sin perder estado entre niveles
  const [personaInputs, setPersonaInputs] = useState<
    Record<string, { nombre: string; email: string }>
  >({});

  const cargar = async (preferId?: string | null, preferNombre?: string | null) => {
    setCargando(true);
    setError(null);
    try {
      const res = await Api.empresa.unidadesNegocio();
      const items = res.items || [];
      setUnidades(items);
      setSelId((prev) => {
        if (preferId && items.some((u) => u.id === preferId)) return preferId;
        if (preferNombre) {
          const hit = items.find(
            (u) => u.nombre.toLowerCase() === preferNombre.toLowerCase(),
          );
          if (hit) return hit.id;
        }
        if (prev && items.some((u) => u.id === prev)) return prev;
        return items[0]?.id ?? null;
      });
    } catch (e) {
      setError(Api.mensajeError(e));
    } finally {
      setCargando(false);
    }
  };

  useEffect(() => {
    if (!abierto) return;
    setNuevaUnidad("");
    setAvisoInvitados(null);
    setConfirmEliminar(false);
    setPersonaInputs({});
    cargar(unidadInicialId, unidadInicialNombre);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [abierto, unidadInicialId, unidadInicialNombre]);

  const unidadActual = unidades.find((u) => u.id === selId) || unidades[0] || null;

  const persistirUnidad = async (
    unidadId: string,
    cambios: { nombre?: string; color?: string; niveles?: UnidadNegocioNivel[] },
    mensajeOk?: string,
  ) => {
    if (soloLectura) return;
    setGuardando(true);
    setError(null);
    try {
      const res = await Api.empresa.actualizarUnidadNegocio(unidadId, cambios);
      setUnidades(res.items || []);
      if (res.invitados && res.invitados.length > 0) {
        const detalle = res.invitados
          .map((inv) =>
            inv._dev_clave
              ? `${inv.nombre} (${inv.email} · clave temporal: ${inv._dev_clave})`
              : `${inv.nombre} (${inv.email})`,
          )
          .join(", ");
        setAvisoInvitados(
          `Acceso automático activado e invitación enviada a: ${detalle}.`,
        );
      }
      if (mensajeOk) toast.success(mensajeOk);
      onCambio?.();
    } catch (e) {
      const msg = Api.mensajeError(e);
      setError(msg);
      toast.error(msg);
      cargar(unidadId);
    } finally {
      setGuardando(false);
    }
  };

  const handleCrearUnidad = async (e: React.FormEvent) => {
    e.preventDefault();
    const nombre = nuevaUnidad.trim();
    if (!nombre || soloLectura) {
      if (!nombre) toast.error("Escribe el nombre de la unidad de negocio");
      return;
    }
    setGuardando(true);
    setError(null);
    try {
      const res = await Api.empresa.crearUnidadNegocio({ nombre });
      setUnidades(res.items || []);
      setSelId(res.item.id);
      setNuevaUnidad("");
      setConfirmEliminar(false);
      toast.success("Unidad creada con 3 niveles base: ajústalos a tu organización");
      onCambio?.();
    } catch (err) {
      const msg = Api.mensajeError(err);
      setError(msg);
      toast.error(msg);
    } finally {
      setGuardando(false);
    }
  };

  const handleEliminarUnidad = async () => {
    if (!unidadActual || unidadActual.es_base || soloLectura) return;
    if (!confirmEliminar) {
      setConfirmEliminar(true);
      setTimeout(() => setConfirmEliminar(false), 4000);
      return;
    }
    setGuardando(true);
    setError(null);
    try {
      const res = await Api.empresa.eliminarUnidadNegocio(unidadActual.id);
      const items = res.items || [];
      setUnidades(items);
      setSelId(items[0]?.id ?? null);
      setConfirmEliminar(false);
      toast.success(`Unidad "${unidadActual.nombre}" eliminada`);
      onCambio?.();
    } catch (err) {
      const msg = Api.mensajeError(err);
      setError(msg);
      toast.error(msg);
    } finally {
      setGuardando(false);
    }
  };

  const updateNivel = (
    nivelId: string,
    patchFn: (n: UnidadNegocioNivel) => UnidadNegocioNivel,
    mensajeOk?: string,
  ) => {
    if (!unidadActual) return;
    const niveles = unidadActual.niveles.map((n) =>
      n.id === nivelId ? patchFn(n) : n,
    );
    persistirUnidad(unidadActual.id, { niveles }, mensajeOk);
  };

  const moveNivel = (idx: number, delta: -1 | 1) => {
    if (!unidadActual || soloLectura) return;
    const destino = idx + delta;
    if (destino < 0 || destino >= unidadActual.niveles.length) return;
    const copia = [...unidadActual.niveles];
    const [movido] = copia.splice(idx, 1);
    copia.splice(destino, 0, movido);
    const ordenados = copia.map((n, i) => ({ ...n, orden: i + 1 }));
    persistirUnidad(unidadActual.id, { niveles: ordenados }, "Orden de jerarquía actualizado");
  };

  const deleteNivel = (nivelId: string) => {
    if (!unidadActual || soloLectura) return;
    const restantes = unidadActual.niveles
      .filter((n) => n.id !== nivelId)
      .map((n, i) => ({ ...n, orden: i + 1 }));
    persistirUnidad(unidadActual.id, { niveles: restantes }, "Nivel eliminado");
  };

  const addNivel = () => {
    if (!unidadActual || soloLectura) return;
    const nuevo: UnidadNegocioNivel = {
      id: `n-${Date.now()}`,
      nombre: "Nuevo nivel",
      orden: unidadActual.niveles.length + 1,
      rol: "visor",
      acceso_automatico: true,
      personas: [],
    };
    persistirUnidad(
      unidadActual.id,
      { niveles: [...unidadActual.niveles, nuevo] },
      "Nivel agregado",
    );
  };

  const addPersona = (nivelId: string) => {
    if (!unidadActual || soloLectura) return;
    const draft = personaInputs[nivelId] || { nombre: "", email: "" };
    const nombre = draft.nombre.trim();
    const email = draft.email.trim().toLowerCase();
    if (!nombre || !EMAIL_RE.test(email)) {
      toast.error("Ingresa nombre y un correo válido");
      return;
    }
    const nivel = unidadActual.niveles.find((n) => n.id === nivelId);
    if (!nivel) return;
    if (nivel.personas.some((p) => p.email.toLowerCase() === email)) {
      toast.error("Esa persona ya está en este nivel");
      return;
    }
    setPersonaInputs((prev) => ({ ...prev, [nivelId]: { nombre: "", email: "" } }));
    updateNivel(
      nivelId,
      (n) => ({
        ...n,
        personas: [...n.personas, { nombre, email }],
      }),
      `${nombre} agregado a ${nivel.nombre}`,
    );
  };

  const removePersona = (nivelId: string, email: string, nombre: string) => {
    if (!unidadActual || soloLectura) return;
    updateNivel(
      nivelId,
      (n) => ({
        ...n,
        personas: n.personas.filter((p) => p.email.toLowerCase() !== email.toLowerCase()),
      }),
      `${nombre} ya no tiene acceso por jerarquía`,
    );
  };

  return (
    <Modal
      abierto={abierto}
      titulo="Unidades de negocio y jerarquía de accesos"
      onCerrar={onCerrar}
      ancho="max-w-[1060px] w-[96vw]"
    >
      <p className="-mt-2 mb-4 text-[0.83rem] text-slate-500 leading-relaxed">
        Define quiénes forman cada unidad de negocio y en qué nivel. Cuando se crea o asigna un
        contrato a esa unidad, las personas de los niveles con{" "}
        <strong className="text-slate-700">acceso automático</strong> entran al contrato sin que
        tengas que compartirlo.
      </p>

      {error && (
        <div
          role="alert"
          className="mb-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700"
        >
          {error}
        </div>
      )}

      {cargando && unidades.length === 0 ? (
        <div className="py-12 flex justify-center">
          <Spinner texto="Cargando unidades de negocio..." />
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-[270px_1fr] gap-5 max-h-[64vh] overflow-y-auto pr-1">
          {/* Columna izquierda: listado de unidades + crear nueva */}
          <div className="flex flex-col gap-3">
            <div className="rounded-xl border border-slate-200 bg-white overflow-hidden divide-y divide-slate-100">
              {unidades.map((u) => {
                const totalPersonas = u.niveles.reduce(
                  (acc, lv) => acc + (lv.personas?.length || 0),
                  0,
                );
                const activa = unidadActual?.id === u.id;
                return (
                  <button
                    key={u.id}
                    type="button"
                    onClick={() => {
                      setSelId(u.id);
                      setConfirmEliminar(false);
                      setAvisoInvitados(null);
                    }}
                    className={`w-full text-left flex items-start gap-2.5 px-3 py-2.5 transition-colors cursor-pointer ${
                      activa
                        ? "bg-blue-50/90 text-blue-900"
                        : "bg-white hover:bg-slate-50 text-slate-800"
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className="w-2.5 h-2.5 rounded-full mt-1.5 shrink-0"
                      style={{ backgroundColor: u.color || "#3D62F5" }}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="text-[0.84rem] font-bold truncate">{u.nombre}</div>
                      <div className="text-[0.72rem] text-slate-500">
                        {u.contratos.length} contrato{u.contratos.length === 1 ? "" : "s"} ·{" "}
                        {totalPersonas} persona{totalPersonas === 1 ? "" : "s"}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            {!soloLectura && (
              <form onSubmit={handleCrearUnidad} className="flex items-center gap-2">
                <input
                  type="text"
                  aria-label="Nueva unidad de negocio"
                  value={nuevaUnidad}
                  onChange={(e) => setNuevaUnidad(e.target.value)}
                  placeholder="Nueva unidad de negocio"
                  className="flex-1 min-w-0 h-9 px-3 rounded-lg border border-slate-300 bg-white text-xs text-slate-800 outline-none focus:border-blue-500"
                />
                <button
                  type="submit"
                  disabled={guardando}
                  className="h-9 px-3 rounded-lg bg-[#3D62F5] hover:bg-[#2448E0] text-white text-xs font-bold whitespace-nowrap transition-colors disabled:opacity-50 cursor-pointer"
                >
                  + Crear
                </button>
              </form>
            )}
          </div>

          {/* Columna derecha: detalle editable de la unidad seleccionada */}
          <div className="min-w-0">
            {unidadActual ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-slate-200">
                  <div className="flex items-center gap-2.5 flex-1 min-w-[200px]">
                    <span
                      aria-hidden="true"
                      className="w-3.5 h-3.5 rounded-full shrink-0"
                      style={{ backgroundColor: unidadActual.color || "#3D62F5" }}
                    />
                    <input
                      key={`${unidadActual.id}-${unidadActual.nombre}`}
                      type="text"
                      aria-label="Nombre de la unidad de negocio"
                      disabled={soloLectura || guardando}
                      defaultValue={unidadActual.nombre}
                      onBlur={(e) => {
                        const val = e.target.value.trim();
                        if (val && val !== unidadActual.nombre) {
                          persistirUnidad(
                            unidadActual.id,
                            { nombre: val },
                            "Nombre de unidad actualizado",
                          );
                        } else {
                          e.target.value = unidadActual.nombre;
                        }
                      }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") (e.currentTarget as HTMLInputElement).blur();
                      }}
                      className="flex-1 min-w-0 h-9 px-2.5 rounded-lg border border-slate-200 hover:border-slate-300 focus:border-blue-500 bg-white text-[0.98rem] font-bold text-slate-900 outline-none disabled:bg-slate-50"
                    />
                  </div>
                  {!soloLectura && !unidadActual.es_base && (
                    <button
                      type="button"
                      disabled={guardando}
                      onClick={handleEliminarUnidad}
                      className={`h-8 px-2.5 rounded-lg text-xs font-bold transition-colors cursor-pointer ${
                        confirmEliminar
                          ? "bg-red-600 text-white hover:bg-red-700"
                          : "border border-red-200 bg-red-50 text-red-700 hover:bg-red-100"
                      }`}
                    >
                      {confirmEliminar ? "¿Confirmar eliminación?" : "Eliminar unidad"}
                    </button>
                  )}
                </div>

                {/* Chips de contratos vinculados */}
                <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                  <span className="font-semibold text-slate-600">Contratos:</span>
                  {unidadActual.contratos.length > 0 ? (
                    unidadActual.contratos.map((ct) => (
                      <span
                        key={ct.id}
                        className="px-2 py-0.5 rounded-md bg-slate-100 text-slate-700 font-semibold text-[0.72rem]"
                      >
                        {ct.nombre}
                      </span>
                    ))
                  ) : (
                    <span className="italic text-slate-400">ninguno todavía</span>
                  )}
                </div>

                {/* Jerarquía de niveles */}
                <div className="pt-1">
                  <div className="text-[0.72rem] font-bold uppercase tracking-wider text-slate-500 mb-2">
                    Jerarquía (de mayor a menor)
                  </div>

                  <div className="space-y-2.5">
                    {unidadActual.niveles.map((nivel, idx) => {
                      const draft = personaInputs[nivel.id] || { nombre: "", email: "" };
                      return (
                        <div
                          key={nivel.id}
                          className="rounded-xl border border-slate-200 bg-white p-3 space-y-2.5"
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="w-6 h-6 rounded-full bg-slate-100 text-slate-700 text-xs font-bold grid place-items-center shrink-0">
                              {idx + 1}
                            </span>
                            <input
                              key={`${nivel.id}-${nivel.nombre}`}
                              type="text"
                              aria-label={`Nombre del nivel ${idx + 1}`}
                              disabled={soloLectura || guardando}
                              defaultValue={nivel.nombre}
                              onBlur={(e) => {
                                const val = e.target.value.trim();
                                if (val && val !== nivel.nombre) {
                                  updateNivel(
                                    nivel.id,
                                    (n) => ({ ...n, nombre: val }),
                                    "Nivel actualizado",
                                  );
                                } else {
                                  e.target.value = nivel.nombre;
                                }
                              }}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") (e.currentTarget as HTMLInputElement).blur();
                              }}
                              className="flex-1 min-w-[160px] h-8 px-2.5 rounded-lg border border-slate-200 focus:border-blue-500 text-xs font-semibold text-slate-800 outline-none disabled:bg-slate-50"
                            />
                            <select
                              aria-label={`Permiso del nivel ${nivel.nombre}`}
                              disabled={soloLectura || guardando}
                              value={nivel.rol}
                              onChange={(e) =>
                                updateNivel(
                                  nivel.id,
                                  (n) => ({
                                    ...n,
                                    rol: e.target.value as "editor" | "visor",
                                  }),
                                  "Permiso actualizado",
                                )
                              }
                              className="h-8 px-2 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-slate-700 outline-none focus:border-blue-500 cursor-pointer disabled:bg-slate-50"
                            >
                              <option value="editor">Editor</option>
                              <option value="visor">Visor</option>
                            </select>
                            {!soloLectura && (
                              <div className="flex items-center gap-1">
                                <button
                                  type="button"
                                  disabled={idx === 0 || guardando}
                                  onClick={() => moveNivel(idx, -1)}
                                  aria-label={`Subir nivel ${nivel.nombre}`}
                                  title="Subir"
                                  className="w-7 h-7 rounded-lg border border-slate-200 hover:bg-slate-100 text-slate-600 text-xs font-bold disabled:opacity-35 cursor-pointer"
                                >
                                  ↑
                                </button>
                                <button
                                  type="button"
                                  disabled={idx === unidadActual.niveles.length - 1 || guardando}
                                  onClick={() => moveNivel(idx, 1)}
                                  aria-label={`Bajar nivel ${nivel.nombre}`}
                                  title="Bajar"
                                  className="w-7 h-7 rounded-lg border border-slate-200 hover:bg-slate-100 text-slate-600 text-xs font-bold disabled:opacity-35 cursor-pointer"
                                >
                                  ↓
                                </button>
                                <button
                                  type="button"
                                  disabled={guardando}
                                  onClick={() => deleteNivel(nivel.id)}
                                  aria-label={`Eliminar nivel ${nivel.nombre}`}
                                  title="Eliminar nivel"
                                  className="w-7 h-7 rounded-lg border border-slate-200 hover:bg-red-50 hover:text-red-600 text-slate-500 grid place-items-center disabled:opacity-35 cursor-pointer"
                                >
                                  <PlatformIcon name="x" className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            )}
                          </div>

                          <label className="flex items-center gap-2 pl-8 text-xs text-slate-700 cursor-pointer select-none">
                            <input
                              type="checkbox"
                              disabled={soloLectura || guardando}
                              checked={nivel.acceso_automatico}
                              onChange={(e) => {
                                const activo = e.target.checked;
                                updateNivel(
                                  nivel.id,
                                  (n) => ({ ...n, acceso_automatico: activo }),
                                  activo
                                    ? "Acceso automático activado para el nivel"
                                    : "Acceso automático desactivado para el nivel",
                                );
                              }}
                              className="rounded accent-blue-600"
                            />
                            <span>Acceso automático a todos los contratos de la unidad</span>
                          </label>

                          {/* Personas en el nivel */}
                          <div className="pl-8 flex flex-wrap items-center gap-1.5">
                            {nivel.personas.length > 0 ? (
                              nivel.personas.map((p) => (
                                <span
                                  key={p.email}
                                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-slate-100 text-[0.74rem] text-slate-700"
                                >
                                  <strong className="text-slate-900">{p.nombre}</strong>
                                  <span className="text-slate-500">{p.email}</span>
                                  {!soloLectura && (
                                    <button
                                      type="button"
                                      disabled={guardando}
                                      onClick={() => removePersona(nivel.id, p.email, p.nombre)}
                                      aria-label={`Quitar a ${p.nombre}`}
                                      title="Quitar"
                                      className="text-slate-400 hover:text-red-600 cursor-pointer"
                                    >
                                      <PlatformIcon name="x" className="w-3 h-3" />
                                    </button>
                                  )}
                                </span>
                              ))
                            ) : (
                              <span className="text-xs text-slate-400">
                                Sin personas en este nivel
                              </span>
                            )}
                          </div>

                          {/* Formulario inline para agregar persona */}
                          {!soloLectura && (
                            <div className="pl-8 flex flex-wrap items-center gap-2">
                              <input
                                type="text"
                                aria-label={`Nombre para ${nivel.nombre}`}
                                value={draft.nombre}
                                onChange={(e) =>
                                  setPersonaInputs((prev) => ({
                                    ...prev,
                                    [nivel.id]: { ...draft, nombre: e.target.value },
                                  }))
                                }
                                placeholder="Nombre"
                                className="h-8 flex-1 min-w-[130px] px-2.5 rounded-lg border border-slate-200 text-xs outline-none focus:border-blue-500"
                              />
                              <input
                                type="email"
                                aria-label={`Correo para ${nivel.nombre}`}
                                value={draft.email}
                                onChange={(e) =>
                                  setPersonaInputs((prev) => ({
                                    ...prev,
                                    [nivel.id]: { ...draft, email: e.target.value },
                                  }))
                                }
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    addPersona(nivel.id);
                                  }
                                }}
                                placeholder="correo@empresa.cl"
                                className="h-8 flex-1 min-w-[160px] px-2.5 rounded-lg border border-slate-200 text-xs outline-none focus:border-blue-500"
                              />
                              <button
                                type="button"
                                disabled={guardando}
                                onClick={() => addPersona(nivel.id)}
                                className="h-8 px-3 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 whitespace-nowrap cursor-pointer disabled:opacity-50"
                              >
                                + Agregar persona
                              </button>
                            </div>
                          )}

                          <div className="pl-8 text-[0.72rem] text-slate-500">
                            {nivel.acceso_automatico ? (
                              <>
                                Ve <strong className="text-slate-700">todos</strong> los contratos
                                de {unidadActual.nombre} como{" "}
                                <strong className="text-slate-700">
                                  {nivel.rol === "editor" ? "Editor" : "Visor"}
                                </strong>
                                , incluidos los que se creen después.
                              </>
                            ) : (
                              <>
                                Sin acceso automático: se le da acceso contrato por contrato desde{" "}
                                <strong className="text-slate-700">Compartir</strong>.
                              </>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {!soloLectura && (
                    <button
                      type="button"
                      disabled={guardando}
                      onClick={addNivel}
                      className="mt-3 h-8 px-3.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 cursor-pointer disabled:opacity-50"
                    >
                      + Agregar nivel
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <p className="text-sm text-slate-500">
                Crea una unidad de negocio para empezar.
              </p>
            )}
          </div>
        </div>
      )}

      {avisoInvitados && (
        <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800 flex items-center gap-2">
          <PlatformIcon name="checkCircle" className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{avisoInvitados}</span>
        </div>
      )}

      <div className="flex justify-end mt-4 pt-3 border-t border-slate-100">
        <button
          type="button"
          onClick={onCerrar}
          className="h-9 px-5 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-xs font-bold text-slate-700 cursor-pointer"
        >
          Listo
        </button>
      </div>
    </Modal>
  );
}
