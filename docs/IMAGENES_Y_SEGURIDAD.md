# Imágenes y seguridad

Este documento describe el circuito de imágenes de Tienda Cloud. El objetivo es conservar
la relación entre el código, lo que se probó, lo que se escaneó y lo que se publica.

## Construir una vez y conservar el resultado

La CI construye las tres imágenes de aplicación y usa PostgreSQL oficial. Después de
las pruebas exporta exactamente las imágenes referenciadas por sus contenedores. También
comprueba que el job de migración usó la misma imagen oficial que la base de datos.

Los archivos `.tar.gz` viajan entre jobs mediante un artifact. Cada uno tiene un SHA256
registrado en `images.json`, junto con el commit, origen, plataforma y configuración.
El job de seguridad verifica esos hashes antes de escanear. El de publicación vuelve
a verificarlos y comprueba las capas y la configuración al cargar las imágenes.

Una reconstrucción posterior podría incorporar otra versión de una imagen base, aunque
el código no cambiara. Por eso el job de publicación carga los archivos exportados y
no ejecuta otro build.

## Qué identifica cada dato

| Dato | Qué identifica | Uso |
| --- | --- | --- |
| Commit | La revisión del código fuente. | Trazabilidad y etiquetas OCI. |
| Tag con commit, ejecución e intento | Una publicación concreta de la pipeline. | Encontrar la versión en GHCR. |
| SHA256 del archivo exportado | Los bytes transferidos entre jobs. | Detectar archivos cambiados o incompletos. |
| Digest del registry | El contenido publicado de la imagen. | Fijar la referencia que usará el despliegue. |

Los tags se generan como `sha-<commit>-run-<ejecucion>-<intento>`. No dependemos de
`latest`, ni afirmamos que GHCR impida por sí mismo sobrescribir cualquier tag.
La referencia para desplegar queda registrada con `@sha256:...`.

`release.json` se genera cuando terminaron las tres publicaciones. Incluye las referencias
de catálogo, pedidos, web y PostgreSQL oficial. En este flujo el runner prueba Linux/amd64;
el despliegue posterior debe respetar la plataforma registrada.

## Compatibilidad de la comparación

Al inspeccionar una imagen sin `USER`, algunos motores Docker incluyen `User: ""`,
mientras que el archivo OCI y Trivy omiten el campo. Las dos formas representan el
mismo usuario por defecto. El comparador normaliza únicamente ese caso antes de
calcular la huella; sigue rechazando otro usuario, otras capas o cambios de configuración.

Detectamos esta diferencia en la primera ejecución del pull request en GitHub. El error
`El reporte de postgres pertenece a otra imagen` era de nuestro comparador, no una
diferencia real de las capas. Lo reprodujimos con los artifacts de esa ejecución y
agregamos pruebas para el campo vacío, el campo omitido y un cambio real de usuario.

## Política de vulnerabilidades

Trivy escanea paquetes del sistema y dependencias que reconoce dentro de cada imagen.
La versión del escáner está fijada por digest; su base de vulnerabilidades se actualiza
cuando corresponde al ejecutar el escaneo. El resultado depende de la información que
estaba disponible en ese momento.

La política bloquea los CRITICAL de las cuatro imágenes, tengan o no corrección disponible,
salvo una revisión vigente que demuestre que una alerta no aplica al componente exacto.
No usamos `--ignore-unfixed` ni una lista general de CVE ignoradas. Las demás severidades
permanecen visibles en los JSON y en el resumen; HIGH no bloquea automáticamente en esta etapa.
Es una decisión explícita del proyecto, no una certificación de que esos hallazgos
sean inocuos o de que una ejecución verde signifique ausencia de vulnerabilidades.

Trivy genera primero los reportes completos. Ese comando no decide por sí solo la
publicación: el control de `scripts/images.cjs` revisa todos los JSON y falla si encuentra
CRITICAL bloqueantes, si falta información o si no coincide la integridad del lote.
También verifica que las capas y la configuración incluidas en el reporte sean las de la imagen probada.
Un fallo de red o del escáner también falla el job; no se interpreta como un escaneo limpio.

El SBOM CycloneDX es el inventario de componentes que acompaña cada imagen. Ayuda a
identificar qué versiones se incluyeron. No equivale a una firma de confianza ni reemplaza
la revisión de los hallazgos o el análisis del código de la aplicación.

## Una alerta revisada de PostgreSQL

El primer escaneo detectó cinco CRITICAL en la web anterior y uno en `gosu`, incluido en
PostgreSQL oficial. Actualizamos la web a `nginx/nginx-unprivileged:1.30.8-alpine-slim`,
con digest fijado. El proyecto de Nginx indica que esa es su ubicación actual en Docker Hub;
la ubicación anterior `nginxinc` había quedado con una versión desactualizada.

El caso de `gosu` fue diferente: `CVE-2025-68121` afecta funciones de `crypto/tls`, pero
`gosu` se usa para cambiar de usuario y ejecutar PostgreSQL. Analizamos el binario real,
con SHA256 `b1892636c281590f34bc63c1118f058cd9de66c4ea463772e3909672d8b302ac`,
mediante `govulncheck v1.10.0` en modo binario y nivel de símbolos. La herramienta conoce
la alerta y registra la versión del módulo, pero no encuentra el paquete ni los símbolos
vulnerables en ese ejecutable. Su código de salida fue 0. Esto respalda la clasificación
`not_affected` para ese componente; no declara segura toda la imagen.

