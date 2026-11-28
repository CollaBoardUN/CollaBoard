**CollaBoard · Prototipo 4 — Plan de trabajo y reparto (Equipo 1e · 6 Integrantes)** 

**Qué es esto:** el plan único de arquitectura, implementación, pruebas y documentación para la **Entrega 4 / Prototipo 4 (** **_Quality Attributes, Part 2_ )** . Define qué construye cada uno de los **6 integrantes del Equipo 1e** , con qué criterio se acepta su trabajo, cómo se refleja en las 4 vistas arquitectónicas y cómo se ensambla el entregable final `p4_1e.pdf` . - **Fecha límite de entrega del PDF (** **`p4_1e.pdf` en MiCampus UNAL):** lunes **14 de diciembre de 2026** (subido por un solo integrante). - **Sustentación en clase:** martes **15 de diciembre de 2026** . - **Punto de partida obligatorio:** código de `Main entrega 3/CollaBoard-main` (17 contenedores, 8 redes segmentadas, escenarios de seguridad S1–S5 activos). 

# **0. Reglas de oro del Prototipo 4 (lectura obligatoria)** 

1. **Qué exige el profesor en el Prototipo 4 (** **`[SwArch_2026ii] - Project - Prototype 4.pdf` ):** 

2. **2 escenarios de Rendimiento y Escalabilidad (Performance & Scalability):** 

   - **P1 (Obligatorio):** implementar el **Load Balancer Pattern** con pruebas de rendimiento obligatorias ( _Performance testing is required_ ). 

   - **P2 (Definido por el equipo):** implementar un segundo patrón de rendimiento/escalabilidad definido por el equipo con su respectivo análisis y pruebas. 

3. **4 escenarios de Confiabilidad / Disponibilidad (Reliability: High Availability, Resilience or Fault Tolerance): R1 (Obligatorio):** implementar el **Replication Pattern ({Hot, Warm, Cold} Spare)** . 

   - **R2 (Obligatorio):** implementar el **Service Discovery Pattern** . 

   - **R3 (Obligatorio):** implementar el **Cluster Pattern** . 

   - **R4 (Definido por el equipo):** implementar un cuarto patrón de tolerancia a fallos/resiliencia definido por el equipo. 

4. **1 escenario de Interoperabilidad (Interoperability):** 

   - **I1 (Obligatorio):** el sistema debe responder a un escenario de interoperabilidad con sus tácticas y patrones arquitectónicos aplicados. 

5. **Re-verificación obligatoria de Seguridad (Security Regression from P3):** 

   - _"Security scenarios of Prototype 3 must be ensured again during the architectural redesign to be carried out for reliability."_ Es decir, tras introducir réplicas, clúster, descubrimiento de servicios y balanceo, los 5 scripts de seguridad del P3 ( `s1_tls.py` , `s2_proxy.mjs` , `s3_segmentacion.py` , `s4_sesion.mjs` , `s5_rbac.py` ) **deben volver a correr y pasar al 100 %** . 

6. **Estructura de un escenario válido (igual que en P3):** Cada escenario ( `P1, P2, R1, R2, R3, R4, I1` ) solo cuenta si entrega: 

7. **(a)** Tabla formal del escenario de 6 partes ( _Fuente, Estímulo, Artefacto, Entorno, Respuesta, Medida de la respuesta_ ). 

8. **(b)** El fallo/limitación reproducido antes del cambio (o en la línea base P3). 

9. **(c)** El patrón y las tácticas de Bass ( _Software Architecture in Practice_ ) implementados en el código/infraestructura. 

10. **(d)** Script automático de verificación en `reliability-tests/` , `interoperability-tests/` o `rendimiento/` que imprima `OK` / `FAIL` y mida cuantitativamente la respuesta (p. ej. tiempo de _failover_ / RTO, 0 % de pérdida de datos / RPO, 

_throughput_ con $N$ réplicas, validación contractual OpenAPI/JSON Canvas). 

11. **(e)** Cambios reflejados en las **4 vistas arquitectónicas** ( `.drawio` + `CAMBIOS-<ID>.md` ) y un **diagrama de secuencia** del escenario. 

12. **(f)** Fragmento en `docs/p4/fragmentos/<ID>-<tema>.md` y su **ADR** en `docs/adr/0021..0027-*.md` . 

**1. Resumen del reparto para los 6 integrantes** 

Son **7 escenarios en total** ( `P1, P2, R1, R2, R3, R4, I1` ) más la re-verificación de seguridad S1–S5, repartidos entre los **6 integrantes** aprovechando exactamente los módulos que cada uno ya domina del P3: - **Stephan** toma **R2 (Service Discovery)** + **P2 (Micro-Batching / Write-Behind & Coalescing en tiempo real)** , que además se conectan directamente con su trabajo de redes (S3) y de rendimiento en `pixels-api` / `pizarra-api` del P3. - **Juan Sebastián** toma el escenario central de rendimiento **P1 (Load Balancer Pattern con estudio completo en** **`k6` sobre $1 \to 2 \to 3$ réplicas de** **`collaboration-api` )** + la **suite unificada de regresión de seguridad S1–S5** sobre toda la arquitectura nueva del P4. - **David, Cristian, Marlon y Jhon** toman cada uno un escenario de Confiabilidad o Interoperabilidad sobre su propio módulo. 

