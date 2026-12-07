"use client";
import { useState, useRef, useEffect, useCallback } from "react";
import { useRouter, usePathname } from "next/navigation";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import type { Alerta, Severidad } from "@/lib/platform/tipos";
import { SEVERIDAD_LABEL } from "@/components/shared/ui";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

type AlertaConContexto = Alerta & {
  contrato_nombre?: string | null;
  sujeto_nombre?: string | null;
};

const SEVERIDAD_UI: Record<
  Severidad,
  { dot: string; badge: string; icon: PlatformIconName }
> = {
  critica: { dot: "bg-red-500", badge: "bg-red-50 text-red-700 border-red-200", icon: "alert" },
  alta: { dot: "bg-orange-500", badge: "bg-orange-50 text-orange-700 border-orange-200", icon: "alert" },
  advertencia: { dot: "bg-amber-500", badge: "bg-amber-50 text-amber-700 border-amber-200", icon: "clock" },
  media: { dot: "bg-amber-400", badge: "bg-amber-50 text-amber-700 border-amber-200", icon: "clock" },
  baja: { dot: "bg-slate-400", badge: "bg-slate-100 text-slate-600 border-slate-200", icon: "bell" },
  informativa: { dot: "bg-sky-500", badge: "bg-sky-50 text-sky-700 border-sky-200", icon: "bell" },
};

function fechaRelativa(iso: string): string {
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return "";
  const diffMs = Date.now() - ts;
  if (diffMs < 60_000) return "Ahora";
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 60) return `Hace ${mins} min`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `Hace ${hrs} h`;
  const dias = Math.floor(hrs / 24);
  if (dias < 7) return dias === 1 ? "Hace 1 día" : `Hace ${dias} días`;
  return new Date(ts).toLocaleDateString("es-CL", { day: "2-digit", month: "short" });
}

function contextoAlerta(a: AlertaConContexto): string {
  const partes = [a.contrato_nombre, a.sujeto_nombre, a.plataforma].filter(Boolean);
  if (partes.length > 0) return partes.join(" · ");
  if (a.contrato_id) return "Contrato asociado";
  if (a.sujeto_id) return "Trabajador / Equipo";
  return "General";
}

