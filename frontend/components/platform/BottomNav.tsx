"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import * as Api from "@/lib/platform/cliente";
import { getPermisos } from "@/lib/platform/permisos";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

export default function BottomNav() {
  const path = usePathname();
  const [noLeidas, setNoLeidas] = useState(0);

  const user = typeof window !== "undefined" ? Api.currentUser() : null;
  const impersonando =
    typeof window !== "undefined" ? Boolean(sessionStorage.getItem("impersonar_nombre")) : false;
  const { esAdmin, esRrhh, puedeVerAlertas } = getPermisos(user, impersonando);

  useEffect(() => {
    if (!puedeVerAlertas) return;
    const onActualizadas = (e: Event) => {
      const detail = (e as CustomEvent<{ no_leidas?: number }>).detail;
      if (typeof detail?.no_leidas === "number") setNoLeidas(detail.no_leidas);
    };
    window.addEventListener("alertas:actualizadas", onActualizadas);
    return () => window.removeEventListener("alertas:actualizadas", onActualizadas);
  }, [puedeVerAlertas]);

  const todos: { href: string; icono: PlatformIconName; nombre: string }[] = esRrhh
    ? [
        { href: "/certificacion-laboral", icono: "chart", nombre: "Certificación" },
        { href: "/config", icono: "settings", nombre: "Configuración" },
      ]
    : esAdmin && !impersonando
    ? [
        { href: "/admin", icono: "shield", nombre: "Admin" },
        { href: "/config", icono: "settings", nombre: "Configuración" },
      ]
    : [
        { href: "/dashboard", icono: "home", nombre: "Inicio" },
        { href: "/contratos", icono: "clipboard", nombre: "Contratos" },
        { href: "/certificacion-laboral", icono: "chart", nombre: "Certificación" },
        { href: "/personal", icono: "users", nombre: "Personal" },
        { href: "/equipos", icono: "truck", nombre: "Equipos" },
        { href: "/alertas", icono: "bell", nombre: "Alertas" },
      ];

  return (
    <div className="app-bottom-nav">
      <div className="abn-items">
        {todos.map((item) => {
          const active = path.startsWith(item.href) ? "active" : "";
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`abn-item ${active}`}
            >
              <span className="abn-ico">
                <PlatformIcon name={item.icono} className="w-[18px] h-[18px]" />
              </span>
              {item.nombre}
              {item.href === "/alertas" && noLeidas > 0 && (
                <span className="abn-badge">
                  {noLeidas > 99 ? "99+" : noLeidas}
                </span>
              )}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
