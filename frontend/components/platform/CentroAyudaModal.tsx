"use client";

import React, { useEffect, useMemo, useState } from "react";
import * as Api from "@/lib/platform/cliente";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

interface CentroAyudaModalProps {
  isOpen: boolean;
  onClose: () => void;
}

interface SeccionManual {
  id: string;
  titulo: string;
  subtitulo: string;
  icono: PlatformIconName;
  resumen: string;
  pasos: string[];
  notas?: string[];
}

interface CategoriaFaq {
  modulo: string;
  items: { q: string; a: string }[];
}

const MANUAL_SECCIONES: SeccionManual[] = [
  {
    id: "inicio-roles",
    titulo: "1. Primeros pasos y Roles",
    subtitulo: "Acceso, aprobación de cuenta y permisos por perfil",
    icono: "shield",
    resumen:
      "Al registrar una nueva empresa en la pantalla de acceso, la cuenta queda en estado pendiente hasta la aprobación del administrador de Acredittia. Una vez aprobada, el usuario principal puede invitar miembros desde Configuración y asignarles roles.",
    pasos: [
      "Empresa (company): acceso completo a todos los contratos, unidades de negocio, catálogos, integraciones y usuarios de la empresa.",
      "Administrador de Contrato / Encargado (adc / contract_admin): gestiona contratos asignados, sube/revisa documentos, valida entregas laborales y cierra períodos.",
      "RR.HH. (rrhh): atiende la bandeja de pendientes laborales, carga documentos mensuales de nómina y corrige observaciones del ADC.",
      "Visor (visor): acceso de solo lectura para auditoría o consulta sin permiso para crear, editar ni eliminar registros.",
    ],
    notas: [
      "Cada empresa opera aislada mediante Row-Level Security (RLS) en PostgreSQL: ningún usuario puede ver ni modificar datos de otra empresa.",
    ],
  },
  {
    id: "dashboard",
    titulo: "2. Panel Principal (Dashboard)",
    subtitulo: "KPIs globales, próximos vencimientos y Vigía IA",
    icono: "chart",
    resumen:
      "El Dashboard consolida el porcentaje de cumplimiento de todos los contratos activos, el estado de acreditación de personal y equipos, alertas críticas abiertas y documentos próximos a vencer en 30 días.",
    pasos: [
      "Revisa la tarjeta de KPIs superiores para detectar contratos críticos o documentos vencidos.",
      "Haz clic en cualquier contrato de la tabla de cumplimiento para abrir su vista detallada.",
      "Usa la campana de alertas en la barra superior para saltar directo a las 5 alertas más recientes.",
    ],
  },
  {
    id: "contratos",
    titulo: "3. Gestión de Contratos",
    subtitulo: "Alta, edición, unidades de negocio y pestañas",
    icono: "clipboard",
    resumen:
      "El módulo Contratos concentra toda la operación por faena y mandante. Puedes alternar entre vista Tabla y Tarjetas, agrupar por Unidad de Negocio y exportar el listado filtrado a CSV.",
    pasos: [
      "Crear contrato: pulsa '+ Nuevo contrato', elige faena/mandante, fechas (o indefinido) y requisitos iniciales (manual o desde plantilla).",
      "Editar contrato: usa el botón 'Editar contrato' dentro del contrato o el ícono de lápiz en la tabla para modificar nombre, código, fechas, estado, mandante o unidad de negocio.",
      "Unidades de negocio: organiza contratos por gerencia o contrato marco; los encargados de unidad heredan acceso automático a sus contratos.",
      "Compartir y Correos: asigna usuarios al contrato con 'Compartir' y define destinatarios de avisos automáticos en 'Correos'.",
    ],
    notas: [
      "Un contrato en estado 'Terminado' queda bloqueado en solo lectura para preservar la evidencia histórica.",
    ],
  },
  {
    id: "documentos-ia",
    titulo: "4. Documentos y Vigía IA",
    subtitulo: "Carga segura, validación automática y reutilización",
    icono: "file",
    resumen:
      "Cada requisito del contrato (Empresa, Personal, Equipos o Carpeta de Arranque) se gestiona con archivos PDF/JPG/PNG subidos mediante URLs firmadas temporales directamente al almacenamiento cifrado.",
    pasos: [
      "Haz clic en 'Subir documento' en la ficha del trabajador, equipo o pestaña Empresa/Documentos.",
      "Vigía IA analiza el archivo, extrae vigencia, RUT/patente y verifica coherencia documental, emitiendo estado Validado, Con observaciones o Con errores.",
      "Reutilización documental: si un trabajador ya tiene documentos vigentes en otro contrato de tu empresa, usa 'Reutilizar documentos vigentes' dentro de su ficha para copiarlos en 1 clic.",
      "Marca el estado de subida en la plataforma del mandante (Sin subir, Subido, Aprobado) una vez cargado en el portal externo.",
    ],
    notas: [
      "Formatos permitidos: PDF, JPG y PNG (además de DOC/DOCX en contratos y XLSX/CSV en Carpeta de Arranque).",
    ],
  },
  {
    id: "personal-equipos",
    titulo: "5. Personal, Equipos y Licencia Interna",
    subtitulo: "RUT chileno, vista Cuadrícula y expediente EMSIPOR",
    icono: "users",
    resumen:
      "Administra la dotación y flota a nivel global (/personal y /equipos) o dentro de cada contrato. La vista 'Cuadrícula' muestra la matriz completa sujeto × requisito para detectar brechas de un vistazo.",
    pasos: [
      "Alta individual o masiva: agrega trabajadores (RUT validado módulo 11) o vehículos manualmente, desde Excel o importándolos desde el listado general / flota.",
      "Sincronización RR.HH.: importa trabajadores desde BUK o Talana usando el botón de sincronización en Personal o dentro del contrato.",
      "Filtros y exportación: filtra por estado, cargo o tipo de equipo y descarga la matriz en CSV o ábrela en 'Hoja de cálculo' (TSV).",
      "Licencia Interna / EMSIPOR: para trabajadores marcados como conductores, gestiona los documentos obligatorios de conducción interna y su estado de habilitación.",
    ],
  },
  {
    id: "certificacion-laboral",
    titulo: "6. Certificación Laboral Mensual",
    subtitulo: "Períodos, flujo RR.HH. ↔ ADC y paquete de auditoría",
    icono: "checkCircle",
    resumen:
      "Controla el cumplimiento laboral y previsional mes a mes por contrato (F30, F30-1, liquidaciones, cotizaciones, contratos y finiquitos) con trazabilidad inmutable.",
    pasos: [
      "Crea o selecciona el período mensual del contrato y revisa la nómina sincronizada (manual o vía BUK/Talana).",
      "RR.HH. sube los respaldos desde 'Mis Pendientes RR.HH.' o directo en la matriz del período; cada archivo queda automáticamente en estado 'En revisión'.",
      "El ADC audita cada documento (Aprobar, Observar o Rechazar con comentario) generando nuevas versiones numeradas cuando RR.HH. corrige.",
      "Al alcanzar 100% de aprobación, cierra formalmente el período y descarga el 'Paquete de Auditoría' (ZIP con manifiesto firmado criptográficamente).",
    ],
  },
  {
    id: "catalogos",
    titulo: "7. Mandantes, Faenas, Plantillas y Cargos",
    subtitulo: "Estandarización de requisitos reutilizables",
    icono: "building",
    resumen:
      "Centraliza la configuración base para acelerar el arranque de nuevos contratos sin recrear listas de requisitos desde cero.",
    pasos: [
      "Mandantes y Faenas: consulta contratos agrupados por mandante y agrega nuevas faenas con '+ Nueva faena'.",
      "Plantillas: crea modelos reutilizables por ámbito (Empresa, Personal, Equipos, Licencia) o guarda un contrato existente como plantilla.",
      "Cargos y Requisitos: define cargos específicos para que cada requisito de personal se asigne solo a quienes corresponda.",
    ],
  },
  {
    id: "alertas-calendario",
    titulo: "8. Alertas y Calendario",
    subtitulo: "Seguimiento preventivo de vencimientos y agendamiento",
    icono: "bell",
    resumen:
      "El sistema genera alertas automáticas antes del vencimiento de documentos (configurable a 30/15/7 días) y las proyecta en el calendario operacional.",
    pasos: [
      "En Alertas, filtra por severidad, ámbito, origen o contrato y marca cada alerta como resuelta al renovar el documento.",
      "En Calendario, visualiza vencimientos y eventos manuales (exámenes ocupacionales, inducciones, mantenciones).",
      "Desde la ficha de un trabajador, usa 'Agendar examen' para programar horas médicas o cursos con aviso automático.",
    ],
  },
  {
    id: "reportes-exportacion",
    titulo: "9. Reportes y Exportación",
    subtitulo: "Descarga estructurada para mandantes y auditorías",
    icono: "package",
    resumen:
      "Genera reportes ejecutivos de cumplimiento y paquetes ZIP organizados por carpeta listos para presentar ante mandantes o auditorías.",
    pasos: [
      "Dentro de un contrato, pulsa 'Exportar' para descargar un ZIP agrupado por plataforma, sujeto o requisito.",
      "Pulsa 'Descargar reporte' para obtener el informe consolidado de estado del contrato.",
      "En el módulo Reportes, genera informes históricos por empresa, personal acreditado, equipos y vencimientos.",
    ],
  },
  {
    id: "integraciones",
    titulo: "10. Integraciones y Bóveda de Secretos",
    subtitulo: "BUK, Talana y WhatsApp Cloud API",
    icono: "plug",
    resumen:
      "Acredittia resguarda todas las credenciales y tokens en una bóveda criptográfica segura (Key Vault / Secrets Manager), nunca en texto plano en la base de datos.",
    pasos: [
      "BUK RR.HH.: configura tu subdominio y API Key en Integraciones para importar trabajadores activos y actualizar nóminas laborales.",
      "Talana RR.HH.: ingresa tu API Token en Integraciones para sincronizar colaboradores activos y períodos laborales.",
      "WhatsApp Business API: configura WABA ID, Phone Number ID, Access Token y plantilla aprobada para notificaciones y recepción vía webhook.",
      "Revisa la pestaña 'Registro de sincronizaciones' para auditar cada corrida, cantidad de registros procesados y posibles errores de credenciales.",
    ],
    notas: [
      "Los conectores de portales externos (SIGA, WorkMate, MetaContratas, Webcontrol y Google Drive) requieren convenio técnico con cada mandante y figuran marcados como no disponibles hasta su habilitación.",
    ],
  },
];

