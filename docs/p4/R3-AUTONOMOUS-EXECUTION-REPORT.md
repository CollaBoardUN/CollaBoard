# R3 · Informe de ejecución autónoma

CollaBoard P4, Equipo 1e, Universidad Nacional de Colombia. Responsable: Marlon David Pabón Muñoz. Repositorio original `C:\Users\marlo\CollaBoard`, rama `feat/p4-Marlon-tarea`, HEAD `c1557b80b43a3092bb347a975adeed18074e8212`.

## Estado recuperado y cambios

Se recuperaron la infraestructura PSS y los cambios en curso de la remediación independiente. Ya estaban implementadas la admisión antes de cambiar el lienzo, la retención en cola y las consultas de mayoría de Chat. Durante la continuación se verificaron el control A, el lote FIFO real, replay, SIGKILL aislado para ambos consumidores y la reintegración. También se prepararon el banco k6 y los procedimientos para Ubuntu. La [matriz C1–C7](R3-REMEDIACION.md) reúne archivos, hallazgos, aceptación y evidencias.

El defecto P1 permitía que un evento consumiera 20 s antes de acceder a MongoDB. La reserva permanece con la operación durante la espera, el lote, el intento y la reconciliación. El primer intento inicia los cinco intentos o 20 s de persistencia. La antigüedad de 16 s o los límites de memoria disparan HTTP 503 antes de cambiar el canvas o difundir. El FIFO de 100, flush de 2 s, cooldown de 5 s y coalescing WS de 50 ms se mantienen. El worker conserva las escrituras individuales y las protege con época y secuencia. Una operación `CONFIRMED` tiene confirmación de mayoría y journal o reconciliación de la versión exacta por mayoría. Los estados `FAILED` y `UNKNOWN` quedan registrados por separado. El Write-Behind en RAM conserva su limitación frente a pérdida abrupta del proceso.

El diseño mantiene MongoDB 7.0.43, un PRIMARY y dos SECONDARY, election timeout de 3000 ms, keyfile y redes/credenciales separadas. PSS aporta dos miembros de datos capaces de confirmar mayoría después de perder uno. Los tres procesos dependen de la misma VM y su almacenamiento. El [diseño actualizado](R3-DISENO.md) describe las tácticas y los costos de R3.

## Compilación y pruebas

| Alcance | Resultado |
|---|---|
| Rust | `cargo check --locked`, `cargo test --locked`, Clippy de todos los targets y build release bloqueado por Cargo.lock PASS. Rust 1.94.1 y MongoDB Rust Driver 3.9.1. 17 unitarias pasaron. Las dos pruebas ignoradas por requerir un Replica Set se ejecutaron por separado y pasaron. El chequeo de formato pasó para los archivos R3 verificados; el formato global sigue mostrando diferencias históricas en `config.rs` y `models.rs`. |
| R3 unitario y simulación | Cola llena/cerrada y reserva compartida, cabeza con espera superior a 20 s, intento tras esa espera, backpressure HTTP 503, lote parcial y resultados ambiguos, drenaje, clasificación y presupuesto acotado. |
| Pixels y MongoDB real | Arranque sin MongoDB, recuperación sin reinicio, hidratación con posiciones modificadas, idempotencia, replay obsoleto, 100 registros en FIFO, cooldown y SIGTERM. [Lote](evidencia/R3/prompt06-1-fifo100.txt), [replay](evidencia/R3/prompt06-1-replay.txt), [smoke y failover](evidencia/R3/prompt06-1-failover.txt). |
| Chat y MongoDB real | Consulta idempotente de mayoría, escritura y repetición de `client_message_id`, copia única. `CircuitBreakerR4Test` PASS. [Idempotencia](evidencia/R3/prompt06-1-chat.txt), [SIGKILL](evidencia/R3/r3-chat-sigkill.txt). |
| P2, R2, R4 | P2 preservado y cubierto por comprobaciones de FIFO/cooldown y del mecanismo WS. Liveness de Pixels se mantuvo durante la pérdida de MongoDB. Los archivos de R2 y R4 permanecen fuera de las correcciones y pasó la regresión Java del Circuit Breaker. Discovery y el gateway integrado quedan por validar. |
| Compose y control A | Modelos efectivos PSS, A y A0 validados. Los 17 servicios originales se conservan. A inició un único miembro PRIMARY con los parámetros por nodo del PSS, keyfile, RBAC y configuración de mayoría. El smoke de A conservó sus volúmenes. A0 y las dos APIs bajo A quedaron NOT RUN en ejecución integrada. [Control A](evidencia/R3/prompt06-1-control.txt). |
| Seguridad | Modo histórico y modo R3 de S3 verificados estáticamente. La sonda Mongo-only comprobó red interna, cero puertos publicados y keyfile `999:999:0400` en los tres nodos. Los smoke de MongoDB verificaron autenticación y permisos cruzados denegados. Suite S1–S5 y matriz TCP completa de S3 NOT RUN. |
| k6 y portabilidad | Carga del script e inspección de escenarios con k6 0.54.0 PASS. Pruebas del analizador y sonda de ambas bases con mayoría contra MongoDB real PASS. UTF-8, LF y sintaxis Python/Bash comprobados. Piloto TLS de extremo a extremo y matriz de rendimiento NOT RUN. |