`security/evidence/gosu-CVE-2025-68121.json` guarda los datos de la imagen, el comando,
la configuración del analizador y el recorte de su reporte correspondiente a esa CVE.
La política `security/reviews.json` limita la revisión al digest oficial, contenido,
plataforma Linux/amd64, ruta, tipo de paquete, versión y CVE exactos. Vence el 29/12/2026.
Si cambia cualquiera de esos datos o vence la revisión, esa alerta vuelve a bloquear.

El JSON original de Trivy conserva el hallazgo. El resumen separa los CRITICAL detectados,
los revisados como no afectados y los que bloquean. Las demás alertas de la imagen no se
excluyen por esta revisión. Los tests comprueban esos límites y el vencimiento.

## Repetir el análisis del binario

La imagen y el analizador usados están identificados en la evidencia. Para repetir el
análisis, extraer `/usr/local/bin/gosu` de ese digest de PostgreSQL en una carpeta temporal,
verificar su SHA256 y montar esa carpeta como `/evidence` en el contenedor de Go indicado.
Dentro del contenedor se ejecutó:

```sh
go install golang.org/x/vuln/cmd/govulncheck@v1.10.0
govulncheck -mode=binary -format=json /evidence/gosu
```

La salida JSON es una secuencia de objetos. Para esta alerta hay que mirar tanto el aviso
OSV `GO-2026-4337` como sus registros `finding`: registrar solo el módulo vulnerable no
significa encontrar los símbolos vulnerables. No se deben omitir mensajes del analizador
ni generalizar este resultado a otros ejecutables o versiones.

## Autenticación y publicación

Solo el job de publicación recibe `packages: write`; los otros conservan lectura del
repositorio. Se autentica con el `GITHUB_TOKEN` temporal de GitHub Actions, sin token
personal guardado en el proyecto. Las credenciales no se pasan al build de las imágenes.
Los pull requests ejecutan las comprobaciones pero no publican paquetes.

La etiqueta OCI `org.opencontainers.image.source` relaciona cada imagen de aplicación
con el repositorio, y `org.opencontainers.image.revision` identifica su commit.
La primera publicación en GHCR crea paquetes privados. Cambiar su visibilidad a Public
es un paso inicial de configuración si se desea permitir pull anónimo desde el laboratorio.
Que el código sea público no cambia automáticamente esa visibilidad.

## Alcance de las comprobaciones

Se prueban la integridad del lote, el rechazo de archivos de otro commit, la política
CRITICAL, el alcance y vencimiento de las revisiones, los reportes faltantes o cruzados,
el inventario vacío y la configuración de las imágenes
cargadas. La publicación se ensaya localmente con `dry-run`; la autenticación y el push
reales se comprueban al ejecutar el workflow en GitHub.

Este circuito todavía no despliega en AWS, no agrega autenticación de usuarios a la
tienda y no realiza una prueba de intrusión. Esas capacidades requieren trabajo adicional.

## Comprobación local del 29/11/2026

Con las imágenes exportadas por la última ejecución local pasaron las 63 pruebas de
aplicación y las 16 pruebas de integridad y política. Los linters también terminaron bien.
Trivy y los cuatro SBOM se generaron correctamente; el resultado fue:

| Imagen | CRITICAL detectados | Revisados no afectados | CRITICAL bloqueantes | HIGH |
| --- | --- | --- | --- | --- |
| Catálogo | 0 | 0 | 0 | 59 |
| Pedidos | 0 | 0 | 0 | 59 |
| Web | 0 | 0 | 0 | 0 |
| PostgreSQL | 1 | 1 | 0 | 32 |

Los conteos son hallazgos por paquete e imagen; no equivalen a CVE únicas. Quedan otras
severidades en los reportes, incluidas alertas sin corrección disponible. El resumen
completo queda en `output/security/summary.md`. La web anterior tenía cinco CRITICAL;
la versión actualizada ya no los presenta en este escaneo.

Esta comprobación local valida la preparación. La publicación autenticada y los artifacts
entre runners se verifican con la primera ejecución de este workflow en GitHub.

## Referencias

- [Container Registry de GitHub](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry).
- [Publicar imágenes desde GitHub Actions](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images).
- [Reportes y conversión a CycloneDX en Trivy](https://trivy.dev/docs/latest/configuration/reporting/).

- [Ubicación y versiones oficiales de Nginx sin root](https://github.com/nginx/docker-nginx-unprivileged#supported-image-registries-and-platforms).
- [Política de seguridad de gosu](https://github.com/tianon/gosu/blob/1.20/SECURITY.md).
- [Aviso de Go para CVE-2025-68121](https://pkg.go.dev/vuln/GO-2026-4337).
- [Funcionamiento de govulncheck](https://pkg.go.dev/golang.org/x/vuln/cmd/govulncheck).
