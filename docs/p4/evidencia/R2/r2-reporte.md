# Evidencia R2 — Service Discovery Pattern (DNS-SD + Failover)

- **Fecha (UTC):** `2026-11-28T19:46:41.082497+00:00`
- **Servicio probado:** `collaboration-api` (`https://localhost:8443/api/boards`)
- **Resultado global:** `OK`

| Prueba | Resultado | Métrica clave |
|---|---|---|
| Escalado `1 → 2` réplicas | `OK` | Descubrimiento en `0.194 s` (IPs: `172.19.0.11, 172.19.0.12`) |
| Recreación con cambio de IP | `OK` | `172.19.0.11 → 172.19.0.11` en `0.17 s`, `err_5xx=0` |
| `docker kill` bajo `20 req/s` | `OK` | `245` reqs, `502=0` (`0.0 %`), `p95=2024.03 ms`, reintentos transparentes=`28` |
| Reinicios de `reverse-proxy` / `gateway` | `OK` | `0` reinicios manuales ni automáticos |

## Extracto de failover transparente en el access log de `gateway`
```text
gateway-1  | 172.19.0.9 [2026-11-28T19:47:20+00:00] "GET /boards" 401 rid=8b509efeaed44a0b187e0c47e43e4bff up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.010
gateway-1  | 172.19.0.9 [2026-11-28T19:47:20+00:00] "GET /boards" 401 rid=d49d7d7cb86dc4673a3bfeca5e506a66 up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.008
gateway-1  | 172.19.0.9 [2026-11-28T19:47:20+00:00] "GET /boards" 401 rid=5e131ab43cfd2c8910bd02fb8f187987 up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.008
gateway-1  | 172.19.0.9 [2026-11-28T19:47:20+00:00] "GET /boards" 401 rid=267fe0a8e39bf5260db3e95b0587ae15 up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.006
gateway-1  | 172.19.0.9 [2026-11-28T19:47:20+00:00] "GET /boards" 401 rid=3773beca779c651bcf8a412dff48a723 up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.006
gateway-1  | 172.19.0.9 [2026-11-28T19:47:21+00:00] "GET /boards" 401 rid=24b071b2988ba594f9230c9b70879c1a up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.008
gateway-1  | 172.19.0.9 [2026-11-28T19:47:21+00:00] "GET /boards" 401 rid=90e3ce481e07f060e57ed637c009d97a up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.005
gateway-1  | 172.19.0.9 [2026-11-28T19:47:21+00:00] "GET /boards" 401 rid=1626098d51bec14e9d87af2e4f3c3133 up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.006
gateway-1  | 172.19.0.9 [2026-11-28T19:47:21+00:00] "GET /boards" 401 rid=b2adc57ef906e4dfba1f1a3f7cefda2e up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.009
gateway-1  | 172.19.0.9 [2026-11-28T19:47:21+00:00] "GET /boards" 401 rid=da305bbe92f1aa8b659489f512464377 up=172.19.0.11:8000, 172.19.0.12:8000 us=504, 401 rt=2.011
```
