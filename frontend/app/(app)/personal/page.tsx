"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import * as Api from "@/lib/platform/cliente";
import type { Faena, Integracion, Sujeto } from "@/lib/platform/tipos";
import { AgregarSujetosModal } from "@/components/platform/AgregarSujetosModal";
import { Modal } from "@/components/shared/ui";
import { normalizarRut, validarRut } from "@/lib/platform/rut";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

type EstadoPersonalFiltro = "" | "ok" | "por_vencer" | "venc" | "proc" | "sin_faena";

interface PersonalAgrupado {
  key: string;
  primary: Sujeto;
  faenas: string[];
  estadoClave: Exclude<EstadoPersonalFiltro, "">;
  chipCls: string;
  chipLabel: string;
  proximoVenc: { titulo: string; vence: string; dias: number } | null;
  certificaciones: string[];
}

const AVATAR_COLORS = [
  "#3D62F5",
  "#0284C7",
  "#059669",
  "#D97706",
  "#7C3AED",
  "#0D9488",
  "#475569",
];

function colorAvatar(nombre: string): string {
  let sum = 0;
  for (let i = 0; i < nombre.length; i++) sum += nombre.charCodeAt(i);
  return AVATAR_COLORS[sum % AVATAR_COLORS.length];
}

function iniciales(nombre: string): string {
  const parts = (nombre || "?").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
}

function formatoFechaCL(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-");
  if (!y || !m || !d) return iso;
  return `${d}-${m}-${y}`;
}

