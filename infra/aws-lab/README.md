# Base de Terraform para el laboratorio

Esta configuración define la red y las máquinas de Tienda Cloud. Se validó con
Terraform 1.17.2, el proveedor AWS 6.74.0 y ocho pruebas con `mock_provider`.
El 29 de noviembre de 2026 se aplicó en AWS Academy: **16 recursos creados, ninguno
modificado ni eliminado**, según la salida compartida por el operador. El inventario
contiene un servidor y un worker. La evidencia de ese paso está en
[aws-foundation-2026-11-29.json](../../docs/evidence/aws-foundation-2026-11-29.json).

K3s también se instaló y se comprobó en esa sesión: el servidor y el worker quedaron
`Ready` con `v1.36.6+k3s1`. La [evidencia del clúster](../../docs/evidence/aws-k3s-2026-11-29.json)
registra la salida compartida por el operador. El despliegue de la aplicación se
comprobó después en esa misma sesión: el operador confirmó el PVC `Bound`, la migración
`Complete` y el mensaje final de despliegue y chequeo correcto. La [evidencia de AWS](../../docs/evidence/aws-deploy-2026-11-29.json)
registra el alcance de esa comprobación. Después se autorizó la IP del operador y
se comprobó el acceso externo a la web y al catálogo; quedó registrado en la
[evidencia de acceso web](../../docs/evidence/aws-web-2026-11-29.json).

## Qué define

- Una VPC propia y una subred pública en una zona disponible.
- Internet Gateway y tabla de rutas para descargar paquetes e imágenes.
- Un servidor y un worker `t3.medium` por defecto: cuatro vCPU y 8 GiB en total.
- Opción de cero workers para empezar con una sola instancia si la cuota lo requiere.
- Discos gp3 de 25 GiB cifrados y exigencia de IMDSv2.
- SSH y API de Kubernetes restringidos a las direcciones IPv4 /32 indicadas.
- Puertos de comunicación entre nodos limitados al propio grupo de seguridad.
- Uso de un par de claves EC2 existente o importación de una clave pública nueva.

Las máquinas tienen IP pública para salir a Internet sin agregar un NAT Gateway en esta
práctica. Tener IP pública no habilita todos los puertos: lo controlan las reglas de entrada.
Esta primera topología no tiene subredes privadas ni alta disponibilidad del control plane.
No crea roles IAM, EKS ni un balanceador externo.

`node.sh.tftpl` configura el hostname y deja una marca de preparación. No instala
Kubernetes ni despliega la tienda: el ayudante de K3s realiza la instalación posterior.
Las reglas 6443, 10250 y UDP 8472 preparan el acceso de un clúster autogestionado; el último puerto nunca se abre a Internet.

## Credenciales de una sesión

En AWS Academy, `Cloud Access → AWS CLI → Show` entrega credenciales temporales.
Son tres valores: Access Key ID, Secret Access Key y Session Token. Las tres corresponden
a la misma sesión. Una clave PEM sirve para SSH y no reemplaza esas credenciales de API.

La forma indicada por el laboratorio es abrir `Files` y actualizar `~/.aws/credentials`
con el bloque de la sesión actual. AWS CLI y Terraform pueden leer ese archivo; no hace
falta exportar las claves si `aws sts get-caller-identity` ya responde. En esta sesión se
renovó así el acceso, porque la terminal no permitía pegar bloques de comandos.

Si aparece `ExpiredToken` o `The security token included in the request is expired`,
la terminal está usando credenciales vencidas. Actualizar ese archivo con las tres claves
de la misma sesión. Como alternativa, si la terminal permite entrada interactiva:

```bash
source scripts/aws-lab-session.sh us-east-1
```

El ayudante pide los valores sin mostrarlos. Exporta las variables en esa terminal para
que AWS CLI y Terraform las usen y descarta la selección de un perfil anterior. No guarda
las claves en archivos ni las imprime. Hay que usar `source`, porque ejecutar otro Bash
no puede cambiar las variables de la terminal desde la que se invocó.

Al pegar cada valor no aparece texto; es normal. Pegar solamente el valor, sin el nombre
`aws_access_key_id=`, sin comillas y sin el bloque completo de las tres credenciales.
El comando final es `aws sts get-caller-identity`: muestra la cuenta y el principal,
no devuelve las claves. No copiar las credenciales al chat ni al repositorio.

## Repetir la sesión con un solo ayudante