|**#**<br>**Integrante**|**Requisito(s) del**<br>**enunciado P4**|**Patrón arquitectónico**<br>**principal**|**Tácticas (Bass,**<br>**_Software Architecture_**<br>**_in Practice_)**|**Artefacto / Módulo principal**|
|---|---|---|---|---|
|**1**<br>**Jhon Edison**<br>**Prieto**<br>**Artunduaga**|**Interoperabilidad**<br>**(I1 — Obligatorio)**|**Adapter / Canonical**<br>**Open Data Format**<br>**(JSON Canvas 1.0 &**<br>**OpenAPI 3.1**<br>**Contract)**|_Locate: Discover_<br>_service_;_Manage_<br>_Interfaces: Tailor_<br>_interface, Orchestrate,_<br>_Standardize format_|`pizarra-api`+<br>`gateway` : contrato<br>OpenAPI 3.1 y endpoints<br>`/export`e<br>`/import`en estándar abierto**JSON**<br>**Canvas 1.0**(<br>`.canvas` )|
|**2**<br>**Juan**<br>**Sebastián**<br>**Leguizamón**<br>**Silva**|**Rendimiento 1 (P1**<br>**— Obligatorio:**<br>**Load Balancer)**+<br>**Orquestación de**<br>**Regresión S1–S5**|**Load Balancer**<br>**Pattern**(Active-Active<br>Stateless Replicas tras<br>`gateway` ) +**Security**<br>**Regression Suite P3**<br>**$\to$ P4**|_Control Resource_<br>_Demand / Manage_<br>_Resources: Increase_<br>_resources, Introduce_<br>_concurrency, Schedule_<br>_resources_|`gateway`+<br>`collaboration-api`<br>($\times 1, 2, 3$ réplicas con<br>`SKIP`<br>`LOCKED`en outbox) + banco<br>`rendimiento/load-balancer/`(<br>`k6` ) +<br>`scripts/verify_p4_security.py`|
|**3**<br>**Stephan**<br>**Alain Roland**<br>**Garcia**<br>**Martiquet**|**Confiabilidad 2 (R2**<br>**— Obligatorio:**<br>**Service Discovery)**<br>+**Rendimiento 2**<br>**(P2 — Libre**<br>**equipo)**|**Service Discovery**<br>**Pattern**(DNS-SD<br>dinámico +_Health_<br>_Probes_) +**Event**<br>**Coalescing & Write-**<br>**Behind Pattern**|_Locate: Discover_<br>_service_;_Detect Faults:_<br>_Heartbeat / Ping-Echo_;<br>_Recover:_<br>_Reconfiguration_;<br>_Performance: Reduce_<br>_computational_<br>_overhead, Bound_<br>_queue sizes_|`reverse-proxy`/<br>`gateway`(resolución<br>dinámica<br>`127.0.0.11 valid=5s`+<br>failover sin<br>`502` ) +<br>`pixels-api`/<br>`pizarra-api`(_Event Coalescing & Write-_<br>_Behind_medido con<br>`k6` )|
|**4**<br>**David**<br>**Eduardo**<br>**Calderón**<br>**Parra**|**Confiabilidad 4 (R4**<br>**— Libre equipo)**+<br>**Re-verificación S5**|**Circuit Breaker +**<br>**Timeout + Fallback**<br>**Cache (Graceful**<br>**Degradation PEP**<br>**$\leftrightarrow$**<br>**PDP)**|_Detect Faults:_<br>_Ping/Echo, Monitor_;<br>_Recover from Faults:_<br>_Degradation, Exception_<br>_Handling, Retry_;<br>_Prevent Faults:_<br>_Removal from Service_|`pizarra-api`y<br>`chat-api`(PEPs) hacia<br>`collaboration-api`(PDP):_Circuit_<br>_Breaker_(<br>`CLOSED / OPEN /`<br>`HALF_OPEN` ),_fail-fast_($< 5\text{ ms}$) y<br>degradación segura a solo-lectura|
|**5**<br>**Cristian**<br>**Camilo**<br>**García**<br>**Palacios**|**Confiabilidad 1 (R1**<br>**— Obligatorio:**<br>**Replication**<br>**Pattern)**+**Re-**<br>**verificación S4**|**Replication Pattern**<br>**— Hot/Warm Spare**<br>en PostgreSQL<br>(<br>`board-db`primario<br>+<br>`board-db-`<br>`replica`con_WAL_<br>_Streaming Replication_<br>y_failover_)|_Detect Faults:_<br>_Heartbeat, Timestamp_;<br>_Recover from Faults:_<br>_Warm/Hot Spare,_<br>_State_<br>_Resynchronization,_<br>_Rollback_|`board-db`+<br>`board-db-replica`en<br>`net-board` , promoción de réplica<br>(<br>`pg_promote` ) y reconexión automática<br>del pool (<br>`pool_pre_ping=True` )|



|**#**|**Integrante**|**Requisito(s) del**<br>**enunciado P4**|**Patrón arquitectónico**<br>**principal**|**Tácticas (Bass,**<br>**_Software Architecture_**<br>**_in Practice_)**|**Artefacto / Módulo principal**|
|---|---|---|---|---|---|
|**6**|**Marlon**<br>**David Pabón**<br>**Muñoz**|**Confiabilidad 3 (R3**<br>**— Obligatorio:**<br>**Cluster Pattern)**|**Cluster Pattern**<br>(Clúster de alta<br>disponibilidad<br>**MongoDB Replica**<br>**Set**<br>**`rs0`**de 3 nodos<br>con votación por<br>quórum y elección<br>automática de líder)|_Detect Faults: Voting,_<br>_Heartbeat_;_Recover_<br>_from Faults: Active_<br>_Redundancy (Cluster),_<br>_State Synchronization_;<br>_Prevent: Transactions_|`net-mongo`(<br>`pixels-nosqldb`en<br>clúster Replica Set<br>`rs0`con elección<br>automática de<br>`PRIMARY` ) +<br>`chat-api`y<br>`pixels-api`conectados por URI multi-<br>nodo|



# **2. Detalle técnico de cada paquete individual (A–G)** 

Cada paquete sigue exactamente la misma estructura que nos funcionó en el P3: **A. Objetivo · B. Escenario (tabla de 6 partes) · C. Trabajo paso a paso · D. Script de verificación y evidencia · E. Cambios en los 4 diagramas + secuencia · F. Preguntas de defensa** . 

## **Paquete 1 — Interoperabilidad (I1): Estándar Abierto JSON Canvas 1.0 + Contrato OpenAPI 3.1** 

**Responsable: Jhon Edison Prieto Artunduaga** · **Rama:** `p4/i1-interoperabilidad` 

### **A. Objetivo (directo y concreto)** 

Permitir que cualquier tablero de CollaBoard pueda **exportarse e importarse** en el formato estándar abierto **<u>JSON Canvas 1.0</u>** (usado por herramientas externas como Obsidian Canvas, Affine, Excalidraw adapters, etc.) y exponer un catálogo formal **OpenAPI 3.1** con negociación de contenido y cabeceras estándar ( `Content-Type: application/vnd.jsoncanvas+json` y `application/json` ), demostrando interoperabilidad sintáctica y semántica con sistemas externos sin acoplarlos al modelo interno de `CanvasDB` . 

### **B. Escenario de Interoperabilidad I1 (tabla para el PDF)** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|Herramienta externa de diagramación compatible con el estándar abierto_JSON Canvas 1.0_(o cliente externo de integración<br>REST)|
|**Estímulo**|Solicita exportar un tablero de CollaBoard al formato estándar<br>`.canvas`(<br>`GET /api/canvas/boards/{id}/export?`<br>`format=jsoncanvas` ) o importar un archivo<br>`.canvas`externo hacia un tablero (<br>`POST`<br>`/api/canvas/boards/{id}/import` )|
|**Artefacto**|Adaptador de interoperabilidad en<br>`pizarra-api`(<br>`app/routers/interoperability.py`+<br>`app/adapters/json_canvas.py` ) y rutas públicas en<br>`gateway`|
|**Entorno**|Operación normal con TLS (S1), Reverse Proxy (S2) y control de acceso RBAC (S5:<br>`viewer`puede exportar; solo<br>`editor` /<br>`owner`pueden importar)|
|**Respuesta**|El adaptador traduce sin pérdida los elementos internos de CollaBoard (<br>`rect` ,<br>`text` ,<br>`ellipse` ,<br>`line` ) hacia nodos y aristas<br>válidos de la especificación_JSON Canvas 1.0_(<br>`nodes[]` ,<br>`edges[]` ), y viceversa al importar, validando el esquema y<br>registrando una nueva versión en<br>`CanvasDB`|



|**Parte**|**Contenido**|
|---|---|
|**Medida**|**100 % de conformidad con el esquema JSON Canvas 1.0**;_round-trip_completo (<br>`exportar → importar → exportar` )|
||conserva el**100 % de los nodos, coordenadas, colores y textos**en $< 100\text{ ms}$; contrato OpenAPI 3.1 válido al 100 %|