export default function AppHeader({
  onToggleMenu,
}: {
  onToggleMenu: () => void;
}) {
  const router = useRouter();
  const path = usePathname();
  const [openUserMenu, setOpenUserMenu] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [alertas, setAlertas] = useState<AlertaConContexto[]>([]);
  const [noLeidas, setNoLeidas] = useState(0);
  const [cargandoNotif, setCargandoNotif] = useState(false);
  const [errorNotif, setErrorNotif] = useState<string | null>(null);
  const [marcandoLeidas, setMarcandoLeidas] = useState(false);

  const menuRef = useRef<HTMLDivElement>(null);
  const notifRef = useRef<HTMLDivElement>(null);
  const bellBtnRef = useRef<HTMLButtonElement>(null);
  const timeoutRef = useRef<NodeJS.Timeout | null>(null);

  const user = typeof window !== "undefined" ? Api.currentUser() : null;
  const impersonando =
    typeof window !== "undefined" ? sessionStorage.getItem("impersonar_nombre") : null;
  const permisos = getPermisos(user, Boolean(impersonando));
  const esAdmin = permisos.esAdmin;
  const puedeConsultarAlertas = permisos.puedeVerAlertas;

  const cargarNotificaciones = useCallback(
    async (incluirLista: boolean) => {
      if (!puedeConsultarAlertas) return;
      if (incluirLista) {
        setCargandoNotif(true);
        setErrorNotif(null);
      }
      try {
        if (incluirLista) {
          const [listaRes, resumenRes] = await Promise.all([
            Api.alertas.listar({ page: 1, page_size: 5 }),
            Api.alertas.resumen(),
          ]);
          setAlertas((listaRes?.items ?? []).slice(0, 5));
          setNoLeidas(resumenRes?.no_leidas ?? 0);
        } else {
          const resumenRes = await Api.alertas.resumen();
          setNoLeidas(resumenRes?.no_leidas ?? 0);
        }
      } catch {
        if (incluirLista) {
          setErrorNotif("No se pudieron cargar las notificaciones.");
        }
      } finally {
        if (incluirLista) setCargandoNotif(false);
      }
    },
    [puedeConsultarAlertas]
  );

  // Precarga los destinos del menú para que el primer clic no espere compilación/carga
  useEffect(() => {
    router.prefetch("/alertas");
    router.prefetch("/config");
  }, [router]);

  // Carga inicial de las 5 alertas más recientes y resumen de no leídas
  useEffect(() => {
    cargarNotificaciones(true);
  }, [cargarNotificaciones]);

  // Refresca contador al cambiar de ruta y cierra el desplegable si estaba abierto
  useEffect(() => {
    setNotifOpen(false);
    cargarNotificaciones(false);
  }, [path, cargarNotificaciones]);

  // Sincronización con otras vistas que actualicen alertas
  useEffect(() => {
    const onActualizadas = (e: Event) => {
      const detail = (e as CustomEvent<{ no_leidas?: number; source?: string }>).detail;
      if (typeof detail?.no_leidas === "number") {
        setNoLeidas(detail.no_leidas);
      }
      if (detail?.source === "alertas-page" || typeof detail?.no_leidas !== "number") {
        void cargarNotificaciones(true);
      }
    };
    window.addEventListener("alertas:actualizadas", onActualizadas);
    return () => window.removeEventListener("alertas:actualizadas", onActualizadas);
  }, [cargarNotificaciones]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenUserMenu(false);
      }
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (notifOpen) {
          setNotifOpen(false);
          bellBtnRef.current?.focus();
        }
        if (openUserMenu) {
          setOpenUserMenu(false);
        }
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, [notifOpen, openUserMenu]);

  const handleMouseEnter = () => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    setNotifOpen(false);
    setOpenUserMenu(true);
  };

  const handleMouseLeave = () => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    timeoutRef.current = setTimeout(() => {
      setOpenUserMenu(false);
    }, 250);
  };

  const toggleNotif = () => {
    const next = !notifOpen;
    setOpenUserMenu(false);
    setNotifOpen(next);
    if (next) {
      cargarNotificaciones(true);
    }
  };

  const irAAlertas = () => {
    setNotifOpen(false);
    if (typeof (window as any).setAppRoute === "function") {
      (window as any).setAppRoute("/alertas");
    } else {
      router.push("/alertas");
    }
  };

  const handleMarcarTodasLeidas = async () => {
    if (!puedeConsultarAlertas || marcandoLeidas || noLeidas === 0) return;
    setMarcandoLeidas(true);
    setErrorNotif(null);
    try {
      await Api.alertas.marcarLeidas();
      const ahora = new Date().toISOString();
      setAlertas((prev) => prev.map((a) => ({ ...a, leida: true, leida_at: a.leida_at ?? ahora })));
      setNoLeidas(0);
      window.dispatchEvent(new CustomEvent("alertas:actualizadas", { detail: { no_leidas: 0 } }));
    } catch {
      setErrorNotif("No se pudieron marcar como leídas.");
    } finally {
      setMarcandoLeidas(false);
    }
  };

  const handleClickAlerta = (a: AlertaConContexto) => {
    setNotifOpen(false);
    if (!a.leida && puedeConsultarAlertas) {
      const ahora = new Date().toISOString();
      const nextUnread = Math.max(0, noLeidas - 1);
      setAlertas((prev) =>
        prev.map((item) => (item.id === a.id ? { ...item, leida: true, leida_at: ahora } : item))
      );
      setNoLeidas(nextUnread);
      window.dispatchEvent(
        new CustomEvent("alertas:actualizadas", { detail: { no_leidas: nextUnread } })
      );
      Api.alertas.marcarLeidas([a.id]).catch(() => {});
    }
    if (a.contrato_id) {
      router.push(`/contratos/${a.contrato_id}?tab=alertas-ia`);
    } else {
      router.push(`/alertas?alerta=${encodeURIComponent(a.id)}`);
    }
  };

  const getTitulo = () => {
    if (path.includes("/certificacion-laboral"))
      return { title: "Certificación Laboral", sub: "Períodos laborales y matriz documental" };
    if (path.includes("/admin"))
      return { title: "Administración", sub: "Gestión de empresas y usuarios" };
    if (path.includes("/contratos"))
      return { title: "Contratos", sub: "Administración de contratos" };
    if (path.includes("/faenas"))
      return { title: "Faenas", sub: "Proyectos activos" };
    if (path.includes("/mandantes"))
      return { title: "Mandantes", sub: "Empresas mandantes y grupos mineros" };
    if (path.includes("/personal"))
      return { title: "Personal", sub: "Trabajadores y credenciales" };
    if (path.includes("/equipos"))
      return { title: "Equipos", sub: "Vehículos y maquinaria" };
    if (path.includes("/cargos"))
      return { title: "Cargos", sub: "Catálogo de cargos operativos" };
    if (path.includes("/requisitos"))
      return { title: "Requisitos", sub: "Matriz documental" };
    if (path.includes("/plantillas"))
      return { title: "Plantillas", sub: "Plantillas de requisitos" };
    if (path.includes("/reportes"))
      return { title: "Reportes", sub: "Métricas y descargas" };
    if (path.includes("/alertas"))
      return { title: "Alertas", sub: "Notificaciones y vencimientos" };
    if (path.includes("/calendario"))
      return { title: "Calendario", sub: "Vista mensual" };
    if (path.includes("/integraciones"))
      return { title: "Integraciones", sub: "Conexiones externas" };
    if (path.includes("/config"))
      return { title: "Configuración", sub: "Ajustes de cuenta" };
    return { title: "Inicio", sub: "Resumen de la plataforma" };
  };

  const { title, sub } = getTitulo();
  const name = user?.nombre ?? "Usuario";
  const initial = name.charAt(0).toUpperCase();

  const salir = async () => {
    const refresh = Api.refreshToken();
    await Api.auth.logout(refresh ?? undefined).catch(() => {});
    Api.clearSession();
    sessionStorage.clear();
    router.push("/login");
  };

  return (
    <header className="apphead">
      <button className="mob-menu-btn" onClick={onToggleMenu} aria-label="Abrir menú">
        <PlatformIcon name="menu" className="w-5 h-5" />
      </button>
      <div className="hleft">
        <h1 className="pagetitle">{title}</h1>
        <p className="pagesub">{sub}</p>
      </div>
      <div className="hright">
        <button
          type="button"
          className="hico-btn"
          onClick={() => (window as any).abrirCentroAyuda?.()}
          title="Centro de ayuda"
          aria-label="Centro de ayuda"
        >
          ?
        </button>

        {/* Campana de Notificaciones con Desplegable (oculto para RR.HH. y admin sin impersonar) */}
        {puedeConsultarAlertas && (
        <div ref={notifRef} className="relative">
          <button
            ref={bellBtnRef}
            type="button"
            className={`bell inline-flex items-center justify-center transition-colors ${
              notifOpen ? "border-[#3D62F5] ring-2 ring-[#3D62F5]/15" : "hover:border-[#3D62F5]"
            }`}
            onClick={toggleNotif}
            title="Notificaciones"
            aria-label={noLeidas > 0 ? `Notificaciones (${noLeidas} sin leer)` : "Notificaciones"}
            aria-haspopup="menu"
            aria-expanded={notifOpen}
            aria-controls="header-notif-menu"
          >
            <PlatformIcon name="bell" className="w-[18px] h-[18px] text-slate-700" />
            {noLeidas > 0 && <span className="bdot" aria-hidden="true" />}
          </button>

          {notifOpen && (
            <div
              id="header-notif-menu"
              role="menu"
              aria-label="Notificaciones recientes"
              className="fixed right-3 top-[68px] w-[calc(100vw-24px)] sm:absolute sm:right-0 sm:top-[calc(100%+8px)] sm:w-[380px] rounded-2xl border border-slate-200 bg-white shadow-xl z-[9999] overflow-hidden text-left"
            >
              {/* Cabecera */}
              <div className="flex items-center justify-between gap-2 px-4 py-3 border-b border-slate-100 bg-slate-50/70">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="text-sm font-bold text-slate-900 truncate">
                    Notificaciones recientes
                  </span>
                  {noLeidas > 0 && (
                    <span className="inline-flex items-center rounded-full bg-blue-100 px-2 py-0.5 text-[11px] font-bold text-blue-700 shrink-0">
                      {noLeidas}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={handleMarcarTodasLeidas}
                  disabled={!puedeConsultarAlertas || marcandoLeidas || noLeidas === 0}
                  className="text-xs font-semibold text-[#3D62F5] hover:text-[#2448E0] disabled:text-slate-400 disabled:cursor-not-allowed transition-colors shrink-0 bg-transparent border-0 p-0"
                >
                  {marcandoLeidas ? "Marcando..." : "Marcar leídas"}
                </button>
              </div>

              {/* Aviso de error puntual si ya hay lista cargada */}
              {errorNotif && alertas.length > 0 && (
                <div
                  role="alert"
                  className="px-4 py-2 bg-red-50 border-b border-red-100 text-[11px] font-medium text-red-700"
                >
                  {errorNotif}
                </div>
              )}

              {/* Lista de hasta 5 notificaciones */}
              <div className="max-h-[380px] overflow-y-auto divide-y divide-slate-100">
                {cargandoNotif && alertas.length === 0 ? (
                  <div
                    role="status"
                    aria-busy="true"
                    aria-label="Cargando notificaciones"
                    className="p-4 space-y-3"
                  >
                    {[0, 1, 2].map((idx) => (
                      <div key={idx} className="flex items-start gap-3 animate-pulse">
                        <div className="w-7 h-7 rounded-lg bg-slate-200 shrink-0" />
                        <div className="flex-1 space-y-1.5">
                          <div className="h-3.5 w-3/4 rounded bg-slate-200" />
                          <div className="h-3 w-1/2 rounded bg-slate-100" />
                        </div>
                      </div>
                    ))}
                  </div>
                ) : errorNotif && alertas.length === 0 ? (
                  <div className="px-4 py-6 text-center space-y-2">
                    <p className="text-xs font-medium text-slate-600">{errorNotif}</p>
                    <button
                      type="button"
                      onClick={() => cargarNotificaciones(true)}
                      className="text-xs font-semibold text-[#3D62F5] hover:underline bg-transparent border-0"
                    >
                      Reintentar
                    </button>
                  </div>
                ) : alertas.length === 0 ? (
                  <div role="status" className="px-4 py-8 text-center">
                    <div className="mx-auto mb-2 flex h-10 w-10 items-center justify-center rounded-full bg-slate-100 text-slate-400">
                      <PlatformIcon name="bell" className="w-5 h-5" />
                    </div>
                    <p className="text-xs font-semibold text-slate-600">
                      Sin notificaciones recientes
                    </p>
                  </div>
                ) : (
                  alertas.slice(0, 5).map((a) => {
                    const sev = SEVERIDAD_UI[a.severidad] ?? SEVERIDAD_UI.informativa;
                    return (
                      <button
                        key={a.id}
                        type="button"
                        role="menuitem"
                        onClick={() => handleClickAlerta(a)}
                        className={`w-full text-left px-4 py-3 flex items-start gap-3 transition-colors border-0 hover:bg-slate-50 focus:bg-slate-50 focus:outline-none ${
                          !a.leida ? "bg-blue-50/40" : "bg-white"
                        }`}
                      >
                        <span
                          className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border ${sev.badge}`}
                          aria-hidden="true"
                        >
                          <PlatformIcon name={sev.icon} className="w-3.5 h-3.5" />
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-start justify-between gap-2">
                            <span
                              className={`text-xs leading-snug line-clamp-2 ${
                                !a.leida ? "font-bold text-slate-900" : "font-medium text-slate-700"
                              }`}
                            >
                              {a.titulo}
                            </span>
                            {!a.leida && (
                              <span
                                className="mt-1 h-2 w-2 shrink-0 rounded-full bg-[#3D62F5]"
                                title="No leída"
                                aria-label="No leída"
                              />
                            )}
                          </div>
                          {a.descripcion && (
                            <p className="mt-0.5 text-[11px] text-slate-500 line-clamp-1">
                              {a.descripcion}
                            </p>
                          )}
                          <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-slate-500">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span
                                className={`inline-block h-1.5 w-1.5 rounded-full shrink-0 ${sev.dot}`}
                                aria-hidden="true"
                              />
                              <span className="font-semibold text-slate-600 shrink-0">
                                {SEVERIDAD_LABEL[a.severidad] ?? a.severidad}
                              </span>
                              <span aria-hidden="true">·</span>
                              <span className="truncate">{contextoAlerta(a)}</span>
                            </div>
                            <span className="shrink-0 text-[10px] font-medium text-slate-400">
                              {fechaRelativa(a.created_at)}
                            </span>
                          </div>
                        </div>
                      </button>
                    );
                  })
                )}
              </div>

              {/* Pie fijo */}
              <div className="border-t border-slate-100 bg-slate-50/70">
                <button
                  type="button"
                  role="menuitem"
                  onClick={irAAlertas}
                  className="w-full py-2.5 px-4 text-center text-xs font-bold text-[#3D62F5] hover:bg-blue-50/60 hover:text-[#2448E0] transition-colors bg-transparent border-0"
                >
                  Ver todas las alertas →
                </button>
              </div>
            </div>
          )}
        </div>
        )}

        {/* User Profile Chip with Dropdown */}
        <div
          ref={menuRef}
          className={`uchip-container relative ${openUserMenu ? "active" : ""}`}
          onMouseEnter={handleMouseEnter}
          onMouseLeave={handleMouseLeave}
          style={{ position: "relative", paddingBottom: "12px", marginBottom: "-12px" }}
        >
          <div
            className="uchip"
            onClick={() => {
              if (timeoutRef.current) clearTimeout(timeoutRef.current);
              setNotifOpen(false);
              setOpenUserMenu((prev) => !prev);
            }}
            style={{ cursor: "pointer", userSelect: "none" }}
            title="Opciones de usuario"
          >
            <div className="uav">{initial}</div>
            <div className="uinfo">
              <b>{name}</b>
              <small>{user?.email ?? ""}</small>
            </div>
            <span
              className="chev"
              style={{
                transform: openUserMenu ? "rotate(180deg)" : "rotate(0deg)",
                transition: "transform 0.2s ease",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                padding: "4px 6px",
                marginLeft: "4px",
              }}
            >
              <PlatformIcon name="chevronDown" className="w-3.5 h-3.5" />
            </span>
          </div>

          {/* User Options Dropdown Menu */}
          {openUserMenu && (
            <div
              className="user-dropdown-menu"
              style={{
                position: "absolute",
                top: "100%",
                right: 0,
                marginTop: "0px",
                width: "220px",
                backgroundColor: "#0F172A",
                border: "1px solid #1E3A5F",
                borderRadius: "12px",
                boxShadow: "0 10px 25px -5px rgba(0, 0, 0, 0.5)",
                padding: "8px 0",
                zIndex: 9999,
              }}
            >
              <div
                style={{
                  padding: "8px 16px 10px",
                  borderBottom: "1px solid #1E3A5F",
                  marginBottom: "4px",
                }}
              >
                <div style={{ color: "#F8FAFC", fontWeight: 700, fontSize: "0.9rem" }}>
                  {name}
                </div>
                <div style={{ color: "#94A3B8", fontSize: "0.78rem" }}>
                  {user?.email ?? ""}
                </div>
                {user?.company?.nombre && (
                  <div
                    className="flex items-center gap-1.5"
                    style={{
                      color: "#38BDF8",
                      fontSize: "0.75rem",
                      fontWeight: 600,
                      marginTop: "2px",
                    }}
                  >
                    <PlatformIcon name="building" className="w-3.5 h-3.5" /> {user.company.nombre}
                  </div>
                )}
              </div>

              <button
                onClick={() => {
                  setOpenUserMenu(false);
                  router.push("/config");
                }}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "9px 16px",
                  background: "transparent",
                  border: "none",
                  color: "#E2E8F0",
                  fontSize: "0.85rem",
                  fontWeight: 500,
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  transition: "background 0.15s",
                }}
                onMouseEnter={(e) =>
                  (e.currentTarget.style.backgroundColor = "rgba(255,255,255,0.08)")
                }
                onMouseLeave={(e) =>
                  (e.currentTarget.style.backgroundColor = "transparent")
                }
              >
                <PlatformIcon name="settings" className="w-4 h-4" /> Mi Perfil / Configuración
              </button>

              <button
                onClick={() => {
                  setOpenUserMenu(false);
                  router.push("/contratos");
                }}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "9px 16px",
                  background: "transparent",
                  border: "none",
                  color: "#E2E8F0",
                  fontSize: "0.85rem",
                  fontWeight: 500,
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  transition: "background 0.15s",
                }}
                onMouseEnter={(e) =>
                  (e.currentTarget.style.backgroundColor = "rgba(255,255,255,0.08)")
                }
                onMouseLeave={(e) =>
                  (e.currentTarget.style.backgroundColor = "transparent")
                }
              >
                <PlatformIcon name="clipboard" className="w-4 h-4" /> Mis Contratos
              </button>

              <div
                style={{
                  height: "1px",
                  backgroundColor: "#1E3A5F",
                  margin: "4px 0",
                }}
              />

              <button
                onClick={() => {
                  setOpenUserMenu(false);
                  salir();
                }}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "9px 16px",
                  background: "transparent",
                  border: "none",
                  color: "#F87171",
                  fontSize: "0.85rem",
                  fontWeight: 600,
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  transition: "background 0.15s",
                }}
                onMouseEnter={(e) =>
                  (e.currentTarget.style.backgroundColor = "rgba(239, 68, 68, 0.15)")
                }
                onMouseLeave={(e) =>
                  (e.currentTarget.style.backgroundColor = "transparent")
                }
              >
                <PlatformIcon name="logout" className="w-4 h-4" /> Cerrar sesión
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}

