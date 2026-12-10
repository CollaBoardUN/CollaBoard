# Guía del equipo · Prototipo 4

Una guía práctica para que cada escenario del P4 llegue completo, sobre la misma base, y no se pisen entre sí.
Toma como ejemplo los escenarios ya terminados: **P1** (Load Balancer), **R4** (Circuit Breaker) e **I1** (Interoperabilidad).

## 1. Ramas

- La rama del equipo es **`p4/p1-load-balancer`**: ya trae P1 y R4. Todo se monta encima de ella.
- Cada escenario va en su propia rama, creada desde la del equipo:

  ```powershell
  git fetch origin
  git checkout -b p4/<escenario> origin/p4/p1-load-balancer
  ```

- Si la rama del equipo avanzó mientras trabajabas, ponte al día antes de subir (con cambios sin commit, primero `git stash`):

  ```powershell
  git fetch origin
  git rebase origin/p4/p1-load-balancer
  ```

- Para integrar: Pull Request de tu rama **hacia `p4/p1-load-balancer`**, no hacia `main`.
- Commits cortos y con prefijo: `feat(r2): ...`, `fix(...)`, `test(...)`, `docs(...)`.

## 2. Qué entrega cada escenario

| Pieza | Dónde | Ejemplo (I1) |
|---|---|---|
| Código de la táctica o el patrón | módulo que toque | `pizarra-module/pizarra-backend/app/adapters/` |
| Pruebas unitarias | `tests/` del módulo | `tests/test_interoperability.py` |
| Verificador del escenario (antes vs. después) | carpeta de pruebas | `interoperability-tests/i1_jsoncanvas.py` |
| Script de prueba en vivo `.ps1` + `.sh` | `Pruebas en vivo/NN-<escenario>.*` | `09-i1-interoperabilidad.ps1` |
| Evidencia antes (P3) y después (P4) | `docs/p4/evidencia/<ID>/antes`, `/despues` | `docs/p4/evidencia/I1/` |
| ADR | `docs/adr/NNNN-<tema>.md` | `0021-interoperabilidad-json-canvas-openapi.md` |
| Fragmento del informe | `docs/p4/fragmentos/<ID>-<tema>.md` | `I1-interoperabilidad.md` |
| Vistas `.drawio` + secuencia | `docs/p4/diagramas/vista-*.P4-<ID>.drawio` | C&C, despliegue, capas, descomposición |
| Qué cambió en cada vista | `docs/p4/diagramas/CAMBIOS-<ID>.md` | `CAMBIOS-I1.md` |

**Estructura del fragmento** (igual en P1, R4 e I1, para que el informe quede parejo):

1. Escenario en 6 partes (fuente, estímulo, artefacto, entorno, respuesta, medida).
2. Limitación en la línea base (P3).
3. Tácticas (Bass).
4. Patrón y cómo se mapea al código.
5. Decisiones y alternativas.
6. Verificación antes vs. después y regresión de seguridad.
7. Preguntas clave para la sustentación.

## 3. Números y colores ya usados

- **ADR:** 0021 (I1), 0022 (P1) y 0023 (R4). El siguiente libre es **0024**.
- **`Pruebas en vivo/`:** 08 (R4) y 09 (I1). El siguiente libre es **10**.
- **Color de los cambios en los diagramas:** R4 rojo `#D62828`, I1 azul `#1F5FD6`. Usen un color distinto por escenario y explíquenlo en la leyenda de cada vista.

## 4. Antes de subir: las mismas pruebas que corre la CI

La CI de GitHub (`.github/workflows/ci.yml`) corre `ruff check .`, `ruff format --check .` y `pytest` dentro de cada módulo Python (`pizarra-module/pizarra-backend`, `colaboracion-module`). La Pizarra además corre las pruebas también contra PostgreSQL:

```powershell
cd pizarra-module/pizarra-backend
pip install -r requirements-dev.txt
ruff check . ; ruff format --check . ; pytest
docker run -d --rm --name pg-test -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=pizarra_test -p 127.0.0.1:15432:5432 postgres:16-alpine
$env:TEST_DATABASE_URL = "postgresql+psycopg://postgres:postgres@127.0.0.1:15432/pizarra_test"; pytest
Remove-Item Env:TEST_DATABASE_URL; docker rm -f pg-test
```

Si tocaron `gateway/` o `reverse-proxy/`, corran también las pruebas de contrato. Usen el nombre de proyecto por defecto: con `-p <otro>` fallan unos 30 casos.

```powershell
docker compose -f gateway/tests/compose.test.yml up -d --build --wait
$env:NODE_EXTRA_CA_CERTS = "gateway/tests/certs/ca.crt"; node --test gateway/tests/contract.test.mjs
docker compose -f gateway/tests/compose.test.yml down -v
```

**Regresión de seguridad.** Todo escenario debe mostrar que S1–S5 siguen intactos (ver `docs/p4/evidencia/seguridad/`). Como mínimo:

- `python security-tests/s5_rbac.py --mode inprocess --evidence docs/p4/evidencia/<ID>/s5-regresion`
- `node security-tests/s2_proxy.mjs --target https://localhost:8443 --ca gateway/certs/ca.crt`

## 5. Medir en vivo

- Levanten el stack completo con `docker compose up -d --build` y esperen a que todo esté `healthy` (`docker ps`).
- Si miden tiempos, corran el cliente **dentro de la red del borde** y no desde Windows. Docker Desktop suma unos 30 ms por petición. Es la misma práctica de las pruebas k6 del P3, y el script `09` de I1 sirve de plantilla:

  ```powershell
  docker run --rm --network container:collaboard-reverse-proxy-1 -v "${PWD}:/CollaBoard" -w /CollaBoard python:3.12-slim sh -c "..."
  ```

- Midan con el PC en reposo: con Chrome, WSL u otras cargas, hasta los endpoints del P3 salen 3 o 4 veces más lentos. Una buena señal es medir también un endpoint del P3 como referencia en el mismo momento.
- El borde limita la API a 30 peticiones/s (S2). Si una prueba lanza muchas peticiones seguidas va a recibir `429`, así que agreguen pausas.

## 6. Trampas conocidas en Windows

| Síntoma | Causa | Solución |
|---|---|---|
| `reverse-proxy` reinicia en bucle (exit 127) | Los `.envsh` quedaron con fin de línea CRLF | Ya lo arregla `.gitattributes`. Si pasa en un clon viejo: borren los archivos y hagan `git checkout -- reverse-proxy` |
| Aviso "LF will be replaced by CRLF" al hacer `git add` | `core.autocrlf=true` | Es normal, no afecta nada |
| `git status` muestra cambios en `docs/p3/evidencia/S5/despues` | `s5_rbac.py` sin `--evidence` escribe sobre la evidencia del P3 | `git checkout -- docs/p3/evidencia` y vuelvan a correr con `--evidence` |
| Las pruebas de contrato fallan en masa | Corrieron con `-p <nombre>` | Usen el nombre de proyecto por defecto |

**Antes del commit**, revisen `git status`: no deben aparecer cambios en `docs/p3/` ni archivos que solo cambian el fin de línea.