### **C. Trabajo a realizar (paso a paso, corto y fácil de implementar y explicar)** 

1. **Traductor / Adaptador (** **`pizarra-module/pizarra-backend/app/adapters/json_canvas.py` ):** 

2. Función `to_json_canvas(board_state) -> dict` : toma la lista `elements` del tablero en CollaBoard y devuelve un objeto JSON Canvas 1.0 estándar: `json { "nodes": [ {"id": "el-1", "type": "text", "x": 100, "y": 120, "width": 200,` <mark>`"height": 80, "text": "Hola", "color": "#1F5FD6"} ], "edges": [ {"id": "ed-1", "fromNode": "el-1", "toNode":`</mark> `"el-2", "label": "conecta"} ] }` 

3. Función `from_json_canvas(payload) -> list[dict]` : recibe un documento JSON Canvas 1.0 externo, valida que tenga `nodes` y `edges` válidos, los convierte al formato de elementos internos de `pizarra-api` y rechaza con `422` 

`Unprocessable Entity` cualquier formato inválido. 

4. **Dos endpoints muy claros en** **`pizarra-api` (** **`app/routers/interoperability.py` ):** 

5. `GET /boards/{board_id}/export` (acción RBAC `canvas:view` , permitida a `viewer` , `editor` , `owner` ): devuelve el JSON Canvas 1.0 con cabecera `Content-Disposition: attachment; filename="board-<id>.canvas"` . 

6. `POST /boards/{board_id}/import` (acción RBAC `canvas:edit` , permitida solo a `editor` y `owner` ): importa un JSON Canvas externo, actualiza el estado del lienzo y guarda automáticamente un _snapshot_ en el historial de versiones. 

7. `GET /openapi.json` : expone la especificación OpenAPI 3.1 del servicio para descubrimiento sintáctico de la interfaz. 

8. **Publicar la ruta en** **`gateway/templates/snippets/api-routes.conf.template` :** 

9. Permitir `export` e `import` en la expresión regular de `/api/canvas/boards/<id>/(state|export|import|versions...)` . 

10. **Script de prueba automática (** **`interoperability-tests/i1_jsoncanvas.py` ):** 

11. Crea un tablero, inserta 4 figuras, lo exporta como `.canvas` , verifica los campos del estándar JSON Canvas 1.0, lo importa en un segundo tablero, vuelve a exportar y comprueba que ambos documentos `.canvas` son idénticos ( _roundtrip_ 100 % fiel) y que un `viewer` recibe `403` si intenta importar (respetando S5). 

12. **ADR 0021 (** **`docs/adr/0021-interoperabilidad-json-canvas-openapi.md` )** y fragmento `docs/p4/fragmentos/I1interoperabilidad.md` . 

### **D. Guion corto para la sustentación en clase (3 ideas clave)** 

1. **Problema:** Antes del P4, los trazos de CollaBoard estaban guardados en un JSON interno propio de `canvas-db` ; ninguna herramienta externa podía abrir un tablero nuestro ni podíamos cargar diagramas hechos en otras aplicaciones. 

2. **Tácticas de Bass y Patrón:** Aplicamos las tácticas de interoperabilidad **Tailor Interface** y **Orchestrate / Manage Interfaces** junto con el patrón **Adapter (Canonical Data Format / Open Standard)** usando el formato abierto **JSON Canvas 1.0** y **OpenAPI 3.1** . 

3. **Demo en vivo (** **`python interoperability-tests/i1_jsoncanvas.py` ):** Con un solo comando se exporta un tablero a `.canvas` , se valida el esquema oficial `nodes/edges` , se importa en otro tablero sin perder ningún elemento ( `100 %` 

`round-trip` ) y se verifica que el RBAC de S5 sigue protegiendo el endpoint ( `viewer` puede exportar `200` , pero al importar recibe `403` ). 

## **Paquete 2 — Rendimiento y Escalabilidad 1 (P1): Load Balancer Pattern + Regresión Global de Seguridad S1–S5** 

**Responsable: Juan Sebastián Leguizamón Silva** · **Rama:** `p4/p1-load-balancer` 

### **A. Objetivo** 

1. Implementar el **Load Balancer Pattern** exigido por el enunciado escalando horizontalmente `collaboration-api` a $N \in {1, 2, 3}$ réplicas activas sin estado ( _stateless_ ) detrás del API Gateway ( `gateway` ), demostrar con pruebas de carga en 

`k6` cómo escala el _throughput_ máximo ($X_{\max}$) y cómo baja la latencia $p_{95}$, y garantizar que el _Outbox_ 

- _Dispatcher_ no publique eventos duplicados al correr múltiples réplicas ( `SELECT ... FOR UPDATE SKIP LOCKED` ). 

2. Orquestar el script de **re-verificación de los 5 escenarios de seguridad del Prototipo 3 (S1–S5)** sobre la arquitectura rediseñada del P4 (requisito explícito del enunciado: _"Security scenarios of Prototype 3 must be ensured again during the architectural redesign to be carried out for reliability"_ ). 

### **B. Escenario de Rendimiento y Escalabilidad P1 (Load Balancer)** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|$N$ usuarios concurrentes ($10 \to 50 \to 100 \to 200 \to 400$ VUs) consultando y operando sobre tableros|
|**Estímulo**|Peticiones concurrentes<br>`GET /api/boards`y<br>`GET /api/boards/{id}`a través de<br>`reverse-proxy`$\to$ `gateway`|
|**Artefacto**|Balanceador de carga Nginx (<br>`gateway` ) + pool de réplicas<br>`collaboration-api`($\times 1, \times 2, \times 3$) +<br>`board-`<br>`db`|
|**Entorno**|Sobrecarga controlada con cada réplica de<br>`collaboration-api`acotada a<br>`1.0 CPU / 512 MB`|
|**Respuesta**|El balanceador reparte las peticiones entre las réplicas sanas (_Round-Robin / Least Connections_) sin afinidad de sesión (_stateless_<br>_JWT_) y reintenta automáticamente en otra réplica si una falla (<br>`proxy_next_upstream` )|
|**Medida**|Con $N=1 \to 2 \to 3$ réplicas, el_throughput_máximo sube de forma cuasi-lineal ($\ge 1,8\times$ con 2 réplicas y $\ge<br>2,4\times$ con 3 réplicas mientras<br>`board-db`no sea el cuello), la latencia $p_{95}$ en la rodilla cae $\ge 45\%$, el reparto<br>entre réplicas tiene desviación $< 10\%$ (medido con<br>`up=`en el access log de<br>`gateway` ) y**0 eventos duplicados**en el<br>outbox|



### **C. Trabajo a realizar** 

1. **Concurrencia segura entre réplicas en** **`colaboracion-module/app/outbox.py` y** **`database.py` :** 

2. Asegurar que el despachador de outbox use `with_for_update(skip_locked=True)` para que con 3 réplicas de `collaboration-api` , dos instancias nunca envíen el mismo evento dos veces. 

3. Incorporar en el código base de `database.py` el ajuste del pool de conexiones ( `pool_size=25, max_overflow=25, pool_timeout=5, pool_pre_ping=True` ) y el `rollback()` limpio al cerrar lecturas que descubrieron en el estudio principal del P3. 

