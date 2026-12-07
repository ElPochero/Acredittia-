"use client";

import React, { useEffect, useState } from "react";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type {
  Kpis,
  CumplimientoContrato,
  AcreditacionesEstado,
  Alerta,
  ProximoVencimiento,
  ActividadFila,
  Tendencia,
  Usuario,
} from "@/lib/platform/tipos";
import DashboardKpis from "@/components/platform/dashboard/DashboardKpis";
import VigiaBanner from "@/components/platform/dashboard/VigiaBanner";
import AccionesPendientesCard from "@/components/platform/dashboard/AccionesPendientesCard";
import CumplimientoContratosTable from "@/components/platform/dashboard/CumplimientoContratosTable";
import AlertasImportantesCard from "@/components/platform/dashboard/AlertasImportantesCard";
import AcreditacionesEstadoCard from "@/components/platform/dashboard/AcreditacionesEstadoCard";
import ActividadRecienteCard from "@/components/platform/dashboard/ActividadRecienteCard";
import ProximosVencimientosCard from "@/components/platform/dashboard/ProximosVencimientosCard";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

export default function DashboardPage() {
  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<Usuario | null>(null);
  const [kpis, setKpis] = useState<Kpis | null>(null);
  const [acreditaciones, setAcreditaciones] = useState<AcreditacionesEstado | null>(null);
  const [contratos, setContratos] = useState<CumplimientoContrato[]>([]);
  const [alertas, setAlertas] = useState<Alerta[]>([]);
  const [alertasTotal, setAlertasTotal] = useState(0);
  const [vencimientos, setVencimientos] = useState<ProximoVencimiento[]>([]);
  const [actividades, setActividades] = useState<ActividadFila[]>([]);
  const [tendencia, setTendencia] = useState<Tendencia | null>(null);
  const [apiError, setApiError] = useState<string | null>(null);

  useEffect(() => {
    const u = Api.currentUser();
    setUser(u);
    if (getPermisos(u).esRrhh) {
      setLoading(false);
      return;
    }

    async function loadData() {
      setLoading(true);
      setApiError(null);
      try {
        const [
          kpisRes, acreditacionesRes, contratosRes, alertasRes,
          vencimientosRes, actividadRes, tendenciaRes,
        ] = await Promise.allSettled([
          Api.dashboard.kpis(),
          Api.dashboard.acreditacionesEstado(),
          Api.dashboard.cumplimientoContratos({ page_size: 10 }),
          Api.alertas.listar({ page_size: 10, solo_activas: true }),
          Api.dashboard.proximosVencimientos({ page_size: 5, dias: 30 }),
          Api.dashboard.actividad({ page_size: 5 }),
          Api.dashboard.tendencia({ periodo: "semana" }),
        ]);

        if (kpisRes.status === "fulfilled") setKpis(kpisRes.value);
        if (acreditacionesRes.status === "fulfilled") setAcreditaciones(acreditacionesRes.value);
        if (contratosRes.status === "fulfilled") setContratos(contratosRes.value.items || []);
        if (alertasRes.status === "fulfilled") {
          setAlertas(alertasRes.value.items || []);
          setAlertasTotal(alertasRes.value.total || 0);
        }
        if (vencimientosRes.status === "fulfilled") setVencimientos(vencimientosRes.value.items || []);
        if (actividadRes.status === "fulfilled") setActividades(actividadRes.value.items || []);
        if (tendenciaRes.status === "fulfilled") setTendencia(tendenciaRes.value);

        if (kpisRes.status === "rejected") {
          const reason = (kpisRes as PromiseRejectedResult).reason as Error | undefined;
          setApiError(reason?.message || "Sesión expirada o error de conexión.");
        }
      } catch (err) {
        console.error("Error al cargar datos del dashboard:", err);
        setApiError(err instanceof Error ? err.message : "Error al conectar con la API.");
      } finally {
        setLoading(false);
      }
    }

    loadData();
  }, []);

  return (
    <div className="w-full space-y-6 text-slate-800">
      {apiError && (
        <div className="bg-red-50 border border-red-200 text-red-800 rounded-xl p-4 flex items-center gap-3 text-xs" role="alert">
          <PlatformIcon name="xcircle" className="w-4 h-4 text-red-600 shrink-0" />
          <div><b>Conexión backend:</b> {apiError}</div>
        </div>
      )}

      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">
          Hola, {user?.nombre || user?.email || "Bienvenido"}!
        </h1>
        <p className="text-sm text-slate-500 mt-0.5">Aquí tienes el resumen de tu operación minera.</p>
      </div>

      <DashboardKpis kpis={kpis} tendencia={tendencia} loading={loading} />
      <VigiaBanner />
      <AccionesPendientesCard alertas={alertas} total={alertasTotal} loading={loading} />

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        <div className="xl:col-span-7">
          <CumplimientoContratosTable contratos={contratos} loading={loading} />
        </div>
        <div className="xl:col-span-5">
          <AlertasImportantesCard alertas={alertas} total={alertasTotal} loading={loading} />
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <AcreditacionesEstadoCard data={acreditaciones} loading={loading} />
        <ActividadRecienteCard actividades={actividades} loading={loading} />
        <ProximosVencimientosCard vencimientos={vencimientos} loading={loading} />
      </div>
    </div>
  );
}
