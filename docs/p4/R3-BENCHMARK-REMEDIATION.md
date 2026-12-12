# R3 · Remediación del banco experimental

CollaBoard P4, Equipo 1e. Responsable: Marlon David Pabón Muñoz. El trabajo continúa en feat/p4-Marlon-tarea sobre c1557b80b43a3092bb347a975adeed18074e8212. La revisión [posterior a la remediación](R3-REVISION-POST-REMEDIACION.md) conserva su texto y sus resultados originales.

## N-01 a N-06

| Hallazgo | Corrección y archivos | Verificación de esta fase |
|---|---|---|
| N-01 | docker-compose.r3-benchmark.yml eleva la zona API a 20 000 r/s con burst 6000 y fija 6000 conexiones en las capas aplicables. Mantiene TLS, auth, rutas y límites normales de S2 en el modelo de seguridad. Publica solo por IPv4 loopback. verify_model.py comprueba el modelo efectivo. workloads/gateway.js separa la sonda del borde TLS, el salto al gateway y la ruta real stats. run.py clasifica 429 por ID y upstream_status. | PASS estático. Compose 2.32.4 verificó dos bindings loopback y parámetros iguales para A0/A/PSS. Compose 2.2.3 acepta el tag pero conserva cuatro bindings, dos públicos. El banco rechaza ese modelo. Inspección k6 y prueba de atribución 429 PASS. Caudal del gateway y ausencia de 429 bajo el rango experimental, NOT RUN. |
| N-02 | observer.Dockerfile, observer.py y provision_observer.py separan el observador de mongod. CPU dedicada, 0,50 CPU, 192 MiB, usuario sin privilegios y cuentas verificadas read o clusterMonitor. Change streams de mayoría entregan cambios del run_id. Una sesión final consulta solo las identidades de la repetición. | PASS de construcción y arranque sin red con PyMongo 4.11.3. Piloto real de interferencia y de cuentas de observación NOT RUN. A0 standalone usa lecturas dirigidas después de medir. |
| N-03 | run.py y results.py esperan la cola de Pixels y la reconciliación final. pending abarca cola, operaciones en curso y conciliación. Las deltas registran CONFIRMED, FAILED, UNKNOWN y reintentos. El tiempo es configurable. Un faltante, un timeout, una cola pendiente o UNKNOWN marcan INCOMPLETE. | PASS unitario del conteo terminal, los pendientes y la exclusión del throughput durable. Drenaje saturado integrado, NOT RUN. La profundidad de A0 se reporta como no observable. |
| N-04 | run.py, observer.py y results.py conservan UTC y perf_counter_ns. T0 proviene de die/137 del motor local. T1 se observa vía hello directo, objetivo de 75 ms por superviviente y solo durante la elección. T2/T3 se correlacionan de forma independiente con confirmaciones de mayoría. T4 usa estado SECONDARY sano y diferencia de optime inferior a 1 s. | PASS unitario de orden, intervalo de sonda y cálculo. D instrumentado, NOT RUN. T1 tardío de Chat del smoke histórico queda inválido como medida de elección. El script y las evidencias históricas de SIGKILL se conservaron. |
| N-05 | R3-UBUNTU-DEPLOYMENT.md restaura los separadores de línea para S1 y para docker exec. Documenta Bash, archivos externos, versiones, TLS y Compose. | PASS bash -n en cuatro bloques de despliegue y cuatro del runbook, UTF-8/LF. Despliegue Ubuntu, NOT RUN. |
| N-06 | workloads/pixels.js, chat.js y mixed.js usan escenarios independientes. Cada aplicación tiene VUs, métricas y P95 diagnóstico propios. Los IDs y las secuencias se reconcilian por servicio. | PASS en inspección de k6 0.54.0. Se comprobó que mixed tiene dos escenarios de 60 s independientes. Carga real, NOT RUN. |

## Capacidad y validez de una repetición

- **Gateway y reverse proxy**. Reportar transporte TLS, salto de proxy, ruta real de control y los errores 429 originados en cada capa. Un 429 local, un 429 sin atribución o la saturación del generador invalidan una atribución de la rodilla a R3. Mantener las mismas cifras del overlay en A0–D.
- **Aplicación**. Comparar los workloads de Chat y Pixels por separado. Mantener las pausas de cliente y el criterio de admisión. La latencia de Chat incluye el PDP. Mixed estudia interferencia adicional.
- **Persistencia**. Contar las confirmaciones observadas antes del cierre y las reconciliadas al final por separado. Un error de drenaje queda INCOMPLETE. Documentar las confirmaciones observadas antes de T0 como universo de RPO. La falta de un documento pendiente queda como estado incompleto. A0 carece de change streams, por lo que la tasa durable dentro de la ventana se reporta como no observable.

Benchmarks pueden alterar la utilización de MongoDB con sus lecturas. La afinidad separa el costo local del observador, y el piloto B con y sin streams cuantifica el costo en el servidor. El cruce de relojes se valida solo en Linux con Docker local. Un orden T0–T1–T2/T3 incoherente o una cota T1 superior a 100 ms invalida el RTO correspondiente.

## Ubuntu y seguridad

Ejecutar el [despliegue normal](R3-UBUNTU-DEPLOYMENT.md) y security-tests/r3_regression.sh con los límites originales y sin observador conectado. S3 conserva el modo histórico y el modo exacto --topologia r3, con matriz TCP y membresía de red. La fase integrada prepara S1, S2, S3, S4 y S5. S5 combina la matriz local con una sonda TLS real de Chat/PDP. La suite integrada sigue NOT RUN. El [runbook experimental](R3-EXPERIMENT-RUNBOOK.md) contiene los comandos de modelo, preparación de cuentas, prueba de gateway, pilotos y matriz.

Antes de las mediciones definitivas, completar la regresión, las sondas de gateway en el rango planificado, los pilotos A0/A/B, la comparación de interferencia en B, C, tres pilotos D y T8. Conservar los estados INCOMPLETE y las salidas crudas. Las restricciones P1, batching, cooldown, Event Coalescing, Write Concern, datos y código productivo se preservan.

| Criterio | Estado |
|---|---|
| N-01 a N-06 | PASS de implementación y verificaciones disponibles descritas arriba |
| S3 R3 | READY para ejecución integrada. NOT RUN. |
| S1–S5 | READY para ejecución integrada. NOT RUN. |
| PIXELS / CHAT / MIXED WORKLOAD | READY para pilotos. |
| MATRIZ A0–D | READY como configuración. Carga definitiva pendiente de aceptación. |
| UBUNTU DEPLOYMENT | READY como procedimiento. Despliegue NOT RUN. |
| K6 DEFINITIVO | NOT READY. Pilotos y regresión pendientes. |

[Evidencia de validación de Prompt 19](evidencia/R3/prompt19-validacion.txt)
