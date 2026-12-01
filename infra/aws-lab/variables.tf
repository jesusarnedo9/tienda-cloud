variable "region" {
  description = "Region habilitada por el laboratorio."
  type        = string
  default     = "us-east-1"
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.region))
    error_message = "Indica una region de AWS valida."
  }
}

variable "expected_account_id" {
  description = "Cuenta de la sesion, obtenida con sts get-caller-identity. Evita usar otra cuenta por accidente."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.expected_account_id))
    error_message = "La cuenta esperada debe tener doce digitos."
  }
}

variable "admin_cidrs" {
  description = "IP publicas autorizadas: computadora y/o terminal del laboratorio, cada una con /32."
  type        = set(string)
  validation {
    condition = length(var.admin_cidrs) >= 1 && length(var.admin_cidrs) <= 3 && alltrue([
      for cidr in var.admin_cidrs : can(cidrnetmask(cidr)) && endswith(cidr, "/32")
    ])
    error_message = "Usa de una a tres direcciones IPv4 /32; no se permite abrir el acceso a toda Internet."
  }
}

variable "web_cidrs" {
  description = "IP autorizadas para HTTPS y su redireccion HTTP, cada una con /32. Vacio mantiene la web cerrada desde Internet."
  type        = set(string)
  default     = []
  validation {
    condition = length(var.web_cidrs) <= 3 && alltrue([
      for cidr in var.web_cidrs : can(cidrnetmask(cidr)) && endswith(cidr, "/32")
    ])
    error_message = "El acceso web admite hasta tres direcciones IPv4 /32; no se permite 0.0.0.0/0."
  }
}

variable "existing_key_pair_name" {
  description = "Par de claves EC2 ya disponible en el laboratorio, si se usa uno existente."
  type        = string
  default     = null
  nullable    = true
  validation {
    condition     = var.existing_key_pair_name == null ? true : can(regex("^[A-Za-z0-9._-]{1,255}$", var.existing_key_pair_name))
    error_message = "El nombre del par de claves no es valido."
  }
}

variable "ssh_public_key" {
  description = "Solo la clave PUBLICA OpenSSH si se importa una nueva. La privada nunca entra a Terraform."
  type        = string
  default     = null
  nullable    = true
  validation {
    condition     = (var.existing_key_pair_name != null) != (var.ssh_public_key != null)
    error_message = "Indica un par de claves existente o una clave publica nueva, exactamente una opcion."
  }
  validation {
    condition     = var.ssh_public_key == null ? true : can(regex("^(ssh-ed25519|ssh-rsa) [A-Za-z0-9+/=]+( .*)?$", var.ssh_public_key))
    error_message = "Se esperaba una clave publica OpenSSH, no una clave privada ni un archivo PEM."
  }
}

variable "instance_type" {
  description = "Tipo de instancia permitido por la sesion. El plan inicial usa 2 vCPU y 4 GiB por nodo."
  type        = string
  default     = "t3.medium"
  validation {
    condition     = contains(["t3.small", "t3.medium", "t3.large"], var.instance_type)
    error_message = "Esta primera configuracion admite t3.small, t3.medium o t3.large."
  }
}

variable "worker_count" {
  description = "Nodos adicionales: cero para una primera prueba o uno/dos si la cuota lo permite."
  type        = number
  default     = 1
  validation {
    condition     = var.worker_count >= 0 && var.worker_count <= 2 && floor(var.worker_count) == var.worker_count
    error_message = "Usa cero, uno o dos workers."
  }
}
