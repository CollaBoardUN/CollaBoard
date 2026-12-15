## I1 — Interoperabilidad: identidad federada con Google (OAuth 2.0 / OpenID Connect)

Implementación: Stephan Garcia · Rama: `feat/google-login` (integrada en `p4/pruebas-finales`, commit `2cb22ce`) · Sección del informe: **4.4 Interoperabilidad** · Vista C&C: componente «external» **Google Identity** conectado a `auth`

> **Por qué este escenario.** Hay interoperabilidad cuando CollaBoard **intercambia información con un sistema externo**. Con el inicio de sesión con Google, en cada login el servicio `auth` habla con Google por un protocolo estándar, recibe la identidad del usuario y la convierte en una cuenta y una sesión de CollaBoard. La exportación e importación JSON Canvas sigue en el sistema como funcionalidad del usuario, pero no es el escenario de interoperabilidad: ahí solo se comparte un formato de archivo y ningún sistema externo se conecta con CollaBoard.

### 1. Escenario de interoperabilidad (6 partes) · 4.4.1

| Parte | Contenido |
|---|---|
| **Fuente** | Proveedor de identidad externo: **Google Identity** (servidor de autorización OAuth 2.0 / OpenID Connect) |
| **Estímulo** | Un usuario elige **"Continuar con Google"**. Google lo autentica y devuelve un código de autorización que CollaBoard debe canjear para obtener la identidad del usuario |
| **Artefacto** | Servicio `auth` (Go): adaptador `internal/googleoauth` y endpoints `/auth/google/url` y `/auth/google/exchange`. Lo coordina `web-ssr` (callback `/auth/google/callback`) y la cuenta queda en `user-db` |
| **Entorno** | Operación normal con TLS en el borde (S1), reverse proxy endurecido (S2), redes segmentadas (S3) y sesión JWT en cookie HttpOnly (S4) |
| **Respuesta** | `auth` canjea el código por un token en Google, lee la identidad (`sub`, `email`, `email_verified`, `name`, `picture`), la traduce al modelo de usuario de CollaBoard (crea la cuenta o la vincula a una existente) y emite **la misma sesión** que el login con contraseña. Si Google falla o la identidad no es válida, rechaza el intento sin crear ni modificar cuentas |
| **Medida** | **100 %** de las identidades válidas de Google terminan en una sesión de CollaBoard sin intervención manual. **0** cuentas duplicadas para un mismo `sub` de Google. **100 %** de los intentos inválidos se rechazan con un código explícito (correo no verificado → `403`; Google no responde o rechaza el código → `502`; `state` alterado → vuelta a `/login`). La espera a Google está acotada (10 s por llamada, 15 s en total) |

### 2. Limitación en la línea base (Prototipo 3)

- **Identidad aislada:** en el Prototipo 3 la única forma de entrar era registrarse con correo y contraseña en `auth`. CollaBoard no intercambiaba información con ningún proveedor de identidad externo.
- **Modelo cerrado:** `auth.users` exigía `password_hash` y no tenía dónde guardar un identificador externo. Una identidad de otro sistema no tenía cómo representarse.
- **Sin rutas:** no existían `/api/auth/google/*` en el gateway ni el callback en `web-ssr`.

### 3. Tácticas arquitectónicas aplicadas (Bass) · 4.4.2

| Táctica (Bass) | Categoría | Cómo se aplica en CollaBoard |
|---|---|---|
| **Orchestrate** | Manage Interfaces | La secuencia del intercambio la coordinan dos componentes. `web-ssr` genera el `state` (anti-CSRF), redirige a Google, recibe el callback, valida el `state` y pide el canje. `auth` canjea el código (`POST oauth2.googleapis.com/token`), lee la identidad (`GET openidconnect.googleapis.com/v1/userinfo`), crea o vincula la cuenta en **una transacción** de `user-db` y emite la sesión. Ni Google ni el navegador conocen los pasos internos |
| **Tailor interface** | Manage Interfaces | El adaptador `googleoauth` traduce los *claims* OIDC de Google al modelo interno (`sub` → `google_sub`, `name`, `email`, `picture` → `avatar_url`). Luego `auth` responde con **exactamente la misma sesión JWT** que `/auth/login`, así que gateway, collaboration, pizarra, chat y los demás servicios no cambiaron nada. La interfaz `googleProvider` aísla a Google del resto del código |
| **Discover service** | Locate | **No se aplica:** las URLs de Google están fijas en el adaptador (configurables solo para las pruebas) |

