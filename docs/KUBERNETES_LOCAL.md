# Kubernetes local

En este hito levantamos la tienda en un Kubernetes local, usando las imágenes que ya
pasaron la pipeline y se publicaron en GHCR. No volvemos a construirlas. La versión
fijada es el commit `450f9e55887a3fb05cba3c7128f448f622204181`, guardado en
`deploy/releases/450f9e5.json` junto con los digests y la ejecución de GitHub.
Publicar otra versión en GHCR no cambia automáticamente el clúster: primero se actualizan
las referencias de los manifiestos. La sincronización de AWS está detallada en la [guía de GitOps](GITOPS.md).

Este entorno permite probar la orquestación en la computadora. La instalación de AWS
con Terraform y dos nodos K3s tiene su propia [guía del laboratorio](../infra/aws-lab/README.md).

## Qué cambia respecto a Compose

| Componente | Qué hace en esta instalación |
| --- | --- |
| kind | Crea un nodo Kubernetes dentro de un contenedor de Docker. |
| Namespace `tienda-cloud` | Agrupa los recursos de esta tienda. No aísla por sí solo su red. |
| Deployment | Mantiene dos pods de catálogo, dos de pedidos y dos de web. Si se borra uno, crea su reemplazo. |
| Pod | Ejecuta una instancia de un componente. En este hito cada pod tiene un contenedor. |
| Service | Da un nombre estable para llegar a los pods, aunque estos se recreen. |
| StatefulSet `db` | Mantiene el pod `db-0`, que vuelve a usar su almacenamiento al recrearse. |
| PVC `data-db-0` | Solicita el volumen donde se guardan productos, pedidos y stock. |
| Job `migrate` | Aplica o verifica las migraciones y termina. `Completed` es su estado esperado. |
| ConfigMap | Guarda configuración y los scripts de inicialización y migración. |
| Secret | Proporciona las contraseñas a los componentes que las necesitan. |
| Kustomize | Une los archivos y fija los digests, sin duplicar los scripts SQL del proyecto. |

Docker sigue siendo necesario para ejecutar el nodo de kind. Las aplicaciones dentro
del nodo las administra Kubernetes mediante su runtime de contenedores.

## Recorrido de una solicitud

```mermaid
flowchart LR
    browser["Navegador: localhost:8082"] --> forward["kubectl port-forward"]
    forward --> web["Web: dos pods con Nginx"]
    web --> catalogSvc["Service catalog"]
    web --> ordersSvc["Service orders"]
    catalogSvc --> catalog["Dos pods de catalogo"]
    ordersSvc --> orders["Dos pods de pedidos"]
    catalog --> dbSvc["Service db"]
    orders --> dbSvc
    dbSvc --> db["StatefulSet: db-0"]
    db --> pvc["PVC: data-db-0"]
```

Los Services de catálogo, pedidos y web son internos, de tipo ClusterIP. El acceso
local se abre con un port-forward ligado a `127.0.0.1`; no publicamos APIs ni PostgreSQL
en Internet. Un port-forward elige un pod de web y sirve para esta práctica, no reemplaza
un Ingress ni demuestra balanceo del tráfico externo entre las dos webs.

El Service de la base es headless: su nombre `db` resuelve al pod de PostgreSQL. Las APIs
siguen usando `DB_HOST=db`, porque `localhost` apuntaría a su propio pod.

## El ajuste de Nginx

La configuración de Compose usa el DNS de Docker, `127.0.0.11`. Ese resolver no corresponde
a Kubernetes. En `deploy/kubernetes/base/nginx.conf` Nginx consulta los Services `catalog`
y `orders` al arrancar, usando el DNS del pod. Sus ClusterIP permanecen al reemplazar
los pods, así que no necesita volver a resolver el nombre por cada cambio de réplica.

El archivo se monta como ConfigMap sobre la configuración de la misma imagen de web.
No se cambió el frontend ni se generó otra imagen para esta prueba.

## Levantar la tienda

Requisitos: Docker Desktop con motor Linux, Git, PowerShell 7 y `kubectl`. Docker Desktop
ya incluye `kubectl` en esta máquina. El ayudante descarga kind v0.33.0 para Windows x64
en `output/tools`, comprueba su SHA256 y usa Kubernetes v1.36.4 por digest. No instala
kind globalmente ni cambia el kubeconfig habitual del usuario.

Desde la raíz del proyecto:

```powershell
.\scripts\kubernetes-local.ps1 -Action Up
```

El ayudante hace lo siguiente:

1. Crea o reutiliza el clúster local `tienda-cloud`.
2. Genera los manifiestos y verifica sus referencias contra la release.
3. Crea el namespace y tres contraseñas aleatorias de esta instalación.
4. Aplica la base y espera que su pod esté listo.
5. Crea el Job de migración y espera que termine correctamente.
6. Aplica las APIs y la web, y espera sus réplicas listas.

Kubernetes no tiene el `depends_on` de Compose. Por eso el ayudante ordena las etapas
con etiquetas `tienda-cloud/phase`. Las probes también controlan si un contenedor está
listo para recibir solicitudes.

Para abrir el acceso desde otra terminal:

```powershell
.\scripts\kubernetes-local.ps1 -Action Open
```

