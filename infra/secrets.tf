# Generated secrets, stored as SecureString parameters (free) for deploy.sh to read.
# They also end up in Terraform state, which is why the state bucket is private and
# encrypted.

resource "random_password" "postgres" {
  length  = 32
  special = false
}

resource "random_password" "origin_secret" {
  length  = 40
  special = false
}

resource "aws_ssm_parameter" "postgres_password" {
  name  = "/stepsolve/postgres_password"
  type  = "SecureString"
  value = random_password.postgres.result
}

resource "aws_ssm_parameter" "origin_secret" {
  name  = "/stepsolve/origin_secret"
  type  = "SecureString"
  value = random_password.origin_secret.result
}