const FAQS: CategoriaFaq[] = [
  {
    modulo: "Personal y RUT",
    items: [
      {
        q: "¿Cómo se valida el formato del RUT chileno?",
        a: "Acredittia valida el dígito verificador módulo 11. Puedes escribirlo con o sin puntos (ej. 12.345.678-9 o 12345678-9) y el sistema lo normaliza automáticamente.",
      },
      {
        q: "¿Puede un trabajador estar en más de un contrato a la vez?",
        a: "Sí. Al agregarlo en otro contrato de la empresa puedes reutilizar en 1 clic sus documentos vigentes para evitar recargas duplicadas.",
      },
    ],
  },
  {
    modulo: "Documentos e IA",
    items: [
      {
        q: "¿Por qué los archivos se cargan mediante URLs firmadas temporales?",
        a: "Para garantizar integridad y rendimiento: el archivo viaja cifrado directo al almacenamiento cloud y el backend nunca expone claves del bucket al navegador.",
      },
      {
        q: "¿Qué ocurre cuando Vigía IA marca un documento 'Con observaciones'?",
        a: "El documento queda visible para revisión humana detallando el hallazgo (vencimiento próximo, discrepancia de nombre/RUT o ilegibilidad) para que puedas corregirlo o validarlo.",
      },
    ],
  },
  {
    modulo: "Certificación Laboral y EMSIPOR",
    items: [
      {
        q: "¿Subir un documento en Certificación Laboral lo aprueba automáticamente?",
        a: "No. Toda carga entra en estado 'En revisión' y requiere aprobación explícita del ADC para preservar la separación de roles y la trazabilidad de auditoría.",
      },
      {
        q: "¿Cuándo se activa el expediente EMSIPOR / Licencia Interna?",
        a: "Al marcar a un trabajador como conductor en el contrato, se habilita su checklist de conducción interna (licencia municipal, psicosensotécnico, manejo defensivo y hoja de vida).",
      },
    ],
  },
];