El flujo recomendado desde la terminal Linux del laboratorio es:

1. Actualizar las tres credenciales en `work/.aws/credentials` desde `Cloud Access → AWS CLI → Show`.
2. En `Files`, crear `sesion-actual.pem` dentro de `work` y pegar la clave completa de
   `Cloud Access → SSH key → Show`. En la terminal queda como `~/sesion-actual.pem`.
   No usar la PEM de una sesión anterior: `labsuser.pem` quedó desactualizada en nuestra primera prueba.
3. Descargar o actualizar el repositorio y entrar en `tienda-cloud`.
4. Obtener la IPv4 pública de nuestra computadora en PowerShell:

   ```powershell
   Invoke-RestMethod https://checkip.amazonaws.com
   ```

5. En el laboratorio, reemplazar `IP_PUBLICA_PC` por ese valor y ejecutar:

   ```bash
   python3 scripts/aws_session.py --web-ip IP_PUBLICA_PC --apply
   ```

El ayudante verifica la cuenta y compara la huella de la PEM con los pares de claves de
AWS. Así detecta una clave de otra sesión antes de crear las instancias. Si la misma
clave está registrada con varios nombres, se elige uno con `--key-pair NOMBRE`.
`--key RUTA` permite usar otra ubicación; el valor predeterminado es `~/sesion-actual.pem`.

Después prepara el plan, aplica la infraestructura, instala K3s, despliega la tienda y
comprueba un pedido y su reintento. Después prepara el certificado y comprueba HTTPS
en Traefik antes de habilitar 443 y la redirección de 80 desde nuestra IP /32.
Las credenciales de AWS se quedan en la terminal del laboratorio; las imágenes se
reutilizan desde GHCR por digest. No se construyen imágenes en las instancias.

Para revisar primero, ejecutar el mismo comando sin `--apply`: consulta AWS y guarda
el plan sin crear recursos. Con `--apply` vuelve a planificar y comprueba el nuevo plan
antes de aplicarlo. El control admite los recursos previstos y cambios de reglas de IP,
pero se detiene si el plan elimina o reemplaza máquinas, red u otros recursos de base.
Es una protección para este flujo concreto, no una política general de seguridad de Terraform.

También se detiene si encuentra una VPC del proyecto sin su estado local. En ese caso
hay que recuperar el respaldo de esa cuenta; no se debe crear otra base ni copiar un
estado de otra cuenta. Si los recursos y el estado siguen presentes, se puede repetir
el comando: los ayudantes conservan los datos y las credenciales existentes. Cada
chequeo funcional crea un pedido de prueba y consume una unidad ficticia.

Después de intentar aplicar, exporta el estado incluso si falla K3s o el despliegue.
Deja una copia fechada en `output/aws/backups` y otra descargable en `work`, fuera del
repositorio. Los pasos que fallan detienen los siguientes; no se anuncia un despliegue
correcto si el chequeo no terminó. Un fallo del respaldo también se informa.

El recorrido unificado original pasó las pruebas locales y el operador completó su primera
ejecución en la sesión del 30 de noviembre, después de un reintento. La comprobación
externa devolvió HTTP 200, salud `ok` y cinco productos. La [evidencia de esa sesión](../../docs/evidence/aws-session-2026-11-30.json)
distingue las salidas compartidas, las consultas externas y los controles exigidos por
el script. El ajuste de espera agregado después se probó localmente; todavía no se
comprobó en otro arranque real.
Las secciones siguientes explican esos pasos por separado para entenderlos o diagnosticar errores.

## Preparar un plan

Se usa la terminal Linux del laboratorio con AWS CLI ya disponible. Una vez que esta
rama esté publicada, descargar el repositorio y entrar a su raíz. Para ver los nombres
de los pares de claves disponibles:

```bash
aws ec2 describe-key-pairs --query 'KeyPairs[].KeyName' --output text
```

Elegir el que corresponda a la clave privada disponible para conectarse después.
Si hay un solo par de claves, el ayudante lo selecciona automáticamente:

```bash
bash scripts/aws-lab-plan.sh
```

Si hay varios, se indica el nombre elegido como argumento del mismo comando.

Este comando comprueba la identidad, consulta el par de claves, obtiene la IP pública
de salida de esa terminal y descarga Terraform con SHA256 verificado. Genera los valores
locales e inicializa un estado separado por cuenta, dentro de `output/aws/state`.
Finalmente ejecuta `terraform plan` y guarda el resultado en `output/aws/plan.tfplan`.

