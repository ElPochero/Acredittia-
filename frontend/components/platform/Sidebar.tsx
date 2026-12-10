"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

const ITEMS: { href: string; icono: PlatformIconName; nombre: string }[] = [
  { href: "/dashboard", icono: "home", nombre: "Inicio" },
  { href: "/contratos", icono: "clipboard", nombre: "Contratos" },
  { href: "/certificacion-laboral", icono: "chart", nombre: "Certificación Laboral" },
  { href: "/mandantes", icono: "building", nombre: "Mandantes" },
  { href: "/personal", icono: "users", nombre: "Personal" },
  { href: "/equipos", icono: "truck", nombre: "Equipos / Vehículos" },
  { href: "/cargos", icono: "idcard", nombre: "Cargos" },
  { href: "/requisitos", icono: "file", nombre: "Requisitos" },
  { href: "/plantillas", icono: "ruler", nombre: "Plantillas" },
  { href: "/reportes", icono: "chart", nombre: "Reportes" },
  { href: "/alertas", icono: "bell", nombre: "Alertas" },
  { href: "/calendario", icono: "calendar", nombre: "Calendario" },
  { href: "/integraciones", icono: "plug", nombre: "Integraciones" },
];

export default function Sidebar({
  isOpen,
  onClose,
}: {
  isOpen?: boolean;
  onClose?: () => void;
}) {
  const path = usePathname();
  const router = useRouter();
  const [currentRoute, setCurrentRoute] = useState(path || "/dashboard");
  const [noLeidas, setNoLeidas] = useState(0);
  const user = typeof window !== "undefined" ? Api.currentUser() : null;
  const impersonando =
    typeof window !== "undefined"
      ? sessionStorage.getItem("impersonar_nombre")
      : null;
  const permisos = getPermisos(user, Boolean(impersonando));
  const { esAdmin, esRrhh, puedeVerAlertas } = permisos;
  const visibleItems = esRrhh
    ? ITEMS.filter((it) => it.href === "/certificacion-laboral")
    : esAdmin && !impersonando
    ? []
    : ITEMS;

  useEffect(() => {
    if (path) setCurrentRoute(path);
  }, [path]);

  useEffect(() => {
    const handlePopState = () => {
      if (typeof window !== "undefined") {
        setCurrentRoute(window.location.pathname);
      }
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    if (!puedeVerAlertas) return;
    const cargar = () => {
      Api.alertas
        .resumen()
        .then((r) => setNoLeidas(r?.no_leidas ?? 0))
        .catch(() => {});
    };
    cargar();
    const onActualizadas = (e: Event) => {
      const detail = (e as CustomEvent<{ no_leidas?: number }>).detail;
      if (typeof detail?.no_leidas === "number") {
        setNoLeidas(detail.no_leidas);
      } else {
        cargar();
      }
    };
    window.addEventListener("alertas:actualizadas", onActualizadas);
    return () => window.removeEventListener("alertas:actualizadas", onActualizadas);
  }, [puedeVerAlertas]);

  const handleNav = (e: React.MouseEvent, href: string) => {
    e.preventDefault();
    setCurrentRoute(href);
    onClose?.();
    if (typeof (window as any).setAppRoute === "function") {
      (window as any).setAppRoute(href);
    } else {
      router.push(href);
    }
  };

  const salir = async () => {
    const refresh = Api.refreshToken();
    await Api.auth.logout(refresh ?? undefined).catch(() => {});
    Api.clearSession();
    sessionStorage.clear();
    router.push("/login");
  };

  const subtitulo = esAdmin
    ? "Administración"
    : (user?.contrato?.nombre ?? user?.company?.nombre ?? "Mi Empresa");
  const name = user?.nombre ?? "Usuario";
  const initial = name.charAt(0).toUpperCase();

  const isItemActive = (href: string) => {
    if (href === "/dashboard") return currentRoute === "/dashboard" || currentRoute === "/";
    if (href === "/mandantes" && currentRoute.startsWith("/faenas")) return true;
    return currentRoute.startsWith(href);
  };

  // Tooltip fuera del sidebar: el pseudo-elemento CSS se recortaba contra el
  // overflow del carril (H-02). Se posiciona por rect en un portal al body.
  const [tip, setTip] = useState<{ text: string; x: number; y: number } | null>(null);
  const mostrarTip = (e: React.MouseEvent, texto: string) => {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setTip({ text: texto, x: r.right + 10, y: r.top + r.height / 2 });
  };

  return (
    <>
      <aside className={`side ${isOpen ? "mob-open" : ""}`}>
        {/* Logo */}
        <div className="slogo" onClick={(e) => handleNav(e, esRrhh ? "/certificacion-laboral" : "/dashboard")} style={{ cursor: "pointer" }}>
          <svg
            className="mark"
            viewBox="0 0 100 92"
            xmlns="http://www.w3.org/2000/svg"
          >
            <defs>
              <linearGradient id="cop1b" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0" stopColor="#e3ad74" />
                <stop offset=".5" stopColor="#c98a4b" />
                <stop offset="1" stopColor="#8f5223" />
              </linearGradient>
              <linearGradient id="cop2b" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0" stopColor="#f2cda0" />
                <stop offset="1" stopColor="#b06a30" />
              </linearGradient>
            </defs>
            <path
              d="M50 6 L92 80 L66 80 L50 42 L34 80 L8 80 Z"
              fill="url(#cop1b)"
            />
            <path d="M50 6 L66 36 L50 44 Z" fill="url(#cop2b)" />
            <path
              d="M50 6 L92 80 L80 80 L50 24 Z"
              fill="#6e3e18"
              opacity=".22"
            />
          </svg>
          <div>
            <span className="wm">
              ACREDIT<span className="cyan">TIA</span>
            </span>
            <span className="wmsub">Plataforma de Acreditación</span>
          </div>
        </div>

        {/* User Info */}
        <div className="suser">
          <div className="su-av" id="su-av">
            {initial}
          </div>
          <div className="su-info">
            <b id="su-name">{name}</b>
            <small id="su-role">{esAdmin ? "Administrador" : esRrhh ? "Encargado RR.HH." : user?.role === "adc" ? "Auditor ADC" : "Usuario"}</small>
          </div>
        </div>

        {/* Company Selector */}
        <div
          className="orgsw"
          onClick={(e) => {
            if (esAdmin) {
              handleNav(e, "/admin");
            } else {
              (window as any).toast?.("El cambio de empresa está disponible solo para administradores.");
            }
          }}
        >
          <span className="orgic">
            <PlatformIcon name="pickaxe" className="w-4 h-4" />
          </span>
          <span className="orgnm" id="dyn-orgname">
            {subtitulo}
          </span>
          <span className="chev">
            <PlatformIcon name="chevronDown" className="w-4 h-4" />
          </span>
        </div>

        {impersonando && (
          <div className="mx-3 mb-2 rounded-lg bg-amber-500/90 px-3 py-2 text-xs font-semibold text-white">
            Viendo como {impersonando}
            <button
              className="ml-2 underline"
              onClick={(e) => {
                sessionStorage.clear();
                handleNav(e, "/admin");
              }}
            >
              salir
            </button>
          </div>
        )}

        {/* Navigation */}
        <nav className="snav" id="snav">
          {esAdmin && (
            <Link
              href="/admin"
              onClick={(e) => handleNav(e, "/admin")}
              onMouseEnter={(e) => mostrarTip(e, "Panel admin")}
              onMouseLeave={() => setTip(null)}
              className={`snavi ${isItemActive("/admin") ? "active" : ""}`}
              aria-label="Panel admin"
            >
              <span className="ico">
                <PlatformIcon name="shield" />
              </span>
              Panel admin
            </Link>
          )}
          {(!esAdmin || impersonando) &&
            visibleItems.map((i) => (
              <Link
                key={i.href}
                href={i.href}
                onClick={(e) => handleNav(e, i.href)}
                onMouseEnter={(e) => mostrarTip(e, i.nombre)}
                onMouseLeave={() => setTip(null)}
                className={`snavi ${isItemActive(i.href) ? "active" : ""}`}
                aria-label={i.nombre}
              >
                <span className="ico">
                  <PlatformIcon name={i.icono} />
                </span>
                {i.nombre}
                {i.href === "/alertas" && noLeidas > 0 && (
                  <span className="nbadge">{noLeidas}</span>
                )}
              </Link>
            ))}
        </nav>

        {/* Bottom Menu */}
        <div className="sbottom">
          <Link
            href="/config"
            onClick={(e) => handleNav(e, "/config")}
            onMouseEnter={(e) => mostrarTip(e, "Configuración")}
            onMouseLeave={() => setTip(null)}
            className={`snavi ${isItemActive("/config") ? "active" : ""}`}
            aria-label="Configuración"
          >
            <span className="ico">
              <PlatformIcon name="settings" />
            </span>
            Configuración
          </Link>
          <a
            className="snavi"
            onClick={() => (window as any).abrirCentroAyuda?.()}
            onMouseEnter={(e) => mostrarTip(e, "Ayuda")}
            onMouseLeave={() => setTip(null)}
            style={{ cursor: "pointer" }}
            aria-label="Ayuda"
          >
            <span className="ico">
              <PlatformIcon name="help" />
            </span>
            Ayuda
          </a>
          <a
            className="snavi snavi-logout"
            onClick={salir}
            onMouseEnter={(e) => mostrarTip(e, "Cerrar sesión")}
            onMouseLeave={() => setTip(null)}
            style={{ cursor: "pointer" }}
            aria-label="Cerrar sesión"
          >
            <span className="ico">
              <PlatformIcon name="logout" />
            </span>
            Cerrar sesión
          </a>
        </div>
      </aside>

      {isOpen && (
        <div
          className="mob-overlay"
          onClick={onClose}
          style={{ display: "block" }}
        ></div>
      )}

      {tip && createPortal(
        <div className="snav-tip" style={{ position: "fixed", left: tip.x, top: tip.y }}>
          {tip.text}
        </div>,
        document.body,
      )}
    </>
  );
}
