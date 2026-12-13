# Prototipo 4 — Documentación Oficial (`Quality Attributes, Part 2`)

Punto de partida: arquitectura del Prototipo 3 (**17 contenedores, 8 redes segmentadas**, escenarios de seguridad `S1`–`S5` activos).

## Estructura

| Carpeta / Archivo | Contenido |
|---|---|
| [`REPARTO_P4.md`](REPARTO_P4.md) | Plan de trabajo, reparto de los 6 integrantes, rúbrica de `p4_1e.pdf` y cronograma hacia el 14 de diciembre |
| [`fragmentos/`](fragmentos/) | Fragmentos listos para ensamblar en `docs/p4/informe/p4_1e.md` (`I1`, `P1`, `P2`, `R1`–`R4`) |
| [`diagramas/`](diagramas/) | Especificaciones `CAMBIOS-<ID>.md`, diagramas de secuencia y vistas `.drawio` actualizadas |
| [`evidencia/`](evidencia/) | Evidencias experimentales reproducibles por escenario (`R1/`–`R4/`, `P1/`, `P2/`, `I1/`, regresión `S1`–`S5`) |

## Estado de los paquetes

| ID | Atributo | Patrón principal | Responsable | Rama | Fragmento |
|---|---|---|---|---|---|
| **I1** | Interoperabilidad | Adapter (JSON Canvas 1.0 + OpenAPI 3.1) | Jhon Prieto | `p4/i1-interoperabilidad` | `fragmentos/I1-interoperabilidad.md` |
| **P1** | Rendimiento 1 | Load Balancer Pattern + Regresión S1–S5 | Juan Sebastián Leguizamón | `p4/p1-load-balancer` | `fragmentos/P1-load-balancer.md` |
| **R2** | Confiabilidad 2 | Service Discovery Pattern (DNS-SD + Health Probes) | Stephan García | `p4/r2-service-discovery-y-p2` | [`fragmentos/R2-service-discovery.md`](fragmentos/R2-service-discovery.md) |
| **P2** | Rendimiento 2 | Event Coalescing / Micro-Batching & Write-Behind | Stephan García | `p4/r2-service-discovery-y-p2` | [`fragmentos/P2-coalescing-write-behind.md`](fragmentos/P2-coalescing-write-behind.md) |
| **R4** | Confiabilidad 4 | Circuit Breaker + Timeout + Fallback Cache | David Calderón | `p4/r4-circuit-breaker` | `fragmentos/R4-circuit-breaker.md` |
| **R1** | Confiabilidad 1 | Replication Pattern (Hot/Warm Spare PostgreSQL) | Cristian García | `p4/r1-replication-spare` | `fragmentos/R1-replication.md` |
| **R3** | Confiabilidad 3 | Cluster Pattern (MongoDB Replica Set `rs0`) | Marlon Pabón | `p4/r3-cluster` | `fragmentos/R3-cluster.md` |
| **S1–S5** | Seguridad (re-verificación P3 → P4, sección 4.1) | Los 5 escenarios del P3 sobre la arquitectura final | Juan Sebastián Leguizamón | `main` | [`fragmentos/S1-S5-regresion-seguridad.md`](fragmentos/S1-S5-regresion-seguridad.md) |

**Sección 4.1 Security del informe:** usar [`fragmentos/S1-S5-regresion-seguridad.md`](fragmentos/S1-S5-regresion-seguridad.md)
(resultados finales sobre `main`, con y sin R1 + R3). Los escenarios, tácticas y patrones de
seguridad no cambian respecto al P3: se toman de `docs/p3/informe/p3_1e_actualizado.md` §4.1.
