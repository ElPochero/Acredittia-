"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import * as Api from "@/lib/platform/cliente";
import type { Integracion, SyncLog, TipoIntegracion, WebhookEstado } from "@/lib/platform/tipos";
import { PlatformIcon, type PlatformIconName } from "@/components/shared/PlatformIcons";

type CatalogoConector = {
  tipo: Exclude<TipoIntegracion, "buk">;
  nombre: string;
  desc: string;
  sigla: string;
  bg: string;
  fg: string;
  icono?: PlatformIconName;
  endpointEjemplo: string;
  disponible: boolean;
};

const CATALOGO_ECOSISTEMA: CatalogoConector[] = [
  {
    tipo: "talana",
    nombre: "Talana RR.HH.",
    desc: "Sincroniza colaboradores activos, RUT y nóminas laborales directamente desde la API REST de Talana.",
    sigla: "TL",
    bg: "#CCFBF1",
    fg: "#0F766E",
    endpointEjemplo: "https://talana.com/es/api",
    disponible: true,
  },
  {
    tipo: "whatsapp",
    nombre: "WhatsApp Business API",
    desc: "Envío automático de notificaciones y alertas vía WhatsApp a los contactos de tu empresa.",
    sigla: "WA",
    bg: "#DCFCE7",
    fg: "#15803D",
    icono: "msg",
    endpointEjemplo: "https://graph.facebook.com/v23.0",
    disponible: true,
  },
  {
    tipo: "siga",
    nombre: "SIGA",
    desc: "Sincroniza requisitos y estados de acreditación con la plataforma SIGA (Codelco / Antofagasta Minerals).",
    sigla: "SG",
    bg: "#DCFCE7",
    fg: "#166534",
    endpointEjemplo: "https://siga.mandante.cl/api/v1",
    disponible: true,
  },
  {
    tipo: "workmate",
    nombre: "WorkMate",
    desc: "Conexión directa con WorkMate para sincronización de personal y documentación de gran minería.",
    sigla: "WM",
    bg: "#DBEAFE",
    fg: "#1E40AF",
    endpointEjemplo: "https://api.workmate.cl/v1",
    disponible: true,
  },
  {
    tipo: "metacontratas",
    nombre: "MetaContratas",
    desc: "Sincroniza trabajadores, equipos y documentos con la plataforma MetaContratas (BHP / Collahuasi).",
    sigla: "MC",
    bg: "#F3E8FF",
    fg: "#6B21A8",
    endpointEjemplo: "https://api.metacontratas.com/v1",
    disponible: true,
  },
  {
    tipo: "webcontrol",
    nombre: "Webcontrol",
    desc: "Conector para la plataforma Webcontrol — acreditación en faenas mineras, energía y construcción.",
    sigla: "WC",
    bg: "#FFEDD5",
    fg: "#9A3412",
    endpointEjemplo: "https://api.webcontrolcorp.com/v1",
    disponible: true,
  },
  {
    tipo: "gdrive",
    nombre: "Google Drive",
    desc: "Almacenamiento y respaldo automático de expedientes acreditados en carpetas corporativas.",
    sigla: "GD",
    bg: "#FCE7F3",
    fg: "#9D174D",
    icono: "folder",
    endpointEjemplo: "https://www.googleapis.com/drive/v3",
    disponible: true,
  },
];

const TIPOS_OPERATIVOS = new Set<string>([
  "buk",
  "talana",
  "whatsapp",
  "gdrive",
  "siga",
  "workmate",
  "metacontratas",
  "webcontrol",
]);

const FRECUENCIA_OPCIONES = [
  { value: "manual", label: "Manual" },
  { value: "diaria", label: "Diaria" },
  { value: "cada_6h", label: "Cada 6 horas" },
  { value: "tiempo_real", label: "Tiempo real" },
] as const;

const FRECUENCIA_LBL: Record<string, string> = {
  manual: "Manual",
  diaria: "Diaria",
  cada_6h: "Cada 6 horas",
  tiempo_real: "Tiempo real",
  daily: "Diaria",
  hourly: "Cada hora",
};

