"use client";
import { useCallback, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import * as Api from "@/lib/platform/cliente";
import type { AdminStats, Empresa } from "@/lib/platform/tipos";
import { Chip, Kpi, Spinner } from "@/components/shared/ui";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

export default function AdminPage() {
  const router = useRouter();
  const path = usePathname();
  const [companies, setCompanies] = useState<Empresa[] | null>(null);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [ocupadoId, setOcupadoId] = useState<string | null>(null);

  const cargar = useCallback(() => {
    // El listado pagina: se recorren todas las páginas para el back-office.
    Api.paginarTodo<Empresa>((p, ps) => Api.admin.empresas({ page: p, page_size: ps }))
      .then(setCompanies).catch((e) => setError(Api.mensajeError(e)));
    Api.admin.stats().then(setStats).catch((e) => setError(Api.mensajeError(e)));
  }, []);

  useEffect(() => {
    // El layout monta esta página oculta en TODAS las rutas (pre-carga de
    // módulos); sin este guarda de ruta el guard de rol redirigía a
    // /dashboard desde cualquier deep-link (H: rutas de ficha/detalle roto).
    if (path && !path.startsWith("/admin")) return;
    if (Api.currentUser()?.role !== "admin") { router.replace("/dashboard"); return; }
    sessionStorage.clear();
    cargar();
  }, [cargar, router, path]);

  const conAviso = async (id: string, accion: () => Promise<string>) => {
    setOcupadoId(id);
    setError(""); setAviso("");
    try { setAviso(await accion()); cargar(); }
    catch (e) { setError(Api.mensajeError(e)); }
    finally { setOcupadoId(null); }
  };

  const aprobar = (c: Empresa) => conAviso(c.id, async () => {
    await Api.admin.aprobar(c.id);
    return `${c.nombre} aprobada.`;
  });

  const rechazar = (c: Empresa) => {
    const reason = prompt("Motivo del rechazo:");
    if (!reason) return;
    conAviso(c.id, async () => {
      await Api.admin.rechazar(c.id, reason);
      return `${c.nombre} rechazada.`;
    });
  };

  const resetDemo = (c: Empresa) => {
    if (!confirm(`¿Reiniciar los datos de demo de "${c.nombre}"? Es irreversible.`)) return;
    conAviso(c.id, async () => {
      const r = await Api.admin.resetDemo(c.id);
      return r.nota;
    });
  };

  const etiquetaEstado = (s: string) =>
    s === "approved" ? "Aprobada" : s === "rejected" ? "Rechazada" : s === "pending" ? "Pendiente" : s;

  const impersonar = (c: Empresa) => {
    sessionStorage.setItem("impersonar", c.id);
    sessionStorage.setItem("impersonar_nombre", c.nombre);
    router.push("/dashboard");
  };

  if (!companies || !stats) return error ? <p className="p-6 text-red-600">{error}</p> : <Spinner />;
  const pendientes = companies.filter((c) => c.status === "pending");
  const resto = companies.filter((c) => c.status !== "pending");

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-brand">Panel de administración</h1>
      {error && <p className="rounded-lg bg-red-50 px-4 py-2 text-sm text-red-700">{error}</p>}
      {aviso && (
        <p className="rounded-lg bg-sky-50 px-4 py-2 text-sm text-sky-800 flex items-center gap-2">
          <PlatformIcon name="info" className="pi text-sky-600" />
          <span>{aviso}</span>
        </p>
      )}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Kpi titulo="Empresas" valor={stats.empresas_total} sub={`${stats.rechazadas} rechazadas`} />
        <Kpi titulo="Pendientes" valor={stats.pendientes} color="text-amber-600" />
        <Kpi titulo="Aprobadas" valor={stats.aprobadas} color="text-emerald-600" />
        <Kpi titulo="Sujetos registrados" valor={stats.sujetos_total}
          sub={`${stats.personal.total} personas · ${stats.equipos.total} equipos`} />
      </div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Kpi titulo="Contratos" valor={stats.contratos_total} />
        <Kpi titulo="Faenas activas" valor={`${stats.faenas_activas}/${stats.faenas_total}`} />
        {/* Dos métricas distintas a propósito: media simple por empresa y media
            ponderada por documentos. */}
        <Kpi titulo="Cumplimiento promedio" valor={`${stats.cumplimiento_promedio}%`}
          sub={`media simple de ${stats.empresas_medidas} empresas`} />
        <Kpi titulo="Cumplimiento global" valor={`${stats.cumplimiento_global_pct}%`}
          sub={`${stats.documentos_ok}/${stats.documentos_total} documentos`} />
      </div>

      {pendientes.length > 0 && (
        <section className="rounded-xl border-2 border-amber-300 bg-amber-50/50 shadow-sm">
          <h2 className="border-b border-amber-200 px-4 py-3 text-sm font-bold uppercase text-amber-800">
            Solicitudes pendientes ({pendientes.length})
          </h2>
          {pendientes.map((c) => (
            <div key={c.id} className="flex flex-wrap items-center gap-3 border-b border-amber-100 px-4 py-3 last:border-0">
              <div className="flex-1 text-sm">
                <b>{c.nombre}</b> <span className="font-mono text-xs">{c.rut}</span>
                <div className="text-slate-500">{c.email} · {new Date(c.created_at).toLocaleDateString("es-CL")}</div>
              </div>
              <button
                className="btn-primary text-xs inline-flex items-center gap-1 disabled:opacity-50"
                disabled={ocupadoId === c.id}
                onClick={() => aprobar(c)}
              >
                <PlatformIcon name="check" className="pi" /> {ocupadoId === c.id ? "Procesando..." : "Aprobar"}
              </button>
              <button
                className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-700 inline-flex items-center gap-1 disabled:opacity-50"
                disabled={ocupadoId === c.id}
                onClick={() => rechazar(c)}
              >
                <PlatformIcon name="x" className="pi" /> Rechazar
              </button>
            </div>
          ))}
        </section>
      )}

      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <h2 className="border-b border-slate-200 px-4 py-3 text-sm font-bold uppercase text-slate-600">Empresas</h2>
        <div className="overflow-x-auto">
        <table className="tabla w-full">
          <thead><tr><th className="px-4 py-3">Empresa</th><th className="px-4 py-3">RUT</th><th className="px-4 py-3">Email</th><th className="px-4 py-3">Estado</th><th className="px-4 py-3">Contratos</th><th className="px-4 py-3">Cumplimiento</th><th className="px-4 py-3"></th></tr></thead>
          <tbody>
            {resto.map((c) => (
              <tr key={c.id}>
                <td className="px-4 py-3 font-medium">
                  {c.nombre}
                  {c.es_demo && <span className="ml-2 rounded bg-indigo-50 px-1.5 text-xs text-indigo-700">demo</span>}
                </td>
                <td className="px-4 py-3 font-mono text-xs">{c.rut}</td>
                <td className="px-4 py-3">{c.email}</td>
                <td className="px-4 py-3"><Chip estado={c.status} texto={etiquetaEstado(c.status)} /></td>
                <td className="px-4 py-3">{c.contratos}</td>
                <td className="px-4 py-3">{c.docs_total > 0 ? `${c.cumplimiento_pct}% (${c.docs_ok}/${c.docs_total})` : "—"}</td>
                <td className="px-4 py-3 whitespace-nowrap">
                  {c.status === "approved" && (
                    <button className="btn-ghost text-xs disabled:opacity-50" disabled={ocupadoId === c.id} onClick={() => impersonar(c)}>Ver como empresa →</button>
                  )}
                  {c.es_demo && (
                    <button className="btn-ghost text-xs disabled:opacity-50" disabled={ocupadoId === c.id} onClick={() => resetDemo(c)}>
                      {ocupadoId === c.id ? "Reiniciando..." : "Reiniciar demo"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </section>
    </div>
  );
}
