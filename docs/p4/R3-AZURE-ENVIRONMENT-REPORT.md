# R3 · Entorno experimental de Azure

Responsable: Marlon David Pabón Muñoz. Windows conserva C:\Users\marlo\CollaBoard como repositorio principal. La copia experimental reside en /home/ph4ntom/CollaBoard de la VM collaboard-r3 (alias arqsoft-cloud). La VM VirtualBox se conserva como respaldo y quedó fuera de las operaciones.

## Infraestructura observada

| Control | Resultado |
|---|---|
| SSH | BatchMode con verificación estricta de host, usuario ph4ntom |
| IMDS | West US 2, Standard_B4as_v2 |
| SO, CPU e instrucciones | Ubuntu 24.04.5 LTS, x86_64, cuatro vCPU y AVX |
| Memoria efectiva | 15 GiB reportados, 14 GiB disponibles en reposo y sin swap |
| Volumen | Disco administrado Premium_LRS de 128 GiB, caché ReadWrite, DockerRoot en ext4 del disco de SO. 121 GiB libres después de instalar. |
| Red | eth0 10.40.1.4/24. Sin solapamiento observado de 10.40.1.0/24 con el bridge y pools Docker evaluados. |
| Reloj y salida | UTC, NTP sincronizado, DNS y HTTPS al repositorio oficial. Docker Hub entregó hello-world. |

La regla del NSG restringida a SSH proviene del aprovisionamiento descrito por el responsable. En esta fase no se cambiaron reglas ni se aprovisionaron recursos. La comprobación de prefijos cubre la subred anunciada a la VM. Antes de introducir peering o un generador en otra red, comprobar los prefijos adicionales.

## Transferencia y herramientas

Se reutilizó transfer_unix.py con la etiqueta prompt20-1. Se verificaron HEAD c1557b80b43a3092bb347a975adeed18074e8212 y rama feat/p4-Marlon-tarea, pack Git, roundtrip del parche de ocho archivos, SHA-256 de 75 archivos nuevos y permisos POSIX/LF. El pack excluye dos blobs de caché que ya faltan en HEAD. No se empaquetaron dotenv privados, credenciales, dependencias ni resultados locales ajenos a R3. Se preservaron las contribuciones y las referencias P3/Lab 6 que ya forman parte de Git. El ajuste posterior del runner y protocolo quedó registrado por separado con SHA de origen y destino. [Manifiesto](evidencia/R3/prompt20-1-manifiesto-transferencia.json) · [Restauración](evidencia/R3/prompt20-1-verificacion-transferencia.json) · [Ajuste verificado](evidencia/R3/prompt20-1-ajuste.json)

sudo -n true verificó la capacidad administrativa. Se reutilizó setup_unix.sh con paquetes oficiales y se utilizó sudo -n para instalar y probar el daemon. Se dejó intacta la membresía del grupo docker. Versiones verificadas: Engine y CLI 29.10.2, Buildx 0.39.1, plugin Compose 5.8.1, Python 3.12.3 con venv, Git 2.43.0, PyYAML 6.0.1, Node 22.24.0 y k6 0.54.0. hello-world salió correctamente. curl, jq, OpenSSL, sysstat, htop, tmux y taskset están disponibles. [Instalación original](evidencia/R3/prompt20-1-docker-instalacion.txt) · [Herramientas de usuario](evidencia/R3/prompt20-1-herramientas.txt)

Los modelos Compose A0/A/PSS pasaron con y sin benchmark en el plugin instalado. Conservan red MongoDB interna, volúmenes separados y cero publicaciones de MongoDB y PostgreSQL. El override de benchmark deja los dos bindings del reverse proxy en loopback. Se inspeccionaron cuatro workloads k6 de 60 s, pasaron diez unitarias del banco y cinco del control de créditos. El muestreador de huésped funcionó dos segundos sin carga. La compatibilidad de configuración TLS quedó lista para el piloto. El handshake con el gateway integrado y las regresiones siguen pendientes. [Verificación remota](evidencia/R3/prompt20-1-validacion-remota.txt)

## Capacidad y preparación experimental

Los 14 GiB disponibles superan el presupuesto provisional de 7,84 GiB del piloto. Los límites existentes se mantienen. Cuatro vCPU siguen siendo compartidas con el generador y el observador si se ejecutan en esta misma VM. La base del 40 % representa 1,6 vCPU equivalentes en promedio cuando se consumen todos los créditos. Una reserva de 360 s a 100 % consumiría hasta 14,4 créditos netos, más 2,4 reservados como margen. Es un presupuesto teórico para admisión. El saldo real no se observó. [Presupuesto del piloto](R3-UNIX-ENVIRONMENT-REPORT.md#modelos-y-capacidad) · [Especificación de la SKU](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/general-purpose/basv2-series) · [Modelo de créditos](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/b-series-cpu-credit-model)

Azure CLI no estaba disponible en Windows ni en la VM de esta ejecución. La captura autenticada de Azure Monitor queda pendiente. El [protocolo Azure](R3-AZURE-EXPERIMENTAL-PROTOCOL.md) documenta autenticación fuera del SUT, lectura de métricas, ventanas UTC, admisión PT1M, política de exclusión, ledger de reanudación y compatibilidad con Lab 6/P3. El runner exige admisión actual para bloques individuales en collaboard-r3 y separa campañas de Chat y Pixels. La segunda VM no fue aprovisionada. El túnel Windows está documentado y carece de calibración y validación como generador definitivo.

Para usar las herramientas que acceden al socket Docker como ph4ntom, falta autorización explícita para incorporar al usuario al grupo docker. Esta membresía concede privilegios equivalentes a root en la VM. El comando para una autorización personal es:

```powershell
ssh -t arqsoft-cloud 'sudo usermod -aG docker ph4ntom'
```

El Prompt 21 puede iniciar el despliegue mediante sudo -n. El acceso del runner sin sudo, la regresión integrada y los pilotos quedan pendientes. La campaña definitiva requiere además telemetría autenticada y calibración del generador. No se iniciaron servicios CollaBoard, pruebas destructivas ni carga de k6.
