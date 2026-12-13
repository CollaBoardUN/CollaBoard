"use server";

/**
 * Inicio de sesión con Google (Server Action).
 *
 * El flujo se coordina del lado del servidor para conservar el modelo de sesión
 * de la web: el JWT termina en una cookie HttpOnly y nunca pasa por el JavaScript
 * del navegador.
 *
 *   1. start: genera un `state` aleatorio, lo guarda en una cookie HttpOnly y
 *      pide a Auth (Go) la URL de consentimiento; redirige el navegador a Google.
 *   2. Google vuelve a /auth/google/callback (Route Handler), que valida el state
 *      contra la cookie, canjea el `code` por una sesión y escribe la cookie.
 */
import { randomBytes } from "node:crypto";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { safeNext } from "@/core/lib/safeNext";
import { GatewayError, gatewayJson } from "@/server/gateway";
import { currentRequestId } from "@/server/requestId";
import { serverConfig } from "@/server/config";

export const GOOGLE_STATE_COOKIE = "cb_google_state";
export const GOOGLE_NEXT_COOKIE = "cb_google_next";

export async function startGoogleLogin(form: FormData): Promise<void> {
  const next = safeNext(typeof form.get("next") === "string" ? (form.get("next") as string) : null);

  // state = valor aleatorio opaco; se compara en el callback para frenar CSRF.
  const state = randomBytes(32).toString("base64url");

  let authURL: string;
  try {
    const res = await gatewayJson<{ auth_url: string }>(
      `/api/auth/google/url?state=${encodeURIComponent(state)}`,
      { requestId: await currentRequestId() },
    );
    authURL = res.auth_url;
  } catch (error) {
    // Si Google no está habilitado en Auth, vuelve al login con un aviso.
    const reason = error instanceof GatewayError && error.status === 404 ? "google_off" : "google_error";
    redirect(`/login?reason=${reason}`);
  }

  const store = await cookies();
  const common = {
    httpOnly: true as const,
    sameSite: "lax" as const,
    secure: serverConfig.cookieSecure,
    path: "/auth/google",
    maxAge: 600,
  };
  store.set({ name: GOOGLE_STATE_COOKIE, value: state, ...common });
  store.set({ name: GOOGLE_NEXT_COOKIE, value: next, ...common });

  redirect(authURL);
}