### 4. Patrón aplicado · 4.4.3

**Federated Identity (identidad federada) + Adapter**

- **Contexto:** CollaBoard necesita saber quién es el usuario. Google ya autentica a millones de usuarios y expone esa identidad por un estándar abierto (OAuth 2.0 Authorization Code + OpenID Connect).
- **Problema:** obligar a cada usuario a crear y recordar otra contraseña aísla al sistema. Integrarse con un proveedor externo sin un límite claro acoplaría todo el sistema a su protocolo y a su modelo de datos.
- **Solución:** se **delega la autenticación** en el proveedor externo (Federated Identity). Un único **Adapter** dentro de `auth` traduce la identidad de Google al modelo interno. Hacia adentro todo sigue igual: misma sesión, mismos tokens, mismo RBAC.
- **Cómo se traduce la identidad** (`UpsertGoogle`, una transacción):

  | Caso | Qué hace `auth` |
  |---|---|
  | Ya existe una cuenta con ese `google_sub` | Actualiza nombre y avatar y abre la sesión |
  | Existe una cuenta con el mismo correo (registro previo con contraseña) | Le vincula el `google_sub` (vinculación por correo) |
  | No existe ninguna | Crea una cuenta solo-Google (sin contraseña) |

- **Restricciones en la base de datos** (migración `00003_add_google_oauth.sql`): índice único sobre `google_sub`, para que un `sub` no quede en dos cuentas, y `CHECK` para que toda cuenta tenga contraseña, `google_sub` o ambos.
- **Dónde vive en el código:**
  - `authentication-module/internal/googleoauth/googleoauth.go`: cliente OAuth/OIDC (URL de consentimiento, canje, userinfo).
  - `authentication-module/internal/httpapi/google.go`: endpoints `/auth/google/url` y `/auth/google/exchange`.
  - `authentication-module/internal/users/repository.go` (`UpsertGoogle`) y `internal/database/migrations/00003_add_google_oauth.sql`.
  - `web-ssr/src/app/actions/google.ts` (inicio del flujo y `state`) y `web-ssr/src/app/auth/google/callback/route.ts` (callback, canje y cookies).
  - `gateway/templates/snippets/api-routes.conf.template` y `reverse-proxy/templates/snippets/web-routes.conf.template` (rutas).

**Flujo en tiempo de ejecución**

```
Browser ─► reverse-proxy ─► web-ssr ─► gateway ─► auth  GET /auth/google/url        (URL de consentimiento)
Browser ─────────────────────────────────────────────► Google                      (el usuario consiente)
Google  ─► Browser ─► reverse-proxy ─► web-ssr  /auth/google/callback?code&state    (valida state)
web-ssr ─► gateway ─► auth  POST /auth/google/exchange {code}
                      auth ─HTTPS─► Google  POST /token        (código → access token)
                      auth ─HTTPS─► Google  GET  /userinfo     (identidad OIDC)
                      auth ─► user-db  UpsertGoogle (1 transacción)
web-ssr ◄─ sesión JWT ─ auth ;  web-ssr escribe cookies HttpOnly y redirige al tablero
```

### 5. Decisiones y alternativas

