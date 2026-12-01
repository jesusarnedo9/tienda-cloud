# Demostración y operación de Tienda Cloud

El recorrido reúne la aplicación, CI, Terraform, Kubernetes, GitOps y observabilidad.
La evidencia corresponde a una instalación temporal de AWS Academy con dos EC2.
Los productos y pedidos son ficticios. Las IP cambian entre sesiones; Git y GHCR
conservan el código y las imágenes fuera del laboratorio.

## Preparar una sesión nueva

1. Iniciar el laboratorio y actualizar sus tres credenciales temporales en
   `~/.aws/credentials`: Access Key ID, Secret Access Key y Session Token.
2. Comprobar `aws sts get-caller-identity` en la terminal Linux del laboratorio.
3. Guardar su PEM vigente en `~/sesion-actual.pem`. Si se usarán los paneles desde
   Windows, descargar también una copia allí. No copiar la clave en Git ni en el chat.
4. Actualizar el repositorio con `git pull --ff-only origin main`.
5. Obtener la IPv4 pública de la computadora desde PowerShell:

```powershell
curl.exe -4 https://checkip.amazonaws.com
```

Desde `~/tienda-cloud`, en el laboratorio, reemplazar `IP_PUBLICA_PC` y ejecutar:

```bash
python3 scripts/aws_session.py --web-ip IP_PUBLICA_PC --apply
```

El ayudante comprueba la PEM y la cuenta, prepara y valida el plan, aplica Terraform,
instala K3s, prepara la DB y las migraciones y comprueba un pedido y su reintento.
Antes de habilitar el acceso público prepara HTTPS en Traefik, comprueba el certificado
y la redirección y exporta `output/aws/tienda-cloud.crt`. Habilita 443 y 80 para la IP de
la computadora. Sin `--apply` solo prepara
el plan. El estado anterior se conserva: permite identificar los recursos ya existentes.

Este comando corresponde al arranque de una instalación antes de su adopción por Argo.
Si la Application ya existe, el despliegue manual se detiene para evitar dos escritores.
En ese caso consultar el estado y continuar los cambios de aplicación desde GitOps.

## Comprobar HTTPS desde la computadora

Descargar `output/aws/tienda-cloud.crt` desde Files y guardarlo en la carpeta local
`output/aws`. Solo contiene el certificado público. Reemplazar `IP_EC2` por el valor
que devolvió Terraform y comprobar desde PowerShell:

```powershell
curl.exe --cacert .\output\aws\tienda-cloud.crt https://IP_EC2/health
```

El navegador puede mostrar una advertencia porque el certificado es autofirmado.
La comprobación con `--cacert` valida su identidad sin omitir TLS. Descargar nuevamente
el certificado al cambiar de sesión o después de renovar la identidad del servidor.
La [guía de HTTPS](HTTPS.md) separa estos pasos del acceso por SSH.

## Preparar GitOps y el monitoreo

Después del arranque correcto de la tienda:

```bash
python3 scripts/aws_argocd.py --action install
python3 scripts/aws_argocd.py --action sync
python3 scripts/aws_monitoring.py --action install
```

El sync exige que la pipeline del commit actual de `main` haya terminado correctamente.
Argo administra nueve recursos de aplicación: configuración, Services, Deployments e
Ingress. La DB, sus credenciales y las migraciones conservan su preparación separada.
La sincronización es manual y no tiene poda automática.

Las imágenes se descargan de GHCR por digest. Publicar una imagen nueva no actualiza
por sí solo los manifiestos ni la Application. Se elige su referencia en un PR.

Para consultar sin reinstalar:

```bash
python3 scripts/aws_argocd.py --action status
python3 scripts/aws_monitoring.py --action check
python3 scripts/aws_deploy.py --action status
```

## Abrir los paneles desde Windows

Habilitar SSH 22 desde la IPv4 /32 de la computadora en el grupo del servidor,
conservando el acceso de la terminal del laboratorio. Argo y Grafana no necesitan
reglas públicas para 8090 ni 8091. Sus Services siguen siendo ClusterIP.

Recuperar el acceso en archivos privados del laboratorio:

```bash
python3 scripts/aws_argocd.py --action access
python3 scripts/aws_monitoring.py --action access
```

Desde Files, consultar `output/aws/argocd-access.json` y `grafana-access.json`.
Contienen las contraseñas iniciales y están excluidos de Git.

Comparar las huellas de las PEM si hay dudas sobre la copia de Windows:

```bash
ssh-keygen -lf ~/sesion-actual.pem
```

```powershell
ssh-keygen -lf "C:\ruta\sesion-actual.pem"
```

Deben identificar la misma clave. La huella `ssh_host_fingerprint` del archivo de Argo
identifica al servidor; es distinta de la huella de nuestra PEM. Compararla con la
que SSH presenta al conectar por primera vez y aceptar solo si coincide.

Conservar estas dos terminales PowerShell abiertas, reemplazando la ruta de la PEM e
`IP_EC2` por los valores vigentes:

```powershell
ssh -i "C:\ruta\sesion-actual.pem" -o IdentitiesOnly=yes -o HostKeyAlgorithms=ssh-ed25519 -o ExitOnForwardFailure=yes -L 127.0.0.1:8090:127.0.0.1:8090 ec2-user@IP_EC2 "sudo -n k3s kubectl -n argocd port-forward --address 127.0.0.1 svc/argocd-server 8090:443"
```

