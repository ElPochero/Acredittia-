"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

export default function BottomNav() {
  const path = usePathname();

  const items: { href: string; icono: PlatformIconName; nombre: string }[] = [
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
        {items.map((item) => {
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
              {item.href === "/alertas" && (
                <span className="abn-badge" style={{ display: "none" }}>
                  !
                </span>
              )}
            </Link>
          );
        })}
      </div>
    </div>
  );
}
