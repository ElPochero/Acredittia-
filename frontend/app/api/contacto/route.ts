import { NextRequest, NextResponse } from "next/server";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function resolverContactoBackendUrl(): string {
  const base = (
    process.env.NEXT_INTERNAL_API_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000"
  ).replace(/\/+$/, "");
  return base.endsWith("/api/v1") ? `${base}/contacto` : `${base}/api/v1/contacto`;
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json().catch(() => null);

    if (!body || typeof body !== "object") {
      return NextResponse.json(
        { ok: false, error: "Formato de solicitud no válido." },
        { status: 400 }
      );
    }

    const { nombre, apellido, email, empresa, mensaje, _honey } = body;

    if (_honey && String(_honey).trim().length > 0) {
      return NextResponse.json({
        ok: true,
        message: "¡Gracias! Recibimos tu mensaje y te contactaremos pronto.",
      });
    }

    const cleanNombre = typeof nombre === "string" ? nombre.trim() : "";
    const cleanApellido = typeof apellido === "string" ? apellido.trim() : "";
    const cleanEmail = typeof email === "string" ? email.trim() : "";
    const cleanEmpresa = typeof empresa === "string" ? empresa.trim() : "";
    const cleanMensaje = typeof mensaje === "string" ? mensaje.trim() : "";

    if (!cleanNombre || !cleanEmail || !cleanMensaje) {
      return NextResponse.json(
        { ok: false, error: "Completa tu nombre, email y mensaje." },
        { status: 400 }
      );
    }

    if (!EMAIL_REGEX.test(cleanEmail)) {
      return NextResponse.json(
        { ok: false, error: "Revisa que tu email esté bien escrito." },
        { status: 400 }
      );
    }

    const targetUrl = resolverContactoBackendUrl();
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 8000);

    try {
      const forwardedFor = request.headers.get("x-forwarded-for") || "";
      const response = await fetch(targetUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
          ...(forwardedFor ? { "X-Forwarded-For": forwardedFor } : {}),
        },
        body: JSON.stringify({
          nombre: cleanNombre,
          apellido: cleanApellido,
          email: cleanEmail,
          empresa: cleanEmpresa,
          mensaje: cleanMensaje,
          _honey: "",
        }),
        signal: controller.signal,
      });

      clearTimeout(timeoutId);

      if (response.ok) {
        return NextResponse.json({
          ok: true,
          message: "¡Gracias! Recibimos tu mensaje y te contactaremos pronto.",
        });
      }

      const resData = await response.json().catch(() => null);
      console.error("[api/contacto] Error del backend SMTP:", resData);

      return NextResponse.json(
        {
          ok: false,
          error:
            (resData && (resData.detail || resData.error)) ||
            "No pudimos enviar el mensaje. Inténtalo nuevamente o escríbenos directamente.",
        },
        { status: response.status >= 400 && response.status < 500 ? response.status : 502 }
      );
    } catch (fetchErr: unknown) {
      clearTimeout(timeoutId);
      console.error("[api/contacto] Excepción de conexión al backend:", fetchErr);

      return NextResponse.json(
        {
          ok: false,
          error: "Error de conexión al procesar el mensaje. Por favor intenta más tarde.",
        },
        { status: 504 }
      );
    }
  } catch (err: unknown) {
    console.error("[api/contacto] Error interno:", err);
    return NextResponse.json(
      { ok: false, error: "Ocurrió un error inesperado al procesar la solicitud." },
      { status: 500 }
    );
  }
}
