# P4 · Táctica *Increase efficiency of resource usage* en `collaboration-api`

Bass, *Software Architecture in Practice*, §9.2, *Control Resource Demand*: mejorar la
eficiencia del procesamiento en las zonas críticas para bajar la latencia y subir el
throughput **sin agregar recursos**. Cada réplica conserva 1 CPU / 512 MiB (banco de
P1, `rendimiento/load-balancer/compose.override.yml`); lo que cambia es cuánta CPU
gasta cada petición, es decir, la demanda **D** de la Ley de Utilización (U = X · D).

En P1 se midió que el cuello de botella es la CPU de las réplicas (≈ 97–100 %). Si D
baja, el throughput máximo de cada réplica (X_max ≈ 1 / D) sube, y el efecto se
multiplica por las N réplicas del Load Balancer.

## Método

1. **Perfil de CPU bajo carga** (`perfilar.py`). Con 1 réplica, k6 (`lb_boards.js` de
   P1: `GET /api/boards` y `GET /api/boards/{id}`) corre 60 s a 50 VUs, nivel que
   satura la réplica. Durante 50 s de régimen estable, `py-spy` muestrea la pila de
   Python a 200 Hz desde un contenedor aparte (`py-spy/Dockerfile`) que comparte el
   espacio de procesos de la réplica: la imagen de la API no se modifica y el muestreo
   no pausa el proceso (`--nonblocking`). Se guardan dos perfiles:
   - `pilas-cpu.txt` (`--gil`): solo el hilo que ejecuta Python. Es la CPU de la réplica.
   - `pilas-pared.txt`: todos los hilos activos, incluidos los que esperan a `board-db`.
2. **Tabla de costos** (`analizar_perfil.py`): % de CPU por capa (driver, ORM,
   framework, app…) y % inclusivo de cada función de la app → `costos.md`.
3. **Trabajo por petición** (`contar_consultas.py`): dentro de la réplica, con el
   `TestClient` sobre la misma app y la misma `board-db`, cuenta de forma exacta las
   idas a `board-db` (consultas, `BEGIN`, `COMMIT`, `ROLLBACK` y el `;` con que
   `pool_pre_ping` valida la conexión), las conexiones tomadas del pool y los saltos al threadpool →
   `consultas.json`.
4. **Antes y después**: los pasos 1–3 se repiten con la misma configuración tras cada
   cambio (`--etiqueta despues`) y se comparan D, X, p95 e idas a la BD.

```bash
# Desde la raíz del repo (levanta el banco de P1 con 1 réplica si hace falta)
python rendimiento/eficiencia/perfilar.py --etiqueta antes
python rendimiento/eficiencia/analizar_perfil.py antes
python rendimiento/eficiencia/contar_consultas.py --etiqueta antes
```

Resultados en `resultados/perfil/<etiqueta>/`: `resumen.json` (k6 + CPU + D),
`costos.md`/`costos.json`, `consultas.json`, `flamegraph-cpu.svg` (abrir en un
navegador) y las pilas crudas de py-spy.

## Línea base (`antes`, commit `8289739`)

| Métrica | Valor |
|---|---:|
| Throughput (50 VUs, 1 réplica) | 128,7 req/s |
| p95 | 588 ms |
| CPU de la réplica (promedio) | 76,7 % |
| **D = U / X** | **5,96 ms** por petición |

py-spy añade algo de carga a la réplica; por eso la comparación válida es entre
corridas hechas con el mismo script (en P1, sin perfilador, D = 6,74 ms en el nivel
saturado).

**Dónde se va la CPU** (perfil `--gil`, 4 728 muestras; detalle en
`resultados/perfil/antes/costos.md`):

| Capa | % CPU |
|---|---:|
| psycopg (driver PostgreSQL) | 35,9 |
| SQLAlchemy (ORM / core) | 15,7 |
| anyio (threadpool) + asyncio (bucle de eventos) | 20,4 |
| FastAPI + Starlette (dependencias, middleware) | 13,2 |
| logging | 4,6 |
| Código propio de la app | 1,4 |
| PyJWT, Pydantic, json | 2,1 |

El código propio casi no cuesta. Más de la mitad de la CPU (51,6 %) se va en hablar
con `board-db` y otra quinta parte en pasar trabajo entre el bucle de eventos y el
threadpool. Por tanto, lo que hay que reducir es **cuántas veces** cada petición
hace esas dos cosas.

**Trabajo por petición** (`resultados/perfil/antes/consultas.json`, 50 peticiones):

| Ruta | Idas a `board-db` | Consultas útiles | Conexiones del pool | Saltos al threadpool |
|---|---:|---:|---:|---:|
| `GET /api/boards/{id}` | 9 | 3 | 2 | 6 |
| `GET /api/boards` | 4 | 1 | 1 | 5 |

Secuencia real de `GET /api/boards/{id}`: ping `;` → `BEGIN` → tablero → rol → `COMMIT` →
ping `;` → `BEGIN` → conteo de miembros → `ROLLBACK`.
