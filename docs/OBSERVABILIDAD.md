# Observabilidad inicial

El objetivo de este hito es ver el estado del cluster y el consumo de la tienda con
metricas reales. Prometheus consulta los exportadores y guarda series temporales;
Grafana usa esas series para dibujar los paneles. Helm aplica un chart: un paquete
versionado de recursos y configuracion de Kubernetes.

## Componentes y alcance

Usamos `kube-prometheus-stack` 94.2.2 con Helm v4.3.2. Los paquetes se descargan de sus
origenes oficiales y se verifican por SHA256. Las siete imagenes se fijan por digest
en `infra/tools.lock.json` y en `deploy/monitoring/values.json`.

- Prometheus Operator administra el recurso Prometheus y los monitores.
- Prometheus recopila metricas cada 30 segundos.
- Node Exporter entrega CPU y memoria de los nodos.
- kube-state-metrics informa estados y replicas de Kubernetes.
- Grafana provisiona el dashboard `Tienda Cloud - Kubernetes` desde un ConfigMap.

El dashboard muestra nodos con metricas, replicas disponibles de la web, CPU y memoria
por nodo, y CPU y memoria de los contenedores de `tienda-cloud`. No mide todavia pedidos,
latencia de negocio ni tasa de errores de las APIs. Tampoco se habilitaron Alertmanager,
alertas propias, HPA o un sistema de logs.

Los monitores de etcd, controller-manager, scheduler y kube-proxy se desactivan para
esta topologia K3s. Esto afecta sus monitores del chart, no esos componentes del cluster.
Node Exporter usa la red de pods para que su scrape no requiera abrir TCP 9100 en AWS.
Sus montajes del nodo son de lectura. Prometheus usa el token proyectado del pod, sin
crear un token de ServiceAccount de larga duracion.

Grafana queda con el dashboard del proyecto y sin preinstalacion automatica de plugins.
El proceso tiene un startupProbe para dar tiempo al primer arranque. La prueba local
uso Docker con unos 3,7 GB disponibles: hubo presion de memoria al sumar Argo y el
monitoreo y fue necesario pausar Argo local y Compose durante la validacion. AWS tiene
dos EC2 de 4 GB; aun asi se conservan requests y limits para los componentes.

## Responsabilidades y datos

La plataforma de monitoreo se prepara con Helm mediante el ayudante administrador,
separada de la Application GitOps de las APIs y la web. Instalarla requiere permisos
para CRDs y RBAC de cluster. Argo conserva su alcance de aplicaciones en `tienda-cloud`.
Los helpers verifican el inventario y la identidad SSH contra AWS antes de operar.

Grafana y Prometheus usan Services ClusterIP, sin Ingress publico. La contrasena de
Grafana se genera una vez, se conserva en un archivo privado del servidor y se aplica
como Secret. El chart referencia ese Secret; la clave no aparece en los valores ni en
los logs del helper. Se rechazan credenciales ajenas o la perdida del archivo propio
antes de reemplazar una contrasena existente.

Esta primera version guarda las metricas en emptyDir, con retencion de seis horas y
limite de datos de 512 MB. Recrear el pod de Prometheus pierde ese historial. Grafana
tambien usa almacenamiento temporal; su dashboard y datasource se vuelven a provisionar.
No es una instalacion de alta disponibilidad ni un respaldo de datos de la tienda.

El escaneo de Trivy de CI sigue cubriendo las cuatro imagenes de la tienda. Los
componentes de monitoreo tienen referencias fijadas y controles del chart, pero no se
presentan como incluidos en ese escaneo.

## Instalar en el laboratorio

Una vez publicado el cambio y con las comprobaciones del PR aprobadas, desde
`~/tienda-cloud` en la terminal del laboratorio:

```bash
git switch main
git pull --ff-only origin main
set -o pipefail
python3 scripts/aws_monitoring.py --action install 2>&1 | tee output/aws/monitoring-install.log
```

El ayudante conserva las credenciales al repetirlo, verifica el chart y Helm y espera
los componentes. Despues consulta Prometheus para comprobar que lleguen metricas de los
nodos, las replicas disponibles de `web` y series de memoria de los contenedores.
Tambien verifica Grafana, su conexion con Prometheus y el dashboard provisionado.
El resumen publico queda en `output/aws/monitoring-summary.json`.

