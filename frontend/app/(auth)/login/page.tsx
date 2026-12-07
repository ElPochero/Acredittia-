"use client";
import React, { useState } from "react";
import { useRouter } from "next/navigation";

import * as Api from "@/lib/platform/cliente";
import { PlatformIcon } from "@/components/shared/PlatformIcons";

const DEMO_ENABLED = process.env.NEXT_PUBLIC_DEMO_ENABLED === "true";
const DEMO_EMAIL = process.env.NEXT_PUBLIC_DEMO_EMAIL || "demo@acredittia.cl";
const DEMO_PASSWORD = process.env.NEXT_PUBLIC_DEMO_PASSWORD || "";

export default function LoginPage() {
  const router = useRouter();
  const [tab, setTab] = useState<"login" | "register" | "forgot" | "reset">("login");
  const [loading, setLoading] = useState(false);
  const [resetToken, setResetToken] = useState("");
  const [nuevaPassword, setNuevaPassword] = useState("");
  const [aviso, setAviso] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [empresa, setEmpresa] = useState("");
  const [rut, setRut] = useState("");
  const [err, setErr] = useState("");
  const [regSuccess, setRegSuccess] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  React.useEffect(() => {
    router.prefetch("/dashboard");
    router.prefetch("/");
  }, [router]);

  const cambiarTab = (siguiente: typeof tab) => {
    setTab(siguiente);
    setErr("");
    setAviso("");
    setFieldErrors({});
    setResetToken("");
    setNuevaPassword("");
  };

  const handleRecuperar = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (loading) return;
    setErr("");
    setAviso("");
    setLoading(true);
    try {
      if (tab === "forgot") {
        const res = await Api.auth.olvidoPassword(email.trim());
        setTab("reset");
        setAviso(res.message);
        return;
      }

      const entrada = resetToken.trim();
      const token = /^https?:\/\//i.test(entrada)
        ? new URL(entrada).searchParams.get("token")
        : entrada;
      if (!token) {
        setErr("Ingresa el enlace completo o el código de recuperación del correo.");
        return;
      }

      const res = await Api.auth.resetPassword(token, nuevaPassword.trim());
      cambiarTab("login");
      setPassword("");
      setAviso(res.message || "Contraseña actualizada. Ya puedes ingresar.");
    } catch (e) {
      setErr(Api.mensajeError(e));
    } finally {
      setLoading(false);
    }
  };

  const clearFieldError = (field: string) => {
    if (fieldErrors[field]) {
      setFieldErrors((prev) => {
        const next = { ...prev };
        delete next[field];
        return next;
      });
    }
    setErr("");
  };

  const getInputStyle = (field: string) => {
    if (fieldErrors[field]) {
      return {
        borderColor: "#EF4444",
        boxShadow: "0 0 0 2px rgba(239, 68, 68, 0.25)",
        marginBottom: "4px",
      };
    }
    return {};
  };

  const handleLogin = async (e?: React.FormEvent, creds?: { email: string; password: string }) => {
    if (e) e.preventDefault();
    if (loading) return;
    setErr("");
    setAviso("");
    const newFieldErrors: Record<string, string> = {};

    const userEmail = (creds?.email ?? email).trim();
    const userPass = (creds?.password ?? password).trim();

    if (!userEmail) {
      newFieldErrors.lEmail = "Falta ingresar el correo electrónico.";
    }
    if (!userPass) {
      newFieldErrors.lPassword = "Falta ingresar la contraseña.";
    }

    if (Object.keys(newFieldErrors).length > 0) {
      setFieldErrors(newFieldErrors);
      setErr("Por favor completa los campos requeridos para ingresar.");
      return;
    }

    setFieldErrors({});
    setLoading(true);

    try {
      const sesion = await Api.auth.login(userEmail, userPass);
      Api.setSession(sesion.access_token, sesion.refresh_token, sesion.user);
      const { role } = sesion.user;
      router.replace(role === "admin" ? "/admin" : role === "rrhh" ? "/certificacion-laboral" : "/dashboard");
    } catch (error: any) {
      const code = error?.code || "";
      const msg = error?.message || "Credenciales inválidas. Revisa tus datos.";

      if (code === "CREDENCIALES_INVALIDAS" || error?.status === 401) {
        setFieldErrors({
          lEmail: "Verifica el correo electrónico.",
          lPassword: "Verifica la contraseña.",
        });
        setErr("Correo electrónico o contraseña incorrectos. Revisa ambos campos.");
      } else if (code === "ACCOUNT_REJECTED") {
        setErr("Tu solicitud de acceso fue rechazada. Contacta a soporte para conocer el motivo.");
      } else if (code === "ACCOUNT_PENDING") {
        setErr("Tu solicitud de acceso está en revisión. Podrás ingresar cuando sea aprobada.");
      } else if (code === "CUENTA_DESACTIVADA") {
        setErr("Tu cuenta ha sido desactivada por el administrador.");
      } else {
        setErr(msg);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleRegister = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setErr("");
    const newFieldErrors: Record<string, string> = {};

    const userEmail = email.trim();
    const userPass = password.trim();
    const nombreEmpresa = empresa.trim();
    const rutEmpresa = rut.trim();

    if (!nombreEmpresa) {
      newFieldErrors.empresa = "Falta ingresar el nombre de la empresa.";
    }
    if (!rutEmpresa) {
      newFieldErrors.rut = "Falta ingresar el RUT de la empresa (ej: 76.543.210-3).";
    }
    if (!userEmail) {
      newFieldErrors.rEmail = "Falta ingresar el correo de contacto.";
    } else if (!userEmail.includes("@") || !userEmail.includes(".")) {
      newFieldErrors.rEmail = "Formato de correo inválido (ej: contacto@empresa.cl).";
    }

    if (!userPass) {
      newFieldErrors.rPassword = "Falta ingresar la contraseña.";
    } else {
      if (userPass.length < 8) {
        newFieldErrors.rPassword = "La contraseña requiere mínimo 8 caracteres.";
      } else if (!/[A-Z]/.test(userPass)) {
        newFieldErrors.rPassword = "La contraseña debe incluir al menos 1 mayúscula (A-Z).";
      } else if (!/[0-9]/.test(userPass)) {
        newFieldErrors.rPassword = "La contraseña debe incluir al menos 1 número (0-9).";
      }
    }

    if (Object.keys(newFieldErrors).length > 0) {
      setFieldErrors(newFieldErrors);
      setErr("Por favor corrige los campos destacados en rojo.");
      return;
    }

    setFieldErrors({});
    setRegSuccess("");

    try {
      const res = await Api.auth.register({
        empresa: nombreEmpresa,
        rut: rutEmpresa,
        email: userEmail,
        password: userPass,
      });
      setEmpresa("");
      setRut("");
      setPassword("");
      setRegSuccess(
        res?.message ||
          "Solicitud registrada. Tu cuenta quedó pendiente de aprobación por el administrador antes del primer ingreso."
      );
    } catch (error: any) {
      const code = error?.code || "";
      const msg = error?.message || "Error al registrar la empresa.";

      if (code === "PASSWORD_DEBIL") {
        setFieldErrors({ rPassword: "Mínimo 8 caracteres, 1 mayúscula y 1 número." });
        setErr("La contraseña es muy débil. Debe incluir mínimo 8 caracteres, 1 mayúscula y 1 número.");
      } else if (code === "RUT_INVALIDO") {
        setFieldErrors({ rut: "RUT inválido o dígito verificador erróneo." });
        setErr("El RUT ingresado no es válido. Formato ejemplo: 76.543.210-3.");
      } else if (code === "EMAIL_EN_USO") {
        setFieldErrors({ rEmail: "Este correo electrónico ya está registrado." });
        setErr("El correo ingresado ya existe. Intenta ingresar en la pestaña 'Ingresar'.");
      } else if (code === "RUT_EN_USO") {
        setFieldErrors({ rut: "Este RUT de empresa ya está registrado." });
        setErr("El RUT ya existe registrado en el sistema.");
      } else {
        setErr(msg);
      }
    }
  };

  return (
    <>
      {/* ================= LOGIN SCREEN ================= */}
      <div id="login-screen">
        <div className="lcard">
          <div className="llogo" onClick={() => router.push("/")} style={{ cursor: "pointer" }}>
            <img
              src="/acredittia-mark.svg"
              alt=""
              style={{ width: 26, height: 24 } as any}
            />
            <span className="lwm">
              ACREDIT<span className="lcyan">TIA</span>
            </span>
          </div>
          <p className="lsub">IA + Minería · Plataforma de Acreditación</p>
          <div className="ltab">
            <button
              id="tab-login"
              className={tab === "login" ? "on" : ""}
              disabled={loading}
              onClick={() => cambiarTab("login")}
            >
              Ingresar
            </button>
            <button
              id="tab-register"
              className={tab === "register" ? "on" : ""}
              disabled={loading}
              onClick={() => cambiarTab("register")}
            >
              Registrar empresa
            </button>
          </div>

          {/* LOGIN FORM */}
          <form
            id="lform-login"
            className={`lform ${tab === "login" ? "active" : ""}`}
            onSubmit={handleLogin}
          >
            <input
              id="l-email"
              disabled={loading}
              className="linput"
              style={getInputStyle("lEmail")}
              type="email"
              placeholder="Correo electrónico"
              autoComplete="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                clearFieldError("lEmail");
              }}
            />
            {fieldErrors.lEmail && (
              <div style={{ color: "#EF4444", fontSize: "0.8rem", marginTop: "-6px", marginBottom: "10px", fontWeight: 500 }} className="flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.lEmail}</span>
              </div>
            )}

            <input
              id="l-pass"
              disabled={loading}
              className="linput"
              style={getInputStyle("lPassword")}
              type="password"
              placeholder="Contraseña"
              autoComplete="current-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                clearFieldError("lPassword");
              }}
            />
            {fieldErrors.lPassword && (
              <div style={{ color: "#EF4444", fontSize: "0.8rem", marginTop: "-6px", marginBottom: "10px", fontWeight: 500 }} className="flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.lPassword}</span>
              </div>
            )}

            <button className="lbtn" type="submit" id="l-btn" disabled={loading}>
              {loading ? "Ingresando…" : "Ingresar a la plataforma →"}
            </button>
            <button type="button" disabled={loading} onClick={() => cambiarTab("forgot")} className="mt-3 text-sm font-medium underline">
              ¿Olvidaste tu contraseña?
            </button>
            {aviso && tab === "login" && <p role="status" className="mt-3 text-sm">{aviso}</p>}

            {err && tab === "login" && (
              <p className="lerr" id="l-err" role="alert" style={{ marginTop: "12px" }}>
                {err}
              </p>
            )}
            {DEMO_ENABLED && DEMO_PASSWORD && (
              <div className="ldemo space-y-2">
                <p>¿Quieres probar la plataforma? Ingresa con la cuenta Demo preconfigurada:</p>
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => {
                    setEmail(DEMO_EMAIL);
                    setPassword(DEMO_PASSWORD);
                    handleLogin(undefined, { email: DEMO_EMAIL, password: DEMO_PASSWORD });
                  }}
                  className="w-full py-2.5 px-3 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl text-xs transition-colors flex items-center justify-center gap-2 shadow-sm cursor-pointer mt-2"
                >
                  <PlatformIcon name="zap" className="w-4 h-4 shrink-0" /> Ingresar como Demo ({DEMO_EMAIL})
                </button>
              </div>
            )}
          </form>

          {(tab === "forgot" || tab === "reset") && (
            <form className="lform active" onSubmit={handleRecuperar} aria-busy={loading}>
              <h1 className="mb-3 font-bold">
                {tab === "forgot" ? "Recuperar contraseña" : "Restablecer contraseña"}
              </h1>
              {aviso && <p role="status" className="mb-3 text-sm">{aviso}</p>}
              {tab === "forgot" ? (
                <>
                  <label htmlFor="rec-email" className="text-sm">Correo electrónico</label>
                  <input id="rec-email" className="linput" type="email" autoComplete="email" required disabled={loading}
                    value={email} onChange={(e) => setEmail(e.target.value)} />
                </>
              ) : (
                <>
                  <label htmlFor="rec-token" className="text-sm">Enlace o código de recuperación del correo</label>
                  <input id="rec-token" className="linput" type="password" autoComplete="off" required disabled={loading}
                    value={resetToken} onChange={(e) => setResetToken(e.target.value)} />
                  <label htmlFor="rec-password" className="text-sm">Nueva contraseña</label>
                  <input id="rec-password" className="linput" type="password" autoComplete="new-password"
                    required minLength={8} maxLength={128} disabled={loading}
                    value={nuevaPassword} onChange={(e) => setNuevaPassword(e.target.value)} />
                </>
              )}
              {err && <p role="alert" className="lerr mb-3">{err}</p>}
              <button type="submit" className="lbtn" disabled={loading}>
                {tab === "forgot" ? "Enviar enlace" : "Guardar contraseña"}
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={() => cambiarTab(tab === "forgot" ? "reset" : "forgot")}
                className="mt-3 text-sm font-medium underline"
              >
                {tab === "forgot" ? "Ya tengo un enlace de recuperación" : "Solicitar otro enlace"}
              </button>
            </form>
          )}

          {/* REGISTER FORM */}
          <form
            id="lform-register"
            className={`lform ${tab === "register" ? "active" : ""}`}
            onSubmit={handleRegister}
          >
            <input
              id="r-empresa"
              className="linput"
              style={getInputStyle("empresa")}
              type="text"
              placeholder="Nombre de la empresa"
              value={empresa}
              onChange={(e) => {
                setEmpresa(e.target.value);
                clearFieldError("empresa");
              }}
            />
            {fieldErrors.empresa && (
              <div style={{ color: "#EF4444", fontSize: "0.8rem", marginTop: "-6px", marginBottom: "10px", fontWeight: 500 }} className="flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.empresa}</span>
              </div>
            )}

            <input
              id="r-rut"
              className="linput"
              style={getInputStyle("rut")}
              type="text"
              placeholder="RUT empresa (ej: 76.543.210-3)"
              value={rut}
              onChange={(e) => {
                setRut(e.target.value);
                clearFieldError("rut");
              }}
            />
            {fieldErrors.rut && (
              <div style={{ color: "#EF4444", fontSize: "0.8rem", marginTop: "-6px", marginBottom: "10px", fontWeight: 500 }} className="flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.rut}</span>
              </div>
            )}

            <input
              id="r-email"
              className="linput"
              style={getInputStyle("rEmail")}
              type="email"
              placeholder="Correo de contacto"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                clearFieldError("rEmail");
              }}
            />
            {fieldErrors.rEmail && (
              <div style={{ color: "#EF4444", fontSize: "0.8rem", marginTop: "-6px", marginBottom: "10px", fontWeight: 500 }} className="flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.rEmail}</span>
              </div>
            )}

            <input
              id="r-pass"
              className="linput"
              style={getInputStyle("rPassword")}
              type="password"
              placeholder="Contraseña (mínimo 8 caracteres, 1 mayúscula, 1 número)"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                clearFieldError("rPassword");
              }}
            />
            {fieldErrors.rPassword && (
              <div style={{ color: "#EF4444", fontSize: "0.8rem", marginTop: "-6px", marginBottom: "10px", fontWeight: 500 }} className="flex items-center gap-1.5">
                <PlatformIcon name="alert" className="w-3.5 h-3.5 shrink-0" />
                <span>{fieldErrors.rPassword}</span>
              </div>
            )}

            <button className="lbtn" type="submit" id="r-btn">
              Solicitar registro →
            </button>

            {regSuccess && tab === "register" && (
              <div
                id="r-success"
                role="status"
                className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900 space-y-2"
              >
                <div className="font-bold flex items-center gap-1.5">
                  <PlatformIcon name="checkCircle" className="w-4 h-4 text-emerald-600 shrink-0" />
                  <span>Solicitud recibida</span>
                </div>
                <p className="leading-relaxed">{regSuccess}</p>
                <button
                  type="button"
                  onClick={() => {
                    setRegSuccess("");
                    setErr("");
                    setTab("login");
                  }}
                  className="text-emerald-700 font-bold underline cursor-pointer"
                >
                  Ir a iniciar sesión
                </button>
              </div>
            )}

            {err && tab === "register" && (
              <p className="lerr" id="r-err" style={{ marginTop: "12px" }}>
                {err}
              </p>
            )}
          </form>

          <span
            className="lback"
            onClick={() => router.push("/")}
            style={{ cursor: "pointer" }}
          >
            ← Volver al inicio
          </span>
        </div>
      </div>
    </>
  );
}



