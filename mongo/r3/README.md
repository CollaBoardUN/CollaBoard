# R3 · MongoDB 7 Replica Set

El override `docker-compose.r3.yml` añade a CollaBoard el conjunto `rs0` con tres miembros de datos en `net-mongo`. Cada miembro tiene un voto, prioridad 1 y su propio volumen. La elección automática usa `electionTimeoutMillis=3000` y el heartbeat predeterminado de 2000 ms. Chat y Pixels descubren el PRIMARY mediante una URI de tres hosts y solicitan `w=majority`, journal y retryable writes cuando la operación lo admite.

El reparto original describía **PSA**. Un árbitro puede votar en una elección, pero no guarda el oplog ni confirma escrituras. **PSS** conserva dos miembros capaces de confirmar mayoría al perder un nodo de datos. Esto añade consumo de CPU, memoria, disco y tráfico y puede elevar la latencia de escritura. Los tres procesos en una sola VM cubren fallos de proceso. El fallo de la VM o de su almacenamiento queda fuera de esa cobertura. [MongoDB 7 · Replica sets de tres miembros](https://www.mongodb.com/docs/v7.0/core/replica-set-architecture-three-members/)

## Preparación y despliegue

Ejecutar desde la raíz, en un proyecto Compose nuevo y dedicado. El nombre del proyecto determina los volúmenes y la red. En `.env`, usar credenciales independientes para root, Chat y Pixels. Para Chat y Pixels, usar valores de alta entropía con caracteres de URI sin escape (`A–Z a–z 0–9 . _ ~ -`). Los comandos de inspección a continuación evitan mostrar las credenciales interpoladas.

```bash
compose_r3=(docker compose -p collaboard-r3 --env-file .env
  -f docker-compose.yml -f notifications-module/compose.gateway.yml
  -f docker-compose.r3.yml --profile pixels-ui)
"${compose_r3[@]}" config --quiet
"${compose_r3[@]}" config --services
"${compose_r3[@]}" up -d --build
"${compose_r3[@]}" ps -a
"${compose_r3[@]}" logs --no-color mongo-keyfile-init mongo-rs-init
python3 security-tests/r3_mongo_cluster.py --project collaboard-r3
```

En Windows, sustituir el array por argumentos de PowerShell. Usar un proyecto nuevo sobre Docker Desktop y comprobar los puertos antes de iniciar el stack completo.

```powershell
$composeR3 = @('--context','desktop-linux','compose','-p','collaboard-r3',
  '--env-file','.env','-f','docker-compose.yml',
  '-f','notifications-module/compose.gateway.yml','-f','docker-compose.r3.yml',
  '--profile','pixels-ui')
docker @composeR3 config --quiet
docker @composeR3 config --services
docker @composeR3 up -d --build
docker @composeR3 logs --no-color mongo-keyfile-init mongo-rs-init
python security-tests/r3_mongo_cluster.py --context desktop-linux --project collaboard-r3
```

Para una prueba completa junto a otro stack, usar un archivo de entorno dedicado con `GATEWAY_PORT=18088` y `GATEWAY_TLS_PORT=18443`, y ajustar `PUBLIC_ORIGIN` y orígenes permitidos. Comprobar ambos puertos con `Get-NetTCPConnection -State Listen -LocalPort 18088,18443`. Añadir al final un override local que sustituya **el mismo destino** de certificados, con `reverse-proxy.volumes: ["<volumen_de_prueba>:/etc/nginx/certs"]` y el volumen declarado en `volumes`. Verificar que el modelo efectivo usa ese volumen en lugar de `./gateway/certs`. El smoke de MongoDB no arranca el gateway ni usa esos puertos.

## Bootstrap y almacenamiento

1. El inicializador sin red examina los tres volúmenes y usa OpenSSL para generar una sola vez 756 bytes aleatorios, codificados en base64. En Linux obtiene el UID/GID de `mongodb` de la misma imagen, asigna propietario y modo `0400`, y verifica la huella sin imprimirla. Los nodos montan el keyfile de solo lectura. Un volumen de estado independiente conserva la generación, la huella y, tras la verificación, el `replicaSetId`.
2. En volúmenes nuevos, el entrypoint oficial inicializa **solo el usuario root** en la semilla, mediante su proceso temporal restringido a loopback. Un tmpfs cubre `/docker-entrypoint-initdb.d`, de modo que `10-create-databases.sh` queda reservado para standalone. El proceso definitivo arranca con el keyfile y el bypass de localhost deshabilitado. Los secundarios arrancan directamente con keyfile y sin credenciales administrativas de inicialización.
3. Todos los healthchecks esperan `ping` y el modo réplica en el proceso definitivo. La semilla puede estar aún sin configuración de `rs0`. Compose 2.2.3 concatena el healthcheck cuando el override intenta reemplazarlo. Por eso, el healthcheck base de la semilla invoca la sonda al detectar su montaje R3. El standalone conserva su ping original. El bootstrap conecta con root, ejecuta `rs.initiate()` solo con los tres miembros nuevos y espera un PRIMARY y dos SECONDARY sanos.
4. El bootstrap verifica identidad y configuración en cada miembro. Comprueba o crea cuentas `readWrite` de Chat y Pixels con mayoría y journal, y prueba sus credenciales y alcance. Sale con código 0 para permitir el arranque de las APIs. Una nueva ejecución conserva usuarios, contraseñas e identidad. Las APIs mantienen sus procesos durante las elecciones y el driver redescubre el PRIMARY.

Los scripts acotan los tiempos de espera y reportan fallos sin mostrar credenciales. La excepción localhost se reserva para tareas locales en otras configuraciones de MongoDB. El bootstrap remoto de R3 se autentica desde su primera operación privilegiada. [Entrypoint oficial de MongoDB](https://github.com/docker-library/mongo/blob/master/docker-entrypoint.sh), [MongoDB 7 · Excepción localhost](https://www.mongodb.com/docs/v7.0/core/localhost-exception/)

| Estado | Comportamiento |
|---|---|
| Tres volúmenes nuevos | Genera la clave, registra los volúmenes y crea el conjunto. |
| Conjunto R3 existente | Verifica marcadores, clave, miembros, configuración, identidad y credenciales. |
| Volumen standalone o MongoDB preexistente sin identidad R3 | Aborta antes de ejecutar `mongod` sobre los datos. |
| Volúmenes mezclados, falta de keyfile, conjunto incompatible o generación inicial interrumpida antes de confirmar marcadores | Aborta. Conservar los volúmenes y revisar su procedencia. Para una prueba nueva, usar un proyecto vacío. Para recuperar un clúster, mantener la identidad y restaurar desde un respaldo verificado. |

Los tres `mongod` usan por defecto 0.5 GiB vía `R3_WT_CACHE_GB` y oplog objetivo de 1024 MB. La opción de caché limita únicamente la memoria interna de WiredTiger. El RSS también incluye procesos, conexiones y otras estructuras, y el sistema conserva su caché de archivos. Para comparar standalone y R3, configurar el mismo tamaño de caché por nodo, registrar parámetros de oplog y dimensionamiento, y medir con `docker stats`. [MongoDB 7 · Configuración de WiredTiger](https://www.mongodb.com/docs/v7.0/reference/configuration-options/#mongodb-setting-storage.wiredTiger.engineConfig.cacheSizeGB)

## Migración y rollback mediante respaldo lógico

1. En la fuente, pausar las escrituras de Chat y Pixels y esperar el vaciado de escrituras pendientes donde sea posible. Para un respaldo de R3, identificar el PRIMARY y usar lecturas con mayoría. Registrar recuentos, índices y muestras por colección. Las escrituras de Pixels que siguen en RAM pueden quedar fuera del respaldo en esta fase.
2. Respaldar únicamente `chat` y `collaboard_pixels` con MongoDB Database Tools. Por cada base, abrir una sesión con `docker exec -it` en el contenedor fuente y ejecutar `mongodump --uri='mongodb://127.0.0.1:27017/?directConnection=true&readConcernLevel=majority' --username <admin> --authenticationDatabase admin --db <base> --archive=/tmp/<base>.archive.gz --gzip`. Escribir la contraseña en el prompt. Usar `docker cp` para copiar los archivos a un directorio protegido y registrar su hash. Mantener los volúmenes fuente intactos.
3. Preparar el destino en un **proyecto distinto**. Para migrar, arrancar solo MongoDB y su bootstrap en el proyecto R3. Para volver a standalone, crear un proyecto nuevo con los dos Compose base y arrancar solo `pixels-nosqldb`. El destino debe tener sus propios volúmenes y cuentas. Con `docker cp`, llevar los archivos al PRIMARY del destino R3 o al standalone. Usar por base `mongorestore --host 127.0.0.1 --username <admin> --authenticationDatabase admin --archive=/tmp/<base>.archive.gz --gzip --nsInclude='<base>.*' --stopOnError`. Ejecutar sobre bases de aplicación vacías y conservar los usuarios creados en el destino.
4. Validar recuentos, índices, muestras y credenciales desde las APIs antes de dirigir tráfico. Si el corte falla, conservar ambas copias y reactivar la fuente tras comprobar que sigue siendo la copia autorizada. Para rollback después de aceptar tráfico en R3, repetir el respaldo desde R3 y restaurar en el standalone limpio. Quitar el override por sí solo cambia el arranque y no transporta las escrituras del intervalo R3.

## Smoke preliminar y seguridad

`compose-model.py` requiere Python 3 con PyYAML. Valida los tres archivos de Compose y solo imprime comprobaciones sanitizadas. En Compose 2.2.3, al seleccionar un servicio, Compose todavía crea las redes declaradas en el modelo completo. `--smoke-up` usa los cinco servicios y la red de MongoDB extraídos del modelo efectivo. Conserva nombres, dependencias, healthchecks, montajes y comandos.

```powershell
# Preparar un .env de prueba fuera del repositorio con valores sintéticos distintos.
$r3Env = 'ruta-al-archivo.env'
python mongo/r3/compose-model.py --context desktop-linux --project p4r3cluster --env-file $r3Env --smoke-up
docker --context desktop-linux logs p4r3cluster-mongo-keyfile-init-1
docker --context desktop-linux logs p4r3cluster-mongo-rs-init-1
docker --context desktop-linux inspect --format '{{.State.Status}} {{.State.ExitCode}}' p4r3cluster-mongo-rs-init-1
python mongo/r3/compose-model.py --context desktop-linux --project p4r3cluster --env-file $r3Env --smoke-check
docker --context desktop-linux start --attach p4r3cluster-mongo-rs-init-1
docker --context desktop-linux inspect --format '{{.State.Status}} {{.State.ExitCode}}' p4r3cluster-mongo-rs-init-1
python security-tests/r3_mongo_cluster.py --context desktop-linux --project p4r3cluster --mongo-only
```

Esperar `exited 0` antes de `--smoke-check`. El smoke inserta un documento de prueba en `r3_smoke` de cada base y confirma su lectura con mayoría desde los tres miembros. Usarlo solo con datos sintéticos. Tras `start`, comprobar que reaparece el mismo `replicaSetId` y el inicializador termina con código 0. S3 usa la topología histórica por defecto. En un stack R3 ejecutar `python3 security-tests/s3_segmentacion.py --project p4r3cluster --topologia r3` y el complemento `r3_mongo_cluster.py`. En un stack completo se comprueban los accesos TCP, el aislamiento y el RBAC con las URI efectivas. Ejecutar las verificaciones cuando `mongo-rs-init` haya salido de `net-mongo`.

## Validaciones del cliente y del Write-Behind

El build de Pixels con R3 usa [Dockerfile.r3](../../pixels-module/pixel-backend/Dockerfile.r3) y el lockfile de `pixels-module`. El driver efectivo es MongoDB Rust Driver 3.9.1. Ejecutar las comprobaciones desde la raíz del repositorio.

```bash
cargo check --manifest-path pixels-module/Cargo.toml --locked
cargo test --manifest-path pixels-module/Cargo.toml --locked
cargo clippy --manifest-path pixels-module/Cargo.toml --locked --all-targets
docker build -f pixels-module/pixel-backend/Dockerfile.r3 \
  -t collaboard-r3-pixels:prompt05 pixels-module
python3 mongo/r3/prompt05-smoke.py --env-file "$R3_TEST_ENV_FILE"
```

En Windows, invocar `python mongo/r3/prompt05-smoke.py --context desktop-linux --env-file $r3Env` después del build equivalente con `docker --context desktop-linux build`. El smoke solo admite el Replica Set sintético de `p4r3cluster`. Usa coordenadas libres y conserva las escrituras del fixture para inspección. Desconecta solo la API de prueba durante el arranque, identifica el PRIMARY por rol y etiquetas, detiene ese miembro y lo restaura en un bloque `finally`. No publica puertos.

La prueba Rust `rs0_replay_and_stale_write_keep_the_newest_version` usa una coordenada fija de ese sandbox y se ejecuta con su cuenta de Pixels mediante `R3_PIXELS_MONGO_URI`. La prueba Java `ChatR3IntegrationTest` usa un tablero único por ejecución y la cuenta de Chat en `TEST_R3_CHAT_MONGO_URI`. En ambos casos cargar las URI en el entorno de un proceso unido a `p4r3cluster_net-mongo`. Usar credenciales de aplicación del sandbox con los tres hosts. Las pruebas conservan sus documentos y omiten las URI de las salidas.

```bash
cargo test --manifest-path pixels-module/Cargo.toml --locked \
  rs0_replay_and_stale_write_keep_the_newest_version -- --ignored
mvn -f chat-module/pom.xml -B -ntp -Dtest=ChatR3IntegrationTest test
```

Pixels emite `resumen de persistencia R3` en sus logs con contadores acumulados y profundidad de cola. En un stack integrado, usar `"${compose_r3[@]}" logs --no-color pixels-api`. Para las pruebas de carga, capturar las muestras de `pending`, confirmaciones, fallos, desconocidos y rechazos, además de `flushes` y `flush_total_ms` para estimar la duración media de flush en cada ventana. El campo `databaseConnected` indica conectividad observada. HTTP 200 y la difusión WS indican admisión en RAM, y la durabilidad se comprueba por confirmación MongoDB. Un rechazo por capacidad usa HTTP 503 con el cuerpo `ERROR` existente.

Conservar `r3_persistence` junto con `pixels` al respaldar o restaurar la base de Pixels. El contador de época separa operaciones antes y después de reiniciar la API. Los duplicados históricos de coordenadas impiden crear el índice único y requieren diagnóstico y respaldo manual. Durante SIGTERM el worker drena hasta 7 s. Los eventos solo en RAM pueden perderse al terminar abruptamente el proceso.

Los objetivos RTO ≤ 10 s y RPO = 0 escrituras confirmadas se evaluarán bajo carga y con verificación de IDs. El smoke preliminar usa un conjunto de escrituras sintéticas y deja la matriz k6 para la fase siguiente.

## Control A, degradación y diagnóstico

- `python3 mongo/r3/compose-model.py --env-file "$R3_TEST_ENV_FILE" --control` comprueba paridad de MongoDB y de los clientes. `--project p4r3control --control-smoke` arranca únicamente el Mongo de A con su bootstrap. A usa `docker-compose.r3-control.yml` en lugar del override PSS, un miembro de `rs0` y volúmenes propios. Ambos modelos fijan por defecto MongoDB 7.0.43, 1 CPU, 1 GiB, 0,5 GiB de caché y 1024 MB de oplog.
- Preparar índices, bootstrap y las APIs con los tres miembros disponibles. Para degradar C o D, actuar sobre el ID verificado por `com.docker.compose.project=p4r3cluster`, etiqueta de servicio, montajes y rol actual. Evitar un `compose up` general durante la ventana porque puede iniciar miembros y volver a evaluar dependencias. Si es imprescindible iniciar un consumidor con el clúster degradado, conservar el mismo fixture preparado y usar `compose up -d --no-deps <api>` después de verificar primario y mayoría. Restaurar el contenedor exacto y la política anterior.
- `docker exec <pixels-api-id> wget -qO- http://127.0.0.1:8000/internal/r3/persistence` devuelve la telemetría local. El reloj de espera desde admisión activa backpressure a 16 s de antigüedad, y el presupuesto de escritura empieza en el primer intento de cada registro.
- `prompt05-smoke.py --audit` y `prompt06-chat-failover.py` miden SIGKILL en `p4r3cluster` y restauran el PRIMARY afectado. Usar los resultados del [informe de remediación](../../docs/p4/R3-REMEDIACION.md) y el [runbook](../../docs/p4/R3-EXPERIMENT-RUNBOOK.md) para repetir y medir bajo carga.
