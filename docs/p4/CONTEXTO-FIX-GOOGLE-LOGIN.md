# Contexto: arreglo del inicio de sesión con Google (OAuth 2.0 / OIDC)

**Fecha:** 15/12/2026
**Rama de origen:** `p4/pruebas-finales`
**Rama nueva propuesta:** `google` (solo con los cambios de Google)
**Estado final:** login con Google funcionando de punta a punta (exchange HTTP 200, ~840 ms reales contra Google).

---

## 1. Resumen ejecutivo

El inicio de sesión con Google estaba implementado en `p4/pruebas-finales` (backend Go + web-ssr), pero **no funcionaba end-to-end**. Al intentarlo, el navegador terminaba en errores sucesivos (404, `0.0.0.0:3000`, "No fue posible iniciar sesión con Google").

Se encontraron y corrigieron **cinco problemas** en distintas capas de la cadena OAuth. Tras los cinco arreglos, el flujo completo funciona: Google autentica → callback → canje del `code` → cookies de sesión → usuario logueado.

El flujo real de Google en este sistema es:

```
Navegador → /login → "Continuar con Google"
  → web-ssr pide a Auth la URL de consentimiento (GET /api/auth/google/url)
  → Navegador va a accounts.google.com, el usuario acepta
  → Google redirige el navegador a /auth/google/callback?code&state
  → web-ssr (Route Handler) valida el state y canjea el code (POST /api/auth/google/exchange)
  → Auth (Go) canjea el code con oauth2.googleapis.com y devuelve tokens
  → web-ssr escribe cookies HttpOnly de sesión y redirige a la app
```

---

## 2. Los cinco problemas y sus arreglos

### Fix 1 — `.env`: `GOOGLE_REDIRECT_URL` con `/api/` de más
- **Síntoma:** el redirect no coincidía con la ruta real del callback.
- **Causa:** `GOOGLE_REDIRECT_URL=https://localhost:8443/api/auth/google/callback`. El callback real (web-ssr, vía gateway/reverse-proxy) está en `/auth/google/callback`, **sin** `/api/`.
- **Arreglo:** `GOOGLE_REDIRECT_URL=https://localhost:8443/auth/google/callback`
- **Archivo:** `.env` (local, no versionado).
- **Nota:** este valor debe coincidir **exactamente** con el *Authorized redirect URI* registrado en Google Cloud Console.

### Fix 2 — `gateway`: `$is_args$args` duplicaba el query string
- **Síntoma:** `GET /api/auth/google/url?state=...` devolvía 404 "Ruta no encontrada" (pero sin query daba 400 "Falta el parámetro state", es decir, la ruta sí existía).
- **Causa:** el `rewrite` de la regla Google añadía `$is_args$args` manualmente, pero con `proxy_pass http://$variable;` (upstream por variable) Nginx ya reenvía el query. El resultado era un path mal formado que el auth-api no reconocía → 404. La regla de login (un segmento) no tenía ese `$is_args$args` y por eso sí funcionaba.
- **Arreglo:** quitar `$is_args$args` del `rewrite` de la regla Google, igualándola a la regla de login.
- **Archivo:** `gateway/templates/snippets/api-routes.conf.template`
  ```nginx
  # Antes:
  rewrite ^ ${AUTH_API_PATH_PREFIX}/google/$google_action$is_args$args break;
  # Después:
  rewrite ^ ${AUTH_API_PATH_PREFIX}/google/$google_action break;
  ```
- **Requiere:** reconstruir la imagen del gateway (`docker compose build gateway`), porque las plantillas se copian dentro de la imagen en el build.

### Fix 3 — `reverse-proxy`: faltaba la ruta del callback
- **Síntoma:** Google redirigía el navegador a `/auth/google/callback?...` y el borde devolvía 404.
- **Causa:** la regla del callback de Google existía en el `web-routes.conf` del **gateway interno**, pero **no** en el del **reverse-proxy** (el borde público en `:8443`). El reverse-proxy solo reenvía `/api/*` y `/ws/*` al gateway; `/auth/google/callback` no empieza por `/api/`, así que no llegaba al gateway y el reverse-proxy no tenía esa ruta → 404 del borde.
- **Arreglo:** añadir la regla `location = /auth/google/callback` en la plantilla del reverse-proxy, enrutando a web-ssr (mismo patrón que el gateway).
- **Archivo:** `reverse-proxy/templates/snippets/web-routes.conf.template`
  ```nginx
  location = /auth/google/callback {
    limit_req zone=web burst=${RATE_LIMIT_WEB_BURST} nodelay;
    limit_except GET { deny all; }
    client_max_body_size 1k;
    include /etc/nginx/snippets/proxy-common.conf;
    proxy_pass http://$web_upstream;
  }
  ```
- **Requiere:** reconstruir la imagen del reverse-proxy.

### Fix 4 — `web-ssr`: redirección a `0.0.0.0:3000` en vez del origen público
- **Síntoma:** tras procesar el callback, el navegador recibía `Location: https://0.0.0.0:3000/...` → "Firefox can't connect to 0.0.0.0:3000".
- **Causa:** el Route Handler del callback construía las redirecciones con `new URL(..., url.origin)`. Detrás del gateway (TLS terminado en Nginx), `url.origin` es el origen **interno** de Next (`http://0.0.0.0:3000`), no el público.
- **Arreglo:** usar la utilidad existente del proyecto `publicOrigin(headers, url)` (de `@/server/bffPolicy`), que resuelve el origen a partir de `x-forwarded-host`/`x-forwarded-proto` que el reverse-proxy ya reenvía. Otros route handlers (session logout, bff) ya la usaban; el callback de Google era el único que se la saltó.
- **Archivo:** `web-ssr/src/app/auth/google/callback/route.ts`
  - Import añadido: `import { publicOrigin } from "@/server/bffPolicy";`
  - `const origin = publicOrigin(request.headers, request.url);`
  - Las dos `NextResponse.redirect(new URL(..., url.origin), 303)` pasan a usar `origin`.