El plan calcula los cambios y consulta datos de AWS; no crea las instancias. Revisar
recursos, cantidad, tamaños, región y reglas antes de aplicarlo. La IP del navegador de
nuestra computadora puede ser distinta de la terminal del laboratorio; se debe incorporar
a `admin_cidrs` cuando necesitemos acceso desde esa computadora.

`expected_account_id` restringe el proveedor a la cuenta indicada. Las credenciales se
leen del entorno; no se incluyen en las variables de Terraform. El ejemplo
`terraform.tfvars.example` contiene valores ficticios y no se usa sin completarlo.

## Aplicar el plan

Desde la raíz del repositorio, en la misma terminal y sesión:

```bash
./output/tools/terraform/terraform -chdir=infra/aws-lab apply ../../output/aws/plan.tfplan
```

Se aplica el plan guardado y se muestra el inventario. Si venció la sesión de AWS,
renovar primero las credenciales. No volver a crear otra VPC manualmente para continuar.

## Arrancar K3s

Con los archivos actualizados en la terminal del laboratorio:

```bash
python3 scripts/aws_k3s.py
```

El ayudante usa `~/.ssh/labsuser.pem` como valor predeterminado. El par elegido en el
plan debe corresponder a esa clave privada. En esta sesión ese archivo tenía una clave
anterior: AWS mostraba una huella SHA-1 distinta para `vockey` y SSH rechazaba el acceso.

Se obtuvo la clave de **Cloud Access → SSH key** de la sesión actual. Como el panel no
permitió subir el archivo, se creó `sesion-actual.pem` dentro de `work` con **New File**
y se pegó allí la clave completa. Ese archivo queda fuera del repositorio `tienda-cloud`.
El comando que funcionó fue:

```bash
python3 scripts/aws_k3s.py --key ~/sesion-actual.pem
```

La clave privada se guarda directamente en el archivo local del laboratorio, nunca en
el chat ni en Git. Los ayudantes ajustan sus permisos a `0600` antes de usarla. Para una
clave RSA creada por EC2, AWS documenta esta comprobación de su huella:

```bash
openssl pkcs8 -in ~/.ssh/labsuser.pem -topk8 -nocrypt -outform DER | openssl sha1 -c
```

La salida es solo la huella; debe compararse con la de `describe-key-pairs`. La huella
SHA-256 de `ssh-keygen -lf` usa otro cálculo y no se compara directamente con esa cadena.

La consulta al registro usa `get-console-output` sin `--latest`. En la primera prueba,
AWS CLI del laboratorio rechazó esa opción con `Unknown options: --latest`; la consulta
estándar sí respondió. El ayudante sigue comparando la huella del registro de arranque
con la clave recibida por red antes de conectarse.

El recorrido es el siguiente:

1. Lee el inventario aplicado, confirma cuenta y región de la sesión y consulta las
   instancias en AWS. Verifica sus etiquetas, roles, estado e IP.
2. Obtiene la huella SSH ED25519 del registro de consola de cada instancia por la API
   de AWS. Compara esa huella con la clave recibida por red y solo entonces conecta.
   Si no coincide, se detiene; no desactiva la verificación de identidad.
3. Instala K3s `v1.36.6+k3s1` en el servidor con su binario e instalador oficiales
   fijados por SHA256 en `infra/tools.lock.json`.
4. Obtiene el token exclusivo de agentes del servidor y lo entrega al worker por la
   entrada de la conexión SSH cifrada. La unión usa la IP privada y un token que
   identifica la CA del clúster. No se envían credenciales de AWS a los nodos.
5. Espera que los nodos estén `Ready`, muestra su estado y guarda un resumen sin
   credenciales en `output/aws/k3s-status.json`.

La API anuncia explícitamente la IP privada del servidor con `advertise-address`.
Esto es importante aunque cada nodo también tenga `node-external-ip`: el valor por
defecto de K3s puede preferir esa IP externa para el endpoint del Service `kubernetes`.
Las reglas que referencian grupos de seguridad permiten el tráfico entre IP privadas.
El bootstrap comprueba el EndpointSlice de la API antes de dar esa configuración por
válida, y el despliegue comprueba lo mismo antes de esperar la base de datos.

Si el servidor ya estaba instalado con la configuración anterior, volver a ejecutar:

```bash
python3 scripts/aws_k3s.py --key ~/sesion-actual.pem
```