```powershell
ssh -i "C:\ruta\sesion-actual.pem" -o IdentitiesOnly=yes -o HostKeyAlgorithms=ssh-ed25519 -o ExitOnForwardFailure=yes -L 127.0.0.1:8091:127.0.0.1:8091 ec2-user@IP_EC2 "sudo -n k3s kubectl -n monitoring port-forward --address 127.0.0.1 svc/monitoring-grafana 8091:80"
```

Abrir Argo en `https://localhost:8090/` y Grafana en
`http://localhost:8091/d/tienda-cloud`. Para mostrar la sesión actual, elegir
`Last 15 minutes` y pulsar `Refresh`. Los contadores se contrastan con el resumen de
`--action check`, no con un intervalo histórico de otra prueba.

## Recorrido para mostrar el proyecto

1. Abrir la tienda por HTTPS en la IP vigente y comprobar el certificado exportado.
   Mostrar catálogo, carrito y un pedido de prueba.
2. Mostrar en GitHub las pruebas de aplicación, el escaneo y la publicación de imágenes.
   El job publica los mismos archivos de imagen que pasaron las comprobaciones.
3. Mostrar el plan de Terraform y los dos nodos K3s. Explicar qué se automatiza y qué
   valores temporales aporta cada sesión.
4. Abrir Argo, señalar el repositorio, el path, el commit y los estados `Synced` y `Healthy`.
5. Cambiar una configuración de aplicación en una rama, revisar el PR y pasar CI.
   Después del merge esperar también la pipeline de `main` y solicitar el sync manual.
6. Verificar el cambio en Kubernetes y Grafana. Para volver a la configuración previa,
   enviar otro PR que restaure ese valor y repetir CI y sync.

El cambio de esta demostración es de réplicas, sin modificar la imagen ni el esquema.
No se presenta como canary, autoescalado por carga ni reversión de una migración.

## Resultados registrados

Las comprobaciones de AWS de noviembre corresponden a la versión HTTP. HTTPS tiene
una [prueba local con Traefik](evidence/tls-local-2026-12-01.json); todavía falta registrar
la integración de ese cambio en una nueva sesión de AWS.

| Comprobación | Resultado observado |
| --- | --- |
| Pedido dentro de AWS | HTTP 201; reintento recupera el mismo pedido y el stock pasa de 35 a 34 una sola vez. |
| Acceso desde la computadora | Web, salud y catálogo responden HTTP 200; cinco productos. |
| Reemplazo de un pod web | Tres réplicas listas en 3,65 segundos observados; 20 consultas HTTP correctas y mismo pod de DB y PVC. |
| Cambio desde Git | CI aprobada y sync del commit `ec8abc3`; cuatro réplicas confirmadas por Prometheus. |
| Monitoreo | Dos nodos con métricas, Grafana y datasource correctos; CPU, memoria y réplicas. |
| Reversión desde Git | Otro PR y sync del commit `b3f0788` restauran tres réplicas, con Argo sano y HTTP 200. |

Los resúmenes se guardan en [la sesión de AWS](evidence/aws-session3-2026-11-30.json),
[la recuperación del pod](evidence/web-recovery-aws-2026-11-30.json) y
[el cambio de réplicas](evidence/gitops-four-replicas-2026-11-30.json). La
[reversión](evidence/gitops-return-three-2026-11-30.json) y la
[captura final de Grafana](evidence/grafana-aws-final-2026-11-30.png) completan el recorrido.
Los tiempos originales se conservan en UTC; la sesión corresponde al 30 de noviembre
según la hora de Argentina.

La prueba de recuperación reemplaza un único pod web, con las demás réplicas listas.
Los 20 resultados HTTP son muestras de esa prueba breve. No equivalen a un ensayo de
carga ni demuestran continuidad frente a una caída del nodo o del control plane.

## Guardar evidencia y cerrar

Guardar capturas de la tienda, Argo con su commit y Grafana, junto con la ejecución de
CI correspondiente. Evitar contraseñas, credenciales AWS, kubeconfig, tokens y archivos
privados. Un video corto puede seguir el recorrido anterior y mostrar el cambio aplicado.

Antes de cerrar, actualizar el respaldo privado:

```bash
python3 scripts/aws_session.py --backup
```

Descargar desde Files `terraform-estado.json` y `resumen-despliegue.json`, que quedan
en work. Descargar también los resúmenes de GitOps y monitoreo de `output/aws`.
El estado de Terraform se conserva de forma privada: no es un respaldo de PostgreSQL.

Para retirar la infraestructura administrada, preparar y revisar un plan de destrucción:

```bash
./output/tools/terraform/terraform -chdir=infra/aws-lab plan -destroy -var-file=../../output/aws/session.tfvars.json -out=../../output/aws/destroy.tfplan
```

Este plan no elimina todavía recursos. Después de comprobar su cuenta, región y recursos,
el operador puede aplicar el plan guardado:

```bash
./output/tools/terraform/terraform -chdir=infra/aws-lab apply ../../output/aws/destroy.tfplan
```

La destrucción elimina las instancias y sus discos, incluidos los datos de esta demo.
Guardar la evidencia antes de aplicarla y realizarla con las credenciales aún vigentes.
Cerrar los túneles cuando ya no se usen. No depender del vencimiento de la sesión como
única comprobación de limpieza.
