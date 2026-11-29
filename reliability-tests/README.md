# Pruebas de Confiabilidad — CollaBoard (Prototipo 4)

Scripts de verificación automática para los 4 escenarios de confiabilidad (`R1`–`R4`) del Prototipo 4. Cada script imprime `OK` / `FAIL`, mide cuantitativamente la respuesta (tiempo de descubrimiento, RTO, RPO, tasa de `502`, latencia *fail-fast*) y opcionalmente exporta evidencia verificable con `--evidence DIR`.

| Escenario | Patrón | Script | Responsable | Estado |
|---|---|---|---|---|
| **R1** | Replication Pattern (*Hot/Warm Spare* en PostgreSQL `board-db`) | `r1_replication_failover.py` | Cristian García | Pendiente (rama `p4/r1-replication-spare`) |
| **R2** | Service Discovery Pattern (DNS-SD `127.0.0.11 valid=5s` + Health Probes + `proxy_next_upstream`) | [`r2_service_discovery.py`](r2_service_discovery.py) | Stephan García | **Implementado** |
| **R3** | Cluster Pattern (MongoDB Replica Set `rs0` de 3 nodos) | `r3_cluster_failover.py` | Marlon Pabón | Pendiente (rama `p4/r3-cluster`) |
| **R4** | Circuit Breaker + Timeout + Fallback Cache (PEPs ↔ PDP) | `r4_circuit_breaker.py` | David Calderón | Pendiente (rama `p4/r4-circuit-breaker`) |

## Ejecución de R2 (Service Discovery)

```bash
# 1. Validación estática rápida (sin necesidad de tener Docker levantado)
python3 reliability-tests/r2_service_discovery.py --check-config-only

# 2. Prueba completa en vivo contra el stack (requiere `docker compose up -d --build`)
python3 reliability-tests/r2_service_discovery.py --evidence docs/p4/evidencia/R2

# 3. Variante contra pixels-api (sin necesidad de JWT)
python3 reliability-tests/r2_service_discovery.py --service pixels-api --rate 20 --duration 12
```
