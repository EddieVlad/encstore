variable "region" {
  description = "AWS region. Confirm with your supervisor / university agreement first (e.g. ca-central-1 or us-east-1)."
  type        = string
}

variable "my_ip_cidr" {
  description = "Your public IP as a /32 CIDR, e.g. 203.0.113.10/32. SSH and coordinator access are restricted to this."
  type        = string
}

variable "key_name" {
  description = "Name of an existing EC2 key pair in the chosen region."
  type        = string
}

variable "git_repo_url" {
  description = "Public or accessible git URL of this repo, cloned onto instances by the deploy script."
  type        = string
}

variable "node_instance_type" {
  type    = string
  default = "t3.micro"
}

variable "coordinator_instance_type" {
  description = "Coordinator instance type. t3.micro is the free-tier-friendly default; t3.small is faster but may not be free on legacy free-tier accounts."
  type        = string
  default     = "t3.micro"
}

variable "bench_instance_type" {
  type    = string
  default = "t3.micro"
}
