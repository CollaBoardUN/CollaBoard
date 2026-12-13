import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { safeNext } from "@/core/lib/safeNext";
import { getSession } from "@/server/dal";
import { AuthShell } from "../_components/AuthShell";
import { LoginForm } from "../_components/LoginForm";

export const metadata: Metadata = { title: "Iniciar sesión" };

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const params = await searchParams;
  const next = safeNext(typeof params.next === "string" ? params.next : null);
  // Si Auth no responde, se muestra igual el formulario (el error aparecerá al enviarlo).
  if (await getSession().catch(() => null)) redirect(next);
  const expired = params.reason === "expired";
  const googleError = googleMessage(typeof params.reason === "string" ? params.reason : null);

  return (
    <AuthShell heading="Iniciar sesión" subheading="Vuelve a tus tableros y sigue creando en equipo.">
      {expired && (
        <p className="notice" role="status">
          Tu sesión terminó. Inicia sesión de nuevo para continuar.
        </p>
      )}
      {googleError && (
        <p className="form-error" role="alert">
          {googleError}
        </p>
      )}
      <LoginForm next={next} />
    </AuthShell>
  );
}

/** Mensaje legible para los fallos del flujo de Google (reason del callback). */
function googleMessage(reason: string | null): string | null {
  switch (reason) {
    case "google_cancelado":
      return "Cancelaste el inicio de sesión con Google.";
    case "google_state":
      return "La sesión de Google expiró o no coincidió. Inténtalo de nuevo.";
    case "google_off":
      return "El inicio de sesión con Google no está disponible ahora mismo.";
    case "google_error":
      return "No fue posible iniciar sesión con Google. Inténtalo de nuevo.";
    default:
      return null;
  }
}