Consultas posteriores:

```bash
python3 scripts/aws_monitoring.py --action status
python3 scripts/aws_monitoring.py --action diagnose
python3 scripts/aws_monitoring.py --action check
```

`status` y `diagnose` muestran recursos y eventos. `check` consulta las metricas y el
dashboard; no crea pedidos ni cambia replicas.

## Abrir Grafana

Recuperar el acceso inicial en un archivo privado del laboratorio:

```bash
python3 scripts/aws_monitoring.py --action access
```

Abrir `tienda-cloud/output/aws/grafana-access.json` desde Files. Contiene el usuario y
la contrasena; no pegar ese archivo en el chat ni guardarlo en Git.

Con la PEM vigente descargada en Windows y la regla SSH /32 del operador, abrir otra terminal PowerShell. La PEM del laboratorio y la de Windows son archivos separados; actualizar una no modifica la otra.
Reemplazar `IP_EC2` por la IP vigente y conservar la verificacion de su huella SSH:

```powershell
ssh -i "C:\ruta\sesion-actual.pem" -o HostKeyAlgorithms=ssh-ed25519 -o ExitOnForwardFailure=yes -L 127.0.0.1:8091:127.0.0.1:8091 ec2-user@IP_EC2 "sudo -n k3s kubectl -n monitoring port-forward --address 127.0.0.1 svc/monitoring-grafana 8091:80"
```

Mantener la terminal abierta y entrar en `http://localhost:8091/d/tienda-cloud`.
La conexion de nuestra computadora al servidor viaja por SSH; el puerto 8091 es local.
Los graficos de CPU necesitan mas de una muestra: esperar un par de minutos si al
principio todavia no muestran una curva.

## Validacion

`check-monitoring.sh` corre en un contenedor con archivos publicos y una salida propia.
Verifica descargas, ejecuta Helm lint y renderiza el chart. Comprueba las imagenes por
digest, servicios internos y ausencia de Secrets renderizados. No monta claves, `.env`,
credenciales AWS ni estado de Terraform.

Las pruebas de los helpers cubren configuracion, descargas corruptas, extraccion
limitada al binario esperado, conservacion de credenciales y aceptacion de metricas.
La [prueba local real](evidence/monitoring-local-2026-11-30.json) termino con metricas
del nodo, las dos replicas de la web local, siete series de memoria de contenedores,
Grafana y datasource `OK`, y el dashboard provisionado.

La instalación en AWS también terminó correctamente. El resumen original de la
[tercera sesión](evidence/aws-session3-2026-11-30.json) registra dos nodos, tres réplicas
disponibles y ocho series de memoria de contenedores. Después de aplicar el cambio desde
Git, la [consulta de cuatro réplicas](evidence/gitops-four-replicas-2026-11-30.json)
confirmó cuatro disponibles y nueve series. El operador abrió el dashboard mediante SSH.

Para las capturas conviene seleccionar `Last 15 minutes` y pulsar `Refresh`, de modo
que el intervalo corresponda a la ejecución actual. La primera captura de cuatro
réplicas mostraba un nodo en ese panel; no se utiliza ese valor como evidencia de dos.
El JSON conserva la consulta directa posterior a Prometheus, que devolvió dos nodos
junto con sus ocho últimas muestras. La [captura final](evidence/grafana-aws-final-2026-11-30.png),
con `Last 15 minutes`, muestra dos nodos y la vuelta de cuatro a tres réplicas. El
[resumen de la reversión](evidence/gitops-return-three-2026-11-30.json) confirma ese estado.

## Referencias

- [Chart kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack).
- [Paquete del chart 94.2.2](https://github.com/prometheus-community/helm-charts/releases/tag/kube-prometheus-stack-94.2.2).
- [Helm v4.3.2](https://github.com/helm/helm/releases/tag/v4.3.2).
- [Configuracion de Grafana y preinstalacion de plugins](https://grafana.com/docs/grafana/latest/setup-grafana/configure-grafana/).
