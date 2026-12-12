# R3 · Protocolo experimental en Azure

Usar tras la aceptación del despliegue. El [runbook R3](R3-EXPERIMENT-RUNBOOK.md) conserva estados A0, A, B, C y D, restauración y RTO/RPO. Las campañas de Chat y Pixels se ejecutan por separado.

## Créditos y recursos

Standard_B4as_v2 tiene 4 vCPU, base del 40 % (1,6 vCPU equivalentes), 120 créditos iniciales y máximo de 2304. Las cifras nominales no indican el saldo actual. El consumo neto máximo es 2,4 créditos/min a CPU 100 %. Reservar 360 s por bloque, incluidos preparación, warm-up de 15 s, medición de 60 s, 10 s de gracia, drenaje, reconciliación y restauración. La reserva máxima es 14,4 créditos más 2,4 de margen. Un exceso de tiempo deja la corrida sin verificar y permite completar la restauración. Congelar la duración y banda de créditos para todas las condiciones. 60–90 es una banda de ejemplo, no un saldo observado. [SKU](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/general-purpose/basv2-series) · [Modelo de créditos](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/b-series-cpu-credit-model)

El límite de VM uncached publicado es 6400 IOPS y 145 MB/s. El tier del disco, caché y bursting pueden imponer límites distintos. Registrar la configuración efectiva y las métricas de VM y disco. Mantener disco y límites de producción entre condiciones. [Métricas de Azure](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/supported-metrics/microsoft-compute-virtualmachines-metrics)

## Captura y admisión

Autenticar Azure CLI oficial en Windows mediante navegador, con permiso de lectura de la VM y sus métricas. La caché de autenticación permanece en Windows. Guardar cada intento en el directorio privado de la campaña. Sustituir suscripción y grupo.

```powershell
az login
az account set --subscription '<suscripción Azure for Students>'
$vm = az vm show -g '<grupo de recursos>' -n collaboard-r3 --query id -o tsv
az monitor metrics list-definitions --resource $vm -o table
$dir = Join-Path $env:USERPROFILE 'CollaBoard-Azure-evidencia'
New-Item -Path $dir -ItemType Directory -Force | Out-Null
$attempt = [guid]::NewGuid().ToString('N')
$now = [DateTime]::UtcNow
$from = $now.AddMinutes(-15).ToString('yyyy-MM-ddTHH:mm:ssZ')
$to = $now.ToString('yyyy-MM-ddTHH:mm:ssZ')
$pre = Join-Path $dir "$attempt-pre.json"
$gate = Join-Path $dir "$attempt-gate.json"
python -B rendimiento/r3/azure_credits.py collect --resource $vm --start $from --end $to --quick --out $pre
if ($LASTEXITCODE) { exit $LASTEXITCODE }
python -B rendimiento/r3/azure_credits.py admit --capture $pre --slot B.pixels.50.1 --protocol azure-r3-v1 --ledger $dir --seconds 360 --low 60 --high 90 --out $gate
if ($LASTEXITCODE) { exit $LASTEXITCODE }
scp -o BatchMode=yes -o StrictHostKeyChecking=yes $gate "arqsoft-cloud:/home/ph4ntom/$attempt-gate.json"
```

La admisión exige tres minutos cerrados comunes a PT1M de Remaining, Consumed y Percentage CPU. Pide datos cuya última marca tenga como máximo cuatro minutos, descuenta consumo máximo desde el inicio del minuto hasta el último inicio autorizado y contempla acumulación en la cota superior. La admisión expira tras 45 s. El ledger reconoce VERIFIED por recurso, protocolo, condición, workload, VUs y repetición. Una corrida válida queda fuera de la lista de pendientes. Cambiar el identificador del protocolo si cambia la configuración congelada.

Desde la sesión Ubuntu preparada, iniciar solo con una admisión vigente. Los arrays common y app_args se definen en el runbook. C y D requieren además la opción de fallo explícita del runbook, una vez autorizadas esas pruebas.

```bash
taskset -c "$R3_GENERATOR_CPUS" bash rendimiento/r3/run.sh "${common[@]}" "${app_args[@]}" \
  --condition B --workload pixels --vus 50 --rep 1 \
  --azure-admission "$HOME/<intento>-gate.json" --evidence-dir "$R3_RESULTS/azure"
```

El runner bloquea campañas concurrentes en el SUT y registra los tiempos UTC en azure-block.json. Limitar el workload gateway a calibración y obtener una lectura nueva antes de la campaña. Para Linux, iniciar desde una segunda sesión el siguiente muestreador antes del arranque y guardar su inicio UTC. Los resultados del runner ya incluyen los datos de Docker stats. Mantener la misma cadencia y afinidades en todas las repeticiones.

