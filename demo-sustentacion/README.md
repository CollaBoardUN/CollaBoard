# Demostración en vivo · Sustentación P4

Dos escenarios en ejecución, cada uno **sin** y **con** el patrón, como pide el enunciado:

| Script | Escenario | Sin el patrón | Con el patrón | Duración |
|---|---|---|---|---|
| `p1_load_balancer.py` | **P1** · Load Balancer (rendimiento) | 1 réplica de `collaboration-api` | `collaboration-lb` + 3 réplicas | ≈ 2 min |
| `r1_replicacion.py` | **R1** · Replication / hot standby (confiabilidad) | sin réplica: se apaga `board-db-replica` | hot standby síncrono activo | ≈ 1,5 min |

Cada script imprime primero las **6 partes del escenario** (fuente, estímulo, artefacto,
entorno, respuesta, medida), luego corre las dos fases y termina con una **tabla
comparativa**. Entre fases espera **Enter**, para que el expositor controle el ritmo.

Todo corre en una pila aparte (`p4r1demo`) con volúmenes propios: no toca los datos del equipo.

---

## 1. Antes de la clase (una sola vez, ~2 min si las imágenes ya están compiladas)

Requisitos: Docker Desktop encendido y Python 3.10 o superior. No hace falta instalar k6: corre en un contenedor.

Desde la **raíz del repositorio**, en PowerShell o Git Bash:

```bash
python demo-sustentacion/preparar.py --parar-otros
```

- `--parar-otros` detiene la otra pila que esté usando el puerto 8443 (sin borrar sus datos).
- Levanta la pila completa: reverse-proxy con TLS, balanceador, 3 réplicas, `board-db` y su standby síncrono.
- Termina con `Listo.` y una prueba de humo por HTTPS.
- Si se corre otra vez, solo comprueba que todo siga listo.

**Ensayen las dos demos al menos una vez antes de entrar.** La primera corrida de P1 crea los usuarios de prueba.

## 2. Durante la demostración

### P1 · Load Balancer

```bash
python demo-sustentacion/p1_load_balancer.py
```

1. Aparece la tabla de 6 partes. **Expliquen el escenario** y presionen Enter.
2. **SIN**: escala a 1 réplica y lanza 200 usuarios durante 30 s. Mientras corre, expliquen que todo cae en un solo proceso.
3. Enter. **CON**: escala a 3 réplicas, unos 12 s. Mientras tanto, cuenten que el balanceador las descubre solo, porque resuelve el DNS cada 5 s (R2). Después corre la misma carga.
4. Tabla final: throughput, p95, promedio, errores y **reparto del balanceador** entre réplicas.

### R1 · Replicación

```bash
python demo-sustentacion/r1_replicacion.py
```

1. Tabla de 6 partes y Enter.
2. **SIN**: se apaga el standby. A los 8 s se detiene `board-db` y **todas las lecturas empiezan a fallar** (en rojo, segundo a segundo). El script vuelve a encender todo solo.
3. Enter. **CON**: misma prueba, con el standby vivo. Se detiene `board-db` y **las lecturas siguen en 0 fallidas**.
4. Tabla final: disponibilidad de lectura con el primario caído, sin y con el patrón.

Las escrituras siempre van al primario. Sin promover el standby fallan mientras está caído; menciónenlo si preguntan.
Si quieren mostrar también la **promoción y el RTO de escritura**, usen `--promover`. Ojo: eso deja el standby
promovido, y para repetir la demo hay que correr `preparar.py --reiniciar`.

## 3. Resultados del ensayo (15-dic, este portátil)

| | SIN | CON |
|---|---|---|
| **P1** throughput | 114 req/s | 311 req/s (×2,74) |
| **P1** latencia p95 | 2 702 ms | 969 ms (−64 %) |
| **P1** errores / reparto | 0 % | 0 % · 34 / 33 / 33 % |
| **R1** lecturas con el primario caído | 0 de 727 OK (0 %) | 758 de 758 OK (100 %) |

En clase los números variarán un poco, pero el contraste es el mismo.

## 4. Opciones útiles

```bash
python demo-sustentacion/p1_load_balancer.py --vus 100 --duracion 20s   # más corto o más liviano
python demo-sustentacion/p1_load_balancer.py --sin-pausas               # sin esperar Enter (para grabar un video)
python demo-sustentacion/r1_replicacion.py --sin-pausas
python demo-sustentacion/preparar.py --reiniciar                        # rehace la pila de la demo desde cero
```

**Recomendación:** graben hoy un video de las dos demos con `--sin-pausas` como respaldo, por si algo falla en clase.

## 5. Si algo falla

| Síntoma | Qué hacer |
|---|---|
| `El puerto 8443 lo usa otra pila` | `python demo-sustentacion/preparar.py --parar-otros` |
| `La pila de la demo no está lista` | `python demo-sustentacion/preparar.py` (si se usó `--promover`, añadir `--reiniciar`) |
| `no se pudo registrar el usuario de la demo` | La pila aún está arrancando: esperar 20 s y repetir |
| k6 tarda en empezar | La primera vez crea usuarios y tableros de prueba; las siguientes corridas son inmediatas |

## 6. Después de la clase

```bash
docker compose -p p4r1demo --env-file .env.example down       # apaga la demo (conserva sus volúmenes)
docker compose -p p4r1demo --env-file .env.example down -v    # o la borra por completo
```

Después pueden volver a levantar la pila de desarrollo como siempre (`docker compose up -d`).

## Archivos

| Archivo | Para qué |
|---|---|
| `preparar.py` | Levanta y verifica la pila de la demo (P1 + R1) |
| `p1_load_balancer.py` | Demo P1: misma carga con 1 y con 3 réplicas |
| `r1_replicacion.py` | Demo R1: caída del primario sin y con hot standby |
| `comun.py` | Funciones compartidas (Compose, HTTPS, tablas) |
| `compose.demo.yml` | Monta `resultados/` en el contenedor de k6 |
| `resultados/` | Resúmenes JSON de k6 de la última corrida (no se versiona) |
