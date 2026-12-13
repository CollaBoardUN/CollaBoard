# Corridas descartadas

## `A1-r1-sin-lecturas-bd-casi-vacia/` (13-dic-2026, 14:01–14:25)

Fase A sobre el stack con R1 (`p4r1rodilla`) recién creado, con lecturas solo en el
primario. Se descarta como línea base del A/B porque la base de datos estaba casi vacía
(solo los 100 tableros que crea el `setup()` de k6), frente a 275 tableros y 699 miembros
de la campaña A0 (`p4lb`).

`GET /api/boards` cuenta los miembros de **toda** la tabla `board_members`, así que con
menos filas cada consulta es más barata. En esta corrida el primario y las réplicas de la
API se saturaron casi a la vez (96 % y 93 % de CPU; rodilla en 500 VUs / 408 req/s): la BD
dejaba de ser el único cuello de botella y la comparación con lecturas en el standby no
habría medido la táctica en las condiciones de A0.

Se repitió con los datos de A0 restaurados (`pg_dump`/`pg_restore` de `board-db` y
`user-db` de `p4lb`; 275 tableros y 699 miembros comprobados en el primario y en el
standby): ver `../A1-r1-sin-lecturas/` y `../A2-r1-con-lecturas/`.
