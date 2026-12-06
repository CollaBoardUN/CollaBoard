# Cambios en las vistas: escenario P1 (Load Balancer de `collaboration-api`)

**Responsable:** Juan Sebastián Leguizamón Silva · **Rama:** `p4/p1-load-balancer` (sobre la de R4) · **ADR:** [0022](../../adr/0022-load-balancer-escalado-horizontal.md) · **Fragmento:** [`P1-load-balancer.md`](../fragmentos/P1-load-balancer.md)

Las vistas parten de los maestros de `docs/diagramas_p3/` (`VistaC&C.drawio`,
`vista-despliegue.drawio`, `Diagramacapas.drawio`, `Diagramadecomposicion.drawio`) y
solo cambian lo que P1 introduce. Paleta en negro, blanco y gris, la de los maestros: los
cambios de P1 se identifican por lo que se lista aquí y por los `id` de celda que
empiezan por `p1-`.

## Archivos

| Archivo | Vista | Cambio |
|---|---|---|
| [`vista-cc.P4-P1.drawio`](vista-cc.P4-P1.drawio) | Componentes y conectores | `collaboration` ×3 (pila); `reverse-proxy` y `gateway` separados |
| [`vista-despliegue.P4-P1.drawio`](vista-despliegue.P4-P1.drawio) | Despliegue | `collaboration` ×3; `reverse-proxy` y `gateway` separados; `pixels-ui` en `app` |
| [`vista-capas.P4-P1.drawio`](vista-capas.P4-P1.drawio) | Capas | `collaboration` ×N; `gateway` como balanceador; `routing` en Controller |
| — | Descomposición | Sin cambios |
| [`secuencia-P1-load-balancer.drawio`](secuencia-P1-load-balancer.drawio) | Secuencia (nueva) | Lectura balanceada, retiro pasivo de una réplica, outbox con `SKIP LOCKED` |

## Resumen para integrar en las vistas finales

1. `collaboration` pasa a tener **N réplicas idénticas** (N = 3 en el banco), dibujadas como
   una pila del mismo elemento, no como componentes distintos.
2. El balanceo lo hace el **`gateway`** que ya existía (upstream `collaboration_pool`,
   `least_conn`); no aparece ningún componente ni contenedor nuevo de balanceo.
3. **No hay conectores nuevos.** Los que llegan a `collaboration` y salen de ella (REST
   desde `gateway`, `pizarra` y `chat`; `DB_connector` a `board-db`) son los
   mismos; ahora cada uno llega a cualquiera de las réplicas.
4. En C&C, despliegue y capas, `reverse-proxy` y `gateway` aparecen separados, como en el
   `docker-compose.yml` actual (commit `68c3f90`). Es una corrección de la línea base,
   ajena a P1 pero necesaria para dibujar bien el balanceador (§1, §2 y §3).

---

## 1. Componentes y conectores (`vista-cc.P4-P1.drawio`)

**Qué cambió**

- Celda `cc-10`: la etiqueta pasa de `collaboration` a **`collaboration ×3`**
  (`Python / FastAPI`).
- Se añadieron dos rectángulos vacíos detrás de `cc-10` (`p1-cc-collab-r2` y
  `p1-cc-collab-r3`, desplazados 6 y 12 px) para dibujarlo como una pila de réplicas.
- Nombre de la página: `C&C P4 · P1 (Load Balancer)`.

**Corrección de la línea base: `reverse-proxy` y `gateway` son dos componentes**

El maestro dibujaba un solo componente `gateway` (`Reverse Proxy + API Gateway`). Desde el
commit `68c3f90` son dos contenedores con responsabilidades distintas, y los conectores
salen de la configuración de cada uno:

| Conector | Protocolo | Origen en la configuración |
|---|---|---|
| Browser → `reverse-proxy` | HTTPS / WSS | puertos 8088/8443 publicados por `reverse-proxy`; incluye las llamadas de las SPA ya cargadas en el navegador |
| `reverse-proxy` → `gateway` | HTTP + WS | `/api/*` y `/ws/*` (`reverse-proxy/templates/snippets/api-gateway-proxy.conf.template`) |
| `reverse-proxy` → `web-ssr` | HTTP | páginas, BFF y estáticos (`reverse-proxy/.../web-routes.conf.template`) |
| `reverse-proxy` → `pixels-ui` | HTTP | `/pixels/*` (mismo archivo) |
| `web-ssr` → `gateway` | HTTP/REST | `GATEWAY_INTERNAL_URL` = `http://gateway:8081` |
| `gateway` → servicios | sin cambios | `gateway/templates/snippets/api-routes.conf.template` |