El ayudante actualiza su configuración, reinicia K3s en el servidor y verifica la IP
interna. En esa corrección reinicia también el Deployment de `local-path-provisioner`
para que pueda volver a conectar sin esperar el backoff anterior. Conserva el token,
la CA, los discos y las credenciales de PostgreSQL. No vuelve a crear las EC2.

El token se conserva en archivos con permisos `0600` en los nodos; no va en argumentos
del proceso, logs, Git, `user-data` ni estado de Terraform. El kubeconfig administrativo
queda en el servidor con permisos `0600`. El servidor habilita el cifrado de Secrets
almacenados por Kubernetes; eso no implica cifrado de todo el tráfico de la aplicación.

Se puede repetir el comando sobre sus propios nodos. Conserva el token y evita reiniciar
un servicio activo con la misma configuración. No reemplaza una instalación ajena ni
cambia automáticamente de versión o rol. Si un paso falla, revisar el error y repetirlo
una vez corregida su causa; no hace falta volver a aplicar toda la infraestructura.

El ayudante está preparado para Amazon Linux 2023 en su modo SELinux predeterminado
`permissive`. No cambia SELinux ni lo desactiva; si encuentra `enforcing`, se detiene
para revisar una política compatible. Las consultas a AWS de este paso solo leen datos;
la instalación ocurre por SSH sobre las máquinas creadas previamente.

La columna `ROLES <none>` del worker no indica un fallo: ese nodo quedó `Ready` y puede
ejecutar pods. El servidor aparece como `control-plane`; también puede ejecutar cargas
en esta topología inicial. Tener los nodos listos todavía no demuestra que la tienda
responda: eso se verifica con el siguiente paso.

## Si el arranque se interrumpe

Que Terraform termine no significa que la aplicación ya esté desplegada. En la segunda
sesión la primera consulta no encontró la huella SSH en el registro de AWS. Más tarde
el bloque ya era visible y el lector lo reconoció. No se capturó la respuesta inicial
de la API, por lo que la demora de publicación sigue siendo una explicación probable.
AWS documenta que la salida de consola es un registro publicado por bloques, no continuo.

El ayudante ahora reintenta la consulta de la huella con un plazo de seis minutos.
Cada llamada tiene además su propio timeout. Una ausencia puede reintentarse. Si encuentra
huellas ED25519 distintas o la clave de red no coincide con la de AWS, se detiene de
inmediato. Conserva la consulta compatible con AWS CLI del laboratorio, sin `--latest`.

Se puede repetir el comando de sesión para revisar lo existente y continuar. Si se pierde
la salida de la terminal, consultar antes el estado actual:

```bash
python3 scripts/aws_deploy.py --key ~/sesion-actual.pem --action status
head -n 5 output/aws/deploy-summary.json
```

Un resumen de ayer no demuestra que el despliegue de hoy terminó. `status` consulta el
clúster sin crear pedidos. Para conservar también la salida durante una ejecución:

```bash
set -o pipefail
python3 scripts/aws_session.py --web-ip IP_PUBLICA_PC --apply 2>&1 | tee output/aws/sesion.log
```

`tee` guarda una copia del texto en `output`, excluido de Git. `pipefail` permite
detectar el fallo del ayudante aunque `tee` termine correctamente. También se revisan
los mensajes y las comprobaciones finales.

## Desplegar y comprobar la tienda

Desde la raíz del repositorio en la terminal del laboratorio:

```bash
python3 scripts/aws_deploy.py --key ~/sesion-actual.pem
```

El ayudante comparte las comprobaciones de cuenta, inventario e identidad SSH del
bootstrap. Solo entrega al servidor una lista cerrada de manifiestos y scripts públicos;
no copia `.env`, credenciales AWS, claves privadas ni estado de Terraform. El servidor
confirma que el clúster contiene exactamente los nodos propios, listos y en la versión
prevista, antes de operar en el namespace `tienda-cloud`.

El recorrido es:

1. Generar una vez las tres contraseñas de PostgreSQL y sus cuentas de aplicación.
   Se guardan con permisos `0600` en `/var/lib/tienda-cloud/app/credentials.json` y se
   aplican como Secrets. No son las contraseñas del `.env` de desarrollo.