4. **Balanceo explícito en** **`gateway` :** 

5. Configurar `proxy_next_upstream error timeout http_502 http_503;` y registrar la IP de la réplica elegida ( `$upstream_addr` en el campo `up=` del log) para demostrar con datos del access log que Nginx reparte equitativamente la carga entre las $N$ réplicas ( `33,3 %` cada una con $N=3$). 

6. **Banco de pruebas reproducible en** **`rendimiento/load-balancer/` :** 

7. `compose.override.yml` , `k6/lb_boards.js` , `run.sh` / `run.ps1` que ejecute la curva de carga con `--scale collaboration-api=1` (Baseline), `--scale collaboration-api=2` (Variante 1) y `--scale collaboration-api=3` (Variante 2), con 3 repeticiones en el nivel clave. 

8. Gráficas superpuestas ($N=1$ vs. $N=2$ vs. $N=3$): Throughput vs. VUs, Latencia $p_{95}$ vs. VUs, CPU por réplica vs. CPU de `board-db` , y tabla de coherencia con **Ley de Utilización** ($X_{\max}(N) = \min(N / D_{\text{collab}},\ 1 / D_{\text{db}})$) y **Ley de Little** . 

9. **Script unificado de regresión de seguridad P3 sobre P4 (** **`scripts/verify_p4_security.py` ):** 

10. Ejecuta `s1_tls.py` , `s2_proxy.mjs` , `s3_segmentacion.py` , `s4_sesion.mjs` y `s5_rbac.py` con las réplicas y componentes de confiabilidad activos, generando el resumen para la sección **4.1 Security** de `p4_1e.pdf` . 

11. **ADR 0022 (** **`docs/adr/0022-load-balancer-escalado-horizontal.md` )** y fragmento `docs/p4/fragmentos/P1-loadbalancer.md` . 

## **Paquete 3 — Confiabilidad 2 (R2: Service Discovery Pattern) + Rendimiento 2 (P2: Event Coalescing & Write-Behind)** 

**Responsable: Stephan Alain Roland Garcia Martiquet** · **Rama:** `p4/r2-service-discovery-y-p2` 

### **A. Objetivo** 

1. **Confiabilidad R2 (Obligatorio — Service Discovery Pattern):** lograr que `reverse-proxy` y `gateway` descubran dinámicamente en caliente las instancias de los microservicios (escalado `--scale` , cambio de IP al recrear contenedores y retiro automático de instancias caídas) mediante **DNS-SD con TTL corto (** **`resolver 127.0.0.11 valid=5s` ) +** **_Passive/Active Health Checks_** , sin reiniciar Nginx y con `0 %` de errores `502` hacia el cliente. 

2. **Rendimiento y Escalabilidad P2 (Segundo escenario de rendimiento del equipo):** formalizar y ampliar como escenario completo del P4 el patrón **Event Coalescing / Micro-Batching & Write-Behind** en tiempo real ( `pixels-api` / `pizarra-api` ), demostrando cómo agrupar eventos y escrituras en ventanas cortas multiplica la capacidad de clientes 

WebSocket simultáneos y reduce drásticamente la carga de CPU y de escrituras a base de datos. 

### **B. Escenarios R2 (Confiabilidad) y P2 (Rendimiento)** 

#### **Tabla R2 — Service Discovery Pattern:** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|Orquestador de contenedores (escalado dinámico<br>`--scale` , reinicio de un contenedor con cambio de IP interna o caída<br>abrupta de una réplica)|
|**Estímulo**|Una instancia de<br>`collaboration-api`o<br>`pixels-api`cambia de IP al recrearse o se mata abruptamente 1 de $N$ réplicas<br>durante tráfico activo|
|**Artefacto**|Mecanismo de**Service Discovery**(DNS-SD interno de Docker<br>`127.0.0.11`con<br>`valid=5s`en<br>`reverse-proxy`y<br>`gateway`+ monitor de descubrimiento y salud<br>`/health` )|
|**Entorno**|Operación continua con peticiones HTTPS/WSS entrando por<br>`reverse-proxy`$\to$ `gateway`|
|**Respuesta**|`gateway`y<br>`reverse-proxy`re-resuelven los registros DNS A cada<br>`5 s` , incorporan automáticamente nuevas instancias<br>saludables al pool y conmutan en la misma petición (<br>`proxy_next_upstream` ) si una instancia recién caída no responde en<br>`<`<br>`2 s`|
|**Medida**|**0 reinicios manuales**de<br>`gateway` /<br>`reverse-proxy`al escalar o recrear servicios; descubrimiento de nueva instancia o<br>cambio de IP en**$\le 5\text{ s}$**;**0 % de errores**<br>**`502 Bad Gateway` visibles al cliente**al matar 1 de 2 réplicas bajo carga<br>continua|



#### **Tabla P2 — Event Coalescing / Micro-Batching & Write-Behind Pattern:** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|$100 \to 500 \to 1\,000 \to 2\,000$ usuarios concurrentes conectados por WebSocket sobre un mismo lienzo en tiempo real|
|**Estímulo**|Ráfagas continuas de eventos de actualización de lienzo (<br>`place pixel`/<br>`ops` ) que deben difundirse a todos los clientes<br>conectados y persistirse|
|**Artefacto**|Motor asíncrono de difusión y persistencia en<br>`pixels-api`(Rust/Tokio) y<br>`pizarra-api`(Python/FastAPI)|
|**Entorno**|Alta concurrencia con el servicio acotado a<br>`1.0 CPU / 512 MiB`|
|**Respuesta**|En lugar de serializar y difundir $N$ mensajes individuales por cada evento (_1-a-1_), el servicio aplica**Event Coalescing / Micro-**<br>**Batching**en ventanas de<br>`50 ms`con serialización única en memoria compartida (<br>`Arc<str>` ) y**Write-Behind**(autosave<br>diferido por lote), desacoplando el bucle de recepción del costo cuadrático de difusión y disco|



|**Parte**|**Contenido**|
|---|---|
|**Medida**|La rodilla ($p_{95} < 250\text{ ms}$) sube de**$< 500$ a $1\,000$ clientes WebSocket simultáneos**(<br>`p95 = 137 ms` ,<br>`CPU =`|
||`38,5 %` ,<br>**`0,00 %` errores**frente a<br>`100 %`de cierres por<br>`Lagged`en el baseline); a $2\,000$ clientes el_throughput_efectivo|
||sube**$58,6\times$**(<br>`23 348`vs.<br>`398`operaciones completadas en 60 s) y las transacciones de guardado por trazo en pizarra<br>caen**$\ge 85\%$**|



### **C. Trabajo a realizar** 

1. **Service Discovery en** **`gateway` y** **`reverse-proxy` :** 

2. Asegurar en las plantillas de Nginx `resolver 127.0.0.11 valid=5s ipv6=off;` , `resolver_timeout 2s;` , `proxy_connect_timeout 2s;` y `proxy_next_upstream error timeout invalid_header http_502 http_503 http_504;` con `proxy_next_upstream_tries 3;` . 

