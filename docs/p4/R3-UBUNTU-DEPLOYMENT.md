# Despliegue R3 en Ubuntu Server 24.04 LTS

Ejecutar desde la raíz de la copia autorizada de CollaBoard. La VM de referencia tiene 4 vCPU, 8 GB de RAM y 80 GB de disco dinámico. Ubuntu y el stack integrado se validarán en la VM. La evidencia de Windows cubre los procesos aislados y los modelos Compose.

## Preparación

- Disponer de Docker Engine local, Docker Compose v2.24.4 o superior, Bash, Python 3, PyYAML, curl, OpenSSL y Node.js 22 para las pruebas. Registrar las versiones y los digests. Para el banco, fijar k6 0.54.0 y disponer de taskset. Invocar los scripts con bash o python3 según los ejemplos. Los scripts se guardan en UTF-8/LF.
- Crear un directorio externo al repositorio con permisos `0700`. Copiar allí `.env.example` con nombre propio y modo `0600`. Usar valores nuevos para el fixture, incluida una clave JWT de al menos 32 caracteres. Las tres cuentas MongoDB son independientes. Usar caracteres de URI sin escape para credenciales de aplicación.
- Fijar los puertos del fixture. En este ejemplo, `GATEWAY_PORT=18088` y `GATEWAY_TLS_PORT=18443`. Ajustar `PUBLIC_ORIGIN`, `PUBLIC_PIXELS_URL`, `CHAT_ALLOWED_ORIGINS` y `GATEWAY_ALLOWED_HOSTS` al mismo origen. Mantener TLS y cookies seguras.
- Usar un volumen de certificados dedicado. Para un laboratorio local, el entrypoint del reverse proxy genera su CA y un certificado con SAN. Para un nombre de red, fijar `TLS_EXTRA_SAN` y el host permitido. Un servicio público debe usar un certificado válido para su nombre y la cadena correspondiente. Guardar la llave privada fuera del repositorio.

```bash
docker version
docker compose version
docker info --format '{{.NCPU}} {{.MemTotal}}'
docker ps --format '{{.Names}} {{.Status}} {{.Ports}}'
docker stats --no-stream
ss -ltn
df -h .

umask 077
install -d -m 700 "$HOME/.config/collaboard-r3"
export R3_ENV_FILE="$HOME/.config/collaboard-r3/pss.env"
export R3_TLS_OVERRIDE="$HOME/.config/collaboard-r3/tls-volume.yml"
test -r "$R3_ENV_FILE"
cat > "$R3_TLS_OVERRIDE" <<'YAML'
services:
  reverse-proxy:
    volumes:
      - fixture_tls:/etc/nginx/certs
volumes:
  fixture_tls:
YAML

compose_r3=(docker compose -p p4r3cluster --env-file "$R3_ENV_FILE"
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3.yml -f "$R3_TLS_OVERRIDE" --profile pixels-ui)
"${compose_r3[@]}" config --quiet
"${compose_r3[@]}" config --services
python3 mongo/r3/compose-model.py --env-file "$R3_ENV_FILE" --control
```

Verificar espacio y puertos antes de iniciar. Si Docker reporta que se agotó el pool IPv4, revisar las redes activas y las rutas de la VM. Usar un subnet aprobado y sin solapamiento mediante un override local para las redes del fixture, o ejecutar en una VM con capacidad libre. Conservar las redes y volúmenes de los demás proyectos.

## Arranque del fixture

```bash
timeout 30m "${compose_r3[@]}" up -d --build
"${compose_r3[@]}" ps -a
"${compose_r3[@]}" logs --no-color mongo-keyfile-init mongo-rs-init
proxy_id=$("${compose_r3[@]}" ps -q reverse-proxy)
ca_file="$HOME/.config/collaboard-r3/pss-ca.crt"
docker cp "$proxy_id:/etc/nginx/certs/ca.crt" "$ca_file"
curl --fail --cacert "$ca_file" https://localhost:18443/healthz
```

En el caso de un certificado público, usar el bundle confiable correspondiente en lugar de copiar la CA de laboratorio. Esperar ambos inicializadores con salida 0 y un PRIMARY con dos SECONDARY. Ante un volumen standalone o una identidad incompatible, conservar los volúmenes y seguir el [procedimiento de respaldo y restauración](../../mongo/r3/README.md#migración-y-rollback-mediante-respaldo-lógico).

## Aceptación integrada

```bash
python3 security-tests/r3_mongo_cluster.py --project p4r3cluster
python3 security-tests/s3_segmentacion.py --project p4r3cluster --topologia r3
python3 security-tests/s1_tls.py \
  --base https://localhost:18443 --http http://localhost:18088 \
  --ca "$ca_file" --gateway "$proxy_id"
docker exec "$("${compose_r3[@]}" ps -q pixels-api)" \
  wget -qO- http://127.0.0.1:8000/internal/r3/persistence
```

Ejecutar la regresión integrada con el Compose normal en el fixture local. El wrapper comprueba que el reverse proxy y gateway operan sin el override de benchmark, usa la CA local y guarda las salidas por escenario. S3 ejecuta la política R3 exacta y la verificación MongoDB completa. La validación S5 combina la matriz local de políticas y una comprobación TLS real de Chat/PDP con titular y usuario externo. Preparar las dependencias Python declaradas por los módulos para la prueba local de S5 y las sondas Docker de los verificadores. Revisar liveness de R2, R4 y las APIs como parte de la aceptación. Registrar `NOT RUN` para cualquier prueba omitida.

```bash
export R3_CA_FILE="$ca_file"
export R3_BASE_URL="https://localhost:18443" R3_HTTP_URL="http://localhost:18088"
export R3_SECURITY_RESULTS="$HOME/collaboard-r3-security-$(date -u +%Y%m%dT%H%M%SZ)"
python3 -m venv "$HOME/.config/collaboard-r3/venv"
. "$HOME/.config/collaboard-r3/venv/bin/activate"
python3 -m pip install PyYAML \
  -r colaboracion-module/requirements-dev.txt \
  -r pizarra-module/pizarra-backend/requirements-dev.txt
bash security-tests/r3_regression.sh
```

Los puertos MongoDB quedan internos. Ejecutar S3 sin un observador del benchmark conectado. La métrica de persistencia de Pixels se consulta por loopback dentro de su propio contenedor. Para la prueba web de S4 el wrapper usa un TTL de 5 s únicamente en auth-api del fixture. Al salir vuelve a aplicar el Compose normal. Si el proceso se interrumpe fuera de la trampa, ejecutar el comando del array compose_r3 con up -d --no-deps --wait auth-api. El overlay experimental se añade después de la aceptación integrada.

## Operación y rollback

Para detener el fixture sin eliminar contenedores ni volúmenes, usar `"${compose_r3[@]}" stop`. Tras una elección normal, observar las APIs y el conjunto antes de intervenir. Si un nodo se detuvo durante una prueba, restaurar el mismo contenedor y comprobarlo como SECONDARY al día. Para volver a standalone después de escribir en R3, suspender escrituras, drenar Pixels hasta donde sea posible, respaldar ambas bases y `r3_persistence`, restaurar en un destino limpio e independiente y validar accesos e índices antes del corte. Conservar la fuente. [Procedimiento MongoDB R3](../../mongo/r3/README.md#migración-y-rollback-mediante-respaldo-lógico)

Ejecutar el [runbook experimental](R3-EXPERIMENT-RUNBOOK.md) después de aprobar la aceptación integrada.