Entrar a [http://localhost:8082](http://localhost:8082). Mantener esa terminal abierta;
`Ctrl+C` cierra solamente el port-forward. La tienda de Compose puede seguir en 8080.
Son instalaciones y bases distintas.

Para ver el estado o repetir el despliegue:

```powershell
.\scripts\kubernetes-local.ps1 -Action Status
.\scripts\kubernetes-local.ps1 -Action Deploy
```

Al repetirlo, se conservan las contraseñas y el PVC. Se vuelve a crear el Job de migración;
si la versión ya está aplicada, verifica su checksum y termina sin rehacer las tablas.
No modifica las contraseñas de roles existentes solo por cambiar un Secret.

## Ver lo que hace Kubernetes

El archivo de acceso propio está en `output/kubernetes/kubeconfig`. Estos comandos
apuntan explícitamente a él y al contexto de esta práctica:

```powershell
$kc = '.\output\kubernetes\kubeconfig'
kubectl --kubeconfig $kc --context kind-tienda-cloud get nodes
kubectl --kubeconfig $kc --context kind-tienda-cloud -n tienda-cloud get deployments,pods,services,pvc,jobs
kubectl --kubeconfig $kc --context kind-tienda-cloud -n tienda-cloud logs job/migrate
```

Si un pod queda pendiente o falla, `kubectl describe pod <nombre>` muestra sus eventos,
y `kubectl logs <nombre>` muestra la salida del contenedor. Usar el mismo kubeconfig,
contexto y namespace de los comandos anteriores.

## Probar recuperación y persistencia

```powershell
.\scripts\test-kubernetes.ps1
```

Esta prueba crea un pedido ficticio y consume una unidad de un producto de la tienda
Kubernetes. Después verifica:

- Web y catálogo responden desde el port-forward.
- El pedido devuelve 201 y su consulta coincide con lo guardado.
- Repetir la misma clave devuelve 200, el mismo pedido y un único descuento de stock.
- Al borrar un pod de pedidos, el Deployment repone su réplica y el pedido sigue disponible.
- Al borrar `db-0`, el StatefulSet crea otro pod con el mismo nombre y un UID distinto.
- El PVC conserva su UID y siguen existiendo el pedido y el stock descontado.

El resultado se guarda en `output/kubernetes/smoke.json`, sin contraseñas. La prueba abre
su propio port-forward temporal y lo cierra al terminar. Se ejecutó correctamente el
29/11/2026. También repetimos el despliegue y la migración informó `Ya aplicada: 002-orders.sql`.
Volvimos a consultar el mismo pedido y el stock, esta vez desde otro pod a través del
Service de web. La [evidencia de esa ejecución](evidence/kubernetes-local-2026-11-29.json)
queda en el repositorio; no contiene Secrets ni kubeconfig.

La recuperación de PostgreSQL puede interrumpir las consultas mientras arranca. Tener
una sola réplica de la base no significa alta disponibilidad. Tampoco probamos pérdida
del nodo ni restauración desde backups en este hito.

## Configuración y cuidados del entorno local

Las APIs y la web usan usuarios sin root, filesystem de solo lectura y directorios
temporales montados. PostgreSQL también se ejecuta sin root, con UID 70 y su volumen
de datos. Los contenedores descartan capacidades y no montan el token de la API de
Kubernetes. Cada componente tiene solicitudes y límites de recursos.

`startupProbe` da tiempo al arranque. `readinessProbe` evita enviar tráfico a APIs que no
pueden consultar sus tablas. `livenessProbe` comprueba el proceso sin depender de la DB,
para no reiniciar las APIs solo porque PostgreSQL está recuperándose.

Las contraseñas se guardan en `output/kubernetes/secrets.local.json`, excluido de Git,
y se envían como Secrets. Base64 es codificación, no cifrado. El kubeconfig también
contiene credenciales; no se comparte ni se sube al repositorio. No borrar esos archivos
mientras se necesite volver a administrar esta instalación.

El PVC sobrevive al reemplazo de pods. Sus datos están dentro del nodo de kind: borrar
el clúster o restablecer Docker Desktop puede perderlos. No es una solución de backups.
Si se quiere eliminar toda esta instalación local, el comando es:

```powershell
.\output\tools\kind.exe delete cluster --name tienda-cloud
```

Esto elimina el clúster y sus datos de Kubernetes. El volumen de Compose es independiente.

## Qué comprueba la pipeline

La etapa de validación genera los manifiestos con Kustomize, comprueba que las cinco
referencias de imagen correspondan a la release y valida los 14 recursos con Kubeconform
para Kubernetes 1.36.4. La herramienta y los esquemas están fijados por digest y commit.
No se incluyen objetos Secret en los manifiestos que se versionan.

La CI hace esta validación sin conectarse a un clúster. La prueba de pedido y recuperación
se ejecutó en el kind local; todavía no se ejecuta automáticamente desde GitHub.

Para repetir la validación de manifiestos con Git Bash:

```powershell
& 'C:\Program Files\Git\bin\bash.exe' scripts/check-kubernetes.sh
```

## Relación con el entorno de AWS

El entorno local conserva dos réplicas por aplicación y un solo nodo kind. AWS usa dos
EC2 creadas por Terraform, Argo CD para los recursos de aplicación y Prometheus con
Grafana para las métricas. Los dos entornos mantienen las referencias de imagen por
digest y sus propias bases de datos. La [guía de demostración](DEMOSTRACION.md) reúne
los pasos de AWS. Un único nodo local no protege frente a la pérdida del host.

## Referencias

- [kind: instalación y creación de clústeres](https://kind.sigs.k8s.io/docs/user/quick-start/).
- [Kubernetes: StatefulSets](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/).
- [Kubernetes: contexto de seguridad](https://kubernetes.io/docs/tasks/configure-pod-container/security-context/).
- [Kubeconform](https://github.com/yannh/kubeconform).
