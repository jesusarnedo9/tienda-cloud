# GitOps con Argo CD

Hasta este hito, un ayudante de Python enviaba los manifiestos por SSH y ejecutaba
`kubectl apply`. Ahora preparamos Argo CD dentro del cluster: lee Git, compara el estado
deseado con Kubernetes y aplica una sincronizacion cuando la solicitamos.

```mermaid
flowchart LR
    codigo[Codigo] --> ci[GitHub Actions: pruebas y escaneo]
    ci --> registry[Imagenes verificadas en GHCR]
    registry --> revision[PR con los digests elegidos]
    revision --> git[Manifiestos en main]
    git --> argo[Argo CD dentro de Kubernetes]
    argo -->|Sync manual| apps[Catalogo, pedidos y web]
```

Una nueva imagen publicada no cambia por si sola el despliegue. El manifiesto conserva
el digest elegido hasta que revisamos y cambiamos esa referencia en Git. En este primer
hito usamos la release `450f9e5`; la promocion automatica de nuevas releases queda para
un paso posterior. Podemos observar GitOps cambiando, por ejemplo, las replicas en un
PR y sincronizando ese commit despues de que pase CI.

## Alcance inicial

Argo administra nueve recursos: tres Deployments, tres Services, dos ConfigMaps y el
Ingress. `deploy/kubernetes/gitops` deriva del overlay de AWS y retira del resultado
el namespace, la DB, su servicio y configuracion, y la migracion. Los datos, las tres
credenciales y las migraciones siguen con la preparacion existente.

Los ConfigMaps y Services se sincronizan en la wave -10, las aplicaciones en la 0 y
el Ingress en la 10. Esto ordena las dependencias de esta primera adopcion. No se ha
implementado una migracion de esquema dentro de Argo ni un despliegue canary.

La Application sigue `main`, pero comienza con sincronizacion manual. No tiene
`automated`, poda automatica ni finalizador que borre recursos al eliminar la
Application. Los cambios fuera de Git quedan visibles como diferencias; no se corrigen
automaticamente en esta etapa. Si se elimina un pod, el Deployment de Kubernetes si
puede recrearlo para mantener sus replicas.

## Instalacion y permisos

Usamos Argo CD `v3.6.3`, compatible con la version de Kubernetes del proyecto segun
la matriz oficial. Los cuatro manifiestos de origen apuntan al commit
`b4accc482028fd529b3e4508ef9f28977b552b50`, con SHA256 en `infra/tools.lock.json`.
Las imagenes de Argo CD, Dex y Redis tambien se fijan por digest. Redis pertenece a la
plataforma de Argo; PostgreSQL sigue siendo la base de la tienda.

El instalador usa `namespace-install.yaml`, mas las tres CRDs instaladas por separado.
No crea ClusterRoles ni ClusterRoleBindings para los procesos de Argo. El ayudante
administrador necesita permiso para instalar esas CRDs, los roles y la plataforma.

Hay dos controles que se complementan:

- El AppProject acepta nuestro repositorio y el namespace `tienda-cloud`. Permite
  ConfigMaps, Services, Deployments e Ingress; rechaza recursos de alcance de cluster.
- Los Roles reales de Kubernetes permiten al controlador escribir esos recursos y leer
  pods y ReplicaSets. El servidor de la UI tiene lectura. Ninguno de esos roles concede
  lectura de Secrets de la tienda ni escritura de StatefulSets, PVC, Jobs o permisos.

Esto limita las llamadas a la API, pero no es aislamiento absoluto de credenciales:
un Deployment puede consumir Secrets del mismo namespace. Git y quienes revisan sus
PR siguen siendo parte de la confianza del sistema. El cluster es un laboratorio de
un solo equipo, no una plataforma para ejecutar cargas de terceros sin confianza.

El registro del cluster usa el ServiceAccount del propio proceso, con el namespace
`tienda-cloud` y `clusterResources=false`. No se copia un token de administrador a Git
ni se entregan credenciales AWS a Argo. El repositorio y las imagenes son publicos,
por lo que tampoco se necesita un token personal de GitHub para descargarlos.

Los siete componentes de la instalacion son de una sola replica: es una instalacion
para aprender y demostrar el flujo. El escaneo Trivy de CI conserva por ahora su alcance
de cuatro imagenes de la tienda; no se presenta como un escaneo de las imagenes de Argo.

## Probar en AWS

Primero deben estar funcionando K3s, PostgreSQL, las credenciales y las migraciones,
como en el despliegue ya realizado. Con este cambio mergeado y la pipeline de `main`
en verde, desde `~/tienda-cloud` en la terminal del laboratorio:

```bash
git switch main
git pull --ff-only origin main
python3 scripts/aws_argocd.py --action install
python3 scripts/aws_argocd.py --action status
```

El ayudante usa `~/sesion-actual.pem`, verifica el inventario y la identidad SSH contra
AWS, comprueba las descargas y espera a los componentes principales de Argo. Conserva
las claves que genero la plataforma al repetirlo y rechaza una instalacion ajena o una
actualizacion de version implicita. `--key RUTA` permite indicar otra PEM.

