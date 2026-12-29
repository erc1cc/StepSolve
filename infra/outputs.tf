output "site_url" {
  description = "Where StepSolve is served."
  value       = local.use_domain ? "https://${var.domain_name}" : "https://${aws_cloudfront_distribution.main.domain_name}"
}

output "instance_id" {
  value = aws_instance.app.id
}

output "github_variables" {
  description = "Repository variables for the Deploy workflow (Settings > Secrets and variables > Actions > Variables)."
  value = {
    AWS_REGION      = var.region
    AWS_ROLE_ARN    = aws_iam_role.deploy.arn
    ECR_REGISTRY    = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
    SITE_BUCKET     = aws_s3_bucket.site.bucket
    OPS_BUCKET      = aws_s3_bucket.ops.bucket
    DISTRIBUTION_ID = aws_cloudfront_distribution.main.id
    INSTANCE_ID     = aws_instance.app.id
    SITE_URL        = local.use_domain ? "https://${var.domain_name}" : "https://${aws_cloudfront_distribution.main.domain_name}"
  }
}

output "demo_fleet" {
  description = "What scripts/fleet_demo.py needs; null while the demo fleet is off."
  value = local.fleet == 0 ? null : {
    region         = var.region
    cluster        = aws_ecs_cluster.demo[0].name
    task           = aws_ecs_task_definition.demo[0].arn
    subnet         = aws_subnet.public.id
    security_group = aws_security_group.demo[0].id
    log_group      = aws_cloudwatch_log_group.demo[0].name
    queue          = aws_sqs_queue.demo[0].name
    table          = aws_dynamodb_table.demo[0].name
  }
}
