# P4 · P1 Load Balancer de collaboration-api (ADR 0022), en su propio proceso.
# Responsabilidad única: repartir entre las réplicas de collaboration-api. No enruta,
# no limita tasa ni aplica seguridad; eso lo hace el gateway, que le entrega ya
# reescritas las rutas /boards[...] e /invites[...].
FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/nginx.conf
COPY templates/ /etc/nginx/templates/

# Valores por defecto; docker-compose y .env los sobrescriben.
ENV NGINX_RESOLVER=127.0.0.11 \
    NGINX_RESOLVER_VALID=5s \
    COLLABORATION_API_UPSTREAM=collaboration-api:8000

EXPOSE 80
HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=10 \
  CMD wget -qO- http://127.0.0.1/healthz || exit 1
