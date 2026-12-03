"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import { Modal } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";
import type { Contrato, Integracion } from "@/lib/platform/tipos";

type ProveedorRrhh = "buk" | "talana";

interface SincronizarRrhhModalProps {
  abierto: boolean;
  onCerrar: () => void;
  contratoIdInicial?: string | null;
  contratoNombre?: string | null;
  onImportado?: () => void | Promise<void>;
}

interface ResultadoImportacion {
  proveedor: ProveedorRrhh;
  total_remotos: number;
  creados: number;
  actualizados: number;
  reactivados: number;
  bajas: number;
  omitidos_suprimidos: number;
  mensaje: string;
}

export function SincronizarRrhhModal({
  abierto,
  onCerrar,
  contratoIdInicial = null,
  contratoNombre = null,
  onImportado,
}: SincronizarRrhhModalProps) {
  const [proveedor, setProveedor] = useState<ProveedorRrhh>("buk");
  const [cargando, setCargando] = useState(false);
  const [integraciones, setIntegraciones] = useState<Record<ProveedorRrhh, Integracion | null>>({
    buk: null,
    talana: null,
  });
  const [contratos, setContratos] = useState<Contrato[]>([]);
  const [contratoDestino, setContratoDestino] = useState<string>(contratoIdInicial || "");
  const [marcarBajas, setMarcarBajas] = useState(false);
  const [importando, setImportando] = useState(false);
  const [resultado, setResultado] = useState<ResultadoImportacion | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!abierto) return;
    setResultado(null);
    setError(null);
    setContratoDestino(contratoIdInicial || "");
    setCargando(true);

    Promise.all([
      Api.integraciones.listar({ page_size: 50 }).catch(() => ({ items: [] as Integracion[] })),
      contratoIdInicial
        ? Promise.resolve({ items: [] as Contrato[] })
        : Api.contratos.listar({ page_size: 100 }).catch(() => ({ items: [] as Contrato[] })),
    ])
      .then(([resInt, resCt]) => {
        const items = resInt.items || [];
        const buk = items.find((i) => i.tipo === "buk") || null;
        const talana = items.find((i) => i.tipo === "talana") || null;
        setIntegraciones({ buk, talana });
        if (!buk && talana) setProveedor("talana");
        else if (buk) setProveedor("buk");
        setContratos(resCt.items || []);
      })
      .finally(() => setCargando(false));
  }, [abierto, contratoIdInicial]);

  const integActiva = integraciones[proveedor];
  const listaParaImportar =
    integActiva !== null &&
    integActiva.estado === "activa" &&
    Boolean(integActiva.credenciales_configuradas);
  const nombreProveedor = proveedor === "buk" ? "BUK RR.HH." : "Talana RR.HH.";

  const handleImportar = async () => {
    if (!integActiva || !listaParaImportar) return;
    setImportando(true);
    setError(null);
    setResultado(null);
    try {
      const res = await Api.integraciones.importarTrabajadores(integActiva.id, {
        contrato_id: contratoDestino || null,
        marcar_bajas: marcarBajas,
      });
      setResultado({
        proveedor: res.proveedor,
        total_remotos: res.total_remotos,
        creados: res.creados,
        actualizados: res.actualizados,
        reactivados: res.reactivados,
        bajas: res.bajas,
        omitidos_suprimidos: res.omitidos_suprimidos,
        mensaje: res.mensaje,
      });
      toast.success(res.mensaje);
      await onImportado?.();
    } catch (err) {
      const msg = Api.mensajeError(err);
      setError(msg);
      toast.error(msg);
    } finally {
      setImportando(false);
    }
  };

  return (
    <Modal
      abierto={abierto}
      titulo="Integrar trabajadores desde BUK / Talana"
      onCerrar={() => (!importando ? onCerrar() : null)}
      ancho="max-w-lg"
    >
      <div className="space-y-4 text-xs">
        {/* Selector de proveedor */}
        <div>
          <div className="font-bold text-slate-700 mb-1.5">Proveedor de RR.HH.</div>
          <div className="grid grid-cols-2 gap-2.5">
            {(["buk", "talana"] as const).map((p) => {
              const it = integraciones[p];
              const activa = it?.estado === "activa" && Boolean(it?.credenciales_configuradas);
              const sel = proveedor === p;
              return (
                <button
                  key={p}
                  type="button"
                  onClick={() => {
                    setProveedor(p);
                    setError(null);
                    setResultado(null);
                  }}
                  className={`p-3 rounded-xl border text-left transition-all cursor-pointer ${
                    sel
                      ? "border-blue-600 bg-blue-50/50 ring-1 ring-blue-600/20"
                      : "border-slate-200 bg-white hover:bg-slate-50"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className="px-2 py-0.5 rounded-md font-extrabold text-[11px]"
                      style={
                        p === "buk"
                          ? { background: "#1B2B4B", color: "#38E0B5" }
                          : { background: "#0F766E", color: "#CCFBF1" }
                      }
                    >
                      {p === "buk" ? "BUK" : "TALANA"}
                    </span>
                    <span
                      className={`text-[10px] font-bold px-1.5 py-0.5 rounded-full ${
                        activa
                          ? "bg-emerald-100 text-emerald-700"
                          : "bg-slate-100 text-slate-500"
                      }`}
                    >
                      {activa ? "Activa" : "Sin conectar"}
                    </span>
                  </div>
                  <div className="mt-2 font-bold text-slate-800">
                    {p === "buk" ? "BUK RR.HH." : "Talana RR.HH."}
                  </div>
                  <div className="text-[11px] text-slate-500 mt-0.5">
                    Importa trabajadores activos, RUT y cargos
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Estado de conexión */}
        {cargando ? (
          <div className="p-5 text-center text-slate-400">
            Verificando conexiones en bóveda de integraciones...
          </div>
        ) : listaParaImportar ? (
          <div className="space-y-3">
            <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 space-y-1">
              <div className="font-bold flex items-center gap-1.5">
                <PlatformIcon name="checkCircle" className="w-4 h-4 text-emerald-600" />
                {nombreProveedor} conectado y listo para importar
              </div>
              <p className="text-emerald-800">
                Se importarán los trabajadores activos desde {nombreProveedor}, validando RUT chileno y respetando supresiones ARCO+.
              </p>
            </div>

            {contratoIdInicial ? (
              <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 text-slate-700">
                <span className="font-bold">Contrato destino:</span>{" "}
                {contratoNombre || contratoIdInicial}
              </div>
            ) : (
              <div>
                <label
                  htmlFor="rrhh-contrato-destino"
                  className="block font-bold text-slate-700 mb-1"
                >
                  Asignar trabajadores a contrato (opcional)
                </label>
                <select
                  id="rrhh-contrato-destino"
                  value={contratoDestino}
                  onChange={(e) => setContratoDestino(e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none focus:border-blue-500"
                >
                  <option value="">Solo importar al listado general de la empresa</option>
                  {contratos.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.codigo ? `${c.codigo} — ` : ""}
                      {c.nombre}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <label className="flex items-center gap-2 text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={marcarBajas}
                onChange={(e) => setMarcarBajas(e.target.checked)}
                className="rounded border-slate-300"
              />
              Marcar como baja a trabajadores locales que ya no figuren activos en {nombreProveedor}
            </label>
          </div>
        ) : (
          <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 space-y-1.5">
            <div className="font-bold flex items-center gap-1.5">
              <PlatformIcon name="alert" className="w-4 h-4 text-amber-600" />
              Credenciales de {nombreProveedor} no configuradas
            </div>
            <p className="text-amber-800 leading-relaxed">
              Conecta tu API Key / Token de {nombreProveedor} desde{" "}
              <Link
                href="/integraciones"
                className="font-bold underline"
                onClick={onCerrar}
              >
                Integraciones
              </Link>{" "}
              para importar trabajadores en 1 clic, o carga manualmente/Excel con{" "}
              <strong>+ Agregar trabajador</strong>.
            </p>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 font-medium"
          >
            {error}
          </div>
        )}

        {resultado && (
          <div className="p-3.5 rounded-xl bg-blue-50 border border-blue-200 text-blue-900 space-y-2">
            <div className="font-bold">{resultado.mensaje}</div>
            <div className="grid grid-cols-4 gap-2 text-center">
              <div className="bg-white rounded-lg p-2 border border-blue-100">
                <div className="text-sm font-black text-emerald-700">{resultado.creados}</div>
                <div className="text-[10px] text-slate-500">Nuevos</div>
              </div>
              <div className="bg-white rounded-lg p-2 border border-blue-100">
                <div className="text-sm font-black text-blue-700">{resultado.actualizados}</div>
                <div className="text-[10px] text-slate-500">Actualizados</div>
              </div>
              <div className="bg-white rounded-lg p-2 border border-blue-100">
                <div className="text-sm font-black text-indigo-700">{resultado.reactivados}</div>
                <div className="text-[10px] text-slate-500">Reactivados</div>
              </div>
              <div className="bg-white rounded-lg p-2 border border-blue-100">
                <div className="text-sm font-black text-slate-700">{resultado.total_remotos}</div>
                <div className="text-[10px] text-slate-500">En {proveedor.toUpperCase()}</div>
              </div>
            </div>
          </div>
        )}

        <div className="pt-3 border-t border-slate-100 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onCerrar}
            disabled={importando}
            className="btn-outline"
          >
            Cerrar
          </button>
          {listaParaImportar ? (
            <button
              type="button"
              disabled={importando}
              onClick={handleImportar}
              className="btn-primary disabled:opacity-50"
            >
              <PlatformIcon name="refresh" className="w-3.5 h-3.5" />
              {importando ? "Importando trabajadores..." : `Importar desde ${nombreProveedor}`}
            </button>
          ) : (
            <Link href="/integraciones" onClick={onCerrar} className="btn-primary">
              <PlatformIcon name="plug" className="w-3.5 h-3.5" />
              Configurar en Integraciones
            </Link>
          )}
        </div>
      </div>
    </Modal>
  );
}
