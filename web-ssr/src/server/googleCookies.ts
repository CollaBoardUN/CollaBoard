import "server-only";

/**
 * Nombres de las cookies de un solo uso del flujo de Google (state + destino).
 *
 * Viven aquí, fuera del archivo "use server" de las Server Actions, porque un
 * módulo "use server" solo puede exportar funciones async; exportar constantes
 * desde él rompe el build de Next.js.
 */
export const GOOGLE_STATE_COOKIE = "cb_google_state";
export const GOOGLE_NEXT_COOKIE = "cb_google_next";
