# Análisis de concurrencia WebSocket — `pizarra-api` (`wss://gateway/ws/boards/{id}`)

Escenario: $N$ clientes conectados simultáneamente a **una misma sala de tablero** sobre TLS 1.3 (`gateway` → `pizarra-api`, 1 CPU cada uno). Cada cliente envía `cursor` + `ping` cada 1 s. El servidor difunde cada cursor a los otros $N - 1$ clientes (**complejidad fan-out $O(N^2)$** en un único event loop de Python/FastAPI) y revalida permisos contra el PEP con caché de 2 s.

| VUs | Mensajes recibidos | msg/s (fan-out) | RTT avg (ms) | RTT p50 (ms) | RTT p95 (ms) | RTT máx (ms) | Error % | CPU `pizarra-api` | CPU `gateway` | RAM máx `pizarra` (MiB) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 27 | 1.1 | 3.0 | 1.0 | 9.0 | 25.0 | 0.00 % | 0.2 % | 0.0 % | 68.5 |
| 10 | 2,635 | 105.4 | 2.7 | 2.0 | 8.0 | 18.0 | 0.00 % | 6.1 % | 2.0 % | 69.5 |
| 25 | 16,381 | 655.2 | 4.8 | 3.0 | 11.0 | 125.0 | 0.00 % | 16.8 % | 8.6 % | 83.6 |
| 50 | 63,770 | 2,550.8 | 10.9 | 5.0 | 26.0 | 372.0 | 0.00 % | 33.7 % | 21.0 % | 83.6 |
| **100** | 213,918 | **8,556.2** | **333.5** | 281.0 | **869.0** | 998.0 | 0.00 % | **99.0 %** | 77.1 % | 93.5 |
| 150 | 178,129 | 7,123.4 | 331.7 | 275.0 | 872.6 | 999.0 | 16.67 % | 100.0 % | 57.8 % | 98.2 |
| 200 | 158,256 | 6,321.8 | 330.7 | 279.0 | 844.0 | 997.0 | 38.50 % | 99.2 % | 57.6 % | 100.2 |

## Lectura de resultados (rodilla en **100 VUs**)

- **Máximo fan-out observado:** `8,556.2 msg/s`.
- **Rodilla:** **`100 VUs`** (`8,556.2 msg/s`, RTT `p95 = 869.0 ms`, CPU `pizarra-api = 99.0 %`).
- **Por qué ocurre:** al compartir una sola sala, el número de mensajes difundidos por segundo crece cuadráticamente como $N \times (N - 1)$. Al saturarse el único event loop de Python (1 CPU), los frames WebSocket se encolan y el RTT `ping→pong` se dispara exponencialmente.
