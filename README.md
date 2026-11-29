# Tienda Cloud

Tienda de accesorios de tecnología desarrollada para aprender el recorrido completo:
aplicación, contenedores, pruebas y despliegue. Hoy funcionan el catálogo, el carrito
y la creación de pedidos de prueba en el entorno local.

Incluye un workflow de integración continua para GitHub Actions. El proyecto seguirá
con publicación de imágenes, Terraform, Kubernetes, GitOps, observabilidad y entregas
progresivas; esas partes todavía no están implementadas.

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

## Integración continua en GitHub

El workflow `.github/workflows/ci.yml` se ejecuta al hacer push a `main`, abrir o actualizar
un pull request y también desde la opción manual de GitHub Actions.

Tiene dos jobs:

1. **Dockerfiles y scripts:** revisa sintaxis de Bash y JavaScript, valida Compose y ejecuta
   Hadolint, ShellCheck y Actionlint. Las advertencias y los errores de los linters detienen
   el job; los avisos informativos de Hadolint se muestran sin bloquear.
2. **Aplicación y pedido completo:** construye las imágenes y levanta un proyecto Compose
   aislado. Ejecuta las pruebas del catálogo, pedidos, controles de la web y pedido por HTTP.
   Si falla un grupo, conserva su resultado y ejecuta los otros para reunir los reportes.

Si falla el primer job, el segundo no empieza. Al terminar las pruebas se guardan reportes
JUnit XML, un resumen y logs de los servicios como artifact, con retención de siete días.
El entorno de pruebas se retira al finalizar, también cuando falla alguna comprobación.
El código de salida del proceso determina si el job queda aprobado o fallido.

El runner es una máquina temporal de GitHub con Ubuntu y Docker. Las pruebas usan datos
ficticios propios, sin leer el `.env` de desarrollo ni necesitar credenciales de AWS,
GitHub personales o del registry. El token del workflow solo tiene permiso de lectura
del repositorio. Las actions están fijadas por SHA y las imágenes de los linters por digest.

Esta etapa comprueba y construye la aplicación. Todavía no publica las imágenes ni hace
un despliegue. Una ejecución aprobada de CI demuestra el resultado de esas comprobaciones;
no significa que haya un entorno de AWS funcionando.

Para repetir el flujo localmente en Linux/WSL:

```bash
bash scripts/ci.sh check
bash scripts/ci.sh test
```

Desde PowerShell, si Git está instalado en su ruta habitual:

```powershell
& 'C:\Program Files\Git\bin\bash.exe' scripts/ci.sh check
& 'C:\Program Files\Git\bin\bash.exe' scripts/ci.sh test
```

El script de pruebas exige un nombre nuevo con prefijo `tienda-cloud-ci-` y rechaza
recursos ya existentes con ese nombre. No modifica el proyecto local `tienda-cloud`.
Los reportes quedan en `output/ci/<nombre-del-proyecto>/`, una carpeta excluida de Git.

## Archivos principales

| Archivo | Función |
| --- | --- |
| `.github/workflows/ci.yml` | Eventos, jobs y artifacts de GitHub Actions. |
| `scripts/ci.sh` | Validaciones y pruebas reproducibles en un entorno aislado. |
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

## Siguientes hitos

- Incorporar análisis de seguridad y publicación de imágenes desde GitHub.
- Crear infraestructura reproducible y desplegar en Kubernetes.
- Agregar GitOps, métricas y una estrategia de despliegue progresivo.
- Incorporar control de acceso antes de permitir uso público con datos de usuarios.
