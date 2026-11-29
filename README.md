# Tienda Cloud

Proyecto personal para desarrollar una tienda y aprender a desplegarla de forma reproducible.
El objetivo es incorporar carrito y pedidos, una pipeline, Terraform, Kubernetes,
GitOps, observabilidad y entregas progresivas. Por ahora funcionan el catálogo y su interfaz local.

## Qué funciona

- Catálogo FastAPI: listado paginado y consulta por ID desde PostgreSQL.
- Web con búsqueda por nombre, descripción o código, ordenamiento y detalle de productos.
- Estados de carga, catálogo vacío y errores con la posibilidad de volver a intentar.
- Tres contenedores conectados por Compose: `web`, `catalog` y `db`.
- Pruebas de la API y permisos de lectura para la cuenta que usa el catálogo.

La base comienza con cinco productos ficticios. Las ilustraciones son archivos SVG
locales, hechos para el proyecto. La interfaz consulta los datos de PostgreSQL a través
de la API; no tiene una lista de productos de respaldo escrita en JavaScript.
En este hito se muestran hasta 100 productos, que es el máximo de una página de la API.
Todavía no hay carrito ni operaciones de compra.

```mermaid
flowchart LR
    usuario["Navegador"] -->|"localhost:8080"| web["Web + Nginx"]
    web -->|"/api/ → catalog:8000/"| catalog["FastAPI: catalog"]
    catalog -->|"db:5432"| db[("PostgreSQL")]
    db --- datos["Volumen catalog_data"]
```

## Arrancar desde PowerShell

Se necesitan Git, Docker y Compose. Python, Nginx y PostgreSQL corren dentro de contenedores.
Desde la raíz del repositorio, copiar la plantilla solamente la primera vez:

```powershell
Copy-Item .env.example .env
```

Para construir y levantar la aplicación:

```powershell
docker compose up --build -d
docker compose ps
```

