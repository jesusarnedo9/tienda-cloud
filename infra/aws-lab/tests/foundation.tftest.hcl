mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a"] }
  }
  mock_data "aws_ami" {
    defaults = { id = "ami-0123456789abcdef0" }
  }
}

variables {
  expected_account_id    = "123456789012"
  admin_cidrs            = ["192.0.2.10/32"]
  existing_key_pair_name = "lab-test-key"
}

run "small_cluster_and_security" {
  command = plan
  assert {
    condition     = length(aws_instance.workers) == 1 && aws_instance.server.instance_type == "t3.medium"
    error_message = "El plan inicial debe tener un servidor y un worker del tamano previsto."
  }
  assert {
    condition     = length(aws_key_pair.project) == 0 && aws_instance.server.key_name == "lab-test-key"
    error_message = "Usar una clave existente no debe importar otra."
  }
  assert {
    condition     = aws_instance.server.root_block_device[0].encrypted && aws_instance.workers[0].root_block_device[0].encrypted
    error_message = "Los discos de ambos nodos deben estar cifrados."
  }
  assert {
    condition     = aws_instance.server.metadata_options[0].http_tokens == "required" && aws_instance.workers[0].metadata_options[0].http_tokens == "required"
    error_message = "Ambos nodos deben exigir IMDSv2."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.flannel.cidr_ipv4 == null && aws_vpc_security_group_ingress_rule.api_nodes.cidr_ipv4 == null
    error_message = "La comunicacion entre nodos debe usar grupos de seguridad, no Internet."
  }
}

run "single_node_option" {
  command = plan
  variables { worker_count = 0 }
  assert {
    condition     = length(aws_instance.workers) == 0
    error_message = "Debe poder probarse un solo nodo si la cuota lo exige."
  }
}

run "reject_open_ssh" {
  command = plan
  variables { admin_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.admin_cidrs]
}

run "reject_missing_key" {
  command = plan
  variables { existing_key_pair_name = null }
  expect_failures = [var.ssh_public_key]
}

run "reject_oversized_cluster" {
  command = plan
  variables { worker_count = 10 }
  expect_failures = [var.worker_count]
}

run "web_closed_by_default" {
  command = plan
  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.web) == 0 && length(aws_vpc_security_group_ingress_rule.web_https) == 0
    error_message = "La demo web no debe habilitarse por defecto."
  }
}

run "restricted_web_rule" {
  command = plan
  variables { web_cidrs = ["192.0.2.20/32"] }
  assert {
    condition = (
      length(aws_vpc_security_group_ingress_rule.web) == 1 &&
      aws_vpc_security_group_ingress_rule.web["192.0.2.20/32"].cidr_ipv4 == "192.0.2.20/32" &&
      aws_vpc_security_group_ingress_rule.web["192.0.2.20/32"].from_port == 80 &&
      aws_vpc_security_group_ingress_rule.web["192.0.2.20/32"].to_port == 80 &&
      aws_vpc_security_group_ingress_rule.web["192.0.2.20/32"].ip_protocol == "tcp" &&
      length(aws_vpc_security_group_ingress_rule.web_https) == 1 &&
      aws_vpc_security_group_ingress_rule.web_https["192.0.2.20/32"].cidr_ipv4 == "192.0.2.20/32" &&
      aws_vpc_security_group_ingress_rule.web_https["192.0.2.20/32"].from_port == 443 &&
      aws_vpc_security_group_ingress_rule.web_https["192.0.2.20/32"].to_port == 443 &&
      aws_vpc_security_group_ingress_rule.web_https["192.0.2.20/32"].ip_protocol == "tcp"
    )
    error_message = "La demo web debe limitarse a HTTP/HTTPS desde la IP indicada."
  }
}

run "reject_open_web" {
  command = plan
  variables { web_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.web_cidrs]
}
