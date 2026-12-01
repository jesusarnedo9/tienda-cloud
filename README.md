# Tienda Cloud

[![CI](https://github.com/jesusarnedo9/tienda-cloud/actions/workflows/ci.yml/badge.svg)](https://github.com/jesusarnedo9/tienda-cloud/actions/workflows/ci.yml)

Tienda de accesorios de tecnología construida para practicar el recorrido completo de
una entrega: desarrollar, probar, publicar imágenes y ejecutar la aplicación en AWS.
Incluye catálogo, carrito y pedidos ficticios con control de stock e idempotencia.

El proyecto usa Docker, GitHub Actions y GHCR; Terraform prepara la red y dos EC2 con
Kubernetes K3s. Argo CD aplica los manifiestos desde Git mediante una sincronización
manual que exige CI aprobada. Prometheus y Grafana permiten consultar métricas reales
de los nodos, contenedores y réplicas.

La instalación y el monitoreo se comprobaron en AWS Academy. También probamos un
pedido por HTTP y su reintento, el reemplazo de un pod web y un cambio de réplicas
desde Git y su reversión a la configuración anterior. La
[guía de demostración](docs/DEMOSTRACION.md) reúne los pasos y las evidencias. El entorno del laboratorio es temporal: las IP de las capturas no son una
demo permanente.

## Qué funciona

- Catálogo desde PostgreSQL, con búsqueda, ordenamiento y detalle de productos.
- Carrito con cantidades y almacenamiento en el navegador para recuperarlo al recargar.
- Creación de pedidos con precios calculados por el servidor y descuento de stock.
- Consulta del último pedido, con el precio y el nombre guardados al crearlo.
- Reintentos de una misma solicitud sin crear otro pedido ni descontar stock otra vez.
- Migraciones para ampliar la base existente sin borrar el volumen.

La base comienza con cinco productos ficticios y las ilustraciones SVG son locales.
El catálogo muestra hasta 100 productos, el máximo de una página de la API.
No se realizan pagos ni envíos y no se solicitan datos personales.

## Arquitectura local

```mermaid
flowchart LR
    navegador["Navegador"] -->|"localhost:8080"| web["Web + Nginx"]
    web -->|"/api/products"| catalog["FastAPI: catalog"]
    web -->|"/api/orders"| orders["FastAPI: orders"]
    catalog -->|"Lectura de productos"| db[("PostgreSQL")]
    orders -->|"Pedidos y stock"| db
    db --- datos["Volumen catalog_data"]
    migraciones["Job migrate"] -->|"Versiona el esquema"| db
```

Hay cuatro servicios que quedan funcionando: `web`, `catalog`, `orders` y `db`.
El contenedor `migrate` termina con código 0 cuando aplica o verifica las migraciones.
Ese estado finalizado es normal; no es un servicio que deba quedar activo.

Las APIs están separadas por responsabilidad, pero comparten PostgreSQL y la tabla
de productos. Elegimos esa solución para guardar el pedido y descontar el stock dentro
de una única transacción. Esto también implica que comparten parte del esquema;
no son servicios con bases de datos completamente independientes.

- `catalog_app` puede leer productos.
- `orders_app` puede leer productos, actualizar solamente la columna `stock` e insertar
  y consultar pedidos y sus líneas. No puede cambiar precios ni borrar pedidos.
- La cuenta administradora se usa para inicializar y migrar el esquema.

## Arquitectura en AWS

Terraform crea una VPC, una subred pública y dos EC2: un servidor K3s y un worker.
La entrada a la tienda usa HTTPS por el servidor, restringido a la IPv4 del operador.
HTTP se conserva para redirigir al acceso cifrado.
Argo y Grafana se abren mediante túneles SSH hacia servicios internos.

```mermaid
flowchart LR
    navegador["Navegador del operador"] -->|"HTTPS 443 desde su IP /32"| entrada["Traefik Ingress"]
    subgraph cluster["K3s en dos EC2"]
        entrada --> web["Web Nginx"]
        web --> catalog["API catalog FastAPI"]
        web --> orders["API orders FastAPI"]
        catalog --> db[("PostgreSQL y PVC")]
        orders --> db
        argo["Argo CD"] -->|"Aplica configuración"| web
        argo --> catalog
        argo --> orders
        grafana["Grafana"] -->|"Consulta"| prometheus["Prometheus"]
        prometheus -->|"Recopila métricas"| metricas["Exportadores y kubelet"]
    end
    git["Manifiestos versionados en Git"] -->|"Sync manual con CI aprobada"| argo
    ghcr["GHCR imágenes por digest"] -.->|"Descarga de las imágenes elegidas"| web
    ghcr -.-> catalog
    ghcr -.-> orders
```

Las dos APIs tienen dos réplicas. El overlay GitOps define las réplicas de la web;
la demostración cambia ese valor sin construir otra imagen. PostgreSQL y el control
plane tienen una sola instancia. Tener réplicas de las aplicaciones no convierte a toda
la plataforma en una instalación de alta disponibilidad.

## Ejecutar en Kubernetes local

La misma tienda también funciona en kind, con las imágenes publicadas por digest.
Hay dos réplicas de cada API y de la web, más PostgreSQL con un PVC y un Job de migración.

```powershell
.\scripts\kubernetes-local.ps1 -Action Up
.\scripts\kubernetes-local.ps1 -Action Open
```

El segundo comando mantiene el acceso a [localhost:8082](http://localhost:8082).
El entorno de Compose usa otra base y puede seguir funcionando en 8080.

Probamos un pedido real y su reintento, el reemplazo de un pod de pedidos y la conservación
del pedido y el stock al recrear PostgreSQL. El mismo PVC siguió conectado. La guía está
en [Kubernetes local](docs/KUBERNETES_LOCAL.md), con los conceptos, comandos y límites de
esta instalación de un nodo.

## Arrancar desde PowerShell

Se necesitan Git, Docker y Compose. Las herramientas de la aplicación corren dentro
de contenedores. Desde la raíz del repositorio, copiar la plantilla solo la primera vez:

```powershell
Copy-Item .env.example .env
```

La plantilla contiene contraseñas ficticias de desarrollo. Si ya tenías un `.env`
del hito anterior, agregá `ORDERS_DB_PASSWORD` tomando el ejemplo de `.env.example`.
Los puertos tienen valores predeterminados: web 8080, catálogo 8000 y pedidos 8001.

```powershell
docker compose up --build -d --wait
docker compose ps
```

- [Tienda](http://localhost:8080).
- [Documentación del catálogo](http://localhost:8000/docs).
- [Documentación de pedidos](http://localhost:8001/docs).

Los puertos se publican solamente en `127.0.0.1`. PostgreSQL no publica un puerto del
host. `.env` está excluido de Git y del build. Es un entorno local con datos ficticios,
sin autenticación de usuarios. La consulta por UUID identifica un pedido; no reemplaza
un control de acceso para un despliegue público.

En Linux/WSL, el comando de copia es `cp .env.example .env`. En PowerShell se usan
rutas de Windows; `/mnt/c/...` corresponde a WSL.

## Probar la tienda

1. Agregar un producto al carrito y cambiar su cantidad.
2. Recargar la página: el carrito debe conservarse en ese navegador.
3. Crear un pedido de prueba. El total se verifica con los precios de PostgreSQL.
4. Ver la confirmación y volver al catálogo: las unidades del pedido se descuentan.
5. Abrir el carrito y consultar el último pedido, también después de recargar.

El carrito guarda IDs y cantidades en `localStorage`. Los precios se vuelven a obtener
del catálogo. Los pedidos y sus líneas se guardan en PostgreSQL, con una copia del
nombre y el precio que tenían al crearlos.

## Cómo se registra un pedido

El navegador envía IDs de productos y cantidades. La API de pedidos valida el contenido,
consulta los precios reales y comprueba el stock. No acepta un total ni precios enviados
por el cliente.

La transacción bloquea las filas de los productos mientras registra el pedido y descuenta
sus unidades. Dos pedidos simultáneos deben esperar su turno para modificar el mismo
stock. Si falta algún producto o alguna cantidad supera el stock, el pedido completo
se rechaza y no se descuenta ninguna de sus unidades.

Cada intento de compra usa un encabezado `Idempotency-Key` con un UUID. Si se repite
la misma clave y el mismo carrito, la API devuelve el pedido existente. Una misma clave
con un carrito diferente devuelve 409. La clave se conserva junto al carrito antes de
hacer la solicitud; si la respuesta se pierde, se reintenta sin generar otra clave.
Mientras ese resultado está pendiente, la interfaz mantiene ese carrito sin cambios.

Esta protección corresponde a la misma solicitud y funciona mientras su registro exista
en la base. Dos claves diferentes representan pedidos diferentes. Crear un pedido de
prueba no procesa un pago ni implementa cancelaciones o devoluciones.

## Migraciones

`db/init/01-catalog.sh` sigue inicializando los productos solo cuando el volumen está
vacío. El job `migrate` aplica los archivos versionados de `db/migrations` antes de
iniciar la API de pedidos. La migración `002-orders.sql` agrega las tablas y su cuenta.

`schema_migrations` registra la versión, la fecha y el SHA256 del archivo aplicado.
Una segunda ejecución verifica la versión y no vuelve a crear las tablas. Si cambia
un archivo ya aplicado, el job falla: los cambios nuevos se agregan en otra migración.
También se usa un bloqueo para evitar dos ejecuciones simultáneas de las migraciones.

Cambiar una contraseña en `.env` no cambia por sí solo la contraseña de una cuenta
que ya existe en PostgreSQL.

## Consultar las APIs

```powershell
curl.exe http://localhost:8000/health/live
curl.exe http://localhost:8000/health/ready
curl.exe http://localhost:8001/health/ready
curl.exe http://localhost:8080/api/products
```

| Ruta | Resultado |
| --- | --- |
| `GET /api/products?limit=2&offset=0` | Productos activos con paginación validada. |
| `GET /api/products/{id}` | Un producto o 404. |
| `POST /api/orders` | Crea un pedido: 201, o 200 al recuperar la misma solicitud. |
| `GET /api/orders/{uuid}` | El pedido con sus líneas, total y fecha, o 404. |

Un carrito inválido devuelve 422; un conflicto de stock o de clave devuelve 409.
Un problema de conexión con PostgreSQL devuelve 503. Cada API tiene `/health/live`
para comprobar que está viva y `/health/ready` para comprobar que puede consultar la DB.
La web tiene `/health`, que comprueba Nginx, sin consultar las APIs.

Los precios y totales son decimales en PostgreSQL y se devuelven como texto en JSON.
La web suma centavos enteros para mostrar el total estimado; el total registrado lo
calcula la API con los precios de la base.

## Pruebas

```powershell
# Catalogo: consultas y permisos de lectura.
docker compose --profile test run --build --rm tests

# Pedidos: datos, transacciones, permisos e intentos simultaneos.
docker compose --profile test run --build --rm orders-tests

# Controles de la interfaz y recuperacion de solicitudes.
docker compose --profile test run --build --rm web-tests

# Recorrido completo por HTTP, con una instalacion descartable.
.\scripts\test-e2e.ps1
```

Las 14 pruebas del catálogo solo leen datos. Las 25 de pedidos usan `test-db`, una
base separada con almacenamiento temporal; el código de pruebas rechaza otro host.
Incluyen doce solicitudes simultáneas sobre tres unidades y doce reintentos con una
misma clave. Sus cambios no afectan el stock de la tienda.

Las pruebas de la interfaz usan JSDOM. Consultan productos reales, pero simulan las
escrituras de pedidos y los errores de conexión o HTTP. Comprueban búsqueda, detalle,
carrito, persistencia, cantidades, reintentos y que los nombres se inserten como texto.
JSDOM no dibuja la página ni verifica el comportamiento nativo de los diálogos o del
teclado; el diseño se revisa abriendo la web en un navegador.

El script de la prueba completa crea otro proyecto Compose con nombre propio, sin
puertos publicados. Allí ejecuta el carrito contra Nginx, las APIs y PostgreSQL reales;
comprueba que el pedido exista y que repetir su clave no vuelva a descontar stock.
Al terminar retira solamente los contenedores, la red y el volumen de esa prueba.
Necesita el mismo `.env` local, Docker y una versión de Compose compatible con `!reset`.

## Integración continua e imágenes

El workflow `.github/workflows/ci.yml` responde al push a `main`, a los pull requests
y a una ejecución manual. Tiene este recorrido:

```mermaid
flowchart LR
    validar["Dockerfiles, scripts y workflow"] --> pruebas["Construir y probar"]
    pruebas --> seguridad["Trivy + SBOM"]
    seguridad --> publicar["Publicar en GHCR desde main"]
    publicar --> release["release.json con digests"]
```

1. **Validar:** sintaxis, Hadolint, ShellCheck, Actionlint, pruebas de integridad y
   manifiestos Kubernetes con Kubeconform y referencias fijadas a la release, más validación de Terraform con mocks y del arranque de K3s sin acceso a AWS.
2. **Pruebas:** construye la aplicación, ejecuta sus pruebas y exporta las cuatro imágenes
   de ejecución que se usaron: catálogo, pedidos, web y PostgreSQL.
3. **Seguridad:** verifica los archivos recibidos, escanea esas imágenes con Trivy y genera
   los inventarios SBOM. Los CRITICAL bloquean salvo un falso positivo revisado y acotado.
4. **Publicar:** solo desde `main`, carga los mismos archivos verificados y publica las tres
   imágenes de aplicación en GHCR. PostgreSQL conserva su referencia oficial por digest.

No se reconstruyen las imágenes al publicarlas. Cada ejecución usa etiquetas locales
propias, para evitar que otro build cambie la referencia que se está probando.
Las actions están fijadas por SHA y las imágenes de los linters y de Trivy por digest.
Los jobs de validación, pruebas y seguridad tienen permisos de lectura del repositorio;
solo el job de publicación obtiene `packages: write` y usa el `GITHUB_TOKEN` automático.

Las imágenes publicadas se llaman `ghcr.io/jesusarnedo9/tienda-cloud-catalog`,
`ghcr.io/jesusarnedo9/tienda-cloud-orders` y `ghcr.io/jesusarnedo9/tienda-cloud-web`.
Su tag combina commit, ejecución e intento; no se publica un tag `latest`.
El archivo `release.json` registra las referencias por digest para el despliegue posterior.
Una ejecución aprobada todavía no significa que haya un entorno de AWS desplegado.

### Reportes y política de seguridad

- Las pruebas de aplicación producen reportes JUnit XML, logs y un resumen.
- Trivy produce un JSON completo por imagen, un inventario CycloneDX y una decisión de seguridad.
- Se bloquea cualquier CRITICAL sin una revisión vigente que demuestre que no aplica, incluso sin corrección disponible.
- Los falsos positivos revisados conservan su alerta original y se muestran separados de los bloqueantes.
- HIGH, MEDIUM, LOW y UNKNOWN se informan. No se presentan como cero vulnerabilidades.
- Si falta un reporte, falla el escáner o cambia un archivo, el proceso falla.

El escaneo actual busca vulnerabilidades de paquetes; no reemplaza pruebas de seguridad
de la aplicación ni implementa autenticación. El criterio y sus límites están detallados
en [Imágenes y seguridad](docs/IMAGENES_Y_SEGURIDAD.md).

Los archivos de imágenes se conservan como artifact durante un día, los reportes durante
siete y el manifiesto de publicación durante treinta. Las imágenes de GHCR son recursos
de GitHub y no dependen de la duración de una sesión de AWS.

### Primera publicación en GHCR

No hace falta crear un token personal ni guardar contraseñas del registry en Secrets.
GitHub crea el token temporal del job con el permiso indicado en el workflow.
La primera publicación crea paquetes privados por defecto, aunque el repositorio sea
público. Después de esa primera ejecución, cambiar la visibilidad de los tres paquetes
a **Public** desde su configuración permite descargarlos sin credenciales.

### Repetir el flujo localmente

Linux/WSL:

```bash
bash scripts/ci.sh check
EXPORT_RUNTIME_IMAGES=1 bash scripts/ci.sh test
bash scripts/scan-images.sh
bash scripts/publish-images.sh dry-run
```

PowerShell, con Git instalado en su ruta habitual:

```powershell
& 'C:\Program Files\Git\bin\bash.exe' scripts/ci.sh check
$env:EXPORT_RUNTIME_IMAGES = '1'
& 'C:\Program Files\Git\bin\bash.exe' scripts/ci.sh test
& 'C:\Program Files\Git\bin\bash.exe' scripts/scan-images.sh
& 'C:\Program Files\Git\bin\bash.exe' scripts/publish-images.sh dry-run
Remove-Item Env:EXPORT_RUNTIME_IMAGES
```

`dry-run` carga y verifica las imágenes exportadas y muestra sus destinos, sin enviarlas
al registry. La publicación real solo se permite desde el workflow de `main`.
Los scripts usan datos ficticios propios y no leen el `.env` de desarrollo para las pruebas.
El proyecto Compose de CI exige un nombre nuevo con prefijo `tienda-cloud-ci-`; su limpieza
incluye el perfil de pruebas y comprueba que no queden contenedores, redes o volúmenes suyos.
Las imágenes construidas pueden quedar en la caché local de Docker.

Los reportes quedan en `output/ci`, las imágenes en `output/images`, el escaneo en
`output/security` y el manifiesto final en `output/release`. Todo `output/` está excluido de Git.
La caché local de Trivy se guarda en el volumen `tienda-cloud-trivy-cache` y contiene
la base pública de vulnerabilidades, sin datos de la tienda. Los archivos a escanear se copian
a un volumen temporal de Docker y se verifica otra vez su SHA256. Ese volumen se retira al terminar;
esto evita lecturas muy lentas de archivos comprimidos desde Windows.

## Infraestructura del laboratorio

`infra/aws-lab` define la red y los nodos EC2. El primer `apply` en AWS Academy creó
16 recursos: la base incluye un servidor y un worker. También hay ocho planes
simulados para comprobar la configuración sin credenciales ni recursos reales.

La [guía de Terraform y K3s](infra/aws-lab/README.md) explica la preparación de la sesión,
el plan y la instalación posterior de Kubernetes con `scripts/aws_k3s.py`. Ese ayudante
comprueba la identidad SSH contra el registro de AWS y une los nodos por la red privada.
El servidor y el worker quedaron `Ready` con K3s `v1.36.6+k3s1` en la primera sesión.
Las evidencias registran [la creación de infraestructura](docs/evidence/aws-foundation-2026-11-29.json)
y [los dos nodos listos](docs/evidence/aws-k3s-2026-11-29.json), según las salidas del operador.

`scripts/aws_deploy.py` prepara la DB, ejecuta las migraciones y despliega las mismas
imágenes verificadas, con dos réplicas por aplicación. Comprueba un pedido por HTTP y
su idempotencia dentro del clúster. El operador confirmó el despliegue exitoso, el PVC
`Bound` y la migración `Complete`; quedó registrado en la [evidencia de AWS](docs/evidence/aws-deploy-2026-11-29.json).
El conjunto de ayudantes tiene 141 pruebas locales, además de ocho planes simulados.
El [resumen recuperado de esa sesión](docs/evidence/aws-deploy-details-2026-11-29.json)
registra un pedido HTTP 201, su reintento con el mismo ID y el stock de 35 a 34.
El acceso web se habilitó con `scripts/aws_web.py`, solo para una IP /32. La web, su
salud y el catálogo respondieron desde la computadora del operador; la [evidencia del
acceso externo](docs/evidence/aws-web-2026-11-29.json) incluye su captura del navegador. El ayudante de despliegue se
probó contra un namespace temporal del clúster local: conservó credenciales, PVC,
pedido y stock al ejecutarlo otra vez. [Registro de esa prueba local](docs/evidence/aws-deploy-local-check-2026-11-29.json).

Para repetir la sesión desde la terminal Linux del laboratorio, `scripts/aws_session.py`
reúne el plan, Terraform, K3s, el despliegue, el chequeo funcional y el acceso web /32.
Antes hay que actualizar las credenciales temporales y crear `~/sesion-actual.pem`
con la clave vigente. Reemplazar `IP_PUBLICA_PC` por la IP pública de nuestra computadora:

```bash
python3 scripts/aws_session.py --web-ip IP_PUBLICA_PC --apply
```

Sin `--apply` solo prepara y comprueba el plan. El ayudante compara la PEM con AWS
antes de crear recursos y se detiene si encuentra una VPC propia sin su estado o si el
plan intenta eliminar o reemplazar máquinas o red existentes. Al terminar, incluso si
falla un paso posterior al apply, intenta exportar el estado privado para descargarlo.
El operador completó el recorrido unificado en la sesión del 30 de noviembre, después
de retomar un intento detenido durante el arranque. Desde su computadora comprobamos
HTTP 200, salud `ok` y cinco productos. La [evidencia de la segunda sesión](docs/evidence/aws-session-2026-11-30.json)
separa esos resultados de los controles requeridos por el script. Los detalles están
en la [guía del laboratorio](infra/aws-lab/README.md).

## GitOps

Argo CD administra las APIs, la web y su configuracion a partir de Git. El primer
alcance conserva la DB y las migraciones con su preparacion actual. La sincronizacion
es manual y el ayudante comprueba la pipeline del commit actual de `main` antes de
solicitarla. Las imagenes siguen fijadas por digest; publicar otra imagen en GHCR
requiere elegir su referencia en un PR para que cambie el despliegue.

La instalacion de Argo CD `v3.6.3` paso una prueba real en kind, incluyendo login,
permisos efectivos y conservacion de claves al repetirla. El 30 de noviembre se completo
el primer sync manual en AWS desde el commit con CI aprobada: `Synced`, `Healthy` y
`Succeeded`. La web y el catalogo siguieron respondiendo desde la computadora del
operador. La [evidencia de AWS](docs/evidence/argocd-aws-2026-11-30.json) y la
[guia de GitOps](docs/GITOPS.md) detallan el alcance y como interpretar el estado.

El panel de AWS tambien se abrio por un tunel SSH y mostro el mismo commit sincronizado.

![Primer sync manual de Argo CD en AWS](docs/evidence/argocd-aws-status-2026-11-30.png)

## HTTPS de laboratorio

El acceso por la IP de EC2 incorpora un certificado autofirmado, con esa IP en el SAN.
El ayudante lo genera dentro del servidor, prepara Traefik y comprueba las rutas HTTPS
con validación del certificado y de la IP. HTTP redirige a HTTPS. Terraform restringe
ambos puertos a la IP /32 del operador. No se necesita comprar un dominio.

La clave privada permanece en EC2 y en un Secret de Kubernetes; fuera del servidor
solo se exporta el certificado público. No se guarda en Git ni en el estado de Terraform.
El navegador muestra una advertencia hasta que confíe en ese certificado. Para las
comprobaciones se usa el certificado exportado, sin desactivar la validación TLS.

La [prueba local](docs/evidence/tls-local-2026-12-01.json) utilizó Traefik 3.7.15 y la
tienda real de Compose: tres rutas HTTPS respondieron 200 y HTTP devolvió la redirección.
También pasaron las pruebas que rechazan una IP o un certificado incorrectos. La
integración de este cambio con K3s y EC2 se comprueba en la siguiente sesión; esas
pruebas locales no se presentan como evidencia de HTTPS en AWS.

La [guía de HTTPS](docs/HTTPS.md) explica el funcionamiento y el procedimiento.
El arranque con `aws_session.py --apply` ya incluye la preparación y la comprobación
interna de TLS antes de habilitar el acceso público.

## Observabilidad

Prometheus y Grafana se instalan con Helm y versiones verificadas. El dashboard muestra
CPU y memoria de los dos nodos y de los contenedores, junto con las réplicas disponibles
de la web. Los paneles quedan internos y su acceso se realiza mediante SSH.

La [comprobación de AWS](docs/evidence/aws-session3-2026-11-30.json) registra dos nodos,
Grafana y su datasource correctos, un pedido real HTTP 201 y un reintento que recuperó
el mismo pedido. El cambio a cuatro réplicas se confirmó tanto en Argo como en
[Prometheus](docs/evidence/gitops-four-replicas-2026-11-30.json). Otro PR restauró las
tres réplicas y completó [la reversión de configuración](docs/evidence/gitops-return-three-2026-11-30.json)
con Argo `Synced` y `Healthy` y la tienda respondiendo HTTP 200.

![Grafana en AWS: dos nodos y vuelta de cuatro a tres réplicas](docs/evidence/grafana-aws-final-2026-11-30.png)

También [reemplazamos un pod web](docs/evidence/web-recovery-aws-2026-11-30.json):
volvieron a quedar tres réplicas listas en 3,65 segundos observados. Las 20 consultas
HTTP de esa prueba respondieron 200 y la DB conservó el mismo pod y PVC.

La [guía de observabilidad](docs/OBSERVABILIDAD.md) explica la instalación y el acceso.
Las métricas son de infraestructura; el dashboard todavía no mide pedidos ni latencia
de negocio. El almacenamiento de Prometheus es temporal, con retención de seis horas.

## Archivos principales

| Archivo | Función |
| --- | --- |
| `docs/DEMOSTRACION.md` | Preparación de una sesión, recorrido de demostración y cierre del entorno. |
| `.github/workflows/ci.yml` | Eventos, jobs y artifacts de GitHub Actions. |
| `scripts/ci.sh` | Validaciones, pruebas aisladas y exportación de imágenes verificadas. |
| `scripts/export-images.sh` | Exporta las imágenes usadas por los contenedores de CI. |
| `scripts/scan-images.sh` | Escanea archivos de imágenes y genera los inventarios. |
| `scripts/publish-images.sh` | Carga los archivos verificados, publica y registra digests. |
| `scripts/images.cjs` | Integridad, política de seguridad y manifiesto de publicación. |
| `security/reviews.json` | Revisiones de alertas limitadas a una imagen y componente exactos, con vencimiento. |
| `security/evidence/` | Evidencia que respalda esas revisiones. |
| `scripts/kubernetes-local.ps1` | Prepara el clúster local, las credenciales y el despliegue por etapas. |
| `scripts/test-kubernetes.ps1` | Pedido real, reemplazo de pods y persistencia. |
| `scripts/check-kubernetes.sh` | Valida manifiestos y referencias desde CI, sin acceso a un clúster. |
| `deploy/kubernetes/` | Recursos base, configuración de kind y digests del entorno local. |
| `deploy/releases/450f9e5.json` | Release publicada que usa el primer despliegue local. |
| `infra/aws-lab/` | Red, instancias y pruebas simuladas de Terraform. |
| `scripts/aws-lab-session.sh` | Carga credenciales temporales en la terminal, sin escribirlas en archivos. |
| `scripts/aws-lab-plan.sh` | Comprueba la sesión y genera un plan para revisar. |
| `scripts/aws_session.py` | Reúne los pasos de una sesión, verifica la PEM y exporta el respaldo privado. |
| `scripts/aws_k3s.py` | Instala K3s en el inventario aplicado y comprueba la identidad de los nodos. |
| `scripts/remote/aws_k3s_node.py` | Configura cada nodo, valida descargas y conserva los tokens fuera de Terraform. |
| `scripts/aws_deploy.py` | Despliega y consulta la tienda usando el inventario y SSH verificados. |
| `scripts/remote/aws_deploy_node.py` | Conserva credenciales, ordena el despliegue y comprueba el pedido dentro del clúster. |
| `scripts/aws_web.py` | Prepara HTTPS y la redirección HTTP por /32 y rechaza planes que modifiquen otros recursos. |
| `scripts/aws_argocd.py` | Instala, consulta y solicita un sync manual con CI aprobada; guarda el acceso en privado. |
| `scripts/aws_tls.py` | Prepara HTTPS, consulta su estado y exporta solo el certificado público. |
| `deploy/tls/` | Configuración pública de Traefik y su almacén TLS predeterminado. |
| `scripts/aws_monitoring.py` | Instala el monitoreo y comprueba metricas, datasource y dashboard. |
| `deploy/monitoring/` | Valores del chart y dashboard versionados, sin contrasenas. |
| `deploy/gitops/` | Application, AppProject, permisos por namespace y esquemas de validacion. |
| `deploy/kubernetes/gitops/` | Nueve recursos de aplicacion adoptados por Argo CD. |
| `scripts/check-bootstrap.sh` | Prueba los ayudantes de AWS sin acceso a Internet ni credenciales. |
| `scripts/check-terraform.sh` | Valida Terraform con mocks, sin acceso a AWS. |
| `compose.yaml` | Servicios, dependencias, volumen, puertos y perfil de pruebas. |
| `.env.example` | Plantilla local de contraseñas y puertos. |
| `db/init/01-catalog.sh` | Inicialización de productos y cuenta de lectura. |
| `db/migrations/migrate.sh` | Control de versiones y ejecución de migraciones. |
| `db/migrations/002-orders.sql` | Tablas, permisos y cuenta de pedidos. |
| `services/catalog/app/` | Consultas y validaciones del catálogo. |
| `services/orders/app/` | Validación, transacción y consulta de pedidos. |
| `web/nginx/default.conf` | Web estática y proxy hacia las dos APIs. |
| `web/src/app.js` | Catálogo, búsqueda, ordenamiento y detalle. |
| `web/src/cart.js` | Carrito, almacenamiento y confirmación de pedidos. |
| `web/tests/` | Pruebas de controles y del recorrido por HTTP. |
| `scripts/test-e2e.ps1` | Construye, prueba y retira una tienda aislada. |
| `compose.e2e.yaml` | Cambios de configuración para esa prueba aislada. |

Cada API tiene su Dockerfile con versiones fijadas de dependencias, usuario sin root
y una etapa de pruebas. La web usa Nginx sin root; Node se utiliza solo en su etapa
independiente de pruebas.

## Detener y volver a iniciar

```powershell
docker compose down
docker compose up -d --wait
```

El volumen mantiene productos, stock y pedidos al recrear contenedores. La migración
vuelve a verificar sus versiones sin reiniciar los datos. Para incorporar cambios de
código, usar `docker compose up --build -d --wait`.

## Alcance de esta versión

Es una demostración con datos ficticios, sin pagos ni datos personales. La tienda no
implementa autenticación y su acceso se limita a una IPv4 /32. HTTPS usa un certificado
autofirmado para el laboratorio. Los paneles viajan
por túneles SSH; eso no implica TLS de extremo a extremo en la aplicación.

Las imágenes se publican desde CI y se eligen por digest en los manifiestos. La publicación
no cambia por sí sola el clúster: hace falta actualizar las referencias en Git y solicitar
la sincronización. La demostración de reversión modifica configuración de réplicas;
no demuestra una reversión de datos ni de migraciones.

No se implementaron canary, HPA ni alertas de negocio. PostgreSQL usa almacenamiento
local del clúster: reemplazar su pod conservando el PVC no equivale a respaldar la base
ni a sobrevivir a la pérdida de la instancia. Los límites y pruebas de cada componente
están detallados en las guías enlazadas.