2. Aplicar PostgreSQL, su inicialización y el PVC; esperar que la DB esté lista.
3. Ejecutar el Job de migraciones versionadas y esperar su finalización.
4. Aplicar las dos réplicas de cada API y de la web, más el Ingress de Traefik. Las
   restricciones de topología favorecen repartir cada aplicación entre los nodos.
5. Consultar la web y los productos, crear un pedido ficticio y repetirlo con la misma
   clave de idempotencia. Verificar el mismo pedido y un solo descuento de stock.

Se usan las imágenes por digest de `deploy/releases/450f9e5.json`; no se reconstruyen
en las EC2. El overlay `deploy/kubernetes/aws-lab` reutiliza la base y las mismas imágenes
que el despliegue local. La prueba consume una unidad ficticia por ejecución. Los errores transitorios 502,
503, 504 o de conexión se reintentan con un plazo acotado. Al repetir un POST conserva
el cuerpo y la misma clave de idempotencia. Si la primera respuesta se perdió después
de guardar el pedido, acepta su recuperación HTTP 200 y la registra como tal; no afirma
haber observado un 201. Un error persistente hace fallar el chequeo.

Una segunda ejecución conserva las credenciales y el PVC. Si encuentra datos previos
sin el archivo propio de contraseñas, o credenciales distintas, se detiene para evitar
reemplazarlas por otras. Solo retira el Job de migración anterior cuando pertenece al
proyecto y ya no está activo. No elimina el volumen ni reinicializa la DB.

Para consultar el estado o repetir únicamente el chequeo funcional:

```bash
python3 scripts/aws_deploy.py --key ~/sesion-actual.pem --action status
python3 scripts/aws_deploy.py --key ~/sesion-actual.pem --action check
python3 scripts/aws_deploy.py --key ~/sesion-actual.pem --action diagnose
```

`diagnose` consulta el endpoint de la API, las StorageClasses, los pods del sistema,
los PVC y sus eventos, además de los logs actuales y anteriores de `local-path-provisioner`. No aplica recursos ni borra
el volumen. Sirve para investigar un PVC en `Pending` antes de volver a desplegar.

El resumen sin credenciales queda en `output/aws/deploy-summary.json`. La comprobación
HTTP sale del servidor EC2 hacia el Service de la web dentro del clúster. No acredita
acceso desde Internet. La comprobación de HTTPS se hace después sobre Traefik. La web
permanece cerrada desde Internet cuando `web_cidrs` está vacío.

## Acceder desde nuestra computadora

Obtener la IP pública en PowerShell:

```powershell
Invoke-RestMethod https://checkip.amazonaws.com
```

En el laboratorio, reemplazar `IP_PUBLICA_PC` por esa IPv4:

```bash
python3 scripts/aws_web.py IP_PUBLICA_PC --apply
```

El ayudante conserva las variables de la sesión, agrega la IP como `/32` y genera un
plan. Antes de aplicarlo comprueba que solo cambien reglas HTTP/HTTPS del grupo del servidor:
se detiene si el plan modifica instancias, discos, red u otros recursos. Sin `--apply`
solo prepara el plan. El resultado esperado para el primer acceso son dos reglas nuevas,
sin cambios ni eliminaciones de instancias.

Las reglas habilitan TCP 443 y la redirección de TCP 80 desde esa IP únicamente. El servidor sigue usando sus reglas
existentes para SSH y la API; no se amplía ese acceso al autorizar la web. El ayudante
muestra la dirección `https://IP_DEL_SERVIDOR/`. El Ingress puede anunciar ambas IP de los
nodos, pero esta regla solo habilita la del servidor.

La demo utiliza datos ficticios y HTTPS con certificado autofirmado de laboratorio;
todavía no ofrece autenticación. Las contraseñas de PostgreSQL permanecen internas. Si cambia nuestra IP,
volver a ejecutar el ayudante con la nueva; sustituye la regla anterior. El parámetro
`web_cidrs` queda guardado solo en el archivo local de la sesión y se conserva al volver
a planificar esa misma cuenta con `aws-lab-plan.sh`.

PostgreSQL utiliza el almacenamiento local de K3s. El PVC conserva datos al recrear su
pod sobre el mismo almacenamiento; no ofrece una base replicada, migración transparente
entre nodos ni respaldo fuera de la sesión. El clúster tiene un solo control plane.

## Cerrar una sesión

Las imágenes publicadas quedan en GHCR y el código en Git. La continuidad de las
máquinas y de los archivos del laboratorio depende de su política de cierre. El ayudante
unificado ya deja los archivos de descarga. Para actualizarlos después de otros cambios,
desde `tienda-cloud`:

