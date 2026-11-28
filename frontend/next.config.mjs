/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  async headers() {
    let extraApiOrigin = "";
    try {
      if (process.env.NEXT_PUBLIC_API_URL) {
        extraApiOrigin = new URL(process.env.NEXT_PUBLIC_API_URL).origin;
      }
    } catch {}
    const connectList = Array.from(new Set([
      "'self'",
      "http://localhost:8000",
      "http://localhost:8001",
      "http://127.0.0.1:8000",
      "http://127.0.0.1:8001",
      "ws://localhost:3000",
      "ws://127.0.0.1:3000",
      ...(extraApiOrigin ? [extraApiOrigin] : []),
      "https:",
      "ws:",
      "wss:",
    ])).join(" ");
    const csp = [
      "default-src 'self'",
      "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
      "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
      "img-src 'self' data: blob: https:",
      "font-src 'self' data: https://fonts.gstatic.com",
      `connect-src ${connectList}`,
      "frame-ancestors 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ].join("; ");
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: csp },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: "/admin/:view(dashboard|empresas|busqueda|salud|sistemas|auditoria)",
        destination: "/ops/:view",
      },
      {
        source: "/admin/usuarios",
        destination: "/ops/accesos",
      },
      {
        source: "/admin/metricas",
        destination: "/ops/indicadores",
      },
      {
        source: "/api/v1/:path*",
        destination: `${process.env.NEXT_INTERNAL_API_URL || "http://api:8000"}/api/v1/:path*`,
      },
    ];
  },
  async redirects() {
    return [
      { source: "/admin/plataforma", destination: "/admin/empresas", permanent: false },
      { source: "/admin/indicadores", destination: "/admin/metricas", permanent: false },
      { source: "/ops/plataforma", destination: "/admin/empresas", permanent: false },
      { source: "/ops/usuarios", destination: "/admin/usuarios", permanent: false },
      { source: "/ops/indicadores", destination: "/admin/metricas", permanent: false },
    ];
  },
};
export default nextConfig;
