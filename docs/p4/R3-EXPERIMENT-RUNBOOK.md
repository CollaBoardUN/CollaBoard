# Runbook experimental R3 · A0, A, B, C y D

Usar Ubuntu Server 24.04 LTS, Docker Engine local, Compose v2.24.4 o superior, Python 3, Bash, taskset y k6 0.54.0. Completar primero la [regresión integrada con los límites normales](R3-UBUNTU-DEPLOYMENT.md#aceptación-integrada). Ejecutar solo con datos sintéticos y un fixture activo a la vez. Cada invocación ejecuta 15 s de warm-up separado, 60 s de medición y hasta 10 s de gracia para solicitudes iniciadas dentro de la ventana. Luego reconcilia el resultado y guarda un directorio con identificador único.

| Condición | Modelo | Proyecto |
|---|---|---|
| A0 | P4 original c1557b8, MongoDB 7.0.43 standalone, volumen a0_mongo | p4r3control |
| A | Código resiliente, un miembro de rs0, volumen mongo_r3_control_data | p4r3control |
| B | PSS saludable | p4r3cluster |
| C | PSS con un SECONDARY detenido antes del warm-up | p4r3cluster |
| D | PSS inicialmente sano, SIGKILL del PRIMARY hacia el segundo 20 | p4r3cluster |

## Modelos y recursos

Los comandos asumen la raíz autorizada, el archivo con credenciales del fixture y el override del volumen TLS preparados en el [despliegue de Ubuntu](R3-UBUNTU-DEPLOYMENT.md). Definir los puertos 18088/18443 en cada dotenv. Usar un directorio de certificados y un dotenv por condición de control.

```bash
export R3_HOME="$HOME/.config/collaboard-r3"
export R3_ENV_FILE="$R3_HOME/pss.env"
export R3_TLS_OVERRIDE="$R3_HOME/tls-volume.yml"
export R3_CA_FILE="$R3_HOME/pss-ca.crt"
export R3_RESULTS="$HOME/collaboard-r3-results"
export R3_BASE_URL="https://localhost:18443"
r3_root="$PWD"
p4_base=c1557b80b43a3092bb347a975adeed18074e8212

# B/C/D. C y D usan estos mismos servicios y los mismos volúmenes.
bench=(docker compose -p p4r3cluster --env-file "$R3_ENV_FILE"
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3.yml -f "$R3_TLS_OVERRIDE"
  -f docker-compose.r3-benchmark.yml --profile pixels-ui)

# A. Ejecutar en otra sesión de laboratorio o después de detener B.
a_base=(docker compose -p p4r3control --env-file "$R3_HOME/control.env"
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3-control.yml -f "$R3_TLS_OVERRIDE" --profile pixels-ui)

# A0. Exportación inmutable para un fixture, fuera del repositorio y sin Git.
a0_root=$(mktemp -d "$R3_HOME/a0-src.XXXXXX")
git archive "$p4_base" | tar -x -C "$a0_root"
a0_base=(docker compose -p p4r3control --env-file "$R3_HOME/a0.env"
  -f "$a0_root/docker-compose.yml" -f "$a0_root/notifications-module/compose.gateway.yml"
  -f "$r3_root/rendimiento/r3/compose.a0.yml" --profile pixels-ui)
python3 rendimiento/r3/isolate_control_volumes.py --condition A \
  --output "$R3_HOME/volumes-a.yml" -- "${a_base[@]}"
python3 rendimiento/r3/isolate_control_volumes.py --condition A0 \
  --output "$R3_HOME/volumes-a0.yml" -- "${a0_base[@]}"
a=("${a_base[@]}" -f "$R3_HOME/volumes-a.yml" -f docker-compose.r3-benchmark.yml)
a0=("${a0_base[@]}" -f "$R3_HOME/volumes-a0.yml" -f "$r3_root/docker-compose.r3-benchmark.yml")

# Validar los tres modelos antes de elegir uno. El último archivo debe ser el overlay benchmark.
python3 rendimiento/r3/verify_model.py -- "${bench[@]}"
python3 rendimiento/r3/verify_model.py -- "${a[@]}"
python3 rendimiento/r3/verify_model.py -- "${a0[@]}"
```

A y A0 comparten un nombre de proyecto secuencial. Los overrides generados separan los volúmenes auxiliares y de TLS. Los volúmenes propios de MongoDB se preservan con sus nombres esperados. Reutilizar los YAML de nombres después de generarlos la primera vez. Detener solo el fixture previo con compose stop y recrear los servicios del modelo seleccionado. Aplicar semillas equivalentes por API. Fijar imágenes y digests. En A–D se mantiene oplog de 1024 MB, majority y journal. En A0 se mide el código original y su semántica standalone, con la misma imagen MongoDB, CPU, memoria y caché por nodo. Comparar A/B para atribuir la diferencia al Replica Set con el mismo código.

Particionar CPU. Ejemplo con 4 vCPU numeradas 0–3. En una VM con más vCPU, ajustar de manera idéntica para A0–D. Verificar margen de RAM y disco antes de arrancar.

```bash
# B como ejemplo. Para A o A0, usar su array y su dotenv en todos los pasos.
"${bench[@]}" up -d --build
"${bench[@]}" ps
docker cp "$("${bench[@]}" ps -q reverse-proxy):/etc/nginx/certs/ca.crt" "$R3_CA_FILE"

export R3_GENERATOR_CPUS=2 R3_OBSERVER_CPUS=3 R3_SUT_CPUS=0-1
# Son IDs devueltos por el Compose del fixture seleccionado.
while IFS= read -r id; do
  [[ -z "$id" ]] || docker update --cpuset-cpus "$R3_SUT_CPUS" "$id"
done < <("${bench[@]}" ps -q)

docker build -f rendimiento/r3/observer.Dockerfile \
  -t collaboard-r3-observer:19 rendimiento/r3

# Antes de medir, una sola vez por fixture; reusar el archivo protegido en C y D.
export R3_OBSERVER_ENV="$R3_HOME/observer-B.env"
python3 rendimiento/r3/provision_observer.py --condition B \
  --env-file "$R3_ENV_FILE" --out "$R3_OBSERVER_ENV"

# Preparar justo antes de las corridas de Chat. Renovar con un directorio nuevo al vencer.
export R3_CHAT_FIXTURE="$R3_HOME/chat-$(date -u +%Y%m%dT%H%M%SZ)"
python3 rendimiento/r3/chat_fixture.py --base "$R3_BASE_URL" --ca "$R3_CA_FILE" --out "$R3_CHAT_FIXTURE"
```

El observador usa cuentas separadas read por base y clusterMonitor para estado. Corre sin acceso al socket Docker, con 0,50 CPU, 192 MiB y afinidad ajena a MongoDB. Los eventos incrementales llegan por change stream filtrados por run_id. Pixels codifica la secuencia del fixture en su coordenada y conserva el autor por VU para respetar el cooldown. Chat usa client_message_id como run_id y secuencia. La reconciliación posterior consulta lotes de claves. Los streams pueden consumir CPU o I/O del servidor por la búsqueda de la versión actual. Comparar el mismo piloto B con y sin --without-stream y reportar P95, utilización y métricas de MongoDB. Aceptar una diferencia de P95 y de CPU medianos de hasta 5 % relativo en tres repeticiones comparables. Si se excede, reducir la interferencia o declarar la medición no comparable.

## Tres capacidades y puerta del gateway

- **Entrada y reverse proxy.** Ejecutar sondas independientes gateway: tls mide el borde TLS, hop mide el trayecto de dos saltos hasta un 404 controlado del gateway y route usa GET /api/pixels/stats para pasar por la zona API real sin escrituras MongoDB. En cada nivel, exigir cero 429 generados por cualquiera de los dos Nginx y cero 429 sin origen. El runner correlaciona ambos logs por X-Request-ID y clasifica por upstream_status. Registrar cualquier techo propio del gateway, del generador o del endpoint stats, junto con su CPU/RAM y latencias. Subir hasta los niveles previstos, siempre en el fixture loopback.
- **Aplicación.** Medir pixels y chat en ejecuciones separadas. Reportar intentos, admisiones, estados HTTP, avg/P50/P95/P99 y CPU/RAM por servicio. Chat contempla la latencia del PDP. Pixels mantiene pausa de 5 s y Chat pausa de 1 s. Cada operación tiene su ciclo independiente. mixed combina dos escenarios, cada uno con sus VUs y umbrales propios, solo como carga complementaria. Los umbrales P95 de 1 s (Pixels) y 2 s (Chat) son diagnósticos y no interrumpen la recolección.
- **Persistencia.** Usar el stream de mayoría, estado de cola, reintentos y reconciliación. Un HTTP 200 de Pixels acredita admisión. Un fallo de drenaje marca INCOMPLETE y conserva los pendientes. A0 reconcilia por coordenada tras la ventana y consulta de nuevo solo claves que faltan. Su throughput durable **dentro de la ventana** queda indisponible por ausencia de change streams en standalone. Comparar el dato común de admitidas y de confirmadas al cierre, y estimar la tasa durable en ventana para A–D.

```bash
common=(--env-file "$R3_ENV_FILE" --ca-file "$R3_CA_FILE" --base-url "$R3_BASE_URL"
  --observer-cpus "$R3_OBSERVER_CPUS")
app_args=(--observer-env "$R3_OBSERVER_ENV" --token-file "$R3_CHAT_FIXTURE/fixture.token"
  --chat-board "$(cat "$R3_CHAT_FIXTURE/fixture.board")" --drain-timeout 45)

# Puerta inicial sin escrituras. Repetir por etapa y nivel hasta el máximo planificado.
for probe in tls hop route; do
  taskset -c "$R3_GENERATOR_CPUS" bash rendimiento/r3/run.sh "${common[@]}" \
    --workload gateway --gateway-probe "$probe" --condition B --vus 1 --rep 1 \
    --evidence-dir "$R3_RESULTS/gateway"
done

# Pilotos separados y carga complementaria.
for workload in pixels chat mixed; do
  taskset -c "$R3_GENERATOR_CPUS" bash rendimiento/r3/run.sh "${common[@]}" "${app_args[@]}" \
    --workload "$workload" --condition B --vus 1 --rep 1 --evidence-dir "$R3_RESULTS/piloto"
done

# Piloto de interferencia, con el mismo nivel y sin suscripciones activas en MongoDB.
taskset -c "$R3_GENERATOR_CPUS" bash rendimiento/r3/run.sh "${common[@]}" "${app_args[@]}" \
  --workload pixels --condition B --vus 1 --rep 1 --without-stream \
  --evidence-dir "$R3_RESULTS/piloto-sin-stream"
```

Repetir el piloto no destructivo en A0 y A con sus credenciales, CA y modelo. Pasar a un piloto D de laboratorio cuando B sea comparable. Para C/D agregar --allow-fault y verificar restauración y roles al finalizar. Ejecutar tres pilotos D, con T0 ≤ T1 ≤ T2/T3 según el consumidor medido. Si un piloto es INCOMPLETE, revisar logs y resultados. La pérdida de quórum T8 queda como prueba integrada aparte. Cambiar de dotenv y credenciales al cambiar de fixture. Usar siempre el mismo overlay. Registrar las imágenes, commit base, hash del código medido, topología y límites efectivos antes de la primera repetición.

Cuando se aprueben los pilotos, definir una condición activa y la lista de niveles de VUs acordada. Preparar las credenciales y los arrays del fixture seleccionado antes de ejecutar este bloque. Renovar el token en un fixture nuevo y volver a construir app_args si va a caducar durante la serie.

```bash
: "${R3_CONDITION:?seleccionar A0, A, B, C o D}"
: "${R3_LEVELS:?niveles de VUs acordados, separados por espacios}"
read -r -a levels <<< "$R3_LEVELS"
case "$R3_CONDITION" in
  A0|A|B) fault_args=() ;;
  C|D) fault_args=(--allow-fault) ;;
  *) printf '%s\n' 'Condición inválida.' >&2; exit 2 ;;
esac
for workload in pixels chat; do
  for vus in "${levels[@]}"; do
    for rep in 1 2 3; do
      taskset -c "$R3_GENERATOR_CPUS" bash rendimiento/r3/run.sh \
        "${common[@]}" "${app_args[@]}" "${fault_args[@]}" \
        --workload "$workload" --condition "$R3_CONDITION" --vus "$vus" --rep "$rep" \
        --evidence-dir "$R3_RESULTS/matriz" || exit 2
    done
  done
done
```

## Leer resultados

- result.json y resources.jsonl separan entrada, aceptación, tasa durable observada, reintentos, admisiones pendientes, latencia y recursos. Para A–D, el contador pending de Pixels cubre cola, lote, in-flight y reconciliación. El límite por defecto es 45 s después de la carga. Comparar deltas de aceptadas, confirmadas, FAILED y UNKNOWN. Un estado terminal UNKNOWN queda contabilizado y bloquea una corrida completa. Los faltantes no se presentan como pérdida definitiva salvo evidencia de una escritura pre-fallo confirmada y ausente o alterada tras la reintegración.
- majority.jsonl conserva observaciones incrementales y una reconciliación final. El throughput durable en ventana es una cota inferior de eventos observados antes del cierre. Para D, T0 es die/137 de Docker correlacionado al reloj monotónico del host, T1 es el primer hello del nuevo PRIMARY y T2/T3 son las primeras escrituras por mayoría de Chat/Pixels enviadas después de T0. T4 es el nodo reintegrado con retraso de optime inferior a 1 s. El sondeo directo arranca antes del fallo, a objetivo de 75 ms por superviviente. Reportar el intervalo entre la última sonda negativa y la primera positiva. Si supera 100 ms, falta una sonda, cambia la referencia del reloj o los hitos salen de orden, el RTO correspondiente queda inválido. T4 incluye el tiempo hasta que el runner vuelve a iniciar el miembro. Conservar timestamps UTC y monotónicos.
- Trazar por separado la mediana de tasa de entrada, de admisión y de confirmación, además de P95, dispersión y utilización. Identificar la rodilla observada con latencia, CPU, cola, backlog y límites del generador. Una rodilla del reverse proxy o gateway queda fuera de la capacidad atribuida a la aplicación o persistencia. Aplicar Little a ventanas estacionarias con una frontera y unidades comunes. Aplicar utilización por recurso y declarar el número de CPU, mezcla y afinidad. Excluir las ventanas de elección de dicho análisis.

Archivar logs y JSON de pilotos separados de la matriz. Mantener dotenv, tokens y CA privada fuera de la evidencia publicada. Al terminar, detener únicamente el fixture autorizado con el array Compose seleccionado y conservar redes y volúmenes.