```bash
python3 scripts/aws_session.py --backup
```

Esta opción solo exporta el estado y copia el último resumen disponible; no consulta AWS
ni cambia recursos. Necesita el Terraform instalado y el backend ya inicializado.
Los archivos se llaman `terraform-estado.json` y `resumen-despliegue.json`; quedan en
`work`, fuera del repositorio, para descargarlos desde Files. También se conserva una
copia fechada dentro de `output/aws/backups`.

El estado es privado y no se agrega a Git. El resumen no contiene credenciales, pero
su fecha indica cuándo se hizo el chequeo: si el arranque falló antes, puede seguir
siendo el resumen anterior. Un respaldo del estado de Terraform no respalda los pedidos,
el volumen de PostgreSQL ni las contraseñas del servidor. No publicar la PEM ni el
archivo de credenciales de AWS. Descargar los archivos antes de cerrar el laboratorio.

## Estado y sesiones

Terraform necesita su estado para saber qué recursos administra. `apply` crea o actualiza
lo que muestra el plan; `destroy` elimina los recursos administrados por ese estado.
El repositorio excluye estados, parámetros locales y planes binarios. El lock del
proveedor sí se versiona, con checksums para Windows y Linux x64.

Por ahora el backend es local para un único operador. No es un backend compartido con
bloqueo remoto para trabajo en equipo. No borrar el estado mientras existan sus recursos.
El comportamiento de limpieza al cerrar el laboratorio se verifica con la sesión real;
no se asume que los recursos ni los archivos persistan entre sesiones.

## Comprobaciones realizadas

```powershell
& 'C:\Program Files\Git\bin\bash.exe' scripts/check-terraform.sh
```

La comprobación usa la imagen de Terraform fijada por digest y monta solamente la
configuración y su caché. No monta credenciales de AWS. Ejecuta formato, inicialización
sin backend, validación y ocho planes simulados. Las pruebas verifican el tamaño del
conjunto inicial, uso de clave existente, cifrado, IMDSv2, reglas internas, opción de
un nodo y rechazo de CIDR abierto, clave ausente y un número excesivo de workers. También comprueban que la web esté cerrada por defecto,
que las reglas opcionales usen HTTP/HTTPS y /32 y que se rechace el acceso web abierto a Internet.

Los ayudantes de AWS tienen además 141 pruebas aisladas:

```powershell
& 'C:\Program Files\Git\bin\bash.exe' scripts/check-bootstrap.sh
```

Cubren compatibilidad con la consulta de consola del laboratorio, verificación de
huellas, claves sustituidas o malformadas, inventarios ajenos,
protección del token, descargas alteradas, espera de arranque y reejecución. También
verifican el paquete público, la conservación de contraseñas, la protección del PVC y
el chequeo de pedido e idempotencia contra un servidor HTTP de prueba. El guard del
plan web rechaza cambios ajenos a esa regla antes de ejecutar un apply. Las pruebas
del recorrido unificado cubren PEM incorrecta, cuenta y estado ajenos, reemplazos no
permitidos, orden de los pasos, parada ante errores y respaldo privado. También cubren
la espera de publicación de huellas, el formato observado y el rechazo inmediato de
identidades distintas. Usan un
contenedor sin red con los scripts, la configuracion GitOps y el lock de herramientas
montados en lectura. No conectan con AWS ni
con un servidor SSH real. Estas comprobaciones forman parte de `scripts/ci.sh check`.

Además se ejecutó el ayudante de despliegue contra un namespace temporal de kind,
con las imágenes reales. Creó un pedido y comprobó su idempotencia. Un segundo
despliegue conservó las credenciales, el mismo PVC, el pedido y el stock. El namespace
temporal se retiró al terminar. La [evidencia de esa prueba local](../../docs/evidence/aws-deploy-local-check-2026-11-29.json)
no se presenta como una ejecución en AWS.

Los mocks sustituyen las respuestas del proveedor; no comprueban permisos ni cuotas
reales de la cuenta. Esa información se revisa con el laboratorio activo.

## GitOps y monitoreo

