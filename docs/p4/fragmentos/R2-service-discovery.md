## R2 — Service Discovery Pattern (DNS-SD dinámico + Health Probes + Failover)

Responsable: Stephan García · Rama: `p4/r2-service-discovery-y-p2` · ADR: [`0024-service-discovery-dns-sd.md`](../../adr/0024-service-discovery-dns-sd.md)

### 1. Escenario de confiabilidad (6 partes)

| Parte | Contenido |
|---|---|
| **Fuente** | Orquestador de contenedores (escalado dinámico `--scale`, reinicio/recreación de un contenedor con cambio de IP interna o caída abrupta `docker kill` de una réplica) |
| **Estímulo** | Una instancia de `collaboration-api` (o `pixels-api`) se escala de `1 → 2` réplicas, cambia de IP al recrearse o muere abruptamente (`docker kill`) mientras hay tráfico activo |
| **Artefacto** | Mecanismo de **Service Discovery** en `reverse-proxy` y `gateway`: DNS-SD embebido (`127.0.0.11` con `valid=5s` y `resolver_timeout 2s`), `proxy_pass` por variable, *health probes* (`/health`, `/healthz`) y failover pasivo (`proxy_next_upstream`) |
| **Entorno** | Operación continua con peticiones HTTPS/WSS entrando por `reverse-proxy` (`edge`) → `gateway` (`app`) → microservicios, manteniendo las 8 redes segmentadas de S3 |
| **Respuesta** | `gateway` y `reverse-proxy` re-resuelven los registros DNS `A` cada `5 s`, incorporan automáticamente las nuevas réplicas sanas al pool sin reiniciarse y conmutan en la misma petición (`proxy_next_upstream`) si una réplica recién caída no responde en `< 2 s` |
| **Medida** | **0 reinicios manuales** de `gateway` / `reverse-proxy`; descubrimiento de nuevas réplicas o cambio de IP en **`<= 5 s`**; **`0 %` de errores `502 Bad Gateway` visibles al cliente** al matar 1 de 2 réplicas bajo tráfico continuo (`20 req/s`) |

### 2. Limitación en la línea base (Prototipo 3)

En el Prototipo 3, `reverse-proxy` y `gateway` ya resolvían nombres con `resolver 127.0.0.11 valid=10s ipv6=off;`, pero la configuración estaba pensada para 1 sola instancia por servicio y no para tolerar fallos en vuelo:

- **TTL de `10 s` sin `resolver_timeout`:** al escalar (`--scale collaboration-api=2`) o recrear un contenedor con nueva IP, Nginx podía mantener en caché el conjunto de IPs anterior hasta 10 segundos (el doble del objetivo `<= 5 s`).
- **Sin `proxy_next_upstream` para `502/503/504` y `proxy_connect_timeout 5s`:** si 1 de 2 réplicas recibía `docker kill` mientras su IP seguía en caché, las peticiones asignadas a esa IP podían quedarse colgadas hasta 5 s o exponer errores `502 Bad Gateway` directamente al cliente.
- **Trampa clásica de Nginx OSS:** usar un bloque `upstream` estático resolvería los nombres solo una vez al arrancar el contenedor, dejando a Nginx apuntando para siempre a una IP muerta tras cualquier recreación.

### 3. Tácticas arquitectónicas aplicadas (Bass)

| Táctica (Bass) | Categoría | Cómo se aplica en CollaBoard |
|---|---|---|
| **Discover service** | Locate / Interoperabilidad & Confiabilidad | Resolución dinámica DNS-SD contra `127.0.0.11` con `valid=5s` y `proxy_pass http://$<var>` en `reverse-proxy` y `gateway` |
| **Heartbeat / Ping-Echo** | Detect Faults | Sondas `HEALTHCHECK` (`/health` en APIs, `/healthz` en proxies) que validan disponibilidad antes de incorporar instancias y detectan nodos degradados |
| **Reconfiguration** | Recover from Faults | Re-resolución automática de registros `A` sin reiniciar Nginx + reintento transparente (`proxy_next_upstream`) sobre la siguiente IP viva en `< 2 s` |
| **Exception Handling / Timeouts** | Detect & Recover | `resolver_timeout 2s`, `proxy_connect_timeout 2s`, `proxy_next_upstream_tries 3` y `proxy_next_upstream_timeout 6s` acotan el tiempo de falla |

### 4. Patrón aplicado: Service Discovery Pattern (Client-Side / Proxy-Side DNS-SD)

- **Contexto:** 17 contenedores desplegados en 8 redes segmentadas (`S3`) donde las APIs stateless (`collaboration-api`, `gateway`, etc.) pueden escalarse horizontalmente o recrearse con nuevas IPs internas.
- **Problema:** Si los proxies dependen de IPs fijas o resuelven DNS solo al inicio, cualquier escalado o reinicio de contenedor produce `502 Bad Gateway` o requiere reiniciar manualmente el borde.
- **Solución:** El DNS embebido del orquestador (`127.0.0.11`) actúa como *Service Registry* vivo para cada red aislada. Tanto `reverse-proxy` como `gateway` consultan el registro dinámicamente cada `5 s` (`NGINX_RESOLVER_VALID=5s`) y aplican failover pasivo en vuelo (`proxy_next_upstream error timeout invalid_header http_502 http_503 http_504`) sin incluir `non_idempotent` para proteger mutaciones.
- **Dónde vive en el código:**
  - `gateway/templates/00-http.conf.template` y `reverse-proxy/templates/00-http.conf.template` (`resolver ... valid=${NGINX_RESOLVER_VALID} ipv6=off; resolver_timeout 2s;`).
  - `gateway/snippets/proxy-common.conf`, `gateway/snippets/proxy-ws.conf`, `reverse-proxy/snippets/proxy-common.conf` y `reverse-proxy/snippets/proxy-ws.conf` (`proxy_connect_timeout 2s`, `proxy_next_upstream`, `proxy_next_upstream_tries 3`, `proxy_next_upstream_timeout 6s`).
  - `gateway/Dockerfile`, `reverse-proxy/Dockerfile`, `docker-compose.yml` y `.env.example` (`NGINX_RESOLVER_VALID=5s`).
  - `reliability-tests/r2_service_discovery.py` y `Pruebas en vivo/07-r2-service-discovery.{ps1,sh}`.