3. Crear el agente/verificador de descubrimiento y el script `reliability-tests/r2_service_discovery.py` que pruebe en vivo: 

   1. Escalado de 1 a 2 réplicas de un servicio y detección automática de ambas IPs en $\le 5\text{ s}$. 

   2. Recreación de un contenedor con cambio de IP sin tocar `gateway` ( `0` errores). 

   3. `docker kill` de 1 de las 2 réplicas mientras un cliente bombardea peticiones a 20 req/s, demostrando **`0 %` de respuestas** **`502`** gracias a la combinación de DNS-SD + `proxy_next_upstream` . 

4. **Escenario P2 de Rendimiento (Event Coalescing & Write-Behind):** 

5. Estructurar en `docs/p4/fragmentos/P2-coalescing-write-behind.md` el escenario formal de 6 partes, tácticas de Bass ( _Reduce computational overhead_ , _Bound queue sizes_ , _Limit event response_ ), patrón ( _Event Coalescing / Micro-Batching & Write-Behind_ ), análisis de Ley de Utilización ($D: 5,14\text{ ms} \to 2,01\text{ ms}$) y gráficas de `rendimiento/pixels/` (+ complemento de autosave en pizarra). 

6. **Re-verificación de Seguridad S3 (** **`security-tests/s3_segmentacion.py` ):** confirmar que con las nuevas réplicas de P1, la réplica de BD de R1 y el clúster de R3, las 8 zonas de red siguen bloqueando el 100 % de los caminos prohibidos. 

7. **ADR 0024 (** **`docs/adr/0024-service-discovery-dns-sd.md` )** y fragmentos `R2-service-discovery.md` y `P2-coalescingwrite-behind.md` . 

## **Paquete 4 — Confiabilidad 4 (R4): Circuit Breaker + Timeout + Graceful Degradation en PEPs $\leftrightarrow$ PDP** 

**Responsable: David Eduardo Calderón Parra** · **Rama:** `p4/r4-circuit-breaker` 

### **A. Objetivo** 

Diseñar e implementar el cuarto escenario de confiabilidad ( **R4 — definido por el equipo** ) aplicando el patrón **Circuit Breaker + Timeout + Fallback Cache (Graceful Degradation)** en la comunicación crítica entre los **Policy Enforcement Points (** **`pizarra-api` y** **`chat-api` )** y el **Policy Decision Point (** **`collaboration-api` )** , y re-verificar que el escenario de seguridad **S5 (RBAC + Authorizer)** sigue cumpliéndose al 100 % ( `144/144` celdas). 

### **B. Escenario de Confiabilidad R4 (Fault Tolerance & Resilience)** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|Fallo temporal, caída o saturación extrema del servicio<br>`collaboration-api`(PDP) o de su base<br>`board-db`|
|**Estímulo**|Las consultas de autorización<br>`GET /internal/boards/{id}/access`desde<br>`pizarra-api`o<br>`chat-api`fallan por error de<br>conexión o superan el timeout de<br>`800 ms`durante una sesión colaborativa activa|
|**Artefacto**|Módulo**Circuit Breaker**en los PEPs (<br>`pizarra-backend/app/internal_client.py`y<br>`chat-`<br>`module/.../CollaborationClient.java` ) + endpoint de telemetría<br>`/internal/canvas/circuit-breaker`|



|**Parte**|**Contenido**|
|---|---|
|**Entorno**|Operación degradada (caída o bloqueo de<br>`collaboration-api`mientras hay usuarios colaborando en Pizarra y Chat)|
|**Respuesta**|Tras $K=3$ fallos consecutivos, el_Circuit Breaker_pasa de<br>`CLOSED`a<br>`OPEN`durante<br>`cooldown = 5 s`(_fail-fast_en $< 2\text{<br>ms}$ sin agotar hilos esperando timeouts de red); para miembros que ya tenían una decisión positiva reciente en caché (_Stale-_<br>_While-Error_acotado a<br>`15 s` ), permite degradación segura de**solo-lectura (**<br>**`canvas:view` , **<br>**`chat:read` )**con cabecera<br>`X-`|
||`Authz-Degraded: true`mientras**bloquea estrictamente (****_fail-closed_**<br>**`503/403` ) toda mutación (**<br>**`canvas:edit` ,**<br>**`version:create` , **<br>**`chat:send` ) y todo usuario no cacheado**; al vencer el cooldown pasa a<br>`HALF_OPEN`y se cierra solo<br>cuando el PDP responde<br>`200`|
|**Medida**|Latencia de respuesta del PEP ante caída del PDP baja de<br>**`> 2 000 ms` (timeout de red) a**<br>**`< 5 ms` (****_fail-fast_)**;**0 hilos**<br>**bloqueados en cascada**en<br>`pizarra-api` /<br>`chat-api` ; recuperación automática (<br>`OPEN → HALF_OPEN → CLOSED` ) en**$\le**<br>**5\text{ s}$**tras volver el PDP;**0 escalamientos de privilegio**(<br>`s5_rbac.py`<br>`11/11 OK`y<br>`144/144`celdas OK)|



### **C. Trabajo a realizar** 

1. **Máquina de estados del Circuit Breaker (** **`CLOSED` ,** **`OPEN` ,** **`HALF_OPEN` ) en** **`pizarra-api` (** **`app/internal_client.py` ) y** **`chat-api` (** **`CollaborationClient.java` ):** 

2. Variables de configuración: `CB_FAILURE_THRESHOLD=3` , `CB_RECOVERY_TIMEOUT_SECONDS=5.0` , 

   - `CB_HTTP_TIMEOUT_SECONDS=0.8` , `CB_STALE_READONLY_TTL_SECONDS=15.0` . 

3. En estado `OPEN` : corta de inmediato ( _fail-fast_ ) sin abrir socket HTTP hacia `collaboration-api` , incrementa contadores ( `fast_fails` , `state_transitions` ) y aplica: 

      - **Mutaciones o usuarios sin decisión previa:** rechazo inmediato _fail-closed_ ( `503 Service Unavailable` / WS `error:pdp_unavailable` ). 

      - **Lecturas (** **`canvas:view` ,** **`chat:read` ) con decisión positiva reciente ($\le 15\text{ s}$):** degradación controlada a solo-lectura ( `viewer` ) para que el usuario no pierda de vista el lienzo mientras el PDP se recupera. 

4. Al cumplirse `CB_RECOVERY_TIMEOUT_SECONDS` , pasa a `HALF_OPEN` , envía 1 petición de sonda ( _probe_ ) y si tiene éxito vuelve a `CLOSED` (si falla, reabre por otros `5 s` ). 

5. **Endpoint de inspección del Circuit Breaker (** **`GET /internal/canvas/circuit-breaker` ):** 

6. Devuelve JSON con `{state, failure_count, fast_fail_count, last_error, cooldown_remaining_s}` para auditar las transiciones en las pruebas. 

7. **Script de verificación automatizada (** **`reliability-tests/r4_circuit_breaker.py` ):** 

