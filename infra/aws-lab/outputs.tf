output "inventory" {
  description = "Datos publicos para conectar los nodos. No contiene claves privadas ni tokens."
  value = {
    region = var.region
    server = {
      instance_id = aws_instance.server.id
      public_ip   = aws_instance.server.public_ip
      private_ip  = aws_instance.server.private_ip
      user        = "ec2-user"
    }
    workers = [for node in aws_instance.workers : {
      instance_id = node.id
      public_ip   = node.public_ip
      private_ip  = node.private_ip
      user        = "ec2-user"
    }]
  }
}

output "vpc_id" {
  value = aws_vpc.project.id
}
