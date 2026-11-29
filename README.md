# Tienda Cloud

Proyecto personal para aprender desarrollo de una tienda y su plataforma DevOps.

El objetivo es llegar a una aplicación con catálogo, carrito y pedidos, infraestructura
con Terraform, despliegue en Kubernetes, GitOps, observabilidad y entregas progresivas.
Por ahora implementamos solamente el primer hito descrito abajo.

## Hito 1: catálogo local

La API FastAPI consulta productos reales de PostgreSQL: listado paginado y consulta
por ID. La base comienza con cinco productos ficticios. El catálogo usa una cuenta
`catalog_app` que tiene permiso de lectura, separada del administrador `postgres`.

```mermaid
flowchart LR
    usuario["Navegador o curl"] -->|"localhost:8000"| catalog["FastAPI: catalog"]
    catalog -->|"db:5432"| db[("PostgreSQL")]
    db --- datos["Volumen catalog_data"]
```

## Arrancar desde Linux / WSL

Se necesitan Git, Docker y el plugin de Compose. Python y PostgreSQL corren dentro
de contenedores. Desde la raíz del repositorio:

```bash
cp .env.example .env
docker compose up --build -d
docker compose ps
```

Los valores de `.env.example` son exclusivos para desarrollo local. El archivo
`.env` se queda en tu computadora; Git y Docker lo excluyen del repositorio y del build.
La API se publica solamente en `127.0.0.1:8000`; PostgreSQL no publica un puerto del host.
Todavía no es un despliegue en AWS ni un entorno para datos reales.

Abrir http://localhost:8000/docs para probar los endpoints desde Swagger UI.

```bash
curl http://localhost:8000/health/live
curl http://localhost:8000/health/ready
curl http://localhost:8000/products
curl http://localhost:8000/products/1
```

| Ruta | Qué comprueba o devuelve |
| --- | --- |
| `/health/live` | La API está viva. No consulta la base. |
| `/health/ready` | La API puede consultar la tabla de productos. Devuelve 503 si la DB falla. |
| `/products?limit=2&offset=0` | Productos activos, con paginación validada. |
| `/products/{id}` | Un producto o 404 si no existe. |

Los precios se representan como decimales y se devuelven como texto en JSON para
preservar su precisión. Los valores del catálogo son datos de ejemplo.

## Ejecutar las pruebas

```bash
docker compose --profile test run --build --rm tests
```

Las pruebas consultan PostgreSQL de verdad. Comprueban listado, paginación, respuesta
404, validación de parámetros y permisos de la cuenta de lectura. Un caso simula una
DB inaccesible para verificar que la API devuelve 503 y su liveness sigue respondiendo.
El perfil `test` evita ejecutar el contenedor de pruebas durante el arranque habitual.

## Entender los archivos

| Archivo | Función |
| --- | --- |
| `compose.yaml` | Conecta API y DB, prepara variables, volumen y comprobaciones de salud. |
| `.env.example` | Plantilla de las contraseñas de desarrollo local. |
| `db/init/01-catalog.sh` | Crea tabla, productos y cuenta de lectura en el primer arranque de la DB. |
| `services/catalog/app/main.py` | Define las rutas, respuestas y validaciones de FastAPI. |
| `services/catalog/app/db.py` | Abre y cierra las conexiones usando las variables de entorno. |
| `services/catalog/Dockerfile` | Construye la imagen de API y una etapa separada para las pruebas. |
| `requirements.in` / `requirements-dev.in` | Dependencias directas de ejecución y de pruebas. |
| `requirements.txt` / `requirements-dev.txt` | Versiones exactas resueltas para construir las imágenes. |

Compose espera a que PostgreSQL esté saludable antes de iniciar la API. Dentro de la
red, `db` identifica al servicio de PostgreSQL; `localhost` dentro de la API sería el
propio contenedor de la API.

## Detener y volver a iniciar

```bash
docker compose down
docker compose up -d
```

El volumen conserva los datos al recrear contenedores. Los scripts de inicialización
solo se ejecutan cuando el volumen está vacío. Cambiar una contraseña en `.env` no
modifica por si solo las credenciales de una base ya creada. Los cambios futuros
de esquema se gestionarán con migraciones.

## Siguientes hitos

- Incorporar la interfaz, el carrito y la creación de pedidos con sus pruebas.
- Automatizar pruebas, análisis y publicación desde GitHub.
- Crear infraestructura reproducible y desplegar en Kubernetes.
- Agregar GitOps, métricas y una estrategia de despliegue progresivo.

Estas capacidades son objetivos del proyecto; aún no están implementadas.
