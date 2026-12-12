# Regresión S4 después de P4 R1

Cristian re-ejecuta `security-tests/s4_sesion.mjs` contra el stack P4 en estado operativo. Su prueba valida JWT corto, refresh rotatorio, replay y logout. Repetir antes de la caída y después de restablecer un clúster funcional; no utilizar el primario obsoleto luego de promocionar la réplica.

```sh
BASE_URL=https://localhost:8443 node security-tests/s4_sesion.mjs
```

Si el certificado local no está en el almacén de confianza de Node, configure `NODE_EXTRA_CA_CERTS=gateway/certs/ca.crt` con la CA de desarrollo existente. **No usar `NODE_TLS_REJECT_UNAUTHORIZED=0`** para aparentar una regresión exitosa.

Ejecutar `python3 reliability-tests/r1_replication_failover.py s4` (con `COMPOSE_PROJECT_NAME=p4r1cristian`); el script guarda `docs/p4/evidencia/R1/s4-regresion-salida.txt` y el resumen JSON **reales**, sin modificar las evidencias de S4 del P3. En ausencia de ejecución, S4 continúa «pendiente de re-verificación».