8. Verifica en proceso y por HTTP: (1) estado inicial `CLOSED` ; (2) inyección de 3 fallos del PDP $\to$ transición a `OPEN` ; (3) medición del tiempo de respuesta en `OPEN` ($< 5\text{ ms}$ _fail-fast_ frente a $> 800\text{ ms}$ sin Circuit Breaker); (4) verificación de que toda escritura se rechaza en `OPEN` y solo la lectura cacheada sobrevive en modo degradado; (5) transición a `HALF_OPEN` y cierre automático a `CLOSED` al restaurar el PDP. 

9. **Re-verificación de Seguridad S5 (** **`security-tests/s5_rbac.py` ):** confirmar `11/11 OK` y `144/144` celdas OK. 

10. **ADR 0023 (** **`docs/adr/0023-circuit-breaker-pep-pdp.md` )** y fragmento `docs/p4/fragmentos/R4-circuit-breaker.md` . 

## **Paquete 5 — Confiabilidad 1 (R1): Replication Pattern ({Hot, Warm, Cold} Spare) en PostgreSQL** 

**Responsable: Cristian Camilo García Palacios** · **Rama:** `p4/r1-replication-spare` 

### **A. Objetivo** 

Implementar el **Replication Pattern (Hot/Warm Spare)** exigido por el enunciado sobre la base de datos crítica ( `board-db` o `user-db` en PostgreSQL 16): desplegar un nodo primario ( `board-db` ) y una réplica en espera caliente ( `board-db-replica` ) sincronizada continuamente por _WAL Streaming Replication_ dentro de `net-board` , con detección de caída y promoción ( _failover_ ) para recuperar el servicio con **cero pérdida de datos confirmados ($RPO = 0$)** y tiempo de recuperación **$RTO \le 15\text{ s}$** . 

**B. Escenario de Confiabilidad R1 (Replication — Hot/Warm Spare)** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|Fallo de infraestructura o caída abrupta (<br>`docker stop`/<br>`SIGKILL` ) del contenedor primario de base de datos<br>`board-db`|
|**Estímulo**|El nodo primario<br>`board-db`cae inesperadamente después de haber confirmado la creación de tableros, miembros e<br>invitaciones|
|**Artefacto**|Par Primario-Réplica PostgreSQL 16 (<br>`board-db`primario +<br>`board-db-replica` _Hot/Warm Spare_en la red aislada<br>`net-`<br>`board` ), monitor de_failover_y pool de conexiones de<br>`collaboration-api`|
|**Entorno**|Operación normal con transacciones confirmadas antes del fallo|
|**Respuesta**|`board-db-replica`recibe en tiempo real el flujo WAL (_Streaming Replication_); al detectarse la caída del primario mediante<br>_heartbeat_(<br>`pg_isready` ), la réplica se promueve a primario (<br>`SELECT pg_promote()` ) y<br>`collaboration-api`reconecta<br>automáticamente su pool (<br>`pool_pre_ping=True`/ URL multi-host) hacia el nodo promovido sin reiniciar el contenedor de la<br>API|
|**Medida**|**RPO = 0 datos perdidos**(100 % de los registros confirmados antes de la caída se leen desde la réplica promovida);**RTO $\le**<br>**15\text{ s}$**desde la caída del primario hasta que<br>`GET /api/boards`y<br>`POST /api/boards`vuelven a responder<br>`200/201` ; lag de replicación en<br>`pg_stat_replication`$< 50\text{ ms}$|



### **C. Trabajo a realizar** 

1. **PostgreSQL Primary + Hot Standby (** **`board-db` +** **`board-db-replica` en** **`net-board` ):** 

2. Configurar `board-db` con `wal_level=replica` , `max_wal_senders=5` , `wal_keep_size=64MB` y usuario de replicación en `pg_hba.conf` restringido a la subred `net-board` . 

3. Configurar `board-db-replica` que clona inicialmente con `pg_basebackup -R` y arranca en modo _Hot Standby_ ( `hot_standby=on` ). 

4. **Conexión Multi-Host y Failover sin reiniciar** **`collaboration-api` :** 

5. Aprovechar el soporte nativo de `libpq` / `psycopg` en la cadena de conexión: `postgresql+psycopg://user:pass@boarddb:5432,board-db-replica:5432/boarddb?target_session_attrs=read-write` junto con `pool_pre_ping=True` en SQLAlchemy. 

6. ¡Truco clave y limpio!: Con `target_session_attrs=read-write` , `psycopg` se conecta automáticamente al único nodo que acepta escrituras ( `board-db` ). Cuando `board-db` cae y se ejecuta `pg_promote()` en `board-db-replica` (por el monitor de failover o el script), `board-db-replica` pasa a ser `read-write` y `collaboration-api` conmuta sola en la siguiente consulta sin cambiar variables ni reiniciar contenedores. 

7. **Script de verificación automatizada (** **`reliability-tests/r1_replication_failover.py` ):** 

8. (1) Comprueba `pg_stat_replication` ( `state = 'streaming'` ); (2) crea un tablero de prueba por la API ( `POST /api/boards` ); (3) detiene el primario ( `docker stop board-db` ) y promueve la réplica; (4) mide el **RTO** hasta que la API responde `200` ; (5) verifica que el tablero creado antes del fallo sigue intacto ( **RPO = 0** ) y que se puede crear un segundo tablero sobre la réplica promovida. 

9. **Re-verificación de Seguridad S4 (** **`security-tests/s4_sesion.mjs` ):** confirmar que la gestión de sesiones y rotación de refresh tokens sigue en `10/10 OK` . 

10. **ADR 0025 (** **`docs/adr/0025-replication-hot-warm-spare-postgres.md` )** y fragmento `docs/p4/fragmentos/R1replication.md` . 

## **Paquete 6 — Confiabilidad 3 (R3): Cluster Pattern (MongoDB Replica Set con Consenso y Failover Automático)** 

**Responsable: Marlon David Pabón Muñoz** · **Rama:** `p4/r3-cluster` 

### **A. Objetivo** 

Implementar el **Cluster Pattern** exigido por el enunciado sobre la capa de persistencia NoSQL compartida por `chat-api` y `pixels-api` ( **Clúster MongoDB Replica Set** **`rs0` de 3 miembros** en `net-mongo` : `pixels-nosqldb` , `mongo-node-2` y `mongoarbiter` ), logrando detección de fallos por _heartbeat_ , votación por quórum ($2/3$), elección automática de nuevo `PRIMARY` en $\le 10\text{ s}$ y reconexión transparente de los drivers de Java ( `chat-api` ) y Rust ( `pixels-api` ). 

### **B. Escenario de Confiabilidad R3 (Cluster Pattern)** 