Celdas: `p1-cc-rp` (componente `reverse-proxy`), `p1-cc-rpgw-*` (conector
`reverse-proxy` → `gateway`). `cc-6` pasa a `gateway · API Gateway + Load Balancer · Nginx`.
`web-ssr` (`cc-5`) y `pixels-ui` (`cc-7`) se movieron a la izquierda para que sus
conectores lleguen en línea recta a `reverse-proxy` y, en el caso de `web-ssr`, también a
`gateway`. Ya no hay conectores de `gateway` a `web-ssr` ni a `pixels-ui`: el `gateway` solo
enruta APIs (su archivo `web-routes.conf.template` existe, pero `default.conf` no lo
incluye).

**Se quitó el ciclo `reverse-proxy` ↔ `pixels-ui`.** El maestro tenía también
`pixels-ui` → `gateway` (HTTPS + WSS), que al separar los componentes quedaba como
`pixels-ui` → `reverse-proxy`: un ciclo con `reverse-proxy` → `pixels-ui`. Ese conector
no existe en ejecución. El contenedor `pixels-ui` es un Nginx que solo sirve los archivos
estáticos de la SPA (`pixels-module/pixel-frontend/nginx.conf` no tiene `proxy_pass`), y
las llamadas a `https://localhost:8443` (`VITE_BACKEND_HTTP_URL` / `VITE_BACKEND_WS_URL`)
las hace el código de la SPA ya descargado en el navegador. Ese tráfico es el conector
Browser → `reverse-proxy` (HTTPS / WSS). Por eso se eliminaron las celdas `cc-26` a `cc-29`
y queda un solo conector, `reverse-proxy` → `pixels-ui` (HTTP). Con `web-ssr` no hay
ciclo: `reverse-proxy` → `web-ssr` → `gateway` es un camino en una sola dirección, y
`web-ssr` sí llama al `gateway` desde el servidor (SSR).

**Qué no cambió y por qué**

- **Ningún componente nuevo por P1.** Las réplicas son instancias del mismo componente con el
  mismo código, la misma interfaz y los mismos conectores. Dibujarlas como tres
  componentes sugeriría responsabilidades distintas.
- **El balanceador no es un componente aparte:** es configuración del `gateway`
  (`gateway/templates/05-upstreams.conf.template`).
- **Ningún conector nuevo por P1.** La vista solo muestra conectores de capa 7. El de
  `gateway` → `collaboration` sigue siendo HTTP/REST; lo que cambia es que llega a una
  de N réplicas.
- **El outbox no aparece:** es un mecanismo interno de `collaboration` (una tabla en
  `board-db` y un despachador en el mismo proceso). P1 no cambia a quién le entrega ni el
  protocolo; solo garantiza que con N réplicas cada evento se entregue una vez.

## 2. Despliegue (`vista-despliegue.P4-P1.drawio`)

**Cambios de P1**

- **`collaboration` ×3.** Dos entornos de ejecución vacíos (`p1-collab-r2` y
  `p1-collab-r3`) detrás del original (`despliegue-s1-30`), con la etiqueta
  `Python / FastAPI (collaboration) ×3`. Las réplicas comparten artefacto, puerto (8000)
  y redes (`app` · `net-board`), como hace `docker compose up --scale collaboration-api=3`.
- **`gateway` como balanceador.** Nueva fila `p1-gateway-*`, con el artefacto
  `gateway · API Gateway + Load Balancer` en `Nginx Alpine (gateway)`, puerto 80 y la red
  `app`.
- En la nota de convenciones (`despliegue-s1-117`), `collaboration ×3` en `app` y
  `net-board`, y la definición de «×3».

**Correcciones de la línea base (el maestro no coincidía con `docker-compose.yml`)**

- **`reverse-proxy` y `gateway` son dos contenedores** (commit `68c3f90`). La fila que en
  el maestro era `gateway` pasa a ser `reverse-proxy`: está en `edge` y `app`, publica
  8088 y 8443 y termina TLS en 443. El `gateway` queda solo en `app`. Sin esta corrección
  el balanceador quedaría dibujado en la red pública, y no lo está.
- **`pixels-ui` está en `app`, no en `edge`.** Su fila pasa a la columna de `app`; se
  quitaron el recuadro `net-edge-px` y la frase «pixels-ui está en edge y no publica
  ningún puerto».