function escaparCsv(v: string | number | null | undefined): string {
  const s = String(v ?? "");
  if (/[",\n\r;]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

export default function PersonasPage() {
  const [loading, setLoading] = useState(true);
  const [personalList, setPersonalList] = useState<Sujeto[]>([]);
  const [faenasCatalogo, setFaenasCatalogo] = useState<Faena[]>([]);
  const [search, setSearch] = useState("");
  const [filtroEstado, setFiltroEstado] = useState<EstadoPersonalFiltro>("");
  const [filtroFaena, setFiltroFaena] = useState("");
  const [filtroCargo, setFiltroCargo] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  // Modales
  const [showAgregarModal, setShowAgregarModal] = useState(false);
  const [showBukModal, setShowBukModal] = useState(false);
  const [bukLoading, setBukLoading] = useState(false);
  const [bukSyncing, setBukSyncing] = useState(false);
  const [bukIntegracion, setBukIntegracion] = useState<Integracion | null>(null);
  const [bukMensaje, setBukMensaje] = useState<string | null>(null);

  // Modal Editar Trabajador
  const [showModal, setShowModal] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [nombre, setNombre] = useState("");
  const [rut, setRut] = useState("");
  const [cargo, setCargo] = useState("");
  const [estado, setEstado] = useState("proc");
  const [errorRut, setErrorRut] = useState<string | null>(null);
  const [errorForm, setErrorForm] = useState<string | null>(null);

  async function fetchPersonal() {
    setLoading(true);
    try {
      const [resPer, resFaenas] = await Promise.all([
        Api.personal.listar({ page_size: 100 }),
        Api.faenas.listar({ page_size: 100 }).catch(() => ({ items: [] as Faena[] })),
      ]);
      setPersonalList(resPer.items || []);
      setFaenasCatalogo(resFaenas.items || []);
    } catch (err) {
      console.error("Error al cargar personal:", err);
      toast.error(Api.mensajeError(err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchPersonal();
  }, []);

  useEffect(() => {
    const est = new URLSearchParams(window.location.search).get("estado");
    if (!est) return;
    if (est === "ok" || est === "venc" || est === "por_vencer" || est === "proc" || est === "sin_faena") {
      setFiltroEstado(est);
    } else if (est === "porvenc") {
      setFiltroEstado("por_vencer");
    } else if (est === "pendiente" || est === "falta") {
      setFiltroEstado("proc");
    }
  }, []);

  // Agrupación consolidada por RUT (igual que prototipo L7748)
  const personalAgrupado = useMemo<PersonalAgrupado[]>(() => {
    const mapa = new Map<string, Sujeto[]>();
    personalList.forEach((p) => {
      const k = (p.rut || "").trim() || p.id;
      const arr = mapa.get(k) || [];
      arr.push(p);
      mapa.set(k, arr);
    });

    return Array.from(mapa.entries()).map(([key, recs]) => {
      const primary = recs.find((r) => r.contrato && r.estado !== "baja") || recs[0];
      const faenasSet = new Set<string>();
      let tieneContrato = false;
      let vencidos = 0;
      let porVencer = 0;
      const certsSet = new Set<string>();
      let proxMin: { titulo: string; vence: string; dias: number } | null = null;

      recs.forEach((r) => {
        if (r.contrato) {
          tieneContrato = true;
          if (r.contrato.faena) faenasSet.add(r.contrato.faena);
        }
        if (r.estado === "venc" || (r.stats?.vencidos ?? 0) > 0) vencidos += 1;
        if ((r.stats?.por_vencer ?? 0) > 0) porVencer += 1;
        (r.certificaciones_principales || []).forEach((c) => certsSet.add(c));
        if (r.proximo_vencimiento) {
          if (!proxMin || r.proximo_vencimiento.dias < proxMin.dias) {
            proxMin = r.proximo_vencimiento;
          }
        }
      });

      let estadoClave: Exclude<EstadoPersonalFiltro, "">;
      let chipCls: string;
      let chipLabel: string;

      if (!tieneContrato) {
        estadoClave = "sin_faena";
        chipCls = "inactivo";
        chipLabel = "Sin faena";
      } else if (vencidos > 0) {
        estadoClave = "venc";
        chipCls = "vencido";
        chipLabel = "Vencido";
      } else if (porVencer > 0) {
        estadoClave = "por_vencer";
        chipCls = "por-vencer";
        chipLabel = "Por vencer";
      } else if (recs.some((r) => r.estado === "ok")) {
        estadoClave = "ok";
        chipCls = "activo";
        chipLabel = "Acreditado";
      } else {
        estadoClave = "proc";
        chipCls = "inactivo";
        chipLabel = primary.estado === "baja" ? "Inactivo" : "En proceso";
      }

      return {
        key,
        primary,
        faenas: Array.from(faenasSet),
        estadoClave,
        chipCls,
        chipLabel,
        proximoVenc: proxMin,
        certificaciones: Array.from(certsSet).slice(0, 3),
      };
    });
  }, [personalList]);

  // 5 KPIs (.dkpis5)
  const kpis = useMemo(() => {
    const total = personalAgrupado.length;
    const acreditados = personalAgrupado.filter((p) => p.estadoClave === "ok").length;
    const porVencer = personalAgrupado.filter((p) => p.estadoClave === "por_vencer").length;
    const vencidos = personalAgrupado.filter((p) => p.estadoClave === "venc").length;
    const sinFaena = personalAgrupado.filter((p) => p.estadoClave === "sin_faena").length;
    const pct = (n: number) => (total > 0 ? Math.round((n / total) * 100) : 0);
    return { total, acreditados, porVencer, vencidos, sinFaena, pct };
  }, [personalAgrupado]);

  // Opciones dinámicas de filtros
  const faenasOpciones = useMemo(() => {
    const s = new Set<string>();
    personalAgrupado.forEach((p) => p.faenas.forEach((f) => s.add(f)));
    faenasCatalogo.forEach((f) => {
      if (f.nombre) s.add(f.nombre);
    });
    return Array.from(s).sort((a, b) => a.localeCompare(b, "es"));
  }, [personalAgrupado, faenasCatalogo]);

  const cargosOpciones = useMemo(() => {
    const s = new Set<string>();
    personalAgrupado.forEach((p) => {
      if (p.primary.cargo) s.add(p.primary.cargo);
    });
    return Array.from(s).sort((a, b) => a.localeCompare(b, "es"));
  }, [personalAgrupado]);

  // Filtrado
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return personalAgrupado.filter((item) => {
      if (filtroEstado && item.estadoClave !== filtroEstado) return false;
      if (filtroFaena) {
        if (filtroFaena === "__sin_faena__") {
          if (item.faenas.length > 0) return false;
        } else if (!item.faenas.includes(filtroFaena)) {
          return false;
        }
      }
      if (filtroCargo && (item.primary.cargo || "") !== filtroCargo) return false;
      if (!q) return true;
      const p = item.primary;
      return (
        (p.nombre || "").toLowerCase().includes(q) ||
        (p.rut || "").toLowerCase().includes(q) ||
        (p.cargo || "").toLowerCase().includes(q) ||
        item.faenas.some((f) => f.toLowerCase().includes(q))
      );
    });
  }, [personalAgrupado, search, filtroEstado, filtroFaena, filtroCargo]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const paginados = useMemo(() => {
    const inicio = (safePage - 1) * pageSize;
    return filtered.slice(inicio, inicio + pageSize);
  }, [filtered, safePage, pageSize]);

  // Abrir modal Sincronizar con BUK
  const abrirBukModal = async () => {
    setShowBukModal(true);
    setBukMensaje(null);
    setBukLoading(true);
    try {
      const res = await Api.integraciones.listar({ tipo: "buk", page_size: 10 });
      const activa = (res.items || []).find((i) => i.estado === "activa") || res.items?.[0] || null;
      setBukIntegracion(activa);
    } catch {
      setBukIntegracion(null);
    } finally {
      setBukLoading(false);
    }
  };

  const ejecutarSyncBuk = async () => {
    if (!bukIntegracion) return;
    setBukSyncing(true);
    setBukMensaje(null);
    try {
      await Api.integraciones.sincronizar(bukIntegracion.id);
      setBukMensaje("Sincronización de nómina BUK encolada correctamente. Actualizando listado...");
      toast.success("Sincronización con BUK iniciada");
      await fetchPersonal();
    } catch (err) {
      const msg = Api.mensajeError(err);
      setBukMensaje(msg);
      toast.error(msg);
    } finally {
      setBukSyncing(false);
    }
  };

  const handleOpenEditar = (p: Sujeto) => {
    setIsEditing(true);
    setEditingId(p.id);
    setNombre(p.nombre || "");
    setRut(p.rut || "");
    setCargo(p.cargo || "");
    setEstado(p.estado || "proc");
    setErrorRut(null);
    setErrorForm(null);
    setShowModal(true);
  };

  const handleGuardar = async () => {
    setErrorRut(null);
    setErrorForm(null);
    if (!nombre || !rut) {
      setErrorForm("Nombre y RUT son requeridos");
      return;
    }
    if (!validarRut(rut)) {
      setErrorRut("RUT inválido. Puede escribir «19.112.466-9», «19112466-9» o «191124669»");
      return;
    }
    const rutNorm = normalizarRut(rut) || rut.trim();

    setSaving(true);
    try {
      if (isEditing && editingId) {
        await Api.personal.editar(editingId, {
          nombre,
          cargo: cargo || null,
          estado,
        });
      } else {
        await Api.personal.crear({
          contrato_id: null,
          nombre,
          rut: rutNorm,
          cargo: cargo || null,
          estado,
        });
      }
      setShowModal(false);
      fetchPersonal();
      toast.success(isEditing ? "Trabajador actualizado" : "Trabajador creado exitosamente");
    } catch (error: any) {
      if (error.code === "RUT_DUPLICADO" || error.code === "RUT_INVALIDO") {
        setErrorRut(
          error.code === "RUT_DUPLICADO"
            ? "Ese RUT ya está registrado en la empresa"
            : error.message || "RUT inválido"
        );
      } else {
        setErrorForm(error.message || "Ocurrió un error al guardar");
      }
    } finally {
      setSaving(false);
    }
  };

  const handleEliminar = async (p: Sujeto) => {
    if (!confirm(`¿Estás seguro de que deseas eliminar a ${p.nombre}?`)) return;
    try {
      await Api.personal.eliminar(p.id);
      toast.success("Trabajador eliminado exitosamente");
      fetchPersonal();
    } catch (err) {
      toast.error(Api.mensajeError(err));
    }
  };

  const exportarCsv = () => {
    const cabeceras = [
      "Trabajador",
      "RUT",
      "Cargo",
      "Faenas asignadas",
      "Estado",
      "Próximo vencimiento",
      "Certificaciones",
    ];
    const filas = filtered.map((item) => {
      const p = item.primary;
      return [
        p.nombre,
        p.rut || "",
        p.cargo || "",
        item.faenas.join(" | ") || "Sin faena",
        item.chipLabel,
        item.proximoVenc ? `${item.proximoVenc.vence} (${item.proximoVenc.titulo})` : "—",
        item.certificaciones.join(" | ") || "—",
      ];
    });
    const csv = "\uFEFF" + [cabeceras, ...filas].map((r) => r.map(escaparCsv).join(",")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `personal_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast.success(`Exportados ${filtered.length} trabajadores a CSV`);
  };

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* Header (.view-head) */}
      <div className="view-head">
        <div>
          <h2>Personal</h2>
          <p>Gestiona y supervisa a todo el personal acreditado de tu empresa en sus diferentes faenas.</p>
        </div>
        <div className="view-head-actions">
          <button type="button" onClick={abrirBukModal} className="btn-outline">
            <span
              className="font-extrabold rounded px-1.5 py-0.5 text-[11px] leading-none"
              style={{ background: "#1B2B4B", color: "#38E0B5" }}
            >
              buk
            </span>
            Sincronizar con BUK
          </button>
          <button type="button" onClick={exportarCsv} className="btn-outline">
            <PlatformIcon name="download" className="w-3.5 h-3.5" />
            Exportar
          </button>
          <button
            type="button"
            onClick={() => setShowAgregarModal(true)}
            className="btn-primary"
          >
            <PlatformIcon name="plus" className="w-3.5 h-3.5" />
            Agregar personal
          </button>
        </div>
      </div>

      {/* Dashboard 5 KPIs (.dkpis5) */}
      <div className="dkpis5">
        <div className="dkpi5">
          <div className="ic5 text-blue-600">
            <PlatformIcon name="users" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Total personal</div>
            <div className="kn">{loading ? "..." : kpis.total}</div>
            <div className="ks">en tu empresa</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="checkCircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Acreditados</div>
            <div className="kn">{loading ? "..." : kpis.acreditados}</div>
            <div className="ks ok">{kpis.pct(kpis.acreditados)}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-amber-600" style={{ background: "rgba(245,158,11,.15)" }}>
            <PlatformIcon name="hourglass" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Por vencer (próx. 30 días)</div>
            <div className="kn">{loading ? "..." : kpis.porVencer}</div>
            <div className="ks warn">{kpis.pct(kpis.porVencer)}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-red-600" style={{ background: "rgba(239,68,68,.15)" }}>
            <PlatformIcon name="xcircle" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Con doc. vencidos</div>
            <div className="kn">{loading ? "..." : kpis.vencidos}</div>
            <div className="ks bad">{kpis.pct(kpis.vencidos)}% del total</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-slate-500" style={{ background: "rgba(148,163,184,.15)" }}>
            <PlatformIcon name="clipboard" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Sin faena</div>
            <div className="kn">{loading ? "..." : kpis.sinFaena}</div>
            <div className="ks">{kpis.pct(kpis.sinFaena)}% del total</div>
          </div>
        </div>
      </div>

      {/* Filtros (.view-filters) */}
      <div className="view-filters">
        <input
          type="text"
          placeholder="Buscar por nombre, RUT o cargo..."
          aria-label="Buscar trabajadores"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
          className="view-search"
        />

        <select
          value={filtroEstado}
          onChange={(e) => {
            setFiltroEstado(e.target.value as EstadoPersonalFiltro);
            setPage(1);
          }}
          aria-label="Filtrar por estado"
          className="view-select"
        >
          <option value="">Estado: Todos</option>
          <option value="ok">Acreditado</option>
          <option value="por_vencer">Por vencer</option>
          <option value="venc">Con doc. vencidos</option>
          <option value="proc">En proceso</option>
          <option value="sin_faena">Sin faena</option>
        </select>

        <select
          value={filtroFaena}
          onChange={(e) => {
            setFiltroFaena(e.target.value);
            setPage(1);
          }}
          aria-label="Filtrar por faena"
          className="view-select"
        >
          <option value="">Faena: Todas</option>
          <option value="__sin_faena__">Sin faena asignada</option>
          {faenasOpciones.map((f) => (
            <option key={f} value={f}>
              {f}
            </option>
          ))}
        </select>

        <select
          value={filtroCargo}
          onChange={(e) => {
            setFiltroCargo(e.target.value);
            setPage(1);
          }}
          aria-label="Filtrar por cargo"
          className="view-select"
        >
          <option value="">Cargo: Todos</option>
          {cargosOpciones.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>

        {(search || filtroEstado || filtroFaena || filtroCargo) && (
          <button
            type="button"
            onClick={() => {
              setSearch("");
              setFiltroEstado("");
              setFiltroFaena("");
              setFiltroCargo("");
              setPage(1);
            }}
            className="text-xs font-semibold text-blue-600 hover:text-blue-800 px-2 py-1"
          >
            Limpiar filtros
          </button>
        )}
      </div>

      {/* Tabla (.vtable-wrap / .vtable) */}
      <div className="vtable-wrap">
        <div className="overflow-x-auto">
          <table className="vtable">
            <thead>
              <tr>
                <th>Trabajador</th>
                <th>RUT</th>
                <th>Cargo</th>
                <th>Faenas asignadas</th>
                <th>Estado</th>
                <th>Próximo vencimiento</th>
                <th>Certificaciones</th>
                <th className="text-right">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={8} className="p-10 text-center text-slate-400">
                    Cargando registros de personal...
                  </td>
                </tr>
              ) : paginados.length === 0 ? (
                <tr>
                  <td colSpan={8} className="p-10 text-center text-slate-400">
                    {personalList.length === 0
                      ? "No se encontraron trabajadores registrados. Haz clic en «+ Agregar personal» para comenzar."
                      : "Ningún trabajador coincide con los filtros seleccionados."}
                  </td>
                </tr>
              ) : (
                paginados.map((item) => {
                  const p = item.primary;
                  const pv = item.proximoVenc;
                  return (
                    <tr key={item.key}>
                      <td>
                        <div className="flex items-center gap-2.5">
                          <div
                            className="p-row-av"
                            style={{ background: colorAvatar(p.nombre || "") }}
                          >
                            {iniciales(p.nombre || "")}
                          </div>
                          <div>
                            <Link href={`/personal/${p.id}`} className="ct-link">
                              {p.nombre}
                            </Link>
                          </div>
                        </div>
                      </td>
                      <td className="text-slate-600 font-mono text-xs whitespace-nowrap">
                        {p.rut || "Sin RUT"}
                      </td>
                      <td className="text-slate-700">{p.cargo || "Sin cargo"}</td>
                      <td>
                        {item.faenas.length > 0 ? (
                          <div>
                            <div className="font-semibold text-xs text-slate-700">
                              {item.faenas.length} {item.faenas.length === 1 ? "faena" : "faenas"}
                            </div>
                            <div
                              className="sub max-w-[160px] truncate"
                              title={item.faenas.join(", ")}
                            >
                              {item.faenas.join(", ")}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400 text-xs">Sin faena</span>
                        )}
                      </td>
                      <td>
                        <span className={`chip ${item.chipCls}`}>{item.chipLabel}</span>
                      </td>
                      <td className="whitespace-nowrap">
                        {pv ? (
                          <div>
                            <div
                              className={`text-xs font-semibold ${
                                pv.dias < 0
                                  ? "text-red-600"
                                  : pv.dias <= 30
                                  ? "text-amber-600"
                                  : "text-slate-700"
                              }`}
                            >
                              {formatoFechaCL(pv.vence)}
                            </div>
                            <div className="sub">
                              {pv.dias < 0
                                ? `hace ${Math.abs(pv.dias)} días`
                                : `en ${pv.dias} días`}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td>
                        {item.certificaciones.length > 0 ? (
                          <div className="flex flex-wrap gap-1 max-w-[190px]">
                            {item.certificaciones.slice(0, 2).map((c) => (
                              <span key={c} className="cert-tag" title={c}>
                                {c.length > 16 ? `${c.slice(0, 16)}…` : c}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-slate-400 text-xs">—</span>
                        )}
                      </td>
                      <td className="text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <Link
                            href={`/personal/${p.id}`}
                            className="act-ico"
                            title="Ver ficha del trabajador"
                            aria-label={`Ver ficha de ${p.nombre}`}
                          >
                            <PlatformIcon name="eye" className="w-4 h-4" />
                          </Link>
                          <button
                            type="button"
                            onClick={() => handleOpenEditar(p)}
                            className="act-ico"
                            title="Editar"
                            aria-label={`Editar ${p.nombre}`}
                          >
                            <PlatformIcon name="pencil" className="w-4 h-4" />
                          </button>
                          <button
                            type="button"
                            onClick={() => handleEliminar(p)}
                            className="act-ico hover:!text-red-600 hover:!bg-red-50"
                            title="Eliminar"
                            aria-label={`Eliminar ${p.nombre}`}
                          >
                            <PlatformIcon name="trash" className="w-4 h-4" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Footer de tabla (.tfoot) */}
        <div className="tfoot flex-wrap gap-3">
          <span>
            {filtered.length === 0
              ? "Mostrando 0 trabajadores"
              : `Mostrando ${(safePage - 1) * pageSize + 1} a ${Math.min(
                  safePage * pageSize,
                  filtered.length
                )} de ${filtered.length} trabajadores`}
          </span>
          <div className="flex items-center gap-2">
            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
              aria-label="Trabajadores por página"
              className="px-2 py-1 text-xs border border-slate-200 rounded-md bg-white text-slate-700"
            >
              <option value={10}>10 por página</option>
              <option value={20}>20 por página</option>
              <option value={50}>50 por página</option>
            </select>
            {totalPages > 1 && (
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={safePage <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 text-xs border border-slate-200 rounded-md bg-white disabled:opacity-40"
                >
                  Anterior
                </button>
                <span className="px-2 text-xs font-semibold text-slate-700">
                  {safePage} / {totalPages}
                </span>
                <button
                  type="button"
                  disabled={safePage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="px-2.5 py-1 text-xs border border-slate-200 rounded-md bg-white disabled:opacity-40"
                >
                  Siguiente
                </button>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Modal Sincronizar con BUK */}
      <Modal
        abierto={showBukModal}
        titulo="Sincronizar nómina con BUK"
        onCerrar={() => setShowBukModal(false)}
        ancho="max-w-lg"
      >
        <div className="space-y-4 text-xs">
          <div className="flex items-center gap-3">
            <div
              className="w-10 h-10 rounded-xl font-extrabold text-sm flex items-center justify-center shrink-0"
              style={{ background: "#1B2B4B", color: "#38E0B5" }}
            >
              buk
            </div>
            <div>
              <div className="font-bold text-slate-800 text-sm">Conector BUK RR.HH.</div>
              <div className="text-slate-500">
                Sincroniza altas, bajas, cargos y datos laborales del personal directamente desde tu cuenta BUK.
              </div>
            </div>
          </div>

          {bukLoading ? (
            <div className="p-6 text-center text-slate-400">Verificando estado de conexión BUK...</div>
          ) : bukIntegracion && bukIntegracion.estado === "activa" ? (
            <div className="p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 space-y-1">
              <div className="font-bold flex items-center gap-1.5">
                <PlatformIcon name="checkCircle" className="w-4 h-4 text-emerald-600" />
                Integración BUK activa
              </div>
              <p className="text-emerald-800">
                Puedes ejecutar una sincronización ahora para importar los trabajadores nuevos y actualizar cargos en Acredittia.
              </p>
            </div>
          ) : (
            <div className="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 space-y-1.5">
              <div className="font-bold flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-4 h-4 text-amber-600" />
                Credenciales BUK no configuradas (modo manual habilitado)
              </div>
              <p className="text-amber-800 leading-relaxed">
                Aún no hay una conexión activa de BUK en tu empresa. Puedes configurar tu API Key desde{" "}
                <Link href="/integraciones" className="font-bold underline" onClick={() => setShowBukModal(false)}>
                  Integraciones
                </Link>{" "}
                o cargar la nómina manualmente/vía Excel con <strong>+ Agregar personal</strong>.
              </p>
            </div>
          )}

          {bukMensaje && (
            <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 text-slate-700 font-medium">
              {bukMensaje}
            </div>
          )}

          <div className="pt-3 border-t border-slate-100 flex items-center justify-end gap-2">
            <button type="button" onClick={() => setShowBukModal(false)} className="btn-outline">
              Cerrar
            </button>
            {bukIntegracion && bukIntegracion.estado === "activa" ? (
              <button
                type="button"
                disabled={bukSyncing}
                onClick={ejecutarSyncBuk}
                className="btn-primary disabled:opacity-50"
              >
                <PlatformIcon name="refresh" className="w-3.5 h-3.5" />
                {bukSyncing ? "Sincronizando..." : "Sincronizar ahora"}
              </button>
            ) : (
              <Link
                href="/integraciones"
                onClick={() => setShowBukModal(false)}
                className="btn-primary"
              >
                <PlatformIcon name="plug" className="w-3.5 h-3.5" />
                Configurar en Integraciones
              </Link>
            )}
          </div>
        </div>
      </Modal>

      {/* Modal Editar Trabajador */}
      {showModal && (
        <div className="fixed inset-0 bg-slate-900/50 flex items-center justify-center z-50 p-4">
          <div className="bg-white rounded-xl shadow-xl max-w-md w-full p-6 border border-slate-200">
            <h2 className="text-lg font-bold text-slate-800 mb-4">
              {isEditing ? "Editar Trabajador" : "Agregar Trabajador"}
            </h2>

            <div className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  Nombre Completo
                </label>
                <input
                  type="text"
                  value={nombre}
                  onChange={(e) => setNombre(e.target.value)}
                  placeholder="Ej: Juan Pérez"
                  className="w-full p-2.5 text-xs bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div>
                <label htmlFor="rut_root" className="block text-xs font-semibold text-slate-700 mb-1">
                  RUT *
                </label>
                <input
                  id="rut_root"
                  type="text"
                  aria-invalid={!!errorRut || undefined}
                  aria-describedby={errorRut ? "rut_root_error" : undefined}
                  value={rut}
                  onChange={(e) => {
                    setErrorRut(null);
                    setRut(e.target.value);
                  }}
                  disabled={isEditing}
                  placeholder="Ej. 19.112.466-9, 19112466-9 o 191124669"
                  className={`w-full p-2.5 text-xs bg-white border rounded-lg focus:outline-none focus:ring-2 ${
                    errorRut ? "border-red-400 ring-1 ring-red-200" : "border-slate-300"
                  } focus:ring-blue-500 disabled:bg-slate-50 disabled:text-slate-400`}
                />
                {errorRut && (
                  <p
                    id="rut_root_error"
                    role="alert"
                    className="mt-1 text-[0.7rem] font-semibold text-red-600 flex items-center gap-1"
                  >
                    <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" /> {errorRut}
                  </p>
                )}
                {errorForm && (
                  <p role="alert" className="mt-1 text-[0.7rem] font-semibold text-red-600 flex items-center gap-1">
                    <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" /> {errorForm}
                  </p>
                )}
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">
                  Cargo (Opcional)
                </label>
                <input
                  type="text"
                  value={cargo}
                  onChange={(e) => setCargo(e.target.value)}
                  placeholder="Ej: Conductor, Operador, etc."
                  className="w-full p-2.5 text-xs bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Estado</label>
                <select
                  value={estado}
                  onChange={(e) => setEstado(e.target.value)}
                  className="w-full p-2.5 text-xs bg-white border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="proc">En proceso / Pendiente</option>
                  <option value="ok">Activo (Acreditado)</option>
                  <option value="baja">Inactivo</option>
                </select>
              </div>
            </div>

            <div className="mt-6 flex justify-end gap-3 pt-4 border-t border-slate-100">
              <button
                type="button"
                onClick={() => setShowModal(false)}
                className="btn-outline"
              >
                Cancelar
              </button>
              <button
                type="button"
                onClick={handleGuardar}
                disabled={saving}
                className="btn-primary disabled:opacity-50"
              >
                {saving ? "Guardando..." : "Guardar"}
              </button>
            </div>
          </div>
        </div>
      )}

      <AgregarSujetosModal
        cat="personal"
        abierto={showAgregarModal}
        onCerrar={() => setShowAgregarModal(false)}
        onGuardado={fetchPersonal}
      />
    </div>
  );
}