const BUK_SUBDOMINIO_RE = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
const BUK_ENDPOINT_RE = /^https:\/\/([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.buk\.cl(?:\/api\/v1\/chile\/?|\/?)$/i;
const WA_ID_RE = /^[0-9]{5,25}$/;
const WA_TEMPLATE_RE = /^[a-z0-9_]{1,512}$/;
const WA_LANG_RE = /^[a-z]{2}(?:_[A-Z]{2})?$/;
const E164_RE = /^\+[1-9][0-9]{7,14}$/;
const ASCII_TOKEN_RE = /^[\x21-\x7e]+$/;

function extraerSubdominioBuk(cfg?: Record<string, unknown> | null): string {
  if (!cfg) return "";
  if (typeof cfg.subdominio === "string" && cfg.subdominio.trim()) {
    return cfg.subdominio.trim().toLowerCase();
  }
  if (typeof cfg.endpoint === "string") {
    const m = BUK_ENDPOINT_RE.exec(cfg.endpoint.trim());
    if (m?.[1]) return m[1].toLowerCase();
  }
  return "";
}

const WA_PARAMS_OPCIONES = [
  { value: "empresa", label: "Empresa" },
  { value: "evento", label: "Evento" },
  { value: "resumen", label: "Resumen" },
] as const;

const WA_PARAMS_DEFAULT: string[] = ["empresa", "evento", "resumen"];

function normalizarFrecuencia(f?: string | null): string {
  if (!f) return "diaria";
  if (f === "daily") return "diaria";
  if (f === "hourly") return "cada_6h";
  return FRECUENCIA_OPCIONES.some((o) => o.value === f) ? f : "diaria";
}

function formatoFechaHora(iso?: string | null): string {
  if (!iso) return "Sin sincronizaciones";
  return new Date(iso).toLocaleString("es-CL", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function IntegracionesPage() {
  const [loading, setLoading] = useState(true);
  const [integracionesList, setIntegracionesList] = useState<Integracion[]>([]);
  const [kpis, setKpis] = useState<{
    activas?: number;
    con_error?: number;
    desconectadas?: number;
    syncs_exitosas?: number;
    registros_procesados?: number;
    ultima_sincronizacion?: string | null;
  }>({});
  const [tiposDisponibles, setTiposDisponibles] = useState<{ tipo: string; nombre: string }[]>([]);
  const [logsRecientes, setLogsRecientes] = useState<SyncLog[]>([]);
  const [webhooks, setWebhooks] = useState<WebhookEstado[]>([]);

  // Modales
  const [modalConectar, setModalConectar] = useState(false);
  const [editandoInteg, setEditandoInteg] = useState<Integracion | null>(null);
  const [modalLogs, setModalLogs] = useState<Integracion | null>(null);
  const [logsList, setLogsList] = useState<SyncLog[]>([]);
  const [loadingLogs, setLoadingLogs] = useState(false);

  // Formulario Conectar / Editar
  const [formTipo, setFormTipo] = useState("buk");
  const [formUrl, setFormUrl] = useState("");
  const [formSubdominio, setFormSubdominio] = useState("");
  const [formApiKey, setFormApiKey] = useState("");
  const [formFrecuencia, setFormFrecuencia] = useState("diaria");
  // Campos específicos WhatsApp Business Cloud API
  const [formPhoneNumberId, setFormPhoneNumberId] = useState("");
  const [formWabaId, setFormWabaId] = useState("");
  const [formTemplateAlerta, setFormTemplateAlerta] = useState("");
  const [formTemplateLang, setFormTemplateLang] = useState("es_CL");
  const [formTemplateParams, setFormTemplateParams] = useState<string[]>(WA_PARAMS_DEFAULT);
  const [formDestinatarios, setFormDestinatarios] = useState("");
  const [formAccessToken, setFormAccessToken] = useState("");
  // Campos específicos Google Drive API v3 y Portales REST configurables
  const [formFolderId, setFormFolderId] = useState("");
  const [formAuthType, setFormAuthType] = useState("bearer");
  const [formAuthHeader, setFormAuthHeader] = useState("X-API-Key");
  const [formAuthUser, setFormAuthUser] = useState("");
  const [formPushPath, setFormPushPath] = useState("");
  const [formPullPath, setFormPullPath] = useState("");
  const [errorModal, setErrorModal] = useState<string | null>(null);
  const [guardandoConexion, setGuardandoConexion] = useState(false);

  // Estados de acción y feedback
  const [accionEnCurso, setAccionEnCurso] = useState<{
    id: string;
    tipo: "sync" | "estado" | "frecuencia" | "eliminar";
  } | null>(null);
  const [mensaje, setMensaje] = useState<{ tipo: "exito" | "error"; texto: string } | null>(null);

  const cerrarModalConectar = () => {
    setModalConectar(false);
    setEditandoInteg(null);
    setFormApiKey("");
    setFormAccessToken("");
    setFormDestinatarios("");
    setErrorModal(null);
  };

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key !== "Escape") return;
      if (modalConectar) {
        if (!guardandoConexion) {
          cerrarModalConectar();
        }
      } else if (modalLogs) {
        setModalLogs(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [modalConectar, modalLogs, guardandoConexion]);

  const fetchIntegraciones = async () => {
    setLoading(true);
    try {
      const [res, resLogs] = await Promise.all([
        Api.integraciones.listar({ page_size: 50 }),
        Api.integraciones.logsRecientes({ page_size: 8 }).catch(() => ({
          items: [] as SyncLog[],
          webhooks: [] as WebhookEstado[],
        })),
      ]);
      setIntegracionesList(res.items || []);
      setKpis(res.kpis || {});
      setTiposDisponibles(res.tipos_disponibles || []);
      setLogsRecientes(resLogs.items || []);
      setWebhooks(resLogs.webhooks || []);
    } catch (err: unknown) {
      console.error("Error al cargar integraciones:", err);
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchIntegraciones();
  }, []);

  const porTipo = useMemo(() => {
    const mapa = new Map<string, Integracion>();
    integracionesList.forEach((i) => mapa.set(i.tipo, i));
    return mapa;
  }, [integracionesList]);

  const bukInteg = porTipo.get("buk") || null;

  const totalActivas = useMemo(() => {
    if (typeof kpis.activas === "number" && kpis.activas > 0) return kpis.activas;
    return integracionesList.filter((i) => i.estado === "activa").length;
  }, [kpis.activas, integracionesList]);

  const totalConError = useMemo(() => {
    if (typeof kpis.con_error === "number" && kpis.con_error > 0) return kpis.con_error;
    return integracionesList.filter((i) => i.estado === "con_error").length;
  }, [kpis.con_error, integracionesList]);

  const totalSyncsExitosas = useMemo(() => {
    if (kpis.syncs_exitosas !== undefined) return kpis.syncs_exitosas;
    return integracionesList.reduce((acc, i) => acc + (i.syncs_exitosas || 0), 0);
  }, [kpis.syncs_exitosas, integracionesList]);

  const totalRegistrosProcesados = useMemo(() => {
    if (kpis.registros_procesados !== undefined) return kpis.registros_procesados;
    return integracionesList.reduce((acc, i) => acc + (i.registros_sincronizados || 0), 0);
  }, [kpis.registros_procesados, integracionesList]);

  const inicializarCamposPorTipo = (tipo: string) => {
    setFormTipo(tipo);
    setFormSubdominio("");
    setFormUrl(
      tipo === "buk" || tipo === "whatsapp"
        ? ""
        : CATALOGO_ECOSISTEMA.find((c) => c.tipo === tipo)?.endpointEjemplo || ""
    );
    setFormApiKey("");
    setFormAccessToken("");
    setFormFrecuencia("diaria");
    setFormPhoneNumberId("");
    setFormWabaId("");
    setFormTemplateAlerta("");
    setFormTemplateLang("es_CL");
    setFormTemplateParams([...WA_PARAMS_DEFAULT]);
    setFormDestinatarios("");
    setErrorModal(null);
  };

  const abrirModalCrear = (tipoPreseleccionado?: string) => {
    setEditandoInteg(null);
    const defaultTipo =
      tipoPreseleccionado ||
      tiposDisponibles[0]?.tipo ||
      "buk";
    inicializarCamposPorTipo(defaultTipo);
    setModalConectar(true);
  };

  const abrirModalEditar = (integ: Integracion) => {
    setEditandoInteg(integ);
    setFormTipo(integ.tipo);
    setFormFrecuencia(normalizarFrecuencia(integ.frecuencia));
    // Nunca precargar ni mostrar secretos guardados en el formulario.
    setFormApiKey("");
    setFormAccessToken("");
    setErrorModal(null);

    const cfg = integ.config || {};
    if (integ.tipo === "buk") {
      setFormSubdominio(extraerSubdominioBuk(cfg));
      setFormUrl("");
    } else if (integ.tipo === "whatsapp") {
      setFormPhoneNumberId(typeof cfg.phone_number_id === "string" ? cfg.phone_number_id : "");
      setFormWabaId(typeof cfg.waba_id === "string" ? cfg.waba_id : "");
      setFormTemplateAlerta(typeof cfg.template_alerta === "string" ? cfg.template_alerta : "");
      setFormTemplateLang(
        typeof cfg.template_lang === "string" && cfg.template_lang.trim() ? cfg.template_lang : "es_CL"
      );
      const rawParams = Array.isArray(cfg.template_params)
        ? cfg.template_params.filter(
            (p): p is string => typeof p === "string" && WA_PARAMS_OPCIONES.some((o) => o.value === p)
          )
        : [];
      setFormTemplateParams(Array.isArray(cfg.template_params) ? rawParams : [...WA_PARAMS_DEFAULT]);
      const rawDest = Array.isArray(cfg.destinatarios)
        ? cfg.destinatarios.filter((d): d is string => typeof d === "string")
        : [];
      setFormDestinatarios(rawDest.join("\n"));
      setFormUrl("");
    } else if (integ.tipo === "gdrive") {
      setFormFolderId(typeof cfg.folder_id === "string" ? cfg.folder_id : "");
      setFormUrl("");
      setFormSubdominio("");
    } else {
      setFormUrl(typeof cfg.endpoint === "string" ? cfg.endpoint : "");
      setFormAuthType(typeof cfg.auth_type === "string" ? cfg.auth_type : "bearer");
      setFormAuthHeader(typeof cfg.auth_header === "string" ? cfg.auth_header : "X-API-Key");
      setFormPushPath(typeof cfg.push_path === "string" ? cfg.push_path : "");
      setFormPullPath(typeof cfg.pull_path === "string" ? cfg.pull_path : "");
      setFormAuthUser("");
      setFormSubdominio("");
    }
    setModalConectar(true);
  };

  const toggleWaParam = (param: string) => {
    setFormTemplateParams((prev) =>
      prev.includes(param) ? prev.filter((p) => p !== param) : [...prev, param]
    );
  };

  const handleToggleEstado = async (integ: Integracion) => {
    const nuevoEstado = integ.estado === "activa" ? "desconectada" : "activa";
    setAccionEnCurso({ id: integ.id, tipo: "estado" });
    setMensaje(null);
    try {
      await Api.integraciones.editar(integ.id, { estado: nuevoEstado });
      await fetchIntegraciones();
      setMensaje({
        tipo: "exito",
        texto: `Integración ${integ.nombre || integ.tipo} marcada como ${nuevoEstado}.`,
      });
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleCambiarFrecuencia = async (integ: Integracion, frecuencia: string) => {
    setAccionEnCurso({ id: integ.id, tipo: "frecuencia" });
    setMensaje(null);
    try {
      await Api.integraciones.editar(integ.id, { config: { frecuencia } });
      await fetchIntegraciones();
      setMensaje({
        tipo: "exito",
        texto: `Frecuencia de ${integ.nombre || integ.tipo} actualizada a ${FRECUENCIA_LBL[frecuencia] || frecuencia}.`,
      });
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleSincronizar = async (integ: Integracion) => {
    setAccionEnCurso({ id: integ.id, tipo: "sync" });
    setMensaje(null);
    try {
      const res = await Api.integraciones.sincronizar(integ.id);
      setMensaje({
        tipo: "exito",
        texto: `Sincronización de ${integ.nombre || integ.tipo} ejecutada (Job ID: ${res.job_id.slice(0, 8)}...).`,
      });
      await fetchIntegraciones();
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleAbrirLogs = async (integ: Integracion) => {
    setModalLogs(integ);
    setLogsList([]);
    setLoadingLogs(true);
    try {
      const res = await Api.integraciones.logs(integ.id, { page_size: 20 });
      setLogsList(res.items || []);
    } catch (err: unknown) {
      console.error("Error al cargar logs:", err);
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setLoadingLogs(false);
    }
  };

  const handleEliminar = async (integ: Integracion) => {
    if (!confirm(`¿Desconectar y eliminar la integración con ${integ.nombre || integ.tipo}?`)) {
      return;
    }
    setAccionEnCurso({ id: integ.id, tipo: "eliminar" });
    setMensaje(null);
    try {
      const res = await Api.integraciones.eliminar(integ.id);
      await fetchIntegraciones();
      setMensaje({
        tipo: "exito",
        texto: res.secreto_pendiente_de_borrado
          ? `Integración con ${integ.nombre || integ.tipo} desconectada. Aviso: el secreto quedó pendiente de purga manual en la bóveda.`
          : `Integración con ${integ.nombre || integ.tipo} desconectada y eliminada.`,
      });
    } catch (err: unknown) {
      setMensaje({ tipo: "error", texto: Api.mensajeError(err) });
    } finally {
      setAccionEnCurso(null);
    }
  };

  const handleGuardarIntegracion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formTipo) return;
    setErrorModal(null);

    let configPayload: Record<string, unknown> = { frecuencia: formFrecuencia };
    let credencialesPayload: Record<string, unknown> | undefined;

    if (formTipo === "buk") {
      const sub = formSubdominio.trim().toLowerCase();
      if (!sub || !BUK_SUBDOMINIO_RE.test(sub)) {
        setErrorModal(
          "Ingresa un subdominio válido de Buk (solo minúsculas, dígitos y guiones, ej. mi-empresa)."
        );
        return;
      }
      const key = formApiKey.trim();
      if (key && !ASCII_TOKEN_RE.test(key)) {
        setErrorModal("El API Key de Buk solo admite caracteres ASCII imprimibles sin espacios.");
        return;
      }
      configPayload = { subdominio: sub, frecuencia: formFrecuencia };
      if (key) {
        credencialesPayload = { api_key: key };
      }
    } else if (formTipo === "whatsapp") {
      const phoneId = formPhoneNumberId.trim();
      const wabaId = formWabaId.trim();
      const tpl = formTemplateAlerta.trim();
      const lang = formTemplateLang.trim() || "es_CL";
      const token = formAccessToken.trim();

      if (phoneId && !WA_ID_RE.test(phoneId)) {
        setErrorModal("Phone Number ID debe contener entre 5 y 25 dígitos.");
        return;
      }
      if (wabaId && !WA_ID_RE.test(wabaId)) {
        setErrorModal("WABA ID debe contener entre 5 y 25 dígitos.");
        return;
      }
      if (tpl && !WA_TEMPLATE_RE.test(tpl)) {
        setErrorModal("El nombre de plantilla solo admite minúsculas, dígitos y guion bajo (_).");
        return;
      }
      if (!WA_LANG_RE.test(lang)) {
        setErrorModal("El idioma de plantilla debe tener formato ISO (ej. es_CL o es).");
        return;
      }

      const destinatariosRaw = formDestinatarios
        .split(/[\n,;]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const destinatarios: string[] = [];
      for (const tel of destinatariosRaw) {
        if (!E164_RE.test(tel)) {
          setErrorModal(
            `Teléfono inválido (${tel}). Usa formato internacional E.164 (ej. +56912345678).`
          );
          return;
        }
        if (!destinatarios.includes(tel)) {
          destinatarios.push(tel);
        }
      }

      if (token && !ASCII_TOKEN_RE.test(token)) {
        setErrorModal("El Access Token de WhatsApp solo admite caracteres ASCII imprimibles sin espacios.");
        return;
      }

      configPayload = {
        phone_number_id: phoneId || null,
        waba_id: wabaId || null,
        template_alerta: tpl || null,
        template_lang: lang,
        template_params: formTemplateParams,
        destinatarios,
        frecuencia: formFrecuencia,
      };
      if (token) {
        credencialesPayload = { access_token: token };
      }
    } else if (formTipo === "talana") {
      const rawUrl = formUrl.trim() || "https://talana.com/es/api";
      if (!/^https:\/\/([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*talana\.com(?:\/[a-z]{2})?\/api\/?$/i.test(rawUrl)) {
        setErrorModal("El endpoint de Talana debe tener la forma https://talana.com/es/api.");
        return;
      }
      const key = formApiKey.trim();
      if (!editandoInteg && !key) {
        setErrorModal("Ingresa el API Token de Talana para resguardarlo en la bóveda.");
        return;
      }
      if (key && !ASCII_TOKEN_RE.test(key)) {
        setErrorModal("El API Token de Talana solo admite caracteres ASCII imprimibles sin espacios.");
        return;
      }
      configPayload = {
        endpoint: rawUrl.replace(/\/+$/, ""),
        frecuencia: formFrecuencia,
      };
      if (key) {
        credencialesPayload = { api_token: key };
      }
    } else if (formTipo === "gdrive") {
      const fid = formFolderId.trim();
      if (!/^[A-Za-z0-9_-]{5,128}$/.test(fid)) {
        setErrorModal("Ingresa un ID de carpeta válido de Google Drive (el identificador al final de la URL de la carpeta).");
        return;
      }
      const token = formApiKey.trim();
      if (!editandoInteg && !token) {
        setErrorModal("Ingresa el Access Token de Google Drive para resguardarlo en la bóveda.");
        return;
      }
      configPayload = {
        folder_id: fid,
        frecuencia: formFrecuencia,
      };
      if (token) {
        credencialesPayload = { access_token: token };
      }
    } else {
      const rawUrl = formUrl.trim();
      if (!rawUrl) {
        setErrorModal("Ingresa la URL HTTPS del endpoint del portal.");
        return;
      }
      let parsed: URL;
      try {
        parsed = new URL(rawUrl);
      } catch {
        setErrorModal("Ingresa una URL de endpoint válida.");
        return;
      }
      const host = parsed.hostname.toLowerCase();
      if (
        parsed.protocol !== "https:" ||
        host === "localhost" ||
        /^(?:\d{1,3}\.){3}\d{1,3}$/.test(host) ||
        host.includes(":")
      ) {
        setErrorModal("El endpoint debe usar HTTPS con un dominio público válido.");
        return;
      }
      const key = formApiKey.trim();
      if (!editandoInteg && !key) {
        setErrorModal("Ingresa la credencial (API Key / Token / Password) para resguardarla en bóveda.");
        return;
      }
      if (key && !ASCII_TOKEN_RE.test(key)) {
        setErrorModal("La credencial solo admite caracteres ASCII imprimibles sin espacios.");
        return;
      }
      configPayload = {
        endpoint: rawUrl.replace(/\/+$/, ""),
        auth_type: formAuthType,
        ...(formAuthType === "api_key_header" ? { auth_header: formAuthHeader.trim() || "X-API-Key" } : {}),
        ...(formPushPath.trim() ? { push_path: formPushPath.trim() } : {}),
        ...(formPullPath.trim() ? { pull_path: formPullPath.trim() } : {}),
        frecuencia: formFrecuencia,
      };
      if (key) {
        credencialesPayload =
          formAuthType === "basic"
            ? { username: formAuthUser.trim() || "api", password: key }
            : { api_key: key };
      }
    }

    setGuardandoConexion(true);
    setMensaje(null);
    try {
      if (editandoInteg) {
        const cambios: {
          config?: Record<string, unknown>;
          credenciales?: Record<string, unknown>;
        } = { config: configPayload };
        if (credencialesPayload) {
          cambios.credenciales = credencialesPayload;
        }
        await Api.integraciones.editar(editandoInteg.id, cambios);
        setMensaje({
          tipo: "exito",
          texto: credencialesPayload
            ? `Configuración y credenciales de ${editandoInteg.nombre || editandoInteg.tipo} actualizadas en la bóveda criptográfica segura.`
            : `Configuración de ${editandoInteg.nombre || editandoInteg.tipo} actualizada.`,
        });
      } else {
        const creada = await Api.integraciones.crear({
          tipo: formTipo,
          credenciales: credencialesPayload || {},
          config: configPayload,
        });
        setMensaje({
          tipo: "exito",
          texto:
            creada.nota ||
            "Integración registrada. Actívala cuando quieras habilitar la sincronización.",
        });
      }
      cerrarModalConectar();
      await fetchIntegraciones();
    } catch (err: unknown) {
      setErrorModal(Api.mensajeError(err));
    } finally {
      setGuardandoConexion(false);
    }
  };

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-5">
      {/* 1. Cabecera Principal (.view-head) */}
      <div className="view-head">
        <div>
          <h2>Integraciones</h2>
          <p>Conecta ACREDITTIA con BUK RR.HH., portales mandantes mineros y canales corporativos.</p>
        </div>
        <div className="view-head-actions">
          <button
            type="button"
            onClick={() => abrirModalCrear()}
            disabled={tiposDisponibles.length === 0}
            className="btn-primary disabled:opacity-50"
          >
            <PlatformIcon name="plus" className="w-3.5 h-3.5" />
            Nueva integración
          </button>
        </div>
      </div>

      {/* Feedback */}
      {mensaje && (
        <div
          role={mensaje.tipo === "error" ? "alert" : "status"}
          className={`p-3.5 rounded-xl border text-xs font-semibold flex items-center justify-between shadow-xs ${
            mensaje.tipo === "exito"
              ? "bg-emerald-50 border-emerald-300 text-emerald-900"
              : "bg-rose-50 border-rose-300 text-rose-900"
          }`}
        >
          <div className="flex items-center gap-2">
            <PlatformIcon
              name={mensaje.tipo === "exito" ? "checkCircle" : "alert"}
              className={mensaje.tipo === "exito" ? "w-4 h-4 text-emerald-600" : "w-4 h-4 text-rose-600"}
            />
            <span>{mensaje.texto}</span>
          </div>
          <button
            type="button"
            onClick={() => setMensaje(null)}
            aria-label="Cerrar mensaje"
            className="text-slate-400 hover:text-slate-600 ml-4 inline-flex items-center"
          >
            <PlatformIcon name="x" className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* 2. Tarjeta Destacada BUK · Recursos Humanos (importación de trabajadores) */}
      <div
        className="rounded-2xl p-5 flex flex-col gap-4 border shadow-xs transition-colors"
        style={{
          borderColor:
            bukInteg?.estado === "con_error"
              ? "#FECDD3"
              : bukInteg?.estado === "activa"
              ? "#A7F3D0"
              : "#BFDBFE",
          background:
            bukInteg?.estado === "con_error"
              ? "#FFF1F2"
              : bukInteg?.estado === "activa"
              ? "#F0FDF4"
              : "#F5F9FF",
        }}
      >
        <div className="flex flex-wrap items-center gap-5">
          <div
            className="w-14 h-14 rounded-2xl font-extrabold text-lg flex items-center justify-center shrink-0 shadow-xs"
            style={{ background: "#1B2B4B", color: "#38E0B5" }}
          >
            buk
          </div>

          <div className="flex-1 min-w-[230px]">
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-base font-bold text-slate-900 m-0">BUK · Recursos Humanos</h3>
              {bukInteg ? (
                <>
                  <span
                    className={`chip ${
                      bukInteg.estado === "activa"
                        ? "activo"
                        : bukInteg.estado === "con_error"
                        ? "vencido"
                        : "inactivo"
                    }`}
                  >
                    {bukInteg.estado === "activa"
                      ? "Conectada"
                      : bukInteg.estado === "con_error"
                      ? "Con error"
                      : "Desconectada"}
                  </span>
                  {bukInteg.credenciales_configuradas && !bukInteg.credenciales_pendientes ? (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-100 text-emerald-800 border border-emerald-200">
                      <PlatformIcon name="lock" className="w-3 h-3" />
                      Llave en bóveda
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-100 text-amber-800 border border-amber-200">
                      Sin credenciales
                    </span>
                  )}
                  {extraerSubdominioBuk(bukInteg.config) && (
                    <span className="font-mono text-[11px] text-slate-600 bg-white/80 px-2 py-0.5 rounded-md border border-slate-200">
                      https://{extraerSubdominioBuk(bukInteg.config)}.buk.cl
                    </span>
                  )}
                </>
              ) : (
                <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-blue-100 text-blue-800">
                  Conector oficial RR.HH.
                </span>
              )}
            </div>
            <p className="text-xs text-slate-600 mt-1.5 leading-relaxed">
              {bukInteg ? (
                <>
                  Importa trabajadores activos hacia ACREDITTIA (no descarga liquidaciones ni documentos PDF).{" "}
                  <strong>{bukInteg.registros_sincronizados}</strong> registros procesados · Última sincronización:{" "}
                  <strong>{formatoFechaHora(bukInteg.ultima_sync_at)}</strong> · Frecuencia:{" "}
                  <strong>{FRECUENCIA_LBL[bukInteg.frecuencia || "diaria"] || bukInteg.frecuencia}</strong>
                </>
              ) : (
                "Importa trabajadores activos directamente desde BUK hacia ACREDITTIA y actualiza la nómina de los períodos abiertos (no descarga liquidaciones ni documentos PDF)."
              )}
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {bukInteg ? (
              <>
                <button
                  type="button"
                  disabled={accionEnCurso?.id === bukInteg.id}
                  onClick={() => handleToggleEstado(bukInteg)}
                  className={`px-3 py-2 rounded-lg text-xs font-bold border transition-colors disabled:opacity-50 ${
                    bukInteg.estado === "activa"
                      ? "bg-amber-50 border-amber-200 text-amber-900 hover:bg-amber-100"
                      : "bg-emerald-50 border-emerald-200 text-emerald-900 hover:bg-emerald-100"
                  }`}
                >
                  {bukInteg.estado === "activa" ? "Pausar" : "Activar"}
                </button>
                <button
                  type="button"
                  disabled={accionEnCurso?.id === bukInteg.id || bukInteg.estado === "desconectada"}
                  onClick={() => handleSincronizar(bukInteg)}
                  className="btn-primary disabled:opacity-50"
                >
                  <PlatformIcon name="refresh" className="w-3.5 h-3.5" />
                  {accionEnCurso?.id === bukInteg.id && accionEnCurso.tipo === "sync"
                    ? "Sincronizando..."
                    : "Sincronizar ahora"}
                </button>
                <Link href="/personal" className="btn-outline">
                  <PlatformIcon name="users" className="w-3.5 h-3.5" />
                  Ver nómina
                </Link>
                <button
                  type="button"
                  onClick={() => abrirModalEditar(bukInteg)}
                  className="btn-outline"
                  title="Configurar subdominio, frecuencia y API Key de BUK"
                >
                  <PlatformIcon name="settings" className="w-3.5 h-3.5" />
                  Configurar
                </button>
                <button
                  type="button"
                  onClick={() => handleAbrirLogs(bukInteg)}
                  className="btn-outline"
                  title="Ver logs de BUK"
                >
                  <PlatformIcon name="clipboard" className="w-3.5 h-3.5" />
                  Logs
                </button>
                <button
                  type="button"
                  disabled={accionEnCurso?.id === bukInteg.id}
                  onClick={() => handleEliminar(bukInteg)}
                  className="btn-outline !text-rose-700 !border-rose-200 hover:!bg-rose-50 disabled:opacity-50"
                  title="Desconectar y eliminar integración BUK"
                >
                  <PlatformIcon name="trash" className="w-3.5 h-3.5" />
                  Desconectar
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => abrirModalCrear("buk")}
                className="btn-primary"
              >
                <PlatformIcon name="plug" className="w-3.5 h-3.5" />
                Integrar con BUK
              </button>
            )}
          </div>
        </div>

        {bukInteg?.estado === "con_error" && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-white/90 px-4 py-3 text-xs text-rose-800 flex items-start gap-2.5"
          >
            <PlatformIcon name="alert" className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
            <div>
              <div className="font-bold">Último error de sincronización con BUK</div>
              <p className="mt-0.5 text-rose-700 leading-relaxed">
                {bukInteg.ultimo_error || "La última corrida falló. Rota la llave o revisa los logs."}
              </p>
            </div>
          </div>
        )}
      </div>

      {/* 3. Dashboard 4 KPIs (.dkpis5) */}
      <div className="dkpis5" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(215px, 1fr))" }}>
        <div className="dkpi5">
          <div className="ic5 text-emerald-600" style={{ background: "rgba(16,185,129,.15)" }}>
            <PlatformIcon name="plug" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Integraciones activas</div>
            <div className="kn">{loading ? "..." : totalActivas}</div>
            <div className="ks ok">
              {totalConError ? `${totalConError} con error` : "conectadas en línea"}
            </div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-blue-600" style={{ background: "rgba(61,98,245,.15)" }}>
            <PlatformIcon name="refresh" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Sincronizaciones exitosas</div>
            <div className="kn">{loading ? "..." : totalSyncsExitosas}</div>
            <div className="ks ok">corridas completadas</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-indigo-600" style={{ background: "rgba(99,102,241,.15)" }}>
            <PlatformIcon name="clock" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Última sincronización</div>
            <div className="kn !text-base leading-snug">
              {loading ? "..." : formatoFechaHora(kpis.ultima_sincronizacion)}
            </div>
            <div className="ks">todas las integraciones</div>
          </div>
        </div>

        <div className="dkpi5">
          <div className="ic5 text-amber-600" style={{ background: "rgba(245,158,11,.15)" }}>
            <PlatformIcon name="cloud" className="w-5 h-5" />
          </div>
          <div>
            <div className="kt">Registros procesados</div>
            <div className="kn">{loading ? "..." : totalRegistrosProcesados.toLocaleString("es-CL")}</div>
            <div className="ks">acumulado histórico</div>
          </div>
        </div>
      </div>

      {/* 4. Nota de Seguridad Arquitectónica */}
      <div className="bg-slate-900 text-white rounded-xl p-4 text-xs flex items-start gap-3 shadow-xs border border-slate-800">
        <span className="p-2 rounded-lg bg-slate-800 text-cyan-400 inline-flex items-center justify-center shrink-0">
          <PlatformIcon name="lock" className="w-5 h-5" />
        </span>
        <div className="space-y-1">
          <h4 className="font-bold text-cyan-400">
            Custodia Criptográfica de Credenciales (TLS 1.3 + Bóveda de Secretos)
          </h4>
          <p className="text-slate-300 text-[11px] leading-relaxed">
            Las claves de API, tokens de autenticación y credenciales de mandantes nunca se persisten en texto plano en la
            base de datos. El sistema almacena únicamente la referencia lógica segura (<code>credenciales_ref</code>) y delega
            la custodia criptográfica a nuestra bóveda criptográfica segura bajo estándares de seguridad minera.
          </p>
        </div>
      </div>

      {/* 5. Tabla de Conectores del Ecosistema Minero y Corporativo (.vtable-wrap / .vtable) */}
      <div className="vtable-wrap">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between bg-slate-50/80">
          <div>
            <h3 className="text-sm font-bold text-slate-900">
              Conectores del ecosistema minero y servicios externos
            </h3>
            <p className="text-xs text-slate-500">
              Administra conexión, frecuencia automática, sincronizaciones manuales y credenciales cifradas.
            </p>
          </div>
          <span className="text-xs font-bold text-slate-600 bg-white px-3 py-1 rounded-lg border border-slate-200">
            {integracionesList.length} configuradas / {CATALOGO_ECOSISTEMA.length + 1} disponibles
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="vtable">
            <thead>
              <tr>
                <th>Integración</th>
                <th>Descripción</th>
                <th>Estado</th>
                <th>Frecuencia</th>
                <th>Última sincronización</th>
                <th className="text-center">Registros</th>
                <th className="text-right">Acciones</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={7} className="p-10 text-center text-slate-400">
                    Cargando conectores e integraciones...
                  </td>
                </tr>
              ) : (
                CATALOGO_ECOSISTEMA.map((cat) => {
                  const integ = porTipo.get(cat.tipo) || null;
                  const enAccion = integ ? accionEnCurso?.id === integ.id : false;

                  return (
                    <tr key={cat.tipo}>
                      <td className="whitespace-nowrap">
                        <div className="flex items-center gap-3">
                          <div
                            className="w-9 h-9 rounded-xl font-bold text-xs flex items-center justify-center shrink-0"
                            style={{ background: cat.bg, color: cat.fg }}
                          >
                            {cat.icono ? (
                              <PlatformIcon name={cat.icono} className="w-4 h-4" />
                            ) : (
                              cat.sigla
                            )}
                          </div>
                          <div>
                            <div className="font-semibold text-slate-900">{cat.nombre}</div>
                            <div className="sub font-mono text-[10px]">{cat.tipo}</div>
                          </div>
                        </div>
                      </td>

                      <td className="max-w-[270px] text-xs text-slate-600">
                        <div>{cat.desc}</div>
                        {cat.tipo === "whatsapp" && integ && (
                          <div className="text-[11px] text-slate-500 mt-1">
                            Plantilla:{" "}
                            <strong>
                              {typeof integ.config?.template_alerta === "string" && integ.config.template_alerta
                                ? integ.config.template_alerta
                                : "pendiente"}
                            </strong>
                          </div>
                        )}
                        {integ?.ultimo_error && integ.estado === "con_error" && (
                          <div className="text-[11px] text-rose-600 font-medium mt-1 line-clamp-1" title={integ.ultimo_error}>
                            Último error: {integ.ultimo_error}
                          </div>
                        )}
                      </td>

                      <td className="whitespace-nowrap">
                        {integ ? (
                          <span
                            className={`chip ${
                              integ.estado === "activa"
                                ? "activo"
                                : integ.estado === "con_error"
                                ? "vencido"
                                : "inactivo"
                            }`}
                          >
                            {integ.estado === "activa"
                              ? "Activa"
                              : integ.estado === "con_error"
                              ? "Con error"
                              : "Desconectada"}
                          </span>
                        ) : cat.disponible ? (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-600">
                            No conectada
                          </span>
                        ) : (
                          <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-50 text-amber-800 border border-amber-200">
                            No disponible · Bajo convenio
                          </span>
                        )}
                      </td>

                      <td className="whitespace-nowrap">
                        {integ ? (
                          <select
                            aria-label={`Frecuencia de ${cat.nombre}`}
                            value={normalizarFrecuencia(integ.frecuencia)}
                            disabled={enAccion}
                            onChange={(e) => handleCambiarFrecuencia(integ, e.target.value)}
                            className="px-2 py-1 text-xs border border-slate-200 rounded-md bg-white text-slate-700 font-medium disabled:opacity-50"
                          >
                            {FRECUENCIA_OPCIONES.map((f) => (
                              <option key={f.value} value={f.value}>
                                {f.label}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <span className="text-xs text-slate-400">—</span>
                        )}
                      </td>

                      <td className="whitespace-nowrap text-xs text-slate-600">
                        {integ ? (
                          <div>
                            <div>{formatoFechaHora(integ.ultima_sync_at)}</div>
                            <div className="sub">
                              {integ.credenciales_configuradas && !integ.credenciales_pendientes
                                ? "Llave en bóveda"
                                : "Sin credenciales"}
                            </div>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>

                      <td className="text-center font-mono font-bold text-slate-800 whitespace-nowrap">
                        {integ ? integ.registros_sincronizados ?? 0 : "—"}
                      </td>

                      <td className="text-right whitespace-nowrap">
                        {integ ? (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => handleToggleEstado(integ)}
                              disabled={enAccion}
                              className={`px-2.5 py-1 rounded-md text-[11px] font-bold border transition-colors disabled:opacity-50 ${
                                integ.estado === "activa"
                                  ? "bg-amber-50 border-amber-200 text-amber-800 hover:bg-amber-100"
                                  : "bg-emerald-50 border-emerald-200 text-emerald-800 hover:bg-emerald-100"
                              }`}
                            >
                              {integ.estado === "activa" ? "Pausar" : "Activar"}
                            </button>
                            <button
                              type="button"
                              onClick={() => handleSincronizar(integ)}
                              disabled={enAccion || integ.estado === "desconectada"}
                              className="px-2.5 py-1 bg-slate-100 hover:bg-slate-200 border border-slate-200 text-slate-800 rounded-md text-[11px] font-bold inline-flex items-center gap-1 disabled:opacity-40"
                              title="Sincronizar ahora"
                            >
                              <PlatformIcon name="refresh" className="w-3 h-3" />
                              Sincronizar
                            </button>
                            <button
                              type="button"
                              onClick={() => abrirModalEditar(integ)}
                              className="act-ico"
                              title="Configurar conector"
                              aria-label={`Configurar ${cat.nombre}`}
                            >
                              <PlatformIcon name="settings" className="w-4 h-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleAbrirLogs(integ)}
                              className="act-ico"
                              title="Ver logs"
                              aria-label={`Ver logs de ${cat.nombre}`}
                            >
                              <PlatformIcon name="clipboard" className="w-4 h-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleEliminar(integ)}
                              disabled={enAccion}
                              className="act-ico hover:!text-red-600 hover:!bg-red-50"
                              title="Desconectar y eliminar"
                              aria-label={`Eliminar ${cat.nombre}`}
                            >
                              <PlatformIcon name="trash" className="w-4 h-4" />
                            </button>
                          </div>
                        ) : cat.disponible ? (
                          <button
                            type="button"
                            onClick={() => abrirModalCrear(cat.tipo)}
                            className="btn-outline !py-1 !px-3 !text-xs"
                          >
                            <PlatformIcon name="plug" className="w-3.5 h-3.5" />
                            Conectar
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled
                            title="Conector sujeto a convenio técnico con el mandante"
                            className="px-3 py-1 rounded-lg border border-slate-200 bg-slate-50 text-slate-400 text-xs font-semibold cursor-not-allowed"
                          >
                            Bajo convenio
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 6. Bloque inferior: Logs de sincronización recientes + Estado de Webhooks */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-start">
        {/* Logs recientes (2/3) */}
        <div className="lg:col-span-2 bg-white border border-slate-200 rounded-2xl p-5 shadow-xs">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h3 className="text-sm font-bold text-slate-900">Logs de sincronización recientes</h3>
              <p className="text-xs text-slate-500">Últimas ejecuciones registradas en todos los conectores.</p>
            </div>
            <button
              type="button"
              onClick={fetchIntegraciones}
              className="btn-outline !py-1 !px-2.5 !text-xs"
            >
              <PlatformIcon name="refresh" className="w-3.5 h-3.5" />
              Actualizar
            </button>
          </div>

          {logsRecientes.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
              Aún no hay corridas de sincronización registradas. Conecta un sistema y ejecuta «Sincronizar ahora».
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-[10px] font-bold text-slate-500 uppercase tracking-wider">
                    <th className="py-2 pr-3">Integración</th>
                    <th className="py-2 pr-3">Fecha y hora</th>
                    <th className="py-2 pr-3">Estado</th>
                    <th className="py-2 pr-3 text-right">Reg.</th>
                    <th className="py-2">Mensaje</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {logsRecientes.map((log) => (
                    <tr key={String(log.id)}>
                      <td className="py-2.5 pr-3 font-semibold text-slate-800 whitespace-nowrap">
                        {log.integracion_nombre || log.integracion_tipo || "Conector"}
                      </td>
                      <td className="py-2.5 pr-3 text-slate-500 whitespace-nowrap">
                        {formatoFechaHora(log.started_at)}
                      </td>
                      <td className="py-2.5 pr-3 whitespace-nowrap">
                        <span className={`chip ${log.status === "exito" ? "activo" : "vencido"}`}>
                          {log.status === "exito" ? "Éxito" : "Error"}
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 text-right font-mono font-semibold text-slate-700 whitespace-nowrap">
                        {log.registros_procesados}
                      </td>
                      <td className="py-2.5 text-slate-600 max-w-[300px] truncate" title={log.mensaje || ""}>
                        {log.mensaje || "Sin detalle"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Estado de Webhooks + Ayuda (1/3) */}
        <div className="space-y-4">
          <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs space-y-3">
            <div className="flex items-center gap-2">
              <PlatformIcon name="zap" className="w-4 h-4 text-blue-600" />
              <h3 className="text-sm font-bold text-slate-900">Estado de webhooks</h3>
            </div>
            <div className="space-y-2.5">
              {(webhooks.length > 0
                ? webhooks
                : [
                    {
                      canal: "whatsapp",
                      nombre: "WhatsApp Business API",
                      endpoint: "/api/v1/webhooks/whatsapp",
                      activo: false,
                      firma: "HMAC-SHA256 (X-Hub-Signature-256)",
                      detalle: "Pendiente de configuración de token webhook",
                    },
                    {
                      canal: "pagos",
                      nombre: "Conciliación de Pagos",
                      endpoint: "/api/v1/webhooks/pagos",
                      activo: false,
                      firma: "HMAC-SHA256 (X-Signature)",
                      detalle: "Pendiente de configuración de secreto HMAC",
                    },
                  ]
              ).map((wh) => (
                <div
                  key={wh.canal}
                  className="p-3 rounded-xl border border-slate-200 bg-slate-50/70 space-y-1 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-800">{wh.nombre}</span>
                    <span className={`chip ${wh.activo ? "activo" : "inactivo"}`}>
                      {wh.activo ? "Activo" : "Pendiente"}
                    </span>
                  </div>
                  <div className="font-mono text-[10px] text-slate-500 break-all">{wh.endpoint}</div>
                  <div className="text-[11px] text-slate-600">{wh.detalle}</div>
                </div>
              ))}
            </div>
          </div>

          <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs space-y-2.5">
            <h3 className="text-sm font-bold text-slate-900">¿Necesitas ayuda con integraciones?</h3>
            <p className="text-xs text-slate-500 leading-relaxed">
              Configura notificaciones automáticas o revisa las credenciales de tus plataformas mandantes.
            </p>
            <div className="flex flex-col gap-2 pt-1">
              <Link href="/config" className="btn-outline justify-center w-full">
                <PlatformIcon name="settings" className="w-3.5 h-3.5" />
                Preferencias de notificación
              </Link>
              <Link href="/alertas" className="btn-outline justify-center w-full">
                <PlatformIcon name="alert" className="w-3.5 h-3.5" />
                Revisar alertas de integración
              </Link>
            </div>
          </div>
        </div>
      </div>

      {/* Modal: Conectar / Configurar Plataforma */}
      {modalConectar && (
        <div
          className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950/70 backdrop-blur-sm p-4 overflow-y-auto"
          onClick={() => {
            if (!guardandoConexion) cerrarModalConectar();
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="modal-integracion-titulo"
            className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-lg overflow-hidden my-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="bg-[#0F172A] text-white px-6 py-5 flex items-center justify-between border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <PlatformIcon name="plug" className="w-5 h-5 text-cyan-400" />
                <h3 id="modal-integracion-titulo" className="text-sm font-bold text-white">
                  {editandoInteg
                    ? `Configurar ${editandoInteg.nombre || editandoInteg.tipo}`
                    : "Conectar Nueva Plataforma"}
                </h3>
              </div>
              <button
                type="button"
                disabled={guardandoConexion}
                onClick={cerrarModalConectar}
                aria-label="Cerrar"
                className="text-slate-400 hover:text-white p-1 rounded-lg inline-flex items-center disabled:opacity-50"
              >
                <PlatformIcon name="x" className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleGuardarIntegracion} autoComplete="off" className="p-6 space-y-4 max-h-[80vh] overflow-y-auto">
              {errorModal && (
                <div
                  role="alert"
                  className="p-3 rounded-xl border border-rose-200 bg-rose-50 text-xs font-semibold text-rose-800 flex items-start gap-2"
                >
                  <PlatformIcon name="alert" className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
                  <span>{errorModal}</span>
                </div>
              )}

              <div className="space-y-1.5">
                <label htmlFor="integ-tipo" className="text-xs font-bold text-slate-700">
                  Plataforma o Sistema
                </label>
                <select
                  id="integ-tipo"
                  required
                  disabled={!!editandoInteg}
                  value={formTipo}
                  onChange={(e) => inicializarCamposPorTipo(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 disabled:opacity-60 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                >
                  {editandoInteg ? (
                    <option value={editandoInteg.tipo}>
                      {editandoInteg.nombre || editandoInteg.tipo} ({editandoInteg.tipo})
                    </option>
                  ) : tiposDisponibles.filter((td) => TIPOS_OPERATIVOS.has(td.tipo)).length > 0 ? (
                    tiposDisponibles
                      .filter((td) => TIPOS_OPERATIVOS.has(td.tipo))
                      .map((td) => (
                        <option key={td.tipo} value={td.tipo}>
                          {td.nombre} ({td.tipo})
                        </option>
                      ))
                  ) : (
                    <>
                      <option value="buk">BUK RR.HH. (buk)</option>
                      <option value="talana">Talana RR.HH. (talana)</option>
                      <option value="whatsapp">WhatsApp Business API (whatsapp)</option>
                    </>
                  )}
                </select>
              </div>

              {formTipo === "buk" && (
                <>
                  <div className="rounded-xl border border-blue-200 bg-blue-50/70 px-3.5 py-2.5 text-[11px] text-blue-900 leading-relaxed">
                    <strong>Alcance:</strong> BUK importa trabajadores activos hacia ACREDITTIA y actualiza la nómina de los períodos abiertos. No descarga liquidaciones ni documentos PDF.
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="buk-subdominio" className="text-xs font-bold text-slate-700">
                      Subdominio de BUK
                    </label>
                    <input
                      id="buk-subdominio"
                      type="text"
                      required
                      autoComplete="off"
                      placeholder="mi-empresa"
                      value={formSubdominio}
                      onChange={(e) => setFormSubdominio(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 font-mono focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                    />
                    <p className="text-[11px] text-slate-500 font-mono break-all">
                      Vista previa:{" "}
                      <span className="text-slate-800 font-semibold">
                        https://{formSubdominio.trim().toLowerCase() || "tu-empresa"}.buk.cl/api/v1/chile
                      </span>
                    </p>
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="buk-api-key" className="text-xs font-bold text-slate-700">
                      {editandoInteg ? "Rotar API Key de BUK (opcional)" : "API Key de BUK"}
                    </label>
                    <input
                      id="buk-api-key"
                      type="password"
                      autoComplete="new-password"
                      placeholder={
                        editandoInteg
                          ? "Dejar vacío para conservar la llave actual en bóveda"
                          : "••••••••••••••••••••••••"
                      }
                      value={formApiKey}
                      onChange={(e) => setFormApiKey(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                    />
                    <p className="text-[10px] text-slate-500">
                      Solo escritura. La llave nunca se muestra ni precarga; si editas y dejas el campo vacío, se mantiene la actual en bóveda.
                    </p>
                  </div>
                </>
              )}

              {formTipo === "whatsapp" && (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <label htmlFor="wa-phone-id" className="text-xs font-bold text-slate-700">
                        Phone Number ID
                      </label>
                      <input
                        id="wa-phone-id"
                        type="text"
                        inputMode="numeric"
                        autoComplete="off"
                        placeholder="109876543210123"
                        value={formPhoneNumberId}
                        onChange={(e) => setFormPhoneNumberId(e.target.value)}
                        className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                      />
                    </div>
                    <div className="space-y-1.5">
                      <label htmlFor="wa-waba-id" className="text-xs font-bold text-slate-700">
                        WABA ID
                      </label>
                      <input
                        id="wa-waba-id"
                        type="text"
                        inputMode="numeric"
                        autoComplete="off"
                        placeholder="987654321098765"
                        value={formWabaId}
                        onChange={(e) => setFormWabaId(e.target.value)}
                        className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <label htmlFor="wa-template" className="text-xs font-bold text-slate-700">
                        Plantilla de alerta (opcional)
                      </label>
                      <input
                        id="wa-template"
                        type="text"
                        placeholder="Pendiente (sin plantilla)"
                        value={formTemplateAlerta}
                        onChange={(e) => setFormTemplateAlerta(e.target.value)}
                        className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                      />
                      <p className="text-[10px] text-slate-500">
                        {formTemplateAlerta.trim()
                          ? "Debe estar aprobada en Meta (UTILITY)."
                          : "Vacío = pendiente. La conexión queda lista sin enviar mensajes hasta configurar la plantilla."}
                      </p>
                    </div>
                    <div className="space-y-1.5">
                      <label htmlFor="wa-lang" className="text-xs font-bold text-slate-700">
                        Idioma de plantilla
                      </label>
                      <input
                        id="wa-lang"
                        type="text"
                        placeholder="es_CL"
                        value={formTemplateLang}
                        onChange={(e) => setFormTemplateLang(e.target.value)}
                        className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                      />
                    </div>
                  </div>

                  <fieldset className="space-y-1.5">
                    <legend className="text-xs font-bold text-slate-700">
                      Parámetros de la plantilla (orden del cuerpo)
                    </legend>
                    <div className="flex flex-wrap gap-3 pt-1">
                      {WA_PARAMS_OPCIONES.map((opt) => (
                        <label
                          key={opt.value}
                          className="inline-flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer"
                        >
                          <input
                            type="checkbox"
                            checked={formTemplateParams.includes(opt.value)}
                            onChange={() => toggleWaParam(opt.value)}
                            className="rounded border-slate-300 text-cyan-600 focus:ring-cyan-500"
                          />
                          <span>{opt.label}</span>
                          <span className="font-mono text-[10px] text-slate-400">({opt.value})</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>

                  <div className="space-y-1.5">
                    <label htmlFor="wa-destinatarios" className="text-xs font-bold text-slate-700">
                      Destinatarios E.164 (uno por línea o separados por coma)
                    </label>
                    <textarea
                      id="wa-destinatarios"
                      rows={2}
                      placeholder={"+56912345678\n+56987654321"}
                      value={formDestinatarios}
                      onChange={(e) => setFormDestinatarios(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="wa-access-token" className="text-xs font-bold text-slate-700">
                      {editandoInteg ? "Rotar Access Token de Meta (opcional)" : "Access Token de Meta"}
                    </label>
                    <input
                      id="wa-access-token"
                      type="password"
                      autoComplete="new-password"
                      placeholder={
                        editandoInteg
                          ? "Dejar vacío para conservar el token actual en bóveda"
                          : "••••••••••••••••••••••••"
                      }
                      value={formAccessToken}
                      onChange={(e) => setFormAccessToken(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                    />
                    <p className="text-[10px] text-slate-500">
                      Solo escritura. Nunca se muestra ni precarga; si lo dejas vacío al editar, conserva el token guardado.
                    </p>
                  </div>
                </>
              )}

              {formTipo !== "buk" && formTipo !== "whatsapp" && (
                <>
                  {formTipo === "talana" && (
                    <div className="rounded-xl border border-teal-200 bg-teal-50/70 px-3.5 py-2.5 text-[11px] text-teal-900 leading-relaxed">
                      <strong>Alcance Talana:</strong> importa trabajadores activos desde la API REST de Talana (<code>Authorization: Token &lt;api_token&gt;</code>) hacia ACREDITTIA y actualiza la nómina de períodos laborales abiertos.
                    </div>
                  )}
                  {formTipo === "gdrive" ? (
                    <div className="space-y-1.5">
                      <label htmlFor="gdrive-folder" className="text-xs font-bold text-slate-700">
                        ID de carpeta Google Drive *
                      </label>
                      <input
                        id="gdrive-folder"
                        type="text"
                        required
                        placeholder="Ej: 1aBcDeFgHiJkLmNoPqRsTuVwXyZ"
                        value={formFolderId}
                        onChange={(e) => setFormFolderId(e.target.value)}
                        className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 font-mono focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                      />
                      <p className="text-[10px] text-slate-500">
                        Respalda el manifiesto actualizado del expediente vía Google Drive API v3 en la carpeta indicada.
                      </p>
                    </div>
                  ) : (
                    <>
                      <div className="space-y-1.5">
                        <label htmlFor="integ-url" className="text-xs font-bold text-slate-700">
                          URL o Endpoint de API (HTTPS)
                        </label>
                        <input
                          id="integ-url"
                          type="url"
                          placeholder={
                            formTipo === "talana"
                              ? "https://talana.com/es/api"
                              : "https://api.mandante.com/v1"
                          }
                          value={formUrl}
                          onChange={(e) => setFormUrl(e.target.value)}
                          className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                        />
                      </div>

                      {formTipo !== "talana" && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                          <div className="space-y-1.5">
                            <label htmlFor="portal-auth-type" className="text-xs font-bold text-slate-700">
                              Método de autenticación
                            </label>
                            <select
                              id="portal-auth-type"
                              value={formAuthType}
                              onChange={(e) => setFormAuthType(e.target.value)}
                              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900"
                            >
                              <option value="bearer">Bearer Token</option>
                              <option value="token">Token (Authorization: Token)</option>
                              <option value="api_key_header">Header API Key</option>
                              <option value="basic">Basic Auth (usuario + clave)</option>
                            </select>
                          </div>

                          {formAuthType === "api_key_header" && (
                            <div className="space-y-1.5">
                              <label htmlFor="portal-auth-header" className="text-xs font-bold text-slate-700">
                                Nombre del Header
                              </label>
                              <input
                                id="portal-auth-header"
                                type="text"
                                value={formAuthHeader}
                                onChange={(e) => setFormAuthHeader(e.target.value)}
                                placeholder="X-API-Key"
                                className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900"
                              />
                            </div>
                          )}

                          {formAuthType === "basic" && (
                            <div className="space-y-1.5">
                              <label htmlFor="portal-auth-user" className="text-xs font-bold text-slate-700">
                                Usuario API
                              </label>
                              <input
                                id="portal-auth-user"
                                type="text"
                                value={formAuthUser}
                                onChange={(e) => setFormAuthUser(e.target.value)}
                                placeholder="usuario_api"
                                className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900"
                              />
                            </div>
                          )}

                          <div className="space-y-1.5">
                            <label htmlFor="portal-push-path" className="text-xs font-bold text-slate-700">
                              Ruta envío estado (opcional)
                            </label>
                            <input
                              id="portal-push-path"
                              type="text"
                              value={formPushPath}
                              onChange={(e) => setFormPushPath(e.target.value)}
                              placeholder="/acreditacion/sync"
                              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900"
                            />
                          </div>

                          <div className="space-y-1.5">
                            <label htmlFor="portal-pull-path" className="text-xs font-bold text-slate-700">
                              Ruta observaciones (opcional)
                            </label>
                            <input
                              id="portal-pull-path"
                              type="text"
                              value={formPullPath}
                              onChange={(e) => setFormPullPath(e.target.value)}
                              placeholder="/observaciones"
                              className="w-full px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs font-mono text-slate-900"
                            />
                          </div>
                        </div>
                      )}
                    </>
                  )}

                  <div className="space-y-1.5">
                    <label htmlFor="integ-api-key" className="text-xs font-bold text-slate-700">
                      {editandoInteg ? "Rotar API Key / Token (opcional)" : "API Key / Token de Integración"}
                    </label>
                    <input
                      id="integ-api-key"
                      type="password"
                      autoComplete="new-password"
                      placeholder={
                        editandoInteg
                          ? "Dejar vacío para conservar el secreto actual"
                          : "••••••••••••••••••••••••"
                      }
                      value={formApiKey}
                      onChange={(e) => setFormApiKey(e.target.value)}
                      className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                    />
                    <p className="text-[10px] text-slate-500">
                      Las credenciales se transmiten bajo TLS y se custodian en bóveda criptográfica cifrada.
                    </p>
                  </div>
                </>
              )}

              <div className="space-y-1.5">
                <label htmlFor="integ-frecuencia" className="text-xs font-bold text-slate-700">
                  Frecuencia de Sincronización Automática
                </label>
                <select
                  id="integ-frecuencia"
                  value={formFrecuencia}
                  onChange={(e) => setFormFrecuencia(e.target.value)}
                  className="w-full px-3.5 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 focus:outline-none focus:ring-2 focus:ring-cyan-500/20 focus:border-cyan-500"
                >
                  {FRECUENCIA_OPCIONES.map((f) => (
                    <option key={f.value} value={f.value}>
                      {f.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex justify-end gap-3 pt-3 border-t border-slate-100">
                <button
                  type="button"
                  onClick={cerrarModalConectar}
                  className="btn-outline"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={guardandoConexion}
                  className="btn-primary disabled:opacity-50"
                >
                  {guardandoConexion
                    ? "Guardando..."
                    : editandoInteg
                    ? "Guardar configuración"
                    : "Conectar Plataforma"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Bitácora de Sincronización (SyncLogs) */}
      {modalLogs && (
        <div
          className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950/70 backdrop-blur-sm p-4 overflow-y-auto"
          onClick={() => setModalLogs(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="modal-logs-titulo"
            className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-2xl overflow-hidden"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="bg-[#0F172A] text-white px-6 py-5 flex items-center justify-between border-b border-slate-800">
              <div className="flex items-center gap-2.5">
                <PlatformIcon name="clipboard" className="w-5 h-5 text-cyan-400" />
                <div>
                  <h3 id="modal-logs-titulo" className="text-sm font-bold text-white">
                    Bitácora de Sincronización: {modalLogs.nombre || modalLogs.tipo}
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Historial de ejecuciones y registros procesados
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setModalLogs(null)}
                aria-label="Cerrar"
                className="text-slate-400 hover:text-white p-1 rounded-lg inline-flex items-center"
              >
                <PlatformIcon name="x" className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 max-h-[60vh] overflow-y-auto">
              {loadingLogs ? (
                <div className="text-center py-8 text-xs text-slate-400">
                  Cargando registros de bitácora...
                </div>
              ) : logsList.length === 0 ? (
                <div className="text-center py-8 text-xs text-slate-400">
                  No hay corridas de sincronización registradas para esta integración.
                </div>
              ) : (
                <div className="space-y-3">
                  {logsList.map((log) => (
                    <div
                      key={String(log.id)}
                      className="border border-slate-200 rounded-xl p-3.5 bg-slate-50 text-xs flex items-center justify-between gap-4"
                    >
                      <div className="space-y-1">
                        <div className="flex items-center gap-2">
                          <span
                            className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider ${
                              log.status === "exito"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-rose-100 text-rose-800"
                            }`}
                          >
                            {log.status}
                          </span>
                          <span className="text-slate-500 text-[11px]">
                            {log.started_at ? formatoFechaHora(log.started_at) : "En curso"}
                          </span>
                        </div>
                        {log.mensaje && <div className="text-slate-700 font-medium">{log.mensaje}</div>}
                      </div>

                      <div className="text-right space-y-0.5 shrink-0">
                        <div className="font-bold text-slate-900">
                          {log.registros_procesados} registros
                        </div>
                        {log.duracion_seg != null && (
                          <div className="text-[10px] text-slate-400">{log.duracion_seg}s</div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-slate-50 px-6 py-3 border-t border-slate-200 flex justify-end">
              <button
                type="button"
                onClick={() => setModalLogs(null)}
                className="btn-outline"
              >
                Cerrar
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