- La nota lateral (`note-tls`) explica los dos contenedores Nginx. La nota de
  convenciones queda así: `edge: reverse-proxy`;
  `app: reverse-proxy, gateway, web-ssr, pixels-ui, auth, collaboration ×3, pizarra, chat, pixels, notification`;
  y «puerto publicado: solo reverse-proxy, 8088 y 8443».

**Comprobación de redes con `docker-compose.yml`**

| Servicio | Redes en el compose | En el diagrama |
|---|---|---|
| `reverse-proxy` | `edge`, `app` | `edge · app` |
| `gateway` | `app` | `app` |
| `pixels-ui` | `app` | `app` |
| `collaboration-api` (×3) | `app`, `net-board` | `app · net-board` |
| `board-db` | `net-board` | `net-board` |

Los demás servicios no cambian respecto al maestro. `notification-api` y
`message-worker` siguen como en el maestro; en este compose vienen de
`docker-compose.stubs.yml`.

**Por qué:** P1 no publica puertos nuevos ni añade redes. Las réplicas quedan en las
mismas redes que la instancia única, así que la segmentación de S3 no cambia (la
regresión S1–S5 con 3 réplicas dio 122 OK y 0 FAIL). `board-db` sigue siendo uno solo: con
3 réplicas recibe a lo sumo 3 × 27 = 81 conexiones, menos que su `max_connections = 100`.

## 3. Capas (`vista-capas.P4-P1.drawio`)

**Qué cambió**

- **Logic Tier:** `collaboration` pasa a `collaboration ×N` y se dibuja como una pila,
  con dos carpetas vacías detrás (`p1-collab-r2`, `p1-collab-r3`). En su capa Controller se
  añade `routing` (`app/routing.py`, `ReleaseSessionRoute`), el único módulo nuevo de P1.
  El resto del trabajo de P1 está en módulos que ya figuraban: `outbox` (`SKIP LOCKED`,
  despachador único), `permissions` (`end_read_transaction`) y `database` (pools).
- **Communication Tier:** `gateway` pasa a `API Gateway + Load Balancer · Nginx`.
- **Edge Infrastructure Tier:** el elemento que el maestro llamaba `gateway`
  (`Reverse Proxy · Nginx`) pasa a llamarse `reverse-proxy`, como su contenedor.
- **Leyenda:** antes decía «gateway: un solo contenedor Nginx; aparece en dos capas»; ahora
  dice que son dos contenedores Nginx, uno por capa, y define «×N».

**Por qué:** el balanceo es responsabilidad de la capa de comunicación, que ya enrutaba
las APIs. Replicar `collaboration` no cambia las relaciones «allowed to use» entre capas,
así que ninguna flecha cambia.

## 4. Descomposición (sin cambios)

La vista descompone CollaBoard por funcionalidad («Tableros y colaboración» → crear,
ver, editar, eliminar, invitar, unirse). P1 no agrega ni quita funcionalidad: replica el
módulo que la implementa y corrige su concurrencia. Por eso no se entrega un archivo
`vista-descomposicion.P4-P1.drawio`; vale la del maestro.

## 5. Secuencia (`secuencia-P1-load-balancer.drawio`, nueva)

Participantes: cliente, `reverse-proxy`, `gateway`, `collaboration-api` réplicas 1, 2 y
3, `board-db` y `notification-api` (destino del outbox).

1. **Lectura balanceada (`GET /api/boards/{id}`):** el `gateway` elige la réplica con
   menos peticiones en curso (`least_conn`, réplicas resueltas por DNS con `resolve`).
   La réplica consulta `board-db` en dos turnos (permisos y endpoint) y devuelve la
   conexión al pool al terminar cada uno. El access log registra `up=<réplica>`.
2. **Réplica que no responde:** la conexión a la réplica 1 falla, el `gateway` la saca del
   reparto 5 s (`max_fails=1`, `fail_timeout=5s`) y reintenta en otra
   (`proxy_next_upstream` por defecto: `error timeout`, solo métodos idempotentes).
3. **Outbox con N réplicas:** `POST /api/invites/{token}/accept` guarda la membresía y el
   evento en la misma transacción y despierta al despachador único de la réplica. Los
   despachadores de dos réplicas leen con `SELECT … FOR UPDATE SKIP LOCKED`: la segunda
   salta las filas de la primera sin esperar. Cada evento se entrega una vez (banco con
   N = 3: 180 eventos, 180 entregas, 0 duplicados).

## 6. Pendiente

- **PNG:** no se exportaron. Hay que abrir cada `.drawio` en draw.io y exportarlo a PNG
  junto al archivo, como los maestros (`*.drawio.png`).
