Regresión de seguridad P3 → P4 · 2026-12-13T00:47:36+00:00 · `p4/p1-load-balancer@f1fc08f` · collaboration-api ×3 · topología S3 `p4`

| Escenario | Comprobación | OK | FAIL | Duración (s) | Resultado |
|---|---|---|---|---|---|
| S5 | RBAC + Authorizer (PDP/PEP) | 11 | 0 | 18.8 | OK |
| S1 | Secure Channel (TLS 1.3, HSTS, captura sin secretos) | 12 | 0 | 3.6 | OK |
| S3 | Network Segmentation (zonas y egreso) | 46 | 0 | 427.6 | OK |
| S4 | Sesión JWT y refresh rotatorio | 10 | 0 | 0.5 | OK |
| S2 | Reverse Proxy endurecido (catálogo de ataques al borde) | 46 | 0 | 63.5 | OK |
