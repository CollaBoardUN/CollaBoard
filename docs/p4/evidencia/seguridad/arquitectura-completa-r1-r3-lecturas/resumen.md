Regresión de seguridad P3 → P4 · 2026-12-13T22:08:16+00:00 · `p4/pruebas-finales@2cb22ce` · collaboration-api ×3 · topología S3 `p4`

| Escenario | Comprobación | OK | FAIL | Duración (s) | Resultado |
|---|---|---|---|---|---|
| S5 | RBAC + Authorizer (PDP/PEP) | 11 | 0 | 20.9 | OK |
| S1 | Secure Channel (TLS 1.3, HSTS, captura sin secretos) | 12 | 0 | 4.1 | OK |
| S3 | Network Segmentation (zonas y egreso) | 46 | 0 | 428.6 | OK |
| S4 | Sesión JWT y refresh rotatorio | 10 | 0 | 0.8 | OK |
| S2 | Reverse Proxy endurecido (catálogo de ataques al borde) | 46 | 0 | 64.0 | OK |
