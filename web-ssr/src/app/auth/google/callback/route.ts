import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { safeNext } from "@/core/lib/safeNext";
import { publicOrigin } from "@/server/bffPolicy";
import { GOOGLE_NEXT_COOKIE, GOOGLE_STATE_COOKIE } from "@/server/googleCookies";
import { gatewayJson } from "@/server/gateway";
import { currentRequestId } from "@/server/requestId";
import { writeRefreshCookie, writeSessionCookie } from "@/server/session";

/**
 * Callback de Google (OAuth 2.0 Authorization Code). Lo recibe la web, no Auth:
 * así la sesión termina en una cookie HttpOnly y el token nunca llega al JS.
 *
 *   1. Valida el `state` del query contra la cookie (anti-CSRF).
 *   2. Canjea el `code` en Auth (Go) por una sesión (POST /api/auth/google/exchange).
 *   3. Escribe las cookies de sesión y refresh, y redirige a la página destino.
 */
export async function GET(request: NextRequest): Promise<NextResponse> {
  const url = request.nextUrl;
  // Detrás del borde, url.origin es el origen interno de Next (http://0.0.0.0:3000):
  // las redirecciones usan el origen público (X-Forwarded-Host/Proto del reverse-proxy).
  const origin = publicOrigin(request.headers, request.url);
  const store = await cookies();

  const next = safeNext(store.get(GOOGLE_NEXT_COOKIE)?.value ?? null);
  const savedState = store.get(GOOGLE_STATE_COOKIE)?.value ?? "";

  // Las cookies del flujo son de un solo uso: se limpian pase lo que pase.
  // Todas las mutaciones pasan por el store de next/headers para que viajen en la respuesta.
  const clearFlowCookies = () => {
    store.set({ name: GOOGLE_STATE_COOKIE, value: "", path: "/auth/google", maxAge: 0 });
    store.set({ name: GOOGLE_NEXT_COOKIE, value: "", path: "/auth/google", maxAge: 0 });
  };
  const back = (reason: string) => {
    clearFlowCookies();
    const res = NextResponse.redirect(new URL(`/login?reason=${reason}`, origin), 303);
    res.headers.set("Cache-Control", "no-store");
    return res;
  };

  if (url.searchParams.get("error")) return back("google_cancelado");

  const state = url.searchParams.get("state") ?? "";
  const code = url.searchParams.get("code") ?? "";
  if (!savedState || !state || !timingSafeEqual(savedState, state)) return back("google_state");
  if (!code) return back("google_error");

  let session: { access_token: string; refresh_token: string };
  try {
    session = await gatewayJson<{ access_token: string; refresh_token: string }>(
      "/api/auth/google/exchange",
      { method: "POST", body: { code }, requestId: await currentRequestId() },
    );
  } catch {
    return back("google_error");
  }

  try {
    await writeRefreshCookie(session.refresh_token);
    await writeSessionCookie(session.access_token);
  } catch {
    return back("google_error");
  }

  clearFlowCookies();
  const res = NextResponse.redirect(new URL(next, origin), 303);
  res.headers.set("Cache-Control", "no-store");
  return res;
}

/** Comparación en tiempo constante para no filtrar el state por timing. */
function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}
