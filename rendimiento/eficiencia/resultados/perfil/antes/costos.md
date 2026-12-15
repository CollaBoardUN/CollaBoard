# Perfil de collaboration-api · antes

- Commit: `8289739` · k6 50 VUs durante 60 s · py-spy 50 s a 200 Hz
- X = **128.73 req/s** · p95 = 588.2 ms · CPU réplica = 76.7 % · **D = U/X = 5.96 ms** por petición

## CPU de Python (py-spy --gil)

Muestras: 4728

### Por capa (tiempo propio)

| Capa | % |
|---|---:|
| psycopg (driver PostgreSQL) | 35.9 |
| SQLAlchemy (ORM / core) | 15.7 |
| anyio / threadpool | 10.9 |
| asyncio (bucle de eventos) | 9.5 |
| FastAPI (dependencias, rutas) | 8.2 |
| Starlette (middleware, routing) | 5.0 |
| logging | 4.6 |
| Otros (stdlib, intérprete) | 3.6 |
| Uvicorn / servidor HTTP | 2.9 |
| App (colaboracion-module) | 1.4 |
| PyJWT (verificación del token) | 1.2 |
| Pydantic (validación / serialización) | 0.5 |
| json | 0.4 |
| socket / DNS | 0.1 |

### Funciones de la app (tiempo inclusivo)

| Función | % |
|---|---:|
| `wrapper (app/routing.py)` | 32.6 |
| `dependency (app/permissions.py)` | 17.3 |
| `list_my_boards (app/routers/boards.py)` | 15.6 |
| `_to_out (app/routers/boards.py)` | 9.5 |
| `get_board (app/routers/boards.py)` | 9.5 |
| `_count_members (app/routers/boards.py)` | 9.4 |
| `get_active_board (app/permissions.py)` | 9.3 |
| `get_role (app/permissions.py)` | 5.7 |
| `request_id_and_log (app/main.py)` | 4.8 |
| `end_read_transaction (app/database.py)` | 2.4 |
| `decode_token (app/auth.py)` | 1.2 |
| `get_current_user (app/auth.py)` | 1.0 |
| `get_db (app/database.py)` | 0.3 |
| `is_action_allowed (app/policy.py)` | 0.1 |
| `_run_loop (app/outbox.py)` | 0.0 |
| `dispatch_pending_once (app/outbox.py)` | 0.0 |

### Top 20 por tiempo propio

| Función (archivo) | % |
|---|---:|
| `_exec_command (psycopg/_connection_base.py)` | 13.0 |
| `_maybe_prepare_gen (psycopg/_cursor_base.py)` | 10.6 |
| `run (asyncio/runners.py)` | 8.2 |
| `wait (psycopg/connection.py)` | 5.5 |
| `_execute_send (psycopg/_cursor_base.py)` | 4.8 |
| `emit (logging/__init__.py)` | 3.8 |
| `notify (threading.py)` | 2.3 |
| `app (fastapi/routing.py)` | 2.3 |
| `send (uvicorn/protocols/http/httptools_impl.py)` | 2.1 |
| `run_sync_in_worker_thread (anyio/_backends/_asyncio.py)` | 1.8 |
| `solve_dependencies (fastapi/dependencies/utils.py)` | 1.8 |
| `_generate_cache_key (sqlalchemy/sql/cache_key.py)` | 1.4 |
| `expect (sqlalchemy/sql/coercions.py)` | 0.9 |
| `__aenter__ (contextlib.py)` | 0.7 |
| `__init__ (weakref.py)` | 0.7 |
| `__init__ (anyio/_backends/_asyncio.py)` | 0.5 |
| `request_params_to_args (fastapi/dependencies/utils.py)` | 0.5 |
| `list_my_boards (app/routers/boards.py)` | 0.5 |
| `run (anyio/_backends/_asyncio.py)` | 0.5 |
| `__call__ (starlette/middleware/base.py)` | 0.5 |

## Tiempo de pared de los hilos activos (CPU + espera de board-db)

Muestras: 9326

### Por capa (tiempo propio)

| Capa | % |
|---|---:|
| psycopg (driver PostgreSQL) | 79.7 |
| asyncio (bucle de eventos) | 8.7 |
| logging | 6.3 |
| anyio / threadpool | 1.4 |
| SQLAlchemy (ORM / core) | 1.1 |
| FastAPI (dependencias, rutas) | 0.8 |
| Uvicorn / servidor HTTP | 0.7 |
| Starlette (middleware, routing) | 0.6 |
| Otros (stdlib, intérprete) | 0.4 |
| socket / DNS | 0.2 |
| App (colaboracion-module) | 0.1 |
| PyJWT (verificación del token) | 0.1 |
| Pydantic (validación / serialización) | 0.1 |
| json | 0.0 |

### Funciones de la app (tiempo inclusivo)

| Función | % |
|---|---:|
| `wrapper (app/routing.py)` | 50.2 |
| `dependency (app/permissions.py)` | 30.6 |
| `list_my_boards (app/routers/boards.py)` | 18.9 |
| `_to_out (app/routers/boards.py)` | 16.6 |
| `get_board (app/routers/boards.py)` | 16.6 |
| `_count_members (app/routers/boards.py)` | 16.6 |
| `get_active_board (app/permissions.py)` | 15.5 |
| `get_role (app/permissions.py)` | 9.1 |
| `end_read_transaction (app/database.py)` | 6.0 |
| `request_id_and_log (app/main.py)` | 4.0 |
| `_run_loop (app/outbox.py)` | 0.1 |
| `dispatch_pending_once (app/outbox.py)` | 0.1 |
| `decode_token (app/auth.py)` | 0.1 |
| `get_current_user (app/auth.py)` | 0.1 |
| `health (app/main.py)` | 0.0 |
| `get_db (app/database.py)` | 0.0 |
| `_finalize_deleted_boards (app/outbox.py)` | 0.0 |

### Top 20 por tiempo propio

| Función (archivo) | % |
|---|---:|
| `_exec_command (psycopg/_connection_base.py)` | 30.8 |
| `_maybe_prepare_gen (psycopg/_cursor_base.py)` | 21.4 |
| `wait (psycopg/connection.py)` | 14.8 |
| `_execute_send (psycopg/_cursor_base.py)` | 11.0 |
| `run (asyncio/runners.py)` | 8.2 |
| `emit (logging/__init__.py)` | 6.2 |
| `_connect_gen (psycopg/_connection_base.py)` | 1.5 |
| `send (uvicorn/protocols/http/httptools_impl.py)` | 0.5 |
| `notify (threading.py)` | 0.3 |
| `app (fastapi/routing.py)` | 0.2 |
| `solve_dependencies (fastapi/dependencies/utils.py)` | 0.2 |
| `getaddrinfo (socket.py)` | 0.2 |
| `run_sync_in_worker_thread (anyio/_backends/_asyncio.py)` | 0.2 |
| `__call__ (starlette/middleware/base.py)` | 0.1 |
| `unregister (selectors.py)` | 0.1 |
| `__init__ (asyncio/locks.py)` | 0.1 |
| `expect (sqlalchemy/sql/coercions.py)` | 0.1 |
| `data_received (uvicorn/protocols/http/httptools_impl.py)` | 0.1 |
| `checkpoint_if_cancelled (anyio/_backends/_asyncio.py)` | 0.1 |
| `register (selectors.py)` | 0.1 |
