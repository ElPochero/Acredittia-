"use client";

import React, { useEffect, useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { LANDING_SECTIONS } from "./sections";

/**
 * LandingNav — Barra de navegación fija con menú móvil accesible (< md).
 * - Cero URLs absolutas a acredittia.cl (R1)
 * - Sin selector de idioma (100% español) (R4, H-03)
 * - Enlace a login con prefetch para respuesta rápida (H-04)
 * - Anclas internas mapeadas a sections.ts
 */
const NAV_LINKS = [
  { href: `#${LANDING_SECTIONS.FLUJO}`, label: "Cómo funciona" },
  { href: `#${LANDING_SECTIONS.PLATAFORMA}`, label: "Plataforma" },
  { href: `#${LANDING_SECTIONS.AGENTES}`, label: "Agentes" },
  { href: `#${LANDING_SECTIONS.FAENAS}`, label: "Faenas" },
  { href: `#${LANDING_SECTIONS.BENEFICIADOS}`, label: "Quién se beneficia" },
];

export default function LandingNav() {
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileOpen]);

  return (
    <nav className="sticky top-0 z-50 px-[4%] sm:px-[6%] py-3 sm:py-3.5 bg-white/95 backdrop-blur-[10px] border-b border-landing-linea">
      <div className="max-w-[1180px] mx-auto w-full flex items-center justify-between gap-2">
        <div className="logo flex items-center shrink-0">
          <Link href="/" aria-label="Ir al inicio de Acredittia">
            <Image
              src="/acredittia-logo.svg"
              alt="ACREDITTIA"
              width={170}
              height={46}
              className="h-8 sm:h-[42px] w-auto"
              priority
            />
          </Link>
        </div>

        <div className="hidden md:flex items-center gap-5 lg:gap-7 font-semibold text-[0.84rem] lg:text-[0.9rem] text-landing-ink">
          <a
            href={`#${LANDING_SECTIONS.FLUJO}`}
            className="opacity-75 hover:opacity-100 hover:text-landing-azul transition-all"
          >
            Cómo funciona
          </a>
          <a
            href={`#${LANDING_SECTIONS.PLATAFORMA}`}
            className="opacity-75 hover:opacity-100 hover:text-landing-azul transition-all"
          >
            Plataforma
          </a>
          <a
            href={`#${LANDING_SECTIONS.AGENTES}`}
            className="opacity-75 hover:opacity-100 hover:text-landing-azul transition-all"
          >
            Agentes
          </a>
          <a
            href={`#${LANDING_SECTIONS.FAENAS}`}
            className="opacity-75 hover:opacity-100 hover:text-landing-azul transition-all"
          >
            Faenas
          </a>
          <a
            href={`#${LANDING_SECTIONS.BENEFICIADOS}`}
            className="opacity-75 hover:opacity-100 hover:text-landing-azul transition-all"
          >
            Quién se beneficia
          </a>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-2.5 shrink-0">
          <Link
            href="/login"
            prefetch={true}
            className="inline-flex items-center justify-center font-bold text-[0.78rem] sm:text-[0.88rem] px-2.5 py-1.5 sm:px-5 sm:py-2.5 rounded-full border-[1.5px] border-landing-linea text-landing-ink bg-transparent hover:border-landing-ink transition-all whitespace-nowrap active:scale-95 active:bg-slate-100 focus-visible:outline-2 focus-visible:outline-landing-azul cursor-pointer"
          >
            Iniciar sesión
          </Link>
          <a
            href={`#${LANDING_SECTIONS.CONTACT}`}
            className="hidden sm:inline-flex items-center justify-center gap-2 font-bold text-[0.84rem] sm:text-[0.88rem] px-3.5 py-1.5 sm:px-5 sm:py-2.5 rounded-full bg-landing-azul text-white hover:bg-landing-azul-d transition-colors whitespace-nowrap shadow-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-landing-azul"
          >
            Agendar demo →
          </a>
          <button
            type="button"
            className="md:hidden inline-flex items-center justify-center w-9 h-9 rounded-lg border border-landing-linea text-landing-ink hover:bg-slate-50"
            aria-label={mobileOpen ? "Cerrar menú" : "Abrir menú"}
            aria-expanded={mobileOpen}
            aria-controls="landing-mobile-menu"
            onClick={() => setMobileOpen((prev) => !prev)}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              {mobileOpen ? (
                <>
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </>
              ) : (
                <>
                  <line x1="3" y1="6" x2="21" y2="6" />
                  <line x1="3" y1="12" x2="21" y2="12" />
                  <line x1="3" y1="18" x2="21" y2="18" />
                </>
              )}
            </svg>
          </button>
        </div>
      </div>

      {mobileOpen && (
        <div
          id="landing-mobile-menu"
          className="md:hidden mt-3 pt-3 border-t border-landing-linea flex flex-col gap-2"
        >
          {NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              onClick={() => setMobileOpen(false)}
              className="px-2 py-2 rounded-lg text-sm font-semibold text-landing-ink hover:bg-slate-50 hover:text-landing-azul transition-colors"
            >
              {item.label}
            </a>
          ))}
          <a
            href={`#${LANDING_SECTIONS.CONTACT}`}
            onClick={() => setMobileOpen(false)}
            className="mt-1 inline-flex items-center justify-center gap-2 font-bold text-sm px-4 py-2.5 rounded-full bg-landing-azul text-white hover:bg-landing-azul-d transition-colors"
          >
            Agendar demo →
          </a>
        </div>
      )}
    </nav>
  );
}