|**Parte**|**Contenido**|
|---|---|
|**Fuente**|Caída abrupta (<br>`docker kill`/<br>`stop` ) del nodo líder (<br>`PRIMARY` ) del clúster NoSQL mientras los usuarios envían mensajes de<br>chat y dibujan píxeles|
|**Estímulo**|El contenedor que actúa como<br>`PRIMARY`del clúster MongoDB deja de responder|
|**Artefacto**|Clúster**MongoDB Replica Set (**<br>**`rs0` )**de 3 nodos en la red<br>`net-mongo`+ clientes de clúster en<br>`chat-api`(Java/Spring) y<br>`pixels-api`(Rust/Axum)|
|**Entorno**|Operación continua con tráfico activo en Chat y Pixels|
|**Respuesta**|Los nodos restantes del clúster detectan la pérdida de_heartbeat_, alcanzan quórum ($2/3$), eligen automáticamente al nodo<br>secundario como nuevo<br>`PRIMARY` , y los drivers de<br>`chat-api`y<br>`pixels-api`redirigen automáticamente las lecturas y<br>escrituras al nuevo líder sin reiniciar las APIs|
|**Medida**|Elección automática de nuevo<br>`PRIMARY`y recuperación del servicio en**RTO $\le 10\text{ s}$**<br>(<br>`electionTimeoutMillis=3000` );**0 mensajes de chat y 0 píxeles perdidos (RPO = 0 con**<br>**`w=majority` )**; reintegración<br>automática (<br>`SECONDARY` ) del nodo caído al volver a encenderlo|



### **C. Trabajo a realizar** 

1. **Clúster MongoDB Replica Set (** **`rs0` ) de bajo consumo de RAM en** **`net-mongo` :** 

2. Configurar 2 nodos con datos ( `pixels-nosqldb` y `mongo-node-2` ) + 1 nodo árbitro sin datos ( `mongo-arbiter` , que gasta $< 60\text{ MB}$ de RAM y aporta el voto de desempate para quórum $2/3$). 

3. Script de inicialización que ejecuta `rs.initiate()` con `electionTimeoutMillis: 3000` y mantiene la separación de usuarios y bases lógicas ( `chat` y `collaboard_pixels` , ADR 0010/0013). 

4. **Conexión en modo Clúster desde** **`chat-api` y** **`pixels-api` :** 

5. Actualizar `MONGODB_URI` / `MONGODB_URL` a `mongodb://...@pixels-nosqldb:27017,mongo-node-2:27017/<db>? replicaSet=rs0&retryWrites=true&w=majority` . 

6. **Script de verificación automatizada (** **`reliability-tests/r3_cluster_failover.py` ):** 

7. (1) Verifica en `rs.status()` los 3 miembros del clúster ( `1 PRIMARY` , `1 SECONDARY` , `1 ARBITER` ); (2) escribe un mensaje de chat y coloca un píxel; (3) mata al contenedor que es `PRIMARY` actual ( `docker stop` ); (4) mide el tiempo de elección automática hasta que `mongo-node-2` es proclamado `PRIMARY` ($\le 10\text{ s}$); (5) verifica por HTTP a través del gateway que el mensaje de chat y el píxel siguen ahí ( **RPO = 0** ) y que se pueden publicar nuevos mensajes con el nodo 1 apagado; (6) vuelve a iniciar el nodo 1 y verifica que se une automáticamente como `SECONDARY` . 

8. **ADR 0026 (** **`docs/adr/0026-cluster-mongodb-replica-set.md` )** y fragmento `docs/p4/fragmentos/R3-cluster.md` . 

# **3. Cómo se actualizan los 4 diagramas en el Prototipo 4 (Regla de fusión)** 

Partimos de las 4 vistas limpias del informe final del P3 ( `Main entrega 3/CollaBoard-main/docs/p3/informe/` ) y cada uno de los **6 integrantes** añade su cambio con su código de color y su archivo `docs/p4/diagramas/CAMBIOS-<ID>.md` : 

|**Escenario**|**Responsable**|**Color en**<br>**Draw.io**|**Qué debe verse en las 4 vistas (C&C, Despliegue, Capas, Descomposición)**|
|---|---|---|---|
|**I1 · Interoperabilidad**|**Jhon Prieto**|**Azul**<br>**(**<br>**`#1F5FD6` )**|**C&C:**conector externo/estándar<br>`JSON Canvas 1.0 / OpenAPI 3.1`hacia<br>`reverse-proxy → gateway → pizarra-api` .**Despliegue:**rutas<br>`/api/canvas/boards/{id}/export`e<br>`/import` .**Capas:**módulo<br>`json_canvas`(Adapter) en<br>`pizarra` .**Descomposición:**función_«Exportar e_<br>_importar lienzo (JSON Canvas 1.0)»_bajo_Pizarra colaborativa_.|
|**P1 · Load Balancer**|**Juan**<br>**Sebastián**|**Verde**<br>**(**<br>**`#15803D` )**|**C&C:**<br>`gateway`con estereotipo<br>`«Load Balancer»`repartiendo hacia el pool<br>`collaboration-api (×3)` .**Despliegue:**contenedor<br>`collaboration-api`<br>con multiplicidad<br>`×3 réplicas`en<br>`app`y<br>`net-board` .**Capas:**balanceo entre<br>_Communication Tier_(<br>`gateway` ) y múltiples instancias en_Logic Tier_.<br>**Descomposición:**propiedad de escalabilidad horizontal.|
|**R2 · Service**<br>**Discovery & P2 ·**<br>**Coalescing/Write-**<br>**Behind**|**Stephan**<br>**García**|**Naranja**<br>**(**<br>**`#D97706` )**|**C&C:**bloque<br>`«Service Discovery (DNS-SD 127.0.0.11 + Health`<br>`Probe)»`consultado por<br>`reverse-proxy`y<br>`gateway` , y buffer<br>`«Event`<br>`Coalescing & Write-Behind»`en<br>`pixels-api` /<br>`pizarra-api` .**Despliegue:**<br>resolución dinámica TTL 5 s en la red<br>`app` .**Capas:**descubrimiento transversal<br>_Communication $\leftrightarrow$ Logic Tier_y buffer en_Service Layer_.|
|**R4 · Circuit Breaker**|**David**<br>**Calderón**|**Rojo**<br>**(**<br>**`#D62828` )**|**C&C:**estereotipo<br>`«Circuit Breaker + Fallback Cache»`en los PEPs<br>(<br>`pizarra-api`y<br>`chat-api` ) sobre el conector hacia<br>`collaboration-api`<br>`(PDP)` .**Despliegue:**variables<br>`CB_FAILURE_THRESHOLD=3` ,<br>`CB_RECOVERY_TIMEOUT=5s`en<br>`pizarra-api`y<br>`chat-api` .**Capas:**<br>componente_Circuit Breaker_en<br>`internal_client`y<br>`CollaborationClient`<br>(_Logic Tier_).**Descomposición:**refuerza_«Controlar acceso por rol»_con<br>degradación resiliente.|
|**R1 · Replication**<br>**(Spare)**|**Cristian**<br>**García**|**Morado**<br>**(**<br>**`#7C3AED` )**|**C&C:**almacén<br>`board-db-replica «Hot/Warm Spare»`conectado a<br>`board-`<br>`db «Primary»`por<br>`WAL Streaming Replication`y a<br>`collaboration-api`<br>(<br>`target_session_attrs=read-write` ).**Despliegue:**contenedor<br>`board-db-`<br>`replica`en<br>`net-board` .**Capas:**replicación primaria-secundaria en_Data Tier_.|
|**R3 · Cluster Pattern**|**Marlon**<br>**Pabón**|**Teal**<br>**(**<br>**`#0F766E` )**|**C&C:**<br>`pixels-nosqldb`representado como<br>`«Cluster · MongoDB Replica`<br>`Set rs0 (3 nodos)»`con votación por quórum.**Despliegue:**contenedores<br>`pixels-nosqldb (node 1)` ,<br>`mongo-node-2`y<br>`mongo-arbiter`dentro de<br>`net-mongo` .**Capas:**clúster distribuido con consenso en_Data Tier_.|



