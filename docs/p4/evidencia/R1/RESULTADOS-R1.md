# Resultados experimentales P4 R1 — Cristian Camilo García Palacios

Fecha de la prueba: 12/12/2026. Rama `P4-JDSSC`. Proyecto Docker descartable `p4r1cristian`.

| Indicador | Resultado comprobado | Criterio |
|---|---|---|
| Baseline P3 | Caída del primario único y reinicio manual requerido | Punto único de falla reproducido |
| Replicación | `streaming|sync`, `remote_apply` | Réplica síncrona antes del fallo |
| RPO de registros de prueba confirmados | 0 registros perdidos | OK |
| RTO de servicio PostgreSQL | 0.658 segundos | Medición en laboratorio |
| RTO REST (lectura 200 y escritura 201) | 0.817 segundos | ≤ 15 segundos: OK |
| Tablero anterior al fallo | Recuperado y legible | OK |
| Escritura tras promoción | Tablero nuevo creado | OK |
| Regresión S4 | 10/10 verificaciones | OK |

Evidencia original en JSON: `docs/p4/evidencia/R1/r1-baseline-20261212T190416Z.json`, `docs/p4/evidencia/R1/r1-standby-20261212T191013Z.json`,
`docs/p4/evidencia/R1/r1-synchronous-20261212T191038Z.json`, `docs/p4/evidencia/R1/r1-failover-20261212T191758Z.json`, `docs/p4/evidencia/R1/r1-s4-regression-20261212T191558Z.json`.

## Interpretación y límites

Se detuvo el primario de forma controlada, se comprobó que estaba apagado y se promovió
la réplica. El RTO incluye las acciones del script y la recuperación observada del servicio,
no un mecanismo de detección/autopromoción autónomo. El primario y la réplica residen en
un único host de laboratorio: no se demuestra tolerancia a falla física de ese host.
El RPO=0 observado corresponde a los registros confirmados que verificó esta campaña,
con sincronía `remote_apply` activa. No equivale a una garantía universal ante cualquier avería.
No se debe reiniciar el primario antiguo sin `pg_rewind` o reconstrucción como standby.
