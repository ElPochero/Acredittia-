import type { Rol, Usuario } from "./tipos";

export type Permisos = {
  role: Rol | null;
  esAdmin: boolean;
  esVisor: boolean;
  esRrhh: boolean;
  esCompany: boolean;
  esAdc: boolean;
  /** Puede crear/editar/eliminar entidades operativas y catálogos de la empresa. */
  puedeEditar: boolean;
  /** Puede subir/reemplazar documentos en Certificación Laboral (incluye RR.HH., excluye visor). */
  puedeSubirCertLab: boolean;
  /** Puede consultar /alertas y la campana de notificaciones sin 403. */
  puedeVerAlertas: boolean;
};

type UsuarioParcial = Pick<Usuario, "role"> & { company_id?: string | null };

export function esAdmin(u?: UsuarioParcial | null): boolean {
  return u?.role === "admin";
}

export function esVisor(u?: UsuarioParcial | null): boolean {
  return u?.role === "visor";
}

export function esRrhh(u?: UsuarioParcial | null): boolean {
  return u?.role === "rrhh";
}

export function getPermisos(
  user?: UsuarioParcial | null,
  impersonando = false,
): Permisos {
  const role = user?.role ?? null;
  const admin = role === "admin";
  const visor = role === "visor";
  const rrhh = role === "rrhh";
  const company = role === "company";
  const adc = role === "contract_admin" || role === "adc";
  const tieneEmpresa = Boolean(user?.company_id) || impersonando;

  return {
    role,
    esAdmin: admin,
    esVisor: visor,
    esRrhh: rrhh,
    esCompany: company,
    esAdc: adc,
    puedeEditar: Boolean(role) && !visor && !rrhh,
    puedeSubirCertLab: Boolean(role) && !visor,
    puedeVerAlertas: Boolean(role) && !rrhh && (!admin || tieneEmpresa),
  };
}