- **Requiere:** reconstruir la imagen de web-ssr (Next compila en el build).

### Fix 5 — red: `auth-api` sin salida a Internet para el canje con Google
- **Síntoma:** `POST /api/auth/google/exchange` devolvía 502 en ~2 ms (demasiado rápido para haber contactado a Google).
- **Causa:** por la segmentación S3, `auth-api` estaba solo en redes `internal: true` (`app`, `net-user`), **sin salida a Internet**. No podía resolver ni alcanzar `oauth2.googleapis.com` (`wget: bad address`). El canje OAuth requiere que auth-api llame a Google del lado servidor.
- **Arreglo (decisión de equipo):** conectar `auth-api` también a la red `edge` (la única con salida), **solo** para habilitar la conexión con Google. El resto de la segmentación S3 se mantiene: las demás APIs siguen sin salida a Internet.
- **Archivo:** `docker-compose.yml`, servicio `auth-api`:
  ```yaml
  networks: [app, net-user, edge]
  ```
- **Requiere:** recrear el contenedor auth-api.
- **Verificación:** tras el cambio, el exchange pasó de 502 a **200** (`rt=0.837s`, tiempo real de contactar a Google).

---

## 3. Matiz de seguridad (importante para la sustentación S3)

La decisión de poner `auth-api` en `edge` es defendible, pero hay que explicarla con precisión:

- A nivel de **red Docker**, conectar auth-api a `edge` le da salida a Internet **sin filtrar el destino** — Docker no limita a "solo Google".
- Lo que garantiza que auth-api **solo** hable con Google es el **código de aplicación**: el cliente OAuth (`authentication-module/internal/googleoauth`) únicamente contacta `accounts.google.com`, `oauth2.googleapis.com` y `openidconnect.googleapis.com`.
- **Impacto en S3:** el escenario S3 verifica que los servicios internos no tienen salida a Internet. Con este cambio, `auth-api` sí la tiene. Si la matriz de S3 lo cuenta como "sin egreso", esa comprobación cambiará para auth-api. Hay que actualizar la matriz esperada de S3 para reflejar que auth-api tiene egreso **justificado** por OAuth.
- **Mejora futura (vía limpia):** un proxy de egreso con lista blanca (p. ej. el reverse-proxy o un forward-proxy dedicado que solo permita `*.googleapis.com`), de modo que la restricción a "solo Google" se imponga a nivel de red y no solo de aplicación.

---

## 4. Archivos tocados (resumen)

| Archivo | Cambio | Requiere rebuild |
|---|---|---|
| `.env` | quitar `/api/` del redirect URL | no (recrear servicios que lo leen) |
| `gateway/templates/snippets/api-routes.conf.template` | quitar `$is_args$args` de la regla Google | sí (gateway) |
| `reverse-proxy/templates/snippets/web-routes.conf.template` | añadir `location = /auth/google/callback` | sí (reverse-proxy) |
| `web-ssr/src/app/auth/google/callback/route.ts` | usar `publicOrigin()` en vez de `url.origin` | sí (web-ssr) |
| `docker-compose.yml` | `auth-api` añade la red `edge` | no (recrear auth-api) |

---

## 5. Cómo levantar y probar (reproducible)

Requisitos: Docker Desktop, `.env` con `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` y `GOOGLE_REDIRECT_URL=https://localhost:8443/auth/google/callback`; ese mismo URI registrado en Google Cloud Console.

```powershell
# Desde la raíz del repo. Reconstruir las tres imágenes afectadas y levantar todo.
docker compose --env-file .env -f docker-compose.yml -f notifications-module/compose.gateway.yml `
  build gateway reverse-proxy web-ssr
docker compose --env-file .env -f docker-compose.yml -f notifications-module/compose.gateway.yml `
  up -d --wait
```

Prueba en el navegador:
1. `https://localhost:8443/login` (aceptar el aviso del certificado de desarrollo autofirmado).
2. "Continuar con Google" → elegir cuenta.
3. Vuelve logueado a CollaBoard.

Verificación por logs (el exchange debe dar 200, no 502):
```powershell
docker logs collaboard-gateway-1 2>&1 | Select-String "exchange"
# Esperado: "POST /auth/google/exchange" 200 ... us=200 rt=~0.8
```

---

## 6. Notas de entorno (este PC)

- `git` **no está en el PATH**; se usa GitHub Desktop para ramas/commits. La credencial de GitHub vive en el Administrador de Credenciales de Windows (cuenta `Gylg4m3sh`), no en una variable de entorno.
- Existe `GITHUB_PAT` como variable de entorno (placeholder de 17 chars, para el MCP de GitHub de Kiro); **no** es la credencial que usa git para push.
- Las imágenes base de .NET (`mcr.microsoft.com`) a veces fallan por DNS; por eso se levanta con imágenes ya construidas y se reconstruyen solo los servicios afectados (gateway, reverse-proxy, web-ssr — ninguno es .NET).

---

## 7. Pendiente / decisiones para el equipo

- **Actualizar la matriz esperada de S3** para reflejar que `auth-api` tiene egreso a Internet justificado por OAuth, o implementar el proxy de egreso con lista blanca.
- Decidir si estos cinco cambios se integran a `main` / rama de entrega, o quedan en la rama `google`.
- El Fix 2 (`$is_args$args`) y el Fix 3 (callback en reverse-proxy) son bugs reales que afectarían a cualquiera que levante el stack con Google; conviene integrarlos aunque no se use Google, porque las plantillas quedan correctas.