## Failover preliminar

Los dos SIGKILL ocurrieron en ejecuciones distintas de `p4r3cluster`. Los scripts verificaron etiquetas, ID exacto, montajes y rol. Ambos procesos consumidores siguieron operando y se comprobó la reintegración del nodo original como SECONDARY. El cierre de la ejecución dejó los tres miembros saludables.

| Evento | Pixels | Chat |
|---|---:|---:|
| T0 · `die` con código 137 | 1797020414401 ms | 1797034189443 ms |
| T1 · observación del nuevo PRIMARY | +6 924 ms | +25 360 ms, observación tardía |
| T2 · primera nueva escritura Chat verificada | — | +5 870 ms |
| T3 · primera nueva escritura Pixels observada por mayoría | +7 025 ms | — |
| T4 · reintegración y sincronización | +25 653 ms | +40 718 ms |

Pixels conservó una operación pendiente a los 21 094 ms con cero intentos, devolvió 503 ante nueva admisión y continuó al volver MongoDB. Durante su failover confirmó 100 de 100 con el antiguo PRIMARY detenido y registró dos reintentos, cero fallidas y cero desconocidas del lote. Después de T4 se reconciliaron de nuevo los 100 identificadores de Pixels, con coordenadas, época, secuencias FIFO y colores correctos. Chat reconcilió sus dos mensajes identificados después de T4, sin duplicados. Su diferencia observada es `1797034195313 − 1797034189443 = 5870 ms`, equivalente a 5,870 s. T1 de Chat es una cota de observación que llegó después de T2. El RTO y RPO bajo carga quedan pendientes. [Reconciliación Pixels](evidencia/R3/r3-pixels-reconciliacion.json)

## Archivos y diff

- **Código**. Rust `db.rs`, `db/worker.rs`, `db/tests.rs`, `main.rs`, `models.rs`, `routes.rs` y el `state.rs` recuperado. Java `ChatService.java` y `ChatR3IntegrationTest.java`. S3 usa `security-tests/s3_segmentacion.py`. Se conservó el verificador adicional `security-tests/r3_mongo_cluster.py`.
- **Infraestructura y scripts**. `docker-compose.r3.yml`, `docker-compose.r3-control.yml`, `mongo/r3/{keyfile-init.sh,rs-init.js,compose-model.py,prompt05-smoke.py,prompt06_failover.py,prompt06-chat-failover.py}`. Se conservaron el ajuste inicial de healthcheck en `docker-compose.yml` y `Dockerfile.r3` con Cargo.lock.
- **Banco y documentación**. `rendimiento/r3/{run.sh,run.py,workload.js,test_run.py,compose.a0.yml}`, diseño, README de R3, matriz C1–C7, evidencia, este informe, [despliegue Ubuntu](R3-UBUNTU-DEPLOYMENT.md) y [runbook experimental](R3-EXPERIMENT-RUNBOOK.md). La revisión independiente conserva el texto original y enlaza la remediación en una adenda.
- El diff acumulado de archivos rastreados desde la base contiene ocho archivos, 831 inserciones y 226 eliminaciones. Los archivos nuevos de R3 siguen en el árbol de trabajo y quedan fuera de ese total. `git diff --check` pasó. Los directorios locales de rendimiento se conservaron. Git reportó acceso denegado a `output/tmplrymrlrn/`, que quedó fuera de la tarea.

