Regresión de seguridad P3 → P4 · 2026-12-13T00:07:37+00:00 · `p4/p1-load-balancer@f1fc08f` · collaboration-api ×3

| Escenario | Comprobación | OK | FAIL | Duración (s) | Resultado |
|---|---|---|---|---|---|
| S5 | RBAC + Authorizer (PDP/PEP) | 11 | 0 | 19.9 | OK |
| S1 | Secure Channel (TLS 1.3, HSTS, captura sin secretos) | 12 | 0 | 4.0 | OK |
| S3 | Network Segmentation (zonas y egreso) | 43 | 0 | 307.7 | OK |
| S4 | Sesión JWT y refresh rotatorio | 10 | 0 | 0.6 | OK |
| S2 | Reverse Proxy endurecido (catálogo de ataques al borde) | 46 | 0 | 64.0 | OK |
