locals {
  name     = "tienda-cloud-lab"
  vpc_cidr = "10.80.0.0/16"
  key_name = var.existing_key_pair_name != null ? var.existing_key_pair_name : aws_key_pair.project[0].key_name
}

data "aws_availability_zones" "available" {
  state = "available"
}

data "aws_ami" "linux" {
  most_recent = true
  owners      = ["amazon"]
  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-kernel-6.1-x86_64"]
  }
  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
  filter {
    name   = "root-device-type"
    values = ["ebs"]
  }
}

resource "aws_vpc" "project" {
  cidr_block           = local.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.project.id
  cidr_block              = "10.80.10.0/24"
  availability_zone       = data.aws_availability_zones.available.names[0]
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-public" }
}

resource "aws_internet_gateway" "project" {
  vpc_id = aws_vpc.project.id
  tags   = { Name = local.name }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.project.id
  tags   = { Name = "${local.name}-public" }
}

resource "aws_route" "internet" {
  route_table_id         = aws_route_table.public.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.project.id
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

resource "aws_security_group" "nodes" {
  name_prefix = "${local.name}-nodes-"
  description = "SSH de administradores y comunicacion privada entre nodos."
  vpc_id      = aws_vpc.project.id
  tags        = { Name = "${local.name}-nodes" }
}

resource "aws_security_group" "server" {
  name_prefix = "${local.name}-server-"
  description = "API Kubernetes y acceso web desde IP autorizadas."
  vpc_id      = aws_vpc.project.id
  tags        = { Name = "${local.name}-server" }
}

resource "aws_vpc_security_group_egress_rule" "outbound" {
  security_group_id = aws_security_group.nodes.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
  description       = "Descarga de paquetes e imagenes y conexiones salientes."
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  for_each          = var.admin_cidrs
  security_group_id = aws_security_group.nodes.id
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = each.value
  description       = "SSH desde una IP autorizada."
}

resource "aws_vpc_security_group_ingress_rule" "api_admin" {
  for_each          = var.admin_cidrs
  security_group_id = aws_security_group.server.id
  ip_protocol       = "tcp"
  from_port         = 6443
  to_port           = 6443
  cidr_ipv4         = each.value
  description       = "API Kubernetes desde una IP autorizada."
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each          = var.web_cidrs
  security_group_id = aws_security_group.server.id
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = each.value
  description       = "Redireccion de HTTP a HTTPS desde una IP autorizada."
}

resource "aws_vpc_security_group_ingress_rule" "web_https" {
  for_each          = var.web_cidrs
  security_group_id = aws_security_group.server.id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = each.value
  description       = "Demo HTTPS desde una IP autorizada."
}

resource "aws_vpc_security_group_ingress_rule" "api_nodes" {
  security_group_id            = aws_security_group.server.id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "tcp"
  from_port                    = 6443
  to_port                      = 6443
  description                  = "Registro y comunicacion de los nodos con el servidor."
}

resource "aws_vpc_security_group_ingress_rule" "kubelet" {
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "tcp"
  from_port                    = 10250
  to_port                      = 10250
  description                  = "Kubelet y metricas entre nodos."
}

resource "aws_vpc_security_group_ingress_rule" "flannel" {
  security_group_id            = aws_security_group.nodes.id
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "udp"
  from_port                    = 8472
  to_port                      = 8472
  description                  = "VXLAN de Flannel, solo entre nodos."
}

resource "aws_key_pair" "project" {
  count           = var.existing_key_pair_name == null ? 1 : 0
  key_name_prefix = "${local.name}-"
  public_key      = var.ssh_public_key
  tags            = { Name = local.name }
}

resource "aws_instance" "server" {
  ami                         = data.aws_ami.linux.id
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.public.id
  associate_public_ip_address = true
  key_name                    = local.key_name
  vpc_security_group_ids      = [aws_security_group.nodes.id, aws_security_group.server.id]
  user_data                   = templatefile("${path.module}/node.sh.tftpl", { hostname = "${local.name}-server" })
  user_data_replace_on_change = true
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    volume_size           = 25
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }
  tags       = { Name = "${local.name}-server", Role = "server" }
  depends_on = [aws_route.internet, aws_route_table_association.public]
}

resource "aws_instance" "workers" {
  count                       = var.worker_count
  ami                         = data.aws_ami.linux.id
  instance_type               = var.instance_type
  subnet_id                   = aws_subnet.public.id
  associate_public_ip_address = true
  key_name                    = local.key_name
  vpc_security_group_ids      = [aws_security_group.nodes.id]
  user_data                   = templatefile("${path.module}/node.sh.tftpl", { hostname = "${local.name}-worker-${count.index + 1}" })
  user_data_replace_on_change = true
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    volume_size           = 25
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }
  tags       = { Name = "${local.name}-worker-${count.index + 1}", Role = "worker" }
  depends_on = [aws_route.internet, aws_route_table_association.public]
}