`install` registra la Application sin pedir un sync. Para solicitarlo:

```bash
python3 scripts/aws_argocd.py --action sync
```

Antes de enviar la operacion, este ayudante consulta el commit actual de `main` y su
workflow `CI`: exige que la ultima ejecucion correspondiente a ese commit haya terminado
en `success`. Si sigue corriendo, se detiene sin solicitar el sync. La consulta usa la
API publica de GitHub; un error o un limite de consultas tambien detiene este paso.

La operacion lleva ese SHA concreto y `prune=false`. El ayudante espera el resultado de
esa misma solicitud, no confunde un exito anterior con uno nuevo, y requiere `Synced`
y `Healthy`. Guarda el resumen publico en `output/aws/gitops-summary.json`.

Este control de CI corresponde al ayudante. Un administrador de Argo puede solicitar
una sincronizacion directamente desde su UI; no se afirma que el AppProject compruebe
la pipeline por su cuenta.

## Leer el resultado

- `Synced`: los recursos administrados coinciden con la revision comparada.
- `OutOfSync`: hay diferencias entre Git y Kubernetes; no es necesariamente una caida.
- `Healthy`: las comprobaciones de salud de los recursos son correctas. No sustituye
  una prueba funcional de pedidos.
- `Progressing`: hay recursos iniciandose o un rollout en curso.
- Una condicion de comparacion puede indicar que Git no esta accesible o que el path
  todavia no existe en la revision consultada.

El estado se puede consultar sin crear pedidos:

```bash
python3 scripts/aws_argocd.py --action status
```

Una vez registrada la Application, el despliegue manual de las aplicaciones se detiene
para evitar que dos administradores se pisen. `aws_session.py --apply` sigue sirviendo
para preparar un cluster nuevo; sobre esta instalacion adoptada, usar Argo para los
cambios de aplicaciones. La infraestructura conserva su plan de Terraform y el acceso
web se puede ajustar con `aws_web.py`.

## Abrir el panel por un tunel

Argo conserva un Service ClusterIP, sin Ingress publico ni otro puerto abierto en AWS.
Para consultar el acceso inicial desde el laboratorio:

```bash
python3 scripts/aws_argocd.py --action access
```

La respuesta privada se guarda en `output/aws/argocd-access.json`, con permisos 0600.
Se puede abrir desde Files. Contiene el usuario inicial `admin`, la clave inicial, la IP
del servidor y su huella SSH verificada. No pegar ese archivo en el chat ni agregarlo
a Git. Si se retiro la clave inicial o ya se cambio, usar las credenciales administradas.

Para el tunel desde nuestra computadora, necesitamos la PEM actual fuera del repo y
una regla SSH TCP 22 para nuestra IPv4 /32 en el grupo de los nodos. Se puede agregar
desde la consola de AWS; el ayudante no abre SSH automaticamente para otra direccion.
En PowerShell, reemplazar la ruta y la IP:

```powershell
ssh -i "C:\ruta\sesion-actual.pem" -o HostKeyAlgorithms=ssh-ed25519 -o ExitOnForwardFailure=yes -L 127.0.0.1:8090:127.0.0.1:8090 ec2-user@IP_EC2 "sudo k3s kubectl -n argocd port-forward --address 127.0.0.1 svc/argocd-server 8090:443"
```

En la primera conexion, comparar la huella SSH mostrada con la obtenida de AWS antes
de aceptarla. Mantener esa terminal abierta y entrar en `https://localhost:8090`.
El certificado interno de Argo puede provocar la advertencia del navegador; el tunel
SSH verificado lleva la conexion al servicio interno. Al cerrar la terminal termina el
acceso local. El archivo privado facilita la primera entrada, no configura SSO ni rota
la clave de administrador.

## Comprobaciones y estado de este hito

- Kubeconform valida los nueve recursos de aplicacion, los cuatro objetos de permisos
  y Application/AppProject contra esquemas derivados de las CRDs oficiales fijadas.
- El control de referencias comprueba los digests y los nueve objetos exactos del overlay.
- Las pruebas de los ayudantes verifican origen, permisos, politica manual, conservacion
  de Secrets, guard de CI y seguimiento de la solicitud concreta.
- La instalacion real en kind arranco sus siete componentes. Probamos login por un
  forward local, los permisos efectivos y una segunda instalacion que conservo las
  credenciales de Argo y el UID del PVC de la tienda.

La [evidencia local](evidence/argocd-install-local-2026-11-30.json) registra esos resultados.
Despues de publicar el cambio tambien comprobamos la comparacion local con Git,
sin solicitar un sync. La [evidencia de comparacion](evidence/argocd-compare-local-2026-11-30.json)
registra la revision obtenida y la ausencia de condiciones de error.