| Decisión | Alternativas descartadas y por qué |
|---|---|
| **OAuth 2.0 Authorization Code + OpenID Connect** | *Implicit flow:* el token viajaría en la URL y llegaría al JavaScript. *Protocolo propio de Google:* no es estándar, y cambiar de proveedor obligaría a reescribir el adaptador |
| **El canje lo hace `auth` (servidor), no el navegador** | *Canje en el navegador:* expondría el `client_secret` y el token de Google. Así el secreto solo vive en `auth` |
| **El callback lo recibe `web-ssr`** | *Callback en `auth`:* `auth` tendría que fijar cookies y redirigir navegadores. Con `web-ssr` la sesión termina en una cookie HttpOnly, igual que el login con contraseña (S4) |
| **`auth` emite su propia sesión JWT** | *Usar el token de Google en todo el sistema:* cada servicio tendría que validar tokens de Google y quedaría acoplado al proveedor |
| **Vincular por `sub` y, si no existe, por correo verificado** | *Vincular solo por correo:* el correo puede cambiar y el `sub` no. *No vincular:* un usuario con contraseña tendría dos cuentas. Por eso se exige `email_verified` |

### 6. Verificación · 4.4.4

Las pruebas usan un **Google simulado** (`httptest`), así que corren sin salir a internet ni usar credenciales reales:

```bash
cd authentication-module
go test ./internal/googleoauth/ ./internal/httpapi/ -run 'Google|Exchange|AuthCodeURL' -v
```

| Prueba | Qué comprueba del escenario | Resultado |
|---|---|---|
| `TestAuthCodeURL` | URL de consentimiento con `response_type=code`, `scope=openid email profile` y `state` | ⏳ por correr |
| `TestExchangeHappyPath` | Canje del código por token y lectura de la identidad en userinfo | ⏳ por correr |
| `TestExchangeTokenError` | Google rechaza el código → error, sin identidad | ⏳ por correr |
| `TestGoogleURLReturnsConsentURL` / `TestGoogleURLRequiresState` | El endpoint devuelve la URL; sin `state` → `400` | ⏳ por correr |
| `TestGoogleExchangeCreatesAccount` | Identidad nueva → cuenta creada y sesión emitida | ⏳ por correr |
| `TestGoogleExchangeLinksExistingAccount` | Mismo correo que una cuenta con contraseña → se vincula, no se duplica | ⏳ por correr |
| `TestGoogleExchangeRejectsUnverifiedEmail` | `email_verified=false` → `403` | ⏳ por correr |
| `TestGoogleDisabledReturns404` | Sin credenciales configuradas → `404`, el resto del login sigue igual | ⏳ por correr |
| **En vivo** (cuenta real de Google, stack completo) | Clic en "Continuar con Google" → tablero con sesión; segundo login → misma cuenta | ⏳ por correr (anotar el tiempo de clic a tablero) |

**Regresión de seguridad.** La regresión S1–S5 del 13-dic (**125/125 OK**, sobre R1 + R3 + lecturas en el standby) se corrió con `feat/google-login` ya integrada en la rama. Esa regresión no ejercita el flujo de Google en sí, pero confirma que integrarlo no rompió los controles existentes.

### 7. Preguntas clave para sustentación

1. **¿Por qué esto es interoperabilidad y no solo una funcionalidad de login?** Porque en cada inicio de sesión CollaBoard intercambia información con significado (la identidad del usuario) con un sistema independiente, por un estándar abierto, y la usa en su propio modelo. Si Google no responde, ese camino falla, así que es una dependencia real en tiempo de ejecución.
2. **¿Qué pasa si Google se cae?** El canje responde `502` y no se crea ni modifica ninguna cuenta. El login con correo y contraseña sigue funcionando porque no depende de Google.
3. **¿El resto de servicios sabe que el usuario entró con Google?** No. `auth` emite la misma sesión JWT que con contraseña (*Tailor interface*), así que gateway, collaboration, pizarra y chat no cambiaron.
4. **¿Cómo evitan que alguien suplante el callback?** El `state` se genera en `web-ssr`, viaja a Google y vuelve. Se compara en tiempo constante contra una cookie de un solo uso, y si no coincide se descarta el intento. El `client_secret` nunca sale de `auth`.
5. **¿Por qué no hay *Discover service*?** Porque las URLs de Google están fijas en el adaptador. Se podría agregar leyendo el documento de descubrimiento de OIDC (`/.well-known/openid-configuration`), pero no se implementó.