## Bloqueos, riesgos y siguiente ejecución

Docker Desktop agotó el pool IPv4 predeterminado durante el intento de un stack adicional. Un subnet de diagnóstico sin solapamiento permitió el smoke MongoDB de A. Se conservaron los volúmenes y se detuvo únicamente su contenedor de prueba. La suite integrada con TLS, el modo histórico S3 en ejecución y A0 no se ejecutaron en Windows. Las operaciones de Docker que llegaron a ejecutarse usaron el permiso específico disponible. Los proyectos `collaboard` y `collaboard-perf` conservaron sus contenedores. El ambiente Ubuntu y el piloto integrado serán necesarios antes de la matriz definitiva.

El banco ejecuta warm-up separado, 60 s y una repetición por invocación. Admite tres repeticiones por nivel, tasas aceptadas y durables, latencias, CPU, RAM, retraso de la cola e IDs de reconciliación. Su muestreo añade carga y limita la resolución temporal. El piloto verifica la cadencia, el gateway TLS, la carga de la sonda y el drenaje entre condiciones. Después, la matriz permite determinar la rodilla y aplicar Little y utilización. El informe conserva las dos medidas aisladas y evita extrapolarlas a esas condiciones. [Checkpoint de cierre](evidencia/R3/r3-checkpoint-cierre.txt)

## Matriz de cierre

| Criterio | Estado |
|---|---|
| INFRAESTRUCTURA R3 | PASS |
| P1 | CORREGIDO |
| C1–C6 | PARTIAL · C3 requiere S3 integrado |
| C7 | PASS |
| COMPILACIÓN | PASS |
| PRUEBAS RUST | PASS |
| CHAT | PASS · aislado con MongoDB real |
| PIXELS | PASS · aislado con MongoDB real |
| S3 | NOT RUN · suite integrada, sonda Mongo-only PASS |
| BASELINE A | PASS · modelo y bootstrap MongoDB |
| FAILOVER SIGKILL | PASS · aislado en ambos consumidores |
| RTO | 7,025 s Pixels y 5,870 s Chat en smokes separados |
| RPO | 0 pérdidas observadas en las cohortes verificadas, matriz definitiva NOT VERIFIED |
| BANCO K6 | NOT READY para la matriz definitiva · implementado y validado estáticamente, piloto pendiente |
| UBUNTU | READY · procedimiento preparado, despliegue pendiente |
| P2 PRESERVADO | YES |
| GIT PRESERVADO | YES |
| LISTO PARA REVISIÓN FINAL | NO · aceptación integrada y piloto pendientes |

## Seguimiento de Prompt 19

La [remediación N-01 a N-06](R3-BENCHMARK-REMEDIATION.md) sustituye el banco preliminar por escenarios independientes y separa capacidad del gateway, admisión de aplicación y confirmación de MongoDB. Compose 2.32.4 verificó los bindings loopback y la paridad del límite experimental para A0, A y PSS. Con Compose 2.2.3 el banco se bloquea porque permanecen bindings públicos. Pasaron diez unitarias, los chequeos Bash/Python y la inspección de k6. La ejecución sin red de la imagen del observador pasó.

Los tiempos históricos de Pixels y Chat conservan su alcance. El piloto D nuevo debe demostrar la cadencia de hello y el orden de sus hitos antes de medir bajo carga. Se preparó la regresión S1–S5 con los límites normales y S3 estricto. Ubuntu, aceptación integrada, pilotos de gateway/drenaje/observador y matriz k6 permanecen NOT RUN. [Evidencia de Prompt 19](evidencia/R3/prompt19-validacion.txt)
