Regresión de seguridad P3 → P4 · 2026-12-06T22:47:51+00:00 · `p4/p1-load-balancer@47fd6c6` · collaboration-api ×3

| Escenario | Comprobación | OK | FAIL | Duración (s) | Resultado |
|---|---|---|---|---|---|
| S5 | RBAC + Authorizer (PDP/PEP) | 11 | 0 | 22.7 | OK |
| S1 | Secure Channel (TLS 1.3, HSTS, captura sin secretos) | 12 | 0 | 3.3 | OK |
| S3 | Network Segmentation (zonas y egreso) | 43 | 0 | 305.3 | OK |
| S4 | Sesión JWT y refresh rotatorio | 10 | 0 | 0.4 | OK |
| S2 | Reverse Proxy endurecido (catálogo de ataques al borde) | 46 | 0 | 63.6 | OK |