export default function CentroAyudaModal({ isOpen, onClose }: CentroAyudaModalProps) {
  const [tab, setTab] = useState<"manual" | "faq" | "soporte">("manual");
  const [seccionId, setSeccionId] = useState<string>(MANUAL_SECCIONES[0].id);
  const [busqueda, setBusqueda] = useState("");
  const [faqAbierta, setFaqAbierta] = useState<string | null>(null);
  const [asunto, setAsunto] = useState("");
  const [mensaje, setMensaje] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [enviadoOk, setEnviadoOk] = useState(false);
  const [errorEnvio, setErrorEnvio] = useState<string | null>(null);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    if (isOpen) {
      setBusqueda("");
      setFaqAbierta(null);
      setEnviadoOk(false);
      setErrorEnvio(null);
      document.body.style.overflow = "hidden";
      window.addEventListener("keydown", handleKeyDown);
    }
    return () => {
      document.body.style.overflow = "";
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, onClose]);

  const seccionesFiltradas = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    if (!q) return MANUAL_SECCIONES;
    return MANUAL_SECCIONES.filter(
      (s) =>
        s.titulo.toLowerCase().includes(q) ||
        s.subtitulo.toLowerCase().includes(q) ||
        s.resumen.toLowerCase().includes(q) ||
        s.pasos.some((p) => p.toLowerCase().includes(q)) ||
        (s.notas || []).some((n) => n.toLowerCase().includes(q))
    );
  }, [busqueda]);

  const seccionActiva =
    seccionesFiltradas.find((s) => s.id === seccionId) || seccionesFiltradas[0] || null;

  const faqsFiltradas = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    if (!q) return FAQS;
    return FAQS.map((cat) => ({
      ...cat,
      items: cat.items.filter(
        (item) =>
          item.q.toLowerCase().includes(q) ||
          item.a.toLowerCase().includes(q) ||
          cat.modulo.toLowerCase().includes(q)
      ),
    })).filter((cat) => cat.items.length > 0);
  }, [busqueda]);

  if (!isOpen) return null;

  const enviarTicket = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!asunto.trim() || !mensaje.trim()) return;
    setEnviando(true);
    setErrorEnvio(null);
    try {
      const user = Api.currentUser();
      const res = await fetch("/api/contacto", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          nombre: user?.nombre || user?.email || "Usuario Acredittia",
          apellido: user?.role ? `[${user.role}]` : "",
          email: user?.email || "soporte@acredittia.cl",
          empresa: user?.company?.nombre || "Plataforma Acredittia",
          mensaje: `Asunto: ${asunto.trim()}\n\n${mensaje.trim()}`,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok || !data?.ok) {
        throw new Error(
          data?.error ||
            "No fue posible entregar la consulta automáticamente. Escríbenos a soporte@acredittia.cl."
        );
      }
      setEnviadoOk(true);
    } catch (err: any) {
      setErrorEnvio(
        err?.message ||
          "No se pudo enviar el ticket. Por favor escribe directamente a soporte@acredittia.cl."
      );
    } finally {
      setEnviando(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950/70 backdrop-blur-sm p-4 overflow-y-auto"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Manual de Usuario y Centro de Ayuda"
        className="w-full max-w-4xl bg-white rounded-2xl shadow-2xl border border-slate-200 overflow-hidden flex flex-col max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="bg-slate-900 px-6 py-4 flex items-center justify-between border-b border-slate-800">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-cyan-500/20 text-cyan-400 flex items-center justify-center border border-cyan-500/30">
              <PlatformIcon name="book" className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base sm:text-lg font-bold text-white tracking-tight">
                Manual de Usuario y Centro de Ayuda
              </h2>
              <p className="text-xs text-slate-400">
                Guía operativa completa de ACREDITTIA · Flujos, roles y soporte
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-8 h-8 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 flex items-center justify-center transition-colors cursor-pointer"
            aria-label="Cerrar manual de usuario"
          >
            ✕
          </button>
        </div>

        {/* Navegación y Buscador */}
        <div className="bg-slate-50 border-b border-slate-200 px-6 py-2.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-1">
            {(
              [
                ["manual", "Manual de Usuario"],
                ["faq", "Preguntas Frecuentes"],
                ["soporte", "Soporte"],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onClick={() => setTab(k)}
                className={`px-3.5 py-2 text-xs font-bold rounded-lg transition-all cursor-pointer ${
                  tab === k
                    ? "bg-white text-cyan-700 shadow-sm border border-slate-200"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          {tab !== "soporte" && (
            <div className="relative w-full sm:w-64">
              <input
                type="text"
                value={busqueda}
                onChange={(e) => setBusqueda(e.target.value)}
                placeholder="Buscar en el manual..."
                aria-label="Buscar en el manual de usuario"
                className="w-full pl-8 pr-3 py-1.5 bg-white border border-slate-200 rounded-lg text-xs text-slate-800 focus:outline-none focus:border-cyan-500"
              />
              <span className="absolute left-2.5 top-2 text-slate-400">
                <PlatformIcon name="search" className="w-3.5 h-3.5" />
              </span>
            </div>
          )}
        </div>

        {/* Contenido */}
        <div className="flex-1 overflow-y-auto p-6">
          {tab === "manual" && (
            <div className="flex flex-col md:flex-row gap-5">
              {/* Índice lateral */}
              <nav
                aria-label="Capítulos del manual"
                className="w-full md:w-64 shrink-0 space-y-1 md:border-r md:border-slate-200 md:pr-4"
              >
                {seccionesFiltradas.length === 0 ? (
                  <p className="text-xs text-slate-400 py-4">
                    Sin capítulos para «{busqueda}».
                  </p>
                ) : (
                  seccionesFiltradas.map((sec) => {
                    const activa = seccionActiva?.id === sec.id;
                    return (
                      <button
                        key={sec.id}
                        type="button"
                        onClick={() => setSeccionId(sec.id)}
                        className={`w-full text-left px-3 py-2 rounded-lg text-xs font-semibold flex items-center gap-2 transition-colors cursor-pointer ${
                          activa
                            ? "bg-cyan-50 text-cyan-800 border border-cyan-200"
                            : "text-slate-600 hover:bg-slate-100 border border-transparent"
                        }`}
                      >
                        <PlatformIcon
                          name={sec.icono}
                          className={`w-3.5 h-3.5 shrink-0 ${
                            activa ? "text-cyan-700" : "text-slate-400"
                          }`}
                        />
                        <span className="truncate">{sec.titulo}</span>
                      </button>
                    );
                  })
                )}
              </nav>

              {/* Detalle del capítulo */}
              <div className="flex-1 min-w-0">
                {seccionActiva ? (
                  <article className="space-y-4">
                    <div className="flex items-start gap-3 pb-3 border-b border-slate-100">
                      <div className="w-10 h-10 rounded-xl bg-slate-100 text-slate-700 flex items-center justify-center shrink-0">
                        <PlatformIcon name={seccionActiva.icono} className="w-5 h-5" />
                      </div>
                      <div>
                        <h3 className="text-base font-bold text-slate-900">
                          {seccionActiva.titulo}
                        </h3>
                        <p className="text-xs text-slate-500 mt-0.5">
                          {seccionActiva.subtitulo}
                        </p>
                      </div>
                    </div>

                    <p className="text-xs sm:text-[0.82rem] text-slate-700 leading-relaxed">
                      {seccionActiva.resumen}
                    </p>

                    <div className="space-y-2">
                      <h4 className="text-[0.72rem] font-bold uppercase tracking-wider text-slate-500">
                        Cómo operar paso a paso
                      </h4>
                      <ol className="space-y-2">
                        {seccionActiva.pasos.map((paso, idx) => (
                          <li
                            key={idx}
                            className="flex items-start gap-2.5 bg-slate-50 border border-slate-200/80 rounded-xl p-3 text-xs text-slate-700 leading-relaxed"
                          >
                            <span className="w-5 h-5 rounded-full bg-slate-900 text-white text-[0.68rem] font-bold flex items-center justify-center shrink-0 mt-0.5">
                              {idx + 1}
                            </span>
                            <span>{paso}</span>
                          </li>
                        ))}
                      </ol>
                    </div>

                    {seccionActiva.notas && seccionActiva.notas.length > 0 && (
                      <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3.5 space-y-1.5">
                        <div className="text-[0.72rem] font-bold text-amber-900 uppercase tracking-wider flex items-center gap-1.5">
                          <PlatformIcon name="alert" className="w-3.5 h-3.5 text-amber-600" />
                          Notas importantes
                        </div>
                        {seccionActiva.notas.map((nota, i) => (
                          <p key={i} className="text-xs text-amber-900 leading-relaxed">
                            {nota}
                          </p>
                        ))}
                      </div>
                    )}
                  </article>
                ) : (
                  <div className="py-12 text-center text-xs text-slate-500">
                    No se encontraron secciones del manual para esa búsqueda.
                  </div>
                )}
              </div>
            </div>
          )}

          {tab === "faq" && (
            <div className="space-y-6">
              {faqsFiltradas.length === 0 ? (
                <div className="text-center py-10 text-slate-500 text-sm">
                  No se encontraron preguntas para «{busqueda}».
                </div>
              ) : (
                faqsFiltradas.map((categoria) => (
                  <div key={categoria.modulo} className="space-y-2.5">
                    <h3 className="text-xs font-extrabold uppercase tracking-wider text-slate-500 border-b border-slate-100 pb-1.5">
                      {categoria.modulo}
                    </h3>
                    <div className="space-y-2">
                      {categoria.items.map((item) => {
                        const abierta = faqAbierta === item.q;
                        return (
                          <div
                            key={item.q}
                            className="border border-slate-200 rounded-xl overflow-hidden"
                          >
                            <button
                              type="button"
                              onClick={() => setFaqAbierta(abierta ? null : item.q)}
                              className="w-full px-4 py-3 text-left flex items-center justify-between bg-slate-50/60 hover:bg-slate-50 text-xs font-bold text-slate-800 cursor-pointer"
                            >
                              <span>{item.q}</span>
                              <span className="text-slate-400 ml-2">
                                {abierta ? "−" : "+"}
                              </span>
                            </button>
                            {abierta && (
                              <div className="px-4 py-3 text-xs text-slate-600 leading-relaxed bg-white border-t border-slate-100">
                                {item.a}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {tab === "soporte" && (
            <div className="space-y-5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <a
                  href="mailto:soporte@acredittia.cl?subject=Soporte%20ACREDITTIA"
                  className="bg-slate-50 hover:bg-slate-100 border border-slate-200 rounded-xl p-4 space-y-1 transition-colors block"
                >
                  <div className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                    Correo directo
                  </div>
                  <div className="text-sm font-bold text-blue-700 underline">
                    soporte@acredittia.cl
                  </div>
                  <div className="text-xs text-slate-500">
                    Abre tu cliente de correo para incidencias o adjuntos
                  </div>
                </a>
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-4 space-y-1">
                  <div className="text-xs font-bold text-slate-500 uppercase tracking-wider">
                    Atención operacional
                  </div>
                  <div className="text-sm font-bold text-emerald-700">
                    Soporte en horario hábil y turnos faena
                  </div>
                  <div className="text-xs text-slate-500">
                    Indica el código de contrato y el RUT o patente involucrada
                  </div>
                </div>
              </div>

              {enviadoOk ? (
                <div className="bg-emerald-50 border border-emerald-300 rounded-xl p-5 text-center space-y-2">
                  <div className="flex justify-center">
                    <PlatformIcon name="checkCircle" className="w-7 h-7 text-emerald-600" />
                  </div>
                  <h4 className="font-bold text-sm text-emerald-900">
                    Consulta enviada a Soporte
                  </h4>
                  <p className="text-xs text-emerald-800 leading-relaxed max-w-md mx-auto">
                    Tu solicitud fue recibida correctamente. Responderemos al correo asociado a tu cuenta.
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      setAsunto("");
                      setMensaje("");
                      setEnviadoOk(false);
                      setErrorEnvio(null);
                    }}
                    className="mt-2 text-xs text-emerald-700 font-bold underline cursor-pointer"
                  >
                    Enviar otra consulta
                  </button>
                </div>
              ) : (
                <form
                  onSubmit={enviarTicket}
                  className="space-y-4 border border-slate-200 rounded-xl p-5 bg-white"
                >
                  <h4 className="text-xs font-bold text-slate-800 uppercase tracking-wider">
                    Enviar consulta a soporte técnico
                  </h4>
                  {errorEnvio && (
                    <div
                      role="alert"
                      className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 font-medium"
                    >
                      {errorEnvio}
                    </div>
                  )}
                  <div className="space-y-1.5">
                    <label className="text-xs font-bold text-slate-700" htmlFor="soporte-asunto">
                      Asunto o módulo afectado
                    </label>
                    <input
                      id="soporte-asunto"
                      type="text"
                      placeholder="Ej: Error al validar examen médico en Contrato CT-2026-01"
                      required
                      value={asunto}
                      onChange={(e) => setAsunto(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-lg text-xs text-slate-800 focus:outline-none focus:border-cyan-500"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-xs font-bold text-slate-700" htmlFor="soporte-mensaje">
                      Detalle de la consulta o incidencia
                    </label>
                    <textarea
                      id="soporte-mensaje"
                      rows={4}
                      placeholder="Describe el flujo, contrato, RUT/patente y mensaje de error..."
                      required
                      value={mensaje}
                      onChange={(e) => setMensaje(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-lg text-xs text-slate-800 focus:outline-none focus:border-cyan-500"
                    />
                  </div>
                  <div className="flex justify-end gap-3 pt-2">
                    <button
                      type="button"
                      onClick={onClose}
                      className="px-4 py-2 border border-slate-200 rounded-lg text-xs font-bold text-slate-600 hover:bg-slate-100 transition-colors cursor-pointer"
                    >
                      Cancelar
                    </button>
                    <button
                      type="submit"
                      disabled={enviando}
                      className="px-5 py-2 bg-[#0F172A] hover:bg-slate-800 text-white rounded-lg text-xs font-bold transition-colors shadow-sm disabled:opacity-50 cursor-pointer"
                    >
                      {enviando ? "Enviando..." : "Enviar consulta"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="bg-slate-50 border-t border-slate-200 px-6 py-3 flex items-center justify-between text-xs text-slate-500">
          <span>ACREDITTIA · Manual de Usuario</span>
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-1.5 bg-white border border-slate-200 hover:bg-slate-100 rounded-lg text-slate-700 font-bold transition-colors cursor-pointer"
          >
            Cerrar
          </button>
        </div>
      </div>
    </div>
  );
}