### 5. Decisiones y alternativas

| Decisión | Alternativas descartadas y por qué |
|---|---|
| **DNS-SD nativo (`127.0.0.11`, `valid=5s`)** | *Consul / etcd externo:* agrega un componente stateful extra y requeriría abrir comunicación de control rompiendo la segmentación estricta de S3 |
| **`proxy_pass http://$var` en vez de `upstream` estático** | En Nginx OSS, `upstream { server ...; }` solo resuelve DNS al iniciar el proceso y nunca descubre nuevas réplicas ni cambios de IP sin `reload` |
| **Omitir `non_idempotent` en `proxy_next_upstream`** | Evita duplicar operaciones `POST`/`PATCH`/`DELETE` si el upstream ya recibió la petición; igual reintenta de forma segura cuando falla la conexión inicial (`error`/`timeout` de socket) |
| **Probar escalado sobre `collaboration-api` (stateless)** | `pixels-api` mantiene el lienzo en memoria (`AtomicCanvas`, ADR 0019), por lo que escalarlo requiere backplane; `collaboration-api` es stateless y es el objetivo natural de P1 + R2 |

### 6. Verificación y regresión de seguridad (S3)

El script automatizado [`reliability-tests/r2_service_discovery.py`](../../../reliability-tests/r2_service_discovery.py) valida los 5 criterios del escenario y exporta evidencia a `docs/p4/evidencia/R2/`:

```bash
# 1. Validación estática de plantillas y Dockerfiles
python3 reliability-tests/r2_service_discovery.py --check-config-only

# 2. Verificación completa en vivo (escalado 1->2, recreación, docker kill a 20 req/s)
python3 reliability-tests/r2_service_discovery.py --evidence docs/p4/evidencia/R2

# 3. Re-verificación de segmentación S3 sobre la arquitectura P4
python3 security-tests/s3_segmentacion.py --evidence docs/p4/evidencia/R2/s3-regresion
```

| Comprobación | Criterio de aceptación | Resultado medido en vivo (2026-11-28) | Evidencia generada |
|---|---|---|---|
| Configuración DNS-SD activa en `reverse-proxy` y `gateway` | `valid=5s`, `resolver_timeout 2s`, `proxy_connect_timeout 2s`, `proxy_next_upstream` | **`OK`** en ambos contenedores | `r2-resumen.json` / `r2-salida.txt` |
| Escalado `1 → 2` réplicas (`--scale collaboration-api=2`) | Ambas IPs detectadas en DNS y en `up=` de `gateway` en `<= 5 s` | **`OK`** en **`0,19 s`** (`172.19.0.11`, `172.19.0.12`, `0` errores) | `r2-resumen.json` |
| Recreación con `--force-recreate` sin reiniciar Nginx | Nueva instancia resuelta en `<= 5 s`, `0` errores `5xx` | **`OK`** en **`0,17 s`**, `0` errores `5xx` | `r2-resumen.json` |
| `docker kill` de 1 de 2 réplicas a `20 req/s` durante `12 s` | **`0 %` de `502 Bad Gateway`**, trazas `up=<ip_muerta>, <ip_viva>` en log | **`OK`** (`245` reqs, **`0` `502`**, `p50=21,0 ms`, `p95=2024,0 ms`, **`28` reintentos transparentes**) | `r2-gateway-logs.txt` / `r2-reporte.md` |
| Reinicios de `reverse-proxy` y `gateway` | `0` reinicios (`id`, `StartedAt` y `RestartCount` intactos) | **`OK`** (`0` reinicios en ambos) | `r2-resumen.json` |
| Regresión S3 (`s3_segmentacion.py`) | `100 %` permitidos, `100 %` bloqueados, `0` egreso | **`OK`** (`24/24` permitidos, `51/51` datos, `10/10` worker→app, `15/15` sin Internet) | `s3-regresion/` |

### 7. Preguntas clave para sustentación

1. **¿Por qué no usamos Consul o Eureka?** Porque en arquitectura de contenedores el orquestador (Docker DNS-SD `127.0.0.11` / Kubernetes CoreDNS) ya provee registro y descubrimiento por red sin agregar un punto único de fallo adicional ni violar el aislamiento entre las 8 zonas de S3.
2. **¿Cómo garantizan que Nginx no cachee la IP vieja para siempre?** Usando `proxy_pass` con variable (`$collab_upstream`, etc.) junto con `resolver 127.0.0.11 valid=5s ipv6=off;`; así Nginx re-resuelve los registros `A` al vencer los 5 s.
3. **¿Qué pasa si matan una réplica justo antes de que venza el TTL de 5 s?** `proxy_connect_timeout 2s` detecta la falla rápido y `proxy_next_upstream` reintenta transparentemente contra la otra IP del registro `A` en la misma petición; en el log del gateway se ve `up=<ip1>, <ip2> us=502, 200`, mientras el cliente recibe `200 OK`.
