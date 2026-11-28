# ADR 0024 · Service Discovery dinámico con DNS-SD (`127.0.0.11 valid=5s`) y failover transparente en `reverse-proxy` y `gateway`

- **Estado:** aceptada · **Fecha:** 2026-11-28 · **Escenario:** P4 · R2 Confiabilidad — Service Discovery Pattern (Stephan García)

## Contexto

En el Prototipo 3 se separó el borde público (`reverse-proxy`) del API Gateway interno (`gateway`) y se aislaron las redes en 8 zonas (`edge`, `app`, `net-*`). Aunque ambos proxies ya usaban variables en `proxy_pass` para no fallar al arrancar, tenían tres limitaciones al introducir escalado horizontal (`--scale` en P1) y tolerancia a fallos de instancias (P4):

1. El resolutor DNS estaba fijado con `valid=10s` y sin `resolver_timeout` explícito (`gateway/templates/00-http.conf.template` y `reverse-proxy/templates/00-http.conf.template`). Si una réplica se recreaba o se escalaba, Nginx podía tardar hasta 10 s en refrescar los registros A devueltos por el DNS embebido de Docker (`127.0.0.11`).
2. `proxy_connect_timeout` estaba en `5s` y no se declaraba `proxy_next_upstream` para errores `http_502`, `http_503` y `http_504` ni `proxy_next_upstream_tries`. Si una de dos réplicas moría abruptamente (`docker kill`) mientras su IP seguía en la caché DNS, la petición quedaba colgada hasta 5 s o devolvía `502 Bad Gateway` al cliente.
3. No existía un verificador automatizado que demostrara el descubrimiento en caliente (`1 → 2` réplicas), el cambio de IP sin reiniciar Nginx ni el `0 %` de errores `502` bajo tráfico continuo.

## Decisión

Adoptar **Service Discovery basado en DNS-SD del orquestador (`127.0.0.11`) + Health Probes de Docker + failover pasivo en Nginx** en ambos proxies (`reverse-proxy` y `gateway`), sin introducir un registro externo adicional:

1. **Resolución DNS dinámica con TTL corto configurable:**
   - Exponer `NGINX_RESOLVER_VALID=5s` en `gateway/Dockerfile`, `reverse-proxy/Dockerfile`, `docker-compose.yml` y `.env.example`.
   - Configurar `resolver ${NGINX_RESOLVER} valid=${NGINX_RESOLVER_VALID} ipv6=off;` y `resolver_timeout 2s;` en ambos `00-http.conf.template`.
   - Mantener `proxy_pass http://$<upstream_var>;` en todas las rutas para forzar a Nginx a consultar el resolutor al vencer el TTL (un bloque estático `upstream { server ...; }` en Nginx OSS solo resuelve DNS una vez al inicio y rompe el descubrimiento dinámico).
2. **Failover transparente en el mismo request (`proxy-common.conf` y `proxy-ws.conf`):**
   - Bajar `proxy_connect_timeout` de `5s` a `2s`.
   - Configurar `proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;`, `proxy_next_upstream_tries 3;` y `proxy_next_upstream_timeout 6s;`.
   - **Omitir intencionalmente `non_idempotent`:** Nginx reintenta automáticamente una petición `POST`/`PATCH`/`DELETE` si el fallo ocurre *antes* de enviar bytes (conexión rechazada o timeout de conexión contra una réplica muerta), pero no la duplica si el upstream ya la recibió y tardó en responder.
3. **Observabilidad y verificación automatizada:**
   - Aprovechar el formato de log `collaboard` (`up=$upstream_addr us=$upstream_status rt=$request_time`), que deja trazabilidad exacta cuando un reintento transparente conmuta entre dos IPs (`up=IP1:8000, IP2:8000 us=502, 200`).
   - Incorporar `reliability-tests/r2_service_discovery.py` para probar en vivo escalado `1 → 2`, recreación con cambio de IP y `docker kill` a `20 req/s` con `0 %` de `502` y `0` reinicios de Nginx.

## Alternativas descartadas

- **Desplegar un registro externo (Consul / etcd + registrator):** añade un nuevo componente stateful con su propio quórum, RAM adicional y superficie de ataque que obligaría a abrir conectividad de control hacia todas las zonas segmentadas de S3. Dado que Docker Compose (y Kubernetes en producción con CoreDNS) ya provee DNS-SD nativo por red con registros A múltiples sincronizados con el ciclo de vida del contenedor, usar `127.0.0.11` mantiene intacta la matriz de aislamiento de S3 (`45/45` caminos bloqueados).
- **Bloques `upstream` estáticos en Nginx OSS:** no soportan re-resolución dinámica sin `nginx -s reload` (la directiva `resolve` en `upstream` es de Nginx Plus o requiere módulos externos); ante cambio de IP por recreación, Nginx queda apuntando a la IP vieja devolviendo `502` hasta reiniciarlo.
- **Activar `proxy_next_upstream ... non_idempotent`:** podría provocar creaciones duplicadas de tableros o invitaciones si una réplica procesa un `POST` lentamente y el proxy reintenta contra otra réplica.

## Consecuencias

- (+) `reverse-proxy` y `gateway` descubren nuevas réplicas y cambios de IP en `<= 5 s` con **0 reinicios manuales**.
- (+) Ante un `docker kill` de 1 de 2 réplicas bajo tráfico continuo, los clientes reciben **`0 %` de errores `502 Bad Gateway`** porque Nginx conmuta a la réplica sana dentro de la misma petición.
- (+) No se rompe ninguna regla de seguridad del Prototipo 3 (`S1` TLS, `S2` lista blanca/headers, `S3` 8 redes `internal: true`, `S4` JWT, `S5` RBAC).
- (−) En Nginx OSS no hay *active health check* HTTP propio del proxy hacia cada IP descubierta; se combina el `HEALTHCHECK` del orquestador (que evita enrutar tráfico antes de `service_healthy`) con la detección pasiva (`proxy_connect_timeout 2s` + `proxy_next_upstream`).
- (−) Durante la ventana de hasta `5 s` tras matar una réplica, las peticiones que tocan primero la IP caída pagan un sobrecosto de reconexión local (`< 5 ms` si hay `ECONNREFUSED` o hasta `2 s` si hay *blackhole* TCP) antes de ser atendidas por la réplica viva.