La [guia de Argo CD](../../docs/GITOPS.md) describe la adopcion de los recursos de
aplicacion. La base y las migraciones mantienen su preparacion actual. Una vez que
la Application existe, el despliegue manual se detiene para evitar competir con Argo;
los cambios se sincronizan desde Git. La instalacion se probo primero en local y
el primer sync manual real en AWS termino `Synced`, `Healthy` y `Succeeded`. La
[evidencia de GitOps en AWS](../../docs/evidence/argocd-aws-2026-11-30.json) registra
el commit con CI aprobada y la comprobacion externa posterior. Prometheus y Grafana
también se instalaron en AWS; la [guía de observabilidad](../../docs/OBSERVABILIDAD.md)
detalla su alcance. El [recorrido completo](../../docs/DEMOSTRACION.md) reúne el arranque,
los accesos, las pruebas y el cierre de una sesión.

## HTTPS en la configuración actual

La base original creó 16 recursos, y las sesiones HTTP con una IP autorizada usaron 17.
La configuración actual agrega una regla HTTPS 443: con un servidor, un worker y una
IP web, el arranque nuevo prevé 18 recursos. El plan real sigue siendo la referencia
antes de aplicar o retirar una sesión.

`aws_session.py --apply` ejecuta `aws_tls.py --action install` después de comprobar la
tienda por su Service interno y antes de abrir sus puertos públicos. El certificado
incluye la IP actual y su clave privada se genera dentro de EC2. Se conserva al repetir
el ayudante; si cambia la IP o queda menos de un día de validez se renueva la identidad
propia. Si faltan archivos privados o difieren del Secret, el helper se detiene.

Para consultar o recuperar el certificado público:

```bash
python3 scripts/aws_tls.py --action check
python3 scripts/aws_tls.py --action certificate
```

La [guía de HTTPS](../../docs/HTTPS.md) detalla la prueba desde Windows y los límites.
No hay certificado ni clave privada en los parámetros, el plan o el estado de Terraform.
Las evidencias anteriores por HTTP describen las sesiones en que se tomaron.

## Cambios en la IP de la terminal del laboratorio

La terminal del laboratorio y nuestra computadora tienen IP públicas distintas. En una
misma sesión, la terminal pasó de `52.41.40.191` a `52.10.73.249`. La tienda seguía sana
y los túneles desde Windows funcionaban, pero el helper de GitOps no podía completar
el chequeo SSH y todavía no había solicitado la sincronización a Argo.

Se preparó otro plan con la IP de salida actual:

```bash
curl -4 https://checkip.amazonaws.com
bash scripts/aws-lab-plan.sh
```

El plan mostró dos reglas nuevas y dos eliminadas: SSH 22 y API 6443 pasaban de la
IP anterior a la nueva, ambas /32. Se revisaron los recursos y se aplicó ese plan,
sin reemplazar las instancias. Después el sync terminó correctamente. La regla de la
computadora se mantuvo aparte. Antes de aplicar un plan de recuperación, comprobar
que sus cambios estén limitados a las reglas previstas; otros cambios requieren revisión.

Si el helper informa `SSH no respondio a tiempo`, el fallo puede estar en ese chequeo
previo. No demuestra que Argo haya comenzado una operación ni que la aplicación haya
fallado. Consultar el panel o el estado actual antes de repetir una sincronización.

La PEM vigente también debe estar en las dos ubicaciones que se usen: el laboratorio
y Windows. Comparar sus huellas con `ssh-keygen -lf` confirma que son la misma clave.
La huella ED25519 del servidor es otra identidad: se obtiene mediante AWS y debe
coincidir con el servidor recibido por red.

## Referencias

- [Requisitos de proveedores y lock](https://developer.hashicorp.com/terraform/language/providers/requirements).
- [Credenciales y perfiles de AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html).
- [Claves EC2 y SSH](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-key-pairs.html).
- [Requisitos de K3s](https://docs.k3s.io/installation/requirements).
- [Tokens y validación de la CA de K3s](https://docs.k3s.io/cli/token).
- [Opciones del servidor K3s](https://docs.k3s.io/cli/server).
- [Salida de consola de EC2](https://docs.aws.amazon.com/cli/latest/reference/ec2/get-console-output.html).
- [Modo SELinux predeterminado de Amazon Linux 2023](https://docs.aws.amazon.com/linux/al2023/ug/selinux-modes.html).

- [Verificación de la huella de un par de claves EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/verify-keys.html).
- [Servicios de red e Ingress de K3s](https://docs.k3s.io/networking/networking-services).

- [Salida de consola de las instancias: publicación por bloques](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/troubleshoot-unreachable-instance.html#instance-console-console-output).
