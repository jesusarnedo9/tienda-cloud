# Base de Terraform para el laboratorio

Esta configuración define la red y las máquinas de Tienda Cloud. Se validó localmente
con Terraform 1.17.2, el proveedor AWS 6.74.0 y cinco pruebas con `mock_provider`.
Todavía no se aplicó contra AWS. En la sesión activa ya se renovaron las credenciales y
`sts get-caller-identity` respondió correctamente. La consulta `create-vpc --dry-run`
respondió `DryRunOperation`: la comprobación de permiso para esa solicitud pasó sin
crear una VPC. Esto no prueba todavía los permisos para todos los recursos del plan.
El bootstrap de Kubernetes en estas máquinas se incorpora después de esa comprobación.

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

`node.sh.tftpl` configura el hostname y deja una marca de preparación. Por ahora no instala
Kubernetes ni despliega la tienda. Las reglas 6443, 10250 y UDP 8472 preparan el acceso de
un clúster autogestionado; el último puerto nunca se abre a Internet.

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
sin backend, validación y cinco planes simulados. Las pruebas verifican el tamaño del
conjunto inicial, uso de clave existente, cifrado, IMDSv2, reglas internas, opción de
un nodo y rechazo de CIDR abierto, clave ausente y un número excesivo de workers.

Los mocks sustituyen las respuestas del proveedor; no comprueban permisos ni cuotas
reales de la cuenta. Esa información se revisa con el laboratorio activo.

## Referencias

- [Requisitos de proveedores y lock](https://developer.hashicorp.com/terraform/language/providers/requirements).
- [Credenciales y perfiles de AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html).
- [Claves EC2 y SSH](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-key-pairs.html).
- [Requisitos de K3s](https://docs.k3s.io/installation/requirements).
