/**
 * Helpers de fechas calendario en hora local (Chile CLT UTC-3/-4).
 * Evitan el desfase de -1 día al pasar strings YYYY-MM-DD por `new Date(iso)` (UTC)
 * o al convertir fechas locales con `.toISOString().split("T")[0]`.
 */

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})/;

/** Parsea una fecha ISO (YYYY-MM-DD o timestamp) a medianoche en zona local. */
export function parseFechaLocal(iso?: string | null): Date | null {
  if (!iso) return null;
  const m = ISO_DATE_RE.exec(iso.trim());
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]) - 1;
  const d = Number(m[3]);
  const fecha = new Date(y, mo, d);
  if (fecha.getFullYear() !== y || fecha.getMonth() !== mo || fecha.getDate() !== d) {
    return null;
  }
  return fecha;
}

/** Convierte un objeto Date local a YYYY-MM-DD sin pasar por UTC. */
export function fechaLocalIso(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/** Retorna la fecha actual local como YYYY-MM-DD. */
export function hoyLocalIso(): string {
  return fechaLocalIso(new Date());
}

/** Días calendario enteros desde hoy local hasta `iso` (negativo si ya venció). */
export function diasHastaLocal(iso?: string | null, referencia: Date = new Date()): number | null {
  const destino = parseFechaLocal(iso);
  if (!destino) return null;
  const inicioHoy = new Date(referencia.getFullYear(), referencia.getMonth(), referencia.getDate());
  return Math.round((destino.getTime() - inicioHoy.getTime()) / 86_400_000);
}

/** Formatea una fecha ISO (YYYY-MM-DD) como DD/MM/YYYY en hora local. */
export function formatearFechaLocal(iso?: string | null): string {
  const d = parseFechaLocal(iso);
  if (!d) return "--/--/----";
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  return `${dd}/${mm}/${d.getFullYear()}`;
}