En AWS, el operador instalo Argo y completo el primer sync manual el 30 de noviembre:
`Synced`, `Healthy`, operacion `Succeeded` y sin condiciones de error, sobre el commit
`cc2b6b55975c75f33b8e56b0453f337af3f334de`, cuya CI estaba aprobada. Desde su computadora
la web respondio HTTP 200, salud `ok` y cinco productos. La [evidencia de AWS](evidence/argocd-aws-2026-11-30.json)
separa la salida del operador de las consultas externas. El primer `Unknown` fue una
lectura sin comparacion terminada; no se presenta como un fallo de instalacion. El
acceso a la UI de AWS por tunel tambien se comprobo: las capturas muestran `Healthy`,
`Synced`, `Sync OK` y la sincronizacion automatica desactivada. La [tarjeta de la
aplicacion](evidence/argocd-aws-card-2026-11-30.png) identifica el repositorio y el path.

![Estado de Argo CD en AWS despues del primer sync](evidence/argocd-aws-status-2026-11-30.png)

## Primer cambio desde Git: tercera replica de la web

El primer sync adopto recursos que ya existian. Para comprobar un cambio concreto,
el overlay GitOps ahora declara tres replicas de `web`; el overlay de arranque mantiene
dos. Las APIs siguen con dos replicas y PostgreSQL con una. Al mergear este cambio,
Argo debe mostrar `OutOfSync` hasta que solicitemos otro sync manual.

Despues del sync, el resultado esperado es un Deployment `web` con tres replicas
listas, `Synced` y `Healthy`. La tercera replica no agrega capacidad de nodos: usa los
recursos disponibles de las dos EC2. Tampoco es autoescalado por carga.

El cambio se publico y se comprobo en AWS el 30 de noviembre. Argo completo el sync
del commit `6fabb3beb6d5085bd63707371398b37787211262`: `Synced`, `Healthy` y `Succeeded`.
La consulta directa encontro `web` con 3 replicas actualizadas, listas y disponibles;
`catalog` y `orders` mantuvieron 2. La web respondio HTTP 200 y cinco productos. La
[evidencia del cambio de replicas](evidence/argocd-web-scale-2026-11-30.json) conserva
el resumen original y esas comprobaciones. Las capturas anteriores corresponden al
primer sync, antes de esta modificacion.

## Cambio de tres a cuatro réplicas

La siguiente demostración modificó solamente `count` de la web en el overlay GitOps.
El PR #8 dejó el commit `ec8abc3e8515e65230f7b5c70d9b35ecbda68cfd` en `main`.
La [pipeline de ese commit](https://github.com/jesusarnedo9/tienda-cloud/actions/runs/46555618458)
terminó correctamente antes del sync manual. Argo respondió `Synced`, `Healthy` y
`Succeeded`; Prometheus confirmó cuatro réplicas disponibles.

La [evidencia de la demostración](evidence/gitops-four-replicas-2026-11-30.json)
conserva ambos resúmenes originales. Es un cambio de configuración declarada en Git;
las imágenes de la tienda siguen fijadas a la misma release por digest.

## Reversión a tres réplicas desde Git

El PR #9 restauró `count: 3` y dejó el commit
`b3f0788dee44bc484889fca895ee9707930c5e1c` en `main`. Después de que su
[pipeline](https://github.com/jesusarnedo9/tienda-cloud/actions/runs/46560713123)
terminara correctamente, se solicitó otro sync manual. Argo alcanzó `Synced`,
`Healthy` y `Succeeded`. Prometheus volvió a informar tres réplicas disponibles
junto con los dos nodos. La web, su salud y el catálogo respondieron HTTP 200.

La [evidencia de la reversión](evidence/gitops-return-three-2026-11-30.json)
conserva las revisiones y los estados. La [captura final de Grafana](evidence/grafana-aws-final-2026-11-30.png)
muestra el descenso de cuatro a tres. Se restauró un valor de configuración mediante
otro PR; no se modificaron las imágenes, los pedidos ni las migraciones.

## Preparación de HTTPS fuera de Argo

La configuración TLS del controlador es parte de la plataforma: `aws_tls.py` administra
un Secret, el TLSStore predeterminado y un HelmChartConfig de Traefik en `kube-system`.
Sus archivos públicos están en `deploy/tls`. La clave se genera dentro de EC2 y no entra
en Git. El helper rechaza configuraciones ajenas antes de modificarlas.

Argo conserva los mismos nueve recursos y permisos de aplicación. El Ingress del overlay
de AWS declara `websecure` y TLS; no necesita leer la clave privada ni administrar el
TLSStore. Las APIs y Nginx siguen usando HTTP dentro del clúster. En una instalación
nueva, el arranque prepara y comprueba TLS antes de que Argo adopte la aplicación.

## Referencias

- [Instalacion y matriz de versiones](https://argo-cd.readthedocs.io/en/stable/operator-manual/installation/).
- [Configuracion declarativa y clusters por namespace](https://argo-cd.readthedocs.io/en/stable/operator-manual/declarative-setup/).
- [AppProjects y recursos permitidos](https://argo-cd.readthedocs.io/en/stable/operator-manual/project-specification/).
- [Fases y waves](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/).
