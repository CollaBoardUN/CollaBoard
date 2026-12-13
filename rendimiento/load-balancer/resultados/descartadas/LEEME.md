# Corrida descartada

`N2-vu400-r1` (12-dic-2026, 20:05 hora local): el PC se suspendió de 20:05:25 a 20:13:25
(eventos 42 y 1 de Kernel-Power en el registro System de Windows) durante la corrida.
k6 registró `testRunDurationMs = 541 994` en vez de ≈ 62 000, así que su throughput
(321 req/s calculado sobre 60 s) no es válido. Se repitió con
`python rendimiento/load-balancer/campana.py --replicas 2 --vus 400`.
