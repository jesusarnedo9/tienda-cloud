# HTTPS de laboratorio

Tienda Cloud incorpora HTTPS sobre la IP pública de EC2 con un certificado autofirmado,
como práctica de TLS. No requiere un dominio. La identidad se genera para la IP de cada
sesión y la clave privada permanece dentro del servidor.

## Recorrido de una solicitud

```text
Navegador -- HTTPS 443 --> Traefik -- HTTP interno --> Nginx --> APIs
```

Traefik termina el cifrado. Las peticiones de la web a `/api/products` y `/api/orders`
usan el mismo origen HTTPS del navegador. Dentro del clúster, el tráfico de aplicación
continúa por HTTP. No se implementa TLS de extremo a extremo ni mTLS.

HTTP 80 se conserva para redirigir a HTTPS. Terraform autoriza ambos puertos únicamente
desde la IP /32 del operador. Esto mantiene separadas la restricción de acceso y la
protección del contenido que viaja por la conexión.

## Certificado y clave

El helper asegura que OpenSSL esté disponible, instalándolo desde los repositorios del
servidor con dnf si falta. Genera una clave RSA de 3072 bits y un certificado SHA256,
válido durante siete días. Incluye la IP pública en `subjectAltName` con tipo IP y uso
`serverAuth`. Repetir la instalación conserva la identidad si corresponde a esa IP y
le queda más de un día de validez; de otro modo renueva sus archivos propios.

Los archivos privados quedan bajo `/var/lib/tienda-cloud/tls`, con directorio 0700 y
archivos 0600. La clave y el certificado se aplican a un Secret TLS de Kubernetes.
K3s ya tiene habilitado el cifrado de Secrets en su almacenamiento. Solo el certificado
público se exporta a la computadora; la clave no pasa por Git ni por Terraform.

El navegador no confía automáticamente en un certificado autofirmado y mostrará una
advertencia. El comprobador usa el certificado exportado como confianza explícita y
valida la IP, sin opciones que omitan la verificación TLS. Esta práctica no se presenta
como un certificado emitido por una autoridad pública.

La PEM de acceso SSH y el certificado HTTPS son distintos. La PEM permite al operador
entrar al servidor. El certificado HTTPS identifica a la tienda frente al cliente.

## Configuración de Traefik

Los archivos de `deploy/tls` contienen únicamente configuración pública:

- `traefik-config.json` define un HelmChartConfig para redirigir el entrypoint `web`
  hacia `websecure`, usando el chart incluido en nuestra versión de K3s.
- `default-store.json` define el TLSStore predeterminado con el Secret del laboratorio.
  Permite entregar ese certificado también al acceder por IP sin un nombre SNI.

El helper comprueba sus nombres, namespace y contenido antes de aplicarlos. Rechaza
un TLSStore predeterminado ajeno, una configuración de Helm diferente y un Secret
que no corresponda a sus archivos locales. No reemplaza claves si perdió su estado.

Estos objetos pertenecen a la preparación administrativa de la plataforma. Argo sigue
administrando nueve recursos de aplicación. Su Ingress declara el entrypoint
`websecure` y TLS; no recibe permisos para consultar la clave privada.

## Arranque de una sesión nueva

Desde la terminal Linux del laboratorio, con las credenciales y la PEM vigentes:

```bash
python3 scripts/aws_session.py --web-ip IP_PUBLICA_PC --apply
```

El flujo prepara infraestructura, Kubernetes y la tienda. Después instala y comprueba
TLS contra la IP privada del servidor, validando el certificado para su IP pública.
Solo cuando pasa esa comprobación solicita las reglas públicas 80/443 por /32.

El resumen queda en `output/aws/tls-summary.json` y el certificado público en
`output/aws/tienda-cloud.crt`. Si el arranque falla en TLS, se conservan los recursos y
se puede consultar o repetir ese paso:

```bash
python3 scripts/aws_tls.py --action check
python3 scripts/aws_tls.py --action install
python3 scripts/aws_tls.py --action certificate
```

`check` verifica las rutas HTTPS y la redirección sin reinstalar. `install` prepara o
reconcilia solamente los recursos propios de TLS. `certificate` recupera el certificado
público vigente, nunca la clave privada.

## Comprobar desde Windows

Descargar desde Files `tienda-cloud/output/aws/tienda-cloud.crt` y guardarlo en
`output/aws` de la copia local. Con la IP vigente:

```powershell
curl.exe --cacert .\output\aws\tienda-cloud.crt https://IP_EC2/health
curl.exe --cacert .\output\aws\tienda-cloud.crt https://IP_EC2/api/products
curl.exe -I http://IP_EC2/health
```

Las dos consultas HTTPS deben responder correctamente y HTTP debe redirigir a la misma
IP por HTTPS. La generación por sesión implica descargar otra vez el certificado cuando
cambie o se renueve. No se instala automáticamente confianza global en Windows.

Abrir `https://IP_EC2/` en el navegador permite probar catálogo, carrito y pedidos. La
advertencia del certificado autofirmado es esperable; la comprobación con el archivo
público es la que verifica su identidad de forma explícita.

## Comprobaciones realizadas

Las pruebas aisladas incluyen generación y conservación de la clave, SAN IP, renovación
por cambio de IP, rechazo de Secrets distintos, límites de la configuración y exportación
sin clave privada. También realizan conexiones TLS reales en loopback y comprueban que
fallen una IP incorrecta o un certificado distinto.

La [prueba con Traefik real](evidence/tls-local-2026-12-01.json) usó la versión 3.7.15 que
incluye nuestro K3s, el certificado de laboratorio y la tienda de Compose como backend.
Las rutas `/`, `/health` y `/api/products` respondieron 200 por HTTPS; el catálogo devolvió
cinco productos y HTTP redirigió con 301. La identidad IP de esa prueba es ficticia y
las conexiones del cliente se hicieron a loopback, sin contactar la IP externa usada
en el SAN.

La aplicación del HelmChartConfig y del TLSStore en K3s, y el acceso HTTPS a través de
las reglas de EC2, requieren su comprobación en la siguiente sesión real de AWS. La
prueba local no reemplaza esa integración.

## Referencias

- [K3s y personalización de Traefik con HelmChartConfig](https://docs.k3s.io/networking/networking-services).
- [Traefik y certificado predeterminado](https://doc.traefik.io/traefik/reference/routing-configuration/http/tls/tls-certificates/).
- [Traefik y redirección entre entrypoints](https://doc.traefik.io/traefik/reference/install-configuration/entrypoints/).