- [Tienda y catálogo](http://localhost:8080).
- [Documentación interactiva de la API](http://localhost:8000/docs).

Los valores de `.env.example` son exclusivos para desarrollo local. El archivo `.env`
se queda en la computadora: Git y Docker lo excluyen del repositorio y del build.
Los puertos de la web y de la API se publican solamente en `127.0.0.1`. PostgreSQL
no publica un puerto del host. Este entorno es para desarrollo con datos ficticios.

En Linux/WSL, el único comando distinto del inicio es `cp .env.example .env`.
En PowerShell usá rutas de Windows; las rutas `/mnt/c/...` corresponden a WSL.

## Cómo se conecta la web

El navegador pide `/api/products` al mismo origen desde el que cargó la página.
Nginx recibe esa solicitud y la pasa a `catalog:8000/products` por la red de Compose.
El navegador recibe la respuesta desde la web, sin necesitar el nombre interno `catalog`.
La consulta de un detalle vuelve a pedir ese producto a la API por su ID.

La web tiene su Dockerfile, basado en Nginx sin privilegios de root. Sirve HTML, CSS,
JavaScript e ilustraciones estáticas. La imagen que ejecuta la web no incluye Node;
Node se usa solamente en una etapa independiente para las pruebas.
La búsqueda y el ordenamiento se aplican en el navegador a los productos cargados.
Nginx vuelve a resolver el nombre de la API para poder encontrarla si se recrea su contenedor.

## Consultar la API desde PowerShell

```powershell
curl.exe http://localhost:8000/health/live
curl.exe http://localhost:8000/health/ready
curl.exe http://localhost:8080/api/products
curl.exe http://localhost:8080/api/products/1
```

| Ruta en FastAPI | Qué comprueba o devuelve |
| --- | --- |
| `/health/live` | La API está viva. No consulta la base. |
| `/health/ready` | La API puede consultar la tabla de productos. Devuelve 503 si la DB falla. |
| `/products?limit=2&offset=0` | Productos activos, con paginación validada. |
| `/products/{id}` | Un producto o 404 si no existe. |

La web tiene su propia comprobación `/health`. Confirma que Nginx responde;
no comprueba por sí sola que la API o la DB estén disponibles. La interfaz muestra
un error si no puede cargar los productos.

Los precios son decimales en PostgreSQL y salen como texto en JSON para preservar
su precisión. La web los muestra con formato de moneda argentina.

## Ejecutar las pruebas de la API

```powershell
docker compose --profile test run --build --rm tests
```

Las pruebas consultan PostgreSQL de verdad. Comprueban listado, paginación, respuesta
404, validación de parámetros y permisos de la cuenta de lectura. Un caso simula una
DB inaccesible para verificar que la API devuelve 503 y su liveness sigue respondiendo.
El perfil `test` evita ejecutar el contenedor de pruebas durante el arranque habitual.

Para comprobar la web, buscar un producto, ordenar por precio y abrir su detalle.
Una búsqueda que no coincide con ningún producto debe mostrar el estado vacío.

## Pruebas de los controles de la web

```powershell
docker compose --profile test run --build --rm web-tests
```

Las nueve pruebas cargan el HTML y el JavaScript que sirve Nginx y consultan la API
real. Usan JSDOM para comprobar datos, búsqueda, ordenamiento y detalle, sin abrir
un navegador. También simulan errores de conexión y HTTP para comprobar el reintento,
una respuesta vacía y un nombre con HTML para comprobar que se inserta como texto.

JSDOM no dibuja la página ni implementa todas las funciones nativas del navegador.
Estas pruebas no verifican el diseño en celulares, el foco de teclado o el comportamiento
nativo de los diálogos. La revisión visual se hace abriendo la tienda en un navegador.

## Entender los archivos

| Archivo | Función |
| --- | --- |
| `compose.yaml` | Conecta web, API y DB; configura variables, volumen y comprobaciones de salud. |
| `.env.example` | Plantilla de las contraseñas y los puertos de desarrollo local. |
| `web/Dockerfile` | Prepara Nginx para la interfaz y una etapa Node independiente para las pruebas. |
| `web/nginx/default.conf` | Sirve la web y pasa las solicitudes `/api/` a FastAPI. |
| `web/src/index.html` | Estructura del catálogo y del detalle. |
| `web/src/styles.css` | Diseño adaptable a escritorio y celular. |
| `web/src/app.js` | Consulta la API y controla búsqueda, ordenamiento, detalle y errores. |
| `db/init/01-catalog.sh` | Crea tabla, productos y cuenta de lectura en el primer arranque de la DB. |
| `services/catalog/app/main.py` | Define las rutas, respuestas y validaciones de FastAPI. |
| `services/catalog/app/db.py` | Abre y cierra conexiones con las variables de entorno. |
| `services/catalog/Dockerfile` | Construye la imagen de API y una etapa separada para las pruebas. |
| `requirements.in` / `requirements-dev.in` | Dependencias directas de ejecución y de pruebas. |
| `requirements.txt` / `requirements-dev.txt` | Versiones exactas de las dependencias. |

Compose espera a que PostgreSQL esté saludable antes de iniciar la API, y a que la
API esté saludable antes de iniciar la web. Dentro de la red, `db` identifica a
PostgreSQL y `catalog` a FastAPI. `localhost` dentro de un contenedor es ese mismo contenedor.

## Detener y volver a iniciar

```powershell
docker compose down
docker compose up -d
```

El volumen conserva los datos al recrear contenedores. Los scripts de inicialización
solo se ejecutan cuando el volumen está vacío. Cambiar una contraseña en `.env` no
modifica por sí solo las credenciales de una base ya creada. Los cambios futuros
de esquema se gestionarán con migraciones.

Si se modifica el código de la web o de la API, volver a construir su imagen con
`docker compose up --build -d`.

## Siguientes hitos

- Incorporar carrito y creación de pedidos, con sus pruebas.
- Automatizar pruebas, análisis y publicación desde GitHub.
- Crear infraestructura reproducible y desplegar en Kubernetes.
- Agregar GitOps, métricas y una estrategia de despliegue progresivo.

Estas capacidades son objetivos del proyecto; aún no están implementadas.
