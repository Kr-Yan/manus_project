/**
 * Builds HTTP security headers with strict dev vs production CSP separation:
 * - Production (`isProd === true`): strict `script-src 'self'` (ZERO `'unsafe-inline'`, ZERO `'unsafe-eval'`)
 *   and pure `style-src 'self'` / `font-src 'self'` (ZERO third-party origins, ZERO runtime inline style injection).
 * - Development (`isProd === false`): adds `'unsafe-inline' 'unsafe-eval'` solely for Vite HMR preamble.
 * Omits `X-Frame-Options: DENY` intentionally to preserve Manus Cloud Preview iframe compatibility.
 */
export function buildSecurityHeaders(isProd: boolean): Record<string, string> {
  const scriptSrc = isProd
    ? "script-src 'self'"
    : "script-src 'self' 'unsafe-inline' 'unsafe-eval'";
  const styleSrc = isProd
    ? "style-src 'self'"
    : "style-src 'self' 'unsafe-inline'";
  const connectSrc = isProd ? "connect-src 'self'" : "connect-src 'self' ws: wss:";
  return {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": [
      "default-src 'self'",
      scriptSrc,
      styleSrc,
      "font-src 'self'",
      connectSrc,
      "img-src 'self' data:",
      "object-src 'none'",
      "base-uri 'self'",
    ].join("; "),
  };
}