```bash
bash rendimiento/r3/sample_azure_guest.sh "$R3_RESULTS/guest-<intento>" 360
```

Recuperar con SCP ambas carpetas en Windows. Esperar al menos cuatro minutos después del bloque antes de consultar el período completo. Si faltan muestras del minuto posterior o hay huecos, repetir la consulta más tarde con un nombre nuevo.

```powershell
$block = Join-Path $dir '<run-id>\azure-block.json'
$timing = Get-Content $block -Raw | ConvertFrom-Json
$from = ([DateTimeOffset]::Parse($timing.started_utc)).AddMinutes(-3).UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')
$to = ([DateTimeOffset]::Parse($timing.finished_utc)).AddMinutes(4).UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')
$captureId = [guid]::NewGuid().ToString('N')
$post = Join-Path $dir "$captureId-post.json"
python -B rendimiento/r3/azure_credits.py collect --resource $vm --start $from --end $to --out $post
if ($LASTEXITCODE) { exit $LASTEXITCODE }
python -B rendimiento/r3/azure_credits.py classify --capture $post --gate $gate --block $block --out (Join-Path $dir "classification-$captureId.json")
```

El colector conserva créditos, porcentaje de CPU, IOPS, ancho de banda, latencia, cola de disco, burst de disco cuando está disponible, operaciones y bytes de lectura/escritura y red. El cruce con Linux/k6 usa intervalos UTC. Conservar los promedios PT1M como tales. El portal permite abrir VM → Monitoring → Metrics, elegir ventana UTC y grano de 1 minuto, Average o Sum según el catálogo, y exportar a Excel cuando esa opción esté disponible. Guardar el ID y ventana junto al export. La admisión automatizada requiere el JSON original de la CLI. [CLI de métricas](https://learn.microsoft.com/en-us/cli/azure/monitor/metrics) · [Agregación](https://learn.microsoft.com/en-us/azure/azure-monitor/metrics/metrics-aggregation-explained)

Si el saldo observado es cero durante el bloque, excluir por agotamiento y contrastar CPU próxima al 40 % y cola runnable para caracterizar throttling. Si faltan muestras o la cota intraminuto admite un saldo cero, clasificar NOT_VERIFIED. Solo VERIFIED entra al análisis definitivo. Conservar los intentos excluidos y sus datos crudos.

## Generador y compatibilidad Lab 6/P3

Una segunda VM de 2 vCPU en West US 2 aislaría CPU y RAM y acortaría el trayecto, con cuota, costo, autorización y acceso TLS privado restringido todavía pendientes. Calibrar su capacidad y créditos si se elige una SKU burstable. Por Windows se puede probar la opción de túnel siguiente sin exponer el gateway. Usar la CA emitida para localhost. Medir RTT WAN, jitter, ancho de banda, CPU de k6 y carga de sshd, junto con latencias directas de control. El runner actual presupone k6 local, así que la variante remota requiere separar lanzador y coordinar timestamps. Los pilotos locales usan las afinidades del runbook y se registran como generador compartido.

```powershell
ssh -N -o BatchMode=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -L 127.0.0.1:18443:127.0.0.1:18443 arqsoft-cloud
```

Conservar 60 s efectivos y tres repeticiones independientes por nivel. Añadir niveles adaptativos alrededor de la rodilla. Predeclarar SLO, error admisible y bandas. Reportar óptimo operativo, cambio de pendiente y el criterio del 95 % del máximo estable si es comparable al Lab 6, límite práctico, SLO y primer error. Separar HTTP, admisión y confirmación durable del intervalo y del cierre. TPM = 60 × TPS. A0 verifica durabilidad al cierre. Incluir avg/P50/P95/P99, CPU por componente respecto de su cuota, memoria, disco, red, reintentos y edad de cola. Registrar lag con consultas de estado separadas y espaciadas, con roles y optime por miembro. Mantener RTO/RPO y regresión WebSocket/agrupación de 50 ms. Aplicar L = X·R, N = X·(R+Z) y D = U/X a ventanas estacionarias con fronteras y unidades comunes. Usar tablas y curvas compatibles con P3. [Informe P3](../p3/informe/p3_1e_actualizado.md) · [Tablas Lab 6](../../Pruebas%20en%20vivo/lab6-p3/resultados/tablas-rodilla-p3.md)
