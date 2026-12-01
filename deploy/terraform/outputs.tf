output "coordinator_public_ip" { value = aws_instance.coordinator.public_ip }
output "coordinator_private_ip" { value = aws_instance.coordinator.private_ip }
output "bench_public_ip" { value = aws_instance.bench.public_ip }
output "node_public_ips" { value = aws_instance.node[*].public_ip }
output "node_private_ips" { value = aws_instance.node[*].private_ip }
output "node_zones" { value = local.node_zones }
output "coordinator_url_private" { value = "http://${aws_instance.coordinator.private_ip}:8000" }
