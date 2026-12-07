"use client";

import Link from "next/link";
import type { Alerta } from "@/lib/platform/tipos";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

type Props = { alertas: Alerta[]; total?: number; loading: boolean };

function critica(a: Alerta) {
  return a.severidad === "critica" || a.severidad === "alta";
}

/** Destino del documento/registro de la alerta (sujeto según tipo → contrato → listado). */
function destino(a: Alerta): string {
  if (a.sujeto_id) {
    return a.sujeto_tipo === "equipo" ? `/equipos/${a.sujeto_id}` : `/personal/${a.sujeto_id}`;
  }
  if (a.contrato_id) return `/contratos/${a.contrato_id}`;
  return "/alertas";
}

export default function AlertasImportantesCard({ alertas, total, loading }: Props) {
  const totalAlertas = total ?? alertas.length;
  return (
    <section aria-label="Alertas importantes" className="bg-white border border-slate-200 rounded-xl overflow-hidden shadow-sm flex flex-col justify-between">
      <div>
        <div className="p-4 border-b border-slate-100 flex items-center justify-between gap-3">
          <h3 className="font-bold text-sm text-slate-800">Alertas importantes</h3>
          <Link href="/alertas" className="text-xs font-semibold text-blue-600 hover:text-blue-800 transition-colors">
            Ver todas ({totalAlertas})
          </Link>
        </div>

        {loading ? (
          <div className="p-8 text-center text-slate-400 text-xs" role="status">Cargando alertas...</div>
        ) : alertas.length === 0 ? (
          <div className="p-8 text-center text-slate-400 text-xs" role="status">Sin alertas importantes reportadas.</div>
        ) : (
          <div className="divide-y divide-slate-100 text-xs">
            {alertas.slice(0, 5).map((a) => (
              <div key={a.id} className="p-3.5 flex items-start gap-3 hover:bg-slate-50/60 transition-colors">
                <div
                  className={`w-7 h-7 rounded-md flex items-center justify-center shrink-0 mt-0.5 ${
                    critica(a) ? "bg-red-50 text-red-600" : "bg-amber-50 text-amber-600"
                  }`}
                  aria-hidden="true"
                >
                  <PlatformIcon name={critica(a) ? "alert" : "clock"} className="w-4 h-4" />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="font-bold text-slate-800 line-clamp-1">{a.titulo}</div>
                  <div className="text-slate-500 text-[11px] line-clamp-2 mt-0.5">
                    {a.descripcion || "Documento por vencer o requiere revisión de vigencia."}
                  </div>
                </div>
                <Link href={destino(a)}
                  className={`px-2 py-1 text-[10px] font-bold rounded shrink-0 ${critica(a) ? "text-red-700 bg-red-50 hover:bg-red-100" : "text-slate-600 bg-slate-100 hover:bg-slate-200"}`}>
                  {critica(a) ? "Vencido" : "Ver doc"}
                </Link>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