# **4. Estructura exacta del entregable** **`p4_1e.pdf` (según la rúbrica del profesor)** 

El documento final se escribe en Markdown ( `docs/p4/informe/p4_1e.md` ) y se exporta a **`p4_1e.pdf`** siguiendo el orden exacto de la página 2 de `[SwArch_2026ii] - Project - Prototype 4.pdf` : 

|**Sección exigida por el**<br>**profesor**|**Contenido en**<br>**`p4_1e.pdf`**|**Responsable de**<br>**integrar la sección**|
|---|---|---|
|**1. Team**|Nombre<br>`1e`+ nombres completos y correos de los 6 integrantes|Portada común|
|**2. Software System**|Nombre, Logo y Descripción actualizada al Prototipo 4 (resumen de Seguridad P3 +<br>Rendimiento, Confiabilidad e Interoperabilidad P4)|Portada común|
|**3.1. C&C Structure**|Vista C&C integrada (con P1, P2, R1–R4, I1), tabla de componentes y conectores,<br>estilos y patrones|Jhon + Juan Sebastián|



|**Sección exigida por el**<br>**profesor**|**Contenido en**<br>**`p4_1e.pdf`**|**Responsable de**<br>**integrar la sección**|
|---|---|---|
|**3.2. Deployment**<br>**Structure**|Vista de despliegue actualizada (incluyendo<br>`collaboration-api ×3` ,<br>`board-db-`<br>`replica`y el clúster<br>`rs0`en<br>`net-mongo` ) + elementos y patrones|Stephan + Cristian +<br>Marlon|
|**3.3. Layered Structure**|Vista de capas (5 tiers + subarquitectura interna actualizada con<br>`json_canvas` ,<br>`circuit_breaker` ,<br>`write_behind` ) + elementos y patrones|Cristian + David|
|**3.4. Decomposition**<br>**Structure**|Vista de descomposición funcional actualizada + tabla de módulos y funcionalidades|David + Jhon|
|**4.1. Quality Attributes ·**<br>**Security**|Resumen de los 5 escenarios del P3 (S1–S5), tácticas, patrones y**tabla de re-**<br>**verificación en P4**(<br>`scripts/verify_p4_security.py` ) demostrando que los 5<br>escenarios siguen pasando al 100 % tras los cambios de confiabilidad|Juan Sebastián +<br>todos (cada quien<br>valida su S1–S5)|
|**4.2. Quality Attributes ·**<br>**Performance and**<br>**Scalability**|•**4.2.1. Performance scenarios**(tablas de 6 partes de**P1 Load Balancer**y**P2 Event**<br>**Coalescing & Write-Behind**, más síntesis del P3)<br>•**4.2.2. Applied architectural tactics**(tabla de Bass)<br>•**4.2.3. Applied architectural patterns**(_Load Balancer_,_Event Coalescing & Write-_<br>_Behind_,_Cache-Aside_)<br>•**4.2.4. Performance testing analysis and results**(tablas, Ley de Little/Utilización y<br>gráficas de P1 y P2)|Juan Sebastián (P1) +<br>Stephan (P2)|
|**4.3. Quality Attributes ·**<br>**Reliability**|•**4.3.1. Reliability scenarios**(tablas de 6 partes de**R1 Replication Hot/Warm**<br>**Spare**,**R2 Service Discovery**,**R3 Cluster**,**R4 Circuit Breaker**)<br>•**4.3.2. Applied architectural tactics**(tabla de Bass:_Detect Faults_,_Recover from_<br>_Faults_,_Prevent Faults_)<br>•**4.3.3. Applied architectural patterns**(_Replication_,_Service Discovery_,_Cluster_,_Circuit_<br>_Breaker_)<br>•**4.3.4. Verificación experimental de tolerancia a fallos**(resultados de<br>`r1` ,<br>`r2` ,<br>`r3` ,<br>`r4`con RTO y RPO medidos)|Cristian (R1) + Stephan<br>(R2) + Marlon (R3) +<br>David (R4)|
|**4.4. Quality Attributes ·**<br>**Interoperability**|•**4.4.1. Interoperability scenario**(tabla de 6 partes de**I1 JSON Canvas 1.0 +**<br>**OpenAPI 3.1**)<br>•**4.4.2. Applied architectural tactics**(_Discover service_,_Tailor interface_,_Orchestrate_)<br>•**4.4.3. Applied architectural patterns**(_Adapter / Canonical Data Format_,_API_<br>_Contract_)<br>•**4.4.4. Verificación de interoperabilidad**(resultados de<br>`i1_jsoncanvas.py`con<br>_round-trip_100 %)|Jhon (I1)|



# **5. Cronograma de hitos hacia el 14 de diciembre** 

|**Fecha**|**Hito**|**Entregable verificable**|
|---|---|---|
|**Vie 28-**|**Kickoff P4 y creación de**|Ramas<br>`p4/i1-interoperabilidad` ,<br>`p4/p1-load-balancer` ,<br>`p4/r2-service-discovery-`|
|**nov**|**ramas**|`y-p2` ,<br>`p4/r4-circuit-breaker` ,<br>`p4/r1-replication-spare` ,<br>`p4/r3-cluster`creadas|
|||desde<br>`main` .|
|**Mié**|**Hito 1 — Diseño y fallo**|Tabla de 6 partes del escenario redactada + script que reproduce el problema/caída antes de la|
|**03-dic**|**base reproducido**|contramedida + borrador de<br>`CAMBIOS-<ID>.md` .|
|**Lun**|**Hito 2 — Implementación y**|Código del patrón terminado + script de verificación (<br>`r1..r4` ,<br>`i1` ,<br>`p1..p2` ) pasando en<br>`OK`|
|**08-dic**|**scripts en**<br>**`OK`**|+ prueba de regresión del escenario de seguridad P3 correspondiente en verde.|



|**Fecha**|**Hito**|**Entregable verificable**|
|---|---|---|
|**Jue 11-**<br>**dic**|**Hito 3 — Fragmentos,**<br>**ADRs y Diagramas**|Fragmento<br>`docs/p4/fragmentos/<ID>.md` ,<br>`ADR 0021..0026`y las 4 vistas<br>`.drawio`+<br>diagrama de secuencia entregados.|
|**Sáb**<br>**13-dic**|**Revisión cruzada y**<br>**ensamblado de**<br>**`p4_1e.pdf`**|Fusión en<br>`integracion-prototipo-4` , corrida completa de regresión S1–S5 + R1–R4 + P1–P2<br>+ I1 y generación de<br>`p4_1e.pdf` .|
|**Lun**|**Entrega oficial en**|Subida del archivo<br>**`p4_1e.pdf`**por un único integrante del equipo.|
|**14-dic**|**MiCampus UNAL**||
|**Mar**<br>**15-dic**|**Sustentación final en clase**|Demo en vivo de 5 minutos por integrante con scripts interactivos en<br>`Pruebas en vivo/` .|



